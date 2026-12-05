# Ticket 460: RECAP — confirm a contract by CODE, without requiring the model to cite call numbers

## Problem (verified 2026-12-05, DeepSeek v4.1 flash, hard mode + `DOC_HARD_RECAP`)

The RECAP's confirmation rule is *"the model marks a contract `met` by naming the call
number in its answer step; the code confirms by locating the quote/numbers in that call's
stored output"* (see ticket 420, enforcement rule 2). In practice the model answers
correctly but **does not cite the call number**, so `Contract.calls == []`, `confirm()`
cannot fire, the contract stays `open`, the answer is rejected (`rejected_answers` grows)
and the loop ends at `step_budget`.

Observed trace, `hrd-006` ("How many SKUs does the 7-Eleven Categories sheet show for
Beverages?"), a *one-row aggregate* question:

```
sql_queries: ["SELECT category, sku_count FROM t_...__categories WHERE category = 'Beverages'"]   # CORRECT, executed
contract C1: status="open", calls=[], evidence_kind=""
rejected_answers = 2
stop_reason = "step_budget"
spoken: "Here is what your files show: row_count: 1. I could not confirm: C1 (...): no result confirms it yet."
```

Same signature on `hrd-009` (row_count 14), `hrd-011` (row_count 1, two contracts),
`hrd-014` (row_count 2). Net effect: hard mode converts **correct, computed** answers into
structured abstentions and measures strictly *worse* than hard mode off (`hrd-011` 3/3→1/3,
`hrd-009` 2/4→1/4, `hrd-014` 3/7→0/7, `hrd-006`/`hrd-012` right→wrong).

## Fix

Mark a contract `met` **by code** when the values the answer uses all occur in a recorded
evidence line **that the contract's proof points at** — never requiring the model to cite a
call number. Concretely, in the pre-answer check (`doc_loop`, `recap_mod.confirm`):

- build the candidate evidence set for a contract from its `proof` (the tool results that
  could satisfy it — `sql`/`export`/`search_files`/file results are all typed today), not
  from the answer's `[n]` citations;
- a contract is `met` when **every number/entity the answer states** (same normalisation as
  the verified-quote guard: `1,116` == `1116`) appears in that candidate set;
- keep the existing safety: a final answer carrying a number or entity in **no** confirmed
  evidence is still refused (loop continues), so nothing is loosened against fabrication;
- the model MAY still cite call numbers (belt-and-braces) but it is no longer required.

The `DOC_RECAP_RELAX` prototype (sf1) implemented a version of this ("record result values;
accept an answer whose numbers are all in recorded evidence; don't fail an open-but-covered
contract") but measured **no gain** on the sealed hard set because those rows take the
analysis path and never reach the RECAP. Land it against the **formula rows** (`hrd-006`,
`hrd-009`, `hrd-011`, `hrd-014`) where the RECAP does engage — that is the narrow, testable
target.

## Files
- `pipeline/src/voice_pipeline/recap.py` (`confirm`, `apply_answer_claims` — the confirmation rule)
- `pipeline/src/voice_pipeline/doc_loop.py` (candidate-evidence selection from `proof`; the pre-answer check)
- `pipeline/tests/test_recap_460.py` (new)
- `docs/tickets/460-recap-confirm-without-citation.md` (this file: Execution Log)

## Acceptance Criteria
1. A fake model that runs the correct `sql` and then answers **without citing any call
   number** has its contract marked `met` and the answer accepted.
2. A fake model that states a number present in **no** recorded evidence line is still
   refused (loop continues) — the anti-fabrication guard is intact.
3. The four formula rows above, re-run under hard mode on the me4 hard set, no longer end in
   `status="open", calls=[], step_budget`; their spoken answer contains the value.
4. Flag off / normal turn: byte-identical (tool list, prompts, schema, traces).
5. Ruff-clean by construction; the implementer runs NO python/pytest/ruff (orchestrator does).

## Non-Goals
No change to the RECAP schema, caps, or rendering; no change to the analysis path (that is
ticket 462); no new model or provider.

## Execution Log
(pending)
