"""Ticket 368: the rules-only intent parser gating the multi-file path.

Everything here runs OFFLINE (fake model requests, a fake index, the eval
label sets on disk; no relay, no paid calls, no sockets). Pins:

* the contract: ``parse_intent`` returns {kind, entities, needs_calc,
  needs_web, reasons}; kind is one of the eight routing kinds; deterministic;
  rules-only (no model, no network, microsecond latency);
* the regression rows from ticket 380 (gld-041 / gld-083) and the golden
  single-file rows route to the SINGLE-PASS path (false-positive rate 0),
  while the multi-file rows and the whole multifile_dev set route to the
  multi-file path (the gains are kept);
* the flag-on == flag-off proof with a FAKE MODEL that records the context:
  for a single-file question the DOC_MULTIFILE-on path (intent-parser gate on
  both the context builder and the reader mode) sends the model byte-identical
  payloads (system prompt, content, schema, thinking, max_output_tokens) and
  makes byte-identical retrieval calls as the flag-off path — and a genuine
  two-thing question still takes the multi-file prompt + per-segment windows.
"""

from __future__ import annotations

import json
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bench_baselines  # noqa: E402

from voice_pipeline.doc_reader import (  # noqa: E402
    MULTIFILE_PER_FILE_CHARS,
    READER_SCHEMA,
    READER_SYSTEM,
    READER_SYSTEM_MULTIFILE,
    comparison_segments,
    read_documents,
    version_comparison,
)
from voice_pipeline.intent_parser import (  # noqa: E402
    KINDS,
    MULTIFILE_KINDS,
    parse_intent,
    use_multifile,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
GOLDEN = REPO_ROOT / "eval" / "golden" / "questions.jsonl"
DEV = REPO_ROOT / "eval" / "multifile_dev" / "questions.jsonl"
REP40 = REPO_ROOT / "eval" / "me4_rep40.jsonl"

#: The golden strata the ticket 368 label mapping calls single-file.
SINGLE_FILE_STRATA = {
    "single_fact",
    "table_lookup",
    "aggregate",
    "ocr_scan",
    "chart_or_figure",
    "user_style",
    "decoy",
}

GLD_041 = (
    "In the paper on multi-user voice agent benchmarks, what tool-augmented "
    "joint task success did Gemini 3.8 Live get?"
)
GLD_083 = "Across the logged days at the Kestrel buoy, what was the average water temperature?"
GLD_005 = (
    "How many years before Pairpoint went out of business in New Bedford did "
    "Tiffany get the patent for her process?"
)

FILE_NAMES = [
    "papers/cs-CL/arxiv_2611.34920v1.pdf",
    "extra/sheets/kestrel_sensor_readings.csv",
    "notes/Pairpoint.txt",
    "notes/Tiffany_patent.txt",
    "notes/New_Bedford.txt",
]


def _load(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _row_question(row: dict[str, Any]) -> str:
    turns = row.get("turns")
    if turns:
        return "\n".join(str(t) for t in turns)
    return str(row["question"])


# --- the fakes (fake model + fake index; the 349 pattern) -----------------------


class _FakeRequest:
    """A fake JsonRequest: one scripted raw-JSON reply; every payload
    (system, content, schema, thinking, max_output_tokens) recorded."""

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.payloads: list[dict[str, Any]] = []

    async def __call__(
        self,
        system: str,
        content: str,
        schema: Any = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        self.payloads.append(
            {
                "system": system,
                "content": content,
                "schema": schema,
                "thinking": thinking,
                "max_output_tokens": max_output_tokens,
            }
        )
        return self.reply


class _FakeIndex:
    """Records every retrieval call (method, query, kwargs); serves one scripted
    passage list (the ``passages_with_meta`` input shape)."""

    def __init__(self, passages: list[dict[str, Any]]) -> None:
        self.passages = passages
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def doc_context(self, query: str) -> list[dict[str, Any]]:
        self.calls.append(("doc_context", query, {}))
        return [dict(p) for p in self.passages]

    def doc_window_context(
        self, query: str, *, per_file_max_chars: int | None = None
    ) -> list[dict[str, Any]]:
        self.calls.append(
            ("doc_window_context", query, {"per_file_max_chars": per_file_max_chars})
        )
        return [dict(p) for p in self.passages]


def _ctx_off(index: _FakeIndex):
    """The flag-off context (multifile=False; the pre-368 behaviour)."""
    return bench_baselines.wholedoc_context_fn(index, query_max_chars=2000, multifile=False)


def _ctx_on(index: _FakeIndex):
    """The flag-on context with the ticket 368 gate (the intent parser decides
    per question - exactly the wiring ci_gate / bench / agent_server now use)."""
    return bench_baselines.wholedoc_context_fn(
        index,
        query_max_chars=2000,
        gate=lambda q: bool(use_multifile(q, FILE_NAMES)),
    )


def _answer_reply(answer: str, file_: str, quote: str) -> str:
    return json.dumps(
        {"status": "answer", "answer": answer, "file": file_, "quote": quote, "pages": [1]}
    )


# --- contract -------------------------------------------------------------------


class TestContract:
    def test_keys_and_kinds(self) -> None:
        out = parse_intent("What was the total on the Harbour Cafe receipt?")
        assert set(out) == {"kind", "entities", "needs_calc", "needs_web", "reasons"}
        assert out["kind"] in KINDS
        assert isinstance(out["entities"], list)
        assert isinstance(out["needs_calc"], bool)
        assert isinstance(out["needs_web"], bool)
        assert out["reasons"]

    def test_deterministic(self) -> None:
        q = GLD_041
        assert parse_intent(q) == parse_intent(q)
        assert use_multifile(q) == use_multifile(q)

    def test_no_network(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # rules only: the parser must not touch a socket (no model, no lookup)
        def _boom(*_a: Any, **_k: Any) -> None:
            raise AssertionError("the intent parser touched the network")

        monkeypatch.setattr(socket, "socket", _boom)
        parse_intent(GLD_005)
        use_multifile(GLD_005, FILE_NAMES)

    def test_latency_is_microseconds(self) -> None:
        rows = _load(GOLDEN)
        questions = [_row_question(r) for r in rows]
        t0 = time.perf_counter()
        for q in questions:
            parse_intent(q)
            use_multifile(q)
        assert time.perf_counter() - t0 < 0.2  # 186 questions, rules only

    def test_empty_is_chitchat(self) -> None:
        for q in ("", "   ", "um"):
            out = parse_intent(q)
            assert out["kind"] == "chitchat"
            assert use_multifile(q) is False


# --- the routing decisions (label sets) ------------------------------------------


class TestRegressionRows:
    """The two ticket-380 regressions must route single-file; the kept gains
    must route multi-file."""

    @pytest.mark.parametrize(
        ("question", "expected_kind"),
        [
            (GLD_041, "single_fact"),  # one wh, no freshness: a plain document lookup
            (GLD_083, "aggregate"),  # a mean over the logged days of ONE sheet
        ],
    )
    def test_regression_rows_are_single_file(self, question: str, expected_kind: str) -> None:
        out = parse_intent(question)
        assert out["kind"] == expected_kind
        assert out["kind"] not in MULTIFILE_KINDS
        assert use_multifile(question, FILE_NAMES) is False

    @pytest.mark.parametrize(
        "question",
        [
            GLD_005,  # two named things, temporal difference
            "Who is older, the Yugoslav boxer Dragan Vujkovic or the Russian "
            "UN ambassador?",
            "Who is older, college football coach Rick Smith born in 1948 or "
            "baseball player Jeff Treadway?",
            "Atlanta architect Merrill Elam and Harvard professor Warren McFarlan "
            "both designed buildings. Which is taller?",
            "How many cents did the mileage rate go up between the old travel "
            "policy and the revised one?",
            "What was Poland's GDP per person in 2022, using its total GDP and "
            "its population?",
            "Roughly how many people in Kenya were using the internet in 2022? "
            "Use the share of users and the population.",
            "Neuquen is the capital of a province in a certain country. What was "
            "that country's population in 2022?",
            "The Pakistani actress Hina Altaf: what was her country's under-five "
            "mortality rate in 2022?",
        ],
    )
    def test_multi_file_rows_route_multi_file(self, question: str) -> None:
        assert use_multifile(question, FILE_NAMES) is True


class TestLabelSets:
    """Headline metric: FALSE-POSITIVE rate on single-file questions (route to
    the multi-file path when they should not) - target 0 on the golden core
    single-file rows. Plus per-set routing accuracy for the multi-file sets."""

    def test_golden_core_single_file_zero_false_positives(self) -> None:
        rows = [r for r in _load(GOLDEN) if r.get("tier") == "core"]
        singles = [r for r in rows if r["stratum"] in SINGLE_FILE_STRATA]
        assert singles, "the label set lost its single-file rows"
        fps = [r["id"] for r in singles if use_multifile(_row_question(r), FILE_NAMES)]
        assert fps == [], f"false positives (routed multi-file): {fps}"

    def test_golden_core_multi_file_all_route(self) -> None:
        rows = [r for r in _load(GOLDEN) if r.get("tier") == "core"]
        mfs = [r for r in rows if r["stratum"] == "multi_file_existing"]
        assert len(mfs) == 14
        misses = [
            r["id"] for r in mfs if not use_multifile(_row_question(r), FILE_NAMES)
        ]
        assert misses == [], f"multi-file rows routed single-pass: {misses}"
        # the kept gain (gld-085, multi_file_new) routes multi-file; gld-084 /
        # gld-086 (multi_file_new, doc+web-shaped: two wh-clauses over the travel
        # policies) route single-pass by design - the baseline single-pass already
        # answers gld-084 right (its top file IS the revised policy) and gld-086
        # abstains identically flag on/off, so nothing is hurt
        assert (
            use_multifile(
                "How many cents did the mileage rate go up between the old travel "
                "policy and the revised one?",
                FILE_NAMES,
            )
            is True
        )

    def test_multifile_dev_all_route_multi_file(self) -> None:
        rows = _load(DEV)
        assert len(rows) == 18
        misses = [r["id"] for r in rows if not use_multifile(r["question"], FILE_NAMES)]
        assert misses == [], f"dev rows routed single-pass: {misses}"

    def test_rep40_doc_rows_route_single_file(self) -> None:
        # rep40 has no files field; its doc strata are single-file questions
        rows = [
            r
            for r in _load(REP40)
            if r["stratum"] in ("office", "sheet_math", "html_md", "unanswerable")
        ]
        assert len(rows) >= 24
        fps = [r["id"] for r in rows if use_multifile(r["question"], FILE_NAMES)]
        assert fps == [], f"rep40 doc rows routed multi-file: {fps}"


# --- ticket 384: the version-comparison routing rule (gld-086) -------------------
# "how much more ... under the revised X than under the old one" - two editions
# of the same document, one side anaphoric. The rule fires for gld-086 ONLY:
# gld-008 / gld-068 / mfd-006 / rep-002 fail the pronominal-NP test (no
# "the ... one" on exactly one side) and keep their existing routing.


GLD_086 = (
    "On a five-day trip, how much more could I spend on meals under the revised "
    "travel policy than under the old one?"
)
GLD_008 = (
    "The Novoorsky District in Orenburg and the settlement of Novonukutsky in "
    "Irkutsk: how many times bigger is the district's 2010 population than the "
    "settlement's?"
)
GLD_068 = (
    "In the Kestrel budget deck, how much more did Field Ops spend than Lab in the "
    "third quarter?"
)
MFD_006 = (
    "The Linguistic Knowledge Benchmark paper evaluated a number of models for "
    "Kiswahili, and the multi-user voice benchmark paper tested a number of voice "
    "agents. How many more models did the Kiswahili evaluation cover than the "
    "number of voice agents?"
)
REP_002 = "How many times bigger was China's economy than Canada's in 2022?"


class TestVersionComparison384:
    def test_fires_only_for_the_version_pair(self) -> None:
        assert version_comparison(GLD_086) is True
        for q in (GLD_008, GLD_068, MFD_006, REP_002):
            assert version_comparison(q) is False, q
        # both sides pronominal ("the new one ... the old one"): not a pair the
        # anchor can resolve (neither side names the thing's type)
        assert (
            version_comparison(
                "How much more did I spend under the new one than under the old one?"
            )
            is False
        )
        # neither side pronominal: the existing comparison/multi-file rules
        # handle these, not the version rule
        assert version_comparison("How much more is A than B?") is False

    def test_routes_comparison_and_opens_the_gate(self) -> None:
        out = parse_intent(GLD_086)
        assert out["kind"] == "comparison"
        assert use_multifile(GLD_086, FILE_NAMES) is True
        # the negatives keep their existing routing (the rule did not move them)
        assert parse_intent(REP_002)["kind"] == "single_fact"
        assert use_multifile(REP_002, FILE_NAMES) is False
        assert parse_intent(GLD_068)["kind"] == "single_fact"
        assert use_multifile(GLD_068, FILE_NAMES) is False
        # gld-008 / mfd-006 route multi-file via the EXISTING rules (their kind
        # is comparison/multi-file either way; the version rule is not the cause)
        assert use_multifile(GLD_008, FILE_NAMES) is True
        assert use_multifile(MFD_006, FILE_NAMES) is True

    def test_segments_inherit_the_anchor_into_the_pronominal_side(self) -> None:
        segs = comparison_segments(GLD_086)
        assert segs == [
            "On a five-day trip, how much more could I spend on meals under the "
            "revised travel policy",
            "under the old travel policy",  # "the old one" + the anchor noun
        ]
        # a non-version question: [] (the caller keeps multifile_segments)
        assert comparison_segments(REP_002) == []
        assert comparison_segments(GLD_068) == []

    async def test_context_uses_the_inherited_segment(self) -> None:
        # the bench/gate wiring (wholedoc_context_fn over the parser gate): the
        # anaphoric side of the comparison gets its OWN windowed retrieval with
        # the inherited anchor - the bare "under the old one" would rank no
        # document
        idx = _FakeIndex([])
        await _ctx_on(idx)(GLD_086)
        queries = [c[1] for c in idx.calls if c[0] == "doc_window_context"]
        assert GLD_086[:2000] in queries
        assert "under the old travel policy" in queries
        # the plain arm-A split is NOT used for a version comparison
        assert "under the old one" not in queries


# --- flag on == flag off (the fake-model context-identity proof) -----------------


class TestContextIdentity:
    @pytest.mark.parametrize(
        ("question", "file_", "quote"),
        [
            (
                GLD_041,
                "papers/cs-CL/arxiv_2611.34920v1.pdf",
                "The tool-augmented joint task success for Gemini 3.8 Live was 64.95 percent.",
            ),
            (
                GLD_083,
                "extra/sheets/kestrel_sensor_readings.csv",
                "The logged water temperatures at the Kestrel buoy averaged 15.36 degrees Celsius.",
            ),
        ],
    )
    async def test_flag_on_sends_identical_context_and_prompt(
        self, question: str, file_: str, quote: str
    ) -> None:
        # the fake model records the context: DOC_MULTIFILE on (intent-parser
        # gate) must hand the model exactly the flag-off payload and retrieval
        passages = [
            {
                "source": file_,
                "id": file_ + "#whole",
                "section": "",
                "page": 1,
                "file_date": "",
                "text": question + " " + quote,
                "score": 1.0,
                "coverage": 1.0,
            }
        ]
        reply = _answer_reply("the answer", file_, quote)

        idx_off, req_off = _FakeIndex(passages), _FakeRequest(reply)
        res_off = await read_documents(
            question,
            context=_ctx_off(idx_off),
            request=req_off,
            file_names=FILE_NAMES,
            now=NOW,
            budget_s=30.0,
            multifile=False,
        )

        # the flag-on wiring: the SAME gate ci_gate / bench / agent_server use
        assert use_multifile(question, FILE_NAMES) is False  # single-file: the gate closes
        idx_on, req_on = _FakeIndex(passages), _FakeRequest(reply)
        res_on = await read_documents(
            question,
            context=_ctx_on(idx_on),
            request=req_on,
            file_names=FILE_NAMES,
            now=NOW,
            budget_s=30.0,
            multifile=True and use_multifile(question, FILE_NAMES),  # flag on AND parser gate
        )

        assert res_off.status == res_on.status == "accepted"
        assert res_off.answer == res_on.answer == "the answer"
        # the model saw byte-identical payloads (system prompt, content, schema,
        # thinking, max_output_tokens) - the flag-on path is the flag-off path
        assert req_off.payloads == req_on.payloads
        assert len(req_off.payloads) == 1
        assert req_off.payloads[0]["system"] == READER_SYSTEM
        assert req_off.payloads[0]["schema"] == READER_SCHEMA
        # retrieval was byte-identical: one single-file doc_context call, no
        # per-file window, no per-segment call
        assert idx_off.calls == idx_on.calls
        assert idx_off.calls == [("doc_context", question[:2000], {})]

    async def test_flag_off_context_never_uses_windows(self) -> None:
        # a two-thing question, flag off: still the single-file context
        idx = _FakeIndex(
            [
                {
                    "source": "notes/Pairpoint.txt",
                    "id": "x",
                    "text": "Pairpoint closed.",
                    "score": 1.0,
                }
            ]
        )
        await _ctx_off(idx)(GLD_005)
        assert idx.calls == [("doc_context", GLD_005[:2000], {})]

    async def test_multi_file_question_still_takes_the_arm_a_path(self) -> None:
        # the gate opens for a genuine two-thing question: per-segment bounded
        # windows + the multi-file prompt (the gains gld-003/006/007/085 rely on)
        question = (
            "Who is older, college football coach Rick Smith born in 1948 or "
            "baseball player Jeff Treadway?"
        )
        passages = [
            {
                "source": "notes/Rick_Smith.txt",
                "id": "x",
                "text": "College football coach Rick Smith was born in 1948.",
                "score": 1.0,
            },
            {
                "source": "notes/Jeff_Treadway.txt",
                "id": "y",
                "text": "Baseball player Jeff Treadway was born in 1951.",
                "score": 1.0,
            },
        ]
        reply = _answer_reply("1948", "notes/Rick_Smith.txt", "Rick Smith was born in 1948.")
        idx_off, req_off = _FakeIndex(passages), _FakeRequest(reply)
        await read_documents(
            question,
            context=_ctx_off(idx_off),
            request=req_off,
            file_names=FILE_NAMES,
            now=NOW,
            budget_s=30.0,
            multifile=False,
        )
        idx_on, req_on = _FakeIndex(passages), _FakeRequest(reply)
        assert use_multifile(question, FILE_NAMES) is True
        await read_documents(
            question,
            context=_ctx_on(idx_on),
            request=req_on,
            file_names=FILE_NAMES,
            now=NOW,
            budget_s=30.0,
            multifile=True,  # flag on AND the parser gate opens
        )
        # flag off: one single-file retrieval, single-file prompt
        assert idx_off.calls == [("doc_context", question[:2000], {})]
        assert req_off.payloads[0]["system"] == READER_SYSTEM
        # flag on: per-segment bounded windows + the multi-file prompt
        methods = [c[0] for c in idx_on.calls]
        assert methods.count("doc_window_context") >= 2
        assert all(
            c[2]["per_file_max_chars"] == MULTIFILE_PER_FILE_CHARS
            for c in idx_on.calls
            if c[0] == "doc_window_context"
        )
        assert req_on.payloads[0]["system"] == READER_SYSTEM_MULTIFILE
        # (the content can match when the fake index serves the same top file
        # for the base query and every segment; the mode switch IS the system
        # prompt + the per-file verification of the multifile path)

    async def test_no_segment_two_thing_question_keeps_single_retrieval(self) -> None:
        # a two-thing question WITHOUT arm-A segments (no comma/connector): the
        # context stays the single-file doc_context (nothing to segment), only the
        # reader prompt switches to the multi-file one (gld-005's shape; its
        # verdict is identical flag on/off in the ticket 380 runs)
        passages = [
            {
                "source": "notes/Pairpoint.txt",
                "id": "x",
                "text": "Pairpoint went out of business in 1998.",
                "score": 1.0,
            }
        ]
        reply = _answer_reply(
            "95", "notes/Pairpoint.txt", "Pairpoint went out of business in 1998."
        )
        idx_off, req_off = _FakeIndex(passages), _FakeRequest(reply)
        await read_documents(
            GLD_005,
            context=_ctx_off(idx_off),
            request=req_off,
            file_names=FILE_NAMES,
            now=NOW,
            budget_s=30.0,
            multifile=False,
        )
        idx_on, req_on = _FakeIndex(passages), _FakeRequest(reply)
        await read_documents(
            GLD_005,
            context=_ctx_on(idx_on),
            request=req_on,
            file_names=FILE_NAMES,
            now=NOW,
            budget_s=30.0,
            multifile=True and use_multifile(GLD_005, FILE_NAMES),
        )
        assert use_multifile(GLD_005, FILE_NAMES) is True
        # retrieval identical to flag off (no segments to expand)
        assert idx_on.calls == idx_off.calls == [("doc_context", GLD_005[:2000], {})]
        # only the prompt mode switches
        assert req_off.payloads[0]["system"] == READER_SYSTEM
        assert req_on.payloads[0]["system"] == READER_SYSTEM_MULTIFILE
