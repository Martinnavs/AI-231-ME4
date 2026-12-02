"""Ticket 333: a committed benchmark for the compound (doc+web) path.

Replaces ticket 331's throwaway measurement with a repeatable harness:

  * for each row: ONE real split call - the same function the compound path uses
    (compound.split: the split's SYSTEM prompt, ``Question: ...`` user message, the
    split's SPLIT_SCHEMA) with the Qwen relay request the document lane uses (the
    lane's own relay request factory, exactly ticket 331's measurement) - recording
    the predicted kind, doc_question and web_question; then the end-to-end
    ``compound.answer`` path on a fake server whose document lane is the REAL lane
    (wholedoc: ``doc_reader.read_documents`` over ``DbIndex.doc_context``; legacy:
    production-faithful ``ask_documents`` - the ticket 330 bench wiring) against
    ticket 330's stand-in corpus DB (built here from /tmp/zz240/rep40/corpus with
    the same no-OCR ingest when the worktree does not already have it), and whose
    web function is a fake that returns the row's stable web fact (dev rows: the
    ``web_fact`` field; stand-in rows: the pi-check ``expected`` text, as ticket 331
    used it; sealed rows: the sealed ``web_fact`` field - for a placeholder chain
    the fake receives the ``{doc}``-substituted question and still returns that
    fact). Recorded: whether BOTH halves were spoken (strict: the document lane's
    spoken sentence AND the web sentence are both present in the final text), the
    spoken text, the split-call count and the turn seconds.
  * metrics per set: kind accuracy (rows with an expected kind), the
    both-halves-spoken rate (strict), the false-trigger count on the 'single' rows
    (a trigger = a split call that returns non-single AND speaks a web half; must
    be 0), mean seconds.
  * the sealed set (the 8 combo rows of eval/me4_rep40.jsonl, sha256-verified,
    stratum == combo only) is guarded: ``--set sealed`` requires
    ``--i-know-this-is-the-final-run``, verifies the sha256, writes
    out/combos/sealed-final.json and REFUSES to run again if that file exists.

Free: the local Qwen relay only (offline otherwise; the web is a fake). Offline
tests: tests/test_bench_combos_333.py. Run artifacts go to out/combos/ (never
committed). Run from the repo root:

  PYTHONPATH=$PWD/src:$PWD/pipeline/src <python> scripts/bench_combos.py \
      --set dev|stand-in|sealed --lane wholedoc|legacy
  ... --set sealed ... --i-know-this-is-the-final-run   (exactly once)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import inspect
import json
import os
import re
import sys
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "out" / "combos"

# --- the sets ---------------------------------------------------------------------
DEV_JSONL = REPO_ROOT / "eval" / "dev_combos.jsonl"
STANDIN_JSON = REPO_ROOT / ".scratch" / "pi-check" / "run35.json"
SEALED_JSONL = REPO_ROOT / "eval" / "me4_rep40.jsonl"
SEALED_SHA = REPO_ROOT / "eval" / "me4_rep40.sha256"
#: the sealed loader keeps the combo stratum ONLY (every other stratum is skipped)
COMBO_STRATUM = "combo"
STANDIN_ID_PREFIX = "dw-"
SEAL_FINAL_NAME = "sealed-final.json"
SEAL_FINAL_ROWS = 8  # the 8 combo rows of me4_rep40.jsonl (rep-004/006/017/019/022/023/024/037)

# --- lane / relay defaults (the ticket 330 bench's) ---------------------------------
DEFAULT_BASE_URL = os.environ.get("JUDGE_BASE_URL", "http://127.0.0.1:18080/v1")
DEFAULT_MODEL = "Qwen/Qwen3.8-27B"
DEFAULT_TODAY = "2026-11-28"  # the fixed date the lane's clock sees (bench default)
#: == agent_server.DOCS_TURN_BUDGET_S (the document lane's internal budget; the
#: compound path's COMPOUND_BUDGET_S of 7 s and the split's SPLIT_TIMEOUT_S of 2 s
#: are the lane/compound module's own constants, used as-is)
DOCS_TURN_BUDGET_S = 6.0
DOCS_QUERY_MAX_CHARS = 2000  # voice_agent.mcp_servers.docs.MAX_QUERY_CHARS

#: the stand-in rows' expected split kinds: the ticket 331 measurement's analysis of
#: these same four pi-check rows (unsealed; dw-3 is doc-only, so 'single' - it must
#: not speak a web half). dw-1/dw-4: two independent halves; dw-2: the table's value
#: feeds the web question.
STANDIN_EXPECTED_KIND: dict[str, str] = {
    "dw-1": "doc_and_web",
    "dw-2": "doc_then_web",
    "dw-3": "single",
    "dw-4": "doc_and_web",
}
COMPOUND_KINDS = frozenset({"doc_then_web", "doc_and_web", "doc_vs_web"})

# --- corpus (ticket 330's stand-in corpus, same ingest) ------------------------------
STANDIN_SOURCE = Path("/tmp/zz240/rep40/corpus")
STANDIN_DB = REPO_ROOT / "out" / "baselines" / "standin" / "corpus.db"


class SealMismatchError(RuntimeError):
    """The sealed set's sha256 does not match its recorded sum: refuse to run."""


class RefuseError(RuntimeError):
    """The one-time sealed run is not allowed (missing flag / already run)."""


# --- module loading (the sibling scripts/ files, not a package) ----------------------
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


def load_se() -> Any:
    """scripts/sufficiency_eval.py: the Relay, relay_payload, manila_now, the DB loaders."""
    return _load_module("sufficiency_eval_333", "sufficiency_eval.py")


def load_bench() -> Any:
    """scripts/bench_mmlongdoc.py: the lane wiring and the lane's Qwen relay request
    factories (the request the lane uses)."""
    return _load_module("bench_mmlongdoc_333", "bench_mmlongdoc.py")


def load_bench_baselines() -> Any:
    """scripts/bench_baselines.py: prepare_standin (the ticket 330 no-OCR corpus build)."""
    return _load_module("bench_baselines_333", "bench_baselines.py")


def load_judge_eval() -> Any:
    """scripts/judge_eval.py: read_key (JUDGE_API_KEY or ~/.secrets/api_key.txt)."""
    return _load_module("judge_eval_333", "judge_eval.py")


def read_key() -> str:
    return str(load_judge_eval().read_key())


# --- the seal (the sealed set is verified before it is ever read) ---------------------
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


def verify_sealed_set() -> Path:
    """Verify the sealed rep40 jsonl's sha256 against its recorded sum and REFUSE on a
    mismatch (never measure the sealed set on an unsealed file). Returns the jsonl."""
    if not SEALED_JSONL.is_file():
        raise RuntimeError(f"sealed set not found: {SEALED_JSONL}")
    if not SEALED_SHA.is_file():
        raise RuntimeError(f"seal record not found: {SEALED_SHA}")
    expected = _recorded_sha(SEALED_SHA)
    got = sha256_file(SEALED_JSONL)
    if got != expected:
        raise SealMismatchError(
            f"SEAL MISMATCH for the sealed combo set ({SEALED_JSONL}): recorded "
            f"{expected}, actual {got} — refusing to run"
        )
    return SEALED_JSONL


def sealed_final_path() -> Path:
    return OUT_DIR / SEAL_FINAL_NAME


def check_sealed_final_allowed() -> None:
    """The sealed set runs exactly once: if the final-run output already exists, REFUSE
    before any relay call, corpus work or model call."""
    if sealed_final_path().exists():
        raise RefuseError(
            f"{sealed_final_path()} already exists: the sealed set was already run once "
            "(the one-time final run) — refusing to run again"
        )


# --- row loading -----------------------------------------------------------------------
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


def load_dev_rows() -> list[dict[str, Any]]:
    """The UNSEALED dev combo set (all rows; every row carries expected_kind)."""
    rows = load_jsonl_rows(DEV_JSONL)
    for r in rows:
        for key in ("id", "question", "expected_kind", "web_fact"):
            if r.get(key) is None:
                raise RuntimeError(f"{DEV_JSONL}: row {r.get('id')!r} is missing {key!r}")
    return rows


def load_standin_rows() -> list[dict[str, Any]]:
    """The four stand-in combos of the pi-check run (the dw-* ids, in file order)."""
    data = json.loads(STANDIN_JSON.read_text(encoding="utf-8"))
    rows = [r for r in data if str(r.get("id") or "").startswith(STANDIN_ID_PREFIX)]
    if len(rows) != 4:
        raise RuntimeError(
            f"expected the 4 stand-in combo rows (dw-*) of {STANDIN_JSON}, found {len(rows)}"
        )
    return rows


def load_sealed_rows() -> list[dict[str, Any]]:
    """The sealed set: the 8 combo rows of me4_rep40.jsonl (stratum == combo ONLY;
    every other stratum is skipped), after the sha256 verification."""
    jsonl = verify_sealed_set()
    rows = load_jsonl_rows(jsonl)
    out = [r for r in rows if str(r.get("stratum")) == COMBO_STRATUM]
    if len(out) != SEAL_FINAL_ROWS:
        raise RuntimeError(
            f"expected the {SEAL_FINAL_ROWS} combo rows of {jsonl} (stratum == combo "
            f"only), found {len(out)}"
        )
    return out


def row_spec(row: Mapping[str, Any], set_name: str) -> dict[str, Any]:
    """One row in the harness's shape: the question, the expected split kind (dev: the
    row's expected_kind field; stand-in: the ticket 331 mapping; sealed: none - the
    sealed set is measured, never judged against ex-post expectations) and the text the
    fake web returns (the row's stable web fact: the dev/sealed web_fact field, the
    stand-in pi-check expected text; None on the doc-only rows)."""
    rid = str(row["id"])
    if set_name == "dev":
        expected = str(row.get("expected_kind") or "").strip() or None
        web = row.get("web_fact")
    elif set_name == "stand-in":
        expected = STANDIN_EXPECTED_KIND.get(rid)
        if expected is None:
            raise RuntimeError(f"stand-in row {rid} has no expected split kind")
        web = row.get("expected")
    else:
        expected = None
        web = row.get("web_fact")
    if web is not None and str(web).strip().lower() == "none":
        web = None
    web = str(web).strip() if web is not None else None
    if web == "":
        web = None
    return {
        "id": rid,
        "set": set_name,
        "stratum": str(row.get("stratum") or ""),
        "question": str(row["question"]).strip(),
        "expected_kind": expected,
        "web_text": web,
        "gold": row.get("gold"),
    }


# --- the corpus DB (ticket 330's stand-in corpus) ----------------------------------------
def corpus_db() -> tuple[Path, Path]:
    """(db, raw_root) for the stand-in corpus. Uses ticket 330's DB if it already exists
    in this worktree; otherwise builds it from /tmp/zz240/rep40/corpus with the SAME
    no-OCR ingest tickets 330/331 used (``voice_agent.rag.ingest`` via
    bench_baselines.prepare_standin) and says so."""
    bb = load_bench_baselines()
    if STANDIN_DB.is_file():
        raw = STANDIN_SOURCE if STANDIN_SOURCE.is_dir() else bb.STANDIN_EXTRACT
        return STANDIN_DB, Path(raw)
    print(
        f"no stand-in corpus DB in this worktree; building {STANDIN_DB} from "
        f"{STANDIN_SOURCE} with the ticket 330 ingest (no OCR)",
        file=sys.stderr,
    )
    prep = bb.prepare_standin(force=False)
    return STANDIN_DB, Path(prep["source_dir"])


# --- the request counter (split-call accounting) ------------------------------------------
class RequestCounter:
    """Wraps the lane's Qwen relay request and counts the split calls (by the split's
    SPLIT_SCHEMA) and the document-reader calls (by the reader's READER_SCHEMA),
    recording each split's raw reply - the predicted kind includes 'single', which
    compound.split itself maps to None."""

    def __init__(self, request: Callable[..., Awaitable[str]]) -> None:
        self.request = request
        self.split_calls = 0
        self.reader_calls = 0
        self.other_calls = 0
        self.split_replies: list[str | None] = []

    def _tag(self, schema: Any) -> str:
        import voice_pipeline.compound as _c
        import voice_pipeline.doc_reader as _dr

        if schema is _c.SPLIT_SCHEMA:
            return "split"
        if schema is _dr.READER_SCHEMA:
            return "reader"
        return "other"

    async def __call__(self, system: str, content: str, schema: Any = None, **kwargs: Any) -> str:
        tag = self._tag(schema)
        # count the call at the moment it is MADE: the split call is abandoned by
        # compound.split's 2 s timeout (the relay thread keeps running), so counting
        # on completion would miss exactly the timed-out calls
        split_idx = -1
        if tag == "split":
            self.split_calls += 1
            self.split_replies.append(None)
            split_idx = len(self.split_replies) - 1
        elif tag == "reader":
            self.reader_calls += 1
        else:
            self.other_calls += 1
        try:
            raw = await self.request(system, content, schema, **kwargs)
        except Exception:
            if tag == "split":
                self.split_replies[split_idx] = "<error>"
            raise
        if tag == "split":
            self.split_replies[split_idx] = str(raw or "")
        return raw


def parse_split_reply(raw: str | None) -> dict[str, Any]:
    """A split reply's raw verdict: the kind (including 'single'), doc_question and
    web_question; '<unparsable>' when the reply is not a JSON object."""
    if raw is None:
        return {"kind": None, "doc_question": None, "web_question": None}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        data = None
    if not isinstance(data, dict):
        return {"kind": "<unparsable>", "doc_question": None, "web_question": None}
    kind = str(data.get("kind") or "").strip()
    doc_q = str(data.get("doc_question") or "").strip() or None
    web_q = str(data.get("web_question") or "").strip() or None
    return {"kind": kind or None, "doc_question": doc_q, "web_question": web_q}


async def split_once(counter: RequestCounter, question: str) -> dict[str, Any]:
    """ONE real split call: the same SYSTEM prompt, user message and SPLIT_SCHEMA
    (with the same SPLIT_TIMEOUT_S timeout) that compound.split uses, on the lane's
    Qwen relay request. Returns the raw verdict dict (kind includes 'single';
    '<timeout>'/'<error>' when the call could not complete)."""
    import voice_pipeline.compound as compound

    try:
        raw = await asyncio.wait_for(
            counter(compound.SYSTEM, f"Question: {question}", compound.SPLIT_SCHEMA),
            timeout=compound.SPLIT_TIMEOUT_S,
        )
    except TimeoutError:
        return {"kind": "<timeout>", "doc_question": None, "web_question": None, "raw": None}
    except Exception:
        return {"kind": "<error>", "doc_question": None, "web_question": None, "raw": None}
    verdict = parse_split_reply(str(raw or ""))
    verdict["raw"] = str(raw or "")
    return verdict


# --- the fake server (the compound path's AgentServer surface) -----------------------------
class ComboServer:
    """The fake AgentServer surface ``compound.answer`` uses: ``doc_json_request`` (the
    lane's Qwen relay request - the SAME object the split call and the document lane
    use), ``turn_now`` (the fixed bench clock), ``_ask_docs`` (the REAL lane: wholedoc
    = ``doc_reader.read_documents`` over ``DbIndex.doc_context``; legacy = the
    production-faithful ``ask_documents`` wiring, exactly ticket 330's bench),
    ``lookup`` (the FAKE web: returns the row's stable web fact for the web_answer
    tool and records the query it received - for a placeholder chain that is the
    ``{doc}``-substituted question - and returns it regardless), and ``spoken``
    (records the text, as the real server's result dict)."""

    def __init__(
        self,
        *,
        request: Callable[..., Awaitable[str]],
        lane_ask: Callable[[str], Awaitable[Any]],
        now: datetime,
        web_text: str | None,
    ) -> None:
        self.doc_json_request = request
        self.turn_now = now
        self._lane_ask = lane_ask
        self._web_text = web_text
        self.web_queries: list[str] = []
        self.last_doc: Any = None
        self.spoken_text: str | None = None

    async def _ask_docs(self, said: str, session: str, now: datetime, on_say: Any = None) -> Any:
        result = await self._lane_ask(said)
        self.last_doc = result
        return result

    async def lookup(self, name: str, args: Mapping[str, Any]) -> Any:
        if name == "web_answer":
            query = str((args or {}).get("query") or "")
            self.web_queries.append(query)
            return self._web_text
        return None

    async def _web(self, query: str) -> str | None:
        result = await self.lookup("web_answer", {"query": query})
        return str(result) if result is not None else None

    async def spoken(self, text: str, on_text: Any, **info: Any) -> dict[str, Any]:
        if on_text is not None:
            result = on_text(text)
            if inspect.isawaitable(result):
                await result
        self.spoken_text = text
        return {"status": "ok", "text": text, **info}


def make_lane_ask(
    lane: str,
    *,
    bench: Any,
    index: Any,
    context_fn: Callable[[str], Awaitable[list[dict[str, Any]]]],
    request: Callable[..., Awaitable[str]],
    web_fn: Callable[[str], Awaitable[str | None]],
    file_names: Sequence[str],
    cards: Mapping[str, Any],
    now: datetime,
) -> Callable[[str], Awaitable[Any]]:
    """The REAL document lane as a (question) -> DocResult closure, the way
    agent_server._ask_docs wires it for this lane (ticket 333; the bench's wiring,
    verbatim). The lane's ``web`` callable is the same one production passes
    (the web_answer lookup), so a status-'web' partial answer resolves inline
    exactly as in production."""
    if lane == "wholedoc":
        from voice_pipeline.doc_reader import read_documents

        async def wholedoc_ask(said: str) -> Any:
            return await read_documents(
                said,
                context=context_fn,
                request=request,
                web=web_fn,
                file_names=file_names,
                card=lambda k: cards.get(str(k)),
                now=now,
                budget_s=DOCS_TURN_BUDGET_S,
            )

        return wholedoc_ask
    from voice_pipeline.ask_documents import ask_documents

    # the production-faithful legacy wiring (ticket 330's bench): the catalog, the
    # whole-file file_has token check and the one fallback pass
    catalog = bench.make_catalog(file_names)
    file_has = bench.make_file_has(index)

    async def legacy_ask(said: str) -> Any:
        return await ask_documents(
            said,
            context=context_fn,
            request=request,
            web=web_fn,
            catalog=catalog,
            file_names=file_names,
            card=lambda k: cards.get(str(k)),
            file_has=file_has,
            now=now,
            budget_s=DOCS_TURN_BUDGET_S,
            allow_fallback=True,
        )

    return legacy_ask


# --- the per-row run ------------------------------------------------------------------------
def fold(text: Any) -> str:
    """Whitespace-collapsed text (the strict check's containment is fold-insensitive)."""
    return " ".join(str(text or "").split())


def both_halves_spoken(doc_spoken: str | None, web_text: str | None, spoken: str | None) -> bool:
    """STRICT (ticket 333): both a document-derived sentence and the web sentence
    present in the final spoken text. The document half is exactly the lane's spoken
    text (compound.answer joins it verbatim) and the web half is exactly the fake
    web's return value (the row's stable web fact, returned verbatim), so both
    halves are present iff both texts occur in the final text. Any missing piece
    (no document sentence, no web fact, empty spoken text) is False."""
    t = fold(spoken)
    d = fold(doc_spoken)
    w = fold(web_text)
    if not t or not d or not w:
        return False
    return d in t and w in t


def false_trigger(e2e_kind: str | None, web_text: str | None, spoken: str | None) -> bool:
    """A false trigger (ticket 333): a split call that returns non-single AND speaks
    a web half (the fake web's fact appears in the final spoken text)."""
    if e2e_kind not in COMPOUND_KINDS:
        return False
    t = fold(spoken)
    w = fold(web_text)
    return bool(w) and w in t


def failure_reason(rec: Mapping[str, Any]) -> str:
    """A short plain reason for a row that did not speak both halves (the report's
    'still failing' list)."""
    if rec.get("both_halves"):
        return "ok"
    if not rec.get("compound"):
        kind = rec.get("e2e_kind")
        if kind in COMPOUND_KINDS:
            status = rec.get("doc_status")
            if status != "accepted":
                if status == "none":
                    return (
                        "doc half 'none': the document lane judged the document does not "
                        "state the answer"
                    )
                if status == "timeout":
                    return "doc half timed out (the 6 s document budget); {doc} never filled"
                why = f"doc half {status or 'not run'}"
                rejected = rec.get("doc_rejected")
                if rejected:
                    why += f" (L1B veto: {rejected})"
                return why
            return "doc half accepted but the {doc} core was empty (placeholder unfilled)"
        if kind == "single":
            return "split said 'single' (the existing miss answer stands)"
        if kind == "<timeout>":
            return "the split call timed out (its 2 s budget); the turn fell through"
        if kind == "<error>":
            return "the split call errored; the turn fell through"
        return "split made no call"
    t = fold(rec.get("spoken"))
    d = fold(rec.get("doc_spoken"))
    if d and d in t:
        return "web half not spoken (lookup failed/hedged or budget exhausted)"
    return "document half not in the spoken text"


async def run_row(
    spec: Mapping[str, Any],
    *,
    counter: RequestCounter,
    lane: str,
    index: Any,
    bench: Any,
    context_fn: Callable[[str], Awaitable[list[dict[str, Any]]]],
    file_names: Sequence[str],
    cards: Mapping[str, Any],
    now: datetime,
) -> dict[str, Any]:
    """One row: (1) the real split (record the predicted kind, doc_question,
    web_question); (2) the end-to-end compound.answer on the fake server (record the
    spoken text, the strict both-halves verdict, the split-call count, the seconds)."""
    import voice_pipeline.compound as compound

    question = str(spec["question"])
    web_text = spec["web_text"]

    # (1) the real split, one call, the lane's Qwen relay request
    standalone = await split_once(counter, question)
    kind_match: bool | None = None
    if spec["expected_kind"]:
        kind_match = standalone["kind"] == spec["expected_kind"]

    # (2) the end-to-end compound.answer (the fake server: the REAL lane, the FAKE web
    # that returns this row's stable web fact; for a placeholder chain it receives the
    # {doc}-substituted question and returns the fact regardless). The counter IS the
    # lane's request (it wraps the relay request and forwards it), so the split call
    # inside compound.answer and the reader call of the lane are both counted.
    web_queries: list[str] = []

    async def web_fn(query: str) -> str | None:
        web_queries.append(str(query or ""))
        return str(web_text) if web_text is not None else None

    lane_ask = make_lane_ask(
        lane,
        bench=bench,
        index=index,
        context_fn=context_fn,
        request=counter,
        web_fn=web_fn,
        file_names=file_names,
        cards=cards,
        now=now,
    )
    server = ComboServer(request=counter, lane_ask=lane_ask, now=now, web_text=web_text)
    server.web_queries = web_queries

    split_calls_before = counter.split_calls
    reader_calls_before = counter.reader_calls
    spoken_bits: list[str] = []

    async def on_text(text: str) -> None:
        spoken_bits.append(str(text))

    t0 = time.perf_counter()
    try:
        result = await compound.answer(server, question, 0.0, f"bench-{spec['id']}", on_text)
    except Exception as exc:  # fail loud: a harness error is not a row result
        raise RuntimeError(f"{spec['id']}: the compound path raised {exc!r}") from exc
    seconds = round(time.perf_counter() - t0, 3)

    split_calls_e2e = counter.split_calls - split_calls_before
    reader_calls = counter.reader_calls - reader_calls_before
    e2e_raw = counter.split_replies[-1] if split_calls_e2e and counter.split_replies else None
    if split_calls_e2e == 0:
        e2e_kind = None
    elif e2e_raw is None:
        # the call was made (counted) but did not complete within the split budget:
        # compound.split's 2 s wait_for abandoned it; the turn fell through
        e2e_kind = "<timeout>"
    elif e2e_raw == "<error>":
        e2e_kind = "<error>"
    else:
        e2e_kind = parse_split_reply(e2e_raw)["kind"]

    doc = server.last_doc
    doc_status = getattr(doc, "status", None)
    doc_spoken = getattr(doc, "spoken", None)
    doc_rejected = None
    rejected = getattr(doc, "rejected", None)
    if isinstance(rejected, Mapping):
        doc_rejected = str(rejected.get("check") or "") or None
    spoken = result.get("text") if result is not None else server.spoken_text
    both = both_halves_spoken(doc_spoken, web_text, spoken)
    # the per-row flag: a false trigger (the row is a 'single' row and the turn
    # nevertheless triggered a split that spoke a web half); on compound rows the
    # trigger is the intended behaviour, not a false one
    trig = spec["expected_kind"] == "single" and false_trigger(e2e_kind, web_text, spoken)
    rec: dict[str, Any] = {
        "id": str(spec["id"]),
        "set": str(spec["set"]),
        "stratum": str(spec["stratum"]),
        "question": question,
        "expected_kind": spec["expected_kind"],
        "predicted_kind": standalone["kind"],
        "kind_match": kind_match,
        "split_doc_question": standalone["doc_question"],
        "split_web_question": standalone["web_question"],
        "split_reply_raw": standalone.get("raw"),
        "e2e_kind": e2e_kind,
        "split_calls_e2e": split_calls_e2e,
        "reader_calls": reader_calls,
        "doc_status": doc_status,
        "doc_spoken": doc_spoken,
        "doc_rejected": doc_rejected,
        "web_queries": web_queries,
        "spoken": spoken,
        "spoken_via_on_text": spoken_bits,
        "compound": result is not None,
        "compound_kind": (result or {}).get("compound_kind"),
        "both_halves": both,
        "false_trigger": trig,
        "seconds": seconds,
    }
    rec["reason"] = failure_reason(rec)
    return rec


# --- the metrics (pure) --------------------------------------------------------------------
def _mean(xs: Sequence[float]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


def _round4(x: float | None) -> float | None:
    return round(x, 4) if x is not None else None


def compute_metrics(
    set_name: str, lane: str, rows: Sequence[Mapping[str, Any]], *, sealed: Mapping[str, Any] | None
) -> dict[str, Any]:
    """The per-set metrics (ticket 333): kind accuracy (over the rows with an expected
    kind: the dev expected_kind field, the stand-in ticket-331 mapping; the sealed set
    carries no expected kinds - it is measured, not judged against ex-post
    expectations), the STRICT both-halves-spoken rate (over the rows expected to be
    compound: both a document-derived sentence and the web sentence present; every
    sealed combo row counts), the false-trigger count on the 'single' rows (a trigger
    = a split call that returns non-single AND speaks a web half; must be 0), and the
    mean seconds of the end-to-end compound path."""
    n = len(rows)
    with_expected = [r for r in rows if r.get("expected_kind")]
    kind_rows = len(with_expected)
    kind_matches = sum(1 for r in with_expected if r.get("kind_match"))
    if set_name == "sealed":
        both_rows = list(rows)  # every sealed row is a combo row
    else:
        both_rows = [r for r in rows if r.get("expected_kind") in COMPOUND_KINDS]
    both_count = sum(1 for r in both_rows if r.get("both_halves"))
    single_rows = [r for r in rows if r.get("expected_kind") == "single"]
    false_triggers = sum(1 for r in single_rows if r.get("false_trigger"))
    return {
        "ticket": 333,
        "set": set_name,
        "lane": lane,
        "sealed": dict(sealed) if sealed else None,
        "n_rows": n,
        "kind_rows": kind_rows,
        "kind_matches": kind_matches,
        "kind_accuracy": _round4(kind_matches / kind_rows) if kind_rows else None,
        "both_halves_rows": len(both_rows),
        "both_halves": both_count,
        "both_halves_rate": _round4(both_count / len(both_rows)) if both_rows else None,
        "single_rows": len(single_rows),
        "false_triggers": false_triggers,
        "mean_seconds": _mean([float(r.get("seconds") or 0.0) for r in rows]),
        "split_calls_e2e_total": sum(int(r.get("split_calls_e2e") or 0) for r in rows),
        "rows": [dict(r) for r in rows],
    }


# --- the output tables (out/combos/, never committed) ------------------------------------------
def _cell(s: Any, limit: int = 180) -> str:
    """One line for a Markdown table cell (whitespace folded, truncated)."""
    t = " ".join(str(s or "").split())
    return t if len(t) <= limit else t[: limit - 1] + "…"


def render_md(m: Mapping[str, Any]) -> str:
    """The per-set table: every row's predicted kind, the split's halves, the doc
    status, the spoken text, the strict both-halves verdict, the false trigger and
    the seconds, plus the set metrics on top."""
    lines: list[str] = []
    lines.append(f"# Combo benchmark — {m['set']} / {m['lane']} (ticket 333)")
    lines.append("")
    if m.get("sealed"):
        lines.append(f"- sealed rep40: sha256 `{m['sealed']['sha256']}` verified before the run.")
    lines.append(
        "- method: ONE real split call (the split's SYSTEM/SPLIT_SCHEMA, the lane's Qwen "
        "relay request) then the end-to-end `compound.answer` on the fake server: the REAL "
        f"document lane ({m['lane']}) over the stand-in corpus DB, the fake web returns the "
        "row's stable web fact. Budgets are the production ones (split 2 s, document lane "
        f"6 s, compound total 7 s); the lane clock is {DEFAULT_TODAY} 12:00 Manila."
    )
    lines.append("")
    lines.extend(
        [
            f"- kind accuracy: {m['kind_matches']}/{m['kind_rows']} ({m['kind_accuracy']})"
            if m["kind_rows"]
            else "- kind accuracy: n/a (no expected kinds — measured, not judged ex post)",
            f"- both halves spoken (strict): {m['both_halves']}/{m['both_halves_rows']}"
            f" ({m['both_halves_rate']})",
            f"- false triggers on the {m['single_rows']} single row(s): {m['false_triggers']} "
            "(must be 0)"
            if m["single_rows"]
            else "- false triggers: n/a (no single rows in this set)",
            f"- mean seconds (end-to-end compound path): {m['mean_seconds']}",
            f"- split calls (end-to-end turns): {m['split_calls_e2e_total']} of {m['n_rows']}",
        ]
    )
    lines.append("")
    lines.append(
        "| id | expected | predicted | kind | doc Q | web Q | doc | spoken | both | FT | s |"
    )
    lines.append(
        "| :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :---: | :---: | ---: |"
    )
    for r in m["rows"]:
        km = r.get("kind_match")
        kind_cell = "—" if km is None else ("✓" if km else "✗")
        lines.append(
            f"| {r['id']} "
            f"| {r.get('expected_kind') or '—'} "
            f"| {r.get('predicted_kind') or '—'} "
            f"| {kind_cell} "
            f"| “{_cell(r.get('split_doc_question'))}” "
            f"| “{_cell(r.get('split_web_question'))}” "
            f"| {r.get('doc_status') or '—'} "
            f"| “{_cell(r.get('spoken'))}” "
            f"| {'✓' if r.get('both_halves') else '✗'} "
            f"| {'✓' if r.get('false_trigger') else '—'} "
            f"| {r.get('seconds')} |"
        )
    lines.append("")
    # 'still failing' = rows expected to speak both halves that did not. A 'single'
    # row that correctly fell through is not a failure (a false trigger IS one).
    failing = [
        r
        for r in m["rows"]
        if not r.get("both_halves")
        and (r.get("expected_kind") != "single" or r.get("false_trigger"))
    ]
    if failing:
        lines.append("### rows still failing (plain reason)")
        lines.append("")
        for r in failing:
            lines.append(f"- {r['id']} ({r.get('expected_kind') or 'combo'}): {r.get('reason')}")
        lines.append("")
    return "\n".join(lines)


# --- the run ----------------------------------------------------------------------------------
async def _run(args: argparse.Namespace) -> int:
    # the sealed guard: BEFORE any relay, corpus, model or pipeline work
    sealed_info: dict[str, Any] | None = None
    if args.set == "sealed":
        if not args.i_know_this_is_the_final_run:
            raise RefuseError(
                "--set sealed is the one-time final run of the sealed combo set: it requires "
                "--i-know-this-is-the-final-run"
            )
        check_sealed_final_allowed()

    if args.set == "dev":
        raw_rows = load_dev_rows()
    elif args.set == "stand-in":
        raw_rows = load_standin_rows()
    else:
        raw_rows = load_sealed_rows()  # verifies the sha256 (refuses on a mismatch)
        sealed_info = {"sha256": sha256_file(SEALED_JSONL), "rows": len(raw_rows)}
    specs = [row_spec(r, args.set) for r in raw_rows]

    from voice_pipeline.doc_answer import passages_with_meta

    from voice_agent.rag.dbindex import DbIndex

    db, raw_root = corpus_db()
    if not db.is_file():
        raise RuntimeError(f"corpus DB not found: {db}")
    se = load_se()
    bench = load_bench()
    index = DbIndex(db, raw_root=raw_root)
    file_names = se.load_file_names(db)
    cards = se.load_cards(db)
    now = se.manila_now(args.today)
    if now is None:
        raise RuntimeError(f"--today must be a YYYY-MM-DD date (got {args.today!r})")

    transport = se.Relay(args.base_url, read_key(), args.model)
    print("relay preflight (one tiny free call)...", file=sys.stderr)
    bench.relay_preflight(transport, args.model)
    failures: list[str] = []
    if args.lane == "wholedoc":
        request = bench.make_doc_request_wholedoc(transport, args.model, se, failures)
    else:
        request = bench.make_doc_request(transport, args.model, se, failures)
    counter = RequestCounter(request)

    async def context_fn(q: str) -> list[dict[str, Any]]:
        if not isinstance(q, str):
            q = " ".join(str(x) for x in q) if isinstance(q, (list, tuple)) else str(q)
        # the lane's own retrieval, verbatim (ticket 330's bench wiring): wholedoc reads
        # whole files (doc_context), legacy the file passages (file_context)
        if args.lane == "wholedoc":
            raw = await asyncio.to_thread(index.doc_context, q[:DOCS_QUERY_MAX_CHARS])
        else:
            raw = await asyncio.to_thread(index.file_context, q[:DOCS_QUERY_MAX_CHARS])
        return passages_with_meta(raw)

    out_file = (
        sealed_final_path() if args.set == "sealed" else OUT_DIR / f"{args.set}-{args.lane}.json"
    )
    print(
        f"running {len(specs)} rows (set={args.set}, lane={args.lane}, answerer=local Qwen "
        f"relay ({args.model}), clock={args.today}) -> {out_file}",
        file=sys.stderr,
    )
    rows: list[dict[str, Any]] = []
    try:
        for i, spec in enumerate(specs, 1):
            rec = await run_row(
                spec,
                counter=counter,
                lane=args.lane,
                index=index,
                bench=bench,
                context_fn=context_fn,
                file_names=file_names,
                cards=cards,
                now=now,
            )
            rows.append(rec)
            print(
                f"  [{i}/{len(specs)}] {rec['id']} kind={rec['predicted_kind']} "
                f"both={'Y' if rec['both_halves'] else 'n'} "
                f"ft={'Y' if rec['false_trigger'] else 'n'} {rec['seconds']}s "
                f"spoken={bool(rec['spoken'])}",
                file=sys.stderr,
            )
    finally:
        index.close()
    if failures:
        print(f"relay failures (rows degraded by design): {failures[:5]}", file=sys.stderr)

    m = compute_metrics(args.set, args.lane, rows, sealed=sealed_info)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if args.set == "sealed":
        json_path = sealed_final_path()  # out/combos/sealed-final.json (the guard file)
    else:
        json_path = OUT_DIR / f"{args.set}-{args.lane}.json"
    json_path.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path = json_path.with_suffix(".md")
    md_path.write_text(render_md(m), encoding="utf-8")
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")
    print(render_md(m))
    return 0


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="bench_combos",
        description="ticket 333: the committed benchmark of the compound (doc+web) path",
    )
    ap.add_argument("--set", choices=("dev", "stand-in", "sealed"), required=True)
    ap.add_argument("--lane", choices=("wholedoc", "legacy"), required=True)
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--today", default=DEFAULT_TODAY)
    ap.add_argument(
        "--i-know-this-is-the-final-run",
        action="store_true",
        help="required for --set sealed: the one-time final run of the sealed combo set",
    )
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    src_dir = str(REPO_ROOT / "src")
    pipe_dir = str(REPO_ROOT / "pipeline" / "src")
    for d in (src_dir, pipe_dir):
        if d not in sys.path:
            sys.path.insert(0, d)
    try:
        return asyncio.run(_run(args))
    except (RefuseError, SealMismatchError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except (RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
