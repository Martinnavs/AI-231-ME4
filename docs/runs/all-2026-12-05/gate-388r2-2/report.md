# CI Gate Report — gate-388r2-2

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T07:07:28+00:00
- **Git SHA:** `0067e3acc302`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_DEEP_RETRY=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 1/1 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 100.0% (exact path match 0.0%; twins credited) (acc when right file: 0.0%, wrong/no file: n/a)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=1.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=8.513s, p95=8.513s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h388/pipeline/.venv/bin/python` (exit=0, wall_s=12.732)
- **Bridge (ticket 386):** entered=0/1 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)
- **Staged (ticket 388):** prelim_emitted=0 (verified_partial=0), converted_right=0, converted_wrong=0, still_unresolved=0, hard_cap_stops=0, spoken_prelim_wrong=0, decoys_prelim=0, decoys_final=0 (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `multi_file_existing` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

