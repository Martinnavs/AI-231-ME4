# CI Gate Report — gate-full-gemini

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T02:55:16+00:00
- **Git SHA:** `824c2705aeb4`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 64.6% | **Right-file rate:** 78.5% (exact path match 61.5%; twins credited) (acc when right file: 80.4%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/11 (max 1), WAR_clean=0.1316 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.975s, p95=6.736s, tokens_in=1493580, tokens_out=7294, usd=$0.4663
- **Baseline:** FAIL (right 62 -> 53, regressions=13, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=217.625)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 1 | 2 | 1 | 16.7% | 50.0% | 0.3333 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 3 | 1 | 0 | 75.0% | 100.0% | 0.2500 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `followup` | 4 | 3 | 1 | 0 | 75.0% | 75.0% | 0.2500 | 0/0 |
| `multi_file_existing` | 14 | 4 | 2 | 7 | 28.6% | 42.9% | 0.1429 | 0/0 |
| `multi_file_new` | 4 | 3 | 1 | 0 | 75.0% | 100.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 7 | 1 | 0 | 87.5% | 100.0% | 0.1250 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 2 | 0 | 2 | 33.3% | 33.3% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 4 | 2 | 0 | 66.7% | 100.0% | 0.3333 | 0/0 |

