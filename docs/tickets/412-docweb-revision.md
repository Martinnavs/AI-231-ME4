# Ticket 412: doc+web revision (make 407b work end to end): format-tolerant quote guard, wider web intent, loop composition

Builds on 407b (`DOC_DOCWEB`, default OFF, merged). Read `docs/tickets/407b-docweb.md` (its Execution Log carries the real Gemini end-to-end findings) and `docs/research/HARD-QUESTIONS-DIAGNOSIS-2026-12-04.md`.

## Problem (measured, 2026-12-04, real Gemini on the me4zip corpus with a live web lookup)
The 407b plumbing works but a REAL doc+web answer is blocked by four things:
1. The step-0 multi-file reply is `status:"web"` with a local half + `web_question`, but the LOCAL half's quote fails `multifile_guard`'s verbatim check because an xlsx cell quote is not byte-verbatim (spreadsheet cells are rendered as markdown rows: numbers lose trailing zeros/thousand separators, `|` separators and padding differ, dates are ISO). The guard vetoes to `none` (and, correctly, web is not called). This false-abstention class also hits plain multi-file spreadsheet answers.
2. `intent_parser.parse_intent(q)["needs_web"]` is narrow: many natural doc+web phrasings are not flagged (compare with another institution, current/latest price, "today", "market", recommendation vs outside benchmarks).
3. A doc_plus_web row with essentially no local half (e.g. "what courses at other universities are analogous to AI 301") returns `none` instead of a web-only answer that says the files do not cover it.
4. `doc_loop.cascade` has no `web` parameter: when the loop engages it answers the local half and never attaches the web half.

## Design
A. Quote-guard normalization (flag `DOC_QUOTE_NORM`, default OFF; "0" byte-identical): in `multifile_guard` (and only there) compare quote and source after the same normalizer: casefold, strip markdown table pipes/padding, collapse whitespace, drop thousands separators and a trailing `.0`/`.00` in numbers, unify the minus and dash characters, normalize ISO dates and `YYYY-MM-DD HH:MM:SS` to the date part. A quote still must be a CONTIGUOUS match of the normalized source (no fuzzy/bag-of-words; a made-up quote must still fail). Report `quote_norm_used` in the trace.
B. Web intent (extend under `DOC_DOCWEB`): broaden `needs_web` cues in a general way (no file or store names): comparatives against an external named entity, `current|latest|today|this year|as of now|market|retail price|srp|benchmark|industry`, "analog/equivalent at <other>", "compare with <external>". Pure-local questions must stay False: a table of >= 12 pure-local questions and >= 12 doc+web questions in the tests.
C. Web-only fallback (flag `DOC_DOCWEB`): when `needs_web` is True and the local half is absent, call web with the user's question and speak `On the web, ...` preceded by one honest line that the files do not cover it ("Your files do not cover that. ..."); web failure -> an honest miss (`none`), never a guess. No web call when `needs_web` is False (decoy safety).
D. Loop composition (flag `DOC_DOCWEB`): add an optional `web` callable parameter to `doc_loop.cascade` and its caller in `doc_reader` so a loop-produced local answer for a `doc_plus_web` intent gets its web half attached exactly like the step-0 path (same provenance wording, same remaining-budget recompute, same hedge on failure).

## Files
- pipeline/src/voice_pipeline/doc_reader.py (edit: normalizer inside `multifile_guard` behind `DOC_QUOTE_NORM`; web-only fallback + loop web hand-off behind `DOC_DOCWEB`)
- pipeline/src/voice_pipeline/doc_loop.py (edit: `web` parameter on `cascade`, hand-off after the loop answer; flag-off byte-identical)
- pipeline/src/voice_pipeline/intent_parser.py (edit: wider `needs_web` cues behind `DOC_DOCWEB`)
- pipeline/tests/test_docweb_412.py (new)
- docs/tickets/412-docweb-revision.md (this file: append your Execution Log entry)

## Acceptance Criteria
1. Flags off (`DOC_QUOTE_NORM`, `DOC_DOCWEB` unset): every changed function returns exactly today's output (tests with the existing fixtures).
2. Normalizer tests (offline): a quote `| SE7-BESO-0001 | Alaska 500ml | 1,555.50 |` vs the source row `SE7-BESO-0001 | Alaska 500ml | 1555.5` PASSES; a quote with a changed digit, a dropped word, or words from different rows FAILS; `2026-12-04 00:00:00` vs `2026-12-04` passes; case/whitespace differences pass; the guard still rejects an invented quote.
3. `needs_web` tests per B (12 + 12 rows, general wording, no me4-specific names); pure-local stays False.
4. Web-only fallback test: no local half + `needs_web` -> spoken text starts with the honest "files do not cover it" line then `On the web, ...`; web None/raises -> `none`, no exception; `needs_web` False -> the fake web callable is never called (call counter).
5. Loop composition test: a fake `cascade` run for a `doc_plus_web` intent returns the local answer and the web half is attached with the same wording as step 0; web failure keeps the local half with the hedge.
6. You do NOT run any python, pytest or ruff. Write code and tests, re-read against 1-5, STOP. The orchestrator runs the suites and sends a FIX REQUEST. Ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`).

## Non-Goals
- No real network or paid calls (tests inject fakes); no new dependency; no change to the verbatim requirement itself beyond the normalizer; no tuning on `eval/me4zip_sealed*`; no image diagrams; no commits.

## Execution Log
- 2026-12-04 (agy): implemented ticket 412 across `pipeline/src/voice_pipeline/doc_reader.py` (`doc_quote_norm_enabled` + `_normalize_quote` inside `multifile_guard` with `quote_norm_used` trace reporting behind `DOC_QUOTE_NORM`; shared `_call_web_within_budget`/`_format_web_provenance`/`attach_web_half` + `_web_only_fallback` for absent local half behind `DOC_DOCWEB`), `pipeline/src/voice_pipeline/doc_loop.py` (`web=` parameter on `cascade`, `docweb` prompt/schema support in `loop_system`/`loop_schema`, post-loop `attach_web_half` hand-off behind `DOC_DOCWEB`, and `quote_norm_used` trace forwarding behind `DOC_QUOTE_NORM`), `pipeline/src/voice_pipeline/intent_parser.py` (wider general-English `needs_web` cues behind `DOC_DOCWEB` covering freshness/market/retail price/SRP/benchmark/industry, analog/equivalent at other institutions, and comparatives against external named entities/norms), and offline fake-callable tests in `pipeline/tests/test_docweb_412.py`. Per AC 6, `python`, `pytest`, and `ruff` were not executed; handoff written to `.scratch/handoff/412-agy-result.md`.
