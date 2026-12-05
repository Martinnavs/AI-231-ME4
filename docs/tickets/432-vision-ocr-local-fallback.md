# Ticket 432: vision OCR (Gemini 3.1 flash lite via OpenRouter) falls back to the local engine

Owner decision 2026-12-05: OCR uses Gemini credits (same model as today, `google/gemini-3.1-flash-lite`) because it reads slide structure well. Measured on a 20-slide image-only deck (`UPD_Graduate_Programs_in_AI.pdf`): vision OCR (`OCR_BACKEND=vision`, existing prompt) kept each semester's courses and unit totals together, read prerequisite arrows (AI 211 -> AI 221 -> AI 222, AI 231 -> AI 299), split a 3-column option table correctly and fixed a table that local rapidocr scrambled; 18 pages in 47 s for about USD 0.01. Read `docs/TOMBSTONES.md`, `src/voice_agent/rag/ocr.py` (`_ocr_backend`, `engine_available`, `_run_ocr_vision`, `run_ocr`, the `except vision_ocr.VisionCapError` / `VisionCallError` blocks near line 930, provenance helpers) and `src/voice_agent/rag/vision_ocr.py`.

## Problem
With `OCR_BACKEND=vision`, a spend-cap refusal, a missing key or a failed call (after its one retry) makes the page "skipped vision ...": the page ends up with NO text even though a local engine (rapidocr/tesseract) is installed. In production that silently loses image pages.

## Design (default behaviour unchanged: `OCR_BACKEND` unset = local, byte-identical)
1. In `ocr.py`, when the active backend is `vision` and the vision attempt for a page fails with `VisionCapError`, `VisionCallError`, a missing key, or returns an unusable (empty/NO_TEXT-by-error) result AND a local engine is available (`_build_rapidocr_engine()` or tesseract on PATH), run the local OCR for that page and use its text and confidences. Provenance for that page records `backend="local"`, the local engine name/version, and a new note `fallback_from="vision"` plus the reason class (`cap`, `call`, `nokey`) so S-4's persisted `ocr_meta` shows it (extend the provenance dict additively; existing readers ignore unknown keys).
2. A genuine vision NO_TEXT reply (the image really holds no text) is NOT a failure: no fallback (do not double-spend or double-read).
3. Per-run counters: `ocr.vision_fallback_count()` (thread-safe) and one log line at the end of the OCR phase `ocr: vision fallback to local on N page(s) (cap=a, call=b, nokey=c)` only when N > 0. The spend cap logic itself is unchanged (the cap still refuses further vision calls; the remaining pages go to the local engine instead of being skipped).
4. `engine_available()` for `vision` stays true only when the vision key is present; add `ocr.backend_with_fallback_available()` helper used by the ingest OCR phase so the "no ocr engine" skip (ingest.py `_run_ocr_phase`) does NOT mark pages skipped when vision is unavailable but a local engine exists (then the phase runs entirely on the local engine, with `fallback_from="vision"`, reason `nokey`). When neither is available behaviour is unchanged.
5. Docs: add a short "OCR backend policy" paragraph to `docs/ME4-PI-RUN.md` (or the nearest ingest doc): recommended production setting `OCR_BACKEND=vision` with `VISION_OCR_MAX_USD` set, the fallback behaviour, and that the OpenRouter key must exist on the Pi.

## Files
- src/voice_agent/rag/ocr.py (edit)
- src/voice_agent/rag/ingest.py (edit: only the OCR-phase availability check and the end-of-phase log line)
- docs/ME4-PI-RUN.md (edit: one paragraph)
- tests/test_ocr_vision_fallback_432.py (new; root venv)
- docs/tickets/432-vision-ocr-local-fallback.md (append Execution Log)

## Acceptance Criteria
1. Fake vision raising `VisionCapError` -> the page's text comes from the (faked) local engine, provenance has `fallback_from="vision"`, reason `cap`; same for `VisionCallError` (`call`) and a missing key (`nokey`).
2. A vision reply equal to NO_TEXT is returned as no text and the local engine is NOT called (assert zero local calls).
3. A normal successful vision reply: no local call, provenance unchanged from today.
4. `OCR_BACKEND` unset or `local`: identical behaviour and zero vision calls (existing tests green).
5. Ingest OCR phase: vision key missing + local engine present -> pages are OCR'd locally (not marked skipped); neither present -> skipped exactly as today; the end-of-phase fallback log line appears only when N > 0 (capture the log).
6. Thread safety: 8 concurrent fake pages with alternating failures give the right counters.
7. Existing `ocr`, `vision_ocr`, `ingest` tests untouched and green; ruff-clean (line length 100, sorted imports, `from __future__ import annotations`).

## Non-Goals
No change to the vision prompt, model, cache or cap logic; no diagram/edge extraction (ticket 400 stays separate); no change to the default backend; no commits by the implementer.

## Execution Log

- 2026-12-05 (implementer). `src/voice_agent/rag/ocr.py`: `_run_ocr_vision` now returns a 4th `no_text` flag; new `_run_ocr_vision_or_fallback` (run_ocr's vision branch) and `_vision_local_fallback`; `_run_ocr_local` / `_record_provenance` gained the additive `fallback_from` / `fallback_reason` keys; `_local_engine_available()` factored out and `backend_with_fallback_available()` added; per-run thread-safe counters `vision_fallback_count()` / `vision_fallback_counts()` / `vision_fallback_line()` / `reset_vision_fallback_counts()`.
- `src/voice_agent/rag/ingest.py` (`_run_ocr_phase`): the availability check uses `backend_with_fallback_available()`, counters are reset at phase start, and the fallback line is printed only when N > 0.
- Fallback fires only when a local engine is installed AND yields usable text; otherwise the original `skipped vision ...` note is preserved, so an unreadable page is never reported as a fallback. A genuine `NO_TEXT` reply never falls back (AC 2). Reasons: `cap` (VisionCapError), `call` (VisionCallError / unusable empty reply), `nokey` (VisionCallError with no key file).
- `docs/ME4-PI-RUN.md`: new §2b "OCR backend policy" (recommended `OCR_BACKEND=vision` + `VISION_OCR_MAX_USD`, the fallback, the required Pi key).
- Test-isolation fix (no assertion weakened): `tests/rag/test_ocr_stage_b.py`'s autouse `_fake_ocr` now assigns `ocr._ENGINE` via `monkeypatch`, so the fake engine no longer leaks into later files (the new fallback consults the cached local engine and would otherwise read through the stale fake in two 336 tests).
- Tests: `tests/test_ocr_vision_fallback_432.py` (11 new, all green). `pytest tests -q -k "ocr or vision or ingest"` -> `414 passed, 1 skipped, 3074 deselected`. ruff format/check clean on all touched files.

