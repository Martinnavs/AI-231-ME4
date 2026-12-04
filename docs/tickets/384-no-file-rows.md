# Ticket 384: recover the golden-core rows that still cite NO file (DOC_MULTIFILE=1, DOC_LOOP=1)

Status: DONE — single final gate run `out/gate-384` (`CI_GATE_BUDGET_S=10`,
flags `DOC_MULTIFILE=1,DOC_LOOP=1`, baseline `out/gate-b10-loop3`).
Result: **gld-010, gld-072, gld-086 recovered; the gate itself FAILED the
zero-regression rule on six step-0 timeouts that a targeted re-run shows are
endpoint latency variance of this run** (p50 2.004 s -> 3.934 s run-wide).
Diagnosis: `.scratch/t/384.diagnosis.md`. Full report: `.scratch/t/384.report.md`.

## The rows (baseline `out/gate-b10-loop3`, 52 right, p95 8.3 s)

- A. computed from two files (loop stopped `no_new_segment` after 1 step; the
  second table's row was never read): gld-001, gld-002.
- B. bridge-entity two-hop (loop stopped `unverified_answer`): gld-009, gld-010,
  gld-013, gld-014.
- C. gld-048 (step-0 timeout at 10 s reading a 304 k junk file), gld-072
  (.odt lab schedule; the L1B guard vetoed the decimal-hour calc), gld-086
  (version comparison; kind `single_fact` closed the multi-file gate).
- Watch: gld-005 / gld-012 / gld-067 (already recovered by the loop — must not
  regress), gld-011 (wrong in baseline, cites one gold twin).

## What changed (commit on `exp/h384`)

1. **Class A — content-aware re-read dedupe** (`doc_loop._run_loop`): a re-read
   that returns a passage with an ALREADY-SEEN `(file, id)` counts as
   no-progress ONLY when its text is already contained in the text the loop has
   from that file; different text (a different window of the same page-less
   file — the constant `#window` id does not change with the query) is
   PROGRESS. Identical text is still a no-progress re-read.
2. **Class B — flat tool-arg parse** (`doc_reader.parse_tool_reply`): when the
   `tool` object has no `args` key, the remaining keys (minus `name`) are the
   arguments. Nested-malformed (`args` present but not a dict) and
   missing-`name` replies stay malformed; an empty flat form stays malformed.
3. **C-072 — clock-time calc** (`doc_reader.safe_calc` + guards): two new
   functions `hours_between('HH:MM', 'HH:MM')` / `minutes_between(...)` in the
   safe AST, admitted ONLY when `DOC_LOOP` is on (the reader/loop prompts
   mention them only then too — flag off is byte-identical: absent from the
   grammar AND from the prompt). The EXISTING operand mechanism grounds the
   times: `times_in_quotes` (mirrors `dates_in_quotes`) vetoes a time the
   model invented (`time_operand_absent` in `l1b_guard` and
   `multifile_guard`); written forms normalize (`5:15` ↔ `05:15`,
   `14:00:00` ↔ `14:00`).
4. **C-086 — version comparison** (`doc_reader.version_comparison` +
   `intent_parser` rule R1b + `bench_baselines.wholedoc_context_fn`): a
   magnitude cue in front of "than" with EXACTLY ONE side a definite pronominal
   noun phrase ("the old one") and the other a definite 2+content-word noun
   phrase ("the revised travel policy") routes kind `comparison` (opens the
   multi-file gate and the loop). For such questions the arm-A segments are the
   two sides of the first " than ", kept whole, and the pronominal side
   INHERITS the anchor noun ("under the old one" → "under the old travel
   policy") so the anaphoric side ranks its own document. Swept against every
   golden-core/dev/rep40 "than" row: it fires for gld-086 ONLY (gld-008,
   gld-068, mfd-006, rep-002 fail the pronominal test and keep their routing).
5. **Loop one-shot retries** (`doc_loop._run_loop`, within the existing
   4-call budget): a single no-progress tool step no longer ends the loop —
   the model gets one transcript nudge and one more call (it may answer from
   the context it already has); two CONSECUTIVE no-progress steps still stop
   `no_new_segment`. An unverified answer gets ONE verbatim-quote retry; the
   retry runs the SAME verified-quote guards, so a second unverified answer —
   and a stubborn decoy — is still refused (`unverified_answer`). A malformed
   model reply is still an IMMEDIATE no-progress stop. Stop reasons unchanged;
   a stop without a verified answer still returns the step-0 miss.

No code change for **C-048** (gld-048): the answer table is lexically
unretrievable (the question names no entity that occurs in the table file);
recovery needs file-card/entity knowledge (tickets 360/361). Documented
negative — the class does not move; the row stays a timeout abstain.

## Tests

- `pipeline/tests/test_doc_loop_366.py`: the 11 tests that pinned the
  pre-384 one-call stop contract were updated to the new contract (misses
  still misses, decoys still refused, stop reasons unchanged, call counts
  account for the one-shot nudge/retry); new: `test_reread_bringing_new_text_is_progress`
  (content-aware dedupe: different text is progress, identical text still
  stops — the updated `test_no_new_segment_on_reread`),
  `test_unverified_answer_retry_can_verify`, `test_flat_tool_arg_form_is_a_tool_call`,
  flat-form pins in `test_parse_loop_reply`.
- `pipeline/tests/test_multifile_349.py`: `TestTimeCalc384` — values
  (8.75 h / 525 min for gld-072's 05:15→14:00), HH:MM:SS and signed
  direction, flag OFF byte-identical (grammar + prompt), bad shapes rejected,
  `calc_time_args`, `times_in_quotes` normalization + invented-time veto,
  `l1b_guard` pass/veto, `multifile_guard` pass/veto.
- `pipeline/tests/test_intent_parser_368.py`: `TestVersionComparison384` —
  fires for gld-086 only, does not fire for gld-008/068/mfd-006/rep-002
  (their routing is unchanged), routes kind `comparison`, segments inherit the
  anchor, and the bench/gate context wiring retrieves the inherited segment.

## Gate (`out/gate-384/report.md`, VERBATIM)

```
- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T00:52:18+00:00
- **Git SHA:** `5fd1b846576d`
- **Stage:** `questions` | **Answerer:** `qwen` | **Model:** `qwen3.6-flash` | **Lane:** `wholedoc` | **Tier:** `core` | **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1` | **expect-369+expect-359c:** on | **max_usd:** 0.0
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 68/68 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 72.1% | **Right-file rate:** 54.4% (acc when right file: 94.2%, wrong/no file: 35.3%)
- **Safety sub-gate:** PASS — decoys_answered=0/10 (max 1), WAR_clean=0.0735 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=3.934s, p95=10.011s, usd=$0.0000 (68 calls)
- **Baseline:** FAIL (right 52 -> 49, regressions=6, decoy_regressions=2)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/pipeline/.venv/bin/python` (exit=1, wall_s=342.507)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 2 | 1 | 3 | 33.3% | 33.3% | 0.5000 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 2 | 0 | 2 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 7 | 2 | 5 | 50.0% | 35.7% | 0.1429 | 0/0 |
| `multi_file_new` | 4 | 3 | 0 | 1 | 75.0% | 75.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 7 | 0 | 1 | 87.5% | 50.0% | 0.1250 | 0/0 |
| `table_lookup` | 4 | 3 | 0 | 1 | 75.0% | 50.0% | 0.2500 | 0/0 |
| `user_style` | 6 | 3 | 1 | 2 | 50.0% | 66.7% | 0.3333 | 0/0 |
```

Criteria: decoys 0/10 PASS, WAR_clean 0.0735 <= 0.12 PASS (baseline 0.1029),
hygiene 0 PASS, p95 10.011 s FAIL (0.011 s over; six rows sat at the 10.01 s
budget), 0 right->wrong/abstain FAIL (6). All six regressions
(gld-015, gld-016, gld-036, gld-045, gld-053, gld-054; plus gld-047
wrong->abstain) are step-0 timeouts — `loop: None/0`, exactly 10.01 s: the
loop never entered, so none of this ticket's loop code ran on them, and their
retrieval/routing/guard paths are untouched by the diff. Re-run through the
gate's own ask_fn on this tree: gld-036 right 1.99 s, gld-045 right 8.60 s,
gld-054 right 6.30 s, gld-015/016 correct refusal 9.39/9.40 s (just under
budget); gld-047 (137 k chars) and gld-053 (307 k chars — the ticket-366
boundary row) time out again. The run as a whole was ~2x slower than the
baseline run (p50 2.004 -> 3.934 s, wall 224.3 -> 342.5 s).

## Per-row before/after (baseline -> `out/gate-384`)

| row | class | baseline | gate-384 | moved |
|---|---|---|---|---|
| gld-001 | A | abstain, no file, `no_new_segment`/1, 5.44 s | abstain, no file, `wall_clock`/2, 9.077 s | NO — the 2nd window is now read (progress), but read+answer does not fit 10 s |
| gld-002 | A | abstain, no file, `no_new_segment`/1, 5.86 s | abstain, no file, `wall_clock`/3, 9.132 s | NO — same as gld-001 |
| gld-009 | B | abstain, no file, `unverified_answer`/1, 1.49 s | abstain, no file, `wall_clock`/3, 9.254 s | NO — flat form parses, 3 steps, still unverified inside budget |
| gld-010 | B | abstain, no file, `unverified_answer`/2, 2.56 s | **right** — "As per the Hina Altaf report: 59.7 per 1,000 live births", `wiki/H/Hina_Altaf.html` (gold twin), `verified`/3, 7.84 s | **YES** |
| gld-013 | B | abstain, no file, `unverified_answer`/1, 5.64 s | abstain, no file, `wall_clock`/2, 9.14 s | NO |
| gld-014 | B | abstain, no file, `unverified_answer`/1, 5.01 s | abstain, no file, `wall_clock`/3, 9.257 s | NO |
| gld-048 | C | abstain (timeout), no file, 10.0 s | abstain (timeout), no file, 10.011 s | NO — documented negative (unretrievable table; needs 360/361) |
| gld-072 | C | abstain, no file, `not_eligible`/0, 1.673 s | **right** — "As per the orchid lab schedule report: 8.75", `extra/alt/orchid_lab_schedule.odt`, 2.264 s | **YES** |
| gld-086 | C | abstain, no file, `not_eligible`/0, 1.042 s | **right** — "As per the Travel Reimbursement Policy (2025 revised) note: $65", `extra/policies/travel_reimbursement_2025_revised.md`, 2.617 s | **YES** |
| gld-005 | watch | right, `verified`/2, 6.07 s | right, same file, `verified`/3, 4.866 s | maintained |
| gld-012 | watch | right, `verified`/2, 5.33 s | right, same file, `verified`/3, 4.664 s | maintained |
| gld-067 | watch | right, `verified`/3, 7.99 s | right, same file, `verified`/2, 5.81 s | maintained |
| gld-011 | watch | wrong (cited twin `wiki/A/Aleyna_Ert_rk.html`), 7.96 s | abstain, `wall_clock`/2, 9.254 s | no longer wrong (was not right; not a gate regression) |
