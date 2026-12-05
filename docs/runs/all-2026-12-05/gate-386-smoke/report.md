# CI Gate Report — gate-386-smoke

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T04:52:55+00:00
- **Git SHA:** `88506232ae86`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 1/1 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 100.0% | **Right-file rate:** 100.0% (exact path match 0.0%; twins credited) (acc when right file: 100.0%, wrong/no file: n/a)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=8.743s, p95=8.743s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h386/pipeline/.venv/bin/python` (exit=0, wall_s=12.923)
- **Bridge (ticket 386):** entered=1/1 rows, verified=1, stop reasons: verified=1 (extra p50=7.545s, p95=7.545s)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `multi_file_existing` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |

