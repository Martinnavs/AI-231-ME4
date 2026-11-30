# OCR / page-reading ideas for ME4 (Fable, 2026-11-30)

Scope: the page-reading stage that feeds the whole-file document lane (`exp/wholedoc-lane`). Read-only study; no
paid calls, no inference. Tags: `VERIFIED (repo)` = read in this worktree today (file:line or a read-only SQL query on
`out/mmlongdoc/corpus25-ocr/corpus.db`); `VERIFIED (web, URL, 2026-11-30)` = primary page fetched today;
`UNVERIFIED` = search summary, memory, or my own estimate (said which).

## 0. Repo findings that change the plan (read these first)

1. **Embedded images are OCR'd as WHOLE PAGES, many times.** `ocr.extract_image_bytes` (`src/voice_agent/rag/ocr.py:109-138`)
   treats `pdf_image` exactly like `pdf_scan_page`: it renders `doc[page_num]` and ignores the image index in the
   locator. So a page with 22 embedded images is rendered and OCR'd 22 times (at scale 1.0 = 72 dpi, which also
   explains garbage like "denigsed byé Inetreetlene"). The per-image sha256 dedupe (`ingest.py:178-188`,
   `ocr.py:419-423`) cannot catch it, because each embedded image has different bytes. `VERIFIED (repo)`, measured on
   `corpus25-ocr`:
   - `images`: 356 `pdf_image` read + 289 `pdf_scan_page` read = 645 OCR runs for 406 distinct pages.
   - 1,230 OCR chunks; **578 are exact duplicate texts (421,703 of 849,406 OCR chars = 50%)**; worst: page 5 of
     `2310.07609v1.pdf` stored 22 times (chunk ids `#ocr-1ec65653-0` ... `#ocr-45cd6f1f-0`).
   - 168 of the 406 OCR'd pages also have native text; 668k of the 849k OCR chars sit on those pages. This IS the
     "pages appear twice" defect and most of the "over-flagging" (Guide brochure: only 9 `pdf_scan_page` flags but 145
     `pdf_image` reads; NIKE 10-K: 12 `pdf_image` reads = 12 duplicated 10-K pages).
   - Consequence: roughly half the 12-minute OCR ingest is wasted work, and 23% of the corpus's chars (849k of 3.63M)
     are OCR text, half of it duplicate noise that the reader must wade through.
2. **Table/row structure is destroyed by our own line builder, not by the engine.** `_extract_lines_and_confs`
   (`ocr.py:194-248`) emits every detected text box as its own line (sorted by a 20-px y band), so a table row becomes
   one cell per line ("Cue / in / App. / 47% / Prod. / 55.3% ..."). Boxes in the same band are never joined.
   `VERIFIED (repo)` (code + sample chunk of `2305.13186v3.pdf` p.2).
3. **The engine is not the one the docs assume.** `assets/ocr/` does not exist in this worktree, so `_build_rapidocr_engine`
   (`ocr.py:274-283`) falls back to rapidocr 3.10.0's defaults: **PP-OCRv6 det small + PP-OCRv6 rec small, multilingual
   "ch" dictionary** (`.venv/.../rapidocr/config.yaml:120-180`, `models/PP-OCRv6_{det,rec}_small.onnx`, 9.5 MB + 21 MB).
   The code comment and docs talk about `en_PP-OCRv4_mobile_rec`. Threads are **4**, not 1 (`ocr.py:270-271`).
   `Det.limit_side_len=960` and scan pages are rendered at 150 dpi capped at 1,280 px long side (`ocr.py:119-127`,
   `ingest.py:213`), i.e. ~116 dpi for a portrait letter page. `VERIFIED (repo)`. Whether `corpus25-ocr` was built
   from this worktree or the main checkout (which may have `assets/ocr`) is unknown (see Questions).
4. **Word spaces.** In OCR text, 384 camel-glued tokens ("MakingSenseof", "MartinWalsh") and 79 tokens of >=18 letters
   ("issignificantlyworse", "nottinghamtrentuni") out of 125,391 words. Small in count, but they hit titles and
   names - exactly what file cards and FTS need. `VERIFIED (repo)` (regex count on OCR chunks).
5. **Page order is fine at the page level.** `_doc_context_file` groups chunks by page and emits `=== page N ===`
   blocks (`src/voice_agent/rag/dbindex.py:644-660`), so OCR chunks (inserted at the end of `ord`) still land on the
   right page; within a page OCR text follows native text. `VERIFIED (repo)`. Reading order WITHIN an OCR page is the
   y-band sort above (fine for slides, wrong for two-column pages).
6. **Where the remaining reachable rows are.** Of the 82 in-scope dev rows, 19 cite Chart/Figure evidence; 9 of those 19
   are on three arXiv papers (`2305.13186v3` 4, `2310.07609v1` 3, `2023.acl-long.386` 2; `2305.14160v4` adds 1) - the files
   whose figures are OCR'd as duplicated 72-dpi page renders. 13 dev rows sit on the five OCR-recovered PDFs
   (`q0251 q0264 q0275 q0277 q0280 q0364 q0366 q0370 q0375 q0380 q0933 q0935 q0936`). `VERIFIED (repo)`
   (`eval/mmlongdoc/questions.jsonl`). `score-dev-reader-2a.md`: Figure 13 rows acc 0.077, Chart 6 rows acc 0.50.

## 1. What limits answer quality today (measured, ranked by size)

| Loss | Evidence | Fixable in the OCR stage? |
| :--- | :--- | :--- |
| Charts/figures have no data or description | 19/82 dev rows, Figure acc 7.7% (`score-dev-reader-2a.md`) | Only by a vision model (local or hosted) or by the answer-time image path |
| Duplicate/noisy OCR text from whole-page re-renders | 50% of OCR chars duplicated (finding 0.1) | Yes, free (bug fix) |
| Table rows split into one-cell lines | finding 0.2 | Yes, free (row rebuild); image tables better with a VLM |
| Lost word spaces | finding 0.4 | Yes, free (model choice + geometry + lexicon) |
| Slide decks: no titles/sections, footers repeated | extraction-dev, ticket 283 covers PDFs not OCR'd decks | Yes, free |
| Over-confident answers from OCR text on unanswerable rows | 2 of 3 regressions in `dev-reader-2a` | Partly: provenance tags + reader rule |
| Ingest time on the Pi | 736-page OCR ingest ~12 min on laptop; Pi never run | Yes: halve work (bug), triage, background phase |

Not an OCR problem (do not chase here): the 20 `table` rows that are ABSENT-BOTH in `out/mmlongdoc/extraction-dev.md` are
computed values from native 10-K text; they need the calc path (T-281), not better OCR.

## 2. Offline engines that could run on a Pi 4 (4 GB, CPU)

Pi 4 CPU reference: Geekbench 6 single-core ~290-330, multi ~600-780 (`UNVERIFIED`, search summary of
browser.geekbench.com uploads, 2026-11-30). Laptop RapidOCR: median 0.72 s, p90 7.5 s per image on x86
(`docs/ME4-PI-RUN.md:24`, `VERIFIED (repo)`); the 736-page ingest's ~1 s/run fits that. My estimate for a Pi 4 at 4
threads: **3-6 s per page** for PP-OCR small models (`UNVERIFIED`, scaled from the x86 numbers by ~4x per-core gap).

| Engine | Pi 4 fit | Speed/page on Pi (est.) | Quality notes | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| **RapidOCR (ONNX) PP-OCRv6 small** (current) | Yes, ~30 MB models, ~250-350 MB RSS (`docs/FROZEN-ADVERSARIAL-CRITIQUE-2026-11-27.md:167`) | 3-6 s `UNVERIFIED` | Mean conf 0.98 on our pages; spaces sometimes lost; multilingual dict | **Keep as the base engine; tune** |
| RapidOCR PP-OCRv6 tiny / medium; `en_PP-OCRv5_rec_mobile` | Yes; all listed in `rapidocr/default_models.yaml:111-220` (`VERIFIED (repo)`) but only v6 small is downloaded | tiny ~0.5x, medium ~2x small `UNVERIFIED` | English-only rec may restore spaces and Latin accuracy `UNVERIFIED` | **Sweep on the page set (free)** |
| Tesseract 5 (apt, LSTM) | Yes, ~30 MB, already a fallback (`ocr.py:294-310`) | 5-15 s at 300 dpi `UNVERIFIED` | Word-level output keeps spaces; weak on slides/photos; OpenRouter test: 46/88 on degraded scans (`VERIFIED (web)`, see §3) | Second opinion for space repair only |
| PaddleOCR (paddle runtime) | Painful on aarch64; same models RapidOCR already wraps | - | Same models | Reject (no gain over RapidOCR) |
| Surya, docTR, EasyOCR, GOT-OCR 580M | PyTorch on aarch64 (hundreds of MB), CPU-slow | tens of s to minutes `UNVERIFIED` | Better layout (Surya) | Reject for the Pi |
| Docling full pipeline | Torch layout model + OCR plug-in (can use RapidOCR) | slow on Pi `UNVERIFIED` | Good tables/reading order | Reject on Pi; borrow ideas only |
| granite-docling-258M (LiteRT) | 338 MB file; RAM unknown | **5.2 s/page on Apple M4 Max CPU, 35.4 s/page on Galaxy S26 CPU** (`VERIFIED (web, https://huggingface.co/litert-community/granite-docling-258M, 2026-11-30)`); Pi 4 est. 60-150 s/page `UNVERIFIED` | Page -> DocTags/markdown incl. tables | **Only as an overnight offline fallback for a few flagged pages** |
| Florence-2 (0.23-0.77B), SmolVLM-256M, PaddleOCR-VL-0.9B, Qwen-VL 2B (GGUF) | Fits RAM at Q4; very slow | minutes/page `UNVERIFIED` | Chart captions weak at this size `UNVERIFIED` | Reject for routine ingest |

Decision: no new local engine. Fix how we use RapidOCR (§4) and sweep its model/resolution settings. Local VLMs only as
an offline, overnight, flagged-pages-only fallback (pre-parse the day before is allowed).

## 3. Hosted vision: real candidates and cost per page

Prices (`VERIFIED (web, https://aistudio.google.com/docs/pricing, 2026-11-30)`, paid tier, USD per 1M tokens):
`gemini-3.1-flash-lite` in $0.25 / out $1.50 (batch $0.125 / $0.75); `gemini-3.5-flash-lite` $0.30 / $2.50 (batch half);
`gemini-3.8-flash` $0.75 / $3.75 until 2026-12-31, then $1.50 / $7.50. **`gemini-2.5-flash(-lite)` route to
`gemini-3.5-flash-lite` on 2026-12-01** - check which id production pins.
Image tokens (`VERIFIED (web, https://aistudio.google.com/docs/media-resolution, 2026-11-30)`): Gemini 3 per image/PDF
page low 280, medium 560, high 1120 (+ native text for PDF pages); the page says OCR quality "typically saturates at
`medium`".

OpenRouter OCR test (8 degraded scans, 264 key values, catalog of 2026-10-08) (`VERIFIED (web,
https://openrouter.ai/blog/insights/best-ocr-model/, 2026-11-30)`; vendor's own benchmark, scans and handwriting, NOT
charts): `inclusionai/ling-3.0-flash-vl` 254/264 at **$0.04/1k pages** (reasoning off), `deepseek/deepseek-v4.1-flash`
249 at $0.16, `qwen/qwen3.8-flash` 248 at $0.29, `anthropic/claude-haiku-5.5` 253 at $0.46, `mistral-ocr` 258 at
$2.02, `google/gemini-3.8-flash` 254 at $7.50 (thinking cannot be disabled). ling-3.0-flash-vl is served by DeepInfra
only, $0.06 in / $0.18 out per 1M; retention policy not stated (`VERIFIED (web,
https://openrouter.ai/inclusionai/ling-3.0-flash-vl, 2026-11-30)`).

Per-page estimates for our use (my arithmetic, `UNVERIFIED` token counts; thinking set to minimal/off, because thinking is
billed as output):

| Job | Tokens in / out per page | Gemini 3.1 Flash-Lite | same, Batch API | 3.5 Flash-Lite | ling-3.0-flash-vl |
| :--- | :--- | ---: | ---: | ---: | ---: |
| Chart/figure/table caption + data (short) | 560 img + 200 prompt / 250 | $0.00057 = **$0.57 / 1k** | $0.29 / 1k | $0.85 / 1k | ~$0.05-0.1 / 1k |
| Full page -> markdown (dense text page) | 760 / 800 | $0.0014 = **$1.39 / 1k** | $0.70 / 1k | $2.23 / 1k | $0.04-0.12 / 1k (measured on scans) |

Latency: OpenRouter reports 3-10 s median per page for these models (same source). At ingest this is fine if calls run
concurrently (4-8 in flight) and in the background; the Batch API (50% off, slow turnaround `UNVERIFIED`) suits the
day-before pre-parse. Cache every result in the DB keyed by `(page_png_sha256, model, prompt_version)` so a page is paid
for once, ever, including re-ingests of the same zip.

Choice: **Gemini 3.1 Flash-Lite as the default VLM** (same key, same vendor that already receives the whole document
text at answer time, so the privacy delta is only the page pixels). ling-3.0-flash-vl via OpenRouter is the cost
fallback and a cheap second opinion; do not adopt before a chart-page comparison (its benchmark is scans, not charts).

## 4. Hybrid triage design (the proposal)

Pipeline per PDF page (pptx/docx images analogous), all decisions deterministic and logged in `images`:

```
native text (pypdfium2) ──> page class ──┬─ TEXT_OK ............ keep native; no OCR
                                         ├─ SCAN / CMAP / VECTOR  RapidOCR page @200 dpi -> REPLACE native
                                         ├─ TEXT + FIGURE ....... crop figure object -> RapidOCR crop -> keep only
                                         │                        NOVEL lines; mark page `visual=1`
                                         └─ (any) visual=1 or OCR conf<0.85 or glue-rate high
                                                   -> VLM queue (cost-guarded, cached, optional)
```

4.1 **Fix the embedded-image path (bug, finding 0.1).** For `pdf_image`, render only the object: `obj.get_bitmap()` /
`get_bounds()` crop of a 200-dpi page render, not the whole page at 72 dpi. Skip images < 150x150 px rendered, logos
(same sha on >= 3 pages), and images whose area < 8% of the page. Expected: OCR runs 645 -> ~330, duplicate chars
421k -> ~0, OCR time roughly halved.

4.2 **Replace-vs-append policy.**
- SCAN / CMAP-garbage pages: OCR text replaces the native text layer (garbage is dropped; it only pollutes FTS).
- VECTOR / sparse pages (title-only native text): replace when OCR contains >= 80% of native content tokens; otherwise
  keep native and append only OCR lines not covered.
- TEXT + FIGURE pages: append only lines whose content tokens are < 50% present in the page's native text (novelty
  filter), under a label `[figure text, p.N]`.
- Per-document repeat filter: a line appearing on >= 30% of pages (footer, logo, slide template) is kept once.
- Per-page text hash dedupe across all chunks of the file (catches anything the above misses).

4.3 **Row/line rebuild (finding 0.2).** Cluster boxes into lines by vertical overlap (>= 50% of the smaller box height),
order by x, join with a single space when the gap < 1.5 x median char width, else with " | ". Two-column pages: if the
x-histogram of box centres is bimodal with a gutter, read left column then right. This alone turns image tables into
one row per line, which the reader already handles for native tables (see q0370 chunk in `extraction-dev.md`).

4.4 **Space repair (finding 0.4)**, cheapest first: (a) try `en_PP-OCRv5_rec_mobile` for Latin-script pages in the sweep;
(b) rapidocr `return_word_box: true` (`config.yaml:17`, `VERIFIED (repo)` that the key exists; per-word output for
English `UNVERIFIED`) -> insert spaces from geometry; (c) lexicon segmentation for tokens that are camel-glued or
>= 12 letters and not in a lexicon built from the corpus's native text + an English unigram list (wordninja-style DP,
pure Python, ~1 MB list; `UNVERIFIED` package details). Never touch tokens that occur in native text of the same file.

4.5 **Triage to the VLM (only flagged pages).** Free page features, computed at ingest: figure object area >= 25% of
page; >= 50 vector objects in one region; caption regex (`Figure|Fig\.|Chart|Exhibit|Table \d`) on the page; OCR text
with >= 40% numeric short tokens; mean OCR conf < 0.85; glue-rate > 2%. Prompt the VLM for (1) markdown transcription
of tables in the image, (2) for charts: type, title, axes, series names, every labelled value, the colour of each
series, and one sentence of the trend; (3) "write `unreadable` rather than guess". Store as `converter='vlm'` chunks
labelled `[figure description by model, p.N]`.

4.6 **Checks on VLM output.** Numbers in a VLM transcription of a scanned/text page must appear (digit-normalised) in the
RapidOCR output of the same page; mismatches get `[unverified]` tags. Chart values read from axes are marked `approx`.
If the VLM and RapidOCR disagree on > 20% of numbers, keep RapidOCR text and the VLM description only.

4.7 **Provenance in the reader context.** Emit `=== page N (OCR, conf 0.93) ===` / `(figure description)` headers so the
reader treats such text as lower trust; add one reader rule: "OCR and figure text may contain errors; do not answer an
unanswerable-looking question from OCR fragments alone". Targets the 2 unanswerable regressions in `dev-reader-2a`.

## 5. Slide decks (the 196- and 38-page image decks; pptx)

- Title per slide: the line with the largest box height in the top 30% of the slide -> `chunk.section = "Slide N:
  <title>"`; feed into the T-283 outline / file card. Native pptx: use the title placeholder first.
- "Outline/Agenda" slide -> deck outline (`indonesia...` p.2 already OCRs as a clean numbered outline).
- Strip repeated template lines (logo text, "UCWeb", slide numbers) with the 30%-repeat filter.
- Chart slides (most numbers-only slides) are the VLM's best use: 1 caption per chart slide.
- Image-only decks are where OCR pays most per page; schedule them first in the OCR queue.

## 6. Offline, privacy and cost guard

- **Two-phase ingest.** Phase A (text, fast) makes the corpus answerable at once. Phase B (RapidOCR) runs in the
  background in a priority queue: zero-text files, then CMAP/VECTOR pages, then figure crops; resumable; deadline
  (keep `ocr_deadline_min`). Phase C (VLM) runs only when `DOC_VLM=on`, network is up, and the budget allows.
- **Offline.** If no network: Phase C pages get `status='vlm_pending'`; `ingest --vlm-backfill` drains them later. The
  answer lane works on Phase A/B text and the reader's text-only rule says it cannot see figures. Optional: the
  granite-docling overnight fallback for <= 50 flagged pages (`DOC_LOCAL_VLM=on`).
- **Privacy.** Default `DOC_VLM=flagged` (never whole documents; page images only for flagged figure/table pages).
  Owner switch `DOC_VLM=off` for sensitive zips. Note the answer lane already sends full document text to Gemini.
- **Cost guard.** `vlm_calls` table: page sha, model, prompt version, tokens in/out, USD, timestamp. Before each call,
  estimate USD from the page count; refuse when the run total would exceed `DOC_VLM_BUDGET_USD` (default 0.10 per
  ingest) or a lifetime cap. Print "N figure pages described, M left (budget)" in the ingest report. Thinking off,
  `max_output_tokens=600`, `media_resolution=medium`.

## 7. How to measure each idea with the existing harness

All free unless marked. Build every variant into its own DB under `out/mmlongdoc/corpus25-<tag>/`.

| Metric | How | Gate (proposed) |
| :--- | :--- | :--- |
| M1 OCR work and noise | SQL on the DB: OCR runs, OCR chars, duplicate-text share, pages with native+OCR, wall time | dup share < 2%; runs <= 350 |
| M2 Over-flag rate | flagged pages / pages on born-digital files (10-Ks, arXiv, whitepapers) | < 2% |
| M3 Page OCR accuracy set (new, §7.1) | CER/WER + gold-string recall per engine/setting | pick best recall per s |
| M4 extraction classes | `scripts/bench_mmlongdoc_extraction.py` on the new DB -> `extraction-dev.md` classes | DOC-EMPTY 5 -> 0; FOUND-BOTH >= 39 |
| M5 Answer quality | `bench_mmlongdoc.py run --split dev --lane-mode wholedoc` (Qwen) + `score`: 82 in-scope rows, Chart/Figure strata, `text_extractable_clean`, WAR, unans | net >= +2 rows vs `dev-reader-2a` (27.6), unans >= 22/24, WAR_clean <= 12% |
| M6 Pi time and RAM | `voice_agent.rag.ingest --ocr` on the Pi on `corpus25` zip, log s/page, peak RSS, temp | <= 6 s/page, RSS <= 400 MB |
| M7 VLM value (paid, tiny) | §9 step 4 | Chart/Figure rows +3 of 19 |

### 7.1 Building the page-level OCR set without paid calls

1. **Born-digital truth (60 pages).** Pick 60 pages with clean native text from 10-Ks, arXiv papers and the whitepaper
   (stratified: dense prose, tables, small fonts). Render each page to PNG at 150/200 dpi (pypdfium2), OCR it, and compare
   to the native text layer (normalise whitespace; CER, WER, and number recall = share of native numeric tokens that the
   OCR reproduces). Truth is exact and free.
2. **Gold-answer pages (~35).** For the 39 FOUND-BOTH rows in `extraction-dev.md`, render each evidence page as an image
   and check that the gold string (with the existing gold normalisation) survives OCR. This is "answer-string recall"
   - the number that matters for the bench.
3. **Real scans (~30 pages).** The two image decks and `afe620b9` p.1-8 / `c31e6580` p.12: hand-key the strings the dev
   golds need (`q0251 q0264 q0277 q0364 q0366 q0375 q0935`) plus 3-5 salient strings per page (titles, numbers): ~1 hour
   of human time, no model. Add 10 degraded copies (rotate 1°, blur, JPEG q=40) of set 1 to test robustness.
4. **Chart pages (19 + 10).** The 19 Chart/Figure dev evidence pages with their gold answers; plus 10 chart pages from
   the test-free docs for spot checks. Used only for the VLM experiment and the free text-lane check.
Store as `eval/mmlongdoc/ocr_pages.jsonl` (`doc, page, kind, truth_source, must_contain[]`) and a tiny script that runs
any engine setting over it; report CER, number recall, gold recall, s/page (laptop, `taskset -c 0-3`).

## 8. Ranked ideas

Gains: "bench" = MMLongBench dev in-scope (82 rows, Qwen reader) net rows, my estimate (`UNVERIFIED`); "real" = a generic
office/scan corpus.

| # | Idea | Bench gain | Real-corpus gain | Cost / 1k pages | Pi feasibility | Risk | First experiment (free unless noted) |
| ---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | **Fix `pdf_image` whole-page re-render; crop figures; novelty filter; per-page dedupe** (4.1, 4.2) | +0 to +2 (less noise; removes 1 of 3 regressions' cause) | High: halves OCR time, removes 50% noise, fixes over-flagging | $0 | Better (fewer runs) | Low | Rebuild `corpus25-ocr2`; M1, M2, M5 |
| 2 | **Row/line rebuild from boxes + two-column order** (4.3) | +1 to +2 (image tables, slide tables) | High for scanned forms/tables | $0 | Same | Low | Unit test on `2305.13186v3` p.2 crop; M3 tables subset; M5 |
| 3 | **Provenance headers + trust rule + replace policy** (4.2, 4.7) | +0 to +2 (2 unans regressions back) | Medium: fewer confident wrong answers | $0 | Same | Low (may over-refuse) | M5 unans rows `dev-reader-2a` regressions |
| 4 | **VLM captions/markdown on triaged pages (Gemini 3.1 Flash-Lite), cached, guarded** (4.5, 4.6) | +3 to +6 (of 19 Chart/Figure rows; Figure acc 7.7%) | High for reports/decks with charts | $0.57 (caption) - $1.39 (full) ; batch half; ~5-15% of pages flagged -> $0.03-0.20 per 1k corpus pages | Yes (network call at ingest; offline -> pending) | Med: hallucinated numbers, privacy, spend | §9 step 4, < $0.10 |
| 5 | **RapidOCR model/resolution sweep** (v6 tiny/small/medium, en v5 rec, 150 vs 200 dpi, det 960 vs 1280) | +0 to +1 | Medium (dense scans, small fonts) | $0 | Choose tiny/small for Pi | Low | M3 on 7.1 sets 1-3 |
| 6 | **Space repair** (en rec / word boxes / lexicon) (4.4) | +0 to +1 (deck titles, names) | Medium (FTS + cards on scans) | $0 | Yes, ms per page | Low (over-splitting) | Count glue tokens before/after + M3 CER |
| 7 | **Slide-deck structure** (titles -> section, outline slide, template strip) (§5) | +0 to +1 | Medium-high (decks are common in student zips) | $0 | Yes | Low | Rebuild; inspect `chunk.section` on both decks; M5 deck rows |
| 8 | **Two-phase background OCR queue with priority** (§6) | 0 | High on Pi (usable at once) | $0 | Required | Low-med (concurrency with agent) | Pi run on `corpus25` zip: M6 |
| 9 | **OpenRouter ling-3.0-flash-vl as cheap VLM fallback** | as #4 if quality holds | as #4 | $0.04-0.12 (scans, measured) | Yes | Med: single provider, retention unknown | Same 40 pages as #4, < $0.01 |
| 10 | **Local granite-docling overnight fallback** | +0 to +2 offline only | Medium offline | $0 | Marginal (est. 1-2 min/page) | Med (RAM, time) | Laptop run with `taskset -c 0` on 10 chart pages, extrapolate |
| 11 | Tesseract second opinion | 0 | Low | $0 | Yes | Low | Only if #6 leaves glue |
| - | Surya / docTR / EasyOCR / Docling / GOT / PaddleOCR-VL / Qwen-VL on the Pi | - | - | - | No | High | Rejected |

Complementary, outside the OCR stage: an answer-time "look at the page" path (attach 1-3 rendered page images, 560
tokens each, to the reader call when the question names a figure/colour/chart) costs ~$0.0005 per question and answers
the colour/layout rows the bench excludes as vision; it needs page selection and fits the 6 s budget only for 1-2
pages. Worth a separate measurement after #4.

## 9. TOP 5 NEXT STEPS

1. Fix the `pdf_image` whole-page bug (crop the object, skip logos/small, novelty filter, per-page dedupe); rebuild `corpus25-ocr2`; report M1/M2/M5 (free).
2. Rebuild OCR lines into rows (y-overlap merge, x-gap separators, two-column order) and add provenance page headers + the reader trust rule; rerun Qwen dev (free).
3. Build `eval/mmlongdoc/ocr_pages.jsonl` (60 born-digital + 35 gold pages + 30 hand-keyed scan pages) and sweep RapidOCR models/dpi/space repair on it (free, laptop).
4. Paid, ask the owner (<= $0.10 cap): 40 pages (the 19 Chart/Figure dev evidence pages + 11 deck chart slides + 10 controls) through Gemini 3.1 Flash-Lite, `media_resolution=medium`, thinking off, max 600 out tokens ≈ 40 x $0.0014 = **$0.06**; plus the same 40 through ling-3.0-flash-vl ≈ $0.01. Insert as `converter='vlm'` chunks into a DB copy; rerun Qwen dev free; compare Chart/Figure strata, WAR, unans.
5. Run Phase A + Phase B on the Pi with the `corpus25` zip: s/page, RSS, temperature; decide the Pi OCR profile and whether the 509-file corpus needs the day-before pre-parse.

## 10. Questions I could not answer from the repo

1. Was `out/mmlongdoc/corpus25-ocr/corpus.db` built with this worktree's default PP-OCRv6 small models or with an `assets/ocr/` set (en PP-OCRv4) from another checkout? The space-loss diagnosis depends on it.
2. Which exact Gemini model id does production use? `gemini-2.5-flash-lite` re-routes to `gemini-3.5-flash-lite` on 2026-12-01 (higher output price, $2.50 vs $0.40 per 1M).
3. Does the owner/professor count a hosted VLM call made FROM the Pi at ingest as "parsing on the Pi"? If not, #4 and #9 are out and only #10 remains for charts.
4. Is the local Qwen relay (Qwen3.8-27B) vision-capable? If yes, step 4 can be done free first (as a quality proxy) and the page set can get free silver labels.
5. How many pages, and how many image-only/scanned PDFs and decks, are in the 160 MB / 509-file real corpus? This sets the OCR time and the VLM budget (at 10% flagged of e.g. 10k pages: ~1k pages = ~$0.6-1.4).
6. Is the Pi's RapidOCR install (rapidocr version, models, onnxruntime aarch64 build) the same as the laptop's?
7. Data-retention terms of the paid Gemini key and of DeepInfra (ling) for page images: not in the repo; owner should confirm before images of personal documents are sent.

Sources (web, all fetched 2026-11-30): https://aistudio.google.com/docs/pricing ; https://aistudio.google.com/docs/media-resolution ;
https://openrouter.ai/blog/insights/best-ocr-model/ ; https://openrouter.ai/inclusionai/ling-3.0-flash-vl ;
https://huggingface.co/litert-community/granite-docling-258M . Search summary only (UNVERIFIED): browser.geekbench.com Pi 4 uploads.
