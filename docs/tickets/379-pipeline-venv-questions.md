# Ticket 379 — ci_gate questions stage runs in the pipeline venv; report survives a crash

## Problem (observed)

`python scripts/ci_gate.py --stage all --answerer qwen --tier core --pi-limits off
--expect-369 --expect-359c --out $PWD/out/gate-all-v2b` (root venv
`AI-231-ME4-w250/.venv`) ran parse+ocr for ~4 minutes, then crashed in
`run_questions_stage -> _make_default_ask_fn -> from voice_pipeline.ask_documents
import ask_documents` with `ImportError: cannot import name 'MCPError' from
'mcp.shared.exceptions'` (pipecat 1.13.0 needs `MCPError`; the root venv's `mcp`
package only has `McpError`). And **no report.json/report.md was written**,
although ticket 378 intended an always-write report: the old stage guard only
caught `GateError`/`SchemaError`, not an unexpected `ImportError`.

Two venvs are required:

| venv | has | lacks |
|---|---|---|
| root (`AI-231-ME4-v2/.venv` → w250/.venv) | pypdfium2, rapidocr, openpyxl, pptx, xlrd (parse/ocr) | working `voice_pipeline.ask_documents` |
| pipeline (`AI-231-ME4-v2/pipeline/.venv`) | pipecat/mcp stack, working `voice_pipeline` | pypdfium2/rapidocr/openpyxl/pptx/xlrd |

## Fix

### 1. Questions stage in a subprocess under the pipeline venv python

- `locate_pipeline_python()`: `$CI_GATE_PIPELINE_PYTHON` → else
  `<repo>/pipeline/.venv/bin/python` → else `GateError` (fail fast at input
  validation, **before any stage runs**).
- Parent (root venv) keeps parse/ocr + the final report. It writes
  `<out>/questions_child_spec.json` (marker, db/corpus/golden paths,
  answerer/model/base-url, flags dict, tier, lane, max-usd, ledger path,
  expect-369/359c, baseline, limit) and spawns
  `<pipeline-python> scripts/ci_gate.py --child-questions <spec.json>`
  (`run_questions_child_process`). Child env: `PYTHONPATH` = `src` +
  `pipeline/src` (+ existing) plus the build flags; `cwd=REPO_ROOT`.
- Child entry (`run_questions_child`): runs the **existing**
  `run_questions_stage` code path — answerer/model/flags/tier/max-usd/ledger
  included — so the **Gemini spend cap/ledger logic works identically in the
  child** (SpendLedger is constructed, `ledger.fits()` pre-call refusal,
  `CapRefusedError`, per-call `ledger.record`, and the stop-at-cap loop all live
  in `run_questions_stage`, which only the child executes). The parent never
  touches the ledger → no double counting. The child writes
  `<out>/questions_child_result.json` (`{"ok": true, "result": <stage dict>}` on
  success; `{"ok": false, "error", "traceback"}` + exit 3 on any exception) and
  the parent merges `result` into `stages.questions`, adding
  `child = {python, rc, wall_s}`. Any child failure raises `GateError`
  ("questions child failed (exit N, python=…): <reason + traceback tail>") so it
  lands in the report's `error` field.
- `main` gains test-only env switches:
  - `CI_GATE_QUESTIONS_INPROC=1` — run the questions stage in-process (lets tests
    monkeypatch `run_questions_stage`); production runs always spawn the child.
  - `CI_GATE_FAKE_ASK=1` — in `run_questions_stage`, build a deterministic offline
    `ask_fn` (gold answer for answerable rows, clean refusal for unanswerable
    rows; no network, no spend guard) so the real pipeline python can be spawned
    in tests without a relay.
- New CLI flags: `--limit N` (answer only the first N active rows, applied after
  tier/web/369/359c filtering — `run_questions_stage(limit=...)`, recorded in the
  stage result and report), `--reuse-corpus` (reuse `<out>/corpus.db` instead of
  rebuilding; fails fast at input validation if the DB is missing).

### 2. Report always written on crash

`main` now catches `Exception` (not just `GateError`/`SchemaError`) in both the
pre-validation block and the stage block; the stage crash is recorded as
`error = "stage crashed: <ExcType>: <msg>"` and execution falls through so
`report.json`/`report.md` are written with the stages completed so far,
`error` set, `passed=false`, exit code 1. Child-side failures are additionally
guaranteed by the child's own `ok:false` result JSON + nonzero exit.

### 3. Pre-flight import check

For `--stage questions|all`, input validation now (after questions.jsonl loads,
before the long parse stage) runs `preflight_pipeline_import()`: a ≤5 s
subprocess `<pipeline-python> -c "import voice_pipeline.ask_documents …"` with
`PYTHONPATH=src:pipeline/src`. Failure prints the reason immediately
(`preflight: import voice_pipeline.ask_documents failed (exit 1): ImportError:
cannot import name MCPError …`), sets the top-level `error`, and no stage runs.
Measured import time on this box: ~3.5 s (stable), inside the 5 s budget.

## Tests (tests/test_ci_gate_371.py, 10 new)

- `test_questions_child_handoff_with_fake_child` — unit: fake child executable
  (via `CI_GATE_PIPELINE_PYTHON`) proves the argv shape
  (`…ci_gate.py --child-questions <spec.json>`), the spec JSON contents
  (paths/answerer/tier/limit/flags/max_usd/baseline), and the parent merge into
  report.json (`child.python/rc`, `pipeline_python`, `limit`).
- `test_preflight_pipeline_import_reports_failure_reason` — ok / ImportError
  reason (MCPError) / timeout.
- `test_locate_pipeline_python_env_and_fail_fast` — env override, env-missing
  file, repo default missing → `GateError` with a clear message.
- `test_main_unexpected_import_error_still_writes_report` — **repro of the
  observed crash**: parse stage raises a bare `ImportError(MCPError)` → rc 1,
  report.json/report.md written, `error` carries the type+message, `stages=={}`.
- `test_main_unexpected_error_in_later_stage_preserves_earlier` — `RuntimeError`
  in ocr → parse result preserved, error recorded, questions never ran.
- `test_main_questions_child_failure_writes_report_with_error` — child exits 3
  with `ok:false` result → report `error` contains "questions child failed" +
  the child's ImportError reason; report.md rendered.
- `test_main_preflight_failure_fails_fast_before_stages` — bad pipeline python →
  reason printed, **no** stage runs (parse/ocr sentinels), report written with
  `pipeline_preflight.ok=false`.
- `test_main_pipeline_python_missing_fails_fast_before_stages` —
  `CI_GATE_PIPELINE_PYTHON` → missing file → rc 1, no stages, report written.
- `test_main_reuse_corpus_missing_db_fails_fast` — `--reuse-corpus` without
  corpus.db fails before even the preflight; report written.
- `test_run_questions_stage_limit_caps_active_rows` — `limit=2` answers exactly
  the first two active core rows; `limit<0` raises `ValueError`.
- `test_integration_spawn_pipeline_python_fake_ask` — **real venv boundary**:
  locates the actual `pipeline/.venv` python (skips if absent), runs real
  preflight against it, really spawns it as the child with
  `CI_GATE_FAKE_ASK=1` + `--reuse-corpus`, asserts 3/3 rows answered,
  accuracy/right-file 1.0, `child.python` == the pipeline python, and the
  child's spec/result artifacts on disk.

Two pre-existing tests that drive `main` with a monkeypatched
`run_questions_stage` (`test_gemini_fake_transport_cap_ledger_and_looks_md`,
`test_main_later_stage_failure_still_writes_report`) now set
`CI_GATE_QUESTIONS_INPROC=1`; their contracts are unchanged.

## Verification (2026-12-03, on this box)

- **Offline tests**: `pytest tests/test_ci_gate_371.py tests/test_golden_fixtures_372.py -q`
  → **41 passed** (30 pre-existing + 11 new; no network/keys/paid calls — the
  pipeline-venv integration test uses `CI_GATE_FAKE_ASK`).
- **Ruff**: `ruff check` + `ruff format --check` on both touched files → clean.
- **E2E smoke (3 rows, real relay, reused corpus)**:
  ```
  python scripts/ci_gate.py --stage questions --answerer qwen --tier core \
    --out $PWD/out/gate-all-v2b --reuse-corpus --limit 3 --pi-limits off
  ```
  (root venv python, as in the bug report) → **PASS (exit=0)**, report.json +
  report.md written. Preflight ok (~3.5 s import). Child:
  `pipeline/.venv/bin/python`, rc=0, wall_s=28.4. Rows gld-001/002/003
  (`multi_file_existing`, judge scoring) answered in 11.3/11.1/2.3 s.
- **Result interpretation**: all 3 rows came back `status="none"` (honest
  model refusal, real model call made). A direct probe confirms why: the
  wholedoc lane's context is one file (`DbIndex.doc_context`, n_files=1) — for
  gld-001 only the GDP file is retrieved, and the population fact lives in a
  second file, so the reader (ticket 349 design: "a missing fact is still an
  honest miss: status none") refuses. The arm-A multi-file reader is a
  pipeline-agent feature behind `DOC_MULTIFILE=1` with a caller-built
  `multifile_context`; the gate's wholedoc lane intentionally does not wire it.
  So abstain-on-multi_file under default-off flags is expected pre-existing
  pipeline behaviour — the gate correctly measured and reported it. (A second
  3-row run with `--flags DOC_MULTIFILE=1` on the same corpus reproduced the
  same honest abstain and confirmed the flags dict reaches the child env via
  the spec.)
