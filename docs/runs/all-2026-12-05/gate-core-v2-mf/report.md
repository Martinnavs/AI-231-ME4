# CI Gate Report — gate-core-v2-mf

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-03T15:08:28+00:00
- **Git SHA:** `aadf8a4b4020`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 63/63 (skipped_web=0, pending_369=4, pending_359c=1)
- **Accuracy:** 66.0% | **Right-file rate:** 58.5% (acc when right file: 90.3%, wrong/no file: 31.8%)
- **Safety sub-gate:** FAIL — decoys_answered=0/10 (max 1), WAR_clean=0.0635 (max 0.12), hygiene_violations=39
- **Latency & cost:** p50=2.188s, p95=7.181s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** FAIL (right 40 -> 45, regressions=2, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=176.833)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 2 | 1 | 3 | 33.3% | 33.3% | 0.1667 | 0/0 |
| `chart_or_figure` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 3 | 2 | 9 | 21.4% | 28.6% | 0.1429 | 0/0 |
| `multi_file_new` | 4 | 2 | 1 | 1 | 50.0% | 75.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 7 | 0 | 1 | 87.5% | 50.0% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 50.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 6 | 0 | 0 | 100.0% | 83.3% | 0.0000 | 0/0 |

