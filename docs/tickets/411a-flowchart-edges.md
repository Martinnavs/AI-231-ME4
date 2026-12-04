# Ticket 411-A: productionize neon's two-layer flowchart edge extractor (`pdf_diagram_v2`)

Source: `docs/research/neon-flowchart-edges-2026-12-04.md` (read sections 1-4 and the appendix) and the MEASURED prototype `docs/research/flowchart-data/proto_diagram.py` + its benchmark/tests `docs/research/flowchart-data/eval_proto.py`.
Measured by neon on the real PDFs (curriculum prerequisites = ground truth, 38 edges): current extractor flowchart p2 = 82 edges, TP 20 / FP 62 (precision 24.4%); prototype = TP 38 / FP 0 / FN 0; org chart 22 nodes / 21 directed edges kept; curriculum PDF 0 diagram pages; flowchart p1 stays empty; 19/19 existing tests + 6 new adversarial tests pass.

## Problem
Prerequisite questions are answered from FALSE flowchart edges (shared gutters/lanes of cubic Beziers and dashed 5-segment routes are collapsed into a Cartesian src x dst fan-out). A wrong confident edge is worse than none.

## Design
Port the prototype as a SIBLING module so the shipped extractor stays untouched and the switch is a flag:
- New `src/voice_agent/rag/pdf_diagram_v2.py`: the prototype's logic with production hygiene: remove the `sys.path.insert` hack and absolute paths, keep `from voice_agent.rag import pdf_diagram as base` (it reuses base geometry/text helpers; do NOT copy base code), type-annotated, ruff-clean (line length 100, sorted imports, `from __future__ import annotations`), no prints. Public API `extract_diagram_v2(pdf_bytes: bytes) -> list[base.PageDiagram]` (same `PageDiagram`/`DiagramNode`/`DiagramEdge` types and the same `to_text()` gating as today so downstream is unchanged). Add the confidence telemetry the report proposes (`ambiguous_components`, `unresolved_connectors`) as OPTIONAL fields WITHOUT changing the existing dataclass constructors' positional behaviour (if `PageDiagram` is a frozen dataclass in `pdf_diagram.py` add the two fields with defaults there: this is the only allowed edit of `pdf_diagram.py`).
- `src/voice_agent/rag/convert.py`: in `_attach_pdf_diagrams` (the existing 391 hook) choose the extractor by env `VOICE_AGENT_RAG_PDF_DIAGRAM_V2` ("1" -> v2, default ON; "0" -> the current extractor, byte-identical to today); any exception in v2 falls back to the current extractor for that PDF (never breaks ingest).
- Abstain by default: never emit an edge for a connector component with >= 2 sources AND >= 2 destinations; gate per the report (`ambiguous_components / (edges + ambiguous) > 0.25` -> `to_text()` empty; `0 < ratio <= 0.25` -> keep the unambiguous edges and the partial heading line `Diagram connections (page N, some connections could not be resolved)`).

## Files
- src/voice_agent/rag/pdf_diagram_v2.py (new)
- src/voice_agent/rag/pdf_diagram.py (edit: ONLY the two optional telemetry fields on `PageDiagram` and the `to_text()` ambiguity gate, behind the same defaults so v1 output is byte-identical)
- src/voice_agent/rag/convert.py (edit: ONLY the extractor choice inside `_attach_pdf_diagrams`)
- tests/test_pdf_diagram_v2_411.py (new: the 6 adversarial synthetic-PDF tests from `eval_proto.py` ported as pytest tests that build tiny PDFs in tmp_path with the existing hand-written PDF writer idiom of `tests/test_pdf_diagram_391.py`, plus: a flag-off test (`VOICE_AGENT_RAG_PDF_DIAGRAM_V2=0` output identical to the v1 extractor), a fallback test (v2 raising -> v1 output), and the 2x2 ambiguous bus abstains test)
- docs/tickets/411a-flowchart-edges.md (this file: append your Execution Log entry)

## Acceptance Criteria
1. `tests/test_pdf_diagram_391.py` (all existing tests) and the new `tests/test_pdf_diagram_v2_411.py` pass; v1 output byte-identical with `VOICE_AGENT_RAG_PDF_DIAGRAM_V2=0`.
2. The prototype's measured behaviour is preserved (the orchestrator re-runs `eval_proto.py`-style checks on the REAL PDFs and compares to the ground truth): flowchart page 2 precision >= 0.95 and recall >= 0.90 (prototype 38/38), org chart 22 nodes / 21 directed edges, curriculum PDF 0 diagram pages, flowchart page 1 `to_text() == ""`. If you must deviate from the prototype's algorithm to meet the ruff/typing rules, keep behaviour identical and say where in the Execution Log.
3. No new dependency; no network; no change to `readers.py`, `docindex.py`, OCR or raster paths; no tuning on `eval/me4zip_sealed*`.
4. You do NOT run any python, pytest or ruff command (the orchestrator does). Write code and tests, re-read them against 1-3, then STOP. Do not commit.

## Non-Goals
- Diamonds, split chevrons, edge labels and OOXML/PPTX connectors (ticket 411-C), the routing of prerequisite questions to the curriculum text (separate ticket), image diagrams.
