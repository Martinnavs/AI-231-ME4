# Ticket 443: Makefile Recipes, `scripts/ask_docs.py`, and Synthetic `examples/` Corpus

Read `docs/TOMBSTONES.md` and `docs/FREEZE-DRAFT-2026-12-05.md` first.

## Problem
Anyone (human or agent) cloning ME4 needs a small, consistent set of `make` recipes to set up environments, ingest a zip/folder with chosen OCR mode, inspect OCR progress, ask a single question through the real document lane, launch the upload UI or outbox viewer, run the free regression battery and rubric judge, run a one-screen freeze check, and run an offline end-to-end demo over a bundled synthetic sample corpus.

## Design
1. Synthetic sample corpus under `examples/sample-corpus/` (2 synthetic files, NO real data from `me4.zip`):
   - `examples/sample-corpus/inventory.csv`: 6 rows of fictional office-supply inventory (`sku,item,category,stock,unit_price_usd,reorder_level`) with clear numbers (e.g. `SUP-101,Blue Gel Pens (Box),Stationery,42,8.50,15`, ..., one out-of-stock item with `stock=0`, etc.).
   - `examples/sample-corpus/policies.md`: short fictional office handbook (~20 lines) covering travel meal per-diem (`$65 per day`), equipment approval threshold (`$500`), IT helpdesk hours (`08:00 to 18:00 Monday through Friday`), and contact (`ops@acme-demo.invalid`).
2. Helper script `scripts/ask_docs.py`:
   - Reuses `scripts/ci_gate.py::_make_default_ask_fn` (import `ci_gate` directly — do NOT duplicate `DbIndex` / `read_documents` / `doc_loop` / `doc_analyze_v2` / `doc_conflict` wiring).
   - CLI: `pipeline/.venv/bin/python scripts/ask_docs.py --out <dir-or-db> --question "..." [--answerer qwen|gemini|openrouter|fake] [--flags KEY=VAL,...] [--lane wholedoc|legacy] [--budget-s 15] [--max-usd 0.05] [--today YYYY-MM-DD] [--json]`.
   - Resolves `--out`: accepts either a directory containing `corpus.db` (and optional `corpus/` subdir) or a direct path to a `.db` file.
   - Default flags match `docs/FREEZE-DRAFT-2026-12-05.md` recommended answering flags: `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_LOOP_SQL_DEDUP=1,DOC_READER_RETRY=1,DOC_QUOTE_NORM=1,DOC_INTENT_COMPARE=1,DOC_CONFLICT=1`.
   - Applies `--flags` cleanly to `os.environ` (saving/restoring in a helper so tests stay clean) and passes the corresponding booleans (`multifile`, `doc_loop`, `doc_bridge`, `doc_analyze_v2`, `doc_conflict`, `doc_sql_dedup`, `doc_export`) to `ci_gate._make_default_ask_fn`.
   - Paid answerers (`gemini`, `openrouter`) require `--max-usd` (refuse with exit code 2 before any call if omitted).
   - `--answerer fake` (offline mode for `make demo` and unit tests): injects an offline fake transport into `_make_default_ask_fn` (zero network!) that parses the `<context>` passages in the reader user prompt, finds the best matching line for the question, and returns a valid `READER_SCHEMA` JSON reply (`{"status":"answered","answer":...,"spoken":...,"quotes":[{"file":...,"quote":...}],"files":[...]}`) with a verbatim substring quote from the passage so the REAL `read_documents` verification gate accepts it!
   - Prints a clean human-readable output:
     - `Answer: <spoken>`
     - `Status: <status>`
     - `Files: <comma-separated cited files, or (none)>`
     (or JSON when `--json` is passed).
3. Helper script `scripts/ocr_status.py` (tiny, offline, stdlib sqlite3 only):
   - CLI: `.venv/bin/python scripts/ocr_status.py <out-dir-or-db> [--json]`
   - Reads the `images` table (and `files` count) from `<out>/corpus.db` (or direct `.db` path) in read-only mode.
   - Prints clear counts of `read`, `pending`, `skipped`, `unread`, `total` images, plus `ocr_complete` from `meta` (never prints secrets; exits 2 with a helpful message if the DB is missing).
4. `Makefile` additions and updates (keep EVERY existing target working unchanged; use ME3 style `## (laptop|Pi, free|spends) ...` comments so `make help` lists them cleanly):
   - Add new `.PHONY` entries: `setup ingest ocr-status ask ui outbox eval-regression eval-judge freeze-check demo run`.
   - `setup`: `## (laptop, network, once) sync root and pipeline venvs and check secret file names (never prints values)`
     - Runs `uv sync` and `$(MAKE) pipeline-sync`, then checks existence by FILENAME ONLY of `~/.secrets/google-ai-studio/api-key.txt`, `~/.secrets/openrouter/api-key.txt`, `~/.secrets/tavily/api-key.txt`, `~/.config/lan_speech_token` (printing `[present]` or `[missing]` + file path, NEVER reading or printing file contents).
   - `ingest`: `## (laptop|Pi, free unless OCR=vision) ingest ZIP=<zip or folder> [OUT=out/corpus] [OCR=local|vision|auto] [VISION_MAX_USD=0.10]`
     - Requires `ZIP` (fails cleanly with usage message if empty). Default `OUT=out/corpus`, `OCR=auto`, `VISION_MAX_USD=0.10`.
     - Creates `$(OUT)` dir; resolves `OCR`:
       - `OCR=local`: `OCR_BACKEND=local`
       - `OCR=vision`: `OCR_BACKEND=vision VISION_OCR_MAX_USD=$(VISION_MAX_USD)`
       - `OCR=auto`: checks if `~/.secrets/openrouter/api-key.txt` exists and is non-empty (`test -s`); if so sets `OCR_BACKEND=vision VISION_OCR_MAX_USD=$(VISION_MAX_USD)` (note: switches to `OCR_BACKEND=auto` once ticket 432 lands; prints which backend was chosen), else `OCR_BACKEND=local`.
     - Runs `VOICE_AGENT_RAG_SHEET_SQL=1 PYTHONPATH=src .venv/bin/python -m voice_agent.rag.ingest "$(ZIP)" --out "$(OUT)/corpus.db" --ocr`.
   - `ocr-status`: `## (laptop|Pi, free) show pending/read/skipped OCR image counts for OUT=<dir or db>`
     - Runs `.venv/bin/python scripts/ocr_status.py "$(or $(OUT),out/corpus)"`.
   - `ask`: `## (laptop|Pi, free with ANSWERER=qwen|fake; spends with gemini) ask one question Q="..." [OUT=out/corpus] [ANSWERER=qwen] [MAX_USD=]`
     - Requires `Q` (fails cleanly with usage message if empty). Runs `pipeline/.venv/bin/python scripts/ask_docs.py --out "$(or $(OUT),out/corpus)" --question "$(Q)" --answerer "$(or $(ANSWERER),qwen)" $(if $(MAX_USD),--max-usd "$(MAX_USD)") $(if $(FLAGS),--flags "$(FLAGS)")`.
   - `ui`: `## (laptop|Pi, free) start the LAN document upload UI [PORT=8780] [UI_WORKSPACE=~/me4-workspace]`
     - Runs `PYTHONPATH=src .venv/bin/python -m voice_agent.ui.upload_server --port "$(or $(PORT),8780)"`.
   - `outbox`: `## (laptop|Pi, free) serve the LAN outbox folder [PORT=8765] [OUTBOX_DIR=~/.cache/me4/outbox]`
     - Runs `PYTHONPATH=pipeline/src pipeline/.venv/bin/python -c 'from pathlib import Path; import signal, time; from voice_pipeline import outbox; d = outbox.resolve_outbox_dir(); d.mkdir(parents=True, exist_ok=True); box = outbox.Outbox(d); box._refresh_index_locked(); port = int("$(or $(PORT),8765)"); srv = outbox.serve(d, port=port); assert srv is not None, f"could not bind port {port}"; print(f"outbox: {outbox.site_url(port)} ({d})", flush=True); signal.pause()'` (cleanly initializes `index.html` and serves until Ctrl-C).
   - `eval-regression`: `## (laptop, free, needs local Qwen relay) run the Qwen regression battery via scripts/ci_gate.py [GOLDEN=eval/me4zip_sealed] [CORPUS_DIR=out/sql-corpus] [OUT=out/eval-regression]`
     - Copies `$(CORPUS_DIR)/corpus` and `$(CORPUS_DIR)/corpus.db*` into `$(OUT)` (or uses `--reuse-corpus` if `$(OUT)/corpus.db` already exists), then runs `CI_GATE_BUDGET_S=15 .venv/bin/python scripts/ci_gate.py --stage questions --reuse-corpus --answerer qwen --tier all --golden "$(GOLDEN)" --flags "$(FREEZE_FLAGS)" --out "$(OUT)"`.
     - Define `FREEZE_FLAGS ?= DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_LOOP_SQL_DEDUP=1,DOC_READER_RETRY=1,DOC_QUOTE_NORM=1,DOC_INTENT_COMPARE=1,DOC_CONFLICT=1`.
   - `eval-judge`: `## (laptop, free, needs local Qwen relay) run the Qwen rubric judge on RUN=<out dir> GOLD=<eval dir> [JUDGE_OUT=<RUN>/rubric_judge.json]`
     - Validates `RUN` and `GOLD` are set, runs `.venv/bin/python scripts/qwen_rubric_judge.py "$(or $(JUDGE_OUT),$(RUN)/rubric_judge.json)" "$(RUN):$(GOLD)"`.
   - `freeze-check`: `## (laptop, free) ruff lint + format check + root and pipeline test suites; prints one-screen PASS/FAIL`
     - Runs ruff check + ruff format --check (using `RUFF ?= $(shell command -v ruff || echo .venv/bin/ruff)` on touched/key ME4 modules or configured targets), root pytest (`-k "ci_gate or sheet_sql or ocr or upload"`), and pipeline pytest (`-k "outbox or doc_reader or loop or hard_mode or analyze"`), printing a clean one-screen summary table with PASS/FAIL and exiting non-zero if any gate fails.
     - Note: check `$(RUFF)` cleanly so it works with `.venv/bin/ruff`, `ruff` on PATH, or `RUFF=/path/to/ruff` override!
   - `demo`: `## (laptop|Pi, free, offline) ingest examples/sample-corpus and ask two questions end to end offline`
     - Ingests `examples/sample-corpus` into `$(or $(OUT),out/demo)/corpus.db` with `VOICE_AGENT_RAG_SHEET_SQL=1 OCR_BACKEND=local`, prints `ocr-status`, asks 2 synthetic questions against `examples/sample-corpus` via `scripts/ask_docs.py --answerer fake` (e.g., Question 1 about the travel meal per-diem from `policies.md`, Question 2 about the out-of-stock item or pen stock from `inventory.csv`), and prints a 2-line tip showing how to ask with a live model (`make ask Q="..." OUT=out/demo ANSWERER=qwen`).
   - Update `up` help comment and add `run` alias:
     - Update `up:` help comment to mention the document path and optional `ME4_UI=1` / `DOC_OUTBOX=1`.
     - Add `run: up ## (laptop) alias for make up (voice + document stack; ME4_UI=1 starts upload UI, DOC_OUTBOX=1 enables outbox)`
     - In `scripts/stack/up.sh` and `scripts/stack/down.sh` (small additive hooks ONLY): when `ME4_UI=1`, start `voice_agent.ui.upload_server` in `up.sh` (and stop `ui` by PID file in `down.sh`); when `DOC_OUTBOX=1`, pass `DOC_OUTBOX=1` through to the agent server (note `agent_server.py` already starts the outbox HTTP server when `DOC_OUTBOX=1` is set — just export `DOC_OUTBOX` and log the outbox URL in `up.sh`!). Do NOT change default startup when `ME4_UI` and `DOC_OUTBOX` are unset/0.

## Files
- examples/sample-corpus/inventory.csv (new)
- examples/sample-corpus/policies.md (new)
- scripts/ask_docs.py (new)
- scripts/ocr_status.py (new)
- Makefile (edit)
- scripts/stack/up.sh (small additive hook for ME4_UI=1 / DOC_OUTBOX=1 only)
- scripts/stack/down.sh (small additive hook to stop `ui` PID file only)
- tests/test_makefile_and_ask_443.py (new)
- docs/tickets/443-makefile-and-demo.md (append Execution Log)
- .scratch/handoff/443-agy-result.md (new)

## Acceptance Criteria
1. `examples/sample-corpus/` has 2 synthetic files (`inventory.csv` and `policies.md`), zero real data from `me4.zip`.
2. `scripts/ask_docs.py` imports and reuses `scripts/ci_gate.py::_make_default_ask_fn` (no duplicated reader/loop wiring), supports `--answerer fake` completely offline, refuses paid answerers without `--max-usd`, and prints `Answer:`, `Status:`, `Files:`.
3. `scripts/ocr_status.py` reads `images` and `meta` from `corpus.db` in read-only mode and reports `read`, `pending`, `skipped`, `unread`, `total` (both text and `--json`).
4. `Makefile` preserves all existing targets unchanged, adds `setup`, `ingest`, `ocr-status`, `ask`, `ui`, `outbox`, `eval-regression`, `eval-judge`, `freeze-check`, `demo`, `run` with ME3-style `## (laptop|Pi, free|spends) ...` comments, and `make setup` checks secret files by filename only without ever reading or printing values.
5. `scripts/stack/up.sh` and `down.sh` leave default behavior unchanged when `ME4_UI` and `DOC_OUTBOX` are unset/0, and add clean opt-in `ME4_UI=1` / `DOC_OUTBOX=1` handling.
6. Offline tests in `tests/test_makefile_and_ask_443.py` verify: `scripts/ocr_status.py` on a synthetic sqlite DB, `scripts/ask_docs.py --answerer fake` end-to-end against an ingested `examples/sample-corpus` (or fixture DB), paid-answerer `--max-usd` guard, and `Makefile` target presence + `setup` never reading secret contents.
7. Ruff-clean by construction (`from __future__ import annotations`, sorted imports, line length <= 100). You run NO python/pytest/ruff; write the files, verify statically against AC 1-7, append to Execution Log, and write `.scratch/handoff/443-agy-result.md`.

## Non-Goals
No editing of `scripts/ci_gate.py`, `ingest.py`, `ocr.py`, `agent_server.py`, or any other branch-owned module; no paid API calls; no real corpus data in `examples/`; no git commits.

## Execution Log

- 2026-12-05 (agy): Implemented ticket 443 deliverables and verified statically against AC 1-7 (no python/pytest/ruff executed per ticket constraint):
  - Created synthetic sample corpus `examples/sample-corpus/inventory.csv` (6 synthetic office-supply rows, including `stock=0` row `SUP-104`) and `examples/sample-corpus/policies.md` (19-line fictional Acme Demo handbook).
  - Created `scripts/ocr_status.py` (stdlib `sqlite3` read-only mode `?mode=ro` + `PRAGMA query_only = ON`) reporting `read`, `pending`, `skipped`, `unread`, `total`, `files`, and `ocr_complete` in text and `--json` formats (exit 2 on missing/invalid DB).
  - Created `scripts/ask_docs.py` importing and reusing `scripts/ci_gate.py::_make_default_ask_fn`, `parse_flags`, and `_flag_on`, applying freeze default flags via `_scoped_env`, enforcing `--max-usd > 0` (exit 2) for `gemini`/`openrouter`, implementing offline `FakeAskTransport` for `--answerer fake` (emitting schema-appropriate verbatim quotes), and printing `Answer:`, `Status:`, `Files:` (or `--json`).
  - Updated `Makefile` keeping all existing targets intact, updating `up` help comment, adding `run: up` and `setup`, `ingest`, `ocr-status`, `ask`, `ui`, `outbox`, `eval-regression`, `eval-judge`, `freeze-check`, `demo` with ME3-style `## (...)` comments, and filename-only secret existence checks (`[ -e ... ]`) in `setup`.
  - Updated `scripts/stack/up.sh` and `scripts/stack/down.sh` with opt-in `ME4_UI=1` (`start_ui` + `ui` PID marker/stop) and `DOC_OUTBOX=1` passthrough/logging without changing default behavior when unset or `0`.
  - Created offline test suite `tests/test_makefile_and_ask_443.py` covering sample corpus, `ocr_status.py`, `ask_docs.py --answerer fake` end-to-end, `--max-usd` guard, `Makefile` targets + `setup` secret safety, and `up.sh`/`down.sh` hooks.
  - Verified max line lengths (`<= 100`) with `wc -L` and diff with `git status --short` / `git diff`.
- 2026-12-05 (agy, FIX REQUEST 1):
  - Added `demo_dir.mkdir(parents=True, exist_ok=True)` in `tests/test_makefile_and_ask_443.py` (`test_ask_docs_fake_end_to_end_sample_corpus`) before calling `ingest(...)` so `ingest._check_disk_governor` does not hit `FileNotFoundError` on `os.statvfs(out.parent)`.
  - Updated `Makefile` to define `RUFF_PATHS ?= src pipeline/src scripts/ask_docs.py scripts/ocr_status.py` and run `"$(RUFF)" check $(RUFF_PATHS)` and `"$(RUFF)" format --check $(RUFF_PATHS)` in `freeze-check`, leaving all other targets unchanged.
  - Re-checked line lengths via `wc -L` (`tests/test_makefile_and_ask_443.py`: 100, `scripts/ask_docs.py`: 97, `scripts/ocr_status.py`: 98) and inspected edits via `sed -n`; no python/pytest/ruff run per constraint.

## FIX REQUEST 1
1. `tests/test_makefile_and_ask_443.py` (`test_ask_docs_fake_end_to_end_sample_corpus`): create `demo_dir.mkdir(parents=True, exist_ok=True)` BEFORE calling `ingest(REPO / "examples" / "sample-corpus", db_path, ...)` — `ingest._check_disk_governor` calls `os.statvfs(out.parent)` which failed with `FileNotFoundError` because `demo_dir` did not exist yet.
2. `Makefile` (`freeze-check`): define `RUFF_PATHS ?= src pipeline/src scripts/ask_docs.py scripts/ocr_status.py` and run `"$(RUFF)" check $(RUFF_PATHS)` and `"$(RUFF)" format --check $(RUFF_PATHS)` instead of `.` (pre-existing legacy scripts/tests outside this ticket have 295 lint issues and 21 unformatted files; the 172 shipped files in `$(RUFF_PATHS)` pass cleanly). Keep every other target unchanged.
3. Append a brief FIX REQUEST 1 entry to `## Execution Log` and update `.scratch/handoff/443-agy-result.md`.
