# Ticket 277: answer computed and multi-fact questions (plan -> fetch each line item -> compute), flag-gated

Branch: exp/mmld-answering (from exp/sufficiency `c4a57c7`+; worktree ~/AI-231-ME4-w250). Post-deploy work, the frozen
release is untouched. New behaviour is behind `DOC_COMPUTE_PLAN` (module constant, default **False**), so production is
unchanged until the owner decides. Free: Qwen only, NO Gemini/web. Dev split only. Commit explicit paths only.
Env trap: run tests as `cd pipeline && uv run pytest ...` from THIS worktree only; do not run uv from any other worktree.

## Why (measured, docs/POTENTIAL-IMPROVEMENTS-PARKED.md "Correction ..." and out/mmlongdoc/extraction-dev.md)
Of the 55 in-scope dev rows not hand-rated "not self-contained", the largest block the lane cannot answer is
**computed or multi-fact questions**: 21 rows whose gold value is not printed (financial ratios, percent change,
difference, "how many"), mostly 10-K questions (Nike quick ratio / cash ratio / turnover, Costco debt/EBITDA, Amazon
debt/EBITDA, Netflix ratios). Structural limits in `ask_documents.py`: the reply allows at most 3 quotes (`REPLY_SCHEMA`,
`maxItems: 3`), `calc` operands must appear in those quotes (`:937-960`), `file_context` returns 4 chunks per big
file (`dbindex.py per_big=4`) and the retrieval query is the question text, which never contains the line-item names
("Cash and cash equivalents", "Total current liabilities"). A two-statement ratio needs 4-6 numbers from 2-3 pages.
The fallback pass (one search string) rescued 1 of 44 rows. Also in the 55: ~7 `check_failed` (gold in the passages),
~5 true retrieval misses; those are tickets after this one.

## Design (small, bounded, only on a trigger)
Trigger (all three): `DOC_COMPUTE_PLAN` is True; the first pass ended `none` or `check_failed`, or the question matches the
computation cue list below; a first-pass file is known (the best retrieved file; use the file of the top passage).
Cue list (case-insensitive word match, put it in a module constant): ratio, percentage, percent, %, change, growth, grew,
increase, decrease, difference, average, mean, total, sum, combined, how many more, how much more, per, turnover, margin,
return on, yield, rate, compare, cycle, days, EBITDA.
1. PLAN call (new `PLAN_SYSTEM`, schema `PLAN_SCHEMA`): input question + the file name + the first-pass passage headings;
   output `{items: [{label: str, search: str}] (1-6), formula: str|null, period: str|null}`: the line items needed and
   the words that would find each in the document (the document's own wording, e.g. "Total current liabilities").
2. FETCH: for each item call `context(item.search)`; keep only passages whose `source` is the chosen file; keep at most
   2 passages per item, at most 12 distinct passages in all, de-duplicated by passage id, in the original page order.
3. COMPUTE call (the existing `SYSTEM` prompt plus one added paragraph about line items, `COMPUTE_SCHEMA` = `REPLY_SCHEMA`
   with `quotes.maxItems` 6): the same reply shape. Reuse the existing verification unchanged
   (`_verify`-style path: quotes verbatim in passages, `calc` via `_eval_calc`, operands present in the quotes, names/numbers
   check, `key_absent`, `file_has`). Do NOT loosen any check in this ticket.
4. Budget: at most 2 extra model calls (plan, compute) and the existing wall-clock budget; if the budget is exhausted return
   the first-pass result unchanged. Record `compute_plan: true`, `plan_items` and the extra calls on `DocResult`
   (add fields with defaults; keep every existing field and constructor call valid).
5. If the compute pass ends `none`/`check_failed`, the result is the first-pass result (never worse than today).

## Files you may edit
`pipeline/src/voice_pipeline/ask_documents.py` (constants, schemas, the plan/fetch/compute function, wiring into the
verdict flow behind the flag), `scripts/bench_mmlongdoc.py` (flag `--compute-plan` sets the module constant for the run and
records it in each run row), `pipeline/tests/test_compute_plan_277.py` (new), `tests/test_bench_mmlongdoc.py`
(only if a bench test needs the new flag), `docs/MMLONGDOC-BENCH.md` (one paragraph).
Not allowed: `agent_server.py`, `sufficiency.py`, `dbindex.py`, `fts5.py`, readers, ingest, any threshold or check.

## Tests (offline, fake requests)
- flag False: `ask_documents` behaviour and call counts identical to today (spy: no plan call).
- flag True + a fake lane whose first pass is `none`, plan returns 4 items, `context` returns a passage per item, compute
  returns a `calc` over 4 operands from 4 quotes -> `accepted`, `calc_val` correct, `compute_plan` recorded.
- compute pass `none` or a quote not verbatim or an operand not in a quote -> first-pass result returned unchanged.
- cue list triggers (ratio / percent change) and does not trigger on "who", "when", "what is the title".
- budget exhausted before plan/compute -> first-pass result, no exception.
- items capped at 6, passages capped at 12, only the chosen file's passages are used.
`ruff check` and `ruff format --check` clean on touched files; run `pipeline/tests/test_compute_plan_277.py`, the
existing ask_documents tests (`pipeline/tests/test_ask_documents*.py`) and `tests/test_bench_mmlongdoc.py` only.

## Measurement (the real test; Qwen answerer + extractor, free)
`cd pipeline && uv run python ../scripts/bench_mmlongdoc.py run --split dev --tag dev-compute --lane-mode faithful
--compute-plan` then `score --tag dev-compute`. Compare with tag `dev-faithful` (14 correct of 82 in-scope, 24/24
unanswerable, F1 0.2611) on the same 109 rows:
- in-scope accuracy, F1, accepted/none/check_failed, extra calls and seconds per question (all rows, and rows where the
  trigger fired), how many rows the trigger fired on;
- the paired change: rows that went wrong->right and right->wrong (list ids, question, gold, answer);
- unanswerable accuracy (a wrong accepted answer on an unanswerable row is a regression: report each);
- for the 21 computed rows (extraction-dev.jsonl class ABSENT-BOTH, not hand-rated not-self-contained): how many became
  accepted, and how many of those correct.
Do not tune the prompts to the dev rows by reading gold: write the prompts from the design above, run once, report; one
revision is allowed only for a defect that affects every row (a crash, a parse error) and must be reported.

## Final message
The paired table, the trigger count, latency cost, the list of changed rows, the unanswerable result, the 21-row result,
and any behaviour you could not make work. No claims of improvement beyond the numbers.
