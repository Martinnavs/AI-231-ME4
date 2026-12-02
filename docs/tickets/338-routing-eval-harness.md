# Ticket 338: a retrieval-only routing evaluation harness (scripts/eval_routing.py) + a tested `DbIndex.rank_files`

Branch exp/h338 (this worktree, from exp/wholedoc-lane a4669b8). FREE: no model call, no network, no paid anything, no `uv run`.
Read first: src/voice_agent/rag/dbindex.py (`doc_context` ~539-640: the file ranking inside it), src/voice_agent/rag/fts5.py,
docs/research/ROUTING-GOLD-STANDARD-L-2026-12-02.md (sections 1 and the decision memo), and the reference measurement script
/tmp/zz240/route_baseline_ref.py (it already computes the baseline by calling doc_context with a tiny whole_max_chars).

## Goal
One command measures how well a corpus DB routes questions to their gold file, so routing changes can be tuned for free:
Recall@1/3/5/10, MRR, rows never in the top 10, per-row ranks, and a breakdown by routability bucket when the question file carries one.

## Deliverables
1. `DbIndex.rank_files(query: str, *, n_files: int = 10) -> list[tuple[str, float]]` in src/voice_agent/rag/dbindex.py: the file-level ranking
   that `doc_context` already computes, EXTRACTED into one private helper used by BOTH `doc_context` and `rank_files` (so the two can never
   diverge). `doc_context`'s behaviour and output must stay byte-identical (add a regression test that `doc_context` picks the same files in the
   same order as `rank_files` for several queries on a small fixture DB; existing tests unchanged and green).
2. `scripts/eval_routing.py`:
   `--set dev|disjoint60|rep40|file:<jsonl>` with the corpora: dev -> out/mmlongdoc/corpus25/corpus.db (raw root .../corpus25/corpus), answerable in-scope
   rows of eval/mmlongdoc/questions.jsonl with split dev (answer != "Not answerable", not flags.out_of_scope_vision; gold = doc_id basename);
   disjoint60 -> out/baselines/disjoint/corpus.db (raw root out/baselines/disjoint_corpus), answerable rows of eval/mmlongdoc/disjoint60.jsonl;
   rep40 -> the answerable document rows of eval/me4_rep40.jsonl against out/baselines/standin corpus if it exists (see scripts/bench_baselines.py
   `corpus_db_for`, `rep40_rows`); file:<jsonl> -> rows with id, question, gold_file (basename) and --db/--raw-root arguments.
   Use ABSOLUTE paths for the DB and raw root (a relative path breaks DbIndex's file URI). Output: out/routing/<set>-<tag>.json (per-row
   rank of the gold file, top-10 files, the metrics) and a Markdown summary printed and written next to it. `--tag` names the run (default `baseline`);
   `--compare <other-json>` prints a per-row diff (rows gained/lost at R@1 and R@10) between two runs.
   The sealed sets (disjoint60, rep40) are OBSERVATION ONLY: print a banner line "SEALED SET - observation only, do not tune on it" and refuse
   `--compare`-driven tuning notes for them; never write anything into eval/.
3. Optional routability labels: if a question row has `routability` in {R-explicit, R-semantic, U-deictic} report metrics per bucket. (Do not invent
   labels; leave the buckets empty when the field is absent.)
4. Tests: tests/test_eval_routing_338.py (offline, a tiny fixture corpus built with the repo's own ingest helpers or a hand-made sqlite like the
   existing dbindex tests): metrics maths on known ranks, `rank_files` vs `doc_context` order, missing-gold handling, the sealed banner,
   `--compare` diff. Docs: a short section "Routing evaluation harness (ticket 338)" appended to docs/MMLONGDOC-BENCH.md.

## Acceptance (measured, record the numbers)
Run `--set dev` and `--set disjoint60` from the repo root with the python at /home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python
(it has pypdfium2) and PYTHONPATH=$PWD/src. They must reproduce the reference baseline within rounding:
dev: n=82, R@1 0.720, R@3 0.793, R@5 0.841, R@10 0.878, MRR 0.767, 10 rows not in top 10;
disjoint60: n=50, R@1 0.600, R@3 0.620, R@5 0.620, R@10 0.620, MRR 0.610, 19 rows not in top 10.
If they differ, find out why (do not adjust numbers to match) and say so in the Execution Log.

## Files you may edit
src/voice_agent/rag/dbindex.py (the extraction only), new scripts/eval_routing.py, new tests/test_eval_routing_338.py (+ a dbindex test file addition if
needed), docs/MMLONGDOC-BENCH.md (append), this ticket's Execution Log. Nothing else. Do not touch eval/*, sealed sets' files, secrets, or the frozen release.

## Gates
ruff format --check and ruff check clean on touched files; the new tests plus the existing dbindex/rag tests green (python as above, PYTHONPATH=$PWD/src:
$PWD/pipeline/src; `pytest tests -q -k "dbindex or rag or routing"` from the repo root). Commit with explicit paths on branch exp/h338 only; never
`git add -A`, `git stash`, `git push`, `git reset --hard`, `git checkout -- .`.

## Execution Log
(append: status DONE/PARTIAL, files, the measured baseline table, test tails, anything you could not do)
