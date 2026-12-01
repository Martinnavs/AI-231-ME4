"""scripts/bench_mmlongdoc.py: the MMLongBench-Doc offline bench (tickets 272/273/276).

All through fakes: synthetic rows (no pyarrow, no parquet, no network), a fake
relay transport, a scripted document lane. The logic under test: the seeded
sha256 document-first corpus pick (ticket 273: deterministic, 25 docs, the
>=6-usable priority tier, the page cap's swap, capability coverage, and
questions only from the chosen docs) and the question sampling and split
(ticket 272: deterministic, stable, matches the frozen rule), the stratum
assignment, the manifest counts adding up, the official-rules bridge on
a fixed (gold, extracted, format) table covering Str/Int/Float/List/Not
answerable, the extraction status mapping (a row the lane did not accept never
costs a relay call), the resumable runner, the status mapping onto run records,
the aggregate buckets (the headline excludes vision and unanswerable), and the
lane wiring (ticket 276: faithful passes the catalog, file_has and the
fallback pass to the lane, bare passes none; file_has fails open like
agent_server._file_has; run rows carry lane_mode and fallback).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import inspect
import io
import json
import sys
import types
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "bench_mmlongdoc", Path(__file__).resolve().parents[1] / "scripts" / "bench_mmlongdoc.py"
)
assert _SPEC and _SPEC.loader
bm = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_mmlongdoc"] = bm  # so late module references can resolve
_SPEC.loader.exec_module(bm)

OFFICIAL = bm.load_official()


def _official_score(gold: Any, pred: Any, fmt: str) -> float:
    with contextlib.redirect_stdout(io.StringIO()):
        return float(OFFICIAL.eval_score(gold, pred, fmt))


def make_raw_rows(n: int = 260) -> list[dict[str, Any]]:
    """Synthetic parquet-shaped rows: every 10th is unanswerable, the rest cycle
    through the evidence sources (so all four strata are populated)."""
    srcs = [
        "['Pure-text (Plain-text)']",
        "['Table']",
        "['Generalized-text (Layout)']",
        "['Chart']",
        "['Figure']",
        "['Chart', 'Pure-text (Plain-text)']",
        "['Table', 'Chart']",
    ]
    rows: list[dict[str, Any]] = []
    for i in range(n):
        unans = i % 10 == 0
        rows.append(
            {
                "doc_id": f"doc{i % 25}.pdf",
                "doc_type": ["Brochure", "Academic paper", "Financial report"][i % 3],
                "question": f"question {i}?",
                "answer": "Not answerable" if unans else f"answer {i}",
                "evidence_pages": "[1]" if not unans else "[0]",
                "evidence_sources": "[]" if unans else srcs[i % len(srcs)],
                "answer_format": "None" if unans else ["Str", "Int", "Float", "List"][i % 4],
            }
        )
    return rows


def selected() -> list[dict[str, Any]]:
    rows = bm.annotate(make_raw_rows())
    return bm.select_sample(rows, seed="7", total=200, unanswerable_quota=40)


# --- sampling & split -----------------------------------------------------------
def test_sampling_is_deterministic() -> None:
    s1 = selected()
    s2 = selected()
    assert [(r["qid"], r["split"]) for r in s1] == [(r["qid"], r["split"]) for r in s2]
    assert len(s1) == 200


def test_split_matches_the_frozen_rule() -> None:
    for r in selected():
        digest = hashlib.sha256(f"mmlongdoc-split:7:{r['qid']}".encode()).hexdigest()
        want = "dev" if int(digest, 16) % 2 == 0 else "test"
        assert r["split"] == want


def test_split_is_roughly_half_half() -> None:
    c = bm.count_sample(selected())
    assert 0.35 <= c["by_split"]["dev"] / 200 <= 0.65


def test_other_seed_selects_different_rows() -> None:
    rows = bm.annotate(make_raw_rows())
    s7 = {r["qid"] for r in bm.select_sample(rows, seed="7", total=200)}
    s8 = {r["qid"] for r in bm.select_sample(rows, seed="8", total=200)}
    assert s7 != s8


def test_stratum_assignment() -> None:
    assert bm.evidence_stratum(["Pure-text (Plain-text)"]) == "text"
    assert bm.evidence_stratum(["Table", "Chart"]) == "table"
    assert bm.evidence_stratum(["Generalized-text (Layout)"]) == "layout"
    assert bm.evidence_stratum(["Chart"]) == "chart_image"
    assert bm.evidence_stratum(["Figure", "Chart"]) == "chart_image"
    assert bm.is_vision_only(["Chart"])
    assert bm.is_vision_only(["Figure", "Chart"])
    assert not bm.is_vision_only(["Chart", "Pure-text (Plain-text)"])
    assert not bm.is_vision_only([])


def test_vision_only_rows_are_flagged_not_unflagged() -> None:
    for r in selected():
        if r["out_of_scope_vision"]:
            assert r["evidence_stratum"] == "chart_image"
        if r["evidence_stratum"] == "chart_image":
            assert r["out_of_scope_vision"]
        if r["unanswerable"]:
            assert not r["out_of_scope_vision"]
            assert r["evidence_stratum"] == "unanswerable"


# --- document-first corpus pick (ticket 273) ------------------------------------
def _doc_rows(
    doc_id: str, usable: int, unans: int, caps: list[str], i: int
) -> list[dict[str, Any]]:
    """Synthetic parquet-shaped rows for one document: ``usable`` usable
    (answerable, in-scope) questions realizing the capabilities in ``caps``
    (one row per capability, the rest cycling), ``unans`` unanswerable ones,
    and one vision-only (Chart) row that counts in the doc's total but never
    as usable."""
    src = {
        "T": "['Pure-text (Plain-text)']",
        "B": "['Table']",
        "L": "['Generalized-text (Layout)']",
    }
    doc_type = ["Brochure", "Academic paper", "Financial report"][i % 3]
    rows: list[dict[str, Any]] = []
    for j in range(usable):
        rows.append(
            {
                "doc_id": doc_id,
                "doc_type": doc_type,
                "question": f"question {doc_id} {j}?",
                "answer": f"answer {doc_id} {j}",
                "answer_format": "Str",
                "evidence_pages": "[1]",
                "evidence_sources": src[caps[j % len(caps)]],
            }
        )
    for j in range(unans):
        rows.append(
            {
                "doc_id": doc_id,
                "doc_type": doc_type,
                "question": f"unanswerable {doc_id} {j}?",
                "answer": "Not answerable",
                "answer_format": "None",
                "evidence_pages": "[0]",
                "evidence_sources": "[]",
            }
        )
    rows.append(
        {
            "doc_id": doc_id,
            "doc_type": doc_type,
            "question": f"chart {doc_id}?",
            "answer": "3",
            "answer_format": "Int",
            "evidence_pages": "[2]",
            "evidence_sources": "['Chart']",
        }
    )
    return rows


def _doc_fixture(
    top25_no_layout: bool = False,
) -> tuple[list[dict[str, Any]], list[str], dict[str, int]]:
    """45 synthetic documents: 40 in the >=6-usable priority tier, 5 below it
    (3 usable). Capability assignment is by CANDIDATE position (the frozen
    seeded order), so the tests can reason about which docs are on top: by
    default every doc carries text+table+layout (the even positions among the
    top 25 bear unanswerable); with ``top25_no_layout`` the top 25 carry no
    layout, so layout-bearing docs start only at position 25. Returns
    (annotated rows, candidate order, usable-per-doc)."""
    doc_ids = [f"doc{i:03d}.pdf" for i in range(45)]
    usable = {d: (6 if i < 40 else 3) for i, d in enumerate(doc_ids)}
    order = sorted(doc_ids, key=lambda d: (usable[d] < 6, bm.doc_rank(d), d))
    rows: list[dict[str, Any]] = []
    for i, d in enumerate(doc_ids):
        p = order.index(d)
        if p < 25:
            caps = ["T", "B"] if top25_no_layout else ["T", "B", "L"]
            unans = 1 if p % 2 == 0 else 0
        elif p < 40:  # the rest of the priority tier: layout-bearing
            caps, unans = ["T", "B", "L"], 1
        else:  # below the priority tier
            caps, unans = ["T"], 0
        rows.extend(_doc_rows(d, usable[d], unans, caps, i))
    return bm.annotate(rows), order, usable


def _cov(rows: list[dict[str, Any]], doc_ids: Sequence[str]) -> set[str]:
    stats = bm.doc_stats(rows)
    out: set[str] = set()
    for d in doc_ids:
        out |= stats[d]["caps"]
    return out


def test_select_documents_is_deterministic_and_picks_25() -> None:
    rows, order, usable = _doc_fixture()
    pages = {d: 40 for d in order}  # 25 * 40 = 1000 <= 1200: the cap never binds
    s1 = bm.select_documents(rows, seed="7", pages=pages)
    s2 = bm.select_documents(rows, seed="7", pages=pages)
    assert s1 == s2
    assert len(s1) == 25
    # the top 25 of the candidate order (priority tier first, then seeded rank)
    assert set(s1) == set(order[:25])
    assert all(usable[d] >= 6 for d in s1)  # all from the >=6-usable tier
    assert {"T", "B", "U"} <= _cov(rows, s1)


def test_select_documents_page_cap_swaps_large_for_small() -> None:
    rows, order, usable = _doc_fixture(top25_no_layout=True)
    # the top 25 of the seeded order are 100 pages each (2500 > 1200); every
    # other doc is 10 pages
    pages = {d: (100 if p < 25 else 10) for p, d in enumerate(order)}
    sel = bm.select_documents(rows, seed="7", pages=pages)
    assert len(sel) == 25
    assert sum(pages[d] for d in sel) <= 1200  # the cap was honoured
    # the swap keeps every capability the dataset carries and stays in the
    # priority tier (unselected priority docs exist)
    assert {"T", "B", "L", "U"} <= _cov(rows, sel)
    assert all(usable[d] >= 6 for d in sel)


def test_select_documents_coverage_safety_net_pulls_in_missing_capability() -> None:
    rows, order, usable = _doc_fixture(top25_no_layout=True)
    pages = {d: 40 for d in order}  # the cap never binds: no swap
    sel = bm.select_documents(rows, seed="7", pages=pages)
    # the top 25 of the seeded order carry no layout: the safety net must pull
    # the first layout-bearing doc in (order position 25) and evict one doc
    # (position 24, the worst-rank of the 40-page tie) without dropping coverage
    assert {"T", "B", "L", "U"} <= _cov(rows, sel)
    assert len(sel) == 25
    assert order[25] in sel and order[24] not in sel
    assert all(usable[d] >= 6 for d in sel)


def test_select_documents_other_seed_selects_different_docs() -> None:
    rows, order, _ = _doc_fixture()
    pages = {d: 40 for d in order}
    s7 = bm.select_documents(rows, seed="7", pages=pages)
    s8 = bm.select_documents(rows, seed="8", pages=pages)
    assert s7 != s8


def test_document_first_questions_belong_to_chosen_docs_and_split_is_stable() -> None:
    rows, _, _ = _doc_fixture()
    pages = {r["doc_id"]: 40 for r in rows}
    first: list[tuple[str, str]] | None = None
    for _ in range(2):
        docs = bm.select_documents(rows, seed="7", pages=pages)
        pool = [r for r in rows if r["doc_id"] in set(docs)]
        sel = bm.select_sample(pool, seed="7", total=60, unanswerable_quota=12)
        # every sampled question belongs to one of the chosen documents
        assert {r["doc_id"] for r in sel} <= set(docs)
        # the split is the frozen per-qid hash: stable across runs
        for r in sel:
            assert r["split"] == bm.split_for(r["qid"], "7")
        pairs = [(r["qid"], r["split"]) for r in sel]
        if first is None:
            first = pairs
        else:
            assert pairs == first


# --- manifest counts --------------------------------------------------------------
def test_manifest_counts_add_up() -> None:
    sel = selected()
    c = bm.count_sample(sel)
    assert c["total"] == 200 == len(sel)
    assert c["by_split"]["dev"] + c["by_split"]["test"] == 200
    assert c["in_scope"] + c["out_of_scope_vision"] + c["unanswerable"] == 200
    assert sum(c["by_stratum"].values()) == 200
    assert sum(c["by_evidence"].values()) == 200
    assert sum(c["by_doc_type"].values()) == 200
    assert sum(c["by_answer_format"].values()) == 200
    # the unanswerable quota is min(quota, available)
    available_unans = sum(1 for r in bm.annotate(make_raw_rows()) if r["unanswerable"])
    assert c["unanswerable"] == min(40, available_unans)


def test_quotas_never_exceed_the_population() -> None:
    q = bm.allocate_quotas({"a": 100, "b": 30, "c": 5}, 50, minimum=1)
    assert sum(q.values()) == 50
    assert all(0 <= q[k] <= n for k, n in {"a": 100, "b": 30, "c": 5}.items())
    q2 = bm.allocate_quotas({"a": 1, "b": 1, "c": 1}, 2, minimum=1)
    assert sum(q2.values()) == 2


# --- the official-rules bridge ------------------------------------------------------
# The fixed table: (gold, extracted, answer_format, expected official score),
# covering Str / Int / Float / List / Not answerable.
TABLE = [
    ("Less well-off", "less well-off", "Str", 1.0),
    ("Not answerable", "Not answerable", "None", 1.0),
    ("Not answerable", "42", "None", 0.0),
    ("10", "10", "Int", 1.0),
    ("10", "10.4", "Int", 1.0),
    ("10", "9", "Int", 0.0),
    ("25.5", "25.5%", "Float", 1.0),
    ("25.5", "26.0", "Float", 0.0),
    ("['a', 'b']", "['b', 'a']", "List", 1.0),
    ("['a', 'b']", "['a']", "List", 0.0),
]


@pytest.mark.parametrize("gold,pred,fmt,want", TABLE, ids=lambda v: str(v).replace(" ", ""))
def test_scorer_wrapper_gives_the_official_score(
    gold: Any, pred: Any, fmt: str, want: float
) -> None:
    got = bm.score_row(gold, pred, fmt, OFFICIAL.eval_score)
    assert got == want
    # and it is the official rule, called as the official pipeline calls it
    assert got == _official_score(gold, pred, fmt)


# --- extraction: status mapping and the fake relay -----------------------------------
class FakeTransport:
    """In-memory relay: canned responses in order, every payload recorded."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.payloads: list[dict[str, Any]] = []

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.payloads.append(payload)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def qwen_reply(text: str) -> dict[str, Any]:
    return {
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def test_non_accepted_rows_map_to_not_answerable_without_a_relay_call() -> None:
    t = FakeTransport([])
    for status in ("none", "check_failed", "timeout", "error"):
        row = {"id": "q0001", "status": status, "spoken": None, "question": "q?"}
        extracted, fmt, extractor = bm.extract_for_row(row, t, "model")
        assert extracted == "Not answerable"
        assert fmt == "String"
        assert extractor == f"lane:{status}"
    assert t.payloads == []  # no relay call, no spend


def test_accepted_spoken_rows_go_through_the_relay() -> None:
    reply = qwen_reply(json.dumps({"extracted_answer": "10", "answer_format": "Integer"}))
    t = FakeTransport([reply])
    row = {"id": "q0001", "status": "accepted", "spoken": "The answer is 10.", "question": "q?"}
    extracted, fmt, extractor = bm.extract_for_row(row, t, "model")
    assert (extracted, fmt, extractor) == ("10", "Integer", "qwen")
    assert len(t.payloads) == 1
    payload = t.payloads[0]
    assert payload["temperature"] == 0
    content = payload["messages"][-1]["content"]
    # the official prompt, the official question/analysis layout, and the JSON ask
    assert content.startswith(bm.OFFICIAL_EXTRACTOR_PROMPT)
    assert "Question:q?" in content
    assert "Analysis:The answer is 10." in content


def test_list_extraction_stays_a_list() -> None:
    t = FakeTransport(
        [qwen_reply(json.dumps({"extracted_answer": ["a", "b"], "answer_format": "List"}))]
    )
    row = {
        "id": "q0002",
        "status": "accepted",
        "spoken": "The items are a and b, and nothing else.",
        "question": "q?",
    }
    extracted, fmt, _ = bm.extract_for_row(row, t, "model")
    assert extracted == ["a", "b"]
    assert fmt == "List"


def test_short_spoken_answer_is_used_verbatim_without_a_relay_call() -> None:
    # ticket 281 (q0639): the Qwen extractor turned the verbatim short spoken
    # answer "Subtask" into "Not answerable"; short spoken answers are now the
    # extraction themselves (no relay call, no spend, the row's own format)
    t = FakeTransport([])
    row = {
        "id": "q0639",
        "status": "accepted",
        "spoken": "Subtask",
        "question": "q?",
        "answer_format": "Str",
    }
    extracted, fmt, extractor = bm.extract_for_row(row, t, "model")
    assert (extracted, fmt, extractor) == ("Subtask", "Str", "short_verbatim")
    assert t.payloads == []  # no relay call
    # a long enough spoken answer still goes through the relay
    reply = qwen_reply(json.dumps({"extracted_answer": "10", "answer_format": "Integer"}))
    t2 = FakeTransport([reply])
    row2 = {
        "id": "q0003",
        "status": "accepted",
        "spoken": "The answer is 10.",  # 18 chars > EXTRACTOR_SHORT_MAX_CHARS
        "question": "q?",
        "answer_format": "Int",
    }
    extracted, fmt, extractor = bm.extract_for_row(row2, t2, "model")
    assert (extracted, fmt, extractor) == ("10", "Integer", "qwen")
    assert len(t2.payloads) == 1


# --- ticket 321 item 4: the citation-lead strip ------------------------------------
@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("As per 698bba535087fa9a7f9009e172a7f763.pdf: 2", "2"),
        ("As per NIKE_2021_10K.pdf: The answer is 10.", "The answer is 10."),
        ("as per x.pdf: 5", "5"),  # case-insensitive
        ("As per 2303.05039v2.pdf: 990.48", "990.48"),
        ("As per Guide-for-international-students-web.pdf: Chapter 2", "Chapter 2"),
        ("From your NIKE 2021 10K document: 42", "42"),
        ("From your report document: The total is 5.", "The total is 5."),
        ("No citation lead at all.", "No citation lead at all."),
        ("As per 2023 data, the value is 5", "As per 2023 data, the value is 5"),  # no colon
        ("As per x.pdf:", ""),  # lead only: the row has no spoken answer
        ("", ""),
    ],
    ids=lambda v: str(v).replace(" ", "_")[:40],
)
def test_strip_citation_lead(raw: str, want: str) -> None:
    assert bm.strip_citation_lead(raw) == want


def test_citation_lead_stripped_before_the_short_verbatim_shortcut() -> None:
    # q0141-shaped row: the spoken line is only a lead + a short answer; the
    # strip makes it short-verbatim (no relay call, the row's own format)
    row = {
        "id": "q0141",
        "status": "accepted",
        "spoken": "As per efd88e41c5f2606c57929cac6c1c0605.pdf: 2",
        "question": "q?",
        "answer_format": "Int",
    }
    extracted, fmt, extractor = bm.extract_for_row(row, None, "model")
    assert (extracted, fmt, extractor) == ("2", "Int", "short_verbatim")


def test_citation_lead_stripped_before_the_relay_extraction() -> None:
    # the relay sees the answer WITHOUT the lead
    reply = qwen_reply(json.dumps({"extracted_answer": "10", "answer_format": "Integer"}))
    t = FakeTransport([reply])
    row = {
        "id": "q0142",
        "status": "accepted",
        "spoken": "As per d.pdf: The answer is 10.",
        "question": "q?",
        "answer_format": "Int",
    }
    extracted, fmt, extractor = bm.extract_for_row(row, t, "model")
    assert (extracted, fmt, extractor) == ("10", "Integer", "qwen")
    content = t.payloads[0]["messages"][-1]["content"]
    assert "Analysis:The answer is 10." in content
    assert "As per" not in content


def test_spoken_line_that_is_only_a_citation_lead_has_no_answer() -> None:
    t = FakeTransport([])
    row = {
        "id": "q0143",
        "status": "accepted",
        "spoken": "As per d.pdf: ",
        "question": "q?",
        "answer_format": "Int",
    }
    extracted, fmt, extractor = bm.extract_for_row(row, t, "model")
    assert (extracted, fmt, extractor) == ("Not answerable", "String", "lane:accepted")
    assert t.payloads == []  # no relay call


# --- ticket 321 item 5: the 40-row hand-grading sheet -----------------------------
def _grade_fixture_rows(n: int = 120) -> list[dict]:
    """n score rows: even ids answered (accepted + spoken), odd ids refused."""
    rows = []
    for i in range(n):
        qid = f"q{i:04d}"
        answered = i % 2 == 0
        rows.append(
            {
                "id": qid,
                "question": f"q{i}?",
                "gold": "10",
                "answer_format": "Int",
                "status": "accepted" if answered else "none",
                "spoken": "The answer is 10." if answered else "",
                "extracted": "10" if answered else "Not answerable",
                "extracted_format": "Integer" if answered else "String",
                "extractor": "qwen" if answered else "lane:none",
                "score": 1.0 if answered else 0.0,
                "score_clean": 1.0 if answered else None,
                "clean_rules": [] if answered else None,
            }
        )
    return rows


def test_select_grade_rows_is_answered_only_seeded_and_deterministic() -> None:
    rows = _grade_fixture_rows()
    selected = bm.select_grade_rows(rows, n=40, seed="7")
    assert len(selected) == 40
    ids = [r["id"] for r in selected]
    assert ids == sorted(ids)
    assert all(str(r["status"]) == "accepted" and str(r["spoken"]).strip() for r in selected)
    # deterministic per seed
    assert [r["id"] for r in bm.select_grade_rows(rows, n=40, seed="7")] == ids
    # a different seed changes the sample (with 60 answered / 40 seats this is
    # a non-trivial subset; the salt differs from the calibration salt too)
    other = [r["id"] for r in bm.select_grade_rows(rows, n=40, seed="8")]
    assert other != ids
    # n above the answered count caps at the population
    assert len(bm.select_grade_rows(rows, n=500, seed="7")) == 60
    # n below the population never over-selects
    assert len(bm.select_grade_rows(rows, n=1, seed="7")) == 1


def test_grade_sheet_has_all_fields_and_an_empty_human_line() -> None:
    rows = bm.select_grade_rows(_grade_fixture_rows(), n=3, seed="7")
    sheet = bm.render_grade_sheet(rows, "dev-reader-2a", 3, "7")
    for r in rows:
        assert f"## {r['id']}" in sheet
        assert f"- question: {r['question']}" in sheet
        assert f"- gold: {r['gold']}" in sheet
        assert f"- spoken: {r['spoken']}" in sheet
        assert f"- extracted: {r['extracted']!r}" in sheet
        assert f"- official: {r['score']}" in sheet
        assert f"- clean: {r['score_clean']}" in sheet
        assert "- human:" in sheet
    assert sheet.count("- human:") == 3
    # the sheet is ungraded: no human verdicts anywhere
    assert "human: right" not in sheet
    assert "human: wrong" not in sheet and "human: partial" not in sheet
    assert "ticket 321 item 5" in sheet


def test_sheet_grade_cmd_end_to_end(tmp_path: Path) -> None:
    # the run jsonl is the source of truth for ANSWERED
    run_path = tmp_path / "run-dev-reader-2a.jsonl"
    score_path = tmp_path / "score-dev-reader-2a.json"
    rows = _grade_fixture_rows(120)
    run_lines = [
        json.dumps({"id": r["id"], "status": r["status"], "spoken": r["spoken"]}) for r in rows
    ]
    run_path.write_text("\n".join(run_lines) + "\n", encoding="utf-8")
    score_path.write_text(json.dumps({"tag": "dev-reader-2a", "rows": rows}), encoding="utf-8")
    out_path = tmp_path / "grade-40.md"
    rc = bm.cmd_sheet_grade(
        argparse.Namespace(
            tag="dev-reader-2a",
            score=str(score_path),
            run=str(run_path),
            n=40,
            seed="7",
            out=str(out_path),
        )
    )
    assert rc == 0
    text = out_path.read_text(encoding="utf-8")
    assert text.count("- human:") == 40
    # every sheet row is accepted in the run file with spoken text
    for line in text.splitlines():
        if line.startswith("## "):
            qid = line[3:]
            assert any(
                json.loads(rl)["id"] == qid and json.loads(rl)["status"] == "accepted"
                for rl in run_lines
            )
    # missing run file -> error 2
    rc = bm.cmd_sheet_grade(
        argparse.Namespace(
            tag="dev-reader-2a",
            score=str(score_path),
            run=str(tmp_path / "nope.jsonl"),
            n=40,
            seed="7",
            out=str(out_path),
        )
    )
    assert rc == 2
    # a score row absent from the run file -> loud error
    run2 = tmp_path / "run2.jsonl"
    run2.write_text("\n".join(run_lines[:100]) + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="not in"):
        bm.cmd_sheet_grade(
            argparse.Namespace(
                tag="dev-reader-2a",
                score=str(score_path),
                run=str(run2),
                n=40,
                seed="7",
                out=str(out_path),
            )
        )


def test_score_rows_end_to_end_with_fakes() -> None:
    reply = qwen_reply(json.dumps({"extracted_answer": "10", "answer_format": "Integer"}))
    t = FakeTransport([reply])
    rows = [
        {
            "id": "q0000",
            "doc_id": "d.pdf",
            "question": "q0?",
            "answer": "10",
            "answer_format": "Int",
            "evidence_sources": ["Table"],
            "split": "dev",
            "out_of_scope_vision": False,
            "stratum": "table",
            "doc_type": "Brochure",
            "status": "accepted",
            "spoken": "The answer is 10.",
            "file": "d.pdf",
            "file_matches_doc_id": True,
        },
        {
            "id": "q0001",
            "doc_id": "d.pdf",
            "question": "q1?",
            "answer": "Not answerable",
            "answer_format": "None",
            "evidence_sources": ["Pure-text (Plain-text)"],
            "split": "dev",
            "out_of_scope_vision": False,
            "stratum": "unanswerable",
            "doc_type": "Brochure",
            "status": "none",
            "spoken": None,
            "file": None,
            "file_matches_doc_id": None,
        },
    ]
    scored = bm.score_rows(rows, t, "model", OFFICIAL.eval_score)
    assert scored[0]["score"] == 1.0 and scored[0]["extractor"] == "qwen"
    assert scored[1]["extracted"] == "Not answerable"
    assert scored[1]["extractor"] == "lane:none"
    assert scored[1]["score"] == 1.0
    assert scored[1]["unanswerable"] is True


# --- the resumable runner ------------------------------------------------------------
class FakeLane:
    """A DocResult-shaped lane that answers from the row id (no network)."""

    def __init__(
        self,
        fail_ids: frozenset[str] = frozenset(),
        fallback: str | None = None,
    ) -> None:
        self.fail_ids = fail_ids
        self.fallback = fallback
        self.questions: list[str] = []

    async def __call__(self, question: str, row: Mapping[str, Any]) -> SimpleNamespace:
        self.questions.append(question)
        if row["id"] in self.fail_ids:
            return SimpleNamespace(
                status="error",
                spoken=None,
                file=None,
                quotes=[],
                cited_pages=[],
                quote_files=[],
                calls=1,
                fallback=None,
            )
        return SimpleNamespace(
            status="accepted",
            spoken=f"answer for {row['id']}",
            file=row["doc_id"],
            quotes=["quote"],
            cited_pages=[1],
            quote_files=[row["doc_id"]],
            calls=1,
            fallback=self.fallback,
        )


def run_rows(n: int) -> list[dict[str, Any]]:
    return [
        {
            "id": f"q{i:04d}",
            "doc_id": "d.pdf",
            "split": "dev",
            "question": f"q{i}?",
        }
        for i in range(n)
    ]


async def test_runner_writes_one_line_per_row(tmp_path: Path) -> None:
    out = tmp_path / "run-x.jsonl"
    lane = FakeLane()
    new, skipped = await bm.run_questions(run_rows(3), lane, out)
    assert skipped == 0 and len(new) == 3
    lines = out.read_text(encoding="utf-8").splitlines()
    assert [json.loads(ln)["id"] for ln in lines] == ["q0000", "q0001", "q0002"]
    assert lane.questions == ["q0?", "q1?", "q2?"]


async def test_runner_skips_done_ids(tmp_path: Path) -> None:
    out = tmp_path / "run-x.jsonl"
    await bm.run_questions(run_rows(3), FakeLane(), out)
    lane = FakeLane()
    new, skipped = await bm.run_questions(run_rows(4), lane, out)
    assert skipped == 3
    assert len(new) == 1 and new[0]["id"] == "q0003"
    assert lane.questions == ["q3?"]  # only the new id was answered
    ids = [json.loads(ln)["id"] for ln in out.read_text(encoding="utf-8").splitlines()]
    assert ids == ["q0000", "q0001", "q0002", "q0003"]


async def test_runner_records_errors_and_stops_point_is_the_callers(tmp_path: Path) -> None:
    out = tmp_path / "run-x.jsonl"
    lane = FakeLane(fail_ids=frozenset({"q0000"}))
    new, _ = await bm.run_questions(run_rows(2), lane, out)
    assert new[0]["status"] == "error" and new[0]["spoken"] is None
    assert new[1]["status"] == "accepted"


def test_record_from_result_maps_the_docresult() -> None:
    row = {"id": "q0000", "doc_id": "PH_x.pdf", "split": "dev", "question": "q?"}
    res = SimpleNamespace(
        status="accepted",
        spoken="As per PH_x.pdf: 10.",
        file="PH_x.pdf",
        quotes=["10"],
        cited_pages=[3],
        quote_files=["PH_x.pdf"],
        calls=2,
        fallback="search",  # the fallback pass fired (ticket 276)
    )
    rec = bm.record_from_result(row, res, 1.2345, "faithful")
    assert rec["status"] == "accepted"
    assert rec["spoken"] == "As per PH_x.pdf: 10."
    assert rec["file"] == "PH_x.pdf"
    assert rec["file_matches_doc_id"] is True
    assert rec["quotes"] == ["10"]
    assert rec["cited_pages"] == [3]
    assert rec["quote_files"] == ["PH_x.pdf"]
    assert rec["calls"] == 2
    assert rec["fallback"] == "search"  # DocResult.fallback, as is
    assert rec["lane_mode"] == "faithful"
    assert rec["seconds"] == 1.234  # rounded to ms
    # a citation of another file does not match the question's doc_id
    other = SimpleNamespace(
        status="accepted",
        spoken="x",
        file="other.pdf",
        quotes=[],
        cited_pages=[],
        quote_files=[],
        calls=1,
        fallback=None,
    )
    assert bm.record_from_result(row, other, 0.5, "bare")["file_matches_doc_id"] is False
    # nothing cited at all (a result without a fallback attribute records None)
    nothing = SimpleNamespace(
        status="none",
        spoken=None,
        file=None,
        quotes=[],
        cited_pages=[],
        quote_files=[],
        calls=1,
    )
    rec3 = bm.record_from_result(row, nothing, 0.5, "faithful")
    assert rec3["file_matches_doc_id"] is None and rec3["spoken"] is None
    assert rec3["fallback"] is None and rec3["lane_mode"] == "faithful"


async def test_run_rows_carry_lane_mode_and_fallback(tmp_path: Path) -> None:
    out = tmp_path / "run-x.jsonl"
    await bm.run_questions(run_rows(2), FakeLane(fallback="file"), out, lane_mode="faithful")
    recs = [json.loads(ln) for ln in out.read_text(encoding="utf-8").splitlines()]
    assert all(r["lane_mode"] == "faithful" for r in recs)
    assert all(r["fallback"] == "file" for r in recs)
    out2 = tmp_path / "run-y.jsonl"
    await bm.run_questions(run_rows(2), FakeLane(), out2, lane_mode="bare")
    recs2 = [json.loads(ln) for ln in out2.read_text(encoding="utf-8").splitlines()]
    assert all(r["lane_mode"] == "bare" and r["fallback"] is None for r in recs2)


# --- lane modes (ticket 276: the production-faithful lane) ----------------------
FIXED_NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)


class FakeIndex:
    """A DbIndex-shaped fake: ``enumerate_files`` answers from a scripted table
    (a list of rows, a raw string, or a raised error), recording the calls."""

    def __init__(self, table: Any = None, *, error: Exception | None = None) -> None:
        self.table = table if table is not None else []
        self.error = error
        self.calls: list[tuple[str, int]] = []

    def enumerate_files(self, query: str, limit: int = 50) -> Any:
        self.calls.append((query, limit))
        if self.error is not None:
            raise self.error
        if isinstance(self.table, str):
            return self.table
        return list(self.table)


@pytest.fixture()
def decode_rows_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for ``voice_pipeline.doc_answer.decode_rows``: the bench imports
    it lazily inside ``make_file_has`` (the real one lives in the pipeline venv,
    which these tests do not need). The stub keeps the contract the bench relies
    on: list of dict rows in, dict rows out; an undecodable string -> []."""

    def decode_rows(result: Any) -> list[dict[str, Any]]:
        if isinstance(result, str):
            try:
                value = json.loads(result)
            except ValueError:
                return []
        else:
            value = result
        if isinstance(value, list):
            return [i for i in value if isinstance(i, dict)]
        return []

    parent = types.ModuleType("voice_pipeline")
    mod = types.ModuleType("voice_pipeline.doc_answer")
    mod.decode_rows = decode_rows  # type: ignore[attr-defined]
    parent.doc_answer = mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "voice_pipeline", parent)
    monkeypatch.setitem(sys.modules, "voice_pipeline.doc_answer", mod)


async def _no_context(_q: str) -> list[dict[str, Any]]:
    return []


async def _no_request(system: str, content: str, schema: Any = None) -> str:
    raise AssertionError("the scripted lane must not call the request")


def _fake_ask_documents(captured: dict[str, Any]) -> Any:
    """A scripted ask_documents that records everything the lane wiring passes it."""

    async def fake(question: str, **kwargs: Any) -> SimpleNamespace:
        captured["question"] = question
        captured.update(kwargs)
        return SimpleNamespace(
            status="none",
            spoken=None,
            file=None,
            quotes=[],
            cited_pages=[],
            quote_files=[],
            calls=2,
            fallback=None,
        )

    return fake


async def test_make_catalog_returns_the_file_names_list() -> None:
    names = ["a.pdf", "b.pdf"]
    catalog = bm.make_catalog(names)
    got = await catalog()
    # production shape: a flat list[str] (doc_route.parse_docs_status's names)
    assert got == ["a.pdf", "b.pdf"]
    got.remove("a.pdf")  # the catalog returns a copy, not the stored list
    assert names == ["a.pdf", "b.pdf"]


async def test_faithful_lane_passes_catalog_file_has_and_fallback(
    decode_rows_stub: Any,
) -> None:
    captured: dict[str, Any] = {}
    idx = FakeIndex([{"rel_key": "a.pdf", "line": "x"}])
    ask = bm.make_lane_ask(
        _fake_ask_documents(captured),
        lane_mode="faithful",
        context_fn=_no_context,
        doc_request=_no_request,
        catalog=bm.make_catalog(["a.pdf", "b.pdf"]),
        file_has=bm.make_file_has(idx),
        file_names=["a.pdf", "b.pdf"],
        cards={},
        now=FIXED_NOW,
        budget_s=60.0,
    )
    res = await ask("How many?", {"id": "q0000", "doc_id": "a.pdf"})
    assert captured["question"] == "How many?"
    assert captured["web"] is None  # still docs-only
    assert captured["catalog"] is not None
    assert captured["file_has"] is not None
    assert captured["allow_fallback"] is True
    # the wired pieces behave like production's: the catalog is the file list,
    # file_has is the whole-file token check over the index (limit 100, rel_key)
    assert await captured["catalog"]() == ["a.pdf", "b.pdf"]
    assert await captured["file_has"]("tok", "a.pdf") is True
    assert await captured["file_has"]("tok", "zz.pdf") is False
    assert idx.calls == [("tok", 100), ("tok", 100)]
    # the closure returns the lane's result untouched
    assert res.status == "none"


async def test_bare_lane_passes_no_catalog_no_file_has_no_fallback(
    decode_rows_stub: Any,
) -> None:
    captured: dict[str, Any] = {}
    # a catalog IS built here: bare mode must still not pass it (the 272 wiring)
    ask = bm.make_lane_ask(
        _fake_ask_documents(captured),
        lane_mode="bare",
        context_fn=_no_context,
        doc_request=_no_request,
        catalog=bm.make_catalog(["a.pdf"]),
        file_has=bm.make_file_has(FakeIndex()),
        file_names=["a.pdf"],
        cards={},
        now=FIXED_NOW,
        budget_s=60.0,
    )
    await ask("How many?", {"id": "q0000", "doc_id": "a.pdf"})
    assert captured["catalog"] is None
    assert captured["file_has"] is None
    assert captured["allow_fallback"] is False
    assert captured["web"] is None


async def test_file_has_fails_open_on_exception(decode_rows_stub: Any) -> None:
    fh = bm.make_file_has(FakeIndex(error=RuntimeError("db down")))
    assert await fh("Guam", "a.pdf") is True


async def test_file_has_fails_open_cut_at_100_rows(decode_rows_stub: Any) -> None:
    rows = [{"rel_key": f"f{i:03d}.pdf", "line": "x"} for i in range(100)]
    fh = bm.make_file_has(FakeIndex(rows))
    assert await fh("Guam", "absent.pdf") is True  # the file may sit past the end


async def test_file_has_fails_open_on_truncated_string(decode_rows_stub: Any) -> None:
    fh = bm.make_file_has(FakeIndex('{"rel_key": "a.pdf"} [truncated]'))
    assert await fh("Guam", "a.pdf") is True


async def test_file_has_fails_open_on_undecodable_string(decode_rows_stub: Any) -> None:
    fh = bm.make_file_has(FakeIndex("not json at all"))
    assert await fh("Guam", "a.pdf") is True


async def test_file_has_matches_on_rel_key(decode_rows_stub: Any) -> None:
    idx = FakeIndex([{"rel_key": "a.pdf", "line": "x"}, {"rel_key": "b.pdf", "line": "y"}])
    fh = bm.make_file_has(idx)
    assert await fh("Guam", "a.pdf") is True
    assert await fh("Guam", "c.pdf") is False  # a complete list proves absence
    assert idx.calls == [("Guam", 100), ("Guam", 100)]


# --- aggregates --------------------------------------------------------------------
def scored_rows_fixture() -> list[dict[str, Any]]:
    return [
        {
            "id": "q0000",
            "gold": "10",
            "extracted": "10",
            "score": 1.0,
            "answer_format": "Int",
            "evidence_sources": ["Table"],
            "split": "dev",
            "out_of_scope_vision": False,
            "unanswerable": False,
            "stratum": "table",
            "file_matches_doc_id": True,
            "extractor": "qwen",
        },
        {
            "id": "q0001",
            "gold": "x",
            "extracted": "y",
            "score": 0.0,
            "answer_format": "Str",
            "evidence_sources": ["Pure-text (Plain-text)"],
            "split": "dev",
            "out_of_scope_vision": False,
            "unanswerable": False,
            "stratum": "text",
            "file_matches_doc_id": False,
            "extractor": "qwen",
        },
        {
            "id": "q0002",
            "gold": "Not answerable",
            "extracted": "Not answerable",
            "score": 1.0,
            "answer_format": "None",
            "evidence_sources": ["Pure-text (Plain-text)"],
            "split": "dev",
            "out_of_scope_vision": False,
            "unanswerable": True,
            "stratum": "unanswerable",
            "file_matches_doc_id": None,
            "extractor": "lane:none",
        },
        {
            "id": "q0003",
            "gold": "v",
            "extracted": "v",
            "score": 1.0,
            "answer_format": "Str",
            "evidence_sources": ["Chart"],
            "split": "test",
            "out_of_scope_vision": True,
            "unanswerable": False,
            "stratum": "chart_image",
            "file_matches_doc_id": True,
            "extractor": "qwen",
        },
    ]


def test_aggregate_buckets_exclude_vision_from_the_headline() -> None:
    agg = bm.aggregate_scores(scored_rows_fixture(), OFFICIAL.eval_acc_and_f1)
    assert agg["n_rows"] == 4
    assert agg["headline"]["n"] == 2 and agg["headline"]["acc"] == 0.5
    assert agg["core"]["n"] == 3 and agg["core"]["acc"] == round(2 / 3, 4)
    assert agg["unanswerable"] == {"n": 1, "acc": 1.0}
    assert agg["out_of_scope_vision"]["n"] == 1
    assert agg["out_of_scope_vision"]["acc"] == 1.0
    assert agg["official_overall"]["acc"] == 0.75
    # by_split / by_source / by_format are computed on the in-scope rows only
    assert agg["by_split"] == {"dev": {"n": 3, "acc": round(2 / 3, 4)}}
    assert "Chart" not in agg["by_evidence_source"]
    assert agg["by_evidence_source"]["Table"] == {"n": 1, "acc": 1.0}
    assert agg["by_answer_format"]["Int"] == {"n": 1, "acc": 1.0}
    assert agg["cited_file_match"] == {"n": 2, "matches": 1}
    assert agg["extractors"] == {"lane:none": 1, "qwen": 3}


def test_official_f1_is_unanswerable_aware() -> None:
    # the official F1 over the in-scope rows: recall/precision per eval_acc_and_f1
    agg = bm.aggregate_scores(scored_rows_fixture(), OFFICIAL.eval_acc_and_f1)
    # scores of answerable-gold rows: 1.0 + 0.0 = 1.0; n answerable = 2 -> recall 0.5
    # preds != 'Not answerable': 2 -> precision 0.5 -> F1 0.5
    assert agg["core"]["f1"] == 0.5


def test_calibration_selection_is_stratified_and_seeded() -> None:
    rows = scored_rows_fixture()
    sel = bm.select_calibration(rows, n=3, seed="7")
    assert len(sel) == 3
    # seeded: stable
    assert [r["id"] for r in sel] == [r["id"] for r in bm.select_calibration(rows, n=3, seed="7")]
    # stratified: the two strata present each get >= 1
    strata = {r["id"]: r["stratum"] for r in rows}
    assert len({strata[r["id"]] for r in sel}) >= 2


def test_join_run_with_questions_raises_on_unknown_id() -> None:
    questions = [
        {
            "id": "q0000",
            "doc_id": "d.pdf",
            "question": "q0?",
            "answer": "10",
            "answer_format": "Int",
            "evidence_sources": ["Table"],
            "split": "dev",
            "flags": {"out_of_scope_vision": False, "stratum": "table", "doc_type": "Brochure"},
        }
    ]
    joined = bm.join_run_with_questions(
        [{"id": "q0000", "status": "accepted", "spoken": "s", "question": "q0?"}], questions
    )
    assert joined[0]["answer"] == "10"
    with pytest.raises(RuntimeError, match="not in"):
        bm.join_run_with_questions([{"id": "q9999", "status": "none"}], questions)


def test_join_run_with_questions_carries_calls_for_the_refusal_split() -> None:
    # ticket 321 item 3: the score_clean clean_refusal / produced_nothing
    # split reads the run row's `calls` (the lane's model-call count)
    questions = [
        {
            "id": "q0000",
            "doc_id": "d.pdf",
            "question": "q0?",
            "answer": "Not answerable",
            "answer_format": "None",
            "evidence_sources": ["Pure-text (Plain-text)"],
            "split": "dev",
            "flags": {
                "out_of_scope_vision": False,
                "stratum": "unanswerable",
                "doc_type": "Brochure",
            },
        }
    ]
    joined = bm.join_run_with_questions(
        [{"id": "q0000", "status": "none", "calls": 0, "question": "q0?"}], questions
    )
    assert joined[0]["calls"] == 0
    joined = bm.join_run_with_questions(
        [{"id": "q0000", "status": "none", "calls": 2, "question": "q0?"}], questions
    )
    assert joined[0]["calls"] == 2
    # a legacy run row without the field stays None (the strata code keeps
    # such rows in clean_refusal)
    joined = bm.join_run_with_questions(
        [{"id": "q0000", "status": "none", "question": "q0?"}], questions
    )
    assert joined[0]["calls"] is None


def test_read_done_ids_ignores_torn_lines(tmp_path: Path) -> None:
    p = tmp_path / "run.jsonl"
    p.write_text('{"id": "q0000"}\n{"id": "q0001"}\n{"id": "q0002"', encoding="utf-8")
    assert bm.read_done_ids(p) == {"q0000", "q0001"}
    assert bm.read_done_ids(tmp_path / "missing.jsonl") == set()


# --- ticket 278 (T1): harness integrity & the clean diagnostic gate -----------------
def test_record_from_result_logs_the_diagnostic_fields_when_present() -> None:
    row = {"id": "q0000", "doc_id": "PH_x.pdf", "split": "dev", "question": "q?"}
    res = SimpleNamespace(
        status="check_failed",
        spoken=None,
        file="PH_x.pdf",
        quotes=[],
        cited_pages=[],
        quote_files=[],
        calls=1,
        fallback=None,
        rejected={"answer": "10", "quote": "q", "failed": "name"},
        calc="1+1",
    )
    rec = bm.record_from_result(
        row, res, 1.0, "faithful", answerer="local Qwen relay (M)", budget_s=6.0, doc_scoped=True
    )
    # the diagnostic fields are logged when present
    assert rec["rejected"] == {"answer": "10", "quote": "q", "failed": "name"}
    assert rec["calc"] == "1+1"
    assert rec["answerer"] == "local Qwen relay (M)"
    assert rec["budget_s"] == 6.0
    assert rec["doc_scoped"] is True
    # ...and absent when the result has no such attribute (never a KeyError)
    bare = SimpleNamespace(
        status="none",
        spoken=None,
        file=None,
        quotes=[],
        cited_pages=[],
        quote_files=[],
        calls=1,
        fallback=None,
    )
    rec2 = bm.record_from_result(row, bare, 1.0, "faithful")
    assert "rejected" not in rec2 and "calc" not in rec2
    assert "answerer" not in rec2 and "budget_s" not in rec2
    assert rec2["doc_scoped"] is False


async def test_run_questions_forwards_the_run_config(tmp_path: Path) -> None:
    out = tmp_path / "run-x.jsonl"
    await bm.run_questions(
        run_rows(2),
        FakeLane(),
        out,
        lane_mode="faithful",
        answerer="local Qwen relay (M)",
        budget_s=6.0,
        doc_scoped=True,
    )
    recs = [json.loads(ln) for ln in out.read_text(encoding="utf-8").splitlines()]
    assert all(r["answerer"] == "local Qwen relay (M)" for r in recs)
    assert all(r["budget_s"] == 6.0 for r in recs)
    assert all(r["doc_scoped"] is True for r in recs)


def test_join_run_with_questions_carries_the_run_row_fields() -> None:
    questions = [
        {
            "id": "q0000",
            "doc_id": "d.pdf",
            "question": "q0?",
            "answer": "10",
            "answer_format": "Int",
            "evidence_sources": ["Table"],
            "split": "dev",
            "flags": {"out_of_scope_vision": False, "stratum": "table", "doc_type": "Brochure"},
        }
    ]
    joined = bm.join_run_with_questions(
        [
            {
                "id": "q0000",
                "status": "none",
                "spoken": None,
                "question": "q0?",
                "lane_mode": "faithful",
                "answerer": "local Qwen relay (M)",
                "thinking": None,
                "refused": True,
                "doc_scoped": True,
            }
        ],
        questions,
    )
    assert joined[0]["lane_mode"] == "faithful"
    assert joined[0]["answerer"] == "local Qwen relay (M)"
    assert joined[0]["refused"] is True
    assert joined[0]["doc_scoped"] is True


# ---- item 1 (ticket 320): the MCP doc_context tool's cap is the DbIndex default ---
#
# The live agent_server reaches the whole-file retrieval through the MCP doc_context
# tool; the bench reaches it through DbIndex.doc_context directly. The tool's defaults
# must be the DbIndex defaults (one source of truth) - the old 450_000 hardcode in
# mcp_servers/docs.py silently overrode ticket 281's 550_000 in production, so the
# bench was not "reproducing exactly what agent_server does".


def test_mcp_doc_context_tool_defaults_track_dbindex() -> None:
    from voice_agent.mcp_servers import docs as docs_mod
    from voice_agent.rag.dbindex import DbIndex

    db_params = inspect.signature(DbIndex.doc_context).parameters
    # the known value is pinned too: the 550k ticket 281 fitted to the 10-Ks
    assert db_params["whole_max_chars"].default == 550_000
    for name in ("n_files", "whole_max_chars", "max_pages_big"):
        assert docs_mod._DOC_CONTEXT_DEFAULTS[name] == db_params[name].default


def test_mcp_doc_context_tool_effective_cap_equals_dbindex_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # end to end: build the real server (the DbIndex is a no-init stand-in - the test
    # inspects the registered tool's signature, it never queries the DB) and check the
    # tool's effective defaults against the DbIndex signature fresh-read here
    from voice_agent.mcp_servers import docs as docs_mod
    from voice_agent.rag.dbindex import DbIndex

    class _NoInitDbIndex(DbIndex):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass  # signature only; never touch the filesystem

        def close(self) -> None:
            pass  # nothing was opened

    monkeypatch.setattr(docs_mod, "DbIndex", _NoInitDbIndex)
    server = docs_mod.build_server(corpus=tmp_path / "corpus", db=tmp_path / "corpus.db")
    tools = {t.name: t for t in server._tool_manager.list_tools()}
    tool_params = inspect.signature(tools["doc_context"].fn).parameters
    db_params = inspect.signature(DbIndex.doc_context).parameters
    for name in ("n_files", "whole_max_chars", "max_pages_big"):
        assert tool_params[name].default == db_params[name].default, (
            f"the doc_context tool's {name} default must be DbIndex.doc_context's "
            f"(one source of truth), got {tool_params[name].default!r} "
            f"vs {db_params[name].default!r}"
        )
    assert tool_params["whole_max_chars"].default == 550_000


# ---- item 4 (ticket 320): the gemini request takes the reader's settings -----------
#
# make_gemini_request's request must accept and pass through thinking/max_output_tokens
# the way make_doc_request_wholedoc already does - the wholedoc reader passes them per
# call, and the old signature made a `--lane-backend gemini --lane-mode wholedoc` run
# raise TypeError before the first row. Offline: the production gemini_json_request is a
# stub; no Gemini call, no key, no spend.


def _stub_gemini_module(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Record the factory and per-call args the bench passes to the production request.

    The main venv cannot import voice_pipeline.ask_documents (the pipecat/mcp version
    clash), so the stub module is injected into sys.modules: make_gemini_request's
    ``from voice_pipeline.ask_documents import gemini_json_request`` picks it up."""
    state: dict[str, Any] = {"factory": None, "calls": []}

    async def fake_inner(system: str, content: str, schema: Any = None, **kwargs: Any) -> str:
        state["calls"].append({"system": system, "content": content, "schema": schema, **kwargs})
        return '{"status": "none"}'

    async def fake_gemini_json_request(*args: Any, **kwargs: Any) -> Any:
        state["factory"] = {"args": args, "kwargs": kwargs}
        return fake_inner

    stub = types.ModuleType("voice_pipeline.ask_documents")
    stub.gemini_json_request = fake_gemini_json_request
    monkeypatch.setitem(sys.modules, "voice_pipeline.ask_documents", stub)
    return state


async def test_gemini_request_forwards_the_factory_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _stub_gemini_module(monkeypatch)
    request = await bm.make_gemini_request(10.0, thinking="low", max_output_tokens=1500)
    # the factory-level defaults go to the production request (its signature has
    # carried them since ticket 280/S)
    assert state["factory"] is not None
    assert state["factory"]["kwargs"] == {"thinking": "low", "max_output_tokens": 1500}
    assert request is not None  # the request is what the lane would receive


async def test_gemini_request_accepts_the_readers_per_call_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the wholedoc reader passes its thinking level (LOW, MEDIUM on a calc cue) and
    # READER_MAX_OUTPUT_TOKENS (1500) per call - the gemini request must take them
    state = _stub_gemini_module(monkeypatch)
    request = await bm.make_gemini_request(10.0, thinking="low", max_output_tokens=1500)
    await request(
        "system",
        "content",
        {"type": "object"},
        thinking="medium",
        max_output_tokens=1234,
    )
    assert len(state["calls"]) == 1
    assert state["calls"][0]["thinking"] == "medium"
    assert state["calls"][0]["max_output_tokens"] == 1234
    # without per-call values the production request's factory level applies
    await request("system", "content", {"type": "object"})
    assert state["calls"][1]["thinking"] is None
    assert state["calls"][1]["max_output_tokens"] is None


async def test_gemini_request_spend_cap_still_fires_before_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _stub_gemini_module(monkeypatch)
    request = await bm.make_gemini_request(0.000001)  # a sub-microdollar cap
    with pytest.raises(bm.SpendCapError):
        await request("system", "x" * 4_000_000)
    assert state["calls"] == []  # the cap stops the call before it happens


def test_gemini_flags_default_to_the_readers_settings() -> None:
    # --thinking/--max-output-tokens exist on the run command and default to the
    # wholedoc reader's settings (low, 1500)
    args = bm.parse_args(["run", "--split", "dev", "--tag", "t320"])
    assert args.thinking == "low"
    assert args.max_output_tokens == 1500
    args = bm.parse_args(
        [
            "run",
            "--split",
            "dev",
            "--tag",
            "t320",
            "--thinking",
            "high",
            "--max-output-tokens",
            "999",
        ]
    )
    assert args.thinking == "high"
    assert args.max_output_tokens == 999


def test_run_row_records_the_gemini_settings() -> None:
    res = SimpleNamespace(status="none", spoken=None, file=None, quotes=[], calls=1, fallback=None)
    rec = bm.record_from_result(
        {"id": "q1", "doc_id": "d1", "split": "dev", "question": "q?"},
        res,
        1.0,
        "faithful",
        thinking="low",
        max_output_tokens=1500,
    )
    assert rec["thinking"] == "low"
    assert rec["max_output_tokens"] == 1500
    # the settings are optional (the qwen backend passes None: nothing recorded)
    rec2 = bm.record_from_result(
        {"id": "q1", "doc_id": "d1", "split": "dev", "question": "q?"}, res, 1.0, "faithful"
    )
    assert "thinking" not in rec2
    assert "max_output_tokens" not in rec2
    # a thinking the lane recorded on the result itself (ticket 278) wins
    res_laned = SimpleNamespace(
        status="none", spoken=None, file=None, quotes=[], calls=1, fallback=None, thinking="high"
    )
    rec3 = bm.record_from_result(
        {"id": "q1", "doc_id": "d1", "split": "dev", "question": "q?"},
        res_laned,
        1.0,
        "faithful",
        thinking="low",
        max_output_tokens=1500,
    )
    assert rec3["thinking"] == "high"
    assert rec3["max_output_tokens"] == 1500


def test_answerer_summary_reports_the_true_backend() -> None:
    rows = [
        {
            "id": "q1",
            "lane_mode": "wholedoc-gemini-file",
            "answerer": "Gemini (gemini-3.1-flash-lite, thinking=high)",
            "thinking": "high",
        },
        {"id": "q2", "lane_mode": "faithful", "answerer": "local Qwen relay (M)", "thinking": None},
    ]
    s = bm.answerer_summary(rows, "M")
    # the Gemini rows say Gemini, with the model and the thinking level
    assert "Gemini (gemini-3.1-flash-lite, thinking=high)" in s
    assert "local Qwen relay (M)" in s


def test_answerer_from_lane_is_best_effort_for_old_rows() -> None:
    # rows that predate the `answerer` field are labeled from `lane_mode`
    assert bm.answerer_from_lane("faithful", "M") == "local Qwen relay (M)"
    assert bm.answerer_from_lane("oracle-pages", "M") == "local Qwen relay (M) [oracle pages]"
    assert "Gemini" in bm.answerer_from_lane("wholedoc-gemini-file", "M")


def _clean_report_fixture() -> dict[str, Any]:
    aggregate = bm.aggregate_scores(scored_rows_fixture(), OFFICIAL.eval_acc_and_f1)
    return {
        "tag": "t",
        "aggregate": aggregate,
        "answerer_summary": "local Qwen relay (Qwen/Qwen3.8-27B)",
        "extractor_model": "Qwen/Qwen3.8-27B",
    }


def test_score_header_reports_the_real_backend_not_a_hardcoded_one() -> None:
    md = bm.render_score_table(_clean_report_fixture())
    assert "answerer: local Qwen relay (Qwen/Qwen3.8-27B)" in md
    assert "extractor: Qwen/Qwen3.8-27B" in md
    # the old hardcoded backend label is gone
    assert "answerer: local Qwen; extractor: local Qwen" not in md


def test_score_header_prints_the_clean_metric_and_the_strata() -> None:
    report = _clean_report_fixture()
    report["score_clean"] = {
        "n_in_scope_answerable": 2,
        "n_in_scope_unanswerable": 1,
        "strict": {"headline_acc": 0.75, "unans_acc": 1.0, "flipped": []},
        "with_gold_fixes": {
            "headline_acc": 1.0,
            "unans_acc": 1.0,
            "flipped": [
                {
                    "id": "q0001",
                    "official": 0.0,
                    "score_clean": 1.0,
                    "delta": 1.0,
                    "rules": ["unit_comma_strip"],
                }
            ],
            "excluded": ["q1084"],
            "disputed": ["q1016", "q1017"],
            "overridden": [],
        },
        "unanswerable_strata": {
            "clean_refusal": {"n": 1, "acc": 1.0, "ids": ["q0002"]},
            "zero_chunk_pdf": {"n": 0, "acc": None, "ids": []},
            "timeout_or_error": {"n": 0, "acc": None, "ids": []},
            "answered": {"n": 0, "acc": None, "ids": []},
        },
    }
    md = bm.render_score_table(report)
    # the clean metric prints NEXT TO the official number, never replacing it
    assert "headline: in-scope answerable" in md and "0.5" in md
    assert "score_clean strict" in md and "0.75" in md
    assert "score_clean (shadow, + gold overrides)" in md and "1.0" in md
    assert "excluded: q1084" in md and "disputed: q1016, q1017" in md
    assert "q0001 0.0->1.0" in md
    # the stratified unanswerable bucket (headline = clean_refusal only)
    assert "clean_refusal n=1 acc=1.0" in md
    assert "zero_chunk_pdf n=0" in md
    assert "timeout_or_error n=0" in md


def test_score_header_prints_the_doc_scoped_view_as_its_own_table() -> None:
    report = _clean_report_fixture()
    report["doc_scoped"] = bm.aggregate_scores(
        [r for r in scored_rows_fixture() if r["file_matches_doc_id"] in (True, None)],
        OFFICIAL.eval_acc_and_f1,
    )
    report["doc_scoped_view"] = True
    md = bm.render_score_table(report)
    assert "## doc-scoped" in md
    # the doc-scoped view keeps only rows answered from the question's own doc
    # (q0001 cited another file): 3 of the 4 fixture rows
    assert "doc-scoped" in md
    assert "rows: 3" in md


class FakeDbIndex:
    """A DbIndex-shaped fake: ``file_context`` returns the shared-corpus
    passages (the whole 25-doc DB), so the doc-scoped wrapper is what must
    restrict the retrieval to the question's own document."""

    def __init__(self, passages: list[dict[str, Any]]) -> None:
        self.passages = passages
        self.queries: list[str] = []

    def file_context(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.queries.append(query)
        return [dict(p) for p in self.passages]


def test_filter_doc_scoped_keeps_only_the_gold_document() -> None:
    passages = [{"source": "a.pdf", "text": "x"}, {"source": "b.pdf", "text": "y"}]
    got = bm.filter_doc_scoped(passages, "b.pdf")
    assert got == [{"source": "b.pdf", "text": "y"}]
    # no doc_id: the shared-corpus retrieval is untouched (the default view)
    assert bm.filter_doc_scoped(passages, None) == passages
    assert bm.filter_doc_scoped(passages, "") == passages


async def test_doc_scoped_context_restricts_retrieval_to_the_gold_document() -> None:
    idx = FakeDbIndex(
        [
            {"source": "other1.pdf", "text": "x"},
            {"source": "gold.pdf", "text": "y"},
            {"source": "other2.pdf", "text": "z"},
            {"source": "gold.pdf", "text": "w"},
        ]
    )

    async def base_context(question: str) -> list[dict[str, Any]]:
        return idx.file_context(question)

    doc_state: dict[str, str | None] = {"doc_id": None}
    context = bm.make_doc_scoped_context(base_context, doc_state)
    # before a row is set: the full shared corpus
    assert len(await context("q?")) == 4
    # the run wrapper sets the row's doc_id just before each lane call
    doc_state["doc_id"] = "gold.pdf"
    got = await context("q?")
    assert [p["text"] for p in got] == ["y", "w"]
    assert idx.queries == ["q?", "q?"]  # the same retrieval, filtered after


# --- ticket 290: the wholedoc narration fields on the bench rows ---------------
@pytest.fixture()
def real_doc_narration(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bench replays ``voice_pipeline.doc_narration.schedule`` (imported
    lazily inside ``record_from_result``). That module is stdlib-only, so these
    tests load the REAL module from the pipeline source tree - the bench and
    the live Narrator must agree on the same pure schedule."""
    parent = types.ModuleType("voice_pipeline")
    path = (
        Path(__file__).resolve().parents[1]
        / "pipeline"
        / "src"
        / "voice_pipeline"
        / "doc_narration.py"
    )
    spec = importlib.util.spec_from_file_location("voice_pipeline.doc_narration", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    parent.doc_narration = mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "voice_pipeline", parent)
    monkeypatch.setitem(sys.modules, "voice_pipeline.doc_narration", mod)


def _lane_result(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "status": "accepted",
        "spoken": "As per PH_x.pdf: 10.",
        "file": "PH_x.pdf",
        "quotes": [],
        "cited_pages": [],
        "quote_files": [],
        "calls": 1,
        "fallback": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def test_record_from_result_wholedoc_carries_the_narration_fields(real_doc_narration) -> None:
    row = {"id": "q0000", "doc_id": "PH_x.pdf", "split": "dev", "question": "q?"}
    # a slow turn whose retrieval resolved at 0.3 s and whose L1B check fired
    # at 2.0 s: line 1 at 1.2 s, the compute event as line 2; the "file" event
    # is recorded but never a line
    rec = bm.record_from_result(
        row,
        _lane_result(narration_events=[(0.3, "file", {"file": "PH_x.pdf"}), (2.0, "compute", {})]),
        3.0,
        "wholedoc",
    )
    assert rec["seconds"] == 3.0  # the measured turn time stays
    assert rec["t_answer_s"] == 3.0
    assert rec["narration_lines"] == ["check", "compute"]
    assert rec["t_first_audio_s"] == 1.2
    # a fast turn: nothing narrates, the first audio IS the answer
    fast = bm.record_from_result(row, _lane_result(), 0.9, "wholedoc")
    assert fast["narration_lines"] == []
    assert fast["t_first_audio_s"] == fast["t_answer_s"] == 0.9
    # a step event after the answer arrived is dropped
    late = bm.record_from_result(
        row, _lane_result(narration_events=[(2.5, "verify", {})]), 2.0, "wholedoc"
    )
    assert late["narration_lines"] == ["check"]
    assert late["t_first_audio_s"] == 1.2


def test_record_from_result_other_lanes_have_no_narration_fields(real_doc_narration) -> None:
    row = {"id": "q0000", "doc_id": "PH_x.pdf", "split": "dev", "question": "q?"}
    for lane in ("faithful", "bare", "oracle-pages"):
        rec = bm.record_from_result(row, _lane_result(), 3.0, lane)
        assert "t_answer_s" not in rec
        assert "t_first_audio_s" not in rec
        assert "narration_lines" not in rec


def test_pct_is_linear_interpolation() -> None:
    assert bm._pct([5.0], 50) == 5.0
    assert bm._pct([1.0, 2.0, 3.0, 4.0], 50) == 2.5
    assert bm._pct([1.0, 2.0, 3.0, 4.0], 95) == 3.85
    assert bm._pct([1.0, 10.0], 50) == 5.5
    assert bm._pct([1.0, 10.0], 0) == 1.0
    assert bm._pct([1.0, 10.0], 100) == 10.0


def test_latency_summary_reports_p50_p95_and_the_narrated_share() -> None:
    rows = [
        {"t_answer_s": 1.0, "t_first_audio_s": 1.0, "narration_lines": []},
        {"t_answer_s": 2.0, "t_first_audio_s": 1.2, "narration_lines": ["check"]},
        {"t_answer_s": 3.0, "t_first_audio_s": 1.4, "narration_lines": ["check", "compute"]},
        {"t_answer_s": 4.0, "t_first_audio_s": 2.0, "narration_lines": ["check"]},
    ]
    s = bm.latency_summary(rows)
    assert s["n"] == 4
    assert s["t_answer_s"] == {"p50": 2.5, "p95": 3.85}
    assert s["t_first_audio_s"] == {"p50": 1.3, "p95": 1.91}
    assert s["n_narrated"] == 3  # the rows whose narration_lines is non-empty
    # rows without the fields (other lanes / runs that predate the ticket): {}
    assert bm.latency_summary([{"t_answer_s": None, "t_first_audio_s": None}]) == {}
    assert bm.latency_summary([{"id": "q0000"}]) == {}


def test_join_run_with_questions_carries_the_narration_fields() -> None:
    questions = [{"id": "q0000", "doc_id": "d.pdf", "split": "dev", "question": "q0?"}]
    joined = bm.join_run_with_questions(
        [
            {
                "id": "q0000",
                "status": "accepted",
                "spoken": "x",
                "question": "q0?",
                "lane_mode": "wholedoc",
                "t_answer_s": 3.4,
                "t_first_audio_s": 1.2,
                "narration_lines": ["check", "compute"],
            }
        ],
        questions,
    )
    assert joined[0]["t_answer_s"] == 3.4
    assert joined[0]["t_first_audio_s"] == 1.2
    assert joined[0]["narration_lines"] == ["check", "compute"]
    # older rows / other lanes: the fields are present as None, not missing
    joined2 = bm.join_run_with_questions(
        [
            {
                "id": "q0000",
                "status": "none",
                "spoken": None,
                "question": "q0?",
                "lane_mode": "faithful",
            }
        ],
        questions,
    )
    assert joined2[0]["t_answer_s"] is None
    assert joined2[0]["t_first_audio_s"] is None
    assert joined2[0]["narration_lines"] is None


def test_score_table_prints_the_narration_latency_line() -> None:
    report = _clean_report_fixture()
    report["latency"] = {
        "n": 40,
        "t_answer_s": {"p50": 2.5, "p95": 5.8},
        "t_first_audio_s": {"p50": 1.2, "p95": 1.2},
        "n_narrated": 37,
    }
    md = bm.render_score_table(report)
    lines = [line for line in md.splitlines() if line.startswith("latency (wholedoc narration):")]
    assert len(lines) == 1
    assert "t_answer_s p50 2.5s p95 5.8s" in lines[0]
    assert "t_first_audio_s (first narration line or the answer) p50 1.2s p95 1.2s" in lines[0]
    assert "rows that would narrate 37/40" in lines[0]
    # other lanes / runs that predate the ticket: no latency line at all
    other = bm.render_score_table(_clean_report_fixture())
    assert not [line for line in other.splitlines() if line.startswith("latency")]
