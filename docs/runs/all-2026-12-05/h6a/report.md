# CI Gate Report — h6a

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T21:46:57+00:00
- **Git SHA:** `2234cc00180a`
- **Stage:** `questions` | **Answerer:** `openrouter` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 1/1 (skipped_web=4, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 0.0% (exact path match 0.0%; twins credited) (acc when right file: n/a, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=16.993s, p95=16.993s, tokens_in=58498, tokens_out=2452, usd=$0.0237
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414d/pipeline/.venv/bin/python` (exit=0, wall_s=21.253)
- **Bridge (ticket 386):** entered=0/1 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `agentic_fill_sheet` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |

