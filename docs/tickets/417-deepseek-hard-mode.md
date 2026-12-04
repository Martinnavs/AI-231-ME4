# Ticket 417: "use DeepSeek" hard-question mode (OpenRouter DeepSeek, no time cap), Gemini stays the default

Owner decision 2026-12-05: a user who says "use DeepSeek" in the prompt signals a HARD question: the turn runs on DeepSeek via OpenRouter with NO time cap (and the web half via OpenRouter web search); without the cue everything stays exactly as today (Gemini default, 15 s budget, failover as today). Read `pipeline/src/voice_pipeline/agent_server.py` (`_ask_docs`, the `DOCS_READER_BUDGET_S` uses, `doc_json_request`), `provider_failover.py` (`openrouter_call`, `OPENROUTER_MODEL`, `read_openrouter_key`, `_record_spend`), `ask_documents.py` (`JsonRequest`, `gemini_json_request`), `doc_reader.py` (`read_documents`, `budget_s`, `web`), `doc_loop.py` (`cascade`, `budget_s`), and `scripts/ci_gate.py::make_openrouter_web` (a working OpenRouter web seam: `<model>:online`, 3000 max_tokens, `reasoning effort low`, source hosts appended, any failure -> None).

## Design
1. `pipeline/src/voice_pipeline/hard_mode.py` (new, pure + small adapters):
   - `detect_hard_mode(said: str) -> tuple[str, bool]`: recognises a spoken cue anywhere in the utterance: `use|using|with|via|ask|try|switch to|go with` + `deep seek|deepseek|deep-seek` (any case; ASR variants), optionally followed by `v4.1|4.1|flash|mode`, plus the bare phrases `deepseek mode` / `hard mode with deepseek`. Returns the question with the cue (and the connecting comma/`and`/`please`) removed and whitespace/punctuation tidied, and True. No cue -> `(said, False)` unchanged byte for byte. A question that merely mentions the word (`what is DeepSeek?`, `who made DeepSeek`) is NOT a cue: it needs the leading verb pattern.
   - `HARD_MODE_MODEL` env (default `deepseek/deepseek-v4.1-flash`), `HARD_MODE_BUDGET_S` env (default `900.0`; "no cap" means a very long wall clock, never the 15 s one; a value <= 0 means 3600), `HARD_MODE_WEB_MAX_CALLS` env (default 6).
   - `make_hard_json_request() -> JsonRequest`: the document lane's JSON request over `provider_failover.openrouter_call(..., model=HARD_MODE_MODEL)` with the same signature/behaviour as the Gemini JSON request (system, content, schema, thinking, max_output_tokens), reasoning effort from `thinking` (medium when None). No failover to Gemini inside hard mode: an OpenRouter failure raises like any request failure and the caller speaks the existing honest miss.
   - `make_hard_web(today: str) -> Callable[[str], Awaitable[str | None]]`: the web half via `<HARD_MODE_MODEL>:online` exactly like `scripts/ci_gate.py::make_openrouter_web` (copy the behaviour; the gate keeps its own), call-capped by `HARD_MODE_WEB_MAX_CALLS` per question.
2. `provider_failover.openrouter_call`: add an optional keyword `model: str | None = None` (None -> `OPENROUTER_MODEL`, byte-identical for every existing caller); spend still recorded through `_record_spend` with a `hard-mode` tag.
3. `agent_server.py::_ask_docs`: at the very top, `said, hard = hard_mode.detect_hard_mode(said)`. When `hard` is True AND `provider_failover.read_openrouter_key()` is available: use `hard_mode.make_hard_json_request()` as the request for the whole turn (step 0, loop, cascade, V2), `hard_mode.make_hard_web(...)` as the web callable, and `HARD_MODE_BUDGET_S` instead of `DOCS_READER_BUDGET_S` everywhere in that turn (step 0, loop cascade, `budget_s=`, elapsed bookkeeping), and emit ONE narration/progress line `Thinking this through with DeepSeek.` through the existing progress hook if one exists (never a new transport). When `hard` is True but no OpenRouter key: continue with the default path on the cleaned question and prepend nothing (log one warning, never print the key path content). When `hard` is False: no behaviour change at all (a test proves the request, web and budget objects are the same as today).
4. The cue is ONLY honoured inside the documents lane (`_ask_docs`); the general voice path never switches model.
5. The loop/V2/conflict flags and every other flag keep their current semantics.

## Files
- pipeline/src/voice_pipeline/hard_mode.py (new)
- pipeline/src/voice_pipeline/provider_failover.py (edit: the optional `model` keyword + spend tag only)
- pipeline/src/voice_pipeline/agent_server.py (edit: `_ask_docs` only)
- pipeline/tests/test_hard_mode_417.py (new)
- docs/tickets/417-deepseek-hard-mode.md (append Execution Log)

## Acceptance Criteria
1. `detect_hard_mode` table test: >= 12 cue phrasings (leading, trailing, mid-sentence, `deep seek`, `DeepSeek flash`, `using DeepSeek please`) are detected and stripped to a clean question; >= 8 non-cue utterances (`what is DeepSeek`, `who made deepseek`, ordinary doc questions, empty string) come back unchanged with False.
2. `openrouter_call(model=...)` posts the given model; no `model` posts `OPENROUTER_MODEL` (test with a fake httpx client); the key never appears in any exception text or log.
3. `make_hard_json_request` calls the OpenRouter helper with `HARD_MODE_MODEL` (fake transport) and returns the reply text; `make_hard_web` returns text with source hosts, None on failure, None after the call cap.
4. `_ask_docs` with the cue: the reader gets the hard request/web objects and `HARD_MODE_BUDGET_S` (assert through the existing fakes of `read_documents`/`cascade` in the agent_server tests; read how those tests fake them first); without the cue: byte-identical arguments to today; cue without a key: default path.
5. Existing `agent_server`, `doc_reader`, `provider_failover` tests untouched and green.
6. Ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`). You run NO python/pytest/ruff; write code and tests, re-read against 1-5, STOP; the orchestrator runs the suites and sends FIX REQUESTs appended to this ticket.

## Non-Goals
No change to the default model/budget/failover order; no cost UI; no new secrets handling (the key is read only by `provider_failover.read_openrouter_key`); no Gemini changes; no commits; no web/gate changes.

## Execution Log

### 2026-12-05 — agy
- Implemented `pipeline/src/voice_pipeline/hard_mode.py`:
  - `detect_hard_mode(said)` matching `use|using|with|via|ask|try|switch to|go with` + `deep seek|deepseek|deep-seek` (optional `v4.1|4.1|flash|mode`) plus bare `deepseek mode` / `hard mode with deepseek`, stripping the cue and connecting comma/`and`/`please` while returning non-cues byte-identical with `False`.
  - `HARD_MODE_MODEL` (default `deepseek/deepseek-v4.1-flash`), `HARD_MODE_BUDGET_S` (default `900.0`, `<= 0` -> `3600.0`), `HARD_MODE_WEB_MAX_CALLS` (default `6`) plus runtime env helpers.
  - `make_hard_json_request()` over `provider_failover.openrouter_call(..., model=HARD_MODE_MODEL, spend_tag="hard-mode")` with `MEDIUM` default reasoning effort when `thinking is None`, no Gemini failover.
  - `make_hard_web(today)` via `<HARD_MODE_MODEL>:online` (`max_tokens=3000`, `reasoning.effort="low"`), deduped source hosts appended (`Sources: ...`), `None` on failure or after `HARD_MODE_WEB_MAX_CALLS`.
- Updated `pipeline/src/voice_pipeline/provider_failover.py`:
  - Added optional `model: str | None = None` and `spend_tag: str | None = None` to `openrouter_call`, wired `model` into `_response_format` and `_record_spend`, and scrubbed `or_key` from error previews.
- Updated `pipeline/src/voice_pipeline/agent_server.py` (`_ask_docs` + `hard_mode` import only):
  - Calls `hard_mode.detect_hard_mode(said)` at the top of `_ask_docs`.
  - When `hard` is True and `provider_failover.read_openrouter_key()` is present: switches step 0 (`read_documents`), `doc_loop.cascade`, and legacy `ask_documents` to `make_hard_json_request()`, `make_hard_web(...)`, and `hard_mode_budget_s()`, and emits `Thinking this through with DeepSeek.` once via `on_say` if provided.
  - When `hard` is True without a key: logs one warning (without key or key path) and runs the default path on the cleaned question.
  - When `hard` is False: unchanged `request`, `_web`, `DOCS_READER_BUDGET_S`, and kwargs.
- Added offline tests in `pipeline/tests/test_hard_mode_417.py` covering AC 1-4.
- Per AC 6, no `python`/`pytest`/`ruff` commands were executed by this agent; all files were verified by static inspection (line length <= 100, sorted imports, `from __future__ import annotations`) and handed back for orchestrator suite execution.
