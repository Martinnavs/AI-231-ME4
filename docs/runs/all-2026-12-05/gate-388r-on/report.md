# CI Gate Report — gate-388r-on

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T07:06:26+00:00
- **Git SHA:** `0067e3acc302`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_DEEP_RETRY=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** PASS
- **Active rows:** 3/3 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 66.7% | **Right-file rate:** 100.0% (exact path match 33.3%; twins credited) (acc when right file: 66.7%, wrong/no file: n/a)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.3333 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=10.009s, p95=13.504s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h388/pipeline/.venv/bin/python` (exit=0, wall_s=33.704)
- **Bridge (ticket 386):** entered=0/3 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)
- **Staged (ticket 388):** prelim_emitted=0 (verified_partial=0), converted_right=0, converted_wrong=0, still_unresolved=0, hard_cap_stops=0, spoken_prelim_wrong=0, decoys_prelim=0, decoys_final=0 (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `multi_file_existing` | 3 | 2 | 1 | 0 | 66.7% | 100.0% | 0.3333 | 0/0 |

