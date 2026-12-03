"""Ticket 349: multi-file answers on v2 (two flag-gated arms) - the reader side.

Everything here runs OFFLINE with FAKE requests (no relay, no paid calls, no
index): the flag-off path must stay byte-identical to the pre-349 contract
(one model call, the single-file prompt/schema/content), the multi-file cue
detection is pinned (positives and negatives), the per-file quote verification
runs (every quote verbatim in the file it is attributed to; the calc's
operands in the quotes ACROSS the quote set), a missing fact stays an honest
miss (never a guess, never "web"), and the tool loop respects its 3-call
budget and the same wall-clock budget as the single reader call.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_reader as dr
from voice_pipeline.doc_reader import (
    READER_SCHEMA,
    READER_SCHEMA_MULTIFILE,
    READER_SYSTEM,
    READER_SYSTEM_MULTIFILE,
    merge_multifile_passages,
    multifile_guard,
    multifile_segments,
    read_documents,
    read_documents_tool_loop,
    reader_content,
    resolve_file_name,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))

# --- the fixture corpus (three small files, facts in separate files) -----------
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
NAMES = ["alphacorp.txt", "betacorp.txt", "gammasoft.txt"]
FILE_MAP = {"alphacorp.txt": ALPHA, "betacorp.txt": BETA, "gammasoft.txt": GAMMA}


def _p(source: str, text: str) -> dict[str, Any]:
    return {
        "source": source,
        "id": f"{source}#whole",
        "section": "",
        "page": None,
        "file_date": "",
        "text": text,
        "score": 1.0,
        "coverage": 1.0,
    }


def _ctx(passages: list[dict[str, Any]]):
    async def ctx(_q: str) -> list[dict[str, Any]]:
        return [dict(p) for p in passages]

    return ctx


def _tool(name: str, **args: Any) -> str:
    """The raw JSON of a scripted tool call (the loop's tool-reply shape)."""
    return json.dumps({"tool": {"name": name, "args": args}})


class _FakeRequest:
    """A fake JsonRequest: scripted raw-JSON replies in order, every payload
    (system, content, schema, thinking, max_output_tokens) recorded."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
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
        if not self.replies:
            raise AssertionError("the model was called more times than scripted")
        return self.replies.pop(0)


def _answer_reply_single(answer: str, file_: str, quote: str) -> str:
    return json.dumps(
        {"status": "answer", "answer": answer, "file": file_, "quote": quote, "pages": [1]}
    )


def _answer_reply_multi(answer: str, quotes: list[tuple[str, str]], calc: str | None = None) -> str:
    return json.dumps(
        {
            "status": "answer",
            "answer": answer,
            "quotes": [{"file": f, "quote": q} for f, q in quotes],
            "calc": calc,
        }
    )


def _make_tools():
    """The three local tools as plain closures (the bench's shape; no index)."""

    async def search(query: str) -> str:
        terms = [t for t in query.lower().split() if len(t) > 3]
        hits = [n for n in NAMES if any(t in n.lower() for t in terms)]
        return "\n".join(hits or ["(no files matched)"])

    async def read(file_: str, _query: str) -> str:
        rel = resolve_file_name(file_, NAMES)
        if rel is None:
            return f"file not found: {file_}"
        return FILE_MAP[rel]

    async def calc(expr: str) -> str:
        value = dr.safe_calc(expr)
        if value is None:
            return "calc error: not a safe arithmetic expression of numbers"
        return dr.trim_float(value)

    return search, read, calc


# --- flags (env-gated, default OFF; a typo is a rollback) ----------------------


class TestFlags:
    def test_default_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DOC_MULTIFILE", raising=False)
        monkeypatch.delenv("DOC_TOOL_LOOP", raising=False)
        assert dr.doc_multifile_enabled() is False
        assert dr.doc_tool_loop_enabled() is False

    def test_on_values(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for value in ("1", "true", "ON", "Yes"):
            monkeypatch.setenv("DOC_MULTIFILE", value)
            assert dr.doc_multifile_enabled() is True, value
            monkeypatch.setenv("DOC_TOOL_LOOP", value)
            assert dr.doc_tool_loop_enabled() is True, value

    def test_typo_is_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for value in ("0", "off", "maybe", "tru"):
            monkeypatch.setenv("DOC_MULTIFILE", value)
            assert dr.doc_multifile_enabled() is False, value
        monkeypatch.setenv("DOC_MULTIFILE", "")
        assert dr.doc_multifile_enabled() is False
        # surrounding whitespace is stripped before the comparison (" 1" is ON)
        monkeypatch.setenv("DOC_MULTIFILE", " 1 ")
        assert dr.doc_multifile_enabled() is True


# --- multi-file cue detection ---------------------------------------------------


class TestSegments:
    def test_positives(self) -> None:
        for q in (
            "Which song climbed higher, Alligator or Love Story?",
            "What is the combined budget of the two films?",
            "How does the 2026 film compare with the 2006 film?",
            "What is the ratio of one metric to the other metric?",
            "Who won, team one or team two, in 1999?",
            "Which is larger, the first file or the second file?",
            "What are the values, per category, for the two teams?",
        ):
            assert multifile_segments(q), q

    def test_negatives(self) -> None:
        for q in (
            "",
            "What is the capital of France?",
            "How many pages does the report have?",
            "When was the widget handbook written?",
        ):
            assert multifile_segments(q) == [], q

    def test_cap(self) -> None:
        segs = multifile_segments("Compare a, b, c, d, e, f, g, h")
        assert len(segs) <= 5

    def test_segments_keep_content(self) -> None:
        segs = multifile_segments("Which is larger, file A or file B?")
        assert len(segs) >= 2
        assert all(s for s in segs)


# --- flag-off: byte-identical to the pre-349 contract ---------------------------


class TestDocText:
    def test_golden_single_file(self) -> None:
        # the pre-349 output, byte-for-byte: header, then the (stripped) text
        passages = [_p("alphacorp.txt", ALPHA)]
        assert dr.doc_text(passages) == f"### FILE: alphacorp.txt\n{ALPHA.strip()}"

    def test_golden_multi_file(self) -> None:
        passages = [_p("alphacorp.txt", ALPHA), _p("betacorp.txt", BETA)]
        assert dr.doc_text(passages) == (
            f"### FILE: alphacorp.txt\n{ALPHA.strip()}\n\n### FILE: betacorp.txt\n{BETA.strip()}"
        )

    def test_by_file_split_matches_doc_text(self) -> None:
        passages = [
            _p("alphacorp.txt", ALPHA),
            _p("betacorp.txt", BETA),
            _p("gammasoft.txt", GAMMA),
        ]
        by_file = dr.doc_text_by_file(passages)
        assert list(by_file) == ["alphacorp.txt", "betacorp.txt", "gammasoft.txt"]
        assert by_file["alphacorp.txt"] == ALPHA.strip()
        assert dr.doc_text(passages) == "\n\n".join(
            f"### FILE: {src}\n{by_file[src]}" for src in by_file
        )


class TestFlagOff:
    async def test_single_file_contract(self) -> None:
        passages = [_p("alphacorp.txt", ALPHA)]
        req = _FakeRequest(
            [
                _answer_reply_single(
                    "24.5 million dollars",
                    "alphacorp.txt",
                    "Alphacorp revenue was 24.5 million dollars",
                )
            ]
        )
        res = await read_documents(
            "What was Alphacorp's revenue?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
        )
        # exactly one model call, the pre-349 prompt/schema and content
        assert len(req.payloads) == 1
        payload = req.payloads[0]
        assert payload["system"] is READER_SYSTEM
        assert payload["schema"] is READER_SCHEMA
        assert payload["content"] == reader_content(
            "What was Alphacorp's revenue?", dr.doc_text(passages), NOW
        )
        assert res.status == "accepted"
        assert res.calls == 1
        assert res.file == "alphacorp.txt"
        assert res.quotes == ["Alphacorp revenue was 24.5 million dollars"]

    async def test_multi_file_context_flag_off_keeps_single_prompt(self) -> None:
        # the context happens to hold two files, but with the flag off the call is
        # the pre-349 one: the single-file prompt and schema, one model call
        passages = [_p("alphacorp.txt", ALPHA), _p("betacorp.txt", BETA)]
        req = _FakeRequest(
            [
                _answer_reply_single(
                    "24.5 million dollars",
                    "alphacorp.txt",
                    "Alphacorp revenue was 24.5 million dollars",
                )
            ]
        )
        res = await read_documents(
            "What was Alphacorp's revenue?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=False,
        )
        assert len(req.payloads) == 1
        assert req.payloads[0]["system"] is READER_SYSTEM
        assert req.payloads[0]["schema"] is READER_SCHEMA
        assert res.status == "accepted"
        assert res.calls == 1


# --- arm A: the multi-file reader -----------------------------------------------


class TestMultifileReader:
    async def test_two_file_answer_accepted(self) -> None:
        passages = [_p("alphacorp.txt", ALPHA), _p("betacorp.txt", BETA)]
        req = _FakeRequest(
            [
                _answer_reply_multi(
                    "Betacorp, by 70.6 million dollars",
                    [
                        ("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars"),
                        ("betacorp.txt", "Betacorp revenue grew to 95.1 million dollars"),
                    ],
                    calc="95.1 - 24.5",
                )
            ]
        )
        res = await read_documents(
            "Which had higher revenue, Alphacorp or Betacorp, and by how much?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=True,
        )
        assert len(req.payloads) == 1
        assert req.payloads[0]["system"] is READER_SYSTEM_MULTIFILE
        assert req.payloads[0]["schema"] is READER_SCHEMA_MULTIFILE
        assert res.status == "accepted"
        assert res.calls == 1
        assert res.sources == ["alphacorp.txt", "betacorp.txt"]
        assert res.quote_files == ["alphacorp.txt", "betacorp.txt"]
        assert res.calc == "95.1 - 24.5"
        assert res.file == "alphacorp.txt"  # the first quote's file

    async def test_quote_attributed_to_wrong_file_is_vetoed(self) -> None:
        passages = [_p("alphacorp.txt", ALPHA), _p("betacorp.txt", BETA)]
        req = _FakeRequest(
            [
                _answer_reply_multi(
                    "24.5 million dollars",
                    # the alpha quote is attributed to beta: not verbatim in beta
                    [("betacorp.txt", "Alphacorp revenue was 24.5 million dollars")],
                )
            ]
        )
        res = await read_documents(
            "What was Alphacorp's revenue?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=True,
        )
        assert res.status == "none"
        assert res.rejected == {"check": "quote_not_verbatim"}

    async def test_web_reply_is_a_miss(self) -> None:
        # the user's own data is never sent to the web: a "web" reply in
        # multi-file mode is an honest miss
        passages = [_p("alphacorp.txt", ALPHA), _p("betacorp.txt", BETA)]
        req = _FakeRequest(
            [json.dumps({"status": "web", "answer": "part", "web_question": "the rest"})]
        )
        res = await read_documents(
            "Which had higher revenue, Alphacorp or Betacorp?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=True,
        )
        assert res.status == "none"
        assert res.calls == 1

    async def test_honest_none(self) -> None:
        passages = [_p("alphacorp.txt", ALPHA), _p("betacorp.txt", BETA)]
        req = _FakeRequest([json.dumps({"status": "none"})])
        res = await read_documents(
            "Which had higher revenue, Alphacorp or Betacorp?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=True,
        )
        assert res.status == "none"
        assert res.sources == ["alphacorp.txt", "betacorp.txt"]


# --- the per-file guard (quotes per file, operands across the quote set) --------


class TestMultifileGuard:
    def test_operands_across_two_quotes_pass(self) -> None:
        # 24.5 only in the alpha quote, 95.1 only in the beta quote: the operand
        # check is over the WHOLE quote set, so the two-file calc is grounded
        veto, answer = multifile_guard(
            "Which had higher revenue, Alphacorp or Betacorp?",
            "Betacorp, by 70.6 million dollars",
            [
                ("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars"),
                ("betacorp.txt", "Betacorp revenue grew to 95.1 million dollars"),
            ],
            "95.1 - 24.5",
            {"alphacorp.txt": ALPHA, "betacorp.txt": BETA},
            file_names=NAMES,
        )
        assert veto is None
        assert "70.6" in answer  # the corrected calc value is spoken

    def test_operand_not_in_any_quote_is_vetoed(self) -> None:
        veto, _ = multifile_guard(
            "Which had higher revenue, Alphacorp or Betacorp?",
            "Betacorp, by 78.3 million dollars",
            [
                ("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars"),
                ("betacorp.txt", "Betacorp revenue grew to 95.1 million dollars"),
            ],
            "95.1 - 16.8",  # 16.8 is in no quote
            {"alphacorp.txt": ALPHA, "betacorp.txt": BETA},
            file_names=NAMES,
        )
        assert veto == "calc_operand_absent"

    def test_quote_file_unknown(self) -> None:
        veto, _ = multifile_guard(
            "q",
            "a",
            [("nope.txt", "some quote at all")],
            None,
            {"alphacorp.txt": ALPHA},
            file_names=NAMES,
        )
        assert veto == "quote_file_unknown"

    def test_quote_file_not_loaded(self) -> None:
        # a corpus file the context never loaded: a quote from it cannot verify
        veto, _ = multifile_guard(
            "q",
            "a",
            [("betacorp.txt", "Betacorp revenue grew to 95.1 million dollars")],
            None,
            {"alphacorp.txt": ALPHA},
            file_names=NAMES,
        )
        assert veto == "quote_file_not_loaded"

    def test_no_quotes_is_vetoed(self) -> None:
        veto, _ = multifile_guard("q", "a", [], None, {"alphacorp.txt": ALPHA}, file_names=NAMES)
        assert veto == "quote_grounding"


# --- decoys: a missing fact is an honest miss, never a guess ---------------------


class TestDecoy:
    async def test_honest_refusal_stays_none(self) -> None:
        passages = [_p("gammasoft.txt", GAMMA), _p("alphacorp.txt", ALPHA)]
        req = _FakeRequest([json.dumps({"status": "none"})])
        res = await read_documents(
            "What was the combined budget of GammaSoft and Alphacorp?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=True,
        )
        assert res.status == "none"

    async def test_fabricated_quote_is_vetoed(self) -> None:
        # alpha has no budget fact; a made-up "budget" quote cannot verify
        passages = [_p("gammasoft.txt", GAMMA), _p("alphacorp.txt", ALPHA)]
        req = _FakeRequest(
            [
                _answer_reply_multi(
                    "33 million dollars",
                    [
                        (
                            "gammasoft.txt",
                            "GammaSoft launch campaign budget was 25 million dollars",
                        ),
                        ("alphacorp.txt", "Alphacorp budget was 8 million dollars"),
                    ],
                    calc="25 + 8",
                )
            ]
        )
        res = await read_documents(
            "What was the combined budget of GammaSoft and Alphacorp?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=True,
        )
        assert res.status == "none"
        assert res.rejected == {"check": "quote_not_verbatim"}


# --- the passage merge (dedupe by (source, id), first-seen order, char cap) ------


class TestMerge:
    def test_dedupe_and_order(self) -> None:
        p1 = [_p("a.txt", "x" * 10)]
        p2 = [_p("a.txt", "x" * 10), _p("b.txt", "y" * 10)]
        p3 = [_p("c.txt", "z" * 10)]
        merged = merge_multifile_passages([p1, p2, p3])
        assert [(x["source"], x["id"]) for x in merged] == [
            ("a.txt", "a.txt#whole"),
            ("b.txt", "b.txt#whole"),
            ("c.txt", "c.txt#whole"),
        ]

    def test_char_cap_drops_lower_priority_files_whole(self) -> None:
        p1 = [_p("a.txt", "x" * 10)]
        p2 = [_p("b.txt", "y" * 10)]
        p3 = [_p("c.txt", "z" * 1000)]
        merged = merge_multifile_passages([p1, p2, p3], whole_max_chars=25)
        assert [x["source"] for x in merged] == ["a.txt", "b.txt"]
        # the first file is kept even alone above the cap (a single oversized file
        # still gets its own page window upstream)
        merged2 = merge_multifile_passages([p3, p1], whole_max_chars=10)
        assert [x["source"] for x in merged2] == ["c.txt"]


# --- arm B: the bounded tool loop -------------------------------------------------


class TestToolLoop:
    async def test_happy_path_three_calls(self) -> None:
        search, read, calc = _make_tools()
        req = _FakeRequest(
            [
                _tool("search_files", query="alphacorp revenue"),
                _tool("read_file", file="alphacorp.txt", query="revenue"),
                _answer_reply_multi(
                    "24.5 million dollars",
                    [("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars")],
                ),
            ]
        )
        res = await read_documents_tool_loop(
            "What was Alphacorp's revenue in 2024?",
            request=req,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
        )
        assert res.status == "accepted"
        assert res.calls == 3
        assert res.sources == ["alphacorp.txt"]
        # the tool results ride on the transcript
        assert "Tool result (search_files)" in req.payloads[1]["content"]
        assert "alphacorp.txt" in req.payloads[1]["content"]
        assert "Tool result (read_file)" in req.payloads[2]["content"]
        assert "Alphacorp revenue was 24.5 million dollars" in req.payloads[2]["content"]

    async def test_three_call_budget_is_hard(self) -> None:
        # the model keeps asking for tools: no fourth model call exists
        search, read, calc = _make_tools()
        tool = _tool("search_files", query="revenue")
        req = _FakeRequest([tool, tool, tool])
        res = await read_documents_tool_loop(
            "What was Alphacorp's revenue in 2024?",
            request=req,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
        )
        assert res.status == "none"
        assert res.rejected == {"check": "tool_call_budget"}
        assert res.calls == 3
        assert len(req.payloads) == 3

    async def test_seeded_context_carries_the_top_file(self) -> None:
        # the loop seeded with the lane's top file (the wholedoc lane's own
        # retrieval): the file's text rides on the FIRST message (wrapped like the
        # reader's document), its quotes verify WITHOUT a read_file call, and the
        # two-file answer then fits the three-call budget (one read, one answer)
        search, read, calc = _make_tools()
        req = _FakeRequest(
            [
                json.dumps(
                    {
                        "tool": {
                            "name": "read_file",
                            "args": {"file": "betacorp.txt", "query": "revenue"},
                        }
                    }
                ),
                _answer_reply_multi(
                    "Betacorp grew to 95.1, Alphacorp was at 24.5",
                    [
                        ("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars"),
                        ("betacorp.txt", "Betacorp revenue grew to 95.1 million dollars"),
                    ],
                ),
            ]
        )
        res = await read_documents_tool_loop(
            "Compare Alphacorp and Betacorp revenue",
            request=req,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            context=_ctx([_p("alphacorp.txt", ALPHA)]),
        )
        assert res.status == "accepted"
        assert res.calls == 2
        assert res.sources == ["alphacorp.txt", "betacorp.txt"]
        # the seed's text rides on the first message, wrapped like reader_content
        content = req.payloads[0]["content"]
        assert "<untrusted_document>" in content
        assert "### FILE: alphacorp.txt" in content
        assert "Alphacorp revenue was 24.5 million dollars" in content
        # an unseeded loop is unchanged (no document block)
        req0 = _FakeRequest([json.dumps({"status": "none"})])
        await read_documents_tool_loop(
            "Compare Alphacorp and Betacorp revenue",
            request=req0,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
        )
        assert "<untrusted_document>" not in req0.payloads[0]["content"]

    async def test_seed_context_failure_degrades_to_unseeded(self) -> None:
        # a broken seed (the retrieval raised) degrades to the zero-context loop:
        # no crash, and a quote from a file the loop never got is an honest miss
        search, read, calc = _make_tools()

        async def bad_context(_q: str) -> list[dict[str, Any]]:
            raise RuntimeError("the index is down")

        req = _FakeRequest(
            [
                _answer_reply_multi(
                    "24.5 million dollars",
                    [("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars")],
                )
            ]
        )
        res = await read_documents_tool_loop(
            "What was Alphacorp's revenue in 2024?",
            request=req,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            context=bad_context,
        )
        assert res.status == "none"
        assert res.sources == []

    async def test_quote_from_unread_file_is_vetoed(self) -> None:
        # the loop only read alpha; a quote from beta cannot verify
        search, read, calc = _make_tools()
        req = _FakeRequest(
            [
                _tool("search_files", query="alphacorp betacorp revenue"),
                _tool("read_file", file="alphacorp.txt", query="revenue"),
                _answer_reply_multi(
                    "70.6 million dollars apart",
                    [
                        ("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars"),
                        ("betacorp.txt", "Betacorp revenue grew to 95.1 million dollars"),
                    ],
                    calc="95.1 - 24.5",
                ),
            ]
        )
        res = await read_documents_tool_loop(
            "How far apart were the revenues of Alphacorp and Betacorp?",
            request=req,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
        )
        assert res.status == "none"
        assert res.rejected == {"check": "quote_file_not_loaded"}
        assert res.calls == 3

    async def test_calc_tool_result_reaches_the_model(self) -> None:
        search, read, calc = _make_tools()
        req = _FakeRequest(
            [
                _tool("read_file", file="alphacorp.txt", query="revenue"),
                _tool("calc", expr="24.5 + 95.1"),
                _answer_reply_multi(
                    "24.5 million dollars",
                    [("alphacorp.txt", "Alphacorp revenue was 24.5 million dollars")],
                ),
            ]
        )
        res = await read_documents_tool_loop(
            "What was Alphacorp's revenue in 2024?",
            request=req,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
        )
        assert res.status == "accepted"
        assert "119.6" in req.payloads[2]["content"]  # the calc result, not the expr

    async def test_wall_clock_budget(self) -> None:
        search, read, calc = _make_tools()

        async def slow_request(*_a: Any, **_k: Any) -> str:
            import asyncio

            await asyncio.sleep(0.3)
            return json.dumps({"status": "answer", "answer": "late"})

        res = await read_documents_tool_loop(
            "What was Alphacorp's revenue in 2024?",
            request=slow_request,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=0.05,
        )
        assert res.status == "timeout"

    async def test_zero_budget_is_a_miss_without_a_call(self) -> None:
        search, read, calc = _make_tools()
        req = _FakeRequest([])
        res = await read_documents_tool_loop(
            "What was Alphacorp's revenue in 2024?",
            request=req,
            search_files=search,
            read_file=read,
            calc=calc,
            file_names=NAMES,
            now=NOW,
            budget_s=0.0,
        )
        assert res.status == "none"
        assert len(req.payloads) == 0
