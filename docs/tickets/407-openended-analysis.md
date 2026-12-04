# Ticket 407: open-ended analysis mode + unblock doc_plus_web (+ rubric scoring so it is measurable)

## Problem (measured on the sealed hard set, 2026-12-04)
The 6 `eval/me4zip_sealed_hard/` rows (`scoring.type=rubric`, 8-11 criteria each) fail for three stacked
reasons (full diagnosis: `docs/research/HARD-QUESTIONS-DIAGNOSIS-2026-12-04.md`):
1. MEASUREMENT -- `scripts/ci_gate.py:score_question_row` has no `rubric` branch, so every rubric row is
   scored `no match for scoring.type='rubric'` -> wrong by construction; and `ci_gate.py:2825` calls
   `read_documents(...)` with no `web=`, so the two web rows (sh-002, sh-004) never run.
2. ARCHITECTURE -- the lane is single-fact + verbatim-quote-guarded + 15 s; a hard row is 8-11 derived
   statements (counts, sums, a ranked plan, a conflict report). One quote cannot carry it.
3. COMPUTATION -- each criterion is an aggregate over ~1,500 rows (66 expired / 247 within 7 days / 28
   at/below reorder) or a graph traversal (an 8-course prerequisite chain); the SQL lane can compute each,
   but nothing decomposes an open-ended ask into a query set and synthesizes the results.
The web half is dead: `doc_loop.py` excludes `doc_plus_web` from `LOOP_ELIGIBLE_KINDS`, and `doc_reader`
treats `status=="web"` as a miss under `multifile`.

## Files
- pipeline/src/voice_pipeline/doc_reader.py (allow the web half with provenance separation)
- pipeline/src/voice_pipeline/doc_loop.py (doc_plus_web eligibility + a bounded analysis step)
- pipeline/src/voice_pipeline/agent_server.py and src/voice_agent/mcp_servers/docs.py (prod tool parity:
  the loop's search/read/sql tools must exist in the production path, not only the gate -- see neon Q9)
- scripts/ci_gate.py (pass a real `web` callable; add a lean `rubric` scorer)
- tests (new) + docs/tickets/407-openended-analysis.md (Execution Log)

## Acceptance Criteria
**A. Rubric scoring (must land first; cheap; this is what makes the rest measurable).**
1. `ci_gate.score_question_row` gains `scoring.type == "rubric"`: given `must_do` (a list of criteria),
   return `score` = fraction of criteria met and a `verdict` of `right` (all), `partial` (>= ~0.5),
   or `wrong` (`< 0.5`), with the per-criterion pass/fail in `reason`. A deterministic pre-check must
   verify numeric/entity criteria by normalized regex against the answer; unverifiable claims are counted
   SEPARATELY (never silently dropped from the denominator). This is a lean stand-in for ticket 395.
2. `ci_gate` calls `read_documents(..., web=<callable>)` so a row whose intent needs web can run its web
   half. Rows that genuinely cannot run still report `skipped_web` (keep the existing counter honest).

**B. Unblock `doc_plus_web` (flag `DOC_DOCWEB`, default OFF -> byte-identical).**
3. When `intent_parser.parse_intent(q)["needs_web"]` is true AND a local half exists, the reader must keep
   the local answer AND attempt the web half inside the TRUE remaining budget (recomputed per the 405 fix),
   then emit ONE spoken answer with explicit provenance: "From your files ... On the web ...". Never let a
   pure-local multi-file question leak to the web. A web fact that cannot be confirmed is stated as
   unconfirmed, never asserted. `doc_loop` may enter on `doc_plus_web` when there is a local half.

**C. Bounded open-ended analysis mode (flag `DOC_ANALYZE`, default OFF -> byte-identical).**
4. Detect an open-ended/analysis ask (multi-part / comparison / plan / stratum `open`; a cheap deterministic
   cue, not the intent parser alone). In that mode, run a BOUNDED query plan (cap ~4-6 tool calls total):
   SQL-lane aggregates over the side DB (reusing 390b/406), a traversal over the diagram/prerequisite graph,
   and cross-file joins; collect the intermediate results; then SYNTHESIZE a structured multi-section answer.
5. Voice contract: speak a <= 45-word grounded HEADLINE inside 15 s; render the full structured breakdown
   into the notices queue as a user-opt-in, NON-interrupting offer (never an unsolicited "Update:" spoken
   over the user). A new user turn cancels pending background analysis.
6. A failed/partial analysis degrades to the best grounded partial with an explicit caveat; it never
   fabricates a criterion. p95 for the spoken headline <= 15 s.

**D. Tests.** Offline unit tests for: the rubric scorer (all-right / partial / wrong / unverifiable counted
separately); the ordered cue + SQL-lane integration (a fake side DB); the provenance wording on a mixed
local+web answer; and that flag-off is byte-identical (doc_reader/doc_loop/ci_gate unchanged output).

## Non-Goals
- No image/raster diagrams (ticket 400). No tuning on `eval/me4zip_sealed*` (score, never tune). No new
  runtime dependency. No model retraining/prompt-optimisation loops. No changes to the frozen release or the
  tag. No commits/pushes by the implementer.

## Dependencies / order
- Land A first (measurement), then B (cheap, unlocks 2 rows), then C (the feature). C reuses the Tier 1/2
  spreadsheet work (dates, aggregate routing, cross-store comparison) and 391's diagram edges.
- Not tuning on the sealed set: exercise C on `eval/me4zip_probe/questions_hard.jsonl` (hrd-001..005) and
  the dev sets; run the sealed hard set ONCE as a checkpoint.

## Execution Log
- 2026-12-04 (orchestrator): ticket written from the hard-set diagnosis; not yet dispatched.
