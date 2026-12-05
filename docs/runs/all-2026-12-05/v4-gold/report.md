# CI Gate Report — v4-gold

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T15:00:57+00:00
- **Git SHA:** `f85f19465c22`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_ANALYZE_V2=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 84.6% | **Right-file rate:** 89.2% (exact path match 66.1%; twins credited) (acc when right file: 93.1%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/11 (max 1), WAR_clean=0.0526 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.518s, p95=14.335s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** FAIL (right 70 -> 66, regressions=4, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414a/pipeline/.venv/bin/python` (exit=0, wall_s=373.083)
- **Bridge (ticket 386):** entered=4/76 rows, verified=3, stop reasons: bridge_quote_unverified=1, verified=3 (extra p50=5.761s, p95=8.651s)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 2 | 1 | 50.0% | 83.3% | 0.3333 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `followup` | 4 | 4 | 0 | 0 | 100.0% | 75.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 14 | 9 | 2 | 3 | 64.3% | 78.6% | 0.1429 | 0/0 |
| `multi_file_new` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 3 | 0 | 1 | 66.7% | 66.7% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 5 | 0 | 1 | 83.3% | 83.3% | 0.0000 | 0/0 |

