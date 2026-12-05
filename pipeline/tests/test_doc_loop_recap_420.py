"""Offline tests for ticket 420: the hard-mode RECAP enforced by the doc loop.

A fake model scripts the loop; the RECAP module records evidence and checks the
plan. Flag ``DOC_HARD_RECAP`` off (or an explicit ``hard_recap=False``) is
byte-identical to the pre-420 loop.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_loop as dl
from voice_pipeline import outbox
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
REPO_ROOT = Path(__file__).resolve().parents[2]
FILE_INV = "store.xlsx"
TABLE_INV = "t_store__inventory"
QUESTION = "What is the total quantity across all rows?"
SQL_QTY = f"SELECT SUM(qty) AS total_qty FROM {TABLE_INV}"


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
                raise AssertionError("no network sockets in 420 offline tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DOC_HARD_RECAP",
        "CI_GATE_HARD_MODE",
        "DOC_EXPORT",
        "DOC_OUTBOX",
        "DOC_AGG_ROUTE",
        "DOC_SHEET_DATES",
        "DOC_LOOP_SQL_DEDUP",
        "DOC_QUOTE_NORM",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")


def _load_script(name: str, rel_path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _build_sheets_db(sheets_db: Path) -> str:
    rows = [
        (f"SKU-{i:02d}", f"Product {i:02d}", "OK" if i != 14 else "Out of Stock", 100.0 + i, i)
        for i in range(1, 17)
    ]
    cols = [
        {
            "column": "sku",
            "original_header": "SKU",
            "sqltype": "TEXT",
            "sample_values": [],
            "distinct_values": None,
        },
        {
            "column": "product_name",
            "original_header": "Product Name",
            "sqltype": "TEXT",
            "sample_values": [],
            "distinct_values": None,
        },
        {
            "column": "item_status",
            "original_header": "Item Status",
            "sqltype": "TEXT",
            "sample_values": ["OK"],
            "distinct_values": ["OK", "Out of Stock"],
        },
        {
            "column": "stock_value_php",
            "original_header": "Stock Value (PHP)",
            "sqltype": "REAL",
            "sample_values": [],
            "distinct_values": None,
        },
        {
            "column": "qty",
            "original_header": "Qty",
            "sqltype": "INTEGER",
            "sample_values": [],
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
    card_text = (
        f"Table: {TABLE_INV} (file: {FILE_INV}, sheet: Inventory, rows: {len(rows)})\n"
        "Columns:\n"
        "  - sku ('SKU', TEXT)\n"
        "  - product_name ('Product Name', TEXT)\n"
        "  - item_status ('Item Status', TEXT): distinct=['OK', 'Out of Stock']\n"
        "  - stock_value_php ('Stock Value (PHP)', REAL)\n"
        "  - qty ('Qty', INTEGER)"
    )
    conn = sqlite3.connect(str(sheets_db))
    try:
        conn.execute(
            f"CREATE TABLE {TABLE_INV} "
            "(sku TEXT, product_name TEXT, item_status TEXT, stock_value_php REAL, qty INTEGER)"
        )
        conn.executemany(f"INSERT INTO {TABLE_INV} VALUES (?, ?, ?, ?, ?)", rows)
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
            (TABLE_INV, FILE_INV, "Inventory", len(rows), card_json, card_text),
        )
        for c in cols:
            conn.execute(
                "INSERT INTO sheet_columns VALUES (?, ?, ?, ?, ?, ?)",
                (
                    TABLE_INV,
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


def _recap_reply(
    contracts: list[dict[str, Any]],
    assumptions: list[dict[str, Any]] | None = None,
    edges: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "status": "tool",
        "tool": {
            "name": "recap",
            "args": {
                "contracts": contracts,
                "assumptions": assumptions or [],
                "edges": edges or [],
            },
        },
    }


def _c1(ask: str = "total quantity", form: str = "number") -> dict[str, Any]:
    return {"id": "C1", "ask": ask, "source": "files", "form": form}


def _run(model: _ScriptedModel, sdb: Path, question: str = QUESTION, **extra: Any) -> Any:
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    return asyncio.run(
        dl.cascade(
            question,
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            hard_recap=True,
            **extra,
        )
    )


def test_abstain_with_open_contract_refused_then_answered(tmp_path: Path) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    model = _ScriptedModel(
        [
            _recap_reply([_c1()]),
            {"status": "none", "answer": ""},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {
                "status": "answer",
                "answer": "The total quantity is 136 [1].",
                "quotes": [],
                "calc": None,
                "recap": {"met": ["C1"]},
            },
        ]
    )
    res, trace = _run(model, sdb)
    assert res.status == "accepted", res.rejected
    assert trace["stop_reason"] == "verified"
    assert trace["recap"]["contracts"][0]["status"] == "met"
    assert trace["recap"]["abstain_refused"] == 1


def test_fabricated_figure_rejected_until_grounded(tmp_path: Path) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    model = _ScriptedModel(
        [
            _recap_reply([_c1()]),
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {
                "status": "answer",
                "answer": "The total is 999.",
                "quotes": [],
                "calc": None,
                "recap": {"met": ["C1"]},
            },
            {
                "status": "answer",
                "answer": "The total quantity is 136 [1].",
                "quotes": [],
                "calc": None,
                "recap": {"met": ["C1"]},
            },
        ]
    )
    res, trace = _run(model, sdb)
    assert res.status == "accepted", res.rejected
    assert "136" in (res.answer or "")
    assert trace["recap"]["rejected_answers"] >= 1


def test_two_contracts_one_blocked_spoken_says_both(tmp_path: Path) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    model = _ScriptedModel(
        [
            _recap_reply([_c1(), {"id": "C2", "ask": "discontinued items", "form": "number"}]),
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {
                "status": "answer",
                "answer": "The total quantity is 136 [1]; the rest could not be found.",
                "quotes": [],
                "calc": None,
                "recap": {
                    "met": ["C1"],
                    "blocked": [
                        {"id": "C2", "reason": "no discontinued status in the table", "calls": [1]}
                    ],
                },
            },
        ]
    )
    res, trace = _run(model, sdb)
    assert res.status == "accepted", res.rejected
    spoken = res.spoken or ""
    assert "136" in spoken
    assert "could not find" in spoken.lower()
    assert trace["recap"]["contracts"][1]["status"] == "blocked"


def test_unverified_assumption_stated_in_answer(tmp_path: Path) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    model = _ScriptedModel(
        [
            _recap_reply(
                [_c1()],
                assumptions=[
                    {"id": "A1", "text": "the qty column counts sellable units", "verify": "header"}
                ],
            ),
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {
                "status": "answer",
                "answer": "The total quantity is 136 [1].",
                "quotes": [],
                "calc": None,
                "recap": {"met": ["C1"]},
            },
        ]
    )
    res, trace = _run(model, sdb)
    assert res.status == "accepted", res.rejected
    assert "Assuming" in (res.spoken or "")
    assert trace["recap"]["assumptions"][0]["verified"] is False


def test_no_recap_call_builds_one_contract_from_question(tmp_path: Path) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    model = _ScriptedModel(
        [
            # the first reply is discarded: in RECAP mode the model must write the recap first
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {
                "status": "answer",
                "answer": "The total quantity is 136 [1].",
                "quotes": [],
                "calc": None,
            },
        ]
    )
    res, trace = _run(model, sdb)
    assert res.status == "accepted", res.rejected
    assert trace["recap"]["contracts"][0]["ask"] == QUESTION
    assert trace["recap"]["contracts"][0]["status"] == "met"


def test_auto_recap_rejected_answer_then_grounded_keeps_int_calls(tmp_path: Path) -> None:
    # The model skips the recap tool (one-contract fallback) and its FIRST
    # answer fabricates a figure: the RECAP check rejects it and the loop must
    # continue (not error) and accept the grounded answer; the result's
    # ``calls`` stays the integer model-call count (the auto-claim must not
    # shadow the loop's calls counter).
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    model = _ScriptedModel(
        [
            # the first reply is discarded: in RECAP mode the model must write the recap first
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {"status": "tool", "tool": {"name": "sql", "args": {"query": SQL_QTY}}},
            {
                "status": "answer",
                "answer": "The total is 999.",
                "quotes": [],
                "calc": None,
            },
            {
                "status": "answer",
                "answer": "The total quantity is 136 [1].",
                "quotes": [],
                "calc": None,
            },
        ]
    )
    res, trace = _run(model, sdb)
    assert res.status == "accepted", res.rejected
    assert "136" in (res.answer or "")
    assert isinstance(res.calls, int)
    assert res.calls >= 3
    assert trace["recap"]["rejected_answers"] >= 1
    assert trace["recap"]["contracts"][0]["status"] == "met"


def test_never_finishing_model_ends_with_partial_answer(tmp_path: Path) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    model = _ScriptedModel(
        [
            _recap_reply([_c1()]),
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
        ]
    )
    res, trace = _run(model, sdb)
    assert res.status == "accepted"
    assert "could not confirm" in (res.spoken or "")
    assert trace["stop_reason"] == "step_budget"


def test_export_evidence_recorded_and_row_count_answer_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_EXPORT_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_sheets_db(sdb)
    box = outbox.Outbox(tmp_path / "outbox")
    export_fn = dl.make_export_tool(sdb, box)
    model = _ScriptedModel(
        [
            _recap_reply([_c1("the completed sheet", form="file")]),
            {
                "status": "tool",
                "tool": {
                    "name": "export",
                    "args": {"query": f"SELECT * FROM {tname}", "title": "Sheet"},
                },
            },
            {
                "status": "answer",
                "answer": "I exported 16 rows [1].",
                "quotes": [],
                "calc": None,
                "recap": {"met": ["C1"]},
            },
        ]
    )
    res, trace = _run(model, sdb, export=export_fn)
    assert res.status == "accepted", res.rejected
    assert trace["recap"]["evidence_calls"] == [1]
    assert len(trace["export_files"]) == 2


def test_flag_off_and_explicit_off_are_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_sheets_db(sdb)
    assert dl.doc_hard_recap_enabled() is False
    # the recap flag never changes the default tool list / prompt / schema
    assert dl.loop_tool_names(recap=False) == dl.loop_tool_names()
    assert dl.loop_system(recap=False) == dl.loop_system()
    assert dl.loop_schema(recap=False) == dl.loop_schema()
    assert "recap" not in dl.LOOP_SYSTEM
    assert "recap" not in json.dumps(dl.LOOP_SCHEMA)
    assert dl.parse_loop_reply({"tool": {"name": "recap", "args": {"contracts": []}}}) is None

    model = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    res, trace = asyncio.run(
        dl.cascade(
            QUESTION,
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
    assert "recap" not in trace
    # the step content and prompt equal the no-recap baseline exactly
    assert model.calls[0]["system"] == dl.loop_system(sheet_sql=True)
    assert model.calls[0]["schema"] == dl.loop_schema(sheet_sql=True)
    assert "recap" not in model.calls[0]["system"]
    assert (
        "recap" not in model.calls[0]["schema"]["properties"]["tool"]["properties"]["name"]["enum"]
    )

    # the env flag alone never changes the default prompts; an explicit
    # hard_recap=False stays byte-identical even with the env on
    monkeypatch.setenv(dl.DOC_HARD_RECAP_ENV, "1")
    assert dl.doc_hard_recap_enabled() is True
    assert dl.loop_system(recap=False) == dl.loop_system()
    assert dl.loop_schema(recap=False) == dl.loop_schema()
    model2 = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])
    res2, trace2 = asyncio.run(
        dl.cascade(
            QUESTION,
            step0,
            context=ctx,
            request=model2,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            hard_recap=False,
        )
    )
    assert res2 is step0
    assert "recap" not in trace2
    assert model2.calls[0]["system"] == dl.loop_system(sheet_sql=True)


def test_ci_gate_recap_flag_plumbing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cg = _load_script("ci_gate_420", "scripts/ci_gate.py")
    q_path = tmp_path / "q.jsonl"
    row = {
        "id": "hrd-013",
        "tier": "core",
        "stratum": "sheets",
        "unanswerable": False,
        "question": "q",
        "gold_answer": "a",
        "files": [],
        "requires": [],
        "web_fact": None,
        "scoring": {"type": "rubric", "must_do": ["ok"]},
    }
    q_path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    recap_obj = {
        "contracts": [{"id": "C1", "status": "met", "ask": "q", "calls": [1]}],
        "assumptions": [],
        "edges_fired": [],
        "evidence_calls": [1],
        "rejected_answers": 0,
        "abstain_refused": 0,
    }

    async def ask_fn(_row: Any) -> dict[str, Any]:
        return {
            "status": "accepted",
            "spoken": "ok",
            "file": None,
            "files": [],
            "calls": 1,
            "seconds": 0.01,
            "tokens_in": 0,
            "tokens_out": 0,
            "recap": recap_obj,
        }

    # flag on, no hard-mode env: keys unchanged
    monkeypatch.delenv("CI_GATE_HARD_MODE", raising=False)
    out_off = tmp_path / "off"
    cg.run_questions_stage(
        questions_path=q_path,
        db_path=None,
        corpus_dir=None,
        out_dir=out_off,
        flags={"DOC_HARD_RECAP": "1"},
        ask_fn=ask_fn,
    )
    rec_off = json.loads(
        (out_off / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert "recap" not in rec_off

    # flag on + CI_GATE_HARD_MODE=1: the row carries recap
    monkeypatch.setenv("CI_GATE_HARD_MODE", "1")
    out_on = tmp_path / "on"
    cg.run_questions_stage(
        questions_path=q_path,
        db_path=None,
        corpus_dir=None,
        out_dir=out_on,
        flags={"DOC_HARD_RECAP": "1"},
        ask_fn=ask_fn,
    )
    rec_on = json.loads(
        (out_on / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert rec_on["recap"] == recap_obj
