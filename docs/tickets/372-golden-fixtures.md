# Ticket 372: materialize the golden-gate fixtures (extras, parse expectations, OCR ground truth, gold_calc, verify_golden) — no questions

Design (source of truth): `docs/research/GOLDEN-SET-NEON-2026-12-03.md` (agy neon's design; its sandbox could not write files, so this ticket materializes it). Consumer: the ticket 371 CI-gate runner (`scripts/ci_gate.py`, `docs/CI-GATE-SPEC-2026-12-03.md`), which reads `eval/golden/`. Follow those schemas exactly — the runner is being built against them in parallel.

## Files
- eval/golden/build_extras.py (deterministic generator, fixed seeds)
- eval/golden/corpus_extra/ (19 synthetic extras; the gate mounts as `extra/`)
- eval/golden/MANIFEST.json (per-extra path/kind/sha256/planted facts/flags)
- eval/golden/ocr_ground_truth/ (7 .txt, exact planted scan text)
- eval/golden/parse_expectations.json (406 entries; design §2.3)
- eval/golden/gold_calc.py (deterministic gold values from the extras' own data)
- eval/golden/verify_golden.py (design §3.4 invariants)
- tests/test_golden_fixtures_372.py

## Acceptance Criteria
- `build_extras.py` regenerates all 19 extras deterministically; a fresh build into a temp dir is byte-identical to the committed `corpus_extra/`.
- Each extra has UNIQUE planted facts (0 grep hits for entity names across `/tmp/standin/corpus`).
- `MANIFEST.json` records per-extra rel_key, kind, sha256, bytes, facts_planted, needs_369, needs_359c, unique_entities, and (scans) ocr metric + ceilings + exact planted text.
- `parse_expectations.json` has 406 entries (387 stand-in + 19 extras) derived by REAL extraction (the ingest readers), not guessed; corpus_counts == design; every must-contain present in the real extraction.
- `ocr_ground_truth/` has one .txt per scanned extra with the exact planted text.
- `verify_golden.py` with `questions.jsonl` ABSENT runs the parse-expectation pre-check and the MANIFEST sha256 check and exits 0; with it present it also checks evidence/3-use-cap/multi-file/decoy/gold_calc agreement.
- `tests/test_golden_fixtures_372.py` passes; ruff clean on the touched Python files.
- No questions are populated (blind writers do `questions.jsonl` separately).

## Non-Goals
- No `questions.jsonl` (that is the blind-writers ticket).
- No paid APIs, keys, or network. No `uv`, no installs, no dependency edits.
- No changes to `src/` or `pipeline/` code or the stand-in corpus.
- No push; explicit `git add` paths only. Never read/run under `eval/multifile/` except the `files` fields of `final_set.jsonl` for the reuse audit.

## Execution Log
Branch `exp/h372` (from `v2/main`), worktree `AI-231-ME4-h372`. Python `3.12.14`
(`AI-231-ME4-w250/.venv` and the repo `.venv`; both have Pillow/openpyxl/python-pptx/
pypdfium2/pypdf/xlrd/rapidocr). `reportlab` and `python-docx` are absent in every venv,
so PDF and DOCX are hand-rolled (never faked); ODF is hand-written. `uv` was not run;
nothing was installed; no dependency file edited.

- Env map: confirmed `w250/.venv` + repo `.venv` have the libs; `pipeline/.venv` nearly
  empty. Stand-in corpus `/tmp/standin/corpus` = 387 files. Read the design (§2.2/2.3/2.4/
  3.3/3.4), the CI-gate spec, ticket 371, and the 372 brief in full. Extracted the
  `files` fields (35 rows / 33 distinct) from `eval/multifile/final_set.jsonl` for the
  reuse audit only (rows never copied).
- Stage 1 (commit 7092e25): wrote `build_extras.py`; built 19 extras. Fixes during build:
  stripped a stray `extra/` prefix from on-disk paths; receipt PNG → JPEG q78 (PNG was
  3.7 MB); determinism via fixed ZipInfo date `(2020,1,1)`, sorted members, recursive
  rezip + `dcterms` timestamp pinning for OOXML nested-zips. Two temp builds byte-identical;
  all < 300 KB (max 256141 B). Added `UNIQUE_ENTITIES` + `SCAN_OCR_TEXT` + `main()` (writes
  MANIFEST.json). Entity names 0 hits across the corpus.
- Stage 2 (commit ad0dac0): wrote `ocr_ground_truth/` (7 .txt). Derived `parse_expectations.json`
  by running the real `voice_agent.rag.docindex.load_file` (406 entries, no guessing): ok 384,
  unsupported 16 (11 stand-in + 5 extras; needs_369 true), ignored_junk 5, unreadable 1
  (edge/corrupt.pdf), E11 needs_359c true, 6 real scans + scanned_like_blank.pdf → ok/
  requires_ocr (no_ocr ok_empty), E07 mixed → ok (p1 text, p2 via OCR truth). Pre-check:
  377 non-scan ok files 0 miss; 6 scans 0 miss.
- Stage 3 (commit c46e1b9): wrote `gold_calc.py` (fixed an `_extreme` bug: was max() over
  dict keys, not values) and `verify_golden.py` (fixed `extras_uniqueness` self-collision:
  now searches `/tmp/standin/corpus` only). Wrote `tests/test_golden_fixtures_372.py` (6 tests).
  Brought `build_extras.py` to ruff (E,F,I,B,UP,SIM; line 100) + ruff format clean; the PDF
  builder was rewritten to f-strings and the PDF EOF marker kept as `%%EOF` (two %). A fresh
  rebuild was verified byte-identical to the committed `corpus_extra/` (0 hash mismatches), so
  no data file changed in this stage.
- Verify: `verify_golden.py` (questions.jsonl absent) → 5/5 PASS, exit 0. `pytest
  tests/test_golden_fixtures_372.py` → 6 passed. `ruff check` + `ruff format --check` clean on
  build_extras.py / gold_calc.py / verify_golden.py / test file. Not pushed.

Commits: 7092e25 (S1) · ad0dac0 (S2) · c46e1b9 (S3) · this file + `.scratch/t/372.report.md`
(final). Full report: `.scratch/t/372.report.md`.
