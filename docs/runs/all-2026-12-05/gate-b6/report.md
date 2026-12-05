# CI Gate Report — gate-b6

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T05:22:16+00:00
- **Git SHA:** `ad1ce98b7364`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 67.7% | **Right-file rate:** 69.2% (exact path match 60.0%; twins credited) (acc when right file: 95.6%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=0/11 (max 1), WAR_clean=0.0263 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=2.872s, p95=6.007s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** FAIL (right 64 -> 52, regressions=12, decoy_regressions=3)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=270.451)
- **Bridge (ticket 386):** entered=4/76 rows, verified=0, stop reasons: bridge_quote_unverified=1, wall_clock=3 (extra p50=3.708s, p95=4.49s)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 2 | 1 | 3 | 33.3% | 50.0% | 0.1667 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 2 | 0 | 2 | n/a | n/a | 0.0000 | 0/4 |
| `followup` | 4 | 3 | 0 | 1 | 75.0% | 50.0% | 0.0000 | 0/0 |
| `multi_file_existing` | 14 | 3 | 1 | 10 | 21.4% | 28.6% | 0.0714 | 0/0 |
| `multi_file_new` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 2 | 0 | 2 | 66.7% | 66.7% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 2 | 0 | 2 | 50.0% | 50.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 4 | 0 | 2 | 66.7% | 66.7% | 0.0000 | 0/0 |

