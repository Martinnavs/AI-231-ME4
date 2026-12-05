# CI Gate Report — gate-core-v2-m-rep

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-03T20:46:41+00:00
- **Git SHA:** `ec9fcfa28b71`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 68/68 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 67.2% | **Right-file rate:** 60.3% (acc when right file: 91.4%, wrong/no file: 30.4%)
- **Safety sub-gate:** PASS — decoys_answered=0/10 (max 1), WAR_clean=0.1029 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.383s, p95=11.232s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** PASS (right 40 -> 49, regressions=0, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=270.24)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 2 | 1 | 50.0% | 50.0% | 0.3333 | 0/0 |
| `alt_formats` | 4 | 3 | 0 | 1 | 75.0% | 75.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 3 | 3 | 8 | 21.4% | 21.4% | 0.2143 | 0/0 |
| `multi_file_new` | 4 | 2 | 1 | 1 | 50.0% | 75.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 7 | 0 | 1 | 87.5% | 87.5% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 62.5% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 50.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 5 | 1 | 0 | 83.3% | 83.3% | 0.1667 | 0/0 |

