# Ticket 441: Lightweight LAN Upload UI (`src/voice_agent/ui/`)

Read `docs/TOMBSTONES.md` first.

## Problem
Users need a simple browser page on the LAN to drop documents or a `.zip` corpus, pick an OCR mode, watch ingest and OCR progress, inspect the indexed documents, download the built `corpus.db`, and jump to the outbox page — with zero new dependencies (stdlib `http.server` only) and strict upload/path safety.

## Design
1. New package `src/voice_agent/ui/` (new files only; do NOT edit `ingest.py`, `ocr.py`, `vision_ocr.py`, `zipguard.py`, `zipingest.py`, or `outbox.py`):
   - `src/voice_agent/ui/__init__.py`: minimal package docstring and exports.
   - `src/voice_agent/ui/static/index.html`: single self-contained HTML5 page with inline CSS and inline JS (zero external assets, zero CDN links). Mobile-friendly responsive layout with light/dark theme via `@media (prefers-color-scheme: dark)`.
   - `src/voice_agent/ui/upload_server.py`: stdlib `http.server.ThreadingHTTPServer` + `BaseHTTPRequestHandler`.
2. UI features in `src/voice_agent/ui/static/index.html`:
   - Drag-and-drop zone + file picker (`<input type="file" multiple>`) accepting loose files or a `.zip`.
   - Corpus name text input (default `default`).
   - OCR mode radio buttons:
     - `auto` (checked by default): "Auto (recommended) — local first; empty or low-confidence pages re-read by Gemini vision through OpenRouter when a key is present"
     - `local`: "Local only — RapidOCR / Tesseract on this machine (free)"
     - `vision`: "Gemini vision only — OpenRouter vision OCR (spends)"
   - Spend cap number input (`vision_max_usd`, default `0.10`, USD) and a visible OpenRouter key indicator ("OpenRouter key: present" / "OpenRouter key: missing") populated from `GET /api/config` (never displays or transmits any key material).
   - Upload button submits `POST /api/upload` (`multipart/form-data`), then polls `GET /api/status/<job_id>` every 1 second until `status` is `"done"` or `"error"`.
   - Live progress panel showing: status, requested OCR mode, **actual OCR backend** (derived strictly from corpus provenance, never echoed from requested mode), files done / total / failed, OCR pages read / pending / skipped / unread, vision fallback count, and errors list.
   - When done: table of indexed documents (`name`, `kind`, `status`, `chunks`, `ocr_pages`), a "Download corpus.db" link (`/api/download/<corpus>`), and a link to the Outbox page (from `outbox_url`).
   - All dynamic text rendered via `textContent` / safe DOM creation (never `innerHTML` with untrusted strings).
3. Server API & behavior in `src/voice_agent/ui/upload_server.py`:
   - Environment defaults:
     - `UI_WORKSPACE` (default `~/me4-workspace`, expanded via `Path(...).expanduser().resolve()`)
     - `UI_MAX_MB` (default `200`, positive integer; max request body bytes = `max_mb * 1024 * 1024`)
     - `OUTBOX_PORT` (default `8765`, used to build default `outbox_url` via LAN IP or `http://127.0.0.1:<port>/`)
   - Known routes ONLY (unknown paths -> 404; methods other than GET/POST -> 405 with `Allow` header; GET on POST-only or POST on GET-only -> 405; unsafe paths with `..`, `%2e%2e`, `\`, or `\x00` -> 400):
     - `GET /` and `GET /index.html`: serve `static/index.html` (`text/html; charset=utf-8`).
     - `GET /api/config`: JSON `{"workspace": str, "max_mb": int, "openrouter_key_present": bool, "outbox_url": str, "corpora": list[str]}`. Check OpenRouter key presence via `vision_ocr.load_api_key() is not None` (or a configurable `key_present_fn` for tests) and NEVER include or log key contents.
     - `POST /api/upload`:
       - Enforce `Content-Length` BEFORE reading full body; reject missing/negative with 400 and `> max_bytes` with `413 Payload Too Large` (`{"error": "..."}`). Also bound actual socket reads to `max_bytes + 1`.
       - Parse `multipart/form-data` using stdlib only (no `cgi` module — removed in Python 3.13; use `email.parser.BytesParser` or a clean boundary parser).
       - Validate & sanitize `corpus`: normalize/validate to match `^[a-z0-9][a-z0-9_-]{0,63}$` (reject empty, `..`, slashes, or invalid chars with 400).
       - Validate `ocr_mode` in `{"auto", "local", "vision"}` (default `"auto"`; reject others with 400).
       - Validate `vision_max_usd`: finite positive float (default `0.10`; reject invalid/non-positive with 400).
       - Require at least one uploaded file (else 400).
       - Sanitize every filename: strip path components (both `/` and `\`), strip leading dots, replace characters outside `[A-Za-z0-9._-]` with `_`, reject empty / `.` / `..` / names containing NUL. Deduplicate colliding sanitized filenames cleanly.
       - Write ONLY under `workspace / corpus / "raw"` (verify every resolved target path `is_relative_to(workspace.resolve())`, else 400).
       - Zip safety: if an uploaded file ends with `.zip`, run `zipguard.preflight_zip(zip_path, label="upload", scan_xml_members=False)` AND inspect every `ZipInfo` member with `zipingest.validate_members` (or explicit zip-slip check: reject `..`, absolute paths, drive letters, backslashes escaping root, symlinks, encrypted members, nested archives). If `preflight_zip` returns an error OR any member is refused for path escape/zip-slip/symlink/etc., delete the staged file and return HTTP 400 JSON `{"error": "..."}` before starting ingest.
       - Decide `src_path`: if a single `.zip` was uploaded (and no other files), `src_path` is that validated `.zip` path; otherwise `src_path` is `workspace / corpus / "raw"`. `db_path` is `workspace / corpus / "corpus.db"`.
       - Spawn a daemon background thread running `ingest_fn(src_path, db_path, ocr_mode=ocr_mode, vision_max_usd=vision_max_usd)` under a server lock for env-var safety. Return HTTP `202 Accepted` with JSON `{"job_id": ..., "corpus": ..., "status": "running", "requested_ocr": ocr_mode}`.
     - `GET /api/status/<job_id>`: return 404 for unknown `job_id`, else 200 JSON:
       - `job_id`, `corpus`, `status` (`"running"` | `"done"` | `"error"`), `requested_ocr`, `actual_ocr_backend`, `files_total`, `files_done`, `files_failed`, `chunks`, `ocr` (`{"read": int, "pending": int, "skipped": int, "unread": int, "vision_fallback": int}`), `errors` (`list[str]`), `documents` (`list[dict]`, each `{"name": str, "kind": str, "status": str, "chunks": int, "ocr_pages": int}`), `download_url`, `outbox_url`.
       - Inspect `corpus.db` in read-only mode (tolerating missing/locked DB while ingest initializes) to populate live file/OCR counts, indexed documents, and **actual OCR backend** from DB provenance (`meta` keys like `ocr_backend`/`ocr_provenance`, optional `images` provenance columns if present, `images.note`/`images.error`, and `chunk_data` where `converter='ocr'`). Never derive `actual_ocr_backend` from `requested_ocr`: e.g., return `"none"` when 0 images exist, `"vision"` / `"local"` / `"local+vision"` / `"skipped"` / `"unknown"` based strictly on what the DB records (degrading gracefully while ticket 432 is not yet merged).
     - `GET /api/download/<corpus>`: validate `corpus` against `^[a-z0-9][a-z0-9_-]{0,63}$` (400 if invalid), verify `(workspace / corpus / "corpus.db").resolve()` is inside `workspace.resolve()` and exists as a regular file (404 if missing), stream file with `Content-Type: application/vnd.sqlite3` and `Content-Disposition: attachment; filename="<corpus>-corpus.db"`.
   - Default `default_ingest_fn(src_path: Path, db_path: Path, *, ocr_mode: str, vision_max_usd: float) -> Any`:
     - Under a module lock, temporarily sets `os.environ["OCR_BACKEND"] = ocr_mode` and (for `vision` or `auto`) `os.environ["VISION_OCR_MAX_USD"] = f"{vision_max_usd:.4f}"`, calls `voice_agent.rag.ingest.ingest(src_path, db_path, ocr_run=True)`, and restores the original env vars in `finally`.
   - Public API: `create_server(host="0.0.0.0", port=8780, *, workspace=None, max_mb=None, ingest_fn=None, outbox_url=None, key_present_fn=None) -> ThreadingHTTPServer`, plus `main(argv=None) -> int` CLI supporting `--host`, `--port`, `--workspace`, `--max-mb`, `--outbox-url`, `--outbox-port`.

## Files
- src/voice_agent/ui/__init__.py (new)
- src/voice_agent/ui/upload_server.py (new)
- src/voice_agent/ui/static/index.html (new)
- tests/test_upload_ui_441.py (new)
- docs/tickets/441-upload-ui.md (append Execution Log)
- .scratch/handoff/441-agy-result.md (new)

## Acceptance Criteria
1. `GET /` serves `index.html` (200, `text/html`), contains zero `http://` or `https://` external asset links, supports light/dark `prefers-color-scheme`, has OCR radio buttons (`auto`, `local`, `vision`), spend cap input, and OpenRouter key presence indicator.
2. `GET /api/config` returns `max_mb`, `openrouter_key_present` (boolean only, never key material), `outbox_url`, and `workspace`.
3. Offline HTTP round-trip test against `127.0.0.1` port 0 with a fake `ingest_fn` that writes a minimal valid sqlite `corpus.db` (`meta`, `files`, `chunk_data`, `images`): `POST /api/upload` (both loose files and valid `.zip`) returns 202 with `job_id`; polling `GET /api/status/<job_id>` reaches `"done"`, reports files/chunks/OCR counts, lists indexed documents, and reports `actual_ocr_backend` from DB provenance (verified with a test where `requested_ocr="vision"` but DB provenance shows local or skipped, proving `actual_ocr_backend` comes from DB and not the request); `GET /api/download/<corpus>` returns the sqlite bytes.
4. Safety HTTP round-trip tests against `127.0.0.1` port 0:
   - Path traversal attempts (`GET /../etc/passwd`, `GET /%2e%2e/secret`, `GET /api/download/..`, `POST /api/upload` with `corpus="../evil"`, filename `../../evil.txt`) are rejected with 400 (or 404) and write nothing outside `workspace`.
   - Zip-slip `.zip` (member `../../escape.txt`) is rejected with 400 before `ingest_fn` is called and writes nothing outside `workspace`.
   - Oversized upload (`> max_mb` / `UI_MAX_MB`) is rejected with 413.
   - Wrong HTTP methods (`DELETE /`, `PUT /api/upload`, `POST /api/config`, `GET /api/upload`) return 405 with `Allow`.
5. No edits to any existing file (`ingest.py`, `ocr.py`, `zipguard.py`, etc.). Zero network calls, zero paid APIs, stdlib-only server.
6. Code is ruff-clean by construction: `from __future__ import annotations`, sorted imports, line length <= 100, Python 3.12+ compatible (no `cgi`). You run NO python/pytest/ruff; write the files, verify statically against AC 1-6, append to Execution Log, and write `.scratch/handoff/441-agy-result.md`.

## Non-Goals
No authentication, no HTTPS/TLS, no new third-party dependencies, no edits to `ingest.py`/`ocr.py`/`vision_ocr.py`, no real model/network calls in tests, no git commits.

## Execution Log

### 2026-12-05 (agy)
- Created `src/voice_agent/ui/__init__.py` exporting `create_server`, `default_ingest_fn`, and `main`.
- Created `src/voice_agent/ui/static/index.html`: single self-contained HTML5 page with inline CSS/JS, light/dark `@media (prefers-color-scheme: dark)` styling, drag-and-drop + multi-file picker, corpus name input, OCR mode radio buttons (`auto`, `local`, `vision`), `vision_max_usd` spend cap input, OpenRouter key presence badge from `GET /api/config`, 1s status polling, safe `textContent`/DOM rendering (zero `innerHTML`), document table, `corpus.db` download link, and Outbox link; zero `http://` or `https://` links anywhere in the file.
- Created `src/voice_agent/ui/upload_server.py` (stdlib only, `from __future__ import annotations`, no `cgi`):
  - `create_server(...)`, `default_ingest_fn(...)`, and `main(argv)` CLI (`--host`, `--port`, `--workspace`, `--max-mb`, `--outbox-url`, `--outbox-port`).
  - Route & method dispatch returning 400 on unsafe paths (`..`, `%2e%2e`, `\`, `\x00`), 404 on unknown paths, and 405 with `Allow` on wrong HTTP methods.
  - `GET /api/config` returning `workspace`, `max_mb`, `openrouter_key_present` (boolean only via `vision_ocr.load_api_key() is not None` or `key_present_fn`), `outbox_url`, and `corpora`.
  - `POST /api/upload` enforcing `Content-Length` and bounded reads (`413` over limit), stdlib multipart boundary parsing, strict corpus & filename sanitization, zip safety via `zipguard.preflight_zip(..., scan_xml_members=False)` + `zipingest.validate_members` + explicit zip-slip/symlink/encrypted/nested-archive checks before spawning background ingest under server lock, returning `202` with `job_id`.
  - `GET /api/status/<job_id>` inspecting `corpus.db` read-only (`meta`, `files`, `chunk_data`, `images`, tolerant of missing/minimal columns) and deriving `actual_ocr_backend` strictly from DB provenance (never `requested_ocr`).
  - `GET /api/download/<corpus>` validating corpus name and workspace containment and streaming `corpus.db` (`application/vnd.sqlite3`).
- Created offline HTTP test suite in `tests/test_upload_ui_441.py` covering `GET /`, `GET /api/config` (and no key leak), loose-file & `.zip` round-trips against `127.0.0.1:0`, DB-provenance `actual_ocr_backend` independence from `requested_ocr`, path traversal, zip-slip rejection before `ingest_fn`, `413` oversized uploads, `405` with `Allow`, and `default_ingest_fn` env restore.
- Static verification performed (per no-python/pytest/ruff constraint): verified zero `http://`/`https://` and zero `innerHTML` in `index.html`, line length <= 100 across all created Python files, `from __future__ import annotations`, sorted imports, no `cgi`, and no edits to existing source files. Runtime `pytest`/`ruff`/`mypy` execution not run per session constraint.
