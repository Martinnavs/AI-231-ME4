"""Evaluate uncached Excel formulas in ``.xlsx`` workbooks using ``openpyxl.formula.Tokenizer``.

Column patterns are normalised relative to each cell's row, compiled once per
distinct pattern, and evaluated in column/sheet topological dependency order
with aggregate and lookup caching so 1,500+ row workbooks finish well under 2 s
on a laptop or Raspberry Pi without ``eval``/``exec`` or external dependencies.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import math
import re
import zipfile
from collections import defaultdict
from collections.abc import Callable, ItemsView, Iterator, KeysView
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal
from xml.etree import ElementTree as ET

from openpyxl.formula import Tokenizer  # type: ignore[import-untyped]
from openpyxl.formula.tokenizer import Token, TokenizerError  # type: ignore[import-untyped]
from openpyxl.utils import (  # type: ignore[import-untyped]
    column_index_from_string,
    get_column_letter,
)

MAX_EXCEL_ROWS = 1_048_576
MAX_EXCEL_COLS = 16_384

_EXCEL_EPOCH = dt.date(1899, 12, 30)
_ISO_DATE_RE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?\s*$")
_INLINE_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_REPORT_DATE_LABEL_RE = re.compile(
    r"^(?:report\s+date|as\s+of(?:\s+date)?|generated(?:\s+on|\s+date)?)$"
)
_REPORT_DATE_INLINE_RE = re.compile(
    r"^(?:report\s+date|as\s+of(?:\s+date)?|generated(?:\s+on|\s+date)?)\b"
)
_CELL_REF_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)([1-9][0-9]*)$")
_COL_REF_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})$")
_ROW_REF_RE = re.compile(r"^(\$?)([1-9][0-9]*)$")
_NUMERIC_STR_RE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")

CellCoord = tuple[str, int, int]
RangeBounds = tuple[str, int, int, int, int]

SUPPORTED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "ABS",
        "AND",
        "AVERAGE",
        "AVERAGEIF",
        "AVERAGEIFS",
        "COUNT",
        "COUNTA",
        "COUNTIF",
        "COUNTIFS",
        "DATE",
        "DATEVALUE",
        "IF",
        "IFERROR",
        "INDEX",
        "LEFT",
        "LEN",
        "LOWER",
        "MATCH",
        "MAX",
        "MAXIFS",
        "MIN",
        "MINIFS",
        "NOT",
        "OR",
        "RIGHT",
        "ROUND",
        "SUM",
        "SUMIF",
        "SUMIFS",
        "SUMPRODUCT",
        "TODAY",
        "UPPER",
        "VLOOKUP",
    }
)


class _ExcelError(Exception):
    """Formula evaluation error corresponding to an Excel error value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _UnsupportedError(Exception):
    """Raised when a formula uses unsupported syntax, functions, or cycles."""


class _UncomputedDepError(Exception):
    """Raised when evaluation depends on an uncomputed formula cell."""


@dataclass(frozen=True)
class ColumnReport:
    """Summary of normalised formula patterns for a single worksheet column."""

    sheet: str
    col: int
    col_letter: str
    patterns: tuple[str, ...]
    row_count: int
    consistent: bool
    unsupported: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class UnsupportedPattern:
    """One unsupported formula pattern recorded during workbook evaluation."""

    sheet: str
    col: int
    col_letter: str
    pattern: str
    reason: str


@dataclass
class Overlay:
    """Computed formula values for uncached cells plus per-column evaluation report."""

    values: dict[CellCoord, Any]
    columns: list[ColumnReport]
    unsupported: list[UnsupportedPattern]
    today: dt.date
    today_source: Literal["workbook", "ingest"]

    def __getitem__(self, key: CellCoord) -> Any:
        return self.values[key]

    def __contains__(self, key: object) -> bool:
        return key in self.values

    def __iter__(self) -> Iterator[CellCoord]:
        return iter(self.values)

    def __len__(self) -> int:
        return len(self.values)

    def get(self, key: CellCoord, default: Any = None) -> Any:
        return self.values.get(key, default)

    def keys(self) -> KeysView[CellCoord]:
        return self.values.keys()

    def items(self) -> ItemsView[CellCoord, Any]:
        return self.values.items()

    @property
    def computed_count(self) -> int:
        return len(self.values)

    @property
    def unsupported_column_count(self) -> int:
        return len({(entry.sheet, entry.col) for entry in self.unsupported})


def _sheet_xml_has_uncached_formula(data: bytes) -> bool:
    """Return True if a worksheet XML byte stream contains any ``<f>`` without ``<v>``."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return False
    in_cell = False
    has_f = False
    has_v = False
    is_str_type = False
    for event, elem in ET.iterparse(io.BytesIO(data), events=("start", "end")):
        tag = elem.tag.rsplit("}", 1)[-1]
        if event == "start":
            if tag == "c":
                in_cell = True
                has_f = False
                has_v = False
                is_str_type = elem.attrib.get("t") == "str"
            elif in_cell and tag == "f":
                has_f = True
        else:
            if in_cell and tag == "v":
                if elem.text is not None or is_str_type:
                    has_v = True
            elif tag == "c":
                if has_f and not has_v:
                    return True
                in_cell = False
                elem.clear()
    return False


def has_uncached_formulas(raw_bytes: bytes) -> bool:
    """Return True if any worksheet in ``raw_bytes`` has a formula cell missing cached value."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            for name in zf.namelist():
                low = name.lower()
                if not (low.startswith("xl/worksheets/") and low.endswith(".xml")):
                    continue
                data = zf.read(name)
                if b"<f" not in data and b":f" not in data:
                    continue
                if _sheet_xml_has_uncached_formula(data):
                    return True
    except (zipfile.BadZipFile, OSError, ET.ParseError):
        return False
    return False


def _parse_iso_date_value(val: Any) -> dt.date | None:
    """Extract a ``datetime.date`` from a cell value if it is a date or ISO date string."""
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    if isinstance(val, str):
        match = _ISO_DATE_RE.match(val)
        if match is not None:
            try:
                parsed = dt.date.fromisoformat(match.group(1))
            except ValueError:
                return None
            if 1900 <= parsed.year <= 2100:
                return parsed
    return None


def _detect_report_date(sheet_grids: dict[str, list[list[Any]]]) -> dt.date | None:
    """Scan first 15 rows of sheets (Dashboard first) for a labelled report date."""
    ordered = sorted(
        sheet_grids.keys(),
        key=lambda title: 0 if "dashboard" in title.lower() else 1,
    )
    for title in ordered:
        grid = sheet_grids[title]
        for row in grid[:15]:
            ncols = len(row)
            for col_idx, cell_val in enumerate(row):
                if not isinstance(cell_val, str):
                    continue
                stripped = cell_val.strip()
                if not stripped:
                    continue
                low = re.sub(r"\s+", " ", stripped.lower()).rstrip(":").strip()
                if _REPORT_DATE_INLINE_RE.match(low) is not None:
                    inline_m = _INLINE_ISO_DATE_RE.search(stripped)
                    if inline_m is not None:
                        with contextlib.suppress(ValueError):
                            parsed = dt.date.fromisoformat(inline_m.group(1))
                            if 1900 <= parsed.year <= 2100:
                                return parsed
                if _REPORT_DATE_LABEL_RE.match(low) is None:
                    continue
                for offset in (1, 2):
                    if col_idx + offset >= ncols:
                        break
                    adj = row[col_idx + offset]
                    if adj is None or (isinstance(adj, str) and not adj.strip()):
                        continue
                    found = _parse_iso_date_value(adj)
                    if found is not None:
                        return found
                    break
    return None


def _clean_excel_number(value: int | float) -> int | float:
    """Round floats to Excel's 15 significant digits to suppress IEEE-754 drift."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if not math.isfinite(value):
        raise _ExcelError("#NUM!")
    if value == 0.0:
        return 0
    return float(f"{value:.15g}")


def _date_to_serial(d: dt.date) -> int:
    """Convert a Python date to an Excel 1900-system serial integer."""
    days = (d - _EXCEL_EPOCH).days
    return days - 1 if d < dt.date(1900, 3, 1) else days


def _serial_to_date(serial: int | float) -> dt.date:
    """Convert an Excel 1900-system date serial to ``datetime.date``."""
    if not math.isfinite(serial):
        raise _ExcelError("#NUM!")
    s = int(math.floor(serial))
    if s < 1 or s > 2_958_465:
        raise _ExcelError("#NUM!")
    if s < 60:
        return dt.date(1899, 12, 31) + dt.timedelta(days=s)
    if s == 60:
        return dt.date(1900, 2, 28)
    return _EXCEL_EPOCH + dt.timedelta(days=s)


def _coerce_date(val: Any) -> dt.date:
    """Coerce a date, datetime, ISO string, or Excel serial into ``datetime.date``."""
    if isinstance(val, _ExcelError):
        raise val
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    if isinstance(val, bool):
        raise _ExcelError("#VALUE!")
    if isinstance(val, (int, float)):
        return _serial_to_date(val)
    if isinstance(val, str):
        parsed = _parse_iso_date_value(val)
        if parsed is not None:
            return parsed
        s = val.strip()
        for fmt in ("%Y/%m/%d", "%d-%b-%Y", "%m/%d/%Y"):
            try:
                return dt.datetime.strptime(s, fmt).date()
            except ValueError:
                continue
        raise _ExcelError("#VALUE!")
    raise _ExcelError("#VALUE!")


def _to_number(val: Any) -> int | float:
    """Coerce a scalar Excel value into a number, raising ``_ExcelError`` on invalid text."""
    if isinstance(val, _ExcelError):
        raise val
    if val is None:
        return 0
    if isinstance(val, bool):
        return 1 if val else 0
    if isinstance(val, (int, float)):
        if not math.isfinite(val):
            raise _ExcelError("#NUM!")
        return val
    if isinstance(val, dt.datetime):
        return _date_to_serial(val.date())
    if isinstance(val, dt.date):
        return _date_to_serial(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return 0
        if _NUMERIC_STR_RE.match(s) is None:
            raise _ExcelError("#VALUE!")
        try:
            num: int | float = int(s) if ("." not in s and "e" not in s.lower()) else float(s)
        except ValueError as exc:
            raise _ExcelError("#VALUE!") from exc
        if not math.isfinite(num):
            raise _ExcelError("#NUM!")
        return num
    raise _ExcelError("#VALUE!")


def _to_bool(val: Any) -> bool:
    """Coerce a scalar Excel value into a boolean."""
    if isinstance(val, _ExcelError):
        raise val
    if val is None:
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        up = val.strip().upper()
        if up == "TRUE":
            return True
        if up == "FALSE":
            return False
        raise _ExcelError("#VALUE!")
    raise _ExcelError("#VALUE!")


def _to_text(val: Any) -> str:
    """Coerce a scalar Excel value into its string representation."""
    if isinstance(val, _ExcelError):
        raise val
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, dt.datetime):
        if val.hour == 0 and val.minute == 0 and val.second == 0 and val.microsecond == 0:
            return val.date().isoformat()
        return val.isoformat(sep=" ")
    if isinstance(val, dt.date):
        return val.isoformat()
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer() and abs(val) < 1e16:
            return str(int(val))
        return repr(val)
    return str(val)


def _as_date_or_none(val: Any) -> dt.date | None:
    """Return a ``dt.date`` if ``val`` is a date/datetime or an ISO date string."""
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    if isinstance(val, str):
        return _parse_iso_date_value(val)
    return None


def _is_real_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _compare_values(left: Any, right: Any, op: str) -> bool:
    """Compare two Excel values using ``=``, ``<>``, ``<``, ``<=``, ``>``, ``>=``."""
    if isinstance(left, _ExcelError):
        raise left
    if isinstance(right, _ExcelError):
        raise right

    if isinstance(left, (dt.date, dt.datetime)) or isinstance(right, (dt.date, dt.datetime)):
        ld = _as_date_or_none(left)
        rd = _as_date_or_none(right)
        if ld is not None and rd is not None:
            return _apply_cmp(ld, rd, op)
        if isinstance(left, (dt.date, dt.datetime)):
            left = _date_to_serial(left.date() if isinstance(left, dt.datetime) else left)
        if isinstance(right, (dt.date, dt.datetime)):
            right = _date_to_serial(right.date() if isinstance(right, dt.datetime) else right)

    if left is None and right is None:
        return op in ("=", "<=", ">=")
    if left is None:
        if isinstance(right, bool):
            left = False
        elif isinstance(right, str):
            left = ""
        else:
            left = 0
    elif right is None:
        if isinstance(left, bool):
            right = False
        elif isinstance(left, str):
            right = ""
        else:
            right = 0

    if isinstance(left, bool) and isinstance(right, bool):
        return _apply_cmp(left, right, op)
    if _is_real_number(left) and _is_real_number(right):
        return _apply_cmp(left, right, op)
    if isinstance(left, str) and isinstance(right, str):
        return _apply_cmp(left.lower(), right.lower(), op)

    def _rank(v: Any) -> int:
        if isinstance(v, bool):
            return 2
        if isinstance(v, str):
            return 1
        return 0

    return _apply_cmp(_rank(left), _rank(right), op)


def _apply_cmp(a: Any, b: Any, op: str) -> bool:
    if op == "=":
        return bool(a == b)
    if op == "<>":
        return bool(a != b)
    if op == "<":
        return bool(a < b)
    if op == "<=":
        return bool(a <= b)
    if op == ">":
        return bool(a > b)
    return bool(a >= b)


def _lookup_key(val: Any) -> Any:
    """Normalize a value into a hashable key for exact-match VLOOKUP / MATCH / COUNTIF."""
    if val is None:
        return ("none", None)
    if isinstance(val, bool):
        return ("bool", val)
    if isinstance(val, (int, float)):
        if not math.isfinite(val):
            return None
        return ("num", float(val))
    if isinstance(val, dt.datetime):
        return ("date", val.date())
    if isinstance(val, dt.date):
        return ("date", val)
    if isinstance(val, str):
        return ("str", val.lower())
    return ("other", str(val))


def _excel_wildcard_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile an Excel wildcard pattern (``*``, ``?``, ``~*``, ``~?``, ``~~``) to regex."""
    out: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "~" and i + 1 < n and pattern[i + 1] in ("*", "?", "~"):
            out.append(re.escape(pattern[i + 1]))
            i += 2
        elif ch == "*":
            out.append(".*")
            i += 1
        elif ch == "?":
            out.append(".")
            i += 1
        else:
            out.append(re.escape(ch))
            i += 1
    out.append("$")
    return re.compile("".join(out), re.IGNORECASE | re.DOTALL)


def _build_criteria_matcher(crit: Any) -> tuple[tuple[Any, ...], Callable[[Any], bool]]:
    """Return ``(cache_key, predicate)`` for COUNTIF/SUMIF/COUNTIFS/SUMIFS criteria."""
    if crit is None:
        return (("blank",), lambda v: v is None or v == "")
    if isinstance(crit, bool):
        return (("bool", crit), lambda v: isinstance(v, bool) and v is crit)
    if isinstance(crit, (int, float)):
        if not math.isfinite(crit):
            return (("invalid",), lambda _v: False)
        fval = float(crit)

        def _match_num(v: Any) -> bool:
            if _is_real_number(v):
                return float(v) == fval
            if isinstance(v, str) and _NUMERIC_STR_RE.match(v.strip()) is not None:
                try:
                    return float(v.strip()) == fval
                except ValueError:
                    return False
            return False

        return (("num", fval), _match_num)

    if isinstance(crit, (dt.date, dt.datetime)):
        d = crit.date() if isinstance(crit, dt.datetime) else crit
        return (("date", d), lambda v: _as_date_or_none(v) == d)

    if not isinstance(crit, str):
        return (("never",), lambda _v: False)

    op = ""
    rhs = crit
    for prefix in (">=", "<=", "<>", ">", "<", "="):
        if crit.startswith(prefix):
            op = prefix
            rhs = crit[len(prefix) :]
            break

    if op in ("", "=") and rhs == "":
        return (("eq_blank",), lambda v: v is None or v == "")
    if op == "<>" and rhs == "":
        return (("ne_blank",), lambda v: v is not None and v != "")

    if op in (">", ">=", "<", "<="):
        rhs_stripped = rhs.strip()
        if _NUMERIC_STR_RE.match(rhs_stripped) is not None:
            num_rhs = float(rhs_stripped)

            def _cmp_num(v: Any) -> bool:
                if _is_real_number(v):
                    return _apply_cmp(float(v), num_rhs, op)
                return False

            return (("op_num", op, num_rhs), _cmp_num)

        date_rhs = _parse_iso_date_value(rhs_stripped)
        if date_rhs is not None:

            def _cmp_date(v: Any) -> bool:
                vd = _as_date_or_none(v)
                return _apply_cmp(vd, date_rhs, op) if vd is not None else False

            return (("op_date", op, date_rhs), _cmp_date)

        low_rhs = rhs.lower()

        def _cmp_str(v: Any) -> bool:
            if isinstance(v, str):
                return _apply_cmp(v.lower(), low_rhs, op)
            return False

        return (("op_str", op, low_rhs), _cmp_str)

    negate = op == "<>"
    has_wildcard = False
    i = 0
    while i < len(rhs):
        if rhs[i] == "~" and i + 1 < len(rhs) and rhs[i + 1] in ("*", "?", "~"):
            i += 2
            continue
        if rhs[i] in ("*", "?"):
            has_wildcard = True
            break
        i += 1

    if has_wildcard:
        regex = _excel_wildcard_to_regex(rhs)

        def _match_wc(v: Any) -> bool:
            matched = isinstance(v, str) and regex.match(v) is not None
            return (not matched) if negate else matched

        return (("wc", negate, rhs.lower()), _match_wc)

    rhs_low = rhs.lower()
    rhs_num: float | None = None
    if _NUMERIC_STR_RE.match(rhs.strip()) is not None:
        with contextlib.suppress(ValueError):
            rhs_num = float(rhs.strip())
    rhs_date = _parse_iso_date_value(rhs.strip())

    def _match_eq(v: Any) -> bool:
        if isinstance(v, str):
            eq = v.lower() == rhs_low
        elif _is_real_number(v):
            eq = rhs_num is not None and float(v) == rhs_num
        elif isinstance(v, (dt.date, dt.datetime)):
            vd = v.date() if isinstance(v, dt.datetime) else v
            eq = rhs_date is not None and vd == rhs_date
        else:
            eq = False
        return (not eq) if negate else eq

    return (("eq", negate, rhs_low), _match_eq)


# ---------------------------------------------------------------------------
# AST nodes & parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _LiteralNode:
    value: Any


@dataclass(frozen=True)
class _ErrorNode:
    code: str


@dataclass(frozen=True)
class _CellRefNode:
    sheet: str
    col: int
    row_abs: bool
    row_val: int

    def resolve_row(self, eval_row: int) -> int:
        row = self.row_val if self.row_abs else (eval_row + self.row_val)
        if row < 1 or row > MAX_EXCEL_ROWS:
            raise _ExcelError("#REF!")
        return row


@dataclass(frozen=True)
class _RangeRefNode:
    sheet: str
    c1: int
    c2: int
    r1_abs: bool
    r1_val: int
    r2_abs: bool
    r2_val: int
    whole_col: bool = False
    whole_row: bool = False

    def resolve_bounds(
        self,
        eval_row: int,
        sheet_max_row: int,
        sheet_max_col: int,
    ) -> tuple[int, int, int, int]:
        if self.whole_col:
            return 1, self.c1, max(1, sheet_max_row), self.c2
        if self.whole_row:
            r1 = self.r1_val if self.r1_abs else (eval_row + self.r1_val)
            r2 = self.r2_val if self.r2_abs else (eval_row + self.r2_val)
            if r1 > r2:
                r1, r2 = r2, r1
            if r1 < 1 or r2 > MAX_EXCEL_ROWS:
                raise _ExcelError("#REF!")
            return r1, 1, r2, max(1, sheet_max_col)
        r1 = self.r1_val if self.r1_abs else (eval_row + self.r1_val)
        r2 = self.r2_val if self.r2_abs else (eval_row + self.r2_val)
        if r1 > r2:
            r1, r2 = r2, r1
        if r1 < 1 or r2 > MAX_EXCEL_ROWS:
            raise _ExcelError("#REF!")
        return r1, self.c1, r2, self.c2


@dataclass(frozen=True)
class _UnaryNode:
    op: str
    operand: _ExprNode


@dataclass(frozen=True)
class _PercentNode:
    operand: _ExprNode


@dataclass(frozen=True)
class _BinaryNode:
    op: str
    left: _ExprNode
    right: _ExprNode


@dataclass(frozen=True)
class _CallNode:
    name: str
    args: tuple[_ExprNode, ...]


_ExprNode = (
    _LiteralNode
    | _ErrorNode
    | _CellRefNode
    | _RangeRefNode
    | _UnaryNode
    | _PercentNode
    | _BinaryNode
    | _CallNode
)


def _split_sheet_prefix(
    raw: str,
    current_sheet: str,
    sheet_lookup: dict[str, str],
) -> tuple[str, str]:
    """Split ``Sheet!Ref`` or ``'Sheet Name'!Ref`` into ``(sheet_title, ref_part)``."""
    text = raw.strip()
    if text.startswith("'"):
        idx = 1
        n = len(text)
        buf: list[str] = []
        closed = False
        while idx < n:
            ch = text[idx]
            if ch == "'":
                if idx + 1 < n and text[idx + 1] == "'":
                    buf.append("'")
                    idx += 2
                    continue
                closed = True
                idx += 1
                break
            buf.append(ch)
            idx += 1
        if not closed or idx >= n or text[idx] != "!":
            raise _UnsupportedError(f"invalid sheet reference: {raw}")
        raw_sheet = "".join(buf)
        ref_part = text[idx + 1 :]
    elif "!" in text:
        raw_sheet, ref_part = text.split("!", 1)
    else:
        return current_sheet, text

    if "[" in raw_sheet or "]" in raw_sheet or ":" in raw_sheet:
        raise _UnsupportedError(f"external or 3D sheet reference: {raw}")
    resolved = sheet_lookup.get(raw_sheet.lower())
    if resolved is None:
        raise _UnsupportedError(f"unknown sheet: {raw_sheet}")
    return resolved, ref_part


def _parse_ref_token(
    raw: str,
    current_sheet: str,
    sheet_lookup: dict[str, str],
    formula_row: int,
) -> _CellRefNode | _RangeRefNode:
    """Parse an openpyxl ``OPERAND/RANGE`` token into a cell or range AST node."""
    sheet, ref_part = _split_sheet_prefix(raw, current_sheet, sheet_lookup)
    if ":" in ref_part:
        parts = ref_part.split(":")
        if len(parts) != 2:
            raise _UnsupportedError(f"unsupported range: {raw}")
        left_s, right_s = parts
        m1 = _CELL_REF_RE.match(left_s)
        m2 = _CELL_REF_RE.match(right_s)
        if m1 is not None and m2 is not None:
            c1 = int(column_index_from_string(m1.group(2).upper()))
            r1 = int(m1.group(4))
            c2 = int(column_index_from_string(m2.group(2).upper()))
            r2 = int(m2.group(4))
            if (
                c1 > MAX_EXCEL_COLS
                or c2 > MAX_EXCEL_COLS
                or r1 > MAX_EXCEL_ROWS
                or r2 > MAX_EXCEL_ROWS
            ):
                raise _UnsupportedError(f"reference out of bounds: {raw}")
            r1_abs = bool(m1.group(3))
            r2_abs = bool(m2.group(3))
            r1_val = r1 if r1_abs else (r1 - formula_row)
            r2_val = r2 if r2_abs else (r2 - formula_row)
            if c1 > c2:
                c1, c2 = c2, c1
            if r1 > r2 and r1_abs == r2_abs:
                r1_val, r2_val = r2_val, r1_val
            return _RangeRefNode(
                sheet=sheet,
                c1=c1,
                c2=c2,
                r1_abs=r1_abs,
                r1_val=r1_val,
                r2_abs=r2_abs,
                r2_val=r2_val,
            )

        mc1 = _COL_REF_RE.match(left_s)
        mc2 = _COL_REF_RE.match(right_s)
        if mc1 is not None and mc2 is not None:
            c1 = int(column_index_from_string(mc1.group(2).upper()))
            c2 = int(column_index_from_string(mc2.group(2).upper()))
            if c1 > MAX_EXCEL_COLS or c2 > MAX_EXCEL_COLS:
                raise _UnsupportedError(f"column out of bounds: {raw}")
            if c1 > c2:
                c1, c2 = c2, c1
            return _RangeRefNode(
                sheet=sheet,
                c1=c1,
                c2=c2,
                r1_abs=True,
                r1_val=1,
                r2_abs=True,
                r2_val=0,
                whole_col=True,
            )

        mr1 = _ROW_REF_RE.match(left_s)
        mr2 = _ROW_REF_RE.match(right_s)
        if mr1 is not None and mr2 is not None:
            r1 = int(mr1.group(2))
            r2 = int(mr2.group(2))
            if r1 > MAX_EXCEL_ROWS or r2 > MAX_EXCEL_ROWS:
                raise _UnsupportedError(f"row out of bounds: {raw}")
            r1_abs = bool(mr1.group(1))
            r2_abs = bool(mr2.group(1))
            return _RangeRefNode(
                sheet=sheet,
                c1=1,
                c2=0,
                r1_abs=r1_abs,
                r1_val=r1 if r1_abs else (r1 - formula_row),
                r2_abs=r2_abs,
                r2_val=r2 if r2_abs else (r2 - formula_row),
                whole_row=True,
            )

        raise _UnsupportedError(f"unsupported range reference: {raw}")

    mc = _CELL_REF_RE.match(ref_part)
    if mc is None:
        raise _UnsupportedError(f"unsupported reference or name: {raw}")
    col = int(column_index_from_string(mc.group(2).upper()))
    row = int(mc.group(4))
    if col > MAX_EXCEL_COLS or row > MAX_EXCEL_ROWS:
        raise _UnsupportedError(f"cell out of bounds: {raw}")
    row_abs = bool(mc.group(3))
    return _CellRefNode(
        sheet=sheet,
        col=col,
        row_abs=row_abs,
        row_val=row if row_abs else (row - formula_row),
    )


def _format_ref_endpoint(
    col_abs: str,
    col_letters: str,
    row_abs: str,
    row_num: int,
    orig_row: int,
    anchor_row: int,
) -> str:
    if row_abs:
        return f"{col_abs}{col_letters}${row_num}"
    shifted = row_num + (anchor_row - orig_row)
    if shifted >= 1:
        return f"{col_abs}{col_letters}{shifted}"
    return f"{col_abs}{col_letters}[{row_num - orig_row}]"


def _normalize_ref_token(raw: str, orig_row: int, anchor_row: int) -> str:
    """Normalize a cell/range reference token relative to ``anchor_row``."""
    text = raw.strip()
    prefix = ""
    ref_part = text
    if text.startswith("'"):
        idx = 1
        n = len(text)
        while idx < n:
            if text[idx] == "'":
                if idx + 1 < n and text[idx + 1] == "'":
                    idx += 2
                    continue
                idx += 1
                break
            idx += 1
        if idx < n and text[idx] == "!":
            prefix = text[: idx + 1]
            ref_part = text[idx + 1 :]
    elif "!" in text:
        bang = text.index("!")
        prefix = text[: bang + 1]
        ref_part = text[bang + 1 :]

    def _norm_single(part: str) -> str:
        m = _CELL_REF_RE.match(part)
        if m is not None:
            return _format_ref_endpoint(
                m.group(1),
                m.group(2).upper(),
                m.group(3),
                int(m.group(4)),
                orig_row,
                anchor_row,
            )
        mc = _COL_REF_RE.match(part)
        if mc is not None:
            return f"{mc.group(1)}{mc.group(2).upper()}"
        mr = _ROW_REF_RE.match(part)
        if mr is not None:
            r_abs = mr.group(1)
            r_num = int(mr.group(2))
            if r_abs:
                return f"${r_num}"
            shifted = r_num + (anchor_row - orig_row)
            return str(shifted) if shifted >= 1 else f"[{r_num - orig_row}]"
        return part

    if ":" in ref_part:
        sides = ref_part.split(":", 1)
        return f"{prefix}{_norm_single(sides[0])}:{_norm_single(sides[1])}"
    return f"{prefix}{_norm_single(ref_part)}"


def _normalize_tokens(items: list[Token], orig_row: int, anchor_row: int) -> str:
    """Produce a canonical normalised formula string from ``Tokenizer.items``."""
    parts: list[str] = ["="]
    for tok in items:
        if tok.type == Token.WSPACE:
            continue
        if tok.type == Token.OPERAND and tok.subtype == Token.RANGE:
            parts.append(_normalize_ref_token(tok.value, orig_row, anchor_row))
        elif (tok.type == Token.FUNC and tok.subtype == Token.OPEN) or (
            tok.type in (Token.OPERAND, Token.LITERAL) and tok.subtype == Token.LOGICAL
        ):
            parts.append(tok.value.upper())
        else:
            parts.append(tok.value)
    return "".join(parts)


@dataclass(frozen=True)
class _RowTemplate:
    """Fast-path template built from one formula's tokens for O(1) consistent-row checks."""

    trailing: str
    pieces: tuple[tuple[str, int], ...]

    def format_for_row(self, row: int, base_row: int) -> str | None:
        delta = row - base_row
        out: list[str] = []
        for before, orig_row in self.pieces:
            shifted = orig_row + delta
            if shifted < 1:
                return None
            out.append(before)
            out.append(str(shifted))
        out.append(self.trailing)
        return "".join(out)


def _build_row_template(items: list[Token]) -> _RowTemplate:
    """Build a string-reconstruction template preserving exact raw spacing."""
    pieces: list[tuple[str, int]] = []
    buf: list[str] = ["="]
    for tok in items:
        if tok.type == Token.OPERAND and tok.subtype == Token.RANGE:
            raw = tok.value
            prefix = ""
            ref_part = raw
            if raw.startswith("'"):
                idx = 1
                n = len(raw)
                while idx < n:
                    if raw[idx] == "'":
                        if idx + 1 < n and raw[idx + 1] == "'":
                            idx += 2
                            continue
                        idx += 1
                        break
                    idx += 1
                if idx < n and raw[idx] == "!":
                    prefix = raw[: idx + 1]
                    ref_part = raw[idx + 1 :]
            elif "!" in raw:
                bang = raw.index("!")
                prefix = raw[: bang + 1]
                ref_part = raw[bang + 1 :]

            def _emit_part(part: str) -> None:
                m = _CELL_REF_RE.match(part)
                if m is not None and not m.group(3):
                    buf.append(f"{m.group(1)}{m.group(2)}")
                    pieces.append(("".join(buf), int(m.group(4))))
                    buf.clear()
                    return
                mr = _ROW_REF_RE.match(part)
                if mr is not None and not mr.group(1):
                    pieces.append(("".join(buf), int(mr.group(2))))
                    buf.clear()
                    return
                buf.append(part)

            buf.append(prefix)
            if ":" in ref_part:
                left_s, right_s = ref_part.split(":", 1)
                _emit_part(left_s)
                buf.append(":")
                _emit_part(right_s)
            else:
                _emit_part(ref_part)
        else:
            buf.append(tok.value)
    return _RowTemplate(trailing="".join(buf), pieces=tuple(pieces))


class _FormulaParser:
    """Recursive-descent parser turning ``openpyxl`` tokens into an ``_ExprNode`` AST."""

    def __init__(
        self,
        tokens: list[Token],
        current_sheet: str,
        sheet_lookup: dict[str, str],
        formula_row: int,
    ) -> None:
        self.tokens = [t for t in tokens if t.type != Token.WSPACE]
        self.pos = 0
        self.current_sheet = current_sheet
        self.sheet_lookup = sheet_lookup
        self.formula_row = formula_row

    def _peek(self) -> Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse(self) -> _ExprNode:
        if not self.tokens:
            raise _UnsupportedError("empty formula")
        node = self._parse_cmp()
        if self.pos != len(self.tokens):
            raise _UnsupportedError(f"unexpected trailing token: {self.tokens[self.pos].value}")
        return node

    def _parse_cmp(self) -> _ExprNode:
        node = self._parse_concat()
        while (
            (tok := self._peek()) is not None
            and tok.type == Token.OP_IN
            and tok.value
            in (
                "=",
                "<>",
                "<",
                "<=",
                ">",
                ">=",
            )
        ):
            self._advance()
            right = self._parse_concat()
            node = _BinaryNode(tok.value, node, right)
        return node

    def _parse_concat(self) -> _ExprNode:
        node = self._parse_add()
        while (tok := self._peek()) is not None and tok.type == Token.OP_IN and tok.value == "&":
            self._advance()
            right = self._parse_add()
            node = _BinaryNode("&", node, right)
        return node

    def _parse_add(self) -> _ExprNode:
        node = self._parse_mul()
        while (
            (tok := self._peek()) is not None
            and tok.type == Token.OP_IN
            and tok.value
            in (
                "+",
                "-",
            )
        ):
            self._advance()
            right = self._parse_mul()
            node = _BinaryNode(tok.value, node, right)
        return node

    def _parse_mul(self) -> _ExprNode:
        node = self._parse_pow()
        while (
            (tok := self._peek()) is not None
            and tok.type == Token.OP_IN
            and tok.value
            in (
                "*",
                "/",
            )
        ):
            self._advance()
            right = self._parse_pow()
            node = _BinaryNode(tok.value, node, right)
        return node

    def _parse_pow(self) -> _ExprNode:
        node = self._parse_unary()
        while (tok := self._peek()) is not None and tok.type == Token.OP_IN and tok.value == "^":
            self._advance()
            right = self._parse_unary()
            node = _BinaryNode("^", node, right)
        return node

    def _parse_unary(self) -> _ExprNode:
        tok = self._peek()
        if tok is not None and (
            (tok.type == Token.OP_PRE and tok.value in ("+", "-"))
            or (tok.type == Token.OP_IN and tok.value in ("+", "-"))
        ):
            self._advance()
            operand = self._parse_unary()
            return _UnaryNode(tok.value, operand)
        return self._parse_postfix()

    def _parse_postfix(self) -> _ExprNode:
        node = self._parse_primary()
        while (tok := self._peek()) is not None and tok.type == Token.OP_POST and tok.value == "%":
            self._advance()
            node = _PercentNode(node)
        return node

    def _parse_primary(self) -> _ExprNode:
        tok = self._peek()
        if tok is None:
            raise _UnsupportedError("unexpected end of formula")

        if tok.type == Token.ARRAY or (tok.type == Token.SEP and tok.subtype == Token.ROW):
            raise _UnsupportedError("array formulas are not supported")

        if tok.type == Token.OPERAND and tok.subtype == Token.RANGE:
            self._advance()
            return _parse_ref_token(
                tok.value,
                self.current_sheet,
                self.sheet_lookup,
                self.formula_row,
            )

        if tok.type in (Token.OPERAND, Token.LITERAL):
            self._advance()
            if tok.subtype == Token.NUMBER:
                s = tok.value
                num: int | float = int(s) if ("." not in s and "e" not in s.lower()) else float(s)
                return _LiteralNode(num)
            if tok.subtype == Token.TEXT:
                raw_s = tok.value
                if len(raw_s) < 2 or raw_s[0] != '"' or raw_s[-1] != '"':
                    raise _UnsupportedError(f"malformed string literal: {raw_s}")
                return _LiteralNode(raw_s[1:-1].replace('""', '"'))
            if tok.subtype == Token.LOGICAL:
                return _LiteralNode(tok.value.upper() == "TRUE")
            if tok.subtype == Token.ERROR:
                return _ErrorNode(tok.value.upper())
            raise _UnsupportedError(f"unsupported operand: {tok.value}")

        if tok.type == Token.PAREN and tok.subtype == Token.OPEN:
            self._advance()
            inner = self._parse_cmp()
            close_tok = self._peek()
            if (
                close_tok is None
                or close_tok.type != Token.PAREN
                or close_tok.subtype != Token.CLOSE
            ):
                raise _UnsupportedError("mismatched parentheses")
            self._advance()
            return inner

        if tok.type == Token.FUNC and tok.subtype == Token.OPEN:
            self._advance()
            func_name = tok.value[:-1].upper()
            if func_name not in SUPPORTED_FUNCTIONS:
                raise _UnsupportedError(f"unsupported function: {func_name}")
            args: list[_ExprNode] = []
            nxt = self._peek()
            if nxt is not None and not (nxt.type == Token.FUNC and nxt.subtype == Token.CLOSE):
                while True:
                    cur = self._peek()
                    if cur is not None and cur.type == Token.SEP and cur.subtype == Token.ARG:
                        args.append(_LiteralNode(None))
                    elif cur is not None and cur.type == Token.FUNC and cur.subtype == Token.CLOSE:
                        args.append(_LiteralNode(None))
                        break
                    else:
                        args.append(self._parse_cmp())
                    sep = self._peek()
                    if sep is not None and sep.type == Token.SEP and sep.subtype == Token.ARG:
                        self._advance()
                        continue
                    break
            close_tok = self._peek()
            if (
                close_tok is None
                or close_tok.type != Token.FUNC
                or close_tok.subtype != Token.CLOSE
            ):
                raise _UnsupportedError(f"unclosed call to {func_name}")
            self._advance()
            _validate_call_args(func_name, args)
            return _CallNode(func_name, tuple(args))

        raise _UnsupportedError(f"unexpected token: {tok.value}")


_ARG_ARITY: dict[str, tuple[int, int | None]] = {
    "ABS": (1, 1),
    "AND": (1, None),
    "AVERAGE": (1, None),
    "AVERAGEIF": (2, 3),
    "AVERAGEIFS": (3, None),
    "COUNT": (1, None),
    "COUNTA": (1, None),
    "COUNTIF": (2, 2),
    "COUNTIFS": (2, None),
    "DATE": (3, 3),
    "DATEVALUE": (1, 1),
    "IF": (2, 3),
    "IFERROR": (2, 2),
    "INDEX": (2, 3),
    "LEFT": (1, 2),
    "LEN": (1, 1),
    "LOWER": (1, 1),
    "MATCH": (2, 3),
    "MAX": (1, None),
    "MAXIFS": (3, None),
    "MIN": (1, None),
    "MINIFS": (3, None),
    "NOT": (1, 1),
    "OR": (1, None),
    "RIGHT": (1, 2),
    "ROUND": (2, 2),
    "SUM": (1, None),
    "SUMIF": (2, 3),
    "SUMIFS": (3, None),
    "SUMPRODUCT": (1, None),
    "TODAY": (0, 0),
    "UPPER": (1, 1),
    "VLOOKUP": (3, 4),
}


def _validate_call_args(func_name: str, args: list[_ExprNode]) -> None:
    min_a, max_a = _ARG_ARITY[func_name]
    if len(args) < min_a or (max_a is not None and len(args) > max_a):
        raise _UnsupportedError(f"invalid argument count for {func_name}: {len(args)}")
    if func_name == "COUNTIFS" and len(args) % 2 != 0:
        raise _UnsupportedError(f"COUNTIFS requires pairs of (range, criteria), got {len(args)}")
    if func_name in ("SUMIFS", "AVERAGEIFS", "MINIFS", "MAXIFS") and len(args) % 2 != 1:
        raise _UnsupportedError(f"{func_name} requires target_range + pairs, got {len(args)}")
    if func_name == "VLOOKUP":
        if len(args) < 4:
            raise _UnsupportedError("approximate VLOOKUP (range_lookup omitted) not supported")
        fourth = args[3]
        if isinstance(fourth, _LiteralNode) and fourth.value not in (False, 0):
            raise _UnsupportedError("approximate VLOOKUP not supported")
    if func_name == "MATCH":
        if len(args) < 3:
            raise _UnsupportedError("approximate MATCH (match_type omitted) not supported")
        third = args[2]
        if isinstance(third, _LiteralNode) and third.value != 0:
            raise _UnsupportedError("approximate MATCH not supported")


def _collect_refs(
    node: _ExprNode,
    out_cells: list[_CellRefNode],
    out_ranges: list[_RangeRefNode],
) -> None:
    """Collect all cell and range reference nodes inside ``node``."""
    if isinstance(node, _CellRefNode):
        out_cells.append(node)
    elif isinstance(node, _RangeRefNode):
        out_ranges.append(node)
    elif isinstance(node, (_UnaryNode, _PercentNode)):
        _collect_refs(node.operand, out_cells, out_ranges)
    elif isinstance(node, _BinaryNode):
        _collect_refs(node.left, out_cells, out_ranges)
        _collect_refs(node.right, out_cells, out_ranges)
    elif isinstance(node, _CallNode):
        for arg in node.args:
            _collect_refs(arg, out_cells, out_ranges)


# ---------------------------------------------------------------------------
# Evaluator & workbook orchestration
# ---------------------------------------------------------------------------


class _WorkbookEvaluator:
    """Stateful evaluator executing compiled column ASTs with range & lookup caches."""

    def __init__(
        self,
        grids: dict[str, list[list[Any]]],
        sheet_max_rows: dict[str, int],
        sheet_max_cols: dict[str, int],
        today: dt.date,
        failed_cells: set[CellCoord],
    ) -> None:
        self.grids = grids
        self.sheet_max_rows = sheet_max_rows
        self.sheet_max_cols = sheet_max_cols
        self.today = today
        self.failed_cells = failed_cells
        self.range_cache: dict[RangeBounds, list[Any]] = {}
        self.num_agg_cache: dict[tuple[Any, ...], int | float] = {}
        self.int_agg_cache: dict[tuple[Any, ...], int] = {}
        self.lookup_cache: dict[tuple[str, int, int, int], dict[Any, int]] = {}
        self.eq_count_cache: dict[RangeBounds, dict[Any, int]] = {}
        self.same_col_resolver: Callable[[CellCoord], None] | None = None

    def get_cell(self, sheet: str, row: int, col: int) -> Any:
        coord = (sheet, row, col)
        if coord in self.failed_cells:
            raise _UncomputedDepError(f"depends on uncomputed cell {sheet}!R{row}C{col}")
        if self.same_col_resolver is not None:
            self.same_col_resolver(coord)
            if coord in self.failed_cells:
                raise _UncomputedDepError(f"depends on uncomputed cell {sheet}!R{row}C{col}")
        grid = self.grids.get(sheet)
        if grid is None or row < 1 or row > len(grid):
            return None
        row_list = grid[row - 1]
        if col < 1 or col > len(row_list):
            return None
        return row_list[col - 1]

    def set_cell(self, sheet: str, row: int, col: int, value: Any) -> None:
        grid = self.grids[sheet]
        while len(grid) < row:
            grid.append([])
        row_list = grid[row - 1]
        if len(row_list) < col:
            row_list.extend([None] * (col - len(row_list)))
        row_list[col - 1] = value

    def _range_bounds(self, ref: _RangeRefNode, eval_row: int) -> RangeBounds:
        max_r = self.sheet_max_rows.get(ref.sheet, 1)
        max_c = self.sheet_max_cols.get(ref.sheet, 1)
        r1, c1, r2, c2 = ref.resolve_bounds(eval_row, max_r, max_c)
        return ref.sheet, r1, c1, r2, c2

    def _iter_range_flat(
        self,
        sheet: str,
        r1: int,
        c1: int,
        r2: int,
        c2: int,
    ) -> list[Any]:
        grid = self.grids.get(sheet, [])
        n_grid = len(grid)
        vals: list[Any] = []
        check_failed = bool(self.failed_cells)
        resolver = self.same_col_resolver
        for r in range(r1, r2 + 1):
            row_list = grid[r - 1] if r <= n_grid else None
            n_row = len(row_list) if row_list is not None else 0
            for c in range(c1, c2 + 1):
                if check_failed and (sheet, r, c) in self.failed_cells:
                    raise _UncomputedDepError(f"range contains uncomputed cell {sheet}!R{r}C{c}")
                if resolver is not None:
                    resolver((sheet, r, c))
                    if (sheet, r, c) in self.failed_cells:
                        raise _UncomputedDepError(
                            f"range contains uncomputed cell {sheet}!R{r}C{c}"
                        )
                    row_list = grid[r - 1] if r <= len(grid) else None
                    n_row = len(row_list) if row_list is not None else 0
                vals.append(row_list[c - 1] if (row_list is not None and c <= n_row) else None)
        return vals

    def _range_values_cached(
        self,
        sheet: str,
        r1: int,
        c1: int,
        r2: int,
        c2: int,
    ) -> list[Any]:
        if self.same_col_resolver is not None:
            return self._iter_range_flat(sheet, r1, c1, r2, c2)
        key: RangeBounds = (sheet, r1, c1, r2, c2)
        cached = self.range_cache.get(key)
        if cached is not None:
            return cached
        vals = self._iter_range_flat(sheet, r1, c1, r2, c2)
        self.range_cache[key] = vals
        return vals

    def eval_expr(self, node: _ExprNode, eval_row: int) -> Any:
        if isinstance(node, _LiteralNode):
            return node.value
        if isinstance(node, _ErrorNode):
            raise _ExcelError(node.code)
        if isinstance(node, _CellRefNode):
            return self.get_cell(node.sheet, node.resolve_row(eval_row), node.col)
        if isinstance(node, _RangeRefNode):
            raise _ExcelError("#VALUE!")
        if isinstance(node, _UnaryNode):
            val = self.eval_expr(node.operand, eval_row)
            num = _to_number(val)
            return -num if node.op == "-" else num
        if isinstance(node, _PercentNode):
            num = _to_number(self.eval_expr(node.operand, eval_row))
            return num / 100.0
        if isinstance(node, _BinaryNode):
            return self._eval_binary(node, eval_row)
        return self._eval_call(node, eval_row)

    def _eval_binary(self, node: _BinaryNode, eval_row: int) -> Any:
        left = self.eval_expr(node.left, eval_row)
        right = self.eval_expr(node.right, eval_row)
        if isinstance(left, _ExcelError):
            raise left
        if isinstance(right, _ExcelError):
            raise right
        op = node.op
        if op in ("=", "<>", "<", "<=", ">", ">="):
            return _compare_values(left, right, op)
        if op == "&":
            return _to_text(left) + _to_text(right)

        if op in ("+", "-"):
            has_date = isinstance(left, (dt.date, dt.datetime)) or isinstance(
                right, (dt.date, dt.datetime)
            )
            ld = _as_date_or_none(left) if has_date else None
            rd = _as_date_or_none(right) if has_date else None
            if op == "-" and ld is not None and rd is not None:
                return (ld - rd).days
            if ld is not None and _is_real_number(right):
                days = int(right) if op == "+" else -int(right)
                return ld + dt.timedelta(days=days)
            if op == "+" and rd is not None and _is_real_number(left):
                return rd + dt.timedelta(days=int(left))

        ln = _to_number(left)
        rn = _to_number(right)
        if op == "+":
            res = ln + rn
            return res if isinstance(res, int) else _clean_excel_number(res)
        if op == "-":
            res = ln - rn
            return res if isinstance(res, int) else _clean_excel_number(res)
        if op == "*":
            res = ln * rn
            return res if isinstance(res, int) else _clean_excel_number(res)
        if op == "/":
            if rn == 0:
                raise _ExcelError("#DIV/0!")
            return _clean_excel_number(ln / rn)
        if ln == 0 and rn < 0:
            raise _ExcelError("#DIV/0!")
        try:
            res_p = ln**rn
        except (OverflowError, ZeroDivisionError) as exc:
            raise _ExcelError("#NUM!") from exc
        if isinstance(res_p, complex) or not math.isfinite(res_p):
            raise _ExcelError("#NUM!")
        return res_p if isinstance(res_p, int) else _clean_excel_number(res_p)

    def _collect_numeric_args(
        self,
        args: tuple[_ExprNode, ...],
        eval_row: int,
        *,
        mode: str,
    ) -> list[float]:
        """Collect numbers for SUM / AVERAGE / MIN / MAX / COUNT."""
        nums: list[float] = []
        for arg in args:
            if isinstance(arg, _RangeRefNode):
                sheet, r1, c1, r2, c2 = self._range_bounds(arg, eval_row)
                cache_key = (mode, sheet, r1, c1, r2, c2)
                if self.same_col_resolver is None and cache_key in self.num_agg_cache:
                    nums.append(float(self.num_agg_cache[cache_key]))
                    continue
                vals = self._range_values_cached(sheet, r1, c1, r2, c2)
                local_nums = [
                    float(_date_to_serial(v.date() if isinstance(v, dt.datetime) else v))
                    if isinstance(v, (dt.date, dt.datetime))
                    else float(v)
                    for v in vals
                    if (
                        (_is_real_number(v) and math.isfinite(v))
                        or isinstance(v, (dt.date, dt.datetime))
                    )
                ]
                if mode == "SUM" and self.same_col_resolver is None:
                    s_val = _clean_excel_number(math.fsum(local_nums))
                    self.num_agg_cache[cache_key] = s_val
                    nums.append(float(s_val))
                else:
                    nums.extend(local_nums)
            elif isinstance(arg, _CellRefNode):
                v = self.eval_expr(arg, eval_row)
                if _is_real_number(v) and math.isfinite(v):
                    nums.append(float(v))
                elif isinstance(v, (dt.date, dt.datetime)):
                    d_val = v.date() if isinstance(v, dt.datetime) else v
                    nums.append(float(_date_to_serial(d_val)))
            else:
                v = self.eval_expr(arg, eval_row)
                if v is not None:
                    nums.append(float(_to_number(v)))
        return nums

    def _eval_call(self, node: _CallNode, eval_row: int) -> Any:
        name = node.name
        args = node.args

        if name == "TODAY":
            return self.today

        if name == "DATE":
            y = int(_to_number(self.eval_expr(args[0], eval_row)))
            m = int(_to_number(self.eval_expr(args[1], eval_row)))
            d = int(_to_number(self.eval_expr(args[2], eval_row)))
            if 0 <= y < 1900:
                y += 1900
            total_months = y * 12 + (m - 1)
            adj_year, adj_m_zero = divmod(total_months, 12)
            if adj_year < 1900 or adj_year > 9999:
                raise _ExcelError("#NUM!")
            try:
                return dt.date(adj_year, adj_m_zero + 1, 1) + dt.timedelta(days=d - 1)
            except (ValueError, OverflowError) as exc:
                raise _ExcelError("#NUM!") from exc

        if name == "DATEVALUE":
            val = self.eval_expr(args[0], eval_row)
            return _coerce_date(val)

        if name == "IF":
            cond = _to_bool(self.eval_expr(args[0], eval_row))
            if cond:
                return self.eval_expr(args[1], eval_row)
            return self.eval_expr(args[2], eval_row) if len(args) >= 3 else False

        if name == "IFERROR":
            try:
                return self.eval_expr(args[0], eval_row)
            except _ExcelError:
                return self.eval_expr(args[1], eval_row)

        if name in ("AND", "OR"):
            is_and = name == "AND"
            saw_bool = False
            result = is_and
            for arg in args:
                if isinstance(arg, _RangeRefNode):
                    sheet, r1, c1, r2, c2 = self._range_bounds(arg, eval_row)
                    for v in self._range_values_cached(sheet, r1, c1, r2, c2):
                        if isinstance(v, bool):
                            saw_bool = True
                            result = (result and v) if is_and else (result or v)
                        elif isinstance(v, (int, float)):
                            saw_bool = True
                            b = v != 0
                            result = (result and b) if is_and else (result or b)
                else:
                    v = self.eval_expr(arg, eval_row)
                    if v is None:
                        continue
                    saw_bool = True
                    b = _to_bool(v)
                    result = (result and b) if is_and else (result or b)
            if not saw_bool:
                raise _ExcelError("#VALUE!")
            return result

        if name == "NOT":
            return not _to_bool(self.eval_expr(args[0], eval_row))

        if name == "ABS":
            val = _to_number(self.eval_expr(args[0], eval_row))
            return abs(val)

        if name == "ROUND":
            val = _to_number(self.eval_expr(args[0], eval_row))
            digits = int(_to_number(self.eval_expr(args[1], eval_row)))
            try:
                d_val = Decimal(str(val))
                quant = Decimal(1).scaleb(-digits)
                rounded = d_val.quantize(quant, rounding=ROUND_HALF_UP)
            except (InvalidOperation, ValueError) as exc:
                raise _ExcelError("#NUM!") from exc
            return int(rounded) if digits <= 0 else float(rounded)

        if name in ("LEFT", "RIGHT", "LEN", "UPPER", "LOWER"):
            text = _to_text(self.eval_expr(args[0], eval_row))
            if name == "LEN":
                return len(text)
            if name == "UPPER":
                return text.upper()
            if name == "LOWER":
                return text.lower()
            n_chars = int(_to_number(self.eval_expr(args[1], eval_row))) if len(args) >= 2 else 1
            if n_chars < 0:
                raise _ExcelError("#VALUE!")
            if name == "LEFT":
                return text[:n_chars]
            return "" if n_chars == 0 else text[-n_chars:]

        if name == "SUM":
            nums = self._collect_numeric_args(args, eval_row, mode="SUM")
            total = _clean_excel_number(math.fsum(nums))
            if (
                isinstance(total, float)
                and total.is_integer()
                and abs(total) < 1e16
                and all(x.is_integer() for x in nums)
            ):
                return int(total)
            return total

        if name == "AVERAGE":
            if len(args) == 1 and isinstance(args[0], _RangeRefNode):
                sheet, r1, c1, r2, c2 = self._range_bounds(args[0], eval_row)
                ck = ("AVERAGE", sheet, r1, c1, r2, c2)
                if self.same_col_resolver is None and ck in self.num_agg_cache:
                    return self.num_agg_cache[ck]
                nums = self._collect_numeric_args(args, eval_row, mode="AVERAGE")
                if not nums:
                    raise _ExcelError("#DIV/0!")
                avg = _clean_excel_number(math.fsum(nums) / len(nums))
                if self.same_col_resolver is None:
                    self.num_agg_cache[ck] = avg
                return avg
            nums = self._collect_numeric_args(args, eval_row, mode="AVERAGE")
            if not nums:
                raise _ExcelError("#DIV/0!")
            return _clean_excel_number(math.fsum(nums) / len(nums))

        if name in ("MIN", "MAX"):
            if len(args) == 1 and isinstance(args[0], _RangeRefNode):
                sheet, r1, c1, r2, c2 = self._range_bounds(args[0], eval_row)
                ck = (name, sheet, r1, c1, r2, c2)
                if self.same_col_resolver is None and ck in self.num_agg_cache:
                    return self.num_agg_cache[ck]
                nums = self._collect_numeric_args(args, eval_row, mode=name)
                res = (min(nums) if name == "MIN" else max(nums)) if nums else 0
                clean = _clean_excel_number(res)
                if self.same_col_resolver is None:
                    self.num_agg_cache[ck] = clean
                return clean
            nums = self._collect_numeric_args(args, eval_row, mode=name)
            if not nums:
                return 0
            return _clean_excel_number(min(nums) if name == "MIN" else max(nums))

        if name == "COUNT":
            if len(args) == 1 and isinstance(args[0], _RangeRefNode):
                sheet, r1, c1, r2, c2 = self._range_bounds(args[0], eval_row)
                ck = ("COUNT", sheet, r1, c1, r2, c2)
                if self.same_col_resolver is None and ck in self.int_agg_cache:
                    return self.int_agg_cache[ck]
                cnt = len(self._collect_numeric_args(args, eval_row, mode="COUNT"))
                if self.same_col_resolver is None:
                    self.int_agg_cache[ck] = cnt
                return cnt
            return len(self._collect_numeric_args(args, eval_row, mode="COUNT"))

        if name == "COUNTA":
            if len(args) == 1 and isinstance(args[0], _RangeRefNode):
                sheet, r1, c1, r2, c2 = self._range_bounds(args[0], eval_row)
                ck = ("COUNTA", sheet, r1, c1, r2, c2)
                if self.same_col_resolver is None and ck in self.int_agg_cache:
                    return self.int_agg_cache[ck]
                vals = self._range_values_cached(sheet, r1, c1, r2, c2)
                cnt = sum(1 for v in vals if v is not None)
                if self.same_col_resolver is None:
                    self.int_agg_cache[ck] = cnt
                return cnt
            total_a = 0
            for arg in args:
                if isinstance(arg, _RangeRefNode):
                    sheet, r1, c1, r2, c2 = self._range_bounds(arg, eval_row)
                    total_a += sum(
                        1 for v in self._range_values_cached(sheet, r1, c1, r2, c2) if v is not None
                    )
                elif self.eval_expr(arg, eval_row) is not None:
                    total_a += 1
            return total_a

        if name == "SUMPRODUCT":
            return self._eval_sumproduct(args, eval_row)

        if name in ("COUNTIF", "SUMIF", "AVERAGEIF"):
            return self._eval_conditional_agg(name, args, eval_row)

        if name in ("COUNTIFS", "SUMIFS", "AVERAGEIFS", "MINIFS", "MAXIFS"):
            return self._eval_ifs_agg(name, args, eval_row)

        if name == "VLOOKUP":
            return self._eval_vlookup(args, eval_row)

        if name == "MATCH":
            return self._eval_match(args, eval_row)

        if name == "INDEX":
            return self._eval_index(args, eval_row)

        raise _UnsupportedError(f"unsupported function: {name}")

    def _eval_sumproduct(self, args: tuple[_ExprNode, ...], eval_row: int) -> int | float:
        bounds: list[RangeBounds] = []
        arrays: list[list[Any]] = []
        expected_shape: tuple[int, int] | None = None
        for arg in args:
            if not isinstance(arg, _RangeRefNode):
                raise _UnsupportedError("SUMPRODUCT expects range arguments")
            b = self._range_bounds(arg, eval_row)
            bounds.append(b)
            shape = (b[3] - b[1] + 1, b[4] - b[2] + 1)
            if expected_shape is None:
                expected_shape = shape
            elif shape != expected_shape:
                raise _ExcelError("#VALUE!")
            arrays.append(self._range_values_cached(*b))

        ck = ("SUMPRODUCT", tuple(bounds))
        if self.same_col_resolver is None and ck in self.num_agg_cache:
            return self.num_agg_cache[ck]

        length = len(arrays[0]) if arrays else 0
        products: list[float] = []
        for idx in range(length):
            prod = 1.0
            for arr in arrays:
                v = arr[idx]
                if _is_real_number(v) and math.isfinite(v):
                    prod *= float(v)
                else:
                    prod = 0.0
                    break
            if prod != 0.0:
                products.append(prod)
        total = _clean_excel_number(math.fsum(products))
        if self.same_col_resolver is None:
            self.num_agg_cache[ck] = total
        return total

    def _resolve_paired_range(
        self,
        node: _ExprNode,
        cb: RangeBounds,
        eval_row: int,
        func_name: str,
    ) -> RangeBounds:
        if isinstance(node, _CellRefNode):
            sr = node.resolve_row(eval_row)
            return (
                node.sheet,
                sr,
                node.col,
                sr + (cb[3] - cb[1]),
                node.col + (cb[4] - cb[2]),
            )
        if isinstance(node, _RangeRefNode):
            tb = self._range_bounds(node, eval_row)
            if tb[3] - tb[1] != cb[3] - cb[1] or tb[4] - tb[2] != cb[4] - cb[2]:
                return (
                    tb[0],
                    tb[1],
                    tb[2],
                    tb[1] + (cb[3] - cb[1]),
                    tb[2] + (cb[4] - cb[2]),
                )
            return tb
        raise _UnsupportedError(f"{func_name} target_range must be a range or cell reference")

    def _eval_conditional_agg(
        self,
        name: str,
        args: tuple[_ExprNode, ...],
        eval_row: int,
    ) -> int | float:
        crit_range_node = args[0]
        if not isinstance(crit_range_node, _RangeRefNode):
            raise _UnsupportedError(f"{name} requires a range as first argument")
        cb = self._range_bounds(crit_range_node, eval_row)
        crit_val = self.eval_expr(args[1], eval_row)
        crit_key, matcher = _build_criteria_matcher(crit_val)

        if name == "COUNTIF":
            ck = ("COUNTIF", cb, crit_key)
            if self.same_col_resolver is None and ck in self.int_agg_cache:
                return self.int_agg_cache[ck]
            if (
                self.same_col_resolver is None
                and crit_key[0] == "eq"
                and not crit_key[1]
                and isinstance(crit_key[2], str)
            ):
                eq_idx = self.eq_count_cache.get(cb)
                if eq_idx is None:
                    counts: dict[Any, int] = defaultdict(int)
                    for v in self._range_values_cached(*cb):
                        lk = _lookup_key(v)
                        if lk is not None:
                            counts[lk] += 1
                    self.eq_count_cache[cb] = counts
                    eq_idx = counts
                rhs_low = crit_key[2]
                res_c = eq_idx.get(("str", rhs_low), 0)
                rhs_stripped = rhs_low.strip()
                if _NUMERIC_STR_RE.match(rhs_stripped) is not None:
                    with contextlib.suppress(ValueError):
                        res_c += eq_idx.get(("num", float(rhs_stripped)), 0)
                target_date = _parse_iso_date_value(rhs_stripped)
                if target_date is not None:
                    res_c += eq_idx.get(("date", target_date), 0)
                self.int_agg_cache[ck] = res_c
                return res_c
            vals = self._range_values_cached(*cb)
            res = sum(1 for v in vals if matcher(v))
            if self.same_col_resolver is None:
                self.int_agg_cache[ck] = res
            return res

        tb = cb if len(args) == 2 else self._resolve_paired_range(args[2], cb, eval_row, name)
        ck_agg = (name, cb, crit_key, tb)
        if self.same_col_resolver is None and ck_agg in self.num_agg_cache:
            return self.num_agg_cache[ck_agg]

        c_vals = self._range_values_cached(*cb)
        t_vals = self._range_values_cached(*tb)
        matched_nums = [
            float(tv)
            for cv, tv in zip(c_vals, t_vals, strict=True)
            if matcher(cv) and _is_real_number(tv) and math.isfinite(tv)
        ]
        if name == "AVERAGEIF":
            if not matched_nums:
                raise _ExcelError("#DIV/0!")
            res_a = _clean_excel_number(math.fsum(matched_nums) / len(matched_nums))
        else:
            res_a = _clean_excel_number(math.fsum(matched_nums))
        if self.same_col_resolver is None:
            self.num_agg_cache[ck_agg] = res_a
        return res_a

    def _eval_ifs_agg(
        self,
        name: str,
        args: tuple[_ExprNode, ...],
        eval_row: int,
    ) -> int | float:
        is_countifs = name == "COUNTIFS"
        pair_start = 0 if is_countifs else 1
        tb: RangeBounds | None = None
        expected_shape: tuple[int, int] | None = None

        if not is_countifs:
            target_node = args[0]
            if not isinstance(target_node, _RangeRefNode):
                raise _UnsupportedError(f"{name} target_range must be a range")
            tb = self._range_bounds(target_node, eval_row)
            expected_shape = (tb[3] - tb[1] + 1, tb[4] - tb[2] + 1)

        pair_specs: list[tuple[RangeBounds, tuple[Any, ...], Callable[[Any], bool]]] = []
        for idx in range(pair_start, len(args), 2):
            r_node = args[idx]
            if not isinstance(r_node, _RangeRefNode):
                raise _UnsupportedError(f"{name} expects range arguments")
            rb = self._range_bounds(r_node, eval_row)
            shape = (rb[3] - rb[1] + 1, rb[4] - rb[2] + 1)
            if expected_shape is None:
                expected_shape = shape
            elif shape != expected_shape:
                raise _ExcelError("#VALUE!")
            crit_val = self.eval_expr(args[idx + 1], eval_row)
            ck, matcher = _build_criteria_matcher(crit_val)
            pair_specs.append((rb, ck, matcher))

        cache_key = (
            name,
            tb,
            tuple((rb, ck) for rb, ck, _ in pair_specs),
        )
        if is_countifs and self.same_col_resolver is None and cache_key in self.int_agg_cache:
            return self.int_agg_cache[cache_key]
        if not is_countifs and self.same_col_resolver is None and cache_key in self.num_agg_cache:
            return self.num_agg_cache[cache_key]

        c_arrays = [self._range_values_cached(*rb) for rb, _, _ in pair_specs]
        matchers = [m for _, _, m in pair_specs]
        nrows = len(c_arrays[0]) if c_arrays else 0

        if is_countifs:
            cnt = 0
            for i in range(nrows):
                if all(matchers[k](c_arrays[k][i]) for k in range(len(matchers))):
                    cnt += 1
            if self.same_col_resolver is None:
                self.int_agg_cache[cache_key] = cnt
            return cnt

        assert tb is not None
        t_vals = self._range_values_cached(*tb)
        matched: list[float] = []
        for i in range(nrows):
            if all(matchers[k](c_arrays[k][i]) for k in range(len(matchers))):
                tv = t_vals[i]
                if _is_real_number(tv) and math.isfinite(tv):
                    matched.append(float(tv))
        if name == "AVERAGEIFS":
            if not matched:
                raise _ExcelError("#DIV/0!")
            total: int | float = _clean_excel_number(math.fsum(matched) / len(matched))
        elif name == "MINIFS":
            total = 0 if not matched else _clean_excel_number(min(matched))
        elif name == "MAXIFS":
            total = 0 if not matched else _clean_excel_number(max(matched))
        else:
            total = _clean_excel_number(math.fsum(matched))
        if self.same_col_resolver is None:
            self.num_agg_cache[cache_key] = total
        return total

    def _get_col_lookup_index(
        self,
        sheet: str,
        col: int,
        r1: int,
        r2: int,
    ) -> dict[Any, int]:
        """Build/return first-occurrence map ``normalized_key -> 1-based row`` for a column."""
        key = (sheet, col, r1, r2)
        cached = self.lookup_cache.get(key)
        if cached is not None:
            return cached
        vals = self._range_values_cached(sheet, r1, col, r2, col)
        index: dict[Any, int] = {}
        for offset, v in enumerate(vals):
            if v is None:
                continue
            lk = _lookup_key(v)
            if lk is not None and lk not in index:
                index[lk] = r1 + offset
        if self.same_col_resolver is None:
            self.lookup_cache[key] = index
        return index

    def _eval_vlookup(self, args: tuple[_ExprNode, ...], eval_row: int) -> Any:
        lookup_val = self.eval_expr(args[0], eval_row)
        table_node = args[1]
        if not isinstance(table_node, _RangeRefNode):
            raise _UnsupportedError("VLOOKUP table_array must be a range")
        col_idx = int(_to_number(self.eval_expr(args[2], eval_row)))
        if len(args) >= 4:
            approx = _to_bool(self.eval_expr(args[3], eval_row))
            if approx:
                raise _UnsupportedError("approximate VLOOKUP not supported")

        sheet, r1, c1, r2, c2 = self._range_bounds(table_node, eval_row)
        ncols = c2 - c1 + 1
        if col_idx < 1:
            raise _ExcelError("#VALUE!")
        if col_idx > ncols:
            raise _ExcelError("#REF!")
        if lookup_val is None:
            raise _ExcelError("#N/A")

        lk = _lookup_key(lookup_val)
        index = self._get_col_lookup_index(sheet, c1, r1, r2)
        matched_row = index.get(lk)
        if matched_row is None:
            raise _ExcelError("#N/A")
        result = self.get_cell(sheet, matched_row, c1 + col_idx - 1)
        return 0 if result is None else result

    def _eval_match(self, args: tuple[_ExprNode, ...], eval_row: int) -> int:
        lookup_val = self.eval_expr(args[0], eval_row)
        arr_node = args[1]
        if not isinstance(arr_node, _RangeRefNode):
            raise _UnsupportedError("MATCH lookup_array must be a range")
        if len(args) >= 3:
            match_type = int(_to_number(self.eval_expr(args[2], eval_row)))
            if match_type != 0:
                raise _UnsupportedError("approximate MATCH not supported")

        sheet, r1, c1, r2, c2 = self._range_bounds(arr_node, eval_row)
        if r1 != r2 and c1 != c2:
            raise _ExcelError("#N/A")
        if lookup_val is None:
            raise _ExcelError("#N/A")
        lk = _lookup_key(lookup_val)

        if c1 == c2:
            index = self._get_col_lookup_index(sheet, c1, r1, r2)
            matched_row = index.get(lk)
            if matched_row is None:
                raise _ExcelError("#N/A")
            return matched_row - r1 + 1

        vals = self._range_values_cached(sheet, r1, c1, r1, c2)
        for offset, v in enumerate(vals):
            if v is not None and _lookup_key(v) == lk:
                return offset + 1
        raise _ExcelError("#N/A")

    def _eval_index(self, args: tuple[_ExprNode, ...], eval_row: int) -> Any:
        arr_node = args[0]
        if not isinstance(arr_node, _RangeRefNode):
            raise _UnsupportedError("INDEX array must be a range")
        sheet, r1, c1, r2, c2 = self._range_bounds(arr_node, eval_row)
        nrows = r2 - r1 + 1
        ncols = c2 - c1 + 1

        row_num = int(_to_number(self.eval_expr(args[1], eval_row)))
        if len(args) >= 3:
            col_num = int(_to_number(self.eval_expr(args[2], eval_row)))
        elif nrows == 1 and ncols > 1:
            col_num = row_num
            row_num = 1
        else:
            col_num = 1

        if row_num < 1 or row_num > nrows or col_num < 1 or col_num > ncols:
            raise _ExcelError("#REF!")
        result = self.get_cell(sheet, r1 + row_num - 1, c1 + col_num - 1)
        return 0 if result is None else result


@dataclass
class _CompiledPattern:
    norm_pattern: str
    ast: _ExprNode | None
    unsupported_reason: str | None
    dep_cols: set[tuple[str, int]]
    rows: list[int] = field(default_factory=list)


def _tarjan_scc(
    nodes: list[tuple[str, int]],
    edges: dict[tuple[str, int], set[tuple[str, int]]],
) -> list[list[tuple[str, int]]]:
    """Return strongly connected components in reverse topological order (deps first)."""
    index_counter = 0
    indices: dict[tuple[str, int], int] = {}
    lowlink: dict[tuple[str, int], int] = {}
    stack: list[tuple[str, int]] = []
    on_stack: set[tuple[str, int]] = set()
    sccs: list[list[tuple[str, int]]] = []

    for start in nodes:
        if start in indices:
            continue
        call_stack: list[tuple[tuple[str, int], list[tuple[str, int]], int]] = []
        indices[start] = index_counter
        lowlink[start] = index_counter
        index_counter += 1
        stack.append(start)
        on_stack.add(start)
        call_stack.append((start, sorted(edges.get(start, ())), 0))

        while call_stack:
            v, nbrs, idx = call_stack[-1]
            if idx < len(nbrs):
                call_stack[-1] = (v, nbrs, idx + 1)
                w = nbrs[idx]
                if w not in indices:
                    indices[w] = index_counter
                    lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, sorted(edges.get(w, ())), 0))
                elif w in on_stack and indices[w] < lowlink[v]:
                    lowlink[v] = indices[w]
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    if lowlink[v] < lowlink[parent]:
                        lowlink[parent] = lowlink[v]
                if lowlink[v] == indices[v]:
                    comp: list[tuple[str, int]] = []
                    while True:
                        w = stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == v:
                            break
                    sccs.append(comp)
    return sccs


def evaluate_workbook(
    wb_formulas: Any,
    wb_values: Any,
    *,
    today: dt.date | None = None,
) -> Overlay:
    """Evaluate all uncached formula cells in ``wb_formulas`` using values from ``wb_values``."""
    grids: dict[str, list[list[Any]]] = {}
    sheet_max_rows: dict[str, int] = {}
    sheet_max_cols: dict[str, int] = {}
    sheet_lookup: dict[str, str] = {}
    sheet_order: list[str] = []

    for ws_val in wb_values.worksheets:
        title = str(ws_val.title)
        sheet_order.append(title)
        sheet_lookup[title.lower()] = title
        grid: list[list[Any]] = []
        max_col = 0
        for row_vals in ws_val.iter_rows(min_row=1, min_col=1, values_only=True):
            row_list = list(row_vals)
            if len(row_list) > max_col:
                max_col = len(row_list)
            grid.append(row_list)
        grids[title] = grid
        sheet_max_rows[title] = max(1, len(grid))
        sheet_max_cols[title] = max(1, max_col)

    wb_report_date = _detect_report_date(grids)
    if wb_report_date is not None:
        effective_today = wb_report_date
        today_source: Literal["workbook", "ingest"] = "workbook"
    else:
        effective_today = today if today is not None else dt.date.today()
        today_source = "ingest"

    col_formulas: dict[tuple[str, int], list[tuple[int, str]]] = defaultdict(list)
    for ws_form in wb_formulas.worksheets:
        title = str(ws_form.title)
        if title not in grids:
            sheet_order.append(title)
            sheet_lookup[title.lower()] = title
            grids[title] = []
            sheet_max_rows[title] = 1
            sheet_max_cols[title] = 1
        grid = grids[title]
        n_grid = len(grid)
        for r_idx, row_vals in enumerate(
            ws_form.iter_rows(min_row=1, min_col=1, values_only=True), start=1
        ):
            cached_row = grid[r_idx - 1] if r_idx <= n_grid else None
            n_cached = len(cached_row) if cached_row is not None else 0
            for c_idx, f_val in enumerate(row_vals, start=1):
                if not (isinstance(f_val, str) and f_val.startswith("=")):
                    continue
                if cached_row is not None and c_idx <= n_cached:
                    cached = cached_row[c_idx - 1]
                else:
                    cached = None
                if cached is None:
                    col_formulas[(title, c_idx)].append((r_idx, f_val))
                    if r_idx > sheet_max_rows[title]:
                        sheet_max_rows[title] = r_idx
                    if c_idx > sheet_max_cols[title]:
                        sheet_max_cols[title] = c_idx

    compiled_by_col: dict[tuple[str, int], dict[str, _CompiledPattern]] = {}
    col_row_to_pattern: dict[tuple[str, int], dict[int, str]] = {}
    dep_edges: dict[tuple[str, int], set[tuple[str, int]]] = {}

    for col_key, entries in col_formulas.items():
        sheet, _col = col_key
        anchor_row = entries[0][0]
        patterns_map: dict[str, _CompiledPattern] = {}
        row_to_pat: dict[int, str] = {}
        first_template: _RowTemplate | None = None
        first_norm: str | None = None

        for row_num, raw_formula in entries:
            if first_template is not None and first_norm is not None:
                expected = first_template.format_for_row(row_num, anchor_row)
                if expected is not None and raw_formula == expected:
                    patterns_map[first_norm].rows.append(row_num)
                    row_to_pat[row_num] = first_norm
                    continue

            if raw_formula.startswith("{"):
                norm = raw_formula
                if norm not in patterns_map:
                    patterns_map[norm] = _CompiledPattern(
                        norm_pattern=norm,
                        ast=None,
                        unsupported_reason="array formula not supported",
                        dep_cols=set(),
                    )
                patterns_map[norm].rows.append(row_num)
                row_to_pat[row_num] = norm
                continue

            try:
                tok = Tokenizer(raw_formula)
                items = list(tok.items)
            except TokenizerError as exc:
                norm = raw_formula
                if norm not in patterns_map:
                    patterns_map[norm] = _CompiledPattern(
                        norm_pattern=norm,
                        ast=None,
                        unsupported_reason=f"parse error: {exc}",
                        dep_cols=set(),
                    )
                patterns_map[norm].rows.append(row_num)
                row_to_pat[row_num] = norm
                continue

            norm = _normalize_tokens(items, row_num, anchor_row)
            if first_template is None:
                first_template = _build_row_template(items)
                first_norm = norm

            if norm not in patterns_map:
                try:
                    parser = _FormulaParser(items, sheet, sheet_lookup, row_num)
                    ast = parser.parse()
                    cells: list[_CellRefNode] = []
                    ranges: list[_RangeRefNode] = []
                    _collect_refs(ast, cells, ranges)
                    deps: set[tuple[str, int]] = set()
                    for cr in cells:
                        if (cr.sheet, cr.col) in col_formulas:
                            deps.add((cr.sheet, cr.col))
                    for rr in ranges:
                        c_end = rr.c2 if not rr.whole_row else sheet_max_cols.get(rr.sheet, 1)
                        for c_dep in range(rr.c1, c_end + 1):
                            if (rr.sheet, c_dep) in col_formulas:
                                deps.add((rr.sheet, c_dep))
                    patterns_map[norm] = _CompiledPattern(
                        norm_pattern=norm,
                        ast=ast,
                        unsupported_reason=None,
                        dep_cols=deps,
                    )
                except _UnsupportedError as exc:
                    patterns_map[norm] = _CompiledPattern(
                        norm_pattern=norm,
                        ast=None,
                        unsupported_reason=str(exc),
                        dep_cols=set(),
                    )

            patterns_map[norm].rows.append(row_num)
            row_to_pat[row_num] = norm

        compiled_by_col[col_key] = patterns_map
        col_row_to_pattern[col_key] = row_to_pat
        all_deps: set[tuple[str, int]] = set()
        for cp in patterns_map.values():
            all_deps.update(cp.dep_cols)
        dep_edges[col_key] = all_deps

    nodes = sorted(col_formulas.keys(), key=lambda k: (sheet_order.index(k[0]), k[1]))
    sccs = _tarjan_scc(nodes, dep_edges)

    overlay_values: dict[CellCoord, Any] = {}
    failed_cells: set[CellCoord] = set()
    evaluator = _WorkbookEvaluator(
        grids=grids,
        sheet_max_rows=sheet_max_rows,
        sheet_max_cols=sheet_max_cols,
        today=effective_today,
        failed_cells=failed_cells,
    )

    pattern_runtime_unsup: dict[tuple[str, int, str], str] = {}

    for scc in sccs:
        if len(scc) > 1:
            for col_key in scc:
                sheet, col = col_key
                for norm, cp in compiled_by_col[col_key].items():
                    if cp.unsupported_reason is None:
                        pattern_runtime_unsup[(sheet, col, norm)] = "cycle"
                    for r in cp.rows:
                        failed_cells.add((sheet, r, col))
            continue

        col_key = scc[0]
        sheet, col = col_key
        has_self_edge = col_key in dep_edges.get(col_key, set())
        patterns_map = compiled_by_col[col_key]

        for cp in patterns_map.values():
            if cp.unsupported_reason is not None or cp.ast is None:
                for r in cp.rows:
                    failed_cells.add((sheet, r, col))

        if has_self_edge:
            # Cell-level DFS lets stacked Dashboard KPIs work while real cycles fail.
            row_map = col_row_to_pattern[col_key]
            visiting: set[int] = set()
            done_rows: set[int] = set()
            cycle_patterns: set[str] = set()

            def _resolve_same_col(
                coord: CellCoord,
                *,
                _sheet: str = sheet,
                _col: int = col,
                _row_map: dict[int, str] = row_map,
                _patterns_map: dict[str, _CompiledPattern] = patterns_map,
                _visiting: set[int] = visiting,
                _done_rows: set[int] = done_rows,
                _cycle_patterns: set[str] = cycle_patterns,
            ) -> None:
                c_sheet, c_row, c_col = coord
                if c_sheet != _sheet or c_col != _col or c_row in _done_rows:
                    return
                if c_row not in _row_map:
                    return
                pat_name = _row_map[c_row]
                cp_item = _patterns_map[pat_name]
                if cp_item.unsupported_reason is not None or cp_item.ast is None:
                    failed_cells.add(coord)
                    _done_rows.add(c_row)
                    return
                if c_row in _visiting:
                    _cycle_patterns.add(pat_name)
                    failed_cells.add(coord)
                    raise _UnsupportedError("cycle")
                _visiting.add(c_row)
                try:
                    val = evaluator.eval_expr(cp_item.ast, c_row)
                    overlay_values[coord] = val
                    evaluator.set_cell(_sheet, c_row, _col, val)
                except (_ExcelError, _UnsupportedError, _UncomputedDepError) as exc:
                    failed_cells.add(coord)
                    if isinstance(exc, _UnsupportedError) and str(exc) == "cycle":
                        _cycle_patterns.add(pat_name)
                finally:
                    _visiting.discard(c_row)
                    _done_rows.add(c_row)

            evaluator.same_col_resolver = _resolve_same_col
            try:
                for cp in patterns_map.values():
                    if cp.unsupported_reason is not None or cp.ast is None:
                        continue
                    for r in cp.rows:
                        if r not in done_rows:
                            _resolve_same_col((sheet, r, col))
                for pat_name in cycle_patterns:
                    pattern_runtime_unsup[(sheet, col, pat_name)] = "cycle"
                    for r in patterns_map[pat_name].rows:
                        overlay_values.pop((sheet, r, col), None)
                        failed_cells.add((sheet, r, col))
                        evaluator.set_cell(sheet, r, col, None)
                for norm, cp in patterns_map.items():
                    if cp.unsupported_reason is None and norm not in cycle_patterns:
                        ok = sum(1 for r in cp.rows if (sheet, r, col) in overlay_values)
                        if ok == 0 and cp.rows:
                            pattern_runtime_unsup[(sheet, col, norm)] = "evaluation error"
            finally:
                evaluator.same_col_resolver = None
            continue

        for norm, cp in patterns_map.items():
            if cp.unsupported_reason is not None or cp.ast is None:
                continue
            ast = cp.ast
            ok_count = 0
            last_err: str | None = None
            for r in cp.rows:
                coord = (sheet, r, col)
                try:
                    val = evaluator.eval_expr(ast, r)
                except _ExcelError as exc:
                    failed_cells.add(coord)
                    last_err = exc.code
                except (_UnsupportedError, _UncomputedDepError) as exc:
                    failed_cells.add(coord)
                    last_err = str(exc)
                else:
                    overlay_values[coord] = val
                    evaluator.set_cell(sheet, r, col, val)
                    ok_count += 1
            if ok_count == 0 and last_err is not None:
                pattern_runtime_unsup[(sheet, col, norm)] = last_err

    columns_report: list[ColumnReport] = []
    unsupported_entries: list[UnsupportedPattern] = []
    for col_key in nodes:
        sheet, col = col_key
        col_letter = str(get_column_letter(col))
        patterns_map = compiled_by_col[col_key]
        pattern_names = tuple(patterns_map.keys())
        row_count = sum(len(cp.rows) for cp in patterns_map.values())
        unsup_list: list[tuple[str, str]] = []
        for norm, cp in patterns_map.items():
            reason = cp.unsupported_reason or pattern_runtime_unsup.get((sheet, col, norm))
            if reason is not None:
                unsup_list.append((norm, reason))
                unsupported_entries.append(
                    UnsupportedPattern(
                        sheet=sheet,
                        col=col,
                        col_letter=col_letter,
                        pattern=norm,
                        reason=reason,
                    )
                )
        columns_report.append(
            ColumnReport(
                sheet=sheet,
                col=col,
                col_letter=col_letter,
                patterns=pattern_names,
                row_count=row_count,
                consistent=len(pattern_names) == 1,
                unsupported=tuple(unsup_list),
            )
        )

    return Overlay(
        values=overlay_values,
        columns=columns_report,
        unsupported=unsupported_entries,
        today=effective_today,
        today_source=today_source,
    )
