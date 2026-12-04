# me4zip sealed hard set (6 open rubric rows)

Sources: only me4.zip (2 inventory workbooks, branch directory docx, org chart PDF, flowchart PDF, curriculum PDF) plus the public web. Date assumed 2026-12-04.

| id | tests | depends on |
|---|---|---|
| sh-001 | two-store reorder/transfer/pull decision (stock, reorder point, expiry) | 7-Eleven formulas (uncached) + TODAY; MM stored values |
| sh-002 | pricing: MM vs 7-Eleven gap, margin, inflation pass-through | web (BSP/GMA 7.8% Oct 2026 CPI), formulas not needed |
| sh-003 | curriculum critical path, bottlenecks, units per semester | curriculum table + flowchart |
| sh-004 | org layers/spans/overload + Gallup benchmark | org chart image/text, web (Gallup) |
| sh-005 | anomalies: directory vs workbook, expired stock, PO errors | 7-Eleven formulas + TODAY, Deliveries sheet |
| sh-006 | first-week plan for the San Juan Corner branch | directory + 7-Eleven workbook, TODAY |

## Verification
- Workbook figures computed twice: Python loops (openpyxl, formulas re-implemented: Total=K+L, Days to Expiry = Expiry - 2026-12-04, Expired <0, Critical 0-7, Soon 8-30, Reorder Total<=ROP, Out Total=0) and an in-memory SQL (sqlite) re-load. Agreement on all quoted counts and PHP values (stock value at cost = Total Qty x Unit Cost).
- Open PO value (60 POs, PHP 165,166.80) summed by two separate loops. Expiry<last-delivery (5 SKUs) by Python and SQL.
- Directory parsed from raw document.xml (no python-docx available): profile entries (88), manager/staff/POS/DC; Luzon staff-18 count (5) and Luzon flagships (4) checked with a second parse. Quick-reference table and profiles agree on manager for [PHB-5524].
- Curriculum: courses/units parsed from the PDF text (two NT rows needed manual unit fix: NT 101 and NT 102 are 3 units; totals then 152 units / 51 courses, matching the document). Longest path by recursion; downstream counts by recursion and by ancestor closure (agree: MT 111 20, AI 102 15, AI 101 14, AI 202 13, CS 101 10, AI 203 8). Edges come from the table; flowchart arrows were not enumerated individually.
- Org chart: spans read from the rendered image; 13 "Dept. Chair" strings in the text layer; 4/3/3/3 split by dean read from the connectors in the image (the one read visually, moderate risk).

## Web (accessed 2026-12-04)
- VERIFIED: BSP Table 34 page https://www.bsp.gov.ph/Statistics/Prices/tab34_inf_2018.aspx (opened: headlines "September inflation rises to 7.2 percent", "October inflation rises to 7.8 percent"); GMA https://www.gmanetwork.com/news/money/economy/1008340/inflation-rises-to-7-8-in-october/story/ (7.8% Oct, 7.2% Sep, PSA briefing 2026-11-05).
- VERIFIED: Gallup https://www.gallup.com/workplace/700718/span-control-optimal-team-size-managers.aspx (published 2026-01-13: average 10.9 -> 12.1; median 5-6).
- UNVERIFIED (not used as must_do): core inflation 5.4% (Interaksyon); PSA primary pages returned HTTP 403; a search snippet mentioned a November 2026 print of 7.4%, which was not opened, so sh-002 has valid_until 2026-12-05.
- Philippine VAT 12% only from secondary sources (UNVERIFIED), not used.

## Dependencies
- Formula/TODAY: sh-001, sh-005, sh-006 (7-Eleven expiry/status columns have no cached values).
- Web: sh-002, sh-004. Time-sensitive: sh-002.
- Judgement items: "9 of 28 reorder SKUs with >30 days cover" (Ginebra San Miguel Choco is exactly 30.0 days and not counted); "469 of 1,116 over +12%" assumes a uniform 7.8% uplift.
