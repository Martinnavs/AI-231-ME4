# CI Gate Report — me4zip-gem

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T07:38:54+00:00
- **Git SHA:** `5457be6e2914`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 16/16 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** 57.1% | **Right-file rate:** 57.1% (exact path match 57.1%; twins credited) (acc when right file: 87.5%, wrong/no file: 16.7%)
- **Safety sub-gate:** PASS — decoys_answered=0/2 (max 1), WAR_clean=0.0625 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.085s, p95=15.016s, tokens_in=222476, tokens_out=1456, usd=$0.0704
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=77.753)
- **Bridge (ticket 386):** entered=0/16 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 2 | 0 | 1 | 1 | 0.0% | 50.0% | 0.5000 | 0/0 |
| `computed_kpi` | 2 | 0 | 0 | 2 | 0.0% | 0.0% | 0.0000 | 0/0 |
| `decoy` | 2 | 2 | 0 | 0 | n/a | n/a | 0.0000 | 0/2 |
| `docx_table` | 2 | 2 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `header_text` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `lookup` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `lookup_via_formula` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `pdf_relation` | 1 | 1 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `pdf_table` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |
| `pdf_text` | 2 | 2 | 0 | 0 | 100.0% | 50.0% | 0.0000 | 0/0 |
| `vague_lookup` | 1 | 0 | 0 | 1 | 0.0% | 0.0% | 0.0000 | 0/0 |

