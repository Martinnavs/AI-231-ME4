"""Offline tests for Ticket 414d Part B: DOC_CONFLICT detection and doc_reader wiring."""

from __future__ import annotations

import asyncio
import json
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_conflict, doc_reader

openpyxl = pytest.importorskip("openpyxl")

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _sheet_sql() -> Any:
    src_dir = str(REPO_ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from voice_agent.rag import sheet_sql

    return sheet_sql


def _write_docx_table(path: Path, headers: list[str], rows: list[list[str]]) -> Path:
    def _row_xml(cells: list[str], is_hdr: bool = False) -> str:
        tr_pr = "<w:trPr><w:tblHeader/></w:trPr>" if is_hdr else ""
        tcs = "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in cells)
        return f"<w:tr>{tr_pr}{tcs}</w:tr>"

    tbl_xml = (
        "<w:tbl>" + _row_xml(headers, is_hdr=True) + "".join(_row_xml(r) for r in rows) + "</w:tbl>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W_NS}"><w:body>{tbl_xml}</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml)
    return path


def _write_xlsx(path: Path, sheet_name: str, headers: list[str], rows: list[list[Any]]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_name
    ws.append(headers)
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path


def _build_conflict_db(tmp_path: Path) -> Path:
    sheet_sql = _sheet_sql()
    sdb = tmp_path / "corpus.db.sheets.db"

    docx = _write_docx_table(
        tmp_path / "7-11_Branch_Directory.docx",
        ["Code", "Branch Name", "Region", "Manager", "Contact"],
        [
            ["BR-001", "Makati Central", "Metro Manila", "Alice Cruz", "0917-111-2222"],
            ["BR-002", "Taguig South", "Metro Manila", "Dan Santos", "0917-222-3333"],
            ["BR-003", "Cebu Midtown", "Visayas", "Eva Lim", "0917-333-4444"],
            ["BR-004", "Davao North", "Mindanao", "Gabe Tan", "0917-444-5555"],
            ["BR-005", "Baguio Pines", "Luzon", "Ivy Go", "0917-555-6666"],
            ["BR-006", "Iloilo Port", "Visayas", "Leo Uy", "0917-666-7777"],
        ],
    )
    xlsx = _write_xlsx(
        tmp_path / "branch_inventory.xlsx",
        "Branches",
        ["Branch Code", "Branch Manager", "Contact Number", "Region", "Stock Count"],
        [
            ["BR-001", "Bob Reyes", "0917 111 2222", "NCR", 45],
            ["BR-002", "dan  santos.", "0917 222 3333", "NCR", 30],
            ["BR-003", "Frank Sy", "0917-999-0000", "Central Visayas", 22],
            ["BR-004", "Gabe Tan", "0917-444-5555", "Davao", 18],
            ["BR-005", "Ivy Go", "0917-555-6666", "CAR", 12],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(sdb, docx, "7-11_Branch_Directory.docx")
    sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "branch_inventory.xlsx")
    return sdb


def test_find_conflicts_by_code_and_by_name_and_negatives(tmp_path: Path) -> None:
    sdb = _build_conflict_db(tmp_path)

    # Phrased by code -> conflict on manager
    by_code = doc_conflict.find_conflicts(sdb, "Who manages BR-001?")
    assert len(by_code) == 1
    assert by_code[0].entity == "BR-001"
    assert by_code[0].attribute == "manager"
    assert {v[2] for v in by_code[0].values} == {"Alice Cruz", "Bob Reyes"}

    # Phrased by name (xlsx lacks Branch Name column, linked via BR-001) -> conflict
    by_name = doc_conflict.find_conflicts(sdb, "Who manages Makati Central?")
    assert len(by_name) == 1
    assert by_name[0].entity == "Makati Central"
    assert by_name[0].attribute == "manager"
    assert {v[2] for v in by_name[0].values} == {"Alice Cruz", "Bob Reyes"}

    # Equal after normalisation (case/space/punctuation): manager and contact
    assert doc_conflict.find_conflicts(sdb, "Who manages BR-002?") == []
    assert doc_conflict.find_conflicts(sdb, "What is the contact number for BR-001?") == []

    # Differing column (Region) is unrelated to question (manages) -> no conflict
    assert doc_conflict.find_conflicts(sdb, "Who manages BR-004?") == []

    # Aggregate / comparison / unknown entity / single-file entity -> no conflict
    assert doc_conflict.find_conflicts(sdb, "How many branches are in Metro Manila?") == []
    assert doc_conflict.find_conflicts(sdb, "Total stock count across all branches?") == []
    assert doc_conflict.find_conflicts(sdb, "Compare BR-001 and BR-003") == []
    assert doc_conflict.find_conflicts(sdb, "Who manages Zamboanga West?") == []
    assert doc_conflict.find_conflicts(sdb, "Who manages BR-006?") == []


def test_conflict_sentence_word_cap_single_and_three_conflicts() -> None:
    c1 = doc_conflict.Conflict(
        entity="BR-001",
        attribute="manager",
        values=(
            ("7-11_Branch_Directory.docx", "t1", "Alice Cruz"),
            ("branch_inventory.xlsx", "t2", "Bob Reyes"),
        ),
    )
    s1 = doc_conflict.conflict_sentence([c1])
    assert "7-11 Branch Directory" in s1
    assert "branch inventory" in s1
    assert "Alice Cruz" in s1
    assert "Bob Reyes" in s1
    assert len(s1.split()) <= 45

    three = [
        c1,
        doc_conflict.Conflict(
            entity="BR-003",
            attribute="manager",
            values=(
                ("7-11_Branch_Directory.docx", "t1", "Eva Lim"),
                ("branch_inventory.xlsx", "t2", "Frank Sy"),
            ),
        ),
        doc_conflict.Conflict(
            entity="BR-003",
            attribute="contact",
            values=(
                ("7-11_Branch_Directory.docx", "t1", "0917-333-4444"),
                ("branch_inventory.xlsx", "t2", "0917-999-0000"),
            ),
        ),
    ]
    s3 = doc_conflict.conflict_sentence(three)
    assert s3
    assert len(s3.split()) <= 45


def test_doc_reader_flag_off_byte_identical_and_flag_on_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sdb = _build_conflict_db(tmp_path)

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [
            {
                "source": "7-11_Branch_Directory.docx",
                "id": "p1",
                "text": "BR-001 Makati Central is managed by Alice Cruz.",
            }
        ]

    async def _fake_request(
        _system: str,
        _content: str,
        _schema: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> str:
        return json.dumps(
            {
                "status": "answer",
                "answer": "Alice Cruz manages BR-001.",
                "file": "7-11_Branch_Directory.docx",
                "quote": "BR-001 Makati Central is managed by Alice Cruz.",
                "calc": None,
                "web_question": None,
            }
        )

    monkeypatch.delenv("DOC_CONFLICT", raising=False)
    monkeypatch.delenv("DOC_ANALYZE_V2", raising=False)
    assert doc_conflict.conflict_enabled() is False

    res_no_db = asyncio.run(
        doc_reader.read_documents(
            "Who manages BR-001?",
            context=_ctx,
            request=_fake_request,
            file_names=["7-11_Branch_Directory.docx", "branch_inventory.xlsx"],
            now=NOW,
            sheets_db=None,
        )
    )
    res_flag_off = asyncio.run(
        doc_reader.read_documents(
            "Who manages BR-001?",
            context=_ctx,
            request=_fake_request,
            file_names=["7-11_Branch_Directory.docx", "branch_inventory.xlsx"],
            now=NOW,
            sheets_db=sdb,
        )
    )
    assert res_flag_off == res_no_db
    assert res_flag_off.conflict_notes == ()

    monkeypatch.setenv("DOC_CONFLICT", "1")
    assert doc_conflict.conflict_enabled() is True

    res_on_no_db = asyncio.run(
        doc_reader.read_documents(
            "Who manages BR-001?",
            context=_ctx,
            request=_fake_request,
            file_names=["7-11_Branch_Directory.docx", "branch_inventory.xlsx"],
            now=NOW,
            sheets_db=None,
        )
    )
    assert res_on_no_db == res_no_db

    res_on_conflict = asyncio.run(
        doc_reader.read_documents(
            "Who manages BR-001?",
            context=_ctx,
            request=_fake_request,
            file_names=["7-11_Branch_Directory.docx", "branch_inventory.xlsx"],
            now=NOW,
            sheets_db=sdb,
        )
    )
    assert res_on_conflict.status == "accepted"
    assert res_on_conflict.spoken is not None
    assert "7-11 Branch Directory" in res_on_conflict.spoken
    assert "branch inventory" in res_on_conflict.spoken
    assert "Alice Cruz" in res_on_conflict.spoken
    assert "Bob Reyes" in res_on_conflict.spoken
    assert len(res_on_conflict.conflict_notes) == 1


def _build_kv_conflict_db(
    db_dir: Path,
    *,
    kv_manager: str = "Maria Santos",
) -> Path:
    db_dir.mkdir(parents=True, exist_ok=True)
    sheet_sql = _sheet_sql()
    sdb = db_dir / "corpus.db.sheets.db"

    docx = _write_docx_table(
        db_dir / "7-11_Branch_Directory.docx",
        ["col_1", "branch_name", "store_code", "city_region", "branch_manager"],
        [
            ["1", "Makati Central", "PHB-1001", "Makati (Metro Manila)", "Alice Cruz"],
            ["2", "Taguig South", "PHB-1002", "Taguig (Metro Manila)", "Dan Santos"],
            ["3", "Cebu Midtown", "PHB-1003", "Cebu (Visayas)", "Eva Lim"],
            ["4", "Davao North", "PHB-1004", "Davao (Mindanao)", "Gabe Tan"],
            ["5", "Baguio Pines", "PHB-1005", "Baguio (CAR)", "Ivy Go"],
            ["7", "San Juan Corner", "PHB-5524", "San Juan (Metro Manila)", "Glenn Borja"],
        ],
    )
    branch_src = "me4/7-11_Branch_Directory.docx — Branch 007, 7-Eleven San Juan Corner [PHB-5524]"
    xlsx = _write_xlsx(
        db_dir / "store_info.xlsx",
        "store_info",
        ["report_date", "2026-12-04"],
        [
            ["Store Code", "SE7-STORE-001"],
            ["Store Name", "7-Eleven San Juan Corner"],
            ["Address", "70 Aguinaldo Hwy., San Juan, Metro Manila, Philippines"],
            ["Store Manager", kv_manager],
            ["Assistant Manager", "Jose Reyes"],
            ["Branch Source", branch_src],
            ["Opening Hours", "24 hours"],
            ["Contact Number", "0917-123-4567"],
            ["Floor Area", "120 sqm"],
            ["Staff Count", "14"],
            ["Status", "Active"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(sdb, docx, "7-11_Branch_Directory.docx")
    sheet_sql.ingest_spreadsheet_file(sdb, xlsx, "store_info.xlsx")
    return sdb


def test_find_conflicts_key_value_sheet_and_negatives(tmp_path: Path) -> None:
    sdb = _build_kv_conflict_db(tmp_path / "conflict", kv_manager="Maria Santos")

    found = doc_conflict.find_conflicts(sdb, "Who manages the San Juan Corner 7-Eleven?")
    assert len(found) == 1
    assert found[0].entity == "San Juan Corner"
    assert found[0].attribute == "manager"
    assert {v[2] for v in found[0].values} == {"Glenn Borja", "Maria Santos"}

    sentence = doc_conflict.conflict_sentence(found)
    assert "7-11 Branch Directory" in sentence
    assert "store info" in sentence
    assert "Glenn Borja" in sentence
    assert "Maria Santos" in sentence
    assert len(sentence.split()) <= 45

    by_code = doc_conflict.find_conflicts(sdb, "Who manages PHB-5524?")
    assert len(by_code) == 1
    assert by_code[0].attribute == "manager"
    assert {v[2] for v in by_code[0].values} == {"Glenn Borja", "Maria Santos"}

    # Different attribute not present/differing in directory -> no conflict
    assert doc_conflict.find_conflicts(sdb, "What are the hours for San Juan Corner?") == []

    # Other branch whose code/name does not appear in the key-value sheet -> no conflict
    assert doc_conflict.find_conflicts(sdb, "Who manages Makati Central?") == []
    assert doc_conflict.find_conflicts(sdb, "Who manages PHB-1001?") == []

    # Equal manager values (after normalisation) -> no conflict
    sdb_equal = _build_kv_conflict_db(tmp_path / "equal", kv_manager="glenn  borja.")
    assert doc_conflict.find_conflicts(sdb_equal, "Who manages the San Juan Corner 7-Eleven?") == []
