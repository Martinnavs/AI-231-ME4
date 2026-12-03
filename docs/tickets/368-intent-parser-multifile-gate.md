# Ticket 368 — rules-only intent parser gating the multi-file path (DOC_MULTIFILE)

## Problem (measured, not observed)

With `DOC_MULTIFILE=1` (ticket 349 arm A / ticket 380 wiring) the golden
gate gained +5 net right (45 vs 40) but flipped two baseline-right rows
right→abstain (`.scratch/t/380.report.md`): **gld-041** (single_fact,
"In the paper on multi-user voice agent benchmarks, what … did Gemini 3.8
Live get?") and **gld-083** (aggregate, "Across the logged days at the
Kestrel buoy, what was the average water temperature?"). Both are
single-thing questions; the arm-A gate
(`multifile_segments(question)` non-empty) over-routed them — a comma
before the single wh-clause gives two "segments", so they took the
multi-file context whose top file differs from the single-pass top file,
and the answer was lost (`file: None` in the mf run). Owner rule: **wins
without hurting anything else** (docs/TICKET-QUEUE-2026-12-03.md row 24).

## Fix

A rules-only intent parser in front of the multi-file path:

1. **`pipeline/src/voice_pipeline/intent_parser.py` (new).**
   `parse_intent(question, file_names)` → `{kind, entities, needs_calc,
   needs_web, reasons}`; kinds `single_fact | multi_file | computed |
   comparison | multi_hop | aggregate | doc_plus_web | chitchat`. No model,
   no network, no latency (pinned: socket-monkeypatch test, <0.2 s for 93
   questions). Reuses, does not duplicate: arm A's split
   (`doc_reader.multifile_segments` + `_SEGMENT_CONNECTORS_RE`), the closed
   arm-A cue list (new public predicate `doc_reader.multifile_cue`), the
   closed comparison-cue list (new public predicate
   `doc_reader.comparison_cue`), `doc_reader.calc_cue`, and
   `compound.compound_cue` (ticket 331).
   `use_multifile(question, file_names)` — the gate — is True only for kind
   in `{multi_file, comparison, multi_hop}` or `computed` with ≥2 entities
   (computed-with-two-entities). A cue alone never routes; each rule pairs
   the cue with the two-thing structure it describes:
   - **comparison**: closed cue + a two-thing join whose alternatives name
     entities (a proper-noun run). "Germany or Brazil" (bare words, one
     table) stays single-file; "Dragan Vujkovic or the Russian UN
     ambassador" goes multi-file.
   - **multi_hop**: an anaphoric back-reference (`that country's`, `her
     school`, `a certain X`) AFTER a clause break — "In that paper about X,
     what's Y?" points at the document, not a second file.
   - **computed (two-fact)**: the user names the two facts ("using its
     total GDP and its population") or a date difference with a stated date
     + a looked-up event (two files).
   - **multi_file**: two thing-segments joined by the arm-A connectors, or
     a temporal difference between two named things — with the
     intro-clause exception ("In the paper on X, what Y?" is one thing)
     and the no-stated-date date-difference exception (gld-067: both dates
     in one report; the single pass carries the same `days_between` calc).

2. **Gated BOTH layers at all three call sites** — the context build and
   the reader mode, by the same decision, so they can never disagree:
   - `pipeline/src/voice_pipeline/agent_server.py` (wholedoc lane):
     `mf = doc_multifile_enabled() and use_multifile(said,
     doc_route.cached_files(self))`; the existing `mf` feeds `_doc_ctx`
     (per-file windows + per-segment contexts) and
     `read_documents(multifile=mf)`.
   - `scripts/bench_baselines.py`: `wholedoc_context_fn` gained a `gate`
     param (per-question decision; `multifile=True` without a gate keeps
     the pre-368 behaviour for legacy callers and tests); the bench passes
     `gate=lambda q: use_multifile(q, file_names)` when the flag is on, and
     `base_ask` passes `multifile=mf_flag and use_multifile(question,
     file_names)`.
   - `scripts/ci_gate.py` (questions stage): `context_fn =
     wholedoc_context_fn(index, query_max_chars=2000, gate=…use_multifile…)`
     and `mf = multifile and use_multifile(question, file_names)`.

   Flag off is byte-identical to pre-368: the default-off path never
   touches the parser (tests pin it, incl. a fake-model proof below).

## Verification

- **Unit tests** `pipeline/tests/test_intent_parser_368.py` (25, pipeline
  venv python, all pass; full pipeline suite green apart from 2
  pre-existing environment failures verified on the pristine tree).
  Includes the required **fake-model context-identity proof**: for gld-041
  and gld-083 the DOC_MULTIFILE-on path (gate on context AND reader mode)
  sends the model byte-identical payloads (system/content/schema/thinking/
  max_output_tokens) and makes byte-identical retrieval calls (one
  `doc_context`, no window, no segment call) as the flag-off path; a
  genuine two-thing question still gets the multi-file prompt + per-segment
  bounded windows.
- **Measurement** (`.scratch/t/368_measure.py` → `.scratch/t/368.measure.md`,
  per set: routing, **false-positive rate**, kind accuracy, confusion
  matrix): golden core single-file rows **FP 0/42** (target 0 met; gld-041
  `single_fact`, gld-083 `aggregate`); multifile_dev 18/18 multi-file
  (kind 18/18); me4_rep40 doc rows FP 0/26. Strictest reading
  (decoy_existing nf=1 counted single-file): 1/45 — gld-018, the textual
  twin of the must-keep gain gld-085; separating them by text alone would
  sacrifice gld-085 (both answer identically across runs — neutral).
- **Gate run** (qwen, core, `DOC_MULTIFILE=1`, corpus reused from
  `out/gate-core-v2`, baseline dir untouched): `out/gate-core-v2-368/`.
  Paired vs `out/gate-core-v2`: **0 right→wrong / 0 right→abstain** (the
  gate's own `baseline_comparison`: `passed: true`, `regressions: []`,
  right 40→44); improvements = the 4 kept gains gld-003/006/007/085;
  gld-041/gld-083 answer right again; acc 0.5660→0.6415; war_clean
  0.0476→0.1111 (< 0.12 cap). The 380 mf run's other 3 newly-right rows
  (gld-051/053/067, single-file-labelled) revert to their baseline
  verdicts — keeping them would be false positives, which the headline
  metric forbids. Overall gate `passed: false` is solely the hygiene
  sub-gate (41 `raw_file_extension` spoken-citation violations; the
  baseline has 33 of the same class — ticket 352's scope, exp/h352).

## Files

- `pipeline/src/voice_pipeline/intent_parser.py` (new)
- `pipeline/src/voice_pipeline/doc_reader.py` (`multifile_cue` /
  `comparison_cue` public wrappers over the closed cue lists)
- `pipeline/src/voice_pipeline/agent_server.py` (gate)
- `scripts/bench_baselines.py` (`wholedoc_context_fn` gate param + bench
  wiring)
- `scripts/ci_gate.py` (questions-stage gate, both layers)
- `pipeline/tests/test_intent_parser_368.py` (new)

Report: `.scratch/t/368.report.md`. Run artifacts: `out/gate-core-v2-368/`.
