# Ticket 414b: `table_compare_join` primitive + de-duplicated, entity-balanced headline for DOC_ANALYZE_V2

Builds on 414a (merged; flag `DOC_ANALYZE_V2` default OFF). Read `docs/tickets/414a-analyze-v2.md`, `docs/research/neon-hard-questions-2026-12-04.md` (section 4.3 primitive 2 and 4.4) and `docs/research/qwen-second-opinion-414-2026-12-04.md` (section 5 changes 3 and 5).

## Problem (measured on Qwen with V2 ON, 2026-12-04)
- Comparison questions between two sources ("compare the two stores", "is X cheaper at A or B", "which is bigger", "should I raise prices ...") have no executed primitive: `route()` returns `compare` but `analyze()` returns None, so they fall to the normal lane (abstain or a thin answer).
- On `sh-001` (two stores in scope) the 414a headline spoke the SAME 28-item threshold fact twice (the Inventory sheet and its Reorder Report sheet hold identical data) and dropped the second store entirely because the two largest facts were both from one store.

## Design (generic over any uploaded spreadsheets; no dataset names; everything stays behind `DOC_ANALYZE_V2`)
1. NEW primitive `table_compare_join(db, table_a, table_b, question, report_date, top_k=5) -> PrimitiveResult`:
   a. Entity key discovery: among TEXT-type columns of both tables pick the pair with the highest normalised value overlap (use `_norm_name`; require overlap count >= 5 and Jaccard >= 0.02, prefer columns whose role is `key` or whose header contains name/product/item/sku/title/id); ties -> highest overlap count; none -> the primitive returns no join facts (side-by-side totals only).
   b. Side-by-side facts for each table: row count, SUM of the quantity*price/value column when roles exist (or the existing value role), top-K categories if a group role exists (only with a category cue in the question), and report-date-based status facts the 414a rollup already has (reuse `table_rollup` results; do not recompute differently).
   c. Join facts over the discovered key (SQL via `sheet_sql.run_readonly_sql`, read-only): number of shared entities; for every shared numeric comparison column (a price role first; else cost, else value): count where a<b, b<a, equal; MEAN and MEDIAN of the relative gap `(a-b)/b` in percent (median computed in Python over the fetched pairs, cap 20,000 rows) and the min/max gap; ANTI-JOIN counts (exclusive_a, exclusive_b) and each side's share of its own total value when a value role exists; the top-K shared entities with the largest absolute gap (names + both values).
   d. Entity-level lookup: when the question names a specific item that appears in either table (a >= 2-token phrase from `_extract_entity_phrases` that matches a key value), emit one fact with BOTH sides' quantity/price/date for it (or "not found in <table>").
   e. Optional uniform-shift sensitivity ONLY when the question carries a percentage change ("raise prices by 8%", "after a 7% rise"): count of shared entities where `a*(1+p) > b*(1+cap)` for the cap stated in the question or 12% when "policy"/"band" appears; skip otherwise.
2. Router/executor: `analyze()` now EXECUTES the `compare` class (in addition to rollup/plan): pick the two best tables with the SAME role structure from DIFFERENT files (generic: highest key overlap among cross-file pairs of rollup-capable tables; same-file sheet pairs only when no cross-file pair exists), run `table_compare_join` plus the per-table rollup facts of the plan/threshold kind when the question carries plan/reorder cues. A question that names ONE entity (scoped by 414a) or has no second source returns None (normal lane).
3. HEADLINE QUALITY (applies to all classes): (a) DE-DUPLICATE facts: two facts whose normalised text after the table label is identical, or whose numbers and entity lists are identical, are merged (keep the one from the sheet whose name best matches the question; mention the other sheet only in `sections`); (b) ENTITY BALANCE: when more than one file is in scope the headline must contain at least one fact from EACH in-scope file when each has an eligible fact (take the best-ranked eligible fact per file first, then fill by rank); (c) the headline stays <= 45 words and starts with the most actionable fact.
4. FAITHFULNESS GATE (extend `verify`, flag-gated by the same `DOC_ANALYZE_V2`): the whitelist must accept the figures the new primitive legitimately yields: medians and mean/min/max gaps, percentages, `a/b` ratios, differences, share-of-total (`100*a/b`), counts consistent with the sensitivity cap, and range phrases ("within 7 days", "about 3 percent") mapped to an emitted number; keep rounding <= 2 significant figures or max(0.5% relative, 0.5 absolute); a fabricated figure fixture must still be dropped.
5. Wiring: no change to `doc_reader.py` beyond what 414a already hooks, except that the V2 hook's `analysis_sections` for compare results carry the full fact list.

## Files
- pipeline/src/voice_pipeline/doc_analyze_v2.py (edit)
- pipeline/tests/test_doc_analyze_v2_414b.py (new)
- docs/tickets/414b-compare-join.md (this file: append your Execution Log entry)

## Acceptance Criteria
1. Flag off: nothing changes (existing 414a tests untouched and green).
2. Synthetic fixtures ONLY (>= 5 data rows per table; at least two domains, e.g. two clinics' supply lists and two bakeries' price lists; the file names differ and one pair uses number words): key discovery picks the product/item column and not a numeric column; shared / exclusive counts correct; a<b / b<a / equal counts correct; MEAN and MEDIAN gap match a hand-computed value; anti-join value share correct; the entity-level lookup for a named item reports both sides and "not found" for a one-sided item; sensitivity counts correct and absent without a percentage cue.
3. `analyze()` executes `compare` for a two-source question over the fixtures and returns a verified headline <= 45 words naming BOTH sources; a one-source question returns None; the other classes keep their 414a behaviour.
4. Headline: identical facts from two sheets of one file are merged; with two files in scope each file is represented in the headline (fixture where one file has much larger counts than the other).
5. Faithfulness: medians/percent gaps/ratios/shares/range phrases are accepted; a fabricated figure is dropped; zero-overlap results still abstain.
6. No dataset names in the module (the lint test of 414a still passes) and no network.
7. You do NOT run any python, pytest or ruff command. Write code and tests, re-read them against 1-6, then STOP. The orchestrator runs the suites, the paired gate (0 right->wrong on golden/sealed/probe, decoys refused, `eval/me3_general` 0 answered) and the real-file Qwen measurements, and sends FIX REQUESTS. Ruff-clean by construction (line length 100, sorted imports, no unused names, `from __future__ import annotations`).

## Non-Goals
- No LLM call, no web, no graph/org/prerequisite analysis (414c), no conflict/anomaly scan or DOCX tables (414d), no notices (414f), no scorer change (414g), no `doc_reader.py`/`doc_loop.py`/`ci_gate.py` edits, no tuning on the sealed/final sets, no commits.
