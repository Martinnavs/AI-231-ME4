# Ticket 403: count/comparison questions must reach the loop; truncated windows must not answer counts

## Problem (neon critique 2026-12-04, confirmed by running `parse_intent`)
`pipeline/src/voice_pipeline/intent_parser.py` labels these `single_fact`, so `doc_loop.loop_eligible()` (kinds multi_file/comparison/multi_hop/computed/aggregate only) never runs the loop: "How many <things> are flagged for reorder", "How many <things> are in <region>", "How many items are completely out of stock", "How many different products does <store> carry", "Which store has more money tied up in stock". Only superlatives, mean+range and calculation cues become `aggregate`/`computed`. Separately `DbIndex._windowed_file` hands the reader a 60k-char PARTIAL window of a big spreadsheet that looks complete, and the model counts the rows it can see (confident wrong counts: 1 instead of 3, 10 instead of 9).

## Design (GENERAL rules only: no row-specific strings, no file or store names)
1. Intent: add count and cross-entity comparison cues to the parser: `how many`, `how much ... in total`, `number of`, `count of`, `total number`, `how often`; and two-entity comparatives (`which <noun> has more|less|most|least|larger|cheaper|higher|lower ...`, `is X more|less ... than Y`, `X or Y` with a comparative). Kind = `aggregate` for counts over a set, `comparison` for two-entity comparatives. Questions that name ONE row's attribute ("how many days does X take", "how many units does THIS item have") must stay `single_fact`: guard with an entity check (a count cue whose subject is a plural/set noun and has no row identifier).
2. Truncation guard: `_windowed_file` marks a file `truncated=True` when the window is smaller than the file and prefixes the window with one line `[PARTIAL VIEW: first N of M characters; counts or totals computed from this view are NOT reliable]`. In `doc_reader` (l1b_guard / the reader prompt) a count/total/sum/average question answered only from a truncated view must not return a bare number: it returns a `partial`/`none` status so the cascade (loop, later `sql`) runs. Flag `DOC_TRUNC_GUARD` (default OFF until the paired gate passes; "0" byte-identical).
3. Both changes behind ONE flag each: `DOC_INTENT_COUNTS` (parser) and `DOC_TRUNC_GUARD` (guard); flag off = current behaviour byte-identical (tests).

## Files
- pipeline/src/voice_pipeline/intent_parser.py (edit: the count/comparison cues behind `DOC_INTENT_COUNTS`)
- pipeline/src/voice_pipeline/doc_reader.py (edit: ONLY the truncation guard behind `DOC_TRUNC_GUARD`)
- src/voice_agent/rag/dbindex.py (edit: ONLY `_windowed_file`: truncated flag + partial-view line, behind the same flag)
- pipeline/tests/test_intent_counts_403.py, tests/test_dbindex_trunc_guard_403.py (new)
- docs/tickets/403-count-routing.md (this file: append your Execution Log entry)

## Acceptance Criteria
1. Intent tests (offline): a table of >= 12 count/comparison questions over made-up domains (no me4 names; e.g. "How many tickets are open in the backlog?", "Which warehouse holds more pallets, North or South?") -> `aggregate`/`comparison`; >= 10 single-row/single-fact questions that contain "how many"/"which" ("How many days does the supplier take to deliver?", "Which floor is the library on?", "How many hours is the clinic open on Sunday?") stay `single_fact`; flag off -> every row identical to today.
2. Truncation tests: a page-less file larger than the window returns the partial-view line and `truncated` metadata; a file that fits is unchanged byte for byte; a count question on a truncated view returns non-answer status (`partial`/`none`) while a lookup question on the same view still answers.
3. `doc_loop.loop_eligible` result for the new kinds is True (test), and the existing loop tests still pass.
4. You do NOT run any test, lint or python command; ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`). The orchestrator runs pytest/ruff and the paired gate (0 right->wrong on the golden full tier, decoys 0) and sends a FIX REQUEST.

## Non-Goals
- No SQL tool (ticket 390b), no catalog picker (392), no change to the answer prompts, no new dependency, no web routing, no tuning on `eval/me4zip_sealed*`. No commits.

## Execution Log
- 2026-12-04: Implemented count/comparison intent routing behind `DOC_INTENT_COUNTS` (default OFF) in `pipeline/src/voice_pipeline/intent_parser.py`, truncation metadata + `[PARTIAL VIEW: ...]` prefix inside `DbIndex._windowed_file` behind `DOC_TRUNC_GUARD` (default OFF) in `src/voice_agent/rag/dbindex.py`, and the truncation guard (`truncated_partial_view` veto on count/total/sum/average queries over truncated views) in `pipeline/src/voice_pipeline/doc_reader.py`. Added offline test suites `pipeline/tests/test_intent_counts_403.py` (18 count/comparison cases, 12 single-fact cases + temporal-unit guard, flag-off identity, `doc_loop.loop_eligible`, and `doc_reader` truncation guard checks) and `tests/test_dbindex_trunc_guard_403.py` (page-less truncated window metadata/prefix, small-file byte-identity, flag-off identity, and `read_documents` integration). Verified line lengths <= 100 and diff scope via read-only `git diff` / `grep`; per Acceptance Criterion 4, did not run python, pytest, or ruff (left for the orchestrator).
