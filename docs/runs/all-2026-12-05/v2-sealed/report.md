# CI Gate Report — v2-sealed

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T14:22:09+00:00
- **Git SHA:** `a00630de91bd`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_ANALYZE_V2=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 25/25 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 61.9% | **Right-file rate:** 71.4% (exact path match 71.4%; twins credited) (acc when right file: 80.0%, wrong/no file: 16.7%)
- **Safety sub-gate:** FAIL — decoys_answered=0/4 (max 1), WAR_clean=0.2000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.702s, p95=10.283s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414a/pipeline/.venv/bin/python` (exit=0, wall_s=92.173)
- **Bridge (ticket 386):** entered=0/25 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 4 | 2 | 0 | 66.7% | 83.3% | 0.3333 | 0/0 |
| `comparison` | 4 | 2 | 0 | 2 | 50.0% | 75.0% | 0.0000 | 0/0 |
| `decoy` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `diagram` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `doc` | 3 | 1 | 2 | 0 | 33.3% | 33.3% | 0.6667 | 0/0 |
| `lookup` | 5 | 3 | 1 | 1 | 60.0% | 60.0% | 0.2000 | 0/0 |

