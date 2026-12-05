# CI Gate Report — upd-gem-v

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T23:08:27+00:00
- **Git SHA:** `b0e97a6cff5e`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 4/4 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 25.0% | **Right-file rate:** 100.0% (exact path match 100.0%; twins credited) (acc when right file: 25.0%, wrong/no file: n/a)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.7500 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.389s, p95=1.662s, tokens_in=16279, tokens_out=378, usd=$0.0058
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=9.451)
- **Bridge (ticket 386):** entered=0/4 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `deck_people` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `deck_table` | 2 | 1 | 1 | 0 | 50.0% | 100.0% | 0.5000 | 0/0 |
| `deck_text` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

