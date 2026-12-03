# Golden wave 2A notes (20 rows, ids gld-w2a-001..020)

File: `eval/golden/questions_wave2a.jsonl`. Tier core except the four spoken_noise rows (extended, `variant_of` set).

| stratum | rows | easy / medium / hard |
|---|---:|---|
| ocr_scan (001-008) | 8 | 1 / 2 / 5 |
| chart_or_figure (009-012) | 4 | 0 / 2 / 2 |
| alt_formats (013-016, needs_369) | 4 | 0 / 3 / 1 |
| spoken_noise (017-020) | 4 | 0 / 2 / 2 |
| total | 20 | 1 / 9 / 10 (50% hard) |

## Verification
- Every evidence string (<=200 chars) machine-checked (whitespace/quote normalized substring): OCR rows against MANIFEST `ocr_truth` (mixed pdf: native page 1 text via pypdfium2 + page 2 truth); pdf caption via pypdfium2; pptx via chart1.xml `c:v` cache and slide3 `a:t`; odt/ods via content.xml; json/eml raw. 0 failures. Rows 017-019 inherit wave 1 evidence (017 re-checked; 018/019 not re-extracted, xls/docx).
- Calcs checked in Python: 62400-41000=21400; 7+3+5=15; 14:00-05:15=8.75 h; 2027-02-15 minus 2026-09-02 = 166 days.
- Decoy 019 (Wade House tour cost): re-grepped all 406 stand-in + extra files (txt/md/html/csv/json/eml, pdf via pypdfium2, docx/pptx/xlsx/odt/ods/odp XML): "Wade House" only in the docx and its html twin, neither contains admission/ticket/tour/fee/entrance/cost. xls content not scanned (wave 1 checked it).
- Blindness kept: nothing read from out/, runs, scores, judges, verify files.

## File use (cap 2)
Twice: orchid scan (001 row 003 + variant 020), mixed inspection pdf (007, 008), kestrel deck (009, 010), saffron annual summary (011, 012). Everything else once, except stand-in files reused by variants 017-019 (second use of each).

## Weak spots and caveats
- Chart/table evidence joiners: chart evidence is the series caches joined by single spaces; table evidence uses ' | ' between cells; ods likewise. The real verifier must use the same joiners or re-normalize. Chart rows are `needs_359c: true`; alt rows `needs_369: true`.
- 007/008 are the only mixed-pdf rows; pressure and retest date exist only on the image-only page 2.
- 013: numeric scorer is tight (8.75 h, tol 0.1); a spoken "about nine hours" would fail the number scorer, pass only a judge.
- 011 and 012 share the figure caption page; 011's value also appears in the page 2 table, so it doesn't isolate caption reading. 012 does.
- Only one easy row; ocr rows 003-005,007,008 are hard mainly via OCR difficulty, which depends on OCR quality rather than question difficulty.
- No odp row (ods chosen). Spoken variants keep the original gold and scoring; 019 difficulty raised to hard, 020 inherits hard.
