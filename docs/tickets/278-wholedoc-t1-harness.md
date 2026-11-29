# Ticket 278 (wholedoc T1): harness integrity and a clean diagnostic gate (bench-only, free)

Branch: exp/wholedoc-lane (worktree ~/AI-231-ME4-w250). Qwen only, no Gemini/web, no paid call. Dev split only.
Commit explicit paths only. Spec source: docs/research/MMLONGDOC-RECONVENE-E-2026-11-29.md section 4.2 T1 and the
scorer table in section 2 (read both first). Env: run tests from `pipeline/` with `uv run`.

## Do (files: scripts/bench_mmlongdoc.py, scripts/bench_mmlongdoc_wholedoc.py, scripts/bench_mmlongdoc_oracle.py,
scripts/mmlongdoc_score_clean.py (new), tests/test_bench_mmlongdoc.py, tests/test_mmlongdoc_score_clean.py (new),
docs/MMLONGDOC-BENCH.md)
1. `bench_mmlongdoc.py`: the score header prints the real answerer/extractor/model per run (it hardcodes "local Qwen";
   read `lane_mode` / a new `answerer` field from the run rows; Gemini rows must say Gemini and the model/thinking). Run
   rows additionally log, when present: `rejected` (DocResult.rejected), `calc`, `answerer`, `thinking`, `tokens_in`,
   `tokens_out`, `budget_s`. Add `--doc-scoped` to `run` and `score`: each question is answered against ONLY its gold
   document (single-PDF, the official task); report it as its own table (the shared-corpus table stays the default).
2. `score_clean` shadow metric in `scripts/mmlongdoc_score_clean.py` (a wrapper, the vendored official rules file
   `scripts/mmlongdoc_eval_score.py` stays byte-identical; assert that in a test with its sha256): applied on top of the
   official score, reported NEXT TO it, never replacing it:
   - unit/comma/word strip so "$41,190 million" equals 41190 (q1022); acronym in parentheses (q0996 "NTIC");
   - "x" vs "×" (q0985); article-insensitive list match, an order-insensitive assignment match for lists (q1060);
   - float-list tolerance rel_tol 0.01 for lists of numbers (q0642);
   - `eval/mmlongdoc/gold_overrides.json` (new, versioned): the upstream gold errors the review found, each with a reason and
     source: q0380 (100x lac error: gold 83672770, document gives 83672.77 lacs), q0822 (counties vs cities), q0936 (typo
     "Mircosoft"), q1084 (asks AMCOR on a Best Buy file: exclude from the clean headline, count separately),
     q1016/q1017 (disputed Costco debt definition: report them in a separate "disputed" bucket, never in clean).
   - the unanswerable bucket is stratified: `clean_refusal` (the model said not answerable), `zero_chunk_pdf` (the gold
     document has no text in the DB), `timeout_or_error` (status error or no answer line). Headline unanswerable accuracy
     is `clean_refusal` only, with the other two reported beside it.
3. `bench_mmlongdoc_wholedoc.py`: `CAP_CHARS` default 450_000 (the whole file fits Flash-Lite's window; keep the flag),
   page selection above the cap uses IDF weights (rare question terms count more than common ones), `ORACLE_CHARS` 100_000,
   and the oracle context keeps `=== page N ===` markers so the model can cite pages. Fix the evidence-page off-by-one
   the review found for the rows with a bad gold page list (look at the table in report E section 2, row 2; handle by
   also including the pages adjacent to each gold page, flag `--oracle-adjacent`, default on).
4. Tests (offline): the vendored rules sha256 is unchanged; each score_clean rule has a positive and a negative test; the
   override file loads and every override has a reason; the unanswerable strata are assigned correctly (fixture rows);
   the header reports the true backend; `--doc-scoped` restricts retrieval to the gold document (fake DbIndex).

## Acceptance (measure, free)
- Re-score `run-dev-faithful.jsonl` and `run-dev-oracle-scratch.jsonl` and `run-dev-wholedoc-scratch.jsonl`: the OFFICIAL
  numbers are identical to today's (in-scope 0.1656, 0.4014 (32.9/82), 0.334); `score_clean` prints beside them and the
  clean gain is within what the review estimated (+1.2 to +2.4 pp strict, +3.8 to +6.2 pp with the gold errors); report
  the actual numbers and the rows that flipped.
- `ruff check` and `ruff format --check` clean on touched files (remove the `# ruff: noqa: E501` header from the three
  experiment scripts by wrapping their long lines); `uv run pytest tests/test_bench_mmlongdoc.py
  tests/test_mmlongdoc_score_clean.py` passes. Do not run the full root suite.

## Non-goals
No product code (ask_documents, agent_server, dbindex), no new model call, no test split, no editing the vendored rules.
## Final message
Official vs clean numbers for the three re-scored runs, the flipped rows, the strata counts, and anything not done.
