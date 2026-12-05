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
