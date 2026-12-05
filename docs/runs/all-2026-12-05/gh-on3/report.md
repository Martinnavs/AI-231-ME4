# CI Gate Report — gh-on3

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T23:09:05+00:00
- **Git SHA:** `b0e97a6cff5e`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 27/27 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 18.2% | **Right-file rate:** 68.2% (exact path match 68.2%; twins credited) (acc when right file: 26.7%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/5 (max 1), WAR_clean=0.4074 (max 0.12), hygiene_violations=1
- **Latency & cost:** p50=5.643s, p95=17.595s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=195.605)
- **Bridge (ticket 386):** entered=0/27 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gen_anomaly` | 2 | 0 | 2 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `gen_compare` | 2 | 0 | 1 | 1 | 0.0% | 50.0% | 0.5000 | 0/0 |
| `gen_conflict` | 4 | 0 | 4 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `gen_decoy` | 5 | 5 | 0 | 0 | n/a | n/a | 0.0000 | 0/5 |
| `gen_expiry` | 5 | 2 | 1 | 2 | 40.0% | 60.0% | 0.2000 | 0/0 |
| `gen_fillsheet` | 2 | 0 | 2 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `gen_lookup` | 6 | 2 | 1 | 3 | 33.3% | 50.0% | 0.1667 | 0/0 |
| `gen_simulation` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |

