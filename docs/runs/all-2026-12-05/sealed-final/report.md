# CI Gate Report — sealed-final

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T11:45:28+00:00
- **Git SHA:** `723ca57d52c6`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 29/29 (skipped_web=2, pending_369=0, pending_359c=0)
- **Accuracy:** 56.0% | **Right-file rate:** 64.0% (exact path match 64.0%; twins credited) (acc when right file: 87.5%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/4 (max 1), WAR_clean=0.0345 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=7.068s, p95=14.427s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=216.825)
- **Bridge (ticket 386):** entered=0/29 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 5 | 0 | 1 | 83.3% | 83.3% | 0.0000 | 0/0 |
| `comparison` | 4 | 1 | 0 | 3 | 25.0% | 50.0% | 0.0000 | 0/0 |
| `decoy` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `diagram` | 3 | 2 | 0 | 1 | 66.7% | 66.7% | 0.0000 | 0/0 |
| `doc` | 3 | 2 | 1 | 0 | 66.7% | 100.0% | 0.3333 | 0/0 |
| `lookup` | 5 | 4 | 0 | 1 | 80.0% | 80.0% | 0.0000 | 0/0 |
| `open` | 4 | 0 | 0 | 4 | 0.0% | 0.0% | 0.0000 | 0/0 |

