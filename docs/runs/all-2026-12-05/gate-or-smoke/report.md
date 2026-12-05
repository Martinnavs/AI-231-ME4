# CI Gate Report — gate-or-smoke

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T03:04:23+00:00
- **Git SHA:** `da0aaf4c7834`
- **Stage:** `questions` | **Answerer:** `openrouter` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 3/3 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 33.3% | **Right-file rate:** 33.3% (exact path match 33.3%; twins credited) (acc when right file: 100.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=9.253s, p95=9.255s, tokens_in=30441, tokens_out=923, usd=$0.0114
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=26.156)
- **Limit:** first 3 active rows only

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `multi_file_existing` | 3 | 1 | 0 | 2 | 33.3% | 33.3% | 0.0000 | 0/0 |

