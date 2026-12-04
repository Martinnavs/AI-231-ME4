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
