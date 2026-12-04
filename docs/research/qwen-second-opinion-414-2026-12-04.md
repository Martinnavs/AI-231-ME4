# Second Opinion: is neon's plan to replace DOC_ANALYZE (407c) with DOC_ANALYZE_V2 sound? (2026-12-04)

Reviewed: `docs/research/neon-hard-questions-2026-12-04.md` (302 lines). Method: re-read every cited
artifact in-repo (traces in `docs/research/hard-measure-413/`, `pipeline/src/voice_pipeline/{doc_analyze,
doc_reader,doc_loop,intent_parser,agent_server}.py`, `src/voice_agent/rag/sheet_sql.py`,
`scripts/ci_gate.py`, `eval/me4zip_sealed_hard/{questions.jsonl,REVALIDATION.md}`,
`eval/me4zip_probe/questions_hard.jsonl`, `eval/me3_general/questions.jsonl`,
`docs/tickets/411a-flowchart-edges.md`). Did not open `out/`, `eval/final_holdout/`,
`eval/me4zip_sealed/`, `eval/me4zip_sealed_all/`. Line references below are mine unless marked "(report cites X)".

## Verdict

**SURVIVES WITH CHANGES.** The diagnosis is essentially all CONFIRMED against code and traces; deleting
407c is the right call; the ReWOO-shaped replacement (fixed LLM calls + deterministic primitives +
abstain-by-default + number-traceability gate, flag default OFF) is the right architecture for a Pi 4 / 15 s /
27B-local-model box. But the plan as written has one structural over-reach (the LLM planner as PRIMARY router),
one unmeasured critical assumption (Pi-4 latency of a 700-token local synthesis), one missing input producer
(PDF/DOCX table parsing for sh-003/sh-006 items), one non-discriminating acceptance set (current 41 me3 rows),
one underspecified faithfulness gate (derivation/range tolerance too narrow vs the real golden answers), and
internal arithmetic errors in the capability counts. All fixable without changing the ship order.

---

## 1. Verification of the report's diagnosis (sections 1.1 + Executive Verdict)

| # | Report claim | Verdict | Evidence (mine) |
|---|---|---|---|
| 1.1a | `doc_analyze` unconditionally runs `_plan_and_run_sql()` FIRST whenever `sheets_db` exists, even for non-spreadsheet questions | CONFIRMED | `doc_analyze.py:1013-1025` — the only gate is `sheets_db is not None`; no question-relevance check anywhere before `_plan_and_run_sql` |
| 1.1b | `load_sheet_cards` orders `ORDER BY table_name`, so 7-11 `categories`/`cycle_count` are always indices 0/1 | CONFIRMED | `sheet_sql.py:1194-1197` (exact); table-name prefixes from traces (`hard-an15.questions_run.jsonl:1` `t_7_11_store_inventory_v2_no_circular_refs__inventory`) |
| 1.1c | `_scope_tables` falls back to ALL cards on 0 matches (sh-003/sh-005) or all-matches (hrd-001); matches all 7-Eleven sheets on sh-006 | CONFIRMED | `doc_analyze.py:250-261` (fallback at 259-261); sh-006 wording "the biggest Luzon 7-Eleven" hits the `"7 eleven"` phrase alias at `doc_analyze.py:242-243` |
| 1.1d | `target_cards = scoped[:max_tables]` (cap 3) blindly slices the first tables; never reaches 7-11 Inventory or Mighty Mart | CONFIRMED (mechanism); PARTLY (the report's named 3rd sheet "Deliveries" is unverifiable — `.sheets.db` is under sealed `out/`) | `doc_analyze.py:376-377`; traces show only Categories + Cycle Count clauses spoken on all four canned rows |
| 1.1e | Step 1 emits `COUNT(*)/SUM(...)` at FRONT of clauses; 45-word headline fills greedily from index 0; diagram (1039) / cross-file (1051) clauses silently truncated | CONFIRMED (mechanism) | `doc_analyze.py:398-431` (step 1), `945-984` greedy fill (loop 964-979), `1027-1051` (later clauses appended last). Spoken text on canned rows is 37 words over exactly 2 clauses — a 3rd ~21-word clause cannot fit (`_build_bounded_headline` `break`s at `doc_analyze.py:977-978`). Whether the graph clause was computed for sh-003 specifically depends on `out/` context (not openable); the drop-on-cap behavior is code-verified |
| 1.1f | No question decomposition; step 2 only joins `target_cards[0]`x`[1]` and requires IDENTICAL key column names; Categories/Cycle Count share none; step 3 finds no reorder/expiry columns on those sheets | CONFIRMED | `doc_analyze.py:434-492` (join), `440` (`k_a["column"] == k_b["column"]`), `495-533` (step 3 column pickers). `hrd-an45.questions_run.jsonl:1`: 0.896 s, `calls: 0`, zero Mighty Mart data, rubric 0/6 |
| 1.1g | Hidden double-bug: bogus 7-Eleven citation pollutes `step0.sources` → `agg_forced=True` → sh-003/sh-005 burn 8-9 s in `doc_loop` (4 Qwen calls), fail, and the loop failure REVERTS to step0's canned sentence | CONFIRMED | `doc_reader.py:908-918` (`cited_files` merged into `sources`, `DocResult("accepted")`, `calls=0`); `doc_loop.py:650-656` (`agg_forced` incl. `any(str(src) in sheet_rel_keys for src in step0.sources)`); cue regex `\bleast\b`/`\bmost\b` at `intent_parser.py:601-605` (report cites 593-597 — line refs off by ~8, substance right); traces `hard-an15.questions_run.jsonl:2-3` (`loop_s` 9.279/7.379, `calls: 4`, `step_budget`/`unverified_answer`) and an45 (8.058/7.437); `_stop` returns `step0` verbatim at `doc_loop.py:846-853`. Note `step0_missed` is False for doc_analyze results (`quote_found` default None, `ask_documents.py:127`; `doc_loop.py:414-422`) — so the loop entry is AGG_FORCED, not miss-based, exactly as the report says |
| 1.1h | sh-001 bypasses `doc_analyze` (`is_open_ended` False), step 0 missed, loop repeats the identical 7-Eleven `LIMIT 25` dump 3x because `doc_loop` has no SQL dedup (calc does), and `no_progress_streak` resets on every successful SQL call; abstains in every run; at 45 s it reaches step 4 and honestly returns `none` | CONFIRMED | `is_open_ended` False by code trace: no `compare/recommend`, `which…should` requires `which` not `what` (`doc_analyze.py:34-43`), no `across both stores` (`45-55`), 1 `?`, 1 ask-clause (`150-187`). No dedup in the sql branch `doc_loop.py:1199-1231`, `no_progress_streak = 0` at `1217`; calc dedup at `1234` (report says 1233). `hard-an15/an45.questions_run.jsonl:1`: 3 byte-identical queries; `hard-off15`: 2; an45 `stop_reason: unverified_answer`, `loop_steps: 4`; an15 `wall_clock` |
| 1.1i | On sh-003, Qwen literally forged `SELECT 'longest_chain', 'MT111->…'` via the `sql` tool | CONFIRMED | `hard-an15.replies.jsonl:8` |
| 1.1j | Web rows (`sh-002`, `sh-004`, `hrd-002..005`) NEVER run in `ci_gate`: unconditional pre-`ask_fn` filter even with `DOC_DOCWEB=1`/`web=` provided; no CLI flag to wire web; `doc_analyze.py` has zero web support | CONFIRMED | `ci_gate.py:3130-3134` (unconditional skip), `_is_web_row` `2420-2427`; `ci_gate.py:2844` (`web=None` default) and no `add_argument` for web anywhere in the CLI; `doc_analyze.py` read in full — no web code |
| 1.1k | `hard-off15` abstains on sh-003/005/006 because `LOOP_SYSTEM` forbids own knowledge and requires verbatim quotes; Qwen complies | CONFIRMED | `doc_loop.py:229-238` ("Never use your own knowledge… reply status 'none'"); `hard-off15.replies.jsonl:6-7,12,16-17` (honest none with correct data, e.g. sh-006 reply lists 28 SKUs/66 expired/247 near-expiry yet refuses the day-plan) |
| 1.1l | Footgun 1: production `agent_server` calls `read_documents` WITHOUT `sheets_db`/`file_cards`; only `ci_gate` passes them | CONFIRMED, with one nuance | `agent_server.py:1047-1058` (no such kwargs); `ci_gate.py:3001-3006` (passes them). Nuance: `doc_reader.py:893` falls back to env `VOICE_AGENT_SHEETS_DB`, which NO file in the repo sets — so "dead code" is correct by default, but the 7-Eleven `COUNT/SUM` headline specifically needs that env var in production; with only `file_context`, 407c can at most emit diagram/cross-file sections |
| 1.1m | Footgun 2: pre-reader hook hijacks ME3 general questions (compare/recommend/best cues) with 0 model calls, reading 7-Eleven totals aloud | PARTLY | Mechanism CONFIRMED: hook fires before any relevance/intent check at `doc_reader.py:1995-2009`, cues at `doc_analyze.py:34-43`, `DocResult(calls=0)` (`doc_reader.py:919`). But (a) `best` only exists inside `which … best` (`doc_analyze.py:41`) — the report's cue list overstates; (b) I read all 41 `eval/me3_general/questions.jsonl` questions: ZERO contain `compare/comparison/recommend/assess/rank/day by day/which…should/best`, none has ≥2 `?`, none has ≥2 ask-clauses — the current set cannot trigger `is_open_ended` at all, so no hijack is demonstrated anywhere in the repo and the proposed "0/41 hijacked" acceptance criterion is non-discriminating (it passes even with the buggy cue) |
| 1.1n | "45 s budget changes nothing" | CONFIRMED | `hard-an45` vs `hard-an15`: identical canned sentences; sh-003 8.538 s vs 9.827 s (both 0/8), sh-006 0.633 s vs 0.511 s (both 0/9) |
| 1.1o | 63.2% (48/76) of rubric items are deterministic local computations; 4 of 6 sealed_hard rows + hrd-001 fully local | CONFIRMED | Class totals from the report's own table: 16+14+11+7 = 48/76; item counts reconciled against the golden rubrics in `REVALIDATION.md` (11+6+8+9+9+9 = 52) and `questions_hard.jsonl` (6+4+5+5+4 = 24) = 76; only sh-002/sh-004 carry web items |
| 1.1p | "only 15.8% (12/76) need the web seam" | WRONG (internally inconsistent) | The report's own table says 9/76 (11.8%) web PRIMARY and 17/76 (22.4%) touching (pri or sec). My independent recount of the secondary-`+e` marks: sh-002 {#1,#4,#5}, sh-004 {#6,#7,#8}, hrd-002 {#2,#3,#4}, hrd-003 {#2,#3,#4,#5}, hrd-004 {#2,#3,#4,#5}, hrd-005 {#2} = **18/76 (23.7%)**. 12 matches neither figure. Consequence (small): the web surface is a bit larger than the executive claims, not smaller |
| 1.1q | 411-A "now achieves 38/38 edges (flowchart p.2) and 21/21 (org chart)" | PARTLY | Figures ARE in repo: `docs/tickets/411a-flowchart-edges.md:4` ("prototype = TP 38 / FP 0 / FN 0; org chart 22 nodes / 21 directed edges"), `pdf_diagram_v2.py` + `tests/test_pdf_diagram_v2_411.py` exist. But these are NEON'S PROTOTYPE measurements being productionized by ticket 411-A — "now achieves" overstates production status. Also 411-A's own quality note (neon-flowchart-edges doc, "Quality-first routing") says prerequisite questions should prefer the **tabular curriculum text** — which is precisely the table the 414 plan never builds (see G1) |
| 1.1r | Scorer: `verdict="right"` only at 1.0; all-numbers-only matching gives false positives on coincidence; `must_not` traps completely ignored; evaluating only `spoken` vs an 11-item rubric guarantees <0.30 | CONFIRMED | `ci_gate.py:2130` (verdict iff `met == total`); `2113-2114` (`is_met = all(n in ans_nums for n in crit_nums)` — any digit anywhere in the answer); `must_not` appears NOWHERE in `ci_gate.py` (grep 0 hits); scorer input is `spoken` only (`ci_gate.py:2162-2164`, `2215-2216`) — `analysis_sections` (stuffed in `DocResult.__dict__`, `doc_reader.py:921`) is invisible to the rubric. Nuance: `must_not` fields exist in `eval/me4zip_sealed_hard/questions.jsonl` and `eval/golden/*` but NOT in `eval/me4zip_probe/questions_hard.jsonl` (grep 0 hits) — 414g's Stage-A must_not check is a no-op on all hrd rows until the probe file gets must_not |
| 1.1s | Expiry-Status column T is broken (text-vs-date comparison → all 313 "Critical"); buckets must be computed from date arithmetic | CONFIRMED | `REVALIDATION.md:19-20` (exact) |
| 1.1t | Executive: canned sentence scores "0/8 and 0/9" | PARTLY | Actual: sh-003 0/8, sh-005 0/9, sh-006 0/9, **hrd-001 0/6** — the §1.1 table has all four right; the executive line drops the 0/6 |

Net: every load-bearing mechanism in the diagnosis reproduced from code + traces. Errors found are
presentation-grade: the web-percentage (12/76), one omitted 0/6, two line-number drifts
(`intent_parser` 593-597→601-605, `doc_loop` 1233→1234), "Deliveries" as a named 3rd sheet (unverifiable),
and the 411-A "now achieves" overstatement.

---

## 2. Spot check of the capability classification (6 must_do items)

Items 1-3 from `eval/me4zip_sealed_hard/questions.jsonl` (rubric text cross-checked against the golden
rubrics in `REVALIDATION.md` and the `unmet:` snippets in `*.questions_run.jsonl`), 4 from
`eval/me4zip_probe/questions_hard.jsonl`.

| # | must_do (verbatim, abridged) | Report class | My class | Report's primitive | Right? |
|---|---|---|---|---|---|
| S1 | sh-001 #1: "7-Eleven has 28 SKUs at or below reorder point (27 Reorder + Alaska 500ml at zero)" | (a) | (a) | `table_rollup` (414a) | YES — single-table filtered count + named-entity list. Acceptance #3 (ignore broken `expiry_status`, compute `qty <= reorder_pt`) is exactly right given `REVALIDATION.md:19-20` |
| S2 | sh-001 #9: "Proposes Nestle Choco Cup 150ml as a viable transfer: MM 8 u (≈3 d), SE 31 u (≈30 d), both batches expire mid-2027" | (b) | (b) | `table_compare_join` entity-level transfer check (414b) | YES — this is the exact "entity-level transfer/lookup check on both sides" the spec calls for. Caveat: "mid-2027" is a RANGE phrase — the faithfulness gate's date handling (§4.2 B2 of this review) must tolerate ranges or it will drop a correct bullet |
| S3 | sh-003 #1: "Gives the longest prerequisite chain as 8 courses in order: MT 111, AI 102, … AI 406" | (c) | (c) | `graph_analyze` (414c) | CLASS right, PRIMITIVE under-specified: the authoritative source is the curriculum PDF **table** (51 rows: code/units/prereq/semester), not flowchart edges — `REVALIDATION.md:100` ("arrows not enumerated; table is the authority"), and 411-A's own note says prefer the tabular text. 414c's fixture (synthetic prereq table) and acceptance do NOT cover PDF-table parsing → the item is unanswerable by 414c as scoped (gap G1) |
| S4 | sh-005 #7: "Notes that 6 In Transit POs are past their expected delivery date" | (a) | **(d)** | report's (a) → `table_rollup` | LABEL wrong: this is a date invariant (`expected_date < report_date`, status In Transit) over Deliveries vs the report date — a `conflict_and_anomaly_scan` (414d) check, not a single aggregate. The (d) primitive is the right producer either way, so the class mislabel costs nothing operationally but shows the classification pass was not line-by-line. (Correspondingly, sh-005 #8 "45/14 discontinued-with-stock" marked (b) is defensible as a cross-store comparison of two rollups.) |
| S5 | sh-006 #1: "Identifies the branch as 7-Eleven San Juan Corner [PHB-5524] … a 220 sqm flagship open 24/7" | (a) | (a) only via DOCX-table-as-table | `table_rollup` lookup (414a) | STRETCH: the data sits in `7-11_Branch_Directory.docx` profile 007 / quick-reference table (`questions.jsonl` file evidence; `REVALIDATION.md:205`), not in `.sheets.db`. A 414a-only `table_rollup` cannot produce it; it needs `DOC_DOCX_TABLES_SQL` (414d) or a prose-card path. The 414a ticket's expected gain "sh-006 0/9 → 5/9" silently assumes this dependency — state it explicitly |
| S6 | hrd-002 #1: "identifies AI 301 as 3 units with prerequisite AI 203 and that AI 305 builds on it" | (c) | (c)/(a)+edge | `graph_analyze` over (code, prereq, units) table (414c) | YES class + primitive, with the same G1 dependency: units + prereq come from the curriculum PDF table, not the org-chart/flowchart edge extractor |

Score: 4/6 fully right; 1 mislabeled (S4, harmless); 2 right-class with an unscoped input producer (S3, S6) and
1 right-class with a hidden cross-ticket dependency (S5). The headline "63% deterministic" survives this spot
check, but the 414a/414c/414d scope boundaries must be fixed to match.

---

## 3. Judging the replacement design (Pi 4, 15 s, Qwen-27B-class local + Flash-Lite)

### 3.1 What is right (keep)

- **Deletion of 407c is correct.** It is 0/44 rubric items on the rows it touches, converts honest abstains
  into confident wrong answers (worse than off), and cannot be patched: no decomposition (1.1f), alphabetical
  slicing (1.1b/d), greedy headline cap that silently drops the only relevant clauses (1.1e), source pollution
  that force-enters the loop (1.1g). The code is a fixed 3-phase script (`doc_analyze.py:987-1069`).
- **Fixed-2-call ReWOO shape over ReAct** is the right call for 15 s: the measured loop burns 4-5 calls
  (~1.2-2.3 s each on the measurement host) and loops on duplicate SQL (1.1h); a bounded call count plus
  free exact primitives is the only shape that fits with failover headroom.
- **Abstain-by-default + number traceability gate** targets the exact failure that made 407c harmful
  (confident irrelevant numbers). Zero-LLM deterministic verification is the only verifier that fits Pi 4 RAM.
- **Default-OFF flags + byte-identical-when-off** matches this repo's hard-won discipline (366/367/380/386/406/412 all follow it).
- **Slice order** (delete+guard+rollup → join → graph → conflict+DOCX → web → notices → scorer) is sound:
  each slice is independently measurable on the existing harness.
- **Scorer diagnosis** is right and the two-surface fix (headline vs spoken+sections) is necessary (§1 1.1r).

### 3.2 What is over-engineered / what will break in practice

- **B1 — The LLM planner as PRIMARY router is the weakest link, and the repo's own trace proves it.**
  407c's core failure was a ROUTING failure (right data in the corpus, wrong tables chosen). Replacing a
  deterministic wrong router with a 27B model asked to emit ≤5 typed steps with table/column binding is a
  larger ask than that model's demonstrated reliability: on sh-003 it already forged
  `SELECT 'longest_chain', 'MT111->…'` as a SQL query (`hard-an15.replies.jsonl:8`). Schema validation
  (report §4.2) stops crashes and unknown identifiers, not wrong-but-valid choices — the planner can
  confidently pick `categories` for a curriculum question and the pipeline will happily roll up Categories,
  i.e. reproduce 407c's signature failure with an extra 2-4 s of latency. Small-model JSON plan reliability
  is asserted ("LOW thinking, ≤512 out tok"), never measured in the plan.
- **B2 — The faithfulness gate as specified will false-reject correct answers.** The golden answers are full
  of values that are neither in a primitive output set nor 1-step derivations: "median gap about -3.4%" (needs
  the primitive to EMIT the median), "margin falls to ~27.9%" (2-step: weighted margin then apply inflation),
  "469 of 1,116" (depends on the inflation rate the answer cites — `REVALIDATION.md:68` even says the rubric
  must accept the count consistent with the cited rate), "about PHP 106,618" (rounding — the report's
  `max(0.5% rel, 0.5 abs)` tolerance handles it), "both batches expire mid-2027" (worded RANGE, no primitive
  emits "mid-2027"). If primitives don't emit medians/gaps/weighted-averages/date-buckets and the gate doesn't
  whitelist a defined 2-step operation set + range expressions, the gate abstains on sh-002-type rows and the
  0/9 pattern survives in new clothing.
- **B3 — The 15 s budget claim is unmeasured on the Pi 4.** p50 ~5-7 s / p95 ≤11 s is asserted for "Pi 4 +
  Qwen / Flash-Lite" with no measurement anywhere in the repo. The traces' loop calls run 1.2-2.3 s each on an
  UNSTATED host (`MEASUREMENTS.md` says only "local Qwen"). A 700-output-token synthesis at 27B on Pi 4
  plausibly costs 5-10 s by itself. The plan has a deterministic fallback headline (§4.4) but never wires it to
  a wall-clock deadline. On a Pi 4 this is the difference between "fits" and "times out mid-turn".
- **B4 — The measurement plan lags the feature it should be measuring.** Every ticket in 414a-414f reports
  expected rubric gains ("sh-006 0/9 → 5/9"), but the scorer only grades `spoken` (`ci_gate.py:2162-2164`) and
  verdicts "wrong" until 76/76 (`ci_gate.py:2130`) — the sections where 80% of the value lands are invisible,
  and the honest scorer (414g) ships LAST. Between now and 414g the only progress signal is the `rubric met
  X/Y` reason string.
- **B5 — No semantic decoy defense.** The gate verifies that numbers TRACE, not that the answer is right:
  "7-Eleven employs 18 people" (staff=18, branch profile) is fully traceable and fully wrong; restating the
  workbook's false "biggest branch" claim is traceable too. Today's lane defends decoys with verbatim-quote
  verification (`doc_loop.py:229-238` contract; per-file quote checks in `doc_reader.py` finalize path) plus
  "never guess". The new synthesizer has NO quote requirement at all, and the must_not trap checks that would
  catch invented SRPs / expired-Bounty-Ube transfers are deferred to 414g — i.e. the one defense that matters
  for "never a confident wrong answer" arrives after four feature tickets.
- **B6 — Arithmetic carelessness** (§1 1.1p, 1.1t, line refs): the plan's headline stats are 95% right but the
  web figure is wrong in BOTH the executive and the table, and 414a's whole justification rests on the
  classification table. Fix before dispatch.

### 3.3 What is missing

- **G1 — No producer for PDF/DOCX tables.** sh-003's (a) items (#6-8: heaviest semester 21 units, last
  semester 15 units, totals 152/51) and its prerequisite edges require (course, units, semester, prereq)
  rows parsed from `BS_Applied_Intelligence_Curriculum.pdf`; sh-005/sh-006's top items need the DOCX
  quick-reference table + profiles. 414c's graph_analyze accepts "(entity_code, prerequisite/parent) columns"
  from "PDF/DOCX tables" but NO ticket builds the PDF/DOCX table extractor, and 414c's non-goals exclude
  `pdf_diagram_v2` (which is EDGE extraction anyway — 411-A). This is a real scope hole, not a detail.
- **G2 — The ME3 acceptance set is non-discriminating** (§1 1.1m): 0/41 current questions can trigger
  `is_open_ended`. "0/41 hijacked" proves nothing about Gate 0.
- **G3 — No Pi-4 latency acceptance or deadline-wired degradation** (B3).
- **G4 — No derivation/range tolerance table for the gate** (B2).
- **G5 — No must_not / semantic-trap measurement before 414g** (B5).
- **G6 — Source pollution is worked around, not fixed.** 414a adds `analysis_verified` to bypass `agg_forced`,
  but `doc_analyze` still injects synthetic `cited_files` into `step0.sources` (`doc_reader.py:908-918`), which
  also feeds `has_local_half` (`doc_loop.py:664-666`) and loop eligibility. Keep analysis sources in a separate
  field.

### 3.4 A simpler design that captures most of the gain

My recommendation: **deterministic cue router + same primitive battery + ONE LLM call (synthesizer) + the
same gate.** All 11 rows are lexically cue-able (verified against the actual wording):

- reorder/pull/first → rollup (+ compare-join once 414b lands): sh-001
- prices/cheaper/raise/compare stores + external rate → join + web: sh-002, hrd-001, hrd-003
- chain/critical path/least afford to fail/longest → graph over prereq table: sh-003
- layers/span/org chart/overloaded + norms → graph-tree + web: sh-004, hrd-005
- disagree/suspicious/conflict/biggest-claim → conflict scan: sh-005
- day by day/first week/plan → rollup + conflict + plan skeleton: sh-006
- analogous/other universities/SRP/current → web + local lookup: hrd-002, hrd-004

Consequences: (i) halve LLM latency and the whole B1 risk surface — routing is unit-testable in `pytest`
with zero model; (ii) the planner LLM call survives as an OPT-IN FALLBACK for cue-negative but open-ended
questions (flag, A/B-measurable) — the report's planner then only does what a small model does reliably
(confirm/abstain on a small enum); (iii) nothing the report promised is lost — every primitive, the gate,
the notices, and the ticket order are unchanged. If the team refuses the demotion, the fallback position is:
planner output restricted to a closed 7-class enum + ≤2 tables from a pre-ranked candidate list (no free
column binding), with class-agreement ≥90% on the 11 rows + ≥20 decoys on BOTH Qwen and Flash-Lite as a hard
414a acceptance (currently: no such criterion).

---

## 4. Risks to existing paths — does Gate 0 actually protect them?

- **Single-fact path:** Gate 0 (open-ended cue False → unchanged lane, 0 ms) protects it as designed; the
  residual risk is cue FALSE POSITIVES on multi-clause single-fact questions ("How many X, and what are their
  names?") — low, and the primitives answer those better than today anyway. REQUIRE: with the flag ON, the
  golden single-fact tier shows **0 right→wrong** (the report's flag-ON measurement line says "golden (0
  reg)" — make that an explicit, checked number, not a column note).
- **Decoys that must stay refused:** Gate 0 does NOT protect these — an unanswerable doc question with an
  open-ended cue and a corpus entity hit enters the pipeline, and the gate (B5) cannot distinguish
  traceable-but-wrong. Current protection is quote verification + never-guess; the new lane removes quotes.
  REQUIRE: (i) synthesizer keeps 1-2 verbatim values-as-quotes from primitive rows (reconstructable in code);
  (ii) an offline $0 must_not grep over saved new-lane outputs from 414a (sh rows have must_not fields; hrd
  rows don't — add them to the probe file first); (iii) all `unanswerable: true` rows in every measured tier
  stay refused with the flag ON — not just me3_general.
- **ME3 general:** Gate 0's shape (corpus grounding + general-intent veto + planner abstain) is right, but the
  grounding floor as specified — "at least 1 non-stopword lexical/schema/entity match against the corpus
  catalog" — is far too weak: the me4 corpus is 7-Eleven/Mighty-Mart/curriculum/org-chart, so almost any
  question mentioning a store, university, or "files" passes, leaving planner abstention as the only wall.
  Tighten to ENTITY/SCHEMA-level match or an explicit doc-reference cue ("my files", "both stores", "this
  curriculum"). Production exposure is also more limited than the report implies: `read_documents` is only
  reached on doc-routed turns, and the SQL half needs the never-set `VOICE_AGENT_SHEETS_DB` (§1 1.1l).
- **What 414a must prove before it may land (in addition to the report's own ACs):**
  1. Flag OFF (and legacy `DOC_ANALYZE=1` as a no-op): byte-identical traces on golden + me3 + the 4 hard rows.
  2. Flag ON: 0 right→wrong on golden single-fact; 0 newly-answered unanswerable rows in all measured tiers;
     0/41 me3 AND ≥15 NEW cue-positive decoys (≥10 with zero corpus hit — "Compare Python and Rust and
     recommend which to learn first"; ≥5 corpus-entity-hit but file-unanswerable — "How much does a 7-Eleven
     franchise cost versus a Mighty Mart franchise, and which should I buy?") all refuse/fall through.
  3. Zero canned-sentence rows: no `questions_run` row contains the 7-Eleven Categories prefix when the flag is ON.
  4. Live faithfulness check: injected-fabrication fixture (a `999` figure) is dropped; headline-level
     fabrication abstains; AND the false-rejection budget: with stubbed perfect primitive outputs, 0 of the
     REVALIDATION-confirmed figures get rejected.
  5. Latency on a Pi 4 (or a declared stand-in with the conversion stated): end-to-end p50/p95 with the
     budget breakdown (router/planner ≤3 s, primitives ≤0.5 s, synthesis ≤5 s, gate ≤0.01 s) and the
     deadline-wired degradation path exercised.
  6. SQL dedup: normalized comparison documented (whitespace-collapsed full statement; string literals NOT
     folded — else legitimate different queries dedupe wrongly); nudge-once/stop-on-2nd; sh-001 re-run shows
     ≤2 identical queries and still an honest abstain; unit test for a two-queries-differing-by-literal pair.
  7. `analysis_verified` bypass unit test + `step0.sources` no longer polluted (separate `analysis_sources`).
  8. Planner (if kept): class-agreement criterion per §3.4, on both models.

---

## 5. Required changes to ticket 414a (and deferrals)

1. **Demote the LLM planner.** 414a's router is the deterministic cue classifier (7 classes, unit-tested on
   the 11 rows + decoys). The LLM planner ships only as an opt-in A/B fallback behind a flag — OR, if kept
   primary, its output is a closed class enum + ≤2 pre-ranked table candidates, and class-agreement ≥90% on
   11 rows + ≥20 decoys on Qwen AND Flash-Lite becomes a hard 414a acceptance.
2. **Tighten Gate 0.** Entity/schema-level grounding (not any non-stopword word); general-intent veto via the
   existing rule-based intent kinds (weather/time/device/fun/math/define), not a keyword list. AC: 0/41
   current me3 + the ≥15 new cue-positive decoys of §4.2 — all refuse/fall through, flag ON.
3. **Faithfulness gate tolerance table.** Primitives MUST emit medians, gap distributions, weighted averages,
   date buckets, top-K entity rows. Gate whitelist: rounding to ≤2 significant figures; 1-step ops; a
   defined 2-step set (ratio of aggregates, percentage points, differences, `1 - (1+x)*a/b`-style margin
   restatement); date RANGE phrases ("mid-2027", "within 7 days") mapped to emitted buckets. AC: 0
   false-rejections of REVALIDATION-confirmed figures with stubbed primitives; fabricated-figure fixture
   still dropped/abstained.
4. **Measurement honesty from ticket 1.** Record `analysis_sections` + `faithfulness_dropped` in
   `questions_run.jsonl` (the report already says this — make it load-bearing): 414a's pass/fail keys on
   `rubric_met` counts from the reason string and offline rescore of saved sections; run the $0 must_not grep
   now (move 414g Stage A's must_not + numeric co-occurrence checks forward into 414a's offline measurement;
   keep the full two-stage scorer in 414g). Add `must_not` fields to `eval/me4zip_probe/questions_hard.jsonl`
   (they exist for the sh rows; the hrd rows have none).
5. **Fix the scope holes.** 414c gains a "PDF/DOCX table → (code, prereq, units, semester)" producer with a
   REAL-curriculum acceptance (longest chain 8/MT111→AI406, heaviest semester 21 units, totals 152/51 — the
   REVALIDATION values, synthetic fixtures alone are not sufficient); 414a's expected gains for sh-005/sh-006
   state explicitly which items wait on 414d's `DOC_DOCX_TABLES_SQL`.
6. **Pi-4 latency AC + degradation.** Per §4.5: measured p50/p95 on Pi 4 (or declared stand-in), deadline-
   wired fallback headline rendered from primitive outputs when synthesis overruns; no partial fabrication.
7. **SQL dedup details + source hygiene.** Per §4.6-4.7: documented normalization, nudge/stop semantics,
   literal-sensitivity test; analysis sources in a separate field, `agg_forced` bypass via
   `analysis_verified`, unit tests.
8. **Flag discipline.** Delete module + hook; `DOC_ANALYZE=1` legacy env stays a documented no-op for one
   release; AC includes byte-identical traces with `DOC_ANALYZE=1 DOC_ANALYZE_V2=0` vs both unset (re-run
   golden + me3 + hard rows and diff), plus flag-ON golden 0-right→wrong.
9. **Fix the report's numbers before dispatch** (12/76 web → 9 primary / 17-18 touching; add hrd-001 0/6 to
   the executive; correct the two line refs; soften "411-A now achieves" to "411-A prototype measured").

**Defer (no change to order, just explicit):** 414g Stage B cross-family LLM judge (11 rows is far too small
a sample for a judge to add signal; Stage A deterministic checks carry the integrity fix); 414f's "read the
details" voice recall (keep sections in `questions_run.jsonl` only until the scorer can grade them — the
NoticeQueue plumbing itself is fine to land silently); live web in the gate (414e stays fake/cached; live
calls need separate approval, as the report already says); `plan_and_transform_skeleton` (only hrd-005 needs
it — land with/after 414e); the 30-40 blind rows + 20-decoy external benchmark (keep for release sign-off,
not a 414a gate).
