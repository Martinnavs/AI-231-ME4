# CI Gate Report — v4-hrd

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T14:49:44+00:00
- **Git SHA:** `f85f19465c22`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_ANALYZE_V2=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 1/1 (skipped_web=4, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 0.0% (exact path match 0.0%; twins credited) (acc when right file: n/a, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=14.535s, p95=14.535s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414a/pipeline/.venv/bin/python` (exit=0, wall_s=24.171)
- **Bridge (ticket 386):** entered=0/1 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `docs_compare` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |

