# ME4 ticket queue (2026-12-03)

Single source of truth for what is done, what is queued and what is parked. Canonical branch: `v2/main`. The frozen release (`1421c7c`, tag `me4-rc-2026-11-27`) is the fallback and changes only for crash-class fixes. All new work and every evaluation runs on `v2/main`.

Decided 2026-12-03 by the owner: **v2 ships** (the frozen build is only the fallback); the failover uses **OpenRouter**; **OCR is part of the solution** and goes in the shipped path; the spend cap may be raised, but every paid run needs the owner's permission first with an estimate.

Promotion policy: see `docs/PROMOTION-POLICY-2026-12-03.md` (merge, then one Gemini run per promotion of about $1 or less, asked separately; promotions start only after the open tickets 367, 349 and 350 have landed).

Testing policy (owner, 2026-12-03): dev and testing use Qwen as the stand-in for Gemini; only after a change is merged to `v2/main` do we run Gemini (with permission and an estimate) to confirm it moved the needle. Sealed sets run once, on Gemini, after the merge.

Rules in force: sealed sets are run once per system version (`eval/multifile/final_set.jsonl` is the only set written blind of all results; rep40 and disjoint60 are soft dev sets now); every accuracy number is quoted with its right-file rate (`scripts/gate_report.py`); free Qwen runs first, paid runs capped (under $1 per experiment unless raised); Qwen at most 2 at once; push only on the owner's word; paid runs: ask first, give the estimate and the `--max-usd` cap.

## 0. Status board (updated 2026-12-04)

Golden core gate (Qwen, free; `scripts/ci_gate.py`, 68 active rows): merged stack with `DOC_MULTIFILE=1` was 65.5 to 67.2% (run to run noise: 1 row of 68). With `DOC_LOOP=1` and ticket 384: 52 -> 58 right at a 60 s budget, 0 regressions, decoys 0/10 (`out/gate-384c`). Right-file rate counts format twins since ticket 383 (strict 60.3%, twin-aware 77.6% baseline, 96.5% on the 384 head).

| Ticket | State | Notes |
|---|---|---|
| 349, 367 multi-file reader | **merged** (flag `DOC_MULTIFILE`, default off) | Promotion P2 pending. Arm B stays a negative record. |
| 350 provider failover | **merged** | Offline-verified; live test is promotion P3 (about $0.02). |
| 360 per-file cards | **merged** (flag `DOC_CARDS_V2`, default off) | The golden corpus has NO `file_cards_v2` table (`gen_file_cards.py` not run on it); promotion P1 pending. |
| 352 spoken citation, 359 OCR default on, 369 stdlib readers, 372/373/377/378 golden fixtures, set and verifier | **merged** | Golden set: 93 rows, sealed 11/11 (`eval/golden/MANIFEST.json`). |
| 371, 374, 379, 380 CI gate runner | **merged** | `docs/CI-GATE.md`. Preflight timeout 30 s; `CI_GATE_BUDGET_S` overrides the per-row budget (production 6 s). |
| 368 intent parser | **merged** | Rules-only; gates the multi-file path (+4 right, 0 regressions). |
| 366 bounded agentic loop | **merged** (flag `DOC_LOOP`, default off) | Cascade behind the single pass. 52 vs 49 right, 0 regressions, stop test passed. |
| 383 twin-aware right-file + numeric-equivalence scoring | **merged** | Strict rate kept beside it. |
| 384 no-file rows | **merged** | flat tool args, content-aware re-read dedupe, `hours_between`, version-comparison rule. 60 s gate: 52 -> 58, 0 regressions. gld-048 stays negative (needs file cards). |
| 10 s latency check for 366 + 384 | **done** | Merged head at a 10 s budget: 56 right vs 52, p95 9.26 s, decoys 0/10, `WAR_clean` 0.0735. gld-053 is flaky at the budget boundary (right 2 of 3 repeats, never wrong); see `docs/tickets/384-no-file-rows.md`. |
| 385 cards v2 on the golden corpus + full Qwen eval | **done** | Cards: negative (55 vs 56, right-file unchanged); full eval default 61.5% -> loop stack 78.5%, 0 regressions, decoys 0/11, p95 9.26 s (`docs/tickets/385-cards-v2-golden.md`). |
| 385b Gemini + OpenRouter-Qwen full-tier runs | **done, loop stack** | Rescored: local Qwen 53/65, OpenRouter Qwen 48/65, Gemini 47/65 (3 errors, 4 loop abstains). Spend $0.466 + $0.264. The loop needs per-call latency near the local relay's; open: Gemini diagnostic (error rows + loop abstains) and a Gemini default-config baseline, both need approval. |
| 381 neon: advanced-RAG repo for right-file | report done | `docs/research/RAG-TECHNIQUES-RIGHTFILE-NEON-2026-12-04.md`; routing v2 alone tested: no gain (47 vs 49, 2 timeouts). Cards v2 need generation first. |
| 357, 353, 355, 356, 358, 361 to 365 | queued | not started. |
| Gemini promotions P1 to P4 and the golden core Gemini run | **waiting for owner approval** | golden core estimate $0.53 to $0.76, cap $1.10. |

## 1. Done since the freeze (all on `v2/main` unless noted)

| Ticket | What | Result | Where |
|---|---|---|---|
| 320-334 | Wholedoc reader, score-clean, baselines, Gemini backend | Wholedoc ties legacy on the sealed sets; more reckless on disjoint60 | in the base |
| 335 | Bounded second look in the reader | Negative | `exp/h335`, not merged |
| 336 | Vision OCR backend at ingest | Flat on the benchmark; optional scan-only backend | `exp/h336`, not merged (decision open) |
| 337 | Error taxonomy of 25 right-file failures | 7 truly chart/figure; about a quarter is measurement noise | merged |
| 338 | Retrieval-only routing eval harness | Done | merged |
| 339 | Lexical routing v2 (length, fuzzy, title) | Unsealed100 R@1 0.91 to 0.95; dev gate missed; default off | merged |
| 340 | Scorer rules for wrapped values | Done | merged |
| 341 | Qwen verification of the 24 blind multi-file rows | 24 of 24 OK | merged |
| 342 | Qwen check of the revised web rows' folder halves | 17 of 17 OK | merged |
| 343 | Hydrogen judge of the web halves | 8 OK, 9 FIX, applied | merged |
| 344 | Relevance floor sweep | Negative: retrieval scores cannot separate decoys; candidate rule off | merged |
| 345 | Query expansion / HyDE for routing | Negative (12 of 12 configs); eval flags kept | merged |
| 346 | Hydrogen research: lighter alternatives to ColBERT | No local neural arm before the demo; static embeddings the only fit | merged (doc) |
| 347 | Qwen deep-research baseline (6 questions, web reachable) | 6 of 6 pass the rubric on a read-through, 300 to 500 s each | merged (file) |
| 348 | Qwen verification of the 18-row multi-file dev set | 18 of 18 OK | merged |
| baselines | Docs-only multi-file baselines (Gemini) | Legacy 2 of 14, v2 wholedoc 0 of 14, both refuse 4 of 4 decoys | `docs/MMLONGDOC-BENCH.md` |

Nothing is running now. Every Qwen run has finished.

## 2. Queue (in order)

| # | Ticket | What | Depends on | Cost | Done when |
|---|---|---|---|---|---|
| 1 | 349 | **Multi-file on v2**, two arms behind flags. Arm A: 2 to 3 file reader context when the question names two things, and computed answers accepted when each cited quote verifies. Arm B: a bounded tool loop (find files, read values, calculator, 2 to 3 steps). Tune on `eval/multifile_dev` (18 rows), then run the sealed set once per arm. | dev set verified (done) | Qwen free for tuning; Gemini under $1 for the sealed run | 14 answerable sealed rows: at least 7 right, no decoy answered, p95 latency recorded |
| 2 | 350 | **Provider failover on v2**: on Gemini 402, 429 or 5xx, retry the same call on OpenRouter `google/gemini-3.1-flash-lite` (document lane, reader, compound split; web answer via the OpenRouter web plugin; the agent brain to be scoped). Behind a flag, default on for the demo once tested. No release-branch copy (v2 ships). | none | 2 to 4 h; one live test about $0.02 (ask first) | With the Gemini key broken, a document, a web and a plain question each still answer |
| 3 | 351 | **Full-agent run of the 17 web, compound and deep-research blind rows** on v2 with Gemini and live web, rubric graded. Compare with the Qwen baseline (ticket 347). | none; do before and after ticket 349 | under $1, capped | Rubric scores for 17 rows; latency per row |
| 4 | 352 | **Spoken-form and empty-answer fixes**: the empty "As per file:" answer (mf-020), URLs and file extensions read aloud, honest miss wording that names the documents, the `[OCR]` title bug (`file_cards.py:141`). | none | 2 to 4 h, free | The 35 blind rows plus the Pi rehearsal list read naturally; no empty answer |
| 5 | 353 | **Answer-side abstention** for decoys (since retrieval-score floors failed): evaluate a cheap verifier on the answer (required second quote, or the sufficiency verdict) against decoy rows. | ticket 349 | free, then capped | Decoys refused with at most 1 answerable lost, on dev; sealed set once |
| 6 | 354 | **Conversion-fidelity score per file type**: a reader answers verified questions from the converted text alone (csv, xlsx, xls, docx, pptx, html, md, pdf). | none | free (Qwen) | A table of right/wrong per format; the worst format named |
| 7 | 355 | **Wide-csv chunking check** on the stand-in sheets (row label kept with each row). | none | free | Spreadsheet rows keep their headers; sheet_math rows unchanged or better |
| 8 | 356 | **Free retrieval probes** from the ColBERT research: FTS5 `porter` tokenizer paired test, and a 40-line static-embedding plus FTS5 RRF probe on the 112-row external set and unsealed100. | none | free | Paired result with counts; adopt only if at least 4 of ColBERT's 6 gains are recovered |
| 9 | owner | **Pi rehearsal with the real 509-file zip**, about 25 spoken questions, on v2: ingest time and memory at full size, p95 latency, confident wrong answers. | tickets 350 and 352 help | half a day, under $1 | No crash, p95 first answer at most 6 s, at most 1 confident wrong answer |
| 10 | 357 | **Evaluate the ticket 277 compute-plan branch** (`exp/mmld-answering`) on v2. (Vision OCR is now merged under ticket 359; `exp/ocr-s1` is rejected.) | none | free to start | Keep or drop, with numbers |
| 11 | 358 | **Housekeeping**: diagnose the 13 pre-existing failing tests (6 pipeline, 7 root), `bench_mmlongdoc_wholedoc.py:436` truncation bug, harness bucket table missing R-noisy/R-typeform, `up.sh` quoting, Pi firewall rule, stash and worktree cleanup. | none | free | Suites green or each failure documented |
| 12 | 359 | **OCR in the shipped path** (the assignment lists OCR; every eval so far ran without it). (a) Run OCR in the deployed ingest within a time budget (local Tesseract and RapidOCR stay the default; `--ocr` is off by default today and no deploy script turns it on). (b) Vision backend (merged, env-gated, default off) wired as optional and scan-only: pages with no text layer, medium resolution, workers wired, capped by `VISION_OCR_MAX_USD`. (c) PowerPoint `shape.has_chart` extractor. (d) Measure OCR on vs off on the scanned and image files of the stand-in and MMLongBench corpora: accuracy and ingest time. Pi timing is owner-side. Do NOT merge `exp/ocr-s1` (it removes the starvation fix and its test). | none | (a) to (c) free; (d) free with local OCR; any vision OCR run needs an estimate and permission | OCR on beats OCR off on the scanned rows; ingest time at 509 files within the pre-parse budget on the Pi |

### 2b. Added after the Fable review of RAG_Techniques (docs/research/RAG-TECHNIQUES-FABLE-2026-12-03.md)

| # | Ticket | What | Depends on | Cost | Done when |
|---|---|---|---|---|---|
| 13 | 360 | **Per-file cards at pre-parse, indexed as their own FTS column**: real title, aliases, a 1 to 2 sentence summary, 5 to 10 questions the file answers. Unparks "LLM file cards v2". Targets the 19 of 44 wrong-file failures. Dev with Qwen-generated cards; Gemini card generation only after a permission request (about $0.6 for 500 files, Fable's estimate). | none | free (Qwen) | Routing R@1 on dev and unsealed100 beats routing v2 alone by the same gate as ticket 345 |
| 14 | 349 (revise) | Arm A must take the best **page windows per question segment**, not whole files. Measured 566,679 input tokens against 151,761 for the baseline and a 20.6 s worst case, against a 6 to 10 s budget. | 349 | free | Dev: at least 10 of 16 right, at most 1 wrong, 2 of 2 decoys, p95 about 8 s or less |
| 15 | 361 | **Spreadsheet SQL path**: load each sheet into SQLite at ingest; for smallest, total, average and rank questions one call writes a single read-only SELECT. After 355. | 355 | free | About 15 blind aggregate questions over the stand-in sheets |
| 16 | 353 (revise) | Answer-side abstention along Self-RAG / CRAG lines: one check that the quote supports the answer for exactly this entity, period and direction; compute comparison direction in code; never send a miss on the user's own documents to the web. Measure on about 40 unanswerables (dev 24, rep40 6, disjoint60 10). | 349 | free | Decoys refused with at most 1 answerable lost |
| 17 | 362 | **Unit tests for the Qwen judge**: about 30 hand-labelled tricky cases, run before every gate. | none | free | Judge agrees on all hand labels |
| 18 | 363 | Add `days_between` to the safe calculator (mfd-008 was vetoed only because the calculator accepts plain numbers). | none | free | Date-difference questions pass the operand check |
| 19 | 364 | Fixed two-step document-to-document hop reusing the compound split's `{doc}` placeholder (not a loop). Small gain; after 349. | 349 | free | mfd-011 and mfd-013 move to right |
| 20 | 365 | Give the reader the top two files only when the top-1 / top-2 routing margin is low, with segment caps. Gated; blind top-3 whole files did not help earlier. | 349 | free | Dev R@3 headroom (about 9 rows) partly recovered without losing R@1 |

Not adopting (Fable, with reasons): proposition and semantic chunking, HyDE and query rewrites, contextual compression, cross-encoder or lexical rerankers on the Pi, ColBERT or dense fusion, relevance-threshold filtering, RAPTOR, GraphRAG family, ColPali, feedback loops, evaluation frameworks (DeepEval, RAGAS), chunk-size tuning.

Agentic loops are NOT ruled out (owner challenge, 2026-12-03). Arm B (ticket 349) was one quick Qwen implementation with its own tools, tested on 16 dev rows, and it was not built on the v2 stack; ticket 335 was a different design (a second look after an answer) on about 25 rows. A Qwen agent with a terminal answered all the multi-file questions, so the concept is not refuted. They are queued as a proper evaluation, rows 21 to 23 below. Only the static-embedding probe (356) stays from the retrieval-model side.

| 21 | 367 | **Arm A revision** (prerequisite for the loop): page windows per segment, comparison direction computed in code, `days_between` in the safe calculator. Running on Qwen. | 349 | free | Dev: at least 11 of 16 right, 0 wrong, decoys 2 of 2, tokens at most 2x baseline |
| 22 | 357 (extended) | **Evaluate the simple variant first**: ticket 277's plan, fetch, compute path (`exp/mmld-answering`) on v2, never evaluated. | 367 | free | Rows gained and lost on dev multi-file and the MMLongBench computed rows |
| 23 | 366 | **Bounded agentic loop on top of the v2 stack, as a cascade behind the intent parser.** Tools: `search_files` (routing v2, file cards when 360 lands), `read_segments` (arm A windows), `calc` (safe AST plus dates), then an answer step with the same verified-quote guards. Step 0 is the existing single pass; the loop continues only if it abstains or fails its checks, so a simple question that lands here gets today's answer at today's speed. CODE enforces the stop: a verified-quote answer exists, a step finds no new file or segment, or the 3 to 4 step budget is used; the model proposes actions, it does not decide to continue. It runs only for questions the parser (368) routes to it. Rows: dev multi-file (16 answerable), MMLongBench dev rows where single-pass fails, stand-in sets. **Gate (owner: wins without hurting anything else), written before running:** a paired regression check over every set (dev, rep40, stand-in, unsealed100, multifile dev) with the flags off against on: no row that was right with the flag off becomes wrong or abstained, unrouted rows identical, decoys still refused, wins counted on routed rows, p95 latency within budget. **Stop test (owner hypothesis: the loop knows when to stop):** feed single-fact rows into the loop deliberately, bypassing the parser (dev, stand-in, unsealed100); at least 95% must finish at the first step with an answer identical to the single pass, 0 right-to-wrong rows, and the extra latency is reported. | 367, 368, 357 | free on Qwen; Gemini confirmation after merge, with permission and an estimate | Wins on routed rows with 0 right-to-wrong rows elsewhere; otherwise a documented negative result on a fair test |
| 24 | 368 | **Intent parser** in front of the document lane: one structured output {kind: single_fact, multi_file, computed, comparison, multi_hop, aggregate, doc_plus_web, chitchat; entities; needs_calc; needs_web}. Rules first (free, no latency; reuse arm A's cue list, the compound split's detection and the router), rules only for now (owner, 2026-12-03; a model fallback only if rule accuracy on the labelled sets is not good enough). Routes: single pass, arm A, the loop, compound. Gate: kind accuracy on the labelled sets (multifile dev kinds, rep40 strata, MMLongBench evidence types) and a false-positive rate on simple questions measured BEFORE the loop depends on it. | 367 | free | Accuracy and false-positive rate reported per set; unrouted questions provably unchanged (flag on equals flag off) |
| 25 | 369 | **Readers for unsupported formats**: `.odt`, `.ods`, `.odp`, `.json` (and `.eml`) are recorded as unsupported and spoken once as a count, so their content is unanswerable. Ticket 367 found that mfd-007's evidence files (`edge/canteen_hours.odt`, `edge/site_log.json`) never reach the index. LibreOffice formats are office formats a professor's zip can contain. Stdlib only (zipfile plus XML for the OpenDocument family, json for json), no new dependencies, offline-safe on the Pi. | none | free | The stand-in's odt/json/eml files are indexed with text; mfd-007 becomes answerable; no change for supported types |
| 26 | 370 | **Golden end-to-end gate fixtures** (running, agy neon): about 100 verified questions (35 existing plus about 65 new, core and extended tiers), synthetic extras (scans, native pptx chart, near-duplicates, odt/json/eml), parse expectations, OCR ground truth, thresholds, design doc. | none | agy-side only, no paid API calls | `eval/golden/` verified by `verify_golden.py`, Qwen folder check and hydrogen web check |
| 27 | 371 | **CI gate runner** `scripts/ci_gate.py` (agy hydrogen, after 370 is committed): stages parse, OCR, questions; `--answerer qwen|gemini` parameter; Pi-like limits simulated; paired baseline gate; sealed use log. Spec: `docs/CI-GATE-SPEC-2026-12-03.md`. | 370 | free to build; each Gemini promotion run per the promotion policy | Offline tests pass; a Qwen dry run produces a report; Gemini refuses without a cap |

## 3. Parked (owner side or deferred)

- Pi stuff: the 509-file ingest, S-3 hardware bench, Pi disk cleanup, live rehearsal, the professor question about OCR off the Pi.
- OCR service S-4 and S-5 (deferred); OCR close-out scope: local Tesseract and RapidOCR stays as the offline fallback, vision backend optional and scan-only, PowerPoint `shape.has_chart` extractor.
- Paid retrieval layers: LLM file cards v2 (about $0.03 per 25 files), hosted embeddings plus RRF, margin-gated card router. Only after tickets 349 to 353.
- Real-Gemini tuned-lane run on the full disjoint60 (about $0.70): low value now that it is a soft set.
- Hydrogen answerer test (30-row slice about $2): parked.

## 4. Decisions

Resolved 2026-12-03: ship v2; failover via OpenRouter; OCR is part of the solution (vision OCR backend merged, `exp/ocr-s1` rejected); the cap may be raised with a permission request and an estimate each time.

Still open: whether to evaluate or drop the ticket 277 branch (ticket 357).
