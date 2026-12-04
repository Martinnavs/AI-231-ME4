# Ticket 414b-r2: natural spoken phrasing, short labels and relevance-ranked sections for DOC_ANALYZE_V2

Follow-up to `docs/tickets/414b-compare-join.md` (merged, flag `DOC_ANALYZE_V2` default OFF). Measured on Qwen: the 414b figures are CORRECT (sh-001 names both stores' reorder counts; hrd-001 reports 1,116 shared products, 439 exclusive to one store, cheaper-on counts 581 / 535, median gap) but the SPOKEN text is poor for a voice agent and the sections are noisy.

## Problems (read the traced rows `docs/research/hard-measure-413/` for the earlier shape; the 414b run output lives in the orchestrator's `out/v6-hrd` and `out/v6-hard`, quoted here)
1. The compare headline says `Unit Price (PHP): a<b 535, b<a 581, equal 0; mean gap 0.93%, median 3.49% (min -10.69%, max 13.62%)`: a/b notation and no entity names; the long file labels (`7-11_Store_Inventory_v2_no_circular_refs / Inventory vs Mighty_Mart_Inventory / Inventory`) repeat 3 times.
2. The sections contain a dozen `Largest <column> gaps` facts for columns nobody asked about (shelf cap, stockroom qty, units/day ...).
3. The compare headline omits each source's basic size (row counts) that a human would give first.

## Design (generic; no dataset names; no model call)
1. DISPLAY NAMES: a function `display_name(file_stem, sheet)` that turns a file stem into a speakable name: drop extensions, version suffixes (`_v2`, `v3`, dates), the words `inventory`, `workbook`, `sheet`, `export`, `data`, `final`, `no circular refs` style noise when something distinctive remains, replace `_`/`-` by spaces, restore digit-hyphen pairs (`7 11` -> `7-11`), title-case; when the sheet name differs from the file's own words and is distinctive keep it ("<name>, <sheet>"), when a sheet is a generic `Inventory`/`Sheet1`/`Data` drop it. If the question contains a spoken form that normalises (via `_norm_name`) to the same tokens as a display name, USE THE QUESTION'S WORDING (a user who said `7-Eleven` hears `7-Eleven`). Two sources whose display names collide get a disambiguating suffix (the sheet or `(1)` / `(2)`). Use display names in the HEADLINE and in section bullets; keep the full labels in `sources` and in a `sections` prefix only when needed to disambiguate.
2. NATURAL COMPARE PHRASING for the join facts (headline + bullets): `<A> is cheaper on <n> of the <shared> products both carry, <B> on <m>; the typical gap is about <median>%.` (state which side is cheaper using the display names, not a/b; equal count only if > 0; median in preference to mean); anti-join as `<A> carries <n> products <B> does not`; size line first for compare headlines: `<A> lists <rows_a> items, <B> <rows_b>.` when both row counts exist; value totals as `<A> holds about <x> in stock value against <B>'s <y>` when a value role exists.
3. RELEVANCE-RANKED GAP FACTS: the `Largest <column> gaps` facts are emitted only for columns whose role is price, cost, value, or quantity-on-hand AND whose header shares a content stem with the question, and at most the top 3 columns by (overlap, magnitude) overall; every other column's gap fact is dropped (not listed in sections either).
4. The faithfulness gate must still accept the new wording: numbers in the new sentences are the same numbers; `verify` continues to trace them; entity names in the new display form must be accepted as entities (map display name <-> label in the trace pool).

## Files
- pipeline/src/voice_pipeline/doc_analyze_v2.py (edit)
- pipeline/tests/test_doc_analyze_v2_414b_r2.py (new)
- docs/tickets/414b-r2-readability.md (this file: append your Execution Log entry)

## Acceptance Criteria
1. Flag off: nothing changes; the existing 414a/414b tests stay green (update ONLY tests whose expected strings contain the old `a<b`/long-label wording, and say which in the Execution Log).
2. `display_name` tests (synthetic names): `north_clinic_stock_v2.csv` + `Inventory` -> `North Clinic`; `7_11_depot_stock_2026-11.csv` -> `7-11 Depot`; question wording `Seven-Eleven depot` wins; two colliding names get distinct suffixes; a distinctive sheet name is kept.
3. Compare phrasing test: for the 414b fixtures the headline contains both display names, `cheaper on N of the M products both carry`, the median percentage, and NO `a<b` / `b<a`; the size line comes first when row counts exist; <= 45 words; every number traces.
4. Ranking test: a fixture with price, cost, quantity and 4 unrelated numeric columns (shelf cap, units/day, ...) emits gap facts only for price/cost/quantity columns that overlap the question, max 3; a question without any overlap emits gap facts for price/value roles only.
5. The faithfulness gate accepts the new sentences and still drops a fabricated figure and an untraceable entity (fixtures).
6. No dataset names in the module (the existing lint test); no network; no model call.
7. You do NOT run any python, pytest or ruff command. Write code and tests, re-read against 1-6, STOP. The orchestrator runs the suites and the Qwen measurements. Ruff-clean by construction (line length 100, sorted imports, no unused names, `from __future__ import annotations`).

## Non-Goals
- No new primitives (graph = 414c, conflict/anomaly + DOCX = 414d), no LLM synthesis, no web, no `doc_reader.py`/`doc_loop.py`/`ci_gate.py` edits, no commits.
