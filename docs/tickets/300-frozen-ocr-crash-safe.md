# Ticket 300: frozen-release candidate fix: a power cut during OCR must not wipe the ingest (repro first, minimal)

Worktree: /home/anthony.martin.navarez/AI-231-ME4-wrel (branch fix/ocr-crash-safe, from release/me4-2026-11-27 = the frozen code). Work ONLY
there; never touch any other worktree. This is a CANDIDATE fix: it stays on this branch, nothing is merged or deployed. Free: offline
only, no Gemini/web/paid call. Commit explicit paths only. NEVER use `git stash`, `git checkout -- .`, `git reset --hard` or `git clean`.
ENV (important, do not use `uv run` here: it rewrites the shared editable install and breaks other worktrees): run tests as
  cd /home/anthony.martin.navarez/AI-231-ME4-wrel && PYTHONPATH=$PWD/src:$PWD/pipeline/src /home/anthony.martin.navarez/AI-231-ME4/.venv/bin/python -m pytest -q <files>
and ruff as `/home/anthony.martin.navarez/AI-231-ME4/.venv/bin/python -m ruff check <files>` (if ruff is missing there, say so and skip).

## Problem (read-only analysis by the orchestrator, `src/voice_agent/rag/ingest.py` on the frozen code)
Phase A (parse, chunks, FTS5) finishes, then `_run_ocr_phase` runs (up to `ocr_deadline_min` = 15 minutes), and ONLY AFTER it does
`_update_meta(conn, src, complete=True, ...)` (about lines 775-787 for the .zip path, 1218-1230 for the folder path). If power is lost or the
process is killed during OCR, the DB stays `meta.complete = '0'`. On the next run `existing_meta.complete != "1"` makes `rebuild = True`
(about lines 808-824) and `_remove_db(out)` deletes the database: all Phase-A work is thrown away and everything is re-parsed from scratch.
Also check how the readers (`src/voice_agent/rag/dbindex.py`, `src/voice_agent/mcp_servers/docs.py`) treat a DB whose `complete` is '0'
(refuse / still serve?): report it.

## Do
1. REPRO FIRST: write a test that ingests a tiny folder (a few txt/md files plus one scanned-PDF stand-in or a monkeypatched `_run_ocr_phase`
   that raises/aborts mid-way, to simulate the kill) and shows that today a second ingest with the same inputs REBUILDS from scratch
   (assert the old rows were deleted, e.g. by a marker in `files` or a changed rowid/mtime). Run it on the unmodified code and paste the
   failing/demonstrating output in your final message. If it does NOT reproduce, STOP and report why (do not invent a fix).
2. Minimal fix: after Phase A and the FTS5 build (before the OCR phase), mark the DB usable and resumable:
   `complete = '1'` plus a NEW meta key `ocr_complete` = '0' when OCR was requested and files have pending OCR (use whatever pending set the
   code already computes; read `_run_ocr_phase` and how it finds its work), set `ocr_complete = '1'` after the OCR phase finishes (or the
   deadline leaves nothing pending). The next run with `rebuild == False` and `ocr_complete == '0'` and OCR requested must RESUME OCR for the
   files that still lack OCR chunks, not skip them forever and not wipe the DB. Keep `INGEST_SCHEMA_VERSION` unchanged if the new key is
   additive and old readers ignore it (check `_load_manifest` / `_MetaInfo`); if a version bump is unavoidable, say why.
3. Keep the diff SMALL (target under 80 changed lines of product code). No refactor, no new dependency, no behaviour change when OCR is not
   requested, no change to OCR quality/engine.
4. Tests: the repro test now passes (the DB survives, Phase-A rows intact, a re-run resumes only the missing OCR); a normal run with OCR is
   unchanged (same rows as before); an incremental run without OCR is unchanged; crash BEFORE Phase A completes still rebuilds (complete stays 0).
   Run the existing ingest tests (`tests/test_ingest*.py`, `tests/test_rag_ingest*.py`, any file naming ingest or ocr: find with grep) and the
   pipeline docs/rag tests that import ingest; no regressions. `ruff check` + `ruff format --check` clean on touched files.
5. Commit ONLY the touched files on branch fix/ocr-crash-safe: "Frozen candidate: keep the ingest DB usable and resumable when OCR is interrupted". Do not push.

## Final message
The repro output (before), the diff summary and line count, test counts, what the readers do with complete='0' today, risks you see, and
a clear statement whether this is a CRASH-CLASS fix (process crash/data loss on interruption) as the freeze rules define, with evidence.
