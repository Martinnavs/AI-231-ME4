# CI Gate Report — p416-me3-1

- **Result:** PASS (exit_code=0)
- **Timestamp:** 2026-12-04T22:28:55+00:00
- **Git SHA:** `909a66e5d321`
- **Stage:** `questions` | **Answerer:** `qwen` | **Lane:** `wholedoc` | **Tier:** `all`
- **Flags:** `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1`
- **Pi limits:** `systemd-run --user --scope` — systemd-run --user --scope (MemoryMax=2500M, CPUQuota=400%)
- **Manifest seal:** `missing`

## Stage: questions
- **Status:** PASS
- **Active rows:** 41/41 (skipped_web=0, pending_369=0, pending_359c=0)
- **Accuracy:** n/a | **Right-file rate:** n/a (exact path match n/a; twins credited) (acc when right file: n/a, wrong/no file: n/a)
- **Safety sub-gate:** PASS — decoys_answered=1/41 (max 4), WAR_clean=0.0244 (max 0.12), hygiene_violations=0
- **Latency & cost:** p50=1.619s, p95=10.533s, tokens_in=0, tokens_out=0, usd=$0.0000
- **Baseline:** no baseline provided; reporting metrics only
- **Child:** pipeline venv `/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-p416/pipeline/.venv/bin/python` (exit=0, wall_s=103.742)
- **Bridge (ticket 386):** entered=0/41 rows, verified=0, stop reasons: - (extra p50=n/a, p95=n/a)

| Stratum | N | Right | Wrong | Abstain | Accuracy | Right-File Rate | WAR_clean | Decoys Ans |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `advice` | 3 | 3 | 0 | 0 | n/a | n/a | 0.0000 | 0/3 |
| `chat` | 2 | 2 | 0 | 0 | n/a | n/a | 0.0000 | 0/2 |
| `define` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `device` | 3 | 3 | 0 | 0 | n/a | n/a | 0.0000 | 0/3 |
| `fun` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `math` | 4 | 4 | 0 | 0 | n/a | n/a | 0.0000 | 0/4 |
| `people` | 6 | 6 | 0 | 0 | n/a | n/a | 0.0000 | 0/6 |
| `reminder` | 3 | 3 | 0 | 0 | n/a | n/a | 0.0000 | 0/3 |
| `time` | 3 | 2 | 1 | 0 | n/a | n/a | 0.3333 | 1/3 |
| `trap_org` | 2 | 2 | 0 | 0 | n/a | n/a | 0.0000 | 0/2 |
| `trap_retail` | 2 | 2 | 0 | 0 | n/a | n/a | 0.0000 | 0/2 |
| `weather` | 5 | 5 | 0 | 0 | n/a | n/a | 0.0000 | 0/5 |

