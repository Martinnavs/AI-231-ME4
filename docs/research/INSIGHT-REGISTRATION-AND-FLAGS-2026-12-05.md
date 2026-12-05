# Insight cards, doc+web, and flag status — 2026-12-05

Follow-up to `SOFT-FREEZE-2026-12-05.md` open item 0 (insight cards used but the answer
rejected). This file records the root cause, the fix, the measured numbers, and the
current per-flag status.

## 1. Root cause: the computed insights artifact had no `files` row

`apply_ingest_insights` (`src/voice_agent/rag/insights.py`) indexed the computed
`insights/corpus-insights.md` virtual document with `chunk_data`, `file_cards`, and FTS
rows — but **no `files` row**. Every reader path that resolves quote attribution through
the `files` table therefore treated a quote from it as an unknown file:

- `doc_reader.resolve_file_name` → `None` (the rel_key is not in `file_names`, which comes
  from `files`), so a single-file answer citing the insights file hit
  `"the answer is attributed to a file the corpus does not have"` → `status: none`;
- the multifile guard's verbatim/known-file checks likewise vetoed.

Net: the step-0 reply was excellent (it named the San Juan Corner conflict with both
sources and the operational figures, quoting `insights/corpus-insights.md`), but the
answer was vetoed → `stop_reason: unverified_answer` → the run abstained.

`DOC_TRUST_INSIGHTS` (sf0) was a band-aid on the symptom: it only fires when
`TRUSTED_INSIGHTS_REL_KEY in sources`, and it never fixed the missing `files` row.

## 2. Fix

`apply_ingest_insights` now INSERTs (and, on the no-cards path, DELETEs) a first-class
`files` row for the artifact: `status = 'ok'`, `kind = 'md'`, `n_chunks = len(chunks)`.
Commit: `fix(insights): register the computed corpus-insights artifact as a first-class
files row` on `exp/sf0`, merged into `v2/main`. Regression test asserts the row
(`kind`, `n_chunks == len(v_chunks)`) in `tests/test_insights_450.py`.

Verified on the real code path (`apply_ingest_insights` run against a clean copy of the
eval corpus): `('insights/corpus-insights.md', 'ok', 'md', 6)`.

## 3. Measured numbers (sealed hard, OpenRouter Qwen rubric judge, spoken / +sections)

Plain-reader config (V2 off), which is the path the insight fix targets:

| row    | before (ins0/ins1/ins2) | after (registered artifact) |
|--------|-------------------------|-----------------------------|
| sh-001 | 0/11 · 0/11             | 0/11 · 0/11                 |
| sh-003 | 0/8 · 0/8               | 0/8 · 1/8                   |
| sh-005 | 0/9 · 0/9               | 2/9 · 4/9                   |
| sh-006 | 0/9 · 0/9               | 0/9 · 0/9                   |
| total  | 0/37 · 0/37             | 2/37 · 5/37                 |

Verdict level (same config): before, all four abstain; after, sh-003 and sh-005 answer
(accepted), sh-001/sh-006 still abstain.

Ship config (V2 on): registering changes **nothing** — arms byte-identical
(`analysis_verified`, sections 31/5/17 on sh-001/003/005, sh-006 abstains). V2's analysis
path already answers those rows and bypasses the reader's file check.

## 4. Doc+web (`DOC_DOCWEB`, ticket 407b)

Offline tests `tests/test_docweb_408.py`: 12 passed — but they must run in the **pipeline
venv**, not the w250 venv (otherwise all skip: "real voice_pipeline only imports in the
pipeline venv").

Real corpus (sealed hard, capped OpenRouter `:online` web seam): the web half now fires —
sh-002, sh-003, sh-006 produced provenance-separated answers ("Your files do not cover
that. On the web, …") with real search sources. With the **registered-insight corpus**,
sh-004 shows the first true local+web composition on a real row:

> "From your files, as per the Corpus insights (computed) note: The UAI org chart has 4
> layers. … The largest management span is 4 direct reports (Chancellor Dr. Amara V. Reyes).
> On the web, There is no single university norm. Policies vary: …"

So registering the artifact restores the local half that DOC_DOCWEB then composes with the
web half. sh-002 remains web-only (it genuinely has no local half — honest, not a failure).

## 5. Flag status (all default OFF)

- **`DOC_HARD_RECAP` (+ hard mode) — actively regresses.** Same flags with the RECAP on,
  vs the simpler config (me4zip_hard): hrd-011 3/3→1/3, hrd-009 2/4→1/4, hrd-014 3/7→0/7,
  hrd-006/hrd-012 right→wrong. Root cause: the forced RECAP rejects correct answers (the
  contract stays `open` with `calls: []`, `rejected_answers: 2`, `stop_reason: step_budget`)
  because the loop records `row_count: N` as evidence, not the result values. Fix queued:
  (a) record result values as evidence, (b) mark `met` by code, (c) speak the values.
- **`DOC_DOCWEB` — misroutes pure-local questions to the web** (hrd-012, sh-006 →
  "Your files do not cover that. On the web, …"). Keep OFF by default; ON only for explicit
  web rows (hrd-002..005, sh-002/004).
- **`DOC_RECAP_RELAX` (sf1) — inert.** Sealed hard is effectively identical to no-relax
  (sh-001 +2 sections only), and under V2 the RECAP is bypassed entirely (rows take the
  analysis path). No measured gain.
- **`DOC_TRUST_INSIGHTS` (sf0) — superseded and counterproductive.** With the artifact
  registered it forces all-abstain (it re-routes into the trust path, which still fails).
  Leave OFF.
- **Solid:** `DOC_ANALYZE_V2` + `DOC_CONFLICT` + the simpler config
  (`DOC_SHEET_SQL`/`DOC_SHEET_DATES`/`DOC_AGG_ROUTE`/`DOC_QUOTE_NORM`/`DOC_MULTIFILE`/
  `DOC_LOOP`/`DOC_BRIDGE_HOP`/`DOC_READER_RETRY`), plus the insight-registration fix.

Caveat: all deltas are on small sets (6 sealed rows, 14 hard rows, n=1 per arm) — treat
single-row moves as noise.

## 6. OpenRouter provider routing

`bench_baselines.make_openrouter_doc_request` and `ci_gate.make_openrouter_web` now accept
a `provider` argument; `ci_gate` reads it from `CI_GATE_OR_PROVIDER` (web seam:
`CI_GATE_WEB_OR_PROVIDER`, falling back to `CI_GATE_OR_PROVIDER`). The request pins
`{"provider": {"order": [<provider>], "allow_fallbacks": false}}` so a run is reproducible
on one host. Verified live: `z-ai/glm-5.3-flash` served by `Cohere`, JSON reply, cost
recorded in `usage.cost`.
