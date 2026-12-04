# FREEZE draft (2026-12-05): what to ship, flag by flag (for the owner's decision)

Candidate commit: `v2/main` @ `48c2eef` (local only, nothing pushed). Real `eval/final_holdout/FREEZE.md` is written only when the owner says freeze. All numbers below are DEV numbers (burned sets, Qwen 27B local unless stated), quoted with set, scorer state at `scripts/ci_gate.py` of the same commit family, flags and date, per `docs/EVAL-PROTOCOL-2026-12-04.md`.

## Measured so far (Qwen, all flags in the "answering" row below ON; paired vs earlier run on the same rows)
| Set (rows) | Result | Earlier | Note |
|---|---|---|---|
| me4zip_sealed (21 answerable + 4 decoys), 2026-12-05 | 20/21 right, 0 wrong, decoys 4/4 | v9 17/21 (1 wrong); original baseline 8/21 | neon's branch: 19/21 (sl-015 = Qwen latency noise, 3/3 right on rerun) |
| me4zip_probe (14 + 2 decoys) | 11/14 right, 3 wrong, decoys 2/2 | same | 3 known misses (vague lookup, formula lookup, pdf table) |
| me3_general (41 general questions) | 40/41 not answered | same | V2 never fires; the one answered is "what's today's date" (clock path) |
| me4zip_edge (3) | 3/3 right; ed-001 now names both sources of the manager conflict | 3/3 (silent pick) | needs `DOC_CONFLICT` |
| hard rows, Qwen judge (spoken / +sections) | sh-001 0/11, 4/11 (neon); sh-003 0/8, 3/8; sh-005 1/9, 8/9 (neon); sh-006 0/9, 3/9 (neon); hrd-001 0/6 | 0 on most before | headline-only still low: the 45-word budget caps rubric recall |
| formula-sheet rows hrd-006..012 | 4/7 right by the gate, hrd-011 right by hand | n/a | hrd-010 (blank/form sheets) still abstains |
| DeepSeek + export (hard mode path, gate only) | h6 fill cycle count: 40-row CSV, 80/80 spot cells match golden; h7 purchase simulation 0/7 | h6 abstained before | needs RECAP (ticket 420) |
NOT measured on the merged HEAD: the golden full-tier paired gate (last run at 414b: 0 V2 firings, 4 noise diffs), Gemini with the full flag set (last: 17/21 on the burned sealed set, $0.33), any Pi run, any voice run.

## Flag table (recommendation; the owner decides)
| Flag / feature | Recommend | Evidence | Open risk |
|---|---|---|---|
| `DOC_LANE=wholedoc`, `DOC_MULTIFILE`, `DOC_LOOP`, `DOC_BRIDGE_HOP` | ON | the base of every number above | 15 s loop budget makes a few comparison rows time out on Qwen |
| `DOC_SHEET_SQL` + ingest `VOICE_AGENT_RAG_SHEET_SQL` (default ON), `DOC_SHEET_DATES`, `DOC_AGG_ROUTE`, `DOC_LOOP_SQL_DEDUP` | ON | aggregates 6/6, formula values (390a, default ON) | side DB is built at ingest; Pi ingest time re-check |
| `DOC_READER_RETRY`, `DOC_QUOTE_NORM`, `DOC_INTENT_COMPARE` | ON | sealed 17 -> 20/21 with these | none seen |
| `DOC_CONFLICT` | ON | ed-001 fixed; 0 false conflicts on sealed/probe/ME3 | only entity-named lookups; needs side DB |
| `DOC_ANALYZE_V2` (rollup, compare/join, graph, expiry, anomaly, all-entity conflict) | ON only if the golden paired run on the merged HEAD shows 0 right->wrong and V2 fires on no ME3 row; else OFF | sealed comparisons, sh-005 0 -> 8/9 with sections | voice path only got the side DB this session (untested live); detail sections have no player yet (outbox) |
| `DOC_DOCWEB` | OFF | gate has no production web; DeepSeek seam is gate-only; web golds unverified (Sonnet verification running) | wrong external claims unscored |
| `DOC_INTENT_COUNTS`, `DOC_TRUNC_GUARD` | OFF (tombstone 1) | measured worse | - |
| `DOC_SQL_AUTHOR` | OFF (tombstone 7) | no measured win | - |
| "use DeepSeek" hard mode (417) behind `DOC_HARD_MODE` (default OFF) | OFF unless 420+433 (RECAP notebook, REQUIRED on every DeepSeek turn per owner 2026-12-05) pass their A/B and are merged; then ON (ticket 434) | 37+ unit tests; gate runs on DeepSeek | needs the OpenRouter key on the Pi; never run live |
| `DOC_OUTBOX` (418), `DOC_EXPORT` (419) | OFF | tests pass; h6 export verified in the gate | Pi must accept inbound connections from the laptop (owner to confirm); no live test |
| `DOC_HARD_RECAP` (420) | not built yet | in implementation (Qwen) | A/B pending |
| Capability registry (430) | after freeze | ticket written | - |

## Before freezing (checklist)
1. Owner picks the flag set above (V2 decision depends on item 2).
2. Run the golden full-tier paired gate on the merged HEAD with the chosen flags (Qwen, free; ~15 min) and require 0 right->wrong.
3. One Gemini confirmation on the chosen flags (burned sealed + hard, ~$0.35; needs an approved cap above the ledger) because production answers with Gemini.
4. Pi rehearsal with the real zip (ingest time, memory, p50/p95, failover live test) and one spoken test that proves the voice path receives the side DB (`agent_server._ask_docs`).
5. Write `eval/final_holdout/FREEZE.md` (commit, flags, scorer commit) and run the holdout ONCE per model, aggregates only. Do not tune on the result (tombstone 3).

## Known failures that remain (do not hide)
hrd-003 multi-product lookup misses items present in both files; hrd-004 ignores the local file in the combined answer; h7 purchase simulation wrong (RECAP target); hrd-010 blank-form detection; sh-003 chain/semester rubric partly; vague asks; edge ed-002 (biggest Luzon branch) picks a manager silently; web rows unscored.
