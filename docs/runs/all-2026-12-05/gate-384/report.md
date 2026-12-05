# CI Gate Report — gate-384

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T00:52:18+00:00
- **Git SHA:** `5fd1b846576d`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 68/68 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 70.7% | **Right-file rate:** 79.3% (exact path match 63.8%; twins credited) (acc when right file: 89.1%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/10 (max 1), WAR_clean=0.0735 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=3.934s, p95=10.011s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** FAIL (right 52 -> 49, regressions=6, decoy_regressions=2)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h384/pipeline/.venv/bin/python` (exit=0, wall_s=342.655)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 1 | 2 | 50.0% | 66.7% | 0.1667 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 2 | 0 | 2 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 6 | 2 | 6 | 42.9% | 57.1% | 0.1429 | 0/0 |
| `multi_file_new` | 4 | 3 | 1 | 0 | 75.0% | 100.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 7 | 0 | 1 | 87.5% | 87.5% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 3 | 0 | 1 | 75.0% | 75.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 3 | 1 | 2 | 50.0% | 66.7% | 0.1667 | 0/0 |

