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
    l1b_guard,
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


def _answer_reply_multi(
    answer: str,
    quotes: list[tuple[str, str]],
    calc: str | None = None,
    comparison: dict | None = None,
) -> str:
    return json.dumps(
        {
            "status": "answer",
            "answer": answer,
            "quotes": [{"file": f, "quote": q} for f, q in quotes],
            "calc": calc,
            "comparison": comparison,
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
                    # ticket 367 (stage 2): the reader returns the two operands;
                    # the CODE picks the winner and speaks the difference
                    comparison={
                        "kind": "higher",
                        "operands": [
                            {
                                "entity": "Alphacorp",
                                "value": "24.5",
                                "file": "alphacorp.txt",
                                "quote": "Alphacorp revenue was 24.5 million dollars",
                            },
                            {
                                "entity": "Betacorp",
                                "value": "95.1",
                                "file": "betacorp.txt",
                                "quote": "Betacorp revenue grew to 95.1 million dollars",
                            },
                        ],
                    },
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
        # ticket 367 (stage 2): the code-built comparison answer (direction in
        # code) replaces the reader's own pick
        assert res.answer == "Betacorp is higher, by 70.6 (24.5 versus 95.1)."

    async def test_comparison_reply_without_comparison_object_is_vetoed(self) -> None:
        # a comparison question ("higher") whose reply has no comparison object
        # cannot have its direction verified: an honest miss, never a guess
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
        assert res.status == "none"
        assert res.rejected == {"check": "comparison_missing"}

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


# --- ticket 367 (stage 2): the comparison direction is computed in CODE ----------
# The reader returns the two operands (each verbatim-backed in its file) plus the
# kind; the code picks the winner and speaks the difference, and ANY broken
# comparison is a refusal (an honest miss), never a guess.

_G = {
    "a.txt": "Anders Grubb was born in 1944 in Gothenburg. He won the 1968 prize.",
    "b.txt": (
        "Phil Spence (March 13, 1954) played for the NC State champions. "
        "The program ran 1944 to 1968."
    ),
}
_GN = ["a.txt", "b.txt"]


def _comp(kind: str, a: str, b: str, *, inverted: bool = False) -> dict:
    return {
        "kind": kind,
        "inverted": inverted,
        "operands": [
            {"entity": "A", "value": a, "file": "a.txt", "quote": "born in 1944"},
            {"entity": "B", "value": b, "file": "b.txt", "quote": "Spence (March 13, 1954)"},
        ],
    }


class TestComparisonInCode367:
    def test_mfd005_flip_killed_deterministically(self) -> None:
        # Anders (1944) vs Spence (March 13, 1954): the code, not the reader,
        # picks the older one and the difference
        v, spoken = dr.resolve_multifile_comparison(
            "Who is older, Anders Grubb or Phil Spence, and by roughly how many years?",
            _comp("older", "1944", "March 13, 1954"),
            _G,
            _GN,
        )
        assert v is None
        assert spoken == "A is older, by about 10 years (1944 versus March 13, 1954)."

    @pytest.mark.parametrize(
        ("kind", "winner"),
        [
            ("older", "A"), ("younger", "B"),
            ("earlier", "A"), ("later", "B"),
        ],
    )
    def test_every_date_comparison_word_picks_its_polarity(self, kind: str, winner: str) -> None:
        v, spoken = dr.resolve_multifile_comparison(
            f"Which is {kind}, A or B?",
            _comp(kind, "1944", "1954"),
            _G,
            _GN,
        )
        assert v is None
        assert spoken is not None
        assert spoken.startswith(f"{winner} is {kind}")
        assert "10 years" in spoken

    @pytest.mark.parametrize(
        ("kind", "winner", "verb"),
        [
            ("larger", "B", "is"), ("smaller", "A", "is"),
            ("bigger", "B", "is"), ("higher", "B", "is"),
            ("lower", "A", "is"), ("greater", "B", "is"),
            ("more", "B", "has"), ("fewer", "A", "has"),
            ("less", "A", "has"),
        ],
    )
    def test_every_number_comparison_word_picks_its_polarity(
        self, kind: str, winner: str, verb: str
    ) -> None:
        files = {"a.txt": "A measured 5 units.", "b.txt": "B measured 8 units."}
        v, spoken = dr.resolve_multifile_comparison(
            f"Which is {kind}, A or B?",
            {
                "kind": kind,
                "inverted": False,
                "operands": [
                    {"entity": "A", "value": "5", "file": "a.txt", "quote": "A measured 5 units"},
                    {"entity": "B", "value": "8", "file": "b.txt", "quote": "B measured 8 units"},
                ],
            },
            files,
            ["a.txt", "b.txt"],
        )
        assert v is None
        assert spoken is not None
        assert spoken.startswith(f"{winner} {verb} {kind}")
        assert "by 3" in spoken

    def test_inverted_polarity(self) -> None:
        # chart positions: the smaller number is the higher chart rank
        v, spoken = dr.resolve_multifile_comparison(
            "Which song climbed higher, A or B?",
            {
                "kind": "higher",
                "inverted": True,
                "operands": [
                    {"entity": "A", "value": "6", "file": "a.txt", "quote": "reached no. 6"},
                    {"entity": "B", "value": "9", "file": "b.txt", "quote": "reached no. 9"},
                ],
            },
            {
                "a.txt": "It reached no. 6 on the chart in 1954.",
                "b.txt": "It reached no. 9 on the chart in 1954.",
            },
            _GN,
        )
        assert v is None
        assert spoken == "A is higher, by 3 (6 versus 9)."

    def test_tie_is_a_refusal(self) -> None:
        # both operands back the SAME date (1944) in their own files
        v, spoken = dr.resolve_multifile_comparison(
            "Which is older, A or B?",
            {
                "kind": "older",
                "inverted": False,
                "operands": [
                    {"entity": "A", "value": "1944", "file": "a.txt", "quote": "born in 1944"},
                    {"entity": "B", "value": "1944", "file": "b.txt", "quote": "program ran 1944"},
                ],
            },
            _G,
            _GN,
        )
        assert v == "comparison_tie"
        assert spoken is None

    @pytest.mark.parametrize(
        "bad",
        [
            None,  # no comparison object at all
            {  # one operand only
                "kind": "older",
                "inverted": False,
                "operands": [
                    {"entity": "A", "value": "1944", "file": "a.txt", "quote": "born in 1944"}
                ],
            },
            {  # an operand's quote is not verbatim in its file
                "kind": "older",
                "inverted": False,
                "operands": [
                    {"entity": "A", "value": "1944", "file": "a.txt", "quote": "born in 1944"},
                    {"entity": "B", "value": "1954", "file": "b.txt", "quote": "NOT IN THE FILE"},
                ],
            },
            {  # a value the quote does not state
                "kind": "older",
                "inverted": False,
                "operands": [
                    {"entity": "A", "value": "1944", "file": "a.txt", "quote": "born in 1944"},
                    {"entity": "B", "value": "1947", "file": "b.txt", "quote": "(March 13, 1954)"},
                ],
            },
            {  # unknown kind
                "kind": "nicer",
                "inverted": False,
                "operands": [
                    {"entity": "A", "value": "1944", "file": "a.txt", "quote": "born in 1944"},
                    {"entity": "B", "value": "1954", "file": "b.txt", "quote": "(March 13, 1954)"},
                ],
            },
        ],
    )
    def test_every_broken_comparison_is_a_refusal(
        self, bad: dict | None
    ) -> None:
        v, spoken = dr.resolve_multifile_comparison(
            "Which is older, A or B?",
            bad,
            _G,
            _GN,
        )
        assert v is not None  # a refusal, never a guess
        assert spoken is None

    def test_type_mismatch_is_a_refusal(self) -> None:
        # a full date against a small count: not reconcilable, refuse
        files = {"a.txt": "Home released 2 May 2025.", "b.txt": "It measured 5 units."}
        v, _ = dr.resolve_multifile_comparison(
            "Which is older, A or B?",
            {
                "kind": "older",
                "inverted": False,
                "operands": [
                    {"entity": "A", "value": "2 May 2025", "file": "a.txt", "quote": "2 May 2025"},
                    {"entity": "B", "value": "5", "file": "b.txt", "quote": "measured 5 units"},
                ],
            },
            files,
            ["a.txt", "b.txt"],
        )
        assert v == "comparison_type_mismatch"

    def test_non_comparison_question_passes_through(self) -> None:
        # no comparison cue: the reader's own answer stands (the decoys' path)
        v, spoken = dr.resolve_multifile_comparison(
            "What seed was the school?",
            _comp("older", "1944", "1954"),
            _G,
            _GN,
        )
        assert v is None
        assert spoken is None

    def test_ratio_question_without_object_passes_through(self) -> None:
        # "How many times bigger..." asks for a quantity the calc computes - no
        # comparison object needed; a missing one is not a refusal
        v, spoken = dr.resolve_multifile_comparison(
            "How many times bigger is the film's budget than the hall's cost?",
            None,
            _G,
            _GN,
        )
        assert v is None
        assert spoken is None

    def test_ratio_question_with_broken_object_passes_through(self) -> None:
        # a broken comparison object on a ratio question must not veto the
        # calc-verified answer
        v, spoken = dr.resolve_multifile_comparison(
            "How many times bigger was P's gain than Q's gain?",
            _comp("bigger", "1944", "1947"),  # 1947 is in no quote: broken
            _G,
            _GN,
        )
        assert v is None
        assert spoken is None

    @pytest.mark.parametrize(
        "question",
        [
            "How much more did the 2025 policy allow than the 2024 one?",
            "How much less does the old plan cost than the new one?",
            "How much fewer miles does the short route have than the long one?",
            "How many more dollars does B spend than A?",
        ],
    )
    def test_amount_question_without_object_passes_through(self, question: str) -> None:
        # ticket 384: the "how much more/less/fewer" amount class is the same
        # quantity-over-verified-operands shape as "how many (times|more|fewer)"
        # (gld-086: the five-day total is a calc over the two quoted caps, NOT a
        # code-resolvable per-unit difference) - no comparison object needed
        v, spoken = dr.resolve_multifile_comparison(question, None, _G, _GN)
        assert v is None
        assert spoken is None

    def test_non_amount_comparison_without_object_still_vetoes(self) -> None:
        # "how much" WITHOUT a magnitude word is not the amount class: the
        # strict comparison requirement is unchanged
        v, _spoken = dr.resolve_multifile_comparison(
            "Which plan cost more, the 2024 one or the 2025 one?",
            None,
            _G,
            _GN,
        )
        assert v == "comparison_missing"

    async def test_amount_passthrough_still_runs_the_other_guards(self) -> None:
        # the passthrough skips only the comparison object: an amount question
        # whose quote/calc verification fails is still a refusal end-to-end
        passages = [_p("a.txt", "A measured 5 units."), _p("b.txt", "B measured 8 units.")]
        req = _FakeRequest(
            [
                _answer_reply_multi(
                    "3 units",
                    [
                        ("a.txt", "A measured 5 units."),
                        ("b.txt", "B measured 99 units."),  # not in the file
                    ],
                    calc="99 - 5",
                )
            ]
        )
        res = await read_documents(
            "How much more does B measure than A?",
            context=_ctx(passages),
            request=req,
            file_names=NAMES,
            now=NOW,
            budget_s=60.0,
            multifile=True,
        )
        assert res.status == "none"

    def test_parse_reply_requires_complete_operands(self) -> None:
        good = {
            "comparison": {
                "kind": "older",
                "operands": [
                    {"entity": "A", "value": "1944", "file": "a.txt", "quote": "born in 1944"},
                    {"entity": "B", "value": "1954", "file": "b.txt", "quote": "(March 13, 1954)"},
                ],
            }
        }
        assert dr._parse_multifile_comparison(good) is not None
        broken = json.loads(json.dumps(good))
        broken["comparison"]["operands"][1]["file"] = ""
        assert dr._parse_multifile_comparison(broken) is None


# --- ticket 367 (stage 3): date arithmetic in the safe calculator ----------------
# days_between / years_between join the safe AST calc; every date an expression
# uses must appear in the verified quotes.


class TestDateCalc367:
    @pytest.mark.parametrize(
        ("s", "want"),
        [
            ("26 February 1962", (1962, 2, 26, False)),
            ("March 13, 1948", (1948, 3, 13, False)),
            ("March 13 1948", (1948, 3, 13, False)),
            ("2 May 2025", (2025, 5, 2, False)),
            ("1944", (1944, 1, 1, True)),
            ("2025-05-02", (2025, 5, 2, False)),
            ("30 February 1962", None),
            ("next year sometime", None),
            ("", None),
        ],
    )
    def test_parse_date(self, s: str, want: tuple[int, int, int, bool] | None) -> None:
        got = dr.parse_date(s)
        if want is None:
            assert got is None
        else:
            assert got is not None
            d, year_only = got
            assert (d.year, d.month, d.day, year_only) == want

    def test_days_between_in_safe_calc(self) -> None:
        # mfd-008: Home (2 May 2025) -> RAF 15 (28 November 2026) = 575 days
        assert dr.safe_calc('days_between("2 May 2025", "28 November 2026")') == 575.0
        assert dr.safe_calc('days_between("2025-05-02", "2026-11-28")') == 575.0
        assert dr.safe_calc("days_between(2025, 2026)") == 365.0
        # a date function is just arithmetic to the rest of the expression
        assert dr.safe_calc('days_between("2025-05-02", "2026-11-28") - 5') == 570.0

    def test_years_between_in_safe_calc(self) -> None:
        assert dr.safe_calc('years_between("1944", "1954")') == 10.0
        assert dr.safe_calc("years_between(1832, 1879)") == 47.0

    def test_bad_dates_and_shapes_rejected(self) -> None:
        assert dr.safe_calc('days_between("nope", "2025-05-02")') is None
        assert dr.safe_calc('days_between("2025-05-02")') is None  # needs exactly two args
        assert dr.safe_calc('days_between("2025-05-02", "2026-11-28", "1944")') is None
        assert dr.safe_calc('days_between("2025-05-02", 2)') is None  # 2 is not a year
        assert dr.safe_calc("abs(2)") is None  # still no non-date functions
        assert dr.safe_calc('__import__("os")') is None

    def test_guard_vetoes_an_invented_date(self) -> None:
        # the calc's date must appear in the VERIFIED quotes
        v, _ = multifile_guard(
            "How many days passed between the two events?",
            "575 days",
            [("a.txt", "Home was released on 2 May 2025.")],
            'days_between("2 May 2025", "28 November 2026")',
            {"a.txt": "Home was released on 2 May 2025."},
            file_names=["a.txt"],
        )
        assert v == "date_operand_absent"
        v, answer = multifile_guard(
            "How many days passed between the two events?",
            "575 days",
            [
                ("a.txt", "Home was released on 2 May 2025."),
                ("b.txt", "The RAF 15 event ran on 28 November 2026."),
            ],
            'days_between("2 May 2025", "28 November 2026")',
            {
                "a.txt": "Home was released on 2 May 2025.",
                "b.txt": "The RAF 15 event ran on 28 November 2026.",
            },
            file_names=["a.txt", "b.txt"],
        )
        assert v is None
        assert "575" in answer


# --- ticket 384 (class C-072): clock-time arithmetic in the safe calculator ------
# hours_between / minutes_between join the safe AST calc ONLY with the DOC_LOOP
# flag on (the reader prompts mention them only then too - flag off is
# byte-identical: the functions are absent from the grammar AND from the prompt);
# every time an expression uses must appear in the document / the verified
# quotes (a time invented by the model fails, not at eval time).


LAB_DOC = (
    "Orchid Bay Clinic - Lab Schedule\n"
    "Autoclave run: 05:15\n"
    "Biosafety cabinet 2: 14:00\n"
)


class TestTimeCalc384:
    def test_hours_between_in_safe_calc(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DOC_LOOP", "1")
        # gld-072: autoclave run 05:15 -> biosafety cabinet 14:00 = 8.75 h
        assert dr.safe_calc("hours_between('05:15', '14:00')") == 8.75
        assert dr.safe_calc("minutes_between('05:15', '14:00')") == 525.0
        # HH:MM:SS and the reverse direction (signed difference)
        assert dr.safe_calc("hours_between('05:15:00', '14:00:00')") == 8.75
        assert dr.safe_calc("minutes_between('14:00', '05:15')") == -525.0
        # a time function is just arithmetic to the rest of the expression
        assert dr.safe_calc("hours_between('05:15', '14:00') * 2") == 17.5

    def test_flag_off_the_time_functions_are_absent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # byte-identical grammar: flag off, the functions are not in the safe
        # calc (an expression using them is just not a calc, as before 384)...
        monkeypatch.delenv("DOC_LOOP", raising=False)
        assert dr.safe_calc("hours_between('05:15', '14:00')") is None
        assert dr.safe_calc("minutes_between('05:15', '14:00')") is None
        # ...and the date functions still work
        assert dr.safe_calc('years_between("1944", "1954")') == 10.0

    async def test_flag_off_prompt_is_byte_identical(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # the clock-time note reaches the reader prompt ONLY with the flag on
        # (the grammar and the prompt agree on when the functions exist)
        monkeypatch.delenv("DOC_LOOP", raising=False)
        passages = [_p("lab.odt", LAB_DOC)]
        req = _FakeRequest([_answer_reply_single("8.75", "lab.odt", "Autoclave run: 05:15")])
        await read_documents(
            "How many hours between the autoclave run and the cabinet run?",
            context=_ctx(passages),
            request=req,
            file_names=["lab.odt"],
            now=NOW,
            budget_s=60.0,
        )
        assert req.payloads[0]["system"] is READER_SYSTEM  # no time note
        monkeypatch.setenv("DOC_LOOP", "1")
        req2 = _FakeRequest([_answer_reply_single("8.75", "lab.odt", "Autoclave run: 05:15")])
        await read_documents(
            "How many hours between the autoclave run and the cabinet run?",
            context=_ctx(passages),
            request=req2,
            file_names=["lab.odt"],
            now=NOW,
            budget_s=60.0,
        )
        assert req2.payloads[0]["system"] == READER_SYSTEM + dr.READER_TIME_CALC_NOTE

    def test_bad_time_shapes_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DOC_LOOP", "1")
        assert dr.safe_calc("hours_between('25:00', '14:00')") is None  # not a clock hour
        assert dr.safe_calc("hours_between('14:60', '05:15')") is None  # not minutes
        assert dr.safe_calc("hours_between('nope', '14:00')") is None  # not a time at all
        assert dr.safe_calc("hours_between('05:15')") is None  # needs exactly two args
        assert dr.safe_calc("hours_between('05:15', '14:00', '09:00')") is None
        assert dr.safe_calc("hours_between(5.25, 14.0)") is None  # bare numbers are not times
        assert dr.safe_calc("minutes_between('05:15', 14)") is None

    def test_calc_time_args_extraction(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DOC_LOOP", "1")
        assert dr.calc_time_args("hours_between('05:15', '14:00')") == ["05:15", "14:00"]
        assert dr.calc_time_args("minutes_between('14:00:30', '05:15:00') * 2") == [
            "14:00:30",
            "05:15:00",
        ]
        assert dr.calc_time_args("40.0 - 12.5") == []
        assert dr.calc_time_args("not json at all") == []

    def test_times_in_quotes_normalizes_written_forms(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # '5:15' matches a document that writes '05:15' (the usual zero-pad)
        assert dr.times_in_quotes(["5:15"], ["Autoclave run: 05:15"]) is True
        assert dr.times_in_quotes(["05:15"], ["Autoclave run: 5:15"]) is True
        assert dr.times_in_quotes(["14:00:00"], ["Biosafety cabinet 2: 14:00"]) is True
        assert dr.times_in_quotes([], []) is True  # no times: nothing to check
        # a time invented by the model fails
        assert dr.times_in_quotes(["09:00"], LAB_DOC.splitlines()) is False
        assert dr.times_in_quotes(["nope"], ["Autoclave run: 05:15"]) is False

    def test_l1b_guard_passes_a_document_time_and_vetoes_an_invented_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # gld-072's single-pass path: the calc's times appear in the document
        # -> the answer is grounded (the calc's value substitutes the number)
        monkeypatch.setenv("DOC_LOOP", "1")
        v, answer = l1b_guard(
            "How many hours between the autoclave run and the cabinet run?",
            "8.75 hours",
            "Autoclave run: 05:15",
            "hours_between('05:15', '14:00')",
            LAB_DOC,
        )
        assert v is None
        assert "8.75" in answer
        # an invented time (09:00 is not in the document) is vetoed
        v, _ = l1b_guard(
            "How many hours between the autoclave run and the cabinet run?",
            "8.75 hours",
            "Autoclave run: 05:15",
            "hours_between('09:00', '14:00')",
            LAB_DOC,
        )
        assert v == "time_operand_absent"

    def test_multifile_guard_vetoes_an_invented_time(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # the loop / multi-file path: the times must appear in the VERIFIED quotes
        monkeypatch.setenv("DOC_LOOP", "1")
        v, _ = multifile_guard(
            "How many hours between the autoclave run and the cabinet run?",
            "8.75 hours",
            [("lab.odt", "Autoclave run: 05:15")],
            "hours_between('09:00', '14:00')",
            {"lab.odt": LAB_DOC},
            file_names=["lab.odt"],
        )
        assert v == "time_operand_absent"
        v, answer = multifile_guard(
            "How many hours between the autoclave run and the cabinet run?",
            "8.75 hours",
            [
                ("lab.odt", "Autoclave run: 05:15"),
                ("lab.odt", "Biosafety cabinet 2: 14:00"),
            ],
            "hours_between('05:15', '14:00')",
            {"lab.odt": LAB_DOC},
            file_names=["lab.odt"],
        )
        assert v is None
        assert "8.75" in answer
