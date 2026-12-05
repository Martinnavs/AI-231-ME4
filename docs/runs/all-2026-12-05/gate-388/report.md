# CI Gate Report — gate-388

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T07:04:26+00:00
- **Git SHA:** `0067e3acc302`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_DEEP_RETRY=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 86.2% | **Right-file rate:** 90.8% (exact path match 64.6%; twins credited) (acc when right file: 93.2%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/11 (max 1), WAR_clean=0.0526 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.234s, p95=14.331s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** FAIL (right 70 -> 67, regressions=3, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h388/pipeline/.venv/bin/python` (exit=0, wall_s=559.001)
- **Bridge (ticket 386):** entered=4/76 rows, verified=3, stop reasons: bridge_quote_unverified=1, verified=3 (extra p50=5.25s, p95=7.107s)
- **Staged (ticket 388):** prelim_emitted=26 (verified_partial=0), converted_right=3, converted_wrong=0, still_unresolved=3, hard_cap_stops=0, spoken_prelim_wrong=0, decoys_prelim=0, decoys_final=0 (extra p50=4.428s, p95=19.645s)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 4 | 1 | 1 | 66.7% | 83.3% | 0.1667 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `followup` | 4 | 4 | 0 | 0 | 100.0% | 75.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 14 | 8 | 3 | 3 | 57.1% | 78.6% | 0.2143 | 0/0 |
| `multi_file_new` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 5 | 0 | 1 | 83.3% | 83.3% | 0.0000 | 0/0 |

