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
