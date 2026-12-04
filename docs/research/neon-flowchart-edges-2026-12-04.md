# Research Report 411: Fixing PDF Flowchart Edge Extraction (Shared-Bus Collapse) and Generalizing to Arbitrary Diagrams

**Date:** 2026-12-04  
**Target module:** `src/voice_agent/rag/pdf_diagram.py` (hook: `src/voice_agent/rag/convert.py`; tests: `tests/test_pdf_diagram_391.py`; tickets: `docs/tickets/391-pdf-diagram.md`, `docs/tickets/409-diagram-reach.md`)  
**Ground truth:** `docs/research/flowchart-data/curriculum-text.txt` (38 course-to-course prerequisite edges across 51 courses)  
**Measured PDFs:** `BS_Applied_Intelligence_Course_Flowchart.pdf`, `UAI_Org_Chart.pdf`, `BS_Applied_Intelligence_Curriculum.pdf`

---

## 1. Verdict (10-Line Executive Summary)

1. **Measured baseline failure:** On `BS_Applied_Intelligence_Course_Flowchart.pdf` page 2, the current extractor outputs **82 edges** against 38 true prerequisites: **TP=20, FP=62, FN=18 (Precision=24.4%, Recall=52.6%, F1=33.3%)**.
2. **Root-cause correction:** Direct `pypdfium2` path inspection proves page 2 has **zero thin-rectangle shared buses**; the 51 thin filled rects (`4×24 pt`) are course-card color accents (already dropped). The real connectors are **28 single-path solid cubic Beziers** (`dash=0`) and **10 five-segment dashed orthogonal skip-ahead routes** (`dash=2`) sharing 5 vertical gutters and 3 bottom lanes (`y=430.0, 444.0, 458.0`).
3. **Five interlocking bugs cause the collapse:** (A) `_try_merge_collinear_pair` welds overlapping segments (`gap < -2.5`) without checking transverse junctions; (B) `_resolve_edges_and_nodes` Step 2 sucks already-complete 2-ended Beziers into unresolved components via shared box ports and 0.82 pt gutter crossings; (C) `end_touches_other` erases multi-fan-out source nodes at shared ports (`ds=0.0 < d_node-0.5`); (D) `by_node` overwrites source roles with destination roles; (E) Step 2 emits the **full Cartesian product `src × dst`** (`3×21=63` + `2×2=4` edges).
4. **Fix — Two-Layer Style-Aware Extractor:** **Layer 1** stitches contiguous stream-order stroked segments (`end==next_start <= 0.75 pt`, identical style `(is_thin_rect, is_dashed, stroke_width, color_rgb)`) before any geometric merging. **Layer 2** builds a style-partitioned **Junction Graph** over *unresolved* connectors only, rejecting overlapping collinear welds, X-crossings without junction dots, shared-port merges, and any ambiguous `|src|>=2 ∧ |dst|>=2` bus (**abstain-by-default**).
5. **Measured prototype result (FULL Layer 1+2):** Flowchart p2 jumps from **P=0.244 / R=0.526** to **TP=38, FP=0, FN=0 (P=1.000, R=1.000, F1=1.000)**; `UAI_Org_Chart.pdf` keeps **22/22 nodes, 21/21 directed edges**; `BS_Applied_Intelligence_Curriculum.pdf` emits **0 diagram pages**; Flowchart p1 remains gated out (`to_text()==""`).
6. **Measured prototype result (adversarial stream-shuffled / Layer 2 only):** Flowchart p2 yields **TP=29, FP=0, FN=9 (P=1.000, R=0.763, F1=0.866)** with **1 abstained ambiguous component** and **0 false edges**; Org Chart still gets **21/21 edges**.
7. **Regression safety:** Prototype passes **19/19 existing tests** in `tests/test_pdf_diagram_391.py` plus **6/6 new adversarial synthetic tests** (X-crossing, 1-to-3 bus, M-to-1 merge, 2×2 ambiguous bus abstain, bidirectional arrow, 3-level thin-rect org chart).
8. **Code-level confidence gate:** Add `ambiguous_components` and `unresolved_connectors` telemetry to `PageDiagram`; suppress `to_text()` when ambiguity ratio `amb / (len(edges) + amb) > 0.25` or whenever a component with `|src|>=2 ∧ |dst|>=2` would require guessing.
9. **Quality-first routing:** Even with P=1.000 on vector flowcharts, prerequisite/policy questions should prefer **authoritative tabular curriculum text** when both exist, using diagram edges for topology/hierarchy queries (`UAI_Org_Chart.pdf`) and stating explicit provenance (`"per the curriculum table"` vs `"per the flowchart"`).
10. **Effort & risk:** Implementable in **~180 net LOC** inside `src/voice_agent/rag/pdf_diagram.py` across 3 small headless-agent tickets, zero new dependencies, zero LLM calls, <0.65s offline pytest runtime.

---

## 2. Diagnosis with Coordinates (Real PDF Evidence)

### 2.1 Ground-Truth vs. Current Extractor Inventory

Direct `pypdfium2` inspection (`FPDFPath_GetDrawMode`, `FPDFPageObj_GetStrokeWidth`, `FPDFPageObj_GetDashCount`, `FPDFPageObj_GetStrokeColor`) on all three real PDFs corrects a key assumption from the structure dump:

| Real PDF (Page) | Vector Geometry Measured via `pypdfium2` | Current `pdf_diagram.py` Output | Ground Truth |
|---|---|---|---|
| `BS_Applied_Intelligence_Course_Flowchart.pdf` p.2 (`1191×842`) | 51 rounded boxes (`n=17`), 51 `4×24` accent bars (dropped), 8 `7×7` legend swatches, 2 legend rules, **28 solid cubic Beziers** (`n=4, dash=0, fill=0, stroke=1, sw=0.9`), **50 dashed 2-pt line segments** (`n=2, dash=2, sw=0.9` = 10 five-segment routes), **38 filled triangle arrowheads** (`5.4×5.1`) | 51 nodes, **82 edges**: 15 untouched Beziers + `3×21=63` (`COMP 41`) + `2×2=4` (`COMP 3`) -> **20 TP, 62 FP, 18 FN (P=0.244, R=0.526)** | **38 directed prerequisite edges** (`curriculum-text.txt`) |
| `BS_Applied_Intelligence_Course_Flowchart.pdf` p.1 (`842×1191`) | 8 large semester boxes (`368×215`, bottom 4 overflow below `y=0` to `y=-1031`), 4 horizontal arrows pointing into empty space, 3 valid 3-segment zigzag year arrows | 16 nodes, 3 edges -> gated out (`to_text()==""`, since `3 < 0.5×16`) | Semester progression only (0 course-level prereq edges); **correctly gated** |
| `UAI_Org_Chart.pdf` p.1 (`1587×1122`) | 22 boxes, **53 stroked lines** (`thin_rects=0`: Chancellor 1-to-4 T-bar, 4 overlapping VC->Dean elbows, 4 Dean->Chair T-bars with 1-pt lower stubs), **21 arrowheads** | 22 nodes, **21 directed edges** (correct) | 22 nodes, **21 reporting edges** |
| `BS_Applied_Intelligence_Curriculum.pdf` (7 pp) | Tabular grid rules & borders | 2–29 nodes, 1 edge/page -> gated out (`0` pages emitted) | Table document (0 diagrams) |

### 2.2 The Five Interlocking Bugs in `src/voice_agent/rag/pdf_diagram.py`

1. **Bug A — Destructive Collinear-Overlap Welding (`_try_merge_collinear_pair`, L1074–1139):**  
   The 10 dashed skip-ahead connectors share five inter-column vertical gutters (`x ∈ {172.8, 313.6, 454.5, 595.3, 736.1}`) and three bottom horizontal lanes (`y ∈ {430.0, 444.0, 458.0}`). `_try_merge_collinear_pair` checks `if gap > long_tol: return None` (`2.5 pt`) with **no lower bound on negative `gap`**, and only invokes `_has_transverse_connector_at_junction` when `gap >= -2.5` (L1098, L1125). Thus any two overlapping distinct routes in the same gutter (`gap = -190` to `-274 pt`) bypass the junction guard and weld into one synthetic mega-bus.
2. **Bug B — Already-Complete Connectors Sucked Into Step 2 (`_resolve_edges_and_nodes`, L1711–1736, L1814):**  
   Step 1 already resolves all 28 solid Beziers (`s0!=None, s1!=None`, arrowhead present). Yet Step 2 builds `adj` across **all** connectors (including complete Beziers!), linking any two connectors that share a box port or pass within `_JUNCTION_TOLERANCE = 2.0 pt`, then **deletes** their clean direct edges via `resolved_comp_connectors.update(comp)` (L1814).
3. **Bug C — Shared-Port Mutual Cancellation (`end_touches_other`, L1732–1735):**  
   Line 1732 sets `end_touches_other[idx][0] = True` whenever `hit_s and ds < d_node_0 - 0.5`. On page 2, connectors leave a box's right border at `d_node_0 = 1.0 pt` (rounded-rect padding), while sibling connectors leaving the **same port** touch each other at `ds = 0.0 < 1.0 - 0.5 = 0.5`. Every multi-fan-out source (`MT 111`, `CS 101`, `CS 201`, `AI 202`, `AI 203`, `AI 204`) therefore cancels its own port attachment on **all** outgoing connectors, erasing itself from `attachments` (primary cause of the 18 FNs).
4. **Bug D — Destination Overwrites Source (`by_node`, L1769–1773):**  
   `if prev is None or (has_arr and not prev[0]): by_node[nid] = ...` collapses each node in a component to a single boolean `has_arr`. Courses with both an incoming arrow and a single outgoing connector in `COMP 41` (`MT 112`, `MT 211`, `AI 304`) have their `False` (source) role overwritten by `True` (destination), leaving only the 3 nodes with in-degree 0 and out-degree 1 (`AI 101`, `GE 101`, `GE 103`).
5. **Bug E — Unconditional Cartesian Product (`src_nodes × dst_nodes`, L1783–1787):**  
   Step 2 emits `for sid in src_nodes: for did in dst_nodes: emit(sid -> did)` regardless of `|src_nodes|` and `|dst_nodes|`.

### 2.3 Three Worked Coordinate Examples from `BS_Applied_Intelligence_Course_Flowchart.pdf` Page 2

**Worked Example 1 — How `AI 101`, `GE 101`, `GE 103` each fanned out to 21 courses (`COMP 41`, 60 FPs + 18 FNs):**
- **Step 1 (Gutter & lane weld, Bug A):** Four independent dashed drops share gutter `x=172.8`:
  - `P#300` (`AI 101 -> AI 202`): `(172.8, 752.9) -> (172.8, 430.0)`
  - `P#308` (`CS 101 -> CS 202`): `(172.8, 717.9) -> (172.8, 444.0)` (`gap = -273.9 < -2.5`)
  - `P#316` (`GE 101 -> GE 105`): `(172.8, 647.9) -> (172.8, 458.0)` (`gap = -189.9 < -2.5`)
  - `P#328` (`MT 111 -> AI 205`): `(172.8, 682.9) -> (172.8, 430.0)` (`gap = -252.9 < -2.5`)
  `_merge_collinear_connectors` welds all four into one vertical segment `C[10] = [(172.8, 430.0), (172.8, 752.9)]`. On horizontal lane `y=430.0`, `P#301` (`x=172.8..313.6`) and `P#329` (`x=172.8..454.5`, `gap = -140.8`) weld into `C[11] = [(172.8, 430.0), (454.5, 430.0)]`, which touches `C[44]` (`x=454.5..736.1`) at `(454.5, 430.0)`. Nine of the 10 dashed routes across columns 1–6 merge into one connected web.
- **Step 2 (Port & crossing capture, Bugs B & C):** At `MT 111` right port `(165.8, 682.9)` (`d_node = 1.0`), solid Beziers `C[02]` (`MT 111->AI 102`), `C[04]` (`MT 111->MT 112`), and dashed stub `C[25]` (`MT 111->AI 205`) touch at `ds = 0.0 < 0.5`, dragging `C[02]` and `C[04]` into `COMP 41` and erasing `MT 111`. The same happens to `CS 101` at `(165.8, 717.9)`, `AI 202` at `(447.5, 682.9)`, `CS 201` at `(447.5, 752.9)`, `AI 203` at `(588.3, 752.9)`, and `AI 204` at `(588.3, 717.9)`.
- **Step 3 (Role overwrite + Cartesian blast, Bugs D & E):** Of 41 connectors in `COMP 41`, `MT 112`, `MT 211`, `AI 304` are overwritten to `dst_nodes`, leaving **3 `src_nodes`** (`AI 101`, `GE 101`, `GE 103`) and **21 `dst_nodes`**. Lines 1783–1787 emit `3 × 21 = 63` edges (3 TP, **60 FP**).

**Worked Example 2 — Crossing Mistaken for a Junction (`COMP 3`: `GE 108` & `AI 403` × `AI 407` & `AI 408`, 2 FPs):**
- `C[59]` is a complete solid cubic Bezier (`dash=0`, `AI 403 -> AI 408`) with sampled points `(1010.73, 665.39) -> (1014.89, 654.45) -> (1017.73, 630.39) -> (1020.58, 606.33) -> (1024.73, 595.39)`.
- `C[58]` (`(1017.73, 623.39) -> (1024.73, 623.39)`) and `C[60]` (chained dashed segments `P#393..396` from `GE 108` ending at `(1017.73, 623.39)`) are dashed (`dash=2`, `GE 108 -> AI 407`).
- Corner `(1017.73, 623.39)` lies **0.82 pt <= 2.0 pt** from the interior chord `(1017.73, 630.39)->(1020.58, 606.33)` of Bezier `C[59]`. Because style is ignored and complete Beziers aren't sealed, Step 2 merges `{C[58], C[59], C[60]}` and emits `{GE 108, AI 403} × {AI 407, AI 408}` = 4 edges (2 TP, **2 FP**: `GE 108 -> AI 408`, `AI 403 -> AI 407`). Identical 0.27–1.37 pt interior crossings drag `C[18]` (`MT 112->MT 211`), `C[28]` (`CS 201->CS 203`), `C[37]`/`C[38]` (`AI 204->AI 304/DS 301`), and `C[50]` (`AI 304->CAP 301`) into `COMP 41`.

**Worked Example 3 — Why Pure Unordered Geometry Alone Is Fundamentally Ambiguous on 9 of 10 Skip-Ahead Routes:**
- Even with zero bugs, `R0` (`AI 101 -> AI 202`, `P#299..303`) and `R3` (`MT 111 -> AI 205`, `P#327..331`) share the **exact corner `(172.8, 430.0)`** and **coincide pixel-for-pixel** along `V(x=172.8, y=430.0..682.9)` and `H(y=430.0, x=172.8..313.6)`. Likewise `R2`/`R8` share `(313.6, 458.0)`, `R3`/`R6` share `(454.5, 430.0)`, `R4`/`R6` share `(447.5, 682.9)-(454.5, 682.9)`, and `R4`/`R7` share `(595.3, 444.0)`.
- **Key consequence:** If PDF content-stream order is available (normal born-digital PDFs), Layer 1 recovers all 10 skip-ahead routes uniquely (**38/38**). If stream order is scrambled or absent (e.g., sorted-by-orientation export or rasterization), those overlapping channels form a genuinely unidentifiable `M×N` bus and a high-precision extractor **must abstain** on them (**29/38, 0 FP**) rather than hallucinate edges.

---

## 3. The Algorithm: Two-Layer Style-Aware Stream + Junction Graph Extractor

### 3.1 Data Structures (Extensions to `src/voice_agent/rag/pdf_diagram.py`)

```python
@dataclass(frozen=True)
class _PathStyle:
    is_thin_rect: bool = False
    is_dashed: bool = False          # FPDFPageObj_GetDashCount(obj.raw) > 0
    stroke_width: float = 0.0        # FPDFPageObj_GetStrokeWidth(obj.raw)
    color_rgb: tuple[int, int, int] | None = None  # stroke RGB (or fill RGB if thin_rect)

# Extend _Subpath, _RawConnector, _Connector with:
#   style: _PathStyle = _PathStyle()
#   has_bezier: bool = False
#   stream_start: int = -1, stream_end: int = -1  (on _RawConnector)
#
# Extend PageDiagram with optional, backwards-compatible telemetry fields:
#   ambiguous_components: int = 0
#   unresolved_connectors: int = 0
```

Also fix `_extract_path_subpaths` (L508): a 2-vertex open stroked segment (such as the 1 pt vertical lower-chair stubs `P#064, 073, 102...` in `UAI_Org_Chart.pdf`) must **never** be marked `is_closed=True` by `endpoint_gap <= 1.5`:
```python
is_closed = last_close or (len(raw_vertices) >= 3 and endpoint_gap <= 1.5)
```

### 3.2 Style Compatibility Predicate

Two connector segments `a, b` may only stitch, merge, elbow-chain, or join at a junction when `_styles_compatible(a.style, b.style)` is `True`:
- `a.is_thin_rect == b.is_thin_rect` AND `a.is_dashed == b.is_dashed`
- If both have `stroke_width > 0`: `abs(sw_a - sw_b) <= max(1.0, 0.5 * min(sw_a, sw_b))`
- If both have `color_rgb`: `max(|r_a-r_b|, |g_a-g_b|, |b_a-b_b|) <= 40`

### 3.3 Pipeline Pseudocode (Mapped to `pdf_diagram.py` Helpers)

```text
FUNCTION _extract_page_diagram(page, page_num, raw, snap_tolerance):
  1. Scan page.get_objects() with monotonic stream_idx:
     - Extract _TextPiece objects and _Subpath objects with _PathStyle.
     - Collect small filled circular/square dots (2..7 pt, aspect <= 1.4) as junction_dots
       (in addition to arrowheads and pointer_markers).
     - Classify thin-rect connectors, stroked lines/polylines/Beziers, boxes, arrowheads.
     - Filter table rules/borders via _is_table_rule_or_border (unchanged).

  2. LAYER 1 — _stitch_stream_polylines(filtered_connectors, deduped_boxes):
     For consecutive segments (cur, seg) in stream order:
       If NOT cur.is_thin_rect AND NOT seg.is_thin_rect
          AND NOT cur.has_bezier AND NOT seg.has_bezier
          AND seg.stream_start == cur.stream_end + 1      # contiguous; no intervening arrow/box
          AND _styles_compatible(cur.style, seg.style)
          AND dist(cur.pts[-1], seg.pts[0]) <= 0.75       # directed end->start continuity
          AND NOT _point_inside_any_box(cur.pts[-1], deduped_boxes, margin=-1.5)
          AND cos_angle(cur_last_vec, seg_first_vec) > -0.98:  # forbid 180-deg foldback
         Append seg.pts[1:] to cur; update stream_end = seg.stream_end.
       Else:
         Emit cur; start new cur = seg.

  3. SAFE COLLINEAR MERGE — _merge_collinear_connectors(stitched, deduped_boxes):
     Require _styles_compatible(a.style, b.style) AND NOT has_bezier.
     CRITICAL FIX: Require -overlap_tol <= gap <= long_tol
       where overlap_tol = max(2.5, 0.5*(a.thickness + b.thickness) + 1.0).
       NEVER merge deeply overlapping segments (gap < -overlap_tol)!
     Always check _has_transverse_connector_at_junction (style-filtered) at join point.

  4. SAFE ELBOW CHAINING — _chain_elbow_connectors(merged, deduped_boxes):
     Only chain non-Bezier, style-compatible degree-2 corners outside boxes.

  5. _build_connectors(chained, arrowheads, snap_tolerance): unchanged arrow attachment.

  6. LAYER 2 — _resolve_edges_and_nodes(box_nodes, unboxed, connectors, tol, markers, junction_dots):
     a) Snap endpoints (base tol, then Ticket 409 stub/marker fallback on non-junction ends).
     b) SEAL ATOMIC DIRECT CONNECTORS:
        For each connector c with s0 != None, s1 != None, s0 != s1, not _crosses_intermediate_node:
          If c has NO arrowhead AND an unsnapped same-style segment T-junctions on c's interior:
            Defer c to unresolved_idxs (handles arrowless T-bar if bus+drops were stitched).
          Else:
            SEAL c -> emit direct edge (respecting start_arrow / end_arrow / bidirectional).
            If singly directed, record (c, src_id, dst_id) in sealed_directed_trunks.
        All other connectors (s0 is None or s1 is None) enter unresolved_idxs.

     c) BUILD STYLE-PARTITIONED JUNCTION GRAPH over unresolved_idxs ONLY:
        Connect unresolved pair (ci, cj) iff _styles_compatible(ci.style, cj.style) AND:
          (i)   An UNSNAPPED endpoint of one touches the other within jtol, PROVIDED that if
                it hits an endpoint of the other, that other endpoint is ALSO unsnapped
                (NEVER weld connectors at a shared node port!); OR
          (ii)  Thin-rect orthogonal T-junction: one rect terminates near the other's interior
                (min(|y-y_lo|, |y-y_hi|) <= end_tol) — NEVER a pure 4-way X-crossing!; OR
          (iii) Explicit junction dot in junction_dots lies within 3.5 pt of BOTH ci and cj
                (dotted 4-way X-crossing).

     d) RESOLVE EACH CONNECTED COMPONENT C OF THE JUNCTION GRAPH:
        Collect src_map (snapped endpoints WITHOUT arrowhead) and dst_map (snapped WITH arrowhead)
        SEPARATELY (never overwrite src with dst). Collect free_unsnapped_pts.
        - UPSTREAM TRUNK TAP (for half-bus branches like UAI_Org_Chart lower-right chairs):
          If src_map is empty AND dst_map is non-empty:
            Find all sealed_directed_trunks t (same style) where a free_unsnapped_pt lies on
            t's interior (and > 4 pt from t's arrowhead tip).
            If all matched trunks have ONE unique source node id: add it to src_map.
        - UNAMBIGUOUS RESOLUTION RULES:
          * |src| == 1 and |dst| >= 1  -> emit src -> d for all d in dst  (1-to-1 / 1-to-N fan-out)
          * |src| >= 2 and |dst| == 1  -> emit s -> dst for all s in src  (M-to-1 fan-in merge)
          * |src| >= 2 and |dst| >= 2  -> AMBIGUOUS M×N BUS: emit NOTHING; ambiguous_components += 1
          * |dst| == 0 and |src| == 2  -> emit undirected (n0, n1) (Step 3 orients if org tree)
          * |dst| == 0 and |src| >= 3  -> if unique strictly-above top parent w/ vertical attach:
                                            emit parent -> child_i (arrowless org T-bar)
                                          else: AMBIGUOUS: emit NOTHING; ambiguous_components += 1

     e) Step 3: Apply vertical top-down org-chart directionality on arrowless edges (unchanged).
```

### 3.4 Edge Routing Through Other Boxes & Ambiguity Handling

- `_crosses_intermediate_node` (L1344–1368) currently skips polylines (`if len(pts) != 2: return False`). Keep that behavior for multi-segment orthogonal connectors (which intentionally route *around* boxes; an org-chart stem may also pass behind a sibling row), and apply shrunk-interior crossing rejection to straight 2-point connectors and sampled Bezier curves when a straight connector cuts straight across an unrelated box's interior (>45% of box height/width).
- **When geometry is ambiguous:** Emit **zero** edges for that component, keep all unambiguous direct/bus edges on the page, and increment `ambiguous_components`. Never guess a pairing or emit a Cartesian product.

---

## 4. Validation, Self-Check, and Code-Level Confidence Rules

### 4.1 Offline Self-Check Against `curriculum-text.txt` (Zero Held-Out Peeking)

Parse ground-truth directed edges $E_{\text{GT}}$ from `docs/research/flowchart-data/curriculum-text.txt` by matching semester table rows `^([A-Z]{2,3} \d{3})\s+.+?\s+(\d)\s+(.+)$` (stopping before `Appendix A`) and extracting every course code `[A-Z]{2,3} \d{3}` in column 4 (`Pre-requisite(s)`). This yields **38 directed prerequisite edges** (e.g. `AI 202 -> AI 203`, `AI 203 -> AI 301`, `MT 111 -> AI 205`; non-course prerequisites like `Senior standing` and `>= 120 units earned` are excluded). Map each extracted `DiagramNode.label` to its leading course code, form $E_{\text{pred}}$, and compute:

$$P = \frac{|E_{\text{pred}} \cap E_{\text{GT}}|}{|E_{\text{pred}}|}, \quad R = \frac{|E_{\text{pred}} \cap E_{\text{GT}}|}{|E_{\text{GT}}|}, \quad F_1 = \frac{2PR}{P+R}$$

### 4.2 Measured Results on Real PDFs & Synthetic Stress Suite

| Test / Real PDF | Extractor Variant | Nodes | Edges | TP | FP | FN | Precision | Recall | F1 | Amb. Comps | `to_text()` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Flowchart p.2 | **Current `pdf_diagram.py`** | 51 | 82 | 20 | **62** | 18 | **0.2439** | 0.5263 | 0.3333 | — | 83 lines (poisoned) |
| Flowchart p.2 | **Prototype (FULL: L1+L2)** | 51 | **38** | **38** | **0** | **0** | **1.0000** | **1.0000** | **1.0000** | 0 | 39 lines (exact) |
| Flowchart p.2 | **Prototype (L2 only / shuffled)** | 51 | **29** | **29** | **0** | 9 | **1.0000** | **0.7632** | **0.8657** | 1 | 30 lines (high-P) |
| Flowchart p.1 | Prototype (FULL) | 16 | 3 | — | — | — | — | — | — | 0 | `""` (gated) |
| `UAI_Org_Chart.pdf` | Current `pdf_diagram.py` | 22 | 21 | 21 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 | — | 22 lines |
| `UAI_Org_Chart.pdf` | **Prototype (FULL)** | 22 | **21** | **21** | **0** | **0** | **1.0000** | **1.0000** | **1.0000** | 0 | 22 lines |
| `UAI_Org_Chart.pdf` | **Prototype (L2 only / shuffled)** | 22 | **21** | **21** | **0** | **0** | **1.0000** | **1.0000** | **1.0000** | 0 | 22 lines |
| `Curriculum.pdf` (7 pp) | **Prototype (FULL)** | — | — | — | — | — | — | — | — | 0 | **0 pages emitted** |
| `tests/test_pdf_diagram_391.py` | **Prototype (FULL)** | — | — | — | — | — | — | — | — | — | **19/19 PASS (0.62s)** |
| 6 Adversarial Synthetic PDFs | **Prototype (FULL)** | — | — | — | — | — | — | — | — | — | **6/6 PASS** |

### 4.3 Code-Level Confidence Rules & Acceptance Thresholds

1. **Acceptance thresholds (CI / orchestrator self-check):**
   - **Edge Precision $\ge 0.95$** (hard release gate; prototype achieves **1.000** even when stream-shuffled!).
   - **Edge Recall $\ge 0.90$** on normal born-digital flowcharts (prototype: **1.000**), and **$\ge 0.70$** with **Precision $\ge 0.98$** under adversarial stream-shuffling (prototype: R=0.763, P=1.000).
   - **Org chart:** 22/22 nodes, 21/21 directed edges (exact match).
   - **Table PDFs:** **0** diagram blocks emitted (0% false-trigger rate).
2. **Runtime code-level emission gates in `PageDiagram.to_text()`:**
   - Keep existing gates (`len(nodes) >= 4`, `len(edges) >= 3`, `len(edges) >= 0.5 * len(nodes)`, `>= 40%` directed or connected undirected `>= 8` edges over `>= 60%` nodes).
   - **Add ambiguity suppression gate:** define `ambiguity_ratio = ambiguous_components / max(1, len(edges) + ambiguous_components)`.
     - If `ambiguity_ratio == 0.0`: emit full `Diagram connections (page N)` block (high confidence).
     - If `0 < ambiguity_ratio <= 0.25`: emit ONLY the unambiguous (sealed direct + unambiguous 1-to-$N$/$M$-to-1) edges, prefixed with a partial-extraction note: `Diagram connections (page N, partial: K ambiguous shared-bus group(s) omitted)`.
     - If `ambiguity_ratio > 0.25` (or `max_out_degree > 0.5 * len(nodes)` when `len(nodes) >= 12` and `bus_edges_count > direct_edges_count` — a structural sanity check against undetected bus collapse): **suppress the entire diagram block** (`return ""`) so the agent falls back to text/tables or abstains rather than answering from corrupted edges.

---

## 5. Generalization Across Diagram Families & Document-AI Landscape

### 5.1 Generic Geometric Principles

Every diagram family reduces to six format-independent invariants:
1. **Style partitioning before topology:** Different dash patterns, colors, stroke widths, or draw modes never fuse at a crossing.
2. **Preserve authored grouping when present:** PDF content-stream contiguity, OOXML `<a:stCxn>`/`<a:endCxn>` shape IDs, and SVG `<path>`/`<g>` grouping encode edge identity that vanishes once flattened into an unordered segment bag.
3. **Planarization with Crossing $\neq$ Junction:** 4-way X-crossings pass straight through unless marked by a junction dot or jump-arc/bridge; only 3-way T-junctions and L-corners connect.
4. **Node ports are terminals, not bus junctions:** Multiple connectors sharing a box anchor point never merge each other.
5. **Arrowhead & marker orientation:** Closed triangles, open 3-vertex chevrons, 2-segment split chevrons, and filled circles/diamonds at tips fix direction; bidirectional markers emit both `(u->v)` and `(v->u)`.
6. **Abstain-by-default on $M \times N$ ambiguity:** Only 1-to-1, 1-to-$N$, $M$-to-1, or strictly-ordered arrowless trees are identifiable without edge labels/stream order.

### 5.2 Failure Modes & Remedies by Diagram Family and File Format

| Family / Format | Representation | Primary Failure Modes | General Remedy |
|---|---|---|---|
| **Org charts (elbow / T-bar / thin-rect)** | Stroked lines or thin filled rects; often arrowless or tiny 1-pt stubs | Stem+drop merged across bus; sibling boxes chained through bus; 7–10 pt top-stub gap | Preserve 2-vertex short stubs (`is_closed` fix); thin-rect T-junction vs X-crossing; upstream trunk tap; Ticket 409 stub/marker fallback |
| **Course / curriculum flowcharts** | Beziers + multi-segment orthogonal skip-ahead routes in shared gutters | Collinear overlap welding; gutter crossings touching Bezier interiors; shared-port cancellation | Layer 1 stream stitching + style partitioning + no negative-gap overlap welding + sealed atomic edges + abstain on `M×N` |
| **Swimlane flowcharts & BPMN** | Large lane rectangles enclosing smaller task boxes + decision diamonds + edge labels (`Yes`/`No`) | Lane frame treated as a giant node box swallowing all tasks; diamond (`n=4`, rotated) rejected by `_is_box_candidate` (`area = 0.5*w*h < 0.72*w*h`); edge labels become orphan unboxed nodes | Container suppression in `_deduplicate_boxes` (already drops `>25%` page area boxes containing `>=2` boxes — lower threshold to `>=2` contained boxes regardless of `25%` for narrow lanes); allow convex 4-vertex diamonds (`area >= 0.45*w*h`); attach short text near connector midpoints as `edge.label` |
| **Network / architecture diagrams** | Diagonal lines, bidirectional arrows, dashed control-plane vs solid data-plane, icons/circles | Non-axis-aligned collinear merging; circular/icon nodes missed (`area ≈ 0.785*w*h` passes, complex icons fail); crossing mesh lines | Style partitioning separates dashed/solid & colored planes; circle/icon clustering via nearby label + incident connector clustering; X-crossing non-junction rule |
| **Open chevron / split arrowheads** | Two separate stroked lines forming `>` at tip instead of 1 closed triangle | `_is_arrowhead` only catches single-subpath 3-vertex chevrons; split 2-segment chevrons enter `raw_connectors` | Pre-pass pairing two short (`2..10 pt`) diagonal stroked segments meeting at a sharp angle (`30°–110°`) on a connector tip into a synthetic chevron arrowhead |
| **DOCX / PPTX (OOXML DrawingML)** | `<p:cxnSp>` / `<wps:wsp>` with explicit `<a:stCxn id="..." idx="..."/>` and `<a:endCxn id="..." idx="..."/>` + `<a:tailEnd>`/`<a:headEnd>` | Flattening PPTX/DOCX to PDF throws away exact topological IDs; floating unglued connectors omit `stCxn`/`endCxn` | Parse OOXML directly before PDF fallback: resolve `stCxn.id -> endCxn.id` deterministically (100% precision for glued connectors); fall back to 2D geometry (`<a:xfrm>`) only for unglued connectors |
| **SVG diagrams** | `<path>`, `<polyline>`, `<line>` with `marker-end="url(#arrow)"` | Markers defined in `<defs>` rather than inline triangle paths; CSS classes encode dash/color | Parse `marker-start`/`marker-end` attributes directly for directionality; map `<path>` d-strings into the same `_RawConnector` + `_PathStyle` pipeline |
| **Raster-only / scanned PDFs** | Embedded bitmap (`FPDF_PAGEOBJ_IMAGE`), zero vector paths | Vector extractor sees 0 paths and emits nothing | Keep strictly gated outside `pdf_diagram.py` (separate vision ticket): detect image-dominant pages and route to a VLM diagram-to-Mermaid/JSON parser with critic/consistency check (abstain if uncertain) |

### 5.3 What Production Document-AI Systems & Research Do

- **Production PDF parsers (Docling, MinerU, Unstructured, Marker):** None of these mainstream pipelines perform deterministic PDF vector-path graph extraction to recover flowchart edges. Instead, they segment figures/pictures via layout models and either save them as image assets (MinerU, Marker) or pass cropped figure bitmaps to a downstream VLM for captioning/description (Docling with GraniteDocling; Unstructured `hi_res` + VLM) [S1–S4, UNVERIFIED — search summaries only]. That makes ME4's deterministic zero-LLM vector extractor in `pdf_diagram.py` unusually fast and exact for born-digital PDFs, provided it avoids geometric hallucination.
- **Classical CV & Keypoint Diagram Parsers (Arrow R-CNN):** For raster/handwritten flowcharts, Arrow R-CNN adapts Faster R-CNN with high-IoU arrow NMS (~0.80) and arrow head/tail keypoint estimation to build explicit graph topologies, reporting **Node/Edge Precision, Edge Recall, and Graph Edit Distance (GED)** rather than box mAP alone [S5, UNVERIFIED — search summary only].
- **OCR-Free VLM Benchmarks & Graph Extraction (FlowVQA, FlowLearn, TextFlow):** Recent benchmarks (`FlowVQA`, `FlowLearn`) test spatial path-following and Mermaid-graph generation from flowchart images; approaches like *TextFlow* and dual-stage verification prompting translate diagrams into an intermediate structured graph (Mermaid/edge list) before QA reasoning, validating structural constraints before answering [S6–S7, UNVERIFIED — search summaries only].
- **OOXML Specification (ECMA-376):** DrawingML explicitly models glued connectors via `<cxnSp>` containing `<cNvCxnSpPr><a:stCxn id="..." idx="..."/><a:endCxn id="..." idx="..."/></cNvCxnSpPr>`, giving exact graph edges without geometric inference whenever native PPTX/DOCX XML is available [S8, UNVERIFIED — search summary only].

---

## 6. Ranked Implementation Plan (Headless-Agent Tickets)

Designed so a headless coding agent (no shell, no pytest/ruff) can implement cleanly with Ruff-clean code (`<= 100` chars, sorted imports, `from __future__ import annotations`).

### Ticket 411-A (P0 — Core Fix: Style-Aware Stream Stitching + Safe Junction Graph + Abstain)
- **Files:** `src/voice_agent/rag/pdf_diagram.py`, `tests/test_pdf_diagram_391.py`
- **Functions to add/edit in `pdf_diagram.py`:**
  1. Add `_PathStyle`, `_extract_path_style(obj, raw, *, is_thin_rect)`, `_styles_compatible(a, b)`; add `style`, `has_bezier`, `stream_start`, `stream_end` fields to `_Subpath`/`_RawConnector`/`_Connector`.
  2. Fix `_extract_path_subpaths` L508: `is_closed = last_close or (len(raw_vertices) >= 3 and endpoint_gap <= 1.5)`.
  3. Add `_stitch_stream_polylines(segments, boxes)` and call it before `_merge_collinear_connectors` in `_extract_page_diagram`.
  4. Update `_try_merge_collinear_pair`: check `_styles_compatible`, reject deep overlaps (`gap < -max(2.5, 0.5*(a.thickness+b.thickness)+1.0)`), and filter `_has_transverse_connector_at_junction` by style.
  5. Update `_chain_elbow_connectors`: skip `has_bezier` and enforce `_styles_compatible`.
  6. Update `_resolve_edges_and_nodes`: (a) seal complete 2-ended connectors (deferring only arrowless ones with an interior unsnapped same-style T-junction); (b) run Step 2 over unresolved connectors only with `_styles_compatible`, shared-port exclusion, thin-rect T-junction vs plain X-crossing distinction (`_is_orthogonal_t_junction`), explicit junction-dot crossing (`_dotted_segment_crossing`), and upstream trunk tap onto `sealed_directed_trunks`; (c) store `src_map` and `dst_map` separately; (d) emit only `|src|==1` or `|dst|==1` (or top-down arrowless tree); **abstain** when `|src|>=2 and |dst|>=2` and track `ambiguous_components`.
- **Offline synthetic PDF tests to add (`tests/test_pdf_diagram_391.py`):**
  1. `test_shared_gutter_dashed_skip_ahead_routes_no_bus_collapse` (2 solid Beziers + 2 overlapping dashed 5-segment routes sharing a gutter and bottom lane -> exact 4 edges, 0 FP).
  2. `test_x_crossing_without_junction_dot_does_not_merge` (horizontal `A->B` crosses vertical `C->D` -> exact 2 edges; plus variant WITH a 4×4 junction dot).
  3. `test_diamond_merge_fan_in_bus` (`A, B -> C` via shared merge bus -> exact 2 directed edges).
  4. `test_ambiguous_two_by_two_shared_bus_abstains` (2 sources into 1 trunk, 2 arrowed drops out -> **0 edges**, `ambiguous_components == 1`).
  5. `test_bidirectional_arrowheads_emit_both_directions` (`A <-> B` -> 2 directed edges).
  6. `test_dashed_corner_near_solid_bezier_does_not_merge` (mirrors `C[58]/C[59]/C[60]` 0.8 pt proximity -> exact 2 edges).
- **Non-goals:** No edits to `convert.py`, `readers.py`, `docindex.py`, OCR, or raster diagrams; no new dependencies.
- **Orchestrator verification:** Run `pytest tests/test_pdf_diagram_391.py`, `ruff check`, and self-check script on the 3 real PDFs: verify Flowchart p2 **P >= 0.95, R >= 0.90** (expected **38/38**), Org Chart **22 nodes / 21 directed edges**, Curriculum **0 diagram pages**, Flowchart p1 **`to_text() == ""`**.

### Ticket 411-B (P1 — Confidence Gating & Partial-Emission Header)
- **Files:** `src/voice_agent/rag/pdf_diagram.py`, `tests/test_pdf_diagram_391.py`
- **Functions:** Add `ambiguous_components: int = 0` and `unresolved_connectors: int = 0` to `PageDiagram`. Update `PageDiagram.to_text()` with the ambiguity ratio gate (`> 0.25` -> `""`; `0 < r <= 0.25` -> partial heading) and fan-out sanity guard (`max_out_degree > 0.5 * len(nodes)` on bus-dominated pages with `len(nodes) >= 12`).
- **Offline tests:** High-ambiguity page suppresses `to_text()`; partial-ambiguity page keeps unambiguous edges with partial heading.
- **Orchestrator verification:** Confirm zero regressions on all 3 real PDFs and verify stream-shuffled Flowchart p2 emits 29 high-precision edges (`P=1.000`) with the partial heading.

### Ticket 411-C (P2 — Generalization: Diamonds, Split Chevrons, Edge Labels, & OOXML Connectors)
- **Files:** `src/voice_agent/rag/pdf_diagram.py` (swimlane/diamond/chevron/edge-label support), `src/voice_agent/rag/convert.py` (optional PPTX/DOCX DrawingML `<cxnSp>` extractor behind same `VOICE_AGENT_RAG_PDF_DIAGRAM` or new flag).
- **Offline tests:** Diamond decision node (`Yes`/`No` edge labels), split 2-segment open chevron arrowhead, synthetic PPTX XML with `<a:stCxn>`/`<a:endCxn>`.

---

## 7. Quality-First Agent Routing Proposal

Confident wrong edges poison RAG answers more severely than abstention. Even after Ticket 411-A achieves `P=1.000` on the course flowchart, the retrieval/reader layer (`src/voice_agent/rag/readers.py`, `docindex.py`, `file_cards.py`) should apply a **source-authority hierarchy**:

| Question Type | Primary Source | Secondary / Fallback | Abstain Rule & Required Basis Phrase |
|---|---|---|---|
| **Course prerequisites, credits, policies, numeric/tabular facts** (e.g., *"What comes before Deep Learning Fundamentals?"*) | **Structured table text** (e.g., `BS_Applied_Intelligence_Curriculum.pdf` table rows) whenever indexed in the corpus | High-confidence `Diagram connections (page N)` block (only if no table exists, or to cross-verify) | If diagram & table disagree, prefer table and note discrepancy; if neither has the course or diagram block is suppressed, abstain. Cite: **`"Per the curriculum table, ..."`** (or **`"Per the course flowchart (page 2), ..."`** if table absent). |
| **Visual hierarchy / reporting structure** (e.g., *"Which dean does Dr. Yusuf Ramos report to?"*) | **`Diagram connections (page N)`** from `UAI_Org_Chart.pdf` (no equivalent prose table exists) | Prose / directory text if present | Only answer when a directed edge `Parent -> Child` exists in `Diagram connections`; never infer hierarchy from raw reading-order proximity of unlinked box labels. Cite: **`"Per the organizational chart (page 1), ..."`**. |
| **Multi-hop path / reachability queries** (e.g., *"What is the full prerequisite chain to AI 406?"*) | **Table text** (build chain from prerequisite column) cross-checked with **full (non-partial) diagram block** | Full diagram block alone if table absent | If diagram header states `partial: K ambiguous ... omitted` and no table exists, **abstain on completeness claims** (*"The flowchart has ambiguous shared connectors; I can only confirm..."*). Cite: **`"Per the curriculum table / flowchart, ..."`**. |
| **Raster-only / suppressed diagrams** | Prose/captions if available | — | **Abstain explicitly** (*"That diagram could not be reliably parsed into connections."*). Never guess from scattered box text. |

**Lightweight implementation hook (no architecture rewrite):**
- Emit an explicit trust tag in the diagram header (`Diagram connections (page N)` for clean full extraction vs `Diagram connections (page N, partial: ...)` for partial).
- In the document-reader system prompt, add one explicit precedence rule: *"When both a structured table (e.g., curriculum/prerequisite table) and a `Diagram connections` block cover the same relation, treat the table as primary authority; always state the source (`per the curriculum table` / `per the flowchart` / `per the org chart`). If a `Diagram connections` block is marked `partial`, do not claim a list of connections is exhaustive."*

---

## 8. Sources

- **Direct repository & PDF measurements (VERIFIED — primary files read & executed 2026-12-04):**
  - `src/voice_agent/rag/pdf_diagram.py`, `src/voice_agent/rag/convert.py`, `tests/test_pdf_diagram_391.py`, `docs/tickets/391-pdf-diagram.md`, `docs/tickets/409-diagram-reach.md`
  - `docs/research/flowchart-data/flowchart-structure-dump.txt`, `current-extraction.txt`, `curriculum-text.txt`
  - Real PDFs inspected via `pypdfium2`: `/tmp/claude-1077000508/zipin/me4/{BS_Applied_Intelligence_Course_Flowchart.pdf, UAI_Org_Chart.pdf, BS_Applied_Intelligence_Curriculum.pdf}`
- **External literature & specs (UNVERIFIED — cited from `search_web` summaries on 2026-12-04; primary pages not fetched):**
  - **[S1]** IBM Research, *Docling Technical Report* (`https://arxiv.org/abs/2408.09869`, 2024; `https://arxiv.org/abs/2501.17887`, 2025) — layout segmentation + VLM picture description (GraniteDocling). [UNVERIFIED]
  - **[S2]** OpenDataLab, *MinerU: An Open-Source Solution for Precise Document Content Extraction* (`https://arxiv.org/abs/2409.18839`, 2024; MinerU2.5 `https://arxiv.org/abs/2509.22186`, 2025) — layout detection isolating figures/captions for VLM pipelines. [UNVERIFIED]
  - **[S3]** Unstructured (`hi_res` `partition_pdf`) & Datalab Marker (Surya) — figure-region extraction delegating diagram semantics to VLMs. [UNVERIFIED, search summary 2026-12-04]
  - **[S4]** *Arrow R-CNN for Flowchart Recognition* (Schaefer et al., ResearchGate/Semantic Scholar) — high-IoU (~0.80) arrow NMS, endpoint keypoints, Edge Precision/Recall & Graph Edit Distance evaluation. [UNVERIFIED, search summary 2026-12-04]
  - **[S5]** *FlowVQA: Mapping Multimodal Logic in Visual Question Answering with Flowcharts* (`https://arxiv.org/abs/2406.19237`, 2024) & *FlowLearn* (UIC) — flowchart path-following VQA and Mermaid-code benchmarks. [UNVERIFIED]
  - **[S6]** *TextFlow* / *Flowchart2Mermaid* / *Arrow-Guided VLM* (`https://arxiv.org/abs/2505.06830`, 2025) — intermediate structured graph representation (Mermaid) + dual-stage verification prompting. [UNVERIFIED]
  - **[S7]** ECMA-376 / ISO/IEC 29500 Office Open XML DrawingML (`<cxnSp>`, `<cNvCxnSpPr>`, `<a:stCxn>`, `<a:endCxn>`), Microsoft Learn / OpenXML docs. [UNVERIFIED, search summary 2026-12-04]

---

## Appendix A: Compact Runnable Prototype & Measured Real-PDF Verification

The full runnable prototype lives at `.scratch/neon-411-work/proto_diagram.py` (with benchmark harness `.scratch/neon-411-work/eval_proto.py` and existing-test runner `.scratch/neon-411-work/run_existing_tests.py`). Below are its core replacement helpers (~115 lines) that drop directly into `src/voice_agent/rag/pdf_diagram.py`:

```python
@dataclass(frozen=True)
class PathStyle:
    is_thin_rect: bool = False
    is_dashed: bool = False
    stroke_width: float = 0.0
    color_rgb: tuple[int, int, int] | None = None

def _styles_compatible(a: PathStyle, b: PathStyle) -> bool:
    if a.is_thin_rect != b.is_thin_rect or a.is_dashed != b.is_dashed:
        return False
    if a.stroke_width > 0 and b.stroke_width > 0:
        if abs(a.stroke_width - b.stroke_width) > max(1.0, 0.5 * min(a.stroke_width, b.stroke_width)):
            return False
    if a.color_rgb and b.color_rgb:
        if max(abs(x - y) for x, y in zip(a.color_rgb, b.color_rgb, strict=True)) > 40:
            return False
    return True

def _stitch_stream_polylines(segments: list[RawConnEx], boxes: list[BBox]) -> list[RawConnEx]:
    """Layer 1: stitch contiguous stream-order stroked segments (end == next_start <= 0.75 pt)."""
    out: list[RawConnEx] = []
    cur: RawConnEx | None = None
    for seg in segments:
        can_extend = False
        if (
            cur is not None and not cur.style.is_thin_rect and not seg.style.is_thin_rect
            and not cur.has_bezier and not seg.has_bezier
            and seg.stream_start == cur.stream_end + 1
            and _styles_compatible(cur.style, seg.style)
        ):
            p_end, p_next = cur.pts[-1], seg.pts[0]
            if (
                math.hypot(p_end[0] - p_next[0], p_end[1] - p_next[1]) <= 0.75
                and not _point_inside_any_box(p_end, boxes, margin=-1.5)
            ):
                v1 = (cur.pts[-1][0] - cur.pts[-2][0], cur.pts[-1][1] - cur.pts[-2][1])
                v2 = (seg.pts[1][0] - seg.pts[0][0], seg.pts[1][1] - seg.pts[0][1])
                l1, l2 = math.hypot(*v1), math.hypot(*v2)
                can_extend = l1 > 1e-4 and l2 > 1e-4 and (v1[0]*v2[0] + v1[1]*v2[1]) / (l1*l2) > -0.98
        if can_extend and cur is not None:
            pts = list(cur.pts) + list(seg.pts[1:])
            cur = RawConnEx(pts, _points_bbox(pts), cur.seg_bboxes + seg.seg_bboxes,
                            max(cur.thickness, seg.thickness), cur.style, False,
                            cur.stream_start, seg.stream_end)
        else:
            if cur is not None:
                out.append(cur)
            cur = seg
    if cur is not None:
        out.append(cur)
    return out

# Core Step 2 resolution (excerpt): separate src/dst, upstream trunk tap, abstain on M×N.
def _resolve_component(comp_local, unresolved_idxs, connectors, snaps, end_touches,
                       sealed_directed_trunks, targets):
    src_map, dst_map, free_pts = {}, {}, []
    for l_idx in comp_local:
        c = connectors[unresolved_idxs[l_idx]]
        s0, s1 = snaps[unresolved_idxs[l_idx]]
        st, et = end_touches[l_idx]
        for end_i, sid, arr, pt, vec, touched in (
            (0, s0, c.start_arrow, c.start, c.start_vec, st),
            (1, s1, c.end_arrow, c.end, c.end_vec, et),
        ):
            if sid is not None:
                (dst_map if arr is not None else src_map).setdefault(sid, (pt, vec))
            elif not touched:
                free_pts.append((pt, c))
    # Upstream trunk tap (e.g., UAI_Org_Chart lower-right chairs tapping Dean's stem)
    if not src_map and dst_map and free_pts:
        matched = {}
        for pt_u, cu in free_pts:
            for t_idx, t_src, _ in sealed_directed_trunks:
                ct = connectors[t_idx]
                if not _styles_compatible(cu.style, ct.style):
                    continue
                hit, _, end_t = _point_touches_connector(
                    pt_u, cu.thickness, cu.seg_bboxes, ct.pts, ct.thickness, ct.seg_bboxes)
                arr_pt = ct.start if ct.start_arrow is not None else ct.end
                if hit and end_t is None and math.hypot(pt_u[0]-arr_pt[0], pt_u[1]-arr_pt[1]) > 4.0:
                    matched.setdefault(t_src, (ct.start, ct.start_vec))
        if len(matched) == 1:
            src_map.update(matched)
    # Unambiguous emission rules (NEVER emit |src|>=2 x |dst|>=2 Cartesian product!)
    edges, ambiguous = [], 0
    if dst_map and src_map:
        if len(src_map) == 1:
            sid, (_, sv) = next(iter(src_map.items()))
            edges = [(sid, did, True, sv, dv) for did, (_, dv) in dst_map.items() if sid != did]
        elif len(dst_map) == 1:
            did, (_, dv) = next(iter(dst_map.items()))
            edges = [(sid, did, True, sv, dv) for sid, (_, sv) in src_map.items() if sid != did]
        else:
            ambiguous = 1  # Abstain!
    elif not dst_map and len(src_map) == 2:
        (n0, (_, v0)), (n1, (_, v1)) = list(src_map.items())
        if n0 != n1:
            edges = [(n0, n1, False, v0, v1)]
    elif not dst_map and len(src_map) >= 3:
        ordered = sorted(src_map.items(), key=lambda it: -_bbox_center(targets[it[0]][1])[1])
        pid, (_, pv) = ordered[0]
        pb, kids = targets[pid][1], ordered[1:]
        if all(_is_strictly_above(pb, targets[c][1]) and _bbox_center(pb)[1] > _bbox_center(targets[c][1])[1] for c, _ in kids):
            edges = [(pid, c, False, pv, cv) for c, (_, cv) in kids if c != pid]
        else:
            ambiguous = 1
    return edges, ambiguous
```

**Repro command (verified 2026-12-04):**
```bash
/home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python -I .scratch/neon-411-work/eval_proto.py
# Flowchart p2 (FULL):     TP=38 FP=0 FN=0 | P=1.0000 R=1.0000 F1=1.0000 | amb_comps=0
# Flowchart p2 (L2 only):  TP=29 FP=0 FN=9 | P=1.0000 R=0.7632 F1=0.8657 | amb_comps=1
# UAI_Org_Chart (FULL/L2): 22 nodes, 21 directed edges (exact baseline match)
# Curriculum (7 pages):    0 pages emitted | 6/6 adversarial synthetic tests PASS
/home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python -I .scratch/neon-411-work/run_existing_tests.py
# tests/test_pdf_diagram_391.py: 19 passed in 0.62s
```
