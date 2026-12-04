"""The sql result wins: a numeric answer that the sql result states gets a verbatim quote."""

from __future__ import annotations

from voice_pipeline import doc_loop

FILE = "me4/Mighty_Mart_Inventory.xlsx"
RESULT = "sql: SELECT COUNT(*) AS cnt FROM t\ncnt\n281\nrow_count=1"
FILES = {FILE: "Item Status: Active\n\n" + RESULT}


def _reply(answer: str, quote: str) -> dict[str, object]:
    return {"status": "answer", "answer": answer, "quotes": [{"file": FILE, "quote": quote}]}


def test_unverifiable_card_quote_is_replaced_by_the_result_line() -> None:
    reply = _reply("281", "expiry_date ('Expiry Date', DATE): samples=['2028-01-08']")
    out = doc_loop._adopt_sql_result_quote(reply, RESULT, FILE, FILES)
    quote = out["quotes"][0]["quote"]  # type: ignore[index]
    assert quote == "281"
    assert quote in FILES[FILE]


def test_a_verifying_quote_is_left_alone() -> None:
    reply = _reply("281", "Item Status: Active")
    assert doc_loop._adopt_sql_result_quote(reply, RESULT, FILE, FILES) is reply


def test_a_number_the_result_does_not_contain_is_not_adopted() -> None:
    reply = _reply("300", "not in the text")
    assert doc_loop._adopt_sql_result_quote(reply, RESULT, FILE, FILES) is reply


def test_no_number_in_the_answer_is_not_adopted() -> None:
    reply = _reply("Centrum Syrup", "not in the text")
    assert doc_loop._adopt_sql_result_quote(reply, RESULT, FILE, FILES) is reply


def test_none_status_and_missing_result_are_untouched() -> None:
    none_reply = {"status": "none", "answer": "281", "quotes": []}
    assert doc_loop._adopt_sql_result_quote(none_reply, RESULT, FILE, FILES) is none_reply
    reply = _reply("281", "bogus")
    assert doc_loop._adopt_sql_result_quote(reply, "", FILE, FILES) is reply
    assert doc_loop._adopt_sql_result_quote(reply, RESULT, "", FILES) is reply


def test_thousands_separators_and_trailing_zeros_match() -> None:
    result = "sql: SELECT SUM(v) FROM t\nsum_v\n3681388.25\nrow_count=1"
    files = {FILE: result}
    reply = _reply("About 3,681,388.250 pesos", "made up")
    out = doc_loop._adopt_sql_result_quote(reply, result, FILE, files)
    assert out["quotes"][0]["quote"] == "3681388.25"  # type: ignore[index]


def test_dates_restated_from_the_question_or_query_do_not_block_adoption() -> None:
    reply = _reply(
        "There are 281 products expiring between December 4, 2026 and December 11, 2026.",
        "expiry_date ('Expiry Date', DATE): samples=['2028-01-08']",
    )
    context = (
        "How many products expire within the next week? "
        "WHERE d BETWEEN '2026-12-04' AND '2026-12-11'"
    )
    out = doc_loop._adopt_sql_result_quote(reply, RESULT, FILE, FILES, context)
    assert out["quotes"][0]["quote"] == "281"  # type: ignore[index]
    # the same restated dates WITHOUT the context make the answer carry numbers from nowhere
    assert doc_loop._adopt_sql_result_quote(reply, RESULT, FILE, FILES) is reply
