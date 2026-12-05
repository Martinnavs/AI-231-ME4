# CI Gate Report — gate-b10-loop5

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T01:41:47+00:00
- **Git SHA:** `05c101a49981`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 68/68 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 75.9% | **Right-file rate:** 87.9% (exact path match 65.5%; twins credited) (acc when right file: 86.3%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/10 (max 1), WAR_clean=0.1029 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.325s, p95=9.257s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** FAIL (right 52 -> 54, regressions=1, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h384/pipeline/.venv/bin/python` (exit=0, wall_s=279.728)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 1 | 2 | 50.0% | 66.7% | 0.1667 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 6 | 4 | 4 | 42.9% | 71.4% | 0.2857 | 0/0 |
| `multi_file_new` | 4 | 3 | 1 | 0 | 75.0% | 100.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 4 | 1 | 1 | 66.7% | 83.3% | 0.1667 | 0/0 |

