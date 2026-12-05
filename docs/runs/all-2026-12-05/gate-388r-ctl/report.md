# CI Gate Report — gate-388r-ctl

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T07:05:49+00:00
- **Git SHA:** `0067e3acc302`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 3/3 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 100.0% | **Right-file rate:** 100.0% (exact path match 33.3%; twins credited) (acc when right file: 100.0%, wrong/no file: n/a)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=9.998s, p95=13.163s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h388/pipeline/.venv/bin/python` (exit=0, wall_s=33.374)
- **Bridge (ticket 386):** entered=0/3 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `multi_file_existing` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |

