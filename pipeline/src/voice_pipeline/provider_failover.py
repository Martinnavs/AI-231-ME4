"""Provider failover for the one-shot Gemini requests (ticket 350).

On 2026-12-02 the Gemini key returned HTTP 402 (credits depleted) and the whole system
answered nothing. The owner's decision: fail over to OpenRouter with the SAME model
(`google/gemini-3.1-flash-lite`). This module wraps the document lane's one-shot requests
(`ask_documents.gemini_json_request`, `doc_answer.gemini_request`): try Gemini; on HTTP 402,
429 (after the existing retry), 5xx, a quota/billing error, or a transport timeout, retry
ONCE on OpenRouter chat completions. Once failed over, the lane sticks to OpenRouter for a
cool-down (default 5 minutes, `PROVIDER_FAILOVER_COOLDOWN_S`) so every turn does not pay
the failed Gemini call first; one log line marks the switch and the switch back.

Flags (environment, read per call so a test or a restart can change them):
  PROVIDER_FAILOVER          0/false/off/no disables the failover entirely (default: on)
  PROVIDER_FAILOVER_ORDER    the provider order (default "gemini,openrouter")
  PROVIDER_FAILOVER_COOLDOWN_S  stick-to-fallback seconds (default 300)
  PROVIDER_FAILOVER_LEDGER   CSV spend ledger to append the OpenRouter calls to, in the
                             scripts/spend_ledger.py format (default: the repo's
                             out/spend_ledger.csv when that file exists; "none": off).
                             Production never requires the ledger: a missing or unwritable
                             file is skipped silently.
  FORCE_GEMINI_FAIL          1/true/on forces the Gemini call to fail with a synthetic 402
                             without touching the network (the live failover test)

The OpenRouter key comes from ~/.secrets/openrouter/api-key.txt (`OPENROUTER_KEY_FILE`
overrides the path), read lazily on the first failed-over call and never printed or logged.
Spend: every OpenRouter call logs its token usage and, when a ledger is active, appends one
CSV line exactly like the benchmark scripts (the line's est_usd is OpenRouter's own cost
when the usage carries it, else the scripts' UNVERIFIED price).

The brain (agent.py) does NOT fail over: see docs/PROVIDER-FAILOVER.md for the verdict.
"""

from __future__ import annotations

import contextlib
import csv
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx

try:  # the genai SDK's transport (aiohttp) is optional; the classifier only needs the class
    import aiohttp as _aiohttp

    _AIOHTTP_CLIENT_ERROR: type[BaseException] | None = _aiohttp.ClientError
except ImportError:  # pragma: no cover - aiohttp ships with the pipeline venv
    _AIOHTTP_CLIENT_ERROR = None

_logger = logging.getLogger("voice_pipeline.provider_failover")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "google/gemini-3.1-flash-lite"
#: OpenRouter reads the key from here (the same convention as the benchmark scripts)
OPENROUTER_KEY_FILE = Path(
    os.environ.get(
        "OPENROUTER_KEY_FILE", str(Path.home() / ".secrets" / "openrouter" / "api-key.txt")
    )
)
DEFAULT_COOLDOWN_S = 300.0
#: one OpenRouter call; the lane's own wait_for caps the total, so this only bounds the call
OR_TIMEOUT_S = 8.0
#: the reply bound when the call sets no max_output_tokens (JSON replies are small; matches
#: doc_reader.READER_MAX_OUTPUT_TOKENS, which bounds a looping scratchpad)
OR_DEFAULT_MAX_TOKENS = 1500
#: reasoning tokens bill as output and count against max_tokens, so the reply bound is the
#: call's cap plus this allowance (the benchmark scripts use 3000)
REASONING_ALLOWANCE = 3000
#: OpenRouter models known to enforce response_format json_schema for the failover model.
#: Empty today: json_object plus the tolerant loads_first is the safe default (a model
#: without schema enforcement may still return text around the object, which loads_first
#: copes with); add a model here only when it is verified to enforce the schema.
JSON_SCHEMA_MODELS = frozenset[str]()

_OFF = frozenset(["0", "false", "off", "no"])
_ON = frozenset(["1", "true", "on", "yes"])

# the spend-estimate prices, copied from scripts/spend_ledger.py (UNVERIFIED Flash-Lite-class
# list prices) so the production module never depends on the scripts/ tree
_PRICE_USD_PER_M_IN = 0.30
_PRICE_USD_PER_M_OUT = 2.50
_SPEND_CSV_FIELDS = (
    "timestamp",
    "tag",
    "backend",
    "model",
    "prompt_tokens",
    "output_tokens",
    "est_usd",
)


# --- flags and configuration ---------------------------------------------------------------


def enabled() -> bool:
    """PROVIDER_FAILOVER (default on). When off, `wrap` returns the Gemini call unchanged and
    no OpenRouter call is ever made."""
    return os.environ.get("PROVIDER_FAILOVER", "1").strip().lower() not in _OFF


def order() -> tuple[str, ...]:
    """PROVIDER_FAILOVER_ORDER (default "gemini,openrouter"): the provider order; a request
    tries them in order, at most once each, failing over only on a provider-outage error."""
    raw = os.environ.get("PROVIDER_FAILOVER_ORDER", "gemini,openrouter")
    names = tuple(p.strip().lower() for p in raw.split(",") if p.strip())
    return names or ("gemini", "openrouter")


def cooldown_s() -> float:
    """PROVIDER_FAILOVER_COOLDOWN_S (default 300): how long the lane sticks to the fallback
    after a failover, so the failed Gemini call is not paid again on every turn."""
    try:
        return max(
            0.0, float(os.environ.get("PROVIDER_FAILOVER_COOLDOWN_S", "") or DEFAULT_COOLDOWN_S)
        )
    except ValueError:
        return DEFAULT_COOLDOWN_S


def forced_gemini_fail() -> bool:
    """FORCE_GEMINI_FAIL (the live failover test): the Gemini call fails with a synthetic 402
    before any network call, so the OpenRouter path is exercised live without Gemini."""
    return os.environ.get("FORCE_GEMINI_FAIL", "").strip().lower() in _ON


def read_openrouter_key() -> str | None:
    """The OpenRouter key from ~/.secrets (never printed or logged), or None when missing.
    Read lazily: only a request that actually fails over reads it."""
    try:
        return "".join(OPENROUTER_KEY_FILE.read_text().split()) or None
    except OSError:
        return None


def loads_first(raw: str) -> Any:
    """The first JSON value in a model reply (from scripts/bench_mmlongdoc_wholedoc.py): a
    model without schema enforcement may add text around the object."""
    text = raw.strip()
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=0)
    return json.JSONDecoder().raw_decode(text[start:])[0]


def reasoning_effort(thinking: str | None) -> str | None:
    """The OpenRouter `reasoning.effort` for a Gemini ThinkingLevel name (the benchmark
    scripts map MINIMAL to "low"), or None: a call with no thinking level sends no
    reasoning field at all."""
    if thinking is None:
        return None
    return {"MINIMAL": "low", "LOW": "low", "MEDIUM": "medium", "HIGH": "high"}.get(
        str(thinking).upper()
    )


# --- error classification ------------------------------------------------------------------

_QUOTA_BILLING_RE = re.compile(
    r"quota|billing|resource[_\s]?exhausted|credit|payment|insufficient|unpaid|exhausted",
    re.IGNORECASE,
)


def _describe(exc: BaseException) -> str:
    parts = [str(exc)]
    for attr in ("message", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, str) and value:
            parts.append(value)
    return " ".join(parts)


def status_code_of(exc: BaseException) -> int | None:
    """The HTTP status of a provider error (google-genai APIError.code, httpx
    response.status_code, aiohttp response.status), or None."""
    code = getattr(exc, "code", None)
    if isinstance(code, int) and not isinstance(code, bool) and 100 <= code < 600:
        return code
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status is None:
        status = getattr(response, "status", None)
    return status if isinstance(status, int) else None


def is_failover_error(exc: BaseException) -> bool:
    """True for the failures a provider outage leaves behind: HTTP 402/429 (after any
    existing retry), 5xx, a quota/billing refusal, and transport failures (timeouts,
    connection errors). Anything else - a 400 bad request, an undecodable reply - is the
    caller's own error and never fails over (failing over would only pay for a second
    failure)."""
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True  # asyncio.TimeoutError, socket errors
    code = status_code_of(exc)
    if code is not None:
        # an HTTP reply came back: classify it, never fall through to the message regex
        return code in (402, 429) or 500 <= code < 600
    if isinstance(exc, httpx.HTTPError):
        return True  # no status: an httpx transport failure (connect, DNS, reset, timeout)
    if _AIOHTTP_CLIENT_ERROR is not None and isinstance(exc, _AIOHTTP_CLIENT_ERROR):
        return True  # the genai SDK's aiohttp transport
    return bool(_QUOTA_BILLING_RE.search(_describe(exc)))


def _forced_gemini_failure() -> BaseException | None:
    """The synthetic 402 for FORCE_GEMINI_FAIL=1 (the real SDK's ClientError when the SDK is
    importable, so the production classification path is the one under test)."""
    if not forced_gemini_fail():
        return None
    try:
        from google.genai import errors as _errors  # the SDK is in the pipeline venv
    except ImportError:
        exc = RuntimeError("402 PAYMENT_REQUIRED. forced by FORCE_GEMINI_FAIL=1")
        exc.code = 402  # type: ignore[attr-defined]
        return exc
    return _errors.ClientError(
        402,
        {
            "error": {
                "code": 402,
                "message": "forced by FORCE_GEMINI_FAIL=1",
                "status": "PAYMENT_REQUIRED",
            }
        },
    )


# --- the sticky provider across requests ---------------------------------------------------


@dataclass
class FailoverState:
    """The sticky provider, kept per process: after a failover, requests go straight to the
    fallback until `until` (monotonic), so every turn does not pay the failed Gemini call
    first. `last` is the provider that answered the last request (it marks the switch back)."""

    stuck: str = ""
    until: float = 0.0
    last: str = ""

    def sticking(self, now: float) -> bool:
        return bool(self.stuck) and now < self.until

    def reset(self) -> None:
        self.stuck, self.until, self.last = "", 0.0, ""


_STATE = FailoverState()


def get_state() -> FailoverState:
    return _STATE


def reset_state() -> None:
    """Tests: drop the module-level stick (a test that fails over must not stick the next)."""
    _STATE.reset()


# --- the OpenRouter call -------------------------------------------------------------------


class OpenRouterError(RuntimeError):
    """A failed OpenRouter call. `.status` is the HTTP status when there was one."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _response_format(
    schema: dict[str, Any] | None, *, model: str = OPENROUTER_MODEL
) -> dict[str, Any]:
    """OpenRouter's response format: json_schema when the model enforces schemas,
    json_object otherwise (the tolerant loads_first copes when it does not)."""
    if schema is not None and model in JSON_SCHEMA_MODELS:
        return {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
    return {"type": "json_object"}


_client: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    """The process's OpenRouter client, made lazily (failover is rare, but a kept connection
    beats a fresh TCP+TLS on every failed-over turn)."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=OR_TIMEOUT_S)
    return _client


async def close_sessions() -> None:
    """Close the OpenRouter client at shutdown (call it next to agent.close_llm_sessions)."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def openrouter_call(
    system: str,
    content: str,
    *,
    key: str | None = None,
    model: str | None = None,
    schema: dict[str, Any] | None = None,
    thinking: str | None = None,
    max_output_tokens: int | None = None,
    json_reply: bool = True,
    timeout_s: float = OR_TIMEOUT_S,
    client: httpx.AsyncClient | None = None,
    spend_tag: str | None = None,
    provider: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """One OpenRouter chat-completions call with the given or failover model. Returns (reply text,
    usage dict). Raises OpenRouterError when the key is missing, the provider refuses, or
    the transport fails. The key is read lazily and never logged; the prompt goes out exactly
    as the lane built it (same system and user content, no rewording)."""
    or_key = key if key is not None else read_openrouter_key()
    if not or_key:
        raise OpenRouterError(
            f"no OpenRouter key in {OPENROUTER_KEY_FILE} (the failover is unavailable)"
        )
    target_model = model or OPENROUTER_MODEL
    effort = reasoning_effort(thinking)
    payload: dict[str, Any] = {
        "model": target_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        "max_tokens": (max_output_tokens or OR_DEFAULT_MAX_TOKENS)
        + (REASONING_ALLOWANCE if effort else 0),
        "usage": {"include": True},
    }
    if effort is not None:
        payload["reasoning"] = {"effort": effort}
    if provider:
        # pin the upstream provider (no fallback): used by hard mode for a reproducible model
        payload["provider"] = {"order": [provider], "allow_fallbacks": False}
    if json_reply:
        payload["response_format"] = _response_format(schema, model=target_model)
    http = client if client is not None else _shared_client()
    try:
        response = await http.post(
            OPENROUTER_URL,
            json=payload,
            headers={"Authorization": f"Bearer {or_key}"},
            timeout=timeout_s,
        )
    except (httpx.HTTPError, OSError) as exc:
        raise OpenRouterError(f"openrouter transport failure: {type(exc).__name__}") from exc
    try:
        data: Any = response.json()
    except ValueError as exc:
        raise OpenRouterError("openrouter reply was not JSON", status=response.status_code) from exc
    if response.status_code != 200:
        detail = data.get("error") if isinstance(data, dict) else None
        message = str(
            (detail or {}).get("message")
            or (data.get("message") if isinstance(data, dict) else "")
            or response.text
        )[:200].replace(or_key, "***")
        raise OpenRouterError(
            f"openrouter {response.status_code}: {message}", status=response.status_code
        )
    choices = data.get("choices") if isinstance(data, dict) else None
    message_ = (choices or [{}])[0].get("message") if choices else None
    text = message_.get("content") if isinstance(message_, dict) else None
    if not isinstance(text, str):
        preview = str(data)[:200].replace(or_key, "***")
        raise OpenRouterError(f"openrouter returned no message content: {preview}")
    usage = dict(data.get("usage") or {}) if isinstance(data, dict) else {}
    if spend_tag is not None:
        _record_spend(usage, spend_tag, model=target_model)
    return text, usage


# --- the spend ledger (optional, never required) -------------------------------------------


def _ledger_path() -> Path | None:
    """Where the OpenRouter calls are appended (same format as scripts/spend_ledger.py):
    PROVIDER_FAILOVER_LEDGER when set (a path, or "none" for off), else the repo's
    out/spend_ledger.csv when that file already exists, else nothing (a production box
    without the ledger simply skips it)."""
    env = os.environ.get("PROVIDER_FAILOVER_LEDGER", "").strip()
    if env.lower() in ("none", "off", "0"):
        return None
    if env:
        return Path(env)
    default = Path(__file__).resolve().parents[3] / "out" / "spend_ledger.csv"
    return default if default.exists() else None


def _record_spend(usage: dict[str, Any], tag: str, *, model: str = OPENROUTER_MODEL) -> None:
    """Append ONE OpenRouter call to the spend ledger (append-only, never fails the turn)."""
    path = _ledger_path()
    if path is None:
        return
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    cost = usage.get("cost")
    est_usd = (
        float(cost)
        if cost
        else (prompt * _PRICE_USD_PER_M_IN + completion * _PRICE_USD_PER_M_OUT) / 1e6
    )
    row = [
        datetime.now(UTC).isoformat(timespec="seconds"),
        tag,
        "openrouter",
        model,
        str(prompt),
        str(completion),
        f"{est_usd:.6f}",
    ]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0
        with path.open("a", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            if new:
                writer.writerow(_SPEND_CSV_FIELDS)
            writer.writerow(row)
    except OSError:
        pass  # a ledger that cannot be written must not lose the answer


# --- the wrapper ---------------------------------------------------------------------------

Request = Callable[..., Awaitable[str]]


def _call_kwargs(args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Any, Any, Any]:
    """(schema, thinking, max_output_tokens) of the lane's JsonRequest call, positional or
    keyword (the builders default the schema, the reader and the sufficiency verdict pass
    theirs; a text call passes neither)."""
    schema = args[0] if len(args) > 0 else kwargs.get("schema")
    thinking = args[1] if len(args) > 1 else kwargs.get("thinking")
    max_tokens = args[2] if len(args) > 2 else kwargs.get("max_output_tokens")
    return schema, thinking, max_tokens


def wrap[RequestT: Callable[..., Awaitable[str]]](
    gemini_call: RequestT,
    *,
    json_reply: bool = True,
    key: str | None = None,
    tag: str = "failover",
    client: httpx.AsyncClient | None = None,
    cooldown_s_override: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    state: FailoverState | None = None,
    timeout_s: float = OR_TIMEOUT_S,
) -> RequestT:
    """Wrap a one-shot request so a failed Gemini call is retried once on OpenRouter.

    `gemini_call(system, content[, schema[, thinking, max_output_tokens]])` keeps its exact
    signature. When Gemini answers, the call is identical to today - same prompts, same
    structured output, same call count - and no OpenRouter traffic is made. A
    failover-classified Gemini error (402, 429, 5xx, quota/billing, transport timeout)
    runs ONE OpenRouter call with the same model and the same content; a JSON reply is
    parsed tolerantly (loads_first) and re-serialized before the lane sees it, because
    OpenRouter may not enforce the schema. When both providers fail, the last error is
    re-raised: the lane's existing error handling stands (one attempt per provider, so it
    is bounded by the lane's time budget, which the lane's own wait_for enforces).

    Once failed over, the lane sticks to the fallback for the cool-down (see the module
    docstring). PROVIDER_FAILOVER=off returns `gemini_call` unchanged: no OpenRouter call
    can ever be made. `json_reply=False` wraps a plain-text lane (doc_answer): no
    response_format goes out and the reply comes back untouched.
    """
    if not enabled():
        return gemini_call
    st = state if state is not None else get_state()
    cool = cooldown_s_override if cooldown_s_override is not None else cooldown_s()
    providers = ("gemini", "openrouter")

    async def _openrouter(
        system: str, content: str, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> str:
        schema, thinking, max_tokens = _call_kwargs(args, kwargs)
        text, usage = await openrouter_call(
            system,
            content,
            key=key,
            schema=schema if isinstance(schema, dict) else None,
            thinking=thinking,
            max_output_tokens=max_tokens,
            json_reply=json_reply,
            timeout_s=timeout_s,
            client=client,
        )
        _record_spend(usage, tag)
        _logger.info(
            "provider failover call: provider=openrouter model=%s prompt_tokens=%s "
            "completion_tokens=%s cost=%s",
            OPENROUTER_MODEL,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
            usage.get("cost"),
        )
        if json_reply:
            with contextlib.suppress(Exception):
                return json.dumps(loads_first(text))
        return text

    async def req(system: str, content: str, *args: Any, **kwargs: Any) -> str:
        names = order() if set(order()) <= set(providers) else providers
        if "gemini" not in names or "openrouter" not in names:
            names = providers  # an order naming unknown providers is the default order
        now = clock()
        start = names.index(st.stuck) if st.sticking(now) and st.stuck in names else 0
        for i in range(start, len(names)):
            name = names[i]
            try:
                if name == "gemini":
                    forced = _forced_gemini_failure()
                    if forced is not None:
                        raise forced
                    text = await gemini_call(system, content, *args, **kwargs)
                else:
                    text = await _openrouter(system, content, args, kwargs)
            except BaseException as exc:
                if is_failover_error(exc) and i + 1 < len(names):
                    fallback = names[i + 1]
                    if not (st.stuck == fallback and st.sticking(now)):
                        _logger.info(
                            "provider failover: %s -> %s (cooldown %ds; %s)",
                            name,
                            fallback,
                            int(cool),
                            type(exc).__name__,
                        )
                    st.stuck, st.until = fallback, clock() + cool
                    continue
                raise
            if name == "gemini" and st.last == "openrouter":
                # the cool-down is over, Gemini answers again: back to the primary
                _logger.info("provider failover: switched back to gemini")
            st.last = name
            return text
        raise AssertionError("unreachable")  # the loop returns or raises on every path

    # `req` keeps the lane's exact call contract: (system, content[, schema[, thinking,
    # max_output_tokens]]). The cast is sound - it accepts and forwards every argument.
    return cast(RequestT, req)
