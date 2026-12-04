# Ticket 409: diagram reach + org-chart edge recovery (sl-020 / pd-003)

## Problem (measured 2026-12-04)
Ticket 391 extracts PDF diagrams to text, but the sealed org-chart question still fails:
- `sl-020` (which school does a department chair report to / the correct dean) ABSTAINS with `file_ok=False`;
  the probe's `pd-003` ("what comes before Natural Language Processing") also fails.
- Two causes diagnosed in the independent research pass (`docs/research/PERF-IDEAS-QWEN-2026-12-04.md` #8/#14):
  1. EDGE RECOVERY: on `UAI_Org_Chart.pdf`, 3 of the 13 department-chair parent edges are MISSED. Those
     chairs are drawn with a TOP-STUB connector style whose endpoint sits ~8 pt from the box, while the
     snap tolerance is 6 pt. A GLOBAL tolerance raise is NOT acceptable: the course flowchart has ~17 pt row
     spacing, so raising the tolerance mints FALSE edges.
  2. REACH: `convert.py` appends the `Diagram connections (page N)` block at the END of the page text
     (`f"{existing}\n\n{diag_text}"`). The reader uses a best-chunk/60k window, so on a big page the
     connections block can fall OUTSIDE the window and never reach the model.

## Files
- src/voice_agent/rag/pdf_diagram.py (marker-aware / top-stub snapping for the missed chair edges)
- src/voice_agent/rag/convert.py (emit the diagram block at the TOP of the page text so the window includes it)
- tests/test_pdf_diagram_391.py (extend with the top-stub chair case + a no-false-edges table case)
- docs/tickets/409-diagram-reach.md (this file: append an Execution Log entry)

## Acceptance Criteria
1. `convert.py` `_attach_pdf_diagrams`: when a page gets diagram text, PREPEND it instead of appending —
   `page_list[p] = f"{diag_text}\n\n{existing}" if existing else diag_text`. A page with NO diagram text
   (and any text-only PDF) must be byte-identical to today. No change to the `VOICE_AGENT_RAG_PDF_DIAGRAM`
   gate (already default ON); a PDF with no diagram-like page is unchanged.
2. `pdf_diagram.py`: recover the top-stub connectors WITHOUT a global tolerance raise. Target case: a
   connector whose endpoint is ~6-10 pt from a box (not the flowchart's ~2 pt) must snap to that box when
   it is a stub that clearly belongs to it — e.g. (a) the connector is a SHORT segment (length < ~1.5x the
   near box's height) whose long axis points at the box centre, or (b) a small marker/arrowhead sits within
   a few pt of the box on that connector. Implement it as an ADDITIONAL, conservative rule layered on the
   existing 6 pt snap — do NOT widen the base `tolerance`. The rule must be geometric/marker-based, never
   keyed on any label text (no hard-coded course or role names).
3. No regressions on the real PDFs: `UAI_Org_Chart.pdf` keeps its 22 nodes and gains the 3 missing chair
   parent edges (target: each of the 13 chairs has exactly ONE parent = its dean; total directed edges ~21).
   `BS_Applied_Intelligence_Course_Flowchart.pdf` page 2 keeps its node/edge set (do not mint false edges
   from the 17 pt row spacing). `BS_Applied_Intelligence_Curriculum.pdf` (a table PDF) still emits NOTHING.
   The orchestrator runs `extract_diagram` on the three real PDFs and audits every edge for this ticket.
4. Tests (offline, hand-built PDFs like the existing ones): a 3-level org tree whose chair connectors are
   TOP STUBS ending ~8 pt above the box -> the chair parent edges are recovered; a flowchart-like page with
   ~17 pt row spacing -> no false sibling/parent edges introduced by the new rule; a text-only page -> no
   diagram text; `to_text()` unchanged for the existing cases. Keep the existing 391 tests green.
5. You do NOT run `python`, `pytest` or `ruff` (a denied command ends the run). Write the code and tests,
   re-read against 1-4, then STOP. The orchestrator runs the tests, audits the real PDF edges, and sends
   failures back as a FIX REQUEST in this ticket. Ruff-clean by construction (line length <= 100, sorted
   imports, no unused imports/vars).

## Non-Goals
- No raster/image diagrams (ticket 400). Do NOT edit `doc_reader.py`, `doc_loop.py`, `intent_parser.py`
  or `sheet_sql.py` (other in-flight work owns them). No new dependency; no network. No tuning on
  `eval/me4zip_sealed*`. No commits/pushes.

## Execution Log
- 2026-12-04 (orchestrator): ticket written; dispatching to agy hydrogen.
- 2026-12-04 (agy): Updated `src/voice_agent/rag/convert.py` (`_attach_pdf_diagrams`) to prepend `diag_text` before `existing` when a page yields diagram text (`f"{diag_text}\n\n{existing}" if existing else diag_text`), leaving diagram-free pages unchanged. Updated `src/voice_agent/rag/pdf_diagram.py` without changing `DEFAULT_SNAP_TOLERANCE` (6.0 pt): added `_is_pointer_marker` to collect small filled dot/square markers (`2.0 <= min < 12.0`, aspect `<= 2.2`), `_find_endpoints_touching_connectors` / `_pair_connector_touch` so junction endpoints touching another connector never trigger the fallback, and `_snap_endpoint_stub_or_marker` (`_stub_points_at_box` + `_marker_bridges_to_box`) as a conservative 6-10.5 pt box-only fallback when base snap returns `None`. Extended `tests/test_pdf_diagram_391.py` with top-stub/dot 3-level org tree recovery, 17 pt row-spacing flowchart no-false-edges, table row-rules/bullet-markers no-edges, and diagram prepending assertions. Did not run `python`, `pytest`, or `ruff` per AC 5; verified line lengths `<= 100` and no trailing whitespace via `grep`. Ready for orchestrator test/lint/real-PDF verification.
