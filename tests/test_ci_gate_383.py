"""Ticket 383: the gate's right-file match credits format twins (same stem, other extension)
and keeps the strict path match beside it (``file_matches_gold_exact``)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
_SPEC = importlib.util.spec_from_file_location("ci_gate_383", REPO / "scripts" / "ci_gate.py")
assert _SPEC and _SPEC.loader
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_383"] = cg
_SPEC.loader.exec_module(cg)


def _row(*paths: str) -> dict:
    return {"files": [{"path": p} for p in paths]}


def test_exact_path_still_matches() -> None:
    row = _row("data/worldbank/csv/under5_mortality.csv")
    res = {"file": "data/worldbank/csv/under5_mortality.csv"}
    assert cg._file_matches_gold(row, res) is True
    assert cg._file_matches_gold(row, res, twins=False) is True


def test_twin_is_credited_but_not_exact() -> None:
    row = _row("data/worldbank/csv/under5_mortality.csv")
    res = {"file": "data/worldbank/raw/under5_mortality.json"}
    assert cg._file_matches_gold(row, res) is True
    assert cg._file_matches_gold(row, res, twins=False) is False


def test_twin_across_dirs_and_case() -> None:
    row = _row("docs/Alexander_Wade_House.docx")
    assert cg._file_matches_gold(row, {"file": "wiki/A/alexander_wade_house.html"}) is True


def test_different_document_is_not_a_twin() -> None:
    row = _row("data/worldbank/csv/under5_mortality.csv")
    res = {"file": "data/worldbank/csv/population_total.csv"}
    assert cg._file_matches_gold(row, res) is False


def test_no_cited_file_is_still_a_miss() -> None:
    assert cg._file_matches_gold(_row("a/b.csv"), {}) is False


def test_summary_reports_both_rates() -> None:
    rows = [
        {
            "unanswerable": False,
            "verdict": "right",
            "file_matches_gold": True,
            "file_matches_gold_exact": False,
        },
        {
            "unanswerable": False,
            "verdict": "wrong",
            "file_matches_gold": False,
            "file_matches_gold_exact": False,
        },
    ]
    s = cg._summarize_rows(rows)
    assert s["right_file_rate"] == 0.5
    assert s["right_file_rate_exact"] == 0.0


def _free_row(gold: str, accepted: list[str]) -> dict:
    return {
        "id": "t",
        "question": "q",
        "gold_answer": gold,
        "accepted": accepted,
        "unanswerable": False,
        "scoring": {"type": "judge", "refusal_expected": False},
    }


def _score(row: dict, spoken: str) -> dict:
    return cg.score_question_row(row, {"spoken": spoken, "status": "accepted"}, judge_fn=None)


def test_free_form_numeric_equivalence_credits_full_digits() -> None:
    row = _free_row("About 1.70 trillion US dollars (1,695,627,535,475.8)", ["1.7 trillion"])
    out = _score(row, "Australia's GDP in 2022 was 1,695,627,535,475.80 US dollars.")
    assert out["verdict"] == "right"


def test_free_form_numeric_equivalence_rejects_a_different_number() -> None:
    row = _free_row("About 1.70 trillion US dollars", ["1.7 trillion"])
    out = _score(row, "Australia's GDP in 2022 was 1,234,567,890,123 US dollars.")
    assert out["verdict"] == "wrong"


def test_free_form_numeric_fallback_ignores_small_numbers_and_years() -> None:
    row = _free_row("It is 2 days after 2022", ["2 days after 2022"])
    assert _score(row, "It is 5 days, counted from 2021.")["verdict"] == "wrong"


def _entity_row(gold: str, accepted: list[str], stype: str = "entity_and_float") -> dict:
    row = _free_row(gold, accepted)
    row["scoring"] = {"type": stype, "refusal_expected": False}
    return row


def test_number_words_match_gold_words() -> None:
    row = _entity_row("Four", [])
    assert _score(row, "The plant has four turbines.")["verdict"] == "right"
    assert _score(row, "The plant has five turbines.")["verdict"] == "wrong"


def test_one_is_not_treated_as_a_number() -> None:
    row = _entity_row("1", [])
    assert _score(row, "It is one of the largest.")["verdict"] == "wrong"


def test_entity_match_token_subset_ignores_order_and_sentence_punctuation() -> None:
    row = _free_row("18 December to 4 January", ["Dec 18 through Jan 4"])
    row["scoring"] = {"type": "entity_match", "match": "18 Dec"}
    assert _score(row, "It closes from December 18 to January 4.")["verdict"] == "right"
    assert _score(row, "It closes from December 20 to January 4.")["verdict"] == "wrong"


def test_token_subset_skips_long_gold() -> None:
    long_gold = "alpha beta gamma delta epsilon zeta eta theta iota kappa"
    row = _free_row(long_gold, [])
    assert _score(row, "alpha beta gamma")["verdict"] == "wrong"


def test_openrouter_answerer_requires_a_cap() -> None:
    import pytest

    with pytest.raises(ValueError, match="--max-usd is required when --answerer openrouter"):
        cg.run_questions_stage(
            questions_path=Path("x"),
            db_path=None,
            corpus_dir=None,
            out_dir=Path("y"),
            answerer="openrouter",
        )


def test_openrouter_request_mirrors_the_bench_guard(monkeypatch) -> None:
    import asyncio

    seen: dict = {}

    async def fake_make(cap, ledger, model, effort):
        seen.update(cap=cap, model=model, effort=effort)
        inner = {"refused": False, "in": 0, "out": 0, "calls": 0}

        async def req(system, content, schema=None, **kw):
            inner["in"] += 120
            inner["out"] += 30
            inner["calls"] += 1
            return '{"status":"none"}'

        return inner, req

    class FakeBench:
        make_openrouter_doc_request = staticmethod(fake_make)

    monkeypatch.setattr(cg, "load_baselines_mod", lambda: FakeBench)
    monkeypatch.setenv("CI_GATE_OR_MODEL", "qwen/test-model")
    monkeypatch.delenv("CI_GATE_OR_EFFORT", raising=False)
    guard = {"refused": False, "in": 0, "out": 0, "calls": 0}
    req = cg._build_openrouter_request(max_usd=2.0, ledger=object(), guard=guard)
    out = asyncio.run(req("sys", "content"))
    assert out == '{"status":"none"}'
    assert (guard["in"], guard["out"], guard["calls"]) == (120, 30, 1)
    assert seen == {"cap": 2.0, "model": "qwen/test-model", "effort": "low"}


def test_ordinal_suffix_matches_bare_number_gold() -> None:
    row = _entity_row("Floor 4", [])
    assert _score(row, "Ines Karrow is on the 4th floor.")["verdict"] == "right"
    assert _score(row, "Ines Karrow is on the 5th floor.")["verdict"] == "wrong"
