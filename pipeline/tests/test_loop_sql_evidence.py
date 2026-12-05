"""DOC_SQL_EVIDENCE: quotes of a sql-grounded two-value answer are rebuilt from the result rows."""

from __future__ import annotations

import pytest

from voice_pipeline import doc_loop as dl

RESULT = "\n".join(
    [
        "SQL: SELECT ...",
        "row_count: 2",
        "| Store | value |",
        "| --- | --- |",
        "| Alpha | 101345.0 |",
        "| Beta | 77609.0 |",
    ]
)
FILES = ["a.xlsx", "b.xlsx"]
TEXT = {"a.xlsx": RESULT, "b.xlsx": RESULT}


def _reply(**kw):
    base = {
        "status": "answer",
        "answer": "Alpha has more units (101,345) than Beta (77,609).",
        "quotes": [{"file": "a.xlsx", "quote": "Alpha Dashboard: Units ... value: 101345.0"}],
        "comparison": {
            "kind": "more",
            "inverted": False,
            "operands": [
                {"entity": "Alpha", "value": "101345", "file": "a.xlsx", "quote": "Units"},
                {"entity": "Beta", "value": "77609", "file": "b.xlsx", "quote": "Units"},
            ],
        },
    }
    base.update(kw)
    return base


def test_flag_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_SQL_EVIDENCE", raising=False)
    assert dl._sql_evidence_enabled() is False
    monkeypatch.setenv("DOC_SQL_EVIDENCE", "1")
    assert dl._sql_evidence_enabled() is True


def test_rows_become_operand_quotes() -> None:
    out = dl._adopt_sql_rows_as_evidence(_reply(), RESULT, "a.xlsx", TEXT, FILES)
    ops = out["comparison"]["operands"]
    assert ops[0]["quote"] == "| Alpha | 101345.0 |" and ops[0]["file"] == "a.xlsx"
    assert ops[1]["quote"] == "| Beta | 77609.0 |" and ops[1]["file"] == "b.xlsx"
    assert {q["quote"] for q in out["quotes"]} == {"| Alpha | 101345.0 |", "| Beta | 77609.0 |"}
    for q in out["quotes"]:
        assert q["quote"] in TEXT[q["file"]]


def test_number_absent_from_result_is_untouched() -> None:
    reply = _reply(answer="Alpha has more units (101,345) than Beta (99,999).")
    reply["comparison"]["operands"][1]["value"] = "99999"
    assert dl._adopt_sql_rows_as_evidence(reply, RESULT, "a.xlsx", TEXT, FILES) is reply


def test_reply_that_already_verifies_is_untouched() -> None:
    good = _reply(
        quotes=[
            {"file": "a.xlsx", "quote": "| Alpha | 101345.0 |"},
            {"file": "b.xlsx", "quote": "| Beta | 77609.0 |"},
        ]
    )
    good["comparison"]["operands"][0]["quote"] = "| Alpha | 101345.0 |"
    good["comparison"]["operands"][1]["quote"] = "| Beta | 77609.0 |"
    assert dl._adopt_sql_rows_as_evidence(good, RESULT, "a.xlsx", TEXT, FILES) is good


def test_calc_numbers_are_the_evidence_for_a_computed_answer() -> None:
    reply = {
        "status": "answer",
        "answer": "The gap is 23,736.",
        "quotes": [{"file": "a.xlsx", "quote": "nonsense"}],
        "calc": "101345 - 77609",
    }
    out = dl._adopt_sql_rows_as_evidence(reply, RESULT, "a.xlsx", TEXT, FILES)
    assert {q["quote"] for q in out["quotes"]} == {"| Alpha | 101345.0 |", "| Beta | 77609.0 |"}


def test_non_answer_status_is_untouched() -> None:
    reply = _reply(status="none")
    assert dl._adopt_sql_rows_as_evidence(reply, RESULT, "a.xlsx", TEXT, FILES) is reply


def test_operand_quotes_are_fixed_even_when_top_level_quotes_already_verify() -> None:
    # an earlier adoption step already replaced the quotes by one verbatim row; the comparison
    # operands still carry made-up quotes and must be rebuilt
    reply = _reply(quotes=[{"file": "a.xlsx", "quote": "| Alpha | 101345.0 |"}])
    out = dl._adopt_sql_rows_as_evidence(reply, RESULT, "a.xlsx", TEXT, FILES)
    assert out["comparison"]["operands"][1]["quote"] == "| Beta | 77609.0 |"
    assert out["comparison"]["operands"][0]["quote"] == "| Alpha | 101345.0 |"


GAP_RESULT = "\n".join(
    [
        "SQL: SELECT ...",
        "row_count: 2",
        "| Store | Gap |",
        "| --- | --- |",
        "| Alpha | 1833264.55 |",
        "| Beta | 1375253.14 |",
    ]
)


def test_sql_computed_values_use_the_answer_numbers_and_drop_expression_operands() -> None:
    reply = {
        "status": "answer",
        "answer": "Alpha has the bigger gap, 1,833,264.55 against 1,375,253.14.",
        "quotes": [{"file": "a.xlsx", "quote": "Total X; 3681388.25"}],
        "comparison": {
            "kind": "higher",
            "inverted": False,
            "operands": [
                {
                    "entity": "Alpha",
                    "value": "3681388.25 - 5514652.8",
                    "file": "a.xlsx",
                    "quote": "q",
                },
                {
                    "entity": "Beta",
                    "value": "4102995.37 - 2727742.23",
                    "file": "b.xlsx",
                    "quote": "q",
                },
            ],
        },
    }
    files = {"a.xlsx": GAP_RESULT, "b.xlsx": GAP_RESULT}
    out = dl._adopt_sql_rows_as_evidence(reply, GAP_RESULT, "a.xlsx", files, FILES)
    assert "comparison" not in out
    assert {q["quote"] for q in out["quotes"]} == {
        "| Alpha | 1833264.55 |",
        "| Beta | 1375253.14 |",
    }


NOISY = "\n".join(
    [
        "SQL: SELECT ...",
        "row_count: 2",
        "| store | v |",
        "| --- | --- |",
        "| Alpha | 4102995.3700000001 |",
        "| Beta | 5514652.7999999998 |",
    ]
)


def test_sql_float_noise_still_matches_the_value_as_written() -> None:
    reply = _reply(
        answer="Beta has the higher value, 5,514,652.80 against 4,102,995.37.",
        quotes=[{"file": "a.xlsx", "quote": "made up"}],
    )
    reply["comparison"]["operands"][0]["value"] = "4102995.37"
    reply["comparison"]["operands"][1]["value"] = "5514652.8"
    files = {"a.xlsx": NOISY, "b.xlsx": NOISY}
    out = dl._adopt_sql_rows_as_evidence(reply, NOISY, "a.xlsx", files, FILES)
    assert out["comparison"]["operands"][0]["quote"] == "| Alpha | 4102995.3700000001 |"
    assert out["comparison"]["operands"][1]["quote"] == "| Beta | 5514652.7999999998 |"


def test_sql_computed_answer_drops_an_unsafe_calc() -> None:
    reply = {
        "status": "answer",
        "answer": "Alpha has the bigger gap, 1,833,264.55 against 1,375,253.14.",
        "quotes": [{"file": "a.xlsx", "quote": "made up"}],
        "calc": "max('1 - 2', '3 - 4')",
    }
    files = {"a.xlsx": GAP_RESULT, "b.xlsx": GAP_RESULT}
    out = dl._adopt_sql_rows_as_evidence(reply, GAP_RESULT, "a.xlsx", files, FILES)
    assert "calc" not in out
    assert len(out["quotes"]) == 2
