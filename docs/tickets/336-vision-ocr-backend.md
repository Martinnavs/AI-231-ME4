# Ticket 336: a Gemini vision backend for the ingest OCR step (OCR_BACKEND=vision, via OpenRouter)

Branch exp/h336 (this worktree, from exp/wholedoc-lane a4669b8). You write code and OFFLINE tests only: NO live model call, NO
OpenRouter call, NO network, NO key read in any test or smoke. The orchestrator runs the one paid ingest afterwards.
Read first: src/voice_agent/rag/ocr.py (esp. `_BACKENDS`, `_ocr_backend`, `run_ocr`, `_run_ocr_local`, `OcrSession`, `ocr_image`,
`engine_available`), src/voice_agent/rag/ocr_client.py (how the remote backend plugs in), src/voice_agent/rag/ingest.py
(`_run_ocr_phase`), docs/OCR-SERVICE-CONTRACT.md, and the "OCR corpus variant (ticket 301)" section of docs/MMLONGDOC-BENCH.md.

## Why (the experiment this serves)
The owner wants a middle route: the Pi keeps parsing, FTS5 and routing; a hosted vision model is just another model call used for
PREPROCESSING (before the presentation). Hypothesis: for the images/pages the ingest already flags for OCR, a vision model's
transcription + description of charts/tables/figures beats RapidOCR lines (the OCR step is also slow on the Pi's CPU; a network call
runs in parallel and costs the Pi nothing). The measurement afterwards: rebuild the dev corpus with this backend and re-run the
existing dev lane (Qwen answers) against dev-reader-2a (no OCR) and dev-reader-301d (RapidOCR O-1).

## Behaviour
1. New backend value `vision` for `$OCR_BACKEND` (existing values local|remote|auto and their defaults stay byte-identical; default
   stays local). In vision mode the unit sent to the model is the SAME image bytes the ingest already produces for an OCR item (an
   embedded-object crop or the 200-dpi `pdf_page` render); do not change which items are flagged.
2. New module src/voice_agent/rag/vision_ocr.py: `describe_image(png_or_jpeg_bytes) -> VisionResult(text, tokens_in, tokens_out,
   cost_usd, cached)`; one chat-completions POST to https://openrouter.ai/api/v1/chat/completions, model from `$VISION_OCR_MODEL`
   (default `google/gemini-3.1-flash-lite`), message = a short system prompt (module constant VISION_PROMPT) + the image as a
   data-URL (`image_url`), `temperature 0`, `max_tokens 1500`, `"usage": {"include": true}` so the reply carries the exact `usage.cost`.
   VISION_PROMPT: transcribe ALL readable text in reading order, keeping table rows as one line per row with cells separated by " | ";
   then, only if the image holds a chart, graph, diagram or figure, add lines starting "Figure:" that state the title, axes, series
   and the values readable from it in plain sentences; never invent numbers; reply with plain text only (no markdown, no preamble);
   if the image holds no readable content reply exactly "NO_TEXT".
3. Key: read from ~/.secrets/openrouter/api-key.txt at call time; NEVER print it, log it or put it in an exception message.
4. Safety rails (all testable offline with a fake transport object injected via a module-level `_post` hook):
   - hard spend cap: `$VISION_OCR_MAX_USD` (required in vision mode, no default; missing/invalid -> refuse at `engine_available()` with
     a clear message); an append-only CSV ledger `$VISION_OCR_LEDGER` (default out/vision_ocr_ledger.csv, columns timestamp, model,
     tokens_in, tokens_out, cost_usd, sha256_16, cached) whose TOTAL carries over; the call is REFUSED (raise VisionCapError, the item is
     recorded as skipped with a note, ingest continues) when total + a pre-call estimate (0.002 USD) would pass the cap.
   - content-addressed cache: key = sha256(image bytes + model + VISION_PROMPT); a hit costs nothing and is recorded with cached=1.
     Cache = a sqlite file `$VISION_OCR_CACHE` (default out/vision_ocr_cache.sqlite).
   - per-call timeout 60 s, one retry on 429/5xx/timeout with 2 s backoff, then skip the item (never fail the ingest).
   - concurrency: `OcrSession` processes items one at a time today; if the structure allows it cheaply, add a small `prefetch(items)`
     that issues up to `$VISION_OCR_WORKERS` (default 4) calls in parallel threads and serves the results from the cache; if it does not,
     stay sequential and say so in the Execution Log. Do not restructure ingest.py beyond what is needed.
5. Output shaping: the returned text becomes the OCR chunk text through the existing path (`filter_lines`/`chunk_ocr_text` must not
   garble table lines or "Figure:" lines: check them; if a filter would drop them in vision mode, bypass the filter for this backend only).
   "NO_TEXT" -> no chunk. Confidence: store a fixed 0.9 in ocr_confidence for vision chunks, and set the provenance/engine_version
   (see `_record_provenance`) to "vision:<model>".
6. `engine_available()` in vision mode: true iff the key file exists and the cap is valid; otherwise the existing "no engine" skip path.

## Files you may edit
src/voice_agent/rag/ocr.py (the backend dispatch only), new src/voice_agent/rag/vision_ocr.py, src/voice_agent/rag/ingest.py (only
if the prefetch needs a hook), new tests tests/test_vision_ocr_336.py, docs/MMLONGDOC-BENCH.md (append a short section
"Vision OCR backend (ticket 336)": how to run it, the env vars, the cost rails; NO results yet), this ticket's Execution Log.
Nothing else. Do NOT touch eval/*, sealed sets, .secrets, the OCR service (src/lan_ocr), or the frozen release.

## Tests (offline; a fake `_post`)
default backend unchanged (existing OCR tests stay green); vision mode refuses without a cap; cache hit makes no call and costs 0;
the cap refuses before the call and the ledger carries over between instances; 429 retried once then skipped; "NO_TEXT" yields no
chunk; table and "Figure:" lines survive into chunks; the key never appears in any log record or exception text (assert on a
canary key string); engine_version provenance recorded; parallel prefetch (if built) returns the same results as sequential.

## Gates
ruff format --check and ruff check clean on touched files; `pytest tests -q -k "ocr"` (from the repo root with the python in the
qwen pipeline venv: /home/anthony.martin.navarez/AI-231-ME4-qwen/pipeline/.venv/bin/python, PYTHONPATH=$PWD/src:$PWD/pipeline/src)
green and the new tests green. Never `uv run`. Commit with explicit paths on branch exp/h336 only; never `git add -A`, `git stash`,
`git push`, `git reset --hard`, `git checkout -- .`.

## Report
Execution Log: status DONE/PARTIAL, files changed, test output tail, whether prefetch was built, and anything you could not do.
