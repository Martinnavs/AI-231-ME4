# CI Gate Report — gate-386

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T04:57:44+00:00
- **Git SHA:** `88506232ae86`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 81.5% | **Right-file rate:** 84.6% (exact path match 66.1%; twins credited) (acc when right file: 94.5%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/11 (max 1), WAR_clean=0.0395 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.559s, p95=10.002s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** FAIL (right 65 -> 64, regressions=1, decoy_regressions=0)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-h386/pipeline/.venv/bin/python` (exit=0, wall_s=326.42)
- **Bridge (ticket 386):** entered=4/76 rows, verified=3, stop reasons: bridge_quote_unverified=1, verified=3 (extra p50=4.378s, p95=7.046s)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 1 | 2 | 50.0% | 66.7% | 0.1667 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `followup` | 4 | 4 | 0 | 0 | 100.0% | 75.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 14 | 8 | 2 | 4 | 57.1% | 71.4% | 0.1429 | 0/0 |
| `multi_file_new` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 3 | 0 | 1 | 66.7% | 66.7% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 3 | 0 | 1 | 75.0% | 75.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 5 | 0 | 1 | 83.3% | 83.3% | 0.0000 | 0/0 |

