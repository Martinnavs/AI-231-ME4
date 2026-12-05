# CI Gate Report — base-edge

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T08:31:55+00:00
- **Git SHA:** `0ee5b15bd574`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 3/3 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 100.0% | **Right-file rate:** 100.0% (exact path match 100.0%; twins credited) (acc when right file: 100.0%, wrong/no file: n/a)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.92s, p95=2.267s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=10.206)
- **Bridge (ticket 386):** entered=0/3 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ambiguity` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `conflict` | 2 | 2 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |

