"""Offline tests for ticket 406: the deterministic spreadsheet aggregate router
(DOC_AGG_ROUTE, default OFF), the DOC_SHEET_DATES loop prompt line, and the
pure-aggregate row-cap lift. Flag-off behaviour is byte-identical to pre-406."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_loop as dl
from voice_pipeline import intent_parser
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE_INV = "store.xlsx"


def _build_sheets_db(sheets_db: Path) -> str:
    """A populated ``.sheets.db``: 16 rows, one Out of Stock (row 14)."""
    tname = "t_store__inventory"
    rows = [
        (f"SKU-{i:02d}", f"Product {i:02d}", "OK" if i != 14 else "Out of Stock", 100.0 + i, i)
        for i in range(1, 17)
    ]
    card_json = json.dumps(
        {
            "table_name": tname,
            "file": FILE_INV,
            "sheet": "Inventory",
            "row_count": len(rows),
            "columns": [
                {
                    "column": "sku",
                    "original_header": "SKU",
                    "sqltype": "TEXT",
                    "sample_values": [r[0] for r in rows[:5]],
                    "distinct_values": None,
                },
                {
                    "column": "item_status",
                    "original_header": "Item Status",
                    "sqltype": "TEXT",
                    "sample_values": ["OK", "Out of Stock"],
                    "distinct_values": ["OK", "Out of Stock"],
                },
            ],
        }
    )
    card_text = (
        f"Table: {tname} (file: {FILE_INV}, sheet: Inventory, rows: {len(rows)})\n"
        "Columns:\n"
        f"  - sku ('SKU', TEXT): samples={['SKU-01', 'SKU-02', 'SKU-03', 'SKU-04', 'SKU-05']}\n"
        "  - item_status ('Item Status', TEXT): distinct=['OK', 'Out of Stock']"
    )
    conn = sqlite3.connect(str(sheets_db))
    try:
        conn.execute(
            f"CREATE TABLE {tname} "
            "(sku TEXT, product_name TEXT, item_status TEXT, stock_value_php REAL, qty INTEGER)"
        )
        conn.executemany(f"INSERT INTO {tname} VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute(
            "CREATE TABLE sheet_cards ("
            "table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, sheet_name TEXT NOT NULL, "
            "row_count INTEGER NOT NULL, card_json TEXT NOT NULL, card_text TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
            (tname, FILE_INV, "Inventory", len(rows), card_json, card_text),
        )
        conn.commit()
    finally:
        conn.close()
    return tname


def _build_many_sheets_db(sheets_db: Path, n_rows: int = 75, n_categories: int = 60) -> str:
    """A ``.sheets.db`` table whose per-group aggregate has MORE than 50 rows."""
    tname = "t_many__inv"
    rows = [
        (f"SKU-{i:03d}", f"Cat-{(i % n_categories) + 1:02d}", float(i + 1))
        for i in range(1, n_rows + 1)
    ]
    conn = sqlite3.connect(str(sheets_db))
    try:
        conn.execute(f"CREATE TABLE {tname} (sku TEXT, category TEXT, value REAL)")
        conn.executemany(f"INSERT INTO {tname} VALUES (?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()
    return tname


def _build_scoped_count_db(
    sheets_db: Path, *, listed_only: bool = False, competing: bool = False
) -> str:
    """Small typed fixtures for labeled-cell and listed/observed count paths."""
    file_name = "me4/7-11_Store_Inventory_v2_no_circular_refs.xlsx"
    conn = sqlite3.connect(str(sheets_db))
    try:
        if listed_only:
            table = "t_store__daily_cycle_count"
            conn.execute(f'CREATE TABLE "{table}" (sku TEXT, counted INTEGER)')
            conn.executemany(
                f'INSERT INTO "{table}" VALUES (?, ?)', [(f"SKU-{i:02d}", None) for i in range(40)]
            )
            columns = [
                {
                    "column": "sku",
                    "original_header": "SKU",
                    "sqltype": "TEXT",
                    "sample_values": ["SKU-01"],
                },
                {
                    "column": "counted",
                    "original_header": "Counted",
                    "sqltype": "INTEGER",
                    "sample_values": [],
                },
            ]
            sheet = "Cycle Count"
            rows = 40
        else:
            table = "t_store__categories"
            conn.execute(
                f'CREATE TABLE "{table}" (category TEXT, sku_count INTEGER, total_units INTEGER)'
            )
            conn.execute(f'INSERT INTO "{table}" VALUES (?, ?, ?)', ("Beverages", 295, 1))
            columns = [
                {
                    "column": "category",
                    "original_header": "Category",
                    "sqltype": "TEXT",
                    "sample_values": ["Beverages"],
                },
                {
                    "column": "sku_count",
                    "original_header": "SKU Count",
                    "sqltype": "INTEGER",
                    "sample_values": [295],
                },
                {
                    "column": "total_units",
                    "original_header": "Total Units",
                    "sqltype": "INTEGER",
                    "sample_values": [1],
                },
            ]
            sheet = "Categories"
            rows = 1
        card_json = json.dumps(
            {
                "table_name": table,
                "file": file_name,
                "sheet": sheet,
                "row_count": rows,
                "columns": columns,
            }
        )
        conn.execute(
            "CREATE TABLE sheet_cards (table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, "
            "sheet_name TEXT NOT NULL, row_count INTEGER NOT NULL, "
            "card_json TEXT NOT NULL, card_text TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
            (table, file_name, sheet, rows, card_json, f"Table: {table}"),
        )
        if competing:
            other = "me4/Mighty_Mart_Inventory.xlsx"
            other_table = "t_mighty_mart__categories"
            conn.execute(f'CREATE TABLE "{other_table}" AS SELECT * FROM "{table}"')
            conn.execute(f'UPDATE "{other_table}" SET sku_count = 999')
            other_card = {**json.loads(card_json), "table_name": other_table, "file": other}
            conn.execute(
                "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
                (other_table, other, sheet, rows, json.dumps(other_card), f"Table: {other_table}"),
            )
        conn.commit()
    finally:
        conn.close()
    return table


class _ScriptedModel:
    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self._replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def __call__(
        self,
        system: str,
        content: str,
        schema: dict[str, Any] | None = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        self.calls.append({"system": system, "content": content, "schema": schema})
        return json.dumps(self._replies.pop(0))


def _dummy_tools() -> tuple[Any, Any, Any]:
    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [{"source": FILE_INV, "id": f"{FILE_INV}#0", "text": "Store inventory summary."}]

    async def _search(_q: str) -> list[str]:
        return [FILE_INV]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    return _ctx, _search, _read


COUNT_Q = "How many SKUs are out of stock?"


def _cascade(
    question: str,
    step0: DocResult,
    model: _ScriptedModel,
    sdb: Path,
    *,
    tname: str,
    file_names: Sequence[str] | None = None,
):
    sql_fn, cards = dl.make_sql_tool(sdb)
    ctx, search, read = _dummy_tools()
    return (
        asyncio.run(
            dl.cascade(
                question,
                step0,
                context=ctx,
                request=model,
                search_files=search,
                read_segments=read,
                file_names=list(file_names) if file_names is not None else [FILE_INV],
                now=NOW,
                budget_s=20.0,
                elapsed_s=0.0,
                sql=sql_fn,
                sheet_cards=cards,
            )
        ),
        model,
        tname,
    )


def test_sheet_aggregate_cue_unit() -> None:
    cue = intent_parser.sheet_aggregate_cue
    assert cue("How many products expire within a week?")
    assert cue("count of expired items")
    assert cue("what is the number of out-of-stock SKUs?")
    assert cue("what is the total stock value?")
    assert cue("what is the sum of unit costs?")
    assert cue("average price per category?")
    assert cue("top 10 best sellers?")
    assert cue("which product has the most stock?")
    assert not cue("What is the store manager's name?")
    assert not cue("When does the store close?")
    assert not cue("")
    # flag defaults to OFF
    assert intent_parser.doc_agg_route_enabled() is False


@pytest.mark.parametrize("derived_selection", [False, True])
def test_scoped_sheet_count_uses_labeled_cell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, derived_selection: bool
) -> None:
    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    table = _build_scoped_count_db(sdb, competing=True)
    source = "me4/7-11_Store_Inventory_v2_no_circular_refs.xlsx"
    other = "me4/Mighty_Mart_Inventory.xlsx"
    question = "How many SKUs does the 7-Eleven Categories sheet show for Beverages?"
    derived = "insights/corpus-insights.md"
    step0 = DocResult(
        "accepted",
        answer="1 SKU",
        file=derived if derived_selection else source,
        sources=[derived] if derived_selection else [source, other],
        calls=2,
        quote_found=True,
    )
    model = _ScriptedModel([])
    (result, trace), _, _ = _cascade(
        question, step0, model, sdb, tname=table, file_names=[source, other, derived]
    )
    assert result.answer == "Beverages: 295 SKUs."
    assert result.calls == 2
    assert result.sources == [source]
    assert result.quotes == ["| Beverages | 295 |"]
    assert trace["stop_reason"] == "verified"
    assert trace["sql_calls"] == 1 and "sku_count" in trace["sql_queries"][0]
    assert model.calls == []


def test_scoped_sheet_count_distinguishes_listed_and_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    table = _build_scoped_count_db(sdb, listed_only=True)
    source = "me4/7-11_Store_Inventory_v2_no_circular_refs.xlsx"
    question = (
        "How many items are on the 7-Eleven daily cycle count, and how many have been counted?"
    )
    step0 = DocResult("accepted", answer="40 items", sources=[source], calls=3, quote_found=True)
    model = _ScriptedModel([])
    (result, trace), _, _ = _cascade(question, step0, model, sdb, tname=table, file_names=[source])
    assert result.answer == "40 items are listed and 0 have been counted."
    assert result.calls == 3
    assert trace["sql_calls"] == 1 and trace["stop_reason"] == "verified"
    assert model.calls == []

    with sqlite3.connect(sdb) as conn:
        conn.executemany(
            f'UPDATE "{table}" SET counted = ? WHERE sku = ?',
            [(0, "SKU-01"), (" ", "SKU-02")],
        )
    (result, _), _, _ = _cascade(question, step0, model, sdb, tname=table, file_names=[source])
    assert result.answer == "40 items are listed and 1 have been counted."
    assert model.calls == []

    filtered_question = question.replace("cycle count,", "cycle count for last week,")
    (result, _), _, _ = _cascade(
        filtered_question, step0, _ScriptedModel([]), sdb, tname=table, file_names=[source]
    )
    assert result is step0

    with sqlite3.connect(sdb) as conn:
        conn.execute(f'UPDATE "{table}" SET counted = ? WHERE sku = ?', ("unknown", "SKU-02"))
    (result, _), _, _ = _cascade(
        question, step0, _ScriptedModel([]), sdb, tname=table, file_names=[source]
    )
    assert result is step0


@pytest.mark.parametrize(
    "edge",
    ["no_scope", "wrong_file", "filtered_count", "multiple_labels", "duplicate", "null", "timeout"],
)
def test_scoped_sheet_count_falls_back_on_ambiguous_or_invalid_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edge: str
) -> None:
    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    table = _build_scoped_count_db(sdb, competing=True)
    source = "me4/7-11_Store_Inventory_v2_no_circular_refs.xlsx"
    other = "me4/Mighty_Mart_Inventory.xlsx"
    step0 = DocResult("accepted", answer="answer", sources=[source], calls=1, quote_found=True)
    question = {
        "no_scope": "How many SKUs are there?",
        "wrong_file": "How many SKUs does the Mighty Mart Categories sheet show for Beverages?",
        "filtered_count": "How many SKUs are discontinued in the 7-Eleven Categories sheet?",
        "multiple_labels": (
            "How many SKUs does the 7-Eleven Categories sheet show for Beverages and Bakery?"
        ),
    }.get(edge, "How many SKUs does the 7-Eleven Categories sheet show for Beverages?")
    if edge in {"duplicate", "null"}:
        with sqlite3.connect(sdb) as conn:
            if edge == "duplicate":
                conn.execute(f'INSERT INTO "{table}" VALUES (?, ?, ?)', ("Beverages", 10, 1))
            else:
                conn.execute(f'UPDATE "{table}" SET sku_count = NULL')
    if edge == "timeout":
        module = dl._import_sheet_sql()
        assert module is not None

        def timed_out(*_args: Any, **_kwargs: Any) -> Any:
            raise TimeoutError

        monkeypatch.setattr(module, "run_readonly_sql", timed_out)
    model = _ScriptedModel([])
    (result, trace), _, _ = _cascade(
        question, step0, model, sdb, tname=table, file_names=[source, other]
    )
    assert result is step0
    assert trace["sql_calls"] == 0


def test_agg_route_flag_off_falls_back_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DOC_AGG_ROUTE", raising=False)
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    step0 = DocResult(
        "accepted",
        answer="1,395 products",
        quotes=["Report Date: 2026-12-04"],
        sources=[FILE_INV],
        calls=1,
        quote_found=True,
    )
    model = _ScriptedModel([])
    (res, trace), model, _ = _cascade(COUNT_Q, step0, model, sdb, tname="t_store__inventory")
    assert res is step0  # the step-0 answer stands; the loop never ran
    assert trace["loop_entered"] is False
    assert trace["stop_reason"] is None
    assert model.calls == []


def test_agg_router_fires_on_spreadsheet_count_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_sheets_db(sdb)
    # step 0 answered from the 60k-char text window (a partial view of the
    # table) - a believable count that is not the full-table count
    step0 = DocResult(
        "accepted",
        answer="3 products",
        quotes=["Store inventory summary."],
        sources=[FILE_INV],
        calls=1,
        quote_found=True,
    )
    model = _ScriptedModel(
        [
            {
                "tool": {
                    "name": "sql",
                    "args": {
                        "query": (
                            f"SELECT COUNT(*) AS n FROM {tname} WHERE item_status = 'Out of Stock'"
                        )
                    },
                }
            },
            {
                "status": "answer",
                "answer": "1 SKU is out of stock.",
                "quotes": [{"file": FILE_INV, "quote": "| 1 |"}],
                "calc": None,
            },
        ]
    )
    (res, trace), model, _ = _cascade(COUNT_Q, step0, model, sdb, tname=tname)
    assert res is not step0  # the text-window count was superseded
    assert res.status == "accepted", res.rejected
    assert "1 SKU is out of stock" in (res.spoken or "")
    assert trace["loop_entered"] is True
    assert trace["stop_reason"] == "verified"
    assert trace["sql_calls"] == 1
    first = model.calls[0]["content"]
    assert "You MUST call the sql tool for the number" in first
    assert "row_count: 1" in model.calls[1]["content"]


def test_agg_router_does_not_fire_on_lookup_or_prose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)

    # (a) no aggregate cue: a lookup question on the spreadsheet file
    step0 = DocResult(
        "accepted",
        answer="Maria Santos",
        quotes=["Store Manager: Maria Santos"],
        sources=[FILE_INV],
        calls=1,
        quote_found=True,
    )
    model = _ScriptedModel([])
    (res, trace), model, _ = _cascade(
        "What is the store manager's name?", step0, model, sdb, tname="t_store__inventory"
    )
    assert res is step0
    assert trace["loop_entered"] is False
    assert model.calls == []

    # (b) aggregate cue, but the selected file is NOT a spreadsheet with a
    # side table -> fall back to the existing behaviour exactly
    step0b = DocResult(
        "accepted",
        answer="12 rooms",
        quotes=["The hotel has 12 rooms."],
        sources=["policy.pdf"],
        calls=1,
        quote_found=True,
    )
    modelb = _ScriptedModel([])
    (resb, traceb), modelb, _ = _cascade(
        "How many rooms does the hotel have?",
        step0b,
        modelb,
        sdb,
        tname="t_store__inventory",
        file_names=["policy.pdf"],
    )
    assert resb is step0b
    assert traceb["loop_entered"] is False
    assert modelb.calls == []


def test_agg_router_requires_sql_before_final_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_sheets_db(sdb)
    step0 = DocResult(
        "accepted",
        answer="3 products",
        quotes=["Store inventory summary."],
        sources=[FILE_INV],
        calls=1,
        quote_found=True,
    )

    # (a) a text-based answer gets one nudge, then the sql result wins
    model = _ScriptedModel(
        [
            {
                "status": "answer",
                "answer": "3 products",
                "quotes": [{"file": FILE_INV, "quote": "Store inventory summary."}],
                "calc": None,
            },
            {
                "tool": {
                    "name": "sql",
                    "args": {
                        "query": (
                            f"SELECT COUNT(*) AS n FROM {tname} WHERE item_status = 'Out of Stock'"
                        )
                    },
                }
            },
            {
                "status": "answer",
                "answer": "1 SKU is out of stock.",
                "quotes": [{"file": FILE_INV, "quote": "| 1 |"}],
                "calc": None,
            },
        ]
    )
    (res, trace), model, _ = _cascade(COUNT_Q, step0, model, sdb, tname=tname)
    assert res.status == "accepted", res.rejected
    assert trace["stop_reason"] == "verified"
    assert trace["sql_calls"] == 1
    assert "must call the sql tool" in model.calls[1]["content"]

    # (b) the model never calls sql: the stop stands, step 0 result is kept
    stubborn = _ScriptedModel(
        [
            {
                "status": "answer",
                "answer": "3 products",
                "quotes": [{"file": FILE_INV, "quote": "Store inventory summary."}],
                "calc": None,
            },
            {
                "status": "answer",
                "answer": "3 products",
                "quotes": [{"file": FILE_INV, "quote": "Store inventory summary."}],
                "calc": None,
            },
        ]
    )
    (res2, trace2), stubborn, _ = _cascade(COUNT_Q, step0, stubborn, sdb, tname=tname)
    assert res2 is step0
    assert trace2["stop_reason"] == "unverified_answer"
    assert trace2["sql_calls"] == 0


def test_date_note_in_prompt_only_when_sheet_dates_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    sql_fn, cards = dl.make_sql_tool(sdb)
    # the workbook's report date rides on the card (as DOC_SHEET_DATES ingest adds it)
    cards[0]["report_date"] = "2026-12-04"
    ctx, search, read = _dummy_tools()

    monkeypatch.setenv("DOC_SHEET_DATES", "1")
    model = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])
    asyncio.run(
        dl.cascade(
            COUNT_Q,
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
        )
    )
    assert (
        "The report date is 2026-12-04. Date columns are ISO YYYY-MM-DD; "
        "compare them as ISO strings and use date() for arithmetic." in model.calls[0]["content"]
    )
    # flag off: byte-identical first message (no date line), no report date in
    # the cards (as flag-off ingest does not write one)
    monkeypatch.setenv("DOC_SHEET_DATES", "0")
    plain_cards = [c for c in cards]
    del plain_cards[0]["report_date"]
    model2 = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])
    asyncio.run(
        dl.cascade(
            COUNT_Q,
            step0,
            context=ctx,
            request=model2,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=plain_cards,
        )
    )
    # the system prompt is identical with the flag on and off (it carries the
    # sql tool line when the tool is wired - the date note goes in the message)
    assert model2.calls[0]["system"] == model.calls[0]["system"]
    assert "The report date is" not in model.calls[0]["system"]
    assert "The report date is" not in model2.calls[0]["content"]
    assert (
        "Spreadsheet schema cards (use the sql tool for aggregates, counts, "
        "filters, and joins; never guess a missing distinct value):\n" in model2.calls[0]["content"]
    )


def test_date_note_falls_back_to_today_without_report_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.setenv("DOC_SHEET_DATES", "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    sql_fn, cards = dl.make_sql_tool(sdb)  # no report_date key: flag-off ingest
    ctx, search, read = _dummy_tools()
    model = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])
    asyncio.run(
        dl.cascade(
            COUNT_Q,
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
        )
    )
    assert (
        f"The report date is {NOW.date().isoformat()}. Date columns are ISO YYYY-MM-DD"
        in model.calls[0]["content"]
    )


def test_pure_aggregate_not_capped_via_run_readonly_sql_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_many_sheets_db(sdb)
    agg_sql = f"SELECT category, COUNT(*) AS n FROM {tname} GROUP BY category ORDER BY 2 DESC"

    monkeypatch.setenv("DOC_AGG_ROUTE", "0")
    off = dl.run_readonly_sql_text(sdb, agg_sql)
    assert "row_count: 60 (showing first 50)" in off

    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    on = dl.run_readonly_sql_text(sdb, agg_sql)
    assert "row_count: 60" in on
    assert "(showing first 50)" not in on
    assert on.count("| Cat-") == 60

    # row-detail reads stay capped even with the flag on
    detail = dl.run_readonly_sql_text(sdb, f"SELECT sku, category, value FROM {tname} ORDER BY sku")
    assert "row_count: 75 (showing first 50)" in detail
