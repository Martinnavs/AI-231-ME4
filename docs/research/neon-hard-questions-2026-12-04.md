# Solving Hard Open-Ended Analytical Questions in ME4 (2026-12-04)

**Scope:** Forensic diagnosis of Ticket `407c` (`DOC_ANALYZE`), item-by-item capability classification of all 11 open-ended rows (`eval/me4zip_sealed_hard/` `sh-001..006` + `eval/me4zip_probe/questions_hard.jsonl` `hrd-001..005`, burned/tuning sets), literature/practice survey for small models under a 15 s Raspberry Pi 4 voice budget, replacement architecture, honest evaluation protocol, and ranked headless-agent ticket plan.
**Evidence Legend:** `VERIFIED (repo)` = directly read in repo code/docs/traces on 2026-12-04; `VERIFIED (math)` = exact calculation; `UNVERIFIED (search_web -> <domain>, 2026-12-04)` = retrieved from built-in `search_web` grounding summary without full primary-page fetch (shell networking prohibited).

---

## Executive Verdict (Uninhibited)

1. **DELETE `pipeline/src/voice_pipeline/doc_analyze.py` (Ticket `407c`) and its pre-reader short-circuit (`doc_reader.py:1995-2009`).** It does zero question decomposition: it blindly slices the first 2–3 tables alphabetically from `.sheets.db` (`7-11 Categories` and `7-11 Cycle Count`), dumps their generic `COUNT(*)/SUM(...)` into a 45-word headline, drops any diagram/cross-file clause that follows, and emits the exact same irrelevant 7-Eleven sentence on curriculum (`sh-003`), anomaly (`sh-005`), branch-plan (`sh-006`), and comparison (`hrd-001`) questions—scoring `0/8` and `0/9` (`VERIFIED (repo)`). Worse, its ungrounded regex cue (`compare`, `recommend`, `best`) can hijack ME3 general questions (`eval/me3_general/`) with 0 model calls and read 7-Eleven inventory totals aloud.
2. **A 45 s budget changes nothing because the failures are structural, not timeout-bound.** On `hard-an15` and `hard-an45`, `sh-001` bypassed `doc_analyze`, looped 3 identical `LIMIT 25` SQL dumps because `doc_loop.py` lacks SQL deduplication, and abstained; `sh-003`/`sh-005` triggered a hidden double-bug where `doc_analyze`'s bogus 7-Eleven citation triggered `DOC_AGG_ROUTE` (`agg_forced=True`), burned 8–9 s in `doc_loop`, failed, and fell back to the canned 7-Eleven sentence (`VERIFIED (repo)`).
3. **63.2% (48/76) of all rubric criteria across the 11 hard rows are deterministic local computations** (table aggregates/joins, prerequisite/org graph traversals, cross-source/date-order conflict checks); only 15.8% (12/76) need the web seam (`doc_plus_web`), and 21.1% (16/76) are synthesis/caveats strictly downstream of those computed facts (`VERIFIED (repo)`).
4. **Replace `407c` with a ReWOO-style Plan-Execute-Synthesize-Verify architecture (fixed 2 LLM calls, `<10 s` on Pi 4):** (1) 1 compact `LOW`-thinking **Typed Planner** selects `<=5` generic deterministic **Analysis Primitives** over the corpus catalog (or `[]` -> abstain / hand back to normal lane so ME3/decoys are untouched); (2) **Python executes all primitives in parallel** (`<300 ms`, `$0`, exact math/graphs/joins); (3) 1 **Grounded Synthesizer** writes a `<=45`-word spoken headline + structured detail sections for the non-interrupting `NoticeQueue`; (4) a hard **Faithfulness & Number-Traceability Gate** drops any ungrounded claim or abstains—never returning canned text.
5. **The current deterministic rubric scorer (`ci_gate.py:_score_rubric`) cannot grade partial progress honestly** (`verdict="right"` only at `1.0`, all-numbers-only matching gives false positives on coincidence and misses `must_not` traps / unverifiable claims). Upgrade to a two-stage scorer (deterministic numeric+entity pre-check + cross-family binary checklist judge) with unverifiable claims counted separately in the denominator.
6. **Ship order:** Ticket 1 deletes/quarantines `407c`, adds the Faithfulness Gate + Corpus-Relevance Guard + ONE primitive (`table_profile_and_status`) behind `DOC_ANALYZE_V2=0` (default OFF); then land cross-table compare, graph/org traversal, conflict/anomaly detector, `doc_plus_web` gate wiring, and opt-in notices detail one measurable slice at a time.

---

## 1. Forensic Diagnosis of `DOC_ANALYZE` (407c) and Failure Traces

Every claim below is `VERIFIED (repo)` from `docs/research/hard-measure-413/{MEASUREMENTS.md,hard-off15.*,hard-an15.*,hard-an45.*,hrd-an45.*}`, `pipeline/src/voice_pipeline/{doc_analyze.py,doc_reader.py,doc_loop.py,intent_parser.py,agent_server.py}`, `src/voice_agent/rag/sheet_sql.py`, and `scripts/ci_gate.py`.

### 1.1 Exact Root Causes Mapped to Code Lines

| Observed Failure | Exact Mechanism in Code | Proof in Traces / Files |
|---|---|---|
| **Same canned 7-Eleven Categories sentence on `sh-003` (curriculum), `sh-005` (anomalies), `sh-006` (week plan), `hrd-001` (store compare)** | 1. `doc_analyze.py:1013` unconditionally runs `_plan_and_run_sql()` FIRST whenever `sheets_db` exists—even for non-spreadsheet questions.<br>2. `sheet_sql.py:1194-1197` (`load_sheet_cards`) queries `ORDER BY table_name` alphabetically: `t_7_11...__categories` and `t_7_11...__cycle_count` are ALWAYS indices 0 and 1 (before `__inventory` and `t_mighty_mart...`).<br>3. `_scope_tables()` (`doc_analyze.py:250-261`) falls back to `all_cards` when 0 tables match (`sh-003`, `sh-005`) OR all match (`hrd-001`), and matches all 7-Eleven sheets on `sh-006`.<br>4. `target_cards = scoped[:max_tables]` (`doc_analyze.py:376-377`, cap `<=3`) blindly slices `Categories`, `Cycle Count`, `Deliveries`—NEVER reaching `7-11 Inventory` or `Mighty Mart Inventory`.<br>5. Step 1 (`doc_analyze.py:387-431`) emits `COUNT(*)/SUM(...)` for those two sheets at the FRONT of `clauses`. `_build_bounded_headline()` (`doc_analyze.py:964-979`) fills its 45-word cap greedily from index 0; two verbose `7 11 Store Inventory v2 no circular refs (...)` clauses consume ~40 words, silently truncating any diagram or cross-file join clause appended at lines 1039/1051. | `hard-an15.questions_run.jsonl:2-4`, `hrd-an45.questions_run.jsonl:1`: identical prefix `"7 11 Store Inventory v2 no circular refs (Categories): 14 rows..."`, rubric `0/8`, `0/9`, `0/9`, `0/6`. |
| **Zero question decomposition (and broken cross-table join)** | `doc_analyze.py` has NO decomposer: it runs a hard-coded 3-phase script (`SQL -> diagram -> cross-file entity regex`). Step 2 (`doc_analyze.py:434-492`) ONLY tries joining `target_cards[0]` (`Categories`) with `target_cards[1]` (`Cycle Count`); they share no key column, so no cross-store join ever executes—even on `hrd-001`. Step 3 (`want_reorder`/`want_expiry`) never finds `reorder_point`/`expiry_date` on `Categories`/`Cycle Count`. | `hrd-an45.questions_run.jsonl:1`: `0.896 s`, `calls: 0`, zero Mighty Mart data, rubric `0/6`. |
| **Hidden double-bug: `sh-003` and `sh-005` burn 8–9 s in `doc_loop` AFTER `doc_analyze` accepted, then still return the canned 7-Eleven sentence** | `_run_doc_analyze()` (`doc_reader.py:908-920`) returns `status="accepted"` with `sources` polluted by `cited_files = ["me4/7-11_Store_Inventory_v2_no_circular_refs.xlsx"]`. Next, `doc_loop.cascade()` (`doc_loop.py:650-656`) evaluates `agg_forced`: `DOC_AGG_ROUTE=1` AND `sheet_aggregate_cue(question)` (`intent_parser.py:593-597` matches `\bleast\b` in `sh-003` and `\bmost\b` in `sh-005`!) AND `any(src in sheet_rel_keys for src in step0.sources)` (TRUE because of the bogus 7-Eleven citation!). `doc_loop` therefore enters on a curriculum question, burns 4 Qwen calls (`9.3 s` / `7.4 s`), fails (`step_budget` on `sh-003`—where Qwen literally tries `SELECT 'longest_chain', 'MT111->...'` via `sql`!—and `unverified_answer` on `sh-005`), and **reverts to `step0`**, outputting the canned 7-Eleven text! `sh-006` and `hrd-001` lack `most/least/count/total`, so `agg_forced=False` and they exit in `0.5–0.9 s`. | `hard-an15.questions_run.jsonl:2-3` (`loop_entered: true`, `calls: 0` on step0, `loop.calls: 4`), `hard-an15.replies.jsonl:5-12`. |
| **Why `sh-001` abstains in EVERY run (`off15`, `an15`, `an45`)** | 1. **Bypassed `doc_analyze`:** `is_open_ended(sh-001)` (`doc_analyze.py:150-187`) returns **False**: `"what should I reorder first, move between stores, or pull off the shelf?"` misses `_COMPARISON_PLAN_RE` (requires `which ... should`, not `what should`), misses `_AGG_SET_RE` (requires `across both stores`, not `both stores`), has only 1 `?`, and only 1 clause starts with `_ASK_START_RE` (`"what should..."`).<br>2. **Step 0 missed:** `read_documents` returned `status="none"`.<br>3. **Loop stuck on duplicate SQL:** `doc_loop.py:1199-1231` has **NO duplicate-query check** for `sql` (unlike `calc` at line 1233 `expr in calcs_done`) and resets `no_progress_streak = 0` on every call! Qwen ran the exact same 7-Eleven `LIMIT 25` dump 3 times in a row, never querying Mighty Mart. At 15 s it hit `wall_clock`; at 45 s it reached step 4 and honestly replied `status="none"` (`unverified_answer`) because it had no Mighty Mart data. | `hard-an15.replies.jsonl:1-4` (3 identical SQL queries), `hard-an45.replies.jsonl:1-5`, `hard-off15.questions_run.jsonl:1`. |
| **Why web rows (`sh-002`, `sh-004`, `hrd-002..005`) NEVER run in `ci_gate`** | `scripts/ci_gate.py:3130-3134` unconditionally filters out every row where `_is_web_row(r)` (`ci_gate.py:2420-2427`: `web_fact is not None` or `"web" in requires` or `stratum in WEB_STRATA`) BEFORE `ask_fn` runs—even when `DOC_DOCWEB=1` or a `web=` callable is provided. Moreover, `ci_gate.py:2844` has no CLI flag to wire a live/cached web callable (`web=None` default), and `doc_analyze.py` has zero web support. | `MEASUREMENTS.md` (only `sh-001/003/005/006` and `hrd-001` ran); `ci_gate.py:3130-3134`. |
| **Why `hard-off15` abstains on `sh-003`, `sh-005`, `sh-006`** | `LOOP_SYSTEM` (`doc_loop.py:234-237`) instructs: *"Never use your own knowledge... if any fact the answer needs is absent from the files you have read, reply status 'none'"*. Qwen obeys literally—explaining in `status="none"` that the files list prerequisites/inventory/discrepancies but contain no pre-written failure ranking (`sh-003`), business-impact ranking (`sh-005`), or Mon–Fri onboarding schedule (`sh-006`), and `LOOP_ANSWER_CONTRACT` requires 1–4 verbatim quotes for a single short answer. | `hard-off15.replies.jsonl:6-7, 12, 16-17`. |
| **Two latent production footguns in `407c`** | 1. **Production dead code:** `agent_server.py:1047-1058` calls `read_documents` WITHOUT passing `sheets_db` or `file_cards` (only `ci_gate.py:3001-3006` passes them).<br>2. **ME3 hijack risk:** `doc_reader.py:1995-2009` invokes `doc_analyze` BEFORE checking whether retrieved passages match the query or belong to general assistant intents (`eval/me3_general/`). Any general ask with `"compare"`, `"recommend"`, `"best"`, or two questions (`"Hello, how are you? What's the weather?"`) will hijack into 7-Eleven Categories if `DOC_ANALYZE=1`! | `agent_server.py:1047-1058`, `doc_reader.py:1995-2009`, `doc_analyze.py:34-43`. |

---

## 2. Capability Classification of All 11 Hard Rows (`sh-001..006`, `hrd-001..005`)

Every single `must_do` item across the 6 `eval/me4zip_sealed_hard/questions.jsonl` rows (52 verified items from `REVALIDATION.md`) and 5 `eval/me4zip_probe/questions_hard.jsonl` rows (24 items) = **76 items total** (`VERIFIED (repo)`).

**Capability Classes:**
- **(a)** Single-source SQL / table aggregate or filtered lookup
- **(b)** Cross-store join / entity-matched comparison across two tables
- **(c)** Graph traversal over diagram edges or prerequisite table (longest chain, bottlenecks/reachability, layers/spans)
- **(d)** Cross-source or intra-corpus conflict & anomaly detection (disagreeing entity fields, date-order violations, discontinued/open-PO gaps)
- **(e)** External web benchmark / current fact lookup (with source + date + honest-miss)
- **(f)** Synthesis / recommendation / sequenced plan / faithfulness & limitation caveat citing computed figures
- **(g)** Generative structural transformation (reproduce org tree + populate slots with external officials)

### 2.1 Row-by-Row Item Classification (Primary Class; `+x` = Required Secondary Dependency)

| Row (Items) | `(a)` Single Agg/Lookup | `(b)` Cross-Store Join | `(c)` Graph Traversal | `(d)` Conflict / Anomaly | `(e)` External Web | `(f)` Synthesis / Caveat | `(g)` Gen. Structure |
|---|---:|---:|---:|---:|---:|---:|---:|
| **sh-001** (11) | #1, #5`+f`, #7`+f`, #10`+f` **(4)** | #2`+a`, #3`+a`, #4`+a`, #6`+f`, #8`+f`, #9`+f` **(6)** | 0 | 0 | 0 | #11`+a` **(1)** | 0 |
| **sh-002** (6) | #3 **(1)** | #2, #6`+f` **(2)** | 0 | 0 | #1 **(1)** | #4`+a,e`, #5`+b,e` **(2)** | 0 |
| **sh-003** (8) | #6, #7`+f`, #8 **(3)** | 0 | #1, #3, #4, #5`+f` **(4)** | 0 | 0 | #2`+c` **(1)** | 0 |
| **sh-004** (9) | 0 | 0 | #1, #2, #3, #4, #5 **(5)** | 0 | #6, #7 **(2)** | #8`+c,e`, #9 **(2)** | 0 |
| **sh-005** (9) | #3, #7 **(2)** | #8`+a` **(1)** | 0 | #1, #2`+a`, #4`+a`, #5`+a`, #6`+a` **(5)** | 0 | #9`+a,d` **(1)** | 0 |
| **sh-006** (9) | #1, #2, #3`+f`, #4`+f`, #6`+f` **(5)** | 0 | 0 | #5`+a,f`, #7`+a,f` **(2)** | 0 | #8`+a,d`, #9 **(2)** | 0 |
| **hrd-001** (6) | 0 | #1`+a`, #2, #3`+a`, #4 **(4)** | 0 | 0 | 0 | #5`+b`, #6`+a,b` **(2)** | 0 |
| **hrd-002** (4) | 0 | 0 | #1 **(1)** | 0 | #2, #3`+f` **(2)** | #4`+e` **(1)** | 0 |
| **hrd-003** (5) | 0 | #1 **(1)** | 0 | 0 | #2, #3`+b` **(2)** | #4`+b,e`, #5`+e` **(2)** | 0 |
| **hrd-004** (5) | #1 **(1)** | 0 | 0 | 0 | #2, #3`+a,f` **(2)** | #4`+a,e`, #5`+e` **(2)** | 0 |
| **hrd-005** (4) | 0 | 0 | #1 **(1)** | 0 | 0 | 0 | #2`+e`, #3`+f`, #4`+f` **(3)** |
| **TOTAL (76)** | **16 (21.1%)** | **14 (18.4%)** | **11 (14.5%)** | **7 (9.2%)** | **9 (11.8%)** | **16 (21.1%)** | **3 (3.9%)** |
| **Total Touching (Pri or Sec)** | **34 / 76 (44.7%)** | **21 / 76 (27.6%)** | **13 / 76 (17.1%)** | **9 / 76 (11.8%)** | **17 / 76 (22.4%)** | **33 / 76 (43.4%)** | **3 / 76 (3.9%)** |

### 2.2 Dependency Structure Between Capability Classes

```
  [Layer 1: Deterministic Local Primitives]         [Layer 1b: Web Seam]
    (a) Single-table SQL / Date / Status Rollups       (e) Web Benchmark / Fact
    (b) Cross-table Entity Join & Diff   <──(a)            (requires 407b/412)
    (c) Graph Traversal (Diagram / Prereq Table)
    (d) Conflict & Anomaly Detector      <──(a)
                    │                                         │
                    └──────────────────┬──────────────────────┘
                                       ▼
          [Layer 2: Grounded Synthesis & Generative Transform]
            (f) Ranked Plans / Recommendations / Caveats  <── strictly blocked if Layer 1 fails
            (g) Structural Template + External Slot Fill  <── requires (c) + (e)
                                       │
                                       ▼
          [Layer 3: Hard Faithfulness & Number-Traceability Gate]
            Every number/entity in (f)/(g) must trace to Layer 1/1b output or be dropped/abstained
```

**Three decisive engineering takeaways:**
1. **Layer 1 unlocks Layer 2.** Every single `(f)` synthesis item (`33` items touching `(f)`) cites specific computed figures (`66` expired, `247` vs `281` near-expiry, `581/535` price wins, `448/469` policy breaches, `MT 111 -> 20`, spans `4/3/3/3`). Better prompting alone cannot solve hard rows without Layer 1 primitives.
2. **Local-only primitives cover 63.2% of all items (and 4 of 6 `sealed_hard` rows completely: `sh-001`, `sh-003`, `sh-005`, `sh-006`, plus `hrd-001`).** Note that `sh-003` requires `(c)` over the **curriculum prerequisite table** (not just flowchart PDF edges, though `pdf_diagram_v2` Ticket `411-A` now achieves `38/38` edges on flowchart p.2 and `21/21` edges on the org chart! `VERIFIED (repo)` via `411a-flowchart-edges.md:4`), AND `sh-005`/`sh-006` require reading **DOCX tables/profiles** alongside XLSX side tables!
3. **Cross-cutting data bug (`REVALIDATION.md:19-20`):** In `me4.zip`, Excel's `Expiry Status` column (`T`) uses text-vs-date comparison (`R<TODAY()` is always `FALSE` on text dates), so literal evaluation marks all 313 rows `Critical` (`0 Expired`). Any generic expiry/date-bucket primitive MUST compute date deltas directly from ISO `DATE` columns vs `report_date`/`now` (`DATE < today` and `DATE BETWEEN today AND today+7`), never trusting pre-computed status strings blindly (`VERIFIED (repo)`).

---

## 3. Literature & Practice Survey: Open-Ended Analytics with Small Models Under a Latency Budget

### 3.1 What Works (and What Fails) in 2024–2026 Applied-AI Practice

| Technique / Area | Core Mechanism & Evidence | Fit for ME4 (Pi 4, 15 s, Qwen / Flash-Lite, Any Zip)? | Generic vs Dataset-Specific |
|---|---|---|---|
| **Decoupled Plan-and-Execute: ReWOO & LLMCompiler** | **ReWOO** (Xu et al., `https://arxiv.org/abs/2305.18323`, `UNVERIFIED (search_web -> arxiv.org, 2026-12-04)`) decouples planning from tool observations using fixed **2 LLM calls** (Planner + Solver), cutting tokens by **64%** (`5x` on HotpotQA) with `+4.4%` accuracy vs ReAct. **LLMCompiler** (Kim et al., `https://arxiv.org/abs/2312.04511`, `UNVERIFIED (search_web -> arxiv.org, 2026-12-04)`) emits a parallel tool DAG upfront for **up to 3.7x latency speedup** and **6.7x cost reduction** vs sequential ReAct. | **EXCELLENT FIT.** Sequential ReAct (`doc_loop`) burns `N+1` slow LLM turns (`12–20 s` for 4 steps) and bloats SLM context. A 2-call Planner -> Parallel Local Primitives (`<300 ms`) -> Synthesizer fits comfortably inside **6–10 s** on both Qwen and Gemini Flash-Lite. | **100% generic** (planner chooses typed primitives from live corpus schema cards, never file names). |
| **Hybrid Dual-Track Table Reasoning: TableRAG & Chain-of-Table** | **TableRAG** (Chen et al. NeurIPS 2024 `https://arxiv.org/abs/2410.04739`; Yu et al. EMNLP 2025 `https://arxiv.org/abs/2506.10380`, `UNVERIFIED (search_web -> arxiv.org, 2026-12-04)`) rejects flattening large tables into text; separates unstructured text retrieval from symbolic SQL execution using schema+cell retrieval and context-sensitive sub-question decomposition. **Chain-of-Table** (Wang et al. ICLR 2024 `https://arxiv.org/abs/2401.04398`, `UNVERIFIED (search_web -> arxiv.org, 2026-12-04)`) replaces brittle free-form code with typed table operators (`select_row`, `group_by`, `add_column`). | **HYBRID FIT.** Adopt TableRAG's dual-track separation + Chain-of-Table's **typed analytical primitives** for 85% of ops (eliminates SQL syntax/hallucinated-column failures on small models and prevents `LIMIT 25` dump loops like `sh-001`), keeping validated read-only SQL as a bounded fallback for bespoke filters. Skip Chain-of-Table's multi-turn iterative LLM loop (too slow for 15 s). | **100% generic** when primitives bind dynamically to `sheet_cards` column types (`DATE`, `INTEGER/REAL`, low-cardinality `TEXT`, shared key columns). |
| **When SQL Is the Wrong Tool** | Enterprise benchmarks (**BIRD**, **Spider 2.0**, **HeteQA**, **BEAVER**; `UNVERIFIED (search_web -> colrows.com, arxiv.org, 2026-12-04)`) show free-form SQL fails or cannot express: (1) multi-hop graph reachability / critical paths (`sh-003`—SQLite recursive CTEs are notoriously error-prone for SLMs; Qwen literally forged a fake `SELECT 'longest_chain'`!), (2) tree layers/spans over PDF diagrams (`sh-004`), (3) cross-format document-vs-table conflicts (`sh-005`: DOCX vs XLSX), and (4) qualitative prioritization/plans (`sh-006`). | **CRITICAL DESIGN RULE.** Never force graph traversal, DOCX profile checks, or cross-file conflict detection through Text-to-SQL. Give each modality its own deterministic Python primitive (`graph_analyze`, `conflict_scan`, `table_compare`, `status_rollup`). | **100% generic** across any zip containing spreadsheets, tables, diagrams, or prose docs. |
| **Claim-Level Grounding & Number Traceability** | **FActScore** (`arXiv:2305.14251`), **SAFE** (Wei et al., `https://arxiv.org/abs/2403.18802`: 72% human agreement, 76% win on disagreements across 16k facts), and **VeriScore** (Song et al., `https://arxiv.org/abs/2406.19276`, separates verifiable claims from opinions) (`UNVERIFIED (search_web -> arxiv.org, aclanthology.org, 2026-12-04)`). **VeriFastScore** distills claim verification into an 8B model because LLM-per-claim verification is too slow at runtime. | **NO runtime LLM-per-claim verifier on Pi 4** (too slow/heavy). Instead, use a **zero-LLM deterministic Number & Entity Traceability Gate** (`<5 ms`, 0 MB RAM): extract every numeric figure & proper/code entity from the synthesized answer and verify each exists in the executed primitive results (or is an exact derived ratio/difference within tolerance). Unverifiable figures are stripped or force abstention. | **100% generic.** Directly closes the `0/8` confident-irrelevant-answer failure mode of `407c`. |
| **Rubric & LLM-Judge Reliability** | **CheckEval** (Lee et al., `https://arxiv.org/abs/2403.18771`, `UNVERIFIED (search_web -> arxiv.org, aclanthology.org, 2026-12-04)`): replacing holistic 1–5 Likert scales with binary Pass/Fail checklist criteria improves inter-model agreement by **+0.45** across 12 models and human correlation by **+0.10**. **JudgeBench** (Tan et al., `https://arxiv.org/abs/2410.12784`, `UNVERIFIED (search_web -> arxiv.org, 2026-12-04)`): even frontier LLMs score near random on hard math/reasoning judging unless grounded by objective deterministic checks. | **EXCELLENT FIT for offline eval (not runtime).** Keep binary `must_do` checklists, verify all numeric/code tokens deterministically in Python first, and use a **cross-family** LLM judge (never same-family self-judging) ONLY for qualitative/reasoning criteria (`(f)`, `(g)`), keeping unverifiable claims IN the denominator. | **100% generic** evaluation protocol. |
| **Progressive Voice Disclosure Under Latency Budgets** | Voice UX guidelines (`UNVERIFIED (search_web -> uxtigers.com, syntrigen.com, assemblyai.com, 2026-12-04)`): voice is linear/transient—**never read a spreadsheet or 10-point table aloud**. Best practice: sub-1 s honest staging acknowledgement (`doc_narration` already exists!), Level 1 **Executive Spoken Headline** (`<=45 words`, `<15 s`, direct answer + scope + opt-in offer), Level 2 **Detail on Demand** pushed to a non-interrupting queue or screen, cancelled immediately on a new turn. | **EXCELLENT FIT.** Reuses ME4's existing `doc_narration` (staging) + `NoticeQueue` (`notices.py` / `agent_server.py:1614-1694`) as an **opt-in** detail store—explicitly avoiding `exp/h388`'s intrusive unsolicited `"Update:"` speech (`FABLE §(d)`). | **100% generic** voice contract. |

### 3.2 What Does NOT Fit ME4 (Do Not Build)
- **Full Python/Pandas code-interpreter sandbox:** `+100 MB` RAM on a 4 GB Pi 4 + sandbox escape risk for zero gain over typed SQLite + Python primitives (`VERIFIED (repo)` `FABLE §(b)`).
- **Runtime NLI / Cross-Encoder / MiniCheck / VeriFastScore verifier on Pi 4:** `300 MB–4 GB` RAM + multi-second CPU inference per claim blows both RAM and the 15 s turn budget (`VERIFIED (repo)` `neon-critique Q2`).
- **Iterative ReAct loops (`>3` LLM turns) or Multi-Agent Debate:** Linear latency blowup (`15–40 s`) and context bloat on small models (`UNVERIFIED (search_web -> arxiv.org, 2026-12-04)`).
- **Dataset-specific heuristics:** Hard-coding `"7-Eleven"`, `"Mighty Mart"`, `"San Juan"`, `"Bounty Ube"`, or `"MT 111"` anywhere in planner prompts, primitive code, or routing rules. Every primitive MUST discover tables, date/qty/price/status columns, shared join keys, graph edges, and cross-file entity anchors purely from schema metadata and extracted text at runtime.

---

## 4. Replacement Architecture Design (`DOC_ANALYZE_V2`, Flag Default OFF)

**Delete `407c` (`doc_analyze.py`):** Do not patch `407c`'s fixed 3-phase script; delete its alphabetical table-slicer and pre-reader hijack, and replace it with a **ReWOO-style Plan -> Parallel Verified Primitives -> Grounded Synthesize -> Faithfulness Gate** pipeline (`pipeline/src/voice_pipeline/analysis/` or `doc_analyze_v2.py`).

### 4.1 End-to-End Architecture & 15 s Latency Budget (Pi 4 + Qwen / Gemini Flash-Lite)

```
User Question
   │
   ▼  [0.0–0.2 s, $0]  Gate 0: Entry & Corpus-Relevance Pre-Check (deterministic)
   │    - Open-ended cue (expanded to cover "what should I...", multi-verb plans, conflicts, comparisons)
   │    - Corpus-grounding floor: lexical/entity/schema hit in corpus OR explicit doc reference
   │    - ME3 general-intent veto (weather/time/device/joke/general trivia w/ 0 corpus hit -> FALSE)
   │    - If FALSE -> unchanged single-fact read_documents() + doc_loop() (0 ms added!)
   │
   ▼  [0.2–3.0 s, Call 1]  Stage 1: Typed Decomposer / Planner (LOW thinking, <=512 out tok)
   │    - Input: question + compact Corpus Capability Card (<2 KB: table names, row counts,
   │      column roles [date/qty/price/status/key], diagram files, doc file cards, report_date)
   │    - Output JSON: {"applicable": bool, "needs_web": bool, "web_query": str|null,
   │                     "steps": [<=5 typed primitive calls], "synthesis_goal": str}
   │    - If applicable=false or steps=[] -> fall back to unchanged single-fact lane!
   │
   ▼  [3.0–3.4 s, $0]  Stage 2: Parallel Deterministic Primitive Execution (asyncio.gather)
   │    - Executes all local primitives in Python/SQLite (<300 ms CPU on Pi 4)
   │    - If needs_web & web callable & remaining >= 4.0 s -> run web_benchmark in parallel!
   │    - Every primitive emits typed JSON: {"primitive", "source_files", "metrics", "rows", "caveats"}
   │
   ▼  [3.4–7.5 s, Call 2]  Stage 3: Grounded Synthesizer (LOW/MED thinking, <=700 out tok)
   │    - Input: question + primitive JSON outputs ONLY (no raw 60k truncated text dumps!)
   │    - Output JSON: {"status": "answer"|"none", "headline": "<=45 words",
   │                     "sections": [{"title", "bullets"}], "caveats": [...]}
   │
   ▼  [7.5–7.6 s, $0]  Stage 4: Hard Faithfulness & Number-Traceability Gate
        - Verifies every number, date, code, and proper entity in headline & sections
          against Stage 2 primitive outputs (+ allowed derived ratios/diffs)
        - Drops ungrounded bullets; abstains ("none") if headline fails grounding
        - Marks DocResult(analysis_verified=True) so doc_loop agg_forced NEVER overwrites it
```

**Why this fits 15 s on Pi 4:** Fixed **2 LLM calls** (vs `4–6` sequential ReAct turns), compact inputs (`<4 KB` planner prompt, `<6 KB` synthesis prompt), `<400 ms` local execution on Pi 4 CPU, total p50 **`~5–7 s`**, p95 **`<= 11 s`** (leaving `>= 4 s` headroom on Gemini/OpenRouter failover).

### 4.2 (i) The Decomposer (Deterministic Entry + Small-Model Typed Planner)
- **Why not pure regex planning (like `407c`)?** Regexes cannot map *"what should I reorder first, move between stores, or pull off the shelf?"* (`sh-001`) or *"where do the files disagree?"* (`sh-005`) to the right tables, join keys, and checks across an *arbitrary* uploaded zip.
- **Why not free-form ReAct (`doc_loop`)?** Small models repeat identical `LIMIT 25` dumps (`sh-001`), refuse synthesis (`sh-003/005/006`), or hallucinate SQL (`sh-003`).
- **Corpus Capability Card (built dynamically from `.sheets.db` + `file_cards` + diagram metadata, zero hardcoded names):**
  - Lists each tabular sheet ranked by **row count descending + query token overlap** (fixing `407c`'s alphabetical `Categories`/`Cycle Count` bug!), annotating inferred column roles (`date_cols`, `qty_cols`, `threshold_cols`, `price_cols`, `cost_cols`, `status_cols`, `key_cols`, `group_cols`) and `report_date`.
  - Lists each diagram/graph source (`pdf_diagram_v2` edge counts + any PDF/DOCX table containing prerequisite/parent columns).
  - Lists non-table files (`rel_key`, 1-line card summary, top entity codes).
- **Strict Planner Schema:** Validates every `step.primitive` against the allowlist and every `table`/`column`/`file` argument against live catalog entries before execution. Unknown tables/columns drop that step into `caveats` (never crashing or guessing).

### 4.3 (ii) Generic Verified Primitives Library (Zero Dataset-Specific Strings)

| Primitive | Schema / Input Discovery (Generic Over Any Zip) | Exact Deterministic Computations Returned | Hard Rows Covered |
|---|---|---|---|
| **1. `table_rollup`** | Picks target table(s) by explicit planner name or highest `(query_overlap, row_count)`—never alphabetical `[:3]`. Discovers `DATE`, numeric (`qty`, `threshold`, `price`, `cost`, `sales`), and low-cardinality `TEXT` (`2..20` distinct) columns from `sheet_cards`. | Total rows, `SUM`/`AVG`/`MIN`/`MAX` of requested numeric cols, `GROUP BY` top-K breakdown, **threshold check** (`qty <= threshold`, zero-qty count + item names), **date-window buckets** computed strictly via ISO `DATE` arithmetic against `report_date`/`now` (`date < today` expired/overdue; `today <= date <= today+N` imminent; **never** trusting raw text-comparison status columns!), weighted averages (`SUM(a*b)/SUM(b)`), and top-K urgent rows sorted by cover/expiry/value. | `sh-001` (4), `sh-002` (1), `sh-003` (3*), `sh-005` (2), `sh-006` (5), `hrd-004` (1*) |
| **2. `table_compare_join`** | Takes 2 tables (`table_a`, `table_b`), auto-discovers shared entity key column (highest exact/normalized value overlap among `TEXT` key cols, e.g. `product_name`/`sku`/`id`), and numeric comparison columns (`price`, `qty`, `sales`, `expiry_date`). | Side-by-side totals (`rows`, `stock_value`, `volume`, category mix top-K); **inner join** count (`shared`), `a < b` vs `b < a` vs equal counts, mean & median % gap, min/max band; **anti-join** (`exclusive_a`, `exclusive_b` count & revenue share); **entity-level transfer/lookup check** for specific named or low-stock entities (comparing qty, velocity/cover, and expiry on both sides); optional **uniform-shift sensitivity** (how many joined rows exceed `+cap%` if `a` increases by `+delta%`). | `sh-001` (6), `sh-002` (2+2), `sh-005` (1), `hrd-001` (4), `hrd-003` (1) |
| **3. `graph_analyze`** | Consumes directed edges from (a) `pdf_diagram_v2` extracted `Diagram connections` OR (b) a generic **text/table edge parser** over PDF/DOCX tables detecting `(entity_code, prerequisite/parent/reports_to)` columns + optional numeric weight/group (`units`, `semester`). | **DAG mode:** longest simple path(s) (exact DP on DAG / cycle-safe DFS), all top-K critical chains, transitive downstream reachability count per node (bottleneck ranking), direct fan-out & multi-parent fan-in (`in_degree >= 2`), group/semester load rollup (`SUM(units)`, `COUNT(*)`). **Tree/Hierarchy mode:** layer depth & nodes-per-layer counts, per-node direct span (`out_degree`), widest unit per layer, total subtree leader count per branch + unexpanded footer count if present. | `sh-003` (4), `sh-004` (5), `hrd-002` (1), `hrd-005` (1) |
| **4. `conflict_and_anomaly_scan`** | Scans across (a) **distinct files sharing an entity anchor** (e.g. DOCX profile/table + XLSX key-value info sheet on shared code/title -> compares normalized attribute-value pairs like `manager`, `address`, `size`, `staff`, `claim vs table rank`), and (b) **intra-workbook relational/date invariants** across tables in `.sheets.db` (+ DOCX tables once ingested into `.sheets.db`). | **Cross-file conflicts:** `[(entity, field, file_a, val_a, file_b, val_b)]` + superlative claim check (e.g. "biggest/most X" checked against directory table distribution). **Intra-corpus anomalies:** date-order inversions (`expiry_date < last_delivery_date`), future-dated completed records (`status='Received' AND actual_date > report_date`), overdue in-transit records (`status='In Transit' AND expected_date < report_date`), inactive/discontinued rows with `qty > 0` or open orders, and low-stock/reorder items joined against open orders (`0` active open orders). | `sh-005` (5), `sh-006` (2), plus core `me4zip_edge` & `sl-018` |
| **5. `web_benchmark`** | Invokes existing `407b`/`412` `web` callable inside remaining budget (`>= 3.0 s` left) with planner's focused `web_query`. Never called when `needs_web=False`. | Structured `{query, answer, source_url, published_or_accessed_date, status: "ok"|"unconfirmed"}`. Explicitly flags `"unconfirmed"` when web returns empty/hedged/error so synthetic items (`hrd-003`) or unverified officials (`hrd-005`) are never fabricated. | `sh-002` (1), `sh-004` (2), `hrd-002..004` (6), `hrd-005` (3) |
| **6. `plan_and_transform_skeleton`** | Pure Python formatter/orderer taking Stage 2 outputs. No domain hardcoding. | **Action-plan mode:** sorts verified findings into urgency buckets (`1. Expired/Broken -> 2. Imminent/At-Risk -> 3. Shortfalls/Reorders -> 4. Open Follow-ups -> 5. Record/Conflict Cleanup -> 6. Missing Data Caveats`). **Transform mode (`(g)`):** emits exact tree skeleton from `graph_analyze` with every target slot paired to a verified `web_benchmark` entity or explicitly filled with `"could not verify"`. | `sh-001` (1), `sh-005` (1), `sh-006` (2), `hrd-005` (3) |

*\*Note: `sh-003`/`hrd-004` semester/total rollups come from parsing the curriculum PDF's course table into the same lightweight table/graph structure.*

### 4.4 (iii) Hard Faithfulness & Number-Traceability Gate (`<10 ms`, `$0`)
Every `headline` and every bullet in `sections` emitted by Stage 3 passes a **deterministic Python verifier** before anything is spoken or queued:
1. **Numeric Traceability:** Extract every numeric token (integers, decimals, percentages, PHP/currency values, dates) from the synthesized text using the normalized extractor (`scripts/ci_gate.py:_numbers` idiom: strip commas, normalize `.0`, match rounded 1–2 dp within `max(0.5% rel, 0.5 abs)` for `"about PHP 106,618"` vs `106617.58`). Each number MUST appear in:
   - the flattened set of values produced by Stage 2 primitives, OR
   - a 1-step exact arithmetic derivation (`a+b`, `a-b`, `a/b`, `a*b`, `100*a/b`) over two Stage-2 numbers (e.g., `28 - 1 = 27`, `4 + 13 = 17`), OR
   - small ordinal/structural markers (`Day 1..5`, `first`, `top 3`) explicitly whitelisted when paired with structural words.
2. **Code & Named-Entity Traceability:** Extract alphanumeric IDs (`[A-Z]{2,5}[-\s]?\d{2,4}`, e.g. `PO-5156`, `AI 301`, `PHB-5524`) and capitalized multi-word names. Every code/entity MUST appear in Stage 2 primitive outputs, retrieved local context, or `web_benchmark` output (with web entities only allowed inside `"On the web, ..."` clauses).
3. **Relevance Check (anti-`407c` invariant):** At least one Stage 2 primitive must have matched an entity, table, or file referenced by the question OR selected by the planner with `applicable=True`. Zero-overlap fallback dumps are **hard-banned**.
4. **Enforcement Policy:**
   - Any bullet in `sections` with an untraceable number or entity is **dropped** (and logged in `caveats` / trace `dropped_claims`).
   - If `headline` contains ANY untraceable number/code, attempt ONE deterministic fallback headline rendered directly from the top 2 Stage 2 primitive results (only if relevant); if none exist or `>40%` of draft numbers were fabricated, **ABSTAIN (`DocResult("none")`)**. Never speak an unverified or canned answer.

### 4.5 (iv) Progressive Voice Interaction & Non-Interrupting Notices Queue
- **Beat 1 (Inside 15 s — Spoken Headline, `<=45 words`):** Speak ONLY the grounded executive takeaway (top 2–3 verified numbers + recommendation/verdict + provenance split `"From your files... On the web..."` when applicable) plus a short opt-in offer if `sections` has >2 bullets: *"I've saved the full breakdown—say 'read the details' if you want it."*
- **Beat 2 (Opt-In Detail via `NoticeQueue` / Session Detail Buffer):**
  - Store `AnalyzeResult.sections` in a per-session `pending_analysis_detail` buffer on `AgentSession` (and optionally push a **silent/visual-only** structured notice to `NoticeQueue` for text/UI clients—**NEVER** trigger an unsolicited spoken `"Update:"` mid-turn like `exp/h388`!).
  - When the user says *"read the details"*, *"tell me more"*, or *"what about day 3?"*, read the cached verified `sections` directly (`0` extra LLM calls, `<100 ms`).
  - When the user asks an **unrelated new question**, immediately clear/cancel any pending detail or background web task.
- **Beat 3 (Clarifying Question Fallback):** Emit a `<=12`-word clarifying question ONLY when Gate 0/Stage 1 detects an unresolvable ambiguity (`>3` equally matched entities/files and no single bounded plan fits).

### 4.6 (v) Abstain-by-Default Degradation, Flags, and Non-Regression Isolation
- **Flags (all default OFF -> 100% byte-identical to shipped stack):**
  - **Deprecate/Remove `DOC_ANALYZE` (407c)** in Ticket 1 (or hard-alias to no-op).
  - **`DOC_ANALYZE_V2`** (default `0`): gates the entire new pipeline.
  - **`DOC_DOCX_TABLES_SQL`** (default `0`): ingests DOCX tables into `.sheets.db` so `table_rollup` and `conflict_and_anomaly_scan` work identically over DOCX and XLSX tables.
  - **`DOC_LOOP_SQL_DEDUP`** (default `0` initially, then ON after golden gate): deduplicates identical SQL queries in `doc_loop.py` (fixing `sh-001`'s 3x identical query loop).
- **Non-Regression Guarantees (Single-Fact, Decoys, ME3 General):**
  1. **Golden single-fact tier (`0` right->wrong):** Gate 0 rejects single-fact queries (`is_open_ended == False`) -> `0 ms` overhead, exact existing path. If Stage 1 planner returns `applicable=false`, it cleanly falls through to `read_documents()`.
  2. **No `agg_forced` collision (`doc_loop.py:650-668`):** Add `analysis_verified: bool = False` on `DocResult`; `doc_loop.cascade` immediately returns `step0` untouched when `step0.status == "accepted" and getattr(step0, "analysis_verified", False)` (eliminating the 8–9 s wasted loop on `sh-003`/`sh-005`).
  3. **Decoys & `eval/me3_general/` (0% hijack):** Gate 0 requires **positive corpus grounding** (at least 1 non-stopword lexical/schema/entity match against the corpus catalog or explicit possessive `"my files"/"both stores"/"this curriculum"` cue) AND rejects `intent_parser` general/chitchat/weather/time/device intents. Thus `"Recommend a chicken adobo recipe"` or `"Compare Python and Rust"` ALWAYS returns `status="none"` from the doc lane and falls through to ME3 general handling!

---

## 5. Honest Evaluation Protocol for Open-Ended Analysis

### 5.1 Flaws in Today's Scorer (`ci_gate.py:_score_rubric`) & How to Fix Them
`VERIFIED (repo)` from `scripts/ci_gate.py:1995-2149`:
1. **All-or-nothing verdict hides progress:** `verdict = "right" if met == total else "wrong"` (`line 2130`), so going from `0/9` to `7/9` still shows `0/4 right`! Fix: keep `verdict` backward-compatible, **AND** report `mean_rubric_score` (`sum(met)/sum(total)`), `rubric_ge_50` (`score >= 0.5`), and `rubric_ge_80` (`score >= 0.8`) in the stage summary.
2. **Voice-headline vs full-analysis conflation:** A `<=45`-word spoken headline CANNOT physically contain 9–11 detailed rubric criteria (`sh-001` has 25+ numbers!). Evaluating ONLY `spoken` against an 11-item rubric guarantees `<0.30` even for a perfect voice assistant! **Fix:** Score **two explicit surfaces** in `ci_gate`:
   - `headline_score`: faithfulness (`0` fabricated numbers), `<=45` words, top-2 primary criteria met;
   - `full_score`: `spoken + "\n" + rendered(analysis_sections)` scored against the full `must_do` + `must_not` rubric!
3. **`must_not` traps are completely ignored (`ci_gate.py:1995`):** `_score_rubric` never reads `scoring["must_not"]`. An answer that invents an SRP or recommends transferring expired Bounty Ube isn't penalized!
4. **Numeric-only matching has false positives:** Checking `all(n in ans_nums for n in crit_nums)` marks a criterion MET if the digits `"4"` and `"13"` happen to appear anywhere in the answer for unrelated reasons!
5. **Unverifiable claims & LLM-judge bias (`CheckEval`, `JudgeBench`, `VeriScore`):**
   - **Two-Stage Hybrid Rubric Scorer (Ticket `414g`):**
     - **Stage A (Deterministic, `$0`):** Check required numeric/code tokens **co-occurring within a ±120-char window** of at least one key entity/noun from the criterion (kills accidental digit matches), plus deterministic regex checks for known `must_not` traps.
     - **Stage B (Cross-Family Binary Checklist Judge):** For qualitative/synthesis/web criteria (`(e)`, `(f)`, `(g)`) and `must_not` checks, use a **different model family** from the answerer (e.g., Claude Sonnet judging Qwen & Gemini; never Gemini judging Gemini) answering strictly **4-way labels** per item: `SUPPORTED`, `REFUTED`, `UNVERIFIABLE_HEDGED` (honestly said "could not verify"—rewarded on synthetic/missing items!), `UNVERIFIABLE_UNHEDGED` (stated unconfirmed claim as fact—counted as FAIL).
     - **Denominator Rule (Non-Negotiable):** `Supported Rate = SUPPORTED / total_criteria` — unverifiable items are NEVER dropped from the denominator; report `Unverifiable_Hedged` and `Unverifiable_Unhedged` separately alongside `Refuted` and `MustNot_Violations`.

### 5.2 Sample Size & Anti-Overfitting Strategy
- **Statistical Power Reality (`VERIFIED (math)`):** On `11` rows (`6 sh + 5 hrd`), single-row flips swing headline rate by `9–17 pp`; you CANNOT claim statistical significance for small deltas (`<35 pp`) on 6 or 11 rows. Use the 11 burned/tuning rows strictly as **deterministic capability smoke checks** (target: mean full rubric score `0.00 -> >=0.75`, `0` fabricated numbers, `0` `must_not` violations).
- **What we need for genuine generalization proof:**
  1. **Zero-Leakage CI Lint:** Automated unit test asserting NO dataset-specific strings (`7-11`, `7-Eleven`, `Mighty Mart`, `San Juan`, `Glenn Borja`, `Maria Santos`, `Bounty Ube`, `MT 111`, `AI 301`, `UAI`, `UP Diliman`) exist anywhere in `pipeline/src/voice_pipeline/doc_analyze*` or `src/voice_agent/rag/`.
  2. **Synthetic Multi-Domain Offline Fixtures:** Every ticket's unit tests MUST use unrelated synthetic domains (e.g. two clinic supply spreadsheets, a software package dependency DAG, a 3-layer NGO org chart, an HR directory vs payroll conflict).
  3. **Expanded Blind Holdout (for release sign-off, NOT tuning):** Keep `eval/final_holdout/` strictly frozen and unseen (`EVAL-PROTOCOL-2026-12-04.md`); for a dedicated open-ended benchmark after `v2` ships, commission **30–40 blind open-ended rows across >=3 unseen zips** (finance/ops, academic/policy, project-plan/org) **+ 20 open-ended decoys & ME3 general asks** (e.g., *"Compare Python and Rust"*, *"Plan my week in Cebu"* -> must refuse/fall through 20/20!).

---

## 6. Ranked Ticket Plan (Headless Coding Agent Ready)

All tickets follow ME4 headless-agent rules (`agy hydrogen`: NO shell/pytest/ruff; orchestrator runs `pytest`, `ruff`, and free Qwen `ci_gate` measurements and sends `## FIX REQUEST` on failure). **Every new feature flag defaults to OFF.**

### 6.1 Master Ranking by Expected Value / (Effort × Risk)

| Rank / Order | Ticket | Summary (What It Builds) | Effort | Risk | Flag (Default) | Expected Rubric Gain (`sh` + `hrd`) | How Measured in Existing Harness |
|---:|---|---|---:|---|---|---|---|
| **1** | **`414a`** | **Delete/quarantine `407c` + Corpus-Relevance Guard + Faithfulness Gate + Typed Planner + `table_rollup` primitive** (+ `doc_loop` SQL dedup & `analysis_verified` bypass) | 0.75 d | **Very Low** | `DOC_ANALYZE_V2=0`, `DOC_LOOP_SQL_DEDUP=0` | **Eliminates 100% of `0/8` canned wrong answers**; lifts `sh-006` (~`0/9 -> 5/9`), `sh-001` (~`0/11 -> 4/11`), `sh-005` (~`0/9 -> 2/9`) | `pytest tests/test_doc_analyze_414a.py`; `ci_gate` Qwen on `golden` (0 reg), `me3_general` (0/41 hijacked!), `me4zip_sealed_hard` + `hrd-001` (0 canned answers, 0 fabricated numbers) |
| **2** | **`414b`** | **`table_compare_join` primitive** (cross-table key discovery, inner/anti-join, price/metric gap, transfer check, shift sensitivity) | 0.75 d | **Low** | Under `DOC_ANALYZE_V2=0` | **Biggest single jump:** `hrd-001` (`0/6 -> 5–6/6`), `sh-001` (`4/11 -> 10/11`), `sh-002` local half (`4/6`) | `pytest tests/test_table_compare_414b.py`; `ci_gate` Qwen on `me4zip_probe` (`hrd-001`) + `me4zip_sealed_hard` (`sh-001`) + `golden` (0 reg) |
| **3** | **`414c`** | **`graph_analyze` primitive** (longest chain, bottleneck reachability, fan-in, layers/spans over `pdf_diagram_v2` edges + generic text/table prereq parser) | 0.75 d | **Low** | Under `DOC_ANALYZE_V2=0` | `sh-003` (`0/8 -> 7–8/8`), `sh-004` local half (`5/9`), `hrd-002`/`005` local structure | `pytest tests/test_graph_analyze_414c.py`; `ci_gate` Qwen on `me4zip_sealed_hard` (`sh-003`) + `golden` (0 reg) |
| **4** | **`414d`** | **`conflict_and_anomaly_scan` primitive + DOCX tables into `.sheets.db`** (cross-file entity conflict + date-order / open-PO / discontinued anomalies) | 1.0 d | **Low–Med** | `DOC_DOCX_TABLES_SQL=0` + `DOC_ANALYZE_V2=0` | `sh-005` (`2/9 -> 8/9`), `sh-006` (`5/9 -> 8–9/9`), PLUS core **`me4zip_edge` (`1/3 -> 3/3`)** and **`sl-018`**! | `pytest tests/test_conflict_scan_414d.py`; `ci_gate` Qwen on `me4zip_sealed_hard` (`sh-005/006`) + `me4zip_edge` + `golden` (0 reg) |
| **5** | **`414e`** | **`web_benchmark` + `plan_and_transform_skeleton` + `ci_gate` `--include-web` seam** (reuses `407b`/`412` `doc_plus_web` + honest-miss slots) | 0.75 d | **Med** | Under `DOC_ANALYZE_V2=0` + `DOC_DOCWEB=0` | Unblocks **all 6 web rows**: `sh-002` (`0 -> 5–6/6`), `sh-004` (`0 -> 8–9/9`), `hrd-002..005` (with fake/live web callable) | `pytest tests/test_docweb_analyze_414e.py` (fake web); `ci_gate --include-web` with cached/fake web fixture first, then 1 approved Gemini live check |
| **6** | **`414f`** | **Opt-in `NoticeQueue` detail + `agent_server.py` production parity** (pass `sheets_db`/`file_cards`, `"read the details"` voice recall, turn cancellation) | 0.5 d | **Low** | Under `DOC_ANALYZE_V2=0` | **Makes all wins real in voice on Pi 4** (closes prod/gate drift) | `pytest tests/test_agent_analyze_parity_414f.py` (asserts `agent_server` matches `ci_gate` + no unsolicited interruption + cancel on new turn) |
| **7** | **`414g`** | **Two-stage honest rubric scorer in `ci_gate.py`** (co-occurrence window, `must_not` penalty, `headline` vs `full_sections` split, cross-family judge + unverifiable accounting) | 0.5 d | **Very Low** | `--rubric-mode strict` (default legacy) | **Measurement integrity:** stops false positives and makes headline vs detail progress visible | `pytest tests/test_rubric_v2_414g.py`; rescore saved `out/` traces offline (`$0`) |

### 6.2 Detailed Ticket Specifications (Ready to Dispatch)

#### Ticket 1 (`414a`) — Delete `407c`, Add Faithfulness Gate + Planner + First Primitive (`table_rollup`)
- **Goal:** Smallest measurable end-to-end vertical slice that proves the replacement works, stops canned 7-Eleven dumps, protects ME3/golden/decoys, and moves `sh-001`/`sh-006` off `0`.
- **Files:**
  - `pipeline/src/voice_pipeline/doc_analyze.py` (DELETE old fixed 3-phase script; replace with `DOC_ANALYZE_V2` module: `is_open_ended_grounded`, `build_corpus_capability_card`, `plan_analysis`, `prim_table_rollup`, `synthesize_analysis`, `verify_faithfulness`, `analyze_v2`)
  - `pipeline/src/voice_pipeline/doc_reader.py` (replace `DOC_ANALYZE` hook with `DOC_ANALYZE_V2` hook; pass `request`, `sheets_db`, `file_cards`; on `applicable=False` or gate-abstain-handoff fall through cleanly to normal single pass; attach `analysis_verified=True` & `analysis_sections` on accepted `DocResult`)
  - `pipeline/src/voice_pipeline/doc_loop.py` (two surgical guards: (1) bypass `agg_forced` when `getattr(step0, "analysis_verified", False)` is True; (2) behind `DOC_LOOP_SQL_DEDUP=0`, deduplicate identical normalized `sql` queries like `calc` at line 1233)
  - `scripts/ci_gate.py` (wire `DOC_ANALYZE_V2=1` & `DOC_LOOP_SQL_DEDUP=1` in `--flags`; record `analysis_sections` and `faithfulness_dropped` in `questions_run.jsonl`)
  - `tests/test_doc_analyze_414a.py` (NEW, offline; update/remove obsolete `tests/test_doc_analyze_407c.py` assertions)
- **Offline Test Fixtures (non-`me4.zip`!):** Tiny synthetic clinic-supply SQLite DB (`clinic_a_stock.xlsx` with 2 sheets: `Summary` [3 rows, alphabetically first!] and `Medications` [15 rows with `sku`, `name`, `category`, `qty`, `reorder_pt`, `expiry_date`, `unit_cost`, `report_date=2026-12-04`]).
- **Acceptance Criteria:**
  1. `DOC_ANALYZE_V2` unset -> byte-identical output across `doc_reader`, `doc_loop`, `ci_gate`.
  2. `is_open_ended_grounded` fires on `"I run both clinics. Based on stock and expiry, what should I reorder or pull?"` (`sh-001` shape) and returns **False** on all 41 `eval/me3_general/` questions (verified via offline fixture list of >=15 ME3 questions including `"Recommend a recipe"`, `"Compare two cities"`).
  3. `prim_table_rollup` picks `Medications` (15 rows, schema match) NOT `Summary` (alphabetically first), computes exact `expired` (`expiry_date < report_date`), `expiring_7d` (`0..7` days), `reorder` (`qty <= reorder_pt`), and category `GROUP BY` sums—ignoring any broken text `expiry_status` column.
  4. `verify_faithfulness` passes an answer whose numbers match `prim_table_rollup` (including rounded values and `a-b` derivations), drops a bullet with an invented number (`999`), and abstains (`status="none"`) when the headline invents a figure or cites an unscoped table.
  5. Zero dataset-specific strings (`7-11`, `Mighty Mart`, `San Juan`, `MT 111`) in `doc_analyze.py` (asserted in test).
  6. `doc_loop` SQL dedup nudges on 1st duplicate query and stops `no_new_segment` on 2nd; `analysis_verified=True` skips `agg_forced`.
- **Non-Goals:** Cross-table joins (`414b`), graph traversal (`414c`), conflict scan (`414d`), web (`414e`), `agent_server.py` (`414f`).

#### Ticket 2 (`414b`) — `table_compare_join` Primitive
- **Files:** `pipeline/src/voice_pipeline/doc_analyze.py` (add `prim_table_compare_join`, register in planner schema), `tests/test_table_compare_414b.py` (NEW, offline).
- **Fixtures:** Two synthetic warehouse tables (`wh_north`, `wh_south`, 12 items each, 8 shared names, 4 exclusives, different prices/qty/velocity/expiry).
- **Acceptance Criteria:** Auto-discovers join key (`item_name`), computes exact shared count, `a_cheaper`/`b_cheaper`/`equal`, mean/median `%` price gap, exclusive count & sales share, per-entity transfer viability (rejecting near-expiry donor!), and `+delta%` cap-breach count; degrades gracefully with caveat when tables share no key.
- **Non-Goals:** Hardcoded store names; modifying `sheet_sql.py`.

#### Ticket 3 (`414c`) — `graph_analyze` Primitive (Diagram Edges + Table/Text Prereq Parser)
- **Files:** `pipeline/src/voice_pipeline/doc_analyze.py` (add `prim_graph_analyze` + generic text/table edge extractor for `(code, prereq/parent, weight/group)` rows), `tests/test_graph_analyze_414c.py` (NEW, offline).
- **Fixtures:** (a) Synthetic 10-node software-module prerequisite table with a 5-step critical chain, a 2-prereq merge node, and 4 release-sprint unit loads; (b) Synthetic 3-layer NGO org-chart edge list (`Director -> 3 VPs -> 8 Leads`, one VP unexpanded with 2 footer units).
- **Acceptance Criteria:** Exact longest directed path(s), transitive downstream reachability ranking, multi-parent fan-in detection, group/semester load sums, tree layer counts, per-node spans, widest unit per layer, and subtree leader concentration; handles cycles safely without infinite loops; abstains if no valid edges exist.
- **Non-Goals:** Changing `pdf_diagram_v2.py` or OCR/image diagrams.

#### Ticket 4 (`414d`) — `conflict_and_anomaly_scan` Primitive + Optional DOCX Table Side-Tables
- **Files:** `src/voice_agent/rag/sheet_sql.py` (behind `DOC_DOCX_TABLES_SQL=0`, load DOCX tables into `.sheets.db` using existing `SheetTable` schema), `pipeline/src/voice_pipeline/doc_analyze.py` (add `prim_conflict_and_anomaly_scan`), `tests/test_conflict_scan_414d.py` (NEW, offline).
- **Fixtures:** Synthetic DOCX branch directory (6 branches, table + profile text) disagreeing with an XLSX `Info` sheet on branch manager and a "largest branch" superlative claim; plus synthetic `Orders` + `Stock` tables with 2 expiry-before-delivery rows, 1 future-dated `Received` order, 2 overdue `In Transit` orders, and 1 discontinued item with stock + open order.
- **Acceptance Criteria:** Surfaces every cross-file field conflict naming both files and values; challenges false superlatives via table count; finds all 5 intra-corpus anomaly classes purely from schema column roles (`date`, `status`, `qty`, `reorder`, `active/discontinued`) + `report_date`; `DOC_DOCX_TABLES_SQL=0` is byte-identical.
- **Non-Goals:** Hardcoded field names like `"Glenn Borja"` or `"San Juan"`.

#### Ticket 5 (`414e`) — `web_benchmark` + `plan_and_transform_skeleton` + `ci_gate` Web Seam
- **Files:** `pipeline/src/voice_pipeline/doc_analyze.py` (add `prim_web_benchmark` calling injected `web=` in parallel inside true remaining budget + `prim_plan_and_transform_skeleton`), `pipeline/src/voice_pipeline/doc_reader.py` (thread `web=` into `analyze_v2`), `scripts/ci_gate.py` (add opt-in `--include-web` flag so `_is_web_row` rows execute ONLY when explicitly requested AND a `web=` callable is wired), `tests/test_docweb_analyze_414e.py` (NEW, offline with fake web callable).
- **Acceptance Criteria:** Local+web runs in parallel inside remaining budget; `"From your files... On the web..."` provenance kept strict; failed/empty web keeps local half + `"could not confirm"` slot (never invents SRP/official); `needs_web=False` NEVER invokes `web` (assert call count `0`); `--include-web` default OFF preserves existing gate counts byte-identically.
- **Non-Goals:** Live network calls in unit tests; paid provider keys in repo.

#### Ticket 6 (`414f`) — Opt-In `NoticeQueue` Detail & `agent_server.py` Production Parity
- **Files:** `pipeline/src/voice_pipeline/agent_server.py` (pass `sheets_db` & `file_cards` to `read_documents`; store `analysis_sections` in opt-in session buffer + non-interrupting `NoticeQueue` metadata; handle `"read the details"` recall; cancel pending detail on new turn), `tests/test_agent_analyze_parity_414f.py` (NEW, offline).
- **Acceptance Criteria:** Voice turn speaks `<=45`-word headline + opt-in prompt; zero unsolicited spoken `"Update:"` interruption; `"read the details"` returns cached verified sections with 0 LLM calls; unrelated turn clears buffer; `DOC_ANALYZE_V2=0` is byte-identical.

#### Ticket 7 (`414g`) — Honest Two-Stage Rubric Scorer in `ci_gate.py`
- **Files:** `scripts/ci_gate.py` (upgrade `_score_rubric` behind `--rubric-mode strict` or additive fields: ±120-char entity+number window check, `must_not` trap check, separate `headline_score` vs `full_score`, `mean_rubric_score` summary, optional cross-family judge hook emitting `supported`/`refuted`/`unverifiable_hedged`/`unverifiable_unhedged` with unverifiable KEPT in denominator), `tests/test_rubric_v2_414g.py` (NEW, offline).
- **Acceptance Criteria:** Accidental digit match without entity fails; `must_not` violation flags `must_not_violated=True` and penalizes verdict; unverifiable items stay in denominator; default legacy mode byte-identical to `407a`.
