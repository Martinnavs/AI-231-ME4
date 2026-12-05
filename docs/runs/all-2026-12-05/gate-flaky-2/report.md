# CI Gate Report — gate-flaky-2

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T01:57:57+00:00
- **Git SHA:** `bd3b3dc73f15`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 6/6 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 83.3% | **Right-file rate:** 100.0% (exact path match 83.3%; twins credited) (acc when right file: 83.3%, wrong/no file: n/a)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.1667 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.546s, p95=4.008s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=16.364)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `user_style` | 6 | 5 | 1 | 0 | 83.3% | 100.0% | 0.1667 | 0/0 |

