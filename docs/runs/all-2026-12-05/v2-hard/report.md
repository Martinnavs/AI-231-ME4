# CI Gate Report — v2-hard

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T14:18:44+00:00
- **Git SHA:** `a00630de91bd`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_ANALYZE_V2=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 4/4 (skipped_web=2, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 25.0% (exact path match 25.0%; twins credited) (acc when right file: 0.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.5000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=4.149s, p95=12.759s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414a/pipeline/.venv/bin/python` (exit=0, wall_s=27.389)
- **Bridge (ticket 386):** entered=0/4 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `open` | 4 | 0 | 2 | 2 | 0.0% | 25.0% | 0.5000 | 0/0 |

