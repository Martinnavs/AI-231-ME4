"""Generic, deterministic analytical fact packs over ``sheets.db`` (ticket 416).

Runs only behind ``DOC_ANALYZE_V2`` (default OFF). All detection keys strictly on
inferred column roles and generic header/value stems — never on dataset, file,
sheet, or domain-specific names. Makes zero model calls and opens SQLite read-only.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from voice_pipeline import doc_analyze_v2 as v2


@contextlib.contextmanager
def _ro_conn(db: Path | str | sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    if isinstance(db, sqlite3.Connection):
        yield db
        return
    p = Path(db)
    conn = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only = ON")
        with contextlib.suppress(AttributeError, sqlite3.Error):
            conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        yield conn
    finally:
        conn.close()


def _qsql(
    db: Path | str | sqlite3.Connection,
    sql: str,
    *,
    max_rows: int = 500,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    if not isinstance(db, sqlite3.Connection):
        return v2._run_sql(db, sql, max_rows=max_rows)
    cur = db.execute(sql)
    cols = [str(d[0]) for d in (cur.description or ())]
    rows = cur.fetchmany(max(1, int(max_rows)))
    return cols, [tuple(r) for r in rows]


# ---------------------------------------------------------------------------
# Generic role / stem regexes (domain-free, dataset-free)
# ---------------------------------------------------------------------------

_EXPIRY_DATE_COL_RE = re.compile(
    r"\b(?:expir\w*|valid[\s_]?until|use[\s_]?by|best[\s_]?before|shelf[\s_]?life"
    r"|calibration[\s_]?due|due[\s_]?date|next[\s_]?due|expiry[\s_]?date)\b",
    re.IGNORECASE,
)
_EXPECTED_OR_SCHEDULED_DATE_RE = re.compile(
    r"\b(?:expected|scheduled|planned|promised|target|eta)\b",
    re.IGNORECASE,
)
_ACTUAL_OR_COMPLETION_DATE_RE = re.compile(
    r"\b(?:actual|deliver\w*|receiv\w*|return\w*|complet\w*|paid|close\w*|finish\w*"
    r"|check[\s_]?in|checkin|calibrat\w*|fulfill\w*)\b",
    re.IGNORECASE,
)
_AUDIT_TIMESTAMP_DATE_RE = re.compile(
    r"\b(?:last[\s_]?updated|updated(?:[\s_]?at|[\s_]?on)?|modified(?:[\s_]?at|[\s_]?on)?"
    r"|as[\s_]?of|report[\s_]?date|snapshot|synced|imported|exported)\b",
    re.IGNORECASE,
)
_EARLIER_DATE_STEM_RE = re.compile(
    r"\b(?:start\w*|begin\w*|open(?:ed)?|order(?:ed)?|request\w*|issue[ds]?|borrow\w*"
    r"|loan(?:ed)?|check[\s_]?out|checkout|hire[ds]?|manufactur\w*|prod(?:uction)?"
    r"|batch[\s_]?date|last[\s_]?deliver\w*|receiv\w*|last[\s_]?calibrat\w*"
    r"|admi(?:t|ssion)\w*|enroll\w*|purchas\w*|created)\b",
    re.IGNORECASE,
)
_LATER_DATE_STEM_RE = re.compile(
    r"\b(?:end(?:ed|[\s_]?date)?|finish\w*|close[ds]?|expir\w*|valid[\s_]?until"
    r"|use[\s_]?by|best[\s_]?before|shelf[\s_]?life|due|next[\s_]?due|next[\s_]?calibrat\w*"
    r"|return\w*|check[\s_]?in|checkin|terminat\w*|discharg\w*|actual[\s_]?deliver\w*"
    r"|expected[\s_]?deliver\w*|complet\w*|ship(?:ped)?)\b",
    re.IGNORECASE,
)
_UNIT_COST_COL_RE = re.compile(
    r"\b(?:unit[\s_]?cost|cost[\s_]?per|cogs|wholesale)\b",
    re.IGNORECASE,
)
_LINE_TOTAL_COST_RE = re.compile(
    r"\b(?:total[\s_]?cost|line[\s_]?cost|order[\s_]?cost|est\.?[\s_]?order[\s_]?cost"
    r"|stock[\s_]?value|inventory[\s_]?value|total[\s_]?value|line[\s_]?value"
    r"|line[\s_]?total|book[\s_]?value|amount|subtotal)\b",
    re.IGNORECASE,
)
_CURRENCY_IN_HEADER_RE = re.compile(r"\(\s*([A-Z]{3})(?:[\s,/][^)]*)?\)")
_CURRENCY_SYMBOL_RE = re.compile(r"([€£¥₱$])")
_WINDOW_DAYS_RE = re.compile(
    r"\b(?:within|next|in\s+the\s+next)\s+(\d{1,3})\s+days?\b",
    re.IGNORECASE,
)
_SUBGROUP_RE = re.compile(r"\bsub[\s_-]?(?:category|group|type|class)\b", re.IGNORECASE)
_PRIMARY_GROUP_RE = re.compile(
    r"\b(?:category|department|dept|group|class|type|ward|section|division)\b",
    re.IGNORECASE,
)
_ID_COL_RE = re.compile(
    r"\b(?:po[\s_]?number|po[\s_]?no|order[\s_]?id|order[\s_]?no|order[\s_]?number"
    r"|loan[\s_]?id|leave[\s_]?id|request[\s_]?id|ticket[\s_]?id|asset[\s_]?id"
    r"|lot[\s_]?no|lot[\s_]?number|batch[\s_]?id|sku|code|id)\b",
    re.IGNORECASE,
)
_ACTIVE_FLAG_HEADER_RE = re.compile(
    r"\b(?:is[\s_]?active|active|enabled|in[\s_]?use)\b",
    re.IGNORECASE,
)

# Generic status value sets (lowercase)
_COMPLETED_STATUS_VALUES: frozenset[str] = frozenset(
    {
        "received",
        "delivered",
        "completed",
        "complete",
        "done",
        "closed",
        "returned",
        "paid",
        "fulfilled",
        "calibrated",
        "approved",
        "settled",
        "checked in",
        "passed",
    }
)
_OPEN_STATUS_VALUES: frozenset[str] = frozenset(
    {
        "in transit",
        "in-transit",
        "pending",
        "open",
        "ordered",
        "scheduled",
        "in progress",
        "in-progress",
        "processing",
        "awaiting",
        "checked out",
        "loaned",
        "borrowed",
        "out",
        "overdue",
        "backordered",
        "requested",
        "due",
    }
)
_EXPLICIT_INACTIVE_VALUES: frozenset[str] = frozenset(
    {
        "discontinued",
        "inactive",
        "disabled",
        "archived",
        "retired",
        "obsolete",
        "recalled",
        "decommissioned",
    }
)
_BINARY_FALSE_VALUES: frozenset[str] = frozenset({"no", "n", "false", "0"})

# Policy constants (first-principles, never tuned on any dataset)
DEFAULT_NEAR_WINDOW_DAYS: int = 7
DEFAULT_SOON_WINDOW_DAYS: int = 30
EMPIRICAL_DATE_ORDER_MIN_ROWS: int = 10
EMPIRICAL_DATE_ORDER_MIN_RATIO: float = 0.90
MAX_EXAMPLES_PER_ANOMALY: int = 3


def _col_label(col: v2.ColumnInfo) -> str:
    return f"{col.column.replace('_', ' ')} {col.original_header}".strip()


def _extract_currency(col: v2.ColumnInfo | None) -> str:
    if col is None:
        return ""
    hdr = col.original_header or ""
    m = _CURRENCY_IN_HEADER_RE.search(hdr)
    if m:
        code = m.group(1)
        if code not in {"DAY", "QTY", "SKU", "NUM", "MAX", "MIN", "AVG", "PCT"}:
            return code
    m_sym = _CURRENCY_SYMBOL_RE.search(hdr)
    if m_sym:
        return m_sym.group(1)
    return ""


def _fmt_money(val: float, currency: str) -> str:
    num_s = v2._fmt_num(val)
    if not currency:
        return num_s
    if len(currency) == 1:
        return f"{currency}{num_s}"
    return f"{currency} {num_s}"


def _parse_near_window_days(question: str) -> int:
    q = question or ""
    m = _WINDOW_DAYS_RE.search(q)
    if m:
        days = int(m.group(1))
        if 1 <= days <= 90:
            return days
    if re.search(r"\b(?:within\s+a\s+week|next\s+week|7[\s-]*days?)\b", q, re.IGNORECASE):
        return 7
    if re.search(r"\b(?:within\s+a\s+month|next\s+month|30[\s-]*days?)\b", q, re.IGNORECASE):
        return 30
    return DEFAULT_NEAR_WINDOW_DAYS


def _distinct_status_values(
    db: Path | str,
    entry: v2.TableEntry,
    col: v2.ColumnInfo,
    *,
    cache: dict[tuple[str, str], dict[str, int]] | None = None,
) -> dict[str, int]:
    """Return raw status value -> row count for a status column (card-accelerated + cached)."""
    key = (entry.table_name, col.column)
    if cache is not None and key in cache:
        return cache[key]
    if col.distinct_values:
        # Card already carries all distinct values for low-cardinality columns
        out = {str(v).strip(): 1 for v in col.distinct_values if str(v).strip()}
        if cache is not None:
            cache[key] = out
        return out
    q_tbl = v2._quote_ident(entry.table_name)
    qc = v2._quote_ident(col.column)
    _, rows = _qsql(
        db,
        f"SELECT {qc}, COUNT(*) FROM {q_tbl} "
        f"WHERE {qc} IS NOT NULL AND TRIM(CAST({qc} AS TEXT)) != '' "
        f"GROUP BY {qc} ORDER BY COUNT(*) DESC, {qc} ASC LIMIT 30",
    )
    out = {str(r[0]).strip(): int(r[1]) for r in rows if r[0] is not None and str(r[0]).strip()}
    if cache is not None:
        cache[key] = out
    return out


def _is_orders_like_table(
    db: Path | str,
    entry: v2.TableEntry,
    *,
    cache: dict[tuple[str, str], dict[str, int]] | None = None,
) -> tuple[v2.ColumnInfo | None, dict[str, int]]:
    """Return ``(status_col, counts)`` when ``entry`` has open/completed workflow statuses."""
    for col in entry.columns:
        if "status" not in col.roles:
            continue
        lbl = _col_label(col)
        if v2._EXPIRY_STATUS_HEADER_RE.search(lbl):
            continue
        counts = _distinct_status_values(db, entry, col, cache=cache)
        low_vals = {k.lower() for k in counts}
        if low_vals & (_OPEN_STATUS_VALUES | _COMPLETED_STATUS_VALUES):
            return col, counts
    return None, {}


def _pick_expiry_date_column(
    db: Path | str,
    entry: v2.TableEntry,
    *,
    status_cache: dict[tuple[str, str], dict[str, int]] | None = None,
) -> v2.ColumnInfo | None:
    """Pick an expiry/due date column for stock/asset windowing (never an orders table)."""
    date_cols = [c for c in entry.columns if "date" in c.roles or c.sqltype == "DATE"]
    if not date_cols:
        return None

    # Exclude workflow/orders tables (those use status-aware overdue checks in anomaly_scan)
    order_status_col, order_counts = _is_orders_like_table(db, entry, cache=status_cache)
    is_workflow = order_status_col is not None and bool(
        {k.lower() for k in order_counts} & _COMPLETED_STATUS_VALUES
    )

    for col in date_cols:
        lbl = _col_label(col)
        if _AUDIT_TIMESTAMP_DATE_RE.search(lbl):
            continue
        if _EXPECTED_OR_SCHEDULED_DATE_RE.search(lbl) and is_workflow:
            continue
        if _EXPIRY_DATE_COL_RE.search(lbl):
            # If a workflow table only has a generic due_date (like library loans with Returned),
            # defer to anomaly_scan's open-overdue check instead of treating Returned as past due.
            if is_workflow and not re.search(
                r"\b(?:expir\w*|valid[\s_]?until|use[\s_]?by|best[\s_]?before|shelf[\s_]?life)\b",
                lbl,
                re.IGNORECASE,
            ):
                continue
            return col
    return None


def _pick_cost_and_value_columns(
    entry: v2.TableEntry,
) -> tuple[v2.ColumnInfo | None, v2.ColumnInfo | None, str]:
    """Return ``(unit_cost_col, line_value_col, value_basis)`` generically.

    Prefers an explicit unit-cost column (multiplied by quantity) or an explicit
    line-value column, falling back to generic cost/price columns.
    """
    num_cols = [
        c for c in entry.columns if c.sqltype in ("INTEGER", "REAL", "NUMERIC", "FLOAT", "INT")
    ]
    unit_cost: v2.ColumnInfo | None = None
    line_val: v2.ColumnInfo | None = None
    generic_cost: v2.ColumnInfo | None = None
    unit_price: v2.ColumnInfo | None = None

    for col in num_cols:
        if "key" in col.roles:
            continue
        lbl = _col_label(col)
        if _UNIT_COST_COL_RE.search(lbl) and not _LINE_TOTAL_COST_RE.search(lbl):
            unit_cost = unit_cost or col
        elif _LINE_TOTAL_COST_RE.search(lbl) and not re.search(r"\bmargin|profit\b", lbl, re.I):
            line_val = line_val or col
        elif "cost" in col.roles and not re.search(r"\bmargin|profit\b", lbl, re.I):
            generic_cost = generic_cost or col
        elif "price" in col.roles:
            unit_price = unit_price or col

    if unit_cost is not None:
        return unit_cost, line_val, "at cost"
    if line_val is not None:
        return None, line_val, "at cost" if "cost" in _col_label(line_val).lower() else "value"
    if generic_cost is not None:
        return generic_cost, None, "at cost"
    if unit_price is not None:
        return unit_price, None, "at price"
    return None, None, ""


def _pick_group_column(entry: v2.TableEntry) -> v2.ColumnInfo | None:
    group_cols = [c for c in entry.columns if "group" in c.roles]
    if not group_cols:
        return None
    primary = [
        c
        for c in group_cols
        if _PRIMARY_GROUP_RE.search(_col_label(c)) and not _SUBGROUP_RE.search(_col_label(c))
    ]
    if primary:
        return primary[0]
    non_sub = [c for c in group_cols if not _SUBGROUP_RE.search(_col_label(c))]
    return non_sub[0] if non_sub else group_cols[0]


def _pick_record_id_column(entry: v2.TableEntry) -> v2.ColumnInfo | None:
    for col in entry.columns:
        if _ID_COL_RE.search(_col_label(col)) and col.sqltype == "TEXT":
            return col
    return v2._pick_name_column(entry)


def _compute_table_expiry_stats(
    db: Path | str,
    entry: v2.TableEntry,
    date_col: v2.ColumnInfo,
    qty_col: v2.ColumnInfo | None,
    unit_cost_col: v2.ColumnInfo | None,
    line_val_col: v2.ColumnInfo | None,
    group_col: v2.ColumnInfo | None,
    rep_date: dt.date,
    near_days: int,
    soon_days: int,
    top_k: int,
) -> dict[str, Any]:
    """Compute exact expiry-window line counts, units, values, top groups, and missing dates."""
    q_tbl = v2._quote_ident(entry.table_name)
    qd = v2._quote_ident(date_col.column)
    qq = v2._quote_ident(qty_col.column) if qty_col is not None else None
    quc = v2._quote_ident(unit_cost_col.column) if unit_cost_col is not None else None
    qlv = v2._quote_ident(line_val_col.column) if line_val_col is not None else None
    qg = v2._quote_ident(group_col.column) if group_col is not None else None

    rep_iso = rep_date.isoformat()
    near_iso = (rep_date + dt.timedelta(days=near_days)).isoformat()
    soon_iso = (rep_date + dt.timedelta(days=soon_days)).isoformat()
    iso_expr = f"substr(TRIM(CAST({qd} AS TEXT)), 1, 10)"

    _, q_chk = _qsql(
        db,
        f"SELECT COUNT(*), "
        f"SUM(CASE WHEN {qd} IS NULL OR TRIM(CAST({qd} AS TEXT)) = '' THEN 1 ELSE 0 END), "
        f"SUM(CASE WHEN {qd} IS NOT NULL AND {iso_expr} LIKE '____-__-__' THEN 1 ELSE 0 END) "
        f"FROM {q_tbl}",
    )
    total_rows = int(q_chk[0][0] or 0) if q_chk else 0
    blank_dates = int(q_chk[0][1] or 0) if q_chk else 0
    iso_dates = int(q_chk[0][2] or 0) if q_chk else 0

    def _val_sql() -> str | None:
        if qq is not None and quc is not None:
            return f"COALESCE({qq}, 0) * COALESCE({quc}, 0)"
        if qlv is not None:
            return f"COALESCE({qlv}, 0)"
        if quc is not None:
            return f"COALESCE({quc}, 0)"
        return None

    val_expr = _val_sql()
    has_qty = qq is not None
    has_val = val_expr is not None

    buckets: dict[str, dict[str, float]] = {
        "past": {"lines": 0.0, "units": 0.0, "value": 0.0},
        "near": {"lines": 0.0, "units": 0.0, "value": 0.0},
        "soon": {"lines": 0.0, "units": 0.0, "value": 0.0},
    }
    groups_by_bucket: dict[str, list[dict[str, Any]]] = {"past": [], "near": []}
    unparseable_dates = 0

    if iso_dates + blank_dates == total_rows and iso_dates > 0:
        # Fast exact SQL path
        qty_part = f"COALESCE({qq}, 0)" if has_qty else "0"
        val_part = val_expr if has_val else "0"

        for bname, cond in (
            ("past", f"{iso_expr} < '{rep_iso}'"),
            ("near", f"{iso_expr} >= '{rep_iso}' AND {iso_expr} <= '{near_iso}'"),
            ("soon", f"{iso_expr} > '{near_iso}' AND {iso_expr} <= '{soon_iso}'"),
        ):
            if bname == "soon" and near_days >= soon_days:
                continue
            _, rows = _qsql(
                db,
                f"SELECT COUNT(*), SUM({qty_part}), SUM({val_part}) "
                f"FROM {q_tbl} "
                f"WHERE {qd} IS NOT NULL AND {iso_expr} LIKE '____-__-__' AND {cond}",
            )
            if rows:
                buckets[bname]["lines"] = float(rows[0][0] or 0)
                buckets[bname]["units"] = float(rows[0][1] or 0.0)
                buckets[bname]["value"] = round(float(rows[0][2] or 0.0), 2)

            if qg is not None and bname in ("past", "near") and buckets[bname]["lines"] > 0:
                _, grp_rows = _qsql(
                    db,
                    f"SELECT {qg}, COUNT(*), SUM({qty_part}), SUM({val_part}) "
                    f"FROM {q_tbl} "
                    f"WHERE {qd} IS NOT NULL AND {iso_expr} LIKE '____-__-__' AND {cond} "
                    f"AND {qg} IS NOT NULL AND TRIM(CAST({qg} AS TEXT)) != '' "
                    f"GROUP BY {qg} ORDER BY COUNT(*) DESC, SUM({val_part}) DESC, {qg} ASC "
                    f"LIMIT {max(1, int(top_k))}",
                )
                groups_by_bucket[bname] = [
                    {
                        "group": str(r[0]).strip(),
                        "lines": int(r[1] or 0),
                        "units": float(r[2] or 0.0),
                        "value": round(float(r[3] or 0.0), 2),
                    }
                    for r in grp_rows
                    if r[0] is not None and str(r[0]).strip()
                ]
    else:
        # Python fallback for non-ISO or mixed/malformed date cells
        sel_parts = [qd]
        sel_parts.append(qq if has_qty else "NULL")
        sel_parts.append(quc if quc is not None else "NULL")
        sel_parts.append(qlv if qlv is not None else "NULL")
        sel_parts.append(qg if qg is not None else "NULL")
        _, raw_rows = _qsql(
            db,
            f"SELECT {', '.join(sel_parts)} FROM {q_tbl}",
            max_rows=10000,
        )
        grp_acc: dict[str, dict[str, list[float]]] = {"past": {}, "near": {}}
        blank_dates = 0
        for raw_d, raw_q, raw_uc, raw_lv, raw_g in raw_rows:
            if raw_d is None or not str(raw_d).strip():
                blank_dates += 1
                continue
            parsed_d = v2._parse_iso_date_val(raw_d)
            if parsed_d is None:
                unparseable_dates += 1
                continue
            delta = (parsed_d - rep_date).days
            if delta < 0:
                bname = "past"
            elif delta <= near_days:
                bname = "near"
            elif near_days < soon_days and delta <= soon_days:
                bname = "soon"
            else:
                continue

            q_val = float(raw_q) if has_qty and raw_q is not None else 0.0
            if has_qty and quc is not None:
                v_val = q_val * (float(raw_uc) if raw_uc is not None else 0.0)
            elif qlv is not None:
                v_val = float(raw_lv) if raw_lv is not None else 0.0
            elif quc is not None:
                v_val = float(raw_uc) if raw_uc is not None else 0.0
            else:
                v_val = 0.0

            buckets[bname]["lines"] += 1.0
            buckets[bname]["units"] += q_val
            buckets[bname]["value"] += v_val
            if bname in ("past", "near") and raw_g is not None and str(raw_g).strip():
                gkey = str(raw_g).strip()
                slot = grp_acc[bname].setdefault(gkey, [0.0, 0.0, 0.0])
                slot[0] += 1.0
                slot[1] += q_val
                slot[2] += v_val

        for bname in ("past", "near", "soon"):
            buckets[bname]["value"] = round(buckets[bname]["value"], 2)
        for bname in ("past", "near"):
            ranked_grps = sorted(
                grp_acc[bname].items(),
                key=lambda kv: (-kv[1][0], -kv[1][2], kv[0]),
            )[: max(1, int(top_k))]
            groups_by_bucket[bname] = [
                {
                    "group": g,
                    "lines": int(vals[0]),
                    "units": vals[1],
                    "value": round(vals[2], 2),
                }
                for g, vals in ranked_grps
            ]

    return {
        "total_rows": total_rows,
        "blank_dates": blank_dates,
        "unparseable_dates": unparseable_dates,
        "missing_dates": blank_dates + unparseable_dates,
        "has_qty": has_qty,
        "has_val": has_val,
        "buckets": buckets,
        "groups": groups_by_bucket,
    }


def _fmt_bucket_phrase(
    label: str,
    b: dict[str, float],
    *,
    has_qty: bool,
    has_val: bool,
    currency: str,
    val_basis: str,
) -> tuple[str, list[float]]:
    lines = int(b["lines"])
    nums: list[float] = [float(lines)]
    if lines == 0:
        return f"0 {label}", nums
    details: list[str] = []
    if has_qty:
        details.append(f"{v2._fmt_num(b['units'])} units")
        nums.append(float(b["units"]))
    if has_val:
        basis = f" {val_basis}" if val_basis else ""
        details.append(f"{_fmt_money(b['value'], currency)}{basis}")
        nums.append(float(b["value"]))
    suffix = f" ({', '.join(details)})" if details else ""
    return f"{lines} {label}{suffix}", nums


# ---------------------------------------------------------------------------
# Primitive 1: Expiry-window stock + zero-contrast + data-quality notes
# ---------------------------------------------------------------------------


def expiry_window_stock(
    db: Path | str,
    tables: Sequence[v2.TableEntry],
    question: str,
    report_date: str | dt.date | None,
    *,
    top_k: int = 3,
) -> list[v2.PrimitiveResult]:
    """Compute expiry-window units & value at cost, top groups, zero-contrast, and missing dates.

    Generic over any tables with an expiry/due date column (plus optional quantity,
    cost/value, and group columns). Returns one ``PrimitiveResult`` per qualifying table,
    plus a cross-table contrast ``PrimitiveResult`` when >= 2 comparable tables exist.
    """
    near_days = _parse_near_window_days(question)
    soon_days = DEFAULT_SOON_WINDOW_DAYS
    q_low = (question or "").lower()
    q_tokens = v2._domain_tokens(question)

    per_table_records: list[dict[str, Any]] = []
    results: list[v2.PrimitiveResult] = []
    status_cache: dict[tuple[str, str], dict[str, int]] = {}
    computed_entries: list[
        tuple[
            v2.TableEntry,
            v2.ColumnInfo,
            str,
            v2.ColumnInfo | None,
            v2.ColumnInfo | None,
            v2.ColumnInfo | None,
            str,
            v2.ColumnInfo | None,
            str,
            dict[str, Any],
        ]
    ] = []

    with _ro_conn(db) as conn:
        for entry in tables:
            date_col = _pick_expiry_date_column(conn, entry, status_cache=status_cache)
            if date_col is None:
                continue

            rep_date = v2._resolve_report_date(report_date, entry)
            rep_iso = rep_date.isoformat()
            qty_cols = [c for c in entry.columns if "quantity" in c.roles]
            qty_col = v2._pick_threshold_qty_column(qty_cols)
            unit_cost_col, line_val_col, val_basis = _pick_cost_and_value_columns(entry)
            group_col = _pick_group_column(entry)
            currency = _extract_currency(unit_cost_col or line_val_col)

            stats = _compute_table_expiry_stats(
                conn,
                entry,
                date_col,
                qty_col,
                unit_cost_col,
                line_val_col,
                group_col,
                rep_date,
                near_days,
                soon_days,
                top_k,
            )
            computed_entries.append(
                (
                    entry,
                    date_col,
                    rep_iso,
                    qty_col,
                    unit_cost_col,
                    line_val_col,
                    val_basis,
                    group_col,
                    currency,
                    stats,
                )
            )

    for (
        entry,
        date_col,
        rep_iso,
        qty_col,
        unit_cost_col,
        line_val_col,
        val_basis,
        group_col,
        currency,
        stats,
    ) in computed_entries:
        disp = v2.display_name(entry.file or entry.table_name, entry.sheet, question=question)
        matched = tuple(v2._table_query_overlap(entry, q_tokens, question))
        b_past = stats["buckets"]["past"]
        b_near = stats["buckets"]["near"]
        b_soon = stats["buckets"]["soon"]
        has_qty = stats["has_qty"]
        has_val = stats["has_val"]

        facts: list[v2.Fact] = []
        past_str, past_nums = _fmt_bucket_phrase(
            "past due",
            b_past,
            has_qty=has_qty,
            has_val=has_val,
            currency=currency,
            val_basis=val_basis,
        )
        near_str, near_nums = _fmt_bucket_phrase(
            f"within {near_days} days",
            b_near,
            has_qty=has_qty,
            has_val=has_val,
            currency=currency,
            val_basis=val_basis,
        )
        win_parts = [past_str, near_str]
        win_nums: list[float] = [*past_nums, *near_nums, float(near_days)]
        if near_days < soon_days:
            soon_str, soon_nums = _fmt_bucket_phrase(
                f"in {near_days + 1} to {soon_days} days",
                b_soon,
                has_qty=has_qty,
                has_val=has_val,
                currency=currency,
                val_basis=val_basis,
            )
            win_parts.append(soon_str)
            win_nums.extend([*soon_nums, float(near_days + 1), float(soon_days)])

        policy_bits = ["dates compared as written"]
        if has_qty and unit_cost_col is not None:
            policy_bits.append(
                f"value = {qty_col.original_header} * {unit_cost_col.original_header}"
            )
        elif line_val_col is not None:
            policy_bits.append(f"value from {line_val_col.original_header}")

        val_mag = (
            float(b_past["value"] + b_near["value"])
            if has_val
            else float(b_past["lines"] + b_near["lines"])
        )
        want_date = v2._has_any_cue(
            q_low,
            ("expir", "overdue", "past due", "due", "pull", "shelf", "imminent", "week", "soon"),
        )
        facts.append(
            v2.Fact(
                kind="expiry_window_stock",
                text=(
                    f"{date_col.original_header} as of {rep_iso} "
                    f"({'; '.join(policy_bits)}): {', '.join(win_parts)}"
                ),
                numbers=tuple(win_nums),
                entities=tuple(
                    e
                    for e in (
                        disp,
                        date_col.original_header,
                        rep_iso,
                        qty_col.original_header if qty_col else "",
                        unit_cost_col.original_header if unit_cost_col else "",
                        line_val_col.original_header if line_val_col else "",
                    )
                    if e
                ),
                relevance=3.4 if want_date else 2.2,
                magnitude=val_mag,
                role="date",
                source_file=entry.file,
                source_label=disp,
            )
        )

        # Top groups inside past-due and within-N-days windows
        for bname, prefix_lbl, base_rel in (
            ("past", f"Past-due {date_col.original_header} top groups", 3.0),
            ("near", f"Within-{near_days}-days {date_col.original_header} top groups", 2.7),
        ):
            grp_list = stats["groups"].get(bname) or []
            if not grp_list:
                continue
            g_parts: list[str] = []
            g_nums: list[float] = [float(near_days)] if bname == "near" else []
            g_ents: list[str] = [disp, date_col.original_header]
            if group_col is not None:
                g_ents.append(group_col.original_header)
            for g in grp_list:
                g_ents.append(g["group"])
                g_nums.append(float(g["lines"]))
                g_details = [f"{g['lines']} lines"]
                if has_qty:
                    g_details.append(f"{v2._fmt_num(g['units'])} units")
                    g_nums.append(float(g["units"]))
                if has_val:
                    g_details.append(_fmt_money(g["value"], currency))
                    g_nums.append(float(g["value"]))
                g_parts.append(f"{g['group']} ({', '.join(g_details)})")
            facts.append(
                v2.Fact(
                    kind="expiry_window_groups",
                    text=f"{prefix_lbl}: {', '.join(g_parts)}",
                    numbers=tuple(g_nums),
                    entities=tuple(g_ents),
                    relevance=base_rel if want_date else base_rel - 0.6,
                    magnitude=float(grp_list[0]["value"] if has_val else grp_list[0]["lines"]),
                    role="date",
                    source_file=entry.file,
                    source_label=disp,
                )
            )

        # Data-quality note on missing / unparseable dates
        missing_n = int(stats["missing_dates"])
        blank_n = int(stats["blank_dates"])
        unparse_n = int(stats["unparseable_dates"])
        total_n = int(stats["total_rows"])
        if missing_n > 0:
            dq_text = (
                f"Data quality on {date_col.original_header}: {missing_n} of {total_n} rows "
                f"have missing or unparseable dates ({blank_n} blank, {unparse_n} unparseable; "
                f"dates compared as written)"
            )
            dq_nums = (float(missing_n), float(total_n), float(blank_n), float(unparse_n))
            dq_rel = 2.6
        else:
            dq_text = (
                f"Data quality on {date_col.original_header}: 0 missing or unparseable dates "
                f"across {total_n} rows (dates compared as written)"
            )
            dq_nums = (0.0, float(total_n))
            dq_rel = 0.9
        facts.append(
            v2.Fact(
                kind="date_data_quality",
                text=dq_text,
                numbers=dq_nums,
                entities=(disp, date_col.original_header),
                relevance=dq_rel,
                magnitude=float(missing_n),
                role="date",
                source_file=entry.file,
                source_label=disp,
            )
        )

        metrics = {
            "display_name": disp,
            "expiry_window_stock": {
                "column": date_col.column,
                "report_date": rep_iso,
                "near_days": near_days,
                "soon_days": soon_days,
                "currency": currency,
                "has_qty": has_qty,
                "has_val": has_val,
                "past_due": b_past,
                "within_near": b_near,
                "soon_window": b_soon,
                "missing_dates": missing_n,
                "blank_dates": blank_n,
                "unparseable_dates": unparse_n,
                "groups": stats["groups"],
            },
        }
        res = v2.PrimitiveResult(
            primitive="expiry_window_stock",
            table_name=entry.table_name,
            file=entry.file,
            sheet=entry.sheet,
            report_date=rep_iso,
            row_count=total_n,
            facts=tuple(facts),
            metrics=metrics,
            matched_tokens=matched,
        )
        results.append(res)
        per_table_records.append(
            {
                "entry": entry,
                "disp": disp,
                "date_col": date_col,
                "rep_iso": rep_iso,
                "stats": stats,
                "currency": currency,
                "val_basis": val_basis,
                "matched": matched,
            }
        )

    # Cross-table zero-contrast & near-expiry comparison when >= 2 comparable files exist
    distinct_file_recs: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for rec in per_table_records:
        fk = rec["entry"].file or rec["entry"].table_name
        if fk not in seen_files:
            seen_files.add(fk)
            distinct_file_recs.append(rec)

    if len(distinct_file_recs) >= 2:
        # Sort stably: largest past-due first, then largest near-expiry
        zero_recs = [
            r for r in distinct_file_recs if int(r["stats"]["buckets"]["past"]["lines"]) == 0
        ]
        pos_recs = [
            r for r in distinct_file_recs if int(r["stats"]["buckets"]["past"]["lines"]) > 0
        ]
        contrast_facts: list[v2.Fact] = []
        if zero_recs and pos_recs:
            pos_recs.sort(
                key=lambda r: (
                    -r["stats"]["buckets"]["past"]["value"],
                    -r["stats"]["buckets"]["past"]["lines"],
                    r["disp"],
                )
            )
            zero_recs.sort(
                key=lambda r: (
                    -r["stats"]["buckets"]["near"]["value"],
                    -r["stats"]["buckets"]["near"]["lines"],
                    r["disp"],
                )
            )
            pos = pos_recs[0]
            zer = zero_recs[0]
            p_past = pos["stats"]["buckets"]["past"]
            p_near = pos["stats"]["buckets"]["near"]
            z_near = zer["stats"]["buckets"]["near"]
            p_past_s, p_past_n = _fmt_bucket_phrase(
                "past-due lines",
                p_past,
                has_qty=pos["stats"]["has_qty"],
                has_val=pos["stats"]["has_val"],
                currency=pos["currency"],
                val_basis=pos["val_basis"],
            )
            z_near_s, z_near_n = _fmt_bucket_phrase(
                "lines",
                z_near,
                has_qty=zer["stats"]["has_qty"],
                has_val=zer["stats"]["has_val"],
                currency=zer["currency"],
                val_basis=zer["val_basis"],
            )
            p_near_s, p_near_n = _fmt_bucket_phrase(
                "lines",
                p_near,
                has_qty=pos["stats"]["has_qty"],
                has_val=pos["stats"]["has_val"],
                currency=pos["currency"],
                val_basis=pos["val_basis"],
            )
            c_text = (
                f"{zer['disp']} has 0 past-due items vs {pos['disp']} with {p_past_s}; "
                f"within {near_days} days, {zer['disp']} has {z_near_s} vs {pos['disp']} "
                f"with {p_near_s} (dates compared as written as of {pos['rep_iso']})"
            )
            c_nums = tuple([0.0, *p_past_n, float(near_days), *z_near_n, *p_near_n])
            covered = (pos["entry"].file, zer["entry"].file)
            contrast_facts.append(
                v2.Fact(
                    kind="expiry_zero_contrast",
                    text=c_text,
                    numbers=c_nums,
                    entities=(pos["disp"], zer["disp"], pos["rep_iso"]),
                    relevance=3.5,
                    magnitude=float(p_past["value"] + z_near["value"] + p_near["value"]),
                    role="date",
                    source_file=pos["entry"].file,
                    source_label=f"{pos['disp']} vs {zer['disp']}",
                    covered_files=tuple(f for f in covered if f),
                )
            )
            results.append(
                v2.PrimitiveResult(
                    primitive="expiry_window_stock",
                    table_name=f"{pos['entry'].table_name}__vs__{zer['entry'].table_name}",
                    file=pos["entry"].file,
                    sheet=f"{pos['entry'].sheet} vs {zer['entry'].sheet}",
                    report_date=pos["rep_iso"],
                    row_count=int(pos["stats"]["total_rows"] + zer["stats"]["total_rows"]),
                    facts=tuple(contrast_facts),
                    metrics={
                        "display_name": f"{pos['disp']} vs {zer['disp']}",
                        "zero_contrast": {
                            "zero_entity": zer["disp"],
                            "positive_entity": pos["disp"],
                            "positive_past_due": p_past,
                            "zero_within_near": z_near,
                            "positive_within_near": p_near,
                        },
                    },
                    matched_tokens=tuple(dict.fromkeys([*pos["matched"], *zer["matched"]])),
                    extra_files=(zer["entry"].file,) if zer["entry"].file else (),
                )
            )

    return results


# ---------------------------------------------------------------------------
# Primitive 2: Date-order and status anomaly scan
# ---------------------------------------------------------------------------


def _pair_is_ordered_date_pair(
    col_a: v2.ColumnInfo,
    col_b: v2.ColumnInfo,
) -> tuple[bool, bool]:
    """Return ``(semantic_match, skip_empirical)`` for directed pair ``col_a <= col_b``."""
    la = _col_label(col_a)
    lb = _col_label(col_b)
    if _AUDIT_TIMESTAMP_DATE_RE.search(la) or _AUDIT_TIMESTAMP_DATE_RE.search(lb):
        return False, True

    # Never flag expected/scheduled vs actual (arriving early is normal)
    a_exp = _EXPECTED_OR_SCHEDULED_DATE_RE.search(la) is not None
    b_exp = _EXPECTED_OR_SCHEDULED_DATE_RE.search(lb) is not None
    a_act = re.search(r"\bactual\b", la, re.IGNORECASE) is not None
    b_act = re.search(r"\bactual\b", lb, re.IGNORECASE) is not None
    if (a_exp and b_act) or (b_exp and a_act):
        return False, True

    a_early = _EARLIER_DATE_STEM_RE.search(la) is not None
    b_late = _LATER_DATE_STEM_RE.search(lb) is not None
    # Avoid treating actual/expected delivery as earlier date unless last_delivery
    if a_exp:
        a_early = False
    if a_act and not re.search(r"\blast[\s_]?deliver", la, re.IGNORECASE):
        # actual_delivery can still precede expiry_date, but not expected_delivery (handled above)
        a_early = bool(_EXPIRY_DATE_COL_RE.search(lb))

    if a_early and b_late:
        return True, False
    return False, False


def _scan_date_order_anomalies(
    db: Path | str,
    entry: v2.TableEntry,
    disp: str,
) -> tuple[list[v2.Fact], list[dict[str, Any]]]:
    """Detect rows where a later date precedes an earlier date it must follow."""
    date_cols = [c for c in entry.columns if "date" in c.roles or c.sqltype == "DATE"]
    if len(date_cols) < 2:
        return [], []

    q_tbl = v2._quote_ident(entry.table_name)
    name_col = v2._pick_name_column(entry) or _pick_record_id_column(entry)
    qn = v2._quote_ident(name_col.column) if name_col is not None else "rowid"

    facts: list[v2.Fact] = []
    details: list[dict[str, Any]] = []
    checked_unordered: set[tuple[str, str]] = set()

    for ca in date_cols:
        for cb in date_cols:
            if ca.column == cb.column:
                continue
            pair_u = (min(ca.column, cb.column), max(ca.column, cb.column))
            if pair_u in checked_unordered:
                continue
            sem_ok, skip_emp = _pair_is_ordered_date_pair(ca, cb)
            if not sem_ok:
                # Check reverse semantic match before trying empirical
                rev_ok, _ = _pair_is_ordered_date_pair(cb, ca)
                if rev_ok or skip_emp:
                    continue

            qa = v2._quote_ident(ca.column)
            qb = v2._quote_ident(cb.column)
            ia = f"substr(TRIM(CAST({qa} AS TEXT)), 1, 10)"
            ib = f"substr(TRIM(CAST({qb} AS TEXT)), 1, 10)"

            _, cnt_rows = _qsql(
                db,
                f"SELECT COUNT(*), "
                f"SUM(CASE WHEN {ia} <= {ib} THEN 1 ELSE 0 END), "
                f"SUM(CASE WHEN {ia} < {ib} THEN 1 ELSE 0 END), "
                f"SUM(CASE WHEN {ia} > {ib} THEN 1 ELSE 0 END) "
                f"FROM {q_tbl} "
                f"WHERE {qa} IS NOT NULL AND {qb} IS NOT NULL "
                f"AND {ia} LIKE '____-__-__' AND {ib} LIKE '____-__-__'",
            )
            tot = int(cnt_rows[0][0] or 0) if cnt_rows else 0
            le_cnt = int(cnt_rows[0][1] or 0) if cnt_rows else 0
            lt_cnt = int(cnt_rows[0][2] or 0) if cnt_rows else 0
            viol_cnt = int(cnt_rows[0][3] or 0) if cnt_rows else 0

            if tot == 0 or viol_cnt == 0:
                if sem_ok:
                    checked_unordered.add(pair_u)
                continue

            if not sem_ok:
                if tot < EMPIRICAL_DATE_ORDER_MIN_ROWS or lt_cnt == 0:
                    continue
                if (le_cnt / tot) < EMPIRICAL_DATE_ORDER_MIN_RATIO:
                    continue

            checked_unordered.add(pair_u)
            _, ex_rows = _qsql(
                db,
                f"SELECT {qn}, {ia}, {ib} FROM {q_tbl} "
                f"WHERE {qa} IS NOT NULL AND {qb} IS NOT NULL "
                f"AND {ia} LIKE '____-__-__' AND {ib} LIKE '____-__-__' "
                f"AND {ia} > {ib} "
                f"ORDER BY {ib} ASC, {qn} ASC LIMIT {MAX_EXAMPLES_PER_ANOMALY}",
            )
            ex_parts: list[str] = []
            ex_ents: list[str] = [disp, ca.original_header, cb.original_header]
            for r in ex_rows:
                nm = str(r[0]).strip() if r[0] is not None else "row"
                d_early = str(r[1])
                d_late = str(r[2])
                ex_parts.append(
                    f"{nm} ({cb.original_header} {d_late} < {ca.original_header} {d_early})"
                )
                ex_ents.extend([nm, d_early, d_late])

            rule_note = (
                "dates compared as written"
                if sem_ok
                else f"empirical >=90% order rule ({le_cnt}/{tot}); dates compared as written"
            )
            ex_suffix = f", e.g. {', '.join(ex_parts)}" if ex_parts else ""
            nums_list: list[float] = [float(viol_cnt)]
            if not sem_ok:
                nums_list.extend([90.0, float(le_cnt), float(tot)])

            facts.append(
                v2.Fact(
                    kind="anomaly_date_order",
                    text=(
                        f"{viol_cnt} rows have {cb.original_header} earlier than "
                        f"{ca.original_header} ({rule_note}){ex_suffix}"
                    ),
                    numbers=tuple(nums_list),
                    entities=tuple(ex_ents),
                    relevance=3.1,
                    magnitude=float(viol_cnt),
                    role="date",
                    source_file=entry.file,
                    source_label=disp,
                )
            )
            details.append(
                {
                    "earlier_col": ca.column,
                    "later_col": cb.column,
                    "violations": viol_cnt,
                    "total_comparable": tot,
                    "examples": [
                        {"item": str(r[0]), "earlier": str(r[1]), "later": str(r[2])}
                        for r in ex_rows
                    ],
                }
            )
    return facts, details


def _scan_status_date_anomalies(
    db: Path | str,
    entry: v2.TableEntry,
    disp: str,
    rep_iso: str,
    *,
    status_cache: dict[tuple[str, str], dict[str, int]] | None = None,
) -> tuple[list[v2.Fact], dict[str, Any]]:
    """Detect completed-with-future-date and open-past-expected-date records."""
    status_col, status_counts = _is_orders_like_table(db, entry, cache=status_cache)
    if status_col is None or not status_counts:
        return [], {}

    q_tbl = v2._quote_ident(entry.table_name)
    qs = v2._quote_ident(status_col.column)
    id_col = _pick_record_id_column(entry)
    qid = v2._quote_ident(id_col.column) if id_col is not None else "rowid"
    date_cols = [c for c in entry.columns if "date" in c.roles or c.sqltype == "DATE"]

    # Pick total cost / value column for impact quantification
    unit_cost_col, line_val_col, _ = _pick_cost_and_value_columns(entry)
    qty_cols = [c for c in entry.columns if "quantity" in c.roles]
    qty_col = qty_cols[0] if qty_cols else None
    currency = _extract_currency(line_val_col or unit_cost_col)
    if line_val_col is not None:
        val_expr: str | None = f"COALESCE({v2._quote_ident(line_val_col.column)}, 0)"
    elif qty_col is not None and unit_cost_col is not None:
        val_expr = (
            f"COALESCE({v2._quote_ident(qty_col.column)}, 0) * "
            f"COALESCE({v2._quote_ident(unit_cost_col.column)}, 0)"
        )
    else:
        val_expr = None

    facts: list[v2.Fact] = []
    info: dict[str, Any] = {}

    completed_vals = [v for v in status_counts if v.lower() in _COMPLETED_STATUS_VALUES]
    open_vals = [v for v in status_counts if v.lower() in _OPEN_STATUS_VALUES]

    # 2b. Completed records with actual/completion date > report_date
    if completed_vals:
        comp_date_col: v2.ColumnInfo | None = None
        for c in date_cols:
            lbl = _col_label(c)
            if _AUDIT_TIMESTAMP_DATE_RE.search(lbl) or _EXPIRY_DATE_COL_RE.search(lbl):
                continue
            if _EXPECTED_OR_SCHEDULED_DATE_RE.search(lbl):
                continue
            if _ACTUAL_OR_COMPLETION_DATE_RE.search(lbl):
                comp_date_col = c
                break
        if comp_date_col is not None:
            qd = v2._quote_ident(comp_date_col.column)
            iso_d = f"substr(TRIM(CAST({qd} AS TEXT)), 1, 10)"
            placeholders = ", ".join(
                f"'{v.lower().replace(chr(39), chr(39) * 2)}'" for v in completed_vals
            )
            _, fut_rows = _qsql(
                db,
                f"SELECT {qid}, {qs}, {iso_d} FROM {q_tbl} "
                f"WHERE LOWER(TRIM(CAST({qs} AS TEXT))) IN ({placeholders}) "
                f"AND {qd} IS NOT NULL AND {iso_d} LIKE '____-__-__' "
                f"AND {iso_d} > '{rep_iso}' "
                f"ORDER BY {iso_d} DESC, {qid} ASC",
                max_rows=500,
            )
            if fut_rows:
                cnt = len(fut_rows)
                st_labels = sorted({str(r[1]).strip() for r in fut_rows if r[1] is not None})
                st_str = "/".join(st_labels) if st_labels else "completed"
                exs = fut_rows[:MAX_EXAMPLES_PER_ANOMALY]
                ex_parts = [f"{r[0]} ({r[2]})" for r in exs]
                ents = [disp, comp_date_col.original_header, rep_iso, *st_labels]
                for r in exs:
                    ents.extend([str(r[0]), str(r[2])])
                facts.append(
                    v2.Fact(
                        kind="anomaly_future_completed",
                        text=(
                            f"{cnt} {st_str} records have {comp_date_col.original_header} after "
                            f"report date {rep_iso} (dates compared as written): "
                            f"{', '.join(ex_parts)}"
                        ),
                        numbers=(float(cnt),),
                        entities=tuple(ents),
                        relevance=3.2,
                        magnitude=float(cnt),
                        role="status",
                        source_file=entry.file,
                        source_label=disp,
                    )
                )
                info["future_completed"] = {
                    "count": cnt,
                    "column": comp_date_col.column,
                    "examples": [
                        {"id": str(r[0]), "status": str(r[1]), "date": str(r[2])} for r in exs
                    ],
                }

    # 2c. Open records summary + open records past expected/due date
    if open_vals:
        open_ph = ", ".join(f"'{v.lower().replace(chr(39), chr(39) * 2)}'" for v in open_vals)
        exp_date_col: v2.ColumnInfo | None = None
        for c in date_cols:
            lbl = _col_label(c)
            if _AUDIT_TIMESTAMP_DATE_RE.search(lbl):
                continue
            if _EXPECTED_OR_SCHEDULED_DATE_RE.search(lbl) or re.search(
                r"\b(?:due|deadline|return[\s_]?due)\b", lbl, re.IGNORECASE
            ):
                exp_date_col = c
                break

        val_sel = f"SUM({val_expr})" if val_expr is not None else "0"
        _, open_st_rows = _qsql(
            db,
            f"SELECT {qs}, COUNT(*), {val_sel} FROM {q_tbl} "
            f"WHERE LOWER(TRIM(CAST({qs} AS TEXT))) IN ({open_ph}) "
            f"GROUP BY {qs} ORDER BY COUNT(*) DESC, {qs} ASC",
        )
        open_total = sum(int(r[1] or 0) for r in open_st_rows)
        open_val = round(sum(float(r[2] or 0.0) for r in open_st_rows), 2)
        overdue_total = 0
        overdue_val = 0.0

        if exp_date_col is not None:
            qd = v2._quote_ident(exp_date_col.column)
            iso_d = f"substr(TRIM(CAST({qd} AS TEXT)), 1, 10)"
            _, ov_st_rows = _qsql(
                db,
                f"SELECT {qs}, COUNT(*), {val_sel} FROM {q_tbl} "
                f"WHERE LOWER(TRIM(CAST({qs} AS TEXT))) IN ({open_ph}) "
                f"AND {qd} IS NOT NULL AND {iso_d} LIKE '____-__-__' "
                f"AND {iso_d} < '{rep_iso}' "
                f"GROUP BY {qs} ORDER BY COUNT(*) DESC, {qs} ASC",
            )
            overdue_total = sum(int(r[1] or 0) for r in ov_st_rows)
            overdue_val = round(sum(float(r[2] or 0.0) for r in ov_st_rows), 2)
            if overdue_total > 0:
                _, ov_exs = _qsql(
                    db,
                    f"SELECT {qid}, {qs}, {iso_d} FROM {q_tbl} "
                    f"WHERE LOWER(TRIM(CAST({qs} AS TEXT))) IN ({open_ph}) "
                    f"AND {qd} IS NOT NULL AND {iso_d} LIKE '____-__-__' "
                    f"AND {iso_d} < '{rep_iso}' "
                    f"ORDER BY {iso_d} ASC, {qid} ASC LIMIT {MAX_EXAMPLES_PER_ANOMALY}",
                )
                ov_breakdown = ", ".join(f"{int(r[1])} {r[0]}" for r in ov_st_rows)
                ov_ex_parts = [f"{r[0]} ({r[2]})" for r in ov_exs]
                val_part = (
                    f", {_fmt_money(overdue_val, currency)}"
                    if val_expr is not None and overdue_val > 0
                    else ""
                )
                ov_nums: list[float] = [float(overdue_total), *(float(r[1]) for r in ov_st_rows)]
                if val_expr is not None and overdue_val > 0:
                    ov_nums.append(float(overdue_val))
                ov_ents = [
                    disp,
                    exp_date_col.original_header,
                    rep_iso,
                    *(str(r[0]) for r in ov_st_rows),
                    *(str(r[0]) for r in ov_exs),
                    *(str(r[2]) for r in ov_exs),
                ]
                facts.append(
                    v2.Fact(
                        kind="anomaly_overdue_open",
                        text=(
                            f"{overdue_total} open records ({ov_breakdown}{val_part}) are past "
                            f"{exp_date_col.original_header} as of {rep_iso} "
                            f"(dates compared as written), e.g. {', '.join(ov_ex_parts)}"
                        ),
                        numbers=tuple(ov_nums),
                        entities=tuple(ov_ents),
                        relevance=3.3,
                        magnitude=float(overdue_val if overdue_val > 0 else overdue_total),
                        role="status",
                        source_file=entry.file,
                        source_label=disp,
                    )
                )
                info["overdue_open"] = {
                    "count": overdue_total,
                    "value": overdue_val,
                    "by_status": {str(r[0]): int(r[1]) for r in ov_st_rows},
                    "column": exp_date_col.column,
                    "examples": [
                        {"id": str(r[0]), "status": str(r[1]), "date": str(r[2])} for r in ov_exs
                    ],
                }

        if open_total > 0:
            open_bd = ", ".join(f"{int(r[1])} {r[0]}" for r in open_st_rows)
            open_val_str = (
                f", total {_fmt_money(open_val, currency)}"
                if val_expr is not None and open_val > 0
                else ""
            )
            ov_tail = (
                f", of which {overdue_total} are past {exp_date_col.original_header}"
                if exp_date_col is not None and overdue_total > 0
                else ""
            )
            open_nums: list[float] = [float(open_total), *(float(r[1]) for r in open_st_rows)]
            if val_expr is not None and open_val > 0:
                open_nums.append(float(open_val))
            if overdue_total > 0:
                open_nums.append(float(overdue_total))
            facts.append(
                v2.Fact(
                    kind="open_orders_summary",
                    text=f"{open_total} open records ({open_bd}{open_val_str}){ov_tail}",
                    numbers=tuple(open_nums),
                    entities=tuple(
                        [
                            disp,
                            *(str(r[0]) for r in open_st_rows),
                            exp_date_col.original_header if exp_date_col else "",
                        ]
                    ),
                    relevance=2.8,
                    magnitude=float(open_val if open_val > 0 else open_total),
                    role="status",
                    source_file=entry.file,
                    source_label=disp,
                )
            )
            info["open_summary"] = {
                "count": open_total,
                "value": open_val,
                "by_status": {str(r[0]): int(r[1]) for r in open_st_rows},
            }

    return facts, info


def _find_inactive_status_column(
    db: Path | str,
    entry: v2.TableEntry,
    *,
    status_cache: dict[tuple[str, str], dict[str, int]] | None = None,
) -> tuple[v2.ColumnInfo | None, list[str]]:
    """Find the best status/flag column representing inactive/discontinued rows."""
    explicit_cand: tuple[v2.ColumnInfo, list[str]] | None = None
    binary_cand: tuple[v2.ColumnInfo, list[str]] | None = None

    for col in entry.columns:
        if "status" not in col.roles:
            continue
        lbl = _col_label(col)
        if v2._EXPIRY_STATUS_HEADER_RE.search(lbl):
            continue
        counts = _distinct_status_values(db, entry, col, cache=status_cache)
        if not counts:
            continue
        exp_vals = [v for v in counts if v.lower() in _EXPLICIT_INACTIVE_VALUES]
        if exp_vals and explicit_cand is None:
            explicit_cand = (col, exp_vals)
        elif _ACTIVE_FLAG_HEADER_RE.search(lbl) and binary_cand is None:
            bin_vals = [v for v in counts if v.lower() in _BINARY_FALSE_VALUES]
            if bin_vals:
                binary_cand = (col, bin_vals)

    return explicit_cand or binary_cand or (None, [])


def _scan_inactive_stock(
    db: Path | str,
    entry: v2.TableEntry,
    disp: str,
    *,
    status_cache: dict[tuple[str, str], dict[str, int]] | None = None,
) -> tuple[list[v2.Fact], dict[str, Any]]:
    """Detect inactive/discontinued items still holding positive stock quantity."""
    qty_cols = [c for c in entry.columns if "quantity" in c.roles]
    qty_col = v2._pick_threshold_qty_column(qty_cols)
    if qty_col is None:
        return [], {}

    st_col, inactive_vals = _find_inactive_status_column(db, entry, status_cache=status_cache)
    if st_col is None or not inactive_vals:
        return [], {}

    q_tbl = v2._quote_ident(entry.table_name)
    qq = v2._quote_ident(qty_col.column)
    qs = v2._quote_ident(st_col.column)
    unit_cost_col, line_val_col, val_basis = _pick_cost_and_value_columns(entry)
    currency = _extract_currency(unit_cost_col or line_val_col)
    if unit_cost_col is not None:
        val_expr: str | None = (
            f"COALESCE({qq}, 0) * COALESCE({v2._quote_ident(unit_cost_col.column)}, 0)"
        )
    elif line_val_col is not None:
        val_expr = f"COALESCE({v2._quote_ident(line_val_col.column)}, 0)"
    else:
        val_expr = None

    ph = ", ".join(f"'{v.lower().replace(chr(39), chr(39) * 2)}'" for v in inactive_vals)
    val_sel = f"SUM({val_expr})" if val_expr is not None else "0"
    _, rows = _qsql(
        db,
        f"SELECT COUNT(*), SUM(COALESCE({qq}, 0)), {val_sel} FROM {q_tbl} "
        f"WHERE LOWER(TRIM(CAST({qs} AS TEXT))) IN ({ph}) AND COALESCE({qq}, 0) > 0",
    )
    cnt = int(rows[0][0] or 0) if rows else 0
    if cnt <= 0:
        return [], {}
    units = float(rows[0][1] or 0.0)
    val = round(float(rows[0][2] or 0.0), 2)

    raw_lbl = "/".join(inactive_vals)
    status_desc = (
        f"{raw_lbl} items"
        if any(v.lower() in _EXPLICIT_INACTIVE_VALUES for v in inactive_vals)
        else f"inactive items ({st_col.original_header} = {raw_lbl})"
    )
    details = [f"{v2._fmt_num(units)} units"]
    nums: list[float] = [float(cnt), units]
    if val_expr is not None and val > 0:
        basis = f" {val_basis}" if val_basis else ""
        details.append(f"{_fmt_money(val, currency)}{basis}")
        nums.append(val)

    fact = v2.Fact(
        kind="anomaly_inactive_stock",
        text=f"{cnt} {status_desc} still hold stock ({', '.join(details)})",
        numbers=tuple(nums),
        entities=(disp, st_col.original_header, *inactive_vals),
        relevance=3.2,
        magnitude=float(val if val > 0 else cnt),
        role="status",
        source_file=entry.file,
        source_label=disp,
    )
    return [fact], {
        "column": st_col.column,
        "values": inactive_vals,
        "count": cnt,
        "units": units,
        "value": val,
        "currency": currency,
    }


def _find_shared_key_cols(
    db: Path | str,
    inv_entry: v2.TableEntry,
    ord_entry: v2.TableEntry,
) -> tuple[v2.ColumnInfo, v2.ColumnInfo] | None:
    """Find a shared TEXT/code key column pair linking an inventory table and an orders table."""
    q_inv = v2._quote_ident(inv_entry.table_name)
    q_ord = v2._quote_ident(ord_entry.table_name)

    inv_keys = [c for c in inv_entry.columns if "key" in c.roles and c.sqltype == "TEXT"]
    ord_keys = [c for c in ord_entry.columns if "key" in c.roles and c.sqltype == "TEXT"]
    candidates: list[tuple[int, v2.ColumnInfo, v2.ColumnInfo]] = []
    for ci in inv_keys:
        si = v2._domain_tokens(ci.original_header) | v2._domain_tokens(ci.column.replace("_", " "))
        for co in ord_keys:
            so = v2._domain_tokens(co.original_header) | v2._domain_tokens(
                co.column.replace("_", " ")
            )
            if ci.column == co.column:
                prio = 0 if _ID_COL_RE.search(_col_label(ci)) else 1
                candidates.append((prio, ci, co))
            elif si & so:
                prio = 2 if _ID_COL_RE.search(_col_label(ci)) else 3
                candidates.append((prio, ci, co))
    candidates.sort(key=lambda t: (t[0], t[1].column, t[2].column))

    for _, ci, co in candidates:
        qci = v2._quote_ident(ci.column)
        qco = v2._quote_ident(co.column)
        _, ov_rows = _qsql(
            db,
            f"SELECT COUNT(DISTINCT i.{qci}) FROM {q_inv} i "
            f"JOIN {q_ord} o ON LOWER(TRIM(CAST(i.{qci} AS TEXT))) "
            f"= LOWER(TRIM(CAST(o.{qco} AS TEXT))) "
            f"WHERE i.{qci} IS NOT NULL AND TRIM(CAST(i.{qci} AS TEXT)) != ''",
        )
        overlap = int(ov_rows[0][0] or 0) if ov_rows else 0
        if overlap >= 1:
            return ci, co
    return None


def _scan_reorder_order_gaps(
    db: Path | str,
    inv_entry: v2.TableEntry,
    order_tables: Sequence[tuple[v2.TableEntry, v2.ColumnInfo, list[str]]],
    disp: str,
    *,
    status_cache: dict[tuple[str, str], dict[str, int]] | None = None,
) -> tuple[list[v2.Fact], dict[str, Any]]:
    """Check which at/below-threshold items have an open order vs no open order."""
    qty_cols = [c for c in inv_entry.columns if "quantity" in c.roles]
    qty_col = v2._pick_threshold_qty_column(qty_cols)
    thr_cols = [c for c in inv_entry.columns if "threshold" in c.roles]
    if qty_col is None or not thr_cols:
        return [], {}
    thr_col = thr_cols[0]

    q_inv = v2._quote_ident(inv_entry.table_name)
    qq = v2._quote_ident(qty_col.column)
    qt = v2._quote_ident(thr_col.column)
    _, thr_cnt_rows = _qsql(
        db,
        f"SELECT COUNT(*) FROM {q_inv} "
        f"WHERE {qq} IS NOT NULL AND {qt} IS NOT NULL AND {qq} <= {qt}",
    )
    total_thr = int(thr_cnt_rows[0][0] or 0) if thr_cnt_rows else 0
    if total_thr <= 0:
        return [], {}

    # Only join against orders tables in the same file (or cross-file with a code-like key column)
    same_file_orders = [ot for ot in order_tables if ot[0].file == inv_entry.file]
    if same_file_orders:
        cand_orders = [(ot, False) for ot in same_file_orders]
    else:
        cand_orders = [(ot, True) for ot in order_tables]

    for (ord_entry, ord_st_col, open_vals), require_code_key in cand_orders:
        if ord_entry.table_name == inv_entry.table_name or not open_vals:
            continue
        key_pair = _find_shared_key_cols(db, inv_entry, ord_entry)
        if key_pair is None:
            continue
        ci, co = key_pair
        if require_code_key and not (
            _ID_COL_RE.search(_col_label(ci)) and _ID_COL_RE.search(_col_label(co))
        ):
            continue
        q_ord = v2._quote_ident(ord_entry.table_name)
        qci = v2._quote_ident(ci.column)
        qco = v2._quote_ident(co.column)
        qos = v2._quote_ident(ord_st_col.column)
        open_ph = ", ".join(f"'{v.lower().replace(chr(39), chr(39) * 2)}'" for v in open_vals)

        inv_name_col = v2._pick_name_column(inv_entry) or ci
        ord_id_col = _pick_record_id_column(ord_entry) or co
        ord_qty_cols = [c for c in ord_entry.columns if "quantity" in c.roles]
        ord_qty_col = ord_qty_cols[0] if ord_qty_cols else None
        inv_inact_col, inv_inact_vals = _find_inactive_status_column(
            db, inv_entry, status_cache=status_cache
        )
        inv_inact_set = {v.lower() for v in inv_inact_vals}

        sel_ord_qty = (
            f"o.{v2._quote_ident(ord_qty_col.column)}" if ord_qty_col is not None else "NULL"
        )
        sel_inv_st = (
            f"i.{v2._quote_ident(inv_inact_col.column)}" if inv_inact_col is not None else "NULL"
        )
        _, cov_rows = _qsql(
            db,
            f"SELECT i.{qci}, i.{v2._quote_ident(inv_name_col.column)}, "
            f"o.{v2._quote_ident(ord_id_col.column)}, o.{qos}, {sel_ord_qty}, {sel_inv_st} "
            f"FROM {q_inv} i "
            f"JOIN {q_ord} o ON LOWER(TRIM(CAST(i.{qci} AS TEXT))) "
            f"= LOWER(TRIM(CAST(o.{qco} AS TEXT))) "
            f"WHERE i.{qq} IS NOT NULL AND i.{qt} IS NOT NULL AND i.{qq} <= i.{qt} "
            f"AND LOWER(TRIM(CAST(o.{qos} AS TEXT))) IN ({open_ph}) "
            f"ORDER BY i.{qci} ASC, o.{v2._quote_ident(ord_id_col.column)} ASC",
            max_rows=500,
        )
        covered_keys = {str(r[0]).strip().lower() for r in cov_rows if r[0] is not None}
        covered_cnt = len(covered_keys)
        uncovered_cnt = max(0, total_thr - covered_cnt)

        nums: list[float] = [float(total_thr), float(uncovered_cnt)]
        ents: list[str] = [disp, thr_col.original_header, ord_entry.sheet or ord_entry.table_name]
        if covered_cnt == 0:
            text = (
                f"All {total_thr} items at or below {thr_col.original_header} have no open order "
                f"in {ord_entry.sheet or ord_entry.table_name}"
            )
        else:
            nums.append(float(covered_cnt))
            ex_parts: list[str] = []
            for r in cov_rows[:MAX_EXAMPLES_PER_ANOMALY]:
                item_nm = str(r[1] or r[0]).strip()
                ord_id = str(r[2]).strip()
                ord_st = str(r[3]).strip()
                ord_q = r[4]
                inv_st = str(r[5]).strip() if r[5] is not None else ""
                meta_bits: list[str] = []
                if ord_q is not None:
                    meta_bits.append(f"{v2._fmt_num(float(ord_q))} units")
                    nums.append(float(ord_q))
                if ord_st:
                    meta_bits.append(ord_st)
                    ents.append(ord_st)
                if inv_st and inv_st.lower() in inv_inact_set:
                    meta_bits.append(f"item status {inv_st}")
                    ents.append(inv_st)
                meta_s = f" ({', '.join(meta_bits)})" if meta_bits else ""
                ex_parts.append(f"{ord_id} for {item_nm}{meta_s}")
                ents.extend([ord_id, item_nm])
            text = (
                f"Of {total_thr} items at or below {thr_col.original_header}, {uncovered_cnt} "
                f"have no open order; only {covered_cnt} has an open order: {', '.join(ex_parts)}"
                if covered_cnt == 1
                else (
                    f"Of {total_thr} items at or below {thr_col.original_header}, {uncovered_cnt} "
                    f"have no open order ({covered_cnt} covered, e.g. {', '.join(ex_parts)})"
                )
            )

        fact = v2.Fact(
            kind="anomaly_reorder_order_gap",
            text=text,
            numbers=tuple(nums),
            entities=tuple(e for e in ents if e),
            relevance=3.5,
            magnitude=float(uncovered_cnt),
            role="threshold",
            source_file=inv_entry.file,
            source_label=disp,
        )
        return [fact], {
            "total_threshold": total_thr,
            "uncovered": uncovered_cnt,
            "covered": covered_cnt,
            "orders_table": ord_entry.table_name,
            "covered_examples": [
                {
                    "key": str(r[0]),
                    "item": str(r[1]),
                    "order_id": str(r[2]),
                    "order_status": str(r[3]),
                    "qty_ordered": r[4],
                    "item_status": r[5],
                }
                for r in cov_rows[:MAX_EXAMPLES_PER_ANOMALY]
            ],
        }
    return [], {}


def anomaly_scan(
    db: Path | str,
    tables: Sequence[v2.TableEntry],
    question: str,
    report_date: str | dt.date | None,
    *,
    include_inactive_stock: bool = True,
) -> list[v2.PrimitiveResult]:
    """Scan tables generically for date-order, status-date, inactive, and order-gap anomalies."""
    q_tokens = v2._domain_tokens(question)
    status_cache: dict[tuple[str, str], dict[str, int]] = {}

    # First identify all workflow/orders tables so inventory tables can anti-join against them
    order_tables: list[tuple[v2.TableEntry, v2.ColumnInfo, list[str]]] = []
    results: list[v2.PrimitiveResult] = []
    # Deduplicate reorder-gap scan per file by preferring the primary inventory table
    inv_tables_by_file: dict[str, v2.TableEntry] = {}
    for entry in tables:
        qty_cols = [c for c in entry.columns if "quantity" in c.roles]
        thr_cols = [c for c in entry.columns if "threshold" in c.roles]
        if v2._pick_threshold_qty_column(qty_cols) is not None and thr_cols:
            fkey = entry.file or entry.table_name
            prev = inv_tables_by_file.get(fkey)
            if prev is None or entry.row_count > prev.row_count:
                inv_tables_by_file[fkey] = entry

    primary_inv_names = {e.table_name for e in inv_tables_by_file.values()}

    with _ro_conn(db) as conn:
        for entry in tables:
            st_col, counts = _is_orders_like_table(conn, entry, cache=status_cache)
            if st_col is not None:
                open_vals = [v for v in counts if v.lower() in _OPEN_STATUS_VALUES]
                if open_vals:
                    order_tables.append((entry, st_col, open_vals))

        for entry in tables:
            rep_date = v2._resolve_report_date(report_date, entry)
            rep_iso = rep_date.isoformat()
            disp = v2.display_name(entry.file or entry.table_name, entry.sheet, question=question)
            matched = tuple(v2._table_query_overlap(entry, q_tokens, question))

            facts: list[v2.Fact] = []
            metrics: dict[str, Any] = {"display_name": disp}

            # 2a. Row-level date-order violations
            do_facts, do_details = _scan_date_order_anomalies(conn, entry, disp)
            if do_facts:
                facts.extend(do_facts)
                metrics["date_order_anomalies"] = do_details

            # 2b & 2c. Completed-future and open-overdue status-date anomalies
            sd_facts, sd_info = _scan_status_date_anomalies(
                conn, entry, disp, rep_iso, status_cache=status_cache
            )
            if sd_facts:
                facts.extend(sd_facts)
                metrics["status_date_anomalies"] = sd_info

            # 2d. Inactive/discontinued items holding stock (only when enabled)
            if include_inactive_stock and (
                entry.table_name in primary_inv_names or not primary_inv_names
            ):
                inact_facts, inact_info = _scan_inactive_stock(
                    conn, entry, disp, status_cache=status_cache
                )
                if inact_facts:
                    facts.extend(inact_facts)
                    metrics["inactive_stock"] = inact_info

            # 2e. Threshold items vs open orders anti-join (primary inventory table per file)
            if entry.table_name in primary_inv_names and order_tables:
                gap_facts, gap_info = _scan_reorder_order_gaps(
                    conn, entry, order_tables, disp, status_cache=status_cache
                )
                if gap_facts:
                    facts.extend(gap_facts)
                    metrics["reorder_order_gap"] = gap_info

            if facts:
                results.append(
                    v2.PrimitiveResult(
                        primitive="anomaly_scan",
                        table_name=entry.table_name,
                        file=entry.file,
                        sheet=entry.sheet,
                        report_date=rep_iso,
                        row_count=entry.row_count,
                        facts=tuple(facts),
                        metrics=metrics,
                        matched_tokens=matched,
                    )
                )

    return results


# ---------------------------------------------------------------------------
# Primitive 3 adapter: All-entity cross-file conflict scan -> PrimitiveResult
# ---------------------------------------------------------------------------


def conflict_scan_pack(
    db: Path | str,
    question: str,
    *,
    allowed_files: Sequence[str] | None = None,
    report_date: str = "",
    max_conflicts: int = 8,
) -> list[v2.PrimitiveResult]:
    """Run all-entity cross-file conflict scan and wrap results as a ``PrimitiveResult``."""
    from voice_pipeline import doc_conflict as dc

    ranked = dc.scan_all_conflicts_ranked(
        db,
        allowed_files=allowed_files,
        max_conflicts=max_conflicts,
    )
    if not ranked:
        return []

    facts: list[v2.Fact] = []
    all_files: list[str] = []
    conflict_metrics: list[dict[str, Any]] = []

    for conflict, field_count in ranked:
        if len(conflict.values) < 2:
            continue
        file_a_raw = conflict.values[0][0]
        val_a = conflict.values[0][2]
        # Pick second distinct value
        file_b_raw = conflict.values[1][0]
        val_b = conflict.values[1][2]
        norm_a = dc._norm_value(val_a)
        for fn, _, rv in conflict.values[1:]:
            if dc._norm_value(rv) != norm_a:
                file_b_raw = fn
                val_b = rv
                break

        disp_a = v2.display_name(file_a_raw, "", question=question)
        disp_b = v2.display_name(file_b_raw, "", question=question)
        for fraw in (file_a_raw, file_b_raw):
            if fraw and fraw not in all_files:
                all_files.append(fraw)

        field_note = f"{field_count} differing fields" if field_count > 1 else "1 differing field"
        text = (
            f"Cross-file conflict on {conflict.attribute} for {conflict.entity} ({field_note}; "
            f"record mismatch, lower operational impact than expired stock or ordering gaps): "
            f"{disp_a} says {val_a}, {disp_b} says {val_b}"
        )
        nums = (float(field_count),)
        ents = (conflict.entity, conflict.attribute, disp_a, disp_b, val_a, val_b)
        facts.append(
            v2.Fact(
                kind="conflict_scan",
                text=text,
                numbers=nums,
                entities=ents,
                relevance=3.0,
                magnitude=float(field_count),
                role="conflict",
                source_file=file_a_raw,
                source_label=f"{disp_a} vs {disp_b}",
                covered_files=tuple(dict.fromkeys(f for f in (file_a_raw, file_b_raw) if f)),
            )
        )
        conflict_metrics.append(
            {
                "entity": conflict.entity,
                "attribute": conflict.attribute,
                "field_count": field_count,
                "sources": [
                    {"file": file_a_raw, "label": disp_a, "value": val_a},
                    {"file": file_b_raw, "label": disp_b, "value": val_b},
                ],
            }
        )

    if not facts:
        return []

    lead_file = all_files[0] if all_files else ""
    extra = tuple(all_files[1:]) if len(all_files) > 1 else ()
    return [
        v2.PrimitiveResult(
            primitive="conflict_scan",
            table_name="cross_file_conflicts",
            file=lead_file,
            sheet="Cross-File Conflicts",
            report_date=report_date,
            row_count=len(facts),
            facts=tuple(facts),
            metrics={"conflicts": conflict_metrics},
            matched_tokens=("conflict",),
            extra_files=extra,
        )
    ]
