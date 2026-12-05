# CI Gate Report — v10-hard

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T20:21:37+00:00
- **Git SHA:** `07aff7b573f5`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_ANALYZE_V2=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 1/1 (skipped_web=2, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 100.0% (exact path match 100.0%; twins credited) (acc when right file: 0.0%, wrong/no file: n/a)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=1.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=0.343s, p95=0.343s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414a/pipeline/.venv/bin/python` (exit=0, wall_s=4.473)
- **Bridge (ticket 386):** entered=0/1 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `open` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

