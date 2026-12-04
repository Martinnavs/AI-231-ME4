# Ticket 385 — v2 file cards on the golden corpus, and the full Qwen eval (2026-12-04)

## Cards v2 (neon 381's top idea): negative on the golden core
`scripts/gen_file_cards.py --db out/golden-corpus-cards/corpus.db --store-db` (Qwen relay, free): 400 of 400 files carded,
513k tokens in, 107k out, stored in `file_cards_v2` (cache `out/cards/golden-corpus-cards-corpus.jsonl`). Golden core at a 10 s
budget vs the merged loop stack (`out/gate-b10-final`, 56 right):

| Flags (all with `DOC_MULTIFILE=1,DOC_LOOP=1`) | right | right-file (twins) | regressions |
|---|---|---|---|
| `DOC_CARDS_V2=auto` (`out/gate-cards`) | 55 | 87.9% (unchanged) | 1 (gld-011, loop row at 9.3 s) |
| `DOC_CARDS_V2=auto,DOC_ROUTE_V2=v2` (`out/gate-cardsrv2`) | 54 | 86.2% | 2 (gld-006 timeout, gld-014) |

No no-file row was recovered; the movers are loop rows at the 9 to 10 s boundary (latency noise). Routing v2 alone was also
flat (47 vs 49). Decision: cards v2 and routing v2 stay default off; revisit only on a corpus where routing, not the reader, is
the bottleneck (the real 509-file zip).

## Full Qwen eval (`--stage all --tier all`, 10 s budget, 76 active rows, 17 web rows skipped)
- Parse 406/406, warm re-ingest and interrupted-OCR resume pass; OCR passes all 7 scans (RapidOCR; Tesseract absent).
- Default config (`out/gate-full-off`): accuracy 61.5%, right-file 80.0% (twins), decoys 0/11, WAR_clean 0.0395, p95 8.3 s.
- `DOC_MULTIFILE=1,DOC_LOOP=1` (`out/gate-full-on`, baseline the default run): accuracy 78.5%, right-file 84.6%, right 51 -> 62,
  regressions 0, decoys 0/11, WAR_clean 0.0658, hygiene 0, p50 2.4 s, p95 9.26 s. Gains: gld-003, 005, 006, 007, 010, 012, 014
  (multi-file), 067 (scan), 072 (odt), 085, 086. Weak strata: multi_file_existing 7/14, aggregate 3/6.

## First Gemini run of the full tier (2026-12-04, owner-approved cap $1.10; spent $0.4663, ledger 1.6215)
`out/gate-full-gemini`: `--answerer gemini --tier all --flags DOC_MULTIFILE=1,DOC_LOOP=1`, 10 s budget, failover off, 76 rows.
As scored by the gate at the time: accuracy 64.6%, right-file 78.5% (twins), decoys 0/11, WAR_clean 0.1316 (FAIL, cap 0.12),
p50 2.0 s, p95 6.7 s, 13 rows below the Qwen loop-stack run. Reading the rows:
- 6 of the "wrong" rows were correct spoken answers the scorer could not read: number words ("four turbines" vs gold "Four",
  "seven"), and `entity_match` golds that no scorer branch implemented (gld-059/063/071), plus sentence punctuation. Fixed in
  `ci_gate.py` (commit aae4e71: number words, token-subset for short golds, request error recorded per row); rescoring every
  past run flips only correct answers (0 right->not-right, 0 decoys newly answered). Rescored: Qwen default 63.1%, Qwen loop
  stack 81.5%, Gemini loop stack 72.3% (WAR_clean 0.066).
- Real Gemini-specific gaps: the loop ends `unverified_answer` on gld-005/010/012/014 (Qwen recovers them: Gemini's loop replies
  fail the verified-quote check, cause unknown), 3 rows end `error` (gld-003/081/083; reason not recorded before commit aae4e71),
  aggregate wrongs gld-047/082, multi-file wrongs gld-004/008.
- No Gemini default-config run exists yet, so the paired effect of the loop stack on Gemini is not measured.

## OpenRouter Qwen on the full tier (2026-12-04, owner-approved, cap $0.60; spent $0.264, ledger 1.8969)
`--answerer openrouter --or-model qwen/qwen3.8-27b` (ci_gate commit da0aaf4; reuses `bench_baselines.make_openrouter_doc_request`,
reasoning effort low), loop stack, 10 s budget, `out/gate-full-or`. Gate: accuracy 73.9%, right-file 78.5% (twins), decoys 0/11,
WAR_clean 0.053, p50 3.0 s, p95 10.0 s, 9 rows timed out at the 10 s cap. Rescored (new scorer), 65 answerable rows:

| Answerer (loop stack, 10 s) | right | wrong | abstain | error | timeouts |
|---|---|---|---|---|---|
| Qwen, local relay (`gate-full-on`) | 53 | 3 | 9 | 0 | 3 |
| Qwen, OpenRouter (`gate-full-or`) | 48 | 4 | 13 | 0 | 9 |
| Gemini 3.1 Flash-Lite (`gate-full-gemini`) | 47 | 5 | 10 | 3 | 0 |

The same model behind OpenRouter loses 5 rows to the 10 s cap (timeouts on gld-043, 069, 071; loop `wall_clock` on gld-005, 083):
a hosted call with reasoning takes 3 to 4 s, so a 2 to 3 step loop does not fit. It gains gld-011 and gld-013. So the loop's value
depends on per-call latency of the provider; the local relay flatters it. A production budget decision (6 s today) is needed
before the loop can be judged on Gemini.

## Alignment check: local Qwen vs Gemini (2026-12-04) and the tuning (commit b603777)
Row agreement on the 65 answerable rows (loop stack, 10 s, fixed scorer): 44 both right, 9 only Qwen, 3 only Gemini, 9 neither
(81.5%). Reply tracing (`CI_GATE_TRACE_REPLIES`, `CI_GATE_ROW_IDS` hooks in `ci_gate.py`) showed why Gemini lost rows:
- loop `args` was a bare object schema, so Gemini returned empty tool args -> schema now spells out `query`/`file`/`expr` and
  allows `status: "tool"`; the prompt says the first reply must be a tool call.
- Gemini filled the calc name `expr` for search/read calls -> `parse_tool_reply` maps `expr` to `query` for those tools.
- reasoning tokens ate the output cap on calc questions (reply cut at ~200 chars, gld-083) -> `READER_MAX_OUTPUT_TOKENS_CALC` 6000.
- Gemini request errors on gld-003/081 were intermittent (right on re-run), cause unknown.
8-row Gemini diagnostic (about $0.1): gld-005, 012, 083 recovered across runs; gld-010 and gld-014 still abstain (Gemini answers
"none" instead of searching for the second file; forcing it through the schema did not help and was reverted).
Local Qwen after the tuning (`out/gate-full-on2`): 83.1% accuracy, regressions 0 vs `gate-full-on`, decoys 0/11, WAR_clean 0.053,
p95 9.3 s. Proposed ticket 386: a code-driven bridge hop for `multi_hop` questions (code does the second search; the model
only extracts the bridge entity), since Gemini does not reliably choose to call tools. A full Gemini re-run (about $0.47) on the
tuned code needs owner approval.

## Budget curve, local Qwen, loop stack + bridge hop, full tier (2026-12-04; rescored, 65 answerable rows)
| budget | right | wrong | abstain | multi-file /18 | timeouts | p50 | p95 | decoys answered | WAR_clean |
|---|---|---|---|---|---|---|---|---|---|
| 6 s (`gate-b6`) | 44 | 2 | 19 | 7 | 14 | 2.9 s | 6.0 s | 0 | 0.026 |
| 10 s (`gate-386`) | 53 | 3 | 9 | 12 | 4 | 2.6 s | 10.0 s | 0 | 0.039 |
| 12 s (`gate-b12`) | 55 | 4 | 6 | 14 | 4 | 2.2 s | 12.0 s | 0 | 0.053 |
| 15 s (`gate-b15`) | 59 | 3 | 3 | 15 | 1 | 2.4 s | 13.8 s | 0 | 0.039 |
Accuracy keeps rising with the budget (+9 rows 6 -> 10 s, +2 to 12 s, +4 more to 15 s) while the median turn stays ~2.5 s: only
the hard rows use the extra time. The local Qwen relay is slower per call than Gemini (Gemini at 10 s: 0 timeouts, p95 8.8 s), so
the curve overstates the budget need for Gemini; the production default is now `DOCS_READER_BUDGET_S=15` (owner decision 2026-12-04, commit 82fd8b8; this page originally said 10).
