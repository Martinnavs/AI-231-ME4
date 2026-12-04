# Ticket 420: hard-mode loop scratchpad (one source of truth: checklist + verified findings + abstain gate)

Owner idea 2026-12-05: let the agent write and read a scratchpad DURING the loop so there is one source of truth, preventing hallucinated claims, pre-emptive abstains and dropped asks (hrd-004 ignored the local file, hrd-003 lost products, h6/hrd-013 abstained `unverified_answer`). Builds on ticket 417 (hard mode), 419 (export tool) and the existing loop (`pipeline/src/voice_pipeline/doc_loop.py`: tools, `cascade`, verified-quote guard, `_adopt_sql_result_quote`, SQL dedup). Start only after 419 is merged (same file).

## Design (flag `DOC_HARD_SCRATCHPAD`, default OFF; active only when the turn is in hard mode (417) AND the flag is on; flag off or normal turn = loop prompts, tool list, traces byte-identical)
1. `pipeline/src/voice_pipeline/scratchpad.py` (new, pure, no I/O): `Scratchpad` with
   - `asks: list[Ask(id, text, source: "files"|"web"|"both", status: "open"|"done"|"blocked", reason)]`,
   - `findings: list[Finding(id, ask_id, text, tool, call_no, quote)]`,
   - `attempts: dict[ask_id, int]` (failed or empty tool calls logged per ask),
   - `render(max_chars=6000) -> str` (what the model sees each step; older findings are folded into one line per ask when over the cap, never dropping an ask),
   - `add_finding(ask_id, text, tool, call_no, quote, tool_outputs) -> bool`: ACCEPTS only when `quote` occurs (whitespace/case-normalised) in the recorded output of that tool call; otherwise rejects and returns False (the loop tells the model "finding rejected: quote not found in call N");
   - `auto_finding(tool, call_no, output)`: the loop records the key lines of every `sql` / `export` / `search_files` / `read_segments` result itself as findings of the active ask (so figures are never retyped);
   - `can_abstain() -> bool`: True only when every ask is `done` or `blocked`, and every `blocked` ask has a reason and `attempts >= 1`; `coverage_missing() -> list[Ask]`;
   - `numbers_allowed() -> set[float]` and `names_allowed() -> set[str]` from verified findings (the same extraction helpers the loop's `_numbers_in` uses).
2. `doc_loop.py` (hard mode + flag only): two new loop tools `note` and `plan`:
   - `plan {"asks":[{"text","source"}...]}` (first call; max 8 asks; re-callable to add asks), `note {"ask":<id>,"status":"done"|"blocked"|"open","finding":"<text>","call":<n>,"quote":"<verbatim from that call>","reason":"<for blocked>"}`;
   - the scratchpad render is appended to the user content of every loop step (a block `SCRATCHPAD (single source of truth):`);
   - FINAL ANSWER RULES: (a) a final `answer` whose numbers/names are not in `numbers_allowed()`/`names_allowed()` is NOT accepted (same path as an unverified quote: the loop continues with the missing items named); (b) a `status: "none"` (abstain) is REFUSED while `can_abstain()` is False: the loop answers the model with `coverage_missing()` and continues (bounded by the existing step/budget limits; after the bound it speaks the honest partial answer built from verified findings by code, with the blocked asks named and their reasons, never a guess); (c) when some asks are done and others blocked the answer must say both (prompt line plus a check that every blocked ask's reason appears in the spoken text; if missing the code appends one sentence "I could not find <ask> because <reason>.").
   - prompt lines (only in this mode): "Start with `plan`: one ask per thing the user asked and where it is answered (files / web / both). Work each ask with the tools, record every fact with `note` quoting the tool result. You may answer only from the scratchpad. You may give up on an ask only after trying a tool for it, and say why. Never type a table or long list into the answer: use `export`."
3. The scratchpad is returned in the result trace (`scratchpad`: asks with status, findings count, rejected findings count, `abstain_refused` count) and, when the outbox (418) is on, a short "Work log" section (asks, status, findings with their sources) is appended to the published page of that turn (not spoken).
4. `scripts/ci_gate.py` (additive): `DOC_HARD_SCRATCHPAD` in `--flags` plus env `CI_GATE_HARD_MODE=1` run the loop in hard mode (large budget, scratchpad on) so the gate can measure it; per-row `scratchpad` trace.

## Files
- pipeline/src/voice_pipeline/scratchpad.py (new)
- pipeline/src/voice_pipeline/doc_loop.py (edit: hard-mode tools, rules, prompt, trace)
- pipeline/src/voice_pipeline/outbox.py (edit: optional work-log section only)
- scripts/ci_gate.py (edit: flag plumbing + trace field)
- pipeline/tests/test_scratchpad_420.py (new), pipeline/tests/test_doc_loop_scratchpad_420.py (new)
- docs/tickets/420-hard-scratchpad.md (append Execution Log)

## Acceptance Criteria
1. `Scratchpad`: finding accepted only with a quote present in that call's output (normalised); rejected otherwise with a counter; `render` stays under the cap and never drops an ask; `can_abstain` table test (all done; blocked with reason and attempts; blocked without attempt -> False; open ask -> False); allowed numbers/names come only from accepted findings.
2. Loop with a fake model: (a) abstain attempted while an ask is open -> refused, loop continues, eventually answers from findings; (b) a fabricated figure in the final answer -> not accepted until grounded; (c) two asks, one blocked with reason after an attempt -> the spoken answer names both outcomes; (d) the model never calls `plan` -> the loop plans one ask from the question itself (single ask = the whole question) and proceeds; (e) bounded: a model that never finishes ends at the existing bound with the honest partial answer.
3. Flag off or non-hard turn: `LOOP_TOOL_NAMES`, `LOOP_SYSTEM`, `LOOP_SCHEMA`, step content and traces byte-identical (tests); the existing doc_loop suites untouched and green.
4. `export`/`sql` results are auto-recorded as findings; an answer citing the exported row count passes (419 behaviour kept).
5. Gate plumbing: with the flag + `CI_GATE_HARD_MODE=1` the row result has `scratchpad`; without, keys unchanged.
6. Ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`). You run NO python/pytest/ruff; write code and tests, re-read against 1-5, STOP; the orchestrator runs the suites and sends FIX REQUESTs appended to this ticket.

## Non-Goals
No model-written files, no change to the default (non-hard) loop, no new model or provider, no planning of web queries beyond the ask's `source` label, no commits.

## Execution Log
