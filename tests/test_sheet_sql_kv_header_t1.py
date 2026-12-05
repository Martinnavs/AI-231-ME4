"""Offline tests for ticket T1: a two-column key/value sheet whose first row is
data (a number under the candidate header) is ingested header-less, while a
real header (text, or a row of year numbers) is kept.

CSV fixtures keep the test independent of openpyxl (the same grid path)."""

from __future__ import annotations

from pathlib import Path

from voice_agent.rag import sheet_sql

KPI_CSV = (
    "Total SKUs,1555\n"
    "Active SKUs,1510\n"
    "Total Units on Hand,77609\n"
    "Low Stock Items,12\n"
    "Out of Stock Items,3\n"
    "Total Stock Value,1234.5\n"
)
PRODUCTS_CSV = (
    "SKU,Name,Price\n"
    "SKU-1,Product 1,10\n"
    "SKU-2,Product 2,20\n"
    "SKU-3,Product 3,30\n"
    "SKU-4,Product 4,40\n"
    "SKU-5,Product 5,50\n"
    "SKU-6,Product 6,60\n"
)
YEARS_CSV = (
    "Category,2024,2025\n"
    "Beverages,295,300\n"
    "Snacks,120,130\n"
    "Dairy,80,75\n"
    "Frozen,40,42\n"
    "Bakery,60,66\n"
)


def _ingest_all(tmp_path: Path) -> tuple[dict[str, sheet_sql.SheetTable], Path]:
    sdb = tmp_path / "corpus.db.sheets.db"
    tables: dict[str, sheet_sql.SheetTable] = {}
    for stem, text in (("kpi", KPI_CSV), ("products", PRODUCTS_CSV), ("years", YEARS_CSV)):
        path = tmp_path / f"{stem}.csv"
        path.write_text(text, encoding="utf-8")
        (tbl,) = sheet_sql.ingest_spreadsheet_file(sdb, path, f"{stem}.csv")
        tables[stem] = tbl
    return tables, sdb


def test_kpi_first_row_is_queryable_data_not_a_header(tmp_path: Path) -> None:
    tables, sdb = _ingest_all(tmp_path)
    kpi = tables["kpi"]
    assert [c.column for c in kpi.columns] == ["label", "value"]
    assert kpi.row_count == 6
    res = sheet_sql.run_readonly_sql(
        sdb, f"SELECT value FROM {kpi.table_name} WHERE label = 'Total SKUs'"
    )
    assert res.rows == [(1555,)]


def test_ordinary_text_header_is_unchanged(tmp_path: Path) -> None:
    tables, _ = _ingest_all(tmp_path)
    products = tables["products"]
    assert [c.column for c in products.columns] == ["sku", "name", "price"]
    assert [c.original_header for c in products.columns] == ["SKU", "Name", "Price"]
    assert products.row_count == 6


def test_year_header_row_stays_a_header(tmp_path: Path) -> None:
    tables, _ = _ingest_all(tmp_path)
    years = tables["years"]
    assert [c.original_header for c in years.columns] == ["Category", "2024", "2025"]
    assert years.row_count == 5


def test_sql_text_float_noise_is_shown_rounded() -> None:
    from voice_agent.rag.sheet_sql import _format_cell_text

    assert _format_cell_text("4102995.3700000001") == "4102995.37"
    assert _format_cell_text("5514652.7999999998") == "5514652.8"
    assert _format_cell_text("-0.1000000000000001") == "-0.1"
    assert _format_cell_text("12.5") == "12.5"  # ordinary decimals untouched
    assert _format_cell_text("3.14159265") == "3.14159265"  # 8 decimals: untouched
    assert _format_cell_text("SKU-0001") == "SKU-0001"
