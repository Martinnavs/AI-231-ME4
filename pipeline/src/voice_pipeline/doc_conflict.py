"""Deterministic cross-file conflict detection over ``sheets.db`` (ticket 414d).

Runs only when ``DOC_CONFLICT`` is enabled (default OFF). Reads ``sheets.db``
read-only and makes zero model calls.
"""

from __future__ import annotations

import contextlib
import functools
import os
import re
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from voice_pipeline.doc_analyze_v2 import _norm_name

CONFLICT_ENV = "DOC_CONFLICT"
_FLAG_ON = frozenset({"1", "true", "on", "yes"})

_MAX_CONFLICTS = 3
_MAX_ENTITY_ROWS = 6
_DEADLINE_S = 2.0
_MAX_SENTENCE_WORDS = 45
_CODE_ENTITY_RE = re.compile(r"^[A-Za-z]{2,5}-?\d{2,}$")
_NUM_LABEL_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")

_AGGREGATE_CUE_RE = re.compile(
    r"\b(?:how\s+many|count|total|totals|sum|average|avg|mean|minimum|maximum"
    r"|min|max|number\s+of|list\s+all|breakdown|summary|overview)\b",
    re.IGNORECASE,
)
_COMPARE_CUE_RE = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|more\s+than|less\s+than|fewer\s+than"
    r"|higher\s+than|lower\s+than|bigger\s+than|smaller\s+than|cheaper\s+than"
    r"|difference\s+between)\b",
    re.IGNORECASE,
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "at",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "in",
        "is",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whose",
        "why",
        "with",
    }
)

_ENTITY_NOUNS: frozenset[str] = frozenset(
    {
        "branch",
        "clinic",
        "depot",
        "office",
        "outlet",
        "shop",
        "site",
        "store",
        "warehouse",
    }
)

_ATTR_MODIFIERS: frozenset[str] = _ENTITY_NOUNS | frozenset(
    {"item", "no", "num", "number", "product"}
)

_NON_NAME_ATTR_STEMS: frozenset[str] = frozenset(
    {
        "address",
        "city",
        "code",
        "contact",
        "cost",
        "count",
        "date",
        "email",
        "group",
        "id",
        "island",
        "manag",
        "number",
        "phone",
        "pric",
        "qty",
        "quantity",
        "region",
        "status",
        "supervis",
    }
)

_NAME_COL_TOKENS: frozenset[str] = _ENTITY_NOUNS | frozenset(
    {"company", "entity", "item", "name", "product", "title"}
)

_QUALIFIER_STEMS: frozenset[str] = frozenset(
    {
        "area",
        "assistant",
        "backup",
        "clos",
        "deputy",
        "district",
        "emergency",
        "night",
        "previous",
        "regional",
        "secondary",
        "vice",
    }
)

_KV_META_LABELS: frozenset[str] = frozenset(
    {
        "attribute",
        "col 1",
        "date",
        "field",
        "key",
        "label",
        "metric",
        "parameter",
        "property",
        "report date",
        "setting",
    }
)

_KV_META_VALUES: frozenset[str] = frozenset(
    {
        "col 2",
        "data",
        "detail",
        "details",
        "info",
        "information",
        "val",
        "value",
        "values",
    }
)

_ROLE_COL_STEMS: frozenset[str] = frozenset(
    {
        "category",
        "function",
        "kind",
        "label",
        "position",
        "relationship",
        "role",
        "title",
        "type",
    }
)

# Column stems that hold the person/contact a role-like column names.
_PERSON_PRIMARY_STEMS: frozenset[str] = frozenset(
    {
        "approv",
        "assignee",
        "contact",
        "hold",
        "manag",
        "name",
        "own",
        "person",
    }
)
_PERSON_SECONDARY_STEMS: frozenset[str] = frozenset({"email", "phone"})

_GENERIC_ENTITY_WORDS: frozenset[str] = (
    _STOPWORDS
    | _ATTR_MODIFIERS
    | frozenset(
        {
            "active",
            "address",
            "area",
            "category",
            "city",
            "closed",
            "code",
            "contact",
            "default",
            "detail",
            "employee",
            "general",
            "group",
            "inactive",
            "island",
            "level",
            "manager",
            "name",
            "none",
            "normal",
            "open",
            "other",
            "pending",
            "person",
            "phone",
            "region",
            "sample",
            "staff",
            "standard",
            "status",
            "summary",
            "total",
            "type",
            "unknown",
            "zone",
        }
    )
)


@dataclass(frozen=True)
class Conflict:
    """One cross-file attribute disagreement for a matched entity."""

    entity: str
    attribute: str
    values: tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class _ColInfo:
    index: int
    column: str
    original_header: str
    sqltype: str
    stems: frozenset[str]
    is_name_col: bool


@dataclass(frozen=True)
class _TableData:
    table_name: str
    rel_key: str
    columns: tuple[_ColInfo, ...]
    rows: tuple[tuple[Any, ...], ...]


@dataclass(frozen=True)
class _EntityHit:
    table_idx: int
    row_idx: int
    col_idx: int
    raw_value: str
    norm_value: str


@dataclass(frozen=True)
class _KvEntry:
    label: str
    value: str
    stems: frozenset[str]


@dataclass(frozen=True)
class _VirtualFact:
    """An attribute named in a row VALUE (e.g. a role cell), not a column header."""

    attribute: str
    stems: frozenset[str]
    value: str
    col_name: str


@dataclass(frozen=True)
class _RoleLayout:
    role: _ColInfo
    primary: _ColInfo
    secondary: tuple[_ColInfo, ...]


def conflict_enabled() -> bool:
    """Return True when ``DOC_CONFLICT`` is explicitly enabled (default OFF)."""
    return os.environ.get(CONFLICT_ENV, "").strip().lower() in _FLAG_ON


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _stem_word(tok: str) -> str:
    if tok.startswith("manag"):
        return "manag"
    if tok.startswith("supervis"):
        return "supervis"
    if tok.startswith("suppli"):
        return "suppli"
    if tok.startswith("locat"):
        return "locat"
    if tok.startswith("pric"):
        return "pric"
    if len(tok) > 5 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 4 and tok.endswith("ed"):
        return tok[:-2]
    if len(tok) > 4 and tok.endswith("er"):
        return tok[:-2]
    if len(tok) > 4 and tok.endswith("es"):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is", "as", "os")):
        return tok[:-1]
    return tok


def _header_tokens(raw_header: str) -> list[str]:
    return [t for t in _norm_name(raw_header).split() if t not in _STOPWORDS]


@functools.lru_cache(maxsize=262144)
def _header_stems(raw_header: str) -> frozenset[str]:
    stemmed = [_stem_word(t) for t in _header_tokens(raw_header)]
    if not stemmed:
        return frozenset()
    filtered = [s for s in stemmed if s not in _ATTR_MODIFIERS]
    return frozenset(filtered if filtered else stemmed)


def _is_name_column(raw_header: str, stems: frozenset[str]) -> bool:
    raw_toks = set(_header_tokens(raw_header))
    if not (raw_toks & _NAME_COL_TOKENS):
        return False
    return not (stems & _NON_NAME_ATTR_STEMS)


def _question_stems(question: str) -> frozenset[str]:
    toks = _norm_name(question).split()
    stems: set[str] = set()
    for tok in toks:
        if tok in _STOPWORDS or tok in _ENTITY_NOUNS:
            continue
        stems.add(_stem_word(tok))
    return frozenset(stems)


def _norm_value(val: Any) -> str:
    if isinstance(val, str):
        return _norm_value_str(val)
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return str(int(val)) if val.is_integer() else str(val)
    return _norm_value_str(str(val))


@functools.lru_cache(maxsize=262144)
def _norm_value_str(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    s_num = re.sub(r"(?<=\d),(?=\d)", "", s)
    if re.fullmatch(r"-?\d+(?:\.\d+)?", s_num):
        f = float(s_num)
        return str(int(f)) if f.is_integer() else str(f)
    return re.sub(r"[^a-z0-9]+", " ", s.casefold()).strip()


@functools.lru_cache(maxsize=262144)
def _is_entity_candidate(raw_val: str) -> tuple[bool, str]:
    s = raw_val.strip()
    if not s:
        return False, ""
    norm = _norm_name(s)
    if not norm or norm in _GENERIC_ENTITY_WORDS or norm.isdigit():
        return False, ""
    if len(s) >= 6 or _CODE_ENTITY_RE.fullmatch(s) is not None:
        return True, norm
    return False, ""


def _is_code_like_link(val: Any) -> bool:
    if val is None:
        return False
    s = str(val).strip()
    return len(s) >= 4 and any(ch.isdigit() for ch in s)


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    with contextlib.suppress(AttributeError, sqlite3.Error):
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
    return conn


def _load_tables(db_path: Path) -> list[_TableData]:
    conn = _open_readonly(db_path)
    try:
        tbls = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "sheet_cards" not in tbls or "sheet_columns" not in tbls:
            return []
        cards = conn.execute(
            "SELECT table_name, rel_key FROM sheet_cards ORDER BY table_name"
        ).fetchall()
        if len({str(r[1]) for r in cards}) < 2:
            return []

        col_rows = conn.execute(
            'SELECT "table", "column", original_header, sqltype '
            'FROM sheet_columns ORDER BY "table", rowid'
        ).fetchall()
        cols_by_table: dict[str, list[_ColInfo]] = {}
        for tname, col_name, orig_hdr, sqltype in col_rows:
            tkey = str(tname)
            header = str(orig_hdr or col_name)
            stems = _header_stems(header)
            idx = len(cols_by_table.get(tkey, ()))
            cols_by_table.setdefault(tkey, []).append(
                _ColInfo(
                    index=idx,
                    column=str(col_name),
                    original_header=header,
                    sqltype=str(sqltype or "TEXT"),
                    stems=stems,
                    is_name_col=_is_name_column(header, stems),
                )
            )

        out: list[_TableData] = []
        for tname, rel_key in cards:
            tkey = str(tname)
            col_infos = cols_by_table.get(tkey, [])
            if not col_infos or tkey not in tbls:
                continue
            select_cols = ", ".join(_quote_ident(c.column) for c in col_infos)
            rows = conn.execute(f"SELECT {select_cols} FROM {_quote_ident(tkey)}").fetchall()
            out.append(
                _TableData(
                    table_name=tkey,
                    rel_key=str(rel_key),
                    columns=tuple(col_infos),
                    rows=tuple(tuple(r) for r in rows),
                )
            )
        return out
    finally:
        conn.close()


def _resolve_question_entities(
    tables: Sequence[_TableData],
    question: str,
) -> list[_EntityHit]:
    q_norm = _norm_name(question)
    if not q_norm:
        return []
    q_padded = f" {q_norm} "

    all_hits: list[_EntityHit] = []
    unique_hits: list[_EntityHit] = []
    for t_idx, tbl in enumerate(tables):
        text_cols = [c.index for c in tbl.columns if c.sqltype == "TEXT"]
        if not text_cols:
            continue
        freq: dict[tuple[int, str], int] = {}
        candidates: list[tuple[int, int, str, str]] = []
        for r_idx, row in enumerate(tbl.rows):
            for c_idx in text_cols:
                raw = row[c_idx]
                if raw is None:
                    continue
                raw_str = str(raw).strip()
                ok, val_norm = _is_entity_candidate(raw_str)
                if not ok:
                    continue
                if f" {val_norm} " not in q_padded:
                    continue
                freq[(c_idx, val_norm)] = freq.get((c_idx, val_norm), 0) + 1
                candidates.append((r_idx, c_idx, raw_str, val_norm))
        for r_idx, c_idx, raw_str, val_norm in candidates:
            hit = _EntityHit(
                table_idx=t_idx,
                row_idx=r_idx,
                col_idx=c_idx,
                raw_value=raw_str,
                norm_value=val_norm,
            )
            all_hits.append(hit)
            if freq.get((c_idx, val_norm), 0) == 1:
                unique_hits.append(hit)

    selected = (
        [h for h in all_hits if h.norm_value in {u.norm_value for u in unique_hits}]
        if unique_hits
        else all_hits
    )
    if len(selected) <= 1:
        return selected
    norms = {h.norm_value for h in selected}
    non_subsumed = {
        n for n in norms if not any(other != n and f" {n} " in f" {other} " for other in norms)
    }
    return [h for h in selected if h.norm_value in non_subsumed]


def _is_kv_table(tbl: _TableData) -> bool:
    if len(tbl.columns) < 2 or len(tbl.rows) < 5:
        return False
    if len(tbl.columns) > 2:
        total_extra = len(tbl.rows) * (len(tbl.columns) - 2)
        non_empty_extra = sum(
            1
            for row in tbl.rows
            for col in tbl.columns[2:]
            if row[col.index] is not None and str(row[col.index]).strip()
        )
        if total_extra == 0 or non_empty_extra / total_extra > 0.2:
            return False
    if tbl.columns[0].sqltype in ("INTEGER", "REAL"):
        return False
    if tbl.columns[0].is_name_col and bool(tbl.columns[1].stems & _NON_NAME_ATTR_STEMS):
        return False

    labels = [str(row[0]).strip() for row in tbl.rows if row[0] is not None and str(row[0]).strip()]
    if len(labels) < 4 or len(labels) * 2 < len(tbl.rows):
        return False

    short_count = sum(1 for lbl in labels if len(lbl) <= 40)
    if short_count / len(labels) < 0.85:
        return False

    code_count = sum(1 for lbl in labels if _CODE_ENTITY_RE.fullmatch(lbl) is not None)
    if code_count * 2 >= len(labels):
        return False

    non_num_count = sum(1 for lbl in labels if _NUM_LABEL_RE.fullmatch(lbl) is None)
    if non_num_count / len(labels) < 0.8:
        return False

    norm_labels = [_norm_name(lbl) or lbl.casefold() for lbl in labels]
    if len(set(norm_labels)) / len(norm_labels) < 0.8:
        return False

    non_empty_vals = sum(1 for row in tbl.rows if row[1] is not None and str(row[1]).strip())
    return non_empty_vals >= 3


def _extract_kv_entries(tbl: _TableData) -> tuple[_KvEntry, ...]:
    entries: list[_KvEntry] = []
    hdr_lbl = tbl.columns[0].original_header.strip()
    hdr_val = tbl.columns[1].original_header.strip()
    if (
        hdr_lbl
        and hdr_val
        and len(hdr_lbl) <= 40
        and _norm_name(hdr_lbl) not in _KV_META_LABELS
        and _norm_name(hdr_val) not in _KV_META_VALUES
        and _NUM_LABEL_RE.fullmatch(hdr_lbl) is None
        and _CODE_ENTITY_RE.fullmatch(hdr_lbl) is None
    ):
        hdr_stems = _header_stems(hdr_lbl)
        if hdr_stems:
            entries.append(_KvEntry(label=hdr_lbl, value=hdr_val, stems=hdr_stems))

    for row in tbl.rows:
        raw_lbl = row[0]
        raw_val = row[1]
        if raw_lbl is None or raw_val is None:
            continue
        lbl = str(raw_lbl).strip()
        val = str(raw_val).strip()
        if not lbl or not val:
            continue
        entries.append(_KvEntry(label=lbl, value=val, stems=_header_stems(lbl)))
    return tuple(entries)


def _is_role_like_values(tbl: _TableData, col: _ColInfo) -> bool:
    """True when a column reads like a set of role/type phrases (low cardinality or multi-word)."""
    vals: list[str] = []
    for row in tbl.rows:
        raw = row[col.index]
        if raw is None:
            continue
        s = str(raw).strip()
        if s:
            vals.append(s)
    if not vals:
        return False
    distinct = len({_norm_value(v) for v in vals})
    if distinct <= max(2, int(len(vals) * 0.6)):
        return True
    phrase_like = sum(1 for v in vals if len(_norm_name(v).split()) >= 2)
    return phrase_like / len(vals) >= 0.3


def _detect_role_layouts(tbl: _TableData) -> tuple[_RoleLayout, ...]:
    """Find role-like text columns paired with the person/contact column they label."""
    text_cols = [c for c in tbl.columns if c.sqltype == "TEXT"]
    layouts: list[_RoleLayout] = []
    for role_col in text_cols:
        if role_col.is_name_col or not (role_col.stems & _ROLE_COL_STEMS):
            continue
        if not _is_role_like_values(tbl, role_col):
            continue
        others = [c for c in text_cols if c.index != role_col.index]
        primary: _ColInfo | None = None
        for cand in others:
            if cand.stems & _PERSON_PRIMARY_STEMS:
                primary = cand
                break
        if primary is None and len(others) == 1:
            primary = others[0]
        if primary is None:
            continue
        secondary = tuple(
            c
            for c in others
            if c.index != primary.index and bool(c.stems & _PERSON_SECONDARY_STEMS)
        )
        layouts.append(_RoleLayout(role=role_col, primary=primary, secondary=secondary))
    return tuple(layouts)


def _build_virtual_facts(tbl: _TableData) -> tuple[tuple[_VirtualFact, ...], ...] | None:
    """Per-row virtual facts for attributes named in role values; ``None`` when none apply."""
    layouts = _detect_role_layouts(tbl)
    if not layouts:
        return None
    per_row: list[tuple[_VirtualFact, ...]] = []
    for row in tbl.rows:
        facts: list[_VirtualFact] = []
        for layout in layouts:
            raw_role = row[layout.role.index]
            if raw_role is None:
                continue
            role_val = str(raw_role).strip()
            if not role_val:
                continue
            role_stems = _header_stems(role_val)
            if not role_stems:
                continue
            raw_primary = row[layout.primary.index]
            if raw_primary is not None:
                primary_val = str(raw_primary).strip()
                if primary_val:
                    facts.append(
                        _VirtualFact(
                            attribute=role_val,
                            stems=role_stems,
                            value=primary_val,
                            col_name=layout.primary.column,
                        )
                    )
            for sec in layout.secondary:
                raw_sec = row[sec.index]
                if raw_sec is None:
                    continue
                sec_val = str(raw_sec).strip()
                if not sec_val:
                    continue
                attribute = f"{role_val} {sec.original_header}"
                attr_stems = _header_stems(attribute)
                if not attr_stems:
                    continue
                facts.append(
                    _VirtualFact(
                        attribute=attribute,
                        stems=attr_stems,
                        value=sec_val,
                        col_name=sec.column,
                    )
                )
        per_row.append(tuple(facts))
    return tuple(per_row)


def _contains_bounded_token(haystack_cf: str, needle_cf: str) -> bool:
    pat = re.compile(rf"(?<![a-z0-9]){re.escape(needle_cf)}(?![a-z0-9])")
    return pat.search(haystack_cf) is not None


def _row_links_to_kv(
    tbl_a: _TableData,
    row_a: tuple[Any, ...],
    kv_entries: Sequence[_KvEntry],
) -> bool:
    kv_texts_cf = [e.value.casefold() for e in kv_entries if e.value]
    if not kv_texts_cf:
        return False
    kv_norms = [f" {_norm_name(e.value)} " for e in kv_entries if e.value]

    for ca in tbl_a.columns:
        raw = row_a[ca.index]
        if raw is None:
            continue
        s = str(raw).strip()
        if not s:
            continue
        s_cf = s.casefold()
        if (
            _CODE_ENTITY_RE.fullmatch(s) is not None
            and len(s) >= 4
            and any(_contains_bounded_token(v_cf, s_cf) for v_cf in kv_texts_cf)
        ):
            return True
        if ca.is_name_col and len(s) >= 6:
            norm_s = _norm_name(s)
            if not norm_s or norm_s in _GENERIC_ENTITY_WORDS or norm_s.isdigit():
                continue
            if any(_contains_bounded_token(v_cf, s_cf) for v_cf in kv_texts_cf):
                return True
            padded_s = f" {norm_s} "
            if any(padded_s in v_norm for v_norm in kv_norms):
                return True
    return False


@functools.lru_cache(maxsize=262144)
def _norm_name_cached(raw: str) -> str:
    return _norm_name(raw)


def _rows_linked(
    tbl_a: _TableData,
    row_a: tuple[Any, ...],
    tbl_b: _TableData,
    row_b: tuple[Any, ...],
    matched_norms: set[str],
) -> bool:
    for ca in tbl_a.columns:
        va = row_a[ca.index]
        na = _norm_value(va)
        if not na:
            continue
        for cb in tbl_b.columns:
            vb = row_b[cb.index]
            nb = _norm_value(vb)
            if not nb or na != nb:
                continue
            headers_match = ca.column == cb.column or bool(ca.stems & cb.stems)
            if headers_match and _is_code_like_link(va) and _is_code_like_link(vb):
                return True
            if ca.is_name_col and cb.is_name_col:
                return True

    if matched_norms:
        norms_a = {
            _norm_name_cached(str(row_a[c.index]))
            for c in tbl_a.columns
            if c.sqltype == "TEXT" and row_a[c.index] is not None
        }
        norms_b = {
            _norm_name_cached(str(row_b[c.index]))
            for c in tbl_b.columns
            if c.sqltype == "TEXT" and row_b[c.index] is not None
        }
        if matched_norms & norms_a & norms_b:
            return True
    return False


def _stems_compare(stems_a: frozenset[str], stems_b: frozenset[str]) -> bool:
    if not stems_a or not stems_b:
        return False
    if stems_a == stems_b:
        return True
    if {stems_a, stems_b} == {frozenset({"phone"}), frozenset({"contact"})}:
        return True
    if not (stems_a & stems_b):
        return False
    if not (stems_a <= stems_b or stems_b <= stems_a):
        return False
    extra = stems_a ^ stems_b
    return not (extra & (_QUALIFIER_STEMS | _NON_NAME_ATTR_STEMS))


def _attribute_stems_match_question(
    stems_a: frozenset[str],
    stems_b: frozenset[str],
    q_stems: frozenset[str],
) -> bool:
    combined = stems_a | stems_b
    if combined & q_stems:
        return True
    if "phone" in q_stems and stems_a == stems_b == frozenset({"contact"}):
        return True
    return "contact" in q_stems and stems_a == stems_b == frozenset({"phone"})


def _clean_attr_label_texts(header_a: str, header_b: str, fallback: str) -> str:
    cand_a = " ".join(header_a.replace("_", " ").split())
    cand_b = " ".join(header_b.replace("_", " ").split())
    if cand_a.casefold() != cand_b.casefold():
        core_a = " ".join(w for w in cand_a.split() if w.casefold() not in _ATTR_MODIFIERS)
        core_b = " ".join(w for w in cand_b.split() if w.casefold() not in _ATTR_MODIFIERS)
        if core_a and core_a.casefold() == core_b.casefold():
            return core_a if core_a.isupper() else core_a.lower()
    picked = cand_a if len(cand_a) <= len(cand_b) else cand_b
    if not picked:
        picked = fallback.replace("_", " ")
    return picked if picked.isupper() else picked.lower()


def _record_conflict(
    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]],
    *,
    entity_key: str,
    entity_label: str,
    stems_a: frozenset[str],
    header_a: str,
    col_a: str,
    val_a: Any,
    rel_key_a: str,
    table_a: str,
    stems_b: frozenset[str],
    header_b: str,
    val_b: Any,
    rel_key_b: str,
    table_b: str,
) -> None:
    attr_label = _clean_attr_label_texts(header_a, header_b, col_a)
    attr_key = "|".join(sorted(stems_a & stems_b or (stems_a | stems_b)))
    bucket_key = (entity_key, attr_key)
    if bucket_key not in grouped:
        grouped[bucket_key] = (entity_label, attr_label, set())
    entries = grouped[bucket_key][2]
    entries.add((rel_key_a, table_a, str(val_a).strip()))
    entries.add((rel_key_b, table_b, str(val_b).strip()))


def _compare_row_pair(
    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]],
    *,
    entity_key: str,
    entity_label: str,
    q_stems: frozenset[str],
    tbl_a: _TableData,
    row_a: tuple[Any, ...],
    tbl_b: _TableData,
    row_b: tuple[Any, ...],
) -> None:
    for ca in tbl_a.columns:
        va = row_a[ca.index]
        na = _norm_value(va)
        if not na:
            continue
        for cb in tbl_b.columns:
            if not _stems_compare(ca.stems, cb.stems):
                continue
            if not _attribute_stems_match_question(ca.stems, cb.stems, q_stems):
                continue
            vb = row_b[cb.index]
            nb = _norm_value(vb)
            if not nb or na == nb:
                continue
            _record_conflict(
                grouped,
                entity_key=entity_key,
                entity_label=entity_label,
                stems_a=ca.stems,
                header_a=ca.original_header,
                col_a=ca.column,
                val_a=va,
                rel_key_a=tbl_a.rel_key,
                table_a=tbl_a.table_name,
                stems_b=cb.stems,
                header_b=cb.original_header,
                val_b=vb,
                rel_key_b=tbl_b.rel_key,
                table_b=tbl_b.table_name,
            )


def _compare_row_to_kv(
    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]],
    *,
    entity_key: str,
    entity_label: str,
    q_stems: frozenset[str],
    tbl_a: _TableData,
    row_a: tuple[Any, ...],
    tbl_kv: _TableData,
    kv_entries: Sequence[_KvEntry],
) -> None:
    for ca in tbl_a.columns:
        va = row_a[ca.index]
        na = _norm_value(va)
        if not na:
            continue
        for entry in kv_entries:
            if not _stems_compare(ca.stems, entry.stems):
                continue
            if not _attribute_stems_match_question(ca.stems, entry.stems, q_stems):
                continue
            nb = _norm_value(entry.value)
            if not nb or na == nb:
                continue
            _record_conflict(
                grouped,
                entity_key=entity_key,
                entity_label=entity_label,
                stems_a=ca.stems,
                header_a=ca.original_header,
                col_a=ca.column,
                val_a=va,
                rel_key_a=tbl_a.rel_key,
                table_a=tbl_a.table_name,
                stems_b=entry.stems,
                header_b=entry.label,
                val_b=entry.value,
                rel_key_b=tbl_kv.rel_key,
                table_b=tbl_kv.table_name,
            )


def _virtual_stems_match(
    stems_a: frozenset[str],
    stems_b: frozenset[str],
    q_stems: frozenset[str] | None,
) -> bool:
    if not _stems_compare(stems_a, stems_b):
        return False
    if q_stems is None:
        return True
    return _attribute_stems_match_question(stems_a, stems_b, q_stems)


def _compare_virtual_to_kv(
    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]],
    *,
    entity_key: str,
    entity_label: str,
    q_stems: frozenset[str] | None,
    facts: Sequence[_VirtualFact],
    tbl_a: _TableData,
    tbl_kv: _TableData,
    kv_entries: Sequence[_KvEntry],
) -> None:
    for fact in facts:
        nf = _norm_value(fact.value)
        if not nf:
            continue
        for entry in kv_entries:
            if not _virtual_stems_match(fact.stems, entry.stems, q_stems):
                continue
            nb = _norm_value(entry.value)
            if not nb or nf == nb:
                continue
            _record_conflict(
                grouped,
                entity_key=entity_key,
                entity_label=entity_label,
                stems_a=fact.stems,
                header_a=fact.attribute,
                col_a=fact.col_name,
                val_a=fact.value,
                rel_key_a=tbl_a.rel_key,
                table_a=tbl_a.table_name,
                stems_b=entry.stems,
                header_b=entry.label,
                val_b=entry.value,
                rel_key_b=tbl_kv.rel_key,
                table_b=tbl_kv.table_name,
            )


def _compare_virtual_pair(
    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]],
    *,
    entity_key: str,
    entity_label: str,
    q_stems: frozenset[str] | None,
    facts_a: Sequence[_VirtualFact],
    facts_b: Sequence[_VirtualFact],
    tbl_a: _TableData,
    tbl_b: _TableData,
) -> None:
    for fact_a in facts_a:
        na = _norm_value(fact_a.value)
        if not na:
            continue
        for fact_b in facts_b:
            if not _virtual_stems_match(fact_a.stems, fact_b.stems, q_stems):
                continue
            nb = _norm_value(fact_b.value)
            if not nb or na == nb:
                continue
            _record_conflict(
                grouped,
                entity_key=entity_key,
                entity_label=entity_label,
                stems_a=fact_a.stems,
                header_a=fact_a.attribute,
                col_a=fact_a.col_name,
                val_a=fact_a.value,
                rel_key_a=tbl_a.rel_key,
                table_a=tbl_a.table_name,
                stems_b=fact_b.stems,
                header_b=fact_b.attribute,
                val_b=fact_b.value,
                rel_key_b=tbl_b.rel_key,
                table_b=tbl_b.table_name,
            )


def find_conflicts(sheets_db: Path | str | None, question: str) -> list[Conflict]:
    """Detect deterministic cross-file value disagreements for a single-entity lookup."""
    if sheets_db is None or not question or not question.strip():
        return []
    if _AGGREGATE_CUE_RE.search(question) or _COMPARE_CUE_RE.search(question):
        return []

    db_path = Path(sheets_db)
    if not db_path.is_file():
        return []
    try:
        tables = _load_tables(db_path)
    except (sqlite3.Error, OSError, ValueError):
        return []
    if len(tables) < 2:
        return []

    row_tables = [t for t in tables if not _is_kv_table(t)]
    kv_tables = [t for t in tables if _is_kv_table(t)]
    if not row_tables:
        return []

    hits = _resolve_question_entities(row_tables, question)
    if not hits:
        return []

    q_stems = _question_stems(question)
    if not q_stems:
        return []

    kv_entries_by_table = {tbl.table_name: _extract_kv_entries(tbl) for tbl in kv_tables}
    virtual_by_table = {tbl.table_name: _build_virtual_facts(tbl) for tbl in row_tables}

    hits_by_row: dict[tuple[int, int], list[_EntityHit]] = {}
    for h in hits:
        hits_by_row.setdefault((h.table_idx, h.row_idx), []).append(h)

    if len(hits_by_row) > _MAX_ENTITY_ROWS:
        return []  # many rows match (a category word, not one entity): no lookup conflict check
    deadline = time.monotonic() + _DEADLINE_S

    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]] = {}
    seen_pairs: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    seen_kv_links: set[tuple[int, int, str]] = set()

    for (ta_idx, ra_idx), row_hits in hits_by_row.items():
        tbl_a = row_tables[ta_idx]
        row_a = tbl_a.rows[ra_idx]
        matched_norms = {h.norm_value for h in row_hits}
        entity_label = min((h.raw_value for h in row_hits), key=lambda s: (len(s), s))
        entity_key = _norm_name(entity_label)

        for tb_idx, tbl_b in enumerate(row_tables):
            if tb_idx == ta_idx or tbl_b.rel_key == tbl_a.rel_key:
                continue
            for rb_idx, row_b in enumerate(tbl_b.rows):
                if time.monotonic() > deadline:
                    return []
                left = (ta_idx, ra_idx)
                right = (tb_idx, rb_idx)
                pair_key = (left, right) if left <= right else (right, left)
                if pair_key in seen_pairs:
                    continue
                if not _rows_linked(tbl_a, row_a, tbl_b, row_b, matched_norms):
                    continue
                seen_pairs.add(pair_key)
                _compare_row_pair(
                    grouped,
                    entity_key=entity_key,
                    entity_label=entity_label,
                    q_stems=q_stems,
                    tbl_a=tbl_a,
                    row_a=row_a,
                    tbl_b=tbl_b,
                    row_b=row_b,
                )
                facts_a = virtual_by_table.get(tbl_a.table_name)
                facts_b = virtual_by_table.get(tbl_b.table_name)
                if facts_a and facts_b and facts_a[ra_idx] and facts_b[rb_idx]:
                    _compare_virtual_pair(
                        grouped,
                        entity_key=entity_key,
                        entity_label=entity_label,
                        q_stems=q_stems,
                        facts_a=facts_a[ra_idx],
                        facts_b=facts_b[rb_idx],
                        tbl_a=tbl_a,
                        tbl_b=tbl_b,
                    )

        for tbl_kv in kv_tables:
            if tbl_kv.rel_key == tbl_a.rel_key:
                continue
            kv_link_key = (ta_idx, ra_idx, tbl_kv.table_name)
            if kv_link_key in seen_kv_links:
                continue
            kv_entries = kv_entries_by_table[tbl_kv.table_name]
            if not _row_links_to_kv(tbl_a, row_a, kv_entries):
                continue
            seen_kv_links.add(kv_link_key)
            _compare_row_to_kv(
                grouped,
                entity_key=entity_key,
                entity_label=entity_label,
                q_stems=q_stems,
                tbl_a=tbl_a,
                row_a=row_a,
                tbl_kv=tbl_kv,
                kv_entries=kv_entries,
            )
            facts_a = virtual_by_table.get(tbl_a.table_name)
            if facts_a and facts_a[ra_idx]:
                _compare_virtual_to_kv(
                    grouped,
                    entity_key=entity_key,
                    entity_label=entity_label,
                    q_stems=q_stems,
                    facts=facts_a[ra_idx],
                    tbl_a=tbl_a,
                    tbl_kv=tbl_kv,
                    kv_entries=kv_entries,
                )

    conflicts: list[Conflict] = []
    for entity_label, attr_label, entries in grouped.values():
        distinct_vals = {_norm_value(val) for _, _, val in entries}
        if len(distinct_vals) < 2:
            continue
        sorted_entries = tuple(sorted(entries, key=lambda item: (item[0], item[1], item[2])))
        conflicts.append(
            Conflict(
                entity=entity_label,
                attribute=attr_label,
                values=sorted_entries,
            )
        )

    conflicts.sort(key=lambda c: (c.entity.casefold(), c.attribute.casefold(), c.values))
    return conflicts[:_MAX_CONFLICTS]


_SCAN_SKIP_ATTR_STEMS: frozenset[str] = frozenset(
    {
        "col",
        "date",
        "determinism",
        "index",
        "modified",
        "note",
        "prepared",
        "purpose",
        "report",
        "row",
        "seq",
        "updated",
    }
)
_HIGH_PRIORITY_ATTR_STEMS: frozenset[str] = frozenset(
    {
        "manag",
        "supervis",
        "director",
        "lead",
        "head",
        "owner",
        "contact",
        "phone",
        "email",
        "address",
        "status",
        "department",
        "title",
        "role",
        "locat",
    }
)


_SCAN_CODE_KEY_RE = re.compile(r"^[A-Za-z]{1,6}[-_]?[A-Za-z0-9]{1,8}[-_]?\d[A-Za-z0-9_-]{0,12}$")
_OPERATIONAL_TABLE_STEMS: frozenset[str] = frozenset(
    {"qty", "quantity", "stock", "bin", "shelf", "stockroom", "reorder", "expir", "counted"}
)


def _is_operational_stock_table(tbl: _TableData) -> bool:
    """Return True when a table is a per-site operational inventory/stock/count ledger."""
    hits = sum(1 for c in tbl.columns if bool(c.stems & _OPERATIONAL_TABLE_STEMS))
    return hits >= 2


def _is_strict_code_key(val: Any) -> bool:
    if val is None:
        return False
    s = str(val).strip()
    return len(s) >= 4 and " " not in s and _SCAN_CODE_KEY_RE.fullmatch(s) is not None


def _pick_entity_label(tbl: _TableData, row: tuple[Any, ...]) -> str:
    for col in tbl.columns:
        if col.is_name_col:
            raw = row[col.index]
            if raw is not None and len(str(raw).strip()) >= 3:
                return str(raw).strip()
    for col in tbl.columns:
        raw = row[col.index]
        if raw is not None and _is_code_like_link(raw):
            return str(raw).strip()
    for col in tbl.columns:
        if col.sqltype == "TEXT":
            raw = row[col.index]
            if raw is not None and str(raw).strip():
                return str(raw).strip()
    return ""


def _col_uniqueness(
    tbl: _TableData, col_idx: int, *, require_code: bool = False
) -> tuple[float, int]:
    vals: list[str] = []
    code_hits = 0
    for row in tbl.rows:
        raw = row[col_idx]
        if raw is None:
            continue
        nv = _norm_value(raw)
        if not nv:
            continue
        vals.append(nv)
        if require_code and _is_strict_code_key(raw):
            code_hits += 1
    if not vals:
        return 0.0, 0
    if require_code and (code_hits / len(vals)) < 0.7:
        return 0.0, 0
    return len(set(vals)) / len(vals), len(vals)


def _find_scan_link_pairs(
    tbl_a: _TableData,
    tbl_b: _TableData,
) -> list[tuple[_ColInfo, _ColInfo]]:
    """Find key column pairs linking two row tables from different files."""
    both_operational = _is_operational_stock_table(tbl_a) and _is_operational_stock_table(tbl_b)
    pairs: list[tuple[int, _ColInfo, _ColInfo]] = []
    for ca in tbl_a.columns:
        if ca.sqltype != "TEXT":
            continue
        for cb in tbl_b.columns:
            if cb.sqltype != "TEXT":
                continue
            headers_match = ca.column == cb.column or bool(ca.stems & cb.stems)
            if headers_match and not (ca.is_name_col and cb.is_name_col):
                ua, na = _col_uniqueness(tbl_a, ca.index, require_code=True)
                ub, nb = _col_uniqueness(tbl_b, cb.index, require_code=True)
                if na >= 1 and nb >= 1 and ua >= 0.7 and ub >= 0.7:
                    pairs.append((0, ca, cb))
                    continue
            if not both_operational and ca.is_name_col and cb.is_name_col:
                ua, na = _col_uniqueness(tbl_a, ca.index, require_code=False)
                ub, nb = _col_uniqueness(tbl_b, cb.index, require_code=False)
                if na >= 1 and nb >= 1 and ua >= 0.7 and ub >= 0.7:
                    pairs.append((1, ca, cb))
    pairs.sort(key=lambda t: (t[0], t[1].column, t[2].column))
    return [(ca, cb) for _, ca, cb in pairs]


def _attr_scan_priority(attr_label: str) -> int:
    stems = _header_stems(attr_label)
    if stems & _HIGH_PRIORITY_ATTR_STEMS:
        return 0
    if stems == frozenset({"code"}) or stems == frozenset({"id"}):
        return 2
    return 1


def _scan_compare_row_pair(
    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]],
    *,
    entity_key: str,
    entity_label: str,
    tbl_a: _TableData,
    row_a: tuple[Any, ...],
    tbl_b: _TableData,
    row_b: tuple[Any, ...],
    skip_col_a: int,
    skip_col_b: int,
) -> None:
    for ca in tbl_a.columns:
        if ca.index == skip_col_a or not ca.stems or (ca.stems <= _SCAN_SKIP_ATTR_STEMS):
            continue
        va = row_a[ca.index]
        na = _norm_value(va)
        if not na:
            continue
        for cb in tbl_b.columns:
            if cb.index == skip_col_b or not cb.stems or (cb.stems <= _SCAN_SKIP_ATTR_STEMS):
                continue
            if not _stems_compare(ca.stems, cb.stems):
                continue
            vb = row_b[cb.index]
            nb = _norm_value(vb)
            if not nb or na == nb:
                continue
            _record_conflict(
                grouped,
                entity_key=entity_key,
                entity_label=entity_label,
                stems_a=ca.stems,
                header_a=ca.original_header,
                col_a=ca.column,
                val_a=va,
                rel_key_a=tbl_a.rel_key,
                table_a=tbl_a.table_name,
                stems_b=cb.stems,
                header_b=cb.original_header,
                val_b=vb,
                rel_key_b=tbl_b.rel_key,
                table_b=tbl_b.table_name,
            )


def _scan_compare_row_to_kv(
    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]],
    *,
    entity_key: str,
    entity_label: str,
    tbl_a: _TableData,
    row_a: tuple[Any, ...],
    tbl_kv: _TableData,
    kv_entries: Sequence[_KvEntry],
) -> None:
    for ca in tbl_a.columns:
        if not ca.stems or (ca.stems <= _SCAN_SKIP_ATTR_STEMS):
            continue
        va = row_a[ca.index]
        na = _norm_value(va)
        if not na:
            continue
        for entry in kv_entries:
            if not entry.stems or (entry.stems <= _SCAN_SKIP_ATTR_STEMS):
                continue
            if not _stems_compare(ca.stems, entry.stems):
                continue
            nb = _norm_value(entry.value)
            if not nb or na == nb:
                continue
            _record_conflict(
                grouped,
                entity_key=entity_key,
                entity_label=entity_label,
                stems_a=ca.stems,
                header_a=ca.original_header,
                col_a=ca.column,
                val_a=va,
                rel_key_a=tbl_a.rel_key,
                table_a=tbl_a.table_name,
                stems_b=entry.stems,
                header_b=entry.label,
                val_b=entry.value,
                rel_key_b=tbl_kv.rel_key,
                table_b=tbl_kv.table_name,
            )


_KV_CODE_FINDER_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,5}-?\d{2,}(?![A-Za-z0-9])")


def _precompute_kv_matcher(
    kv_entries: Sequence[_KvEntry],
) -> tuple[frozenset[str], str, str]:
    """Precompute fast code set and normalized haystacks for a KV table."""
    vals = [e.value for e in kv_entries if e.value]
    if not vals:
        return frozenset(), "", ""
    blob_cf = " | ".join(v.casefold() for v in vals)
    codes = frozenset(m.group(0).casefold() for m in _KV_CODE_FINDER_RE.finditer(blob_cf))
    blob_norm = " " + " | ".join(_norm_name_cached(v) for v in vals) + " "
    return codes, blob_cf, blob_norm


def _row_links_to_kv_fast(
    tbl_a: _TableData,
    row_a: tuple[Any, ...],
    kv_codes: frozenset[str],
    kv_blob_cf: str,
    kv_blob_norm: str,
    candidate_cols: Sequence[_ColInfo],
) -> bool:
    if not kv_blob_cf:
        return False
    for ca in candidate_cols:
        raw = row_a[ca.index]
        if raw is None:
            continue
        s = str(raw).strip()
        if not s:
            continue
        s_cf = s.casefold()
        if kv_codes and len(s) >= 4 and s_cf in kv_codes:
            return True
        if ca.is_name_col and len(s) >= 6:
            norm_s = _norm_name_cached(s)
            if not norm_s or norm_s in _GENERIC_ENTITY_WORDS or norm_s.isdigit():
                continue
            if f" {norm_s} " in kv_blob_norm:
                return True
    return False


def scan_all_conflicts_ranked(
    sheets_db: Path | str | None,
    *,
    allowed_files: Sequence[str] | None = None,
    max_conflicts: int = 10,
    deadline_s: float = _DEADLINE_S,
) -> list[tuple[Conflict, int]]:
    """Scan all cross-file keyed entities for disagreements without requiring a named entity.

    Returns ``(Conflict, entity_disagreement_count)`` sorted by how many fields disagree
    for each entity (descending), then attribute priority (profile/manager attributes first),
    then entity/attribute name deterministically.
    """
    if sheets_db is None:
        return []
    db_path = Path(sheets_db)
    if not db_path.is_file():
        return []
    try:
        tables = _load_tables(db_path)
    except (sqlite3.Error, OSError, ValueError):
        return []
    if len(tables) < 2:
        return []

    allowed_set = {str(f) for f in (allowed_files or ()) if f}
    row_tables = [t for t in tables if not _is_kv_table(t)]
    kv_tables = [t for t in tables if _is_kv_table(t)]
    if not row_tables:
        return []

    kv_entries_by_table = {tbl.table_name: _extract_kv_entries(tbl) for tbl in kv_tables}
    kv_matchers_by_table = {
        tname: _precompute_kv_matcher(entries) for tname, entries in kv_entries_by_table.items()
    }
    virtual_by_table = {tbl.table_name: _build_virtual_facts(tbl) for tbl in row_tables}
    deadline = time.monotonic() + float(deadline_s)

    grouped: dict[tuple[str, str], tuple[str, str, set[tuple[str, str, str]]]] = {}

    def _pair_in_scope(rel_a: str, rel_b: str) -> bool:
        if not allowed_set:
            return True
        if len(allowed_set) >= 2:
            return rel_a in allowed_set and rel_b in allowed_set
        return rel_a in allowed_set or rel_b in allowed_set

    # 1. Row-table <-> KV-table scan (precomputed O(1) code + name lookup)
    for tbl_a in row_tables:
        link_cols_a = [
            c
            for c in tbl_a.columns
            if c.sqltype == "TEXT"
            and (c.is_name_col or bool(c.stems & frozenset({"code", "id", "sku"})))
        ] or [c for c in tbl_a.columns if c.sqltype == "TEXT"]
        for tbl_kv in kv_tables:
            if time.monotonic() > deadline:
                break
            if tbl_kv.rel_key == tbl_a.rel_key or not _pair_in_scope(tbl_a.rel_key, tbl_kv.rel_key):
                continue
            kv_entries = kv_entries_by_table[tbl_kv.table_name]
            if not kv_entries:
                continue
            kv_codes, kv_blob_cf, kv_blob_norm = kv_matchers_by_table[tbl_kv.table_name]
            facts_a = virtual_by_table.get(tbl_a.table_name)
            for ra_idx, row_a in enumerate(tbl_a.rows):
                if not _row_links_to_kv_fast(
                    tbl_a, row_a, kv_codes, kv_blob_cf, kv_blob_norm, link_cols_a
                ):
                    continue
                entity_label = _pick_entity_label(tbl_a, row_a)
                if not entity_label:
                    continue
                entity_key = _norm_name_cached(entity_label)
                if not entity_key:
                    continue
                _scan_compare_row_to_kv(
                    grouped,
                    entity_key=entity_key,
                    entity_label=entity_label,
                    tbl_a=tbl_a,
                    row_a=row_a,
                    tbl_kv=tbl_kv,
                    kv_entries=kv_entries,
                )
                if facts_a and facts_a[ra_idx]:
                    _compare_virtual_to_kv(
                        grouped,
                        entity_key=entity_key,
                        entity_label=entity_label,
                        q_stems=None,
                        facts=facts_a[ra_idx],
                        tbl_a=tbl_a,
                        tbl_kv=tbl_kv,
                        kv_entries=kv_entries,
                    )

    # 2. Row-table <-> Row-table scan via hash-indexed key columns
    n_row = len(row_tables)
    for i in range(n_row):
        if time.monotonic() > deadline:
            break
        tbl_a = row_tables[i]
        for j in range(i + 1, n_row):
            if time.monotonic() > deadline:
                break
            tbl_b = row_tables[j]
            if tbl_a.rel_key == tbl_b.rel_key or not _pair_in_scope(tbl_a.rel_key, tbl_b.rel_key):
                continue
            link_pairs = _find_scan_link_pairs(tbl_a, tbl_b)
            if not link_pairs:
                continue
            ca_link, cb_link = link_pairs[0]
            b_index: dict[str, list[int]] = {}
            for rb_idx, row_b in enumerate(tbl_b.rows):
                kb = _norm_value(row_b[cb_link.index])
                if kb and kb not in _GENERIC_ENTITY_WORDS:
                    b_index.setdefault(kb, []).append(rb_idx)
            if not b_index:
                continue
            facts_a = virtual_by_table.get(tbl_a.table_name)
            facts_b = virtual_by_table.get(tbl_b.table_name)
            for ra_idx, row_a in enumerate(tbl_a.rows):
                if time.monotonic() > deadline:
                    break
                ka = _norm_value(row_a[ca_link.index])
                if not ka or ka not in b_index:
                    continue
                entity_label = _pick_entity_label(tbl_a, row_a) or str(row_a[ca_link.index]).strip()
                entity_key = _norm_name(entity_label) or ka
                for rb_idx in b_index[ka]:
                    _scan_compare_row_pair(
                        grouped,
                        entity_key=entity_key,
                        entity_label=entity_label,
                        tbl_a=tbl_a,
                        row_a=row_a,
                        tbl_b=tbl_b,
                        row_b=tbl_b.rows[rb_idx],
                        skip_col_a=ca_link.index,
                        skip_col_b=cb_link.index,
                    )
                    if facts_a and facts_b and facts_a[ra_idx] and facts_b[rb_idx]:
                        _compare_virtual_pair(
                            grouped,
                            entity_key=entity_key,
                            entity_label=entity_label,
                            q_stems=None,
                            facts_a=facts_a[ra_idx],
                            facts_b=facts_b[rb_idx],
                            tbl_a=tbl_a,
                            tbl_b=tbl_b,
                        )

    per_entity_counts: dict[str, int] = {}
    valid_items: list[tuple[str, Conflict]] = []
    for (entity_key, _attr_key), (entity_label, attr_label, entries) in grouped.items():
        distinct_vals = {_norm_value(val) for _, _, val in entries}
        if len(distinct_vals) < 2:
            continue
        sorted_entries = tuple(sorted(entries, key=lambda item: (item[0], item[1], item[2])))
        per_entity_counts[entity_key] = per_entity_counts.get(entity_key, 0) + 1
        valid_items.append(
            (
                entity_key,
                Conflict(
                    entity=entity_label,
                    attribute=attr_label,
                    values=sorted_entries,
                ),
            )
        )

    ranked = [(c, per_entity_counts[ekey]) for ekey, c in valid_items]
    ranked.sort(
        key=lambda item: (
            -item[1],
            _attr_scan_priority(item[0].attribute),
            item[0].entity.casefold(),
            item[0].attribute.casefold(),
            item[0].values,
        )
    )
    return ranked[: max(1, int(max_conflicts))]


def scan_all_conflicts(
    sheets_db: Path | str | None,
    *,
    allowed_files: Sequence[str] | None = None,
    max_conflicts: int = 10,
    deadline_s: float = _DEADLINE_S,
) -> list[Conflict]:
    """Scan all cross-file keyed entities and return ranked ``Conflict`` objects."""
    return [
        c
        for c, _ in scan_all_conflicts_ranked(
            sheets_db,
            allowed_files=allowed_files,
            max_conflicts=max_conflicts,
            deadline_s=deadline_s,
        )
    ]


def _spoken_file_stem(file_name: str) -> str:
    stem = Path(file_name).stem.replace("_", " ")
    return " ".join(stem.split())


def _pick_two_distinct_values(
    values: tuple[tuple[str, str, str], ...],
) -> tuple[tuple[str, str], tuple[str, str]]:
    first = (_spoken_file_stem(values[0][0]), values[0][2])
    first_norm = _norm_value(first[1])
    for file_name, _, raw_val in values[1:]:
        if _norm_value(raw_val) != first_norm:
            return first, (_spoken_file_stem(file_name), raw_val)
    return first, (_spoken_file_stem(values[1][0]), values[1][2])


def conflict_sentence(conflicts: Sequence[Conflict]) -> str:
    """Render up to 3 conflicts into a speakable string <= 45 words."""
    if not conflicts:
        return ""

    items = list(conflicts[:_MAX_CONFLICTS])
    pairs = [(c, *_pick_two_distinct_values(c.values)) for c in items if len(c.values) >= 2]
    if not pairs:
        return ""

    full = " ".join(
        f"Your files disagree on {c.attribute} for {c.entity}: {fa} says {va}, {fb} says {vb}."
        for c, (fa, va), (fb, vb) in pairs
    )
    if len(full.split()) <= _MAX_SENTENCE_WORDS:
        return full

    if len(pairs) > 1:
        shared = (
            "Your files disagree: "
            + "; ".join(
                f"{c.attribute} for {c.entity}: {fa} says {va}, {fb} says {vb}"
                for c, (fa, va), (fb, vb) in pairs
            )
            + "."
        )
        if len(shared.split()) <= _MAX_SENTENCE_WORDS:
            return shared

        compact = (
            "; ".join(
                f"{c.entity} {c.attribute}: {fa} says {va}, {fb} says {vb}"
                for c, (fa, va), (fb, vb) in pairs
            )
            + "."
        )
        if len(compact.split()) <= _MAX_SENTENCE_WORDS:
            return compact

        ultra = (
            "; ".join(
                f"{c.entity} {c.attribute}: {fa} {va}, {fb} {vb}" for c, (fa, va), (fb, vb) in pairs
            )
            + "."
        )
        if len(ultra.split()) <= _MAX_SENTENCE_WORDS:
            return ultra

        kept: list[str] = []
        for c, (fa, va), (fb, vb) in pairs:
            clause = f"{c.entity} {c.attribute}: {fa} {va}, {fb} {vb}"
            candidate = "; ".join([*kept, clause]) + "."
            if len(candidate.split()) <= _MAX_SENTENCE_WORDS:
                kept.append(clause)
            else:
                break
        if kept:
            return "; ".join(kept) + "."

    words = full.split()
    return " ".join(words[:_MAX_SENTENCE_WORDS])
