# CI Gate Report — base-vague

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T08:31:33+00:00
- **Git SHA:** `0ee5b15bd574`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 20/20 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 31.2% | **Right-file rate:** 31.2% (exact path match 31.2%; twins credited) (acc when right file: 100.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/4 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.356s, p95=14.324s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=101.268)
- **Bridge (ticket 386):** entered=0/20 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `vague_decoy` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `vague_followup` | 2 | 1 | 0 | 1 | 50.0% | 50.0% | 0.0000 | 0/0 |
| `vague_multi` | 6 | 0 | 0 | 6 | 0.0% | 0.0% | 0.0000 | 0/0 |
| `vague_single` | 8 | 4 | 0 | 4 | 50.0% | 50.0% | 0.0000 | 0/0 |

