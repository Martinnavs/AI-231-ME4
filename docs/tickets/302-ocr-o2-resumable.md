# Ticket 302 (OCR O-2): crash-safe, resumable OCR on the experimental branch (port of the frozen-release fix, plus per-file commit)

Worktree: /home/anthony.martin.navarez/AI-231-ME4-wo2 -- NOTE the path is /home/anthony.martin.navarez/AI-231-ME4-ocr-o2 (branch exp/ocr-o2, from exp/wholedoc-lane). Free: offline only, no Gemini/web/paid call, no test split. Commit explicit paths only. NEVER use git stash, git checkout -- ., git reset --hard or git clean. ENV: do NOT use `uv run` (it rewrites the shared editable install); run tests as `cd <worktree> && PYTHONPATH=$PWD/src:$PWD/pipeline/src /home/anthony.martin.navarez/AI-231-ME4/.venv/bin/python -m pytest -q <files>` and ruff as `/home/anthony.martin.navarez/AI-231-ME4/.venv/bin/python -m ruff check <files>` (+ `format --check`). Other tickets run at the same time in other worktrees: touch ONLY the files named here. Run long jobs (ingest, sweeps) in the background and WAIT for them before the final message; write nothing half-working: if you run out of time, say exactly what remains.
Spec: docs/research/OCR-REVIEW-NEON-2026-11-30.md section 7 row **O-2**, plus the frozen-release fix already verified and pushed on release/me4-2026-11-27:
commits 7659ba1 and b1546ed (`git cherry-pick 7659ba1 b1546ed`; the experimental ingest.py differs from the frozen one since ticket 282, so resolve conflicts by hand; keep the SAME semantics:
`complete='1'` right after Phase A + FTS, `ocr_complete` '0'/'1' in meta, resume on the next run through the existing pending-images path).
## Do (in this order, commit after each step that passes)
1. Port the frozen fix (cherry-pick, resolve, its tests tests/rag/test_ingest_ocr_crash.py + the updated tests/rag/test_ingest.py pass on this branch).
2. Per-file OCR durability: commit OCR chunks and FTS5 rows per file as each finishes (drop the RAM-buffered pending list); a deadline (`ocr_deadline_min`) leaves the remaining images `status='pending'`
   (not skipped) so the next --ocr run resumes them; order the queue by priority: files with zero chunks first, then `pdf_scan_page`, then `pdf_image`/media.
3. Preserve `chunk.ocr_confidence` on incremental ingest (the reviewer found it zeroed around ingest.py:1082 on this branch; find and fix, test it).
4. NOT in this ticket: .zip streaming and the persistent OCR hash cache (a later ticket); say so in the final message.
## Files
src/voice_agent/rag/ingest.py, tests/rag/test_ingest.py, tests/rag/test_ingest_ocr_crash.py, tests/rag/test_ingest_ocr_resume_o2.py (new), docs/MMLONGDOC-BENCH.md (one paragraph). Not images.py/ocr.py (done in O-1).
## Tests
test_ingest_ocr_resume_o2.py: a simulated crash mid-OCR keeps Phase A plus the OCR files already done (no _remove_db); a 1-second deadline pauses and the second run resumes only the remaining pending images and ends with the same chunk count as one full run;
incremental re-ingest keeps ocr_confidence; queue order is zero-chunk first; a crash before Phase A finishes still rebuilds. Run the existing tests/rag/test_ingest*.py, test_ocr_stage_b.py, test_dbindex.py, test_zipingest_ingest.py, tests/test_images_ocr_282.py, tests/test_ocr_o1_301.py.
## Measurement (free)
Re-ingest corpus25 (PDFs in /mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/out/mmlongdoc/corpus25/corpus/, read-only for you; copy to your out/) with --ocr into out/mmlongdoc/corpus25-ocr-o2/ twice: once uninterrupted, once with
`ocr_deadline_min=1` followed by a resume run: the resumed result must equal the full run's chunk set (count and text hashes). Report wall times. Commit messages: "OCR O-2: ..." per step. Do not push.
