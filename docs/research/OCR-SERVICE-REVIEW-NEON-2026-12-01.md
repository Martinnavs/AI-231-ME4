# Review H: Laptop OCR Model Service — Contract, Client, Routing & Plan Audit

**Date:** 2026-12-01 | **Author:** `agy` (research audit, read-only) | **Targets:** `docs/OCR-SERVICE-CONTRACT.md` (`15e4133`), `src/voice_agent/rag/{ocr,images,ingest}.py`, `src/lan_speech/server.py`, `src/voice_agent/music_resolver.py`, `scripts/stack/*`, O-3 sweeps (`AI-231-ME4-ocr-o3/out/mmlongdoc/ocr_pages_sweep*.md,.json`).

**Verification Legend:**
- `VERIFIED (repo)` — Read directly in this repo or O-3 sweep artifacts on 2026-12-01 (`file:line` cited).
- `UNVERIFIED (search_web summary, <source>, 2026-12-01)` — Built-in web search summary (no raw HTML fetch / no shell networking).
- `UNVERIFIED (estimate)` — Engineering calculation or hardware extrapolation; assumptions stated explicitly.

---

## 0. Executive Summary & Headline Findings

The core architectural decision—hosting Tesseract + RapidOCR behind a thin, stateless single-image HTTP/1.1 service on the EliteBook while keeping all triage, merge, DB, cache, and resume logic on the Pi—is **sound**. However, both the draft contract (`docs/OCR-SERVICE-CONTRACT.md`) and the existing `ingest.py`/`ocr.py` plumbing have concrete defects that will cause **contract drift, CPU thrashing, premature timeouts, silent routing blowups, and table-number duplication** if implemented as drafted:

1. **Auth & token divergence (`VERIFIED (repo)`):** The draft invents `~/.config/lan_ocr_token` / `$LAN_OCR_TOKEN` (`OCR-SERVICE-CONTRACT.md:16-17`), whereas every existing LAN service (`lan_speech :8770`, `music_resolver :8796`, `llama-server :8089`, `pi_speaker :8780`, `pi_device_mcp :8790`) shares `~/.config/lan_speech_token` (`$LAN_SPEECH_TOKEN`), already verified on both machines by `make pi-detect` (`scripts/stack/pi_detect.sh:104-111`, `lib.sh:7,79-83`). Reuse it; also update `scripts/stack/pi_firewall.sh:11` (missing from draft).
2. **Missing `boxes` schema & broken `engine_version` (`VERIFIED (repo)`):** Request accepts `return_boxes` (`OCR-SERVICE-CONTRACT.md:10`), yet the `200` response omits `boxes`—blocking Pi-side O-4 row rebuild (RapidOCR's raw `table-row` is `0.239`, `ocr_pages_sweep.md:15`). And `"engine_version": "5.5.4"` / `"3.10.0"` misses model/tessdata swaps; `GET /v1/health` must return the exact composite `engine_version` string and fix `"cores": 8` (EliteBook is **4 physical cores / 8 logical threads**, `ARCHITECTURE.md:65`).
3. **4-core CPU oversubscription & unkillable ONNX threads (`VERIFIED (repo)` + `UNVERIFIED (search_web)`):** Independent semaphores (`tesseract=4` + `rapidocr=2×2`) schedule **8 heavy SIMD threads on 4 physical cores**, AND Tesseract defaults to **4 OpenMP threads per process** without `OMP_THREAD_LIMIT=1` (16 threads!). Worse, a `504` timeout cannot kill a stuck C++ ONNX call inside a Python thread. Use a **weighted 4-core semaphore** (`tess=1`, `rapid=2`), `OMP_THREAD_LIMIT=1` + `tsv` + `stdin`, and a **2-process pool** for RapidOCR.
4. **Hardcoded `ingest.py` blockers (`VERIFIED (repo)`):** `_run_ocr_phase` has a hardcoded `t.join(timeout=30)` (`ingest.py:422` vs contract's `90 s`!), runs sequentially 1 image at a time (wasting 75% of the laptop's 4 slots), holds an uncommitted SQLite write lock across the entire file's OCR loop (`L385-509`), commits FTS5 *before* `corpus.db` (`L309` vs `L317`), runs a quadratic full-table `ord` renumber on every file (`L311-315`), and local `run_tesseract` fakes `conf = 0.9` (`ocr.py:493`), breaking `< 0.90` routing and confidence semantics.
5. **Routing rule blows the 1-hour budget; naive merge degrades CER (`VERIFIED (repo)`):** Routing RapidOCR on `"slide/scan"` triggers RapidOCR on ~75–95% of flagged pages (`corpus25` post-O-1 has 289 `pdf_scan_page` + 81 `pdf_page` of 387 total, `MMLONGDOC-BENCH.md:361,369`) -> ~85–110 min on 4,000 pages. Meanwhile, owner's `tesseract-only ~25 min` estimate double-counts Tesseract's 4 OpenMP threads (`bench_ocr_pages.py:421` ran without `OMP_THREAD_LIMIT=1`); realistic EliteBook Tesseract-only time is **30–45 min** (`UNVERIFIED (estimate)`). Switching to a **two-stage schedule** (Pass 1 Tesseract on all pages -> Pass 2 RapidOCR on omitted/low-conf/landscape-slide/dark/figure pages, ~25–35%) plus a **token-coverage merge rule** fits the 1-hour budget safely and stops duplicate table numbers.

---

## 1. API Contract Audit (`docs/OCR-SERVICE-CONTRACT.md`)

### 1.1 Endpoint, Schema, Error Model & Size-Cap Audit

| Area (`OCR-SERVICE-CONTRACT.md`) | Defect / Gap (`VERIFIED (repo)`) | Required Amendment |
| :--- | :--- | :--- |
| `GET /v1/health` (`L8`) | Reports `"cores": 8` (misleading: i5-1145G7 is 4C/8T, `ARCHITECTURE.md:65`); omits composite `engine_version`, `max_image_bytes`, `max_side_px`, `max_pixels`, `slots_total`, and per-engine `available: bool`. | Return `"physical_cores": 4, "logical_cpus": 8`, `"core_budget": 4`, `"max_image_bytes": 12582912`, `"max_side_px": 6000`, `"max_pixels": 25000000`, and per-engine `{"available": true, "engine_version": "...", "slots": N, "core_cost": C}`. |
| `POST /v1/ocr` response (`L11`) | Request allows `return_boxes: bool` (`L10`), **but `200` response omits `boxes`**. Without boxes, the Pi cannot run O-4 row/column rebuild on RapidOCR (`table-row` stays `0.239`, `ocr_pages_sweep.md:15`). | Add optional `"boxes": [[[x0,y0],[x1,y1],[x2,y2],[x3,y3]], ...]` (int pixels in input-image coordinates, `len(boxes) == len(lines)`, omitted when `return_boxes=false`). Pi passes `return_boxes=true` for RapidOCR. |
| `POST /v1/ocr` `options` (`L10`) | No validation rules, no engine-applicability rule, no `lang` sanitization (`tesseract -l <lang>` CLI injection risk!). | Strict allowlist: `psm ∈ [0..13]`, `dpi_hint ∈ [72..600]`, `limit_side_len ∈ [256..4096]`, `limit_type ∈ {"max","min"}`, `lang` regex `^[a-z]{3}(\+[a-z]{3})*$`, `return_boxes: bool`. Reject unknown keys / bad types with `400 {"error": "bad_options", ...}`; ignore inapplicable valid keys or reject consistently (document choice). |
| Tesseract confidence contract (`L11`) | Says `"tesseract's per-line mean word confidence / 100"` but does not specify TSV grouping or `-1` structural rows. | Specify `tesseract stdin stdout -l <lang> --oem 1 --psm <psm> --dpi <dpi_hint> tsv` with `OMP_THREAD_LIMIT=1`; group level-5 words (`conf >= 0`, non-empty `text`) by `(block_num, par_num, line_num)`; empty page -> `lines: [], confidences: [], mean_confidence: 0.0`. |
| Engine versioning (`L8,11,32`) | `"5.5.4"` / `"3.10.0"` ignores model/tessdata changes (`PP-OCRv6_small` vs `tiny`, `tessdata_fast` vs `best`), silently poisoning Pi cache keys. | Composite `engine_version`: e.g., `"tesseract-5.5.4/eng-fast-a1b2c3d4"` (8-hex hash of `eng.traineddata`) and `"rapidocr-3.10.0/PP-OCRv6_det_small+rec_small-e5f6a7b8"`. Identical string in `/v1/health` and `/v1/ocr`. |
| Error model (`L12`) | Error JSON envelope shown only for `400`; missing `404`, `405`, `415`, `500` shapes; `429` waits up to `30 s` before rejecting (`L21`), wasting client timeout & holding sockets. | Standardize ALL errors as `{"error": "<code>", "detail": "<safe_short_msg>"}` (no stack traces/paths/tokens). Add `415` (`unsupported_media_type`), `404`, `405`, `500`. Cap queue depth (`max_queued = 8`) for **immediate `429` + `Retry-After`** and cut `max_queue_wait_s` from `30` to `15`. |
| Size & resource caps (`L9,18`) | `max 12 MB`, `max 6000 px` long side, but **no total-pixel cap** (6000×6000 RGBA PNG = 144 MB decompressed; crafted PNG bomb can OOM!), no concrete `max_connections`, no body read timeout. | Add `max_pixels = 25_000_000` (`PIL.Image.MAX_IMAGE_PIXELS` + check header `w, h` before decode), `max_connections = 16`, `body_read_timeout_s = 15`, enforce `Content-Length <= 12 MB` *before* reading body, and reject non-PNG/JPEG magic bytes (`400`/`415`). |
| Concurrency (`L21`) | Independent semaphores (`tesseract=4`, `rapidocr=2×2`) allow 8 compute threads on 4 physical cores -> thermal/L3 thrashing. | Use a **shared weighted core semaphore (`total_cores=4`)**: Tesseract costs `1` (`max_slots=4`, `OMP_THREAD_LIMIT=1`), RapidOCR costs `2` (`max_slots=2`, `intra_op=2, inter_op=1`). |
| Logging & zero-disk rule (`L18`) | Good principle, but `bench_ocr_pages.py:417` used `NamedTemporaryFile` for tesseract; draft doesn't ban temp files explicitly or require `Cache-Control: no-store`. | Explicitly mandate **in-memory only**: `tesseract stdin stdout` (as in `ocr.py:486`), in-memory bytes/ndarray for RapidOCR, `Cache-Control: no-store` (`music_resolver.py:143`), never log `Authorization` or query params; log `{ts, req_id, engine, bytes, sha256[:12], status, queued_ms, ms}`. |
| Transport framing (`L9`) | `multipart/form-data` works cleanly (`httpx` is already pulled by base dep `mcp` in `pyproject.toml:7`), **but** server side has no `python-multipart` in `pyproject.toml` unless using FastAPI/Starlette or stdlib. | Either use Starlette/uvicorn (already transitive via `mcp`/`fastmcp`, `pi_device_mcp.py:138`) with strict streaming byte cap, OR simplify `POST /v1/ocr?engine=...` to raw `Content-Type: image/png` + `X-OCR-Options` JSON header over stdlib `ThreadingHTTPServer` (exact pattern of `music_resolver.py:128-169` — zero new deps, zero multipart copy overhead!). Keep `multipart/form-data` only if you want curl ergonomics; enforce `Content-Length` cap in either case. |

### 1.2 Auth, Token & Binding Comparison vs Existing LAN Services

| Service (`VERIFIED (repo)`) | Port | Bind Default | Token Source | Compare Method | Health Auth |
| :--- | :---: | :--- | :--- | :--- | :---: |
| `lan_speech` (`src/lan_speech/server.py:59-135`, `up.sh:82`) | `8770` | `127.0.0.1` (prod: `$LAPTOP_IP`); refuses non-loopback without token | `$LAN_SPEECH_TOKEN` (`~/.config/lan_speech_token`) | `==` (`L113`, **weak—don't copy**) | None (`/healthz`) |
| `music_resolver` (`src/voice_agent/music_resolver.py:128-188`, `up.sh:95`) | `8796` | Required `--host $LAPTOP_IP`; **refuses `0.0.0.0`/`::`/`""`** (`L130`) | `$LAN_SPEECH_TOKEN` (`~/.config/lan_speech_token`) | `hmac.compare_digest` (`L149`) | n/a |
| `pi_device_mcp` (`scripts/pi_device_mcp.py:119-163`) | `8790` | `0.0.0.0` + Host allowlist | `$LAN_SPEECH_TOKEN` (`~/.config/lan_speech_token`) | `hmac.compare_digest` (`L130`) | Auth on all |
| **Draft `lan_ocr`** (`OCR-SERVICE-CONTRACT.md:8,16-17`) | *(unset!)* | Link-local `$LAPTOP_IP` (never `0.0.0.0`) | **`~/.config/lan_ocr_token`** / `$LAN_OCR_TOKEN` | *(unspecified)* | Auth on `/v1/health` |
| **Recommended `lan_ocr`** | **`8797`** (`PORT_OCR`) | `127.0.0.1` default; prod `--host $LAPTOP_IP`; **refuse `0.0.0.0`/`::`** unless `--allow-any-host` | **Reuse `~/.config/lan_speech_token`** (`$LAN_SPEECH_TOKEN`, optional `$LAN_OCR_TOKEN` override); **reject file mode `& 0o077 != 0`** | **`hmac.compare_digest` + strict `Bearer ` split** | **Keep auth on `/v1/health`** (`up.sh` uses `port_listening "$PORT_OCR"` like `L84,96`) |

### 1.3 Single-Image Grain vs File+Page API & Pi-Side Render Cost

**Verdict: KEEP single-image `POST /v1/ocr` (do NOT move PDF rendering to the laptop).**
- **Why single-image wins:** (1) Honors the owner's hard boundary—all document logic, cropping (`ocr.py:261-319`), and cache hashing stay on the Pi; (2) handles `pdf_scan_page`, `pdf_page`, `pdf_image` crops, `pptx_media`, `image_file` (and future `docx`/`xlsx` media) through one stateless endpoint without transferring 50–200 MB raw archives or exposing untrusted PDFs to laptop parsers; (3) enables exact pixel-hash caching (`image_sha256`).
- **Measured PNG payload sizes (`VERIFIED (repo)`, `AI-231-ME4-ocr-o3/out/mmlongdoc/ocr_pages_pngs/pdf/`):** 250 rendered PNGs (125 pages × 150 & 200 dpi) total `128 MB` (`~520 KB` mean):
  - **150 dpi:** typically `580–757 KB` on dense arXiv pages, `189–329 KB` sparse, max `1.29 MB`.
  - **200 dpi:** typically `830 KB–1.11 MB` on dense pages, up to **`1.90 MB`** on graphic slides (`c31e6580-p002-200.png`)—slightly higher than the brief's `300–800 KB` assumption, still well within the `12 MB` cap.
  - **LAN transfer cost:** Direct Ethernet cable (`169.254.x.x`, ~1.5 ms RTT, `ARCHITECTURE.md:69`; Pi 4 Gigabit NIC ~100 MB/s) transfers `4,000 × 0.9 MB = 3.6 GB` in **~36 s total** (even on 100 Mbps Fast Ethernet, ~5.5 min overlapped with OCR)—completely negligible.
- **Pi-side PDFium render + PNG-encode estimate (`VERIFIED (repo)` anchors + `UNVERIFIED (estimate)`):**
  - Repo Pi data: `docs/ME4-PI-RUN.md:25` reports Pi 4 `pdfium` slowdown is **`2.4–3×`** vs x86 (`docs/RAG-EXPERIMENTS.md:143`: x86 `pypdfium2` text extraction = `6 ms/page` on IRS 1040). Note `scripts/me4_pi_check.py:144-151` ran `extract_image_bytes` *before* `t0`, so pure Pi rasterization time was never isolated in `REPORT2.md`.
  - External ARM Cortex-A72 baseline (`UNVERIFIED (search_web summary, oxide.fyi / pypi.org, 2026-12-01)`): `pypdfium2` single-page rasterization is ~`30–80 ms` at 72 dpi and ~`150–400 ms` at 144 dpi; Pillow default PNG (`compress_level=6`) adds heavy zlib CPU (`UNVERIFIED (search_web summary, Pillow/GitHub, 2026-12-01)`), whereas `compress_level=1` is lossless and ~2–4× faster.

| Pi Render Setting (`UNVERIFIED (estimate)`) | Raster + PNG Encode (1 core, `compress_level=6`) | Same with `compress_level=1` (`ocr.py:167`) | 4,000 Pages across 3 Pi Workers (Wall) | Bottleneck vs 30–55 min Laptop OCR? |
| :--- | :---: | :---: | :---: | :---: |
| **150 dpi** (~2.1 MP, ~600 KB PNG) | `0.30–0.55 s/page` | **`0.18–0.35 s/page`** | `6.7–12.2 min` (`4.0–7.8 min` @ L1) | **NO** (if pipelined) |
| **200 dpi** (~3.7 MP, ~950 KB PNG) | `0.50–1.00 s/page` | **`0.30–0.60 s/page`** | `11.1–22.2 min` (`6.7–13.3 min` @ L1) | **NO** (if pipelined; **YES** if serial!) |

- **Two mandatory Pi-side fixes so rendering never bottlenecks:** (1) Change `ocr.py:167` `pil_img.save(png, format="PNG")` to `compress_level=1` (lossless, ~2× faster on Cortex-A72); (2) Pipeline rendering (2 small render processes—NOT threads, because PDFium `FPDF_DOCUMENT` is not thread-safe!) into a bounded queue (`maxsize = 8`, ~8 MB RAM) feeding concurrent HTTP requests.

---

## 2. Pi Client Design & Exact Integration Points (`ocr.py`, `ingest.py`)

### 2.1 Exact Integration Points & Blocking Code Defects (`VERIFIED (repo)`)

| File : Line | Current Behavior | Defect / Risk with Remote OCR | Exact Change Required |
| :--- | :--- | :--- | :--- |
| `ocr.py:167` | `pil_img.save(png, format="PNG")` (default zlib level 6) | Wastes 150–500 ms/page on Pi Cortex-A72 PNG encode. | Pass `compress_level=1`. |
| `ocr.py:182-258` | `_PDF_DOCS` / `_PDF_RENDER_CACHE` calls `doc[page_num]` & `page.render()` *outside* `_PDF_CACHE_LOCK` (`L240-253`). | **Segfault risk** if multiple threads render from the same `PdfDocument`! | Run PDFium rendering either serialized under a dedicated render thread or in 2 `multiprocessing` render workers (as in `ingest_workers.py`). |
| `ocr.py:475-477` | `engine_available()` checks only local RapidOCR or `shutil.which("tesseract")`. | Ignores `OCR_BACKEND=remote\|auto` (would fail on a Pi without local tesseract even when laptop is up!). | Make `engine_available(backend)` probe `GET /v1/health` in `remote`/`auto` modes; `auto` returns True if remote OR local is available. |
| `ocr.py:480-496` | `run_tesseract()` runs plain text CLI and hardcodes `conf = 0.9 if text else 0.0` (`L493`), without `OMP_THREAD_LIMIT=1`. | Breaks `< 0.90` escalation rule (`0.9 < 0.90` is False!), corrupts `ocr_confidence` provenance, and thrashes Pi cores when running 2+ workers. | Switch to `tesseract stdin stdout -l eng --oem 1 --psm 3 --dpi <dpi> tsv` with `OMP_THREAD_LIMIT=1`, computing real per-line mean word conf / 100. |
| `ocr.py:616-620` | `ocr_image()` keys `session.seen_hashes` by `ref.sha256`. | For `pdf_scan_page`/`pdf_page`, `images.py:311,371` sets `ref.sha256 = sha256("scan:rel:page:file_sha")`—**not** rendered PNG bytes! DPI/crop changes collide! | Key persistent cache by **`sha256(png_bytes)`** (computed *after* `extract_image_bytes`/`_normalize_image`) + `(engine, engine_version, options_hash)`. |
| `ingest.py:93-99,113-130` | `chunk_data` has only `converter='ocr'` and `ocr_confidence REAL`; `images` has no `engine`/`backend`/`page_class`. | Cannot satisfy contract (`L26`): *"results from both backends carry `engine`, `engine_version` and the backend in the chunk metadata."* | Additive migration (`ALTER TABLE`): add `ocr_meta TEXT DEFAULT NULL` JSON on `chunk_data` (and `DocIndex.Chunk`), plus `page_class TEXT` / `ocr_meta TEXT` on `images`. Preserve in all 4 SELECT/INSERT paths (`ingest.py:206-233,280-308,555-588,1115-1170`). |
| `ingest.py:309-317` | `_commit_ocr_file` syncs FTS5 (`L309`) **before** `conn.commit()` (`L317`), and runs full-table `UPDATE chunk_data SET ord = ...` (`L311-315`). | (1) Crash between L309 and L317 leaves orphan rows in `corpus.db.fts`; (2) full-table `ord` renumber is **O(N_chunks × N_files)** on a 1 GB corpus! | **Commit `corpus.db` FIRST (`conn.commit()`), THEN sync FTS5.** Drop per-file full-table `ord` renumber (`next_ord = MAX(ord)+1` is already dense!). |
| `ingest.py:367-510` | `_run_ocr_phase` loops 1 image at a time, executes uncommitted SQLite writes *before* OCR finishes (`L385-502`), and wraps `ocr_image` in **`t.join(timeout=30)`** (`L420-429`). | (1) `30 s` kills valid `90 s` remote calls while leaking daemon threads that race on `session`; (2) sequential loop leaves 3/4 laptop slots idle; (3) SQLite RESERVED lock held for minutes during network I/O! | Replace with bounded sliding-window `ThreadPoolExecutor` (`max_in_flight <= health.slots_total`, max 4 uncommitted files open) using native `httpx` timeouts (`connect=5s, read=90s`); collect results in memory per file, then perform ONE short (<100 ms) SQLite commit per file. |
| `ingest.py:731-965` | `.zip` ingest wipes `work_dir` and never checks `existing_meta`. | Deadline stop or power cut on a `.zip` corpus cannot resume (unlike folder ingest!). | Document folder-first workflow for resumable `--ocr` (extract zip once, ingest folder), or add `existing_meta` check for zip in a follow-up. |
| `ingest.py:1595` | CLI `--ocr-deadline-min` has `type=int` despite O-2 fractional float support (`L712`). | Rejects `--ocr-deadline-min 0.5` on CLI. | Change `type=int` -> `type=float`. |

### 2.2 Client Policy: `OCR_BACKEND`, Retries, Circuit Breaker & `ocr_confidence` Semantics

- **Mode matrix (`OCR_BACKEND=remote|local|auto`, default `local` until S-5 gate passes):**
  - `local`: zero network calls; local Tesseract (Pi) or RapidOCR+Tesseract (laptop).
  - `auto`: probe `GET /v1/health` (connect 5 s). If healthy, run remote with up to `min(6, slots_total)` concurrent requests (`httpx.Client` connection pool, already available via `mcp` in `pyproject.toml:7`); per-request timeout `90 s`; **2 retries** with jittered exponential backoff (`1s, 3s`, honoring `Retry-After` capped at `15s`) on `429`, `503`, `504`, or transport errors (**never** retry `400`/`401`/`413`/`422`!).
  - `remote` (strict): same retries, **no silent fallback to Pi CPU**—when circuit opens, commit completed files, leave remaining images `status='pending'`, set `meta.ocr_complete='0'`, and exit with clear message so the owner can wake the laptop and resume.
- **Circuit breaker hardening:**
  - Count **only** transport errors, `503`, `504`, and exhausted `429` toward the `5`-consecutive-failure threshold (never let a corrupt image `400`/`413` trip the breaker!).
  - On open (`60 s` cooldown): in `auto` mode, switch to local Pi Tesseract (`OMP_THREAD_LIMIT=1`, 2 local workers so Pi doesn't throttle). After `60 s`, enter **half-open** with **one single `GET /v1/health` probe** (no thundering herd of 6 requests); close on `200`, re-open for `60 s` on failure.
- **Mixed-engine provenance & `ocr_confidence` semantics (CRITICAL):**
  - RapidOCR CTC scores cluster at **`0.94–1.00`** (`corpus25` O-2: `0.815–1.000`, `MMLONGDOC-BENCH.md:424`; Fable §2 mean `0.98`), while real Tesseract TSV confidences sit lower (**`0.70–0.96`**) and local `ocr.py:493` currently fakes `0.90` flat.
  - **Rule:** (1) Local fallback Tesseract MUST use TSV so its scale matches remote Tesseract; (2) Store `ocr_meta = {"engine": "tesseract|rapidocr|tesseract+rapidocr", "versions": {...}, "backend": "remote|local", "tess_conf": 0.88, "rapid_conf": 0.97}` in `chunk_data` and `images`; (3) For merged pages, set `chunk.ocr_confidence` to the **line-character-weighted mean** of kept lines (keeping per-engine means in `ocr_meta`), and tag `images.ocr_meta` so a later `--ocr-upgrade-local` pass can selectively re-OCR any pages produced during a temporary local fallback.
- **Partial results on large files:** On a 196-page scanned deck, if 1 page returns `400`/`504`, mark that single image `status='skipped'` (`error='remote_timeout'` or `'bad_image'`) and still commit the other 195 pages—never roll back a whole deck for one bad page. For files with `> 40` pending images, checkpoint-commit every 25 pages so a power cut loses at most ~1 min of work.

### 2.3 FTS5 & SQLite Crash-Consistency on Resume (`VERIFIED (repo)`)

- **Confirmed hazard in `_commit_ocr_file` (`ingest.py:309-317`):** `retriever.build_streaming(iter(chunks), prune_missing=False)` commits to `corpus.db.fts` *before* `conn.commit()` commits `corpus.db`. A crash in that window leaves `corpus.db.fts` containing OCR chunk IDs absent from `chunk_data`.
- **Why reversing the order makes resume self-healing:** Commit `corpus.db` first (`conn.commit()`), then call `retriever.build_streaming(iter(chunks), prune_missing=False)`. On resume (folder path), `ingest.py:1389` calls `retriever.build_streaming(_chunk_generator(conn))` with `prune_missing=True` (`fts5.py:382,444-445`), which calls `Fts5Store.sync_lazy` + `prune_except(seen)` (`fts5_store.py:614-693`), bringing `corpus.db.fts` into **100% row-for-row parity** with `corpus.db`!
- **One remaining FTS5 caveat (`ingest.py:463`):** OCR `chunk_id` is `f"{rel_key}#ocr-{sha256[:8]}-{i}"`. If Pass 2 (RapidOCR merge) updates a page's text from Pass 1 (Tesseract-only), it must DELETE old `chunk_data` rows for that `(rel_key, sha256[:8])` prefix (in case merged text splits into 2 chunks instead of 1, or vice versa) and pass updated chunks cleanly (pruning deleted Pass-1 chunk IDs from FTS5 via `store.prune_except` or explicit delete-by-chunk-id in `Fts5Store`).

---

## 3. Merge & Routing Policy on the Pi (1-Hour / 1 GB Budget)

### 3.1 Critique of the Proposed Routing Rule & Zero-Cost Signals

Measured on the 145-page O-3 set (`VERIFIED (repo)` + brief):

| Strategy (145-page set, EPYC 7742) | Gold Recall | Table-Row | CER | Digit Recall | Cost / 4,000 Pages (Est. EliteBook) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Tesseract 5.5.4 alone (`dpi200`, `ocr_pages_sweep_tesseract.md:11`) | `72.3%` | `0.869` | `0.193` | `0.852` | `~30–45 min` |
| RapidOCR PP-OCRv6 small (`dpi200 lim960 max`, `ocr_pages_sweep.md:15`) | `83.6%` | `0.239` | `0.406` | `0.878` | `~73–100 min` |
| Tesseract + RapidOCR when `tess_conf < 0.90` only (brief) | `77%` | `~0.87` | `~0.23` | — | `~45–60 min` |
| Full merge: Tesseract + missing RapidOCR lines (brief) | **`84%`** | **`0.87`** | `0.27` | **`0.90`** | `~103–145 min` (**over 1 hr!**) |
| **Proposed: Two-stage + omission/slide/dark/figure routing + token-overlap merge** | **~82–84%** *(target)* | **`>= 0.87`** | **`<= 0.23`** | **`>= 0.89`** | **`~48–62 min`** (hard-capped at 60 min) |

**Why the draft rule (`tess_conf < 0.90 OR page class is slide/scan`, `OCR-SERVICE-CONTRACT.md:28-29`) fails twice:**
1. **`"or slide/scan"` over-triggers:** In `corpus25` post-O-1, `289/387` (`75%`) of flagged images are `pdf_scan_page` and `81/387` (`21%`) are `pdf_page` (`MMLONGDOC-BENCH.md:361,369`). Treating every `scan` as RapidOCR-eligible sends **75–95% of pages** to BOTH engines, blowing the 1-hour budget (~95–130 min).
2. **`mean_conf < 0.90` misses Tesseract's #1 failure mode—silent omission:** On colored slides, boxed diagrams, and chart labels, Tesseract silently skips colored text blocks and returns `mean_conf = 0.94` on the 3 black-on-white lines it *did* read (explaining why `< 0.90` alone gets only `77%` vs `84%`!).

**Better zero-cost routing signals (already available in `images.py:243-300` & rendered PNG, `< 1 ms` on Pi):**
Persist a lightweight `page_class` tag from `list_pdf_images` (`images.py:243-300`, which currently computes these exact features and throws them away!):
1. **Omission detector (post-Tesseract, highest signal!):** Escalate to RapidOCR if Tesseract produces `< 250` non-space chars on a full page (`pdf_scan_page`/`pdf_page`) whose grayscale pixel `stddev > 20` (non-blank), OR `< 60` chars on a figure crop (`pdf_image`/`pptx_media`), OR misses `> 25%` of native tokens on a sparse-text `pdf_page`.
2. **Tail confidence (not just mean!):** Escalate if `tess_mean_conf < 0.90` **OR** `tess_p25_conf < 0.82` **OR** `>= 2` lines have `conf < 0.72` (catches a single garbled table/callout diluted by 30 clean lines).
3. **Slide / graphic / non-white background (distinguishes slides from clean portrait paper scans!):** Escalate if **landscape (`w > h`)** (slides!), **colored/dark background** (`mean_luma < 205` — clean white paper scans sit at `225–250`), **vector-heavy** (`n_vector >= 50` from `images.py:276`), or **`kind in ("pdf_image", "pdf_page", "pptx_media", "image_file")`**.
4. **Skip RapidOCR on clean portrait prose/table scans:** Portrait (`h >= w`), white background (`mean_luma >= 205`), `n_vector < 50`, `tess_chars >= 250`, `tess_mean_conf >= 0.90`, `tess_p25_conf >= 0.82` -> Tesseract already achieves `CER 0.19` and `table-row 0.87`; RapidOCR is pure waste here.
5. **Post-O-4 upgrade path:** Once O-4 fixes RapidOCR's row builder (`table-row 0.24 -> ~0.85`), route landscape/dark slides and `pdf_image`/`pptx_media` **directly to RapidOCR** (skipping Tesseract entirely on those ~20–30% pages -> saves another ~8–12 min!).

### 3.2 Dedup / Merge Rule Audit Against Tables & Numbers

The draft merge rule (`OCR-SERVICE-CONTRACT.md:28`: *"tesseract lines first, then RapidOCR lines whose normalised text is absent from the tesseract text"*) has **three real failure modes** already evidenced by the owner's `CER 0.19 -> 0.27` jump:
1. **Conflicting orphan numbers at page bottom:** When Tesseract reads a table row `"Revenue 2021 $12,450"` with a 1-digit typo (`"$12,459"`) and RapidOCR emits split cells (`"Revenue"`, `"2021"`, `"$12,450"`), `"$12,450"` is absent from Tesseract's text and gets appended at the **bottom of the page** with zero row/column context—leaving *two conflicting numbers* (`12,459` in the table, orphan `12,450` at the footer) that confuse `doc_reader.py` calculation/counting questions!
2. **Near-duplicate glued/punctuation clutter (`CER +0.08`):** A single punctuation diff (`"2021."` vs `"2021"`), hyphen split, or RapidOCR glued word (`"MakingSenseOf"`) fails exact substring absence and appends a duplicate copy of lines Tesseract already read cleanly—inflating chunk length and distorting BM25 IDF.
3. **Low-confidence fragment dumps:** RapidOCR can emit stray 1–2 char noise boxes from chart axes/borders that pass absence checks.

**Safer merge rule (preserves `gold 84%`, `table-row 0.87`, `digit 0.90`, cuts CER bloat):**
1. **Fold & pack before comparing:** Apply `_CHAR_FOLD` (`bench_ocr_pages.py:85-112`) + lowercase + strip spaces/punctuation (`alnum_pack`); if RapidOCR line's `alnum_pack` is a substring of Tesseract's `alnum_pack`, **drop it** (eliminates glued-token & punctuation duplicates!).
2. **Token-coverage gate:** Drop any RapidOCR line if `>= 75%` of its word tokens **and** `100%` of its normalized numbers (`bee.norm_numbers`) already appear in Tesseract's page text. (A genuinely missed number or missed slide callout still passes!)
3. **Confidence & length floor:** Only append RapidOCR lines with `conf >= 0.70` and `len(alnum_pack) >= 2`.
4. **Explicit delimiter (and y-alignment once `boxes` ship):** Append surviving RapidOCR lines under `\n[OCR supplement]\n` (never mutating intact Tesseract table rows above it) so the LLM knows those lines are supplemental recovered labels/text, not extra table rows. Measure immediately on `bench_ocr_pages.py` (target: `gold >= 0.835`, `table-row >= 0.87`, `CER <= 0.23`, `digit >= 0.90`).

### 3.3 Time-Boxed Two-Stage Schedule (1-Hour Budget, 4,000 Flagged Pages)

Running **two sequential passes** instead of interleaved mixed engines gives TWO huge wins: (a) **100% corpus coverage in the first ~30–40 min** (so hitting the 60-min deadline never leaves late files blank), and (b) **zero cross-engine CPU/cache contention** on the 4-core laptop.

| Stage | Time Window | Scope & Priority Order | Laptop Slot Config | Outcome if Stopped Here |
| :--- | :---: | :--- | :--- | :--- |
| **Stage 1: Full Coverage** | `0–35 min` | **Tesseract** on all flagged pages (O-2 priority: `0`-chunk files -> `pdf_scan_page` -> `pdf_page` -> `pdf_image`/`pptx_media`). | 4 Tesseract slots (`OMP_THREAD_LIMIT=1`, 4 cores) | **100% of corpus searchable & committed** (`table-row 0.87`, `CER 0.19`, `gold 72%`). |
| **Stage 2: Targeted Enrichment** | `35–58 min` | **RapidOCR + safer merge** on escalated subset (~25–35% = 1,000–1,400 pages), priority: (1) empty/sparse Tesseract (`<150` chars) -> (2) `tess_conf < 0.85` -> (3) landscape slides / dark bg / vector charts -> (4) `pdf_page` / `pdf_image` crops. | 2 RapidOCR slots (`intra_op=2, inter_op=1`, 4 cores) | Lifts gold recall `72% -> ~83–84%` & digits `0.85 -> 0.90` on hard pages; cleanly stops at deadline (`58 min`). |
| **Tight-Budget Cuts** *(if >4k pages or <45 min)* | Dynamic | Cut in order: (1) skip `pdf_image` crops on dense-text pages (native text exists); (2) tighten Stage 2 to `tess_chars < 150` + `tess_conf < 0.85` + landscape slides (~15%); (3) drop Stage 1 DPI from `200` to `150` (`-18%` time, `table-row 0.872`, `gold -0.9 pp`, `ocr_pages_sweep_tesseract.md:11-12`). Never cut Stage 1 on `0`-chunk files. | Same | Graceful degradation; zero empty files. |

---

## 4. Throughput Sanity-Check & First EliteBook Benchmark Spec

### 4.1 Audit of Owner's 4,000-Page Estimates (The OpenMP Double-Counting Trap)

Look at the exact O-3 sweep JSON timings on AMD EPYC 7742 (`VERIFIED (repo)`, `ocr_pages_sweep_tesseract.json:53,1945` & `ocr_pages_sweep.json:15189`):
- **Tesseract 5.5.4:** `dpi200` -> `p50 1.50 s`, **`mean 1.48 s`**, `p90 2.32 s`; `dpi150` -> `p50 1.30 s`, **`mean 1.22 s`**, `p90 1.95 s`.
- **RapidOCR PP-OCRv6 small (`dpi200 lim960 max`, 4 threads):** `p50 2.15 s`, **`mean 2.08 s`**, `p90 3.54 s` (`lim736 max`: **`mean 1.79 s`**, `p90 2.95 s`, `gold 0.833` vs `0.836`!).

**Why the owner's `tesseract only ~25 min` is optimistic (`VERIFIED (repo)` + `UNVERIFIED (search_web)`):**
1. `4,000 × 1.48 s / 4 slots = 1,480 s = 24.7 min`—that divides `1.48 s` by `4` slots! **BUT `scripts/bench_ocr_pages.py:421` ran `tesseract` WITHOUT `OMP_THREAD_LIMIT=1` under `taskset -c 0-3`**, meaning Tesseract ALREADY used up to **4 OpenMP threads** per page (`UNVERIFIED (search_web summary, tessdoc / man tesseract, 2026-12-01)`).
2. With `OMP_THREAD_LIMIT=1`, 1 single-threaded Tesseract process is ~1.5–1.9× slower than 4-threaded (~`2.2–2.8 s/page` on EPYC), so 4 concurrent 1-thread slots deliver `~2.1–2.6×` aggregate throughput over serial 4-thread—**NOT `4.0×`** (`UNVERIFIED (estimate)`).
3. **Hardware delta (`EPYC 7742` vs `HP EliteBook 840 G8` Core i5-1145G7, 4C/8T, 12–28W TDP):** Tiger Lake has higher single-thread IPC + AVX-512 (`~1.3–1.6×` faster burst per core than Zen 2, `UNVERIFIED (search_web summary, intel.com / notebookcheck.net / servethehome.com, 2026-12-01)`), **partially offsetting** the OpenMP overcount—**HOWEVER**, under a sustained 30–60 min all-core AVX2/AVX-512 load in a thin-and-light chassis, PL1 thermal throttling pulls all-core clocks down toward ~2.4–3.0 GHz (and on battery `LAPTOP-SPEECH.md:105` confirms another ~15% loss!).
4. **RapidOCR scaling nuance (`VERIFIED (repo)`):** On THIS exact EliteBook (`LAPTOP-SPEECH.md:93-95`), ONNX Runtime at **2 intra-op threads was faster than 4 threads** (`483 ms` vs `591 ms` on Supertonic). Thus `2 slots × 2 intra-op threads` (`inter_op=1`) should scale very well (~`1.5–1.8×` faster aggregate than `1 slot × 4T`), making the owner's RapidOCR estimate more plausible than their Tesseract estimate—*provided* Tesseract and RapidOCR do not run concurrently on the same 4 cores!

### 4.2 Revised 4,000-Page Throughput Table (EliteBook 840 G8, AC + `performance`)

| Scenario (4,000 Flagged Pages, Pipelined Pi -> EliteBook) | Owner Est. | My Revised Est. (`UNVERIFIED (estimate)`) | Effective Rate (4 Cores) | Key Assumptions |
| :--- | :---: | :---: | :---: | :--- |
| **Tesseract only (`dpi200`, `OMP_THREAD_LIMIT=1`, 4 slots)** | `~25 min` | **`30–45 min`** *(50–70 min if `OMP_THREAD_LIMIT` forgotten!)* | `0.45–0.68 s/page` | `1.8–2.7 s/page` 1-thread Tiger Lake (sustained PL1) ÷ 4 slots. |
| **Tesseract only (`dpi150`, `OMP_THREAD_LIMIT=1`, 4 slots)** | *(not est.)* | **`25–37 min`** | `0.37–0.55 s/page` | `18%` faster (`1.22` vs `1.48 s` on EPYC) + smaller PNGs. |
| **Stage 1 Tesseract (`dpi200`) + Stage 2 RapidOCR on 25–30% (1,000–1,200 pp, `lim960`, 2×2T)** | `~45–55 min` | **`48–72 min`** *(median `~58 min`; `42–62 min` if Stage 1 @ `dpi150` or RapidOCR @ `lim736`)* | Tess `0.45–0.68 s` + Rapid `1.1–1.5 s` | Fits 1 hr **only** if RapidOCR share stays `<= 30%` and AC `performance` is on! |
| **Both engines on 100% of pages** | `~95–110 min` | **`103–145 min`** | `1.55–2.18 s/page` | Exceeds 1 hr by ~2×; cut unless overnight pre-parse. |

### 4.3 Single Most Useful Measurement First: EliteBook + Pi Benchmark Spec (`scripts/bench_ocr_service.py`)

Before tuning timeouts or routing cutoffs, run ONE 8-minute benchmark on the actual **EliteBook 840 G8** (AC plugged in, `scripts/power_mode.sh max`, `sysfs` thermal logging) + **Pi 4** using 40 stratified pages already in `eval/mmlongdoc/ocr_pages.jsonl` (10 dense 10-K/arXiv prose, 10 tables, 10 scanned slides, 10 vector/figure pages):

1. **Stage A — Pi Render & Encode (`--mode pi-render`, on Pi 4):** Render all 40 PDF pages at `150` and `200 dpi`, comparing Pillow `compress_level=6` vs `compress_level=1`, at `1`, `2`, and `3` `multiprocessing` workers. Print: `dpi, compress_level, workers, render_p50_ms, encode_p50_ms, total_s_per_page_eff, png_kb_p50, png_kb_p90, peak_rss_mb, throttled`.
2. **Stage B — EliteBook Tesseract Concurrency (`--mode laptop-tess`, on EliteBook):** Run 40 pages × 3 repeats (120 images, long enough to hit PL1 thermal steady state!) across `dpi={150,200}`, `slots={1,2,4,6}`, `OMP_THREAD_LIMIT={1,unset}`, `tsv` vs plain stdout. Print: `dpi, slots, omp_limit, eff_s_per_page, p50_s, p90_s, est_4000_min, peak_rss_mb, cpu_mhz_end, temp_c_max`.
3. **Stage C — EliteBook RapidOCR Concurrency (`--mode laptop-rapid`, on EliteBook):** Run 40 pages × 2 repeats across `dpi={150,200}`, `limit_side_len={736,960}`, `slots×threads={(1,4), (2,2), (2,4), (4,1)}` (using 2 worker processes for `slots=2`). Print: `dpi, lim, slots, intra_t, eff_s_per_page, p50_s, p90_s, est_1200_min, peak_rss_mb, cpu_mhz_end, temp_c_max`.
4. **Stage D — Live LAN End-to-End (`--mode lan-e2e`, Pi -> EliteBook once S-1 exists):** Stream 40 pages over the cable (`169.254.x.x`), printing `pi_render_s, net_rtt_ms, server_queue_ms, server_ocr_ms, total_wall_s, eff_s_per_page, 429_count, pi_peak_rss_mb, laptop_peak_rss_mb`.

---

## 5. Security, Failure Modes & Privacy

| Vector | Concrete Risk (`VERIFIED (repo)` where cited) | Mandatory Mitigation |
| :--- | :--- | :--- |
| **LAN / Wi-Fi exposure** | `scripts/stack/pi_firewall.sh:4-5` opens ports in the `public` zone shared with Wi-Fi; Linux weak-host ARP can let Wi-Fi peers probe `$LAPTOP_IP` if firewall doesn't filter by interface/source. | Bind strictly to `$LAPTOP_IP` (refuse `0.0.0.0`/`::` like `music_resolver.py:130`), open `$PORT_OCR/tcp` (`8797`) in `pi_firewall.sh` via **rich rule restricted to `169.254.0.0/16`** (or dedicated `cable` zone), and require Bearer auth on ALL routes including `/v1/health`. |
| **Delegate sandbox loopback** | `scripts/stack/up.sh:7` & `ARCHITECTURE.md:362`: `bwrap --share-net` shares laptop network stack (loopback + `$LAPTOP_IP`). | Mandatory Bearer token on all routes (`~/.config/lan_speech_token` is NOT mounted in `bwrap`), constant-time `hmac.compare_digest` compare, `401` fast-reject before reading body. |
| **Token handling** | Draft invents a second token file (drift risk) and doesn't check file permissions. | Reuse `~/.config/lan_speech_token` (`pi_detect.sh:104-111`, optional `$LAN_OCR_TOKEN` override). Never pass on argv, never log, never write to `config/pi.env`/systemd; **refuse startup if file mode `& 0o077 != 0`**. |
| **Pi-side DoS / crash loops / bombs** | A buggy Pi client could flood connections, upload 100 MB, or send a 6000×6000 PNG decompression bomb; stuck ONNX C++ calls cannot be killed inside a Python thread. | `max_connections = 16`, `Content-Length <= 12 MB` pre-read check, `body_read_timeout_s = 15`, `PIL.Image.MAX_IMAGE_PIXELS = 25_000_000`, weighted 4-core semaphore + `max_queued = 8` immediate `429`, **2-process pool for RapidOCR** (kill+respawn on `504` timeout + recycle worker every 500 pages if RSS > 1.5 GB), `proc.kill()` for Tesseract, `enable_cpu_mem_arena=False` (`ocr.py:447`). |
| **Laptop sleep / cable drop mid-run** | Ultrabook auto-suspends on lid close/idle, hanging TCP sockets; cable replug can reassign `169.254.x.x` (`ARCHITECTURE.md:345`). | Laptop: wrap server in `systemd-inhibit --what=sleep:idle` in `up.sh` + require AC `performance`. Pi: `connect=5s, read=90s` + TCP keepalive; 5 transport/5xx failures trip 60 s breaker -> `auto` falls back to local Pi Tesseract with 1-request half-open probe; `remote` commits finished files and pauses with `pending` images + `ocr_complete='0'` for clean resume. |
| **Mixed engine versions (cache & DB)** | Server model/tessdata upgrade invalidates Pi cache; mid-run fallback mixes remote `tesseract 5.5.4 + rapidocr` with local Pi `tesseract 5.5.0`. | Composite `engine_version` in `/v1/health` + `/v1/ocr` guarantees automatic cache miss on any model/tessdata change. Record `ocr_meta` (`engine`, `versions`, `backend`) per chunk & image row so local-fallback pages are auditable and upgradeable. |
| **Privacy (images leaving Pi)** | Plaintext HTTP carries rendered page PNGs + Bearer token. | Acceptable **only** over the dedicated point-to-point Ethernet cable (`169.254.x.x`) to the owner's own laptop (zero cloud, zero third-party retention). Server writes **zero temp files** (`stdin` pipe) and logs zero pixels/text (`Cache-Control: no-store`). **Hard rule in docs:** never bind to Wi-Fi/campus LAN without TLS. |

---

## 6. Ranked Execution Plan (6 Tickets), Contract-Drift Guard & Verdict

### 6.1 Avoiding Contract Drift (Producer -> Consumer Lock)

1. **Single shared pure-stdlib schema module (`src/voice_agent/rag/ocr_protocol.py`, Ticket S-0):** Mirrors `src/lan_speech/protocol.py` (`VERIFIED (repo)`). Imports **only Python stdlib** so both `pi-rag` (no RapidOCR) and `laptop` venvs import identical frozen dataclasses (`OcrOptions`, `OcrResponse`, `HealthResponse`, `EngineHealth`, `ErrorResponse`), constants (`MAX_IMAGE_BYTES`, `MAX_SIDE_PX`, `MAX_PIXELS`, `PROTOCOL_VERSION`), `options_hash()`, and validators under `mypy --strict`.
2. **Canonical recorded-response fixtures (`tests/fixtures/ocr_service_v1/*.json`):** One JSON fixture per endpoint/status (`health_ok`, `ocr_tess_ok`, `ocr_rapid_boxes_ok`, `err_400`, `err_401`, `err_413`, `err_422`, `err_429`, `err_503`, `err_504`). Server tests (`S-1`) assert live handler output validates against `ocr_protocol` and matches fixture keys/types; client tests (`S-2`) replay the exact fixtures; `S-4` runs one loopback live server+client round trip.

### 6.2 Ordered Ticket List (6 Tickets, Ranked by Value / (Effort × Risk))

```mermaid
flowchart LR
    S0["S-0: Amend contract + shared ocr_protocol.py + fixtures"]
    S1["S-1: Laptop lan_ocr server + stack/firewall wiring"]
    S2["S-2: Pi ocr_client + hash cache + local TSV tesseract"]
    S3["S-3: EliteBook + Pi render benchmark script"]
    S4["S-4: Ingest pipelining, 2-stage routing/merge & FTS5 fix"]
    S5["S-5: Free LAN E2E + O-3 merge bench + Qwen dev gate"]

    S0 --> S1
    S0 --> S2
    S0 --> S3
    S2 --> S4
    S1 --> S5
    S3 --> S5
    S4 --> S5
```

- **Wave 0 (Sequential producer):** `S-0` (locks contract + shared module + fixtures).
- **Wave 1 (3-way PARALLEL — 100% disjoint files):** `S-1` (`src/lan_ocr/*`, `scripts/stack/*`, `pyproject.toml`), `S-2` (`src/voice_agent/rag/ocr_client.py`, `ocr.py`), `S-3` (`scripts/bench_ocr_service.py`).
- **Wave 2 (Sequential after `S-2`; can overlap with `S-1`/`S-3` via fixtures!):** `S-4` (`images.py`, `ingest.py`, `docindex.py`).
- **Wave 3 (Final gate after `S-1`+`S-3`+`S-4`):** `S-5` (`docs/`).

| # & Wave | Ticket (Value/Effort Rank) | Exact Files (Disjoint per Wave) | Offline Unit Tests | Free Acceptance Measurement (`$0` Existing Harness) | Rollback |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **S-0** *(Wave 0, Producer)* | **Finalize Contract + Shared Schema + Fixtures** *(Highest leverage: prevents all drift)* | `docs/OCR-SERVICE-CONTRACT.md`, `src/voice_agent/rag/ocr_protocol.py` (new), `tests/fixtures/ocr_service_v1/*.json` (new), `tests/test_ocr_protocol.py` (new) | Round-trip serialize/parse of every fixture; `options_hash` canonicalization; `lang`/`psm`/bounds rejection; `mypy --strict` + `ruff`. | `pytest tests/test_ocr_protocol.py` passes in **both** `laptop` and `pi-rag` venvs (0 heavy imports). | `git revert` |
| **S-3** *(Wave 1, PARALLEL)* | **EliteBook + Pi Render Benchmark Script** *(High value / tiny effort: kills guesswork)* | `scripts/bench_ocr_service.py` (new), `tests/test_bench_ocr_service.py` (new) | Mocked timing/stats aggregation & CSV/MD table output. | Run §4.3 Stages A–C on Pi 4 + EliteBook (40 pages from `ocr_pages.jsonl`): locks real `dpi`, `limit_side_len`, `slots`, `compress_level=1`, and 4,000-page wall time. | Standalone script |
| **S-1** *(Wave 1, PARALLEL)* | **Laptop `lan_ocr` Model Server & Stack Wiring** | `src/lan_ocr/{__init__,engines,server,__main__}.py` (new), `scripts/stack/{lib,up,down,pi_firewall}.sh`, `pyproject.toml`, `tests/test_lan_ocr_server.py` (new) | Auth (`401`, `hmac`, mode `0600`), refuse `0.0.0.0`, `413` pre-read & `25 MP` bomb check, `422`, `429` queue cap, `504` process kill+respawn, zero temp files, fixture schema parity. | Loopback load test (`scripts/bench_ocr_service.py --mode lan-e2e` on `127.0.0.1`): 0 zombie procs, RSS <= 2.5 GB, weighted 4-core semaphore holds `<= 4` active core units. | `make down` / omit `lan_ocr` |
| **S-2** *(Wave 1, PARALLEL)* | **Pi OCR Client, Hash Cache & Local TSV Tesseract** | `src/voice_agent/rag/ocr_client.py` (new), `src/voice_agent/rag/ocr.py`, `tests/test_ocr_client_s2.py` (new) | Replay all `ocr_service_v1` fixtures; retry + `Retry-After`; 5-fail/60s breaker + 1-probe half-open; `400` does NOT trip breaker; PNG-byte cache key; local TSV conf parsing; `compress_level=1`; `OCR_BACKEND=local\|remote\|auto`. | `pytest tests/test_ocr_client_s2.py tests/test_ocr*.py` + re-run `me4_pi_check.py` OCR bench on Pi verifying TSV confidences & faster PNG encode. | Default `OCR_BACKEND=local` |
| **S-4** *(Wave 2, after S-2)* | **Pipelined Ingest, Two-Stage Routing/Merge & FTS5 Fix** | `src/voice_agent/rag/{images,ingest,docindex}.py`, `tests/test_ingest_remote_ocr_s4.py` (new) | Sliding-window concurrency; PDFium serialized/process-isolated; no `30 s` daemon thread; commit `corpus.db` before FTS5; `ocr_meta` saved on new+reused chunks; `--ocr-deadline-min 0.5`; safer token-overlap merge preserves table rows & avoids dup numbers. | Run `scripts/bench_ocr_pages.py` on 145-page set with new routing+merge: **`gold >= 0.835`, `table-row >= 0.86`, `CER <= 0.23`, `digit >= 0.89`**; O-2 deadline-resume test passes with 0 FTS5 drift. | `OCR_BACKEND=local` / `git revert` |
| **S-5** *(Wave 3, after S-1+S-3+S-4)* | **Live LAN E2E Acceptance & Qwen Dev Gate** | `docs/MMLONGDOC-BENCH.md`, `docs/OCR-SERVICE-CONTRACT.md` (DRAFT -> v1.0) | None (live hardware + bench gate). | Free `$0` gate: (1) Pi -> EliteBook `corpus25` `--ocr` (Pi RSS `<= 250 MB`, 2nd run `100%` cache hit `< 3 s`, mid-run cable unplug -> local fallback + clean resume); (2) Qwen `bench_mmlongdoc.py run --split dev --lane-mode wholedoc` on `corpus25-ocr-lan`: **beats/equals `dev-reader-2a` / `301d`, `WAR_clean <= 12.0%`, `unans >= 23/24`**. | Keep default `OCR_BACKEND=local` if gate misses |

### External Sources (All `UNVERIFIED` — `search_web` summaries only, 2026-12-01; no raw HTML fetched)
- Tesseract OpenMP `OMP_THREAD_LIMIT=1` & CLI TSV columns (`level`, `block_num`, `par_num`, `line_num`, `conf`, `text`, `--dpi`): `https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html` (summary, 2026-12-01).
- Intel Core i5-1145G7 (Tiger Lake, 4C/8T, 12–28W TDP, AVX-512) vs AMD EPYC 7742 (Zen 2, 2.25/3.4 GHz, AVX2, 225W TDP): `https://www.intel.com/` / `https://www.notebookcheck.net/` / `https://www.servethehome.com/` (summaries, 2026-12-01).
- `pypdfium2` ARM Cortex-A72 rasterization range & Pillow `compress_level=1` vs `6` lossless PNG speed: `https://pypi.org/project/pypdfium2/` / `https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#png` (summaries, 2026-12-01).

---

### 6.3 Final Verdict & Required Changes

VERDICT: AMEND
1. Reuse `~/.config/lan_speech_token` (`$LAN_SPEECH_TOKEN`, mode `0600` enforced, `hmac.compare_digest`), assign `PORT_OCR=8797`, and add a `169.254.0.0/16`-scoped rule in `scripts/stack/pi_firewall.sh`.
2. Add `boxes` to `POST /v1/ocr` `200`, composite `engine_version` (including model/tessdata hash) in both `/v1/health` and `/v1/ocr`, `physical_cores`/`logical_cpus` (fix `cores: 8`), unified error JSON, `lang`/option allowlists, and `max_pixels=25M` + `Content-Length` pre-read caps.
3. Replace independent `4+2` semaphores with a weighted 4-core semaphore (`tesseract=1` with `OMP_THREAD_LIMIT=1` + `tsv` + `stdin`, `rapidocr=2` in a killable 2-process pool) plus `max_queued=8` immediate `429` (`max_queue_wait_s=15`) and `systemd-inhibit`.
4. Create shared stdlib `src/voice_agent/rag/ocr_protocol.py` + `tests/fixtures/ocr_service_v1/*.json` (`S-0`) before parallel `S-1`/`S-2` coding to eliminate contract drift.
5. Fix `ingest.py`/`ocr.py`: remove hardcoded `t.join(timeout=30)`, add pipelined render+HTTP concurrency (process-isolated PDFium, PNG `compress_level=1`), upgrade local `run_tesseract` to TSV, key cache by rendered PNG `sha256`, commit `corpus.db` before FTS5, drop per-file `ord` renumber, and persist `ocr_meta`.
6. Replace `"or slide/scan"` with a two-stage schedule (Pass 1 Tesseract all pages -> Pass 2 RapidOCR on omitted/low-conf/landscape-slide/dark/figure pages, `<= 30%`) and replace substring merge with folded token-coverage dedup (`< 75%` overlap, `conf >= 0.70`, `[OCR supplement]` delimiter).
7. Run `scripts/bench_ocr_service.py` (`S-3`) on the EliteBook + Pi 4 first to replace unmeasured estimates (correcting the OpenMP double-counting in the 25-min estimate) before promoting `OCR_BACKEND=auto`.
8. Keep `OCR_BACKEND=local` default until `S-5` passes the free 145-page merge gate, live cable fallback/resume test, and Qwen `dev-reader` gate.
