# Ticket 461: RECAP — evidence key lines must carry VALUES, and the partial must speak them

## Problem (verified 2026-12-05, hard mode + `DOC_HARD_RECAP`)

When the loop hits the step/budget bound with a contract still `open`, the code speaks the
honest partial built by `recap.partial_answer`. For a single-row / aggregate result the
salient recorded evidence line is **`row_count: N`** — the *shape* of the result, not its
*value*. So a correct scalar answer is spoken as:

```
hrd-006  ("How many SKUs does the 7-Eleven Categories sheet show for Beverages?")
   spoken: "Here is what your files show: row_count: 1. I could not confirm: C1 ..."
hrd-009  -> "row_count: 14"      hrd-011 -> "row_count: 1"      hrd-014 -> "row_count: 2"
```

The value was computed and lived in the tool result; the recorded "key line" dropped it.
Two coupled problems: (a) the evidence text a `sql`/`export` call records is not
value-bearing for aggregate/single-row results; (b) `partial_answer` renders whatever the
key lines are, so it renders structure.

## Fix

**(a) Value-bearing evidence.** When the loop records a tool result as `Evidence`, record
the result's **own rendered value(s)** — the returned row(s) / the aggregate scalar — as a
key line, not only a count. For an aggregate, the recorded line should be the value itself
(e.g. the `sku_count` scalar with its column name); for a small result set, the rows
(capped); `row_count: N` may remain but must never be the only line for a ≤-few-row result.

**(b) `partial_answer` speaks values.** In `recap.partial_answer`, when a contract has
recorded evidence, speak the **values** found in that evidence (the existing "Here is what I
found: C1 (...): <numbers>" branch already does this); the "row_count: N" fallback must only
fire when the evidence genuinely carries no value (a truly empty/zero result), never for a
result that had values. Do not emit `row_count:` as a spoken fact at all.

## Files
- `pipeline/src/voice_pipeline/doc_loop.py` (evidence recording for `sql`/`export` results — the key lines)
- `pipeline/src/voice_pipeline/recap.py` (`partial_answer`)
- `pipeline/tests/test_recap_461.py` (new)
- `docs/tickets/461-recap-value-bearing-evidence.md` (this file: Execution Log)

## Acceptance Criteria
1. A `sql` result with one aggregate row records its **value** as the evidence key line
   (assert the value appears in `Evidence.text`).
2. `partial_answer` for a contract with value-bearing evidence speaks the value and contains
   **no** `row_count:` string.
3. `partial_answer` still names what was NOT found and why; it contains no number absent from
   evidence (unchanged safety).
4. `hrd-006` (and `hrd-009/011/014`) re-run under hard mode: the spoken answer contains the
   computed value, not `row_count: N`.
5. Flag off / normal turn: byte-identical.
6. Ruff-clean by construction; the implementer runs NO python/pytest/ruff.

## Non-Goals
No change to the confirmation rule (ticket 460); no RECAP schema change; no provider change.

## Execution Log
(pending)
