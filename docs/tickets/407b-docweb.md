# Ticket 407b: unblock `doc_plus_web` (local + web halves, provenance-separated)

## Problem (verified 2026-12-04)
A question that needs BOTH the documents and the web is architecturally dead today:
- `pipeline/src/voice_pipeline/doc_reader.py` treats a `status == "web"` reply as an honest miss whenever
  `multifile=True` (the `finalize_multifile_answer` path), discarding the local half.
- `pipeline/src/voice_pipeline/doc_loop.py` excludes `doc_plus_web` from `LOOP_ELIGIBLE_KINDS`, so it never
  enters the bounded loop.
- `scripts/ci_gate.py` (~line 2825) calls `read_documents(...)` with NO `web=` argument, so the gate can
  never exercise a web row.
Effect: the two sealed web rows (sh-002, sh-004) cannot run in any lane. This ticket makes the WEB HALF
possible and TESTABLE OFFLINE with a fake callable. Wiring a real hosted web provider is out of scope
(no network/paid calls here) — leave a clean injection seam.

## Files
- pipeline/src/voice_pipeline/doc_reader.py (preserve the local half; call the web half within the true remaining budget; provenance-separated spoken)
- pipeline/src/voice_pipeline/doc_loop.py (allow `doc_plus_web` to enter the loop when a local half exists)
- scripts/ci_gate.py (thread an optional `web=` callable into `read_documents`; default None = today)
- tests/test_docweb_408.py (new)
- docs/tickets/407b-docweb.md (this file: append an Execution Log entry)

## Acceptance Criteria
1. Everything new is behind flag `DOC_DOCWEB` (env, default OFF = byte-identical to today). With the flag
   OFF, `read_documents` and `doc_loop` produce EXACTLY today's output for every path.
2. With the flag ON: when the parsed intent says web is needed (`intent_parser.parse_intent(q)["needs_web"]`)
   AND a local half exists, the reader MUST keep the local answer and ALSO attempt the web half using the
   web callable, inside the TRUE remaining budget — recompute
   `remaining = budget_s - (time.monotonic() - started)` immediately before the web call (the 405 fix; do
   not reuse a stale value); if `remaining < 1.5` skip web and keep the local half with an honest hedge.
3. Spoken form separates provenance: local facts first ("From your files, ...") and any web facts after
   ("On the web, ..."). A web result that is empty/None/raises never removes the local answer. A web fact
   that cannot be confirmed is hedged, never asserted as document fact.
4. A pure-local multi-file question (`needs_web` False) must NOT call web at all (guard on the intent, not
   on `web` being present). Keep the existing `multifile_guard` verbatim-quote requirement for the local
   half unchanged.
5. `doc_loop`: with the flag ON, allow kind `doc_plus_web` into `LOOP_ELIGIBLE_KINDS` ONLY when a local half
   is present; with the flag OFF it stays excluded. Do not change other kinds.
6. `scripts/ci_gate.py`: add an optional parameter/env so a `web` callable can be passed to
   `read_documents(...)`; default remains `None` (today's behaviour). Do NOT perform real network calls;
   the callable is injected (tests pass a fake).
7. Tests (`tests/test_docweb_408.py`, offline, a FAKE web callable): (a) needs_web True + local half + web
   returns text -> one spoken answer containing both "From your files" and "On the web"; (b) web returns
   None or raises -> local half kept + hedge, no exception; (c) needs_web False -> the fake web callable is
   NEVER called (assert a call counter); (d) flag OFF -> `read_documents` output identical to the ON-run
   minus web (or assert the web callable is not called). Follow an existing doc_reader test for the fake
   context/request shape (e.g. `pipeline/tests/test_doc_reader_retry.py`).
8. You do NOT run `python`, `pytest` or `ruff` (a denied command ends the run). Write the code and tests,
   re-read against 1-7, then STOP. The orchestrator runs the tests and sends failures back as a FIX REQUEST.
   Ruff-clean by construction: line length <= 100, sorted imports, no unused imports/vars,
   `from __future__ import annotations` in the new test file.

## Non-Goals
- NO real network / paid calls and NO live provider wiring (leave the injection seam). No image diagrams.
  No changes to any other `scoring.type` or to the rubric scorer. No edits outside the Files list. No new
  dependency. No tuning on `eval/me4zip_sealed*`. No commits/pushes.

## Execution Log
- 2026-12-04 (orchestrator): ticket written; dispatching to agy hydrogen.
- 2026-12-04 (orchestrator, verification): agy DONE; 12/12 offline tests pass; gate suites 64 pass / 13 skip. A live demo through `read_documents` (fake web) shows the intended output: "From your files, ... <local> ... On the web, <web>." (fact), local half + honest hedge (web None/raises), no provenance and no web call when the flag is off. REAL end-to-end on Gemini + live `web_answer` (me4zip corpus, synthetic doc+web questions): the 407b path IS reached — Gemini's step-0 multi-file reply came back `status:"web"` with a local half + `web_question` — but the LOCAL half's quote failed the `multifile_guard` verbatim check (an xlsx cell quote that is not byte-verbatim), so the guard vetoed to `none` and (correctly, decoy-safe) web was NOT called. Two further findings: (a) needs_web detection is narrow — many natural doc+web phrasings are not flagged, and hrd-002 (a real doc_plus_web row) returns `none` because it has essentially no local half; (b) the bounded LOOP cascade (`doc_loop.cascade`) has no `web` parameter, so when the loop engages it answers the local half and never attaches the web half — a composition gap to close in ticket 407-C. Net: the 407b plumbing works; on this corpus a REAL doc+web answer is gated by the verbatim-quote guard (retrieval/serialization) and by loop/web non-composition, not by the 407b code.
- 2026-12-04 (agy): implemented `DOC_DOCWEB` (default OFF) in `pipeline/src/voice_pipeline/doc_reader.py` (intent-gated local+web keeping local half, `multifile_guard` preserved, recomputed `remaining >= 1.5` before web call, `"From your files, ..."` / `"On the web, ..."` provenance separation with honest hedge on missing/failed/hedged web), `pipeline/src/voice_pipeline/doc_loop.py` (`doc_plus_web` eligible only when `DOC_DOCWEB` is ON and a local half is present), `scripts/ci_gate.py` (optional `web=None` threaded into `read_documents`), and offline fake-callable tests in `tests/test_docweb_408.py`. Per AC 8, `python`/`pytest`/`ruff` were not executed; handoff written to `.scratch/handoff/408-agy-result.md`.
