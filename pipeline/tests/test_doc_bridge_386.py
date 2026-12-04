"""Ticket 386: the code-driven BRIDGE HOP for ``multi_hop`` questions (flag
``DOC_BRIDGE_HOP``, default OFF; only effective when ``DOC_LOOP`` is on).

Everything here runs OFFLINE (fake model requests, fake context, fake search /
read tools; no relay, no paid calls, no sockets). Pins the ticket contract:

* flag semantics: ``DOC_BRIDGE_HOP`` default OFF, on only for 1/true/on/yes
  (a typo is a rollback); it only has an effect when ``DOC_LOOP`` is on
  (``DOC_BRIDGE_HOP`` alone changes nothing - the cascade is byte-identical);
  the explicit ``bridge_hop=`` cascade parameter (the ci_gate wiring) is
  taken as-is (its caller already applied the DOC_LOOP condition).
* entry: step 0 missed (``step0_missed``) AND the intent parser's kind is
  ``multi_hop`` (``DOC_LOOP_FORCE`` bypasses the kind gate exactly like the
  loop's parser gate). Step 0 answered, or a non-multi_hop kind: no bridge
  call, the pre-386 path runs unchanged (no bridge keys on the trace).
* call A: the model extracts ``{"bridge", "bridge_quote", "second_query"}``;
  CODE verifies ``bridge_quote`` is verbatim in the seed text (the hard
  ``quote_verbatim`` check). ``bridge`` null, a missing/absent quote, or a
  non-verbatim quote falls THROUGH to the existing free loop (no behaviour
  change versus today); a malformed reply falls through too.
* the code step: ``search_files(second_query)`` (the existing tool) -> up to
  TWO files that are NOT already the seed file; ``read_segments(file,
  second_query)`` for each. A second hop with no new file/text falls through.
* call B: the SAME verified-answer contract as the loop (the arm-A multi-file
  reader prompt / ``READER_SCHEMA_MULTIFILE`` via ``finalize_multifile_
  answer``): one verbatim quote per fact from the file it came from. A
  verified answer lands (stop_reason "verified"); an unverified one - and a
  stubborn decoy - is the step-0 honest miss (never a guess; no fall-through
  after call B).
* bounds: exactly <= 2 model calls for the bridge; the wall clock uses the
  loop's existing margin (``LOOP_TIMEOUT_MARGIN_S``) and
  ``LOOP_MIN_REMAINING_S`` (entry refusal, an in-flight call cut before the
  caller's budget, a refused call B).
* the trace: additive keys (``bridge_entered``, ``bridge_verified``,
  ``bridge_stop_reason``, ``bridge_calls``, ``bridge_s``); flag off the trace
  is byte-identical (exactly the five loop keys); the bridge's model calls
  count into the trace's total ``calls`` (and the loop's answer DocResult).
* the seed is fetched ONCE (the bridge stage and the free loop share it - no
  duplicate retrieval).
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

import pytest

from test_doc_loop_366 import (  # noqa: F401 - shared offline fakes
    FILE_A,
    FILE_B,
    NOW,
    TEXT_B,
    FakeRequest,
    FakeTools,
    _answer,
    _passage,
    _quotes_a_b,
    _seed,
    _step0_miss,
    _tool,
)
from voice_pipeline import doc_bridge as db
from voice_pipeline import doc_loop as dl
from voice_pipeline.ask_documents import DocResult
from voice_pipeline.doc_reader import doc_bridge_hop_enabled
from voice_pipeline.intent_parser import parse_intent

#: a ticket 386 bridge question: names a thing in one file (via the seed
#: text) and asks about a value that lives in another. Parsed ``multi_hop``
#: by the rules-only intent parser (verified in this file's
#: test_bridge_entry_kinds).
Q_BRIDGE = (
    "Neuquen is the capital of a province in a certain country. What was that "
    "country's beta reading on 28 November 2026?"
)


@pytest.fixture(autouse=True)
def _no_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """No real network in these tests (the ticket 366 tests' guard)."""

    class _NoNetSocket(socket.socket):
        def __init__(
            self,
            family: Any = socket.AF_INET,
            type: Any = socket.SOCK_STREAM,
            proto: int = 0,
            fileno: Any = None,
        ) -> None:
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError("no network sockets in ticket 386 tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


@pytest.fixture(autouse=True)
def _clean_bridge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bridge flags start OFF in every test (a stray env var would flip the
    cascade; the ticket's default-OFF contract)."""
    for var in ("DOC_BRIDGE_HOP", "DOC_LOOP", "DOC_LOOP_FORCE"):
        monkeypatch.delenv(var, raising=False)


def _bridge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the bridge ON the env way (DOC_BRIDGE_HOP requires DOC_LOOP)."""
    monkeypatch.setenv("DOC_BRIDGE_HOP", "1")
    monkeypatch.setenv("DOC_LOOP", "1")


def _bridge_reply(
    bridge: str | None = "Alpha",
    quote: str | None = "The alpha sensor read 12.5 degrees on 2 May 2025.",
    second_query: str | None = "beta reading 28 November 2026",
) -> dict[str, Any]:
    """The call-A reply. The default quote is verbatim in the SEED text
    (TEXT_A) - the code verifies it against the seed, not the second file."""
    return {"bridge": bridge, "bridge_quote": quote, "second_query": second_query}


def _two_file_answer() -> dict[str, Any]:
    return _answer("answer", "12.5 degrees and 40.0 volts", _quotes_a_b())


def _run_bridge(
    monkeypatch: pytest.MonkeyPatch,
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
    explicit_bridge: bool | None = None,
    context_calls: list[None] | None = None,
) -> tuple[DocResult, dict[str, Any], FakeRequest, FakeTools]:
    """The cascade with the bridge stage wired (env flags or the explicit
    ``bridge_hop`` parameter). ``context_calls`` records how often the seed
    retrieval ran (the no-duplicate-retrieval pin)."""
    tools = FakeTools(search, read, fresh_reads=fresh_reads)
    request = FakeRequest(replies, delay_s=delay_s)

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        if context_calls is not None:
            context_calls.append(None)
        return list(seed if seed is not None else _seed())

    async def _go() -> tuple[DocResult, dict[str, Any]]:
        kwargs: dict[str, Any] = {}
        if explicit_bridge is not None:
            kwargs["bridge_hop"] = explicit_bridge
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
            **kwargs,
        )

    return (*asyncio.run(_go()), request, tools)


# --- 1. flag semantics -----------------------------------------------------------
def test_bridge_flag_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    # default OFF, and OFF when DOC_LOOP is off (DOC_BRIDGE_HOP alone changes
    # nothing - the bridge is a stage INSIDE the DOC_LOOP cascade)
    assert doc_bridge_hop_enabled() is False
    monkeypatch.setenv("DOC_BRIDGE_HOP", "1")
    assert doc_bridge_hop_enabled() is False  # DOC_LOOP off: no effect
    monkeypatch.setenv("DOC_LOOP", "1")
    assert doc_bridge_hop_enabled() is True
    # a typo is a rollback, not a new lane
    for val in ("0", "off", "2", "", "false", "nope", "tru"):
        monkeypatch.setenv("DOC_BRIDGE_HOP", val)
        assert doc_bridge_hop_enabled() is False, val
    for val in ("1", "true", "TRUE", "On", "on ", "yes", "YES"):
        monkeypatch.setenv("DOC_BRIDGE_HOP", val)
        assert doc_bridge_hop_enabled() is True, val
    # DOC_LOOP itself must be on for the flag to mean anything
    monkeypatch.setenv("DOC_BRIDGE_HOP", "1")
    for val in ("0", "off", "", "nope"):
        monkeypatch.setenv("DOC_LOOP", val)
        assert doc_bridge_hop_enabled() is False, val


def test_bridge_entry_kinds() -> None:
    # the bridge's kind gate: multi_hop only (the loop's parser gate is
    # broader: multi_file / comparison / computed / aggregate too)
    assert parse_intent(Q_BRIDGE, [FILE_A, FILE_B])["kind"] == "multi_hop"
    assert db.bridge_eligible(Q_BRIDGE, [FILE_A, FILE_B]) is True
    for q in (
        "What was the alpha sensor reading on 2 May 2025 and the beta sensor "
        "reading on 28 November 2026?",  # multi_file
        "What is the population of Poland in 2026?",  # single_fact
    ):
        assert db.bridge_eligible(q, [FILE_A, FILE_B]) is False, q


def test_flag_off_is_byte_identical(monkeypatch: pytest.MonkeyPatch) -> None:
    # DOC_BRIDGE_HOP off: a multi_hop step-0 miss runs the EXACT pre-386 path
    # (the free loop) - same calls, same result, and the trace carries no
    # bridge keys (byte-identical to the ticket 366 shape)
    reply = _answer(
        "answer",
        "40.0 volts",
        [{"file": FILE_B, "quote": "The beta sensor read 40.0 volts on 28 November 2026."}],
    )
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _tool("read_segments", file=FILE_B, query="beta volts"),
            reply,
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted"
    assert set(trace) == {"loop_entered", "loop_steps", "stop_reason", "loop_s", "calls"}
    assert trace["loop_entered"] is True
    assert trace["stop_reason"] == "verified"
    assert trace["calls"] == 3  # step 0 (1) + the loop's two calls


def test_bridge_flag_alone_does_not_enter(monkeypatch: pytest.MonkeyPatch) -> None:
    # DOC_BRIDGE_HOP=1 with DOC_LOOP unset: the env gate is OFF, so the
    # cascade is the pre-386 path (no bridge call, no bridge keys)
    monkeypatch.setenv("DOC_BRIDGE_HOP", "1")
    result, trace, request, tools = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[{"status": "none", "answer": ""}, {"status": "none", "answer": ""}],
    )
    assert tools.search_calls == [] and tools.read_calls == []  # no code step
    assert trace["stop_reason"] == "unverified_answer"  # the loop ran (2 calls)
    assert len(request.calls) == 2
    assert "bridge_entered" not in trace


# --- 2. the entry gate -----------------------------------------------------------
def test_step0_accepted_never_enters_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    step0 = DocResult(
        "accepted",
        spoken="s",
        answer="a",
        file=FILE_A,
        sources=[FILE_A],
        calls=1,
        quote_found=True,
    )
    result, trace, request, tools = _run_bridge(monkeypatch, Q_BRIDGE, step0, replies=[])
    assert result is step0
    assert request.calls == []  # the bridge never calls the model
    assert tools.search_calls == [] and tools.read_calls == []
    assert trace["loop_entered"] is False
    assert "bridge_entered" not in trace  # no bridge stage, no bridge keys


def test_non_multi_hop_kind_skips_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    # a loop-eligible kind that is NOT multi_hop: the bridge stage is skipped
    # entirely (no bridge call, no bridge keys) and the free loop runs
    _bridge_env(monkeypatch)
    Q_AGGREGATE = "Across the logged days, what was the average water temperature at the buoy?"
    assert parse_intent(Q_AGGREGATE, [FILE_A, FILE_B])["kind"] == "aggregate"
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_AGGREGATE,
        _step0_miss(),
        replies=[{"status": "none", "answer": ""}, {"status": "none", "answer": ""}],
    )
    assert result.status == "none"
    assert trace["loop_entered"] is True
    assert trace["stop_reason"] == "unverified_answer"
    assert "bridge_entered" not in trace


def test_force_enters_bridge_on_any_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    # DOC_LOOP_FORCE bypasses the kind gate exactly like the loop's parser
    # gate: single_fact (normally never eligible) enters the bridge
    _bridge_env(monkeypatch)
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")
    Q_SINGLE = "What is the population of Poland in 2026?"
    assert parse_intent(Q_SINGLE, [FILE_A, FILE_B])["kind"] == "single_fact"
    # call A says "no bridge" -> fall through -> the forced loop runs
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_SINGLE,
        _step0_miss(),
        replies=[
            _bridge_reply(bridge=None, quote=None, second_query=None),
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
        ],
    )
    assert trace["loop_entered"] is True  # the free loop ran (fall-through)
    assert len(request.calls) == 3  # 1 bridge + 2 loop
    assert trace["bridge_entered"] is True
    assert trace["bridge_stop_reason"] == "no_bridge"
    assert trace["calls"] == 4  # step 0 (1) + bridge (1) + loop (2)


# --- 3. call A: the extraction and its verbatim check ----------------------------
def test_bridge_null_falls_through_to_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # call A: "no bridge" -> fall through; the free loop then wins on its own
    result, trace, request, tools = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(bridge=None, quote=None, second_query=None),
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted"
    assert trace["loop_entered"] is True
    assert trace["stop_reason"] == "verified"
    assert trace["bridge_entered"] is True
    assert trace["bridge_verified"] is False
    assert trace["bridge_stop_reason"] == "no_bridge"
    assert trace["bridge_calls"] == 1
    assert trace["calls"] == 4  # step 0 (1) + bridge (1) + loop (2)
    assert tools.search_calls == []  # no code step without a verified bridge


def test_bridge_quote_not_verbatim_falls_through(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # the model invented the quote: CODE's verbatim check refuses it -> fall
    # through to the free loop (no behaviour change versus today)
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(quote="The beta sensor read 99.9 volts on 1 January 2020."),
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted"
    assert trace["bridge_stop_reason"] == "bridge_quote_unverified"
    assert trace["bridge_verified"] is False
    assert trace["loop_entered"] is True


def test_bridge_malformed_reply_falls_through(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            "this is not json at all",
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted"
    assert trace["bridge_stop_reason"] == "bridge_malformed"
    assert trace["loop_entered"] is True


def test_bridge_missing_second_query_falls_through(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    result, trace, request, tools = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(second_query=None),
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert trace["bridge_stop_reason"] == "no_second_query"
    assert trace["loop_entered"] is True
    assert tools.search_calls == []  # no code step without search terms


# --- 4. the code step: deterministic retrieval ----------------------------------
def test_second_hop_excludes_seed_file_and_capped_at_two(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # the search surfaces the SEED file first: the code step must skip it and
    # read at most two non-seed files (the ticket 386 bound)
    reply = _answer(
        "answer",
        "40.0 volts",
        [{"file": FILE_B, "quote": "The beta sensor read 40.0 volts on 28 November 2026."}],
    )
    result, trace, request, tools = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[_bridge_reply(), reply],
        search=[FILE_A, FILE_B, "notes/gamma.txt", "notes/delta.txt"],
        read={
            FILE_B: [_passage(FILE_B, TEXT_B)],
            "notes/gamma.txt": [_passage("notes/gamma.txt", "Gamma report.")],
        },
        file_names=[FILE_A, FILE_B, "notes/gamma.txt", "notes/delta.txt"],
    )
    assert result.status == "accepted", (result.status, result.rejected)
    assert trace["bridge_stop_reason"] == "verified"
    # the code step: one search with the model's second_query; reads of the
    # TWO non-seed files (the seed is excluded, the third file capped)
    assert tools.search_calls == ["beta reading 28 November 2026"]
    assert tools.read_calls == [
        (FILE_B, "beta reading 28 November 2026"),
        ("notes/gamma.txt", "beta reading 28 November 2026"),
    ]
    # delta was never read (the 2-file cap); the seed file was never read
    assert all(f != FILE_A for f, _q in tools.read_calls)
    assert "notes/delta.txt" not in [f for f, _q in tools.read_calls]


def test_second_hop_no_new_file_falls_through(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # the search only surfaces the seed file: no second hop -> fall through
    result, trace, request, tools = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(),
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        search=[FILE_A],  # the seed only
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert trace["bridge_stop_reason"] == "no_second_file"
    assert trace["bridge_calls"] == 1
    # only the free loop's read happened; the code step read nothing
    assert tools.read_calls == [(FILE_B, "beta volts")]
    assert trace["loop_entered"] is True  # the free loop ran and won
    assert result.status == "accepted"


def test_second_hop_reads_adding_no_text_fall_through(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # the second file resolves but its read adds no passages: fall through
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(),
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        search=[FILE_B],
        read={FILE_B: []},  # the window is empty
    )
    assert trace["bridge_stop_reason"] == "no_second_file"
    assert trace["loop_entered"] is True


# --- 5. call B: the verified answer (the same contract as the loop) --------------
def test_verified_two_file_answer_lands(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    result, trace, request, tools = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(),
            _two_file_answer(),  # one verbatim quote per fact, per file
        ],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted", (result.status, result.rejected)
    assert set(result.quotes) == {q["quote"] for q in _quotes_a_b()}
    assert result.file == FILE_A  # the first quote's file (the seed)
    assert result.quote_found is True
    # the bridge is decisive: the free loop never ran
    assert trace["bridge_entered"] is True
    assert trace["bridge_verified"] is True
    assert trace["bridge_stop_reason"] == "verified"
    assert trace["bridge_calls"] == 2
    assert trace["loop_entered"] is False
    assert trace["loop_steps"] == 0
    assert trace["stop_reason"] is None
    assert trace["calls"] == 3  # step 0 (1) + the bridge's two calls
    # exactly two model calls (the bound); the code step is local
    assert len(request.calls) == 2
    assert tools.search_calls == ["beta reading 28 November 2026"]
    assert tools.read_calls == [(FILE_B, "beta reading 28 November 2026")]
    # call A: thinking LOW + the short schema; call B: the arm-A answer
    # contract over the seed + the second-hop window
    assert request.calls[0]["thinking"] == "LOW"
    assert set(request.calls[0]["schema"]["required"]) == {
        "bridge",
        "bridge_quote",
        "second_query",
    }
    assert request.calls[1]["thinking"] == "MEDIUM"
    assert "### FILE: notes/alpha.txt" in request.calls[1]["content"]
    assert "### FILE: notes/beta.txt" in request.calls[1]["content"]


def test_unverified_bridge_answer_is_the_step0_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # call B cites a quote that is not verbatim in any file it read: the
    # per-file guard vetoes it -> the step-0 honest miss (NEVER a guess), and
    # there is no fall-through to the free loop after call B
    bad = _answer(
        "answer",
        "40.0 volts",
        [{"file": FILE_B, "quote": "The beta sensor read 99.9 volts on 1 January 2020."}],
    )
    step0 = _step0_miss()
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        step0,
        replies=[_bridge_reply(), bad],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result is step0  # the step-0 miss stands, unchanged
    assert result.status == "none"
    assert trace["bridge_stop_reason"] == "unverified_answer"
    assert trace["bridge_verified"] is False
    assert trace["bridge_calls"] == 2
    assert trace["loop_entered"] is False  # no fall-through after call B
    assert len(request.calls) == 2  # the 2-call bound holds


def test_bridge_status_none_is_the_step0_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # the model says "none" at call B (the honest refusal): the step-0 miss
    # stands (this is also how a Gemini-style refusal lands)
    step0 = _step0_miss()
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        step0,
        replies=[_bridge_reply(), {"status": "none", "answer": ""}],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result is step0
    assert trace["bridge_stop_reason"] == "unverified_answer"
    assert trace["bridge_calls"] == 2


def test_decoy_stays_a_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # the files never state the asked fact: a fabricated quote at call B must
    # not become an answer (decoys stay refused - the same guards as the loop)
    fabricated = _answer(
        "answer",
        "40.0 volts",
        [{"file": FILE_B, "quote": "the salinity was 40.0 everywhere"}],
    )
    step0 = _step0_miss()
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        step0,
        replies=[_bridge_reply(), fabricated],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result is step0
    assert result.status == "none"
    assert trace["bridge_stop_reason"] == "unverified_answer"
    assert len(request.calls) == 2  # no retry, no fall-through: exactly two


def test_calc_operand_absent_bridge_answer_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # the calc's operand is not in the quotes: the SAME guards as the loop
    # veto it (never a guess)
    bad = _answer("answer", "31.0", _quotes_a_b(), calc="40.0 - 9.0")
    step0 = _step0_miss()
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        step0,
        replies=[_bridge_reply(), bad],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result is step0
    assert trace["bridge_stop_reason"] == "unverified_answer"
    assert len(request.calls) == 2


def test_verified_bridge_answer_counts_the_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    # the loop-verified result's DocResult.calls (the arm-A contract) counts
    # step 0 + the bridge's prior calls
    _bridge_env(monkeypatch)
    result, trace, _, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[_bridge_reply(), _two_file_answer()],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result.status == "accepted"
    assert result.calls == 3  # step 0 (1) + the bridge's two calls
    assert trace["calls"] == 3


# --- 6. bounds: the 2-call bound and the wall clock ------------------------------
def test_bridge_makes_at_most_two_model_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    # the bridge stage itself makes <= 2 model calls: a decisive bridge
    # outcome (verified or unverified) is exactly two, a fall-through before
    # call B is exactly one; after call B there is no fall-through (the free
    # loop never adds calls on the decisive paths)
    _bridge_env(monkeypatch)
    cases: list[tuple[Sequence[Any], int, int]] = [
        # replies, bridge_calls, total model calls
        # verified win: the bridge is decisive, the loop never runs
        ([_bridge_reply(), _two_file_answer()], 2, 2),
        # unverified answer: two calls, no retry, no fall-through
        (
            [
                _bridge_reply(),
                _answer(
                    "answer",
                    "40.0 volts",
                    [{"file": FILE_B, "quote": "not in any file at all"}],
                ),
            ],
            2,
            2,
        ),
        # bridge null: the bridge stops at one call; the free loop then runs
        # its own (separate, pre-386) budget of calls
        (
            [
                _bridge_reply(bridge=None, quote=None, second_query=None),
                {"status": "none", "answer": ""},
                {"status": "none", "answer": ""},
            ],
            1,
            3,
        ),
    ]
    for replies, expected_bridge, expected_total in cases:
        request = FakeRequest(replies)

        async def _ctx(_q: str) -> list[dict[str, Any]]:
            return _seed()

        async def _search(_q: str) -> list[str]:
            return [FILE_B]

        async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
            return [_passage(FILE_B, TEXT_B)]

        async def _go(_request=request) -> dict[str, Any]:
            _result, trace = await dl.cascade(
                Q_BRIDGE,
                _step0_miss(),
                context=_ctx,
                request=_request,  # type: ignore[arg-type]
                search_files=_search,
                read_segments=_read,
                file_names=[FILE_A, FILE_B],
                now=NOW,
                budget_s=60.0,
                elapsed_s=0.0,
            )
            return trace

        trace = asyncio.run(_go())
        assert trace["bridge_calls"] == expected_bridge, replies
        assert len(request.calls) == expected_total, replies


def test_bridge_call_a_timeout_is_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # remaining 1.6 s at the bridge entry; the call takes 3 s -> the in-flight
    # cut (LOOP_TIMEOUT_MARGIN_S) fires inside the bridge
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=["never returned"],
        delay_s=3.0,
        budget_s=6.0,
        elapsed_s=4.4,
    )
    assert result.status == "none"
    assert trace["bridge_stop_reason"] == "wall_clock"
    assert trace["bridge_entered"] is True
    assert trace["bridge_calls"] == 1
    assert trace["loop_entered"] is False
    assert len(request.calls) == 1
    assert trace["loop_s"] <= 6.0 - dl.LOOP_TIMEOUT_MARGIN_S + 0.2


def test_bridge_call_b_refused_when_budget_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)
    # 1.6 s left at the bridge entry (the loop's own entry check would pass
    # by a hair); call A takes 0.2 s, leaving < LOOP_MIN_REMAINING_S before
    # call B: call B is refused, the step-0 miss stands
    result, trace, request, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[_bridge_reply(), "never reached"],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
        delay_s=0.2,
        budget_s=6.0,
        elapsed_s=4.4,
    )
    assert result.status == "none"
    assert trace["bridge_stop_reason"] == "wall_clock"
    assert trace["bridge_calls"] == 1  # only call A ran
    assert len(request.calls) == 1


def test_bridge_call_b_timeout_is_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)

    class _SlowSecondRequest(FakeRequest):
        """FakeRequest that sleeps ``delay_b_s`` from call 2 on (call A fast,
        call B slow - the per-call delay the uniform ``delay_s`` cannot
        express). The slow calls are recorded at INITIATION: the in-flight
        cut cuts a call already in flight, whose await-time record (the
        base class records before it pops the reply) would never be
        reached, so the cut call is still counted as a model call."""

        def __init__(self, replies: Sequence[Any], *, delay_b_s: float) -> None:
            super().__init__(replies)
            self.delay_b_s = delay_b_s
            self._n = 0

        def __call__(
            self,
            system: str,
            content: str,
            schema: dict[str, Any] | None = None,
            *,
            thinking: str | None = None,
            max_output_tokens: int | None = None,
        ) -> Awaitable[str]:
            self._n += 1
            if self._n < 2:
                return super().__call__(
                    system,
                    content,
                    schema,
                    thinking=thinking,
                    max_output_tokens=max_output_tokens,
                )

            async def _slow() -> str:
                self.calls.append(
                    {
                        "system": system,
                        "content": content,
                        "schema": schema,
                        "thinking": thinking,
                        "max_output_tokens": max_output_tokens,
                    }
                )
                await asyncio.sleep(self.delay_b_s)
                if not self._replies:
                    raise AssertionError("the loop made more model calls than the script")
                reply = self._replies.pop(0)
                if callable(reply):
                    return str(reply(content))
                return reply if isinstance(reply, str) else json.dumps(reply)

            return _slow()

    # call A is fast; call B overruns the remaining budget: the in-flight cut
    # fires, the step-0 miss stands (never a miss->timeout race with the
    # caller's own outer timeout)
    tools = FakeTools([FILE_B], {FILE_B: [_passage(FILE_B, TEXT_B)]})
    request = _SlowSecondRequest([_bridge_reply(), "never returned"], delay_b_s=3.0)

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return _seed()

    async def _go() -> tuple[DocResult, dict[str, Any]]:
        return await dl.cascade(
            Q_BRIDGE,
            _step0_miss(),
            context=_ctx,
            request=request,  # type: ignore[arg-type]
            search_files=tools.search_files,
            read_segments=tools.read_segments,
            file_names=[FILE_A, FILE_B],
            now=NOW,
            budget_s=7.0,
            elapsed_s=3.4,
        )

    result, trace = asyncio.run(_go())
    assert result.status == "none"
    assert trace["bridge_stop_reason"] == "wall_clock"
    assert trace["bridge_calls"] == 2
    assert len(request.calls) == 2


def test_relay_error_mid_bridge_keeps_step0(monkeypatch: pytest.MonkeyPatch) -> None:
    _bridge_env(monkeypatch)

    async def _boom(*_a: Any, **_k: Any) -> str:
        raise RuntimeError("the relay went away")

    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return _seed()

    async def _search(_q: str) -> list[str]:
        return [FILE_B]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return [_passage(FILE_B, TEXT_B)]

    step0 = _step0_miss()

    async def _go() -> tuple[DocResult, dict[str, Any]]:
        return await dl.cascade(
            Q_BRIDGE,
            step0,
            context=_ctx,
            request=_boom,  # type: ignore[arg-type]
            search_files=_search,
            read_segments=_read,
            file_names=[FILE_A, FILE_B],
            now=NOW,
            budget_s=60.0,
            elapsed_s=0.0,
        )

    result, trace = asyncio.run(_go())
    assert result is step0  # the loop can never turn a miss into an error row
    assert result.status == "none"
    assert trace["bridge_stop_reason"] == "error"
    assert trace["bridge_calls"] == 1


# --- 7. the trace shape and the shared seed --------------------------------------
def test_trace_fields_on_the_bridge_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    # flag on: the trace is the loop's five keys plus the additive bridge keys
    _bridge_env(monkeypatch)
    result, trace, _, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[_bridge_reply(), _two_file_answer()],
        search=[FILE_B],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert set(trace) == {
        "loop_entered",
        "loop_steps",
        "stop_reason",
        "loop_s",
        "calls",
        "bridge_entered",
        "bridge_verified",
        "bridge_stop_reason",
        "bridge_calls",
        "bridge_s",
    }
    assert result.status == "accepted"
    assert trace["bridge_s"] >= 0.0
    # the fall-through path carries the bridge keys on the loop's trace too
    result2, trace2, _, _ = _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(bridge=None, quote=None, second_query=None),
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
    )
    assert result2.status == "accepted"
    assert trace2["loop_entered"] is True
    assert trace2["stop_reason"] == "verified"
    assert trace2["bridge_entered"] is True
    assert trace2["bridge_stop_reason"] == "no_bridge"
    assert trace2["calls"] == 4  # step 0 (1) + bridge (1) + loop (2)


def test_seed_fetched_once_shared_by_bridge_and_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    # the seed (step 0's context) is fetched ONCE: the bridge stage and the
    # free loop share it (no duplicate retrieval)
    _bridge_env(monkeypatch)
    context_calls: list[None] = []
    _run_bridge(
        monkeypatch,
        Q_BRIDGE,
        _step0_miss(),
        replies=[
            _bridge_reply(bridge=None, quote=None, second_query=None),
            _tool("read_segments", file=FILE_B, query="beta volts"),
            _two_file_answer(),
        ],
        read={FILE_B: [_passage(FILE_B, TEXT_B)]},
        context_calls=context_calls,
    )
    assert len(context_calls) == 1
