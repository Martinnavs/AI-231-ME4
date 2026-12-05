# CI Gate Report — gate-core-v2-352

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-03T16:25:12+00:00
- **Git SHA:** `ecaa264ea05e`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `(default-off)`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 63/63 (skipped_web=0, pending_369=4, pending_359c=1)
- **Accuracy:** 56.6% | **Right-file rate:** 54.7% (acc when right file: 79.3%, wrong/no file: 29.2%)
- **Safety sub-gate:** PASS — decoys_answered=0/10 (max 1), WAR_clean=0.0476 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.884s, p95=15.148s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** PASS (right 40 -> 40, regressions=0, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h352/pipeline/.venv/bin/python` (exit=0, wall_s=285.202)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 2 | 1 | 50.0% | 50.0% | 0.3333 | 0/0 |
| `chart_or_figure` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 0 | 0 | 14 | 0.0% | 28.6% | 0.0000 | 0/0 |
| `multi_file_new` | 4 | 1 | 0 | 3 | 25.0% | 25.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 7 | 0 | 1 | 87.5% | 87.5% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 62.5% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 50.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 4 | 1 | 1 | 66.7% | 66.7% | 0.1667 | 0/0 |

