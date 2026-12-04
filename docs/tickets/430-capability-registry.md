# Ticket 430: capability registry (manifests, preconditions, multi-capability routing, generated tool menu)

POST-FREEZE. Start only after the v2 freeze, ticket 419, 420 and neon's 416 primitives (branch `exp/p416`) are merged: it re-homes code they are editing (`doc_analyze_v2.py`, `doc_conflict.py`, `doc_loop.py`). Owner decision 2026-12-05: repackage agent capabilities so the agent can identify them and behave more deterministically.

## Problem
`doc_analyze_v2.route()` is a first-match regex chain that returns ONE class, so questions needing several analyses (sh-005, sh-006) cannot be answered; capabilities are not declared anywhere (what each needs, what it returns, what it must never do), so the agent cannot say what it can do on a corpus, routing mistakes are invisible, and the loop's tool menu is hand-written separately from the router's cues. `doc_analyze_v2.py` is 5,000+ lines.

## Design (three steps, each its own PR-sized change, each measured before the next)
Step 1 - registry, NO behaviour change.
- `pipeline/src/voice_pipeline/capabilities/` (new package): `manifest.py` (`Capability` dataclass: `name`, `summary` (one line the model may see), `when_to_use` (2-3 example questions), `cues` (compiled patterns, moved from the existing regexes), `needs` (schema preconditions as role predicates over the side tables: e.g. `date+quantity+cost columns`, `two tables sharing a key`, `prerequisite table`; evaluated by `applicable(corpus) -> Applicability(ok, why)`), `run(question, ctx) -> list[Fact]` (the existing primitive, wrapped), `output`: the Fact kinds it may emit, `abstain_when` (documented conditions), `fixtures` (two unrelated domains)), `registry.py` (`REGISTRY`, `register`, `applicable_for(corpus)`).
- Wrap the EXISTING primitives (rollup, compare/join, graph, conflict, and 416's expiry/anomaly/all-entity conflict) without moving their code; `doc_analyze_v2.analyze` keeps calling them exactly as before. Acceptance: the existing suites and the 414b property test pass untouched, and the gate outputs on probe, sealed, ME3, hard are BYTE-IDENTICAL to the pre-change run (same corpus copy, same flags).
Step 2 - router over the registry.
- `route_all(question, grounding, corpus) -> list[RouteChoice(name, score, cues_hit)]` picks every applicable capability whose cue score passes a threshold (ordered), with a routing trace `{chosen, rejected: [(name, reason)]}` stored in the result; `analyze` runs the chosen capabilities and merges their fact packs through the existing `render` (ranking by business impact stays in `render`). `route()` stays as a thin compatibility wrapper (first choice).
- Measure routing on a labelled set: >= 12 questions per capability (cue and non-cue), written by a Sonnet subagent blind to the cue regexes (the eval protocol's rules apply: dev set, not a holdout), plus paired runs on probe/sealed/ME3 (no right->wrong, V2 never fires on ME3) and the hard rows judged by `scripts/qwen_rubric_judge.py`.
Step 3 - generated tool menu.
- The loop prompt's capability/tool description is generated from `Capability.summary` and `when_to_use` for the capabilities applicable to the loaded corpus (`LOOP_SYSTEM` addition behind flag `DOC_CAPABILITY_MENU`, default OFF); the agent can answer "what can you do with these files?" from `applicable_for(corpus)` (spoken as a short list, details to the outbox page).
- Measure against the hand-written prompt on the hard rows on DeepSeek (paired).

## Files (step 1; later steps list their own)
- pipeline/src/voice_pipeline/capabilities/__init__.py, manifest.py, registry.py, wrappers.py (new)
- pipeline/src/voice_pipeline/doc_analyze_v2.py (edit: import cues from the manifests; nothing else in step 1)
- pipeline/tests/test_capabilities_430.py (new: manifest completeness (every capability has cues, needs, fixtures, abstain rules), `applicable` on fixtures from two domains, wrapper equivalence to the old primitive outputs)
- docs/tickets/430-capability-registry.md (Execution Log)

## Acceptance Criteria (step 1)
1. Every existing primitive is registered with a complete manifest; a test fails when a registered capability lacks cues, needs, fixtures or an abstain rule.
2. `applicable_for` returns the right set on three fixture corpora (store inventory, a library-loans sheet set, an HR leave sheet set); a capability whose precondition is absent is reported with a reason.
3. Wrapper equivalence: for >= 20 recorded (question, corpus) pairs the wrapped primitive's facts equal the old direct call (golden JSON in the test).
4. Flag-off behaviour byte-identical; the 433+ V2 tests, the property test and the gate outputs are unchanged.
5. Ruff-clean by construction. Implementers run NO tests; the orchestrator runs the suites and sends FIX REQUESTs.

## Non-Goals
No new analysis logic, no model calls in routing, no change to `render`/`verify`, no loop changes in steps 1-2, no commits by implementers.

## Execution Log
