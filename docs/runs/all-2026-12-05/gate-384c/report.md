# CI Gate Report — gate-384c

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T01:33:00+00:00
- **Git SHA:** `47df752e7a98`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 68/68 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 82.8% | **Right-file rate:** 96.5% (exact path match 67.2%; twins credited) (acc when right file: 85.7%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/10 (max 1), WAR_clean=0.1176 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.814s, p95=26.179s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** PASS (right 52 -> 58, regressions=0, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h384/pipeline/.venv/bin/python` (exit=0, wall_s=479.412)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 4 | 1 | 1 | 66.7% | 83.3% | 0.1667 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 8 | 5 | 1 | 57.1% | 92.9% | 0.3571 | 0/0 |
| `multi_file_new` | 4 | 3 | 1 | 0 | 75.0% | 100.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 5 | 1 | 0 | 83.3% | 100.0% | 0.1667 | 0/0 |

