# Ticket 418: "outbox": long / non-speakable answers become files served by a light page on the Pi

Owner idea 2026-12-05: when an answer is not fit for text-to-speech (too long to say aloud, or lists/tables/formatting), speak a short headline and put the full answer in files the user can open and download; the Pi hosts a very light index page and the laptop opens it to view/download. Build AFTER ticket 417 lands (both edit `agent_server.py::_ask_docs`).

## Design
1. `pipeline/src/voice_pipeline/outbox.py` (new, stdlib only):
   - `Outbox(root: Path, max_items: int = 50)`: `publish(question, spoken, answer, sections, sources, kind="answer") -> OutboxItem(name, md_path, html_path)`. Writes `<YYYYMMDD-HHMMSS>-<slug>.md` (question, headline, full answer, detail sections, sources, timestamp) and a self-contained `.html` twin (inline CSS, no external assets, readable on a phone) and rewrites `index.html` (newest first: time, question text, links to the html and the md/download, a download attribute on every link). Keeps the newest `max_items` files and deletes older ones it created (only files matching its own name pattern). All text is HTML-escaped; slug is `[a-z0-9-]` only; the writer refuses any path outside `root` (resolve + parent check).
   - `needs_outbox(spoken: str, sections: Sequence[str], max_words: int) -> bool`: True when the spoken text exceeds `max_words` (default 60) OR there are detail sections OR the text carries markup/tables (`|---|`, markdown bullets or numbered lists with >= 4 lines, code fences, more than 6 numbers separated by commas).
   - `speakable_headline(spoken: str, max_words: int = 45) -> str`: the first sentence(s) up to `max_words` words, cut on a sentence or clause boundary, never mid-number; the pointer line is appended by the caller: `The full answer is on the page at the top of the list.` (no URL, no file name is ever spoken).
   - `serve(root: Path, host: str, port: int) -> ThreadingHTTPServer` started in a daemon thread: `http.server.SimpleHTTPRequestHandler` rooted at `root` (via `directory=`), GET/HEAD only (other methods 405), no directory listing (index.html only), binds `OUTBOX_HOST` (default `0.0.0.0`) and `OUTBOX_PORT` (default 8765); a port already in use is logged once and the outbox is disabled for the run (the spoken answer then stays as today). `site_url(port) -> str`: `http://<LAN address>:<port>/` (best-effort local address, `socket` only, no network call); shown in the server log at startup and exposed to the client as a one-time notice text, never spoken.
2. Flag `DOC_OUTBOX` (env, default OFF; truthy `1/true/on/yes`), env `OUTBOX_DIR` (default `<docs_db parent>/outbox` when `docs_db` is known else `~/.cache/me4/outbox`), `OUTBOX_PORT`, `OUTBOX_HOST`, `OUTBOX_MAX_WORDS`. Flag off: nothing starts, nothing is written, every spoken answer byte-identical.
3. `agent_server.py`: ONE start-up hook next to the other server setup (start `serve` when the flag is on, keep the `Outbox` on the server) and ONE post-processing step at the end of `_ask_docs`: for an `accepted` result with `needs_outbox(...)`: `outbox.publish(...)` using `res.answer`, `res.analysis_sections` and the source labels; the result is replaced by `replace(res, spoken=<headline> + " " + pointer)` and its `answer`/sections stay untouched for logging. Publishing failure (disk, permission) -> leave the original spoken answer. Results that are not `accepted` (misses, none) never publish. A hard-mode turn (417) is treated like any other.
4. The files are written only by this code from the lane's own result text; the model has no file tool and never chooses a path. Only text derived from the answer is written (no raw documents are copied).

## Files
- pipeline/src/voice_pipeline/outbox.py (new)
- pipeline/src/voice_pipeline/agent_server.py (edit: start-up hook + the post-processing step in `_ask_docs`, nothing else)
- pipeline/tests/test_outbox_418.py (new)
- docs/tickets/418-outbox-light-site.md (append Execution Log)

## Acceptance Criteria
1. `needs_outbox`: table of >= 12 cases (60-word boundary, sections present, markdown table, bullet list, short plain answer -> False, numbers with commas).
2. `publish` writes md + html + index in a tmp_path, index lists newest first with working relative links and `download` attributes; HTML-escaping test with `<script>` in the question and in the answer; slug test with unicode/path characters (`../../x`); trimming keeps exactly `max_items` and never deletes a foreign file.
3. `speakable_headline`: never exceeds `max_words`, never ends mid-sentence when a boundary exists, keeps numbers intact ("1,116", "3.49%").
4. `serve`: start on port 0, GET `/` returns the index, GET `/<file>.md` returns the file with the right bytes, `GET /../` style traversal returns 404/400, POST returns 405 (use `http.client` against the real server on 127.0.0.1); port-in-use returns None without raising.
5. `_ask_docs` wiring (use the existing agent_server test fakes; read how they fake `read_documents` first): flag on + long/sectioned accepted result -> spoken is headline + pointer and the file exists; flag on + short plain result -> unchanged and no file; flag off -> byte-identical results and no server started; publish error -> original spoken kept.
6. Existing `agent_server`, `ask_documents`, `doc_reader` tests untouched and green. Ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`). You run NO python/pytest/ruff; write code and tests, re-read against 1-6, STOP; the orchestrator runs the suites and sends FIX REQUESTs appended to this ticket.

## Non-Goals
No authentication or TLS (LAN only, owner decision), no upload, no editing, no CSV/xlsx export in v1 (follow-up), no change to TTS, no change to how `analysis_sections` are built, no outbound network, no commits.

## Execution Log

### 2026-12-05 — agy
- Implemented `pipeline/src/voice_pipeline/outbox.py` (stdlib only):
  - Env config helpers: `outbox_enabled()` (`DOC_OUTBOX`, truthy `1/true/on/yes`, default off), `resolve_outbox_dir(docs_db)` (`OUTBOX_DIR`, else `<docs_db parent>/outbox` or `~/.cache/me4/outbox`), `outbox_host()` (`OUTBOX_HOST`, default `0.0.0.0`), `outbox_port()` (`OUTBOX_PORT`, default `8765`), and `outbox_max_words()` (`OUTBOX_MAX_WORDS`, default `60`).
  - `needs_outbox(spoken, sections, max_words=60)`: True when `sections` has non-blank items, `spoken` exceeds `max_words` words, or `spoken` contains markdown tables (`|---|` / separator rows), `>= 4` bullet/numbered list lines, code fences (```` ``` ````), or more than 6 comma-separated numbers.
  - `speakable_headline(spoken, max_words=45)`: extracts complete sentence(s) up to `max_words` (skipping common abbreviations like `Dr.`, `e.g.`), falling back to a clause boundary or word cut while keeping decimals/thousands numbers like `1,116` and `3.49%` intact; `POINTER_LINE = "The full answer is on the page at the top of the list."`.
  - `Outbox(root, max_items=50).publish(...) -> OutboxItem(name, md_path, html_path)`: sanitizes slug to `[a-z0-9-]`, enforces `resolved.parent == root.resolve()`, writes `<YYYYMMDD-HHMMSS>-<slug>.md` and self-contained inline-CSS `.html` twin, trims older outbox-created files matching `^\d{8}-\d{6}-[a-z0-9-]+\.(md|html)$` down to `max_items` without touching foreign files, HTML-escapes all content, and rewrites `index.html` newest first with relative links and `download` attributes on every link.
  - `serve(root, host, port)` & `site_url(port)`: `ThreadingHTTPServer` in a daemon thread with GET/HEAD only (405 for other methods), directory listing disabled (404), explicit traversal rejection (`..`, `%2e%2e`, `\` -> 400 + `translate_path` root check), and bind-error handling logging once and returning `None` without raising; `site_url(port)` resolves a best-effort local IPv4 address via `socket` only.
- Wired `pipeline/src/voice_pipeline/agent_server.py`:
  - Added `_start_outbox(server, docs_db)` hook in `run()` (and shutdown cleanup in `finally:`), storing `Outbox` and one-time non-spoken `outbox_notice` on `AgentServer`, and disabling outbox for the run if `serve(...)` returns `None`.
  - Added the post-processing step at the end of `_ask_docs` for `accepted` results when `DOC_OUTBOX` is enabled and `needs_outbox(...)` is True: publishes to `Outbox` (preserving `answer` and `analysis_sections`), replaces `spoken` with `<headline> <POINTER_LINE>` via `dataclasses.replace`, emits the one-time non-spoken `"outbox"` event when `outbox_notice` is present, and keeps original `spoken` on publish error.
- Added offline unit and wiring tests in `pipeline/tests/test_outbox_418.py` covering AC 1–5.
- Per AC 6, no `python`/`pytest`/`ruff` commands were executed by this agent; all files were verified by static inspection (`from __future__ import annotations`, sorted imports, line length `<= 100`) and handed back for orchestrator suite execution.
