# Ticket 360: per-file retrieval cards at pre-parse, indexed as their own FTS field

Branch exp/h360 (this worktree, from v2/main). FREE ONLY: the local Qwen relay
(http://127.0.0.1:18080/v1, Qwen/Qwen3.8-27B) for card generation; no Gemini,
no OpenRouter, no keys. Never read or run anything under eval/multifile/
(sealed). Read first: docs/research/RAG-TECHNIQUES-FABLE-2026-12-03.md (rank 1:
document-side augmentation), docs/tickets/345-query-expansion-hyde.md (the
lesson: query-side extra terms drift), src/voice_agent/rag/dbindex.py
(`_file_ranking`, the v2 switches), src/voice_agent/rag/file_cards.py (the
ingest-time FileCard), scripts/eval_routing.py, scripts/judge_eval.py (the
relay wiring).

## Goal
Routing is the largest failure class (19 of 44 dev failures cite the wrong or
no file; dev R@1 0.732 / R@3 0.841 with routing v2; 10 dev rows never in the
top 10). Ticket 345 (HyDE / query rewrites) was negative because the extra
terms came from the QUERY and drifted. This ticket adds terms that come from
the DOCUMENT: one card per file — real title, aliases, a <= 2-sentence summary,
5-10 spoken-style questions the file answers (the repo's HyPE / document
augmentation idea) — generated once at pre-parse (one cheap model call per
file, cached by sha256), indexed as its own weighted lexical field in the file
ranking. Zero query-time cost.

## Task (as briefed)
1. scripts/gen_file_cards.py: model input = ingest-time title + headings or
   sheet names + first ~3,000 chars of text (column headers for spreadsheets);
   ask for {"title", "aliases", "summary", "questions[5-10]"}; prompt rules:
   only facts stated in the input, no invented numbers/names, questions
   answerable from the file, no file extensions. Backends: qwen (default, the
   free relay; see bench_baselines.py / judge_eval.py) and gemini (refused
   without --max-usd and a key; NOT run). Cache by file sha256 in
   out/cards/<db-stem>.jsonl, parallel workers (start at 4), tolerant JSON
   parse (loads_first), a failed file gets no card and never blocks. Generate
   for corpus25 (25 files) and unsealed500 (482 files, unsealed100 gold files
   first).
2. Index integration behind a flag: `file_cards_v2` table (file, title,
   aliases, summary, questions) or a sidecar; the cards join the lexical file
   ranking as their own weighted field; DbIndex(..., cards_v2=...) / env
   DOC_CARDS_V2, default OFF, byte-identical ranking when off (prove with the
   existing dbindex tests and the eval_routing baseline reproduction). Weight:
   tiny grid 0.5 / 1.0 of the body weight; no tuning on unsealed100.
   scripts/eval_routing.py --cards <jsonl or db>.
3. Measure R@1 / R@3 / R@10 / never-in-top-10 for baseline, v2, cards,
   cards+v2 on dev (82 rows) and unsealed100 (100 rows, unsealed500 DB),
   observation-only on disjoint60 and rep40. Gate (345 gate + R@10):
   unsealed100 R@1 >= +2 pp over the same routing baseline AND dev R@1 not
   lower AND dev R@10 higher AND no set loses > 1 pp R@1. Report rows
   gained/lost with ids; if negative, name the rows the cards pull to the
   wrong file. Also: Qwen tokens per file + a Gemini cost projection for 500
   files at $0.30/M in + $2.50/M out.

## Files
- scripts/gen_file_cards.py (NEW) — the card generator (720 lines with
  docstrings): `load_file_specs` (files table + file_cards card_text + first
  ~3,000 chars of chunk text), `build_user_prompt`, `SYSTEM_PROMPT` (the hard
  rules), `parse_card_reply` (loads_first-style tolerant parse + validation:
  title required, summary capped at 2 sentences, questions capped at 10,
  extensions stripped), `relay_chat` (the free relay, one retry, empty
  content = retryable failure) and `gemini_chat` (OpenRouter, hard cap via
  --max-usd, refused without key), sha256 cache, ThreadPoolExecutor workers,
  8-consecutive-failure abort, `--priority` (gold files first), `--store-db`
  (upsert into the corpus DB's file_cards_v2 table), per-run summary JSON.
- src/voice_agent/rag/dbindex.py (MODIFIED) — `parse_cards_v2` (off / auto /
  jsonl / DB path / numeric weight), `load_cards_from_table`,
  `load_cards_from_jsonl`, `load_card_tokens` (the `<db>.cards.jsonl` sidecar
  for auto), `DbIndex(cards_v2=..., cards_weight=...)` + env DOC_CARDS_V2
  (default off) + the `cards_v2` info property, and the card channel in
  `_file_ranking`: card_hits computed before the no-match early return (a
  card-only match becomes a candidate) and added to file_score at
  cards_weight of the body channel's weight.
- scripts/eval_routing.py (MODIFIED) — `--cards <jsonl or db>` +
  `--cards-weight` (forwarded only when set, the 338 duck-type-double
  convention), payload["cards"] record, the cards line in the markdown report.
- tests/test_file_cards_v2_360.py (NEW) — 15 tests, all offline: JSON handling
  (clean / fenced / trailing text / capped summary / rejections / question
  cap), the sha256 cache (skip finished, retry exactly the failed file),
  failure tolerance (one failure never blocks; 8 consecutive abort with rc 1
  and a safe cache), flag-off byte-identity (table present, every off spec and
  env value), card-only candidate, weight scaling (the card file's score is
  exactly 2x at w=1.0 vs w=0.5), source specs (jsonl / table / auto / numeric
  / missing raises), the --cards CLI end to end (rank None -> 1, payload
  record, weight honoured), --store-db.
- out/cards/{corpus25,unsealed500,disjoint,standin}-corpus.jsonl +
  out/cards/*.summary.json (NEW, gitignored) — the generated cards.
- out/routing/{dev,unsealed100-u100,disjoint60,rep40}-t360-*.json/.md
  (NEW, gitignored) — the 20 measurement runs.
- docs/MMLONGDOC-BENCH.md (MODIFIED) — "Per-file cards (ticket 360)" section
  with all tables, row lists, gate, cost.
- .scratch/t/360.report.md (NEW, gitignored) — the rolling report.

## Execution Log

Status: **DONE — verdict POSITIVE (ADOPT: cards + routing v2, weight 1.0).**
The gate passes; the card field ships OFF by default behind
DOC_CARDS_V2/cards_v2, byte-identical when off.

Stages and commits (exp/h360, explicit paths, no push):

1. e6cb312 — scripts/gen_file_cards.py (stage 1).
2. 8851302 — dbindex card channel + eval_routing --cards + 15 tests (stage 2).
3. (this commit) — measurements + docs (stage 3).

Generation (free Qwen relay, thinking disabled so the token budget is not
eaten by reasoning — the first runs lost ~24% of files to empty
content/thinking-budget and one truncated reply at max_tokens 1024; after
`chat_template_kwargs: {enable_thinking: false}` + max_tokens 2048 + an
empty-content retry, every corpus finished 100% coverage with 0 failures):

| corpus | files | coverage | tokens/file in | tokens/file out |
| --- | --- | --- | --- | --- |
| corpus25 (dev) | 25 | 1.0 | 1106 | 256 |
| unsealed500 | 482 | 1.0 | 1246 | 265 |
| disjoint (obs) | 46 | 1.0 | 893 | 229 |
| standin (obs) | 370 | 1.0 | 1316 | 271 |

Card quality checks: 5-10 questions per card (mode 8), no file-extension
leaks in any field (0 of 923), aliases distinct from the title.

Note on the cache convention: the ticket's `out/cards/<db-stem>.jsonl`
collided here (every corpus DB is named corpus.db), so the default is
`out/cards/<parent>-<stem>.jsonl` (e.g. corpus25-corpus.jsonl). One
unsealed run had to be killed and its cache split by sha256 (296 lines
salvaged, 0 re-worked).

Stage 2 verification:
- Flag-off byte-identity: all 82 dev questions ranked identically with and
  without the cards table present (no flag); every off spec (None/False/"0"/
  "off") and env value ("", "0", "off") pinned in tests.
- Baseline reproduction: t360-base reproduces ticket 338/345 baseline runs
  EXACTLY on dev (0.720/.793/.878, 10 not-in-top-10), unsealed100
  (0.910/.960/.990), disjoint60 (0.600/.620/.620) and rep40
  (0.550/.800/.900). t360-v2 reproduces dev-v2, u100-v2 and
  disjoint60-v2-final exactly. Exception (pre-existing, not this ticket):
  rep40-v2-final (0.500, written 2026-12-02 during the 339 tuning) does not
  reproduce under the current constants (0.550 = baseline) — 339 tuning-state
  drift; the base run through the same code path reproduces exactly.
- tests: tests/test_file_cards_v2_360.py 15/15; regression subset
  (tests/rag/test_dbindex.py, test_routing_v2_339.py, test_eval_routing_338.py,
  test_eval_routing_345.py, tests/rag/test_file_cards.py) 113+15 passed after
  the eval_routing kwargs fix (the 338 duck-type _FakeDbIndex needs kwargs
  forwarded only when set — restored). ruff check + ruff format clean.

Stage 3 measurements (R@1 / R@3 / R@10 / never-in-top-10; see
docs/MMLONGDOC-BENCH.md for the full tables):

| set (n) | baseline | v2 | cards w1 | cards+v2 w1 | cards05 | cards05+v2 |
| --- | --- | --- | --- | --- | --- | --- |
| dev (82) | .720/.793/.878/10 | .732/.841/.878/10 | .720/.817/.890/9 | .732/.841/.890/9 | .720/.805/.890/9 | .732/.841/.890/9 |
| unsealed100 (100) | .910/.960/.990/1 | .950/1.0/1.0/0 | .960/.980/.990/1 | .970/1.0/1.0/0 | .920/.980/.990/1 | .980/1.0/1.0/0 |
| disjoint60 (50, obs) | .600/.620/.620/19 | .600/.620/.620/19 | .580/.620/.680/16 | .600/.620/.640/18 | - | - |
| rep40 (20, obs) | .550/.800/.900/2 | .550/.800/.900/2 | .600/.850/.950/1 | .600/.850/.950/1 | - | - |

Gate (adopt config: cards + v2, weight 1.0, tuned on dev only):
- unsealed100 R@1 0.950 -> 0.970 = +2.0 pp over the same (v2) baseline: PASS
  (bare cards vs bare baseline: 0.910 -> 0.960 = +5.0 pp).
- dev R@1 not lower: 0.732 = 0.732: PASS.
- dev R@10 higher: 0.878 -> 0.890: PASS.
- no set loses > 1 pp R@1: disjoint60 0.600 -> 0.600 (0 pp), rep40
  0.550 -> 0.600 (+5 pp): PASS. (Bare cards w1 loses 2 pp on observation-only
  disjoint60 — 1 of 50 rows — which is why the adoptable config is cards+v2.)

Rows moved (ids):
- unsealed100, cards vs base: R@1 gained ur-010, ur-021, ur-035, ur-041,
  ur-043; lost none.
- unsealed100, cards+v2 vs v2: gained ur-021, ur-035, ur-041; lost ur-088
  ("On my Huawei phone, how do I move text from Notepad into a text
  message?"): the HONOR Watch GS Pro guide (card summary: "published by
  Huawei Technologies") took rank 1 from the gold nova y70 user guide
  (rank 2). The one loss class: brand tokens in a card pulling the sibling
  device's guide. Fix would be to stop the card channel from double-counting
  brand/company tokens already saturated in the corpus (or weight brand
  tokens down), but at 1 row it is not worth it now.
- dev: R@1 unchanged in every config; every card config pulls q0933
  ("who is the presenter of this slide?") into the top 10 (never-in-top-10
  10 -> 9) — a deictic slide question the body match never found; the card's
  question list ("Who presented this deck?...") is exactly the channel that
  catches it.
- disjoint60, cards vs base: lost q0680 at R@1; gained q0403, q0649, q0727 at
  R@10. cards+v2: no R@1 loss; gained q0649 at R@10.
- rep40, cards (both weights): gained rep-001, rep-027 at R@1 (was rank 2),
  lost rep-038 at R@1 (gold Anders_Grubb.docx -> rank 2, top1 the same
  person's wiki/A/Anders_Grubb.html — the html card's fuller bio summary
  wins); gained rep-036 at R@10.

Cost: 923 files carded, 1,155,881 in + 244,977 out relay tokens (free).
Gemini projection for 500 files at $0.30/M in + $2.50/M out using the
unsealed500 per-file means (1246 in / 265 out): 0.623 M in + 0.1325 M out =
$0.187 + $0.331 = **$0.52** (< $1.10 at 2x). The owner can approve a paid
Gemini carding pass of the 500-file corpus for roughly $0.50-1.10; the Qwen
cards are usable as-is (this ticket measured on them).

Follow-ups (not done here): re-carding after corpus rebuilds is automatic
(sha256 cache; changed files are re-carded, others skipped); a production
wiring would run the generator at ingest or in a `make cards` target; the
brand-token loss class (ur-088, rep-038) if it grows on larger sets.
