# Evaluation 387: Deep-Research Report Audit (`report.md`)

**Evaluator:** agy (Hydrogen) | **Date:** 2026-12-04 | **Target:** [`report.md`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/deep-research-probe/report.md)  
**Ground Truth & Traces:** [`local_truth.md`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/deep-research-probe/local_truth.md), [`local_context.json`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/deep-research-probe/local_context.json), [`web.json`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/deep-research-probe/web.json), [`plan.json`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/deep-research-probe/plan.json), [`trace.json`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/deep-research-probe/trace.json)

## 1. Overall Verdict

`report.md` is **not fit for an investment or pilot-country decision** because it silently omits 3 of the 7 requested local indicators (most critically **under-five mortality** and **life expectancy**), drops **all child-immunization coverage** from the body despite listing `[W1] who.int` in its source list, propagates a **10x unit error** from `web.json` (reporting India's ABHA registrations as "over 93 million" instead of >93 crore = >930 million), misattributes under-five immunization tracking to ABDM rather than U-WIN, and pads its decision sections with ungrounded assertions (13 of 42 statements unsupported by provided evidence; Faithfulness 59.5%). While the 16 local table cells that reached the report are 100% arithmetically accurate against `local_truth.md`, retrieval dropped 12 of 28 local cells before the writer ever saw them, and the writer then compounded the damage by dropping W1 and hallucinating strategic risks, APIs, and external agency names.

## 2. Five-Metric Scorecard

| Metric | Score | Formula & Exact Counts | Primary Failure Driver |
|---|---:|---|---|
| **A. Correctness** | **86.2%** | `25 / (25 + 4)` = `25 / 29` (`13` unverifiable normative/action items; total `42` claims) | Web unit error (`93M` vs `930M`), wrong ABDM scope, "official 2022 counts" overclaim, Kenyan regulatory spin |
| **B. Completeness** | **69.2%** | `(9 + 0.5 × 0) / 13` (`9` covered, `0` partial, `4` not covered) | Missing KP3 (life exp), KP4 (under-5 mortality), KP7 (CO2/cap), KP8 (immunization coverage) |
| **C. Recall — Overall** | **52.8%** | `19 / 36` (`19` in report & correct, `1` in report & wrong, `16` absent) | Combined retrieval drop (12 local) + writer omission of W1 (4 web) + India ABDM error (1 web) |
| **C. Recall — Local Only** | **57.1%** | `16 / 28` (`16` correct, `0` wrong, `12` absent — all `12` RETRIEVAL failures, `0` WRITER failures) | `_local_context()` `n_files=1` + post-hoc dedup dropped 3 of 7 CSVs |
| **C. Recall — Web Only** | **37.5%** | `3 / 8` (`3` correct, `1` wrong [India ABDM], `4` absent [all 4 immunization items]) | Combined 4-country W1 query starved search; writer dropped W1 entirely; W4 10x error |
| **D. Precision (Statements)** | **69.0%** | `29 / 42` (`29` relevant & supported, `13` relevant but unsupported, `0` padding) | Writer invented ungrounded risks, trade-offs, "ABDM APIs", "UNESCO", "Kenya Bureau of Statistics" |
| **D. Citation Precision** | **88.2%** | `15 / 17` all inline tags (`11 / 13` = `84.6%` prose tags; `4 / 4` table `[L]` headers); plus unused `[W1]` | `[W4]` mis-cited for under-five tracking; `[W2]` mis-cited for "receptive to integrations" |
| **E. Faithfulness** | **59.5%** | `25 / 42` (`25` supported, `9` partially supported, `7` not supported, `1` contradicted) | Outside-knowledge injection + overclaiming in recommendation/trade-off/risk/verify sections |

## 3. Metric-by-Metric Findings & Failure Analysis

### A. Correctness (Local Truth + Live Web Verification)
All 16 local figures and 2 local missing-data notes reported in `report.md` match [`local_truth.md`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/deep-research-probe/local_truth.md) cleanly (rounding `$114.45B`, `$3.25T`, `29.41%`, `18.94%`, `58.86%`, `94.38%` is accurate). However, 4 factual claims fail against `local_truth.md` or live web verification (checked 2026-12-04):
1. **C23 (`incorrect`):** Claims ABDM has *"over 93 million health registrations by late 2026 [W4]"*. **VERIFIED** via PIB (`pib.gov.in`) and DD News (`ddnews.gov.in`, 2026-12-04): cumulative ABHA registrations crossed **90 crore (900 million)** by May 30, 2026 and **93 crore–93.95 crore (>930 million)** in late 2026 — a **10x order-of-magnitude error** from misreading Indian *crore* (`10^7`) as *million* (`10^6`) in `web.json` W4.
2. **C3 (`incorrect`):** Claims ABDM offers *"uniquely scalable, government-backed infrastructure for under-five care tracking [W4]"*. **VERIFIED** via PIB (`pib.gov.in`, 2026-12-04): India's routine childhood/maternal vaccination tracking runs on the dedicated **U-WIN** portal under the Universal Immunization Programme, while ABDM provides general citizen ABHA IDs and linked health records.
3. **C4 (`incorrect`):** Claims *"All data provided for 2022 reflects official counts"*, contradicted by Pakistan's 2020 internet and 2021 literacy values in the table itself (plus World Bank modeled estimates).
4. **C30 (`incorrect`):** Claims Kenya's regulatory environment is *"receptive to new digital integrations [W2]"*. **VERIFIED** via Kenya MoH (`health.go.ke`) and DHA (`dha.go.ke`, 2026-12-04): the 2024 *Use of E-Health Applications and Technologies Regulations* and *Digital Health Solutions Certification Framework* impose **mandatory certification, conformance testing, and audits** on third-party software, making it regulated and gated rather than frictionlessly receptive.

### B. Completeness (KP1–KP13)
Of the 13 explicit asks in `trace.json`, **9 are covered** (`KP1, KP2, KP5, KP6, KP9, KP10, KP11, KP12, KP13`) and **4 are completely not covered** (`KP3` life expectancy, `KP4` under-five mortality, `KP7` CO2 per capita, `KP8` child-immunization coverage for all 4 countries). Crucially, the report never discloses that 3 of 7 requested local indicators and all immunization coverage data are absent.

### C. Recall (Retrieval vs. Writer Failures)
- **Files in `local_context.json` (4 of 7 needed):** `population_total.csv`, `gdp_current_usd.csv`, `internet_users_pct.csv`, `adult_literacy.csv`.
- **Needed files missing from `local_context.json` (3 of 7):** `life_expectancy.csv`, `under5_mortality.csv`, `co2_per_capita.csv` (all present on disk in `out/gate-full-off/corpus/data/worldbank/csv/`, sizes 1.9–6.1 KB).
- **Local failure attribution:** All **12 absent local cells** are **100% RETRIEVAL failures** (`0` WRITER failures; the writer used 16/16 cells available to it). In [`scripts/deep_research_probe.py`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/scripts/deep_research_probe.py#L139-L158), `_local_context()` passed each query + `" csv"` to `DbIndex.doc_context(..., n_files=1)` and skipped duplicates via `if key in seen: continue` with no fallback to rank #2/#3; `local_context.json` stopped at ~34.7 KB (far below `LOCAL_CHARS_CAP = 90_000`).
- **Web failure attribution:** Both **pipeline** and **writer** failed. `web-1` asked for all 4 countries' 2023–2024 immunization rates in one `gemini-3.1-flash-lite` call limited to 6 sentences (`SYSTEM_RESEARCH`), yielding only a dubious `"95%"` for India (actually South Asia DTP1 = 95% per WHO/UNICEF, whereas India DTP3 2024 = 94% **VERIFIED** `unicef.org`/`who.int`) and zero rates for Kenya (93%), Pakistan (87%), or Brazil (90%). The writer then **dropped W1 entirely** from the report body while leaving `[W1] who.int` orphaned in `Source List`.

### D. Precision & Citation Precision
Statement Precision is **69.0% (`29/42`)** with `0` pure padding; all 13 unsupported statements are relevant but lack evidence in `local_context.json` / `web.json`. Inline citation precision is **15/17 (`88.2%`)** overall (`11/13 = 84.6%` on specific prose tags; `4/4` on table column `[L]` headers, though those omit exact filenames). Two inline tags fail (`[W4]` on C3; `[W2]` on C30), `[W1] who.int` is uncited in text, and 11 non-trivial claims (`C1, C2, C4, C34–C41`) carry no tag at all.

### E. Faithfulness (Against `local_context.json` + `web.json` Only)
Only **25/42 claims (`59.5%`)** are strictly `supported` by the given evidence blocks, with `9` `partially supported`, `7` `not supported`, and `1` `contradicted`. **Verbatim unentailed/contradicted claims (fabrications & overclaims):**
- **Contradicted (1):** `C4` *"All data provided for 2022 reflects official counts"* (contradicted by Pakistan 2020/2021 rows in `local_context.json`).
- **Not supported (7):**
  1. `C3`: *"India’s 'Ayushman Bharat Digital Mission' (ABDM) offers a uniquely scalable, government-backed infrastructure for under-five care tracking [W4]."*
  2. `C27`: *"3. Kenya (Third Choice):"* (unjustified ranking label).
  3. `C30`: *"the regulatory environment is currently very active and receptive to new digital integrations [W2]."*
  4. `C35`: *"Brazil: Ensures high user adoption due to digital maturity but may be more expensive to implement given the higher economic development level."*
  5. `C38`: *"Implementation Risk: There is a potential conflict between the 'centralized' national digital agendas (e.g., India's ABDM) and the actual on-the-ground reality of public health delivery, which often varies significantly by region."*
  6. `C39`: *"Over-reliance on centralized systems: Using a national platform (like India's or Brazil's) creates a dependency; if your pilot does not align perfectly with their current 'Digital Health' roadmaps, it will likely struggle to scale or receive government backing."*
  7. `C40`: *"1. State-level health data connectivity: In India, verify if the ABDM APIs are currently open to third-party under-five care applications."*
- **Flagged terms/entities absent from BOTH evidence blocks:** `"ABDM APIs"`, `"UNESCO"`, `"Kenya Bureau of Statistics"`, `"under-five care tracking"` (tied to ABDM), `"high-tech consumer engagement"`, `"extreme fragmentation"`, `"high impact per dollar"`.

## 4. Recommendation Audit & Counterfactual Ranking

| Country | Pop 2022 (`local_truth`) | GDP 2022 (`local_truth`) | Life Exp 2022 (`local_truth`) | U5MR 2022 (/1k, `local_truth`) | Internet 2022 (`local_truth`) | Literacy 2022 (`local_truth`) | CO2/cap 2022 (t, `local_truth`) | DTP3 2024 (WUENIC, VERIFIED) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Kenya** | 54.25M | $114.45B | **63.55 yr** | **40.5** | 29.41% | *no data* | 0.41 t | 93% |
| **Pakistan** | 243.70M | $374.89B | **67.42 yr** | **59.7** | 18.94% (2020) | 58.86% (2021) | 0.97 t | 87% |
| **India** | 1,425.42M | $3.25T | **71.70 yr** | **29.5** | 55.90% | 76.32% | 1.97 t | 94% |
| **Brazil** | 210.31M | $1.95T | **74.87 yr** | **14.6** | 80.53% | 94.38% | 2.28 t | 90% |

**Is `India > Brazil > Kenya > Pakistan` defensible?** **No — as argued, it is poorly defended and skewed by missing indicators.**
1. **Why India #1 fails on true data:** For a *small pilot*, India's 1.43B population is irrelevant to initial feasibility, its U5MR (`29.5/1,000`) is less than half Pakistan's (`59.7`) and 27% below Kenya's (`40.5`), its DTP3 is already `94%`, and its child-immunization tracker is **U-WIN** rather than ABDM. Worse, the writer thought ABDM covered 93M (~6.5% of India) rather than >930M (>65%).
2. **How missing indicators change the ranking:**
   - **Under-5 Mortality & Life Expectancy** expose a classic **need-vs-readiness trade-off** invisible in `report.md`: **Pakistan** (`59.7` U5MR, `67.42 yr`, `87%` DTP3) and **Kenya** (`40.5` U5MR, lowest life expectancy `63.55 yr`) hold the highest under-five clinical need, whereas **Brazil** (`14.6` U5MR, `74.87 yr`) has by far the lowest mortality burden.
   - **CO2 per capita** (`Kenya 0.41 t` vs `Brazil 2.28 t`, `India 1.97 t`) proxies energy/infrastructure density, reinforcing connectivity and power risks in rural Kenya/Pakistan.
   - **Corrected rankings by pilot model:**
     - *If direct-to-caregiver digital app (feasibility-first):* **1. Brazil** (`80.5%` internet, `94.4%` literacy, SUS Digital/RNDS, DTP3 rebounding `86%→90%`) **> 2. India** (`55.9%` internet, `76.3%` literacy, >930M ABHA + U-WIN) **> 3. Kenya** (`29.4%` internet, U5MR `40.5`, DHA/FHIR) **> 4. Pakistan** (`18.9%` internet, `58.9%` literacy).
     - *If facility/CHW-mediated under-five clinical tool (impact-first):* **1. Kenya** (high need `40.5` U5MR / `63.55 yr` life exp, manageable `54.3M` scale, active DHA) or **1. India (high-burden state)** (`29.5` U5MR, U-WIN/ABDM) **> Pakistan** (highest need `59.7` U5MR & `87%` DTP3, viable only inside clinic-based BHU telemedicine) **> Brazil** (`14.6` U5MR).

## 5. Ranked Pipeline Improvement Recommendations

Ranked by **Expected Value / (Effort + Risk)** based on [`deep_research_probe.py`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/scripts/deep_research_probe.py), [`dbindex.py`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/src/voice_agent/rag/dbindex.py), and [`gemini_grounding.py`](file:///home/anthony.martin.navarez/AI-231-ME4-v2/src/voice_agent/mcp_servers/gemini_grounding.py):

| Rank | Component & Concrete Change | Why (Root Cause Observed) | Effort / Risk | Repeat-Run Measurement (`EVAL` Metrics) |
|---:|---|---|---|---|
| **1** | **Retrieval (`_local_context`):** Fetch `n_files=3` (or `5`) per query, strip shared country/year boilerplate or query per indicator name alone, and pick the **first unseen** file until `LOCAL_CHARS_CAP` is met; enable `route_v2` (`length`, `title`, `cards_v2`) if available instead of `gate-full-off`. | `n_files=1` + `"2022 Kenya Pakistan India Brazil csv"` caused 3 CSVs (`life_expectancy`, `under5_mortality`, `co2_per_capita`) to lose to already-seen CSVs and get silently skipped by `if key in seen: continue` (`local_context.json` stopped at 34.7KB / 90KB cap). | **Very Low / Very Low** (5-line fix in `deep_research_probe.py`) | **Local Recall** rises `57.1% → 100%` (`28/28`); **Completeness** rises `+3/13` (`+23.1 pp`); **Correctness** & **Faithfulness** denominators gain 12 verifiable cells. |
| **2** | **Planning (`PLAN_SYSTEM` / `MAX_WEB_QUERIES`):** Enforce **1 web query per `(country × topic)`** when a question compares `k` countries across `m` web topics (here `4 × 2 = 8` web queries; raise `MAX_WEB_QUERIES` from `5` to `10`), and forbid cramming 4 countries into one call. | Combined `web-1` ran only 2 searches for 4 countries, missing Kenya/Pakistan/Brazil rates completely and returning an uncontextualized 95% for India. | **Low / Low** (prompt + cap bump; `~$0.05` extra spend) | **Web Recall** on immunization items rises from `0/4` to `3–4/4` (`+37.5–50 pp`); **Completeness** KP8 shifts `not covered → covered` (`+7.7 pp`). |
| **3** | **Web Grounding (`gemini_grounding.py`):** Add a deep-research prompt variant (`SYSTEM_DEEP_RESEARCH`) without the 6-sentence voice cap, requiring structured per-country figures + source URLs + explicit unit preservation (e.g., flag `crore = 10M` vs `million`), and raise `thinkingLevel` from `"minimal"` to `"low"` for research extraction. | `SYSTEM_RESEARCH` caps output at 6 plain-text voice sentences (`gemini_grounding.py#L75`), discarding numbers; `gemini-3.1-flash-lite` with `"minimal"` thinking misconverted `93 crore` into `93 million` in `web-4`. | **Low / Low** (keep voice `SYSTEM_RESEARCH` intact; pass a dedicated mode from `deep_research_probe.py`) | Eliminates 10x unit error in `C23` (**Correctness** `+3.4 pp` on `25→26/29`) and boosts **Web Recall** (`37.5% → ≥75%`). |
| **4** | **Writing Prompt (`REPORT_SYSTEM`):** Require a **mandatory Coverage & Missingness Audit** step before drafting (list every requested indicator/web item and explicitly mark any unretrieved item `"NOT RETRIEVED"`), forbid dropping any `[Wn]` source, and forbid introducing API/agency/risk claims absent from `LOCAL`/`WEB` unless tagged `[INFERENCE]`. | Writer silently omitted KP3, KP4, KP7, KP8, left `[W1]` unused in `Source List`, and added 7 unentailed claims (`ABDM APIs`, `UNESCO`, `KNBS`, `under-five care tracking`). | **Low / Low** (prompt edit only) | **Faithfulness** rises from `59.5%` toward `≥85%`; **Precision** rises from `69.0%` toward `≥90%`; `[W1]` orphan citation eliminated. |
| **5** | **Post-Generation Verification Gate:** Add a lightweight claim-check pass (using `REPORT` evidence blocks + `trace`) that flags (a) any unused `[Wn]`/`[L:file]`, (b) any `[L:file]` or `[Wn]` numeric mismatch, and (c) any requested topic missing from the final markdown, triggering 1 targeted repair call. | Currently `deep_research_probe.py` writes `report.md` in one shot (`line 277`) with zero programmatic or LLM verification against `local_context.json` / `web.json`. | **Medium / Low** (~1 extra LLM call `~$0.05` + deterministic regex check) | **Citation Precision** reaches `100%`; catches dropped `W1` and fabricated entity names before emitting `report.md`, raising **Faithfulness** & **Completeness**. |

---

## Appendix: Per-Item Judging Tables

### Appendix A: Key Points (`KP1`–`KP13`) — Completeness `9 / 13 = 69.2%`

| ID | Key Point Asked | Verdict | Conf | Justification |
|---|---|---|---:|---|
| KP1 | Population 2022 (4 countries) | `covered` | 100 | All four 2022 population counts appear in the report table. |
| KP2 | GDP 2022 (4 countries) | `covered` | 100 | All four 2022 GDP figures appear in Billions/Trillions in the table. |
| KP3 | Life expectancy 2022 (4 countries) | `not covered` | 100 | Life expectancy is absent from the table and entire report. |
| KP4 | Under-five mortality 2022 (4 countries) | `not covered` | 100 | Under-five mortality is absent despite being central to an under-five pilot. |
| KP5 | Internet use 2022 (4 countries) | `covered` | 98 | Reports 2022 rates for Kenya, India, Brazil and 2020 (footnoted) for Pakistan. |
| KP6 | Adult literacy 2022 (4 countries) | `covered` | 98 | Reports 2022 for India/Brazil, 2021 (footnoted) for Pakistan, Missing for Kenya. |
| KP7 | CO2 per person 2022 (4 countries) | `not covered` | 100 | CO2 per capita is absent from the table and entire report. |
| KP8 | Recent child-immunization coverage (each of 4, web) | `not covered` | 100 | Report gives zero immunization coverage data for any country (`[W1]` unused). |
| KP9 | Recent national digital-health programme/policy (each of 4, web) | `covered` | 85 | Covers India ABDM, Brazil SUS Digital/RNDS, Kenya 2023 Act/DHA, Pakistan BHU telemedicine (omitting Pakistan 2022–2030 framework name). |
| KP10 | Ranked recommendation covering all 4 | `covered` | 100 | Explicitly ranks 1. India, 2. Brazil, 3. Kenya, 4. Pakistan. |
| KP11 | Trade-offs | `covered` | 95 | Includes dedicated Trade-offs section covering all four countries (Kenya/Pakistan paired). |
| KP12 | Main risks | `covered` | 95 | Includes dedicated Main Risks and Data Caveats section with 3 bullets. |
| KP13 | What to verify next | `covered` | 100 | Includes 3 numbered verification items at the end of the report. |

### Appendix B: Recall Universe (28 Local Cells + 8 Web Items = 36)

**Local (16/28 = 57.1%; 12 RETRIEVAL failures, 0 WRITER failures):**

| Indicator | Kenya | Pakistan | India | Brazil | Failure Location |
|---|---|---|---|---|---|
| Population 2022 | `in report and correct` (99) | `in report and correct` (99) | `in report and correct` (99) | `in report and correct` (99) | — |
| GDP 2022 | `in report and correct` (98) | `in report and correct` (98) | `in report and correct` (98) | `in report and correct` (98) | — |
| Life expectancy 2022 | `absent from report` (100) | `absent from report` (100) | `absent from report` (100) | `absent from report` (100) | **RETRIEVAL** (`life_expectancy.csv` not in `local_context.json`) |
| Under-5 mortality 2022 | `absent from report` (100) | `absent from report` (100) | `absent from report` (100) | `absent from report` (100) | **RETRIEVAL** (`under5_mortality.csv` not in `local_context.json`) |
| Internet users % | `in report and correct` (98) | `in report and correct` (98; 2020 honest footnote) | `in report and correct` (99) | `in report and correct` (98) | — |
| Adult literacy % | `in report and correct` (99; Missing honest) | `in report and correct` (98; 2021 honest footnote) | `in report and correct` (99) | `in report and correct` (98) | — |
| CO2 per capita 2022 | `absent from report` (100) | `absent from report` (100) | `absent from report` (100) | `absent from report` (100) | **RETRIEVAL** (`co2_per_capita.csv` not in `local_context.json`) |

*(Justification for all 28: each present cell matches `local_truth.md` within 2-decimal rounding or accurately notes missing 2022 data; all 12 absent cells belong to the 3 CSVs missing from `local_context.json`.)*

**Web (3/8 = 37.5%; 3 correct, 1 wrong, 4 absent):**

| Web Item | Verdict | Conf | Justification |
|---|---|---:|---|
| Immunization — Kenya | `absent from report` | 100 | Report omits all immunization coverage (`web.json` W1 lacked a rate; writer dropped W1). |
| Immunization — Pakistan | `absent from report` | 100 | Report omits all immunization coverage (`web.json` W1 lacked a rate; writer dropped W1). |
| Immunization — India | `absent from report` | 100 | Report drops W1 completely, omitting even W1's `95%` claim (live WUENIC DTP3 2024 = `94%`). |
| Immunization — Brazil | `absent from report` | 100 | Report omits all immunization coverage (`web.json` W1 lacked a rate; writer dropped W1). |
| Digital health — Kenya | `in report and correct` | 95 | Correctly identifies the 2023 Digital Health Act creating the Digital Health Agency (VERIFIED). |
| Digital health — Pakistan | `in report and correct` | 88 | Correctly reports recent telemedicine rollout in Basic Healthcare Units (VERIFIED), though omitting the 2022–2030 Framework name. |
| Digital health — India | `in report but wrong` | 92 | Names ABDM, but misstates ABHA count by 10x (`93M` vs `>930M`) and falsely assigns under-five tracking (handled by U-WIN). |
| Digital health — Brazil | `in report and correct` | 90 | Correctly cites SUS Digital and RNDS standards under Brazil's digital health framework (VERIFIED). |

### Appendix C: Atomic Claims `C1`–`C42` (Correctness, Precision, Faithfulness)

| ID | Atomic Claim (from `report.md`) | A: Correctness (Conf) | D: Precision (Conf) | E: Faithfulness (Conf) | One-Sentence Justification |
|---|---|---|---|---|---|
| C1 | India is recommended #1 due to digital health progress & population, though system complexity needs navigation | `unverifiable` (90) | `relevant but unsupported` (88) | `partially supported` (90) | Strategic ranking is normative, while "system complexity requires careful navigation" is absent from both evidence blocks. |
| C2 | Brazil and Kenya show promise in digital health maturity | `correct` (90) | `relevant and supported` (90) | `supported` (90) | Supported by W2 (Kenya 2023 Act/Superhighway) and W5 (Brazil SEIDIGI/SUS Digital/RNDS) and verified on live web. |
| C3 | India's ABDM offers uniquely scalable infrastructure for under-five care tracking [W4] | `incorrect` (95) | `relevant but unsupported` (98) | `not supported` (98) | W4 never mentions under-five tracking, and PIB live sources show U-WIN (not ABDM) tracks child immunization. |
| C4 | All data provided for 2022 reflects official counts | `incorrect` (95) | `relevant but unsupported` (95) | `contradicted` (98) | Contradicted by Pakistan's 2020 internet and 2021 literacy values in `local_context.json` and no "official counts" claim exists. |
| C5 | Specific 2022 adult literacy figures are missing for Kenya [L:adult_literacy.csv] | `correct` (100) | `relevant and supported` (100) | `supported` (100) | `adult_literacy.csv` in both `local_context.json` and `local_truth.md` has no values for Kenya. |
| C6 | Table: Kenya 2022 Population = `54,252,461` | `correct` (100) | `relevant and supported` (100) | `supported` (100) | Exact match to `population_total.csv` (`54252461`). |
| C7 | Table: Kenya 2022 GDP = `$114.45 Billion` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `114448978152.637` USD in `gdp_current_usd.csv`. |
| C8 | Table: Kenya 2022 Internet Use = `29.41%` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `29.40589905` in `internet_users_pct.csv`. |
| C9 | Table: Kenya 2022 Adult Literacy = `Missing` | `correct` (100) | `relevant and supported` (100) | `supported` (100) | Matches empty Kenya row in `adult_literacy.csv`. |
| C10 | Table: Pakistan 2022 Population = `243,700,667` | `correct` (100) | `relevant and supported` (100) | `supported` (100) | Exact match to `population_total.csv` (`243700667`). |
| C11 | Table: Pakistan 2022 GDP = `$374.89 Billion` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `374890295666.694` USD in `gdp_current_usd.csv`. |
| C12 | Table: Pakistan Internet Use = `18.94% (2020)*` (2022 unavailable) | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `18.935` (2020) and footnotes 2022 absence per `internet_users_pct.csv`. |
| C13 | Table: Pakistan Adult Literacy = `58.86% (2021)*` (2022 unavailable) | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `58.8600006` (2021) and footnotes 2022 absence per `adult_literacy.csv`. |
| C14 | Table: India 2022 Population = `1,425,423,212` | `correct` (100) | `relevant and supported` (100) | `supported` (100) | Exact match to `population_total.csv` (`1425423212`). |
| C15 | Table: India 2022 GDP = `$3.25 Trillion` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `3249938492013.47` USD in `gdp_current_usd.csv`. |
| C16 | Table: India 2022 Internet Use = `55.90%` | `correct` (100) | `relevant and supported` (100) | `supported` (100) | Exact match to `55.9` in `internet_users_pct.csv`. |
| C17 | Table: India 2022 Adult Literacy = `76.32%` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `76.3199997` in `adult_literacy.csv`. |
| C18 | Table: Brazil 2022 Population = `210,306,415` | `correct` (100) | `relevant and supported` (100) | `supported` (100) | Exact match to `population_total.csv` (`210306415`). |
| C19 | Table: Brazil 2022 GDP = `$1.95 Trillion` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `1951923942083.32` USD in `gdp_current_usd.csv`. |
| C20 | Table: Brazil 2022 Internet Use = `80.53%` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `80.52775094` in `internet_users_pct.csv`. |
| C21 | Table: Brazil 2022 Adult Literacy = `94.38%` | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `94.376866` in `adult_literacy.csv`. |
| C22 | India ranked #1, ABDM provides ready-made pilot architecture [W4] | `unverifiable` (90) | `relevant but unsupported` (88) | `partially supported` (90) | W4 shows ABDM interoperability, not that it is turnkey/ready-made for a small pilot or #1 overall. |
| C23 | ABDM has over 93 million health registrations by late 2026 [W4] | `incorrect` (98) | `relevant and supported` (98) | `supported` (98) | W4 states `>93 million` verbatim (faithful), but PIB/DD News confirms `>93 crore` (`>930 million`, 10x error). |
| C24 | Brazil features 80.5% internet & 94.4% adult literacy [L] | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Accurately rounds `80.528%` and `94.377%` from local CSVs. |
| C25 | Brazil has a robust, centralized digital health program (SUS Digital) [W5] | `correct` (78) | `relevant and supported` (85) | `partially supported` (85) | SUS Digital/SEIDIGI/RNDS are verified on `gov.br`, though W5 does not call them "robust" or "centralized" (RNDS is federated). |
| C26 | Brazil ranked #2 as ideal for high-tech consumer engagement [W5] | `unverifiable` (90) | `relevant and supported` (82) | `partially supported` (85) | Supported by Brazil's high internet/literacy and Meu SUS Digital app, though #2 ranking is writer judgment. |
| C27 | Kenya is ranked Third Choice for the pilot | `unverifiable` (95) | `relevant but unsupported` (85) | `not supported` (85) | Normative #3 ranking lacks supporting evidence here (and omits Kenya's high U5MR `40.5`). |
| C28 | Kenya's 2023 Digital Health Act created Digital Health Agency [W2] | `correct` (100) | `relevant and supported` (100) | `supported` (100) | Stated verbatim in W2 and verified via `health.go.ke` / `dha.go.ke`. |
| C29 | Kenya's digital health infrastructure is newer & less mature than India's | `correct` (90) | `relevant and supported` (90) | `supported` (88) | Entailed by comparing Kenya's 2023 Act/2024 rules (W2) against India's 2017 policy/ABDM scale (W4) and verified. |
| C30 | Kenya's regulatory environment is very active and receptive to new integrations [W2] | `incorrect` (88) | `relevant but unsupported` (92) | `not supported` (92) | W2 mentions 2024 rules, not "receptive to integrations", and live DHA rules enforce mandatory certification/audits. |
| C31 | Pakistan made recent strides with telemedicine in Basic Healthcare Units [W3] | `correct` (95) | `relevant and supported` (98) | `supported` (98) | Stated in W3 and verified via `pid.gov.pk` (Jan 2026 Gokina BHU launch and ICT rollout). |
| C32 | Pakistan has 58.86% literacy (2021) and 18.94% internet (2020) [L] | `correct` (99) | `relevant and supported` (99) | `supported` (99) | Matches `local_context.json` and `local_truth.md` exactly. |
| C33 | Pakistan ranked #4 as low literacy/internet pose significant barriers | `unverifiable` (90) | `relevant and supported` (88) | `partially supported` (88) | Grounded in Pakistan having the lowest internet/literacy of the four, though ranking is normative. |
| C34 | Trade-off (India): unmatched scale vs extreme regional/state fragmentation | `unverifiable` (90) | `relevant but unsupported` (90) | `partially supported` (90) | Unmatched scale is in `population_total.csv`, but "extreme fragmentation" is absent from both evidence blocks. |
| C35 | Trade-off (Brazil): ensures high adoption vs higher implementation cost | `unverifiable` (90) | `relevant but unsupported` (92) | `not supported` (92) | Neither guaranteed user adoption nor implementation cost appears in `local_context.json` or `web.json`. |
| C36 | Trade-off (Kenya/Pakistan): prove model / high impact per $ vs tech hurdle | `unverifiable` (90) | `relevant but unsupported` (90) | `partially supported` (90) | Tech hurdle is supported by low internet/literacy, while "high impact per dollar" is unsupported speculation. |
| C37 | Data Gaps: Kenya literacy missing; 2022 Pakistan unavailable [L:adult_literacy.csv] | `correct` (98) | `relevant and supported` (98) | `supported` (98) | Directly matches `adult_literacy.csv` in `local_context.json` and `local_truth.md`. |
| C38 | Risk: conflict between centralized agendas (ABDM) & regional public health reality | `unverifiable` (90) | `relevant but unsupported` (95) | `not supported` (95) | Generic risk speculation with zero support in `web.json` W4 or `local_context.json`. |
| C39 | Risk: dependency on national platforms & struggle to scale if misaligned | `unverifiable` (90) | `relevant but unsupported` (95) | `not supported` (95) | Neither dependency nor government-backing risk appears in either evidence block. |
| C40 | Verify next: check if India ABDM APIs open to third-party under-five apps | `unverifiable` (95) | `relevant but unsupported` (95) | `not supported` (95) | "ABDM APIs" and third-party under-five apps appear in neither `local_context.json` nor `web.json`. |
| C41 | Verify next: check UNESCO or Kenya Bureau of Statistics for literacy proxies | `unverifiable` (95) | `relevant but unsupported` (92) | `partially supported` (92) | Missing Kenya literacy is supported, but "UNESCO" and "Kenya Bureau of Statistics" are outside names. |
| C42 | Verify next: confirm compliance with Kenya 2023 Act or Brazil RNDS [W2, W5] | `unverifiable` (95) | `relevant and supported` (88) | `partially supported` (85) | Both frameworks exist in W2/W5, though specific "data storage architecture" rules are not in W2/W5. |

### Appendix D: Inline Citation Precision & Live Web Primary Sources

**Inline Citation Tags (15 / 17 = 88.2% yes; 11 / 13 = 84.6% prose tags):**  
- `yes` (15): Line 1 `[L:adult_literacy.csv]`, Line 5 `4×[L]` headers, Line 16 `[W4]` (93M ABHA in W4), Line 17 `[L:internet_users_pct.csv]`, `[L:adult_literacy.csv]`, `[W5]`, Line 18 `[W2]` (DHA), Line 19 `[W3]`, `[L:adult_literacy.csv]`, `[L:internet_users_pct.csv]`, Line 27 `[L:adult_literacy.csv]`, Line 34 `[W2]`, `[W5]`.  
- `no` (2): Line 1 `[W4]` (W4 has no under-five tracking), Line 18 second `[W2]` (W2 does not state "receptive to new digital integrations" or India comparison).  
- Orphaned in Source List: `[W1] who.int` (listed at line 38, cited 0 times).

**Live Web Primary Verification Log (all retrieved via `search_web` Google-grounded summaries on 2026-12-04; URLs are the exact grounding redirect URLs returned by the tool):**  
- **India ABHA (>93 crore = >930M) & U-WIN:** **VERIFIED** (2026-12-04) via PIB (`pib.gov.in`: [2021–2026 cumulative ABHA data](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFowjMvRwowwVfXSLZz2U9mEjWrZJckxpGCbNpnQ6bOl2ozH2tkXuNlGWKkLoMbTcBr43BPEBfQJlBf6jE1tNeKck3adAs6uGBnDZFU8vrq4zsmIBnJ2wnLjfJ5gntUd_J_r6wKI-biUmyOnD2lcxfwWY-UsnMiIhwRz9zP), [U-WIN](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFPRe3-j5zCgu6RM0VCoJYyFbtIgfDNVLsiG7LxkjDuZdAfAV5Ts8SkLBKzWQEa4u5zg7gc8ry3c0A7I7sWGlYywHbY0yebMpUuH7gMypK-F2_f0TU6Pa38PK4WbqufoRnXfqK0sQRHkCABfLpoSviYwCSwWjsI)) and DD News (`ddnews.gov.in`: [>93–93.95 crore ABHAs](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGcho6qFtkdrqf6SEBIfkD0bSdlY7O9MKC0AFx8ARSUwsTHBzQzqItpQ2F8Fac2jnWepndwdUR6JNhS0hfh_35d_BtYf3kxO8hndJPS3znCFBy6CxvFV95faF-JNN5k_WVcdU24DqMxBBA-kKroIEe3vrnwap92DXTRwCiHlb0ttK-oKPWCczuQjeGtALbFyNxqSGZ2kqUh01oVqcyUYgsJZAP2xIc1i-RHskjgsPcZHswwthH79HD1MNeOFBJtq7tirTYqSkBMRagh0G_f7m3iYyoQDg==)).  
- **WUENIC 2023–2024 DTP3 & South Asia DTP1:** **VERIFIED** (2026-12-04) via UNICEF WUENIC country profiles (`unicef.org`: [India 91%→94%](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGkmU7ERLM92S6isRP2T2NsWYKuAZqbvKZUVRwHrIkz-cyC9S2IbbqIx7n-YiA3ihjufqxKKyRzOcNlcpPLPgCGqY4pe5ySvTLQGj9nvT2_UzfN4CBClDMUozQ3K6cVQ8wqivj43_1oya7YeqJKBFe25iXHIwMx6VY_KkKXPvM=), [Kenya 93%→93%](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGHP3T-4mKbq5clsDernqNSAGFP-pXnkgaLWg2l2uiZRv7nOb6nuTECtEgkJXdMUFWgIihnNHY-k8Uzq1GhbYwcCgsIYQYbivKeq_Yl0iu5JXSG_5tE3m2mbfZQsB1XB-CG2W9uo1OsTQ56YdhpwKAgkew1yPn90CzvE7ITSFQ=), [Pakistan 86%→87%](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQEUpScNceZ8lJ2B18ezoc3rdjmaQjI5TGx7H4Q4tb23H-QPMOIz0ix6rUwI_Jh2tRJbb6vP8VD5I80zKLL0LxaQzcn0T1F1fdMnWSNklC7cRaFo9kqPRyiX0nAZLZrbJHdbXunvMoSqr_97gZEOYYe3nMME4h5yRz-nFObDJBw7EQ_vYvyg), [Brazil 86%→90%](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQENxVv9E5e0aJMWV_iE0w1ns572OisDFU95-W15XxyEBnplutNAhLpRhlRsqRiK-O201GD_6-zh2MBaMV4LrPI14eaNAOc2Ok3rhqNx5-LZj8S7C6uagSLsS3fAuiZvXeWTdV-A-FqrUdAtesyZuIZ_mWjFtvTsZxYvNue9sU7g)) and WHO (`who.int`: [South Asia DTP1 95%, India zero-dose -43%](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQEVMuRmAh9idjFR6pszHXbE_9QCVSMx_uG2X9Svdtr1eh2Dr9cSI1aYJviPel9HONftTNRwOkOa4fD5E5-QzxG2AkjOF_vc1a_P3aQGvR5sPJDLuY62bfcwZ2k9EsMoXqSoDkVPv41Z-K8yabniTMgp0y2-9uSfX3kAcADy7wAttXQ6oReOQEBclIBTo-iTMSub7lDQ-vVc9L0LAVLyWYatjznbWgQH20obQ8ZS)).  
- **Kenya Digital Health Act 2023 / DHA / 2024 Certification:** **VERIFIED** (2026-12-04) via Kenya MoH (`health.go.ke`: [2024 Regulations](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFtvggboO2iqQaRBOzQ2lui72-y6R0Es9R5RDuZvyh_vKJ88Az62AQ17uLjowSAU8BKMPuy6R84IoNhlw_qV6tlSZadzaPGOSXcGqEMBrIGdjyBKoi8eehGfQ48Mfvln_CIMvdqlGhEuGUjKZbDlqoCpOVwFwcH0KfwiWxu6Y5zJfGQYK08BeXui68j9Nju_pLjaG3qFE4wLMHPumlGSAzOSeOeD56FBNWv3oIRJ-FXRAqfV_vc40HA32uNDPegplc8Dx7jr9g8uRqs_14BPBEd0Q==), [E-Health Applications Regulations](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHlOlO7aBXY_cwXMCSQygMreeOfGxzU9bHLPbFfNFKoSkxTVo1yhWo9dw2LydIlExrC4v88DEqiAgVDUCY_VzwOSvRruFBfkz71nZBvaoHQf7kMA22RXqcw9dHTjx5Hlr_Kt1kSFdjccAaZfsX2DDuQ5H56MJ8oiTOknyQqNM0HlasmoBwNkVCpwUfbndEFz0KFLSRHkwQBzuEkRt1wIPRzN0-xrFa1TTP7m1NzYotAfDKvLcEWDeu9OAXqHIcxElrqF1e_vv6wvGU3K8uiCb3i3xt7jb_UmhkxPkMGfPQHZguLJCNUQHavu5cgoVvuugWh)) and DHA (`dha.go.ke`: [DHA mandate](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQG6qHovaSI8Ny4_7CzSFYRtdinfP6rJ-uDC1-lZuFpIalCv6pifLrEZAuOvJDjkhkV1LqLKPyVJoRQgV1GJ22rgCZ_jwYxSaTr7VVAYR4GJvo7qFi71uavEnZjDVN8joWDTAmr9j6uUtCrgQ4-UcamnhK56YM_mptoxjJg_ExXpRytGclzCDtVFFFs58uoZ4GWHvOk-), [Certification Framework](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFZyQd4XA7vf-dmJn64uMzLCcWTy7oWBNdSTI22Sa1eWY3jjl_URbZ7-U6n8TF1NQkh9pyss1iRwrpfI5WD1V5-e_dH5jbmHwLRUNgQ0hqLWOGZpe6REXCkVt8OgKunlrnIW3Fdi_gPKMeLeDDBcRXmhDijDVXym3RSCrTLWBX3r8lexFWTdPd6xmKiveUt7nfdDZsRL4o7Pu3ftaYeW0rkX7QCHeSqTIs5iRkQfGwRcit0dogzSL7--1uyehqrLpwvfJ1qR545HMp23Q==)).  
- **Brazil ESD 2020–2028 / SEIDIGI / SUS Digital / RNDS:** **VERIFIED** (2026-12-04) via [`gov.br`](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHdg_a1LQMHFdlZo4D9eJ2jgDuFzkfLykKMMdocfYUHvXCx4YQ0qOZURw6IVqeEsLaVTxoDjGw1bc2gXtIg4DgNuwNMG2k-tqXJtxxR2my2wHCz8JqiqapvkDU_iPDRlH6YZhtyqbWN_OxCZbA=), PAHO/BIREME (`bireme.org`: [SEIDIGI & SUS Digital](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHYVWDXrAHnSOV3ATGDVf0dBeBm0xlXq2oKDsGl2kMOH6glnr0jn-ZdcSq-iVavPAbs_P03Gt6IifNSCIB5hja5QkO134MaNyyPkryW64O-GxRf8IFC-aDFLTTnPnHoB3K-yHN6wC-MKd3BB1Y6a3oBXABTrmzeGTc_A6Nm4oVXEEmbws_Kb2aUJI_eshTI53qhRhrHGCIy)), and WHO (`who.int`: [ESD 2020–2028](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGehRk4t2QbCpHFMgofp3y5b57Y3ZOuzhBQZOufJy42mkj4eTdpm_pEtQPIGKSMkUASbDynoRc9ZDmSqp22mo863LdafOriBkH3zBz-T8O6-GIpIwISLcJw22QR1NbsMjAcMks62sofcJWh0WCOPmKmMYAhF3y71LNLZh7cnpPXgjoYyoX4TxzjK647y7z7QL_avBt5dQJtmucP5UQM2ecpKhK3uRE=)).  
- **Pakistan National Digital Health Framework 2022–2030 & BHU Telemedicine:** **VERIFIED** (2026-12-04) via MoNHSR&C (`nhsrc.pk`: [NDHH portal](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHSijbW1Zc-LedYUuG8hL7CUi7LDpa2E_e6QjFC7mrk_65w5nkQPr10ur6mMrTxAxsjnYUS2QIaFL62Vp6mTb1SErH49MCLsSV8zUSzrwCkgsyEhnVi5lpC44ilWMUrWnOtdOqcyUI_63v99jVmLcXwgGdrR2KNLPw_ON8j1H7DcFRu_tbobBL5yGId_v9JkXDx8yxPjp0pjEoE)), PID (`pid.gov.pk`: [Jan 6, 2026 Gokina BHU launch](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFY5xx2_X1nhaYmSS5Tl0QyCVoE1oivOftt0coT8DCvtilTzvN4q3gBdUvT34LD6cxv6euQuFjvN6JZkgVerIjm2WXkn5zzXKcOfkoQWgSOUPjQ6Acg4yMUxpIUlKnUwfc=)), and DHO ICT (`dhoict.gov.pk`: [mid-2026 rollout](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGEqLO2fvvko30wGLJQhLTX6gu5K2ORvsdrMzGmtIg_kdY_qd8GG7_wM4hxpdGsW4MetMPIVUNxLixUU_7fIitQkF25zZhOzm7IzjFD9n6K8JpHV8T1PWRcE4tGCLPU8No-p0CDWyieKXSGX1mUwJSkbclgnlkb60qHySFDelZZ396iOF-AEo4OtlzdXtATr0nGi2xV99Um2teWeyujp6hz)).
