# Ticket 407c: bounded open-ended analysis mode (`DOC_ANALYZE`)

## Problem
Open-ended asks (the sealed hard rows and `hrd-001`, e.g. "compare the two stores and tell me what to
reorder first", "which courses can I least afford to fail", "first week day by day") fail because the lane
produces ONE quotable fact, while the ask needs several derived facts synthesized. The SQL lane (390b) and
diagram edges (391/409) can produce the pieces, but nothing DECOMPOSES an open-ended ask into a bounded
query set and synthesizes the result. Diagnosis: `docs/research/HARD-QUESTIONS-DIAGNOSIS-2026-12-04.md`.
This ticket adds the analysis mode as a NEW module + a thin hook, behind a flag (default OFF).

## Files
- pipeline/src/voice_pipeline/doc_analyze.py (NEW: the bounded analysis orchestration)
- pipeline/src/voice_pipeline/doc_reader.py (THIN hook: when the flag is on and the ask is open-ended, call doc_analyze; a few lines, do not restructure the reader)
- scripts/ci_gate.py (allow `--flags DOC_ANALYZE=1` to reach the mode; no other change)
- tests/test_doc_analyze_407c.py (NEW, offline)
- docs/tickets/407c-analysis-mode.md (this file: append an Execution Log entry)

Do NOT edit `doc_loop.py`, `intent_parser.py` or `sheet_sql.py` (other in-flight work owns them). If you
need a small intent/cue helper, put it in `doc_analyze.py`.

## Acceptance Criteria
1. `doc_analyze.py` exposes `analyze(question, *, sheets_db, file_cards, file_context, diagram_edges,
   now) -> AnalyzeResult` where `AnalyzeResult` has: `headline` (str, <= 45 words, every number/entity in it
   must come from a computed step — never invented), `sections` (list of `{"title", "lines": [...]}`),
   `citations` (list of `{"file", "quote"}`), and `caveats` (list of short strings). It must be importable
   without side effects and must not touch the network.
2. Open-ended detection is a DETERMINISTIC cue in `doc_analyze.py` (not the intent parser): true for
   multi-part asks (>= 2 question clauses / "and" joining two different asks), comparison/plan asks
   ("compare", "which ... should", "day by day", "step by step", "rank", "assess", "recommend"), and
   aggregate-over-a-set asks. Keep it conservative and documented.
3. BOUNDED plan: at most 6 deterministic steps total, each either (a) one SQL query against the read-only
   side DB `sheets_db` (reuse `voice_agent.rag.sheet_sql.run_readonly_sql`; aggregates only — COUNT/SUM/
   MIN/MAX/GROUP BY — never row dumps; scope to the named store/table when the question names one, else run
   BOTH store tables and label each result), or (b) a lookup over `diagram_edges` (the "A -> B" lines), or
   (c) a cross-file join by a shared entity key. Each step's raw result is kept for the citations.
4. Voice contract: `headline` is a grounded, <= 45-word spoken summary of the top finding(s); the full
   `sections` breakdown is carried on the result for the caller's notices queue (do NOT speak it). A step
   that fails/returns nothing is recorded in `caveats`; the headline degrades to the best grounded partial
   with an explicit caveat. Never fabricate a value that step 3 did not compute.
5. `doc_reader.py` hook: `DOC_ANALYZE` (env, default OFF) gates everything; flag OFF is byte-identical to
   today (the reader path is unchanged). Flag ON + open-ended cue -> call `analyze(...)` and return a
   `DocResult` whose spoken is the headline and whose status is `accepted` (or `none` if nothing computed),
   carrying the sections for the notices queue (add one additive field if needed; keep the DocResult shape
   backward-compatible).
6. `scripts/ci_gate.py`: the mode is reachable when `DOC_ANALYZE=1` is in `--flags` (the reader reads the
   same env the flag map sets). No other gate change.
7. Tests (`tests/test_doc_analyze_407c.py`, offline): the deterministic cue fires on open-ended asks and not
   on single-fact ones; `analyze` over a small fake side DB (build one with `sheet_sql` from a tiny grid)
   returns a headline whose numbers match the computed aggregates; a failing step lands in `caveats` and the
   headline stays grounded; flag OFF leaves the reader output unchanged. Follow the fake context/request
   shape in `tests/test_docweb_408.py` and the side-DB setup in `tests/test_sheet_sql_390b.py`.
8. You do NOT run `python`, `pytest` or `ruff` (a denied command ends the run). Write the code and tests,
   re-read against 1-7, then STOP. The orchestrator runs the tests and sends failures back as a FIX REQUEST.
   Ruff-clean by construction (line length <= 100, sorted imports, no unused imports/vars,
   `from __future__ import annotations` in the new file).

## Non-Goals
- No real network / web (doc+web is ticket 407b). No image diagrams. No LLM-judge. Do NOT edit
  `doc_loop.py` / `intent_parser.py` / `sheet_sql.py`. No new dependency. No tuning on `eval/me4zip_sealed*`.
  No commits/pushes.

## Execution Log
- 2026-12-04 (orchestrator): ticket written; dispatching to agy hydrogen. Depends on the merged SQL lane (390b).
- 2026-12-04 (agy): implemented `doc_analyze.py`, the `DOC_ANALYZE` reader hook, the ci_gate flag wiring, and offline tests. Orchestrator ran the suite: 5 passed, 1 failed -> see FIX REQUEST 1 below.

## FIX REQUEST 1 (orchestrator, 2026-12-04)
`tests/test_doc_analyze_407c.py::test_ci_gate_doc_analyze_flag_reachable` FAILS:
```
    row = stage["rows"][0]
    assert row["status"] == "accepted"   # passes
>   assert row["calls"] == 0
E   KeyError: 'calls'
```
The stage row has `status` but NO `calls` key. `_make_default_ask_fn.ask_fn` DOES return `"calls": getattr(res, "calls", 0)` (~ci_gate line 3051), so the key is dropped between the ask_fn output and `run_questions_stage`'s `stage["rows"]` — or the DOC_ANALYZE path takes a branch that does not carry it. Find where `stage["rows"]` is assembled and make the DOC_ANALYZE row carry `calls` (0 for the analysis path), so the test's intent — the mode produced an answer WITHOUT any model call — is actually asserted. Do not weaken the test to dodge the key; if the correct shape genuinely has no `calls`, assert the no-model-call property another way (e.g. the transport was never called) and say so. Re-run only `tests/test_doc_analyze_407c.py` mentally against the fix; the orchestrator re-runs pytest. Same Files list, same rules (no python/pytest/ruff, no commit).
- 2026-12-04 (agy): implemented bounded open-ended analysis mode (`pipeline/src/voice_pipeline/doc_analyze.py`), thin `DOC_ANALYZE` hook in `pipeline/src/voice_pipeline/doc_reader.py`, `--flags DOC_ANALYZE=1` wiring in `scripts/ci_gate.py`, and offline tests in `tests/test_doc_analyze_407c.py`. Per AC 8, `python`/`pytest`/`ruff` were not executed by agy; awaiting orchestrator test/lint run.
- 2026-12-04 (agy, fix request 1): carried `"calls": int(res.get("calls") or 0)` onto each `rec` assembled in `scripts/ci_gate.py::run_questions_stage` (`stage["rows"]`), which previously dropped the `"calls"` key returned by `_make_default_ask_fn.ask_fn`. Under `DOC_ANALYZE=1`, `row["calls"] == 0` is now preserved alongside `_FailIfCalledTransport` in `tests/test_doc_analyze_407c.py::test_ci_gate_doc_analyze_flag_reachable`. Per AC 8, `python`/`pytest`/`ruff` were not executed by agy; awaiting orchestrator re-run.
