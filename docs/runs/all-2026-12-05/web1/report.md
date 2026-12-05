# CI Gate Report — web1

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T21:20:50+00:00
- **Git SHA:** `52f2565f4d63`
- **Stage:** `questions` | **Answerer:** `openrouter` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1,DOC_DOCWEB=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 4/4 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 50.0% (exact path match 50.0%; twins credited) (acc when right file: 0.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.7500 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=12.639s, p95=21.606s, tokens_in=63537, tokens_out=4105, usd=$0.0293
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h414d/pipeline/.venv/bin/python` (exit=0, wall_s=51.684)
- **Bridge (ticket 386):** entered=0/4 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `docweb_analog` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `docweb_curriculum_fit` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |
| `docweb_org_transform` | 1 | 0 | 1 | 0 | 0.0% | 0.0% | 1.0000 | 0/0 |
| `docweb_srp_advice` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

