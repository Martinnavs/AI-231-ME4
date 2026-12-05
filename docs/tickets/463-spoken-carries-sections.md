# Ticket 463: the spoken answer drops the rubric-bearing specifics (1/9 spoken vs 8/9 with sections)

## Problem (verified 2026-12-05)

On the open-ended rows the analysis path computes the right content into the **sections**,
but the **spoken** summary read aloud loses the specifics the rubric scores. The clearest
case, `sh-005` on the sealed hard set (GLM 5.3 flash and DeepSeek agree):

```
sh-005  spoken 1/9   +sections 8/9
```

Same shape on `sh-001` (1/11 spoken, 5/11 sections) and `sh-003` (0/8 spoken, 2/8
sections). The information is present and correct; it is thrown away at the
"compress-to-spoken" step. Because the product is voice-first, the spoken form is the
primary artifact — this is the largest single hard-set loss.

## Fix

Make the spoken summary carry the rubric-bearing specifics, not a thin headline. Directions
to consider (choose and justify):

- **Derive the spoken form from the analysis's verified facts** (the section facts the
  faithfulness check already kept), not from a free re-generation: keep the ranked list /
  the named entities / the key figures, drop only prose padding, and respect the length cap.
- **Rank by rubric relevance**: the multi-part question's asks are the rubric's buckets —
  the spoken form must have at least one grounded fact per ask (which unit is most
  overloaded, how many layers, the figure), the same contract/ask decomposition as 462.
- Keep the grounding guarantee: every spoken number/entity must be in the verified facts.

## Files
- the analysis-path spoken builder (the step that turns sections into the spoken summary)
- `pipeline/src/voice_pipeline/doc_analyze_v2.py` / the render step
- `pipeline/tests/test_spoken_463.py` (new)
- `docs/tickets/463-spoken-carries-sections.md` (this file: Execution Log)

## Acceptance Criteria
1. For a multi-ask question the spoken form contains ≥1 grounded fact per ask (asserted on a
   fixture), not a single headline.
2. Every number/entity in the spoken form is present in the verified analysis facts.
3. Re-run `sh-005` (and `sh-001`, `sh-003`) on the sealed hard set: spoken rubric strictly
   improves vs the current 1/9, 1/11, 0/8, with no regression in the +sections score.
4. Flag off / normal turn: byte-identical.
5. Ruff-clean by construction; the implementer runs NO python/pytest/ruff.

## Non-Goals
No change to the sections' content or the faithfulness check; no new model; no change to the
RECAP.

## Execution Log
(pending)
