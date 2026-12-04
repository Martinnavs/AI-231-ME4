# Why the harness fails on the sealed HARD questions (diagnosis, 2026-12-04)

Scope: the 6 open-ended rows in `eval/me4zip_sealed_hard/` (`sh-001..sh-006`, `scoring.type=rubric`,
`tier=extended`) and their runnable tuning twin `eval/me4zip_probe/questions_hard.jsonl` (hrd-001..005).
Best run measured = Gemini `out/gem-fix1` (git fa2a4fb); local Qwen `out/base-hard` ran only hrd-001.
Evidence is from those run files + the code, not from tuning on the sealed set.

## Verdict in five lines
1. The "spectacular failure" is THREE stacked failures, not one: a MEASUREMENT artifact, an ARCHITECTURE
   mismatch, and missing COMPUTATION. Only the third is a genuine capability gap today.
2. The gate cannot score rubric rows at all (`score_question_row` has no `rubric` branch -> `no match for
   scoring.type='rubric'` -> every rubric row is counted WRONG by construction), and it never passes a
   `web` callable to `read_documents`, so the two web rows (sh-002, sh-004) do not execute.
3. Architecturally the doc lane is SINGLE-FACT + verbatim-quote-guarded + 15 s; the hard rows are 8-11
   criterion ANALYSES. The anti-hallucination guard is the same mechanism that blocks a derived answer.
4. Computationally each criterion is itself an aggregate over ~1,500 rows (66 expired / 247 within 7 days /
   28 at/below reorder) or a graph traversal (an 8-course prerequisite chain). Only the SQL lane can
   compute these, one query each; nothing routes an open-ended ask to "run several queries then synthesize".
5. The web half is architecturally dead (`doc_plus_web` excluded from the loop; `multifile` treats a web
   answer as a miss), so sh-002/sh-004 cannot run in any lane today.

## Per-row evidence (Gemini gem-fix1; status / verdict / reason)
| row | what it needs | observed | cause |
|---|---|---|---|
| sh-001 | reorder/transfer/pull-off-shelf plan (11 criteria) | status=none, abstain | reader produced no first fact; no multi-query analysis |
| sh-002 | inflation -> pricing decision (+web) | NOT RUN | gate passes `web=None`; `doc_plus_web` blocked |
| sh-003 | fail-risk courses, longest chain, heaviest sem | wrong, "no match for scoring.type='rubric'" | model confabulated a 6-course chain including "[Any advanced/elective logic]"; prerequisite graph not extracted |
| sh-004 | org layers/spans vs Gallup norms (+web) | NOT RUN | web row (same as sh-002) |
| sh-005 | where files disagree, ranked by impact | lane status=error (step 0, 43 tok out) | step-0 lane error; plus needs conflict co-retrieval + PO/expiry cross-checks |
| sh-006 | first-week day-by-day plan | wrong, "no match for scoring.type='rubric'" | generic narrative; misses the specific numbers and the day-by-day sequence |

## The four mechanisms
M1 MEASUREMENT (biggest single cause of the *number*). `scripts/ci_gate.py:score_question_row` handles
single-fact/numeric/refusal scorers but has NO `rubric` branch, so a rubric row hits
`reason=f"no match for scoring.type={stype!r}"` (line ~2201) and is scored 0/wrong. And
`ci_gate.py:2825` calls `read_documents(...)` with no `web=` argument, so the reader's web fallback is
dead in the gate and the two web rows are skipped. Net: "0/4" is unscored + unrun, not a capability
measurement. Ticket 395 (rubric judge harness) is the prerequisite for ANY number here.

M2 ARCHITECTURE. The lane returns ONE answer from ONE source span; the answer must be a verbatim quote,
fit ~25 spoken words, and land inside a bounded loop (1-3 steps, `READER_THINKING_CALC` = MEDIUM, 15 s).
A hard row is 8-11 independent derived statements (counts, sums, a ranked plan, a conflict report). There
is no multi-part report synthesis, no structured/verdict output, and `LOOP_ELIGIBLE_KINDS`
(`doc_loop.py:158`) excludes `doc_plus_web`. The verbatim-quote + operand guard is exactly what prevents
a legitimately DERIVED answer. This tension is the core of the hard-set failure -- it is by design for
decoy safety, and it must be relaxed only for a bounded, clearly-labelled analysis mode.

M3 COMPUTATION. The criteria are aggregates and traversals, not quotes: Expiry Date < 2026-12-04 (66
lines), Expiry within 7 days (247), Total Qty <= Reorder Point (28), Days of Cover, cross-store joins
(1,116 shared names), a prerequisite-graph traversal (the 8-course chain; MT 111 -> 20 courses),
reporting spans (4/4/4/3/3/3/4), and PO/expiry consistency checks (5 SKUs expiring before last delivery;
PO-5105/PO-5120 received after the report date). The SQL lane (`390b`) can compute each of these -- one
query at a time -- but nothing decomposes an open-ended ask into the query set and then synthesizes the
results. sh-003's fabricated chain is the tell: the model answered from a text window without the graph.

M4 WEB. `doc_reader` treats `status=="web"` as a miss under `multifile`; `doc_loop` excludes
`doc_plus_web`; the gate passes no `web` callable. sh-002 (7.4% Nov-2026 PSA print) and sh-004 (Gallup
2026-01-13 span figure) require local+web, which no lane supports today.

## What actually moves the needle (cheap -> expensive)
1. Ticket 395 -- rubric scorer in `ci_gate` (score the `must_do` list with partial credit; unverifiable
   claims counted separately; primary-source URL required for web facts). CHEAP, and without it the hard
   rows can never show progress. Do FIRST.
2. Unblock `doc_plus_web`: allow a web half when `needs_web` is true, keep local/web provenance separated
   in the spoken answer, and pass a real `web` callable in the gate. Recovers sh-002/sh-004 execution.
3. Route open-ended asks to a bounded ANALYSIS mode: decompose into the needed aggregate queries (SQL
   lane) + a graph/pairwise traversal, then synthesize a structured multi-section answer (a spoken
   headline at 15 s + the full detail via the notices queue). This is the real "open-ended analysis"
   production behaviour (extends tickets 393/395). It reuses the Tier 1/2 spreadsheet work (dates,
   aggregate routing, cross-store comparison) -- the hard rows are the same operations as
   sl-008/011/012/014/018, just more of them and synthesized into prose.
4. Make the prerequisite graph reliably available (391 edges reaching the reader window, or a curriculum
   parse) -- also fixes probe `pd-003`.
5. Add the conflict + PO/expiry consistency checks (source-conflict co-retrieval; date-order checks).

## Realistic ceiling
With today's read-only-quote architecture, the hard rows cap at "partial/incomplete" even after Tier 1/2;
they need the multi-query analysis mode AND the rubric scorer to show credit. The CORE sealed set is the
right target for a 15 s voice demo; the hard rows are a distinct feature (open-ended analysis), and should
be measured, not silently failed. Track them with ticket 395 from day one so partial credit is visible.
