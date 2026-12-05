# CI Gate Report — gem-final

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T12:37:45+00:00
- **Git SHA:** `a2a2143036d8`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 29/29 (skipped_web=2, pending_369=0, pending_359c=0)
- **Accuracy:** 68.0% | **Right-file rate:** 84.0% (exact path match 84.0%; twins credited) (acc when right file: 76.2%, wrong/no file: 25.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/4 (max 1), WAR_clean=0.1379 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=4.192s, p95=12.987s, tokens_in=1062059, tokens_out=4656, usd=$0.3303
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=167.759)
- **Bridge (ticket 386):** entered=0/29 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 6 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `comparison` | 4 | 2 | 0 | 2 | 50.0% | 50.0% | 0.0000 | 0/0 |
| `decoy` | 4 | 3 | 0 | 1 | n/a | n/a | 0.0000 | 0/4 |
| `diagram` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `doc` | 3 | 2 | 1 | 0 | 66.7% | 100.0% | 0.3333 | 0/0 |
| `lookup` | 5 | 4 | 0 | 1 | 80.0% | 80.0% | 0.0000 | 0/0 |
| `open` | 4 | 0 | 3 | 0 | 0.0% | 75.0% | 0.7500 | 0/0 |

