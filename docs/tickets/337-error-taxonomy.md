# Ticket 337: error taxonomy for the non-routing failures (READ-ONLY analysis, no model/network/paid calls)

Branch exp/h337 (this worktree). You analyse existing result files and write ONE report + ONE CSV. You change NO source, test or config file.
No network, no OpenRouter/Gemini call, no `uv run`. Read-only shell plus Python scripts you write under /tmp/zz240/h337/ (create it).

## Why
Our best text lane (Gemini 3.1 Flash-Lite, tag dev-gemini-low-full109) is right on 29 of 73 answerable in-scope dev rows. A diagnosis already
established: of the 44 failures, 19 cited the WRONG or NO file (routing; handled elsewhere), 25 cited the RIGHT file: 16 with chart/figure/table
evidence, 9 text-only. A ceiling test (gold pages as images, ticket-free script scripts/bench_vision_oracle.py, tags dev-vorc-text / dev-vorc-hybrid)
showed that page IMAGES fix only 3 of those 16 even with perfect pages: 13 stay wrong. We need to know WHY the other ones fail so we can
decide what to optimise today.

## Inputs (all under out/mmlongdoc/, which is a symlink to the shared out dir; read only)
- run + score files: run-dev-gemini-low-full109.jsonl / score-dev-gemini-low-full109.json (Gemini 3.1, the rows carry status, spoken, file,
  file_matches_doc_id, quotes, cited_pages, extracted, gold, score, score_clean, evidence_sources, answer_format);
  score-dev-reader-2a.json (Qwen, tuned wholedoc lane), score-dev-vision-336.json, score-dev-haiku-or-med.json (Haiku, plain prompt),
  run/score dev-vorc-text and dev-vorc-hybrid (gold pages, text vs text+images).
- questions: eval/mmlongdoc/questions.jsonl (gold answer, answer_format, evidence_pages, evidence_sources, doc_id).
- document text: out/mmlongdoc/corpus25/corpus.db (table chunk_data: rel_key, page, text, ord) and the page-marked text files under
  ~/bench_data/mmlongdoc/hermes_run/docs/*.txt (=== page N === markers). The upstream evidence_pages are off by one for some rows: check page +-1.
- the scorer rules: scripts/mmlongdoc_eval_score.py (vendored official) and scripts/mmlongdoc_score_clean.py; the hand-grading labels are in
  tests/fixtures/grade40_human_labels.json (human = ground truth where present).

## What to produce
1. For EVERY failing row of the Gemini 3.1 run that cited the right file (25 rows), and for every row that Gemini 3.1 got right but Qwen 2a
   or Haiku got wrong (list them; sample up to 15), read the question, the gold answer, the spoken answer, the extracted answer and the text of the gold
   evidence pages (+-1), then assign ONE primary category and optional secondary:
   - READ_TEXT (answer present in the text layer, model missed/misread it)
   - READ_TABLE (table values misaligned/flattened in the extracted text; say what the text looks like)
   - READ_CHART_FIGURE (value only on a chart/figure/image; or needs counting figures/objects)
   - AGGREGATE (needs counting/summing/listing across many pages or items; incomplete lists)
   - ARITHMETIC_UNITS (computation, rounding, percent vs absolute, currency/scale, fiscal-year or date logic)
   - SELECTION (right file and page but picked the wrong entity/row/year/column/figure number; ambiguity in the question)
   - OVER_REFUSAL (the answer was present and the lane said not-in-documents)
   - OVER_CONFIDENT (answered although the document lacks it; gold says Not answerable) - only for unanswerable rows
   - GOLD_DISPUTED (the gold answer looks wrong, ambiguous or unsupported by the text; quote the page text)
   - SCORER_ARTIFACT (spoken answer is right/acceptable but extractor or scoring rules marked it wrong; cite the rule/extraction)
   - TEXT_EXTRACTION (the text layer is missing/garbled for the evidence page: say how)
   - OTHER (explain)
   For each row record: id, question (80 chars), gold, spoken, category, secondary, one-sentence reason, the evidence page text excerpt (<=300
   chars) that decides it, whether images fixed it (dev-vorc-hybrid), and "fixable by: prompt | calc tool | better extraction | bigger model |
   nothing". Write them to out/mmlongdoc/error-taxonomy-337.csv.
2. Then the same quick classification, WITHOUT the evidence excerpt, for ALL answerable failures of the Haiku and the Qwen 2a runs that Gemini 3.1
   got right (these show where weaker models differ), as a count table by category.
3. docs/research/ERROR-TAXONOMY-337.md: (a) a table of categories x counts for Gemini 3.1 (right-file failures), (b) the top 5 failure patterns with
   2 concrete rows each (question, gold, spoken, the page text that decides it), (c) a ranked list of the cheapest fixes (prompt wording, a safe
   calculator step, unit/scale normalisation, answer-format rules, table text extraction, listing-completeness prompt) with the rows each would fix,
   expected gain in rows out of 73 (be conservative; say how sure you are), and what to measure, (d) the share of failures that are
   GOLD_DISPUTED or SCORER_ARTIFACT (measurement noise we should not optimise on), (e) honest limits (small n, subjective calls).
   Mark every call a human should double-check. Do not tune or run anything.

## Rules
Read-only on the repo. Never print or read anything under ~/.secrets. Never `git add -A`, `git stash`, `git push`, `git reset --hard`. Commit ONLY
docs/research/ERROR-TAXONOMY-337.md and this ticket's Execution Log with explicit paths on branch exp/h337 (the CSV stays under out/).
If you run short of time, write the CSV and the report incrementally (outline first) and record PARTIAL in the Execution Log.

## Execution Log
- 2026-12-02 (analyst, agent session): DONE. Read-only analysis only: no source/test/config
  edits, no network, no model/paid calls, no `uv run`, nothing under ~/.secrets touched.
  Files written: (1) out/mmlongdoc/error-taxonomy-337.csv - 40 rows (25 Gemini 3.1
  right-file failures fully classified with evidence excerpts + 15 sampled weaker-model
  rows from the 18-row union; q1026/q1041/q1046 excluded from the CSV sample but counted
  in the report's tables); (2) docs/research/ERROR-TAXONOMY-337.md - sections (a)
  category x count for the 25 (READ_CHART_FIGURE 7, ARITHMETIC_UNITS 5, SELECTION 4,
  GOLD_DISPUTED 3, SCORER_ARTIFACT 3, OVER_REFUSAL 2, TEXT_EXTRACTION 1), (b) top-5
  patterns with 2 concrete rows each, (c) ranked cheapest fixes with row lists, expected
  gain (conservative 29 -> 33-35/73) and confidence, (d) noise share 6/25 = 24%
  (14% of all 44), (e) limits. Cross-checks done: 25/19/44/73 row counts reproduce from
  score-dev-gemini-low-full109.json; ceiling run fixed exactly 3/16 (q0143, q1042, q1043),
  matching the ticket; vendored scorer rules re-run on the exact extracted strings to
  reproduce all 6 scorer/extractor artifacts (comma Floats, list-wrapped Ints,
  sort+zip List pairing, parenthesis word-order Str asymmetry); gold_overrides.json
  consulted for q0822/q1016/q1017; OCR corpus (corpus25-ocr) checked for the q0364
  garbled-text case; human labels (tests/fixtures/grade40_human_labels.json) used as
  cross-checks (q0143=1, q0299=0, q0303=0, q0939=0, q1025=1, all consistent with the
  classifications). Nothing could not be done; all calls that a human should
  double-check are marked [HC] in the report/CSV (notably: q0993 gold 6 vs observed 5,
  q0286 gold yellow vs hybrid purple, q0299 step count, q0642 truncation, q0291
  text-vs-table inconsistency, q0941/q0142 vision rows in the in-scope set, q0364 gold
  typo "Unioon"). Analysis scripts kept in /tmp/zz240/h337/ (dump_context.py,
  build_csv.py, grep_page.py, meta.py); the CSV intentionally stays under out/ and is
  not committed, per the ticket.
