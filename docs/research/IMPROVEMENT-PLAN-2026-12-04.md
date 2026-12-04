# ME4 improvement plan — ranked, ship-today (2026-12-04 PM)

Written by the orchestrator at handoff. Purpose: give the next agent the FULL ranked list of what else
can raise performance on the failing issues — on top of, and complementing, `docs/TICKET-QUEUE-2026-12-04.md`.
Every item is mapped to the sealed rows it moves, tagged NEW vs already-queued, and backed by the four
online-research streams (text-to-SQL levers; retrieval/routing; abstention-vs-decoy tradeoffs; CPU latency
budget). Read `docs/HANDOFF-AGENT-PROMPT-2026-12-04-PM.md` first, then this.

Owner constraint driving this: deploy TODAY, need decent SEALED-set performance; the PROBE set
(`eval/me4zip_probe/`, 16 + hard) is the tuning set; sealed (`eval/me4zip_sealed*`) is a ONE-SHOT checkpoint.

## 0. The optimization target: the exact sealed rows still failing

Best conforming config = local Qwen + SQL lane, run dir `out/sqlA-sealed`
(flags `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1`, `CI_GATE_BUDGET_S=15`):
**14/21 right, 3 wrong, 4 abstain, decoys 4/4**. Every remaining miss is one of five mechanisms:

| row | stratum | verdict | mechanism |
|---|---|---|---|
| sl-008 | aggregate | WRONG | count read from a 60k text window (said 1, truth 3; MM reorder count) |
| sl-011 | aggregate | WRONG | text-date comparison returned 0 (truth 281 "expiring within a week") |
| sl-018 | doc | WRONG | docx list counted by the model (10 vs 9) |
| sl-012 | comparison | ABSTAIN | cross-store comparison, file routed OK |
| sl-014 | comparison | ABSTAIN | cross-store comparison, file also mis-routed |
| sl-020 | diagram | ABSTAIN | org-chart edge question, file mis-routed |
| sl-002 | lookup | ABSTAIN | retrieval miss (file_ok=False) |

Fix these mechanisms and Qwen reaches ~20/21. Gemini (`out/gem-fix1`, git fa2a4fb) is 11/21 on the same
config — behind by exactly the SQL double-quote bug (sl-007 region), the date bug (sl-011), and 3 lane
`error` rows (sl-008/010/015); the two UNCOMMITTED fixes target those.

## 1. Ranked plan (by sealed-rows-moved per hour), tagged NEW vs queued

### Tier 0 — critical path (~1-2 h)
1. **Land the two uncommitted fixes** — SQL DQS in `src/voice_agent/rag/sheet_sql.py`
   (`SQLITE_DBCONFIG_DQS_DML=False`) and `DOC_READER_RETRY` in `pipeline/src/voice_pipeline/doc_reader.py`.
   Makes Gemini match Qwen. *(queued = handoff §3; in progress, Qwen run 405.)*
2. **Fix the 15 s budget leak** in `doc_reader.py` (the `status == "web"` path passes the PRE-call
   `remaining` to the web call → up to 2× budget = 30 s). Recompute `remaining` immediately before the web
   call; skip web if `< 1.5 s` and return the local half with a hedge. *(NEW — from neon Q9; in Qwen 405.)*

### Tier 1 — highest rows-moved-per-hour, all deterministic (~8-10 h)
3. **Date normalization at ingest + "today" anchor** — parse every date-ish column to ISO-8601 at load,
   record min/max ISO in the schema card, inject a fixed "Report date is 2026-12-04" line into the loop
   prompt, and instruct ISO comparisons / `date()`. *(NEW; partially inside 390a/390b.)* → **sl-011**.
   Evidence: the sealed date bug is exactly mixed text/Excel-serial comparisons; ISO is the only
   locale-safe form; SQLite has no true date type so the fix is at ingest. Handle Excel serials
   (epoch 1899-12-30); log parse failures, never silently coerce.
4. **Deterministic aggregate gate** — route `how many / count / sum / total / average / per <group> /
   top-N` over a SPREADSHEET to the `sql` tool, and lift the 50-row cap for pure `COUNT/SUM` so a count is
   never read from a truncated window. **Critical nuance: route to the SQL tool — do NOT force the loop.**
   Ticket 403's force-into-loop measured WORSE (9/21 vs 14/21) because the loop then stopped
   `unverified_answer`/`wall_clock`. *(NEW refinement of 390b/403.)* → **sl-008**.
   Evidence: an executable query returning a plausible wrong number is the worst error class; small models
   default to narrative counting when the question looks extractive; forcing the symbolic path removes it.
5. **Guard normalization (keep the quote requirement HARD, make the MATCHER tolerant)** — case/whitespace/
   unicode-fold, number+unit normalization ("1,200" = "1200" = "$1.2k"), punctuation/dash stripping,
   bidirectional containment (quote ⊆ doc OR doc-span ⊆ quote), same normalizer on the operand-presence
   check. This removes brittleness, not the requirement. *(NEW.)* Top-ranked fix for the false-abstention
   class ACROSS the set; decoy-safe because an unanswerable question still has no quote to match.
   Explicit line NOT to cross: never allow PARAPHRASE matching without an entailment check.
6. **Enumerate-and-count-in-code for non-spreadsheet lists** — when "how many" hits a docx/pdf table or
   list, have the reader emit the matched entity names as an explicit list field and compute `len()` in
   code. *(NEW; extends 395/neon.)* → **sl-018**.

### Tier 2 — the +2 comparison cluster and retrieval (~8-12 h)
7. **Cross-store comparison** — give the two side-DB tables distinct provenance-named identities, add a
   scoping rule (pin the named store; default UNION only when store-agnostic and say so), and resolve the
   comparison via a two-table join or union-of-rankings. *(NEW, extends 390b.)* → **sl-012 + sl-014**
   (the single biggest cluster). Trap: defaulting to UNION when the user meant one store over-counts.
8. **Fail-open routing + format-twin demotion** — the vague 31% is a ROUTING+DEDUP bug, not a
   ranking-quality gap: wh-questions are gated out of the loop by `intent_parser` (`single_fact`), and the
   raw-JSON twin squats step-0. Make the loop-entry predicate fail OPEN for wh/quantity/aggregate cues;
   canonicalize/demote format twins. *(queued = 392-lite; add the fail-open routing as the single biggest
   lever.)* → **sl-002, sl-014** + the vague set.
9. **Structure-aware chunking** — one spreadsheet ROW per chunk, each prefixed with sheet name + header
   names; tables never split mid-row. *(NEW.)* Helps the two 1,500-row inventories.

### Tier 3 — diagram + conflicts (~4-6 h)
10. **Diagram reach** — hoist the `Diagram connections` block to the TOP of the file's context (today it is
    appended at the END of the page text and the reader window cuts it); audit 391's edge precision before
    flipping it ON. *(NEW — extends 391.)* → **sl-020** (+ pd-003 on the probe).
11. **Source-conflict co-retrieval + name-both-sources policy** — deterministic CONFLICTREPORT: when two
    files give incompatible values for the same slot, quote both and name each source; never silently pick
    one (today ed-001/002 pick one manager differently by phrasing). *(NEW; the queue has NO conflict
    ticket — neon Q5 flagged the missing `conflict` scorer.)* → the edge set (ed-001/002).

### Safety + measurement (makes the recall gains safe to ship)
12. **Null-probe score floor** — score ~100-200 word-salad probes built from corpus vocabulary, set the
    refusal floor at their high percentile, capped so it never refuses more than ~10% of known-good dev
    questions. This is what lets you LOWER the abstention gate without leaking decoys; RECALIBRATE whenever
    retrieval/encoder changes (a stale floor silently re-inflates abstention or leaks decoys). *(NEW.)*
13. **Operand/count cell-verification before emitting a number** — each cited value must exist at the right
    row/column; recompute the count; duplicate-key check across the two store tables. This is what makes
    items 4/5 SAFE (guards the confident-wrong-count class). *(NEW.)*
14. **Per-stage p50/p95 instrumentation** — monotonic timestamps at each handoff (retrieval, each LLM call,
    each tool). You cannot budget a tail you cannot see; averages hide the stragglers. *(NEW hygiene.)*

## 2. Explicit DON'Ts (research-backed)
- Don't accept a paraphrase without an entailment check; never let an NLI/LLM judge be the SOLE gate
  (keep "must have an in-document quote" AND require entailment). That is the line where recall trades
  away decoy safety.
- Don't use schema-linker PRUNING (measured not to help, can hurt small schemas). The spreadsheets' win is
  the VALUE dictionary + verbose column descriptions, not pruning.
- Don't add dense retrieval / CPU cross-encoder reranking / MinHash / hypothetical-question indexing TODAY:
  all second-order for a 6-file corpus (a Pi-4 cross-encoder alone can cost 1-3 s of the 15 s budget).
  Static model2vec embeddings are the cheapest future dense signal.
- Don't run m≥8 self-consistency (cost, no gain here); best-of-2 only as a tie-breaker on the risky subset.
- Don't enable 403's flags (measured worse) or 393 keep-digging's "Update:" notices — async deferral must be
  SILENT (no talking over the user).
- Don't quote the in-sample golden 83% as expected OOB accuracy; don't use 21 sealed rows to judge small
  tickets (8.3% power for +15 pp); don't tune on sealed.

## 3. Free tuning loop + discipline
- Iterate each lever on `eval/me4zip_probe` (free Qwen). Measure rows moved, decoys, p95.
- One SEALED checkpoint after Tier 1+2; then ONE capped Gemini confirmation (~$0.26/31 rows; needs the
  owner's spend OK). Lock the scorer before the checkpoint.
- Re-run any flipped row 2-3× (Qwen endpoint latency drifts; a control run of unchanged code fails the
  same way). Never quote accuracy without the right-file rate.

## 4. Suggested order of operations
Tier 0 (land fixes + budget leak) → Tier 1 items 3,4,6 (dates, aggregate gate, list-count) → Tier 1 item 5
(guard normalization) → Tier 2 item 7 (comparison) → Tier 2 item 8 (routing/twins) → one sealed checkpoint →
item 12 (null-probe floor) → Tier 3 (diagram, conflicts) → item 13/14 as the safety/measurement layer →
Gemini confirmation (owner-approved).

## 5. Research streams (evidence index)
Four parallel research passes ran 2026-12-04; their full outputs were folded into items above. Key sources:

Text-to-SQL levers:
- BIRD value descriptions / wrong-schema-linking = 41.6% of errors — arxiv.org/pdf/2305.03111v2
- Synthetic column descriptions: +20% on uninformative columns — arxiv.org/html/2408.04691v4
- SEED auto-evidence up to +17.73% EX — arxiv.org/html/2506.07423v1
- CHESS entity/value retrieval ~+5% — arxiv.org/html/2405.16755v1
- schema-linker pruning did NOT help (EDBT 2026) — openproceedings.org/2026/conf/edbt/paper-24.pdf
- DIN-SQL decomposition + self-correction (~+10%; first repair pass largest) — arxiv.org/abs/2304.11015
- LitE-SQL first self-correction clears no-such-column/table — doi.org/10.18653/v1/2026.findings-eacl.186
- grammar-constrained JSON / small models +10-27 pts — arxiv.org/html/2608.03065, 2609.23742, 2608.25761
- temporal tabular: 70% of errors are data-understanding, aggregates ~50% of SQL errors — arxiv.org/html/2512.00329v1

Retrieval / routing:
- routing/abstention are separate decisions; selection is retrieval, abstention is not
- FTS5 porter + unicode61 + remove_diacritics; query normalizer/sanitizer — dev.to FTS5 guide
- row-scoped / structure-aware chunking — developer.nvidia.com chunking-strategy blog
- doc "about" cards, catalog picker (tool-based file selection) — joinloop.co.in, Neon vague-asks doc
- hybrid-dense / CPU cross-encoder rerank are SECOND-order here — mdpi.com/2079-9292/15/18/4056, zk2 ADR-0016

Abstention vs decoy safety:
- format-tolerant quote grounding (false-abstention class) — arxiv.org/html/2604.23783
- SURE-RAG / answer-if-ANY-candidate-quote-supports-it; whole-set satisfaction with a normalized
  operand; recalibrate the floor after any retriever/fine-tune shift — arxiv.org/html/2605.03534
- null-probe score floor / coverage-and-refusal charts (~91% refusal at ~4% false refusal) — arxiv.org/html/2604.23783
- TrustRAG CONFLICTREPORT policy — aclanthology.org/2026.emnlp-main.1533.pdf
- tiny INT8 ONNX DeBERTa NLI verifier (~6 ms/claim) — ramunalla.github.io/posts/rag-guard-nli_project
- adaptive-routing: no-retrieval answers are the hallucination path — aclanthology.org/2024.naacl-long.389.pdf
- table self-correction (cell/computation checks) — aclanthology.org/2026.surgellm-1.19.pdf

CPU latency budget:
- latency budgets / 800 ms rule — builder.aws.com, outcomeschool.com, callsphere.ai
- per-step thinking/token routing; deadline envelope — arxiv.org/abs/2510.04371
- prefix/prompt caching (~13-31% TTFT, 50-90% input cost) — parallel.ai/learn/prompt-caching
- parallel tool fan-out (asyncio.gather), hedged requests — cacm.acm.org/research/the-tail-at-scale
- OpenRouter provider routing / failover — openrouter.ai/docs/features/provider-routing
- silent non-interrupting deferral — protolabsai.github.io/protoVoice

## 6. Status when written
Qwen run 401 = the research pass that fed this doc (writes
`docs/research/PERF-IDEAS-QWEN-2026-12-04.md`); Qwen run 405 = Tier-0 dev (fixes + budget leak).
QWEN_CAP = 2, so no further Qwen dispatch until one frees. Nothing committed. Ledger unchanged
(`out/spend_ledger.csv` $3.1084). No paid runs without the owner's OK.
