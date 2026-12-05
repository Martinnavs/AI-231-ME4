"""Offline tests for Ticket 450: ingest-time deterministic insight cards."""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import re
import sqlite3
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag import ingest as ingest_mod
from voice_agent.rag import insights as insights_mod
from voice_agent.rag import sheet_sql
from voice_agent.rag.dbindex import DbIndex

openpyxl = pytest.importorskip("openpyxl")

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_xlsx(path: Path, sheets: dict[str, list[list[Any]]]) -> Path:
    wb = openpyxl.Workbook()
    first = True
    for title, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=title)
        first = False
        ws.title = title
        for row in rows:
            ws.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def _snapshot_db(db_path: Path) -> dict[str, Any]:
    conn = sqlite3.connect(str(db_path))
    try:
        files = conn.execute(
            "SELECT rel_key, status, kind, n_chunks FROM files ORDER BY rel_key"
        ).fetchall()
        chunks = conn.execute(
            "SELECT chunk_id, rel_key, ord, section, text, converter FROM chunk_data ORDER BY ord"
        ).fetchall()
        cards = conn.execute(
            "SELECT rel_key, card_text FROM file_cards ORDER BY rel_key"
        ).fetchall()
    finally:
        conn.close()
    return {
        "files": files,
        "chunks": chunks,
        "cards": cards,
    }


def _build_store_domain(folder: Path, ref_date: dt.date) -> Path:
    d_past = (ref_date - dt.timedelta(days=4)).isoformat()
    d_near1 = (ref_date + dt.timedelta(days=2)).isoformat()
    d_near2 = (ref_date + dt.timedelta(days=5)).isoformat()
    d_soon1 = (ref_date + dt.timedelta(days=15)).isoformat()
    d_soon2 = (ref_date + dt.timedelta(days=22)).isoformat()
    d_far = (ref_date + dt.timedelta(days=90)).isoformat()
    d_recv_ok = (ref_date - dt.timedelta(days=20)).isoformat()
    d_recv_bad = (ref_date + dt.timedelta(days=10)).isoformat()  # later than d_near1 -> anomaly!

    _write_xlsx(
        folder / "north_mart_stock.xlsx",
        {
            "Inventory": [
                [
                    "SKU",
                    "Product Name",
                    "Category",
                    "Total Qty",
                    "Reorder Point",
                    "Unit Cost (USD)",
                    "Unit Price (USD)",
                    "Last Delivery Date",
                    "Expiry Date",
                    "Item Status",
                ],
                ["NM-101", "Oat Milk 1L", "Dairy", 12, 15, 2.50, 3.80, d_recv_ok, d_past, "Active"],
                [
                    "NM-102",
                    "Sourdough Loaf",
                    "Bakery",
                    20,
                    10,
                    1.80,
                    3.20,
                    d_recv_bad,
                    d_near1,
                    "Active",
                ],
                [
                    "NM-103",
                    "Greek Yogurt",
                    "Dairy",
                    15,
                    20,
                    2.00,
                    3.50,
                    d_recv_ok,
                    d_near2,
                    "Reorder",
                ],
                [
                    "NM-104",
                    "Cold Brew Can",
                    "Beverages",
                    40,
                    10,
                    1.50,
                    2.90,
                    d_recv_ok,
                    d_soon1,
                    "Active",
                ],
                [
                    "NM-105",
                    "Almond Butter",
                    "Pantry",
                    25,
                    10,
                    4.00,
                    6.50,
                    d_recv_ok,
                    d_soon2,
                    "Active",
                ],
                [
                    "NM-106",
                    "Sea Salt Chips",
                    "Snacks",
                    50,
                    12,
                    1.20,
                    2.40,
                    d_recv_ok,
                    d_far,
                    "Active",
                ],
            ],
            "Branch Info": [
                ["report_date", ref_date.isoformat()],
                ["Branch Code", "NM-001"],
                ["Branch Name", "North Mart Plaza"],
                ["Branch Manager", "Alice Rivera"],
                ["City", "Quezon City"],
                ["Region", "Metro North"],
            ],
        },
    )

    _write_xlsx(
        folder / "south_mart_stock.xlsx",
        {
            "Inventory": [
                [
                    "SKU",
                    "Product Name",
                    "Category",
                    "Total Qty",
                    "Reorder Point",
                    "Unit Cost (USD)",
                    "Unit Price (USD)",
                    "Last Delivery Date",
                    "Expiry Date",
                    "Item Status",
                ],
                [
                    "SM-101",
                    "Oat Milk 1L",
                    "Dairy",
                    30,
                    10,
                    2.40,
                    3.60,
                    d_recv_ok,
                    d_near1,
                    "Active",
                ],
                [
                    "SM-102",
                    "Sourdough Loaf",
                    "Bakery",
                    18,
                    10,
                    1.70,
                    3.00,
                    d_recv_ok,
                    d_near2,
                    "Active",
                ],
                [
                    "SM-103",
                    "Greek Yogurt",
                    "Dairy",
                    28,
                    10,
                    2.10,
                    3.70,
                    d_recv_ok,
                    d_soon1,
                    "Active",
                ],
                [
                    "SM-104",
                    "Cold Brew Can",
                    "Beverages",
                    35,
                    10,
                    1.40,
                    2.70,
                    d_recv_ok,
                    d_soon2,
                    "Active",
                ],
                [
                    "SM-105",
                    "Almond Butter",
                    "Pantry",
                    22,
                    10,
                    4.20,
                    6.80,
                    d_recv_ok,
                    d_far,
                    "Active",
                ],
                [
                    "SM-107",
                    "Matcha Powder",
                    "Beverages",
                    16,
                    10,
                    5.00,
                    8.50,
                    d_recv_ok,
                    d_far,
                    "Active",
                ],
            ],
        },
    )

    _write_xlsx(
        folder / "branch_directory.xlsx",
        {
            "Branches": [
                ["Branch Code", "Branch Name", "Region", "Branch Manager", "Phone"],
                ["NM-001", "North Mart Plaza", "Metro North", "Carlos Mendoza", "555-0101"],
                ["SM-002", "South Mart Central", "Metro South", "Bea Navarro", "555-0102"],
                ["EM-003", "East Mart Station", "Metro East", "Danilo Cruz", "555-0103"],
                ["WM-004", "West Mart Harbor", "Metro West", "Eva Santos", "555-0104"],
                ["CM-005", "Central Mart Hub", "Metro Central", "Gina Torres", "555-0105"],
            ],
        },
    )
    return folder


def _build_library_domain(folder: Path, ref_date: dt.date) -> Path:
    d_past = (ref_date - dt.timedelta(days=3)).isoformat()
    d_near = (ref_date + dt.timedelta(days=4)).isoformat()
    d_soon = (ref_date + dt.timedelta(days=18)).isoformat()
    d_far = (ref_date + dt.timedelta(days=80)).isoformat()
    d_chk_ok = (ref_date - dt.timedelta(days=15)).isoformat()
    d_chk_bad = (ref_date + dt.timedelta(days=12)).isoformat()  # later than d_near -> anomaly!

    _write_xlsx(
        folder / "central_library_holdings.xlsx",
        {
            "Holdings": [
                [
                    "Book Code",
                    "Book Title",
                    "Subject",
                    "Copies",
                    "Unit Cost (USD)",
                    "Checkout Date",
                    "Expiry Date",
                    "Return Date",
                ],
                ["BK-101", "Linear Algebra", "Math", 4, 45.0, d_chk_ok, d_past, d_near],
                ["BK-102", "Compilers Design", "CS", 6, 60.0, d_chk_bad, d_near, d_near],
                ["BK-103", "Botany Fieldbook", "Biology", 5, 30.0, d_chk_ok, d_soon, d_soon],
                ["BK-104", "Modern Optics", "Physics", 3, 55.0, d_chk_ok, d_soon, d_far],
                ["BK-105", "Civic History", "History", 8, 25.0, d_chk_ok, d_far, d_far],
                ["BK-106", "Signal Theory", "EE", 2, 70.0, d_chk_ok, d_far, d_far],
            ],
            "Branch Roster": [
                ["Branch Code", "Library Name", "City", "Head Librarian", "Phone"],
                ["LIB-101", "Central Library", "Downtown", "Elena Cruz", "555-0201"],
                ["LIB-102", "North Reading Room", "Uptown", "Paul Diaz", "555-0202"],
                ["LIB-103", "Harbor Annex", "Dockside", "Rita Gomez", "555-0203"],
                ["LIB-104", "Hillside Archive", "Heights", "Sam Lim", "555-0204"],
                ["LIB-105", "Valley Study Hall", "Valley", "Tina Sy", "555-0205"],
            ],
        },
    )

    _write_xlsx(
        folder / "west_library_holdings.xlsx",
        {
            "Holdings": [
                [
                    "Book Code",
                    "Book Title",
                    "Subject",
                    "Copies",
                    "Unit Cost (USD)",
                    "Checkout Date",
                    "Expiry Date",
                    "Return Date",
                ],
                ["WB-101", "Linear Algebra", "Math", 7, 42.0, d_chk_ok, d_near, d_soon],
                ["WB-102", "Compilers Design", "CS", 5, 65.0, d_chk_ok, d_soon, d_far],
                ["WB-103", "Botany Fieldbook", "Biology", 9, 28.0, d_chk_ok, d_soon, d_far],
                ["WB-104", "Modern Optics", "Physics", 4, 58.0, d_chk_ok, d_far, d_far],
                ["WB-105", "Civic History", "History", 6, 22.0, d_chk_ok, d_far, d_far],
                ["WB-107", "Graph Algorithms", "CS", 5, 50.0, d_chk_ok, d_far, d_far],
            ],
        },
    )

    _write_xlsx(
        folder / "library_directory.xlsx",
        {
            "Directory": [
                ["Branch Code", "Library Name", "City", "Head Librarian", "Phone"],
                ["LIB-101", "Central Library", "Downtown", "Marco Reyes", "555-0201"],
                ["LIB-102", "North Reading Room", "Uptown", "Paul Diaz", "555-0202"],
                ["LIB-103", "Harbor Annex", "Dockside", "Rita Gomez", "555-0203"],
                ["LIB-104", "Hillside Archive", "Heights", "Sam Lim", "555-0204"],
                ["LIB-105", "Valley Study Hall", "Valley", "Tina Sy", "555-0205"],
            ],
        },
    )
    return folder


def _build_hr_domain(folder: Path, ref_date: dt.date) -> Path:
    d_past = (ref_date - dt.timedelta(days=2)).isoformat()
    d_near = (ref_date + dt.timedelta(days=3)).isoformat()
    d_soon = (ref_date + dt.timedelta(days=20)).isoformat()
    d_far = (ref_date + dt.timedelta(days=75)).isoformat()
    d_start_ok = (ref_date - dt.timedelta(days=10)).isoformat()
    d_start_bad = (ref_date + dt.timedelta(days=14)).isoformat()  # later than d_near -> anomaly!

    _write_xlsx(
        folder / "hq_hr_leave.xlsx",
        {
            "LeaveBalances": [
                [
                    "Employee ID",
                    "Employee Name",
                    "Department",
                    "Leave Days",
                    "Daily Cost (USD)",
                    "Start Date",
                    "Expiry Date",
                    "End Date",
                ],
                ["EMP-01", "Maya Chen", "Engineering", 5, 180.0, d_start_ok, d_past, d_near],
                ["EMP-02", "Liam O'Neil", "Finance", 8, 150.0, d_start_bad, d_near, d_near],
                ["EMP-03", "Priya Nair", "Operations", 6, 140.0, d_start_ok, d_soon, d_soon],
                ["EMP-04", "Noah Silva", "Legal", 10, 200.0, d_start_ok, d_soon, d_far],
                ["EMP-05", "Chloe Park", "Design", 4, 160.0, d_start_ok, d_far, d_far],
                ["EMP-06", "Omar Farah", "Support", 7, 120.0, d_start_ok, d_far, d_far],
            ],
            "Departments": [
                ["Dept Code", "Department Name", "Location", "Department Manager", "Extension"],
                ["DEP-201", "Engineering", "Building A", "Nadia Lim", "4100"],
                ["DEP-202", "Finance", "Building B", "Owen Blake", "4200"],
                ["DEP-203", "Operations", "Building C", "Paula Diaz", "4300"],
                ["DEP-204", "Legal", "Building D", "Quinn Sato", "4400"],
                ["DEP-205", "Design", "Building E", "Rosa Vance", "4500"],
            ],
        },
    )

    _write_xlsx(
        folder / "regional_hr_leave.xlsx",
        {
            "LeaveBalances": [
                [
                    "Employee ID",
                    "Employee Name",
                    "Department",
                    "Leave Days",
                    "Daily Cost (USD)",
                    "Start Date",
                    "Expiry Date",
                    "End Date",
                ],
                ["REG-01", "Maya Chen", "Engineering", 3, 190.0, d_start_ok, d_near, d_soon],
                ["REG-02", "Liam O'Neil", "Finance", 6, 155.0, d_start_ok, d_soon, d_far],
                ["REG-03", "Priya Nair", "Operations", 9, 135.0, d_start_ok, d_soon, d_far],
                ["REG-04", "Noah Silva", "Legal", 5, 210.0, d_start_ok, d_far, d_far],
                ["REG-05", "Chloe Park", "Design", 8, 165.0, d_start_ok, d_far, d_far],
                ["REG-07", "Zara Khan", "Support", 11, 130.0, d_start_ok, d_far, d_far],
            ],
        },
    )

    _write_xlsx(
        folder / "hr_directory.xlsx",
        {
            "Departments": [
                ["Dept Code", "Department Name", "Location", "Department Manager", "Extension"],
                ["DEP-201", "Engineering", "Building A", "Victor Tan", "4100"],
                ["DEP-202", "Finance", "Building B", "Owen Blake", "4200"],
                ["DEP-203", "Operations", "Building C", "Paula Diaz", "4300"],
                ["DEP-204", "Legal", "Building D", "Quinn Sato", "4400"],
                ["DEP-205", "Design", "Building E", "Rosa Vance", "4500"],
            ],
        },
    )
    return folder


def _write_curriculum_md(folder: Path) -> list[Path]:
    directory_path = folder / "aaa_branch_directory.md"
    directory_path.write_text(
        "\n".join(
            [
                "# Branch Directory",
                "",
                "North Branch: 101 Main Street, Open 08:00-20:00",
                "South Branch: 202 Harbor Avenue, Open 09:00-19:00",
            ]
        ),
        encoding="utf-8",
    )

    prereq_path = folder / "curriculum_prereqs.md"
    prereq_path.write_text(
        "\n".join(
            [
                "# Engineering Curriculum",
                "",
                "Year 1 Semester 1 (9 units)",
                "CS 101 Intro Programming 3 None",
                "CS 102 Discrete Math 3 None",
                "CS 103 Logic Circuits 3 None",
                "",
                "Year 1 Semester 2 (9 units)",
                "CS 201 Data Structures 3 CS 101",
                "CS 202 Computer Architecture 3 CS 103",
                "CS 203 Probability Models 3 CS 102",
                "",
                "Year 2 Semester 1 (6 units)",
                "CS 301 Algorithms 3 CS 201, CS 102",
                "CS 302 Operating Systems 3 CS 201, CS 202",
                "",
                "Year 2 Semester 2 (3 units)",
                "CS 401 Distributed Systems 3 CS 301, CS 302",
            ]
        ),
        encoding="utf-8",
    )

    flowchart_path = folder / "curriculum_flowchart.md"
    flowchart_path.write_text(
        "\n".join(
            [
                "# Curriculum Flowchart",
                "",
                "Diagram connections (page 1)",
                "CS 101 -> CS 201",
                "CS 102 -> CS 203",
                "CS 201 -> CS 301",
                "CS 202 -> CS 302",
                "CS 301 -> CS 401",
            ]
        ),
        encoding="utf-8",
    )

    org_path = folder / "org_chart.md"
    org_path.write_text(
        "\n".join(
            [
                "# Organization Chart",
                "",
                "Diagram connections (page 2)",
                "Dean Engineering -> Chair Software",
                "Dean Engineering -> Chair Hardware",
                "Dean Engineering -> Chair Systems",
                "Chair Software -> Lead Backend",
                "Chair Software -> Lead Frontend",
                "Chair Hardware -> Lead Embedded",
            ]
        ),
        encoding="utf-8",
    )
    return [directory_path, prereq_path, flowchart_path, org_path]


_FALLBACK_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_FALLBACK_HYPHEN_CODE_RE = re.compile(
    r"\b(?!(?:early|mid|late|in|by|before|after|around|during|circa)-(?:19|20)\d{2}\b)"
    r"[A-Za-z][A-Za-z0-9]*(?=(?:-[A-Za-z0-9]+)*-[A-Za-z0-9]*\d)(?:-[A-Za-z0-9]+)+\b"
)
_FALLBACK_CODE_ENTITY_RE = re.compile(r"\b[A-Z]{2,6}[-\s]?\d{1,5}\b")
_FALLBACK_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![A-Za-z0-9_])"
)


def _extract_numbers_fallback(text: str) -> list[float]:
    stripped = _FALLBACK_ISO_DATE_RE.sub(" ", text or "")
    stripped = _FALLBACK_HYPHEN_CODE_RE.sub(" ", stripped)
    stripped = _FALLBACK_CODE_ENTITY_RE.sub(" ", stripped)
    out: list[float] = []
    for raw in _FALLBACK_NUMBER_RE.findall(stripped):
        with contextlib.suppress(ValueError):
            out.append(float(raw.replace(",", "")))
    return out


def _assert_card_numbers_and_files_faithful(
    cards: list[insights_mod.InsightCard],
    corpus_files: set[str],
) -> None:
    v2_mods = insights_mod._load_v2_modules()
    v2 = v2_mods[0] if v2_mods is not None else None

    for card in cards:
        assert set(card.files) <= corpus_files, f"unexpected files in {card.topic}: {card.files}"
        if v2 is not None:
            _, text_nums = v2._extract_dates_and_numbers(card.text)
        else:
            text_nums = _extract_numbers_fallback(card.text)
        for num in text_nums:
            assert any(abs(num - ref) <= max(0.01, 0.005 * abs(ref)) for ref in card.numbers), (
                f"untraced number {num} in {card.topic}: {card.text}"
            )


def test_flag_off_ingest_identical_to_today(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC 1: With VOICE_AGENT_RAG_INSIGHTS off, ingest output is identical to baseline."""
    ref_date = dt.date.today()
    src = _build_store_domain(tmp_path / "src_off", ref_date)

    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.delenv("VOICE_AGENT_RAG_INSIGHTS", raising=False)
    db_unset = tmp_path / "unset.db"
    rep_unset = ingest_mod.ingest(src, db_unset, workers=0, ocr_run=False)

    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "0")
    db_zero = tmp_path / "zero.db"
    rep_zero = ingest_mod.ingest(src, db_zero, workers=0, ocr_run=False)

    assert rep_unset.chunks == rep_zero.chunks
    assert rep_unset.files_total == rep_zero.files_total
    assert rep_unset.ok == rep_zero.ok

    snap_unset = _snapshot_db(db_unset)
    snap_zero = _snapshot_db(db_zero)
    assert snap_unset == snap_zero
    assert all(rk != insights_mod.INSIGHTS_REL_KEY for _, rk, *_ in snap_zero["chunks"])
    assert all(rk != insights_mod.INSIGHTS_REL_KEY for rk, _ in snap_zero["cards"])
    assert not insights_mod.insights_report_path(db_unset).exists()
    assert not insights_mod.insights_report_path(db_zero).exists()


@pytest.mark.parametrize(
    ("domain_name", "builder", "expected_conflict_vals"),
    [
        (
            "store",
            _build_store_domain,
            ("Carlos Mendoza", "Alice Rivera", "North Mart", "Branch Directory"),
        ),
        (
            "library",
            _build_library_domain,
            ("Elena Cruz", "Marco Reyes", "Central Library Holdings", "Library Directory"),
        ),
        (
            "hr",
            _build_hr_domain,
            ("Nadia Lim", "Victor Tan", "Hq Hr Leave", "Hr Directory"),
        ),
    ],
)
def test_flag_on_three_domains_cards_faithfulness_and_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    domain_name: str,
    builder: Any,
    expected_conflict_vals: tuple[str, ...],
) -> None:
    """AC 2: Flag on produces verified cards, virtual doc, and report across 3 domains."""
    ref_date = dt.date(2026, 12, 4) if domain_name == "store" else dt.date.today()
    src = builder(tmp_path / f"src_{domain_name}", ref_date)
    if domain_name == "library":
        _write_curriculum_md(src)

    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "1")

    db_path = tmp_path / f"{domain_name}.db"
    report = ingest_mod.ingest(src, db_path, workers=0, ocr_run=False)
    assert report.failed == 0

    report_md_path = insights_mod.insights_report_path(db_path)
    assert report_md_path.is_file()
    report_md = report_md_path.read_text(encoding="utf-8")

    conn = sqlite3.connect(str(db_path))
    try:
        real_files = {
            str(r[0])
            for r in conn.execute("SELECT rel_key FROM files WHERE status = 'ok'").fetchall()
        }
        insights_file_row = conn.execute(
            "SELECT kind, n_chunks FROM files WHERE rel_key = ? AND status = 'ok'",
            (insights_mod.INSIGHTS_REL_KEY,),
        ).fetchone()
        v_chunks = conn.execute(
            "SELECT section, text, converter FROM chunk_data WHERE rel_key = ? ORDER BY ord",
            (insights_mod.INSIGHTS_REL_KEY,),
        ).fetchall()
        card_row = conn.execute(
            "SELECT card_text FROM file_cards WHERE rel_key = ?",
            (insights_mod.INSIGHTS_REL_KEY,),
        ).fetchone()
    finally:
        conn.close()

    assert card_row is not None
    # The computed artifact must be a first-class corpus file: readers resolve quote
    # attribution, _file_known, and multifile routing from `files`. Without this row a
    # step-0 answer that quotes the insights document is vetoed as an unknown file.
    assert insights_mod.INSIGHTS_REL_KEY in real_files
    assert insights_file_row is not None
    assert insights_file_row[0] == "md"
    assert insights_file_row[1] == len(v_chunks)
    assert insights_mod.INSIGHTS_CARD_TITLE in card_row[0]
    assert v_chunks
    for sec, txt, conv in v_chunks:
        assert sec.startswith("Corpus insight: ")
        assert txt.startswith("Computed by the system from ")
        assert "(deterministic analysis, not written by a person)." in txt
        assert conv == insights_mod.INSIGHTS_CONVERTER

    cards = insights_mod.build_insights(
        db_path,
        sheet_sql.sheets_db_path(db_path),
        None,
        ref_date.isoformat(),
    )
    topics = [c.topic for c in cards]
    expected_topics = ["profile", "rollups", "expiry", "anomalies", "conflicts", "compare"]
    if domain_name == "library":
        expected_topics.append("graph")
    assert topics == expected_topics

    by_topic = {c.topic: c for c in cards}
    assert "units" in by_topic["expiry"].text
    assert "at cost" in by_topic["expiry"].text
    assert "dates compared as written" in by_topic["expiry"].text
    assert "earlier than" in by_topic["anomalies"].text
    assert "shared" in by_topic["compare"].text

    conf_text = by_topic["conflicts"].text
    for needle in expected_conflict_vals:
        assert needle in conf_text, f"missing {needle!r} in conflicts card: {conf_text}"

    if domain_name == "library":
        graph_card = by_topic["graph"]
        graph_text = graph_card.text
        assert "4 courses" in graph_text and "CS 101" in graph_text
        assert "bottleneck" in graph_text.lower()
        assert "layers" in graph_text.lower()
        assert "aaa_branch_directory.md" not in graph_card.files
        assert "Aaa Branch Directory" not in graph_text
        assert set(graph_card.files) == {
            "curriculum_prereqs.md",
            "curriculum_flowchart.md",
            "org_chart.md",
        }
        allowed_prefixes = {Path(f).stem.replace("_", " ").title() for f in graph_card.files}
        for line in graph_text.splitlines():
            if not line.startswith("- "):
                continue
            prefix = line[2:].split(": ", 1)[0]
            parts = [p.strip() for p in prefix.split(",") if p.strip()]
            assert parts and all(p in allowed_prefixes for p in parts), (
                f"graph line prefix {prefix!r} not in {allowed_prefixes}: {line}"
            )
    else:
        assert "graph" not in by_topic

    for card in cards:
        assert card.title in report_md
        assert card.text in report_md

    _assert_card_numbers_and_files_faithful(cards, real_files)

    # Incremental rebuild removes and rebuilds insight chunks without duplicating them.
    report_inc = ingest_mod.ingest(src, db_path, workers=0, ocr_run=False)
    assert report_inc.chunks == report.chunks
    conn = sqlite3.connect(str(db_path))
    try:
        v_chunks_after = conn.execute(
            "SELECT section, text FROM chunk_data WHERE rel_key = ? ORDER BY ord",
            (insights_mod.INSIGHTS_REL_KEY,),
        ).fetchall()
    finally:
        conn.close()
    assert len(v_chunks_after) == len(v_chunks)


def test_retrieval_top3_for_disagree_and_expiry_queries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC 3: FTS/DbIndex search finds conflict and expiry card chunks in the top 3."""
    ref_date = dt.date(2026, 12, 4)
    src = _build_store_domain(tmp_path / "src_ret", ref_date)

    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "1")
    db_path = tmp_path / "ret.db"
    ingest_mod.ingest(src, db_path, workers=0, ocr_run=False)

    idx = DbIndex(db_path)
    try:
        fcard = idx.file_card(insights_mod.INSIGHTS_REL_KEY)
        assert fcard is not None
        assert fcard["title"] == insights_mod.INSIGHTS_CARD_TITLE

        disagree_hits = idx.search("where do the files disagree", k=3)
        assert disagree_hits
        assert any(
            h["source"] == insights_mod.INSIGHTS_REL_KEY
            and "disagree" in h["section"].lower()
            and "Carlos Mendoza" in h["text"]
            and "Alice Rivera" in h["text"]
            for h in disagree_hits
        ), f"conflicts chunk missing from top 3: {disagree_hits}"

        expiry_hits = idx.search("how much stock expires within 30 days", k=3)
        assert expiry_hits
        assert any(
            h["source"] == insights_mod.INSIGHTS_REL_KEY
            and "expire" in h["section"].lower()
            and "within" in h["text"].lower()
            for h in expiry_hits
        ), f"expiry chunk missing from top 3: {expiry_hits}"
    finally:
        idx.close()


def _make_stub_v2_modules(ref_date: dt.date) -> tuple[Any, Any, Any]:
    """Minimal in-process V2 stub used only when root venv cannot import voice_pipeline."""
    ns = types.SimpleNamespace

    def _fact(**kwargs: Any) -> Any:
        defaults = {
            "kind": "",
            "text": "",
            "numbers": (),
            "entities": (),
            "relevance": 1.0,
            "magnitude": None,
            "role": "",
            "source_file": "",
            "source_label": "",
            "covered_files": (),
        }
        defaults.update(kwargs)
        return ns(**defaults)

    def _prim(**kwargs: Any) -> Any:
        defaults = {
            "primitive": "",
            "table_name": "",
            "file": "",
            "sheet": "",
            "report_date": "",
            "row_count": 0,
            "facts": (),
            "metrics": {},
            "matched_tokens": (),
            "dropped_facts": (),
            "extra_files": (),
        }
        defaults.update(kwargs)
        return ns(**defaults)

    def _catalog(_corpus: Any, _sheets: Any, file_names: list[str] | None = None) -> Any:
        fnames = list(file_names or ()) or ["north_mart_stock.xlsx", "branch_directory.xlsx"]
        tbls = [
            ns(
                file=fname,
                sheet="Inventory",
                table_name=f"tbl_{idx}",
                row_count=6,
                roles=("date", "qty"),
            )
            for idx, fname in enumerate(fnames)
        ]
        return ns(
            tables=tbls,
            file_names=tuple(fnames),
            report_date=ref_date.isoformat(),
        )

    def _render(prims: list[Any], **_kw: Any) -> Any:
        secs = tuple(f"- {f.text}" for r in prims for f in r.facts)
        return ns(sections=secs)

    def _verify(rendered: Any, _prims: list[Any], **_kw: Any) -> Any:
        return ns(sections=rendered.sections)

    v2 = types.SimpleNamespace(
        Fact=_fact,
        PrimitiveResult=_prim,
        corpus_catalog=_catalog,
        display_name=lambda f, _s="": Path(f).stem.replace("_", " ").title(),
        render=_render,
        verify=_verify,
        _compute_render_labels=lambda _prims, question="": ({}, {}),
        _extract_dates_and_numbers=lambda txt: ([], _extract_numbers_fallback(txt)),
        _is_rollup_capable=lambda _t: False,
        table_rollup=lambda *_a, **_kw: _prim(primitive="table_rollup", facts=()),
    )
    dp = types.SimpleNamespace(
        expiry_window_stock=lambda *_a, **_kw: [],
        anomaly_scan=lambda *_a, **_kw: [],
        conflict_scan_pack=lambda *_a, **_kw: [
            _prim(
                primitive="conflict_scan",
                file="north_mart_stock.xlsx",
                facts=(
                    _fact(
                        kind="conflict_scan",
                        text="Conflict on Branch Manager: North Mart vs Branch Directory",
                        source_file="north_mart_stock.xlsx",
                        covered_files=("north_mart_stock.xlsx", "branch_directory.xlsx"),
                    ),
                ),
            )
        ],
    )
    return v2, types.SimpleNamespace(), dp


def test_primitive_failure_wall_clock_budget_and_missing_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC 4: Raising primitive skips with log; budget cap stops further cards; missing pipeline."""
    ref_date = dt.date(2026, 12, 4)
    src = _build_store_domain(tmp_path / "src_fail", ref_date)

    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "1")

    mods = insights_mod._load_v2_modules()
    in_process_real = mods is not None
    if mods is None:
        mods = _make_stub_v2_modules(ref_date)
        monkeypatch.setattr(insights_mod, "_load_v2_modules", lambda: mods)
    v2, _dc, dp = mods

    # 1. Primitive exception is logged and skipped without failing ingest.
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("synthetic expiry boom")

    monkeypatch.setattr(dp, "expiry_window_stock", _boom)
    caplog.set_level(logging.WARNING, logger="voice_agent.rag.insights")

    db_fail = tmp_path / "fail.db"
    rep_fail = ingest_mod.ingest(src, db_fail, workers=0, ocr_run=False)
    assert rep_fail.ok == 3
    err_out = capsys.readouterr().err
    assert "expiry skipped after error" in caplog.text or "expiry skipped after error" in err_out

    conn = sqlite3.connect(str(db_fail))
    try:
        secs = [
            str(r[0])
            for r in conn.execute(
                "SELECT section FROM chunk_data WHERE rel_key = ? ORDER BY ord",
                (insights_mod.INSIGHTS_REL_KEY,),
            ).fetchall()
        ]
    finally:
        conn.close()
    assert any("profile" in s.lower() for s in secs)
    assert any("conflicts" in s.lower() for s in secs)
    assert all("expiry windows" not in s.lower() for s in secs)

    # 2. Wall-clock budget cap stops further cards.
    monkeypatch.undo()
    if not in_process_real:
        monkeypatch.setattr(insights_mod, "_load_v2_modules", lambda: mods)
    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS_BUDGET_S", "0.05")

    def _slow_rollup(*_args: Any, **_kwargs: Any) -> Any:
        time.sleep(0.08)
        return v2.PrimitiveResult(
            primitive="table_rollup",
            table_name="stub",
            file="north_mart_stock.xlsx",
            sheet="Inventory",
            report_date=ref_date.isoformat(),
            row_count=6,
            facts=(),
        )

    monkeypatch.setattr(v2, "table_rollup", _slow_rollup)
    caplog.clear()
    cards_budget = insights_mod.build_insights(
        db_fail,
        sheet_sql.sheets_db_path(db_fail),
        None,
        ref_date.isoformat(),
    )
    assert [c.topic for c in cards_budget] == ["profile"]
    assert "wall-clock budget" in caplog.text or "wall-clock budget" in capsys.readouterr().err

    # 3. Missing voice_pipeline package skips cleanly with a clear log line.
    monkeypatch.undo()
    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "1")
    monkeypatch.setitem(sys.modules, "voice_pipeline", None)
    caplog.clear()
    db_nopipe = tmp_path / "nopipe.db"
    rep_nopipe = ingest_mod.ingest(src, db_nopipe, workers=0, ocr_run=False)
    assert rep_nopipe.ok == 3
    assert "not importable" in caplog.text or "not importable" in capsys.readouterr().err


def test_subprocess_worker_path_with_faked_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Subprocess fallback builds cards via worker command and cleans up temp JSON."""
    ref_date = dt.date(2026, 12, 4)
    src = _build_store_domain(tmp_path / "src_sub", ref_date)

    sample_cmd = insights_mod._worker_command("a.db", "b.sheets.db", "out.json", "2026-12-04", "60")
    assert sample_cmd[1:3] == ["-I", "-c"]
    assert sample_cmd[4:] == ["a.db", "b.sheets.db", "out.json", "2026-12-04", "60"]

    seen_calls: list[dict[str, str]] = []
    fake_worker_script = (
        "import json, pathlib, sys; "
        "out = pathlib.Path(sys.argv[3]); "
        "payload = {'report_date': sys.argv[4] or '2026-12-04', 'cards': ["
        "{'topic': 'profile', 'title': 'Worker profile', "
        "'text': '- North Mart Stock: 6 rows', "
        "'files': ['north_mart_stock.xlsx'], 'numbers': [6.0]}"
        "]}; "
        "out.write_text(json.dumps(payload), encoding='utf-8')"
    )

    def _fake_worker_cmd(
        corpus_db: str,
        sheets_db: str,
        out_json_path: str,
        report_date: str,
        budget_s: str,
    ) -> list[str]:
        seen_calls.append(
            {
                "corpus_db": corpus_db,
                "sheets_db": sheets_db,
                "out_json_path": out_json_path,
                "report_date": report_date,
                "budget_s": budget_s,
            }
        )
        return [
            sys.executable,
            "-c",
            fake_worker_script,
            corpus_db,
            sheets_db,
            out_json_path,
            report_date,
            budget_s,
        ]

    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "1")
    monkeypatch.setattr(insights_mod, "_load_v2_modules", lambda: None)
    monkeypatch.setattr(insights_mod, "_worker_command", _fake_worker_cmd)

    db_path = tmp_path / "sub.db"
    report = ingest_mod.ingest(src, db_path, workers=0, ocr_run=False)
    assert report.ok == 3
    assert report.failed == 0
    assert len(seen_calls) == 1
    assert not Path(seen_calls[0]["out_json_path"]).exists()

    report_md = insights_mod.insights_report_path(db_path).read_text(encoding="utf-8")
    assert "Worker profile" in report_md
    assert "North Mart Stock: 6 rows" in report_md

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT section, text FROM chunk_data WHERE rel_key = ? ORDER BY ord",
            (insights_mod.INSIGHTS_REL_KEY,),
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0][0] == "Corpus insight: Worker profile"
    assert "North Mart Stock: 6 rows" in rows[0][1]


def test_subprocess_worker_timeout_skips_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Worker timeout logs one warning line, cleans temp file, and never fails ingest."""
    ref_date = dt.date(2026, 12, 4)
    src = _build_store_domain(tmp_path / "src_timeout", ref_date)

    seen_out: list[Path] = []

    def _slow_worker_cmd(
        _corpus_db: str,
        _sheets_db: str,
        out_json_path: str,
        _report_date: str,
        _budget_s: str,
    ) -> list[str]:
        seen_out.append(Path(out_json_path))
        return [sys.executable, "-c", "import time; time.sleep(5.0)"]

    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_INSIGHTS_BUDGET_S", "0.05")
    monkeypatch.setattr(insights_mod, "WORKER_TIMEOUT_GRACE_S", 0.05)
    monkeypatch.setattr(insights_mod, "_load_v2_modules", lambda: None)
    monkeypatch.setattr(insights_mod, "_worker_command", _slow_worker_cmd)
    caplog.set_level(logging.WARNING, logger="voice_agent.rag.insights")

    db_path = tmp_path / "timeout.db"
    report = ingest_mod.ingest(src, db_path, workers=0, ocr_run=False)
    assert report.ok == 3
    assert report.failed == 0
    assert seen_out and not seen_out[0].exists()
    assert not insights_mod.insights_report_path(db_path).exists()
    err_out = capsys.readouterr().err
    assert "timed out" in caplog.text or "timed out" in err_out

    conn = sqlite3.connect(str(db_path))
    try:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM chunk_data WHERE rel_key = ?",
            (insights_mod.INSIGHTS_REL_KEY,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert cnt == 0


def test_insights_and_ingest_contain_no_dataset_names() -> None:
    """Generic-only guard: insights.py and ingest.py carry zero real-corpus names."""
    forbidden = (
        "7-" + "eleven",
        "7_" + "11",
        "migh" + "ty",
        "san " + "juan",
        "nes" + "tle",
        "ai " + "301",
    )
    for rel in ("src/voice_agent/rag/insights.py", "src/voice_agent/rag/ingest.py"):
        src_text = (REPO_ROOT / rel).read_text(encoding="utf-8").casefold()
        for term in forbidden:
            assert term not in src_text, f"dataset term {term!r} found in {rel}"
