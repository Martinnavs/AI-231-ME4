# CI Gate Report — sf-b

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-05T00:24:17+00:00
- **Git SHA:** `d14b7890ef22`
- **Stage:** `questions` | **Answerer:** `openrouter` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1,DOC_EXPORT=1,DOC_HARD_RECAP=1,DOC_ZERO_EVIDENCE=1,DOC_DOCWEB=1,DOC_TRUSTED_SOURCES=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 6/6 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 50.0% (exact path match 50.0%; twins credited) (acc when right file: 0.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.8333 (max 0.12), hygiene_violations=1
- **Latency & cost:** p50=5.739s, p95=54.477s, tokens_in=290742, tokens_out=25063, usd=$0.1499
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-sf/pipeline/.venv/bin/python` (exit=0, wall_s=124.196)
- **Bridge (ticket 386):** entered=0/6 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `open` | 6 | 0 | 5 | 1 | 0.0% | 50.0% | 0.8333 | 0/0 |

