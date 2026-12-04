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
