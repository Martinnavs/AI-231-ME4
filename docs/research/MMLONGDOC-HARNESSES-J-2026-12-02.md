# Research J: Best-Performing Harnesses on MMLongBench-Doc (as of 2026-12-02) & What ME4 Should Adopt

**Date:** 2026-12-02 | **Author:** `agy` (research, read-only) | **Target:** ME4 Raspberry Pi 4 Voice Document Agent (`gemini-3.1-flash-lite`, TTFA ~1–2 s, total ~4–6 s)
**Verification Standard:** Repo files/logs read directly are marked `VERIFIED (repo)`. External benchmark/paper/API numbers come from `search_web` grounding on primary sources (arXiv, ACL Anthology, OpenIXCLab/HF, GitHub, Google AI docs) without raw PDF/HTML fetch (shell networking prohibited) and are marked `UNVERIFIED (search_web -> <source>, 2026-12-02)`. Cells where the primary figure was not retrieved are marked `NR` (not reported/retrieved); no numbers are fabricated.

---

## Executive Summary & Uninhibited Verdict

**Plain bottom line: ME4's text-only whole-document pipeline is structurally leaving ~15–25 percentage points on the table—not because we lack an agent loop, and not because `gemini-3.1-flash-lite` is weak, but because we are stripping PDFs down to lossy text before sending them to a natively multimodal VLM.**

Four hard numbers from the literature and our own repo force this conclusion:
1. **The late-2026 SOTA on MMLongBench-Doc is 71.6% ACC / 70.0% F1 (`DocFS` + Qwen3.5-Plus, Nov 2026) and 71.4% ACC (`DocAtlas` + GPT-5.4, Aug 2026), well above human experts (65.8%)** — *but* those agentic harnesses take **43.9 s to 359.9 s per question** and **143K–218K tokens/Q** (`DocFS` vs `DocLens`, `UNVERIFIED`). They are **7×–60× too slow** for ME4's 4–6 s voice budget.
2. **Single-pass native-vision VLMs (NO agent loop) already hit 53.3%–66.6% ACC on full MMLongBench-Doc**: `Gemini-2.5-Flash` vanilla = **53.3%**, `Qwen3.5-4B` direct = **54.4%**, `Gemini-2.5-Pro` vanilla = **56.6%**, `Gemini 3 / 3.1 Pro` = **60.5%**, `Nemotron 3.5 Super VL` = **66.63% ACC / 66.20% F1** (`UNVERIFIED`). Flash-class single-call vision ALREADY beats every 2024 frontier model and beats ME4's text-only Flash-Lite (`~39%` official / `42–44%` clean on filtered text rows) **even while answering all the hard vision rows ME4 excludes**.
3. **Controlled same-model ablations prove vision alone is worth `+11 to +14 pp` overall (and `+12 to +23 pp` on Table/Chart/Figure/Layout)**: In Ma et al. (2024), identical `GPT-4o` dropped from **40.8–42.8% ACC / 42.7–44.9% F1** (page images) to **30.1% ACC / 30.5% F1** (Tesseract OCR text): `-11.9 pp` Table, `-16.8 pp` Chart, `-21.7 pp` Figure, `-22.6 pp` Layout (`UNVERIFIED`). In `DocLens` (2025), zooming into high-res page elements gave `Gemini-2.5-Flash` **`+23.5%` on Charts and `+6.9%` on Tables** (`UNVERIFIED`). In ME4's own datasets (`VERIFIED (repo)`), **29.3% (24/82)** of "in-scope" dev rows are vision/extraction-damaged, and **22% of `disjoint60` answerables contain Chart/Figure evidence + 40% contain Tables**!
4. **Sending PDFs / selected page JPEGs to `gemini-3.1-flash-lite` is often FEWER tokens than sending extracted text**: Gemini 3 `media_resolution` charges **280 tok/page (`LOW`)**, **560 tok/page (`MEDIUM`)**, or **1,120 tok/page (`HIGH`)** (`UNVERIFIED`). A 50-page PDF at `LOW` is **14K tokens (`$0.0035`)**—*smaller and cheaper* than our 25K–125K-token extracted-text prompts, while natively solving scanned pages, broken CMaps, tables, charts, and figures in **1 call**!

**Uninhibited recommendation on what to STOP vs. ADOPT:**
- **STOP investing in complex local RapidOCR crop/layout engineering for PDFs read by Gemini** (O-1/O-3 took 8 min/25 PDFs on laptop, projects 14–21 s/page on Pi 4, stays flat at `0.24` table-row score across all configs, and failed the `dev-reader-301d` vs `2a` gate: `0.3246` vs `0.3368`, `VERIFIED (repo)`). Keep minimal fast text extraction + lightweight scan OCR **ONLY for FTS5 indexing/routing**, and let **Gemini's native vision** actually read the pages.
- **AVOID multi-turn agent loops** (`DocFS`, `DocAtlas`, `DocLens`, `MDocAgent`, `Hermes`). Every 2+ round-trip vision loop blows the 4–6 s voice ceiling and multiplies wrong-answer risk.
- **ADOPT a 1-call hybrid vision architecture on `gemini-3.1-flash-lite`**: (1) lexical/card file routing + page shortlist -> (2) **single multimodal call** sending either whole PDF (`LOW` `media_resolution` via pre-uploaded Files API / inline bytes) OR **full extracted text + top-4–6 rendered `pypdfium2` page JPEGs at `MEDIUM`/`HIGH` resolution** (zero extra round trips, <1 MB upload on Pi 4, ~1.5–3.5 s TTFA), plus (3) **dual-cue page-card reranking** (SimpleDoc/TRIDENT style, text-only ingest summaries) and **single-call abstention/calibration tuning**.

---

## 1. MMLongBench-Doc Leaderboard (Up to 2026-12-02)

### 1.1 Comprehensive Systems, VLMs, Multimodal RAG & Agentic Harnesses

*Scope note: Standard MMLongBench-Doc V1 is **1 PDF per question** (`1,082` Qs / 135 PDFs in NeurIPS 2024 paper; `1,091` Qs in HF update; avg ~47.5–49 pages, ~21K text tokens; ~33% cross-page, ~21% unanswerable). **ME4's default bench is harder (25-doc or 46-doc shared corpus) and uses Qwen/Flash-Lite text-only**, so ME4's scores are not directly comparable to 1-PDF V1 without `--doc-scoped`. All external rows below are `UNVERIFIED (search_web -> primary source, 2026-12-02)` unless noted.*

| Rank | System / Harness | Category | Backbone Model(s) | Overall ACC | Overall F1 | Date | Input Modality | Agent Loop? (Calls/Q) | Latency / Cost (if reported) | Primary Link |
| ---: | :--- | :--- | :--- | ---: | ---: | :--- | :--- | :--- | :--- | :--- |
| **1** | **DocFS** | Agentic VFS | Qwen3.5-Plus | **71.6%** | **70.0%** | Nov 2026 | Virtual FS: text + linked visual/table/chart nodes | Yes (multi-turn FS nav/read) | **43.9 s/Q** mean; **142.9K tok/Q** | [arXiv:2611.12957](https://arxiv.org/abs/2611.12957) |
| **2** | **DocAtlas** | Agentic Mutable-State | GPT-5.4 | **71.4%** | NR | Aug 2026 | Mutable doc tree + page images + notes | Yes (multi-turn search/read/note/review) | NR (fixed ctx budget; multi-turn) | [arXiv:2608.07527](https://arxiv.org/abs/2608.07527) |
| **3** | **DocLens** | Agentic Multi-Agent | Gemini-2.5-Pro | **67.6%** | NR | Nov 2025 | Page images + cropped high-res elements | Yes (Page Nav + Element Localizer + Sampling-Adjudication) | **~359.9 s/Q**, **217.9K tok/Q** *(per DocFS eval)* | [arXiv:2511.11552](https://arxiv.org/abs/2511.11552) |
| **4** | **Nemotron 3.5 Super VL** | Native LC-VLM | Nemotron 3.5 Super VL 120B-A12B | **66.63%** *(62.8% BenchLM)* | **66.20%** | 2026 | Page images (single pass) | **No (1 call)** | NR (120B MoE, 12B active) | [OpenIXCLab HF](https://huggingface.co/datasets/OpenIXCLab/mmlongbench-doc-results) |
| **5** | **AgenticOCR + Gemini** | Agentic On-Demand OCR | AgenticOCR-8B + Gemini-2.5-Pro | **66.4%** | NR | Feb 2026 | On-demand zoomed crops + extracted OCR/evidence | Yes (crop/zoom/rotate loop + gen) | Lower than DocLens; exact s NR | [arXiv:2602.24134](https://arxiv.org/abs/2602.24134) |
| *ref* | ***Human Expert*** | *Reference* | *Human annotators* | ***65.8%*** | *~66.0%* | *Jul 2024* | *Raw PDF* | *—* | *—* | [arXiv:2407.01523](https://arxiv.org/abs/2407.01523) |
| **6** | **DocLens (Flash)** | Agentic Multi-Agent | Gemini-2.5-Flash | **64.7%** | NR | Nov 2025 | Page images + cropped high-res elements | Yes (multi-agent + adjudication) | Cheaper than Pro; multi-call | [arXiv:2511.11552](https://arxiv.org/abs/2511.11552) |
| **7** | **DocAtlas (RL-4B)** | Agentic Mutable-State | Qwen3.5-4B (end-to-end RL) | **63.7%** | NR | Aug 2026 | Mutable doc tree + page images | Yes (RL-trained multi-turn) | Compact 4B, multi-turn | [arXiv:2608.07527](https://arxiv.org/abs/2608.07527) |
| **8** | **DocLens (Claude)** | Agentic Multi-Agent | Claude-4-Sonnet | **63.3%** *(LasJ)* | NR | Nov 2025 | Page images + cropped elements | Yes (multi-agent) | NR | [arXiv:2511.11552](https://arxiv.org/abs/2511.11552) |
| **9** | **Qwen3.5 (397B/VL)** | Native LC-VLM | Qwen3.5 | **61.5%** | NR | 2026 | Page images | **No (1 call)** | NR | [benchlm.ai](https://benchlm.ai) |
| **10** | **SimpleDoc** | Multimodal RAG + Iter | ColQwen-2.5 + Qwen3-30B + Qwen2.5-VL-32B | **60.58%** *(59.55% top-10)* | *62.22% pg-F1* | Jun 2025 (EMNLP) | Page images + VLM page summaries | Bounded (rerank + 1–3 VLM rounds; avg 3.46 pp) | Much lighter than MDocAgent; s NR | [arXiv:2506.14035](https://arxiv.org/abs/2506.14035) |
| **11** | **Gemini 3 / 3.1 Pro** | Native LC-VLM | Gemini 3 / 3.1 Pro | **60.5%** | NR | 2026 | Page images / native PDF | **No (1 call)** | NR | [benchlm.ai](https://benchlm.ai) |
| **12** | **Claude Mythos / Opus** | Native LC-VLM | Claude Mythos / Opus | **58.0–58.7%** | NR | 2026 | Page images / PDF | **No (1 call)** | NR | [llm-stats.com](https://llm-stats.com) |
| **13** | **Kimi K2.5** | Native LC-VLM | Kimi K2.5 | **58.5%** | NR | 2026 | Page images | **No (1 call)** | NR | [benchlm.ai](https://benchlm.ai) |
| **14** | **Qwen3-VL-235B-A22B** | Native LC-VLM | Qwen3-VL-235B (Instruct / Think) | **57.0%** / **56.2%** | NR | 2025–26 | Page images | **No (1 call)** | NR | [arXiv (Qwen3-VL)](https://arxiv.org) |
| **15** | **VistaTree + Claude** | Tree-RAG + VLM | Local VLM tree + Claude reader | NR | **56.8%** *(43.5% local)* | 2025–26 | Offline VLM topic tree + selected page images | Low (select + 1 read) | **-73.8% input tokens** vs full PDF | [arXiv (VistaTree)](https://arxiv.org) |
| **16** | **Gemini-2.5-Pro (vanilla)** | Native LC-VLM | Gemini-2.5-Pro | **56.6%** | NR | 2025 | Page images / PDF | **No (1 call)** | Baseline in DocLens Table 1 | [arXiv:2511.11552](https://arxiv.org/abs/2511.11552) |
| **17** | **TeleMM2.0** | Native LC-VLM | TeleMM2.0 | **56.09%** | **55.90%** | 2025–26 | Page images | **No (1 call)** | NR | [OpenIXCLab HF](https://huggingface.co/datasets/OpenIXCLab/mmlongbench-doc-results) |
| **18** | **MDocAgent** | Multi-Agent MM-RAG | Qwen3-30B + Qwen2.5-VL-32B *(SimpleDoc eval)* / GPT-4o / 7B | **55.3%** *(42.0% GPT-4o; 31.5% orig)* | NR | Mar 2025 | Dual: ColBERTv2 text + ColPali page images | Yes (**5 agents/Q**: Gen, Crit, Txt, Img, Sum) | High (5 calls + 12 pp) | [arXiv:2503.13964](https://arxiv.org/abs/2503.13964) |
| **19** | **DocDancer** | RL Doc Agent | Qwen3-30B-A3B / Qwen3-4B (SFT+RL) | **54.4%** / **48.4%** *(65.3 / 59.4 LasJ)* | **53.9%** / **49.2%** | Jan 2026 | Search + Read tool over parsed doc + visuals | Yes (multi-turn Search/Read) | Multi-turn | [arXiv:2601.05163](https://arxiv.org/abs/2601.05163) |
| **20** | **Qwen3.5-4B (direct)** | Native LC-VLM | Qwen3.5-4B (no harness) | **54.4%** | NR | Aug 2026 | Page images | **No (1 call)** | 4B single pass (DocAtlas baseline) | [arXiv:2608.07527](https://arxiv.org/abs/2608.07527) |
| **21** | **Gemini-2.5-Flash (vanilla)** | Native LC-VLM | Gemini-2.5-Flash | **53.3%** | NR | Nov 2025 | Page images / PDF | **No (1 call)** | Fast Flash-tier single pass | [arXiv:2511.11552](https://arxiv.org/abs/2511.11552) |
| **22** | **MAGE-RAG** | Graph-Agent MM-RAG | Budgeted LVLM + Evidence Graph | **53.26%** | **51.19%** | Jun 2026 | Multigranular page+element graph + images | Yes (budgeted activate/open/search/prune) | Explicit budget vector $(B_p..B_c)$ | [arXiv:2606.15906](https://arxiv.org/abs/2606.15906) |
| **23** | **GPT-4.1** | Native LC-VLM | GPT-4.1 | **49.74%** | **51.42%** | 2025 | Page images | **No (1 call)** | SP 60.1 / MP 49.9 / UNA 26.0 | [OpenIXCLab HF](https://huggingface.co/datasets/OpenIXCLab/mmlongbench-doc-results) |
| **24** | **MM-Doc-R1** | RL Vision Planner | Qwen3-8B + SPO RL | **49.7%** | **46.1%** | Apr/Jul 2026 (ACL) | Vision + TOC/table/page tools | Yes (multi-turn RL planner) | +10.4% vs prior 8B baselines | [ACL Findings 2026](https://aclanthology.org) |
| **25** | **GPT-4o (OpenIXCLab / Orig)** | Native LC-VLM | GPT-4o | **46.25%** *(40.8–42.8% orig)* | **46.24%** *(42.7–44.9% orig)* | Jul 2024 | Page screenshots (all pages) | **No (1 call)** | Very high (~47.5 imgs/Q) | [arXiv:2407.01523](https://arxiv.org/abs/2407.01523) / [OpenIXCLab](https://huggingface.co/datasets/OpenIXCLab/mmlongbench-doc-results) |
| **26** | **VisDoMRAG** | Dual-Track MM-RAG | GPT-4o (text + visual parallel RAG) | ~**42.11%** *(eval variant)* | *50.01 VisDoMBench* | Dec 2024 | Parallel text RAG + visual RAG + consistency fusion | No (2 parallel passes + fusion) | 2× retrieval + fusion | [arXiv:2412.10704](https://arxiv.org/abs/2412.10704) |
| **27** | **M3DocRAG** | Visual MM-RAG | ColPali + Qwen2-VL-7B *(or 32B in SimpleDoc)* | **41.8%** *(30–31% orig 7B)* | ~**30–31%** *(orig)* | Nov 2024 | Page images only (ColPali top-2/4/6) | **No (1 gen call)** | Fast single-pass after GPU retrieval | [arXiv:2411.04952](https://arxiv.org/abs/2411.04952) |
| **28** | **GPT-4V (Orig Baseline)** | Native LC-VLM | GPT-4V / GPT-4-turbo | NR | **30.5–31.4%** | Jul 2024 | Page screenshots | **No (1 call)** | High | [arXiv:2407.01523](https://arxiv.org/abs/2407.01523) |
| **29** | **GPT-4o + Tesseract OCR** | **Text-Only Baseline** | GPT-4o + Tesseract OCR | **30.1%** | **30.5%** | Jul 2024 | **Extracted text only (OCR)** | **No (1 call)** | Text-only (~21K tok/doc) | [arXiv:2407.01523](https://arxiv.org/abs/2407.01523) |
| **30** | **Docopilot-8B** | Native Doc MLLM | Docopilot-8B | **28.8%** | **23.0%** | Jul 2025 (CVPR) | Page images (no RAG) | **No (1 call)** | Fast, 8B native | [arXiv:2507.14675](https://arxiv.org/abs/2507.14675) |
| **31** | **Mixtral-8x22B + OCR** | **Text-Only Baseline** | Mixtral-8x22B + Tesseract OCR | NR | **~25.0%** | Jul 2024 | **Extracted text only (OCR)** | **No (1 call)** | Beat 12/14 2024 LVLMs | [arXiv:2407.01523](https://arxiv.org/abs/2407.01523) |
| **32** | **Claude-3-Opus / Gemini-1.5-Pro** | Orig LVLM / OCR | Native LVLM vs OCR | NR | **18.6% / 20.9%** *(LVLM)* | Jul 2024 | Page images vs OCR | **No (1 call)** | Early 2024 multi-image dilution | [arXiv:2407.01523](https://arxiv.org/abs/2407.01523) |
| *ref* | **PageIndex Flash (V2 Text)** | Text Layout Tree | PageIndex Flash + LLM | **85.5–100%** *(62 pure-text Qs ONLY!)* | NR | Aug 2026 | **Text-only PDF geometry tree** | Tree nav + read | 13 s–4.5 m index (~$0.001/pg); -38–91% Q tokens | [arXiv:2608.03397](https://arxiv.org/abs/2608.03397) |
| ***ME4*** | **ME4 `wholedoc` (Text-Only)** | **1-Call Text Whole-Doc** | Gemini 3.1 Flash-Lite (plain) / Haiku 5.5 / Qwen3.8-27B | **~39% (42–44% clean)** dev73; **34.7% / 29.1%** disj50 | *0.36–0.44* | Dec 2026 (`VERIFIED repo`) | **Extracted text only (25/46-PDF shared corpus)** | **No (1 call)** | **1.05–4.3 s/Q**; **~$0.008/Q** | `docs/MMLONGDOC-BENCH.md` |

*Notes on other notable 2025–2026 harnesses without uniform full-set V1 scalars retrieved: **ViDoRAG** (EMNLP 2025, GMM hybrid retrieval + iterative reasoning agent) & **VRAG-RL** (NeurIPS, RL crop/scale visual RAG) focus on ViDoSeek/SlideVQA subsets; **VLD-RAG** (2026) adds Retrieval-Answer-Validation agents; **LAD-RAG** (`arXiv:2510.07233`, ACL 2026) reports `>90%` perfect retrieval recall (+20 pts over BM25/E5/BGE/ColPali) via a symbolic layout graph; **TRIDENT** (*What the Reranker Sees*) shows structured semantic page records drive LLM reranking (`F1@5` ColPali `0.332` vs BGE-M3 `0.254` despite `0.86 Recall@20`). All `UNVERIFIED (search_web, 2026-12-02)`.*

### 1.2 Related Benchmarks Cross-Check (`LongDocURL`, `DUDE`, `SlideVQA`, `MMDocIR`)

| Benchmark | What It Tests | Key Published Numbers (`UNVERIFIED (search_web, 2026-12-02)`) | Implication for ME4 |
| :--- | :--- | :--- | :--- |
| **LongDocURL** | Long PDFs (understanding, reasoning, locating across 100s of pages) | **SimpleDoc**: **72.30% ACC** (+9.1 pp over MDocAgent); **MAGE-RAG**: **52.75% ACC**. | Confirms dual-cue summary reranking scales cleanly to very long docs without heavy multi-agent loops. |
| **FinRAGBench-V** | Visual financial report QA (closest to ME4's 10-K slice!) | **DocFS (Qwen3.5-Plus)**: **82.3% ACC** (8.3× faster, 3.3× fewer tokens vs DocLens); **DocLens (Gemini-2.5-Pro)**: **70.4% ACC**. | Visual + structured section navigation crushes flat text on dense financial PDFs. |
| **DUDE / SlideVQA** | Multi-page heterogeneous layouts & slide decks (like ME4's scanned decks) | **VDocRAG** (CVPR 2025, Phi3V): **48.5–50.9** (DUDE), **48.0** (SlideVQA). **LAD-RAG**: >90% retrieval recall across both. | Slide decks and visual layouts are where text-only pipelines collapse to near-zero; visual page access is decisive. |
| **MMDocIR** (`arXiv:2501.08828`) | Page-level & layout-level retrieval over long PDFs | **ColPali** (image): **R@5 ~82.3–84.9%**, **R@10 ~84.9–92.4%** (10× index storage); **BGE-M3** (OCR text): **R@5 ~71.3–79.5%**, **R@10 ~77.4–79.5%**; **BM25** (OCR text): **R@5 ~55–65%**, **R@10 ~65–70.4%**. Upgrading OCR -> VLM-described text narrows the gap significantly. | **Direct warning for ME4:** Pure BM25/FTS5 misses ~30–40% of visually cued pages at top-5/10; **ingest-time page/visual summaries** (VLM-text) close most of the retrieval gap without ColPali's GPU/10× RAM cost! |

---

## 2. Ablation-Backed Gap Decomposition: Text-Only vs. SOTA

### 2.1 Quantitative Breakdown of the ~30–40% -> ~67–72% Gap

Between a strong text-only pipeline (**~30–40% ACC** on full MMLongBench-Doc: `GPT-4o+OCR = 30.1%`, ME4 text-only `Gemini 3.1 Flash-Lite ≈ 39%` on text-filtered rows / `~30–35%` projected on full unfiltered V1) and the best published 2026 harnesses (**~67–72% ACC**: `DocLens 67.6%`, `DocAtlas 71.4%`, `DocFS 71.6%`), there is a **~32–40 pp total gap**. Paper ablations decompose it cleanly into four factors (partially overlapping because stronger backbones also exploit vision better):

| Factor | Measured Ablation Lift (Controlled Same-Paper Evidence) | Share of the ~35–40 pp Gap | Fits ME4 4–6 s Voice Budget? | Source (`UNVERIFIED (search_web, 2026-12-02)`) |
| :--- | :--- | :---: | :---: | :--- |
| **(a) Page Images / Vision (+ Resolution)** | **`+10.7 to +12.7 pp` ACC / `+12.2 to +14.4 pp` F1** (same `GPT-4o`: page images `40.8–42.8% / 42.7–44.9%` vs OCR text `30.1% / 30.5%`); **`+11.7 pp` F1** on VisDoMBench (`VisDoMRAG` visual-only `49.02` vs text-only `37.33`); **`+4.1 to +4.3 pp` ACC** extra from high-res element zoom (`DocLens` Lens Module: `+23.5%` Charts & `+6.9%` Tables on `Gemini-2.5-Flash`!). | **~35–45%** *(largest single architectural lever!)* | **YES** (1-call native PDF or selective high-res JPEGs to Flash-Lite) | Ma et al. (`2407.01523`), VisDoMRAG (`2412.10704`), DocLens (`2511.11552`) |
| **(b) Stronger / Newer VLM Backbone (& Thinking)** | **`+10 to +24 pp` across generations** (single-pass VLM: `GPT-4o 42.8%` -> `Gemini-2.5-Flash 53.3%` -> `Gemini-2.5-Pro 56.6%` -> `Gemini 3 Pro 60.5%` -> `Nemotron 3.5 Super VL 66.6%`). **Crucial caveat within same generation:** `Gemini-2.5-Pro` vs `Flash` is only **`+2.9 to +3.3 pp`** (`56.6 vs 53.3` vanilla; `67.6 vs 64.7` DocLens); `Qwen3-VL` Thinking vs Instruct is **`-0.8 pp`** (`56.2 vs 57.0`), while ME4 `Flash-Lite` `HIGH` vs `MINIMAL` boosted refusal `4/5 -> 5/5` (`VERIFIED repo`). | **~25–35%** *(generation jump huge; Pro-over-Flash small!)* | **PARTIAL** (Flash-Lite 3.1 is already 2026-gen; Pro/120B is too slow/costly) | DocLens (`2511.11552`), OpenIXCLab HF, BenchLM, Qwen3-VL, `Reconvene E` |
| **(c) Retrieval & Page-Selection Design** | **`+22.67 pts` Page F1** (`SimpleDoc` dual-cue summary rerank `38.75 -> 61.42`); **`+3.92 pp` ACC** expanding candidate pool top-2 -> top-30 before summary rerank (`56.66 -> 60.58`); **`+20 pts` recall** (`LAD-RAG` symbolic graph); **`+6.9 to +7.1 pp` ACC** (`DocLens` Page Navigator + adjudication over vanilla Gemini: `56.6 -> 63.5` Pro, `53.3 -> 60.4` Flash). Conversely, **naive top-$k$ stuffing *hurts* `-0.5 to -2.1 pp`** (`MDocAgent` k=6->10: `55.3 -> 54.8`; `M3DocRAG` k=6->10: `41.8 -> 39.7`). | **~15–25%** *(high leverage on long docs & shared corpus)* | **YES** (ingest-time summaries/cards + 1-shot rerank or page windowing) | SimpleDoc (`2506.14035`), DocLens (`2511.11552`), LAD-RAG (`2510.07233`), MMDocIR (`2501.08828`) |
| **(d) Agentic Multi-Step Loops & Adjudication** | **`+0.93 pp` ACC** for iterative refinement `1 -> 3` rounds (`SimpleDoc`: `58.62 -> 59.55`); **`+4.0 pp` UNA** for sampling-adjudication (`DocLens`: `68.2 -> 72.2`); **`+9.3 pp` ACC** for RL mutable-state loop on 4B (`DocAtlas` Qwen3.5-4B: `54.4 -> 63.7`); **`+2.9 pp` ACC** for VFS over DocLens (`DocFS`: `71.6%` at **43.9 s/Q** vs DocLens **359.9 s/Q**). | **~10–20%** *(last-mile gain; extreme latency cost!)* | **NO** (44–360 s/Q; ME4 Hermes took 134 s med, 32.5% timeout, `VERIFIED repo`) | SimpleDoc (`2506.14035`), DocLens (`2511.11552`), DocAtlas (`2608.07527`), DocFS (`2611.12957`) |

### 2.2 Component-by-Component Paper Evidence

1. **Vision is NOT optional for charts, figures, layouts, or dense tables (Ma et al., Table 3, `arXiv:2407.01523`):**
   On the **exact same `GPT-4o` model**, replacing native page images with Tesseract OCR text caused catastrophic modality-specific collapse (`UNVERIFIED (search_web, 2026-12-02)`):
   - **Pure Text (`TXT`)**: `46.3%` -> `41.1%` (**`-5.2 pp`**) — even plain text suffers from OCR/reading-order noise.
   - **Tables (`TAB`)**: `50.0%` -> `38.1%` (**`-11.9 pp`**) — flattened text destroys row/column alignment and merged headers.
   - **Charts (`CHA`)**: `45.3%` -> `28.5%` (**`-16.8 pp`**) — axes, bars, legends, and trends vanish.
   - **Figures (`FIG`)**: `44.1%` -> `22.4%` (**`-21.7 pp`**) — diagrams, logos, icons, and photos vanish.
   - **Layout (`LAY`)**: `46.0%` -> `23.4%` (**`-22.6 pp`**) — headers, spatial grouping, callout boxes, and highlights vanish.
   - **Overall**: `40.8–42.8% ACC / 42.7–44.9% F1` -> **`30.1% ACC / 30.5% F1`** (**`-10.7 to -14.4 pp`**).
   *Corroborating ablations:* In `VisDoMRAG` (`arXiv:2412.10704`), visual-only RAG beat text-only RAG by **`+11.69 F1`** (`49.02` vs `37.33`), and combining both added another `+0.99 F1` (`50.01`). In `MDocAgent` (`arXiv:2503.13964`, Table 2), dropping either the Image Agent (`0.299 -> 0.288`) or Text Agent (`0.299 -> 0.287`) degraded accuracy—confirming **text + image fusion beats either alone**.
2. **Resolution matters disproportionately for Flash-class models (`DocLens`, `arXiv:2511.11552`):**
   Adding the **Lens Module** (high-resolution element crops on top of full-page navigation) lifted `Gemini-2.5-Pro` from `63.5 -> 67.6%` (`+4.1 pp`) and `Gemini-2.5-Flash` from `60.4 -> 64.7%` (`+4.3 pp`). Crucially, on **Charts**, high-res zoom boosted `Gemini-2.5-Flash` by **`+23.5%`** (more than double Pro's `+10.9%`), and on **Tables** by **`+6.9%`** (vs Pro's `+4.2%`). **Lesson for ME4:** Sending an entire 80-page PDF at `LOW` resolution helps locate facts and scan pages, but **selective high-res crops/pages on chart/table pages** is where Flash-class models unlock near-Pro accuracy!
3. **Why retrieval beats brute-force dumping *only* when reranked semantically (`SimpleDoc`, `VistaTree`, `TRIDENT`):**
   Naive visual RAG (`M3DocRAG` ColPali top-$k$) hits a hard ceiling (`41.8%`) and *degrades* when increasing $k$ (`k=6 -> 10` drops `41.8 -> 39.7%`; `MDocAgent` drops `55.3 -> 54.8%`). `SimpleDoc` (`arXiv:2506.14035`) proved why: **visual embeddings retrieve high-recall candidate pools (`top-30`), but an LLM reranking concise textual page summaries** jumped Page F1 from **`38.75% -> 61.42%` (`+22.67 pts`)**, letting the VLM read only **`~3.46` pages** to hit **`60.58%` ACC**! Meanwhile, `VistaTree` showed **flat global selection over a summary map beats hierarchical tree walking (`43.5%` vs `42.1%` F1)** while cutting input tokens by **73.8%**.
4. **Why agentic multi-step loops have terrible ROI for real-time voice:**
   Once retrieval is sharp, `SimpleDoc`'s ablation shows multi-round iteration (`1 -> 3` rounds) adds just **`+0.93 pp` ACC** (`58.62% -> 59.55%`)! Getting the huge `+10–15 pp` agentic gains of `DocLens` (`67.6%`) or `DocFS` (`71.6%`) requires **dozens of sequential tool/verification calls (`43.9 s` to `359.9 s/Q`, `143K–218K tok/Q`)**. And our own `Hermes` trial on ME4 (`Reconvene E`, `VERIFIED (repo)`) reproduced the exact same failure mode: **134 s median latency, 32.5% timeouts at 240 s, 0/2 genuine unanswerable refusals**, for only `+0.8` rows over single-doc reading.

---

## 3. ME4 Ground Truth & The Vision Question

### 3.1 Where ME4 Stands Today (`VERIFIED (repo)`)

From `docs/MMLONGDOC-BENCH.md` (updated 2026-12-02), `docs/research/MMLONGDOC-RECONVENE-E-2026-11-29.md`, and direct inspection of `eval/mmlongdoc/{questions,disjoint60}.jsonl`:

| Eval Set / Lane | Answerer (Text-Only) | Answerable Right (Official / Clean) | Wrong (`WAR`) | Unans Answered | Mean Latency | Key Bottleneck (`VERIFIED (repo)`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **dev 100 (`73` ans), plain wholedoc** | **Gemini 3.1 Flash-Lite (LOW)** | **`29/73` (~0.39 off / 0.42–0.44 clean)** | `26` | *(full 109)* | **~3.05 s** *(med, n=30)* | Text-only misses charts/figs/scans; 1-file lexical miss (`69/109`). |
| **dev 100 (`73` ans), plain wholedoc** | Haiku 5.5 (medium) | `18/73` (~0.25) | `23` (`32` ref) | — | Slower | Refuses heavily; loses to Gemini 3.1 (`p ≈ 0.013`). |
| **disjoint60 (`50` ans + `10` unans), tuned wholedoc** | **Qwen3.8-27B** | `13–15/50` (**0.26–0.291** off) | `9` (`WAR 0.15`) | **0/10** | **4.34 s** | Fails WAR ≤ 12% gate; text-only on 22% Chart/Fig + 40% Table rows. |
| **disjoint60 (`50` ans + `10` unans), tuned wholedoc** | **Haiku 5.5 (medium)** | `18/50` (**0.347** off) | `10` (`WAR 0.20`) | **3/10** *(fail)* | Slower | Fails BOTH WAR ≤ 12% and unans ≤ 1/10 gates (`Utility 4.7 vs 11.1`). |
| **disjoint60 20-row (`16` ans), tuned wholedoc** | **Gemini 3.1 Lite (LOW)** / Haiku | `6/16` (37.5%) / `7/16` (43.8%) | `3` / `2` | — | ~2–3 s | Too small to separate; real Gemini full-set run blocked on credits (~$0.70). |
| **rep40 doc strata (`20` ans + `6` unans), tuned** | **Qwen3.8-27B** / **Haiku 5.5** | **15/20 (0.75)** / **16/20 (0.80)** | `1` / `0` | **0/6** / **0/6** | **2.10 s** (Qwen) | **Strong on clean office docs!** Gap is on complex PDFs (MMLongBench). |

**Why our MMLongBench numbers look so low (2 hidden repo-verified facts):**
1. **Our "in-scope" text sets are heavily visual!** Counting `evidence_sources` directly (`VERIFIED (repo)`):
   - In `eval/mmlongdoc/disjoint60.jsonl` (`50` in-scope answerables): **11/50 (22%)** require `Chart` (5) or `Figure` (6) evidence, **20/50 (40%)** require `Table`, **9/50 (18%)** require `Layout`, and **only 10/50 (20%) are pure plain text**!
   - In `eval/mmlongdoc/questions.jsonl` (`160` answerables): **42/160 (26.3%)** require `Chart`/`Figure` (`9` flagged vision-only + **`33` mixed inside "in-scope"**), **64/160 (40%)** require `Table`, and **only 41/160 (25.6%) are pure plain text**.
   - In `Reconvene E`'s 82-row hand audit (`VERIFIED (repo)`): **12/82 (14.6 pp)** are pure vision/color/icon + **3/82 (3.7 pp)** chart reads + **9/82 (11.0 pp)** scanned-deck/CMap/vector extraction loss = **24/82 (29.3 pp) unsolvable or damaged before the LLM even reads a word!**
2. **Our shared-corpus file router misses ~37% of files before reading:** `DbIndex.doc_context` lexical matching gets **`69/109` (63.3%)** top-1 `file_matches_doc_id` on the 25-doc corpus (`docs/MMLONGDOC-BENCH.md:367`, `VERIFIED (repo)`). On `disjoint60` (46 PDFs), lexical file-match is even harder. A 1-PDF-per-question benchmark never pays this `-37%` retrieval tax!

### 3.2 Plain Answer: Should We Send Page Images / Native PDFs to Gemini 3.1 Flash-Lite?

**YES—unequivocally. It is the single highest-ROI architectural upgrade available to ME4, and the token/cost math actually FAVORS vision over raw text for PDFs.**

Let's verify the exact API, token, cost, bandwidth, and latency math for `gemini-3.1-flash-lite` (`MODEL = "gemini-3.1-flash-lite"`, already wired via `google-genai` SDK in `pipeline/src/voice_pipeline/ask_documents.py:1357-1402`, `VERIFIED (repo)`):

| Mode Sent to `gemini-3.1-flash-lite` (`$0.25/1M` in, `$1.50/1M` out) | Tokens for 47-Page Avg PDF | Tokens for 100-Page 10-K | Input Cost / Q (Uncached -> Cached 10%) | Pi 4 Upload Size / Turn | Expected Latency (TTFA / Total) | Chart / Figure / Table / Scan Coverage |
| :--- | ---: | ---: | :--- | :--- | :--- | :--- |
| **Current: Whole extracted text (`doc_context`)** | ~21,000–30,000 | ~90,000–125,000 | `$0.005–$0.031` -> `$0.001–$0.003` | ~100–450 KB | **1.5–3.5 s** *(measured 3.05 s med)* | **0%** charts/figs/scans; **poor** complex tables/layout. |
| **Option V1: Hybrid Text + Top-4–6 Rendered Page JPEGs (`HIGH` / `MEDIUM`)** *(Recommended Default!)* | ~21K text + **3.4K–6.7K** imgs (**~25K–28K**) | ~90K text (or 20-pg window ~25K) + **4.5K–6.7K** imgs | **`$0.007–$0.009`** (windowed) / `$0.024` (full 10-K) | **~400–900 KB** (6 JPEGs @ 150 dpi, q=80) | **~1.8–3.8 s** *(1 call! +~150–300 ms local `pypdfium2` render of 4–6 pages)* | **HIGH** on charts, figures, tables & scanned pages **within top-6 pages**; exact text strings for small numbers! |
| **Option V2: Whole Native PDF (`media_resolution=LOW`, 280 tok/pg)** | **~13,160** (+ text layer) | **~28,000** (+ text layer) | **`$0.003–$0.007`** *(or `$0.0005` cached!)* | **0 KB/turn** *(via Files API URI uploaded at ingest/session, 48h TTL)*; or 1–10 MB inline | **~1.5–3.5 s** *(Files API URI)*; inline upload adds +0.5–3 s on home Wi-Fi | **Full-doc visual coverage** (100% of scanned decks, layouts, icons); `LOW` can blur tiny dense 10-K table digits. |
| **Option V3: Whole Native PDF (`media_resolution=MEDIUM`, 560 tok/pg)** | **~26,320** | **~56,000** | **`$0.007–$0.014`** | **0 KB/turn** (Files API) | **~2.0–4.5 s** (Files API) | **Strong** charts/tables/layout/scans across entire doc; Google's default PDF tier. |
| **Option V4: 2-Stage Hybrid (`LOW` full PDF or text -> crop `HIGH` 1–2 pages)** | ~20K + 2K | ~30K + 2K | `$0.008–$0.012` | 2 round trips | **4.5–8.0 s** *(risks >6 s budget!)* | Highest accuracy (`DocLens` Flash = 64.7%), **but fails voice TTFA unless gated to rare escalation**. |

*External API parameters (`280/560/1,120` tokens per page for Gemini 3 `LOW`/`MEDIUM`/`HIGH` `media_resolution`; `50 MB` / `1,000` page PDF hard limit; Files API `48h` TTL; `$0.25/1M` in, `$1.50/1M` out) are `UNVERIFIED (search_web -> ai.google.dev, 2026-12-02)`. Local `pypdfium2` is already installed in ME4's venv (`VERIFIED (repo)`).*

**What sending page images does to accuracy (grounded in Ma et al. + DocLens + VisDoMRAG + ME4 audit):**
- **Charts (`CHA`)**: Text-only `~0–28%` -> Vision **`~45–65%+`** (**`+17 to +35 pp`**; `DocLens` showed `+23.5%` on Flash from high-res chart visibility alone!).
- **Figures / Colors / Logos (`FIG`)**: Text-only `~0–22%` -> Vision **`~44–65%+`** (**`+22 to +40 pp`**).
- **Tables (`TAB`)**: Text-only `~38%` -> Vision **`~50–60%+`** (**`+7 to +12 pp`**; preserves merged headers, column alignment, and footnotes; keeping extracted text alongside JPEGs prevents small-digit OCR blur!).
- **Layout (`LAY`) & Scanned Decks**: Text-only `~23%` (and **`0%`** on ME4's 2 zero-chunk scanned slide decks without 8-min RapidOCR) -> Vision **`~46–70%+`** immediately, with **zero OCR latency at ingest**!
- **Projected impact on ME4's MMLongBench-Doc dev/disjoint60**: On `disjoint60` (22% Chart/Fig + 40% Table + 18% Layout) and `dev` (29.3% vision/extraction-damaged), moving from text-only to **Hybrid Text + Top-6 Page JPEGs** or **Native PDF (`MEDIUM`)** should conservatively lift **overall accuracy by `+8 to +15 pp`** on ME4's existing sets (and **`+15 to +22 pp`** when un-excluding the 9 vision-only rows!) — **in a single LLM call**.

**Practical Pi 4 / Voice Engineering Guardrails for Vision:**
1. **Never send raw multi-MB PDFs inline over Pi Wi-Fi on every turn.** Either:
   - **Option V1 (zero external state, works on every PDF size):** Keep our SQLite FTS5 + `doc_context` text index; select the top-1 file and score its pages with IDF/BM25 (plus any page flagged sparse-text/has-figure/has-table); render **top `4–6` candidate pages** on-the-fly with `pypdfium2` at ~150 dpi JPEG (~80–150 KB/page = **<0.9 MB total**, renders in ~150–300 ms on laptop / ~0.5–1.0 s on Pi 4, or pre-cache 150-dpi JPEGs on SD card at ingest!) and send `[extracted_text, page_jpeg_1..6]` in **ONE `gemini-3.1-flash-lite` call** with `media_resolution=HIGH` (or `MEDIUM`).
   - **Option V2/V3 (best for scanned/visual-heavy PDFs ≤50 MB & ≤100 pages):** Lazy-upload the PDF via Gemini **Files API** once per 48h session (cached URI in SQLite) or inline if `<3 MB`, and query with `media_resolution=MEDIUM` (or `LOW` for >60-page PDFs) in **ONE call**.
2. **Keep `doc_narration` (`t=1.2 s` "Checking `<title>`...") enabled:** Already shipped in ticket 290 (`docs/MMLONGDOC-BENCH.md:402-421`, `VERIFIED (repo)`), completely masking the extra ~0.5–1.2 s of multimodal prefill so perceived TTFA stays **~1.2 s** while the real spoken answer lands at **~2.5–4.5 s**!
3. **Fallback for local offline Qwen (`Qwen3.8-27B`):** Note our free local stand-in is text-only (or verify if the relay supports vision); vision experiments MUST be measured directly on `gemini-3.1-flash-lite` (budget ~$0.30–$0.70 per 109-row dev run — well within normal spend caps!).

### 3.3 What Should Be Stopped, Replaced, or Avoided

1. **STOP heavy RapidOCR table-rebuild / crop-padding engineering for Gemini-read PDFs:** Ticket 301/303 proved local RapidOCR takes ~8 min/25 PDFs (14–21 s/page on Pi 4), scores flat `0.24` on table rows, fails 90°/180° rotations, and *failed* to beat the pre-O-1 baseline on `dev-reader-301d` (`0.3246` vs `0.3368`, `VERIFIED (repo)`). Keep fast, coarse OCR *only* on zero-chunk scanned PDFs (`<20 chars/page`) so FTS5 can find the file; let Gemini's vision read the actual content.
2. **AVOID multi-turn agent loops as the production lane (`DocFS`, `DocAtlas`, `DocLens`, `MDocAgent`, `DocDancer`, `Hermes`):**
   - `DocLens`: **359.9 s/Q** (60× over budget).
   - `DocFS`: **43.9 s/Q** (7× over budget).
   - `Hermes` on ME4: **134 s/Q** median, **32.5% timeouts**, **0/2 real refusals** (`VERIFIED (repo)`).
   - `MDocAgent`: **5 sequential/parallel agent calls/Q**; even at 1.2 s/call, 4 sequential hops = `4.8–7.0 s` before word 1.
   - *Only exception:* **1 bounded fallback call** on `status == "none"` (file-pick retry from top-5 `FileCard`s), strictly capped inside the existing `6.0 s` turn budget.
3. **AVOID GPU visual retrievers (`ColPali` / `ColQwen-2.5`) on Pi 4:** Requires GPU + 10× index storage (`MMDocIR`). Replace with **ingest-time text/VLM page summaries** (which `MMDocIR` and `SimpleDoc` show capture most of the retrieval gain with plain SQLite FTS5 / lightweight reranking!).
4. **DO NOT switch production from `Gemini 3.1 Flash-Lite` to `Haiku 5.5` or `Gemini 3.5 Flash-Lite`:** Our own measurements (`docs/MMLONGDOC-BENCH.md:838-862`, `VERIFIED (repo)`) already show `Gemini 3.1 Lite` beats `Haiku 5.5` on dev-100 (`p ≈ 0.013`), Haiku fails BOTH `WAR` (`0.20 > 0.12`) and unanswerable (`3/10 > 1/10`) gates on `disjoint60`, and `Gemini 3.5 Lite` was worse than `3.1` (`2/21` vs `5/21`). And `DocLens` proves **Pro over Flash is only `+2.9–3.3 pp`** — far smaller than adding vision to Flash-Lite (`+10–15 pp`)!

---

## 4. Ranked Harness Ideas for ME4 (Value / Effort / Latency / Risk)

*Ranked by **Expected Value / (Effort × Latency Risk)** for ME4's 1–2 s TTFA / 4–6 s total Pi 4 voice constraints.*

| Rank | Harness Idea (Literature Source) | Expected Gain on ME4 (MMLongBench) | Effort | Added Latency | Fits 4–6 s Voice? | Needs Vision / Images? | Agent Loop? | Key Risk & Verdict |
| :---: | :--- | :--- | :---: | :--- | :---: | :---: | :---: | :--- |
| **1** | **Native PDF Single-Call (`media_resolution=LOW/MEDIUM`)** *(Gemini 3 native PDF; Nemotron/Flash LC-VLM)* | **`+10 to +18 pp`** overall (`+20–35 pp` on Chart/Fig/Scan; fixes zero-chunk decks & broken CMaps) | **Low** (~50 LOC in `ask_documents.py` / `doc_reader.py`) | `+0.3–1.5 s` *(0 upload w/ Files API URI; masked by 1.2 s narration)* | **YES** (1 call, ~2–4.5 s total) | **YES** (Native PDF) | **No (1 call)** | **SHIP-CANDIDATE #1.** Check 50 MB limit & whether `LOW` blurs tiny 10-K table numbers. |
| **2** | **Hybrid 1-Call: Extracted Text + Top-4–6 Page JPEGs (`HIGH`)** *(VisDoMRAG fusion + DocLens Flash high-res insight)* | **`+8 to +15 pp`** overall (`+15–25 pp` Charts/Tables/Figs; preserves exact text digits!) | **Low-Med** (~100 LOC using existing `pypdfium2` + `google-genai`) | `+0.4–1.0 s` *(render/load 4–6 JPEGs, <0.9 MB, 1 call)* | **YES** (1 call, ~2.2–4.2 s total) | **YES** (4–6 page JPEGs) | **No (1 call)** | **SHIP-CANDIDATE #1B.** Best if full-PDF `LOW` misses small table text OR PDFs >50 MB/100 pp. Pre-cache JPEGs at ingest for ~0 ms Pi render. |
| **3** | **Ingest-Time Structured File/Page Cards + 1-Call File Rerank / Fallback** *(SimpleDoc dual-cue summary + VistaTree flat map + TRIDENT semantic records)* | **`+6 to +12 pp`** on shared corpus *(closes 69/109 -> ~85–95/109 file-match gap!)* | **Med** (extend existing `FileCard` w/ TOC, entities, chart/table captions at ingest) | `+0.0 s` on hit; `+0.6 s` on `none` retry (capped ≤6 s) | **YES** | Optional *(1 Flash-Lite vision pass at ingest for scanned/chart decks)* | **No** (max 1 bounded retry) | **HIGHEST NON-VISION LEVER.** Directly attacks ME4's `-37%` shared-corpus file-routing loss (`VERIFIED repo`). |
| **4** | **Inline Python AST Calculator Verification (No Extra LLM Call)** *(ME4 L1B + DocReader `calc` field)* | **`+2 to +5 pp`** on 10-K ratio/diff rows + cuts `WAR` | **Low** (fix `calc` output usage without vetoing valid answers) | `<5 ms` (in-process Python) | **YES** | No | **No** | Low risk if used to **verify/recompute** `calc` expression rather than blindly vetoing (avoiding ticket-331 L1B false vetoes). |
| **5** | **Dual-Cue Page Windowing for Mega-Docs (>60 pp / >450k chars)** *(SimpleDoc top-30 -> summary rerank -> 3–6 pages)* | **`+3 to +6 pp`** on 100+ page PDFs (NIKE 10-K, manuals) | **Med** (page-level summary cards at ingest + flat selection) | `+0.5–0.8 s` *(or 0 s if lexical+card hybrid)* | **YES** | Pairs with #2 | **No** | Prevents context dilution & `fit()` truncation; `VistaTree` proved flat selection beats hierarchical tree walk (`+1.4 F1`). |
| **6** | **Abstention Calibration & Prompt/Thinking Tuning (`LOW`/`MEDIUM`)** *(Reconvene E; DocLens UNA discipline)* | **`-4 to -7 pp WAR`** (gets `disjoint60` `WAR 0.15 -> ≤0.10` to pass gate!) | **Low** (prompt + `ThinkingLevel` + confidence threshold) | `+0.2–0.8 s` on calc/ambiguous queries | **YES** | Works on both | **No** | Critical to pass ME4's **`WAR_clean ≤ 12%`** & **`unans ≤ 1/10`** promotion gates. |
| **7** | **2-Step Zoom Escalation (`LOW` PDF -> `HIGH` crop on `uncertain`/chart cue)** *(Mini-DocLens, strictly `max_turns=2`)* | **`+3 to +5 pp`** on dense charts/tables (DocLens Flash Lens = `+4.3 pp`) | **Med-High** | **`+1.8–3.0 s`** (2nd call -> total **4.5–7.0 s**) | **BORDERLINE** (flag-gated only) | **YES** | **Bounded 2-step** | Only test if #1/#2 still misses dense chart/table reads; violates TTFA if triggered often. |
| **8** | **Pro-Class Backbone Escalation (`Gemini 2.5/3 Pro`)** *(DocLens Pro vs Flash)* | **`+2.9 to +3.3 pp`** ONLY (`56.6 vs 53.3` vanilla; `67.6 vs 64.7` DocLens) | **Trivial** (config flag) | `+1.5–4.0 s`; **~5–10× cost** | **BORDERLINE** | **YES** | **No** | Poor ROI vs #1–#3; only justified as an explicit "deep check" tier if user waits. |
| **9** | **AVOID: Full Agentic Loops (`DocFS`, `DocAtlas`, `DocLens`, `MDocAgent`, `Hermes`, `MM-Doc-R1`)** | `+4 to +11 pp` over vanilla VLM *(at 10×–60× latency)* | **Very High** | **+40 s to +355 s/Q** (`DocFS` 44 s, `Hermes` 134 s, `DocLens` 360 s) | **NO** | **YES** | **YES (5–25 calls)** | **DO NOT BUILD.** Violates voice latency by 1–2 orders of magnitude and risks runaway loops/cost. |
| **10** | **AVOID: Local ColPali / ColQwen-2.5 Visual Patch Retrieval** *(M3DocRAG, SimpleDoc)* | `+10–15 pts` Recall@5 over raw BM25 | **High** | OOM / >10 s/Q on Pi 4 CPU | **NO** (needs GPU + 10× RAM) | **YES** | **No** | Replaced by #3 (ingest-time VLM/text page summaries + SQLite FTS5). |

---

## 5. Recommended Experiment Order (Measurable with Existing Harness)

*Every experiment below runs on **dev ONLY** (`eval/mmlongdoc/questions.jsonl --split dev`, 109 rows: 82 in-scope + 24 unans + 3 vision-only, or the 100-row plain set) until promotion; **do NOT re-tune on sealed `disjoint60` / `rep40`**. All paid Gemini calls go through `scripts/spend_ledger.py` (`--max-usd`) once Gemini API credits are restored (est. **~$0.40–$0.80** per 109-row dev run on `gemini-3.1-flash-lite`).*

### Experiment 1 — **The Decisive Vision A/B (Doc-Scoped First, Then Shared Corpus)**
- **Question answered:** How much accuracy and latency do we gain by sending **Native PDF** or **Text + Top-6 Page JPEGs** to `gemini-3.1-flash-lite` vs. our current text-only `wholedoc` lane?
- **Setup (minimal harness extension, ~60–100 LOC in `scripts/bench_mmlongdoc_wholedoc.py`):**
  - **Arm A (Control, Text-Only):** Current `wholedoc` (`doc_reader.read_documents`, `gemini-3.1-flash-lite`, `LOW` / `MEDIUM` on calc).
  - **Arm B (Native PDF `LOW` / `MEDIUM`):** Pass the chosen PDF via `types.Part.from_bytes(pdf_bytes, "application/pdf")` (or Files API URI cached per PDF across its ~4 dev questions!) with `media_resolution=LOW` (280 tok/pg) and a 30-row sub-arm at `MEDIUM` (560 tok/pg). Remove the *"You have TEXT ONLY"* sentence from `READER_SYSTEM`.
  - **Arm C (Hybrid Text + Top-6 Page JPEGs `HIGH`):** Keep extracted text (`doc_context`) AND attach top-6 IDF-scored (plus sparse/figure-bearing) pages rendered at 150 dpi JPEG via `pypdfium2` (`media_resolution=HIGH` or `MEDIUM`).
- **Measurement with existing harness:**
  1. Run with `--doc-scoped` first (isolates pure reading gain from file-routing noise) AND on shared 25-doc corpus (production-faithful):
     `uv run python ../scripts/bench_mmlongdoc.py score --tag <tag> --doc-scoped`
  2. Track: **Official ACC/F1** (both in-scope AND **all-answerable including the 9 vision-only rows!**), **`score_clean`**, **per-modality breakdown (`Pure-text`, `Table`, `Layout`, `Chart`, `Figure`)**, **`WAR_clean`**, **unanswerable `clean_refusal`**, **p50/p95 `t_answer_s` & `t_first_audio_s`**, and **actual `tokens_in` / USD from `out/spend_ledger.csv`**.
- **Success gate to adopt vision:** **`≥ +8 pp` clean ACC lift** on dev (and **`≥ +15 pp`** on Table/Chart/Figure slice) with **`WAR_clean ≤ 12%`**, **`clean_refusal ≥ 21/24`**, and **p50 `t_answer_s ≤ 4.0 s`** (`t_first_audio_s ≤ 1.5 s` with narration).
- **Estimated cost:** **~$1.20–$2.00 total** across Arms A/B/C on 109 dev rows.

### Experiment 2 — **Shared-Corpus File Routing Upgrade (Ingest Page/File Cards + 1-Retry Catalog Pick)**
- **Question answered:** Can we close the **`69/109` (63.3%) -> `≥ 88/109` (80%+)** top-1 file-match gap on the 25-doc shared corpus **free / offline first**, then measure end-to-end ACC lift?
- **Setup:**
  1. **Offline/Free ($0) retrieval check first:** Enrich `FileCard` at ingest with PDF TOC/headings, entity/company/title metadata, and (for sparse/scanned PDFs) a single ingest-time `Flash-Lite` 1-paragraph visual summary of the deck/charts (replacing heavy RapidOCR). Re-run `DbIndex.doc_context` file-match measurement on 109 dev rows (`docs/MMLONGDOC-BENCH.md:364`, **$0**).
  2. **End-to-end check:** Enable the bounded 1-step `NOT_IN_DOCS` catalog-pick retry (top-5 `FileCard` summaries, `MINIMAL` thinking, strict `6.0 s` wall-clock cap) on top of the Experiment 1 winner.
- **Measurement:** `file_matches_doc_id` rate (`69/109` -> target `≥88/109`), end-to-end shared-corpus `AnsAcc_clean`, `WAR_clean`, `calls`, and `p95 t_answer_s ≤ 6.0 s`.
- **Estimated cost:** **$0** for lexical/card retrieval sweep; **~$0.50** for Gemini end-to-end dev run (plus **~$0.05** one-time ingest summaries for 25 PDFs).

### Experiment 3 — **Abstention Calibration & Safe AST `calc` Execution (Killing `WAR`)**
- **Question answered:** Can we bring `WAR_clean` reliably **≤ 10%** (passing the ≤12% gate) without collapsing `AnsAcc`?
- **Setup:** On the Experiment 1+2 winner:
  1. Test **evidence-grounded confidence/abstention prompting** (require exact page + visual/text quote before answering; disallow entity substitution; test `ThinkingLevel.LOW` vs `MEDIUM` on calc & unanswerable rows).
  2. Evaluate `calc` expressions via Python AST **as a soft self-consistency check / recomputation** (exempting current-year clock operands per ticket 332, never silently vetoing valid answers).
- **Measurement:** `score_clean`, `WAR_clean ≤ 12%` (target ≤10%), `Utility = AnsAcc - 1.5·WAR`, `unanswerable clean_refusal`, and `sheet-grade` (`out/mmlongdoc/grade-40.md`) human-agreement sanity check.
- **Estimated cost:** **~$0.50** on Gemini dev (test prompt variants free on Qwen first for text rows, then verify on Gemini).

### Experiment 4 — **Mega-Doc Page-Selection Ablation (>60 Pages / >450k Chars, Optional)**
- **Question answered:** On 80–200 page documents (`NIKE_2021_10K.pdf`, long manuals), does **SimpleDoc/VistaTree flat page-summary selection (top-6 pages at `HIGH`)** beat **whole-PDF `LOW`**?
- **Setup:** Run only on the large-doc subset of dev (the five 10-Ks + >50-page PDFs, ~30 rows) comparing `LOW` whole-PDF vs `Hybrid Text + Top-6 JPEGs` vs `Flat Summary Select -> Top-6 JPEGs HIGH`.
- **Measurement:** Exact score on large-doc dev rows, `tokens_in`, `t_answer_s`.
- **Estimated cost:** **~$0.20**.

### Experiment 5 — **Final One-Shot Sealed Validation (`disjoint60` + `rep40`)**
- **Setup:** ONLY after Experiments 1–4 lock a single candidate that beats control on **dev** with `WAR_clean ≤ 12%` and `p50 t_answer_s ≤ 4.0 s`, run `scripts/bench_baselines.py run --backend gemini --max-usd 1.50` ONCE on sealed `disjoint60` (60 rows) and `rep40` doc strata (26 rows).
- **Promotion Gate:** Beat text-only baseline on `AnsAcc_clean` AND `Utility`, hold **`WAR_clean ≤ 12%`**, **`unanswerable answered ≤ 1/10`** on `disjoint60` and **`0/6`** on `rep40`, and **`p50 t_answer_s ≤ 4.0 s`** / **`p95 ≤ 6.0 s`**.

---

## 6. Primary Sources & URL Index

*Repo primary sources (`VERIFIED (repo)`, read 2026-12-02):*
- [`docs/MMLONGDOC-BENCH.md`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/docs/MMLONGDOC-BENCH.md) (lines 1–873: harness, `score_clean`, `doc_context`, `wholedoc`, narration, OCR O-1/O-2/O-3, sealed baselines, Gemini/Haiku runs)
- [`docs/research/MMLONGDOC-RECONVENE-E-2026-11-29.md`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/docs/research/MMLONGDOC-RECONVENE-E-2026-11-29.md) (82-row hand audit, Hermes audit, Flash-Lite HIGH vs MINIMAL)
- [`docs/research/MMLONGDOC-RESEARCH-A-2026-11-28.md`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/docs/research/MMLONGDOC-RESEARCH-A-2026-11-28.md) (prior Nov 28 survey)
- [`pipeline/src/voice_pipeline/ask_documents.py`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/pipeline/src/voice_pipeline/ask_documents.py#L1355-L1402), [`doc_reader.py`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/pipeline/src/voice_pipeline/doc_reader.py#L1-L120), [`agent.py`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/pipeline/src/voice_pipeline/agent.py#L54)
- [`eval/mmlongdoc/manifest.json`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/eval/mmlongdoc/manifest.json), [`questions.jsonl`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/eval/mmlongdoc/questions.jsonl), [`disjoint60.jsonl`](file:///mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/eval/mmlongdoc/disjoint60.jsonl)

*External primary sources (`UNVERIFIED (search_web, accessed 2026-12-02)`):*
1. **MMLongBench-Doc** (Ma et al., NeurIPS 2024): https://arxiv.org/abs/2407.01523 | https://github.com/mayubo2333/MMLongBench-Doc
2. **OpenIXCLab MMLongBench-Doc Official Leaderboard (HF)**: https://huggingface.co/spaces/OpenIXCLab/mmlongbench-doc | https://huggingface.co/datasets/OpenIXCLab/mmlongbench-doc-results
3. **DocFS** (Zhang et al., Nov 2026): https://arxiv.org/abs/2611.12957
4. **DocAtlas** (Microsoft Research, Aug 2026): https://arxiv.org/abs/2608.07527
5. **DocLens** (Zhu et al., Google Research & PKU, Nov 2025): https://arxiv.org/abs/2511.11552
6. **AgenticOCR** (Feb 2026): https://arxiv.org/abs/2602.24134
7. **SimpleDoc** (Jain et al., EMNLP 2025): https://arxiv.org/abs/2506.14035
8. **MDocAgent** (Han et al., Mar 2025): https://arxiv.org/abs/2503.13964
9. **DocDancer** (Jan 2026): https://arxiv.org/abs/2601.05163
10. **MAGE-RAG** (Jun 2026): https://arxiv.org/abs/2606.15906
11. **M3DocRAG** (Cho et al., Nov 2024): https://arxiv.org/abs/2411.04952
12. **VisDoMRAG / VisDoM** (Dec 2024): https://arxiv.org/abs/2412.10704
13. **MMDocIR** (Jan 2025): https://arxiv.org/abs/2501.08828
14. **LAD-RAG** (Oct 2025 / ACL 2026): https://arxiv.org/abs/2510.07233
15. **MMLongBench-Doc-V2 / PageIndex** (Aug 2026): https://arxiv.org/abs/2608.03397
16. **Docopilot-8B** (CVPR 2025): https://arxiv.org/abs/2507.14675
17. **Gemini API Document Understanding, `media_resolution` & Pricing**: https://ai.google.dev/gemini-api/docs/document-processing | https://ai.google.dev/gemini-api/docs/pricing
18. **Frontier Aggregators (cross-checked 2026-12-02)**: https://benchlm.ai | https://llm-stats.com
