# Ticket 462: hard mode — the open-ended rows bypass the RECAP entirely

## Problem (verified 2026-12-05)

On the `sh-*` sealed-hard rows the loop finishes with `stop_reason: analysis_verified` and
**no contracts at all** (`recap.contracts == []`) — the V2 **analysis path** runs *before*
the loop, produces the detailed sections, declares the answer verified, and the RECAP never
engages. So:

- the RECAP cannot help *or* hurt these rows (it is simply skipped), which is why the
  "recap relaxation" fix measured no gain on the sealed hard set; and
- the hard-mode guarantee ("no answer without a met/blocked contract for every ask") does
  **not** hold for the hardest, most multi-part questions — the ones with the most asks to
  drop.

Observed: `sh-001`, `sh-003`, `sh-005` all `analysis_verified`; `sh-005` in particular has
*several* asks (where files disagree, whether they look suspicious, which hurts most) and
none of them is tracked as a contract.

## Fix

When `DOC_HARD_RECAP` is on, ensure a **plan-shaped / multi-part** question is covered by the
RECAP regardless of which path answers it. Options (pick one, justify in the Execution Log):

1. **Contract projection.** After the analysis path produces its sections, project the
   question's asks into contracts (one per ask) and run the RECAP's pre-answer check against
   the analysis output + recorded evidence — reusing `recap.confirm` so a section that does
   not actually cover an ask is caught.
2. **Gate.** On hard mode, route multi-ask questions (an ask count derived from the intent
   parser / the analysis's section headings) through the loop with the RECAP instead of the
   analysis-only shortcut, falling back to analysis only if the loop cannot finish.

Either way: no new ask is silently dropped; a `sh-*`-shaped question ends with contracts in
its trace, not `contracts: []`.

## Files
- `pipeline/src/voice_pipeline/doc_analyze_v2.py` / the analysis path entry (contract projection or gating)
- `pipeline/src/voice_pipeline/doc_loop.py` (accept a projected RECAP)
- `pipeline/src/voice_pipeline/recap.py` (a projection helper if needed)
- `pipeline/tests/test_recap_462.py` (new)
- `docs/tickets/462-recap-and-analysis-path.md` (this file: Execution Log)

## Acceptance Criteria
1. With hard mode on, the `sh-*` rows end with `contracts` covering every ask (≥3 for
   `sh-001`/`sh-005`), not `contracts: []`.
2. A section that fails to cover an ask leaves that contract `open`/`blocked` and the spoken
   form says so — the drop is visible, not silent.
3. No regression on the rows that currently pass via the analysis path (`stop_reason:
   analysis_verified` behaviour preserved when hard mode is off).
4. Flag off / normal turn: byte-identical.
5. Ruff-clean by construction; the implementer runs NO python/pytest/ruff.

## Non-Goals
No change to the analysis content itself; no change to the RECAP confirmation rule (460);
no new model.

## Execution Log
(pending)
