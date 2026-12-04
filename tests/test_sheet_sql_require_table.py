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


@pytest.mark.parametrize(
    "query",
    [
        "SELECT '7-Eleven' AS store, 2727742.23 AS v FROM t_dash WHERE k = 'x'"
        " UNION ALL SELECT 'Mighty Mart', 3681388.25 FROM t_dash2 WHERE k = 'x'",
        "SELECT 100236 AS units FROM t",
        "SELECT sum(x) + 1234567 FROM t",
    ],
)
def test_figures_copied_into_a_select_list_are_rejected(query: str) -> None:
    with pytest.raises(sheet_sql.SqlValidationError, match="copied into the query"):
        sheet_sql.require_table_read(query)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT count(*) FROM t WHERE unit_price_php = 33.36",
        "SELECT sku FROM t WHERE barcode = 4800010012345 AND x > 1000.50",
        "SELECT round(sum(v) * 1.0 / count(*), 2) FROM t",
        "SELECT name, price FROM t ORDER BY price DESC LIMIT 5",
        "SELECT (SELECT max(p) FROM t) - 0.25 AS d FROM u",
    ],
)
def test_thresholds_keys_and_small_factors_are_fine(query: str) -> None:
    sheet_sql.require_table_read(query)
