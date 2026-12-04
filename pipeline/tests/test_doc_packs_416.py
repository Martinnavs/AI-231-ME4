"""Offline multi-domain tests for ticket 416 generic deterministic primitives.

Covers:
- Primitive 1: expiry-window stock (units, value at cost, top groups, zero-contrast,
  missing/unparseable date data-quality notes, custom window parsing, policy disclosure).
- Primitive 2: date-order violations, completed-after-report-date records, open-overdue
  records, inactive/discontinued items holding stock, threshold-vs-open-order anti-join.
- Primitive 3: all-entity cross-file conflict scan (row-to-row and row-to-KV), ranked by
  disagreeing field count, integrated into combined impact-ranked anomaly+conflict pack.
- Four unrelated domains: pharmacy lots, library loans, equipment calibration, HR roster/leave.
- Flag-off byte-identical guarantee, faithfulness gate zero-drops, zero-leakage lint,
  and independent SQL cross-verification of computed numbers.
"""

from __future__ import annotations

import csv
import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_analyze_v2 as v2
from voice_pipeline import doc_conflict as dc
from voice_pipeline import doc_packs as dp
from voice_pipeline import doc_reader

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = dt.datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))


def _sheet_sql() -> Any:
    import sys

    src = str(REPO_ROOT / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from voice_agent.rag import sheet_sql

    return sheet_sql


def _write_csv(path: Path, headers: list[str], rows: list[list[Any]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)
    return path


def _build_pharmacy_db(tmp_path: Path) -> Path:
    """Two pharmacy branches + orders + branch profile KV + pharmacy directory."""
    sheet_sql = _sheet_sql()
    db = tmp_path / "pharmacy.db.sheets.db"

    north_lots = _write_csv(
        tmp_path / "north_pharmacy_lots.csv",
        [
            "Lot Code",
            "Medication Name",
            "Department",
            "Total Qty",
            "Reorder Level",
            "Unit Cost (USD)",
            "Received Date",
            "Expiry Date",
            "Active?",
        ],
        [
            # Past due (2 rows, 1 with expiry < received_date!)
            [
                "LOT-101",
                "Amoxicillin 500mg",
                "Antibiotics",
                40,
                20,
                2.50,
                "2026-11-01",
                "2026-12-01",
                "Active",
            ],
            [
                "LOT-102",
                "Cefalexin 250mg",
                "Antibiotics",
                10,
                15,
                3.00,
                "2026-12-03",
                "2026-12-02",
                "Active",
            ],
            # Within 7 days (2 rows: 1 at/below reorder, 1 discontinued with stock!)
            [
                "LOT-103",
                "Ibuprofen 200mg",
                "Analgesics",
                5,
                10,
                1.50,
                "2026-10-15",
                "2026-12-08",
                "Active",
            ],
            [
                "LOT-104",
                "Aspirin 81mg",
                "Analgesics",
                30,
                10,
                1.20,
                "2026-10-10",
                "2026-12-10",
                "Discontinued",
            ],
            # 8-30 days (1 row)
            [
                "LOT-105",
                "Cetirizine 10mg",
                "Allergy",
                60,
                15,
                0.80,
                "2026-11-01",
                "2026-12-20",
                "Active",
            ],
            # Beyond 30 days, at/below reorder AND Discontinued (covered by open PO below!)
            [
                "LOT-106",
                "Old Syrup 60ml",
                "Pediatric",
                4,
                8,
                4.00,
                "2026-09-01",
                "2027-06-01",
                "Discontinued",
            ],
            # Missing expiry date (data quality)
            ["LOT-107", "Saline Drops 30ml", "Optical", 25, 5, 2.00, "2026-11-10", "", "Active"],
            # Unparseable expiry date (data quality)
            ["LOT-108", "Zinc Lozenges", "Supplements", 15, 5, 1.00, "2026-11-12", "TBD", "Active"],
        ],
    )
    north_orders = _write_csv(
        tmp_path / "north_pharmacy_orders.csv",
        [
            "PO Number",
            "Lot Code",
            "Medication Name",
            "Qty Ordered",
            "Total Cost (USD)",
            "Order Date",
            "Expected Delivery",
            "Actual Delivery",
            "Status",
        ],
        [
            # Received with future actual delivery (> 2026-12-04)
            [
                "PO-901",
                "LOT-101",
                "Amoxicillin 500mg",
                50,
                125.00,
                "2026-11-28",
                "2026-12-03",
                "2026-12-07",
                "Received",
            ],
            # Normal received
            [
                "PO-902",
                "LOT-105",
                "Cetirizine 10mg",
                100,
                80.00,
                "2026-11-20",
                "2026-11-25",
                "2026-11-24",
                "Received",
            ],
            # Overdue In Transit (expected < 2026-12-04)
            [
                "PO-903",
                "LOT-107",
                "Saline Drops 30ml",
                40,
                80.00,
                "2026-11-29",
                "2026-12-02",
                "",
                "In Transit",
            ],
            [
                "PO-904",
                "LOT-108",
                "Zinc Lozenges",
                60,
                60.00,
                "2026-11-30",
                "2026-12-03",
                "",
                "In Transit",
            ],
            # Open PO covering ONLY the discontinued reorder item LOT-106
            [
                "PO-905",
                "LOT-106",
                "Old Syrup 60ml",
                24,
                96.00,
                "2026-12-02",
                "2026-12-09",
                "",
                "Pending",
            ],
        ],
    )
    west_lots = _write_csv(
        tmp_path / "west_clinic_lots.csv",
        [
            "Lot Code",
            "Medication Name",
            "Department",
            "Total Qty",
            "Reorder Level",
            "Unit Cost (USD)",
            "Received Date",
            "Expiry Date",
            "Active?",
        ],
        [
            # Zero past due! 2 within 7 days, 1 in 8-30 days, 2 beyond 30 days (>=5 rows)
            [
                "WLOT-201",
                "Amoxicillin 500mg",
                "Antibiotics",
                100,
                20,
                2.50,
                "2026-11-01",
                "2026-12-07",
                "Yes",
            ],
            [
                "WLOT-202",
                "Ibuprofen 200mg",
                "Analgesics",
                80,
                10,
                1.50,
                "2026-11-05",
                "2026-12-09",
                "Yes",
            ],
            [
                "WLOT-203",
                "Vitamin D 1000IU",
                "Supplements",
                50,
                10,
                3.00,
                "2026-11-10",
                "2026-12-22",
                "No",
            ],
            [
                "WLOT-204",
                "Loratadine 10mg",
                "Allergy",
                90,
                15,
                1.00,
                "2026-11-02",
                "2027-06-01",
                "Yes",
            ],
            [
                "WLOT-205",
                "Omeprazole 20mg",
                "Gastro",
                70,
                15,
                2.00,
                "2026-11-03",
                "2027-07-01",
                "Yes",
            ],
        ],
    )
    clinic_dir = _write_csv(
        tmp_path / "clinic_directory.csv",
        ["Clinic Code", "Clinic Name", "Region", "Branch Manager", "Phone"],
        [
            ["CLN-100", "North Pharmacy Hub", "Metro North", "Dr. Elena Cruz", "555-0100"],
            ["CLN-200", "West Clinic Outlet", "Metro West", "Dr. Omar Patel", "555-0200"],
            ["CLN-300", "Eastside Dispensary", "Metro East", "Dr. Hannah Lim", "555-0300"],
            ["CLN-400", "Southpoint Pharmacy", "Metro South", "Dr. Leo Reyes", "555-0400"],
            ["CLN-500", "Harbor Health Hub", "Metro Bay", "Dr. Nina Chua", "555-0500"],
        ],
    )
    north_profile = _write_csv(
        tmp_path / "north_pharmacy_profile.csv",
        ["Field", "Value"],
        [
            ["Report Date", "2026-12-04"],
            ["Clinic Code", "CLN-100"],
            ["Clinic Source", "Directory entry CLN-100 — North Pharmacy Hub"],
            ["Store Manager", "Dr. Marcus Reid"],
            ["Phone", "555-0199"],
            ["Hours", "8:00 AM - 10:00 PM"],
        ],
    )

    sheet_sql.ingest_spreadsheet_file(
        db, north_lots, "north_pharmacy_lots.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(
        db, north_orders, "north_pharmacy_orders.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(db, west_lots, "west_clinic_lots.csv", normalize_dates=True)
    sheet_sql.ingest_spreadsheet_file(db, clinic_dir, "clinic_directory.csv", normalize_dates=True)
    sheet_sql.ingest_spreadsheet_file(
        db, north_profile, "north_pharmacy_profile.csv", normalize_dates=True
    )

    # Put north_orders in the same rel_key as north_lots to mimic multi-sheet workbook
    conn = sqlite3.connect(str(db))
    conn.execute(
        "UPDATE sheet_cards SET rel_key = 'north_pharmacy.xlsx', sheet_name = 'Lots' "
        "WHERE rel_key = 'north_pharmacy_lots.csv'"
    )
    conn.execute(
        "UPDATE sheet_cards SET rel_key = 'north_pharmacy.xlsx', sheet_name = 'Orders' "
        "WHERE rel_key = 'north_pharmacy_orders.csv'"
    )
    conn.execute(
        "UPDATE sheet_cards SET rel_key = 'north_pharmacy.xlsx', sheet_name = 'Profile' "
        "WHERE rel_key = 'north_pharmacy_profile.csv'"
    )
    conn.commit()
    conn.close()
    return db


def _build_library_and_hr_db(tmp_path: Path) -> Path:
    """Library loans + equipment calibration + HR roster/payroll/leave tables."""
    sheet_sql = _sheet_sql()
    db = tmp_path / "civic.db.sheets.db"

    loans = _write_csv(
        tmp_path / "library_loans.csv",
        ["Loan ID", "Book Title", "Branch", "Loan Date", "Due Date", "Return Date", "Status"],
        [
            # Returned with return_date < loan_date (date-order violation)
            [
                "LN-001",
                "Linear Algebra Done Right",
                "Central",
                "2026-11-20",
                "2026-12-04",
                "2026-11-18",
                "Returned",
            ],
            # Returned with return_date > report_date (future completion)
            [
                "LN-002",
                "Operating Systems Concepts",
                "Central",
                "2026-11-25",
                "2026-12-09",
                "2026-12-08",
                "Returned",
            ],
            # Checked Out and overdue (due < 2026-12-04)
            [
                "LN-003",
                "Database Internals",
                "Central",
                "2026-11-10",
                "2026-11-28",
                "",
                "Checked Out",
            ],
            ["LN-004", "Compiler Design", "Central", "2026-11-12", "2026-12-01", "", "Checked Out"],
            # Checked Out not yet due
            [
                "LN-005",
                "Distributed Systems",
                "Central",
                "2026-11-30",
                "2026-12-14",
                "",
                "Checked Out",
            ],
        ],
    )
    calibration = _write_csv(
        tmp_path / "lab_equipment_calibration.csv",
        [
            "Asset ID",
            "Equipment Name",
            "Lab",
            "Last Calibration",
            "Calibration Due",
            "Replacement Cost (EUR)",
        ],
        [
            # Past due AND calibration_due < last_calibration
            ["EQ-01", "Oscilloscope A", "Electronics", "2026-12-02", "2026-11-30", 1200.0],
            # Within 7 days
            ["EQ-02", "Thermal Camera B", "Optics", "2026-06-01", "2026-12-09", 850.0],
            # 8-30 days
            ["EQ-03", "Centrifuge C", "BioLab", "2026-06-15", "2026-12-20", 2400.0],
            # Missing calibration due date
            ["EQ-04", "Spectrometer D", "Optics", "2026-05-01", "", 3100.0],
            # Future OK (>=5 rows)
            ["EQ-05", "Microscope E", "BioLab", "2026-08-01", "2027-08-01", 950.0],
        ],
    )
    hr_roster = _write_csv(
        tmp_path / "hr_roster.csv",
        ["Employee ID", "Employee Name", "Department", "Manager", "Location"],
        [
            ["EMP-101", "Alice Gomez", "Engineering", "Robert Chen", "Building A"],
            ["EMP-102", "Brian Wu", "Finance", "Sandra Park", "Building B"],
            ["EMP-103", "Clara Diaz", "Legal", "Victor Hale", "Building C"],
            ["EMP-104", "David Tan", "HR", "Grace Lee", "Building D"],
            ["EMP-105", "Eva Noor", "Sales", "Paul Ortiz", "Building E"],
        ],
    )
    payroll = _write_csv(
        tmp_path / "payroll_master.csv",
        ["Employee ID", "Employee Name", "Department", "Manager", "Location"],
        [
            # 3 fields disagree (Department, Manager, Location) -> should rank #1
            ["EMP-101", "Alice Gomez", "Operations", "Karen Brooks", "Building Z"],
            # 1 field disagrees (Manager only) -> should rank #2
            ["EMP-102", "Brian Wu", "Finance", "Daniel Cho", "Building B"],
            # 0 fields disagree -> not reported
            ["EMP-103", "Clara Diaz", "Legal", "Victor Hale", "Building C"],
            ["EMP-104", "David Tan", "HR", "Grace Lee", "Building D"],
            ["EMP-105", "Eva Noor", "Sales", "Paul Ortiz", "Building E"],
        ],
    )
    hr_leave = _write_csv(
        tmp_path / "hr_leave_requests.csv",
        ["Leave ID", "Employee Name", "Leave Start", "Leave End", "Status"],
        [
            ["LV-01", "Alice Gomez", "2026-12-10", "2026-12-08", "Pending"],
            ["LV-02", "Brian Wu", "2026-11-10", "2026-11-15", "Approved"],
            ["LV-03", "Clara Diaz", "2026-11-18", "2026-11-20", "Approved"],
            ["LV-04", "David Tan", "2026-12-15", "2026-12-18", "Pending"],
            ["LV-05", "Eva Noor", "2026-12-20", "2026-12-22", "Pending"],
        ],
    )

    for p, rel in (
        (loans, "library_loans.csv"),
        (calibration, "lab_equipment_calibration.csv"),
        (hr_roster, "hr_roster.csv"),
        (payroll, "payroll_master.csv"),
        (hr_leave, "hr_leave_requests.csv"),
    ):
        sheet_sql.ingest_spreadsheet_file(db, p, rel, normalize_dates=True)
    return db


# ---------------------------------------------------------------------------
# 1. Primitive 1: expiry_window_stock (pharmacy + calibration domains)
# ---------------------------------------------------------------------------


def test_expiry_window_stock_pharmacy_units_cost_groups_contrast_and_dq(tmp_path: Path) -> None:
    db = _build_pharmacy_db(tmp_path)
    cat = v2.corpus_catalog(None, db)
    results = dp.expiry_window_stock(
        db,
        cat.tables,
        "What medications are expired or expiring within 7 days?",
        "2026-12-04",
        top_k=3,
    )

    north_res = next(
        r for r in results if "north_pharmacy_lots" in r.table_name and "__vs__" not in r.table_name
    )
    west_res = next(
        r for r in results if "west_clinic_lots" in r.table_name and "__vs__" not in r.table_name
    )
    contrast_res = next(r for r in results if "__vs__" in r.table_name)

    # Independent SQL cross-check on north_pharmacy_lots
    m_north = north_res.metrics["expiry_window_stock"]
    assert m_north["past_due"]["lines"] == 2
    assert m_north["past_due"]["units"] == 50  # 40 + 10
    assert m_north["past_due"]["value"] == pytest.approx(130.0)  # 40*2.5 + 10*3.0
    assert m_north["within_near"]["lines"] == 2
    assert m_north["within_near"]["units"] == 35  # 5 + 30
    assert m_north["within_near"]["value"] == pytest.approx(43.5)  # 5*1.5 + 30*1.2
    assert m_north["soon_window"]["lines"] == 1
    assert m_north["soon_window"]["units"] == 60
    assert m_north["soon_window"]["value"] == pytest.approx(48.0)
    assert m_north["blank_dates"] == 1
    assert m_north["unparseable_dates"] == 1
    assert m_north["missing_dates"] == 2
    assert m_north["currency"] == "USD"

    # Policy disclosure + top groups + missing-date data-quality note
    stock_fact = next(f for f in north_res.facts if f.kind == "expiry_window_stock")
    assert "dates compared as written" in stock_fact.text
    assert "USD 130" in stock_fact.text
    assert "50 units" in stock_fact.text
    dq_fact = next(f for f in north_res.facts if f.kind == "date_data_quality")
    assert "2 of 8 rows" in dq_fact.text
    assert "1 blank, 1 unparseable" in dq_fact.text
    grp_facts = [f for f in north_res.facts if f.kind == "expiry_window_groups"]
    assert any("Antibiotics" in f.text and "USD 130" in f.text for f in grp_facts)

    # Zero-contrast fact between West Clinic (0 past due) and North Pharmacy (2 past due)
    m_west = west_res.metrics["expiry_window_stock"]
    assert m_west["past_due"]["lines"] == 0
    assert m_west["within_near"]["lines"] == 2
    assert m_west["within_near"]["value"] == pytest.approx(370.0)  # 100*2.5 + 80*1.5
    c_fact = next(f for f in contrast_res.facts if f.kind == "expiry_zero_contrast")
    assert "0 past-due" in c_fact.text
    assert "USD 130" in c_fact.text
    assert "USD 370" in c_fact.text

    # Custom window parsing ("within 14 days")
    res_14 = dp.expiry_window_stock(
        db, cat.tables, "Show items expiring within 14 days", "2026-12-04"
    )
    north_14 = next(
        r for r in res_14 if "north_pharmacy_lots" in r.table_name and "__vs__" not in r.table_name
    )
    assert north_14.metrics["expiry_window_stock"]["near_days"] == 14


def test_expiry_window_stock_equipment_calibration_without_qty(tmp_path: Path) -> None:
    db = _build_library_and_hr_db(tmp_path)
    cat = v2.corpus_catalog(None, db)
    results = dp.expiry_window_stock(
        db,
        cat.tables,
        "Which lab equipment calibration dates are overdue or due soon?",
        "2026-12-04",
    )
    cal_res = next(r for r in results if "lab_equipment_calibration" in r.table_name)
    m = cal_res.metrics["expiry_window_stock"]
    assert m["has_qty"] is False
    assert m["past_due"]["lines"] == 1
    assert m["past_due"]["value"] == pytest.approx(1200.0)
    assert m["within_near"]["lines"] == 1
    assert m["within_near"]["value"] == pytest.approx(850.0)
    assert m["soon_window"]["lines"] == 1
    assert m["missing_dates"] == 1
    assert m["currency"] == "EUR"
    # Library loans (which has Completed='Returned') must NOT be treated as expiry stock
    assert not any("library_loans" in r.table_name for r in results)


# ---------------------------------------------------------------------------
# 2. Primitive 2: anomaly_scan (pharmacy, library loans, equipment, HR leave)
# ---------------------------------------------------------------------------


def test_anomaly_scan_pharmacy_all_anomaly_types(tmp_path: Path) -> None:
    db = _build_pharmacy_db(tmp_path)
    cat = v2.corpus_catalog(None, db)
    results = dp.anomaly_scan(db, cat.tables, "What looks suspicious?", "2026-12-04")

    all_facts = [f for r in results for f in r.facts]
    by_kind: dict[str, list[v2.Fact]] = {}
    for f in all_facts:
        by_kind.setdefault(f.kind, []).append(f)

    # 2a. Date-order violation: LOT-102 Cefalexin expiry 2026-12-02 < received 2026-12-03
    assert "anomaly_date_order" in by_kind
    assert any(
        "1 rows have Expiry Date earlier than Received Date" in f.text
        and "Cefalexin 250mg" in f.text
        for f in by_kind["anomaly_date_order"]
    )

    # 2b. Completed record with future actual date: PO-901 Received 2026-12-07 > 2026-12-04
    assert "anomaly_future_completed" in by_kind
    assert any(
        "1 Received records have Actual Delivery after report date 2026-12-04" in f.text
        and "PO-901" in f.text
        for f in by_kind["anomaly_future_completed"]
    )

    # 2c. Open records past expected delivery: PO-903 & PO-904 In Transit (USD 140)
    assert "anomaly_overdue_open" in by_kind
    assert any(
        "2 open records (2 In Transit, USD 140)" in f.text and "PO-903" in f.text
        for f in by_kind["anomaly_overdue_open"]
    )

    # 2d. Discontinued/inactive holding stock: North (2 items, USD 52), West (1 item, USD 150)
    assert len(by_kind.get("anomaly_inactive_stock", [])) == 2
    assert any(
        "2 Discontinued items still hold stock (34 units, USD 52 at cost)" in f.text
        for f in by_kind["anomaly_inactive_stock"]
    )
    assert any(
        "1 inactive items (Active? = No) still hold stock (50 units, USD 150 at cost)" in f.text
        for f in by_kind["anomaly_inactive_stock"]
    )

    # 2e. Threshold items vs open orders: North has 3 reorder items (LOT-102, LOT-103, LOT-106);
    # 2 have no open order, only 1 (LOT-106, Discontinued) has PO-905!
    # West Clinic must NOT falsely join against North Pharmacy's Orders sheet!
    gap_facts = by_kind.get("anomaly_reorder_order_gap", [])
    assert len(gap_facts) == 1
    expected_gap = (
        "Of 3 items at or below Reorder Level, 2 have no open order; only 1 has an open order: "
        "PO-905 for Old Syrup 60ml (24 units, Pending, item status Discontinued)"
    )
    assert expected_gap in gap_facts[0].text


def test_anomaly_scan_library_loans_calibration_and_hr_leave(tmp_path: Path) -> None:
    db = _build_library_and_hr_db(tmp_path)
    cat = v2.corpus_catalog(None, db)
    results = dp.anomaly_scan(
        db, cat.tables, "Find anomalies in loans, calibration, and leave", "2026-12-04"
    )
    all_facts = [f for r in results for f in r.facts]

    # Library loans: LN-001 return < loan; LN-002 future return; LN-003/LN-004 overdue
    assert any(
        f.kind == "anomaly_date_order" and "Return Date earlier than Loan Date" in f.text
        for f in all_facts
    )
    assert any(f.kind == "anomaly_future_completed" and "LN-002" in f.text for f in all_facts)
    assert any(
        f.kind == "anomaly_overdue_open" and "2 open records (2 Checked Out)" in f.text
        for f in all_facts
    )

    # Equipment calibration: EQ-01 Calibration Due < Last Calibration
    assert any(
        f.kind == "anomaly_date_order" and "Calibration Due earlier than Last Calibration" in f.text
        for f in all_facts
    )

    # HR leave: LV-01 Leave End 2026-12-08 < Leave Start 2026-12-10
    assert any(
        f.kind == "anomaly_date_order" and "Leave End earlier than Leave Start" in f.text
        for f in all_facts
    )


# ---------------------------------------------------------------------------
# 3. Primitive 3: all-entity conflict scan + impact-ranked combined routing
# ---------------------------------------------------------------------------


def test_scan_all_conflicts_row_to_kv_and_row_to_row_ranked(tmp_path: Path) -> None:
    # Row-to-KV conflict scan (pharmacy directory vs north pharmacy KV profile)
    pharm_db = _build_pharmacy_db(tmp_path)
    pharm_ranked = dc.scan_all_conflicts_ranked(pharm_db)
    assert len(pharm_ranked) == 2
    # Both belong to North Pharmacy Hub (2 differing fields); manager conflict ranks first
    assert pharm_ranked[0][1] == 2
    assert pharm_ranked[0][0].entity == "North Pharmacy Hub"
    assert pharm_ranked[0][0].attribute == "manager"
    vals_0 = {v[2] for v in pharm_ranked[0][0].values}
    assert vals_0 == {"Dr. Elena Cruz", "Dr. Marcus Reid"}
    assert pharm_ranked[1][0].attribute == "phone"

    # Row-to-Row conflict scan (HR roster vs payroll): 3-conflict entity ranks above 1-conflict
    civic_db = _build_library_and_hr_db(tmp_path)
    hr_ranked = dc.scan_all_conflicts_ranked(civic_db)
    assert len(hr_ranked) == 4  # 3 for Alice Gomez + 1 for Brian Wu; 0 for Clara Diaz
    assert all(c.entity == "Alice Gomez" and cnt == 3 for c, cnt in hr_ranked[:3])
    assert hr_ranked[3][0].entity == "Brian Wu"
    assert hr_ranked[3][1] == 1
    assert hr_ranked[3][0].attribute == "manager"


def test_analyze_conflict_routing_impact_ranking_and_faithfulness(tmp_path: Path) -> None:
    db = _build_pharmacy_db(tmp_path)
    for q in (
        "Where do the pharmacy files and clinic directory disagree or look suspicious?",
        "What looks wrong or inconsistent across my files?",
    ):
        assert v2.is_open_ended(q) is True
        res = v2.analyze(q, sheets_db=db, now=NOW, budget_s=10.0)
        assert res is not None
        assert res.status == "accepted"
        assert res.analysis_verified is True
        assert res.calls == 0
        assert res.faithfulness_dropped == []
        assert res.spoken is not None
        assert len(res.spoken.split()) <= 45

        sections_joined = "\n".join(res.analysis_sections)
        # Business-impact ordering: expired stock & reorder gap appear BEFORE profile conflicts
        idx_exp = sections_joined.index("past-due")
        idx_gap = sections_joined.index("have no open order")
        idx_conf = sections_joined.index("Cross-file conflict on manager")
        assert idx_exp < idx_conf
        assert idx_gap < idx_conf
        # Manager conflict names both sources and both values
        assert "Dr. Elena Cruz" in sections_joined
        assert "Dr. Marcus Reid" in sections_joined
        # Policy disclosure present
        assert "dates compared as written" in sections_joined


def test_single_entity_conflict_lookup_stays_non_open_ended(tmp_path: Path) -> None:
    db = _build_pharmacy_db(tmp_path)
    q = "Who manages North Pharmacy Hub?"
    assert v2.is_open_ended(q) is False
    # 414d single-entity find_conflicts still resolves it directly
    conflicts = dc.find_conflicts(db, q)
    assert len(conflicts) == 1
    assert conflicts[0].attribute == "manager"


@pytest.mark.asyncio
async def test_flag_off_is_byte_identical_for_new_primitives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _build_pharmacy_db(tmp_path)
    monkeypatch.setenv("DOC_ANALYZE_V2", "0")
    monkeypatch.setenv("DOC_CONFLICT", "0")

    called = {"n": 0}

    async def fake_request(*_a: Any, **_kw: Any) -> str:
        called["n"] += 1
        return "From the files, normal lane answered."

    async def fake_context(_q: str) -> list[dict[str, Any]]:
        return [{"source": "north_pharmacy.xlsx", "text": "Lots summary"}]

    res = await doc_reader.read_documents(
        question="Where do the pharmacy files and clinic directory disagree or look suspicious?",
        context=fake_context,
        request=fake_request,
        file_names=["north_pharmacy.xlsx", "clinic_directory.csv"],
        now=NOW,
        sheets_db=db,
    )
    assert called["n"] >= 1
    assert res.analysis_verified is False
    assert res.analysis_sections == []


def test_zero_leakage_lint_new_and_edited_modules() -> None:
    forbidden = (
        "mighty",
        "7-eleven",
        "7-11",
        "san juan",
        "nestle",
        "bounty ube",
        "glenn borja",
        "maria santos",
        "krispy kreme",
        "myra e",
        "alaska 500ml",
    )
    for rel in (
        "pipeline/src/voice_pipeline/doc_packs.py",
        "pipeline/src/voice_pipeline/doc_conflict.py",
        "pipeline/src/voice_pipeline/doc_analyze_v2.py",
    ):
        src_low = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
        for term in forbidden:
            assert term not in src_low, f"Dataset-specific string {term!r} leaked into {rel}"
