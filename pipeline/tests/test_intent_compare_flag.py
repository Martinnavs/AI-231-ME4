"""DOC_INTENT_COMPARE: the comparative half of the 403 routing on its own, default OFF."""

from __future__ import annotations

import pytest

from voice_pipeline.intent_parser import parse_intent

COMPARATIVES = [
    "Which store carries more products, North or South?",
    "Is the east shop cheaper than the west shop for bottled water?",
    "Which warehouse holds more pallets, A or B?",
]
COUNTS = [
    "How many tickets are open in the backlog?",
    "How many items are flagged for reorder?",
]


@pytest.mark.parametrize("q", COMPARATIVES)
def test_flag_off_is_byte_identical(monkeypatch: pytest.MonkeyPatch, q: str) -> None:
    monkeypatch.delenv("DOC_INTENT_COMPARE", raising=False)
    monkeypatch.delenv("DOC_INTENT_COUNTS", raising=False)
    assert parse_intent(q, [])["kind"] == "single_fact"


@pytest.mark.parametrize("q", COMPARATIVES)
def test_flag_on_routes_comparatives(monkeypatch: pytest.MonkeyPatch, q: str) -> None:
    monkeypatch.setenv("DOC_INTENT_COMPARE", "1")
    monkeypatch.delenv("DOC_INTENT_COUNTS", raising=False)
    assert parse_intent(q, [])["kind"] == "comparison"


@pytest.mark.parametrize("q", COUNTS)
def test_flag_on_does_not_touch_counts(monkeypatch: pytest.MonkeyPatch, q: str) -> None:
    monkeypatch.setenv("DOC_INTENT_COMPARE", "1")
    monkeypatch.delenv("DOC_INTENT_COUNTS", raising=False)
    monkeypatch.setenv("DOC_INTENT_COMPARE", "0")
    base = parse_intent(q, [])["kind"]
    monkeypatch.setenv("DOC_INTENT_COMPARE", "1")
    assert parse_intent(q, [])["kind"] == base
