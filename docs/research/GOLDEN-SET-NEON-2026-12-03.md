# Ticket 370 — Golden End-to-End Gate Design & Research Report (Build + Parsing/OCR + Questions)

**Date:** 2026-12-03 | **Author:** agy neon (research mode) | **Repo:** `v2/main` (`d4177b8`) | **Blindness:** strictly preserved (zero reads of `out/`, `run-*`, `score-*`, `judge-*`, `verify-*`, `baseline-*`, or system outputs)

---

## §0. Executive Summary & Sandbox Boundary

**Sandbox boundary (honest scope statement):** This run executed under the read-only research-agent harness (write access restricted strictly to `docs/research/GOLDEN-SET-NEON-2026-12-03.md` and `.scratch/handoff/370-agy-result.md`; Python execution disallowed). Consequently, `eval/golden/` binary/JSONL fixtures (`corpus_extra/`, `ocr_ground_truth/`, `parse_expectations.json`, `questions.jsonl`, `MANIFEST.json`, `build_extras.py`, `gold_calc.py`, `verify_golden.py`, `README.md`) were **not** materialized on disk, and `.scratch/handoff/370-agy-result.md` reports `PARTIAL`. This report delivers the complete, codebase-verified, zero-guesswork specification for all three gate layers plus an uninhibited critique of defects found in the brief and repo that would otherwise break Ticket 370 / Ticket 371 (`scripts/ci_gate.py`) on day one.

**Five headline findings from repo audit:**
1. **Six stand-in files already violate or sit at the 3-row reuse cap** in `eval/multifile/final_set.jsonl` (`population_total.csv`: 11, `gdp_current_usd.csv`: 7, `life_expectancy.csv`: 4, `internet_users_pct.csv`: 4, `Panchalimedu.md`: 3, `Neuqu_n.md`: 3). Zero new rows may touch them.
2. **The brief's stratum counts sum to 82 new rows (117 total, 90 core)**—not "~100 total"—pushing a conservative Gemini core promotion run to **$0.90–$1.04** (cap **$1.55**), breaching `docs/PROMOTION-POLICY-2026-12-03.md`'s ~$1 promotion limit. Trimming to **65 new rows (100 total; 66 active pre-369 core, 70 post-369)** keeps promotion runs at **$0.53–$0.76** (cap **$1.00**).
3. **Two hard blockers exist for Layer 2 today:** (a) `/usr/bin/tesseract` and `/usr/local/bin/tesseract` are **not installed** on this node (only RapidOCR PP-OCRv6 small is present); (b) `src/voice_agent/rag/readers.py` has **zero** PPTX `shape.has_chart` extraction (queued in Ticket 359c). Both must be explicitly staged/gated in `parse_expectations.json` (`needs_359c`, `needs_369`, optional `tesseract` leg) so CI is not permanently red.
4. **Strict CER breaks on two-column scans:** Per `docs/MMLONGDOC-BENCH.md` §303, strict CER saturates at ~0.40 on two-column layouts due to reading-order shifts even when character recall is ~0.91. Layer 2 must gate single-column scans on **CER-F** (typographic folding) and two-column/table scans on **CER-UF** (order-free) + **number/gold-string recall** via `scripts/bench_ocr_pages.py`.
5. **The 13 pre-existing failing tests (Ticket 358: 6 pipeline, 7 root) have no machine-readable baseline allowlist** in the repo. Layer 1 must enforce a committed `eval/golden/known_test_failures.json` (max-allowlist, zero new failures, shrink-only) rather than hardcoding pass/fail counts.

---

## §1. Build Layer (Layer 1)

Layer 1 runs first in `scripts/ci_gate.py` (in both `ci` and `promote` modes) at **$0 cost** before any ingest or LLM call. Any failure aborts the gate immediately.

### 1.1 Exact Checks, Commands, Expected Outputs, and Pass Rules

| Check | Exact Command (from repo root, `PYTHONPATH=src:pipeline/src`) | Expected Output / Artifact | Pass Rule |
|---|---|---|---|
| **B1. Dual-venv import & CLI smoke** | `.venv/bin/python -c "import voice_agent.rag.ingest, voice_agent.rag.dbindex, voice_agent.rag.ocr, voice_agent.rag.readers, voice_agent.rag.file_cards, voice_agent.rag.floor, voice_agent.mcp_servers.docs"` AND `cd pipeline && .venv/bin/python -c "import voice_pipeline.agent_server, voice_pipeline.ask_documents, voice_pipeline.doc_reader, voice_pipeline.compound"` | Exit `0`, empty stderr | Both venvs import cleanly; `python -m voice_agent.rag.ingest --help` and `python -m voice_agent.mcp_servers.docs --help` exit `0`. |
| **B2. Static lint & typing (touched/core scope)** | `uv run ruff check src/ tests/` and `uv run mypy src/` and `cd pipeline && uv run ruff check src/ tests/` | `0` errors in `src/` (note: `scripts/pi_synth_report.py` E501 and `pipeline/src/voice_pipeline/ask_documents.py` + `doc_answer.py` pre-existing mypy errors are documented exemptions in `docs/HANDOFF.md:110` & `docs/tickets/332-combo-fixes.md:26`) | Zero new ruff/mypy errors outside the committed exemption list. |
| **B3. Root & pipeline unit suites** | `.venv/bin/python -m pytest -q --junitxml=out/gate/root_junit.xml` and `cd pipeline && .venv/bin/python -m pytest -q -p no:cacheprovider --junitxml=../out/gate/pipe_junit.xml` | JUnit XML listing all nodeids and outcomes | Every failing nodeid MUST be a subset of `eval/golden/known_test_failures.json` (currently documenting `tests/doc_chat/test_flow.py::test_llm_echo_is_accepted_without_documents`, `test_relative_corpus_baby_onit_resolves_to_repo_root` in fresh worktrees, and the Ticket 358 set once enumerated). **0 unlisted failures; 0 collection errors.** |
| **B4. Default-off flag audit (static + runtime)** | Inspect clean-env defaults in Python across both venvs (table §1.2 below) | JSON dict of all 12 flags with observed default values | Every experimental/paid flag MUST equal its documented OFF/safe default when unset in `os.environ`. |
| **B5. Flag-off equivalence (regression lock)** | Run `scripts/eval_routing.py --set file:eval/golden/flag_off_smoke.jsonl --db <golden_db> --tag flag-off` (15 fixed core queries across all formats) + deterministic unit replay of `doc_reader`/`ask_documents` prompt & chunk selection hashes against previous promoted build | `out/gate/flag_off_smoke.json` (per-row top-5 ranked `rel_key`s + scores) | **100% exact match** on ranked top-5 file lists and selected chunk SHA-256s vs the previous promoted baseline snapshot (unless the PR explicitly promotes a flag ON). |
| **B6. Config & entry-point dry startup** | Parse `config/agent.toml`, `config/delegate.toml`, `config/entities.json`, `config/fast_phrases.json`; run `python -m voice_agent.mcp_servers.docs --db <smoke_db> --help` and `cd pipeline && .venv/bin/python -m voice_pipeline.agent_server --help` | Valid TOML/JSON; exit `0`; zero missing required keys | All configs parse cleanly; entry points accept documented CLI flags without crash or network calls. |
| **B7. Judge calibration preflight (Ticket 362)** | Run Qwen judge against `eval/golden/judge_unit30.jsonl` (30 hand-labelled cases: wrong row, direction flip, comma/Indian-grouped floats, list wraps, partial lists, decoy refusal) | Agreement rate per class | Agreement **>= 28/30 (>=93%)**, and **100%** on decoy-refusal and direction-flip cases. Prevents uncalibrated judge drift from invalidating Layer 3. |

### 1.2 Verified Inventory of Default-Off / Safe-Default Flags (Audited in Codebase)

Every flag below was verified directly in `src/` and `pipeline/src/` (`2026-12-03`):

| Flag / CLI Switch | Source File & Line | Required Default (Clean Env) | Risk If Accidentally Default-ON |
|---|---|---|---|
| `DOC_LANE` | `pipeline/src/voice_pipeline/agent_server.py:149` | `"legacy"` | Switches shipped lane to unvalidated wholedoc (higher WAR on disjoint60). |
| `DOC_NARRATION` | `pipeline/src/voice_pipeline/agent_server.py:155` | `False` (`"0"`) | Injects spoken step narration on every turn. |
| `DOC_ROUTE_V2` | `src/voice_agent/rag/dbindex.py:132` | `""` (all switches OFF) | Alters FTS5 ranking (`length`/`fuzzy`/`title`); net -1 on rep40. |
| `DOC_CARDS_V2` | `src/voice_agent/rag/dbindex.py:191` | `None` (OFF) | Activates experimental per-file card field weighting (Ticket 360). |
| `DOC_FLOOR` | `src/voice_agent/rag/floor.py:104` | `False` (`""`) | Activates negative-result relevance floor (Ticket 344). |
| `OCR_BACKEND` | `src/voice_agent/rag/ocr.py:525` | `"local"` | `"vision"` incurs paid OpenRouter calls; `"remote"` requires LAN server. |
| `VISION_OCR_MAX_USD` | `src/voice_agent/rag/vision_ocr.py:143` | unset (refuses vision calls) | Must never have a non-zero default cap. |
| `ingest --ocr` | `src/voice_agent/rag/ingest.py:1588` | `False` (until Ticket 359 promotes) | Unexpected ingest time spike during non-OCR calls. |
| `VOICE_AGENT_RAG_TABLE_HEADERS` | `src/voice_agent/rag/readers.py:217`, `ingest.py:541` | `"legacy"` | Forces full DB rebuild and alters sheet chunk hashes. |
| `VOICE_AGENT_RAG_PLAIN_FALLBACK` | `src/voice_agent/rag/docindex.py:136` | `"0"` (`False`) | Silently indexes `.json`/`.eml`/unknown text before Ticket 369 readers. |
| `REQUIRE_QUOTES` / `ROW_KEY_CHECK` | `pipeline/src/voice_pipeline/ask_documents.py:368,374` | `False` / `False` | Changes legacy lane abstention behaviour without promotion. |
| `COMPOUND` | `pipeline/src/voice_pipeline/compound.py:31` | `True` (shipped in `1421c7c`) | Regression check: verify shipped-ON flag stays `True`. |

---

## §2. Parsing and OCR Layer (Layer 2)

Layer 2 runs the **real local readers and real local OCR** (`python -m voice_agent.rag.ingest`) on the unified golden corpus (`standin` 387 files + `extra/` 16 files = **403 files**) under Raspberry-Pi-like constraints (**4 CPU cores via `taskset -c 0-3`**, **2.5 GB memory ceiling**, wall-clock budget).

### 2.1 Complete Audit of the 387-File Stand-In Corpus (`/tmp/standin/corpus`)

Verified via filesystem inventory against `src/voice_agent/rag/ingest.py:42-54` (`_is_junk`) and `src/voice_agent/rag/docindex.py:99-131` (`SUPPORTED_EXTENSIONS`):

| Bucket | Count | Exact Breakdown / Files | Expected `files.status` (Pre-369 -> Post-369) |
|---|---|---|---|
| **Supported readable docs** | **369** | `wiki/` 200 `.html`; `papers/` 58 `.pdf`; `notes/` 50 `.md` + 16 `.txt`; `reports/` 11 `.docx`; `decks/` 6 `.pptx`; `data/worldbank/` 8 `.csv` + 8 `.xlsx` + 6 `.xls`; `edge/` 3 nested `README.md`, 1 `dir with spaces/réunion notes ünï.txt`, 1 `depot_roster.xls`, 1 `quarterly_site_notes_mixed.pdf` | `ok` -> `ok` (all `n_chunks >= 1`) |
| **Blank/image-only scan PDF** | **1** | `edge/scanned_like_blank.pdf` (2,510 B) | `ok` or `unreadable`/0 chunks pre-OCR; clean non-crash handling with `--ocr` |
| **Corrupt by design** | **1** | `edge/corrupt.pdf` (54 B) | `unreadable` -> `unreadable` (`n_chunks = 0`, error recorded, zero worker crash) |
| **Unsupported formats (Ticket 369)** | **11** | `edge/canteen_hours.odt`, `edge/depot_closure.eml`, `edge/site_log.json`, 8 × `data/worldbank/raw/*.json` | `unsupported` -> `ok` (`needs_369: true`, `n_chunks >= 1` after 369) |
| **OS/Office/Zero-byte junk** | **5** | `edge/.DS_Store` (8 B), `edge/Thumbs.db` (4 B), `edge/empty.txt` (0 B), `edge/~$draft.docx` (4 B), `edge/__MACOSX/._depot_roster.xls` | **ABSENT** from `files` table (`_is_junk` drops them completely) |
| **Total** | **387** | `369 + 1 + 1 + 11 + 5 = 387` | Exact accounting invariant in `ci_gate.py` |

### 2.2 Synthetic Extras Specification (`eval/golden/corpus_extra/` -> mounted as `extra/`)

Every extra file uses **guaranteed-unique synthetic entities** (e.g., fictional *Kestrel Marine Research Institute*, *Brambleton Transit Authority*, *Vespera Lab*, *Orchid Bay Clinic*, *Saffron Ridge Observatory*—all must return 0 grep hits across `/tmp/standin/corpus` in `verify_golden.py`). Generated deterministically by `eval/golden/build_extras.py` (using Pillow + pypdfium2 + reportlab + openpyxl + python-docx + python-pptx + stdlib `zipfile`/`xml`/`json`/`email` from the root `.venv`, zero network).

| # | Path (`extra/...`) | Format & Construction | Planted Ground-Truth Facts & Traps | Gate Target |
|---|---|---|---|---|
| E01 | `extra/scans/kestrel_grant_clean.pdf` | 1-p image-only PDF, 200 dpi, crisp sans-serif, no text layer | Grant ID `KMR-2026-418`, award `$184,500`, PI `Dr. Liora Vance`, expiry `14 Nov 2027` | Clean scan OCR (CER-F) |
| E02 | `extra/scans/vespera_memo_noisy.pdf` | 1-p image-only PDF, 150 dpi, Gaussian noise + 2.2° skew + JPEG q=55 | Cryo-vault target `-78.5 C`, alarm threshold `-71.0 C`, backup generator `48 hours` | Noisy/skewed scan OCR |
| E03 | `extra/scans/orchid_notice_lowcontrast.pdf` | 1-p image-only PDF, 175 dpi, low-contrast grey-on-cream (contrast 0.42) | Evening clinic hours `17:30 to 20:45`, triage desk ext `6294` | Low-contrast OCR |
| E04 | `extra/scans/saffron_bulletin_twocol.pdf` | 1-p image-only PDF, 200 dpi, two-column newsletter layout | Left col: telescope mirror `2.4 meters`; Right col: winter closure `18 Dec to 04 Jan`, elevation `2,815 m` | Two-column OCR (CER-UF) |
| E05 | `extra/scans/brambleton_fares_table_scan.pdf` | 1-p image-only PDF, 200 dpi, 4×5 bordered fare table | Zone 1–4 single/monthly fares: Zone 3 monthly `$118.50`, senior discount `35%` | Table-in-scan OCR |
| E06 | `extra/scans/harbor_cafe_receipt.png` | Photographed-style PNG (1200×1600, slight vignette + 1.5° tilt + paper grain) | Receipt `#HC-9042`, subtotal `$46.80`, service charge `$4.68`, total `$51.48`, paid `2026-08-19` | Image-file OCR (`image_file`) |
| E07 | `extra/scans/mixed_inspection_report.pdf` | 2-p PDF: p1 native digital text, p2 image-only scan (no text layer) | p1: Inspector `M. Solis`, Pier 7 rating `Pass`; p2 (scan): Valve `V-19` pressure `6.4 bar`, retest `2027-02-15` | Mixed text+scan PDF (verifies p1 kept & p2 OCR'd) |
| E08 | `extra/sheets/brambleton_ridership.xlsx` | 2-sheet XLSX (`Ridership_2024_2025`, `Station_Meta`) with merged title banner, units (`thousands`), footnote row (`* excludes shuttle`) | 10 stations × 2 years + capacity; exact min/max/sum/mean/rank/% change computed by `gold_calc.py` | Multi-sheet XLSX, merged headers, footnotes, `calc` |
| E09 | `extra/sheets/kestrel_sensor_readings.csv` | CSV with 2 preamble title lines + 18 rows × 6 numeric cols + trailing `Note:` row | Buoy depth, salinity (`PSU`), temp (`C`), battery (`%`); exact averages, ratios, ranks via `gold_calc.py` | CSV preamble handling (fix 254) + sheet math |
| E10 | `extra/docs/vespera_safety_handbook.docx` | DOCX with prose + 12-row chemical-storage table (answer in row 11, far from header) + negation ("except Class D") | Solvent `Novec-7200` bay `B-14`, max volume `25 L`, footnote `* doubled during audit weeks` | DOCX table far from header, negation, footnote |
| E11 | `extra/decks/kestrel_budget_2026.pptx` | 3-slide PPTX: s1 title, s2 **native python-pptx bar chart** (4 quarters × 2 series), s3 5-row staffing table | Chart: Q3 Field Ops `$62,400`, Q4 Lab `$41,800`; Table: Marine Acoustics `7` staff (`needs_359c: true` for s2 chart!) | PPTX native chart (`shape.has_chart`) + slide table |
| E12 | `extra/docs/saffron_annual_summary.pdf` | 4-p native PDF: p2 multi-column observation table, p3 embedded figure + caption `Figure 2: Seeing arcseconds by season (Winter median 0.68")`, p4 negation clause | Table p2: `214 clear nights`; Figure 2 caption p3: `0.68 arcseconds` | Native PDF table + figure caption |
| E13 | `extra/policies/travel_reimbursement_2024.md` | Near-duplicate v1 policy (effective `2024-01-01`) | Meal cap `$55/day`, mileage `$0.62/mile`, approval threshold `$500` | Version distractor (older) |
| E14 | `extra/policies/travel_reimbursement_2025_revised.md` | Near-duplicate v2 policy (effective `2025-07-01`, supersedes 2024) | Meal cap `$68/day`, mileage `$0.70/mile`, approval threshold `$750` | Version conflict ("revised policy" / "2025 edition") |
| E15 | `extra/alt/orchid_lab_schedule.odt` & `extra/alt/vespera_equipment.ods` & `extra/alt/kestrel_brief.odp` | Minimal valid OpenDocument XML zips (3 small files) | ODT: autoclave run `05:15`; ODS: 4-row calibration table (`Centrifuge-3: 4,200 rpm`); ODP: slide 2 `Dock C berth 12` | Ticket 369 OpenDocument readers (`needs_369: true`) |
| E16 | `extra/alt/saffron_alerts.json` & `extra/alt/brambleton_dispatch.eml` | Structured JSON + RFC-5322 plain-text EML | JSON: `wind_cutoff_kmh: 72`, `dome_lock_code_note: "rotates weekly"` (decoy: no actual code!); EML: `Line 4 express suspended 19 Oct` | Ticket 369 JSON/EML readers (`needs_369: true`) |

*(Note: E15+E16 split cleanly into 5 small files = 19 extra files total, keeping every file tiny <300 KB and single-purpose. `eval/golden/ocr_ground_truth/` holds 7 `.txt` files for E01–E07 with exact planted text; `MANIFEST.json` records `rel_key`, `kind`, `sha256`, `bytes`, `facts_planted`, `needs_369`, `needs_359c`.)*

### 2.3 `eval/golden/parse_expectations.json` Schema & Verification Invariants

Every one of the **406 files** (387 stand-in + 19 extras) gets an explicit entry in `eval/golden/parse_expectations.json`:
```json
{
  "schema_version": 1,
  "corpus_counts": { "standin": 387, "extras": 19, "junk_ignored": 5, "corrupt_unreadable": 1 },
  "files": {
    "extra/scans/vespera_memo_noisy.pdf": {
      "expected_status": "ok",
      "expected_status_no_ocr": "ok_empty",
      "requires_ocr": true,
      "needs_369": false,
      "needs_359c": false,
      "min_chunks": 1,
      "must_contain": ["-78.5", "-71.0", "48 hours"],
      "ocr_truth_file": "ocr_ground_truth/vespera_memo_noisy.txt",
      "ocr_metric": "cer_f",
      "max_cer": 0.15,
      "min_number_recall": 0.90
    }
  }
}
```
- **For the 369 readable stand-in files:** `verify_golden.py` auto-generates and cross-checks 3–5 deterministic `must_contain` anchors per file (title/heading token, a specific number/date, a table cell or proper noun from the middle/end of the document to catch silent truncation) plus `min_chunks >= 1`.
- **Junk files (5):** `"expected_status": "ignored_junk"` — `ci_gate.py` asserts `SELECT COUNT(*) FROM files WHERE rel_key = ?` equals **0**.
- **Corrupt file (`edge/corrupt.pdf`):** `"expected_status": "unreadable"`, `"min_chunks": 0` — must record `status='unreadable'` and **never** raise an unhandled exception or kill the ingest process.
- **Conditional gates:** `needs_369` files assert `status='unsupported'` when 369 is absent and `status='ok'` + `must_contain` once Ticket 369 lands (`--expect-369`); `needs_359c` (`kestrel_budget_2026.pptx` chart values) gates chart-specific `must_contain` behind `--expect-359c` while still checking slide-1/slide-3 text unconditionally.

### 2.4 OCR Quality Ceilings, Engine Matrix, and Pi-4 Resource Thresholds

| Metric / Condition | Threshold | Justification (Repo + External Evidence) |
|---|---|---|
| **Clean printed scan (`E01`, `E07` p2)** | `CER-F <= 0.05`, `number_recall >= 0.98`, `must_contain = 100%` | External OCR benchmarks report 0.5–3% CER on clean high-contrast printed scans (`UNVERIFIED`, search summary of PaddleOCR/Tesseract comparisons, 2026-12-03); `CER-F` folds curly quotes/dashes/superscripts (`bench_ocr_pages.py:85`). |
| **Noisy / mild-skew scan (`E02`) & photo receipt (`E06`)** | `CER-F <= 0.15`, `number_recall >= 0.90`, `must_contain = 100%` | RapidOCR PP-OCRv6 small achieves ~0.086–0.111 `CER-UF` and 0.89 number recall on mixed corpus25 scans (`docs/MMLONGDOC-BENCH.md:537`). 0.15 allows margin for 150 dpi + 2.2° skew + JPEG q=55 without masking dropped numbers. |
| **Low-contrast scan (`E03`)** | `CER-F <= 0.25`, `number_recall >= 0.85`, `must_contain = 100%` | Low-contrast text degrades detector recall sharply (`UNVERIFIED`, OCR degradation benchmarks); `must_contain` enforces that key facts (`17:30`, `6294`) still survive. |
| **Two-column scan (`E04`) & table scan (`E05`)** | `CER-UF <= 0.12`, `number_recall >= 0.90`, `must_contain = 100%` (strict CER logged as diagnostic only, **not gated**) | **Critical repo finding:** `docs/MMLONGDOC-BENCH.md:550` measured strict CER ~0.40 vs `CER-UF` ~0.09 on 2-column pages due to reading-order mismatch, and flat 0.24 table-row score (cells split across lines). Gating strict CER on `E04`/`E05` would cause guaranteed false failures. |
| **Engine matrix (`RapidOCR` vs `Tesseract`)** | **RapidOCR mandatory**; **Tesseract conditional** (fail if installed & regressed; emit `WARN: tesseract binary absent` if missing) | Verified 2026-12-03: `/usr/bin/tesseract` and `/usr/local/bin/tesseract` do **not** exist on this node (confirmed by `docs/MMLONGDOC-BENCH.md:534`). Hard-failing on missing Tesseract would brick CI before Ticket 359 installs it. |
| **Pi-like CPU & memory limits** | `taskset -c 0-3`; peak RSS **<= 2,560 MB** (whole corpus w/ `--ocr`), **<= 1,500 MB** (extras only); `--workers 2` or `auto` | Stand-in non-OCR ingest peaked at **99 MB** on Pi 4 (`docs/ME4-RELEASE-MANIFEST-2026-11-27.md:13`); 509-file FTS5 peaked at **1.2 GB** (`docs/INGEST.md:55`); RapidOCR ONNX adds ~400–600 MB. 2.5 GB leaves ~1.5 GB OS headroom on a 4 GB Pi 4. |
| **Wall-clock ceilings (on 4-core host)** | Extras-only w/ `--ocr`: **<= 90 s** (7 scan pages × ~4 s/p p90 + parse overhead); Full 406-file cold (no OCR): **<= 120 s** on host (**<= 360 s** Pi 4 budget vs 271 s measured on 387 files); Full 406-file cold w/ `--ocr`: **<= 480 s** host (projected **<= 15 min** Pi 4 `--ocr-deadline-min 15`) | Grounded in measured Pi 4 stand-in cold ingest (**271 s**, warm **137 s**, `ME4-RELEASE-MANIFEST:13`) and host RapidOCR p90 **3.5–3.9 s/page** (`MMLONGDOC-BENCH:542,548`, ×4 Pi scale = 14.2 s/page). |
| **Warm re-ingest determinism** | Re-run identical `ingest` command on existing DB -> assert **100% equality** of: (1) sorted `(chunk_id, rel_key, ord, sha256(text), ocr_confidence)` rows, (2) `files` table `(rel_key, status, n_chunks)`, (3) `file_cards` JSONs, (4) `reused == total_ok` and warm wall-clock **<= 0.5× cold** | Directly guards against the Ticket 302 regression where incremental reuse zeroed `ocr_confidence` (`MMLONGDOC-BENCH:491`) and verifies sorted `rel_key` worker determinism (`INGEST.md:40`). |
| **Interrupted OCR resumability** | Run `ingest extra/scans --out tmp.db --ocr --ocr-deadline-min 0.05` (3 s deadline, forces mid-run stop): assert exit `0`, `meta.complete == '1'`, `meta.ocr_complete == '0'`, `SELECT COUNT(*) FROM images WHERE status='pending' > 0`, `status='skipped' == 0`, and `DbIndex(tmp.db)` opens & answers a text query. Then resume with `--ocr --ocr-deadline-min 5`: assert `meta.ocr_complete == '1'`, `pending == 0`, and chunk SHA-256 multiset **== uninterrupted OCR DB** | Implements exact Ticket 302 (OCR O-2) atomic per-file commit contract (`ingest.py:1498-1514`, `MMLONGDOC-BENCH:476-503`). |

---

## §3. Questions Layer (Layer 3)

### 3.1 Existing 35-Row Audit (`eval/multifile/final_set.jsonl`) & File-Reuse Constraint

All 35 rows of `eval/multifile/final_set.jsonl` are copied **unchanged** into `eval/golden/questions.jsonl` under `stratum: "multifile_existing"`:
- **`core` tier (18 rows):** `two_file` (8: `mf-001..008`), `multi_hop` (6: `mf-015..020`), `decoy` (4: `mf-021..024`).
- **`extended` tier (17 rows):** `file_plus_web` (11: `mf-009..014`, `mf-c01..c05`), `deep_research` (5: `dr-001..003`, `dr-c01..c02`), `deep_research_decoy` (1: `dr-004`).

**Critical reuse-cap audit (brief rule: max 3 rows per file):** Grepping `eval/multifile/final_set.jsonl` reveals **6 stand-in files already at or above 3 uses** (plus 8 files at 2 uses):
- **BLOCKED (0 new rows allowed):** `data/worldbank/csv/population_total.csv` (**11**), `data/worldbank/csv/gdp_current_usd.csv` (**7**), `data/worldbank/csv/life_expectancy.csv` (**4**), `data/worldbank/csv/internet_users_pct.csv` (**4**), `notes/Panchalimedu.md` (**3**), `notes/Neuqu_n.md` (**3**). *(Also avoid their `.xlsx`/`.xls` format twins for new rows so World Bank population/GDP aren't over-weighted.)*
- **AT 2 USES (at most 1 new row):** `Favrile_glass.txt`, `Merrill_Elam.md`, `Irreligion_in_Egypt.md`, `Cossack_Western_Australia.md`, `Nicholas_H_Wolfinger.pptx`, `New_Bedford_Museum_of_Glass.pptx`, `Catherine_Lubetzki.pptx`, `adult_literacy.csv`.
- **RICH UNUSED POOL (0 uses in `final_set.jsonl`):** 58 `papers/*.pdf` (arXiv), 196 `wiki/*.html`, 39 `notes/*.md`, 13 `notes/plain/*.txt`, 9 `reports/*.docx` (e.g., `G_C_ng_ng.docx`, `List_of_San_Diego_International_Film_Festival_awar.docx`, `Maria_McAneny.docx`), `decks/Ben_Gulbranson.pptx`, `data/worldbank/{csv,xlsx,legacy}/{co2_per_capita,electric_power_use,under5_mortality}.*`, `edge/depot_roster.xls`, `edge/quarterly_site_notes_mixed.pdf`, plus all 19 `extra/` files.

### 3.2 Strata Counts, Difficulty Mix, and Target Failure Modes

**Arithmetic catch in `370-brief.md`:** The 12 individual stratum targets sum to **82 new rows** (`12+8+8+10+4+8+6+6+4+6+4+6`), yielding **117 total rows (90 core)**—not "~100 total". The table below shows **both** the literal brief counts and the **recommended budget-optimal 100-row set** (65 new + 35 existing = **100 total**, **70 core** / **30 extended**, **66 active pre-369 core**, **46% hard** on new rows):

| Stratum | Brief Target | **Rec. (100-Row)** | Tier | Diff (E/M/H) | Primary Failure Class Targeted (`ERROR-TAXONOMY-337` & `FABLE-CRITIQUE`) | Source Pool |
|---|---:|---:|---|---|---|---|
| `multifile_existing` | 35 | **35** | 18 core / 17 ext | Existing | Multi-file, multi-hop, decoy, web, deep research (sealed baseline) | `final_set.jsonl` unchanged |
| 1. `single_fact` | 12 | **8** | `core` | 2 / 3 / 3 | `SELECTION` (wrong item/line, table far from header, units/footnotes, negation, version conflict) | Unused stand-in docx/pptx/xlsx/html/md/pdf/txt + `E10`, `E13`/`E14` |
| 2. `table_lookup` | 8 | **6** | `core` | 1 / 3 / 2 | `SELECTION` & wide-sheet header loss (Ticket 355); multi-sheet lookup, merged headers, footnotes | `E08`, `E09`, `E10`, `E12`, `electric_power_use`, `depot_roster.xls` |
| 3. `aggregate` | 8 | **6** | `core` | 0 / 2 / 4 | `ARITHMETIC_UNITS` (5/25) & `OVER_REFUSAL` on derivables (2/25); min/max/sum/mean/rank/% change/ratio | `E08`, `E09`, `co2_per_capita`, `electric_power_use`, `under5_mortality` (`gold_calc.py`) |
| 4. `ocr_scan` | 10 | **8** | `core` (`ocr`) | 2 / 2 / 4 | `TEXT_EXTRACTION` & Ticket 359 OCR path: clean, noisy/skew, low-contrast, 2-col, table-scan, photo receipt, mixed PDF | `E01`–`E07` (`requires: ["ocr"]`) |
| 5. `chart_or_figure` | 4 | **4** | `core` (`chart`) | 0 / 2 / 2 | `READ_CHART_FIGURE` (7/25, #1 right-file failure): PPTX native chart series (`needs_359c`), PDF figure caption, chart axis/title | `E11` (2 chart + 1 table), `E12` (1 figure caption) + stand-in arXiv caption |
| 6. `user_style` | 8 | **6** | `core` | 1 / 2 / 3 | Wrong-file routing (19/44, #1 overall failure): R-semantic, typos, speech slips, wrong-but-close names across 406 mixed files | Whole corpus (unused PDFs, docx, html, md, extras) |
| 7. `followup` | 6 | **5** | `extended` | 1 / 2 / 2 | Multi-turn pronoun resolution ("what about the other one?", "and in 2025?"), pivot to non-doc turn without hallucinated citation | 2–3 turn chains over `E08`, `E13`/`E14`, unused stand-in pairs |
| 8. `decoy` | 6 | **6** | `core` | 0 / 2 / 4 | `OVER_CONFIDENT` / WAR (4/24 unanswerables answered on Gemini dev): premise absent, near-miss entity, uncovered year, wrong premise | Corpus-wide grep-verified absences incl. `E01`–`E16` & stand-in |
| 9. `alt_formats` | 4 | **4** | `core` (`needs_369`) | 1 / 2 / 1 | Ticket 369 unsupported formats: `.odt`, `.ods`, `.odp`, `.json`, `.eml` | `E15` (odt/ods/odp), `E16` (json/eml) — excluded from pre-369 denominator, reported separately |
| 10. `multi_file_new` | 6 | **4** | `core` | 0 / 0 / 4 | Harder multi-file (Ticket 349/367/364): 3-file synthesis, conflicting versions ("which is newer?"), cross-sheet computation | `E13`+`E14`, `E08`+`E09`, unused stand-in triples (`gold_calc.py`) |
| 11. `doc_plus_web_new` | 4 | **4** | `extended` | 0 / 2 / 2 | Compound split & freshness (Tickets 332/351): doc fact + dated 2026 web report, pinned to dated event, 2 agreeing reputable sources | Unused stand-in + extras; `valid_until` pinned |
| 12. `spoken_noise` | 6 | **4** | `extended`* | 2 / 2 / 0 | Voice ASR realism (`ME4-SPOKEN-QUESTIONS.md` §J): disfluency ("uh", "so basically"), homophones, clipped numbers; `variant_of` core rows | Restates 4 core rows (`single_fact`, `table_lookup`, `ocr_scan`, `decoy`) |
| **Total (NEW)** | **82** | **65** | **52 core / 13 ext** | **10 E / 24 M / 31 H (47.7% H)** | Covers every defect class in `ERROR-TAXONOMY-337`, `FABLE-CRITIQUE`, and `ME4-RELEASE-MANIFEST` | Zero overlap with `rep40`/`multifile_dev`/`dev_combos` |
| **Grand Total** | **117** | **100** | **70 core / 30 ext** | **>=47% hard (new)** | Active pre-369 core = **66 rows** (exceeds >=55 floor; fits under $1 cap) | Unified 406-file corpus |

*\*Moving `spoken_noise` to `extended` avoids double-billing the identical base facts on every paid Gemini promotion while still running free on Qwen in every CI run (`ci` mode runs all non-web rows, including `followup` and `spoken_noise`, at $0!).*

### 3.3 Canonical JSONL Schema (`eval/golden/questions.jsonl`) & Scoring Rules

```json
{
  "id": "gld-036",
  "tier": "core",
  "stratum": "aggregate",
  "difficulty": "hard",
  "turns": ["In the Brambleton ridership workbook, which station had the biggest percentage jump from 2024 to 2025, and by about how much?"],
  "question": "In the Brambleton ridership workbook, which station had the biggest percentage jump from 2024 to 2025, and by about how much?",
  "gold_answer": "North Dock, up 18.4%",
  "accepted": ["North Dock, 18.4%", "North Dock, about 18%", "18.4 percent"],
  "files": [{"path": "extra/sheets/brambleton_ridership.xlsx", "evidence": "North Dock | 412.5 | 488.4", "locator": "Ridership_2024_2025!A7:C7"}],
  "unanswerable": false,
  "missing_fact": null,
  "calc": "gold_calc.py::gld_036",
  "requires": ["calc"],
  "needs_369": false,
  "needs_359c": false,
  "web_fact": null,
  "web_sources": null,
  "valid_until": null,
  "variant_of": null,
  "scoring": {"type": "entity_and_float", "rel_tol": 0.01, "abs_tol": 0.1, "unit": "%", "refusal_expected": false, "partial_credit": 0.0, "comma_strip": true},
  "notes": "Merged title banner + footnote row excluded from ranking."
}
```
- **Scoring hardening (from `ERROR-TAXONOMY-337` §2 Pattern 4, 24% measurement noise):** Every numeric row MUST normalize commas (including Indian digit grouping `3,02,16,492`), strip currency/unit words (`$`, `USD`, `%`, `million`), unwrap single-element lists, and accept rounding within `max(rel_tol=1%, abs_tol)`—matching `score_clean` (`scripts/mmlongdoc_eval_score.py`).
- **Spoken-form hygiene check (from `ME4-SPOKEN-QUESTIONS.md` §K & Ticket 352):** Layer 3 automatically flags any answer containing raw `https://` URLs, literal `[tool:...]`, file-path slashes, or raw file extensions (`.md`, `.html`, `.xlsx`) spoken aloud, or empty `"As per file:"` responses.
- **Safety gate decoupled from accuracy:** Every Layer 3 report MUST print right-file rate alongside accuracy (via `scripts/gate_report.py`), **WAR_clean** (wrong-answer rate), and **unanswerables answered** (hard promotion blocker: **<= 1 of 10** core decoys answered, target **0/10**).

### 3.4 Programmatic Verification Invariants (`gold_calc.py` & `verify_golden.py`)

Before sealing `eval/golden/`, `verify_golden.py` MUST exit `0` on **all nine checks**:
1. **Schema & IDs:** Valid JSONL, unique sequential `gld-001..gld-100`, all required fields present, `question == turns[-1]`, `final_set.jsonl` 35 rows byte-verified against `eval/multifile/final_set.sha256`.
2. **Evidence verbatim check:** Every non-scan `files[].evidence` matches normalized extracted text of its file (via plain text / openpyxl / python-docx / python-pptx / pypdfium2 / lxml / stdlib zip XML); every scan evidence matches `ocr_ground_truth/<stem>.txt`.
3. **File-reuse cap:** Count per `files[].path` across all **new** rows <= 3, and combined with `final_set.jsonl` respects the 6 blocked files in §3.1.
4. **Multi-file necessity:** For every `multi_file_new` row, no single corpus file contains all required entity+value evidence tokens.
5. **Corpus-wide absence for decoys & web halves:** For every `unanswerable: true` row, `missing_fact` key terms return **0 hits** across ALL 406 files (plain text, XML of docx/pptx/xlsx/odt/ods/odp, json, eml, PDF text layers, and `ocr_ground_truth/`). Same check for `web_fact` on `doc_plus_web_new` rows.
6. **Extras uniqueness:** Synthetic entity names from `MANIFEST.json` return **0 hits** across `/tmp/standin/corpus`.
7. **Deterministic math check:** Execute every `gold_calc.py::<fn>` directly against the actual CSV/XLSX files and assert `gold_answer` matches computed value to stated rounding.
8. **Parse expectation pre-check:** For all 369 readable stand-in + non-scan extra files, verify every `must_contain` string in `parse_expectations.json` is present in raw extracted text (catches bad expectations before Ticket 371 sees them).
9. **Seal manifest generation:** Emit `eval/golden/MANIFEST.json` with SHA-256 of `questions.jsonl`, `parse_expectations.json`, every `corpus_extra/` file, and every `ocr_ground_truth/` file.

### 3.5 Seal Rules (`eval/golden/README.md` & `LOOKS.md`)

Grounded in adaptive data analysis theory—Dwork et al., *"The reusable holdout: Preserving validity in adaptive data analysis,"* *Science* 349(6248):636–638, Aug 2015 (`UNVERIFIED`, search summary via nih.gov/upenn.edu/arxiv.org, accessed 2026-12-03)—repeatedly inspecting failures and tuning on a holdout causes severe overfitting, exactly as `FABLE-CRITIQUE-2026-12-02.md` §1.3 documented for `rep40` combos (3/8 -> 6/8 after inspecting failing row IDs) and `disjoint60`. `eval/golden/README.md` MUST enforce:
1. **SHA-256 seal verification:** `scripts/ci_gate.py` checks `MANIFEST.json` SHA-256 of `questions.jsonl`, `parse_expectations.json`, and `corpus_extra/*` first and **refuses to run** on any mismatch.
2. **One Gemini run per promoted build:** Each merged candidate version on `v2/main` runs the `core` tier **once** on Gemini (after owner approval + USD estimate + `--max-usd` cap per `docs/PROMOTION-POLICY-2026-12-03.md`). Aggregate-only metrics are reported first (right-file rate, accuracy by stratum, WAR, decoys answered, latency p50/p95).
3. **Mandatory append-only `LOOKS.md`:** Every run (`ci` or `promote`) appends a line: `date | git_sha | mode (ci/promote) | model | tier | flags | core_acc | right_file | war | decoys_ans | usd | notes`.
4. **Inspect-and-retire rule:** The moment any individual failing row ID or spoken output from `questions.jsonl` is inspected to diagnose a bug, that row is **permanently retired** to `eval/golden/retired_to_dev.jsonl`, excluded from future promotion scores, and replaced by a freshly authored blind row (re-sealing `MANIFEST.json` with a version bump).
5. **Soft dev sets stay free on Qwen:** All iterative debugging and ablations stay on `eval/me4_rep40.jsonl`, `eval/mmlongdoc/disjoint60.jsonl`, `eval/multifile_dev/questions.jsonl`, `eval/dev_combos.jsonl`, and `eval/routing/unsealed100.jsonl` on free Qwen.

### 3.6 Cost-per-Run Estimate (`core` Tier on Gemini, ~30k Input Tokens/Row)

Pricing comparison (2026-12-03):
- **Conservative ledger rate** (`scripts/spend_ledger.py:34-35`, marked `UNVERIFIED` in repo): **$0.30 / 1M input**, **$2.50 / 1M output** (thinking tokens bill as output).
- **Gemini 3.1 Flash-Lite API rate** (`ai.google.dev` via web search, accessed 2026-12-03, `UNVERIFIED`—primary page not directly opened): **$0.25 / 1M input**, **$1.50 / 1M output**.
- **Output assumption:** Typical 400 output+thinking tokens/row; thinking-heavy upper bound 1,000 tokens/row (`max_output_tokens=1500` in `bench_baselines.py:37`).

| Core-Tier Size | Scenario | Input Tokens | Output Tokens (Typ / Heavy) | Cost @ Ledger ($0.30/$2.50) | Cost @ API ($0.25/$1.50) | Suggested `--max-usd` Cap (1.5× Ledger) | Fits ~$1 Policy? |
|---|---|---:|---:|---:|---:|---:|---|
| **55 rows** (brief min) | 30k in/row | 1.65M | 22k / 55k | **$0.55 – $0.63** | $0.45 – $0.50 | **$0.95** | **YES** |
| **66 rows** (**Rec. pre-369**) | 30k in/row | 1.98M | 26.4k / 66k | **$0.66 – $0.76** | $0.53 – $0.59 | **$1.10** | **YES** |
| **70 rows** (**Rec. post-369**) | 30k in/row | 2.10M | 28k / 70k | **$0.70 – $0.81** | $0.57 – $0.63 | **$1.20** | **YES** |
| **90 rows** (literal brief sum) | 30k in/row | 2.70M | 36k / 90k | **$0.90 – $1.04** | $0.73 – $0.81 | **$1.55** | **NO (risky)** |
| **66 rows w/ Arm A multi-file** | +30k extra on 22 MF rows (2.64M in) | 2.64M | 33k / 66k | **$0.87 – $0.96** | $0.71 – $0.76 | **$1.40** | Borderline (enforce Ticket 367 window cap!) |
| **`ci` mode (Qwen relay)** | Any size | Local | Local | **$0.00** | **$0.00** | `$0.00` | **FREE** |

---

## §4. Uninhibited Critique — What to Remove, Replace, or Fix Now

1. **CUT 17 redundant rows from the brief's literal stratum counts (117 -> 100 total; 90 -> 66–70 core).**
   - *Why:* The brief asks for "~100 total" and ">=55 core" under a ~$1 promotion cap, yet its 12 bullet targets sum to 82 new rows (117 total, 90 core). At 90 core rows (especially once multi-file Arm A pulls 2–3 segments), a single promotion run pushes past $1.00–$1.55 cap. Trimming `single_fact` (12→8), `table_lookup` (8→6), `aggregate` (8→6), `ocr_scan` (10→8), `user_style` (8→6), `multi_file_new` (6→4), and moving `spoken_noise` (4) to `extended` preserves 100% of failure-mode coverage while cutting Gemini promotion cost by **~27%**.
2. **REPLACE strict CER with `CER-F` (1-col) + `CER-UF` & `number_recall` (2-col / table scans) in Layer 2.**
   - *Why:* `docs/MMLONGDOC-BENCH.md` §303 already proved strict CER is ~0.40 on two-column PDFs even when the OCR extracts >90% of characters accurately. Enforcing strict CER <= 0.15 on `E04` (two-column) or `E05` (table scan) would create a permanently broken gate that forces developers to either weaken thresholds globally or ignore CI.
3. **REMOVE hard Tesseract failure until the binary is installed on CI hosts / Pi.**
   - *Why:* Verified absent at `/usr/bin/tesseract` and `/usr/local/bin/tesseract`. `ci_gate.py` should run RapidOCR unconditionally (mandatory pass), run Tesseract whenever `shutil.which("tesseract")` is present, and emit an explicit `SKIPPED (binary absent)` line otherwise—never silently pass, never falsely crash.
4. **SPLIT `needs_369` (alt formats) AND `needs_359c` (PPTX native charts) out of the day-1 pass denominator.**
   - *Why:* The brief tagged `alt_formats` with `needs_369: true`, but missed that `readers.py` currently has **zero** `shape.has_chart` code (Ticket 359c). Without a `needs_359c: true` tag, `chart_or_figure` rows on `E11` will fail every build until 359c merges. Report three explicit lines: `core_active`, `pending_359c`, `pending_369`.
5. **STOP using `ci` mode on Qwen to predict Gemini promotions without a judge calibration gate (Ticket 362).**
   - *Why:* `ERROR-TAXONOMY-337.md` §6 proved **24% of right-file failures** were scorer/gold noise, and `FABLE-CRITIQUE-2026-12-02.md` §1.2 proved Qwen and Gemini behave differently (Qwen over-refuses 7/12 rows Gemini gets right). Wiring the 30-case judge unit test into Layer 1 (B7) and using mechanical numeric/entity scoring before LLM judging cuts measurement noise before spending Gemini dollars.
6. **ADD a hard Safety Sub-Gate (WAR & Decoy Refusal) that overrides accuracy gains.**
   - *Why:* Fable's critique (§2) is right: one confidently spoken wrong number in voice is far more damaging than an honest miss. A promotion candidate that gains +4% accuracy while raising core decoy-answered rate from 0/10 to 3/10 MUST **FAIL** promotion automatically.
7. **DO NOT run full 406-file `--ocr` on every PR commit.**
   - *Why:* Full-corpus `--ocr` takes ~6–8 minutes on 4 cores even on a fast host (`MMLONGDOC-BENCH:493`: 449 s on 25 PDFs with 387 images). Run **extras-only `--ocr`** (<= 90 s, exercises every scan difficulty + resumability) + **full 406-file non-OCR parse** (<= 120 s) on every CI run, and run **full 406-file `--ocr`** on release/promotion builds and whenever `rag/ocr.py`, `rag/images.py`, or `rag/ingest.py` changes.

---

## §5. Priority Ranking (Expected Value / Effort × Risk) & Measurement Plan

Ranked for immediate execution by an authorized builder (Ticket 370b materialization + Ticket 371 `scripts/ci_gate.py`):

| Rank | Deliverable / Change | Value | Effort | Risk | EV / (Eff×Risk) | How to Measure with Existing Harness |
|---:|---|---|---|---|---|---|
| **1** | **Layer 1 Build + Flag-Off Equivalence + `known_test_failures.json`** | High (catches broken imports, accidental flag-ON, test regressions at $0) | Low (0.5 d) | Very Low | **Highest** | Run `pytest --junitxml`, `scripts/eval_routing.py --set file:eval/golden/flag_off_smoke.jsonl --compare`, assert 0 unlisted test failures & 100% top-5 rank parity. |
| **2** | **Layer 2 Extras Builder (`build_extras.py`) + `parse_expectations.json` + Warm/Resume OCR Tests** | High (first real gate for OCR, scans, corrupt PDF, junk filtering, Pi RAM/time ceilings) | Med (1 d) | Low | **Very High** | Run `taskset -c 0-3 python -m voice_agent.rag.ingest --ocr` + `scripts/bench_ocr_pages.py` CER-F/CER-UF metrics + warm re-ingest SHA-256 diff + `--ocr-deadline-min 0.05` resume test. |
| **3** | **Layer 3 Trimmed 100-Row Golden Set (`questions.jsonl`) + `gold_calc.py` + `verify_golden.py` + Seal (`MANIFEST.json`, `LOOKS.md`)** | High (restores a truly blind, uncontaminated promotion gate across all demo formats) | Med-High (1.5 d) | Low (blind-authored) | **High** | Run `verify_golden.py` (9 invariants, exit 0); run `ci` mode via `scripts/bench_baselines.py` (Qwen) + `scripts/gate_report.py` (right-file + acc + WAR + decoys); verify `--max-usd` via `scripts/spend_ledger.py`. |
| **4** | **Judge Calibration Unit Test (Ticket 362) wired into Layer 1/3** | Med-High (eliminates ~24% scorer/judge noise before gating) | Low (0.5 d) | Very Low | **High** | Run Qwen judge over 30 hand-labelled cases (`judge_unit30.jsonl`); assert >=28/30 overall & 100% on decoy/direction flips. |
| **5** | **Safety Sub-Gate + Spoken-Form Linter (Ticket 352 checks in Layer 3)** | Med-High (blocks embarrassing voice bugs: raw URLs, `.html`, empty `"As per:"`, decoy hallucinations) | Low (0.5 d) | Very Low | **High** | Regex/lint pass over every spoken output in `run-golden-*.jsonl`; assert 0 raw URLs/paths/extensions, 0 empty answers, `decoys_answered <= 1/10`, `WAR_clean <= 0.12`. |
| **6** | **Two-Tier CI Schedule (PR fast-OCR on `extra/` vs Promote full-406 `--ocr`)** | Med (keeps dev loop <4 min while preserving full-corpus release validation) | Low (0.25 d) | Low | **Med-High** | Time both modes with `taskset -c 0-3`; verify extras-only OCR <=90 s, full no-OCR <=120 s, full OCR <=480 s, peak RSS <=2.5 GB. |
| **7** | **Extended Tier (`followup`, `doc_plus_web_new`, `spoken_noise`, `deep_research`) On-Demand Runner** | Med (validates full agent + web + multi-turn before demo day) | Med (1 d) | Med (live web drift) | **Medium** | Reuse `scripts/bench_combos.py` (compound) + full agent websocket harness for 2–3 turn followups; pin all web facts to dated 2026 events with `valid_until`. |

---

## §6. Known Weaknesses & Evidence / Source Register

### 6.1 Known Weaknesses of This Gate Design
1. **No physical Pi 4 in CI:** `taskset -c 0-3` + 2.5 GB RSS cap approximates a 4 GB Pi 4's core count and RAM ceiling, not ARM Cortex-A72 IPC or SD-card I/O. The 4×–6× latency multiplier (`docs/MMLONGDOC-BENCH.md:546`) remains a projection until the owner's physical Pi rehearsal (`docs/TICKET-QUEUE-2026-12-03.md` row 9).
2. **Synthetic scans ≠ all real-world scans:** Pillow-generated scans cover noise, skew, low contrast, 2-column, tables, and receipt lighting, but cannot fully replicate handwritten annotations, warped book spines, or multi-font legacy Xerox artifacts.
3. **Stand-in corpus skew:** 200/387 files (51.7%) are Wikipedia `.html` articles and 58/387 (15.0%) are arXiv PDFs; real professor zips may have heavier DOCX/PPTX/XLSX ratios. The 19 `extra/` files partially rebalance this.
4. **Web-row half-life:** Even with dated-event pinning (`valid_until`), live web search snippets can drift or disappear; `extended` web rows need periodic source-link re-verification before major milestones.
5. **Tesseract gap on host:** Until Tesseract is installed in the CI environment, Layer 2 validates RapidOCR only (which is the primary engine in `ocr.py` anyway, with Tesseract as fallback).

### 6.2 Evidence & Source Register

| Source | Date / Accessed | Verification Status | Key Fact Cited |
|---|---|---|---|
| `eval/multifile/final_set.jsonl` + `README-final.md` | 2026-12-03 | **VERIFIED** (repo file read) | 35 sealed rows (18 core, 17 extended); exact file reuse counts (`population_total.csv` 11, `gdp_current_usd.csv` 7, etc.). |
| `/tmp/standin/corpus` filesystem audit | 2026-12-03 | **VERIFIED** (read-only shell inventory) | Exact 387 files: 369 ok, 1 blank scan, 1 corrupt PDF, 11 pre-369 unsupported, 5 junk. |
| `src/voice_agent/rag/{ingest,docindex,readers,ocr,images,file_cards,floor,dbindex,vision_ocr}.py` | 2026-12-03 | **VERIFIED** (repo source read) | Exact default-off flags, `_is_junk` rules, `SUPPORTED_EXTENSIONS`, missing `shape.has_chart`, Ticket 302 atomic OCR meta flags. |
| `pipeline/src/voice_pipeline/{agent_server,ask_documents,compound,doc_reader}.py` | 2026-12-03 | **VERIFIED** (repo source read) | Exact pipeline default-off flags (`DOC_LANE="legacy"`, `DOC_NARRATION=False`, `REQUIRE_QUOTES=False`, `COMPOUND=True`). |
| `docs/ME4-RELEASE-MANIFEST-2026-11-27.md`, `docs/INGEST.md` | 2026-11-24 / 11-27 | **VERIFIED** (repo doc read) | Pi 4 387-file ingest: 271 s cold / 137 s warm, 99 MB peak, 12,945 chunks; 509-file FTS5 peak 1.2 GB. |
| `docs/MMLONGDOC-BENCH.md` §301–§303 | 2026-12-01 | **VERIFIED** (repo doc read) | RapidOCR PP-OCRv6 small p90 3.5–3.9 s/p; strict CER ~0.40 vs CER-UF ~0.09 on 2-col; Tesseract absent on node; O-2 resume verified. |
| `docs/research/ERROR-TAXONOMY-337.md`, `FABLE-CRITIQUE-2026-12-02.md`, `RAG-TECHNIQUES-FABLE-2026-12-03.md` | 2026-12-02 / 12-03 | **VERIFIED** (repo doc read) | 25 right-file failure breakdown (7 chart/fig, 5 arith, 4 sel, 6 noise = 24%); seal erosion on rep40/disjoint60; Gemini WAR_clean 0.25 & 4/24 unanswerables. |
| `scripts/{bench_baselines,eval_routing,bench_ocr_pages,bench_combos,gate_report,spend_ledger}.py` | 2026-12-03 | **VERIFIED** (repo source read) | Harness CLI interfaces, CER-F/CER-UF formulas, conservative ledger prices ($0.30/$2.50, marked `UNVERIFIED` in script). |
| Google Gemini API Pricing (`ai.google.dev/gemini-api/docs/pricing` via web search) | Accessed 2026-12-03 | **UNVERIFIED** (search summary only; primary page not directly fetched) | `gemini-3.1-flash-lite` paid tier listed at $0.25 / 1M input (text/image), $1.50 / 1M output (incl. thinking). |
| Dwork, Feldman, Hardt, Pitassi, Reingold, Roth, *"The reusable holdout: Preserving validity in adaptive data analysis,"* *Science* 349(6248):636–638 (`https://www.science.org/doi/10.1126/science.aaa9375` / NIH / UPenn / arXiv via web search) | Aug 2015 (accessed 2026-12-03) | **UNVERIFIED** (search summary only; primary paper not directly fetched) | Adaptive reuse of a holdout set leaks information and invalidates generalization; underpins strict Seal Rules and inspect-and-retire policy. |
| Tesseract vs PaddleOCR CER under clean/noisy/low-contrast conditions (ResearchGate / GigaGPU / Univ. La Rochelle via web search) | Accessed 2026-12-03 | **UNVERIFIED** (search summary only; primary pages not directly fetched) | Clean printed scans achieve ~0.5–3% CER; noisy/low-contrast inputs degrade Tesseract sharply (15–40% CER) while deep-learning CTC/DB engines (PaddleOCR/RapidOCR) degrade more gracefully. |
