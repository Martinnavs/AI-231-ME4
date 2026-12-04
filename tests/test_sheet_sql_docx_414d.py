"""Offline tests for Ticket 414d Part A: DOCX tables in sheet_sql and ingest."""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag import ingest as ingest_mod
from voice_agent.rag import sheet_sql

openpyxl = pytest.importorskip("openpyxl")

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w_para(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _w_cell(
    paragraphs: list[str] | str,
    *,
    grid_span: int | None = None,
    vmerge: str | None = None,
) -> str:
    tc_pr = ""
    props: list[str] = []
    if grid_span is not None:
        props.append(f'<w:gridSpan w:val="{grid_span}"/>')
    if vmerge is not None:
        if vmerge == "restart":
            props.append('<w:vMerge w:val="restart"/>')
        else:
            props.append("<w:vMerge/>")
    if props:
        tc_pr = f"<w:tcPr>{''.join(props)}</w:tcPr>"
    para_list = [paragraphs] if isinstance(paragraphs, str) else paragraphs
    p_xml = "".join(_w_para(p) for p in para_list) if para_list else "<w:p/>"
    return f"<w:tc>{tc_pr}{p_xml}</w:tc>"


def _w_row(cells: list[str], *, is_header: bool = False) -> str:
    tr_pr = "<w:trPr><w:tblHeader/></w:trPr>" if is_header else ""
    return f"<w:tr>{tr_pr}{''.join(cells)}</w:tr>"


def _w_tbl(rows: list[str]) -> str:
    return f"<w:tbl>{''.join(rows)}</w:tbl>"


def _build_docx(path: Path, body_inner_xml: str) -> Path:
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W_NS}">'
        f"<w:body>{body_inner_xml}</w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr("word/document.xml", doc_xml)
    return path


def test_docx_two_tables_skips_summary_and_ingests_directory(tmp_path: Path) -> None:
    summary_rows = [
        _w_row([_w_cell("Metric"), _w_cell("Value")]),
        _w_row([_w_cell("Total Branches"), _w_cell("12")]),
        _w_row([_w_cell("Regions"), _w_cell("3")]),
    ]
    dir_rows = [
        _w_row(
            [_w_cell("Code"), _w_cell("Branch"), _w_cell("Manager"), _w_cell("Staff")],
            is_header=True,
        )
    ]
    for idx in range(1, 13):
        dir_rows.append(
            _w_row(
                [
                    _w_cell(f"BR-{idx:03d}"),
                    _w_cell([f"Branch {idx}", "Main"]),
                    _w_cell(f"Manager {idx}"),
                    _w_cell(str(10 + idx)),
                ]
            )
        )

    long_heading = (
        "Regional Branch Directory Overview "
        "with Detailed Staffing Assignments Across All Districts 2026"
    )
    body = (
        _w_para("Executive Summary")
        + _w_tbl(summary_rows)
        + _w_para(long_heading)
        + _w_tbl(dir_rows)
    )
    docx_path = _build_docx(tmp_path / "branch_directory.docx", body)
    sdb = tmp_path / "corpus.db.sheets.db"

    tables = sheet_sql.ingest_spreadsheet_file(sdb, docx_path, "branch_directory.docx")
    assert len(tables) == 1
    tbl = tables[0]
    assert tbl.sheet_name == "table_1"
    assert tbl.row_count == 12
    assert [c.column for c in tbl.columns] == ["code", "branch", "manager", "staff"]
    assert [c.sqltype for c in tbl.columns] == ["TEXT", "TEXT", "TEXT", "INTEGER"]
    assert "Table title hint: " in tbl.card_text
    hint_line = [ln for ln in tbl.card_text.splitlines() if ln.startswith("Table title hint: ")][0]
    hint_val = hint_line.removeprefix("Table title hint: ")
    assert len(hint_val) <= 80
    assert tbl.rows[0][1] == "Branch 1 Main"

    cards = sheet_sql.load_sheet_cards(sdb)
    assert len(cards) == 1
    assert cards[0]["table_name"] == tbl.table_name
    assert cards[0]["sheet_name"] == "table_1"
    assert cards[0]["row_count"] == 12

    res = sheet_sql.run_readonly_sql(
        sdb, f"SELECT COUNT(*) FROM {sheet_sql.quote_identifier(tbl.table_name, always=True)}"
    )
    assert res.rows == [(12,)]


def test_docx_merged_header_gridspan_and_vmerge_do_not_shift_columns(tmp_path: Path) -> None:
    hdr_row_1 = _w_row(
        [
            _w_cell("Code", vmerge="restart"),
            _w_cell("Location", grid_span=2),
            _w_cell("Manager", vmerge="restart"),
        ],
        is_header=True,
    )
    hdr_row_2 = _w_row(
        [
            _w_cell("", vmerge="continue"),
            _w_cell("Region"),
            _w_cell("City"),
            _w_cell("", vmerge="continue"),
        ],
        is_header=True,
    )
    data_rows = [
        _w_row(
            [
                _w_cell("BR-001"),
                _w_cell("NCR", vmerge="restart"),
                _w_cell("Makati"),
                _w_cell("Alice"),
            ]
        ),
        _w_row(
            [
                _w_cell("BR-002"),
                _w_cell("", vmerge="continue"),
                _w_cell("Taguig"),
                _w_cell("Bob"),
            ]
        ),
        _w_row(
            [
                _w_cell("BR-003"),
                _w_cell("Visayas", grid_span=2),
                _w_cell("Carol"),
            ]
        ),
        _w_row([_w_cell("BR-004"), _w_cell("Mindanao"), _w_cell("Davao"), _w_cell("Dan")]),
        _w_row([_w_cell("BR-005"), _w_cell("Luzon"), _w_cell("Baguio"), _w_cell("Eve")]),
    ]
    docx_path = _build_docx(tmp_path / "merged.docx", _w_tbl([hdr_row_1, hdr_row_2, *data_rows]))
    sdb = tmp_path / "merged.sheets.db"

    tables = sheet_sql.ingest_spreadsheet_file(sdb, docx_path, "merged.docx")
    assert len(tables) == 1
    tbl = tables[0]
    assert [c.column for c in tbl.columns] == [
        "code",
        "location_region",
        "location_city",
        "manager",
    ]
    assert tbl.row_count == 5
    # Row 2 inherited NCR from vMerge above; Row 3 repeated Visayas across gridSpan=2
    # without shifting Carol out of the manager column.
    assert tbl.rows[1] == ("BR-002", "NCR", "Taguig", "Bob")
    assert tbl.rows[2] == ("BR-003", "Visayas", "Visayas", "Carol")

    res = sheet_sql.run_readonly_sql(
        sdb,
        f"SELECT COUNT(*) FROM {sheet_sql.quote_identifier(tbl.table_name, always=True)} "
        "WHERE location_region = 'NCR'",
    )
    assert res.rows == [(2,)]


def test_corrupt_empty_huge_docx_returns_empty_without_exception(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.docx"
    corrupt.write_bytes(b"not a zip archive at all")
    assert sheet_sql.extract_workbook_tables(corrupt, "corrupt.docx") == []

    empty = tmp_path / "empty.docx"
    empty.write_bytes(b"")
    assert sheet_sql.extract_workbook_tables(empty, "empty.docx") == []

    no_doc_xml = tmp_path / "nodoc.docx"
    with zipfile.ZipFile(no_doc_xml, "w") as zf:
        zf.writestr("word/other.xml", "<root/>")
    assert sheet_sql.extract_workbook_tables(no_doc_xml, "nodoc.docx") == []

    bad_xml = tmp_path / "badxml.docx"
    with zipfile.ZipFile(bad_xml, "w") as zf:
        zf.writestr("word/document.xml", "<w:document><w:body><unclosed></w:document>")
    assert sheet_sql.extract_workbook_tables(bad_xml, "badxml.docx") == []

    entity_xml = tmp_path / "entity.docx"
    with zipfile.ZipFile(entity_xml, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "y">]><w:document/>',
        )
    assert sheet_sql.extract_workbook_tables(entity_xml, "entity.docx") == []

    huge_xml = tmp_path / "huge.docx"
    with zipfile.ZipFile(huge_xml, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"A" * (51 * 1024 * 1024))
    assert sheet_sql.extract_workbook_tables(huge_xml, "huge.docx") == []
    assert sheet_sql.ingest_spreadsheet_file(tmp_path / "s.db", huge_xml, "huge.docx") == []


def test_xlsx_behaviour_unchanged_and_ingest_hook_accepts_docx(tmp_path: Path) -> None:
    assert ".docx" not in sheet_sql.SPREADSHEET_EXTENSIONS
    assert ".docx" in sheet_sql.SQL_TABLE_EXTENSIONS

    xlsx_path = tmp_path / "items.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Items"
    ws.append(["SKU", "Name", "Qty"])
    for i in range(6):
        ws.append([f"SKU-{i}", f"Item {i}", i + 1])
    wb.save(xlsx_path)

    sdb_xlsx = tmp_path / "xlsx.sheets.db"
    xlsx_tables = sheet_sql.ingest_spreadsheet_file(sdb_xlsx, xlsx_path, "items.xlsx")
    assert len(xlsx_tables) == 1
    assert xlsx_tables[0].sheet_name == "Items"

    docx_rows = [_w_row([_w_cell("Code"), _w_cell("City")])] + [
        _w_row([_w_cell(f"C-{i:02d}"), _w_cell(f"City {i}")]) for i in range(6)
    ]
    docx_path = _build_docx(tmp_path / "cities.docx", _w_tbl(docx_rows))
    out_db = tmp_path / "corpus.db"

    class _FakeLoaded:
        status = "ok"

    loaded: Any = _FakeLoaded()
    ingest_mod._maybe_ingest_sheet_sql(out_db, docx_path, "cities.docx", loaded)
    assert sheet_sql.has_file_tables(sheet_sql.sheets_db_path(out_db), "cities.docx") is True

    conn = sqlite3.connect(str(sheet_sql.sheets_db_path(out_db)))
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM sheet_cards").fetchone()
        assert cnt == (1,)
    finally:
        conn.close()
