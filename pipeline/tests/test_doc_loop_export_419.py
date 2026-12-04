"""Offline tests for ticket 419: loop export tool, publish_table, gate, and judge."""

from __future__ import annotations

import asyncio
import csv
import importlib.util
import json
import re
import socket
import sqlite3
import sys
import types
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import agent_server as agent_server_mod
from voice_pipeline import doc_loop as dl
from voice_pipeline import outbox, sql_author
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
REPO_ROOT = Path(__file__).resolve().parents[2]
FILE_CC = "cycle_count.xlsx"
TABLE_CC = "t_cycle_count__sheet1"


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
                raise AssertionError("no network sockets in 419 offline tests")
            super().__init__(family, type, proto, fileno)

    monkeypatch.setattr(socket, "socket", _NoNetSocket)


@pytest.fixture(autouse=True)
def _clean_export_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DOC_EXPORT",
        "DOC_OUTBOX",
        "OUTBOX_DIR",
        "DOC_LOOP",
        "DOC_LOOP_FORCE",
        "DOC_SHEET_SQL",
        sql_author.SQL_AUTHOR_ENV,
    ):
        monkeypatch.delenv(var, raising=False)


def _load_script(name: str, rel_path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _build_cycle_count_db(
    sheets_db: Path,
    *,
    n_rows: int = 6,
    table_name: str = TABLE_CC,
) -> str:
    rows = [(f"SKU-{i:02d}", f"Item {i:02d}", i * 10, None, None) for i in range(1, n_rows + 1)]
    cols = [
        {
            "column": "sku",
            "original_header": "SKU",
            "sqltype": "TEXT",
            "sample_values": [r[0] for r in rows[:5]],
            "distinct_values": None,
        },
        {
            "column": "item_name",
            "original_header": "Item Name",
            "sqltype": "TEXT",
            "sample_values": [r[1] for r in rows[:5]],
            "distinct_values": None,
        },
        {
            "column": "system_qty",
            "original_header": "System Qty",
            "sqltype": "INTEGER",
            "sample_values": [r[2] for r in rows[:5]],
            "distinct_values": None,
        },
        {
            "column": "counted_qty",
            "original_header": "Counted Qty",
            "sqltype": "TEXT",
            "sample_values": [],
            "distinct_values": None,
        },
        {
            "column": "notes",
            "original_header": "Notes",
            "sqltype": "TEXT",
            "sample_values": [],
            "distinct_values": None,
        },
    ]
    card_json = json.dumps(
        {
            "table_name": table_name,
            "file": FILE_CC,
            "sheet": "Sheet1",
            "row_count": len(rows),
            "columns": cols,
        }
    )
    card_text = (
        f"Table: {table_name} (file: {FILE_CC}, sheet: Sheet1, rows: {len(rows)})\n"
        "Columns:\n"
        "  - sku ('SKU', TEXT): samples=['SKU-01', 'SKU-02']\n"
        "  - item_name ('Item Name', TEXT): samples=['Item 01', 'Item 02']\n"
        "  - system_qty ('System Qty', INTEGER): samples=[10, 20]\n"
        "  - counted_qty ('Counted Qty', TEXT): samples=[]\n"
        "  - notes ('Notes', TEXT): samples=[]"
    )
    conn = sqlite3.connect(str(sheets_db))
    try:
        conn.execute(
            f"CREATE TABLE {table_name} ("
            "sku TEXT, item_name TEXT, system_qty INTEGER, counted_qty TEXT, notes TEXT)"
        )
        conn.executemany(f"INSERT INTO {table_name} VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sheet_cards ("
            "table_name TEXT PRIMARY KEY, rel_key TEXT NOT NULL, sheet_name TEXT NOT NULL, "
            "row_count INTEGER NOT NULL, card_json TEXT NOT NULL, card_text TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sheet_columns ("
            '"table" TEXT NOT NULL, "column" TEXT NOT NULL, original_header TEXT NOT NULL, '
            "sqltype TEXT NOT NULL, sample_values TEXT NOT NULL, distinct_values TEXT, "
            'PRIMARY KEY ("table", "column"))'
        )
        conn.execute(
            "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
            (table_name, FILE_CC, "Sheet1", len(rows), card_json, card_text),
        )
        for c in cols:
            conn.execute(
                "INSERT INTO sheet_columns VALUES (?, ?, ?, ?, ?, ?)",
                (
                    table_name,
                    c["column"],
                    c["original_header"],
                    c["sqltype"],
                    json.dumps(c["sample_values"]),
                    None,
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return table_name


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
        return [{"source": FILE_CC, "id": f"{FILE_CC}#0", "text": "Daily cycle count sheet."}]

    async def _search(_q: str) -> list[str]:
        return [FILE_CC]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    return _ctx, _search, _read


# --- 1. Outbox.publish_table ----------------------------------------------------------------


def test_publish_table_csv_bom_formulas_nulls_quoting_and_html_index(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    item = box.publish_table(
        'Cycle <script>alert("t")</script> Sheet',
        ["sku", "formula", "quoted_text", "empty_col", "col_<script>"],
        [
            ["SKU-1", "=1+1", 'a, "b"\nc', None, "<script>alert(1)</script>"],
            ["SKU-2", "+2+2", "-1+1", None, "@SUM(A1)"],
            ["SKU-3", -5, "plain", None, "ok"],
        ],
        note='Note <script>alert("n")</script>',
    )

    assert item.md_path is None
    assert item.csv_path is not None
    assert item.csv_path.is_file()
    assert item.html_path.is_file()
    assert item.csv_path.parent == tmp_path.resolve()
    assert item.html_path.parent == tmp_path.resolve()
    assert not (tmp_path / f"{item.name}.md").exists()

    raw_bytes = item.csv_path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")

    with item.csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        parsed = list(csv.reader(fh))

    assert parsed[0] == ["sku", "formula", "quoted_text", "empty_col", "col_<script>"]
    assert parsed[1] == ["SKU-1", "'=1+1", 'a, "b"\nc', "", "<script>alert(1)</script>"]
    assert parsed[2] == ["SKU-2", "'+2+2", "'-1+1", "", "'@SUM(A1)"]
    assert parsed[3] == ["SKU-3", "-5", "plain", "", "ok"]

    table_html = item.html_path.read_text(encoding="utf-8")
    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")
    for doc in (table_html, index_html):
        assert "<script>" not in doc
        assert "&lt;script&gt;" in doc
    assert "<table>" in table_html
    assert "<td></td>" in table_html
    assert "None" not in table_html
    assert item.csv_path.name in index_html
    assert item.html_path.name in index_html


def test_publish_table_traversal_stays_inside_outbox_root(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    item = box.publish_table("../../../etc/passwd", ["a"], [["x"]])
    assert item.csv_path is not None
    assert item.csv_path.resolve().parent == tmp_path.resolve()
    assert item.html_path.resolve().parent == tmp_path.resolve()
    assert re.match(r"^\d{8}-\d{6}-[a-z0-9-]+$", item.name)
    assert ".." not in item.name
    assert "/" not in item.name


def test_publish_table_and_publish_share_index_and_trim(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path, max_items=2)
    ans = box.publish("First answer", "First headline.", "First body.")
    tbl1 = box.publish_table("Second table", ["col"], [[1]])
    tbl2 = box.publish_table("Third table", ["col"], [[2]])

    assert not ans.md_path.exists()  # type: ignore[union-attr]
    assert not ans.html_path.exists()
    assert tbl1.csv_path is not None and tbl1.csv_path.is_file()
    assert tbl2.csv_path is not None and tbl2.csv_path.is_file()
    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "First answer" not in index_html
    assert index_html.index("Third table") < index_html.index("Second table")


# --- 2. export tool with a fake model -------------------------------------------------------


def test_export_tool_6_row_table_exact_format_and_empty_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_EXPORT_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_cycle_count_db(sdb, n_rows=6)
    box = outbox.Outbox(tmp_path / "outbox")
    export_fn = dl.make_export_tool(sdb, box)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_CC], calls=1)

    model = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {
                    "name": "export",
                    "args": {
                        "query": (
                            f"SELECT sku, system_qty, counted_qty, notes FROM {tname} ORDER BY sku"
                        ),
                        "title": "Cycle Count",
                        "note": "Physical count pending",
                    },
                },
            },
            {
                "status": "answer",
                "answer": "I exported 6 rows; counted_qty and notes are empty.",
                "quotes": [],
                "calc": None,
            },
        ]
    )

    res, trace = asyncio.run(
        dl.cascade(
            "Fill out the cycle count sheet and give me the completed sheet",
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_CC],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            export=export_fn,
        )
    )

    assert res.status == "accepted", res.rejected
    assert trace["stop_reason"] == "verified"
    expected_prefix = (
        'Exported 6 rows x 4 columns as "Cycle Count" (csv and html). '
        "Empty columns: counted_qty, notes. "
        "First rows: "
        "sku=SKU-01, system_qty=10, counted_qty=NULL, notes=NULL; "
        "sku=SKU-02, system_qty=20, counted_qty=NULL, notes=NULL; "
        "sku=SKU-03, system_qty=30, counted_qty=NULL, notes=NULL"
    )
    assert f"Tool result (export):\n{expected_prefix}\n" in model.calls[1]["content"]
    assert len(trace["export_files"]) == 2
    csv_name = next(f for f in trace["export_files"] if f.endswith(".csv"))
    assert (tmp_path / "outbox" / csv_name).is_file()


def test_export_tool_caps_at_2000_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(dl.DOC_EXPORT_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_cycle_count_db(sdb, n_rows=2050)
    box = outbox.Outbox(tmp_path / "outbox")
    export_fn = dl.make_export_tool(sdb, box)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_CC], calls=1)

    model = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {
                    "name": "export",
                    "args": {"query": f"SELECT * FROM {tname}", "title": "Full Sheet"},
                },
            },
            {
                "status": "answer",
                "answer": "I exported 2000 rows (capped from 2050).",
                "quotes": [],
                "calc": None,
            },
        ]
    )

    res, trace = asyncio.run(
        dl.cascade(
            "Export the cycle count sheet",
            step0,
            context=ctx,
            request=model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_CC],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            export=export_fn,
        )
    )

    assert res.status == "accepted", res.rejected
    tool_msg = model.calls[1]["content"]
    assert "Exported 2000 rows x 5 columns" in tool_msg
    assert "capped at 2000 of 2050 rows" in tool_msg

    csv_name = next(f for f in trace["export_files"] if f.endswith(".csv"))
    with (tmp_path / "outbox" / csv_name).open("r", encoding="utf-8-sig", newline="") as fh:
        csv_rows = list(csv.reader(fh))
    assert len(csv_rows) == 2001  # header + 2000 rows


@pytest.mark.parametrize(
    "bad_query",
    [
        f"DELETE FROM {TABLE_CC}",
        f"SELECT * FROM {TABLE_CC}; SELECT 1",
        f"SELECT nonexistent_col FROM {TABLE_CC}",
        "SELECT 1",
    ],
)
def test_export_tool_bad_queries_match_sql_errors_and_write_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_query: str
) -> None:
    monkeypatch.setenv(dl.DOC_EXPORT_ENV, "1")
    monkeypatch.setenv(dl.DOC_SHEET_SQL_ENV, "1")
    monkeypatch.setenv("DOC_LOOP_FORCE", "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_cycle_count_db(sdb, n_rows=6)
    out_dir = tmp_path / "outbox"
    box = outbox.Outbox(out_dir)
    export_fn = dl.make_export_tool(sdb, box)
    sql_fn, cards = dl.make_sql_tool(sdb)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_CC], calls=1)

    sql_model = _ScriptedModel(
        [
            {"status": "tool", "tool": {"name": "sql", "args": {"query": bad_query}}},
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
        ]
    )
    asyncio.run(
        dl.cascade(
            "Export the sheet",
            step0,
            context=ctx,
            request=sql_model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_CC],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sql=sql_fn,
            sheet_cards=cards,
        )
    )

    export_model = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {"name": "export", "args": {"query": bad_query, "title": "Bad"}},
            },
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
        ]
    )
    asyncio.run(
        dl.cascade(
            "Export the sheet",
            step0,
            context=ctx,
            request=export_model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_CC],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sheet_cards=cards,
            export=export_fn,
        )
    )

    sql_err = sql_model.calls[1]["content"].split("Tool result (sql):\n", 1)[1]
    exp_err = export_model.calls[1]["content"].split("Tool result (export):\n", 1)[1]
    assert exp_err == sql_err
    assert "SQL error:" in exp_err
    assert not out_dir.exists()


# --- 3. Loop end-to-end verification --------------------------------------------------------


def test_loop_export_40_rows_verified_and_mismatched_count_not_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(dl.DOC_EXPORT_ENV, "1")
    sdb = tmp_path / "corpus.db.sheets.db"
    tname = _build_cycle_count_db(sdb, n_rows=40)
    box = outbox.Outbox(tmp_path / "outbox")
    export_fn = dl.make_export_tool(sdb, box)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_CC], calls=1)

    good_model = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {
                    "name": "export",
                    "args": {"query": f"SELECT * FROM {tname}", "title": "7-Eleven Cycle Count"},
                },
            },
            {
                "status": "answer",
                "answer": (
                    "I exported 40 rows; counted quantity and notes are empty "
                    "because they need a physical count."
                ),
                "quotes": [],
                "calc": None,
            },
        ]
    )
    res, trace = asyncio.run(
        dl.cascade(
            "Fill out the 7-Eleven daily cycle count sheet and give me the completed sheet",
            step0,
            context=ctx,
            request=good_model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_CC],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            export=export_fn,
        )
    )
    assert res.status == "accepted", res.rejected
    assert trace["stop_reason"] == "verified"
    assert trace["export_calls"] == 1
    assert len(trace["export_files"]) == 2
    for fname in trace["export_files"]:
        assert (tmp_path / "outbox" / fname).is_file()

    # Answer quoting a different row count (99 instead of 40) is NOT verified, even with a quote.
    bad_model = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {
                    "name": "export",
                    "args": {"query": f"SELECT * FROM {tname}", "title": "7-Eleven Cycle Count"},
                },
            },
            {
                "status": "answer",
                "answer": "I exported 99 rows; counted quantity and notes are empty.",
                "quotes": [{"file": FILE_CC, "quote": "Empty columns: counted_qty, notes"}],
                "calc": None,
            },
            {
                "status": "answer",
                "answer": "I exported 99 rows; counted quantity and notes are empty.",
                "quotes": [{"file": FILE_CC, "quote": "Empty columns: counted_qty, notes"}],
                "calc": None,
            },
        ]
    )
    res_bad, trace_bad = asyncio.run(
        dl.cascade(
            "Fill out the 7-Eleven daily cycle count sheet and give me the completed sheet",
            step0,
            context=ctx,
            request=bad_model,
            search_files=search,
            read_segments=read,
            file_names=[FILE_CC],
            now=NOW,
            budget_s=20.0,
            elapsed_s=0.0,
            sheets_db=sdb,
            export=export_fn,
        )
    )
    assert res_bad is step0
    assert res_bad.status == "none"
    assert trace_bad["stop_reason"] == "unverified_answer"


# --- 4. Flag off or flag on without closure: byte-identical ---------------------------------


def test_flag_off_and_flag_on_without_closure_are_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sdb = tmp_path / "corpus.db.sheets.db"
    _build_cycle_count_db(sdb, n_rows=6)
    ctx, search, read = _dummy_tools()
    step0 = DocResult("none", sources=[FILE_CC], calls=1)

    for flag_val in (None, "1"):
        if flag_val is None:
            monkeypatch.delenv(dl.DOC_EXPORT_ENV, raising=False)
            assert dl.doc_export_enabled() is False
        else:
            monkeypatch.setenv(dl.DOC_EXPORT_ENV, flag_val)
            assert dl.doc_export_enabled() is True

        monkeypatch.setenv("DOC_LOOP_FORCE", "1")
        assert dl.LOOP_TOOL_NAMES == ("search_files", "read_segments", "calc")
        assert dl.loop_tool_names() == dl.LOOP_TOOL_NAMES
        assert dl.loop_system() == dl.LOOP_SYSTEM
        assert dl.loop_schema() == dl.LOOP_SCHEMA
        assert (
            dl.parse_loop_reply({"tool": {"name": "export", "args": {"query": "SELECT * FROM t"}}})
            is None
        )

        model = _ScriptedModel([{"status": "none", "answer": ""}, {"status": "none", "answer": ""}])
        res, trace = asyncio.run(
            dl.cascade(
                "Compare the cycle count sheet and another file",
                step0,
                context=ctx,
                request=model,
                search_files=search,
                read_segments=read,
                file_names=[FILE_CC],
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
        assert "export" not in model.calls[0]["system"]


# --- 5. ci_gate plumbing, agent_server wiring, and qwen_rubric_judge ------------------------


def test_ci_gate_export_flag_plumbing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cg = _load_script("ci_gate_419", "scripts/ci_gate.py")

    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    db_path = tmp_path / "corpus.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE files (rel_key TEXT PRIMARY KEY, status TEXT)")
    conn.execute("INSERT INTO files VALUES (?, 'ok')", (FILE_CC,))
    conn.execute("CREATE TABLE file_cards (rel_key TEXT PRIMARY KEY, card_text TEXT)")
    conn.execute(
        "INSERT INTO file_cards VALUES (?, ?)",
        (FILE_CC, json.dumps({"title": "Cycle Count", "kind": "spreadsheet"})),
    )
    conn.commit()
    conn.close()

    tname = _build_cycle_count_db(tmp_path / "corpus.db.sheets.db", n_rows=6)

    class _FakeDbIndex:
        def __init__(self, _db: Path, raw_root: Path | None = None) -> None:
            self.raw_root = raw_root
            self._conn = None

        def doc_context(self, _q: str) -> list[dict[str, Any]]:
            return [{"source": FILE_CC, "id": f"{FILE_CC}#0", "text": "Cycle count sheet."}]

        def rank_files(self, _q: str, n_files: int = 3) -> list[tuple[str, float]]:
            return [(FILE_CC, 1.0)][:n_files]

        def file_window_capped(
            self, _rel: str, _q: str, per_file_max_chars: int = 0
        ) -> list[dict[str, Any]]:
            return []

        def close(self) -> None:
            return None

    fake_dbindex_mod = types.ModuleType("voice_agent.rag.dbindex")
    fake_dbindex_mod.DbIndex = _FakeDbIndex  # type: ignore[attr-defined]
    if "voice_agent" not in sys.modules:
        fake_va = types.ModuleType("voice_agent")
        fake_va.__path__ = []  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "voice_agent", fake_va)
    if "voice_agent.rag" not in sys.modules:
        fake_rag = types.ModuleType("voice_agent.rag")
        fake_rag.__path__ = []  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "voice_agent.rag", fake_rag)
    monkeypatch.setitem(sys.modules, "voice_agent.rag.dbindex", fake_dbindex_mod)

    class _FakeRelay:
        def __init__(self, replies: list[dict[str, Any]]) -> None:
            self._replies = list(replies)

        def post(self, _payload: dict[str, Any]) -> dict[str, Any]:
            reply = self._replies.pop(0) if self._replies else {"status": "none", "answer": ""}
            return {
                "choices": [{"message": {"content": json.dumps(reply)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }

    q_path = tmp_path / "questions.jsonl"
    row_obj = {
        "id": "hrd-013",
        "tier": "core",
        "stratum": "sheets",
        "unanswerable": False,
        "question": "Fill out the daily cycle count sheet and give me the completed sheet",
        "gold_answer": "Exported 6 rows",
        "files": [FILE_CC],
        "requires": [],
        "web_fact": None,
        "scoring": {"type": "rubric", "must_do": ["Exports 6 rows"]},
    }
    q_path.write_text(json.dumps(row_obj) + "\n", encoding="utf-8")

    # Flag OFF: row keys unchanged (no export_files).
    out_off = tmp_path / "out_off"
    relay_off = _FakeRelay(
        [
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
            {"status": "none", "answer": ""},
        ]
    )
    cg.run_questions_stage(
        questions_path=q_path,
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_off,
        flags={"DOC_LOOP": "1", "DOC_EXPORT": "0"},
        transport=relay_off,
    )
    rec_off = json.loads(
        (out_off / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert "export_files" not in rec_off
    assert not (out_off / "outbox").exists()

    # Flag ON: row result has export_files and CSV/HTML land under <out_dir>/outbox.
    out_on = tmp_path / "out_on"
    relay_on = _FakeRelay(
        [
            {"status": "none", "answer": ""},
            {
                "status": "tool",
                "tool": {
                    "name": "export",
                    "args": {"query": f"SELECT * FROM {tname}", "title": "Cycle Count"},
                },
            },
            {
                "status": "answer",
                "answer": "I exported 6 rows; counted_qty and notes are empty.",
                "quotes": [],
                "calc": None,
            },
        ]
    )
    cg.run_questions_stage(
        questions_path=q_path,
        db_path=db_path,
        corpus_dir=corpus_dir,
        out_dir=out_on,
        flags={"DOC_LOOP": "1", "DOC_EXPORT": "1"},
        transport=relay_on,
    )
    rec_on = json.loads(
        (out_on / "questions_run.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert set(rec_on.keys()) == set(rec_off.keys()) | {"export_files"}
    assert rec_on["status"] == "accepted"
    assert len(rec_on["export_files"]) == 2
    for fname in rec_on["export_files"]:
        assert (out_on / "outbox" / fname).is_file()


def test_agent_server_wires_export_tool_and_pointer_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "outbox"
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)
    monkeypatch.setenv("DOC_LOOP", "1")
    monkeypatch.setenv("DOC_OUTBOX", "1")
    monkeypatch.setenv("DOC_EXPORT", "1")
    monkeypatch.setenv("OUTBOX_DIR", str(out_dir))

    corpus_db = tmp_path / "corpus.db"
    corpus_db.write_bytes(b"")
    tname = _build_cycle_count_db(tmp_path / "corpus.db.sheets.db", n_rows=6)

    async def fake_read_documents(*_a: Any, **_kw: Any) -> DocResult:
        return DocResult("none", sources=[FILE_CC], calls=1)

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    model = _ScriptedModel(
        [
            {
                "status": "tool",
                "tool": {
                    "name": "export",
                    "args": {"query": f"SELECT * FROM {tname}", "title": "Cycle Count"},
                },
            },
            {
                "status": "answer",
                "answer": "I exported 6 rows; counted_qty and notes are empty.",
                "quotes": [],
                "calc": None,
            },
        ]
    )

    async def fake_call_tool(name: str, _args: dict[str, Any]) -> Any:
        if name == "doc_context":
            return [{"source": FILE_CC, "id": f"{FILE_CC}#0", "text": "Summary"}]
        return []

    server = agent_server_mod.AgentServer(
        object(), [], tmp_path / "srv.jsonl", doc_json_request=model, docs_db=corpus_db
    )
    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    agent_server_mod.doc_route.set_cached_files(server, [FILE_CC])

    res = asyncio.run(
        server._ask_docs("Fill out the cycle count sheet and give me the completed sheet", "", NOW)
    )
    assert res.status == "accepted", res.rejected
    assert outbox.POINTER_LINE in (res.spoken or "")
    assert "6 rows" in (res.spoken or "")
    assert len(list(out_dir.glob("*.csv"))) == 1
    assert len([p for p in out_dir.glob("*.html") if p.name != "index.html"]) == 1
    assert list(out_dir.glob("*.md")) == []


def test_qwen_rubric_judge_appends_attached_csv_first_60_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qrj = _load_script("qwen_rubric_judge_419", "scripts/qwen_rubric_judge.py")

    run_dir = tmp_path / "run"
    gold_dir = tmp_path / "gold"
    (run_dir / "outbox").mkdir(parents=True)
    gold_dir.mkdir(parents=True)

    csv_name = "20261205-120000-cycle-count.csv"
    csv_lines = ["sku,system_qty,counted_qty"] + [f"SKU-{i:02d},{i * 10}," for i in range(1, 70)]
    (run_dir / "outbox" / csv_name).write_bytes(
        b"\xef\xbb\xbf" + "\n".join(csv_lines).encode("utf-8")
    )

    (gold_dir / "questions.jsonl").write_text(
        json.dumps(
            {
                "id": "hrd-013",
                "question": "Give me the completed cycle count sheet",
                "scoring": {"type": "rubric", "must_do": ["Includes SKU-01"]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "questions_run.jsonl").write_text(
        json.dumps(
            {
                "id": "hrd-013",
                "spoken": "I exported 69 rows.",
                "analysis_sections": [],
                "export_files": [csv_name, "20261205-120000-cycle-count.html"],
                "status": "accepted",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    seen_users: list[str] = []

    def fake_call(user: str) -> dict[str, Any]:
        seen_users.append(user)
        return {"items": [{"n": 1, "met": True, "quote": "SKU-01"}]}

    monkeypatch.setattr(qrj, "_call", fake_call)
    out_json = tmp_path / "judge_out.json"
    rc = qrj.main(["qwen_rubric_judge.py", str(out_json), f"{run_dir}:{gold_dir}"])
    assert rc == 0
    assert len(seen_users) == 2
    assert "ATTACHED FILE (csv):" in seen_users[1]
    assert "SKU-01,10," in seen_users[1]
    assert "SKU-59,590," in seen_users[1]
    assert "SKU-60,600," not in seen_users[1]
    assert "\ufeff" not in seen_users[1]
