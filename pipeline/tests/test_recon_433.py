"""Offline tests for ticket 433 ``voice_pipeline.recon`` - the code-built
preliminary view and the entity checks.

AC1 builds real workbooks with openpyxl (importorskip: openpyxl is not in the
pipeline venv); the role / probe / cap tests build the side DB directly so they
run without openpyxl.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from voice_pipeline import recon

REPO_ROOT = Path(__file__).resolve().parents[2]


def _sheet_sql() -> Any:
    src_dir = str(REPO_ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from voice_agent.rag import sheet_sql

    return sheet_sql


def _col(name: str, header: str, sqltype: str, distinct: list[str] | None = None) -> dict[str, Any]:
    return {
        "column": name,
        "original_header": header,
        "sqltype": sqltype,
        "sample_values": [],
        "distinct_values": distinct,
    }


def _make_sheets_db(path: Path, specs: list[dict[str, Any]]) -> Path:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE sheet_cards (table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, "
            "sheet_name TEXT NOT NULL, row_count INTEGER NOT NULL, card_json TEXT NOT NULL, "
            "card_text TEXT NOT NULL)"
        )
        conn.execute(
            'CREATE TABLE sheet_columns ("table" TEXT NOT NULL, "column" TEXT NOT NULL, '
            "original_header TEXT NOT NULL, sqltype TEXT NOT NULL, sample_values TEXT NOT NULL, "
            'distinct_values TEXT, PRIMARY KEY ("table", "column"))'
        )
        for spec in specs:
            cols = spec["columns"]
            coldefs = ", ".join(f'"{c["column"]}" {c["sqltype"]}' for c in cols)
            conn.execute(f'CREATE TABLE "{spec["table"]}" ({coldefs})')
            placeholders = ", ".join("?" for _ in cols)
            conn.executemany(f'INSERT INTO "{spec["table"]}" VALUES ({placeholders})', spec["rows"])
            card = {
                "table_name": spec["table"],
                "file": spec["file"],
                "sheet": spec["sheet"],
                "row_count": len(spec["rows"]),
                "columns": cols,
            }
            conn.execute(
                "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
                (
                    spec["table"],
                    spec["file"],
                    spec["sheet"],
                    len(spec["rows"]),
                    json.dumps(card),
                    "card",
                ),
            )
            for c in cols:
                conn.execute(
                    "INSERT INTO sheet_columns VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        spec["table"],
                        c["column"],
                        c["original_header"],
                        c["sqltype"],
                        json.dumps(c["sample_values"]),
                        json.dumps(c["distinct_values"])
                        if c["distinct_values"] is not None
                        else None,
                    ),
                )
        conn.commit()
    finally:
        conn.close()
    return path


def _two_file_db(tmp_path: Path) -> Path:
    a = {
        "table": "t_a",
        "file": "inventory_a.xlsx",
        "sheet": "Items",
        "columns": [
            _col("code", "Code", "TEXT"),
            _col("name", "Name", "TEXT"),
            _col("qty", "Qty", "INTEGER"),
        ],
        "rows": [
            ("SKU-01", "Virginia Can 150g", 5),
            ("SKU-02", "Tuna Can 100g", 3),
            ("SKU-03", "Widget", 7),
            ("SKU-04", "150g", 2),
            ("SKU-05", "Acme Corp", 1),
            ("SKU-06", "Acme-Corp", 1),
            ("SKU-07", "Blue Widget", 4),
        ],
    }
    b = {
        "table": "t_b",
        "file": "inventory_b.xlsx",
        "sheet": "Items",
        "columns": [
            _col("code", "Code", "TEXT"),
            _col("name", "Name", "TEXT"),
            _col("qty", "Qty", "INTEGER"),
        ],
        "rows": [
            ("B-01", "Virginia Can 150g", 9),
            ("B-02", "Gadget", 6),
            ("B-03", "250g", 2),
        ],
    }
    return _make_sheets_db(tmp_path / "corpus.db.sheets.db", [a, b])


def _probe(probes: list[recon.Probe], surface: str) -> recon.Probe | None:
    return next((p for p in probes if p.surface.casefold() == surface.casefold()), None)


# --- AC1: roles on three unrelated domains (real workbooks) ------------------------


def test_build_view_three_domains_roles(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    sheet_sql = _sheet_sql()
    sdb = tmp_path / "corpus.db.sheets.db"

    def write(path: Path, sheet: str, headers: list[str], rows: list[list[Any]]) -> Path:
        wb = openpyxl.Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = sheet
        ws.append(headers)
        for r in rows:
            ws.append(r)
        wb.save(path)
        return path

    store = write(
        tmp_path / "store.xlsx",
        "Inventory",
        ["SKU", "Product Name", "Qty", "Price (PHP)", "Item Status"],
        [
            ["SKU-01", "Virginia Can 150g", 5, 20.0, "OK"],
            ["SKU-02", "Tuna Can 100g", 3, 15.0, "Out of Stock"],
            ["SKU-03", "Sardine Can 155g", 8, 25.0, "OK"],
            ["SKU-04", "Corned Beef 210g", 4, 32.0, "OK"],
            ["SKU-05", "Milk Powder 300g", 6, 45.0, "Out of Stock"],
            ["SKU-06", "Coffee 100g", 9, 55.0, "OK"],
        ],
    )
    loans = write(
        tmp_path / "library_loans.xlsx",
        "Loans",
        ["Loan ID", "Book Title", "Member Name", "Loan Date", "Status"],
        [
            ["L-001", "Dune", "Ana Cruz", "2026-01-02", "Overdue"],
            ["L-002", "Neuromancer", "Ben Lim", "2026-01-05", "Returned"],
            ["L-003", "Dune Messiah", "Cai Reyes", "2026-01-08", "Overdue"],
            ["L-004", "Foundation", "Dee Santos", "2026-01-09", "Returned"],
            ["L-005", "Hyperion", "Eli Tan", "2026-01-10", "Overdue"],
        ],
    )
    leave = write(
        tmp_path / "hr_leave.xlsx",
        "Leave",
        ["Employee ID", "Employee Name", "Leave Type", "Start Date", "Status"],
        [
            ["E-01", "Cara Diaz", "Vacation", "2026-02-01", "Approved"],
            ["E-02", "Dan Reyes", "Sick", "2026-02-03", "Pending"],
            ["E-03", "Eli Tan", "Vacation", "2026-02-05", "Approved"],
            ["E-04", "Fay Uy", "Sick", "2026-02-06", "Rejected"],
            ["E-05", "Gio Lim", "Vacation", "2026-02-08", "Pending"],
        ],
    )
    for f in (store, loans, leave):
        sheet_sql.ingest_spreadsheet_file(sdb, f, f.name)

    view = recon.build_view(sdb, [f.name for f in (store, loans, leave)], {}, "")
    assert {f.name for f in view.files} == {"store.xlsx", "library_loans.xlsx", "hr_leave.xlsx"}
    by_file: dict[str, dict[str, str]] = {}
    for t in view.tables:
        by_file[t.file] = {c.column: c.role for c in t.columns}

    store_roles = set(by_file["store.xlsx"].values())
    assert {"id", "name", "quantity", "price", "status"} <= store_roles
    loans_roles = set(by_file["library_loans.xlsx"].values())
    assert {"id", "name", "date", "status"} <= loans_roles
    leave_roles = set(by_file["hr_leave.xlsx"].values())
    assert {"id", "name", "date", "status", "category"} <= leave_roles
    # the specific columns (role detection, not just the set)
    assert by_file["store.xlsx"]["product_name"] == "name"
    assert by_file["store.xlsx"]["qty"] == "quantity"
    assert by_file["library_loans.xlsx"]["book_title"] == "name"
    assert by_file["library_loans.xlsx"]["loan_date"] == "date"
    assert by_file["hr_leave.xlsx"]["employee_name"] == "name"
    assert by_file["hr_leave.xlsx"]["leave_type"] == "category"


def test_build_view_roles_direct_db(tmp_path: Path) -> None:
    spec = {
        "table": "t_x",
        "file": "x.xlsx",
        "sheet": "S",
        "columns": [
            _col("sku", "SKU", "TEXT"),
            _col("product_name", "Product Name", "TEXT"),
            _col("qty", "Qty", "INTEGER"),
            _col("price", "Price", "REAL"),
            _col("status", "Status", "TEXT"),
            _col("category", "Category", "TEXT"),
            _col("when", "Date", "DATE"),
        ],
        "rows": [("SKU-1", "Thing", 2, 9.0, "OK", "Food", "2026-01-01")],
    }
    sdb = _make_sheets_db(tmp_path / "c.db.sheets.db", [spec])
    view = recon.build_view(sdb, ["x.xlsx"], {}, "")
    roles = {c.column: c.role for c in view.tables[0].columns}
    assert roles == {
        "sku": "id",
        "product_name": "name",
        "qty": "quantity",
        "price": "price",
        "status": "status",
        "category": "category",
        "when": "date",
    }


def test_render_never_drops_file_or_table_and_stays_under_cap(tmp_path: Path) -> None:
    specs = []
    for fi in range(4):
        for si in range(10):
            specs.append(
                {
                    "table": f"t_{fi}_{si}",
                    "file": f"f{fi}.xlsx",
                    "sheet": f"S{fi}_{si}",
                    "columns": [_col("name", "Name", "TEXT"), _col("qty", "Qty", "INTEGER")],
                    "rows": [(f"row {si}", si)],
                }
            )
    sdb = _make_sheets_db(tmp_path / "c.db.sheets.db", specs)
    view = recon.build_view(sdb, [f"f{i}.xlsx" for i in range(4)], {}, "")
    text = view.render()
    assert len(text) <= recon.VIEW_RENDER_CAP
    for spec in specs:
        assert spec["sheet"] in text  # the table survives (never dropped)
    # even at a tiny cap no file or table is dropped
    tiny = view.render(max_chars=200)
    for spec in specs:
        assert spec["sheet"] in tiny
    for i in range(4):
        assert f"f{i}.xlsx" in tiny


def test_render_reports_report_date_and_facts(tmp_path: Path) -> None:
    profile = {
        "table": "t_profile",
        "file": "p.xlsx",
        "sheet": "Profile",
        "columns": [_col("field", "Field", "TEXT"), _col("value", "Value", "TEXT")],
        "rows": [("Store", "Main"), ("Region", "North")],
    }
    sdb = _make_sheets_db(tmp_path / "c.db.sheets.db", [profile])
    view = recon.build_view(sdb, ["p.xlsx"], {}, "")
    text = view.render()
    assert "Store: Main" in text
    assert "Region: North" in text


# --- AC2: the probe table ----------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "surface", "outcome"),
    [
        ("How many Virginia Can 150g are left?", "Virginia Can 150g", "found"),
        ("What is the Virginia Can 150 size?", "Virginia Can 150", "fuzzy"),
        ("Do we have Blue Widget in stock?", "Blue Widget", "found"),
        ("Do we have Gadget in stock?", "Gadget", "found"),
        ("Is Acme Corp listed?", "Acme Corp", "ambiguous"),
        ("Is Zorblat Person known?", "Zorblat Person", "not_found"),
        ("Look up SKU-01.", "SKU-01", "found"),
        ('Show the "Blue Widget" row.', "Blue Widget", "found"),
        ("Is 150g available?", "150g", "found"),
        ("Is 250g available?", "250g", "found"),
        ("Is 999g available?", "999g", "not_found"),
        ("How many Widgets are there?", "Widgets", "found"),
        ("VIRGINIA CAN 150G?", "VIRGINIA CAN 150G", "found"),
    ],
)
def test_probe_question_table(tmp_path: Path, question: str, surface: str, outcome: str) -> None:
    sdb = _two_file_db(tmp_path)
    probes = recon.probe_question(sdb, question)
    p = _probe(probes, surface)
    assert p is not None, f"no probe {surface!r} in {[x.surface for x in probes]}"
    assert p.outcome == outcome, (surface, p.outcome)


def test_probe_where_only_in_one_file_and_both(tmp_path: Path) -> None:
    sdb = _two_file_db(tmp_path)
    only_b = _probe(recon.probe_question(sdb, "Do we have Gadget in stock?"), "Gadget")
    assert only_b is not None and "inventory_b.xlsx" in only_b.where
    assert "inventory_a.xlsx" not in only_b.where
    both = _probe(
        recon.probe_question(sdb, "How many Virginia Can 150g are left?"), "Virginia Can 150g"
    )
    assert both is not None
    assert "inventory_a.xlsx" in both.where and "inventory_b.xlsx" in both.where
    assert both.row_count >= 1 and both.samples


def test_probe_fuzzy_points_to_canonical_record(tmp_path: Path) -> None:
    sdb = _two_file_db(tmp_path)
    p = _probe(recon.probe_question(sdb, "What is the Virginia Can 150 size?"), "Virginia Can 150")
    assert p is not None and p.outcome == "fuzzy"
    assert p.nearest == "Virginia Can 150g"
    assert recon.resolved_map([p]) == {}  # fuzzy is not a confirmed record


def test_probe_ambiguous_lists_candidates(tmp_path: Path) -> None:
    sdb = _two_file_db(tmp_path)
    p = _probe(recon.probe_question(sdb, "Is Acme Corp listed?"), "Acme Corp")
    assert p is not None and p.outcome == "ambiguous"
    assert set(p.candidates) == {"Acme Corp", "Acme-Corp"}


def test_probe_resolves_single_record_for_autofill(tmp_path: Path) -> None:
    sdb = _two_file_db(tmp_path)
    p = _probe(recon.probe_question(sdb, "How many Widgets are there?"), "Widgets")
    assert p is not None and p.outcome == "found"
    assert p.resolved == "Widget"
    assert recon.resolved_map([p]) == {"Widgets": "Widget"}
    assert recon.resolved_pairs([p]) == [("Widgets", "Widget")]


@pytest.mark.parametrize(
    "question",
    [
        "What happened on 2026-01-02?",
        "How many are in stock?",
        "Which store is it?",
    ],
)
def test_question_words_and_dates_are_not_probes(tmp_path: Path, question: str) -> None:
    sdb = _two_file_db(tmp_path)
    assert recon.probe_question(sdb, question) == []


def test_probe_time_limit_respected(tmp_path: Path) -> None:
    sdb = _two_file_db(tmp_path)
    start = time.monotonic()
    recon.probe_question(sdb, "How many Widgets and Gadgets are left?")
    assert time.monotonic() - start < recon.PROBE_TIME_LIMIT_S + 1.0


def test_view_text_shape(tmp_path: Path) -> None:
    sdb = _two_file_db(tmp_path)
    view = recon.build_view(sdb, ["inventory_a.xlsx", "inventory_b.xlsx"], {}, "")
    probes = recon.probe_question(sdb, "What is the Virginia Can 150 size?")
    text = recon.view_text(view, probes)
    assert recon.VIEW_MARKER in text
    assert "CHECKS ON WHAT THE QUESTION NAMES:" in text
    assert 'fuzzy match "Virginia Can 150g"' in text


def test_leading_quantity_and_sentence_opener_are_not_part_of_a_probe() -> None:
    from voice_pipeline import recon

    probes = recon._extract_probes(
        "If a person buys 1 Virginia Can 150 and 2 Marby Slice 100g, how would stock look?"
    )
    assert "Virginia Can 150" in probes
    assert "Marby Slice 100g" in probes
    assert not any(p.startswith(("1 ", "2 ")) for p in probes)
    assert recon._extract_probes("Fill out the sheet for today and give me the completed one") == []


def test_size_written_differently_resolves_as_nearest_match_with_exact_numbers() -> None:
    from voice_pipeline import recon

    assert recon._spec_match("virginia can 150", "virginia can 150 g")
    assert recon._spec_match("coke bottle 1 5 liter", "coke bottle 1 5 l")
    assert not recon._spec_match("marby slice 100", "marby slice 200 g")  # numbers must be exact
