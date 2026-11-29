# Adversarial Review C — MMLongBench-Doc Findings & Plan

Date: 2026-11-29 · Reviewer: `agy` (read-only research audit) · Repo: `AI-231-ME4-w250`  
Primary sources audited: `out/mmlongdoc/{run,score,diagnose}-dev*.{jsonl,json,md}`, `out/mmlongdoc/extraction-dev.{jsonl,md}`, `out/mmlongdoc/calibration-50.md`, `eval/mmlongdoc/{questions.jsonl,manifest.json,hand_r0_dev.json}`, raw PDFs in `out/mmlongdoc/corpus25/corpus/`, `out/mmlongdoc/corpus25/corpus.db`, and source code in `pipeline/src/voice_pipeline/{ask_documents.py,doc_answer.py,agent_server.py}`, `src/voice_agent/rag/{fts5.py,dbindex.py,docindex.py,images.py,ocr.py,ingest.py}`, `src/doc_chat/corpus.py`, `scripts/{bench_mmlongdoc.py,bench_mmlongdoc_diagnose.py,bench_mmlongdoc_extraction.py,mmlongdoc_eval_score.py}`. All empirical numbers below are recomputed directly from repo primary artifacts (**VERIFIED**); no external unverified claims are relied upon.

## Executive Summary & Verdict Table

| # | Belief Under Attack | Verdict | Bottom-Line Finding |
|---|---|---|---|
| 1 | Faithful-lane 16.6% (`14/82`) vs 12.9% (`11/82`) bare is a real lift | **WEAK** | Exact sums are `13.58/82` vs `10.58/82` (+3 rows, 0 losses, McNemar two-sided $p=0.25$, NS). Mechanism is causal on `file_has` (+2/82) but fallback yielded `1/44` (2.3%) at +88 calls & 21.6s max latency (>6s prod budget). |
| 2 | Qwen & Gemini equivalence proves answerer is not the bottleneck | **WRONG** | Confounded test: Gemini ran in **bare** mode, scored by Qwen, behind broken retrieval & strict checker; `score-dev-gemini.md:3` falsely prints `local Qwen`. Behavior diverges sharply: Gemini cites wrong files (`87.8%` vs `100%`), accepts an unanswerable (`q0292`), and solved `q1061` before Qwen truncated it. |
| 3 | Text extraction is minor (`0 FOUND-INDEPENDENT-ONLY`; `31 ABSENT-BOTH` = derived) | **WRONG** | Ticket 275 missed broken-CMap garbage (`afe620b9` p. 1–7, `q0375`/`q0366`), outlined vector text (`afe620b9` p. 8, `q0364`), embedded chart images (`c31e6580` p. 12, `q0935`), and false-flagged 4 verbatim-present rows (`q0285`/`q0936`/`q0985`/`q0237`). Its `62%` table pass matched `"ebit"` inside `"debit"`. |
| 4 | `>=27/82` not self-contained caps score; shared vs per-PDF metric | **WEAK** | Real ceiling exists (~15–22 rows, not 60/82: 19/23 accepted rows were Qwen-judged R0, 10 scored >0; hand-rated `q0382` scored `1.0`!). Keep shared-corpus for prod regression, add `--doc-scoped` as co-primary diagnostic metric. |
| 5 | 29/76 bare-`none` rows had ZERO retrieved passages -> #1 lever | **WRONG** | **0/109 rows had zero passages** (`calls>=1` on all 109; `top_files_retrieved` non-empty on all 82). The 29 `calls=1` `none` rows hit a real fallback-bypass bug (`ask_documents.py:1138,1184`) when Qwen emits `web_question`. Real FTS5 bug is flat-`OR` boilerplate drowning + `per_big=4`. |
| 6 | Qwen typed extractor + vendored rules are a fair scorer | **WEAK** | `eval_score.py:76-81` dead `.rstrip("million")` (`q1022`), `:83` paren-strip (`q0996`), `×`/`x` (`q0985`), and upstream gold errors (`q0380` 100x lac bug, `q1084` AMCOR-on-BestBuy, `q0936` typo) under-score `dev-faithful` by ~3.0 pp (`16.6% -> 19.5%`, or `20.7%` counting `q0380`). Unanswerable `1.0` is inflated by `lane:none`/`check_failed`. |
| 7 | Plan order: (1) zero-passage (2) calc (3) P6 (4) T5 OCR (5) A/B | **WRONG** | #1 does not exist; P6 (`key_absent`) is XS/zero-cost and should precede calc & retrieval; harness bugs & fallback-bypass are missing. Re-sequenced into <=8 changes for the 3-day pre-deploy window (post-deploy branch only; frozen release untouched). |
| 8 | Methodology: 82-row dev overfitting, 91-row test, 100-Q power | **WEAK** | A 100-Q (or 69 in-scope test) run CANNOT detect a 3-pp lift (McNemar needs >=6 net wins at 0 losses for $p<0.05$; 80% power for 3 pp needs ~435 in-scope Qs). Bundle orthogonal wins before one locked test run, or sample a fresh disjoint test-2 from untouched PDFs. |
| 9 | Orchestrator errors & unmeasured factors | **CRITICAL** | 10 ranked errors/blind spots led by the phantom 29 zero-passage rows, hidden CMap/outlined-PDF loss, 60s vs 6s prod budget mismatch, bare-mode `diagnose` re-asks, and ungraded `calibration-50.md`. |

---

## 1. Belief 1 — "Faithful-lane baseline is 16.6% (14/82) vs 12.9% (11/82) bare; the lift is real."

**Verdict: WEAK** — Mechanistically real on 2 `file_has` rows (+2.4 pp), economically poor on fallback (+1/44 firings), statistically non-significant on $n=82$ ($p=0.25$), and headline fractions `14/82` and `11/82` are misstated.

### Evidence (Recomputed from `score-dev.json` vs `score-dev-faithful.json`, `run-dev-faithful.jsonl`)
- **Exact scores are partial-credit sums, not integer counts:**
  - `dev` (bare): `8` full (`1.0`) + `3` partial (`q0285=0.9130`, `q0936=0.9167`, `q0985=0.75`) = **`10.5797 / 82 = 12.90%`** (not `11/82 = 13.41%`).
  - `dev-faithful`: `11` full (`1.0`) + `3` same partial = **`13.5797 / 82 = 16.56%`** (not `14/82 = 17.07%`).
- **Exact paired diff (`diff -u score-dev.json score-dev-faithful.json`):** Only **3 rows** changed score (all `+1.0`, `0` losses):

| QID | Bare -> Faithful Status | `calls` / `fallback` | Latency (s) | Mechanism |
|---|---|---|---|---|
| `q0382` | `none` -> `accepted` (`0 -> 1.0`) | `3` / `"search"` | `5.36s` | Catalog fallback (ONLY win out of **44** fallback firings = **2.3% yield**) |
| `q0939` | `check_failed` -> `accepted` (`0 -> 1.0`) | `1` / `null` | `2.65s` | `file_has` cleared `key_absent` (ITC Hotels dividend `3,02,16,492.00`) |
| `q0982` | `check_failed` -> `accepted` (`0 -> 1.0`) | `1` / `null` | `2.83s` | `file_has` cleared `key_absent` (`"no"`) |

- Three other rows flipped `none -> check_failed` (`q0584`, `q0993`, `q0994`; all `calls=3, fallback="search"`, score `0 -> 0`).
- **Paired significance test (exact McNemar / binomial sign test):** With $b=3$ wins and $c=0$ losses, two-sided exact $p = 2 \times (0.5)^3 = \mathbf{0.25}$ (one-sided $p=0.125$). Not significant at $\alpha=0.05$ (requires $\ge 6$ wins with $0$ losses for $p=0.031$).
- **Hidden production-budget violation:** `scripts/bench_mmlongdoc.py` runs `ask_documents` with `budget_s=60.0` (verified in `run-dev-faithful.jsonl`), whereas production sets `DOCS_TURN_BUDGET_S = 6.0` (`pipeline/src/voice_pipeline/agent_server.py:142,873,1071`). Fallback added +88 LLM calls (+0.81 calls/Q) and drove latencies up to **21.6s** (`q0304`), **21.5s** (`q0395`), **7.6s** (`q0281`), **6.9s** (`q0303`), with `q0382` itself at **5.36s** (borderline timeout in prod).

### What to Do
1. Report exact partial-credit sums (`13.58/82`) alongside full-credit counts (`11/82`).
2. Keep `file_has` (zero extra LLM calls, +2 clean rescues), but **measure faithful-lane at `budget_s=6.0`** (production parity) and fix the fallback-bypass/query bugs (Belief 5) before claiming fallback pays for its +88 LLM calls.

---

## 2. Belief 2 — "Qwen answers and Gemini answers are equivalent, so the answerer is not the bottleneck."

**Verdict: WRONG** — The experiment is doubly confounded (bare lane + broken retrieval + Qwen extractor) and CANNOT isolate answerer skill. Worse, the two models behave **qualitatively differently** on the rows they attempt.

### Evidence (Recomputed from `run-dev-gemini.jsonl`, `score-dev-gemini.json`, `score-dev-gemini.md`)
1. **Confounders invalidating the comparison:**
   - **Bare mode only:** All `109/109` rows in `run-dev-gemini.jsonl` have `"calls": 1` and no `lane_mode`/`fallback` fields (predates ticket 276). Comparing bare-Gemini vs bare-Qwen when ~70%+ of rows miss the evidence page or die in bare `_run_checks` (`file_has=None`) creates a severe **floor effect**.
   - **Hardcoded wrong label:** `out/mmlongdoc/score-dev-gemini.md:3` prints `answerer: local Qwen` because `scripts/bench_mmlongdoc.py:1575` hardcodes that string!
   - **Qwen-only extractor bias:** `score-dev-gemini.json` used Qwen as extractor. On `q1061`, Gemini gave a complete correct answer (`"Amazon recognizes lease costs on a straight-line basis, regardless of deferred payment terms like rent holidays"` vs Qwen bare `none`), and **Qwen's extractor truncated it to `"on a straight-line basis"` -> score `0.0`!**
2. **Discordant behavior proves they are NOT equivalent:**

| Metric (dev, n=109 / 82 in-scope / 24 unans) | Qwen (bare) | Gemini (bare) | Delta / Evidence |
|---|---|---|---|
| Outcome split (`accepted / check_failed / none`) | `20 / 13 / 76` | `21 / 22 / 66` | Gemini attempts **+10 more** answers, fails **+9 more** checks |
| `cited_file == doc_id` (when file cited) | `33/33 (100%)` | `36/41 (87.8%)` | Gemini cited **5 wrong PDFs**, 2 **accepted** (`q0140`, `q0299`)! |
| Unanswerable accuracy | `24/24 (100%)` | `23/24 (95.8%)` | Gemini falsely accepted `q0292` (answered `990.48`) |
| Exact answerable diffs (`score-dev` vs `score-dev-gemini`) | Won `q0285` (`0.913`), `q0936` (`0.917`) | Won `q0281` (`1.0`, lucky guess on visual color!), **solved `q1061`** (robbed by Qwen extractor) | `q0936`: Gemini failed `quote` check by inserting `"the"` in `"and the Snipping Tool"`; `q0237`: Gemini quoted XML wrapper `date="2026-11-28"`! |

### What to Do
1. Never cite `dev-gemini` as proof that the answerer is not a bottleneck.
2. **To actually isolate the answerer:** Run Qwen vs Gemini on **oracle gold evidence pages** (single-PDF, no FTS5 noise) for the ~35 text/table rows where the gold answer or operands are verified present in `corpus.db`, logging raw pre-checker JSON replies and scoring with dual/human check. Until then, treat Qwen's answerer ceiling (especially multi-step calc & quote adherence) as **unmeasured**.

---

## 3. Belief 3 — "Text extraction is a minor cause (ticket 275): 0 `FOUND-INDEPENDENT-ONLY`; 31 `ABSENT-BOTH` are 'derived values'."

**Verdict: WRONG** — Ticket 275's methodology is structurally blind to **three real PDF extraction failure modes** (corrupted font CMap, outlined vector text, embedded bitmap charts) and misclassified **4 verbatim-present rows** as `ABSENT-BOTH` due to brittle string normalization. Its `62%` table integrity pass rate is also invalid.

### Evidence (Hand Audit of 15 of the 31 `ABSENT-BOTH` Rows Against Raw PDFs & `corpus.db`)
Direct visual + text inspection of raw PDFs via `read_file` and `corpus.db` reveals 4 distinct buckets hidden inside the 31 `ABSENT-BOTH` rows:

| QID | PDF (Evidence Page) | Gold | Actual Ground Truth (Verified from Raw PDF / `corpus.db`) | True Category |
|---|---|---|---|---|
| `q0375` | `afe620b9...pdf` (p. 2) | `['5.3%', '5.2%']` | **Clean printed prose** on p. 2 (`"growth was 5.3% and 5.2%"`), but ALL 3 extractors (`pypdf` 9,201c, `pdfminer` 16,027c, `pypdfium2` 2,469c) emit **100% CMap symbol garbage** (`! " # $%&`). Missed by `<20 chars` scanned check (`0` scanned pages reported in `extraction-dev.md:58`)! | **HIDDEN EXTRACTION LOSS (broken CMap)** |
| `q0366` | `afe620b9...pdf` (p. 2) | `2.4%` | Both operands (`6.7%`, `4.3%`) are plain prose on the same broken-CMap p. 2. | **HIDDEN EXTRACTION LOSS (broken CMap)** + derived |
| `q0364` | `afe620b9...pdf` (p. 8) | 8 bankers (`"Unioon..."`) | All 8 bank names visually printed on p. 8 as **vector outlines**; text layer has only running header `"GODFREY PHILLIPS INDIA LIMITED\n20"` (34 chars >= 20 -> **0 scanned pages** + `images.py:144` skips because no bitmap object!). Gold also has typo `"Unioon"`. | **HIDDEN EXTRACTION LOSS (vector outlines)** |
| `q0935` | `c31e6580...pdf` (p. 12) | `2006 vs. 2005 Results` | Slide has 142 chars of title/footer (`>=20`), while the chart subtitle is inside an **embedded bitmap image**. | **HIDDEN EXTRACTION LOSS (embedded chart)** |
| `q0285` | `2310.07609v1.pdf` (p. 5) | `4. The final prediction result with rationale.` | **VERBATIM IN DB** (lane scored `0.913`!). Marked `ABSENT-BOTH` solely because `norm_gold` (`bench_mmlongdoc_extraction.py:90-102`) does not strip trailing `.`! | **FALSE ABSENT-BOTH (script bug)** |
| `q0936` | `c31e6580...pdf` (p. 6) | 6 items (`"Mircosoft..."`) | **ALL 6 VERBATIM IN DB** (lane scored `0.917`!). Marked `ABSENT-BOTH` solely because upstream gold misspells `"Mircosoft"` and `gold_in_text` demands 6/6 exact! | **FALSE ABSENT-BOTH (gold typo)** |
| `q0985` | `2305.14160v4.pdf` (p. 1) | `2.5x` | **VERBATIM IN DB as `2.5×`** (U+00D7, lane scored `0.75`!). `norm_gold` fails to fold `× -> x`. | **FALSE ABSENT-BOTH (Unicode `×`)** |
| `q0237` | `698bba...pdf` (p. 3) | `2009-07` | **VERBATIM IN DB as `"July 2009"`** (p. 3). Only failed ISO-date formatting. | **FALSE ABSENT-BOTH (date format)** |
| `q0380` | `afe620b9...pdf` (p. 18–19) | `83672770` | Both operands verbatim (`109,638.91 - 25,966.14 = 83,672.77` lacs). **UPSTREAM GOLD BUG:** annotator multiplied lacs by 1,000 instead of 100,000! Our lane answered `83672.77` and got `0.0`! | **Derived + GOLD BUG (100x)** |
| `q0303` | `2305.13186v3.pdf` (p. 5) | `245` | `20% * 1225 = 245`; `1225` is in prose, `20%` is in a figure bar chart. | Derived + chart |
| `q1016`/`q1017` | `COSTCO_2021_10K.pdf` (p. 38,52) | `10314` / `11407` | Composite total-debt + operating leases; contradicts Costco's explicit `"Long-term debt: 7,491"` / `7,531` line items. | Derived / ambiguous gold |
| `q1032`/`q1039` | `COSTCO_2021_10K.pdf` (p. 53) | `253.3` / `30.3%` | Operands verbatim in DB (`120.1+133.2`, `(74762-57391)/57391`). | Genuinely derived |
| `q1055`/`q1079` | `AMAZON_2017_10K` / `BESTBUY_2023_10K` | `0.202` / `0.627` | Operands verbatim in DB (`769/3806`, `9912/15803`), flattened into multi-line 10-K tables. | Genuinely derived |
| `q0286`/`q0941` | `2310.07609v1` / `936c0e2c` | `Yellow` / `Blue` | Visual colors of figure rectangle / company logo — **mis-tagged as in-scope text**. | Pure vision (bad filter) |
| `q1084` | `BESTBUY_2023_10K.pdf` (p. 40) | `51.286` | Question asks about **`"AMCOR'FY 2020"`** on `BESTBUY_2023_10K.pdf` (gold `51.286` = BestBuy's `1795/35`)! | **CORRUPTED BENCHMARK ROW** |

- **Additional verified extraction defect:** On `698bba...pdf` p. 17 (Table 3), `pypdfium2` dislocates the table header (`Year Aurora Giltner Hampton...`) and cell `430` to the bottom of the page below all data rows.
- **Why Ticket 275's "Table integrity 62% pass rate" (`extraction-dev.md:71`) is invalid:** `extraction-dev.jsonl` checks whether a substring label + *any* digit appears in *any* chunk of the PDF. Consequently:
  - `q1084` (AMCOR in BestBuy!) **PASSED** table integrity because `"ebit"` matched the substring inside **`"debit card"`** on p. 45 (`extraction-dev.jsonl:82`)!
  - `q0639` **PASSED** by matching `"Subtask"` in p. 2 prose + `"Total"` in p. 21 code; `q0939` **PASSED** on p. 11 (ITC Ltd) instead of p. 13 (ITC Hotels).
  - `q0380` **FAILED** solely because `"Shareholders' funds"` used ASCII `'` vs PDF curly `’`.

### What to Do
1. **Add PDF font-garbage & outlined-page detection** (printable-alphanumeric ratio / control-char rate, and low-alpha pages regardless of bitmap presence) to route pages like `afe620b9` p. 1–8 to OCR (`pdf_scan_page`), rather than relying on `tchars < 20 and bitmap_area >= 0.5`.
2. Fix `bench_mmlongdoc_extraction.py` normalization (strip trailing punctuation, fold `×`/`’`, require word-bounded table checks on gold `evidence_pages`) before citing its counts again.

---

## 4. Belief 4 — "At least 27/82 dev questions are not self-contained (`hand_r0_dev.json`); shared 25-PDF corpus caps the score."

**Verdict: WEAK (Directionally true, quantitatively exaggerated and methodologically inconsistent)**

### Evidence (Recomputed from `diagnose-dev-faithful.jsonl`, `score-dev-faithful.json`, `hand_r0_dev.json`)
1. **Qwen's `60/82` "R0 hard ceiling" (`diagnose-dev-faithful.md:39`) is directly refuted by our own scores:**
   - Of the **23 accepted** rows in `dev-faithful`, Qwen judged **19/23 (82.6%)** as `self_contained=false`!
   - Of those 19 Qwen-labelled R0 rows, **10 scored `> 0`** (`q0285=0.913`, `q0370=1.0`, `q0382=1.0`, `q0507=1.0`, `q0509=1.0`, `q0832=1.0`, `q0836=1.0`, `q0936=0.917`, `q0982=1.0`, `q0985=0.75`), and 2 more (`q0380`, `q0996`, `q1022` — actually **3 more!**) were answered **correctly** and only lost to scorer/gold bugs! That is **13/19** right on rows Qwen called "unrecoverable R0"!
2. **Audit of `eval/mmlongdoc/hand_r0_dev.json` (`27` not_self_contained, `16` self_contained):**
   - Only the 43 bare no-answer rows were hand-rated (selection bias: accepted rows were never rated).
   - **`q0382`** (`"How many quizzes are there in units 4, 5, and 6 combined?"`) was hand-rated **`not_self_contained`**, YET `dev-faithful` **retrieved the exact right PDF and scored `1.0`!**
   - **8 other** hand-rated `not_self_contained` rows have distinctive phrases and **already retrieved the gold PDF in top-3** (`diagnose-dev-faithful.jsonl`): `q0141` (`"Columbia University"` -> quoted exact 3 authors, failed `names_numbers`), `q0281` (`"question-guidue reasoning"`), `q0286` (`"QA model and Reasone moduler"`), `q0584` (`"'INF' logos"`), `q0634` (`"program execution function names"`), `q0994` (`"page 62 ... introduction of the scholarship"`), `q1073` (`"fiscal year ending January 28, 2023"` -> uniquely identifies `BESTBUY_2023_10K.pdf` #1!), plus `q0264` (`"Section Internet Industry in the slides"`, only failed because the PDF had 0 chunks).
   - True unrecoverable shared-corpus R0 ceiling on dev is **~14–18 rows** (~17–22%), NOT 27–60 rows — and ~10 of the 82 rows also require vision/color/layout (`q0142`, `q0275`, `q0280`, `q0281`, `q0286`, `q0297`, `q0393`, `q0584`, `q0829`, `q0941`).
3. **Shared-corpus vs per-PDF metric for Ticket 269 A/B:**
   - Official MMLongBench-Doc is **1 PDF per question**; pooling 25 PDFs conflates multi-file routing with document reading/table/calc comprehension.
   - However, ME4 in production searches a user's multi-file corpus, so dropping shared-corpus would blind us to cross-file hallucinations (like Gemini's `q0140`/`q0299`).

### What to Do
1. **Report BOTH metrics side-by-side** for Ticket 269 A/B:
   - **Shared-corpus (25-PDF)** as the production-faithful regression metric (guarding cross-file precision & unanswerable safety).
   - **`--doc-scoped` (per-PDF, filtering FTS5 to `row["doc_id"]`)** as the co-primary diagnostic metric for extraction/retrieval-within-doc/calc/checker improvements (zero R0 noise, apples-to-apples with upstream MMLongBench-Doc).

---

## 5. Belief 5 — "29 of 76 bare-`none` rows had ZERO retrieved passages (ticket 276) -> #1 lever."

**Verdict: WRONG (100% FABRICATED CAUSE — 0 of 109 rows had zero retrieved passages!)**

### Evidence (Ironclad Code + Artifact Proof)
1. **`0/109` rows returned zero passages:**
   - In `pipeline/src/voice_pipeline/ask_documents.py:1066-1070`, empty passages return `DocResult("none", sources=[])` immediately with **`calls=0`** (`DocResult.calls` defaults to `0` at L110).
   - Verified in `run-dev.jsonl`: **`109/109` rows have `"calls": 1`**. Verified in `run-dev-faithful.jsonl`: **`0/109` rows have `"calls": 0`** (`62` have `calls=1`, `3` have `calls=2`, `44` have `calls=3`).
   - Verified in `diagnose-dev-faithful.jsonl`: **`0/82` in-scope rows have `"top_files_retrieved": []`** — every single row retrieved 3 files!
   - Why FTS5 almost never returns 0 passages: `src/voice_agent/rag/fts5.py:78-84` (`_build_match_query`) strips only 52 stopwords (`src/doc_chat/corpus.py`) and joins up to 64 tokens with **`OR`** (`"t1" OR "t2" OR ...`). Any 1 token hit across 3,613 chunks returns passages.
2. **What ACTUALLY happened on the 29 `calls=1, fallback=null` `none` rows (a REAL production bug!):**
   - Breakdown of `status == "none"` in `run-dev-faithful.jsonl` (72 total; 76 in bare): `40` have `calls=3, fallback="search"`, `3` have `calls=2, fallback=null` (`q1042`, `q1048`, `q1061`), and **`29` have `calls=1, fallback=null`**.
   - The orchestrator subtracted `76 - 44 - 3 = 29` and guessed they exited at `L1068` (`if not passages`)!
   - **Actual code path (`ask_documents.py:1138-1142` -> `L884-887` -> `L1184-1186`):**
     ```python
     # L1138-1142: fallback ONLY fires if BOTH answer AND web_question are falsy!
     if (
         fallback_context is not None
         and (status == "none" or status == "web")
         and not reply.get("answer")
         and not reply.get("web_question")
     ):
     ```
     When Qwen returns `{"status": "none", "answer": null, "web_question": "<self-contained query>"}` — which happens disproportionately on **self-contained financial questions** (`q1018`, `q1036`, `q1041`, `q1043`, `q1044`, `q1045`, `q1046`, `q1055`, `q1057`, `q1058`, `q1070`, `q1079`, `q1084`, `q0941`, `q0366`) — L1138 **skips `_maybe_fallback`**! Then `_run_checks` (L884-887) sees `status != "web"` and empty `answer` -> returns `"answer_empty"` -> L1184-1186 returns `DocResult("none", calls=1)` **with fallback completely bypassed!**
   - **Secondary fallback bug (`ask_documents.py:1323-1326`):** When fallback picks a file (`elif fb_file:`), it runs `await context(fb_file)` — searching FTS5 for the **filename string** instead of searching the question *within* `fb_file` (useless on MD5-hash filenames and pulls cover pages instead of answer tables!).
3. **5 Concrete Dev Traces Through `tokenize()` -> `_build_match_query()` -> `file_context` (`dbindex.py:385-481`) -> `ask_documents`:**
   The REAL retrieval defect is the **opposite** of zero passages: flat-`OR` boilerplate drowning + `per_big=4` chunk cap on 75–96 page 10-Ks.

| QID (Gold PDF & Pages) | `_build_match_query()` Output (Boilerplate in **bold**) | `file_context` Top Files & Pages Retrieved | `ask_documents` Faithful Outcome & Root Cause |
|---|---|---|---|
| `q1041` (`NIKE_2021_10K.pdf`, p. 59, 61) | `"fy2021" OR "inventory" OR "turnover" OR "ratio" OR "nike" OR` **`"round"`** `OR` **`"answer"`** `OR` **`"two"`** `OR` **`"decimal"`** `OR` **`"place"`** | `COSTCO_2021_10K`, `2303.05039v2`, `AMAZON_2017_10K` — **Nike missed top-3!** | `none`, `calls=1, fallback=null`. `fy2021` doesn't match `FISCAL 2021`; boilerplate drowned `"nike"`; `web_question` bypassed fallback! |
| `q1042` (`NIKE_2021_10K.pdf`, p. 59, 61) | `"receive" OR "turnover" OR "fy2021" OR "nike" OR` **`"round"`** `OR` **`"answer"`** `OR` **`"two"`** `OR` **`"decimal"`** `OR` **`"place"`** | `NIKE_2021_10K` **p. [4, 25, 26]** (missed p. 59, 61) | `none`, `calls=2, fallback=null`. Retrieved Nike, but `per_big=4` pulled MD&A text instead of Income Statement/Balance Sheet; fallback proposed no usable query. |
| `q1045` (`NIKE_2021_10K.pdf`, p. 59, 61) | `"cash" OR "conversion" OR "cycle" OR "fy2021" OR "nike" OR` **`"round"`** `OR` **`"answer"`** `OR` **`"two"`** `OR` **`"decimal"`** `OR` **`"place"`** | `NIKE_2021_10K` **p. [25, 85, 95]** (missed p. 59, 61) | `none`, `calls=1, fallback=null`. Wrong pages (cash-flow notes, not statements) + `web_question` bypassed fallback! |
| `q1055` (`AMAZON_2017_10K.pdf`, p. 38, 64) | `"amazon" OR "fy2017" OR "effective" OR "tax" OR "rate" OR` **`"round"`** `OR` **`"answer"`** `OR` **`"three"`** `OR` **`"decimal"`** | `AMAZON_2017_10K` **p. [12, 21, 29]** (missed p. 38, 64) | `none`, `calls=1, fallback=null`. `"effective" OR "tax"` hit risk-factor/MD&A pages instead of Income Statement (p. 38) / Tax Note (p. 64) + fallback bypassed! |
| `q1070` (`BESTBUY_2023_10K.pdf`, p. 40) | `"change" OR "best" OR "buy" OR "gross" OR "margin" OR "fy2022" OR "fy2021" OR` **`"round"`** `OR` **`"answer"`** `OR` **`"two"`** `OR` **`"decimal"`** `OR` **`"place"`** | `BESTBUY_2023_10K` **p. [26, 27, 32, 66]** (missed p. 40) | `none`, `calls=1, fallback=null`. Boilerplate + `"fy2022"` mismatch missed Consolidated Statements of Earnings (p. 40) + fallback bypassed! |

### What to Do
1. **Discard the "zero-passage retrieval" hypothesis immediately.**
2. Fix `ask_documents.py:1138-1142` so `status == "none"` triggers `_maybe_fallback` even when Qwen sets `web_question`, and fix `L1323-1326` so `fb_file` searches the **question inside that file** (`source = fb_file`).
3. Strip question-format boilerplate (`round`, `decimal`, `places`, `answer`, `format`, `list`, `example`) and expand `FY20XX -> 20XX` in `_build_match_query()`, plus bump `per_big` / add adjacent-page expansion in `dbindex.py:385-481`.

---

## 6. Belief 6 — "Qwen typed extractor + vendored official rules are a fair scorer."

**Verdict: WEAK** — Multiple verified bugs in the vendored scorer, Qwen extractor, and upstream gold under-score `dev-faithful` by **~3.0 to 4.1 pp** (`16.6%` reported vs `19.5%–20.7%` true accuracy on accepted rows), while unanswerable accuracy (`100%`) is artificially inflated.

### Evidence (Recomputed from `score-dev-faithful.json`, `score-dev-gemini.json`, `scripts/mmlongdoc_eval_score.py`, `scripts/bench_mmlongdoc.py`)
1. **Verified scorer & extractor defects on the 23 accepted `dev-faithful` rows:**

| QID | Lane Spoken Answer | Qwen Extracted | Gold | Official Score | True Score | Verified Bug |
|---|---|---|---|---|---|---|
| `q1022` | `$41,190 million` | `"$41,190 million"` | `41190` | **`0.0`** | **`1.0`** | **Dead code in `mmlongdoc_eval_score.py:76-81`:** `if s.endswith("million"): s.rstrip("million").strip()` discards return value (missing `s =`) AND commas aren't stripped -> `float()` fails! |
| `q0996` | `Nottingham Trent International College (NTIC)` | `"Nottingham Trent International College (NTIC)"` | `NTIC` | **`0.0`** | **`1.0`** | **`mmlongdoc_eval_score.py:83`:** `re.sub(r'\s*\([^)]*\)', '', s)` deletes `(NTIC)` before ANLS! |
| `q0985` | `2.5×` | `"2.5"` | `2.5x` | **`0.75`** | **`1.0`** | Qwen extractor dropped `×` (and scorer doesn't fold `× -> x`). |
| `q0936` | All 6 devices verbatim | 6-item list | `"Mircosoft..."` | **`0.917`** | **`1.0`** | Upstream gold typo `"Mircosoft"` penalized `min(ANLS)`. |
| `q0285` | `"The final prediction result with rationale"` | same | `"4. The final... rationale."` | **`0.913`** | **`1.0`** | Numbered-list prefix `"4. "` + trailing `.` penalty. |
| `q0380` | `83672.77` (lacs) | `"83672.77"` | `83672770` | **`0.0`** | **`1.0`*** | **Upstream gold bug:** `109,638.91 - 25,966.14 = 83,672.77` lacs; annotator multiplied by `1,000` instead of `100,000` (100x wrong!). |
| `q1061` (Gemini) | `"Amazon recognizes lease costs on a straight-line basis, regardless of deferred payment terms like rent holidays"` | `"on a straight-line basis"` | full sentence | **`0.0`** | **`~1.0`** | **Qwen extractor truncation bug** robbed Gemini of a full correct answer! |

2. **Quantified net mis-scoring on `dev-faithful` (`n=82`):**
   - Official score: `13.58 / 82 = 16.56%`.
   - Fixing just the 5 unambiguous scorer/extractor/typo penalties (`q1022`, `q0996`, `q0985`, `q0936`, `q0285`): `+2.42` points -> **`16.00 / 82 = 19.51%`** (**+2.95 pp**).
   - Also crediting `q0380` (where our lane computed the exact right value `83672.77` against a 100x-wrong gold): **`17.00 / 82 = 20.73%`** (**+4.17 pp**).
   - Additionally, `q1084` (`"AMCOR'FY 2020"` assigned to `BESTBUY_2023_10K.pdf`!) is an unfixable corrupted gold row, `q1016`/`q1017` have disputed debt definitions, and ~10 rows (`q0142`, `q0275`, `q0280`, `q0281`, `q0286`, `q0297`, `q0393`, `q0584`, `q0829`, `q0941`) are vision/color-dependent yet not marked `out_of_scope_vision`.
3. **Unanswerable accuracy (`24/24 = 100%`) is trivially inflated:**
   - `scripts/bench_mmlongdoc.py:1399-1414` maps **every** `status="none"` AND **every** `status="check_failed"` directly to `"Not answerable"`.
   - Thus a broken retriever, 0-chunk slide deck (**4 of the 24** dev unanswerables sit on the 2 zero-chunk PDFs: `q0256`, `q0261`, `q0273`, `q0276`), or `key_absent` rejection receives 100% free credit! On `dev-gemini`, `check_failed` rows like `q0400` and `q0635` still scored `1.0`.
4. **Ungraded Ticket 269 calibration gate:** `out/mmlongdoc/calibration-50.md` was generated on bare `dev` where **40/50 rows** had `lane:none`/`check_failed` (trivial `"Not answerable"` agreement) and was **never graded** (all 50 checkboxes blank). On the ~10–23 *spoken* rows, Qwen already failed on `q1022`, `q0985`, and Gemini's `q1061` — well below Ticket 269's 90% / $\kappa \ge 0.80$ gate if measured on spoken rows!

### What to Do
1. **Keep the vendored official rules untouched** as the external comparison baseline, **AND add a `score_clean` shadow metric** in `bench_mmlongdoc.py` that fixes unit/comma stripping (`q1022`), keeps parenthetical acronyms (`q0996`), and folds `× -> x` (`q0985`).
2. **Stratify unanswerable reporting** into: `abstained_clean (none, >0 chunks)`, `abstained_empty_pdf (0 chunks)`, and `rescued_by_checker (check_failed)`.
3. **Grade calibration strictly on spoken (`accepted`) rows** (all 23 `dev-faithful` accepted rows + 20 accepted rows from `--doc-scoped`), not padded with `lane:none` rows.

---

## 7. Belief 7 — "Ranked plan: (1) zero-passage retrieval, (2) numeric calc path, (3) `key_absent` (P6), (4) T5 OCR, (5) A/B on faithful lane."

**Verdict: WRONG (Wrong #1 item, inverted effort/EV order, missing critical harness & production bugs)**

### Critique of the Current Plan
1. **#1 ("zero-passage retrieval") does not exist (`0/109` rows).** Spending engineering time on a phantom `if not passages` failure wastes the pre-deploy window. The real bugs behind the 29 `calls=1` rows are (a) `ask_documents.py:1138-1142` skipping fallback whenever Qwen sets `web_question`, and (b) FTS5 flat-`OR` boilerplate drowning + `per_big=4` on 10-Ks.
2. **#3 (P6 `key_absent`) should precede #2 (calc) and retrieval.** P6 is XS (~25 lines in `ask_documents.py:691-745`), zero latency/RAM cost, and rescues already-retrieved verbatim-correct dev rows (`q0676`, `q1025`, `q1083`, `q1060`, `q1032`) immediately.
3. **Missing from the plan entirely:**
   - **Harness / diagnostic bugfixes + `--doc-scoped` mode** (`bench_mmlongdoc.py` drops `rejected`/`calc`; `diagnose.py` re-asks in BARE mode and truncates `check_failed` to top-3 hiding `calc: 2/14`; `score-*.md` hardcodes `local Qwen`). Without these, every A/B iteration is flying half-blind.
   - **PDF CMap-garbage & outlined-vector page detection** (`afe620b9` p. 1–8) + **`ocr.py:276-280, 359-360` bug** (`filter_lines(text)` with `raw_lines=None` is a no-op that overwrites RapidOCR confidence with `0.9`).
   - **Production latency parity (`budget_s=6.0`):** Evaluating fallback changes only at `budget_s=60.0` hides 7–21s timeouts that fail in `agent_server.py:142,873`.
4. **3-day pre-deploy sequencing (CRITICAL constraint: frozen release is crash-class only; ALL work below lands on the post-deploy branch, never touching the frozen deploy):**
   - **Day 1 (safe measurement lock):** Land harness fixes + `--doc-scoped` + `score_clean` shadow + `budget_s=6.0` flag (Changes #1–#2, `SAFE-TO-IMPLEMENT-NOW`); run clean baseline (`dev` shared + `dev` `--doc-scoped` + `budget_s=6.0`) and grade spoken calibration.
   - **Day 2 (zero-dep, zero-ingest text-lane wins — after owner sign-off):** Land P6 `_key_absent` (#3) -> `_eval_calc`/`names_numbers_ok` rounding & constants (#4) -> `ask_documents` fallback-bypass & `fb_file` fix (#5), measuring cumulative lift after each on dev.
   - **Day 3 (retrieval + ingest decision):** Land FTS5 boilerplate/`FY20XX`/`per_big` (#6); if dev lift is confirmed, decide whether to queue CMap/outlined detection + T5 OCR (#7–#8) before the single locked test-split run. Defer Docling/external PDF parsers until after the text+OCR ceiling is measured.

---

## 8. Belief 8 — "Methodology risks: dev overfitting on 82 rows, protecting the 91-row test split, is 100-Q enough for a 3-point change?"

**Verdict: WEAK / HIGH RISK — A 100-question run CANNOT detect a 3-point change (severely underpowered!), and the 82-row dev split is already heavily "seen."**

### Exact Statistical Power & Minimum Detectable Effect (MDE) Math
From `eval/mmlongdoc/questions.jsonl`: the held-out **`test`** split has **91 total rows** = **`69` in-scope answerable** + `16` unanswerable + `6` `out_of_scope_vision`.

1. **Single-run confidence interval around baseline $p = 0.17$:**
   - Standard error $\text{SE} = \sqrt{p(1-p)/N}$:
     - At $N = 100$: $\text{SE} = \sqrt{0.17 \times 0.83 / 100} = 0.0376 \implies$ 95% CI is **$\pm 7.4\text{ pp}$** (`[9.6%, 24.4%]`).
     - At $N = 69$ (actual test in-scope): $\text{SE} = \sqrt{0.17 \times 0.83 / 69} = 0.0452 \implies$ 95% CI is **$\pm 8.9\text{ pp}$** (`[8.1%, 25.9%]`).
2. **Paired A/B test (exact McNemar / binomial test on discordant pairs $b$ wins, $c$ losses):**
   - A **+3 pp** lift on $N = 100$ is at best **$b = 3, c = 0$** (zero regressions!). Exact two-sided $p = 2 \times (0.5)^3 = \mathbf{0.25}$ (far from $0.05$). With even 2 regressions ($b = 5, c = 2$), two-sided $p = \mathbf{0.453}$.
   - **Minimum net wins for two-sided $p < 0.05$ at $c = 0$:** **$b \ge 6$** ($p = 2 \times 0.5^6 = 0.03125$) $\implies$ MDE at 0 regressions is **+6.0 pp** on $N = 100$, and **+8.7 pp (`6/69`)** on the actual test split! With 3 regressions ($c = 3$), you need $b \ge 12$ ($p = 0.035$, **+9.0 pp** on $N=100$, **+13.0 pp** on $N=69$).
   - **Required $N$ for 80% power ($\alpha = 0.05$, two-sided) to detect a 3-pp paired lift:** Using Connor's paired-proportion approximation $N \approx \frac{(z_{0.975}\sqrt{\psi} + z_{0.80}\sqrt{\psi - \Delta^2})^2}{\Delta^2}$ with $\Delta = 0.03$ and a low 1% regression rate ($p_{10}=0.04, p_{01}=0.01 \implies \psi = 0.05$):
     $$N \approx \frac{(1.96\sqrt{0.05} + 0.8416\sqrt{0.0491})^2}{0.03^2} = \frac{(0.4383 + 0.1865)^2}{0.0009} \approx \mathbf{434\text{ in-scope questions}}$$
   - **At $N = 69$ (test split), 80% power (two-sided $\alpha=0.05$, $p_{01}=0.01$) requires $\Delta \approx \mathbf{+12\text{ to }+14\text{ pp}}$** (~9–10 net wins)!

### Dev Overfitting & Concrete Test-Split Protection Protocol
- **Overfitting reality:** We have already read individual dev questions (`q0382`, `q1022`, `q1041`, `q0364`, etc.). Any rule tuned to specific dev tokens (`"Mircosoft"`, `"AMCOR"`, specific 10-K phrasing) will inflate dev without generalizing. Every fix in §10 is therefore restricted to **general domain-agnostic mechanisms** (FY/fiscal folding, rounding tolerances, CMap-garbage detection, fallback-bypass bug).
- **Test-split protection protocol:**
  1. **Zero inspection:** Never read `split == "test"` rows, errors, or diagnoses until final scoring.
  2. **Pre-register ONE bundled candidate:** Do NOT spend the 91-row test split testing individual +2 pp tweaks. Bundle all orthogonal improvements (P6 + calc + fallback-bypass + FTS5 + OCR) until cumulative dev lift is **$\ge +12\text{ pp}$** (shared) / **$\ge +18\text{ pp}$** (`--doc-scoped`), freeze the exact commit SHA and CLI command in a tracking note, then run `test` **once**.
  3. **Expand held-out statistical power if needed:** `eval/mmlongdoc/manifest.json` only used 25 of the 135 PDFs (200 of 1,091 parquet rows). If a decision genuinely hinges on a 3–5 pp delta, sample a fresh disjoint **`test2`** split (~300–400 in-scope rows from untouched PDFs) rather than re-running the 69-row test split.

---

## 9. Belief 9 — Everything the Orchestrator Got Wrong or Never Measured (Ranked by Decision Impact)

| Rank | Error / Unmeasured Gap | Primary Evidence | Decision Impact |
|---|---|---|---|
| **1** | **Fabricated #1 lever: "29 zero-passage rows"** | `run-dev*.jsonl`: `0/109` rows have `calls=0`; `diagnose-dev-faithful.jsonl`: `0/82` have empty `top_files_retrieved`. The 29 `calls=1` rows hit the `web_question` fallback-bypass bug (`ask_documents.py:1138,1184`). | Would have wasted the pre-deploy window fixing a non-existent `if not passages` branch while missing the real fallback-bypass bug! |
| **2** | **Hidden PDF font-CMap & vector-outline extraction loss** | `afe620b9...pdf` p. 1–7 (CMap garbage, 2,469–16,027 chars) & p. 8 (34-char header, vector bank list); `c31e6580` p. 12 (142-char slide + bitmap chart). All reported `0` scanned pages (`extraction-dev.md:58`). | Falsely ruled out extraction loss and guarantees `<20 chars` T5 OCR won't recover broken-CMap/outlined PDFs! |
| **3** | **10x latency budget mismatch (`60s` bench vs `6s` prod)** | `agent_server.py:142,873` enforces `DOCS_TURN_BUDGET_S = 6.0`; `run-dev-faithful.jsonl` hit **21.6s** (`q0304`), **21.5s** (`q0395`), **7.6s** (`q0281`), **5.36s** (`q0382`). | Faithful fallback gains measured at 60s may silently time out in real voice turns! |
| **4** | **`bench_mmlongdoc_diagnose.py` re-asks in BARE mode & hides `calc` failures** | `diagnose.py:418-424` omits `file_has` & `fallback_context`; `:708` `most_common(3)` truncated `calc` (2/14) out of the report; `:632,669` hardcode stale numbers `62`/`20`. | Distorted the failure breakdown that drove the whole ranking! |
| **5** | **Ungraded Ticket 269 calibration gate (`calibration-50.md`) + padded denominator** | `calibration-50.md` has 0/50 boxes graded, 40/50 rows are trivial `none`/`check_failed`, and Qwen extractor already failed `q1022`, `q0985`, Gemini `q1061`. | Official scorer reliability on spoken answers violates Ticket 269's own prerequisite! |
| **6** | **Broken `fb_file` fallback path never measured** | `ask_documents.py:1323-1326` runs `await context(fb_file)` — FTS5-searching for the **filename** instead of the question within that file. | Catalog-picked files (especially MD5-hashed PDFs) cannot retrieve the answer page. |
| **7** | **Run logs omit `DocResult.rejected` & `DocResult.calc`** | `bench_mmlongdoc.py:1013-1042` (`record_from_result`) drops both fields, forcing non-deterministic LLM re-asks in `diagnose.py`. | Prevents deterministic, zero-cost root-cause tracking across runs. |
| **8** | **Invalid `62%` table-integrity regex & mis-scored `dev-faithful`** | `extraction-dev.jsonl:82` matched `"ebit"` inside `"debit card"` on AMCOR/BestBuy `q1084`; `mmlongdoc_eval_score.py:76-83` cost `q1022`, `q0996`; `q0380` has 100x gold error. | Understated faithful accuracy by 3.0–4.2 pp and hid real table-flattening damage. |
| **9** | **`dev-gemini` bare-only + hardcoded `local Qwen` label** | `run-dev-gemini.jsonl` has `calls=1` on all 109 rows; `bench_mmlongdoc.py:1575` hardcodes `answerer: local Qwen`. | Invalidated the "answerer is not the bottleneck" conclusion. |
| **10** | **Misstated headline fractions (`14/82`, `11/82`) & unanswerable inflation** | True sums are `13.58/82` and `10.58/82`; 4/24 dev unanswerables sit on 0-chunk PDFs and `check_failed` gets free unanswerable credit. | Overstated safety on unanswerables and blurred exact win counts. |

---

## 10. IMPLEMENTATION PLAN

Ordered by **expected value / (effort × risk)**. **Frozen release rule:** zero changes below touch the frozen deploy (crash-class only); all land on the post-deploy branch. Every item that changes spoken answers, ingest output, or dependencies is tagged **`NEEDS-OWNER-DECISION`**.

### Summary Ranking Table

| # | Change | Files & Lines | Effort | Est. Dev Lift (Shared / `--doc-scoped`) | Tag |
|---|---|---|---|---|---|
| 1 | Harness telemetry, `--doc-scoped`, `--budget-s`, fix `diagnose` & `score-*.md` | `bench_mmlongdoc.py:1013-1042,1575`; `bench_mmlongdoc_diagnose.py:418-424,632,669,708`; `bench_mmlongdoc_extraction.py:90-102` | S | Measurement unlock (0 direct lift; removes 3 blind spots) | **`SAFE-TO-IMPLEMENT-NOW`** |
| 2 | Shadow `score_clean` metric + stratified unanswerables + spoken calibration | `scripts/bench_mmlongdoc.py:1399-1435` | XS | Reveals hidden +3.0 pp (`q1022`,`q0996`,`q0985`) w/o touching official score | **`SAFE-TO-IMPLEMENT-NOW`** |
| 3 | P6 `_key_absent_tokens` normalization (FY/fiscal, space-collapse, unit stops) | `pipeline/src/voice_pipeline/ask_documents.py:691-745` | XS | **+2.5 to +6.0 pp** / **+4 to +8 pp** | **`NEEDS-OWNER-DECISION`** |
| 4 | `_run_checks` calc constants, rounding match, & `names_numbers_ok` decimals | `ask_documents.py:210-223,938-965`; `doc_answer.py:400-409` | S | **+2.5 to +7.0 pp** / **+6 to +12 pp** | **`NEEDS-OWNER-DECISION`** |
| 5 | Fix `ask_documents` fallback-bypass on `web_question` + `fb_file` scoped search | `pipeline/src/voice_pipeline/ask_documents.py:1138-1142,1323-1326` | S | **+1.2 to +5.0 pp** / **+3 to +8 pp** (verify at `budget_s=6.0`) | **`NEEDS-OWNER-DECISION`** |
| 6 | FTS5 boilerplate strip + `FY20XX` expand + `per_big`/adjacent-page expansion | `src/voice_agent/rag/fts5.py:78-84`; `src/voice_agent/rag/dbindex.py:385-481` | M | **+3.5 to +9.0 pp** / **+8 to +16 pp** | **`NEEDS-OWNER-DECISION`** |
| 7 | PDF CMap-garbage & outlined-vector page detection for OCR queuing | `src/voice_agent/rag/images.py:144-165`; `src/voice_agent/rag/docindex.py:1476-1538` | M | **+1.2 to +3.5 pp** / **+2 to +5 pp** (on `afe620b9` + future scans) | **`NEEDS-OWNER-DECISION`** |
| 8 | Fix `ocr.py` `filter_lines` no-op/conf overwrite & enable T5 `--ocr` | `src/voice_agent/rag/ocr.py:276-297,359-360`; `src/voice_agent/rag/ingest.py:130-260` | M | **+2.5 to +6.0 pp** / **+4 to +9 pp** (2 empty PDFs + chart/CMap pages) | **`NEEDS-OWNER-DECISION`** |

---

### Change-by-Change Specification

#### 1. Harness Telemetry, `--doc-scoped`, `--budget-s`, & Diagnostic Fixes — **`SAFE-TO-IMPLEMENT-NOW`**
- **Files & lines:** `scripts/bench_mmlongdoc.py:1013-1042` (`record_from_result`), `:1575` (hardcoded `answerer`), CLI `cmd_run`; `scripts/bench_mmlongdoc_diagnose.py:418-424, 632, 669, 708`; `scripts/bench_mmlongdoc_extraction.py:90-102`.
- **Exact change:** (a) Persist `rejected`, `calc`, `answerer`, and `budget_s` in `record_from_result`; print real `answerer` in `score-*.md`. (b) Add `--doc-scoped` (filter `file_context` to `row["doc_id"]`) and `--budget-s` (default `60.0`, support `6.0` prod parity). (c) Pass `file_has` & `fallback_context` in `diagnose.py:418-424` (or read logged `rejected`), remove `most_common(3)` truncation at `:708`, replace hardcoded `62`/`20` at `:632,669` with dynamic counts. (d) Fix `norm_gold` trailing `.`, `× -> x`, `’ -> '` and word-bounded table regex in `bench_mmlongdoc_extraction.py`.
- **Acceptance test (dev):** `python scripts/bench_mmlongdoc.py run --split dev --doc-scoped --budget-s 6.0 --out out/mmlongdoc/run-dev-scoped.jsonl && python scripts/bench_mmlongdoc.py score --run out/mmlongdoc/run-dev-scoped.jsonl` — verify every JSONL row has `rejected`/`calc`/`answerer`, `diagnose` lists all `check_failed` reasons (including `calc`), and `score-*.md` matches `--answerer`.
- **Expected effect:** 0 direct accuracy change; eliminates 3 active measurement bugs and establishes true per-PDF & 6s-budget baselines.
- **Risk (prod / frozen):** **None** (benchmark scripts only; zero production imports).
- **Rollback:** `git revert <commit>`.

#### 2. Shadow `score_clean` Metric & Stratified Unanswerables — **`SAFE-TO-IMPLEMENT-NOW`**
- **Files & lines:** `scripts/bench_mmlongdoc.py:1399-1435` (scoring summary & unanswerable mapping).
- **Exact change:** Keep official vendored `score` column untouched; add a parallel `score_clean` field that (i) strips trailing unit words (`million`/`billion`/`thousand`) and commas before `float()` parsing, (ii) checks parenthetical acronyms (`NTIC` inside `... (NTIC)`) before paren stripping, and (iii) folds `× -> x`. Break down unanswerable accuracy into `none_with_chunks`, `none_zero_chunk_pdf`, and `check_failed`.
- **Acceptance test (dev):** Re-score existing `out/mmlongdoc/run-dev-faithful.jsonl` with `scripts/bench_mmlongdoc.py score --run out/mmlongdoc/run-dev-faithful.jsonl` -> official score stays `13.58/82 (16.6%)`, `score_clean` recovers `q1022`, `q0996`, `q0985` (`>=16.0/82`), and unanswerables report `4/24` on 0-chunk PDFs separately.
- **Expected effect:** Removes ~3.0 pp of scorer distortion during dev iteration while preserving 100% official-score comparability.
- **Risk (prod / frozen):** **None** (bench-only).
- **Rollback:** `git revert <commit>`.

#### 3. P6 `_key_absent_tokens` Normalization — **`NEEDS-OWNER-DECISION`** *(changes spoken-answer gating)*
- **Files & lines:** `pipeline/src/voice_pipeline/ask_documents.py:691-745` (`_key_tokens`, `_key_absent_tokens`, `_KEY_STOP`).
- **Exact change:** (a) Fold `fy(\d{4})` / `fy(\d{2})` to match `fiscal (\d{4})` or bare year `\d{4}` when `fiscal` is in the file. (b) Allow space/hyphen-collapsed match for multi-word compounds (`AlibabaCloud` <-> `Alibaba Cloud`, `BestBuy` <-> `Best Buy`). (c) Add non-entity financial/question format words (`fy`, `fiscal`, `usd`, `eur`, `inr`, `million`, `billion`) to `_KEY_STOP` so capitalized unit tokens do not trigger false `key_absent`.
- **Acceptance test (dev):** Run `scripts/bench_mmlongdoc.py run --split dev --lane faithful` + `score` + existing unit tests (`pytest tests/`). Expect `check_failed:key_absent` to drop by `>=3` rows (`q0676`, `q1025`, `q1083`, `q1060`) with **0** regressions on unanswerables (`24/24`) and **0** new wrong-file citations (`cited_file == doc_id` remains `100%`).
- **Expected effect:** **+2.5 to +6.0 pp** shared dev (`+2` to `+5` rows), **+4 to +8 pp** `--doc-scoped`. Honest uncertainty: high confidence on `key_absent` reduction, moderate uncertainty whether downstream `quote`/`names_numbers` catches 1–2 of those rows.
- **Risk (prod / frozen):** Low — only loosens false rejections where the file is already cited and quoted; risk of slightly higher false-accept if a different fiscal year matches (mitigate by requiring the exact 4-digit year to exist in the file). Never touch frozen deploy.
- **Rollback:** `git revert <commit>`.

#### 4. Calc Constants, Rounding Tolerance, & `names_numbers_ok` Decimals — **`NEEDS-OWNER-DECISION`** *(changes spoken answers)*
- **Files & lines:** `pipeline/src/voice_pipeline/ask_documents.py:210-223` (`_calc_result_forms`), `:938-965` (`_run_checks` calc block); `pipeline/src/voice_pipeline/doc_answer.py:400-409` (`names_numbers_ok`).
- **Exact change:** (a) Allow an explicit closed whitelist of mathematical constants (`{1, 2, 10, 100, 365, 366, 1000, 100000, 1000000}`) in `calc_nums` without requiring them in passages (`ask_documents.py:944-946`). (b) Replace substring check `_norm_num(str(calc_val)) not in an` (`L951-956`) with numeric tolerance check: accept if any number parsed from `answer` equals `round(calc_val, d)` or `round(calc_val * 100, d)` for $d \in \{0, 1, 2, 3\}$ (within `1e-6`). (c) Emit `round(val, d)` and percentage forms `round(val*100, d)` in `_calc_result_forms` (`L210-223`), and accept numerically equivalent trailing-zero floats (`30.0` == `30`) in `doc_answer.py:400-409`.
- **Acceptance test (dev):** Run `bench_mmlongdoc.py run --split dev --doc-scoped` & `--split dev` (shared) + `pytest`. Verify `q1039` (`30.0%` vs `30%`) and `calc`-rejected ratio rows pass `_run_checks`, with **0** hallucinated-number regressions on existing unit/canary suites.
- **Expected effect:** **+2.5 to +7.0 pp** shared dev, **+6 to +12 pp** `--doc-scoped` (especially after Change #6 retrieves 10-K statement pages). Honest uncertainty: depends on Qwen emitting valid `calc` expressions once retrieved pages contain both operands.
- **Risk (prod / frozen):** Low–medium — numeric tolerance must strictly require `round(val, d)` (never broad relative error like ±5%) so an arithmetic hallucination cannot slip through. Post-deploy branch only.
- **Rollback:** `git revert <commit>`.

#### 5. Fix `ask_documents` Fallback-Bypass & `fb_file` Scoped Search — **`NEEDS-OWNER-DECISION`** *(changes spoken answers & latency)*
- **Files & lines:** `pipeline/src/voice_pipeline/ask_documents.py:1138-1142` (fallback trigger condition), `:1323-1326` (`fb_file` retrieval).
- **Exact change:** (a) At `L1138-1142`, trigger `_maybe_fallback` when `(status == "none" and not reply.get("answer")) or (status == "web" and not reply.get("answer") and not reply.get("web_question"))` — so `status == "none"` with a populated `web_question` no longer bypasses document fallback! (b) At `L1323-1326`, pass `fb_file` as a **source filter** alongside the original `question` (e.g., `await fallback_file_context(question, fb_file)`) instead of calling `await context(fb_file)` with the filename as the FTS5 query.
- **Acceptance test (dev):** Run `bench_mmlongdoc.py run --split dev --lane faithful --budget-s 6.0` and `--budget-s 60.0`. Verify the 29 previously bypassed `calls=1, fallback=null` rows now attempt fallback when within budget, `fb_file` returns non-cover passages from `fb_file`, and p95 latency stays strictly `<= budget_s`.
- **Expected effect:** **+1.2 to +5.0 pp** shared dev, **+3 to +8 pp** `--doc-scoped`. Honest uncertainty: high variance because fallback quality still depends on Qwen generating good `search` terms within the 6s prod budget; if `budget_s=6.0` kills most fallback wins, **do not ship** the `web_question` trigger to prod without speeding up call 1.
- **Risk (prod / frozen):** Medium — increases average LLM calls and latency on `none` turns (potentially hitting `DOCS_TURN_BUDGET_S=6.0` in `agent_server.py:142,873`, which would delay voice fallbacks to web/general chat!). Must be gated behind `budget_s=6.0` latency verification.
- **Rollback:** `git revert <commit>`.

#### 6. FTS5 Boilerplate Stripping, `FY20XX` Expansion, & `per_big`/Adjacent-Page Expansion — **`NEEDS-OWNER-DECISION`** *(changes retrieval -> spoken answers)*
- **Files & lines:** `src/voice_agent/rag/fts5.py:78-84` (`_build_match_query`); `src/voice_agent/rag/dbindex.py:385-481` (`file_context` chunk budget & page selection).
- **Exact change:** (a) In `_build_match_query`, filter question-instruction boilerplate (`round`, `decimal`, `decimals`, `place`, `places`, `answer`, `format`, `list`, `example`, `write`, `please`) only when >=2 other content tokens remain, and expand `fy20(\d{2})` into `("fy20XX" OR "20XX")`. (b) In `dbindex.py:385-481`, increase `per_big` from `4` to `6` chunks for large (>30-page) docs when total prompt tokens stay under budget, and include ±1 adjacent page for top-ranked table/numeric hits so 2-page financial statements (`p. 59 + 61`) land together.
- **Acceptance test (dev):** Run `bench_mmlongdoc.py run --split dev --lane faithful --budget-s 6.0` and `--doc-scoped`, plus `bench_mmlongdoc_diagnose.py`. Verify `q1041` puts `NIKE_2021_10K.pdf` in top-3, 10-K `page_in_meta` rises by `>= 5` rows across `q1041–q1083`, and prompt token budget / p95 latency stays within `6.0s`.
- **Expected effect:** **+3.5 to +9.0 pp** shared dev, **+8 to +16 pp** `--doc-scoped` (stacks multiplicatively with Changes #3 and #4!). Honest uncertainty: adding adjacent pages increases Qwen prefill time on Jetson/local GPU — must measure latency impact directly.
- **Risk (prod / frozen):** Medium — affects every production document query; larger prompt context could slow TTFT or dilute attention on short docs (mitigate by scoping `per_big=6` only to `>30`-page files and capping total context chars).
- **Rollback:** `git revert <commit>`.

#### 7. PDF CMap-Garbage & Outlined-Vector Page Detection — **`NEEDS-OWNER-DECISION`** *(changes ingest output)*
- **Files & lines:** `src/voice_agent/rag/images.py:144-165` (`list_pdf_images` scan detector); `src/voice_agent/rag/docindex.py:1476-1538` (`load_pdf_pages`).
- **Exact change:** Add a page-text quality helper `_is_corrupt_or_sparse_text(text: str)` that flags a PDF page for `pdf_scan_page` OCR when: (i) `printable_alnum_ratio < 0.45` (catches `afe620b9` p. 1–7 CMap garbage), OR (ii) `alpha_chars < 60` on a page that has vector paths or image objects (catches `afe620b9` p. 8 34-char running header), removing the hard `if not page_data: continue` skip (`images.py:144`) when text is corrupt/sparse so outlined-vector pages still queue for page-render OCR.
- **Acceptance test (dev):** Re-ingest `out/mmlongdoc/corpus25` with `--ocr` into a scratch DB `out/mmlongdoc/corpus25-test/corpus.db`; verify `afe620b9` p. 1–8 appear in `images` table as `pdf_scan_page`, OCR recovers `"5.3%"`/`"5.2%"` (`q0375`) and bank names (`q0364`), and no clean 10-K/academic pages are false-flagged (`< 2%` false-positive rate across 1,039 corpus pages).
- **Expected effect:** **+1.2 to +3.5 pp** on dev (`q0375`, `q0366`, `q0364`), plus permanent protection against broken-font corporate PDFs in production.
- **Risk (prod / frozen):** Medium — false-positive scan flags would waste ingest OCR time (mitigate with `<2%` check on the 1,039-page corpus and existing `ocr_deadline_min` cap). Changes ingest DB output -> requires re-ingest on post-deploy branch.
- **Rollback:** `git revert <commit>` and re-ingest.

#### 8. Fix `ocr.py` `filter_lines` Bug & Enable T5 `--ocr` — **`NEEDS-OWNER-DECISION`** *(changes ingest output)*
- **Files & lines:** `src/voice_agent/rag/ocr.py:276-297` (`filter_lines`), `:359-360` (`ocr_image`); `src/voice_agent/rag/ingest.py:130-260` (`_run_ocr_phase`).
- **Exact change:** (a) Fix `ocr.py:359-360` so `filter_lines` splits `text.splitlines()` when `raw_lines is None` (actually filtering low-ASCII garbage lines instead of being a no-op) AND preserves the real `run_ocr` confidence rather than overwriting it with hardcoded `0.9` / `1.0`. (b) Run `bench_mmlongdoc.py ingest --ocr` on a new scratch DB to measure recovery of the 2 zero-chunk scanned slide decks (`c31e6580` / 2 empty PDFs) + embedded charts (`q0935`) + Change #7's flagged pages.
- **Acceptance test (dev):** Ingest `corpus25` with `--ocr` into `out/mmlongdoc/corpus25-ocr/corpus.db`; check peak RSS (`<= 2.5 GB`), wall time, chunks added on the 2 previously 0-chunk PDFs, then run `bench_mmlongdoc.py run --split dev --db out/mmlongdoc/corpus25-ocr/corpus.db` + `score`. Verify **0** regression on previously clean text PDFs and check whether the 4 unanswerables on the 2 empty slide PDFs (`q0256`, `q0261`, `q0273`, `q0276`) remain `Not answerable` once text exists!
- **Expected effect:** **+2.5 to +6.0 pp** shared dev (`+2` to `+5` rows across the 2 empty slide PDFs + `q0935` + Change #7 pages), **+4 to +9 pp** `--doc-scoped`. Honest uncertainty: OCR noise on decorative slides can introduce false-positive unanswerable answers — that's why testing `q0256`/`q0261`/`q0273`/`q0276` explicitly is mandatory!
- **Risk (prod / frozen):** Medium — increases ingest time/RSS (bounded by `ocr_deadline_min`) and adds noisy OCR text to FTS5. Strictly post-deploy branch, never frozen release.
- **Rollback:** Re-run ingest without `--ocr` and `git revert <commit>`.
