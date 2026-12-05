# CI Gate Report — post-sealed

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T08:59:02+00:00
- **Git SHA:** `28fe1fdc1072`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 25/25 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 47.6% | **Right-file rate:** 61.9% (exact path match 61.9%; twins credited) (acc when right file: 76.9%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/4 (max 1), WAR_clean=0.0800 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.897s, p95=9.553s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=94.345)
- **Bridge (ticket 386):** entered=0/25 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 1 | 2 | 50.0% | 66.7% | 0.1667 | 0/0 |
| `comparison` | 4 | 1 | 0 | 3 | 25.0% | 50.0% | 0.0000 | 0/0 |
| `decoy` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `diagram` | 3 | 1 | 0 | 2 | 33.3% | 33.3% | 0.0000 | 0/0 |
| `doc` | 3 | 2 | 1 | 0 | 66.7% | 100.0% | 0.3333 | 0/0 |
| `lookup` | 5 | 3 | 0 | 2 | 60.0% | 60.0% | 0.0000 | 0/0 |

