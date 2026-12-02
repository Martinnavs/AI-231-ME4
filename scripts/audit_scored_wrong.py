"""Ticket 340 (deliverable 2): the "right but scored wrong" audit.

Read-only over ``out/mmlongdoc/score-*.json`` (the stored dev runs): for every
in-scope ANSWERABLE row whose SPOKEN answer contains the gold value (after the
official normalisation - ``get_clean_string``; numbers compared as numbers with
the official ``is_float_equal`` / Int semantics) but the official score is
< 0.5 and score_clean is < 0.5, the row is listed, grouped by cause:

- ``extractor_not_answerable`` - the extractor emitted "Not answerable"
  although the spoken answer carries the value (an extractor bug, not a
  scorer bug: the shadow scorer only sees the extracted answer);
- ``list_wrap`` - the extraction wraps the right single value in a
  one-element list string (the Haiku q0141/q0382 pattern);
- ``prefix_text`` - the extraction matches the gold after stripping a
  leading "Unit N:" per-item label or an "As per <file>: " citation lead;
- ``unit_scale`` - the extracted number differs from the gold only by a
  scale word / a power of 10^3 (the unit_comma_strip class);
- ``format`` - anything else (word order, parentheses, phrasing).

score_clean is RECOMPUTED with the current shadow rules from the stored
extractions (no extractor call, no network) and the stored official score is
re-verified against a recomputation with the vendored rules (mismatches are
reported). Prints the per-run counts and row ids and writes
``out/mmlongdoc/audit-scored-wrong-340.md``.

Usage: ``python scripts/audit_scored_wrong.py`` (offline).
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
OUT_DIR = REPO_ROOT / "out" / "mmlongdoc"
REPORT_PATH = OUT_DIR / "audit-scored-wrong-340.md"

CAUSES = (
    "extractor_not_answerable",
    "list_wrap",
    "prefix_text",
    "unit_scale",
    "format",
)
# scale factors (10^3, 10^5 lakh, 10^6, 10^7 crore, 10^9, 10^12)
_SCALE_FACTORS = (
    1_000.0,
    100_000.0,
    1_000_000.0,
    10_000_000.0,
    1_000_000_000.0,
    1_000_000_000_000.0,
)

# a number span in a spoken line: optional sign/currency, comma-grouped
# digits, optional decimal, optional trailing % or scale word
_NUM_SPAN_RE = re.compile(
    r"[-+]?\s?[$\u20b9\u00a2\u00a3\u20ac\u00a5]?\s?\d[\d,]*(?:\.\d+)?\s?"
    r"(?:%|\s*(?:thousand|lakh|lacs|lac|crore|million|billion|trillion))?"
)
# a citation lead on a string extraction: "As per <file>: " / "From your <file>: "
_CITATION_LEAD_RE = re.compile(
    r"^\s*(?:as per |from (?:the |your )?)[^:]{0,160}:\s+", re.IGNORECASE
)


def _load_score_clean() -> Any:
    spec = importlib.util.spec_from_file_location(
        "mmlongdoc_score_clean", HERE / "mmlongdoc_score_clean.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {HERE / 'mmlongdoc_score_clean.py'}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scc = _load_score_clean()
OFFICIAL = scc.load_official()


def _official_score(gold: Any, pred: Any, fmt: str) -> float:
    with contextlib.redirect_stdout(io.StringIO()):
        return float(OFFICIAL.eval_score(gold, pred, fmt))


def _clean_number(value: Any) -> str:
    """The official normalisation, plus comma removal: ``get_clean_string``
    does not strip thousands separators (that is exactly the bug the shadow
    ``unit_comma_strip`` rule works around), so a comma-grouped number can
    never parse without it."""
    t = OFFICIAL.get_clean_string(value)
    return t.replace(",", "")


def _word_boundary_contains(hay: str, needle: str) -> bool:
    if not needle:
        return False
    return re.search(r"(?<![0-9a-z])" + re.escape(needle) + r"(?![0-9a-z])", hay) is not None


def _gold_number(gold: Any) -> float | None:
    t = _clean_number(gold)
    try:
        return float(t)
    except ValueError:
        return None


def _spoken_number_candidates(spoken: str) -> list[float]:
    out: list[float] = []
    for m in _NUM_SPAN_RE.finditer(spoken):
        t = _clean_number(m.group(0))
        with contextlib.suppress(ValueError):
            out.append(float(t))
    return out


def _string_gold_in_spoken(gold: Any, spoken: str) -> bool:
    g = OFFICIAL.get_clean_string(gold)
    if not g:
        return False
    hay = scc.norm_text(spoken)
    return _word_boundary_contains(hay, g)


def spoken_contains_gold(row: Mapping[str, Any]) -> bool:
    """The row's SPOKEN answer carries the gold value (the official
    normalisation; numbers compared as numbers - Int exact on the int,
    Float with the official is_float_equal incl. the percent candidates)."""
    fmt = str(row.get("answer_format") or "Str")
    spoken = row.get("spoken")
    if spoken is None or not str(spoken).strip():
        return False
    gold = row.get("gold")
    sp = str(spoken)
    if fmt in ("Int", "Float"):
        g = _gold_number(gold)
        if g is None:  # a non-numeric gold of a numeric format: fall back to text
            return _string_gold_in_spoken(gold, sp)
        for cand in _spoken_number_candidates(sp):
            if fmt == "Int":
                if int(g) == int(cand):
                    return True
            elif OFFICIAL.is_float_equal(g, cand, include_percentage=True, is_close=True):
                return True
        return False
    if fmt == "List":
        items = scc._to_list(gold)
        if not items:
            return False
        hay = scc.norm_text(sp)
        return all(_word_boundary_contains(hay, OFFICIAL.get_clean_string(it)) for it in items)
    return _string_gold_in_spoken(gold, sp)


def classify(row: Mapping[str, Any]) -> str:
    """The cause group of a flagged row (first match wins)."""
    ext = row.get("extracted")
    gold = row.get("gold")
    fmt = str(row.get("answer_format") or "Str")
    # 1. the extractor said "Not answerable" although the spoken line has the value
    if scc.is_refusal_text(ext):
        return "extractor_not_answerable"
    # 2. list wrap: a one-element list whose element the official scores >= 0.5
    elem = scc.singleton_list_element(ext)
    if elem is not None and _official_score(gold, elem, fmt) >= 0.5:
        return "list_wrap"
    # 3. prefix text: a "Unit N:" per-item label or a citation lead that,
    #    stripped, leaves an extraction the official scores >= 0.5
    if fmt == "List":
        gt_l = scc._to_list(gold)
        pd_l = scc._to_list(ext)
        if gt_l is not None and pd_l is not None and len(gt_l) == len(pd_l):
            stripped = [scc.strip_item_prefix(x) for x in pd_l]
            if stripped != pd_l and _official_score(gold, stripped, fmt) >= 0.5:
                return "prefix_text"
    else:
        t = str(ext or "").strip()
        m = _CITATION_LEAD_RE.match(t)
        if m and _official_score(gold, t[m.end() :], fmt) >= 0.5:
            return "prefix_text"
    # 4. unit/scale: both sides parse as numbers, disagree, ratio is a scale factor
    try:
        gv = float(_clean_number(gold))
        pv = float(_clean_number(ext))
    except (ValueError, TypeError):
        return "format"
    if gv != 0.0 and pv != 0.0:
        for factor in _SCALE_FACTORS:
            if abs(pv - gv * factor) <= 1e-9 * max(1.0, abs(gv * factor)):
                return "unit_scale"
            if abs(pv * factor - gv) <= 1e-9 * max(1.0, abs(gv)):
                return "unit_scale"
    return "format"


def _clip(text: Any, n: int = 90) -> str:
    s = str(text if text is not None else "")
    return s if len(s) <= n else s[: n - 1] + "\u2026"


def audit_file(path: Path) -> dict[str, Any]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    rows = doc.get("rows") or []
    overrides = scc.load_gold_overrides()
    tag = str(doc.get("tag") or path.stem)
    n_rows = len(rows)
    n_in_scope_answerable = 0
    n_spoken_has_gold = 0
    n_official_mismatch = 0
    flagged: list[dict[str, Any]] = []
    fixed: list[dict[str, Any]] = []
    for r in rows:
        if r.get("out_of_scope_vision") or r.get("unanswerable"):
            continue
        n_in_scope_answerable += 1
        if not spoken_contains_gold(r):
            continue
        n_spoken_has_gold += 1
        rec = scc.score_clean_row(
            str(r["id"]),
            r["gold"],
            r["extracted"],
            str(r.get("answer_format") or "Str"),
            overrides=overrides,
            official=OFFICIAL,
        )
        if rec["clean_bucket"] in ("excluded", "disputed"):
            continue  # corrupted/disputed gold: the gold value cannot be trusted
        official = _official_score(r["gold"], r["extracted"], str(r.get("answer_format") or "Str"))
        stored = float(r.get("score") or 0.0)
        if abs(official - stored) > 1e-9:
            n_official_mismatch += 1
        clean = rec["score_clean"]
        clean_v = 0.0 if clean is None else float(clean)
        entry = {
            "id": str(r.get("id")),
            "cause": classify(r),
            "gold": r.get("gold"),
            "spoken": r.get("spoken"),
            "extracted": r.get("extracted"),
            "official": official,
            "clean": clean_v,
            "rules": rec["clean_rules"],
        }
        if official < 0.5 and clean_v < 0.5:
            flagged.append(entry)
        elif official < 0.5:
            fixed.append(entry)
    return {
        "file": path.name,
        "tag": tag,
        "n_rows": n_rows,
        "n_in_scope_answerable": n_in_scope_answerable,
        "n_spoken_has_gold": n_spoken_has_gold,
        "n_official_mismatch": n_official_mismatch,
        "flagged": flagged,
        "fixed": fixed,
    }


def _counts(flagged: list[dict[str, Any]]) -> dict[str, int]:
    out = {c: 0 for c in CAUSES}
    for e in flagged:
        out[e["cause"]] += 1
    return out


def write_report(results: list[dict[str, Any]], candidates_md: str) -> None:
    lines: list[str] = []
    lines.append('# Ticket 340: the "right but scored wrong" audit (measurement only)')
    lines.append("")
    lines.append("Read-only over `out/mmlongdoc/score-*.json` (no extractor call, no network).")
    lines.append("")
    lines.append("## Method")
    lines.append("")
    lines.append(
        "- population: every `score-*.json` run; only in-scope ANSWERABLE rows with a spoken line."
    )
    lines.append(
        '- "the spoken answer contains the gold value": Int/Float rows - a number span of the'
        " spoken line equals the gold after the official `get_clean_string` (plus comma removal,"
        " which the official rule lacks) compared as numbers (Int: exact on the int; Float: the"
        " official `is_float_equal`, rel_tol 0.01, percent candidates); Str/None - the"
        " official-cleaned gold appears at a word boundary in the normalised spoken line; List -"
        " every official-cleaned gold item does."
    )
    lines.append(
        "- flagged rows: official score < 0.5 AND score_clean < 0.5. score_clean is RECOMPUTED"
        " with the current shadow rules from the stored extractions (rows whose gold is"
        " excluded/disputed in `gold_overrides.json` are dropped: their gold value cannot be"
        " trusted). Rows with official < 0.5 but score_clean >= 0.5 are the ones the shadow"
        " metric already credits (ticket 340 rules included) and are listed separately."
    )
    lines.append(
        "- the stored official score is re-verified by recomputation with the vendored rules"
        f" from the stored extractions: {sum(x['n_official_mismatch'] for x in results)}"
        " mismatch(es) (0 expected)."
    )
    lines.append("")
    lines.append("## Per-run counts")
    lines.append("")
    header = (
        "| run | rows | in-scope ans. | spoken has gold | scored wrong |"
        + " | ".join(c for c in CAUSES)
        + " | clean-credits |"
    )
    lines.append(header)
    lines.append("|" + "---|" * (5 + len(CAUSES) + 1))
    for x in results:
        cnt = _counts(x["flagged"])
        lines.append(
            f"| {x['file']} | {x['n_rows']} | {x['n_in_scope_answerable']} | "
            f"{x['n_spoken_has_gold']} | {len(x['flagged'])} |"
            + " | ".join(str(cnt[c]) for c in CAUSES)
            + f" | {len(x['fixed'])} |"
        )
    lines.append("")
    lines.append("## Flagged rows by run (official < 0.5 and score_clean < 0.5)")
    lines.append("")
    any_flagged = False
    for x in results:
        if not x["flagged"]:
            continue
        any_flagged = True
        lines.append(f"### {x['file']}")
        lines.append("")
        lines.append("| id | cause | gold | spoken | extracted | official | clean | rules |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for e in x["flagged"]:
            lines.append(
                f"| {e['id']} | {e['cause']} | {_clip(e['gold'])} | {_clip(e['spoken'])}"
                f" | {_clip(e['extracted'])} | {e['official']} | {e['clean']}"
                f" | {', '.join(e['rules']) or '-'} |"
            )
        lines.append("")
    if not any_flagged:
        lines.append("(none)")
        lines.append("")
    lines.append("## Rows the shadow metric already credits (official < 0.5, score_clean >= 0.5)")
    lines.append("")
    for x in results:
        if not x["fixed"]:
            continue
        ids = ", ".join(
            f"{e['id']} ({e['rules'] and ', '.join(e['rules']) or '-'} -> {e['clean']})"
            for e in x["fixed"]
        )
        lines.append(f"- {x['file']}: {ids}")
    lines.append("")
    lines.append("## Candidates considered but NOT implemented")
    lines.append("")
    lines.append(candidates_md)
    lines.append("")
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


#: The analysis section of the report: rows the audit found that a shadow
#: rule would NOT fix, and why (each tied to concrete row ids).
CANDIDATES_MD = """1. **q1032** (`score-dev-haiku-or-med`) - `extractor_not_answerable`: the
   spoken answer holds both components (`$133.2 million (technology and
   development)` + `$120.1 million (general and administrative)` = 253.3,
   the gold) but the extractor emitted "Not answerable". An EXTRACTOR bug,
   not a scorer bug: `score_clean` only sees the extracted answer, and no
   normalisation rule can recover a value from a refusal. Fixing it would
   require the scorer to re-derive the answer from the spoken line, incl.
   arithmetic (summing the two components) - that is derivation, not
   normalisation, and would change what the shadow metric measures. The
   fix belongs to the extractor lane (the same lane whose damage produced
   the list wraps fixed here: q0141/q0382).
2. **q0639** (`score-dev-reader`, `score-dev-wholedoc-full/pick/scratch/top3`)
   - same class: the spoken line IS the gold ("Subtask") but the extractor
   emitted "Not answerable". Extractor bug; not implementable as a scorer
   rule for the same reason.
3. **q0143** (`score-dev-gemini-low-full109`, `score-dev-wholedoc-full/pick/top3`),
   **q0591** (`score-dev-gemini-low-full109`, `score-dev-oracle`,
   `score-dev-oracle-scratch`) and **q0676** (`score-dev-wholedoc-full/pick`)
   - `format` (over-answer): the model answered a SUPERSET of the gold list
   (all 11 sections instead of the 4 requested chapters; all 26 / 6 panels
   instead of the 4 requested; 15 cities instead of the 11). The spoken
   answer contains the gold, but the extra items are a genuine
   over-answer - a subset-credit rule would turn a wrong answer (answered
   more than was asked) into a right one, violating the ticket's
   conservative constraint. Left as model errors (ticket 337 pattern 3:
   prompt/model fix class).
4. **q0370** (`score-dev-reader`, `score-dev-reader-2a`, `score-dev-vision-336`)
   - gold is ONE name, the model answered TWO ("Mr. K.K. Modi and
   Mr. S.V. Shanbhag"). The human label for q0370 in the 40-row sheet is
   0 (wrong): the grader agrees this is a wrong answer, so the shadow
   metric must not credit it. `conjunct_split` fires only for List golds
   (this gold is Str), so it correctly stays 0.0.
5. **q0634** (`score-dev-oracle`, `score-dev-vorc-hybrid`, `score-dev-vorc-text`)
   - gold is one box (`['Fact Checker']`), the model sees three function
   boxes. A vision row with a DISPUTED gold (ticket 337 [HC]: "does gold
   count the 'Fact checker' node?"). Resolving it takes a gold override in
   `eval/mmlongdoc/gold_overrides.json` (out of scope for this ticket), not
   a scoring rule.

Note on the `list_wrap` cause group: it is empty in this (final,
post-rule) run because `unwrap_singleton_list` already moved those rows
(Haiku q0141, q0382, q1043, q1026; q1022 combined with `unit_comma_strip`)
into the clean-credits set - the pre-rule audit that surfaced them is
recorded in the ticket's Execution Log."""


def main() -> int:
    files = sorted(OUT_DIR.glob("score-*.json"))
    if not files:
        print(f"no score-*.json files under {OUT_DIR}", file=sys.stderr)
        return 1
    results = [audit_file(f) for f in files]
    total_flagged = sum(len(x["flagged"]) for x in results)
    total_fixed = sum(len(x["fixed"]) for x in results)
    total_mismatch = sum(x["n_official_mismatch"] for x in results)
    print(
        f"runs: {len(results)}; official mismatches: {total_mismatch}; "
        f"flagged (official<0.5 & clean<0.5): {total_flagged}; clean-credits: {total_fixed}"
    )
    for x in results:
        cnt = _counts(x["flagged"])
        ids = [f"{e['id']}({e['cause']})" for e in x["flagged"]]
        print(
            f"  {x['file']}: rows={x['n_rows']} spoken_has_gold={x['n_spoken_has_gold']} "
            f"flagged={len(x['flagged'])} {dict(cnt)} fixed={len(x['fixed'])} {ids}"
        )
    write_report(results, CANDIDATES_MD)
    print(f"report: {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
