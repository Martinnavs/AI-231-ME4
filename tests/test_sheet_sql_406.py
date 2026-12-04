"""Offline tests for ticket 406: DOC_SHEET_DATES (ISO date normalisation + card
range + report date) and DOC_AGG_ROUTE (pure-aggregate row-cap lift), both
default OFF with flag-off output byte-identical to pre-406."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag import sheet_sql

openpyxl = pytest.importorskip("openpyxl")


def test_parse_date_text_supported_formats() -> None:
    cases = {
        "2026-12-04": "2026-12-04",  # ISO already ok
        "12/4/2026": "2026-12-04",  # M/D/YYYY
        "12/4/26": "2026-12-04",  # M/D/YY, Excel pivot 00-29 -> 20xx
        "1/1/29": "2029-01-01",
        "1/1/30": "1930-01-01",  # Excel pivot 30-99 -> 19xx
        "12/31/99": "1999-12-31",
        "2026/12/4": "2026-12-04",  # YYYY/M/D
        "2026/1/5": "2026-01-05",
        "4-Dec-2026": "2026-12-04",  # D-Mon-YYYY
        "4 Dec 2026": "2026-12-04",  # DD Mon YYYY
        "05 DEC 2026": "2026-12-05",  # case-insensitive, zero-padded
        "31-January-2026": "2026-01-31",  # full month name
        "15 Sept 2026": "2026-09-15",  # "Sept" abbreviation
        "29-Feb-2024": "2024-02-29",  # leap day is real
    }
    for raw, want in cases.items():
        assert sheet_sql.parse_date_text(raw) == want, raw


def test_parse_date_text_unparseable_keeps_raw() -> None:
    for bad in (
        "",
        "   ",
        "not a date",
        "13/45/2026",  # impossible month/day
        "2026-13-45",  # impossible ISO
        "2026/2/31",  # Feb 31
        "45/2/2026",
        "29-Feb-2026",  # not a leap year
        "32-Jan-2026",  # day out of range
        "4-Foo-2026",  # unknown month
        "4 Feb 2026x",  # trailing junk
        "2-2-2026-2026",  # four parts
        "2026-1-1",  # non-zero-padded is not the ISO form we accept
        "0/0/0",
    ):
        assert sheet_sql.parse_date_text(bad) is None, bad


def test_serial_to_iso_date() -> None:
    assert sheet_sql.serial_to_iso_date(1) == "1900-01-01"
    assert sheet_sql.serial_to_iso_date(45) == "1900-02-14"
    assert sheet_sql.serial_to_iso_date(59) == "1900-02-28"
    assert sheet_sql.serial_to_iso_date(60) == "1900-02-28"  # legacy Lotus bug date
    assert sheet_sql.serial_to_iso_date(61) == "1900-03-01"
    assert sheet_sql.serial_to_iso_date(46341) == "2026-11-15"
    assert sheet_sql.serial_to_iso_date(46352) == "2026-11-26"
    assert sheet_sql.serial_to_iso_date(46352.75) == "2026-11-26"  # fractional -> date part
    for bad in (0, -1, 2_958_466, True, False, float("inf"), float("nan")):
        assert sheet_sql.serial_to_iso_date(bad) is None, bad


def _build_dates_xlsx(path: Path, *, serial_due: bool = False) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Inventory"
    # a "Report Date" label in the first rows (2 of 5 columns filled, so the
    # header detector skips this row)
    ws.append(["Report Date", "2026-12-04", None, None, None])
    if serial_due:
        ws.append(["SKU", "Product", "Due Date", "Qty", "Price"])
        for i in range(5):
            ws.append([f"SKU-{i + 1}", f"Widget {i + 1}", 46341 + i, 10 + i, 5.5])
    else:
        ws.append(["SKU", "Product", "Expiry Date", "Note", "Price"])
        rows: list[list[Any]] = [
            ["SKU-1", "Widget A", "12/08/2026", "m/d/yyyy", 10.0],
            ["SKU-2", "Widget B", "2026-12-04", "ISO", 20.0],
            ["SKU-3", "Widget C", "8 Dec 2026", "dd mon yyyy", 30.0],
            ["SKU-4", "Widget D", "2026/12/02", "yyyy/m/d", 40.0],
            ["SKU-5", "Widget E", "12/15/26", "m/d/yy", 50.0],
        ]
        for r in rows:
            ws.append(r)
    wb.save(path)
    return path


def test_dates_flag_on_normalises_mixed_formats_and_card_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(sheet_sql.SHEET_DATES_ENV, "1")
    xlsx = _build_dates_xlsx(tmp_path / "mixed.xlsx")
    sdb = tmp_path / "corpus.db.sheets.db"
    tables = sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "mixed.xlsx")
    assert len(tables) == 1
    tname = tables[0].table_name
    assert tables[0].report_date == "2026-12-04"

    cards = sheet_sql.load_sheet_cards(sdb)
    by_col = {c["column"]: c for c in cards[0]["columns"]}
    assert by_col["expiry_date"]["sqltype"] == "DATE"
    # every value normalised to ISO (row order, de-duplicated)
    assert by_col["expiry_date"]["sample_values"] == [
        "2026-12-08",
        "2026-12-04",
        "2026-12-02",
        "2026-12-15",
    ]
    assert by_col["expiry_date"]["date_min"] == "2026-12-02"
    assert by_col["expiry_date"]["date_max"] == "2026-12-15"
    # report date rides in the card payload + loaded card
    assert cards[0]["report_date"] == "2026-12-04"
    card_text = cards[0]["card_text"]
    assert "min=2026-12-02, max=2026-12-15; dates are ISO YYYY-MM-DD" in card_text

    # the date arithmetic that failed before: ISO compares lexically
    res = sheet_sql.run_readonly_sql(
        sdb,
        f"SELECT COUNT(*) FROM {tname} "
        "WHERE expiry_date >= '2026-12-04' AND expiry_date <= '2026-12-11'",
    )
    assert res.rows == [(3,)]
    # a lexical compare against a NON-ISO raw value would have missed these:
    raw = sheet_sql.run_readonly_sql(sdb, f"SELECT expiry_date FROM {tname} ORDER BY sku")
    assert [r[0] for r in raw.rows] == [
        "2026-12-08",
        "2026-12-04",
        "2026-12-08",
        "2026-12-02",
        "2026-12-15",
    ]


def test_dates_flag_on_converts_date_headed_serial_column(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(sheet_sql.SHEET_DATES_ENV, "1")
    xlsx = _build_dates_xlsx(tmp_path / "serial.xlsx", serial_due=True)
    sdb = tmp_path / "corpus.db.sheets.db"
    tables = sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "serial.xlsx")
    assert len(tables) == 1
    tname = tables[0].table_name
    cards = sheet_sql.load_sheet_cards(sdb)
    by_col = {c["column"]: c for c in cards[0]["columns"]}
    assert by_col["due_date"]["sqltype"] == "DATE"
    assert by_col["due_date"]["date_min"] == "2026-11-15"
    assert by_col["due_date"]["date_max"] == "2026-11-19"
    # a plain number column without a date header is untouched
    assert by_col["qty"]["sqltype"] == "INTEGER"
    assert "date_min" not in by_col["qty"]
    res = sheet_sql.run_readonly_sql(
        sdb, f"SELECT COUNT(*) FROM {tname} WHERE due_date >= '2026-11-17'"
    )
    assert res.rows == [(3,)]


def test_dates_flag_on_keeps_unparseable_values_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(sheet_sql.SHEET_DATES_ENV, "1")
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "S"
    ws.append(["SKU", "Product", "Expiry Date", "Note", "Price"])
    for i, raw in enumerate(["12/08/2026", "2026-12-04", "not a date", "2026/12/02", "8 Dec 2026"]):
        ws.append([f"SKU-{i + 1}", f"Widget {i + 1}", raw, "n", 1.0])
    wb.save(tmp_path / "raw.xlsx")
    sdb = tmp_path / "corpus.db.sheets.db"
    tables = sheet_sql.ingest_spreadsheet_file(sdb, tmp_path / "raw.xlsx", "raw.xlsx")
    assert len(tables) == 1
    tname = tables[0].table_name
    # mixed parseable/unparseable -> TEXT column, raw value kept (no guessing)
    cards = sheet_sql.load_sheet_cards(sdb)
    by_col = {c["column"]: c for c in cards[0]["columns"]}
    assert by_col["expiry_date"]["sqltype"] == "TEXT"
    assert "not a date" in by_col["expiry_date"]["sample_values"]
    conn = sheet_sql.open_readonly_connection(sdb)
    try:
        rows = conn.execute(f"SELECT expiry_date FROM {tname} ORDER BY sku").fetchall()
    finally:
        conn.close()
    assert [r[0] for r in rows] == [
        "2026-12-08",
        "2026-12-04",
        "not a date",
        "2026-12-02",
        "2026-12-08",
    ]


def test_is_pure_aggregate_sql_classification() -> None:
    yes = [
        "SELECT COUNT(*) FROM t",
        "SELECT COUNT(*) FROM t WHERE x = 1",
        "SELECT SUM(q) AS total FROM t",
        "SELECT AVG(a), MIN(b), MAX(c) FROM t",
        "SELECT COUNT(DISTINCT x) FROM t",
        "SELECT count (x) FROM t",  # spaced, case-insensitive
        "SELECT category, COUNT(*) FROM t GROUP BY category",
        "SELECT t.category, SUM(t.qty) FROM t GROUP BY t.category",
        "SELECT category, SUM(v) FROM t GROUP BY category ORDER BY 2",
        "WITH c AS (SELECT x FROM t) SELECT COUNT(*) FROM c",
    ]
    for s in yes:
        assert sheet_sql.is_pure_aggregate_sql(s) is True, s
    no = [
        "SELECT * FROM t",
        "SELECT x FROM t",
        "SELECT x FROM t GROUP BY x",  # row detail, no aggregate
        "SELECT x, COUNT(*) FROM t",  # x is not a group key
        "SELECT x, COUNT(*) FROM t GROUP BY 1",  # ordinal key: conservative
        "SELECT (SELECT COUNT(*) FROM t)",  # subquery projection
        "SELECT 1",
        "SELECT 'a' FROM t",
    ]
    for s in no:
        assert sheet_sql.is_pure_aggregate_sql(s) is False, s


def _build_many_xlsx(path: Path, n_rows: int, n_categories: int) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Inv"
    ws.append(["SKU", "Category", "Value"])
    for i in range(n_rows):
        ws.append([f"SKU-{i + 1}", f"Cat-{(i % n_categories) + 1:02d}", float(i + 1)])
    wb.save(path)
    return path


def test_agg_route_lifts_cap_for_pure_aggregate_selects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xlsx = _build_many_xlsx(tmp_path / "many.xlsx", n_rows=75, n_categories=60)
    sdb = tmp_path / "corpus.db.sheets.db"
    tables = sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "many.xlsx")
    assert len(tables) == 1
    tname = tables[0].table_name
    agg_sql = f"SELECT category, COUNT(*) AS n FROM {tname} GROUP BY category ORDER BY 2 DESC"

    monkeypatch.setenv(sheet_sql.AGG_ROUTE_ENV, "0")
    res_off = sheet_sql.run_readonly_sql(sdb, agg_sql)
    assert res_off.row_count == 60
    assert len(res_off.rows) == 50
    assert res_off.truncated is True
    assert "row_count: 60 (showing first 50)" in sheet_sql.format_sql_result(res_off)

    monkeypatch.setenv(sheet_sql.AGG_ROUTE_ENV, "1")
    res_on = sheet_sql.run_readonly_sql(sdb, agg_sql)
    assert res_on.row_count == 60
    assert len(res_on.rows) == 60
    assert res_on.truncated is False
    assert "row_count: 60" in sheet_sql.format_sql_result(res_on)

    # row-DETAIL reads stay capped even with the flag on
    detail_sql = f"SELECT sku, category, value FROM {tname} ORDER BY sku"
    res_detail = sheet_sql.run_readonly_sql(sdb, detail_sql)
    assert res_detail.row_count == 75
    assert len(res_detail.rows) == 50
    assert res_detail.truncated is True
