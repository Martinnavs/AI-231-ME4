"""Ticket 338: retrieval-only routing evaluation harness (FREE: no model call,
no network, no paid anything).

One command measures how well a corpus DB routes questions to their gold
file. Each row's question (truncated to QUERY_MAX_CHARS, the same 2000-char
cap the document lane enforces) is scored with ``DbIndex.rank_files`` - the
file-level ranking extracted from ``doc_context`` into the shared private
helper ``_file_ranking`` (ticket 338), so the harness measures exactly the
ranking the wholedoc lane routes with:

  R@1 / R@3 / R@5 / R@10, MRR, rows never in the top 10, per-row ranks,
  and a per-bucket breakdown when the row carries ``routability`` in
  {R-explicit, R-semantic, U-deictic} (label left absent: buckets stay empty).

Sets (run from the repo root, PYTHONPATH=src; the DB and raw root are
resolved to ABSOLUTE paths - a relative path breaks DbIndex's file URI):

  --set dev          the answerable in-scope rows (split dev, answer !=
                     "Not answerable", not flags.out_of_scope_vision; gold =
                     doc_id) of eval/mmlongdoc/questions.jsonl vs
                     out/mmlongdoc/corpus25/corpus.db (raw root
                     out/mmlongdoc/corpus25/corpus)
  --set disjoint60   the answerable rows of eval/mmlongdoc/disjoint60.jsonl
                     (SEALED) vs out/baselines/disjoint/corpus.db (raw root
                     out/baselines/disjoint_corpus)
  --set rep40        the answerable document rows (the office / sheet_math /
                     html_md strata of eval/me4_rep40.jsonl, gold = first
                     evidence file's basename; SEALED) vs
                     out/baselines/standin/corpus.db when it exists (see
                     scripts/bench_baselines.py corpus_db_for / rep40_rows)
  --set file:<jsonl> rows with id / question / gold_file (basename), with
                     --db (and optional --raw-root)

Output: out/routing/<set>-<tag>.json (per-row rank of the gold file, the
top-10 files, the metrics) and out/routing/<set>-<tag>.md (the summary, also
printed). ``--tag`` names the run (default ``baseline``); ``--compare
<other-json>`` prints a per-row diff (rows gained/lost at R@1 and R@10)
between two runs.

Ticket 339: ``--route SPEC`` passes a v2 routing switch spec to ``DbIndex``
(``length``/``fuzzy``/``title``, comma lists, ``v2``/``1`` for all three,
``0``/``off`` for none; the default, no flag, keeps every switch OFF and the
exact ticket 338 ranking). The active switches are recorded in the run JSON
under ``route_v2``.

Ticket 345: ``--query-rewrite JSONL --rewrite-mode M --rewrite-variant V``
scores a precomputed model rewrite of each question instead of (or alongside)
the original query. The JSONL is a cache file written by
scripts/gen_query_rewrites.py (one line per id + variant: id, question,
variant, rewrite, tokens). Modes: ``original`` (default, exactly today's
behaviour - the rewrite file is ignored), ``rewrite`` (the rewrite text as
the whole query), ``concat`` (question + space + rewrite), ``rrf`` (reciprocal
rank fusion, k=60, of the original query's top-10 file ranking and the
rewrite's top-10 file ranking). A row with no rewrite line (or an empty
rewrite) falls back to the original query in every mode. The mode, variant,
file and the used/fallback row counts are recorded in the run JSON under
``rewrite``. The rewrite is always truncated to QUERY_MAX_CHARS, the same cap
the original question gets.

The sealed sets (disjoint60, rep40) are OBSERVATION ONLY: their sha256 seal
is verified first (refused on mismatch, the ticket 330 convention), the
banner "SEALED SET - observation only, do not tune on it" is printed, and
``--compare``-driven tuning notes are refused for them. Nothing is ever
written into eval/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from voice_agent.rag.dbindex import DbIndex

REPO_ROOT = Path(__file__).resolve().parents[1]

SET_DEV = "dev"
SET_DISJOINT = "disjoint60"
SET_REP40 = "rep40"
SEALED_SETS: frozenset[str] = frozenset({SET_DISJOINT, SET_REP40})
SEAL_SPECS: dict[str, tuple[Path, Path]] = {
    SET_DISJOINT: (
        REPO_ROOT / "eval" / "mmlongdoc" / "disjoint60.jsonl",
        REPO_ROOT / "eval" / "mmlongdoc" / "disjoint60.sha256",
    ),
    SET_REP40: (
        REPO_ROOT / "eval" / "me4_rep40.jsonl",
        REPO_ROOT / "eval" / "me4_rep40.sha256",
    ),
}
DEV_QUESTIONS = REPO_ROOT / "eval" / "mmlongdoc" / "questions.jsonl"
DEV_DB = REPO_ROOT / "out" / "mmlongdoc" / "corpus25" / "corpus.db"
DEV_RAW_ROOT = REPO_ROOT / "out" / "mmlongdoc" / "corpus25" / "corpus"
BASELINES_DIR = REPO_ROOT / "out" / "baselines"
DISJOINT_DB = BASELINES_DIR / "disjoint" / "corpus.db"
DISJOINT_RAW_ROOT = BASELINES_DIR / "disjoint_corpus"
REP40_DB = BASELINES_DIR / "standin" / "corpus.db"
REP40_STANDIN_SOURCE = Path("/tmp/zz240/rep40/corpus")
REP40_STANDIN_EXTRACT = BASELINES_DIR / "standin_corpus"
#: the rep40 strata that carry a gold document file (the unanswerable rows do not)
REP40_DOC_STRATA = ("office", "sheet_math", "html_md")
ROUTABILITY_BUCKETS = ("R-explicit", "R-semantic", "U-deictic")
QUERY_MAX_CHARS = 2000  # voice_agent.mcp_servers.docs.MAX_QUERY_CHARS
TOP_N_FILES = 10
K_VALUES = (1, 3, 5, 10)
SEALED_BANNER = "SEALED SET - observation only, do not tune on it"
DEFAULT_OUT_DIR = REPO_ROOT / "out" / "routing"
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")

# --- ticket 345: query rewrites (HyDE / keyword expansion) -----------------------
#: RRF constant: score(doc) = sum over lists of 1 / (k + rank), rank 1-based.
RRF_K = 60
REWRITE_MODES = ("original", "rewrite", "concat", "rrf")
REWRITE_VARIANTS = ("hyde", "terms")


def load_rewrites(path: Path, variant: str) -> dict[str, str]:
    """id -> rewrite text for one variant of a cache file
    (scripts/gen_query_rewrites.py output); lines of other variants are
    skipped, a missing/empty rewrite keeps the id out of the map (that row
    falls back to the original query)."""
    out: dict[str, str] = {}
    for r in load_jsonl_rows(path):
        rid = str(r.get("id") or "").strip()
        if not rid:
            raise RuntimeError(f"{path}: a rewrite line is missing id")
        if str(r.get("variant") or "").strip() != variant:
            continue
        rw = str(r.get("rewrite") or "").strip()
        if rw:
            out[rid] = rw
    return out


def rrf_fuse(a: list[str], b: list[str], *, k: int = RRF_K, n: int = TOP_N_FILES) -> list[str]:
    """Reciprocal rank fusion (k=60) of two file lists (best-first, 1-based
    ranks): score(f) = sum over the lists of 1/(k + rank_of_f) (a file absent
    from a list contributes 0 there). Deterministic: ties break on the
    rel_key; the best ``n`` files are returned."""
    score: dict[str, float] = {}
    for lst in (a, b):
        for i, rk in enumerate(lst):
            score[rk] = score.get(rk, 0.0) + 1.0 / (k + i + 1)
    return [rk for rk, _ in sorted(score.items(), key=lambda p: (-p[1], p[0]))[:n]]


def rank_gold_query(index: Any, row: EvalRow, query: str) -> tuple[int | None, list[str]]:
    """``rank_gold`` for an explicit query (ticket 345 rewrite modes): the
    gold file's rank (1-based) in the query's top-10 file ranking, or None."""
    ranked = index.rank_files(query[:QUERY_MAX_CHARS], n_files=TOP_N_FILES)
    top = [rk for rk, _ in ranked]
    return next((i + 1 for i, rk in enumerate(top) if Path(rk).name == row.gold_file), None), top


@dataclass(frozen=True)
class EvalRow:
    """One question to route: ``gold_file`` is the gold file's basename."""

    id: str
    question: str
    gold_file: str
    routability: str | None = None


@dataclass(frozen=True)
class ResolvedSet:
    name: str
    rows: tuple[EvalRow, ...]
    db: Path
    raw_root: Path | None
    sealed: bool
    source: str


# --- row loading -----------------------------------------------------------------


def load_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise RuntimeError(f"questions file not found: {path}")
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


def _routability(value: Any) -> str | None:
    """The row's routability label, only when it is one of the known buckets
    (do not invent labels; absent/unknown field: None)."""
    return value if value in ROUTABILITY_BUCKETS else None


def _mmlongdoc_rows(
    path: Path, *, split: str | None = None, in_scope: bool = False
) -> list[EvalRow]:
    rows: list[EvalRow] = []
    for q in load_jsonl_rows(path):
        if split is not None and q.get("split") != split:
            continue
        if (q.get("answer") or "") == "Not answerable":
            continue
        if in_scope and (q.get("flags") or {}).get("out_of_scope_vision"):
            continue
        doc_id = str(q.get("doc_id") or "").strip()
        if not doc_id or not str(q.get("id") or "").strip():
            raise RuntimeError(f"{path}: row {q.get('id')!r} is missing id/doc_id")
        rows.append(
            EvalRow(
                id=str(q["id"]),
                question=str(q["question"]),
                gold_file=Path(doc_id).name,
                routability=_routability(q.get("routability")),
            )
        )
    if not rows:
        raise RuntimeError(f"{path}: no answerable rows after filtering")
    return rows


def dev_rows() -> list[EvalRow]:
    return _mmlongdoc_rows(DEV_QUESTIONS, split="dev", in_scope=True)


def disjoint_rows() -> list[EvalRow]:
    return _mmlongdoc_rows(SEAL_SPECS[SET_DISJOINT][0])


def rep40_rows() -> list[EvalRow]:
    rows: list[EvalRow] = []
    for r in load_jsonl_rows(SEAL_SPECS[SET_REP40][0]):
        if str(r.get("stratum")) not in REP40_DOC_STRATA:
            continue  # the answerable document rows only
        if not str(r.get("id") or "").strip() or not str(r.get("question") or "").strip():
            raise RuntimeError(f"rep40 row {r.get('id')!r} is missing id/question")
        evidence = r.get("evidence") or []
        file_ = str((evidence[0] or {}).get("file") or "").strip() if evidence else ""
        if not file_:
            raise RuntimeError(f"rep40 row {r.get('id')!r} has no evidence file")
        rows.append(
            EvalRow(
                id=str(r["id"]),
                question=str(r["question"]),
                gold_file=Path(file_).name,
                routability=_routability(r.get("routability")),
            )
        )
    if not rows:
        raise RuntimeError("rep40: no answerable doc-strata rows after filtering")
    return rows


def file_rows(path: Path) -> list[EvalRow]:
    rows: list[EvalRow] = []
    for r in load_jsonl_rows(path):
        for key in ("id", "question", "gold_file"):
            if not str(r.get(key) or "").strip():
                raise RuntimeError(f"{path}: row {r.get('id')!r} is missing {key!r}")
        rows.append(
            EvalRow(
                id=str(r["id"]),
                question=str(r["question"]),
                gold_file=Path(str(r["gold_file"])).name,
                routability=_routability(r.get("routability")),
            )
        )
    return rows


# --- the seal (observation only; refused on mismatch) ------------------------------


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _recorded_sha(sha_file: Path) -> str:
    for line in sha_file.read_text(encoding="utf-8").strip().splitlines():
        token = line.strip().split()[0] if line.strip() else ""
        if _SHA_RE.fullmatch(token):
            return token
    raise RuntimeError(f"{sha_file}: no 64-hex sha256 recorded")


def verify_sealed(set_name: str) -> None:
    jsonl, sha_file = SEAL_SPECS[set_name]
    if not jsonl.is_file():
        raise RuntimeError(f"sealed set not found: {jsonl}")
    if not sha_file.is_file():
        raise RuntimeError(f"seal record not found: {sha_file}")
    if _sha256_file(jsonl) != _recorded_sha(sha_file):
        raise RuntimeError(
            f"SEAL MISMATCH for {set_name} ({jsonl}) - refusing to run "
            "(never measure on an unsealed set)"
        )


# --- set resolution ------------------------------------------------------------------


def rep40_raw_root() -> Path:
    """The standin raw root, from out/baselines/prepare.json where present
    (the corpus_db_for convention of scripts/bench_baselines.py)."""
    prep: dict[str, Any] = {}
    p = BASELINES_DIR / "prepare.json"
    if p.is_file():
        prep = json.loads(p.read_text(encoding="utf-8"))
    raw = prep.get("standin", {}).get("source_dir")
    if not raw:
        raw = (
            str(REP40_STANDIN_SOURCE)
            if REP40_STANDIN_SOURCE.is_dir()
            else str(REP40_STANDIN_EXTRACT)
        )
    return Path(raw)


def resolve_set(set_spec: str, db_arg: str | None, raw_arg: str | None) -> ResolvedSet:
    if set_spec == SET_DEV:
        return ResolvedSet(
            SET_DEV, tuple(dev_rows()), DEV_DB, DEV_RAW_ROOT, False, str(DEV_QUESTIONS)
        )
    if set_spec == SET_DISJOINT:
        verify_sealed(SET_DISJOINT)
        return ResolvedSet(
            SET_DISJOINT,
            tuple(disjoint_rows()),
            DISJOINT_DB,
            DISJOINT_RAW_ROOT,
            True,
            str(SEAL_SPECS[SET_DISJOINT][0]),
        )
    if set_spec == SET_REP40:
        verify_sealed(SET_REP40)
        if not REP40_DB.is_file():
            raise RuntimeError(
                f"standin corpus DB not found: {REP40_DB} (build it with "
                "scripts/bench_baselines.py prepare)"
            )
        return ResolvedSet(
            SET_REP40,
            tuple(rep40_rows()),
            REP40_DB,
            rep40_raw_root(),
            True,
            str(SEAL_SPECS[SET_REP40][0]),
        )
    if set_spec.startswith("file:"):
        jsonl = Path(set_spec[len("file:") :]).expanduser()
        if not db_arg:
            raise RuntimeError("--set file:<jsonl> needs --db")
        db = Path(db_arg).expanduser().absolute()
        raw = Path(raw_arg).expanduser().absolute() if raw_arg else None
        return ResolvedSet(jsonl.stem, tuple(file_rows(jsonl)), db, raw, False, str(jsonl))
    raise RuntimeError(f"unknown --set {set_spec!r} (want dev|disjoint60|rep40|file:<jsonl>)")


# --- measuring ------------------------------------------------------------------------


def rank_gold(index: Any, row: EvalRow) -> tuple[int | None, list[str]]:
    """The gold file's rank (1-based) in the top-10 file ranking, or None."""
    ranked = index.rank_files(row.question[:QUERY_MAX_CHARS], n_files=TOP_N_FILES)
    top = [rk for rk, _ in ranked]
    return next((i + 1 for i, rk in enumerate(top) if Path(rk).name == row.gold_file), None), top


def metrics(ranks: list[int | None]) -> dict[str, Any]:
    n = len(ranks)
    out: dict[str, Any] = {"n": n}
    for k in K_VALUES:
        hit = sum(1 for r in ranks if r is not None and r <= k)
        out[f"R@{k}"] = round(hit / n, 3) if n else 0.0
    out["MRR"] = round(sum(1.0 / r for r in ranks if r is not None) / n, 3) if n else 0.0
    out["not_in_top10"] = sum(1 for r in ranks if r is None)
    return out


def bucket_metrics(rows: tuple[EvalRow, ...], ranks_by_id: dict[str, int | None]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for bucket in ROUTABILITY_BUCKETS:
        rs = [ranks_by_id[r.id] for r in rows if r.routability == bucket]
        if rs:
            out[bucket] = metrics(rs)
    return out


def run(
    resolved: ResolvedSet,
    route_v2: bool | str | None = None,
    rewrite: dict[str, Any] | None = None,
    cards: str | Path | None = None,
    cards_weight: float | None = None,
) -> dict[str, Any]:
    """One measurement pass. ``rewrite`` (ticket 345, None = off) carries
    ``mode`` (original|rewrite|concat|rrf), ``variant`` (hyde|terms), ``file``
    (the cache path, recorded only) and ``map`` (id -> rewrite text); the
    original mode never reads the map. ``cards`` (ticket 360, None = off) is
    a cards JSONL or a corpus DB with the file_cards_v2 table; the card field
    counts at ``cards_weight`` of the body weight (default 1.0)."""
    if resolved.sealed:
        print(SEALED_BANNER, flush=True)
    # the v2 switches / cards are only forwarded when explicitly given, so
    # default runs (and duck-typed test doubles) behave exactly as before
    kwargs: dict[str, Any] = {"raw_root": resolved.raw_root}
    if route_v2 is not None:
        kwargs["route_v2"] = route_v2
    if cards is not None:
        kwargs["cards_v2"] = cards
        if cards_weight is not None:
            kwargs["cards_weight"] = cards_weight
    index = DbIndex(resolved.db, **kwargs)
    mode = str(rewrite.get("mode") or "original") if rewrite else "original"
    rmap: dict[str, str] = dict(rewrite.get("map") or {}) if rewrite else {}
    try:
        active = sorted(getattr(index, "route_v2", frozenset()))
        per: list[dict[str, Any]] = []
        n_used = n_fallback = 0
        for row in resolved.rows:
            if mode == "original":
                rank, top = rank_gold(index, row)
            elif mode == "rewrite":
                rw = rmap.get(row.id)
                if rw is None:
                    n_fallback += 1
                    rank, top = rank_gold(index, row)
                else:
                    n_used += 1
                    rank, top = rank_gold_query(index, row, rw)
            elif mode == "concat":
                rw = rmap.get(row.id)
                if rw is None:
                    n_fallback += 1
                    rank, top = rank_gold(index, row)
                else:
                    n_used += 1
                    rank, top = rank_gold_query(index, row, f"{row.question} {rw}")
            elif mode == "rrf":
                rw = rmap.get(row.id)
                orig = row.question[:QUERY_MAX_CHARS]
                top_orig = [rk for rk, _ in index.rank_files(orig, n_files=TOP_N_FILES)]
                if rw is None:
                    n_fallback += 1
                    top = top_orig
                else:
                    n_used += 1
                    rwq = rw[:QUERY_MAX_CHARS]
                    top_rw = [rk for rk, _ in index.rank_files(rwq, n_files=TOP_N_FILES)]
                    top = rrf_fuse(top_orig, top_rw)
                rank = next(
                    (i + 1 for i, rk in enumerate(top) if Path(rk).name == row.gold_file), None
                )
            else:
                raise RuntimeError(f"unknown rewrite mode {mode!r}")
            entry: dict[str, Any] = {
                "id": row.id,
                "gold_file": row.gold_file,
                "rank": rank,
                "top10": top,
            }
            if row.routability is not None:
                entry["routability"] = row.routability
            if mode != "original":
                entry["rewrite"] = "fallback" if rmap.get(row.id) is None else "used"
            per.append(entry)
    finally:
        index.close()
    payload: dict[str, Any] = {
        "ticket": 338,
        "set": resolved.name,
        "sealed": resolved.sealed,
        "source": resolved.source,
        "db": str(resolved.db),
        "raw_root": str(resolved.raw_root) if resolved.raw_root is not None else None,
        "route_v2": active,
        "cards": getattr(index, "cards_v2", None),
        "query_max_chars": QUERY_MAX_CHARS,
        "n_files": TOP_N_FILES,
        "metrics": metrics([e["rank"] for e in per]),
        "buckets": bucket_metrics(resolved.rows, {e["id"]: e["rank"] for e in per}),
        "rows": per,
    }
    if rewrite is not None:
        payload["rewrite"] = {
            "mode": mode,
            "variant": rewrite.get("variant"),
            "file": str(rewrite.get("file") or ""),
            "used": n_used,
            "fallback": n_fallback,
        }
    return payload


# --- reporting --------------------------------------------------------------------------


def _rate(x: float) -> str:
    return f"{x:.3f}"


def _metrics_row(m: dict[str, Any]) -> str:
    return (
        f"| {m['n']} | {_rate(m['R@1'])} | {_rate(m['R@3'])} | {_rate(m['R@5'])} "
        f"| {_rate(m['R@10'])} | {_rate(m['MRR'])} | {m['not_in_top10']} |"
    )


def render_markdown(resolved: ResolvedSet, tag: str, payload: dict[str, Any]) -> str:
    m = payload["metrics"]
    lines: list[str] = [f"# Routing eval: {resolved.name} (tag: {tag})", ""]
    if resolved.sealed:
        lines += [f"> **{SEALED_BANNER}**", ""]
    lines += [
        f"- source: `{resolved.source}`",
        f"- db: `{payload['db']}`",
        f"- raw root: `{payload['raw_root']}`" if payload["raw_root"] else "- raw root: (none)",
        f"- route v2: {', '.join(payload['route_v2']) or '(off - ticket 338 ranking)'}",
        (
            f"- cards v2: {payload['cards']['files']} files @ weight {payload['cards']['weight']} "
            f"({payload['cards']['source']})"
            if payload.get("cards")
            else "- cards v2: (off)"
        ),
        f"- rows: {m['n']} (question truncated to {payload['query_max_chars']} chars, "
        f"gold rank in the top {payload['n_files']} files)",
        "",
        "| n | R@1 | R@3 | R@5 | R@10 | MRR | not in top 10 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        _metrics_row(m),
    ]
    rw = payload.get("rewrite")
    if rw:
        lines.append(
            f"- rewrite: mode {rw['mode']} / variant {rw.get('variant') or '-'} "
            f"({rw['used']} used, {rw['fallback']} fell back to the original query)"
        )
    buckets = payload.get("buckets") or {}
    if buckets:
        lines += [
            "",
            "By routability:",
            "",
            "| bucket | n | R@1 | R@3 | R@5 | R@10 | MRR | not in top 10 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for name in ROUTABILITY_BUCKETS:
            if name in buckets:
                lines.append(f"| {name} " + _metrics_row(buckets[name])[2:])
    missed = [e["id"] for e in payload["rows"] if e["rank"] is None]
    lines += [
        "",
        f"Rows never in top 10 ({len(missed)}): " + (", ".join(missed) if missed else "none"),
        "",
    ]
    return "\n".join(lines)


def compare_runs(payload: dict[str, Any], other: dict[str, Any], *, sealed: bool) -> str:
    """The per-row diff between two runs: rows gained/lost at R@1 and R@10
    (this run vs the other, matched by row id)."""
    mine = {e["id"]: e for e in payload["rows"]}
    theirs = {e["id"]: e for e in other["rows"]}
    common = [i for i in mine if i in theirs]

    def diff(k: int) -> tuple[list[str], list[str]]:
        gained: list[str] = []
        lost: list[str] = []
        for i in common:
            a, b = mine[i]["rank"], theirs[i]["rank"]
            a_ok = a is not None and a <= k
            b_ok = b is not None and b <= k
            if a_ok and not b_ok:
                gained.append(i)
            elif b_ok and not a_ok:
                lost.append(i)
        return gained, lost

    this_name = f"{payload.get('set', '?')}-{payload.get('tag', '?')}"
    other_name = f"{other.get('set', '?')}-{other.get('tag', '?')}"
    lines = [f"compare {this_name} vs {other_name} (rows in both: {len(common)})"]
    only_mine = sorted(set(mine) - set(theirs))
    only_theirs = sorted(set(theirs) - set(mine))
    if only_mine:
        lines.append(f"  only in this run ({len(only_mine)}): {', '.join(only_mine)}")
    if only_theirs:
        lines.append(f"  only in other run ({len(only_theirs)}): {', '.join(only_theirs)}")
    for k in (1, 10):
        gained, lost = diff(k)
        lines.append(
            f"  R@{k:<2} gained ({len(gained)}): " + (", ".join(gained) if gained else "-")
        )
        lines.append(f"  R@{k:<2} lost   ({len(lost)}): " + (", ".join(lost) if lost else "-"))
    if sealed:
        lines.append(f"{SEALED_BANNER} - tuning notes: REFUSED (observation only).")
        return "\n".join(lines)
    notes: list[str] = []
    other_tag = other.get("tag", "?")
    g1, l1 = diff(1)
    for i in l1:
        e, oe = mine[i], theirs[i]
        notes.append(
            f"  - {i}: gold {e['gold_file']} was rank {oe['rank']} "
            f"(top1 {oe['top10'][0] if oe['top10'] else '-'}) in {other_tag}, "
            f"now rank {e['rank']} (top1 {e['top10'][0] if e['top10'] else '-'})"
        )
    for i in g1:
        e, oe = mine[i], theirs[i]
        notes.append(
            f"  - {i}: gold {e['gold_file']} gained R@1 (was rank {oe['rank']} in {other_tag})"
        )
    lines.append("tuning notes (this set is tunable):")
    lines.extend(notes if notes else ["  - no R@1 changes."])
    return "\n".join(lines)


# --- entry point --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="retrieval-only routing evaluation (ticket 338, $0/offline)",
    )
    ap.add_argument(
        "--set", required=True, metavar="NAME", help="dev | disjoint60 | rep40 | file:<jsonl>"
    )
    ap.add_argument("--tag", default="baseline", help="run name (default: baseline)")
    ap.add_argument(
        "--route",
        default=None,
        help=(
            "ticket 339 v2 routing switches: length|fuzzy|title, a comma list "
            "(length,fuzzy), v2/1 for all three, 0/off for none "
            "(default: all off - the ticket 338 ranking)"
        ),
    )
    ap.add_argument("--db", help="corpus DB path (--set file:<jsonl> only)")
    ap.add_argument("--raw-root", help="raw root path (--set file:<jsonl>, optional)")
    ap.add_argument(
        "--query-rewrite",
        metavar="JSONL",
        help=(
            "ticket 345: cached rewrite file (out/routing/hyde/<set>.jsonl, "
            "written by scripts/gen_query_rewrites.py); needs --rewrite-variant "
            "when --rewrite-mode is not original"
        ),
    )
    ap.add_argument(
        "--rewrite-mode",
        choices=REWRITE_MODES,
        default="original",
        help=(
            "ticket 345: original (default, the baseline; the rewrite file is "
            "ignored) | rewrite (the rewrite as the whole query) | concat "
            "(question + rewrite) | rrf (reciprocal rank fusion, k=60, of the "
            "original and rewrite top-10 rankings)"
        ),
    )
    ap.add_argument(
        "--rewrite-variant",
        choices=REWRITE_VARIANTS,
        default=None,
        help="ticket 345: which cached variant to use (default: required when "
        "--rewrite-mode is not original)",
    )
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="default: out/routing")
    ap.add_argument("--compare", metavar="OTHER_JSON", help="another run JSON: print the diff")
    ap.add_argument(
        "--cards",
        metavar="JSONL_OR_DB",
        help=(
            "ticket 360: per-file retrieval cards (out/cards/<db-stem>.jsonl from "
            "scripts/gen_file_cards.py, or a corpus DB with a file_cards_v2 table); "
            "the card field joins the file ranking at --cards-weight of the body "
            "weight (default off - the ranking is byte-identical)"
        ),
    )
    ap.add_argument(
        "--cards-weight",
        type=float,
        default=1.0,
        help="ticket 360: card field weight as a fraction of the body weight "
        "(ticket grid: 0.5 and 1.0; default 1.0)",
    )
    args = ap.parse_args(argv)
    try:
        resolved = resolve_set(args.set, args.db, args.raw_root)
        rewrite = None
        if args.rewrite_mode != "original":
            if not args.query_rewrite:
                raise RuntimeError(f"--rewrite-mode {args.rewrite_mode} needs --query-rewrite")
            if not args.rewrite_variant:
                raise RuntimeError(f"--rewrite-mode {args.rewrite_mode} needs --rewrite-variant")
            rw_path = Path(args.query_rewrite).expanduser().absolute()
            rewrite = {
                "mode": args.rewrite_mode,
                "variant": args.rewrite_variant,
                "file": str(rw_path),
                "map": load_rewrites(rw_path, args.rewrite_variant),
            }
        payload = run(
            resolved,
            route_v2=args.route,
            rewrite=rewrite,
            cards=Path(args.cards).expanduser().absolute() if args.cards else None,
            cards_weight=args.cards_weight if args.cards else None,
        )
        payload["tag"] = args.tag
        md = render_markdown(resolved, args.tag, payload)
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / f"{resolved.name}-{args.tag}.json"
        md_path = out_dir / f"{resolved.name}-{args.tag}.md"
        json_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        md_path.write_text(md, encoding="utf-8")
        print(md, end="")
        print(f"wrote {json_path}")
        print(f"wrote {md_path}")
        if args.compare is not None:
            other = json.loads(Path(args.compare).read_text(encoding="utf-8"))
            print(compare_runs(payload, other, sealed=resolved.sealed))
        return 0
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"eval_routing: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
