"""Optional OpenRouter SQL authoring subagent for spreadsheet tables (ticket 390b).

Flag ``DOC_SQL_AUTHOR=openrouter`` (default OFF). When enabled, builds a prompt
containing ONLY the table schema cards and the user's question (never raw row data),
calls ``DOC_SQL_OPENROUTER_MODEL`` via ``provider_failover``'s OpenRouter client
with a 5 s timeout, and validates that the reply is a single read-only SELECT/WITH.
Any failure raises :class:`SqlAuthorError` so ``doc_loop`` falls back to the loop model.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from voice_pipeline import provider_failover

_logger = logging.getLogger("voice_pipeline.sql_author")

SQL_AUTHOR_ENV = "DOC_SQL_AUTHOR"
SQL_AUTHOR_MODEL_ENV = "DOC_SQL_OPENROUTER_MODEL"
SQL_AUTHOR_TIMEOUT_S = 5.0
SQL_AUTHOR_MAX_TOKENS = 500

AUTHOR_SYSTEM = (
    "You translate a user question about spreadsheet tables into a single read-only "
    "SQLite SELECT (or WITH ... SELECT) query.\n"
    "Rules:\n"
    "- Use ONLY the table names, column names, and distinct values shown in the "
    "schema cards.\n"
    "- Quote any SQL keyword column/table identifiers with double quotes.\n"
    "- Emit ONE read-only SELECT/WITH query only; never emit PRAGMA, ATTACH, writes, "
    "or multiple statements.\n"
    "- If the question asks about a filter value that does not appear in a column's "
    'distinct values, return {"sql": null}.\n'
    'Reply with JSON only: {"sql": "<SELECT query or null>"}.'
)

_CODE_FENCE_RE = re.compile(r"^```(?:sql)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


class SqlAuthorError(RuntimeError):
    """Raised when SQL authoring fails, times out, or returns invalid SQL."""


def sql_author_enabled() -> bool:
    """Return True only when ``DOC_SQL_AUTHOR`` is explicitly set to ``openrouter``."""
    return os.environ.get(SQL_AUTHOR_ENV, "").strip().lower() == "openrouter"


def sql_author_model() -> str:
    """Return the OpenRouter model for SQL authoring."""
    return os.environ.get(SQL_AUTHOR_MODEL_ENV, "").strip() or provider_failover.OPENROUTER_MODEL


def _format_card(card: Mapping[str, Any]) -> str:
    existing_text = str(card.get("card_text") or "").strip()
    if existing_text:
        return existing_text
    tname = str(card.get("table_name") or "")
    rel_key = str(card.get("rel_key") or card.get("file") or "")
    sheet = str(card.get("sheet_name") or card.get("sheet") or "")
    row_count = card.get("row_count", 0)
    lines = [f"Table: {tname} (file: {rel_key}, sheet: {sheet}, rows: {row_count})", "Columns:"]
    for col in card.get("columns") or ():
        if not isinstance(col, Mapping):
            continue
        cname = str(col.get("column") or "")
        orig = str(col.get("original_header") or cname)
        sqltype = str(col.get("sqltype") or "TEXT")
        distinct = col.get("distinct_values")
        if isinstance(distinct, Sequence) and not isinstance(distinct, (str, bytes)):
            vals = ", ".join(repr(v) for v in distinct)
            lines.append(f"  - {cname} ({orig!r}, {sqltype}): distinct=[{vals}]")
        else:
            samples = col.get("sample_values") or ()
            s_vals = ", ".join(repr(v) for v in samples)
            lines.append(f"  - {cname} ({orig!r}, {sqltype}): samples=[{s_vals}]")
    return "\n".join(lines)


def _select_cards(
    schema_cards: Sequence[Mapping[str, Any]],
    tables: Sequence[str],
) -> list[Mapping[str, Any]]:
    if not tables:
        return list(schema_cards)
    wanted = {t.strip().lower() for t in tables if t and t.strip()}
    if not wanted:
        return list(schema_cards)
    matched = [
        c
        for c in schema_cards
        if str(c.get("table_name") or "").lower() in wanted
        or str(c.get("rel_key") or "").lower() in wanted
        or str(c.get("sheet_name") or "").lower() in wanted
    ]
    return matched or list(schema_cards)


def build_author_prompt(
    question: str,
    schema_cards: Sequence[Mapping[str, Any]],
    *,
    tables: Sequence[str] = (),
) -> tuple[str, str]:
    """Build ``(system, user_content)`` using ONLY schema cards and the question."""
    selected = _select_cards(schema_cards, tables)
    cards_block = "\n\n".join(_format_card(c) for c in selected)
    user_content = f"Schema cards:\n{cards_block}\n\nQuestion: {question.strip()}"
    return AUTHOR_SYSTEM, user_content


def extract_sql_from_reply(raw: str) -> str:
    """Extract a SQL query string from a JSON or SQL model reply."""
    text = (raw or "").strip()
    if not text:
        raise SqlAuthorError("SQL author returned an empty reply")
    try:
        obj = provider_failover.loads_first(text)
        if isinstance(obj, Mapping):
            sql_val = obj.get("sql")
            if isinstance(sql_val, str) and sql_val.strip():
                return sql_val.strip()
            raise SqlAuthorError("SQL author returned null or missing sql")
    except SqlAuthorError:
        raise
    except Exception:
        pass

    fenced = _CODE_FENCE_RE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    if text[:6].upper().startswith(("SELECT", "WITH")):
        return text
    raise SqlAuthorError("SQL author reply did not contain a valid SQL object")


async def _call_openrouter_model(
    system: str,
    content: str,
    *,
    model: str,
    timeout_s: float,
) -> str:
    if model == provider_failover.OPENROUTER_MODEL:
        text, _usage = await provider_failover.openrouter_call(
            system,
            content,
            thinking="LOW",
            max_output_tokens=SQL_AUTHOR_MAX_TOKENS,
            json_reply=True,
            timeout_s=timeout_s,
        )
        return text

    or_key = provider_failover.read_openrouter_key()
    if not or_key:
        raise SqlAuthorError("OpenRouter key is not configured")
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        "max_tokens": SQL_AUTHOR_MAX_TOKENS,
        "response_format": {"type": "json_object"},
    }
    client = provider_failover._shared_client()
    try:
        response = await client.post(
            provider_failover.OPENROUTER_URL,
            json=payload,
            headers={"Authorization": f"Bearer {or_key}"},
            timeout=timeout_s,
        )
    except Exception as exc:
        raise SqlAuthorError(f"openrouter transport failure: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise SqlAuthorError(f"openrouter HTTP {response.status_code}")
    try:
        data: Any = response.json()
        choices = data.get("choices") if isinstance(data, Mapping) else None
        msg = (choices or [{}])[0].get("message") if choices else None
        content_text = msg.get("content") if isinstance(msg, Mapping) else None
    except Exception as exc:
        raise SqlAuthorError("openrouter returned malformed JSON") from exc
    if not isinstance(content_text, str):
        raise SqlAuthorError("openrouter returned no message content")
    return content_text


async def author_sql(
    question: str,
    schema_cards: Sequence[Mapping[str, Any]],
    *,
    tables: Sequence[str] = (),
    timeout_s: float = SQL_AUTHOR_TIMEOUT_S,
    request_fn: Callable[[str, str], Awaitable[str]] | None = None,
    validate_fn: Callable[[str], str] | None = None,
) -> str:
    """Author and validate a single read-only SQLite SELECT from schema cards + question."""
    if not schema_cards:
        raise SqlAuthorError("no spreadsheet schema cards available")
    system, content = build_author_prompt(question, schema_cards, tables=tables)
    model = sql_author_model()

    async def _invoke() -> str:
        if request_fn is not None:
            return await request_fn(system, content)
        return await _call_openrouter_model(system, content, model=model, timeout_s=timeout_s)

    try:
        raw_reply = await asyncio.wait_for(_invoke(), timeout=timeout_s)
    except TimeoutError as exc:
        _logger.info("sql_author timed out after %.1fs", timeout_s)
        raise SqlAuthorError(f"SQL author timed out after {timeout_s:.1f}s") from exc
    except SqlAuthorError:
        raise
    except Exception as exc:
        # Never log raw exception details that might carry headers or secrets.
        _logger.info("sql_author failed: %s", type(exc).__name__)
        raise SqlAuthorError(f"SQL author failed: {type(exc).__name__}") from exc

    sql_candidate = extract_sql_from_reply(raw_reply)
    if validate_fn is None:
        from voice_pipeline import doc_loop

        validate_fn = doc_loop.validate_readonly_sql
    try:
        return validate_fn(sql_candidate)
    except Exception as exc:
        raise SqlAuthorError(f"SQL author returned invalid SQL: {exc}") from exc


def parse_tables_arg(raw_tables: Any) -> list[str]:
    """Parse ``tables`` tool argument from a string, JSON array string, or sequence."""
    if raw_tables is None:
        return []
    if isinstance(raw_tables, str):
        text = raw_tables.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                loaded = json.loads(text)
                if isinstance(loaded, list):
                    return [str(x).strip() for x in loaded if str(x).strip()]
            except ValueError:
                pass
        return [part.strip() for part in text.split(",") if part.strip()]
    if isinstance(raw_tables, Sequence):
        return [str(x).strip() for x in raw_tables if str(x).strip()]
    return []
