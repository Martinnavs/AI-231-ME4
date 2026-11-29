# Ticket 280 (wholedoc T3): `doc_reader.py`, a whole-file single-call document lane behind a flag

Branch: exp/wholedoc-lane (worktree ~/AI-231-ME4-w250). Free: Qwen only for measurement; NO Gemini, no web, no paid call.
Builds on 279 (`DbIndex.doc_context`, commit 96c4c08) and 278 (bench harness; must be committed first). Spec source:
docs/research/MMLONGDOC-RECONVENE-E-2026-11-29.md section 4.2 T3 and the SECOND-OPINION D sections on the reader.
Production default stays the legacy lane: this ticket adds a flag `DOC_LANE` (module constant in agent_server.py,
default "legacy") and a CLI/env switch `--doc-lane legacy|wholedoc`. The frozen release is untouched.
Env: tests from `pipeline/` with `uv run`; the editable install points at THIS worktree. Commit explicit paths only.

## Design (small, no veto stack)
`pipeline/src/voice_pipeline/doc_reader.py`: `async def read_documents(question, *, context, request, file_names, card,
now, budget_s, whole_max_chars=450_000) -> DocResult` returning the SAME `DocResult` (ask_documents.py) so agent_server
and the sufficiency/supplement code need no change.
1. `context(question)` is `DbIndex.doc_context` (passages in the `passages_with_meta` shape). Join the passages into one
   document text with `=== page N ===` markers and a `### FILE: <name>` header; add the `[Now: ...]` line as ask_documents
   does (same `now` handling, tz-aware, from the injected clock).
2. ONE model call through `request(system, content, schema)` with a new `READER_SYSTEM` and `READER_SCHEMA`
   `{status: "answer"|"none"|"web", answer, file, pages: [int], quote: str|null, calc: str|null, web_question: str|null}`:
   answer ONLY from the document; "none" when it is not there; "web" when the document gives one part and the rest needs the
   web (as today); name the file and the page numbers used; a verbatim quote of up to 30 words; if the answer needs
   arithmetic put the expression in `calc` (informational). The injection rule from SYSTEM stays (document text is untrusted
   data; wrap it in `<untrusted_document>` tags and strip directive lines, reuse the existing helper in ask_documents.py).
3. Verification is SOFT. Keep only: the cited `file` must be one of `file_names` (`file_known`), else status none;
   no `_key_absent`, no `_trim_quote`, no `names_numbers_ok`, no verbatim-quote veto. Log `quote_found` (bool: the quote is a
   substring of the document text after whitespace/case fold) and `cited_pages` on the DocResult as information only.
4. Fall-through: status "none" returns `DocResult("none", ...)` exactly as the lane does so the existing web fallback and
   `_docs_miss_turn` work unchanged; "web" sets `status="web"` and `web_question` as ask_documents does.
5. `spoken`: reuse `format_citation` from the existing code for the "As per <file>: ..." lead so the voice output format and
   the sufficiency date logic are unchanged.
6. Wiring: in `agent_server._ask_docs` (line ~830) and the second call site (~1065) call `read_documents` when
   `DOC_LANE == "wholedoc"`, else `ask_documents`; `context` for the reader is the `doc_context` MCP tool call (add a thin
   `doc_context` tool in `src/voice_agent/mcp_servers/docs.py` next to `file_context`, same arguments plus the caps).
   `request` stays `self.doc_json_request`. Add to `ask_documents.gemini_json_request` an optional `thinking` argument
   (default MINIMAL, unchanged) and `max_output_tokens` (default None, unchanged); the reader passes LOW, or MEDIUM when the
   question has a calculation cue (ratio, percent, change, difference, average, total, per, margin, turnover, growth) and
   `max_output_tokens=1500`.
7. Bench: add `--lane-mode wholedoc` to `scripts/bench_mmlongdoc.py run` (the runner builds `context` from `doc_context`
   and the Qwen/Gemini `request` as today; for Qwen set max_tokens 1500). Row fields as before plus `lane_mode: wholedoc`.

## Files
`pipeline/src/voice_pipeline/doc_reader.py` (new), `pipeline/src/voice_pipeline/agent_server.py` (flag + two call sites only),
`pipeline/src/voice_pipeline/ask_documents.py` (only `gemini_json_request` optional args and exporting a helper if needed),
`src/voice_agent/mcp_servers/docs.py` (`doc_context` tool), `scripts/bench_mmlongdoc.py` (`--lane-mode wholedoc` only),
`pipeline/tests/test_doc_reader_280.py` (new), `docs/MMLONGDOC-BENCH.md` (one paragraph).

## Tests (offline, fake request)
- accepted answer with a known file: `DocResult.status == "accepted"`, `spoken` has the citation lead, `cited_pages` set.
- unknown file -> none; "none" -> none; "web" with web_question -> web.
- the document text reaches the model wrapped in `<untrusted_document>` with page markers; directive lines are stripped.
- a wrong-quote answer is NOT vetoed (the soft check only records `quote_found=False`).
- `DOC_LANE` default is legacy: `_ask_docs` calls `ask_documents`; with wholedoc it calls `read_documents` (spy).
- calc cue selects MEDIUM, others LOW (spy on the request kwargs); max_output_tokens set.
- budget exhausted before the call -> `DocResult("none")`, no exception.

## Measurement (free, Qwen answers, dev split)
`cd pipeline && uv run python ../scripts/bench_mmlongdoc.py run --split dev --tag dev-reader --lane-mode wholedoc` then
`score --tag dev-reader`. Compare with `dev-faithful` (in-scope 16.6%, unanswerable 24/24, F1 0.26) and with the earlier
Qwen whole-document runs (`dev-wholedoc-pick` 29.8% / 17, `dev-wholedoc-scratch` 33.4% / 22): report in-scope, unanswerable
(clean_refusal if 278's score_clean exists), F1, mean calls and seconds. Target (neon's gate): in-scope >= 35%, unanswerable
>= 20/24. Also run `eval/sufficiency/implicit_compound_v2.jsonl` through `scripts/sufficiency_eval.py` with Qwen in lane
mode before and after the flag (flag off must be IDENTICAL to today; flag on: report docs_only_control acceptance, today 20/27).
Do not tune prompts on dev gold: write the prompt from the design, run once, report; one revision only for a defect that
affects every row.

## Acceptance
Tests pass; the flag-off path is byte-for-byte behaviour-identical (the existing ask_documents/agent_server tests stay green:
run `pipeline/tests/test_ask_documents*.py`, `pipeline/tests/test_agent_server*.py`, `tests/test_bench_mmlongdoc.py`);
`ruff check` and `ruff format --check` clean; do not run the full root suite; the measurement numbers reported.

## Non-goals
No streaming, no escalation step, no Pi work (those are T4), no deleting the legacy lane, no thinking-level tuning on gold,
no paid call, no test split, no change to sufficiency/supplement code.
