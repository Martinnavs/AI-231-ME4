# CI Gate Report — gate-full-off

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T02:27:35+00:00
- **Git SHA:** `6a72b957e74a`
- **Stage:** `all` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `(default-off)`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: parse
- **Status:** PASS
- **Files:** copied=406, checked=406, passed=406, failed=0, symlinks=0
- **Performance:** wall_s=194.378s, peak_rss=837.5 MB
- **Pending exclusions:** 369=0, 359c=0
- **Warm re-ingest:** PASS
- **Interrupted OCR resume:** PASS

## Stage: ocr
- **Status:** PASS
- **Engines:** RapidOCR=available, Tesseract=SKIPPED (binary absent)
- **Pages with no text:** 2

| File | Metric | CER | Max CER | Strict CER | CER-F | CER-UF | Num Recall | Must Contain | Pass |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `extra/scans/brambleton_fares_table_scan.pdf` | cer_uf | 0.0000 | 0.1200 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 4/4 | PASS |
| `extra/scans/harbor_cafe_receipt.jpg` | cer_f | 0.0000 | 0.1500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 6/6 | PASS |
| `extra/scans/kestrel_grant_clean.pdf` | cer_f | 0.0000 | 0.0500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 5/5 | PASS |
| `extra/scans/mixed_inspection_report.pdf` | cer_f | 0.0000 | 0.0500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 4/4 | PASS |
| `extra/scans/orchid_notice_lowcontrast.pdf` | cer_f | 0.0000 | 0.2500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 4/4 | PASS |
| `extra/scans/saffron_bulletin_twocol.pdf` | cer_uf | 0.0000 | 0.1200 | 0.4396 | 0.4396 | 0.0000 | 1.00 | 4/4 | PASS |
| `extra/scans/vespera_memo_noisy.pdf` | cer_f | 0.0000 | 0.1500 | 0.0000 | 0.0000 | 0.0000 | 1.00 | 4/4 | PASS |

## Stage: questions
- **Status:** PASS
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 61.5% | **Right-file rate:** 80.0% (exact path match 58.5%; twins credited) (acc when right file: 75.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/11 (max 1), WAR_clean=0.0395 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.626s, p95=8.253s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=194.208)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 2 | 1 | 50.0% | 83.3% | 0.3333 | 0/0 |
| `alt_formats` | 4 | 3 | 0 | 1 | 75.0% | 75.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `followup` | 4 | 4 | 0 | 0 | 100.0% | 75.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 14 | 0 | 0 | 14 | 0.0% | 71.4% | 0.0000 | 0/0 |
| `multi_file_new` | 4 | 1 | 0 | 3 | 25.0% | 25.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 7 | 0 | 1 | 87.5% | 87.5% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 3 | 0 | 1 | 66.7% | 66.7% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 4 | 1 | 1 | 66.7% | 83.3% | 0.1667 | 0/0 |

