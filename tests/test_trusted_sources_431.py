"""Ticket 431: trusted-source priority lists for web answers (UP first), provenance tags.

Covers the registry data model (classify / match_topics / provenance / tag tables),
the registry file loading, the OpenRouter web seam (scripts/ci_gate.make_openrouter_web)
with a fake post, and the Gemini grounding production web (src/voice_agent/mcp_servers)
with scripted transports and the existing fakes' shape. The doc_reader hedge check is
covered in pipeline/tests/test_hard_mode_trusted_431.py (the pipeline venv).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastmcp import Client

from voice_agent import trusted_sources
from voice_agent.mcp_servers import gemini_grounding, tavily_search
from voice_agent.mcp_servers.gemini_grounding import Ledger

REPO_ROOT = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "ci_gate_trusted_431", REPO_ROOT / "scripts" / "ci_gate.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_ci_gate = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_trusted_431"] = _ci_gate
_SPEC.loader.exec_module(_ci_gate)

UP = trusted_sources.UP_TOPIC
HINT = (
    "Check these sites first: upd.edu.ph, up.edu.ph. "
    "Use other sites only to corroborate and say so. "
    "Never present a fact that only a non-official site supports as confirmed."
)
TAG_OFFICIAL = " Official source: upd.edu.ph."
TAG_UNCONFIRMED = " I could not confirm this on an official UP page."
TAG_AVOID = " This comes from an unofficial source I would not rely on."


@pytest.fixture(autouse=True)
def _clean_trusted_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_TRUSTED_SOURCES", raising=False)
    monkeypatch.delenv("TRUSTED_SOURCES_FILE", raising=False)


# --- classify (AC 1): >= 25 cases, lookalikes never official ------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # official: exact host and the verified UP subdomains
        ("https://upd.edu.ph/", "official"),
        ("https://coe.upd.edu.ph/meng-ai", "official"),
        ("https://pages.upd.edu.ph/ai", "official"),
        ("https://crs.upd.edu.ph/catalog", "official"),
        ("https://ovpdx.up.edu.ph/", "official"),
        ("https://www.upd.edu.ph/officials", "official"),
        ("https://UPD.EDU.PH/officials", "official"),  # uppercase
        ("http://upd.edu.ph.:8443/", "official"),  # trailing dot + port
        ("http://user:secret@coe.upd.edu.ph/x", "official"),  # userinfo
        ("https://coe.upd.edu.ph:8443/meng", "official"),  # port
        # secondary
        ("https://ched.gov.ph/", "secondary"),
        ("https://www.ched.gov.ph/news", "secondary"),
        ("https://www.gov.ph/press", "secondary"),
        ("https://uam.edu.ph/admissions", "secondary"),
        ("https://www.dlsu.edu.ph/", "secondary"),
        # avoid
        ("https://engineerdee.com/up-tuition", "avoid"),
        ("https://www.engineerdee.com/x", "avoid"),
        # lookalikes and tricks: never official
        ("https://upd.edu.ph.evil.com/", "other"),
        ("https://UPD.EDU.PH.EVIL.COM/x", "other"),
        ("https://notup.edu.ph/", "secondary"),  # another .edu.ph institution: not official
        ("https://upd-edu.ph/", "other"),
        ("https://up.edu.ph.org/", "other"),
        ("https://myupd.edu.ph/", "secondary"),  # not an official UP domain
        ("https://evil.com/?redirect=upd.edu.ph", "other"),
        ("https://user@evil.com/", "other"),
        ("https://example.com/", "other"),
        ("upd.edu.ph", "other"),  # no scheme: no host to classify
        ("", "other"),
    ],
)
def test_classify_table(url: str, expected: str) -> None:
    assert trusted_sources.classify(url, [UP]) == expected


def test_classify_none_of_the_lookalikes_is_official() -> None:
    for url in (
        "https://upd.edu.ph.evil.com/",
        "https://notup.edu.ph/",
        "https://upd-edu.ph/",
        "https://user@evil.com/",
        "https://UPD.EDU.PH.EVIL.COM/x",
    ):
        assert trusted_sources.classify(url, [UP]) != "official", url


# --- match_topics (AC 1): >= 14 cases ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "matches"),
    [
        ("Who is the chancellor of UP Diliman?", True),
        ("What does UPD offer for MEng AI?", True),
        ("University of the Philippines course catalog", True),
        ("UP Cebu admission requirements", True),
        ("UP Los Baños rice research", True),
        ("UP Los Bañós extension services", False),  # cue is exactly Ba[nñ]os per the ticket
        ("UP Visayas new programs", True),
        ("UP Mindanao campus news", True),
        ("UP Manila campus news", True),
        ("UP College of Engineering tuition", True),
        ("up diliman president", True),  # case-insensitive
        ("UPS delivery times to Manila", False),
        ("pick up the report at noon", False),
        ("grow up in Cebu", False),
        ("a discount of up to 5 percent", False),
        ("Upton Sinclair novels", False),
        ("University of Cebu rankings", False),
        ("Ateneo de Manila University fees", False),
        ("the stock price went up today", False),
    ],
)
def test_match_topics_table(text: str, matches: bool) -> None:
    got = trusted_sources.match_topics(text)
    assert bool(got) is matches, text
    if matches:
        # exactly the UP topic (compare by name: the registry file's note differs from UP_TOPIC's)
        assert [t.name for t in got] == ["UP"], text


# --- provenance / tag (AC 2) ---------------------------------------------------------------


def test_provenance_and_tag_official_only() -> None:
    prov = trusted_sources.provenance([("t", "https://coe.upd.edu.ph/meng")], [UP])
    assert (prov.official, prov.secondary, prov.other, prov.avoid) == (
        ["coe.upd.edu.ph"],
        [],
        [],
        [],
    )
    assert trusted_sources.tag(prov) == " Official source: coe.upd.edu.ph."


def test_provenance_and_tag_official_plus_other() -> None:
    prov = trusted_sources.provenance(
        [("t", "https://upd.edu.ph/x"), ("w", "https://en.wikipedia.org/y")], [UP]
    )
    assert prov.official == ["upd.edu.ph"]
    assert prov.other == ["en.wikipedia.org"]
    assert trusted_sources.tag(prov) == TAG_OFFICIAL


def test_provenance_and_tag_none_official() -> None:
    prov = trusted_sources.provenance(
        [("w", "https://en.wikipedia.org/y"), ("b", "https://www.bbc.co.uk/z")], [UP]
    )
    assert not prov.official
    assert trusted_sources.tag(prov) == TAG_UNCONFIRMED


def test_provenance_and_tag_avoid_only() -> None:
    prov = trusted_sources.provenance([("b", "https://engineerdee.com/x")], [UP])
    assert prov.avoid == ["engineerdee.com"]
    assert trusted_sources.tag(prov) == TAG_AVOID


def test_provenance_and_tag_no_sources() -> None:
    prov = trusted_sources.provenance([], [UP])
    assert (prov.official, prov.secondary, prov.other, prov.avoid) == ([], [], [], [])
    assert trusted_sources.tag(prov) == TAG_UNCONFIRMED


def test_provenance_matched_topic_with_empty_source_list() -> None:
    # a matched topic whose reply carries no citations at all
    topics = trusted_sources.match_topics("Who is the chancellor of UP Diliman?")
    prov = trusted_sources.provenance([], topics)
    assert prov.topic == "UP"
    assert trusted_sources.tag(prov) == TAG_UNCONFIRMED


def test_tag_official_host_spoken_without_www() -> None:
    prov = trusted_sources.provenance([("t", "https://www.upd.edu.ph/x")], [UP])
    assert trusted_sources.tag(prov) == TAG_OFFICIAL


def test_search_hint_names_the_official_domains() -> None:
    assert trusted_sources.search_hint([UP]) == HINT
    assert " and ".join(trusted_sources.official_domains([UP])) == "upd.edu.ph and up.edu.ph"


# --- registry file loading ------------------------------------------------------------------


def test_registry_shipped_file_loads_the_up_seed() -> None:
    topics = trusted_sources.load_registry()
    assert [t.name for t in topics] == ["UP"]
    assert topics[0].official == ("upd.edu.ph", "up.edu.ph")
    assert topics[0].avoid == ("engineerdee.com",)


def test_registry_file_override_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom = tmp_path / "ts.json"
    custom.write_text(
        json.dumps(
            {
                "topics": [
                    {
                        "name": "DTI",
                        "cues": ["\\bDTI\\b"],
                        "official": ["dti.gov.ph"],
                        "secondary": [],
                        "avoid": [],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("TRUSTED_SOURCES_FILE", str(custom))
    got = trusted_sources.load_registry()
    assert [(t.name, t.official) for t in got] == [("DTI", ("dti.gov.ph",))]

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("TRUSTED_SOURCES_FILE", str(bad))
    assert [t.name for t in trusted_sources.load_registry()] == ["UP"]

    monkeypatch.setenv("TRUSTED_SOURCES_FILE", str(tmp_path / "missing.json"))
    assert [t.name for t in trusted_sources.load_registry()] == ["UP"]


def test_flag_off_by_default_and_on_for_truthy(monkeypatch: pytest.MonkeyPatch) -> None:
    assert trusted_sources.flag_on() is False
    for val in ("1", "true", "ON", "yes"):
        monkeypatch.setenv("DOC_TRUSTED_SOURCES", val)
        assert trusted_sources.flag_on() is True
    for val in ("0", "off", "no", "2", ""):
        monkeypatch.setenv("DOC_TRUSTED_SOURCES", val)
        assert trusted_sources.flag_on() is False


# --- the ci_gate OpenRouter web seam with a fake post (AC 3) --------------------------------


def _or_reply(text: str, urls: tuple[str, ...] = ()) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": text,
                    "annotations": [{"url_citation": {"url": u}} for u in urls],
                }
            }
        ]
    }


def test_ci_gate_seam_matched_topic_hints_and_retries_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    seen: list[dict] = []

    def post(payload: dict) -> dict:
        seen.append(payload)
        if len(seen) == 1:
            return _or_reply("Tuition is P50,000.", ("https://engineerdee.com/x",))
        return _or_reply("Tuition is P52,000 per semester.", ("https://crs.upd.edu.ph/catalog",))

    web = _ci_gate.make_openrouter_web("m", "2026-12-05", post=post)
    out = asyncio.run(web("How much is UP Diliman tuition?"))
    assert len(seen) == 2  # exactly one retry
    assert HINT in seen[0]["messages"][0]["content"]
    assert seen[1]["messages"][0]["content"] == seen[0]["messages"][0]["content"]
    assert seen[1]["messages"][1]["content"] == (
        "Search upd.edu.ph and up.edu.ph for: How much is UP Diliman tuition?"
    )
    assert out == (
        "Tuition is P52,000 per semester. Official source: crs.upd.edu.ph. Sources: crs.upd.edu.ph."
    )


def test_ci_gate_seam_no_retry_when_an_official_citation_is_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    seen: list[dict] = []

    def post(payload: dict) -> dict:
        seen.append(payload)
        return _or_reply("Isko leads UPD.", ("https://upd.edu.ph/officials",))

    web = _ci_gate.make_openrouter_web("m", "2026-12-05", post=post)
    out = asyncio.run(web("Who leads UPD?"))
    assert len(seen) == 1
    assert out == "Isko leads UPD. Official source: upd.edu.ph. Sources: upd.edu.ph."


def test_ci_gate_seam_avoid_hosts_dropped_from_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    calls = {"n": 0}

    def post(payload: dict) -> dict:
        calls["n"] += 1
        return _or_reply("The claim stands.", ("https://www.engineerdee.com/x",))

    web = _ci_gate.make_openrouter_web("m", "2026-12-05", post=post)
    out = asyncio.run(web("Is UPD ranked first?"))
    assert calls["n"] == 2  # the retry ran (no official citation), and only once
    assert "engineerdee" not in out  # the avoid host is dropped from Sources
    assert out == "The claim stands. This comes from an unofficial source I would not rely on."


def test_ci_gate_seam_call_cap_respected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    calls = {"n": 0}

    def post(payload: dict) -> dict:
        calls["n"] += 1
        return _or_reply("Only a blog.", ("https://engineerdee.com/x",))

    capped = _ci_gate.make_openrouter_web("m", "2026-12-05", post=post, max_calls=1)
    out = asyncio.run(capped("UP Cebu fees?"))
    assert calls["n"] == 1  # no room left for the retry
    assert out == "Only a blog. This comes from an unofficial source I would not rely on."


def test_ci_gate_seam_unmatched_question_no_retry_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    seen: list[dict] = []

    def post(payload: dict) -> dict:
        seen.append(payload)
        return _or_reply("SRP is 12.50.", ("https://a.example/x", "https://b.example/y"))

    web = _ci_gate.make_openrouter_web("m", "2026-12-05", post=post)
    out = asyncio.run(web("What is the SRP?"))
    assert len(seen) == 1
    assert HINT not in seen[0]["messages"][0]["content"]
    assert out == "SRP is 12.50. Sources: a.example, b.example."


def test_ci_gate_seam_flag_off_is_byte_identical(monkeypatch: pytest.MonkeyPatch) -> None:
    # flag off: a MATCHED question still takes today's exact path (no hint, no retry,
    # no tag, all sources listed)
    seen: list[dict] = []

    def post(payload: dict) -> dict:
        seen.append(payload)
        return _or_reply(
            "Isko leads UPD.", ("https://upd.edu.ph/officials", "https://engineerdee.com/x")
        )

    web = _ci_gate.make_openrouter_web("m", "2026-12-05", post=post)
    out = asyncio.run(web("Who leads UPD?"))
    assert len(seen) == 1
    assert "Check these sites first" not in seen[0]["messages"][0]["content"]
    assert out == "Isko leads UPD. Sources: upd.edu.ph, engineerdee.com."


# --- the Gemini grounding production web with scripted transports (AC 4) ---------------------


UP_PRESIDENT = "Who is the president of UP Diliman?"
SEARCHED_UP = {
    "candidates": [
        {
            "content": {"parts": [{"text": "Jocelyn B. Bernardino is the UP president."}]},
            "groundingMetadata": {
                "webSearchQueries": ["president of up diliman"],
                "groundingChunks": [
                    {"web": {"title": "upd.edu.ph", "uri": "https://upd.edu.ph/officials"}}
                ],
            },
        }
    ],
    "usageMetadata": {"totalTokenCount": 83},
}
BLOG_UP = {
    "candidates": [
        {
            "content": {"parts": [{"text": "Maria is the UP Diliman president, per the blog."}]},
            "groundingMetadata": {
                "webSearchQueries": ["up diliman president blog"],
                "groundingChunks": [
                    {"web": {"title": "engineerdee.com", "uri": "https://engineerdee.com/up"}}
                ],
            },
        }
    ],
    "usageMetadata": {"totalTokenCount": 83},
}
SETTLED = {
    "candidates": [{"content": {"parts": [{"text": "Canberra is the capital of Australia."}]}}],
    "usageMetadata": {"totalTokenCount": 54},
}


class _Scripted(httpx.AsyncBaseTransport):
    """The existing fakes' shape: scripted Gemini replies, recorded requests, no Tavily."""

    def __init__(self, *replies: httpx.Response | Exception) -> None:
        self.replies = list(replies)
        self.seen: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        item = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(item, Exception):
            raise item
        return item


async def _web_answer(reply: httpx.Response | Exception, query: str) -> tuple[str, str]:
    """(final spoken text, the system prompt sent) through the real web_answer tool."""
    transport = _Scripted(reply)
    server = tavily_search.build_server(
        transport,
        "fake-tavily",
        None,
        grounding=True,
        gemini_key="fake",
        ledger=Ledger(None),
    )
    async with Client(server) as client:
        result = await client.call_tool("web_answer", {"query": query})
    text = str(result.structured_content["result"])
    system = json.loads(transport.seen[0].content)["systemInstruction"]["parts"][0]["text"]
    return text, system


async def test_gemini_matched_topic_gets_hint_attribution_and_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    text, system = await _web_answer(httpx.Response(200, json=SEARCHED_UP), UP_PRESIDENT)
    assert HINT in system  # the hint is in the web system prompt for the matched topic
    # the attribution names the official site
    assert text.startswith("As per the official UP Diliman site"), text
    # and the provenance tag is appended
    assert text.endswith(TAG_OFFICIAL), text


async def test_gemini_avoid_only_sources_are_marked_unconfirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    text, _system = await _web_answer(httpx.Response(200, json=BLOG_UP), UP_PRESIDENT)
    assert text.startswith("As per Engineerdee"), text
    assert text.endswith(TAG_AVOID), text  # marked unconfirmed, never a confirmed fact


async def test_gemini_hint_only_for_matched_topics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    text, system = await _web_answer(
        httpx.Response(200, json=SETTLED), "What is the capital of Australia?"
    )
    assert HINT not in system  # no matched topic: the prompt is unchanged
    assert text == "Canberra is the capital of Australia."  # no tag, no attribution


async def test_gemini_flag_off_is_byte_identical(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run(flag: str | None) -> tuple[str, str]:
        with pytest.MonkeyPatch.context() as mp:
            if flag is None:
                mp.delenv("DOC_TRUSTED_SOURCES", raising=False)
            else:
                mp.setenv("DOC_TRUSTED_SOURCES", flag)
            transport = _Scripted(httpx.Response(200, json=SEARCHED_UP))
            server = tavily_search.build_server(
                transport,
                "fake-tavily",
                None,
                grounding=True,
                gemini_key="fake",
                ledger=Ledger(None),
            )
            async with Client(server) as client:
                result = await client.call_tool("web_answer", {"query": UP_PRESIDENT})
            text = str(result.structured_content["result"])
            system = json.loads(transport.seen[0].content)["systemInstruction"]["parts"][0]["text"]
            return system, text

    sys_on, text_on = await run("1")
    sys_off, text_off = await run(None)
    # the prompts differ exactly by the hint; the output by the attribution + tag
    assert sys_on == sys_off + HINT
    assert HINT not in sys_off
    assert text_off == (
        "As per UP Diliman (the only source I found), Jocelyn B. Bernardino is the UP president."
    )
    assert (
        text_on
        == text_off.replace(
            "As per UP Diliman (the only source I found), ",
            "As per the official UP Diliman site (the only source I found), ",
        )
        + TAG_OFFICIAL
    )


def test_request_body_hint_on_and_off(monkeypatch: pytest.MonkeyPatch) -> None:
    base = gemini_grounding.request_body(UP_PRESIDENT, "T", "Cebu City")
    monkeypatch.setenv("DOC_TRUSTED_SOURCES", "1")
    hinted = gemini_grounding.request_body(UP_PRESIDENT, "T", "Cebu City")
    base_text = base["systemInstruction"]["parts"][0]["text"]
    # the hinted prompt is the base prompt plus the hint, nothing else
    assert hinted["systemInstruction"]["parts"][0]["text"] == base_text + HINT
    # the research prompt gets it too (SYSTEM_RESEARCH)
    hinted_research = gemini_grounding.request_body(UP_PRESIDENT, "T", "Cebu City", research=True)
    assert HINT in hinted_research["systemInstruction"]["parts"][0]["text"]
    # an unmatched question gets no hint even with the flag on
    plain = gemini_grounding.request_body("What is the capital of Australia?", "T", "Cebu City")
    assert HINT not in plain["systemInstruction"]["parts"][0]["text"]
