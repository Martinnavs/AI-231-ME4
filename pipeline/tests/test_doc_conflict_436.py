"""Offline tests for ticket 436: conflict detection when the attribute is named in a VALUE.

Three unrelated domains (pharmacy, library, HR) exercise a "role-like" text column
(role/type/relationship) whose value names the attribute and a person/contact column
whose cell holds its value. Everything is generic: no dataset names appear in code.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from voice_pipeline import doc_conflict

openpyxl = pytest.importorskip("openpyxl")

REPO_ROOT = Path(__file__).resolve().parents[2]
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


def _ingest(db: Path, *files: Path) -> Path:
    sheet_sql = _sheet_sql()
    for f in files:
        sheet_sql.ingest_spreadsheet_file(db, f, f.name)
    return db


# --- Pharmacy: KV profile vs a directory whose "role" cell names the attribute ---


def _build_pharmacy_db(db_dir: Path, *, kv_pharmacist: str = "Marisol Quintero") -> Path:
    db_dir.mkdir(parents=True, exist_ok=True)
    db = db_dir / "pharmacy.db.sheets.db"
    directory = _write_docx_table(
        db_dir / "Pharmacy_Directory.docx",
        ["Entity ID", "Entity", "Role", "Contact", "Phone"],
        [
            ["S-204", "Aldercrest Wholesale", "Main wholesaler", "Oswin Pargeter", "555-0119"],
            ["S-207", "Brookmere Distribution", "Generics supplier", "Tamsin Reiss", "555-0153"],
            ["S-210", "Cedarline Medical", "Devices supplier", "Bao Tran", "555-0164"],
            ["S-215", "Dunmore Generics", "Supplements supplier", "Greta Vandermeer", "555-0177"],
            [
                "RX-07",
                "Meadowgate Pharmacy",
                "Pharmacist-in-charge",
                "Callum Rivera",
                "555-0142",
            ],
        ],
    )
    profile = _write_xlsx(
        db_dir / "Pharmacy_Profile.xlsx",
        "Profile",
        ["Field", "Value"],
        [
            ["Report date", "2026-12-04"],
            ["Branch code", "RX-07"],
            ["Branch name", "Meadowgate Pharmacy"],
            ["Pharmacist-in-charge", kv_pharmacist],
            ["Branch phone", "555-0142"],
            ["Opening hours", "8 to 6"],
        ],
    )
    return _ingest(db, directory, profile)


def test_pharmacy_role_value_conflict_and_sentence(tmp_path: Path) -> None:
    db = _build_pharmacy_db(tmp_path / "conflict")
    question = "Who is the pharmacist-in-charge of branch RX-07?"

    found = doc_conflict.find_conflicts(db, question)
    assert len(found) == 1
    conflict = found[0]
    assert conflict.entity == "RX-07"
    assert {v[0] for v in conflict.values} == {
        "Pharmacy_Directory.docx",
        "Pharmacy_Profile.xlsx",
    }
    assert {v[2] for v in conflict.values} == {"Callum Rivera", "Marisol Quintero"}

    sentence = doc_conflict.conflict_sentence(found)
    assert "Pharmacy Directory" in sentence
    assert "Pharmacy Profile" in sentence
    assert "Callum Rivera" in sentence
    assert "Marisol Quintero" in sentence
    assert len(sentence.split()) <= 45

    # Same value after normalisation -> no conflict.
    equal_db = _build_pharmacy_db(tmp_path / "equal", kv_pharmacist="callum  rivera.")
    assert doc_conflict.find_conflicts(equal_db, question) == []

    # Unrelated attribute (hours) -> no conflict.
    hours_q = "What are the opening hours for branch RX-07?"
    assert doc_conflict.find_conflicts(db, hours_q) == []


# --- Library: "type" column naming the attribute vs a "name" column ---


def _build_library_db(db_dir: Path, *, kv_approver: str = "Tobias Vane") -> Path:
    db_dir.mkdir(parents=True, exist_ok=True)
    db = db_dir / "library.db.sheets.db"
    directory = _write_docx_table(
        db_dir / "Branch_Registry.docx",
        ["Library Code", "Item", "Type", "Name"],
        [
            ["LIB-210", "Reference Atlas", "Fine waiver approver", "Nadia Farrow"],
            ["LIB-211", "Field Guide", "Late fee handler", "Owen Pike"],
            ["LIB-212", "Code Compendium", "Membership reviewer", "Priya Nandak"],
            ["LIB-213", "Data Handbook", "Interlibrary liaison", "Quinn Mercer"],
            ["LIB-214", "Systems Primer", "Cataloguing lead", "Rosa Iglesias"],
        ],
    )
    info = _write_xlsx(
        db_dir / "Library_Info.xlsx",
        "Info",
        ["Field", "Value"],
        [
            ["Library code", "LIB-210"],
            ["Library name", "Central Reference Library"],
            ["Fine waiver approver", kv_approver],
            ["Opening hours", "9 to 5"],
            ["Loan period", "21 days"],
            ["Membership fee", "12"],
        ],
    )
    return _ingest(db, directory, info)


def test_library_type_column_conflict_and_negatives(tmp_path: Path) -> None:
    db = _build_library_db(tmp_path / "conflict")
    question = "Who is the fine waiver approver for LIB-210?"

    found = doc_conflict.find_conflicts(db, question)
    assert len(found) == 1
    assert {v[0] for v in found[0].values} == {
        "Branch_Registry.docx",
        "Library_Info.xlsx",
    }
    assert {v[2] for v in found[0].values} == {"Nadia Farrow", "Tobias Vane"}

    equal_db = _build_library_db(tmp_path / "equal", kv_approver="nadia farrow")
    assert doc_conflict.find_conflicts(equal_db, question) == []

    # Unrelated attribute (hours) -> no conflict.
    assert doc_conflict.find_conflicts(db, "What are the opening hours for LIB-210?") == []

    # Role present in only one file (no matching info-sheet label) -> no conflict.
    assert doc_conflict.find_conflicts(db, "Who is the late fee handler for LIB-211?") == []


# --- HR: "relationship" column naming the attribute vs a "contact" column ---


def _build_hr_db(db_dir: Path, *, kv_approver: str = "Marcus Bell") -> Path:
    db_dir.mkdir(parents=True, exist_ok=True)
    db = db_dir / "hr.db.sheets.db"
    directory = _write_docx_table(
        db_dir / "Staff_Directory.docx",
        ["Staff ID", "Relationship", "Contact"],
        [
            ["HR-330", "Approver", "Priya Nandak"],
            ["HR-331", "Approver", "Ramon Diaz"],
            ["HR-332", "Approver", "Sofia Lund"],
            ["HR-333", "Approver", "Tomas Reyes"],
            ["HR-334", "Approver", "Uma Patel"],
        ],
    )
    info = _write_xlsx(
        db_dir / "HR_Info.xlsx",
        "Info",
        ["Field", "Value"],
        [
            ["Staff code", "HR-330"],
            ["Staff name", "Priya Nandak"],
            ["Approver", kv_approver],
            ["Department", "Operations"],
            ["Shift", "Day"],
            ["Status", "Active"],
        ],
    )
    return _ingest(db, directory, info)


def test_hr_relationship_column_conflict_and_negatives(tmp_path: Path) -> None:
    db = _build_hr_db(tmp_path / "conflict")
    question = "Who is the approver for HR-330?"

    found = doc_conflict.find_conflicts(db, question)
    assert len(found) == 1
    assert {v[0] for v in found[0].values} == {
        "Staff_Directory.docx",
        "HR_Info.xlsx",
    }
    assert {v[2] for v in found[0].values} == {"Priya Nandak", "Marcus Bell"}

    equal_db = _build_hr_db(tmp_path / "equal", kv_approver="priya   nandak.")
    assert doc_conflict.find_conflicts(equal_db, question) == []

    # Unrelated attribute (shift) -> no conflict.
    assert doc_conflict.find_conflicts(db, "What is the shift for HR-330?") == []


def test_scan_all_includes_role_value_conflicts(tmp_path: Path) -> None:
    db = _build_pharmacy_db(tmp_path / "scan")
    ranked = doc_conflict.scan_all_conflicts_ranked(db, max_conflicts=20)
    attrs = {c.attribute for c, _ in ranked}
    assert "pharmacist-in-charge" in attrs
    matching = [(c, n) for c, n in ranked if c.attribute == "pharmacist-in-charge"]
    assert len(matching) == 1
    conflict, _ = matching[0]
    assert {v[2] for v in conflict.values} == {"Callum Rivera", "Marisol Quintero"}
