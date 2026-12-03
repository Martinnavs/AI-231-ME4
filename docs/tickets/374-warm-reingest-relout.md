# Ticket 374: warm re-ingest nondeterminism + ci_gate relative --out bug

Worktree AI-231-ME4-h374, branch exp/h374 from v2/main (7e6f1c4). `scripts/ci_gate.py --stage parse` failed two ways on v2/main: (A) the warm re-ingest check reported `chunk_data changed (13077 vs 13077 rows)` on an unchanged 406-file corpus (reference run: `out/gate-parse-v2/`), and (B) a relative `--out` crashed with `ValueError: relative path can't be expressed as a file URI` in `DbIndex._read_meta` (`Path.as_uri`).

## Files
- scripts/ci_gate.py (warm-check comparison; CLI path resolution)
- src/voice_agent/rag/dbindex.py (relative-db robustness)
- tests/test_ci_gate_371.py (3 new tests)
- tests/rag/test_dbindex.py (1 new test)
- docs/CI-GATE.md (parse-stage warm-check semantics)
- docs/tickets/374-warm-reingest-relout.md (this file)
- .scratch/t/374.report.md (full evidence report, untracked)

## Acceptance Criteria
- The parse stage's warm re-ingest line passes on the real corpus, with the verdict (real ingest nondeterminism vs. over-strict check) stated with evidence.
- `--out out/...` (relative) works end-to-end through the gate, including the ingest subprocesses and every `DbIndex` open.
- Offline regression tests for both fixes; `pytest tests/test_ci_gate_371.py tests/rag -q` compared against the base tree (no new failures); ruff clean on touched files.
- Full re-run `scripts/ci_gate.py --stage parse --pi-limits off --out out/gate-parse-374` to completion; the 5 `extra/scans/*.pdf` chunk failures (ticket 359) are expected and not fixed here.

## Verdict: (ii) over-strict comparison — the index is deterministic where it matters

Probe (`.scratch/t/374_diff.py`, 10-file mixed subset of the finished v2 corpus, cold then warm ingest with the gate's exact command): 457 chunks before/after; per-column diff shows ONLY `ord` differs (442/457 rows); chunk_id, rel_key, chunk_sha256, text, page, converter, ocr_confidence, files table, file_cards, within-file order: all identical; `chunk_sha256 == sha256(text)` everywhere; warm^2 == warm^1 (stable); warm re-OCR'd nothing (0 read); every one of the 457 chunk_ids matches the finished reference DB on all content columns.

Root cause: a cold build writes every file's text chunks first and appends each file's OCR chunks at table end (`MAX(ord)+1` in the OCR phase); a warm rebuild re-inserts each file's stored chunks (text then OCR) in folder-walk order; both passes then renumber `ord` globally. Absolute `ord` is therefore a per-pass renumbered position index, not content — and no consumer uses it globally: every `DbIndex` retrieval query is `WHERE rel_key = ? ORDER BY ord` (within-file order, preserved exactly) and FTS is keyed by `chunk_id`. Decision: fix the gate check, not ingest (an ingest-side renumber would change every fresh build's layout and touch the OCR write path that ticket 359 is editing in parallel — not minimal).

## Fixes
- scripts/ci_gate.py: `snapshot_db_state` captures the stable content columns (`_CHUNK_SNAP_COLS`) ordered by (rel_key, ord, chunk_id); new `compare_db_snapshots` compares per-file chunk content in within-file ord order + row counts + files table + file_cards (absolute `ord` intentionally excluded, documented); `verify_warm_reingest` uses it; diff messages name the file and first differing chunk. `main()` resolves every CLI path (`--out`, `--golden`, `--corpus-src`, `--baseline`, `--ledger`) to absolute at parse time — the ingest subprocesses run with `cwd=REPO_ROOT`, so a relative `--out` would otherwise point at different places in parent vs. child.
- src/voice_agent/rag/dbindex.py: `DbIndex.__init__` / `DbIndex._read_meta` resolve a relative `db` path before `as_uri` (signatures widened to `Path | str`). `Fts5Store` already did `os.path.abspath`.
- Tests (offline, fakes): `test_warm_reingest_ignores_global_ord_relayout`, `test_warm_reingest_detects_content_and_count_changes`, `test_main_relative_out_parse_stage` (full parse stage with relative `--out`, including the interrupted-OCR resume check that crashed pre-fix) in tests/test_ci_gate_371.py; `test_dbindex_relative_db_path` in tests/rag/test_dbindex.py.

## Non-Goals
- No live Gemini, OpenRouter or web calls, no keys, no network.
- No ingest.py behavior change; no fix for the 5 `extra/scans/*.pdf` zero-chunk failures (ticket 359).
- No repo-wide ruff-format cleanup (pre-existing in 14 files at HEAD, including 4 hunks in the two touched files).

## Execution Log
- 2026-12-03: Probe built and run (`.scratch/t/374_diff.py`): cold vs. warm vs. reference-DB column diff — only global `ord` differs; verdict (ii). Implemented both fixes + 4 offline tests + docs. Base-tree suite (`tests/test_ci_gate_371.py tests/rag`, pristine 7e6f1c4): 958 passed, 4 skipped, 3 xfailed, 0 failures in 18:46. Post-fix targeted (final tree): 61 passed in 2:38. Post-fix full suite: 962 passed, 4 skipped, 3 xfailed in 19:05 — exactly +4 vs. base (the 4 new tests), no new failures. ruff check: clean on all touched files; `ruff format --check` flags only the same 4 pre-existing hunks as base. Gate re-run (relative `--out`, final tree): `warm_reingest.passed=true, diffs=[]` (21.8s, 54 MB), `ocr_resume.passed=true`, 406 files, 390 checked / 385 passed / 5 failed — the only failures are the 5 pre-existing `extra/scans/*.pdf` n_chunks=0 cases (ticket 359, same set as the v2 reference run); exit 1 solely from those.
