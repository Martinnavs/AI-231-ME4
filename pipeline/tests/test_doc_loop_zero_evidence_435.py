"""Offline tests for ticket 435: an empty or zero query result is evidence.

A fake model scripts the loop; the agent must accept a correct "none"/"0" answer
when a read-only sql/export result is empty and grounded, append the checked
clause, refuse a typo filter without one diagnostic query, keep false negatives
out (an entity the data does not hold), and stay byte-identical when the flag is
off. Flag ``DOC_ZERO_EVIDENCE`` (default OFF) or the hard-mode RECAP flag turns
the path on.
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
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE_STOCK = "stock.xlsx"
FILE_LOANS = "loans.xlsx"
TABLE_STOCK = "t_stock"
TABLE_LOANS = "t_loans"
QUESTION_STOCK = "What is the value of stock expiring between 2027-01-04 and 2027-01-18?"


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
                raise AssertionError("no network sockets in 435 offline tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DOC_HARD_RECAP",
        "DOC_ZERO_EVIDENCE",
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
    """Two unrelated domains: a stock inventory and library loans."""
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
        stock_cols = [
            _card_col("item_name", "Item Name", "TEXT"),
            _card_col("qty", "Qty", "INTEGER"),
            _card_col("expiry", "Expiry Date", "TEXT"),
            _card_col("category", "Category", "TEXT", ["Hardware", "Tools"]),
        ]
        _add_table(
            conn,
            table=TABLE_STOCK,
            file=FILE_STOCK,
            sheet="Stock",
            cols=stock_cols,
            rows=[
                ("Widget", 5, "2026-05-01", "Hardware"),
                ("Gadget", 3, "2026-06-01", "Hardware"),
                ("Gizmo", 2, "2026-07-01", "Tools"),
            ],
        )
        loans_cols = [
            _card_col("book_title", "Book Title", "TEXT"),
            _card_col("borrower", "Borrower", "TEXT"),
            _card_col("loan_date", "Loan Date", "TEXT"),
            _card_col("return_date", "Return Date", "TEXT"),
        ]
        _add_table(
            conn,
            table=TABLE_LOANS,
            file=FILE_LOANS,
            sheet="Loans",
            cols=loans_cols,
            rows=[
                ("Dune", "Ana", "2026-01-01", "2026-01-15"),
                ("Emma", "Ben", "2026-02-01", "2026-02-20"),
            ],
        )
        for table, cols in (
            (TABLE_STOCK, stock_cols),
            (TABLE_LOANS, loans_cols),
        ):
            for c in cols:
                conn.execute(
                    "INSERT INTO sheet_columns VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        table,
                        c["column"],
                        c["original_header"],
                        c["sqltype"],
                        json.dumps(c["sample_values"]),
                        json.dumps(c["distinct_values"])
                        if c["distinct_values"] is not None
                        else None,
                    ),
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
        return [
            {"source": FILE_STOCK, "id": f"{FILE_STOCK}#0", "text": "Stock summary."},
            {"source": FILE_LOANS, "id": f"{FILE_LOANS}#0", "text": "Loans summary."},
        ]

    async def _search(_q: str) -> list[str]:
        return [FILE_STOCK, FILE_LOANS]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    return _ctx, _search, _read


def _sql_reply(query: str) -> dict[str, Any]:
    return {"status": "tool", "tool": {"name": "sql", "args": {"query": query}}}


def _answer(text: str, met: list[str] | None = None) -> dict[str, Any]:
    reply: dict[str, Any] = {"status": "answer", "answer": text, "quotes": [], "calc": None}
    if met:
        reply["recap"] = {"met": met}
    return reply


def _run(model: _ScriptedModel, sdb: Path, question: str = QUESTION_STOCK, **extra: Any) -> Any:
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_STOCK, FILE_LOANS], calls=1)
    return asyncio.run(
        dl.cascade(
            question,
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_STOCK, FILE_LOANS],
            now=NOW,
            budget_s=30.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            **extra,
        )
    )


def _sql(db: Path, query: str) -> str:
    return dl.run_readonly_sql_text(db, query)


# --- (a) a zero aggregate (SUM over an empty window) ----------------------------


def test_zero_sum_null_is_accepted_with_checked_clause(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    query = (
        f"SELECT SUM(qty) AS total FROM {TABLE_STOCK} "
        "WHERE expiry BETWEEN '2027-01-04' AND '2027-01-18'"
    )
    # the real tool returns row_count: 1 with NULL - exactly the gh-011 shape
    assert "row_count: 1" in _sql(sdb, query)
    assert "NULL" in _sql(sdb, query)
    model = _ScriptedModel(
        [
            _sql_reply(query),
            _answer("No stock expires in that window."),
        ]
    )
    res, trace = _run(model, sdb, zero_evidence=True)
    assert res.status == "accepted", res.rejected
    assert trace["stop_reason"] == "verified"
    spoken = res.spoken or ""
    assert "no stock expires" in spoken.lower()
    assert "I checked t_stock" in spoken
    assert "and found none" in spoken
    assert trace["zero_evidence"]["empty_results"] == 1
    assert trace["zero_evidence"]["accepted_negative"] == 1
    # no positive number was invented
    assert dl._numbers_in(spoken) <= {"0", "2027", "01", "04", "18"}


# --- (b) a zero-row listing query ------------------------------------------------


def test_zero_row_listing_is_accepted(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    query = f"SELECT book_title FROM {TABLE_LOANS} WHERE return_date < loan_date"
    assert "row_count: 0" in _sql(sdb, query)
    model = _ScriptedModel(
        [
            _sql_reply(query),
            _answer("No loan record has a return date earlier than its loan date."),
        ]
    )
    res, trace = _run(
        model,
        sdb,
        question="Which loan record has a return date earlier than its loan date?",
        zero_evidence=True,
    )
    assert res.status == "accepted", res.rejected
    assert "I checked t_loans" in (res.spoken or "")
    assert trace["zero_evidence"]["accepted_negative"] == 1


# --- (c) "none" with no empty-result evidence is still refused --------------------


def test_none_without_empty_evidence_is_not_accepted(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    model = _ScriptedModel([_answer("none"), _answer("none")])
    res, trace = _run(model, sdb, zero_evidence=True)
    assert res.status != "accepted"
    assert trace["stop_reason"] == "unverified_answer"
    assert trace["zero_evidence"]["accepted_negative"] == 0


# --- (d) a typo filter forces ONE diagnostic query, then the corrected query ------


def test_typo_filter_forces_one_diagnostic_then_corrected_answer(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    typo_query = f"SELECT COUNT(*) AS n FROM {TABLE_STOCK} WHERE category = 'Electrnics'"
    corrected = (
        f"SELECT COUNT(*) AS n FROM {TABLE_STOCK} WHERE category = 'Hardware' "
        "AND expiry BETWEEN '2027-01-01' AND '2027-12-31'"
    )
    model = _ScriptedModel(
        [
            _sql_reply(typo_query),
            _answer("No stock items are in that category."),
            _sql_reply(corrected),
            _answer("No stock items expire in 2027."),
        ]
    )
    res, trace = _run(
        model,
        sdb,
        question="How many stock items are in the Electrnics category?",
        zero_evidence=True,
    )
    assert res.status == "accepted", res.rejected
    assert trace["zero_evidence"]["suspect_filters"] == 1
    assert trace["zero_evidence"]["diagnostics"] == 1
    # the diagnostic was injected into the transcript once (it persists in later
    # step contents); the trace counts it exactly once
    prompts = [c["content"] for c in model.calls]
    assert any("does not occur in" in p for p in prompts)


# --- (e) a positive number absent from the evidence is refused -------------------


def test_invented_positive_number_is_rejected(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    query = (
        f"SELECT SUM(qty) AS total FROM {TABLE_STOCK} "
        "WHERE expiry BETWEEN '2027-01-04' AND '2027-01-18'"
    )
    model = _ScriptedModel(
        [
            _sql_reply(query),
            _answer("No stock expires in that window; 5 lots were checked."),
            _answer("No stock expires in that window; 5 lots were checked."),
        ]
    )
    res, trace = _run(model, sdb, zero_evidence=True)
    assert res.status != "accepted"
    assert trace["stop_reason"] == "unverified_answer"


# --- (f) a zero result is not an answer about an entity the data lacks ------------


def test_zero_is_not_accepted_for_an_absent_entity(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    query = f"SELECT COUNT(*) AS n FROM {TABLE_STOCK} WHERE qty > 1000"
    model = _ScriptedModel(
        [
            _sql_reply(query),
            _answer("none"),
            _answer("none"),
        ]
    )
    res, trace = _run(
        model,
        sdb,
        question="How many Blue Widgets are in stock?",
        zero_evidence=True,
    )
    assert res.status != "accepted"
    assert trace["zero_evidence"]["accepted_negative"] == 0


# --- AC2: flag off is byte-identical (no zero path, no trace key) -----------------


def test_flag_off_is_byte_identical(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    assert dl.doc_zero_evidence_enabled() is False
    # the default prompt / tool list / schema never mention the zero path
    assert "zero" not in dl.loop_system().lower()
    assert "zero" not in json.dumps(dl.loop_schema()).lower()
    query = (
        f"SELECT SUM(qty) AS total FROM {TABLE_STOCK} "
        "WHERE expiry BETWEEN '2027-01-04' AND '2027-01-18'"
    )
    model = _ScriptedModel(
        [
            _sql_reply(query),
            _answer("No stock expires in that window."),
            _answer("No stock expires in that window."),
        ]
    )
    res, trace = _run(model, sdb)  # flag off
    assert res.status != "accepted"
    assert "zero_evidence" not in trace

    # an explicit False keeps the trace clean even with the env flag on
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setenv(dl.DOC_ZERO_EVIDENCE_ENV, "1")
        assert dl.doc_zero_evidence_enabled() is True
        model2 = _ScriptedModel(
            [
                _sql_reply(query),
                _answer("No stock expires in that window."),
                _answer("No stock expires in that window."),
            ]
        )
        res2, trace2 = _run(model2, sdb, zero_evidence=False)
    finally:
        monkeypatch.undo()
    assert res2.status != "accepted"
    assert "zero_evidence" not in trace2


# --- AC3: with DOC_HARD_RECAP the contract is met with evidence kind "empty" -----


def test_recap_contract_met_with_empty_evidence_kind(tmp_path: Path) -> None:
    sdb = _build_db(tmp_path / "corpus.db.sheets.db")
    query = (
        f"SELECT SUM(qty) AS total FROM {TABLE_STOCK} "
        "WHERE expiry BETWEEN '2027-01-04' AND '2027-01-18'"
    )
    model = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {
                    "name": "recap",
                    "args": {
                        "contracts": [
                            {
                                "id": "C1",
                                "ask": "stock expiring in the 2027 window",
                                "source": "files",
                                "form": "number",
                            }
                        ],
                        "assumptions": [],
                        "edges": [],
                    },
                },
            },
            _sql_reply(query),
            _answer("No stock expires in that window [1].", met=["C1"]),
        ]
    )
    res, trace = _run(model, sdb, hard_recap=True)
    assert res.status == "accepted", res.rejected
    contract = trace["recap"]["contracts"][0]
    assert contract["status"] == "met"
    assert contract["evidence_kind"] == "empty"
    assert trace["zero_evidence"]["accepted_negative"] == 1


# --- AC5: the gate row carries the additive zero_evidence trace -------------------


def test_ci_gate_zero_evidence_flag_plumbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util
    import sys

    repo_root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("ci_gate_435", repo_root / "scripts/ci_gate.py")
    assert spec is not None and spec.loader is not None
    cg = importlib.util.module_from_spec(spec)
    sys.modules["ci_gate_435"] = cg
    spec.loader.exec_module(cg)

    q_path = tmp_path / "q.jsonl"
    row = {
        "id": "gh-011",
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
    zero_obj = {
        "empty_results": 1,
        "accepted_negative": 1,
        "suspect_filters": 0,
        "diagnostics": 0,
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
            "zero_evidence": zero_obj,
        }

    monkeypatch.delenv("CI_GATE_HARD_MODE", raising=False)
    out_off = tmp_path / "off"
    cg.run_questions_stage(
        questions_path=q_path,
        db_path=None,
        corpus_dir=None,
        out_dir=out_off,
        flags={},
        ask_fn=ask_fn,
    )
    rec_off = json.loads(
        (out_off / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert "zero_evidence" not in rec_off

    out_on = tmp_path / "on"
    cg.run_questions_stage(
        questions_path=q_path,
        db_path=None,
        corpus_dir=None,
        out_dir=out_on,
        flags={"DOC_ZERO_EVIDENCE": "1"},
        ask_fn=ask_fn,
    )
    rec_on = json.loads(
        (out_on / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert rec_on["zero_evidence"] == zero_obj
