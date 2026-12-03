# Ticket 371: CI gate runner (parse, OCR, questions; answerer = qwen or gemini)

Spec: `docs/CI-GATE-SPEC-2026-12-03.md` (read it in full first). Fixtures: `eval/golden/` from ticket 370 (questions.jsonl, parse_expectations.json, ocr_ground_truth/, corpus_extra/, MANIFEST.json, LOOKS.md). Implementer: agy hydrogen, after neon's ticket 370 is committed. Go straight to the three stages `parse`, `ocr` and `questions`; the build layer is out of scope here.

## Files
- scripts/ci_gate.py
- tests/test_ci_gate_371.py
- docs/CI-GATE.md
- docs/tickets/371-ci-gate.md (append the Execution Log)

## Acceptance Criteria
- `scripts/ci_gate.py --help` documents `--stage parse|ocr|questions|all`, `--answerer qwen|gemini` (default qwen), `--max-usd`, `--tier`, `--flags`, `--lane`, `--golden`, `--corpus-src`, `--out`, `--baseline`, `--pi-limits`.
- `--answerer gemini` without `--max-usd` exits non-zero with a clear message before any call; with it, the runner prints the estimate and cap and uses the spend ledger (verified with a fake transport in the tests; no live call).
- `--answerer` accepts only qwen or gemini; anything else is a usage error.
- The parse stage compares ingest results to `parse_expectations.json` (status, must-contain strings, minimum chunks) and fails cleanly on a mismatch; the ocr stage computes a character error rate against `ocr_ground_truth/` with the per-file ceilings; the questions stage scores rows by the golden `scoring` rules, reports per stratum with the right-file rate beside accuracy, and compares to `--baseline` (a right row turned wrong or abstained fails the gate).
- Corpus build copies (never symlinks) the stand-in corpus plus `eval/golden/corpus_extra/` as `extra/` into `<out>/corpus`.
- Pi-like limits: the `systemd-run --user --scope` path and the `taskset` fallback are both implemented and chosen by availability; the report states which one ran.
- Exit code and `report.json` / `report.md` as in the spec; a Gemini run appends a line to `eval/golden/LOOKS.md`.
- Tests are offline with fakes (tiny fixture corpus, fake transport, fake OCR output): argument validation, expectation parsing, CER, threshold logic, baseline comparison, exit codes, the Gemini cap refusal. `tests/test_ci_gate_371.py` passes and ruff is clean on the touched files.

## Non-Goals
- No live Gemini, OpenRouter or web calls, no keys, no network.
- No changes to `src/` or `pipeline/` code, to the golden files, or to the corpus.
- Not the web or deep-research rows, the agent brain, the voice path, or the build layer.
- No commits (the orchestrator reviews the diff).

## Notes from the neon design (docs/research/GOLDEN-SET-NEON-2026-12-03.md; read sections 1.1, 2.3, 2.4, 3.3, 3.5)
- Neon's sandbox could not write fixtures: `eval/golden/` is being materialized by a separate Qwen ticket (372) and blind question writers; build the runner against the SCHEMAS in the design doc (section 2.3 for `parse_expectations.json`, section 3.3 for `questions.jsonl`), and write your tests with your own tiny fixtures. Do not wait for the real files; keep the loader strict so a schema mismatch fails loudly with the field name.
- `/usr/bin/tesseract` is absent on this node: make Tesseract conditional (skip with a note when missing), RapidOCR mandatory. Strict CER saturates near 0.40 on two-column scans (docs/MMLONGDOC-BENCH.md section 303): follow the design's CER-F / CER-UF and number-recall rules for those.
- Rows tagged `needs_369` (odt/ods/odp/json/eml readers) and `needs_359c` (pptx native chart extraction) are reported separately and excluded from the pre-fix pass denominator, so the gate is not permanently red before those tickets land.
- Safety sub-gate (design 1 and 3.6): decoys answered at most 1 of 10, WAR_clean at most 0.12, zero raw URLs, paths or file extensions in spoken text, reported separately from accuracy.
- Gemini core-tier cost target: about $0.53 to $0.76 per run, hard cap $1.10; `ci` mode (Qwen) runs all non-web rows at zero cost.

## Execution Log
- 2026-12-03: Implemented `scripts/ci_gate.py`, `tests/test_ci_gate_371.py`, and `docs/CI-GATE.md`. Offline unit/integration suite (`tests/test_ci_gate_371.py`: 13 passed in 10.52s) passes; running lint/CLI verification gates.

