"""Ticket 366: the ci_gate questions stage must exercise the SHIPPED bounded
loop as a CASCADE behind the single pass (``DOC_LOOP``, default OFF) - the
same wiring ``scripts/bench_baselines.py`` and the production wholedoc lane
use (``voice_pipeline.doc_loop.cascade`` over the existing index).

Covered (all offline: fake model relay, tiny fixture corpus, no network):

  * the per-row result dict carries the ADDITIVE ``loop`` trace
    (loop_entered / loop_steps / stop_reason / loop_s / calls); flag off the
    key is ``None`` and the path is byte-identical to pre-366 (one model
    call, no loop code run).
  * step 0 accepted (its own checks passed) -> the row returns UNCHANGED and
    the loop never calls the model (one relay payload).
  * step 0 miss + loop-eligible kind (multi_file) -> the loop runs over the
    real index (``make_index_tools``): it reads the second file and the
    verified two-quote answer lands (stop_reason "verified").
  * step 0 miss + NOT loop-eligible (single_fact) -> no loop, one relay
    payload, the honest miss stands (stop_reason "not_eligible").
  * a loop answer whose quote is not verbatim in any file the loop read ->
    the step-0 miss stands (stop_reason "unverified_answer").
  * Integration: ``run_questions_stage`` with ``flags={"DOC_LOOP": "1"}``
    records ``doc_loop`` and the ``loop_summary`` (rows entered, stop
    reasons, extra latency); the ``strata`` row filter (the stop test's
    mechanism) narrows the active rows.

The real-voice_pipeline tests need the pipeline venv (the root venv cannot
import voice_pipeline: pipecat 1.13.0 vs the mcp package - ticket 379); they
skip with a reason anywhere else.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

_SPEC = importlib.util.spec_from_file_location("ci_gate_366", REPO / "scripts" / "ci_gate.py")
assert _SPEC and _SPEC.loader
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_366"] = cg
_SPEC.loader.exec_module(cg)


def _vp_or_skip() -> None:
    """The real voice_pipeline imports only in the pipeline venv (ticket 379)."""
    pytest.importorskip(
        "voice_pipeline.doc_reader",
        exc_type=ImportError,  # the root venv fails with a bare ImportError (pipecat/mcp)
        reason="real voice_pipeline only imports in the pipeline venv (ticket 379)",
    )


# --- fixtures -------------------------------------------------------------------
POLAND_TEXT = "Poland population report. The population of Poland is 38.5 million in 2026."
GDP_TEXT = (
    "World GDP dataset. Poland GDP is 812 billion USD in 2026. "
    "India GDP is 4.2 trillion USD in 2026."
)
TWO_THING_Q = "What is the population of Poland and what is its GDP in 2026?"
ONE_THING_Q = "What is the population of Poland in 2026?"

#: the verified two-file answer (the arm-A shape: one quote per fact, both
#: verbatim in their files) - the loop's final answer reuses it
TWO_FILE_ANSWER: dict[str, Any] = {
    "status": "answer",
    "answer": "38.5 million, 812 billion USD",
    "quotes": [
        {"file": "poland.txt", "quote": "The population of Poland is 38.5 million in 2026."},
        {"file": "gdp.txt", "quote": "Poland GDP is 812 billion USD in 2026."},
    ],
    "calc": None,
}
ONE_FILE_ANSWER: dict[str, Any] = {
    "status": "answer",
    "answer": "38.5 million",
    "file": "poland.txt",
    "quote": "The population of Poland is 38.5 million in 2026.",
}
MISS: dict[str, Any] = {"status": "none", "answer": ""}


class _FakeRelay:
    """A fake OpenAI-style relay: scripted per-question reply STACKS (consumed
    in call order, so a step-0 reply and loop replies for the same row are
    distinct), a record of every payload. Anything unscripted misses."""

    def __init__(self, replies: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self._replies = {k: list(v) for k, v in (replies or {}).items()}
        self.payloads: list[dict[str, Any]] = []

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.payloads.append(payload)
        content = payload["messages"][1]["content"]
        reply: dict[str, Any] = dict(MISS)
        for q, stack in self._replies.items():
            if q in content:
                reply = stack.pop(0) if stack else dict(MISS)
                break
        return {
            "choices": [{"message": {"content": json.dumps(reply)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }


def _payload_docs(payload: dict[str, Any]) -> tuple[str, str]:
    """(system, user-content) of one relay payload."""
    msgs = {m["role"]: m["content"] for m in payload["messages"]}
    return msgs["system"], msgs["user"]


def _build_corpus_db(corpus_dir: Path, db_path: Path) -> None:
    """Two tiny text files, ingested with the real (offline) ingest."""
    corpus_dir.mkdir(parents=True, exist_ok=True)
    (corpus_dir / "poland.txt").write_text(POLAND_TEXT, encoding="utf-8")
    (corpus_dir / "gdp.txt").write_text(GDP_TEXT, encoding="utf-8")
    from voice_agent.rag.ingest import ingest

    ingest(corpus_dir, db_path, workers=0, ocr_run=False)


@pytest.fixture()
def corpus_and_db(tmp_path: Path) -> tuple[Path, Path]:
    _vp_or_skip()
    corpus_dir = tmp_path / "corpus"
    db_path = tmp_path / "corpus.db"
    _build_corpus_db(corpus_dir, db_path)
    return corpus_dir, db_path


def _make_ask(
    corpus_dir: Path, db_path: Path, *, multifile: bool, doc_loop: bool, relay: _FakeRelay
) -> Any:
    ask_fn, _guard = cg._make_default_ask_fn(
        db_path=db_path,
        corpus_dir=corpus_dir,
        lane="wholedoc",
        answerer="qwen",
        max_usd=None,
        ledger=None,
        model="fake-model",
        base_url="http://127.0.0.1:1/v1",
        today="2026-12-03",
        budget_s=30.0,
        transport=relay,
        multifile=multifile,
        doc_loop=doc_loop,
    )
    return ask_fn


def _run_row(ask_fn: Any, question: str) -> dict[str, Any]:
    return asyncio.run(
        ask_fn(
            {
                "id": "t366",
                "question": question,
                "gold_answer": "",
                "unanswerable": False,
                "files": [],
            }
        )
    )


# --- 1. flag semantics (pure; no voice_pipeline needed) --------------------------
def test_doc_loop_flag_semantics() -> None:
    assert cg._flag_on({"DOC_LOOP": "1"}, "DOC_LOOP") is True
    for val in ("true", "TRUE", "On", "on ", "yes"):
        assert cg._flag_on({"DOC_LOOP": val}, "DOC_LOOP") is True, val
    for val in ("0", "off", "2", "", "false", "nope", "tru"):
        assert cg._flag_on({"DOC_LOOP": val}, "DOC_LOOP") is False, val
    assert cg._flag_on({}, "DOC_LOOP") is False
    assert cg._flag_on(None, "DOC_LOOP") is False


# --- 2. flag off: byte-identical, no loop code, loop key None --------------------
def test_ask_fn_doc_loop_off_is_the_single_pass(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import READER_SYSTEM

    corpus_dir, db_path = corpus_and_db
    relay = _FakeRelay({TWO_THING_Q: [TWO_FILE_ANSWER]})
    ask_fn = _make_ask(corpus_dir, db_path, multifile=False, doc_loop=False, relay=relay)
    res = _run_row(ask_fn, TWO_THING_Q)
    # ONE model call: the single pass only (no cascade call after a miss -
    # single_fact? no: the kind is loop-eligible, so this pins that the FLAG
    # off means no loop even for an eligible miss)
    assert len(relay.payloads) == 1
    system, content = _payload_docs(relay.payloads[0])
    assert system.startswith(READER_SYSTEM)  # the single-file reader prompt
    assert "search_files" not in system
    assert res["loop"] is None
    assert res["status"] == "none"  # the single-file reader refused the two-file reply
    assert res["calls"] == 1


# --- 3. step 0 accepted -> returned unchanged, the loop never runs ---------------
def test_step0_accepted_never_enters_the_loop(corpus_and_db) -> None:
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    relay = _FakeRelay({TWO_THING_Q: [TWO_FILE_ANSWER]})
    ask_fn = _make_ask(corpus_dir, db_path, multifile=True, doc_loop=True, relay=relay)
    res = _run_row(ask_fn, TWO_THING_Q)
    # the single pass (multi-file context + per-file verification) answered it:
    # ONE relay payload, the loop never called the model
    assert len(relay.payloads) == 1
    assert res["status"] == "accepted"
    assert res["calls"] == 1
    tr = res["loop"]
    assert tr["loop_entered"] is False
    assert tr["loop_steps"] == 0
    assert tr["stop_reason"] is None
    assert tr["calls"] == 1


# --- 4. step 0 miss + eligible kind -> the loop reads the second file and wins ---
def test_step0_miss_loop_finds_second_file(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_loop as dl

    corpus_dir, db_path = corpus_and_db
    # call 1 (step 0, single-file context): the model refuses; call 2 (the
    # loop): it reads poland.txt over the REAL index; call 3: the verified answer
    relay = _FakeRelay(
        {
            TWO_THING_Q: [
                MISS,
                {
                    "tool": {
                        "name": "read_segments",
                        "args": {"file": "poland.txt", "query": "Poland population"},
                    }
                },
                TWO_FILE_ANSWER,
            ]
        }
    )
    ask_fn = _make_ask(corpus_dir, db_path, multifile=False, doc_loop=True, relay=relay)
    res = _run_row(ask_fn, TWO_THING_Q)
    assert len(relay.payloads) == 3
    # the loop's system prompt carries the tool contract; the seed document is
    # the step-0 context (single file: gdp.txt is the top file for this
    # question - poland.txt is what the loop has to fetch)
    system, content = _payload_docs(relay.payloads[1])
    assert "search_files" in system
    assert "read_segments" in system
    assert "### FILE: gdp.txt" in content
    assert "### FILE: poland.txt" not in content  # the seed is step 0's context only
    # the tool result (from the real DbIndex window) rides on the next payload
    _, content3 = _payload_docs(relay.payloads[2])
    assert POLAND_TEXT in content3
    # the verified answer: stop_reason "verified", the honest miss became a win
    assert res["status"] == "accepted"
    assert "38.5 million" in res["spoken"] and "812 billion" in res["spoken"]
    tr = res["loop"]
    assert tr["loop_entered"] is True
    assert tr["loop_steps"] == 2
    assert tr["stop_reason"] == "verified"
    assert tr["calls"] == 3
    assert dl.LOOP_MAX_PROPOSAL_STEPS == 3


# --- 5. step 0 miss + ineligible kind -> no loop, the honest miss stands ---------
def test_step0_miss_ineligible_kind_no_loop(corpus_and_db) -> None:
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    relay = _FakeRelay({ONE_THING_Q: [MISS]})
    ask_fn = _make_ask(corpus_dir, db_path, multifile=False, doc_loop=True, relay=relay)
    res = _run_row(ask_fn, ONE_THING_Q)
    # single_fact never enters: exactly one relay payload (step 0 only)
    assert len(relay.payloads) == 1
    assert res["status"] == "none"
    assert res["calls"] == 1
    tr = res["loop"]
    assert tr["loop_entered"] is False
    assert tr["stop_reason"] == "not_eligible"


# --- 6. an unverifiable loop answer -> the step-0 miss stands --------------------
def test_unverifiable_loop_answer_keeps_the_miss(corpus_and_db) -> None:
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    # the loop answers straight away (no tool call) with a quote that appears
    # in NO file: the per-file guard vetoes it. Ticket 384: the first
    # unverified answer gets ONE verbatim-quote retry; the retry's answer runs
    # the SAME guards (here the unscripted reply is another miss), so a second
    # unverified answer still stops the loop with the step-0 miss standing.
    fake = {
        "status": "answer",
        "answer": "999 trillion",
        "quotes": [{"file": "gdp.txt", "quote": "GDP is 999 trillion in 2026."}],
        "calc": None,
    }
    relay = _FakeRelay({TWO_THING_Q: [MISS, fake, fake]})
    ask_fn = _make_ask(corpus_dir, db_path, multifile=False, doc_loop=True, relay=relay)
    res = _run_row(ask_fn, TWO_THING_Q)
    assert len(relay.payloads) == 3
    assert res["status"] == "none"  # the step-0 honest miss stands
    tr = res["loop"]
    assert tr["loop_entered"] is True
    assert tr["loop_steps"] == 2
    assert tr["stop_reason"] == "unverified_answer"


# --- 7. integration: run_questions_stage with DOC_LOOP=1 --------------------------
def _write_questions(path: Path) -> None:
    rows = [
        {
            "id": "mf-1",
            "tier": "core",
            "stratum": "multi_file_existing",
            "question": TWO_THING_Q,
            "gold_answer": "38.5 million, 812 billion USD",
            "accepted": [],
            "files": [{"path": "poland.txt"}, {"path": "gdp.txt"}],
            "unanswerable": False,
            "needs_369": False,
            "needs_359c": False,
            "scoring": {"type": "list"},
        },
        {
            "id": "sf-1",
            "tier": "core",
            "stratum": "single_fact",
            "question": ONE_THING_Q,
            "gold_answer": "38.5 million",
            "accepted": [],
            "files": [{"path": "poland.txt"}],
            "unanswerable": False,
            "needs_369": False,
            "needs_359c": False,
            "scoring": {"type": "float", "rel_tol": 0.01, "abs_tol": 0.0},
        },
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _stage_replies() -> dict[str, list[dict[str, Any]]]:
    """mf-1: step 0 misses (its single-file seed is gdp.txt, the top file),
    the loop reads poland.txt and answers (2 loop calls).
    sf-1: step 0 answers directly (no loop)."""
    return {
        TWO_THING_Q: [
            MISS,
            {
                "tool": {
                    "name": "read_segments",
                    "args": {"file": "poland.txt", "query": "Poland population"},
                }
            },
            TWO_FILE_ANSWER,
        ],
        ONE_THING_Q: [ONE_FILE_ANSWER],
    }


def test_run_questions_stage_doc_loop_end_to_end(tmp_path: Path, corpus_and_db) -> None:
    """The DEFAULT ask_fn with --flags DOC_LOOP=1: the eligible miss enters the
    loop (and wins), the single-fact row finishes at step 0, the stage records
    doc_loop + the loop summary."""
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    golden = tmp_path / "golden"
    golden.mkdir()
    _write_questions(golden / "questions.jsonl")
    out_dir = tmp_path / "out_loop"

    stage = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_dir,
        answerer="qwen",
        tier="core",
        flags={"DOC_LOOP": "1"},
        transport=_FakeRelay(_stage_replies()),
    )
    assert stage["doc_loop"] is True
    assert stage["doc_multifile"] is False
    assert stage["strata"] is None
    assert stage["counts"]["active"] == 2
    by_id = {r["id"]: r for r in stage["rows"]}
    # the two-file row: the loop entered, read the second file, and won
    assert by_id["mf-1"]["status"] == "accepted"
    assert by_id["mf-1"]["verdict"] == "right", by_id["mf-1"]
    assert by_id["mf-1"]["loop"]["loop_entered"] is True
    assert by_id["mf-1"]["loop"]["stop_reason"] == "verified"
    # the single-fact row: step 0 answered, the loop never entered
    assert by_id["sf-1"]["verdict"] == "right", by_id["sf-1"]
    assert by_id["sf-1"]["loop"]["loop_entered"] is False
    # the loop summary: one row entered, one verified stop
    ls = stage["loop_summary"]
    assert ls["rows"] == 2
    assert ls["entered"] == 1
    assert ls["entered_ids"] == ["mf-1"]
    assert ls["verified"] == 1
    assert ls["stop_reasons"] == {"verified": 1}
    assert ls["steps_histogram"] == {"2": 1}
    assert ls["extra_p50_s"] is not None and ls["extra_p95_s"] is not None

    # flag off: the same stage is the pre-366 path (doc_loop False, no loop
    # traces, the two-file row abstains on the single-file context)
    out_dir2 = tmp_path / "out_off"
    stage_off = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_dir2,
        answerer="qwen",
        tier="core",
        flags={},
        transport=_FakeRelay(_stage_replies()),
    )
    assert stage_off["doc_loop"] is False
    by_id_off = {r["id"]: r for r in stage_off["rows"]}
    assert by_id_off["mf-1"]["status"] == "none"  # single-file context, honest miss
    assert by_id_off["mf-1"]["loop"] is None
    assert by_id_off["sf-1"]["verdict"] == "right"
    assert stage_off["loop_summary"]["entered"] == 0


def test_run_questions_stage_strata_filter(tmp_path: Path, corpus_and_db) -> None:
    """The stop test's row filter: --strata narrows the active rows (the
    single-file strata for Gate B)."""
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    golden = tmp_path / "golden"
    golden.mkdir()
    _write_questions(golden / "questions.jsonl")
    out_dir = tmp_path / "out_strata"

    stage = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_dir,
        answerer="qwen",
        tier="core",
        flags={"DOC_LOOP": "1"},
        strata=["single_fact"],
        transport=_FakeRelay(_stage_replies()),
    )
    assert stage["strata"] == ["single_fact"]
    assert stage["counts"]["total_loaded"] == 2
    assert stage["counts"]["active"] == 1
    ids = {r["id"] for r in stage["rows"]}
    assert ids == {"sf-1"}  # the multi-file row was filtered out
    # sf-1's step-0 answer stands: the single-fact row finishes at step 0
    # (the DOC_LOOP_FORCE parser-gate bypass is pinned in
    # pipeline/tests/test_doc_loop_366.py, where it reads the env)
    assert stage["rows"][0]["verdict"] == "right"
    assert stage["rows"][0]["loop"]["loop_entered"] is False
