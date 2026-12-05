# Neon p440 Packaging & Freeze Readiness Report (2026-12-05)

Branch: `exp/p440` (unpushed, unmerged, cut from `v2/main` @ `036430c`).

## Built
- **A. Cleanup plan & SAFE-NOW moves:** `docs/CLEANUP-PLAN-2026-12-05.md`; archived 18 superseded docs under `docs/archive/` (`docs/archive/README.md`) and moved 2 zero-ref scripts (`me4_tempted_old.py`, `run_gemini_sufficiency.sh`) to `scripts/experiments/`; all code moves marked `LATER`.
- **B. Makefile recipes + helpers + demo (ticket 443):** `Makefile` (`setup`, `ingest`, `ocr-status`, `ask`, `ui`, `outbox`, `eval-regression`, `eval-judge`, `freeze-check`, `demo`, `run`, updated `up`), `scripts/ask_docs.py` (reuses `ci_gate._make_default_ask_fn`), `scripts/ocr_status.py`, synthetic `examples/sample-corpus/` (`inventory.csv`, `policies.md`), opt-in `ME4_UI=1`/`DOC_OUTBOX=1` hooks in `scripts/stack/{up,down}.sh`.
- **C. LAN upload UI (ticket 441):** stdlib `src/voice_agent/ui/upload_server.py` + `static/index.html` (light/dark, drag-drop, Auto/Local/Vision OCR radios + spend cap + key present/missing badge, live status polling, DB-provenance actual backend, doc list, `corpus.db` download, zip-slip/traversal/size/method guards).
- **D. Finalized outbox UI (ticket 442):** `pipeline/src/voice_pipeline/outbox_ui.py` behind a 15-line additive `try/except` fallback in `outbox.py` (newest first, search filter, `HTML`/`MD`/`CSV` badges, downloads, relative times, 15 s auto-refresh, light/dark, escaped).
- **E. Docs:** ME3-format `README.md` (no headline numbers), `docs/QUICKSTART.md` (<= 10 lines/step), pointer updates in `docs/INDEX.md` and `docs/HANDOFF.md`.

## Tests & Verification
- New offline tests: `tests/test_upload_ui_441.py` (10 passed), `pipeline/tests/test_outbox_ui_442.py` (5 passed; 54/54 with `test_outbox_418.py` + `test_doc_loop_export_419.py`), `tests/test_makefile_and_ask_443.py` (8 passed).
- `make freeze-check`: **PASS** — `ruff check` + `ruff format --check` (172 files), root pytest `439 passed, 21 skipped`, pipeline pytest `663 passed, 1 skipped`; `mypy` clean on `outbox_ui.py`/`outbox.py`.
- **Replicability check** (`git clone --local --no-hardlinks` to `/tmp/claude-1077000508/me4-rep-p440-clean`): `make help` (42 targets), `make -n setup`, and with linked venvs `make demo` (2/2 `Status: accepted`) and `make freeze-check` (**PASS**, 439 root + 663 pipeline) all exited 0 offline. On a fresh machine without linked venvs, `make setup` needs network once (`uv sync` + `pipeline-sync`).

## Freeze Merge Notes (Expected Conflicts & Open Items)
- `pipeline/src/voice_pipeline/outbox.py`: only 15 additive lines (try/except import + 3 delegation guards); trivial merge if another branch edits `outbox.py`.
- `Makefile`, `README.md`, `docs/INDEX.md`, `docs/HANDOFF.md`, `scripts/stack/{up,down}.sh`: small/additive edits; no edits to `doc_loop.py`, `doc_analyze_v2.py`, `agent_server.py`, `ocr.py`, `ingest.py`, `hard_mode.py`, `ci_gate.py`.
- Once `exp/h432` (vision-with-local-fallback `OCR_BACKEND=auto`) merges, flip `Makefile` `ingest` `OCR=auto` to pass `OCR_BACKEND=auto` directly (UI already passes `OCR_BACKEND=auto` and reports DB provenance).

## What a Fresh User Types
```bash
git clone <repo-url> AI-231-ME4 && cd AI-231-ME4
make setup && make demo && make freeze-check
make ingest ZIP=/path/to/docs.zip OUT=out/my-corpus OCR=auto VISION_MAX_USD=0.10
make ui PORT=8780    # or: make ask Q="..." OUT=out/my-corpus ANSWERER=qwen
```
