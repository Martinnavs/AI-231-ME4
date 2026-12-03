# Ticket 344: relevance floor and margin sweep (let retrieval say "nothing good")

Branch exp/h344 (this worktree, based on exp/h339). FREE: no model calls, no network, no keys, no paid anything.
PYTHONPATH=src:pipeline/src with `python /home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python` (has pypdfium2); ruff from
`/home/anthony.martin.navarez/AI-231-ME4-qwen/.venv/bin/ruff`. Explicit `git add` paths only; no push.

## Why
The measured biggest risk is confidently wrong answers: production-class Gemini answered 4 of 24 unanswerable dev questions and had a clean
wrong-answer rate of 0.25. Today the only floor is `IMPLICIT_COVERAGE_THRESHOLD = 0.55` in `pipeline/src/voice_pipeline/doc_route.py`
(implicit turns only, calibrated on BM25 passage coverage) plus the quote check; retrieval otherwise returns top-k no matter how weak.
Hypothesis: if the best match is weak, retrieval should return "nothing good" so the lane refuses without calling a model.

## Task list (from the brief)
1. Read docs/RAG-PRACTICES-VS-ME4-2026-12-03.md section 2 item 1 (found in ../AI-231-ME4-w250/docs/, not in this worktree), doc_route.py
   (implicit gate), src/voice_agent/rag/dbindex.py (`rank_files`, `_file_ranking`, route_v2), scripts/eval_routing.py (set/DB loading).
2. Write `scripts/eval_floor.py`: for every question of dev (82 answerable + 24 unanswerable, corpus25 DB), disjoint60 (50 + 10) and the
   rep40 doc rows (20 answerable + 6 unanswerable) compute retrieval features from the existing ranking: top file score, margin between
   first and second file, query-term coverage of the top file, number of query content terms matched; record answerable and gold-at-rank-1.
   Unanswerable flags found in the files themselves (dev/disjoint60: `answer == "Not answerable"`; rep40: `stratum == "unanswerable"`).
3. Sweep a grid of floor rules (score / margin / coverage / matched thresholds + combinations); per rule per set report unanswerable
   refused (n/N), answerable wrongly refused (n/N), and answerable refused although gold was rank 1 (the costly error); print the curve
   per set.
4. Choose the rule ON dev + rep40 only; validate it ONCE on disjoint60. Never read or run anything from eval/multifile/ (held out, sealed).
   State the small unanswerable counts (24 dev, 6 rep40, 10 disjoint60) next to every rate; no significance claims.
5. Acceptance: the chosen rule is a win only if on disjoint60 it refuses at least 2 more of the 10 unanswerable than "no floor" while
   wrongly refusing at most 1 more of the 50 answerable, and on dev it does not wrongly refuse more than 2 additional answerable rows.
   If no rule meets this, say so and report the best trade-off table; a negative result is fine.
6. Implement the winning (or best) rule as a small pure function `retrieval_below_floor(features, config)` in src/voice_agent/rag/
   (new module `floor.py`), behind a config flag `DOC_FLOOR` default OFF, with unit tests (tests/test_floor_344.py): both sides of every
   threshold, empty ranking, one file only, missing features. Do NOT wire it into pipeline/src or ask_documents; wiring is a later
   decision.
7. Docs: append "Relevance floor sweep (ticket 344)" to docs/MMLONGDOC-BENCH.md with the tables, the chosen rule, and the verdict;
   append the Execution Log to this ticket doc. Run ruff and the new tests.
8. Commit with explicit paths on exp/h344; write .scratch/t/344.report.md (counts, rule, verdict, commit sha); finish with the exit file.

## Execution Log

Status: **DONE — NEGATIVE RESULT on the acceptance bar.** No rule of the measured floor family meets the acceptance criteria on the
disjoint60 validation set; the best trade-off rule is implemented as a documented candidate (`BEST_RULE_344`) behind `DOC_FLOOR`
(default OFF), not wired into release code. All measurement is free/deterministic; `eval/multifile/` was never read or run.

### What was measured
- Features (per question, from the existing ticket-338 file ranking, v2 OFF = shipped default): `top_score`, `margin` (top1 − top2),
  `coverage` (share of the question's `fts5._match_terms` content terms present in the top file), `n_matched`. `scripts/eval_floor.py`
  (`features` subcommand) writes per-row features; (`sweep` subcommand) sweeps the 219-rule grid.
- Sets and flags (verified in the files, not guessed): dev = split `dev` of eval/mmlongdoc/questions.jsonl → 82 answerable
  (answer ≠ "Not answerable", not flags.out_of_scope_vision — the exact ticket-338 dev set) + 24 unanswerable
  (answer == "Not answerable", flags.stratum == "unanswerable"); disjoint60 = 50 answerable + 10 unanswerable
  (answer == "Not answerable"); rep40 doc rows = office/sheet_math/html_md strata (20 answerable, gold = first evidence file's basename)
  + 6 unanswerable (stratum == "unanswerable"). Sealed sets' sha256 seals verified via eval_routing.verify_sealed before use.
- Small-N caveat (stated in the doc too): unanswerable counts are 24 (dev), 6 (rep40), 10 (disjoint60); results are counts next to
  rates, no significance claimed.

### Grid and protocol
- Grid: fixed, interpretable thresholds — single-feature (score 10/12/14/16/18/20/22/24/28/32/40/50; margin 0.1/0.2/0.3/0.5/0.75/1/1.5/2/3/5;
  coverage 0.4–0.95 in 0.05 steps + 0.9/0.95; matched 1–6) plus 2-feature conjunctions/disjunctions and 3-feature conjunctions = 219 rules.
  Condition semantics: `feature < threshold` (strict), refuse on ANY ("any") or ALL ("all") active conditions.
- Selection protocol: rule chosen on dev + rep40 only (max unanswerables refused subject to ≤2 answerable refused on dev and ≤1 rank-1
  answerable refused on the selection sets); disjoint60 validated exactly once; the disjoint60 frontier in the doc characterises the
  set, it did not influence the choice.

### Result (counts next to rates)
Per-set curves for every rule: `out/floor/sweep.json` and the doc tables. Key rows (UA refused / ANS wrongly refused (of which rank 1)):

| rule | dev (24 UA / 82 ANS) | rep40 (6 UA / 20 ANS) | disjoint60 (10 UA / 50 ANS) |
| --- | --- | --- | --- |
| no floor | 0/24 / 0/82 (0) | 0/6 / 0/20 (0) | 0/10 / 0/50 (0) |
| `matched<2` | 0/24 / 0/82 (0) | 1/6 / 0/20 (0) | 0/10 / 0/50 (0) |
| `matched<3` | 0/24 / 2/82 (1) | 3/6 / 1/20 (0) | 0/10 / 0/50 (0) |
| `(coverage<0.55 all matched<3)` | 0/24 / 1/82 (1) | 3/6 / 1/20 (0) | 0/10 / 0/50 (0) |
| **`(coverage<0.65 all matched<4)` = BEST_RULE_344** | 1/24 / 2/82 (1) | 4/6 / 4/20 (0) | 0/10 / 1/50 (0) |
| `(coverage<0.6 all matched<5)` | 1/24 / 2/82 (2) | 3/6 / 3/20 (1) | 0/10 / 2/50 (1) |
| `(coverage<0.7 all margin<1.0)` | 6/24 / 2/82 (0) | 0/6 / 6/20 (2) | 0/10 / 2/50 (0) |

Acceptance check for BEST_RULE_344 on the ONE disjoint60 validation run: unanswerable refused 0/10 (bar: ≥2) — FAIL; answerable wrongly
refused 1/50 (bar: ≤1) — pass; dev answerable wrongly refused 2/82 (bar: ≤2) — pass. **Not a win.** The disjoint60 frontier (max UA
refused at each answerable cost, from that same run): cost 0 → 0 UA, cost 1 → 0 UA, cost 2 → 0 UA, cost 3 → 1 UA (`margin<1.0`),
cost 8 → 2 UA (`margin<1.5`). Refusing even one disjoint60 unanswerable costs ≥3 answerables, so the bar (2 at ≤1) is unreachable in
this feature family.

Why it's a negative result: the unanswerables are strong decoys — they ask about the document's own topic, so their file-level coverage
is HIGH (dev p25/p50/p75 = 0.67/0.71/0.91; disjoint60 = 0.82/0.89/1.00 vs answerables 0.75/0.88/1.00 and 0.75/0.89/1.00) and their
scores/margins sit mid-distribution of the answerables. The passage-level 0.55 gate (doc_route.py) does not transfer to a file-level
floor. Lexical retrieval features cannot see that a specific fact is absent. The rep40 unanswerables are the weak ones (top file
off-topic, coverage 0.167–0.6) and the best rule does catch 4 of 6 there.

### What was built (not wired)
- `src/voice_agent/rag/floor.py`: `FloorConfig` (min_score / min_margin / min_coverage / min_matched, mode any|all),
  `retrieval_below_floor(features, config)` (pure; empty ranking → refuse; unknown feature → condition abstains; strict `<`),
  `doc_floor_enabled()` (env `DOC_FLOOR`, default OFF), `BEST_RULE_344 = FloorConfig(min_coverage=0.65, min_matched=4, mode="all")`.
- `tests/test_floor_344.py`: 28 tests, all passing — both sides of every threshold (below/equal/above), empty ranking, one-file-only
  (margin unknown), missing features, any/all modes, config coercion, flag default-OFF + on/off/bad values, BEST_RULE_344 behaviour.
- Cross-check: `retrieval_below_floor` + `BEST_RULE_344` re-run over the real feature JSONs reproduces the sweep's per-set counts
  exactly (dev 1/24 + 2/82, rep40 4/6 + 4/20, disjoint60 0/10 + 1/50).
- `scripts/eval_floor.py` (features + sweep subcommands), `out/floor/*.features.json`, `out/floor/sweep.json`.
- Docs: "Relevance floor sweep (ticket 344)" appended to docs/MMLONGDOC-BENCH.md (distributions, curves, frontier, chosen rule, verdict).

### Gates
- ruff check + ruff format --check: clean on all new/changed files (qwen venv ruff).
- pytest tests/test_floor_344.py: 28 passed (w250 venv python, PYTHONPATH=src:pipeline/src).
- No model calls, no network, no keys; eval/ untouched (seals verified, nothing written); eval/multifile/ never read or run.
