"""A SELECT that never reads a table is rejected (the model must compute, not echo figures)."""

from __future__ import annotations

import pytest

from voice_agent.rag import sheet_sql


@pytest.mark.parametrize(
    "query",
    [
        "SELECT '7-Eleven' AS store, 2727742.23 AS v UNION ALL SELECT 'Mighty Mart', 3681388.25",
        "SELECT 42",
        "select 1 + 2 as total",
        "SELECT 'from the cards' AS note",  # FROM inside a string literal is not a FROM clause
    ],
)
def test_literal_only_select_is_rejected(query: str) -> None:
    with pytest.raises(sheet_sql.SqlValidationError, match="must read from"):
        sheet_sql.require_table_read(query)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT count(*) FROM t_inventory",
        "select sum(x) from t_a join t_b on t_a.k = t_b.k",
        "WITH s AS (SELECT a FROM t) SELECT count(*) FROM s",
        'SELECT "from" FROM t',
    ],
)
def test_table_reading_queries_pass(query: str) -> None:
    sheet_sql.require_table_read(query)
