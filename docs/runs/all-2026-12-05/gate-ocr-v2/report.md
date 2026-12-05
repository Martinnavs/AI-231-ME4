# CI Gate Report — gate-ocr-v2

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-03T10:15:53+00:00
- **Git SHA:** `a277ea048107`
- **Stage:** `ocr` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `(default-off)`
- **Pi limits:** `off` — pi-limits disabled via --pi-limits off
- **Manifest seal:** `verified`

## Stage: ocr
- **Status:** FAIL
- **Engines:** RapidOCR=available, Tesseract=SKIPPED (binary absent)
- **Pages with no text:** 2

| File | Metric | CER | Max CER | Strict CER | CER-F | CER-UF | Num Recall | Must Contain | Pass |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `extra/scans/brambleton_fares_table_scan.pdf` | cer_uf | 0.0000 | 0.1200 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 4/4 | PASS |
| `extra/scans/harbor_cafe_receipt.jpg` | cer_f | 0.0000 | 0.1500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 6/6 | PASS |
| `extra/scans/kestrel_grant_clean.pdf` | cer_f | 0.0000 | 0.0500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 5/5 | PASS |
| `extra/scans/mixed_inspection_report.pdf` | cer_f | 1.0000 | 0.0500 | 1.0000 | 1.0000 | 1.0000 | 1.00 | 4/4 | FAIL |
| `extra/scans/orchid_notice_lowcontrast.pdf` | cer_f | 0.0000 | 0.2500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 4/4 | PASS |
| `extra/scans/saffron_bulletin_twocol.pdf` | cer_uf | 0.0000 | 0.1200 | 0.4396 | 0.4396 | 0.0000 | 1.00 | 4/4 | PASS |
| `extra/scans/vespera_memo_noisy.pdf` | cer_f | 0.0000 | 0.1500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 4/4 | PASS |

