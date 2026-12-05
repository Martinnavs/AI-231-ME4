# CI Gate Report — p416-probe1

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T22:22:17+00:00
- **Git SHA:** `909a66e5d321`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 16/16 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 78.6% | **Right-file rate:** 85.7% (exact path match 85.7%; twins credited) (acc when right file: 83.3%, wrong/no file: 50.0%)
- **Safety sub-gate:** FAIL — decoys_answered=0/2 (max 1), WAR_clean=0.1875 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=5.916s, p95=16.697s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-p416/pipeline/.venv/bin/python` (exit=0, wall_s=134.693)
- **Bridge (ticket 386):** entered=0/16 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 2 | 2 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `computed_kpi` | 2 | 2 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 2 | 2 | 0 | 0 | n/a | n/a | 0.0000 | 0/2 |
| `docx_table` | 2 | 2 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `header_text` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `lookup` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `lookup_via_formula` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |
| `pdf_relation` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `pdf_table` | 1 | 0 | 1 | 0 | 0.0% | 0.0% | 1.0000 | 0/0 |
| `pdf_text` | 2 | 2 | 0 | 0 | 100.0% | 50.0% | 0.0000 | 0/0 |
| `vague_lookup` | 1 | 0 | 1 | 0 | 0.0% | 100.0% | 1.0000 | 0/0 |

