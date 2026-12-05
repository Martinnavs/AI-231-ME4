# CI gate: end-to-end promotion check (spec, 2026-12-03)

Owner direction: a CI/CD-style check that proves a build works end to end (real local document parsing, real local OCR, then the question set), runnable on every candidate build, with a parameter that chooses which model answers the questions: Qwen (free) or Gemini (capped, after permission). It is the canonical gate for promotions (docs/PROMOTION-POLICY-2026-12-03.md). Fixtures and thresholds come from the golden set built by ticket 370 (`eval/golden/`).

## Layers
1. **Build** (cheap pre-checks, not part of this runner's first implementation): imports, unit tests against the documented baseline-failure list, default-off flags really off. Stays as documented pytest checks; ticket 370's design doc lists them.
2. **Parsing and OCR** (stages `parse` and `ocr`): ingest the golden corpus (the 387 stand-in files plus `eval/golden/corpus_extra/` copied in under `extra/`) with the build's real readers and real local OCR (Tesseract, RapidOCR), under Raspberry-Pi-like limits; compare against `eval/golden/parse_expectations.json` and `eval/golden/ocr_ground_truth/`.
3. **Questions** (stage `questions`): answer the golden questions through the real document lane on the freshly built index and score them against the golden answers.

## Runner: `scripts/ci_gate.py`
```
python scripts/ci_gate.py --stage parse|ocr|questions|all
    [--answerer qwen|gemini]        # which model answers the questions; default qwen
    [--max-usd N]                   # REQUIRED with --answerer gemini; hard cap (ledger total + budget)
    [--tier core|extended|all]      # question tier; default core
    [--flags DOC_MULTIFILE=1,DOC_CARDS_V2=1,...]   # build flags for the run (recorded in the report)
    [--lane wholedoc|legacy]        # default wholedoc (v2)
    [--golden eval/golden] [--corpus-src /tmp/standin/corpus] [--out out/ci/<run-id>]
    [--baseline out/ci/<previous-run>]   # paired comparison
    [--pi-limits on|off]            # default on
```
- **Answerer parameter.** `qwen` uses the local relay (free). `gemini` uses the production request builder and the spend ledger, refuses to start without `--max-usd`, prints the estimate (rows x tokens x price) and the cap before the first call, and stops cleanly at the cap. A third value is not accepted. Gemini failover to OpenRouter must be OFF for measurement runs (`PROVIDER_FAILOVER=off`) unless the run is testing the failover.
- **Pi-like limits (simulated).** Ingest and OCR run under about 4 CPU cores and about 2.5 GB memory when `--pi-limits on`: `systemd-run --user --scope -p MemoryMax=2500M -p CPUQuota=400%` where available, else `taskset -c 0-3` plus an address-space ulimit; record wall clock and peak RSS per stage. The report states which mechanism was used.
- **Corpus build.** Copy (not symlink: ingest ignores symlinks) the stand-in corpus and `eval/golden/corpus_extra/` (as `extra/`) into `<out>/corpus`; ingest with OCR on and a time budget; keep the DB in `<out>/corpus.db`.
- **Stage parse.** Per file: status against `parse_expectations.json` (ok, unsupported, unreadable by design), must-contain strings found in the extracted text, minimum chunks; unsupported and edge files must fail cleanly. Extra checks: a warm re-ingest equals a fresh one chunk for chunk; ingest wall-clock and peak-memory ceilings; an interrupted-OCR run leaves a usable, resumable DB (simulate with a short OCR deadline).
- **Stage ocr.** For every scanned or image extra: character error rate against `ocr_ground_truth/` and the per-file ceiling from the expectations; list pages that produced no text.
- **Stage questions.** Rows of the chosen tier (rows tagged `needs_369` are skipped with a note until the readers exist; web and deep-research rows belong to `extended` and need the full agent, which this runner does not start: it skips them with a note). Answer through the lane, score with the golden `scoring` rules (number tolerance, entity match, refusal expected) plus the judge for free-form rows (Qwen judge, `scripts/judge_eval.py` conventions), report per stratum and overall with the right-file rate beside accuracy (`scripts/gate_report.py` conventions), wrong-answer rate, decoys refused, p50 and p95 seconds per row, tokens in, and spend.
- **Gate.** Exit code 0 only if every enabled stage passes its thresholds; the questions stage passes only against a baseline: no row that was right in `--baseline` becomes wrong or abstained, decoys still refused, and the totals do not drop. With no baseline it reports numbers and exits 0 for the questions stage with a "no baseline" note. Reports: `<out>/report.json` and `<out>/report.md`.
- **Sealed use log.** A run with `--answerer gemini` appends a line to `eval/golden/LOOKS.md` (version, date, flags, answerer, spend, aggregate result); a failed promotion's inspected rows are retired per the seal rules.
- **Safety.** Never print keys; the spend ledger is `out/spend_ledger.csv` (ledger total plus budget is the cap); no network except the Gemini call itself; the runner never edits the corpus or the golden files.

## Out of scope for the first implementation
The web and deep-research rows, the agent brain and the voice path, and the real Pi (owner side). The build layer beyond what is already in pytest.
