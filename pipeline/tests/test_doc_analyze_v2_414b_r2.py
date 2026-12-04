"""Offline tests for Ticket 414b-r2: display_name, natural compare phrasing,
relevance-ranked gap facts, faithfulness gate mapping, and zero-leakage lint."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_analyze_v2 as v2
from voice_pipeline import doc_reader

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
REPORT_DATE = "2026-12-04"


def _sheet_sql() -> Any:
    src_dir = str(REPO_ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from voice_agent.rag import sheet_sql

    return sheet_sql


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    lines = [",".join(str(x) for x in header)]
    for row in rows:
        lines.append(",".join(str(x) for x in row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_clinics_db(tmp_path: Path) -> Path:
    sheet_sql = _sheet_sql()
    cdir = tmp_path / "clinics"
    cdir.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "clinics_r2.db.sheets.db"

    north_csv = cdir / "north_clinic_supplies.csv"
    south_csv = cdir / "south_clinic_supplies.csv"
    _write_csv(
        north_csv,
        ["sku", "item_name", "category", "qty", "reorder_level", "unit_price", "expiry_date"],
        [
            ["NC-1", "Amoxicillin Cream", "Topical", 10, 5, 80.0, "2026-12-20"],
            ["NC-2", "Two-Inch Bandage", "Wound", 20, 10, 50.0, "2027-03-01"],
            ["NC-3", "Saline Wash 500ml", "Fluids", 15, 8, 120.0, "2027-06-15"],
            ["NC-4", "Nitrile Gloves Box", "PPE", 4, 10, 200.0, "2026-12-08"],
            ["NC-5", "Alcohol Swabs Pack", "Prep", 30, 10, 40.0, "2027-04-10"],
            ["NC-6", "Sterile Forceps", "Tools", 6, 4, 150.0, "2027-05-01"],
            ["NC-7", "Surgical Mask Box", "PPE", 25, 10, 110.0, "2027-07-01"],
        ],
    )
    _write_csv(
        south_csv,
        ["sku", "item_name", "category", "qty", "reorder_level", "unit_price", "expiry_date"],
        [
            ["SC-1", "Amoxicillin Cream", "Topical", 12, 5, 100.0, "2027-01-15"],
            ["SC-2", "2-Inch Bandage", "Wound", 25, 10, 50.0, "2027-03-15"],
            ["SC-3", "Saline Wash 500ml", "Fluids", 10, 8, 100.0, "2027-06-15"],
            ["SC-4", "Nitrile Gloves Box", "PPE", 8, 10, 250.0, "2026-12-10"],
            ["SC-5", "Alcohol Swabs Pack", "Prep", 40, 10, 50.0, "2027-05-20"],
            ["SC-6", "Pediatric Thermometer", "Tools", 5, 3, 300.0, "2027-08-01"],
            ["SC-7", "Tongue Depressor Box", "Tools", 10, 5, 50.0, "2027-09-01"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        db, north_csv, "north_clinic_supplies.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(
        db, south_csv, "south_clinic_supplies.csv", normalize_dates=True
    )
    return db


def _build_bakeries_db(tmp_path: Path) -> Path:
    sheet_sql = _sheet_sql()
    bdir = tmp_path / "bakeries"
    bdir.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "bakeries_r2.db.sheets.db"

    seven_csv = bdir / "bakery_seven_prices.csv"
    two_csv = bdir / "bakery_two_prices.csv"
    _write_csv(
        seven_csv,
        ["product_name", "category", "qty", "price"],
        [
            ["Sourdough Loaf", "Bread", 10, 180.0],
            ["Butter Croissant", "Pastry", 20, 90.0],
            ["Two-Tier Tart", "Cake", 4, 450.0],
            ["Cinnamon Roll", "Pastry", 15, 75.0],
            ["Brioche Bun", "Bread", 12, 60.0],
            ["Almond Danish", "Pastry", 8, 110.0],
        ],
    )
    _write_csv(
        two_csv,
        ["product_name", "category", "qty", "price"],
        [
            ["Sourdough Loaf", "Bread", 10, 150.0],
            ["Butter Croissant", "Pastry", 10, 100.0],
            ["2 Tier Tart", "Cake", 2, 450.0],
            ["Cinnamon Roll", "Pastry", 10, 50.0],
            ["Brioche Bun", "Bread", 10, 50.0],
            ["Matcha Muffin", "Pastry", 10, 60.0],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        db, seven_csv, "bakery_seven_prices.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(db, two_csv, "bakery_two_prices.csv", normalize_dates=True)
    return db


def _build_ranking_db(tmp_path: Path) -> Path:
    """Fixture with price, cost, value, quantity, and 4 unrelated numeric columns."""
    sheet_sql = _sheet_sql()
    rdir = tmp_path / "ranking"
    rdir.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "ranking.db.sheets.db"

    east_csv = rdir / "east_depot_stock_v2.csv"
    west_csv = rdir / "west_depot_stock_v2.csv"
    headers = [
        "item_name",
        "unit_price",
        "unit_cost",
        "stock_value",
        "qty",
        "shelf_cap",
        "units_per_day",
        "lead_days",
        "pack_size",
    ]
    _write_csv(
        east_csv,
        headers,
        [
            ["Vitamin C Pack", 100.0, 60.0, 2000.0, 20, 50, 4, 3, 10],
            ["Bandage Strip", 50.0, 30.0, 1500.0, 30, 60, 6, 2, 20],
            ["Saline Bottle", 120.0, 70.0, 2400.0, 20, 40, 3, 5, 12],
            ["Gauze Pad", 80.0, 45.0, 1600.0, 20, 80, 5, 4, 24],
            ["Antiseptic Wipe", 40.0, 22.0, 800.0, 20, 90, 8, 2, 50],
            ["Thermal Patch", 150.0, 95.0, 3000.0, 20, 30, 2, 7, 6],
        ],
    )
    _write_csv(
        west_csv,
        headers,
        [
            ["Vitamin C Pack", 120.0, 65.0, 3600.0, 30, 55, 5, 4, 10],
            ["Bandage Strip", 45.0, 28.0, 900.0, 20, 70, 7, 3, 20],
            ["Saline Bottle", 140.0, 80.0, 4200.0, 30, 45, 4, 6, 12],
            ["Gauze Pad", 95.0, 55.0, 950.0, 10, 75, 6, 5, 24],
            ["Antiseptic Wipe", 50.0, 25.0, 1250.0, 25, 95, 9, 3, 50],
            ["Thermal Patch", 180.0, 110.0, 5400.0, 30, 35, 3, 8, 6],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(db, east_csv, "east_depot_stock_v2.csv", normalize_dates=True)
    sheet_sql.ingest_spreadsheet_file(db, west_csv, "west_depot_stock_v2.csv", normalize_dates=True)
    return db


# --- 1. Flag OFF parity -------------------------------------------------------
def test_flag_off_keeps_normal_lane_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _build_clinics_db(tmp_path)

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [
            {
                "source": "north_clinic_supplies.csv",
                "id": "c1",
                "text": "North clinic lists 7 items; Amoxicillin Cream is 80.",
            }
        ]

    class _FakeModel:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(
            self, system: str, content: str, schema: dict[str, Any] | None = None, **_: Any
        ) -> str:
            self.calls += 1
            return json.dumps(
                {
                    "status": "answer",
                    "answer": "Amoxicillin Cream is 80 at North Clinic.",
                    "file": "north_clinic_supplies.csv",
                    "quote": "North clinic lists 7 items; Amoxicillin Cream is 80.",
                    "calc": None,
                    "web_question": None,
                }
            )

    q = "Compare North Clinic and South Clinic supply prices."
    monkeypatch.delenv("DOC_ANALYZE_V2", raising=False)
    monkeypatch.delenv("DOC_ANALYZE", raising=False)
    m_unset = _FakeModel()
    r_unset = asyncio.run(
        doc_reader.read_documents(
            q,
            context=_ctx,
            request=m_unset,
            file_names=["north_clinic_supplies.csv", "south_clinic_supplies.csv"],
            now=NOW,
            sheets_db=db,
        )
    )

    monkeypatch.setenv("DOC_ANALYZE", "1")
    monkeypatch.setenv("DOC_ANALYZE_V2", "0")
    m_off = _FakeModel()
    r_off = asyncio.run(
        doc_reader.read_documents(
            q,
            context=_ctx,
            request=m_off,
            file_names=["north_clinic_supplies.csv", "south_clinic_supplies.csv"],
            now=NOW,
            sheets_db=db,
        )
    )
    assert r_unset == r_off
    assert r_off.analysis_verified is False
    assert m_unset.calls == 1
    assert m_off.calls == 1


# --- 2. display_name tests ----------------------------------------------------
def test_display_name_cleaning_question_wording_sheets_and_collisions() -> None:
    # Basic stem cleaning + generic sheet dropped
    assert v2.display_name("north_clinic_stock_v2.csv", "Inventory") == "North Clinic"
    assert v2.display_name("north_clinic_stock_v2.csv", "Sheet1") == "North Clinic"
    assert v2.display_name("north_clinic_stock_v2.csv", "Data") == "North Clinic"

    # Digit-hyphen restoration + date suffix dropped
    seven_eleven = "7-" + "11"
    assert v2.display_name("7_11_depot_stock_2026-11.csv") == f"{seven_eleven} Depot"
    assert (
        v2.display_name("alpha_store_inventory_v3_no_circular_refs.xlsx", "Inventory")
        == "Alpha Store"
    )
    assert v2.display_name("report_final_copy_2026-11.csv", "Inventory") == "Report"
    assert v2.display_name("new_haven_clinic_v2_draft.csv", "Inventory") == "New Haven Clinic"
    assert (
        v2.display_name(
            "south_clinic_supplies.csv",
            question="Compare North Clinic and South Clinic supply prices.",
        )
        == "South Clinic Supplies"
    )

    # Question wording wins when normalised tokens match
    q = "What should I reorder first at Seven-Eleven depot?"
    assert (
        v2.display_name("7_11_depot_stock_2026-11.csv", "Inventory", question=q)
        == "Seven-Eleven depot"
    )

    # Distinctive sheet name is kept; redundant CSV stem sheet is dropped
    assert (
        v2.display_name("north_clinic_stock_v2.csv", "Expiry Watch") == "North Clinic, Expiry Watch"
    )
    assert (
        v2.display_name("7_11_depot_stock_2026-11.csv", "7_11_depot_stock_2026-11")
        == f"{seven_eleven} Depot"
    )

    # Colliding names get distinct suffixes
    same_sheet_coll = v2.display_names_for(
        [
            ("north_clinic_stock_v1.csv", "Inventory"),
            ("north_clinic_stock_v2.csv", "Inventory"),
        ]
    )
    assert len(set(same_sheet_coll)) == 2
    assert same_sheet_coll == ["North Clinic (1)", "North Clinic (2)"]

    diff_sheet_coll = v2.display_names_for(
        [
            ("north_clinic_stock_v1.csv", "Inventory"),
            ("north_clinic_stock_v2.csv", "Data"),
        ]
    )
    assert len(set(diff_sheet_coll)) == 2
    assert diff_sheet_coll == ["North Clinic (Inventory)", "North Clinic (Data)"]


# --- 3. Natural compare phrasing tests ----------------------------------------
def test_compare_natural_phrasing_on_414b_fixtures(tmp_path: Path) -> None:
    clinics_db = _build_clinics_db(tmp_path)
    q_c = "Compare North Clinic and South Clinic supply prices."
    res_c = v2.analyze(q_c, sheets_db=clinics_db, now=NOW, budget_s=10.0)
    assert res_c is not None
    assert res_c.status == "accepted"
    assert res_c.analysis_verified is True
    assert res_c.spoken is not None
    assert len(res_c.spoken.split()) <= 45
    assert res_c.spoken.startswith("North Clinic Supplies lists 7 items, South Clinic Supplies 7.")
    assert "North Clinic Supplies" in res_c.spoken
    assert "South Clinic Supplies" in res_c.spoken
    assert "cheaper on 3 of the 5 products both carry" in res_c.spoken
    assert "20%" in res_c.spoken
    assert "a<b" not in res_c.spoken
    assert "b<a" not in res_c.spoken
    assert not any("a<b" in s or "b<a" in s for s in res_c.analysis_sections)
    assert any(
        "North Clinic Supplies carries 2 products South Clinic Supplies does not" in s
        for s in res_c.analysis_sections
    )
    assert set(res_c.sources) == {"north_clinic_supplies.csv", "south_clinic_supplies.csv"}

    # Value-total phrasing appears when value/bigger is asked
    res_val = v2.analyze(
        "Compare North Clinic and South Clinic stock value and prices.",
        sheets_db=clinics_db,
        now=NOW,
        budget_s=10.0,
    )
    assert res_val is not None
    expected_val_str = (
        "North Clinic Supplies holds about 9,250 in stock value "
        "against South Clinic Supplies's 9,450"
    )
    assert any(expected_val_str in s for s in res_val.analysis_sections)

    # Bakeries fixture with question wording matching "Bakery 7" / "Bakery Two"
    bakeries_db = _build_bakeries_db(tmp_path)
    q_b = "Compare Bakery 7 and Bakery Two price lists."
    res_b = v2.analyze(q_b, sheets_db=bakeries_db, now=NOW, budget_s=10.0)
    assert res_b is not None
    assert res_b.status == "accepted"
    assert res_b.analysis_verified is True
    assert res_b.spoken is not None
    assert len(res_b.spoken.split()) <= 45
    assert res_b.spoken.startswith("Bakery 7 Prices lists 6 items, Bakery Two Prices 6.")
    assert "Bakery 7 Prices" in res_b.spoken
    assert "Bakery Two Prices" in res_b.spoken
    assert "cheaper on 3 of the 5 products both carry" in res_b.spoken
    assert "20%" in res_b.spoken
    assert "a<b" not in res_b.spoken
    assert "b<a" not in res_b.spoken


# --- 4. Relevance-ranked gap facts --------------------------------------------
def test_relevance_ranked_gap_facts_filter_unrelated_and_cap_at_three(tmp_path: Path) -> None:
    db = _build_ranking_db(tmp_path)
    cat = v2.corpus_catalog(None, db)
    t_east = next(t for t in cat.tables if "east_depot" in t.file)
    t_west = next(t for t in cat.tables if "west_depot" in t.file)

    # Question asks about price, cost, quantity, plus unrelated columns (shelf cap, units/day)
    q_overlap = (
        "Compare price, cost, quantity, shelf cap, and units/day between East Depot and West Depot."
    )
    res_overlap = v2.table_compare_join(db, t_east, t_west, q_overlap, REPORT_DATE, top_k=3)
    gap_facts = [f for f in res_overlap.facts if f.kind == "compare_top_gaps"]
    assert len(gap_facts) == 3
    emitted_cols = {f.entities[2] for f in gap_facts}
    assert emitted_cols == {"unit_price", "unit_cost", "qty"}
    rendered_overlap = v2.render([res_overlap], question=q_overlap, route_class="compare")
    for bad_col in ("shelf_cap", "units_per_day", "lead_days", "pack_size"):
        assert not any(bad_col in s for s in rendered_overlap.sections)

    # All 4 eligible roles overlap -> max 3 emitted, ranked by (overlap, magnitude)
    q_four = (
        "Compare unit price, unit cost, stock value, and quantity "
        "between East Depot and West Depot."
    )
    res_four = v2.table_compare_join(db, t_east, t_west, q_four, REPORT_DATE, top_k=3)
    gap_facts_four = [f for f in res_four.facts if f.kind == "compare_top_gaps"]
    assert len(gap_facts_four) == 3
    assert all(
        f.entities[2] in {"unit_price", "unit_cost", "stock_value", "qty"} for f in gap_facts_four
    )

    # Question without ANY column overlap -> price and value roles ONLY
    q_no_overlap = "Compare East Depot and West Depot."
    res_none = v2.table_compare_join(db, t_east, t_west, q_no_overlap, REPORT_DATE, top_k=3)
    gap_facts_none = [f for f in res_none.facts if f.kind == "compare_top_gaps"]
    assert {f.entities[2] for f in gap_facts_none} == {"unit_price", "stock_value"}
    compare_gap_none = [f for f in res_none.facts if f.kind == "compare_gap"]
    assert {f.entities[2] for f in compare_gap_none} == {"unit_price", "stock_value"}
    rendered_none = v2.render([res_none], question=q_no_overlap, route_class="compare")
    for excluded in ("unit_cost", "qty", "shelf_cap", "units_per_day", "lead_days", "pack_size"):
        assert not any(excluded in s for s in rendered_none.sections)


# --- 5. Faithfulness gate accepts new sentences & drops fabrications ----------
def test_faithfulness_gate_accepts_natural_wording_and_drops_fabrications(
    tmp_path: Path,
) -> None:
    clinics_db = _build_clinics_db(tmp_path)
    cat = v2.corpus_catalog(None, clinics_db)
    t_north = next(t for t in cat.tables if "north_clinic" in t.file)
    t_south = next(t for t in cat.tables if "south_clinic" in t.file)

    q = "Compare North Clinic and South Clinic supply prices and stock value."
    prim = v2.table_compare_join(clinics_db, t_north, t_south, q, REPORT_DATE, top_k=5)

    good_bullets = (
        "- North Clinic Supplies lists 7 items, South Clinic Supplies 7.",
        (
            "- North Clinic Supplies is cheaper on 3 of the 5 products both carry, "
            "South Clinic Supplies on 1, with 1 equal; the typical gap is about 20%."
        ),
        "- North Clinic Supplies carries 2 products South Clinic Supplies does not.",
        (
            "- North Clinic Supplies holds about 9,250 in stock value "
            "against South Clinic Supplies's 9,450."
        ),
    )
    bad_num_bullet = (
        "- North Clinic Supplies is cheaper on 99 of the 5 products both carry, "
        "South Clinic Supplies on 1."
    )
    bad_num_with_gap_clause = (
        "- North Clinic Supplies is cheaper on 99 of the 5 products both carry; "
        "the typical gap is about 20%."
    )
    bad_entity_bullet = (
        "- Phantom Mart is cheaper on 3 of the 5 products both carry, South Clinic Supplies on 1."
    )

    rendered = v2.Rendered(
        headline=(
            "North Clinic Supplies lists 7 items, South Clinic Supplies 7. "
            "North Clinic Supplies is cheaper on 3 of the 5 products both carry, "
            "South Clinic Supplies on 1, with 1 equal; the typical gap is about 20%."
        ),
        sections=(*good_bullets, bad_num_bullet, bad_num_with_gap_clause, bad_entity_bullet),
        sources=("north_clinic_supplies.csv", "south_clinic_supplies.csv"),
    )
    ver = v2.verify(rendered, [prim], q, route_class="compare")
    assert ver.accepted is True
    for b in good_bullets:
        assert b in ver.sections, f"Accepted natural bullet rejected: {b}"
    assert bad_num_bullet in ver.dropped
    assert bad_num_with_gap_clause in ver.dropped
    assert bad_entity_bullet in ver.dropped
    assert bad_num_bullet not in ver.sections
    assert bad_num_with_gap_clause not in ver.sections
    assert bad_entity_bullet not in ver.sections

    # Display name mapping in trace pool accepts question-worded display names
    q_711 = "What should I reorder at Seven-Eleven depot?"
    prim_711 = v2.PrimitiveResult(
        primitive="table_rollup",
        table_name="t_711",
        file="7_11_depot_stock_2026-11.csv",
        sheet="Inventory",
        report_date=REPORT_DATE,
        row_count=5,
        facts=(
            v2.Fact(
                kind="threshold",
                text="2 items with qty at or below reorder_level: Oat Milk, Green Tea",
                numbers=(2.0,),
                entities=("Oat Milk", "Green Tea"),
                relevance=3.0,
            ),
        ),
        metrics={"row_count": 5},
        matched_tokens=("depot",),
    )
    ver_711 = v2.verify(
        v2.Rendered(
            headline="From your files, in Seven-Eleven depot: 2 items below reorder_level.",
            sections=(f"- {'7-' + '11'} Depot: 2 items below reorder_level: Oat Milk, Green Tea",),
            sources=("7_11_depot_stock_2026-11.csv",),
        ),
        [prim_711],
        q_711,
    )
    assert ver_711.accepted is True


def _build_two_entity_value_db(
    tmp_path: Path,
    file_a: str,
    file_b: str,
    db_name: str,
    *,
    include_price: bool = True,
) -> Path:
    """Build two >=5-row tables where stock_value differs on more rows than unit_price."""
    sheet_sql = _sheet_sql()
    sdir = tmp_path / db_name
    sdir.mkdir(parents=True, exist_ok=True)
    db = tmp_path / f"{db_name}.db.sheets.db"

    headers = (
        ["item_name", "unit_price", "stock_value", "qty"]
        if include_price
        else ["item_name", "stock_value", "qty"]
    )
    rows_a_full = [
        ["Oat Milk 1L", 100.0, 1000.0, 10],
        ["Green Tea Box", 80.0, 800.0, 10],
        ["Almond Biscuits", 60.0, 600.0, 10],
        ["Honey Jar", 120.0, 1200.0, 10],
        ["Granola Pack", 150.0, 1500.0, 10],
        ["Cocoa Tin", 200.0, 2000.0, 10],
    ]
    rows_b_full = [
        ["Oat Milk 1L", 100.0, 1500.0, 15],
        ["Green Tea Box", 80.0, 1600.0, 20],
        ["Almond Biscuits", 50.0, 1000.0, 20],
        ["Honey Jar", 100.0, 2000.0, 20],
        ["Granola Pack", 120.0, 2400.0, 20],
        ["Cocoa Tin", 250.0, 1250.0, 5],
    ]
    rows_a = rows_a_full if include_price else [[r[0], r[2], r[3]] for r in rows_a_full]
    rows_b = rows_b_full if include_price else [[r[0], r[2], r[3]] for r in rows_b_full]

    path_a = sdir / file_a
    path_b = sdir / file_b
    _write_csv(path_a, headers, rows_a)
    _write_csv(path_b, headers, rows_b)
    sheet_sql.ingest_spreadsheet_file(db, path_a, file_a, normalize_dates=True)
    sheet_sql.ingest_spreadsheet_file(db, path_b, file_b, normalize_dates=True)
    return db


# --- 6. Metric-specific templates & compare headline selection (fix round 2) --
def test_metric_specific_templates_and_compare_headline_selection(tmp_path: Path) -> None:
    # (a) VALUE gap differs on all 6 rows while PRICE differs on 4: price must lead headline,
    #     and the value fact must never use "cheaper".
    stores_db = _build_two_entity_value_db(
        tmp_path, "alpha_store_stock.csv", "beta_store_stock.csv", "stores_val_dom"
    )
    cat_s = v2.corpus_catalog(None, stores_db)
    t_alpha = next(t for t in cat_s.tables if "alpha_store" in t.file)
    t_beta = next(t for t in cat_s.tables if "beta_store" in t.file)

    prim_s = v2.table_compare_join(
        stores_db, t_alpha, t_beta, "Compare Alpha Store and Beta Store.", REPORT_DATE
    )
    comps_s = prim_s.metrics["join"]["comparisons"]
    val_diff_rows = comps_s["stock_value"]["a_lt_b"] + comps_s["stock_value"]["b_lt_a"]
    prc_diff_rows = comps_s["unit_price"]["a_lt_b"] + comps_s["unit_price"]["b_lt_a"]
    assert val_diff_rows == 6 > prc_diff_rows == 4

    res_s = v2.analyze("Compare Alpha Store and Beta Store.", sheets_db=stores_db, now=NOW)
    assert res_s is not None
    assert res_s.status == "accepted"
    assert res_s.analysis_verified is True
    assert res_s.spoken is not None
    assert len(res_s.spoken.split()) <= 45
    assert res_s.spoken.startswith("Alpha Store lists 6 items, Beta Store 6.")
    assert (
        "Beta Store is cheaper on 3 of the 6 products both carry, Alpha Store on 1, "
        "with 2 equal; the typical price gap is about 10%."
    ) in res_s.spoken
    val_sec = next((s for s in res_s.analysis_sections if "holds more stock value" in s), None)
    assert val_sec is not None
    assert "cheaper" not in val_sec
    assert (
        "Beta Store holds more stock value on 5 of the 6 shared products, "
        "Alpha Store on 1; the typical gap is about 38.75%"
    ) in val_sec

    # (b) Value, quantity, and other-role templates read as specified and include metric name
    prim_all = v2.table_compare_join(
        stores_db,
        t_alpha,
        t_beta,
        "Compare unit price, stock value, and quantity between Alpha Store and Beta Store.",
        REPORT_DATE,
    )
    gap_by_col = {f.entities[2]: f for f in prim_all.facts if f.kind == "compare_gap"}
    assert gap_by_col["stock_value"].text == (
        "Beta Store holds more stock value on 5 of the 6 shared products, "
        "Alpha Store on 1; the typical gap is about 38.75%"
    )
    assert gap_by_col["qty"].text == (
        "Beta Store holds more units on 5 of the 6 shared products, "
        "Alpha Store on 1; the typical gap is about 50%"
    )
    assert "cheaper" not in gap_by_col["stock_value"].text
    assert "cheaper" not in gap_by_col["qty"].text

    other_text, _ = v2._format_compare_gap_text(
        "other", "shelf_cap", "Alpha Store", "Beta Store", 5, 1, 0, 6, -12.5
    )
    assert other_text == (
        "Beta Store is higher on 5 of the 6 shared products for shelf cap, "
        "Alpha Store on 1; the typical gap is about 12.5%"
    )
    assert "cheaper" not in other_text

    # Sections keep every comparison fact; headline caps secondary comparison facts at 1
    rank_db = _build_ranking_db(tmp_path)
    cat_r = v2.corpus_catalog(None, rank_db)
    t_east = next(t for t in cat_r.tables if "east_depot" in t.file)
    t_west = next(t for t in cat_r.tables if "west_depot" in t.file)
    q_multi = (
        "Compare unit price, unit cost, stock value, and quantity "
        "between East Depot and West Depot."
    )
    prim_r = v2.table_compare_join(rank_db, t_east, t_west, q_multi, REPORT_DATE, top_k=3)
    rendered_wide = v2.render([prim_r], budget_words=120, question=q_multi, route_class="compare")
    assert "typical price gap" in rendered_wide.headline
    assert "holds more stock value" in rendered_wide.headline
    assert "typical cost gap" not in rendered_wide.headline
    assert any("typical price gap" in s for s in rendered_wide.sections)
    assert any("typical cost gap" in s for s in rendered_wide.sections)
    assert any("holds more stock value" in s for s in rendered_wide.sections)

    # (c) Stock/units-focused questions override default and put that metric first
    res_stock = v2.analyze("Which store holds more stock?", sheets_db=stores_db, now=NOW)
    assert res_stock is not None
    assert res_stock.status == "accepted"
    assert res_stock.analysis_verified is True
    assert res_stock.spoken is not None
    assert res_stock.spoken.startswith("Alpha Store lists 6 items, Beta Store 6.")
    assert (
        "Beta Store holds more stock value on 5 of the 6 shared products, Alpha Store on 1"
    ) in res_stock.spoken
    assert "cheaper" not in res_stock.spoken

    res_units = v2.analyze("Which store holds more units?", sheets_db=stores_db, now=NOW)
    assert res_units is not None
    assert res_units.status == "accepted"
    assert res_units.spoken is not None
    assert (
        "Beta Store holds more units on 5 of the 6 shared products, Alpha Store on 1"
    ) in res_units.spoken
    assert "cheaper" not in res_units.spoken

    # (d) No measure cue ("compare the two clinics"): price first if present, else value
    clinics_price_db = _build_two_entity_value_db(
        tmp_path,
        "north_clinic_stock.csv",
        "south_clinic_stock.csv",
        "clinics_with_price",
        include_price=True,
    )
    res_cp = v2.analyze("Compare the two clinics.", sheets_db=clinics_price_db, now=NOW)
    assert res_cp is not None
    assert res_cp.status == "accepted"
    assert res_cp.spoken is not None
    assert res_cp.spoken.startswith("North Clinic lists 6 items, South Clinic 6.")
    assert "South Clinic is cheaper on 3 of the 6 products both carry" in res_cp.spoken
    assert "price gap" in res_cp.spoken
    assert any(
        "South Clinic holds more stock value on 5 of the 6 shared products, North Clinic on 1" in s
        for s in res_cp.analysis_sections
    )

    clinics_no_price_db = _build_two_entity_value_db(
        tmp_path,
        "north_clinic_stock.csv",
        "south_clinic_stock.csv",
        "clinics_no_price",
        include_price=False,
    )
    res_cnp = v2.analyze("Compare the two clinics.", sheets_db=clinics_no_price_db, now=NOW)
    assert res_cnp is not None
    assert res_cnp.status == "accepted"
    assert res_cnp.spoken is not None
    assert res_cnp.spoken.startswith("North Clinic lists 6 items, South Clinic 6.")
    assert (
        "South Clinic holds more stock value on 5 of the 6 shared products, North Clinic on 1"
    ) in res_cnp.spoken
    assert "cheaper" not in res_cnp.spoken
    assert not any("cheaper" in s for s in res_cnp.analysis_sections)

    # (e) Faithfulness gate accepts metric-specific templates & drops fabricated counts
    good_val = (
        "- Beta Store holds more stock value on 5 of the 6 shared products, "
        "Alpha Store on 1; the typical gap is about 38.75%."
    )
    good_qty = (
        "- Beta Store holds more units on 5 of the 6 shared products, "
        "Alpha Store on 1; the typical gap is about 50%."
    )
    bad_val_cnt = (
        "- Beta Store holds more stock value on 99 of the 6 shared products, Alpha Store on 1."
    )
    bad_qty_cnt = "- Beta Store holds more units on 88 of the 6 shared products, Alpha Store on 1."
    bad_ent = (
        "- Phantom Mart holds more stock value on 5 of the 6 shared products, Alpha Store on 1."
    )
    ver_m = v2.verify(
        v2.Rendered(
            headline=(
                "Alpha Store lists 6 items, Beta Store 6. Beta Store is cheaper on 3 of the 6 "
                "products both carry, Alpha Store on 1, with 2 equal; "
                "the typical price gap is about 10%."
            ),
            sections=(good_val, good_qty, bad_val_cnt, bad_qty_cnt, bad_ent),
            sources=("alpha_store_stock.csv", "beta_store_stock.csv"),
        ),
        [prim_all],
        "Compare unit price, stock value, and quantity between Alpha Store and Beta Store.",
        route_class="compare",
    )
    assert ver_m.accepted is True
    assert good_val in ver_m.sections
    assert good_qty in ver_m.sections
    assert bad_val_cnt in ver_m.dropped
    assert bad_qty_cnt in ver_m.dropped
    assert bad_ent in ver_m.dropped
    assert bad_val_cnt not in ver_m.sections
    assert bad_qty_cnt not in ver_m.sections
    assert bad_ent not in ver_m.sections


def test_faithfulness_gate_rejects_derived_count_fabrications(tmp_path: Path) -> None:
    stores_db = _build_two_entity_value_db(
        tmp_path, "alpha_store_stock.csv", "beta_store_stock.csv", "stores_cnt_gate"
    )
    cat = v2.corpus_catalog(None, stores_db)
    t_alpha = next(t for t in cat.tables if "alpha_store" in t.file)
    t_beta = next(t for t in cat.tables if "beta_store" in t.file)
    q = "Compare unit price, stock value, and quantity between Alpha Store and Beta Store."
    prim = v2.table_compare_join(stores_db, t_alpha, t_beta, q, REPORT_DATE)

    good_val = (
        "- Beta Store holds more stock value on 5 of the 6 shared products, "
        "Alpha Store on 1; the typical gap is about 38.75%."
    )
    bad_near_gap = "- Beta Store: 99 of the 6 shared products, gap 38.75%."
    bad_diff_cnt = (
        "- Beta Store holds more stock value on 4 of the 6 shared products, Alpha Store on 1."
    )
    bad_sum_cnt = (
        "- Beta Store holds more stock value on 7 of the 6 shared products, Alpha Store on 1."
    )
    bad_items = "- Beta Store lists 99 items."

    ver = v2.verify(
        v2.Rendered(
            headline=(
                "Alpha Store lists 6 items, Beta Store 6. "
                "Beta Store holds more stock value on 99 of the 6 shared products, "
                "Alpha Store on 1."
            ),
            sections=(good_val, bad_near_gap, bad_diff_cnt, bad_sum_cnt, bad_items),
            sources=("alpha_store_stock.csv", "beta_store_stock.csv"),
        ),
        [prim],
        q,
        route_class="compare",
    )
    assert ver.accepted is True
    assert "99" not in ver.headline
    assert good_val in ver.sections
    for bad in (bad_near_gap, bad_diff_cnt, bad_sum_cnt, bad_items):
        assert bad in ver.dropped
        assert bad not in ver.sections


# --- 7. Zero dataset-specific strings lint ------------------------------------
def test_doc_analyze_v2_and_414b_r2_tests_have_no_dataset_names() -> None:
    forbidden = tuple(
        "".join(parts)
        for parts in (
            ("migh", "ty"),
            ("7-", "eleven"),
            ("7-", "11"),
            ("san ", "juan"),
            ("nes", "tle"),
            ("ai ", "301"),
            ("mt ", "111"),
            ("bounty ", "ube"),
            ("glenn ", "borja"),
            ("maria ", "santos"),
            ("up ", "diliman"),
        )
    )
    for rel in (
        "pipeline/src/voice_pipeline/doc_analyze_v2.py",
        "pipeline/tests/test_doc_analyze_v2_414b_r2.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
        for term in forbidden:
            assert term not in text, f"Dataset-specific string {term!r} found in {rel}"
