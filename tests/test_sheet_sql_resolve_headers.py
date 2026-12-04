"""Original spreadsheet headers written as double-quoted identifiers resolve to real columns.

Gemini sealed run (sl-008): ``WHERE "Item Status" = 'Reorder'`` was repeated until the loop
stopped; the real column is ``item_status``. Offline: a tiny side DB built by hand.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from voice_agent.rag import sheet_sql

TABLE = "t_inv__inventory"


def _db(tmp_path: Path) -> Path:
    path = tmp_path / "x.sheets.db"
    conn = sqlite3.connect(path)
    sheet_sql._ensure_catalog_schema(conn)
    conn.execute(
        f"CREATE TABLE {TABLE} (item_status TEXT, total_qty INTEGER, reorder_point INTEGER)"
    )
    conn.executemany(
        f"INSERT INTO {TABLE} VALUES (?, ?, ?)",
        [("Reorder", 1, 5), ("OK", 9, 5), ("Reorder", 2, 5), ("OK", 7, 5)],
    )
    conn.execute(
        "INSERT INTO sheet_cards VALUES (?, ?, ?, ?, ?, ?)",
        (TABLE, "inv.xlsx", "Inventory", 4, "{}", "card"),
    )
    for col, header, typ in (
        ("item_status", "Item Status", "TEXT"),
        ("total_qty", "Total Qty", "INTEGER"),
        ("reorder_point", "Reorder Point", "INTEGER"),
    ):
        conn.execute(
            "INSERT INTO sheet_columns VALUES (?, ?, ?, ?, ?, ?)",
            (TABLE, col, header, typ, "[]", None),
        )
    conn.commit()
    conn.close()
    return path


def test_original_header_resolves_to_the_real_column(tmp_path: Path) -> None:
    db = _db(tmp_path)
    res = sheet_sql.run_readonly_sql(
        db, f"SELECT count(*) FROM {TABLE} WHERE \"Item Status\" = 'Reorder'"
    )
    assert res.rows == [(2,)]
    assert "item_status" in res.sql


def test_two_headers_in_one_query_and_case_insensitive(tmp_path: Path) -> None:
    db = _db(tmp_path)
    res = sheet_sql.run_readonly_sql(
        db, f'SELECT count(*) FROM {TABLE} WHERE "total qty" <= "REORDER POINT"'
    )
    assert res.rows == [(2,)]


def test_real_column_and_string_literals_are_untouched(tmp_path: Path) -> None:
    db = _db(tmp_path)
    res = sheet_sql.run_readonly_sql(
        db, f"SELECT count(*) FROM {TABLE} WHERE \"item_status\" = 'Item Status'"
    )
    assert res.rows == [(0,)]  # the single-quoted text is data, not a header


def test_unknown_name_errors_and_lists_the_valid_columns(tmp_path: Path) -> None:
    db = _db(tmp_path)
    with pytest.raises(sqlite3.OperationalError) as exc:
        sheet_sql.run_readonly_sql(db, f'SELECT count(*) FROM {TABLE} WHERE "Bogus" = 1')
    msg = str(exc.value)
    assert "no such column" in msg
    assert "item_status" in msg
    assert "total_qty" in msg


def test_no_catalog_means_no_rewrite_and_plain_error(tmp_path: Path) -> None:
    path = tmp_path / "plain.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (a INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(sqlite3.OperationalError):
        sheet_sql.run_readonly_sql(path, 'SELECT "Total Qty" FROM t')
