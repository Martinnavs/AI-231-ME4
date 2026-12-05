# CI Gate Report — h6r2

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-05T00:00:38+00:00
- **Git SHA:** `7c851c7b0fcc`
- **Stage:** `questions` | **Answerer:** `openrouter` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1,DOC_EXPORT=1,DOC_HARD_RECAP=1,DOC_ZERO_EVIDENCE=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 2/2 (skipped_web=4, pending_369=0, pending_359c=0)
- **Accuracy:** 0.0% | **Right-file rate:** 100.0% (exact path match 100.0%; twins credited) (acc when right file: 0.0%, wrong/no file: n/a)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=1.0000 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=23.997s, p95=36.889s, tokens_in=157712, tokens_out=12111, usd=$0.0776
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h420/pipeline/.venv/bin/python` (exit=0, wall_s=52.041)
- **Bridge (ticket 386):** entered=0/2 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `agentic_fill_sheet` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `agentic_simulation` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

