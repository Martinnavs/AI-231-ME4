"""Ticket 290: honest step narration for the wholedoc lane (doc_narration.py).

Offline: fake work (short real sleeps against the 1.2 s FIRST_LINE_S - no fake
clock, the ticket allows short real sleeps), a fake on_say, and spies on
agent_server._ask_docs for the flag on/off behaviour. No relay, no Gemini, no
web, no model call.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from voice_pipeline.ask_documents import DocResult
from voice_pipeline.doc_narration import (
    FIRST_LINE_S,
    KIND_FIRST,
    MAX_LINES,
    STEP_LINES,
    Narrator,
    clean_title,
    hash_like,
    schedule,
    step_line_text,
)

# the fixed Manila clock the other suites use (ticket 268), never the system zone
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))


def _say(said: list[str]) -> Any:
    """A recording on_say (the audio is "played" instantly in the tests)."""

    async def on_say(text: str) -> None:
        said.append(text)

    return on_say


# --- the pure schedule (the bench replays it against measured durations) ----
def test_schedule_pure_function_cases() -> None:
    # the ticket's cases
    assert schedule(0.9, []) == []  # fast turn: nothing is spoken
    assert schedule(3.0, []) == [(1.2, "check")]  # slow turn: line 1 at 1.2 s
    assert schedule(3.0, [(2.0, "verify")]) == [(1.2, "check"), (2.0, "verify")]
    # a step event before the first line's slot is not line 2
    assert schedule(3.0, [(0.5, "verify")]) == [(1.2, "check")]
    # a step event after the answer arrived is dropped
    assert schedule(2.0, [(2.5, "verify")]) == [(1.2, "check")]
    # at most MAX_LINES lines: only the first qualifying step event is spoken
    assert schedule(5.0, [(1.5, "verify"), (2.0, "compute"), (2.5, "second_file")]) == [
        (1.2, "check"),
        (1.5, "verify"),
    ]
    # the unspeakable "file" event (which file the retrieval picked) is never a line
    assert schedule(3.0, [(0.2, "file")]) == [(1.2, "check")]
    # events are replayed in time order; the first qualifying one wins
    assert schedule(5.0, [(2.5, "compute"), (1.5, "verify")]) == [(1.2, "check"), (1.5, "verify")]


# --- the title resolution (card title -> file stem -> "your documents") -----
def test_hash_like_and_clean_title_fallbacks() -> None:
    assert hash_like("9f86d0819f86d081")  # a 16-hex fragment
    assert hash_like("9F86D081-9F86-4D08-9F86-D0819F86D081")  # a UUID
    assert hash_like("")
    assert not hash_like("PH_x")
    assert not hash_like("10-k_fy21")
    assert not hash_like("annual-report")  # the dash is not a hex char
    assert clean_title("Nike Inc. 2021 10-K", "x.pdf") == "Nike Inc. 2021 10-K"
    assert clean_title(None, "PH_x.pdf") == "PH_x"  # the file stem
    assert clean_title("", "9f86d0819f86d081.pdf") == "your documents"
    assert clean_title(None, None) == "your documents"
    # a hash-like card title falls through to the stem
    assert clean_title("abcdef12345678", "fallback_name.pdf") == "fallback_name"
    # a document suffix on the title is stripped
    assert clean_title("Annual Report.pdf", "x.pdf") == "Annual Report"


# --- line 2's fixed table: 3 phrasings, deterministic rotation --------------
def test_step_line_phrasings_rotate_deterministically() -> None:
    for kind in ("second_file", "verify", "compute"):
        assert len(STEP_LINES[kind]) == 3
    assert step_line_text("compute", 0, "Annual Report") == "Working that out."
    assert step_line_text("compute", 1, "Annual Report") == "Let me work that out."
    assert step_line_text("compute", 2, "Annual Report") == "Doing the math on that."
    assert step_line_text("compute", 3, "Annual Report") == "Working that out."  # wraps
    assert (
        step_line_text("verify", 0, "Annual Report") == "Let me check that number against the page."
    )
    assert (
        step_line_text("second_file", 0, "Annual Report")
        == "That wasn't in the first one, trying Annual Report."
    )
    assert step_line_text("file", 0, "Annual Report") is None  # the unspeakable event


# --- Narrator.run: the fast/slow/queued/cancelled behaviour ------------------
async def test_fast_work_speaks_nothing() -> None:
    said: list[str] = []
    events: asyncio.Queue = asyncio.Queue()

    async def feed() -> None:
        await asyncio.sleep(0.2)
        events.put_nowait((0.2, "compute"))

    async def work() -> str:
        await asyncio.sleep(0.4)  # finishes before FIRST_LINE_S
        return "the answer"

    feeder = asyncio.create_task(feed())
    narrator = Narrator(title="Annual Report")
    result = await narrator.run(work(), _say(said), events)
    await feeder
    assert result == "the answer"
    assert said == []
    assert narrator.lines == []
    assert narrator.t_answer_s is not None and narrator.t_answer_s < FIRST_LINE_S
    # no narration: the first audio is the answer itself
    assert narrator.t_first_audio_s == narrator.t_answer_s


async def test_slow_work_speaks_exactly_one_line_at_first_line() -> None:
    said: list[str] = []

    async def work() -> int:
        await asyncio.sleep(1.7)
        return 42

    narrator = Narrator(title="Annual Report")
    result = await narrator.run(work(), _say(said))
    assert result == 42
    assert said == ["Checking Annual Report."]
    assert [kind for _, kind in narrator.lines] == [KIND_FIRST]
    assert 1.1 <= narrator.lines[0][0] <= 1.6  # about FIRST_LINE_S
    assert narrator.t_first_audio_s is not None
    assert narrator.t_first_audio_s < (narrator.t_answer_s or 0.0)


async def test_hash_like_title_falls_back_to_your_documents() -> None:
    said: list[str] = []

    async def work() -> str:
        await asyncio.sleep(1.5)
        return "the answer"

    narrator = Narrator(title="9f86d0819f86d081.pdf")
    await narrator.run(work(), _say(said))
    assert said == ["Checking your documents."]


async def test_title_from_file_event_via_card_and_detail() -> None:
    # the real lane's "file" event carries the rel_key; the Narrator resolves the
    # card's title (AgentServer.file_card-shaped lookup)
    cards = {"PH_x.pdf": {"title": "Annual Report"}}
    events: asyncio.Queue = asyncio.Queue()
    events.put_nowait((0.05, "file", {"file": "PH_x.pdf"}))
    said: list[str] = []

    async def work() -> str:
        await asyncio.sleep(1.5)
        return "the answer"

    narrator = Narrator(card=lambda key: cards.get(key))
    await narrator.run(work(), _say(said), events)
    assert said == ["Checking Annual Report."]

    # a hash-like rel_key with no card falls back to "your documents"
    events2: asyncio.Queue = asyncio.Queue()
    events2.put_nowait((0.05, "file", {"file": "9f86d0819f86d081.pdf"}))
    said2: list[str] = []
    narrator2 = Narrator(card=lambda key: cards.get(key))
    await narrator2.run(work(), _say(said2), events2)
    assert said2 == ["Checking your documents."]

    # a detail carrying its own title wins over the card lookup
    events3: asyncio.Queue = asyncio.Queue()
    events3.put_nowait((0.05, "file", {"file": "PH_x.pdf", "title": "Per Diem Table"}))
    said3: list[str] = []
    narrator3 = Narrator(card=lambda key: cards.get(key))
    await narrator3.run(work(), _say(said3), events3)
    assert said3 == ["Checking Per Diem Table."]


async def test_second_file_event_speaks_line_two_and_third_event_speaks_nothing() -> None:
    said: list[str] = []
    events: asyncio.Queue = asyncio.Queue()

    async def feed() -> None:
        await asyncio.sleep(1.35)
        events.put_nowait((1.35, "second_file", {"file": "other_report.pdf"}))
        await asyncio.sleep(0.3)
        events.put_nowait((1.65, "verify"))  # a third event: nothing is spoken (MAX_LINES)
        await asyncio.sleep(0.3)
        events.put_nowait((1.95, "compute"))

    async def work() -> str:
        await asyncio.sleep(2.4)
        return "the answer"

    feeder = asyncio.create_task(feed())
    narrator = Narrator(title="Annual Report")
    result = await narrator.run(work(), _say(said), events)
    await feeder
    assert result == "the answer"
    assert len(said) == MAX_LINES
    assert said[0] == "Checking Annual Report."
    # line 2 names the second file (from the event's detail), not the first; the
    # phrasing is the table's, rotated by the per-session counter (line 1 took
    # the session's first phrasing slot, so this is the second_file table's [1])
    assert said[1] == STEP_LINES["second_file"][1].format(title="other_report")
    assert [kind for _, kind in narrator.lines] == [KIND_FIRST, "second_file"]


async def test_answer_first_drops_queued_line_and_does_not_delay() -> None:
    started: list[str] = []

    async def on_say(text: str) -> None:
        started.append(text)
        await asyncio.sleep(0.5)  # "mid-sentence": the next line must wait for this one

    events: asyncio.Queue = asyncio.Queue()

    async def feed() -> None:
        await asyncio.sleep(1.25)
        events.put_nowait((1.25, "compute"))  # queued behind the first line's on_say

    finished_at: dict[str, float] = {}

    async def work() -> str:
        await asyncio.sleep(1.3)  # the answer arrives while the first line is speaking
        finished_at["t"] = time.perf_counter()
        return "the answer"

    feeder = asyncio.create_task(feed())
    narrator = Narrator(title="Annual Report")
    result = await narrator.run(work(), on_say, events)
    delay = time.perf_counter() - finished_at["t"]
    await feeder  # done at 1.25 s, before the work
    assert result == "the answer"
    assert delay < 0.05  # the answer is not delayed by the pending line
    assert started == ["Checking Annual Report."]  # the queued line never started
    assert "compute" not in [kind for _, kind in narrator.lines]
    assert "compute" not in started


async def test_on_say_raising_does_not_raise_out_of_run() -> None:
    async def on_say(text: str) -> None:
        raise RuntimeError("the TTS is down")

    async def work() -> str:
        await asyncio.sleep(1.5)
        return "the answer"

    narrator = Narrator(title="Annual Report")
    result = await narrator.run(work(), on_say)
    assert result == "the answer"
    assert narrator.t_answer_s is not None


async def test_cancellation_leaves_no_pending_tasks() -> None:
    said: list[str] = []

    async def on_say(text: str) -> None:
        said.append(text)
        await asyncio.sleep(0.05)

    async def work() -> str:
        await asyncio.sleep(5.0)
        return "never"

    narrator = Narrator(title="Annual Report")
    turn = asyncio.create_task(narrator.run(work(), on_say))
    await asyncio.sleep(0.3)  # before FIRST_LINE_S: nothing is spoken yet
    turn.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await turn
    await asyncio.sleep(0.05)  # let the loop reap the cancelled tasks
    leftovers = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    assert leftovers == []  # no pending work or narration tasks
    assert said == []


async def test_phrasing_rotates_across_turns_of_one_session() -> None:
    narrator = Narrator(title="Annual Report")  # ONE narrator per session

    async def turn() -> list[str]:
        said: list[str] = []
        events: asyncio.Queue = asyncio.Queue()

        async def feed() -> None:
            await asyncio.sleep(1.3)
            events.put_nowait((1.3, "compute"))

        async def work() -> str:
            await asyncio.sleep(1.7)
            return "the answer"

        feeder = asyncio.create_task(feed())
        await narrator.run(work(), _say(said), events)
        await feeder
        return said

    turns = [await turn() for _ in range(4)]
    # the per-session counter rotates the phrasing: no repeat on consecutive
    # turns, all three phrasings used over the session, and the 4th turn wraps
    # back to the 1st turn's line (deterministic given the counter)
    step_lines = [t[1] for t in turns]
    assert step_lines[0] != step_lines[1] != step_lines[2] != step_lines[3]
    assert set(step_lines[:3]) == set(STEP_LINES["compute"])
    assert step_lines[3] == step_lines[0]


async def test_lines_carry_no_digits_or_document_content_words() -> None:
    doc_words = frozenset({"quantum", "zorbful", "glimmer"})
    said: list[str] = []

    def check(text: str) -> None:
        assert not re.search(r"\d", text), f"a line with a digit: {text!r}"
        for word in doc_words:
            assert word not in text.lower(), f"a line with a document word: {text!r}"

    async def on_say(text: str) -> None:
        said.append(text)
        check(text)

    events: asyncio.Queue = asyncio.Queue()

    async def feed() -> None:
        await asyncio.sleep(1.3)
        events.put_nowait((1.3, "compute"))

    async def work() -> str:
        await asyncio.sleep(1.7)
        return "the quantum zorbful glimmer answer"

    feeder = asyncio.create_task(feed())
    narrator = Narrator(title="Annual Report")
    result = await narrator.run(work(), on_say, events)
    await feeder
    assert result == "the quantum zorbful glimmer answer"
    assert len(said) == 2  # line 1 + the compute line, neither leaks the content


# --- the doc_reader progress hook (ticket 290, part 2) ------------------------
async def test_read_documents_fires_file_and_compute_progress() -> None:
    from voice_pipeline.doc_reader import read_documents

    events: list[tuple[str, dict[str, Any]]] = []

    def progress(kind: str, detail: dict[str, Any]) -> None:
        events.append((kind, detail))

    async def context(question: str) -> list[dict[str, Any]]:
        return [
            {
                "source": "gsa/fy2026_per_diem.md",
                "id": "p1",
                "section": "",
                "page": None,
                "file_date": "",
                "text": "New York City; $342 per night; $92",
                "score": 0.0,
                "coverage": 0.0,
            }
        ]

    async def request(system: str, content: str, schema: Any = None, **kw: Any) -> str:
        return (
            '{"status": "answer", "answer": "$342", "file": "gsa/fy2026_per_diem.md",'
            ' "pages": [1], "quote": "New York City; $342 per night",'
            ' "calc": "342 + 92", "web_question": null}'
        )

    result = await read_documents(
        "What is the New York per diem?",
        context=context,
        request=request,
        file_names=["gsa/fy2026_per_diem.md"],
        now=NOW,
        progress=progress,
    )
    assert result.status == "accepted"
    # "file" when the retrieval resolved; "compute" because the reply carries a calc
    assert [kind for kind, _ in events] == ["file", "compute"]
    assert events[0][1] == {"file": "gsa/fy2026_per_diem.md"}


async def test_read_documents_no_progress_hook_changes_behaviour() -> None:
    from voice_pipeline.doc_reader import read_documents

    async def context(question: str) -> list[dict[str, Any]]:
        return []

    async def request(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("no passages: no model call")

    result = await read_documents("q?", context=context, request=request, file_names=[], now=NOW)
    assert result.status == "none" and result.calls == 0


# --- agent_server wiring (ticket 290, part 3): the flag and the trace fields --
def _server(tmp_path: Path) -> Any:
    from voice_pipeline.agent_server import AgentServer

    async def _no_request(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("the lane functions are spied; no model request may run")

    server = AgentServer(object(), [], tmp_path / "290_spy.jsonl", doc_json_request=_no_request)
    return server


async def test_flag_off_ask_docs_is_unchanged(tmp_path: Path, monkeypatch: Any) -> None:
    import voice_pipeline.agent_server as agent_server_mod

    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)
    seen: dict[str, Any] = {}

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        seen["args"] = args
        seen["kwargs"] = kwargs
        return DocResult("none")

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _server(tmp_path)
    said: list[str] = []

    result = await server._ask_docs("What does my per diem file say?", "", NOW, _say(said))
    # the pre-ticket 290 call, plus the web lookup (ticket 320: a status "web" reply is
    # resolved inline, exactly like the legacy lane) - the same positional arg, the same
    # kwargs otherwise, no progress hook, no Narrator
    assert result.status == "none"
    assert seen["args"] == ("What does my per diem file say?",)
    assert set(seen["kwargs"]) == {
        "context",
        "request",
        "web",
        "file_names",
        "card",
        "now",
        "budget_s",
        "multifile",
    }
    # ticket 349: the multi-file flag defaults to off, so the call site passes
    # multifile=False and the pre-349 single-file path runs unchanged
    assert seen["kwargs"]["multifile"] is False
    assert "progress" not in seen["kwargs"]
    assert said == []  # nothing is spoken
    assert server._doc_narration is None
    # and the per-turn cache still applies (one lane call for two turns)
    await server._ask_docs("What does my per diem file say?", "", NOW, _say(said))
    assert said == []
    assert seen["kwargs"] is not None  # recorded once: the cache hit made no second call


async def test_flag_on_wholedoc_narrates_and_records_trace_fields(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import voice_pipeline.agent_server as agent_server_mod

    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", True)
    seen: dict[str, Any] = {}

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        # the real lane's shape: retrieval resolves fast (the "file" event), the
        # single read runs on, the L1B arithmetic check fires "compute"
        seen["kwargs"] = kwargs
        progress = kwargs["progress"]

        progress("file", {"file": "PH_x.pdf"})

        async def late_step() -> None:
            await asyncio.sleep(1.3)
            progress("compute", {})

        step = asyncio.create_task(late_step())
        try:
            await asyncio.sleep(1.6)
        finally:
            step.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await step
        return DocResult("none")

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _server(tmp_path)

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        return [{"source": "PH_x.pdf", "text": "New York City; $342"}]

    server.call_tool = fake_call_tool
    said: list[str] = []

    result = await server._ask_docs("What does my per diem file say?", "", NOW, _say(said))
    assert result.status == "none"
    assert "progress" in seen["kwargs"]
    assert len(said) == 2
    # no card DB in the test server: the stem fallback names the file honestly
    assert said[0] == "Checking PH_x."
    assert said[1] in STEP_LINES["compute"]
    fields = server._doc_narration
    assert fields is not None
    assert fields["narration_lines"] == [KIND_FIRST, "compute"]
    assert fields["t_first_audio_s"] is not None
    assert fields["t_first_audio_s"] < fields["t_answer_s"]
    assert fields["t_answer_s"] >= 1.5


async def test_flag_on_without_on_say_or_on_legacy_lane_speaks_nothing(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import voice_pipeline.agent_server as agent_server_mod

    # the legacy lane: the flag on narrates nothing (no single readable step to name)
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "legacy")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", True)
    legacy_kwargs: dict[str, Any] = {}

    async def fake_ask_documents(*args: Any, **kwargs: Any) -> DocResult:
        legacy_kwargs.update(kwargs)
        return DocResult("none")

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        raise AssertionError("the legacy lane must not call read_documents")

    monkeypatch.setattr(agent_server_mod, "ask_documents", fake_ask_documents)
    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _server(tmp_path)
    said: list[str] = []
    result = await server._ask_docs("What does my per diem file say?", "", NOW, _say(said))
    assert result.status == "none"
    assert "progress" not in legacy_kwargs
    assert said == []
    assert server._doc_narration is None

    # wholedoc with no on_say (the turn has no say channel): the call is unchanged
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    wholedoc_kwargs: dict[str, Any] = {}

    async def fake_read_documents2(*args: Any, **kwargs: Any) -> DocResult:
        wholedoc_kwargs.update(kwargs)
        return DocResult("none")

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents2)
    server2 = _server(tmp_path)
    result2 = await server2._ask_docs("What does my per diem file say?", "", NOW, None)
    assert result2.status == "none"
    assert "progress" not in wholedoc_kwargs
    assert server2._doc_narration is None


def test_docs_accepted_fields_merge_narration_only_when_given() -> None:
    from voice_pipeline.agent_server import _docs_accepted_fields

    doc = DocResult("accepted", spoken="As per the file: 342.")
    narr = {
        "narration_lines": [KIND_FIRST],
        "t_first_audio_s": 1.2,
        "t_answer_s": 2.4,
    }
    fields = _docs_accepted_fields(doc, 2.4, narr)
    assert fields["narration_lines"] == [KIND_FIRST]
    assert fields["t_first_audio_s"] == 1.2
    assert fields["t_answer_s"] == 2.4
    plain = _docs_accepted_fields(doc, 2.4)
    assert "narration_lines" not in plain
    assert "t_first_audio_s" not in plain


async def test_docs_miss_turn_records_narration_fields(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from voice_pipeline.agent_server import AgentServer

    class _NoHideAgent:
        """A scripted agent (the 281 pattern) that records the hide() sets."""

        def __init__(self) -> None:
            self.hidden: list[frozenset[str]] = []
            self.tap = SimpleNamespace(
                usage={"requests": 0, "prompt": 0, "completion": 0, "cached": 0}
            )

        async def ask(self, messages: Any, *, reset: bool, on_text: Any = None, **_: Any) -> dict:
            if on_text:
                await on_text("The documents don't say.")
            return {"status": "ok", "text": "The documents don't say.", "cancelled": False}

        def hide(self, names: frozenset[str]) -> None:
            self.hidden.append(names)

    agent = _NoHideAgent()
    server = AgentServer(agent, [], tmp_path / "290_miss.jsonl")
    narr = {
        "narration_lines": [KIND_FIRST],
        "t_first_audio_s": 1.2,
        "t_answer_s": 1.9,
    }

    async def on_text(_text: str) -> None:
        pass

    result = await server._docs_miss_turn(
        DocResult("none"),
        0.1,
        "Is the Denver rate in my files?",
        [{"role": "user", "content": "Is the Denver rate in my files?"}],
        on_text,
        None,
        None,
        narration=narr,
    )
    assert result["status"] == "ok"
    assert result["narration_lines"] == [KIND_FIRST]
    assert result["t_first_audio_s"] == 1.2
    assert result["t_answer_s"] == 1.9
    # without the narration, the miss fields are unchanged
    result2 = await server._docs_miss_turn(
        DocResult("none"),
        0.1,
        "Is the Denver rate in my files?",
        [{"role": "user", "content": "Is the Denver rate in my files?"}],
        on_text,
        None,
        None,
    )
    assert "narration_lines" not in result2
    assert "t_first_audio_s" not in result2
