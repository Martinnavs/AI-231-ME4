"""Ticket 366: the bounded agentic loop as a CASCADE behind the single pass.

Everything here runs OFFLINE (fake model requests, fake context, fake search /
read tools; no relay, no paid calls, no sockets). Pins the ticket contract:

* flag semantics: ``DOC_LOOP`` default OFF, on only for 1/true/on/yes
  (case-insensitive, whitespace-tolerant - a typo is a rollback, not a new
  lane); ``DOC_LOOP_FORCE`` is a test-only parser-gate bypass.
* the CASCADE: step 0 (the single pass) accepted and passing its own checks
  returns UNCHANGED, with zero loop model calls; the loop enters only on a
  step-0 miss (or an accepted answer with ``quote_found is False``) AND a
  loop-eligible intent kind (multi_file / comparison / multi_hop / computed /
  aggregate - single_fact / chitchat / doc_plus_web never enter).
* the stop conditions, each: a verified-quote answer ("verified"); a step that
  adds no new file or segment, deduped by the (file, segment) set (ticket 384:
  a malformed model reply is an IMMEDIATE stop; a single no-progress tool step
  gets one transcript nudge and one more call - the model may answer from the
  context it already has - and two CONSECUTIVE no-progress steps still stop)
  ("no_new_segment"); the step budget (three model-proposal steps + one answer
  step, nudges and retries included; a tool call on the answer step is a stop)
  ("step_budget"); the wall-clock budget (a new step is refused when < 1.5 s
  remain, and an in-flight call that overruns it stops the loop)
  ("wall_clock").
* a stop without a verified answer returns the step-0 result (the honest
  miss), never a guess: an unverifiable quote is refused ("unverified_answer"
  - after ONE verbatim-quote retry, ticket 384: the retry answer runs the SAME
  verified-quote guards, so a second unverified answer, and a stubborn decoy,
  are still refused), a calc whose operands are not in the quotes is refused,
  and a decoy stays a miss.
* the trace: loop_entered / loop_steps / stop_reason / loop_s / calls ride on
  the side dict (DocResult untouched).
* the narration progress hook gets the existing kinds only
  ("file", "second_file", "compute", "verify").
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_loop as dl
from voice_pipeline.ask_documents import DocResult
from voice_pipeline.doc_reader import doc_loop_enabled, doc_loop_force
from voice_pipeline.intent_parser import parse_intent


@pytest.fixture(autouse=True)
def _no_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """No real network in these tests. The event loop's own AF_UNIX self-pipe
    (socketpair inside asyncio) is allowed; any IPv4/IPv6 socket is not."""

    class _NoNetSocket(socket.socket):
        def __init__(
            self,
            family: Any = socket.AF_INET,
            type: Any = socket.SOCK_STREAM,
            proto: int = 0,
            fileno: Any = None,
        ) -> None:
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError("no network sockets in ticket 366 tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


NOW = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))

FILE_A = "notes/alpha.txt"
FILE_B = "notes/beta.txt"
TEXT_A = "Alpha sensor report. The alpha sensor read 12.5 degrees on 2 May 2025."
TEXT_B = "Beta sensor report. The beta sensor read 40.0 volts on 28 November 2026."

#: the intent-kind questions (verified against the rules-only parser in
#: pipeline/tests/test_intent_parser_368.py's environment): multi_file /
#: aggregate / comparison / computed are loop-eligible; single_fact /
#: doc_plus_web never enter.
Q_TWO_FILE = (
    "What was the alpha sensor reading on 2 May 2025 and the beta sensor reading "
    "on 28 November 2026?"
)
Q_AGGREGATE = "Across the logged days, what was the average water temperature at the buoy?"
Q_COMPARISON = "Which is older, Dragan Vujkovic or Ivan Petrov?"
Q_COMPUTED = "What is the GDP per person in 2026?"
Q_SINGLE = "What is the population of Poland in 2026?"
Q_DOC_WEB = "Who built the buoy, and what company makes the sensor in that report?"

COMPARISON_TEXT_A = "Crew records. Dragan Vujkovic was born on 12 March 1944."
COMPARISON_TEXT_B = "Crew records. Ivan Petrov was born on 7 July 1954."


def _passage(file_: str, text: str, seg: str = "whole") -> dict[str, Any]:
    return {"source": file_, "id": f"{file_}#{seg}", "section": "", "page": None, "text": text}


def _seed() -> list[dict[str, Any]]:
    return [_passage(FILE_A, TEXT_A)]


class FakeRequest:
    """A scripted model: each reply is a raw string (the relay's JSON text); a
    reply callable may inspect the transcript. Records every payload."""

    def __init__(self, replies: Sequence[Any], *, delay_s: float = 0.0) -> None:
        self._replies: list[Any] = list(replies)
        self.calls: list[dict[str, Any]] = []
        self.delay_s = delay_s

    def __call__(
        self,
        system: str,
        content: str,
        schema: dict[str, Any] | None = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> Awaitable[str]:
        async def _run() -> str:
            self.calls.append(
                {
                    "system": system,
                    "content": content,
                    "schema": schema,
                    "thinking": thinking,
                    "max_output_tokens": max_output_tokens,
                }
            )
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            if not self._replies:
                raise AssertionError("the loop made more model calls than the script")
            reply = self._replies.pop(0)
            if callable(reply):
                return str(reply(content))
            return reply if isinstance(reply, str) else json.dumps(reply)

        return _run()


def _tool(name: str, **args: str) -> dict[str, Any]:
    return {"tool": {"name": name, "args": args}}


def _answer(
    status: str,
    answer: str,
    quotes: list[dict[str, str]],
    calc: str | None = None,
    comparison: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"status": status, "answer": answer, "quotes": quotes, "calc": calc}
    if comparison is not None:
        out["comparison"] = comparison
    return out


def _quotes_a_b() -> list[dict[str, str]]:
    return [
        {"file": FILE_A, "quote": "The alpha sensor read 12.5 degrees on 2 May 2025."},
        {"file": FILE_B, "quote": "The beta sensor read 40.0 volts on 28 November 2026."},
    ]


class FakeTools:
    """search_files / read_segments fakes. ``read`` maps a file to the passages
    it returns; a call-count suffix makes re-reads produce NEW segment ids
    (for the step-budget test) or the same id (for the no-new-segment test)."""

    def __init__(
        self,
        search: Sequence[str] = (),
        read: Mapping[str, Sequence[dict[str, Any]]] | None = None,
        *,
        fresh_reads: bool = False,
    ) -> None:
        self.search = list(search)
        self.read = dict(read) if read is not None else {}
        self.fresh_reads = fresh_reads
        self.search_calls: list[str] = []
        self.read_calls: list[tuple[str, str]] = []
        self._n = 0

    async def search_files(self, query: str) -> list[str]:
        self.search_calls.append(query)
        return list(self.search)

    async def read_segments(self, file_: str, query: str) -> list[dict[str, Any]]:
        self.read_calls.append((file_, query))
        segs = list(self.read.get(file_, []))
        if self.fresh_reads and segs:
            self._n += 1
            segs = [dict(p, id=f"{p['source']}#seg{self._n}") for p in segs]
        return segs


def _step0_miss() -> DocResult:
    return DocResult("none", sources=[FILE_A], calls=1)


def _run(
    question: str,
    step0: DocResult,
    *,
    replies: Sequence[Any],
    seed: list[dict[str, Any]] | None = None,
    search: Sequence[str] = (),
    read: Mapping[str, Sequence[dict[str, Any]]] | None = None,
    fresh_reads: bool = False,
    file_names: Sequence[str] = (FILE_A, FILE_B),
    now: datetime = NOW,
    budget_s: float = 60.0,
    elapsed_s: float = 0.0,
    card: Callable[[str], dict[str, Any] | None] | None = None,
    progress: Callable[[str, dict[str, Any]], None] | None = None,
    delay_s: float = 0.0,
) -> tuple[DocResult, dict[str, Any], FakeRequest, FakeTools]:
    tools = FakeTools(search, read, fresh_reads=fresh_reads)
    request = FakeRequest(replies, delay_s=delay_s)

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return list(seed if seed is not None else _seed())

    async def _go() -> tuple[DocResult, dict[str, Any]]:
        return await dl.cascade(
            question,
            step0,
            context=_ctx,
            request=request,  # type: ignore[arg-type]
            search_files=tools.search_files,
            read_segments=tools.read_segments,
            file_names=list(file_names),
            card=card,
            now=now,
            budget_s=budget_s,
            elapsed_s=elapsed_s,
            progress=progress,  # type: ignore[arg-type]
        )

    return (*asyncio.run(_go()), request, tools)


# --- 1. flag semantics (the codebase convention: on only for 1/true/on/yes) ------
def test_doc_loop_flag_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("DOC_LOOP", "DOC_LOOP_FORCE"):
        monkeypatch.delenv(var, raising=False)
    assert doc_loop_enabled() is False
    assert doc_loop_force() is False
    # a typo is a rollback, not a new lane
    for val in ("0", "off", "2", "", "false", "nope", "tru"):
        monkeypatch.setenv("DOC_LOOP", val)
        assert doc_loop_enabled() is False, val
    for val in ("1", "true", "TRUE", "On", "on ", "yes", "YES"):
        monkeypatch.setenv("DOC_LOOP", val)
        assert doc_loop_enabled() is True, val
    for val in ("0", "off", ""):
        monkeypatch.setenv("DOC_LOOP_FORCE", val)
        assert doc_loop_force() is False, val
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")
    assert doc_loop_force() is True


# --- 2. the kind gate (the parser decides, the code enforces) ---------------------
def test_loop_eligible_kinds() -> None:
    assert parse_intent(Q_TWO_FILE, [FILE_A, FILE_B])["kind"] == "multi_file"
    assert parse_intent(Q_AGGREGATE, [FILE_A, FILE_B])["kind"] == "aggregate"
    assert parse_intent(Q_COMPARISON, [FILE_A, FILE_B])["kind"] == "comparison"
    assert parse_intent(Q_COMPUTED, [FILE_A, FILE_B])["kind"] == "computed"
    assert parse_intent(Q_SINGLE, [FILE_A, FILE_B])["kind"] == "single_fact"
    assert parse_intent(Q_DOC_WEB, [FILE_A, FILE_B])["kind"] == "doc_plus_web"

    assert (
        frozenset({"multi_file", "comparison", "multi_hop", "computed", "aggregate"})
        == dl.LOOP_ELIGIBLE_KINDS
    )
    for q in (Q_TWO_FILE, Q_AGGREGATE, Q_COMPARISON, Q_COMPUTED):
        assert dl.loop_eligible(q, [FILE_A, FILE_B]) is True, q
    for q in (Q_SINGLE, Q_DOC_WEB):
        assert dl.loop_eligible(q, [FILE_A, FILE_B]) is False, q


# --- 3. step 0 answered -> returned unchanged, zero loop calls --------------------
def test_step0_accepted_returns_unchanged() -> None:
    step0 = DocResult(
        "accepted",
        spoken="From your documents: 38.5 million.",
        answer="38.5 million",
        file=FILE_A,
        sources=[FILE_A],
        calls=1,
        quote_found=True,
    )
    result, trace, request, tools = _run(Q_AGGREGATE, step0, replies=[])
    assert result is step0
    assert request.calls == []
    assert tools.search_calls == [] and tools.read_calls == []
    assert trace == {
        "loop_entered": False,
        "loop_steps": 0,
        "stop_reason": None,
        "loop_s": 0.0,
        "calls": 1,
    }


def test_step0_web_or_timeout_never_enters() -> None:
    for status in ("web", "timeout"):
        step0 = DocResult(status, sources=[FILE_A], calls=1)
        result, trace, request, _ = _run(Q_AGGREGATE, step0, replies=[])
        assert result is step0
        assert request.calls == []
        assert trace["loop_entered"] is False
        assert trace["stop_reason"] is None


# --- 4. loop entry: step-0 miss + eligible kind -----------------------------------
def test_step0_accepted_quote_missing_enters() -> None:
    # an accepted answer whose soft quote check failed (single mode): the loop
    # gets its shot (the question is loop-eligible)
    step0 = DocResult(
        "accepted",
        spoken="s",
        answer="a",
        file=FILE_A,
        sources=[FILE_A],
        calls=1,
        quote_found=False,
    )
    # ticket 384: the first unverified answer gets one verbatim-quote retry;
    # the second "none" is the stop
    result, trace, request, _ = _run(
        Q_AGGREGATE,
        step0,
        replies=[{"status": "none", "answer": ""}, {"status": "none", "answer": ""}],
    )
    assert trace["loop_entered"] is True
    assert len(request.calls) == 2
    assert trace["stop_reason"] == "unverified_answer"


def test_ineligible_kind_does_not_enter() -> None:
    step0 = _step0_miss()
    result, trace, request, _ = _run(Q_SINGLE, step0, replies=[])
    assert result is step0
    assert request.calls == []
    assert trace["loop_entered"] is False
    assert trace["stop_reason"] == "not_eligible"


def test_doc_plus_web_never_enters() -> None:
    result, trace, request, _ = _run(Q_DOC_WEB, _step0_miss(), replies=[])
    assert request.calls == []
    assert trace["stop_reason"] == "not_eligible"


def test_force_bypasses_only_the_parser_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")
    # single_fact is normally excluded; the forced loop runs...
    # (ticket 384: the "none" answer gets one retry, so the loop makes two
    # calls before the unverified stop)
    result, trace, request, _ = _run(
        Q_SINGLE,
        _step0_miss(),
        replies=[{"status": "none", "answer": ""}, {"status": "none", "answer": ""}],
    )
    assert trace["loop_entered"] is True
    assert len(request.calls) == 2
    # ...but it NEVER bypasses step 0: an answered question still returns at 0
    step0 = DocResult(
        "accepted", spoken="s", answer="a", file=FILE_A, sources=[FILE_A], calls=1, quote_found=True
    )
    result2, trace2, request2, _ = _run(Q_SINGLE, step0, replies=[])
    assert result2 is step0
    assert request2.calls == []
    assert trace2["loop_entered"] is False


def test_wall_clock_refuses_entry() -> None:
    # budget_s - elapsed_s < 1.5: the loop may not even start (no model call)
    result, trace, request, _ = _run(
        Q_AGGREGATE, _step0_miss(), replies=[], budget_s=6.0, elapsed_s=5.0
    )
    assert request.calls == []
    assert trace["loop_entered"] is False
    assert trace["stop_reason"] == "wall_clock"


# --- 5. the verified win (read the second file, answer with both quotes) ----------
def test_handover_reads_the_directory_before_the_model() -> None:
    directory = "operations/branch_directory.docx"
    profile = "River Street is the largest North region branch, with 18 staff."
    result, trace, request, tools = _run(
        "I'm taking over the biggest North branch on Monday. What should I do in my first week?",
        _step0_miss(),
        file_names=[FILE_A, directory],
        read={directory: [_passage(directory, profile)]},
        replies=[
            _answer(
                "answer",
                "River Street has 18 staff. Monday: meet the branch team.",
                [{"file": directory, "quote": profile}],
            )
        ],
    )
    assert tools.read_calls == [(directory, "largest")]
    assert trace["stop_reason"] == "verified"
    assert result.file == directory
    assert len(request.calls) == 1
    assert "Start by identifying the site" in request.calls[0]["content"]
    assert request.calls[0]["content"].index(profile) < request.calls[0]["content"].index(TEXT_A)


def test_verified_win_reads_second_file() -> None:
    reply = _answer("answer", "12.5 degrees and 40.0 volts", _quotes_a_b())
    result, trace, request, tools = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta sensor volts"),
            reply,
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted"
    assert trace["stop_reason"] == "verified"
    assert trace["loop_entered"] is True
    assert trace["loop_steps"] == 2
    assert trace["calls"] == 3  # step 0 (1) + the loop's two calls
    assert tools.read_calls == [(FILE_B, "beta sensor volts")]
    assert result.file == FILE_A
    assert set(result.quotes) == {q["quote"] for q in _quotes_a_b()}
    assert result.quote_found is True
    # the loop's system prompt carries the tool contract; the seed document
    # (step 0's context) is in the first user message
    assert "search_files" in request.calls[0]["system"]
    assert "read_segments" in request.calls[0]["system"]
    assert "### FILE: notes/alpha.txt" in request.calls[0]["content"]
    # the tool result rides on the transcript of the next call
    assert "Tool result (read_segments)" in request.calls[1]["content"]
    assert TEXT_B in request.calls[1]["content"]


def test_calc_verified_win() -> None:
    reply = _answer("answer", "27.5", _quotes_a_b(), calc="40.0 - 12.5")
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _tool("calc", expr="40.0 - 12.5"),
            reply,
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted"
    assert trace["stop_reason"] == "verified"
    assert trace["loop_steps"] == 3
    assert "Tool result (calc)" in request.calls[2]["content"]
    assert "27.5" in request.calls[2]["content"]


def test_comparison_resolved_in_code() -> None:
    # the comparison answer carries the two-operand object; CODE picks the
    # winner (the same guards as finalize_multifile_answer / ticket 367 stage 2)
    op_a = {
        "entity": "Dragan Vujkovic",
        "value": "12 March 1944",
        "file": FILE_A,
        "quote": "Dragan Vujkovic was born on 12 March 1944.",
    }
    op_b = {
        "entity": "Ivan Petrov",
        "value": "7 July 1954",
        "file": FILE_B,
        "quote": "Ivan Petrov was born on 7 July 1954.",
    }
    reply = _answer(
        "answer",
        "Dragan Vujkovic",
        [op_a, op_b],
        comparison={
            "kind": "older",
            "operands": [op_a, op_b],
        },
    )
    result, trace, request, _ = _run(
        Q_COMPARISON,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="Ivan Petrov born"),
            reply,
        ],
        seed=[_passage(FILE_A, COMPARISON_TEXT_A)],
        read={FILE_B: [_passage(FILE_B, COMPARISON_TEXT_B)]},
    )
    assert result.status == "accepted", (result.status, result.rejected)
    assert trace["stop_reason"] == "verified"
    assert "Dragan Vujkovic" in (result.spoken or "")


# --- 6. the stop conditions --------------------------------------------------------
def test_no_new_segment_on_reread() -> None:
    # re-reading the seed file: the (file, segment) set already has it AND the
    # window carries the text the loop already has - a no-progress re-read.
    # ticket 384: ONE no-progress step gets a transcript nudge and one more
    # call; two CONSECUTIVE still stop with the same stop reason.
    result, trace, request, tools = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_A, query="alpha degrees"),
            _tool("read_segments", file=FILE_A, query="alpha degrees again"),
        ],
        read={FILE_A: [_passage(FILE_A, TEXT_A)]},
    )
    assert result.status == "none"
    assert trace["stop_reason"] == "no_new_segment"
    assert trace["loop_steps"] == 2
    assert tools.read_calls == [(FILE_A, "alpha degrees"), (FILE_A, "alpha degrees again")]
    # the nudge told the model the re-read added nothing
    assert "no new segments" in request.calls[1]["content"]


def test_no_new_segment_on_known_search() -> None:
    # a search that only surfaces the seed file adds no new file (ticket 384:
    # one no-progress step gets a nudge; the second consecutive one stops)
    result, trace, request, tools = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("search_files", query="alpha beta sensor"),
            _tool("search_files", query="alpha beta sensor again"),
        ],
        search=[FILE_A],
    )
    assert trace["stop_reason"] == "no_new_segment"
    assert trace["loop_steps"] == 2
    assert tools.search_calls == ["alpha beta sensor", "alpha beta sensor again"]
    assert "no new files" in request.calls[1]["content"]


def test_unknown_file_is_no_progress() -> None:
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file="notes/gamma.txt", query="gamma"),
            _tool("read_segments", file="notes/gamma.txt", query="gamma again"),
        ],
    )
    assert result.status == "none"
    assert trace["stop_reason"] == "no_new_segment"
    assert trace["loop_steps"] == 2
    assert len(request.calls) == 2
    # the nudge told the model the file does not exist
    assert "file not found" in request.calls[1]["content"]


def test_reread_bringing_new_text_is_progress() -> None:
    # ticket 384, class A (computed from two files): a page-less file's window
    # id does NOT change with the query, so a re-read of a known (file, id)
    # used to stop "no_new_segment" before the second table's row was ever
    # read. Content-aware dedupe: the same (file, id) with DIFFERENT text is
    # progress (the loop gains the new window); identical text is still a
    # no-progress re-read (test_no_new_segment_on_reread).
    TEXT_A_ROW = "GDP per person for 2022: 18,891.21 dollars."
    other_window = {
        "source": FILE_A,
        "id": f"{FILE_A}#whole",  # the SAME (file, id) the seed already has
        "section": "",
        "page": None,
        "text": TEXT_A_ROW,
    }
    reply = _answer(
        "answer",
        "18,891.21",
        [{"file": FILE_A, "quote": "GDP per person for 2022: 18,891.21 dollars."}],
    )
    result, trace, request, tools = _run(
        Q_COMPUTED,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_A, query="GDP per person 2022"),
            reply,
        ],
        seed=[_passage(FILE_A, TEXT_A)],
        read={FILE_A: [other_window]},
    )
    assert result.status == "accepted", (result.status, result.rejected)
    assert trace["stop_reason"] == "verified"
    assert trace["loop_steps"] == 2
    assert tools.read_calls == [(FILE_A, "GDP per person 2022")]
    # the new window's text reached the model on the answer call
    assert TEXT_A_ROW in request.calls[1]["content"]


def test_unverified_answer_retry_can_verify() -> None:
    # ticket 384: the model may have had the facts in hand but a non-verbatim
    # quote - the first answer is vetoed, the ONE retry's answer verifies
    # (same guards, so only a genuinely verbatim quote passes)
    bad = _answer(
        "answer",
        "12.5 degrees",
        [
            {
                "file": FILE_A,
                "quote": "The alpha sensor read twelve and a half degrees on 2 May 2025.",
            }
        ],
    )
    good = _answer(
        "answer",
        "12.5 degrees",
        [{"file": FILE_A, "quote": "The alpha sensor read 12.5 degrees on 2 May 2025."}],
    )
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[bad, good],
    )
    assert result.status == "accepted", (result.status, result.rejected)
    assert trace["stop_reason"] == "verified"
    assert trace["loop_steps"] == 2
    # the retry was told the quotes must be verbatim
    assert "verbatim" in request.calls[1]["content"]


def test_flat_tool_arg_form_is_a_tool_call() -> None:
    # ticket 384, class B (bridge-entity two-hop): the model occasionally omits
    # the "args" wrapper - {"tool": {"name", "file", "query"}} flat. That is
    # still a tool call (the remaining keys are the arguments), not a
    # malformed final answer: the read runs and the loop continues.
    flat = {"tool": {"name": "read_segments", "file": FILE_B, "query": "beta volts"}}
    reply = _answer(
        "answer",
        "40.0 volts",
        [{"file": FILE_B, "quote": "The beta sensor read 40.0 volts on 28 November 2026."}],
    )
    result, trace, request, tools = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[flat, reply],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted", (result.status, result.rejected)
    assert trace["stop_reason"] == "verified"
    # the flat call was EXECUTED (before 384 it was read as a final answer and
    # stopped "unverified_answer" without a single tool run)
    assert tools.read_calls == [(FILE_B, "beta volts")]
    assert TEXT_B in request.calls[1]["content"]


def test_step_budget_stops_at_three_proposals_plus_answer() -> None:
    # four model calls: read B (new), search (new file C), read B again (a
    # fresh window), then a TOOL call on the answer step -> step_budget
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _tool("search_files", query="gamma"),
            _tool("read_segments", file=FILE_B, query="beta volts again"),
            _tool("read_segments", file=FILE_B, query="one more"),
        ],
        fresh_reads=True,
        search=[FILE_A, FILE_B, "notes/gamma.txt"],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
        file_names=(FILE_A, FILE_B, "notes/gamma.txt"),
    )
    assert result.status == "none"
    assert trace["stop_reason"] == "step_budget"
    assert trace["loop_steps"] == 4  # 3 proposals + the (refused) answer-step tool call
    assert len(request.calls) == 4
    assert dl.LOOP_MAX_PROPOSAL_STEPS == 3


def test_wall_clock_mid_loop() -> None:
    # 6 s budget, 4.4 s already elapsed; each call takes 0.2 s: the second step
    # is refused (< 1.5 s left)
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _tool("read_segments", file=FILE_B, query="never reached"),
        ],
        delay_s=0.2,
        budget_s=6.0,
        elapsed_s=4.4,
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
        fresh_reads=True,
    )
    assert trace["stop_reason"] == "wall_clock"
    assert trace["loop_steps"] == 1
    assert len(request.calls) == 1


def test_inflight_call_overrunning_the_budget_stops() -> None:
    # remaining 1.6 s at the call; the call takes 3 s -> the wait_for timeout
    # fires inside the loop
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=["never returned"],
        delay_s=3.0,
        budget_s=6.0,
        elapsed_s=4.4,
    )
    assert trace["stop_reason"] == "wall_clock"
    assert trace["loop_steps"] == 1
    assert len(request.calls) == 1


def test_inflight_call_is_cut_before_the_caller_budget() -> None:
    # the loop must hand step 0 back BEFORE the caller's own outer timeout fires
    budget = 2.5
    result, trace, _request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=["never returned"],
        delay_s=10.0,
        budget_s=budget,
        elapsed_s=0.0,
    )
    assert trace["stop_reason"] == "wall_clock"
    assert trace["loop_s"] <= budget - dl.LOOP_TIMEOUT_MARGIN_S + 0.2


def test_relay_error_mid_loop_keeps_step0() -> None:
    async def _boom(*_a: Any, **_k: Any) -> str:
        raise RuntimeError("the relay went away")

    result, trace = (lambda: _run_with_request(Q_TWO_FILE, _step0_miss(), _boom))()
    assert result.status == "none"
    assert trace["stop_reason"] == "error"
    assert trace["loop_entered"] is True


def _run_with_request(
    question: str, step0: DocResult, request: Callable[..., Awaitable[str]]
) -> tuple[DocResult, dict[str, Any]]:
    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return _seed()

    async def _search(_q: str) -> list[str]:
        return []

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    async def _go() -> tuple[DocResult, dict[str, Any]]:
        return await dl.cascade(
            question,
            step0,
            context=_ctx,
            request=request,  # type: ignore[arg-type]
            search_files=_search,
            read_segments=_read,
            file_names=[FILE_A, FILE_B],
            now=NOW,
            budget_s=60.0,
            elapsed_s=0.0,
        )

    return asyncio.run(_go())


# --- 7. malformed replies and unverified answers ----------------------------------
def test_malformed_reply_is_no_progress() -> None:
    result, trace, request, _ = _run(Q_TWO_FILE, _step0_miss(), replies=["this is not json at all"])
    assert result.status == "none"
    assert trace["stop_reason"] == "no_new_segment"
    assert trace["loop_steps"] == 1
    assert len(request.calls) == 1


def test_json_array_reply_is_no_progress() -> None:
    result, trace, request, _ = _run(Q_TWO_FILE, _step0_miss(), replies=[["a", "b"]])
    assert trace["stop_reason"] == "no_new_segment"
    assert len(request.calls) == 1


def test_unverified_quote_returns_step0() -> None:
    # the model cites a file it never read: the per-file guard vetoes
    # (ticket 384: the vetoed answer gets one verbatim-quote retry; a second
    # unverified answer still stops - the step-0 miss stands)
    reply = _answer(
        "answer",
        "40.0 volts",
        [{"file": FILE_B, "quote": "The beta sensor read 99.9 volts on 1 January 2020."}],
    )
    result, trace, request, _ = _run(Q_AGGREGATE, _step0_miss(), replies=[reply, reply])
    assert result.status == "none"
    assert trace["stop_reason"] == "unverified_answer"
    assert len(request.calls) == 2
    # the retry was told to quote verbatim
    assert "verbatim" in request.calls[1]["content"]


def test_decoy_stays_a_miss() -> None:
    # the files never state the asked fact; a fabricated quote must not become
    # an answer (the honest miss stands, decoys stay refused - ticket 384's
    # retry runs the SAME guards, so a stubborn decoy answer is still refused)
    reply = _answer(
        "answer",
        "40.0 volts",
        [{"file": FILE_B, "quote": "the salinity was 40.0 everywhere"}],
    )
    result, trace, request, _ = _run(Q_AGGREGATE, _step0_miss(), replies=[reply, reply])
    assert result.status == "none"
    assert trace["stop_reason"] == "unverified_answer"
    assert len(request.calls) == 2


def test_calc_operand_absent_is_refused() -> None:
    reply = _answer("answer", "31.0", _quotes_a_b(), calc="40.0 - 9.0")
    # ticket 384: the vetoed calc answer gets one retry; the repeated veto is
    # the stop
    result, trace, _, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta volts"),
            reply,
            reply,
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "none"
    assert trace["stop_reason"] == "unverified_answer"


def test_status_none_reply_is_unverified() -> None:
    result, trace, _, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[{"status": "none", "answer": ""}, {"status": "none", "answer": ""}],
    )
    assert result.status == "none"
    assert trace["stop_reason"] == "unverified_answer"


# --- 8. search_files tool behaviour -------------------------------------------------
def test_search_capped_at_three_and_deduped() -> None:
    reply = _answer(
        "answer",
        "12.5 degrees",
        [{"file": FILE_A, "quote": "The alpha sensor read 12.5 degrees on 2 May 2025."}],
    )
    result, trace, request, tools = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("search_files", query="alpha beta gamma delta"),
            reply,
        ],
        search=[FILE_A, FILE_B, FILE_B, "notes/gamma.txt", "notes/delta.txt"],
        read={},
        file_names=[FILE_A, FILE_B, "notes/gamma.txt", "notes/delta.txt"],
    )
    # the answer verifies from the seed text alone; the search added files
    assert trace["stop_reason"] == "verified"
    shown = request.calls[1]["content"]
    assert FILE_B in shown
    assert "notes/gamma.txt" in shown
    # capped at three: delta is never shown
    assert "notes/delta.txt" not in shown


def test_search_with_no_new_files_is_no_progress() -> None:
    # both files already in the seed: a search that surfaces them adds nothing
    # (ticket 384: one no-progress step gets a nudge; the second stops)
    result, trace, _, _ = _run(
        Q_TWO_FILE,
        DocResult("none", sources=[FILE_A, FILE_B], calls=1),
        replies=[
            _tool("search_files", query="nothing new"),
            _tool("search_files", query="nothing new again"),
        ],
        seed=[_passage(FILE_A, TEXT_A), _passage(FILE_B, TEXT_B)],
        search=[FILE_B, FILE_B],
    )
    assert trace["stop_reason"] == "no_new_segment"
    assert trace["loop_steps"] == 2


# --- 9. calc tool behaviour ---------------------------------------------------------
def test_calc_duplicate_expr_is_no_progress() -> None:
    # ticket 384: the FIRST "1 + 1" is progress (the loop runs it); the
    # duplicate gets a nudge; the second duplicate in a row stops
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("calc", expr="1 + 1"),
            _tool("calc", expr="1 + 1"),
            _tool("calc", expr="1 + 1"),
        ],
    )
    assert trace["stop_reason"] == "no_new_segment"
    assert trace["loop_steps"] == 3
    assert "calc already done" in request.calls[2]["content"]


def test_calc_error_reply_shown_to_model() -> None:
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("calc", expr="__import__('os').system('id')"),
            _tool("read_segments", file=FILE_B, query="beta"),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert "calc error" in request.calls[1]["content"]
    # the calc error is NOT a stop: the loop may still make progress


# --- 10. narration: existing kinds only ---------------------------------------------
def test_progress_kinds_are_the_existing_ones() -> None:
    events: list[tuple[str, dict[str, Any]]] = []
    reply = _answer("answer", "27.5", _quotes_a_b(), calc="40.0 - 12.5")
    _, _, _, tools = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _tool("calc", expr="40.0 - 12.5"),
            reply,
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
        progress=lambda kind, detail: events.append((kind, detail)),
    )
    kinds = [k for k, _ in events]
    assert set(kinds) <= {"file", "second_file", "compute", "verify"}
    assert "second_file" in kinds  # B is new (the seed had A already narrated)
    assert "compute" in kinds
    assert kinds[-1] == "verify"


def test_progress_empty_when_no_new_file() -> None:
    events: list[str] = []
    _run(
        Q_TWO_FILE,
        _step0_miss(),
        # ticket 384: the no-progress nudge narrates nothing either - the stop
        # (two consecutive no-progress re-reads) stays silent
        replies=[
            _tool("read_segments", file=FILE_A, query="alpha"),
            _tool("read_segments", file=FILE_A, query="alpha again"),
        ],
        read={FILE_A: [_passage(FILE_A, TEXT_A)]},
        progress=lambda kind, detail: events.append(kind),
    )
    assert events == []  # a no-progress stop narrates nothing


# --- 11. reply parsing (the loop's tool names only) ---------------------------------
def test_parse_loop_reply() -> None:
    assert dl.parse_loop_reply(
        {"tool": {"name": "read_segments", "args": {"file": "x", "query": "y"}}}
    ) == {"name": "read_segments", "args": {"file": "x", "query": "y"}}
    # an arm-B tool name is NOT a loop tool
    assert dl.parse_loop_reply({"tool": {"name": "read_file", "args": {}}}) is None
    assert dl.parse_loop_reply({"tool": {"name": "search_files", "args": "not a dict"}}) is None
    # ticket 384: the "args" wrapper may be omitted - the remaining keys are
    # the arguments; a present-but-malformed "args" is still malformed
    assert dl.parse_loop_reply({"tool": {"name": "read_segments", "file": "x", "query": "y"}}) == {
        "name": "read_segments",
        "args": {"file": "x", "query": "y"},
    }
    # an empty flat form (name only, no arguments) is still a malformed call
    assert dl.parse_loop_reply({"tool": {"name": "read_segments"}}) is None
    assert dl.parse_loop_reply({"tool": "search_files"}) is None
    assert dl.parse_loop_reply({"status": "answer", "answer": "x"}) is None
    assert dl.parse_loop_reply("raw string") is None
    assert dl.parse_loop_reply(None) is None


# --- 12. the trace shape --------------------------------------------------------------
def test_trace_shape_and_calls_accounting() -> None:
    result, trace, request, _ = _run(
        Q_TWO_FILE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta"),
            _answer(
                "answer",
                "40.0 volts",
                [{"file": FILE_B, "quote": "The beta sensor read 40.0 volts on 28 November 2026."}],
            ),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert set(trace) == {"loop_entered", "loop_steps", "stop_reason", "loop_s", "calls"}
    assert trace["loop_entered"] is True
    assert trace["loop_steps"] == len(request.calls) == 2
    assert trace["calls"] == 3  # step 0's 1 call + the loop's 2
    assert trace["loop_s"] >= 0.0
    # DocResult is untouched by the loop: the loop's fields are not on it
    assert not hasattr(result, "loop_trace")


# --- 13. the PRODUCTION wiring: the wholedoc lane's cascade over the MCP surface -----
def test_agent_server_wholedoc_cascade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """agent_server's wholedoc lane runs the SAME cascade: step 0 (read_documents
    spied), then on a miss the loop's model calls go through the server's
    doc_json_request and its tools through the MCP surface (call_tool:
    doc_context / search_docs). Flag on, narration off."""
    import voice_pipeline.agent_server as agent_server_mod
    from voice_pipeline.agent_server import AgentServer

    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)
    monkeypatch.setenv("DOC_LOOP", "1")

    step0_seen: dict[str, Any] = {}

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        step0_seen["kwargs"] = kwargs
        return DocResult("none", sources=[FILE_A], calls=1)

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    loop_calls: list[str] = []

    async def loop_request(system: str, content: str, schema: Any = None, **kw: Any) -> str:
        loop_calls.append(content)
        if len(loop_calls) == 1:
            assert "search_files" in system  # the loop's system prompt
            return json.dumps(
                {
                    "tool": {
                        "name": "read_segments",
                        "args": {"file": FILE_B, "query": "beta reading"},
                    }
                }
            )
        return json.dumps(_answer("answer", "12.5 degrees and 40.0 volts", _quotes_a_b()))

    tool_calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        tool_calls.append((name, dict(args)))
        if name == "doc_context":
            # the seed (step 0's context) or the loop's read of the NAMED file
            # (the anchored query starts with the file's own name)
            q = str(args.get("query") or "")
            text = TEXT_B if FILE_B in q else TEXT_A
            src = FILE_B if FILE_B in q else FILE_A
            return [
                {"source": src, "id": f"{src}#whole", "section": "", "page": None, "text": text}
            ]
        if name == "search_docs":
            return [{"source": FILE_B, "text": TEXT_B}]
        raise AssertionError(f"unexpected tool {name}")

    server = AgentServer(object(), [], tmp_path / "loop_spy.jsonl", doc_json_request=loop_request)
    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    agent_server_mod.doc_route.set_cached_files(server, [FILE_A, FILE_B])

    async def _go() -> DocResult:
        return await server._ask_docs(Q_TWO_FILE, "", NOW, None)

    result = asyncio.run(_go())
    # step 0 ran unchanged (no progress hook: narration off), then the loop
    # entered (multi_file is loop-eligible) and WON with a verified answer
    assert "progress" not in step0_seen["kwargs"]
    assert result.status == "accepted", (result.status, result.rejected)
    assert len(loop_calls) == 2
    # the loop's read_segments went through the MCP surface, anchored on the
    # file's own name (the ranking's name channel)
    reads = [a for n, a in tool_calls if n == "doc_context" and FILE_B in str(a.get("query"))]
    assert reads and str(reads[0]["query"]).startswith(FILE_B)
    # the verified two-quote answer
    assert "12.5 degrees" in (result.spoken or "") and "40.0 volts" in (result.spoken or "")


def test_parse_tool_reply_maps_expr_to_query_for_search_and_read() -> None:
    from voice_pipeline.doc_reader import parse_tool_reply

    got = parse_tool_reply(
        {"tool": {"name": "read_segments", "args": {"file": "a.csv", "expr": "Pakistan"}}},
        ("search_files", "read_segments", "calc"),
    )
    assert got == {"name": "read_segments", "args": {"file": "a.csv", "query": "Pakistan"}}
    calc = parse_tool_reply(
        {"tool": {"name": "calc", "args": {"expr": "1 + 2"}}},
        ("search_files", "read_segments", "calc"),
    )
    assert calc == {"name": "calc", "args": {"expr": "1 + 2"}}


def test_loop_schema_spells_out_tool_args_and_allows_tool_status() -> None:
    props = dl.LOOP_SCHEMA["properties"]
    assert set(props["tool"]["properties"]["args"]["properties"]) == {"query", "file", "expr"}
    assert "tool" in props["status"]["enum"]
