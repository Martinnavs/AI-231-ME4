# CI Gate Report — gate-gem-diag

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T03:30:38+00:00
- **Git SHA:** `c4d436156fd7`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 8/8 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 37.5% | **Right-file rate:** 37.5% (exact path match 37.5%; twins credited) (acc when right file: 100.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=3.58s, p95=5.553s, tokens_in=50510, tokens_out=600, usd=$0.0167
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=35.643)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 2 | 1 | 0 | 0 | 50.0% | 50.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 5 | 1 | 0 | 4 | 20.0% | 20.0% | 0.0000 | 0/0 |
| `spoken_noise` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |

