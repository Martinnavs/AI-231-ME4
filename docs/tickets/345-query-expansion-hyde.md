# Ticket 345: query expansion / HyDE for file routing (offline test)

Branch exp/h345 (this worktree, from exp/h339 which holds scripts/eval_routing.py, the DbIndex route_v2 switches and the routing eval harness).
FREE: the only model calls are the free Qwen relay (precompute rewrites once, temperature 0); the 56 measurement runs are pure offline SQLite FTS.
No paid calls, no keys printed, no web, no push. Read first: docs/RAG-PRACTICES-VS-ME4-2026-12-03.md (item 4: the "relevance floor" tip — a cheap
model call could rewrite a vague question), scripts/eval_routing.py (sets dev / disjoint60 / rep40 / file:eval/routing/unsealed100.jsonl with the
out/routing/unsealed500 DB), src/voice_agent/rag/dbindex.py (rank_files, route_v2 / DOC_ROUTE_V2), scripts/sufficiency_eval.py + scripts/judge_eval.py
(relay_payload / read_key / Relay — reused, not duplicated).

## Goal
Determine whether a cheap model rewrite of the spoken question — HyDE (a 2-sentence hypothetical-answer passage) or keyword expansion (8-12 search
terms) — adds anything ON TOP of the existing lexical routing (baseline and ticket 339's v2 switches). It is only worth it if a future 10 s answer
budget affords one extra 0.5-1 s hosted call for hard questions.

## Task (as briefed)
1. Read the practices doc item 4, the routing harness, the route_v2 switches, and the relay call sites.
2. Precompute rewrites ONCE, cached: out/routing/hyde/<set>.jsonl lines {id, question, variant, rewrite, tokens}. Variants: `hyde` (2-sentence
   document-style passage, no invented numbers or names) and `terms` (8-12 comma-separated search terms, one line). Temperature 0. Sets:
   unsealed100, dev, disjoint60, rep40 doc rows. Do NOT touch eval/multifile (sealed).
3. Extend scripts/eval_routing.py with `--query-rewrite <jsonl> --rewrite-mode original|rewrite|concat|rrf` (original = baseline; rewrite = rewrite
   only; concat = question + rewrite; rrf = reciprocal rank fusion k=60 of the original top-10 and the rewrite top-10), keeping all existing
   behaviour and tests unchanged.
4. Measure per set, for baseline routing and for v2 (all switches), each variant x each mode: R@1, R@3, never-in-top-10, rows gained/lost vs the
   same baseline (list the ids). Report the Qwen token counts per rewrite as a cost proxy (hosted Flash-Lite ~0.5-1 s — an estimate, not a
   measurement).
5. Acceptance: a variant/mode is a WIN only if on unsealed100 it improves R@1 by >= 2pp over the same baseline AND dev does not lose R@1 AND no set
   loses more than 1pp R@1 (disjoint60 / rep40 are observation-only soft sets). Otherwise the verdict is negative. Say which rows each variant
   breaks (hallucinated terms pulling a wrong file).
6. Tests for the new flags (tests/test_eval_routing_345.py): mode semantics on a tiny fixture, RRF ordering, missing-rewrite rows fall back to the
   original query. Ruff clean.
7. Docs: append "Query expansion / HyDE (ticket 345)" to docs/MMLONGDOC-BENCH.md with tables and verdict; create this ticket doc with the Execution
   Log.
8. Commit with explicit paths on exp/h345; write .scratch/t/345.report.md (verdict, best variant, numbers, commit sha).

## Files
- scripts/gen_query_rewrites.py (NEW) — one-shot relay rewrite generator: sequential calls (the relay is shared; at most one in flight), resume-
  aware, writes the cache jsonl. ~1 s per call; 504 rewrites in ~10 min.
- scripts/eval_routing.py (MODIFIED) — `load_rewrites`, `rrf_fuse` (k=60, deterministic tie-break), `rank_gold_query`; `run(..., rewrite=None)` with
  per-mode logic, n_used/n_fallback counters, an entry["rewrite"] record and a payload["rewrite"] block; `render_markdown` rewrite line; CLI flags
  `--query-rewrite/--rewrite-mode/--rewrite-variant`. `original` mode ignores the rewrite file and is byte-identical to the old behaviour.
- tests/test_eval_routing_345.py (NEW) — 13 tests: mode semantics on a tiny fixture (RecordingIndex duck-type), RRF ordering and tie-break,
  missing/empty-rewrite fallback to the original query, CLI flag validation.
- out/routing/hyde/{unsealed100,dev,disjoint60,rep40}.jsonl (NEW, gitignored) — 504 cached rewrites.
- out/routing/t345-*.json + t345-analysis.md + t345-summary.json (NEW, gitignored) — the 56 run results and the full analysis.
- docs/MMLONGDOC-BENCH.md (MODIFIED) — appended section with all tables, broken-row lists, failure modes, cost proxy, gate outcome.

## Execution Log

Status: **DONE — verdict NEGATIVE.** All 8 points complete. No rewrite variant/mode improves routing under either baseline; the one config that
reached the unsealed100 +2pp bar fails the dev gate. Nothing is adopted; the flags stay in the harness for future re-testing.

### What was built
1. `scripts/gen_query_rewrites.py`: reuses `sufficiency_eval.relay_payload` + `judge_eval.read_key` (the established relay pattern: temperature 0,
   JSON-only reply, 120 s timeout) for the two variants. Ran once against the shared Qwen relay (Qwen/Qwen3.8-27B at http://127.0.0.1:18080/v1),
   strictly sequential. Output: 200 + 164 + 100 + 40 = 504 lines in out/routing/hyde/. Tokens: hyde 37006 in / 10229 out, terms 39274 in / 13091
   out across the 504 calls (~180-210 tokens total per rewrite, ~0.8-1.1 s per call).
2. `scripts/eval_routing.py`: rewrite machinery as above. RRF k=60 exactly as briefed; rewrites truncated to the same QUERY_MAX_CHARS cap as the
   original question; missing/empty rewrite falls back to the original query (counted in n_fallback). `original` mode leaves every existing code
   path untouched — verified: all pre-existing tests pass unchanged and the 56-run baselines reproduce the ticket 339 numbers exactly (dev
   0.720/0.732, unsealed100 0.910/0.950).
3. tests/test_eval_routing_345.py: 13 tests, all passing; together with the 338 suite 25 passed. ruff check + ruff format clean on all three
   touched files.

### The 56 runs (4 sets x 2 routing x 7 configs; driver .scratch/t/run345.py, ~12 min)
Key numbers (full tables in docs/MMLONGDOC-BENCH.md):

| config | unsealed100 R@1 (base/v2) | dev R@1 (base/v2) | disjoint60 (base/v2) | rep40 (base/v2) |
| --- | --- | --- | --- | --- |
| baseline | 0.910 / 0.950 | 0.720 / 0.732 | 0.780 / 0.800 | 0.550 / 0.550 |
| hyde-rewrite | 0.900 / 0.920 | 0.646 / 0.671 | 0.660 / 0.720 | 0.500 / 0.500 |
| hyde-concat | 0.890 / 0.920 | 0.634 / 0.683 | 0.680 / 0.740 | 0.550 / 0.500 |
| hyde-rrf | 0.880 / 0.930 | 0.671 / 0.707 | 0.760 / 0.780 | 0.600 / 0.650 |
| terms-rewrite | 0.900 / 0.890 | 0.585 / 0.585 | 0.680 / 0.700 | 0.350 / 0.400 |
| terms-concat | 0.900 / 0.900 | 0.622 / 0.585 | 0.680 / 0.740 | 0.350 / 0.400 |
| terms-rrf | 0.900 / **0.970** | 0.707 / 0.695 | 0.700 / 0.720 | 0.550 / 0.550 |

Gate outcome: **12/12 configs negative.** v2+terms-rrf is the only config with unsealed100 >= +2pp (0.950 -> 0.970; +2.0pp exactly, driven
entirely by rescuing ur-041 "Democrats pandemic handling" and ur-063 "active learning without labels"), but it loses dev 0.732 -> 0.695 (-3.7pp,
q0142/q0299/q0993/q0994) and disjoint60 -8pp -> fails the dev condition. Every other config is below +2pp on unsealed100 as well (worst:
v2+terms-rewrite -6.0pp).

### Which rows each variant breaks (R@1; ids listed per set in the bench doc)
- unsealed100: hyde breaks ur-003 ur-013 ur-015 ur-023 ur-054 ur-061 (every hyde mode, both routings); terms breaks ur-013 ur-015 ur-017/ur-018
  ur-034 ur-065 (plus ur-027 ur-056 ur-097 under v2 rewrite/concat). v2+terms-rrf is the only config with zero losses on this set.
- dev: q0142 ("how many pages include figures which have humans") is broken by EVERY config in both routings; q0299/q0398/q0993/q0994 by nearly
  all; the financial rows q1025/q1055/q1061 (COSTCO/AMAZON/AMAZON) get displaced by sibling 10-Ks (NIKE/BESTBUY/COSTCO) under every hyde mode.
- disjoint60: q0007 by every hyde mode; q0126/q0887/q0888/q0680 by the terms modes.
- rep40: rep-012 (population_total.csv) by nearly every config; rep-020/rep-039 are format-twin flips (.md/.html, .docx/.html).

### Why it fails (the failure modes the ticket asked to name)
1. **Generic boilerplate pulls in sibling files.** Financial hyde passages read like every 10-K's boilerplate; the rewrites ADD the high-frequency
   words (10-K, financial statements, millions) that the lexical ranking already scores well, so wrong 10-Ks jump to rank 1.
2. **Hallucinated terms pull wrong files.** terms: ur-061 invented "MIMIC-IV, clinical data"; ur-013 invented "P625"; ur-054 invented "vector
   database". hyde: dev q0836 ("what's the topic of UNIT 14?") received the confident hallucination "advanced analytical methods" as the topic.
3. **Vague questions get vaguer.** q0142's rewrite ("page inventory, figure statistics, human representation") is generic to every file; lost under
   all six configs.
4. **Format twins flip** (rep-020, rep-039) — the rewritten passage matches the sibling file's header slightly better.
5. **RRF is the least-harmful mode** (it keeps the original ranking in the fusion: dev terms rrf -1.3pp vs rewrite -13.5pp) and the only shape that
   rescued anything net-positive (rep40 hyde-rrf +10pp, though the two "rescues" are .md-over-.html twin flips; v2 terms-rrf +2pp on u100 from two
   genuinely vague rows). If this is ever retried: rrf + a low-confidence trigger, never rewrite/concat.

### Cost proxy
180-210 tokens per rewrite (measured on the relay) -> ESTIMATED 0.5-1 s per question on a hosted Flash-Lite-class model (estimate, not a
measurement; relay calls ran ~0.8-1.1 s each here).

### Verdict
**Negative — do not adopt query expansion / HyDE for file routing.** The 0.5-1 s a 10 s answer budget could afford is better spent on generated
file cards (aliases/tickers/summaries — the next lever in the practices doc) than on rewrites, which on this corpus inject hallucinated or generic
terms that lexical scoring cannot discount. Ticket 339's v2 switches remain the better use of zero query-time budget.

### Gates
- pytest: 25 passed (test_eval_routing_345.py 13 + test_eval_routing_338.py 12); pre-existing routing/dbindex suites green unchanged.
- ruff check + ruff format --check clean on scripts/eval_routing.py, scripts/gen_query_rewrites.py, tests/test_eval_routing_345.py.
- Relay: Qwen relay only, 504 calls total, all free; no keys printed; eval/multifile untouched; nothing pushed.
