# CI Gate Report — gate-all-v2b-mf3

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-03T14:04:36+00:00
- **Git SHA:** `b2c9c19855e5`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1`
- **Pi limits:** `off` — pi-limits disabled via --pi-limits off
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 3/3 (skipped_web=0, pending_369=4, pending_359c=1)
- **Accuracy:** 0.0% | **Right-file rate:** 0.0% (acc when right file: n/a, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.264s, p95=1.493s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=8.44)
- **Limit:** first 3 active rows only

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `multi_file_existing` | 3 | 0 | 0 | 3 | 0.0% | 0.0% | 0.0000 | 0/0 |

