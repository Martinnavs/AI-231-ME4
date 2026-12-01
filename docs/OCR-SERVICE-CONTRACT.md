# OCR model service: API contract (DRAFT for review, 2026-12-01)

The laptop (HP EliteBook 840 G8, 4 cores / 8 threads, 46 GiB RAM, CPU only) hosts a small OCR "model server". The Pi keeps ALL logic: which pages need OCR,
priority order, which engine(s) to call, the merge, chunking, the database, the cache, resume. The server is a thin engine runner, treated by the Pi like an
external model API (the same way it calls an LLM).

## Endpoints (HTTP/1.1, JSON; LAN only)
- `GET /v1/health` -> `{"ok": true, "service": "ocr", "version": "1", "engines": {"tesseract": {"version": "5.5.4", "slots": 4}, "rapidocr": {"version": "3.10.0", "model": "PP-OCRv6_small", "slots": 2}}, "queue": {"tesseract": 0, "rapidocr": 0}, "cores": 8, "uptime_s": 12.3}`. No auth needed for `ok` only? NO: auth required on every endpoint (see Auth).
- `POST /v1/ocr` multipart/form-data: `image` (PNG or JPEG bytes, max 12 MB, max 6000 px on the long side), `engine` (`tesseract` | `rapidocr`), optional `options` JSON string:
  `{"dpi_hint": 200, "psm": 3, "limit_side_len": 960, "limit_type": "max", "lang": "eng", "return_boxes": false}`.
  Response `200`: `{"engine": "tesseract", "engine_version": "5.5.4", "lines": ["..."], "confidences": [0.93, ...], "mean_confidence": 0.91, "image_sha256": "...", "ms": 1432, "queued_ms": 12, "width": 1654, "height": 2339}` (`lines` and `confidences` have the same length; confidences in 0..1; tesseract's per-line mean word confidence / 100).
  Errors: `400` bad image or options (`{"error": "bad_image", "detail": "..."}`), `401` missing/invalid token, `413` image too large, `422` unknown engine, `429` queue full (`Retry-After` seconds; the Pi backs off), `503` engine not loaded / shutting down, `504` engine timeout (default 60 s per image).
- `POST /v1/ocr/batch` is NOT in v1 (the Pi issues concurrent single requests; one in-flight request per slot is enough on a LAN).

## Auth and exposure
Bearer token in `Authorization: Bearer <token>`, read by the server from `~/.config/lan_ocr_token` (mode 600; never logged, never in URLs or error text); the Pi reads its copy from
`~/.config/lan_ocr_token` or `$LAN_OCR_TOKEN`. The server binds to the LAN interface named in config (default the link-local address of the Pi link), never `0.0.0.0` by default.
No image bytes or text are written to disk or logged (only sizes, sha256, engine, ms). A hard cap on concurrent connections and a per-request size cap.

## Concurrency and backpressure
Per-engine semaphores (`tesseract` slots = 4 processes, `rapidocr` slots = 2 with 2 intra-op threads each; configurable). A request waits at most `max_queue_wait_s = 30` then gets `429`.
The Pi keeps at most `slots_total` requests in flight and honours `Retry-After`.

## Pi client behaviour (`OCR_BACKEND=remote|local|auto`, default `local` until measured)
`auto`: use the remote service while healthy; per-request timeout 90 s; 2 retries with backoff on 429/503/connection errors; a circuit breaker opens after 5 consecutive failures for 60 s and the
OCR phase continues LOCALLY (tesseract on the Pi) in the existing priority order; results from both backends carry `engine`, `engine_version` and the backend in the chunk metadata.
Results are cached on the Pi by `(image_sha256, engine, engine_version, options_hash)`.
The merge policy (tesseract lines first, then RapidOCR lines whose normalised text is absent from the tesseract text; RapidOCR only for pages where tesseract mean confidence < 0.90 or the page
class says slide/scan) lives ONLY on the Pi.

## Versioning
`/v1`; the response always carries `engine_version`; any change that alters text output bumps the engine version so the Pi cache and `ocr_confidence` provenance stay correct.
