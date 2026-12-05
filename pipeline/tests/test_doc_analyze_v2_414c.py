"""Offline tests for Ticket 414c: prerequisite/diagram graph producers, graph_analyze,
analyze() with fake passages, single-fact scope guard, and graph faithfulness."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_analyze_v2 as v2
from voice_pipeline import doc_reader

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))


def _spoken_conflict_fixture() -> tuple[v2.PrimitiveResult, ...]:
    facts = (
        v2.Fact(
            "expiry_zero_contrast",
            "2 items are expired and 5 expire within 30 days",
            numbers=(2, 5, 30),
            entities=("items",),
            magnitude=5,
        ),
        v2.Fact(
            "anomaly_reorder_order_gap",
            "3 items have reorder gaps",
            numbers=(3,),
            entities=("items",),
            magnitude=3,
        ),
        v2.Fact(
            "conflict_scan",
            "Conflict for Acme: Vendor A lists 10 units while Vendor B lists 12 units",
            numbers=(10, 12),
            entities=("Acme", "Vendor A", "Vendor B"),
            magnitude=1,
        ),
    )
    return (
        v2.PrimitiveResult("sheet_analyze", "inventory", "inventory.xlsx", "Stock", "", 20, facts),
    )


def test_conflict_spoken_prioritizes_operational_findings() -> None:
    results = _spoken_conflict_fixture()
    question = "What expiry risks, reorder gaps, and conflicts are present?"
    rendered = v2.render(results, budget_words=45, question=question, route_class="conflict")
    verified = v2.verify(rendered, results, question, route_class="conflict")
    assert verified.accepted
    assert "Priority:" in verified.headline
    assert verified.headline.index("expired") < verified.headline.index("reorder gaps")
    assert verified.headline.index("reorder gaps") < verified.headline.index("Acme")
    assert "10 units" in verified.headline and "12 units" in verified.headline


def test_conflict_spoken_preserves_sections_and_budget() -> None:
    results = _spoken_conflict_fixture()
    question = "What expiry risks, reorder gaps, and conflicts are present?"
    rendered = v2.render(results, budget_words=45, question=question, route_class="conflict")
    verified = v2.verify(rendered, results, question, route_class="conflict")
    assert len(rendered.headline.split()) <= 45
    assert verified.sections == rendered.sections
    assert verified.accepted


def test_conflict_spoken_compacts_producer_shaped_sh005_facts() -> None:
    facts = (
        v2.Fact(
            "expiry_zero_contrast",
            (
                "Southpoint Market has 0 past-due items vs Northgate Store with 66 past-due lines "
                "(2,981 units, PHP 106,617.58 at cost); within 30 days, Southpoint Market has "
                "0 items vs Northgate Store with 4 lines"
            ),
            numbers=(0, 66, 2981, 106617.58, 30, 4),
            entities=("Southpoint Market", "Northgate Store"),
            magnitude=70,
            source_label="Northgate Store vs Southpoint Market",
            covered_files=("store.xlsx", "mart.xlsx"),
        ),
        v2.Fact(
            "anomaly_reorder_order_gap",
            (
                "Of 28 items at or below Reorder Point, 27 have no open order; only 1 has an "
                "open order: PO-123 for Widget A"
            ),
            numbers=(28, 27, 1),
            entities=("Reorder Point", "Widget A", "PO-123"),
            magnitude=27,
            source_label="Northgate Store",
        ),
        v2.Fact(
            "conflict_scan",
            (
                "Cross-file conflict on manager for Northgate Store (1 differing field; record "
                "mismatch, lower operational impact than expired stock or ordering gaps): "
                "Northgate Directory says Avery Cole, Northgate Store says Jordan Reed"
            ),
            numbers=(1,),
            entities=(
                "Northgate Store",
                "manager",
                "Northgate Directory",
                "Northgate Store",
                "Avery Cole",
                "Jordan Reed",
            ),
            magnitude=1,
            source_label="Northgate Directory vs Northgate Store",
            covered_files=("directory.xlsx", "store.xlsx"),
        ),
    )
    results = (
        v2.PrimitiveResult("doc_packs", "inventory", "store.xlsx", "Inventory", "", 40, facts),
    )
    question = "What are the stock expiry and reorder issues, and who is the conflicting manager?"
    rendered = v2.render(results, budget_words=45, question=question, route_class="conflict")
    verified = v2.verify(rendered, results, question, route_class="conflict")
    assert verified.accepted
    assert len(verified.headline.split()) <= 45
    for value in ("66", "27", "28", "Avery Cole", "Jordan Reed"):
        assert value in verified.headline
    assert (
        verified.headline.index("66")
        < verified.headline.index("27")
        < verified.headline.index("Avery Cole")
    )
    assert verified.sections == rendered.sections


TRADE_CURRICULUM_TEXT = """
Trade School Electrical Technology
Semester 1 (18 units)
Code | Course Title | Units | Prerequisites
TR 101 | Basic Electrical Safety | 3 | None
TR 102 | Direct Current Circuits | 4 | TR 101
TR 103 Blueprint Reading and
Schematics 3.5 TR 101
TR 104 | AC Power Systems | 4 | TR 102, TR 103
TR 105 | Motor Controls | 3.5 | TR 102; TR 103

Semester 2 (11 units)
TR 201 Industrial Wiring 4 TR 104 and TR 105
TR 202 Programmable Logic 3 TR 104,
TR 105
TR 203 Capstone Field Lab 4 TR 201 or TR 202
TR 299 Broken Row Without Valid Units
Total Units: 29
"""

NURSING_CURRICULUM_TEXT = """
Nursing Associate Curriculum
Term 1
NUR 101 Anatomy and Physiology 1 4 None
NUR 102 Fundamentals of Care 3 -
NUR 103 Clinical Skills Lab 3 n/a

Term 2
NUR 201 Pharmacology Basics 4 NUR 101 / NUR 102
NUR 202 Patient Assessment 3 NUR 101 & NUR 103
NUR 203 Acute Care Practicum 4
"""

ORG_TREE_PASSAGE = (
    "Diagram connections (page 1)\n"
    "President -> Vice President Academic - Dr. Elena Cruz, PhD, Professor Emeritus\n"
    "President -> Vice President Finance\n"
    "Vice President Academic - Dr. Elena Cruz, PhD, Professor Emeritus -> Dean Engineering\n"
    "Vice President Academic - Dr. Elena Cruz, PhD, Professor Emeritus -> Dean Nursing\n"
    "Vice President Academic - Dr. Elena Cruz, PhD, Professor Emeritus -> Dean Trades\n"
    "Vice President Academic - Dr. Elena Cruz, PhD, Professor Emeritus -> Dean Sciences\n"
    "Dean Engineering -> Chair Electrical\n"
    "Dean Engineering -> Chair Mechanical\n"
    "Dean Nursing -> Chair Clinical\n"
)


# --- 1. Flag OFF parity -------------------------------------------------------
def test_flag_off_keeps_normal_lane_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passages = [
        {"source": "trade_curriculum.pdf", "page": 1, "text": TRADE_CURRICULUM_TEXT},
        {"source": "org_chart.pdf", "page": 1, "text": ORG_TREE_PASSAGE},
    ]

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return passages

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
                    "answer": "TR 201 requires TR 104 and TR 105.",
                    "file": "trade_curriculum.pdf",
                    "quote": "TR 201 Industrial Wiring 4 TR 104 and TR 105",
                }
            )

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("V2 analyze must not run when DOC_ANALYZE_V2 is off")

    monkeypatch.setattr(v2, "analyze", _boom)

    monkeypatch.setenv("DOC_ANALYZE_V2", "0")
    m_off = _FakeModel()
    res_off = asyncio.run(
        doc_reader.read_documents(
            "What is the longest prerequisite chain in the trade curriculum?",
            context=_ctx,
            request=m_off,
            file_names=["trade_curriculum.pdf", "org_chart.pdf"],
            now=NOW,
            budget_s=10.0,
        )
    )

    monkeypatch.setenv("DOC_ANALYZE", "1")
    monkeypatch.setenv("DOC_ANALYZE_V2", "0")
    m_legacy = _FakeModel()
    res_legacy = asyncio.run(
        doc_reader.read_documents(
            "What is the longest prerequisite chain in the trade curriculum?",
            context=_ctx,
            request=m_legacy,
            file_names=["trade_curriculum.pdf", "org_chart.pdf"],
            now=NOW,
            budget_s=10.0,
        )
    )

    assert res_off == res_legacy
    assert res_off.status == "accepted"
    assert m_off.calls == 1
    assert m_legacy.calls == 1
    assert res_off.analysis_verified is False


# --- 2. Producer tests (2 synthetic domains + diagram edges) ------------------
def test_prereq_table_and_diagram_edge_producers() -> None:
    # Domain 1: Trade school curriculum
    trade = v2.parse_prereq_table(TRADE_CURRICULUM_TEXT)
    assert len(trade.nodes) == 8
    assert trade.unparsed == 1

    by_id = {n.id: n for n in trade.nodes}
    assert by_id["tr 101"].group == "Semester 1"
    assert by_id["tr 103"].title == "Blueprint Reading and Schematics"
    assert by_id["tr 103"].units == 3.5
    assert by_id["tr 201"].group == "Semester 2"
    assert trade.stated_group_units == {"Semester 1": 18.0, "Semester 2": 11.0}
    assert trade.group_units == {"Semester 1": 18.0, "Semester 2": 11.0}
    assert trade.stated_total_units == 29.0
    assert trade.total_units == 29.0

    edge_pairs = {(e.src, e.dst) for e in trade.edges}
    assert ("tr 101", "tr 102") in edge_pairs
    assert ("tr 101", "tr 103") in edge_pairs
    assert ("tr 102", "tr 104") in edge_pairs
    assert ("tr 103", "tr 104") in edge_pairs
    assert ("tr 102", "tr 105") in edge_pairs
    assert ("tr 103", "tr 105") in edge_pairs
    assert ("tr 104", "tr 201") in edge_pairs
    assert ("tr 105", "tr 201") in edge_pairs
    # Wrapped prerequisite list (TR 104, \n TR 105)
    assert ("tr 104", "tr 202") in edge_pairs
    assert ("tr 105", "tr 202") in edge_pairs
    # Alternative `or` group recorded once and never expanded into both edges
    assert ("tr 201", "tr 203") not in edge_pairs
    assert ("tr 202", "tr 203") not in edge_pairs
    assert len(trade.alt_groups) == 1
    assert trade.alt_groups[0].target == "tr 203"
    assert trade.alt_groups[0].options == ("tr 201", "tr 202")

    # Domain 2: Nursing curriculum
    nursing = v2.parse_prereq_table(NURSING_CURRICULUM_TEXT)
    assert len(nursing.nodes) == 6
    assert nursing.unparsed == 0
    n_by_id = {n.id: n for n in nursing.nodes}
    assert n_by_id["nur 101"].title == "Anatomy and Physiology 1"
    assert n_by_id["nur 101"].units == 4.0
    assert n_by_id["nur 101"].group == "Term 1"
    assert n_by_id["nur 201"].group == "Term 2"
    n_edges = {(e.src, e.dst) for e in nursing.edges}
    assert ("nur 101", "nur 201") in n_edges
    assert ("nur 102", "nur 201") in n_edges
    assert ("nur 101", "nur 202") in n_edges
    assert ("nur 103", "nur 202") in n_edges
    assert nursing.group_units == {"Term 1": 10.0, "Term 2": 11.0}

    # Diagram edge parser: directed `->` and undirected `--`, code mapping + raw labels
    diagram_text = (
        "Diagram connections (page 2, some connections could not be resolved)\n"
        "TR 101 Basic Safety -> TR 102 DC Circuits\n"
        "President -> Dean Engineering\n"
        "Lab Bench A -- Lab Bench B\n"
    )
    d_edges = v2.parse_diagram_edges(diagram_text)
    assert len(d_edges) == 3
    assert d_edges[0].src == "tr 101"
    assert d_edges[0].dst == "tr 102"
    assert d_edges[0].directed is True
    assert d_edges[0].src_label == "TR 101 Basic Safety"
    assert d_edges[1].src == "president"
    assert d_edges[1].dst == "dean engineering"
    assert d_edges[1].directed is True
    assert d_edges[2].src == "lab bench a"
    assert d_edges[2].dst == "lab bench b"
    assert d_edges[2].directed is False


def test_prereq_table_summary_conditions_duplicates_and_ordinals() -> None:
    text = """
    Total Units 39
    Total Courses 8 courses

    First Year - First Semester
    BLD 101 Workshop Foundations 11 None
    BLD 102 Safety Training 6 None
    SRV 101 Training Program 1 3 None
    Semester Total 20

    Second Year - First Semester
    SRV 102 Training Program 2 3 SRV 101
    BLD 201 Structural Framing 4 BLD 101

    2nd Year 2nd Semester
    BLD 202 Utility Systems 3 BLD 201

    Year III, Semester I
    BLD 405 Capstone 6 >= 90 units earned
    BLD 406 Mixed Studio 3 BLD 202 and 90 units

    Appendix - Descriptions
    Course Code Units Course Description
    SRV 101 3 Introductory safety and tool orientation across trade labs.
    BLD 405 6 Supervised field placement of at least 240 hours with report.
    """
    tbl = v2.parse_prereq_table(text)
    assert len(tbl.nodes) == 8
    assert tbl.unparsed == 0
    assert tbl.duplicate_rows == 2
    assert tbl.total_units == 39.0
    assert tbl.stated_total_units == 39.0
    assert tbl.stated_group_units == {"Year 1 Semester 1": 20.0}

    by_id = {n.id: n for n in tbl.nodes}
    assert by_id["srv 101"].title == "Training Program 1"
    assert by_id["srv 101"].units == 3.0
    assert by_id["srv 101"].group == "Year 1 Semester 1"
    assert by_id["srv 102"].title == "Training Program 2"
    assert by_id["srv 102"].units == 3.0
    assert by_id["srv 102"].group == "Year 2 Semester 1"
    assert by_id["bld 202"].group == "Year 2 Semester 2"
    assert by_id["bld 405"].group == "Year 3 Semester 1"
    assert by_id["bld 405"].units == 6.0
    assert by_id["bld 405"].title == "Capstone"
    assert by_id["bld 405"].condition == ">= 90 units earned"
    assert by_id["bld 406"].units == 3.0
    assert by_id["bld 406"].condition == "90 units"

    edges = {(e.src, e.dst) for e in tbl.edges}
    assert ("srv 101", "srv 102") in edges
    assert ("bld 202", "bld 406") in edges
    assert not any(e.dst == "bld 405" for e in tbl.edges)

    assert tbl.group_units == {
        "Year 1 Semester 1": 20.0,
        "Year 2 Semester 1": 7.0,
        "Year 2 Semester 2": 3.0,
        "Year 3 Semester 1": 9.0,
    }


# --- 3. Graph algorithm tests (hand-computed DAG + cycle + 4-level tree) ----
def test_graph_analyze_dag_ties_bottlenecks_cycles_and_tree() -> None:
    dag_text = """
    Year 1 Semester 1 (9 units)
    CS 101 Intro Computing 3 None
    CS 102 Discrete Math 3 None
    CS 103 Technical Writing 3 None

    Year 1 Semester 2 (10 units)
    CS 201 Data Structures 4 CS 101, CS 102
    CS 202 Logic Design 3 CS 101
    CS 203 Professional Ethics 3 CS 103

    Year 2 Semester 1 (11 units)
    CS 301 Algorithms 4 CS 201
    CS 302 Computer Architecture 4 CS 201, CS 202
    CS 303 Systems Seminar 3 CS 203

    Year 2 Semester 2 (4 units)
    CS 401 Capstone Design 4 CS 301, CS 302, CS 303
    """
    tbl = v2.parse_prereq_table(dag_text)
    # Table-as-authority check:
    # - known-node diagram edge CS 102 -> CS 202 is added
    # - reverse edge CS 201 -> CS 101 is ignored (never overrides)
    # - unknown endpoint CS 401 -> CS 999 is ignored
    extra_diag = v2.parse_diagram_edges(
        "Diagram connections (page 1)\n"
        "CS 201 Data Structures -> CS 101 Intro Computing\n"
        "CS 401 Capstone Design -> CS 999 Ghost Course\n"
    )
    graph = v2.build_graph(tbl, extra_diag, source_files=("cs_curriculum.pdf",))
    assert not graph.cyclic
    assert "cs 999" not in graph.nodes
    assert not any(e.src == "cs 201" and e.dst == "cs 101" for e in graph.edges)

    res = v2.graph_analyze(graph, "What is the critical path and bottlenecks?", top_k=3)
    m = res.metrics
    assert m["total_nodes"] == 10
    assert m["total_edges"] == 11
    assert m["total_units"] == 34.0
    assert m["roots_count"] == 3
    assert m["leaves_count"] == 1
    assert m["longest_chain_length"] == 4
    # 6 tied chains of length 4:
    # CS101->CS201->CS301->CS401, CS101->CS201->CS302->CS401,
    # CS101->CS202->CS302->CS401, CS102->CS201->CS301->CS401,
    # CS102->CS201->CS302->CS401, CS103->CS203->CS303->CS401
    assert m["longest_chain_ties"] == 6
    assert m["longest_chain"][0] in ("CS 101", "CS 102", "CS 103")
    assert m["longest_chain"][-1] == "CS 401"

    # Transitive downstream reachability:
    # CS 101 -> {201, 202, 301, 302, 401} = 5
    # CS 102 -> {201, 301, 302, 401} = 4
    # CS 201 -> {301, 302, 401} = 3
    # CS 103 -> {203, 303, 401} = 3
    assert m["downstream_counts"]["CS 101"] == 5
    assert m["downstream_counts"]["CS 102"] == 4
    assert m["downstream_counts"]["CS 201"] == 3
    assert m["bottlenecks"][0] == ("CS 101", 5)
    assert m["bottlenecks"][1] == ("CS 102", 4)
    assert m["max_fan_in"] == ("CS 401", 3)
    assert m["max_fan_out"] == ("CS 101", 2)
    assert m["heaviest_group"] == "Year 2 Semester 1"
    assert m["heaviest_group_units"] == 11.0

    # Cyclic table reported cyclic and DAG-only facts skipped
    cyclic_text = """
    Semester 1 (9 units)
    CY 101 Alpha 3 CY 103
    CY 102 Beta 3 CY 101
    CY 103 Gamma 3 CY 102
    CY 104 Delta 3 None
    CY 105 Epsilon 3 CY 104
    CY 106 Zeta 3 CY 105
    """
    cyc_graph = v2.build_graph(v2.parse_prereq_table(cyclic_text), None)
    assert cyc_graph.cyclic is True
    cyc_res = v2.graph_analyze(cyc_graph, "What is the longest chain?")
    assert cyc_res.metrics["cyclic"] is True
    assert "longest_chain_length" not in cyc_res.metrics
    assert "bottlenecks" not in cyc_res.metrics
    assert any(f.kind == "graph_cyclic" for f in cyc_res.facts)
    assert not any(
        f.kind in ("graph_longest_chain", "graph_bottlenecks", "graph_fan") for f in cyc_res.facts
    )

    # Tree mode (4 levels, 10 nodes, long label stripped of degree tail)
    tree_edges = v2.parse_diagram_edges(ORG_TREE_PASSAGE)
    tree_graph = v2.build_graph(None, tree_edges, source_files=("org_chart.pdf",))
    assert tree_graph.has_tree is True
    tree_res = v2.graph_analyze(tree_graph, "How many layers and widest span?", top_k=3)
    tm = tree_res.metrics
    assert tm["tree_layers"] == 4
    assert tm["nodes_per_layer"] == {1: 1, 2: 2, 3: 4, 4: 3}
    assert tm["widest_layer"] == 3
    assert tm["widest_layer_count"] == 4
    assert tm["tree_leaves"] == 6
    assert tm["root_span"] == 2
    assert tm["largest_span"] == ("Vice President Academic - Dr. Elena Cruz", 4)
    assert tm["top_spans"][0] == ("Vice President Academic - Dr. Elena Cruz", 4)

    # Combined prerequisite table + tree edges yields both blocks when both cues appear
    both_graph = v2.build_graph(tbl, tree_edges, source_files=("combined.pdf",))
    assert both_graph.has_prereq_table is True
    assert both_graph.has_tree is True
    both_res = v2.graph_analyze(
        both_graph, "What is the longest chain and how many layers exist in the org chart?"
    )
    both_kinds = {f.kind for f in both_res.facts}
    assert "graph_longest_chain" in both_kinds
    assert "tree_layers" in both_kinds


# --- 4. analyze() with fake passages + read_documents single-fact guard -------
def test_analyze_graph_passages_and_single_fact_scope_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trade_passages = [{"source": "trade_curriculum.pdf", "page": 1, "text": TRADE_CURRICULUM_TEXT}]
    nursing_passages = [
        {"source": "nursing_curriculum.pdf", "page": 1, "text": NURSING_CURRICULUM_TEXT}
    ]
    org_passages = [{"source": "org_chart.pdf", "page": 1, "text": ORG_TREE_PASSAGE}]

    # Chain/critical-path question over synthetic table passage:
    # TR 101 -> TR 102 -> TR 104 -> TR 201 (length 4)
    res_chain = v2.analyze(
        "What is the critical path in the trade curriculum?",
        passages=trade_passages,
        now=NOW,
        budget_s=10.0,
    )
    assert res_chain is not None
    assert res_chain.status == "accepted"
    assert res_chain.analysis_verified is True
    assert res_chain.calls == 0
    assert res_chain.spoken is not None
    assert len(res_chain.spoken.split()) <= 45
    assert "4" in res_chain.spoken
    assert "TR 101" in res_chain.spoken
    assert "TR 201" in res_chain.spoken

    # "Which term is heaviest?" over nursing passage
    res_load = v2.analyze(
        "Which term is heaviest?",
        passages=nursing_passages,
        now=NOW,
        budget_s=10.0,
    )
    assert res_load is not None
    assert res_load.status == "accepted"
    assert res_load.spoken is not None
    assert "Term 2" in res_load.spoken
    assert "11" in res_load.spoken

    # Org question over tree edge block reports layers and largest span
    res_org = v2.analyze(
        "How many layers and what is the largest span in the org chart?",
        passages=org_passages,
        now=NOW,
        budget_s=10.0,
    )
    assert res_org is not None
    assert res_org.status == "accepted"
    assert res_org.spoken is not None
    assert len(res_org.spoken.split()) <= 45
    assert "4 layers" in res_org.spoken
    assert "Vice President Academic - Dr. Elena Cruz" in res_org.spoken

    # Without passages -> None
    assert (
        v2.analyze(
            "What is the longest prerequisite chain in the trade curriculum?",
            passages=None,
            now=NOW,
            budget_s=10.0,
        )
        is None
    )

    # With < 6 nodes -> None
    small_passages = [
        {
            "source": "mini.pdf",
            "page": 1,
            "text": (
                "Diagram connections (page 1)\n"
                "Root -> Child A\n"
                "Root -> Child B\n"
                "Child A -> Leaf 1\n"
                "Child A -> Leaf 2\n"
            ),
        }
    ]
    assert (
        v2.analyze(
            "How many layers and widest span in the org chart?",
            passages=small_passages,
            now=NOW,
            budget_s=10.0,
        )
        is None
    )

    # General project-management question must still decline even with passages present
    assert (
        v2.analyze(
            "Explain the critical path method in project management",
            passages=trade_passages,
            now=NOW,
            budget_s=10.0,
        )
        is None
    )

    # Single-fact prerequisite asks never run V2 first in read_documents
    single_fact_prereq_qs = [
        "What do I need before TR 201?",
        "What is the prerequisite of TR 201?",
        "How many units is TR 201?",
    ]
    for q in single_fact_prereq_qs:
        assert v2.is_open_ended(q) is False

    v2_calls = 0
    real_analyze = v2.analyze

    def _counting_analyze(*args: Any, **kwargs: Any) -> Any:
        nonlocal v2_calls
        v2_calls += 1
        return real_analyze(*args, **kwargs)

    monkeypatch.setattr(v2, "analyze", _counting_analyze)

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return trade_passages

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
                    "answer": "TR 201 requires TR 104 and TR 105.",
                    "file": "trade_curriculum.pdf",
                    "quote": "TR 201 Industrial Wiring 4 TR 104 and TR 105",
                }
            )

    for q in single_fact_prereq_qs:
        monkeypatch.setenv("DOC_ANALYZE_V2", "0")
        m_off = _AnsweredNormalModel()
        res_off = asyncio.run(
            doc_reader.read_documents(
                q,
                context=_ctx,
                request=m_off,
                file_names=["trade_curriculum.pdf"],
                now=NOW,
                budget_s=10.0,
            )
        )
        monkeypatch.setenv("DOC_ANALYZE_V2", "1")
        m_on = _AnsweredNormalModel()
        res_on = asyncio.run(
            doc_reader.read_documents(
                q,
                context=_ctx,
                request=m_on,
                file_names=["trade_curriculum.pdf"],
                now=NOW,
                budget_s=10.0,
            )
        )
        assert res_on == res_off
        assert res_on.status == "accepted"
        assert m_on.calls == 1
        assert v2_calls == 0
        assert res_on.analysis_verified is False


# --- 5. Faithfulness & zero dataset-names lint --------------------------------
def test_graph_faithfulness_drops_fabricated_chain_bottleneck_and_units() -> None:
    tbl = v2.parse_prereq_table(TRADE_CURRICULUM_TEXT)
    graph = v2.build_graph(tbl, None, source_files=("trade_curriculum.pdf",))
    res = v2.graph_analyze(graph, "What is the longest chain and bottlenecks?")

    valid_headline = (
        "From your files, in Trade Curriculum: "
        "Longest prerequisite chain is 4 courses: TR 101 -> TR 102 -> TR 104 -> TR 201."
    )
    bad_chain = (
        "- Trade Curriculum: Longest prerequisite chain is 9 courses: "
        "TR 101 -> TR 102 -> TR 104 -> TR 201."
    )
    bad_bottleneck = "- Trade Curriculum: Top prerequisite bottlenecks: TR 101 (99 downstream)."
    bad_units = "- Trade Curriculum: Heaviest group is Semester 1 with 25 units (5 courses)."
    bad_decimal_units = "- Trade Curriculum: Semester 1 has 18.5 units (5 courses)."
    bad_sum_units = "- Trade Curriculum: Semester 1 has 23 units (18 + 5)."
    bad_code = "- Trade Curriculum: ZZ 999 has 3 units."
    good_bullet = "- Trade Curriculum: Heaviest group is Semester 1 with 18 units (5 courses)."

    rendered = v2.Rendered(
        headline=valid_headline,
        sections=(
            good_bullet,
            bad_chain,
            bad_bottleneck,
            bad_units,
            bad_decimal_units,
            bad_sum_units,
            bad_code,
        ),
        sources=("trade_curriculum.pdf",),
    )
    ver = v2.verify(
        rendered, [res], "What is the longest chain in trade curriculum?", route_class="graph"
    )
    assert ver.accepted is True
    assert ver.headline == valid_headline
    assert good_bullet in ver.sections
    for bad in (
        bad_chain,
        bad_bottleneck,
        bad_units,
        bad_decimal_units,
        bad_sum_units,
        bad_code,
    ):
        assert bad in ver.dropped
        assert bad not in ver.sections


def test_doc_analyze_v2_and_414c_tests_have_no_dataset_names() -> None:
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
        "pipeline/tests/test_doc_analyze_v2_414c.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
        for term in forbidden:
            assert term not in text, f"Dataset-specific string {term!r} found in {rel}"
