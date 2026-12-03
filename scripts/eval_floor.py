"""Ticket 344: relevance-floor sweep (FREE: no model call, no network, $0).

The retrieval lane today returns top-k no matter how weak the match. This
script measures whether a cheap *relevance floor* on the EXISTING file
ranking (``DbIndex._file_ranking`` / ``rank_files``, the ticket 338
ranking, v2 switches OFF = the shipped default) would let retrieval say
"nothing good" for unanswerable questions without costing answerable ones.

For every row of the sets (dev, disjoint60, rep40 -- answerable AND
unanswerable) it computes four retrieval features from the existing
ranking:

  top_score   the top file's score (None when the ranking is empty)
  margin      top1 - top2 file score (None when fewer than 2 files)
  coverage    share of the query's content terms present in the top file
  n_terms     number of distinct query content terms
  n_matched   how many of those terms are present in the top file

"content terms" are ``fts5._match_terms(question)`` -- exactly the terms
the retriever searches with, so coverage is measured on the same units the
ranking already uses. Gold rank (for answerable rows) is the gold file's
position in the top-10 ranking (the ticket 338 convention).

Sets (run from the repo root; see scripts/eval_routing.py for the same DB
conventions). The sealed sets (disjoint60, rep40) are verified against
their sha256 first. eval/multifile/ is NEVER read or touched here.

  python scripts/eval_floor.py features --set dev
  python scripts/eval_floor.py sweep [--sets dev,rep40,disjoint60]

``features`` writes out/floor/<set>.features.json (one record per row) and
prints the answerable-vs-unanswerable feature distributions. ``sweep``
sweeps a grid of floor rules (score / margin / coverage / matched-term
thresholds, singly and in combination) and, per set, reports for each rule:
unanswerable refused (n/N), answerable wrongly refused (n/N), and the
costly error -- answerable refused although the gold file was rank 1.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))

from eval_routing import (  # noqa: E402
    DEV_DB,
    DEV_QUESTIONS,
    DEV_RAW_ROOT,
    DISJOINT_DB,
    DISJOINT_RAW_ROOT,
    QUERY_MAX_CHARS,
    REP40_DB,
    SEAL_SPECS,
    SEALED_BANNER,
    TOP_N_FILES,
    load_jsonl_rows,
    rep40_raw_root,
    verify_sealed,
)

from voice_agent.rag.dbindex import DbIndex  # noqa: E402
from voice_agent.rag.fts5 import _match_terms  # noqa: E402

DEFAULT_OUT_DIR = REPO_ROOT / "out" / "floor"


@dataclass(frozen=True)
class FloorRow:
    """One question to floor: ``gold_file`` is None for unanswerable rows."""

    id: str
    question: str
    answerable: bool
    gold_file: str | None = None


# --- row loading (answerable + unanswerable) -----------------------------------


def _dev_rows() -> list[FloorRow]:
    rows: list[FloorRow] = []
    for q in load_jsonl_rows(DEV_QUESTIONS):
        if q.get("split") != "dev":
            continue
        qid = str(q.get("id") or "").strip()
        question = str(q.get("question") or "")
        if not qid or not question:
            raise RuntimeError(f"{DEV_QUESTIONS}: row {qid!r} missing id/question")
        na = (q.get("answer") or "") == "Not answerable"
        if na:
            rows.append(FloorRow(qid, question, False, None))
            continue
        if (q.get("flags") or {}).get("out_of_scope_vision"):
            continue  # the 82 in-scope answerable rows (ticket 338 convention)
        doc_id = str(q.get("doc_id") or "").strip()
        if not doc_id:
            raise RuntimeError(f"{DEV_QUESTIONS}: answerable row {qid!r} missing doc_id")
        rows.append(FloorRow(qid, question, True, Path(doc_id).name))
    return rows


def _disjoint_rows() -> list[FloorRow]:
    verify_sealed("disjoint60")
    path = SEAL_SPECS["disjoint60"][0]
    rows: list[FloorRow] = []
    for q in load_jsonl_rows(path):
        qid = str(q.get("id") or "").strip()
        question = str(q.get("question") or "")
        if not qid or not question:
            raise RuntimeError(f"{path}: row {qid!r} missing id/question")
        na = (q.get("answer") or "") == "Not answerable"
        if na:
            rows.append(FloorRow(qid, question, False, None))
            continue
        doc_id = str(q.get("doc_id") or "").strip()
        if not doc_id:
            raise RuntimeError(f"{path}: answerable row {qid!r} missing doc_id")
        rows.append(FloorRow(qid, question, True, Path(doc_id).name))
    return rows


def _rep40_rows() -> list[FloorRow]:
    verify_sealed("rep40")
    path = SEAL_SPECS["rep40"][0]
    rows: list[FloorRow] = []
    for r in load_jsonl_rows(path):
        stratum = str(r.get("stratum"))
        qid = str(r.get("id") or "").strip()
        question = str(r.get("question") or "")
        if not qid or not question:
            raise RuntimeError(f"rep40 row {qid!r} missing id/question")
        if stratum == "unanswerable":
            rows.append(FloorRow(qid, question, False, None))
            continue
        if stratum not in ("office", "sheet_math", "html_md"):
            continue  # doc strata only (web/combo rows are not document rows)
        evidence = r.get("evidence") or []
        file_ = str((evidence[0] or {}).get("file") or "").strip() if evidence else ""
        if not file_:
            raise RuntimeError(f"rep40 doc row {qid!r} has no evidence file")
        rows.append(FloorRow(qid, question, True, Path(file_).name))
    return rows


def resolve_rows(set_name: str) -> tuple[list[FloorRow], Path, Path | None, bool]:
    """(rows, db, raw_root, sealed) for one set name."""
    if set_name == "dev":
        return _dev_rows(), DEV_DB, DEV_RAW_ROOT, False
    if set_name == "disjoint60":
        return _disjoint_rows(), DISJOINT_DB, DISJOINT_RAW_ROOT, True
    if set_name == "rep40":
        return _rep40_rows(), REP40_DB, rep40_raw_root(), True
    raise RuntimeError(f"unknown set {set_name!r} (want dev|disjoint60|rep40)")


# --- feature extraction (the existing ranking, v2 off) --------------------------


def _ranked_features(index: DbIndex, question: str) -> dict[str, Any]:
    """The floor features for one question, from the shared file ranking.

    Uses the private ``_file_ranking`` (under the index lock) so that
    ``top_score``/``margin`` come from exactly the ``order`` that
    ``rank_files`` returns, and ``coverage``/``n_matched`` from exactly the
    per-term hits that ranking used.
    """
    query = question[:QUERY_MAX_CHARS]
    terms = _match_terms(query)
    with index._lock:  # noqa: SLF001 - evaluation reads the shared helper
        ranked = index._file_ranking(query)  # noqa: SLF001
    if ranked is None or not ranked.order:
        return {
            "top_score": None,
            "margin": None,
            "top_file": None,
            "coverage": 0.0,
            "n_terms": len(terms),
            "n_matched": 0,
        }
    order = ranked.order
    top_file, top_score = order[0]
    margin = (top_score - order[1][1]) if len(order) > 1 else None
    matched = 0
    for t in terms:
        hh = ranked.term_hits.get(t) or []
        if any(cid.rsplit("#", 1)[0] == top_file for cid, _ in hh):
            matched += 1
    coverage = (matched / len(terms)) if terms else 0.0
    return {
        "top_score": top_score,
        "margin": margin,
        "top_file": Path(top_file).name,
        "coverage": coverage,
        "n_terms": len(terms),
        "n_matched": matched,
    }


def compute_features(set_name: str) -> dict[str, Any]:
    rows, db, raw_root, sealed = resolve_rows(set_name)
    if sealed:
        print(SEALED_BANNER, flush=True)
    if not db.is_file():
        raise RuntimeError(f"corpus DB not found: {db}")
    index = DbIndex(db, raw_root=raw_root)
    try:
        per: list[dict[str, Any]] = []
        for row in rows:
            feats = _ranked_features(index, row.question)
            entry: dict[str, Any] = {
                "id": row.id,
                "answerable": row.answerable,
                "gold_file": row.gold_file,
                "rank": None,
                **feats,
            }
            if row.gold_file is not None:
                entry["rank"] = _gold_rank(index, row)
            per.append(entry)
    finally:
        index.close()
    return {
        "set": set_name,
        "sealed": sealed,
        "db": str(db),
        "raw_root": str(raw_root) if raw_root is not None else None,
        "n_rows": len(per),
        "n_answerable": sum(1 for e in per if e["answerable"]),
        "n_unanswerable": sum(1 for e in per if not e["answerable"]),
        "rows": per,
    }


def _gold_rank(index: DbIndex, row: FloorRow) -> int | None:
    """The gold file's 1-based rank in the top-10 (None if absent)."""
    query = row.question[:QUERY_MAX_CHARS]
    with index._lock:  # noqa: SLF001
        ranked = index._file_ranking(query)  # noqa: SLF001
    if ranked is None:
        return None
    top = [Path(rk).name for rk, _ in ranked.order[:TOP_N_FILES]]
    return next((i + 1 for i, name in enumerate(top) if name == row.gold_file), None)


# --- floor rule (the pure decision; mirrors floor.py) ---------------------------


@dataclass(frozen=True)
class FloorConfig:
    """A floor rule. ``None`` disables a condition. ``mode`` "any" refuses
    when ANY active condition fires; "all" refuses only when ALL fire."""

    min_score: float | None = None
    min_margin: float | None = None
    min_coverage: float | None = None
    min_matched: int | None = None
    mode: str = "any"
    label: str = field(default="", compare=False)


def below_floor(features: dict[str, Any], cfg: FloorConfig) -> bool:
    """True when the floor says 'nothing good' for this ranking.

    An empty ranking (top_score is None) is always below the floor. A
    margin condition is skipped when the margin is unknown (fewer than two
    files) - it can only abstain, never refuse, on that signal alone.
    """
    top_score = features.get("top_score")
    if top_score is None:
        return True
    conditions: list[bool] = []
    if cfg.min_score is not None:
        conditions.append(top_score < cfg.min_score)
    margin = features.get("margin")
    if cfg.min_margin is not None and margin is not None:
        conditions.append(margin < cfg.min_margin)
    if cfg.min_coverage is not None:
        conditions.append(features.get("coverage", 0.0) < cfg.min_coverage)
    if cfg.min_matched is not None:
        conditions.append(features.get("n_matched", 0) < cfg.min_matched)
    if not conditions:
        return False
    return any(conditions) if cfg.mode == "any" else all(conditions)


# --- grid ------------------------------------------------------------------------


def default_grid(payloads: dict[str, dict[str, Any]]) -> list[FloorConfig]:
    """The reproducible sweep grid (ticket 344): every single-feature
    threshold plus 2- and 3-feature combinations. Thresholds are fixed,
    interpretable values (NOT tuned per run); the selection happens after
    the sweep, on the selection sets only.

    Semantics: a condition ``feature < threshold`` fires; ``mode="any"``
    refuses when ANY active condition fires, ``mode="all"`` when ALL do.
    """
    score_th = (10, 12, 14, 16, 18, 20, 22, 24, 28, 32, 40, 50)
    margin_th = (0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0)
    cov_th = (0.4, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.9, 0.95)
    matched_th = (1, 2, 3, 4, 5, 6)

    grid: list[FloorConfig] = []
    for t in score_th:
        grid.append(FloorConfig(min_score=float(t), label=f"score<{t}"))
    for t in margin_th:
        grid.append(FloorConfig(min_margin=float(t), label=f"margin<{t}"))
    for t in cov_th:
        grid.append(FloorConfig(min_coverage=float(t), label=f"cov<{t}"))
    for t in matched_th:
        grid.append(FloorConfig(min_matched=t, label=f"matched<{t}"))

    def pairs(a: str, b: str, va: tuple, vb: tuple, modes: tuple[str, ...] = ("all",)) -> None:
        for x in va:
            for y in vb:
                for m in modes:
                    kw = {f"min_{a}": x, f"min_{b}": y, "mode": m}
                    grid.append(FloorConfig(label=f"({a}<{x} {m} {b}<{y})", **kw))

    pairs("score", "coverage", (12, 16, 20, 24, 32), (0.7, 0.75, 0.8, 0.9, 0.95))
    pairs("score", "matched", (12, 16, 20, 24, 32), (2, 3, 4, 5))
    pairs("score", "margin", (12, 16, 20, 24), (0.5, 1.0, 2.0, 3.0))
    pairs("coverage", "matched", (0.55, 0.6, 0.65, 0.7, 0.75), (2, 3, 4, 5, 6))
    pairs("coverage", "margin", (0.55, 0.6, 0.65, 0.7), (0.5, 1.0, 2.0, 3.0))
    pairs("margin", "matched", (0.3, 0.5, 1.0, 2.0), (2, 3, 4, 5))
    # OR-combinations: refuse when either signal is weak
    pairs("coverage", "matched", (0.55, 0.6, 0.7), (2, 3, 4), modes=("any",))

    # 3-feature conjunctions (the "short fully-covered question with a weak
    # score" corner, and score+margin+matched)
    for s in (14, 18, 22):
        for c in (0.9, 0.95, 0.999):
            for m in (3, 4, 5, 6):
                grid.append(
                    FloorConfig(
                        min_score=float(s),
                        min_coverage=float(c),
                        min_matched=m,
                        mode="all",
                        label=f"(score<{s} & cov<{c} & matched<{m})",
                    )
                )
    for s in (14, 18, 22):
        for mg in (1.0, 2.0, 3.0):
            for m in (3, 4):
                grid.append(
                    FloorConfig(
                        min_score=float(s),
                        min_margin=float(mg),
                        min_matched=m,
                        mode="all",
                        label=f"(score<{s} & margin<{mg} & matched<{m})",
                    )
                )
    return grid


# --- sweeping ----------------------------------------------------------------------


def sweep_set(payload: dict[str, Any], grid: list[FloorConfig]) -> list[dict[str, Any]]:
    n_ua = payload["n_unanswerable"]
    n_ans = payload["n_answerable"]
    out: list[dict[str, Any]] = []
    for cfg in grid:
        ua_ref = ans_ref = ans_ref_r1 = 0
        for e in payload["rows"]:
            if below_floor(e, cfg):
                if e["answerable"]:
                    ans_ref += 1
                    if e["rank"] == 1:
                        ans_ref_r1 += 1
                else:
                    ua_ref += 1
        out.append(
            {
                "rule": cfg.label,
                "cfg": {
                    "min_score": cfg.min_score,
                    "min_margin": cfg.min_margin,
                    "min_coverage": cfg.min_coverage,
                    "min_matched": cfg.min_matched,
                    "mode": cfg.mode,
                },
                "unanswerable_refused": f"{ua_ref}/{n_ua}",
                "unanswerable_refused_n": ua_ref,
                "answerable_wrong_refused": f"{ans_ref}/{n_ans}",
                "answerable_wrong_refused_n": ans_ref,
                "answerable_wrong_refused_rank1": f"{ans_ref_r1}",
            }
        )
    return out


def _print_set(name: str, payload: dict[str, Any], results: list[dict[str, Any]]) -> None:
    print(
        f"\n=== {name}: {payload['n_answerable']} answerable + "
        f"{payload['n_unanswerable']} unanswerable ==="
    )
    print(f"{'rule':<34} {'UA refused':>12} {'ANS wrong-ref':>14} {'ANS wrong-ref R@1':>18}")
    # baseline first
    print(
        f"{'(no floor)':<34} {'0/' + str(payload['n_unanswerable']):>12} "
        f"{'0/' + str(payload['n_answerable']):>14} {'0':>18}"
    )
    for r in results:
        print(
            f"{r['rule']:<34} {r['unanswerable_refused']:>12} "
            f"{r['answerable_wrong_refused']:>14} {r['answerable_wrong_refused_rank1']:>18}"
        )


# --- commands ----------------------------------------------------------------------


def cmd_features(argv: list[str]) -> int:
    out_dir = Path(argv.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in argv.sets:
        payload = compute_features(name)
        path = out_dir / f"{name}.features.json"
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {path}")
        _print_distribution(payload)
    return 0


def _print_distribution(payload: dict[str, Any]) -> None:
    print(f"\n=== feature distribution: {payload['set']} ===")
    for label, key in (
        ("top_score", "top_score"),
        ("margin", "margin"),
        ("coverage", "coverage"),
        ("n_terms", "n_terms"),
        ("n_matched", "n_matched"),
    ):
        print(
            f"  {label:12} ans={_fmt_vals([e[key] for e in payload['rows'] if e['answerable']])} "
            f"ua={_fmt_vals([e[key] for e in payload['rows'] if not e['answerable']])}"
        )
    # gold rank histogram for answerable rows
    ranks: dict[str, int] = {}
    for e in payload["rows"]:
        if e["answerable"]:
            k = str(e["rank"])
            ranks[k] = ranks.get(k, 0) + 1
    print(
        "  gold rank   ans: "
        + " ".join(f"{k}:{v}" for k, v in sorted(ranks.items(), key=lambda x: str(x[0])))
    )


def _fmt_vals(vals: list[Any]) -> str:
    nums = [v for v in vals if v is not None]
    if not nums:
        return "(none)"
    nums = sorted(nums)
    n = len(nums)

    def q(frac: float) -> float:
        return round(nums[min(n - 1, int(frac * n))], 3)

    return f"n={n} min={nums[0]} p25={q(0.25)} p50={q(0.5)} p75={q(0.75)} max={nums[-1]}"


def _load_or_compute(names: list[str], out_dir: Path) -> dict[str, dict[str, Any]]:
    payloads: dict[str, dict[str, Any]] = {}
    for name in names:
        path = out_dir / f"{name}.features.json"
        if path.is_file():
            payloads[name] = json.loads(path.read_text(encoding="utf-8"))
            print(f"loaded {path}")
        else:
            payloads[name] = compute_features(name)
            text = json.dumps(payloads[name], indent=2, ensure_ascii=False) + "\n"
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path}")
    return payloads


def cmd_sweep(argv: list[str]) -> int:
    out_dir = Path(argv.out_dir)
    names = [s.strip() for s in argv.sets.split(",") if s.strip()]
    payloads = _load_or_compute(names, out_dir)
    # the grid is derived from the SELECTION sets only (dev, rep40) when present,
    # else from whatever is loaded
    selection = [n for n in ("dev", "rep40") if n in payloads]
    grid = default_grid({k: payloads[k] for k in selection} or payloads)
    print(f"\ngrid: {len(grid)} rules (derived from: {', '.join(selection) or 'loaded sets'})")
    all_results: dict[str, list[dict[str, Any]]] = {}
    for name in names:
        res = sweep_set(payloads[name], grid)
        all_results[name] = res
        _print_set(name, payloads[name], res)
    # persist the sweep for the report
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "sweep.json"
    out_path.write_text(
        json.dumps(
            {
                "sets": {
                    n: {
                        "n_answerable": payloads[n]["n_answerable"],
                        "n_unanswerable": payloads[n]["n_unanswerable"],
                        "results": all_results[n],
                    }
                    for n in names
                },
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\nwrote {out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="relevance-floor sweep (ticket 344, $0/offline)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_f = sub.add_parser("features", help="compute + cache per-row features")
    p_f.add_argument(
        "--set",
        action="append",
        dest="sets",
        required=True,
        help="dev|disjoint60|rep40 (repeatable)",
    )
    p_f.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    p_f.set_defaults(fn=cmd_features)
    p_s = sub.add_parser("sweep", help="sweep the floor-rule grid")
    p_s.add_argument(
        "--sets", default="dev,rep40,disjoint60", help="comma list (default all three)"
    )
    p_s.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    p_s.set_defaults(fn=cmd_sweep)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"eval_floor: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
