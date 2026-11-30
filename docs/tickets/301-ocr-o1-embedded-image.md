# Ticket 301 (OCR O-1): fix the embedded-image whole-page re-render, `Det.limit_type`, logo/page dedupe

Worktree: /home/anthony.martin.navarez/AI-231-ME4-wO1 (branch exp/ocr-o1, from exp/wholedoc-lane). Work ONLY there. Free: offline only, no Gemini/web/paid call.
Commit explicit paths only. NEVER use `git stash`, `git checkout -- .`, `git reset --hard`, `git clean`.
ENV: do NOT use `uv run` (it rewrites the shared editable install). Run tests as
  cd /home/anthony.martin.navarez/AI-231-ME4-wO1 && PYTHONPATH=$PWD/src:$PWD/pipeline/src /home/anthony.martin.navarez/AI-231-ME4/.venv/bin/python -m pytest -q <files>
Spec: docs/research/OCR-REVIEW-NEON-2026-11-30.md section 7 row **O-1** (files, tests, free acceptance) and docs/research/OCR-IDEAS-FABLE-2026-11-30.md idea 1. Verified
defect: in corpus25-ocr, 1,230 OCR chunks but only 655 distinct (file,page,text); `ocr.py:109-138` renders the WHOLE page at 72 dpi for every `pdf_image`.
Also set rapidocr's `Det.limit_type` to "max" (`ocr.py` ~269). Files you may edit: `src/voice_agent/rag/images.py`, `src/voice_agent/rag/ocr.py`,
`tests/test_images_ocr_282.py` (extend), `tests/test_ocr_o1_301.py` (new), `docs/MMLONGDOC-BENCH.md` (one paragraph). NOT `ingest.py` (O-2 owns it; another run edits the
frozen branch's ingest in a different worktree).
## Measurement (free)
Re-ingest `corpus25` with `--ocr` into `out/mmlongdoc/corpus25-ocr-o1/` (the PDFs are in `out/mmlongdoc/corpus25/corpus/` of the MAIN worktree
/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250 (read-only for you); copy the folder, or point `--src` at it). Report: OCR runs vs distinct pages, duplicate chunk
share (target 0 exact duplicates), total OCR chars (target near 428k distinct), wall time vs the old 12 min, the two decks' chunk counts, and re-run the dev set with the
reader (`scripts/bench_mmlongdoc.py run --lane-mode wholedoc --db <new db> --corpus-dir <folder>` from your worktree with ABSOLUTE paths; relative paths crash) and compare to
`dev-reader-2a` (33.68% official / 38.64% clean, WAR_clean as printed): no regression in WAR_clean, no loss of the 6 recovered rows.
## Acceptance
Tests pass; ruff clean; the numbers above; no change outside the listed files. Commit "OCR O-1: crop embedded images, dedupe logos, Det.limit_type=max". Do not push.
