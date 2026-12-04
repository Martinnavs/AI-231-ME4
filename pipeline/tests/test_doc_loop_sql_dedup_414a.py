"""Offline tests for Ticket 414a: doc_loop analysis_verified and DOC_LOOP_SQL_DEDUP."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_loop as dl
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE_INV = "clinic_stock.csv"
TABLE_INV = "t_clinic_stock__inventory"


def _build_sheets_db(sheets_db: Path) -> str:
    rows = [
        ("SKU-01", "Bandage", "A", 10),
        ("SKU-02", "Gauze", "B", 20),
        ("SKU-03", "Gloves", "A", 30),
        ("SKU-04", "Swabs", "B", 40),
        ("SKU-05", "Masks", "A", 50),
    ]
    cols = [
        {
            "column": "sku",
            "original_header": "SKU",
            "sqltype": "TEXT",
            "sample_values": [r[0] for r in rows],
            "distinct_values": None,
        },
        {
            "column": "item_name",
            "original_header": "Item Name",
            "sqltype": "TEXT",
            "sample_values": [r[1] for r in rows],
            "distinct_values": None,
        },
        {
            "column": "category",
            "original_header": "Category",
            "sqltype": "TEXT",
            "sample_values": ["A", "B"],
            "distinct_values": ["A", "B"],
        },
        {
            "column": "qty",
            "original_header": "Qty",
            "sqltype": "INTEGER",
            "sample_values": [r[3] for r in rows],
            "distinct_values": None,
        },
    ]
    card_json = json.dumps(
        {
            "table_name": TABLE_INV,
            "file": FILE_INV,
            "sheet": "Inventory",
            "row_count": len(rows),
            "columns": cols,
        }
    )
    card_text = f"Table: {TABLE_INV} (file: {FILE_INV}, sheet: Inventory, rows: {len(rows)})"
    conn = sqlite3.connect(str(sheets_db))
    try:
        conn.execute(
            f"CREATE TABLE {TABLE_INV} (sku TEXT, item_name TEXT, category TEXT, qty INTEGER)"
        )
        conn.executemany(f"INSERT INTO {TABLE_INV} VALUES (?, ?, ?, ?)", rows)
        conn.execute(
            "CREATE TABLE sheet_cards ("
            "table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, sheet_name TEXT NOT NULL, "
            "row_count INTEGER NOT NULL, card_json TEXT NOT NULL, card_text TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
            (TABLE_INV, FILE_INV, "Inventory", len(rows), card_json, card_text),
        )
        conn.commit()
    finally:
        conn.close()
    return TABLE_INV


class _ScriptedModel:
    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self._replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def __call__(
        self,
        system: str,
        content: str,
        schema: dict[str, Any] | None = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        self.calls.append({"system": system, "content": content, "schema": schema})
        return json.dumps(self._replies.pop(0))


def _dummy_tools() -> tuple[Any, Any, Any]:
    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [{"source": FILE_INV, "id": "p1", "text": "Inventory sheet"}]

    async def _search(_q: str) -> Sequence[str]:
        return [FILE_INV]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    return _ctx, _search, _read


def test_analysis_verified_skips_agg_forced_and_returns_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheets_db = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sheets_db)
    monkeypatch.setenv("DOC_AGG_ROUTE", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("DOC_SHEET_SQL", "1")

    step0 = DocResult(
        "accepted",
        spoken="From your files, in Inventory: 5 rows total.",
        answer="From your files, in Inventory: 5 rows total.",
        file=FILE_INV,
        sources=[FILE_INV],
        calls=0,
        analysis_verified=True,
        analysis_sections=["- Inventory: 5 rows"],
    )
    model = _ScriptedModel([])
    ctx, search, read = _dummy_tools()
    sql_calls = 0

    async def _sql(_q: str) -> str:
        nonlocal sql_calls
        sql_calls += 1
        return "row_count: 1"

    fake_clock = 100.0
    monkeypatch.setattr(dl.time, "monotonic", lambda: fake_clock)

    res, trace = asyncio.run(
        dl.cascade(
            "How many total items are in Inventory?",
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=15.0,
            elapsed_s=0.1,
            sql=_sql,
            sheets_db=sheets_db,
        )
    )
    assert res is step0
    assert len(model.calls) == 0
    assert sql_calls == 0
    assert trace["loop_entered"] is False
    assert trace["loop_steps"] == 0
    assert trace["stop_reason"] == "analysis_verified"
    assert trace["loop_s"] == 0.0


def test_sql_dedup_flag_off_unchanged_and_flag_on_nudges_then_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheets_db = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sheets_db)
    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("DOC_SHEET_SQL", "1")
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")

    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    ctx, search, read = _dummy_tools()
    dup_q1 = f"SELECT COUNT(*) FROM {TABLE_INV};"
    dup_q2 = f"  select   count(*)  from  {TABLE_INV}  ; "
    dup_q3 = f"SELECT count(*) FROM {TABLE_INV}"

    # Flag OFF (default): all 3 identical SQL calls execute normally and hit step_budget
    monkeypatch.delenv("DOC_LOOP_SQL_DEDUP", raising=False)
    assert dl.doc_loop_sql_dedup_enabled() is False

    sql_log_off: list[str] = []

    async def _sql_off(q: str) -> str:
        sql_log_off.append(q)
        return "row_count: 1\n| COUNT(*) |\n| --- |\n| 5 |"

    model_off = _ScriptedModel(
        [
            {"status": "tool", "tool": {"name": "sql", "args": {"query": dup_q1}}},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": dup_q2}}},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": dup_q3}}},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": dup_q3}}},
        ]
    )
    res_off, trace_off = asyncio.run(
        dl.cascade(
            "What is the row count?",
            step0,
            context=ctx,
            request=model_off,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.1,
            sql=_sql_off,
            sheets_db=sheets_db,
        )
    )
    assert res_off is step0
    assert len(sql_log_off) == 3
    assert trace_off["stop_reason"] == "step_budget"

    # Flag ON: 1st dup gets nudge (not re-executed), 2nd dup stops with no_new_segment
    monkeypatch.setenv("DOC_LOOP_SQL_DEDUP", "1")
    assert dl.doc_loop_sql_dedup_enabled() is True

    sql_log_on: list[str] = []

    async def _sql_on(q: str) -> str:
        sql_log_on.append(q)
        return "row_count: 1\n| COUNT(*) |\n| --- |\n| 5 |"

    model_on = _ScriptedModel(
        [
            {"status": "tool", "tool": {"name": "sql", "args": {"query": dup_q1}}},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": dup_q2}}},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": dup_q3}}},
        ]
    )
    res_on, trace_on = asyncio.run(
        dl.cascade(
            "What is the row count?",
            step0,
            context=ctx,
            request=model_on,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.1,
            sql=_sql_on,
            sheets_db=sheets_db,
        )
    )
    assert res_on is step0
    assert len(sql_log_on) == 1
    assert trace_on["stop_reason"] == "no_new_segment"
    assert trace_on["loop_steps"] == 3
    assert "you already ran this query: use its result or change it" in model_on.calls[2]["content"]


def test_sql_dedup_preserves_literals_and_no_progress_streak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheets_db = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sheets_db)
    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    monkeypatch.setenv("DOC_SHEET_SQL", "1")
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")
    monkeypatch.setenv("DOC_LOOP_SQL_DEDUP", "1")

    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    ctx, search, read = _dummy_tools()

    # Different string literals ('A' vs 'B') must NOT dedupe
    sql_log_lit: list[str] = []

    async def _sql_lit(q: str) -> str:
        sql_log_lit.append(q)
        return "row_count: 1\n| COUNT(*) |\n| --- |\n| 3 |"

    model_lit = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {
                    "name": "sql",
                    "args": {"query": f"SELECT COUNT(*) FROM {TABLE_INV} WHERE category = 'A'"},
                },
            },
            {
                "status": "tool",
                "tool": {
                    "name": "sql",
                    "args": {"query": f"SELECT COUNT(*) FROM {TABLE_INV} WHERE category = 'B'"},
                },
            },
            {"status": "none"},
            {"status": "none"},
        ]
    )
    _, trace_lit = asyncio.run(
        dl.cascade(
            "Compare category A and B counts",
            step0,
            context=ctx,
            request=model_lit,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.1,
            sql=_sql_lit,
            sheets_db=sheets_db,
        )
    )
    assert len(sql_log_lit) == 2
    assert trace_lit["stop_reason"] == "unverified_answer"

    # Repeated query must NOT reset no_progress_streak:
    # Step 1: SQL A (progress, streak=0)
    # Step 2: SQL A (dedup nudge, streak=1)
    # Step 3: search_files returning already-seen file -> stops with no_new_segment (streak >= 1)
    sql_log_streak: list[str] = []

    async def _sql_streak(q: str) -> str:
        sql_log_streak.append(q)
        return "row_count: 1\n| COUNT(*) |\n| --- |\n| 5 |"

    model_streak = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {"name": "sql", "args": {"query": f"SELECT COUNT(*) FROM {TABLE_INV}"}},
            },
            {
                "status": "tool",
                "tool": {"name": "sql", "args": {"query": f"SELECT COUNT(*) FROM {TABLE_INV}"}},
            },
            {
                "status": "tool",
                "tool": {"name": "search_files", "args": {"query": "inventory"}},
            },
        ]
    )
    _, trace_streak = asyncio.run(
        dl.cascade(
            "How many rows?",
            step0,
            context=ctx,
            request=model_streak,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.1,
            sql=_sql_streak,
            sheets_db=sheets_db,
        )
    )
    assert len(sql_log_streak) == 1
    assert trace_streak["stop_reason"] == "no_new_segment"
    assert trace_streak["loop_steps"] == 3
