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
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SHEET_SQL_ENV = "VOICE_AGENT_RAG_SHEET_SQL"
_OFF_VALUES = frozenset({"0", "false", "off", "no"})

SPREADSHEET_EXTENSIONS = frozenset({".xlsx", ".xlsm", ".csv", ".tsv", ".xls"})
MIN_TABLE_DATA_ROWS = 5
MAX_SAMPLE_VALUES = 5
MAX_DISTINCT_VALUES = 12
DEFAULT_MAX_SQL_ROWS = 50
DEFAULT_SQL_TIMEOUT_S = 2.0
_PROGRESS_STEP_INTERVAL = 10_000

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
    return " ".join(str(val).split())


def _format_number(val: float) -> str:
    cleaned = float(f"{val:.12g}")
    if cleaned.is_integer() and abs(cleaned) < 1e15:
        return str(int(cleaned))
    if 1e-6 <= abs(cleaned) < 1e15:
        return f"{cleaned:.10f}".rstrip("0").rstrip(".")
    return str(cleaned)


def _classify_cell(val: Any) -> tuple[str, Any]:
    """Classify one raw cell as ``(kind, normalized_value)``."""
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
        if col.distinct_values is not None:
            vals = ", ".join(repr(v) for v in col.distinct_values)
            lines.append(f"  - {disp} ({orig!r}, {col.sqltype}): distinct=[{vals}]")
        else:
            samples = ", ".join(repr(v) for v in col.sample_values)
            lines.append(f"  - {disp} ({orig!r}, {col.sqltype}): samples=[{samples}]")
    return "\n".join(lines)


def _grid_to_sheet_table(
    raw_grid: Sequence[Sequence[Any]],
    *,
    rel_key: str,
    sheet_name: str,
    table_name: str,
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
    if not any(h.strip() for h in raw_headers):
        return None

    col_names = sanitise_column_names(raw_headers)
    n_rows = len(data_rows)
    col_values: list[list[Any]] = []
    col_schemas: list[ColumnSchema] = []

    for pos, c_idx in enumerate(active_cols):
        classified = [_classify_cell(r[c_idx] if c_idx < len(r) else None) for r in data_rows]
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

        col_values.append(typed_vals)
        col_schemas.append(
            ColumnSchema(
                column=col_names[pos],
                original_header=raw_headers[pos],
                sqltype=sqltype,
                sqlite_type=sqlite_type,
                sample_values=tuple(samples),
                distinct_values=distinct_tuple,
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
            }
            for cs in col_schemas
        ],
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
    )


def _extract_xlsx_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str],
    today: dt.date | None = None,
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
            tname = make_table_name(rel_key, title, existing_tables)
            tbl = _grid_to_sheet_table(grid, rel_key=rel_key, sheet_name=title, table_name=tname)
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
) -> list[SheetTable]:
    raw_text = file_path.read_text(encoding="utf-8", errors="replace")
    grid = [list(row) for row in csv.reader(io.StringIO(raw_text), delimiter=delimiter)]
    sheet_name = Path(rel_key).stem
    tname = make_table_name(rel_key, sheet_name, existing_tables)
    tbl = _grid_to_sheet_table(grid, rel_key=rel_key, sheet_name=sheet_name, table_name=tname)
    if tbl is None:
        return []
    existing_tables.add(tname)
    return [tbl]


def _extract_xls_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str],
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
        tbl = _grid_to_sheet_table(grid, rel_key=rel_key, sheet_name=sheet.name, table_name=tname)
        if tbl is not None:
            existing_tables.add(tname)
            tables.append(tbl)
    return tables


def extract_workbook_tables(
    file_path: Path,
    rel_key: str,
    *,
    existing_tables: set[str] | None = None,
    today: dt.date | None = None,
) -> list[SheetTable]:
    """Extract typed tables and schema cards from one spreadsheet file."""
    used = set(existing_tables) if existing_tables is not None else set()
    ext = file_path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        return _extract_xlsx_tables(file_path, rel_key, existing_tables=used, today=today)
    if ext == ".csv":
        return _extract_csv_tables(file_path, rel_key, existing_tables=used, delimiter=",")
    if ext == ".tsv":
        return _extract_csv_tables(file_path, rel_key, existing_tables=used, delimiter="\t")
    if ext == ".xls":
        return _extract_xls_tables(file_path, rel_key, existing_tables=used)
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
) -> list[SheetTable]:
    """Extract tables from ``file_path`` and write them into ``sheets_db``."""
    if file_path.suffix.lower() not in SPREADSHEET_EXTENSIONS:
        return []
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
        tables = extract_workbook_tables(file_path, rel_key, existing_tables=existing, today=today)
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
            cards.append(
                {
                    "table_name": str(table_name),
                    "rel_key": str(rel_key),
                    "sheet_name": str(sheet_name),
                    "row_count": int(row_count),
                    "columns": parsed.get("columns", []),
                    "card_text": str(card_text),
                }
            )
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


def run_readonly_sql(
    db_path: Path | str,
    sql: str,
    *,
    max_rows: int = DEFAULT_MAX_SQL_ROWS,
    timeout_s: float = DEFAULT_SQL_TIMEOUT_S,
) -> SqlResult:
    """Validate and execute one read-only SQL query against ``db_path``."""
    cleaned = validate_readonly_sql(sql)
    conn = open_readonly_connection(db_path)
    deadline = time.monotonic() + max(0.05, float(timeout_s))

    def _progress() -> int:
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(_progress, _PROGRESS_STEP_INTERVAL)
    try:
        cur = conn.execute(cleaned)
        columns = [str(d[0]) for d in (cur.description or ())]
        fetched = cur.fetchmany(max_rows)
        rows = [tuple(r) for r in fetched]
        row_count = len(rows)
        truncated = False
        if row_count == max_rows:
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
