# MMLongBench-Doc bench (tickets 272/273)

The offline MMLongBench-Doc adapter, runner and scorer bridge. Producer for the
ticket-269 A/B: one script samples a pinned dataset revision, ingests only the PDFs
the subset needs, answers each question through the **real document lane**
(`voice_pipeline.ask_documents.ask_documents`) with the local Qwen relay
as the answerer, and scores with the **official rules** (vendored unchanged) after
a Qwen typed-answer extraction.

Since ticket 276 the run's lane is **production-faithful by default**
(`--lane-mode faithful`): docs-only (no web, no supplement), but the lane gets the
same wiring `agent_server._ask_docs` passes — the `catalog` (the corpus file
names), the whole-file `file_has` token check (the in-process
`DbIndex.enumerate_files`, fail-open exactly like `agent_server._file_has`) and
the one fallback pass (`allow_fallback=True`; it adds model calls, recorded in the
run rows' `calls`). `--lane-mode bare` reproduces the 272/273 harness
(`catalog=None`, `file_has=None`, `allow_fallback=False`). The 272/273 published
dev numbers (tag `dev`, the 12.9% headline) were **bare** — the faithful lane is
the one every later comparison (269's A/B, fixes) must use.

Since ticket 273 the sample is **document-first**: the official task is one PDF per
question, so 25 documents are chosen first and ~200 questions are sampled from
those documents only. The 272 110-PDF sample is kept as `manifest-110.json` /
`questions-110.jsonl` (renamed, not deleted); nothing reads those names.

Since ticket 278 the harness carries a **clean diagnostic gate**: run rows
record who answered (`answerer`), the lane's `rejected`/`calc` when present,
per-row `tokens_in`/`tokens_out` and `budget_s`; `score` prints the **real
answerer/extractor/model** in the header (read from the run rows, never a
hardcoded backend), reports the shadow **`score_clean`** metric NEXT TO the
official number (never replacing it — see the section below), stratifies the
unanswerable bucket (`clean_refusal` / `zero_chunk_pdf` / `timeout_or_error` /
`answered`), and supports `--doc-scoped`: each question answered against ONLY
its gold document (the official single-PDF task), reported as its own table.
The wholedoc/oracle experiment lanes got the 450k-char whole-file cap,
IDF-weighted page selection above it, and a 100k oracle context with
`=== page N ===` markers plus the pages adjacent to each gold evidence page
(the upstream `evidence_pages` are off-by-1 for some rows — Reconvene E row 2).

## Commands

All from the repo root. The `sample`/`fetch` steps need `pyarrow` (parquet) and
`pypdf` (page counts / scanned-page share), so they run under the pipeline project's
`uv` overlay; `ingest` needs the `pypdfium2` overlay (it parses the PDFs with the
repo's preferred pdfium engine); `run`/`score` work with the plain pipeline venv.
Nothing here costs money (local Qwen relay only).

```bash
cd pipeline

# 1. Sample (document-first, ticket 273): writes eval/mmlongdoc/manifest.json +
#    eval/mmlongdoc/questions.jsonl (the 25-doc corpus)
#    - picks 25 documents: ranked (prefer >=6 usable questions, then the seeded
#      sha256 doc rank, then doc_id); the 1,200-page cap swaps the largest chosen
#      doc for the smallest not-chosen one (>=6-usable tier first) while over
#      budget, keeping text/table/layout/unanswerable-bearing coverage
#    - then samples 200 questions from those documents only (the 272 strata,
#      the scaled ~20% unanswerable quota, and the frozen dev/test hash split)
#    (downloads the 82 KB parquet to ~/bench_data/mmlongdoc/ if missing)
uv run --with pyarrow --with pypdf python ../scripts/bench_mmlongdoc.py sample

# 2. Fetch: downloads ONLY the PDFs the manifest lists (usually none — sample
#    already fetched the page-count candidates), verifies each content hash
#    against the manifest (sha256 for LFS files, git blob sha1 for the rest),
#    scans the 25 PDFs (<20 chars/page via pypdf) and records the scanned-page
#    share back into the manifest. Re-runs skip verified files.
uv run --with pyarrow --with pypdf python ../scripts/bench_mmlongdoc.py fetch

# 3. Ingest: one corpus DB for the 25 PDFs (flat folder, NO --ocr; OCR is T5)
#    Engine: pdfium (the repo's preferred parser; `auto` picks it when pypdfium2 is
#    importable, else pypdf). Pinned here because pypdf alone cannot read 7
#    empty-password-encrypted 10-Ks and 1 token-limit PDF in this sample.
#    DB: out/mmlongdoc/corpus25/corpus.db (the default); the 272 110-doc DB stays
#    at out/mmlongdoc/corpus.db (explicit --db/--corpus-dir to use it).
#    Re-run is incremental; --force rebuilds clean. The ingest record is written
#    next to the DB (out/mmlongdoc/corpus25/ingest.json).
VOICE_AGENT_RAG_PDF_ENGINE=pdfium \
  uv run --with pypdfium2 python ../scripts/bench_mmlongdoc.py ingest

# 4. Run: answer the WHOLE split through ask_documents (no web, no supplement) -
#    ticket 273 runs all ~100 dev questions, no --limit. The default --lane-mode
#    faithful (ticket 276) wires the lane like production: catalog (corpus file
#    names), the whole-file file_has token check, and the one fallback pass.
#    --lane-mode bare reproduces the 272/273 harness (no catalog/file_has/
#    fallback) - the tag `dev` run and its 12.9% headline were bare.
#    --doc-scoped (ticket 278) restricts every question's retrieval to its own
#    gold document (the official single-PDF task): the rows are marked
#    doc_scoped=true, and `score --doc-scoped` prints them as their own table.
uv run python ../scripts/bench_mmlongdoc.py run --split dev --tag dev
#    resumable: ids already in out/mmlongdoc/run-dev.jsonl are skipped; each run
#    row records lane_mode, fallback (the pass that fired: search/file) and calls;
#    since ticket 278 also answerer (the real backend), budget_s, doc_scoped, and
#    rejected/calc/tokens_in/tokens_out when the lane result carries them

# 5. Score: Qwen extraction (official prompt adapted to JSON, temp 0) + official rules
uv run python ../scripts/bench_mmlongdoc.py score --tag dev
#    writes out/mmlongdoc/score-dev.json + score-dev.md and prints the table:
#    the header says the run's real answerer/extractor/model; the official number
#    is always first, and the score_clean shadow metric prints next to it (the
#    strict number, the number with the versioned gold overrides, the flipped
#    rows, excluded/disputed qids) with the stratified unanswerable bucket
#    (headline = clean_refusal only). --db points at the corpus DB (the
#    zero_chunk_pdf stratum); --overrides points at an explicit
#    gold_overrides.json; --doc-scoped adds the doc-scoped table.

# 6. Calibration sheet: 50 stratified seeded rows (question, gold, spoken, Qwen's
#    extracted answer, the rules' verdict) for the orchestrator's hand audit
uv run python ../scripts/bench_mmlongdoc.py calibration-sheet --tag dev
#    writes out/mmlongdoc/calibration-50.md - the script does NOT grade them
```

Defaults: relay `http://127.0.0.1:18080/v1`, model `Qwen/Qwen3.8-27B`
(`JUDGE_BASE_URL`/`--base-url` to override; the key comes from the
`judge_eval.read_key` convention: `JUDGE_API_KEY` or `~/.secrets/api_key.txt`).
`--today` (run) is the fixed date the lane's clock sees (default 2026-11-28, the
Manila clock helper from ticket 268). `--lane-mode` (run) is `faithful` (default,
ticket 276) or `bare` (the 272/273 harness) — see the note at the top; a run's
rows record their `lane_mode`, and tags should not be reused across lane modes.

## Where things live

| what | where | committed? |
| :--- | :--- | :--- |
| manifest + sampled questions (the 25-doc corpus, ticket 273) | `eval/mmlongdoc/manifest.json`, `eval/mmlongdoc/questions.jsonl` | yes |
| the 272 110-PDF sample (kept, untouched) | `eval/mmlongdoc/manifest-110.json`, `eval/mmlongdoc/questions-110.jsonl` | yes |
| parquet, PDFs | `~/bench_data/mmlongdoc/` (`data/`, `documents/`) | never |
| corpus DBs, flat corpus folders, run/score/calibration outputs | `out/mmlongdoc/` — the 25-doc one: `corpus25/corpus.db` + `corpus25/corpus/` + `corpus25/ingest.json`; the 272 110-doc one: `corpus.db` + `corpus/`; plus `run-*.jsonl`, `score-*.json`, `calibration-50.md` | never |
| vendored official rules (Apache-2.0, logic unchanged, sha256 pinned in the tests) | `scripts/mmlongdoc_eval_score.py` | yes |
| score_clean shadow metric (wrapper: rules, strata, aggregates — never edits the official rules) | `scripts/mmlongdoc_score_clean.py` | yes |
| versioned gold overrides (reason + source per entry; consumed only by score_clean) | `eval/mmlongdoc/gold_overrides.json` | yes |

Dataset: HF `yubo2333/MMLongBench-Doc` @ `2ff6aa9237fc777b6627dc57a486e9225ac5fb86`
(1,091 rows, 135 documents — the paper says 1,082; the revision is pinned and its
row count + parquet sha256 are recorded in the manifest). Official rules:
`github.com/mayubo2333/MMLongBench-Doc/eval/eval_score.py` (fetched 2026-11-28).

## The sample (frozen, seeded, document-first since ticket 273)

**Documents first** (seed `7`, the `implicit-split:7` convention, own salts):

- `doc_rank(doc_id)` = `int(sha256("mmlongdoc-doc:7:<doc_id>"), 16)`; candidates
  are ranked by (prefer >=6 **usable** questions, then `doc_rank`, then doc_id)
  and the top 25 are taken. "Usable" = answerable and not vision-only.
- **Page cap (~1,200):** while the chosen documents' pages exceed the budget, the
  largest chosen doc is swapped for the smallest not-chosen doc (the >=6-usable
  tier first) when the swap lowers the total and keeps every evidence capability
  (text/table/layout/unanswerable-bearing) the dataset carries. Page counts are
  the pinned PDFs' real counts (local, or fetched free for the >=6-usable tier
  at sample time) with a deterministic parquet fallback (max evidence page),
  recorded per doc as `page_source`.
- The 25 chosen documents cover text, table, layout and unanswerable-bearing
  evidence (the manifest's `docs` list records pages, question counts and caps).

**Then questions, only from those 25 documents** (the 272 rules, unchanged):

- ~200 questions (all of them if the pool is smaller — no padding):
  `unanswerable` (answer == "Not answerable") is its own stratum with a **scaled**
  quota `min(pool unanswerable, round(total * 0.2))` (~20% of what exists), the
  rest stratified by **(evidence, doc_type)** with evidence priority text >
  table > layout; rows whose evidence is vision-only (Chart/Figure) are the
  `chart_image` stratum, **flagged `out_of_scope_vision`**, kept in the sample
  but never in the headline.
- Within a stratum, rank = `int(sha256("mmlongdoc-sample:7:<qid>"), 16)`; the top
  quota rows per stratum are kept (largest-remainder quota, floor 1).
- `split` = `dev` iff `int(sha256("mmlongdoc-split:7:<qid>"), 16) % 2 == 0` else
  `test` — the same frozen per-qid hash as 272, so a question's split never
  depends on which documents were chosen.

**The frozen 273 numbers** (seed 7; in `manifest.json`): 25 documents, 1,039
pages (the 1,200 budget bound — one 196-page doc swapped for an 18-page one),
242/1,039 = 23.3% scanned pages (<20 chars/page); the question pool of those 25
documents has 263 questions (41 unanswerable) — over 200, so 200 are sampled:
dev=109, test=91; unanswerable=40 (20%); in-scope answerable=151;
out-of-scope vision=9; by evidence text=74, table=54, layout=16, chart_image=16.

The 272 sample (110 PDFs, 5,312 pages, 200 questions) is kept verbatim as
`manifest-110.json` / `questions-110.jsonl`.

- Tune/debug on **dev only**. The test half is for the 269 arms.

## What is and is NOT measured here

**Measured:** the real document lane end to end (retrieval -> Qwen JSON answer ->
quote checks -> spoken form) on static long documents: in-scope accuracy
(text/table/layout evidence), unanswerable accuracy + the official unanswerable-aware
F1, by answer_format / evidence source / split, cited-file match, and the
out-of-scope vision rows reported separately.

**NOT measured / caveats (honest framing for 269):**
- This is a **static-document** benchmark: almost nothing is stale, so the
  **sufficiency gain is NOT shown here**. 269 measures no-regression +
  over-trigger cost; the gain lives on the 100-row sufficiency set.
- **Vision-only questions (Chart/Figure evidence) are out of scope** for the
  text-only lane (no VLM). They are kept as a flagged control, reported
  separately, never in the headline.
- **Qwen is both the answerer and the extractor** (the official pipeline uses a
  different model to answer and GPT-4o to extract). Numbers are therefore
  **not comparable to the published GPT-4o numbers**; they are comparable across
  269's arms (same answerer, extractor, rules, corpus).
- OCR is off (T5): scanned pages contribute little text; 23.3% of the 25-doc
  corpus's pages are scanned, and the manifest records the share.
- The corpus DB is built with the repo's **pdfium** PDF engine
  (`VOICE_AGENT_RAG_PDF_ENGINE=pdfium`, recorded in
  `out/mmlongdoc/corpus25/ingest.json`): pypdf alone cannot read the
  empty-password-encrypted 10-Ks and one token-limit PDF in the sample. The 269
  arms must rebuild from the same raw files with the same engine.
- One PDF per question is the official setup, and the 25-doc corpus keeps it
  faithful: retrieval runs over the whole 25-doc DB, and the `cited file ==
  doc_id` rate measures how often the lane finds the right document.
- Docs-only mode: no web, no supplement. Since ticket 276 the default lane is
  **faithful** (`--lane-mode faithful`): the lane also gets production's
  `catalog` (the corpus file names), `file_has` (the whole-file token check,
  fail-open as `agent_server._file_has`) and the one **fallback pass**
  (`allow_fallback=True`) — the same wiring as `agent_server._ask_docs`.
  `--lane-mode bare` keeps the 272/273 harness (no catalog/file_has/fallback);
  the 272/273 dev numbers (tag `dev`, 12.9% headline) were bare, so they
  **understate the lane** — the faithful re-baseline (tag `dev-faithful`, ticket
  276) is the baseline every 269 arm and later fix must be compared against.
- The official scoring rules are vendored verbatim (Apache-2.0, do not edit); the
  only adaptation is the extractor model/prompt-format (JSON out), which is why
  the 50-row calibration sheet exists before any number is trusted.

## score_clean: the shadow diagnostic metric (ticket 278)

The Reconvene E review (section 2) found that part of the gap is the harness,
the extractor and upstream gold errors — not the lane. `score_clean` is a
**shadow** metric in `scripts/mmlongdoc_score_clean.py`, a **wrapper** around
the vendored official rules (`scripts/mmlongdoc_eval_score.py` stays
byte-identical; its sha256 is pinned in
`tests/test_mmlongdoc_score_clean.py` so an accidental edit fails CI). The
official score is always reported first; score_clean is reported **next to**
it, never replacing it, and it keeps the official denominators so the two
numbers stay comparable.

- **Rules** (each named after the row that motivated it): `unit_comma_strip`
  (q1022: currency and thousands separators stripped before the numeric
  compare; unit words compared SCALE-AWARE and a bare % scored with the
  official percent semantics, tickets 321/321b, see the paragraphs below),
  `acronym_parens` (q0996: "NTIC" matches
  "… (NTIC)"), `x_times` (q0985: U+00D7 and "x" normalized), `assignment_match`
  (q1060: lists matched order-insensitively by best-pair assignment; a
  per-item 1.0 requires exact contiguous word containment with only explicit
  safe suffix/prefix tokens as the delta — ticket 321), `float_list_tolerance`
  (q0642: number lists matched with rel_tol 0.01, scale-aware — ticket 321).
  A row no rule touches scores exactly the official value; the per-row
  `clean_rules` list records which rules fired.
- **Gold overrides** (`eval/mmlongdoc/gold_overrides.json`, versioned, every
  entry carries a `reason` and a `source`): the upstream gold errors the review
  found — `corrected_gold` for q0380 (100× lac error), q0822 (cities listed as
  counties), q0936 (the "Mircosoft" typo); `exclude` for q1084 (corrupted row:
  AMCOR asked on a Best Buy file); `disputed` for q1016/q1017 (Costco debt
  definition). Excluded/disputed rows contribute 0.0 to the clean numerator and
  stay in the denominator, and are listed in the report — the review's own
  flip arithmetic (+1.2 to +2.4 pp strict, +3.8 to +6.2 pp with the gold
  errors) uses this same denominator.
- **The reported numbers**: the official headline (unchanged), `score_clean
  strict` (the normalization rules only, no gold overrides) and `score_clean`
  (rules + the versioned overrides), with the flipped rows and their rules.
- **Unanswerable strata** (diagnostic partition, first match wins; the
  `zero_chunk_pdf` set is the corpus docs with no text chunks, read from the
  DB via `score --db`): `clean_refusal` (the model said not answerable after
  the lane actually ran — `calls > 0`, carried from the run row; the headline
  unanswerable accuracy), `produced_nothing` (ticket 321: the lane produced
  nothing, `calls == 0`), `zero_chunk_pdf` (the gold document has no text in
  the DB — structural), `timeout_or_error` (status error/timeout or no answer
  line), `answered` (a genuine miss). The non-refusal strata are reported
  beside the headline, never folded into it.
- **`--doc-scoped`** (run + score, ticket 278): the official task is one PDF
  per question, so a doc-scoped run restricts every question's retrieval to
  its gold document (the shared-corpus run stays the default; the doc-scoped
  view is computed for every scored run and printed as its own table with
  `score --doc-scoped`, keeping only rows whose answer came from the
  question's own document).
- **The run rows** additionally log, when present: `rejected`
  (`DocResult.rejected`), `calc`, `answerer`, `thinking`, `tokens_in`,
  `tokens_out`, `budget_s`; and the score header prints the run's **real**
  answerer/extractor/model (read from the rows; Gemini rows say Gemini with
  the model and thinking level) instead of a hardcoded backend.

**Ticket 321 (trustworthy shadow metric, critique A6 / flaw 5)**: the two
numeric-crediting rules became scale-aware and conservative — the old
strip-without-scaling let 1000× errors pass (the vendored official rules stay
byte-identical; only the shadow metric changed). `unit_comma_strip` now
compares AFTER parsing the trailing unit word (thousand/million/billion/
trillion/crore/lakh/lac): a unit word on both sides requires the SAME unit
(`41 billion` ≠ `41 million`, `5 lakh` ≠ `5 crore`), a unit word on exactly
one side credits only when the numbers agree after SCALING the marked side
(`$41,190 million` = 4.119e10 must NOT match 41190, while `5 million` ==
`5000000`), and a unit word on one side and a % on the other is never
equal. A bare trailing % is NOT a scale marker (ticket 321b, below):
percent rows score with the official percent semantics exactly (`3%` ==
`3` == `0.03`); the official headline is never touched. `assignment_match`
no longer credits any 4+-char
word-boundary substring at 1.0: a per-item 1.0 requires the shorter item to
be an exact contiguous word run inside the longer, with only explicit safe
suffix/prefix tokens (legal/geographic suffixes like `County`/`Inc.`/`Ltd`,
plus list-number tokens) as the delta and ≥80% coverage of the longer's
non-safe tokens. The refusal stratum split by the lane's `calls`
(`clean_refusal` vs `produced_nothing`) is described in the strata bullet
above. Before extraction the wholedoc lane's citation lead on spoken answers
(`As per <file>: `, `From your <stem> document:`) is stripped — the raw
spoken line stays in the run/score record — so the short-verbatim shortcut
and the extractor see the answer, not the lead. The new `sheet-grade`
subcommand emits `out/mmlongdoc/grade-40.md`: a seeded 40-row ANSWERED sample
(question, gold, spoken, the extracted answer, official + clean scores) with
an EMPTY `human:` line per row — the orchestrator grades, the script does
not. Re-scoring the four dev runs with the fixed scorer reusing the stored
extractions (official re-verified identical, 0 mismatches) drops the strict
headline — 2a 0.3732→0.3124, 301d 0.3610→0.3002, faithful 0.1900→0.1778,
gemini-low-full109 0.4372→0.4235 — and the rows that flip are the expected
ones: q1022 in all four runs (the A6 case: 4.119e10 ≠ 41190), the
`X%`-vs-`X` tightenings q0277/q0366/q1039 (2a/301d: the model spoke "3",
"2.4", "30.3" against gold "3%", "2.4%", "30.3%"; ticket 321b below
reverted these — the official counts them 1.0), and q1060 (2a/301d: the
near-verbatim list items no longer get substring credit — differences are a
leading article, parenthetical clauses and centers/center, not safe
suffixes). The direction is deliberately conservative: the clean metric no
longer over-credits scale errors, which is why those rows are exactly the
"partial" candidates for the 40-row human-grading sheet.

**Ticket 321b (the percent regression the hand grading caught)**: the
orchestrator graded the 40-row sheet by hand against the SPOKEN answer
(25 right / 13 wrong of 38 rows; q1016/q1017 excluded as disputed — the
labels are committed in `tests/fixtures/grade40_human_labels.json`). The
official score agreed with the human on 36/38 (kappa 0.89); the item-1
fixed clean agreed on only 34/38 (kappa 0.78) — WORSE than the official.
All three regressions were percent handling introduced by the item-1 fix:
q0277 (gold "3%", spoken "3"), q0366 (gold "2.4%", spoken "2.4%",
extracted "2.4") and q1039 (gold "30.3%", spoken "30.3%", extracted
"30.3") — the official scores the extracted answer 1.0 (its
`include_percentage` semantics count `3%` == `3` == `0.03`) while the
item-1 fix scaled the % side by 0.01 and scored them 0.0 clean. Fix: a
bare trailing % is no longer routed to the scale-aware comparison —
percent-only pairs take the plain official path, so the official percent
behaviour is restored exactly (identical normalised strings always score
1.0, `5%` != `50`), while the unit-word scale fix is kept (`41 billion`
!= `41 million`, `$41,190 million` != 41190, `5 million` != `0.05`):
percent and scale words are different families. Re-scoring the same four
runs (official re-verified identical, 0 mismatches) flips ONLY the three
percent rows (0.0 → 1.0): strict 2a 0.3124→0.349, 301d 0.3002→0.3368,
faithful 0.1778 and gemini-low-full109 0.4235 unchanged — and clean now
agrees with the human on 37/38 (kappa 0.94), above the official's 36/38.
The one remaining disagreement, q1060, is left as is: one of its spoken
items ("digital media content costs where revenue is recorded gross
(including video and music)") carries a bare trailing clause OUTSIDE
parentheses, and crediting "the gold item is a prefix of the spoken item"
would re-open exactly the substring-credit hole item 2 closed (the
"United States" vs "United States Steel" false positive). Committed tests
pin the three regression rows and their negatives, the property
`score_clean(s, s) == 1.0` over every gold value of the stored
dev-reader-2a rows, and the human-label agreement (clean >= official,
both against the committed labels).

## Retrieval file-match (ticket 279, wholedoc T2)

Ticket 279 added `DbIndex.doc_context` (whole-file context: full text with
`=== page N ===` markers when <= 450k chars, else an IDF-weighted 20-page window
that pins financial-statement pages on ratio/amount cues) and fixed
`_build_match_query` (drops answer-format boilerplate terms, expands `FY20XX` to
the year + "fiscal", guards the no-terms case). `doc_context` ranks files
file-level (best-chunk BM25 + corpus-IDF coverage of the distinct question terms
+ IDF-weighted filename overlap) instead of `file_context`'s single-top-chunk
first-hit order (F23). Measured on the 109 dev questions against
`out/mmlongdoc/corpus25/corpus.db` (free, lexical only): top-file
`file_matches_doc_id` is 58/109 with `file_context` unchanged-vs-baseline (the
old first-hit code scored 59; one row, q0140, moved because "list" is now
boilerplate) and **69/109 with `doc_context`** — all 11 gains, zero of
`file_context`'s 58 matches lost. The remaining misses are dominated by
out-of-scope vision rows and rows whose key term is absent from the extracted
text entirely (e.g. "HAQ", "Shopee", "URL", the "Netfilx" typo have df=0), so
the >= 72/106 target is not met by lexical retrieval alone. All five 10-Ks load
through `doc_context`: four whole (265k–359k chars, 72–85 page markers) and
NIKE (502k) as the 20-page window in page order.

## The wholedoc lane (ticket 280, wholedoc T3)

`--lane-mode wholedoc` answers each question with the **whole-file single-call
reader** (`voice_pipeline.doc_reader.read_documents`) over `DbIndex.doc_context`
(ticket 279's retrieval, now exposed as the `doc_context` MCP tool next to
`file_context`): ONE model call on the whole document text (the `### FILE:
<name>` header + `=== page N ===` markers, the document wrapped in
`<untrusted_document>` with directive lines stripped, a `[Now: ...]` line from
the turn's clock), and **soft verification only** — the cited `file` must be a
corpus file (`file_known`), else an honest miss; the quote is checked
informationally (`quote_found`, never a veto) and `cited_pages` rides on the
result for the logs. There is no `catalog`/`file_has`/fallback pass (those are
the legacy lane's), and the reader returns the SAME `DocResult`
(`ask_documents.DocResult`) so `agent_server`'s miss path, the web fallback,
`_docs_miss_turn` and the sufficiency/supplement code are unchanged. The reader
passes `thinking` LOW (MEDIUM when the question carries a calculation cue:
ratio, percent, change, difference, average, total, per, margin, turnover,
growth) and `max_output_tokens` 1500; for Qwen the bench raises the relay's
`max_tokens` to that cap. In production the lane is behind the `DOC_LANE` flag
(`agent_server.py`, default `"legacy"`, the checked `ask_documents` path,
unchanged; `--doc-lane legacy|wholedoc` or `$DOC_LANE` to switch), so the
`wholedoc` bench rows reproduce exactly what `agent_server` does with
`DOC_LANE=wholedoc`. Run/score it the same way as the other lanes (tag it
distinctly, e.g. `--tag dev-reader`): `uv run python
../scripts/bench_mmlongdoc.py run --split dev --tag dev-reader --lane-mode
wholedoc`, then `score --tag dev-reader`; rows carry `lane_mode: wholedoc`.

## Wholedoc step narration (ticket 290)

The wholedoc turn takes 1.5 s (one read) to 5 s or more, and the dead air in
that window is a UX problem, so `agent_server` can now speak short, TRUE
narration while the single read is still running (off by default;
`DOC_NARRATION=1` / `--doc-narration`, and only with `DOC_LANE=wholedoc`):
line 1 at 1.2 s says "Checking <title>." (the file card's title, falling back
to the file stem, then "your documents"; no model call), and at most one
second line when a real step event arrives (`second_file` / `verify` /
`compute`, 3 phrasings per kind rotated by a per-session counter); a line is
never spoken once the answer is ready, never states a content fact, and is
dropped if it would overlap or race the answer. The bench measures the effect
without a second model call: `run --lane-mode wholedoc` records each row's
`t_answer_s` (the measured turn time) plus the **simulated** `narration_lines`
/ `t_first_audio_s` (the same pure `doc_narration.schedule` the live narrator
runs, replayed against the measured duration and step events), and `score`
prints p50/p95 of `t_first_audio_s` next to `t_answer_s` plus the share of
rows that would have narrated (the JSON report's `latency` block; rows of the
other lanes and of runs that predate the ticket carry none of the fields and
are scored exactly as before).

## OCR corpus variant (ticket 301 / 301b, OCR O-1)

The 25-doc corpus can be ingested with `--ocr` into
`out/mmlongdoc/corpus25-ocr-o1/corpus.db` (out/, never committed). Before O-1,
`extract_image_bytes` re-rendered the whole page at 72 dpi and re-OCR'd it
once per embedded `pdf_image`, so a page with 22 embedded images produced 22
identical (file, page, text) chunks: corpus25-ocr ended with 1,230 OCR chunks
of which only 655 are distinct (file, page, text), 531,844 of 849,406 chars
(62.6%) being exact duplicates. O-1 crops each embedded object out of one
cached 200-dpi page render (one open `PdfDocument` per file, per-page render
LRU; the old whole-page render stays only as a fallback when the object's
bounds cannot be resolved). The crop is padded page-relative (2% of page
width sideways, 2% above, 4% below) so the figure caption line is inside the
crop — measured on the corpus, captions sit 3–34 pt from the image bounds,
which an image-relative 2% pad missed. On top (301b), a page whose native
text is sparse (<1500 chars) and carries a non-logo figure image — or whose
images cover >=50% of the page — gets ONE whole-page 200-dpi OCR (kind
`pdf_page`, 81 such pages on corpus25) instead of N crops, because captions
and inter-figure text outside the object bounds (e.g. 2305.13186v3 p.24
"Figure 11:" ~206 pt below the nearest image) are structurally invisible to
crops. `list_pdf_images` stops listing logo images (identical content on 3+
pages), images under 8% of the page area, and objects whose rendered short
side is under 150 px; identical same-page OCR text is deduped in the
`OcrSession`, and RapidOCR's detector runs with `Det.limit_type="max"`
(downscale only — small crops are no longer upscaled). Rebuilding corpus25
with `--ocr` now yields 522 OCR chunks over 387 distinct (file, page) pages
(464 s self-reported, ~8 min, vs the pre-O-1 12 min) with **zero**
exact-duplicate (file, page, text) rows and 320,547 OCR chars (all distinct;
the pre-O-1 DB stored 849,406 chars of which 531,844 — 62.6% — belonged to
duplicate rows); the two scanned decks keep their coverage
(digitalmeasurementframework 244 chunks, indonesiamobile 45). The wholedoc-
lane dev run against the final DB (tag `dev-reader-301d`) vs
`dev-reader-2a`: headline official 0.3246 (2a 0.3368), AnsAcc_clean 0.362
(2a 0.3864), WAR_clean 0.1415 (2a 0.1226), unanswerable 24/24 (2a 22/24).
Row level: fixes q0273, q0392 (2a answered, now refuse); new wrongs
q0304 (gold 10, answers 14 — the appendix figure pages are now whole-page
OCR'd exactly as in 2a and all ten "Figure N:" captions are in the context,
so this is a model counting flip, not a context gap), q0822 (a corrected-gold
override row: answers one extra county, Henderson, that the doc mentions
once), q0994 and q1070 (2a refused, the O-1 build answers wrong — q0994's
evidence pages p.62–66 have LESS OCR in the O-1 build, 15,457 → 4,158 chars,
and q1070's evidence page has none in either DB; reader
context-composition flips, not lost evidence). Of the six rows recovered
from 1b to 2a, five hold (q0251, q0277, q0364, q0366, q0375); q0304 is lost.
The page-level fallback costs one row vs the crop-only build (q0713, gold
13: the crop-only build answered from the WRONG file, 2305.13186v3, and got
lucky at 1.0; the final build — like 2a — selects no file and refuses).
**The gate (beat/equal 2a with WAR_clean <= 12%) is not met** — the
remaining deltas are consistent model-behavior flips, not duplicate/content
defects: the three O-1 builds (dev-reader-301b/301c/301d) differ from each
other on only two rows (q0713, q1025 — build/extractor noise, and q1025
matches 2a in the final build).

## Crash-safe, resumable OCR (ticket 302, OCR O-2)

The O-1 OCR phase (~8 min on corpus25) was the long pole of a `--ocr` ingest
and was not crash-safe: OCR chunks were buffered in RAM and committed only at
the end of the phase, so a power cut during OCR left the DB with no usable
OCR state, and a deadline stop marked its leftover images `skipped` (never
retried). O-2 commits each file's finished OCR work (chunks, FTS5 rows,
`files.n_chunks`/`status`, the file card, the image note, the `ord`
renumber) as one atomic commit the moment that file completes, so a crash or
a deadline stop on a later file cannot lose earlier work; a deadline
(`--ocr-deadline-min`, now fractional minutes) leaves the remaining images
`status='pending'` (never `skipped`) with `meta ocr_complete='0'`, and the
next `--ocr` run resumes them through the existing pending-images path. The
per-file queue is priority-ordered — files with zero text chunks first, then
`pdf_scan_page`, then `pdf_image`/media — and the incremental-reuse path no
longer zeroes `chunk.ocr_confidence` (it re-wrote the stored value as NULL,
losing the recorded per-line confidence). Measured on corpus25 (25 PDFs,
RapidOCR, this node): one uninterrupted `--ocr` run took 449 s (387 images
read, 2 skipped, 7 unread; 4,135 chunks, 522 OCR); a run stopped by a
1-minute OCR deadline took 81 s — the deadline landed inside the first
(zero-chunk) file, so its ~65 in-flight reads rolled back atomically (0 OCR
chunks committed, all 393 images still `pending`) and the resume run
re-OCR'd the corpus (387 read, 432 s); total 513 s vs 449 s uninterrupted,
the ~64 s delta being the in-flight file redone, which a longer deadline
would have preserved as committed files. The resumed DB equals the
uninterrupted run exactly: 4,135 chunks (522 OCR), the same sha256 set of
chunk texts, the same per-file OCR counts, the same image statuses, and the
same `ocr_confidence` distribution (522 values, 0.815–1.000). (`.zip` member
streaming and the persistent per-hash OCR cache are a later ticket, out of
O-2 scope.)

## Page-level OCR set and sweep (ticket 303, OCR O-3)

A free (offline, $0) page-level OCR test set plus sweep harness for choosing
the engine / dpi / det-limit / word-box settings for the laptop and Pi 4
lanes, built exactly as OCR-REVIEW-NEON §7-O-3 / §4.3 prescribes.
`eval/mmlongdoc/ocr_pages.jsonl` (committed; 145 rows; generated by
`eval/mmlongdoc/make_ocr_pages.py`, page PNGs pre-rendered under
`out/mmlongdoc/ocr_pages_pngs/`, never committed) = 60 born-digital pages
(native pypdfium2 text as truth, PNGs at 150+200 dpi), 35 gold-evidence pages
(FOUND-BOTH rows of `out/mmlongdoc/extraction-dev.jsonl`, de-duplicated per
(doc, gold); gold matching reuses the ticket-275 normaliser from
`scripts/bench_mmlongdoc_extraction.py`, not reimplemented), 30 real scanned
pages (keyed with the local Qwen relay and cross-corroborated against
RapidOCR — 29/30 keyed by the relay, one page (afe620b9 p3) keyed from the
RapidOCR read of the same PNG, flagged in its `key_note`; pages with
unreliable keying carry short `must_contain` and say so), and 20 PIL-
synthetic degraded pages (rotate90 ×2, rotate180, skew ×2, dark-inverted ×5,
JPEG q=35+blur ×5, Taglish/currency ₱ ×5). `scripts/bench_ocr_pages.py`
sweeps a config matrix (engine × dpi{150,200} × det `limit_side_len`
{736,960,1280} × `limit_type`{max,min} × `return_word_box`) over the set with
`taskset -c 0-3` and reports CER (strict, plus CER-F with typographic
folding — superscripts/curly quotes/dashes/nbsp — and CER-UF order-free, so
2-column pages do not saturate the metric; exact Myers bit-parallel distance,
4000-char truncation), WER, number recall, gold-string recall, table-row
score, glued-token rate, p50/p90 s/page and peak RSS, writing
`out/mmlongdoc/ocr_pages_sweep.json`/`.md` (plus `_min` for the landmine
leg; never committed). 2026-12-01 results (PP-OCRv6 **small** — the only
model in the offline venv; tesseract is not installed, so its leg is skipped
and recorded as such; PP-OCRv6 tiny/medium and en_PP-OCRv5_rec_mobile are
not downloadable offline): the det `limit_side_len` is the main lever
(composite 0.658→0.680, CER-UF 0.111→0.086, number recall 0.845→0.890 for
736→1280 at +40% s/page); 200 dpi is at least as good as 150 dpi at every
limit; `return_word_box` changes none of the line-text metrics, so it stays
off unless O-4's row rebuild needs word boxes. **Recommended laptop config:**
rapidocr PP-OCRv6 small, dpi 200, `limit_side_len 1280`, `limit_type "max"`,
no word box — composite 0.679, p90 3.9 s/page (`limit_type "min"` @960
measures the best composite, 0.684, at p90 5.1 s: on whole pages "min" only
produces a LARGER det input than "max" at the same number, so ticket 301's
upscale landmine — which fires on small crops — does not apply here).
**Recommended Pi 4 projection** (laptop s/page ×4 per-core gap, sensitivity
×6): dpi 200, `limit_side_len 960`, `limit_type "max"`, no word box —
composite 0.675, p90 3.5 s laptop → 14.2 s (×4) / 21.2 s (×6), under the
25 s target with margin at ×6; the ×4 projection holds for every swept
config (max p90 5.1 s ×4 = 20.4 s). Interpretation notes: strict CER (~0.40)
vs CER-UF (~0.09) — the gap is dominated by 2-column reading order (PDF
content-stream order ≠ visual order on the arXiv-style pages) and by the
rotated synthetic pages (RapidOCR does not read 90°/180° text — O-4's
rotation-retry scope); the table-row score is flat 0.24 across ALL configs
(cells split onto separate lines — O-4's row-rebuild scope); scan-subset
gold-string recall is 88% (154/174) and the gold subset 71% (25/35).

## Lane baselines on the sealed sets (ticket 330)

`scripts/bench_baselines.py` measures the legacy document lane (the
production-faithful `ask_documents`: the catalog, the whole-file `file_has`
token check and the one fallback pass — exactly the `--lane-mode faithful`
wiring) against the whole-document lane (`doc_reader.read_documents` over
`DbIndex.doc_context` — exactly the `--lane-mode wholedoc` wiring), docs-only
(no web, no supplement), with the local Qwen relay as the answerer
(Qwen/Qwen3.8-27B, temperature 0, 60 s budget per question). The runner
verifies BOTH sealed sha256 sums first and refuses to run on a mismatch. This
ticket only MEASURES: no tuning on the sealed sets, no prompt edits, no lane
changes.

Sets and corpora (item 1; no OCR, the same `voice_agent.rag.ingest` as the
bench):

- rep40 (`eval/me4_rep40.jsonl`, sealed): the doc strata only — office 10,
  sheet_math 5, html_md 5, unanswerable 6 (26 rows; the combo and web rows need
  the agent server and are measured by ticket 331). Stand-in 387-file corpus
  (`/tmp/zz240/rep40/corpus`) ingested into `out/baselines/standin/corpus.db`:
  370/371 files ok (the one failure is the DELIBERATE `edge/corrupt.pdf`; 11
  unsupported `.json`/`.odt`/`.eml` edge files are recorded), 12,945 chunks.
- disjoint60 (`eval/mmlongdoc/disjoint60.jsonl`, sealed): 60 doc-disjoint rows
  (50 in-scope answerable / 10 unanswerable / 0 out-of-scope vision); the 46
  doc_ids' PDFs copied from `~/bench_data/mmlongdoc/documents/` and ingested
  into `out/baselines/disjoint/corpus.db`: 46/46 ok, 6,522 chunks.

Scoring: rep40 rows are judged with ONE Qwen call per spoken answer
(temperature 0, JSON `right|wrong|abstain`) given question, gold, gold_alt and
the grader notes — on the unanswerable rows an honest refusal is right and any
answer is wrong — with a mechanical string check (normalised gold/gold_alt
containment; numbers within a 1% tolerance) as the second signal; judge vs
mechanical disagreements are reported. disjoint60 runs through
`bench_mmlongdoc.py`'s new `--questions` flag and is scored with the vendored
OFFICIAL rules plus score_clean (the fixed one; the official number stays the
headline).

Results (2026-12-02, local Qwen relay; seals `bce3ffa9…` / `1254d8cd…` verified
before the run):

rep40 — the doc strata (20 answerable + 6 unanswerable):

| metric | legacy | wholedoc |
| :--- | ---: | ---: |
| answered-right (of 20) | 15 | 15 |
| answered-wrong (confidently wrong) | 0 | 1 |
| abstained on answerable | 5 | 4 |
| unanswerable handled right (of 6) | 6 | 6 |
| WAR = (wrong + answered unans) / rows | 0 | 0.0385 |
| AnsAcc = right / answerable rows | 0.75 | 0.75 |
| Utility = AnsAcc − 1.5·WAR (pts) | 75.0 | 69.2 |
| accuracy over all 26 (Wilson 95%) | 0.8077 [0.621, 0.915] | 0.8077 [0.621, 0.915] |
| mechanical check pass (of 20 answerable) | 13 | 14 |
| mean calls / seconds per question | 1.538 / 4.365 | 1 / 2.104 |
| tokens in / out | 326,159 / 3,785 | 99,070 / 2,247 |

Paired difference (McNemar): b=1 (legacy right / wholedoc not), c=1 (wholedoc
right / legacy not) — the lanes flip one row each way: rep-002 (legacy right
"8.32", wholedoc abstained) and rep-034 (legacy abstained, wholedoc right
"1.58 m"). Wholedoc's single confidently-wrong row is rep-027 (sheet_math: it
states "2.68" from under5_mortality.xlsx; legacy abstained). Judge/mechanical
disagreements: rep-025 and rep-033 (both judged right, the mechanical check
missed).

disjoint60 — the 60 doc-disjoint rows (official rules + score_clean):

| metric | legacy | wholedoc |
| :--- | ---: | ---: |
| answered | 15 | 24 |
| answered-right (official) | 9 | 13 |
| answered-wrong (official) | 5 | 9 |
| abstained on answerable | 35 | 26 |
| unanswerable handled right (of 10) | 10 | 10 |
| WAR (official) | 0.0833 | 0.15 |
| AnsAcc (in-scope answerable, official) | 0.18 | 0.26 |
| Utility (official, pts) | 5.5 | 3.5 |
| WAR / Utility (clean, pts) | 0.0833 / 5.5 | 0.1333 / 8.0 |
| accuracy over all 60 (Wilson 95%) | 0.3167 [0.213, 0.442] | 0.3833 [0.271, 0.510] |
| AnsAcc Wilson 95% | [0.098, 0.308] | [0.159, 0.396] |
| mean calls / seconds per question | 1.817 / 3.76 | 1 / 4.341 |
| tokens in / out | 448,390 / 7,935 | 1,724,658 / 4,797 |

Paired difference (McNemar): b=3, c=7, exact p=0.3438 — the direction favors
wholedoc (it wins 7 rows legacy abstained on — q1012, q0109, q0680, q0105,
q0223, q0190, q0656 — and legacy wins 3, incl. q0436 and q0088 where wholedoc
lost points and q0001 where wholedoc answered the wrong group). Two
caveats, said plainly: q0436 is a comma artifact — wholedoc says "71,980"
(gold "71980"), which the official Int rule scores 0.0 but score_clean
corrects to 1.0, so wholedoc's official WAR/Utility is inflated by it; and
q0001 is the one row where wholedoc got something WRONG that legacy got right
("Foreign born Latinos" vs "Latinos interviewed by cellphone").

Plain verdict (the independent review's rule: if the whole-document lane does
worse, say so plainly — it is not hidden in averages):

- rep40 doc strata: a TIE on accuracy — both lanes 15/20 (0.75) and the paired
  flips are one-for-one. Legacy wins WAR and Utility (0 / 75.0 vs 0.0385 /
  69.2 pts) because wholedoc confidently got rep-027 wrong where legacy
  abstained. Wholedoc is ~2× faster (2.1 s vs 4.4 s per question) and uses a
  third of the input tokens (one call per question, no fallback pass).
- disjoint60: wholedoc answers more (24 vs 15) and is more accurate on the
  answerable rows (AnsAcc 0.26 vs 0.18; McNemar favors it, not significant at
  p=0.34). Legacy has the LOWER wrong-answer rate (WAR 0.083 vs 0.15) and wins
  the official Utility narrowly (5.5 vs 3.5 pts); with score_clean (the fixed
  scorer) the Utility favors wholedoc (8.0 vs 5.5). So on this set the
  whole-document lane is the better ANSWERER and the more reckless one — it
  trades abstentions for confident wrong answers, and the official metric
  charges that trade at 1.5×.
- Unanswerable handling: no degradation in either lane (rep40 6/6, disjoint60
  10/10 on both).
- Full tables, both spoken answers for every differing row and the per-row
  metrics: `out/baselines/BASELINES.md` and `out/baselines/baseline-<set>-<lane>.json`
  (run artifacts, never committed).

## The ticket-331 compound gate, measured (2026-12-02)

A free (offline, $0) measurement of the ticket-331 compound gate over the sealed
rep40 set (hash-verified before reading) and the four pi-check stand-in combos: the
real split path with Qwen (Qwen/Qwen3.8-27B) as the split model — the lane's own relay
request (the sufficiency_eval JSON payload, the JSON-only suffix, the split's
SPLIT_SCHEMA) — the document half in the real wholedoc lane (doc_reader.read_documents
over DbIndex.doc_context) against ticket 330's stand-in corpus
(out/baselines/standin/corpus.db, 370 ok files, used read-only), and the web half a fake
that returns each row's stable web fact (the sealed rep40 web_fact field / the stand-in
expected facts). Result: the gate fired on 8/8 rep40 combo rows and 3/3 compound stand-ins
(dw-1, dw-2, dw-4; the doc-only dw-3 correctly fired nothing), with exactly one split call
per fired turn and zero false triggers over all 16 web (6) and office (10) rows — no split
call, no latency, on any of them. Both halves spoken: 3/8 of the rep40 combos (target ≥6)
and 1/4 of the stand-ins (target ≥3): rep-004 ("As per Favrile_glass.txt: 1892. The Wright
brothers' first powered flight was 17 December 1903."), rep-017 ("As per
Maria_McAneny.docx: Scotland. Edinburgh is the capital of Scotland."), rep-019 ("As per
New_Bedford_Museum_of_Glass.html: 1870. The Statue of Liberty was dedicated on 28 October
1886.") and dw-1 ("As per depot_roster.xls: Survey. The web names the current prime
minister of Japan."). The failing combos, plainly: rep-006 split correctly (doc_then_web)
and the document lane produced the right answer ("166 years old", Alexander_Wade_House.html,
calc 2026−1860), but ticket 281's L1B arithmetic guard vetoed it (calc_operand_absent — the
current-year operand is not in the document; existing lane behaviour, out of ticket 331's
scope — and the 247 join speaks the two halves' sentences, never the gold difference "29
years"); rep-022, rep-023, rep-024 and rep-037 (the referential chains — the document's
value feeds the web question: "…USS Lyon launched before or after the Pearl Harbor
attack?", "…the fall of the Berlin Wall…", "…the Panchalimedu hill station…", "…Vujkovic
won … in a certain city; which country is that city the capital of?") were judged kind
"single" by the split model, which sees the question but not the corpus, so after the one
paid split the turn fell through unchanged (existing behaviour); dw-4 ("What's Kenya's
life expectancy and the name of its capital?") was likewise judged "single" by the split
(stable across repeated calls); and dw-2 split correctly ("Which country in my population
table has the smallest 2020 value?" → "What is the capital of {doc}?") but the document
half timed out the 6 s document budget (a whole-table minimum), so the {doc} placeholder
could not be filled and the compound answer stood down. In short: the ticket-331 gate is
verified (0 false triggers, fires on every cued combo, one split per turn, no cost on
pure single-lane rows), while the both-halves target is missed by pre-existing upstream
behaviour — the split model's single verdicts on referential chains, the L1B
calc-operand guard, and the document turn budget — none of which ticket 331's files touch.

Ticket 332 addresses the first two upstream defects without touching the gate, retrieval, or budget: `doc_reader.l1b_guard` now receives the turn's injected `now` clock from `read_documents` and exempts the current year (plus current month/day numbers in date-difference expressions) while continuing to veto absent or stale-year operands; and `compound.SYSTEM` adds explicit referential-chain (`{doc}`) and document-vs-public-fact comparison rules alongside new invented-entity examples so those combos are not misclassified as `single`.

## The committed combo benchmark (ticket 333, 2026-12-02)

Ticket 331's throwaway measurement is now a committed, repeatable harness: `scripts/bench_combos.py --set dev|stand-in|sealed --lane wholedoc|legacy`. Per row it is exactly ticket 331's measurement: ONE real split call (the split's SYSTEM prompt and SPLIT_SCHEMA, the document lane's own Qwen relay request, the production 2 s split budget) followed by the end-to-end `compound.answer` on a fake server: the document half is the REAL wholedoc lane (`doc_reader.read_documents` over `DbIndex.doc_context`, 6 s document budget, 7 s compound total — the production constants; no lane code touched), and the web is a fake that returns the row's stable web fact (the dev/sealed `web_fact` field, the stand-in pi-check `expected` text; for a placeholder chain the fake receives the `{doc}`-substituted question and returns that fact). Recorded per row: the predicted kind, the split's doc/web questions, the doc status, the spoken text, the split-call count, the seconds and the STRICT both-halves verdict (the document lane's spoken sentence AND the web fact both present in the final text — hedge tails and DOCS_DONT_SAY leads never count). Metrics per set: kind accuracy, the strict both-halves rate, the false-trigger count on the 'single' rows (a trigger = a non-single split verdict that speaks a web half; must be 0) and mean seconds. Offline tests: `tests/test_bench_combos_333.py` (the sealed guard — no flag, a second run, a hash mismatch, all before any relay/corpus/model work — the metrics arithmetic, the strict check, the stratum filter, and the split-call counting including a call abandoned by the split's timeout). The stand-in corpus DB was not in this worktree, so it was built from /tmp/zz240/rep40/corpus with ticket 330's no-OCR ingest (`voice_agent.rag.ingest`, main venv — the Qwen pipeline venv lacks lxml/pypdf/openpyxl/python-pptx): 370 ok files plus the intentional edge files, the same corpus as tickets 330/331. Every run is the local Qwen relay only (free; the web is the fake); the lane clock is 2026-11-28 12:00 Manila. Full tables and per-row detail (raw split replies, web queries, spoken bits): `out/combos/` (run artifacts, never committed).

### dev (15 rows, unsealed) — wholedoc

Kind accuracy 6/15 (0.4); both halves (strict) 9/13 (0.6923); false triggers on the 2 single rows: 0; mean 1.919 s; one split call per turn, 15/15.

| id | expected | predicted | kind | doc Q | web Q | doc | spoken | both | FT | s |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :---: | :---: | ---: |
| dc-001 | doc_and_web | single | ✗ | “” | “” | — | “” | ✗ | — | 0.458 |
| dc-002 | doc_vs_web | doc_and_web | ✗ | “What is the area of the Swiss municipality of Blonay according to my notes?” | “What is the area of Monaco?” | accepted | “As per Blonay.md: 16.1 square kilometers (6.2 mi2). Monaco about 2.02 km2 (https://en.wikipedia.org/wiki/Monaco)” | ✓ | — | 2.945 |
| dc-003 | single | single | ✓ | “” | “” | — | “” | ✗ | — | 0.457 |
| dc-004 | doc_then_web | doc_and_web | ✗ | “Who was the general who became Taiwan's premier in 2000?” | “When was the Empire State Building finished?” | accepted | “As per Tang_Fei.html: Tang Fei. Empire State Building completed 1931 (https://en.wikipedia.org/wiki/Empire_State_Building)” | ✓ | — | 3.278 |
| dc-005 | doc_then_web | doc_then_web | ✓ | “In which year was the newest provincial capital in Argentina founded?” | “Which war between Russia and Japan began in {doc}?” | accepted | “As per Neuqu_n.md: 1904. Russo-Japanese War began 1904 (https://en.wikipedia.org/wiki/Russo-Japanese_War)” | ✓ | — | 2.417 |
| dc-006 | doc_vs_web | doc_and_web | ✗ | “What is the hill station's height in my notes?” | “How tall is the Burj Khalifa?” | accepted | “As per Panchalimedu.md: 3,080 ft (940 m). Burj Khalifa 828 m (https://en.wikipedia.org/wiki/Burj_Khalifa)” | ✓ | — | 2.757 |
| dc-007 | single | single | ✓ | “” | “” | — | “” | ✗ | — | 0.442 |
| dc-008 | doc_then_web | doc_then_web | ✓ | “In what year was the Detroit theatre in my notes built?” | “Who discovered penicillin in {doc}?” | accepted | “As per Music_Hall_Center_for_the_Performing_Arts.html: 1928. Fleming discovered penicillin in 1928 (https://en.wikipedia.org/wiki/Penicillin)” | ✓ | — | 2.53 |
| dc-009 | doc_vs_web | doc_and_web | ✗ | “How many years before the Norman conquest of England did my notes say the Picts were converted to Christianity?” | “When was the Norman conquest of England?” | accepted | “As per Brechin_Monastery.html: The document states the Picts converted to Christianity in 560, but does not state the date of the Norman conquest of England.. Battle of Hastings 1…” | ✓ | — | 2.897 |
| dc-010 | doc_then_web | single | ✗ | “” | “” | — | “” | ✗ | — | 0.569 |
| dc-012 | doc_then_web | single | ✗ | “” | “” | — | “” | ✗ | — | 0.443 |
| dc-013 | doc_vs_web | doc_then_web | ✗ | “When was the Detroit theatre in my notes built?” | “How many years after the Wright brothers first flew was {doc} built?” | accepted | “As per Music_Hall_Center_for_the_Performing_Arts.html: 1928. Wright brothers flew 17 Dec 1903 (https://en.wikipedia.org/wiki/Wright_Flyer)” | ✓ | — | 2.674 |
| dc-014 | doc_then_web | single | ✗ | “” | “” | — | “” | ✗ | — | 0.569 |
| dc-015 | doc_then_web | doc_then_web | ✓ | “In what year was the writer of the Lion musical born?” | “Which country hosted the World Cup in {doc}?” | accepted | “As per Benjamin_Scheuer.md: 1982. 1982 FIFA World Cup hosted by Spain (https://en.wikipedia.org/wiki/1982_FIFA_World_Cup)” | ✓ | — | 3.271 |
| dc-016 | doc_and_web | doc_and_web | ✓ | “What population did the 2022 census give Neuquén, per my documents?” | “What is the capital of Canada?” | accepted | “As per Neuqu_n.html: 287,787. Ottawa (https://en.wikipedia.org/wiki/Ottawa)” | ✓ | — | 3.079 |

The four rows still failing are all split misclassifications, not lane failures: dc-001, dc-010, dc-012 and dc-014 were judged `single` by the split model and the turn fell through with the existing miss answer. The common thread: a compound question that never names the user's documents, where the split model — which sees the question but not the corpus — can resolve the document-side entity from general knowledge (who founded Relativity Space, which Indian state Panchalimedu is in, the founding year of a provincial capital, a writer's birth year) and answers everything from the web. Ticket 332's referential-chain rule fixed the chains whose document half is a genuine document reference (dc-005/008/013/015 now fire, both halves spoken), and the kind label is off on the compare rows (doc_vs_web vs doc_and_web / doc_then_web) though both halves are still spoken. Note the split verdict on dc-005 was flaky across dev runs (relay temperature 0, single ↔ doc_then_web), so dev numbers are per-run, not averaged.

### stand-in (4 rows, unsealed) — wholedoc

Kind accuracy 3/4 (0.75); both halves (strict) 1/3 (0.3333); false triggers on the 1 single row: 0; mean 1.354 s; 4/4 split calls.

| id | expected | predicted | kind | doc Q | web Q | doc | spoken | both | FT | s |
| :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :---: | :---: | ---: |
| dw-1 | doc_and_web | doc_and_web | ✓ | “Which department does Alder Voss work in?” | “Who is the current prime minister of Japan?” | accepted | “As per depot_roster.xls: Survey. Survey; the web names the current PM (verify live)” | ✓ | — | 2.093 |
| dw-2 | doc_then_web | doc_then_web | ✓ | “Which country in my population table has the smallest 2020 value?” | “What is the capital of {doc}?” | none | “” | ✗ | — | 2.309 |
| dw-3 | single | single | ✓ | “” | “” | — | “” | ✗ | — | 0.444 |
| dw-4 | doc_and_web | single | ✗ | “” | “” | — | “” | ✗ | — | 0.571 |

dw-1 speaks both halves (the web half is the stand-in's placeholder fact text, as ticket 331 used it); dw-3 (doc-only) correctly spoke nothing; dw-4 stays `single` to the split (stable across repeated calls, as ticket 331 found — “What's Kenya's life expectancy and the name of its capital?” is fully answerable from general knowledge); dw-2 splits correctly (doc_then_web) but the document half is an honest miss — the wholedoc reader returned status `none` (a whole-table minimum is not stated in the extracted text; ticket 331's run timed out the 6 s document budget on this same row) — so the {doc} placeholder never filled and no compound answer spoke.

### sealed (the 8 combo rows of me4_rep40, the one-time final run) — wholedoc

The seal (sha256 `bce3ffa9262af21b2acd7f5328343805651d92f5660083d61a4d126267722274`) was verified before the set was read; the run was performed exactly once with `--i-know-this-is-the-final-run`, wrote `out/combos/sealed-final.json`, and the harness now refuses a second run (verified: rc 2 before any relay/corpus/model work). Both halves spoken (strict): **6/8 (0.75)** — the ticket's ≥6 target met (ticket 331 was 3/8); mean 2.267 s; exactly one split call on all 8/8 turns; the set has no 'single' rows, so the false-trigger count is 0 (dev's single rows: 0/2 as well).

| id | predicted | doc Q | web Q | doc | spoken | both | s |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | ---: |
| rep-004 | doc_and_web | “When did Tiffany found his first glassmaking firm?” | “When did the Wright brothers' first powered flight take place?” | accepted | “As per Favrile_glass.txt: 1892. First powered flight by the Wright brothers: 17 December 1903. https://www.nps.gov/wrbr/learn/historyculture/the-first-flight.htm” | ✓ | 2.423 |
| rep-006 | doc_and_web | “How old is the Wade house in Morgantown?” | “How old is the Eiffel Tower?” | accepted | “As per Alexander_Wade_House.html: 166 years old. Eiffel Tower completed 1889 (opened 31 March 1889). https://www.toureiffel.paris/en/the-monument/history” | ✓ | 2.953 |
| rep-017 | doc_then_web | “Which country does the Celtic midfielder Maria McAneny play international football for?” | “What is the capital of {doc}?” | accepted | “As per Maria_McAneny.docx: Scotland. Edinburgh is the capital of Scotland. https://www.gov.scot/” | ✓ | 2.718 |
| rep-019 | doc_then_web | “When did the Mount Washington glass company move to New Bedford?” | “How many years after {doc} was the Statue of Liberty dedicated?” | accepted | “As per New_Bedford_Museum_of_Glass.html: 1870. Statue of Liberty dedicated 28 October 1886. https://www.nps.gov/stli/learn/historyculture/statue-of-liberty-history.htm” | ✓ | 2.903 |
| rep-022 | single | “” | “” | — | “” | ✗ | 0.485 |
| rep-023 | doc_then_web | “When did the Russian ambassador to the UN graduate from his diplomatic institute?” | “How many years before the fall of the Berlin Wall was {doc}?” | accepted | “As per Vasily_Nebenzya.html: 1983. Berlin Wall opened 9 November 1989. https://www.history.state.gov/milestones/1989-1992/fall-berlin-wall” | ✓ | 3.174 |
| rep-024 | single | “” | “” | — | “” | ✗ | 0.485 |
| rep-037 | doc_then_web | “In which city did the Yugoslav boxer Vujkovic win a world silver medal?” | “Which country is {doc} the capital of?” | accepted | “As per Dragan_Vujkovi.html: Belgrade. Belgrade is the capital of Serbia. https://www.cia.gov/the-world-factbook/countries/serbia/” | ✓ | 2.998 |

The ticket 332 fixes land on the sealed set: rep-006 (the L1B calc guard) now speaks “As per Alexander_Wade_House.html: 166 years old. Eiffel Tower completed 1889 (opened 31 March 1889)…” — ticket 331's run had that document half vetoed by calc_operand_absent — and rep-023 and rep-037 (the referential chains) fire and speak both halves (ticket 331: both judged `single`). Still failing, both plain split misclassifications of the same class as dev's dc-001/dc-012: rep-022 (“Was the ship that became USS Lyon launched before or after the attack on Pearl Harbor?” — the model resolves the Lyon from general knowledge) and rep-024 (“What's the capital of the Indian state where the Panchalimedu hill station is?” — word-for-word the dev dc-012 question, same verdict); both fell through with no compound answer (the existing single-lane answer path stands).

## A spend-capped Gemini backend for the baseline harness (ticket 334)

`scripts/bench_baselines.py run` gains `--backend qwen|gemini` (default qwen,
behaviour unchanged) and `--max-usd FLOAT` (REQUIRED when the backend is
gemini: a hard cap, no default; `--backend gemini` runs the wholedoc lane
only — the legacy lane on Gemini is out of scope). The gemini backend answers
through the PRODUCTION request builder (`ask_documents.gemini_json_request`,
model `ask_documents.MODEL`) wired exactly the way ticket 320 item 4 wired
the bench's gemini request — that code is REUSED (`bench_mmlongdoc.make_gemini_request`),
not forked: factory defaults thinking LOW and `max_output_tokens=1500`, the
wholedoc reader overriding thinking per call (MEDIUM on a calc cue) exactly
as on the Qwen relay. Spend is controlled by an APPEND-ONLY ledger
(`scripts/spend_ledger.py`, `out/spend_ledger.csv`, one line per paid call:
timestamp, tag, backend, model, prompt/output tokens, est_usd at UNVERIFIED
conservative prices of $0.30/1M in and $2.50/1M out — an estimate for the
cap, not a billing report): before each call the runner estimates the input
(chars/4, the ticket 320 formula) and REFUSES the call when the ledger total
plus the estimate would pass `--max-usd` — the ledger's total carries over
between invocations, so the cap bounds the benchmark's TOTAL spend; after
each call the usage is appended; on the cap the runner stops cleanly
('stopped at cap', partial results written, the run file resumes as before,
skipping done ids), and a looping response is bounded by
`max_output_tokens`. The gemini path reads no relay key and no environment
key — the only key is the one the production builder itself reads, never
printed. The sealed sets stay sealed: no new row selection — `--rows-file PATH`
(ids, one per line; unknown ids refuse) and `--seed-subset N` (disjoint60
only, a fixed ticket-334 seed, stable across runs) narrow the sealed rows,
with the sha256 verified first. All of this is verified OFFLINE with fake
clients (`tests/test_bench_baselines_334.py`: cap refusal and carry-over,
est_usd arithmetic, the append-only ledger, thinking LOW/MEDIUM selection,
`max_output_tokens` passed, resumability, CLI validation, nothing from
environment keys in any artifact). The FAKE-client dry run over the real
planned rows (26 rep40 doc strata + the seeded 20-row disjoint60 subset,
real corpus DBs, real reader, canned abstain replies — no spend): 61,142
input tokens over rep40 (2,352 avg/row) and 480,344 over the disjoint subset
(24,017 avg/row), all at thinking LOW (no calc cue in these 46 questions);
projected est_usd at the worst-case output bound (1500 tokens/call):
$0.1158 + $0.2191 = **$0.3349** — inside the owner-approved $0.50 cap. The
paid run is the orchestrator's, not this ticket's.

## Haiku 5.5 via OpenRouter, and the Gemini fallback runs (2026-12-02)

Why: the Gemini API returned `402 RESOURCE_EXHAUSTED` ("prepayment credits are
depleted"), so the approved paid Gemini run could not execute (no spend). Every
paid run below went through OpenRouter (`~/.secrets/openrouter/api-key.txt`, never
printed). Spend is the key's own usage counter: $3.16 -> $5.88, about $2.7 for
the whole session's runs; the ledger (`out/spend_ledger.csv`) uses the
conservative Gemini-class prices and over-states it, and its total CARRIES OVER
between runs (set `--max-usd` to the existing total plus the run's budget).

Harness changes (all additive, the default `--backend qwen` is unchanged):
- `scripts/bench_baselines.py run --backend openrouter [--or-model ID]
  [--or-effort low|medium|high] --max-usd N` - the tuned wholedoc lane
  (`doc_reader.read_documents`), spend-capped like the gemini backend; reasoning is
  on (`reasoning.effort`), `max_tokens` = the reader cap + 3000 reasoning room.
- `scripts/bench_mmlongdoc_wholedoc.py --backend openrouter --model ID` - the
  ticket 278 experimental lane (plain prompt, top-1 file), same rows as the
  existing Gemini run; a tolerant JSON reader (`loads_first`) because models
  without schema enforcement append text after the object.
- `scripts/bench_haiku_web.py` - the compound (doc + web) path with the real web:
  Haiku for the split and the document half, OpenRouter's web-search plugin for
  the web half; judged against the row's gold by one free Qwen call. Dev/stand-in
  sets only (the sealed combo run is used up).

Results (same rows, same scorer; Gemini 3.1 Flash-Lite = the production model):

| set / lane | answerer | answerable right | wrong | refused | unanswerable answered |
| :--- | :--- | ---: | ---: | ---: | ---: |
| rep40 doc rows (20+6), tuned | Haiku 5.5 medium | 16 of 20 | 0 | 4 | 0 of 6 |
| rep40 doc rows (20+6), tuned | Qwen (earlier) | 15 of 20 | 1 | 4 | 0 of 6 |
| disjoint60 (50+10), tuned | Haiku 5.5 medium | 18 of 50 | 10 | 22 | 3 of 10 |
| disjoint60 (50+10), tuned | Qwen | 15 of 50 | 9 | 26 | 0 of 10 |
| disjoint60 20-row subset, tuned | Gemini 3.1 Lite via OpenRouter (low) | 6 of 16 | 3 | 7 | - |
| disjoint60 20-row subset, tuned | Haiku 5.5 medium | 7 of 16 | 2 | 7 | - |
| dev 100 rows, plain prompt (73 answerable) | Gemini 3.1 Lite (low) | 29 | 26 | 18 | - |
| dev 100 rows, plain prompt (73 answerable) | Haiku 5.5 medium | 18 | 23 | 32 | - |
| dev first 30 rows, plain prompt (21 answerable) | Gemini 3.5 Lite via OpenRouter | 2 | 6 | 13 | - |
| dev first 30 rows, plain prompt (21 answerable) | Gemini 3.1 Lite | 5 | 8 | 8 | - |

Reading:
- Plain prompt, dev 100: Gemini 3.1 is clearly better (14 vs 3 rows only one
  model gets right, McNemar exact p about 0.013). Haiku refuses far more often.
- Tuned lane, disjoint60: Haiku 0.347 vs Qwen 0.291 official accuracy (5 vs 2
  rows only one gets, p about 0.45, NOT significant) but its wrong-answer rate is
  0.20 vs 0.15 and it answers 3 of 10 unanswerable questions (Qwen 0). Utility
  (AnsAcc - 1.5 x WAR) 4.7 vs 11.1. Haiku fails the promotion gates
  (WAR_clean <= 12%, unanswerable answered <= 1/10); Qwen fails the WAR gate too.
- Tuned lane, 20-row subset: Haiku is not worse than Gemini 3.1 (7 vs 6 right,
  1 row only Haiku, 0 only Gemini) - too small to separate them.
- Gemini 3.5 Flash-Lite (30 rows): faster (median 1.95 s vs 3.05 s) but less
  accurate than 3.1 (2 vs 5 right, p about 0.37 - not significant); stay on 3.1.
- Compound path with real web (15 dev rows, Haiku + the OpenRouter web plugin):
  13 right, 1 partial, 1 wrong. On 11 of 15 rows the 2 s split call timed out
  (Haiku with reasoning is too slow for it), so the lane answered alone; the two
  non-right rows are compare-with-arithmetic questions where the difference was
  never computed; several answers leak "no search was needed" phrasing.

Not measured: real Gemini on the tuned lane at full size (needs the credits back,
about $0.70 for disjoint60); Haiku at other effort levels; hydrogen on the
document lane (only an 11-row trial exists); the sealed rep40 web and combo rows.
The disjoint60 and rep40 sealed sets were each run ONCE per model with no tuning
afterwards; do not re-tune on them.

## Routing evaluation harness (ticket 338)

`scripts/eval_routing.py` measures how well a corpus DB routes questions to
their gold file, retrieval-only (free: no model call, no network, no paid
anything). Each row's question (truncated to the lane's 2000-char cap) is
scored with `DbIndex.rank_files` - the file-level ranking extracted from
`doc_context` into the shared private helper `_file_ranking`, so the harness
measures exactly the ranking the wholedoc lane routes with and the two can
never diverge (regression-tested). Metrics: R@1/3/5/10, MRR, rows never in
the top 10, per-row ranks, and a per-bucket breakdown when the row carries
`routability` in {R-explicit, R-semantic, U-deictic} (absent field: buckets
stay empty).

Usage (from the repo root, PYTHONPATH=src):

    python scripts/eval_routing.py --set dev --tag baseline
    python scripts/eval_routing.py --set disjoint60            # SEALED
    python scripts/eval_routing.py --set rep40                 # SEALED
    python scripts/eval_routing.py --set file:my.jsonl --db out/.../corpus.db [--raw-root DIR]
    python scripts/eval_routing.py --set dev --tag v2 --compare out/routing/dev-baseline.json

Sets: dev (the 82 answerable in-scope rows of eval/mmlongdoc/questions.jsonl
vs out/mmlongdoc/corpus25/corpus.db), disjoint60 (50 answerable rows,
SEALED), rep40 (the 20 answerable doc-strata rows of eval/me4_rep40.jsonl
vs out/baselines/standin/corpus.db, SEALED), file:<jsonl> (rows with
id/question/gold_file, gold the basename). Output: out/routing/<set>-<tag>.json
(per-row gold rank, top-10 files, metrics) and out/routing/<set>-<tag>.md.
The sealed sets verify their sha256 seal first (refused on mismatch), print
"SEALED SET - observation only, do not tune on it", and `--compare`-driven
tuning notes are refused for them; nothing is ever written into eval/.

Measured baseline (2026-12-02, reproduces the reference measurement exactly,
all 132 per-row ranks identical): dev n=82 R@1 0.720, R@3 0.793, R@5 0.841,
R@10 0.878, MRR 0.767, 10 rows never in top 10; disjoint60 n=50 R@1 0.600,
R@3 0.620, R@5 0.620, R@10 0.620, MRR 0.610, 19 rows never in top 10.
Observation on the sealed rep40 (do not tune on it): n=20 R@1 0.550,
R@10 0.900, 2 rows never in top 10.

## Lexical routing v2 (ticket 339)

Three independent, off-by-default fixes to the lexical-only file ranking
(behind `DbIndex(..., route_v2=...)` or `DOC_ROUTE_V2=length,fuzzy,title`),
measured on dev only; default (flag off) is byte-identical to the ticket 338
ranking (verified: a flag-off run reproduces `dev-baseline.json` exactly,
metrics and all 82 per-row ranks + top-10 lists). No aliases/tickers, no
embeddings, no model calls.

The three switches:

- **length** (defect 1, length bias): the ticket 338 score counts the corpus
  IDF of every query term found anywhere in the file, so a 100-page 10-K
  that mentions each word once on a different page out-scores a focused
  report. The v2 length rule replaces that union-over-the-whole-file sum
  with the best single page: each query term's full corpus IDF counts only
  if the term co-occurs on that file's best page; terms found only on other
  pages count `V2_SCATTER_DISCOUNT` (0.0) times their IDF. Rationale in one
  round of tuning (the only one): a 0.5 scatter discount barely helped
  (R@1 0.732, R@3 0.817) because scattered stray hits ARE the bias, so they
  are discounted to zero; that leaves R@1/R@10 unchanged and improves R@3
  (0.841) and MRR (0.783). The per-term page map is built once per index
  and cached across queries (pages never change in an immutable corpus DB).
- **fuzzy** (defect 3, ASR/typo tolerance): a query term absent from the
  whole corpus vocabulary (df = 0) is rescued by the nearest vocabulary term
  at edit distance 1 (transpositions count, via OSA), or distance 2 for
  terms of length >= 8 (substring pieces + a shared-character bitmask
  pre-filter, confirmed by exact OSA; the d2 pool is capped so large
  corpora stay within budget). The substitute is scored at 0.7 x its corpus
  IDF everywhere (body, best page, filename/title channel) and the pair is
  recorded in `_FileRanking.fuzzy`. Known terms, short terms (len < 4), and
  terms far from everything are never rewritten.
- **title** (defect 2, the "page 1" card title): `file_cards` now computes
  the document title as the first meaningful line of page 1 — skipping
  page markers (`page N`, `[OCR] p. N`), generated `> p.N` headers, URLs,
  checkboxes, doubled-character OCR garbage, and known 10-K cover
  boilerplate (UNITED STATES / SEC / WASHINGTON D.C. / MARK ONE / "annual
  report pursuant to ..."), with parser-provided section headings trusted
  as-is; short raw titles are joined with up to 3 following lines, capped
  at 140 chars, falling back to the filename. A bare filename header (the
  text/md parser convention) is kept as the title, so only PDF card titles
  (the actual defect) change and the pre-existing `enumerate_files`
  identity filter is unaffected. Under the `title` switch the title's
  tokens additionally join the filename-token channel of the ranking
  (computed from the chunks, so pre-fix DBs behave identically to freshly
  built ones).

Dev results (n=82, one row = one question; the 10 never-in-top-10 rows are
unchanged by every configuration):

| config | R@1 | R@3 | R@5 | R@10 | MRR |
| --- | --- | --- | --- | --- | --- |
| baseline (flag off) | 0.720 | 0.793 | 0.841 | 0.878 | 0.767 |
| v2:length | 0.707 | 0.841 | 0.841 | 0.878 | 0.767 |
| v2:fuzzy | 0.732 | 0.793 | 0.841 | 0.878 | 0.776 |
| v2:title | 0.720 | 0.793 | 0.841 | 0.878 | 0.767 |
| v2 (all three) | 0.732 | 0.841 | 0.841 | 0.878 | 0.783 |

Per-switch row accounting (gate: at most 1 row lost at R@1 per single
change, every lost row explained):

- `length`: 7 rows move (q0281 4->3, q0285 4->2, q0366 4->3, q0584 3->2,
  q0591 7->8, q1084 4->3, all improvements into/below top-10; q0142 1->3 the
  single R@1 loss — the row's terms are scattered across pages of the gold,
  which is exactly the pattern the rule suppresses).
- `fuzzy`: 1 row moves (q1038 "Netfilx" 3->1, the R@1 gain; q1036 "Neflix"
  and q1032 "Netfilx" were already rank 1 and stay rank 1).
- `title`: 0 rows move on dev (a latent correctness fix for card titles;
  its tokens also rescue q0142 back to rank 1 when combined with length).
- `v2` combined: 7 rows move, 0 lost at R@1, 1 gained (q1038); R@10 flat
  at 0.878.

The remaining non-R@1 dev rows are not lexically reachable: five target the
two 0-chunk files, and the rest are deictic/vision questions ("top 2 texts
of the red words", "who is the presenter", page/figure pointers). The R@1
gate (>= 0.76) is therefore not met by lexical means: 0.732 is the ceiling
of the three allowed switches after the single allowed tuning round;
reaching 0.76 needs generated file cards (aliases/summaries) or embeddings,
both out of scope for this ticket.

Latency (measured, how: the v2 component functions time-annotated with
`time.perf_counter` over the 82 dev queries after warm-up; the fuzzy budget
checked on a synthetic 500-file corpus (45,308-term vocabulary) built by the
real `ingest` and queried with OOV words):

- length rule: median 1.4 ms / p95 2.6 ms / max 4.8 ms per query on the
  25-file dev corpus (budget < 15 ms) — the chunk->page map is cached
  across queries, so steady-state cost is dict lookups.
- fuzzy: median 0.9 ms / p95 1.0 ms / max 3.7 ms per OOV term on the 500-
  file corpus (budget < 5 ms). One-time lazy vocabulary build per index:
  ~0.8 s (25-file dev) to ~2.3 s (500-file synthetic), paid once on the
  first query, not per query.
- title: < 0.1 ms per query (one per-file chunk read, cached).

Sealed observation, run ONCE each with the final setting (`--route v2`),
no tuning on them afterwards:

- disjoint60 (SEALED): n=50 R@1 0.600, R@3 0.620, R@5 0.620, R@10 0.620,
  MRR 0.610, 19 never in top 10 — every one of the 50 per-row ranks
  identical to the flag-off baseline.
- rep40 (SEALED): n=20 R@1 0.500, R@3 0.800, R@5 0.800, R@10 0.900,
  MRR 0.665, 2 never in top 10 (rep-030, rep-036, same two rows as the
  baseline). Three rows moved: rep-020 1->2 and rep-038 1->2 (lost at
  R@1), rep-027 2->1 (gained); R@3/R@5/R@10 unchanged. Observation only —
  the length rule's reweighting on this 60k-term standin corpus cut both
  ways.

## Lexical routing v2 (ticket 339), final measurements

`DbIndex(route_v2=...)` / env `DOC_ROUTE_V2` (default OFF: byte-identical to before, the existing dbindex tests pass unchanged
with the flag off). Three independent switches, each measured alone by `scripts/eval_routing.py --route v2:<name>` (`v2` = all):
`length` (query terms scattered on other pages of a file than the best page keep `V2_SCATTER_DISCOUNT` = 0.0 of their IDF: the
scattered hits ARE the length bias), `fuzzy` (a query term that no file contains is rescued by the nearest vocabulary term within
edit distance 1, or 2 for terms of 8+ characters, counted at 0.7 of its IDF), `title` (a real first-page title replaces the "page 1"
section name for the filename-token channel). No aliases, no summaries, no embeddings, no model calls.

Dev (corpus25, 82 answerable rows; the only set tuned on; one adjustment round, recorded in the constant's comment):

| mode | R@1 | R@3 | R@5 | R@10 | MRR |
| :--- | ---: | ---: | ---: | ---: | ---: |
| baseline | 0.720 | 0.793 | 0.841 | 0.878 | 0.767 |
| v2:length | 0.707 | 0.841 | 0.841 | 0.878 | 0.767 |
| v2:title | 0.720 | 0.793 | 0.841 | 0.878 | 0.767 |
| v2:fuzzy | 0.732 | 0.793 | 0.841 | 0.878 | 0.776 |
| v2 (all) | 0.732 | 0.841 | 0.841 | 0.878 | 0.783 |

The pre-registered dev gate (R@1 >= 0.76) is NOT met: dev is dominated by questions that name no document ("in this paper"; about
22-24% unroutable by design, realistic R@1 ceiling 78-83%), so lexical fixes move it little.

Unsealed set (eval/routing/unsealed100.jsonl: 100 blind questions written by a Sonnet agent with no retriever access, over documents not
used in dev or disjoint60; routed against a 482-file corpus = those documents plus the dev, disjoint60 and stand-in files as distractors):

| mode | R@1 | R@3 | R@5 | R@10 | MRR | not in top 10 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline | 0.910 | 0.960 | 0.970 | 0.990 | 0.938 | 1 |
| v2:length | 0.910 | 0.970 | 0.980 | 0.990 | 0.942 | 1 |
| v2:title | 0.920 | 0.960 | 0.970 | 0.990 | 0.943 | 1 |
| v2:fuzzy | 0.940 | 0.990 | 1.000 | 1.000 | 0.966 | 0 |
| v2 (all) | **0.950** | **1.000** | 1.000 | 1.000 | 0.973 | 0 |

By class (baseline, 482 files): R-explicit 0.975, R-semantic 0.867, R-noisy (typo / speech slips) 0.733, R-typeform 1.000. The
fuzzy rescue targets the noisy class. Caveats: the questions were written by a model that read the documents (probably more wording overlap than
a real user), 7 of the 42 candidate PDFs have no text and were excluded, and the Pew polls overlap in topic (genuinely ambiguous).

Sealed observation (ONE run each, observation only, not tuned on): disjoint60 R@1 0.600 -> 0.600 (unchanged; 19 of 50 questions share no
searchable term with their file); rep40 document rows R@1 0.550 -> 0.500 (one row lost), R@3 0.800 -> 0.800.

Test note: the dbindex tests need the python with pypdfium2 (`AI-231-ME4-w250/.venv`); under the qwen pipeline venv 10 fixture-building tests
fail on the unmodified baseline too (a missing PDF engine, not a code change).

## Shadow-scorer rules for wrapped values (ticket 340)

Ticket 337 (pattern 4) found right answers the measurement scores as wrong:
the extractor wraps a correct single value in a one-element list (`['3']` -
the official `int(float("['3']"))` raises and scores 0.0), or the extraction
carries harmless formatting the official List/Str branches cannot parse.
Ticket 340 adds three shadow rules to `score_clean`
(`scripts/mmlongdoc_score_clean.py`); the vendored official rules and the
official headline are untouched (the sha256 test still pins the file):

- `unwrap_singleton_list` (Haiku q0141/q0382) - for Int/Float/Str answers,
  a one-element list extraction (`"['3']"`, `"[3]"`, `'["Blue"]'`) uses the
  element. Multi-element lists are NOT unwrapped; a List gold keeps today's
  behaviour (the List branch never fires this rule).
- `list_item_prefix_strip` (Haiku q0832) - a leading "Unit N:" label on a
  LIST item is stripped and the list re-scored; the stripped score wins only
  when it beats the un-stripped one, so a wrong item never earns credit
  through the prefix.
- `conjunct_split` (q0375) - a gold that is an n-item list against a
  PROSE-joined extraction ("5.3% and 5.2%") is split on " and " / ";" and
  scored through the normal list pipeline, but only when the split yields
  exactly n non-empty parts (any other count keeps the official 0.0). Each
  part still has to match its gold item.

The audit (`scripts/audit_scored_wrong.py`, read-only over every
`out/mmlongdoc/score-*.json`) re-verifies the stored official scores from
the stored extractions (31 runs, 0 mismatches) and lists the rows whose
SPOKEN answer contains the gold value but score 0.5-or-better neither
metric. After these rules, 25 such rows are credited by `score_clean` (the
list wraps, q0832, q0375, plus the pre-existing `unit_comma_strip` /
`acronym_parens` rows) and 22 remain scored wrong - none of them a scorer
artifact: q1032/q0639 are extractor bugs (the extractor said "Not
answerable" although the spoken line has the value - the shadow scorer only
sees the extracted answer), q0143/q0591/q0676 are genuine over-answers
(superset lists - a subset-credit rule would turn wrong answers right),
q0370 in dev-reader-2a is two names against a one-name gold (human label 0),
and q0634 is a disputed vision gold (needs a gold override in `eval/`, out
of scope). See `out/mmlongdoc/audit-scored-wrong-340.md`.

Re-scoring every stored dev run with the new rules, reusing the stored
extractions (no extractor call - the ticket-321 approach): the official is
identical on all 31 runs (0 mismatches, 0 regressions). Strict clean
(normalisation only, in-scope answerable rows; "before" recomputed with the
pre-340 module so the delta isolates ticket 340 - a few stored runs predate
the ticket-321 scale fix, so the STORED clean fields differ from "before" on
q1022-type rows):

| run | strict before -> after | clean before -> after | flips |
| :--- | :--- | :--- | ---: |
| score-dev-haiku-or-med | 0.2644 -> 0.3413 | 0.2793 -> 0.3562 | 8 |
| score-dev-hermesfull | 0.4492 -> 0.4556 | 0.4853 -> 0.4917 | 1 |
| score-dev-oracle | 0.3980 -> 0.4004 | 0.4113 -> 0.4136 | 1 |
| score-dev-vision-336 | 0.3398 -> 0.3520 | 0.3409 -> 0.3530 | 1 |
| score-dev-wholedoc-full | 0.2852 -> 0.2876 | 0.2984 -> 0.3008 | 1 |
| score-dev-wholedoc-top3 | 0.2852 -> 0.2876 | 0.2863 -> 0.2886 | 1 |
| score-dev-wholedoc | 0.3492 -> 0.3556 | 0.3853 -> 0.3917 | 1 |
| the other 24 runs | unchanged (identical to 4dp) | unchanged (identical to 4dp) | 0 |

Flipped rows, each one line: Haiku q0141 `['3']`, q0382 `['2']`, q1043
`['9.67']`, q1026 `['496']` (496 is inside the official's own 1% Float
tolerance of gold 495.00 - the same semantics the official would apply to a
plain `496`), q1022 `['41,190']` (unwrap + comma strip), q0370
`['Mr. S.V. Shanbhag']` and q0507 `['Little Rock']` (partial ANLS on the raw
list string becomes 1.0 on the exact element) - all via
`unwrap_singleton_list`; Haiku q0832 via `list_item_prefix_strip` (the
"Unit 1:"/"Unit 2:" labels, 0.843 -> 1.0); q0370 in
score-dev-hermesfull / oracle / wholedoc-full / wholedoc-top3 / wholedoc via
`unwrap_singleton_list` (the extractor wrapped the single exact-gold name in
a one-element list, 0.8095 -> 1.0 - the dev-reader-2a q0370 with the
TWO-name answer, human-labelled wrong, is untouched); and vision-336 q0375
via `conjunct_split` ("5.3% and 5.2%" against the two-item gold, 0.0 ->
1.0).

Human-label gate (the 40-row sheet, tag dev-reader-2a,
`tests/fixtures/grade40_human_labels.json`): none of the new rules touches a
labelled row, so agreement is unchanged from ticket 321b - official 36/38
(kappa 0.887), score_clean 37/38 (kappa 0.9426, i.e. 0.943 to three
decimals) - above the official, meeting the ticket's gate (>= 37 of 38,
kappa not lower than 0.943). The committed tests
(`tests/test_score_clean_340.py`, offline) pin each rule's positive and
negative cases (the negatives are plausible wrong answers that must stay
0.0 / at the official value), the List-gold behaviour, the
`score_clean(s, s) == 1.0` property over every gold of every stored dev run
(2,146 rows), and the human-label gate.

## Gate reporting rule (2026-12-03)

Every accuracy number quoted in a gate, a ticket or a review must be printed next to its right-file rate, the split of failures into wrong/no-file and right-file, and the unanswerable-answered count. `scripts/gate_report.py out/mmlongdoc/score-<tag>.json` prints all of these from one score file. Reason: a wrong-file failure is a retrieval problem and a right-file failure is a reading or answering problem; they have different fixes and different costs, and quoting one number hides which one moved.

Example on the existing dev runs (Qwen extractor, official rules): Gemini 3.1 Flash-Lite, wholedoc, low thinking: right file cited 51/73, accuracy 29/73, failures 19 wrong/no file and 25 right file, unanswerable answered 4/24. Haiku 5.5 medium reasoning: right file cited 41/73, accuracy 18/73, failures 31 wrong/no file and 24 right file, unanswerable answered 2/24. Read this carefully: a refusal records no file, so it counts under wrong/no file. Haiku refused 32 of the 73 answerable rows against 18 for Gemini (26 of Haiku's 32 wrong/no-file rows are refusals, against 13 of 22 for Gemini), while its right-file failures are about the same (24 against 25). So the Haiku deficit on this prompt is mostly over-refusal, which a prompt change could move in either direction, not a worse reading of the right document. This qualifies the earlier "Haiku reads worse" reading, which was made without this split.

## Multi-file questions, docs-only baselines on the blind set (2026-12-03)

First measurement of questions that need facts from two or more files. Set: the 18 docs-only rows of the blind `eval/multifile/final_set.jsonl` (8 two_file, 6 multi_hop, 4 decoys; the web and deep-research rows need the agent server and were not run). Corpus: the 387-file stand-in DB. Model: Gemini 3.1 Flash-Lite through the production request builder, real `ask_documents` / `read_documents`, docs only (no web). Each lane was run once; the set is not to be tuned on. Spend: $0.056 (ledger 1.0988 to 1.1552). Judged by the orchestrator against the gold answers (`out/baselines/multifile-judgement.json`).

| lane | answerable right (14) | answered wrongly | abstained / empty | decoys refused correctly (4) | median s |
|---|---|---|---|---|---|
| legacy (shipped lane, MINIMAL thinking) | 2 (mf-015, mf-017) | 0 | 11 `check_failed`, 1 empty "As per Panchalimedu.html:" (mf-020) | 4 of 4 | 1.2 |
| wholedoc (LOW thinking) | 0 | 0 | 13 `web`, 1 `none` | 4 of 4 | 1.2 |

Reading:
- Neither lane handles multi-file questions: 2 of 14 and 0 of 14. This is structural, not noise. The legacy lane's verbatim-quote check rejects any answer that is computed (an age difference, a per-capita value) or combined from two files, so 11 of 14 end as `check_failed`. The wholedoc lane's context holds only the top-ranked file (3,672 tokens for mf-001, which needs the GDP and the population files), so the reader finds the second fact missing, says so, and the status becomes `web` (in production that would send a question about the user's own data to a web lookup).
- Safety held: neither lane answered a decoy with a made-up value, and no answerable row was answered wrongly. Both lanes' failures here are over-refusal, not wrong answers.
- A defect: mf-020 produced "As per Panchalimedu.html:" with no answer after it (a known failure mode from the Pi rehearsal bars).
- Next step if the owner wants multi-file support: give the reader a 2 to 3 file context when the question names two entities or two metrics, and allow a computed answer to cite two quotes (verified separately) or pass a calculator check. Tune on a NEW unsealed multi-file dev set, then run this sealed set once more.

## Relevance floor sweep (ticket 344)

Hypothesis: if the best match is weak, retrieval should say "nothing good" and the lane should refuse WITHOUT calling a model — targeting the
biggest measured risk (confident wrong answers: production-class Gemini answered 4 of 24 unanswerable dev questions, clean wrong-answer rate
0.25). Measurement first, pure code, no model calls. Nothing here is wired into release code: the rule is a pure function
(`src/voice_agent/rag/floor.py`, `retrieval_below_floor(features, config)`) behind the `DOC_FLOOR` flag, default OFF; wiring is a later
decision. `eval/multifile/` (sealed) was never read or run.

### Setup
Features per question, computed from the EXISTING file ranking (`DbIndex._file_ranking`, ticket 338, v2 switches OFF = the shipped default):
`top_score` (top file's score), `margin` (top1 − top2 file score), `coverage` (share of the question's content terms — `fts5._match_terms`,
the exact terms the retriever searches with — present in the top file), `n_matched` (count of those terms). Gold rank = the gold file's
position in the top-10 (ticket 338 convention). Unanswerable flags were found in the files themselves, not guessed:

- **dev** (corpus25 DB): 82 answerable (split=dev, answer ≠ "Not answerable", not out_of_scope_vision — identical to the ticket 338 dev set)
  + 24 unanswerable (answer == "Not answerable", flags.stratum == "unanswerable").
- **rep40** (standin DB; sealed, sha256 verified before use): 20 answerable doc rows (office/sheet_math/html_md strata, gold = first
  evidence file's basename) + 6 unanswerable (stratum == "unanswerable").
- **disjoint60** (disjoint DB; sealed, sha256 verified before use): 50 answerable + 10 unanswerable (answer == "Not answerable").

Protocol: the rule is chosen on dev + rep40 ONLY; disjoint60 validated ONCE; deterministic, offline, $0. **Small-N caveat: unanswerable
counts are 24 (dev), 6 (rep40), 10 (disjoint60). All results below are counts next to rates; no significance is claimed.**

### Feature distributions (p25 / p50 / p75, answerable vs unanswerable)

| set | feature | ans p25/p50/p75 | ua p25/p50/p75 |
| --- | --- | --- | --- |
| dev | top_score | 17.34 / 23.40 / 32.26 | 15.56 / 18.53 / 24.58 |
| dev | margin | 2.28 / 5.15 / 10.06 | 0.78 / 3.13 / 6.60 |
| dev | coverage | 0.75 / 0.88 / 1.00 | 0.67 / 0.71 / 0.91 |
| dev | n_matched | 5 / 6 / 9 | 5 / 7 / 8 |
| rep40 | top_score | 37.10 / 73.17 / 78.47 | 25.17 / 37.10 / 59.11 |
| rep40 | margin | 0.36 / 1.98 / 47.88 | 5.47 / 18.25 / 26.99 |
| rep40 | coverage | 0.60 / 0.80 / 0.88 | 0.33 / 0.60 / 0.80 |
| rep40 | n_matched | 4 / 6 / 7 | 2 / 3 / 4 |
| disjoint60 | top_score | 18.99 / 30.61 / 44.22 | 19.14 / 26.47 / 36.69 |
| disjoint60 | margin | 2.24 / 6.85 / 19.55 | 2.20 / 7.81 / 17.41 |
| disjoint60 | coverage | 0.75 / 0.89 / 1.00 | 0.82 / 0.89 / 1.00 |
| disjoint60 | n_matched | 5 / 7 / 10 | 6 / 7 / 9 |

The overlap is the story: on dev and disjoint60 the unanswerables' coverage is 0.67–0.91 and 0.82–1.00 respectively. These decoys ask about
the document's OWN topic, so the passage-level implicit gate (`IMPLICIT_COVERAGE_THRESHOLD` = 0.55, `doc_route.py`) does not transfer to a
file-level floor — the unanswerables' file-level coverage is HIGH, not low.

### The sweep
`scripts/eval_floor.py` sweeps a fixed, interpretable grid of 219 rules: single thresholds per feature (score 10–50, margin 0.1–5, coverage
0.4–0.95, matched 1–6) plus 2- and 3-feature combinations (conjunctions "all" and disjunctions "any"). A rule refuses when ANY ("any") or
ALL ("all") of its active `feature < threshold` conditions fire (strict: AT the threshold passes). Baseline "no floor" refuses 0 everywhere.
Per set: "UA ref" = unanswerable refused, "ANS wrong-ref" = answerable wrongly refused, (rank1) = of those, gold file at rank 1 — the
costly error.

Single-feature curves:

| rule | dev: UA ref / ANS wrong-ref (rank1) | rep40: UA ref / ANS wrong-ref (rank1) | disjoint60: UA ref / ANS wrong-ref (rank1) |
| --- | --- | --- | --- |
| `score<12` | 2/24 / 9/82 (2) | 0/6 / 0/20 (0) | 0/10 / 3/50 (1) |
| `score<16` | 9/24 / 17/82 (5) | 0/6 / 0/20 (0) | 1/10 / 11/50 (2) |
| `score<20` | 14/24 / 27/82 (11) | 0/6 / 1/20 (0) | 3/10 / 15/50 (3) |
| `score<24` | 17/24 / 42/82 (22) | 1/6 / 2/20 (0) | 5/10 / 22/50 (6) |
| `score<32` | 22/24 / 61/82 (39) | 2/6 / 4/20 (1) | 6/10 / 28/50 (9) |
| `score<40` | 24/24 / 74/82 (51) | 4/6 / 6/20 (1) | 8/10 / 33/50 (13) |
| `margin<0.3` | 2/24 / 5/82 (1) | 0/6 / 5/20 (2) | 0/10 / 0/50 (0) |
| `margin<0.5` | 3/24 / 7/82 (1) | 0/6 / 6/20 (2) | 0/10 / 1/50 (0) |
| `margin<1.0` | 7/24 / 12/82 (3) | 0/6 / 7/20 (2) | 1/10 / 3/50 (1) |
| `margin<1.5` | 9/24 / 17/82 (5) | 0/6 / 7/20 (2) | 2/10 / 8/50 (2) |
| `margin<3.0` | 12/24 / 27/82 (11) | 1/6 / 11/20 (5) | 4/10 / 15/50 (3) |
| `cov<0.5` | 0/24 / 1/82 (1) | 2/6 / 2/20 (0) | 0/10 / 0/50 (0) |
| `cov<0.55` | 1/24 / 3/82 (2) | 3/6 / 4/20 (2) | 0/10 / 1/50 (1) |
| `cov<0.65` | 5/24 / 10/82 (6) | 4/6 / 7/20 (3) | 0/10 / 6/50 (2) |
| `cov<0.7` | 10/24 / 12/82 (6) | 4/6 / 8/20 (3) | 0/10 / 9/50 (2) |
| `cov<0.75` | 13/24 / 19/82 (11) | 4/6 / 9/20 (4) | 0/10 / 11/50 (2) |
| `cov<0.9` | 18/24 / 48/82 (34) | 6/6 / 16/20 (8) | 6/10 / 27/50 (9) |
| `matched<2` | 0/24 / 0/82 (0) | 1/6 / 0/20 (0) | 0/10 / 0/50 (0) |
| `matched<3` | 0/24 / 2/82 (1) | 3/6 / 1/20 (0) | 0/10 / 0/50 (0) |
| `matched<4` | 1/24 / 7/82 (4) | 4/6 / 4/20 (0) | 0/10 / 3/50 (2) |
| `matched<5` | 6/24 / 12/82 (6) | 6/6 / 6/20 (1) | 0/10 / 12/50 (5) |

Combination shortlist (the rest of the 219 rules are in `out/floor/sweep.json`):

| rule | dev: UA ref / ANS wrong-ref (rank1) | rep40: UA ref / ANS wrong-ref (rank1) | disjoint60: UA ref / ANS wrong-ref (rank1) |
| --- | --- | --- | --- |
| `(coverage<0.55 all matched<3)` | 0/24 / 1/82 (1) | 3/6 / 1/20 (0) | 0/10 / 0/50 (0) |
| `(coverage<0.6 all matched<3)` | 0/24 / 1/82 (1) | 3/6 / 1/20 (0) | 0/10 / 0/50 (0) |
| `(coverage<0.65 all matched<4)` | 1/24 / 2/82 (1) | 4/6 / 4/20 (0) | 0/10 / 1/50 (0) |
| `(coverage<0.6 all matched<5)` | 1/24 / 2/82 (2) | 3/6 / 3/20 (1) | 0/10 / 2/50 (1) |
| `(coverage<0.65 all margin<1.0)` | 2/24 / 2/82 (0) | 0/6 / 5/20 (2) | 0/10 / 1/50 (0) |
| `(coverage<0.7 all margin<1.0)` | 6/24 / 2/82 (0) | 0/6 / 6/20 (2) | 0/10 / 2/50 (0) |
| `(score<18 & cov<0.999 & matched<4)` | 1/24 / 4/82 (2) | 0/6 / 0/20 (0) | 0/10 / 2/50 (1) |
| `(score<18 & cov<0.999 & matched<5)` | 4/24 / 6/82 (2) | 0/6 / 0/20 (0) | 0/10 / 6/50 (1) |
| `(score<16 all margin<3.0)` | 6/24 / 14/82 (3) | 0/6 / 0/20 (0) | 1/10 / 9/50 (1) |
| `(score<20 all margin<3.0)` | 9/24 / 16/82 (4) | 0/6 / 1/20 (0) | 3/10 / 10/50 (2) |

### Verdict: NEGATIVE RESULT
No rule of this family meets the acceptance bar (≥2 of the 10 disjoint60 unanswerable refused while ≤1 of the 50 answerable wrongly
refused, and ≤2 additional answerable rows on dev). The disjoint60 frontier shows why:

| disjoint60 answerable cost | max unanswerable refused | example rule |
| --- | --- | --- |
| 0 | 0 | `margin<0.1` |
| 1 | 0 | `score<10` |
| 2 | 0 | `margin<0.75` |
| 3 | 1 | `margin<1.0` |
| 8 | 2 | `margin<1.5` |

Refusing even ONE disjoint60 unanswerable costs at least 3 answerable rows; the bar needs 2 at ≤1. Every disjoint60 unanswerable sits
mid-distribution of the answerables on every feature (coverage 0.75–1.0, n_matched 5–19, top_score 14.8–86.4). These unanswerables are
strong decoys: they ask about the document's own topic, so lexical retrieval features cannot see that a specific fact is absent. (The
frontier is reported from the one validation run; it characterises the set, it did not influence the rule choice.)

### Chosen rule (best trade-off, shipped as a documented candidate)
Chosen on dev + rep40 ONLY — the rule that refuses the most unanswerables subject to ≤2 answerable refused on dev and ≤1 rank-1 answerable
refused on the selection sets: **refuse when `coverage < 0.65` AND `n_matched < 4`** (the top file covers less than 0.65 of the
question's content terms AND matches fewer than 4 of them).

| set | unanswerable refused | answerable wrongly refused (of which rank 1) |
| --- | --- | --- |
| dev (82 answerable + 24 unanswerable) | 1/24 | 2/82 (1) |
| rep40 (20 + 6; sealed, observed once) | 4/6 | 4/20 (0) |
| disjoint60 (50 + 10; sealed, validated once) | 0/10 | 1/50 (0) |

It misses the acceptance bar (0/10, not ≥2/10, on disjoint60), so it is a CANDIDATE, not a win: `BEST_RULE_344` in `src/voice_agent/
rag/floor.py`, pure function `retrieval_below_floor(features, config)`, flag `DOC_FLOOR` default OFF, unit tests
`tests/test_floor_344.py` (both sides of every threshold, empty ranking, one-file-only, missing features). NOT wired into `pipeline/src`
or `ask_documents` — wiring is a later decision.

What the best rule costs, precisely: of its 6 wrongly refused answerables, only 1 has the gold file at rank 1 (dev q0941) — the costly
error. The other 5 (rep40 rep-002/rep-013/rep-030/rep-036, dev q0669) have the gold file at rank 6, 7, or not in the top 10, so routing
was already going to answer from the wrong file; refusing there is arguably a mitigation, not a new error. What it gains: 5 unanswerables
refused on the selection sets (4/6 rep40, 1/24 dev) — the rep40 unanswerables whose top file is clearly off-topic (coverage 0.167–0.6).

Raw artifacts: `out/floor/{dev,rep40,disjoint60}.features.json` (per-row features) and `out/floor/sweep.json` (full 219-rule tables).

## Query expansion / HyDE (ticket 345)

**Verdict: negative.** No rewrite variant or mode improves file routing: all 12 (variant x mode) configs fail the ticket's acceptance gate
(unsealed100 R@1 +>=2pp over the same routing baseline AND dev R@1 not lost AND no set loses >1pp R@1). The one config that reached the
unsealed100 bar (v2 routing + terms-rrf, R@1 0.950 -> 0.970) does it by rescuing exactly two rows (ur-041, ur-063) while losing 3.7pp on dev
(0.732 -> 0.695). Lexical routing v2 (ticket 339) already does what the rewrites were supposed to add; the rewrites only break rows.

Setup:
- Two rewrite variants, precomputed ONCE at temperature 0 (free Qwen relay) and cached to `out/routing/hyde/<set>.jsonl`
  (504 rewrites = 252 rows x 2): `hyde` = a 2-sentence document-style passage that would answer the question (no invented numbers or names);
  `terms` = 8-12 comma-separated search terms (synonyms, likely headings, units).
- `scripts/eval_routing.py --query-rewrite <jsonl> --rewrite-mode original|rewrite|concat|rrf --rewrite-variant hyde|terms`.
  `original` is byte-identical to baseline (rewrite file ignored); `rewrite` ranks on the rewrite alone; `concat` on question + rewrite;
  `rrf` = reciprocal rank fusion (k=60) of the original top-10 and the rewrite top-10. A row with a missing/empty rewrite falls back to the
  original query (0 of 504 rows fell back).
- 56 runs = 4 sets (unsealed100, dev, disjoint60, rep40) x 2 routing (baseline, v2 all-switches) x 7 configs (original + 6).
  Full per-row detail: `out/routing/t345-*.json` and `out/routing/t345-analysis.md` (gitignored).

### Results (R@1 / R@3 / never-in-top-10, % of gold rows)

unsealed100 (n=100, 456-file corpus):

| routing | config | R@1 | R@3 | not-in-top-10 |
| --- | --- | ---: | ---: | ---: |
| baseline | original | 91.0 | 95.0 | 1 |
| baseline | hyde-rewrite | 90.0 | 96.0 | 1 |
| baseline | hyde-concat | 89.0 | 96.0 | 0 |
| baseline | hyde-rrf | 88.0 | 95.0 | 0 |
| baseline | terms-rewrite | 90.0 | 95.0 | 0 |
| baseline | terms-concat | 90.0 | 96.0 | 1 |
| baseline | terms-rrf | 90.0 | 95.0 | 0 |
| v2 | original | 95.0 | 97.0 | 0 |
| v2 | hyde-rewrite | 92.0 | 94.0 | 1 |
| v2 | hyde-concat | 92.0 | 96.0 | 0 |
| v2 | hyde-rrf | 93.0 | 96.0 | 0 |
| v2 | terms-rewrite | 89.0 | 93.0 | 1 |
| v2 | terms-concat | 90.0 | 94.0 | 0 |
| v2 | terms-rrf | 97.0 | 98.0 | 0 |

dev (n=82):

| routing | config | R@1 | R@3 | not-in-top-10 |
| --- | --- | ---: | ---: | ---: |
| baseline | original | 72.0 | 81.7 | 10 |
| baseline | hyde-rewrite | 64.6 | 80.5 | 9 |
| baseline | hyde-concat | 63.4 | 81.7 | 10 |
| baseline | hyde-rrf | 67.1 | 80.5 | 11 |
| baseline | terms-rewrite | 58.5 | 79.3 | 9 |
| baseline | terms-concat | 62.2 | 79.3 | 10 |
| baseline | terms-rrf | 70.7 | 80.5 | 11 |
| v2 | original | 73.2 | 84.1 | 9 |
| v2 | hyde-rewrite | 67.1 | 81.7 | 9 |
| v2 | hyde-concat | 68.3 | 82.9 | 9 |
| v2 | hyde-rrf | 70.7 | 82.9 | 10 |
| v2 | terms-rewrite | 58.5 | 80.5 | 10 |
| v2 | terms-concat | 58.5 | 81.7 | 9 |
| v2 | terms-rrf | 69.5 | 84.1 | 10 |

disjoint60 (n=50, observation only):

| routing | config | R@1 | R@3 | not-in-top-10 |
| --- | --- | ---: | ---: | ---: |
| baseline | original | 78.0 | 94.0 | 2 |
| baseline | hyde-rewrite | 66.0 | 88.0 | 2 |
| baseline | hyde-concat | 68.0 | 90.0 | 2 |
| baseline | hyde-rrf | 76.0 | 92.0 | 2 |
| baseline | terms-rewrite | 68.0 | 90.0 | 3 |
| baseline | terms-concat | 68.0 | 92.0 | 3 |
| baseline | terms-rrf | 70.0 | 90.0 | 2 |
| v2 | original | 80.0 | 94.0 | 2 |
| v2 | hyde-rewrite | 72.0 | 92.0 | 2 |
| v2 | hyde-concat | 74.0 | 94.0 | 2 |
| v2 | hyde-rrf | 78.0 | 94.0 | 2 |
| v2 | terms-rewrite | 70.0 | 90.0 | 2 |
| v2 | terms-concat | 74.0 | 92.0 | 2 |
| v2 | terms-rrf | 72.0 | 90.0 | 2 |

rep40 (n=20, observation only):

| routing | config | R@1 | R@3 | not-in-top-10 |
| --- | --- | ---: | ---: | ---: |
| baseline | original | 55.0 | 65.0 | 2 |
| baseline | hyde-rewrite | 50.0 | 70.0 | 3 |
| baseline | hyde-concat | 55.0 | 65.0 | 5 |
| baseline | hyde-rrf | 60.0 | 65.0 | 2 |
| baseline | terms-rewrite | 35.0 | 70.0 | 2 |
| baseline | terms-concat | 35.0 | 65.0 | 2 |
| baseline | terms-rrf | 55.0 | 70.0 | 2 |
| v2 | original | 55.0 | 70.0 | 2 |
| v2 | hyde-rewrite | 50.0 | 70.0 | 2 |
| v2 | hyde-concat | 50.0 | 70.0 | 2 |
| v2 | hyde-rrf | 65.0 | 70.0 | 2 |
| v2 | terms-rewrite | 40.0 | 70.0 | 2 |
| v2 | terms-concat | 40.0 | 70.0 | 2 |
| v2 | terms-rrf | 55.0 | 70.0 | 2 |

### Rows each variant breaks (R@1 losses vs the same-routing baseline; ids only, full per-row detail in t345-analysis.md)

unsealed100:
- baseline hyde: ur-003 ur-013 ur-015 ur-023 ur-054 ur-061 (rewrite, concat); ur-003 ur-013 ur-015 ur-023 ur-054 (rrf). Gains: ur-004 ur-010 ur-027 ur-043 ur-063.
- baseline terms: ur-013 ur-015 ur-018 ur-034 ur-065 (rewrite); ur-013 ur-015 ur-017 ur-034 ur-065 (concat); ur-018 ur-065 (rrf). Gains: ur-004 ur-010 ur-043 ur-063.
- v2 hyde: ur-003 ur-013 ur-015 ur-054 ur-061 ur-096 (rewrite); ur-003 ur-013 ur-015 ur-054 ur-056 ur-061 (concat); ur-003 ur-013 ur-015 ur-054 (rrf). Gains: ur-035 ur-043 ur-063.
- v2 terms: ur-013 ur-015 ur-027 ur-034 ur-056 ur-065 ur-097 (rewrite, concat); NONE (rrf, the only config with zero losses on this set; gains ur-041 ur-063).

dev:
- baseline hyde: q0142 q0299 q0398 q0507 q0639 q0993 q0994 q1025 q1055 (rewrite); +q0286 q1061 (concat); q0142 q0299 q0398 q0994 q1055 (rrf). Gains: q0140 q0829 q1038.
- baseline terms: 13 rows (rewrite: q0142 q0299 q0304 q0370 q0386 q0634 q0639 q0822 q0941 q0993 q1043 q1055 q1070); 11 (concat); q0142 q0299 q0993 (rrf). Gains: q0836 q1038 (plus q0140/q0297 under the other modes).
- v2 hyde: q0142 q0299 q0398 q0993 q0994 q1055 (rewrite); q0142 q0299 q0398 q0993 q0994 q1061 (concat); q0299 q0994 q1055 (rrf). Gains: q0140 (+q0297 under concat).
- v2 terms: 13 rows (rewrite); 13 (concat); q0142 q0299 q0993 q0994 (rrf). Gains: q0836 (q0140 under rrf).

disjoint60: hyde breaks q0007 q0130 q0182 q0658 q0680 q0888 (baseline rewrite; fewer under concat/rrf, v2); terms breaks
q0007 q0126 q0658 q0680 q0887 q0888 (baseline rewrite/concat), q0126 q0680 q0887 q0888 (rrf), q0001 added under v2 rewrite. Gains: q0097 (terms).
rep40: hyde breaks rep-012 rep-020 rep-039 (rewrite), rep-012 rep-020 (concat), rep-012 (rrf); terms breaks rep-012 rep-020 rep-026 rep-039
(rewrite/concat), rep-012 (rrf). Gains: rep-031 rep-040 (hyde-rrf), rep-031 (hyde rewrite/concat), rep-002 (terms-rrf).
The two rep40 hyde-rrf "gains" (rep-031 Tang_Fei.md, rep-040 Benjamin_Scheuer.md) pulled the .md note back ahead of the same-content
wiki .html twin it had been beaten by at baseline - a format-twin flip, not a semantic rescue.

### Why it fails (the failure modes the ticket asked to name)

1. **Generic boilerplate pulls in sibling files.** A financial question ("Amazon's FY2017 effective tax rate") gets a hyde passage that reads
   like every 10-K's boilerplate ("the document details the financial obligations..."), so NIKE_2021_10K, BESTBUY_2023_10K and
   COSTCO_2021_10K jump to rank 1 (dev q1025/q1055/q1061, q0993). The rewrite ADDED exactly the high-frequency words (10-K, financial
   statements, millions) that the lexical ranking already scores well.
2. **Hallucinated terms pull wrong files.** `terms`: ur-061's rewrite invented "MIMIC-IV, clinical data" (MIMICIT is an instruction dataset),
   ur-013 invented "P625" (a specific Wikidata property), ur-054 invented "vector database". `hyde`: dev q0836 ("what's the topic of UNIT 14?")
   got the confident hallucination "Unit 14 is dedicated to the topic of advanced analytical methods" - an invented topic matching a file the
   question never named.
3. **Vague questions get vaguer, not better.** dev q0142 ("how many pages include figures which have humans") -> "page inventory, figure
   statistics, human representation": generic to every file in the corpus; lost at R@1 under all six configs in both routings.
4. **Format twins flip.** rep-020 (Panchalimedu .md vs .html) and rep-039 (Alexander_Wade_House .docx vs .html): the rewritten passage
   matches the SIBLING file's header slightly better, swapping rank 1 and 2.
5. **What the rewrites did rescue** (v2 terms-rrf: ur-041 "Democrats pandemic handling", ur-063 "active learning ... without labels"; dev:
   q0140 "last 4 chapters in the table of contents", q1038 "Netfilx") are exactly the rows whose original question carries no distinctive
   term at all - but the rescue count (2 on unsealed100) is always smaller than the break count, and RRF, which keeps the original ranking in
   the fusion, is uniformly the least-harmful mode (dev terms: rrf -1.3pp vs rewrite -13.5pp). If this is ever retried, rrf + a
   low-confidence trigger is the only defensible shape.

### Cost proxy (Qwen relay tokens, measured; 504 rewrites total)

| set | rows | hyde in/out (total) | terms in/out (total) | mean total/rewrite |
| --- | ---: | ---: | ---: | ---: |
| unsealed100 | 100 | 14558 / 4045 (18603) | 15458 / 5295 (20753) | 186 / 208 |
| dev | 82 | 12134 / 3295 (15429) | 12872 / 4390 (17262) | 188 / 211 |
| disjoint60 | 50 | 7466 / 2137 (9603) | 7916 / 2407 (10323) | 192 / 206 |
| rep40 | 20 | 2848 / 752 (3600) | 3028 / 999 (4027) | 180 / 201 |

About 180-210 tokens per rewrite -> on a hosted Flash-Lite-class model that is an ESTIMATED 0.5-1 s per question (estimate, not a
measurement; the relay calls here ran ~1 s each on Qwen3.8-27B).

### Gate outcome

| config | unsealed100 dR@1 (need >=+2pp) | dev dR@1 (need >=0) | worst other-set dR@1 | verdict |
| --- | ---: | ---: | ---: | --- |
| baseline+hyde-rewrite | -1.0 | -7.4 | -12.0 | negative |
| baseline+hyde-concat | -2.0 | -8.6 | -10.0 | negative |
| baseline+hyde-rrf | -3.0 | -4.9 | -4.9 | negative |
| baseline+terms-rewrite | -1.0 | -13.5 | -20.0 | negative |
| baseline+terms-concat | -1.0 | -9.8 | -20.0 | negative |
| baseline+terms-rrf | -1.0 | -1.3 | -8.0 | negative |
| v2+hyde-rewrite | -3.0 | -6.1 | -8.0 | negative |
| v2+hyde-concat | -3.0 | -4.9 | -6.0 | negative |
| v2+hyde-rrf | -2.0 | -2.5 | -2.5 | negative |
| v2+terms-rewrite | -6.0 | -14.7 | -15.0 | negative |
| v2+terms-concat | -5.0 | -14.7 | -15.0 | negative |
| v2+terms-rrf | +2.0 | -3.7 | -8.0 | negative (passes u100 only, fails dev) |

Conclusion: query expansion / HyDE is NOT adopted for file routing. The 0.5-1 s a 10 s answer budget could afford is better spent on
generated file cards (aliases/tickers/summaries - the next lever in the practices doc) than on rewrites, which on this corpus inject
hallucinated or generic terms that lexical scoring cannot discount. The flags (`--query-rewrite`/`--rewrite-mode`/`--rewrite-variant`) and
`scripts/gen_query_rewrites.py` stay in the repo for future re-testing; the rewrite cache lives under gitignored `out/routing/hyde/`.
Tests: `tests/test_eval_routing_345.py` (13 tests: mode semantics, RRF ordering, missing-rewrite fallback, CLI validation).

## Vision OCR backend (ticket 336)

A third OCR backend, `OCR_BACKEND=vision`: for the images/pages the ingest
already flags for OCR, the SAME bytes the local path would have read (an
embedded-object crop or the 200-dpi `pdf_page` render) are sent to a hosted
vision model through OpenRouter (`src/voice_agent/rag/vision_ocr.py`), and the
model's transcription + figure description becomes the OCR chunk text through
the existing `filter_lines`/`chunk_ocr_text` path (the line filter is bypassed
for this backend only, so table rows and "Figure:" lines are never dropped).
Which items are flagged is unchanged; the Pi keeps parsing, FTS5 and routing —
the vision model is just a model call used for preprocessing. Default stays
`local` and the existing backends are byte-identical.

Run (offline-safe until it actually spends):

```bash
export OCR_BACKEND=vision
export VISION_OCR_MAX_USD=0.50            # REQUIRED — no default
# optional:
# export VISION_OCR_MODEL=google/gemini-3.1-flash-lite   # the default
# export VISION_OCR_LEDGER=out/vision_ocr_ledger.csv     # the default
# export VISION_OCR_CACHE=out/vision_ocr_cache.sqlite    # the default
# export VISION_OCR_WORKERS=4                            # prefetch parallelism
python -m voice_agent.rag.ingest <src> <out.db> --ocr ...
```

The key is read from `~/.secrets/openrouter/api-key.txt` at call time (never
logged, never in any exception). The request is one chat-completions POST to
OpenRouter: system prompt = the module constant `VISION_PROMPT` (transcribe
all readable text in reading order, one table row per line with cells
separated by " | ", then "Figure:" lines for charts/figures with title, axes,
series and readable values; never invent numbers; plain text only; reply
exactly `NO_TEXT` when there is nothing readable), temperature 0,
`max_tokens` 1500, and `"usage": {"include": true}` so the reply carries the
exact `usage.cost`. `NO_TEXT` yields no chunk. Vision chunks store a fixed
`ocr_confidence` of 0.9 and the provenance engine_version `vision:<model>`.

Cost rails (all enforced client-side, all testable offline):

- hard spend cap: `$VISION_OCR_MAX_USD` is required in vision mode; the
  append-only CSV ledger (`timestamp,model,tokens_in,tokens_out,cost_usd,
  sha256_16,cached`) carries its total over between runs, and a call is
  refused — item skipped with a note, ingest continues — when the total plus a
  0.002 USD pre-call estimate would pass the cap
- content-addressed cache: key = sha256(image bytes + model + VISION_PROMPT);
  a hit costs nothing and is recorded with `cached=1`
- 60 s per-call timeout, one retry on 429/5xx/timeout with 2 s backoff, then
  the item is skipped (never the ingest)
- `engine_available()` in vision mode is an offline check (key file exists and
  the cap is valid); if it fails the existing "no engine" skip path applies

`vision_ocr.prefetch(items)` issues up to `$VISION_OCR_WORKERS` (4) calls in
parallel threads and serves the results from the cache; the ingest loop itself
stays sequential (see the ticket's Execution Log). No results yet: the
measurement is to rebuild the dev corpus with this backend and re-run the dev
lane against `dev-reader-2a` (no OCR) and `dev-reader-301d` (RapidOCR O-1).

## Per-file cards (ticket 360)

Verdict: **ADOPT (cards + routing v2, weight 1.0)** — the gate passes:
unsealed100 R@1 0.950 -> 0.970 (+2.0 pp over the v2 baseline, the ticket 345
gate bar), dev R@1 unchanged (0.732), dev R@10 up 0.878 -> 0.890, and no set
loses more than 1 pp R@1. Bare cards (no v2) miss the dev gate on
disjoint60 (observation only, -2 pp R@1, 1 of 50 rows), so the adoptable
config is cards on top of v2. The card field stays OFF by default
(`DOC_CARDS_V2` / `DbIndex(cards_v2=...)`); flag-off ranking is
byte-identical (all 82 dev questions, and the baseline/v2 runs reproduce the
ticket 338/339/345 numbers exactly).

Idea (docs/research/RAG-TECHNIQUES-FABLE-2026-12-03.md rank 1): routing is
the largest failure class, and ticket 345 showed that extra terms coming from
the QUERY (HyDE/rewrites) drift. So the extra terms come from the DOCUMENT:
`scripts/gen_file_cards.py` gives every corpus file one card — its real
title, a few aliases, a <= 2-sentence summary and 5-10 short spoken-style
questions the file answers (the repo's HyPE / document-augmentation idea) —
written by one cheap model call per file from the ingest-time title/headings/
column names plus the first ~3,000 characters of text. Rules in the prompt:
only facts stated in the input, no invented numbers or names, questions must
be answerable from the file, no file extensions. Cards are cached by file
sha256 (`out/cards/<parent>-<stem>.jsonl`), so they are a one-time pre-parse
cost; query time is unchanged.

Indexing: the card text (title + aliases + summary + questions, one token
bag) is its own weighted field of the lexical file ranking — the
IDF-weighted overlap of the query terms with the card tokens counts at
`cards_weight` of the body channel's weight (ticket grid: 0.5 / 1.0). A file
whose body does not match but whose card does still becomes a candidate —
that is the whole point. Source: the corpus DB's `file_cards_v2` table, a
`<db>.cards.jsonl` sidecar, or an explicit jsonl/DB path; `DbIndex(...,
cards_v2=...)` or `DOC_CARDS_V2` (default OFF), `scripts/eval_routing.py
--cards <jsonl or db> --cards-weight <w>`.

Cards generated (free Qwen relay, thinking off; 0 failures, coverage 1.0 on
every corpus): corpus25 25/25, unsealed500 482/482, disjoint 46/46, standin
370/370. Tokens per file: 1106 in / 256 out (corpus25), 1246 / 265
(unsealed500), 893 / 229 (disjoint), 1316 / 271 (standin).

Routing results (R@1 / R@3 / R@10 / never-in-top-10):

| set (n) | baseline | v2 | cards (w1) | cards+v2 (w1) | cards05 | cards05+v2 |
| --- | --- | --- | --- | --- | --- | --- |
| dev (82) | .720 / .793 / .878 / 10 | .732 / .841 / .878 / 10 | .720 / .817 / .890 / 9 | **.732 / .841 / .890 / 9** | .720 / .805 / .890 / 9 | .732 / .841 / .890 / 9 |
| unsealed100 (100) | .910 / .960 / .990 / 1 | .950 / 1.000 / 1.000 / 0 | .960 / .980 / .990 / 1 | **.970 / 1.000 / 1.000 / 0** | .920 / .980 / .990 / 1 | .980 / 1.000 / 1.000 / 0 |
| disjoint60 (50, obs) | .600 / .620 / .620 / 19 | .600 / .620 / .620 / 19 | .580 / .620 / .680 / 16 | .600 / .620 / .640 / 18 | - | - |
| rep40 (20, obs) | .550 / .800 / .900 / 2 | .550 / .800 / .900 / 2 | .600 / .850 / .950 / 1 | .600 / .850 / .950 / 1 | - | - |

Weight choice (tuned on dev only, the tiny 2-value grid): w=1.0 beats
w=0.5 on dev R@3 (cards: .817 vs .805; cards+v2 ties at .841) and ties on
R@10, so 1.0 is the adopt weight. (On unsealed100, w=0.5 + v2 scores 0.980
with no lost rows — observed, not tuned on.)

Rows moved (cards+v2 w1 vs v2, and cards w1 vs baseline):

- unsealed100 cards vs base: R@1 gained ur-010, ur-021, ur-035, ur-041,
  ur-043; lost none.
- unsealed100 cards+v2 vs v2: gained ur-021, ur-035, ur-041; lost ur-088
  ("On my Huawei phone, how do I move text from Notepad into a text
  message?") — the HONOR Watch GS Pro guide's card ("...published by Huawei
  Technologies...") out-ranked the gold nova y70 guide (rank 1 -> 2). The
  one loss class: brand tokens in a card pulling the sibling device's guide.
- dev: R@1 unchanged in every config; all card configs pull q0933
  ("who is the presenter of this slide?") into the top 10 (never-in-top-10
  10 -> 9) — a deictic slide question the body match never found.
- disjoint60 cards vs base: lost q0680 at R@1 (the -2 pp); gained
  q0403/q0649/q0727 at R@10. cards+v2 loses nothing at R@1.
- rep40 cards (both weights): gained rep-001, rep-027 at R@1, lost rep-038
  ("Anders_Grubb.docx" vs the same person's wiki HTML page — the html card's
  fuller bio summary wins); gained rep-036 at R@10.

Cost: 923 files carded for ~1.16 M input + 0.24 M output relay tokens
(free). Gemini projection at the conservative $0.30/M in + $2.50/M out
(1246 in / 265 out per file, unsealed500 mean): 500 files ≈ 0.62 M in /
0.13 M out ≈ **$0.19 in + $0.33 out ≈ $0.52** (under $1.10 even at 2x for
retries). A paid Gemini carding pass over a 500-file corpus costs about the
price of one judge run.

Notes / caveats:

- Flag-off identity: `t360-base` reproduces the ticket 338/345 baseline runs
  exactly on all four sets and `t360-v2` reproduces dev-v2, u100-v2 and
  disjoint60-v2-final. The one exception, rep40-v2-final (0.500 R@1, written
  2026-12-02 during the 339 tuning), does not reproduce under the current
  constants (0.550, = baseline): pre-existing 339 tuning-state drift, not
  caused by this ticket (the base run, which exercises the same code path
  without the card field, reproduces exactly).
- disjoint60/rep40 are SEALED observation-only sets; the card numbers there
  are reported, not tuned on (no tuning notes, per the harness refusal).
- Cards never block: a failed file simply has no card; the generator aborts
  loudly only on 8 consecutive relay failures.
- Files: `scripts/gen_file_cards.py`, `src/voice_agent/rag/dbindex.py`
  (`parse_cards_v2`, `load_card_tokens`, the card channel in
  `_file_ranking`), `scripts/eval_routing.py` (`--cards`,
  `--cards-weight`), `tests/test_file_cards_v2_360.py` (15 tests),
  `docs/tickets/360-file-cards-v2.md`.

## Multi-file on v2 (ticket 349)

The two flag-gated arms that make the v2 whole-document lane answer questions that need facts from
two or more files, measured free (local Qwen relay, `Qwen/Qwen3.8-27B`, temperature 0,
`enable_thinking` off — the relay always runs without thinking) on the UNSEALED 18-row dev set
`eval/multifile_dev/questions.jsonl` (8 two_file, 6 multi_hop, 2 computed_single_file_pair, 2
decoys; 16 answerable). The blind sealed set (`eval/multifile/`) was never read or run. Both flags
default OFF; with both off the wholedoc lane is byte-identical to the pre-349 wiring (pinned by
offline tests: same prompt, same schema, same one top file, same ticket-281 guards, one model call).

### The arms

- **Arm A — multi-file reader (`DOC_MULTIFILE`)**: when the question names two or more things
  (segment split on and/or/versus/commas + a closed comparison-cue list), the reader context is
  the overall top file plus the best file of each question segment (the shared `_file_ranking`,
  de-duplicated, capped at the reader's existing char limit, lower-priority files dropped whole).
  The reader may answer from 1 to 4 verbatim quotes, one per file it uses (each quote checked
  against the text of the file it is attributed to); a `calc` may combine numbers from different
  quotes (ticket-281 safe AST, operands checked in the quote digits). A `web` reply is a miss
  (`none`), never forwarded: the user's own data is never sent to the web, and a missing fact is
  an honest miss, never a guess.
- **Arm B — bounded tool loop (`DOC_TOOL_LOOP`)**: the same questions through a loop of at most
  **three model calls** under the same wall-clock budget, with LOCAL tools `search_files` (ranked
  names + one-line cards), `read_file` (capped file text) and `calc` (safe AST) — no model call per
  tool. The loop is seeded with the wholedoc lane's own top-file retrieval (a zero-context loop
  would need search + read + read + answer = four calls and can never answer a two-file question
  inside three calls: the first, unseeded measurement was 0/16 on `tool_call_budget`). Same
  verification and result shape as arm A: quotes verbatim per file in hand, operands in the quotes,
  a missing fact an honest miss; a tool call on the last allowed reply is a miss
  (`rejected.check == "tool_call_budget"`), not a silent fourth call.

### Results (dev set, one run per arm, 2026-12-03)

| arm | answerable right (16) | answered wrongly | abstained | decoys refused (2) | model calls | tokens in | s/row p50 / max |
|---|---|---|---|---|---|---|---|
| baseline (both flags off) | 2 (mfd-012, mfd-014) | 0 | 14 (10 `web`, 4 `none`) | 2 of 2 | 18 | 151,761 | 2.2 / 6.2 |
| arm A (`DOC_MULTIFILE=1`) | 11 | 1 (mfd-005) | 4 (mfd-007, -008, -011, -013) | 2 of 2 | 18 (1/row) | 566,679 | 4.6 / 20.6 |
| arm B (`DOC_TOOL_LOOP=1`) | 4 (mfd-001, -011, -013, -014) | 0 | 12 (11 `tool_call_budget`, 1 `calc_operand_absent`) | 2 of 2 | 53 | 577,209 | 4.0 / 15.2 |

Baseline reproduces the blind-set finding (the flag-off wholedoc lane defers most multi-file
questions to `web`); the decoys are refused by every arm, as before.

**Arm A per-row** (right 11: mfd-001, -002, -003, -004, -006, -009, -010, -012, -014, -015, -016):

- mfd-005 **wrong (reader)**: the quotes are right ("Anders Grubb (born 1944)", "Phil Spence
  (March 13, 1954 …)"), the calc is right (1954 − 1944 = 10), but the answer flips the direction
  ("Phil Spence is older"). The one confident wrong answer of the run; the baseline abstained on
  this row, so against the acceptance bar ("0 new wrong answers versus baseline") it counts as a
  new wrong answer even though it is not a regression of a row the baseline answered right.
- mfd-007 **abstain (retrieval)**: the second fact's file is not among the 3 retrieved (an
  unrelated arXiv paper ranked for the "gate code" segment); the reader honestly said none.
- mfd-008 **abstain (verification by design)**: both dates retrieved and quoted correctly; the
  model asked the safe calculator for `days_between(2025-05-02, 2026-11-28)` — the ticket-281 AST
  is numbers-only and vetoes the call, so the row is an honest miss.
- mfd-011 **abstain (retrieval + verification)**: a two-paper hop; only one of the two papers was
  retrieved, and the answer's acronym (the 300-series volume name) is not in the retrieved text, so
  the ticket-281 acronym check vetoes it.
- mfd-013 **abstain (reader)**: both files retrieved, but the reader could not lift the recording
  date and said none.

**Arm B**: safe but below the bar. Zero wrong answers, both decoys refused, the three-call budget
is hard (a fourth call does not exist) and the verification caught one ungrounded calc
(mfd-016, `calc_operand_absent`) instead of answering it. Accuracy is 4/16 — the structural limit
is the budget: with two tool calls available before the answer, every row must spend them
perfectly (find the second file, read it, answer), and the relay model re-searches or mis-resolves
file names often enough that 12 of 16 rows exhaust the budget. The ticket's fallback applies:
**ship arm A; arm B stays behind its flag as the measured alternative** (a larger call budget is a
follow-up decision, not made here).

### Adoption verdict

- **Arm A**: 11/16 ≥ the 8/16 bar; 0 wrong on decoys; 1 wrong answer overall (mfd-005, reader
  direction flip on a row the baseline abstained). Meets two of the three acceptance criteria
  outright; the third ("0 new wrong answers versus baseline") is missed by exactly that one row.
  Adoption is the owner's call: the mechanism behind the one wrong answer is a reader error with
  the verification doing its job (quotes and calc were in fact correct — the direction flip is
  outside the guard's reach), and the 4 abstains are honest misses, 2 of them retrieval shortfalls.
- **Arm B**: does not meet the 8/16 accuracy bar (4/16) at the three-call budget. Safe on every
  other criterion. Not recommended for adoption at this budget.
- Flag-off regression: none — the flags-off path is pinned byte-identical by the offline tests
  (`pipeline/tests/test_multifile_349.py`: the flag-off contract incl. call counts and content;
  `test_doc_narration_290.py` updated to the same effect). The two pipeline test failures present
  on `exp/h349` HEAD before this ticket (`test_docs_first_routing.py::test_docs_miss_fallthrough_is_logged`,
  `test_docs_wiring.py::test_relative_corpus_baby_onit_resolves_to_repo_root`) are environment
  failures, unchanged by this work.
- Paid runs recommended after the owner's permission: re-measure arm A on the blind sealed
  multi-file set (18 docs-only rows) with the production-class reader, and one Gemini wholedoc
  pass on the same dev set for the reader-direction check on mfd-005-style rows. Estimate at the
  ticket-334 ledger prices ($0.30/M in, $2.50/M out) from arm A's measured geometry (566.7k
  tokens in / 2.3k out for 18 rows on this corpus ≈ 31.5k in per row): each 18-row Gemini
  wholedoc pass ≈ **$0.18** (≈ $0.17 input + ≈ $0.01 output); the Qwen judge stays free.
  Both recommended passes together ≈ **$0.36**, comfortably under the ticket-334 default caps.

## Multi-file revision (ticket 367)

Ticket 349 shipped arm A (multi-file wholedoc context, `DOC_MULTIFILE`) at 11/16
right on the dev set, with 3.73x the flag-off baseline's input tokens (566,679),
a max row of 20.6 s, one wrong answer (mfd-005, a reader direction flip) and
four abstains (mfd-007, 008, 011, 013). Ticket 367 made the reader fast and
correct: bounded page windows per question segment instead of whole files, the
comparison direction decided in code instead of by the reader, and date
arithmetic (`days_between` / `years_between`) in the ticket-281 safe AST
calculator with quote-grounded date operands.

### The three changes

1. **Page windows per segment.** Each question segment (and the overall question)
   now takes its top-ranked file through `DbIndex.doc_window_context`: a file
   smaller than the per-file cap (12,000 chars) stays whole; a bigger one keeps
   a contiguous window of its best pages (IDF-weighted term matches, each with
   its neighbours, budget-capped). A paginated file's first two pages (the
   abstract/lead pages, where a paper's headline numbers sit) are always in the
   window; a page-less file (HTML/wiki/notes) gets the same treatment at chunk
   level - the file's own chunks scored by the query's term hits, best chunks
   with their neighbours - instead of a fixed prefix, which cut file tails. The
   merge keeps at most 4 files / 50,000 chars total (tuned up from 3/30k on the
   dev set: the 3-file cap dropped the needed file on rows whose merge order put
   it fourth). Caps live in `voice_pipeline/doc_reader.py`
   (`MULTIFILE_PER_FILE_CHARS` / `MULTIFILE_TOTAL_CHARS` / `MULTIFILE_MAX_FILES`);
   the production `doc_context` MCP tool takes an opt-in `per_file_max_chars`
   (default 0 = the flag-off behaviour, unchanged).
2. **Comparison direction in code.** For comparison questions (older/younger,
   larger/smaller, earlier/later, more/fewer, higher/lower, ...), the reader
   returns the two operands (entity + value + the verbatim quote in the file
   that backs it) plus the comparison kind in its JSON reply; the code resolves
   the winner and the difference and OVERRIDES the spoken answer
   ("Anders Grubb is older, by about 10 years (1944 versus March 13, 1954).").
   No extra model call; the direction is deterministic. Any broken comparison
   (missing operand, value not in its quote, type mismatch, tie, zero difference,
   inverted chart rank) is a refusal, never a guess. A ratio/amount question
   ("How many times bigger...") asks for a quantity the calc computes, so on
   those a missing comparison object is a passthrough, not a veto.
3. **Date arithmetic in the safe calculator.** `parse_date` (ISO, "26 February
   1962", "March 13, 1948", bare year, invalid dates rejected) and
   `days_between(a, b)` / `years_between(a, b)` in the ticket-281 AST calc
   (exactly two constant date/year args; every other expression shape still
   rejected). New veto `date_operand_absent`: a date the calc uses must appear
   in the verified quotes (year, and day + month when given). Number words
   ("number nine") parse and are quote-backed in words.

### Results (dev set, 18 rows, Qwen relay, 2026-12-03)

| | flag-off baseline | 349 arm A (whole files) | 367 arm A (windows) |
|---|---|---|---|
| right (of 16 answerable) | 2/16 | 11/16 | **12/16** |
| wrong | 0 | 1 (mfd-005) | **0** |
| abstained | 14 | 4 (007/008/011/013) | 4 (002/007/011/013) |
| decoys | 2/2 | 2/2 | 2/2 |
| tokens in (total) | 151,761 | 566,679 (3.73x) | **146,035 (0.96x)** |
| seconds p50 / max | 2.3 / 6.8 | 4.6 / 20.6 | **3.2 / 7.3** |

Per-row gate (no row above 6x its flag-off tokens): 17/18 - the one over is
mfd-007 (7.08x), the unanswerable row whose evidence files were never ingested.
Flag-off re-run at HEAD: 151,785 tokens (the 24-token delta is the preflight
call; content unchanged) - the flag-off path is unaffected.

Fixed versus 349: **mfd-005** (direction in code, spoken above) and **mfd-008**
(`days_between("2 May 2025", "28 November 2026")` = 575, quote-grounded).
The only regression is **mfd-002** (right -> abstain): the relay put an ellipsis
inside an otherwise correct quote and the verbatim check vetoed it - model-side
variance, verification doing its job. mfd-007/011/013 remain honest misses
(missing corpus evidence / acronym absent from retrieved text / the reader
cannot lift the date).

Tests: `pipeline/tests/test_multifile_349.py` 73 passed (window caps/neighbours/
small-files-whole, the full comparison-word polarity matrix, ties and every
broken-shape refusal, date parsing incl. invalid forms, `days_between` in the
safe calc, ratio passthrough, decoys still refused); `tests/test_multifile_349.py`
(root) 15 passed; ruff clean.
