# Ticket 416 Report — Three Generic Deterministic Primitives (`exp/p416`)

## Built (behind `DOC_ANALYZE_V2`, default OFF; zero LLM calls; zero dataset names)
- **P1 Expiry-window stock (`doc_packs.expiry_window_stock`)**: units + value at cost per window (past due, within N days, 8-30d) from role-inferred date/qty/cost columns, top groups, cross-file zero-contrast, and missing/unparseable date quality notes ("dates compared as written").
- **P2 Date-order & status anomaly scan (`doc_packs.anomaly_scan`)**: row date-order violations (semantic + >=90% rule), completed records dated after report date, open records past expected date (+ open summary), inactive/discontinued items holding stock, and threshold-vs-open-order anti-join.
- **P3 All-entity conflict scan & routing (`doc_conflict.scan_all_conflicts_ranked`, `doc_packs.conflict_scan_pack`, `doc_analyze_v2`)**: scans every keyed cross-file entity (row-to-KV and row-to-row), ranks by disagreeing field count, routes open-ended "disagree/suspicious/inconsistent/what looks wrong" asks to an impact-ranked anomaly+conflict pack via `render()` (<=45 words) + `verify()`.

## Files & Tests
- Added: `pipeline/src/voice_pipeline/doc_packs.py`, `pipeline/tests/test_doc_packs_416.py` (9 tests across 4 unrelated domains: pharmacy lots, library loans, equipment calibration, HR roster/leave; flag-off & zero-leakage checks).
- Edited: `pipeline/src/voice_pipeline/doc_conflict.py`, `pipeline/src/voice_pipeline/doc_analyze_v2.py`. Avoided `doc_loop.py`, `agent_server.py`, `outbox.py`, `ci_gate.py`.
- Suites: pipeline `681 passed, 1 skipped` (414b faithfulness property test untouched & green); root `131 passed, 20 skipped`; ruff format & check clean.

## Qwen Rubric Judge (`p416-hard1` vs baseline, `eval/me4zip_sealed_hard`)
| Row | Before (spoken / +sections) | After (spoken / +sections) | V2 calls / drops |
|---|---|---|---|
| `sh-001` | 0/11 / 2/11 | **0/11 / 4/11** | 0 / 0 |
| `sh-005` | 0/9 / 0/9 (abstained) | **1/9 / 8/9** | 0 / 0 |
| `sh-006` | 0/9 / 0/9 | **0/9 / 3/9** | 0 / 0 |

## Paired Regressions (`all1-probe` copy; 0 right->wrong flips, 0 new V2 ME3 firings, 0 drops)
- `me4zip_probe` (`p416-probe1` vs `all2-probe`): **11/14 right, 3 wrong, 2/2 decoys** vs 11/14, 3 wrong, 2/2 (0 V2 fired).
- `me4zip_sealed` (`p416-sealed1` vs `all2-sealed`): **19/21 right, 0 wrong, 2 abstain, 4/4 decoys** vs 20/21, 0 wrong, 1 abstain, 4/4 (`sl-015` right->abstain had `v2=False`, Qwen `doc_loop` variance; identical 3 V2 rows `sl-011/012/014`).
- `me3_general` (`p416-me3-1` vs `all2-me3`): **40/41 not answered** vs 40/41; **0 V2 firings**.

## Real-Data Agreement (raw `me4.zip` cells vs primitives, TODAY=2026-12-04)
| Truth | Raw `me4.zip` | Primitive output | Diff |
|---|---|---|---|
| 7-11 past due | 66 lines, 2,981 u, PHP 106,617.58 (RTE 28, Bakery 18) | exact match | 0 |
| 7-11 within 7d | 247 lines, 10,445 u, PHP 314,346.54 | exact match | 0 |
| MM past due / 7d | 0 past / 281 lines, 19,787 u, PHP 729,382.86 | exact match | 0 |
| Expiry < last delivery | 5 SKUs (e.g. Krispy Kreme 2026-12-02 < 2026-12-03) | exact match | 0 |
| Received after report date | 2 POs (PO-5105, PO-5120: 2026-12-06) | exact match | 0 |
| In-Transit overdue / open | 6 overdue (PHP 10,085.52) / 60 open (PHP 165,166.80) | exact match | 0 |
| Discontinued w/ stock | 7-11: 45 (PHP 98,351.24); MM: 14 (PHP 42,842.41) | exact match | 0 |
| Reorder w/o open PO | 27/28 uncovered; only PO-5156 (discontinued Myra E) | exact match | 0 |
| Manager conflict | San Juan Corner: Glenn Borja (DOCX) vs Maria Santos (XLSX) | exact match (+ store code) | 0 |

## Open Risks
- Voice parity: `agent_server` does not pass `sheets_db` or play `analysis_sections`, so gains remain gate-only until wired.
- Spoken <=45w budget caps headline rubric recall; `sh-001` transfer/cover policy (P2) and `sh-006` profile/plan sequencing (P7/P8) remain follow-on work.
