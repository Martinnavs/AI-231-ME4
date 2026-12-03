# RAG_Techniques (NirDiamant) vs ME4 v2: what is still worth adapting (Fable, 2026-12-03)

Read-only review. No paid calls, no edits to existing files, no commits. I did not open the sealed set (`eval/multifile/`) or `out/`.
Tags: **[V]** = I read the repo page or our own file/data; **[A]** = asserted (my judgement, or a number I did not re-measure).

Sources read:
- The repo README at https://github.com/NirDiamant/RAG_Techniques. I fetched it twice; together the two fetches cover the full README. It lists 38 techniques, each with an overview and implementation note. I did not open each notebook; the per-technique descriptions below come from the README. [V]
- Our files: `docs/TICKET-QUEUE-2026-12-03.md`, `docs/RAG-PRACTICES-VS-ME4-2026-12-03.md`, `docs/RAG-EXPERIMENTS.md`, `docs/CRITIQUE-RETRIEVAL-2026-11-26.md`, `docs/research/COLBERT-ALTERNATIVES-2026-12-03.md`, `docs/tickets/344-*.md` and `345-*.md`, `~/AI-231-ME4-h349/docs/tickets/349-multifile-v2.md` (the arm A/B results), `eval/multifile_dev/questions.jsonl` (18 rows: 8 two_file, 6 multi_hop, 2 computed pair, 2 decoy), and `src/voice_agent/rag/{fts5_store,dbindex,file_cards}.py`. [V]

## 0. Bottom line

Most of the repo is either already in ME4 or already negative on our data: hybrid/fusion, reranking, HyDE/query rewrites, chunk-size tuning, the relevance floor, agent loops, and page images. [V]

Four ideas from the repo are genuinely new and fit the Pi:
1. **Ingest-time, document-side expansion** (HyPE / Document Augmentation / a hierarchical summary tier), stored as an FTS column, so the query pays nothing extra. This is the doc-side twin of HyDE. HyDE failed because the model injected terms at query time; doc-side expansion only adds terms derived from the document itself.
2. **Relevant Segment Extraction for the multi-file reader.** Ticket 349 arm A works (11/16) but spends 3.7x the tokens and has a 20.6 s worst case. It needs bounded segments instead of whole files.
3. **Adaptive retrieval as a question-type switch** into a structured table path (the repo's "RAG with CSV" idea, done as SQL over the sheets) for spreadsheet aggregate questions.
4. **The Self-RAG "IsSupported" / CRAG evaluator idea for ticket 353**, with a design change: measure it on about 40 unanswerables, not 2 decoys, and never route a docs miss to the web.

Everything graph-based, recursive-summary, proposition-rewrite, agentic or embedding-heavy should be skipped (section 3).

## 1. Technique-by-technique map

Columns: what it is; do we have it, or was it tried; which failure class it touches; Pi/latency/credit cost; cheapest free test.

| # | Technique (README) | What it is | ME4 status | Failure class | Pi / latency / credits | Cheapest free test |
|---|---|---|---|---|---|---|
| 1 | Basic RAG | Retrieve then generate | Have: legacy lane and wholedoc lane [V] | — | — | — |
| 2 | RAG with CSV files | Retrieval plus QA over CSV | Partly. CSV/xlsx go through text chunking or whole-text. Ticket 355 checks wide-csv chunking only [V]. There is no structured query path [V: no SQL-over-sheet code in `rag/`]. | Arithmetic, aggregates over tables (dw-2 "smallest 2020 value" timed out / none [V, MMLONGDOC-BENCH 331/333]) | SQLite is already on the Pi; one model call to write a query instead of reading the whole table | See rank 3 |
| 3 | Reliable RAG | Relevance-check the retrieved docs; highlight the supporting segment | Have: verbatim-quote check, per-file quote verification (349), key_absent, acronym guard [V] | Confident-wrong | — | — |
| 4 | Optimizing chunk sizes | Sweep fixed chunk sizes | Tried: cap/gate sweep was flat over 14 configurations (E9c) [V] | — | — | — |
| 5 | Proposition chunking | LLM rewrites text into atomic facts, then grades them | Not tried | Wrong item, retrieval | One LLM pass over every chunk of up to 160 MB at ingest. Too costly and slow; wholedoc bypasses chunking anyway [A] | Do not adopt |
| 38 | Mistral OCR | Hosted OCR that keeps tables and captions | Equivalent exists: vision OCR backend (336, merged, env-gated) plus local Tesseract/RapidOCR (359) [V] | Extraction, scans | Another paid provider | Not needed |
| 6 | Query transformations (rewrite, step-back, sub-query decomposition) | Reshape the query before retrieval | Rewrites: negative (345, 12/12 configs) [V]. Decomposition: have, deterministic segment split in 349 arm A (`multifile_segments`) [V]. Step-back: not tried. | Multi-file, wrong-file | 0.5–1 s per rewrite call | Rewrites: closed. Decomposition: in 349. |
| 7 | HyDE | Hypothetical answer as the query | Negative (345) [V] | — | — | — |
| 8 | **HyPE** | Precompute hypothetical questions per chunk at **index** time; question-to-question match; no query-time call | Not tried. The parked "LLM file cards v2" is the nearest thing [V, queue §3] | **Wrong file (19/44)**, R-semantic routing (0.867 baseline class on unsealed100 [V]), the 19/50 disjoint60 rows sharing no searchable term [V]; multi-file retrieval misses (mfd-007, mfd-011 [V]) | Ingest: one call per file or per big-file section, at pre-parse. About $0.03 per 25 files per the queue's estimate, so about $0.6 for 500 files [A]. Query: 0 ms, works offline | Rank 1 |
| 9 | Contextual chunk headers | Prepend doc/section context to each chunk | Partly: a `header_tokens` FTS column, plus the routing v2 title switch (339) [V]. Header tokens in the body column were neutral (E6) [V] | Retrieval | 0 | Little left to gain; skip |
| 10 | **Relevant Segment Extraction** | Merge adjacent relevant chunks into contiguous segments | Partly: page windows for big files in `doc_context` / `file_window` [V]. Arm A merges **whole files** per segment [V] | Multi-file latency and cost; wrong-item in long files | Lowers tokens and latency | Rank 2 |
| 11 | Context window enhancement | Sentence plus its neighbours | Have: small files whole, wholedoc whole-file (E9 / critique) [V] | — | — | — |
| 12 | Semantic chunking | Split at embedding-similarity breakpoints | Not tried; needs embeddings, which were dropped on the Pi [V] | — | Embedding pass over the whole corpus | Do not adopt |
| 13 | Contextual compression | LLM compresses retrieved chunks | Not tried | — | An extra call per question; wholedoc already sends the whole file | Do not adopt |
| 14 | **Document augmentation** | Generate the questions each fragment answers, add them to the index | Same family as #8 | Same as #8 | Same as #8 | Merged into rank 1 |
| 15 | Fusion retrieval | BM25 + vector | Tried: +6 hits at 1.85 GB RSS (E10). The static-embedding probe is queued (356) [V] | — | — | 356 |
| 16 | Reranking (LLM / cross-encoder) | Re-score the top-k | Lexical reranker negative (E9b, 92 -> 81–87) [V]. FlashRank proposed, not measured [V, research B]. LLM card router parked [V] | Wrong file | Cross-encoder on Pi: 100–150 MB, 0.3–1 s [A, research B]; LLM: 1 call | Covered better by rank 1 (fix recall) and rank 5 (read two) |
| 17 | Multi-faceted filtering | Metadata / threshold / diversity filters | Threshold: negative (344) [V]. Type cues: R-typeform already 1.000 on unsealed100 [V] | — | — | Nothing to gain |
| 18 | **Hierarchical indices** | Summary tier plus chunk tier | Partly: static file cards plus `rank_files` [V]; no LLM summary tier | Wrong file | As #8 | Merged into rank 1 (the card is the summary tier) |
| 19 | Dartboard retrieval | Relevance plus diversity in one score | Not tried; needs embeddings | — | — | Do not adopt |
| 20 | Multimodal RAG (captioning / ColPali) | Caption images; or page-image retrieval | Captioning = vision OCR (336/359) [V]. Page-image oracle: small gain (+3 of 16) [V, earlier critique] | Chart/figure (7/25) | ColPali impossible on a Pi 4 CPU | Covered by 359 |
| 21 | Retrieval with feedback loop | Learn from user ratings | No users or logs before demo | — | — | Do not adopt |
| 22 | **Adaptive retrieval** | Classify the query, pick a strategy | Partly: the 350M router (tool or not), comparison cues in 349 [V]. No per-type retrieval strategy inside the docs lane | Aggregates (table), wrong file (gated read-two) | 0 ms (regex/classifier) | Ranks 3 and 5 |
| 23 | DeepEval | Correctness / faithfulness / relevancy test cases | We have our own harness (gate_report, bench_baselines, judge) [V] | Measurement | Dependencies plus an OpenAI judge by default | Do not adopt the framework |
| 24 | **GroUSE** | Unit-test the judge itself against labelled cases | Partly: calibration-50 hand sheet [V]. No standing judge unit tests | Measurement (about 24% of right-file failures were scorer/gold [V]) | Free with Qwen | Rank 7 |
| 34/35 | End-to-end eval (RAGAS) / Open-RAG-Eval | LLM-judge metrics; nugget, citation and hallucination checks | Our gates already split retrieval from generation and count WAR [V] | — | — | Do not adopt the frameworks |
| 25 | Explainable retrieval | Explain why each item was retrieved | Not useful in voice output | — | — | Do not adopt |
| 26/27/32/33 | Graph RAG, MS GraphRAG, Local Graph RAG, LightRAG | Entity/relation graph extracted at ingest; graph traversal for multi-hop | Not tried | Multi-hop (6 dev rows; arm A already gets all but 2 of the multi_hop rows: mfd-011 and mfd-013 fail [V]) | An LLM extraction pass over every chunk at ingest, plus graph upkeep. Heavy for 500 files | Do not adopt |
| 28 | RAPTOR | Recursive abstractive summary tree | Not tried; research L said cut it [V] | — | Many summary calls at ingest | Do not adopt |
| 29 | Agentic RAG (Contextual AI) | Parser + reranker + grounded LM + LMUnit | Pieces exist; the loop form is negative (349 arm B 4/16, 335) [V] | — | Multi-call | Do not adopt |
| 30 | **Self-RAG** | Decide whether to retrieve; grade relevance, support and utility | Partly: the sufficiency check (exp branch), and 353 queued [V] | **Confident-wrong (about 17% of unanswerables answered)** | One extra call | Rank 6 (design of 353) |
| 31 | **CRAG** | A retrieval evaluator routes to refine, web, or both | Partly: the docs-miss -> web fallthrough exists. 349 found it sends questions about the user's own data to the web [V] | Confident-wrong; wrong-lane answers | One extra call | Rank 6 |
| 36 | MemoRAG | KV memory, surrogate queries | Not tried | — | Heavy | Do not adopt |
| 37 | Controllable agent | Plan, re-plan, verify | Same family as arm B and deep research (300–500 s per question [V, 347]) | — | Far over the 6–10 s budget | Do not adopt |

## 2. Ranked: worth adapting (at most 7)

Excludes queued tickets, except where I think the queue's design is wrong (ranks 2 and 6).

**1. Doc-side expansion at ingest (HyPE + Document Augmentation + summary tier) as a `cards_fts` column, fused with FTS5.** [V for the repo idea and our gaps; A for the gain]
- **What:** at pre-parse, one model call per file (or per section of a large file) writes a card: real title, aliases/tickers/acronyms expanded, 1–2 sentence summary, and 5–10 questions the file answers. Index it as a separate FTS column or table. Routing uses `max(body score, card score)` or RRF.
- **Why it differs from the failed HyDE (345):** HyDE put the model's guessed terms into the *query*, and lexical scoring could not discount them. Here the generated terms come from the *document*, so a hallucinated alias can only point back at its own file.
- **Targets:**
  - The biggest class, 19/44 wrong-file.
  - The R-semantic routing class.
  - The disjoint60 rows with no shared term.
  - Multi-file retrieval misses (mfd-007: a second file outranked by an unrelated paper).
- **Cost:**
  - Ingest: about $0.6 per 500 files on Flash-Lite [A, queue estimate scaled]; free with Qwen for testing.
  - Query: 0 ms, and it keeps working when the network is down.
- **Risk:** low (behind a flag, query path unchanged).
- **Queue note:** this is the parked "LLM file cards v2". I think parking it behind 349–353 is wrong. Routing is the largest failure class, and the test is free.
- **Cheapest free test:**
  - Generate cards with the Qwen relay for the dev corpus25 and the unsealed100 482-file corpus.
  - Run `scripts/eval_routing.py` with a `--cards` switch on dev, unsealed100 and the 112-row external set.
  - Gate: the same as 345 (unsealed100 R@1 +2 pp, dev no loss, no set −1 pp), plus R@10 up on dev, where 10 rows were never in the top 10.

**2. Relevant Segment Extraction inside 349 arm A (a design fix to a queued ticket).** [V]
- **The problem:** arm A merges **whole files** per question segment. Against baseline it uses 566,679 vs 151,761 input tokens and 4.6 s p50 / **20.6 s max** latency (Qwen relay). That max is far over the 6–10 s budget, and Gemini latency scales with input.
- **The fix:** per segment, take the file's best page windows (`file_window` / `doc_context` machinery already exists) up to about 15–20k characters each, not the whole file.
- **Targets:** multi-file latency and cost; may also help the wrong-item class in long files.
- **Risk:** low-medium. A row may lose a fact that sat outside the window; measure it.
- **Cheapest free test:** re-run arm A on `eval/multifile_dev` (18 rows, Qwen) with a segment cap. Accept if right stays ≥ 10/16, wrong ≤ 1, decoys 2/2, and p95 is under about 8 s.

**3. Adaptive retrieval into a structured table path (the repo's "RAG with CSV" done as SQL).** [V for the gap; A for the gain]
- **What:** at ingest, load each csv/xlsx sheet into a SQLite table (header row as column names; that work already exists in the 253/254 readers). Add a regex cue for aggregate questions (smallest/largest/total/average/how many rows/rank/per). For those questions only, one call writes a single read-only SELECT against the named table's schema. The Pi runs it (read-only connection, row limit) and the answer quotes the result row.
- **Targets:**
  - Spreadsheet aggregates, where reading a 200-row table is error-prone (dw-2 failed exactly here).
  - Part of the arithmetic class.
  - Spreadsheets are a likely demo question type.
- **Cost:** the same single call as the reader; SQLite on the Pi takes milliseconds.
- **Risk:** medium (new path; injection is contained by a read-only connection plus SELECT-only parsing).
- **Cheapest free test:**
  - Write about 15 aggregate questions blind over the stand-in sheets (`/tmp/zz240/rep40/corpus` sheets), plus dw-2 and rep40 sheet_math as soft rows.
  - Compare wholedoc vs the SQL path with Qwen. Accept on right count and 0 new wrong answers.
- **Relation to 355:** do it after 355 (chunking), since it shares the header detection.

**4. A bridge-entity hop (doc_then_doc) reusing the compound `{doc}` placeholder.** [V for the machinery; A for the gain]
- **What:** the compound split already supports `doc_then_web` with a `{doc}` placeholder (tickets 332/333). For multi-hop docs questions, allow `doc_then_doc`: the first reader answer fills `{doc}`, then routing reruns on the filled sub-question. This is the repo's sub-query decomposition / iterative retrieval, bounded to exactly 2 reader calls and only when a split model says "chain".
- **Targets:** the multi_hop rows arm A still misses (mfd-011, mfd-013).
- **Limits:** the expected gain is small (≤ 2 of 6 dev multi_hop rows), and arm B showed free-form loops fail. This is a fixed 2-step plan, not a loop.
- **Cheapest free test:** the 6 multi_hop dev rows with Qwen. Accept only if it gains ≥ 1 row, has 0 new wrong answers, and leaves two_file rows unchanged.

**5. Margin-gated "read two" for single-file questions (adaptive retrieval).** [V for the numbers; A for the gain]
- **What:** reuse arm A's `multifile_context`. When the top-1 vs top-2 file margin is low, give the reader the top two files (as segments, per rank 2) instead of one.
- **Headroom:** dev R@1 0.732 vs R@3 0.841 is about 9 rows; unsealed100 is 0.95 vs 1.00.
- **The counter-evidence:** blind top-3 whole files did not help on dev (`dev-wholedoc-top3`, Float dropped 24.1% -> 17.2% under a 40k-per-file cap [V, Reconvene E]). So this must be gated and segment-capped, not blind.
- **Cost:** 0 extra calls, more tokens only on gated rows.
- **Cheapest free test:** dev 82 rows with Qwen, gate set at the dev answerable margin p25 (2.28 [V, 344 table]). Report rows gained and lost, and wrong answers.

**6. Self-RAG "IsSupported" / CRAG evaluator as the design of 353 (a design fix to a queued ticket).** [V]
- **What:** after the reader answers, one cheap verifier call (or the existing sufficiency verdict) asks: "Does the quoted text state this answer for exactly the entity, period and direction asked?" If not, return an honest miss.
- **Design changes I would make to 353:**
  1. **Measure on about 40 unanswerables** (dev 24 + rep40 6 + disjoint60 10 [V, 344]) plus the answerable rows, not on the 2 multifile decoys. Two rows cannot validate an abstention rule.
  2. **Compute comparison direction in code.** The reader should return the operands and the comparison, and code picks the winner. That kills the mfd-005 flip class ("born 1944 vs 1954 -> the 1954 person is older") deterministically, with no extra call.
  3. **Take CRAG's routing literally only in one direction.** "Incorrect -> web" must never apply to a question about the user's own documents. 349 found a docs miss forwarded to the web [V]. The miss should be spoken as "your documents don't say".
- **Cost:** one extra call, about 0.5–1 s; it can run only when the answer is a number or entity.
- **Cheapest free test:** Qwen verifier over the stored answers of the existing dev and soft-set runs, offline over saved outputs. Accept if it refuses ≥ 2 more unanswerables and loses ≤ 1 answerable.

**7. GroUSE-style judge unit tests.** [V for the idea and our calibration-50; A for the value]
- **What:** a fixed file of about 30 hand-labelled judge cases: wrong row, direction flip, partial list, hedged answer, comma/Indian-grouped numbers, list-wrapped values, refusal-on-decoy. Run the Qwen judge against it before any gate run, and fail the run if the judge disagrees on more than 2.
- **Why:** about a quarter of right-file failures were scorer or gold noise. Every ranking above depends on the judge.
- **Cost:** free, about 2 hours.
- **Test:** the file itself.

Small adjacent fix seen in 349, not from the repo: extend the ticket-281 safe calculator with `days_between(date, date)`. mfd-008 was vetoed only because the AST is numbers-only. [V]

## 3. Do NOT adopt

| Technique | Why not |
|---|---|
| Proposition chunking (#5) | An LLM rewrite of every chunk at ingest (up to 160 MB): too much time and money for the pre-parse, and wholedoc bypasses chunking anyway. |
| Semantic chunking (#12), Dartboard (#19) | Need embeddings; the Pi path has none, and static embeddings are still unproven (356). |
| HyDE / query rewrites / step-back (#6, #7) | Negative on our data: 345, 12/12 configs. |
| Contextual compression (#13) | An extra call per question, and nothing to compress when the reader takes whole files or segments. |
| Cross-encoder or lexical reranking on the Pi (#16) | Lexical reranker negative (E9b). A cross-encoder costs 100–150 MB and 0.3–1 s on a Pi 4 CPU and only reorders the top-k; the recall problem (rank 1) comes first. |
| Fusion with ColBERT/dense (#15) | 1.85 GB RSS (E10). Only the static-embedding probe (356, already queued) is worth running. |
| Relevance/threshold filtering (#17) | Negative (344): decoys have high file-level coverage. |
| RAPTOR, hierarchical recursive summaries (#28) | Heavy ingest calls; wholedoc already reads full files; research L also said cut. |
| GraphRAG, LightRAG, Local Graph RAG (#26/27/32/33), MemoRAG (#36) | An LLM entity/relation extraction pass over the whole corpus at ingest, plus graph upkeep, for at most 2 dev multi-hop rows that rank 4 targets far more cheaply. |
| Agentic RAG, controllable agent (#29, #37) | Arm B 4/16 at 3 calls, 335 negative, deep research 300–500 s: all outside a 6–10 s spoken budget. |
| ColPali / page-image retrieval (#20) | Cannot run on a Pi 4 CPU. The page-image oracle gain was small. Captioning is already covered by vision OCR (359). |
| Feedback loop (#21) | No users or logs before the demo. |
| Explainable retrieval (#25) | Voice output; the spoken file citation is enough. |
| DeepEval, RAGAS, Open-RAG-Eval frameworks (#23/34/35) | Dependencies plus hosted-judge defaults; our harness already splits retrieval from answer and counts WAR. Take only the GroUSE idea (rank 7). |
| Mistral OCR (#38) | A second paid OCR provider; we have the Gemini vision backend plus the local fallback. |
| Chunk-size optimisation (#4) | Already flat over 14 configurations (E9c). |

## 4. Order of work I would use

Ranks 1, 6 and 7 are free and independent, so start them now. Rank 2 is a small edit to 349 before it is adopted, and rank 5 builds on it. Rank 3 comes after 355. Rank 4 comes last, because its expected gain is the smallest.
