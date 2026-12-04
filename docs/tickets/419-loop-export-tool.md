# Ticket 419: loop tool `export` (a query result becomes a downloadable CSV/HTML table in the outbox)

Found by the owner's task h6 (hrd-013: "Fill out the 7-Eleven daily cycle count sheet for today and give me the completed sheet", `eval/me4zip_hard/hrd-013-row.json` + `hrd-013-golden.json`). Measured 2026-12-05 with DeepSeek v4.1 flash through the loop: the side table `t_..__cycle_count` ALREADY holds every derived value (system_qty computed by ticket 390a; counted_qty, variance, variance_value_php, notes are NULL because they are physical-count inputs), but the loop can only SPEAK an answer: after one `sql` call it stopped with `unverified_answer` and abstained. The agent needs a way to DELIVER a table. Depends on ticket 418 (outbox) being merged: read `pipeline/src/voice_pipeline/outbox.py` first and reuse its `Outbox` (do not duplicate file writing or serving).

## Design (flag `DOC_EXPORT`, default OFF; flag off = loop tool list, prompts and traces byte-identical)
1. `outbox.py` (small additive edit, owned by this ticket only for this method): `Outbox.publish_table(title: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], note: str = "") -> OutboxItem` writes `<ts>-<slug>.csv` (UTF-8 with BOM so spreadsheet apps open it, `csv` stdlib, formulas neutralised: a cell starting with `=`, `+`, `-`, `@` is prefixed with a single quote), an `.html` twin with a real `<table>` (escaped) and the note, and refreshes the index like `publish`. A NULL cell is an empty CSV cell and an empty HTML cell (never the text "None").
2. `doc_loop.py`: new loop tool `export` (in `LOOP_TOOL_NAMES` only when `DOC_EXPORT` is on AND an export closure is supplied): args `{"query": "<one read-only SELECT>", "title": "<short name>", "note": "<optional one line>"}`. Execution: the SAME validator, header resolution, timeout and `require_table_read` guard as the `sql` tool; row cap 2000 (more -> the tool result says "capped at 2000 of N rows" and exports the first 2000); `Outbox.publish_table`; the tool result text is: `Exported <R> rows x <C> columns as "<title>" (csv and html). Empty columns: <names of columns that are entirely NULL/blank, or "none">. First rows: <up to 3 rows, "col=value">` — every number in it comes from the data. The model's final answer may cite the row count and the empty columns because they are numbers/names from that tool result (reuse `_adopt_sql_result_quote` / the verified-numbers path the `sql` tool uses so such an answer is `verified`, not `unverified_answer`). Prompt line (only when the tool is present): "To hand the user a table or a filled-in sheet use `export` with the SELECT that produces every row and column; columns that are physical inputs nobody can know from the files stay NULL; never type a table into the answer; say how many rows you exported, which columns are empty and why, and that the page has the file."
3. `agent_server.py` (wiring only, same place as the `sql` closure): when `DOC_EXPORT` is on and the outbox is running (ticket 418), pass an export closure built from `doc_loop.make_export_tool(sheets_db_path, outbox)`; otherwise no `export` tool. The headline-plus-pointer line of 418 is what the user hears; the published item is the CSV/HTML table.
4. `scripts/ci_gate.py`: when `DOC_EXPORT` is in `--flags`, create an `Outbox` in `<out_dir>/outbox` (no server) and pass the export closure into `doc_loop.cascade`; add `export_files` (list of file names) to the per-row result (additive, only when the flag is on) so the judge can read the CSV.
5. Judge support: `scripts/qwen_rubric_judge.py` (small edit, additive): when a run row has `export_files` and the file exists under `<run_dir>/outbox/`, append the CSV text (first 60 lines) to the answer text the judge sees, labelled `ATTACHED FILE (csv):`.

## Files
- pipeline/src/voice_pipeline/outbox.py (edit: `publish_table` only)
- pipeline/src/voice_pipeline/doc_loop.py (edit: tool, prompt line, `make_export_tool`, trace fields)
- pipeline/src/voice_pipeline/agent_server.py (edit: closure wiring only)
- scripts/ci_gate.py (edit: flag plumbing, `export_files`)
- scripts/qwen_rubric_judge.py (edit: attached file text)
- pipeline/tests/test_doc_loop_export_419.py (new), pipeline/tests/test_outbox_418.py is NOT edited (add `publish_table` tests in the new file)
- docs/tickets/419-loop-export-tool.md (append Execution Log)

## Acceptance Criteria
1. `publish_table`: CSV has a BOM, header row, NULL -> empty cell, a cell `=1+1` is written as `'=1+1`, commas/quotes/newlines are quoted correctly (re-read with `csv.reader`), HTML table escapes `<script>`, the index lists the new item, nothing is written outside the outbox root.
2. `export` tool with a fake model: a SELECT over a small 6-row sheet table returns the exact result text format; all-NULL columns are named; > 2000 rows is capped and says so; a non-SELECT / multi-statement / unknown-column query returns the same errors as `sql` and writes NO file; the literal-only-SELECT guard still applies.
3. The loop: with the tool present, a fake model that calls `export` and then answers `"I exported 40 rows; counted quantity and notes are empty because they need a physical count."` ends `verified` (not `unverified_answer`) and the result carries the file names; a final answer quoting a row count different from the tool result is NOT verified.
4. Flag off, or flag on without an export closure: `LOOP_TOOL_NAMES`, `LOOP_SYSTEM`, `LOOP_SCHEMA` and traces byte-identical to today (tests).
5. Gate plumbing test: with `DOC_EXPORT=1` in flags the row result has `export_files`; without it the row result keys are unchanged.
6. Existing `doc_loop`, `sheet_sql`, `ci_gate`, `agent_server`, `outbox` tests untouched and green. Ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`). You run NO python/pytest/ruff; write code and tests, re-read against 1-6, STOP; the orchestrator runs the suites and sends FIX REQUESTs appended to this ticket.

## Non-Goals
No xlsx writer (CSV + HTML only), no editing of source files, no model-written file content (the file is always the SELECT result), no change to the `sql` tool's behaviour, no authentication, no commits.

## Execution Log

### 2026-12-05 — agy
- `pipeline/src/voice_pipeline/outbox.py`:
  - Added `Outbox.publish_table(title, columns, rows, note="") -> OutboxItem` writing `<ts>-<slug>.csv` (UTF-8 with BOM via stdlib `csv`, NULL cells empty, strings starting with `=`, `+`, `-`, `@` prefixed with `'`) and a self-contained escaped `.html` `<table>` twin with optional note, reusing `_safe_child` and shared index-refresh/trimming (`_refresh_index_locked`, `_ITEM_FILE_RE` extended to `csv`, `OutboxItem.csv_path`).
- `pipeline/src/voice_pipeline/doc_loop.py`:
  - Added `DOC_EXPORT_ENV = "DOC_EXPORT"`, `EXPORT_DEFAULT_MAX_ROWS = 2000`, `doc_export_enabled()`, prompt line `_EXPORT_TOOL_LINE`, and `make_export_tool(sheets_db, outbox, *, max_rows=2000, timeout_s=2.0)`.
  - Wired `export` tool into `loop_tool_names`, `loop_system`, `loop_schema`, `parse_loop_reply`, `loop_eligible`, `cascade`, and `_run_loop` ONLY when `DOC_EXPORT` is enabled AND an export closure is supplied (`export=None` or flag off keeps `LOOP_TOOL_NAMES`, `LOOP_SYSTEM`, `LOOP_SCHEMA`, and traces byte-identical).
  - Execution enforces `validate_readonly_sql`, `_require_table_read` (with local fallback), header resolution/timeout via `sheet_sql.run_readonly_sql` (or read-only SQLite fallback), 2000-row cap (`capped at 2000 of N rows`), `Outbox.publish_table`, exact result text format (`Exported <R> rows x <C> columns as "<title>" (csv and html...). Empty columns: ... First rows: ...`), `_adopt_sql_result_quote` verification, row-count mismatch rejection (`unverified_answer`), and additive `export_calls`/`export_files` trace fields.
- `pipeline/src/voice_pipeline/agent_server.py`:
  - Wired `_loop_export = doc_loop.make_export_tool(_sheets_path, self.outbox)` in `_ask_docs` alongside `_loop_sql` when `DOC_EXPORT` and `DOC_OUTBOX` are enabled and outbox is not disabled; passed `export=_loop_export` into `doc_loop.cascade` and emitted the 418 headline + `POINTER_LINE` (and `outbox_notice` event) without duplicate `Outbox.publish` when `export` published files.
- `scripts/ci_gate.py`:
  - Plumbed `DOC_EXPORT` in `run_questions_stage` and `_make_default_ask_fn`: creates `Outbox(out_dir / "outbox")` (no server), passes `doc_export=True`, `export=loop_export`, and `sheets_db=sheets_db_path` to `doc_loop.cascade`, and adds `export_files` to per-row results (`row_out` and `questions_run.jsonl` `rec`) only when `DOC_EXPORT` is on.
- `scripts/qwen_rubric_judge.py`:
  - Added `_attached_csv_text` to read up to 60 lines of existing `.csv` files listed in `row["export_files"]` under `<run_dir>/outbox/` and append them as `ATTACHED FILE (csv):` to the full answer passed to `judge()`.
- `pipeline/tests/test_doc_loop_export_419.py`:
  - Added offline tests covering AC 1–5 (`Outbox.publish_table`, `export` tool format/cap/error parity/literal guard, loop 40-row verified & mismatched-count rejection, flag-off / missing-closure byte-identity, `ci_gate` plumbing, `agent_server` wiring, `qwen_rubric_judge` attached CSV).
- Per AC 6, no `python`/`pytest`/`ruff` commands were executed by this agent; `from __future__ import annotations`, sorted imports, line length `<= 100` (`grep -n '.\{101\}'`), and `git status` / `git diff` were verified by static inspection.
