# Ticket 390b: SQL-first spreadsheet lane (typed side tables + `sql` loop tool + SQL subagent)

Depends on 390a (formula values at ingest): land 390a first, then build this against its real output
(producer/consumer: the side tables are filled from the 390a-computed workbook).

## Problem (real test zip `~/me4-sources/me4.zip`, 2026-12-04)
Big spreadsheets cannot be answered from text windows: aggregates ("how many SKUs are out of stock",
"total stock value", mz-002 truth 40 where Gemini said 11), cross-file comparisons (1,116 product
names shared by Mighty Mart and 7-Eleven; MM cheaper on 581). 8/8 spreadsheet probe rows abstained
before the page-less window fix; the remaining misses are aggregates and formula KPIs.

## Design (owner decisions 2026-12-04)
1. INGEST thin: a spreadsheet still gets its file card + a few sample rows in the text index, but the
   DATA goes to typed SQLite tables in a side DB (`<corpus_db>.sheets.db`, read-only at answer time).
2. Per sheet that looks like a table (header row + >= 5 data rows): table `t_<file_stem>__<sheet>`
   (sanitised snake_case, collision-safe), columns sanitised snake_case with the ORIGINAL header kept
   in a `sheet_columns(table, column, original_header, sqltype, sample_values json)` catalog; type
   inferred per column (INTEGER/REAL/TEXT/DATE-as-ISO text) from the 390a-computed values.
3. A schema card per table (`sheet_cards`): table name, file, sheet, row count, each column with
   original header, type and up to 5 distinct sample values, plus distinct values for low-cardinality
   text columns (<= 12). This card is what the model sees; it never sees raw rows.
4. LOOP TOOL `sql` (`LOOP_TOOL_NAMES` gains `"sql"`; schema arg spelled out as `query`): a single
   read-only SELECT (reject anything else: no `;` chains, no PRAGMA/ATTACH/DDL/DML; open the DB with
   `mode=ro` and `PRAGMA query_only=1`; 2 s statement timeout via progress handler; <= 50 rows
   returned, always with `row_count` of the full result). Result text states: the SQL run, rows
   returned, and for filters the matched value list when <= 10 names. SQL error -> ONE repair turn
   with the error text. The tool result WINS over the model's own arithmetic (loop prompt line).
5. WHO WRITES THE SQL (owner decision 2026-12-04 after neon's latency critique): by DEFAULT the loop model itself writes the SELECT (one `sql` tool call with `query`), local and free, inside the 15 s turn. OPTIONAL authoring subagent, flag `DOC_SQL_AUTHOR=openrouter` (default OFF): the loop model gives `sql{question, tables}`; code builds a prompt of ONLY the schema cards + the question (no row data), calls `DOC_SQL_OPENROUTER_MODEL` through the existing provider-failover OpenRouter client with a 5 s timeout, validates (4), runs it; ANY failure falls back to the loop model writing the SQL. It may only be turned on after a measured latency + accuracy win on the spreadsheet rows. Never print keys.
6. Flag `DOC_SHEET_SQL` (default OFF until the gate passes; "0" byte-identical to today).

## Files
- src/voice_agent/rag/sheet_sql.py (new: build tables/cards from a workbook + 390a overlay, sanitise names, type inference, `run_readonly_sql`, validator)
- src/voice_agent/rag/ingest.py (edit: ONE hook after a spreadsheet is converted, behind `VOICE_AGENT_RAG_SHEET_SQL`)
- pipeline/src/voice_pipeline/doc_loop.py (edit: add `sql` tool + prompt lines + trace, flag `DOC_SHEET_SQL`)
- pipeline/src/voice_pipeline/sql_author.py (new, optional OpenRouter author: prompt from schema cards, call, return SQL; default OFF)
- pipeline/src/voice_pipeline/agent_server.py (edit ONLY the place where the loop's tool closures (search_files/read_segments) are built, so the `sql` closure reaches the PRODUCTION path exactly like the CI gate's; read how production wires the loop first and report any difference in the Execution Log)
- tests/test_sheet_sql_390b.py, pipeline/tests/test_doc_loop_sql_390b.py (new)
- docs/tickets/390b-sheet-sql.md (this file: append your Execution Log entry)

## Acceptance Criteria
1. Real-file (orchestrator runs): from the me4 zip, `SELECT COUNT(*) FROM <7e inventory> WHERE item_status='Out of Stock'` returns 1; MM SKU count 1,395 and 7E 1,555; shared names 1,116; stock value MM 3,681,388.25 / 7E 2,727,742.23; MM cheaper on 581 shared names; units sold 127,130 / 74,513.
2. Validator rejects: multiple statements, non-SELECT/WITH, PRAGMA, ATTACH, writes, comments hiding a second statement; accepts WITH/JOIN/GROUP BY/subqueries. Read-only connection proved by a test that a write raises.
3. Column sanitiser: `Stock Value (PHP)` -> `stock_value_php`, duplicate headers get `_2`, empty header -> `col_<n>`, SQL keywords quoted; catalog keeps the original header.
4. Loop: a question with an aggregate over a sheet calls `sql`, the answer uses the tool result; row_count and matched names are in the tool text; abstain only when a filter value does not exist in the catalog's distinct values (say so, do not guess).
5. Authoring subagent (flag `DOC_SQL_AUTHOR`, default OFF): prompt contains ONLY schema cards + question (assert no row data), one SELECT back; on timeout/invalid SQL the loop falls back to the loop model; OpenRouter key never logged. With the flag off the default path (loop model writes the SQL) is the one tested end to end.
6. Flag off (`DOC_SHEET_SQL` unset): loop prompts, tool list and ingest output byte-identical to today (test).
7. Offline tests with small workbooks built via openpyxl in `tmp_path` and a fake model callable; ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`).
8. You do NOT run any test, lint or python command. Write code and tests, re-read against 1-7, STOP; the orchestrator runs pytest/ruff and sends a FIX REQUEST.

## Non-Goals
- No change to the answer prompt or lanes beyond the `sql` tool; no writes to the main corpus DB; no new dependency (sqlite3 stdlib); no pivot/array formulas; no routing/cards v2.
- No clarification questions; no security hardening beyond read-only + validator (Pi only talks to the laptop).
- No commits.

## Execution Log

### 2026-12-04 (agy)
- Created `src/voice_agent/rag/sheet_sql.py`:
  - Side DB `<corpus_db>.sheets.db` (`sheets_db_path`) with `sheet_cards` and `sheet_columns("table", "column", original_header, sqltype, sample_values, distinct_values)`; never writes to the main corpus DB.
  - Extracts tables (`header row + >= 5 data rows`) from `.xlsx`/`.xlsm` (merging 390a `xlsx_formulas.evaluate_workbook` overlay when uncached formulas exist), `.csv`/`.tsv`, and `.xls`.
  - Collision-safe table names `t_<file_stem>__<sheet>` (`make_table_name`), snake_case column sanitiser (`Stock Value (PHP)` -> `stock_value_php`, duplicate headers -> `_2`/`_3`, empty headers -> `col_<n>`), SQLite keyword quoting (`quote_identifier`), and column type inference (`INTEGER`/`REAL`/`DATE`-as-ISO-`TEXT`/`TEXT`, treating `"N/A"`/`"-"`/`#N/A` sentinels as `NULL` in numeric/date columns so comparisons and aggregates remain numeric).
  - SQL lexer validator (`validate_readonly_sql`) rejecting multiple statements, non-`SELECT`/`WITH`, `PRAGMA`, `ATTACH`, writes/DDL/DML, and comments hiding a second statement while allowing `WITH`/`JOIN`/`GROUP BY`/subqueries and keywords inside string literals or double-quoted identifiers.
  - `run_readonly_sql` opens `mode=ro` with `PRAGMA query_only = ON`, enforces a 2 s progress-handler timeout, caps returned rows at 50 while counting full `row_count`, and formats `matched_names` when `1 <= row_count <= 10`.
- Edited `src/voice_agent/rag/ingest.py`:
  - Added `_maybe_ingest_sheet_sql` behind `VOICE_AGENT_RAG_SHEET_SQL` (default ON; `"0"`/`"false"`/`"off"`/`"no"` disables) after `load_file` in both zip ingest (before staged workbook cleanup) and folder ingest (plus incremental rebuild/delete cleanup), leaving `files`/`chunk_data`/`file_cards`/`fts` untouched.
- Created `pipeline/src/voice_pipeline/sql_author.py`:
  - Optional OpenRouter SQL author behind `DOC_SQL_AUTHOR=openrouter` (default OFF), building a prompt of ONLY schema cards + question (zero raw row data), calling `DOC_SQL_OPENROUTER_MODEL` via `provider_failover` with a 5 s timeout, validating one read-only `SELECT`/`WITH`, and never logging or exposing the API key.
- Edited `pipeline/src/voice_pipeline/doc_loop.py`:
  - Gated behind `DOC_SHEET_SQL` (default OFF; when unset, `LOOP_TOOL_NAMES`, `LOOP_SYSTEM`, `LOOP_SCHEMA`, `_loop_content`, `loop_eligible`, and `trace` keys remain byte-identical to today).
  - When `DOC_SHEET_SQL` is ON: adds `"sql"` to `loop_tool_names()`, prompt instructions ("tool result WINS over your own arithmetic", abstain when a filter value is missing from distinct values, cite source file + verbatim tool line), schema card injection into the loop transcript, ONE repair turn on SQL error, `sql_author` execution with fallback to the loop model on timeout/invalid SQL, grounding of SQL result text in `files_text[rel_key]`, and additive `sql_calls`/`sql_queries` trace fields.
  - `make_index_tools` keeps its 2-tuple signature while attaching `_sheets_db` when `<corpus_db>.sheets.db` exists so `ci_gate.py`/`bench_baselines.py` also pick it up automatically without modifying those files.
- Edited `pipeline/src/voice_pipeline/agent_server.py`:
  - Only in the `_ask_docs` loop wiring block (`_loop_search`/`_loop_read` -> `doc_loop.cascade`): builds `_loop_sql, _sheet_cards = doc_loop.make_sql_tool(<docs_db>.sheets.db)` when `DOC_SHEET_SQL` is enabled and `self.docs_db` has a `.sheets.db` sibling, and passes `sql=_loop_sql, sheet_cards=_sheet_cards` to `doc_loop.cascade`.
  - Production vs CI-gate wiring difference observed: `scripts/ci_gate.py` holds an in-process `DbIndex` + `db_path` directly (`doc_loop.make_index_tools(index, file_names)` + explicit `bridge_hop=doc_bridge` and captures `loop_trace`), whereas production (`AgentServer._ask_docs`) accesses retrieval via MCP (`self.call_tool("search_docs")` / `self.call_tool("doc_context")`) and only holds `self.docs_db` on the server (used read-only by `self.file_card` and now `make_sql_tool`); when running `--docs-dir` without `--docs-db` (`self.docs_db is None`), no `.sheets.db` path is passed to `AgentServer`.
- Created `tests/test_sheet_sql_390b.py` and `pipeline/tests/test_doc_loop_sql_390b.py` (offline tests using `openpyxl` in `tmp_path` and fake model/OpenRouter callables).
- Per Criterion 8, no `python`/`pytest`/`ruff` commands were executed in this run; awaiting orchestrator gate run.
