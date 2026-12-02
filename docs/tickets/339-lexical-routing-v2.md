# Ticket 339: lexical routing v2 (length normalisation, title fix, typo tolerance) behind a flag, tuned on DEV only

Branch exp/h339 (this worktree, from exp/h338 which holds scripts/eval_routing.py and DbIndex.rank_files). FREE: no model, no network, no `uv run`.
Read first: docs/research/ROUTING-GOLD-STANDARD-L-2026-12-02.md (from ../AI-231-ME4-w250/docs/research/, section 1.2 "five code-level defects" and the
decision memo rows 1-2), src/voice_agent/rag/dbindex.py (`_file_ranking`, `rank_files`, `doc_context`), src/voice_agent/rag/file_cards.py,
src/voice_agent/rag/fts5.py, the "Routing evaluation harness (ticket 338)" section of docs/MMLONGDOC-BENCH.md.

## Goal
Raise the gold file's rank with changes that cost nothing at query time on the Pi, WITHOUT changing the default behaviour: every change is behind
`DbIndex(..., route_v2=False)` defaulting to the env `DOC_ROUTE_V2` ("1" turns it on; unset = today's behaviour, byte-identical). The harness gets
`--route v2` (sets route_v2=True) so both modes are measured on the same rows.

## Changes (each a separate switch inside v2 so each can be measured alone: `--route v2:length`, `v2:fuzzy`, `v2:title`, `v2` = all)
1. LENGTH NORMALISATION (defect 1, dbindex.py ~605-610). `file_score` unions every query term found ANYWHERE in a file with no length penalty, so long files
   (10-Ks, 300-page reports) beat focused short ones. Add a conservative normalisation that depends on the number of chunks/pages of the file and
   on term PROXIMITY (e.g. terms co-occurring in the same chunk or page-neighbourhood count fully, scattered terms are discounted; or divide the
   union-IDF term by a damped length factor such as (1 + log(n_chunks/median_chunks))^0.5). You choose; the rule must be explainable in 3 sentences
   in the docs, deterministic, and cost < 15 ms per query on the 25-file dev corpus. Do NOT tune constants one by one on dev rows: pick the formula from
   the diagnosis (read which gold files lose to which long files on dev with `eval_routing.py --compare`), set constants once, measure once, then at most ONE
   adjustment round with the reason written down.
2. TITLE FIX (defect 2, file_cards.py ~141): PDF titles come out as "page 1". Fix `_extract_title` to use the first meaningful heading/line of page 1
   (skip page markers and `[OCR]` tags, repeated headers, URLs), and put the title tokens into the filename-token channel that `file_score` already
   uses (`tokenize(rk)`), under v2 only. Unit tests on 6 realistic first-page texts.
3. TYPO / ASR TOLERANCE (defect 3): when a query term has df = 0 in the corpus (no file contains it), look for the nearest vocabulary term within edit
   distance 1 (2 for terms >= 8 chars) using the FTS5 vocabulary (`CREATE VIRTUAL TABLE ... USING fts5vocab`) or a small in-memory term set built once at open,
   and substitute/add it with a discounted IDF (x0.7). Also split run-together filename tokens (digitalmeasurementframework...) is OUT of scope this ticket.
   Must cost < 5 ms per query for a 500-file corpus (state how you checked). Dev examples that should be rescued: q1032/q1038 "Netfilx",
   q1036 "Neflix", q1083 "Bestbuy". Do not rescue by hard-coding.
4. Do NOT add aliases/tickers/summaries (those need generated file cards: a later ticket), no embeddings, no model calls.

## Measurement and gate (DEV ONLY decides)
Run `scripts/eval_routing.py --set dev --route v2:<each> / v2 --tag <name>` and `--compare` against the baseline run. Gate to call it a success:
dev R@1 >= 0.76 (baseline 0.720), R@10 not lower than 0.878, no more than 1 row lost at R@1 for any single change and every lost row explained.
The sealed sets (disjoint60, rep40) are OBSERVATION ONLY: run them ONCE at the end with the final setting, report the numbers, do not iterate on them.
Also run the existing dbindex tests with the flag OFF (must be unchanged) and add tests with the flag ON (length rule, title, fuzzy positive and negative:
a real unknown name must not be rewritten into a different known name when the edit distance is large).

## Files you may edit
src/voice_agent/rag/dbindex.py, src/voice_agent/rag/file_cards.py, src/voice_agent/rag/fts5.py (only if the vocab helper needs it), scripts/eval_routing.py
(the --route option), new tests tests/test_routing_v2_339.py, docs/MMLONGDOC-BENCH.md (append "Lexical routing v2 (ticket 339)" with the before/after table),
this ticket's Execution Log. Nothing else. Do NOT touch eval/*, the vendored scorer, secrets, or the frozen release.

## Gates
ruff format --check and ruff check clean; `pytest tests -q -k "dbindex or rag or routing"` green (python /home/anthony.martin.navarez/AI-231-ME4-qwen/pipeline/.venv/bin/python,
PYTHONPATH=$PWD/src:$PWD/pipeline/src, from the repo root; that selection took about 20 min in ticket 338, run the new files alone first).
Commit with explicit paths on exp/h339 only; never `git add -A`, `git stash`, `git push`, `git reset --hard`, `git checkout -- .`.

## Execution Log
(append: status DONE/PARTIAL, the three changes, the before/after table per switch, rows gained/lost, sealed observation numbers, test tails)
