"""Offline tests for ticket 431: trusted-source priority lists in the hard-mode web seam.

``voice_pipeline.hard_mode.make_hard_web`` with a fake transport (httpx.MockTransport),
plus the doc_reader hedge check for the provenance tags.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from voice_pipeline import doc_reader, hard_mode
from voice_pipeline import provider_failover as pf

REPO_ROOT = Path(__file__).resolve().parents[2]
# voice_agent is the sibling package (root project): add its source dir the way the other
# pipeline tests do (test_doc_analyze_v2_414a._sheet_sql) so the lazy import inside
# make_hard_web resolves under the pipeline venv
_ROOT_SRC = str(REPO_ROOT / "src")
if _ROOT_SRC not in sys.path:
    sys.path.insert(0, _ROOT_SRC)
# registers voice_agent.trusted_sources for make_hard_web's lazy import (import is side-effect only)
from voice_agent import trusted_sources  # noqa: E402, F401

HINT = (
    "Check these sites first: upd.edu.ph, up.edu.ph. "
    "Use other sites only to corroborate and say so. "
    "Never present a fact that only a non-official site supports as confirmed."
)


@pytest.fixture(autouse=True)
async def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    for var in (
        "HARD_MODE_MODEL",
        "HARD_MODE_BUDGET_S",
        "HARD_MODE_WEB_MAX_CALLS",
        "OPENROUTER_KEY_FILE",
        "PROVIDER_FAILOVER_LEDGER",
        "DOC_TRUSTED_SOURCES",
        "TRUSTED_SOURCES_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    key_file = tmp_path / "openrouter" / "api-key.txt"
    key_file.parent.mkdir()
    key_file.write_text("sk-or-redacted-431\n", encoding="utf-8")
    monkeypatch.setattr(pf, "OPENROUTER_KEY_FILE", key_file)
    monkeypatch.setenv("PROVIDER_FAILOVER_LEDGER", "none")
    pf.reset_state()
    yield
    pf.reset_state()
    await pf.close_sessions()


def _or_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _reply(text: str, urls: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "content": text,
                    "annotations": [{"url_citation": {"url": u}} for u in urls],
                }
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    }


async def test_make_hard_web_matched_topic_hints_and_retries_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        if len(seen) == 1:
            return httpx.Response(
                200, json=_reply("Tuition is P50,000.", ("https://engineerdee.com/x",))
            )
        return httpx.Response(
            200,
            json=_reply("Tuition is P52,000 per semester.", ("https://crs.upd.edu.ph/catalog",)),
        )

    client = _or_client(handler)
    try:
        web = hard_mode.make_hard_web("2026-12-05", client=client, max_calls=3)
        out = await web("How much is UP Diliman tuition?")
    finally:
        await client.aclose()

    assert len(seen) == 2  # exactly one retry
    assert HINT in seen[0]["messages"][0]["content"]
    assert seen[1]["messages"][0]["content"] == seen[0]["messages"][0]["content"]
    assert seen[1]["messages"][1]["content"] == (
        "Search upd.edu.ph and up.edu.ph for: How much is UP Diliman tuition?"
    )
    assert out == (
        "Tuition is P52,000 per semester. Official source: crs.upd.edu.ph. Sources: crs.upd.edu.ph."
    )


async def test_make_hard_web_no_retry_when_an_official_citation_is_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200, json=_reply("Isko leads UPD.", ("https://upd.edu.ph/officials",))
        )

    client = _or_client(handler)
    try:
        web = hard_mode.make_hard_web("2026-12-05", client=client, max_calls=3)
        out = await web("Who leads UPD?")
    finally:
        await client.aclose()

    assert len(seen) == 1
    assert out == "Isko leads UPD. Official source: upd.edu.ph. Sources: upd.edu.ph."


async def test_make_hard_web_avoid_hosts_dropped_from_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200, json=_reply("The claim stands.", ("https://www.engineerdee.com/x",))
        )

    client = _or_client(handler)
    try:
        web = hard_mode.make_hard_web("2026-12-05", client=client, max_calls=3)
        out = await web("Is UPD ranked first?")
    finally:
        await client.aclose()

    assert calls["n"] == 2  # the retry ran (no official citation), and only once
    assert "engineerdee" not in out  # the avoid host is dropped from Sources
    assert out == "The claim stands. This comes from an unofficial source I would not rely on."


async def test_make_hard_web_call_cap_respected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=_reply("Only a blog.", ("https://engineerdee.com/x",)))

    client = _or_client(handler)
    try:
        web = hard_mode.make_hard_web("2026-12-05", client=client, max_calls=1)
        out = await web("UP Cebu fees?")
        again = await web("UP Cebu fees again?")
    finally:
        await client.aclose()

    assert calls["n"] == 1  # no room left for the retry
    assert out == "Only a blog. This comes from an unofficial source I would not rely on."
    assert again is None  # the cap is spent


async def test_make_hard_web_unmatched_question_no_retry_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json=_reply(
                "The 2026 rate is $380.",
                ("https://gsa.gov/per-diem", "https://irs.gov/rates"),
            ),
        )

    client = _or_client(handler)
    try:
        web = hard_mode.make_hard_web("2026-12-05", client=client, max_calls=3)
        out = await web("New York per diem 2026")
    finally:
        await client.aclose()

    assert len(seen) == 1
    assert HINT not in seen[0]["messages"][0]["content"]
    assert out == "The 2026 rate is $380. Sources: gsa.gov, irs.gov."


async def test_make_hard_web_flag_off_is_byte_identical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # flag off: a MATCHED question still takes today's exact path (no hint, no retry,
    # no tag, all sources listed - the ticket 417 behaviour)
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json=_reply(
                "Isko leads UPD.", ("https://upd.edu.ph/officials", "https://engineerdee.com/x")
            ),
        )

    client = _or_client(handler)
    try:
        web = hard_mode.make_hard_web("2026-12-05", client=client, max_calls=3)
        out = await web("Who leads UPD?")
    finally:
        await client.aclose()

    assert len(seen) == 1
    assert "Check these sites first" not in seen[0]["messages"][0]["content"]
    assert out == "Isko leads UPD. Sources: upd.edu.ph, engineerdee.com."


# --- doc_reader: the unconfirmed tags are hedges (AC 5) -------------------------------------


def test_is_hedged_web_treats_the_trusted_tags_as_hedges() -> None:
    assert doc_reader._is_hedged_web(
        "The answer stands. I could not confirm this on an official UP page."
    )
    assert doc_reader._is_hedged_web(
        "The answer stands. This comes from an unofficial source I would not rely on."
    )
    # the existing checks still pass
    assert doc_reader._is_hedged_web("I couldn't confirm that.")
    assert doc_reader._is_hedged_web("could not confirm the rest")
    assert not doc_reader._is_hedged_web("The rate is $380. Sources: gsa.gov.")
    assert not doc_reader._is_hedged_web("The answer stands. Official source: upd.edu.ph.")
    assert not doc_reader._is_hedged_web(None)
