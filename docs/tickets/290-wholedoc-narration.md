# Ticket 290 (wholedoc): honest step narration to avoid dead air, behind a flag

Branch: exp/wholedoc-lane (worktree ~/AI-231-ME4-w250). Free: offline fakes and Qwen relay only; NO Gemini, NO web, no
paid call, no test split. Commit explicit paths only. Env: tests from `pipeline/` with `uv run`. Builds on 280 (doc_reader) and
281 (hardening; MUST be committed first: it edits doc_reader.py and agent_server.py). Frozen release untouched; flag default OFF.

## Why
A turn can take 1.5 s (one read) to 5 s or more (a verify or second-file step). Dead air is the problem, not the ceiling. The
server already has the pattern: `on_say(...)` callbacks, `said_if_slow` (a line after MUSIC_SAY_S), `acked_call`
(`LOOKUP_ACK_S`), `LOOKUP_SAY`. This ticket adds narration for the document lane: short, TRUE lines about the step that is
actually running, said only when the work is still running, dropped when the answer arrives first.

## Do
1. `pipeline/src/voice_pipeline/doc_narration.py` (new): `class Narrator` with
   `async def run(self, work: Awaitable[T], on_say, events: asyncio.Queue | None) -> T` (or an async context manager; your
   choice, documented): starts the work, and speaks at most `MAX_LINES = 2` lines:
   - line 1 at `FIRST_LINE_S = 1.2` seconds if the work is still running: "Checking <title>." where `<title>` is the cleaned
     file title from the file card (`FileCard.title`; fall back to the file stem without hash-like names, and to "your
     documents" when the title is empty or hash-like). No model call.
   - line 2, only when a real step event arrives after line 1 (see 2) and the work is still running: a line from a fixed
     table keyed by event kind: `second_file` -> "That wasn't in the first one, trying <title>.", `verify` -> "Let me check
     that number against the page.", `compute` -> "Working that out.". Each kind maps to 3 phrasings (rotate by a
     per-session counter, deterministic given the counter) so the same line does not repeat every turn.
   - a line is never spoken if the answer is ready (the work finished), never states a fact about the content, and never
     overlaps: if `on_say` is mid-sentence the next line waits (reuse the queue discipline the server already uses; if there
     is none, serialise with an asyncio.Lock) and is dropped if the answer arrives before it starts.
   - cancellation: when the work finishes, pending narration tasks are cancelled and awaited; exceptions in `on_say` are
     swallowed and logged (narration must never break the answer).
2. `doc_reader.read_documents(..., progress=None)`: an optional `progress(kind: str, detail: dict)` callback (sync or async);
   call it with `second_file`, `verify`, `compute` when 281's code actually performs those steps (the arithmetic check in 281
   fires `compute`; there is no second-file or verify LLM step yet: wire the hooks and emit only what exists).
3. `agent_server`: a constant `DOC_NARRATION = False` (flag) and env/CLI override next to `DOC_LANE`; when on and
   `DOC_LANE == "wholedoc"`, `_ask_docs` is called inside `Narrator.run` with the turn's `on_say` (add `on_say` as an
   optional parameter to `_ask_docs`, default None, and pass it from the two call sites that already have it). Flag off =
   byte-for-byte unchanged behaviour (spy test). Record in the turn trace: `narration_lines` (list of kinds), `t_first_audio_s`
   (first narration time or the answer time, whichever is first), `t_answer_s`.
4. Bench: `scripts/bench_mmlongdoc.py run --lane-mode wholedoc` records, per row, `t_answer_s` (as now `seconds`) and the
   simulated `narration_lines`/`t_first_audio_s` by replaying the same schedule against the measured duration (pure function
   in doc_narration.py: `schedule(duration_s, events) -> list[(t, kind)]`, unit-tested), and `score` prints p50/p95 of
   `t_first_audio_s` next to `t_answer_s`.

## Files
`pipeline/src/voice_pipeline/doc_narration.py` (new), `pipeline/src/voice_pipeline/doc_reader.py` (progress hook only),
`pipeline/src/voice_pipeline/agent_server.py` (flag, optional on_say, two call sites, trace fields),
`scripts/bench_mmlongdoc.py` (rows + score lines only), `pipeline/tests/test_doc_narration_290.py` (new),
`tests/test_bench_mmlongdoc.py` (only for the new fields), `docs/MMLONGDOC-BENCH.md` (one paragraph).

## Tests (offline, fake clock / short real sleeps)
- fast work (finishes before FIRST_LINE_S): nothing is spoken.
- slow work: exactly one line at about FIRST_LINE_S with the card title; a hash-like filename falls back to "your documents".
- a `second_file` event after line 1 speaks line 2; a third event speaks nothing (MAX_LINES).
- the work finishes while a line is queued: the line is dropped and the answer is not delayed (assert wait < 50 ms).
- `on_say` raising does not raise out of `run`; cancellation leaves no pending tasks.
- phrasing rotates deterministically with the counter; no line contains digits or content words from the document.
- flag off: `_ask_docs` call count and arguments are identical to before (spy).
- `schedule()` pure-function cases (duration 0.9 s -> no line; 3 s -> one line at 1.2 s; with a verify event at 2 s -> two).

## Acceptance
Tests pass (new file plus `pipeline/test_ask_documents*`, `test_agent_server*`, `test_doc_reader_280.py`/281's tests, root
`tests/test_bench_mmlongdoc.py`); ruff check/format clean; with the flag OFF the existing suites are unchanged; free
measurement: re-run `run --split dev --lane-mode wholedoc --tag dev-narr` on Qwen over 40 rows and report p50/p95 of
`t_first_audio_s` vs `t_answer_s` and the share of rows that would have narrated.

## Non-goals
No streaming of the answer, no TTS or client change, no new model call, no verify/second-file LLM step (those are later
tickets), no Pi work, no paid call, no test split.
