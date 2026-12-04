"""Offline unit and integration tests for ticket 407c bounded analysis mode."""

from __future__ import annotations

import asyncio
import csv
import importlib.util
import json
import socket
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from voice_pipeline import doc_analyze  # noqa: E402

from voice_agent.rag import sheet_sql  # noqa: E402

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))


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
                raise AssertionError("no network sockets in 407c offline tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


def _vp_or_skip() -> Any:
    return pytest.importorskip(
        "voice_pipeline.doc_reader",
        exc_type=ImportError,
        reason="voice_pipeline.doc_reader requires the pipeline venv (ticket 379)",
    )


def _write_csv_grid(path: Path, headers: list[str], rows: list[list[Any]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        writer.writerows(rows)
    return path


def _build_two_store_db(tmp_path: Path) -> Path:
    headers = ["SKU", "Product Name", "Category", "Unit Price", "Qty", "Reorder Level"]
    rows_a = [
        ["A-1", "Widget A", "Drinks", 10.0, 5, 2],
        ["A-2", "Widget B", "Snacks", 20.0, 0, 3],
        ["A-3", "Widget C", "Drinks", 15.0, 2, 2],
        ["A-4", "Widget D", "Snacks", 8.0, 10, 4],
        ["A-5", "Widget E", "Drinks", 12.0, 6, 2],
        ["A-6", "Widget F", "Groceries", 5.0, 1, 3],
    ]
    rows_b = [
        ["B-1", "Widget A", "Drinks", 9.0, 4, 2],
        ["B-2", "Widget B", "Snacks", 22.0, 3, 2],
        ["B-3", "Widget C", "Drinks", 14.0, 8, 2],
        ["B-4", "Widget D", "Snacks", 9.5, 7, 2],
        ["B-5", "Widget G", "Groceries", 11.0, 5, 2],
    ]
    csv_a = _write_csv_grid(tmp_path / "store_a.csv", headers, rows_a)
    csv_b = _write_csv_grid(tmp_path / "store_b.csv", headers, rows_b)
    sdb = tmp_path / "corpus.db.sheets.db"
    sheet_sql.ingest_spreadsheet_file(sdb, csv_a, "store_a.csv")
    sheet_sql.ingest_spreadsheet_file(sdb, csv_b, "store_b.csv")
    return sdb


class _SpyRequest:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, system: str, content: str, schema: Any = None, **kw: Any) -> str:
        self.calls.append({"system": system, "content": content, "schema": schema, **kw})
        return self.reply


def test_is_open_ended_cue_fires_and_stays_conservative() -> None:
    open_asks = [
        "Compare the two stores and tell me what to reorder first",
        "Which store should I shop at?",
        "Which courses can I least afford to fail?",
        "Show me the first week day by day",
        "Walk me through the onboarding process step by step",
        "Rank the product categories by total stock value",
        "Assess whether a graduate is prepared and recommend next steps",
        "What is the population of Poland and what is its GDP in 2026?",
        "How many items are expired? Which ones need reordering?",
        "Give a breakdown by category across both stores",
        "For each store, list total units and average price",
    ]
    for q in open_asks:
        assert doc_analyze.is_open_ended(q) is True, f"expected open-ended: {q!r}"

    single_fact_asks = [
        "",
        "   ",
        "What is the lodging per diem in New York City?",
        "What is the population of Poland in 2026?",
        "How many SKUs are out of stock?",
        "What is the total stock value across all items?",
        "What are the height and weight of Alice?",
        "In the 2024 report, what were revenue and profit?",
        "The Pakistani actress Hina Altaf: what was her country's mortality rate in 2022?",
        "What is the health plan deductible?",
        "Which city has the highest lodging rate?",
    ]
    for q in single_fact_asks:
        assert doc_analyze.is_open_ended(q) is False, f"expected single-fact: {q!r}"


def test_analyze_side_db_bounded_aggregates_and_scoping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sdb = _build_two_store_db(tmp_path)
    executed_sql: list[str] = []
    real_run = sheet_sql.run_readonly_sql

    def _spy_sql(db_path: Path | str, sql: str, **kwargs: Any) -> Any:
        executed_sql.append(sql)
        return real_run(db_path, sql, **kwargs)

    monkeypatch.setattr(sheet_sql, "run_readonly_sql", _spy_sql)

    # Unscoped comparison: runs BOTH tables + cross-table join, labels each, <= 6 steps.
    res = doc_analyze.analyze(
        "Compare the two stores and tell me which is cheaper and what to reorder",
        sheets_db=sdb,
        file_cards=None,
        file_context=None,
        diagram_edges=None,
        now=NOW,
    )
    assert res.caveats == []
    assert 1 <= len(executed_sql) <= doc_analyze.MAX_STEPS
    assert all("select *" not in sql.lower() for sql in executed_sql)
    assert len(res.headline.split()) <= doc_analyze.HEADLINE_MAX_WORDS
    # 4 shared products (Widget A..D); store_a cheaper on 2 (B, D), store_b cheaper on 2 (A, C).
    assert "4" in res.headline
    assert "store a" in res.headline.lower()
    assert "store b" in res.headline.lower()
    assert len(res.sections) >= 3
    assert any(c["file"] == "store_a.csv" for c in res.citations)
    assert any(c["file"] == "store_b.csv" for c in res.citations)

    # Scoped ask naming only store_a: queries ONLY store_a.
    executed_sql.clear()
    res_scoped = doc_analyze.analyze(
        "Assess store a inventory and recommend what to reorder first",
        sheets_db=sdb,
        file_cards=None,
        file_context=None,
        diagram_edges=None,
        now=NOW,
    )
    assert 1 <= len(executed_sql) <= doc_analyze.MAX_STEPS
    assert all("store_b" not in sql.lower() for sql in executed_sql)
    assert len(res_scoped.headline.split()) <= doc_analyze.HEADLINE_MAX_WORDS
    # store_a has 6 rows, total qty = 24, reorder count = 3 (A-2, A-3, A-6).
    assert "6" in res_scoped.headline
    assert "24" in res_scoped.headline
    assert all(c["file"] == "store_a.csv" for c in res_scoped.citations)


def test_analyze_diagram_edges_and_cross_file_join() -> None:
    edges = [
        "MT 111 -> CS 101",
        "CS 101 -> AI 203",
        "AI 203 -> AI 301",
        "AI 301 -> AI 305",
        "AI 203 -> DS 202",
    ]
    res = doc_analyze.analyze(
        "Which courses can I least afford to fail and what is the longest chain?",
        sheets_db=None,
        file_cards={"curriculum.pdf": {"rel_key": "curriculum.pdf", "top_entities": []}},
        file_context=None,
        diagram_edges=edges,
        now=NOW,
    )
    assert res.caveats == []
    assert len(res.headline.split()) <= doc_analyze.HEADLINE_MAX_WORDS
    assert "6" in res.headline  # 6 nodes
    assert "5" in res.headline  # 5 edges / 5-step chain
    assert "MT 111" in res.headline
    assert any(c["file"] == "curriculum.pdf" and "->" in c["quote"] for c in res.citations)

    # Cross-file join on shared entity key across passages.
    passages = [
        {
            "source": "po_log.md",
            "text": (
                "PO-5105 | Milo 3in1 | delivery 2026-12-10\n"
                "PO-5106 | Widget X | delivery 2026-12-01"
            ),
        },
        {
            "source": "stock.md",
            "text": "Milo 3in1 | qty 5 | expiry 2026-12-08\nWidget Z | qty 12 | expiry 2027-01-01",
        },
    ]
    res_join = doc_analyze.analyze(
        "Compare PO log and stock files to see where they overlap",
        sheets_db=None,
        file_cards=None,
        file_context=passages,
        diagram_edges=None,
        now=NOW,
    )
    assert res_join.caveats == []
    assert len(res_join.headline.split()) <= doc_analyze.HEADLINE_MAX_WORDS
    assert "Milo 3in1" in res_join.headline
    assert {c["file"] for c in res_join.citations} >= {"po_log.md", "stock.md"}


def test_analyze_failing_step_lands_in_caveats_and_stays_grounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sdb = _build_two_store_db(tmp_path)
    real_run = sheet_sql.run_readonly_sql
    call_idx = 0

    def _flaky_sql(db_path: Path | str, sql: str, **kwargs: Any) -> Any:
        nonlocal call_idx
        call_idx += 1
        if call_idx >= 2:
            raise RuntimeError("simulated query failure")
        return real_run(db_path, sql, **kwargs)

    monkeypatch.setattr(sheet_sql, "run_readonly_sql", _flaky_sql)

    res = doc_analyze.analyze(
        "Compare store a and store b inventory",
        sheets_db=sdb,
        file_cards=None,
        file_context=None,
        diagram_edges=None,
        now=NOW,
    )
    assert len(res.caveats) >= 1
    assert any("RuntimeError" in c for c in res.caveats)
    assert len(res.headline.split()) <= doc_analyze.HEADLINE_MAX_WORDS
    assert "store a" in res.headline.lower()
    assert "6" in res.headline
    assert "partial:" in res.headline.lower()
    # store_b failed, so none of store_b's uncomputed numbers (5 rows, total qty 27) may appear.
    assert "5 rows" not in res.headline.lower()
    assert "27" not in res.headline

    # All steps fail -> empty headline & sections, explicit caveats.
    monkeypatch.setattr(
        sheet_sql,
        "run_readonly_sql",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("all failed")),
    )
    res_none = doc_analyze.analyze(
        "Compare store a and store b inventory",
        sheets_db=sdb,
        file_cards=None,
        file_context=None,
        diagram_edges=None,
        now=NOW,
    )
    assert res_none.headline == ""
    assert res_none.sections == []
    assert len(res_none.caveats) >= 1


def test_doc_reader_flag_off_unchanged_and_flag_on_analyzes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dr = _vp_or_skip()
    sdb = _build_two_store_db(tmp_path)
    file_name = "notes.md"

    async def context(_q: str) -> list[dict[str, Any]]:
        return [
            {
                "source": file_name,
                "id": f"{file_name}#whole",
                "text": "Store memo: Widget A costs 10.",
            }
        ]

    reply = json.dumps(
        {
            "status": "answer",
            "answer": "Widget A costs 10.",
            "file": file_name,
            "pages": [],
            "quote": "Store memo: Widget A costs 10.",
            "calc": None,
            "web_question": None,
        }
    )

    # Flag OFF: open-ended ask still uses the normal single-pass model call unchanged.
    monkeypatch.delenv("DOC_ANALYZE", raising=False)
    req_off = _SpyRequest(reply)
    res_off = asyncio.run(
        dr.read_documents(
            "Compare the two stores and tell me which is cheaper",
            context=context,
            request=req_off,
            file_names=[file_name],
            now=NOW,
        )
    )
    assert len(req_off.calls) == 1
    assert res_off.status == "accepted"
    assert res_off.calls == 1
    assert not hasattr(res_off, "analysis_sections")

    # Flag ON + single-fact ask: still uses normal single-pass reader.
    monkeypatch.setenv("DOC_ANALYZE", "1")
    req_single = _SpyRequest(reply)
    res_single = asyncio.run(
        dr.read_documents(
            "What is the price of Widget A?",
            context=context,
            request=req_single,
            file_names=[file_name],
            now=NOW,
            sheets_db=sdb,
        )
    )
    assert len(req_single.calls) == 1
    assert res_single.status == "accepted"
    assert not hasattr(res_single, "analysis_sections")

    # Flag ON + open-ended ask + sheets_db: calls analyze(), 0 model calls, carries sections.
    req_on = _SpyRequest(reply)
    res_on = asyncio.run(
        dr.read_documents(
            "Compare the two stores and tell me which is cheaper",
            context=context,
            request=req_on,
            file_names=[file_name, "store_a.csv", "store_b.csv"],
            now=NOW,
            sheets_db=sdb,
        )
    )
    assert len(req_on.calls) == 0
    assert res_on.status == "accepted"
    assert res_on.calls == 0
    assert res_on.spoken is not None
    assert len(res_on.spoken.split()) <= doc_analyze.HEADLINE_MAX_WORDS
    assert "4" in res_on.spoken
    sections = getattr(res_on, "analysis_sections", [])
    assert isinstance(sections, list) and len(sections) >= 3

    # Flag ON + open-ended ask + nothing computable -> status "none".
    req_empty = _SpyRequest(reply)
    res_none = asyncio.run(
        dr.read_documents(
            "Compare the two stores and recommend what to buy",
            context=context,
            request=req_empty,
            file_names=[file_name],
            now=NOW,
        )
    )
    assert len(req_empty.calls) == 0
    assert res_none.status == "none"


def test_ci_gate_doc_analyze_flag_reachable(tmp_path: Path) -> None:
    _vp_or_skip()
    spec = importlib.util.spec_from_file_location("ci_gate_407c", REPO / "scripts" / "ci_gate.py")
    assert spec and spec.loader
    cg = importlib.util.module_from_spec(spec)
    sys.modules["ci_gate_407c"] = cg
    spec.loader.exec_module(cg)

    from voice_agent.rag.ingest import ingest

    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    _write_csv_grid(
        corpus_dir / "store_a.csv",
        ["SKU", "Product Name", "Unit Price", "Qty"],
        [
            ["A-1", "Widget A", 10.0, 5],
            ["A-2", "Widget B", 20.0, 2],
            ["A-3", "Widget C", 15.0, 3],
            ["A-4", "Widget D", 8.0, 4],
            ["A-5", "Widget E", 12.0, 6],
        ],
    )
    db_path = tmp_path / "corpus.db"
    ingest(corpus_dir, db_path, workers=0, ocr_run=False)

    golden = tmp_path / "golden"
    golden.mkdir()
    q_path = golden / "questions.jsonl"
    q_path.write_text(
        json.dumps(
            {
                "id": "an-1",
                "tier": "extended",
                "stratum": "analysis",
                "question": "Assess store a inventory and recommend what to review",
                "gold_answer": "5 rows, total qty 20",
                "accepted": [],
                "files": [{"path": "store_a.csv"}],
                "unanswerable": False,
                "needs_369": False,
                "needs_359c": False,
                "scoring": {"type": "rubric", "must_do": ["5 rows", "20"]},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    class _FailIfCalledTransport:
        def post(self, _payload: dict[str, Any]) -> dict[str, Any]:
            raise AssertionError("model transport should not be called under DOC_ANALYZE=1")

    stage = cg.run_questions_stage(
        questions_path=q_path,
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=tmp_path / "out_analyze",
        answerer="qwen",
        tier="extended",
        flags={"DOC_ANALYZE": "1"},
        transport=_FailIfCalledTransport(),
    )
    row = stage["rows"][0]
    assert row["status"] == "accepted"
    assert row["calls"] == 0
    assert "5" in row["spoken"]
    assert "20" in row["spoken"]
