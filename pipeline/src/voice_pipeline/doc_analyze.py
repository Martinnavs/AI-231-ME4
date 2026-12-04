"""Bounded deterministic open-ended analysis mode (ticket 407c, ``DOC_ANALYZE``).

Decomposes open-ended asks (comparisons, multi-part asks, rankings/plans,
grouped aggregations) into at most ``MAX_STEPS`` (6) deterministic steps:

  (a) read-only aggregate SQL queries against ``sheets_db`` via
      :func:`voice_agent.rag.sheet_sql.run_readonly_sql` (never row dumps),
  (b) graph lookups over ``diagram_edges`` (``"A -> B"`` lines), and
  (c) cross-file entity joins across ``file_context`` / ``file_cards``.

Every number and entity in ``AnalyzeResult.headline`` comes directly from a
computed step. Failed or empty steps are recorded in ``caveats`` and degrade
gracefully without fabricating values. Importable with zero side effects and
zero network access.
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

MAX_STEPS = 6
HEADLINE_MAX_WORDS = 45
DOC_ANALYZE_ENV = "DOC_ANALYZE"
_FLAG_ON = frozenset({"1", "true", "on", "yes"})

# Conservative deterministic cues for open-ended / multi-fact asks.
_COMPARISON_PLAN_RE = re.compile(
    r"\b(?:"
    r"compare|comparison|"
    r"day\s+by\s+day|step\s+by\s+step|side\s+by\s+side|"
    r"rank|ranking|assess|assessment|recommend|recommendation|"
    r"prioritize|prioritise"
    r")\b"
    r"|\bwhich\b[^?]{1,80}\b(?:should|least\s+afford|best|worst|most\s+critical)\b",
    re.IGNORECASE,
)

_AGG_SET_RE = re.compile(
    r"\b(?:"
    r"break\s*down|breakdown|"
    r"by\s+(?:category|store|department|status|semester|year|group)|"
    r"for\s+each\s+(?:store|category|department|course|semester|file|table)|"
    r"across\s+(?:both|all)\s+"
    r"(?:stores?|files?|tables?|categories|courses?|semesters?|departments?)|"
    r"where\s+(?:they|the\s+files|files|stores)\s+(?:differ|disagree|conflict)"
    r")\b",
    re.IGNORECASE,
)

_CLAUSE_SPLIT_RE = re.compile(r"(?:[?;,]+|\band\b|\bthen\b)", re.IGNORECASE)
_ASK_START_RE = re.compile(
    r"^\s*(?:what|which|who|whom|whose|where|when|why|how|"
    r"tell\s+me|show\s+me|give\s+me|list|find|explain|"
    r"summarize|summarise|check|determine|identify)\b",
    re.IGNORECASE,
)

_GENERIC_NAME_TOKENS = frozenset(
    {
        "store",
        "inventory",
        "sheet",
        "data",
        "table",
        "report",
        "file",
        "items",
        "products",
        "list",
        "summary",
        "info",
        "dashboard",
        "v2",
        "no",
        "circular",
        "refs",
        "me4",
    }
)

_STOP_ENTITIES = frozenset(
    {
        "The",
        "This",
        "That",
        "These",
        "Those",
        "File",
        "Page",
        "Total",
        "Item",
        "Product",
        "Inventory",
        "Table",
        "Report",
        "Summary",
        "Yes",
        "No",
        "None",
        "True",
        "False",
        "Unknown",
        "Date",
        "Name",
        "Status",
        "Category",
        "Notes",
        "Unit",
        "Price",
        "Cost",
        "Qty",
        "SKU",
        "Store",
        "Diagram",
        "Connections",
        "Null",
        "NULL",
    }
)

_CODE_ENTITY_RE = re.compile(r"\b[A-Z]{2,5}[-\s]?\d{2,4}\b")
_PROPER_ENTITY_RE = re.compile(
    r"\b[A-Z][a-zA-Z0-9&\-]{2,}(?:\s+[A-Z0-9][a-zA-Z0-9&\-]{1,}){0,3}\b"
)
_EDGE_ARROW_RE = re.compile(r"^\s*(.+?)\s*(?:->|→)\s*(.+?)\s*$")


@dataclass
class AnalyzeResult:
    """Grounded bounded-analysis output for open-ended asks."""

    headline: str
    sections: list[dict[str, Any]] = field(default_factory=list)
    citations: list[dict[str, str]] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)


def doc_analyze_enabled() -> bool:
    """Return True when ``DOC_ANALYZE`` is explicitly enabled (1/true/on/yes)."""
    return os.environ.get(DOC_ANALYZE_ENV, "").strip().lower() in _FLAG_ON


def is_open_ended(question: str) -> bool:
    """Return True only when ``question`` clearly requests open-ended analysis.

    Conservative deterministic cue:
    - comparison/plan/ranking/assessment/recommendation cues (e.g. ``compare``,
      ``which ... should``, ``day by day``, ``step by step``, ``rank``, ``assess``,
      ``recommend``);
    - multi-part asks (>= 2 question marks on non-trivial clauses, or >= 2
      clauses separated by ``?``, ``;``, ``,``, ``and``, ``then`` that each open
      with a wh-word or ask verb);
    - aggregate-over-a-set phrasing (``breakdown``, ``by category/store/...``,
      ``for each store/...``, ``across both/all stores/files/...``).

    Single-fact asks (including single aggregate questions like "How many SKUs
    are out of stock?" or "What is the height and weight of Alice?") stay False.
    """
    q = (question or "").strip()
    if not q:
        return False
    if _COMPARISON_PLAN_RE.search(q):
        return True
    if _AGG_SET_RE.search(q):
        return True

    qmark_parts = [p.strip() for p in q.split("?") if len(re.findall(r"[A-Za-z0-9]+", p)) >= 2]
    if len(qmark_parts) >= 2:
        return True

    ask_clauses = 0
    for part in _CLAUSE_SPLIT_RE.split(q):
        cleaned = part.strip(" :\t\n\r")
        if len(re.findall(r"[A-Za-z0-9]+", cleaned)) < 2:
            continue
        if _ASK_START_RE.match(cleaned):
            ask_clauses += 1
            if ask_clauses >= 2:
                return True
    return False


def _load_sheet_sql() -> Any | None:
    try:
        from voice_agent.rag import sheet_sql  # type: ignore[import-not-found]

        return sheet_sql
    except ImportError:
        return None


def _norm_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _format_num(val: Any) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer() and abs(val) < 1e15:
            return str(int(val))
        cleaned = float(f"{val:.10g}")
        if cleaned.is_integer() and abs(cleaned) < 1e15:
            return str(int(cleaned))
        return f"{cleaned:.4f}".rstrip("0").rstrip(".")
    return " ".join(str(val).split())


def _human_label(rel_key: str, sheet_name: str = "", multi_sheet_file: bool = False) -> str:
    stem = Path(rel_key).stem.replace("_", " ").replace("-", " ")
    base = re.sub(r"\s+", " ", stem).strip() or "table"
    if multi_sheet_file and sheet_name:
        clean_sheet = re.sub(r"\s+", " ", sheet_name).strip()
        if clean_sheet and clean_sheet.lower() != base.lower():
            return f"{base} ({clean_sheet})"
    return base


def _table_match_phrases(card: Mapping[str, Any]) -> list[str]:
    rel_key = str(card.get("rel_key") or "")
    sheet_name = str(card.get("sheet_name") or "")
    stem = _norm_text(Path(rel_key).stem)
    phrases: list[str] = []
    if stem and stem not in _GENERIC_NAME_TOKENS:
        phrases.append(stem)
    tokens = [t for t in stem.split() if t not in _GENERIC_NAME_TOKENS]
    if tokens:
        core = " ".join(tokens)
        if core not in phrases and (len(core) >= 3 or len(tokens) >= 2):
            phrases.append(core)
        if "7 11" in core:
            phrases.extend(["7 eleven", "seven eleven"])
    norm_sheet = _norm_text(sheet_name)
    if norm_sheet and norm_sheet not in _GENERIC_NAME_TOKENS and len(norm_sheet) >= 3:
        phrases.append(norm_sheet)
    return list(dict.fromkeys(p for p in phrases if p))


def _scope_tables(
    question: str, cards: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    norm_q = f" {_norm_text(question)} "
    matched: list[dict[str, Any]] = []
    for card in cards:
        phrases = _table_match_phrases(card)
        if any(f" {p} " in norm_q for p in phrases):
            matched.append(dict(card))
    if matched and len(matched) < len(cards):
        return matched
    return [dict(c) for c in cards]


def _col_names(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = card.get("columns")
    if not isinstance(raw, Sequence):
        return []
    return [dict(c) for c in raw if isinstance(c, Mapping)]


def _pick_col(
    cols: Sequence[Mapping[str, Any]],
    patterns: tuple[str, ...],
    *,
    sqltypes: frozenset[str] | None = None,
) -> dict[str, Any] | None:
    for pat in patterns:
        rx = re.compile(pat, re.IGNORECASE)
        for col in cols:
            if sqltypes is not None and str(col.get("sqltype") or "") not in sqltypes:
                continue
            cname = str(col.get("column") or "")
            orig = str(col.get("original_header") or "")
            if rx.search(cname) or rx.search(orig):
                return dict(col)
    return None


def _numeric_metrics(
    question: str, cols: Sequence[Mapping[str, Any]], limit: int = 3
) -> list[tuple[dict[str, Any], str]]:
    """Select up to ``limit`` (column_dict, agg_func) pairs for a summary query."""
    q_tokens = set(_norm_text(question).split())
    num_types = frozenset({"INTEGER", "REAL"})
    scored: list[tuple[int, int, dict[str, Any], str]] = []
    for idx, col in enumerate(cols):
        if str(col.get("sqltype") or "") not in num_types:
            continue
        cname = str(col.get("column") or "")
        orig = str(col.get("original_header") or "")
        words = set(_norm_text(f"{cname} {orig}").split())
        q_overlap = len(words & q_tokens)
        is_rate = bool(re.search(r"price|cost|margin|cover|rate|avg|score", cname, re.I))
        is_reorder = bool(re.search(r"reorder", cname, re.I))
        is_sum = bool(
            re.search(r"qty|quantity|units|stock|value|revenue|sales|amount|total", cname, re.I)
        )
        base_score = 4 if is_sum else 3 if is_rate else 1
        priority = q_overlap * 10 + base_score - (3 if is_reorder else 0)
        agg = "AVG" if is_rate and not is_sum else "SUM"
        scored.append((-priority, idx, dict(col), agg))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [(col, agg) for _, _, col, agg in scored[:limit]]


def _run_sql_step(
    sheet_sql: Any,
    db_path: Path,
    sql: str,
    rel_key: str,
    caveats: list[str],
    citations: list[dict[str, str]],
    step_label: str,
) -> Any | None:
    try:
        res = sheet_sql.run_readonly_sql(db_path, sql)
    except Exception as exc:
        caveats.append(f"SQL step failed for {step_label}: {type(exc).__name__}")
        return None
    if res is None or not getattr(res, "rows", None):
        caveats.append(f"SQL step returned no rows for {step_label}.")
        return None
    formatted = sheet_sql.format_sql_result(res)
    citations.append({"file": rel_key, "quote": formatted})
    return res


def _plan_and_run_sql(
    question: str,
    *,
    sheets_db: Path,
    now: datetime | None,
    steps_used: int,
    sections: list[dict[str, Any]],
    citations: list[dict[str, str]],
    caveats: list[str],
) -> tuple[int, list[str]]:
    """Run bounded aggregate SQL steps (<= MAX_STEPS - steps_used). Returns (steps, clauses)."""
    sheet_sql = _load_sheet_sql()
    if sheet_sql is None:
        caveats.append("SQL runner (sheet_sql) is unavailable.")
        return 0, []
    if not sheets_db.is_file():
        caveats.append("Sheets database not found.")
        return 0, []

    try:
        all_cards = sheet_sql.load_sheet_cards(sheets_db)
    except Exception as exc:
        caveats.append(f"Failed to load sheet cards: {type(exc).__name__}")
        return 0, []
    if not all_cards:
        caveats.append("Sheets database has no tables.")
        return 0, []

    scoped = _scope_tables(question, all_cards)
    file_counts: dict[str, int] = defaultdict(int)
    for c in scoped:
        file_counts[str(c.get("rel_key") or "")] += 1

    budget = MAX_STEPS - steps_used
    if budget <= 0:
        return 0, []

    # Cap base table summaries so cross-table join and breakdown steps fit inside MAX_STEPS.
    max_tables = min(len(scoped), 3 if budget >= 4 else budget)
    target_cards = scoped[:max_tables]

    used = 0
    clauses: list[str] = []
    q_lower = question.lower()
    num_types = frozenset({"INTEGER", "REAL"})
    text_types = frozenset({"TEXT"})
    date_types = frozenset({"DATE"})

    # 1. Per-table core summary aggregate(s)
    for card in target_cards:
        if used >= budget:
            break
        tname = str(card.get("table_name") or "")
        rel_key = str(card.get("rel_key") or "")
        label = _human_label(
            rel_key, str(card.get("sheet_name") or ""), file_counts[rel_key] > 1
        )
        cols = _col_names(card)
        metrics = _numeric_metrics(question, cols, limit=3)

        select_parts = ["COUNT(*) AS row_count"]
        metric_aliases: list[tuple[str, str]] = []
        for col, agg in metrics:
            cname = str(col["column"])
            qcol = sheet_sql.quote_identifier(cname, always=True)
            alias = f"{agg.lower()}_{cname}"
            qalias = sheet_sql.quote_identifier(alias, always=True)
            select_parts.append(f"ROUND({agg}({qcol}), 2) AS {qalias}")
            disp_name = cname.replace("_", " ")
            prefix = "avg" if agg == "AVG" else "total"
            metric_aliases.append((alias, f"{prefix} {disp_name}"))

        qtbl = sheet_sql.quote_identifier(tname, always=True)
        sql = f"SELECT {', '.join(select_parts)} FROM {qtbl}"
        used += 1
        res = _run_sql_step(sheet_sql, sheets_db, sql, rel_key, caveats, citations, label)
        if res is None:
            continue

        row0 = res.rows[0]
        row_map = dict(zip(res.columns, row0, strict=False))
        rc_val = _format_num(row_map.get("row_count"))
        sec_lines = [f"Rows: {rc_val}"]
        clause_parts = [f"{rc_val} rows"]
        for alias, disp in metric_aliases:
            val = row_map.get(alias)
            if val is None:
                continue
            fval = _format_num(val)
            sec_lines.append(f"{disp.capitalize()}: {fval}")
            if len(clause_parts) < 3:
                clause_parts.append(f"{disp} {fval}")
        sections.append({"title": f"{label} Summary", "lines": sec_lines})
        clauses.append(f"{label}: {', '.join(clause_parts)}")

    # 2. Cross-table aggregate join when >= 2 scoped tables share a key column
    if used < budget and len(target_cards) >= 2:
        c_a, c_b = target_cards[0], target_cards[1]
        cols_a, cols_b = _col_names(c_a), _col_names(c_b)
        key_pats = (r"^product_name$", r"^product$", r"^sku$", r"^item$", r"^name$", r"^course")
        k_a = _pick_col(cols_a, key_pats, sqltypes=text_types)
        k_b = _pick_col(cols_b, key_pats, sqltypes=text_types)
        if k_a and k_b and k_a["column"] == k_b["column"]:
            key_col = str(k_a["column"])
            qk = sheet_sql.quote_identifier(key_col, always=True)
            p_pats = (r"^unit_price$", r"^unit_cost$", r"price", r"cost")
            p_a = _pick_col(cols_a, p_pats, sqltypes=num_types)
            p_b = _pick_col(cols_b, p_pats, sqltypes=num_types)
            lbl_a = _human_label(str(c_a["rel_key"]), str(c_a.get("sheet_name") or ""))
            lbl_b = _human_label(str(c_b["rel_key"]), str(c_b.get("sheet_name") or ""))
            qa = sheet_sql.quote_identifier(str(c_a["table_name"]), always=True)
            qb = sheet_sql.quote_identifier(str(c_b["table_name"]), always=True)
            if p_a and p_b:
                qpa = sheet_sql.quote_identifier(str(p_a["column"]), always=True)
                qpb = sheet_sql.quote_identifier(str(p_b["column"]), always=True)
                join_sql = (
                    f"SELECT COUNT(*) AS shared_count, "
                    f"SUM(CASE WHEN a.{qpa} < b.{qpb} THEN 1 ELSE 0 END) AS a_cheaper, "
                    f"SUM(CASE WHEN b.{qpb} < a.{qpa} THEN 1 ELSE 0 END) AS b_cheaper, "
                    f"ROUND(AVG(a.{qpa}), 2) AS a_avg, "
                    f"ROUND(AVG(b.{qpb}), 2) AS b_avg "
                    f"FROM {qa} a JOIN {qb} b ON a.{qk} = b.{qk}"
                )
            else:
                join_sql = (
                    f"SELECT COUNT(*) AS shared_count FROM {qa} a JOIN {qb} b ON a.{qk} = b.{qk}"
                )
            used += 1
            res_j = _run_sql_step(
                sheet_sql,
                sheets_db,
                join_sql,
                str(c_a["rel_key"]),
                caveats,
                citations,
                f"{lbl_a} vs {lbl_b}",
            )
            if res_j is not None:
                rmap = dict(zip(res_j.columns, res_j.rows[0], strict=False))
                shared = _format_num(rmap.get("shared_count"))
                j_lines = [f"Shared {key_col.replace('_', ' ')} items: {shared}"]
                if rmap.get("a_cheaper") is not None and rmap.get("b_cheaper") is not None:
                    ac = _format_num(rmap["a_cheaper"])
                    bc = _format_num(rmap["b_cheaper"])
                    aa = _format_num(rmap.get("a_avg"))
                    ba = _format_num(rmap.get("b_avg"))
                    j_lines.append(f"{lbl_a} cheaper on {ac} (avg {aa})")
                    j_lines.append(f"{lbl_b} cheaper on {bc} (avg {ba})")
                    clauses.insert(
                        0,
                        f"{shared} shared items: {lbl_a} cheaper on {ac}, {lbl_b} on {bc}",
                    )
                else:
                    clauses.insert(0, f"{shared} shared items between {lbl_a} and {lbl_b}")
                sections.append({"title": f"{lbl_a} vs {lbl_b} Comparison", "lines": j_lines})

    # 3. Reorder / expiry / grouped breakdown aggregates (while budget remains)
    want_reorder = bool(re.search(r"reorder|low|stock|replenish|pull", q_lower))
    want_expiry = bool(re.search(r"expir|shelf|overdue|pull|due", q_lower))
    want_group = bool(
        re.search(r"category|status|group|breakdown|rank|top|by\s+", q_lower)
    )

    for card in target_cards:
        if used >= budget:
            break
        tname = str(card.get("table_name") or "")
        rel_key = str(card.get("rel_key") or "")
        label = _human_label(
            rel_key, str(card.get("sheet_name") or ""), file_counts[rel_key] > 1
        )
        qtbl = sheet_sql.quote_identifier(tname, always=True)
        cols = _col_names(card)

        if want_reorder and used < budget:
            qty_c = _pick_col(
                cols, (r"^(?:total_)?qty$", r"quantity", r"stock"), sqltypes=num_types
            )
            reo_c = _pick_col(cols, (r"reorder",), sqltypes=num_types)
            if qty_c and reo_c:
                qq = sheet_sql.quote_identifier(str(qty_c["column"]), always=True)
                qr = sheet_sql.quote_identifier(str(reo_c["column"]), always=True)
                rsql = f"SELECT COUNT(*) AS reorder_count FROM {qtbl} WHERE {qq} <= {qr}"
                used += 1
                res_r = _run_sql_step(
                    sheet_sql, sheets_db, rsql, rel_key, caveats, citations, f"{label} reorder"
                )
                if res_r is not None:
                    rcnt = _format_num(res_r.rows[0][0])
                    sections.append(
                        {
                            "title": f"{label} Reorder Check",
                            "lines": [f"At or below reorder: {rcnt}"],
                        }
                    )
                    clauses.append(f"{label} reorder count {rcnt}")

        if want_expiry and now is not None and used < budget:
            exp_c = _pick_col(cols, (r"expir", r"date"), sqltypes=date_types)
            if exp_c:
                qe = sheet_sql.quote_identifier(str(exp_c["column"]), always=True)
                today_iso = now.date().isoformat()
                soon_iso = (now.date() + timedelta(days=7)).isoformat()
                esql = (
                    f"SELECT "
                    f"SUM(CASE WHEN {qe} < '{today_iso}' THEN 1 ELSE 0 END) AS expired_count, "
                    f"SUM(CASE WHEN {qe} >= '{today_iso}' AND {qe} <= '{soon_iso}' "
                    f"THEN 1 ELSE 0 END) AS expiring_7d "
                    f"FROM {qtbl}"
                )
                used += 1
                res_e = _run_sql_step(
                    sheet_sql, sheets_db, esql, rel_key, caveats, citations, f"{label} expiry"
                )
                if res_e is not None:
                    emap = dict(zip(res_e.columns, res_e.rows[0], strict=False))
                    exp_n = _format_num(emap.get("expired_count") or 0)
                    soon_n = _format_num(emap.get("expiring_7d") or 0)
                    sections.append(
                        {
                            "title": f"{label} Expiry Check",
                            "lines": [
                                f"Expired before {today_iso}: {exp_n}",
                                f"Expiring within 7 days: {soon_n}",
                            ],
                        }
                    )
                    clauses.append(f"{label} {exp_n} expired, {soon_n} expiring soon")

        if (want_group or (not want_reorder and not want_expiry)) and used < budget:
            g_col = _find_group_col(question, cols)
            if g_col is not None:
                qg = sheet_sql.quote_identifier(str(g_col["column"]), always=True)
                val_c = _pick_col(
                    cols,
                    (r"stock_value", r"value", r"revenue", r"sales", r"qty", r"quantity"),
                    sqltypes=num_types,
                )
                if val_c:
                    qv = sheet_sql.quote_identifier(str(val_c["column"]), always=True)
                    gsql = (
                        f"SELECT {qg}, COUNT(*) AS item_count, "
                        f"ROUND(SUM({qv}), 2) AS total_val "
                        f"FROM {qtbl} WHERE {qg} IS NOT NULL "
                        f"GROUP BY {qg} ORDER BY item_count DESC LIMIT 5"
                    )
                else:
                    gsql = (
                        f"SELECT {qg}, COUNT(*) AS item_count "
                        f"FROM {qtbl} WHERE {qg} IS NOT NULL "
                        f"GROUP BY {qg} ORDER BY item_count DESC LIMIT 5"
                    )
                used += 1
                res_g = _run_sql_step(
                    sheet_sql, sheets_db, gsql, rel_key, caveats, citations, f"{label} breakdown"
                )
                if res_g is not None:
                    glines: list[str] = []
                    for r in res_g.rows:
                        gval = str(r[0])
                        gcnt = _format_num(r[1])
                        if len(r) >= 3 and r[2] is not None:
                            glines.append(f"{gval}: {gcnt} items ({_format_num(r[2])})")
                        else:
                            glines.append(f"{gval}: {gcnt} items")
                    gname = str(g_col["column"]).replace("_", " ")
                    sections.append({"title": f"{label} by {gname}", "lines": glines})
                    top_val, top_cnt = str(res_g.rows[0][0]), _format_num(res_g.rows[0][1])
                    clauses.append(f"top {gname} {top_val} ({top_cnt})")

    return used, clauses


def _find_group_col(
    question: str, cols: Sequence[Mapping[str, Any]]
) -> dict[str, Any] | None:
    q_tokens = set(_norm_text(question).split())
    candidates: list[tuple[int, dict[str, Any]]] = []
    for col in cols:
        if str(col.get("sqltype") or "") != "TEXT":
            continue
        distinct = col.get("distinct_values")
        if not isinstance(distinct, Sequence) or isinstance(distinct, (str, bytes)):
            continue
        if not (2 <= len(distinct) <= 12):
            continue
        cname = str(col.get("column") or "")
        orig = str(col.get("original_header") or "")
        words = set(_norm_text(f"{cname} {orig}").split())
        score = len(words & q_tokens) * 10
        if re.search(r"category|status|department|group|type|semester", cname, re.I):
            score += 5
        candidates.append((-score, dict(col)))
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1] if candidates else None


def _collect_diagram_edges(
    diagram_edges: Sequence[str] | None,
    file_context: Sequence[Mapping[str, Any]] | None,
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None,
) -> list[tuple[str, str, str, str]]:
    """Return ``(src, dst, raw_line, source_file)`` edges."""
    edges: list[tuple[str, str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    default_file = _default_diagram_file(file_context, file_cards)

    if diagram_edges is not None:
        for raw in diagram_edges:
            line = str(raw or "").strip()
            m = _EDGE_ARROW_RE.match(line)
            if not m:
                continue
            src, dst = m.group(1).strip(), m.group(2).strip()
            if not src or not dst or src == dst or (src, dst) in seen:
                continue
            seen.add((src, dst))
            src_file = _locate_line_file(line, file_context) or default_file
            edges.append((src, dst, line, src_file))
        return edges

    if file_context:
        for passage in file_context:
            p_src = str(passage.get("source") or default_file)
            for raw_line in str(passage.get("text") or "").splitlines():
                line = raw_line.strip()
                m = _EDGE_ARROW_RE.match(line)
                if not m:
                    continue
                src, dst = m.group(1).strip(), m.group(2).strip()
                if not src or not dst or src == dst or (src, dst) in seen:
                    continue
                seen.add((src, dst))
                edges.append((src, dst, line, p_src))
    return edges


def _default_diagram_file(
    file_context: Sequence[Mapping[str, Any]] | None,
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None,
) -> str:
    if isinstance(file_cards, Mapping):
        for rk in file_cards:
            if str(rk).lower().endswith(".pdf"):
                return str(rk)
        for rk in file_cards:
            return str(rk)
    elif isinstance(file_cards, Sequence):
        for c in file_cards:
            rk = str(c.get("rel_key") or "")
            if rk:
                return rk
    if file_context:
        for p in file_context:
            src = str(p.get("source") or "")
            if src:
                return src
    return "diagram_edges"


def _locate_line_file(
    line: str, file_context: Sequence[Mapping[str, Any]] | None
) -> str | None:
    if not file_context:
        return None
    for passage in file_context:
        if line in str(passage.get("text") or ""):
            src = str(passage.get("source") or "")
            if src:
                return src
    return None


def _longest_simple_path(
    nodes: set[str], adj: Mapping[str, list[str]]
) -> list[str]:
    """Cycle-safe bounded longest directed path over extracted diagram edges."""
    if not nodes:
        return []
    # Cap traversal work on very large graphs while remaining exact on typical diagrams.
    ordered = sorted(nodes)
    best: list[str] = []
    budget = [5000]

    def dfs(cur: str, path: list[str], on_path: set[str]) -> None:
        nonlocal best
        if len(path) > len(best):
            best = list(path)
        if budget[0] <= 0:
            return
        budget[0] -= 1
        for nxt in adj.get(cur, ()):
            if nxt in on_path:
                continue
            on_path.add(nxt)
            path.append(nxt)
            dfs(nxt, path, on_path)
            path.pop()
            on_path.remove(nxt)

    in_deg: dict[str, int] = dict.fromkeys(ordered, 0)
    for u in ordered:
        for v in adj.get(u, ()):
            in_deg[v] = in_deg.get(v, 0) + 1
    starts = [n for n in ordered if in_deg.get(n, 0) == 0] or ordered
    for start in starts:
        dfs(start, [start], {start})
        if budget[0] <= 0:
            break
    return best


def _run_diagram_step(
    question: str,
    *,
    diagram_edges: Sequence[str] | None,
    file_context: Sequence[Mapping[str, Any]] | None,
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None,
    sections: list[dict[str, Any]],
    citations: list[dict[str, str]],
    caveats: list[str],
) -> tuple[bool, list[str]]:
    edges = _collect_diagram_edges(diagram_edges, file_context, file_cards)
    if not edges:
        if diagram_edges is not None and len(diagram_edges) > 0:
            caveats.append("Diagram edges could not be parsed.")
        return False, []

    adj: dict[str, list[str]] = defaultdict(list)
    in_deg: dict[str, int] = defaultdict(int)
    nodes: set[str] = set()
    edge_lookup: dict[tuple[str, str], tuple[str, str]] = {}

    for src, dst, raw_line, src_file in edges:
        nodes.add(src)
        nodes.add(dst)
        if dst not in adj[src]:
            adj[src].append(dst)
            in_deg[dst] += 1
        in_deg.setdefault(src, 0)
        edge_lookup[(src, dst)] = (raw_line, src_file)

    roots = sorted(n for n in nodes if in_deg[n] == 0)
    leaves = sorted(n for n in nodes if not adj[n])
    longest = _longest_simple_path(nodes, adj)

    # Check if the question names any specific node(s) for downstream reachability.
    q_norm = _norm_text(question)
    matched_nodes = [
        n for n in sorted(nodes) if _norm_text(n) and _norm_text(n) in q_norm
    ]

    # Compute downstream reachability count for top hub or matched nodes.
    def _reachable(start: str) -> list[str]:
        seen_r: set[str] = {start}
        queue = list(adj.get(start, ()))
        out_r: list[str] = []
        while queue:
            cur = queue.pop(0)
            if cur in seen_r:
                continue
            seen_r.add(cur)
            out_r.append(cur)
            queue.extend(adj.get(cur, ()))
        return out_r

    lines = [
        f"Nodes: {len(nodes)}, directed edges: {len(edges)}",
        f"Roots ({len(roots)}): {', '.join(roots[:5])}" if roots else "Roots: none",
        f"Leaves ({len(leaves)}): {', '.join(leaves[:5])}" if leaves else "Leaves: none",
    ]
    if len(longest) >= 2:
        lines.append(f"Longest chain ({len(longest)} nodes): {' -> '.join(longest)}")

    focus = matched_nodes[0] if matched_nodes else (roots[0] if roots else sorted(nodes)[0])
    reach = _reachable(focus)
    if reach:
        lines.append(f"{focus} reaches {len(reach)} downstream: {', '.join(reach[:5])}")

    sections.append({"title": "Diagram / Graph Analysis", "lines": lines})

    # Keep raw edge lines for citations (prefer edges along the longest chain).
    cited_edges: list[tuple[str, str]] = []
    for u, v in zip(longest, longest[1:], strict=False):
        if (u, v) in edge_lookup:
            cited_edges.append(edge_lookup[(u, v)])
    if not cited_edges:
        cited_edges = [(raw_line, src_file) for _, _, raw_line, src_file in edges[:5]]
    for raw_line, src_file in cited_edges[:6]:
        citations.append({"file": src_file, "quote": raw_line})

    clauses: list[str] = [f"Graph: {len(nodes)} nodes, {len(edges)} edges"]
    if len(longest) >= 2:
        clauses.append(f"longest chain {len(longest)} steps ({longest[0]} to {longest[-1]})")
    if reach and (matched_nodes or len(roots) == 1):
        clauses.append(f"{focus} reaches {len(reach)} downstream")
    return True, [", ".join(clauses)]


def _extract_file_entities(
    file_context: Sequence[Mapping[str, Any]] | None,
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None,
) -> tuple[dict[str, set[str]], dict[str, list[str]]]:
    """Return (entities_by_file, lines_by_file)."""
    entities_by_file: dict[str, set[str]] = defaultdict(set)
    lines_by_file: dict[str, list[str]] = defaultdict(list)

    if isinstance(file_cards, Mapping):
        for rk, card in file_cards.items():
            for ent in card.get("top_entities") or ():
                s = str(ent or "").strip()
                if len(s) >= 3 and s not in _STOP_ENTITIES:
                    entities_by_file[str(rk)].add(s)
    elif isinstance(file_cards, Sequence):
        for card in file_cards:
            rk = str(card.get("rel_key") or "")
            if not rk:
                continue
            for ent in card.get("top_entities") or ():
                s = str(ent or "").strip()
                if len(s) >= 3 and s not in _STOP_ENTITIES:
                    entities_by_file[rk].add(s)

    if file_context:
        for passage in file_context:
            src = str(passage.get("source") or "").strip()
            text = str(passage.get("text") or "")
            if not src or not text:
                continue
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("==="):
                    continue
                lines_by_file[src].append(line)
                for m in _CODE_ENTITY_RE.finditer(line):
                    entities_by_file[src].add(m.group(0).strip())
                for m in _PROPER_ENTITY_RE.finditer(line):
                    cand = m.group(0).strip()
                    if cand not in _STOP_ENTITIES and len(cand) >= 3:
                        entities_by_file[src].add(cand)
    return entities_by_file, lines_by_file


def _run_cross_file_join(
    question: str,
    *,
    file_context: Sequence[Mapping[str, Any]] | None,
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None,
    sections: list[dict[str, Any]],
    citations: list[dict[str, str]],
) -> tuple[bool, list[str]]:
    entities_by_file, lines_by_file = _extract_file_entities(file_context, file_cards)
    all_files = sorted(set(entities_by_file) | set(lines_by_file))
    if len(all_files) < 2:
        return False, []

    key_to_files: dict[str, tuple[str, list[str]]] = {}
    for f in all_files:
        for ent in entities_by_file[f]:
            norm_k = ent.lower()
            if norm_k not in key_to_files:
                key_to_files[norm_k] = (ent, [])
            if f not in key_to_files[norm_k][1]:
                key_to_files[norm_k][1].append(f)

    q_lower = question.lower()
    shared = [
        (disp, files)
        for disp, files in key_to_files.values()
        if len(files) >= 2
    ]
    if not shared:
        return False, []

    shared.sort(
        key=lambda item: (
            -(1 if item[0].lower() in q_lower else 0),
            -len(item[1]),
            item[0].lower(),
        )
    )
    top_shared = shared[:5]
    sec_lines: list[str] = [f"Shared entity keys across files ({len(shared)} found):"]
    for disp, files in top_shared:
        lbls = [_human_label(f) for f in files]
        sec_lines.append(f"{disp}: present in {', '.join(lbls)}")
        for f in files[:2]:
            matched_line = next(
                (ln for ln in lines_by_file.get(f, ()) if disp.lower() in ln.lower()),
                None,
            )
            if matched_line:
                citations.append({"file": f, "quote": matched_line[:220]})
                sec_lines.append(f"  - {_human_label(f)}: {matched_line[:160]}")

    sections.append({"title": "Cross-File Entity Join", "lines": sec_lines})
    top_names = ", ".join(disp for disp, _ in top_shared[:3])
    return True, [f"Cross-file match on {len(shared)} keys ({top_names})"]


def _trim_words(text: str, max_words: int) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max(0, max_words)]).rstrip(",;:")


def _build_bounded_headline(
    clauses: Sequence[str],
    caveats: Sequence[str],
    *,
    max_words: int = HEADLINE_MAX_WORDS,
) -> str:
    if not clauses:
        return ""

    suffix = ""
    if caveats:
        short_cav = _trim_words(caveats[0].rstrip("."), 6)
        suffix = f"Partial: {short_cav}."

    suffix_words = len(suffix.split()) if suffix else 0
    allowed = max(1, max_words - suffix_words)

    chosen: list[str] = []
    used_words = 0
    for clause in clauses:
        clean = clause.strip().rstrip(".")
        if not clean:
            continue
        piece = f"{clean}."
        pw = len(piece.split())
        if not chosen and pw > allowed:
            chosen.append(f"{_trim_words(clean, allowed)}.")
            used_words = len(chosen[0].split())
            break
        if used_words + pw <= allowed:
            chosen.append(piece)
            used_words += pw
        else:
            break

    parts = chosen + ([suffix] if suffix else [])
    headline = " ".join(parts).strip()
    if len(headline.split()) > max_words:
        headline = _trim_words(headline, max_words)
    return headline


def analyze(
    question: str,
    *,
    sheets_db: str | Path | None = None,
    file_cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None = None,
    file_context: Sequence[Mapping[str, Any]] | None = None,
    diagram_edges: Sequence[str] | None = None,
    now: datetime | None = None,
) -> AnalyzeResult:
    """Run a bounded (<= 6 steps), offline deterministic analysis for an open-ended ask."""
    sections: list[dict[str, Any]] = []
    citations: list[dict[str, str]] = []
    caveats: list[str] = []
    clauses: list[str] = []
    steps_used = 0

    # Reserve at least 1 step if diagram_edges or multi-file context exist alongside sheets_db.
    has_diagram_input = bool(diagram_edges) or (
        diagram_edges is None
        and any(
            _EDGE_ARROW_RE.match(ln.strip())
            for p in (file_context or ())
            for ln in str(p.get("text") or "").splitlines()
        )
    )

    if sheets_db is not None and str(sheets_db).strip():
        reserve = 1 if has_diagram_input else 0
        sql_steps, sql_clauses = _plan_and_run_sql(
            question,
            sheets_db=Path(sheets_db),
            now=now,
            steps_used=steps_used + reserve,
            sections=sections,
            citations=citations,
            caveats=caveats,
        )
        steps_used += sql_steps
        clauses.extend(sql_clauses)

    if steps_used < MAX_STEPS and (diagram_edges is not None or has_diagram_input):
        ok_diag, diag_clauses = _run_diagram_step(
            question,
            diagram_edges=diagram_edges,
            file_context=file_context,
            file_cards=file_cards,
            sections=sections,
            citations=citations,
            caveats=caveats,
        )
        if ok_diag:
            steps_used += 1
            clauses.extend(diag_clauses)

    if steps_used < MAX_STEPS and (file_context or file_cards):
        ok_join, join_clauses = _run_cross_file_join(
            question,
            file_context=file_context,
            file_cards=file_cards,
            sections=sections,
            citations=citations,
        )
        if ok_join:
            steps_used += 1
            clauses.extend(join_clauses)

    if not sections:
        if not caveats:
            caveats.append("No analyzable tables, diagram edges, or cross-file entities found.")
        return AnalyzeResult(
            headline="",
            sections=[],
            citations=citations,
            caveats=caveats,
        )

    headline = _build_bounded_headline(clauses, caveats, max_words=HEADLINE_MAX_WORDS)
    return AnalyzeResult(
        headline=headline,
        sections=sections,
        citations=citations,
        caveats=caveats,
    )
