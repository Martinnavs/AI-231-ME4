"""Offline tests for Ticket 414b: table_compare_join, compare execution in analyze(),
de-duplicated & entity-balanced headlines, and extended faithfulness verification."""

from __future__ import annotations

import asyncio
import json
import sqlite3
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
    """Build two synthetic clinics' supply lists (>= 5 rows each; differing file names)."""
    sheet_sql = _sheet_sql()
    cdir = tmp_path / "clinics"
    cdir.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "clinics.db.sheets.db"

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
    """Build two synthetic bakeries' price lists with number words in file and item names."""
    sheet_sql = _sheet_sql()
    bdir = tmp_path / "bakeries"
    bdir.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "bakeries.db.sheets.db"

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
                "text": "North clinic has 7 supply rows; Amoxicillin Cream is 80.",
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
                    "quote": "North clinic has 7 supply rows; Amoxicillin Cream is 80.",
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


# --- 2. table_compare_join across two synthetic domains -----------------------
def test_table_compare_join_clinics_and_bakeries_hand_computed(tmp_path: Path) -> None:
    # Domain 1: Two clinics' supply lists
    clinics_db = _build_clinics_db(tmp_path)
    cat_c = v2.corpus_catalog(None, clinics_db)
    t_north = next(t for t in cat_c.tables if "north_clinic" in t.file)
    t_south = next(t for t in cat_c.tables if "south_clinic" in t.file)

    q_plain = "Compare North Clinic and South Clinic supply prices."
    res_c = v2.table_compare_join(clinics_db, t_north, t_south, q_plain, REPORT_DATE, top_k=5)

    # Key discovery picks item_name (not numeric qty/price, not disjoint sku)
    kd = res_c.metrics["key_discovery"]
    assert kd["found"] is True
    assert kd["column_a"] == "item_name"
    assert kd["column_b"] == "item_name"
    assert kd["overlap_count"] == 5

    # Shared & exclusive counts
    join = res_c.metrics["join"]
    assert join["shared_count"] == 5
    assert join["exclusive_a"] == 2
    assert join["exclusive_b"] == 2
    assert join["primary_column"] == "unit_price"

    # Hand-computed unit_price stats: a<b=3, b<a=1, equal=1; gaps=[-20,-20,-20,0,20]
    comp_p = join["comparisons"]["unit_price"]
    assert comp_p["a_lt_b"] == 3
    assert comp_p["b_lt_a"] == 1
    assert comp_p["equal"] == 1
    assert comp_p["mean_gap_pct"] == pytest.approx(-8.0, abs=1e-6)
    assert comp_p["median_gap_pct"] == pytest.approx(-20.0, abs=1e-6)
    assert comp_p["min_gap_pct"] == pytest.approx(-20.0, abs=1e-6)
    assert comp_p["max_gap_pct"] == pytest.approx(20.0, abs=1e-6)
    assert comp_p["top_gaps"][0]["entity"] == "Nitrile Gloves Box"
    assert comp_p["top_gaps"][0]["abs_diff"] == pytest.approx(50.0, abs=1e-6)

    # Hand-computed anti-join value share (qty * unit_price)
    assert res_c.metrics["table_a"]["total_value"] == pytest.approx(9250.0, abs=1e-6)
    assert res_c.metrics["table_b"]["total_value"] == pytest.approx(9450.0, abs=1e-6)
    assert join["exclusive_value_a"] == pytest.approx(3650.0, abs=1e-6)
    assert join["exclusive_value_b"] == pytest.approx(2000.0, abs=1e-6)
    assert join["exclusive_value_share_a_pct"] == pytest.approx(100.0 * 3650.0 / 9250.0, abs=1e-4)
    assert join["exclusive_value_share_b_pct"] == pytest.approx(100.0 * 2000.0 / 9450.0, abs=1e-4)

    # Category group facts absent without a category cue, sensitivity absent without % cue
    assert not any(f.kind == "group_rollup" for f in res_c.facts)
    assert "sensitivity" not in res_c.metrics
    assert not any(f.kind == "compare_sensitivity" for f in res_c.facts)

    # Entity-level lookup: both sides + one-sided "not found"
    res_lookup_both = v2.table_compare_join(
        clinics_db,
        t_north,
        t_south,
        "Is Amoxicillin Cream cheaper at North Clinic or South Clinic?",
        REPORT_DATE,
    )
    lookup_facts_both = [f for f in res_lookup_both.facts if f.kind == "entity_lookup"]
    assert len(lookup_facts_both) == 1
    assert "Amoxicillin Cream" in lookup_facts_both[0].text
    assert "80" in lookup_facts_both[0].text
    assert "100" in lookup_facts_both[0].text
    assert "2026-12-20" in lookup_facts_both[0].text
    assert "2027-01-15" in lookup_facts_both[0].text
    assert "not found" not in lookup_facts_both[0].text.lower()

    res_lookup_one = v2.table_compare_join(
        clinics_db,
        t_north,
        t_south,
        "Compare Sterile Forceps between North Clinic and South Clinic.",
        REPORT_DATE,
    )
    lookup_facts_one = [f for f in res_lookup_one.facts if f.kind == "entity_lookup"]
    assert len(lookup_facts_one) == 1
    assert "Sterile Forceps" in lookup_facts_one[0].text
    assert "not found in south_clinic_supplies" in lookup_facts_one[0].text

    # Uniform-shift sensitivity: +10% against 12% policy band -> 1; against 5% cap -> 2
    res_sens_band = v2.table_compare_join(
        clinics_db,
        t_north,
        t_south,
        "If we raise prices by 10%, how many items exceed the policy band?",
        REPORT_DATE,
    )
    assert res_sens_band.metrics["sensitivity"]["shift_pct"] == pytest.approx(10.0)
    assert res_sens_band.metrics["sensitivity"]["cap_pct"] == pytest.approx(12.0)
    assert res_sens_band.metrics["sensitivity"]["exceed_count"] == 1
    assert any(f.kind == "compare_sensitivity" for f in res_sens_band.facts)

    res_sens_cap = v2.table_compare_join(
        clinics_db,
        t_north,
        t_south,
        "If we raise prices by 10%, how many items exceed a 5% cap?",
        REPORT_DATE,
    )
    assert res_sens_cap.metrics["sensitivity"]["cap_pct"] == pytest.approx(5.0)
    assert res_sens_cap.metrics["sensitivity"]["exceed_count"] == 2

    # Domain 2: Two bakeries' price lists (with number words in file & item names)
    bakeries_db = _build_bakeries_db(tmp_path)
    cat_b = v2.corpus_catalog(None, bakeries_db)
    t_seven = next(t for t in cat_b.tables if "seven" in t.file)
    t_two = next(t for t in cat_b.tables if "two" in t.file)

    res_b = v2.table_compare_join(
        bakeries_db,
        t_seven,
        t_two,
        "Compare Bakery 7 and Bakery Two price lists and category mix.",
        REPORT_DATE,
    )
    assert res_b.metrics["key_discovery"]["column_a"] == "product_name"
    assert res_b.metrics["key_discovery"]["column_b"] == "product_name"
    b_join = res_b.metrics["join"]
    assert b_join["shared_count"] == 5
    assert b_join["exclusive_a"] == 1
    assert b_join["exclusive_b"] == 1
    b_comp = b_join["comparisons"]["price"]
    assert b_comp["a_lt_b"] == 1
    assert b_comp["b_lt_a"] == 3
    assert b_comp["equal"] == 1
    assert b_comp["mean_gap_pct"] == pytest.approx(16.0, abs=1e-6)
    assert b_comp["median_gap_pct"] == pytest.approx(20.0, abs=1e-6)
    assert b_join["exclusive_value_share_a_pct"] == pytest.approx(100.0 * 880.0 / 8125.0, abs=1e-4)
    assert b_join["exclusive_value_share_b_pct"] == pytest.approx(12.0, abs=1e-4)
    assert any(f.kind == "group_rollup" for f in res_b.facts)


# --- 3. analyze() executes compare for two sources, abstains on one source ----
def test_analyze_executes_compare_and_preserves_414a_behavior(tmp_path: Path) -> None:
    clinics_db = _build_clinics_db(tmp_path)
    res = v2.analyze(
        "Compare North Clinic and South Clinic supply prices.",
        sheets_db=clinics_db,
        now=NOW,
        budget_s=10.0,
    )
    assert res is not None
    assert res.status == "accepted"
    assert res.analysis_verified is True
    assert res.calls == 0
    assert res.spoken is not None
    assert len(res.spoken.split()) <= 45
    assert "north_clinic_supplies" in res.spoken
    assert "south_clinic_supplies" in res.spoken
    assert set(res.sources) == {"north_clinic_supplies.csv", "south_clinic_supplies.csv"}
    assert len(res.analysis_sections) >= 4

    # Number-word bakery comparison via analyze()
    bakeries_db = _build_bakeries_db(tmp_path)
    res_b = v2.analyze(
        "Compare Bakery 7 and Bakery Two price lists.",
        sheets_db=bakeries_db,
        now=NOW,
        budget_s=10.0,
    )
    assert res_b is not None
    assert res_b.status == "accepted"
    assert res_b.spoken is not None
    assert len(res_b.spoken.split()) <= 45
    assert "bakery_seven_prices" in res_b.spoken
    assert "bakery_two_prices" in res_b.spoken

    # One-source question returns None
    assert (
        v2.analyze(
            "Compare prices at North Clinic.",
            sheets_db=clinics_db,
            now=NOW,
            budget_s=10.0,
        )
        is None
    )

    # Other classes still keep 414a behavior: rollup/plan execute, graph/conflict/web/transform None
    assert (
        v2.analyze(
            "Which medications or supplies at North Clinic are below reorder level?",
            sheets_db=clinics_db,
            now=NOW,
            budget_s=10.0,
        )
        is not None
    )
    for other_q in (
        "Find any suspicious discrepancies between North Clinic and South Clinic.",
        "Compare North Clinic prices against current market SRP.",
        "What is the longest dependency chain in North Clinic?",
        "Populate a new template with North Clinic supplies.",
    ):
        assert v2.analyze(other_q, sheets_db=clinics_db, now=NOW, budget_s=10.0) is None


# --- 4. Headline de-duplication & entity balance ------------------------------
def test_headline_dedup_identical_sheets_and_entity_balance(tmp_path: Path) -> None:
    sheet_sql = _sheet_sql()

    # (a) Identical facts across two sheets of one file -> merged in headline, other in sections
    dup_db = tmp_path / "dup.db.sheets.db"
    dup_dir = tmp_path / "dup"
    dup_dir.mkdir(parents=True, exist_ok=True)
    rows = [
        ["D-1", "Mask Pack", 2, 10, "2026-12-06"],
        ["D-2", "Gloves Box", 3, 10, "2026-12-07"],
        ["D-3", "Gauze Roll", 25, 10, "2027-02-01"],
        ["D-4", "Saline Bag", 30, 10, "2027-03-01"],
        ["D-5", "Swab Pack", 40, 10, "2027-04-01"],
    ]
    inv_csv = dup_dir / "depot_inv.csv"
    rep_csv = dup_dir / "depot_rep.csv"
    _write_csv(inv_csv, ["sku", "item_name", "qty", "reorder_level", "expiry_date"], rows)
    _write_csv(rep_csv, ["sku", "item_name", "qty", "reorder_level", "expiry_date"], rows)
    sheet_sql.ingest_spreadsheet_file(dup_db, inv_csv, "depot_inv.csv", normalize_dates=True)
    sheet_sql.ingest_spreadsheet_file(dup_db, rep_csv, "depot_rep.csv", normalize_dates=True)
    conn = sqlite3.connect(str(dup_db))
    conn.execute(
        "UPDATE sheet_cards SET rel_key = 'depot_workbook.xlsx', sheet_name = 'Inventory' "
        "WHERE rel_key = 'depot_inv.csv'"
    )
    conn.execute(
        "UPDATE sheet_cards SET rel_key = 'depot_workbook.xlsx', sheet_name = 'Reorder Report' "
        "WHERE rel_key = 'depot_rep.csv'"
    )
    conn.commit()
    conn.close()

    res_dup = v2.analyze(
        (
            "Across both sheets of this workbook, check the Reorder Report: "
            "what should I reorder first?"
        ),
        sheets_db=dup_db,
        now=NOW,
        budget_s=10.0,
    )
    assert res_dup is not None
    assert res_dup.spoken is not None
    assert len(res_dup.spoken.split()) <= 45
    assert "Reorder Report" in res_dup.spoken
    assert "Inventory" not in res_dup.spoken
    assert res_dup.spoken.count("at or below reorder_level") == 1
    assert any("Inventory" in s for s in res_dup.analysis_sections)
    assert any("Reorder Report" in s for s in res_dup.analysis_sections)

    # (b) Two files in scope where one has much larger counts -> BOTH files in headline
    bal_dir = tmp_path / "bal"
    bal_dir.mkdir(parents=True, exist_ok=True)
    bal_db = tmp_path / "bal.db.sheets.db"
    mega_csv = bal_dir / "mega_depot_stock.csv"
    mini_csv = bal_dir / "mini_shop_stock.csv"
    _write_csv(
        mega_csv,
        ["sku", "item_name", "qty", "reorder_level", "expiry_date"],
        [[f"M-{i}", f"Mega Item {i}", 1 if i <= 8 else 50, 10, "2026-12-06"] for i in range(1, 13)],
    )
    _write_csv(
        mini_csv,
        ["sku", "item_name", "qty", "reorder_level", "expiry_date"],
        [
            ["S-1", "Mini Alpha", 2, 10, "2026-12-06"],
            ["S-2", "Mini Beta", 30, 10, "2027-02-01"],
            ["S-3", "Mini Gamma", 40, 10, "2027-03-01"],
            ["S-4", "Mini Delta", 50, 10, "2027-04-01"],
            ["S-5", "Mini Epsilon", 60, 10, "2027-05-01"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        bal_db, mega_csv, "mega_depot_stock.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(bal_db, mini_csv, "mini_shop_stock.csv", normalize_dates=True)
    conn2 = sqlite3.connect(str(bal_db))
    conn2.execute("UPDATE sheet_cards SET sheet_name = 'Inventory'")
    conn2.commit()
    conn2.close()

    res_bal = v2.analyze(
        "What should I reorder first across both stores?",
        sheets_db=bal_db,
        now=NOW,
        budget_s=10.0,
    )
    assert res_bal is not None
    assert res_bal.spoken is not None
    assert len(res_bal.spoken.split()) <= 45
    assert "mega_depot_stock / Inventory" in res_bal.spoken
    assert "mini_shop_stock / Inventory" in res_bal.spoken


# --- 5. Faithfulness gate extensions & zero-overlap abstention ----------------
def test_faithfulness_gate_accepts_compare_derivations_drops_fabricated_and_abstains(
    tmp_path: Path,
) -> None:
    clinics_db = _build_clinics_db(tmp_path)
    cat = v2.corpus_catalog(None, clinics_db)
    t_north = next(t for t in cat.tables if "north_clinic" in t.file)
    t_south = next(t for t in cat.tables if "south_clinic" in t.file)

    q = (
        "Compare North Clinic and South Clinic prices, and if we raise prices by 10% "
        "how many exceed the policy band?"
    )
    prim = v2.table_compare_join(clinics_db, t_north, t_south, q, REPORT_DATE, top_k=5)

    # Medians, percent gaps (including negated positive magnitude), ratios, shares,
    # sensitivity counts, and range phrases ("within 7 days", "about 8 percent", "mid-2027")
    good_bullets = (
        "- Compare: median unit_price gap is -20% and mean gap is about 8 percent lower.",
        "- Compare: total value ratio is 0.9788 and North Clinic exclusive share is 39.46%.",
        "- Compare: 1 of 5 shared items exceeds the 12% cap (4 remain within band).",
        "- Compare: Saline Wash 500ml expires mid-2027; Nitrile Gloves Box within 7 days.",
    )
    fabricated_bullet = "- Compare: 999 items show a 77% gap."

    rendered = v2.Rendered(
        headline=(
            "From your files, north_clinic_supplies / north_clinic_supplies vs "
            "south_clinic_supplies / south_clinic_supplies: median gap -20%, mean -8%."
        ),
        sections=(*good_bullets, fabricated_bullet),
        sources=("north_clinic_supplies.csv", "south_clinic_supplies.csv"),
    )
    ver = v2.verify(rendered, [prim], q, route_class="compare")
    assert ver.accepted is True
    for b in good_bullets:
        assert b in ver.sections, f"Legitimate bullet rejected: {b}"
    assert fabricated_bullet in ver.dropped
    assert fabricated_bullet not in ver.sections

    # Zero-overlap tables: table_compare_join returns side-by-side only; analyze() abstains
    sheet_sql = _sheet_sql()
    zdir = tmp_path / "disjoint"
    zdir.mkdir(parents=True, exist_ok=True)
    zdb = tmp_path / "disjoint.db.sheets.db"
    za_csv = zdir / "clinic_alpha_stock.csv"
    zb_csv = zdir / "clinic_beta_stock.csv"
    _write_csv(
        za_csv,
        ["item_name", "qty", "unit_price"],
        [[f"Alpha Item {i}", 10 + i, 50.0 + i] for i in range(5)],
    )
    _write_csv(
        zb_csv,
        ["item_name", "qty", "unit_price"],
        [[f"Beta Item {i}", 20 + i, 60.0 + i] for i in range(5)],
    )
    sheet_sql.ingest_spreadsheet_file(zdb, za_csv, "clinic_alpha_stock.csv", normalize_dates=True)
    sheet_sql.ingest_spreadsheet_file(zdb, zb_csv, "clinic_beta_stock.csv", normalize_dates=True)
    zcat = v2.corpus_catalog(None, zdb)
    zres = v2.table_compare_join(
        zdb,
        zcat.tables[0],
        zcat.tables[1],
        "Compare Clinic Alpha and Clinic Beta.",
        REPORT_DATE,
    )
    assert zres.metrics["key_discovery"]["found"] is False
    assert "join" not in zres.metrics
    assert (
        v2.analyze(
            "Compare Clinic Alpha and Clinic Beta.",
            sheets_db=zdb,
            now=NOW,
            budget_s=10.0,
        )
        is None
    )

    # Zero question overlap abstains in verify()
    unrelated_q = "What is the longest prerequisite chain in the curriculum?"
    zver = v2.verify(v2.render([prim], question=unrelated_q), [prim], unrelated_q)
    assert zver.accepted is False
    assert zver.reason == "zero_overlap"
    assert zver.as_doc_result().status == "none"


def test_faithfulness_gate_rejects_code_digits_cross_prim_and_unbacked_multipair() -> None:
    # (a) Code-token digits must not enter numeric trace pool; partial untraced numbers drop bullet
    code_prim = v2.PrimitiveResult(
        primitive="table_rollup",
        table_name="t_med__orders",
        file="orders.csv",
        sheet="Orders",
        report_date=REPORT_DATE,
        row_count=5,
        facts=(
            v2.Fact(
                kind="threshold",
                text="Orders: SKU-843, PHB-5524, CS 301, and PO-5156 have 4 items running low.",
                numbers=(4.0,),
                entities=("SKU-843", "PHB-5524", "CS 301", "PO-5156", "Orders"),
                relevance=3.0,
            ),
        ),
        metrics={"row_count": 5},
        matched_tokens=("orders",),
    )
    q_code = "Which orders are running low?"
    good_code = "- Orders: CS 301 has 4 items running low."
    bad_bullets = (
        "- Orders: 843 items are running low.",
        "- Orders: 5524 items are running low.",
        "- Orders: 301 items are running low.",
        "- Orders: 5156 items are running low.",
        "- Orders: 4 items and 99 units are running low.",
    )
    ver_code = v2.verify(
        v2.Rendered(
            headline="From your files, in Orders: 4 items running low.",
            sections=(good_code, *bad_bullets),
            sources=("orders.csv",),
        ),
        [code_prim],
        q_code,
    )
    assert ver_code.accepted is True
    assert good_code in ver_code.sections
    for bad in bad_bullets:
        assert bad in ver_code.dropped
        assert bad not in ver_code.sections

    # (b) Derivations must come from the SAME PrimitiveResult, never across two primitives
    prim_a = v2.PrimitiveResult(
        primitive="table_rollup",
        table_name="t_alpha",
        file="alpha.csv",
        sheet="Alpha",
        report_date=REPORT_DATE,
        row_count=17,
        facts=(
            v2.Fact(
                kind="row_count",
                text="Alpha has 17 rows",
                numbers=(17.0,),
                entities=("Alpha",),
                relevance=2.0,
            ),
        ),
        metrics={"row_count": 17},
        matched_tokens=("alpha",),
    )
    prim_b = v2.PrimitiveResult(
        primitive="table_rollup",
        table_name="t_beta",
        file="beta.csv",
        sheet="Beta",
        report_date=REPORT_DATE,
        row_count=23,
        facts=(
            v2.Fact(
                kind="row_count",
                text="Beta has 23 rows",
                numbers=(23.0,),
                entities=("Beta",),
                relevance=2.0,
            ),
        ),
        metrics={"row_count": 23},
        matched_tokens=("beta",),
    )
    cross_bad = "- Alpha: combined product is 391."
    cross_ok = "- Alpha: 17 rows."
    ver_cross = v2.verify(
        v2.Rendered(
            headline="From your files, in Alpha: 17 rows; in Beta, 23 rows.",
            sections=(cross_ok, cross_bad),
            sources=("alpha.csv", "beta.csv"),
        ),
        [prim_a, prim_b],
        "How many total rows in Alpha and Beta?",
    )
    assert ver_cross.accepted is True
    assert cross_ok in ver_cross.sections
    assert cross_bad in ver_cross.dropped

    # (c) >= 3 distinct candidate pairs requires a fact sharing a content term with the bullet
    multipair_prim = v2.PrimitiveResult(
        primitive="table_rollup",
        table_name="t_stock",
        file="stock.csv",
        sheet="Stock",
        report_date=REPORT_DATE,
        row_count=20,
        facts=(
            v2.Fact(
                kind="threshold",
                text="Stock threshold: 10 items low out of 12 checked",
                numbers=(10.0, 12.0),
                entities=("Stock",),
                relevance=3.0,
            ),
            v2.Fact(
                kind="numeric_summary",
                text="Unit cost: total 400, avg 20, min 8, max 50",
                numbers=(400.0, 20.0, 8.0, 50.0),
                entities=("Unit cost",),
                relevance=2.0,
            ),
            v2.Fact(
                kind="date_windows",
                text="Expiry date: 30 soon, 16 imminent, 2 overdue",
                numbers=(30.0, 16.0, 2.0),
                entities=("Expiry date",),
                relevance=2.0,
            ),
        ),
        metrics={"row_count": 20},
        matched_tokens=("stock",),
    )
    backed_14 = "- Stock: 14 overdue or imminent items."
    unbacked_14 = "- Stock: 14 threshold items are flagged."
    ver_mp = v2.verify(
        v2.Rendered(
            headline="From your files, in Stock: 10 items low out of 12 checked.",
            sections=(backed_14, unbacked_14),
            sources=("stock.csv",),
        ),
        [multipair_prim],
        "Check Stock threshold, unit cost, and expiry date.",
    )
    assert ver_mp.accepted is True
    assert backed_14 in ver_mp.sections
    assert unbacked_14 in ver_mp.dropped


# --- 6. Zero dataset-specific strings lint ------------------------------------
def test_doc_analyze_v2_and_414b_tests_have_no_dataset_names() -> None:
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
        "pipeline/tests/test_doc_analyze_v2_414b.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
        for term in forbidden:
            assert term not in text, f"Dataset-specific string {term!r} found in {rel}"
