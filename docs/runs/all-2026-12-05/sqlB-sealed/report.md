# CI Gate Report — sqlB-sealed

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T09:24:24+00:00
- **Git SHA:** `fa2a4fb7ecdf`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_INTENT_COUNTS=1,DOC_TRUNC_GUARD=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 25/25 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 42.9% | **Right-file rate:** 52.4% (exact path match 52.4%; twins credited) (acc when right file: 81.8%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/4 (max 1), WAR_clean=0.0800 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=7.65s, p95=14.399s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=202.638)
- **Bridge (ticket 386):** entered=0/25 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 1 | 1 | 4 | 16.7% | 33.3% | 0.1667 | 0/0 |
| `comparison` | 4 | 1 | 0 | 3 | 25.0% | 25.0% | 0.0000 | 0/0 |
| `decoy` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `diagram` | 3 | 2 | 0 | 1 | 66.7% | 66.7% | 0.0000 | 0/0 |
| `doc` | 3 | 2 | 1 | 0 | 66.7% | 100.0% | 0.3333 | 0/0 |
| `lookup` | 5 | 3 | 0 | 2 | 60.0% | 60.0% | 0.0000 | 0/0 |

