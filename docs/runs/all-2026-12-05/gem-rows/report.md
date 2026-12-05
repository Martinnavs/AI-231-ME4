# CI Gate Report — gem-rows

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T12:21:10+00:00
- **Git SHA:** `b334bbc8e48c`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 5/5 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 20.0% | **Right-file rate:** 80.0% (exact path match 80.0%; twins credited) (acc when right file: 25.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.6000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=8.481s, p95=9.57s, tokens_in=272505, tokens_out=1418, usd=$0.0853
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=41.514)
- **Bridge (ticket 386):** entered=0/5 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 3 | 1 | 1 | 1 | 33.3% | 66.7% | 0.3333 | 0/0 |
| `diagram` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `doc` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

