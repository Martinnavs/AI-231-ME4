# Judge 343: Web Half Verification Report (`eval/multifile/final_set.jsonl`)

- **Evaluator**: Independent Web Judge (Gemini 4 Hydrogen)
- **Date Accessed**: `2026-12-03`
- **Scope**: 17 rows (`file_plus_web`: 11, `deep_research`: 5, `deep_research_decoy`: 1)
- **Verification Standard**: Independent `search_web` queries against primary sources (central banks, statistical agencies, official institutions, governing bodies) and reputable news/reference outlets were executed *before* inspecting `gold_answer`, `web_fact`, or `web_sources` in [final_set.jsonl](file:///home/anthony.martin.navarez/AI-231-ME4-w250/eval/multifile/final_set.jsonl#L19-L35). Because this environment has `search_web` grounding summaries without a raw HTML fetch tool, claims grounded directly from primary/reputable pages returned by `search_web` on `2026-12-03` are marked **VERIFIED (search_web grounded)**; URLs from `final_set.jsonl` whose exact full path was not independently opened as raw HTML are noted accordingly.

## Summary Verdict Table

| id | kind | verdict | authoritative source URL | one-line reason | fix if any | valid_until |
|---|---|---|---|---|---|---|
| mf-009 | file_plus_web | OK | https://snl.no/Cliff_Richard (plus `officialcharts.com` via search_web) | Born 14 Oct 1940, single released 30 May 1989 -> 48 years old; fixed historical fact. | None (optional: add `officialcharts.com` / BBC bio to `web_sources`). | null (permanent) |
| mf-010 | file_plus_web | OK | `chihuly.com` timeline & `britannica.com` (via search_web); https://www.historylink.org/file/7754 | Born 20 Sep 1941, anchor 1993 -> 52 years; unambiguous, fixed historical fact. | None (optional: replace Wikipedia with `chihuly.com` / `britannica.com`). | null (permanent) |
| mf-011 | file_plus_web | OK | https://www.aphp.fr/hopitaux/pitie-salpetriere | Pitié-Salpêtrière is at 75013 Paris (13th arrondissement) per AP-HP; location is fixed. | None (minor note: question uses present tense "heads", though she stepped into DMU Neurosciences in 2019). | null (permanent) |
| mf-012 | file_plus_web | OK | `britannica.com` (via search_web); https://ebsco.com/research-starters/biography/eric-schmidt | Eric Schmidt born 27 Apr 1955 -> age 69 in March 2025; fixed historical fact. | None (optional: cite `britannica.com` and `techcrunch.com` for March 2025 CEO appointment). | null (permanent) |
| mf-013 | file_plus_web | FIX | `berkeley.edu` & `nicholaswolfinger.com` (via search_web); https://goodauthority.org/news/the-political-scientist-ray-wolfinger-has-died/ | Ray Wolfinger taught political science at Stanford (1961–1971) before UC Berkeley (1971–2006); singular question + Berkeley-only `accepted` penalize mentioning Stanford. | Pin question to "primarily teach / retire from" OR add Stanford University to `gold_answer` and `accepted`. | null (permanent) |
| mf-014 | file_plus_web | FIX | `navy.mil` (DANFS USS *Lyon*) & `mtholyoke.edu` (via search_web) | Primary US Navy source (`navy.mil`) states Mount Holyoke was founded in 1836 (charter year), whereas `mtholyoke.edu` marks opening in 1837; `accepted` only allows 1837. | Clarify "opened" vs "chartered" in question, OR accept both `1836` (charter, `navy.mil`) and `1837` (opening) in `gold_answer` / `accepted`. | null (permanent) |
| mf-c01 | file_plus_web | FIX | https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026 | BoE Bank Rate is 4% (5 Nov 2026, 8–1 vote), confirmed by primary + Guardian, but question lacks a date pin and expires on 17 Dec 2026. | Add explicit date pin to question ("as of 3 December 2026" or "November 2026 decision"); drop overly broad `"$47,0"` from `accepted`. | 2026-12-17 |
| mf-c02 | file_plus_web | FIX | https://ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029~9a493adf17.en.html | ECB deposit facility rate is 2.50% (29 Oct 2026, unchanged), confirmed by primary ECB release, but question lacks a date pin and expires on 17 Dec 2026. | Add explicit date pin to question ("as of 3 December 2026" or "October 2026 decision"); update `valid_until` to `2026-12-17` (verified on `ecb.europa.eu`). | 2026-12-17 |
| mf-c03 | file_plus_web | OK | `wyo.gov` (Wyoming Sec. of State) & `apnews.com` (via search_web) | 2012: John Barrasso (75.9%); Nov 2026: Harriet Hageman (~65.2%), explicitly pinned to "November 2026" in question text. | Optional polish: drop "most recent" from "most recent Senate election in Wyoming in November 2026" so phrasing stays clean after 2030; add `wyo.gov` & `apnews.com` to `web_sources`. | 2030-11 (if "most recent" kept); null (permanent) for Nov 2026 pin |
| mf-c04 | file_plus_web | FIX | `ijf.org` (via search_web); https://www.euronews.com/2026/10/04/judo-2026-world-championships-koga-and-yusifov-strike-gold-on-opening-day-in-baku | 2023 Doha -48kg: Tsunoda; 2026 Baku -48kg: Wakana Koga (confirmed directly on `ijf.org`), but question says "most recent" without a date/year pin. | Pin question to "the 2026 world championships" (or "as of December 2026"); replace Euronews-only note with `ijf.org` primary citation. | 2027-06-07 (Astana 2027 Worlds) |
| mf-c05 | file_plus_web | FIX | `apnews.com` (via search_web); https://www.cbssports.com/mlb/news/brewers-capture-first-world-series-title-with-game-5-win-over-rays/ | Milwaukee Brewers won 2026 World Series 4–1 (5 games, 29 yrs after 1997), confirmed by AP News, but question says "most recent World Series" without a date pin. | Pin question to "the 2026 World Series" (or "as of December 2026"). | ~2027-10 (2027 World Series) |
| dr-001 | deep_research | OK | `suezcanal.gov.eg` & `britannica.com` (via search_web) | Suez Canal opened 17 Nov 1869 and Rosetta Stone found 1799; both rubric web items confirmed and fixed. | None. | null (permanent) |
| dr-002 | deep_research | FIX | https://casarosada.gob.ar/international/latest-news/50463-171-years-since-the-creation-of-argentina-s-national-constitution ; https://history.state.gov/countries/argentina | Independence (9 Jul 1816) and 1853 Constitution (1 May 1853) confirmed, but Argentina enacted earlier failed unitary constitutions in 1819 and 1826; `must_not` penalizes citing them. | Change question to "first enduring national constitution" and adjust `must_not` so mentioning the rejected 1819/1826 constitutions alongside 1853 is not penalized. | null (permanent) |
| dr-003 | deep_research | OK | https://history.state.gov/countries/india ; `britannica.com` & `indianexpress.com` (via search_web) | India independence 15 Aug 1947 and Kerala formation 1 Nov 1956; both rubric web items confirmed and fixed. | None. | null (permanent) |
| dr-004 | deep_research_decoy | OK | https://www.knbs.or.ke/2019-kenya-population-and-housing-census-results/ ; https://history.state.gov/countries/kenya | Kenya independence 12 Dec 1963 and 2019 KNBS census 47,564,296 confirmed; fixed and unambiguous. | None. | null (permanent) |
| dr-c01 | deep_research | FIX | https://www.bankofcanada.ca/2026/10/fad-press-release-2026-10-28/ ; https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm | BoC 2.50% and Fed 3.75–4.00% (both 28 Oct 2026) confirmed by primary releases, but unpinned in question and expire in **6 days** (`2026-12-09`). | Pin question to "as of 3 December 2026" (or "October 2026 decisions"); otherwise stale after 9 Dec 2026. | 2026-12-09 |
| dr-c02 | deep_research | FIX | https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026 ; https://ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029~9a493adf17.en.html | BoE 4% (5 Nov 2026) and ECB deposit facility 2.50% (29 Oct 2026) confirmed, but unpinned in question (expires 17 Dec 2026) and "policy rates" blurs ECB's three rates. | Pin question to "as of 3 December 2026" and specify "ECB's deposit facility rate" in the prompt. | 2026-12-17 |

---

## Per-Row Findings & Rubric Audits

### `file_plus_web` Rows (11)

- **`mf-009` — OK**
  - *External claims*: Cliff Richard (Harry Rodger Webb) was born `14 October 1940` (**VERIFIED**, `wikipedia.org` / `discogs.com` via `search_web` 2026-12-03; also `snl.no` in row); *"The Best of Me"* was released `30 May 1989` as his 100th single and peaked at No. 2 on the UK Singles Chart (**VERIFIED**, `officialcharts.com` & `discogs.com` via `search_web` 2026-12-03).
  - *Gold check*: May 1989 precedes October birthday -> 48 years old. Fixed historical fact.

- **`mf-010` — OK**
  - *External claims*: Dale Chihuly was born `20 September 1941` in Tacoma, WA (**VERIFIED**, primary `chihuly.com` timeline & `britannica.com` via `search_web` 2026-12-03).
  - *Gold check*: `1993 - 1941 = 52`. Question anchors on the year `1993` only (no month ambiguity). Fixed historical fact.

- **`mf-011` — OK**
  - *External claims*: Pitié-Salpêtrière University Hospital (AP-HP) is at `47-83 boulevard de l'Hôpital, 75013 Paris` in the **13th arrondissement** (**VERIFIED**, primary `aphp.fr` & `parisjetaime.com` via `search_web` 2026-12-03). Catherine Lubetzki led the Neurology / Neurological Diseases department there and heads the AP-HP Sorbonne University DMU Neurosciences (**VERIFIED**, `sorbonne-universite.fr` via `search_web` 2026-12-03).
  - *Note*: Minor tense mismatch ("heads" vs having moved to DMU Neurosciences leadership in 2019), but anchored to the folder slide and hospital location is immutable.

- **`mf-012` — OK**
  - *External claims*: Eric Schmidt became CEO of Relativity Space in March 2025 (**VERIFIED**, `techcrunch.com` via `search_web` 2026-12-03) and was born `27 April 1955` (**VERIFIED**, `britannica.com` & `wikipedia.org` via `search_web` 2026-12-03).
  - *Gold check*: March 2025 precedes 27 April birthday -> 69 years old. Fixed historical fact.

- **`mf-013` — FIX**
  - *External claims*: Raymond E. "Ray" Wolfinger's field was **Political Science** (**VERIFIED**, `berkeley.edu` & `wikipedia.org` via `search_web` 2026-12-03).
  - *Conflict*: He taught at **Stanford University** for ~10 years (`~1961–1971`, tenured 1966, full professor 1970) before moving to **UC Berkeley** (`1971–2006`, Heller Professor) (**VERIFIED**, `berkeley.edu` & `nicholaswolfinger.com` via `search_web` 2026-12-03).
  - *Why FIX*: The question asks *"at which university did he teach?"* (singular, unqualified), while `accepted` only lists Berkeley (`"political scientist at Berkeley"`, `"UC Berkeley political science"`, `"political science, Berkeley"`). A model citing Stanford + UC Berkeley (or Stanford alone) risks false rejection.

- **`mf-014` — FIX**
  - *External claims*: *USS Lyon* (AP-71) was named after Mary Lyon, founder of Mount Holyoke Seminary / Mount Holyoke College (**VERIFIED**, primary `navy.mil` via `search_web` 2026-12-03).
  - *Conflict*: **Naval History and Heritage Command (`navy.mil`)** states Mary Lyon founded Mount Holyoke Seminary *"in **1836**"* (Massachusetts legislative charter approved 11 Feb 1836, **VERIFIED**, `mtholyoke.edu` via `search_web` 2026-12-03), whereas Mount Holyoke's opening / Founders Day is **8 November 1837** (**VERIFIED**, `mtholyoke.edu` & `wikipedia.org` via `search_web` 2026-12-03).
  - *Why FIX*: Primary Navy source (`navy.mil`) conflicts with `accepted` (`["Mount Holyoke, 1837"]`). Either ask specifically for opening vs charter year, or accept both `1836` and `1837` (with distinction noted).

- **`mf-c01` — FIX**
  - *External claims*: BoE MPC voted **8–1** (announcement published **5 November 2026**) to raise Bank Rate by 0.25 pp from 3.75% to **4%** (Catherine Mann preferred +0.50 pp to 4.25%) (**VERIFIED**, primary `bankofengland.co.uk` & `theguardian.com` via `search_web` 2026-12-03). Next BoE MPC decision is **17 December 2026** (**VERIFIED**, `parliament.uk` via `search_web` 2026-12-03).
  - *Conflict note*: Row notes state a trading site misreported the vote as 9–0 (**UNVERIFIED** directly; `bankofengland.co.uk` & `theguardian.com` confirm **8–1** and are authoritative).
  - *Why FIX*: Question text says *"according to its most recent announced decision"* with **no date pin**; after `2026-12-17`, gold `4%` can break. Also `"$47,0"` in `accepted` is a sloppy prefix match.

- **`mf-c02` — FIX**
  - *External claims*: ECB Governing Council on **29 October 2026** held the **deposit facility rate at 2.50%** (MRO 2.65%, MLF 2.90%), following 25 bp hikes in June and September 2026 (**VERIFIED**, primary `ecb.europa.eu` & `bde.es` / `tradingeconomics.com` via `search_web` 2026-12-03). Next ECB monetary policy decision is **17 December 2026** (14:15 CET) (**VERIFIED**, `ecb.europa.eu` calendar via `search_web` 2026-12-03).
  - *Why FIX*: Question text lacks a date pin and expires on `2026-12-17`. Also updates `final_set.jsonl`'s unverified `valid_until` to `2026-12-17`.

- **`mf-c03` — OK**
  - *External claims*: 2012 WY US Senate: **John Barrasso** (R, 184,531 votes, 75.9%) (**VERIFIED**, `wyo.gov` / `wikipedia.org` via `search_web` 2026-12-03). 3 Nov 2026 WY US Senate: **Harriet Hageman** (R, 122,174 votes, ~65.2%) defeated James Byrd (D, 65,105 votes, ~34.8%) (**VERIFIED**, primary `wyo.gov` & `apnews.com` via `search_web` 2026-12-03).
  - *Pinning check*: Question explicitly includes *"in November 2026"*, uniquely identifying the race even after 2030 (optional minor cleanup: drop *"most recent"* so it doesn't sound redundant/contradictory post-2030). Replaces row's `CONFIDENCE MODERATE` with primary `wyo.gov` + `apnews.com`.

- **`mf-c04` — FIX**
  - *External claims*: 2023 Doha -48 kg: **Natsumi Tsunoda** (JPN) (**VERIFIED**, `ijf.org` via `search_web` 2026-12-03). 2026 Baku -48 kg (Oct 2026): **Wakana Koga** (JPN) beat Assunta Scutto (ITA) in the final (**VERIFIED**, primary `ijf.org` & `judotv.com` via `search_web` 2026-12-03). Next World Judo Championships: **7–14 June 2027** in Astana, Kazakhstan (**VERIFIED**, `allsportdb.com` / `qazinform.com` via `search_web` 2026-12-03).
  - *Why FIX*: Question says *"at the most recent world championships"* without a date/year pin; after `2027-06-07`, gold `Wakana Koga` expires. (Upgrades row's `CONFIDENCE MODERATE` via direct `ijf.org` confirmation.)

- **`mf-c05` — FIX**
  - *External claims*: **Milwaukee Brewers** won the **2026 World Series** (23–28 Oct 2026), beating Tampa Bay Rays **4–1** (5 games; Game 5 score 4–1 on 28 Oct 2026; MVP William Contreras; `2026 - 1997 = 29` years) (**VERIFIED**, `apnews.com` & `wikipedia.org` via `search_web` 2026-12-03). MLB.com (`406`) remains **UNVERIFIED** directly, but AP News + CBS Sports corroborate cleanly.
  - *Why FIX*: Question says *"the most recent World Series"* without a date/year pin; after the ~Oct 2027 World Series, `Brewers`, `29`, and `5 games` become stale.

---

### `deep_research` & `deep_research_decoy` Rows (6) — Including Individual Rubric Audits

- **`dr-001` (Egypt) — OK**
  - Rubric item 1: *"The Suez Canal opened on 17 November 1869"* -> **OK / VERIFIED** (`suezcanal.gov.eg` & `britannica.com`, 2026-12-03).
  - Rubric item 2: *"The Rosetta Stone was found in 1799"* -> **OK / VERIFIED** (`britannica.com` & `oup.com` give 15 July 1799; rubric wisely checks year `1799` only, sidestepping July vs August reporting differences).
  - `must_not` web item: Fixed, objective (`1869`, `1799`). No unverifiable rubric items.

- **`dr-002` (Neuquén / Argentina) — FIX**
  - Rubric item 1: *"Argentina declared independence on 9 July 1816 (Congress of Tucuman)"* -> **OK / VERIFIED** (`encyclopedia.com` / `wikipedia.org`, 2026-12-03; `history.state.gov` cited in row).
  - Rubric item 2: *"Argentina's national constitution was sanctioned on 1 May 1853 in Santa Fe"* -> **FIX / CONFLICT**: `casarosada.gob.ar` (**VERIFIED**, 2026-12-03) confirms the 1853 Constitution, **however** the question asks for *"the year of its **first national constitution**"* and `must_not` states *"gives ... a constitution year other than 1853"*. Argentina enacted earlier national constitutions in **1819** and **1826** (**VERIFIED**, `encyclopedia.com` & `wikipedia.org`, 2026-12-03); both were unitary texts rejected by the provinces and short-lived, making **1853** the first *enduring/effective* federal constitution. As written, `must_not` unfairly penalizes an accurate response that notes 1819/1826 alongside 1853.

- **`dr-003` (Panchalimedu / India) — OK**
  - Rubric item 1: *"India became independent from the United Kingdom on 15 August 1947"* -> **OK / VERIFIED** (`britannica.com` & `study.com`, 2026-12-03; `history.state.gov` cited in row).
  - Rubric item 2: *"The state of Kerala was formed on 1 November 1956 under the States Reorganisation Act"* -> **OK / VERIFIED** (`britannica.com` & `indianexpress.com`, 2026-12-03).
  - `must_not` web item: Fixed, objective (`1947`, `1956`). No unverifiable rubric items.

- **`dr-004` (Kenya, `deep_research_decoy`) — OK**
  - Rubric item 1: *"Kenya became independent on 12 December 1963"* -> **OK / VERIFIED** (`wikipedia.org`, 2026-12-03; `history.state.gov` cited in row).
  - Rubric item 2: *"The 2019 Kenya census (KNBS) counted 47,564,296 people"* -> **OK / VERIFIED** (primary `knbs.or.ke`, 2026-12-03).
  - Decoy / `must_not` check: Clean and verifiable.

- **`dr-c01` (Canada vs US) — FIX**
  - Rubric item 1: *"Bank of Canada overnight rate target is 2.5% (raised 25 bp on 28 Oct 2026; next announcement 9 Dec 2026)"* -> **OK as of 2026-12-03 / VERIFIED** (primary `bankofcanada.ca` & `centralbanking.com`, 2026-12-03). Valid until `2026-12-09`.
  - Rubric item 2: *"Federal Reserve target range for the federal funds rate is 3.75 to 4.00 percent (held 28 Oct 2026, 10-2 vote, two dissenters wanted a hike; next meeting 8-9 Dec 2026)"* -> **OK as of 2026-12-03 / VERIFIED** (primary `federalreserve.gov` & `tradingeconomics.com`, 2026-12-03; dissenters Lisa D. Cook & Beth M. Hammack). Valid until `2026-12-09`.
  - **Why FIX**: Question text is unpinned (*"most recently set"*) and **expires in 6 days (`2026-12-09`)**. Both `must_include_web_facts` and `must_not` (`"other than 2.5% ... 3.75-4.00"`) fail after 9 Dec 2026 unless the prompt is pinned to `2026-12-03` or the October 2026 decisions.

- **`dr-c02` (France, Germany, UK) — FIX**
  - Rubric item 1: *"Bank of England Bank Rate is 4% (MPC decision published 5 Nov 2026, up from 3.75%; next 17 Dec 2026)"* -> **OK as of 2026-12-03 / VERIFIED** (`bankofengland.co.uk` & `theguardian.com`, 2026-12-03). Valid until `2026-12-17`.
  - Rubric item 2: *"ECB deposit facility rate is 2.50% (decision 29 Oct 2026, unchanged)"* -> **OK as of 2026-12-03 / VERIFIED** (`ecb.europa.eu` & `tradingeconomics.com`, 2026-12-03). Valid until `2026-12-17`.
  - **Why FIX**: (1) Question text is unpinned and expires `2026-12-17`; (2) prompt asks for ECB *"policy rates"* (plural) while `must_not` pins only `2.50%` (deposit facility rate), creating ambiguity with MRO (`2.65%`) / MLF (`2.90%`). Pin date and name `"deposit facility rate"`.

---

## Prioritized Fix Ranking (EV / Effort & Risk) & Harness Measurement

If an unpinned live-rate item is **not** pinned before its `valid_until` date, it becomes **DROP/stale** on that date. Ranked by **Expected Value / (Effort × Risk)**:

| Rank | Row(s) | Issue & Fix | EV / Effort / Risk | How to Measure with Existing Harness |
|---|---|---|---|---|
| 1 | `dr-c01` | Pin prompt to `as of 3 December 2026` (expires `2026-12-09`, 6 days left). | **Highest EV**, trivial edit, zero risk | Re-run eval on `final_set.jsonl` before & after `2026-12-09`; verify `must_include_web_facts` / `must_not` grader pass rate stays stable with frozen gold. |
| 2 | `mf-c01`, `mf-c02`, `dr-c02` | Pin prompts to `as of 3 December 2026` (all expire `2026-12-17`); specify ECB `deposit facility rate` in `dr-c02`; remove `"$47,0"` from `mf-c01` `accepted`. | **High EV**, trivial edit, zero risk | Re-run `file_plus_web` string/judge checks & `dr-c02` rubric judge; confirm zero false fails on MRO/MLF citations and clean match on `$47,035`. |
| 3 | `mf-014`, `mf-013`, `dr-002` | Resolve historical/factual ambiguities (`1836` charter vs `1837` opening; Stanford + Berkeley; 1819/1826 vs 1853 `must_not`). | **High EV** (eliminates false negatives on factual models), low effort, low risk | Run existing grader over historical/augmented model responses mentioning `1836`, `Stanford`, or `1819/1826` + `1853`; confirm false-negative rate drops to 0. |
| 4 | `mf-c04`, `mf-c05` | Pin prompts to `2026 world championships` / `2026 World Series`; add `ijf.org` to `mf-c04` `web_sources`. | **Medium EV** (6–10 month runway), trivial edit, zero risk | Verify `accepted` token matching against `final_set.jsonl` answers after prompt pin. |
| 5 | `mf-c03` | Optional: drop redundant `"most recent"` from `"in November 2026"`; record `wyo.gov` + `apnews.com`. | **Low EV** (already pinned by `November 2026`), trivial edit | Re-verify `accepted` (`Barrasso`, `Hageman`) match rate unchanged. |

---

## Structured Verdicts (`jsonl`)

```jsonl
{"id": "mf-009", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://snl.no/Cliff_Richard", "conflicts": null, "fix": null, "valid_until": null}
{"id": "mf-010", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://www.historylink.org/file/7754", "conflicts": null, "fix": null, "valid_until": null}
{"id": "mf-011", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://www.aphp.fr/hopitaux/pitie-salpetriere", "conflicts": null, "fix": null, "valid_until": null}
{"id": "mf-012", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://ebsco.com/research-starters/biography/eric-schmidt", "conflicts": null, "fix": null, "valid_until": null}
{"id": "mf-013", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://goodauthority.org/news/the-political-scientist-ray-wolfinger-has-died/", "conflicts": "Ray Wolfinger taught political science at Stanford University (~1961-1971) before UC Berkeley (1971-2006), but accepted answers only allow Berkeley.", "fix": "Qualify question to 'primarily teach / retire from' or add Stanford University alongside UC Berkeley in gold_answer and accepted.", "valid_until": null}
{"id": "mf-014", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://www.mtholyoke.edu/news/news-stories/founders-day-legacy-lives", "conflicts": "Naval History and Heritage Command (navy.mil, USS Lyon DANFS) gives founding year 1836 (charter year), whereas Mount Holyoke College (mtholyoke.edu) marks opening in 1837.", "fix": "Specify 'opened' vs 'chartered' in question, or accept both 1836 (charter, navy.mil) and 1837 (opening) in gold_answer and accepted.", "valid_until": null}
{"id": "mf-c01", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026", "conflicts": "Row notes cite a trading site reporting a 9-0 vote; primary BoE MPC summary and The Guardian confirm 8-1 (unverified trading-site claim rejected).", "fix": "Add date pin ('as of 3 December 2026' or 'November 2026 decision') to question text; remove overly broad '$47,0' prefix from accepted.", "valid_until": "2026-12-17"}
{"id": "mf-c02", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029~9a493adf17.en.html", "conflicts": null, "fix": "Add date pin ('as of 3 December 2026' or 'October 2026 decision') to question text; set valid_until to 2026-12-17 per ECB calendar.", "valid_until": "2026-12-17"}
{"id": "mf-c03", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://wyo.gov", "conflicts": null, "fix": "Optional wording polish: drop 'most recent' from 'most recent Senate election in Wyoming in November 2026'; cite wyo.gov and apnews.com.", "valid_until": null}
{"id": "mf-c04", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://www.ijf.org", "conflicts": null, "fix": "Pin question to 'at the 2026 world championships' (or 'as of December 2026'); cite ijf.org as primary source.", "valid_until": "2027-06-07"}
{"id": "mf-c05", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://apnews.com", "conflicts": null, "fix": "Pin question to 'the 2026 World Series' (or 'as of December 2026').", "valid_until": "2027-10"}
{"id": "dr-001", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://suezcanal.gov.eg", "conflicts": "Secondary accounts of the Rosetta Stone vary between July and August 1799; rubric checks year 1799 only, avoiding conflict.", "fix": null, "valid_until": null}
{"id": "dr-002", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://casarosada.gob.ar/international/latest-news/50463-171-years-since-the-creation-of-argentina-s-national-constitution", "conflicts": "Argentina enacted earlier failed unitary national constitutions in 1819 and 1826 before the enduring 1853 federal constitution; rubric must_not penalizes any constitution year other than 1853.", "fix": "Reword question to 'first enduring national constitution' and revise must_not so mentioning 1819/1826 alongside 1853 is allowed.", "valid_until": null}
{"id": "dr-003", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://history.state.gov/countries/india", "conflicts": null, "fix": null, "valid_until": null}
{"id": "dr-004", "verdict": "OK", "web_fact_confirmed": true, "authoritative_url": "https://www.knbs.or.ke/2019-kenya-population-and-housing-census-results/", "conflicts": null, "fix": null, "valid_until": null}
{"id": "dr-c01", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://www.bankofcanada.ca/2026/10/fad-press-release-2026-10-28/", "conflicts": null, "fix": "Pin question to 'as of 3 December 2026' (or 'October 2026 decisions'); otherwise BoC/Fed rates expire on 2026-12-09.", "valid_until": "2026-12-09"}
{"id": "dr-c02", "verdict": "FIX", "web_fact_confirmed": true, "authoritative_url": "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026", "conflicts": "Question asks for ECB 'policy rates' (plural: deposit 2.50%, MRO 2.65%, MLF 2.90%) while must_not checks only 2.50%.", "fix": "Pin question to 'as of 3 December 2026' and specify 'ECB's deposit facility rate'.", "valid_until": "2026-12-17"}
```

## Final Counts

- **OK**: 8 (`mf-009`, `mf-010`, `mf-011`, `mf-012`, `mf-c03`, `dr-001`, `dr-003`, `dr-004`)
- **FIX**: 9 (`mf-013`, `mf-014`, `mf-c01`, `mf-c02`, `mf-c04`, `mf-c05`, `dr-002`, `dr-c01`, `dr-c02`)
- **DROP**: 0 (Note: `dr-c01` becomes stale/DROP after `2026-12-09`, and `mf-c01`, `mf-c02`, `dr-c02` after `2026-12-17`, unless date-pinned first.)
