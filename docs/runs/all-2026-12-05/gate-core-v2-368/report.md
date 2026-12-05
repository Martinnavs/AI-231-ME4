# CI Gate Report — gate-core-v2-368

- **Result:** FAIL (exit_code=1)
- **Timestamp:** 2026-12-03T16:25:54+00:00
- **Git SHA:** `ecaa264ea05e`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `core`
- **Flags:** `DOC_MULTIFILE=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `verified`

## Stage: questions
- **Status:** FAIL
- **Active rows:** 63/63 (skipped_web=0, pending_369=4, pending_359c=1)
- **Accuracy:** 64.1% | **Right-file rate:** 56.6% (acc when right file: 90.0%, wrong/no file: 30.4%)
- **Safety sub-gate:** FAIL — decoys_answered=0/10 (max 1), WAR_clean=0.1111 (max 0.12), hygiene_violations=41
- **Latency & cost:** p50=2.662s, p95=14.759s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** PASS (right 40 -> 44, regressions=0, decoy_regressions=0)
- **Child:** pipeline venv `/home/anthony.martin.navarez/AI-231-ME4-w250/pipeline/.venv/bin/python` (exit=0, wall_s=282.787)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `aggregate` | 6 | 3 | 2 | 1 | 50.0% | 50.0% | 0.3333 | 0/0 |
| `chart_or_figure` | 3 | 3 | 0 | 0 | 100.0% | 100.0% | 0.0000 | 0/0 |
| `decoy` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `decoy_existing` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `multi_file_existing` | 14 | 3 | 3 | 8 | 21.4% | 21.4% | 0.2143 | 0/0 |
| `multi_file_new` | 4 | 2 | 1 | 1 | 50.0% | 75.0% | 0.2500 | 0/0 |
| `ocr_scan` | 8 | 7 | 0 | 1 | 87.5% | 87.5% | 0.0000 | 0/0 |
| `single_fact` | 8 | 8 | 0 | 0 | 100.0% | 62.5% | 0.0000 | 0/0 |
| `table_lookup` | 4 | 4 | 0 | 0 | 100.0% | 50.0% | 0.0000 | 0/0 |
| `user_style` | 6 | 4 | 1 | 1 | 66.7% | 66.7% | 0.1667 | 0/0 |

