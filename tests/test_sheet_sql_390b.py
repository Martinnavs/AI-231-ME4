"""Offline unit and integration tests for ticket 390b SQL-first spreadsheet lane."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag import ingest as ingest_mod
from voice_agent.rag import sheet_sql

openpyxl = pytest.importorskip("openpyxl")


def _build_inventory_xlsx(
    path: Path,
    *,
    rows: list[list[Any]],
    headers: list[Any] | None = None,
    sheet_name: str = "Inventory",
    extra_small_sheet: bool = False,
) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_name
    ws.append(
        headers
        or [
            "SKU",
            "Product Name",
            "Unit Cost",
            "Qty",
            "Reorder Level",
            "Stock Value (PHP)",
            "Item Status",
            "Days of Cover",
            "Updated",
        ]
    )
    for row in rows:
        ws.append(row)
    if extra_small_sheet:
        notes = wb.create_sheet("Notes")
        notes.append(["Note", "Detail"])
        notes.append(["1", "Only two rows"])
        notes.append(["2", "Not a table"])
    wb.save(path)
    return path


def test_column_sanitiser_and_catalog_preserve_original_headers(tmp_path: Path) -> None:
    cols = sheet_sql.sanitise_column_names(
        ["Stock Value (PHP)", "Price", "Price", "Price_2", None, "   ", "Order", "Select"]
    )
    assert cols == [
        "stock_value_php",
        "price",
        "price_2",
        "price_2_2",
        "col_5",
        "col_6",
        "order",
        "select",
    ]
    assert sheet_sql.quote_identifier("stock_value_php") == "stock_value_php"
    assert sheet_sql.quote_identifier("order") == '"order"'
    assert sheet_sql.quote_identifier("select") == '"select"'

    t1 = sheet_sql.make_table_name("dir_a/Sales-2026.xlsx", "Inventory")
    t2 = sheet_sql.make_table_name("dir_b/Sales-2026.xlsx", "Inventory", {t1})
    assert t1 == "t_sales_2026__inventory"
    assert t2 == "t_sales_2026__inventory_2"

    xlsx = _build_inventory_xlsx(
        tmp_path / "catalog.xlsx",
        headers=["Stock Value (PHP)", "Order", "Order", "", "Select"],
        rows=[
            [100.5, 1, "A", "x1", "OK"],
            [200.0, 2, "B", "x2", "OK"],
            [300.25, 3, "C", "x3", "Reorder"],
            [0.0, 4, "D", "x4", "Out of Stock"],
            [50.0, 5, "E", "x5", "OK"],
        ],
    )
    sdb = tmp_path / "corpus.db.sheets.db"
    tables = sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "catalog.xlsx")
    assert len(tables) == 1

    conn = sheet_sql.open_readonly_connection(sdb)
    try:
        cat_rows = conn.execute(
            'SELECT "column", original_header, sqltype, distinct_values '
            'FROM sheet_columns WHERE "table" = ? ORDER BY rowid',
            (tables[0].table_name,),
        ).fetchall()
    finally:
        conn.close()

    assert [(r[0], r[1], r[2]) for r in cat_rows] == [
        ("stock_value_php", "Stock Value (PHP)", "REAL"),
        ("order", "Order", "INTEGER"),
        ("order_2", "Order", "TEXT"),
        ("col_4", "", "TEXT"),
        ("select", "Select", "TEXT"),
    ]
    assert json.loads(cat_rows[4][3]) == ["OK", "Out of Stock", "Reorder"]

    res = sheet_sql.run_readonly_sql(
        sdb, f'SELECT "order", stock_value_php FROM {tables[0].table_name} WHERE "select" = \'OK\''
    )
    assert res.row_count == 3


def test_formula_overlay_type_inference_and_cross_table_join(tmp_path: Path) -> None:
    se_rows = [
        [
            "SE-1",
            "Widget A",
            10.0,
            5,
            2,
            "=C2*D2",
            '=IF(D2=0,"Out of Stock",IF(D2<=E2,"Reorder","OK"))',
            '=IF(D2=0,"N/A",D2/2)',
            dt.date(2026, 12, 1),
        ],
        [
            "SE-2",
            "Widget B",
            20.0,
            0,
            3,
            "=C3*D3",
            '=IF(D3=0,"Out of Stock",IF(D3<=E3,"Reorder","OK"))',
            '=IF(D3=0,"N/A",D3/2)',
            dt.date(2026, 12, 2),
        ],
        [
            "SE-3",
            "Widget C",
            15.5,
            2,
            2,
            "=C4*D4",
            '=IF(D4=0,"Out of Stock",IF(D4<=E4,"Reorder","OK"))',
            '=IF(D4=0,"N/A",D4/2)',
            dt.date(2026, 12, 3),
        ],
        [
            "SE-4",
            "Widget D",
            8.0,
            10,
            4,
            "=C5*D5",
            '=IF(D5=0,"Out of Stock",IF(D5<=E5,"Reorder","OK"))',
            '=IF(D5=0,"N/A",D5/2)',
            dt.date(2026, 12, 4),
        ],
        [
            "SE-5",
            "Widget E",
            12.0,
            6,
            2,
            "=C6*D6",
            '=IF(D6=0,"Out of Stock",IF(D6<=E6,"Reorder","OK"))',
            '=IF(D6=0,"N/A",D6/2)',
            dt.date(2026, 12, 4),
        ],
    ]
    mm_rows = [
        ["MM-1", "Widget A", 9.0, 4, 2, 36.0, "OK", 2.0, "2026-12-01"],
        ["MM-2", "Widget B", 22.0, 3, 2, 66.0, "OK", 1.5, "2026-12-02"],
        ["MM-3", "Widget C", 14.0, 5, 2, 70.0, "OK", 2.5, "2026-12-03"],
        ["MM-4", "Widget D", 8.5, 8, 2, 68.0, "OK", 4.0, "2026-12-04"],
        ["MM-5", "Widget F", 10.0, 7, 2, 70.0, "OK", 3.5, "2026-12-04"],
    ]
    se_path = _build_inventory_xlsx(tmp_path / "7e.xlsx", rows=se_rows, extra_small_sheet=True)
    mm_path = _build_inventory_xlsx(tmp_path / "mm.xlsx", rows=mm_rows)

    sdb = tmp_path / "corpus.db.sheets.db"
    se_tables = sheet_sql.ingest_spreadsheet_file(sdb, se_path, "7e.xlsx")
    mm_tables = sheet_sql.ingest_spreadsheet_file(sdb, mm_path, "mm.xlsx")
    assert len(se_tables) == 1  # Notes sheet (< 5 rows) skipped
    assert len(mm_tables) == 1

    cards = {c["table_name"]: c for c in sheet_sql.load_sheet_cards(sdb)}
    se_tbl = se_tables[0].table_name
    mm_tbl = mm_tables[0].table_name
    assert cards[se_tbl]["row_count"] == 5
    col_types = {c["column"]: c["sqltype"] for c in cards[se_tbl]["columns"]}
    assert col_types["qty"] == "INTEGER"
    # whole-valued numbers infer INTEGER (the sql tool prompt warns about integer division)
    assert col_types["stock_value_php"] == "INTEGER"
    assert col_types["days_of_cover"] == "REAL"  # "N/A" becomes NULL instead of forcing TEXT
    assert col_types["updated"] == "DATE"

    out_of_stock = sheet_sql.run_readonly_sql(
        sdb, f"SELECT COUNT(*) FROM {se_tbl} WHERE item_status = 'Out of Stock'"
    )
    assert out_of_stock.rows == [(1,)]

    total_val = sheet_sql.run_readonly_sql(
        sdb, f"SELECT ROUND(SUM(stock_value_php), 2) FROM {se_tbl}"
    )
    assert total_val.rows == [(233.0,)]

    cheaper = sheet_sql.run_readonly_sql(
        sdb,
        f"SELECT m.product_name FROM {mm_tbl} m "
        f"JOIN {se_tbl} s ON m.product_name = s.product_name "
        "WHERE m.unit_cost < s.unit_cost ORDER BY m.product_name",
    )
    assert cheaper.row_count == 2
    assert cheaper.matched_names == ["Widget A", "Widget C"]
    formatted = sheet_sql.format_sql_result(cheaper)
    assert "row_count: 2" in formatted
    assert "Widget A" in formatted and "Widget C" in formatted


@pytest.mark.parametrize(
    "bad_sql",
    [
        "",
        "   ",
        "SELECT 1; SELECT 2",
        "SELECT 1; DROP TABLE t_x",
        "SELECT 1;;",
        "PRAGMA table_info(sheet_cards)",
        "ATTACH DATABASE ':memory:' AS extra",
        "DETACH DATABASE main",
        "INSERT INTO sheet_cards VALUES ('a','b','c',1,'{}','x')",
        "UPDATE sheet_cards SET row_count = 0",
        "DELETE FROM sheet_cards",
        "DROP TABLE sheet_cards",
        "CREATE TABLE evil (x INT)",
        "ALTER TABLE sheet_cards ADD COLUMN y INT",
        "REPLACE INTO sheet_cards VALUES ('a','b','c',1,'{}','x')",
        "VACUUM",
        "SELECT 1; -- hidden\nDROP TABLE sheet_cards",
        "SELECT 1 /* ; */; DROP TABLE sheet_cards",
        "SELECT 1; /* comment */ SELECT 2",
        "/* leading comment */ DELETE FROM sheet_cards",
        "SELECT 1 -- comment\n; INSERT INTO sheet_cards VALUES ('a','b','c',1,'{}','x')",
        "WITH cte AS (DELETE FROM sheet_cards) SELECT * FROM cte",
        "SELECT 1 /* unclosed",
        "SELECT 'unclosed",
    ],
)
def test_validator_rejects_unsafe_and_multi_statement_sql(bad_sql: str) -> None:
    with pytest.raises(sheet_sql.SqlValidationError):
        sheet_sql.validate_readonly_sql(bad_sql)


def test_validator_accepts_complex_select_and_readonly_conn_blocks_writes(tmp_path: Path) -> None:
    xlsx = _build_inventory_xlsx(
        tmp_path / "items.xlsx",
        rows=[
            [f"S-{i}", f"Item {i}", float(i + 1), i + 1, 2, (i + 1) ** 2, "OK", 1.0, "2026-12-01"]
            for i in range(6)
        ],
    )
    sdb = tmp_path / "corpus.db.sheets.db"
    tables = sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "items.xlsx")
    tname = tables[0].table_name

    cte_sql = (
        f"WITH agg AS (SELECT item_status, SUM(qty) AS total_qty FROM {tname} "
        "GROUP BY item_status) "
        "SELECT a.item_status, a.total_qty FROM agg a "
        f"JOIN (SELECT DISTINCT item_status FROM {tname} WHERE product_name != 'Insert Coin') b "
        "ON a.item_status = b.item_status;"
    )
    cleaned = sheet_sql.validate_readonly_sql(cte_sql)
    assert not cleaned.endswith(";")
    res = sheet_sql.run_readonly_sql(sdb, cte_sql)
    assert res.rows == [("OK", 21)]

    conn = sheet_sql.open_readonly_connection(sdb)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE should_fail (x INT)")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM sheet_cards")
    finally:
        conn.close()


def test_row_cap_preserves_full_row_count_and_timeout_aborts(tmp_path: Path) -> None:
    rows = [
        [f"SKU-{i}", f"Product {i}", 10.0, i, 1, 10.0 * i, "OK", 5.0, "2026-12-04"]
        for i in range(1, 76)
    ]
    xlsx = _build_inventory_xlsx(tmp_path / "many.xlsx", rows=rows)
    sdb = tmp_path / "corpus.db.sheets.db"
    tables = sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "many.xlsx")
    tname = tables[0].table_name

    # Distinct values omitted when cardinality > 12 (product_name has 75 distinct values).
    cards = sheet_sql.load_sheet_cards(sdb)
    by_col = {c["column"]: c for c in cards[0]["columns"]}
    assert len(by_col["product_name"]["sample_values"]) == 5
    assert by_col["product_name"]["distinct_values"] is None
    assert by_col["item_status"]["distinct_values"] == ["OK"]

    res = sheet_sql.run_readonly_sql(sdb, f"SELECT sku, product_name FROM {tname}")
    assert res.row_count == 75
    assert len(res.rows) == 50
    assert res.truncated is True
    text = sheet_sql.format_sql_result(res)
    assert "row_count: 75 (showing first 50)" in text

    with pytest.raises(sqlite3.OperationalError):
        sheet_sql.run_readonly_sql(
            sdb,
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt) "
            "SELECT COUNT(*) FROM cnt",
            timeout_s=0.05,
        )


def test_ingest_hook_flag_and_main_corpus_db_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    _build_inventory_xlsx(
        src / "store.xlsx",
        rows=[
            [
                f"SKU-{i}",
                f"Item {i}",
                10.0,
                i,
                1,
                f"=C{i + 1}*D{i + 1}",
                "OK",
                2.0,
                "2026-12-04",
            ]
            for i in range(1, 7)
        ],
    )
    (src / "note.md").write_text("# Store Notes\n\nAll items active.\n", encoding="utf-8")

    out_off = tmp_path / "off.db"
    monkeypatch.setenv(sheet_sql.SHEET_SQL_ENV, "0")
    ingest_mod.ingest(src, out_off, workers=0, ocr_run=False)
    assert not sheet_sql.sheets_db_path(out_off).exists()

    out_on = tmp_path / "on.db"
    monkeypatch.setenv(sheet_sql.SHEET_SQL_ENV, "1")
    ingest_mod.ingest(src, out_on, workers=0, ocr_run=False)
    sdb = sheet_sql.sheets_db_path(out_on)
    assert sdb.is_file()

    # Main corpus DB tables remain identical between flag off and flag on.
    for tbl, order in (
        ("files", "rel_key"),
        ("chunk_data", "ord"),
        ("file_cards", "rel_key"),
    ):
        c_off = sqlite3.connect(str(out_off))
        c_on = sqlite3.connect(str(out_on))
        try:
            r_off = c_off.execute(f"SELECT * FROM {tbl} ORDER BY {order}").fetchall()
            r_on = c_on.execute(f"SELECT * FROM {tbl} ORDER BY {order}").fetchall()
        finally:
            c_off.close()
            c_on.close()
        assert r_on == r_off

    # Zip ingest also populates <out>.sheets.db before staged xlsx cleanup.
    zpath = tmp_path / "corpus.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.write(src / "store.xlsx", arcname="store.xlsx")
    zip_out = tmp_path / "zip.db"
    ingest_mod.ingest(zpath, zip_out, workers=0, ocr_run=False)
    zip_sdb = sheet_sql.sheets_db_path(zip_out)
    assert zip_sdb.is_file()
    res = sheet_sql.run_readonly_sql(zip_sdb, "SELECT SUM(stock_value_php) FROM t_store__inventory")
    assert res.rows == [(210.0,)]


def test_double_quoted_unknown_name_is_an_error_not_a_string_literal(tmp_path: Path) -> None:
    db = tmp_path / "x.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (total_qty INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(0,), (3,), (0,)])
    conn.commit()
    conn.close()
    ro = sheet_sql.open_readonly_connection(db)
    assert ro.execute("SELECT count(*) FROM t WHERE total_qty = 0").fetchall() == [(2,)]
    with pytest.raises(sqlite3.OperationalError):
        ro.execute('SELECT count(*) FROM t WHERE "Total Qty" = 0').fetchall()
