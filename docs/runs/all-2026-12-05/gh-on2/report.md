# CI Gate Report — gh-on2

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T22:49:41+00:00
- **Git SHA:** `884f1c48d5c1`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 27/27 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 13.6% | **Right-file rate:** 77.3% (exact path match 77.3%; twins credited) (acc when right file: 17.6%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=1/5 (max 1), WAR_clean=0.5556 (max 0.12), hygiene_violations=1
- **Latency & cost:** p50=3.234s, p95=18.934s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=151.455)
- **Bridge (ticket 386):** entered=0/27 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gen_anomaly` | 2 | 0 | 2 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `gen_compare` | 2 | 0 | 1 | 1 | 0.0% | 50.0% | 0.5000 | 0/0 |
| `gen_conflict` | 4 | 0 | 4 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `gen_decoy` | 5 | 4 | 1 | 0 | n/a | n/a | 0.2000 | 1/5 |
| `gen_expiry` | 5 | 2 | 1 | 2 | 40.0% | 60.0% | 0.2000 | 0/0 |
| `gen_fillsheet` | 2 | 0 | 2 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `gen_lookup` | 6 | 1 | 4 | 1 | 16.7% | 83.3% | 0.6667 | 0/0 |
| `gen_simulation` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |

