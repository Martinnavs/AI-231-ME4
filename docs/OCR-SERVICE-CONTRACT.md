# OCR model service: API contract (v1.1, 2026-12-01)

v1.1 amends the 2026-12-01 DRAFT per neon's AMEND verdict
(`docs/research/OCR-SERVICE-REVIEW-NEON-2026-12-01.md`). The locked schema is the shared
pure-stdlib module `src/voice_agent/rag/ocr_protocol.py` (imported verbatim by BOTH the
Pi `pi-rag` venv and the laptop venv) plus the recorded fixtures in
`tests/fixtures/ocr_service_v1/`. The server (S-1) and the Pi client (S-2) are written
against this file and that module; a contract change means a protocol bump in `ocr_protocol`.

The laptop (HP EliteBook 840 G8, 4 physical cores / 8 logical threads, 46 GiB RAM, CPU only)
hosts a small OCR "model server". The Pi keeps ALL logic: which pages need OCR, priority
order, which engine(s) to call, the merge, chunking, the database, the cache, resume. The
server is a thin engine runner, treated by the Pi like an external model API (the same way
it calls an LLM). Rendering stays on the Pi (pdfium + `compress_level=1`, pipelined render
workers); the laptop never sees PDFs.

## Endpoints (HTTP/1.1, JSON errors, raw-image bodies; LAN only; `PORT_OCR = 8797`)

- `GET /v1/health` -> the health object below.
- `POST /v1/ocr?engine=tesseract` (or `rapidocr`) with a raw image body -> the OCR response below.
- `POST /v1/ocr/batch` is NOT in v1 (the Pi issues concurrent single requests; one
  in-flight request per slot is enough on a LAN).

### `GET /v1/health`

```json
{
  "ok": true,
  "service": "ocr",
  "version": "1.1",
  "engines": {
    "tesseract": {"available": true, "engine_version": "tesseract-5.5.4/eng-fast-a1b2c3d4", "slots": 4, "core_cost": 1},
    "rapidocr": {"available": true, "engine_version": "rapidocr-3.10.0/PP-OCRv6_det_small+rec_small-e5f6a7b8", "slots": 2, "core_cost": 2}
  },
  "queue": {"tesseract": 0, "rapidocr": 1},
  "physical_cores": 4,
  "logical_cpus": 8,
  "core_budget": 4,
  "max_image_bytes": 12582912,
  "max_side_px": 6000,
  "max_pixels": 25000000,
  "max_queued": 8,
  "max_queue_wait_s": 15,
  "uptime_s": 12.34
}
```

- `version` is `PROTOCOL_VERSION` from `ocr_protocol` (currently `"1.1"`); `service` is `"ocr"`.
- BOTH engines are always reported; `available: false` means not loaded / shutting down.
  `engine_version` is the composite string (below) of the configured model, or `""` when the
  engine has never loaded (see Versioning and caching).
- `physical_cores` and `logical_cpus` are the real counts (the EliteBook is 4C/8T — the draft's
  bare `"cores": 8` is obsolete). `core_budget` is the weighted semaphore budget (below).
- The `max_*` fields MUST equal the constants in `ocr_protocol` (`MAX_IMAGE_BYTES`,
  `MAX_SIDE_PX`, `MAX_PIXELS`, `MAX_QUEUED`, `MAX_QUEUE_WAIT_S`); the shared validators
  reject a health object that drifts from them.

### `POST /v1/ocr` — request

- `engine` in the query string, exactly `tesseract` or `rapidocr`; anything else is `422 unknown_engine`.
- Body: raw PNG or JPEG bytes (no multipart). `Content-Type: image/png` or `image/jpeg`,
  and the magic bytes must agree (`\x89PNG` / `\xFF\xD8`); disagreement is
  `415 unsupported_media_type`, undecodable bytes are `400 bad_image`.
- `Content-Length` must be present and `<= max_image_bytes` (12 MiB), checked BEFORE reading
  the body; a bigger declaration is `413 image_too_large` without reading.
- After the image header is read (before a full decode): `w <= max_side_px`,
  `h <= max_side_px`, and `w * h <= max_pixels` (25,000,000; also `PIL.Image.MAX_IMAGE_PIXELS`)
  — otherwise `413 image_too_large`. This is the PNG-bomb guard (6000×6000 RGBA is 144 MB
  decompressed).
- Optional header `X-OCR-Options: <JSON object>` with the options allowlist (all keys
  optional; defaults in parentheses). Unknown keys, wrong types, or out-of-range values are
  `400 bad_options`. Each engine uses the keys it understands; a valid key that does not
  apply to the chosen engine is accepted and ignored (documented choice — one options
  object serves both engines):

  | key | type / range | default | used by |
  |---|---|---|---|
  | `psm` | int 0..13 | 3 | tesseract |
  | `dpi_hint` | int 72..600 | 200 | tesseract |
  | `limit_side_len` | int 256..4096 | 960 | rapidocr |
  | `limit_type` | `"max"` or `"min"` | `"max"` | rapidocr |
  | `lang` | `^[a-z]{3}(\+[a-z]{3})*$` AND in `LANG_ALLOWLIST` | `"eng"` | tesseract |

  `lang` is validated against BOTH the regex (CLI-injection guard for `tesseract -l <lang>`)
  and `LANG_ALLOWLIST` (what the laptop image actually ships with traineddata for; v1.1 is
  `{"eng"}` — extend it when the laptop image gains traineddata, with a protocol bump).

### `POST /v1/ocr` — `200` response

```json
{
  "engine": "tesseract",
  "engine_version": "tesseract-5.5.4/eng-fast-a1b2c3d4",
  "lines": ["Quarterly Revenue Summary", "Revenue 2021 $12,450"],
  "confidences": [0.93, 0.88],
  "boxes": [[120, 88, 640, 132], [120, 240, 512, 284]],
  "mean_confidence": 0.905,
  "image_sha256": "<64-hex sha256 of the request body bytes>",
  "ms": 1432,
  "queued_ms": 12,
  "width": 1654,
  "height": 2339
}
```

- `lines`, `confidences` and `boxes` have the SAME length. `confidences` and
  `mean_confidence` are in 0..1.
- `boxes`: v1.1 change — ALWAYS present (the draft's `return_boxes` request option is
  deleted). One `[x0, y0, x1, y1]` per line, axis-aligned, integer pixel coordinates in the
  input-image space, so the Pi can rebuild table rows (O-4). Tesseract boxes are the union
  of the line's TSV word boxes; RapidOCR boxes are the detection box projected to
  `[x0, y0, x1, y1]`.
- `image_sha256` is the sha256 of the exact request body bytes (the rendered PNG/JPEG the
  Pi sent) — this is the Pi's cache-key component (below).
- `width`/`height` are the decoded image dimensions (hence `<= max_side_px` each and
  `<= max_pixels` total).
- Engine-specific text/confidence contract:
  - tesseract runs `tesseract stdin stdout -l <lang> --oem 1 --psm <psm> --dpi <dpi_hint> tsv`
    with `OMP_THREAD_LIMIT=1` (in-memory, no temp files). Words = TSV level-5 rows with
    `conf >= 0` and non-empty `text`, grouped by `(block_num, par_num, line_num)`; a line's
    confidence is the mean of its word confidences / 100; `mean_confidence` is the mean of
    the per-line confidences. An empty page returns `lines: [], confidences: [], boxes: []`,
    `mean_confidence: 0.0`.
  - rapidocr reports its per-line CTC score as the line confidence; `mean_confidence` is the
    mean of the per-line confidences.

### Errors (ONE unified shape)

EVERY non-200 response is exactly:

```json
{"error": "<code>", "detail": "<safe short text>", "retry_after_s": <number|null>}
```

`detail` is a short human-readable message: never a stack trace, never a filesystem path,
never the token. `retry_after_s` is `null` when the same request cannot succeed (client
faults), or a positive number of seconds (<= 60) the client should wait. The `Retry-After`
HTTP header mirrors `retry_after_s` when it is a number.

| status | `error` code | when | `retry_after_s` |
|---|---|---|---|
| 400 | `bad_image` | body not decodable as PNG/JPEG | null |
| 400 | `bad_options` | unknown key / wrong type / out-of-range option | null |
| 401 | `unauthorized` | missing or invalid `Bearer` token (rejected BEFORE reading the body) | null |
| 413 | `image_too_large` | Content-Length > 12 MiB, or side > 6000 px, or w*h > 25 Mpx | null |
| 415 | `unsupported_media_type` | Content-Type or magic bytes not PNG/JPEG | null |
| 422 | `unknown_engine` | engine not `tesseract`/`rapidocr` | null |
| 429 | `queue_full` | more than `max_queued` waiters, or a waiter hit `max_queue_wait_s` | 1..15 (server's suggested wait) |
| 503 | `engine_unavailable` | engine not loaded or shutting down | number (suggested wait) or null |
| 504 | `engine_timeout` | engine exceeded the 60 s per-image timeout (worker process killed + respawned) | null |
| 404 | `not_found` | unknown path | null |
| 405 | `method_not_allowed` | wrong method for the path | null |
| 500 | `internal` | unexpected server error | null |

## Auth and exposure

- ONE shared LAN token, the same file every existing LAN service already uses
  (`lan_speech :8770`, music resolver `:8796`, `pi_device_mcp :8790`): the server reads
  `$LAN_SPEECH_TOKEN`, else `~/.config/lan_speech_token` (the draft's invented
  `lan_ocr_token` / `LAN_OCR_TOKEN` is deleted). The token is the same on laptop and Pi
  (`make pi-detect` verifies both copies).
- The server refuses to START if the token file's mode has any group/other bits
  (`mode & 0o077 != 0`, i.e. it must be 0600 or stricter).
- Token comparison: strict `Bearer ` prefix split, then `hmac.compare_digest` (never `==`,
  the lan_speech `server.py` weakness). 401 is a fast reject before the body is read.
  Never in argv, never logged, never in URLs or error text.
- Port `PORT_OCR = 8797`. Bind `127.0.0.1` by default; production runs `--host $LAPTOP_IP`
  (the cable address); `0.0.0.0` / `::` are refused (music_resolver pattern).
- Auth is required on EVERY route, including `/v1/health` (deliberately stricter than
  lan_speech's unauthenticated `/healthz`: the OCR health carries live engine state and is
  consumed only by the authenticated Pi).
- Firewall: `scripts/stack/pi_firewall.sh` must additionally open `8797/tcp` restricted to
  `169.254.0.0/16` (rich rule; the firewalld zone may be shared with Wi-Fi, so the bind
  address is the real exposure control) — wired in S-1.
- In-memory only, zero disk: tesseract via `stdin`/`stdout`, rapidocr on in-memory bytes;
  image bytes and text are never written to disk or logged. Every response carries
  `Cache-Control: no-store`. The server logs only `{ts, req_id, engine, bytes, sha256[:12],
  status, queued_ms, ms}` — never `Authorization`, never query params.
- Hard caps: `max_connections = 16`, `body_read_timeout_s = 15`.

## Concurrency and backpressure

One SHARED weighted 4-core semaphore (`core_budget = 4` physical cores) replaces the
draft's independent 4+2 semaphores (which scheduled 8 heavy SIMD threads on 4 cores):

- tesseract: weight `1`, up to 4 concurrent, each `OMP_THREAD_LIMIT=1` (a Tesseract process
  without that cap silently spawns 4 OpenMP threads).
- rapidocr: weight `2`, up to 2 concurrent, in a KILLABLE 2-process pool
  (`intra_op=2, inter_op=1`); on a 504 timeout the hung worker PROCESS is killed and
  respawned (a stuck C++ ONNX call cannot be interrupted inside a Python thread); workers
  are recycled if RSS grows (e.g. > 1.5 GB or every ~500 pages).
- At most `max_queued = 8` requests may wait for a core unit; a request arriving beyond
  that is rejected IMMEDIATELY with `429 queue_full` (no unbounded queue). A waiter that
  still has no unit after `max_queue_wait_s = 15` s also gets `429` with a suggested
  `retry_after_s` (1..15).

The Pi keeps at most 4 (= `core_budget` / slots_total) requests in flight and honours
`Retry-After`.

## Versioning and caching

- The composite `engine_version` is `<engine>-<engine version>/<model ident>-<hash8>` so a
  model or tessdata swap changes the string (and therefore busts the Pi cache):
  - tesseract: `tesseract-5.5.4/eng-fast-a1b2c3d4` — `a1b2c3d4` is the first 8 hex of
    `sha256` of the requested language's traineddata file bytes (`eng.traineddata`);
    `fast` is the installed-variant tag.
  - rapidocr: `rapidocr-3.10.0/PP-OCRv6_det_small+rec_small-e5f6a7b8` — `e5f6a7b8` is the
    first 8 hex of `sha256(sha256hex(det model bytes) + sha256hex(rec model bytes))`.
  - The IDENTICAL string appears in `/v1/health` and in every `/v1/ocr` response.
- Pi cache key (cache lives ONLY on the Pi):
  `sha256(rendered PNG bytes) + ":" + engine + ":" + engine_version + ":" +
  options_hash(options)`, where `options_hash` is `ocr_protocol.options_hash` (sha256 of
  the canonical options JSON, key-order independent) and `sha256(rendered PNG bytes)` is
  exactly the `image_sha256` the server echoes. Keying on the rendered bytes (not the PDF
  page ref) means a DPI or crop change cannot collide with an old result.
- Schema changes bump `PROTOCOL_VERSION`; any change that alters text output bumps the
  engine version (model/tessdata swap), so `ocr_confidence` provenance stays correct.

## Pi client behaviour (`OCR_BACKEND=remote|local|auto`, default `local` until the S-5 gate passes)

- `local`: zero network calls. Local Tesseract on the Pi runs with `OMP_THREAD_LIMIT=1`
  and TSV output so its per-line confidences sit on the SAME scale as remote tesseract
  (the old hardcoded `conf = 0.9` is obsolete and breaks the < 0.90 escalation rule).
- `remote` (strict): in-flight <= 4; `httpx` `connect=5s, read=90s`; 2 retries with
  jittered backoff (1 s, 3 s) honouring `Retry-After` (capped at 15 s) on 429, 503, 504 and
  transport errors — NEVER on 400/401/413/415/422. When the circuit opens there is NO
  silent fallback: commit completed files, leave the rest `status='pending'`, set
  `ocr_complete='0'`, and exit with a clear message so the owner can wake the laptop and
  resume.
- `auto`: probe `GET /v1/health` (connect 5 s); use the remote while healthy. Circuit
  breaker: count only transport errors, 503, 504, and exhausted-429s (a corrupt-image 400
  or 413 never trips it); 5 consecutive failures opens it for 60 s and the OCR phase
  continues LOCALLY on the Pi (tesseract, `OMP_THREAD_LIMIT=1`, <= 2 local workers). After
  60 s it is half-open: ONE single `GET /v1/health` probe (no request storm); 200 closes
  it, a failure re-opens for 60 s.
- Results from both backends carry `engine`, `engine_version` and the backend in the chunk
  metadata (`ocr_meta`, schema owned by S-4).
- The merge policy lives ONLY on the Pi: two-stage — Pass 1 tesseract on ALL flagged pages
  (full coverage first), then Pass 2 rapidocr on the escalated subset (~25-35%):
  tesseract-omitted/sparse pages, low tail confidence (`mean < 0.90` or `p25 < 0.82` or
  >= 2 lines `conf < 0.72`), landscape/dark/vector-heavy slides, and figure crops.
  (The draft's "or the page class says slide/scan" trigger is deleted: on the current
  corpus it fires RapidOCR on 75-95% of pages.) Dedup is token-coverage based: fold +
  `alnum_pack`; drop a rapidocr line whose packed text is a substring of the packed
  tesseract text, or whose word tokens are >= 75% covered AND 100% of whose numbers appear
  in the tesseract text; keep only lines with `conf >= 0.70` and packed length >= 2;
  append survivors under a `[OCR supplement]` delimiter so intact tesseract table rows are
  never mutated.
- Partial results: one bad page (400/504) is marked `status='skipped'` with its error and
  the other pages of the file are still committed — never roll back a whole deck for one
  bad page.

## Out of scope (v1)

- `POST /v1/ocr/batch` (concurrent single requests are enough on a LAN).
- TLS: the service is acceptable ONLY over the dedicated point-to-point Ethernet cable
  (`169.254.x.x`); never expose it to Wi-Fi/campus LAN without TLS.
- PDF rendering on the laptop (rendering stays on the Pi; see top of file).
