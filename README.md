# AI-231 ME4: a grounded document-QA voice agent on a laptop CPU and a Raspberry Pi

A spoken and text document assistant built on top of the ME3 laptop-CPU + Raspberry Pi 4 voice stack. Drop a folder or `.zip` of mixed files (PDF, DOCX, XLSX, PPTX, CSV, HTML, Markdown, scans) and ask questions aloud or from the terminal. Documents are parsed once by a standalone ingest step into a read-only SQLite + FTS5 corpus with spreadsheet formula evaluation, SQL side tables, vector diagram extraction, and local or OpenRouter Gemini vision OCR. Questions run through a grounded document lane with quote verification, a bounded agentic read/SQL loop, conflict detection, and deterministic analysis; short answers are spoken aloud (headline <= 45 words) while long answers and exported CSV/HTML tables land on a mobile-friendly LAN outbox page.

Read first: [`docs/FREEZE-DRAFT-2026-12-05.md`](docs/FREEZE-DRAFT-2026-12-05.md) (what ships, flag table, checklist), [`docs/TOMBSTONES.md`](docs/TOMBSTONES.md) (closed decisions — read before proposing changes), [`docs/QUICKSTART.md`](docs/QUICKSTART.md) (fresh clone to demo and your own zip), [`docs/CI-GATE.md`](docs/CI-GATE.md) (regression gate), [`docs/INGEST.md`](docs/INGEST.md) (standalone ingest and `DbIndex`), [`docs/EVAL-PROTOCOL-2026-12-04.md`](docs/EVAL-PROTOCOL-2026-12-04.md) (eval rules and final holdout), [`docs/HANDOFF-AGENT-PROMPT-2026-12-04-PM.md`](docs/HANDOFF-AGENT-PROMPT-2026-12-04-PM.md) (latest handoff), and [`docs/CLEANUP-PLAN-2026-12-05.md`](docs/CLEANUP-PLAN-2026-12-05.md) (freeze cleanup inventory). Full document list: [`docs/INDEX.md`](docs/INDEX.md).

## How a question flows

```
zip / folder -> ingest (text + xlsx formulas + vector diagrams + side SQL tables + OCR) -> corpus.db + .fts + .sheets.db
question     -> doc lane (wholedoc reader + quote verification) -> bounded loop / SQL / V2 analysis -> spoken headline (<= 45 words)
                                                                                                   |-> LAN outbox (full MD / HTML / CSV)
```

1. **Ingest:** `make ingest` (or the LAN upload UI via `make ui`) parses every file once into `corpus.db`, builds the FTS5 index (`corpus.db.fts`) and spreadsheet/DOCX side tables (`corpus.db.sheets.db`), and runs OCR (`local`, `vision`, or `auto`).
2. **Document lane:** `DbIndex` retrieves file windows and file cards; the reader verifies verbatim quotes and numbers before accepting an answer, and flags cross-file entity conflicts when `DOC_CONFLICT=1`.
3. **Loop / V2 analysis:** On misses or aggregate/comparison asks, the bounded cascade (`DOC_LOOP`) searches, reads segments, or runs read-only SQL over `.sheets.db` (and exports tables when `DOC_EXPORT=1`); `DOC_ANALYZE_V2` handles structured rollups, joins, and graph queries when enabled.
4. **Spoken answer + outbox:** Short factual answers are spoken directly; long, structured, or tabular answers speak a concise headline and publish the full Markdown/HTML/CSV entry to the LAN outbox (`DOC_OUTBOX=1`).

## Layout

| Folder | What is in it |
|---|---|
| `src/voice_agent/rag/` | standalone ingest writer (`ingest.py`), read-only `DbIndex`, direct readers, formula evaluator, SQL side-table builder (`sheet_sql.py`), vector diagrams, local & vision OCR (`ocr.py`, `vision_ocr.py`), zip guards |
| `src/voice_agent/ui/` | stdlib LAN upload UI (`upload_server.py` + self-contained `static/index.html`) |
| `src/voice_agent/mcp_servers/` | MCP servers for docs, web search/grounding, home, music, code sandbox, delegate |
| `src/doc_chat/`, `src/lan_speech/` | live voice client (VAD, barge-in, echo guard, addressee gate) and laptop speech server (Parakeet STT, Kitten TTS) |
| `pipeline/` | separate `uv` project and venv (`pipecat-ai`): `agent_server.py`, `doc_reader.py`, `doc_loop.py`, `doc_analyze_v2.py`, `doc_conflict.py`, `intent_parser.py`, `hard_mode.py`, `outbox.py`, `outbox_ui.py` |
| `examples/` | bundled synthetic 2-file sample corpus (`examples/sample-corpus/`) for offline `make demo` |
| `scripts/` | `ci_gate.py`, `ask_docs.py`, `ocr_status.py`, `qwen_rubric_judge.py`, stack launchers (`scripts/stack/`), retired experiments (`scripts/experiments/`) |
| `eval/` | dev and burned regression sets (`golden/`, `me4zip_*`, `me3_general/`, `upd_brief/`), plus the sealed `final_holdout/` (never opened; aggregates only after freeze) |
| `tests/`, `pipeline/tests/` | offline unit and integration tests (root `.venv` and `pipeline/.venv`) |
| `docs/` | freeze draft, tombstones, eval protocol, quickstart, tickets (`docs/tickets/`), research (`docs/research/`), archived historical notes (`docs/archive/`) |

## Setup

```bash
make setup             # uv sync (.venv) + make pipeline-sync (pipeline/.venv) + checks secret filenames
```

`make setup` checks for secret files by filename only (`~/.secrets/google-ai-studio/api-key.txt`, `~/.secrets/openrouter/api-key.txt`, `~/.secrets/tavily/api-key.txt`, `~/.config/lan_speech_token`) and never reads or prints their values. No keys are needed for `make demo` or `make freeze-check`.

Do not run `uv run` or `uv sync` from a copied or symlinked tree; use the real repository.

## Make recipes

`make help` lists every target. Free means no API spend. "Needs you" means a microphone or live hardware.

| Recipe | What it does | Cost |
|---|---|---|
| `make setup` | sync root `.venv` and `pipeline/.venv`, check secret file names (never prints values) | free |
| `make demo` (`OUT=out/demo`) | ingest `examples/sample-corpus` and ask two questions end to end offline using fakes | free |
| `make freeze-check` | ruff lint + format check on shipped code + root and pipeline test suites (one-screen PASS/FAIL) | free |
| `make ingest ZIP=<zip or folder>` (`OUT=out/corpus`, `OCR=auto\|local\|vision`, `VISION_MAX_USD=0.10`) | parse documents, build FTS5 + `.sheets.db`, and run OCR (`OCR=auto` uses vision when OpenRouter key exists, else local) | free (`local`) / spends (`vision`, capped) |
| `make ocr-status` (`OUT=out/corpus`) | print `read`, `pending`, `skipped`, `unread` OCR image counts from `corpus.db` | free |
| `make ask Q="..."` (`OUT=out/corpus`, `ANSWERER=qwen\|fake\|gemini\|openrouter`, `MAX_USD=`) | ask one question through the real document lane; prints `Answer:`, `Status:`, `Files:` | free (`qwen`/`fake`) / spends (`gemini`/`openrouter`, cap required) |
| `make ui` (`PORT=8780`, `UI_WORKSPACE=~/me4-workspace`) | start the stdlib LAN upload UI (drop files/zip, pick OCR mode, poll status, download `corpus.db`) | free |
| `make outbox` (`PORT=8765`, `OUTBOX_DIR=~/.cache/me4/outbox`) | serve the mobile-friendly LAN outbox folder (search, badges, downloads, 15 s auto-refresh) | free |
| `make eval-regression` (`GOLDEN=eval/me4zip_sealed`, `CORPUS_DIR=out/sql-corpus`, `OUT=out/eval-regression`) | run the free local Qwen regression battery via `scripts/ci_gate.py` with the freeze flag set | free (local Qwen relay) |
| `make eval-judge RUN=<out dir> GOLD=<eval dir>` | run the local Qwen rubric judge on open-ended rows in `RUN` against `GOLD` | free (local Qwen relay) |
| `make check-all` / `make test-all` | full ruff + mypy and full pytest suites for root and `pipeline/` | free |
| `make pi-detect`, `make up` / `make run`, `make talk`, `make down`, `make status` | voice + document stack (`ME4_UI=1` adds upload UI, `DOC_OUTBOX=1` enables outbox) | live audio, needs you |
| `make text-up`, `make text`, `make text-down` | text-only local agent server and terminal chat (`NO_ROUTER=1` for Gemini only) | free (local) / spends (cloud LLM) |
| `make pi-sync`, `make pi-mode MODE=...`, `make pi-env`, `make pi-firewall`, `make pi-tune` | Pi deployment and configuration | touches the Pi, ask first |

## Test it yourself, in this order

1. **Offline end-to-end demo (free, ~15 s).**
   ```bash
   make demo
   ```
   Expected: ingests the 2 synthetic files in `examples/sample-corpus/` (5 chunks, 0 images), prints `OCR complete: 1`, and answers both sample questions with `Status: accepted` citing `policies.md` (`$65 per day`) and `inventory.csv` (`USB-C Hub 7-Port`, `stock: 0`, `unit_price_usd: 39.00`).

2. **Code quality and test suites (free, ~3 min).**
   ```bash
   make freeze-check
   ```
   Expected: prints a one-screen summary with `PASS` for `ruff check`, `ruff format --check`, `root pytest`, and `pipeline pytest`, exiting `0`.

3. **Ingest your own zip or folder and inspect OCR (free with `OCR=local`).**
   ```bash
   make ingest ZIP=/path/to/docs.zip OUT=out/my-corpus OCR=local
   make ocr-status OUT=out/my-corpus
   ```
   Expected: writes `out/my-corpus/corpus.db`, `.fts`, and `.sheets.db`, prints file/chunk counts and RSS, and `ocr-status` lists `total`, `read`, `pending`, `skipped`, and `unread` image counts. For scanned pages with an OpenRouter key in `~/.secrets/openrouter/api-key.txt`, pass `OCR=auto` or `OCR=vision VISION_MAX_USD=0.10`. Or run `make ui` and drop the zip in a browser at `http://<LAN-IP>:8780/`.

4. **Ask a question through the real document lane (free with local Qwen relay or `ANSWERER=fake`).**
   ```bash
   make ask Q="What is the travel meal per-diem?" OUT=out/demo ANSWERER=fake
   make ask Q="What is the equipment approval threshold?" OUT=out/demo ANSWERER=qwen
   ```
   Expected: prints `Answer:`, `Status: accepted`, and `Files: policies.md`. Paid cloud runs (`ANSWERER=gemini` or `openrouter`) refuse to run without `MAX_USD=<cap>`.

5. **Regression battery against local Qwen (free, needs local Qwen relay on `:18080`).**
   ```bash
   make eval-regression GOLDEN=eval/me4zip_sealed CORPUS_DIR=out/sql-corpus OUT=out/eval-sealed
   ```
   Expected: runs `scripts/ci_gate.py --stage questions --reuse-corpus --answerer qwen` with `FREEZE_FLAGS` and writes `report.json` and `report.md` (accuracy beside right-file rate, decoys refused, latency). For rubric rows, follow with `make eval-judge RUN=out/eval-sealed GOLD=eval/me4zip_sealed_hard`.

6. **Outbox viewer and full voice stack (optional, needs hardware for voice).**
   ```bash
   make outbox PORT=8765
   ME4_UI=1 DOC_OUTBOX=1 make run
   ```
   Expected: `make outbox` serves the responsive outbox index on port `8765`; `make run` starts the voice + document stack (and upload UI / outbox when those opt-in flags are set). Stop with `make down`.

## Flags

All answering, ingest, OCR, hard-mode, and outbox feature flags — along with their defaults, evidence, and open risks — are tracked in the flag table of [`docs/FREEZE-DRAFT-2026-12-05.md`](docs/FREEZE-DRAFT-2026-12-05.md) and inventoried in [`docs/CLEANUP-PLAN-2026-12-05.md`](docs/CLEANUP-PLAN-2026-12-05.md). Closed flag decisions (`DOC_INTENT_COUNTS`, `DOC_TRUNC_GUARD`, `DOC_SQL_AUTHOR`, `DOC_ANALYZE`) are recorded in [`docs/TOMBSTONES.md`](docs/TOMBSTONES.md).

## Results

Headline numbers: deferred until the freeze (pending changes to the hard questions); see docs/FREEZE-DRAFT-2026-12-05.md for the current dev numbers.

## Rules for working here

Add files to git by explicit path only, never `git add -A` (`.venv`, `pipeline/.venv`, and `out` are symlinks in worktrees and must never be committed). Do not push without the owner's word, and never move tag `me4-rc-2026-11-27`. Never open `eval/final_holdout/` or tune on it. Never read or print anything under `~/.secrets/`. Never start paid runs without an explicit spend cap. Details: [`docs/TOMBSTONES.md`](docs/TOMBSTONES.md).
