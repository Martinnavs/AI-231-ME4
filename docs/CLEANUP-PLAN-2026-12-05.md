# ME4 Freeze Cleanup Plan (2026-12-05)

Read `docs/TOMBSTONES.md` and `docs/FREEZE-DRAFT-2026-12-05.md` first.

**Merge-safety boundary (hard rule on `exp/p440`):** Other active branches are editing `doc_loop.py`, `doc_analyze_v2.py`, `recap.py`, `recon.py`, `agent_server.py`, `ocr.py`, `ingest.py`, `outbox.py` (only the 15-line additive `outbox_ui` fallback hook lands here), `hard_mode.py`, `gemini_grounding.py`, `trusted_sources.py`, and `ci_gate.py`. Every item below is tagged:
- **SAFE-NOW** — doc/Makefile/zero-reference script moves with zero import impact (executed on `exp/p440`).
- **LATER** — code or test-imported moves deferred until after the freeze merge, listed with risk and guarding tests.

---

## 1. Feature Flags and Environment Switches

Evidence and recommendations follow `docs/FREEZE-DRAFT-2026-12-05.md` and `docs/TOMBSTONES.md`.

### 1.1 Answering & Document Lane (`pipeline/src/voice_pipeline/`)

| Flag / env var | Code default | Owner module | Freeze rec / tombstone | Evidence & action | Tag |
|---|---|---|---|---|---|
| `DOC_LANE` | `"legacy"` (`agent_server.py`) / `"wholedoc"` (`ci_gate.py`) | `agent_server.py` | **ON (`wholedoc`)** | Base of all v2 numbers. Flip default to `wholedoc` post-freeze. | LATER |
| `DOCS_READER_BUDGET_S` | `15.0` | `agent_server.py` | **15.0 s** | Owner decision (2026-12-04). Keep. | LATER |
| `DOC_MULTIFILE` | OFF (`0`) | `doc_reader.py`, `ci_gate.py` | **ON** | Required for multi-file comparison/hop queries. | LATER |
| `DOC_LOOP` | OFF (`0`) | `doc_loop.py`, `agent_server.py` | **ON** | Bounded cascade behind step 0. | LATER |
| `DOC_BRIDGE_HOP` | OFF (`0`) | `doc_loop.py`, `doc_bridge.py` | **ON** | Code-driven bridge hop inside `DOC_LOOP`. | LATER |
| `DOC_SHEET_SQL` | OFF (`0`) | `doc_loop.py` | **ON** | Aggregates 6/6; sealed jumped 10 -> 14/21 on Qwen. | LATER |
| `DOC_SHEET_DATES` | OFF (`0`) | `doc_loop.py`, `sheet_sql.py` | **ON** | ISO date normalization + report date anchor. | LATER |
| `DOC_AGG_ROUTE` | OFF (`0`) | `intent_parser.py`, `sheet_sql.py` | **ON** | Deterministic aggregate routing without force-loop. | LATER |
| `DOC_LOOP_SQL_DEDUP` | OFF (`0`) | `doc_loop.py` | **ON** | Prevents repeated identical SQL queries in loop. | LATER |
| `DOC_READER_RETRY` | OFF (`0`) | `doc_reader.py` | **ON** | Retries transient malformed JSON / errors (>= 3 s left). | LATER |
| `DOC_QUOTE_NORM` | OFF (`0`) | `doc_reader.py` | **ON** | Format-tolerant quote verification (sealed 17 -> 20/21). | LATER |
| `DOC_INTENT_COMPARE` | OFF (`0`) | `intent_parser.py` | **ON** | Replaces `DOC_INTENT_COUNTS` (tombstone 1). | LATER |
| `DOC_CONFLICT` | OFF (`0`) | `doc_conflict.py`, `doc_reader.py` | **ON** | Fixes edge `ed-001`; 0 false conflicts on sealed/probe/ME3. | LATER |
| `DOC_ANALYZE_V2` | OFF (`0`) | `doc_analyze_v2.py` | **Conditional** | ON only if merged golden paired gate has 0 right->wrong and 0 ME3 firings; else OFF. | LATER |
| `DOC_ANALYZE` | No-op (deleted) | Tombstone 10 | **Remove dead refs** | Deleted 407c planner; keep tombstone note, prune leftover env refs post-freeze. | LATER |
| `DOC_INTENT_COUNTS` | OFF (`0`) | `intent_parser.py` | **OFF (Tombstone 1)** | Regressed sealed 14/21 -> 9/21. Delete dead branch post-freeze. | LATER |
| `DOC_TRUNC_GUARD` | OFF (`0`) | `dbindex.py` | **OFF (Tombstone 1)** | Measured worse with `DOC_INTENT_COUNTS`. Delete post-freeze. | LATER |
| `DOC_SQL_AUTHOR` | OFF (`0`) | `sql_author.py` | **OFF (Tombstone 7)** | No measured latency/accuracy win over loop SQL. Keep opt-in or prune post-freeze. | LATER |
| `DOC_DOCWEB` | OFF (`0`) | `intent_parser.py`, `doc_reader.py` | **OFF** | Gate has no production web; web golds unverified (tombstone 17). | LATER |
| `DOC_HARD_MODE` | OFF (`0`) | `hard_mode.py`, `agent_server.py` | **OFF (pending 420+433)** | Requires RECAP notebook on every DeepSeek turn (ticket 434). | LATER |
| `DOC_OUTBOX`, `OUTBOX_*` | OFF (`0`), port `8765`, words `60` | `outbox.py`, `outbox_ui.py` | **OFF** | Unit-tested; pending live Pi inbound-LAN confirmation. | LATER |
| `DOC_EXPORT` | OFF (`0`) | `doc_loop.py`, `agent_server.py` | **OFF** | Verified in gate (`hrd-013` 80/80 spot cells); follows `DOC_OUTBOX`. | LATER |
| `DOC_NARRATION` | OFF (`0`) | `agent_server.py`, `doc_narration.py` | **OFF** | Spoken filler narration during slow document turns. | LATER |
| `PROVIDER_FAILOVER*` | ON (`1`), `gemini,openrouter` | `provider_failover.py` | **ON (prod)** | Off inside `ci_gate` Gemini runs so spend stays deterministic. | LATER |

### 1.2 Ingest, OCR & UI (`src/voice_agent/`)

| Flag / env var | Code default | Owner module | Freeze rec / tombstone | Evidence & action | Tag |
|---|---|---|---|---|---|
| `VOICE_AGENT_RAG_OCR` | ON (`1`) | `ingest.py` | **ON** | Shipped default (ticket 359a); no-op on born-digital corpora. | LATER |
| `VOICE_AGENT_RAG_SHEET_SQL` | ON (`1`) | `sheet_sql.py`, `ingest.py` | **ON** | Builds `<corpus.db>.sheets.db` for SQL & conflict checks. | LATER |
| `VOICE_AGENT_RAG_XLSX_FORMULAS` | ON (`1`) | `readers.py`, `sheet_sql.py`, `xlsx_formulas.py` | **ON** | Evaluates spreadsheet formulas at ingest (ticket 390a). | LATER |
| `VOICE_AGENT_RAG_PDF_DIAGRAM` | ON (`1`) | `pdf_diagram.py`, `convert.py` | **ON** | Vector diagram extraction (v2 default ON via `VOICE_AGENT_RAG_PDF_DIAGRAM_V2=1`, tombstone 9). | LATER |
| `OCR_BACKEND` | `"local"` | `ocr.py` | **`local` / `vision` / `auto`** | Ticket 432 adds local-first vision fallback for `auto`. | LATER |
| `VISION_OCR_MAX_USD` | None (required in vision) | `vision_ocr.py` | **Required cap** | Hard spend rail; `VISION_OCR_MODEL`, `VISION_OCR_LEDGER`, `VISION_OCR_CACHE`. | LATER |
| `VOICE_AGENT_RAG_TABLE_HEADERS` | `"legacy"` | `readers.py`, `ingest.py` | Keep | Changing forces full DB rebuild. | LATER |
| `VOICE_AGENT_RAG_PLAIN_FALLBACK` | `"0"` | `docindex.py`, `ingest.py` | Keep | Opt-in plain-text fallback for unknown extensions. | LATER |
| `DOC_ROUTE_V2`, `DOC_CARDS_V2`, `DOC_FLOOR` | OFF / empty | `dbindex.py`, `floor.py` | Keep opt-in | Used by eval/routing ablations; prune unused switches post-freeze. | LATER |
| `UI_WORKSPACE`, `UI_MAX_MB`, `ME4_UI` | `~/me4-workspace`, `200`, `0` | `ui/upload_server.py`, `up.sh` | **Opt-in** | Added on `exp/p440`; `ME4_UI=1` starts upload UI with `make up`. | SAFE-NOW |

---

## 2. Dead or Superseded Modules and Scripts

| Item | Status / reason | Risk & guarding test | Tag |
|---|---|---|---|
| `scripts/me4_tempted_old.py` | Superseded one-off ticket 209 oracle script; zero references in `src/`, `pipeline/`, `tests/`, `Makefile`. | Zero import impact. **Moved to `scripts/experiments/me4_tempted_old.py`.** | SAFE-NOW (done) |
| `scripts/run_gemini_sufficiency.sh` | Superseded Nov 2026 paid experiment shell script; zero references anywhere. | Zero import impact. **Moved to `scripts/experiments/run_gemini_sufficiency.sh`.** | SAFE-NOW (done) |
| `scripts/me4_ask_eval.py`, `me4_entry_eval.py`, `me4_context_ablate.py`, `me4_selection_ablate.py`, `me4_scale_probe.py`, `me4_mockday.py` | Earlier ME4 ablation/probe harnesses superseded by `scripts/ci_gate.py`, but still imported directly by tests. | Medium risk (breaks pytest imports if moved blindly). Guarded by `tests/test_me4_entry_eval.py`, `tests/rag/test_file_context.py`, `tests/rag/test_selection_options.py`, `tests/test_me4_scale.py`, `tests/test_me4_mockday.py`. Archive together with or after retiring those legacy tests. | LATER |
| `scripts/bench_mmlongdoc*.py`, `mmlongdoc_*.py` | MMLongDoc benchmark runners from Nov 2026 research phase. | Low-medium risk; check `tests/test_mmlongdoc*` before moving to `scripts/experiments/`. | LATER |
| `src/voice_agent/rag/pdf_diagram.py` vs `pdf_diagram_v2.py` | `pdf_diagram_v2.py` supersedes v1 heuristics (tombstone 9), **but** imports low-level geometry/text helpers from `pdf_diagram.py` (`from voice_agent.rag import pdf_diagram as base`). | High risk if deleted. Guarded by `tests/test_pdf_diagram_391.py` and `tests/test_pdf_diagram_v2_411.py`. Consolidate geometry helpers after freeze. | LATER |
| `pipeline/src/voice_pipeline/doc_packs.py` / `sufficiency.py` / `sql_author.py` | Legacy or opt-in (tombstone 7) paths still wired behind flags. | Medium risk; guarded by `pipeline/tests/test_sufficiency*`, `pipeline/tests/test_sql_author*`, `pipeline/tests/test_doc_reader*`. Prune only after flag defaults are frozen. | LATER |
| `pipeline/src/voice_pipeline/doc_reader.py` (`DOC_INTENT_COUNTS` / `DOC_TRUNC_GUARD` dead branches) | Tombstone 1 closed both flags OFF permanently. | Low risk post-freeze; guarded by `pipeline/tests/test_intent_parser*`, `tests/rag/test_dbindex*`. | LATER |

---

## 3. Stale Documentation Archived (`docs/archive/`)

**SAFE-NOW (done on `exp/p440`):** Moved 18 superseded Nov / early-Dec historical snapshots and completed experiment logs from `docs/` into `docs/archive/` with a pointer index in [`docs/archive/README.md`](archive/README.md):
- Historical status/handoffs: `ME4-STATUS-2026-11-24.md`, `ME4-STATE-2026-11-25.md`, `ME4-HANDOFF-2026-11-26.md`, `ME4-PI-RUN.md`, `ME4-PI-RERUN.md`
- Superseded specs/queues: `BENCHMARK-PROTOCOL-IDEATION-2026-11-27.md`, `TICKET-QUEUE-2026-12-03.md`, `CI-GATE-SPEC-2026-12-03.md`
- Pre-v2 critiques: `CRITIQUE-EXTRACTION-2026-11-26.md`, `CRITIQUE-GENERATION-2026-11-26.md`, `CRITIQUE-RETRIEVAL-2026-11-26.md`, `GEMINI-NEON-CRITIQUE-2026-11-26.md`, `FROZEN-ADVERSARIAL-CRITIQUE-2026-11-27.md`
- Completed Nov experiments: `SUFFICIENCY-EXPERIMENT-PLAN-2026-11-27.md`, `SUFFICIENCY-EXPERIMENT-RESULTS-2026-11-27.md`, `SUFFICIENCY-EXPERIMENT-RESULTS-2026-11-28.md`, `SUFFICIENCY-REVIEW-2026-11-27.md`, `PROMPT-TEMPORAL-RESEARCH-2026-11-26.md`

Verified zero active code/test file reads against these 18 files before moving (kept `AGENT-BENCHMARK.md`, `TURN-TRACE.md`, `PROFILE.md`, `AGENT-ASSESSMENT.md`, `SEARCH-SPEC.md`, `HANDOFF.md`, `INDEX.md`, and all active ME4 docs in `docs/`).

**LATER (post-freeze):** Archive `docs/HANDOFF-2026-12-04.md`, `docs/BASELINE-2026-12-04.md`, `docs/TICKET-QUEUE-2026-12-04.md`, `docs/ME4-NEXT-PLAN.md`, and `docs/handoff-briefs/*` once `eval/final_holdout/FREEZE.md` is published.

---

## 4. Duplicated Helpers (All `LATER` — Do Not Refactor Before Freeze Merge)

| Helper pattern | Current locations | Risk & guarding tests | Tag |
|---|---|---|---|
| Truthy env-flag parsing (`_TRUTHY` / `_FLAG_ON` / `_env_flag`) | `doc_loop.py`, `intent_parser.py`, `outbox.py`, `hard_mode.py`, `doc_reader.py`, `provider_failover.py`, `dbindex.py` | Low risk once branches merge; currently high merge-conflict risk because multiple branches edit these files. Guarded by all `pipeline/tests/test_doc_*`, `test_outbox_418.py`, `test_hard_mode*`. | LATER |
| `_local_lan_ip()` (UDP socket probe for LAN IP) | `pipeline/src/voice_pipeline/outbox.py:750`, `src/voice_agent/ui/upload_server.py:111` | Cross-venv boundary (root `voice_agent` vs `pipeline/` `voice_pipeline` do not share a package install). Keep duplicated intentionally or move to a tiny shared helper only if venvs unify. Guarded by `test_outbox_418.py::test_site_url_format`, `test_upload_ui_441.py`. | LATER |
| `_esc()` / HTML escaping & `_is_unsafe_path()` | `pipeline/src/voice_pipeline/outbox.py`, `outbox_ui.py`, `src/voice_agent/ui/upload_server.py` | Same cross-venv boundary; keep tiny local 2-line wrappers until venvs unify. Guarded by `test_outbox_418.py`, `test_outbox_ui_442.py`, `test_upload_ui_441.py`. | LATER |
| `VOICE_AGENT_RAG_XLSX_FORMULAS` env check | `src/voice_agent/rag/readers.py:517`, `src/voice_agent/rag/sheet_sql.py:868` | Low risk post-freeze; centralize as `xlsx_formulas.enabled()`. Guarded by `tests/test_xlsx_formulas_390.py` and `tests/test_sheet_sql_390b.py`. | LATER |
| Path-escape checks (`_safe_child` / `_escape`) | `src/voice_agent/mcp_servers/_paths.py`, `code.py`, `outbox.py`, `upload_server.py` | Medium security risk; keep per-surface jails explicit, unify only with security tests (`tests/mcp_servers/`, `test_outbox_418.py`, `test_upload_ui_441.py`). | LATER |
| `SpendLedger` (CSV spend cap tracking) | `scripts/spend_ledger.py` (CI gate) vs `src/voice_agent/rag/vision_ocr.py::SpendLedger` (vision OCR) | Medium risk (different CSV schemas and ledger files). Guarded by `tests/test_ci_gate*` and `tests/test_vision_ocr*`. | LATER |

---

## 5. Repository Layout Inventory

| Tree | Purpose & key components |
|---|---|
| `src/voice_agent/` | Root venv package: `rag/` (standalone `ingest.py`, `dbindex.py`, `docindex.py`, `readers.py`, `convert.py`, `sheet_sql.py`, `xlsx_formulas.py`, `pdf_diagram*.py`, `ocr.py`, `vision_ocr.py`, `zipguard.py`, `zipingest.py`, `file_cards.py`, `fts5*.py`), `ui/` (new LAN `upload_server.py` + `static/index.html`), `mcp_servers/` (`docs.py`, `web_info.py`, `gemini_grounding.py`, `tavily_search.py`, `home.py`, `music.py`, `code.py`, `delegate.py`, `pages.py`, `speech.py`), `agent/`, `sandbox/`, `telemetry/`. |
| `pipeline/src/voice_pipeline/` | Separate `uv` project/venv (`pipecat-ai`): `agent_server.py`, `doc_reader.py`, `doc_loop.py`, `doc_analyze_v2.py`, `doc_conflict.py`, `doc_bridge.py`, `intent_parser.py`, `hard_mode.py`, `outbox.py`, `outbox_ui.py`, `provider_failover.py`, `ask_documents.py`, `doc_answer.py`, `doc_route.py`, `spoken_form.py`, `spoken_filter.py`, `router.py`, `fast_path.py`, `hedge.py`, `call_policy.py`, `agent_tools.py`, `benchmark*.py`. |
| `scripts/` | Active ops/eval runners: `ci_gate.py`, `qwen_rubric_judge.py`, `ask_docs.py`, `ocr_status.py`, `spend_ledger.py`, `tally_runs.py`, `stack/` (`up.sh`, `down.sh`, `status.sh`, `pi_*.sh`), `text/`, plus retired experiment scripts under `scripts/experiments/` and legacy ME4/MMLongDoc scripts queued for `LATER`. |
| `eval/` | Eval fixtures: `golden/` (dev + paired regression gate), `me4zip_probe/` + `me4zip_hard/` (dev/tuning), `me4zip_sealed/`, `me4zip_sealed_hard/`, `me4zip_sealed_all/`, `me4zip_edge/`, `vague_blind/` (burned regression sets), `me3_general/`, `generic_hard/`, `upd_brief/`, `mmlongdoc/`, `routing/`, `multifile*`, `sufficiency/`, and **`final_holdout/` (sealed — never opened; aggregates only after freeze)**. |
| `examples/` | Small synthetic 2-file sample corpus (`examples/sample-corpus/`) for offline `make demo`. |
| `docs/` | Active references (`TOMBSTONES.md`, `FREEZE-DRAFT-2026-12-05.md`, `EVAL-PROTOCOL-2026-12-04.md`, `CI-GATE.md`, `INGEST.md`, `QUICKSTART.md`, `CLEANUP-PLAN-2026-12-05.md`, `ARCHITECTURE.md`, `INDEX.md`, `HANDOFF.md`), `docs/tickets/` (implementation tickets), `docs/research/` (research reports), `docs/archive/` (archived superseded docs). |

---

## 6. Post-Freeze Execution Sequence (`LATER` items)

1. Merge active feature branches into `v2/main` and run the golden paired gate + final holdout (`docs/FREEZE-DRAFT-2026-12-05.md` checklist).
2. Flip shipped flag defaults (`DOC_LANE=wholedoc` and the owner-approved answering flags) in one commit guarded by `make freeze-check` and `make eval-regression`.
3. Remove Tombstone 1/10 dead branches (`DOC_INTENT_COUNTS`, `DOC_TRUNC_GUARD`, `DOC_ANALYZE` remnants) and centralize `_env_flag` + `xlsx_formulas.enabled()`.
4. Retire legacy ablation scripts (`me4_*_eval.py`, `bench_mmlongdoc*.py`) alongside their obsolete tests into `scripts/experiments/` if no longer needed.
