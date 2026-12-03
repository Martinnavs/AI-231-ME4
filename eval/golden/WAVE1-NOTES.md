# Golden wave 1 notes (24 rows, stand-in files only)

File: `eval/golden/questions_wave1.jsonl`, ids `gld-w1-001..024`, all `tier: core`. Wave 2 covers the synthetic extras.

## Counts
| stratum | rows | easy / medium / hard |
|---|---:|---|
| single_fact | 8 | 2 / 3 / 3 |
| table_lookup | 3 | 1 / 1 / 1 |
| aggregate | 3 | 0 / 1 / 2 |
| user_style | 6 | 1 / 2 / 3 |
| decoy | 3 | 0 / 1 / 2 |
| multi_file_new | 1 | 0 / 0 / 1 |
| total | 24 | 4 / 8 / 12 (50% hard) |

## Verification
- Every `files[].evidence` was machine-checked (whitespace and curly-quote normalized substring) against text extracted with pypdfium2 / zipfile XML (docx) / python-pptx / openpyxl / xlrd / lxml / plain read. 0 failures, all under 200 chars.
- Numeric golds recomputed straight from the files: max CO2 2022 = Canada 14.7839; mean electric 2022 (xlsx, 30 rows) = 4343.9853; Ethiopia under-5 2020 to 2021 = +36.699%; Korea 2018 = 11317.9479.
- Note: `python-docx` is not installed in the venv, so docx text came from `word/document.xml` (`w:t` runs joined per paragraph). Table evidence uses ` | ` as the cell joiner (my extractor); the real `verify_golden.py` must use the same joiner or the xls/xlsx evidence strings need re-normalizing.
- No file under `~/AI-231-ME4*/out`, run/score/judge/verify/baseline files, `multifile_dev`, `me4_rep40.jsonl` or `dev_combos.jsonl` was read.

## Decoy absence searches (all 385 extracted texts plus odt and eml; csv, xlsx, xls, json, docx, pptx, pdf, html, md, txt)
Python regex over the extracted-text cache (case-insensitive):
- gld-w1-021 (Nigeria CO2 2023): co2_per_capita csv/xlsx/xls headers stop at 2022; raw json has 30 rows for each date 2012..2022 and no `"date":"2023"`. Grepping `Nigeria` lines containing `2023` only hits single-line json files by digit coincidence (no 2023 observation).
- gld-w1-022 (Quenth alarm level): `grep -i Quenth` hits only `edge/quarterly_site_notes_mixed.pdf`; every `Quenth` sentence there is the maintenance window; every `alarm` sentence is the Zorblat reservoir (43.2 m).
- gld-w1-023 (Wade House tour cost): `Wade House` appears only in the docx and its wiki html twin; patterns `admission`, `ticket`, `tour\b`, `visiting hours`, `opening hours`, `\bfee\b`, `entrance` return 0 hits in either.

## File use (new rows only; none of these files is BLOCKED or at 2 prior uses)
Used twice: `reports/Alexander_Wade_House.docx` (single_fact easy + decoy), `edge/quarterly_site_notes_mixed.pdf` (single_fact + decoy near-miss). All other files used once. Max is 2, under the cap of 3, and prior final_set uses: `data/worldbank/xlsx/under5_mortality.xlsx` had 1 prior (now 2 total). No Panchalimedu, Neuqu_n, population/gdp/life_expectancy/internet/adult_literacy files touched.
Format twins noted in each row's `duplicates` or `notes` (wiki html twins of docx/pptx/txt; csv/xlsx/xls/json twins of the World Bank series).

## Weak spots
- Two rows share a file with a sibling in another stratum (Wade House, quarterly site notes); that correlates them slightly.
- Aggregate rows list one anchor evidence snippet; the gold needs the full 2022 column (30 rows), recorded in `calc` and `locator`.
- gld-w1-020 (Unicode block, 250) evidence is infobox text concatenated by lxml (`Assigned250 code points`); fragile if the verifier extracts html differently.
- Firestone page has a capacity conflict (4.8 MW vs 64 MW); deliberately not asked. A conflicting-version multi_file_new row was not found (twin docs agree), so the multi_file_new row is the three-README synthesis (alpha/beta/gamma): easy to phrase but all three evidence files tiny and in `edge/`.
- single_fact table-far-from-header case is a PDF table (Table 2 of the voice-agent paper); no negation-only row was written (McAneny "all off the bench" is used inside user_style).
- No `.pptx` evidence in any row other than Ben Gulbranson; no csv-only single_fact.
