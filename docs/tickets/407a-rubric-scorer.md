# Ticket 407a: a lean `rubric` scorer in ci_gate (so the hard rows are measurable)

## Problem (measured 2026-12-04)
`scripts/ci_gate.py::score_question_row` has no branch for `scoring.type == "rubric"`, so every rubric
row (the 6 sealed `eval/me4zip_sealed_hard/` rows and `eval/me4zip_probe/questions_hard.jsonl`) falls
through to `reason=f"no match for scoring.type={stype!r}"`, `verdict="wrong"`, `score=0.0` — wrong by
construction. Diagnosis: `docs/research/HARD-QUESTIONS-DIAGNOSIS-2026-12-04.md` (mechanism M1). Until a
scorer exists, no hard-row progress is visible. This ticket adds ONLY the deterministic scorer; the LLM
judge (unverifiable-claim handling) stays in ticket 395.

## Files
- scripts/ci_gate.py (add the `rubric` scoring branch inside `score_question_row`; add ONE small module-level helper if needed; change nothing else)
- tests/test_ci_gate_407_rubric.py (new)
- docs/tickets/407a-rubric-scorer.md (this file: append an Execution Log entry)

## Acceptance Criteria
1. `score_question_row(...)`: when `str(scoring["type"]).lower() == "rubric"` it MUST NOT fall through to
   the `no match for scoring.type` path. Evaluate `scoring["must_do"]` (a list of criterion strings):
   - Normalize a criterion and the spoken answer the same way before comparing: lower-case; collapse
     whitespace; strip the leading spoken citation prefix the scorer already strips (`_strip_cite_prefix`);
     unfold number formatting (remove thousands separators; treat "PHP 106,618", "106618" and
     "PHP106,618" as equal; accept "2,981" == "2981"); treat "->" and "→" as equal; ignore trailing
     punctuation.
   - Numeric tokens: extract every number (incl. decimals/percent) from the criterion. A criterion is
     MET only if EVERY one of its numeric tokens is present in the normalized answer (this is the part a
     grader must not fudge — counts like 28, 66, 247 are the whole point). A criterion with NO numeric
     token is MET iff >= 60% of its significant words (length > 3, stop-words removed) are present.
   - `score` = (criteria met) / (total criteria). `verdict` = `"right"` iff score == 1.0 else
     `"wrong"`. `reason` = `f"rubric met {met}/{total}"` plus the indices/text of the unmet criteria
     (keep it short — first ~3 unmet, truncated to ~120 chars each). Also set `"rubric_met"` and
     `"rubric_total"` in the returned dict.
   - Return the SAME dict shape the other branches return (`verdict`, `score`, `decoy_answered`, `reason`)
     plus the two extra keys. Do NOT introduce a new verdict value (keep `right|wrong|abstain|error`) so
     the gate's tallies keep working.
2. Robust: a row with `must_do` missing / not a list / empty, or a rubric row the scorer cannot parse,
   MUST NOT raise — fall back to the current behaviour (a clear `reason`) and a 0.0 score. `must_do`
   items that are not strings are skipped (and excluded from the denominator).
3. Deterministic, offline, no network, no new dependency, no LLM call. Do NOT add dataset-specific
   strings, aliases or regexes (no "Mighty Mart", "7-Eleven", "sh-00x", etc.).
4. Tests (`tests/test_ci_gate_407_rubric.py`, offline): a rubric row whose answer contains every number
   -> `score == 1.0`, `verdict == "right"`; an answer missing one number -> `verdict == "wrong"`,
   `score == met/total`; a text-only criterion matched by word overlap; a malformed rubric row (empty
   `must_do`, non-list `must_do`, non-string items) -> no exception, sensible score; a non-rubric row is
   byte-identical to today's result. Import `ci_gate` the way the existing gate tests do (see
   `tests/test_ci_gate_371.py` for the import pattern; `scripts/ci_gate.py` is loaded via
   `importlib.util.spec_from_file_location`).
5. You do NOT run `python`, `pytest` or `ruff` (a denied command ends the run). Write the code and tests,
   re-read them against 1-4, then STOP. The orchestrator runs the tests and sends failures back as a FIX
   REQUEST in this ticket. Ruff-clean by construction: line length <= 100, no unused imports/vars, sorted
   imports, `from __future__ import annotations` at the top of any new file.

## Non-Goals
- No LLM/hosted judge (ticket 395). No `web=` callable wiring, no `doc_plus_web` work (that is ticket
  407-B). Do NOT change how any other `scoring.type` is scored. No edits outside the Files list. No new
  dependency. No commits/pushes.

## Execution Log
- 2026-12-04 (orchestrator): ticket written; dispatching to agy hydrogen.
- 2026-12-04 (agy): implemented `_score_rubric` helper and `stype == "rubric"` branch in `score_question_row` (`scripts/ci_gate.py`), added offline unit tests (`tests/test_ci_gate_407_rubric.py`), and verified line lengths (`<= 99` chars) and compliance with AC 1-5 by static review (no `python`/`pytest`/`ruff` run per AC 5).
