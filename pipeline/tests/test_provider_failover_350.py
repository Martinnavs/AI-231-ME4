"""Offline tests for pipeline/src/voice_pipeline/provider_failover.py (ticket 350).

No network, no Gemini, no OpenRouter: scripted fake request callables and a MockTransport.
The live failover test (the owner's one call with FORCE_GEMINI_FAIL=1) is NOT here.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from google.genai import errors

from voice_pipeline import agent
from voice_pipeline import ask_documents as ask_documents_module
from voice_pipeline import doc_answer as doc_answer_module
from voice_pipeline import provider_failover as pf
from voice_pipeline.ask_documents import ask_documents

# the same fixed Manila date the other suites use
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))

REPLY = {
    "status": "answer",
    "answer": "42",
    "file": "f.md",
    "quotes": ["q"],
    "calc": None,
    "web_question": None,
}
REPLY_JSON = json.dumps(REPLY)
SCHEMA: dict[str, Any] = {"type": "object", "properties": {"status": {"type": "string"}}}


# --- fakes -----------------------------------------------------------------------------


class FakeGemini:
    """The lane's request: records every call, then answers or raises the scripted item."""

    def __init__(self, reply: str | Exception = REPLY_JSON):
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, system: str, content: str, *args: Any, **kwargs: Any) -> str:
        self.calls.append({"system": system, "content": content, "args": args, "kwargs": kwargs})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _or_reply(content: str, cost: float | None = None) -> tuple[int, dict[str, Any]]:
    """One OpenRouter chat-completions reply with usage (the shape the module parses)."""
    usage: dict[str, Any] = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    if cost is not None:
        usage["cost"] = cost
    return 200, {"choices": [{"message": {"content": content}}], "usage": usage}


def _or_client(item: tuple[int, dict[str, Any]] | Exception) -> tuple[httpx.AsyncClient, list[Any]]:
    """A MockTransport OpenRouter that answers (or fails) the same way every time."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if isinstance(item, Exception):
            raise item
        status, data = item
        return httpx.Response(status, json=data)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


class _Hang(httpx.AsyncBaseTransport):
    """An OpenRouter that never answers: the lane's own time budget must cap the failover."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200, json={})


def _err402() -> Exception:
    return errors.ClientError(
        402,
        {
            "error": {
                "code": 402,
                "message": "Your credits have been depleted.",
                "status": "PAYMENT_REQUIRED",
            }
        },
    )


def _err429() -> Exception:
    return errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": "Quota exceeded for quota metric 'generate_content'.",
                "status": "RESOURCE_EXHAUSTED",
            }
        },
    )


def _err503() -> Exception:
    return errors.ServerError(
        503, {"error": {"code": 503, "message": "Backend Error", "status": "UNAVAILABLE"}}
    )


def _err400() -> Exception:
    return errors.ClientError(
        400,
        {"error": {"code": 400, "message": "Invalid JSON schema", "status": "INVALID_ARGUMENT"}},
    )


def _http_err(status: int) -> Exception:
    """The httpx shape the web lane's raise_for_status raises (402/503 in the field)."""
    request = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models")
    return httpx.HTTPStatusError(
        "error", request=request, response=httpx.Response(status, request=request)
    )


def _passage() -> dict[str, Any]:
    return {
        "source": "f.md",
        "id": "f.md#0",
        "section": "",
        "page": None,
        "file_date": "2026-01-01",
        "text": "New York City; Lodging; M&IE. The lodging per diem is $342.",
        "score": 1.0,
        "coverage": 1.0,
        "part": "chunk",
    }


# --- fixtures ----------------------------------------------------------------------------


@pytest.fixture(autouse=True)
async def _failover_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """A fresh key file, the ledger off (never touch the repo's out/spend_ledger.csv), a clean
    stick, and the shared clients closed at the end (also the genai sessions the wiring tests
    create through the real request builders)."""
    for var in (
        "PROVIDER_FAILOVER",
        "PROVIDER_FAILOVER_ORDER",
        "PROVIDER_FAILOVER_COOLDOWN_S",
        "FORCE_GEMINI_FAIL",
        "OPENROUTER_KEY_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    key_file = tmp_path / "openrouter" / "api-key.txt"
    key_file.parent.mkdir()
    key_file.write_text("***\n")
    monkeypatch.setenv("PROVIDER_FAILOVER_LEDGER", "none")
    monkeypatch.setattr(pf, "OPENROUTER_KEY_FILE", key_file)
    pf.reset_state()
    yield
    pf.reset_state()
    await pf.close_sessions()
    await agent.close_llm_sessions()


# --- the wrapper: fail over on a provider error -----------------------------------------


@pytest.mark.parametrize(
    "name", ["402", "429", "503", "500", "timeout", "connect", "http402", "http503"]
)
async def test_provider_errors_fail_over_to_openrouter(name: str) -> None:
    mapping = {
        "402": _err402(),
        "429": _err429(),
        "503": _err503(),
        "500": _http_err(500),
        "timeout": TimeoutError("read timed out"),
        "connect": httpx.ConnectError("connection refused"),
        "http402": _http_err(402),
        "http503": _http_err(503),
    }
    gem = FakeGemini(mapping[name])
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(gem, client=client, tag="doc-lane")
    out = await req("SYS", "CONTENT", SCHEMA)
    assert json.loads(out) == REPLY
    assert len(gem.calls) == 1  # one Gemini attempt
    assert len(seen) == 1  # one OpenRouter attempt
    payload = json.loads(seen[0].content)
    assert payload["model"] == "google/gemini-3.1-flash-lite"  # the SAME model, not the bench one
    assert payload["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "CONTENT"},
    ]
    assert payload["response_format"] == {"type": "json_object"}  # the failover model is unverified
    assert payload["usage"] == {"include": True}
    assert payload["max_tokens"] == pf.OR_DEFAULT_MAX_TOKENS  # no thinking, no allowance
    assert "reasoning" not in payload
    assert seen[0].headers["Authorization"] == "Bearer ***"  # the key is sent, never printed
    assert pf.get_state().stuck == "openrouter"  # it sticks for the cool-down


async def test_reasoning_effort_goes_out_when_thinking_is_set() -> None:
    gem = FakeGemini(_err402())
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(gem, client=client)
    await req("SYS", "CONTENT", SCHEMA, "LOW", 1500)  # positional thinking + max_output_tokens
    payload = json.loads(seen[0].content)
    assert payload["reasoning"] == {"effort": "low"}
    assert payload["max_tokens"] == 1500 + pf.REASONING_ALLOWANCE


async def test_non_failover_error_is_the_callers_own_and_never_fails_over() -> None:
    """A 400 bad request is a prompt/schema bug: failing over would pay for a second failure."""
    gem = FakeGemini(_err400())
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(gem, client=client)
    with pytest.raises(errors.ClientError) as err:
        await req("SYS", "CONTENT", SCHEMA)
    assert type(err.value).__name__ == "ClientError"  # the original error, unmodified
    assert seen == []
    assert len(gem.calls) == 1


async def test_both_fail_raises_bounded_no_infinite_retry() -> None:
    gem = FakeGemini(_err402())
    client, seen = _or_client((500, {"error": {"message": "openrouter is down"}}))
    req = pf.wrap(gem, client=client)
    with pytest.raises(pf.OpenRouterError) as err:
        await req("SYS", "CONTENT", SCHEMA)
    assert err.value.status == 500
    assert len(gem.calls) == 1 and len(seen) == 1  # one attempt per provider, exactly two calls


# --- the lane's existing error behaviour stands -----------------------------------------


async def test_lane_both_fail_is_the_existing_error_result() -> None:
    """Through the real ask_documents: both providers down is DocResult("error"), as today."""
    gem = FakeGemini(_err402())
    client, seen = _or_client((500, {"error": {"message": "openrouter is down"}}))
    req = pf.wrap(gem, client=client)

    async def ctx(q: str) -> list[dict[str, Any]]:
        return [_passage()]

    r = await ask_documents(
        "What is the lodging per diem in New York?", context=ctx, request=req, now=NOW
    )
    assert r.status == "error"
    assert len(gem.calls) + len(seen) == 2  # bounded: one attempt per provider


async def test_lane_time_budget_caps_the_failover() -> None:
    """The lane's own wait_for(budget_s) caps the whole gemini+openrouter sequence."""
    gem = FakeGemini(_err402())
    client = httpx.AsyncClient(transport=_Hang())
    req = pf.wrap(gem, client=client, timeout_s=25.0)

    async def ctx(q: str) -> list[dict[str, Any]]:
        return [_passage()]

    r = await ask_documents(
        "What is the lodging per diem in New York?", context=ctx, request=req, budget_s=0.2, now=NOW
    )
    assert r.status == "timeout"
    await client.aclose()


async def test_lane_gemini_healthy_is_identical_to_today() -> None:
    """Gemini answering: the lane result is exactly the Gemini reply, no OpenRouter traffic."""
    healthy = json.dumps(
        {
            "status": "answer",
            "answer": "$342 per night.",
            "file": "f.md",
            "quotes": ["The lodging per diem is $342"],
        }
    )
    gem = FakeGemini(healthy)
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(gem, client=client)

    async def ctx(q: str) -> list[dict[str, Any]]:
        return [_passage()]

    r = await ask_documents(
        "What is the lodging per diem in New York?", context=ctx, request=req, now=NOW
    )
    assert r.status == "accepted"
    assert r.answer == "$342 per night."
    assert seen == []  # no OpenRouter call was even attempted
    assert len(gem.calls) == 1  # the same single call as today


# --- cool-down stick and reset -----------------------------------------------------------


async def test_cool_down_sticks_and_switches_back(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="voice_pipeline.provider_failover")
    clock_now = [0.0]
    state = pf.FailoverState()
    gem = FakeGemini(_err402())
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(
        gem, client=client, state=state, cooldown_s_override=3600.0, clock=lambda: clock_now[0]
    )

    await req("S", "c1")  # gemini 402 -> openrouter, sticks
    await req("S", "c2")  # the stick: straight to openrouter
    assert len(gem.calls) == 1  # the second turn did not pay the failed Gemini call
    assert len(seen) == 2
    assert any("gemini -> openrouter" in r.message for r in caplog.records)  # the switch line

    clock_now[0] += 3601.0  # the cool-down is over
    gem.reply = REPLY_JSON  # and Gemini answers again
    out = await req("S", "c3")
    assert out == REPLY_JSON
    assert len(gem.calls) == 2 and len(seen) == 2  # it tried Gemini first, and it answered
    assert state.last == "gemini"
    assert any("switched back to gemini" in r.message for r in caplog.records)


# --- the flag ----------------------------------------------------------------------------


@pytest.mark.parametrize("off", ["0", "false", "off", "no"])
async def test_flag_off_returns_the_bare_request_and_never_calls_openrouter(
    off: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROVIDER_FAILOVER", off)
    assert pf.enabled() is False
    gem = FakeGemini(_err402())
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(gem, client=client)
    assert req is gem  # returned unchanged
    with pytest.raises(errors.ClientError):
        await req("SYS", "CONTENT", SCHEMA)  # the Gemini error propagates as today
    assert seen == []


async def test_order_openrouter_first_gemini_second(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROVIDER_FAILOVER_ORDER", "openrouter,gemini")
    client, seen = _or_client((402, {"error": {"message": "no credits left"}}))
    gem = FakeGemini(REPLY_JSON)  # OpenRouter down, Gemini fine: the other direction
    req = pf.wrap(gem, client=client)
    out = await req("SYS", "CONTENT", SCHEMA)
    assert out == REPLY_JSON
    assert len(seen) == 1 and len(gem.calls) == 1


# --- the key -----------------------------------------------------------------------------


async def test_key_missing_is_a_clean_error_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pf, "OPENROUTER_KEY_FILE", Path("/nonexistent/openrouter/api-key.txt"))
    gem = FakeGemini(_err402())
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(gem, client=client)
    with pytest.raises(pf.OpenRouterError):
        await req("SYS", "CONTENT", SCHEMA)
    assert len(gem.calls) == 1

    async def ctx(q: str) -> list[dict[str, Any]]:
        return [_passage()]

    r = await ask_documents(
        "What is the lodging per diem in New York?", context=ctx, request=req, now=NOW
    )
    assert r.status == "error"  # the lane's existing behaviour


async def test_key_is_read_lazily_only_on_failover() -> None:
    reads = 0
    real_read = pf.read_openrouter_key

    def counting_read() -> str | None:
        nonlocal reads
        reads += 1
        return real_read()

    pf.read_openrouter_key = counting_read
    try:
        gem = FakeGemini(REPLY_JSON)  # healthy: the key must never be touched
        client, seen = _or_client(_or_reply(REPLY_JSON))
        req = pf.wrap(gem, client=client)
        await req("SYS", "CONTENT", SCHEMA)
        assert reads == 0 and seen == []
    finally:
        pf.read_openrouter_key = real_read


# --- the reply handling ------------------------------------------------------------------


async def test_json_tolerance_prose_around_the_object() -> None:
    """OpenRouter may not enforce the schema: text around the object is tolerated."""
    messy = (
        'Sure, here is the verdict:\n{"status": "answer", "answer": "42", '
        '"file": "f.md", "quotes": []}\nHope that helps!'
    )
    gem = FakeGemini(_err402())
    client, seen = _or_client(_or_reply(messy))
    req = pf.wrap(gem, client=client)
    out = await req("SYS", "CONTENT", SCHEMA)
    assert json.loads(out) == {"status": "answer", "answer": "42", "file": "f.md", "quotes": []}


async def test_text_lane_reply_comes_back_untouched() -> None:
    """The doc-answer text lane: no response_format goes out, the reply is not re-parsed."""
    gem = FakeGemini(_err402())
    text = "ANSWER: $342 per night\nQUOTE: The lodging per diem is $342."
    client, seen = _or_client(_or_reply(text))
    req = pf.wrap(gem, json_reply=False, client=client)
    out = await req("SYS", "CONTENT")
    assert out == text
    assert "response_format" not in json.loads(seen[0].content)


# --- FORCE_GEMINI_FAIL (the live failover test's offline twin) ---------------------------


async def test_force_gemini_fail_never_calls_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORCE_GEMINI_FAIL", "1")
    gem = FakeGemini(REPLY_JSON)  # must never run
    client, seen = _or_client(_or_reply(REPLY_JSON))
    req = pf.wrap(gem, client=client)
    out = await req("SYS", "CONTENT", SCHEMA)
    assert json.loads(out) == REPLY
    assert gem.calls == []  # no Gemini call, no network
    assert len(seen) == 1


# --- the spend ledger --------------------------------------------------------------------


async def test_spend_ledger_row_uses_the_reported_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = tmp_path / "spend.csv"
    monkeypatch.setenv("PROVIDER_FAILOVER_LEDGER", str(ledger))
    gem = FakeGemini(_err402())
    client, seen = _or_client(_or_reply(REPLY_JSON, cost=0.000123))
    req = pf.wrap(gem, client=client, tag="doc-lane")
    await req("SYS", "CONTENT", SCHEMA)
    rows = ledger.read_text().splitlines()
    assert rows[0].split(",") == list(pf._SPEND_CSV_FIELDS)
    ts, tag, backend, model, prompt, output, est = rows[1].split(",")
    assert (tag, backend, model, prompt, output, est) == (
        "doc-lane",
        "openrouter",
        "google/gemini-3.1-flash-lite",
        "100",
        "20",
        "0.000123",
    )
    assert ts  # a timestamp was written


async def test_spend_ledger_estimates_when_cost_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = tmp_path / "spend.csv"
    monkeypatch.setenv("PROVIDER_FAILOVER_LEDGER", str(ledger))
    gem = FakeGemini(_err402())
    client, seen = _or_client(_or_reply(REPLY_JSON))  # usage without a cost
    req = pf.wrap(gem, client=client, tag="doc-lane")
    await req("SYS", "CONTENT", SCHEMA)
    est = ledger.read_text().splitlines()[1].split(",")[-1]
    assert est == f"{(100 * 0.30 + 20 * 2.50) / 1e6:.6f}"  # the scripts' UNVERIFIED price


# --- small pure helpers -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"status": "none"}', {"status": "none"}),
        ("pre-amble text\n[1, 2, 3]\ntrailing", [1, 2, 3]),
        ('  {"a": 1}  ', {"a": 1}),
    ],
)
def test_loads_first(raw: str, expected: Any) -> None:
    assert pf.loads_first(raw) == expected


@pytest.mark.parametrize(
    ("thinking", "expected"),
    [
        (None, None),
        ("MINIMAL", "low"),
        ("LOW", "low"),
        ("MEDIUM", "medium"),
        ("HIGH", "high"),
        ("BOGUS", None),
    ],
)
def test_reasoning_effort(thinking: str | None, expected: str | None) -> None:
    assert pf.reasoning_effort(thinking) == expected


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_err402(), True),
        (_err429(), True),
        (_err503(), True),
        (_http_err(402), True),
        (_http_err(503), True),
        (TimeoutError(), True),
        (httpx.ConnectError("refused"), True),
        (httpx.ReadTimeout("timed out"), True),
        (_err400(), False),  # the caller's own error
        (ValueError("reply was not JSON"), False),
        (RuntimeError("quota metric exceeded"), True),  # the message classifier
    ],
)
def test_is_failover_error(exc: Exception, expected: bool) -> None:
    assert pf.is_failover_error(exc) is expected


# --- wiring: the production builders return a wrapped request ----------------------------


async def test_gemini_json_request_is_wrapped_for_failover(monkeypatch: pytest.MonkeyPatch) -> None:
    """The document lane's real builder: FORCE_GEMINI_FAIL=1 (no network) proves the returned
    request fails over and hands OpenRouter the lane's own system, content and schema."""
    monkeypatch.setenv("FORCE_GEMINI_FAIL", "1")
    monkeypatch.setattr(ask_documents_module, "read_key", lambda name: "fake-gemini-key")
    or_calls: list[dict[str, Any]] = []

    async def fake_or_call(system: str, content: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        or_calls.append({"system": system, "content": content, **kwargs})
        return '{"status": "none"}', {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(pf, "openrouter_call", fake_or_call)
    req = await ask_documents_module.gemini_json_request()
    out = await req(ask_documents_module.SYSTEM, "the content", ask_documents_module.REPLY_SCHEMA)
    assert json.loads(out) == {"status": "none"}
    assert or_calls, "the OpenRouter call must have run"
    call = or_calls[0]
    assert call["system"] == ask_documents_module.SYSTEM
    assert call["content"] == "the content"
    assert call["schema"] is ask_documents_module.REPLY_SCHEMA
    assert call["json_reply"] is True


async def test_doc_answer_geminirequest_is_wrapped_for_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The text lane's real builder: the reply comes back untouched, no response_format."""
    monkeypatch.setenv("FORCE_GEMINI_FAIL", "1")
    monkeypatch.setattr(doc_answer_module, "read_key", lambda name: "fake-gemini-key")
    or_calls: list[dict[str, Any]] = []

    async def fake_or_call(system: str, content: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        or_calls.append({"system": system, "content": content, **kwargs})
        return "ANSWER: the answer\nQUOTE: some quote", {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(pf, "openrouter_call", fake_or_call)
    req = await doc_answer_module.gemini_request()
    out = await req(doc_answer_module.SYSTEM, "the content")
    assert out == "ANSWER: the answer\nQUOTE: some quote"
    call = or_calls[0]
    assert call["system"] == doc_answer_module.SYSTEM
    assert call["content"] == "the content"
    assert call["json_reply"] is False
