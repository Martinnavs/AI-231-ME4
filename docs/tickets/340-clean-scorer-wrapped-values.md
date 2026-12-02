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

### 2026-12-02 — DONE (measurement only: no network, no model call, no `uv run`)

**Rules added to `scripts/mmlongdoc_score_clean.py`** (the vendored official
`scripts/mmlongdoc_eval_score.py` stays byte-identical — sha256
`f01387ba591452192f6864a4852dc6065b59047806813eeb07f2350dc3fbb274`, the
pinned test passes; only the SHADOW `score_clean` changed):

1. `unwrap_singleton_list` (required; Haiku q0141/q0382) — Int/Float/Str:
   a one-element list extraction (`"['3']"`, `"[3]"`, `'["Blue"]'`, real or
   string form) uses the element. Multi-element lists are NOT unwrapped; a
   List gold keeps today's behaviour (the rule never fires in the List
   branch).
2. `list_item_prefix_strip` (audit-driven; Haiku q0832) — a leading
   "Unit N:" label on a LIST item is stripped and the list re-scored; the
   stripped score wins only when it beats the un-stripped one (a wrong item
   never earns credit through the prefix).
3. `conjunct_split` (audit-driven; q0375) — an n-item LIST gold against a
   prose-joined extraction ("5.3% and 5.2%") is split on " and " / ";" and
   scored through the normal list pipeline, only when the split yields
   exactly n non-empty parts (any other count keeps the official 0.0).

**Audit** (`scripts/audit_scored_wrong.py`, read-only over
`out/mmlongdoc/score-*.json` → `out/mmlongdoc/audit-scored-wrong-340.md`):
31 dev runs; the stored official scores re-verify from the stored
extractions with the vendored rules (0 mismatches). Rows whose SPOKEN answer
contains the gold value (official normalisation, numbers compared as
numbers) but score < 0.5 under both metrics: 22 flagged (none a scorer
artifact — see the report's cause groups and "candidates not implemented")
and 25 credited by `score_clean` (the list wraps, q0832, q0375, plus the
pre-existing `unit_comma_strip`/`acronym_parens` rows). The pre-rule audit
run (only `unwrap_singleton_list` in place) already showed `list_wrap` and
`prefix_text` as the two remaining fixable cause groups (Haiku q0141/q0382/
q1043/q1026, q1022-combined, q0832) and surfaced q0375 as the one
fixable `format` row — that is where the two extra rules come from.

**Re-score of every stored dev run** (stored extractions, no extractor call;
"before" = recomputed with the pre-340 module at a4669b8 so the delta
isolates ticket 340 — a few stored runs predate the ticket-321 scale fix,
so their STORED clean fields differ from "before" on q1022-type rows):
official identical on all 31 runs (0 mismatches), 0 regressions. Strict
clean (in-scope answerable), before -> after:

| run | strict before -> after | flips |
|---|---|---|
| score-dev-haiku-or-med | 0.2644 -> 0.3413 | 8 |
| score-dev-hermesfull | 0.4492 -> 0.4556 | 1 |
| score-dev-oracle | 0.3980 -> 0.4004 | 1 |
| score-dev-vision-336 | 0.3398 -> 0.3520 | 1 |
| score-dev-wholedoc-full | 0.2852 -> 0.2876 | 1 |
| score-dev-wholedoc-top3 | 0.2852 -> 0.2876 | 1 |
| score-dev-wholedoc | 0.3492 -> 0.3556 | 1 |
| other 24 runs | unchanged (identical to 4dp) | 0 |

(with-gold-fixes clean moves by the same amount on the same runs; e.g.
Haiku 0.2793 -> 0.3562.) Flipped rows: Haiku q0141 `['3']`, q0382 `['2']`,
q1043 `['9.67']`, q1026 `['496']` (inside the official's own 1% Float
tolerance of gold 495.00), q1022 `['41,190']` (unwrap + comma strip), q0370
`['Mr. S.V. Shanbhag']` and q0507 `['Little Rock']` (partial ANLS on the
raw list string -> 1.0 on the exact element) — `unwrap_singleton_list`;
Haiku q0832 0.843 -> 1.0 — `list_item_prefix_strip`; q0370 in hermesfull /
oracle / wholedoc-full / wholedoc-top3 / wholedoc 0.8095 -> 1.0 —
`unwrap_singleton_list` (the dev-reader-2a q0370 two-name answer, human-
labelled wrong, is untouched); vision-336 q0375 0.0 -> 1.0 —
`conjunct_split`.

**Human-label gate** (`tests/fixtures/grade40_human_labels.json`, 38
labelled rows, tag dev-reader-2a): none of the new rules touches a labelled
row, so agreement is unchanged from ticket 321b — official 36/38 (kappa
0.887), score_clean 37/38 (kappa 0.9426 = 0.943 to three decimals, the
ticket's "not lower than 0.943" gate), above the official. No rule dropped.

**Candidates NOT implemented** (detail in the audit report): q1032/q0639 —
extractor said "Not answerable" although the spoken line has the value
(extractor bug; the shadow scorer only sees the extracted answer; fixing it
would mean re-deriving from the spoken line, incl. arithmetic — not a
normalisation); q0143/q0591/q0676 — genuine over-answers (superset lists; a
subset-credit rule would turn wrong answers right); q0370 (dev-reader-2a) —
two names vs a one-name gold, human label 0 (correctly stays 0.0;
`conjunct_split` fires only for List golds); q0634 — disputed vision gold
(needs a gold override in `eval/`, out of scope).

**Tests** (`tests/test_score_clean_340.py`, offline; run with
`/home/anthony.martin.navarez/AI-231-ME4-qwen/pipeline/.venv/bin/python`,
`PYTHONPATH=$PWD/src:$PWD/pipeline/src`, from the repo root):

```
$ python -m pytest tests/test_mmlongdoc_score_clean.py tests/test_score_clean_340.py -q
.................................................                        [100%]
49 passed in 2.04s
```

(39 pre-existing + 10 new: each rule's positive and negative cases — the
negatives are plausible wrong answers that must stay 0.0 / at the official
value — the List-gold behaviour, `score_clean(s, s) == 1.0` over every gold
of every stored dev run (2,146 rows), and the human-label gate.)

**Gates**: `ruff format --check` and `ruff check` clean on
`scripts/mmlongdoc_score_clean.py`, `scripts/audit_scored_wrong.py`,
`tests/test_score_clean_340.py`; the official file's sha256 test passes
(byte-identical); nothing under `eval/`, `tests/fixtures/`, or
`scripts/mmlongdoc_eval_score.py` touched.
