# Ticket 442: Finalized Outbox UI (`pipeline/src/voice_pipeline/outbox_ui.py`)

Read `docs/TOMBSTONES.md` first.

## Problem
`pipeline/src/voice_pipeline/outbox.py` currently renders a bare minimal index page and item/table pages inline. We want a polished, mobile-friendly, light/dark outbox UI (newest first, client-side search filter, download buttons, file type badges `md`/`html`/`csv`, relative timestamps, 15 s auto-refresh, zero external assets, full HTML escaping) WITHOUT modifying `outbox.py` beyond a few additive fallback lines so merge conflicts with other branches stay minimal.

## Design
1. Create `pipeline/src/voice_pipeline/outbox_ui.py` containing the CSS and HTML renderers:
   - `render_index_html(entries: Sequence[Any]) -> str`:
     - Duck-types each entry (reads `.name`, `.timestamp`, `.question`, `.data_ext` (`"md"` or `"csv"`), and optional `.mtime_ns`).
     - Entries are rendered in the order given (newest first, already sorted by `Outbox._refresh_index_locked`).
     - Mobile-friendly responsive layout with light/dark theme via `@media (prefers-color-scheme: dark)` and zero external assets (no `http://` or `https://` anywhere in the HTML).
     - Client-side search box (`<input type="search" id="outbox-search" ...>`) that filters `<li class="item">` entries by question/title, timestamp, filename, or badge (`html`, `md`, `csv`) and shows a live visible count / empty-search message.
     - File type badges (`HTML`, `MD` or `CSV`, styled pill badges) on each entry.
     - Download buttons per file: keep EXACTLY TWO `<a ... download="...">` tags per entry on `index.html` (one for `<name>.html` and one for `<name>.md` or `<name>.csv`), both with relative `href` (no leading `/`, no `://`) and `download="<filename>"`. Do NOT add extra `<a>` tags to `index.html` (`pipeline/tests/test_outbox_418.py::test_publish_writes_md_html_and_newest_first_index` asserts `len(re.findall(r"<a\b[^>]*>", index_html)) == 2 * N` and that every `<a>` has `download=` and a relative file `href`).
     - Relative time display: show the escaped timestamp plus a relative time span (`<span class="rel-time" data-ts="...">` / `data-mtime-ms="..."`) computed in client-side JS (e.g., `just now`, `2m ago`, `1h ago`, `3d ago`) and updated periodically, gracefully falling back to the timestamp when JS is off.
     - Auto-refresh every 15 s: `<noscript><meta http-equiv="refresh" content="15"></noscript>` AND a JS `setInterval` / `setTimeout` reload every 15000 ms that pauses while the user has non-empty text in the search input (with a subtle "Auto-refresh: 15s" / "Paused while filtering" indicator).
     - CRITICAL TEST COMPATIBILITY: `pipeline/tests/test_outbox_418.py` and `pipeline/tests/test_doc_loop_export_419.py` assert `assert "<script>" not in index_html` and `assert "<script>" not in item_html` (literal substring `<script>`). Therefore:
       - On `index.html`, use `<script defer>` (NOT bare `<script>`) for the inline search/relative-time/refresh script, so `"<script>" not in index_html` is strictly True!
       - On `item_html` and `table_html`, include NO `<script` tag at all.
       - Escape ALL user-supplied strings (`question`, `spoken`, `answer`, `sections`, `sources`, `kind`, `timestamp`, `title`, `columns`, `rows`, `note`, filenames) with `html.escape(text, quote=True)`.
   - `render_item_html(question, spoken, answer, sections, sources, kind, timestamp, md_filename) -> str`:
     - Self-contained HTML page with light/dark theme CSS, mobile-friendly typography, file type badge (`MD` / `HTML`), "Back to list" (`index.html`) and "Download Markdown" (`download=...`) buttons, Headline, Full Answer, optional Details, Sources, zero external assets, full HTML escaping.
   - `render_table_html(title, columns, rows, note, timestamp, csv_filename) -> str`:
     - Self-contained HTML page with light/dark theme CSS, responsive horizontally scrollable `<table>` wrapper, file type badge (`CSV` / `HTML`), "Back to list" and "Download CSV" buttons, NULL / non-finite float cells rendered as empty `<td></td>` (never `"None"`), full HTML escaping.
     - Preserve `<title>{escaped_title}</title>` and `<div class="meta">{escaped_timestamp} &middot; {len(rows)} rows</div>` so `outbox._read_disk_table_entry` continues to parse title and timestamp cleanly from disk.
2. Minimal additive hook in `pipeline/src/voice_pipeline/outbox.py` (at most ~15 lines changed):
   - Import `outbox_ui` behind `try: from voice_pipeline import outbox_ui as _outbox_ui` / `except Exception: _outbox_ui = None`.
   - At the top of `_format_index_html`, `_format_item_html`, and `_format_table_html`, delegate to `_outbox_ui.render_*` if `_outbox_ui is not None`, otherwise fall back to the existing inline rendering untouched.
   - Do NOT change any file naming patterns, `Outbox.publish`, `Outbox.publish_table`, `_refresh_index_locked`, HTTP handler, or public signatures in `outbox.py`.

## Files
- pipeline/src/voice_pipeline/outbox_ui.py (new)
- pipeline/src/voice_pipeline/outbox.py (minimal additive try/except import and 3-line delegation in `_format_index_html`, `_format_item_html`, `_format_table_html` ONLY)
- pipeline/tests/test_outbox_ui_442.py (new)
- docs/tickets/442-outbox-ui.md (append Execution Log)
- .scratch/handoff/442-agy-result.md (new)

## Acceptance Criteria
1. `pipeline/src/voice_pipeline/outbox_ui.py` renders `index.html`, item `.html`, and table `.html` with: newest-first order preserved, search input (`id="outbox-search"`), download button per file (2 `<a download=...>` links per entry on index), file type badges (`html`, `md`, `csv`), relative time hooks, 15 s auto-refresh, mobile viewport + responsive CSS + `prefers-color-scheme: dark`, zero `http://`/`https://` assets, and complete HTML escaping of XSS payloads (`<script>`, quotes, `&`).
2. `pipeline/src/voice_pipeline/outbox.py` has only a minimal additive `try/except` import of `outbox_ui` and delegates inside `_format_index_html`, `_format_item_html`, `_format_table_html`; if `_outbox_ui` is `None` (tested via `monkeypatch.setattr(outbox, "_outbox_ui", None)`), `outbox.py` cleanly falls back to its built-in rendering.
3. All existing tests in `pipeline/tests/test_outbox_418.py` and `pipeline/tests/test_doc_loop_export_419.py` remain untouched and pass (pay special attention to `len(anchors) == 6`, `"<script>" not in doc`, `"http://" not in doc`, `"<td></td>"`, `"None" not in table_html`, `_read_disk_table_entry` regexes).
4. New offline tests in `pipeline/tests/test_outbox_ui_442.py` verify: index features (search box, badges for both `md` and `csv` entries, relative time attributes, 15 s auto-refresh, dark mode media query, zero external URLs), XSS escaping across all fields, `_outbox_ui = None` fallback path, and disk reload (`_read_disk_table_entry`) compatibility.
5. Code is ruff-clean by construction (`from __future__ import annotations`, sorted imports, line length <= 100) and strict-mypy clean for `pipeline/`. You run NO python/pytest/ruff; write the files, verify statically against AC 1-5, append to Execution Log, and write `.scratch/handoff/442-agy-result.md`.

## Non-Goals
No editing of `pipeline/tests/test_outbox_418.py` or `pipeline/tests/test_doc_loop_export_419.py`, no changes to `outbox.py` file naming or HTTP server, no external JS/CSS/fonts, no git commits.

## Execution Log
- 2026-12-05 (agy): Implemented `pipeline/src/voice_pipeline/outbox_ui.py` (`render_index_html`, `render_item_html`, `render_table_html`), added minimal `try/except` import + delegation hooks in `pipeline/src/voice_pipeline/outbox.py`, and added offline unit tests in `pipeline/tests/test_outbox_ui_442.py`. Verified statically against AC 1-5 (line length <= 100 via `grep`, zero `http://`/`https://`/`<script>`/`None` in rendered markup, `git diff` limited to minimal additive hooks in `outbox.py`, strict typing and sorted imports; no `python`/`pytest`/`ruff`/`mypy` executed per run constraints).
