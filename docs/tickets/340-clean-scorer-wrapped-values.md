# Ticket 340: shadow-scorer rules for extractor-wrapped values + a "right but scored wrong" audit (measurement only)

Branch exp/h340 (this worktree, from exp/wholedoc-lane a4669b8). FREE: no model, no network, no `uv run`. The vendored official rules
(scripts/mmlongdoc_eval_score.py) stay byte-identical (the sha256 test exists); the OFFICIAL headline is never changed. Only the SHADOW metric
`score_clean` (scripts/mmlongdoc_score_clean.py) changes. Read docs/research/ERROR-TAXONOMY-337.md (section 4 and pattern 4; from the branch
exp/h337 file at ../AI-231-ME4-h337/docs/research/ERROR-TAXONOMY-337.md) and the "Ticket 321 / 321b" sections of docs/MMLONGDOC-BENCH.md first.

## Why
Ticket 337 found right answers the measurement scores as wrong: the Qwen extractor wraps a correct single value in a list (`['3']`), which makes
the official `int(float("['3']"))` raise and score 0.0 (Haiku q0141, q0382); a correct but differently phrased answer is mangled
(q0832 "Unit N:" prefixes, q1032 extractor said "Not answerable" although the spoken answer held the two components; Qwen q0996 parenthesis
word order). `unit_comma_strip` already covers comma/Indian grouping (q1022, q1025, q0939).

## Deliverables
1. In scripts/mmlongdoc_score_clean.py add shadow rules (each named in `clean_rules`, each with positive AND negative tests):
   - `unwrap_singleton_list`: for answer_format Int/Float/Str, when the extracted prediction is a one-element list string (`['3']`, `[3]`,
     `["Blue"]`) use the element; a multi-element list is NOT unwrapped; for a List gold keep today's behaviour.
   - any further rule you can justify from the rows you audit in (2) - at most TWO more, each tied to concrete row ids, each one conservative
     (never turns a wrong answer right: write the negative test with a plausible wrong answer first).
2. `scripts/audit_scored_wrong.py` (read-only over out/mmlongdoc/score-*.json): for every dev score file list the rows where the SPOKEN answer
   contains the gold value (after the same normalisation as the official rules, numbers compared as numbers) but the official score is < 0.5
   and score_clean < 0.5, grouped by cause (list-wrap, prefix text, unit/scale, format, extractor said Not answerable while spoken has the
   answer). Print counts per run and the row ids; write out/mmlongdoc/audit-scored-wrong-340.md. This is where the "at most two more rules"
   come from; list candidates you did NOT implement and why.
3. Re-score every existing dev run's score JSON with the new rules WITHOUT calling the extractor (reuse stored extractions, as ticket 321 did;
   see how that was done) and report per run: official (must be identical), strict clean before -> after, the row ids that flipped and a
   one-line reason for each.
4. Human-label gate: tests/fixtures/grade40_human_labels.json must still agree with score_clean on at least 37 of 38 labelled rows (kappa not
   lower than 0.943); report the numbers. If a new rule lowers agreement, drop the rule.
5. Tests: tests/test_score_clean_340.py (offline). Docs: append "Shadow-scorer rules for wrapped values (ticket 340)" to docs/MMLONGDOC-BENCH.md
   with the before/after table. Do not edit other docs.

## Files you may edit
scripts/mmlongdoc_score_clean.py, new scripts/audit_scored_wrong.py, new tests/test_score_clean_340.py, docs/MMLONGDOC-BENCH.md (append),
this ticket's Execution Log. NOT scripts/mmlongdoc_eval_score.py, NOT eval/*, NOT tests/fixtures/*.
Gates: ruff format --check/check clean; the existing score_clean tests (tests/test_*score_clean*) green plus the new ones (python:
/home/anthony.martin.navarez/AI-231-ME4-qwen/pipeline/.venv/bin/python, PYTHONPATH=$PWD/src:$PWD/pipeline/src, from the repo root).
Commit with explicit paths on exp/h340 only; never `git add -A`, `git stash`, `git push`, `git reset --hard`, `git checkout -- .`.

## Execution Log
(append: status DONE/PARTIAL, the rules, the before/after table, human-label agreement, test tails, candidates not implemented)
