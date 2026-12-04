"""Ticket 403: count/comparison intent routing and truncation guard tests (offline)."""

from __future__ import annotations

import json
import socket
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_loop
from voice_pipeline.doc_reader import (
    doc_trunc_guard_enabled,
    l1b_guard,
    read_documents,
)
from voice_pipeline.intent_parser import (
    doc_intent_counts_enabled,
    parse_intent,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
INVENTORY_FILE = "sheets/warehouse_stock.csv"
PARTIAL_DOC = (
    "[PARTIAL VIEW: first 420 of 50000 characters; counts or totals computed from "
    "this view are NOT reliable]\n"
    "SKU-01777,Hallmark Mug 1pc,Misc,12.50,8\n"
    "SKU-01778,Cedar Tray,Home,24.00,3\n"
    "Warehouse night dispatcher phone: 555-0148."
)

COUNT_AND_COMPARISON_CASES: list[tuple[str, str]] = [
    ("How many tickets are open in the backlog?", "aggregate"),
    ("How many items are flagged for reorder?", "aggregate"),
    ("How many parcels are in the northern zone?", "aggregate"),
    ("How many parts are completely out of stock?", "aggregate"),
    ("How many different products does Oakridge Market carry?", "aggregate"),
    ("How many employees work in the billing department?", "aggregate"),
    ("How many people attended the safety workshop?", "aggregate"),
    ("How much inventory is damaged in total?", "aggregate"),
    ("What is the number of active subscribers?", "aggregate"),
    ("What is the count of overdue invoices?", "aggregate"),
    ("What is the total number of pallets in the yard?", "aggregate"),
    ("How often does the backup generator run a self-test?", "aggregate"),
    ("Which warehouse holds more pallets, North or South?", "comparison"),
    ("Which store has more money tied up in stock?", "comparison"),
    ("Which supplier offers cheaper shipping, Acme or Zenith?", "comparison"),
    ("Is the North depot larger than the South depot?", "comparison"),
    ("Does Branch A have lower downtime than Branch B?", "comparison"),
    ("Which route has higher capacity, East or West?", "comparison"),
]

SINGLE_FACT_CASES: list[str] = [
    "Which floor is the library on?",
    "How many hours is the clinic open on Sunday?",
    "How many units does this item have?",
    "How many bedrooms does the cedar cabin have?",
    "How many pages does the safety manual have?",
    "How many calories does one serving of oatmeal contain?",
    "How many grams of sugar are in the granola bar?",
    "How many megawatts does turbine 4 produce?",
    "How many seats are in conference room B?",
    "Which dock does the morning courier use?",
    "What is the phone number of the night dispatcher?",
    "How many miles is the depot from the harbor?",
]


@pytest.fixture(autouse=True)
def _no_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect

    def _boom(self: Any, *_a: Any, **_k: Any) -> None:
        if getattr(self, "family", None) == socket.AF_UNIX:
            return real_connect(self, *_a, **_k)
        raise AssertionError("ticket 403 tests must run completely offline")

    monkeypatch.setattr(socket.socket, "connect", _boom)


class _SpyRequest:
    def __init__(self, reply: dict[str, Any]) -> None:
        self._raw = json.dumps(reply)

    async def __call__(
        self,
        system: str,
        content: str,
        schema: Any = None,
        **_kwargs: Any,
    ) -> str:
        return self._raw


def _truncated_context(
    text: str = PARTIAL_DOC,
    *,
    truncated_meta: bool = True,
) -> Any:
    async def context(_q: str) -> list[dict[str, Any]]:
        passage: dict[str, Any] = {
            "source": INVENTORY_FILE,
            "id": f"{INVENTORY_FILE}#window",
            "section": "",
            "page": None,
            "file_date": "",
            "text": text,
            "score": 0.0,
            "coverage": 0.0,
            "part": "window",
        }
        if truncated_meta:
            passage["truncated"] = True
        return [passage]

    return context


def test_intent_counts_flag_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_INTENT_COUNTS", raising=False)
    assert doc_intent_counts_enabled() is False
    for val in ("0", "off", "false", "no", "", "typo"):
        monkeypatch.setenv("DOC_INTENT_COUNTS", val)
        assert doc_intent_counts_enabled() is False
    for val in ("1", "true", "ON", "yes"):
        monkeypatch.setenv("DOC_INTENT_COUNTS", val)
        assert doc_intent_counts_enabled() is True


@pytest.mark.parametrize(("question", "expected_kind"), COUNT_AND_COMPARISON_CASES)
def test_count_and_comparison_questions_route_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
    expected_kind: str,
) -> None:
    monkeypatch.setenv("DOC_INTENT_COUNTS", "1")
    out = parse_intent(question)
    assert out["kind"] == expected_kind
    assert doc_loop.loop_eligible(question) is True


@pytest.mark.parametrize("question", SINGLE_FACT_CASES)
def test_single_row_questions_stay_single_fact_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
) -> None:
    monkeypatch.setenv("DOC_INTENT_COUNTS", "1")
    out = parse_intent(question)
    assert out["kind"] == "single_fact"
    assert doc_loop.loop_eligible(question) is False


def test_temporal_unit_single_row_question_not_aggregated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    question = "How many days does the supplier take to deliver?"
    monkeypatch.delenv("DOC_INTENT_COUNTS", raising=False)
    off = parse_intent(question)
    monkeypatch.setenv("DOC_INTENT_COUNTS", "1")
    on = parse_intent(question)
    assert on["kind"] != "aggregate"
    assert on == off


def test_flag_off_is_identical_to_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    all_questions = [q for q, _ in COUNT_AND_COMPARISON_CASES] + SINGLE_FACT_CASES
    monkeypatch.delenv("DOC_INTENT_COUNTS", raising=False)
    baseline = [parse_intent(q) for q in all_questions]
    monkeypatch.setenv("DOC_INTENT_COUNTS", "0")
    off = [parse_intent(q) for q in all_questions]
    assert off == baseline
    for q, _expected in COUNT_AND_COMPARISON_CASES:
        if "total" in q.lower():
            assert parse_intent(q)["kind"] == "computed"
        else:
            assert parse_intent(q)["kind"] == "single_fact"
            assert doc_loop.loop_eligible(q) is False


def test_trunc_guard_flag_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_TRUNC_GUARD", raising=False)
    assert doc_trunc_guard_enabled() is False
    monkeypatch.setenv("DOC_TRUNC_GUARD", "0")
    assert doc_trunc_guard_enabled() is False
    monkeypatch.setenv("DOC_TRUNC_GUARD", "1")
    assert doc_trunc_guard_enabled() is True


@pytest.mark.parametrize(
    "question",
    [
        "How many items are in Misc?",
        "What is the total quantity across all rows?",
        "What is the sum of prices in the sheet?",
        "What is the average price of the items?",
        "What is the count of items listed?",
        "What is the number of rows in the catalog?",
    ],
)
async def test_count_questions_on_truncated_view_return_none(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
) -> None:
    quote = "SKU-01777,Hallmark Mug 1pc,Misc,12.50,8"
    req = _SpyRequest(
        {
            "status": "answer",
            "answer": "2",
            "file": INVENTORY_FILE,
            "quote": quote,
            "pages": [],
        }
    )

    monkeypatch.setenv("DOC_TRUNC_GUARD", "0")
    res_off = await read_documents(
        question,
        context=_truncated_context(),
        request=req,
        file_names=[INVENTORY_FILE],
        now=NOW,
    )
    assert res_off.status == "accepted"

    monkeypatch.setenv("DOC_TRUNC_GUARD", "1")
    res_on = await read_documents(
        question,
        context=_truncated_context(),
        request=req,
        file_names=[INVENTORY_FILE],
        now=NOW,
    )
    assert res_on.status == "none"
    assert res_on.rejected == {"check": "truncated_partial_view"}


@pytest.mark.parametrize(
    ("question", "answer", "quote"),
    [
        (
            "What is the price of the Hallmark mug?",
            "12.50",
            "SKU-01777,Hallmark Mug 1pc,Misc,12.50,8",
        ),
        (
            "How many units does SKU-01777 have?",
            "8",
            "SKU-01777,Hallmark Mug 1pc,Misc,12.50,8",
        ),
        (
            "What is the phone number of the warehouse night dispatcher?",
            "555-0148",
            "Warehouse night dispatcher phone: 555-0148.",
        ),
    ],
)
async def test_lookup_questions_on_truncated_view_still_answer(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
    answer: str,
    quote: str,
) -> None:
    monkeypatch.setenv("DOC_TRUNC_GUARD", "1")
    req = _SpyRequest(
        {
            "status": "answer",
            "answer": answer,
            "file": INVENTORY_FILE,
            "quote": quote,
            "pages": [],
        }
    )
    res = await read_documents(
        question,
        context=_truncated_context(),
        request=req,
        file_names=[INVENTORY_FILE],
        now=NOW,
    )
    assert res.status == "accepted"
    assert res.answer == answer


def test_l1b_guard_direct_truncation_check(monkeypatch: pytest.MonkeyPatch) -> None:
    quote = "SKU-01777,Hallmark Mug 1pc,Misc,12.50,8"
    monkeypatch.setenv("DOC_TRUNC_GUARD", "1")
    veto, _ = l1b_guard(
        "How many items are in Misc?",
        "2",
        quote,
        None,
        PARTIAL_DOC,
        now=NOW,
    )
    assert veto == "truncated_partial_view"

    veto_lookup, _ = l1b_guard(
        "What is the price of the Hallmark mug?",
        "12.50",
        quote,
        None,
        PARTIAL_DOC,
        now=NOW,
    )
    assert veto_lookup is None
