# Ticket 281 (wholedoc L1B: harden doc_reader, fix the big-file context bug, add the WAR/Utility gate)

Branch: exp/wholedoc-lane (worktree ~/AI-231-ME4-w250). Free: Qwen relay and offline only. NO Gemini, NO web, NO paid call,
no test split. Commit explicit paths only (never `git add -A`). Env: run tests from `pipeline/` with `uv run`; the editable
install points at THIS worktree. Frozen release 1421c7c is untouched; new behaviour stays behind a flag or in new code.

## Spec
Read docs/research/MMLONGDOC-LAYERS-F-2026-11-30.md section 5 ("Ticket Specifications"), row **T-281**: it gives the exact
files, line ranges, offline unit tests, free acceptance measurement and rollback. Also read section 4 (the rules for the
reader) for T-281. Follow that row; where it conflicts with this ticket, this ticket wins. Other tickets of the same wave
run at the same time on DISJOINT files: do not touch files outside your row's list.

## Rules
- Write the unit tests named in the row; run only your new test files plus the existing tests of the files you touch
  (never the full root suite; one pytest per area). `ruff check` and `ruff format --check` clean on touched files.
- Measure with the free acceptance steps and report real numbers. Do not tune prompts on dev gold; one run, one report; a
  single revision only for a defect that affects every row (crash, parse error), reported as such.
- If the row cannot be met (a gate fails), report the number plainly and what you tried; do not loosen gates.

## Final message
What changed (files), tests (counts), the acceptance measurements with numbers vs the gates, anything not done.
