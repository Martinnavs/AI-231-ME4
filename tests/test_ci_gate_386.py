"""Ticket 386: the ci_gate questions stage must carry the CODE-driven bridge
hop (``DOC_BRIDGE_HOP``, default OFF; only effective when ``DOC_LOOP`` is on)
- the same wiring ``scripts/bench_baselines.py`` (the flag rides on the rows)
and the production wholedoc lane use (``voice_pipeline.doc_bridge.bridge_hop``
inside ``voice_pipeline.doc_loop.cascade``).

Covered (all offline: fake model relay, tiny fixture corpus, no network):

  * the flag map is the source of truth: ``doc_bridge = _flag_on(flags,
    "DOC_BRIDGE_HOP") and doc_loop`` - DOC_BRIDGE_HOP alone (no DOC_LOOP)
    changes nothing (the stage records ``doc_bridge=False`` and the rows
    carry ``loop=None``, byte-identical to the pre-366 path);
  * the ask_fn passes the bridge flag to the cascade explicitly (the
    in-process questions mode never sees the flag in the process env), so
    ``--flags DOC_BRIDGE_HOP=1,DOC_LOOP=1`` drives the bridge;
  * step 0 miss + multi_hop question: the bridge runs call A (the small
    extraction schema) and call B (the SAME verified-answer contract as the
    loop) over the real index; a verified two-file answer lands and the row's
    additive ``loop`` dict carries the bridge keys (``bridge_entered``,
    ``bridge_verified``, ``bridge_stop_reason``, ``bridge_calls``,
    ``bridge_s``) with ``loop_entered=False`` (the free loop never ran);
  * flag off (DOC_LOOP on, DOC_BRIDGE_HOP off): the same row runs the
    PRE-386 free loop (the loop prompt, not the bridge prompt) and the row's
    trace carries NO bridge keys (byte-identical to pre-386);
  * a bridge quote that is not verbatim in the seed falls through to the
    free loop (no behaviour change versus today);
  * the stage records ``doc_bridge`` + the ``bridge_summary`` (rows entered,
    verified, stop reasons, extra latency) and the per-stratum
    ``bridge_entered`` count.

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

_SPEC = importlib.util.spec_from_file_location("ci_gate_386", REPO / "scripts" / "ci_gate.py")
assert _SPEC and _SPEC.loader
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_386"] = cg
_SPEC.loader.exec_module(cg)


def _vp_or_skip() -> None:
    """The real voice_pipeline imports only in the pipeline venv (ticket 379)."""
    pytest.importorskip(
        "voice_pipeline.doc_reader",
        exc_type=ImportError,  # the root venv fails with a bare ImportError (pipecat/mcp)
        reason="real voice_pipeline only imports in the pipeline venv (ticket 379)",
    )


# --- fixtures -------------------------------------------------------------------
#: the seed file (step 0's top file): names the person, states the country -
#: the bridge value. The second file has the asked value (the ticket 386
#: shape: "the Pakistani actress Hina Altaf: ... her country's rate").
ACTRESS_TEXT = "Hina Altaf bio. Hina Altaf is a Pakistani actress. She starred in the drama Noor."
STATS_TEXT = (
    "Pakistan health statistics. Pakistan's under-five mortality rate was 64 per 1000 in 2022."
)
Q_BRIDGE = (
    "The Pakistani actress Hina Altaf: what was her country's under-five mortality rate in 2022?"
)

#: call A's scripted extraction reply (bridge_quote is verbatim in the seed)
BRIDGE_REPLY: dict[str, Any] = {
    "bridge": "Pakistan",
    "bridge_quote": "Hina Altaf is a Pakistani actress.",
    "second_query": "Pakistan under-five mortality rate 2022",
}

#: the verified two-file answer (one verbatim quote per fact, per file) -
#: call B's reply, and the free loop's final answer on the flag-off path
TWO_FILE_ANSWER: dict[str, Any] = {
    "status": "answer",
    "answer": "64 per 1000",
    "quotes": [
        {"file": "actress.txt", "quote": "Hina Altaf is a Pakistani actress."},
        {
            "file": "stats.txt",
            "quote": "Pakistan's under-five mortality rate was 64 per 1000 in 2022.",
        },
    ],
    "calc": None,
}
MISS: dict[str, Any] = {"status": "none", "answer": ""}


class _FakeRelay:
    """A fake OpenAI-style relay: scripted per-question reply STACKS (consumed
    in call order, so a step-0 reply and bridge replies for the same row are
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
    (corpus_dir / "actress.txt").write_text(ACTRESS_TEXT, encoding="utf-8")
    (corpus_dir / "stats.txt").write_text(STATS_TEXT, encoding="utf-8")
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
    corpus_dir: Path,
    db_path: Path,
    *,
    multifile: bool,
    doc_loop: bool,
    doc_bridge: bool,
    relay: _FakeRelay,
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
        doc_bridge=doc_bridge,
    )
    return ask_fn


def _run_row(ask_fn: Any, question: str) -> dict[str, Any]:
    return asyncio.run(
        ask_fn(
            {
                "id": "t386",
                "question": question,
                "gold_answer": "",
                "unanswerable": False,
                "files": [],
            }
        )
    )


# --- 1. flag semantics (pure; no voice_pipeline needed) --------------------------
def test_bridge_flag_semantics() -> None:
    assert cg._flag_on({"DOC_BRIDGE_HOP": "1"}, "DOC_BRIDGE_HOP") is True
    for val in ("true", "TRUE", "On", "on ", "yes"):
        assert cg._flag_on({"DOC_BRIDGE_HOP": val}, "DOC_BRIDGE_HOP") is True, val
    for val in ("0", "off", "2", "", "false", "nope", "tru"):
        assert cg._flag_on({"DOC_BRIDGE_HOP": val}, "DOC_BRIDGE_HOP") is False, val
    assert cg._flag_on({}, "DOC_BRIDGE_HOP") is False
    assert cg._flag_on(None, "DOC_BRIDGE_HOP") is False


def test_bridge_summary_pure() -> None:
    rows = [
        {
            "id": "a",
            "loop": {
                "loop_entered": False,
                "bridge_entered": True,
                "bridge_verified": True,
                "bridge_stop_reason": "verified",
                "bridge_calls": 2,
                "bridge_s": 1.5,
            },
        },
        {
            "id": "b",
            "loop": {
                "loop_entered": True,
                "bridge_entered": True,
                "bridge_verified": False,
                "bridge_stop_reason": "bridge_quote_unverified",
                "bridge_calls": 1,
                "bridge_s": 0.7,
            },
        },
        {"id": "c", "loop": None},  # flag off: the row carries no loop dict
    ]
    s = cg._bridge_summary(rows)
    assert s["rows"] == 3
    assert s["entered"] == 2
    assert s["entered_ids"] == ["a", "b"]
    assert s["verified"] == 1
    assert s["stop_reasons"] == {"bridge_quote_unverified": 1, "verified": 1}
    assert s["extra_p50_s"] is not None and s["extra_p95_s"] is not None
    # nothing entered: an all-zero summary (flag off)
    s0 = cg._bridge_summary([{"id": "c", "loop": None}])
    assert s0["entered"] == 0 and s0["verified"] == 0
    assert s0["stop_reasons"] == {}
    assert s0["extra_p50_s"] is None and s0["extra_p95_s"] is None


# --- 2. the bridge on: call A + call B over the real index -----------------------
def test_ask_fn_bridge_verified_two_file_answer(corpus_and_db) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_bridge import BRIDGE_SYSTEM
    from voice_pipeline.doc_reader import READER_SYSTEM_MULTIFILE

    corpus_dir, db_path = corpus_and_db
    # call 1 (step 0, single-file context: actress.txt): the model refuses;
    # call 2 (call A): the bridge extraction; call 3 (call B): the verified
    # two-file answer over the seed + the code step's stats.txt window
    relay = _FakeRelay({Q_BRIDGE: [MISS, BRIDGE_REPLY, TWO_FILE_ANSWER]})
    ask_fn = _make_ask(
        corpus_dir, db_path, multifile=False, doc_loop=True, doc_bridge=True, relay=relay
    )
    res = _run_row(ask_fn, Q_BRIDGE)
    assert len(relay.payloads) == 3
    # call A: the bridge's small extraction schema (NOT the loop's tool prompt)
    system_a, content_a = _payload_docs(relay.payloads[1])
    assert system_a.startswith(BRIDGE_SYSTEM)
    assert "search_files" not in system_a
    assert "### FILE: actress.txt" in content_a  # the seed (step 0's context)
    assert "### FILE: stats.txt" not in content_a  # call A sees the seed only
    # call B: the SAME verified-answer contract as the loop (the arm-A
    # multi-file reader), over the seed + the second-hop window
    system_b, content_b = _payload_docs(relay.payloads[2])
    assert system_b.startswith(READER_SYSTEM_MULTIFILE)
    assert "### FILE: actress.txt" in content_b
    assert "### FILE: stats.txt" in content_b
    # the verified answer lands; the free loop NEVER ran
    assert res["status"] == "accepted"
    assert "64 per 1000" in res["spoken"]
    tr = res["loop"]
    assert tr["loop_entered"] is False
    assert tr["loop_steps"] == 0
    assert tr["stop_reason"] is None
    assert tr["bridge_entered"] is True
    assert tr["bridge_verified"] is True
    assert tr["bridge_stop_reason"] == "verified"
    assert tr["bridge_calls"] == 2
    assert tr["bridge_s"] >= 0.0
    assert tr["calls"] == 3  # step 0 (1) + the bridge's two calls


# --- 3. the bridge off: the pre-386 free loop, no bridge keys --------------------
def test_ask_fn_bridge_flag_off_runs_the_free_loop(corpus_and_db) -> None:
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    # the PRE-386 path: step 0 misses, the free loop decides its own tools -
    # it reads stats.txt and answers (the same win the bridge got, model-driven)
    relay = _FakeRelay(
        {
            Q_BRIDGE: [
                MISS,
                {
                    "tool": {
                        "name": "read_segments",
                        "args": {"file": "stats.txt", "query": "under-five mortality 2022"},
                    }
                },
                TWO_FILE_ANSWER,
            ]
        }
    )
    ask_fn = _make_ask(
        corpus_dir, db_path, multifile=False, doc_loop=True, doc_bridge=False, relay=relay
    )
    res = _run_row(ask_fn, Q_BRIDGE)
    assert len(relay.payloads) == 3
    # payload 2 is the LOOP's tool prompt (not the bridge's extraction prompt)
    system_l, _ = _payload_docs(relay.payloads[1])
    assert "search_files" in system_l
    assert "read_segments" in system_l
    assert "only extracts the BRIDGE" not in system_l
    assert res["status"] == "accepted"
    tr = res["loop"]
    assert tr["loop_entered"] is True
    assert tr["stop_reason"] == "verified"
    # the trace carries NO bridge keys (byte-identical to the pre-386 shape)
    for key in ("bridge_entered", "bridge_verified", "bridge_stop_reason", "bridge_calls"):
        assert key not in tr, key
    assert tr["calls"] == 3


def test_ask_fn_doc_loop_off_is_byte_identical_even_with_bridge_flag(corpus_and_db) -> None:
    _vp_or_skip()
    # DOC_BRIDGE_HOP without DOC_LOOP: the gate's own wiring computes
    # doc_bridge = flag and doc_loop (False), and the cascade never runs -
    # one model call, loop key None (the pre-366 path)
    corpus_dir, db_path = corpus_and_db
    relay = _FakeRelay({Q_BRIDGE: [MISS]})
    ask_fn = _make_ask(
        corpus_dir, db_path, multifile=False, doc_loop=False, doc_bridge=False, relay=relay
    )
    res = _run_row(ask_fn, Q_BRIDGE)
    assert len(relay.payloads) == 1
    assert res["status"] == "none"
    assert res["loop"] is None
    assert res["calls"] == 1


# --- 4. the fall-through: an unverified bridge quote -> the free loop -------------
def test_ask_fn_bridge_unverified_quote_falls_through_to_the_loop(corpus_and_db) -> None:
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    # call A invents the quote: CODE's verbatim check refuses it and the
    # EXISTING free loop runs (no behaviour change versus today) - it reads
    # stats.txt and answers
    bad_bridge = dict(BRIDGE_REPLY, bridge_quote="She is a famous Pakistani star.")
    relay = _FakeRelay(
        {
            Q_BRIDGE: [
                MISS,
                bad_bridge,
                {
                    "tool": {
                        "name": "read_segments",
                        "args": {"file": "stats.txt", "query": "under-five mortality 2022"},
                    }
                },
                TWO_FILE_ANSWER,
            ]
        }
    )
    ask_fn = _make_ask(
        corpus_dir, db_path, multifile=False, doc_loop=True, doc_bridge=True, relay=relay
    )
    res = _run_row(ask_fn, Q_BRIDGE)
    assert len(relay.payloads) == 4  # step 0 + call A + the loop's two calls
    assert res["status"] == "accepted"
    tr = res["loop"]
    assert tr["loop_entered"] is True
    assert tr["stop_reason"] == "verified"
    assert tr["bridge_entered"] is True
    assert tr["bridge_verified"] is False
    assert tr["bridge_stop_reason"] == "bridge_quote_unverified"
    assert tr["bridge_calls"] == 1
    assert tr["calls"] == 4  # step 0 (1) + bridge (1) + loop (2)


# --- 5. integration: run_questions_stage with the flag map ------------------------
def _write_questions(path: Path) -> None:
    rows = [
        {
            "id": "br-1",
            "tier": "core",
            "stratum": "multi_hop",
            "question": Q_BRIDGE,
            "gold_answer": "64 per 1000",
            "accepted": [],
            "files": [{"path": "actress.txt"}, {"path": "stats.txt"}],
            "unanswerable": False,
            "needs_369": False,
            "needs_359c": False,
            "scoring": {"type": "list"},
        }
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _bridge_stage_replies() -> dict[str, list[dict[str, Any]]]:
    """Step 0 misses, call A extracts the (verified) bridge, call B answers."""
    return {Q_BRIDGE: [MISS, BRIDGE_REPLY, TWO_FILE_ANSWER]}


def test_run_questions_stage_doc_bridge_end_to_end(tmp_path: Path, corpus_and_db) -> None:
    """The DEFAULT ask_fn with --flags DOC_LOOP=1,DOC_BRIDGE_HOP=1: the
    multi_hop miss enters the bridge (and wins), the stage records
    doc_bridge + the bridge summary + the per-stratum bridge_entered count."""
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    golden = tmp_path / "golden"
    golden.mkdir()
    _write_questions(golden / "questions.jsonl")
    out_dir = tmp_path / "out_bridge"

    stage = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_dir,
        answerer="qwen",
        tier="core",
        flags={"DOC_LOOP": "1", "DOC_BRIDGE_HOP": "1"},
        transport=_FakeRelay(_bridge_stage_replies()),
    )
    assert stage["doc_loop"] is True
    assert stage["doc_bridge"] is True
    assert stage["counts"]["active"] == 1
    row = stage["rows"][0]
    assert row["status"] == "accepted"
    assert row["verdict"] == "right", row
    tr = row["loop"]
    assert tr["bridge_entered"] is True
    assert tr["bridge_stop_reason"] == "verified"
    assert tr["loop_entered"] is False
    # the bridge summary: one row entered, one verified
    bs = stage["bridge_summary"]
    assert bs["rows"] == 1
    assert bs["entered"] == 1
    assert bs["entered_ids"] == ["br-1"]
    assert bs["verified"] == 1
    assert bs["stop_reasons"] == {"verified": 1}
    assert bs["extra_p50_s"] is not None
    # the per-stratum count
    assert stage["per_stratum"]["multi_hop"]["bridge_entered"] == 1
    assert stage["per_stratum"]["multi_hop"]["loop_entered"] == 0


def test_run_questions_stage_bridge_flag_alone_changes_nothing(
    tmp_path: Path, corpus_and_db
) -> None:
    """DOC_BRIDGE_HOP without DOC_LOOP: the stage records doc_bridge=False and
    the rows are the pre-366 path (loop None, honest miss) - the flag alone
    changes nothing."""
    _vp_or_skip()
    corpus_dir, db_path = corpus_and_db
    golden = tmp_path / "golden"
    golden.mkdir()
    _write_questions(golden / "questions.jsonl")
    out_dir = tmp_path / "out_alone"

    stage = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_dir,
        answerer="qwen",
        tier="core",
        flags={"DOC_BRIDGE_HOP": "1"},
        transport=_FakeRelay({Q_BRIDGE: [MISS]}),
    )
    assert stage["doc_loop"] is False
    assert stage["doc_bridge"] is False
    row = stage["rows"][0]
    assert row["status"] == "none"  # the single-pass honest miss stands
    assert row["loop"] is None
    assert stage["bridge_summary"]["entered"] == 0
