"""Offline tests for Ticket 414a: DOC_ANALYZE_V2 Gate 0, router, table_rollup,
faithfulness gate, doc_reader V2 hook, ci_gate record fields, and zero-leakage lint."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sqlite3
import sys
import time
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


def _load_ci_gate() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ci_gate_414a", REPO_ROOT / "scripts" / "ci_gate.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ci_gate_414a"] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    lines = [",".join(str(x) for x in header)]
    for row in rows:
        lines.append(",".join(str(x) for x in row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_synthetic_multi_domain_db(tmp_path: Path) -> tuple[Path, Path]:
    """Build synthetic pharmacy, staff directory, and curriculum tables in tmp_path."""
    sheet_sql = _sheet_sql()
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    sheets_db = tmp_path / "corpus.db.sheets.db"

    # Alphabetically first summary sheet (trap for alphabetical slicers!)
    aaa_csv = corpus_dir / "aaa_overview.csv"
    _write_csv(
        aaa_csv,
        ["section_id", "label", "notes"],
        [
            ["S1", "Front Desk", "General info"],
            ["S2", "Storage", "Room B"],
            ["S3", "Receiving", "Dock 1"],
            ["S4", "Billing", "Counter 2"],
            ["S5", "Archive", "Cabinet 4"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(sheets_db, aaa_csv, "aaa_overview.csv", normalize_dates=True)

    # Pharmacy inventory (sorts AFTER aaa_overview alphabetically; wrong expiry_status text!)
    pharm_csv = corpus_dir / "zzz_pharmacy_medications.csv"
    _write_csv(
        pharm_csv,
        [
            "sku",
            "medication_name",
            "category",
            "qty",
            "reorder_level",
            "unit_cost",
            "expiry_date",
            "expiry_status",
            "item_status",
        ],
        [
            [
                "MED-101",
                "Amoxicillin 500mg",
                "Antibiotics",
                0,
                15,
                12.5,
                "2026-11-20",
                "Critical",
                "Out of Stock",
            ],
            [
                "MED-102",
                "Cefalexin 250mg",
                "Antibiotics",
                5,
                10,
                18.0,
                "2026-12-01",
                "Critical",
                "Reorder",
            ],
            [
                "MED-103",
                "Ibuprofen Gel",
                "Analgesics",
                8,
                12,
                22.0,
                "2026-12-06",
                "Critical",
                "Reorder",
            ],
            [
                "MED-104",
                "Cetirizine Syrup",
                "Antihistamine",
                12,
                12,
                15.0,
                "2026-12-10",
                "Critical",
                "Reorder",
            ],
            [
                "MED-105",
                "Salbutamol Inhaler",
                "Respiratory",
                25,
                10,
                40.0,
                "2026-12-20",
                "Critical",
                "Active",
            ],
            [
                "MED-106",
                "Metformin 500mg",
                "Endocrine",
                40,
                15,
                9.5,
                "2027-01-02",
                "Critical",
                "Active",
            ],
            [
                "MED-107",
                "Loratadine 10mg",
                "Antihistamine",
                50,
                10,
                8.0,
                "2027-06-15",
                "Critical",
                "Active",
            ],
            [
                "MED-108",
                "Paracetamol 500mg",
                "Analgesics",
                60,
                20,
                5.0,
                "2027-09-01",
                "Critical",
                "Active",
            ],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        sheets_db, pharm_csv, "zzz_pharmacy_medications.csv", normalize_dates=True
    )

    # Staff directory
    staff_csv = corpus_dir / "staff_directory.csv"
    _write_csv(
        staff_csv,
        ["emp_id", "full_name", "department", "employment_status", "salary", "clearance_date"],
        [
            ["EMP-01", "Alice Rivera", "Nursing", "Active", 45000, "2026-11-15"],
            ["EMP-02", "Ben Santos", "Pharmacy", "Active", 52000, "2026-12-08"],
            ["EMP-03", "Cara Lim", "Pharmacy", "On Leave", 48000, "2026-12-22"],
            ["EMP-04", "Dan Cruz", "Logistics", "Active", 36000, "2027-03-01"],
            ["EMP-05", "Eva Reyes", "Nursing", "Active", 47000, "2027-05-10"],
            ["EMP-06", "Fay Tan", "Admin", "Inactive", 34000, "2026-10-01"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        sheets_db, staff_csv, "staff_directory.csv", normalize_dates=True
    )

    # Curriculum / project schedule
    curr_csv = corpus_dir / "curriculum_schedule.csv"
    _write_csv(
        curr_csv,
        ["course_code", "course_title", "semester", "credits", "prereq_code", "track"],
        [
            ["CS-101", "Intro Computing", "Sem 1", 3, "None", "Core"],
            ["CS-102", "Data Structures", "Sem 2", 4, "CS-101", "Core"],
            ["CS-201", "Algorithms", "Sem 3", 4, "CS-102", "Core"],
            ["CS-202", "Operating Systems", "Sem 4", 3, "CS-102", "Systems"],
            ["CS-301", "Distributed Systems", "Sem 5", 3, "CS-201", "Systems"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        sheets_db, curr_csv, "curriculum_schedule.csv", normalize_dates=True
    )
    return corpus_dir, sheets_db


# --- 1. Flags OFF & DOC_ANALYZE=1 no-op --------------------------------------
def test_flags_off_and_legacy_doc_analyze_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sheets_db = _build_synthetic_multi_domain_db(tmp_path)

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
                    "answer": "There are 8 medications.",
                    "file": "zzz_pharmacy_medications.csv",
                    "quote": "Medications sheet lists 8 SKUs.",
                    "calc": None,
                    "web_question": None,
                }
            )

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [
            {
                "source": "zzz_pharmacy_medications.csv",
                "id": "p1",
                "text": "Medications sheet lists 8 SKUs.",
            }
        ]

    q = "Which pharmacy medications are below reorder level or expiring?"

    # Both unset
    monkeypatch.delenv("DOC_ANALYZE", raising=False)
    monkeypatch.delenv("DOC_ANALYZE_V2", raising=False)
    monkeypatch.delenv("DOC_LOOP_SQL_DEDUP", raising=False)
    assert doc_reader.doc_analyze_enabled() is False
    assert doc_reader.doc_analyze_v2_enabled() is False

    m_off = _FakeModel()
    res_off = asyncio.run(
        doc_reader.read_documents(
            q,
            context=_ctx,
            request=m_off,
            file_names=["zzz_pharmacy_medications.csv"],
            now=NOW,
            sheets_db=sheets_db,
        )
    )

    # DOC_ANALYZE=1, DOC_ANALYZE_V2=0 must equal both unset
    monkeypatch.setenv("DOC_ANALYZE", "1")
    monkeypatch.setenv("DOC_ANALYZE_V2", "0")
    assert doc_reader.doc_analyze_enabled() is False
    assert doc_reader.doc_analyze_v2_enabled() is False

    m_legacy = _FakeModel()
    res_legacy = asyncio.run(
        doc_reader.read_documents(
            q,
            context=_ctx,
            request=m_legacy,
            file_names=["zzz_pharmacy_medications.csv"],
            now=NOW,
            sheets_db=sheets_db,
            doc_analyze=True,
        )
    )
    assert res_off == res_legacy
    assert m_off.calls == 1
    assert m_legacy.calls == 1
    assert res_legacy.analysis_verified is False


# --- 2. Gate 0 tests (3 domains, 41 ME3-style + 15+ cue-positive, generic words) -
def test_gate0_three_domains_and_general_questions(tmp_path: Path) -> None:
    _, sheets_db = _build_synthetic_multi_domain_db(tmp_path)
    catalog = v2.corpus_catalog(None, sheets_db)

    # (a) >= 12 grounded open-ended questions across 3 domains
    grounded_questions = [
        # Pharmacy (4)
        "Which pharmacy medications are below reorder level or out of stock?",
        "What medications are expiring within 7 days or already expired?",
        "What is the total stock value and unit cost breakdown in pharmacy?",
        "I manage this workbook. Based on stock and expiry, what should I reorder or pull?",
        # Staff directory (4)
        "How many staff members are active or on leave in the staff directory?",
        "What is the total salary payroll across departments in the staff directory?",
        "Which staff clearance dates are overdue or expiring soon?",
        "Build an onboarding action plan for the pharmacy and nursing staff roster.",
        # Curriculum / schedule (4)
        "What is the longest prerequisite chain in this curriculum?",
        "How many total credits are in each semester of the curriculum schedule?",
        "Which courses in the curriculum depend on CS-102?",
        "How does our curriculum compare with other universities?",
    ]
    assert len(grounded_questions) >= 12
    for q in grounded_questions:
        g = v2.grounded(q, catalog)
        assert g is not None, f"Expected Gate 0 pass for: {q}"

    # (b1) >= 41 ME3-style general questions (all must decline)
    me3_general_41 = [
        "What's the weather like today?",
        "Will it rain tomorrow in Manila?",
        "How hot is it outside right now?",
        "Do I need an umbrella this afternoon?",
        "What's the forecast for the weekend?",
        "Tell me a joke.",
        "Can you tell me a fun fact about octopuses?",
        "Sing me a short song.",
        "Tell me a riddle.",
        "Who is the CEO of Nvidia?",
        "Who is the CEO of Tesla?",
        "Who is the current president of the Philippines?",
        "Who founded Microsoft?",
        "Who won the last football World Cup?",
        "How old is the Queen's eldest grandson?",
        "What is 15 percent of 240?",
        "How many ounces are in a pound?",
        "What is the square root of 144?",
        "Convert 30 degrees Celsius to Fahrenheit.",
        "What time is it?",
        "What's today's date?",
        "How many days until Christmas?",
        "Turn off the living room lights.",
        "Set the volume to fifty percent.",
        "Is the front door locked?",
        "Remind me to call mom at five.",
        "Set a timer for ten minutes.",
        "Add milk to my shopping list.",
        "What does photosynthesis mean?",
        "Explain what inflation is in simple words.",
        "What is the capital of Australia?",
        "How far is the moon from the earth?",
        "Give me a good recipe for chicken adobo.",
        "What should I cook for dinner tonight?",
        "How do I stay focused while studying?",
        "Hello, how are you?",
        "Thanks, that's all for now.",
        "Who is the Chancellor of the University of the Philippines?",
        "Who is the head of the computer science department at MIT?",
        "How much does a coffee shop franchise cost?",
        "What time does the nearest grocery close on Christmas Day?",
    ]
    assert len(me3_general_41) >= 41
    for q in me3_general_41:
        assert v2.grounded(q, catalog) is None, f"ME3 general leaked Gate 0: {q}"
        assert v2.analyze(q, sheets_db=sheets_db, now=NOW, budget_s=10.0) is None, (
            f"ME3 general answered by analyze: {q}"
        )

    # (b2) >= 15 NEW cue-positive general questions (all must decline)
    cue_positive_general_16 = [
        "Compare Python and Rust",
        "Recommend a chicken adobo recipe",
        "Which is better, cats or dogs?",
        "Give me a plan for learning Spanish",
        "What should I cook tonight?",
        "Compare Tokyo and Seoul for a five-day vacation",
        "What is the best mechanical keyboard for programming?",
        "Give me a day by day workout plan for beginners",
        "Should I buy or rent an apartment in Cebu?",
        "Explain the critical path method in project management",
        "How do I resolve a git merge conflict safely?",
        "Compare SQL and NoSQL databases for a small blog",
        "What is the current market price of gold per ounce?",
        "Give me a first week study plan for learning piano",
        "Which airline is cheaper for flying to Singapore?",
        "How much does a bakery franchise cost?",
    ]
    assert len(cue_positive_general_16) >= 15
    for q in cue_positive_general_16:
        assert v2.grounded(q, catalog) is None, f"Cue-positive general leaked Gate 0: {q}"
        assert v2.analyze(q, sheets_db=sheets_db, now=NOW, budget_s=10.0) is None, (
            f"Cue-positive general answered by analyze: {q}"
        )

    # (c) Generic-word-only questions do not ground
    generic_only_questions = [
        "Compare the best date ideas and price plans",
        "Give me a list of the best names for a puppy",
        "What is the total cost of a typical summer road trip?",
        "Show me a summary report of good status updates",
        "Where is the nicest room with natural light?",
    ]
    for q in generic_only_questions:
        assert v2.grounded(q, catalog) is None, f"Generic-only question grounded: {q}"


def test_gate0_schema_vs_value_strength_and_device_commands(tmp_path: Path) -> None:
    _, sheets_db = _build_synthetic_multi_domain_db(tmp_path)
    catalog = v2.corpus_catalog(None, sheets_db)

    # Single common words appearing only as categorical values NEVER ground
    assert v2.grounded("Which room has the best view?", catalog) is None
    assert v2.grounded("Do you have any antibiotics info?", catalog) is None
    assert v2.grounded("Is nursing a difficult career?", catalog) is None

    # Multi-word phrase values and code-like values DO ground
    g_phrase = v2.grounded("How much Amoxicillin 500mg do we have?", catalog)
    assert g_phrase is not None
    assert "amoxicillin 500mg" in g_phrase.matched_tokens

    g_code = v2.grounded("What are the details for CS-102?", catalog)
    assert g_code is not None
    assert "cs-102" in g_code.matched_tokens

    # Strength rule: 1 common/everyday schema word alone declines;
    # >= 2 schema matches or 1 rare non-everyday schema match grounds.
    assert v2.grounded("Who leads the computer science department?", catalog) is None
    assert v2.grounded("What is the salary in each department?", catalog) is not None
    assert v2.grounded("What is happening in pharmacy?", catalog) is not None

    # Frequency rule: a schema token appearing in > 2 catalog names/headers is NOT rare,
    # so 1 match alone declines while >= 2 distinct matches ground.
    freq_cards = [
        {
            "table_name": "t_clinic__ledger",
            "rel_key": "clinic_ledger.csv",
            "sheet_name": "ledger",
            "row_count": 5,
            "columns": [
                {"column": "clinic_code", "original_header": "Clinic Code", "sqltype": "TEXT"},
                {"column": "clinic_head", "original_header": "Clinic Head", "sqltype": "TEXT"},
                {"column": "triage_notes", "original_header": "Triage Notes", "sqltype": "TEXT"},
            ],
        }
    ]
    freq_cat = v2.corpus_catalog(freq_cards)
    assert freq_cat.schema_freq["clinic"] == 3
    assert freq_cat.schema_freq["triage"] == 1
    assert v2.grounded("What is a clinic?", freq_cat) is None
    assert v2.grounded("Show triage overview", freq_cat) is not None
    assert v2.grounded("Show clinic triage", freq_cat) is not None

    # Closed device/assistant command veto fires before anything else,
    # even when schema or entity words appear in the utterance.
    device_and_assistant_commands = [
        "Turn on the pharmacy lights.",
        "Turn off the living room lights.",
        "Switch on the kitchen fan.",
        "Switch off the hallway lamp.",
        "Set a timer for ten minutes.",
        "Set the alarm for six am.",
        "Set the volume to fifty percent.",
        "Set the brightness to eighty percent.",
        "Set the thermostat to twenty-four degrees.",
        "Remind me to check the pharmacy roster.",
        "Play some jazz music.",
        "Pause the playback now.",
        "Skip this track.",
        "Call Alice Rivera.",
        "Text Ben Santos about lunch.",
        "Open the curriculum schedule.",
        "Lock the front door.",
        "Unlock the storage door.",
        "Dim the bedroom lights.",
        "Add ibuprofen to my shopping list.",
        "Add bandages to my list.",
        "What time is it?",
        "What's the date today?",
        "What's the weather like?",
        "Tell me a joke.",
        "Sing me a short song.",
    ]
    assert len(v2._DEVICE_ASSISTANT_COMMAND_PATTERNS) == 19
    for cmd in device_and_assistant_commands:
        assert v2.grounded(cmd, catalog) is None, f"Device/assistant command grounded: {cmd}"
        assert v2.analyze(cmd, sheets_db=sheets_db, now=NOW, budget_s=10.0) is None


# --- 3. Router tests (7 classes x >= 3 questions across 2 domains) -------------
def test_router_seven_classes_two_domains(tmp_path: Path) -> None:
    _, sheets_db = _build_synthetic_multi_domain_db(tmp_path)
    catalog = v2.corpus_catalog(None, sheets_db)

    cases: dict[str, list[str]] = {
        "rollup": [
            "Which pharmacy medications are below reorder level or out of stock?",
            "How many staff members are active in the staff directory?",
            "What is the total salary in the staff directory and average medication cost?",
        ],
        "compare": [
            "Compare medication stock cost versus staff directory salary totals.",
            "Which department in the staff directory has more staff than Nursing?",
            "If we raise prices on analgesics by 10%, how many medications exceed budget?",
        ],
        "graph": [
            "What is the longest prerequisite chain in the curriculum schedule?",
            "Which course is the critical path bottleneck in the curriculum?",
            "How many layers and widest span exist in the staff reporting hierarchy?",
        ],
        "conflict": [
            "Do the pharmacy inventory and staff directory disagree or have conflicts?",
            "Find any suspicious mismatches or anomalies in the medication expiry dates.",
            "Are there discrepancies in the staff clearance records?",
        ],
        "plan": [
            "Give me a day by day action plan for my first week managing the pharmacy.",
            "What should I reorder or pull first from the pharmacy medications?",
            "Build a first week onboarding plan for the nursing and pharmacy staff.",
        ],
        "web": [
            "How does our curriculum compare with other universities?",
            "Compare our medication unit cost against current market benchmarks and SRP.",
            "How do our staff salaries compare to the national average?",
        ],
        "transform": [
            "Create the same structure as the curriculum schedule with new elective slots.",
            "Reproduce the hierarchy of the staff directory with updated team leads.",
            "Populate the template slots with external department heads for the staff roster.",
            "Fill in the staff directory template with next quarter roles.",
            "Replace the pharmacy reorder levels with updated targets.",
        ],
    }

    for expected_cls, questions in cases.items():
        assert len(questions) >= 3
        for q in questions:
            g = v2.grounded(q, catalog)
            assert g is not None, f"Expected grounding for {expected_cls}: {q}"
            got_cls = v2.route(q, g)
            assert got_cls == expected_cls, f"For {q!r}: expected {expected_cls}, got {got_cls}"

            res = v2.analyze(q, sheets_db=sheets_db, now=NOW, budget_s=10.0)
            if expected_cls in ("rollup", "plan"):
                assert res is not None and res.status == "accepted"
                assert res.analysis_verified is True
                assert res.calls == 0
            else:
                assert res is None, f"Class {expected_cls} must return None in 414a: {q}"


# --- 4. table_rollup tests (threshold, zero stock, status, ISO dates, ranking) -
def test_table_rollup_and_non_alphabetical_ranking(tmp_path: Path) -> None:
    _, sheets_db = _build_synthetic_multi_domain_db(tmp_path)
    catalog = v2.corpus_catalog(None, sheets_db)

    # Ranking must NEVER pick aaa_overview alphabetically over zzz_pharmacy_medications
    q = "Which medications are below reorder level or expiring soon?"
    ranked = v2.rank_tables(catalog, q)
    assert ranked[0].table_name.endswith("zzz_pharmacy_medications")
    aaa_entry = next(t for t in ranked if t.table_name.endswith("aaa_overview"))
    assert ranked.index(ranked[0]) < ranked.index(aaa_entry)

    pharm_entry = ranked[0]
    res = v2.table_rollup(sheets_db, pharm_entry, q, REPORT_DATE, top_k=3)

    # Threshold check: qty <= reorder_level (MED-101=0, MED-102=5, MED-103=8, MED-104=12)
    thr = res.metrics["threshold"]
    assert thr["count"] == 4
    assert thr["zero_count"] == 1
    assert thr["items"][0] == "Amoxicillin 500mg"
    assert len(thr["items"]) == 3  # top_k=3

    # Status counts for categorical item_status, NOT trusting broken expiry_status="Critical"
    status_counts = res.metrics["status_counts"]
    assert "item_status" in status_counts
    assert status_counts["item_status"] == {"Active": 4, "Reorder": 3, "Out of Stock": 1}
    assert "expiry_status" not in status_counts

    # Date-window buckets computed by ISO arithmetic against FIXED report_date 2026-12-04:
    # past_due (< 2026-12-04): 2026-11-20, 2026-12-01 -> 2
    # imminent_7d (2026-12-04..2026-12-11): 2026-12-06, 2026-12-10 -> 2
    # soon_30d (2026-12-12..2027-01-03): 2026-12-20, 2027-01-02 -> 2
    dw = res.metrics["date_windows"]
    assert dw["report_date"] == "2026-12-04"
    assert dw["past_due"] == 2
    assert dw["imminent_7d"] == 2
    assert dw["soon_30d"] == 2

    # End-to-end analyze selects the non-alphabetical pharmacy file
    doc_res = v2.analyze(q, sheets_db=sheets_db, now=NOW, budget_s=10.0)
    assert doc_res is not None
    assert doc_res.status == "accepted"
    assert doc_res.analysis_verified is True
    assert doc_res.calls == 0
    assert doc_res.sources == ["zzz_pharmacy_medications.csv"]
    assert doc_res.spoken is not None
    assert len(doc_res.spoken.split()) <= 45
    assert "aaa_overview" not in doc_res.spoken.lower()


# --- 5. Faithfulness gate tests -----------------------------------------------
def test_faithfulness_gate_drops_fabrications_and_abstains_on_zero_overlap(
    tmp_path: Path,
) -> None:
    _, sheets_db = _build_synthetic_multi_domain_db(tmp_path)
    catalog = v2.corpus_catalog(None, sheets_db)
    pharm_entry = next(t for t in catalog.tables if "pharmacy" in t.table_name)
    q = "Which pharmacy medications are below reorder level or expiring?"
    prim = v2.table_rollup(sheets_db, pharm_entry, q, REPORT_DATE, top_k=5)

    # (a) Fabricated bullet dropped; 1-step derivation & rounding pass
    # total_rows=8, past_due=2 -> 8-2=6 (1-step), 100*2/8=25% (1-step),
    # avg(unit_cost) = 130.0 / 8 = 16.25 -> rounded 16 passes (<= 0.5 tol)
    good_bullet = "- Medications: 4 items at or below Reorder Level."
    derived_bullet = "- Medications: 6 items are not past due, and 25% of rows are past due."
    rounded_bullet = "- Medications: average Unit Cost is about 16."
    fabricated_num_bullet = "- Medications: 843 items are recalled."
    fabricated_entity_bullet = "- Medications: Phantom Syrup SKU-843 has 4 units."

    rendered = v2.Rendered(
        headline="From your files, in Medications: 4 items at or below reorder level.",
        sections=(
            good_bullet,
            derived_bullet,
            rounded_bullet,
            fabricated_num_bullet,
            fabricated_entity_bullet,
        ),
        sources=("zzz_pharmacy_medications.csv",),
    )
    ver = v2.verify(rendered, [prim], q)
    assert ver.accepted is True
    assert good_bullet in ver.sections
    assert derived_bullet in ver.sections
    assert rounded_bullet in ver.sections
    assert fabricated_num_bullet in ver.dropped
    assert fabricated_entity_bullet in ver.dropped
    assert fabricated_num_bullet not in ver.sections
    assert fabricated_entity_bullet not in ver.sections

    # (b) Untraceable headline falls back ONCE to deterministic top-2 headline
    bad_headline_rendered = v2.Rendered(
        headline="From your files, Phantom Clinic reports 98765 expired units.",
        sections=(good_bullet,),
        sources=("zzz_pharmacy_medications.csv",),
    )
    ver_fb = v2.verify(bad_headline_rendered, [prim], q)
    assert ver_fb.accepted is True
    assert "98765" not in ver_fb.headline
    assert "Phantom Clinic" not in ver_fb.headline
    assert ver_fb.headline.startswith("From your files,")
    assert len(ver_fb.headline.split()) <= 45

    # (c) Nothing relevant -> abstain (accepted=False, DocResult("none"))
    ver_empty = v2.verify(rendered, [], q)
    assert ver_empty.accepted is False
    assert ver_empty.as_doc_result().status == "none"

    # (d) Canned-sentence regression impossible: Categories-style digest for unrelated question
    cat_prim = v2.PrimitiveResult(
        primitive="table_rollup",
        table_name="t_store__categories",
        file="store_inventory.xlsx",
        sheet="Categories",
        report_date=REPORT_DATE,
        row_count=14,
        facts=(
            v2.Fact(
                kind="row_count",
                text="Categories has 14 rows",
                numbers=(14.0,),
                entities=("Categories",),
                relevance=2.0,
            ),
        ),
        metrics={"row_count": 14},
        matched_tokens=(),
    )
    unrelated_q = "What is the longest prerequisite chain in the curriculum?"
    cat_rendered = v2.render([cat_prim], question=unrelated_q)
    ver_zero = v2.verify(cat_rendered, [cat_prim], unrelated_q)
    assert ver_zero.accepted is False
    assert ver_zero.reason == "zero_overlap"
    assert ver_zero.as_doc_result().status == "none"

    # (e) Budget guard (< 2.0 s remaining declines)
    assert (
        v2.analyze(
            q,
            sheets_db=sheets_db,
            now=NOW,
            budget_s=6.0,
            started=time.monotonic() - 4.5,
        )
        is None
    )


# --- 6. doc_reader V2 hook & ci_gate record tests -----------------------------
def test_doc_reader_v2_hook_and_ci_gate_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus_dir, sheets_db = _build_synthetic_multi_domain_db(tmp_path)

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [{"source": "zzz_pharmacy_medications.csv", "id": "p1", "text": "stock table"}]

    class _NeverCalledModel:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(
            self, system: str, content: str, schema: dict[str, Any] | None = None, **_: Any
        ) -> str:
            self.calls += 1
            return json.dumps({"status": "none"})

    model = _NeverCalledModel()
    monkeypatch.setenv("DOC_ANALYZE_V2", "1")
    v2_res = asyncio.run(
        doc_reader.read_documents(
            "What should I reorder or pull first from the pharmacy medications?",
            context=_ctx,
            request=model,
            file_names=["zzz_pharmacy_medications.csv"],
            now=NOW,
            budget_s=10.0,
            sheets_db=sheets_db,
        )
    )
    assert v2_res.status == "accepted"
    assert v2_res.analysis_verified is True
    assert v2_res.calls == 0
    assert model.calls == 0

    # ci_gate record fields: flag OFF vs flag ON
    cg = _load_ci_gate()
    q_path = tmp_path / "questions.jsonl"
    rubric_row = {
        "id": "syn-001",
        "tier": "core",
        "stratum": "inventory",
        "unanswerable": False,
        "question": "Which pharmacy medications are below reorder level?",
        "gold_answer": "4 items below reorder level including Amoxicillin 500mg.",
        "files": ["zzz_pharmacy_medications.csv"],
        "requires": [],
        "web_fact": None,
        "scoring": {
            "type": "rubric",
            "must_do": [
                "States 4 items at or below reorder level",
                "Names Amoxicillin 500mg at zero stock",
            ],
        },
    }
    q_path.write_text(json.dumps(rubric_row) + "\n", encoding="utf-8")

    # Build minimal corpus.db so run_questions_stage can run with fake ask_fn
    db_path = tmp_path / "corpus.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE files (rel_key TEXT PRIMARY KEY, status TEXT)")
    conn.execute("CREATE TABLE file_cards (rel_key TEXT PRIMARY KEY, card_text TEXT)")
    conn.commit()
    conn.close()

    # Flag OFF record
    out_off = tmp_path / "out_off"

    async def _fake_ask_off(row: Any) -> dict[str, Any]:
        return {
            "status": "none",
            "spoken": "",
            "file": None,
            "files": [],
            "calls": 1,
            "seconds": 0.01,
            "tokens_in": 0,
            "tokens_out": 0,
        }

    cg.run_questions_stage(
        questions_path=q_path,
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_off,
        flags={"DOC_ANALYZE": "1", "DOC_ANALYZE_V2": "0"},
        ask_fn=_fake_ask_off,
    )
    rec_off = json.loads(
        (out_off / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert rec_off["verdict"] == "abstain"
    assert rec_off["analysis_verified"] is False
    assert rec_off["analysis_sections"] == []
    assert rec_off["faithfulness_dropped"] == []
    assert rec_off["rubric_sections"] is None

    # Flag ON record: rubric_sections scores spoken+sections, verdict still scores spoken
    out_on = tmp_path / "out_on"

    async def _fake_ask_on(row: Any) -> dict[str, Any]:
        return {
            "status": "accepted",
            "spoken": "From your files, 4 items are below reorder level.",
            "file": "zzz_pharmacy_medications.csv",
            "files": ["zzz_pharmacy_medications.csv"],
            "calls": 0,
            "seconds": 0.01,
            "tokens_in": 0,
            "tokens_out": 0,
            "analysis_verified": True,
            "analysis_sections": [
                (
                    "- Medications: 4 items at or below Reorder Level "
                    "(1 at zero stock): Amoxicillin 500mg"
                )
            ],
            "faithfulness_dropped": ["- Medications: 999 recalled"],
        }

    cg.run_questions_stage(
        questions_path=q_path,
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_on,
        flags={"DOC_ANALYZE_V2": "1"},
        ask_fn=_fake_ask_on,
    )
    rec_on = json.loads(
        (out_on / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert rec_on["analysis_verified"] is True
    assert len(rec_on["analysis_sections"]) == 1
    assert rec_on["faithfulness_dropped"] == ["- Medications: 999 recalled"]
    # spoken alone missed Amoxicillin 500mg (1/2 -> wrong), while spoken+sections got 2/2 -> 1.0
    assert rec_on["verdict"] == "wrong"
    assert rec_on["rubric_sections"] is not None
    assert rec_on["rubric_sections"]["rubric_met"] == 2
    assert rec_on["rubric_sections"]["rubric_total"] == 2
    assert rec_on["rubric_sections"]["score"] == 1.0
    assert "verdict" not in rec_on["rubric_sections"]


# --- 7. Zero-leakage lint test ------------------------------------------------
def test_doc_analyze_v2_has_no_dataset_specific_strings() -> None:
    mod_path = REPO_ROOT / "pipeline" / "src" / "voice_pipeline" / "doc_analyze_v2.py"
    source_lower = mod_path.read_text(encoding="utf-8").lower()
    forbidden = (
        "mighty",
        "7-eleven",
        "7-11",
        "san juan",
        "nestle",
        "ai 301",
        "mt 111",
        "bounty ube",
        "glenn borja",
        "maria santos",
        "up diliman",
    )
    for term in forbidden:
        assert term not in source_lower, (
            f"Dataset-specific string {term!r} leaked into doc_analyze_v2.py"
        )


# --- 8. Fix-request 2: scope, relevance, labels, qty choice, identifiers, cross-check -
def test_scope_relevance_labels_qty_barcode_and_crosscheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheet_sql = _sheet_sql()
    _, sheets_db = _build_synthetic_multi_domain_db(tmp_path)

    # (a) Single-fact questions: is_open_ended is False, V2 never runs on answered normal lane
    single_fact_qs = [
        "How many items are flagged for reorder?",
        "What's the total number of units on hand?",
        "How many days does the supplier take to deliver?",
        "How many branches are in the northern region?",
        "Which store has the most stock value?",
    ]
    for q in single_fact_qs:
        assert v2.is_open_ended(q) is False, f"Expected single-fact False for: {q}"

    # (b) Open-ended questions: is_open_ended is True
    open_ended_qs = [
        "What should I reorder first, move between stores, or pull off the shelf?",
        (
            "I'm taking over the main branch on Monday, "
            "what should I do in my first week, day by day?"
        ),
    ]
    for q in open_ended_qs:
        assert v2.is_open_ended(q) is True, f"Expected open-ended True for: {q}"

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [
            {
                "source": "zzz_pharmacy_medications.csv",
                "id": "p1",
                "text": "Pharmacy sheet lists 8 SKUs with reorder levels and stock.",
            }
        ]

    class _AnsweredNormalModel:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(
            self, system: str, content: str, schema: dict[str, Any] | None = None, **_: Any
        ) -> str:
            self.calls += 1
            return json.dumps(
                {
                    "status": "answer",
                    "answer": "8",
                    "file": "zzz_pharmacy_medications.csv",
                    "quote": "Pharmacy sheet lists 8 SKUs with reorder levels and stock.",
                    "calc": None,
                    "web_question": None,
                }
            )

    v2_calls = 0
    real_analyze = v2.analyze

    def _counting_analyze(*args: Any, **kwargs: Any) -> Any:
        nonlocal v2_calls
        v2_calls += 1
        return real_analyze(*args, **kwargs)

    monkeypatch.setattr(v2, "analyze", _counting_analyze)
    for q in single_fact_qs:
        monkeypatch.setenv("DOC_ANALYZE_V2", "0")
        m_off = _AnsweredNormalModel()
        res_off = asyncio.run(
            doc_reader.read_documents(
                q,
                context=_ctx,
                request=m_off,
                file_names=["zzz_pharmacy_medications.csv"],
                now=NOW,
                budget_s=10.0,
                sheets_db=sheets_db,
            )
        )
        monkeypatch.setenv("DOC_ANALYZE_V2", "1")
        m_on = _AnsweredNormalModel()
        res_on = asyncio.run(
            doc_reader.read_documents(
                q,
                context=_ctx,
                request=m_on,
                file_names=["zzz_pharmacy_medications.csv"],
                now=NOW,
                budget_s=10.0,
                sheets_db=sheets_db,
            )
        )
        assert res_on == res_off
        assert res_on.status == "accepted"
        assert res_on.analysis_verified is False
        assert m_on.calls == 1
        assert v2_calls == 0

    # Post-miss fallback: single-fact question runs V2 ONLY AFTER normal lane misses
    class _MissNormalModel:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(
            self, system: str, content: str, schema: dict[str, Any] | None = None, **_: Any
        ) -> str:
            self.calls += 1
            return json.dumps({"status": "none"})

    monkeypatch.setenv("DOC_ANALYZE_V2", "1")
    miss_model = _MissNormalModel()
    rescued = asyncio.run(
        doc_reader.read_documents(
            "How many items are flagged for reorder?",
            context=_ctx,
            request=miss_model,
            file_names=["zzz_pharmacy_medications.csv"],
            now=NOW,
            budget_s=10.0,
            sheets_db=sheets_db,
        )
    )
    assert miss_model.calls == 1
    assert v2_calls == 1
    assert rescued.status == "accepted"
    assert rescued.analysis_verified is True

    monkeypatch.setattr(v2, "analyze", real_analyze)

    # (c) Relevance: delivery-days question over fixture with Item Status facts abstains
    rel_dir = tmp_path / "rel_corpus"
    rel_dir.mkdir(parents=True, exist_ok=True)
    rel_db = tmp_path / "rel.db.sheets.db"
    sup_csv = rel_dir / "supplier_catalog.csv"
    _write_csv(
        sup_csv,
        ["sku", "item_name", "supplier", "item_status", "qty", "reorder_level"],
        [
            ["S-1", "Gauze Pad", "MedSupply", "Active", 30, 10],
            ["S-2", "Saline Bottle", "MedSupply", "Reorder", 4, 10],
            ["S-3", "Bandage Roll", "MedSupply", "Discontinued", 0, 5],
            ["S-4", "Alcohol Prep", "MedSupply", "Active", 40, 10],
            ["S-5", "Cotton Swab", "MedSupply", "Active", 50, 10],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(rel_db, sup_csv, "supplier_catalog.csv", normalize_dates=True)
    assert len(v2.corpus_catalog(None, rel_db).tables) == 1
    assert (
        v2.analyze(
            "How many days does the supplier take to deliver?",
            sheets_db=rel_db,
            now=NOW,
            budget_s=10.0,
        )
        is None
    )

    # (d) Labels carry file stem + sheet, distinguishing two files with the same sheet name
    lbl_dir = tmp_path / "lbl_corpus"
    lbl_dir.mkdir(parents=True, exist_ok=True)
    lbl_db = tmp_path / "lbl.db.sheets.db"
    north_csv = lbl_dir / "north_clinic_stock.csv"
    south_csv = lbl_dir / "south_clinic_stock.csv"
    _write_csv(
        north_csv,
        ["sku", "item_name", "qty", "reorder_level"],
        [
            ["N1", "Gloves Box", 2, 10],
            ["N2", "Mask Pack", 40, 10],
            ["N3", "Gauze Roll", 30, 10],
            ["N4", "Tape Roll", 25, 10],
            ["N5", "Soap Bar", 18, 10],
            ["N6", "Wipes Pack", 22, 10],
        ],
    )
    _write_csv(
        south_csv,
        ["sku", "item_name", "qty", "reorder_level"],
        [
            ["S1", "Syringe Pack", 1, 10],
            ["S2", "Swab Box", 50, 10],
            ["S3", "Cotton Roll", 33, 10],
            ["S4", "Splint Set", 28, 10],
            ["S5", "Bandage Roll", 41, 10],
            ["S6", "Mask Box", 36, 10],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        lbl_db, north_csv, "north_clinic_stock.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(
        lbl_db, south_csv, "south_clinic_stock.csv", normalize_dates=True
    )
    conn = sqlite3.connect(str(lbl_db))
    conn.execute("UPDATE sheet_cards SET sheet_name = 'Inventory'")
    conn.commit()
    conn.close()
    lbl_res = v2.analyze(
        "What should I reorder first across both clinics?",
        sheets_db=lbl_db,
        now=NOW,
        budget_s=10.0,
    )
    assert lbl_res is not None
    assert lbl_res.spoken is not None
    assert "north_clinic_stock / Inventory" in lbl_res.spoken
    assert any("north_clinic_stock / Inventory" in s for s in lbl_res.analysis_sections)
    assert any("south_clinic_stock / Inventory" in s for s in lbl_res.analysis_sections)

    # (e) Quantity column choice: shelf_qty vs total_qty prefers total_qty & names it
    qty_dir = tmp_path / "qty_corpus"
    qty_dir.mkdir(parents=True, exist_ok=True)
    qty_db = tmp_path / "qty.db.sheets.db"
    qty_csv = qty_dir / "clinic_stock.csv"
    _write_csv(
        qty_csv,
        ["sku", "item_name", "shelf_qty", "total_qty", "reorder_level"],
        [
            ["Q-1", "Aspirin Pack", 1, 25, 10],
            ["Q-2", "Vitamin Bottle", 2, 30, 10],
            ["Q-3", "Antiseptic Cream", 4, 5, 10],
            ["Q-4", "Saline Rinse", 5, 40, 10],
            ["Q-5", "Gauze Pad", 6, 50, 10],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(qty_db, qty_csv, "clinic_stock.csv", normalize_dates=True)
    qty_cat = v2.corpus_catalog(None, qty_db)
    qty_roll = v2.table_rollup(
        qty_db, qty_cat.tables[0], "Which items are below reorder?", REPORT_DATE
    )
    assert qty_roll.metrics["threshold"]["qty_column"] == "total_qty"
    assert qty_roll.metrics["threshold"]["count"] == 1
    assert qty_roll.metrics["threshold"]["items"] == ["Antiseptic Cream"]
    thr_fact = next(f for f in qty_roll.facts if f.kind == "threshold")
    assert "total_qty" in thr_fact.text

    # Ambiguous partial quantity columns only -> threshold fact skipped
    amb_csv = qty_dir / "ambiguous_stock.csv"
    _write_csv(
        amb_csv,
        ["sku", "item_name", "shelf_qty", "stockroom_qty", "reorder_level"],
        [
            ["A-1", "Bandage", 1, 12, 5],
            ["A-2", "Tape", 2, 15, 5],
            ["A-3", "Swabs", 8, 20, 5],
            ["A-4", "Gloves", 10, 25, 5],
            ["A-5", "Masks", 12, 30, 5],
        ],
    )
    amb_db = tmp_path / "amb.db.sheets.db"
    sheet_sql.ingest_spreadsheet_file(amb_db, amb_csv, "ambiguous_stock.csv", normalize_dates=True)
    amb_cat = v2.corpus_catalog(None, amb_db)
    amb_roll = v2.table_rollup(
        amb_db, amb_cat.tables[0], "Which items are below reorder?", REPORT_DATE
    )
    assert "threshold" not in amb_roll.metrics
    assert not any(f.kind == "threshold" for f in amb_roll.facts)

    # (f) Barcode & identifier columns produce no numeric summary fact
    bc_dir = tmp_path / "bc_corpus"
    bc_dir.mkdir(parents=True, exist_ok=True)
    bc_db = tmp_path / "bc.db.sheets.db"
    bc_csv = bc_dir / "warehouse_barcodes.csv"
    _write_csv(
        bc_csv,
        ["barcode", "account_number", "record_tag", "item_name", "qty"],
        [
            [4800016644801, 100201, 9001, "Alpha Pack", 10],
            [4800016644802, 100202, 9002, "Beta Pack", 20],
            [4800016644803, 100203, 9003, "Gamma Pack", 30],
            [4800016644804, 100204, 9004, "Delta Pack", 40],
            [4800016644805, 100205, 9005, "Epsilon Pack", 50],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(bc_db, bc_csv, "warehouse_barcodes.csv", normalize_dates=True)
    bc_cat = v2.corpus_catalog(None, bc_db)
    bc_roll = v2.table_rollup(
        bc_db, bc_cat.tables[0], "What is the total qty and barcode?", REPORT_DATE
    )
    numeric_keys = set(bc_roll.metrics.get("numeric", {}).keys())
    assert "barcode" not in numeric_keys
    assert "account_number" not in numeric_keys
    assert "record_tag" not in numeric_keys
    assert "qty" in numeric_keys
    # the file label itself contains the word; only a MEASURE fact about the column is forbidden
    assert not any("barcode:" in f.text.lower() for f in bc_roll.facts)

    # (g) Threshold-vs-status contradiction drops threshold fact & records reason
    cc_dir = tmp_path / "cc_corpus"
    cc_dir.mkdir(parents=True, exist_ok=True)
    cc_db = tmp_path / "cc.db.sheets.db"
    cc_csv = cc_dir / "clinic_reorder_status.csv"
    _write_csv(
        cc_csv,
        ["sku", "item_name", "qty", "reorder_level", "item_status"],
        [
            ["C-1", "Gauze", 20, 5, "Active"],
            ["C-2", "Gloves", 25, 5, "Reorder"],
            ["C-3", "Masks", 30, 5, "Reorder"],
            ["C-4", "Swabs", 40, 5, "Active"],
            ["C-5", "Tape", 50, 5, "Active"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        cc_db, cc_csv, "clinic_reorder_status.csv", normalize_dates=True
    )
    cc_cat = v2.corpus_catalog(None, cc_db)
    cc_roll = v2.table_rollup(
        cc_db, cc_cat.tables[0], "How many items are flagged for reorder?", REPORT_DATE
    )
    assert not any(f.kind == "threshold" for f in cc_roll.facts)
    assert any("contradicted_by_status" in d for d in cc_roll.dropped_facts)

    cc_res = v2.analyze(
        "How many items are flagged for reorder?",
        sheets_db=cc_db,
        now=NOW,
        budget_s=10.0,
    )
    assert cc_res is not None
    assert cc_res.status == "accepted"
    assert cc_res.spoken is not None
    assert "0 items" not in cc_res.spoken
    assert "Reorder (2)" in cc_res.spoken
    assert any("contradicted_by_status" in d for d in cc_res.faithfulness_dropped)


# --- 9. Fix-request 4: qty ties, _norm_name, entity scoping, section hygiene --
def test_entity_scoping_name_normalisation_and_section_hygiene(tmp_path: Path) -> None:
    sheet_sql = _sheet_sql()

    # (a) Shared _norm_name normaliser across punctuation, &/and, number words, and plurals
    assert v2._norm_name("Seven-Eleven") == "7 11"
    assert v2._norm_name("7-Eleven") == "7 11"
    assert v2._norm_name("7 eleven") == "7 11"
    assert v2._norm_name("7-11") == "7 11"
    assert v2._norm_name("North Clinics & Stores") == "north clinic store"
    assert v2._norm_name("North and South Clinics") == "north south clinic"

    # (b) Quantity tie -> skip threshold; qty > store_qty -> qty wins
    tie_dir = tmp_path / "tie_corpus"
    tie_dir.mkdir(parents=True, exist_ok=True)
    tie_db = tmp_path / "tie.db.sheets.db"
    tie_csv = tie_dir / "tie_stock.csv"
    _write_csv(
        tie_csv,
        ["sku", "item_name", "total_qty", "available_qty", "reorder_level"],
        [
            ["T-1", "Item One", 1, 20, 5],
            ["T-2", "Item Two", 2, 25, 5],
            ["T-3", "Item Three", 15, 30, 5],
            ["T-4", "Item Four", 20, 35, 5],
            ["T-5", "Item Five", 25, 40, 5],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(tie_db, tie_csv, "tie_stock.csv", normalize_dates=True)
    tie_cat = v2.corpus_catalog(None, tie_db)
    tie_roll = v2.table_rollup(
        tie_db, tie_cat.tables[0], "Which items are below reorder?", REPORT_DATE
    )
    assert "threshold" not in tie_roll.metrics
    assert not any(f.kind == "threshold" for f in tie_roll.facts)

    store_qty_db = tmp_path / "store_qty.db.sheets.db"
    store_qty_csv = tie_dir / "store_vs_qty.csv"
    _write_csv(
        store_qty_csv,
        ["sku", "item_name", "store_qty", "qty", "reorder_level"],
        [
            ["SQ-1", "Bandage", 1, 30, 10],
            ["SQ-2", "Saline", 2, 4, 10],
            ["SQ-3", "Swabs", 20, 25, 10],
            ["SQ-4", "Gloves", 30, 35, 10],
            ["SQ-5", "Masks", 40, 45, 10],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        store_qty_db, store_qty_csv, "store_vs_qty.csv", normalize_dates=True
    )
    sq_cat = v2.corpus_catalog(None, store_qty_db)
    sq_roll = v2.table_rollup(
        store_qty_db, sq_cat.tables[0], "Which items are below reorder?", REPORT_DATE
    )
    assert sq_roll.metrics["threshold"]["qty_column"] == "qty"
    assert sq_roll.metrics["threshold"]["items"] == ["Saline"]

    # (c) Entity scoping: North Clinic vs South Clinic vs both clinics
    sc_dir = tmp_path / "sc_corpus"
    sc_dir.mkdir(parents=True, exist_ok=True)
    sc_db = tmp_path / "sc.db.sheets.db"
    north_csv = sc_dir / "north_clinic_stock.csv"
    south_csv = sc_dir / "south_clinic_stock.csv"
    _write_csv(
        north_csv,
        ["sku", "item_name", "category", "qty", "reorder_level", "expiry_date", "Active?"],
        [
            ["N1", "Gloves Box", "Supplies", 2, 10, "2026-12-06", "Yes"],
            ["N2", "Mask Pack", "Supplies", 40, 10, "2027-02-01", "Yes"],
            ["N3", "Gauze Roll", "Wound", 30, 10, "2027-03-01", "Yes"],
            ["N4", "Tape Roll", "Wound", 25, 10, "2027-04-01", "Yes"],
            ["N5", "Soap Bar", "Hygiene", 18, 10, "2027-05-01", "No"],
        ],
    )
    _write_csv(
        south_csv,
        ["sku", "item_name", "category", "qty", "reorder_level", "expiry_date", "Active?"],
        [
            ["S1", "Syringe Pack", "Supplies", 0, 10, "2026-11-10", "Yes"],
            ["S2", "Swab Box", "Wound", 50, 10, "2027-02-01", "Yes"],
            ["S3", "Cotton Roll", "Wound", 33, 10, "2027-03-01", "Yes"],
            ["S4", "Splint Set", "Ortho", 28, 10, "2027-04-01", "Yes"],
            ["S5", "Bandage Roll", "Wound", 41, 10, "2027-05-01", "No"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        sc_db, north_csv, "north_clinic_stock.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(
        sc_db, south_csv, "south_clinic_stock.csv", normalize_dates=True
    )
    conn = sqlite3.connect(str(sc_db))
    conn.execute("UPDATE sheet_cards SET sheet_name = 'Inventory'")
    conn.commit()
    conn.close()

    for north_q in (
        "What should I reorder first at North Clinic?",
        "I'm taking over North Clinic on Monday, what should I do in my first week?",
    ):
        north_res = v2.analyze(north_q, sheets_db=sc_db, now=NOW, budget_s=10.0)
        assert north_res is not None
        assert north_res.status == "accepted"
        assert north_res.spoken is not None
        assert "north_clinic_stock / Inventory" in north_res.spoken
        assert "south_clinic_stock" not in north_res.spoken
        assert not any("south_clinic_stock" in s for s in north_res.analysis_sections)
        assert north_res.sources == ["north_clinic_stock.csv"]
        # Section hygiene: no Top Category or Active? flag counts on plain reorder/plan asks
        assert "top category" not in north_res.spoken.lower()
        assert not any("top category" in s.lower() for s in north_res.analysis_sections)
        assert "active?" not in north_res.spoken.lower()
        assert not any("active?" in s.lower() for s in north_res.analysis_sections)

    both_res = v2.analyze(
        "What should I reorder first across both clinics?",
        sheets_db=sc_db,
        now=NOW,
        budget_s=10.0,
    )
    assert both_res is not None
    assert both_res.spoken is not None
    assert any("north_clinic_stock / Inventory" in s for s in both_res.analysis_sections)
    assert any("south_clinic_stock / Inventory" in s for s in both_res.analysis_sections)

    # (d) Number-word entity scoping: Seven-Eleven depot vs 7_11_depot_stock.csv
    num_dir = tmp_path / "num_corpus"
    num_dir.mkdir(parents=True, exist_ok=True)
    num_db = tmp_path / "num.db.sheets.db"
    depot_711_csv = num_dir / "7_11_depot_stock.csv"
    depot_west_csv = num_dir / "west_depot_stock.csv"
    _write_csv(
        depot_711_csv,
        ["sku", "item_name", "qty", "reorder_level", "expiry_date"],
        [
            ["D1", "Sparkling Water", 3, 12, "2026-12-07"],
            ["D2", "Oat Milk", 30, 10, "2027-02-01"],
            ["D3", "Green Tea", 25, 10, "2027-03-01"],
            ["D4", "Rice Crackers", 40, 10, "2027-04-01"],
            ["D5", "Granola Bar", 50, 10, "2027-05-01"],
        ],
    )
    _write_csv(
        depot_west_csv,
        ["sku", "item_name", "qty", "reorder_level", "expiry_date"],
        [
            ["W1", "Protein Shake", 0, 12, "2026-11-01"],
            ["W2", "Almond Milk", 30, 10, "2027-02-01"],
            ["W3", "Black Coffee", 25, 10, "2027-03-01"],
            ["W4", "Corn Chips", 40, 10, "2027-04-01"],
            ["W5", "Fruit Cup", 50, 10, "2027-05-01"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        num_db, depot_711_csv, "7_11_depot_stock.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(
        num_db, depot_west_csv, "west_depot_stock.csv", normalize_dates=True
    )
    for seven_q in (
        "What should I reorder first at Seven-Eleven depot?",
        "I'm taking over Seven-Eleven on Monday, what should I do in my first week?",
    ):
        seven_res = v2.analyze(seven_q, sheets_db=num_db, now=NOW, budget_s=10.0)
        assert seven_res is not None
        assert seven_res.status == "accepted"
        assert seven_res.spoken is not None
        assert "7_11_depot_stock" in seven_res.spoken
        assert "west_depot_stock" not in seven_res.spoken
        assert not any("west_depot_stock" in s for s in seven_res.analysis_sections)
        assert seven_res.sources == ["7_11_depot_stock.csv"]

    # (e) Section hygiene: Top Category & Active? flag counts appear only when asked
    _, multi_db = _build_synthetic_multi_domain_db(tmp_path / "hygiene")
    reorder_res = v2.analyze(
        "What should I reorder first from the pharmacy medications?",
        sheets_db=multi_db,
        now=NOW,
        budget_s=10.0,
    )
    assert reorder_res is not None
    assert reorder_res.spoken is not None
    assert "top category" not in reorder_res.spoken.lower()
    assert not any("top category" in s.lower() for s in reorder_res.analysis_sections)

    mix_res = v2.analyze(
        "show me the category mix",
        sheets_db=multi_db,
        now=NOW,
        budget_s=10.0,
    )
    assert mix_res is not None
    assert mix_res.status == "accepted"
    assert mix_res.spoken is not None
    assert "top category:" in mix_res.spoken.lower()

    active_res = v2.analyze(
        "How many items are active or inactive in North Clinic?",
        sheets_db=sc_db,
        now=NOW,
        budget_s=10.0,
    )
    assert active_res is not None
    assert active_res.status == "accepted"
    assert active_res.spoken is not None
    assert "active? counts:" in active_res.spoken.lower()
    assert "south_clinic_stock" not in active_res.spoken


# --- 10. Fix-request 5: collective cues, generic entity words, Active? leak, plan headline -
def test_fix_request_5_collective_scoping_flag_hygiene_and_plan_headline(tmp_path: Path) -> None:
    sheet_sql = _sheet_sql()
    fr5_dir = tmp_path / "fr5_corpus"
    fr5_dir.mkdir(parents=True, exist_ok=True)
    fr5_db = tmp_path / "fr5.db.sheets.db"

    north_shop_csv = fr5_dir / "north_shop_stock.csv"
    east_market_csv = fr5_dir / "east_market_stock.csv"
    _write_csv(
        north_shop_csv,
        [
            "sku",
            "item_name",
            "category",
            "qty",
            "reorder_level",
            "expiry_date",
            "Active?",
            "item_status",
        ],
        [
            ["N-1", "Oat Drink", "Beverage", 0, 10, "2026-11-15", "Active", "Reorder"],
            ["N-2", "Green Juice", "Beverage", 3, 10, "2026-12-06", "Active", "Reorder"],
            ["N-3", "Rice Cake", "Snacks", 25, 10, "2026-12-08", "Active", "Active"],
            ["N-4", "Chili Oil", "Condiments", 30, 10, "2026-12-18", "Active", "Active"],
            ["N-5", "Seaweed Pack", "Snacks", 40, 10, "2027-02-01", "Active", "Active"],
            ["N-6", "Herbal Tea", "Beverage", 50, 10, "2026-11-25", "Discontinued", "Active"],
        ],
    )
    _write_csv(
        east_market_csv,
        ["sku", "item_name", "category", "qty", "reorder_level", "expiry_date", "Active?"],
        [
            ["E-1", "Soy Sauce", "Condiments", 1, 12, "2026-12-05", "Active"],
            ["E-2", "Corn Chips", "Snacks", 4, 12, "2026-12-09", "Active"],
            ["E-3", "Honey Jar", "Pantry", 5, 10, "2027-01-15", "Active"],
            ["E-4", "Olive Oil", "Pantry", 35, 10, "2027-03-01", "Active"],
            ["E-5", "Black Pepper", "Spices", 45, 10, "2027-04-01", "Active"],
            ["E-6", "Curry Powder", "Spices", 55, 10, "2027-05-01", "Discontinued"],
        ],
    )
    sheet_sql.ingest_spreadsheet_file(
        fr5_db, north_shop_csv, "north_shop_stock.csv", normalize_dates=True
    )
    sheet_sql.ingest_spreadsheet_file(
        fr5_db, east_market_csv, "east_market_stock.csv", normalize_dates=True
    )
    conn = sqlite3.connect(str(fr5_db))
    conn.execute("UPDATE sheet_cards SET sheet_name = 'Inventory'")
    conn.commit()
    conn.close()

    fr5_cat = v2.corpus_catalog(None, fr5_db)
    assert len(fr5_cat.tables) == 2

    # 1(a) Generic container/place words never ground or scope by themselves
    for generic_q in (
        "Where is the nearest shop?",
        "Which shop has stock?",
        "Show me the warehouse inventory list",
        "Which store branch has the best depot location?",
    ):
        assert v2.grounded(generic_q, fr5_cat) is None, f"Generic-word leak: {generic_q}"

    assert v2._name_match_tokens("north_shop_stock", "What should I reorder at the shop?") == set()
    assert "north shop" in v2._name_match_tokens(
        "north_shop_stock", "What should I reorder at North Shop?"
    )
    assert v2.grounded("What is in North Shop?", fr5_cat) is not None

    # 1(b) Collective cues ALWAYS disable scoping and keep every table
    for coll_q in (
        "I run both stores. What should I reorder first?",
        "Check all shops for low stock.",
        "Review each branch before Monday.",
        "Audit every store inventory.",
        "Is either shop running low?",
        "Compare the two stores.",
        "What needs attention across stores?",
        "What needs attention across clinics?",
        "What needs attention across branches?",
        "What needs attention across shops?",
        "What needs attention across sites?",
    ):
        assert len(v2._scope_tables(fr5_cat, coll_q)) == 2, f"Collective cue scoped: {coll_q}"

    # Generic word "shop" alone also never narrows away east_market_stock
    assert len(v2._scope_tables(fr5_cat, "What should I reorder first at the shop?")) == 2
    assert len(v2._scope_tables(fr5_cat, "What should I reorder first at North Shop?")) == 1

    # Exact sh-001 shape over north_shop_stock.csv (contains "shop") & east_market_stock.csv
    q_both = (
        "I run both stores. Based on stock, reorder points and expiry dates, "
        "what should I reorder first, move between stores, or pull off the shelf?"
    )
    res_both = v2.analyze(q_both, sheets_db=fr5_db, now=NOW, budget_s=10.0)
    assert res_both is not None
    assert res_both.status == "accepted"
    assert res_both.spoken is not None
    assert len(res_both.spoken.split()) <= 45
    assert "north_shop_stock / Inventory" in res_both.spoken
    assert "east_market_stock / Inventory" in res_both.spoken
    assert "at or below reorder_level" in res_both.spoken.lower()
    assert set(res_both.sources) == {"north_shop_stock.csv", "east_market_stock.csv"}
    assert any("north_shop_stock / Inventory" in s for s in res_both.analysis_sections)
    assert any("east_market_stock / Inventory" in s for s in res_both.analysis_sections)
    assert "active?" not in res_both.spoken.lower()
    assert "top category" not in res_both.spoken.lower()

    # 2 & 3. Section hygiene (Active? with Active/Discontinued) + plan headline ordering
    q_plan = "I'm taking over North Shop on Monday, what should I do in my first week?"
    res_plan = v2.analyze(q_plan, sheets_db=fr5_db, now=NOW, budget_s=10.0)
    assert res_plan is not None
    assert res_plan.status == "accepted"
    assert res_plan.spoken is not None
    assert len(res_plan.spoken.split()) <= 45
    assert "north_shop_stock / Inventory" in res_plan.spoken
    assert "east_market_stock" not in res_plan.spoken
    assert not any("east_market_stock" in s for s in res_plan.analysis_sections)
    assert "active?" not in res_plan.spoken.lower()
    assert "discontinued" not in res_plan.spoken.lower()
    assert not any(
        "active?" in s.lower() or "discontinued" in s.lower() for s in res_plan.analysis_sections
    )
    assert "top category" not in res_plan.spoken.lower()
    assert not any("top category" in s.lower() for s in res_plan.analysis_sections)

    # Actionable ordering: threshold (reorder) first, then past-due/expiring, never status mix
    spoken_low = res_plan.spoken.lower()
    idx_thr = spoken_low.index("at or below reorder_level")
    idx_dw = spoken_low.index("past due")
    assert idx_thr < idx_dw
    assert "item_status counts" not in spoken_low

    # Explicit Active?/Discontinued cues DO surface flag counts
    for flag_q in (
        "How many items are discontinued in North Shop?",
        "What is the status of items in North Shop?",
    ):
        flag_res = v2.analyze(flag_q, sheets_db=fr5_db, now=NOW, budget_s=10.0)
        assert flag_res is not None
        assert flag_res.status == "accepted"
        assert flag_res.spoken is not None
        assert "active? counts:" in flag_res.spoken.lower()
        assert "east_market_stock" not in flag_res.spoken
