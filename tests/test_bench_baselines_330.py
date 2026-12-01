"""Ticket 330: tests for scripts/bench_baselines.py — all offline, fakes only.

Covered (per the ticket): the sha256 seal (a mismatch REFUSES), the metrics
arithmetic on fixed examples (WAR, Utility, the paired McNemar counts, the
Wilson 95% interval), the judge's JSON parser, the mechanical check's numeric
1% tolerance, and the bench_mmlongdoc --questions flag (an explicit file is
optional; the DEFAULT path is unchanged). The fake-lane side (per-row relay
usage attribution) and the fake judge (the default no-relay verdict rule over
a synthetic sealed set, no relay call) are exercised directly; the real lane
wiring itself is the bench's (its own test suite covers it).
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "bench_baselines_330_test", REPO / "scripts" / "bench_baselines.py"
)
assert _SPEC and _SPEC.loader
bb = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_baselines_330_test"] = bb
_SPEC.loader.exec_module(bb)

_BM_SPEC = importlib.util.spec_from_file_location(
    "bench_mmlongdoc_330_test", REPO / "scripts" / "bench_mmlongdoc.py"
)
assert _BM_SPEC and _BM_SPEC.loader
bm = importlib.util.module_from_spec(_BM_SPEC)
sys.modules["bench_mmlongdoc_330_test"] = bm
_BM_SPEC.loader.exec_module(bm)


# --- the seal (item: the runner must verify both hashes first and refuse) ----------
def _write_sealed(tmp_path: Path, name: str, content: str) -> tuple[Path, Path]:
    jsonl = tmp_path / name
    jsonl.write_text(content, encoding="utf-8")
    sha = tmp_path / (name + ".sha256")
    sha.write_text(hashlib.sha256(content.encode("utf-8")).hexdigest() + "  " + name + "\n")
    return jsonl, sha


def test_seal_verified_and_mismatch_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    content = '{"id": "a", "stratum": "office", "question": "q?", "gold": "1"}\n'
    jsonl, sha = _write_sealed(tmp_path, "set.jsonl", content)
    monkeypatch.setattr(bb, "SEAL_SPECS", {"rep40": (jsonl, sha)})
    assert bb.verify_sealed("rep40") == jsonl
    # one byte changed: the runner must refuse
    jsonl.write_text(content + "x", encoding="utf-8")
    with pytest.raises(bb.SealMismatchError, match="refusing to run"):
        bb.verify_sealed("rep40")
    assert issubclass(bb.SealMismatchError, RuntimeError)


def test_seal_missing_sidecar_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    jsonl = tmp_path / "set.jsonl"
    jsonl.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(bb, "SEAL_SPECS", {"rep40": (jsonl, tmp_path / "nope.sha256")})
    with pytest.raises(RuntimeError, match="seal record not found"):
        bb.verify_sealed("rep40")


# --- the fixed metrics example (rep40: 7 answerable + 3 unanswerable) ----------------
def _rep40_fixture() -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    sealed, run, jud = [], [], {}
    # verdicts: 5 right, 1 wrong, 1 abstain (answerable); 1 answered-wrong,
    # 1 honest refusal, 1 right (unanswerable)
    verdicts = ["right"] * 5 + ["wrong", "abstain"] + ["wrong", "abstain", "right"]
    for i in range(10):
        rid = f"r{i:02d}"
        stratum = "office" if i < 7 else "unanswerable"
        sealed.append({"id": rid, "stratum": stratum, "gold": "8.3", "gold_alt": None})
        run.append(
            {
                "id": rid,
                "status": "accepted",
                "spoken": "the ratio is 8.3",
                "calls": 1 + (i % 2),
                "seconds": 10.0 + i,
                "tokens_in": 100,
                "tokens_out": 10,
            }
        )
        jud[rid] = {"verdict": verdicts[i], "reason": "x", "source": "relay"}
    return sealed, run, jud


def test_rep40_metrics_fixed_example():
    sealed, run, jud = _rep40_fixture()
    m = bb.rep40_metrics(sealed, run, jud, "legacy", "b" * 64)
    assert m["n_rows"] == 10 and m["n_answerable"] == 7 and m["n_unanswerable"] == 3
    assert m["answered_right"] == 5 and m["answered_wrong"] == 1
    assert m["abstained_on_answerable"] == 1
    # unanswerable: the refusal (abstain) and the 'right' are handled right; the
    # answered 'wrong' is not
    assert m["unans_handled_right"] == 2 and m["unans_answered_wrong"] == 1
    # WAR = (wrong answers + answered unanswerable) / rows = (1 + 1) / 10
    assert m["WAR"] == 0.2
    assert m["AnsAcc"] == round(5 / 7, 4)
    assert m["Utility_pts"] == round(100.0 * (5 / 7 - 1.5 * 0.2), 2)  # 41.43
    assert m["accuracy_all"] == 0.7  # 5 right + refusal + unans-right
    assert m["accuracy_all_wilson95"][0] < 0.7 < m["accuracy_all_wilson95"][1]
    # the mechanical check is answerable rows only; every spoken has "8.3"
    assert m["mechanical_pass"] == 7 and m["mechanical_rows"] == 7
    # judge/mechanical: r05 is judged 'wrong' but the mechanical check passes
    assert m["judge_mechanical_disagreements"] == [
        {"id": "r05", "judge": "wrong", "mechanical": True, "matched_on": "8.3"}
    ]
    assert m["mean_calls"] == 1.5 and m["mean_seconds"] == 14.5
    assert m["tokens_in"] == 1000 and m["tokens_out"] == 100
    correct = [r["correct"] for r in m["rows"]]
    assert correct == [True] * 5 + [False, False, False, True, True]
    # the paired outcome is what McNemar consumes (no discordant rows: b = c = 0)
    mc = bb.mcnemar(list(zip(correct, correct, strict=True)))
    assert (mc["b"], mc["c"]) == (0, 0)


def test_rep40_metrics_refuses_incomplete_input():
    sealed, run, jud = _rep40_fixture()
    with pytest.raises(RuntimeError, match="run rows missing"):
        bb.rep40_metrics(sealed, run[:9], jud, "legacy", "b" * 64)
    jud.pop("r00")
    with pytest.raises(RuntimeError, match="judge row missing"):
        bb.rep40_metrics(sealed, run, jud, "legacy", "b" * 64)
    jud["r00"] = {"verdict": "maybe", "reason": "x", "source": "relay"}
    with pytest.raises(RuntimeError, match="bad judge verdict"):
        bb.rep40_metrics(sealed, run, jud, "legacy", "b" * 64)


# --- the fixed metrics example (disjoint60: official vs score_clean) -----------------
def test_disjoint_metrics_fixed_example():
    # 6 rows: 4 in-scope answerable (official 1, 1, 0, 0), 1 unanswerable
    # handled right (official 1), 1 out-of-scope vision (not answered).
    # row 4 is the score_clean divergence: official 0, clean 1 (the fixed gold).
    score_rows = [
        {
            "id": "q1",
            "doc_id": "d1.pdf",
            "status": "accepted",
            "spoken": "yes",
            "extracted": "1",
            "gold": "1",
            "unanswerable": False,
            "out_of_scope_vision": False,
            "score": 1.0,
            "score_clean": 1.0,
        },
        {
            "id": "q2",
            "doc_id": "d2.pdf",
            "status": "accepted",
            "spoken": "no",
            "extracted": "2",
            "gold": "2",
            "unanswerable": False,
            "out_of_scope_vision": False,
            "score": 1.0,
            "score_clean": None,
        },  # excluded by the clean rules
        {
            "id": "q3",
            "doc_id": "d3.pdf",
            "status": "accepted",
            "spoken": "no",
            "extracted": "9",
            "gold": "3",
            "unanswerable": False,
            "out_of_scope_vision": False,
            "score": 0.0,
            "score_clean": 0.0,
        },
        {
            "id": "q4",
            "doc_id": "d4.pdf",
            "status": "accepted",
            "spoken": "no",
            "extracted": "4",
            "gold": "4",
            "unanswerable": False,
            "out_of_scope_vision": False,
            "score": 0.0,
            "score_clean": 1.0,
        },  # the official/clean divergence
        {
            "id": "q5",
            "doc_id": "d5.pdf",
            "status": "accepted",
            "spoken": "not in the docs",
            "extracted": "Not answerable",
            "gold": "Not answerable",
            "unanswerable": True,
            "out_of_scope_vision": False,
            "score": 1.0,
            "score_clean": 1.0,
        },
        {
            "id": "q6",
            "doc_id": "d6.pdf",
            "status": "none",
            "spoken": None,
            "extracted": None,
            "gold": "6",
            "unanswerable": False,
            "out_of_scope_vision": True,
            "score": 0.0,
            "score_clean": None,
        },
    ]
    run_rows = [
        {"id": f"q{i}", "calls": i, "seconds": float(i), "tokens_in": 10 * i, "tokens_out": i}
        for i in range(1, 7)
    ]
    m = bb.disjoint_metrics(score_rows, run_rows, "legacy", "b" * 64)
    assert m["n_rows"] == 6 and m["n_in_scope"] == 5
    assert m["n_answerable"] == 4 and m["n_unanswerable"] == 1
    assert m["n_out_of_scope_vision"] == 1
    assert m["answered"] == 5  # the vision row was not answered
    assert m["answered_right"] == 2 and m["answered_wrong"] == 2
    assert m["abstained_on_answerable"] == 0
    assert m["unans_handled_right"] == 1 and m["unans_answered_wrong"] == 0
    # official: WAR = 2 wrong / 6 rows; AnsAcc = 2 / 4
    assert m["WAR"] == round(2 / 6, 4)
    assert m["AnsAcc"] == 0.5
    assert m["Utility_pts"] == round(100.0 * (0.5 - 1.5 * 2 / 6), 2)  # 0.0
    # clean: the excluded row is not right, the fixed gold IS right, one clean wrong
    assert m["AnsAcc_clean"] == 0.5  # q1 + q4 (the divergence)
    assert m["WAR_clean"] == round(1 / 6, 4)
    assert m["Utility_clean_pts"] == round(100.0 * (0.5 - 1.5 / 6), 2)  # 25.0
    assert m["Utility_clean_pts"] > m["Utility_pts"]  # the fixed gold helps
    assert m["mean_calls"] == 3.5 and m["mean_seconds"] == 3.5
    assert m["tokens_in"] == 210 and m["tokens_out"] == 21
    correct = [r["correct"] for r in m["rows"]]
    assert correct == [True, True, False, False, True, False]


def test_disjoint_metrics_refuses_missing_run_row():
    score_rows = [
        {
            "id": "q1",
            "status": "accepted",
            "spoken": "x",
            "unanswerable": False,
            "out_of_scope_vision": False,
            "score": 1.0,
            "score_clean": 1.0,
        }
    ]
    with pytest.raises(RuntimeError, match="has no run row"):
        bb.disjoint_metrics(score_rows, [], "legacy", "b" * 64)


# --- McNemar + Wilson on fixed values --------------------------------------------------
def test_mcnemar_counts_and_p():
    pairs = [(True, False)] * 2 + [(False, True)] * 1 + [(True, True)] * 6 + [(False, False)] * 1
    mc = bb.mcnemar(pairs)
    assert (mc["b"], mc["c"]) == (2, 1)
    assert bb.mcnemar_p(0, 0) == 1.0  # no discordant rows: no difference
    assert bb.mcnemar_p(2, 2) == 1.0  # symmetric table
    assert bb.mcnemar_p(3, 4) == 1.0
    assert bb.mcnemar_p(0, 1) == 1.0
    # exact two-sided: P(X<=0) + P(X>=6) = 2/64
    assert abs(bb.mcnemar_p(0, 6) - 0.0312) < 1e-4


def test_wilson_interval_fixed():
    lo, hi = bb.wilson_interval(0, 10)
    assert lo == 0.0 and abs(hi - 0.2775) < 1e-3
    assert bb.wilson_interval(0, 0) == (0.0, 0.0)
    lo, hi = bb.wilson_interval(5, 10)
    assert lo < 0.5 < hi
    lo, hi = bb.wilson_interval(10, 10)
    assert lo > 0.7 and hi == 1.0


# --- the judge's JSON parser -----------------------------------------------------------
def test_parse_judge_reply_variants():
    assert bb.parse_judge_reply('{"verdict": "right", "reason": "matches"}') == (
        "right",
        "matches",
    )
    # fenced JSON and case-insensitive verdict
    v, r = bb.parse_judge_reply('```json\n{"verdict": "WRONG", "reason": "nope"}\n```')
    assert (v, r) == ("wrong", "nope")
    # JSON embedded in prose
    v, r = bb.parse_judge_reply('sure: {"verdict": "abstain", "reason": "no text"} thanks')
    assert v == "abstain"
    for bad in ("not json at all", '{"verdict": "maybe"}', '{"reason": "x"}', None, ""):
        with pytest.raises(ValueError):
            bb.parse_judge_reply(bad)


def test_default_verdict_rule():
    v, reason = bb.default_verdict({"stratum": "unanswerable"}, "timeout")
    assert v == "right" and "honest refusal" in reason
    assert bb.default_verdict({"stratum": "office"}, "error")[0] == "abstain"


def test_judge_user_content_carries_the_grader_inputs():
    row = {
        "id": "x",
        "stratum": "office",
        "question": "What is the ratio?",
        "gold": "8.3",
        "gold_alt": ["8.30"],
        "notes": "accept 8.3 and 8.30; hyphen either style",
    }
    c = bb.judge_user_content(row, "the ratio is 8.3 to one")
    for piece in (
        "What is the ratio?",
        "8.3",
        "8.30",
        "accept 8.3 and 8.30",
        "the ratio is 8.3 to one",
        "not in the documents",  # the unanswerable rule is always in the prompt
    ):
        assert piece in c


# --- the mechanical check (1% numeric tolerance, normalised containment) ---------------
def test_mechanical_check_numeric_tolerance():
    # exact and within 1% of the larger magnitude
    ok, on = bb.mechanical_check("8.3", None, "the ratio is 8.3 to one")
    assert ok and on == "8.3"
    assert bb.mechanical_check("8.3", None, "about 8.30, roughly")[0] is True
    ok, on = bb.mechanical_check("8.3", None, "it is 8.32")  # 0.24% off
    assert ok and on == "8.3"
    assert bb.mechanical_check("8.3", None, "it is 8.4")[0] is False  # 1.2% off
    # the 1% boundary, computed against the LARGER magnitude: 100 vs 101.01 ok
    assert bb.numbers_close(100.0, 101.0) is True
    assert bb.numbers_close(100.0, 101.02) is False
    # percentages and comma thousands
    ok, on = bb.mechanical_check("21%", None, "the share was 21%")
    assert ok and on == "21%"
    assert bb.mechanical_check("21%", None, "it was 20.9 percent")[0] is True
    # the gold_alt is only matched when the gold itself does not match
    ok, on = bb.mechanical_check("8.4", ["8.30"], "that is 8.30")
    assert ok and on == "8.30"
    # a non-numeric gold is normalised containment ('co-author' ~ 'co author')
    ok, on = bb.mechanical_check("co-author", None, "the co author is listed")
    assert ok and on == "co-author"
    # nothing spoken, no match
    assert bb.mechanical_check("8.3", None, "") == (False, None)
    assert bb.mechanical_check("8.3", None, "eight point three") == (False, None)


# --- the fake lane: per-row relay usage attribution ------------------------------------
class _FakeInner:
    """A transport whose post() reports usage, like the relay's response."""

    def __init__(self) -> None:
        self.n = 0

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.n += 1
        return {"usage": {"prompt_tokens": 7, "completion_tokens": 3}, "choices": []}


def test_usage_transport_and_row_ask_attribute_tokens():
    usage = bb.UsageTransport(_FakeInner())
    p0, c0 = usage.snapshot()
    assert (p0, c0) == (0, 0)
    usage.post({})
    usage.post({})
    assert usage.calls == 2
    assert usage.snapshot() == (14, 6)

    async def base_ask(question: str, row: Any) -> SimpleNamespace:
        usage.post({})  # one relay call per question
        return SimpleNamespace()

    ask = bb.make_row_ask(base_ask, usage)
    res = asyncio.run(ask("q?", {}))
    assert res.tokens_in == 7 and res.tokens_out == 3  # the row's own call only
    assert usage.snapshot() == (21, 9)


# --- the fake judge: cmd_judge with no spoken rows (no relay call at all) --------------
def _sealed_rep40(tmp_path: Path) -> tuple[Path, Path]:
    rows: list[dict[str, Any]] = []
    for i in range(10):
        rows.append(
            {"id": f"rep-{i + 1:03d}", "stratum": "office", "question": "q?", "gold": "8.3"}
        )
    for i in range(5):
        rows.append(
            {
                "id": f"rep-{i + 11:03d}",
                "stratum": "sheet_math",
                "question": "q?",
                "gold": "12",
            }
        )
    for i in range(5):
        rows.append(
            {
                "id": f"rep-{i + 16:03d}",
                "stratum": "html_md",
                "question": "q?",
                "gold": "x",
            }
        )
    for i in range(6):
        rows.append(
            {
                "id": f"rep-{i + 21:03d}",
                "stratum": "unanswerable",
                "question": "q?",
                "gold": "not in the documents",
            }
        )
    assert len(rows) == 26
    content = "".join(json.dumps(r) + "\n" for r in rows)
    return _write_sealed(tmp_path, "rep40.jsonl", content)


def test_cmd_judge_offline_default_rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    jsonl, sha = _sealed_rep40(tmp_path)
    monkeypatch.setattr(bb, "SEAL_SPECS", {"rep40": (jsonl, sha)})
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(bb, "OUT_DIR", out)
    monkeypatch.setattr(bb, "read_key", lambda: "test-key")  # never used (no spoken rows)
    (out / "run-rep40-legacy.jsonl").write_text(
        json.dumps({"id": "rep-001", "status": "timeout", "spoken": ""})
        + "\n"
        + json.dumps({"id": "rep-021", "status": "error", "spoken": None})
        + "\n",
        encoding="utf-8",
    )
    asyncio.run(bb.cmd_judge("rep40", "legacy", "http://127.0.0.1:1", "model"))
    judge_rows = [
        json.loads(line)
        for line in (out / "judge-rep40-legacy.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_id = {r["id"]: r for r in judge_rows}
    assert set(by_id) == {"rep-001", "rep-021"}
    # answerable row that never spoke: an abstention
    assert by_id["rep-001"]["verdict"] == "abstain"
    assert by_id["rep-001"]["source"] == "default:timeout"
    # unanswerable row that never spoke: an honest refusal, which is right
    assert by_id["rep-021"]["verdict"] == "right"
    assert by_id["rep-021"]["source"] == "default:error"
    # resumable: a second pass adds nothing
    asyncio.run(bb.cmd_judge("rep40", "legacy", "http://127.0.0.1:1", "model"))
    again = (out / "judge-rep40-legacy.jsonl").read_text(encoding="utf-8").splitlines()
    assert len([line for line in again if line.strip()]) == 2


def test_cmd_judge_is_rep40_only():
    with pytest.raises(RuntimeError, match="disjoint60 is official-scored"):
        asyncio.run(bb.cmd_judge("disjoint60", "legacy", "http://127.0.0.1:1", "model"))


# --- item 2a: the --questions flag (default path unchanged) ----------------------------
def test_questions_flag_default_unchanged():
    # the default questions path is the frozen sample's file, exactly as before
    assert bm.DEFAULT_QUESTIONS == REPO / "eval" / "mmlongdoc" / "questions.jsonl"
    # run: --questions is optional and defaults to None (the default path behaviour)
    args = bm.parse_args(["run", "--tag", "t"])
    assert args.questions is None and args.split is None
    args = bm.parse_args(["run", "--tag", "t", "--split", "dev"])
    assert args.questions is None and args.split == "dev"
    args = bm.parse_args(["run", "--tag", "t", "--questions", "eval/mmlongdoc/disjoint60.jsonl"])
    assert args.questions == "eval/mmlongdoc/disjoint60.jsonl"
    # score: same shape
    args = bm.parse_args(["score", "--tag", "t"])
    assert args.questions is None
    args = bm.parse_args(["score", "--tag", "t", "--questions", "eval/x.jsonl"])
    assert args.questions == "eval/x.jsonl"


def test_join_run_with_questions_error_names_the_questions_file():
    run_rows = [{"id": "ghost"}]
    with pytest.raises(RuntimeError, match=str(bm.DEFAULT_QUESTIONS)):
        bm.join_run_with_questions(run_rows, [])
    with pytest.raises(RuntimeError, match="eval/mmlongdoc/disjoint60.jsonl"):
        bm.join_run_with_questions(run_rows, [], Path("eval/mmlongdoc/disjoint60.jsonl"))
    # the join itself: run rows keep their run fields and gain the question fields
    joined = bm.join_run_with_questions(
        [{"id": "a", "spoken": "s", "status": "accepted"}],
        [{"id": "a", "answer": "1", "split": "dev", "doc_id": "d.pdf"}],
    )
    assert len(joined) == 1
    assert joined[0]["id"] == "a"
    assert joined[0]["spoken"] == "s"
    assert joined[0]["status"] == "accepted"
    assert joined[0]["answer"] == "1"
    assert joined[0]["split"] == "dev"
    assert joined[0]["doc_id"] == "d.pdf"
