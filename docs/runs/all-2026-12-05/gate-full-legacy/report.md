# CI Gate Report — gate-full-legacy

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T05:10:47+00:00
- **Git SHA:** `ff2952134d7e`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `legacy` | **Tier:** `all`
- **Flags:** `(default-off)`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 49.2% | **Right-file rate:** 92.3% (exact path match 66.1%; twins credited) (acc when right file: 53.3%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=1/11 (max 1), WAR_clean=0.0263 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.451s, p95=7.547s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=249.672)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 1 | 0 | 5 | 16.7% | 66.7% | 0.0000 | 0/0 |
| `alt_formats` | 4 | 3 | 0 | 1 | 75.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 5 | 1 | 0 | n/a | n/a | 0.1667 | 1/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `followup` | 4 | 1 | 0 | 3 | 25.0% | 75.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 14 | 1 | 1 | 12 | 7.1% | 92.9% | 0.0714 | 0/0 |
| `multi_file_new` | 4 | 2 | 0 | 2 | 50.0% | 100.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 7 | 0 | 1 | 87.5% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 6 | 0 | 2 | 75.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 1 | 0 | 3 | 0.0% | 66.7% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 3 | 0 | 1 | 75.0% | 100.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 4 | 0 | 2 | 66.7% | 100.0% | 0.0000 | 0/0 |

