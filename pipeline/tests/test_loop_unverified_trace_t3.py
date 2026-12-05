"""Offline tests for ticket T3: an ``unverified_answer`` stop records the rejected
answer and which verification site fired in the loop trace; every other stop
and every accepted answer keeps the trace free of the new keys."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from test_doc_loop_zero_evidence_435 import (
    FILE_STOCK,
    QUESTION_STOCK,
    TABLE_STOCK,
    _answer,
    _build_db,
    _run,
    _ScriptedModel,
    _sql_reply,
)
from voice_pipeline import doc_loop as dl


@pytest.fixture(autouse=True)
def _no_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    class _NoNetSocket(socket.socket):
        def __init__(
            self,
            family: int = socket.AF_INET,
            type: int = socket.SOCK_STREAM,
            proto: int = 0,
            fileno: int | None = None,
        ) -> None:
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError("no network sockets in T3 offline tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DOC_HARD_RECAP",
        "DOC_ZERO_EVIDENCE",
        "CI_GATE_HARD_MODE",
        "DOC_EXPORT",
        "DOC_OUTBOX",
        "DOC_AGG_ROUTE",
        "DOC_SHEET_DATES",
        "DOC_LOOP_SQL_DEDUP",
        "DOC_QUOTE_NORM",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")
    monkeypatch.setenv("DOC_LOOP_TRACE_REJECTED", "1")


_EMPTY_SUM = (
    f"SELECT SUM(qty) AS total FROM {TABLE_STOCK} "
    "WHERE expiry BETWEEN '2027-01-04' AND '2027-01-18'"
)


def test_invented_number_records_zero_claim_number_absent(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    reply = "No stock expires in that window; 5 lots were checked."
    model = _ScriptedModel([_sql_reply(_EMPTY_SUM), _answer(reply), _answer(reply)])
    res, trace = _run(model, sdb, zero_evidence=True)
    assert res.status != "accepted"
    assert trace["stop_reason"] == "unverified_answer"
    assert trace["rejected_reason"] == "zero_claim_number_absent"
    assert trace["rejected_answer"] == reply


def test_rejected_answer_is_truncated_to_300_chars(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    reply = "No stock expires in that window; 5 lots were checked. " + "filler " * 80
    assert len(reply) > 300
    model = _ScriptedModel([_sql_reply(_EMPTY_SUM), _answer(reply), _answer(reply)])
    res, trace = _run(model, sdb, zero_evidence=True)
    assert trace["stop_reason"] == "unverified_answer"
    assert trace["rejected_reason"] == "zero_claim_number_absent"
    assert trace["rejected_answer"] == reply[:300]


def test_unverified_quote_records_quote_unverified(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    bad = {
        "status": "answer",
        "answer": "Widget stock is 5.",
        "quotes": [{"file": FILE_STOCK, "quote": "a sentence that is nowhere in the file"}],
        "calc": None,
    }
    model = _ScriptedModel([dict(bad), dict(bad)])
    res, trace = _run(model, sdb, question="How much Widget stock is there?")
    assert res.status != "accepted"
    assert trace["stop_reason"] == "unverified_answer"
    assert trace["rejected_reason"].startswith("quote_unverified")
    assert trace["rejected_answer"] == "Widget stock is 5."


def test_accepted_answer_has_no_rejection_keys(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    model = _ScriptedModel([_sql_reply(_EMPTY_SUM), _answer("No stock expires in that window.")])
    res, trace = _run(model, sdb, zero_evidence=True)
    assert res.status == "accepted", res.rejected
    assert trace["stop_reason"] == "verified"
    assert "rejected_answer" not in trace
    assert "rejected_reason" not in trace


def test_non_unverified_stop_has_no_rejection_keys(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    model = _ScriptedModel([_answer("none")])
    res, trace = _run(model, sdb, question=QUESTION_STOCK)
    assert trace["stop_reason"] != "unverified_answer"
    assert "rejected_answer" not in trace
    assert "rejected_reason" not in trace


def test_trace_rejected_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_LOOP_TRACE_REJECTED", raising=False)
    assert dl._trace_rejected_enabled() is False
    monkeypatch.setenv("DOC_LOOP_TRACE_REJECTED", "1")
    assert dl._trace_rejected_enabled() is True
