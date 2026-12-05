"""Offline tests for ticket 390b loop SQL tool, sql_author, and AgentServer wiring."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import agent_server as agent_server_mod
from voice_pipeline import doc_loop as dl
from voice_pipeline import provider_failover, sql_author
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE_INV = "store.xlsx"


@pytest.fixture(autouse=True)
def _no_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    class _NoNetSocket(socket.socket):
        def __init__(
            self,
            family: Any = socket.AF_INET,
            type: Any = socket.SOCK_STREAM,
            proto: int = 0,
            fileno: Any = None,
        ) -> None:
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError("no network sockets in 390b offline tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


def _build_sheets_db(sheets_db: Path) -> str:
    """Create a populated ``.sheets.db`` with 16 rows (so high-col row data stays out of cards)."""
    tname = "t_store__inventory"
    rows = [
        (f"SKU-{i:02d}", f"Product {i:02d}", "OK" if i != 14 else "Out of Stock", 100.0 + i, i)
        for i in range(1, 17)
    ]
    cols = [
        {
            "column": "sku",
            "original_header": "SKU",
            "sqltype": "TEXT",
            "sample_values": [r[0] for r in rows[:5]],
            "distinct_values": None,
        },
        {
            "column": "product_name",
            "original_header": "Product Name",
            "sqltype": "TEXT",
            "sample_values": [r[1] for r in rows[:5]],
            "distinct_values": None,
        },
        {
            "column": "item_status",
            "original_header": "Item Status",
            "sqltype": "TEXT",
            "sample_values": ["OK", "Out of Stock"],
            "distinct_values": ["OK", "Out of Stock"],
        },
        {
            "column": "stock_value_php",
            "original_header": "Stock Value (PHP)",
            "sqltype": "REAL",
            "sample_values": [r[3] for r in rows[:5]],
            "distinct_values": None,
        },
        {
            "column": "qty",
            "original_header": "Qty",
            "sqltype": "INTEGER",
            "sample_values": [r[4] for r in rows[:5]],
            "distinct_values": None,
        },
    ]
    card_json = json.dumps(
        {
            "table_name": tname,
            "file": FILE_INV,
            "sheet": "Inventory",
            "row_count": len(rows),
            "columns": cols,
        }
    )
    card_text = (
        f"Table: {tname} (file: {FILE_INV}, sheet: Inventory, rows: {len(rows)})\n"
        "Columns:\n"
        "  - sku ('SKU', TEXT): samples=['SKU-01', 'SKU-02', 'SKU-03', 'SKU-04', 'SKU-05']\n"
        "  - product_name ('Product Name', TEXT): "
        "samples=['Product 01', 'Product 02', 'Product 03', 'Product 04', 'Product 05']\n"
        "  - item_status ('Item Status', TEXT): distinct=['OK', 'Out of Stock']\n"
        "  - stock_value_php ('Stock Value (PHP)', REAL): samples=[101.0, 102.0, 103.0]\n"
        "  - qty ('Qty', INTEGER): samples=[1, 2, 3, 4, 5]"
    )
    conn = sqlite3.connect(str(sheets_db))
    try:
        conn.execute(
            f"CREATE TABLE {tname} ("
            "sku TEXT, product_name TEXT, item_status TEXT, stock_value_php REAL, qty INTEGER)"
        )
        conn.executemany(f"INSERT INTO {tname} VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute(
            "CREATE TABLE sheet_cards ("
            "table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, sheet_name TEXT NOT NULL, "
            "row_count INTEGER NOT NULL, card_json TEXT NOT NULL, card_text TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE sheet_columns ("
            '"table" TEXT NOT NULL, "column" TEXT NOT NULL, original_header TEXT NOT NULL, '
            "sqltype TEXT NOT NULL, sample_values TEXT NOT NULL, distinct_values TEXT, "
            'PRIMARY KEY ("table", "column"))'
        )
        conn.execute(
            "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
            (tname, FILE_INV, "Inventory", len(rows), card_json, card_text),
        )
        for c in cols:
            conn.execute(
                "INSERT INTO sheet_columns VALUES (?, ?, ?, ?, ?, ?)",
                (
                    tname,
                    c["column"],
                    c["original_header"],
                    c["sqltype"],
                    json.dumps(c["sample_values"]),
                    json.dumps(c["distinct_values"]) if c["distinct_values"] is not None else None,
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return tname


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
        self.calls.append(
            {
                "system": system,
                "content": content,
                "schema": schema,
                "thinking": thinking,
                "max_output_tokens": max_output_tokens,
            }
        )
        return json.dumps(self._replies.pop(0))


def _dummy_tools() -> tuple[Any, Any, Any]:
    async def _ctx(_q: str) -> list[dict[str, Any]]:
        return [{"source": FILE_INV, "id": f"{FILE_INV}#0", "text": "Store inventory summary."}]

    async def _search(_q: str) -> list[str]:
        return [FILE_INV]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    return _ctx, _search, _read


def _build_sql_completion_db(sheets_db: Path) -> tuple[str, str, str]:
    """Typed rows for supplier-ID completion and a two-workbook count check."""
    source = "retail/Coke_Catalog.xlsx"
    store_a = "retail/7-Eleven.xlsx"
    store_b = "retail/Mighty_Mart.xlsx"
    conn = sqlite3.connect(str(sheets_db))
    try:
        conn.execute("CREATE TABLE t_coke__products (product_name TEXT, supplier_id TEXT)")
        conn.execute("INSERT INTO t_coke__products VALUES (?, ?)", ("Coke Can 330 ml", "SUP-005"))
        conn.execute("CREATE TABLE t_coke__suppliers (supplier_id TEXT, supplier_name TEXT)")
        conn.execute(
            "INSERT INTO t_coke__suppliers VALUES (?, ?)", ("SUP-005", "Northline Beverage Co.")
        )
        conn.execute("CREATE TABLE t_711__inventory (sku_count INTEGER)")
        conn.execute("INSERT INTO t_711__inventory VALUES (1555)")
        conn.execute("CREATE TABLE t_mighty__inventory (sku_count INTEGER)")
        conn.execute("INSERT INTO t_mighty__inventory VALUES (1395)")
        conn.execute(
            "CREATE TABLE sheet_cards (table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, "
            "sheet_name TEXT NOT NULL, row_count INTEGER NOT NULL, card_json TEXT NOT NULL, "
            "card_text TEXT NOT NULL)"
        )
        card_rows = [
            (
                "t_coke__products",
                source,
                "Products",
                1,
                [
                    {
                        "column": "product_name",
                        "original_header": "Product Name",
                        "sqltype": "TEXT",
                    },
                    {"column": "supplier_id", "original_header": "Supplier ID", "sqltype": "TEXT"},
                ],
            ),
            (
                "t_coke__suppliers",
                source,
                "Suppliers",
                1,
                [
                    {"column": "supplier_id", "original_header": "Supplier ID", "sqltype": "TEXT"},
                    {
                        "column": "supplier_name",
                        "original_header": "Supplier Name",
                        "sqltype": "TEXT",
                    },
                ],
            ),
            (
                "t_711__inventory",
                store_a,
                "Inventory",
                1,
                [{"column": "sku_count", "original_header": "SKU Count", "sqltype": "INTEGER"}],
            ),
            (
                "t_mighty__inventory",
                store_b,
                "Inventory",
                1,
                [{"column": "sku_count", "original_header": "SKU Count", "sqltype": "INTEGER"}],
            ),
        ]
        for table, file_, sheet, row_count, columns in card_rows:
            card = {
                "table_name": table,
                "file": file_,
                "sheet": sheet,
                "row_count": row_count,
                "columns": columns,
            }
            conn.execute(
                "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
                (table, file_, sheet, row_count, json.dumps(card), f"Table: {table}"),
            )
        conn.commit()
    finally:
        conn.close()
    return source, store_a, store_b


def _run_sql_completion(question: str, step0: DocResult, sdb: Path, replies: list[dict[str, Any]]):
    sql_fn, cards = dl.make_sql_tool(sdb)
    ctx, search, read = _dummy_tools()
    model = _ScriptedModel(replies)
    result, trace = asyncio.run(
        dl.cascade(
            question,
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=list(dict.fromkeys(str(c["rel_key"]) for c in cards)),
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
            sheets_db=sdb,
            sheet_sql=True,
        )
    )
    return result, trace, model


def test_flag_off_is_byte_identical(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(dl.DOC_SHEET_SQL_ENV, raising=False)
    monkeypatch.delenv(sql_author.SQL_AUTHOR_ENV, raising=False)

    assert dl.doc_sheet_sql_enabled() is False
    assert dl.loop_tool_names() == dl.LOOP_TOOL_NAMES == ("search_files", "read_segments", "calc")
    assert dl.loop_system() == dl.LOOP_SYSTEM
    assert dl.loop_schema() == dl.LOOP_SCHEMA
    assert dl.parse_loop_reply({"tool": {"name": "sql", "args": {"query": "SELECT 1"}}}) is None

    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    model = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])

    res, trace = asyncio.run(
        dl.cascade(
            "What is the total stock value across all items?",
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sheets_db=sdb,
        )
    )
    assert res is step0
    assert set(trace) == {"loop_entered", "loop_steps", "stop_reason", "loop_s", "calls"}
    assert model.calls[0]["system"] == dl.LOOP_SYSTEM
    assert model.calls[0]["schema"] == dl.LOOP_SCHEMA
    assert "Spreadsheet schema cards" not in model.calls[0]["content"]


def test_loop_aggregate_calls_sql_and_uses_tool_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.delenv(sql_author.SQL_AUTHOR_ENV, raising=False)

    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_sheets_db(sdb)
    sql_fn, cards = dl.make_sql_tool(sdb)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV], calls=1)

    model = _ScriptedModel(
        [
            {
                "tool": {
                    "name": "sql",
                    "args": {
                        "query": (
                            f"SELECT product_name, sku FROM {tname} "
                            "WHERE item_status = 'Out of Stock'"
                        )
                    },
                }
            },
            {
                "status": "answer",
                "answer": "There is 1 out-of-stock SKU: Product 14.",
                "quotes": [
                    {"file": FILE_INV, "quote": "matched_names: Product 14"},
                ],
                "calc": None,
            },
        ]
    )

    res, trace = asyncio.run(
        dl.cascade(
            "How many SKUs are out of stock?",
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
        )
    )
    assert res.status == "accepted", res.rejected
    assert "Product 14" in (res.spoken or "")
    assert trace["stop_reason"] == "verified"
    assert trace["sql_calls"] == 1
    assert "sql" in model.calls[0]["schema"]["properties"]["tool"]["properties"]["name"]["enum"]
    assert "WINS over your own arithmetic" in model.calls[0]["system"]
    tool_msg = model.calls[1]["content"]
    assert "Tool result (sql):" in tool_msg
    assert "row_count: 1" in tool_msg
    assert "matched_names: Product 14" in tool_msg


def test_supplier_id_only_sql_result_gets_scoped_name_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.delenv("DOC_LOOP_FORCE", raising=False)
    monkeypatch.delenv("DOC_SQL_EVIDENCE", raising=False)
    sdb = tmp_path / "corpus.db.sheets.db"
    source, _, _ = _build_sql_completion_db(sdb)
    step0 = DocResult("none", sources=[source], calls=1)
    replies = [
        {
            "tool": {
                "name": "sql",
                "args": {
                    "query": (
                        "SELECT supplier_id FROM t_coke__products "
                        "WHERE product_name = 'Coke Can 330 ml'"
                    )
                },
            }
        },
        {
            "status": "answer",
            "answer": "Coke Can 330 ml is supplied by SUP-005.",
            "quotes": [{"file": source, "quote": "| SUP-005 |"}],
            "calc": None,
        },
    ]
    result, trace, model = _run_sql_completion("Who supplies Coke Can 330 ml?", step0, sdb, replies)
    assert result.status == "accepted"
    assert "Northline Beverage Co." in (result.answer or "")
    assert trace["sql_calls"] == 2
    assert len(model.calls) == 2


def test_two_entity_sql_completion_requires_evidence_for_each_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.setenv(dl.DOC_TWO_ENTITY_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    _, store_a, store_b = _build_sql_completion_db(sdb)
    step0 = DocResult("none", sources=[store_a, store_b], calls=1)
    replies = [
        {"tool": {"name": "sql", "args": {"query": "SELECT sku_count FROM t_711__inventory"}}},
        {
            "status": "answer",
            "answer": "7-Eleven has 1555 SKUs and Mighty Mart has 1555 SKUs.",
            "quotes": [{"file": store_a, "quote": "| 1555 |"}],
            "calc": None,
        },
        {"tool": {"name": "sql", "args": {"query": "SELECT sku_count FROM t_mighty__inventory"}}},
        {
            "status": "answer",
            "answer": "7-Eleven has 1555 SKUs and Mighty Mart has 1395 SKUs.",
            "quotes": [
                {"file": store_a, "quote": "| 1555 |"},
                {"file": store_b, "quote": "| 1395 |"},
            ],
            "calc": None,
        },
    ]
    result, trace, model = _run_sql_completion(
        "How many SKUs does each store carry?", step0, sdb, replies
    )
    assert result.status == "accepted"
    assert "Mighty Mart has 1395 SKUs" in (result.answer or "")
    assert trace["sql_calls"] == 2
    assert len(model.calls) == 4


def test_sql_error_gets_one_repair_turn_and_missing_distinct_abstains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_sheets_db(sdb)
    sql_fn, cards = dl.make_sql_tool(sdb)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV], calls=1)

    # First query uses a nonexistent column -> repaired on the next turn.
    model = _ScriptedModel(
        [
            {"tool": {"name": "sql", "args": {"query": f"SELECT SUM(bad_col) FROM {tname}"}}},
            {
                "tool": {
                    "name": "sql",
                    "args": {"query": f"SELECT SUM(qty) AS total_qty FROM {tname}"},
                }
            },
            {
                "status": "answer",
                "answer": "Total quantity is 136.",
                "quotes": [{"file": FILE_INV, "quote": "| 136 |"}],
                "calc": None,
            },
        ]
    )
    res, trace = asyncio.run(
        dl.cascade(
            "What is the total quantity across all rows?",
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
        )
    )
    assert res.status == "accepted"
    assert "136" in (res.answer or "")
    assert "SQL error:" in model.calls[1]["content"]
    assert trace["sql_calls"] == 1

    # Filter value absent from distinct=['OK', 'Out of Stock'] -> abstains without guessing.
    abstain_model = _ScriptedModel(
        [
            {"status": "none", "answer": "Discontinued is not in distinct values."},
            {"status": "none", "answer": "Discontinued is not in distinct values."},
        ]
    )
    res2, _ = asyncio.run(
        dl.cascade(
            "How many SKUs have status Discontinued across all rows?",
            step0,
            context=ctx,
            request=abstain_model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
        )
    )
    assert res2.status == "none"


def test_sql_author_prompt_has_no_row_data_and_falls_back_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.setenv(sql_author.SQL_AUTHOR_ENV, "openrouter")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_sheets_db(sdb)
    sql_fn, cards = dl.make_sql_tool(sdb)

    # 1. Prompt contains ONLY schema cards + question (no row 14 high-cardinality data).
    seen_prompts: list[tuple[str, str]] = []

    async def ok_or(system: str, content: str) -> str:
        seen_prompts.append((system, content))
        return json.dumps({"sql": f"SELECT SUM(qty) AS total_qty FROM {tname}"})

    authored = asyncio.run(
        sql_author.author_sql(
            "What is the total qty?",
            cards,
            request_fn=ok_or,
            validate_fn=dl.validate_readonly_sql,
        )
    )
    assert authored.startswith("SELECT SUM(qty)")
    assert "Schema cards:" in seen_prompts[0][1]
    assert "Question: What is the total qty?" in seen_prompts[0][1]
    assert "Product 14" not in seen_prompts[0][1]
    assert "SKU-14" not in seen_prompts[0][1]

    # 2. Timeout / invalid SQL in author falls back to loop model writing SQL.
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV], calls=1)

    async def bad_author(_q: str, _cards: Any, _tables: Any) -> str:
        raise sql_author.SqlAuthorError("SQL author timed out after 5.0s")

    fallback_model = _ScriptedModel(
        [
            {"tool": {"name": "sql", "args": {"question": "total qty", "tables": tname}}},
            {"tool": {"name": "sql", "args": {"query": f"SELECT SUM(qty) FROM {tname}"}}},
            {
                "status": "answer",
                "answer": "136",
                "quotes": [{"file": FILE_INV, "quote": "| 136 |"}],
                "calc": None,
            },
        ]
    )
    res, trace = asyncio.run(
        dl.cascade(
            "What is the total quantity across all rows?",
            step0,
            context=ctx,
            request=fallback_model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
            sql_author_fn=bad_author,
        )
    )
    assert res.status == "accepted"
    assert trace["sql_calls"] == 1
    assert "SQL authoring subagent failed" in fallback_model.calls[1]["content"]
    # Fallback step switches prompt back to direct-SQL query instructions.
    assert '{"query":' in fallback_model.calls[1]["system"]

    # 3. OpenRouter key is never logged on failure.
    secret_key = "sk-or-secret-never-log-99999"
    key_file = tmp_path / "or_key.txt"
    key_file.write_text(secret_key, encoding="utf-8")
    monkeypatch.setattr(provider_failover, "OPENROUTER_KEY_FILE", key_file)

    async def boom_openrouter(*_a: Any, **_kw: Any) -> tuple[str, dict[str, Any]]:
        raise provider_failover.OpenRouterError(f"failed with {secret_key}", status=500)

    monkeypatch.setattr(provider_failover, "openrouter_call", boom_openrouter)
    with caplog.at_level(logging.DEBUG), pytest.raises(sql_author.SqlAuthorError) as exc_info:
        asyncio.run(sql_author.author_sql("total?", cards, validate_fn=dl.validate_readonly_sql))
    assert secret_key not in str(exc_info.value)
    assert secret_key not in caplog.text


def test_agent_server_wires_sql_closure_from_docs_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)
    monkeypatch.setenv("DOC_LOOP", "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.delenv(sql_author.SQL_AUTHOR_ENV, raising=False)

    corpus_db = tmp_path / "corpus.db"
    corpus_db.write_bytes(b"")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_sheets_db(sdb)

    async def fake_read_documents(*_a: Any, **_kw: Any) -> DocResult:
        return DocResult("none", sources=[FILE_INV], calls=1)

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    model = _ScriptedModel(
        [
            {
                "tool": {
                    "name": "sql",
                    "args": {
                        "query": (
                            f"SELECT COUNT(*) AS n FROM {tname} WHERE item_status = 'Out of Stock'"
                        )
                    },
                }
            },
            {
                "status": "answer",
                "answer": "1 SKU is out of stock.",
                "quotes": [{"file": FILE_INV, "quote": "| 1 |"}],
                "calc": None,
            },
        ]
    )

    async def fake_call_tool(name: str, _args: dict[str, Any]) -> Any:
        if name == "doc_context":
            return [{"source": FILE_INV, "id": f"{FILE_INV}#0", "text": "Summary"}]
        return []

    server = agent_server_mod.AgentServer(
        object(), [], tmp_path / "srv.jsonl", doc_json_request=model, docs_db=corpus_db
    )
    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    agent_server_mod.doc_route.set_cached_files(server, [FILE_INV])

    result = asyncio.run(server._ask_docs("How many SKUs are out of stock?", "", NOW, None))
    assert result.status == "accepted", result.rejected
    assert "1 SKU is out of stock" in (result.spoken or "")
    assert "Tool result (sql):" in model.calls[1]["content"]
    assert "row_count: 1" in model.calls[1]["content"]
