"""Offline tests for ticket sf0: DOC_TRUST_INSIGHTS and ci_gate DOC_* env propagation."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

_SPEC = importlib.util.spec_from_file_location("ci_gate_sf0", REPO / "scripts" / "ci_gate.py")
assert _SPEC is not None and _SPEC.loader is not None
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_sf0"] = cg
_SPEC.loader.exec_module(cg)

NOW = datetime(2026, 12, 5, 8, 30, tzinfo=UTC)

INSIGHTS_KEY = "insights/corpus-insights.md"
INSIGHTS_TEXT = (
    "Computed by the system from 7-11_Branch_Directory.docx, "
    "7-11_Store_Inventory_v2_no_circular_refs.xlsx as of 2026-12-04 "
    "(deterministic analysis, not written by a person).\n"
    "- Cross-file conflict on manager for San Juan Corner: "
    "7-11 Branch Directory says Glenn Borja, 7-11 Store says Maria Santos\n"
    "- 7-11 Store: Expiry Date as of 2026-12-04: 66 past due "
    "(2,981 units, PHP 106,617.58 at cost), 247 within 7 days"
)
USER_FILE = "me4/branch_notes.txt"
USER_TEXT = (
    "San Juan Corner branch operates 24 hours with 18 staff and 4 POS lanes. "
    "Calamba Park also has 4 POS lanes."
)

SH005_QUESTION = (
    "Where do the store files and the branch directory disagree or look suspicious, "
    "and which of those problems would hurt the business the most?"
)
SINGLE_QUESTION = "How many lines are past due at 7-Eleven?"

ELIDED_INSIGHTS_QUOTE = (
    "Cross-file conflict on manager for San Juan Corner ... "
    "Glenn Borja, 7-11 Store says Maria Santos ... "
    "66 past due (2,981 units, PHP 106,617.58 at cost), 247 within 7 days"
)
ELIDED_USER_QUOTE = "San Juan Corner branch operates 24 hours ... 4 POS lanes."


def _vp_or_skip() -> None:
    """Real voice_pipeline imports only in the pipeline venv (ticket 379)."""
    pytest.importorskip(
        "voice_pipeline.doc_reader",
        exc_type=ImportError,
        reason="real voice_pipeline only imports in the pipeline venv (ticket 379)",
    )


def _ctx_for(passages: list[dict[str, Any]]) -> Any:
    async def _context(_q: str) -> list[dict[str, Any]]:
        return list(passages)

    return _context


def _fake_request(payload: dict[str, Any]) -> Any:
    async def _request(*_args: Any, **_kwargs: Any) -> str:
        return json.dumps(payload)

    return _request


# --- 1. ci_gate flag -> os.environ propagation (AC 2) ----------------------------
def test_ci_gate_exported_doc_flags_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)
    monkeypatch.setenv("DOC_TRUST_INSIGHTS", "0")
    before = dict(os.environ)

    with cg._exported_doc_flags(None):
        assert dict(os.environ) == before
    with cg._exported_doc_flags({}):
        assert dict(os.environ) == before
    with cg._exported_doc_flags({"NON_DOC_FLAG": "1"}):
        assert "NON_DOC_FLAG" not in os.environ
        assert dict(os.environ) == before

    with cg._exported_doc_flags({"DOC_QUOTE_NORM": "1", "DOC_TRUST_INSIGHTS": "1"}):
        assert os.environ.get("DOC_QUOTE_NORM") == "1"
        assert os.environ.get("DOC_TRUST_INSIGHTS") == "1"

    assert "DOC_QUOTE_NORM" not in os.environ
    assert os.environ.get("DOC_TRUST_INSIGHTS") == "0"


def test_ci_gate_run_questions_stage_exports_doc_flags_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)
    monkeypatch.delenv("DOC_TRUST_INSIGHTS", raising=False)
    monkeypatch.delenv("DOC_CUSTOM_GATE_FLAG", raising=False)

    q_path = tmp_path / "questions.jsonl"
    q_path.write_text(
        json.dumps(
            {
                "id": "sf0-env-1",
                "tier": "core",
                "stratum": "single_fact",
                "question": "What is the answer?",
                "gold_answer": "ok",
                "accepted": [],
                "files": [],
                "unanswerable": False,
                "needs_369": False,
                "needs_359c": False,
                "scoring": {"type": "exact"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    seen_on: dict[str, str | None] = {}

    async def _observe_on(_row: Any) -> dict[str, Any]:
        seen_on["DOC_QUOTE_NORM"] = os.environ.get("DOC_QUOTE_NORM")
        seen_on["DOC_TRUST_INSIGHTS"] = os.environ.get("DOC_TRUST_INSIGHTS")
        seen_on["DOC_CUSTOM_GATE_FLAG"] = os.environ.get("DOC_CUSTOM_GATE_FLAG")
        return {"status": "accepted", "spoken": "ok", "file": None, "calls": 1, "seconds": 0.01}

    cg.run_questions_stage(
        questions_path=q_path,
        db_path=None,
        corpus_dir=None,
        out_dir=tmp_path / "out_on",
        flags={
            "DOC_QUOTE_NORM": "1",
            "DOC_TRUST_INSIGHTS": "1",
            "DOC_CUSTOM_GATE_FLAG": "yes",
        },
        ask_fn=_observe_on,
    )
    assert seen_on == {
        "DOC_QUOTE_NORM": "1",
        "DOC_TRUST_INSIGHTS": "1",
        "DOC_CUSTOM_GATE_FLAG": "yes",
    }
    assert "DOC_QUOTE_NORM" not in os.environ
    assert "DOC_TRUST_INSIGHTS" not in os.environ
    assert "DOC_CUSTOM_GATE_FLAG" not in os.environ

    seen_off: dict[str, str | None] = {}

    async def _observe_off(_row: Any) -> dict[str, Any]:
        seen_off["DOC_QUOTE_NORM"] = os.environ.get("DOC_QUOTE_NORM")
        seen_off["DOC_TRUST_INSIGHTS"] = os.environ.get("DOC_TRUST_INSIGHTS")
        return {"status": "accepted", "spoken": "ok", "file": None, "calls": 1, "seconds": 0.01}

    cg.run_questions_stage(
        questions_path=q_path,
        db_path=None,
        corpus_dir=None,
        out_dir=tmp_path / "out_off",
        flags={},
        ask_fn=_observe_off,
    )
    assert seen_off == {"DOC_QUOTE_NORM": None, "DOC_TRUST_INSIGHTS": None}


# --- 2. DOC_TRUST_INSIGHTS flag semantics and flag-off parity (AC 3, 4) ---------
def test_flag_off_semantics_and_byte_identical(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_reader as dr

    monkeypatch.delenv("DOC_TRUST_INSIGHTS", raising=False)
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)
    assert dr.doc_trust_insights_enabled() is False

    for off_val in ("0", "false", "off", "no", "", "2"):
        monkeypatch.setenv("DOC_TRUST_INSIGHTS", off_val)
        assert dr.doc_trust_insights_enabled() is False
    for on_val in ("1", "true", "TRUE", "on", "yes"):
        monkeypatch.setenv("DOC_TRUST_INSIGHTS", on_val)
        assert dr.doc_trust_insights_enabled() is True

    monkeypatch.delenv("DOC_TRUST_INSIGHTS", raising=False)
    veto_unset, ans_unset = dr.multifile_guard(
        SH005_QUESTION,
        "66 past due lines and Glenn Borja vs Maria Santos",
        [(INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE)],
        None,
        {INSIGHTS_KEY: INSIGHTS_TEXT},
        file_names=[USER_FILE],
    )
    monkeypatch.setenv("DOC_TRUST_INSIGHTS", "0")
    veto_zero, ans_zero = dr.multifile_guard(
        SH005_QUESTION,
        "66 past due lines and Glenn Borja vs Maria Santos",
        [(INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE)],
        None,
        {INSIGHTS_KEY: INSIGHTS_TEXT},
        file_names=[USER_FILE],
    )
    assert (veto_unset, ans_unset) == (veto_zero, ans_zero)
    assert veto_unset == "quote_file_unknown"

    # Even if insights/corpus-insights.md is in file_names, elided quote fails when flag is off.
    veto_named_off, _ = dr.multifile_guard(
        SH005_QUESTION,
        "66 past due lines",
        [(INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE)],
        None,
        {INSIGHTS_KEY: INSIGHTS_TEXT},
        file_names=[USER_FILE, INSIGHTS_KEY],
    )
    assert veto_named_off == "quote_not_verbatim"


# --- 3. Step-0 multifile & single-file accept elided insights quote (AC 3, 4) ---
def test_step0_multifile_accepts_elided_insights_quote_under_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_reader as dr

    passages = [
        {"source": INSIGHTS_KEY, "id": f"{INSIGHTS_KEY}#0", "text": INSIGHTS_TEXT},
        {"source": USER_FILE, "id": f"{USER_FILE}#0", "text": USER_TEXT},
    ]
    reply = {
        "status": "answer",
        "answer": (
            "San Juan Corner conflicts between Glenn Borja and Maria Santos; "
            "66 lines (2,981 units, PHP 106,617.58) are past due and 247 expire within 7 days."
        ),
        "quotes": [{"file": INSIGHTS_KEY, "quote": ELIDED_INSIGHTS_QUOTE}],
        "calc": None,
    }

    monkeypatch.delenv("DOC_TRUST_INSIGHTS", raising=False)
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)
    res_off = asyncio.run(
        dr.read_documents(
            SH005_QUESTION,
            context=_ctx_for(passages),
            request=_fake_request(reply),
            file_names=[USER_FILE],
            now=NOW,
            budget_s=15.0,
            multifile=True,
        )
    )
    assert res_off.status == "none"

    monkeypatch.setenv("DOC_TRUST_INSIGHTS", "1")
    res_on = asyncio.run(
        dr.read_documents(
            SH005_QUESTION,
            context=_ctx_for(passages),
            request=_fake_request(reply),
            file_names=[USER_FILE],
            now=NOW,
            budget_s=15.0,
            multifile=True,
        )
    )
    assert res_on.status == "accepted"
    assert res_on.file == INSIGHTS_KEY
    assert res_on.quote_found is True
    assert "66" in (res_on.spoken or "")


def test_step0_single_file_accepts_elided_insights_and_skips_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_loop as dl
    from voice_pipeline import doc_reader as dr

    passages = [{"source": INSIGHTS_KEY, "id": f"{INSIGHTS_KEY}#0", "text": INSIGHTS_TEXT}]
    reply = {
        "status": "answer",
        "answer": (
            "7-Eleven has 66 lines past due (2,981 units, PHP 106,617.58) "
            "and 247 within 7 days."
        ),
        "file": INSIGHTS_KEY,
        "pages": [],
        "quote": ELIDED_INSIGHTS_QUOTE,
        "calc": None,
        "web_question": None,
    }

    monkeypatch.delenv("DOC_TRUST_INSIGHTS", raising=False)
    res_off = asyncio.run(
        dr.read_documents(
            SINGLE_QUESTION,
            context=_ctx_for(passages),
            request=_fake_request(reply),
            file_names=[USER_FILE],
            now=NOW,
            budget_s=15.0,
            multifile=False,
        )
    )
    assert res_off.status == "none"

    monkeypatch.setenv("DOC_TRUST_INSIGHTS", "1")
    res_on = asyncio.run(
        dr.read_documents(
            SINGLE_QUESTION,
            context=_ctx_for(passages),
            request=_fake_request(reply),
            file_names=[USER_FILE],
            now=NOW,
            budget_s=15.0,
            multifile=False,
        )
    )
    assert res_on.status == "accepted"
    assert res_on.file == INSIGHTS_KEY
    assert res_on.quote_found is True

    async def _no_search(_q: str) -> list[str]:
        raise AssertionError("loop must not run when step-0 insights answer is accepted")

    async def _no_read(_f: str, _q: str) -> list[dict[str, Any]]:
        raise AssertionError("loop must not read when step-0 insights answer is accepted")

    cascaded, trace = asyncio.run(
        dl.cascade(
            SINGLE_QUESTION,
            res_on,
            context=_ctx_for(passages),
            request=_fake_request(reply),
            search_files=_no_search,
            read_segments=_no_read,
            file_names=[USER_FILE],
            now=NOW,
            budget_s=15.0,
            elapsed_s=0.1,
        )
    )
    assert cascaded.status == "accepted"
    assert trace["loop_entered"] is False
    assert trace["stop_reason"] is None


# --- 4. Number grounding still enforced on insights quotes (AC 3) ---------------
def test_insights_answer_numbers_required_in_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_reader as dr

    monkeypatch.setenv("DOC_TRUST_INSIGHTS", "1")
    files_text = {INSIGHTS_KEY: INSIGHTS_TEXT}

    # Normalized match: 2981 matches 2,981 and 106617.58 matches 106,617.58.
    veto_ok, _ = dr.multifile_guard(
        SH005_QUESTION,
        "66 lines (2981 units, PHP 106617.58) past due; 247 within 7 days.",
        [(INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE)],
        None,
        files_text,
        file_names=[USER_FILE],
    )
    assert veto_ok is None

    # Invented number not in the quote is rejected (including prefix digit "6" vs "66").
    for bad_num in ("67", "999", "6"):
        veto_bad, _ = dr.multifile_guard(
            SH005_QUESTION,
            f"There are {bad_num} past due lines.",
            [(INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE)],
            None,
            files_text,
            file_names=[USER_FILE],
        )
        assert veto_bad == "quote_number_absent"

    # Single-file l1b_guard also enforces answer numbers in the quote under trust_insights.
    veto_l1b_bad, _ = dr.l1b_guard(
        SINGLE_QUESTION,
        "There are 999 lines past due.",
        ELIDED_INSIGHTS_QUOTE,
        None,
        INSIGHTS_TEXT,
        trust_insights=True,
    )
    assert veto_l1b_bad == "quote_number_absent"

    # Hallucinated insights file when corpus-insights.md was not retrieved is rejected.
    veto_missing, _ = dr.multifile_guard(
        SH005_QUESTION,
        "66 lines past due.",
        [(INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE)],
        None,
        {USER_FILE: USER_TEXT},
        file_names=[USER_FILE],
    )
    assert veto_missing == "quote_file_unknown"


# --- 5. User uploaded files are unaffected (AC 3, 4) ----------------------------
def test_user_files_unaffected_under_trust_insights(monkeypatch: pytest.MonkeyPatch) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_reader as dr

    monkeypatch.setenv("DOC_TRUST_INSIGHTS", "1")
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)

    files_text = {INSIGHTS_KEY: INSIGHTS_TEXT, USER_FILE: USER_TEXT}
    file_names = [USER_FILE, "other/corpus-insights.md"]
    # The mixed-reply calls mirror the real corpus (the computed insights file is NOT
    # a registered file, so resolve_file_name returns None for it and the trusted
    # resolution runs). The decoy above is only for the lookalike check below.
    file_names_clean = [USER_FILE]

    # Elided quote from a user file is STILL rejected.
    veto_user, _ = dr.multifile_guard(
        "How many POS lanes does San Juan Corner have?",
        "4 POS lanes",
        [(USER_FILE, ELIDED_USER_QUOTE)],
        None,
        files_text,
        file_names=file_names,
    )
    assert veto_user == "quote_not_verbatim"

    # Mixed reply: trusted elided insights quote + non-verbatim user quote is STILL rejected.
    veto_mixed_bad, _ = dr.multifile_guard(
        SH005_QUESTION,
        "66 past due and 4 POS lanes",
        [(INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE), (USER_FILE, ELIDED_USER_QUOTE)],
        None,
        files_text,
        file_names=file_names_clean,
    )
    assert veto_mixed_bad == "quote_not_verbatim"

    # Mixed reply: trusted elided insights quote + verbatim user quote is accepted.
    veto_mixed_ok, _ = dr.multifile_guard(
        SH005_QUESTION,
        "66 past due and 4 POS lanes",
        [
            (INSIGHTS_KEY, ELIDED_INSIGHTS_QUOTE),
            (USER_FILE, "18 staff and 4 POS lanes."),
        ],
        None,
        files_text,
        file_names=file_names_clean,
    )
    assert veto_mixed_ok is None

    # A user-uploaded file sharing the basename corpus-insights.md is NOT trusted.
    veto_lookalike, _ = dr.multifile_guard(
        "What is in other/corpus-insights.md?",
        "66 past due",
        [("other/corpus-insights.md", ELIDED_INSIGHTS_QUOTE)],
        None,
        {**files_text, "other/corpus-insights.md": INSIGHTS_TEXT},
        file_names=file_names,
    )
    assert veto_lookalike == "quote_not_verbatim"


# --- 6. End-to-end ci_gate run_questions_stage with corpus.db (AC 2, 3, 4) ------
def test_ci_gate_end_to_end_trust_insights_and_quote_norm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _vp_or_skip()
    from voice_pipeline import doc_reader as dr

    from voice_agent.rag.docindex import Chunk
    from voice_agent.rag.fts5 import Fts5Retriever
    from voice_agent.rag.ingest import ingest

    monkeypatch.delenv("DOC_TRUST_INSIGHTS", raising=False)
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)

    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    (corpus_dir / "branch_notes.txt").write_text(USER_TEXT, encoding="utf-8")
    db_path = tmp_path / "corpus.db"
    ingest(corpus_dir, db_path, workers=0, ocr_run=False)

    # Mirror insights.apply_ingest_insights: chunk_data + file_cards + FTS only (not in files).
    chunk = Chunk(
        id=f"{INSIGHTS_KEY}#0",
        file_sha256="0" * 64,
        chunk_sha256="1" * 64,
        position=0,
        page=None,
        section="Corpus insight: Cross-file conflicts and expiry",
        file_date="2026-12-04",
        source=INSIGHTS_KEY,
        header=f"{INSIGHTS_KEY} > Corpus insight: Cross-file conflicts and expiry",
        text=INSIGHTS_TEXT,
        fmt="md",
        slide=None,
        sheet=None,
        canonical_sha256="",
        converter="insight",
        ocr_confidence=None,
    )
    conn = sqlite3.connect(str(db_path))
    try:
        max_ord = conn.execute("SELECT COALESCE(MAX(ord), -1) FROM chunk_data").fetchone()[0]
        conn.execute(
            "INSERT INTO chunk_data VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                chunk.id,
                INSIGHTS_KEY,
                int(max_ord) + 1,
                chunk.file_sha256,
                chunk.chunk_sha256,
                chunk.position,
                chunk.page,
                chunk.section,
                chunk.file_date,
                chunk.source,
                chunk.header,
                chunk.text,
                chunk.fmt,
                chunk.slide,
                chunk.sheet,
                chunk.canonical_sha256,
                chunk.converter,
                None,
            ),
        )
        conn.execute(
            "INSERT INTO file_cards VALUES (?, ?)",
            (INSIGHTS_KEY, json.dumps({"title": "Corpus insights (computed)", "kind": "md"})),
        )
        conn.commit()
    finally:
        conn.close()

    fts = Fts5Retriever(db_path=db_path.with_name(db_path.name + ".fts"), root=db_path.parent)
    try:
        fts.build_streaming(iter([chunk]), prune_missing=False)
    finally:
        fts.close()

    q_path = tmp_path / "questions.jsonl"
    q_path.write_text(
        json.dumps(
            {
                "id": "sf0-e2e-1",
                "tier": "core",
                "stratum": "multi_file_existing",
                "question": SH005_QUESTION,
                "gold_answer": "66",
                "accepted": [],
                "files": [{"path": "branch_notes.txt"}],
                "unanswerable": False,
                "needs_369": False,
                "needs_359c": False,
                "scoring": {"type": "int"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    observed_env: list[tuple[bool, bool]] = []

    class _InsightsRelay:
        def post(self, _payload: dict[str, Any]) -> dict[str, Any]:
            observed_env.append(
                (dr.doc_quote_norm_enabled(), dr.doc_trust_insights_enabled())
            )
            reply = {
                "status": "answer",
                "answer": "66 past due lines and Glenn Borja vs Maria Santos",
                "quotes": [{"file": INSIGHTS_KEY, "quote": ELIDED_INSIGHTS_QUOTE}],
                "calc": None,
            }
            return {
                "choices": [{"message": {"content": json.dumps(reply)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            }

    stage_on = cg.run_questions_stage(
        questions_path=q_path,
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=tmp_path / "out_on",
        answerer="qwen",
        tier="core",
        flags={
            "DOC_MULTIFILE": "1",
            "DOC_QUOTE_NORM": "1",
            "DOC_TRUST_INSIGHTS": "1",
        },
        transport=_InsightsRelay(),
    )
    assert observed_env == [(True, True)]
    assert stage_on["rows"][0]["status"] == "accepted"
    assert stage_on["rows"][0]["verdict"] == "right"
    assert stage_on["rows"][0]["file"] == INSIGHTS_KEY

    observed_env.clear()
    stage_off = cg.run_questions_stage(
        questions_path=q_path,
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=tmp_path / "out_off",
        answerer="qwen",
        tier="core",
        flags={"DOC_MULTIFILE": "1", "DOC_QUOTE_NORM": "1"},
        transport=_InsightsRelay(),
    )
    assert observed_env == [(True, False)]
    assert stage_off["rows"][0]["status"] == "none"
