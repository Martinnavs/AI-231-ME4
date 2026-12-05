"""Hard-mode GLM lane via OpenRouter (ticket 417; cue renamed from "use DeepSeek" on 2026-12-05).

A spoken cue in a document question ("use GLM ...", "with GLM 5.3 flash", "GLM mode", ...)
switches that single document turn to OpenRouter GLM (pinned to one upstream provider) with a
long wall-clock budget and OpenRouter ``:online`` web search. Without the cue (or without an
OpenRouter key), the document lane stays unchanged on Gemini.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx

from voice_pipeline import provider_failover
from voice_pipeline.ask_documents import REPLY_SCHEMA, JsonRequest

DEFAULT_HARD_MODE_MODEL = "z-ai/glm-5.3-flash"
DEFAULT_HARD_MODE_PROVIDER = "Cohere"
DEFAULT_HARD_MODE_BUDGET_S = 900.0
HARD_MODE_UNBOUNDED_BUDGET_S = 3600.0
DEFAULT_HARD_MODE_WEB_MAX_CALLS = 6
HARD_MODE_WEB_TIMEOUT_S = 60.0
HARD_MODE_SPEND_TAG = "hard-mode"


def _parse_budget(raw: str | None, default: float = DEFAULT_HARD_MODE_BUDGET_S) -> float:
    if raw is None or not raw.strip():
        val = default
    else:
        try:
            val = float(raw)
        except ValueError:
            val = default
    return HARD_MODE_UNBOUNDED_BUDGET_S if val <= 0 else val


def _parse_web_max_calls(raw: str | None, default: int = DEFAULT_HARD_MODE_WEB_MAX_CALLS) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


HARD_MODE_MODEL: str = os.environ.get("HARD_MODE_MODEL", "").strip() or DEFAULT_HARD_MODE_MODEL
HARD_MODE_BUDGET_S: float = _parse_budget(os.environ.get("HARD_MODE_BUDGET_S"))
HARD_MODE_WEB_MAX_CALLS: int = _parse_web_max_calls(os.environ.get("HARD_MODE_WEB_MAX_CALLS"))


def hard_mode_enabled() -> bool:
    """Owner rule 2026-12-05: every GLM hard-mode turn runs with the RECAP notebook (420/433).
    Until the RECAP is shipped, "use GLM" stays OFF: ``DOC_HARD_MODE`` must be truthy
    (``1/true/on/yes``) to switch it on; the spoken cue is still stripped from the question."""
    return os.environ.get("DOC_HARD_MODE", "").strip().lower() in {"1", "true", "on", "yes"}


def hard_mode_provider() -> str | None:
    """The OpenRouter upstream provider hard mode is pinned to (env ``HARD_MODE_PROVIDER``,
    default Cohere; an empty value lets OpenRouter choose). A pinned provider never falls back."""
    raw = os.environ.get("HARD_MODE_PROVIDER")
    value = DEFAULT_HARD_MODE_PROVIDER if raw is None else raw.strip()
    return value or None


def hard_mode_model() -> str:
    """Active hard-mode OpenRouter model (env ``HARD_MODE_MODEL`` or module constant)."""
    env = os.environ.get("HARD_MODE_MODEL", "").strip()
    return env or HARD_MODE_MODEL


def hard_mode_budget_s() -> float:
    """Active hard-mode wall-clock budget in seconds (<= 0 means 3600 s)."""
    if "HARD_MODE_BUDGET_S" in os.environ:
        return _parse_budget(os.environ.get("HARD_MODE_BUDGET_S"), HARD_MODE_BUDGET_S)
    return HARD_MODE_UNBOUNDED_BUDGET_S if HARD_MODE_BUDGET_S <= 0 else HARD_MODE_BUDGET_S


def hard_mode_web_max_calls() -> int:
    """Maximum OpenRouter ``:online`` web calls allowed for one hard-mode turn."""
    if "HARD_MODE_WEB_MAX_CALLS" in os.environ:
        return _parse_web_max_calls(
            os.environ.get("HARD_MODE_WEB_MAX_CALLS"), HARD_MODE_WEB_MAX_CALLS
        )
    return max(0, HARD_MODE_WEB_MAX_CALLS)


_GLM = r"(?:glm|g\s+l\s+m)"
_SUFFIX = r"(?:[\s-]+(?:v?5(?:\.3)?|flash|mode))"
_VERB = r"(?:use|using|with|via|ask|try|switch\s+to|go\s+with)"
_CUE_RE = re.compile(
    rf"(?:\b{_VERB}\s+)?\bhard\s+mode\s+(?:with|using|via)\s+{_GLM}{_SUFFIX}*\b"
    rf"|\b{_VERB}\s+{_GLM}{_SUFFIX}*\b"
    rf"|\b{_GLM}(?:[\s-]+(?:v?5(?:\.3)?|flash))*\s+mode\b",
    re.IGNORECASE,
)

_LEADING_PLEASE_ONLY = re.compile(r"^\s*please[\s,]+$", re.IGNORECASE)
_BEFORE_PLEASE_RE = re.compile(r"(?:,\s*|\s+)\bplease\s*$", re.IGNORECASE)
_BEFORE_AND_RE = re.compile(r"(?:,\s*|\s+)\band\s*$", re.IGNORECASE)
_BEFORE_PUNCT_RE = re.compile(r"[,;:\-\s]+$")

_AFTER_PLEASE_RE = re.compile(r"^\s*,?\s*\bplease\b(?:\s*,)?", re.IGNORECASE)
_AFTER_AND_RE = re.compile(r"^\s*,?\s*\band\b(?:\s*,)?", re.IGNORECASE)
_AFTER_PUNCT_RE = re.compile(r"^[,;:\-\s]+")
_AFTER_LEADING_ANY_RE = re.compile(r"^[.,;:\-\s]+")
_TERMINAL_PUNCT_RE = re.compile(r"[.?!]$")
_ONLY_PUNCT_RE = re.compile(r"^[.?!]*$")


def _strip_cue_match(text: str, start: int, end: int) -> str:
    before = text[:start]
    after = text[end:]

    if _LEADING_PLEASE_ONLY.match(before):
        before = ""

    while True:
        prev = before
        before = _BEFORE_PUNCT_RE.sub("", before)
        before = _BEFORE_PLEASE_RE.sub("", before)
        if before == prev:
            break

    while True:
        prev = after
        after = _AFTER_PLEASE_RE.sub("", after)
        after = _AFTER_PUNCT_RE.sub("", after)
        if after == prev:
            break

    if not before:
        while True:
            prev = after
            after = _AFTER_AND_RE.sub("", after)
            after = _AFTER_LEADING_ANY_RE.sub("", after)
            after = _AFTER_PLEASE_RE.sub("", after)
            if after == prev:
                break
        return re.sub(r"\s+", " ", after).strip()

    if _ONLY_PUNCT_RE.match(after):
        while True:
            prev = before
            before = _BEFORE_PUNCT_RE.sub("", before)
            before = _BEFORE_AND_RE.sub("", before)
            before = _BEFORE_PLEASE_RE.sub("", before)
            if before == prev:
                break
        if _TERMINAL_PUNCT_RE.search(before) and after.startswith("."):
            after = after[1:].lstrip()
        return re.sub(r"\s+", " ", f"{before}{after}").strip()

    if _TERMINAL_PUNCT_RE.search(before) and after.startswith("."):
        after = after[1:].lstrip()
        if not after:
            return before.strip()

    sep = "" if after[0] in ".?!,;:" else " "
    return re.sub(r"\s+", " ", f"{before}{sep}{after}").strip()


def detect_hard_mode(said: str) -> tuple[str, bool]:
    """Detect and strip a spoken "use GLM" hard-mode cue from ``said``.

    Returns ``(cleaned_question, True)`` when a cue is present, or
    ``(said, False)`` unchanged byte-for-byte otherwise.
    """
    match = _CUE_RE.search(said)
    if match is None:
        return said, False
    cleaned = _strip_cue_match(said, match.start(), match.end())
    return cleaned, True


def make_hard_json_request(
    *,
    client: httpx.AsyncClient | None = None,
    model: str | None = None,
    timeout_s: float | None = None,
) -> JsonRequest:
    """Return the document lane's JSON request bound to OpenRouter GLM (provider pinned)."""
    target_model = model or hard_mode_model()
    call_timeout = timeout_s if timeout_s is not None else hard_mode_budget_s()

    async def req(
        system: str,
        content: str,
        schema: dict[str, Any] | None = REPLY_SCHEMA,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        eff_thinking = "MEDIUM" if thinking is None else thinking
        text, _usage = await provider_failover.openrouter_call(
            system,
            content,
            model=target_model,
            schema=schema if isinstance(schema, dict) else None,
            thinking=eff_thinking,
            max_output_tokens=max_output_tokens,
            json_reply=True,
            timeout_s=call_timeout,
            client=client,
            provider=hard_mode_provider(),
            spend_tag=HARD_MODE_SPEND_TAG,
        )
        try:
            json.loads(text)
            return text
        except ValueError:
            with contextlib.suppress(Exception):
                return json.dumps(provider_failover.loads_first(text))
            return text

    return req


def make_hard_web(
    today: str,
    *,
    client: httpx.AsyncClient | None = None,
    max_calls: int | None = None,
    model: str | None = None,
    key: str | None = None,
    timeout_s: float = HARD_MODE_WEB_TIMEOUT_S,
) -> Callable[[str], Awaitable[str | None]]:
    """Return an OpenRouter ``<HARD_MODE_MODEL>:online`` web helper capped per turn.

    Ticket 431 (flag ``DOC_TRUSTED_SOURCES``, default OFF): for a question that matches a
    trusted topic, the system prompt carries the topic's ``search_hint``; when the reply
    carries no official citation and the call budget still allows, ONE retry names the
    official domains in the question text; the reply is tagged with its provenance and
    citations from ``avoid`` hosts are dropped from the ``Sources:`` list. Flag off or no
    matched topic: every path is byte-identical to before.
    """
    # lazy: voice_agent is the sibling package (root venv), imported only here so the
    # module import stays light (the pipeline convention, e.g. sufficiency.gemini_grounding)
    from voice_agent import trusted_sources

    target_model = model or hard_mode_model()
    limit = hard_mode_web_max_calls() if max_calls is None else max_calls
    state = {"calls": 0}
    system = (
        f"Today is {today}. Search the web and answer in at most 150 words with specific facts, "
        "dates and the names of your sources. If you cannot verify something, say so. "
        "Do not guess."
    )

    async def _call_once(prompt: str, system_text: str) -> tuple[str, list[str]] | None:
        """One ``:online`` call within the turn cap: (text, citation urls) or None."""
        if state["calls"] >= limit:
            return None
        state["calls"] += 1
        or_key = key if key is not None else provider_failover.read_openrouter_key()
        if not or_key:
            return None
        online_model = f"{target_model}:online"
        payload: dict[str, Any] = {
            "model": online_model,
            "messages": [
                {"role": "system", "content": system_text},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 3000,
            "reasoning": {"effort": "low"},
            "usage": {"include": True},
        }
        pinned = hard_mode_provider()
        if pinned:
            payload["provider"] = {"order": [pinned], "allow_fallbacks": False}
        http = client if client is not None else provider_failover._shared_client()
        try:
            response = await http.post(
                provider_failover.OPENROUTER_URL,
                json=payload,
                headers={"Authorization": f"Bearer {or_key}"},
                timeout=timeout_s,
            )
            if response.status_code != 200:
                return None
            data: Any = response.json()
            msg = data["choices"][0]["message"]
            text = str(msg.get("content") or "").strip()
        except Exception:
            return None
        if isinstance(data, Mapping):
            usage = data.get("usage")
            if isinstance(usage, Mapping):
                clean_usage = {str(k): v for k, v in usage.items()}
                provider_failover._record_spend(
                    clean_usage, HARD_MODE_SPEND_TAG, model=online_model
                )
        if not text:
            return None
        urls: list[str] = []
        for ann in msg.get("annotations") or []:
            if not isinstance(ann, Mapping):
                continue
            url_cit = ann.get("url_citation")
            url = str(url_cit.get("url") or "") if isinstance(url_cit, Mapping) else ""
            if url and url not in urls:
                urls.append(url)
        return text, urls

    async def _web(question: str) -> str | None:
        topics = trusted_sources.match_topics(question) if trusted_sources.flag_on() else []
        system_text = system + (trusted_sources.search_hint(topics) if topics else "")
        result = await _call_once(question, system_text)
        if result is None:
            return None
        text, urls = result
        if topics:
            prov = trusted_sources.provenance([("", u) for u in urls], topics)
            if not prov.official and state["calls"] < limit:
                official = " and ".join(trusted_sources.official_domains(topics))
                retried = await _call_once(f"Search {official} for: {question}", system_text)
                if retried is not None:
                    text, urls = retried
                    prov = trusted_sources.provenance([("", u) for u in urls], topics)
            text += trusted_sources.tag(prov)
        hosts: list[str] = []
        for url in urls:
            if topics and trusted_sources.classify(url, topics) == "avoid":
                continue
            host = url.split("//")[-1].split("/")[0]
            if host and host not in hosts:
                hosts.append(host)
        return text + (f" Sources: {', '.join(hosts[:4])}." if hosts else "")

    return _web
