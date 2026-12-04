# vague_blind set (20 rows, vag-001..020)

Written from the corpus files only (`out/gate-full-off/corpus/`) plus the row schema of `eval/golden/questions_wave1.jsonl` (first 3 rows and the decoy rows) and WAVE1-NOTES.md. No evaluation output, gate report, run file, EVAL doc or ticket was read; no model was run. Questions are short spoken-style, no file names or column names. Gold values were computed from the files (arithmetic in `calc`/`notes`); text evidence was checked as a verbatim substring for md/csv/json/eml files (xlsx/pdf/docx evidence read via openpyxl/pypdfium2/XML). Strata: vague_single 8, vague_multi 6, vague_decoy 4, vague_followup 2. Follow-up rows hold both turns in `turns`; `question` joins them with " || ". Default year for "these days/latest" is the last column (2022); "last year" = 2025.

| id | stratum | files | intended interpretation |
|---|---|---|---|
| 001 | single | extra/sheets/kestrel_sensor_readings.csv | battery_pct in last logged row = 81 |
| 002 | single | extra/alt/saffron_alerts.json | wind_cutoff_kmh = 72 |
| 003 | single | extra/docs/saffron_annual_summary.pdf | Spring clear nights = 188 |
| 004 | single | notes/Merrill_Elam.md | first firm founded 1984 |
| 005 | single | extra/sheets/brambleton_ridership.xlsx | Airport Link 2025 = 250.8 thousand |
| 006 | single | extra/docs/vespera_safety_handbook.docx | methanol bay limit 30 L |
| 007 | single | papers/cs-RO/arxiv_2611.34764v1.pdf | scan reduction 45.05% |
| 008 | single | data/worldbank/csv/life_expectancy.csv | Japan 2022 = 83.996 |
| 009 | multi | extra/policies 2024 + 2025 revised | approval threshold 750-500 = 250 |
| 010 | multi | gdp_current_usd + population_total (Japan) | GDP/pop 2022 = 35,548 USD |
| 011 | multi | notes/Blonay.md + notes/East_Gojjam_Zone.md | Blonay 385.8/km2 > 167.94 |
| 012 | multi | internet_users_pct + population_total | Nigeria 87.36M online vs Ethiopia 22.55M |
| 013 | multi | co2_per_capita + population_total (Canada) | 14.7839 t x 38,950,132 = 575.8 Mt |
| 014 | multi | extra/policies 2024 + 2025 revised | 100 mi: 70 - 62 = 8 USD |
| 015 | decoy | kestrel_sensor_readings.csv | no wind column (wave height only) |
| 016 | decoy | extra/alt/brambleton_dispatch.eml | no return date for Line 4 |
| 017 | decoy | data/worldbank/csv (all series) | no unemployment series |
| 018 | decoy | extra/policies/*.md | no hotel/lodging cap |
| 019 | followup | life_expectancy.csv | India 71.698; "that" = life expectancy, Nigeria 54.079 |
| 020 | followup | saffron_annual_summary.pdf | winter 214; "that" = winter clear nights; summer 142 (72 fewer) |

## Doubts
- 007: "that robot navigation approach" is vague; other robot papers exist, and the paper has other percentages (43.91, 11.58).
- 011: relies on mixed years (Blonay 2020 pop / 2009 area vs stated 2012 density); "Ethiopian zone" assumed unique to East Gojjam.
- 004, 005: "last year"/"first firm" interpretations as stated above.
- 014: assumes the revised 2025 rate is "now". 009/014 share both policy files.
- 015-018 decoys: absence confirmed by grep over the named files only, not every corpus file (a .rag_cache dir inside the corpus was ignored).
- 020: either 142 or the 72 gap is an acceptable answer to turn 2.
- No OCR scan PDFs (extra/scans) were used since text could not be extracted without OCR.
