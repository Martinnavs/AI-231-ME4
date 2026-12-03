# Golden wave 2B notes (17 rows, synthetic extras)

File: `eval/golden/questions_wave2b.jsonl`, ids `gld-w2b-001..017`. 12 rows tier core; 5 followups tier extended.

| stratum | rows | easy / medium / hard |
|---|---:|---|
| table_lookup | 3 | 1 / 1 / 1 |
| aggregate | 3 | 0 / 1 / 2 |
| multi_file_new | 3 | 0 / 1 / 2 |
| decoy | 3 | 0 / 0 / 3 |
| followup | 5 | 0 / 3 / 2 |
| total | 17 | 1 / 6 / 10 (59% hard) |

## Verification
- All 21 evidence snippets (<=200 chars) machine-checked (whitespace/quote-normalized, case-insensitive substring) against text extracted from the real extras (openpyxl, docx XML, pypdfium2, plain read). 0 failures.
- Joiners: xlsx and docx table evidence uses ` | ` between cells (same as wave 1). The docx header row is split one character per cell/paragraph, so evidence quotes data rows only.
- Math checked in Python: 2025 total = 2507.4 (2024 total 2170.5); largest pct growth North Dock 18.4% (University 17.9% runner-up; Central Terminal only 11.6%); mean temp_C over 18 rows = 276.4/18 = 15.3556; (68-55)*5 = 65; 0.70-0.62 = 0.08.
- Decoy absence (413 extracted texts: stand-in corpus, all extras incl. odt/ods/odp/eml/json/pptx, ocr_ground_truth): `B-10` 0 hits (B-13 hits only `depot_roster.xls`, unrelated); pH only in unrelated arxiv text and the cafe receipt OCR (no Kestrel/buoy context; buoy log header has no pH column); Saffron has only the 2025 summary, `winter 2024` hits only a Romanian football html.

## Weak spots / caveats
- File reuse exceeds the brief's cap of 2 (verify_golden cap is 3 per new row set): rows per file are brambleton_ridership 4, kestrel csv 4, travel_2025_revised 4, travel_2024 3, vespera docx 3, saffron pdf 1. Only 5 non-alt, non-chart, non-scan extras exist, so 17 rows could not fit under 2 each; one slot could be reassigned to the Saffron pdf or alt formats if another writer has spare capacity.
- Followups: `question` is the final turn; gold and files apply to the final turn only. Row 017 has no files and `must_not_cite_files: true` (non-document pivot, answer 132). Its first two turns use Saffron winter/spring clear nights (214, 188) but are not graded.
- gld-w2b-001 and 002 are easy/medium and lookups are thin on distractors by construction (small synthetic files).
- Multi-file rows 009/010 rely on arithmetic; accept both "8 cents" and "0.08". Row 008 scores via an entity+number (750) with match "2025"; a judge should also check the superseded-edition framing.
- `calc` is plain text (not a gold_calc.py fn name); someone must port it if verify_golden requires functions.
- No files, tools, or paths from out/, run/score/judge/verify files were read.
