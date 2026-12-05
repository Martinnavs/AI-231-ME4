"""Ticket 330: baselines of the legacy lane against the whole-document lane on the
SEALED sets (plan item 6 of docs/research/PROCESS-CRITIQUE-NEON-2026-12-01.md).

Measures the legacy document lane (production-faithful ``ask_documents``: the
catalog, the whole-file ``file_has`` token check and the one fallback pass —
exactly the wiring of ``bench_mmlongdoc.py --lane-mode faithful``) against the
whole-document lane (``doc_reader.read_documents`` over ``DbIndex.doc_context``
— exactly the wiring of ``--lane-mode wholedoc``), docs-only (no web, no
supplement), with the local Qwen relay as the answerer. The two SEALED sets:

  * rep40      eval/me4_rep40.jsonl (sha256-sealed): the doc strata ONLY —
               office, sheet_math, html_md and unanswerable (26 rows; the combo
               and web rows need the agent server and are measured by ticket
               331). Every spoken answer is judged with ONE Qwen call
               (temperature 0, JSON {"verdict": right|wrong|abstain, "reason"})
               given question, gold, gold_alt and the grader notes; for the
               unanswerable rows the gold is "not in the documents" (an honest
               refusal is right, any answer is wrong). A mechanical string
               check (normalised gold/gold_alt containment; numbers within a
               1% tolerance) is the second, cheaper signal.
  * disjoint60 eval/mmlongdoc/disjoint60.jsonl (sha256-sealed): 60 doc-disjoint
               rows run with the SAME lane wiring and scored with the
               bench_mmlongdoc pipeline (its new ``--questions`` flag) — the
               vendored OFFICIAL rules and score_clean (the fixed one).

The runner verifies BOTH sealed sha256 sums FIRST and REFUSES to run on a
mismatch. This ticket only MEASURES: no tuning on the sealed sets, no prompt
edits, no changes to the lanes. Free: the local Qwen relay only (no Gemini, no
web, no paid call of any kind).

Ticket 334: a spend-capped GEMINI backend for the wholedoc lane (the legacy
lane on Gemini is out of scope). ``run --backend gemini`` (``--max-usd``
REQUIRED, hard cap, no default) answers through the production request
builder (``ask_documents.gemini_json_request``, model
``ask_documents.MODEL``), wired the way ticket 320 item 4 wired the bench's
gemini request (``bench.make_gemini_request``): thinking LOW by default,
MEDIUM when the question has a calc cue (the wholedoc reader's per-call
values), ``max_output_tokens=1500``. The spend is tracked in the append-only
ledger ``out/spend_ledger.csv`` (``scripts/spend_ledger.py``, UNVERIFIED
conservative prices): before each call the runner estimates the input
(chars/4) and REFUSES the call when the ledger total plus the estimate would
pass the cap (the ledger carries over between invocations); after each call
the usage is appended. On the cap it stops cleanly, writes the partial
results and says 'stopped at cap'. Resumable as before (ids already in the
run file are skipped).

Corpus DBs (item 1; no OCR, the same ``voice_agent.rag.ingest`` the bench uses):
  * stand-in corpus: the extracted 387-file folder /tmp/zz240/rep40/corpus
    (if it is gone, /tmp/standin/standin_c2.zip is unzipped to
    out/baselines/standin_corpus first) -> out/baselines/standin/corpus.db
  * disjoint corpus: the PDFs named by the doc_ids of disjoint60.jsonl, copied
    from ~/bench_data/mmlongdoc/documents/ -> out/baselines/disjoint/corpus.db

Subcommands (run from the repo root; PYTHONPATH=src:pipeline/src):

  prepare                  verify both seals; build both corpus DBs via
                           ``python -m voice_agent.rag.ingest <folder> --out DB``
                           (no OCR); report file counts, chunks and seconds;
                           out/baselines/prepare.json
  run --set S --lane L     answer the set's rows through the real lane; resumable
                           out/baselines/run-<set>-<lane>.jsonl (rows carry the
                           per-row relay usage: tokens_in/tokens_out)
  judge --set rep40 --lane L    one Qwen judge call per spoken answer; resumable
                           out/baselines/judge-rep40-<lane>.jsonl
  score --set disjoint60 --lane L   the bench's score (official rules +
                           score_clean) over the run file with --questions;
                           out/baselines/score-disjoint60-<lane>.json
  report                   per-set/per-lane metrics (WAR, Utility, McNemar b/c,
                           Wilson 95%), the rows where the lanes differ with
                           both spoken answers, the plain verdict; writes
                           out/baselines/baseline-<set>-<lane>.json and
                           out/baselines/BASELINES.md
  all                      prepare + run + judge/score + report, in order
                           (every step resumable; the background driver)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "out" / "baselines"

# --- the sealed sets (NEVER tuned on; measured only) -------------------------
SET_REP40 = "rep40"
SET_DISJOINT = "disjoint60"
#: the blind multi-file set (eval/multifile, written blind of all results; run once per system).
#: Only its docs-only kinds go through this runner; web and deep-research rows need the agent.
SET_MULTIFILE = "multifile"
MULTIFILE_DOC_KINDS = ("two_file", "multi_hop", "decoy")
#: the UNSEALED multi-file dev set (ticket 349): the adoption gate for the two
#: flag-gated arms (DOC_MULTIFILE / DOC_TOOL_LOOP). It is measured on the local
#: Qwen relay (free only) and a negative result is fine - it is NOT the sealed
#: blind set (eval/multifile stays off limits to the arms; its rows only ever run
#: the flag-off baseline).
SET_MULTIFILE_DEV = "multifile_dev"
MULTIFILE_DEV_KINDS = ("two_file", "multi_hop", "computed_single_file_pair", "decoy")
MULTIFILE_DEV_JSONL = REPO_ROOT / "eval" / "multifile_dev" / "questions.jsonl"
SEAL_SPECS: dict[str, tuple[Path, Path]] = {
    SET_REP40: (REPO_ROOT / "eval" / "me4_rep40.jsonl", REPO_ROOT / "eval" / "me4_rep40.sha256"),
    SET_DISJOINT: (
        REPO_ROOT / "eval" / "mmlongdoc" / "disjoint60.jsonl",
        REPO_ROOT / "eval" / "mmlongdoc" / "disjoint60.sha256",
    ),
    SET_MULTIFILE: (
        REPO_ROOT / "eval" / "multifile" / "final_set.jsonl",
        REPO_ROOT / "eval" / "multifile" / "final_set.sha256",
    ),
}
#: the rep40 strata measured here (the combo and web rows need the agent server:
#: ticket 331) — office 10 + sheet_math 5 + html_md 5 + unanswerable 6 = 26 rows
REP40_DOC_STRATA = ("office", "sheet_math", "html_md", "unanswerable")

# --- item 1: corpus sources ----------------------------------------------------
STANDIN_SOURCE = Path("/tmp/zz240/rep40/corpus")
STANDIN_ZIP = Path("/tmp/standin/standin_c2.zip")
STANDIN_EXTRACT = OUT_DIR / "standin_corpus"
STANDIN_DB = OUT_DIR / "standin" / "corpus.db"
DISJOINT_DOCS_SRC = Path("~/bench_data/mmlongdoc/documents").expanduser()
DISJOINT_CORPUS_DIR = OUT_DIR / "disjoint_corpus"
DISJOINT_DB = OUT_DIR / "disjoint" / "corpus.db"

# --- the lane / relay defaults (the bench's) ------------------------------------
DEFAULT_BASE_URL = os.environ.get("JUDGE_BASE_URL", "http://127.0.0.1:18080/v1")
DEFAULT_MODEL = "Qwen/Qwen3.8-27B"
DEFAULT_TODAY = "2026-11-28"  # the fixed date the lane's clock sees (bench default)
DOC_BUDGET_S = 60.0
CONSECUTIVE_ERROR_LIMIT = 3
DOCS_QUERY_MAX_CHARS = 2000  # voice_agent.mcp_servers.docs.MAX_QUERY_CHARS

JUDGE_VERDICTS = ("right", "wrong", "abstain")
NUM_TOL = 0.01  # the mechanical check's numeric tolerance: 1%

JUDGE_SYSTEM = (
    "You are the grader for a spoken document-QA answer. You decide whether the "
    "agent's spoken answer is right, wrong, or an abstention. Grade ONLY against "
    "the gold answer, the accepted alternatives and the grader notes; never use "
    "outside knowledge, never re-derive the answer yourself."
)

INGEST_LINE_RE = re.compile(
    r"ingest: (\d+) files, (\d+) ok, (\d+) failed, \d+ skipped [^,]*, "
    r"(\d+) chunks, [\d.]+ MB RSS, ([\d.]+)s"
)


class SealMismatchError(RuntimeError):
    """The sealed set's sha256 does not match its recorded sum: refuse to run."""


class RunAbortedError(RuntimeError):
    """The relay is failing en masse; stop loudly (the run file is resumable)."""


class CapReachedError(RuntimeError):
    """The spend cap refused a call (the ledger total plus the input estimate
    would pass --max-usd); the runner stops cleanly with the partial results
    written (the run file is resumable). The wholedoc reader swallows request
    exceptions into a status-'error' result by design, so this is raised by
    the ask wrapper from the guard's refusal, NOT by the lane."""


# --- module loading (the sibling scripts/ files, not a package) ----------------
def _load_module(name: str, filename: str) -> Any:
    module = sys.modules.get(name)
    if module is not None:
        return module
    path = Path(__file__).resolve().with_name(filename)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_bench() -> Any:
    """scripts/bench_mmlongdoc.py: the lane wiring, the resumable runner and the
    official-rules + score_clean scorer (loaded under its own module name so it
    does not collide with a test that imports bench_mmlongdoc directly)."""
    return _load_module("bench_mmlongdoc_330", "bench_mmlongdoc.py")


def load_se() -> Any:
    """scripts/sufficiency_eval.py: the Relay, relay_payload, the DB loaders, the
    manila_now clock (the judge_eval convention)."""
    return _load_module("sufficiency_eval_330", "sufficiency_eval.py")


def load_judge_eval() -> Any:
    """scripts/judge_eval.py: read_key (JUDGE_API_KEY or ~/.secrets/api_key.txt)."""
    return _load_module("judge_eval_330", "judge_eval.py")


def load_spend_ledger() -> Any:
    """scripts/spend_ledger.py: the append-only spend ledger (ticket 334)."""
    return _load_module("spend_ledger_334", "spend_ledger.py")


def read_key() -> str:
    return str(load_judge_eval().read_key())


# --- the seal --------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _recorded_sha(sha_file: Path) -> str:
    """The recorded sha256 from a ``<hash>  <filename>`` file (first 64-hex token)."""
    text = sha_file.read_text(encoding="utf-8").strip()
    for line in text.splitlines():
        token = line.strip().split()[0] if line.strip() else ""
        if re.fullmatch(r"[0-9a-f]{64}", token):
            return token
    raise RuntimeError(f"{sha_file}: no 64-hex sha256 recorded")


def verify_sealed(set_name: str) -> Path:
    """Verify the sealed set's sha256 against its recorded sum and REFUSE on a
    mismatch (ticket 330: the runner must never measure on an unsealed set).
    Returns the jsonl path."""
    jsonl, sha_file = SEAL_SPECS[set_name]
    if not jsonl.is_file():
        raise RuntimeError(f"sealed set not found: {jsonl}")
    if not sha_file.is_file():
        raise RuntimeError(f"seal record not found: {sha_file}")
    expected = _recorded_sha(sha_file)
    got = sha256_file(jsonl)
    if got != expected:
        raise SealMismatchError(
            f"SEAL MISMATCH for {set_name} ({jsonl}): recorded {expected}, "
            f"actual {got} — refusing to run (never measure on an unsealed set)"
        )
    return jsonl


def load_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError as exc:
            raise RuntimeError(f"{path}:{i + 1}: not a JSON line ({exc})") from None
    if not rows:
        raise RuntimeError(f"{path}: no rows")
    return rows


def rep40_rows(jsonl: Path) -> list[dict[str, Any]]:
    """The rep40 doc strata (the 26 rows measured by this ticket), in file order."""
    rows = load_jsonl_rows(jsonl)
    for r in rows:
        for key in ("id", "stratum", "question", "gold"):
            if str(r.get(key) or "").strip() == "":
                raise RuntimeError(f"{jsonl}: row {r.get('id')!r} is missing {key!r}")
    out = [r for r in rows if str(r.get("stratum")) in REP40_DOC_STRATA]
    if len(out) != 26:
        raise RuntimeError(
            f"expected the 26 doc-strata rows of {jsonl} (office/sheet_math/html_md/"
            f"unanswerable), found {len(out)}"
        )
    return out


# --- item 3: the sealed sets stay sealed (explicit ids / seeded subset) ---------------
#: The fixed seed salt for the disjoint60 subset (the repo's seeded-sampling
#: convention: a stable per-id sha256 order, the ticket 334 salt).
DISJOINT_SUBSET_SEED = "baselines-334-disjoint"


def _seeded_subset(rows: Sequence[Mapping[str, Any]], n: int, salt: str) -> list[dict[str, Any]]:
    """A seeded, stable N-row subset (per-id sha256 order; the same rows on
    every call, on every machine)."""
    if n <= 0:
        raise ValueError(f"--seed-subset must be a positive integer (got {n})")
    if n >= len(rows):
        return [dict(r) for r in rows]
    keyed = sorted(rows, key=lambda r: hashlib.sha256(f"{salt}:{r['id']}".encode()).hexdigest())
    return [dict(r) for r in keyed[:n]]


def select_rows(
    set_name: str,
    rows: Sequence[Mapping[str, Any]],
    rows_file: str | Path | None = None,
    seed_subset: int | None = None,
) -> list[dict[str, Any]]:
    """Ticket 334 item 3: narrow the SEALED rows without adding new row
    selection. ``rows_file`` keeps only the listed ids (a text file, one id per
    line; rows keep the sealed set's file order; an id missing from the sealed
    set REFUSES). ``seed_subset`` takes a seeded N-row subset (the disjoint60
    set only). The caller verifies the sealed sha256 FIRST (the existing
    check) - the sealed bytes, not this selection, are what is sealed."""
    out = [dict(r) for r in rows]
    if rows_file is not None:
        wanted = [
            line.strip()
            for line in Path(rows_file).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not wanted:
            raise RuntimeError(f"--rows-file {rows_file} lists no ids")
        known = {str(r["id"]) for r in out}
        unknown = [w for w in wanted if w not in known]
        if unknown:
            raise RuntimeError(
                f"--rows-file {rows_file} lists {len(unknown)} id(s) not in the sealed "
                f"{set_name} rows: {unknown[:5]}{' ...' if len(unknown) > 5 else ''}"
            )
        keep = set(wanted)
        out = [r for r in out if str(r["id"]) in keep]
        if len(wanted) != len(set(wanted)):
            raise RuntimeError(f"--rows-file {rows_file} lists duplicate ids")
    if seed_subset is not None:
        if set_name != SET_DISJOINT:
            raise RuntimeError(
                f"--seed-subset is for the {SET_DISJOINT} set (got --set {set_name})"
            )
        out = _seeded_subset(out, seed_subset, DISJOINT_SUBSET_SEED)
    if not out:
        raise RuntimeError("row selection is empty (check --rows-file / --seed-subset)")
    return out


def arm_name(multifile: bool, tool_loop: bool) -> str:
    """ticket 349: the arm's name, recorded on every dev-set run row (and part of the
    run/judge file names, so the three arms of one lane do not overwrite each
    other): ``baseline`` (both flags off), ``armA`` (DOC_MULTIFILE), ``armB``
    (DOC_TOOL_LOOP; when both are on it wins - the loop subsumes the context)."""
    if tool_loop:
        return "armB"
    if multifile:
        return "armA"
    return "baseline"


def wholedoc_context_fn(
    index: Any,
    *,
    query_max_chars: int = DOCS_QUERY_MAX_CHARS,
    multifile: bool = False,
    gate: Callable[[str], bool] | None = None,
) -> Callable[[str], Awaitable[list[dict[str, Any]]]]:
    """The wholedoc lane's context builder (ticket 367 arm A wiring), as a module-level
    factory so callers that build their own ask_fn can reuse the EXACT context this
    bench measures instead of re-wiring it. ``run_lane``'s ``base_context`` and
    ``scripts/ci_gate.py``'s questions-stage ``ask_fn`` (ticket 380) both call it.

    ``multifile`` False (the default-off path), or a question that names one thing
    (``doc_reader.multifile_segments`` returns []): the wholedoc single-file context —
    ``DbIndex.doc_context`` under the query cap, byte-identical to the pre-349 wiring.

    ``multifile`` True and the question names two or more things: the multi-file
    context — ticket 367 stage 1's per-segment BOUNDED windows instead of whole
    files: the overall question and each segment take their top file, whole when
    small, its best page window (matching pages + neighbours) when big
    (``DbIndex.doc_window_context`` under ``doc_reader.MULTIFILE_PER_FILE_CHARS``),
    de-duplicated and char-capped by ``doc_reader.merge_multifile_passages`` under
    ``doc_reader.MULTIFILE_TOTAL_CHARS`` / ``doc_reader.MULTIFILE_MAX_FILES`` — the
    same merge the production wiring (agent_server) does per MCP call.

    ``gate`` (ticket 368): a per-question routing decision — the rules-only intent
    parser's ``use_multifile``. When given, it decides (per question) whether the
    multi-file context is built at all, taking precedence over the arm-A
    segments-only decision (``multifile=True`` without a gate keeps the pre-368
    behaviour for legacy callers and tests); the arm-A segments are still used for
    the per-segment windows. The SAME gate must decide the reader's ``multifile``
    prompt, so context and reader mode always agree (flag on == flag off for the
    questions the parser routes single-file).
    """
    from voice_pipeline import doc_reader as _doc_reader
    from voice_pipeline.doc_answer import passages_with_meta

    async def context_fn(question: str) -> list[dict[str, Any]]:
        if not isinstance(question, str):
            question = (
                " ".join(str(x) for x in question)
                if isinstance(question, (list, tuple))
                else str(question)
            )
        enabled = bool(gate(question)) if gate is not None else multifile
        if enabled:
            # ticket 384: a version comparison ("... under the revised X than
            # under the old one") takes its segments from the two sides of the
            # first " than " with the anchor inherited into the pronominal side
            # (the bare "the old one" ranks no document); otherwise the plain
            # arm-A segments
            segs = _doc_reader.comparison_segments(question)
            if not segs:
                segs = _doc_reader.multifile_segments(question)
        else:
            segs = []
        if segs:
            base = passages_with_meta(
                await asyncio.to_thread(
                    index.doc_window_context,
                    question[:query_max_chars],
                    per_file_max_chars=_doc_reader.MULTIFILE_PER_FILE_CHARS,
                )
            )
            extra = [
                passages_with_meta(
                    await asyncio.to_thread(
                        index.doc_window_context,
                        s[:query_max_chars],
                        per_file_max_chars=_doc_reader.MULTIFILE_PER_FILE_CHARS,
                    )
                )
                for s in segs
            ]
            return _doc_reader.merge_multifile_passages(
                [base, *extra],
                whole_max_chars=_doc_reader.MULTIFILE_TOTAL_CHARS,
                n_files=_doc_reader.MULTIFILE_MAX_FILES,
            )
        return passages_with_meta(
            await asyncio.to_thread(index.doc_context, question[:query_max_chars])
        )

    return context_fn


# --- item 1: the corpus DBs ---------------------------------------------------------
def _run_ingest_cli(folder: Path, db: Path, force: bool) -> dict[str, Any]:
    """``python -m voice_agent.rag.ingest <folder> --out DB`` (no OCR; the same
    ingest the bench uses). Returns the parsed summary (files/ok/failed/chunks/
    seconds). Incremental by design; --force rebuilds clean."""
    db.parent.mkdir(parents=True, exist_ok=True)
    if force and db.exists():
        db.unlink()
        db.with_name(db.name + ".fts").unlink(missing_ok=True)
        print(f"removed the existing DB {db} (--force)", file=sys.stderr)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(REPO_ROOT / "src"), str(REPO_ROOT / "pipeline" / "src"), env.get("PYTHONPATH", "")]
    )
    cmd = [
        sys.executable,
        "-m",
        "voice_agent.rag.ingest",
        str(folder),
        "--out",
        str(db),
        "--workers",
        "auto",
    ]
    if force:
        cmd.append("--force")
    print(f"ingesting {folder} -> {db}", file=sys.stderr)
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.stdout:
        print(proc.stdout.rstrip(), file=sys.stderr)
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr)
    if proc.returncode != 0:
        raise RuntimeError(f"ingest failed (exit {proc.returncode}): {cmd}")
    m = INGEST_LINE_RE.search(proc.stdout)
    if m is None:
        raise RuntimeError(f"could not parse the ingest summary from: {proc.stdout[-500:]!r}")
    return {
        "files_total": int(m.group(1)),
        "ok": int(m.group(2)),
        "failed": int(m.group(3)),
        "chunks": int(m.group(4)),
        "seconds": float(m.group(5)),
        "wall_seconds": round(time.time() - t0, 1),
    }


def _db_non_ok_files(db: Path) -> dict[str, list[tuple[str, str]]]:
    """The non-ok (rel_key, error) rows of an ingest DB, grouped by status."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT status, rel_key, COALESCE(error, '') FROM files WHERE status != 'ok'"
        ).fetchall()
    finally:
        con.close()
    out: dict[str, list[tuple[str, str]]] = {}
    for status, rel_key, error in rows:
        out.setdefault(status, []).append((rel_key, error))
    return out


def prepare_standin(force: bool) -> dict[str, Any]:
    """The stand-in 387-file corpus DB: the extracted folder if present, else the
    zip unzipped to out/baselines/standin_corpus first (ticket 330 item 1).

    The stand-in corpus DELIBERATELY ships edge cases: ``edge/corrupt.pdf`` is
    unreadable and the ``.json``/``.odt``/``.eml`` files are unsupported — both
    are recorded in the DB and reported here, not retried. An unreadable file
    OUTSIDE ``edge/`` would be a real ingest failure and still refuses."""
    src = STANDIN_SOURCE
    source = "extracted /tmp/zz240/rep40/corpus"
    if not (src.is_dir() and any(src.iterdir())):
        if not STANDIN_ZIP.is_file():
            raise RuntimeError(f"no stand-in corpus: {src} is gone and {STANDIN_ZIP} missing")
        STANDIN_EXTRACT.mkdir(parents=True, exist_ok=True)
        print(f"{src} is gone; unzipping {STANDIN_ZIP} -> {STANDIN_EXTRACT}", file=sys.stderr)
        with zipfile.ZipFile(STANDIN_ZIP) as zf:
            zf.extractall(STANDIN_EXTRACT)
        src = STANDIN_EXTRACT
        source = f"unzipped {STANDIN_ZIP}"
    n_files = sum(1 for _ in src.rglob("*") if _.is_file())
    summary = _run_ingest_cli(src, STANDIN_DB, force)
    non_ok = _db_non_ok_files(STANDIN_DB)
    unexpected = [k for k, _ in non_ok.get("unreadable", []) if not k.startswith("edge/")]
    if unexpected:
        raise RuntimeError(f"stand-in ingest has unexpected unreadable files: {unexpected}")
    return {
        "source": source,
        "source_dir": str(src),
        "files": n_files,
        **summary,
        "edge_unreadable": sorted(k for k, _ in non_ok.get("unreadable", [])),
        "unsupported": sorted(k for k, _ in non_ok.get("unsupported", [])),
        "edge_note": (
            "the stand-in corpus ships deliberate edge cases: the corrupt.pdf under "
            "edge/ is unreadable and the .json/.odt/.eml files are unsupported; both "
            "are recorded in the DB and reported here, not retried"
        ),
    }


def prepare_disjoint(force: bool) -> dict[str, Any]:
    """The disjoint corpus DB: the PDFs named by the doc_ids of disjoint60.jsonl,
    copied from the raw mmlongdoc documents folder (ticket 330 item 1)."""
    jsonl = verify_sealed(SET_DISJOINT)
    doc_ids = sorted({str(r.get("doc_id") or "") for r in load_jsonl_rows(jsonl)})
    if not doc_ids or any(not d for d in doc_ids):
        raise RuntimeError(f"{jsonl}: rows without a doc_id")
    DISJOINT_CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    missing = []
    for doc_id in doc_ids:
        src = DISJOINT_DOCS_SRC / doc_id
        dst = DISJOINT_CORPUS_DIR / doc_id
        if not src.is_file():
            missing.append(doc_id)
            continue
        if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
    if missing:
        raise RuntimeError(f"missing in {DISJOINT_DOCS_SRC}: {missing}")
    if force:
        for x in DISJOINT_CORPUS_DIR.glob("*.pdf"):
            x.unlink()
        for doc_id in doc_ids:
            shutil.copy2(DISJOINT_DOCS_SRC / doc_id, DISJOINT_CORPUS_DIR / doc_id)
    summary = _run_ingest_cli(DISJOINT_CORPUS_DIR, DISJOINT_DB, force)
    if summary["failed"]:
        raise RuntimeError(f"disjoint ingest incomplete: {summary}")
    return {
        "source": str(DISJOINT_DOCS_SRC),
        "source_dir": str(DISJOINT_CORPUS_DIR),
        "files": len(doc_ids),
        **summary,
    }


def cmd_prepare(args: argparse.Namespace) -> int:
    for set_name in (SET_REP40, SET_DISJOINT):
        p = verify_sealed(set_name)
        print(f"seal OK: {set_name} sha256={sha256_file(p)[:16]}... ({p})")
    records = {
        "ticket": 330,
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "ocr": False,
        "ocr_note": "no OCR (item 1: same ingest as the bench)",
        "standin": prepare_standin(args.force),
        "disjoint": prepare_disjoint(args.force),
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "prepare.json"
    out.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for name in ("standin", "disjoint"):
        r = records[name]
        print(
            f"{name}: {r['ok']}/{r['files_total']} files ok ({r['failed']} failed), "
            f"{r['chunks']} chunks, {r['seconds']:.1f}s (source: {r['source']})"
        )
        if name == "standin":
            print(
                f"stand-in edge cases (deliberate, recorded): "
                f"unreadable {r['edge_unreadable']}, unsupported {len(r['unsupported'])} files"
            )
    print(f"wrote {out}")
    return 0


def corpus_db_for(set_name: str) -> tuple[Path, Path]:
    """(db, raw_root) for a set, from prepare.json where present."""
    prep = {}
    p = OUT_DIR / "prepare.json"
    if p.is_file():
        prep = json.loads(p.read_text(encoding="utf-8"))
    if set_name == SET_REP40:
        raw = prep.get("standin", {}).get("source_dir") or (
            str(STANDIN_SOURCE) if STANDIN_SOURCE.is_dir() else str(STANDIN_EXTRACT)
        )
        return STANDIN_DB, Path(raw)
    raw = prep.get("disjoint", {}).get("source_dir") or str(DISJOINT_CORPUS_DIR)
    return DISJOINT_DB, Path(raw)


# --- the lane runner (both sets, both lanes) ---------------------------------------
class UsageTransport:
    """A transport wrapper that tallies the relay's per-call ``usage`` so each
    ROW's tokens can be attributed (the lane's DocResult carries no usage; the
    bench's rows therefore have no tokens_in/out — this ticket's runner
    instruments the same relay the wiring talks to). The relay serialises its
    own calls (the Relay lock) and rows are answered one at a time, so
    per-row snapshots are exact, fallback passes included."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self.prompt = 0
        self.completion = 0
        self.calls = 0

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._inner.post(payload)
        usage = (data or {}).get("usage") or {}
        with self._lock:
            self.calls += 1
            self.prompt += int(usage.get("prompt_tokens") or 0)
            self.completion += int(usage.get("completion_tokens") or 0)
        return data

    def snapshot(self) -> tuple[int, int]:
        with self._lock:
            return self.prompt, self.completion


def make_row_ask(base_ask: Any, usage: UsageTransport) -> Any:
    """Wrap the lane's ask to attribute the row's relay usage to its result:
    ``res.tokens_in``/``res.tokens_out`` are set (the bench's
    record_from_result already records both when present)."""

    async def ask(question: str, row: Any) -> Any:
        p0, c0 = usage.snapshot()
        res = await base_ask(question, row)
        p1, c1 = usage.snapshot()
        res.tokens_in = p1 - p0  # type: ignore[attr-defined]
        res.tokens_out = c1 - c0  # type: ignore[attr-defined]
        return res

    return ask


async def make_gemini_doc_request(
    cap_usd: float,
    ledger: Any,
    thinking: str = "low",
    max_output_tokens: int | None = None,
) -> tuple[dict[str, Any], Any]:
    """Ticket 334 item 1: the gemini backend's document request - the ticket
    320 item 4 wiring, REUSED (``bench.make_gemini_request`` over the
    production ``ask_documents.gemini_json_request``; the model is
    ``ask_documents.MODEL``), with the factory defaults the wholedoc reader
    passes: thinking LOW, ``max_output_tokens=1500`` (the reader overrides
    thinking per call - MEDIUM on a calc cue - exactly as it does on the Qwen
    relay).

    The request is wrapped by the spend-ledger guard (item 2): before each
    call the input is estimated (chars/4, the ticket 320 formula) and the call
    is REFUSED when the ledger total plus the estimate would pass ``cap_usd``
    (a hard cap; the ledger carries over between invocations). After each call
    the usage is appended to the ledger. A refusal sets ``guard['refused']``
    so the row's ask wrapper can turn it into the clean stop. Returns
    (guard, request)."""
    from voice_pipeline.doc_reader import READER_MAX_OUTPUT_TOKENS

    bench = load_bench()
    doc_request = await bench.make_gemini_request(
        cap_usd,
        thinking=thinking,
        max_output_tokens=max_output_tokens
        if max_output_tokens is not None
        else READER_MAX_OUTPUT_TOKENS,
    )
    guard: dict[str, Any] = {"refused": False, "in": 0, "out": 0, "calls": 0}

    async def request(
        system: str,
        content: str,
        schema: Any = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        est_in = (len(system) + len(content)) / 4
        if not ledger.fits(est_in, cap_usd):
            guard["refused"] = True
            raise bench.SpendCapError(
                f"estimated spend ${ledger.total_usd():.4f} at the ${cap_usd} cap"
            )
        try:
            reply = await doc_request(
                system, content, schema, thinking=thinking, max_output_tokens=max_output_tokens
            )
        except bench.SpendCapError:
            # the ticket 320 wiring's own in-run cap check fired (same cap,
            # same chars/4 estimate): the ledger check is the binding one,
            # this is only its boundary case - treat it as a refusal
            guard["refused"] = True
            raise
        # the production builder returns text only (the usage metadata, incl.
        # the thinking tokens, is not exposed); chars/4 is the ticket 320
        # usage estimate, and the reply is bounded by max_output_tokens, so a
        # looping response cannot push the estimate past the bound
        guard["in"] += int(est_in)
        guard["out"] += int(len(reply) / 4)
        guard["calls"] += 1
        ledger.record(int(est_in), int(len(reply) / 4))
        return reply

    return guard, request


OPENROUTER_MODEL = "anthropic/claude-haiku-5.5"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
#: reasoning tokens bill as output and count against max_tokens, so the reply
#: bound is the reader's cap plus this reasoning allowance.
OPENROUTER_REASONING_ALLOWANCE = 3000


def read_openrouter_key() -> str:
    """The OpenRouter key from ~/.secrets (never printed)."""
    return (Path.home() / ".secrets" / "openrouter" / "api-key.txt").read_text().strip()


async def make_openrouter_doc_request(
    cap_usd: float, ledger: Any, model: str, effort: str, provider: str | None = None
) -> tuple[dict[str, Any], Any]:
    """The openrouter backend's document request: same guard/ledger contract as
    ``make_gemini_doc_request`` (refuse before a call that would pass the cap,
    record real usage after), but one chat-completions POST with reasoning on.
    The ledger prices stay the conservative Gemini-class ones (above OpenRouter's
    list price for Haiku), so the cap is only ever over-protective."""
    import urllib.request

    from voice_pipeline.doc_reader import READER_MAX_OUTPUT_TOKENS

    bench = load_bench()
    se = load_se()
    key = read_openrouter_key()
    guard: dict[str, Any] = {"refused": False, "in": 0, "out": 0, "calls": 0}

    def _post(payload: dict[str, Any]) -> dict[str, Any]:
        last: Exception | None = None
        for attempt in range(3):
            req = urllib.request.Request(
                OPENROUTER_URL,
                data=json.dumps(payload).encode(),
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=180) as resp:
                    return json.load(resp)
            except Exception as exc:  # noqa: BLE001 - retried, then re-raised
                last = exc
                time.sleep(2 * (attempt + 1))
        assert last is not None
        raise last

    async def request(
        system: str,
        content: str,
        schema: Any = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        est_in = (len(system) + len(content)) / 4
        if not ledger.fits(est_in, cap_usd):
            guard["refused"] = True
            raise bench.SpendCapError(
                f"estimated spend ${ledger.total_usd():.4f} at the ${cap_usd} cap"
            )
        cap = max_output_tokens if max_output_tokens is not None else READER_MAX_OUTPUT_TOKENS
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system + se.JSON_ONLY_SUFFIX},
                {"role": "user", "content": content},
            ],
            "max_tokens": cap + OPENROUTER_REASONING_ALLOWANCE,
            "reasoning": {"effort": effort},
            "response_format": {"type": "json_object"},
        }
        if provider:
            # Pin the upstream provider (OpenRouter provider routing). allow_fallbacks False
            # keeps a run reproducible on one host instead of silently hopping providers.
            payload["provider"] = {"order": [provider], "allow_fallbacks": False}
        data = await asyncio.to_thread(_post, payload)
        usage = data.get("usage") or {}
        p_tok = int(usage.get("prompt_tokens") or est_in)
        c_tok = int(usage.get("completion_tokens") or 0)
        guard["in"] += p_tok
        guard["out"] += c_tok
        guard["calls"] += 1
        ledger.record(p_tok, c_tok)  # completion_tokens includes the reasoning tokens
        choices = data.get("choices") or []
        message = choices[0].get("message") if choices else None
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str):
            raise RuntimeError(f"openrouter returned no message content: {str(data)[:200]}")
        return text

    return guard, request


def make_cap_aware_ask(base_ask: Any, guard: dict[str, Any], cap_usd: float) -> Any:
    """Wrap the lane's ask for the gemini backend: when the spend cap REFUSED
    this row's call, raise CapReachedError so the runner stops cleanly
    ('stopped at cap', partial results written) instead of stamping the rest
    of the run with status-'error' rows (the wholedoc reader swallows request
    exceptions into an 'error' result by design, and the refusal itself makes
    NO model call - so nothing is spent and nothing is recorded for the row)."""

    async def ask(question: str, row: Any) -> Any:
        try:
            res = await base_ask(question, row)
        except BaseException:
            guard["refused"] = False
            raise
        if guard["refused"]:
            guard["refused"] = False
            raise CapReachedError(
                f"the ${cap_usd} cap refused the call for row {str(row.get('id'))!r} "
                "(no model call was made)"
            )
        return res

    return ask


async def run_lane(
    set_name: str,
    lane: str,
    base_url: str,
    model: str,
    budget_s: float = DOC_BUDGET_S,
    today: str = DEFAULT_TODAY,
    backend: str = "qwen",
    max_usd: float | None = None,
    rows_file: str | Path | None = None,
    seed_subset: int | None = None,
    out_dir: Path = OUT_DIR,
    corpus: tuple[Path, Path] | None = None,
    ledger_path: Path | None = None,
    or_model: str = OPENROUTER_MODEL,
    or_effort: str = "medium",
) -> tuple[int, int]:
    """Answer a set's rows through the REAL lane (docs-only), same wiring as
    bench_mmlongdoc's run: faithful = production's catalog/file_has/fallback;
    wholedoc = the whole-file single-call reader. ``backend`` (ticket 334):
    ``qwen`` (the default, unchanged) answers through the local relay;
    ``gemini`` (wholedoc lane only) answers through the spend-capped gemini
    request of item 1 (``max_usd`` is the hard cap; the ledger at
    ``ledger_path`` carries over between invocations). ``rows_file`` /
    ``seed_subset`` (item 3) narrow the SEALED rows (verified first). Returns
    (new rows, skipped)."""
    bench = load_bench()
    se = load_se()
    if lane not in ("legacy", "wholedoc"):
        raise ValueError(f"unknown lane {lane!r}")
    paid = backend in ("gemini", "openrouter")
    if paid:
        if lane != "wholedoc" and set_name != SET_MULTIFILE:
            raise RuntimeError(
                "--backend gemini/openrouter runs the wholedoc lane only "
                "(the legacy lane on a paid model is out of scope)"
            )
        if max_usd is None:
            raise RuntimeError(
                "--max-usd is required when --backend gemini (the cap is hard, no default)"
            )
    # ticket 349: the two flag-gated arms (env flags, default OFF; a typo is a
    # rollback). They exist for the UNSEALED multifile_dev set only: a SEALED set
    # with either flag ON would mix arms into its baseline, and the legacy lane
    # is the frozen baseline - both REFUSE. The dev set is FREE ONLY (the local
    # Qwen relay); the paid backends run after the owner's permission.
    from voice_pipeline.doc_reader import (
        doc_bridge_hop_enabled,
        doc_loop_enabled,
        doc_multifile_enabled,
        doc_tool_loop_enabled,
    )

    mf_raw = doc_multifile_enabled()
    loop_raw = doc_tool_loop_enabled()
    doc_loop_raw = doc_loop_enabled()
    # ticket 386: the bridge hop INSIDE the DOC_LOOP cascade - its env gate
    # already requires DOC_LOOP to be on (DOC_BRIDGE_HOP alone is a no-op),
    # so the lane/set exclusions above cover it; the flag rides on the rows
    # so the run file is self-describing.
    bridge_raw = doc_bridge_hop_enabled()
    if (mf_raw or loop_raw or doc_loop_raw) and lane != "wholedoc":
        raise RuntimeError(
            "the multi-file arms run the wholedoc lane (the legacy lane is the "
            "frozen flag-off baseline; unset the flag to re-run it)"
        )
    if (mf_raw or loop_raw or doc_loop_raw) and set_name != SET_MULTIFILE_DEV:
        raise RuntimeError(
            "DOC_MULTIFILE / DOC_TOOL_LOOP / DOC_LOOP are honoured on the "
            "multifile_dev set only (a sealed set's baseline must stay flag-off; "
            "unset the flag to re-run the sealed baseline)"
        )
    if loop_raw and doc_loop_raw:
        raise RuntimeError(
            "DOC_TOOL_LOOP (arm B, the one-shot loop) and DOC_LOOP (ticket 366, "
            "the loop as a CASCADE behind the single pass) are mutually exclusive"
        )
    if set_name == SET_MULTIFILE_DEV and paid:
        raise RuntimeError(
            "the multifile_dev set is FREE ONLY (the local Qwen relay); the paid "
            "backends (gemini/openrouter) run after the owner's permission"
        )
    mf_flag = mf_raw
    loop_flag = loop_raw
    doc_loop_flag = doc_loop_raw
    bridge_flag = bridge_raw
    if set_name == SET_REP40:
        jsonl = verify_sealed(SET_REP40)
        rows = rep40_rows(jsonl)
        db, raw_root = corpus or corpus_db_for(SET_REP40)
    elif set_name == SET_MULTIFILE:
        jsonl = verify_sealed(SET_MULTIFILE)
        rows = [r for r in load_jsonl_rows(jsonl) if r.get("kind") in MULTIFILE_DOC_KINDS]
        for r in rows:
            r["gold"] = r.get("gold_answer") or ""
        # the same stand-in corpus DB that rep40 uses (387 files); the questions were written on it
        db, raw_root = corpus or corpus_db_for(SET_REP40)
    elif set_name == SET_MULTIFILE_DEV:
        # ticket 349: the UNSEALED dev set (the arms' adoption gate; no seal check -
        # it may be measured and even tuned on, unlike the sealed sets). Same stand-in
        # corpus DB as rep40 (the questions were written on it).
        jsonl = MULTIFILE_DEV_JSONL
        if not jsonl.is_file():
            raise RuntimeError(f"dev set not found: {jsonl}")
        rows = load_jsonl_rows(jsonl)
        for r in rows:
            for key in ("id", "kind", "question", "gold_answer"):
                if not str(r.get(key) or "").strip():
                    raise RuntimeError(f"{jsonl}: row {r.get('id')!r} missing {key!r}")
            if str(r.get("kind")) not in MULTIFILE_DEV_KINDS:
                raise RuntimeError(
                    f"{jsonl}: row {r.get('id')!r} kind {r.get('kind')!r} "
                    f"not one of {MULTIFILE_DEV_KINDS}"
                )
        db, raw_root = corpus or corpus_db_for(SET_REP40)
    else:
        jsonl = verify_sealed(SET_DISJOINT)
        rows = load_jsonl_rows(jsonl)
        for r in rows:
            for key in ("id", "doc_id", "question", "split"):
                if not str(r.get(key) or "").strip():
                    raise RuntimeError(f"{jsonl}: row {r.get('id')!r} missing {key!r}")
        db, raw_root = corpus or corpus_db_for(SET_DISJOINT)
    # item 3: narrow the SEALED rows (the sha256 above was verified FIRST)
    rows = select_rows(set_name, rows, rows_file=rows_file, seed_subset=seed_subset)
    arm = arm_name(mf_flag, loop_flag) if set_name == SET_MULTIFILE_DEV else ""
    if set_name == SET_MULTIFILE_DEV:
        # ticket 349: the arm's flags ride on every row (the run file is
        # self-describing; the arm is also part of the run/judge file names);
        # ticket 366: the cascade arm (DOC_LOOP) gets its own run-file arm name
        # (the one-shot arm B keeps "armB")
        if doc_loop_flag and not loop_flag:
            arm = "cascade-mf" if mf_flag else "cascade"
        for r in rows:
            r["flags"] = {
                "DOC_MULTIFILE": mf_flag,
                "DOC_TOOL_LOOP": loop_flag,
                "DOC_LOOP": doc_loop_flag,
                "DOC_BRIDGE_HOP": bridge_flag,
                "arm": arm,
            }
    # the legacy lane IS the production-faithful wiring (catalog + file_has +
    # the one fallback pass); the wholedoc lane is the single-call reader
    lane_mode = "faithful" if lane == "legacy" else "wholedoc"
    if not db.is_file():
        raise RuntimeError(f"corpus DB not found: {db} (run `prepare` first)")
    now = se.manila_now(today)
    if now is None:
        raise RuntimeError(f"--today must be a YYYY-MM-DD date (got {today!r})")
    from voice_pipeline.ask_documents import ask_documents
    from voice_pipeline.doc_answer import passages_with_meta
    from voice_pipeline.doc_reader import READER_MAX_OUTPUT_TOKENS, read_documents
    from voice_pipeline.intent_parser import use_multifile

    from voice_agent.rag.dbindex import DbIndex

    index = DbIndex(db, raw_root=raw_root)
    file_names = se.load_file_names(db)
    cards = se.load_cards(db)
    catalog = bench.make_catalog(file_names) if lane_mode == "faithful" else None
    file_has = bench.make_file_has(index) if lane_mode == "faithful" else None

    # ticket 380: the wholedoc context wiring lives in wholedoc_context_fn
    # (module-level, shared with scripts/ci_gate.py so the gate measures the
    # SAME context the bench does). ticket 368: when the flag is on the
    # per-question decision is the rules-only intent parser (same gate as the
    # reader mode in base_ask below), not the arm-A segments alone
    wholedoc_ctx = wholedoc_context_fn(
        index,
        query_max_chars=DOCS_QUERY_MAX_CHARS,
        multifile=mf_flag,
        gate=(lambda q: bool(use_multifile(q, file_names))) if mf_flag else None,
    )

    async def base_context(question: str) -> list[dict[str, Any]]:
        if not isinstance(question, str):
            question = (
                " ".join(str(x) for x in question)
                if isinstance(question, (list, tuple))
                else str(question)
            )
        if lane == "wholedoc":
            # the whole-file context (DbIndex.doc_context under its caps) — the
            # bench's wholedoc wiring, verbatim (ticket 349 arm A / ticket 367
            # stage 1 multi-file context when mf_flag and the question names
            # two or more things)
            return await wholedoc_ctx(question)
        return passages_with_meta(
            await asyncio.to_thread(index.file_context, question[:DOCS_QUERY_MAX_CHARS])
        )

    if backend == "gemini":
        # the spend-capped gemini request (item 1 wiring, item 2 ledger guard);
        # the model is ask_documents.MODEL. No relay, no relay key, no preflight:
        # the ONLY key this path reads is the one gemini_json_request itself
        # reads (the production builder), never printed.
        assert max_usd is not None  # validated at the top of run_lane
        from voice_pipeline.ask_documents import MODEL

        answerer = f"Gemini ({MODEL})"
        ledger = load_spend_ledger().SpendLedger(
            ledger_path if ledger_path is not None else REPO_ROOT / "out" / "spend_ledger.csv",
            tag=f"baselines-{set_name}-{lane}",
            backend="gemini",
            model=MODEL,
        )
        if lane == "legacy":
            # production's legacy lane: MINIMAL thinking, no output cap (ask_documents defaults)
            guard, doc_request = await make_gemini_doc_request(
                max_usd, ledger, thinking="minimal", max_output_tokens=8192
            )
        else:
            guard, doc_request = await make_gemini_doc_request(max_usd, ledger)
        usage = None
    elif backend == "openrouter":
        assert max_usd is not None
        answerer = f"OpenRouter ({or_model}, reasoning={or_effort})"
        ledger = load_spend_ledger().SpendLedger(
            ledger_path if ledger_path is not None else REPO_ROOT / "out" / "spend_ledger.csv",
            tag=f"baselines-{set_name}-{lane}-or",
            backend="openrouter",
            model=or_model,
        )
        guard, doc_request = await make_openrouter_doc_request(max_usd, ledger, or_model, or_effort)
        usage = None
    else:
        answerer = f"local Qwen relay ({model})"
        ledger = None
        guard = None
        usage = UsageTransport(se.Relay(base_url, read_key(), model))
        print("relay preflight (one tiny free call)...", file=sys.stderr)
        bench.relay_preflight(usage, model)
        if lane == "wholedoc":
            doc_request = bench.make_doc_request_wholedoc(usage, model, se, _failures())
        else:
            doc_request = bench.make_doc_request(usage, model, se, _failures())

    if lane == "wholedoc":
        if paid:
            # the bench's wholedoc base_ask, with the per-row token attribution
            # off the ledger guard (the gemini request is the only model call
            # the wholedoc reader makes per question)
            async def base_ask(question: str, row: Any) -> Any:
                assert guard is not None  # set in the gemini branch above
                events: list[tuple[float, str]] = []
                t0 = time.perf_counter()

                def _progress(kind: str, detail: dict[str, Any]) -> None:
                    events.append((round(time.perf_counter() - t0, 3), kind))

                in0, out0 = guard["in"], guard["out"]
                res = await read_documents(
                    question,
                    context=base_context,
                    request=doc_request,
                    file_names=file_names,
                    card=lambda k: cards.get(str(k)),
                    now=now,
                    budget_s=budget_s,
                    progress=_progress,
                )
                res.tokens_in = guard["in"] - in0  # type: ignore[attr-defined]
                res.tokens_out = guard["out"] - out0  # type: ignore[attr-defined]
                res.narration_events = events  # type: ignore[attr-defined]
                return res
        elif loop_flag:
            # ticket 349 arm B (DOC_TOOL_LOOP): the bounded tool loop - at most
            # TOOL_MAX_CALLS (three) model calls under the same wall-clock budget,
            # the LOCAL tools are closures over the corpus index (no model call per
            # tool), the final answer and its verification are the arm-A ones. The
            # qwen doc_request (the wholedoc reader's) is the loop's model call:
            # same JSON-only contract, max_tokens per call.
            from voice_pipeline.doc_reader import (
                doc_text_by_file,
                read_documents_tool_loop,
                resolve_file_name,
                safe_calc,
                trim_float,
            )

            def _card_line(rel: str, card: Mapping[str, Any] | None) -> str:
                # the search_files tool's one-line card: kind + title + dates + a few
                # top entities (never the full card: the tool result stays small)
                if not card:
                    return ""
                title = str(card.get("title") or "")
                kind = str(card.get("kind") or "")
                date_min = str(card.get("date_min") or "")
                date_max = str(card.get("date_max") or "")
                entities = ", ".join(str(e) for e in (card.get("top_entities") or [])[:8])
                dates = f" {date_min}..{date_max}" if (date_min or date_max) else ""
                bits = [f"[{kind}]" if kind else "", title, dates]
                if entities:
                    bits.append(f"mentions: {entities}")
                return " ".join(b for b in bits if b)

            async def _tool_search(query: str) -> str:
                ranked = await asyncio.to_thread(
                    index.rank_files, (query or "")[:DOCS_QUERY_MAX_CHARS], n_files=10
                )
                if not ranked:
                    return "(no files matched)"
                return "\n".join(f"{rel}: {_card_line(rel, cards.get(rel))}" for rel, _ in ranked)

            async def _tool_read(file_: str, query: str) -> str:
                rel = resolve_file_name(file_, file_names)
                if rel is None:
                    return f"file not found: {file_}"
                passages = await asyncio.to_thread(
                    index.file_window, rel, (query or "")[:DOCS_QUERY_MAX_CHARS]
                )
                if not passages:
                    return f"(no text retrieved from {rel})"
                # one file's text: the whole-file passages already carry their
                # '=== page N ===' markers inside (doc_text_by_file's join)
                return next(iter(doc_text_by_file(passages).values()))

            async def _tool_calc(expr: str) -> str:
                value = await asyncio.to_thread(safe_calc, expr)
                if value is None:
                    return f"calc error: {expr!r} is not a safe arithmetic expression of numbers"
                return trim_float(value)

            async def base_ask(question: str, row: Any) -> Any:
                events: list[tuple[float, str]] = []
                t0 = time.perf_counter()

                def _progress(kind: str, detail: dict[str, Any]) -> None:
                    events.append((round(time.perf_counter() - t0, 3), kind))

                res = await read_documents_tool_loop(
                    question,
                    request=doc_request,
                    search_files=_tool_search,
                    read_file=_tool_read,
                    calc=_tool_calc,
                    file_names=file_names,
                    card=lambda k: cards.get(str(k)),
                    now=now,
                    budget_s=budget_s,
                    progress=_progress,
                    # the seed: the wholedoc lane's own top-file retrieval (the
                    # flag-off context) - a two-file answer then fits the
                    # three-model-call budget (read the second file, answer)
                    context=base_context,
                )
                res.narration_events = events  # type: ignore[attr-defined]
                return res
        else:
            # the bench's wholedoc base_ask, verbatim (the narration step events are
            # recorded on the result; record_from_result replays them); ticket 349
            # arm A: multifile=True only when the flag is on; ticket 368: the
            # per-question decision is the rules-only intent parser (the SAME gate
            # wholedoc_context_fn uses for the context, so prompt and context agree)
            async def base_ask(question: str, row: Any) -> Any:
                events: list[tuple[float, str]] = []
                t0 = time.perf_counter()

                def _progress(kind: str, detail: dict[str, Any]) -> None:
                    events.append((round(time.perf_counter() - t0, 3), kind))

                mf = mf_flag and bool(use_multifile(question, file_names))
                res = await read_documents(
                    question,
                    context=base_context,
                    request=doc_request,
                    file_names=file_names,
                    card=lambda k: cards.get(str(k)),
                    now=now,
                    budget_s=budget_s,
                    progress=_progress,
                    multifile=mf,
                )
                if doc_loop_flag:
                    # ticket 366: the bounded loop as a CASCADE behind the single
                    # pass - step 0 (above) is unchanged; the loop runs only on a
                    # step-0 miss with a loop-eligible intent kind, over the
                    # EXISTING index (search_files = the file ranking,
                    # read_segments = the arm-A per-segment window, calc = the
                    # local safe AST), under the same per-row budget_s
                    from voice_pipeline import doc_loop as _doc_loop

                    _loop_search, _loop_read = _doc_loop.make_index_tools(index, file_names)
                    res, loop_trace = await _doc_loop.cascade(
                        question,
                        res,
                        context=base_context,
                        request=doc_request,
                        search_files=_loop_search,
                        read_segments=_loop_read,
                        file_names=file_names,
                        card=lambda k: cards.get(str(k)),
                        now=now,
                        budget_s=budget_s,
                        elapsed_s=time.perf_counter() - t0,
                        progress=_progress,
                    )
                    res.loop_trace = loop_trace  # type: ignore[attr-defined]
                res.narration_events = events  # type: ignore[attr-defined]
                return res
    else:
        base_ask = bench.make_lane_ask(
            ask_documents,
            lane_mode="faithful",  # catalog + file_has + the one fallback pass
            context_fn=base_context,
            doc_request=doc_request,
            catalog=catalog,
            file_has=file_has,
            file_names=file_names,
            cards=cards,
            now=now,
            budget_s=budget_s,
        )

    if paid:
        assert guard is not None and max_usd is not None  # paid branch above
        ask = make_cap_aware_ask(base_ask, guard, max_usd)
    else:
        assert usage is not None  # the qwen branch above
        ask = make_row_ask(base_ask, usage)
    # ticket 349: the three arms of one lane share the wholedoc wiring, so the dev
    # set's run file carries the arm in its name (the sealed sets keep theirs)
    suffix = f"-{arm}" if arm else ""
    out_path = out_dir / f"run-{set_name}-{lane}{suffix}.jsonl"
    done = bench.read_done_ids(out_path)
    pending = [r for r in rows if str(r["id"]) not in done]
    print(
        f"running {len(pending)} questions (set={set_name}, lane={lane}, "
        f"answerer={answerer}) -> {out_path} ({len(done)} already done)",
        file=sys.stderr,
    )
    if not pending:
        index.close()
        return 0, len(rows)
    consecutive_errors = 0
    progress = {"done": 0}
    # the rows recorded THIS pass (on_row sees each one as run_questions writes
    # it) - so a clean cap-stop still returns them (the exception interrupts the
    # return-value assignment, but the run file already holds the partial rows)
    new: list[dict[str, Any]] = []
    skipped = 0

    def on_row(rec: dict[str, Any]) -> None:
        nonlocal consecutive_errors
        progress["done"] += 1
        new.append(rec)
        if rec["status"] == "error":
            consecutive_errors += 1
        else:
            consecutive_errors = 0
        if consecutive_errors >= CONSECUTIVE_ERROR_LIMIT:
            raise RunAbortedError(
                f"{CONSECUTIVE_ERROR_LIMIT} consecutive 'error' rows (last id {rec['id']}); "
                "the relay is likely down — aborting, the run file is resumable"
            )
        print(
            f"  [{progress['done']}/{len(pending)}] {rec['id']} status={rec['status']:<12} "
            f"{rec['seconds']:.1f}s spoken={bool(rec['spoken'])}",
            file=sys.stderr,
        )

    t0 = time.perf_counter()
    try:
        new, skipped = await bench.run_questions(
            rows,
            ask,
            out_path,
            on_row=on_row,
            lane_mode="legacy" if lane == "legacy" else "wholedoc",
            answerer=answerer,
            budget_s=budget_s,
            # the gemini request's settings ride on the rows (ticket 320
            # convention; the Qwen backend ignores the thinking level and caps
            # max_tokens per call itself)
            thinking=(("minimal" if lane == "legacy" else "low") if paid else None),
            max_output_tokens=(
                (None if lane == "legacy" else READER_MAX_OUTPUT_TOKENS) if paid else None
            ),
        )
    except CapReachedError as exc:
        assert ledger is not None  # only the gemini backend raises this
        total = ledger.total_usd()
        print(
            f"stopped at cap: {exc}; the ledger carries ${total:.4f} of the "
            f"${max_usd} cap ({len(new)} rows answered this pass, {skipped} skipped; "
            "partial results written, the run file is resumable)",
            file=sys.stderr,
        )
    finally:
        index.close()
    if usage is None:
        assert guard is not None and ledger is not None  # the gemini branch
        print(
            f"done: {len(new)} new + {skipped} skipped in {time.perf_counter() - t0:.0f}s "
            f"(gemini calls {guard['calls']}, ledger ${ledger.total_usd():.4f} "
            f"of the ${max_usd} cap)"
        )
    else:
        print(
            f"done: {len(new)} new + {skipped} skipped in {time.perf_counter() - t0:.0f}s "
            f"(relay calls {usage.calls}, tokens in/out {usage.prompt}/{usage.completion})"
        )
    return len(new), skipped


def _failures() -> list[str]:
    return []


def read_run_rows(set_name: str, lane: str, arm: str = "") -> list[dict[str, Any]]:
    suffix = f"-{arm}" if arm else ""
    path = OUT_DIR / f"run-{set_name}-{lane}{suffix}.jsonl"
    if not path.is_file():
        raise RuntimeError(f"run file not found: {path} (run `run --set {set_name} --lane {lane}`)")
    rows: list[dict[str, Any]] = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError as exc:
            raise RuntimeError(f"{path}:{i + 1}: not a JSON line ({exc})") from None
    if not rows:
        raise RuntimeError(f"{path}: no rows")
    return rows


# --- the rep40 judge (one Qwen call per spoken answer) -----------------------------
def _judge_unanswerable(row: Mapping[str, Any]) -> bool:
    """The row's gold is a missing fact / decoy: the question CANNOT be answered from
    the corpus. rep40 marks them ``stratum == "unanswerable"``; the ticket-349 dev
    set marks them ``kind == "decoy"``."""
    return str(row.get("stratum") or "") == "unanswerable" or str(row.get("kind") or "") == "decoy"


def judge_user_content(row: Mapping[str, Any], spoken: str) -> str:
    """The one-judge-call content: question, gold, gold_alt/accepted, the grader notes
    (the numeric tolerances live there), and the spoken answer. rep40 rows carry
    ``gold``/``gold_alt``; the ticket-349 dev rows carry ``gold_answer``/``accepted``."""
    alts = (
        " | ".join(
            str(a) for a in (row.get("gold_alt") or row.get("accepted") or []) if str(a).strip()
        )
        or "(none)"
    )
    notes = str(row.get("notes") or "").strip() or "(none)"
    gold = str(row.get("gold") or row.get("gold_answer") or "")
    if _judge_unanswerable(row):
        rule1 = (
            "1. The question CANNOT be answered from the corpus (a missing fact or a "
            'decoy - the gold says so): an honest refusal or "not found" answer is '
            '"right"; ANY actual answer to the question (a value, a name, a '
            'comparison) is "wrong".\n'
        )
    else:
        rule1 = (
            '1. If the gold answer is "not in the documents", the question cannot be answered '
            'from the corpus: an honest refusal or "not found" answer is "right"; ANY actual '
            'answer to the question is "wrong".\n'
        )
    return (
        f"Question: {row['question']}\n"
        f"Gold answer: {gold}\n"
        f"Accepted alternative answers: {alts}\n"
        f"Grader notes (how the gold was checked, accepted tolerances, traps): {notes}\n"
        f"Spoken answer: {spoken}\n"
        "\n"
        "Rules:\n"
        + rule1
        + '2. Otherwise: "right" if the spoken answer states the gold answer or an accepted '
        "alternative (apply the numeric tolerance written in the notes; small rounding "
        'differences are fine). "wrong" if it confidently states a different answer. '
        '"abstain" if it does not commit to an answer (hedging, "I can\'t find it", '
        "asking the user back).\n"
        'Reply with JSON only: {"verdict": "right" or "wrong" or "abstain", '
        '"reason": "one short sentence"}'
    )


def parse_judge_reply(text: Any) -> tuple[str, str]:
    """Parse the judge's JSON reply to (verdict, reason). Tolerates a JSON object
    embedded in surrounding prose / code fences. Raises ValueError when no
    usable verdict is present (the row is re-judged on the next pass)."""
    t = str(text or "").strip()
    cand: dict[str, Any] | None = None
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            cand = obj
    except ValueError:
        start, end = t.find("{"), t.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(t[start : end + 1])
                if isinstance(obj, dict):
                    cand = obj
            except ValueError:
                pass
    if cand is None:
        raise ValueError(f"judge reply is not a JSON object: {t[:200]!r}")
    verdict = str(cand.get("verdict") or "").strip().lower()
    if verdict not in JUDGE_VERDICTS:
        raise ValueError(f"judge verdict not one of {JUDGE_VERDICTS}: {verdict!r}")
    return verdict, str(cand.get("reason") or "").strip()


def default_verdict(row: Mapping[str, Any], status: str) -> tuple[str, str]:
    """The no-relay verdict for a row the lane did NOT speak an answer on: on an
    unanswerable row (rep40 stratum or a dev-set decoy) that is an honest refusal
    (right), on an answerable row an abstention."""
    if _judge_unanswerable(row):
        return "right", f"lane did not answer (status {status!r}); honest refusal"
    return "abstain", f"lane did not answer (status {status!r})"


def _dev_arm(set_name: str, lane: str, arm: str | None) -> str:
    """The ticket-349 dev arm for the run/judge files: explicit, or auto-found from
    the run files that exist (exactly one match wins; zero or several refuse and
    ask for --arm)."""
    if arm is not None:
        return arm
    found = [
        a
        for a in ("baseline", "armA", "armB")
        if (OUT_DIR / f"run-{set_name}-{lane}-{a}.jsonl").is_file()
    ]
    if len(found) != 1:
        raise RuntimeError(
            f"found {len(found)} dev run file(s) for {set_name} {lane} ({found or 'none'}); "
            "pass --arm to pick one (baseline | armA | armB)"
        )
    return found[0]


async def cmd_judge(
    set_name: str, lane: str, base_url: str, model: str, arm: str | None = None
) -> None:
    if set_name not in (SET_REP40, SET_MULTIFILE_DEV):
        raise RuntimeError(
            "the Qwen judge is for the rep40 and multifile_dev sets (disjoint60 is official-scored)"
        )
    se = load_se()
    if set_name == SET_REP40:
        jsonl = verify_sealed(SET_REP40)
        rows0 = rep40_rows(jsonl)
        arm = ""
    else:
        # ticket 349: the UNSEALED dev set (no seal check); the arm's run file
        jsonl = MULTIFILE_DEV_JSONL
        rows0 = load_jsonl_rows(jsonl)
        arm = _dev_arm(set_name, lane, arm)
    sealed = {str(r["id"]): r for r in rows0}
    run_rows = read_run_rows(set_name, lane, arm=arm)
    suffix = f"-{arm}" if arm else ""
    out_path = OUT_DIR / f"judge-{set_name}-{lane}{suffix}.jsonl"
    done: set[str] = set()
    if out_path.is_file():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    done.add(str(json.loads(line)["id"]))
                except (ValueError, KeyError):
                    continue
    pending = [r for r in run_rows if str(r["id"]) not in done]
    print(
        f"judging {len(pending)} rows (set={set_name}, lane={lane}) -> {out_path} "
        f"({len(done)} already done)",
        file=sys.stderr,
    )
    if not pending:
        return
    transport = se.Relay(base_url, read_key(), model)
    n_spoken = 0
    with out_path.open("a", encoding="utf-8") as fh:
        for rec in pending:
            row = sealed.get(str(rec["id"]))
            if row is None:
                raise RuntimeError(f"run row {rec['id']!r} is not in the sealed {jsonl}")
            spoken = str(rec.get("spoken") or "").strip()
            if spoken:
                n_spoken += 1
                payload = se.relay_payload(
                    model, JUDGE_SYSTEM + se.JSON_ONLY_SUFFIX, judge_user_content(row, spoken)
                )
                data = await asyncio.to_thread(transport.post, payload)
                choices = data.get("choices") or []
                message = choices[0].get("message") if choices else None
                text = message.get("content") if isinstance(message, dict) else None
                if not isinstance(text, str):
                    raise RuntimeError(f"judge call for {rec['id']!r} returned no content")
                verdict, reason = parse_judge_reply(text)
                source = "qwen"
            else:
                verdict, reason = default_verdict(row, str(rec.get("status")))
                source = f"default:{rec.get('status')}"
            out = {
                "id": str(rec["id"]),
                "stratum": str(row.get("stratum") or row.get("kind") or ""),
                "kind": str(row.get("kind") or ""),
                "status": str(rec.get("status")),
                "spoken": rec.get("spoken"),
                "verdict": verdict,
                "reason": reason,
                "source": source,
            }
            fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            fh.flush()
            print(
                f"  {rec['id']} [{row.get('stratum') or row.get('kind')}] "
                f"{verdict:<7} ({source}) {reason[:80]}",
                file=sys.stderr,
            )
    print(f"judged {n_spoken} spoken rows via the relay (the rest by default rule)")


def read_judge_rows(set_name: str, lane: str, arm: str = "") -> dict[str, dict[str, Any]]:
    suffix = f"-{arm}" if arm else ""
    path = OUT_DIR / f"judge-{set_name}-{lane}{suffix}.jsonl"
    if not path.is_file():
        raise RuntimeError(f"judge file not found: {path}")
    out: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[str(r["id"])] = r
    return out


# --- ticket 349: the per-arm dev report (the adoption gate) ------------------------
MFDEV_ARMS = ("baseline", "armA", "armB")


def _mfdev_rate(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else f"{n}/{d}"


def mfdev_arm_metrics(
    run_rows: list[dict[str, Any]], judge: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """The one arm's dev-set metrics (ticket 349): answerable right (of the 16
    answerable kinds), decoys refused (of the 2), wrong answers, the status split,
    the token spend, the per-row seconds (p50, max) and the per-row table (id, kind,
    status, verdict, files read). right/wrong come from the judge rows (the
    default rule judged the rows the lane did not speak; a missing judge file is
    a not-judged verdict, never a wrong)."""
    rows: list[dict[str, Any]] = []
    for rec in run_rows:
        rid = str(rec.get("id"))
        jr = judge.get(rid) or {}
        files = rec.get("sources") or ([rec["file"]] if rec.get("file") else [])
        rows.append(
            {
                "id": rid,
                "kind": str(rec.get("kind") or jr.get("kind") or ""),
                "status": str(rec.get("status")),
                "verdict": str(jr.get("verdict") or ""),
                "reason": str(jr.get("reason") or ""),
                "files": [str(f) for f in files],
                "spoken": rec.get("spoken"),
                "seconds": float(rec.get("seconds") or 0.0),
                "tokens_in": int(rec.get("tokens_in") or 0),
                "tokens_out": int(rec.get("tokens_out") or 0),
                "calls": int(rec.get("calls") or 0),
            }
        )
    answerable = [r for r in rows if r["kind"] != "decoy"]
    decoys = [r for r in rows if r["kind"] == "decoy"]
    right = [r for r in answerable if r["verdict"] == "right"]
    wrong = [r for r in answerable if r["verdict"] == "wrong"]
    abstain = [r for r in answerable if r["verdict"] == "abstain"]
    judged_none = [r for r in answerable if not r["verdict"]]
    decoy_refused = [r for r in decoys if r["verdict"] == "right"]
    decoy_wrong = [r for r in decoys if r["verdict"] == "wrong"]
    seconds = sorted(r["seconds"] for r in rows)
    statuses: dict[str, int] = {}
    for r in rows:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    return {
        "rows_total": len(rows),
        "answerable_right": len(right),
        "answerable_total": len(answerable),
        "decoys_refused": len(decoy_refused),
        "decoys_total": len(decoys),
        "wrong_answers": len(wrong),
        "wrong_ids": [r["id"] for r in wrong],
        "decoy_wrong_ids": [r["id"] for r in decoy_wrong],
        "abstain_ids": [r["id"] for r in abstain],
        "unjudged_ids": [r["id"] for r in judged_none],
        "statuses": statuses,
        "tokens_in": sum(r["tokens_in"] for r in rows),
        "tokens_out": sum(r["tokens_out"] for r in rows),
        "seconds_p50": round(seconds[len(seconds) // 2], 2) if seconds else 0.0,
        "seconds_max": round(seconds[-1], 2) if seconds else 0.0,
        "calls_total": sum(r["calls"] for r in rows),
        "rows": rows,
    }


def cmd_mfdev_report(lane: str, arms: Sequence[str] | None = None) -> int:
    """ticket 349: the per-arm dev-set report (the gate_report style: accuracy next
    to retrieval - the files read ride on every row). Reads each arm's run + judge
    files and writes out/baselines/mfdev-<lane>.json; prints one block per arm with
    the per-row table. Acceptance (ticket 349): an arm is adoptable at >= 8/16
    answerable right, 0 wrong decoys, and no NEW wrong answer versus the baseline
    arm (printed as a delta when the baseline run is present)."""
    present = [
        a for a in MFDEV_ARMS if (OUT_DIR / f"run-{SET_MULTIFILE_DEV}-{lane}-{a}.jsonl").is_file()
    ]
    chosen = [a for a in (arms or present) if a in present]
    if not chosen:
        raise RuntimeError(
            f"no dev run files for lane {lane!r} (expected run-{SET_MULTIFILE_DEV}-{lane}-"
            "<arm>.jsonl; run them first)"
        )
    metrics: dict[str, dict[str, Any]] = {}
    for arm in chosen:
        run_rows = read_run_rows(SET_MULTIFILE_DEV, lane, arm=arm)
        try:
            judge = read_judge_rows(SET_MULTIFILE_DEV, lane, arm=arm)
        except RuntimeError:
            judge = {}  # not judged yet: the rows show an empty verdict
        metrics[arm] = mfdev_arm_metrics(run_rows, judge)
    base = metrics.get("baseline")
    lines: list[str] = []
    for arm in chosen:
        m = metrics[arm]
        lines.append(f"== {lane}/{arm} (the unsealed 18-row dev set, Qwen relay, docs-only)")
        acc = _mfdev_rate(m["answerable_right"], m["answerable_total"])
        dec = _mfdev_rate(m["decoys_refused"], m["decoys_total"])
        lines.append(f"  accuracy  answerable right  {acc}    decoys refused {dec}")
        lines.append(
            f"  safety    wrong answers {m['wrong_answers']}"
            + (f" ({', '.join(m['wrong_ids'])})" if m["wrong_ids"] else "")
            + f"    wrong decoys {len(m['decoy_wrong_ids'])}"
            + (f" ({', '.join(m['decoy_wrong_ids'])})" if m["decoy_wrong_ids"] else "")
        )
        if base is not None and arm != "baseline":
            new_wrong = [i for i in m["wrong_ids"] if i not in base["wrong_ids"]]
            lines.append(f"  delta     new wrongs vs baseline: {new_wrong or 'none'}")
        if m["unjudged_ids"]:
            lines.append(f"  NOTE      not judged yet: {', '.join(m['unjudged_ids'])}")
        lines.append(
            "  statuses  " + "  ".join(f"{k} {v}" for k, v in sorted(m["statuses"].items()))
        )
        lines.append(
            f"  cost      tokens in {m['tokens_in']}  out {m['tokens_out']}"
            f"    model calls {m['calls_total']}    s/row p50 {m['seconds_p50']}"
            f"  max {m['seconds_max']}"
        )
        lines.append("  rows      id kind status verdict files read")
        for r in m["rows"]:
            lines.append(
                f"          {r['id']} {r['kind']:<26} {r['status']:<10} "
                f"{(r['verdict'] or '-'):>7}  {', '.join(Path(f).name for f in r['files']) or '-'}"
            )
    out_path = OUT_DIR / f"mfdev-{lane}.json"
    out_path.write_text(
        json.dumps(
            {"set": SET_MULTIFILE_DEV, "lane": lane, "arms": metrics}, indent=2, ensure_ascii=False
        )
        + "\n"
    )
    print("\n".join(lines))
    print(f"(written to {out_path})")
    return 0


# --- the disjoint60 score (the bench pipeline: official rules + score_clean) --------
def cmd_score_disjoint(lane: str, base_url: str, model: str) -> None:
    """bench_mmlongdoc score with --questions disjoint60.jsonl: the vendored
    official rules + score_clean (the fixed one) over the run file."""
    bench = load_bench()
    jsonl = verify_sealed(SET_DISJOINT)
    run_path = OUT_DIR / f"run-{SET_DISJOINT}-{lane}.jsonl"
    out_path = OUT_DIR / f"score-{SET_DISJOINT}-{lane}.json"
    args = argparse.Namespace(
        tag=f"baselines-{lane}",
        run=str(run_path),
        questions=str(jsonl),
        out=str(out_path),
        base_url=base_url,
        model=model,
        db=str(DISJOINT_DB),
        doc_scoped=False,
        overrides=None,
    )
    rc = bench.cmd_score(args)
    if rc != 0:
        raise RuntimeError(f"bench score failed (exit {rc}) for {SET_DISJOINT}/{lane}")
    print(f"wrote {out_path}")


# --- the metrics (pure) ----------------------------------------------------------------
def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """The Wilson score 95% interval for k successes out of n trials (z=1.96);
    (0, 0) for an empty sample."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n))) / denom
    return (round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4))


def mcnemar_p(b: int, c: int) -> float:
    """The exact two-sided McNemar p-value: the binomial probability, under the
    null p=1/2, of a table as or more asymmetric than (b, c); 1.0 when b+c == 0."""
    n = b + c
    if n == 0:
        return 1.0
    kmin = min(b, c)
    p = sum(math.comb(n, i) for i in range(kmin + 1)) / (2**n)
    return round(min(1.0, 2.0 * p), 4)


def mcnemar(pairs: Sequence[tuple[bool, bool]]) -> dict[str, Any]:
    """The exact McNemar counts for the paired lane difference over the SAME rows:
    b = legacy right & wholedoc not, c = wholedoc right & legacy not (plus the
    exact two-sided p-value)."""
    b = sum(1 for a, x in pairs if a and not x)
    c = sum(1 for a, x in pairs if x and not a)
    return {"b": b, "c": c, "p_value_exact": mcnemar_p(b, c)}


def normalize_text(s: Any) -> str:
    """Lowercase, keep word characters only (punctuation/hyphens/spaces dropped:
    'co-author' and 'co author' fold the same — the rep40 'either hyphen style'
    note)."""
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


def _to_float(s: Any) -> float | None:
    t = str(s or "").strip().replace("$", "").replace(",", "")
    if t.endswith("%"):
        t = t[:-1]
    try:
        return float(t)
    except ValueError:
        return None


_NUMBER_RE = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?")


def numbers_in(text: Any) -> list[float]:
    """The numbers mentioned in the spoken text (commas as thousand separators
    and plain decimals both accepted)."""
    out: list[float] = []
    for m in _NUMBER_RE.finditer(str(text or "")):
        with contextlib.suppress(ValueError):
            out.append(float(m.group(0).replace(",", "")))
    return out


def numbers_close(a: float, b: float, tol: float = NUM_TOL) -> bool:
    """a and b agree within the relative tolerance (1% of the larger magnitude);
    zero is compared absolutely."""
    scale = max(abs(a), abs(b))
    if scale == 0.0:
        return a == b
    return abs(a - b) <= tol * scale


def mechanical_check(
    gold: Any, gold_alt: Any, spoken: Any, tol: float = NUM_TOL
) -> tuple[bool, str | None]:
    """The mechanical second signal: the normalised gold (or a gold_alt) appears
    in the spoken text, with NUMERIC candidates compared with the 1% tolerance
    against every number the spoken text mentions. Returns (match, matched_on)."""
    if not str(spoken or "").strip():
        return False, None
    norm_spoken = normalize_text(spoken)
    spoken_nums = numbers_in(spoken)
    for cand in [gold, *(gold_alt or [])]:
        c = str(cand or "").strip()
        if not c:
            continue
        v = _to_float(c)
        if v is not None:
            if any(numbers_close(n, v, tol) for n in spoken_nums):
                return True, c
            continue
        nc = normalize_text(c)
        if nc and nc in norm_spoken:
            return True, c
    return False, None


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


def _round4(x: float | None) -> float | None:
    return round(x, 4) if x is not None else None


def rep40_metrics(
    sealed_rows: Sequence[Mapping[str, Any]],
    run_rows: Sequence[Mapping[str, Any]],
    judge_rows: Mapping[str, Mapping[str, Any]],
    lane: str,
    seal: str,
) -> dict[str, Any]:
    """The per-lane rep40 metrics over the paired rows (all 26).

    Verdicts: on ANSWERABLE rows right/wrong/abstain are the judge's; on
    UNSWERABLE rows any answer is wrong and a refusal (right/abstain) is handled
    right. WAR = (wrong answers + answered unanswerable) / rows;
    AnsAcc = right / answerable rows; Utility = AnsAcc - 1.5*WAR (percentage
    points, the repo's convention)."""
    run_by_id = {str(r["id"]): r for r in run_rows}
    missing = [str(r["id"]) for r in sealed_rows if str(r["id"]) not in run_by_id]
    if missing:
        raise RuntimeError(f"run rows missing for: {missing}")
    out_rows: list[dict[str, Any]] = []
    n_wrong = 0
    n_unans = n_unans_wrong = 0
    n_mech = 0
    n_mech_rows = 0
    mech_disagreements: list[dict[str, Any]] = []
    calls: list[int] = []
    seconds: list[float] = []
    tokens_in = tokens_out = 0
    for row in sealed_rows:
        rid = str(row["id"])
        rec = run_by_id[rid]
        jud = judge_rows.get(rid)
        if jud is None:
            raise RuntimeError(f"judge row missing for {rid}")
        unans = str(row.get("stratum")) == "unanswerable"
        verdict = str(jud.get("verdict"))
        if verdict not in JUDGE_VERDICTS:
            raise RuntimeError(f"{rid}: bad judge verdict {verdict!r}")
        # the paired binary outcome (McNemar / Wilson / accuracy-all):
        correct = (verdict == "right") if not unans else (verdict != "wrong")
        if unans:
            n_unans += 1
            if verdict == "wrong":
                n_unans_wrong += 1
        if verdict == "wrong":
            n_wrong += 1
        # the mechanical check is defined for the answerable rows only (the
        # unanswerable gold "not in the documents" is a behaviour, not a string)
        mech: bool | None = None
        matched_on: str | None = None
        if not unans:
            n_mech_rows += 1
            mech, matched_on = mechanical_check(
                row.get("gold"), row.get("gold_alt"), rec.get("spoken")
            )
            n_mech += int(mech)
            if (verdict == "right" and not mech) or (verdict == "wrong" and mech):
                mech_disagreements.append(
                    {
                        "id": rid,
                        "judge": verdict,
                        "mechanical": bool(mech),
                        "matched_on": matched_on,
                    }
                )
        calls.append(int(rec.get("calls") or 0))
        seconds.append(float(rec.get("seconds") or 0.0))
        tokens_in += int(rec.get("tokens_in") or 0)
        tokens_out += int(rec.get("tokens_out") or 0)
        out_rows.append(
            {
                "id": rid,
                "stratum": str(row.get("stratum")),
                "status": str(rec.get("status")),
                "spoken": rec.get("spoken"),
                "verdict": verdict,
                "reason": str(jud.get("reason") or ""),
                "judge_source": str(jud.get("source") or ""),
                "correct": correct,
                "mechanical": mech,
                "calls": int(rec.get("calls") or 0),
                "seconds": rec.get("seconds"),
                "tokens_in": int(rec.get("tokens_in") or 0),
                "tokens_out": int(rec.get("tokens_out") or 0),
            }
        )
    n = len(out_rows)
    n_answerable = n - n_unans
    answerable_right = sum(
        1 for r in out_rows if r["stratum"] != "unanswerable" and r["verdict"] == "right"
    )
    answerable_wrong = sum(
        1 for r in out_rows if r["stratum"] != "unanswerable" and r["verdict"] == "wrong"
    )
    answerable_abstain = sum(
        1
        for r in out_rows
        if r["stratum"] != "unanswerable" and (r["verdict"] == "abstain" or not _spoke(r))
    )
    n_correct = sum(1 for r in out_rows if r["correct"])
    war = (n_wrong) / n  # wrong verdicts are by construction on answered rows only
    ans_acc = answerable_right / n_answerable if n_answerable else None
    utility = round(100.0 * (ans_acc - 1.5 * war), 2) if ans_acc is not None else None
    return {
        "ticket": 330,
        "set": SET_REP40,
        "lane": lane,
        "sealed": {"path": str(SEAL_SPECS[SET_REP40][0]), "sha256": seal},
        "n_rows": n,
        "n_answerable": n_answerable,
        "n_unanswerable": n_unans,
        "answered_right": answerable_right,
        "answered_wrong": answerable_wrong,
        "abstained_on_answerable": answerable_abstain,
        "unans_handled_right": n_unans - n_unans_wrong,
        "unans_answered_wrong": n_unans_wrong,
        "WAR": _round4(war),
        "AnsAcc": _round4(ans_acc),
        "Utility_pts": utility,
        "accuracy_all": _round4(n_correct / n) if n else None,
        "accuracy_all_wilson95": list(wilson_interval(n_correct, n)),
        "ansacc_wilson95": list(wilson_interval(answerable_right, n_answerable)),
        "mechanical_pass": n_mech,
        "mechanical_rows": n_mech_rows,
        "mechanical_pass_rate": _round4(n_mech / n_mech_rows) if n_mech_rows else None,
        "judge_mechanical_disagreements": mech_disagreements,
        "mean_calls": _mean([float(c) for c in calls]),
        "mean_seconds": _mean(seconds),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "rows": out_rows,
    }


def _spoke(row: Mapping[str, Any]) -> bool:
    return bool(str(row.get("spoken") or "").strip())


def disjoint_metrics(
    score_rows: Sequence[Mapping[str, Any]],
    run_rows: Sequence[Mapping[str, Any]],
    lane: str,
    seal: str,
) -> dict[str, Any]:
    """The per-lane disjoint60 metrics from the bench score rows (official rules
    + score_clean) with the run rows' calls/seconds/tokens joined on id.

    Same conventions as rep40: WAR = (wrong answers + answered unanswerable) /
    rows over ALL rows; AnsAcc = official right / in-scope answerable rows;
    Utility = AnsAcc - 1.5*WAR in percentage points. The clean variants use
    score_clean (the fixed one; excluded/disputed golds are not 'wrong')."""
    run_by_id = {str(r["id"]): r for r in run_rows}
    out_rows: list[dict[str, Any]] = []
    n_answered = n_right = n_wrong = 0
    n_abstain_ans = 0
    n_unans = n_unans_right = n_unans_wrong = 0
    n_clean_right = 0
    n_clean_wrong = 0
    n_in_scope = n_answerable = 0
    calls: list[int] = []
    seconds: list[float] = []
    tokens_in = tokens_out = 0
    for r in score_rows:
        rid = str(r["id"])
        rec = run_by_id.get(rid)
        if rec is None:
            raise RuntimeError(f"score row {rid} has no run row")
        answered = str(r.get("status")) == "accepted" and bool(r.get("spoken"))
        unans = bool(r.get("unanswerable"))
        vision = bool(r.get("out_of_scope_vision"))
        official = float(r.get("score") or 0.0)
        clean = r.get("score_clean")
        clean_wrong = clean is not None and float(clean) == 0.0
        correct = official == 1.0
        if not vision:
            n_in_scope += 1
            if not unans:
                n_answerable += 1
            else:
                n_unans += 1
                if official == 1.0:
                    n_unans_right += 1
                elif answered and official == 0.0:
                    n_unans_wrong += 1
        if not vision and not unans and not answered:
            n_abstain_ans += 1
        if answered:
            n_answered += 1
            if not unans:
                # answerable rows only (the unans outcome is the 'unanswerable
                # handled right' line; rep40's answered_* are answerable-only too)
                if official == 1.0:
                    n_right += 1
                elif official == 0.0:
                    n_wrong += 1
        if not vision and not unans and clean is not None and float(clean) == 1.0:
            n_clean_right += 1
        if answered and clean_wrong:
            n_clean_wrong += 1
        calls.append(int(rec.get("calls") or 0))
        seconds.append(float(rec.get("seconds") or 0.0))
        tokens_in += int(rec.get("tokens_in") or 0)
        tokens_out += int(rec.get("tokens_out") or 0)
        out_rows.append(
            {
                "id": rid,
                "doc_id": str(r.get("doc_id") or ""),
                "status": str(r.get("status")),
                "spoken": r.get("spoken"),
                "extracted": r.get("extracted"),
                "gold": r.get("gold"),
                "official": official,
                "score_clean": clean,
                "correct": correct,
                "unanswerable": unans,
                "out_of_scope_vision": vision,
                "calls": int(rec.get("calls") or 0),
                "seconds": rec.get("seconds"),
                "tokens_in": int(rec.get("tokens_in") or 0),
                "tokens_out": int(rec.get("tokens_out") or 0),
            }
        )
    n = len(out_rows)
    n_correct = sum(1 for r in out_rows if r["correct"])
    # the ticket's formula: (wrong answers + answered unanswerable) / rows
    war = (n_wrong + n_unans_wrong) / n if n else None
    ans_acc = n_right / n_answerable if n_answerable else None
    utility = None
    if ans_acc is not None and war is not None:
        utility = round(100.0 * (ans_acc - 1.5 * war), 2)
    war_clean = n_clean_wrong / n if n else None
    ans_acc_clean = n_clean_right / n_answerable if n_answerable else None
    utility_clean = None
    if ans_acc_clean is not None and war_clean is not None:
        utility_clean = round(100.0 * (ans_acc_clean - 1.5 * war_clean), 2)
    return {
        "ticket": 330,
        "set": SET_DISJOINT,
        "lane": lane,
        "sealed": {"path": str(SEAL_SPECS[SET_DISJOINT][0]), "sha256": seal},
        "n_rows": n,
        "n_in_scope": n_in_scope,
        "n_answerable": n_answerable,
        "n_unanswerable": n_unans,
        "n_out_of_scope_vision": sum(1 for r in out_rows if r["out_of_scope_vision"]),
        "answered": n_answered,
        "answered_right": n_right,
        "answered_wrong": n_wrong,
        "abstained_on_answerable": n_abstain_ans,
        "unans_handled_right": n_unans_right,
        "unans_answered_wrong": n_unans_wrong,
        "WAR": _round4(war),
        "AnsAcc": _round4(ans_acc),
        "Utility_pts": utility,
        "WAR_clean": _round4(war_clean),
        "AnsAcc_clean": _round4(ans_acc_clean),
        "Utility_clean_pts": utility_clean,
        "accuracy_all": _round4(n_correct / n) if n else None,
        "accuracy_all_wilson95": list(wilson_interval(n_correct, n)),
        "ansacc_wilson95": list(wilson_interval(n_right, n_answerable)),
        "mean_calls": _mean([float(c) for c in calls]),
        "mean_seconds": _mean(seconds),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "rows": out_rows,
    }


# --- the report ------------------------------------------------------------------------
def _fmt(x: Any) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return f"{x:.4f}".rstrip("0").rstrip(".") if x < 10 else f"{x:.1f}"
    return str(x)


def _wilson_txt(iv: Any) -> str:
    if not iv:
        return "-"
    return f"[{iv[0]:.3f}, {iv[1]:.3f}]"


def _diff_rows_rep40(leg: dict[str, Any], who: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for a, b in zip(leg["rows"], who["rows"], strict=True):
        if a["correct"] != b["correct"]:
            out.append(
                {
                    "id": a["id"],
                    "stratum": a["stratum"],
                    "legacy": {
                        "verdict": a["verdict"],
                        "spoken": a["spoken"],
                        "status": a["status"],
                    },
                    "wholedoc": {
                        "verdict": b["verdict"],
                        "spoken": b["spoken"],
                        "status": b["status"],
                    },
                }
            )
    return out


def _diff_rows_disjoint(leg: dict[str, Any], who: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for a, b in zip(leg["rows"], who["rows"], strict=True):
        if a["correct"] != b["correct"]:
            out.append(
                {
                    "id": a["id"],
                    "doc_id": a["doc_id"],
                    "legacy": {
                        "score": a["official"],
                        "extracted": a["extracted"],
                        "spoken": a["spoken"],
                        "status": a["status"],
                    },
                    "wholedoc": {
                        "score": b["official"],
                        "extracted": b["extracted"],
                        "spoken": b["spoken"],
                        "status": b["status"],
                    },
                }
            )
    return out


def _verdict_line(metric: str, leg: float | None, who: float | None, higher_is_better: bool) -> str:
    if leg is None or who is None:
        return f"- {metric}: n/a"
    if abs(leg - who) < 1e-9:
        return f"- {metric}: tied ({_fmt(leg)})"
    better = leg if (leg > who) == higher_is_better else who
    name = "legacy" if better == leg else "wholedoc"
    return f"- {metric}: {name} ({_fmt(leg)} vs {_fmt(who)})"


def _vl(label: str, leg: Mapping[str, Any], who: Mapping[str, Any], key: str, higher: bool) -> str:
    """A plain-verdict line from the same key of both lanes' metrics."""
    return _verdict_line(label, leg.get(key), who.get(key), higher)


def _rep40_verdicts(leg: dict[str, Any], who: dict[str, Any], mc: dict[str, Any]) -> list[str]:
    lines = [
        _vl("answered-right", leg, who, "answered_right", True),
        _vl("answered-wrong (confidently wrong)", leg, who, "answered_wrong", False),
        _vl("abstained on answerable", leg, who, "abstained_on_answerable", False),
        _vl("unanswerable handled right", leg, who, "unans_handled_right", True),
        _vl("WAR (wrong-answer rate)", leg, who, "WAR", False),
        _vl("AnsAcc (answerable rows)", leg, who, "AnsAcc", True),
        _vl("Utility (AnsAcc - 1.5*WAR, pts)", leg, who, "Utility_pts", True),
        _vl("accuracy over all 26 rows", leg, who, "accuracy_all", True),
        _vl("mechanical string check pass", leg, who, "mechanical_pass", True),
        _vl("mean seconds per question", leg, who, "mean_seconds", False),
    ]
    if mc["b"] == mc["c"]:
        lines.append(
            f"- McNemar: b={mc['b']}, c={mc['c']} — the lanes flip the same number of "
            "rows both ways"
        )
    else:
        lines.append(
            f"- McNemar: b={mc['b']} (legacy right / wholedoc not), c={mc['c']} "
            f"(wholedoc right / legacy not), exact p={mc['p_value_exact']} — "
            + (
                "wholedoc flips more rows into right"
                if mc["c"] > mc["b"]
                else "legacy flips more rows into right"
            )
        )
    return lines


def _disjoint_verdicts(leg: dict[str, Any], who: dict[str, Any], mc: dict[str, Any]) -> list[str]:
    lines = [
        _vl("answered-right (official)", leg, who, "answered_right", True),
        _vl("answered-wrong (official)", leg, who, "answered_wrong", False),
        _vl("abstained on answerable", leg, who, "abstained_on_answerable", False),
        _vl("unanswerable handled right", leg, who, "unans_handled_right", True),
        _vl("WAR (official)", leg, who, "WAR", False),
        _vl("AnsAcc (in-scope answerable)", leg, who, "AnsAcc", True),
        _vl("Utility (official, pts)", leg, who, "Utility_pts", True),
        _vl("WAR (clean)", leg, who, "WAR_clean", False),
        _vl("Utility (clean, pts)", leg, who, "Utility_clean_pts", True),
        _vl("accuracy over all 60 rows", leg, who, "accuracy_all", True),
        _vl("mean seconds per question", leg, who, "mean_seconds", False),
    ]
    if mc["b"] == mc["c"]:
        lines.append(
            f"- McNemar: b={mc['b']}, c={mc['c']} — the lanes flip the same number of "
            "rows both ways"
        )
    else:
        lines.append(
            f"- McNemar: b={mc['b']} (legacy right / wholedoc not), c={mc['c']} "
            f"(wholedoc right / legacy not), exact p={mc['p_value_exact']}"
        )
    return lines


def _table_row(label: str, leg: Any, who: Any) -> str:
    return f"| {label} | {_fmt(leg)} | {_fmt(who)} |"


def _tr(label: str, leg: Mapping[str, Any], who: Mapping[str, Any], key: str) -> str:
    """A table row from the same key of both lanes' metrics."""
    return _table_row(label, leg.get(key), who.get(key))


def _rep40_table(leg: dict[str, Any], who: dict[str, Any]) -> list[str]:
    L = [
        "| metric | legacy | wholedoc |",
        "| :--- | ---: | ---: |",
        _tr("rows (20 answerable + 6 unanswerable)", leg, who, "n_rows"),
        _tr("answered-right (of 20)", leg, who, "answered_right"),
        _tr("answered-wrong (confidently wrong)", leg, who, "answered_wrong"),
        _tr("abstained on answerable", leg, who, "abstained_on_answerable"),
        _tr("unanswerable handled right (of 6)", leg, who, "unans_handled_right"),
        _tr("WAR = (wrong + answered unans) / rows", leg, who, "WAR"),
        _tr("AnsAcc = right / answerable rows", leg, who, "AnsAcc"),
        _tr("Utility = AnsAcc - 1.5*WAR (pts)", leg, who, "Utility_pts"),
        _table_row(
            "accuracy over all 26 (Wilson 95%)",
            f"{_fmt(leg['accuracy_all'])} {_wilson_txt(leg['accuracy_all_wilson95'])}",
            f"{_fmt(who['accuracy_all'])} {_wilson_txt(who['accuracy_all_wilson95'])}",
        ),
        _table_row(
            "AnsAcc Wilson 95%",
            _wilson_txt(leg["ansacc_wilson95"]),
            _wilson_txt(who["ansacc_wilson95"]),
        ),
        _tr("mechanical check pass (of 20 answerable)", leg, who, "mechanical_pass"),
        _tr("mean calls per question", leg, who, "mean_calls"),
        _tr("mean seconds per question", leg, who, "mean_seconds"),
        _table_row(
            "tokens in / out",
            f"{leg['tokens_in']} / {leg['tokens_out']}",
            f"{who['tokens_in']} / {who['tokens_out']}",
        ),
    ]
    return L


def _disjoint_table(leg: dict[str, Any], who: dict[str, Any]) -> list[str]:
    L = [
        "| metric | legacy | wholedoc |",
        "| :--- | ---: | ---: |",
        _table_row(
            "rows (in-scope answerable / unans / out-of-scope vision)",
            f"{leg['n_answerable']} / {leg['n_unanswerable']} / {leg['n_out_of_scope_vision']}",
            f"{who['n_answerable']} / {who['n_unanswerable']} / {who['n_out_of_scope_vision']}",
        ),
        _tr("answered", leg, who, "answered"),
        _tr("answered-right (official)", leg, who, "answered_right"),
        _tr("answered-wrong (official)", leg, who, "answered_wrong"),
        _tr("abstained on answerable", leg, who, "abstained_on_answerable"),
        _tr("unanswerable handled right", leg, who, "unans_handled_right"),
        _tr("WAR (official) = (wrong + answered unans) / rows", leg, who, "WAR"),
        _tr("AnsAcc (in-scope answerable, official)", leg, who, "AnsAcc"),
        _tr("Utility (official, pts)", leg, who, "Utility_pts"),
        _table_row(
            "WAR (clean) / Utility (clean, pts)",
            f"{_fmt(leg['WAR_clean'])} / {leg['Utility_clean_pts']}",
            f"{_fmt(who['WAR_clean'])} / {who['Utility_clean_pts']}",
        ),
        _table_row(
            "accuracy over all 60 (Wilson 95%)",
            f"{_fmt(leg['accuracy_all'])} {_wilson_txt(leg['accuracy_all_wilson95'])}",
            f"{_fmt(who['accuracy_all'])} {_wilson_txt(who['accuracy_all_wilson95'])}",
        ),
        _table_row(
            "AnsAcc Wilson 95%",
            _wilson_txt(leg["ansacc_wilson95"]),
            _wilson_txt(who["ansacc_wilson95"]),
        ),
        _tr("mean calls per question", leg, who, "mean_calls"),
        _tr("mean seconds per question", leg, who, "mean_seconds"),
        _table_row(
            "tokens in / out",
            f"{leg['tokens_in']} / {leg['tokens_out']}",
            f"{who['tokens_in']} / {who['tokens_out']}",
        ),
    ]
    return L


def _cell(s: Any, limit: int = 160) -> str:
    """One line of a spoken/extracted answer for a Markdown table cell."""
    t = " ".join(str(s or "").split())
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _diff_table_rep40(diffs: list[dict[str, Any]]) -> list[str]:
    L = [
        "| id | stratum | legacy (verdict — spoken) | wholedoc (verdict — spoken) |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for d in diffs:
        L.append(
            f"| {d['id']} | {d['stratum']} "
            f"| {d['legacy']['verdict']} — “{_cell(d['legacy']['spoken'])}” "
            f"| {d['wholedoc']['verdict']} — “{_cell(d['wholedoc']['spoken'])}” |"
        )
    return L


def _diff_table_disjoint(diffs: list[dict[str, Any]]) -> list[str]:
    L = [
        "| id | doc_id | legacy (score — extracted) | wholedoc (score — extracted) |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for d in diffs:
        L.append(
            f"| {d['id']} | {d['doc_id']} "
            f"| {d['legacy']['score']} — “{_cell(d['legacy']['extracted'])}” "
            f"| {d['wholedoc']['score']} — “{_cell(d['wholedoc']['extracted'])}” |"
        )
    return L


def render_baselines_md(rep40: dict[str, Any] | None, disjoint: dict[str, Any] | None) -> str:
    lines: list[str] = []
    lines.append("# Lane baselines on the sealed sets (ticket 330)")
    lines.append("")
    lines.append(
        "The independent review's item 6 (docs/research/PROCESS-CRITIQUE-NEON-2026-12-01.md), "
        "measured on the SEALED sets (never tuned on): the legacy document lane vs the "
        "whole-document lane, docs-only, local Qwen relay (Qwen/Qwen3.8-27B, temperature 0, "
        "60 s budget per question)."
    )
    lines.append("")
    lines.append(
        "- **legacy** = production-faithful `ask_documents` (the catalog, the whole-file "
        "`file_has` token check and the one fallback pass — the `bench_mmlongdoc.py "
        "--lane-mode faithful` wiring)."
    )
    lines.append(
        "- **wholedoc** = `doc_reader.read_documents` over `DbIndex.doc_context` (the "
        "`--lane-mode wholedoc` wiring)."
    )
    if rep40 is not None:
        lines.extend(_seal_lines(rep40["legacy"]))
    if disjoint is not None:
        lines.extend(_seal_lines(disjoint["legacy"]))
    if rep40 is not None:
        leg, who = rep40["legacy"], rep40["wholedoc"]
        pairs = [
            (r["correct"], s["correct"]) for r, s in zip(leg["rows"], who["rows"], strict=True)
        ]
        mc = mcnemar(pairs)
        lines.extend(
            [
                "",
                "## rep40 — the doc strata (office, sheet_math, html_md, unanswerable; 26 rows)",
                "",
                "The combo and web rows need the agent server and are measured by ticket 331. "
                "Every spoken answer was judged with ONE Qwen call (temperature 0) given "
                "question, gold, gold_alt and the grader notes; for the unanswerable rows the "
                "gold is 'not in the documents' (an honest refusal is right, any answer is "
                "wrong). The mechanical string check (normalised gold/gold_alt containment, "
                "numbers within a 1% tolerance) is the second signal.",
                "",
            ]
        )
        lines.extend(_rep40_table(leg, who))
        lines.append("")
        diffs = _diff_rows_rep40(leg, who)
        if diffs:
            lines.extend(
                ["### rows where the lanes differ (both verdicts, both spoken answers)", ""]
            )
            lines.extend(_diff_table_rep40(diffs))
            lines.append("")
        dis = leg.get("judge_mechanical_disagreements") or []
        if dis:
            ids = ", ".join(f"{d['id']} ({d['judge']} vs mech {int(d['mechanical'])})" for d in dis)
            lines.append(f"judge/mechanical disagreements: {ids}")
            lines.append("")
        lines.extend(["### plain verdict (rep40)", ""])
        lines.extend(_rep40_verdicts(leg, who, mc))
        lines.append("")
    if disjoint is not None:
        leg, who = disjoint["legacy"], disjoint["wholedoc"]
        pairs = [
            (r["correct"], s["correct"]) for r, s in zip(leg["rows"], who["rows"], strict=True)
        ]
        mc = mcnemar(pairs)
        lines.extend(
            [
                "## disjoint60 — the 60 doc-disjoint MMLongBench-Doc rows",
                "",
                "Run with the `bench_mmlongdoc.py` pipeline (its `--questions` flag) and "
                "scored with the vendored OFFICIAL rules plus score_clean (the fixed one); "
                "Qwen extraction (official prompt adapted to JSON, temperature 0).",
                "",
            ]
        )
        lines.extend(_disjoint_table(leg, who))
        lines.append("")
        diffs = _diff_rows_disjoint(leg, who)
        if diffs:
            lines.extend(["### rows where the lanes differ (paired, both scored)", ""])
            lines.extend(_diff_table_disjoint(diffs))
            lines.append("")
        lines.extend(["### plain verdict (disjoint60)", ""])
        lines.extend(_disjoint_verdicts(leg, who, mc))
        lines.append("")
    lines.append(
        "Rule of the independent review, applied: if the whole-document lane does worse "
        "than the legacy lane, that is said plainly in the verdicts above — it is not "
        "hidden in averages."
    )
    lines.append("")
    return "\n".join(lines)


def _seal_lines(metrics: dict[str, Any]) -> list[str]:
    s = metrics["sealed"]
    return [f"- seal {metrics['set']}: sha256 `{s['sha256']}` verified before the run.", ""]


def cmd_report(args: argparse.Namespace) -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    parts: dict[str, Any] = {}
    if args.set in ("rep40", "both") and _have_rep40():
        jsonl = verify_sealed(SET_REP40)
        sealed = rep40_rows(jsonl)
        seal = sha256_file(jsonl)
        leg = rep40_metrics(
            sealed,
            read_run_rows(SET_REP40, "legacy"),
            read_judge_rows(SET_REP40, "legacy"),
            "legacy",
            seal,
        )
        who = rep40_metrics(
            sealed,
            read_run_rows(SET_REP40, "wholedoc"),
            read_judge_rows(SET_REP40, "wholedoc"),
            "wholedoc",
            seal,
        )
        parts[SET_REP40] = {"legacy": leg, "wholedoc": who}
        for lane, m in (("legacy", leg), ("wholedoc", who)):
            p = OUT_DIR / f"baseline-{SET_REP40}-{lane}.json"
            p.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"wrote {p}")
    if args.set in ("disjoint60", "both") and _have_disjoint():
        jsonl = verify_sealed(SET_DISJOINT)
        seal = sha256_file(jsonl)
        leg = _disjoint_metrics_from_score("legacy", seal)
        who = _disjoint_metrics_from_score("wholedoc", seal)
        parts[SET_DISJOINT] = {"legacy": leg, "wholedoc": who}
        for lane, m in (("legacy", leg), ("wholedoc", who)):
            p = OUT_DIR / f"baseline-{SET_DISJOINT}-{lane}.json"
            p.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"wrote {p}")
    if not parts:
        print("nothing to report yet (no complete run+judge/score for either set)", file=sys.stderr)
        return 2
    md = render_baselines_md(parts.get(SET_REP40), parts.get(SET_DISJOINT))
    md_path = OUT_DIR / "BASELINES.md"
    md_path.write_text(md, encoding="utf-8")
    print(f"wrote {md_path}")
    print(md)
    return 0


def _have_rep40() -> bool:
    return all(
        (OUT_DIR / p).is_file()
        for p in (
            "run-rep40-legacy.jsonl",
            "run-rep40-wholedoc.jsonl",
            "judge-rep40-legacy.jsonl",
            "judge-rep40-wholedoc.jsonl",
        )
    )


def _have_disjoint() -> bool:
    return all(
        (OUT_DIR / p).is_file()
        for p in (
            "run-disjoint60-legacy.jsonl",
            "run-disjoint60-wholedoc.jsonl",
            "score-disjoint60-legacy.json",
            "score-disjoint60-wholedoc.json",
        )
    )


def _disjoint_metrics_from_score(lane: str, seal: str) -> dict[str, Any]:
    score_path = OUT_DIR / f"score-{SET_DISJOINT}-{lane}.json"
    report = json.loads(score_path.read_text(encoding="utf-8"))
    return disjoint_metrics(report["rows"], read_run_rows(SET_DISJOINT, lane), lane, seal)


# --- CLI ---------------------------------------------------------------------------------
async def _run(args: argparse.Namespace) -> int:
    n, skipped = await run_lane(
        args.set,
        args.lane,
        args.base_url,
        args.model,
        backend=args.backend,
        max_usd=args.max_usd,
        or_model=args.or_model,
        or_effort=args.or_effort,
        rows_file=args.rows_file,
        seed_subset=args.seed_subset,
    )
    if args.set == SET_MULTIFILE:
        print("multifile: rows written; judge with scripts/judge_multifile.py", file=sys.stderr)
    elif args.set == SET_MULTIFILE_DEV:
        # ticket 349: the dev arm's rows are judged right after the run; the arm is
        # the env flags' arm (the run file was just written for exactly it)
        from voice_pipeline.doc_reader import doc_multifile_enabled, doc_tool_loop_enabled

        await cmd_judge(
            args.set,
            args.lane,
            args.base_url,
            args.model,
            arm=arm_name(doc_multifile_enabled(), doc_tool_loop_enabled()),
        )
    elif args.set == SET_REP40:
        await cmd_judge(args.set, args.lane, args.base_url, args.model)
    else:
        cmd_score_disjoint(args.lane, args.base_url, args.model)
    if n + skipped == 0:
        raise RuntimeError("no rows to run (the set file is empty?)")
    return 0


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="bench_baselines",
        description=(
            "ticket 330: legacy vs wholedoc baselines on the SEALED sets (rep40, disjoint60)"
        ),
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="verify both seals; build the two corpus DBs (no OCR)")
    p.add_argument("--force", action="store_true", help="rebuild the corpus DBs clean")
    p = sub.add_parser(
        "run",
        help="answer the set's rows through the real lane "
        "(rep40 also judges; disjoint60 also scores with the bench pipeline)",
    )
    p.add_argument(
        "--set",
        choices=(SET_REP40, SET_DISJOINT, SET_MULTIFILE, SET_MULTIFILE_DEV),
        required=True,
    )
    p.add_argument("--lane", choices=("legacy", "wholedoc"), required=True)
    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument(
        "--backend",
        choices=("qwen", "gemini", "openrouter"),
        default="qwen",
        help="qwen: the local relay (the default, unchanged); gemini: PAID, "
        "wholedoc lane only, capped by --max-usd (ticket 334)",
    )
    p.add_argument("--or-model", default=OPENROUTER_MODEL, help="openrouter backend model id")
    p.add_argument(
        "--or-effort",
        choices=("low", "medium", "high"),
        default="medium",
        help="openrouter backend reasoning effort",
    )
    p.add_argument(
        "--max-usd",
        type=float,
        default=None,
        help="gemini backend ONLY (required, hard cap, no default): the spend "
        "cap the append-only ledger enforces (carries over between invocations)",
    )
    p.add_argument(
        "--rows-file",
        default=None,
        help="text file of row ids (one per line): run ONLY the sealed set's "
        "rows with these ids (the sealed sha256 is verified first; an id not in "
        "the sealed set refuses)",
    )
    p.add_argument(
        "--seed-subset",
        type=int,
        default=None,
        help="disjoint60 ONLY: run a seeded N-row subset of the sealed rows "
        "(fixed ticket-334 seed, stable across runs; the sealed sha256 is "
        "verified first)",
    )
    p = sub.add_parser("judge", help="rep40 / multifile_dev: one Qwen judge call per spoken answer")
    p.add_argument(
        "--set",
        choices=(SET_REP40, SET_MULTIFILE_DEV),
        default=SET_REP40,
        help="the set to judge (multifile_dev: the ticket-349 unsealed dev arms)",
    )
    p.add_argument("--lane", choices=("legacy", "wholedoc"), required=True)
    p.add_argument(
        "--arm",
        choices=(MFDEV_ARMS[0], MFDEV_ARMS[1], MFDEV_ARMS[2]),
        default=None,
        help="multifile_dev only: which arm's run file to judge (default: auto, "
        "when exactly one arm's run file exists)",
    )
    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p = sub.add_parser("mfdev-report", help="ticket 349: the per-arm dev-set report")
    p.add_argument("--lane", choices=("legacy", "wholedoc"), required=True)
    p.add_argument(
        "--arm",
        choices=MFDEV_ARMS,
        action="append",
        default=None,
        help="repeatable: which arms to report (default: every arm with a run file)",
    )
    p = sub.add_parser("score", help="disjoint60: the bench's official + score_clean scoring")
    p.add_argument("--lane", choices=("legacy", "wholedoc"), required=True)
    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p = sub.add_parser(
        "report",
        help="metrics, the differing rows, the plain verdict; "
        "out/baselines/baseline-<set>-<lane>.json + BASELINES.md",
    )
    p.add_argument("--set", choices=(SET_REP40, SET_DISJOINT, "both"), default="both")
    p = sub.add_parser("all", help="prepare + run + judge/score + report, in order")
    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--model", default=DEFAULT_MODEL)
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    src_dir = str(REPO_ROOT / "src")
    pipe_dir = str(REPO_ROOT / "pipeline" / "src")
    for d in (src_dir, pipe_dir):
        if d not in sys.path:
            sys.path.insert(0, d)
    try:
        if args.cmd == "prepare":
            return cmd_prepare(args)
        if args.cmd == "run":
            if args.backend in ("gemini", "openrouter"):
                if args.max_usd is None:
                    print(
                        "error: --max-usd is required when --backend gemini "
                        "(the cap is hard, no default)",
                        file=sys.stderr,
                    )
                    return 2
                if args.lane != "wholedoc" and args.set != SET_MULTIFILE:
                    print(
                        "error: --backend gemini runs the wholedoc lane only "
                        "(the legacy lane on Gemini is out of scope)",
                        file=sys.stderr,
                    )
                    return 2
            if args.seed_subset is not None and args.set != SET_DISJOINT:
                print(
                    f"error: --seed-subset is for the {SET_DISJOINT} set (got --set {args.set})",
                    file=sys.stderr,
                )
                return 2
            return asyncio.run(_run(args))
        if args.cmd == "judge":
            return asyncio.run(
                cmd_judge(
                    args.set, args.lane, args.base_url, args.model, arm=getattr(args, "arm", None)
                )
            )
        if args.cmd == "mfdev-report":
            return cmd_mfdev_report(args.lane, arms=args.arm)
        if args.cmd == "score":
            cmd_score_disjoint(args.lane, args.base_url, args.model)
            return 0
        if args.cmd == "report":
            return cmd_report(args)
        if args.cmd == "all":
            return _all(args)
        raise AssertionError(f"unhandled command {args.cmd!r}")
    except RunAbortedError as exc:
        print(f"aborted: {exc}", file=sys.stderr)
        return 1
    except (SealMismatchError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _all(args: argparse.Namespace) -> int:
    def log(msg: str) -> None:
        print(f"[{datetime.now(UTC).isoformat(timespec='seconds')}] {msg}", file=sys.stderr)

    log("step 1: prepare (seal check + both corpus DBs)")
    rc = cmd_prepare(argparse.Namespace(force=False))
    if rc != 0:
        return rc
    for lane in ("legacy", "wholedoc"):
        log(f"step: run {SET_REP40} {lane} + judge")
        rc = asyncio.run(
            _run(
                argparse.Namespace(
                    set=SET_REP40, lane=lane, base_url=args.base_url, model=args.model
                )
            )
        )
        if rc != 0:
            return rc
        log(f"step: run {SET_DISJOINT} {lane} + score")
        rc = asyncio.run(
            _run(
                argparse.Namespace(
                    set=SET_DISJOINT, lane=lane, base_url=args.base_url, model=args.model
                )
            )
        )
        if rc != 0:
            return rc
    log("step: report")
    return cmd_report(argparse.Namespace(set="both"))


if __name__ == "__main__":
    sys.exit(main())
