# ME4 adversarial critique (Fable, 2026-12-02)

Independent, read-only review. No paid calls, no code edits, no git writes. Tags:
**[V]** = I checked the file or data myself; **[A]** = taken from the owner's summary and not checked.

## 0. Bottom line in five sentences

1. **The frozen ship build cannot answer anything right now.** The frozen agent brain, the document lane and web grounding all call Gemini through the `google-ai-studio` key, which returns HTTP 402. There is no provider failover. Fixing credits (or adding an OpenRouter failover) is worth more than everything else on the open list put together. [V]
2. **Almost no number in the experiment program measures the build you will demo.** Production is the legacy lane on Gemini 3.1 Flash-Lite with thinking **MINIMAL**. Dev numbers are wholedoc on Gemini at thinking **LOW**. The sealed baselines use the **Qwen** relay. The questions are MMLongBench PDFs, not the professor's mixed zip. The only demo-shaped evidence is the Pi stand-in run (27/35 pass, 1.33 s median), and it predates the credit outage. [V]
3. **The sealed sets are no longer sealed.** Sealed rep40 combo failures were fixed by name in ticket 332 and then "final-run" scored 6/8. disjoint60 and rep40 have each been observed by roughly 4 answerers and 5 router configurations. [V]
4. **You are optimizing MMLongBench dev (82 rows, about 30 scored variants) toward finance-ratio and benchmark-scorer quirks.** Meanwhile the real embarrassment risks are confidently wrong answers (production Gemini WAR_clean 0.25 on dev, 4/24 unanswerables answered) and the full 509-file Pi run, which has never been done. Neither is on the open list. [V]
5. **Ship the frozen build plus a credits/failover fix, rehearse on the Pi with the real zip, and stop benchmark work.** Do not promote wholedoc, routing v2 or the calculator before demo day.

## 1. Critique of the evidence

### 1.1 The Gemini outage kills the default ship build (the most important finding) [V]
- `git show 1421c7c:pipeline/src/voice_pipeline/agent.py:54`: `MODEL = "gemini-3.1-flash-lite"`. The key is `read_key("google-ai-studio")` at line 125.
- The same key is used in `ask_documents.py:1222`, `doc_answer.py:726` and `src/voice_agent/mcp_servers/gemini_grounding.py:38`.
- There is no 402/quota failover anywhere in `pipeline/src` at 1421c7c. The only quota mention is a dry-run message (`dryrun.py:409`). The Qwen/OpenRouter fallback in `config/delegate.toml` covers the delegate tool only.
- So the plan "the default ship build stays the frozen 1421c7c" currently means "ship a build whose brain, docs lane and web lane all fail." Every benchmark discussion is secondary to this.

### 1.2 The measurements do not measure the shipped system [V]
| Claim | What it actually measured | Shipped system |
|---|---|---|
| Gemini dev 29/73 | wholedoc lane (`lane_mode wholedoc-gemini-file`), thinking LOW (ticket 334 factory default), 25 PDFs | legacy lane, thinking MINIMAL (`ask_documents.py` at 1421c7c: `ThinkingLevel.MINIMAL`) |
| rep40 / disjoint60 legacy vs wholedoc | Qwen3.8-27B relay answerer | Gemini 3.1 Flash-Lite |
| Promotion gate "frozen + 8 pp" | unclear what the frozen baseline number is. There is no Gemini-MINIMAL legacy run on dev or the sealed sets | — |
| Routing "user-style" R@1 0.91 at 482 files | 100 Sonnet-written questions, **100% PDF**, 34 gold files (`eval/routing/unsealed100.jsonl`) | professor zip: office docs, sheets, scans, html, md |

The one number close to demo conditions is in the release manifest: the Pi on the 387-file stand-in at 1421c7c scored 27 pass / 4 partial / 4 fail, with a 1.33 s median first answer. That run was on Gemini with credits. [V, `docs/ME4-RELEASE-MANIFEST-2026-11-27.md`]

### 1.3 Leakage and seal erosion [V]
- **The combo sealed result (6/8) is contaminated.** Ticket 331 ran the gate over the sealed rep40 combos and named the failing rows: rep-006 (L1B calc guard) and rep-022/023/024/037 (referential chains). Ticket 332 fixed exactly those two defect classes. Ticket 333 then did the "one-time final run" on the same rows and reported 6/8, versus 3/8 before. The +3 rows are rep-006, rep-023 and rep-037, the very rows inspected. That is tuning on test. (`docs/MMLONGDOC-BENCH.md` lines 672-770.)
- **Dev and sealed share a question.** Sealed rep-024 is "word-for-word the dev dc-012 question" (same doc, line 770).
- **disjoint60 and rep40 have been looked at many times.** Answer runs exist for Qwen legacy, Qwen wholedoc, Haiku, and a Gemini 20-row subset. Router outputs exist as `out/routing/{disjoint60,rep40}-{baseline,verify,sealed-obs-default,sealed-obs-v2,v2-final}.json`. Each look is individually "observation only," but model and lane choices were made after seeing them. Treat both as soft dev sets from now on.
- **Dev has about 30 scored variants** (`out/mmlongdoc/score-dev-*.json`). Every "accepted" or "rejected" call on 73-82 rows after that many looks carries a forking-paths penalty. One row is 1.4 pp.
- **The ticket 337 fixes are dev-derived.** The calculator, anti-refusal and OCR fixes were identified on the same 25 dev failure rows they would be scored on. The "+2-4 rows" estimate is an in-sample upper bound, not a forecast.

### 1.4 Numbers that do not match the files
- **"25 right-file failures (16 visual-evidence, 9 text-only)."** The taxonomy (`~/AI-231-ME4-h337/docs/research/ERROR-TAXONOMY-337.md` §2) finds only **7** genuinely visual (READ_CHART_FIGURE) failures out of 25. The rest are arithmetic (5), selection (4), disputed gold (3), scorer (3), refusal (2) and extraction (1). The "16" is evidence-source labels, not cause. This matters because it overstates how much a vision build could ever recover. [V]
- **"rep40 R@1 0.55 -> 0.50, one row lost."** It is actually two lost (rep-020 1->2, rep-038 1->2) and one gained (rep-027 2->1), net -1 (ticket 339 log, `~/AI-231-ME4-h339/docs/tickets/339-lexical-routing-v2.md`). The rows were not investigated. [V]
- **"29/73."** The official sum is 28.7 (0.3936). clean_strict is 0.4372 and clean with overrides is 0.4521 (33.0 rows) (`out/mmlongdoc/score-dev-gemini-low-full109.md`). The headline should state which scorer it uses. [V]
- **"Haiku not better than Gemini 3.1, p about 0.013."** This holds on the official score (14 vs 3 rows only one model gets, p=0.0127). It also holds on score_clean (16 vs 4, p=0.0118), so it is not a scorer artifact. I recomputed both from the score JSONs. It applies to the plain prompt only. [V]
- **"Page images do not help even with ORACLE pages (<=3 of 16 fixed)."** See 1.5. The conclusion is weaker than stated. [V]
- **Spend $6.3.** The doc records the OpenRouter counter at $3.16 -> $5.88 for that session. [A for the later delta]

### 1.5 Rejected on weak evidence
- **Page images.** In `out/mmlongdoc/score-dev-vorc-{text,hybrid}.json` (22 rows, Gemini 3.1 Lite, thinking low, oracle pages), hybrid scores 7 rows right versus 3 for text-only oracle: **+4 rows, +18 pp on the failure set.** Three rows were turned from Gemini-wrong to right (q0143, q1042, q1043). That is the same size as the calculator fix you accepted (+2-4).
  - The text-oracle arm is itself broken. It *loses* q0240, q0281 and q0286, which full wholedoc got right. So "oracle text vs oracle images" is not a clean ceiling.
  - Images fixed none of the 7 true chart/figure rows, and no `media_resolution` is set anywhere in the repo (grep: zero hits).
  - Verdict: "vision does not help" is not established. What is established is that "vision is not worth building before demo." That is the right call for a different reason: build cost, latency and outage exposure. [V]
- **Haiku rejected as an answerer.** It was rejected on gates that the production Gemini also fails on dev: WAR_clean 0.247 against a gate of 0.12, and 4/24 unanswerables answered against a gate of at most 1/10 (`score-dev-gemini-low-full109.md`). The gates are being applied asymmetrically. [V]
- **Agentic loops and the bounded second look.** This was rejected on the dev set with n around 25 failure rows. That is probably right for latency anyway. [A]

### 1.6 Accepted on weak evidence
- **Wholedoc over legacy.** On rep40 the two lanes tie 15/20, with one flip each way, and wholedoc has 1 confident-wrong answer against 0. On disjoint60, McNemar gives p=0.34, and wholedoc is the "more reckless" lane (WAR 0.15 vs 0.083) (`docs/MMLONGDOC-BENCH.md` §330). Both comparisons use Qwen, and wholedoc has never been timed on the Pi. There is **no evidence** that wholedoc beats the shipped lane on the shipped model. [V]
- **Routing v2.** It improves the Sonnet-written PDF set by 4 rows, misses its own pre-registered dev gate, and nets -1 on the most demo-like set (rep40 stand-in). [V]
- **Haiku ≥ Gemini on the tuned lane.** 7 vs 6 on 16 rows. That is noise. [V]
- **Gemini 3.1 over 3.5 Lite.** 5 vs 2 on 21 rows, p 0.37. This is noise too, but the default choice is fine. [V]

### 1.7 The benchmark is not the demo [V/A]
MMLongBench-Doc is single long PDFs with deictic questions ("on slide 27", "this paper"), 10-K ratio arithmetic and colour or icon questions. The demo is a professor speaking questions about a 509-file mixed zip (office, sheets, html/md, scans, OCR), plus web and doc+web.

Most of your "cheapest fixes" target 10-K financial ratio definitions (q1042-q1048) and scorer comma handling. Neither is likely to show up live. The professor's questions will look more like rep40 (office 10, sheet_math 5, html_md 5, unanswerable 6, combo 8, web 6). On rep40 both lanes are already at 15/20, and the failure mode there is abstention, not wrong-file.

## 2. Adversarial view: you are optimizing the wrong thing

**What the professor will do:** ask 10-20 spoken questions, probably a few per file type, at least one doc+web, one "not in my documents," one spreadsheet calculation, probably one follow-up, and maybe one on a scanned page.

**Where you most likely embarrass yourselves, ranked by probability times visibility:**
1. **Nothing works (402 / credits / network).** [V] There is no failover and no rehearsal since the outage.
2. **Confidently wrong answers.** The production model on dev has WAR_clean 0.25 and answered 4 of 24 unanswerables. A wrong number said confidently in voice is worse than "I couldn't find that." Wholedoc and Haiku both *increase* this. [V]
3. **The full 509-file / 160 MB zip has never been ingested on the Pi.** Manifest known limit 6. I found no later record in docs. Ingest time and RAM at full size are unknown. The stand-in took 271 s at 387 files. [V for "not in docs"; A for "not done"]
4. **Doc+web compound.** In the frozen build, compound speaks only the web half unless the question names the documents (0/4 on the stand-in, manifest limit 1). The improved version lives only on exp branches, and its sealed 6/8 is contaminated. Separately, with Haiku as the split model the 2 s split budget timed out on 11/15 rows. [V]
5. **Spoken-answer quality and ASR.** Nothing in the current program measures how answers sound: file-name prefixes ("As per Alexander_Wade_House.html:"), URLs read aloud (the combo outputs include raw https URLs in spoken text), or "no search was needed" leakage. These are cheap to fix and highly visible. [V from the combo tables]
6. **Latency** under wholedoc's 140k-token single calls from the Pi. This has never been measured on the Pi. [A]

**Is wholedoc versus legacy justified?** Not for demo day. It is a reasonable research direction. The evidence shows a tie on demo-like data, more reckless answering, and no Pi validation. The simpler move (frozen build, credits, failover, rehearsal) dominates on expected outcome per hour.

## 3. Ranked actions (at most 5)

| # | Action | Expected gain | Cost | Risk | Cheapest confirming test |
|---|---|---|---|---|---|
| 1 | **Restore Gemini credits today.** Also add a provider failover (Gemini 402/5xx -> OpenRouter `google/gemini-3.1-flash-lite`, same prompts) as a crash-class fix on release (it qualifies: the build is down). | From 0% working to the stand-in's ~77% pass. Dominates everything else. | Credits about $10-20. Failover about 2-4 h plus tests. | Low if the failover is the same model via another route. Keep JSON-schema parity in mind: OpenRouter may not enforce `response_json_schema`, so use the existing `loads_first` tolerant reader. | One live question per lane (docs, web, brain) on the Pi with the Gemini key deliberately invalid: each must answer via the failover. |
| 2 | **Full dress rehearsal on the Pi** with the real 509-file zip (or the closest stand-in), spoken, about 25 professor-style questions across every file type, plus web, compound and unanswerable. Log p50/p95, wrong-confident and abstain. | Finds the unknown unknowns: ingest time and RAM at full size, ASR, latency, spoken form. Highest information per hour. | Half a day, under $1. | None (read-only on the build). | It *is* the test. Pass bar: no crash, p95 ≤ 6 s, ≤ 1 confident-wrong. |
| 3 | **Bias the shipped lane toward abstention over confident-wrong, and polish the spoken form.** Strip URLs and filename extensions from speech, say "your file X" instead of "As per X.html:", and keep the honest "I couldn't find that in your documents" wording (manifest limit 3: misses say "couldn't confirm with a search" and nothing about the documents). | Removes the most visible embarrassments. | 2-4 h, $0. | Low. Text-only output changes. | Re-run the rehearsal question list and check that every spoken answer reads naturally aloud and that no misses mention a "search." |
| 4 | **Re-baseline the production configuration once on rep40 doc strata plus 20 own professor-style questions**: legacy lane, Gemini, MINIMAL. This gives the "frozen" number the gate is defined against. Freeze a NEW truly sealed set (20-30 questions written about the real zip by someone who has not seen results) and use it once, at the end. | Makes any later promotion decision honest. | About $0.30. | Low. | Its existence. |
| 5 | **Only if 1-4 are done: a calculator step for spreadsheet math, behind a flag, tested on the sheet_math rows**, not on 10-K ratios. | Small, but sheet_math is a likely demo question type. | 3-5 h, about $0.10. | Medium (new code path). | sheet_math rows on rep40 plus 5 new spreadsheet questions: no new confident-wrong. |

### STOP
- MMLongBench dev tuning: scorer fixes (h340), 10-K ratio arithmetic, routing ceiling chasing, model bake-offs on 16-20-row subsets.
- Further reruns on disjoint60 and rep40 under the name "sealed." They are not sealed anymore. Call them soft-dev.
- OCR/vision build-out before demo. Close the OCR epic as is: keep local Tesseract/RapidOCR as the offline fallback, and only pre-OCR known scanned files of the real zip during preprocessing.
- New research-agent reports (J/K/L). Their external numbers are unverified, and K/J push a vision build that your own data doesn't justify for demo day.

### Merge / ship decisions
- **Ship:** frozen 1421c7c, plus the credits/failover crash fix (action 1), plus the spoken-form fixes (action 3) only if they are covered by the existing release gates.
- **Merge into exp/wholedoc-lane (fine, harmless, no ship):** h338 harness, h339 routing v2 default OFF, h340 scorer. They are useful research infrastructure. None of them ships.
- **Do not ship:** wholedoc lane, routing v2 ON, Haiku answerer, page images, the compound improvements from 332/333. The 332/333 changes are the most tempting because compound is a known demo weakness, but their evidence is contaminated. If you want them, gate them on the action-2 rehearsal with fresh combo questions, not on the 6/8.

## 4. Verification index
- Frozen build provider: `git show 1421c7c:pipeline/src/voice_pipeline/{agent,ask_documents,doc_answer}.py`, `git grep` for 402/quota/failover. [V]
- Gemini dev scores: `out/mmlongdoc/score-dev-gemini-low-full109.{md,json}` (WAR, unanswerable answered 4, clean numbers). [V]
- Haiku versus Gemini paired test recomputed: `out/mmlongdoc/score-dev-haiku-or-med.json`. [V]
- Oracle vision: `out/mmlongdoc/score-dev-vorc-{text,hybrid}.json` (row-level table). [V]
- Taxonomy counts: `~/AI-231-ME4-h337/docs/research/ERROR-TAXONOMY-337.md` §2, §6. [V]
- Routing: `~/AI-231-ME4-h339/docs/tickets/339-lexical-routing-v2.md`, `~/AI-231-ME4-h339/docs/MMLONGDOC-BENCH.md` (v2 section), `eval/routing/unsealed100.jsonl` (classes 40/30/15/15, all PDF, 34 files). [V]
- Sealed reuse: `out/routing/` file list; `docs/MMLONGDOC-BENCH.md` lines 672-770 (331 -> 332 -> 333 chain; rep-024 = dc-012). [V]
- 509-file Pi ingest not run: manifest limit 6, with no later record found in docs. [V for "absent in docs"]
- Wholedoc never timed on the Pi: no wholedoc mention in `docs/ME4-PI*.md`. [V for "absent in docs"]
- Spend, the Pi RAM assumption, and the professor's question style: [A].
