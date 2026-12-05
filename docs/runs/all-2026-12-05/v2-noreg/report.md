# CI Gate Report — v2-noreg

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-05T01:12:26+00:00
- **Git SHA:** `09ae59ef60b1`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 4/4 (skipped_web=2, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 75.0% (exact path match 75.0%; twins credited) (acc when right file: 0.0%, wrong/no file: 0.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.7500 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.911s, p95=6.555s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-sf0/pipeline/.venv/bin/python` (exit=0, wall_s=17.292)
- **Bridge (ticket 386):** entered=0/4 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `open` | 4 | 0 | 3 | 1 | 0.0% | 75.0% | 0.7500 | 0/0 |

