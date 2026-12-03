# Promotion policy: how a change reaches v2 and when we spend on Gemini (2026-12-03)

Owner decisions, in the owner's order of authority. Applies to everything on `v2/main`.

## 1. Develop and test on Qwen
Qwen (the free local relay) stands in for Gemini during development and testing. A ticket builds a change behind a default-off flag, tunes on the dev set, and is judged by its gate on Qwen. Nothing paid runs inside a development ticket.

## 2. Merge, then promote
A change that passes its Qwen gate is merged into `v2/main` (flag off by default, tests green, no new failures against the base). It is then PROMOTED: one Gemini run that checks whether it moved the needle on the real model. The Gemini result, not the Qwen result, decides whether the flag is switched on for the demo. If Qwen and Gemini disagree, we report both and the owner decides.

## 3. Promotion runs happen after the open tickets finish
We do not spend while tickets that affect the same code are still running or unmerged. Promotion runs start only when the tickets in flight have reported and been merged, so each paid run tests the combined v2 build once, not an in-between state we would have to repeat. (Set 2026-12-03: wait for 367, 349 and 350 to land, then run the promotions.)

## 4. About $1 per promotion, asked separately
- Each promotion is a separate run with its own estimate and hard cap, kept around or under $1 (cap above the estimate, at most about 1.5x).
- Before every paid run: say what runs, how many rows or files, the estimated USD (rows x tokens x price) and the `--max-usd` cap; wait for the owner's yes. Raising the cap is allowed, but only with that request.
- The spend ledger carries over between runs: pass `--max-usd` as the ledger total plus the approved budget.
- Prefer the cheapest informative test: only the rows or files a change can affect; drop runs that cannot change the answer (for example a Gemini answer run for a change that only touches routing, or card generation for observation-only sets).
- Sealed sets run once per system version, on Gemini, after the merge.

## 4b. The canonical gate
From ticket 371 on, a promotion run is `scripts/ci_gate.py --answerer gemini --max-usd N` over the golden set (docs/CI-GATE-SPEC-2026-12-03.md); the same command with `--answerer qwen` is the free pre-merge check.

## 5. Current promotions (estimates from 2026-12-03)

| Promotion | Run | Estimate | Cap |
|---|---|---|---|
| P1 per-file cards (ticket 360, merged) | Gemini writes the cards for the 482-file unsealed corpus and the 25-file dev corpus; the routing eval then runs free on those cards | about $0.55 | $0.80 |
| P2 multi-file reader (tickets 349, 367) | multi-file dev set (18 rows) and the sealed set once (18 docs rows) | about $0.10 | $0.30 |
| P3 provider failover (ticket 350) | one forced-failure live test, 3 OpenRouter calls | about $0.02 | $0.10 |
| P4 full-agent baseline (ticket 351) | the 11 document-plus-web rows only (deep-research rows deferred; the Qwen baseline stands in) | about $0.35 | $0.60 |

Later promotions (intent parser 368, the loop 366, file readers 369, answer-side abstention 353) get their own estimate when their tickets finish.
