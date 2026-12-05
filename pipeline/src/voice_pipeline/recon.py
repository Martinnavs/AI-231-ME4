"""Ticket 433: RECAP reconnaissance - a code-built PRELIMINARY VIEW of what the
files contain plus CHECKS on the things the question names, before the model
plans.

Owner decision 2026-12-05: the RECAP must start from a preliminary view with
checks, and the plan must be revisable as evidence arrives. This module is pure
CODE - no model calls, generic (it never uses the file or column names of any
dataset; everything is detected from the sheet cards):

* :func:`build_view` reads the corpus schema (files, tables, a detected ROLE per
  column) plus the report date and any label/value profile facts, and renders a
  compact view that NEVER drops a file or a table;
* :func:`probe_question` extracts the things the question names (capitalised
  names, product-like phrases with sizes/units, codes, quoted strings, numbers
  with units) and CHECKS each one against the data with read-only SQL: ``found``
  (a single exact/normalised record), ``ambiguous`` (several distinct
  candidates), ``fuzzy`` (one near match, e.g. "Can 150" -> "Can 150g") or
  ``not_found``;
* :func:`view_text` renders the view plus one line per check for the loop to
  inject before the model writes its RECAP.

The column roles use the SAME type/stem signals
``voice_pipeline.doc_analyze_v2._infer_column_roles`` uses, mapped onto the
RECAP vocabulary ``id/name/quantity/price/cost/date/status/category/other``.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from voice_pipeline.doc_analyze_v2 import _norm_name

#: The block header the loop injects before the first RECAP.
VIEW_MARKER = "PRELIMINARY VIEW (built by code from the files):"
#: The rendered view never uses more than this many characters.
VIEW_RENDER_CAP = 3500
#: At most this many probes per question; this many hits/candidates per probe.
MAX_PROBES = 8
MAX_HITS = 5
#: The whole probe phase (index + checks) is bounded to this many seconds.
PROBE_TIME_LIMIT_S = 1.5

ROLES: tuple[str, ...] = (
    "id",
    "name",
    "quantity",
    "price",
    "cost",
    "date",
    "status",
    "category",
    "other",
)

_QUOTED_RE = re.compile(r'"([^"]{2,60})"|\'([^\']{2,60})\'')
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CODE_RE = re.compile(r"^[A-Za-z]{1,8}[-_]?\d{1,8}$")
_NUM_UNIT_RE = re.compile(r"^([$€£₱]?)(\d[\d,.]*)([A-Za-z%]{0,4})$")
_SIG_RE = re.compile(r"[A-Za-z0-9_]{2,}")

_MONTHS: frozenset[str] = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    }
)
#: Words that must never become a probe just because a sentence capitalised them.
_QUESTION_WORDS: frozenset[str] = frozenset(
    {
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "at",
        "for",
        "from",
        "with",
        "by",
        "as",
        "that",
        "this",
        "these",
        "those",
        "there",
        "their",
        "it",
        "its",
        "his",
        "her",
        "he",
        "she",
        "list",
        "show",
        "give",
        "tell",
        "find",
        "please",
        "many",
        "much",
        "all",
        "each",
        "every",
        "any",
        "both",
        "between",
        "across",
        "per",
        "if",
        "then",
    }
)


@dataclass
class ColumnView:
    """One table column with its detected role."""

    column: str
    header: str
    role: str


@dataclass
class TableView:
    """One SQLite side table."""

    file: str
    sheet: str
    table: str
    row_count: int
    columns: list[ColumnView] = field(default_factory=list)


@dataclass
class FileView:
    """One corpus file (name, kind, one-line title)."""

    name: str
    kind: str = ""
    title: str = ""


@dataclass
class View:
    """The code-built preliminary view of the corpus."""

    files: list[FileView] = field(default_factory=list)
    tables: list[TableView] = field(default_factory=list)
    report_date: str = ""
    facts: list[tuple[str, str]] = field(default_factory=list)

    def render(self, max_chars: int = VIEW_RENDER_CAP) -> str:
        """The compact view text. Never drops a file or a table: over the cap
        the column lists and then the facts fold away first."""
        lines: list[str] = [VIEW_MARKER, f"Files ({len(self.files)}):"]
        for f in self.files:
            tag = f" [{f.kind}]" if f.kind else ""
            title = f" - {f.title}" if f.title else ""
            lines.append(f"- {f.name}{tag}{title}")
        lines.append(f"Tables ({len(self.tables)}):")
        for t in self.tables:
            lines.append(f"- {t.file} / {t.sheet}: {t.row_count} rows")
        if self.report_date:
            lines.append(f"Report date: {self.report_date}")
        out = "\n".join(lines)
        for t in self.tables:
            block = "  " + ", ".join(f"{c.column} ({c.role})" for c in t.columns)
            if len(out) + 1 + len(block) > max_chars:
                break
            out += "\n" + block
        for label, value in self.facts:
            block = f"- {label}: {value}"
            if len(out) + 1 + len(block) > max_chars:
                break
            out += "\n" + block
        return out


@dataclass
class ProbeHit:
    """Where one probe resolved."""

    file: str
    table: str
    sheet: str
    column: str
    value: str


@dataclass
class Probe:
    """One thing the question names, with the outcome of checking it."""

    surface: str
    outcome: str  # found | ambiguous | fuzzy | not_found
    resolved: str = ""
    resolved_file: str = ""
    resolved_sheet: str = ""
    resolved_table: str = ""
    resolved_column: str = ""
    row_count: int = 0
    samples: list[str] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)
    nearest: str = ""
    nearest_reason: str = ""
    hits: list[ProbeHit] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    where: str = ""


# --- column roles -----------------------------------------------------------------


def _v2_infer(col: Mapping[str, Any]) -> tuple[str, ...]:
    try:
        from voice_pipeline.doc_analyze_v2 import _infer_column_roles
    except Exception:
        return ()
    try:
        return tuple(_infer_column_roles(col))
    except Exception:
        return ()


_NAME_STEMS_RE = re.compile(
    r"\b(?:name|product|item|title|label|description|member|employee|customer|borrower"
    r"|book|author|person|vendor|supplier|drug|medication|course|project|task|patient"
    r"|student|staff|store|branch|clinic|warehouse)\b",
    re.IGNORECASE,
)
_ID_STEMS_RE = re.compile(
    r"\b(?:id|ids|sku|code|number|no|num|serial|ref|reference|barcode|isbn|account"
    r"|acct|batch|lot)\b",
    re.IGNORECASE,
)


def column_role(col: Mapping[str, Any]) -> str:
    """The single RECAP role of one card column, using the V2 signals."""
    cname = str(col.get("column") or "")
    orig = str(col.get("original_header") or cname)
    label = f"{cname.replace('_', ' ')} {orig}".strip()
    roles = set(_v2_infer(col))
    if "date" in roles:
        return "date"
    if "status" in roles:
        return "status"
    if "group" in roles:
        return "category"
    is_name = bool(_NAME_STEMS_RE.search(label))
    is_id = bool(_ID_STEMS_RE.search(label))
    if "key" in roles:
        return "name" if (is_name and not is_id) else "id"
    if is_name:
        return "name"
    if "quantity" in roles:
        return "quantity"
    if "price" in roles:
        return "price"
    if "cost" in roles:
        return "cost"
    return "other"


# --- the view ---------------------------------------------------------------------


def _file_cards_map(
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None,
) -> dict[str, Mapping[str, Any]]:
    out: dict[str, Mapping[str, Any]] = {}
    if isinstance(file_cards, Mapping):
        for key, card in file_cards.items():
            if isinstance(card, Mapping):
                out[str(key)] = card
    elif isinstance(file_cards, Sequence) and not isinstance(file_cards, (str, bytes)):
        for card in file_cards:
            if isinstance(card, Mapping):
                rk = str(card.get("rel_key") or card.get("file") or card.get("name") or "")
                if rk:
                    out[rk] = card
    return out


def _load_cards(sheets_db: str | Path | None) -> list[dict[str, Any]]:
    """Read the sheet cards from ``sheets_db`` (read-only), no dependency on the
    ingest package (same SQL as the loop's fallback reader)."""
    if sheets_db is None:
        return []
    p = Path(sheets_db)
    if not p.is_file():
        return []
    conn = sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    try:
        has_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sheet_cards'"
        ).fetchone()
        if has_tbl is None:
            return []
        rows = conn.execute(
            "SELECT table_name, rel_key, sheet_name, row_count, card_json "
            "FROM sheet_cards ORDER BY table_name"
        ).fetchall()
        cards: list[dict[str, Any]] = []
        for table_name, rel_key, sheet_name, row_count, card_json in rows:
            parsed: dict[str, Any] = {}
            try:
                loaded = json.loads(str(card_json))
                if isinstance(loaded, dict):
                    parsed = loaded
            except (ValueError, TypeError):
                parsed = {}
            entry: dict[str, Any] = {
                "table_name": str(table_name),
                "rel_key": str(rel_key),
                "sheet_name": str(sheet_name),
                "row_count": int(row_count),
                "columns": parsed.get("columns", []),
            }
            if parsed.get("report_date"):
                entry["report_date"] = str(parsed["report_date"])
            cards.append(entry)
        return cards
    finally:
        conn.close()


def _qi(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _profile_facts(conn: sqlite3.Connection, table: TableView) -> list[tuple[str, str]]:
    """Label/value facts from a small 2-column label/value table."""
    if len(table.columns) != 2 or not (1 <= table.row_count <= 50):
        return []
    cols = [c.column for c in table.columns]
    select = ", ".join(_qi(c) for c in cols)
    try:
        rows = conn.execute(f"SELECT {select} FROM {_qi(table.table)} LIMIT 12").fetchall()
    except sqlite3.Error:
        return []
    facts: list[tuple[str, str]] = []
    for row in rows:
        if len(row) != 2:
            continue
        label = "" if row[0] is None else str(row[0])
        value = "" if row[1] is None else str(row[1])
        facts.append((label, value))
    return facts


def build_view(
    sheets_db: str | Path | None,
    file_names: Sequence[str] = (),
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None = None,
    question: str = "",
) -> View:
    """Build the preliminary view of the corpus (files, tables, roles, report
    date, profile facts) - pure code, no model call."""
    del question  # reserved for future view hints; the view is question-independent
    card_map = _file_cards_map(file_cards)
    view = View()
    seen_files: set[str] = set()

    def _add_file(name: str) -> None:
        if not name or name in seen_files:
            return
        seen_files.add(name)
        card = card_map.get(name) or {}
        view.files.append(
            FileView(
                name=name,
                kind=str(card.get("kind") or ""),
                title=str(card.get("title") or ""),
            )
        )

    for name in file_names:
        _add_file(str(name))

    cards = _load_cards(sheets_db)
    conn: sqlite3.Connection | None = None
    try:
        if sheets_db is not None and Path(sheets_db).is_file():
            try:
                conn = sqlite3.connect(f"{Path(sheets_db).as_uri()}?mode=ro", uri=True)
                conn.execute("PRAGMA query_only = ON")
            except sqlite3.Error:
                conn = None
        for card in cards:
            file = str(card.get("rel_key") or card.get("file") or "")
            _add_file(file)
            if view.report_date == "" and card.get("report_date"):
                view.report_date = str(card["report_date"])
            cols = card.get("columns") or []
            table = TableView(
                file=file,
                sheet=str(card.get("sheet_name") or card.get("sheet") or ""),
                table=str(card.get("table_name") or ""),
                row_count=int(card.get("row_count") or 0),
            )
            for c in cols:
                if not isinstance(c, Mapping) or not c.get("column"):
                    continue
                table.columns.append(
                    ColumnView(
                        column=str(c.get("column")),
                        header=str(c.get("original_header") or c.get("column")),
                        role=column_role(c),
                    )
                )
            view.tables.append(table)
            if conn is not None:
                view.facts.extend(_profile_facts(conn, table))
        if len(view.facts) > 12:
            view.facts = view.facts[:12]
    finally:
        if conn is not None:
            conn.close()
    return view


# --- probe extraction -------------------------------------------------------------


def _clean(text: str) -> str:
    return " ".join(str(text or "").split())


def _strip_punct(tok: str) -> str:
    return tok.strip(".,;:!?()[]{}\"'")


def _classify(tok: str) -> str:
    if not tok:
        return "other"
    low = tok.casefold()
    if low in _MONTHS or _ISO_DATE_RE.match(tok):
        return "date"
    m = _NUM_UNIT_RE.match(tok)
    if m:
        cur, num, unit = m.groups()
        digits = num.rstrip(".")
        if (
            not unit
            and not cur
            and len(num) == 4
            and digits.isdigit()
            and 1900 <= int(digits) <= 2099
        ):
            return "number"
        if unit or cur:
            return "numunit"
        return "number"
    if _CODE_RE.match(tok) and any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
        return "code"
    if tok[:1].isupper() and tok.isalpha():
        return "other" if low in _QUESTION_WORDS else "proper"
    return "other"


def _extract_probes(question: str) -> list[str]:
    text = str(question or "")
    probes: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        c = _clean(candidate)
        key = c.casefold()
        if len(c) < 2 or key in seen:
            return
        if all(t.casefold() in _QUESTION_WORDS for t in c.split()):
            return
        seen.add(key)
        probes.append(c)

    for m in _QUOTED_RE.finditer(text):
        _add(m.group(1) or m.group(2) or "")
    text = _QUOTED_RE.sub(" ", text)
    toks = [_strip_punct(t) for t in re.findall(r"\S+", text)]
    classes = [_classify(t) for t in toks]
    content = ("proper", "code", "numunit", "number")
    i, n = 0, len(toks)
    while i < n:
        if classes[i] in content:
            j = i
            while j < n and classes[j] in content:
                j += 1
            run = toks[i:j]
            run_cls = classes[i:j]
            # a leading plain number is a QUANTITY ("buys 1 Virginia Can 150"), not part of the name
            while len(run) > 1 and run_cls[0] == "number":
                run, run_cls = run[1:], run_cls[1:]
            # a single capitalised word that opens the question ("Fill out the sheet") is grammar,
            # not a named thing
            if i == 0 and len(run) == 1 and run_cls[0] == "proper":
                i = j
                continue
            if any(c in ("proper", "code") for c in run_cls):
                _add(" ".join(run))
            elif len(run) == 1 and run_cls[0] == "numunit":
                _add(run[0])
            i = j
        else:
            i += 1
    return probes[:MAX_PROBES]


# --- probe checks -----------------------------------------------------------------


def _open_ro(db: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{Path(db).as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _values(conn: sqlite3.Connection, table: str, column: str, limit: int = 2000) -> list[Any]:
    q = (
        f"SELECT DISTINCT {_qi(column)} FROM {_qi(table)} "
        f"WHERE {_qi(column)} IS NOT NULL LIMIT {int(limit)}"
    )
    try:
        return [r[0] for r in conn.execute(q).fetchall()]
    except sqlite3.Error:
        return []


def _detail(
    conn: sqlite3.Connection, table: str, allcols: Sequence[str], column: str, value: str
) -> tuple[int, list[str]]:
    try:
        row = conn.execute(
            f"SELECT COUNT(*) FROM {_qi(table)} WHERE {_qi(column)} = ?", (value,)
        ).fetchone()
        count = int(row[0]) if row else 0
    except sqlite3.Error:
        count = 0
    cols_sel = ", ".join(_qi(c) for c in allcols) if allcols else "*"
    try:
        rows = conn.execute(
            f"SELECT {cols_sel} FROM {_qi(table)} WHERE {_qi(column)} = ? LIMIT 3", (value,)
        ).fetchall()
    except sqlite3.Error:
        rows = []
    samples: list[str] = []
    for r in rows:
        parts = [f"{c}={'' if v is None else v}" for c, v in zip(allcols, r, strict=False)]
        samples.append(", ".join(parts) if parts else " ".join(str(v) for v in r))
    return count, samples


def _similarity(a: str, b: str) -> float:
    ta, tb = set(a.split()), set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))


def _where(files: Sequence[str]) -> str:
    files = list(dict.fromkeys(str(f) for f in files if f))
    if not files:
        return "not found in any file"
    if len(files) == 1:
        return f"present only in {files[0]}"
    if len(files) == 2:
        return f"present in {files[0]} and {files[1]}"
    return "present in " + ", ".join(files)


def _spec_match(query_norm: str, value_norm: str) -> bool:
    """Nearest match for a name with a size ("virginia can 150" ~ "virginia can 150 g").

    Exact numbers, fuzzy words, prefix units (no unit list). Imported lazily from the V2 module;
    False when it is absent."""
    try:
        from voice_pipeline.doc_analyze_v2 import spec_phrase_match
    except Exception:  # noqa: BLE001 - the matcher is an optional refinement
        return False
    return bool(spec_phrase_match(query_norm, value_norm))


def _check_probe(conn: sqlite3.Connection, surface: str, index: list[tuple[Any, ...]]) -> Probe:
    np = _norm_name(surface)
    np_tok = set(np.split())
    exact: dict[str, list[tuple[str, str, str, str, list[str]]]] = {}
    fuzzy: dict[str, tuple[float, tuple[str, str, str, str, list[str]]]] = {}
    for file, table, sheet, column, _role, allcols, values in index:
        for raw in values:
            value = raw if isinstance(raw, str) else str(raw)
            nv = _norm_name(value)
            if nv == np or value.casefold() == surface.casefold():
                exact.setdefault(value, []).append((file, table, sheet, column, allcols))
                continue
            sc = _similarity(np, nv)
            subset = bool(
                sc >= 0.6
                and np_tok
                and (np_tok <= set(nv.split()) or nv.startswith(np) or np.startswith(nv))
            )
            if subset or _spec_match(np, nv):
                sc = max(sc, 0.7)
                prev = fuzzy.get(value)
                if prev is None or sc > prev[0]:
                    fuzzy[value] = (sc, (file, table, sheet, column, allcols))

    if len(exact) == 1:
        value, places = next(iter(exact.items()))
        file, table, sheet, column, allcols = places[0]
        count, samples = _detail(conn, table, allcols, column, value)
        files = sorted({p[0] for p in places})
        return Probe(
            surface=surface,
            outcome="found",
            resolved=value,
            resolved_file=file,
            resolved_sheet=sheet,
            resolved_table=table,
            resolved_column=column,
            row_count=count,
            samples=samples,
            hits=[
                ProbeHit(file=f, table=t, sheet=s, column=c, value=value)
                for (f, t, s, c, _a) in places
            ],
            files=files,
            where=_where(files),
        )
    if len(exact) >= 2:
        cands = sorted(exact)
        files = sorted({p[0] for pl in exact.values() for p in pl})
        return Probe(
            surface=surface,
            outcome="ambiguous",
            candidates=cands[:MAX_HITS],
            files=files,
            where=_where(files),
        )
    if len(fuzzy) == 1:
        value, (sc, ref) = next(iter(fuzzy.items()))
        file, table, sheet, column, allcols = ref
        count, samples = _detail(conn, table, allcols, column, value)
        return Probe(
            surface=surface,
            outcome="fuzzy",
            nearest=value,
            nearest_reason=f"closest match (score {sc:.2f})",
            resolved_file=file,
            resolved_sheet=sheet,
            resolved_table=table,
            resolved_column=column,
            row_count=count,
            samples=samples,
            files=[file],
            where=_where([file]),
        )
    if len(fuzzy) >= 2:
        cands = sorted(fuzzy, key=lambda v: -fuzzy[v][0])[:MAX_HITS]
        files = sorted({fuzzy[v][1][0] for v in fuzzy})
        return Probe(
            surface=surface,
            outcome="ambiguous",
            candidates=cands,
            files=files,
            where=_where(files),
        )
    return Probe(surface=surface, outcome="not_found", where="not found in any file")


def probe_question(sheets_db: str | Path | None, question: str) -> list[Probe]:
    """Extract the things the question names and CHECK each one against the data
    with read-only SQL (bounded: at most ``MAX_PROBES`` probes, ``MAX_HITS``
    hits each, ``PROBE_TIME_LIMIT_S`` seconds in total)."""
    surfaces = _extract_probes(question)
    if not surfaces or sheets_db is None or not Path(sheets_db).is_file():
        return []
    deadline = time.monotonic() + PROBE_TIME_LIMIT_S
    conn = _open_ro(sheets_db)
    try:
        cards = _load_cards(sheets_db)
        index: list[tuple[Any, ...]] = []
        for card in cards:
            if time.monotonic() > deadline:
                break
            file = str(card.get("rel_key") or card.get("file") or "")
            table = str(card.get("table_name") or "")
            sheet = str(card.get("sheet_name") or card.get("sheet") or "")
            cols = [c for c in (card.get("columns") or []) if isinstance(c, Mapping)]
            allcols = [str(c.get("column")) for c in cols if c.get("column")]
            for c in cols:
                if not c.get("column") or column_role(c) not in ("name", "id"):
                    continue
                column = str(c.get("column"))
                index.append(
                    (
                        file,
                        table,
                        sheet,
                        column,
                        column_role(c),
                        allcols,
                        _values(conn, table, column),
                    )
                )
                if time.monotonic() > deadline:
                    break
        probes: list[Probe] = []
        for surface in surfaces:
            if time.monotonic() > deadline:
                probes.append(
                    Probe(surface=surface, outcome="not_found", where="not checked (time limit)")
                )
                continue
            probes.append(_check_probe(conn, surface, index))
        return probes
    finally:
        conn.close()


def resolved_pairs(probes: Sequence[Probe]) -> list[tuple[str, str]]:
    """The (raw spelling, canonical record) pairs of probes that resolved to a
    single record - the loop writes these into the RECAP as verified facts."""
    return [(p.surface, p.resolved) for p in probes if p.outcome == "found" and p.resolved]


def resolved_map(probes: Sequence[Probe]) -> dict[str, str]:
    return dict(resolved_pairs(probes))


# --- rendering --------------------------------------------------------------------


def _probe_line(p: Probe) -> str:
    sample = f"; {p.samples[0]}" if p.samples else ""
    plural = "" if p.row_count == 1 else "s"
    if p.outcome == "found":
        return (
            f'"{p.surface}" -> found "{p.resolved}" in '
            f"{p.resolved_file}/{p.resolved_sheet} ({p.row_count} row{plural}{sample}); {p.where}"
        )
    if p.outcome == "fuzzy":
        return (
            f'"{p.surface}" -> fuzzy match "{p.nearest}" in '
            f"{p.resolved_file}/{p.resolved_sheet} ({p.row_count} row{plural}{sample}; "
            f"{p.nearest_reason}); {p.where}"
        )
    if p.outcome == "ambiguous":
        cand = ", ".join(f'"{c}"' for c in p.candidates)
        return f'"{p.surface}" -> ambiguous: {cand}; {p.where}'
    return f'"{p.surface}" -> not found in any file'


def view_text(view: View, probes: Sequence[Probe]) -> str:
    """The block the loop injects before the model writes its RECAP: the
    rendered view plus one check line per probe."""
    parts = [view.render(), "CHECKS ON WHAT THE QUESTION NAMES:"]
    if not probes:
        parts.append("- (the question names nothing that can be checked against the files)")
    else:
        parts.extend(_probe_line(p) for p in probes)
    return "\n".join(parts)
