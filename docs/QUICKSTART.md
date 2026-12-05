# ME4 Quickstart: Fresh Clone to Demo and Your Own Zip

## 1. Prerequisites
- Linux x64 (laptop) or Raspberry Pi 4 (64-bit OS, 4 GB RAM).
- Python 3.12+, `git`, `make`, and [`uv`](https://docs.astral.sh/uv/).
- Optional for local scanned-PDF OCR: `tesseract-ocr` (`sudo apt install tesseract-ocr`) or RapidOCR models in `assets/ocr/`.
- No API keys are needed for the offline demo or the unit test suite.

## 2. Clone and create both Python environments
```bash
git clone <repo-url> AI-231-ME4 && cd AI-231-ME4
make setup
```
- `make setup` runs `uv sync` (root `.venv` for ingest/OCR/UI) and `make pipeline-sync` (`pipeline/.venv` for the Pipecat document agent).
- It prints `[present]` or `[missing]` for expected secret file names only; it never reads or prints key values.
- Inspect all recipes at any time with `make help` (or dry-run setup with `make -n setup`).

## 3. Run the offline demo (free, ~15 s)
```bash
make demo
```
- Ingests the 2 synthetic files in `examples/sample-corpus/` (`inventory.csv`, `policies.md`) into `out/demo/corpus.db` + `.fts` + `.sheets.db`.
- Prints OCR status (`total=0`, `OCR complete: 1`) and runs two questions end to end through the real document lane with an offline fake model.
- Expect `Status: accepted` citing `policies.md` (`$65 per day`) and `inventory.csv` (`USB-C Hub 7-Port`, `stock: 0`, `unit_price_usd: 39.00`).

## 4. Verify the installation (free, ~3 min)
```bash
make freeze-check
```
- Runs `ruff check` and `ruff format --check` on shipped code, plus the root (`ci_gate`, `sheet_sql`, `ocr`, `upload`) and pipeline (`outbox`, `doc_reader`, `loop`, `hard_mode`, `analyze`) pytest suites.
- Expect a one-screen summary with `PASS` on all four rows and exit code `0`.

## 5. Place API keys (by filename only; skip if staying fully local)
Store each key as a single-line plain-text file with `chmod 600` under `~/.secrets/` (never commit or print them):
- Gemini (production answering): `~/.secrets/google-ai-studio/api-key.txt`
- OpenRouter (vision OCR, failover, GLM hard mode ("use GLM")): `~/.secrets/openrouter/api-key.txt`
- Tavily (optional web search): `~/.secrets/tavily/api-key.txt`
- Shared laptop/Pi session token (voice stack only): `~/.config/lan_speech_token`

## 6. Choose an OCR mode and ingest your own `.zip` or folder
```bash
make ingest ZIP=/path/to/my-docs.zip OUT=out/my-corpus OCR=auto VISION_MAX_USD=0.10
make ocr-status OUT=out/my-corpus
```
- `OCR=local`: free, offline RapidOCR/Tesseract only (never calls OpenRouter).
- `OCR=vision`: OpenRouter Gemini vision OCR (`OCR_BACKEND=vision`), capped by `VISION_OCR_MAX_USD` (default `$0.10`, tracked across runs in `out/vision_ocr_ledger.csv`).
- `OCR=auto` (recommended): uses vision with the spend cap when `~/.secrets/openrouter/api-key.txt` exists and is non-empty, otherwise falls back to `local`.
- `make ocr-status OUT=out/my-corpus` prints `read`, `pending`, `skipped`, and `unread` image counts from `corpus.db`.

## 7. Or upload from a browser on your LAN
```bash
make ui PORT=8780
```
- Open `http://<LAN-IP>:8780/` on your laptop or phone to drag-and-drop files or a `.zip`, pick a corpus name and OCR radio option (`Auto`, `Local only`, `Gemini vision only` with spend cap), and watch live progress.
- The page shows whether the OpenRouter key file is present/missing (never the key), reports which OCR backend actually ran from DB provenance, lists indexed documents, and offers a `corpus.db` download and a link to the outbox.
- Files are written only under `UI_WORKSPACE` (default `~/me4-workspace`), bounded by `UI_MAX_MB` (default `200`).

## 8. Ask questions and view long answers in the outbox
```bash
make ask Q="What is the travel meal per-diem?" OUT=out/demo ANSWERER=qwen
make outbox PORT=8765
```
- `ANSWERER=qwen` uses the free local Qwen relay (`http://127.0.0.1:18080/v1`); `ANSWERER=fake` runs offline for smoke tests.
- Cloud runs (`ANSWERER=gemini` or `openrouter`) require an explicit cap: `make ask Q="..." OUT=out/my-corpus ANSWERER=gemini MAX_USD=0.05`.
- `make outbox` serves long Markdown/HTML answers and exported CSV tables at `http://<LAN-IP>:8765/` (newest first, search filter, badges, 15 s auto-refresh).
- Full voice + document stack: `ME4_UI=1 DOC_OUTBOX=1 make run` (stop with `make down`).

## 9. Put your corpus on the Pi (spoken questions about your documents)
The agent on the Pi answers document questions from the corpus named by `--docs-db` / `--docs-dir` in `AGENT_ARGS` in the Pi's own `config/pi.env`. That file is never overwritten by `make pi-sync`, so a Pi that was set up earlier keeps pointing at whatever corpus it had then (the ME3 `~/pi-check/work4` one, before this was added), and spoken questions never reach your files.

Ingest on the laptop, then ship code and corpus together:
```bash
make ingest ZIP=~/Downloads/me4.zip OUT=out/me4 OCR=local        # makes corpus.db, corpus.db.fts, corpus.db.sheets.db
PI_REF=origin/main PI_CORPUS=out/me4 PI_CORPUS_RAW=<folder holding the raw files, e.g. the unzipped me4/ parent> make pi-sync
```
- `PI_CORPUS` is the ingest output folder. `PI_CORPUS_RAW` is the folder the corpus's `rel_key` paths are relative to (for `me4/foo.pdf` it is the parent of `me4/`).
- It copies `corpus.db`, `corpus.db.fts`, `corpus.db.sheets.db`, `corpus.db.insights.md` and the raw files to `~/me4-corpus/` on the Pi (change with `PI_CORPUS_DEST`), rewrites only the two docs flags in the Pi's `AGENT_ARGS` (the rest is kept, the previous file is saved as `config/pi.env.bak`), and restarts the agent.
- `corpus.db.fts` is required: without it the docs server exits at start and `pi-agent` restarts in a loop. `make pi-sync` refuses a corpus folder that lacks it.
- After every sync it prints `verify: docs DB on the Pi: <path>`, or a `WARNING` when `AGENT_ARGS` has no `--docs-db` or the file is missing. Without `PI_CORPUS` the corpus on the Pi is left as it is.
- Check by hand: `ssh <pi> 'ps -eo args | grep mcp_servers.docs'` shows the corpus path in use.
- The laptop speech server loads names from `ENTITIES` (default `config/entities.json`); for your documents' names run `scripts/make_entities.py --db out/me4/corpus.db --merge config/entities.json -o config/entities-docs.json`, then `ENTITIES=config/entities-docs.json make up`.

### What the agent does with a spoken question (2026-12-05 fixes)
- **Question rewrite** (`pipeline/src/voice_pipeline/doc_query.py`, `DOC_QUERY_REWRITE=0` turns it off): before the documents see a question, spoken forms become the written ones ("Seven Eleven" -> "7-Eleven 7-11", "AI three zero five" -> "AI 305", "MT211" -> "MT 211", "MP 211" -> "MT 211" when only MT 211 exists in the corpus), "in the document" style filler is dropped (it used to outrank the files that actually matched), and store/branch are both searched.
- **Follow-ups** ("How about the final semester?", "Which courses does it require?", "Are you sure?") carry the subject of the last two document questions for 10 minutes. A follow-up that the documents cannot answer says so; it no longer goes to the web (which answered about other schools).
- **Count questions** ("How many ...") read several files, not only the top-ranked one (`DOC_COUNT_MULTIFILE=0` turns it off): a one-store inventory said "one 7-Eleven", the branch directory says 88.
- **Speech names**: `make entities DB=out/me4/corpus.db` adds the corpus's course codes, course titles and titled people (Dr. ...) to `config/entities-docs.json`; `make up` uses that file when it exists (override with `ENTITIES=`). Restart the laptop stack after regenerating it.
- **Abbreviations**: the rewrite spells out the corpus's own abbreviations beside the letters the speaker said: defined ones ("... (BSAI)"), the course-code legend (`AI courses` -> `AI (Applied Intelligence) courses`; only when followed by course/subject/class/prefix, so "Embedded and Edge AI" is left alone), initials of the corpus's prose phrases (VC -> Vice Chancellor, UAI -> University of Applied Intelligence, NLP), and a few plain-English ones the documents use undefined (AY, GWA, CIO, NSTP). Spreadsheets are not mined (product and person names made "VC" = "Virginia Can"), and two-letter forms need 3+ uses in the prose.

### Why a spoken question can differ from `make ask` (document lane on the Pi)
`make ask` and every reported number run the **freeze configuration** (`DOC_LANE=wholedoc` plus `DOC_MULTIFILE`, `DOC_LOOP`, `DOC_SHEET_SQL`, ... : `DEFAULT_FLAGS` in `scripts/ask_docs.py`). The agent on the Pi reads those flags from its environment, and a Pi that was set up before they were written has none, so it runs the **legacy lane** (top-ranked file only, `file_context`, plus the `calc`/`key_absent` checks). The same question then answers differently, with no model randomness involved. Check which lane ran: the Pi's per-turn log (`pipeline/out/agent_server/*.jsonl`) shows `file_context` calls for legacy and `doc_context` for wholedoc.

`make pi-sync` now writes the freeze flags into the Pi's `config/pi.env` on every sync (`PI_DOC_FLAGS=freeze`, the default) and prints `verify: the Pi runs the wholedoc lane` or a `WARNING` when it does not. `PI_DOC_FLAGS=off` removes them (back to legacy; the previous file is `config/pi.env.bak`), `PI_DOC_FLAGS=keep` leaves `pi.env` alone.
The wholedoc lane reads whole files with one model call per question, so it is slower and costs more per turn than legacy; `DOC_COUNT_MULTIFILE` and the multifile context only exist in this lane.

