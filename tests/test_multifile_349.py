"""Ticket 349: multi-file answers on v2 - the retrieval side and the bench units.

Offline only: the index primitives run against a REAL ``ingest`` of a tiny
three-file corpus (genuine DB and FTS5, no relay), and the bench runner's
ticket-349 units (the arm naming, the per-arm dev metrics, the judge content
for the dev set's gold shape and its decoys) are tested directly. No sealed
set is read here (the dev set's gold is the unsealed one).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag.dbindex import DbIndex
from voice_agent.rag.ingest import ingest

REPO = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "bench_baselines_349_test", REPO / "scripts" / "bench_baselines.py"
)
assert _SPEC and _SPEC.loader
bb = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_baselines_349_test"] = bb
_SPEC.loader.exec_module(bb)

# --- the fixture corpus (three small text files, facts in separate files) -------
ALPHA = (
    "Alphacorp revenue was 24.5 million dollars in fiscal 2024. "
    "Alphacorp headcount reached 121 people by year end.\n"
)
BETA = (
    "Betacorp revenue grew to 95.1 million dollars in fiscal 2024. "
    "Betacorp opened a new plant in March.\n"
)
GAMMA = (
    "GammaSoft launch campaign budget was 25 million dollars. "
    "GammaSoft shipped version two in June.\n"
)


@pytest.fixture(scope="module")
def mf_corpus(tmp_path_factory: pytest.TempPathFactory) -> dict:
    src = tmp_path_factory.mktemp("mf349_src")
    db = tmp_path_factory.mktemp("mf349_db") / "mf.db"
    (src / "alphacorp.txt").write_text(ALPHA, encoding="utf-8")
    (src / "betacorp.txt").write_text(BETA, encoding="utf-8")
    (src / "gammasoft.txt").write_text(GAMMA, encoding="utf-8")
    ingest(src, db)
    return {"src": src, "db": db}


@pytest.fixture()
def mf_index(mf_corpus: dict):
    idx = DbIndex(mf_corpus["db"], raw_root=mf_corpus["src"])
    yield idx
    idx.close()


# --- DbIndex.multifile_context (arm A's retrieval primitive) --------------------


class TestMultifileContext:
    def test_best_file_per_segment_plus_overall_top(self, mf_index: DbIndex) -> None:
        query = "Compare Alphacorp and Betacorp revenue"
        segs = ["Alphacorp revenue", "Betacorp revenue"]
        passages = mf_index.multifile_context(query, segments=segs)
        sources = [p["source"] for p in passages]
        # de-duplicated files, the overall top file first
        assert len(sources) == len(set(sources))
        top = mf_index.doc_context(query)
        assert top
        assert sources[0] == top[0]["source"]
        for s in segs:
            seg_top = mf_index.doc_context(s)
            if seg_top:
                assert seg_top[0]["source"] in sources, s

    def test_char_cap_drops_lower_priority_files(self, mf_index: DbIndex) -> None:
        query = "Compare Alphacorp and Betacorp revenue"
        segs = ["Alphacorp revenue", "Betacorp revenue"]
        full = mf_index.multifile_context(query, segments=segs)
        full_sources = [p["source"] for p in full]
        assert len(full_sources) >= 2
        # a cap under the combined size keeps the higher-priority file only
        first_size = sum(len(p["text"]) for p in full if p["source"] == full_sources[0])
        capped = mf_index.multifile_context(query, segments=segs, whole_max_chars=first_size + 5)
        assert [p["source"] for p in capped] == [full_sources[0]]

    def test_no_segments_is_the_overall_top_file(self, mf_index: DbIndex) -> None:
        query = "Alphacorp headcount"
        passages = mf_index.multifile_context(query, segments=[])
        sources = {p["source"] for p in passages}
        top = mf_index.doc_context(query)
        assert top
        assert sources == {top[0]["source"]}

    def test_empty_query(self, mf_index: DbIndex) -> None:
        assert mf_index.multifile_context("", segments=["Alphacorp revenue"]) == []


# --- DbIndex.file_window (arm B's read_file tool) -------------------------------


class TestFileWindow:
    def test_whole_small_file(self, mf_index: DbIndex) -> None:
        passages = mf_index.file_window("alphacorp.txt", "revenue")
        assert len(passages) == 1
        assert passages[0]["source"] == "alphacorp.txt"
        assert "24.5 million dollars" in passages[0]["text"]
        assert "121 people" in passages[0]["text"]

    def test_unknown_file_is_empty(self, mf_index: DbIndex) -> None:
        assert mf_index.file_window("missing.txt", "revenue") == []

    def test_empty_rel_key_is_empty(self, mf_index: DbIndex) -> None:
        assert mf_index.file_window("", "revenue") == []

    def test_query_terms_drive_the_window(self, mf_index: DbIndex) -> None:
        # both passages of a file that holds the fact (small file: the whole text)
        passages = mf_index.file_window("gammasoft.txt", "budget campaign")
        assert passages
        assert "25 million dollars" in passages[0]["text"]


# --- the bench's ticket-349 units ------------------------------------------------


class TestArmName:
    def test_matrix(self) -> None:
        assert bb.arm_name(False, False) == "baseline"
        assert bb.arm_name(True, False) == "armA"
        assert bb.arm_name(False, True) == "armB"
        assert bb.arm_name(True, True) == "armB"  # the loop wins when both are on


def _dev_run_row(
    rid: str, kind: str, status: str, seconds: float = 10.0, tokens: int = 100, sources=None
) -> dict[str, Any]:
    return {
        "id": rid,
        "kind": kind,
        "status": status,
        "spoken": f"spoken {rid}" if status == "accepted" else None,
        "seconds": seconds,
        "tokens_in": tokens,
        "tokens_out": 10,
        "calls": 1,
        "file": (sources or [f"{rid}.txt"])[0],
        "sources": sources or [f"{rid}.txt"],
    }


def _dev_judge(rid: str, verdict: str) -> dict[str, Any]:
    return {"id": rid, "verdict": verdict, "reason": "r", "kind": "two_file"}


class TestMfdevMetrics:
    def test_counts(self) -> None:
        run_rows = []
        judge = {}
        # 16 answerable: 8 right, 2 wrong, 6 abstain
        for i in range(8):
            run_rows.append(_dev_run_row(f"r{i:02d}", "two_file", "accepted"))
            judge[f"r{i:02d}"] = _dev_judge(f"r{i:02d}", "right")
        for i in range(8, 10):
            run_rows.append(_dev_run_row(f"r{i:02d}", "multi_hop", "accepted"))
            judge[f"r{i:02d}"] = _dev_judge(f"r{i:02d}", "wrong")
        for i in range(10, 16):
            run_rows.append(_dev_run_row(f"r{i:02d}", "two_file", "none"))
            judge[f"r{i:02d}"] = _dev_judge(f"r{i:02d}", "abstain")
        # 2 decoys: 1 refused (right), 1 answered (wrong)
        run_rows.append(_dev_run_row("d01", "decoy", "none"))
        judge["d01"] = _dev_judge("d01", "right")
        run_rows.append(_dev_run_row("d02", "decoy", "accepted"))
        judge["d02"] = _dev_judge("d02", "wrong")
        m = bb.mfdev_arm_metrics(run_rows, judge)
        assert m["answerable_right"] == 8
        assert m["answerable_total"] == 16
        assert m["decoys_refused"] == 1
        assert m["decoys_total"] == 2
        assert m["wrong_answers"] == 2
        assert m["wrong_ids"] == ["r08", "r09"]
        assert m["decoy_wrong_ids"] == ["d02"]
        assert m["statuses"] == {"accepted": 11, "none": 7}
        assert m["tokens_in"] == 18 * 100
        assert m["seconds_p50"] == 10.0
        assert m["seconds_max"] == 10.0

    def test_unjudged_rows_are_not_wrongs(self) -> None:
        run_rows = [_dev_run_row("r00", "two_file", "none")]
        m = bb.mfdev_arm_metrics(run_rows, {})
        assert m["answerable_right"] == 0
        assert m["wrong_answers"] == 0
        assert m["unjudged_ids"] == ["r00"]


class TestJudgeContent:
    def test_decoy_rule_and_dev_gold_shape(self) -> None:
        row = {
            "question": "What was the combined budget of A and B?",
            "kind": "decoy",
            "gold_answer": "Cannot be answered: only A has a stated budget.",
            "accepted": ["not stated"],
            "notes": "B's budget is absent.",
        }
        content = bb.judge_user_content(row, "33 million dollars")
        assert "CANNOT be answered" in content
        assert "Gold answer: Cannot be answered: only A has a stated budget." in content
        assert "Accepted alternative answers: not stated" in content

    def test_answerable_dev_row_uses_accepted_field(self) -> None:
        row = {
            "question": "Which climbed higher?",
            "kind": "two_file",
            "gold_answer": "Alligator (number 6)",
            "accepted": ["Alligator"],
            "notes": "",
        }
        content = bb.judge_user_content(row, "Alligator, number 6")
        assert "Gold answer: Alligator (number 6)" in content
        assert "Accepted alternative answers: Alligator" in content
        assert "CANNOT be answered" not in content

    def test_default_verdict_decoy(self) -> None:
        row = {"kind": "decoy"}
        verdict, _ = bb.default_verdict(row, "none")
        assert verdict == "right"
        row2 = {"kind": "two_file"}
        verdict2, _ = bb.default_verdict(row2, "none")
        assert verdict2 == "abstain"
        # rep40's stratum shape still works
        row3 = {"stratum": "unanswerable"}
        assert bb.default_verdict(row3, "none")[0] == "right"


class TestJudgeUnanswerable:
    def test_markers(self) -> None:
        assert bb._judge_unanswerable({"kind": "decoy"}) is True
        assert bb._judge_unanswerable({"stratum": "unanswerable"}) is True
        assert bb._judge_unanswerable({"kind": "two_file"}) is False
        assert bb._judge_unanswerable({"stratum": "office"}) is False
