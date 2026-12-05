"""Offline tests for ticket 417: GLM hard-mode via OpenRouter ("use GLM")."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

import voice_pipeline.agent_server as agent_server_mod
from voice_pipeline import hard_mode
from voice_pipeline import provider_failover as pf
from voice_pipeline.agent_server import AgentServer
from voice_pipeline.ask_documents import REPLY_SCHEMA, DocResult

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))


class _ScriptedAgent:
    """Minimal agent stub for AgentServer unit tests."""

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


@pytest.fixture(autouse=True)
async def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    for var in (
        "HARD_MODE_MODEL",
        "HARD_MODE_BUDGET_S",
        "HARD_MODE_WEB_MAX_CALLS",
        "OPENROUTER_KEY_FILE",
        "PROVIDER_FAILOVER_LEDGER",
    ):
        monkeypatch.delenv(var, raising=False)
    key_file = tmp_path / "openrouter" / "api-key.txt"
    key_file.parent.mkdir()
    key_file.write_text("sk-or-test-secret-key\n", encoding="utf-8")
    monkeypatch.setattr(pf, "OPENROUTER_KEY_FILE", key_file)
    monkeypatch.setenv("PROVIDER_FAILOVER_LEDGER", "none")
    pf.reset_state()
    yield
    pf.reset_state()
    await pf.close_sessions()


def _or_client(
    handler: Any,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# --- 1. detect_hard_mode -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("utterance", "expected_question"),
    [
        ("Use GLM, what is the Q4 revenue?", "what is the Q4 revenue?"),
        (
            "Use G L M. Can you fill out the counts for the daily cycle count?",
            "Can you fill out the counts for the daily cycle count?",
        ),
        ("Using GLM, what is the Q4 revenue?", "what is the Q4 revenue?"),
        ("With GLM 5.3, what are the liabilities?", "what are the liabilities?"),
        ("Switch to GLM flash, summarize the contract.", "summarize the contract."),
        ("Go with GLM 5.3 and compare the budgets.", "compare the budgets."),
        ("Try GLM mode on the lease agreement.", "on the lease agreement."),
        ("Ask GLM what the interest rate is.", "what the interest rate is."),
        ("Via GLM, what was the profit?", "what was the profit?"),
        ("Please use GLM, what is the cap?", "what is the cap?"),
        ("Using GLM please, what is the per diem?", "what is the per diem?"),
        ("GLM mode, what is the deadline?", "what is the deadline?"),
        ("Hard mode with GLM: what is the delta?", "what is the delta?"),
        ("What is the Q4 revenue, using GLM?", "What is the Q4 revenue?"),
        ("What is the Q4 revenue using GLM please?", "What is the Q4 revenue?"),
        ("What is the Q4 revenue? Use GLM.", "What is the Q4 revenue?"),
        ("What is the Q4 revenue and use GLM?", "What is the Q4 revenue?"),
        ("What, using GLM, is the Q4 revenue?", "What is the Q4 revenue?"),
        ("Compare Q3, with GLM flash, and Q4 totals.", "Compare Q3 and Q4 totals."),
    ],
)
def test_detect_hard_mode_cues(utterance: str, expected_question: str) -> None:
    cleaned, is_hard = hard_mode.detect_hard_mode(utterance)
    assert is_hard is True
    assert cleaned == expected_question


@pytest.mark.parametrize(
    "utterance",
    [
        "what is GLM",
        "what is GLM?",
        "who made GLM",
        "Tell me about GLM 5.3.",
        "How does GLM compare to Gemini?",
        "Does the report mention GLM?",
        "Does the report mention G L M?",
        "When was GLM flash released?",
        "What is the per diem in New York?",
        "Compare Q3 and Q4 revenue in my budget file.",
        "",
        "   ",
    ],
)
def test_detect_hard_mode_non_cues(utterance: str) -> None:
    cleaned, is_hard = hard_mode.detect_hard_mode(utterance)
    assert is_hard is False
    assert cleaned == utterance


# --- 2. openrouter_call(model=...) & key safety --------------------------------------------


async def test_openrouter_call_model_selection_and_spend_tag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"status": "none"}'}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10, "cost": 0.000042},
            },
        )

    ledger = tmp_path / "spend.csv"
    monkeypatch.setenv("PROVIDER_FAILOVER_LEDGER", str(ledger))
    client = _or_client(handler)
    try:
        await pf.openrouter_call(
            "SYS",
            "USR",
            model="z-ai/glm-5.3-flash",
            spend_tag="hard-mode",
            client=client,
        )
        await pf.openrouter_call("SYS", "USR", client=client)
    finally:
        await client.aclose()

    assert seen[0]["model"] == "z-ai/glm-5.3-flash"
    assert seen[1]["model"] == pf.OPENROUTER_MODEL

    rows = ledger.read_text(encoding="utf-8").splitlines()
    assert len(rows) == 2
    _ts, tag, backend, model, prompt, completion, est_usd = rows[1].split(",")
    assert (tag, backend, model, prompt, completion, est_usd) == (
        "hard-mode",
        "openrouter",
        "z-ai/glm-5.3-flash",
        "50",
        "10",
        "0.000042",
    )


async def test_openrouter_call_never_leaks_key(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-or-top-secret-never-leak-417"

    def fail_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": f"bad token {secret}"}})

    def fail_transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed with {secret}", request=request)

    caplog.set_level(logging.DEBUG)
    c_500 = _or_client(fail_500)
    c_tx = _or_client(fail_transport)
    try:
        with pytest.raises(pf.OpenRouterError) as err_500:
            await pf.openrouter_call("SYS", "USR", key=secret, model="z-ai/x", client=c_500)
        assert secret not in str(err_500.value)

        with pytest.raises(pf.OpenRouterError) as err_tx:
            await pf.openrouter_call("SYS", "USR", key=secret, model="z-ai/x", client=c_tx)
        assert secret not in str(err_tx.value)
    finally:
        await c_500.aclose()
        await c_tx.aclose()

    monkeypatch.setattr(pf, "OPENROUTER_KEY_FILE", Path("/nonexistent/or/key.txt"))
    with pytest.raises(pf.OpenRouterError) as err_missing:
        await pf.openrouter_call("SYS", "USR")
    assert secret not in str(err_missing.value)
    assert secret not in caplog.text


# --- 3. make_hard_json_request & make_hard_web ---------------------------------------------


async def test_make_hard_json_request_posts_hard_model_and_raises_without_failover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"status": "answer", "answer": "42"}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    ledger = tmp_path / "spend.csv"
    monkeypatch.setenv("PROVIDER_FAILOVER_LEDGER", str(ledger))
    client = _or_client(handler)
    try:
        req = hard_mode.make_hard_json_request(client=client)
        reply = await req("SYS", "CONTENT", REPLY_SCHEMA)
        await req("SYS", "CONTENT", REPLY_SCHEMA, thinking="LOW", max_output_tokens=1500)
    finally:
        await client.aclose()

    assert json.loads(reply) == {"status": "answer", "answer": "42"}
    assert seen[0]["model"] == hard_mode.HARD_MODE_MODEL
    assert seen[0]["reasoning"] == {"effort": "medium"}
    assert seen[1]["reasoning"] == {"effort": "low"}
    assert seen[1]["max_tokens"] == 1500 + pf.REASONING_ALLOWANCE
    rows = ledger.read_text(encoding="utf-8").splitlines()
    assert len(rows) == 3
    assert rows[1].split(",")[1] == "hard-mode"

    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "down"}})

    err_client = _or_client(err_handler)
    try:
        failing_req = hard_mode.make_hard_json_request(client=err_client)
        with pytest.raises(pf.OpenRouterError):
            await failing_req("SYS", "CONTENT", REPLY_SCHEMA)
    finally:
        await err_client.aclose()


async def test_make_hard_web_hosts_failures_and_call_cap() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        if len(seen) == 2:
            return httpx.Response(500, json={"error": {"message": "upstream"}})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "The 2026 rate is $380.",
                            "annotations": [
                                {"url_citation": {"url": "https://gsa.gov/per-diem"}},
                                {"url_citation": {"url": "https://gsa.gov/other"}},
                                {"url_citation": {"url": "https://irs.gov/rates"}},
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            },
        )

    client = _or_client(handler)
    try:
        web = hard_mode.make_hard_web("2026-12-05", client=client, max_calls=2)
        first = await web("New York per diem 2026")
        second = await web("Failing query")
        third = await web("Over cap query")
    finally:
        await client.aclose()

    assert first == "The 2026 rate is $380. Sources: gsa.gov, irs.gov."
    assert second is None
    assert third is None
    assert len(seen) == 2
    assert seen[0]["model"] == f"{hard_mode.HARD_MODE_MODEL}:online"
    assert seen[0]["max_tokens"] == 3000
    assert seen[0]["reasoning"] == {"effort": "low"}


def test_hard_mode_budget_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    assert hard_mode.hard_mode_budget_s() == 900.0
    monkeypatch.setenv("HARD_MODE_BUDGET_S", "0")
    assert hard_mode.hard_mode_budget_s() == 3600.0
    monkeypatch.setenv("HARD_MODE_BUDGET_S", "-10")
    assert hard_mode.hard_mode_budget_s() == 3600.0
    monkeypatch.setenv("HARD_MODE_BUDGET_S", "1200")
    assert hard_mode.hard_mode_budget_s() == 1200.0


# --- 4. agent_server._ask_docs wiring ------------------------------------------------------


async def test_ask_docs_hard_mode_wires_request_web_budget_and_cascade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)
    monkeypatch.setenv("DOC_LOOP", "1")

    step0_seen: dict[str, Any] = {}
    cascade_seen: dict[str, Any] = {}
    or_calls: list[dict[str, Any]] = []

    async def fake_or_call(system: str, content: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        or_calls.append({"system": system, "content": content, **kwargs})
        return '{"status": "none"}', {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(pf, "openrouter_call", fake_or_call)

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        step0_seen["args"] = args
        step0_seen["kwargs"] = kwargs
        return DocResult("none", calls=1)

    async def fake_cascade(*args: Any, **kwargs: Any) -> tuple[DocResult, dict[str, Any]]:
        cascade_seen["args"] = args
        cascade_seen["kwargs"] = kwargs
        return DocResult("accepted", spoken="As per q4.pdf: $42.", sources=["q4.pdf"]), {}

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    monkeypatch.setattr(agent_server_mod.doc_loop, "cascade", fake_cascade)

    async def default_request(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("default Gemini request must not be passed in hard mode")

    server = AgentServer(
        _ScriptedAgent(), [], tmp_path / "hard.jsonl", doc_json_request=default_request
    )

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        if name == "web_answer":
            raise AssertionError("hard mode must use OpenRouter web, not web_answer")
        return []

    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    spoken_progress: list[str] = []

    async def on_say(text: str) -> None:
        spoken_progress.append(text)

    res = await server._ask_docs("Use GLM, what is the Q4 total?", "s1", NOW, on_say)
    assert res.status == "accepted"
    assert spoken_progress == ["Thinking this through with GLM."]

    assert step0_seen["args"] == ("what is the Q4 total?",)
    assert step0_seen["kwargs"]["budget_s"] == hard_mode.HARD_MODE_BUDGET_S
    assert step0_seen["kwargs"]["request"] is not default_request
    assert cascade_seen["args"][0] == "what is the Q4 total?"
    assert cascade_seen["kwargs"]["budget_s"] == hard_mode.HARD_MODE_BUDGET_S
    assert cascade_seen["kwargs"]["request"] is step0_seen["kwargs"]["request"]
    assert cascade_seen["kwargs"]["web"] is step0_seen["kwargs"]["web"]

    reply = await step0_seen["kwargs"]["request"]("SYS", "CONTENT")
    assert json.loads(reply) == {"status": "none"}
    assert or_calls and or_calls[0]["model"] == hard_mode.HARD_MODE_MODEL


async def test_ask_docs_without_cue_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)
    seen: dict[str, Any] = {}

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        seen["args"] = args
        seen["kwargs"] = kwargs
        return DocResult("none")

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    async def default_request(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("spied")

    server = AgentServer(
        _ScriptedAgent(), [], tmp_path / "default.jsonl", doc_json_request=default_request
    )
    web_calls: list[dict[str, Any]] = []

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        if name == "web_answer":
            web_calls.append(dict(args))
            return "the web answer"
        return []

    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    said: list[str] = []

    async def on_say(text: str) -> None:
        said.append(text)

    await server._ask_docs("What is the per diem in New York?", "s1", NOW, on_say)
    assert seen["args"] == ("What is the per diem in New York?",)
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
    assert seen["kwargs"]["request"] is default_request
    assert seen["kwargs"]["budget_s"] == agent_server_mod.DOCS_READER_BUDGET_S
    assert await seen["kwargs"]["web"]("probe") == "the web answer"
    assert web_calls == [{"query": "probe"}]
    assert said == []


async def test_ask_docs_cue_without_key_uses_default_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)
    missing_key = tmp_path / "missing-secret-dir" / "api-key.txt"
    monkeypatch.setattr(pf, "OPENROUTER_KEY_FILE", missing_key)

    seen: dict[str, Any] = {}

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        seen["args"] = args
        seen["kwargs"] = kwargs
        return DocResult("none")

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    async def default_request(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("spied")

    server = AgentServer(
        _ScriptedAgent(), [], tmp_path / "nokey.jsonl", doc_json_request=default_request
    )
    web_calls: list[dict[str, Any]] = []

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        if name == "web_answer":
            web_calls.append(dict(args))
            return "default web"
        return []

    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    said: list[str] = []

    async def on_say(text: str) -> None:
        said.append(text)

    caplog.set_level(logging.WARNING)
    await server._ask_docs("Use GLM, what is the per diem in New York?", "s1", NOW, on_say)

    assert seen["args"] == ("what is the per diem in New York?",)
    assert seen["kwargs"]["request"] is default_request
    assert seen["kwargs"]["budget_s"] == agent_server_mod.DOCS_READER_BUDGET_S
    assert await seen["kwargs"]["web"]("probe") == "default web"
    assert web_calls == [{"query": "probe"}]
    assert said == []
    assert any("OpenRouter key" in r.message for r in caplog.records)
    assert str(missing_key) not in caplog.text


@pytest.fixture(autouse=True)
def _hard_mode_on_for_these_tests(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    if "default_off" not in request.node.name:
        monkeypatch.setenv("DOC_HARD_MODE", "1")


def test_hard_mode_default_off_until_the_recap_ships(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_HARD_MODE", raising=False)
    assert hard_mode.hard_mode_enabled() is False
    for truthy in ("1", "true", "ON", "yes"):
        monkeypatch.setenv("DOC_HARD_MODE", truthy)
        assert hard_mode.hard_mode_enabled() is True
    monkeypatch.setenv("DOC_HARD_MODE", "0")
    assert hard_mode.hard_mode_enabled() is False


def test_hard_mode_defaults_to_glm_pinned_to_cohere(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HARD_MODE_MODEL", raising=False)
    monkeypatch.delenv("HARD_MODE_PROVIDER", raising=False)
    assert hard_mode.DEFAULT_HARD_MODE_MODEL == "z-ai/glm-5.3-flash"
    assert hard_mode.hard_mode_provider() == "Cohere"
    monkeypatch.setenv("HARD_MODE_PROVIDER", "Fireworks")
    assert hard_mode.hard_mode_provider() == "Fireworks"
    monkeypatch.setenv("HARD_MODE_PROVIDER", "  ")
    assert hard_mode.hard_mode_provider() is None  # an empty value lets OpenRouter choose


@pytest.mark.asyncio
async def test_openrouter_call_pins_the_upstream_provider_only_when_asked() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"cost": 0.0}}
        )

    client = _or_client(handler)
    try:
        await pf.openrouter_call(
            "S", "U", model="z-ai/glm-5.3-flash", provider="Cohere", client=client
        )
        await pf.openrouter_call("S", "U", client=client)
    finally:
        await client.aclose()
    assert seen[0]["provider"] == {"order": ["Cohere"], "allow_fallbacks": False}
    assert "provider" not in seen[1]
