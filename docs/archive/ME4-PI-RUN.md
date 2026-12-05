# ME4 on the Pi: what to run and what to send back (2026-11-25)

Goal: replace our laptop estimates with measurements. Nothing here needs sudo except the optional OCR install, and it stops no service.

## 1. Get the code (once)
    git fetch origin && git checkout qwen/ingest && git pull
    uv sync --group pi-rag          # or the project's usual Pi sync; python3.12

## 2. Optional OCR engines (skip if short of time; the check reports "no engine")
    sudo apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng   # ~25 MB
    # RapidOCR needs the `rapidocr` package and the model files in assets/ocr/
    # (en_PP-OCRv4_mobile_rec.onnx, en_dict.txt, ch_PP-OCRv4_det_infer.onnx; ~14 MB). Not bundled yet.

## 2b. OCR backend policy (recommended: vision, with a local fallback)
    # Production: read image pages with the hosted vision model, capped in USD,
    # and keep a local engine installed as the safety net.
    export OCR_BACKEND=vision
    export VISION_OCR_MAX_USD=2.00          # required in vision mode; a USD cap
    # The OpenRouter key must exist on the Pi: ~/.secrets/openrouter/api-key.txt

With `OCR_BACKEND=vision` the ingest sends each page to the vision model (Gemini
3.1 flash lite via OpenRouter). If a page's vision call is refused (spend cap),
fails after its retry, or there is no key, the page is read by the local engine
(RapidOCR/tesseract) instead of being skipped — its provenance records
`backend="local"`, `fallback_from="vision"` and the reason (`cap`/`call`/`nokey`),
and the phase ends with `ocr: vision fallback to local on N page(s) (...)` when
any page fell back. A genuine `NO_TEXT` reply is a real "no text here" answer and
does NOT fall back. With `OCR_BACKEND` unset the ingest stays fully local
(byte-identical to today). Keep `~/.secrets/openrouter/api-key.txt` present on the
Pi even in local mode if you want vision to be usable when it is switched on.

## 3. The one command (about 5-10 min for the 44-file zip)
    PYTHONPATH=src uv run python scripts/me4_pi_check.py /path/to/ipo44.zip \
        --work /tmp/pi-check --out ~/pi-check.json

It ingests the zip, checks the search index has as many rows as chunks (`index_matches_chunks` must be true),
times 5 questions against the index, and, if an engine is installed, times OCR on 30 images (scans first).
Send back `~/pi-check.json`. Key fields: `ingest.wall_s`, `ingest.parent_peak_mb`, `integrity.index_matches_chunks`,
`queries.median_s`, `ocr.median_s`, `ocr.total_s`, `facts.mem_mb`, `facts.throttled`.

## 4. What we compare it with (laptop, 44 files / 13,894 chunks)
ingest 15-18 s, parent 100 MB; 5 file_context queries median 0.4 s; OCR (x86, RapidOCR) median 0.72 s, p90 7.5 s per image.
Laptop-to-Pi slowdown seen before: 9.8-14.3x (Python indexing), 2.4-3x (pdfium).

## 5. If you have 10 more minutes: 5 spoken turns end to end
Start the agent server with `--docs-first`, ask 5 questions (2 from the documents, 1 weather/time, 1 not in the documents, 1 follow-up
"which file?"), and note the time from end of your speech to first sound for each.
