# Ticket 414d: DOCX tables in the SQL lane + cross-file conflict check (DOC_CONFLICT)

Builds on 390b (`sheet_sql.py`, `<corpus>.sheets.db`), 414a-c (V2, flag `DOC_ANALYZE_V2`). Read `src/voice_agent/rag/sheet_sql.py` (`_grid_to_sheet_table`, `extract_workbook_tables`, `ingest_spreadsheet_file`, `SheetTable`), `ingest.py::_maybe_ingest_sheet_sql`, `pipeline/src/voice_pipeline/doc_loop.py` (sql tool wiring), `doc_reader.py` (`_try_doc_analyze_v2`), `doc_analyze_v2.py` (`grounded`, `_norm_name`, `Fact`, `PrimitiveResult`, `verify`).

## Problem (generic; real zip `~/me4-sources/me4.zip` is only the evidence)
1. Tables inside DOCX files (a 180-row branch directory with island group / city / manager / code columns) are only reachable as text windows, so counts over them ("how many branches are in <region>") are read wrong. Spreadsheets already go through typed SQL side tables; DOCX tables do not.
2. When two files give DIFFERENT values for the same entity and attribute (a directory says manager A, an inventory workbook says manager B for the same branch code), the agent silently picks one. The policy the owner wants: say that the files disagree and name both sources and values; never pick silently.

## Part A: DOCX tables into `sheets.db` (flag: existing `VOICE_AGENT_RAG_SHEET_SQL`, no new flag)
- `sheet_sql.py`: new `_extract_docx_tables(file_path, rel_key, *, existing_tables, normalize_dates)` using ONLY the stdlib (`zipfile` + `xml.etree.ElementTree` on `word/document.xml`; python-docx is NOT installed): every top-level `w:tbl` -> grid of cell texts (join the `w:t` runs of a cell; paragraphs in a cell joined by a space; `w:gridSpan` repeats the text across spanned columns; vertical merges (`w:vMerge`) inherit the cell above), then reuse `_grid_to_sheet_table` (same header detection, typing, cards, `MIN_TABLE_DATA_ROWS`). Sheet name for the card: `table_<n>` (1-based among kept tables) plus the nearest preceding non-empty paragraph text as a hint appended to the card text (`Table title hint: ...`, <= 80 chars). Tables with fewer than 5 data rows are skipped (the summary tables stay text-only). Read the document bounded (use the existing bounded zip reader pattern from `docindex._read_docx_member` / `zipguard` if importable without cycles, otherwise cap `word/document.xml` at 50 MB and return `[]` over it). Any parse error -> `[]`.
- `extract_workbook_tables` dispatches `.docx` to it; add `.docx` to a NEW constant `SQL_TABLE_EXTENSIONS = SPREADSHEET_EXTENSIONS | {".docx"}` used by `ingest_spreadsheet_file` and `ingest.py::_maybe_ingest_sheet_sql` (keep `SPREADSHEET_EXTENSIONS` unchanged for other users; grep for every use and keep behaviour for xlsx/csv byte-identical). `has_file_tables`/`remove_file_tables` already key on `rel_key`.
- The loop `sql` tool needs no change (it reads `sheet_cards`); verify by test that a DOCX table appears in `load_sheet_cards`.

## Part B: conflict check (flag `DOC_CONFLICT`, default OFF; "0"/unset byte-identical)
`pipeline/src/voice_pipeline/doc_conflict.py` (new, pure functions over `sheets.db` read-only):
1. `find_conflicts(sheets_db, question) -> list[Conflict]`. Algorithm, deterministic, no model:
   a. Load table catalogs (`sheet_cards`, `sheet_columns`). Entity resolution: find rows whose value in ANY text/code column matches a phrase of the question (use `doc_analyze_v2._norm_name` on both sides; a match needs the whole cell value to be contained in the question after normalisation, cell value >= 6 characters or code-like `^[A-Za-z]{2,5}-?\d{2,}$`; generic words never match).
   b. Key linking: two rows (different tables from DIFFERENT files) describe the same entity when they share a value in a column pair whose sanitised names equal or whose header stems overlap AND the value is code-like (contains a digit, length >= 4) and appears in both rows; or whose normalised name cells are equal. Also link when the question-matched value appears in both files' rows.
   c. Attribute: for each linked row pair, compare columns across the two tables whose header stems overlap (`manager` vs `branch_manager`, `contact` vs `contact_number`) and whose normalised values differ and both non-empty. Only attributes whose header stems overlap the QUESTION's content words (stem match: `manages`/`manager`/`managed` -> `manag`; `phone`/`contact`) are returned; unrelated differing columns are ignored.
   d. `Conflict(entity, attribute, values: tuple[(file, table, value), ...])`, sorted deterministically; cap 3.
2. `conflict_sentence(conflicts) -> str`: one speakable sentence per conflict, <= 45 words total: `Your files disagree on <attribute> for <entity>: <file A stem> says <A>, <file B stem> says <B>.` File stems spoken without extension/underscores (`7-11 Branch Directory`). No number is invented; values are copied from cells.
3. Wiring in `doc_reader.py` (smallest possible edit, flag-gated): after the normal lane produced its result and BEFORE return, if `DOC_CONFLICT` is on and a sheets db is available, call `find_conflicts`; if there is at least one conflict, replace the spoken answer with `conflict_sentence` and set a new `DocResult.conflict_notes: tuple[str, ...]` (default `()`; `ask_documents.py` edit: add the field, default empty so everything else is byte-identical). When there is no conflict the result is untouched. The check runs only for single-entity lookup questions (the question matched an entity in step 1a); counts/aggregates/comparisons never trigger it. Add the field to the `ci_gate.py` per-row dict ONLY if `DocResult` is already plumbed there (grep `analysis_verified`, copy that pattern; additive).
4. `intent`: `DOC_CONFLICT` read through a small `conflict_enabled()` helper in `doc_conflict.py` (env `DOC_CONFLICT`, truthy `1/true/on/yes`).

## Files
- src/voice_agent/rag/sheet_sql.py, src/voice_agent/rag/ingest.py (edit)
- pipeline/src/voice_pipeline/doc_conflict.py (new), doc_reader.py (edit, minimal), ask_documents.py (field), scripts/ci_gate.py (additive field only if the pattern exists)
- tests/test_sheet_sql_docx_414d.py (root venv tests, build a .docx with `zipfile` in tmp_path), pipeline/tests/test_doc_conflict_414d.py (build a sheets.db with `sheet_sql.ingest_spreadsheet_file` from small openpyxl workbooks and a small hand-built .docx)
- docs/tickets/414d-docx-tables-conflicts.md (append Execution Log)

## Acceptance Criteria
1. A .docx with two tables (one 3-row summary, one 12-row table with header) yields exactly one SQL table with typed columns; merged header cells and gridSpan do not shift columns; `load_sheet_cards` lists it; a COUNT(*) over it equals the data rows; xlsx behaviour byte-identical (existing tests untouched and green).
2. Corrupt/empty/huge docx -> no exception, no tables.
3. Conflict found for the same code in a docx table and an xlsx table with different manager values when the question asks who manages that branch (phrased by name OR by code); NO conflict when values equal after normalisation (case/space/punctuation), when the differing column is unrelated to the question, when the question is an aggregate or has no matched entity, or when only one file holds the entity.
4. Sentence names BOTH file stems and BOTH values verbatim, <= 45 words; with 3 conflicts still <= 45 words.
5. Flag off -> `doc_reader` output byte-identical (test with a fake sheets db containing a conflict: result unchanged); flag on without sheets db -> unchanged, no exception.
6. `verify`/faithfulness paths untouched; the 414a/b/c suites still pass.
7. Ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`). You run NO python/pytest/ruff (no shell tests); write code and tests, re-read against 1-6, STOP; the orchestrator runs the suites and sends FIX REQUESTs appended to this ticket.

## Non-Goals
No LLM calls; no change to V2 routing or renderers; no web conflicts; no cycle/anomaly scan (a later ticket); no OCR; no commits; no new dependencies.

## Execution Log
