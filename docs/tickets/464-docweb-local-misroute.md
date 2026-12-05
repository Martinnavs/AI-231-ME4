# Ticket 464: `DOC_DOCWEB` misroutes pure-local questions to the web

## Problem (verified 2026-12-05)

With `DOC_DOCWEB=1`, questions that are answerable entirely from the files are answered as
*"Your files do not cover that. On the web, …"* — the local half is lost and the row is
answered from the web. Observed: `hrd-012` ("Which category had the highest revenue over the
last 30 days at 7-Eleven according to its Categories sheet, and how much?") and `sh-006`
("…Using what we have on file, what should I do in my first week, day by day?").

The web half itself now works (provenance-separated, real search results), and with the
registered-insight corpus `sh-004` is the first correct **local+web** composition. The
defect is only the *routing*: a local-answerable question must never be demoted to web-only.

## Fix

Guard the web half on the **intent**, not on the presence of a web callable (this is AC 4 of
ticket 407b, apparently not fully effective):

- compute `needs_web` from the intent parser AND require that the local half is genuinely a
  **miss** before the web-only fallback fires;
- if the local half produced an accepted answer, keep it (optionally attach the web half) and
  never replace it with "Your files do not cover that";
- if `needs_web` is False, do not call web at all (even when a callable is present).

Tighten `needs_web` itself if it is firing on questions that name a sheet/table explicitly
(those are local by construction).

## Files
- `pipeline/src/voice_pipeline/doc_reader.py` (the web-half gate / web-only fallback)
- `pipeline/src/voice_pipeline/intent_parser.py` (if `needs_web` is too broad)
- `tests/test_docweb_464.py` (new) — note: the docweb tests require the **pipeline venv**
- `docs/tickets/464-docweb-local-misroute.md` (this file: Execution Log)

## Acceptance Criteria
1. With the flag ON, a question whose local half is accepted is answered from the files
   (no "Your files do not cover that"); `hrd-012` re-run keeps its local answer.
2. A question with `needs_web` False never triggers a web call (asserted with a spy
   callable).
3. A genuinely web-dependent row (`sh-002`, `hrd-002..005`) still runs the web half.
4. Flag off / normal turn: byte-identical.
5. Ruff-clean by construction; the implementer runs NO python/pytest/ruff (orchestrator does;
   Pipeline venv is required for the docweb tests).

## Non-Goals
No change to the web provider/seam; no change to the local verification guard.

## Execution Log
(pending)
