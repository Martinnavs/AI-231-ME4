# Ticket 366 — bounded agentic loop as a cascade (flag `DOC_LOOP`, default off)

Code: `pipeline/src/voice_pipeline/doc_loop.py` (cascade, tools, stop rules), wiring in `agent_server.py` (wholedoc lane),
`scripts/bench_baselines.py`, `scripts/ci_gate.py` (`--flags DOC_MULTIFILE=1,DOC_LOOP=1`; comma form, a repeated `--flags` keeps only the last).
Step 0 is the unchanged single pass; the loop runs only on a step-0 miss or failed check for loop-eligible intent kinds
(multi_file, comparison, multi_hop, computed, aggregate). Code enforces the stop: verified quote, no new segment, 3 proposal
steps + 1 answer step, wall clock (in-flight call cut 0.75 s before the caller's budget).

## Golden core, Qwen (free), paired against the same stack with DOC_LOOP off
| Run | budget | right | regressions | decoys | WAR_clean | p95 |
|---|---|---|---|---|---|---|
| loop on (`out/gate-core-v2-366`) | 60 s | 52 vs 49 | 0 | 0/10 | 0.1029 | 17.0 s |
| loop on, before margin fix (`out/gate-b10-loop2`) | 10 s | 51 vs 49 | 1 (gld-053 timeout race) | 0/10 | 0.1029 | 9.6 s |
| loop on, margin fix (`out/gate-b10-loop3`) | 10 s | 52 vs 49 | 0 | 0/10 | 0.1029 | 8.3 s (baseline 4.4 s) |

Wins: gld-005, gld-012 (multi_file_existing), gld-067 (ocr_scan), all abstain -> verified right. Known wart: gld-048 abstain -> timeout at 10 s.
Stop test (`DOC_LOOP_FORCE=1`, 24 single-fact/table/decoy/user_style rows, `out/gate-core-v2-366b`): baseline 22 -> 23 right, 0 regressions, decoys 0/6.
Qwen run-to-run noise on the identical stack: 1 row of 68 (`out/gate-core-v2-m` vs `-m-rep`).
Gemini confirmation not yet run (needs owner approval + estimate). Qwen's own report was never written; this page was written after verifying the diff, tests (35 loop tests) and gate outputs by hand.
