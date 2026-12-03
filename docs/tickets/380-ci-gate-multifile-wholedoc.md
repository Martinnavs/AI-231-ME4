# Ticket 380 — ci_gate questions stage exercises the shipped multi-file reader (DOC_MULTIFILE)

## Problem (measured, not observed)

With `DOC_MULTIFILE=1` the gate's wholedoc lane
(`scripts/ci_gate.py` `_make_default_ask_fn` →
`voice_pipeline.doc_reader.read_documents`) never built the arm-A
`multifile_context`: its `context_fn` was always `DbIndex.doc_context`
(one top file) and `read_documents` was always called with the default
`multifile=False`. So on the existing core corpus the multi-file strata
measured the single-file reader: `multi_file_existing` 14/14 abstain,
`multi_file_new` 3/4 abstain (see `.scratch/t/379.report.md`, "Why all 3
rows abstained").

Ticket 367's arm A (flag `DOC_MULTIFILE`; the `DbIndex` multi-file windows
`MULTIFILE_PER_FILE_CHARS=12k` / `MULTIFILE_TOTAL_CHARS=50k` /
`MULTIFILE_MAX_FILES=4`; the comparison direction in code; `days_between`)
is measured by `scripts/bench_baselines.py`'s wholedoc lane, whose
`base_context` closure builds the context. The gate had to call the SAME
code path as shipping/bench — not a duplicated copy.

## Fix

The arm-A assembly was a closure inside `bench_baselines.run_lane`
(base_context) and inside `agent_server` (MCP-based `_doc_ctx`); there was
no importable function. Extraction, not duplication:

1. **`scripts/bench_baselines.py` — new module-level
   `wholedoc_context_fn(index, *, query_max_chars=2000, multifile=False)`**
   holding the bench's wholedoc wiring verbatim:
   - flag off, or a one-thing question (`doc_reader.multifile_segments`
     returns []): `passages_with_meta(DbIndex.doc_context(q[:cap]))` —
     byte-identical to the pre-349 wiring;
   - flag on, two-or-more-thing question: `doc_window_context` per overall
     question and per segment under `MULTIFILE_PER_FILE_CHARS`, merged by
     `merge_multifile_passages` under `MULTIFILE_TOTAL_CHARS` /
     `MULTIFILE_MAX_FILES` (the same merge the production wiring does per
     MCP call).
   `run_lane`'s `base_context` now delegates to it — the bench measures the
   same function it always did (behaviour unchanged).

2. **`scripts/ci_gate.py`:**
   - `_flag_on(flags, name)`: a `--flags KEY=VAL` entry, ON only for
     `1/true/on/yes` (case-insensitive) — the same on/off semantics as
     `voice_pipeline.doc_reader._env_flag`, read from the run's flag map.
   - `_make_default_ask_fn(..., multifile=False)`: for `lane="wholedoc"`
     with `multifile=True` the `context_fn` is
     `load_baselines_mod().wholedoc_context_fn(index, query_max_chars=2000,
     multifile=True)` — the bench's function, imported (ci_gate already
     loads bench_baselines for the judge). The default-off path keeps the
     literal pre-380 closure (`doc_context`/`file_context` under `q[:2000]`)
     and never imports the bench module.
   - `ask_fn` passes `multifile=mf` to `read_documents` with
     `mf = multifile and bool(multifile_segments(question))` — the same
     per-question rule the bench's `base_ask` uses, so the reader's
     multi-file prompt + per-file verification matches the context.
     Default off: `multifile=False`, i.e. byte-identical to the pre-349
     call.
   - `run_questions_stage` computes `multifile = _flag_on(flags,
     "DOC_MULTIFILE")` and records `doc_multifile` in the stage result.
     (The flag already reached the pipeline-venv child via spec + env,
     ticket 379.)

## Tests — tests/test_ci_gate_380.py (7 new) + 1 stub update

The real `voice_pipeline` imports only in the pipeline venv (ticket 379),
so the reader-level tests skip with a reason in the root venv
(`pytest.importorskip(..., exc_type=ImportError)` — pytest 9 defaults to
`ModuleNotFoundError`). All offline: fake model relay (recorded payloads,
canned JSON replies), tiny two-file fixture corpus built with the real
ingest, real `DbIndex` + real `read_documents` in the pipeline venv.

- `_flag_on` semantics (ON only for 1/true/on/yes; off otherwise) — runs in
  both venvs.
- `wholedoc_context_fn` flag off: a two-thing question still gets exactly
  `passages_with_meta(doc_context(q[:2000]))` (one file), and
  `doc_multifile_enabled()` stays env-driven.
- `wholedoc_context_fn` flag on: both files in the merged context, file
  cap + total char cap respected; one-thing question unchanged.
- `_make_default_ask_fn` flag off: the model sees ONE `### FILE:` header and
  the single-file reader prompt (`READER_SYSTEM`), even for a two-thing
  question.
- `_make_default_ask_fn` flag on: the model sees BOTH files' headers and
  the multi-file prompt (`READER_SYSTEM_MULTIFILE`); the per-file
  verification accepts two quotes from two files; one model call.
- Flag on, one-thing question: single-file prompt/context, unchanged.
- Integration: `run_questions_stage` with the DEFAULT ask_fn and
  `flags={"DOC_MULTIFILE": "1"}` answers a two-file row from both files
  (`verdict right`) and records `doc_multifile: true`; the same stage with
  `flags={}` records `doc_multifile: false` and the two-file row abstains.
- Updated: `tests/test_ci_gate_371.py`'s stubbed `voice_pipeline.doc_reader`
  now also exposes `multifile_segments` (the real module's surface; the
  371 gemini test runs DOC_MULTIFILE off, so the stub is never called).

## Constraints honored

No `uv`; explicit `git add` paths only; committed on v2/main, not pushed;
tests offline (fake model + tiny corpus; the E2E is the sanctioned free
Qwen-relay exception, `$0.0000`); the baseline directory
`out/gate-core-v2/` is read-only for the paired comparison.
