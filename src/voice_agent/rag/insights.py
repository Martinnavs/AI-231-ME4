"""Ingest-time deterministic insight cards over ``sheets.db`` and passages (ticket 450).

Computes verified analytical cards once at ingest time behind
``VOICE_AGENT_RAG_INSIGHTS`` (default OFF) using the deterministic V2 primitives
from ``pipeline/src/voice_pipeline``. Makes zero model calls and never fails the
ingest when ``voice_pipeline`` is absent or a primitive raises.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import importlib
import logging
import math
import os
import re
import sqlite3
import sys
import time
import types
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from voice_agent.rag.docindex import Chunk
from voice_agent.rag.file_cards import FileCard, card_to_json

INSIGHTS_ENV = "VOICE_AGENT_RAG_INSIGHTS"
INSIGHTS_BUDGET_ENV = "VOICE_AGENT_RAG_INSIGHTS_BUDGET_S"
DEFAULT_INSIGHTS_BUDGET_S = 60.0
INSIGHTS_REL_KEY = "insights/corpus-insights.md"
INSIGHTS_CARD_TITLE = "Corpus insights (computed)"
INSIGHTS_CONVERTER = "insight"

_FLAG_ON = frozenset({"1", "true", "on", "yes"})
_TABULAR_FMTS = frozenset({"xlsx", "xlsm", "xls", "csv", "tsv"})
_COMPARE_FACT_KINDS = frozenset(
    {
        "compare_sizes",
        "compare_counts",
        "compare_gap",
        "compare_top_gaps",
        "compare_antijoin_share",
        "compare_sensitivity",
        "side_total_value",
    }
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REPORT_DATE_LABEL_RE = re.compile(r"^(?:report[\s_]?date|as[\s_]?of|snapshot[\s_]?date)$", re.I)
_MISSING = object()

_log = logging.getLogger("voice_agent.rag.insights")


@dataclass(frozen=True)
class InsightCard:
    """One deterministic analytical insight card produced at ingest time."""

    topic: str
    title: str
    text: str
    files: tuple[str, ...]
    numbers: tuple[float, ...]


def insights_enabled() -> bool:
    """Return True when ``VOICE_AGENT_RAG_INSIGHTS`` is explicitly enabled (default OFF)."""
    return os.environ.get(INSIGHTS_ENV, "").strip().lower() in _FLAG_ON


def insights_budget_s() -> float:
    """Return the wall-clock insights cap in seconds (default 60.0)."""
    raw = os.environ.get(INSIGHTS_BUDGET_ENV, "").strip()
    if not raw:
        return DEFAULT_INSIGHTS_BUDGET_S
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_INSIGHTS_BUDGET_S
    if not math.isfinite(val):
        return DEFAULT_INSIGHTS_BUDGET_S
    return max(0.0, val)


def insights_report_path(corpus_db: Path | str) -> Path:
    """Return the plain-markdown report path ``<corpus_db>.insights.md``."""
    p = Path(corpus_db)
    return p.with_name(f"{p.name}.insights.md")


def _log_warn(msg: str) -> None:
    _log.warning(msg)
    print(f"insights: {msg}", file=sys.stderr)


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _make_root_venv_stubs() -> dict[str, Any]:
    """Create minimal stubs for modules that transitively require ``pipecat``."""

    @dataclass
    class _StubDocResult:
        status: str
        spoken: str = ""
        sources: list[str] = field(default_factory=list)
        calls: int = 0
        analysis_verified: bool = False
        analysis_sections: list[str] = field(default_factory=list)
        faithfulness_dropped: list[str] = field(default_factory=list)
        conflict_notes: tuple[str, ...] = ()

    ask_mod = types.ModuleType("voice_pipeline.ask_documents")
    ask_mod.DocResult = _StubDocResult  # type: ignore[attr-defined]

    route_mod = types.ModuleType("voice_pipeline.doc_route")
    route_mod.non_document_intent = lambda _q: False  # type: ignore[attr-defined]

    return {
        "voice_pipeline.ask_documents": ask_mod,
        "voice_pipeline.doc_route": route_mod,
    }


def _import_v2_triple() -> tuple[Any, Any, Any]:
    v2 = importlib.import_module("voice_pipeline.doc_analyze_v2")
    dc = importlib.import_module("voice_pipeline.doc_conflict")
    dp = importlib.import_module("voice_pipeline.doc_packs")
    return v2, dc, dp


def _prefer_repo_pipeline_src() -> None:
    """Make THIS repository's ``pipeline/src`` the ``voice_pipeline`` that gets imported.

    A root venv can carry an editable install of another checkout's ``voice_pipeline`` (older, no
    ``doc_analyze_v2``): the insights must use the analysis code that belongs to this tree."""
    pipe_src = Path(__file__).resolve().parents[3] / "pipeline" / "src"
    if not (pipe_src / "voice_pipeline" / "doc_analyze_v2.py").is_file():
        return
    pipe_str = str(pipe_src)
    loaded = sys.modules.get("voice_pipeline")
    loaded_file = str(getattr(loaded, "__file__", "") or "")
    if loaded is not None and not loaded_file.startswith(pipe_str):
        for name in [
            n for n in sys.modules if n == "voice_pipeline" or n.startswith("voice_pipeline.")
        ]:
            sys.modules.pop(name, None)
    if pipe_str in sys.path:
        sys.path.remove(pipe_str)
    sys.path.insert(0, pipe_str)


def _load_v2_modules() -> tuple[Any, Any, Any] | None:
    """Lazily import ``doc_analyze_v2``, ``doc_conflict``, and ``doc_packs``.

    Logs a clear message and returns ``None`` if ``voice_pipeline`` is not
    importable (for example on a root-only install without ``pipeline/src``).
    """
    for blocked_name in ("voice_pipeline", "voice_pipeline.doc_analyze_v2"):
        if sys.modules.get(blocked_name, _MISSING) is None:
            _log_warn(f"pipeline package not importable ({blocked_name} disabled); skipping")
            return None

    _prefer_repo_pipeline_src()
    try:
        return _import_v2_triple()
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if missing == "voice_pipeline" and "voice_pipeline" not in sys.modules:
            pipe_src = Path(__file__).resolve().parents[3] / "pipeline" / "src"
            if (pipe_src / "voice_pipeline" / "doc_analyze_v2.py").is_file():
                pipe_str = str(pipe_src)
                if pipe_str not in sys.path:
                    sys.path.insert(0, pipe_str)
                try:
                    return _import_v2_triple()
                except ModuleNotFoundError as retry_exc:
                    exc = retry_exc
                    missing = exc.name or ""

        if missing == "pipecat" or missing.startswith("pipecat."):
            stubs = _make_root_venv_stubs()
            inserted: list[str] = []
            try:
                for mod_name, mod_obj in stubs.items():
                    if mod_name not in sys.modules:
                        sys.modules[mod_name] = mod_obj
                        inserted.append(mod_name)
                return _import_v2_triple()
            except Exception as stub_exc:
                _log_warn(
                    f"pipeline package not importable ({type(stub_exc).__name__}: {stub_exc}); "
                    "skipping"
                )
                return None
            finally:
                for mod_name in inserted:
                    sys.modules.pop(mod_name, None)

        _log_warn(f"pipeline package not importable ({type(exc).__name__}: {exc}); skipping")
        return None
    except Exception as exc:
        _log_warn(f"pipeline package not importable ({type(exc).__name__}: {exc}); skipping")
        return None


def _open_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _load_corpus_files(corpus_db: Path | str | None) -> list[str]:
    if corpus_db is None:
        return []
    db_path = Path(corpus_db)
    if not db_path.is_file():
        return []
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute(
            "SELECT rel_key FROM files WHERE status = 'ok' AND rel_key != ? ORDER BY rel_key",
            (INSIGHTS_REL_KEY,),
        ).fetchall()
        return [str(r[0]) for r in rows if r[0]]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _load_passages_from_db(corpus_db: Path | str | None) -> dict[str, list[dict[str, Any]]]:
    if corpus_db is None:
        return {}
    db_path = Path(corpus_db)
    if not db_path.is_file():
        return {}
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            "SELECT rel_key, page, section, text FROM chunk_data "
            "WHERE rel_key != ? ORDER BY rel_key, ord",
            (INSIGHTS_REL_KEY,),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()

    by_file: dict[str, list[dict[str, Any]]] = {}
    for rel_key, page, section, text in rows:
        rk = str(rel_key or "").strip()
        if not rk or Path(rk).suffix.lower().lstrip(".") in _TABULAR_FMTS:
            continue
        by_file.setdefault(rk, []).append(
            {
                "source": rk,
                "page": page,
                "section": str(section or ""),
                "text": str(text or ""),
            }
        )
    return by_file


def _detect_sheets_report_date(sheets_db: Path | str | None) -> dt.date | None:
    if sheets_db is None:
        return None
    db_path = Path(sheets_db)
    if not db_path.is_file():
        return None
    try:
        conn = _open_ro(db_path)
    except sqlite3.Error:
        return None
    try:
        tbls = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "sheet_columns" not in tbls or "sheet_cards" not in tbls:
            return None

        col_rows = conn.execute(
            'SELECT "table", "column", original_header FROM sheet_columns ORDER BY "table", rowid'
        ).fetchall()
        by_table: dict[str, list[tuple[str, str]]] = {}
        for tname, col, orig in col_rows:
            by_table.setdefault(str(tname), []).append((str(col), str(orig or "")))

        for tname, cols in sorted(by_table.items()):
            if len(cols) >= 2:
                lbl0 = cols[0][1].strip() or cols[0][0].replace("_", " ")
                hdr1 = cols[1][1].strip()
                if _REPORT_DATE_LABEL_RE.match(lbl0) and _ISO_DATE_RE.match(hdr1):
                    with contextlib.suppress(ValueError):
                        return dt.date.fromisoformat(hdr1)
            if len(cols) == 2 and tname in tbls:
                q_tbl = _quote_ident(tname)
                qc0 = _quote_ident(cols[0][0])
                qc1 = _quote_ident(cols[1][0])
                rows = conn.execute(f"SELECT {qc0}, {qc1} FROM {q_tbl} LIMIT 25").fetchall()
                for r0, r1 in rows:
                    k_str = str(r0 or "").strip()
                    v_str = str(r1 or "").strip()
                    if _REPORT_DATE_LABEL_RE.match(k_str) and _ISO_DATE_RE.match(v_str):
                        with contextlib.suppress(ValueError):
                            return dt.date.fromisoformat(v_str)
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return None


def _resolve_report_date(
    report_date: str | dt.date | None,
    catalog: Any,
    sheets_db: Path | str | None,
) -> dt.date:
    if isinstance(report_date, dt.datetime):
        return report_date.date()
    if isinstance(report_date, dt.date):
        return report_date
    if isinstance(report_date, str) and report_date.strip():
        with contextlib.suppress(ValueError):
            return dt.date.fromisoformat(report_date.strip()[:10])
    cat_date = getattr(catalog, "report_date", None)
    if cat_date:
        with contextlib.suppress(ValueError):
            return dt.date.fromisoformat(str(cat_date).strip()[:10])
    detected = _detect_sheets_report_date(sheets_db)
    if detected is not None:
        return detected
    return dt.date.today()


def _filter_corpus_files(candidates: Sequence[str], corpus_set: set[str]) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        f = str(raw or "").strip()
        if not f or f == INSIGHTS_REL_KEY:
            continue
        if corpus_set and f not in corpus_set:
            continue
        if f not in seen:
            seen.add(f)
            out.append(f)
    return tuple(out)


def _collect_card_numbers(
    v2: Any,
    prims: Sequence[Any],
    extra_labels: Sequence[str] = (),
) -> tuple[float, ...]:
    out: list[float] = []
    seen: set[float] = set()

    def _add(val: float) -> None:
        if math.isfinite(val) and val not in seen:
            seen.add(val)
            out.append(val)

    for res in prims:
        for fact in res.facts:
            for num in fact.numbers:
                _add(float(num))
            _, text_nums = v2._extract_dates_and_numbers(fact.text)
            for num in text_nums:
                _add(float(num))
    for lbl in extra_labels:
        _, lbl_nums = v2._extract_dates_and_numbers(lbl)
        for num in lbl_nums:
            _add(float(num))
    return tuple(out)


def _verify_sections(
    v2: Any,
    rendered: Any,
    prims: Sequence[Any],
    route_class: str | None,
) -> tuple[str, ...]:
    verify_prims: list[Any] = []
    for idx, res in enumerate(prims):
        if idx == 0 and not res.matched_tokens:
            verify_prims.append(
                v2.PrimitiveResult(
                    primitive=res.primitive,
                    table_name=res.table_name,
                    file=res.file,
                    sheet=res.sheet,
                    report_date=res.report_date,
                    row_count=res.row_count,
                    facts=res.facts,
                    metrics=res.metrics,
                    matched_tokens=("corpus",),
                    dropped_facts=res.dropped_facts,
                    extra_files=res.extra_files,
                )
            )
        else:
            verify_prims.append(res)
    verified = v2.verify(rendered, verify_prims, question="", route_class=route_class)
    if verified.sections:
        return tuple(verified.sections)
    return ()


def _card_from_primitives(
    v2: Any,
    *,
    topic: str,
    title: str,
    prims: Sequence[Any],
    corpus_set: set[str],
    route_class: str | None = None,
    policy_note: str = "",
) -> InsightCard | None:
    non_empty = [r for r in prims if getattr(r, "facts", ())]
    if not non_empty:
        return None
    rendered = v2.render(non_empty, budget_words=45, question="", route_class=route_class)
    kept_sections = _verify_sections(v2, rendered, non_empty, route_class)
    if not kept_sections:
        return None

    lines = list(kept_sections)
    joined_low = "\n".join(lines).lower()
    if policy_note and "dates compared as written" not in joined_low:
        lines.append(f"- Policy: {policy_note}")

    file_cands: list[str] = []
    for res in non_empty:
        if res.file:
            file_cands.append(res.file)
        file_cands.extend(res.extra_files)
        for fact in res.facts:
            if fact.source_file:
                file_cands.append(fact.source_file)
            file_cands.extend(fact.covered_files)
    files = _filter_corpus_files(file_cands, corpus_set)

    _, section_labels = v2._compute_render_labels(non_empty, question="")
    numbers = _collect_card_numbers(v2, non_empty, list(section_labels.values()))
    return InsightCard(
        topic=topic,
        title=title,
        text="\n".join(lines),
        files=files,
        numbers=numbers,
    )


def _build_profile_card(
    v2: Any,
    catalog: Any,
    corpus_files: Sequence[str],
    corpus_set: set[str],
    rep_iso: str,
) -> InsightCard | None:
    if not corpus_files and not catalog.tables:
        return None

    facts: list[Any] = [
        v2.Fact(
            kind="profile_summary",
            text=(
                f"Corpus profile as of {rep_iso}: {len(corpus_files)} files, "
                f"{len(catalog.tables)} SQL tables"
            ),
            numbers=(float(len(corpus_files)), float(len(catalog.tables))),
            entities=("Corpus Profile", rep_iso, *corpus_files),
            relevance=3.0,
            magnitude=float(len(corpus_files) + len(catalog.tables)),
            source_label="Corpus Profile",
            covered_files=tuple(corpus_files),
        )
    ]
    for entry in catalog.tables:
        disp = v2.display_name(entry.file or entry.table_name, entry.sheet)
        facts.append(
            v2.Fact(
                kind="profile_table",
                text=f"{entry.file}: {entry.row_count} rows",
                numbers=(float(entry.row_count),),
                entities=(disp, entry.file, entry.sheet),
                relevance=2.0,
                magnitude=float(entry.row_count),
                source_file=entry.file,
                source_label=disp,
                covered_files=(entry.file,) if entry.file else (),
            )
        )

    res = v2.PrimitiveResult(
        primitive="corpus_profile",
        table_name="corpus_profile",
        file="",
        sheet="Corpus Profile",
        report_date=rep_iso,
        row_count=len(catalog.tables),
        facts=tuple(facts),
        matched_tokens=("corpus",),
        extra_files=tuple(corpus_files),
    )
    return _card_from_primitives(
        v2,
        topic="profile",
        title="Corpus profile and table overview",
        prims=[res],
        corpus_set=corpus_set,
    )


def _build_rollups_card(
    v2: Any,
    catalog: Any,
    sheets_db: Path | str,
    rep_date: dt.date,
    corpus_set: set[str],
    deadline: float,
) -> InsightCard | None:
    tables = [t for t in catalog.tables if t.row_count >= 5]
    if not tables:
        return None
    prims: list[Any] = []
    for entry in tables:
        if time.monotonic() >= deadline:
            break
        prims.append(v2.table_rollup(sheets_db, entry, "", rep_date, top_k=5))
    return _card_from_primitives(
        v2,
        topic="rollups",
        title="Table summaries and numeric rollups",
        prims=prims,
        corpus_set=corpus_set,
        route_class="rollup",
        policy_note="dates compared as written; numeric rollups exclude identifier columns",
    )


def _build_expiry_card(
    v2: Any,
    dp: Any,
    catalog: Any,
    sheets_db: Path | str,
    rep_date: dt.date,
    corpus_set: set[str],
) -> InsightCard | None:
    if not catalog.tables:
        return None
    prims = dp.expiry_window_stock(sheets_db, catalog.tables, "", rep_date, top_k=3)
    return _card_from_primitives(
        v2,
        topic="expiry",
        title="Expiry windows: stock and items that expire soon",
        prims=prims,
        corpus_set=corpus_set,
        route_class="plan",
        policy_note="dates compared as written",
    )


def _build_anomalies_card(
    v2: Any,
    dp: Any,
    catalog: Any,
    sheets_db: Path | str,
    rep_date: dt.date,
    corpus_set: set[str],
) -> InsightCard | None:
    if not catalog.tables:
        return None
    prims = dp.anomaly_scan(sheets_db, catalog.tables, "", rep_date, include_inactive_stock=True)
    return _card_from_primitives(
        v2,
        topic="anomalies",
        title="Suspicious records and date-order anomalies",
        prims=prims,
        corpus_set=corpus_set,
        route_class="conflict",
        policy_note="dates compared as written",
    )


def _build_conflicts_card(
    v2: Any,
    dp: Any,
    catalog: Any,
    sheets_db: Path | str,
    rep_iso: str,
    corpus_set: set[str],
) -> InsightCard | None:
    allowed_files = list(dict.fromkeys(t.file for t in catalog.tables if t.file))
    if len(allowed_files) < 2:
        return None
    prims = dp.conflict_scan_pack(
        sheets_db,
        "",
        allowed_files=allowed_files,
        report_date=rep_iso,
        max_conflicts=16,
    )
    return _card_from_primitives(
        v2,
        topic="conflicts",
        title="Cross-file conflicts (where files disagree)",
        prims=prims,
        corpus_set=corpus_set,
        route_class="conflict",
    )


def _select_cross_file_compare_pairs(
    v2: Any,
    sheets_db: Path | str,
    tables: Sequence[Any],
) -> list[tuple[Any, Any]]:
    capable = [t for t in tables if v2._is_rollup_capable(t)]
    if len(capable) < 2:
        return []

    best_by_group: dict[
        tuple[str, str, tuple[str, ...]],
        tuple[int, int, str, str, Any, Any],
    ] = {}
    for idx, a in enumerate(capable):
        for b in capable[idx + 1 :]:
            if not a.file or not b.file or a.file == b.file:
                continue
            if not v2._same_role_structure(a, b):
                continue
            key_res = v2._discover_join_key(sheets_db, a, b)
            if key_res is None:
                continue
            overlap = int(key_res[2])
            f_pair = (min(a.file, b.file), max(a.file, b.file))
            role_sig = tuple(sorted(set(a.roles) & v2._STRUCTURE_ROLES))
            group_key = (f_pair[0], f_pair[1], role_sig)
            score = (-overlap, -(a.row_count + b.row_count), a.table_name, b.table_name, a, b)
            prev = best_by_group.get(group_key)
            if prev is None or score[:4] < prev[:4]:
                best_by_group[group_key] = score

    ordered = sorted(best_by_group.values(), key=lambda item: (item[0], item[1], item[2], item[3]))
    return [(item[4], item[5]) for item in ordered]


def _build_compare_card(
    v2: Any,
    catalog: Any,
    sheets_db: Path | str,
    rep_date: dt.date,
    corpus_set: set[str],
    deadline: float,
) -> InsightCard | None:
    pairs = _select_cross_file_compare_pairs(v2, sheets_db, catalog.tables)
    if not pairs:
        return None
    prims: list[Any] = []
    for entry_a, entry_b in pairs:
        if time.monotonic() >= deadline:
            break
        raw_res = v2.table_compare_join(sheets_db, entry_a, entry_b, "", rep_date, top_k=5)
        cmp_facts = tuple(f for f in raw_res.facts if f.kind in _COMPARE_FACT_KINDS)
        if not cmp_facts:
            continue
        prims.append(
            v2.PrimitiveResult(
                primitive=raw_res.primitive,
                table_name=raw_res.table_name,
                file=raw_res.file,
                sheet=raw_res.sheet,
                report_date=raw_res.report_date,
                row_count=raw_res.row_count,
                facts=cmp_facts,
                metrics=raw_res.metrics,
                matched_tokens=raw_res.matched_tokens,
                dropped_facts=raw_res.dropped_facts,
                extra_files=raw_res.extra_files,
            )
        )
    return _card_from_primitives(
        v2,
        topic="compare",
        title="Compare tables across files",
        prims=prims,
        corpus_set=corpus_set,
        route_class="compare",
        policy_note="dates compared as written; joins matched on normalised key values",
    )


def _build_graph_card(
    v2: Any,
    passages_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    corpus_set: set[str],
) -> InsightCard | None:
    if not passages_by_file:
        return None
    flat_passages: list[dict[str, Any]] = []
    for rel_key in sorted(passages_by_file):
        for item in passages_by_file[rel_key]:
            if not isinstance(item, Mapping):
                continue
            entry = dict(item)
            if not entry.get("source"):
                entry["source"] = rel_key
            flat_passages.append(entry)
    if not flat_passages:
        return None
    extracted = v2._extract_graph_from_passages(flat_passages, "")
    if extracted is None:
        return None
    graph_obj, _ = extracted
    g_res = v2.graph_analyze(graph_obj, "", top_k=5)
    if not g_res.facts:
        return None
    return _card_from_primitives(
        v2,
        topic="graph",
        title="Graph analysis: critical path, bottlenecks, and hierarchy",
        prims=[g_res],
        corpus_set=corpus_set,
        route_class="graph",
    )


def _build_insights_with_date(
    corpus_db: Path | str | None,
    sheets_db: Path | str | None,
    passages_by_file: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    report_date: str | dt.date | None = None,
    *,
    budget_s: float | None = None,
) -> tuple[list[InsightCard], str]:
    """Compute verified deterministic insight cards and return ``(cards, report_date_iso)``."""
    mods = _load_v2_modules()
    if mods is None:
        return [], dt.date.today().isoformat()
    v2, _dc, dp = mods

    eff_budget = insights_budget_s() if budget_s is None else max(0.0, float(budget_s))
    deadline = time.monotonic() + eff_budget

    resolved_sheets = Path(sheets_db) if sheets_db is not None else None
    has_sheets = resolved_sheets is not None and resolved_sheets.is_file()

    resolved_passages: Mapping[str, Sequence[Mapping[str, Any]]]
    if passages_by_file is not None:
        resolved_passages = passages_by_file
    elif corpus_db is not None:
        resolved_passages = _load_passages_from_db(corpus_db)
    else:
        resolved_passages = {}

    db_files = _load_corpus_files(corpus_db)
    catalog = v2.corpus_catalog(
        None,
        resolved_sheets if has_sheets else None,
        file_names=db_files,
    )

    corpus_files = list(
        dict.fromkeys(
            f
            for f in [*db_files, *catalog.file_names, *sorted(resolved_passages)]
            if f and f != INSIGHTS_REL_KEY
        )
    )
    corpus_set = set(corpus_files)

    rep_date = _resolve_report_date(report_date, catalog, resolved_sheets if has_sheets else None)
    rep_iso = rep_date.isoformat()

    cards: list[InsightCard] = []

    def _run_step(topic: str, fn: Any) -> bool:
        if time.monotonic() >= deadline:
            _log_warn(f"wall-clock budget ({eff_budget:.1f}s) reached before {topic}; stopping")
            return False
        try:
            card = fn()
        except Exception as exc:
            _log_warn(f"{topic} skipped after error ({type(exc).__name__}: {exc})")
            return True
        if card is not None and card.text.strip():
            cards.append(card)
        return True

    if not _run_step(
        "profile",
        lambda: _build_profile_card(v2, catalog, corpus_files, corpus_set, rep_iso),
    ):
        return cards, rep_iso

    if has_sheets and resolved_sheets is not None and catalog.tables:
        if not _run_step(
            "rollups",
            lambda: _build_rollups_card(
                v2, catalog, resolved_sheets, rep_date, corpus_set, deadline
            ),
        ):
            return cards, rep_iso
        if not _run_step(
            "expiry",
            lambda: _build_expiry_card(v2, dp, catalog, resolved_sheets, rep_date, corpus_set),
        ):
            return cards, rep_iso
        if not _run_step(
            "anomalies",
            lambda: _build_anomalies_card(v2, dp, catalog, resolved_sheets, rep_date, corpus_set),
        ):
            return cards, rep_iso
        if not _run_step(
            "conflicts",
            lambda: _build_conflicts_card(v2, dp, catalog, resolved_sheets, rep_iso, corpus_set),
        ):
            return cards, rep_iso
        if not _run_step(
            "compare",
            lambda: _build_compare_card(
                v2, catalog, resolved_sheets, rep_date, corpus_set, deadline
            ),
        ):
            return cards, rep_iso

    _run_step(
        "graph",
        lambda: _build_graph_card(v2, resolved_passages, corpus_set),
    )
    return cards, rep_iso


def build_insights(
    corpus_db: Path | str | None,
    sheets_db: Path | str | None,
    passages_by_file: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    report_date: str | dt.date | None = None,
    *,
    budget_s: float | None = None,
) -> list[InsightCard]:
    """Compute verified deterministic insight cards from corpus DB, sheets DB, and passages."""
    cards, _ = _build_insights_with_date(
        corpus_db,
        sheets_db,
        passages_by_file,
        report_date,
        budget_s=budget_s,
    )
    return cards


def format_insights_report(cards: Sequence[InsightCard], *, report_date: str) -> str:
    """Format insight cards into plain markdown for ``<corpus_db>.insights.md``."""
    lines = [
        "# Corpus Insights",
        "",
        (
            f"Computed by the system as of {report_date} "
            "(deterministic analysis, not written by a person)."
        ),
    ]
    for card in cards:
        files_str = ", ".join(card.files) if card.files else "corpus"
        lines.extend(
            [
                "",
                f"## {card.title}",
                "",
                (
                    f"Computed by the system from {files_str} as of {report_date} "
                    "(deterministic analysis, not written by a person)."
                ),
                "",
                card.text,
            ]
        )
    lines.append("")
    return "\n".join(lines)


def _insights_chunks(
    cards: Sequence[InsightCard],
    *,
    report_date: str,
    report_sha256: str,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for pos, card in enumerate(cards):
        section = f"Corpus insight: {card.title}"
        header = f"{INSIGHTS_REL_KEY} > {section}"
        files_str = ", ".join(card.files) if card.files else "corpus"
        prefix = (
            f"Computed by the system from {files_str} as of {report_date} "
            "(deterministic analysis, not written by a person)."
        )
        chunk_text = f"{prefix}\n{card.text}"
        chunks.append(
            Chunk(
                id=f"{INSIGHTS_REL_KEY}#{pos}",
                file_sha256=report_sha256,
                chunk_sha256=hashlib.sha256(chunk_text.encode("utf-8")).hexdigest(),
                position=pos,
                page=None,
                section=section,
                file_date=report_date,
                source=INSIGHTS_REL_KEY,
                header=header,
                text=chunk_text,
                fmt="md",
                slide=None,
                sheet=None,
                canonical_sha256="",
                converter=INSIGHTS_CONVERTER,
                ocr_confidence=None,
            )
        )
    return chunks


def _sync_insights_fts(
    conn: sqlite3.Connection,
    retriever: Any,
    insight_chunks: Sequence[Chunk],
) -> None:
    if getattr(retriever, "_bm25", None) is None:
        retriever.build_streaming(iter(insight_chunks), prune_missing=False)
        return
    rows = conn.execute(
        "SELECT chunk_id, file_sha256, chunk_sha256, position, page, section,"
        " file_date, source, header, text, fmt, slide, sheet,"
        " canonical_sha256, converter, ocr_confidence FROM chunk_data ORDER BY ord"
    ).fetchall()
    all_chunks = [
        Chunk(
            id=r[0],
            file_sha256=r[1],
            chunk_sha256=r[2],
            position=r[3],
            page=r[4],
            section=r[5],
            file_date=r[6],
            source=r[7],
            header=r[8],
            text=r[9],
            fmt=r[10],
            slide=r[11],
            sheet=r[12],
            canonical_sha256=r[13],
            converter=r[14] or "",
            ocr_confidence=float(r[15]) if r[15] is not None else None,
        )
        for r in rows
    ]
    retriever.build(all_chunks)


def apply_ingest_insights(
    conn: sqlite3.Connection,
    corpus_db: Path,
    retriever: Any,
    *,
    report_date: str | dt.date | None = None,
) -> int:
    """Build insight cards, index virtual doc chunks, update ``file_cards``, and write report."""
    from voice_agent.rag import sheet_sql

    conn.execute("DELETE FROM chunk_data WHERE rel_key = ?", (INSIGHTS_REL_KEY,))
    conn.execute("DELETE FROM file_cards WHERE rel_key = ?", (INSIGHTS_REL_KEY,))
    conn.commit()

    sheets_db = sheet_sql.sheets_db_path(corpus_db)
    has_sheets = sheets_db.is_file()
    passages_by_file = _load_passages_from_db(corpus_db)

    cards, rep_iso = _build_insights_with_date(
        corpus_db,
        sheets_db if has_sheets else None,
        passages_by_file,
        report_date,
    )
    report_path = insights_report_path(corpus_db)
    if not cards:
        report_path.unlink(missing_ok=True)
        return 0

    report_md = format_insights_report(cards, report_date=rep_iso)
    report_path.write_text(report_md, encoding="utf-8")
    report_sha256 = hashlib.sha256(report_md.encode("utf-8")).hexdigest()

    chunks = _insights_chunks(cards, report_date=rep_iso, report_sha256=report_sha256)
    base_row = conn.execute("SELECT COALESCE(MAX(ord), -1) FROM chunk_data").fetchone()
    base_ord = int(base_row[0]) + 1 if base_row else 0

    for offset, chunk in enumerate(chunks):
        conn.execute(
            "INSERT OR REPLACE INTO chunk_data VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                chunk.id,
                INSIGHTS_REL_KEY,
                base_ord + offset,
                chunk.file_sha256,
                chunk.chunk_sha256,
                chunk.position,
                chunk.page,
                chunk.section,
                chunk.file_date,
                chunk.source,
                chunk.header,
                chunk.text,
                chunk.fmt,
                chunk.slide,
                chunk.sheet,
                chunk.canonical_sha256,
                chunk.converter,
                None,
            ),
        )

    all_entities = list(dict.fromkeys(f for card in cards for f in card.files if f))
    fcard = FileCard(
        rel_key=INSIGHTS_REL_KEY,
        title=INSIGHTS_CARD_TITLE,
        kind="md",
        sections=[chunk.section for chunk in chunks],
        top_entities=all_entities[:25],
        date_min=rep_iso,
        date_max=rep_iso,
        row_count=0,
        chunk_count=len(chunks),
    )
    conn.execute(
        "INSERT OR REPLACE INTO file_cards VALUES (?, ?)",
        (INSIGHTS_REL_KEY, card_to_json(fcard)),
    )
    conn.commit()

    _sync_insights_fts(conn, retriever, chunks)
    return len(chunks)
