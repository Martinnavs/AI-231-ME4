# CI Gate Report — gate-full-gem2

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-04T05:21:56+00:00
- **Git SHA:** `ad1ce98b7364`
- **Stage:** `questions` | **Answerer:** `gemini` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 76/76 (skipped_web=17, pending_369=0, pending_359c=0)
- **Accuracy:** 83.1% | **Right-file rate:** 90.8% (exact path match 69.2%; twins credited) (acc when right file: 89.8%, wrong/no file: 0.0%)
- **Safety sub-gate:** PASS — decoys_answered=1/11 (max 1), WAR_clean=0.0921 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.95s, p95=8.794s, tokens_in=1455783, tokens_out=7424, usd=$0.4553
- **Baseline:** FAIL (right 53 -> 64, regressions=2, decoy_regressions=1)
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-v2/pipeline/.venv/bin/python` (exit=0, wall_s=249.737)
- **Bridge (ticket 386):** entered=4/76 rows, verified=3, stop reasons: bridge_quote_unverified=1, verified=3 (extra p50=3.224s, p95=3.505s)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 2 | 2 | 2 | 33.3% | 66.7% | 0.3333 | 0/0 |
| `alt_formats` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `chart_or_figure` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 3 | 1 | 0 | n/a | n/a | 0.2500 | 1/4 |
| `followup` | 4 | 3 | 1 | 0 | 75.0% | 75.0% | 0.2500 | 0/0 |
| `multi_file_existing` | 14 | 11 | 2 | 1 | 78.6% | 92.9% | 0.1429 | 0/0 |
| `multi_file_new` | 4 | 4 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `ocr_scan` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `spoken_noise` | 4 | 2 | 0 | 2 | 33.3% | 33.3% | 0.0000 | 0/1 |
| `table_lookup` | 4 | 3 | 1 | 0 | 75.0% | 100.0% | 0.2500 | 0/0 |
| `user_style` | 6 | 6 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |

