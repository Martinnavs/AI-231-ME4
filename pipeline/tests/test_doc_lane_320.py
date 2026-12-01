"""Ticket 320: the live-path bugs the independent reviews found in the whole-document
lane (PROCESS-CRITIQUE-NEON-2026-12-01, Part 3 and Part 4 item 2). Items covered here
(item 1's test lives in tests/test_bench_mmlongdoc.py, next to the bench it protects):

2. the wholedoc lane's ``status == "web"`` (the document gives one part, the rest needs
   the web, with a web_question) is resolved with the ``web`` callable exactly like the
   legacy lane (ask_documents.py): both halves spoken, a web failure falls back to the
   document half only, without a web callable the fall-through stands, and agent_server
   passes ``web`` to ``read_documents`` the same way it does to ``ask_documents``;
3. the wholedoc lane's ``budget_s`` is a wall-clock budget for the whole call: the time
   already spent on retrieval is subtracted before the model call (fake clock).

Offline: the model, the retrieval and the web are fakes; no relay, no Gemini, no web,
no spend. The legacy lane (DOC_LANE="legacy") is untouched: its behaviour is asserted
byte-identical through a spy.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import voice_pipeline.doc_reader as doc_reader_mod
from voice_pipeline.ask_documents import DocResult
from voice_pipeline.doc_reader import read_documents

# the fixed Manila clock the other suites use (ticket 268), never the system zone
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE = "gsa/fy2026_per_diem.md"
PAGE_TEXT = "New York City; $342 per night; $92"


def _passages() -> list[dict[str, Any]]:
    """doc_context-shaped passages: one whole-file passage of the test file."""
    return [
        {
            "source": FILE,
            "id": f"{FILE}#whole",
            "section": "",
            "page": None,
            "file_date": "2025-10-01",
            "text": f"City; Lodging; M&IE\n{PAGE_TEXT}\n\n=== page 2 ===\n"
            "Washington DC; $295 per night; $79",
            "score": 0.0,
            "coverage": 0.0,
            "part": "whole",
        }
    ]


def _ctx() -> Any:
    async def context(q: str) -> list[dict[str, Any]]:
        return [dict(p) for p in _passages()]

    return context


class _SpyRequest:
    """A scripted model that records every call's keywords and replies with fixed text."""

    def __init__(self, reply: str | Exception):
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, system: str, content: str, schema: Any = None, **kwargs: Any) -> str:
        self.calls.append({"system": system, "content": content, "schema": schema, **kwargs})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    @property
    def call_count(self) -> int:
        return len(self.calls)


def _answer_reply(**extra: Any) -> str:
    base: dict[str, Any] = {
        "status": "answer",
        "answer": "New York City lodging is $342 per night.",
        "file": FILE,
        "pages": [1],
        "quote": PAGE_TEXT,
        "calc": None,
        "web_question": None,
    }
    base.update(extra)
    return json.dumps(base)


# ---- item 2: status "web" is resolved with the web callable ----------------------


@pytest.mark.asyncio
async def test_wholedoc_web_with_callable_spokes_both_halves() -> None:
    req = _SpyRequest(
        _answer_reply(
            status="web",
            answer="The document says the base rate is $342 per night.",
            web_question="What is the New York lodging per diem in 2026?",
        )
    )
    web_calls: list[str] = []

    async def web(q: str) -> str | None:
        web_calls.append(q)
        return "The 2026 web rate is $380 per night."

    r = await read_documents(
        "What is the New York lodging per diem?",
        context=_ctx(),
        request=req,
        web=web,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    # the web question the reader picked is the one looked up (not the user's words)
    assert web_calls == ["What is the New York lodging per diem in 2026?"]
    assert r.status == "accepted"
    assert r.web_text == "The 2026 web rate is $380 per night."
    assert r.web_question == "What is the New York lodging per diem in 2026?"
    assert r.answer == "The document says the base rate is $342 per night."
    # the spoken answer carries BOTH halves, document first (the legacy combination)
    assert r.spoken is not None
    assert "$342 per night" in r.spoken
    assert "$380 per night" in r.spoken
    assert r.spoken.index("$342") < r.spoken.index("$380")
    assert r.calls == 1  # the web lookup is not a model call
    assert r.sources == [FILE]


@pytest.mark.asyncio
async def test_wholedoc_web_failure_falls_back_to_document_half_only() -> None:
    async def web(q: str) -> str | None:
        raise RuntimeError("the web lookup failed")

    r = await read_documents(
        "What is the New York lodging per diem?",
        context=_ctx(),
        request=_SpyRequest(
            _answer_reply(
                status="web",
                answer="The document says the base rate is $342 per night.",
                web_question="What is the New York lodging per diem in 2026?",
            )
        ),
        web=web,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    # the document half is still spoken, with the honest hedge; the question rides on
    # the result (the same fields the legacy lane's fallback carries)
    assert r.status == "accepted"
    assert r.web_text is None
    assert r.web_question == "What is the New York lodging per diem in 2026?"
    assert r.spoken is not None
    assert "$342 per night" in r.spoken
    assert r.spoken.endswith(" I couldn't confirm the rest on the web.")


@pytest.mark.asyncio
async def test_wholedoc_web_empty_reply_falls_back() -> None:
    async def web(q: str) -> str | None:
        return None  # the lookup returned nothing

    r = await read_documents(
        "What is the New York lodging per diem?",
        context=_ctx(),
        request=_SpyRequest(
            _answer_reply(
                status="web",
                answer="The document says the base rate is $342 per night.",
                web_question="What is the New York lodging per diem in 2026?",
            )
        ),
        web=web,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    assert r.status == "accepted"
    assert r.web_text is None
    assert r.spoken is not None
    assert r.spoken.endswith(" I couldn't confirm the rest on the web.")


@pytest.mark.asyncio
async def test_wholedoc_web_timeout_falls_back() -> None:
    async def web(q: str) -> str | None:
        await asyncio.sleep(5.0)  # longer than the remaining budget
        return "too late"

    r = await read_documents(
        "What is the New York lodging per diem?",
        context=_ctx(),
        request=_SpyRequest(
            _answer_reply(
                status="web",
                answer="The document says the base rate is $342 per night.",
                web_question="What is the New York lodging per diem in 2026?",
            )
        ),
        web=web,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=0.2,  # the web lookup gets what is left of the budget and times out
    )
    assert r.status == "accepted"
    assert r.web_text is None
    assert r.spoken is not None
    assert "$342 per night" in r.spoken
    assert r.spoken.endswith(" I couldn't confirm the rest on the web.")


@pytest.mark.asyncio
async def test_wholedoc_web_empty_document_half_speaks_the_web_half() -> None:
    # the documents give no part of their own: the spoken answer is the web half alone
    async def web(q: str) -> str | None:
        return "The 2026 web rate is $380 per night."

    r = await read_documents(
        "What is the New York lodging per diem in 2026?",
        context=_ctx(),
        request=_SpyRequest(
            _answer_reply(
                status="web",
                answer="",
                file=None,
                pages=[],
                quote=None,
                web_question="What is the New York lodging per diem in 2026?",
            )
        ),
        web=web,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    assert r.status == "accepted"
    assert r.web_text == "The 2026 web rate is $380 per night."
    assert r.spoken == "The 2026 web rate is $380 per night."


@pytest.mark.asyncio
async def test_wholedoc_web_without_callable_keeps_the_fall_through() -> None:
    # without a web callable (the harnesses) the fall-through DocResult("web") stands,
    # exactly as before the fix: the caller's own web fallback takes the question
    r = await read_documents(
        "What is the New York lodging per diem?",
        context=_ctx(),
        request=_SpyRequest(
            _answer_reply(
                status="web",
                answer="The document says the base rate is $342 per night.",
                web_question="What is the New York lodging per diem in 2026?",
            )
        ),
        web=None,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    assert r.status == "web"
    assert r.web_question == "What is the New York lodging per diem in 2026?"
    assert r.answer == "The document says the base rate is $342 per night."
    assert r.web_text is None


# ---- item 2: agent_server passes web to read_documents (the same web as legacy) --


class _ScriptedAgent:
    """The 281-suite's scripted agent: records hide() calls and answers plainly."""

    def __init__(self) -> None:
        self.hidden: list[frozenset[str]] = []
        self.tap = SimpleNamespace(usage={"requests": 0, "prompt": 0, "completion": 0, "cached": 0})

    async def ask(
        self, messages: Any, *, reset: bool, on_text: Any = None, **_: Any
    ) -> dict[str, Any]:
        if on_text:
            await on_text("ok")
        return {"status": "ok", "text": "ok", "cancelled": False}

    def hide(self, names: frozenset[str]) -> None:
        self.hidden.append(names)


def _server(tmp_path: Path) -> Any:
    from voice_pipeline.agent_server import AgentServer

    async def _no_request(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("the lane functions are spied; no model request may run")

    server = AgentServer(
        _ScriptedAgent(), [], tmp_path / "320_spy.jsonl", doc_json_request=_no_request
    )
    return server


@pytest.mark.asyncio
async def test_agent_passes_web_to_both_lanes_the_same_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the wholedoc lane must get the same web lookup the legacy lane gets: the closure
    # that reaches the web_answer tool through self.lookup
    import voice_pipeline.agent_server as agent_server_mod

    seen: dict[str, Any] = {}

    async def fake_ask_documents(*args: Any, **kwargs: Any) -> DocResult:
        seen["legacy_web"] = kwargs["web"]
        return DocResult("none")

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        seen["wholedoc_web"] = kwargs["web"]
        return DocResult("none")

    monkeypatch.setattr(agent_server_mod, "ask_documents", fake_ask_documents)
    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    server = _server(tmp_path)
    web_calls: list[dict[str, Any]] = []

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        if name == "web_answer":
            web_calls.append(dict(args))
            return "the web answer"
        return [{"source": FILE, "text": "New York City; $342"}]

    server.call_tool = fake_call_tool  # type: ignore[method-assign]

    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "legacy")
    await server._ask_docs("What is the per diem in New York?", "s1", NOW)
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    # a different question: _ask_docs caches its result per question, and the lane is
    # monkeypatched between the two calls
    await server._ask_docs("What is the per diem in Denver?", "s2", NOW)

    assert "legacy_web" in seen and "wholedoc_web" in seen
    # both lanes' web closures resolve through the same web_answer lookup
    assert await seen["legacy_web"]("probe") == "the web answer"
    assert await seen["wholedoc_web"]("probe") == "the web answer"
    assert web_calls[-2:] == [{"query": "probe"}, {"query": "probe"}]


@pytest.mark.asyncio
async def test_agent_wholedoc_reader_web_result_reaches_the_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the live bug: a status "web" reader result used to reach the miss path with the
    # document half discarded. With the web lookup wired into read_documents (item 2),
    # the partial answer comes back "accepted" with both halves, and the turn takes the
    # accepted route - the miss path never sees the status "web" fall-through.
    import voice_pipeline.agent_server as agent_server_mod

    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")

    async def fake_ask_documents(*args: Any, **kwargs: Any) -> DocResult:
        raise AssertionError("the legacy lane must not run on the wholedoc lane")

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        # exactly what the real read_documents now returns for a partial answer: the
        # web half resolved inline under the same budget
        return DocResult(
            "accepted",
            spoken="As per fy2026_per_diem.md: the base rate is $342. The 2026 web rate is $380.",
            answer="the base rate is $342",
            file=FILE,
            web_question="What is the New York lodging per diem in 2026?",
            web_text="The 2026 web rate is $380.",
            sources=[FILE],
            calls=1,
        )

    monkeypatch.setattr(agent_server_mod, "ask_documents", fake_ask_documents)
    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    server = _server(tmp_path)

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        assert name == "doc_context", f"the wholedoc lane retrieves via doc_context, not {name}"
        return [{"source": FILE, "text": "New York City; $342"}]

    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    result = await server._ask_docs("What is the per diem in New York?", "s3", NOW)
    # the result is the reader's own (accepted, both halves) - nothing discarded
    assert result.status == "accepted"
    assert "$342" in (result.spoken or "") and "$380" in (result.spoken or "")
    assert result.web_text == "The 2026 web rate is $380."


@pytest.mark.asyncio
async def test_wholedoc_none_miss_still_reaches_the_compound_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ticket 320, the compound.answer check: the wholedoc lane's miss statuses must hit
    # the same compound split as the legacy lane's - a "none" miss (the wholedoc lane's
    # honest miss) still reaches compound.answer, and after item 2 a partial answer no
    # longer arrives as the status "web" the split condition never matched.
    import voice_pipeline.agent_server as agent_server_mod

    monkeypatch.setattr(agent_server_mod.compound, "COMPOUND", True)
    calls: list[str] = []

    async def fake_answer(*args: Any, **kwargs: Any) -> dict[str, Any] | None:
        calls.append("compound")
        return None  # fail-open: fall through to the existing answer

    monkeypatch.setattr(agent_server_mod.compound, "answer", fake_answer)

    server = _server(tmp_path)

    # the wholedoc lane's honest miss (item 2: partial answers are resolved, this is the
    # genuine no-answer case) reaches the miss turn exactly like the legacy "none"
    async def on_text(_text: str) -> None:
        pass

    await server._docs_miss_turn(
        DocResult("none", sources=[FILE]),
        0.1,
        "Is the Denver rate in my files and what is it on the web?",
        [{"role": "user", "content": "Is the Denver rate in my files and what is it on the web?"}],
        on_text,
        None,
        None,
    )
    assert calls == ["compound"]


# ---- item 3: the budget subtracts retrieval time (fake clock) --------------------


class _FakeTime:
    """A controllable monotonic clock: retrieval time is faked, never slept."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _spy_wait_for(monkeypatch: pytest.MonkeyPatch) -> list[float | None]:
    """Record the timeout each wait_for gets, then let the call run (the fakes return
    at once; only the recorded timeout is asserted on)."""
    timeouts: list[float | None] = []

    async def spy_wait_for(coro: Any, timeout: float | None = None) -> Any:
        timeouts.append(timeout)
        return await coro

    monkeypatch.setattr(doc_reader_mod.asyncio, "wait_for", spy_wait_for)  # type: ignore[arg-type]
    return timeouts


@pytest.mark.asyncio
async def test_budget_subtracts_the_retrieval_time(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_time = _FakeTime()
    monkeypatch.setattr(doc_reader_mod, "time", fake_time)
    timeouts = _spy_wait_for(monkeypatch)

    async def slow_ctx(q: str) -> list[dict[str, Any]]:
        fake_time.advance(4.0)  # the retrieval eats 4 s of the turn's budget
        return [dict(p) for p in _passages()]

    r = await read_documents(
        "What is the lodging per diem in New York City?",
        context=slow_ctx,
        request=_SpyRequest(_answer_reply()),
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    assert r.status == "accepted"
    assert len(timeouts) == 1
    # the model call gets what is LEFT of the budget: 6.0 - 4.0, not the full 6.0
    assert timeouts[0] is not None
    assert timeouts[0] == pytest.approx(2.0, abs=0.05)


@pytest.mark.asyncio
async def test_budget_without_retrieval_delay_keeps_the_full_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the control: with an instant retrieval the model call still gets the full budget
    fake_time = _FakeTime()
    monkeypatch.setattr(doc_reader_mod, "time", fake_time)
    timeouts = _spy_wait_for(monkeypatch)

    r = await read_documents(
        "What is the lodging per diem in New York City?",
        context=_ctx(),
        request=_SpyRequest(_answer_reply()),
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    assert r.status == "accepted"
    assert len(timeouts) == 1
    assert timeouts[0] == pytest.approx(6.0, abs=0.05)


@pytest.mark.asyncio
async def test_retrieval_eating_the_whole_budget_is_a_timeout_without_model_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the retrieval consumed the whole turn budget before the model call could fit:
    # an honest miss, and the model is never called
    fake_time = _FakeTime()
    monkeypatch.setattr(doc_reader_mod, "time", fake_time)
    timeouts = _spy_wait_for(monkeypatch)

    async def slow_ctx(q: str) -> list[dict[str, Any]]:
        fake_time.advance(7.0)  # more than the whole 6 s budget
        return [dict(p) for p in _passages()]

    req = _SpyRequest(_answer_reply())
    r = await read_documents(
        "What is the lodging per diem in New York City?",
        context=slow_ctx,
        request=req,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=6.0,
    )
    assert r.status == "timeout"
    assert r.calls == 0
    assert req.call_count == 0
    assert timeouts == []  # the model call never ran
