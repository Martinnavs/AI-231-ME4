# Ticket 435: an empty or zero query result is evidence (a correct "none"/"0" must not end as `unverified_answer`)

Found on the generic hard set (DeepSeek baseline, `out/gh-ds1`): gh-011 "What is the value of stock expiring between 2027-01-04 and 2027-01-18?" (correct answer: none, 0) and gh-013 "Which loan record has a return date earlier than its loan date?" ended `stop_reason: unverified_answer` and abstained: the SQL result was empty or a zero aggregate, the model answered "none / 0", and the loop's verified-quote/number guards want a quote or a number from the tool output. Builds on 420/433 (this branch `exp/h420`: `recap.py`, `recon.py`, `doc_loop.py`). Read `docs/TOMBSTONES.md`, `pipeline/src/voice_pipeline/doc_loop.py` (`cascade`, the verified-quote guard, `_adopt_sql_result_quote`, `_numbers_in`, the `sql` tool result text, the RECAP evidence recording from 420/433) and `pipeline/src/voice_pipeline/recap.py`.

## Design (generic; applies to every loop turn when the flag `DOC_ZERO_EVIDENCE` is on (default OFF; off = byte-identical); in RECAP mode it is also on when `DOC_HARD_RECAP` is on)
1. The loop records, for every successful read-only `sql`/`export` call, a structured fact `EmptyResult` when the result has `row_count == 0`, or is an aggregate whose every numeric output is 0/NULL (e.g. `COUNT(*)=0`, `SUM(...)=NULL`), together with the query text, the tables it read and the WHERE predicates (the validated query is available: reuse the sql validator's tokens; no new SQL parser).
2. A final answer that is a NEGATIVE/ZERO claim ("none", "no records", "0", "zero", "nothing", "no X in that window", "no lot expires", "there are no ...") is VERIFIED (accepted instead of `unverified_answer`) when ALL hold: an `EmptyResult` exists; its query reads at least one table that the question is grounded in (file/table name or a column the question names); the answer does not state a positive number or entity that is absent from the evidence; the answer says what was checked in one clause (the code appends it when missing: `I checked <table> for <predicate summary> and found none.`, using column and table names, never row data).
3. Guard against false negatives: if the question names an entity/spec that `recon`/`_unresolved_named_entity`-style checks say is NOT FOUND in the data, a zero result is NOT accepted as an answer about that entity (the answer must say the entity is not in the files, which the existing abstain/decoy path handles); if the query's WHERE uses a literal that appears in no column's values (a misspelled or absent filter value) the zero result is flagged `suspect_filter` and the loop must first run ONE diagnostic query (distinct values of that column, LIMIT 20) before accepting the zero answer; if the diagnostic shows a close value, the model is told and must re-query.
4. In RECAP mode the `EmptyResult` is recorded as evidence for the contract it covers (a contract becomes `met` with `evidence: empty result`), and the partial/abstain gate counts it as a real attempt.
5. Trace: `zero_evidence` {empty_results: n, accepted_negative: n, suspect_filters: n, diagnostics: n} (additive keys, only when on); copy into the gate row via the same plumbing as `recap`.

## Files
- pipeline/src/voice_pipeline/doc_loop.py (edit), pipeline/src/voice_pipeline/recap.py (edit: record the evidence kind), scripts/ci_gate.py (trace key only)
- pipeline/tests/test_doc_loop_zero_evidence_435.py (new)
- docs/tickets/435-zero-result-evidence.md (append Execution Log)

## Acceptance Criteria
1. Fake-model loop, small sheet tables built with openpyxl or sqlite in tmp_path from two unrelated domains: (a) `SELECT SUM(value) ... WHERE expiry BETWEEN <empty window>` returning NULL/0 and the model answering "No stock expires in that window" -> accepted (`verified`), the appended checked-clause present, no positive numbers; (b) a `row_count = 0` listing query and "none" -> accepted; (c) the model answers "none" with NO empty-result evidence (it never queried) -> still not accepted; (d) a zero result from a filter literal that exists nowhere (typo) -> one diagnostic query is forced, then the corrected query's answer is used; (e) an answer that adds a number absent from the evidence -> rejected; (f) a question about an entity the data does not hold -> the zero result is not accepted as "none".
2. Flag off: loop prompts, tools, schema and traces byte-identical (tests); existing 417/419/420/433 and doc_loop suites untouched and green.
3. With `DOC_HARD_RECAP=1` the contract is `met` with evidence kind `empty` (test).
4. Ruff-clean (line length 100, sorted imports, `from __future__ import annotations`).

## Non-Goals
No new SQL parser, no model calls beyond the loop's own steps, no change to default (non-flag) behaviour, no commits by the implementer.

## Execution Log
