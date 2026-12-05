# CI Gate Report — cmp-sealed

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T12:56:28+00:00
- **Git SHA:** `53354856e8e9`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_INTENT_COMPARE=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 25/25 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 76.2% | **Right-file rate:** 81.0% (exact path match 81.0%; twins credited) (acc when right file: 94.1%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/4 (max 1), WAR_clean=0.0400 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=4.572s, p95=14.317s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h415/pipeline/.venv/bin/python` (exit=0, wall_s=177.724)
- **Bridge (ticket 386):** entered=0/25 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 6 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `comparison` | 4 | 1 | 0 | 3 | 25.0% | 25.0% | 0.0000 | 0/0 |
| `decoy` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `diagram` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `doc` | 3 | 2 | 1 | 0 | 66.7% | 100.0% | 0.3333 | 0/0 |
| `lookup` | 5 | 4 | 0 | 1 | 80.0% | 80.0% | 0.0000 | 0/0 |

