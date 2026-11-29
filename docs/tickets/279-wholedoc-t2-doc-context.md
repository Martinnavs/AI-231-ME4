# Ticket 279 (wholedoc T2): `DbIndex.doc_context` and retrieval query fixes (free)

Branch: exp/wholedoc-lane (worktree ~/AI-231-ME4-w250). Qwen only, no paid call. Spec source:
docs/research/MMLONGDOC-RECONVENE-E-2026-11-29.md section 4.2 T2 and the SECOND-OPINION D sections on file_context.
Env: run tests from `pipeline/` with `uv run`; the editable install points at THIS worktree.
Another ticket (278) runs at the same time on `scripts/` and `tests/test_bench_mmlongdoc.py`: do not touch those.

## Files
`src/voice_agent/rag/dbindex.py` (new method only), `src/voice_agent/rag/fts5.py` (query building only),
`tests/test_dbindex_doc_context.py` (new, root `tests/`), `docs/MMLONGDOC-BENCH.md` (one paragraph).

## Do
1. `DbIndex.doc_context(query, *, n_files=1, whole_max_chars=450_000, max_pages_big=20) -> list[dict]`: returns passages
   in the existing `passages_with_meta` shape (source, id, section, page, file_date, text, score, coverage, part) for the
   best file(s): the file's FULL text with `=== page N ===` markers when it is <= whole_max_chars; above that, the
   top `max_pages_big` pages chosen by IDF-weighted question-term hits (rare terms weigh more), returned in page order,
   always pinning pages that contain financial statements/tables when the question names a ratio or an amount
   (cues: ratio, margin, turnover, revenue, income, assets, liabilities, debt, dividend). `file_context` is UNCHANGED.
2. `fts5.py` `_build_match_query`: drop answer-format boilerplate terms ("round", "decimal", "places", "answer", "format",
   "list", "integer", "float") that drown real terms, and expand `FY20XX`/`FY XX` to the year token and "fiscal". Keep the
   existing term limit and quoting. Add the missing-term guard: a query that ends with no terms returns "".
3. Tests: full text for a small fake file with page markers; the big-file path returns <= max_pages_big pages in page order
   and includes the page with the rare term; the pinning cue works; boilerplate terms are dropped; `FY2017` expands;
   `file_context` outputs for 10 fixed queries are byte-identical to before (golden file made from the current code
   before you change anything).

## Measurement (free)
With a throwaway script in `scripts/` NOT committed: for the 109 dev questions compute how often the gold document is the
top file from `file_context` vs from `doc_context` (needs the corpus DB at out/mmlongdoc/corpus25/corpus.db): target
`file_matches_doc_id` from 59/106 up to >= 72/106; and confirm all five 10-K PDFs load whole (<= 450k chars) with page markers.

## Acceptance
Tests pass; ruff check/format clean; the measurement numbers reported; no change to any existing test's expectations.
## Non-goals
No change to the lane, ask_documents, agent_server, ingest or readers; no Gemini; no test split.
