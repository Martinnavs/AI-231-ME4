# Ticket sf0: open item 0 — the insight-card answer is used but the check rejects it

Context: read `docs/SOFT-FREEZE-2026-12-05.md` §"Open item 0" and `docs/HANDOFF-AGENT-PROMPT-2026-12-04-PM.md`.
This branch (`exp/sf0`, off `exp/softfreeze`) carries the insight-card ingest (`VOICE_AGENT_RAG_INSIGHTS=1`
writes a computed, TRUSTED file `insights/corpus-insights.md` into the corpus) and the ellipsis quote fix.

## Problem (measured)
With the insight cards in the corpus, the hard rows sh-001/003/005/006 still abstain (`stop_reason:
unverified_answer`) even after the ellipsis fix (`out/ins2`). The step-0 reply is EXCELLENT — it names the
San Juan Corner conflict with both sources and the exact figures, quoting `insights/corpus-insights.md` —
then a check REJECTS it and the loop ends `unverified_answer`. The rejecting check is not identified.
Orchestrator finding to build on: `doc_quote_norm_enabled()` (and `multifile_guard`) read `DOC_QUOTE_NORM`
from `os.environ` ONLY, while `scripts/ci_gate.py` never exports `DOC_*` flags to the environment — it reads
them via `_flag_on(flags, ...)` and passes them as explicit kwargs (that is why `runsf.sh` had to `export
DOC_TRUSTED_SOURCES=1` by hand). So in the gate `DOC_QUOTE_NORM` is invisible and the tolerant quote check
never runs (`quote_norm_used: false` in the trace). Confirm or refute this as the cause.

## Files
- pipeline/src/voice_pipeline/doc_reader.py (the step-0 guard: multifile_guard / the single-file quote check / number grounding / quote_length)
- pipeline/src/voice_pipeline/doc_loop.py (only if the loop re-checks the step-0 answer)
- scripts/ci_gate.py (flag -> env propagation)
- tests/test_sf0_trust_insights.py (new)
- docs/tickets/sf0-open-item-0.md (Execution Log)

## Acceptance Criteria
1. NAME the exact check that rejects the step-0 answer for sh-005 (and sh-001/003/006): file, function,
   line, and the boolean condition. Work it out by READING the guard code (`multifile_guard`,
   `_quote_verbatim`/`quote_grounding`, the number-grounding check, `quote_length_ok` 3-30 words) and the
   sh-005 trace in `out/ins2/questions_run.jsonl` (its `loop` shows the step-0 reply used the cards and the
   numbers do not appear verbatim in it). State the SMALLEST input change that flips the verdict to accepted
   (e.g. "the quote elided with … and the tolerant matcher was off"; "a number was not substring of the
   quote"; "the quote was under 3 words"). If you cannot pin it from the code + trace alone, say which
   single runtime probe would decide it and rank the candidates.
2. Fix the flag-propagation gap: make `doc_quote_norm_enabled()` (and any other env-only flag the reader
   guard needs) observe the gate's `--flags`. Preferred: in `ci_gate`, export the run's `DOC_*` flags to
   `os.environ` before the reader runs (mirroring `export DOC_TRUSTED_SOURCES=1`), so `--flags X=1` behaves
   the same in-process as in production; do it for the whole flag map, not one key. Flag-off behaviour must
   be unchanged (no `DOC_*` flag set -> `os.environ` gets nothing new).
3. Implement the core fix behind a flag `DOC_TRUST_INSIGHTS` (default OFF): a quote that comes from the
   computed `insights/corpus-insights.md` (a derived, trusted artifact) is accepted by the step-0 guard, with
   the answer's numbers still required to appear in that quote. Do NOT loosen the guard for quotes from the
   user's own uploaded files — only the computed insights file. This is the fix that should let every model
   (including the 15 s Gemini path) use the cards.
4. Offline tests: a step-0 answer quoting `insights/corpus-insights.md` with an elided quote is ACCEPTED
   under the flag and REJECTED with it off; a quote from a user file is unaffected; flag-off byte-identical.
5. You do NOT run `python`, `pytest` or `ruff`. Write code + tests, re-read against 1-4, then STOP; the
   orchestrator runs the tests and the sh-005 repro and sends failures back as a FIX REQUEST. Ruff-clean by
   construction.

## Non-Goals
- No change to the frozen `exp/softfreeze` branch itself. No paid/network calls. No tuning to known
  questions. Do not touch `eval/final_holdout/`. No new dependency. No commits/pushes.

## Execution Log
- 2026-12-05 (orchestrator): ticket written; dispatching to agy hydrogen. Branch `exp/sf0` off `exp/softfreeze`.
- 2026-12-05 (agy): DONE (see `.scratch/handoff/sf0-agy-result.md`). Orchestrator ran the suite with the PIPELINE venv (`PYTHONPATH=$PWD/pipeline/src:$PWD/src pipeline/.venv/bin/python -m pytest tests/test_sf0_trust_insights.py`): 7 passed, 1 FAILED -> FIX REQUEST 1.

## FIX REQUEST 1 (orchestrator, 2026-12-05)
`tests/test_sf0_trust_insights.py::test_user_files_unaffected_under_trust_insights` FAILS (line ~445):
an ELIDED quote from a USER file must still be vetoed; the test asserts the veto is `quote_not_verbatim`,
but `multifile_guard` returns `quote_file_not_loaded`. (doc_reader.py raises `quote_file_not_loaded` at
~L1433 BEFORE the `quote_not_verbatim` check at ~L1435.) Decide the truth: either (a) your `loaded` check is
too strict for a user file that IS present in `files_text`/`file_names` (then fix the code so a present user
file reaches the verbatim check), or (b) the veto reason for an unloaded user file is LEGITIMATELY
`quote_file_not_loaded` (then the test's expectation is wrong — correct it). Either way the GUARANTEE must
hold: a non-verbatim USER-file quote is still vetoed and a trusted elided INSIGHTS quote is still accepted.
Keep `DOC_TRUST_INSIGHTS` default OFF and flag-off byte-identical; re-check the whole file. Do NOT run
pytest/ruff; I re-run.
- 2026-12-05 (agy):
  - **AC1 diagnosis (code + `out/ins2/questions_run.jsonl` trace):**
    - Orchestrator hypothesis check: `scripts/ci_gate.py:1627` (`run_questions_child_process`) already copies `spec["flags"]` into the child process `env`, and `out/ins2/questions_run.jsonl` has `"quote_norm_used": false` on `sh-003` and `sh-005` — by `pipeline/src/voice_pipeline/doc_loop.py:1293-1294`, `"quote_norm_used"` is emitted ONLY when `norm_on` (`doc_quote_norm_enabled()`) is `True`. Thus `DOC_QUOTE_NORM` was ON in `out/ins2`, not invisible; the flag-propagation gap in `ci_gate.py` is specifically in `run_questions_stage` when invoked in-process (e.g. `CI_GATE_QUESTIONS_INPROC=1` or direct calls).
    - **Exact primary step-0 rejection check:** `src/voice_agent/rag/insights.py:1387-1427` (`apply_ingest_insights`) writes `"insights/corpus-insights.md"` only to `chunk_data`, `file_cards`, and FTS — NOT to the `files` table. `scripts/ci_gate.py:2984-2987` (`_make_default_ask_fn`) builds `file_names` from `SELECT rel_key FROM files WHERE status = 'ok' ORDER BY rel_key`, so `"insights/corpus-insights.md"` is absent from `file_names`.
      - For **sh-005** (`intent_parser.use_multifile` is `True` via R2, so step 0 enters `finalize_multifile_answer` at `doc_reader.py:2224` -> `multifile_guard`): `pipeline/src/voice_pipeline/doc_reader.py` `multifile_guard` lines `1324-1326`, condition `resolve_file_name(file_, file_names) is None` -> returns `"quote_file_unknown", answer` (and leaves `trace["quote_norm_used"] = False` set at line `1321` before lines `1337-1346` run).
      - For **sh-001/003/006** (`use_multifile` is `False` — `sh-001` hits `_intro_single`, `sh-003`/`sh-006` hit `_SUPERLATIVE_RE` -> `aggregate`, so step 0 runs `_read_documents_normal` single-file path): `pipeline/src/voice_pipeline/doc_reader.py` `_read_documents_normal` lines `2402-2404`, condition `not _file_known(file_, file_names)` (`resolve_file_name(file_, file_names) is None`) -> returns `DocResult("none", sources=sources, calls=calls)`.
    - **Secondary step-0 checks (once `insights/corpus-insights.md` is recognized as a file):**
      1. In `multifile_guard` (`doc_reader.py:1334-1343`, sh-005 step 0 and loop answers): `_fold(quote) not in _fold(text)` and (`not norm_on` or (`norm_quote not in norm_text and not _ellipsis_segments_in_order(norm_quote, norm_text)`)) -> `"quote_not_verbatim"` (e.g. elided across bullets without `...`, segment `< 12` chars, or reworded).
      2. In single-file step 0 + `doc_loop.cascade` (`doc_reader.py:2512` + `doc_reader.py:2642` `_quote_found` + `doc_loop.py:684-685` `step0_missed`): even when `l1b_guard` (`quote_overlap >= 0.60`) accepts an elided quote, `_quote_found` checks strict `_fold(quote) in _fold(document)` -> `False`, so `step0_missed` discards step 0 and enters the loop.
      3. Note: `quote_length_ok` exists only in `doc_answer.py:234,668` / `ask_documents.py:976` (not `doc_reader.py`); `multifile_guard` number grounding (`doc_reader.py:1368`) only runs when `calc_expr` is non-empty.
    - **Smallest input change to flip verdict:** include `"insights/corpus-insights.md"` in `file_names` AND make the quote a verbatim substring (or `...`-elided segments `>= 12` chars in order under `DOC_QUOTE_NORM=1`) of `insights/corpus-insights.md` — or enable `DOC_TRUST_INSIGHTS=1`.
    - **Single runtime probe (if needed to distinguish primary vs secondary on exact `out/ins2` step-0 JSON):** run `sh-005` on `out/ins2` with `CI_GATE_TRACE_REPLIES=<path>` or call `doc_reader.read_documents` directly on `out/ins2/corpus.db` for `sh-005` and inspect `res.rejected` / `res.quotes`. Ranked candidates: (1) `quote_file_unknown` / `_file_known` (`doc_reader.py:1325`, `2402`), (2) `quote_not_verbatim` (`doc_reader.py:1343`) / `quote_found is False` (`doc_reader.py:2512` + `doc_loop.py:685`), (3) `calc_operand_absent` (`doc_reader.py:1368`).
  - **AC2 (`scripts/ci_gate.py`):** added `_exported_doc_flags` context manager and wrapped `_make_default_ask_fn` + `asyncio.run(_run_all())` in `run_questions_stage` so every `DOC_*` entry in `flags` is exported to `os.environ` during the run and restored on exit (no `DOC_*` flag set -> `os.environ` untouched).
  - **AC3 (`pipeline/src/voice_pipeline/doc_reader.py`):** added `DOC_TRUST_INSIGHTS` (`doc_trust_insights_enabled()`, default OFF) and `TRUSTED_INSIGHTS_REL_KEY = "insights/corpus-insights.md"`. When ON and `"insights/corpus-insights.md"` is in the retrieved context (`files_text`/`sources`), `multifile_guard`, `l1b_guard`, `_read_documents_normal` (plus `_build_accepted_local_result` setting `quote_found=True`), and `_resolve_multifile_comparison_strict` accept quotes from `insights/corpus-insights.md` (including elided quotes) while still enforcing `_answer_numbers_in_quotes` (all answer numbers must appear in the quote or verified `calc` result). User-uploaded files are completely unaffected; flag-off is byte-identical.
  - **AC4 (`tests/test_sf0_trust_insights.py`):** added offline unit + end-to-end tests covering `_exported_doc_flags`, `run_questions_stage` env propagation, flag-off byte-identical behaviour, step-0 multifile & single-file acceptance of elided `insights/corpus-insights.md` quotes (and `doc_loop.cascade` skipping the loop), answer-number grounding rejections (`quote_number_absent`), user-file non-regression, and end-to-end `ci_gate.run_questions_stage` with `corpus.db`.
  - **AC5:** did not run `python`, `pytest`, or `ruff` (per ticket rule). Ready for orchestrator test/ruff verification.
