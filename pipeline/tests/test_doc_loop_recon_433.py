"""Offline tests for ticket 433: RECAP reconnaissance + forced/revisable RECAP in
the doc loop (flag ``DOC_HARD_RECAP``, hard turns only).

A fake model scripts the loop; the reconnaissance block is built from a real
side DB; the RECAP is forced, auto-filled and revisable. Flag off is
byte-identical to the pre-433 loop.
"""

from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_loop as dl
from voice_pipeline import recap as recap_mod
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE_INV = "inventory.xlsx"
TABLE_INV = "t_items"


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
                raise AssertionError("no network sockets in 433 offline tests")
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


def _card_col(
    column: str, header: str, sqltype: str, distinct: list[str] | None = None
) -> dict[str, Any]:
    return {
        "column": column,
        "original_header": header,
        "sqltype": sqltype,
        "sample_values": [],
        "distinct_values": distinct,
    }


def _add_table(
    conn: sqlite3.Connection,
    *,
    table: str,
    file: str,
    sheet: str,
    cols: list[dict[str, Any]],
    rows: list[tuple[Any, ...]],
) -> None:
    coldefs = ", ".join(f'"{c["column"]}" {c["sqltype"]}' for c in cols)
    conn.execute(f'CREATE TABLE "{table}" ({coldefs})')
    placeholders = ", ".join("?" for _ in cols)
    conn.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', rows)
    card = {
        "table_name": table,
        "file": file,
        "sheet": sheet,
        "row_count": len(rows),
        "columns": cols,
    }
    conn.execute(
        "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
        (table, file, sheet, len(rows), json.dumps(card), "card"),
    )


def _build_db(path: Path) -> Path:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE sheet_cards (table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, "
            "sheet_name TEXT NOT NULL, row_count INTEGER NOT NULL, card_json TEXT NOT NULL, "
            "card_text TEXT NOT NULL)"
        )
        conn.execute(
            'CREATE TABLE sheet_columns ("table" TEXT NOT NULL, "column" TEXT NOT NULL, '
            "original_header TEXT NOT NULL, sqltype TEXT NOT NULL, sample_values TEXT NOT NULL, "
            'distinct_values TEXT, PRIMARY KEY ("table", "column"))'
        )
        _add_table(
            conn,
            table=TABLE_INV,
            file=FILE_INV,
            sheet="Items",
            cols=[_card_col("name", "Name", "TEXT"), _card_col("qty", "Qty", "INTEGER")],
            rows=[("Widget", 5)],
        )
        _add_table(
            conn,
            table="t_store",
            file="stores.xlsx",
            sheet="Stores",
            cols=[_card_col("store", "Store", "TEXT"), _card_col("qty", "Qty", "INTEGER")],
            rows=[("Warehouse B", 40), ("Warehouse B", 2)],
        )
        conn.commit()
    finally:
        conn.close()
    return path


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
        return [{"source": FILE_INV, "id": f"{FILE_INV}#0", "text": "Inventory summary."}]

    async def _search(_q: str) -> list[str]:
        return [FILE_INV, "stores.xlsx"]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    return _ctx, _search, _read


def _recap_reply(
    contracts: list[dict[str, Any]],
    assumptions: list[dict[str, Any]] | None = None,
    edges: list[dict[str, Any]] | None = None,
    revise: bool = False,
) -> dict[str, Any]:
    args: dict[str, Any] = {
        "contracts": contracts,
        "assumptions": assumptions or [],
        "edges": edges or [],
    }
    if revise:
        args["revise"] = True
    return {"status": "tool", "tool": {"name": "recap", "args": args}}


def _sql_reply(query: str) -> dict[str, Any]:
    return {"status": "tool", "tool": {"name": "sql", "args": {"query": query}}}


def _answer(
    text: str, met: list[str] | None = None, blocked: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    claims: dict[str, Any] = {}
    if met:
        claims["met"] = met
    if blocked:
        claims["blocked"] = blocked
    return {"status": "answer", "answer": text, "quotes": [], "calc": None, "recap": claims}


def _run(model: _ScriptedModel, sdb: Path, question: str, **extra: Any) -> Any:
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV, "stores.xlsx"], calls=1)
    return asyncio.run(
        dl.cascade(
            question,
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_INV, "stores.xlsx"],
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            hard_recap=True,
            **extra,
        )
    )


def _revision_prompts(model: _ScriptedModel) -> int:
    return sum(
        c["content"].count("RECAP revision needed") + c["system"].count("RECAP revision needed")
        for c in model.calls
    )


# --- (a) prose on step 1 is re-prompted once, then the model calls recap ----------


def test_prose_on_step_one_is_re_prompted_then_recap(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "c.db.sheets.db")
    model = _ScriptedModel(
        [
            {"status": "answer", "answer": "I think it is 5.", "quotes": [], "calc": None},
            _recap_reply([{"id": "C1", "ask": "how many widgets", "form": "number"}]),
            _sql_reply(f"SELECT SUM(qty) AS total FROM {TABLE_INV}"),
            _answer("There are 5 Widget [1].", met=["C1"]),
        ]
    )
    res, trace = _run(model, sdb, "How many Widgets are in stock?")
    assert res.status == "accepted", res.rejected
    assert trace["recon"]["forced_recap"] is True
    assert trace["recon"]["fallback_recap"] is False
    # the force re-prompt consumed the first (prose) step; the recap came next
    assert len(model.calls) >= 4


# --- (b) a model that never calls recap falls back (marked in the trace) ----------


def test_never_calling_recap_marks_fallback(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "c.db.sheets.db")
    model = _ScriptedModel(
        [
            _sql_reply(f"SELECT SUM(qty) AS total FROM {TABLE_INV}"),  # discarded: recap first
            _sql_reply(f"SELECT SUM(qty) AS total FROM {TABLE_INV}"),
            _answer("There are 5 Widget [1]."),
        ]
    )
    res, trace = _run(model, sdb, "How many Widgets are in stock?")
    assert res.status == "accepted", res.rejected
    assert trace["recon"]["fallback_recap"] is True
    assert trace["recon"]["forced_recap"] is True


# --- (c) auto-assumptions appear in the RECAP and the trace -----------------------


def test_auto_assumptions_from_probes(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "c.db.sheets.db")
    model = _ScriptedModel(
        [
            _sql_reply(f"SELECT SUM(qty) AS total FROM {TABLE_INV}"),  # discarded: recap first
            _sql_reply(f"SELECT SUM(qty) AS total FROM {TABLE_INV}"),
            _answer("There are 5 Widget [1]."),
        ]
    )
    res, trace = _run(model, sdb, "How many Widgets are in stock?")
    assert res.status == "accepted", res.rejected
    recon_probe = next(p for p in trace["recon"]["probes"] if p["surface"] == "Widgets")
    assert recon_probe["outcome"] == "found"
    assert recon_probe["resolved"] == "Widget"
    auto = [a for a in trace["recap"]["assumptions"] if a["id"].startswith("A_auto_")]
    assert auto and auto[0]["text"] == "Widgets = Widget" and auto[0]["verified"] is True


# --- (d) the answer must use the canonical record, not the raw spelling -----------


def test_raw_spelling_rejected_then_canonical_accepted(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "c.db.sheets.db")
    model = _ScriptedModel(
        [
            _recap_reply([{"id": "C1", "ask": "how many widgets are in stock", "form": "number"}]),
            _sql_reply(f"SELECT SUM(qty) AS total FROM {TABLE_INV}"),
            _answer("There are 5 Widgets [1].", met=["C1"]),
            _answer("There are 5 Widget [1].", met=["C1"]),
        ]
    )
    res, trace = _run(model, sdb, "How many Widgets are in stock?")
    assert res.status == "accepted", res.rejected
    assert trace["recap"]["rejected_answers"] >= 1
    assert "Widget" in (res.answer or "") and "Widgets" not in (res.answer or "")


# --- (e) a contradicting tool result triggers exactly one revision ---------------


def test_contradiction_triggers_one_revision(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "c.db.sheets.db")
    c1 = [{"id": "C1", "ask": "units for the store", "form": "number"}]
    a1 = [{"id": "A1", "text": "the store is Main", "verify": "sql"}]
    model = _ScriptedModel(
        [
            _recap_reply(c1, assumptions=a1),
            _sql_reply("SELECT store, qty FROM t_store WHERE store = 'Main'"),
            _recap_reply(
                c1,
                assumptions=[{"id": "A1", "text": "the store is Warehouse B", "verify": "sql"}],
                revise=True,
            ),
            _sql_reply(
                "SELECT COUNT(*) AS n, SUM(qty) AS total FROM t_store WHERE store = 'Warehouse B'"
            ),
            _answer("The total is 42 [2].", met=["C1"]),
        ]
    )
    res, trace = _run(model, sdb, "How many units for the Main store?")
    assert res.status == "accepted", res.rejected
    assert trace["recon"]["revisions"] == 1
    assert len(trace["recap"]["recap_history"]) == 1
    assert "A1" in trace["recap"]["recap_history"][0]["reason"]
    assert _revision_prompts(model) >= 1


# --- (e/cap) revisions are capped at MAX_RECAP_REVISIONS --------------------------


def test_revisions_are_capped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dl, "LOOP_MAX_PROPOSAL_STEPS", 30)
    sdb = _build_db(tmp_path / "c.db.sheets.db")
    c1 = [{"id": "C1", "ask": "units for the store", "form": "number"}]
    a1 = [{"id": "A1", "text": "the store is Main", "verify": "sql"}]
    replies: list[dict[str, Any]] = [_recap_reply(c1, assumptions=a1)]
    for _ in range(8):
        replies.append(_sql_reply("SELECT store, qty FROM t_store WHERE store = 'Main'"))
        replies.append(_recap_reply(c1, assumptions=a1, revise=True))
    model = _ScriptedModel(replies)
    _res, trace = _run(model, sdb, "How many units for the Main store?")
    assert recap_mod.MAX_RECAP_REVISIONS == 3
    assert trace["recon"]["revisions"] == recap_mod.MAX_RECAP_REVISIONS
    assert len(trace["recap"]["recap_history"]) == recap_mod.MAX_RECAP_REVISIONS
    assert [h["version"] for h in trace["recap"]["recap_history"]] == [1, 2, 3]


# --- flag off: byte-identical prompts / no recon keys -----------------------------


def test_flag_off_is_byte_identical(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "c.db.sheets.db")
    assert dl.doc_hard_recap_enabled() is False
    assert dl.loop_tool_names(recap=False) == dl.loop_tool_names()
    assert dl.loop_system(recap=False) == dl.loop_system()
    assert dl.loop_schema(recap=False) == dl.loop_schema()

    model = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_INV], calls=1)
    res, trace = asyncio.run(
        dl.cascade(
            "How many Widgets are in stock?",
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
    assert "recon" not in trace and "recap" not in trace
    assert model.calls[0]["system"] == dl.loop_system(sheet_sql=True)
    assert "recon" not in model.calls[0]["system"].lower()


# --- recap.py revision helpers (pure) ----------------------------------------------


def test_merge_revision_keeps_met_and_ids() -> None:
    old = recap_mod.Recap(
        contracts=[recap_mod.Contract(id="C1", ask="a", status="met", attempt_calls=[1])],
        assumptions=[recap_mod.Assumption(id="A1", text="x", verified=True)],
        edges=[recap_mod.Edge(id="E1", text="y", fired=True)],
        proofs=[],
        evidence=[recap_mod.Evidence(call_no=1, tool="sql", text="5")],
        resolved={"Widgets": "Widget"},
    )
    new = recap_mod.Recap(
        contracts=[recap_mod.Contract(id="C1", ask="a2"), recap_mod.Contract(id="C2", ask="b")],
        assumptions=[recap_mod.Assumption(id="A1", text="x")],
        edges=[recap_mod.Edge(id="E1", text="y")],
        proofs=[],
    )
    merged = recap_mod.merge_revision(old, new)
    assert [c.id for c in merged.contracts] == ["C1", "C2"]
    assert merged.contracts[0].status == "met" and merged.contracts[0].attempt_calls == [1]
    assert merged.assumptions[0].verified is True
    assert merged.edges[0].fired is True
    assert merged.resolved == {"Widgets": "Widget"}
    assert [e.call_no for e in merged.evidence] == [1]


def test_snapshot_shape() -> None:
    r = recap_mod.Recap(
        contracts=[recap_mod.Contract(id="C1", ask="a", status="blocked", attempt_calls=[2])],
        assumptions=[recap_mod.Assumption(id="A1", text="x", verified=False)],
        edges=[recap_mod.Edge(id="E1", text="y", fired=True)],
        proofs=[],
    )
    snap = recap_mod.snapshot(r, 2, "why")
    assert snap["version"] == 2 and snap["reason"] == "why"
    assert snap["contracts"][0]["status"] == "blocked"
    assert snap["assumptions"][0]["verified"] is False
    assert snap["edges"][0]["fired"] is True


def test_contradiction_and_evidence_helpers() -> None:
    r = recap_mod.Recap(
        contracts=[recap_mod.Contract(id="C1", ask="units for the store")],
        assumptions=[recap_mod.Assumption(id="A1", text="the store is Main")],
        edges=[recap_mod.Edge(id="E1", text="no rows for Main")],
        proofs=[],
    )
    empty = "SQL: SELECT store FROM t_store WHERE store = 'Main'\nrow_count: 0\n(no rows)"
    non_empty = (
        "SQL: SELECT SUM(qty) FROM t_store WHERE store = 'Warehouse B'\nrow_count: 1\n| 42 |"
    )
    assert recap_mod.contradicted_assumption(r, empty) is r.assumptions[0]
    assert recap_mod.contradicted_assumption(r, non_empty) is None
    assert recap_mod.fired_edge(r, empty) is r.edges[0]
    assert recap_mod.adds_open_evidence(r, non_empty) is True
    assert recap_mod.adds_open_evidence(r, empty) is False
