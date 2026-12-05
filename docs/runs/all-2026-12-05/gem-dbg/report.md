# CI Gate Report — gem-dbg

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T09:28:17+00:00
- **Git SHA:** `fa2a4fb7ecdf`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 1/1 (skipped_web=2, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 100.0% (exact path match 100.0%; twins credited) (acc when right file: 0.0%, wrong/no file: n/a)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=1.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=4.867s, p95=4.867s, tokens_in=15624, tokens_out=96, usd=$0.0049
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=8.79)
- **Bridge (ticket 386):** entered=0/1 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

