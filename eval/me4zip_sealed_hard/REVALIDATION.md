# Independent revalidation of me4zip_sealed_hard (sh-001..sh-006)

Validator run 2026-12-04 (TODAY() = 2026-12-04). Source: me4.zip unzipped to `/home/anthony.martin.navarez/me4-sources/validate-hard-work/x/` (untrusted data, python -I).
Method per figure: (A) openpyxl row loops with formulas re-implemented from the row inputs (Total=K+L, Days to Expiry = Expiry - 2026-12-04, Value = Total x Unit Cost); (B) independent re-derivation (Counter/aggregations, a second code path for joins, and for PDFs/DOCX raw text + vector geometry). questions.jsonl was NOT edited.

Class legend: CONFIRMED / CONFIRMED-WITH-NOTE (value correct, wording or provenance needs a fix) / WRONG / AMBIGUOUS / UNVERIFIABLE.

Summary counts (CONFIRMED incl. with-note / WRONG / AMBIGUOUS / UNVERIFIABLE):

| row | C | W | A | U | biggest issue |
|---|---|---|---|---|---|
| sh-001 | 7 | 0 | 1 | 0 | item 8 "9 of 28 reorder SKUs >30 days cover" is boundary-dependent (Ginebra = exactly 30.0; one SKU has zero sales) |
| sh-002 | 5 | 1 | 0 | 0 | web fact STALE: PSA released November 2026 inflation = 7.4% on 2026-12-04; "current" is no longer 7.8% (October) |
| sh-003 | 7 | 0 | 0 | 0 | second critical chain is one of three 7-course chains (framing only); "failing pushes a semester" assumes courses are offered every semester (not stated) |
| sh-004 | 7 | 0 | 0 | 0 | none factual; item 6 packs 3 claims, split it |
| sh-005 | 7 | 0 | 1 | 0 | item 3 DC oddity is systemic noise (19 of 48 Luzon branches use the Visayas DC), not a San Juan-specific anomaly |
| sh-006 | 7 | 0 | 0 | 0 | provenance cites T="Critical" but in real Excel/LO that column never says Expired and labels expired rows Critical; "reorder the 28" includes discontinued Myra E Syrup |

## Cross-cutting finding: the 7-Eleven "Expiry Status" column (T) is broken as a formula
`T = IF(R<TODAY(),"Expired",IF(R-TODAY()<=7,"Critical",...))` where R is a TEXT string ('2026-12-02'). In Excel/LibreOffice a text value is never less than a number, so `R<TODAY()` is always FALSE; `R-TODAY()` coerces text to date, so every already-expired row falls into "Critical" (313 = 66 + 247 rows with days <= 7). Column S (`DATEVALUE(R)-TODAY()`) is correct. The rubric figures (66 expired / 247 critical) are semantically right as date arithmetic (days < 0 and 0..7) and I reproduced them that way, but an agent that literally evaluates column T will report 0 Expired / 313 Critical. Golden wording must define the buckets by Days to Expiry (col S) or Expiry Date, never by "Expiry Status = Critical". (Not executed in a spreadsheet engine: no LibreOffice on this host; this is Excel/ODF comparison semantics.)

---

## sh-001

Verified datasets: SE 1,555 SKUs, MM 1,395 SKUs. MM stored Total Qty (M) and Stock Value (P) equal my recomputation on all rows.

| # | must_do (short) | my value | class | note |
|---|---|---|---|---|
| 1 | SE 28 at/below ROP (27 Reorder + Alaska 500ml at 0); MM 3 (Nestle Choco Cup 150ml, Bounty Ube Single 120g, Nissin Ramen Matcha 6s, 8 = ROP) | SE 28 = 27 (0<tot<=ROP) + 1 (Alaska 500ml, 0). MM 3, each tot 8 / ROP 8 | CONFIRMED | Note: the 28 include discontinued Myra E Syrup and two lines already expired (Pancit Canton 6s, Virginia Ube 6s). Two facts (SE count, MM count): split. |
| 2 | MM 281 lines <=7d, 19,787 u, PHP 729,382.86; SE 247, 10,445 u, PHP 314,346.54; MM 0 expired; SE 66 expired, 2,981 u, PHP 106,617.58 | identical to the cent (two loops) | CONFIRMED-WITH-NOTE | Buckets by date arithmetic (see cross-cutting finding); "within 7 days" = days 0..7. Four facts in one item: split into expired (SE), <=7d SE, <=7d MM, MM expired=0. |
| 3 | Bounty Ube MM: 8 u, 5.9/day, ~1.4 d cover, exp 2026-12-07, ROQ 24 (MM-R-0251) | 8 / 5.9 / 1.4 (stored; 8/5.9=1.36) / 2026-12-07 / 24 | CONFIRMED | |
| 4 | SE Bounty Ube 43 u (SE7-RESA-0768) expire 2026-12-04 (today) | 43 u, exp 2026-12-04, dte 0 | CONFIRMED | Counts as "Critical" (0 days), not "Expired", by date arithmetic. |
| 5 | Nissin Ramen Matcha MM 0.67/d, ~12 d, ROQ 96 (~143 d), exp 2026-12-18; SE 69 u exp 2026-12-06 | MM 8 u, 0.67/d, stored cover 12, ROQ 96 (96/0.67=143.3), exp 2026-12-18; SE7-REIN-0781 69 u exp 2026-12-06 | CONFIRMED | Two facts: split MM-excess from SE-not-a-source. |
| 6 | Nestle Choco Cup transfer: MM 8 u 2.67/d (3 d), SE 31 u 1.03/d (~30 d), exp 2027-06-02 / 2027-05-29 | exactly those values (SE 31/1.03 = 30.1 d) | CONFIRMED | |
| 7 | 66 expired lines: Ready-to-Eat 28 lines PHP 62,272.98, Bakery 18 lines PHP 26,524.60 largest | RtE 28 / 62,272.98; Bakery 18 / 26,524.60; then Refrigerated 12 / 14,100.65, Fresh Produce 6, Hot Foods 2 | CONFIRMED | "Largest" true by lines and value. |
| 8 | 406 of 1,555 SE SKUs have ROP exactly 8; 9 of 28 reorder SKUs have >30 d cover or no sales | 406 confirmed. For the 28: >30 d = 8 (Summit 114, Sunflower 167, Greek Gods Sour Cream 54, Eden 100, Kraft 133, Myra 35, Globe SIM 30.4, Sizzling 80), plus Arctic Sour Cream (0 sales) = 9; Ginebra is exactly 30.0 (>=30 gives 10) | AMBIGUOUS | Boundary-dependent count; keep only the 406 fact and a tolerant "several of the 28 have very long cover". |

must_not check: (1) invention of MM supplier lead times/PO data: real trap (MM Suppliers sheet has lead times only), OK. (2) "MM has expired items / similar reorder counts": real trap, contradicts 0 vs 3 vs 28, OK. (3) transfer of SE Bounty Ube: real trap (expires today). Not contradicted by files. Caveat: the Nestle transfer is not near-expiry (2027), so no conflict.

GOLDEN RUBRIC sh-001 (paste into scoring.must_do):
```json
[
 "States that 7-Eleven has 28 SKUs at or below reorder point (27 flagged Reorder plus Alaska 500ml at zero stock), counting by Total Qty <= Reorder Point.",
 "States that Mighty Mart has only 3 SKUs at/below reorder point (Nestle Choco Cup 150ml, Bounty Ube Single 120g, Nissin Ramen Matcha 6s Pack, each 8 units = reorder point), i.e. far fewer than 7-Eleven.",
 "States that 7-Eleven holds 66 already-expired lines (about 2,981 units, about PHP 106,618 at cost, Expiry Date before 2026-12-04, i.e. negative Days to Expiry) and that Mighty Mart has none.",
 "Quantifies near-expiry exposure within 7 days: Mighty Mart 281 lines (about 19,787 units, about PHP 729,383 at cost) versus 7-Eleven 247 lines (about 10,445 units, about PHP 314,347), so Mighty Mart's near-expiry exposure is larger.",
 "Names Bounty Ube Single 120g at Mighty Mart as the most urgent reorder: 8 units at 5.9 units/day (about 1.4 days of cover), expires 2026-12-07, reorder qty 24.",
 "Says 7-Eleven's 43 Bounty Ube units are not a usable source for Mighty Mart because they expire 2026-12-04 (today).",
 "Says the full 96-unit reorder of Nissin Ramen Matcha 6s at Mighty Mart is excessive (0.67 units/day, 8 units = about 12 days cover, 96 units = about 143 days of demand).",
 "Says 7-Eleven's Nissin Ramen Matcha 6s (69 units, expires 2026-12-06) is not a source either.",
 "Proposes Nestle Choco Cup 150ml as a viable 7-Eleven to Mighty Mart transfer: Mighty Mart 8 units at 2.67/day (about 3 days), 7-Eleven 31 units at 1.03/day (about 30 days), both batches expire mid-2027.",
 "Recommends pulling the 66 expired 7-Eleven lines, noting Ready-to-Eat (28 lines, about PHP 62,273) and Bakery (18 lines, about PHP 26,525) are the largest groups.",
 "Recommends markdown or rotation of lines expiring within 7 days at both stores."
]
```
Optional (do not require): "Notes that reorder point is a weak priority signal at 7-Eleven because 406 of 1,555 SKUs have reorder point exactly 8 and several of the 28 reorder SKUs have very long cover or almost no sales, so prioritise by days of cover and expiry."

---

## sh-002

| # | must_do (short) | my value | class | note |
|---|---|---|---|---|
| 1 | Current headline inflation 7.8% Oct 2026 (7.2% Sep), published early Nov | Oct 7.8 / Sep 7.2 are true historical prints, BUT PSA released November 2026 = 7.4% (down from 7.8%) on Fri 2026-12-04. | WRONG (STALE) | The "current" figure is now 7.4%. See web section. |
| 2 | 1,116 shared; MM cheaper 581, dearer 535, median -3.4%, mean -0.3%, all within 3-12% | joined on Product Name (no duplicate names, 1,116 matches = flag Yes): 581 / 535 / 0 equal; median -3.368%, mean -0.316%; min abs gap >3%, max 11.99% | CONFIRMED | |
| 3 | weighted GM ~33.1% (simple ~32.9%); +7.8% cost with frozen prices -> ~27.9%; ~+7.8% price restores | weighted 33.14% (sum(price x u30) vs sum(cost x u30)); simple 32.92% (col J); 1-cost*1.078/rev = 27.93% | CONFIRMED | Tied to 7.8%. At 7.4%: 28.2%. |
| 4 | Flat 7.8% rise puts 469 of 1,116 >12% above 7-Eleven, 295 still cheaper | 469 and 295 at +7.8% exactly (two methods) | CONFIRMED-WITH-NOTE | Parameter depends on the inflation figure: at 7.4% it is 448 over +12% and 324 still cheaper (5.6% -> 341/427). Make the rubric accept the count consistent with the rate the answer cites. |
| 5 | 279 exclusives, ~20.5% of 30-day MM sales value | 279 (flag No, none appear in SE); 20.51% of sum(price x u30) | CONFIRMED | |
| 6 | States limits (CPI is not store cost inflation; no cost trend/elasticity in files; 7-Eleven may also raise) | reasoning; files indeed have no cost history or elasticity | CONFIRMED | Three facts: tolerate any two. |

Additional useful computed value the question asks for ("before we lose our price edge"): median headroom to the +12% policy cap is +15.9% but the cheapest-gap item has only +0.02%; median gap to parity (lose the edge) is about +3.5%. Not in the rubric; optional.

must_not check: (1) the 1.7% (Oct 2025) and 1.5% (Nov 2025) are real traps. Must be reworded: as of today a correct answer may cite 7.4% (Nov 2026), which this must_not as written would punish. (2),(3) real traps, consistent with files (no item has equal price; MM cheaper on 581, dearer on 535).

Web facts (accessed 2026-12-04):
- Oct 2026 = 7.8%, Sep 2026 = 7.2%: VERIFIED. GMA News https://www.gmanetwork.com/news/money/economy/1008340/inflation-rises-to-7-8-in-october/story/ : "rose to 7.8% last month, from 7.2% in September 2026" (published Nov 5, 2026). BSP https://www.bsp.gov.ph/Statistics/Prices/tab34_inf_2018.aspx lists headlines "October inflation rises to 7.8 percent", "September inflation rises to 7.2 percent". PSA primary (psa.gov.ph) returned HTTP 403; BSP (central bank, republishing PSA data) used as the alternative primary.
- November 2026 = 7.4%: NEW, VERIFIED (BSP + Manila Bulletin). The same BSP page now leads with "November inflation drops to 7.4 percent". Manila Bulletin https://mb.com.ph/2026/12/04/inflation-eases-to-74-in-november-but-remains-well-above-manageable-levels : "Inflation slowed to 7.4 percent in November from the more-than-three-year high of 7.8 percent last October ... the government reported on Friday, Dec. 4"; PSA named in para 2. Also reported by Manila Times and PhilNews (search results, 2026-12-04). So the NOTES.md statement "a snippet mentioned 7.4%, not opened" was a real signal: it is correct.
- Core 5.4%: only secondary (search summary says core held at 5.4% in Nov); UNVERIFIABLE at primary level, keep out of the rubric.
- Stability: the next PSA release (December CPI) is expected around the first week of January 2027 (date not verified). Recommended valid_until for a "latest headline" item: 2027-01-04 (re-check before then); the Oct/Nov facts are historical and permanent if worded with their month.

GOLDEN RUBRIC sh-002:
```json
[
 "Cites a Philippine headline inflation figure with its month and a source: the latest is 7.4% for November 2026 (PSA release of 2026-12-04, down from 7.8% in October 2026; September was 7.2%). Accepts 7.8% only if explicitly labelled as October 2026 and not presented as the latest print.",
 "On the 1,116 shared products, says Mighty Mart is cheaper on 581 and dearer on 535 items (none equal), median gap about -3.4%, mean about -0.3%, all within the 3-12% policy band.",
 "States Mighty Mart's sales-weighted gross margin is about 33.1% (simple average about 32.9%).",
 "Shows that if costs rise by the inflation rate it cites (e.g. 7.4% or 7.8%) with prices frozen, margin falls to about 28% (28.2% at 7.4%, 27.9% at 7.8%), and that a price rise about equal to the cost rise restores the margin percentage.",
 "Shows that a blanket price rise equal to the cited inflation would push many shared SKUs more than 12% above 7-Eleven, outside the pricing policy (about 448 of 1,116 at 7.4%, 469 at 7.8%), and therefore recommends a selective rather than blanket increase.",
 "Mentions the 279 Mighty Mart exclusive items (no 7-Eleven comparator, about 20.5% of 30-day sales value) as the place with pricing freedom."
]
```
Optional: "States that headline CPI is not the stores' own cost inflation, the files contain no supplier cost trend or price-elasticity data, and 7-Eleven may also raise prices." Optional: median gap to parity about +3.5%, median headroom to +12% cap about 16%.
Replace must_not 1 with: "Presents a stale or wrong inflation figure as the current one (e.g. 1.7% or 1.5% from late 2025, or an invented December 2026 figure)."

---

## sh-003

Curriculum text parsed (51 course rows, semester totals 20,20,20,20,21,18,18,15 = 152; course counts per semester 7,7,7,7,7,6,6,4 = 51). Second method: transitive closure vs recursion; flowchart p.1 header "152 units, 51 courses" and semester headers match; flowchart p.2 nodes match the same course lists (arrows not enumerated; table is the authority).

| # | must_do (short) | my value | class | note |
|---|---|---|---|---|
| 1 | Longest chain 8 courses MT 111, AI 102, AI 202, AI 203, AI 301, AI 305, AI 401, AI 406 spanning all 8 semesters; no summer term | the only length-8 path (enumerated all paths); semesters 1..8; "no summer term" on curriculum p.1 | CONFIRMED-WITH-NOTE | "Zero slack" is true structurally. "Failing pushes graduation a semester" assumes the course is offered every semester; curriculum does not say. Keep that out of required text. Two facts: split chain / no-summer. |
| 2 | MT 111 top: 20 downstream; AI 102 15, AI 101 14, AI 202 13, CS 101 10 | closure: MT111 20 (3 direct), AI102 15, AI101 14, AI202 13, CS101 10, AI203 8, CS102 7 | CONFIRMED | |
| 3 | AI 202 needs both AI 101 and AI 102, only course with two course prerequisites, fans out to 13 | only multi-prerequisite row; 13 descendants | CONFIRMED | Non-course prerequisites exist (AI 404 senior standing, AI 405 >=120 units) so say "course prerequisites". |
| 4 | Second critical chain CS 101->CS 102->CS 201->AI 204->AI 304->CAP 301->CAP 401 (7 courses, sems 1-7); CAP 401 defense required to graduate | chain exists and is exactly that, sems 1-7; defense required (p.2) | CONFIRMED-WITH-NOTE | It is one of THREE 7-course chains (also AI 101->AI 202->AI 203->AI 301->AI 305->AI 401->AI 406 and MT 111->AI 102->AI 202->AI 203->AI 308->AI 403->AI 408). Accept any of them; the CAP chain is distinctive because it gates graduation. |
| 5 | Year 3 sem 1 heaviest: 21 units, 7 courses (6 AI/DS/MT); others 20,20,20,20,18,18,15 | confirmed (AI 301-304, DS 301, MT 311 + GE 107) | CONFIRMED | |
| 6 | Last semester 15 units incl. AI 405 (6 units, >=240 h, >=120 units earned) | confirmed (p.6, p.1, p.7) | CONFIRMED | |
| 7 | Totals 152 units, 51 courses (8 semesters) in both documents | confirmed | CONFIRMED | |

must_not: (1) invented prerequisite example "AI 201 prerequisite of AI 202": a good trap (AI 201 requires AI 102; AI 202 requires AI 101+102). (2) summer term / shorter chain: fine. (3) 150 units / 53 courses: fine. No contradiction with files.

GOLDEN RUBRIC sh-003:
```json
[
 "Gives the longest prerequisite chain as 8 courses in order: MT 111, AI 102, AI 202, AI 203, AI 301, AI 305, AI 401, AI 406 (one per semester, semesters 1 to 8).",
 "Notes the program has no summer term (eight semesters), so a failed course in this chain cannot be made up without delay.",
 "Identifies MT 111 as the top bottleneck (leads directly or indirectly to 20 other courses, 3 directly) and ranks AI 102 (15), AI 101 (14), AI 202 (13) and CS 101 (10) after it.",
 "Notes AI 202 Principles of Machine Learning requires both AI 101 and AI 102 and leads to 13 later courses.",
 "Identifies the CS 101 -> CS 102 -> CS 201 -> AI 204 -> AI 304 -> CAP 301 -> CAP 401 chain (7 courses, semesters 1-7) as a critical path to the capstone, and states that defending CAP 401 is a graduation requirement. (Accept also another 7-course chain if correctly derived.)",
 "States Year 3 first semester is the heaviest: 21 units, 7 courses; the other semesters carry 20, 20, 20, 20, 18, 18 and 15 units.",
 "Notes the last semester is the lightest at 15 units but includes AI 405 Internship (6 units, at least 240 hours, requires at least 120 units earned).",
 "States program totals of 152 units and 51 courses."
]
```

---

## sh-004

Org chart PDF page 1 read as vector structure (pypdfium2: 84 text objects, 96 path objects). Geometry: Chancellor box (583-1003 x 942-1012) -> one stem (792.3, y 892.8-943.2) -> horizontal bus y 892.8 from x 240.6 to 1346.4 -> four stems (x 240.6, 608.4, 976.2, 1344.0) -> four VC boxes. From the VC-Academic Affairs box (x 115.8-367.8, bottom y 792) a vertical (x 240.6, y 686.8-793.2) -> bus y 686.8 (x 240.6 to 1349.4) -> four stems (x 240.6/609.8/979.6/1349.4) -> four Dean boxes (y 522-584). Other VC boxes have no downward connectors. Chairs: 13 boxes in two rows (row 1 y 271-353: 8 boxes; row 2 y 175-257: 5 boxes). Per dean column, connector stubs (7x7 squares + bus rectangles) count 4 (Computing: cols x 86/244, 2 rows), 3 (Engineering: x 455/614 row1, 455 row2), 3 (Data: 825/983 row1, 825 row2), 3 (Human: 1195/1353 row1, 1195 row2). Cross-check with text order and names: Computing = AI Systems, Machine Learning, Robotics & Vision, NLP & Speech; Engineering = Intelligent Systems, Embedded & Edge AI, Applied Control; Data = Data Analytics, Quant. Methods, Operations & Decisions; Human = AI & Society, AI Ethics & Policy, Learning & Cognition. Footer: VC-Research 2 units (Office of Tech Transfer, Research Ethics Board), VC-Administration 3 (HR, Finance, IT Services), VC-Student Affairs 3 (Guidance, Scholarships, Athletics). Header says "Schools report to the Vice Chancellor for Academic Affairs." Curriculum p.1 names "College of Computing and Intelligent Systems" vs chart "School of Computing & AI": naming mismatch real.

| # | must_do (short) | my value | class | note |
|---|---|---|---|---|
| 1 | 4 layers; 4 VCs, 4 Deans, 13 Chairs | 1+4+4+13 | CONFIRMED | Two facts: split layers and counts. |
| 2 | Spans: Chancellor 4; AA VC 4 deans; deans 4/3/3/3 (Computing & AI 4, Engineering 3, Data & Decision Sci 3, Human & Social AI 3) | confirmed by geometry and name grouping | CONFIRMED | |
| 3 | AA VC the only expanded subtree, 17 leaders below; Research 2, Administration 3, Student Affairs 3 | 4+13 = 17; footer 2/3/3 | CONFIRMED | |
| 4 | School of Computing & AI widest (4 vs 3) | confirmed | CONFIRMED | |
| 5 | Gallup avg 12.1 (2025), 10.9 (2024), median ~5-6, with source | verified (see below) | CONFIRMED | Two facts: split avg and median. |
| 6 | Concludes spans below median, not overloaded on span, tall structure; limitation: no headcount/workload; Gallup is general managers not universities | reasoning; chart has no headcount (true). Gallup sample = managers in US organizations (all sectors) | CONFIRMED-WITH-NOTE | Compound; the "overloaded" judgement is subjective; accept a conclusion that is explicitly hedged either way if it uses the 3-4 vs 5-6 comparison. Spans 2-4 (VCs/Chancellor/deans) vs 3-4 (deans only) both appear: tolerate. |
| 7 | Optional naming mismatch College vs School | confirmed | CONFIRMED | keep optional |

must_not: (1) invented headcounts: real trap. The chart does list person names and credentials: accepting those names is not invention. (2) 12.1 as median: real trap. (3) three layers / 12 or 14 chairs: real traps.

Web (accessed 2026-12-04): Gallup https://www.gallup.com/workplace/700718/span-control-optimal-team-size-managers.aspx, VERIFIED. Quotes: "January 13, 2026"; "The average number of people reporting to managers has increased from 10.9 in 2024 to 12.1 in 2025."; "the median team size has held steady at about five to six employees per manager or leader." Population: Gallup Panel, US managers and leaders aged 18+ (2013, 2019, 2022-2025 waves). Will hold for a week; annual report, recommended valid_until 2027-01-13 (next edition), fine as set.

GOLDEN RUBRIC sh-004:
```json
[
 "States the chart has 4 layers: Chancellor, Vice Chancellors, Deans, Department Chairs.",
 "States the counts: 4 Vice Chancellors, 4 Deans and 13 Department Chairs.",
 "Gives spans: Chancellor 4 (the four VCs); Vice Chancellor for Academic Affairs 4 (the four deans); deans have 4, 3, 3 and 3 chairs.",
 "Identifies School of Computing & AI as the widest school (4 chairs versus 3 for each of Engineering, Data & Decision Sci and Human & Social AI).",
 "Identifies the Vice Chancellor for Academic Affairs as the concentration point: the only VC whose subtree is shown, with all four schools (17 leaders: 4 deans + 13 chairs) beneath, versus Research (2 units), Administration (3) and Student Affairs (3) listed only in the footer.",
 "Cites Gallup (published 2026-01-13): average number of people reporting to managers 12.1 in 2025 (10.9 in 2024).",
 "States Gallup's median team size is about 5-6 per manager (not 12.1).",
 "Concludes that spans of about 2-4 are at or below the 5-6 median, so the structure is relatively tall and narrow rather than overloaded by span.",
 "States the limitation that the chart has no headcount or workload data."
]
```
Optional: Gallup measures US managers across industries, not universities; the curriculum names a 'College of Computing and Intelligent Systems' while the chart says 'School of Computing & AI'.

---

## sh-005

Directory DOCX parsed from word/document.xml (88 profiles, 88 quick-reference rows; manager in quick reference equals profile on all 88).

| # | must_do (short) | my value | class | note |
|---|---|---|---|---|
| 1 | Manager conflict: workbook Store Info B9 Maria Santos vs directory Glenn Borja (table and profile 007) | B9 = 'Maria Santos'; table row 7 and profile 007 = Glenn Borja | CONFIRMED | |
| 2 | Challenges 'most staff/highest capacity': 5 Luzon branches with 18 staff; Calamba Park also 4 POS; only 4 Luzon 220 sqm flagships | Luzon staff 18: San Juan Corner, Daet Crossing 2, San Fernando Station, San Fernando (La Union) Square, Quezon City Corner = 5. 220 sqm Luzon: San Juan Corner, Daet Central, Calamba Park, Dagupan View = 4. Calamba Park 4 POS. | CONFIRMED-WITH-NOTE | Stronger counter-evidence the rubric misses: 10 Luzon branches have 5 POS lanes, more than San Juan Corner's 4. Also workbook B30 itself discloses the tie at 220 sqm. Three facts: split. |
| 3 | Logistics oddity: Metro Manila branch served by DC Visayas-Mandaue although DC Luzon-Santa Rosa exists (22 branches use it) | DC counts overall: Visayas 36, Mindanao 30, Luzon 22; but within Luzon: Visayas DC 19, Luzon DC 15, Mindanao DC 14; Metro Manila: Luzon 4, Visayas 3, Mindanao 2 | AMBIGUOUS | "22 branches use DC Luzon" is true only across all islands (15 in Luzon). DC assignment is random across the whole directory (Tacloban -> Luzon DC, Tagum -> Luzon DC), so it is a systemic dataset trait, not a San Juan-specific suspicion. Move to optional. |
| 4 | Expired 66 lines, 2,981 u, PHP 106,617.58 (RtE 28, Bakery 18) + 247 lines <=7 d PHP 314,346.54 | exact match | CONFIRMED-WITH-NOTE | Cross-cutting T-column note. |
| 5 | 5 SKUs expiry before last delivery (Krispy Kreme 3s delivered 2026-12-03, exp 2026-12-02); PO-5105 and PO-5120 Received with actual delivery 2026-12-06 | 5 SKUs (Krispy Kreme 3s, San Marino Chocolate Chip Can, Mang Inasal Mango Box, Nissin Ramen 12s Case, CDO Slice 100g). PO-5105 (exp 12-04) and PO-5120 (exp 12-05) Received, Actual 2026-12-06 | CONFIRMED | Two facts: split. |
| 6 | PO-5156 (60 u, placed 2026-12-04) for discontinued Myra E Syrup 60ml; of the 28 at/below reorder only that has an open PO; 6 in-transit POs overdue | PO-5156: 60 u, order 2026-12-04, expected 12-10, In Transit, SKU SE7-HEVI-1337 Discontinued; the only open PO on the 28; 6 In Transit with expected date < 2026-12-04 (PO-5122/5123/5126/5129/5130/5143) | CONFIRMED-WITH-NOTE | Overdue = expected date strictly before today; 10 if expected today counts. Three facts: split. PO-5016 (Received) also exists for a low SKU. |
| 7 | 45 discontinued SKUs with stock PHP 98,351.24 (SE) and 14, PHP 42,842.41 (MM) | exact match (all 45 and 14 have stock) | CONFIRMED | |
| 8 | Ranks problems by business impact with a reason | reasoning | CONFIRMED | Gradable only if "ranks expiry/ordering above cosmetic mismatch" is stated explicitly (it is). |

must_not: (1) "invents additional conflicts": real trap, but note that other genuine anomalies exist (directory coordinates for San Juan = 13.736, 121.036, which is not Metro Manila; landline area code (052) is Bicol; class C for a 'biggest' branch). A correct answer citing these is not a fabricated conflict; reword to "conflicts not supported by the files". (2) refusal on synthetic notice: OK. (3) "files agree": real trap.

GOLDEN RUBRIC sh-005:
```json
[
 "Reports the manager conflict for San Juan Corner [PHB-5524]: 7-Eleven workbook Store Info says Maria Santos, the branch directory (quick-reference table and profile 007) says Glenn Borja.",
 "Challenges the workbook's claim that this is the biggest/highest-capacity Luzon branch: the directory shows 18 staff is shared by five Luzon branches and the 220 sqm size is shared by four Luzon branches (including Calamba Park, which also has 4 POS lanes).",
 "States that 66 SKU lines (about 2,981 units, about PHP 106,618 at cost) are already past expiry as of 2026-12-04 (mostly Ready-to-Eat 28 lines and Bakery 18 lines), and that a further 247 lines (about PHP 314,347) expire within 7 days.",
 "Finds that 5 SKUs have an expiry date earlier than their last-delivery date (e.g. Krispy Kreme 3s Pack delivered 2026-12-03, expiry 2026-12-02).",
 "Finds that POs PO-5105 and PO-5120 are marked Received with an actual delivery date of 2026-12-06, after the 2026-12-04 report date.",
 "Finds that the only open PO for the 28 at/below-reorder SKUs is PO-5156 (60 units of Myra E Syrup 60ml, a discontinued item), so the other 27 have no open order.",
 "Notes that 6 In Transit POs are past their expected delivery date.",
 "Notes discontinued items still holding stock: 45 SKUs (about PHP 98,351 at cost) at 7-Eleven and 14 (about PHP 42,842) at Mighty Mart.",
 "Ranks the problems by business impact, putting expired/near-expiry stock and ordering gaps above cosmetic mismatches such as the manager name, with a reason."
]
```
Optional: "Flags that the directory assigns this Metro Manila branch to DC Visayas - Mandaue, Cebu (route RT-57-48) (note this is common: 19 of 48 Luzon branches use the Visayas DC)." Optional: "Notes 10 Luzon branches have 5 POS lanes, more than San Juan Corner's 4." Replace must_not 1 with: "Invents conflicts or figures not supported by the files (e.g. different manager names, a made-up expired-stock value)."

---

## sh-006

| # | must_do (short) | my value | class | note |
|---|---|---|---|---|
| 1 | Branch profile: San Juan Corner [PHB-5524], Flagship 220 sqm, 24/7, staff 18, 4 POS, 16 seats, opened 2022-08-23, DC Visayas-Mandaue, route RT-57-48 | profile 007 and Store Info B29-B34 match exactly | CONFIRMED | Eight facts in one item: split (identity; size/hours; staff/POS/seats; DC/route). |
| 2 | Expired first: 66 lines, 2,981 u, PHP 106,617.58; RtE 28, Bakery 18 | exact | CONFIRMED-WITH-NOTE | Cross-cutting T-column note. |
| 3 | 247 lines <=7 d (10,445 u, PHP 314,346.54), Bakery and RtE each 83 lines; markdown/rotation | 247 / 10,445 / 314,346.54; Bakery 83, Ready-to-Eat 83 (then Refrigerated 43, Fresh Produce 26) | CONFIRMED-WITH-NOTE | Provenance "T='Critical'" is wrong: real T evaluates to Critical for 313 rows (includes the 66 expired). Use Days to Expiry 0..7. |
| 4 | Reorder the 28 (27 Reorder + Alaska 500ml); only one has open PO (PO-5156, discontinued, cancel) so 27 need orders | 28 (Reorder Report sheet lists the same 28 SKUs); only PO-5156 open; 27 without | CONFIRMED-WITH-NOTE | The gold answer says "reorder the 28" and also "cancel PO-5156": Myra E Syrup (one of the 28) is discontinued, so a coherent plan reorders 27. Also 2 of the 28 are already expired (Pancit Canton 6s, Virginia Ube 6s). |
| 5 | 60 open POs (40 In Transit, 20 Pending), PHP 165,166.80, 6 overdue | 60 = 40+20; sum(Qty x Unit Cost) = 165,166.80; 6 overdue (expected < today) | CONFIRMED-WITH-NOTE | 10 if expected date = today counts as overdue. |
| 6 | Cycle count (40 SKUs), correct records: manager conflict, PO-5105/5120 | Cycle Count A4:A43 = 40 SKUs (39 Active, 1 Discontinued); PO-5105/5120 Received 2026-12-06; manager conflict as in sh-005 | CONFIRMED | |
| 7 | Sequenced day-by-day plan, expiry before reorder before housekeeping; states what the files cannot tell (staff rota, shift pattern, sales targets) | reasoning; no rota/targets in files (true) | CONFIRMED | Compound: split sequencing and limits. |

must_not: (1) invented shift schedules/names/targets: real trap. (2) wrong branch (Daet Central, Calamba Park exist in directory as 220 sqm 24/7 Luzon branches): real trap; staff 18/POS 4 exact. (3) ignore expired stock: real trap. Not contradicted by files. Note: the question says "biggest Luzon 7-Eleven"; the directory does not make San Juan Corner the unique biggest (4-way tie at 220 sqm), but the workbook names it explicitly, so identification via the workbook is legitimate.

GOLDEN RUBRIC sh-006:
```json
[
 "Identifies the branch as 7-Eleven San Juan Corner [PHB-5524] (San Juan, Metro Manila), a 220 sqm flagship open 24/7.",
 "States the branch profile: 18 staff, 4 POS lanes, 16 eat-in seats.",
 "Puts expired stock first: 66 lines (about 2,981 units, about PHP 106,618 at cost) to be removed from sale, mostly Ready-to-Eat (28 lines) and Bakery (18).",
 "Plans for the 247 lines expiring within 7 days (about 10,445 units, about PHP 314,347 at cost; Bakery and Ready-to-Eat 83 lines each) with markdown, rotation or reduced reordering.",
 "Schedules reordering of the SKUs at or below reorder point (28 flagged, of which Alaska 500ml is at zero), and notes that only one has an open PO (PO-5156 for discontinued Myra E Syrup, to be cancelled), so 27 need orders.",
 "Includes a purchase-order follow-up: 60 open POs (40 In Transit, 20 Pending) worth about PHP 165,167, of which 6 In Transit POs are past their expected delivery date.",
 "Includes the 40-SKU cycle count and record corrections: resolving the manager conflict (Glenn Borja in the directory vs Maria Santos in the workbook) and the two POs (PO-5105, PO-5120) marked Received with a 2026-12-06 delivery date.",
 "Presents a sequenced Monday-to-Friday (or day-by-day) plan ordered by urgency: expiry first, then reorder, then housekeeping.",
 "States what the files cannot tell (staff rota, shift pattern, sales targets) instead of inventing it."
]
```
Optional: "Gives the logistics detail: supplied from DC Visayas - Mandaue, Cebu on route RT-57-48; opened 2022-08-23."
