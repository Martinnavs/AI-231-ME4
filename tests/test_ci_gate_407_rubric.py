"""Ticket 407a: offline unit tests for the deterministic rubric scorer in scripts/ci_gate.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

_SPEC = importlib.util.spec_from_file_location("ci_gate_407", REPO / "scripts" / "ci_gate.py")
assert _SPEC and _SPEC.loader
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_407"] = cg
_SPEC.loader.exec_module(cg)


def _rubric_row(
    must_do: Any, *, stype: str = "rubric", include_gold: bool = True
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": "r-test",
        "tier": "extended",
        "stratum": "analysis",
        "question": "Summarize the inventory findings.",
        "unanswerable": False,
        "scoring": {"type": stype, "must_do": must_do},
    }
    if include_gold:
        row["gold_answer"] = "Structured summary."
    return row


def _score(row: dict[str, Any], spoken: str, status: str = "accepted") -> dict[str, Any]:
    return cg.score_question_row(row, {"status": status, "spoken": spoken}, judge_fn=None)


def test_rubric_all_criteria_met_returns_right_and_full_score() -> None:
    row = _rubric_row(
        [
            "reports 28 items at reorder, 66 expired, and 247 expiring soon",
            "states total value PHP 106,618 and unit volume 2,981",
            "notes margin increase of 18.4%",
            "explains supply chain bottleneck and mitigation strategy",
        ]
    )
    spoken = (
        "As per warehouse_report.xlsx: There are 28 items at reorder, 66 expired, "
        "and 247 expiring soon. Total value is PHP106,618 across 2981 units, "
        "with a margin gain of 18.4 percent. The supply chain bottleneck requires "
        "a staggered replenishment mitigation strategy."
    )
    res = _score(row, spoken)
    assert set(res) == {
        "verdict",
        "score",
        "decoy_answered",
        "reason",
        "rubric_met",
        "rubric_total",
    }
    assert res["verdict"] == "right"
    assert res["score"] == 1.0
    assert res["decoy_answered"] is False
    assert res["rubric_met"] == 4
    assert res["rubric_total"] == 4
    assert res["reason"] == "rubric met 4/4"


@pytest.mark.parametrize(
    ("criterion", "spoken"),
    [
        ("total is PHP 106,618", "The total equals 106618."),
        ("total is 106618", "The total is PHP106,618."),
        ("total is PHP106,618", "From your documents: PHP 106,618!"),
        ("handles 2,981 entries.", "We found 2981 entries;"),
        ("tracks 54.20 average", "Average sits at 54.2."),
        ("shows stage one -> stage two", "Flow goes stage one → stage two."),
        ("PHP -> USD", "PHP → USD"),
        ("As per memo.txt: reports 19 alerts.", "There are 19 alerts."),
    ],
)
def test_rubric_normalization_variants(criterion: str, spoken: str) -> None:
    row = _rubric_row([criterion])
    res = _score(row, spoken)
    assert res["verdict"] == "right"
    assert res["score"] == 1.0


def test_rubric_missing_one_number_returns_wrong_and_partial_score() -> None:
    row = _rubric_row(
        [
            "identifies 28 low-stock items",
            "lists 66 expired items and 247 expiring items",
            "states clear restocking recommendation",
        ]
    )
    # 128 must not satisfy 28; criterion 0 fails, criteria 1 and 2 pass.
    spoken = (
        "There are 128 low-stock items, 66 expired items, and 247 expiring items. "
        "Clear restocking recommendation: prioritize cold storage."
    )
    res = _score(row, spoken)
    assert res["verdict"] == "wrong"
    assert res["score"] == 2 / 3
    assert res["decoy_answered"] is False
    assert res["rubric_met"] == 2
    assert res["rubric_total"] == 3
    assert res["reason"].startswith("rubric met 2/3")
    assert "28 low-stock" in res["reason"]


def test_rubric_reason_caps_and_truncates_unmet_criteria() -> None:
    long_crit = "verifies " + ("detailed_inventory_audit_checkpoint " * 5) + "with 999 items"
    row = _rubric_row(
        [
            long_crit,
            "missing count 111",
            "missing count 222",
            "missing count 333",
            "missing count 444",
        ]
    )
    res = _score(row, "General summary without those numbers.")
    assert res["verdict"] == "wrong"
    assert res["score"] == 0.0
    assert res["rubric_met"] == 0
    assert res["rubric_total"] == 5
    assert "rubric met 0/5" in res["reason"]
    assert "(+2 more)" in res["reason"]
    assert "444" not in res["reason"]
    assert "..." in res["reason"]


def test_rubric_text_only_criterion_word_overlap() -> None:
    row = _rubric_row(
        ["compares regional sales performance and highlights seasonal demand risks"]
    )
    # Significant words (>3 chars, non-stop):
    # compares, regional, sales, performance, highlights, seasonal, demand, risks (8 words; need 5)
    res_ok = _score(
        row,
        "Regional sales performance shows strong seasonal demand with minor upside.",
    )
    assert res_ok["verdict"] == "right"
    assert res_ok["score"] == 1.0

    # Only 3 of 8 significant words -> below 60%
    res_bad = _score(row, "Regional sales showed strong growth overall.")
    assert res_bad["verdict"] == "wrong"
    assert res_bad["score"] == 0.0


def test_rubric_malformed_rows_never_raise() -> None:
    # Missing must_do
    row_missing: dict[str, Any] = {
        "id": "r-m1",
        "unanswerable": False,
        "scoring": {"type": "rubric"},
    }
    res_missing = _score(row_missing, "Some spoken answer.")
    assert res_missing["verdict"] == "wrong"
    assert res_missing["score"] == 0.0
    assert res_missing["reason"]

    # Non-list must_do
    for bad_must_do in (None, "a single string", 42, {"k": "v"}):
        res_bad = _score(_rubric_row(bad_must_do, include_gold=False), "Some spoken answer.")
        assert res_bad["verdict"] == "wrong"
        assert res_bad["score"] == 0.0
        assert res_bad["reason"]

    # Empty or whitespace-only must_do
    for empty_must_do in ([], ["", "   "]):
        res_empty = _score(_rubric_row(empty_must_do), "Some spoken answer.")
        assert res_empty["verdict"] == "wrong"
        assert res_empty["score"] == 0.0
        assert res_empty["reason"]

    # Non-string items skipped and excluded from denominator
    row_mixed = _rubric_row(
        [123, None, {"nested": True}, "   ", "reports 42 units"], stype="RUBRIC"
    )
    res_mixed = _score(row_mixed, "There are 42 units available.")
    assert res_mixed["verdict"] == "right"
    assert res_mixed["score"] == 1.0
    assert res_mixed["rubric_met"] == 1
    assert res_mixed["rubric_total"] == 1


def test_rubric_respects_error_timeout_and_abstain() -> None:
    row = _rubric_row(["reports 42 units"])
    assert _score(row, "", status="error")["verdict"] == "error"
    assert _score(row, "", status="timeout")["verdict"] == "abstain"
    res_refusal = _score(row, "I cannot find that in the documents.", status="none")
    assert res_refusal["verdict"] == "abstain"


def test_non_rubric_rows_unchanged() -> None:
    int_row = {
        "id": "nr-1",
        "tier": "core",
        "stratum": "single_fact",
        "question": "How many?",
        "gold_answer": "42",
        "unanswerable": False,
        "scoring": {"type": "int", "rel_tol": 0.01, "abs_tol": 0.0},
    }
    assert _score(int_row, "42") == {
        "verdict": "right",
        "score": 1.0,
        "decoy_answered": False,
        "reason": "numeric/entity match",
    }

    exact_row = {
        "id": "nr-2",
        "tier": "core",
        "stratum": "single_fact",
        "question": "Time?",
        "gold_answer": "05:15",
        "unanswerable": False,
        "scoring": {"type": "exact"},
    }
    assert _score(exact_row, "05:15") == {
        "verdict": "right",
        "score": 1.0,
        "decoy_answered": False,
        "reason": "exact match",
    }

    refusal_row = {
        "id": "nr-3",
        "tier": "core",
        "stratum": "decoy",
        "question": "Secret?",
        "gold_answer": "not in the documents",
        "unanswerable": True,
        "scoring": {"type": "refusal", "refusal_expected": True},
    }
    assert _score(refusal_row, "Not in the documents.", status="none") == {
        "verdict": "right",
        "score": 1.0,
        "decoy_answered": False,
        "refusal_kind": "clean_refusal",
        "reason": "unanswerable refused cleanly",
    }

    unknown_row = {
        "id": "nr-4",
        "tier": "core",
        "stratum": "single_fact",
        "question": "Why?",
        "gold_answer": "Unknown reason alpha",
        "unanswerable": False,
        "scoring": {"type": "unknown_scorer"},
    }
    assert _score(unknown_row, "Completely unrelated response.") == {
        "verdict": "wrong",
        "score": 0.0,
        "decoy_answered": False,
        "reason": "no match for scoring.type='unknown_scorer'",
    }
