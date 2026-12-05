# CI Gate Report — all2-sealed

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T21:18:08+00:00
- **Git SHA:** `9983c40d677f`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 25/25 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 95.2% | **Right-file rate:** 95.2% (exact path match 95.2%; twins credited) (acc when right file: 100.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/4 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=3.487s, p95=14.265s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414d/pipeline/.venv/bin/python` (exit=0, wall_s=223.429)
- **Bridge (ticket 386):** entered=0/25 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 6 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `comparison` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `diagram` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `doc` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `lookup` | 5 | 4 | 0 | 1 | 80.0% | 80.0% | 0.0000 | 0/0 |

