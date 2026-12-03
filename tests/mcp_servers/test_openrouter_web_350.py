"""Ticket 350: the web answer fails over to OpenRouter when Gemini is down.

Offline: a scripted transport over the Gemini, OpenRouter and Tavily endpoints. No network,
no live key. The live failover test is the orchestrator's one call with FORCE_GEMINI_FAIL=1.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastmcp import Client

from voice_agent.mcp_servers import gemini_grounding, tavily_search
from voice_agent.mcp_servers.gemini_grounding import Ledger
from voice_agent.mcp_servers.tavily_search import build_server

TAVILY = {"answer": "Tavily says Leonardo painted it.", "results": [{"content": "Mona Lisa"}]}
SEARCHED = {
    "candidates": [
        {
            "content": {
                "parts": [{"text": "**Isko Moreno** is the mayor.\nHe took office in 2025."}]
            },
            "groundingMetadata": {
                "webSearchQueries": ["mayor of manila"],
                "groundingChunks": [{"web": {"title": "Manila - Wikipedia"}}],
            },
        }
    ],
    "usageMetadata": {"totalTokenCount": 83},
}
OR_MAYOR = {
    "choices": [
        {
            "message": {
                "content": "Isko Moreno is the mayor of Manila. He took office in 2025.",
                "annotations": [
                    {
                        "type": "url_citation",
                        "url_citation": {
                            "url": "https://en.wikipedia.org/wiki/Manila",
                            "title": "Manila - Wikipedia",
                            "start_index": 0,
                            "end_index": 38,
                        },
                    }
                ],
            }
        }
    ],
    "usage": {
        "prompt_tokens": 80,
        "completion_tokens": 31,
        "total_tokens": 111,
        "cost": 0.0002,
    },
}
OR_MONA = {
    "choices": [{"message": {"content": "Leonardo da Vinci painted the Mona Lisa."}}],
    "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
}


def _or(item: dict) -> httpx.Response:
    return httpx.Response(200, json=item)


def _http_err(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", gemini_grounding.GEMINI_URL)
    return httpx.HTTPStatusError(
        "error", request=request, response=httpx.Response(status, request=request)
    )


Item = httpx.Response | Exception | dict


def _wrap(item: Item) -> httpx.Response | Exception:
    """A dict is a 200 JSON reply; a Response or Exception is used as-is."""
    if isinstance(item, dict):
        return httpx.Response(200, json=item)
    return item


class Tri(httpx.AsyncBaseTransport):
    """Gemini, OpenRouter and Tavily on one transport with scripted replies. The gemini and
    openrouter scripts are lists (popped one at a time, the last repeats) or one item; a dict
    item is a 200 JSON reply."""

    def __init__(
        self,
        gemini: Item | list[Item],
        openrouter: Item | list[Item],
    ) -> None:
        self.g = [_wrap(x) for x in (gemini if isinstance(gemini, list) else [gemini])]
        self.o = [_wrap(x) for x in (openrouter if isinstance(openrouter, list) else [openrouter])]
        self.seen: list[httpx.Request] = []

    def _pop(self, pool: list[httpx.Response | Exception]) -> httpx.Response | Exception:
        item = pool.pop(0) if len(pool) > 1 else pool[0]
        return item

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        url = str(request.url)
        if url.startswith(gemini_grounding.GEMINI_URL):
            item = self._pop(self.g)
        elif url.startswith(gemini_grounding.OPENROUTER_URL):
            item = self._pop(self.o)
        elif url.startswith(tavily_search.TAVILY_URL):
            return httpx.Response(200, json=TAVILY)
        else:
            return httpx.Response(404)
        if isinstance(item, Exception):
            raise item
        return item

    def count(self, prefix: str) -> int:
        return len([r for r in self.seen if str(r.url).startswith(prefix)])


async def _ask(
    transport: Tri,
    query: str = "Who is the mayor of Manila?",
    gemini_key: str | None = "fake-gemini",
    ledger: Ledger | None = None,
    key: str | None = "fake-tavily",
) -> str:
    server = build_server(
        transport, key, None, grounding=True, gemini_key=gemini_key,
        ledger=ledger or Ledger(None),
    )  # fmt: skip
    async with Client(server) as client:
        result = await client.call_tool("web_answer", {"query": query})
    return str(result.structured_content["result"])


@pytest.fixture(autouse=True)
def _web_failover_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for var in ("PROVIDER_FAILOVER", "PROVIDER_FAILOVER_COOLDOWN_S", "FORCE_GEMINI_FAIL",
                "GEMINI_API_KEY", "OPENROUTER_KEY_FILE"):  # fmt: skip
        monkeypatch.delenv(var, raising=False)
    key_file = tmp_path / "openrouter" / "api-key.txt"
    key_file.parent.mkdir()
    key_file.write_text("***\n")
    monkeypatch.setattr(gemini_grounding, "OPENROUTER_KEY_FILE", key_file)


# --- the failover itself -------------------------------------------------------------------


@pytest.mark.parametrize("gemini_down", [httpx.Response(402), httpx.Response(429),
                                         httpx.Response(503), _http_err(402),
                                         httpx.ConnectError("down")])  # fmt: skip
async def test_gemini_down_fails_over_to_openrouter_web(
    gemini_down: httpx.Response | Exception,
) -> None:
    transport = Tri(gemini_down, OR_MAYOR)
    text = await _ask(transport)
    assert text == (
        "As per Wikipedia (the only source I found), "
        "Isko Moreno is the mayor of Manila. He took office in 2025."
    )
    assert transport.count(gemini_grounding.GEMINI_URL) == 1  # one failed Gemini attempt
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 1  # one OpenRouter attempt
    assert transport.count(tavily_search.TAVILY_URL) == 0  # no fall-back was needed
    # the OpenRouter request: the SAME model, the web plugin, the usage
    body = json.loads(transport.seen[1].content)
    assert body["model"] == gemini_grounding.OPENROUTER_MODEL
    assert body["plugins"] == [{"id": "web"}]
    assert body["reasoning"] == {"effort": "low"}
    assert body["usage"] == {"include": True}
    assert body["messages"][0]["role"] == "system" and "Cebu City" in body["messages"][0]["content"]
    assert body["messages"][1]["content"] == "Who is the mayor of Manila?"
    assert transport.seen[1].headers["Authorization"] == "Bearer ***"


async def test_gemini_working_makes_no_openrouter_call() -> None:
    """Healthy Gemini: the call count and the answer are exactly as today."""
    transport = Tri(httpx.Response(200, json=SEARCHED), OR_MAYOR)
    text = await _ask(transport)
    assert text == (
        "As per Wikipedia (the only source I found), Isko Moreno is the mayor. "
        "He took office in 2025."
    )
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 0


# --- the cool-down stick and the switch back -----------------------------------------------


async def test_the_cool_down_sticks_straight_to_openrouter() -> None:
    """One server, two lookups: after the first failover the second goes straight to
    OpenRouter - the failed Gemini call is not paid again."""
    transport = Tri(httpx.Response(402), [OR_MAYOR, OR_MONA])
    server = build_server(
        transport, "fake-tavily", None, grounding=True, gemini_key="fake", ledger=Ledger(None)
    )
    async with Client(server) as client:
        first = await client.call_tool("web_answer", {"query": "Who is the mayor of Manila?"})
        second = await client.call_tool("web_answer", {"query": "Who painted the Mona Lisa?"})
    assert "Isko Moreno" in str(first.structured_content["result"])
    assert str(second.structured_content["result"]) == "Leonardo da Vinci painted the Mona Lisa."
    assert transport.count(gemini_grounding.GEMINI_URL) == 1  # the second paid no Gemini call
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 2
    assert transport.count(tavily_search.TAVILY_URL) == 0


async def test_switch_back_to_gemini_after_the_cool_down(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PROVIDER_FAILOVER_COOLDOWN_S", "0")  # the stick lasts zero seconds
    transport = Tri([httpx.Response(402), SEARCHED], OR_MAYOR)
    server = build_server(
        transport, "fake-tavily", None, grounding=True, gemini_key="fake", ledger=Ledger(None)
    )
    async with Client(server) as client:
        first = await client.call_tool("web_answer", {"query": "Who is the mayor of Manila?"})
        second = await client.call_tool("web_answer", {"query": "Who is the vice mayor of Manila?"})
    assert "Isko Moreno" in str(first.structured_content["result"])
    # the cool-down is over and Gemini answers again: back to the primary, and it says so
    assert "Isko Moreno is the mayor. He took office in 2025." in str(
        second.structured_content["result"]
    )
    assert transport.count(gemini_grounding.GEMINI_URL) == 2
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 1
    assert "switched back to gemini" in capsys.readouterr().err


# --- off / no key / both down: the existing fall-back stands --------------------------------


async def test_flag_off_keeps_the_existing_tavily_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROVIDER_FAILOVER", "0")
    transport = Tri(httpx.Response(402), OR_MAYOR)
    assert await _ask(transport, "Who painted the Mona Lisa?") == TAVILY["answer"]
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 0


async def test_a_missing_openrouter_key_keeps_the_existing_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gemini_grounding, "OPENROUTER_KEY_FILE", Path("/nonexistent/key"))
    transport = Tri(httpx.Response(402), OR_MAYOR)
    assert await _ask(transport, "Who painted the Mona Lisa?") == TAVILY["answer"]
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 0  # nothing to call without a key


async def test_both_providers_down_keeps_the_existing_fallback() -> None:
    transport = Tri(httpx.Response(402), httpx.Response(500))
    assert await _ask(transport, "Who painted the Mona Lisa?") == TAVILY["answer"]
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 1  # one attempt, no loop


async def test_an_openrouter_that_gives_no_text_falls_back_to_tavily() -> None:
    empty = {"choices": [{"message": {"content": "  "}}], "usage": {}}
    transport = Tri(httpx.Response(402), empty)
    assert await _ask(transport, "Who painted the Mona Lisa?") == TAVILY["answer"]


# --- the live failover test's offline twin ---------------------------------------------------


async def test_force_gemini_fail_never_touches_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORCE_GEMINI_FAIL", "1")
    transport = Tri(SEARCHED, OR_MAYOR)  # gemini would answer if it were ever called
    text = await _ask(transport)
    assert text == (
        "As per Wikipedia (the only source I found), "
        "Isko Moreno is the mayor of Manila. He took office in 2025."
    )
    assert transport.count(gemini_grounding.GEMINI_URL) == 0  # the synthetic 402 precedes the net
    assert transport.count(gemini_grounding.OPENROUTER_URL) == 1


# --- the ledger: provenance, and the Google cap is untouched ---------------------------------


async def test_the_ledger_row_carries_the_provenance_and_the_cap_is_untouched(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path, cap=1)
    transport = Tri(httpx.Response(402), OR_MAYOR)
    await _ask(transport, ledger=ledger)
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    row = [r for r in rows if r.get("provider") == "openrouter"][0]
    assert (row["searches"], row["tokens"]) == (1, 111)
    assert row["sources"] == ["Manila - Wikipedia"]
    assert ledger.searches == 0  # the Google monthly cap is not counted against
    assert not ledger.exhausted
    # the failed Gemini attempt still leaves its costless failure row (as today)
    assert any(r.get("failed") == "HTTPStatusError" for r in rows)


async def test_a_gemini_row_still_counts_the_cap(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path, cap=1)
    await _ask(Tri(SEARCHED, OR_MAYOR), ledger=ledger)
    row = json.loads(path.read_text())
    assert row["provider"] == "gemini" and row["searches"] == 1
    assert ledger.exhausted  # a real Google search still counts against the cap


# --- the pure helpers ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (
            OR_MAYOR,
            (
                "Isko Moreno is the mayor of Manila. He took office in 2025.",
                [("Manila - Wikipedia", "https://en.wikipedia.org/wiki/Manila")],
                111,
            ),
        ),
        # a flat annotation (no nested url_citation) is read too
        (
            {
                "choices": [
                    {
                        "message": {
                            "content": "x",
                            "annotations": [
                                {"type": "url_citation", "url": "https://a.b", "title": "A"}
                            ],
                        }
                    }
                ],
                "usage": {"total_tokens": 5},
            },
            ("x", [("A", "https://a.b")], 5),
        ),
        ({"choices": [{"message": {"content": "no sources here"}}]}, ("no sources here", [], None)),
        ({}, ("", [], None)),
    ],
)
def test_parse_openrouter(data: dict, expected: tuple) -> None:
    assert gemini_grounding.parse_openrouter(data) == expected


def test_parse_openrouter_dedupes_repeated_citations() -> None:
    data = {
        "choices": [
            {
                "message": {
                    "content": "t",
                    "annotations": [
                        {"url_citation": {"url": "https://a.b", "title": "A"}},
                        {"url_citation": {"url": "https://a.b", "title": "A"}},
                    ],
                }
            }
        ],
    }
    assert gemini_grounding.parse_openrouter(data)[1] == [("A", "https://a.b")]


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (None, False),
        (_http_err(402), True),
        (_http_err(429), True),
        (_http_err(503), True),
        (_http_err(400), False),  # the caller's own error
        (httpx.TimeoutException("timed out"), True),
        (httpx.ConnectError("refused"), True),
        (TimeoutError(), True),
    ],
)
def test_is_provider_error(exc: Exception | None, expected: bool) -> None:
    assert gemini_grounding.is_provider_error(exc) is expected


def test_a_4xx_with_a_quota_message_is_a_provider_outage() -> None:
    request = httpx.Request("POST", gemini_grounding.GEMINI_URL)
    err = httpx.HTTPStatusError(
        "quota exceeded for quota metric",
        request=request,
        response=httpx.Response(403, text="quota exceeded", request=request),
    )
    assert gemini_grounding.is_provider_error(err) is True
