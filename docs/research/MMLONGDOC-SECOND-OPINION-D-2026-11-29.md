# Second Opinion D: Architectural Feasibility, Harness Replacement & Decision Plan for ME4

**Date:** 2026-11-29 | **Target:** ME4 post-deploy branch (Raspberry Pi 4, 4 GB RAM, CPU-only; production LLM `gemini-3.1-flash-lite`, 1M-token context; dev LLM local `Qwen/Qwen3.8-27B`)
**Frozen Release:** `1421c7c` (`me4-rc-2026-11-27`, `release/me4-2026-11-27`) — **untouched** (crash-class fixes only).

**Verification Legend:**
- `VERIFIED (repo)` — Directly observed in this repository (`read_file` / read-only shell on 2026-11-29), cited with `file:line`.
- `UNVERIFIED (search_web, 2026-11-29)` — Synthesized from built-in web search summaries citing external URLs (raw full pages not directly fetched; no shell networking). Prior research A/B external claims are likewise kept `UNVERIFIED`.

---

## Executive Diagnosis (TL;DR)

**Verdict: REDIRECT — Keep the Pi 4 ingest/SQLite layer and voice shell; REPLACE the middle document-answering lane (`file_context` 15 KB chunk choke point + `ask_documents.py`/`doc_answer.py` regex-veto labyrinth) with a 2-tier Whole-Document Long-Context Lane over Gemini 3.1 Flash-Lite + 1 bounded fallback step. Do NOT adopt an external RAG framework.**

Two independent problems explain why two weeks of intensive engineering yielded `16.6%` on MMLongBench-Doc:
1. **Half of the pain is a benchmark illusion (`VERIFIED (repo)`):** ME4 already achieves **27/35 (77.1%)** judge-accepted on the unseen 387-file `standin_c2.zip` (`docs/ME4-RELEASE-MANIFEST-2026-11-27.md:13`) and **27/40 (67.5%)** on `corpus48` (`docs/FROZEN-ADVERSARIAL-CRITIQUE-2026-11-27.md:7`). On 25-PDF MMLongBench-Doc `dev`, at least **33%** (`27/82`) of questions are non-self-contained across a shared corpus (`eval/mmlongdoc/hand_r0_dev.json`), **6%** (`5/82`) hit 2 image-only slide decks with zero extracted text (`out/mmlongdoc/extraction-dev.md:60,65`), and **38%** (`31/82`) require unprinted derived calculations or visual properties (`extraction-dev.md:14`). Even a **gold-page oracle** with zero retrieval errors and zero checks tops out at **39.8%** (`out/mmlongdoc/score-dev-oracle.md:7`).
2. **Half of the pain IS a fundamental architectural mistake (`VERIFIED (repo)`):** ME4 shoves a **1M-token model** (`gemini-3.1-flash-lite`) through a **15 KB (`~3.7k`-token) chunk keyhole** (`per_big=4` + 20 grep lines, `src/voice_agent/rag/dbindex.py:390-392`) with `ThinkingLevel.MINIMAL` (`ask_documents.py:1363`), then passes the output through **2,114 lines** (`ask_documents.py` + `doc_answer.py`) of brittle regex vetoes. The retriever already finds the right file (`37/37` cited matches; gold doc in top-3 for `40/72` `none` rows, `docs/POTENTIAL-IMPROVEMENTS-PARKED.md:155`), yet the chunk keyhole + deterministic vetoes **destroy -23.2 points of answerable accuracy** (`39.8% -> 16.6%`) while broken fallback wiring (`REPLY_SCHEMA` collision + passing filename instead of question to `file_context`, `ask_documents.py:1305,1324,1365`) wastes `0.8` extra calls/turn to rescue only `1/44` rows (`POTENTIAL-IMPROVEMENTS-PARKED.md:148-149`).

---

## 1. Is the Current Architecture Fundamentally Wrong? (Ceiling, Strictness & Trade-off)

### Verdict
**YES — for long documents and mixed office corpora in the 1M-token Flash-Lite era, the current middle lane (`BM25 4-chunk keyhole -> 1 JSON call -> 11 regex vetoes -> refuse`) is structurally misaligned.** Its ingest/SQLite foundation is strong (50–99 MB RSS on Pi 4), but its passage selection and deterministic veto stack now destroy far more correct answers than hallucinations they prevent.

### Measured Evidence (`VERIFIED (repo)`)

| Run / Corpus | Scope (`n`) | Answerable Acc | Unans Acc (`n`) | In-Scope F1 | Outcomes (`acc / chk_fail / none`) | Latency / Calls | Source |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- | :--- |
| **MMLongBench `dev-bare` (Qwen)** | 25 PDFs (`82` ans) | 12.90% | 100.0% (`24`) | 0.210 | `20 / 13 / 76` | 2.0 s / 1.0 calls | `POTENTIAL-IMPROVEMENTS-PARKED.md:148` |
| **MMLongBench `dev-gemini` (bare)** | 25 PDFs (`82` ans) | 11.89% | 95.8% (`24`) | 0.191 | `21 / 22 / 66` | — | `out/mmlongdoc/score-dev-gemini.md:7-28` |
| **MMLongBench `dev-faithful` (Qwen)** | 25 PDFs (`82` ans) | **16.56%** | **100.0%** (`24`) | **0.261** | `23 / 14 / 72` | 3.2 s / 1.8 calls | `out/mmlongdoc/score-dev-faithful.md:7-28` |
| **MMLongBench `dev-oracle` (Qwen)** | Gold pages, no checks (`82`) | **39.78%** | **66.7%** (`24`) | **0.432** | `72 / 0 / 37` | 1.0 call | `out/mmlongdoc/score-dev-oracle.md:7-28` |
| **Sufficiency controls (Qwen lane)** | `corpus48` (`27` docs-only) | 74.1% accpt | — | — | `20 / 4 / 3` | — | `POTENTIAL-IMPROVEMENTS-PARKED.md:7-15` |
| **Pi unseen `standin_c2.zip` (`1421c7c`)** | 387 files (`35` Qs) | 77.1% (60% strict) | — | — | `27 pass / 4 part / 4 fail` | 1.33 s med | `ME4-RELEASE-MANIFEST-2026-11-27.md:13` |

**Where the 23.2-point gap (`39.8% -> 16.6%`) actually lives (`dev-faithful` vs `dev-oracle`, `VERIFIED (repo)`):**
- **`Table` (`n=33`):** `11.36%` -> `38.82%` (**+27.5 pts**); **`Float` (`n=29`):** `10.34%` -> `41.38%` (**+31.0 pts**); **`Layout` (`n=14`):** `6.52%` -> `42.09%` (**+35.6 pts**); **`Pure-text` (`n=40`):** `24.78%` -> `39.78%` (**+15.0 pts**).
- Note that `dev-oracle` used the **exact same `corpus.db` extracted text** (`scripts/bench_mmlongdoc_oracle.py:41-46`, capped at 14k chars) and the **exact same Qwen model** — proving text extraction was NOT the primary blocker (`FOUND-INDEPENDENT-ONLY = 0/82`, `extraction-dev.md:12`).
- Swapping Qwen -> Gemini Flash-Lite inside the current lane actually **hurt** (`11.89%` vs `12.90%`, `22` vs `13` `check_failed`, `score-dev-gemini.md:28`), proving the **harness** — not the LLM — is the bottleneck.

### Ceiling of a Text-Only, Quote-Verified Lane
1. **On 25-PDF MMLongBench-Doc (`n=82`):** Hard upper bound without OCR is **~61%** (`82 - 27 R0 - 5 empty slide decks = 50` reachable, minus ~4–6 visual/logo/map-font rows like `q0941`/`q0240`). A strict verbatim-quote-verified lane hits a lower ceiling of **~35–42%** because `31/82` (`ABSENT-BOTH`, `extraction-dev.md:14`) require derived ratios/deltas across 2–4 financial statement pages, which cannot satisfy `<=3` quotes + strict operand-in-quote checks.
2. **On single-PDF MMLongBench-Doc (official task):** Text-only ceiling is **~45–55%** overall (`~16–20%` pure Chart/Figure vision ceiling + table/layout loss; published Mixtral+OCR was `~25% F1`, while PageIndex Flash hit `85.5–100%` on pure-text lookups only; `UNVERIFIED`, Research A §4).
3. **On real ME4 user corpora (mixed office zip, self-contained questions):** A text-only long-context lane (with OCR enabled for scans/slides) has a realistic ceiling of **80–90%** on answerable factual/table/simple-calc questions.

### Exact Over-Strictness Defects & The Grader Trade-Off
Where the deterministic checks actively destroy correct answers (`VERIFIED (repo)`):
1. **`_key_absent` (`ask_documents.py:691-745`):** Accounts for **6/14 `check_failed`** in `dev-faithful` (`diagnose-dev-faithful.md:51`) and **8/13** in bare. Rejects verbatim-correct answers on `"FY2021"` vs `"fiscal 2021"` (`q1025`), `"Bestbuy"` vs `"Best Buy"` (`q1083`), and currency/unit words (`q0939`). Overfit stop-list literally hardcodes `"alabama"`, `"michigan"`, `"oregon"`, `"openssh"`, `"fy26"` (`ask_documents.py:674-686`), yet silently turns itself off on lowercase Parakeet STT (`FROZEN-ADVERSARIAL-CRITIQUE.md:58`).
2. **`_trim_quote` + `quote_length_ok` (`ask_documents.py:345-360,966`):** Concatenates *all* digits in multi-number answers (`"In 2013 ... 912,524..." -> "2013912524..."`), fails to trim >30-word spreadsheet rows, and caused the majority of **10/20 World Bank table losses** on `standin_c2` (`FROZEN-ADVERSARIAL-CRITIQUE.md:63`).
3. **`names_numbers_ok` (`doc_answer.py:400-426`, `ask_documents.py:964`):** Accounts for **3/14 `check_failed`** in `dev-faithful`; rejects rounded floats (`0.62` vs `0.621244...`) and unit scaling (`912.5 billion`), yet *still* passes negation flips and wrong-year answers (`F04`, `FROZEN-ADVERSARIAL-CRITIQUE.md:57`).
4. **`_eval_calc` (`ask_documents.py:226-286,938-960`):** Demands every numeric constant (even `2`, `100`, `365`) appear verbatim in `file_passages` and exact `str(calc_val)` substring match in `answer`, killing financial ratios and rounded percentages.
5. **Broken `_maybe_fallback` (`ask_documents.py:1279-1350`):** Calls `request(...)` without a custom schema, so `gemini_json_request` enforces `REPLY_SCHEMA` (which lacks `"search"`, breaking fallback search 100% live on Gemini, `F01`); when `fb_file` fires, `context(fb_file)` (`L1324`) searches and greps for the **filename** instead of the **question**! Result: 44 fallback calls rescued **1** row (`POTENTIAL-IMPROVEMENTS-PARKED.md:149`).

**The Strictness Trade-Off (Measured Numbers):**
- Adding retrieval limits + 11 deterministic vetoes (`dev-oracle -> dev-faithful`) **costs -23.2 pts on answerables** (`39.8% -> 16.6%`) and **buys +33.3 pts on unanswerables** (`66.7% -> 100.0%`), for a net **-10.4 pts overall** (`45.9% -> 35.5%`) and **-0.171 F1** (`0.432 -> 0.261`).
- Suppose evaluation day is **80% answerable / 20% unanswerable** (typical professor/benchmark split):
  - **Strict lane (`dev-faithful` profile):** `0.80 * 16.6 + 0.20 * 100.0 = 33.3%` (and even at 70% realistic answerable recall vs 85%, a 15-pt answerable penalty costs `-12.0` overall while +15 pts on unanswerables buys only `+3.0`!).
  - **Balanced lane (`dev-oracle` profile, soft grounding):** `0.80 * 39.8 + 0.20 * 66.7 = 45.2%` (**+11.9 pts net**).
- **Conclusion:** Blanket strictness is **NOT** desirable when the grader rewards answers. Keep **security/routing invariants** (prompt-injection wrapping + line stripping, file-known check, no web hallucination on unreadable files) and **replace the 11 brittle regex vetoes** with prompt-level abstention + lightweight citation verification that logs rather than silently nuking valid rounded/computed answers.

### Concrete Next Step (Q1)
Run a zero-dollar ablation on `scripts/bench_mmlongdoc.py` (disabling `_key_absent`, `_trim_quote`, and strict `names_numbers_ok` on `dev-faithful`) alongside the Day-1 Whole-Doc Flash-Lite experiment (Section 5) to separate retrieval starvation from check-veto loss before writing production code.

---

## 2. Harness & Framework Evaluation for Gemini Flash-Lite's 1M Context

### Verdict
**Adopt Option (a) — Per-Document Long-Context Answering ("FTS5 File-Select -> Whole-Doc / OP-RAG Page-Window -> Gemini 3.1 Flash-Lite") — augmented with a single bounded fallback step from Option (b). Reject all heavyweight external RAG frameworks/apps on the Pi 4; optionally use `Docling` (MIT) offline on a laptop only if borderless PDF tables still fail after whole-doc feeding.**

### Why Whole-Doc Fits Gemini 3.1 Flash-Lite & ME4's Actual Corpus Sizes
- **Actual corpus sizes (`VERIFIED (repo)`, `out/mmlongdoc/extraction-dev.md:41-65`):** Across all 25 PDFs in `corpus25` (`1,039` pages), total extracted text is **2,781,269 chars (~695k tokens)**. Mean per non-empty PDF is **120.9k chars (~30k tokens)**; median is **~63k chars (~16k tokens)**. Only the 5 financial 10-Ks exceed 110k chars, and the single largest PDF (`NIKE_2021_10K.pdf`, 109 pp) is **502,054 chars (~125k tokens)** — just **12.5%** of `gemini-3.1-flash-lite`'s **1,048,576-token** context window (`UNVERIFIED (search_web, 2026-11-29)`).
- **What `DbIndex.file_context` does today (`VERIFIED (repo)`, `dbindex.py:390-392`):** Caps whole-file loading at `whole_max_chars = 15_000` (`~3.7k` tokens), throwing away **97%** of a 10-K and feeding 4 fragmented chunks + 20 grep lines instead.
- **Literature context (`UNVERIFIED (search_web, 2026-11-29)`):** *OP-RAG* (`arXiv:2409.01666`) and *LongRAG* (`arXiv:2406.15319`) show that brute-force dumping an entire *corpus* suffers attention dilution, whereas feeding **coherent larger units or a single selected document in natural order** (20k–100k tokens) beats fragmented small-chunk RAG on multi-hop/cross-section QA while avoiding full-corpus latency/cost.

### 2.1 Architectural Patterns: (a) vs (b) vs (c)

| Pattern | Replaces / Keeps | Pi 4 Cost (Query / Ingest) | Voice Turn Latency | Licence & Maint. | Long-Doc QA Evidence | Migration Risk |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **(a) Per-Doc Long-Context (File-Select -> Whole File / OP-RAG Window)** | **Replaces:** `file_context` 15 KB cap, `ask_documents.py` regex stack, `doc_answer.py`. **Keeps:** `src/voice_agent/rag/` SQLite+FTS5+`FileCard`+readers, `agent_server.py`, voice/web shell. | **Query:** <15 ms SQLite + 20–150 KB HTTPS upload; **~0 extra RAM**. **Ingest:** Unchanged (`50–99 MB` RSS). | **1 LLM call** (~1.2–2.8 s TTFA; <1.8 s on typical <80 KB docs; faster w/ context cache & streaming). | Native ME4 Python + `google-genai` (Apache-2.0, active). | Eliminates intra-doc `R1` (100% on <=125k-tok docs). Matches `dev-oracle` page availability (**39.8%** -> higher w/ full doc + Flash-Lite `LOW` thinking). OP-RAG/LongRAG (`arXiv:2409.01666`, `2406.15319`, `UNVERIFIED`). | **Low** — ~250 LOC `doc_reader.py` + `DbIndex.doc_context`; zero new Pi deps; reversible via branch flag. |
| **(b) Agentic File-Exploration Loop (`list_files`, `grep`, `read_pages`, `calc` — Claude Code / `fs-explorer` style)** | **Replaces:** `ask_documents.py` + `file_context`. **Keeps:** SQLite DB as tool backend + `agent_server.py`. | **Query:** Low RAM/CPU on Pi (tool calls execute SQL/grep in <20 ms). **Ingest:** Unchanged. | **Poor for primary voice:** 3–6 sequential LLM calls = **4–10+ s** (`fs-explorer` ~3.8 s slower than RAG, `UNVERIFIED`, `llamaindex.ai`). | Native or `smolagents` (Apache-2.0) / `google-genai` tool loop. | Strong on exact token/regex/cross-ref & multi-file hops; degrades on messy PDFs/small lite models without strong reasoning (`UNVERIFIED`, `llamaindex.ai`). | **Med** — latency breaches 2 s voice target & 6–8 s give-up cap unless restricted to **1–2 step fallback only**. |
| **(c) Hierarchical Page-Level TOC/Summary Tree (`PageIndex` style)** | **Replaces:** `file_context` chunking + `file_cards.py`. **Keeps:** PDF readers + voice shell. | **Query:** Low Pi RAM, but 2–4 sequential LLM calls. **Ingest:** **High API cost & slow** (~13 s–4.5 m/PDF, `~$0.001/p` -> slow/paid on 500-file day-of zip, `UNVERIFIED`). | **2–4 LLM calls** (~3–6 s); hurts live voice TTFA. | `VectifyAI/PageIndex`: **MIT**, active 2025–26 (`UNVERIFIED`). | `98.7%` FinanceBench; `85.5–100%` on 62 pure-text MMLongBench-V2 lookup Qs (`UNVERIFIED`). **Caveat:** VistaTree ablation found flat selection beat tree-walk (`+1.4 F1`, `UNVERIFIED`), and ME4 has `.xlsx`/`.csv`/`.docx`/`.html`, not just TOC PDFs. | **Med-High** — LLM-at-ingest breaks fast offline/cold day-of zip ingestion and adds multi-call voice latency. |

### 2.2 Existing Frameworks & Self-Hosted RAG Stacks — Option (d) (`UNVERIFIED (search_web, 2026-11-29)` unless noted)

| Framework / Tool | Replaces / Keeps | Pi 4 Cost (Query / Ingest) | Voice Latency | Licence & Maintenance | Long-Doc QA Evidence | Migration Risk & Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **LlamaIndex** | Replaces `rag/` + `ask_documents.py`; keeps voice shell. | Heavy Python deps; default vector stack needs embeddings + vector store (>300–600 MB RAM). | <7 ms framework overhead; same LLM latency as custom code. | **MIT** (core); LlamaParse is paid cloud. Very active. | Benchmarks show RAG accuracy converges with same LLM/chunks; value is plumbing, not reasoning (`scrapingbee.com`, `UNVERIFIED`). | **High / REJECT:** Rewrites working 50 MB SQLite+zipguard+office readers for zero Flash-Lite ceiling gain. |
| **Haystack** | Replaces `rag/` + `ask_documents.py`; keeps voice shell. | Heavy pipeline + optional dense store; extra dep bloat on Pi 4. | <7 ms overhead + LLM calls. | **Apache-2.0**; active (3.x). | Clean typed pipelines; no unique long-doc QA lift over direct `google-genai` calls. | **High / REJECT:** Enterprise pipeline scaffolding solves a problem ME4 does not have. |
| **LangChain / LangGraph** | Replaces `ask_documents.py` + `agent.py` orchestration. | Broad dependency tree + graph state overhead on Pi. | Higher middleware overhead; multi-step graphs hurt voice TTFA. | **MIT**; mature (1.x), very active. | Same underlying RAG ceiling (`UNVERIFIED`); overkill next to existing Pipecat pipeline (`agent.py:17-38`, `VERIFIED (repo)`). | **High / REJECT:** Duplicates Pipecat + `google-genai` already in ME4. |
| **DSPy** | Replaces hand-written prompts in `ask_documents.py`/`sufficiency.py`. Keeps all ingest & voice code. | **0 Pi query cost** if compiled prompts exported; moderate dev compute offline. | Same as 1 Flash-Lite call. | **MIT** (Stanford NLP); active (3.x). | Strong at optimizing prompts against programmatic metrics (`dspy.ai`, `UNVERIFIED`). | **Low-Med / DEFER:** Useful *after* architecture switch, not a substitute for removing the 15 KB chunk keyhole. |
| **smolagents** | Replaces `ask_documents.py` with CodeAgent loop. Keeps `DbIndex`. | Light Python footprint; executes Python snippets (security/sandbox risk on untrusted docs!). | 2–5 sequential calls (~3–8 s) -> too slow for primary voice. | **Apache-2.0** (Hugging Face); active. | Good for code-computed table math (`UNVERIFIED`), but Flash-Lite code-exec loops add latency & injection surface. | **Med / REJECT as primary:** Use ME4's own safe AST `_eval_calc` (relaxed) or 1-step tool call instead. |
| **Docling (IBM)** | Replaces PDF/office text extraction (`readers.py`) **only**. Keeps retrieval & answering. | **Unusable on Pi 4:** `1.4–2 GB` deps + `0.5–1 GB` weights + `1–2 GB` RAM; ~3.1 s/p x86 CPU (`VERIFIED` in Research B §3). | **0 ms query** if run offline on laptop -> Markdown shipped to Pi. | **MIT**; very active (2024–26). | Top-tier MIT TableFormer borderless table + DocLayNet reading order (`UNVERIFIED`). | **Low (laptop-only) / OPTIONAL:** Keep `pypdfium2` on Pi; use Docling *only* as optional laptop offline ingest for dense 10-K PDFs. |
| **RAGFlow (DeepDoc)** | Replaces entire `rag/` + retrieval + answering. | **Fails Pi 4:** Docker + Elasticsearch/Infinity + embedding servers (multi-GB RAM). | Server hops + dense/rerank overhead. | **Apache-2.0**; active. | Strong template-based atomic table chunking (`Research B §2.2`), no fixed single score. | **Extreme / REJECT:** Cannot fit 4 GB Pi 4; borrow only its *atomic table* chunking idea. |
| **Open WebUI** | Replaces UI + RAG backend. | **Fails Pi 4 (4 GB) alongside voice stack:** ~1–2 GB RAM + embeddings/vector DB (`UNVERIFIED`). | Web-chat focused, not <2 s voice streaming. | **BSD-3 + v0.6.6 branding restriction** (>50 users, `openwebui.com`, `UNVERIFIED`). | Generic chunk-embed RAG; weak on long-doc tables/abstention. | **Extreme / REJECT:** Web dashboard, wrong form factor & RAM class. |
| **AnythingLLM** | Replaces ingest + LanceDB RAG. | ~1–2 GB RAM Node.js server + LanceDB + local embedder CPU spikes (`UNVERIFIED`). | Extra HTTP/Node hop + chunk RAG. | **MIT** (core); active. | Standard workspace chunk RAG; no long-doc QA benchmark edge. | **High / REJECT:** Heavy Node stack on 4 GB Pi, inferior to SQLite FTS5 + whole-doc. |
| **Khoj** | Replaces personal doc search + assistant. | Heavy Django/Postgres/pgvector + embeddings (>1–2 GB RAM). | Too heavy for Pi 4 voice turn. | **AGPL-3.0** (`UNVERIFIED`). | Personal notes search, not long-doc financial/table QA. | **Extreme / REJECT:** AGPL + heavy server stack. |
| **PrivateGPT** | Replaces offline RAG stack. | Designed for local LLM/embeddings; LlamaIndex wrapper underneath (`UNVERIFIED`). | Slow on Pi 4 CPU. | **Apache-2.0**; lower velocity vs core LlamaIndex. | Standard chunk RAG; solves offline-LLM privacy, not ME4's Flash-Lite cloud lane. | **High / REJECT:** Wrong problem (ME4 uses cloud Flash-Lite, not local Pi LLM). |
| **Verba (Weaviate)** | Replaces RAG frontend + Weaviate vector DB. | **Fails Pi 4:** Weaviate vector DB + frontend overhead. | Vector DB + web app overhead. | **BSD-3-Clause**; maintained by Weaviate. | Demo RAG app; no long-doc QA advantage. | **Extreme / REJECT:** Unnecessary vector server. |
| **txtai** | Replaces SQLite FTS5 + embeddings. | Leanest external option (SQLite-backed), ~150–400 MB w/ small embeddings (`UNVERIFIED`). | Fast (<50 ms), similar to FTS5. | **MIT**; actively maintained. | Solid lightweight semantic search, but chunk-level RAG still suffers `per_big` fragmentation unless paired w/ whole-doc reading. | **Med-High / REJECT:** ME4 *already has* a 50 MB SQLite FTS5 + multi-format DB (`DbIndex`); migrating burns 3 days for no long-doc gain. |

### Why Option (a) + Bounded (b) Fallback Wins
1. **Fixes the actual measured bottleneck (`37/37` file match, `40/72` gold-in-top-3 `none` rows):** ME4's FTS5 already picks the right file cheaply on Pi 4 (<15 ms, 50–99 MB RSS). Feeding the **whole selected file** (up to ~400k chars / ~100k tokens, or OP-RAG ordered top-15 pages for >400k-char mega-files) into `gemini-3.1-flash-lite` immediately unlocks multi-page tables, cross-references, headers/units, and layout structure in **1 LLM call**.
2. **Zero Pi 4 RAM/ingest regression:** Unlike Docling-on-Pi, RAGFlow, Open WebUI, or embedding DBs, Pi 4 runtime stays pure Python + SQLite (<100 MB RSS) and cold ingest on 387 files stays ~4.5 min with no per-page ingest LLM calls (unlike PageIndex).
3. **Fits 3 working days and preserves the frozen release:** ~250 LOC of clean `doc_reader.py` + `DbIndex.doc_context` replaces ~2,114 LOC of fragile regex machinery on a feature branch.

### What to REMOVE / DELETE from ME4 (on the New Branch)
Do not pile new code onto the existing veto stack — **delete/retire** these components in the new lane:
1. **`_key_absent`, `_key_tokens`, `_KEY_STOP`** (`ask_documents.py:577-745`) — kills valid spelling/unit variants (`6/14` `check_failed`) and carries corpus-overfit proper nouns (`"alabama"`, `"michigan"`, `"oregon"`, `"openssh"`, `"fy26"`).
2. **`_trim_quote` & `quote_length_ok` hard veto** (`ask_documents.py:345-360,966`) — digit-concatenation bug killed World Bank spreadsheet rows (`F10`).
3. **`names_numbers_ok` hard veto** (`doc_answer.py:400-426`, `ask_documents.py:964`) — rejects rounded/scaled floats and computed ratios (`3/14` `check_failed`) while missing negation/year swaps (`F04`).
4. **Hard-veto `overlap_ok`, dead `_row_key_check`, and legacy `doc_answer.py` (`737` LOC)** (`ask_documents.py:364,500-575,968-975`).
5. **Broken `_maybe_fallback`** (`ask_documents.py:1279-1350`) — `REPLY_SCHEMA` collision (`F01`) + passing filename as query (`L1324`); replace with a clean 1-step escalation with its own explicit schema.
6. **`whole_max_chars=15_000` & `per_big=4` artificial truncation** (`dbindex.py:390-391`) — replace with `doc_context(whole_max_chars=400_000, max_pages_big=15)`.
- **KEEP (do NOT delete):** `<untrusted_document>` framing + line-by-line directive stripping (fix `F08` so one cell doesn't erase a whole chunk), `file_known` check, `DbIndex` thread lock (`F21`), `FileCard` metadata (`source_year` / `date_min` / `date_max` for sufficiency), `zipguard.py`, unsupported-file check (`F16`), and soft citation logging (quotes/pages logged for `judge_eval.py` faithfulness, not hard-vetoing valid answers).

---

## 3. Voice Latency Architecture (~2 s First Audio with 1M-Context Flash-Lite)

### Verdict
**Achievable with 1-call Whole-Doc Streaming + Contextual Speak-First Filler (no multi-turn agent loop on the synchronous path).** The biggest hidden latency win in ME4 right now is removing **JSON-buffered blocking** (`ask_documents.py:1369`).

### Evidence & Realistic Latency Budget
Measured repo baselines (`VERIFIED (repo)`):
- VAD + Parakeet transcript ready: **~1.0–1.3 s** (`docs/LATENCY.md:13`).
- Warm `gemini-3.1-flash-lite` (300 s keep-alive, short prompt): **p50 0.98 s, p90 1.31 s** (`docs/LATENCY.md:23`); `standin_c2` Pi median first answer: **1.33 s** (`docs/ME4-RELEASE-MANIFEST-2026-11-27.md:13`).
- TTS first audio: **~0.4–0.7 s** (`docs/LATENCY.md:16`).
- External Flash-Lite metrics (`UNVERIFIED (search_web, 2026-11-29)`): `gemini-3.1-flash-lite` P50 TTFT **~0.51 s** on short prompts (`openrouter.ai`), output speed **~300+ tok/s** (`blog.google` / `layerlens.ai`), ~2.5× faster TTFT than prior Flash generations.

| Stage / Document Size Class | Prompt Tokens (Approx.) | Expected Flash-Lite TTFT (Est.) | Streaming TTS Start (Post-Transcript) | Speak-First Filler Behaviour | Total Perceived Wait |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Tier 1: Small/Medium Doc** (<=80 KB; ~80% of real office/md/html/short PDFs) | 1k–20k tok | **0.6–1.2 s** (`VERIFIED` short + prefill est.) | **1.0–1.7 s** (first sentence streams immediately!) | **Silent** (under 1.8 s stall threshold, `LATENCY.md:112`) | **~1.5–2.2 s** (matches ME4 target!) |
| **Tier 2: Full Long PDF / 10-K** (80–450 KB; 20–100 pp) | 20k–115k tok | **1.3–2.5 s** uncached / **0.7–1.2 s** cached (`est.`) | **1.8–3.0 s** uncached / **1.2–1.7 s** cached | At **0.8–1.2 s**, speak deterministic contextual `say`: *"Checking the Nike 2021 10-K..."* (from `FileCard.title`, **0 extra LLM calls**) | **~1.2 s** to contextual ack; **~2.5 s** to real answer (well under 4 s UX degradation, `LATENCY.md:30`) |
| **Tier 3: Escalation** (Pass 1 `NOT_FOUND` or >450 KB mega-file) | 10k–40k tok (2nd file or OP-RAG 15 pp) | +1.0–1.8 s (1 extra call max) | **3.5–5.5 s** total | Speak *"Let me check another file..."* at start of Pass 2 | **<= 6.0 s** (inside `DOCS_TURN_BUDGET_S=6.0`, fix `F13` wall-clock budget) |

### Three Concrete Latency Design Changes
1. **Kill JSON-buffered blocking via Answer-First Streaming:** Today `ask_documents.py:1369` requests a full JSON blob (`status, file, quotes, calc, answer`), forcing the Pi to wait for the *entire* response before TTS synthesizes word 1. Instead, stream `gemini-3.1-flash-lite` in a two-part plain format:
   - Line 1–2: Spoken answer ONLY (max 2 short sentences; starts with `NOT_IN_DOCS` if absent — buffered for the first 4 tokens / ~30 ms to detect `NOT_IN_DOCS` before pushing to TTS!).
   - Delimiter `---META---` followed by compact JSON (`file`, `pages`, `quote`, `calc`, `web_question`) parsed after speech starts for logging, citations, and `_maybe_supplement`.
   - **Latency saved:** Cuts **300–800 ms** of JSON-generation wait on every accepted turn!
2. **Deterministic Contextual Filler (Zero LLM Cost):** When FTS5 selects a large doc (>80 KB) that will take >1.3 s to prefill, emit a flushed `say` at `t=0.8 s` using `FileCard.title` (*"Checking your Costco 2021 10-K..."*). Zero extra LLM call, eliminates awkward dead air, and keeps `first_real_audio_ms` cleanly separated (`BENCHMARK-PROTOCOL-IDEATION.md:66`).
3. **Gemini Context Caching for Repeated Doc Hits:** During an evaluation session where the user asks multiple questions over the same corpus/large PDFs, Gemini's implicit/explicit caching (`$0.025/1M` read vs `$0.25/1M` input — **90% discount**, `UNVERIFIED (search_web, 2026-11-29)`) cuts both prefill latency and cost on repeat queries against large files.

### Concrete Next Step (Q3)
Benchmark streaming TTFT of `gemini-3.1-flash-lite` at 10k, 40k, and 100k input tokens (cold vs cached) inside the Day-1 script (`seconds` to first token + total seconds) so latency is measured, not guessed, before wiring TTS streaming.

---

## 4. What Should the Evaluation Be?

### Verdict
**Stop optimizing ME4's product architecture against MMLongBench-Doc's raw shared-corpus headline.** Demote MMLongBench-Doc, MiMoTable, and FRAMES to **secondary stress tests** (with honest scope filters), and make a small, hand-checkable **ME4-Core-80** suite built from this repo's own mixed-format corpora and sufficiency sets the **primary optimization target**.

### Why MMLongBench-Doc, MiMoTable & FRAMES Are the Wrong Primary Target (`VERIFIED (repo)`)

| External Benchmark | Mismatch with Real ME4 Product (`docs/ME4-SPEC.md:7`) | Proper Role for ME4 |
| :--- | :--- | :--- |
| **MMLongBench-Doc** (`eval/mmlongdoc/`) | Official task is **1 PDF/question**; pooling 25 PDFs makes **>=33%** (`27/82`) anaphoric/impossible (`"this report"`, `"the second page"`, `hand_r0_dev.json`), **~20%** require vision (charts/figures/logo colors), **6%** hit 2 image-only slide decks, and **38%** (`31/82`, `extraction-dev.md:14`) require unprinted multi-statement financial ratios. | **Secondary stress test ONLY:** Keep `scripts/bench_mmlongdoc.py`, add `--doc-scoped` (single-PDF mode) + report **self-contained non-empty** slice separately so long-PDF reading gains aren't masked by R0/vision ceilings. |
| **MiMoTable (En)** (`BENCHMARK-PROTOCOL-IDEATION:14`) | Heavy on vertically merged `.xlsx` headers (`openpyxl read_only=True` drops them, `F28`), 4-file joins (`n_files=3`), and out-of-scope `Edit`/`Visualize` ops. | **Secondary spreadsheet stress test** (QA ops only: Lookup/Calc/Compare/Reason) if spreadsheets are a known weak spot. |
| **FRAMES** (`BENCHMARK-PROTOCOL-IDEATION:15`) | Ships Wikipedia URLs (live web fallback cheats unless disabled) and 4–15 hop trivia chains; zero real office-zip formats unless artificially converted. | **Drop from 3-day optimization loop**; use only later as a synthetic multi-file-hop test if needed. |

### Proposed Primary Benchmark: `ME4-Core-80` (Hand-Checkable, Built in <2 Hours from Existing Repo Assets)
Freeze a **40-row `dev` / 40-row `test`** stratified split (all self-contained, realistic spoken questions over mixed office zips already in the repo/HF package — zero new scraping):

| Stratum | Rows (dev / test) | Exact Source Already in Repo | What It Tests |
| :--- | :---: | :--- | :--- |
| **1. Mixed-format direct doc facts & simple math** | 20 (`10 / 10`) | `docs/ME4-SPOKEN-QUESTIONS.md` (`g2-d01..d30`: PDF, xlsx, csv, html, docx, md; includes `g2-d08, d13, d17` deltas/comparisons) | Core ME4 spec: short spoken answers from mixed office files. |
| **2. Sufficiency & doc+web handoff** | 20 (`10 / 10`) | `eval/sufficiency/implicit_compound*.jsonl` (`10` `docs_only_control` + `10` `needs_web` stale/missing_half/conflict; preserves existing `split`) | Doc acceptance rate (currently loses `7/27` controls!) + honest web handoff. |
| **3. Long-PDF text & table reading (self-contained)** | 16 (`8 / 8`) | `eval/mmlongdoc/questions.jsonl` **excluding** `hand_r0_dev.json` non-self-contained rows, 3 vision rows, and empty decks (`12` answerable + `4` unanswerable) | Real long-PDF (20–109 pp) navigation & table math without the 33% R0 illusion. |
| **4. Paraphrase, IDs, Taglish & unanswerables** | 14 (`7 / 7`) | `config/eval/rag_golden.jsonl` (`para-1..6`, `id-1..3`, `tag-1..3`, `unans-1..4`) | Paraphrase robustness, code/ID recall (`ERR-408`), Taglish, clean abstention. |
| **5. Real failure traps & edge cases** | 10 (`5 / 5`) | `docs/ME4-SPOKEN-QUESTIONS.md` (`g2-t01..t08` traps) + `REPORT6`/`standin_c2` edge cases (wide float rounding, duplicate basenames, unsupported `.odt`, prompt injection, 2-file compare) | Regressions that actually broke on Pi (`F03, F08, F10, F11, F16, F18`). |

### Proposed Metric (Replaces Distorted Single-Number Headline)
Score every row offline via existing calibrated **`scripts/judge_eval.py`** (`Qwen/Qwen3.8-27B`, `$0`, >=90% agreement with hand audit on 20-row calibration) and track **4 explicit numbers** (no hiding behind blanket refusal):
1. **`AnsAcc`** — Correctness on answerable rows (Target: **>= 75%** on `ME4-Core-80`, **>= 35%** on MMLongBench shared-corpus `dev` / **>= 55%** self-contained).
2. **`UnansAcc`** — Honest abstention on unanswerable/trap rows (Target: **>= 85%**; false-accept rate <= 15%).
3. **`Utility = AnsAcc - 1.5 * WrongAnswerRate`** — Rewards answering correctly while penalizing hallucinations 1.5× harder than silence (prevents both reckless guessing and `72/109`-silence gaming).
4. **`TTFA p50 / p95`** — Time to first **real** answer audio (`first_real_audio_ms`, Target: **p50 <= 2.2 s, p95 <= 4.0 s**) + Pi 4 peak RSS (**<= 200 MB**).

---

## 5. Three-Working-Day Staged Decision Plan (Pi 4 Safe, Frozen Release Untouched)

**Branch & Release Discipline:**
- `release/me4-2026-11-27` (`1421c7c`) stays **100% FROZEN** (touch ONLY for crash-class bugs like `F21` `DbIndex` thread lock if needed before demo).
- All experimental work goes on a new branch **`exp/wholedoc-lane`** off `exp/sufficiency`.

### 5.1 Ranked Changes (Expected Value / Effort × Risk) & Existing-Harness Measurement

| Rank | Change | Value / Effort / Risk | Exact Measurement with Existing Harness |
| :---: | :--- | :---: | :--- |
| **1** | **Whole-Doc `DbIndex.doc_context` (<=400k chars; OP-RAG 15 pp above) + delete regex veto stack (`_key_absent`, `_trim_quote`, strict `names_numbers_ok`)** | **Very High / S–M / Low** | `scripts/bench_mmlongdoc.py score --tag dev-wholedoc` vs `dev-faithful` (`16.6%` / `0.261 F1`) & `dev-oracle` (`39.8%` / `0.432 F1`); `eval/sufficiency/` control acceptance (`20/27` -> `>=25/27`). |
| **2** | **Answer-first streaming (`doc_reader.py`) + deterministic `FileCard.title` filler + Gemini context caching** | **High / S / Low** | Log `ttft_ms`, `first_real_audio_ms`, and `full_answer_ms` on `me4_pi_turns.py` + `pi_health.py` (target `p50 <= 2.2 s`, `p95 <= 4.0 s`, RSS `<= 200 MB`). |
| **3** | **Fix file ranking (`F23` distinct-term coverage) + thread lock (`F21`) + line-level directive strip (`F08`) + unsupported-file check (`F16`)** | **High / S / Very Low** | `cited file == doc_id` rate on `bench_mmlongdoc.py` (keep `>=95%`) + `ME4-Core-80` edge stratum (`edge-xls-2`, `edge-unsupported-1`, prompt-injection tests). |
| **4** | **Build frozen `ME4-Core-80` + `--doc-scoped` flag on `bench_mmlongdoc.py`** | **High (eval clarity) / XS / None** | Paired A/B of `exp/wholedoc-lane` vs frozen `1421c7c` via `scripts/judge_eval.py` (`AnsAcc`, `UnansAcc`, `Utility`). |
| **5** | **Clean 1-step catalog escalation (`FALLBACK_SCHEMA` fixing `F01`, query-not-filename fixing `ask_documents.py:1324`, wall-clock budget `F13`)** | **Med-High / S / Low** | Fallback rescue rate on `bench_mmlongdoc.py` (currently `1/44`!) + worst-case latency `<= 6.0 s`. |
| **6** | **Fix `.zip --ocr` (`T5`)** *(and optional laptop-only `Docling` ingest only if 10-K tables still fail after Rank 1)* | **Medium / M / Low–Med** | Re-ingest `corpus25` with `--ocr` -> verify 2 empty slide decks get >0 chunks & recover their 5 dev rows (`q0251, q0264, q0275, q0277, q0280`). |

### 5.2 Day-1 Decisive Experiment (Settles the Whole Direction in ~3 Hours, Total Spend < $1.00 USD)

Build a ~120-line standalone script `scripts/bench_mmlongdoc_wholedoc.py` modeled directly on `scripts/bench_mmlongdoc_oracle.py` so it emits the exact `out/mmlongdoc/run-<tag>.jsonl` schema scored by `scripts/bench_mmlongdoc.py score`.

| Arm | What Runs | Scope | Exact Estimated Cost (USD) | What It Settles |
| :--- | :--- | :--- | ---: | :--- |
| **Arm 0a** *(done)* | `dev-faithful` (Qwen, 15 passages + 11 regex checks) | 109 `dev` rows | **$0.00** | Baseline: `16.6%` ans / `100%` unans / `0.261` F1. |
| **Arm 0b** *(free)* | `dev-faithful-nochecks` (Qwen, same 15 passages, **disable** `_key_absent`, `_trim_quote`, `names_numbers_ok`, strict `calc`) | 109 `dev` rows | **$0.00** | Exact point loss caused by regex vetoes alone vs retrieval starvation. |
| **Arm 1a** *(paid)* | **Whole-Doc `gemini-3.1-flash-lite`** (`ThinkingLevel.LOW`, soft prompt grounding, NO regex vetoes): FTS5 top-1 file -> full extracted text (capped at 450k chars / ~115k tok; log TTFT, total `seconds`, tokens) | **50 stratified `dev` rows** (`35` reachable answerables across Text/Table/Layout/Float + `15` unanswerables) | **~$0.77 uncached** / **~$0.30–$0.40 cached** *(3.0M in @ $0.25/1M + 0.015M out @ $1.50/1M; `UNVERIFIED` pricing)* | Whether Whole-Doc Flash-Lite breaks the chunk ceiling AND stays <=3 s latency without destroying abstention. |
| **Arm 1b** *(paid, conditional)* | Same Whole-Doc Flash-Lite in **`--doc-scoped`** mode (gold PDF text) ONLY on the ~10–12 rows of those 50 where FTS5 top-1 != gold doc | ~12 rows | **~$0.18 uncached** *(0.72M in)* | Separates file-selection errors from whole-doc reading errors. |
| **TOTAL DAY-1 SPEND** | | | **<= $0.95 worst-case uncached (~$0.45–$0.55 cached)** | **Strictly under $1.00 USD.** |

**Day-1 Kill / Go Gate:**
- **GO (proceed to Day 2–3 replacement):** Arm 1a achieves **>= +18 pts** over Arm 0a on the 35 reachable answerables (equivalent to **>= 35%** overall `dev` / **>= 55%** self-contained), **>= 80% unanswerable accuracy**, and **median latency <= 3.0 s**.
- **GO WITH LIGHT GUARD:** If Arm 1a hits the answerable target but `UnansAcc < 80%`, add a 1-rule citation/abstention prompt refinement + lightweight verification (not the 11 regexes) on Day 2.
- **KILL (abandon whole-doc; keep chunk RAG + targeted fixes):** If Arm 1a gains **< +10 pts** over Arm 0b OR median Flash-Lite latency exceeds **5.0 s**, stop immediately and instead land Research A/B's smallest wins (`P6` normalization + `F01` schema fix + `F10`/`F11` fixes + `per_big=8` + T5 `.zip --ocr`).

### Staged 3-Day Schedule (If Day-1 GO Passes)

| Day | Deliverable & Files (`exp/wholedoc-lane`) | Measurement on Existing Harness | Kill / Exit Criterion |
| :--- | :--- | :--- | :--- |
| **Day 1** | Run **Arm 0b** (free Qwen ablation) + **Arm 1a/1b** (`bench_mmlongdoc_wholedoc.py`, <$1 USD); add `--doc-scoped` flag to `bench_mmlongdoc.py`; assemble frozen **`ME4-Core-80`** manifest (`eval/me4_core80.jsonl`). | `scripts/bench_mmlongdoc.py score --tag dev-wholedoc` + latency percentiles (p50/p90/max). | Day-1 GO gate above (otherwise switch to Kill fallback on Day 2). |
| **Day 2** | 1. Add `DbIndex.doc_context(whole_max_chars=400_000, max_pages_big=15)` with improved file ranking (`max_score + term_coverage`, fixing `F23`) & thread lock (`F21`). 2. Build clean **`doc_reader.py` (~250 LOC)** with **answer-first streaming** (`NOT_IN_DOCS` 4-token peek + `---META---` JSON tail), Gemini context caching, line-level directive stripping (`F08`), and **ZERO** `_key_absent`/`_trim_quote`/`names_numbers_ok` vetoes. 3. Wire behind `--doc-lane wholedoc` in `agent_server.py`. | Run full `ME4-Core-80` (`dev` 40 rows) + `eval/sufficiency/` (100 rows, checking control acceptance jumps from `20/27` -> `>=25/27`) + MMLongBench `dev` (`109` rows via Qwen/Flash-Lite). | `ME4-Core-80` `dev` `AnsAcc >= 75%`, `UnansAcc >= 85%`, `Utility` beats frozen `1421c7c` by `>= +10 pts`; 0 regressions on `sufficiency` controls. |
| **Day 3** | 1. Add **1-step bounded escalation** on `NOT_IN_DOCS` (catalog file-pick with explicit `FALLBACK_SCHEMA` fixing `F01`, searching with the *question* not filename, max 1 retry inside wall-clock `DOCS_TURN_BUDGET_S=6.0` fixing `F13`). 2. Wire deterministic contextual filler (*"Checking `<FileCard.title>`..."* for >80 KB docs) + unsupported-file check (`F16`). 3. Fix `.zip --ocr` (`T5`) if time permits. 4. Run **held-out `ME4-Core-80` `test` (40 rows)** + **Pi 4 live check** (`pi_health.py` + `me4_pi_turns.py`). | Paired A/B vs frozen `1421c7c` on `ME4-Core-80` `test` + MMLongBench `dev` + Pi 4 telemetry (`first_real_audio_ms`, RSS, temp, throttle `0x0`). | Ship-ready only if `AnsAcc >= 75%`, `UnansAcc >= 85%`, Pi `p50 <= 2.2 s`, `p95 <= 4.0 s`, peak RSS `<= 200 MB`. Keep `1421c7c` as rollback tag. |

---

## Sources & Verification Log

- **Repository Primary Evidence (`VERIFIED (repo)`, read 2026-11-29):** `pipeline/src/voice_pipeline/ask_documents.py`, `pipeline/src/voice_pipeline/doc_answer.py`, `pipeline/src/voice_pipeline/agent_server.py`, `pipeline/src/voice_pipeline/agent.py`, `src/voice_agent/rag/dbindex.py`, `src/voice_agent/rag/file_cards.py`, `scripts/bench_mmlongdoc.py`, `scripts/bench_mmlongdoc_oracle.py`, `scripts/me4_ask_eval.py`, `docs/ME4-SPEC.md`, `docs/MMLONGDOC-BENCH.md`, `docs/LATENCY.md`, `docs/ME4-RELEASE-MANIFEST-2026-11-27.md`, `docs/ME4-POSTDEPLOY-STATE-2026-11-27.md`, `docs/POTENTIAL-IMPROVEMENTS-PARKED.md`, `docs/BENCHMARK-PROTOCOL-IDEATION-2026-11-27.md`, `docs/FROZEN-ADVERSARIAL-CRITIQUE-2026-11-27.md`, `docs/ME4-SPOKEN-QUESTIONS.md`, `docs/research/MMLONGDOC-RESEARCH-A-2026-11-28.md`, `docs/research/MMLONGDOC-RESEARCH-B-2026-11-28.md`, `out/mmlongdoc/score-dev-{faithful,oracle,gemini}.md`, `out/mmlongdoc/diagnose-dev{,-faithful}.md`, `out/mmlongdoc/extraction-dev.md`, `out/mmlongdoc/corpus25/ingest.json`, `eval/mmlongdoc/hand_r0_dev.json`, `eval/sufficiency/implicit_compound_v2.jsonl`, `config/eval/rag_golden.jsonl`.
- **External Claims (`UNVERIFIED (search_web, 2026-11-29)` — synthesized from web search summaries citing these URLs):**
  - Gemini 3.1 Flash-Lite 1M context, pricing (`$0.25/1M` in, `$1.50/1M` out, `$0.025/1M` cache read), TTFT/throughput: `https://ai.google.dev/gemini-api/docs/pricing`, `https://blog.google`, `https://openrouter.ai`, `https://artificialanalysis.ai` (accessed 2026-11-29).
  - OP-RAG (`arXiv:2409.01666`), LongRAG (`arXiv:2406.15319` / `2410.18050`): `https://arxiv.org/abs/2409.01666`, `https://arxiv.org/abs/2406.15319` (accessed 2026-11-29).
  - Agentic file search (`fs-explorer` vs RAG ~3.8 s latency delta) & PageIndex: `https://www.llamaindex.ai`, `https://pageindex.ai`, `https://github.com/VectifyAI/PageIndex` (accessed 2026-11-29).
  - Framework licences, maintenance & Pi RAM footprints (LlamaIndex, Haystack, LangChain, DSPy, smolagents, Open WebUI v0.6.6 branding clause, AnythingLLM, Khoj AGPL, PrivateGPT, Verba, txtai): `https://dspy.ai`, `https://huggingface.co`, `https://openwebui.com`, `https://anythingllm.com`, `https://github.com` (accessed 2026-11-29).

---

RECOMMENDATION:
REDIRECT on branch `exp/wholedoc-lane` (keep `1421c7c` frozen): KEEP ME4's Pi-lean SQLite/FTS5 ingest & voice shell, REJECT external RAG frameworks (too heavy for 4 GB Pi 4, no accuracy edge), and REPLACE the middle lane (`file_context`'s 15 KB/4-chunk choke point + `ask_documents.py`/`doc_answer.py`'s 2,114-LOC regex veto stack) with **Option (a): FTS5 File-Select -> Whole-Document Long-Context Streaming on Gemini 3.1 Flash-Lite** (whole file up to 400k chars, OP-RAG 15-page window above that, plus 1 bounded fallback step).
DELETE `_key_absent`, `_trim_quote`, strict `names_numbers_ok` vetoes, and the broken `REPLY_SCHEMA`/filename-query fallback; keep prompt-injection stripping, `file_known`, and soft citation logging.
Switch from JSON-buffered output to answer-first streaming + deterministic `FileCard.title` contextual filler to hold ~1.5–2.5 s voice TTFA.
Demote MMLongBench-Doc/MiMoTable/FRAMES to secondary stress tests and optimize on a hand-checkable **ME4-Core-80** suite (built from existing repo sets) scored by `AnsAcc`, `UnansAcc`, and `Utility = AnsAcc - 1.5*WrongRate`.
Run the Day-1 decisive experiment first (`bench_mmlongdoc_wholedoc.py` on 50 stratified `dev` rows + free Qwen no-checks ablation; total cost <= **$0.95 USD**, ~$0.45 cached); proceed to Days 2–3 only if answerable accuracy jumps >= +18 pts with >= 80% unanswerable accuracy and <= 3.0 s median latency.
