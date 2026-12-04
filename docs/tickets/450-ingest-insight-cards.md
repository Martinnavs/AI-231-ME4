# Ticket 450: ingest-time insight cards (pre-computed analysis becomes searchable text)

Owner fact 2026-12-05: the test corpus is EXACTLY `me4.zip`, and the zip is parsed the day before. So the deterministic analyses we built (expiry windows, anomalies, conflicts, store comparison, curriculum graph) can be computed ONCE at ingest and stored as ordinary indexed text: any answerer (Qwen, Gemini, DeepSeek) then retrieves the facts instead of computing them inside a 15 s turn. Read `docs/TOMBSTONES.md`, `docs/tickets/414a-analyze-v2.md`, `414b-compare-join.md`, `414c-graph-analyze.md`, `414d-docx-tables-conflicts.md`, `pipeline/src/voice_pipeline/doc_analyze_v2.py` (`corpus_catalog`, `table_rollup`, `table_compare_join`, `graph_analyze`, `_extract_graph_from_passages`, `render`, `Fact`, `PrimitiveResult`), `pipeline/src/voice_pipeline/doc_packs.py` (`expiry_window_stock`, `anomaly_scan`, `conflict_scan_pack`), `pipeline/src/voice_pipeline/doc_conflict.py`, `src/voice_agent/rag/ingest.py` (where `_maybe_ingest_sheet_sql` and the OCR phase end; how chunks and `file_cards` are written), `src/voice_agent/rag/sheet_sql.py`.

## Design (flag `VOICE_AGENT_RAG_INSIGHTS`, default OFF; off = ingest output byte-identical)
1. New module `src/voice_agent/rag/insights.py` (the V2 code lives in `pipeline/src/voice_pipeline`; import it lazily with a try/except and a clear log line when the pipeline package is not importable, in which case insights are skipped): `build_insights(corpus_db, sheets_db, passages_by_file, report_date) -> list[InsightCard]` where `InsightCard(topic, title, text, files, numbers)`. All text comes from the existing primitives' FACTS through `render()`'s section text (the full sections, NOT the 45-word headline), never from a model. Cards, each only when its primitive finds something: 
   - `profile`: files, tables with row counts, the report date; 
   - `rollups`: per table with >= 5 rows (`table_rollup`);
   - `expiry`: per table with date+quantity(+cost) roles (`expiry_window_stock`), per store/file;
   - `anomalies`: `anomaly_scan` over all tables;
   - `conflicts`: all-entity scan (`conflict_scan_pack` / `doc_conflict.scan_all_conflicts_ranked`) naming both sources for each disagreement;
   - `compare`: for every pair of tables from different files that share a key (the primitive's own pair selection), `table_compare_join` (sizes, shared/exclusive counts, price gaps);
   - `graph`: when PDF passages contain a prerequisite table or diagram edges (`_extract_graph_from_passages`): longest chain, bottlenecks, load per term/group, org layers/spans.
2. Storage: ONE virtual document `insights/corpus-insights.md` indexed like a normal markdown file: a chunk per card with section `Corpus insight: <title>` and the card text prefixed by a line `Computed by the system from <files> as of <report date> (deterministic analysis, not written by a person).`; `file_cards` gets a card whose title is `Corpus insights (computed)`; chunk converter `insight`. It must be retrievable by FTS for questions such as "which items expire", "where do the files disagree", "critical path", "compare the two stores", "what looks suspicious". Also write the whole report to `<corpus_db>.insights.md` next to the db (plain markdown, sections in the same order) for the outbox/UI.
3. Hook: at the END of ingest (after the OCR phase and the sheets db build), behind the flag; failures are logged and never fail the ingest; a wall-clock cap `VOICE_AGENT_RAG_INSIGHTS_BUDGET_S` (default 60) and per-primitive try/except; incremental rebuild: the insight chunks are deleted and rebuilt (they derive from the other files).
4. Faithfulness: every number in a card must be a number from a Fact (reuse `verify`'s tracing where it fits; at minimum a test that each number in the card text occurs in the Fact numbers or the card's `numbers`). Cards state their policy limits in the text (e.g. "dates compared as written"). No card may name a file that is not in the corpus.
5. The retrieval side needs no change: the normal reader/loop retrieve the card chunks. Add the corpus-insights file name to `file_cards` so file routing can pick it; if the reader's file routing needs a hint, add ONE line to the routing code only if a test shows the cards are not found (report it in the Execution Log).

## Files
- src/voice_agent/rag/insights.py (new)
- src/voice_agent/rag/ingest.py (edit: one hook at the end of the ingest and the incremental rebuild path)
- tests/test_insights_450.py (new, root venv; openpyxl fixtures from THREE unrelated domains: store inventory, library loans, HR leave; each with an expiry/date column, a date-order anomaly and a cross-file conflict)
- docs/tickets/450-ingest-insight-cards.md (append Execution Log)

## Acceptance Criteria
1. Flag off: ingest output (chunk count, files, cards) identical to today (test comparing two ingests of a small folder).
2. Flag on, fixture corpora: the report and the virtual document contain the expected cards (expiry windows with units and value, anomalies, the planted conflict with BOTH sources and values, compare counts) and nothing else; every card number traces to a Fact; no card names a file not in the corpus.
3. Retrieval test: after ingest, an FTS/`DbIndex` search for "where do the files disagree" and "how much stock expires within 30 days" returns the corresponding card chunks in the top 3.
4. Budget/failure tests: a primitive that raises is skipped with a log line and the ingest still completes; the wall-clock cap stops further cards.
5. Real zip (orchestrator runs it, not you): `VOICE_AGENT_RAG_INSIGHTS=1 python -m voice_agent.rag.ingest <me4 folder> --out <db> --ocr` adds < 10 s and the report contains: 66 past-due expiry lines for the 7-Eleven workbook and 281 lines within 7 days for Mighty Mart, the San Juan Corner manager conflict with both sources, the curriculum chain of 8 courses and the top bottleneck, the store comparison counts.
6. Existing ingest/rag tests untouched and green; ruff-clean (line length 100, sorted imports, `from __future__ import annotations`). You run NO python/pytest/ruff; write code and tests, re-read against 1-6, STOP; the orchestrator runs the suites and sends FIX REQUESTs appended to this ticket.

## Non-Goals
No model calls; no change to question-time code (V2, loop, reader); no new dependency; no commits.

## Execution Log

### 2026-12-05 — Ticket 450 implementation (agy)
- **Created `src/voice_agent/rag/insights.py`:**
  - Flag & budget helpers: `insights_enabled()` (`VOICE_AGENT_RAG_INSIGHTS`, default OFF), `insights_budget_s()` (`VOICE_AGENT_RAG_INSIGHTS_BUDGET_S`, default `60.0`), `insights_report_path()` (`<corpus_db>.insights.md`).
  - Lazy `voice_pipeline` loader (`_load_v2_modules`): imports `doc_analyze_v2`, `doc_conflict`, and `doc_packs` lazily; adds `<repo>/pipeline/src` to `sys.path` when running in the root venv and temporarily stubs `voice_pipeline.ask_documents` / `voice_pipeline.doc_route` only when `pipecat` is absent (restoring `sys.modules` in `finally`), and logs a clear skip line if `voice_pipeline` itself is not importable.
  - `InsightCard(topic, title, text, files, numbers)` and `build_insights(corpus_db, sheets_db, passages_by_file, report_date) -> list[InsightCard]` producing verified deterministic cards (`profile`, `rollups`, `expiry`, `anomalies`, `conflicts`, `compare`, `graph`) from primitive `Fact`s via `render(..., question="")` sections + `verify()` faithfulness tracing, with per-primitive try/except isolation, wall-clock cap checks, policy disclosure (`dates compared as written`), and strict corpus-file / Fact-number filtering.
  - Storage (`apply_ingest_insights`, `format_insights_report`): writes plain markdown to `<corpus_db>.insights.md`, indexes one chunk per card into `insights/corpus-insights.md` (section `Corpus insight: <title>`, converter `insight`, prefixed with `Computed by the system from <files> as of <report_date> (deterministic analysis, not written by a person).`), inserts `file_cards` entry with title `Corpus insights (computed)`, and syncs FTS5.
- **Edited `src/voice_agent/rag/ingest.py`:**
  - Added `_maybe_ingest_insights` hook at the end of both the zip and folder ingest paths (after OCR and sheets DB build, before `retriever.close()`), gated behind `insights.insights_enabled()` with exception logging so ingest never fails.
  - Added incremental rebuild cleanup deleting prior `insights/corpus-insights.md` rows from `chunk_data` and `file_cards` before `ord` renumbering and FTS sync, plus `<out>.insights.md` cleanup in `_remove_db`.
  - No routing code edits needed (`insights/corpus-insights.md` is added to `file_cards` and indexed in FTS5).
- **Created `tests/test_insights_450.py`:**
  - Root-venv offline tests (`openpyxl` via `importorskip`) covering AC 1 (flag off unset vs `"0"` identical DB snapshot), AC 2 (three unrelated domains: store inventory, library loans, HR leave — each with expiry dates, date-order anomalies, cross-file conflicts, cross-file compare, plus prerequisite+org graph fixture, faithfulness checks, and incremental rebuild), AC 3 (`DbIndex.search` top-3 retrieval for `"where do the files disagree"` and `"how much stock expires within 30 days"`), AC 4 (raising primitive skipped with log, wall-clock budget cap stops further cards, unimportable `voice_pipeline` skipped cleanly), and zero-dataset-names lint guard.
- **Verification:** Per Acceptance Criterion 6, no `python`, `pytest`, or `ruff` commands were executed by this agent. Static checks verified line length `<= 100` (`grep -n '.\{101\}'` returned 0 hits on `insights.py`, `tests/test_insights_450.py`, and `ingest.py` diff), zero dataset-specific strings (`grep -inE` returned 0 hits), and `git status -s` shows only the ticket files modified/created. Ready for orchestrator test, lint, and real-zip verification.
