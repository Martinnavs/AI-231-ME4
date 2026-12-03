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

### 2026-12-02 — ticket 338 implementation: status DONE

Files (committed on exp/h338 with explicit paths):
- src/voice_agent/rag/dbindex.py — the file ranking inside `doc_context`
  extracted into the private helper `_file_ranking` (plus the `_FileRanking`
  dataclass); `doc_context` and the new public `DbIndex.rank_files(query,
  *, n_files=10)` both use it, so the two can never diverge. `doc_context`'s
  signature and output are unchanged (all existing
  tests/test_dbindex_doc_context.py tests green, unmodified).
- scripts/eval_routing.py — new retrieval-only harness (free: no model, no
  network, no paid call; no `uv run`).
- tests/test_eval_routing_338.py — new, 12 offline tests (metrics maths on
  known ranks, rank_files vs doc_context order on a tiny ingested fixture
  corpus, rank_files basics, missing-gold handling, sealed banner, seal
  mismatch refusal, --compare diff incl. the refused tuning notes for sealed
  sets, file:<jsonl> mode).
- docs/MMLONGDOC-BENCH.md — appended "Routing evaluation harness (ticket 338)".
- this ticket's Execution Log.

Measured baseline (repo root; /home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python;
PYTHONPATH=$PWD/src; outputs out/routing/<set>-baseline.{json,md}):

| set        | n  | R@1   | R@3   | R@5   | R@10  | MRR   | not in top 10 |
| ---------- | -- | ----- | ----- | ----- | ----- | ----- | ------------- |
| dev        | 82 | 0.720 | 0.793 | 0.841 | 0.878 | 0.767 | 10            |
| disjoint60 | 50 | 0.600 | 0.620 | 0.620 | 0.620 | 0.610 | 19            |

Both reproduce the reference baseline exactly, and the per-row diff against
/tmp/zz240/route_baseline.json is 0 (82/82 dev and 50/50 disjoint60 ranks
identical) — the extracted `rank_files` reproduces the reference
`doc_context`-based measurement row for row.
Sealed rep40 observation (observation only, do not tune on it): n=20,
R@1 0.550, R@3 0.800, R@5 0.800, R@10 0.900, MRR 0.690, 2 rows not in top 10
(rep-030, rep-036 — standin edge files).

Test tails:
- gate (from repo root, python above, PYTHONPATH=$PWD/src:$PWD/pipeline/src):
  `pytest tests -q -k "dbindex or rag or routing"` →
  `990 passed, 4 skipped, 2025 deselected, 3 xfailed, 218 warnings in 1190.43s (0:19:50)`
- new + dbindex files only: `pytest tests/test_eval_routing_338.py
  tests/test_dbindex_doc_context.py -q` → `39 passed in 35.94s`
- `ruff format --check` and `ruff check` clean on the four touched code/doc files.

Notes / deviations:
- docs/research/ROUTING-GOLD-STANDARD-L-2026-12-02.md is absent from this
  worktree; read from the w250 worktree (docs/research/...), per the ticket's
  read-first list.
- The harness matches the gold by basename against the top-10 rel_keys. For
  the all-PDF dev/disjoint60 corpora (every chunk has a page) `rank_files`
  order == the reference's `doc_context(whole_max_chars=10)` passage-source
  order exactly (verified on all 132 rows). For corpora with page-less
  text-like files (e.g. standin), `rank_files` also ranks files for which
  `doc_context`'s big-file path would emit no passages — that is the
  file-level routing view the ticket asks for; the rep40 observation above
  uses it.
- Nothing written into eval/; no secrets read; the disjoint60/rep40 sha256
  seals verified before measuring (the refusal path is unit-tested).
- Pre-existing, unrelated: `import voice_pipeline.doc_reader` fails in the
  w250 venv (pipecat/mcp `MCPError` vs `McpError`); it fails identically in
  the untouched w250 worktree, so it is not caused by this change.
