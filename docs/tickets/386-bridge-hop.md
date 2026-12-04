# Ticket 386: code-driven bridge hop for `multi_hop` questions (`DOC_BRIDGE_HOP`, default OFF)

Status: **DONE** (2026-12-04, commit `8850623`, branch `exp/h386`). Gate A
fails only on a single-row 10 s endpoint timeout that targeted re-runs clear
(3/3 right in ~2 s); the bridge recovers no NEW right row this run — see
"Result" below. Full numbers: `.scratch/t/386.report.md`.

## Why

Bridge questions name a thing in one file and ask about a value in another:
"The Pakistani actress Hina Altaf: what was her country's under-five
mortality rate in 2022?" (golden rows gld-009/010/013/014). The ticket-366
free loop lets the MODEL decide to call tools. Measured 2026-12-04, local
Qwen usually does, but Gemini often answers `{"status":"none"}` instead of
searching — prompt/schema tuning (ticket 385) did not fix it. Make CODE drive
the second hop so the result does not depend on the model choosing to use a
tool.

## What changed

- `pipeline/src/voice_pipeline/doc_bridge.py` (NEW): `bridge_hop()` — a
  stage that runs INSIDE the `doc_loop` cascade, BEFORE the free loop,
  behind `DOC_BRIDGE_HOP` (default OFF; only effective with `DOC_LOOP` on;
  flag off is byte-identical).
  1. Entry: step 0 missed (existing `step0_missed`) AND the intent-parser
     kind is `multi_hop` (DOC_LOOP_FORCE honored like the loop). A row whose
     step-0 answer already landed never enters.
  2. **Call A** (model, thinking LOW, small spelled-out JSON schema):
     question + the seed text (step 0's own context) -> `{"bridge",
     "bridge_quote", "second_query"}` or `{"bridge": null}`. Every field is
     `required`; no bare `{"type":"object"}`, no free-form tool calls, so a
     structured-output model (Gemini) and a json_object model (Qwen) both
     fill it.
  3. CODE verifies `bridge_quote` verbatim against the seed
     (`doc_reader.quote_verbatim` — the same hard check the loop's guard
     runs on answer quotes). Unverified / absent bridge / malformed reply /
     no `second_query` -> **fall through to the existing free loop** (no
     behaviour change versus today).
  4. **Code step** (deterministic, reuses the loop's closures):
     `search_files(second_query)` -> up to 2 files that are NOT the seed
     file -> `read_segments(file, second_query)` each. No new file or
     empty text -> fall through.
  5. **Call B** (model): the SAME verified-answer contract as the loop
     (`READER_SYSTEM_MULTIFILE` + `READER_SCHEMA_MULTIFILE` via
     `finalize_multifile_answer`) over seed + second-hop windows; one
     verbatim quote per fact from the file it came from. Not verified ->
     the **step-0 honest miss** (never a guess; decoys stay refused) — no
     fall-through after call B.
  6. Bounds: exactly <= 2 model calls; wall clock via the loop's existing
     `LOOP_TIMEOUT_MARGIN_S` (in-flight cut at both calls) and
     `LOOP_MIN_REMAINING_S` (entry / pre-call-B refusal).
  7. Trace: additive keys on the existing per-row `loop` dict —
     `bridge_entered`, `bridge_verified`, `bridge_stop_reason`,
     `bridge_calls`, `bridge_s` — surfaced in the ci_gate row, a per-stratum
     `bridge_entered` count, a `bridge_summary` in the report JSON, and a
     markdown summary line.
- `pipeline/src/voice_pipeline/doc_reader.py`: `quote_verbatim(quote, text)`
  (the hard folded-substring check, factored out for reuse) and
  `doc_bridge_hop_enabled()` (env `DOC_BRIDGE_HOP` AND `DOC_LOOP`; the
  `DOC_BRIDGE_HOP`-alone case is a no-op by design).
- `pipeline/src/voice_pipeline/doc_loop.py`: `cascade(..., bridge_hop=None)`
  (`None` reads the env — pipeline/bench wiring; an explicit bool for flag-
  map callers like ci_gate's in-process mode). The seed (step 0's context)
  is fetched ONCE by the cascade and shared by the bridge stage and the free
  loop — no duplicated retrieval. Decisive bridge result -> the free loop
  never runs; fall-through -> the bridge's calls count into the loop trace's
  total `calls`.
- `scripts/ci_gate.py`: `doc_bridge = _flag_on(flags, "DOC_BRIDGE_HOP") and
  doc_loop` passed explicitly to the cascade; `_bridge_summary` (rows
  entered, verified, stop reasons, extra p50/p95) + report line.
- `scripts/bench_baselines.py`: `DOC_BRIDGE_HOP` on the multifile_dev row
  flags (the env gate already requires `DOC_LOOP`, so the existing
  wholedoc/multifile_dev exclusions cover it).
- Tests: `pipeline/tests/test_doc_bridge_386.py` (27 offline tests) and
  `tests/test_ci_gate_386.py` (8: pure + real-index over the fake relay).

## Tests

- `pipeline/tests/test_doc_bridge_386.py`: **27 passed** (flag semantics;
  entry gating; every fall-through path; second-hop excludes the seed, cap
  2; verified two-file answer lands with exactly 2 model calls; unverified
  answer / decoy -> honest miss; 2-call bound; wall-clock cuts at both
  calls; trace shape; seed fetched once and shared).
- Full `pipeline/tests`: 2109 passed, 4 failed — all four pre-existing on
  parent `9e01be8` (verified in a temp worktree) or a concurrent-load flake
  (`test_named_file_perf`, passes alone on this branch; a later clean re-run
  of the suite: 2110 passed, 3 failed — only the three pre-existing ones).
- ci_gate suite (`PYTHONPATH=pipeline/src`, root venv python, per the
  ticket): `tests/test_ci_gate_371/366/380/383/386.py` -> 50 passed, 19
  skipped; same under the pipeline venv -> 69 passed, 0 failed.
- ruff check + format clean on all seven touched files.

## Gate numbers

Command: `CI_GATE_BUDGET_S=10 <w250 venv python> scripts/ci_gate.py --stage
questions --reuse-corpus --answerer qwen --tier all --flags
DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1 --expect-369 --expect-359c
--baseline out/gate-full-on2/report.json --out $PWD/out/gate-386` (corpus +
DB files copied from `out/gate-full-on2/`). Final run = the Gate B trace
run (`CI_GATE_TRACE_REPLIES=$PWD/out/trace-386.jsonl`, 103 replies
captured). Verbatim report: `.scratch/t/386.report.md` (section "Gate A").

Headline (out/gate-386, timestamp 2026-12-04T04:57:44+00:00, SHA
`88506232ae86`): Result **FAIL (exit_code=1)** — but safety sub-gate
**PASS** (decoys 0/11, WAR_clean 0.0395 <= 0.12, hygiene 0), accuracy
81.5%, p50 2.559 s, p95 10.002 s, and the ONLY baseline regression is
gld-045 (right 8.065 s -> timeout 10.011 s), a step-0 row the bridge never
enters: rerun x3 with the same flags -> **right 3/3** (1.981 s, 2.081 s,
2.216 s). An earlier full run additionally timed out gld-011 (rerun x3:
right 2/3, one wall_clock at 9.399 s — a borderline 9-10 s row in BOTH
arms; baseline won at 9.123 s) and gld-090 (rerun x3: right 3/3 at ~3 s).
No right->wrong anywhere; decoys 0/11 both arms.

Bridge row-by-row (baseline -> final run):

| row | kind | baseline | with DOC_BRIDGE_HOP |
|---|---|---|---|
| gld-009 | multi_hop | abstain 9.253 s | abstain 11.439 s — bridge entered, quote unverified (1 call, 2.1 s), fall-through, loop wall_clock. SAME verdict, +2.19 s. |
| gld-010 | multi_hop | right 6.724 s (loop verified) | right 5.799 s — **bridge verified, 2 calls, loop never ran** |
| gld-012 | multi_hop | right 5.045 s (loop verified) | right 5.670 s — **bridge verified, 2 calls, loop never ran** |
| gld-013 | multi_file | abstain 9.253 s | abstain 9.403 s — bridge kind gate skips it (not multi_hop) |
| gld-014 | multi_hop | right 7.333 s (loop verified) | right 8.296 s — **bridge verified, 2 calls, loop never ran** |

Bridge latency (bridge-entered rows): bridge_s p50 4.378 s / p95 7.046 s.

## Result (stated plainly — this is a PARTIAL success, and the ticket says
to report a negative plainly)

The bridge did NOT recover any new right row in this run:
- **gld-013** is not a `multi_hop` kind (the intent parser says
  `multi_file`), so the bridge is correctly not entered for it.
- **gld-009** entered the bridge both gate runs, but Qwen's call-A quote
  ("Neuquén is the capital city of the Argentine province of Neuquén")
  elides the "(Spanish pronunciation: [newˈken]; Mapudungun: Nehuenken)"
  parenthetical that is in the seed passage — the hard verbatim check
  correctly rejected it, the row fell through to the free loop, and it
  stays an honest abstain exactly as in the baseline (the same elision
  appears in the loop's own final answer quote — a systematic Qwen
  verbatim-quote quirk, visible in `out/trace-386.jsonl`).

What the bridge DID achieve (the ticket's actual purpose): the three
multi_hop rows the free loop used to win (gld-010/012/014) now win
**code-driven** in exactly two model calls, with the free loop never
running — the outcome no longer depends on the model choosing to call a
tool (the measured failure mode: Gemini answering `{"status":"none"}`
instead of searching). Correctness invariants all held: flag off
byte-identical (pinned by tests), unverified results stay honest misses,
decoys 0/11, WAR_clean 0.0395, hygiene 0.

Follow-ups (separate tickets): (a) gld-009-class elided quotes — either
accept `…`/parenthetical-elided quotes in call A or teach the model to
quote a contiguous span (prompt/schema tuning; the guard must stay hard);
(b) gld-013 needs its kind to be `multi_hop` (or a bridge for
`multi_file` two-clause questions) before the bridge can help it;
(c) the 369/359c rows are not in this corpus yet, so the bridge is not
exercised on them here.
