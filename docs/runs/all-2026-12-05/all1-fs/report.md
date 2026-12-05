# CI Gate Report — all1-fs

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T21:11:14+00:00
- **Git SHA:** `1683f1848107`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 7/7 (skipped_web=4, pending_369=0, pending_359c=0)
- **Accuracy:** 57.1% | **Right-file rate:** 85.7% (exact path match 85.7%; twins credited) (acc when right file: 66.7%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.2857 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=9.932s, p95=10.955s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414d/pipeline/.venv/bin/python` (exit=0, wall_s=64.215)
- **Bridge (ticket 386):** entered=0/7 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `formula_sheet` | 7 | 4 | 2 | 1 | 57.1% | 85.7% | 0.2857 | 0/0 |

