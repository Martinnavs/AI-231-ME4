# Community RAG advice checked against what ME4 has done (2026-12-03)

The owner collected tips from practitioners and asked which are worth taking, and whether we have already done
something similar. This page maps each tip to our own evidence. The tips are anecdotes from other systems; none is
evidence for ours until we measure it on our sets. "Done" means built and measured here; "partly" means built with a
known gap; "not tried" means nothing in the repo or the logs.

Status tags: **done**, **partly**, **not tried**, **rejected on evidence**.

## 1. The tips, one by one

| # | Tip | What ME4 has | Status | Evidence in the repo |
|---|---|---|---|---|
| 1 | Keep embeddings next to the source data, not in a separate store | The index is one SQLite file with FTS5 beside the parse cache (`dbindex.py`, `canonical_cache.py`). The embedding sidecar and hybrid retriever were removed on the lean Pi branch. | rejected on evidence | Hybrid (BM25 + ColBERT, RRF k=60) gained 6 net hits at k=4 on 112 external rows but used 1.85 GB peak RSS and 17 min 52 s to first build (`docs/CRITIQUE-RETRIEVAL-2026-11-26.md`, `docs/RAG-EXPERIMENTS.md` E10). The Pi has about 4 GB. |
| 2 | Evaluate document conversion by having a reader LLM answer verified questions from the converted text alone (RCRR); character metrics miss a number detaching from its line item | We check extraction on generated random files (300 `.xls`: old code misplaced values in 297, new in none; 120 PDFs: old lost text pages in 47, new in none) and have the wholedoc oracle-text arm. We have no per-file-type "answer from converted text only" score. The wrong-row failure is real and known (d-10, the Neuquén false accept; `ROW_KEY_CHECK=False`). | partly | `docs/ME4-RELEASE-MANIFEST-2026-11-27.md`; ticket 337 taxonomy (1 extraction failure of 25). |
| 3 | Chunk on structure (function bodies, headers, table rows), not fixed token windows | A page, slide or sheet is a hard chunk boundary; sections and headers are stored as columns. Wide CSVs were flagged as chunking badly (7,831 chunks from 538 KB, row label lost). The wholedoc lane sidesteps chunking entirely. | partly | `docs/RAG.md` section on chunk boundaries; `docs/ME4-SPEC.md` section 3. Whether the CSV fix landed is not recorded here. |
| 4 | Let retrieval return nothing: a relevance floor, and a prompt that says "I don't have that" | A coverage gate (0.55, calibrated on BM25), a verbatim-quote check that turns misses into refusals, and a rare-acronym guard. The floor exists but is weak: production-class Gemini answered 4 of 24 unanswerable dev questions and had a clean wrong-answer rate of 0.25. The spec's own gap "D2: answer-relevance check beyond word overlap" is still open. | partly (highest value) | `docs/RAG.md` ("0.55 gate threshold was calibrated on BM25"), `docs/research/FABLE-CRITIQUE-2026-12-02.md` section 2. |
| 5 | Use metadata, not just page content | File cards (title, type, date), page/slide/sheet/section columns, a header column in the index, and a title switch in routing v2. The cards have a bug where `[OCR]` locator text becomes the title (`file_cards.py:141`). LLM-written file cards are costed (about $0.03 per 25 files) and parked. | partly | `docs/MMLONGDOC-BENCH.md` (routing v2 section), agy report `ROUTING-GOLD-STANDARD-L-2026-12-02.md` (unverified external claims). |
| 6 | Chat flow: a tool-calling LLM call, then query expansion, parallel retrieval, chunk expansion, answer with references and related questions | A 350M router decides routing per line, the Gemini agent calls tools, the docs lane retrieves and expands small files to whole text, the answer carries a source. Related-question suggestions do not suit a voice-only test. | done (except related questions, not wanted) | `docs/ARCHITECTURE.md`; State of ME4 page. |
| 7 | Hybrid search (BM25 + dense), reranking, reciprocal rank fusion | Built and measured. Hybrid gain is mild and near noise (+1 at R@3 on two fixture sets, +5 on the 47-question research set). A second-stage lexical reranker was negative (92 down to 87 hits). | rejected on evidence for the Pi | `docs/RAG-EXPERIMENTS.md` E9b, E10; `docs/RAG.md` (hybrid and reranking notes). Hosted embeddings plus RRF remain an open, unfunded option. |
| 8 | Classify intent and action in JSON before any RAG step | The grammar-constrained router does this per utterance (tool or not, which tool). | done | `docs/ARCHITECTURE.md`; ticket 235/241 pleasantry gate (only a closed list skips the documents). |
| 9 | Search with small chunks, then fetch a larger window for generation | Small files are expanded to all chunk text; large files get chunks plus optional grep lines. The wholedoc lane is the extreme version. Per-file chunk caps were flat across 14 configurations. | done | `docs/CRITIQUE-RETRIEVAL-2026-11-26.md` lines 21 and 27. |
| 10 | Score retrieval separately from generation | `scripts/eval_routing.py` reports right-file rate, R@k and MRR separately from answer accuracy; the error taxonomy splits wrong-file from right-file failures (19 of 44 versus 25). | done, not yet a gate | ticket 338; ticket 337. |
| 11 | Query expansion or HyDE (embed a hypothetical answer) | Not tried. We have typo and speech-slip rescue in routing v2, which is a narrower fix. | not tried | none |
| 12 | Test embeddings with questions whose answer chunk you know; cosine similarity tests | Golden sets with known answer locations (112-question external set, 29-question fixture, 100 unsealed routing questions) and hit@k metrics. Embeddings were dropped, so the cosine test is moot for the shipped build. | done | `docs/RAG.md` (evaluation section). |
| 13 | Seed about 50 key terms for the graph or vector index | A corpus-derived speech vocabulary (`scripts/make_entities.py`) for ASR; the fuzzy rescue in routing v2 uses corpus terms. No term seeding for retrieval itself. | partly | `docs/ME4-RELEASE-MANIFEST-2026-11-27.md` deploy section. |

## 2. What we should take (ordered by value per effort)

1. **Relevance floor and margin, tuned with abstention metrics (tip 4).** This targets our biggest measured risk,
   confident wrong answers. Offline and free: sweep the gate threshold and a top1-vs-top2 margin on dev (24
   unanswerable) and rep40 (6 unanswerable), then validate once on disjoint60 (10 unanswerable). The sealed multi-file
   set is NOT used for tuning; it is run once at the end. Report two numbers per setting: unanswerable questions
   correctly refused, and answerable questions lost. Take a setting only if, on the validation set, it refuses at
   least 2 more unanswerable questions and loses at most 1 more answerable one (ticket 344).
2. **Conversion-fidelity score per file type (tip 2).** For each format in the stand-in corpus (csv, xlsx, xls, docx,
   pptx, html, md, pdf), have a reader model answer verified questions from the converted text alone, then judge
   against gold with a different model family. This isolates "the converter broke it" from "retrieval missed it" and from
   "the answerer was wrong", and it would have caught the `.xls` and csv-title bugs before the Pi did. Qwen can do this
   for free.
3. **Retrieval and generation reported separately in every gate (tip 10).** The tooling exists; make it a rule that
   no accuracy number is quoted without its right-file rate beside it.
4. **HyDE or query expansion, tested on routing only (tip 11).** One cheap call that rewrites a short, vague spoken
   question into a one-sentence hypothetical answer, searched with FTS5. Test it on the 100 unsealed routing questions
   and the dev rows, offline with Qwen. It only becomes worth considering if the answer budget grows to 10 s; it costs
   about one extra model call (0.5 to 1 s).
5. **Check the wide-CSV chunking (tip 3).** Spreadsheets are a likely demo question type, and a row label lost during
   chunking produces the wrong-row failures we already know. Verify the current state on the stand-in sheets before
   anything else; do not assume it was fixed.

## 3. What we should not take

- **Embeddings or a separate vector store.** Tested; the gain is mild and the Pi cost is large (tips 1 and 7).
- **A reranker on the Pi.** The lexical reranker was negative and a cross-encoder is too slow on a Pi 4 CPU.
- **Related-question suggestions.** Not useful in a pure-audio test.

## 4. Process lessons these tips support

- **Keep sets sealed.** Several of our own gains came from fixing rows we had already inspected (tickets 331 to 333).
  The multi-file set in `eval/multifile/` is the first set written blind of all results; use each system on it once.
- **Measure the shipped configuration.** Most of our benchmark numbers came from the experimental lane, not the build
  we would demo.
- **Count abstentions as a result.** An honest "not in your documents" is a correct answer on a decoy and should be
  scored as one, not as a miss.
