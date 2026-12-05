# CI Gate Report — gate-gem-diag6

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T03:38:27+00:00
- **Git SHA:** `c4d436156fd7`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 6/6 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 33.3% | **Right-file rate:** 33.3% (exact path match 16.7%; twins credited) (acc when right file: 100.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=4.077s, p95=9.029s, tokens_in=48914, tokens_out=613, usd=$0.0162
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=34.915)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 4 | 1 | 0 | 3 | 25.0% | 25.0% | 0.0000 | 0/0 |
| `spoken_noise` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |

