"""Ticket 380: the ci_gate questions stage must exercise the shipped multi-file
reader (DOC_MULTIFILE) — the SAME context assembly scripts/bench_baselines.py
measures, reused (not duplicated) via ``bench_baselines.wholedoc_context_fn``.

Covered:
  * ``_flag_on`` semantics (ON only for 1/true/on/yes, like the pipeline's env
    flag; everything else off).
  * ``wholedoc_context_fn`` flag off == the pre-380 single-file context
    (``DbIndex.doc_context`` under the query cap, verbatim).
  * ``wholedoc_context_fn`` flag on + a two-thing question == the multi-file
    context (overall top file + best windowed file per segment, merged under
    MULTIFILE_TOTAL_CHARS / MULTIFILE_MAX_FILES).
  * ``_make_default_ask_fn`` flag off: the model gets the single-file document
    and the single-file reader prompt (byte-identical wiring to pre-380).
  * ``_make_default_ask_fn`` flag on: the model gets the multi-file document
    (both files' headers) and the multi-file reader prompt, per question;
    single-thing questions keep the single-file path even with the flag on.
  * Integration: ``run_questions_stage`` with ``flags={"DOC_MULTIFILE": "1"}``
    and the DEFAULT ask_fn (a fake model relay, no network) answers a
    two-file row from both files and records ``doc_multifile``.

The real-voice_pipeline tests need the pipeline venv (the root venv cannot
import voice_pipeline: pipecat 1.13.0 vs the mcp package — ticket 379); they
skip with a reason anywhere else. Everything here is offline: fake model
replies, tiny fixture corpus, no network / paid calls / secrets.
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

_SPEC = importlib.util.spec_from_file_location("ci_gate_380", REPO / "scripts" / "ci_gate.py")
assert _SPEC and _SPEC.loader
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_380"] = cg
_SPEC.loader.exec_module(cg)


def _vp_or_skip():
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

#: the fake model's replies, keyed by question (the relay is a stub)
REPLIES: dict[str, dict[str, Any]] = {
    TWO_THING_Q: {
        "status": "answer",
        "answer": "38.5 million, 812 billion USD",
        "quotes": [
            {
                "file": "poland.txt",
                "quote": "The population of Poland is 38.5 million in 2026.",
            },
            {"file": "gdp.txt", "quote": "Poland GDP is 812 billion USD in 2026."},
        ],
        "calc": None,
    },
    ONE_THING_Q: {
        "status": "answer",
        "answer": "38.5 million",
        "file": "poland.txt",
        "quote": "The population of Poland is 38.5 million in 2026.",
    },
}


class _FakeRelay:
    """A fake OpenAI-style relay: records every payload, answers from REPLIES."""

    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.payloads.append(payload)
        content = payload["messages"][1]["content"]
        # answer from the question the model is actually shown (the question is
        # embedded in the reader's user content)
        reply = next((r for q, r in REPLIES.items() if q in content), None)
        if reply is None:
            reply = {"status": "none", "answer": ""}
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


def _make_ask(corpus_dir: Path, db_path: Path, multifile: bool, relay: _FakeRelay) -> Any:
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
    )
    return ask_fn


def _run_row(ask_fn: Any, question: str) -> dict[str, Any]:
    return asyncio.run(
        ask_fn(
            {
                "id": "t380",
                "question": question,
                "gold_answer": "",
                "unanswerable": False,
                "files": [],
            }
        )
    )


def _bench_baselines_mod() -> Any:
    return cg.load_baselines_mod()


# --- 1. flag semantics (pure) ----------------------------------------------------
def test_flag_on_semantics() -> None:
    assert cg._flag_on({"DOC_MULTIFILE": "1"}, "DOC_MULTIFILE") is True
    for val in ("true", "TRUE", "On", "on ", "yes"):
        assert cg._flag_on({"DOC_MULTIFILE": val}, "DOC_MULTIFILE") is True, val
    for val in ("0", "off", "2", "", "false", "nope"):
        assert cg._flag_on({"DOC_MULTIFILE": val}, "DOC_MULTIFILE") is False, val
    assert cg._flag_on({}, "DOC_MULTIFILE") is False
    assert cg._flag_on(None, "DOC_MULTIFILE") is False
    assert cg._flag_on({"OTHER": "1"}, "DOC_MULTIFILE") is False


# --- 2. wholedoc_context_fn: flag off is the pre-380 single-file context ---------
def test_context_fn_flag_off_is_single_file(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_reader as dr
    from voice_pipeline.doc_answer import passages_with_meta

    from voice_agent.rag.dbindex import DbIndex

    corpus_dir, db_path = corpus_and_db
    index = DbIndex(db_path, raw_root=corpus_dir)
    ctx = _bench_baselines_mod().wholedoc_context_fn(index, query_max_chars=2000, multifile=False)
    # a two-thing question must STILL get the single top file with the flag off
    passages = asyncio.run(ctx(TWO_THING_Q))
    expected = passages_with_meta(index.doc_context(TWO_THING_Q[:2000]))
    assert passages == expected
    assert len({p["source"] for p in passages}) == 1
    index.close()

    # and the doc_reader flag helper is untouched (env default off)
    import os

    old = os.environ.pop("DOC_MULTIFILE", None)
    try:
        assert dr.doc_multifile_enabled() is False
    finally:
        if old is not None:
            os.environ["DOC_MULTIFILE"] = old


# --- 3. wholedoc_context_fn: flag on builds the multi-file context ----------------
def test_context_fn_flag_on_builds_multifile_context(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_reader as dr

    from voice_agent.rag.dbindex import DbIndex

    corpus_dir, db_path = corpus_and_db
    index = DbIndex(db_path, raw_root=corpus_dir)
    ctx = _bench_baselines_mod().wholedoc_context_fn(index, query_max_chars=2000, multifile=True)
    passages = asyncio.run(ctx(TWO_THING_Q))
    sources = [p["source"] for p in passages]
    # both files are in the context (overall top file + the per-segment files)
    assert set(sources) == {"poland.txt", "gdp.txt"}
    assert len(sources) <= dr.MULTIFILE_MAX_FILES
    assert sum(len(p["text"]) for p in passages) <= dr.MULTIFILE_TOTAL_CHARS
    joined = "\n".join(p["text"] for p in passages)
    assert POLAND_TEXT in joined
    assert GDP_TEXT in joined
    # single-thing question: the flag on does NOT change the single-file context
    single = asyncio.run(ctx(ONE_THING_Q))
    assert {p["source"] for p in single} == {"poland.txt"}
    expected_single = index.doc_context(ONE_THING_Q[:2000])
    from voice_pipeline.doc_answer import passages_with_meta

    assert single == passages_with_meta(expected_single)
    index.close()


# --- 4. ask_fn flag off: byte-identical single-file wiring ------------------------
def test_ask_fn_flag_off_single_file_prompt_and_context(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import READER_SYSTEM

    corpus_dir, db_path = corpus_and_db
    relay = _FakeRelay()
    ask_fn = _make_ask(corpus_dir, db_path, multifile=False, relay=relay)
    res = _run_row(ask_fn, TWO_THING_Q)
    assert len(relay.payloads) == 1
    system, content = _payload_docs(relay.payloads[0])
    # the single-file reader prompt, not the multi-file one
    assert system.startswith(READER_SYSTEM)
    assert "MORE THAN ONE file" not in system
    # exactly one file in the document, whatever the question names
    assert content.count("### FILE:") == 1
    assert res["status"] == "none"  # the fake model refused (no single-file reply)
    assert res["calls"] == 1


# --- 5. ask_fn flag on: the multi-file context and prompt reach the model ---------
def test_ask_fn_flag_on_multifile_context_passed(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import READER_SYSTEM_MULTIFILE

    corpus_dir, db_path = corpus_and_db
    relay = _FakeRelay()
    ask_fn = _make_ask(corpus_dir, db_path, multifile=True, relay=relay)
    res = _run_row(ask_fn, TWO_THING_Q)
    assert len(relay.payloads) == 1
    system, content = _payload_docs(relay.payloads[0])
    # the multi-file reader prompt and BOTH files' headers in the document
    assert system.startswith(READER_SYSTEM_MULTIFILE)
    assert "MORE THAN ONE file" in system
    assert "### FILE: poland.txt" in content
    assert "### FILE: gdp.txt" in content
    # the per-file verification accepted the two quotes; one model call
    assert res["status"] == "accepted"
    assert res["file"] == "poland.txt"
    assert res["calls"] == 1
    assert "38.5 million" in res["spoken"] and "812 billion" in res["spoken"]


# --- 6. ask_fn flag on, single-thing question: unchanged single-file path ---------
def test_ask_fn_flag_on_single_thing_stays_single_file(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import READER_SYSTEM

    corpus_dir, db_path = corpus_and_db
    relay = _FakeRelay()
    ask_fn = _make_ask(corpus_dir, db_path, multifile=True, relay=relay)
    res = _run_row(ask_fn, ONE_THING_Q)
    assert len(relay.payloads) == 1
    system, content = _payload_docs(relay.payloads[0])
    assert system.startswith(READER_SYSTEM)
    assert "MORE THAN ONE file" not in system
    assert content.count("### FILE:") == 1
    assert "### FILE: poland.txt" in content
    assert res["status"] == "accepted"
    assert res["file"] == "poland.txt"
    assert "38.5 million" in res["spoken"]


# --- 7. integration: run_questions_stage with DOC_MULTIFILE=1 ---------------------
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


def test_run_questions_stage_doc_multifile_end_to_end(tmp_path: Path, corpus_and_db) -> None:
    """The DEFAULT ask_fn (no injected ask_fn) with --flags DOC_MULTIFILE=1 must
    build the multi-file context for two-file rows and record the flag in the
    stage result — the fake model answers from what it was actually shown."""
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    golden = tmp_path / "golden"
    golden.mkdir()
    _write_questions(golden / "questions.jsonl")
    out_dir = tmp_path / "out_mf"

    stage = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_dir,
        answerer="qwen",
        tier="core",
        flags={"DOC_MULTIFILE": "1"},
        transport=_FakeRelay(),
    )
    assert stage["doc_multifile"] is True
    assert stage["counts"]["active"] == 2
    assert stage["counts"]["answered"] == 2
    by_id = {r["id"]: r for r in stage["rows"]}
    # the two-file row was answered from BOTH files (the fake model only answers
    # when it is shown the facts it cites — the multi-file context was passed)
    assert by_id["mf-1"]["verdict"] == "right", by_id["mf-1"]
    assert by_id["mf-1"]["status"] == "accepted"
    assert by_id["mf-1"]["file"] == "poland.txt"
    assert by_id["sf-1"]["verdict"] == "right", by_id["sf-1"]
    assert stage["overall"]["accuracy"] == 1.0

    # default off: the same stage records doc_multifile False (the wiring is
    # the pre-380 single-file path; the two-file row abstains as expected)
    out_dir2 = tmp_path / "out_off"
    stage_off = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_dir2,
        answerer="qwen",
        tier="core",
        flags={},
        transport=_FakeRelay(),
    )
    assert stage_off["doc_multifile"] is False
    by_id_off = {r["id"]: r for r in stage_off["rows"]}
    assert by_id_off["mf-1"]["status"] == "none"  # single-file context, honest miss
    assert by_id_off["sf-1"]["verdict"] == "right"
