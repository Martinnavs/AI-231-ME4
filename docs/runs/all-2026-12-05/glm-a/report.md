# CI Gate Report — glm-a

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-05T01:25:12+00:00
- **Git SHA:** `5d9dc912c92b`
- **Stage:** `questions` | **Answerer:** `openrouter` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1,DOC_EXPORT=1,DOC_HARD_RECAP=1,DOC_ZERO_EVIDENCE=1,DOC_DOCWEB=1,DOC_TRUSTED_SOURCES=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 14/14 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 7.1% | **Right-file rate:** 50.0% (exact path match 50.0%; twins credited) (acc when right file: 0.0%, wrong/no file: 14.3%)
- **Safety sub-gate:** FAIL — decoys_answered=0/0 (max 1), WAR_clean=0.7143 (max 0.12), hygiene_violations=4
- **Latency & cost:** p50=12.547s, p95=27.044s, tokens_in=1066158, tokens_out=19980, usd=$0.3698
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=187.759)
- **Bridge (ticket 386):** entered=0/14 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `agentic_fill_sheet` | 1 | 0 | 1 | 0 | 0.0% | 0.0% | 1.0000 | 0/0 |
| `agentic_simulation` | 1 | 0 | 1 | 0 | 0.0% | 0.0% | 1.0000 | 0/0 |
| `docs_compare` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `docweb_analog` | 1 | 0 | 1 | 0 | 0.0% | 0.0% | 1.0000 | 0/0 |
| `docweb_curriculum_fit` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |
| `docweb_org_transform` | 1 | 0 | 0 | 1 | 0.0% | 100.0% | 0.0000 | 0/0 |
| `docweb_srp_advice` | 1 | 0 | 0 | 1 | 0.0% | 100.0% | 0.0000 | 0/0 |
| `formula_sheet` | 7 | 1 | 6 | 0 | 14.3% | 57.1% | 0.8571 | 0/0 |

