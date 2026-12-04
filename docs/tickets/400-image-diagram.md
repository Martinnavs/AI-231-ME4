# Ticket 400: image diagrams (png/jpeg) -> the same graph text as ticket 391, via an OpenRouter vision model

Depends on 391 (PDF diagram): build against 391's REAL landed output (`PageDiagram`, `to_text()` in
`src/voice_agent/rag/pdf_diagram.py`), do not restate its format. Dispatch only after 391 is merged.

## Problem
Most documents carry diagrams (org charts, flowcharts, curriculum maps). In a PDF the structure is vector
paths (391). In a png/jpeg the structure exists only as pixels: rapidocr returns each box's text and
position, never the connectors, so "who reports to the Dean" or "what precedes AI 203" is a guess.
The existing vision backend (`vision_ocr.py`, `OCR_BACKEND=vision`, OpenRouter, ledger + cache + cost cap,
default `google/gemini-3.1-flash-lite`, ~USD 0.0005/call) transcribes text and "Figure:" lines but its
prompt never asks for nodes and edges.

## Design
1. Detection: an image item is diagram-like when the local OCR finds >= 4 text boxes AND a cheap check
   (many short text lines, no paragraph-length lines, box-like layout) says so; otherwise unchanged.
   Never send non-diagram images.
2. Extraction: ONE vision call with a new `DIAGRAM_PROMPT` that returns strict JSON
   `{"nodes":[{"id","label"}],"edges":[{"src","dst","directed":bool}],"title":""}`; the prompt demands
   labels copied verbatim, no invented nodes or edges, `"uncertain": true` on any edge the model cannot see
   clearly. Same cache/ledger/cap rails as `vision_ocr.py` (reuse them; cache key includes the new prompt).
   Model from `DIAGRAM_VISION_MODEL` (default = `vision_model()`); the owner wants OpenRouter models
   compared on the gold set (see AC 6).
3. Verification in code before anything is indexed: every node label must be fuzzy-found in the local OCR
   text of the same image (ratio >= 0.85, else drop the node and its edges, counted); edges must reference
   known ids; uncertain edges are dropped unless both endpoints were confirmed by OCR; no cycles reported
   as hierarchy silently (mark `cyclic`).
4. Output: build 391's `PageDiagram` and call ITS `to_text()` so a PDF diagram and an image diagram read
   identically; append to the image's OCR text with the line `Diagram read by vision model (<model>); some
   connections may be missing.`
5. Flag `VOICE_AGENT_RAG_IMAGE_DIAGRAM` (default OFF until the gold set passes; "0" byte-identical). When
   no key/cap/network: skip silently, the image keeps its plain OCR text.

## Files
- src/voice_agent/rag/image_diagram.py (new: detection, prompt, call via the vision_ocr rails, JSON validate, verify, to PageDiagram)
- src/voice_agent/rag/vision_ocr.py (edit ONLY if a small public helper is needed to reuse the post/cache/ledger rails; no behaviour change)
- src/voice_agent/rag/images.py (edit: ONE hook where an image's OCR text is finished, behind the flag)
- tests/test_image_diagram_400.py (new)
- eval/diagram_images/ (new: gold set, see AC 6) and docs/tickets/400-image-diagram.md (append Execution Log)

## Acceptance Criteria
1. `extract_image_diagram(image_bytes, ocr_text, *, post=...) -> PageDiagram | None` with an injectable `post` so tests are offline; returns None when not diagram-like, flag off, no key, cap refused, invalid JSON.
2. Verification per Design 3, each rule has a test (hallucinated node dropped with its edges; unknown edge id dropped; uncertain edge handling; label with OCR typo still matches at >= 0.85).
3. The output text is byte-for-byte what `PageDiagram.to_text()` produces (test with a PageDiagram built by 391's real code).
4. Cost rails: refused over cap, cached hit free, key never in logs/exceptions (reuse tests' pattern from `test_vision_ocr*`).
5. Flag off -> `images.py` output byte-identical (test).
6. GOLD SET (orchestrator builds, you only add the loader/scorer): rasterised pages of the org chart and flowchart PDFs (true edges known from 391's vector extraction) plus 6 hand-made diagram pngs; scorer reports node recall, edge precision, edge recall, hallucinated nodes/edges. Target to flip the flag ON: edge precision >= 0.9, hallucinated nodes = 0, on at least one model; compare >= 3 OpenRouter vision models, Gemini first (owner: Gemini is strong with images): `google/gemini-3.1-flash-lite` (current default, cheapest), `google/gemini-3.8-flash` (stronger), plus one non-Google vision model for contrast (the orchestrator picks it from OpenRouter's current list). The direct Gemini API (keyring, in-process) is NOT used for ingest: the Pi has no key and OpenRouter is the agreed path (paid, needs owner approval + estimate, cap = ledger total + approved budget).
7. No python/pytest/ruff run by you; ruff-clean by construction (line length 100, sorted imports, `from __future__ import annotations`).

## Non-Goals
- No local CV line-detection in this ticket (follow-up only if vision precision is poor); no PDF changes (391); no change to non-diagram image OCR; no fetching of images from the network.
- No commits.
