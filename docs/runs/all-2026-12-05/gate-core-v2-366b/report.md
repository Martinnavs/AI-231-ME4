# CI Gate Report — gate-core-v2-366b

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-03T21:58:26+00:00
- **Git SHA:** `e17cb65f2da7`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_LOOP=1,DOC_LOOP_FORCE=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 24/24 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 94.4% | **Right-file rate:** 66.7% (acc when right file: 91.7%, wrong/no file: 100.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/6 (max 1), WAR_clean=0.0417 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.109s, p95=5.278s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** PASS (right 22 -> 23, regressions=0, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h366/pipeline/.venv/bin/python` (exit=0, wall_s=84.612)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 62.5% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 50.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 5 | 1 | 0 | 83.3% | 83.3% | 0.1667 | 0/0 |

