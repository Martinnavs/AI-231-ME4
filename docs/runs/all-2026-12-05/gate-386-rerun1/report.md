# CI Gate Report — gate-386-rerun1

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T04:51:02+00:00
- **Git SHA:** `88506232ae86`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 2/2 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 50.0% | **Right-file rate:** 50.0% (exact path match 50.0%; twins credited) (acc when right file: 100.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/0 (max 1), WAR_clean=0.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=6.13s, p95=9.072s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h386/pipeline/.venv/bin/python` (exit=0, wall_s=17.017)
- **Bridge (ticket 386):** entered=0/2 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `followup` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |

