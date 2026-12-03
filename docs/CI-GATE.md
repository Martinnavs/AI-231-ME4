# CI Gate Runner (`scripts/ci_gate.py`)

End-to-end promotion and CI gate over `eval/golden/` for local document parsing (`parse`), local OCR (`ocr`), and golden document-QA evaluation (`questions`), with selectable `--answerer qwen|gemini`.

## Usage

```bash
# Free local CI run (Qwen relay, all stages, core tier)
.venv/bin/python scripts/ci_gate.py \
  --stage all \
  --answerer qwen \
  --tier core \
  --lane wholedoc \
  --golden eval/golden \
  --corpus-src /tmp/standin/corpus \
  --out out/ci/run-001

# Paired comparison against a previous baseline run
.venv/bin/python scripts/ci_gate.py \
  --stage questions \
  --answerer qwen \
  --baseline out/ci/run-001 \
  --out out/ci/run-002

# Spend-capped Gemini promotion run (requires --max-usd and explicit approval)
.venv/bin/python scripts/ci_gate.py \
  --stage all \
  --answerer gemini \
  --max-usd 1.10 \
  --tier core \
  --flags DOC_MULTIFILE=1,DOC_CARDS_V2=1 \
  --baseline out/ci/run-prev \
  --out out/ci/promo-001
```

## CLI Flags

| Flag | Values / Default | Description |
|---|---|---|
| `--stage` | `parse\|ocr\|questions\|all` (`all`) | Gate stage(s) to execute |
| `--answerer` | `qwen\|gemini` (`qwen`) | Answering model (`qwen` = free local relay; `gemini` = spend-capped) |
| `--max-usd` | float (`None`) | **Required** with `--answerer gemini`; hard cap (`ledger + run`) |
| `--tier` | `core\|extended\|all` (`core`) | Golden question tier |
| `--flags` | `KEY=VAL,...` (`""`) | Build/feature flags applied to env and recorded in report |
| `--lane` | `wholedoc\|legacy` (`wholedoc`) | Document lane mode |
| `--golden` | path (`eval/golden`) | Golden fixture directory (`questions.jsonl`, `parse_expectations.json`, `ocr_ground_truth/`, `corpus_extra/`, `MANIFEST.json`, `LOOKS.md`) |
| `--corpus-src` | path (`/tmp/standin/corpus`) | Stand-in corpus directory |
| `--out` | path (`out/ci/<run-id>`) | Output directory for `corpus/`, `corpus.db`, `report.json`, `report.md` |
| `--baseline` | path (`None`) | Previous run directory or `report.json` for regression gating |
| `--pi-limits` | `on\|off` (`on`) | Constrain ingest/OCR to ~4 CPU cores and ~2.5 GB RAM |
| `--ledger` | path (`out/spend_ledger.csv`) | Append-only Gemini spend ledger |
| `--expect-369` | flag (`False`) | Include `needs_369` files/rows in the active pass denominator |
| `--expect-359c` | flag (`False`) | Include `needs_359c` chart assertions/rows in the active pass denominator |

## Stages and Pass Rules

1. **Manifest Seal Check:** When `MANIFEST.json` exists in `--golden`, SHA-256 sums for `questions.jsonl`, `parse_expectations.json`, `corpus_extra/*`, and `ocr_ground_truth/*` are verified upfront; any mismatch aborts before running.
2. **Corpus Build:** Copies (never symlinks) `--corpus-src` and `<golden>/corpus_extra/` (mounted as `extra/`) into `<out>/corpus`.
3. **Pi-like Limits (`--pi-limits on`):**
   - Uses `systemd-run --user --scope -p MemoryMax=2500M -p CPUQuota=400%` when available.
   - Falls back to `taskset -c 0-3` plus `RLIMIT_AS` (2560 MiB) when `systemd-run` user scopes are unavailable.
   - Records wall-clock seconds, peak RSS (MB), and which mechanism ran in `report.json` and `report.md`.
4. **Stage `parse`:**
   - Ingests `<out>/corpus` into `<out>/corpus.db` with OCR enabled (explicit `--ocr`; since ticket 359a OCR is also the shipped ingest default, opt-out `--no-ocr` / `VOICE_AGENT_RAG_OCR=0`).
   - Verifies per-file `status`, `min_chunks`, and `must_contain` against `parse_expectations.json` (plus `ignored_junk` absence and expected `unreadable` handling).
   - Verifies warm re-ingest determinism and interrupted-OCR resumability. The warm check compares per-file chunk content (id, text, chunk_sha256, page, converter, ocr_confidence) in within-file order plus the files table and file_cards; the absolute `ord` value is a renumbered position index (a cold build appends a file's OCR chunks after all text chunks, a warm rebuild keeps them in the file's block) and is intentionally not compared (ticket 374).
   - Files tagged `needs_369` or `needs_359c` are reported separately unless `--expect-369` / `--expect-359c` is set.
5. **Stage `ocr`:**
   - RapidOCR is mandatory; Tesseract is conditional (`SKIPPED (binary absent)` when missing).
   - Computes strict `CER`, `CER-F` (typographic-folded), `CER-UF` (order-free, for two-column/table scans), `number_recall`, and `must_contain` against `ocr_ground_truth/` and per-file `max_cer` / `min_number_recall` ceilings.
   - Lists any scanned images/pages that produced no text.
6. **Stage `questions`:**
   - Filters to the chosen `--tier`; skips web/deep-research rows with a note and separates `needs_369`/`needs_359c` pending rows.
   - **DOC_MULTIFILE (ticket 380, gated by the ticket 368 intent parser):** when `--flags DOC_MULTIFILE=1` is set and `--lane wholedoc`, the lane builds the SAME multi-file context the bench measures (`scripts/bench_baselines.py::wholedoc_context_fn`, imported — not duplicated): for a question the rules-only intent parser (`voice_pipeline.intent_parser.use_multifile` — comparison / multi-hop / multi-file / two-entity-computed kinds) routes to the multi-file path, the context is the overall top file plus the best windowed file of each segment (`DbIndex.doc_window_context` under `MULTIFILE_PER_FILE_CHARS`, merged by `merge_multifile_passages` under `MULTIFILE_TOTAL_CHARS`/`MULTIFILE_MAX_FILES`) and the reader runs in `multifile` mode (multi-file prompt, per-file quote verification) — the SAME decision gates the context and the reader mode. Everything the parser routes single-file (single_fact / aggregate / chitchat / one-fact computed) takes exactly the single-pass path, so for those questions flag on == flag off. Default off: byte-identical to the pre-380 single-file path; the stage result records `doc_multifile`.
   - For `--answerer gemini`: refuses before any call if `--max-usd` is omitted; sets `PROVIDER_FAILOVER=off` (unless overridden in `--flags`); prints the cost estimate and cap before the first call; enforces `scripts/spend_ledger.py` before every call and stops cleanly at the cap.
   - Scores answers per golden `scoring` rules (including Indian/Western comma normalization, scale-aware units, numeric tolerances, list matching, decoy refusal, and optional Qwen judge fallback).
   - Reports per-stratum and overall accuracy **with right-file rate beside accuracy**, `WAR_clean`, decoys refused, spoken-form hygiene violations, p50/p95 latency, tokens, and USD spend.
   - **Baseline gate:** With `--baseline`, fails if any baseline-right row turns wrong/abstained/error, if any previously refused decoy is answered, or if total right drops. Without `--baseline`, reports numbers and exits `0` with a `"no baseline"` note (unless stopped at cap or failed execution).

## Outputs

- `<out>/report.json` — machine-readable report for all enabled stages, metrics, Pi-limit mechanism, spend, and per-row outcomes.
- `<out>/report.md` — human-readable summary with per-stratum table (accuracy beside right-file rate), safety sub-gate, and baseline comparison.
- `<golden>/LOOKS.md` — appended automatically on `--answerer gemini` runs with date, SHA, flags, aggregate metrics, spend, and PASS/FAIL.

## Right-file rate: format twins (ticket 383)

The stand-in corpus holds the same document in several formats (`under5_mortality.csv` / `.xlsx` / `raw/*.json`;
`wiki/.../X.html` / `X.docx` / `X.txt`) and a golden row lists one of them. A cited file that has the same stem as a gold
file (case-folded basename without its last extension) counts as the right file; the report shows the exact-path rate
beside it (`right_file_rate_exact`, per row `file_matches_gold_exact`). On the merged golden core this moved the baseline
right-file rate from 60.3% to about 77.6% (35 -> 45 of 58); the 12 rows citing no file are the real misses.
