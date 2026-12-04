"""The deep-research probe's local retrieval (one format per document) and code checks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import deep_research_probe as d  # noqa: E402


class FakeIndex:
    """doc_context returns the passages_with_meta JSON shape for canned batches."""

    def __init__(self, batches: dict[str, list[tuple[str, str]]]) -> None:
        self.batches = batches

    def doc_context(self, query: str, **_kw: object) -> list[dict[str, object]]:
        return [
            {"source": src, "id": f"{src}#0", "page": None, "text": text}
            for src, text in self.batches[query]
        ]


def test_local_context_keeps_one_format_per_document() -> None:
    idx = FakeIndex(
        {
            "q1": [
                ("data/a_table.xlsx", "xlsx text"),
                ("data/a_table.csv", "csv text"),
                ("raw/a_table.json", "json text"),
                ("data/b_table.csv", "b text"),
            ]
        }
    )
    got = d._local_context(idx, ["q1"])
    assert [p["source"] for p in got] == ["data/a_table.csv", "data/b_table.csv"]


def test_local_context_skips_twins_of_documents_already_kept() -> None:
    idx = FakeIndex(
        {
            "q1": [("data/a_table.csv", "a")],
            "q2": [("data/a_table.xls", "a twin"), ("data/c_table.csv", "c")],
        }
    )
    got = d._local_context(idx, ["q1", "q2"])
    assert [p["source"] for p in got] == ["data/a_table.csv", "data/c_table.csv"]


def test_local_context_adds_at_most_two_new_documents_per_query() -> None:
    idx = FakeIndex({"q": [(f"data/t{i}.csv", f"t{i}") for i in range(3)]})
    assert len(d._local_context(idx, ["q"])) == d.NEW_FILES_PER_QUERY


def test_code_checks_flag_a_web_item_used_only_in_the_source_list() -> None:
    web = [{"n": 1, "query": "q1", "answer": "x"}, {"n": 2, "query": "q2", "answer": "y"}]
    report = "Finding [W2].\n\n### Source list\n[W1] who.int; [W2] gov.example"
    issues = d.code_checks(report, [], web)
    assert [i["kind"] for i in issues] == ["missing_item"]
    assert "W1" in issues[0]["claim"]


def test_code_checks_accept_a_number_scaled_by_a_table_header() -> None:
    local = [{"text": "India 1425423212 and 3249938492013.47"}]
    report = "| India | 1,425.4 | 3.25 |\n[W1]"
    assert d.code_checks(report, local, [{"n": 1, "query": "q", "answer": "a"}]) == []


def test_code_checks_flag_a_number_in_no_evidence() -> None:
    local = [{"text": "India 1425423212"}]
    report = "India has 987,654.3 [W1]"
    issues = d.code_checks(report, local, [{"n": 1, "query": "q", "answer": "a"}])
    assert [i["kind"] for i in issues] == ["unsupported"]


def test_numbers_apply_scale_words() -> None:
    assert 93e6 in d._numbers("93 million")
    assert 1.04e9 in d._numbers("1.04 billion")
    json.dumps(d._numbers("2.5 crore"))  # serialisable


def test_split_report_removes_the_internal_coverage_check() -> None:
    raw = (
        "<coverage_check>W1 USED [W1]</coverage_check>\n<report>\n## Summary\nText [W1]\n</report>"
    )
    check, body = d.split_report(raw)
    assert "W1 USED" in check
    assert "coverage_check" not in body and "<report>" not in body
    assert body.startswith("## Summary")


def test_a_use_only_inside_the_coverage_check_does_not_count() -> None:
    web = [{"n": 1, "query": "q", "answer": "a"}]
    check, body = d.split_report("<coverage_check>[W1] USED</coverage_check><report>Body.</report>")
    assert "W1" in check
    assert [i["kind"] for i in d.code_checks(body, [], web)] == ["missing_item"]


def test_clean_strips_angle_brackets_and_newlines() -> None:
    assert d._clean("a<b>\nc\x00d") == "a b  c d"
