# Process critique (Fable, independent critic), 2026-12-01

Read-only review of `exp/wholedoc-lane` @ `0c683ba` (worktree AI-231-ME4-w250), the sibling OCR worktrees,
`out/mmlongdoc/*`, and the orchestrator's memory notes. No model calls, no paid calls, no secrets read.
Tags: **VERIFIED** = I checked it in a file, commit, or artifact (cited); **UNVERIFIED** = not checked, or my
estimate. Numbers I computed myself come from `out/mmlongdoc/score-*.json` per-row `score` fields
(script run inline, nothing written).

## Summary in five lines

1. The configuration the project would actually ship (the `doc_reader` whole-file lane on Gemini Flash-Lite,
   run from the Pi, over a user's multi-file zip) has **never been measured, not even on one row**. Every lane
   decision since 11-29 rests on Qwen3.8-27B on a GPU relay, on the 25 shared PDFs.
2. The "untouched" 91-row test split is **not held out**: it uses the same 25 documents as dev, and those
   documents are what the OCR, extraction, and `doc_context` work was tuned on.
3. Since the first OCR enable (1b to 2a, +6/-1 rows), the end-to-end metric has not moved. O-1 failed its own
   gate. O-2, O-3 and S-0 to S-3 have no end-to-end number at all. Work moved to a page-level composite
   whose engine ranking flips depending on which sub-metric you weight.
4. The laptop OCR service conflicts with the professor's recorded answer ("parse on the RPi only"). It is
   also sized for an unsourced 4,000-page, 1-hour scenario. The Pi already runs tesseract at about 1 s per image.
5. The frozen release's own known gaps are untouched since 11-27, and they match what the professor said
   will be asked: doc+web combos (0/4 on the unseen stand-in), the 509-file ingest never run on the Pi, and
   wording on misses. MiMoTable and FRAMES, two of the three chosen proxies, were never built.

---

## A. The ten most serious flaws (ranked by how much damage they can do to the decisions)

### A1. The production lane on the production model has zero measured rows
- Evidence (VERIFIED): every `doc_reader` run is Qwen: the headers of `score-dev-reader.md`,
  `score-dev-reader-1b.md` and `score-dev-reader-2a.md` all say "local Qwen relay (Qwen/Qwen3.8-27B)". The only
  full-ish Gemini run, `dev-gemini-low-full109`, used the **scratch script** `bench_mmlongdoc_wholedoc.py`, not
  `doc_reader.py` (Review F, LAYERS-F:16). It stopped at the cost cap with **100 of 109 rows**
  (`gemini-low-full109.log:102`), and its header says "model/thinking not recorded".
- My paired recomputation on the 73 in-scope rows that all runs share (VERIFIED, per-row scores):

  | run | lane | model | acc on the same 73 rows |
  |---|---|---|---|
  | dev-faithful | legacy chunked | Qwen | 0.186 |
  | dev-reader-1b | doc_reader, no OCR | Qwen | 0.269 |
  | dev-reader-2a | doc_reader + OCR | Qwen | 0.337 |
  | dev-wholedoc-scratch | scratch script | Qwen | 0.362 |
  | dev-gemini-low-full109 | scratch script | Gemini Flash-Lite LOW | 0.394 |
  | dev-oracle-scratch | gold pages | Qwen | 0.396 |

  So the productionized reader (2a) scores **below the scratch prototype it replaced** on the same model and the
  same rows (-2.5 pp, about 2 rows; within noise, but nobody looked). On the scratch lane, Gemini roughly equals
  the Qwen gold-page "oracle". The oracle is a Qwen-specific number, not a ceiling.
- "Whole-file 28-42% depending on model" (the brief) mixes three things: lane (scratch vs reader), model, and
  row set (100 vs 109; the 9 missing rows are 7 table and 2 text, and 2a got 3 of them right). VERIFIED.
- Decisions this could corrupt: "ship wholedoc", every OCR gate (all set against Qwen 2a), and the thinking
  level and cap choices.
- Cheapest fix: one capped Gemini run of `--lane-mode wholedoc` (`doc_reader`) on the dev rows. Measured cost
  of the scratch run was $1.174 for 100 rows (3.59 M tokens in). That needs an explicit owner approval, or run
  a 40-row stratified subset at about $0.45.

### A2. The "untouched" test split is contaminated at the document level
- Evidence (VERIFIED): `eval/mmlongdoc/questions.jsonl` has dev on 25 docs and test on the **same 25 docs**
  (intersection 25/25). The split is per question (`MMLONGDOC-BENCH.md:165`). The following were all built
  from, or tuned on, these 25 documents: the CMap/vector/scan fixes (282), `doc_context` page selection and
  10-K pinning (279/281), the O-1 caption pads ("measured on the corpus, captions sit 3-34 pt",
  BENCH:356-358), the O-3 page set (`ocr_pages.jsonl`: `corpus: .../corpus25/corpus` in the sweep header),
  and the engine and merge choice.
- On top of that, the same ~82 in-scope dev rows were inspected row by row across at least 20 scored runs
  (`out/mmlongdoc/score-*.md`: 25 files).
- Decision this corrupts: any future "locked test run" will overstate generalization, because document-level
  tuning leaks into it.
- Cheapest fix (almost free): `eval/mmlongdoc/questions-110.jsonl` already holds **154 questions on 87
  documents outside the 25** (VERIFIED), and 112 PDFs are already on disk (`~/bench_data/mmlongdoc/documents`).
  Seal a doc-disjoint set from those now (see C).

### A3. The proxy is aimed at the wrong target, and two of the three chosen proxies do not exist
- Evidence (VERIFIED): `eval/` contains only `mmlongdoc/` and `sufficiency/`. There is no MiMoTable or FRAMES
  harness anywhere in `eval/` or `scripts/`. MMLongBench-Doc is PDF-only, docs-only, static
  (BENCH:189-195 says so itself). The professor's answers (memory `project_me4-prof-answers-2026-11-24`):
  answers come "from docs, web, or a combination", "all kinds" of questions, and the file types are the ones
  provided.
- The frozen release's known limit #1 (`ME4-RELEASE-MANIFEST-2026-11-27.md`, "Known limits") is doc+web combos
  at 0/4 on the stand-in and 5/10 on golden-v2. No ticket since 11-27 addresses it (VERIFIED: no commit since
  11-28 matches combo/compound/pi run).
- Commits since 11-28 (VERIFIED, `git log`): 43 on this branch. 12-01 alone has 25, all OCR (O-2, O-3,
  S-0 to S-3).
- Decision this corrupts: the allocation of the last days. MMLongBench progress cannot show up in the
  combo/web/spreadsheet questions the professor has said will be asked.
- Cheapest fix: see B and F. Re-point effort at the frozen release's known limits and a representative set.

### A4. The OCR service is built against a constraint the professor stated, on a worst-case size nobody sourced
- Evidence (VERIFIED, memory `project_me4-prof-answers-2026-11-23`): "RPI and you can parse in advance but
  the day itself"; the orchestrator's own reading was "no laptop offload ... **Do not build laptop offload.**"
  The 11-24 answers say "all on RPi". The current framing, "OCR is a model, models can live outside", is the
  owner's reinterpretation. Nothing in the repo records the professor confirming that OCR counts as a model
  and not as parsing (UNVERIFIED that such a confirmation exists anywhere else).
- Sizing: the service and the two-stage merge are dimensioned for "4,000 pages in 1 hour"
  (OCR-SERVICE-REVIEW-NEON:20,58,117,157). Professor: "size unknown until the day". I found no source for
  4,000 OCR pages (UNVERIFIED either way). The Pi already ran tesseract 5.5.0 at a median of 1.04 s per image,
  p90 2.81 s, 81 MB peak (`.scratch/pi-check/REPORT2.md:45`, VERIFIED). At 3 local workers that is roughly
  1,000 scanned pages in about 10-20 minutes (UNVERIFIED estimate), which covers any plausible demo zip
  without a laptop.
- Decisions this corrupts: B's whole direction, and the demo's dependency surface (a second machine, a cable,
  a token, `systemd-inhibit`).
- Cheapest fix: one sentence to the professor: "May OCR of scanned pages run on a laptop on the LAN, called
  like the LLM?" Until a yes arrives, stop S-4/S-5 and keep `OCR_BACKEND=local`.

### A5. OCR work optimized a proxy-of-a-proxy; the only end-to-end OCR win was the first one
- Evidence (VERIFIED): 1b to 2a (OCR enabled) = **+6/-1 rows**, the only measured end-to-end OCR gain. O-1
  (301d) = 0.3246 vs 2a 0.3368, gate **not met** (BENCH:391; commit `31c6283`). O-2 is robustness only. O-3,
  S-0 to S-3 and the merge have **no end-to-end run**.
- The page-level engine ranking depends on the weights. Composite =
  0.30·gold + 0.25·num + 0.20·(1-CER) + 0.10·(1-WER) + 0.15·table-row, with arbitrary weights
  (`ocr_pages_sweep_tesseract.md`). Tesseract wins the composite (0.796 vs 0.680) through table-row (0.869 vs
  0.239) and CER. RapidOCR wins the two metrics closest to answering questions: **gold-string recall 0.836 vs
  0.723** and number recall 0.890 vs 0.852 (VERIFIED, `ocr_pages_sweep.md`, `ocr_pages_sweep_tesseract.md`
  in ocr-o3). CER is scored against pypdfium2 native text in content-stream order, which the doc itself says
  is dominated by 2-column order (BENCH:472-475). Table-row is "every cell on one OCR line", a
  line-builder artifact that the docs assign to O-4.
- The merge numbers behind the S-4 design (gold 84%, table-row 0.87, CER 0.27, "tess_conf<0.90" 77%) are
  labelled "(brief)" in OCR-SERVICE-REVIEW-NEON:120-122. I found **no committed script or output** for that
  merge experiment, in the repo or in the ocr-o3 `out/` (UNVERIFIED; the numbers are not reproducible from
  disk).
- Cheapest fix: no further OCR engineering without an end-to-end Qwen reader run on the OCR-affected dev rows
  (free), and commit the merge experiment's script and output before anything cites it.

### A6. The scorer rewards silence and was never calibrated
- Evidence (VERIFIED): every unanswerable credited in `dev-faithful`, `dev-reader-1b` and `dev-oracle-scratch`
  (24/24 each) is `extractor: "lane:none"`. The lane returned nothing, for any reason, and scored 1.0. A
  broken lane scores 100% on unanswerables. `clean_refusal` (score_clean.py:420) does not separate "the model
  judged it unanswerable" from "retrieval or the pipeline produced nothing".
- The calibration gate ("agreement >= 90% / kappa >= 0.80 ... before any number is trusted", BENCH:221;
  `calibration-50.md` header) was **never graded**. There is no graded sheet or result anywhere. The sheet
  is from the bare 273 run, and its rows are mostly `lane:none` (Reconvene E:169 says 40/50).
- `score_clean` is lenient in ways tuned on dev (VERIFIED, `scripts/mmlongdoc_score_clean.py`):
  `clean_number` strips unit words **without scaling** (:100-115), so "41 billion", "41 million" and "41
  thousand" all normalize to "41", and a lakh-vs-crore error is invisible. A word-boundary substring of 4+
  characters scores 1.0 (:183-186), so "United States" matches "United States Steel". Every rule is named
  after the dev row that motivated it. All 6 gold overrides are dev rows (VERIFIED), and they were found only
  where the system looked wrong (one-directional review).
- Used in gates: O-1's gate was on WAR_clean and AnsAcc_clean (ticket 301, BENCH:391).
- Cheapest fix: hand-grade 40 rows of the current reader run (about 30 minutes). Split `clean_refusal` into
  "model said not answerable" vs "no output". Make the unit rule magnitude-aware or drop it.

### A7. Gates are underpowered, and attribution is asymmetric
- Evidence (VERIFIED): at n=82, 2a's 0.337 has a Wilson 95% CI of **0.244-0.444** (computed). The three O-1
  builds differ from each other by 2 rows (BENCH:392-395), so build plus run noise is about 2 rows. The O-1
  gate "beat/equal 2a" therefore has roughly coin-flip power. No repeat run of an identical config exists to
  measure run-to-run variance.
- Asymmetry (VERIFIED, BENCH:378-390): the O-1 losses are explained away as "model counting flip" and
  "context-composition flips, not lost evidence", while 1b to 2a's gains are counted as "recovered" ("five
  hold"). The same reasoning applied both ways would call most of +6/-1 noise too.
- Review C §8 and E §4.3 already said this (n=69 cannot see 3 pp). Gates kept being set at "beat/equal".
- Cheapest fix: pre-register paired win/loss counts, require >= 4 net wins for "better", and run the
  incumbent config twice once to measure noise.

### A8. The shared-corpus headline measures something the demo does not do, and the demo's real retrieval problem is unmeasured
- Evidence (VERIFIED): the hand rating says >= 27/82 dev rows are not self-contained in a shared corpus
  (PARKED P6 section "dev diagnosis"). `doc_context` picks the right file 69/109 on **25** files (BENCH:285-289).
  The wholedoc lane has never been run on `standin_c2.zip` (387 files, 12,945 chunks) or corpus48 (no ticket
  272-313 mentions them; VERIFIED by grep). The professor's zip is many files of mixed types. File selection
  on 387 files is where a whole-file lane lives or dies.
- Decision this corrupts: "wholedoc beats legacy". The legacy lane scored 27/35 on the stand-in (manifest).
  The wholedoc lane's number there is unknown and could be lower (UNVERIFIED).
- Cheapest fix: rerun the stand-in's 35 questions (with the existing judge) on `DOC_LANE=wholedoc` vs legacy,
  with Qwen, free.

### A9. Latency and cost numbers come from the wrong machines
- Evidence (VERIFIED): `bench_ocr_pages.py:16,73,727,733` label the AMD EPYC 7742 node's times "laptop", and
  BENCH:461-470 publishes a "Recommended laptop config" and a "Pi 4 projection" that are ×4/×6 multipliers, not
  measurements. The tesseract sweep's Pi note still says "PP-OCRv6 small - the only model"
  (`ocr_pages_sweep_tesseract.md`, a copy-paste error). The S-1 load test (`0694a25`, on this node) found
  RapidOCR **p50 13.9 s / p95 19.5 s** under mixed load and 13/400 429s, through weighted-FIFO starvation.
- Wholedoc turn latency: BENCH:325 says "1.5 s ... to 5 s or more". The Qwen relay's 2a p50 is 2.4 s, p95 8.5 s
  (`run-dev-reader-2a.jsonl`, VERIFIED). That is a GPU relay re-reading the same 25 docs, possibly prefix-cached
  (UNVERIFIED). The Pi-to-Gemini time with 36k tokens on average (3.59 M / 100 rows) and up to about 115k is
  unmeasured. `DOCS_TURN_BUDGET_S = 6.0`.
- Cheapest fix: one Pi-side timing of 10 wholedoc questions against Gemini, during the same capped Gemini run
  as A1.

### A10. Merge-before-acceptance, and docs that outrun their numbers
- Evidence (VERIFIED): S-1 was merged into `exp/wholedoc-lane` at `0c683ba` (parent `23dff7e`, commit message
  "load measurement still pending"). Ticket 311's own acceptance was the loopback load test. The measurement
  commit `0694a25` landed afterwards on `exp/ocr-s1` and is **still not merged** (`git log 0c683ba..exp/ocr-s1`).
  It found the starvation above. S-2 and S-3 were merged with S-3's EliteBook and Pi runs explicitly left to
  the owner (ticket 313:9). So "S-1 to S-3 merged" means code merged, gates unmet.
- Commit `31c6283`'s message says "q1044 gained" and "~392 s". The corrected docs paragraph (`2080393`) says
  464 s and does not list q1044 as a fix. That is incident (f), confirmed in git.
- Cheapest fix: a merge rule. No merge into the integration branch until the ticket's acceptance numbers are
  in the commit; a merge with an unmet gate goes in as `WIP:` with the gap named.

Incidents (a) to (j) you already admitted, checked: (a) VERIFIED (PARKED, "Correction" section); (b) VERIFIED
(`score-dev-gemini.md` header says "local Qwen" on a Gemini run, and the run was bare; Review C §2); (c)
VERIFIED (BENCH:10-19); (d) VERIFIED, and it is broader than 4 rows, see A6; (e) $1.174 in one run VERIFIED
(`gemini-low-full109.log:103`) against the $0.50 total cap in memory `project_no-tavily-for-now`. The
approvals themselves are UNVERIFIED; the 200k-token loop is UNVERIFIED (E mentions the risk only); (f)
VERIFIED; (g) UNVERIFIED (one leftover `stash@{0}: tmp-baseline-mypy` exists on this branch); (h) VERIFIED
(`lscpu` = EPYC 7742); (i) the gating `START_OCR` is already present in `85b3767` itself, so I could not see
the ungated state in git (UNVERIFIED); the release branch has no `start_ocr` (VERIFIED by diff stat); (j)
VERIFIED, and it is worse because of A2.

---

## B. Is the OCR-service direction the right use of the remaining time?

**No. Stop it at S-3, and do not build S-4/S-5 before the demo.**

- **Expected value is small and unproven.** All of OCR's measured end-to-end value is +5 net rows on 82 dev
  rows, from turning OCR on at all (1b to 2a). Everything after it (O-1 crops, O-3 engine sweep, the
  merge) shows zero or negative end-to-end movement, or was never run end-to-end (A5). The service changes
  *where* OCR runs and *which* engine, not *whether* scanned text exists. Pi-local tesseract already gives the
  "whether". The best case for the service is a faster ingest of a very scan-heavy zip. The probability that
  the professor's zip is large and mostly scanned is unknown; I would put it under 25% (UNVERIFIED judgment).
- **Rule risk.** A4: the professor's literal answer was parse on the Pi. If OCR counts as parsing, the
  service is a liability on the day, not a feature.
- **Demo risk.** With the release frozen, flags off and `START_OCR` defaulting to 0, the direct risk is low
  (VERIFIED: the release branch is untouched apart from the crash-safe OCR commits `7659ba1`/`b1546ed`). The
  real cost is opportunity: about a day and a half (11-30 afternoon to 12-01, 25 commits on 12-01) went
  into a component whose best case does not touch the doc+web, spreadsheet, or miss-wording questions.
- **Opportunity cost.** The same 1.5 days could have closed: the combo gap (0/4), the 509-file Pi ingest
  never run, the Ethiopia docs_miss, the A1 measurement, and a representative held-out set.
- **What I would do instead, in order:**
  1. (2 h, free) Build the representative set (C) and run the **frozen release** against it. It is the demo,
     and its number is the baseline everything else must beat.
  2. (30 min, free) Run the 509-file / 160 MB ingest on the Pi with `--ocr` and local tesseract, with the O-2
     deadline (the frozen crash-safe fix is on the release branch). This answers "is Pi-local OCR enough?"
     with the real machine.
  3. (half a day, free) Doc+web combo: the frozen limit #1. Even a 2/4 to 3/4 move there is worth more than
     any OCR delta, because the professor named combos explicitly.
  4. (about $0.45-1.2, approval) A1: `doc_reader` on Gemini, plus Pi-side latency. Only then decide whether
     `DOC_LANE=wholedoc` is a demo candidate.
  5. Park S-4/S-5 with their reviews and contract. They are reusable after the demo if the professor
     approves offload.

---

## C. Evaluation validity

- **Reuse and overfitting.** The same 82 in-scope dev rows were scored at least 20 times (25 score files) and
  hand-read row by row in tickets, reviews and the docs. The test half shares all 25 documents (A2). Treat
  every dev number as a training-set number.
- **n and noise.** n=82: a 95% CI of about ±10 pp around 0.34. Build noise is about 2 rows. A test at n=69
  detects only about 9 or more net wins (Review C §8, E §4.3; I agree with their arithmetic). Every
  "beat/equal" gate so far has been below the noise floor.
- **Proxy vs production model.** All lane and OCR conclusions are Qwen3.8-27B. On the only like-for-like rows
  (scratch lane), Gemini LOW was +3.2 pp over Qwen (A1 table): small, but the *direction* of differences
  between lanes may still flip. Example: Gemini's earlier runs cited wrong files more (Review C §2) and
  answered 4/24 unanswerables (`score-dev-gemini-low-full109.md`, VERIFIED). Unanswerable behaviour is
  model-specific and has to be measured on Gemini.
- **Scorer.** The extractor is Qwen, uncalibrated (A6). Unanswerable credit is "no output" (A6). score_clean
  is lenient and dev-derived (A6). Of the official rules, only the vendored ones are trustworthy, and they are
  known to be strict (dead `rstrip("million")`, Review C §6).
- **Shared-corpus ceiling.** At least 27/82 rows are not self-contained (hand rating). `--doc-scoped` is the
  right diagnostic for comprehension. The shared-corpus number mostly measures file selection on 25 PDFs,
  which is neither the official task nor the product (many mixed files).
- **What the benchmark says about the professor's questions.** It says something about reading long PDFs
  (financial 10-Ks, papers, slide decks) when the right file is found. It says **nothing** about: web or
  combo answers, spreadsheets/CSV/DOCX/HTML (zero such files; Reconvene E:172), spoken-question noise (ASR
  errors), Taglish, latency on the Pi, multi-turn follow-ups, or a 387-file catalog.
- **A cheap representative held-out check (about 3 h of work, $0 with Qwen as the judge):**
  1. 40 questions written *before* looking at any system output, sealed in a file with a sha256 committed
     first. Mix: 10 doc-only over `standin_c2` / corpus48 mixed types (xlsx, csv, docx, pdf, scans), 8 doc+web
     combo, 6 web-only, 6 unanswerable-from-docs (some answerable from the web, some not), 5 spreadsheet
     computations, 5 scan/OCR-dependent. Have someone other than the orchestrator write them (the owner, or
     a fresh agent with no repo access to the run logs), phrased the way a person speaks.
  2. MMLongBench doc-disjoint check: 60 self-contained questions from the 154 rows on 87 non-corpus25
     documents in `questions-110.jsonl` (already sampled, PDFs already local), run doc-scoped. Run it once
     per candidate, never tune on it.
  3. Score with the existing `judge_eval.py` plus a hand pass on every disagreement. Report paired wins and
     losses vs the frozen `1421c7c`, not just accuracy.
  4. One run each: frozen release, `exp` with `DOC_LANE=wholedoc` on Qwen, and the same on Gemini (approval).
     The decision rule is written down before the runs.

---

## D. Engineering-process critique

- **Ticket/delegation loop.** Tickets are 9-19 lines with no Execution Log (0 of the 24 tickets 268-313 have
  one, VERIFIED). That breaks the orchestrator's own rule (agents.md "Per-Task Tickets"). The result is that
  reasons and numbers live in commit messages and in BENCH.md paragraphs written by the same agent that
  wants the gate met (incident f).
- **Time limits.** Several Qwen tickets hit 90 minutes (incident f; S-1 "load measurement not produced before
  the time limit", `23dff7e` message, VERIFIED). The pattern is a big ticket (server + tests + measurement)
  bundled into one slot. Split *build* and *measure* into separate tickets, and run the measurement as the
  orchestrator with a fixed script.
- **Verification habits.** Good: reproducing claims by SQL or recomputation (the zero-passage retraction, the
  O-1 duplicates). Bad: the verification target is local (did the patch work?), not global (did the product
  metric move?). See A5/A10. Reviewers (agy) label "(brief)" numbers inside VERIFIED tables
  (OCR-SERVICE-REVIEW-NEON:115-122): orchestrator-supplied numbers come back as "verified" findings.
  That is circular.
- **Worktree and environment hygiene.** 47 worktrees, including `/tmp/standin/run/old` (VERIFIED,
  `git worktree list`). Untracked `.qwen/*.pid/.log`, `.venv`, `pipeline/.venv` sit in worktrees (ocr-o3,
  ocr-s1). Tests run via one shared venv with `PYTHONPATH` overrides and "do NOT use uv run (it rewrites the
  shared editable install)" (ticket 301 header). That is a known trap (memory: ".pth venv trap"): a test can
  import another worktree's `src`. A leftover stash is on this branch. Fix: one venv per active worktree,
  prune finished worktrees, and a `python -c 'import voice_agent; print(voice_agent.__file__)'` check in every
  ticket's test command.
- **Documentation overclaims.** BENCH.md is a 477-line accretion where each ticket appends its own good news.
  Examples: "Recommended laptop config" measured on EPYC; "the remaining deltas are consistent model-behavior
  flips" (an untested causal claim); "1.5 s ... to 5 s" turn time from a GPU relay. Fix: one results table
  (run tag, lane, model, rows, acc, CI, paired W/L vs baseline, machine), regenerated from `score-*.json`,
  never hand-written.
- **Spend control.** $1.174 in one run, plus about $0.65 of supplement lookups, plus smaller runs, against a
  remembered $0.50 total cap (VERIFIED amounts in the logs; approvals UNVERIFIED). Fix: a hard per-run
  `--max-usd` (one exists for the scratch run; make it mandatory and default to $0.25), and one ledger file
  appended by every paid script.
- **Next 24 hours.** (1) Freeze `exp/wholedoc-lane` for features. (2) Write the sealed set (C1) before any
  further run. (3) Rule: no merge without gate numbers in the commit. (4) Rule: every paid run is pre-approved
  with its cap in the command line. (5) Prune worktrees and venvs down to the active ones. (6) Rule: no new
  review round (agy/neon) until a measurement changes; reviews are now producing plans faster than the plans
  get validated.

---

## E. Claims I could not verify or found false

| # | Claim (where) | Status |
|---|---|---|
| 1 | Merge experiment numbers, gold 84% / table-row 0.87 / CER 0.27 / 77% for conf<0.90 (OCR-SERVICE-REVIEW-NEON:120-123, tagged "VERIFIED (repo) + brief") | **UNVERIFIED**: no committed script or output found |
| 2 | "Recommended laptop config ... p90 3.9 s/page" (BENCH:461-464) | **FALSE label**: measured on AMD EPYC 7742, not the EliteBook |
| 3 | "Recommended Pi 4 projection ... under the 25 s target with margin" (BENCH:467-471) | **UNVERIFIED**: ×4/×6 multiplier, no Pi run; RapidOCR is not installed on the Pi (OCR-REVIEW-NEON §0.3) |
| 4 | Tesseract sweep note "Model size is the same (PP-OCRv6 small...)" (`ocr_pages_sweep_tesseract.md`) | **FALSE**: copy-paste from the RapidOCR report |
| 5 | "The test half is for the 269 arms" / test "untouched" (BENCH:179, brief) | **MISLEADING**: same 25 docs as dev, document-level tuning leaks (A2) |
| 6 | "the calibration sheet exists before any number is trusted" (BENCH:221) | **NOT DONE**: no graded sheet; numbers were trusted anyway |
| 7 | "Unanswerable 24/24" for 301d, 100% for faithful/1b (BENCH:377; score files) | **TRUE but uninformative**: all credit is `lane:none` (A6) |
| 8 | "the remaining deltas are consistent model-behavior flips, not duplicate/content defects" (BENCH:392) | **UNVERIFIED**: no repeat run measures flip rate; q0994's evidence pages lost about 73% of OCR chars (BENCH:384), which is a content change |
| 9 | "the wholedoc bench rows reproduce exactly what agent_server does with DOC_LANE=wholedoc" (BENCH:317-318) | **UNVERIFIED** on Gemini (never run); true at most for Qwen in-process |
| 10 | "The wholedoc turn takes 1.5 s ... to 5 s or more" (BENCH:325) | **UNVERIFIED for the Pi/Gemini path**; Qwen relay p95 is 8.5 s |
| 11 | "Layer 1" Gemini 41.8% (brief, LAYERS-F:16) vs the score file's 0.3936 in-scope on 73 rows | **INCONSISTENT**: different denominators; neither is `doc_reader` |
| 12 | Reconvene E's T4 (Pi check), T5 (Gemini LOW/MEDIUM micro-test), T7 (locked test + ME4-Core-80) | **NOT DONE**: no artifact or commit; OCR work went ahead of them |
| 13 | Second Opinion D: "27/35 (77.1%) on unseen standin_c2" used as proof that "half the pain is a benchmark illusion" | **TRUE number, wrong inference**: a different lane, judge and question set; it does not show what MMLongBench misses |
| 14 | OCR-SERVICE-REVIEW-NEON: "realistic EliteBook Tesseract-only 30-45 min" and the Tiger Lake vs Zen 2 speed ratios | **UNVERIFIED** (estimates and search summaries; S-3 EliteBook run not done) |
| 15 | Contract: "rapidocr slots 2, core_cost 2" fits 4 cores without starvation | **FALSE under mixed load**: `0694a25` p50 13.9 s, 13/400 429s; the fix is unmerged |
| 16 | Commit `31c6283`: "q1044 gained", "~392 s" | **CONTRADICTED** by `2080393` / BENCH:369-388 (464 s; q1044 not listed) |
| 17 | P6 "dev diagnosis": ">= 27 of 82 not self-contained" | Plausible, **partly UNVERIFIED**: the 17 accepted rows were never hand-rated (PARKED says so); Review C puts the true ceiling at 15-22 |
| 18 | "Clean refusal collapsed from 100% to ~80%" | **TRUE** for Gemini-scratch (16/20 clean, 4 answered; VERIFIED), but the 100% was `lane:none` credit, so "collapsed" overstates a change in model behaviour |

---

## F. STOP / DEFER / KEEP / START

**STOP**
1. S-4 (pipelined ingest + two-stage merge) and S-5 (LAN gate) before the demo.
2. Further page-level OCR sweeps and composite tuning without an end-to-end run.
3. Calling EPYC numbers "laptop" and multiplier projections "Pi".
4. Merging tickets whose acceptance measurement is pending (S-1).
5. Scoring decisions on `score_clean` and unanswerable accuracy as they are defined now.
6. New agy/neon review rounds on plans that have not been measured.
7. Paid runs without a per-run cap written on the command line and an approval on record.
8. Inspecting dev rows one at a time to explain deltas below the noise floor.

**DEFER (after the demo or after the professor answers)**
1. The laptop OCR service as a whole (needs the professor's yes on offload).
2. O-4 table-row rebuild and the merge policy.
3. The legacy-lane cleanup and regex retirement (Reconvene E §DELETE).
4. MMLongBench test-split run (it is contaminated; use the doc-disjoint set instead).
5. Sufficiency supplement promotion (P5 found 8-12% misleading after gates; it is not demo-ready).
6. Hermes/agent-loop experiments.

**KEEP**
1. The frozen release and its rollback chain, untouched; the crash-safe OCR fix on the release branch.
2. Flags default off (`DOC_LANE=legacy`, `START_OCR=0`, `OCR_BACKEND=local`).
3. The official vendored rules with the sha256 pin; the honest stratified reporting.
4. Retractions written into the docs (the zero-passage correction is the model to follow).
5. `--doc-scoped` as the comprehension diagnostic.
6. O-2's per-file OCR commit and resume, which is real robustness for the day.

**START**
1. A sealed, representative 40-question set written by someone who has not seen run output (C).
2. A doc-disjoint MMLongBench check from `questions-110.jsonl` (154 rows, 87 docs, PDFs local).
3. The frozen release scored on (1), as the baseline.
4. The 509-file Pi ingest with local tesseract OCR and a deadline: the real size risk.
5. Doc+web combo work against the frozen limit #1 (0/4).
6. One capped, approved Gemini run of `doc_reader` plus Pi-side latency (A1/A9).
7. Asking the professor one question: does OCR count as a model that may run off the Pi?
8. A generated results table (tag, lane, model, machine, n, CI, paired W/L) replacing hand-written BENCH paragraphs.

### Verdict

The demo build is the frozen `1421c7c` (plus the crash-safe OCR commits on the release branch). Its
measured state has not changed since 11-27: 27/35 on the unseen stand-in, 27/40 on corpus48, a first answer in
about 1.3 s median on the Pi. Everything since is experimental, flag-gated, and measured only on a contaminated
PDF proxy with a proxy model. Nothing since 11-27 has made the demo better or worse. The risk of the past four
days is opportunity cost, not breakage: they went into a docs-only PDF benchmark and an OCR offload the professor's
words arguably forbid, while the known gaps in the shipped build (combos, a large ingest, miss wording) stayed
open. Readiness: the demo is about as ready as it was on 11-27. That is adequate for doc-only questions over
born-digital files, and weak on combos and unknown-size inputs. **The three things most likely to go wrong on the
day:** (1) a doc+web combo question gets only the web half, or a wrong document accept (0/4 on the stand-in,
plus the known table-premise false accept); (2) the professor's zip is larger or more scan-heavy than anything run
on the Pi (the 509-file ingest was never run; the only Pi OCR timing on record is 30 images, REPORT2), so ingest overruns the
window or an OCR phase is cut by the deadline, leaving scanned content unread; (3) network or LAN flakiness
(Gemini and grounding depend on it; the "can't reach the internet" path on a flapping network is untested per the
manifest), made worse if anyone switches on the laptop OCR service or `DOC_LANE=wholedoc` on the day without a
Pi-side rehearsal.
