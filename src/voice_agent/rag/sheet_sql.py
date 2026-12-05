"""Typed SQLite side tables, schema cards, and read-only SQL runner for spreadsheets.

Ticket 390b: spreadsheet data is stored in ``<corpus_db>.sheets.db`` (never in the
main corpus DB) with 390a-computed formula values, inferred column types, and a
per-table/column catalog (``sheet_cards``, ``sheet_columns``). Queries are validated
to a single read-only ``SELECT``/``WITH`` and run on a ``mode=ro`` connection with
``PRAGMA query_only = ON`` and a 2-second progress-handler timeout.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sqlite3
import time
import unicodedata
import warnings
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from voice_agent.rag import zipguard

SHEET_SQL_ENV = "VOICE_AGENT_RAG_SHEET_SQL"
_OFF_VALUES = frozenset({"0", "false", "off", "no"})
_FLAG_ON = frozenset({"1", "true", "on", "yes"})

#: ticket 406 flags (both default OFF; flag-off behaviour is byte-identical).
SHEET_DATES_ENV = "DOC_SHEET_DATES"
AGG_ROUTE_ENV = "DOC_AGG_ROUTE"

#: the row cap for pure aggregate SELECTs when ``DOC_AGG_ROUTE`` is on: the
#: 50-row cap bounds row-DETAIL reads, not aggregate results (which are one
#: row per group and can legitimately run past 50 groups).
AGGREGATE_MAX_SQL_ROWS = 500

SPREADSHEET_EXTENSIONS = frozenset({".xlsx", ".xlsm", ".csv", ".tsv", ".xls"})
SQL_TABLE_EXTENSIONS = SPREADSHEET_EXTENSIONS | {".docx"}
MIN_TABLE_DATA_ROWS = 5
MAX_SAMPLE_VALUES = 5
MAX_DISTINCT_VALUES = 12
DEFAULT_MAX_SQL_ROWS = 50
DEFAULT_SQL_TIMEOUT_S = 2.0
_PROGRESS_STEP_INTERVAL = 10_000
_DOCX_MAX_XML_BYTES = 50 * 1024 * 1024
_DOCX_MAX_FILE_BYTES = 64 * 1024 * 1024
_DOCX_MAX_GRID_SPAN = 64
_DOCX_MAX_EXPLICIT_HEADER_ROWS = 5
_DOCX_SKIP_TAGS = frozenset({"txbxContent", "del", "moveFrom", "instrText"})

_NA_SENTINELS = frozenset(
    {
        "n/a",
        "na",
        "null",
        "none",
        "-",
        "--",
        "#n/a",
        "#div/0!",
        "#value!",
        "#ref!",
        "#name?",
        "#num!",
    }
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUM_STR_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")

# ticket 406 (DOC_SHEET_DATES): common real-world date formats, normalised to
# ISO YYYY-MM-DD at ingest.
_SLASH_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")  # M/D/YY, M/D/YYYY
_YEAR_FIRST_SLASH_DATE_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")  # YYYY/M/D
_MON_DATE_RE = re.compile(
    r"^(\d{1,2})([- ])([A-Za-z]{3,9})\.?\2(\d{4})$"
)  # D-Mon-YYYY / DD Mon YYYY
_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_EXCEL_EPOCH = dt.date(1899, 12, 30)
_EXCEL_MAX_SERIAL = 2_958_465  # 9999-12-31 in the 1900 system
#: a column of Excel serials is a date column only when the header says so
#: (never guess a date out of a plain number column).
_DATE_HEADER_RE = re.compile(r"\bdate(s)?\b", re.IGNORECASE)

SQLITE_KEYWORDS: frozenset[str] = frozenset(
    {
        "ABORT",
        "ACTION",
        "ADD",
        "AFTER",
        "ALL",
        "ALTER",
        "ALWAYS",
        "ANALYZE",
        "AND",
        "AS",
        "ASC",
        "ATTACH",
        "AUTOINCREMENT",
        "BEFORE",
        "BEGIN",
        "BETWEEN",
        "BY",
        "CASCADE",
        "CASE",
        "CAST",
        "CHECK",
        "COLLATE",
        "COLUMN",
        "COMMIT",
        "CONFLICT",
        "CONSTRAINT",
        "CREATE",
        "CROSS",
        "CURRENT",
        "CURRENT_DATE",
        "CURRENT_TIME",
        "CURRENT_TIMESTAMP",
        "DATABASE",
        "DEFAULT",
        "DEFERRABLE",
        "DEFERRED",
        "DELETE",
        "DESC",
        "DETACH",
        "DISTINCT",
        "DO",
        "DROP",
        "EACH",
        "ELSE",
        "END",
        "ESCAPE",
        "EXCEPT",
        "EXCLUDE",
        "EXCLUSIVE",
        "EXISTS",
        "EXPLAIN",
        "FAIL",
        "FALSE",
        "FILTER",
        "FIRST",
        "FOLLOWING",
        "FOR",
        "FOREIGN",
        "FROM",
        "FULL",
        "GENERATED",
        "GLOB",
        "GROUP",
        "GROUPS",
        "HAVING",
        "IF",
        "IGNORE",
        "IMMEDIATE",
        "IN",
        "INDEX",
        "INDEXED",
        "INITIALLY",
        "INNER",
        "INSERT",
        "INSTEAD",
        "INTERSECT",
        "INTO",
        "IS",
        "ISNULL",
        "JOIN",
        "KEY",
        "LAST",
        "LEFT",
        "LIKE",
        "LIMIT",
        "MATCH",
        "MATERIALIZED",
        "NATURAL",
        "NO",
        "NOT",
        "NOTHING",
        "NOTNULL",
        "NULL",
        "NULLS",
        "OF",
        "OFFSET",
        "ON",
        "OR",
        "ORDER",
        "OTHERS",
        "OUTER",
        "OVER",
        "PARTITION",
        "PLAN",
        "PRAGMA",
        "PRECEDING",
        "PRIMARY",
        "QUERY",
        "RAISE",
        "RANGE",
        "RECURSIVE",
        "REFERENCES",
        "REGEXP",
        "REINDEX",
        "RELEASE",
        "RENAME",
        "REPLACE",
        "RESTRICT",
        "RETURNING",
        "RIGHT",
        "ROLLBACK",
        "ROW",
        "ROWS",
        "SAVEPOINT",
        "SELECT",
        "SET",
        "TABLE",
        "TEMP",
        "TEMPORARY",
        "THEN",
        "TIES",
        "TO",
        "TRANSACTION",
        "TRIGGER",
        "TRUE",
        "UNBOUNDED",
        "UNION",
        "UNIQUE",
        "UPDATE",
        "USING",
        "VACUUM",
        "VALUES",
        "VIEW",
        "VIRTUAL",
        "WHEN",
        "WHERE",
        "WINDOW",
        "WITH",
        "WITHOUT",
    }
)

_FORBIDDEN_SQL_KEYWORDS: frozenset[str] = frozenset(
    {
        "ALTER",
        "ANALYZE",
        "ATTACH",
        "BEGIN",
        "COMMIT",
        "CREATE",
        "DELETE",
        "DETACH",
        "DROP",
        "EXPLAIN",
        "INSERT",
        "LOAD_EXTENSION",
        "PRAGMA",
        "REINDEX",
        "RELEASE",
        "REPLACE",
        "ROLLBACK",
        "SAVEPOINT",
        "TRUNCATE",
        "UPDATE",
        "UPSERT",
        "VACUUM",
    }
)


class SqlValidationError(ValueError):
    """Raised when a SQL query violates read-only single-SELECT rules."""


@dataclass(frozen=True)
class ColumnSchema:
    """Inferred metadata and sample/distinct values for one spreadsheet column."""

    column: str
    original_header: str
    sqltype: str
    sqlite_type: str
    sample_values: tuple[Any, ...]
    distinct_values: tuple[str, ...] | None
    #: ticket 406 (DOC_SHEET_DATES): min/max ISO dates of a DATE column
    #: (both None when the flag is off, so flag-off cards are byte-identical).
    date_min: str | None = None
    date_max: str | None = None


@dataclass(frozen=True)
class SheetTable:
    """Parsed tabular sheet ready to load into ``<corpus_db>.sheets.db``."""

    table_name: str
    rel_key: str
    sheet_name: str
    row_count: int
    columns: tuple[ColumnSchema, ...]
    rows: tuple[tuple[Any, ...], ...]
    card_json: str
    card_text: str
    #: ticket 406 (DOC_SHEET_DATES): the workbook's stated report date
    #: (ISO YYYY-MM-DD) when it has one; None when absent or flag off.
    report_date: str | None = None


@dataclass(frozen=True)
class SqlResult:
    """Bounded result of running one validated read-only SQL query."""

    sql: str
    columns: list[str]
    rows: list[tuple[Any, ...]]
    row_count: int
    truncated: bool
    matched_names: list[str]


def sheet_sql_enabled() -> bool:
    """Return True unless ``VOICE_AGENT_RAG_SHEET_SQL`` explicitly disables it."""
    return os.environ.get(SHEET_SQL_ENV, "").strip().lower() not in _OFF_VALUES


def sheet_dates_enabled() -> bool:
    """ticket 406: True when ``DOC_SHEET_DATES`` is explicitly enabled (default OFF)."""
    return os.environ.get(SHEET_DATES_ENV, "").strip().lower() in _FLAG_ON


def agg_route_enabled() -> bool:
    """ticket 406: True when ``DOC_AGG_ROUTE`` is explicitly enabled (default OFF)."""
    return os.environ.get(AGG_ROUTE_ENV, "").strip().lower() in _FLAG_ON


def _two_digit_year(yy: int) -> int:
    """Excel's two-digit pivot: 30-99 -> 1930-1999, 00-29 -> 2000-2029."""
    return 1900 + yy if yy >= 30 else 2000 + yy


def parse_date_text(text: str) -> str | None:
    """Normalise one text value to ISO ``YYYY-MM-DD`` (ticket 406).

    Supported: ISO ``YYYY-MM-DD`` (already ok), ``M/D/YY`` and ``M/D/YYYY``
    (month first), ``YYYY/M/D``, and ``D-Mon-YYYY`` / ``DD Mon YYYY``
    (Jan..Dec, full or abbreviated, case-insensitive). Returns ``None`` when
    the value is not a parseable date - the raw text is kept, never guessed.
    """
    t = " ".join(str(text).split())
    if _ISO_DATE_RE.match(t):
        try:
            return dt.date.fromisoformat(t).isoformat()
        except ValueError:
            return None
    m = _SLASH_DATE_RE.match(t)
    if m is not None:
        year_s = m.group(3)
        year = _two_digit_year(int(year_s)) if len(year_s) == 2 else int(year_s)
        try:
            return dt.date(year, int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            return None
    m = _YEAR_FIRST_SLASH_DATE_RE.match(t)
    if m is not None:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    m = _MON_DATE_RE.match(t)
    if m is not None:
        month = _MONTH_NAMES.get(m.group(3).lower())
        if month is None:
            return None
        try:
            return dt.date(int(m.group(4)), month, int(m.group(1))).isoformat()
        except ValueError:
            return None
    return None


def serial_to_iso_date(val: int | float) -> str | None:
    """Convert an Excel 1900-system date serial (epoch 1899-12-30) to ISO
    ``YYYY-MM-DD`` (ticket 406). Returns ``None`` when the value is not a date
    serial (out of range, non-finite, or not a number)."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    if not math.isfinite(float(val)):
        return None
    s = int(math.floor(float(val)))
    if s < 1 or s > _EXCEL_MAX_SERIAL:
        return None
    if s < 60:
        return (dt.date(1899, 12, 31) + dt.timedelta(days=s)).isoformat()
    if s == 60:
        return "1900-02-28"
    return (_EXCEL_EPOCH + dt.timedelta(days=s)).isoformat()


def sheets_db_path(corpus_db: Path | str) -> Path:
    """Return the side SQLite path ``<corpus_db>.sheets.db``."""
    p = Path(corpus_db)
    return p.with_name(f"{p.name}.sheets.db")


def is_sql_keyword(name: str) -> bool:
    """Return True if ``name`` is a reserved/known SQLite keyword."""
    return name.strip().upper() in SQLITE_KEYWORDS


def sanitise_identifier(raw: str) -> str:
    """Convert an arbitrary label into ASCII snake_case."""
    normalized = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    camel_split = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", normalized)
    slug = re.sub(r"[^a-z0-9]+", "_", camel_split.lower()).strip("_")
    return slug


def sanitise_column_name(header: Any, col_index: int) -> str:
    """Sanitise one header cell to snake_case; empty headers become ``col_<n>``."""
    if header is None:
        return f"col_{col_index}"
    raw = str(header).strip()
    if not raw:
        return f"col_{col_index}"
    slug = sanitise_identifier(raw)
    if not slug:
        return f"col_{col_index}"
    if slug[0].isdigit():
        return f"col_{slug}"
    return slug


def sanitise_column_names(headers: Sequence[Any]) -> list[str]:
    """Sanitise a header row to collision-safe snake_case names (``_2``, ``_3``, ...)."""
    used: set[str] = set()
    out: list[str] = []
    for idx, hdr in enumerate(headers, start=1):
        base = sanitise_column_name(hdr, idx)
        name = base
        suffix = 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        out.append(name)
    return out


def quote_identifier(name: str, *, always: bool = False) -> str:
    """Double-quote ``name`` when ``always`` is True, or if it is a SQL keyword/non-simple."""
    if not always and not is_sql_keyword(name) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    return '"' + name.replace('"', '""') + '"'


def make_table_name(
    rel_key: str,
    sheet_name: str,
    existing: set[str] | frozenset[str] = frozenset(),
) -> str:
    """Build a collision-safe ``t_<file_stem>__<sheet>`` table name."""
    stem = sanitise_identifier(Path(rel_key).stem) or "sheet"
    sheet = sanitise_identifier(sheet_name) or "data"
    base = f"t_{stem}__{sheet}"
    name = base
    suffix = 2
    while name in existing:
        name = f"{base}_{suffix}"
        suffix += 1
    return name


def _is_blank(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return not val.strip()
    return False


_FLOAT_NOISE_RE = re.compile(r"^-?\d+\.\d{9,}$")


def _format_cell_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if not math.isfinite(val):
            return ""
        if val.is_integer() and abs(val) < 1e15:
            return str(int(val))
        return _format_number(val)
    if isinstance(val, dt.datetime):
        if val.hour == 0 and val.minute == 0 and val.second == 0 and val.microsecond == 0:
            return val.date().isoformat()
        return val.isoformat(sep=" ")
    if isinstance(val, dt.date):
        return val.isoformat()
    if isinstance(val, dt.time):
        return val.isoformat()
    text = " ".join(str(val).split())
    # a REAL that a UNION/CAST turned into text carries float noise (4102995.3700000001):
    # 9+ decimals is never data, so show the shortest 6-decimal form
    if _FLOAT_NOISE_RE.match(text):
        rounded = f"{round(float(text), 6):.6f}".rstrip("0").rstrip(".")
        return rounded or "0"
    return text


def _format_number(val: float) -> str:
    cleaned = float(f"{val:.12g}")
    if cleaned.is_integer() and abs(cleaned) < 1e15:
        return str(int(cleaned))
    if 1e-6 <= abs(cleaned) < 1e15:
        return f"{cleaned:.10f}".rstrip("0").rstrip(".")
    return str(cleaned)


def _classify_cell(val: Any, parse_date_texts: bool = False) -> tuple[str, Any]:
    """Classify one raw cell as ``(kind, normalized_value)``.

    ``parse_date_texts`` (ticket 406, ``DOC_SHEET_DATES``) additionally parses
    common real-world date formats (``M/D/YY``, ``M/D/YYYY``, ``YYYY/M/D``,
    ``D-Mon-YYYY`` / ``DD Mon YYYY``) into ISO dates; unparseable values stay
    raw text (no guessing). Flag off: behaviour is byte-identical to before.
    """
    if val is None:
        return ("blank", None)
    if isinstance(val, bool):
        return ("text", "TRUE" if val else "FALSE")
    if isinstance(val, int):
        return ("int", val)
    if isinstance(val, float):
        if not math.isfinite(val):
            return ("blank", None)
        if val.is_integer() and abs(val) < 1e15:
            return ("int", int(val))
        return ("real", float(val))
    if isinstance(val, dt.datetime):
        if val.hour == 0 and val.minute == 0 and val.second == 0 and val.microsecond == 0:
            return ("date", val.date().isoformat())
        return ("date", val.isoformat(sep=" "))
    if isinstance(val, dt.date):
        return ("date", val.isoformat())
    if isinstance(val, dt.time):
        return ("text", val.isoformat())

    text = " ".join(str(val).split())
    if not text:
        return ("blank", None)
    if text.lower() in _NA_SENTINELS:
        return ("sentinel", text)
    if _ISO_DATE_RE.match(text):
        try:
            return ("date", dt.date.fromisoformat(text).isoformat())
        except ValueError:
            return ("text", text)
    if parse_date_texts:
        iso = parse_date_text(text)
        if iso is not None:
            return ("date", iso)
    if _NUM_STR_RE.match(text):
        compact = text.replace(",", "")
        unsigned = compact.lstrip("+-")
        int_part = unsigned.split(".", 1)[0]
        # Keep leading-zero codes like "0042" as text rather than stripping zeros.
        if len(int_part) > 1 and int_part.startswith("0"):
            return ("text", text)
        try:
            if "." in compact:
                num = float(compact)
                if math.isfinite(num):
                    return ("real", num)
            else:
                return ("int", int(compact))
        except ValueError:
            pass
    return ("text", text)


def _looks_numeric_header(val: Any) -> bool:
    kind, _ = _classify_cell(val)
    return kind in ("int", "real")


def _find_header_index(rows: Sequence[Sequence[Any]]) -> int | None:
    if len(rows) < MIN_TABLE_DATA_ROWS + 1:
        return None
    sample_widths = [sum(1 for c in r if not _is_blank(c)) for r in rows[:20]]
    max_width = max((len(r) for r in rows), default=0)
    if max_width == 0:
        return None
    if max_width == 1:
        first = rows[0][0] if rows[0] else None
        if isinstance(first, str) and first.strip() and not _looks_numeric_header(first):
            return 0 if len(first.strip()) <= 100 else None
        return None

    typical_width = max(sample_widths) if sample_widths else max_width
    limit = min(15, len(rows) - MIN_TABLE_DATA_ROWS)
    for idx in range(limit):
        row = rows[idx]
        filled = sum(1 for c in row if not _is_blank(c))
        if filled >= 2 and filled * 2 >= typical_width:
            return idx
    return None


def _numeric_header_over_data(
    header_row: Sequence[Any], data_rows: Sequence[Sequence[Any]]
) -> bool:
    """True when the candidate header holds a number over numeric data (a key/value
    row, not a header). A row of year numbers (two or more, all 1900..2100) stays a header."""
    numeric = [
        (c_idx, kind, val)
        for c_idx, cell in enumerate(header_row)
        for kind, val in [_classify_cell(cell)]
        if kind in ("int", "real")
    ]
    if not numeric:
        return False
    years = [val for _, kind, val in numeric if kind == "int" and 1900 <= val <= 2100]
    if len(years) == len(numeric) and len(years) >= 2:
        return False
    return any(
        _classify_cell(row[c_idx] if c_idx < len(row) else None)[0] in ("int", "real")
        for c_idx, _, _ in numeric
        for row in data_rows
    )


def _build_card_text(
    table_name: str,
    rel_key: str,
    sheet_name: str,
    row_count: int,
    columns: Sequence[ColumnSchema],
) -> str:
    lines = [
        f"Table: {table_name} (file: {rel_key}, sheet: {sheet_name}, rows: {row_count})",
        "Columns:",
    ]
    for col in columns:
        disp = quote_identifier(col.column)
        orig = col.original_header or col.column
        # ticket 406: date columns carry their ISO range (populated only when
        # DOC_SHEET_DATES is on, so flag-off card text is byte-identical).
        date_note = ""
        if col.sqltype == "DATE" and col.date_min is not None and col.date_max is not None:
            date_note = f"; min={col.date_min}, max={col.date_max}; dates are ISO YYYY-MM-DD"
        if col.distinct_values is not None:
            vals = ", ".join(repr(v) for v in col.distinct_values)
            lines.append(f"  - {disp} ({orig!r}, {col.sqltype}): distinct=[{vals}]{date_note}")
        else:
            samples = ", ".join(repr(v) for v in col.sample_values)
            lines.append(f"  - {disp} ({orig!r}, {col.sqltype}): samples=[{samples}]{date_note}")
    return "\n".join(lines)


def _grid_to_sheet_table(
    raw_grid: Sequence[Sequence[Any]],
    *,
    rel_key: str,
    sheet_name: str,
    table_name: str,
    normalize_dates: bool = False,
    report_date: str | None = None,
) -> SheetTable | None:
    non_empty: list[list[Any]] = []
    for raw_row in raw_grid:
        row = list(raw_row)
        while row and _is_blank(row[-1]):
            row.pop()
        if any(not _is_blank(c) for c in row):
            non_empty.append(row)

    header_idx = _find_header_index(non_empty)
    if header_idx is None:
        return None

    header_row = non_empty[header_idx]
    data_rows = non_empty[header_idx + 1 :]
    headerless = _numeric_header_over_data(header_row, data_rows)
    if headerless:
        header_row = []
        data_rows = non_empty[header_idx:]
    if len(data_rows) < MIN_TABLE_DATA_ROWS:
        return None

    max_cols = max(len(header_row), *(len(r) for r in data_rows))
    active_cols: list[int] = []
    for c_idx in range(max_cols):
        has_hdr = c_idx < len(header_row) and not _is_blank(header_row[c_idx])
        has_data = any(c_idx < len(r) and not _is_blank(r[c_idx]) for r in data_rows)
        if has_hdr or has_data:
            active_cols.append(c_idx)
    if not active_cols:
        return None

    raw_headers = [
        _format_cell_text(header_row[c]) if c < len(header_row) else "" for c in active_cols
    ]
    if headerless and len(active_cols) == 2:
        raw_headers = ["label", "value"]
    if not headerless and not any(h.strip() for h in raw_headers):
        return None

    col_names = sanitise_column_names(raw_headers)
    n_rows = len(data_rows)
    col_values: list[list[Any]] = []
    col_schemas: list[ColumnSchema] = []

    for pos, c_idx in enumerate(active_cols):
        classified = [
            _classify_cell(r[c_idx] if c_idx < len(r) else None, parse_date_texts=normalize_dates)
            for r in data_rows
        ]
        kinds = {k for k, _ in classified if k not in ("blank", "sentinel")}
        # ticket 406: a date-ish column of Excel serials (the header says
        # "date") - convert the numeric values to ISO dates. A plain number
        # column without a date header is never touched.
        if (
            normalize_dates
            and kinds
            and kinds <= {"int", "real", "date"}
            and _DATE_HEADER_RE.search(raw_headers[pos] or "") is not None
        ):
            reclassified: list[tuple[str, Any]] = []
            for kind, val in classified:
                if kind in ("int", "real"):
                    iso = serial_to_iso_date(val)
                    if iso is not None:
                        reclassified.append(("date", iso))
                        continue
                reclassified.append((kind, val))
            classified = reclassified
            kinds = {k for k, _ in classified if k not in ("blank", "sentinel")}
        if not kinds:
            sqltype = "TEXT"
            sqlite_type = "TEXT"
        elif kinds == {"int"}:
            sqltype = "INTEGER"
            sqlite_type = "INTEGER"
        elif kinds <= {"int", "real"}:
            sqltype = "REAL"
            sqlite_type = "REAL"
        elif kinds == {"date"}:
            sqltype = "DATE"
            sqlite_type = "TEXT"
        else:
            sqltype = "TEXT"
            sqlite_type = "TEXT"

        typed_vals: list[Any] = []
        for kind, val in classified:
            if kind == "blank":
                typed_vals.append(None)
            elif kind == "sentinel":
                typed_vals.append(val if sqltype == "TEXT" else None)
            elif sqltype == "INTEGER":
                typed_vals.append(int(val))
            elif sqltype == "REAL":
                typed_vals.append(float(val))
            elif sqltype == "DATE":
                typed_vals.append(str(val))
            else:
                if kind in ("int", "real"):
                    typed_vals.append(_format_cell_text(val))
                else:
                    typed_vals.append(str(val))

        samples: list[Any] = []
        seen_samples: set[Any] = set()
        distinct_text: set[str] = set()
        for v in typed_vals:
            if v is None:
                continue
            if v not in seen_samples:
                seen_samples.add(v)
                if len(samples) < MAX_SAMPLE_VALUES:
                    samples.append(v)
            if sqltype == "TEXT":
                distinct_text.add(str(v))

        distinct_tuple: tuple[str, ...] | None = None
        if sqltype == "TEXT" and len(distinct_text) <= MAX_DISTINCT_VALUES:
            distinct_tuple = tuple(sorted(distinct_text))

        # ticket 406: ISO min/max for DATE columns (only when the flag is on).
        col_date_min: str | None = None
        col_date_max: str | None = None
        if normalize_dates and sqltype == "DATE":
            date_vals = [str(v) for v in typed_vals if v is not None]
            if date_vals:
                col_date_min = min(date_vals)
                col_date_max = max(date_vals)

        col_values.append(typed_vals)
        col_schemas.append(
            ColumnSchema(
                column=col_names[pos],
                original_header=raw_headers[pos],
                sqltype=sqltype,
                sqlite_type=sqlite_type,
                sample_values=tuple(samples),
                distinct_values=distinct_tuple,
                date_min=col_date_min,
                date_max=col_date_max,
            )
        )

    rows_out = tuple(
        tuple(col_values[c][r] for c in range(len(active_cols))) for r in range(n_rows)
    )
    card_payload = {
        "table_name": table_name,
        "file": rel_key,
        "sheet": sheet_name,
        "row_count": n_rows,
        "columns": [
            {
                "column": cs.column,
                "original_header": cs.original_header,
                "sqltype": cs.sqltype,
                "sample_values": list(cs.sample_values),
                "distinct_values": list(cs.distinct_values)
                if cs.distinct_values is not None
                else None,
                **(
                    {
                        "date_min": cs.date_min,
                        "date_max": cs.date_max,
                    }
                    if normalize_dates and cs.sqltype == "DATE"
                    else {}
                ),
            }
            for cs in col_schemas
        ],
        **({"report_date": report_date} if normalize_dates and report_date else {}),
    }
    card_text = _build_card_text(table_name, rel_key, sheet_name, n_rows, col_schemas)
    return SheetTable(
        table_name=table_name,
        rel_key=rel_key,
        sheet_name=sheet_name,
        row_count=n_rows,
        columns=tuple(col_schemas),
        rows=rows_out,
        card_json=json.dumps(card_payload, separators=(",", ":")),
        card_text=card_text,
        report_date=report_date if normalize_dates else None,
    )


def _extract_xlsx_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str],
    today: dt.date | None = None,
    normalize_dates: bool = False,
) -> list[SheetTable]:
    import openpyxl  # type: ignore[import-untyped]

    raw_bytes = file_path.read_bytes()
    wb_val = None
    wb_form = None
    overlay = None
    tables: list[SheetTable] = []

    try:
        wb_val = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        if os.environ.get("VOICE_AGENT_RAG_XLSX_FORMULAS", "1").strip() != "0":
            from voice_agent.rag import xlsx_formulas

            if xlsx_formulas.has_uncached_formulas(raw_bytes):
                wb_form = openpyxl.load_workbook(
                    io.BytesIO(raw_bytes), read_only=True, data_only=False
                )
                overlay = xlsx_formulas.evaluate_workbook(
                    wb_form, wb_val, today=today or dt.date.today()
                )
                wb_form.close()
                wb_form = None

        grids: dict[str, list[list[Any]]] = {}
        for ws in wb_val.worksheets:
            title = str(ws.title)
            grid: list[list[Any]] = []
            for r_idx, row_vals in enumerate(
                ws.iter_rows(min_row=1, min_col=1, values_only=True), start=1
            ):
                row_list = list(row_vals)
                if overlay is not None:
                    for c_idx, cell_val in enumerate(row_list, start=1):
                        if cell_val is None:
                            computed = overlay.get((title, r_idx, c_idx))
                            if computed is not None:
                                row_list[c_idx - 1] = computed
                while row_list and _is_blank(row_list[-1]):
                    row_list.pop()
                grid.append(row_list)
            grids[title] = grid

        # ticket 406: the workbook's stated report date (a "Report Date" /
        # "As of" / "Generated" label in the first 15 rows), for the loop's
        # date prompt; None when the workbook has none or the flag is off.
        report_date: str | None = None
        if normalize_dates:
            from voice_agent.rag import xlsx_formulas

            detected = xlsx_formulas._detect_report_date(grids)
            if detected is not None:
                report_date = detected.isoformat()

        for title, grid in grids.items():
            tname = make_table_name(rel_key, title, existing_tables)
            tbl = _grid_to_sheet_table(
                grid,
                rel_key=rel_key,
                sheet_name=title,
                table_name=tname,
                normalize_dates=normalize_dates,
                report_date=report_date,
            )
            if tbl is not None:
                existing_tables.add(tname)
                tables.append(tbl)
    finally:
        if wb_form is not None:
            wb_form.close()
        if wb_val is not None:
            wb_val.close()

    return tables


def _extract_csv_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str],
    delimiter: str = ",",
    normalize_dates: bool = False,
) -> list[SheetTable]:
    raw_text = file_path.read_text(encoding="utf-8", errors="replace")
    grid = [list(row) for row in csv.reader(io.StringIO(raw_text), delimiter=delimiter)]
    sheet_name = Path(rel_key).stem
    tname = make_table_name(rel_key, sheet_name, existing_tables)
    tbl = _grid_to_sheet_table(
        grid,
        rel_key=rel_key,
        sheet_name=sheet_name,
        table_name=tname,
        normalize_dates=normalize_dates,
    )
    if tbl is None:
        return []
    existing_tables.add(tname)
    return [tbl]


def _extract_xls_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str],
    normalize_dates: bool = False,
) -> list[SheetTable]:
    import xlrd  # type: ignore[import-untyped]

    wb = xlrd.open_workbook(file_contents=file_path.read_bytes(), on_demand=True)
    tables: list[SheetTable] = []
    for idx in range(wb.nsheets):
        sheet = wb.sheet_by_index(idx)
        grid: list[list[Any]] = []
        for r in range(sheet.nrows):
            row: list[Any] = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    dt_tuple = xlrd.xldate_as_tuple(cell.value, wb.datemode)
                    row.append(dt.datetime(*dt_tuple))
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    row.append(bool(cell.value))
                elif cell.ctype == xlrd.XL_CELL_EMPTY:
                    row.append(None)
                else:
                    row.append(cell.value)
            grid.append(row)
        tname = make_table_name(rel_key, sheet.name, existing_tables)
        tbl = _grid_to_sheet_table(
            grid,
            rel_key=rel_key,
            sheet_name=sheet.name,
            table_name=tname,
            normalize_dates=normalize_dates,
        )
        if tbl is not None:
            existing_tables.add(tname)
            tables.append(tbl)
    return tables


def _docx_local(tag: str) -> str:
    """Return the local XML element name without namespace URI."""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _docx_attr(elem: ET.Element, name: str) -> str | None:
    """Read an XML attribute by exact or local name."""
    direct = elem.get(name)
    if direct is not None:
        return direct
    for key, val in elem.attrib.items():
        if _docx_local(key) == name:
            return val
    return None


def _docx_nonneg_int(raw_val: str | None) -> int | None:
    """Parse an ASCII non-negative integer attribute, returning None if invalid."""
    if raw_val is None:
        return None
    stripped = raw_val.strip()
    if not stripped or not stripped.isascii() or not stripped.isdigit():
        return None
    return int(stripped)


def _docx_select_alt_branch(node: ET.Element) -> ET.Element | None:
    """Return ``mc:Choice`` if present, otherwise ``mc:Fallback``."""
    fallback: ET.Element | None = None
    for child in node:
        local = _docx_local(child.tag)
        if local == "Choice":
            return child
        if local == "Fallback" and fallback is None:
            fallback = child
    return fallback


def _docx_paragraph_text(p_node: ET.Element) -> str:
    """Join all ``w:t`` runs inside a ``w:p`` paragraph with normalized whitespace."""
    parts: list[str] = []
    stack: list[ET.Element] = list(reversed(list(p_node)))
    while stack:
        elem = stack.pop()
        local = _docx_local(elem.tag)
        if local in _DOCX_SKIP_TAGS or local in ("pPr", "tbl"):
            continue
        if local == "AlternateContent":
            branch = _docx_select_alt_branch(elem)
            if branch is not None:
                stack.append(branch)
            continue
        if local == "t":
            if elem.text:
                parts.append(elem.text)
            continue
        if local in ("tab", "br", "cr"):
            parts.append(" ")
            continue
        stack.extend(reversed(list(elem)))
    return " ".join("".join(parts).split())


def _docx_cell_text(tc_node: ET.Element) -> str:
    """Extract cell text by joining paragraphs inside ``w:tc`` with a single space."""
    para_texts: list[str] = []
    stack: list[ET.Element] = list(reversed(list(tc_node)))
    while stack:
        elem = stack.pop()
        local = _docx_local(elem.tag)
        if local in _DOCX_SKIP_TAGS or local in ("tcPr", "tbl"):
            continue
        if local == "AlternateContent":
            branch = _docx_select_alt_branch(elem)
            if branch is not None:
                stack.append(branch)
            continue
        if local == "p":
            text = _docx_paragraph_text(elem)
            if text:
                para_texts.append(text)
            continue
        stack.extend(reversed(list(elem)))
    return " ".join(para_texts).strip()


def _docx_collect_rows(tbl_node: ET.Element) -> list[ET.Element]:
    """Collect ``w:tr`` rows of ``tbl_node`` iteratively without entering nested tables."""
    tr_nodes: list[ET.Element] = []
    stack: list[ET.Element] = list(reversed(list(tbl_node)))
    while stack:
        elem = stack.pop()
        local = _docx_local(elem.tag)
        if local in _DOCX_SKIP_TAGS or local in ("tblPr", "tblGrid", "tbl"):
            continue
        if local == "AlternateContent":
            branch = _docx_select_alt_branch(elem)
            if branch is not None:
                stack.append(branch)
            continue
        if local == "tr":
            tr_nodes.append(elem)
            continue
        stack.extend(reversed(list(elem)))
    return tr_nodes


def _docx_row_cells(tr_node: ET.Element) -> tuple[bool, int, list[ET.Element]]:
    """Return ``(is_tbl_header, grid_before, tc_nodes)`` for one ``w:tr``."""
    is_tbl_header = False
    grid_before = 0
    for child in tr_node:
        if _docx_local(child.tag) != "trPr":
            continue
        for prop in child:
            local = _docx_local(prop.tag)
            if local == "tblHeader":
                val = (_docx_attr(prop, "val") or "").strip().lower()
                is_tbl_header = val not in _OFF_VALUES
            elif local == "gridBefore":
                parsed = _docx_nonneg_int(_docx_attr(prop, "val"))
                if parsed is not None:
                    grid_before = min(parsed, _DOCX_MAX_GRID_SPAN)

    tc_nodes: list[ET.Element] = []
    stack: list[ET.Element] = list(reversed(list(tr_node)))
    while stack:
        elem = stack.pop()
        local = _docx_local(elem.tag)
        if local in _DOCX_SKIP_TAGS or local == "trPr":
            continue
        if local == "AlternateContent":
            branch = _docx_select_alt_branch(elem)
            if branch is not None:
                stack.append(branch)
            continue
        if local == "tc":
            tc_nodes.append(elem)
            continue
        stack.extend(reversed(list(elem)))
    return is_tbl_header, grid_before, tc_nodes


def _docx_tc_props(tc_node: ET.Element) -> tuple[int, str | None]:
    """Return ``(grid_span, vmerge)`` from ``w:tcPr``."""
    grid_span = 1
    vmerge: str | None = None
    for child in tc_node:
        if _docx_local(child.tag) != "tcPr":
            continue
        for prop in child:
            local = _docx_local(prop.tag)
            if local == "gridSpan":
                parsed = _docx_nonneg_int(_docx_attr(prop, "val"))
                if parsed is not None and parsed >= 1:
                    grid_span = min(parsed, _DOCX_MAX_GRID_SPAN)
            elif local == "vMerge":
                val = (_docx_attr(prop, "val") or "").strip().lower()
                vmerge = "restart" if val == "restart" else "continue"
    return grid_span, vmerge


def _docx_table_to_grid(tbl_node: ET.Element) -> list[list[str]]:
    """Expand one ``w:tbl`` into a rectangular grid honoring ``gridSpan`` and ``vMerge``."""
    tr_nodes = _docx_collect_rows(tbl_node)
    if not tr_nodes:
        return []

    expanded_rows: list[list[str]] = []
    vmerge_state: list[str] = []
    explicit_hdr_count = 0
    header_run_active = True

    for tr_node in tr_nodes:
        is_tbl_header, grid_before, tc_nodes = _docx_row_cells(tr_node)
        if (
            header_run_active
            and is_tbl_header
            and explicit_hdr_count < _DOCX_MAX_EXPLICIT_HEADER_ROWS
        ):
            explicit_hdr_count += 1
        else:
            header_run_active = False

        row_cells = [""] * grid_before
        for col in range(min(grid_before, len(vmerge_state))):
            vmerge_state[col] = ""

        for tc_node in tc_nodes:
            grid_span, vmerge = _docx_tc_props(tc_node)
            cell_text = _docx_cell_text(tc_node)
            col_start = len(row_cells)
            needed = col_start + grid_span
            if len(vmerge_state) < needed:
                vmerge_state.extend([""] * (needed - len(vmerge_state)))
            for offset in range(grid_span):
                col = col_start + offset
                if vmerge == "continue":
                    val = vmerge_state[col] if vmerge_state[col] else cell_text
                else:
                    val = cell_text
                    vmerge_state[col] = val if vmerge == "restart" else ""
                row_cells.append(val)
        expanded_rows.append(row_cells)

    if explicit_hdr_count >= 2 and len(expanded_rows) > explicit_hdr_count:
        ncols = max((len(r) for r in expanded_rows), default=0)
        merged_header: list[str] = []
        for col in range(ncols):
            parts: list[str] = []
            for r_idx in range(explicit_hdr_count):
                row = expanded_rows[r_idx]
                cell = row[col] if col < len(row) else ""
                if cell and (not parts or parts[-1] != cell):
                    parts.append(cell)
            merged_header.append(" ".join(parts))
        return [merged_header, *expanded_rows[explicit_hdr_count:]]
    return expanded_rows


def _read_docx_document_xml(file_path: Path) -> ET.Element | None:
    """Boundedly read and parse ``word/document.xml`` from a ``.docx`` archive."""
    if not file_path.is_file():
        return None
    file_size = file_path.stat().st_size
    if file_size <= 0 or file_size > _DOCX_MAX_FILE_BYTES:
        return None
    raw_bytes = file_path.read_bytes()
    preflight_err = zipguard.preflight_zip(
        raw_bytes,
        label="docx",
        scan_xml_members=False,
        max_members=zipguard.MAX_ZIP_MEMBERS,
        max_member_bytes=_DOCX_MAX_XML_BYTES,
        max_total_bytes=zipguard.MAX_ZIP_TOTAL_BYTES,
        max_compression_ratio=zipguard.MAX_ZIP_COMPRESSION_RATIO,
        max_xml_depth=zipguard.MAX_DOCX_XML_DEPTH,
    )
    if preflight_err is not None:
        return None

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            doc_info: zipfile.ZipInfo | None = None
            for info in zf.infolist():
                if not info.is_dir() and info.filename == "word/document.xml":
                    doc_info = info
                    break
            if doc_info is None:
                return None
            doc_bytes = zipguard.read_member_bounded(
                zf, doc_info, _DOCX_MAX_XML_BYTES, keep=True, label="docx"
            )
    if zipguard.has_forbidden_xml_decl(doc_bytes):
        return None
    root, err = zipguard.parse_xml_bounded(doc_bytes, zipguard.MAX_DOCX_XML_DEPTH, label="docx")
    if err is not None or root is None:
        return None
    return root


def _extract_docx_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str],
    normalize_dates: bool = False,
) -> list[SheetTable]:
    """Extract typed tables from top-level ``w:tbl`` elements in a ``.docx`` file."""
    try:
        doc_root = _read_docx_document_xml(file_path)
    except Exception:
        return []

    if doc_root is None:
        return []

    body_node: ET.Element = doc_root
    for child in doc_root:
        if _docx_local(child.tag) == "body":
            body_node = child
            break

    tables: list[SheetTable] = []
    last_para_text = ""
    stack: list[ET.Element] = [body_node]
    while stack:
        node = stack.pop()
        local = _docx_local(node.tag)
        if local in _DOCX_SKIP_TAGS:
            continue
        if local == "AlternateContent":
            branch = _docx_select_alt_branch(node)
            if branch is not None:
                stack.append(branch)
            continue
        if local == "p":
            para_text = _docx_paragraph_text(node)
            if para_text:
                last_para_text = para_text
            continue
        if local == "tbl":
            grid = _docx_table_to_grid(node)
            if not grid:
                continue
            sheet_name = f"table_{len(tables) + 1}"
            tname = make_table_name(rel_key, sheet_name, existing_tables)
            tbl = _grid_to_sheet_table(
                grid,
                rel_key=rel_key,
                sheet_name=sheet_name,
                table_name=tname,
                normalize_dates=normalize_dates,
            )
            if tbl is not None:
                if last_para_text:
                    hint = last_para_text[:80].rstrip()
                    tbl = replace(tbl, card_text=f"{tbl.card_text}\nTable title hint: {hint}")
                existing_tables.add(tname)
                tables.append(tbl)
            continue
        stack.extend(reversed(list(node)))
    return tables


def extract_workbook_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str] | None = None,
    today: dt.date | None = None,
    normalize_dates: bool = False,
) -> list[SheetTable]:
    """Extract typed tables and schema cards from one spreadsheet file.

    ``normalize_dates`` (ticket 406, ``DOC_SHEET_DATES``) stores date-ish
    columns in ISO ``YYYY-MM-DD`` form (text formats + date-headed serial
    columns) and records the workbook's report date; default False keeps the
    pre-406 behaviour byte-identical.
    """
    used = set(existing_tables) if existing_tables is not None else set()
    ext = file_path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        return _extract_xlsx_tables(
            file_path, rel_key, existing_tables=used, today=today, normalize_dates=normalize_dates
        )
    if ext == ".csv":
        return _extract_csv_tables(
            file_path, rel_key, existing_tables=used, delimiter=",", normalize_dates=normalize_dates
        )
    if ext == ".tsv":
        return _extract_csv_tables(
            file_path,
            rel_key,
            existing_tables=used,
            delimiter="\t",
            normalize_dates=normalize_dates,
        )
    if ext == ".xls":
        return _extract_xls_tables(
            file_path, rel_key, existing_tables=used, normalize_dates=normalize_dates
        )
    if ext == ".docx":
        return _extract_docx_tables(
            file_path, rel_key, existing_tables=used, normalize_dates=normalize_dates
        )
    return []


def _ensure_catalog_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sheet_cards ("
        "table_name TEXT PRIMARY KEY, "
        "rel_key TEXT NOT NULL, "
        "sheet_name TEXT NOT NULL, "
        "row_count INTEGER NOT NULL, "
        "card_json TEXT NOT NULL, "
        "card_text TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sheet_columns ("
        '"table" TEXT NOT NULL, '
        '"column" TEXT NOT NULL, '
        "original_header TEXT NOT NULL, "
        "sqltype TEXT NOT NULL, "
        "sample_values TEXT NOT NULL, "
        "distinct_values TEXT, "
        'PRIMARY KEY ("table", "column"))'
    )


def remove_file_tables(sheets_db: Path | str, rel_key: str) -> None:
    """Remove all tables and catalog entries owned by ``rel_key``."""
    db_path = Path(sheets_db)
    if not db_path.exists():
        return
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "sheet_cards" not in tables:
            return
        old = [
            str(r[0])
            for r in conn.execute(
                "SELECT table_name FROM sheet_cards WHERE rel_key = ?", (rel_key,)
            ).fetchall()
        ]
        for tname in old:
            conn.execute(f"DROP TABLE IF EXISTS {quote_identifier(tname, always=True)}")
            if "sheet_columns" in tables:
                conn.execute('DELETE FROM sheet_columns WHERE "table" = ?', (tname,))
        conn.execute("DELETE FROM sheet_cards WHERE rel_key = ?", (rel_key,))
        conn.commit()
    finally:
        conn.close()


def has_file_tables(sheets_db: Path | str, rel_key: str) -> bool:
    """Return True if ``sheets_db`` already contains catalog rows for ``rel_key``."""
    db_path = Path(sheets_db)
    if not db_path.is_file():
        return False
    conn = open_readonly_connection(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sheet_cards'"
        ).fetchone()
        if row is None:
            return False
        hit = conn.execute(
            "SELECT 1 FROM sheet_cards WHERE rel_key = ? LIMIT 1", (rel_key,)
        ).fetchone()
        return hit is not None
    finally:
        conn.close()


def ingest_spreadsheet_file(
    sheets_db: Path | str,
    file_path: Path,
    rel_key: str,
    *,
    today: dt.date | None = None,
    normalize_dates: bool | None = None,
) -> list[SheetTable]:
    """Extract tables from ``file_path`` and write them into ``sheets_db``.

    ``normalize_dates`` (ticket 406): ``None`` (default) reads the
    ``DOC_SHEET_DATES`` env flag (default OFF); an explicit bool overrides it.
    """
    if file_path.suffix.lower() not in SQL_TABLE_EXTENSIONS:
        return []
    dates_on = sheet_dates_enabled() if normalize_dates is None else bool(normalize_dates)
    db_path = Path(sheets_db)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    remove_file_tables(db_path, rel_key)

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        _ensure_catalog_schema(conn)
        existing = {
            str(r[0]) for r in conn.execute("SELECT table_name FROM sheet_cards").fetchall()
        }
        tables = extract_workbook_tables(
            file_path, rel_key, existing_tables=existing, today=today, normalize_dates=dates_on
        )
        if not tables:
            conn.commit()
            return []

        for tbl in tables:
            col_defs = ", ".join(
                f"{quote_identifier(c.column, always=True)} {c.sqlite_type}" for c in tbl.columns
            )
            q_table = quote_identifier(tbl.table_name, always=True)
            conn.execute(f"DROP TABLE IF EXISTS {q_table}")
            conn.execute(f"CREATE TABLE {q_table} ({col_defs})")
            placeholders = ", ".join("?" for _ in tbl.columns)
            col_list = ", ".join(quote_identifier(c.column, always=True) for c in tbl.columns)
            conn.executemany(
                f"INSERT INTO {q_table} ({col_list}) VALUES ({placeholders})",
                tbl.rows,
            )
            conn.execute(
                "INSERT OR REPLACE INTO sheet_cards "
                "(table_name, rel_key, sheet_name, row_count, card_json, card_text) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    tbl.table_name,
                    tbl.rel_key,
                    tbl.sheet_name,
                    tbl.row_count,
                    tbl.card_json,
                    tbl.card_text,
                ),
            )
            for col in tbl.columns:
                conn.execute(
                    "INSERT OR REPLACE INTO sheet_columns "
                    '("table", "column", original_header, sqltype, '
                    "sample_values, distinct_values) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        tbl.table_name,
                        col.column,
                        col.original_header,
                        col.sqltype,
                        json.dumps(list(col.sample_values)),
                        json.dumps(list(col.distinct_values))
                        if col.distinct_values is not None
                        else None,
                    ),
                )
        conn.commit()
        return tables
    finally:
        conn.close()


def load_sheet_cards(sheets_db: Path | str) -> list[dict[str, Any]]:
    """Read all schema cards from ``sheets_db`` using a read-only connection."""
    db_path = Path(sheets_db)
    if not db_path.is_file():
        return []
    conn = open_readonly_connection(db_path)
    try:
        has_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sheet_cards'"
        ).fetchone()
        if has_tbl is None:
            return []
        rows = conn.execute(
            "SELECT table_name, rel_key, sheet_name, row_count, card_json, card_text "
            "FROM sheet_cards ORDER BY table_name"
        ).fetchall()
        cards: list[dict[str, Any]] = []
        for table_name, rel_key, sheet_name, row_count, card_json, card_text in rows:
            parsed: dict[str, Any] = {}
            with contextlib.suppress(ValueError, TypeError):
                loaded = json.loads(str(card_json))
                if isinstance(loaded, dict):
                    parsed = loaded
            entry: dict[str, Any] = {
                "table_name": str(table_name),
                "rel_key": str(rel_key),
                "sheet_name": str(sheet_name),
                "row_count": int(row_count),
                "columns": parsed.get("columns", []),
                "card_text": str(card_text),
            }
            # ticket 406: the workbook report date rides in card_json (added
            # only when DOC_SHEET_DATES was on at ingest) - key absent below
            # when it is not, so flag-off card dicts are unchanged.
            if parsed.get("report_date"):
                entry["report_date"] = str(parsed["report_date"])
            cards.append(entry)
        return cards
    finally:
        conn.close()


def _tokenize_sql(sql: str) -> list[tuple[str, str]]:
    """Scan SQL into ``(kind, value)`` tokens while rejecting unclosed quotes/comments.

    Comments are skipped (not returned) so ``/* */`` and ``--`` cannot hide statements.
    """
    tokens: list[tuple[str, str]] = []
    n = len(sql)
    i = 0
    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            nl = sql.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                raise SqlValidationError("unclosed block comment")
            i = end + 2
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            j = i + 1
            closed = False
            while j < n:
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:
                        j += 2
                        continue
                    closed = True
                    j += 1
                    break
                j += 1
            if not closed:
                raise SqlValidationError("unclosed quoted literal or identifier")
            kind = "string" if quote == "'" else "ident"
            tokens.append((kind, sql[i:j]))
            i = j
            continue
        if ch == "[":
            end = sql.find("]", i + 1)
            if end == -1:
                raise SqlValidationError("unclosed bracket identifier")
            tokens.append(("ident", sql[i : end + 1]))
            i = end + 1
            continue
        if ch == ";":
            tokens.append(("semi", ";"))
            i += 1
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            tokens.append(("word", sql[i:j]))
            i = j
            continue
        tokens.append(("other", ch))
        i += 1
    return tokens


def validate_readonly_sql(sql: str) -> str:
    """Validate that ``sql`` is a single read-only ``SELECT`` or ``WITH`` query."""
    if not isinstance(sql, str):
        raise SqlValidationError("SQL query must be a string")
    stripped = sql.strip()
    if not stripped:
        raise SqlValidationError("SQL query is empty")

    tokens = _tokenize_sql(stripped)
    if not tokens:
        raise SqlValidationError("SQL query has no statements")

    for idx, (kind, _) in enumerate(tokens):
        if kind == "semi":
            if idx != len(tokens) - 1:
                raise SqlValidationError("multiple SQL statements are not allowed")
            stripped = stripped.rstrip().rstrip(";").rstrip()

    non_semi = [(k, v) for k, v in tokens if k != "semi"]
    if not non_semi:
        raise SqlValidationError("SQL query has no statements")

    # Also reject a trailing semicolon followed by a comment (e.g. "SELECT 1; -- hide")
    if ";" in stripped:
        # Check if there is a semicolon outside quotes before any trailing comment.
        raw_semi_tokens = _tokenize_sql(stripped)
        if any(k == "semi" for k, _ in raw_semi_tokens):
            raise SqlValidationError("multiple SQL statements are not allowed")

    first_kind, first_val = non_semi[0]
    if first_kind != "word" or first_val.upper() not in ("SELECT", "WITH"):
        raise SqlValidationError("only SELECT or WITH read-only queries are allowed")

    for kind, val in non_semi:
        if kind == "word" and val.upper() in _FORBIDDEN_SQL_KEYWORDS:
            raise SqlValidationError(f"disallowed SQL keyword: {val.upper()}")

    return stripped


_COPIED_FIGURE_RE = re.compile(r"(?<![\w.])(?:\d{2,}\.\d{2,}|\d{6,})(?![\w.])")


def _select_list_texts(sql: str) -> list[str]:
    """The text of every ``SELECT ... FROM`` list of ``sql`` (string literals blanked out)."""
    blanked: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            blanked.append(" " * (j - i + 1))
            i = j + 1
            continue
        blanked.append(ch)
        i += 1
    flat = "".join(blanked)
    out: list[str] = []
    for m in re.finditer(r"\bSELECT\b", flat, re.IGNORECASE):
        depth = 0
        k = m.end()
        start = k
        while k < n:
            c = flat[k]
            if c == "(":
                depth += 1
            elif c == ")":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and re.match(r"\bFROM\b", flat[k:], re.IGNORECASE):
                break
            k += 1
        out.append(flat[start:k])
    return out


def require_table_read(sql: str) -> None:
    """Reject a query that echoes figures instead of computing them from a table.

    Qwen sealed run, sl-014: asked which store has more stock value, the model called
    ``SELECT '7-Eleven' AS store, 2727742.23 AS total ... UNION ALL SELECT 'Mighty Mart',
    3681388.25`` (figures copied from the schema cards into literals, then wrapped in a
    ``FROM <table> WHERE ...`` the second time round): the "result" only echoed them. A query
    must (a) contain a ``FROM`` clause and (b) carry no copied figure (a number with two or more
    integer digits and two or more decimals, or six or more digits) in a SELECT list;
    thresholds and keys in WHERE are fine.
    Raises :class:`SqlValidationError` with a repair message.
    """
    if not any(k == "word" and v.upper() == "FROM" for k, v in _tokenize_sql(sql)):
        raise SqlValidationError(
            "the query must read from one of the spreadsheet tables (a SELECT of literal "
            "values is not a computation): use FROM <table> with the table's columns"
        )
    for lst in _select_list_texts(sql):
        if _COPIED_FIGURE_RE.search(lst):
            raise SqlValidationError(
                "the SELECT list contains a figure copied into the query: compute every "
                "number from the table columns (SUM/COUNT/AVG over the table), do not type it"
            )


def open_readonly_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open ``db_path`` read-only with ``mode=ro`` and ``PRAGMA query_only = ON``."""
    p = Path(db_path)
    if not p.is_file():
        raise FileNotFoundError(f"sheets database not found: {p}")
    conn = sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    # SQLite quietly treats a double-quoted name that is NOT a column as a string literal, so
    # WHERE "Total Qty" = 0 (the original header instead of total_qty) compares two constants
    # and returns a confident wrong 0 (Gemini sealed run, sl-007). With DQS off the same
    # query raises "no such column" and the loop's one repair turn sees the real names.
    with contextlib.suppress(AttributeError, sqlite3.Error):
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
    return conn


def _extract_matched_names(columns: Sequence[str], rows: Sequence[tuple[Any, ...]]) -> list[str]:
    if not (1 <= len(rows) <= 10) or not columns:
        return []
    str_col: int | None = None
    for idx in range(len(columns)):
        if any(isinstance(r[idx], str) and r[idx].strip() for r in rows):
            str_col = idx
            break
    if str_col is None:
        return []
    seen: set[str] = set()
    names: list[str] = []
    for row in rows:
        val = row[str_col]
        if isinstance(val, str):
            clean = val.strip()
            if clean and clean not in seen:
                seen.add(clean)
                names.append(clean)
    return names


_SQL_AGG_FUNCS: frozenset[str] = frozenset({"COUNT", "SUM", "AVG", "MIN", "MAX"})


def _bare_column_name(tokens: list[tuple[str, str]]) -> str | None:
    """The bare name of a plain column reference (``x`` or ``t.x``), else None."""
    names = [t[1] for t in tokens if t[0] in ("word", "ident")]
    dots = sum(1 for t in tokens if t[0] == "other" and t[1] == ".")
    if len(tokens) != len(names) + dots or len(names) not in (1, 2):
        return None
    return names[-1].lower()


def is_pure_aggregate_sql(sql: str) -> bool:
    """ticket 406 (DOC_AGG_ROUTE): True when the outermost SELECT projects an
    AGGREGATE result only - every projection item is a COUNT/SUM/AVG/MIN/MAX
    call (optionally aliased) or a plain column that is a GROUP BY key, with
    at least one aggregate. No per-row detail: a bare ``SELECT x FROM t
    GROUP BY x`` or a subquery projection is NOT pure aggregate."""
    try:
        tokens = _tokenize_sql(sql)
    except SqlValidationError:
        return False
    depth = 0
    main_select = -1
    for i, (kind, val) in enumerate(tokens):
        if kind == "other":
            if val == "(":
                depth += 1
            elif val == ")":
                depth = max(0, depth - 1)
            continue
        if kind == "word" and depth == 0 and val.upper() == "SELECT":
            main_select = i
            break
    if main_select < 0:
        return False
    j = main_select + 1
    if j < len(tokens) and tokens[j][0] == "word" and tokens[j][1].upper() in ("DISTINCT", "ALL"):
        j += 1
    items: list[list[tuple[str, str]]] = [[]]
    k = j
    depth = 0
    while k < len(tokens):
        kind, val = tokens[k]
        if kind == "other":
            if val == "(":
                depth += 1
            elif val == ")":
                depth = max(0, depth - 1)
        if depth == 0:
            if kind == "other" and val == ",":
                items.append([])
                k += 1
                continue
            elif kind == "word" and val.upper() == "FROM":
                break
        items[-1].append((kind, val))
        k += 1
    if not items or any(not it for it in items):
        return False
    # GROUP BY keys (top level, bare or qualified names)
    group_keys: set[str] = set()
    d = 0
    in_group = False
    group_items: list[list[tuple[str, str]]] = []
    idx = k
    while idx < len(tokens):
        kind, val = tokens[idx]
        if kind == "other":
            if val == "(":
                d += 1
            elif val == ")":
                d = max(0, d - 1)
        if d == 0:
            if in_group:
                if kind == "word" and val.upper() in (
                    "HAVING",
                    "ORDER",
                    "LIMIT",
                    "OFFSET",
                    "WINDOW",
                ):
                    in_group = False
                elif kind == "other" and val == ",":
                    group_items.append([])
                    idx += 1
                    continue
                else:
                    group_items[-1].append((kind, val))
            elif (
                kind == "word"
                and val.upper() == "GROUP"
                and idx + 1 < len(tokens)
                and tokens[idx + 1][0] == "word"
                and tokens[idx + 1][1].upper() == "BY"
            ):
                in_group = True
                idx += 1
                group_items.append([])
        idx += 1
    for gi in group_items:
        name = _bare_column_name(gi)
        if name is not None:
            group_keys.add(name)
    has_agg = False
    for item in items:
        it = list(item)
        if (
            len(it) >= 3
            and it[-2][0] == "word"
            and it[-2][1].upper() == "AS"
            and it[-1][0] in ("word", "ident")
        ):
            it = it[:-2]  # explicit "AS alias"
        else:
            names = [t for t in it if t[0] in ("word", "ident")]
            dots = sum(1 for t in it if t[0] == "other" and t[1] == ".")
            if len(it) == len(names) + dots:  # pure name/dot sequence
                # implicit alias: the reference is ``x`` or ``t.x`` and exactly
                # one word follows it ("SELECT x y FROM t", "SELECT t.x y FROM t")
                if dots == 0 and len(it) == 2:
                    it = it[:1]
                elif dots == 1 and len(it) == 4 and it[1][1] == ".":
                    it = it[:3]
        if not it:
            return False
        first = it[0]
        if (
            first[0] == "word"
            and first[1].upper() in _SQL_AGG_FUNCS
            and len(it) >= 2
            and it[1][0] == "other"
            and it[1][1] == "("
        ):
            has_agg = True
            continue
        name = _bare_column_name(it)
        if name is None or name not in group_keys:
            return False
    return has_agg


def _catalog_columns(
    conn: sqlite3.Connection, tables: Sequence[str]
) -> dict[str, list[tuple[str, str]]]:
    """``{table: [(column, original_header), ...]}`` from ``sheet_columns`` ({} when absent)."""
    out: dict[str, list[tuple[str, str]]] = {}
    with contextlib.suppress(sqlite3.Error):
        for tbl in tables:
            rows = conn.execute(
                'SELECT "column", original_header FROM sheet_columns WHERE "table" = ?', (tbl,)
            ).fetchall()
            if rows:
                out[tbl] = [(str(c), str(h)) for c, h in rows]
    return out


def _tables_in_sql(conn: sqlite3.Connection, sql: str) -> list[str]:
    """The side-table names that appear as words in ``sql`` (case-insensitive)."""
    lowered = sql.lower()
    names: list[str] = []
    with contextlib.suppress(sqlite3.Error):
        for (name,) in conn.execute("SELECT table_name FROM sheet_cards").fetchall():
            if str(name).lower() in lowered:
                names.append(str(name))
    return names


def _resolve_header_identifiers(conn: sqlite3.Connection, sql: str) -> str:
    """Rewrite a double-quoted ORIGINAL spreadsheet header to the real column name.

    A model that saw the header ``Item Status`` writes ``WHERE "Item Status" = 'Reorder'``;
    the real column is ``item_status`` (Gemini sealed run, sl-008: the same wrong query was
    repeated until the loop stopped). A double-quoted name that is NOT a column of any
    table in the query but matches exactly one original header (case-insensitive) is
    replaced; everything else (real columns, ambiguous or unknown names, single-quoted
    strings) is left untouched. Returns ``sql`` unchanged when nothing matched.
    """
    if '"' not in sql:
        return sql
    cols = _catalog_columns(conn, _tables_in_sql(conn, sql))
    if not cols:
        return sql
    real = {c.casefold() for pairs in cols.values() for c, _ in pairs}
    by_header: dict[str, set[str]] = {}
    for pairs in cols.values():
        for col, header in pairs:
            by_header.setdefault(header.casefold().strip(), set()).add(col)
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i : j + 1])
            i = j + 1
            continue
        if ch == '"':
            j = i + 1
            while j < n:
                if sql[j] == '"':
                    if j + 1 < n and sql[j + 1] == '"':
                        j += 2
                        continue
                    break
                j += 1
            name = sql[i + 1 : j].replace('""', '"')
            key = name.casefold().strip()
            cand = by_header.get(key, set())
            if key not in real and len(cand) == 1:
                out.append(quote_identifier(next(iter(cand))))
            else:
                out.append(sql[i : j + 1])
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _column_hint(conn: sqlite3.Connection, sql: str, limit: int = 60) -> str:
    """One line naming the real columns (with the original header) of the tables in ``sql``."""
    parts: list[str] = []
    for tbl, pairs in _catalog_columns(conn, _tables_in_sql(conn, sql)).items():
        cols = ", ".join(
            c if c.replace("_", " ") == h.casefold().strip() else f"{c} (header: {h})"
            for c, h in pairs[:limit]
        )
        parts.append(f"{tbl}: {cols}")
    return " | ".join(parts)


def run_readonly_sql(
    db_path: Path | str,
    sql: str,
    *,
    max_rows: int = DEFAULT_MAX_SQL_ROWS,
    timeout_s: float = DEFAULT_SQL_TIMEOUT_S,
) -> SqlResult:
    """Validate and execute one read-only SQL query against ``db_path``.

    ticket 406 (DOC_AGG_ROUTE, default OFF): a PURE aggregate SELECT (no
    per-row detail) is not capped at ``max_rows`` - the cap bounds row-detail
    reads, not aggregate results. Flag off: every query is capped exactly as
    before.
    """
    cleaned = validate_readonly_sql(sql)
    effective_max_rows = max_rows
    if agg_route_enabled() and is_pure_aggregate_sql(cleaned):
        effective_max_rows = max(max_rows, AGGREGATE_MAX_SQL_ROWS)
    conn = open_readonly_connection(db_path)
    cleaned = _resolve_header_identifiers(conn, cleaned)
    deadline = time.monotonic() + max(0.05, float(timeout_s))

    def _progress() -> int:
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(_progress, _PROGRESS_STEP_INTERVAL)
    try:
        try:
            cur = conn.execute(cleaned)
        except sqlite3.OperationalError as exc:
            hint = _column_hint(conn, cleaned) if "no such column" in str(exc) else ""
            if hint:
                raise sqlite3.OperationalError(
                    f"{exc}. Use these exact column names: {hint}"
                ) from exc
            raise
        columns = [str(d[0]) for d in (cur.description or ())]
        fetched = cur.fetchmany(effective_max_rows)
        rows = [tuple(r) for r in fetched]
        row_count = len(rows)
        truncated = False
        if row_count == effective_max_rows:
            while True:
                extra = cur.fetchmany(1000)
                if not extra:
                    break
                truncated = True
                row_count += len(extra)
        matched_names = _extract_matched_names(columns, rows) if not truncated else []
        return SqlResult(
            sql=cleaned,
            columns=columns,
            rows=rows,
            row_count=row_count,
            truncated=truncated,
            matched_names=matched_names,
        )
    finally:
        conn.set_progress_handler(None, 0)
        conn.close()


def format_sql_result(result: SqlResult) -> str:
    """Format a :class:`SqlResult` concisely for the loop transcript."""
    header_line = f"SQL: {result.sql}"
    if result.truncated:
        count_line = f"row_count: {result.row_count} (showing first {len(result.rows)})"
    else:
        count_line = f"row_count: {result.row_count}"

    parts = [header_line, count_line]
    if result.matched_names:
        parts.append("matched_names: " + ", ".join(result.matched_names))
    if not result.columns or result.row_count == 0:
        parts.append("(no rows)")
        return "\n".join(parts)

    parts.append("| " + " | ".join(result.columns) + " |")
    parts.append("| " + " | ".join("---" for _ in result.columns) + " |")
    for row in result.rows:
        cells = [_format_cell_text(v) if v is not None else "NULL" for v in row]
        parts.append("| " + " | ".join(cells) + " |")
    return "\n".join(parts)
