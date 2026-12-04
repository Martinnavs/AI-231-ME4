from __future__ import annotations

from voice_pipeline import doc_analyze_v2 as v2


def test_chain_clause_shortened_to_endpoints() -> None:
    out = v2._graph_headline_clause(
        "graph_longest_chain",
        "Longest prerequisite chain is 8 courses: MT 111 -> AI 102 -> AI 202 -> AI 406",
    )
    assert out == "Longest prerequisite chain is 8 courses, MT 111 to AI 406"


def test_bottlenecks_keep_top_item_only() -> None:
    out = v2._graph_headline_clause(
        "graph_bottlenecks",
        "Top prerequisite bottlenecks: MT 111 (20 downstream), AI 102 (15 downstream)",
    )
    assert out == "Top prerequisite bottlenecks: MT 111 (20 downstream)"


def test_group_load_drops_group_totals() -> None:
    out = v2._graph_headline_clause(
        "graph_group_load",
        "Heaviest group is Year 3 Semester 1 with 21 units (7 courses); group totals: a (1)",
    )
    assert out == "Heaviest group is Year 3 Semester 1 with 21 units (7 courses)"


def test_other_kinds_untouched() -> None:
    assert v2._graph_headline_clause("threshold", "x -> y") == "x -> y"
