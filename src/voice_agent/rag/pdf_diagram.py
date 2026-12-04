"""Deterministic vector-diagram extraction from PDF pages (ticket 391).

Extracts nodes (boxes containing text, plus unboxed text blocks touched by
connectors) and edges (snapped connectors with optional arrowheads or vertical
org-chart directionality) directly from ``pypdfium2`` page objects. Zero LLM
calls, zero network access, and zero new dependencies.
"""

from __future__ import annotations

import contextlib
import ctypes
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any

DIAGRAM_ENV = "VOICE_AGENT_RAG_PDF_DIAGRAM"
DEFAULT_SNAP_TOLERANCE = 6.0
MAX_LABEL_CHARS = 160
DEGREE_TAIL_THRESHOLD_CHARS = 120
MAX_TEXT_LINES = 400
MIN_DIAGRAM_NODES = 4
MIN_DIAGRAM_EDGES = 3
MIN_EDGE_TO_NODE_RATIO = 0.50
MIN_DIRECTED_EDGE_RATIO = 0.40
MIN_UNDIRECTED_GATE_EDGES = 8
MIN_CONNECTED_NODE_RATIO = 0.60

_JUNCTION_TOLERANCE = 2.0
_STUB_SNAP_EXTENSION = 4.5
_MARKER_BOX_EXTENSION = 2.5
_SEGMENT_LINETO = 0
_SEGMENT_BEZIERTO = 1
_SEGMENT_MOVETO = 2
_PAGEOBJ_TEXT = 1
_PAGEOBJ_PATH = 2
_COURSE_CODE_RE = re.compile(r"^[A-Z]{2,4} \d{3}\b")

BBox = tuple[float, float, float, float]
Point = tuple[float, float]


@dataclass(frozen=True)
class DiagramNode:
    """One diagram node with 0-based id, PDF-point bbox, and label text."""

    id: int
    bbox: BBox
    label: str

    @property
    def text(self) -> str:
        """Alias for ``label``."""
        return self.label


@dataclass(frozen=True)
class DiagramEdge:
    """One connection between two node ids on a page."""

    src: int
    dst: int
    directed: bool


@dataclass(frozen=True)
class PageDiagram:
    """Extracted diagram graph for a single 1-based PDF page."""

    page: int
    nodes: list[DiagramNode] = field(default_factory=list)
    edges: list[DiagramEdge] = field(default_factory=list)
    ambiguous_components: int = 0
    unresolved_connectors: int = 0

    @property
    def page_number(self) -> int:
        """1-based page number."""
        return self.page

    def to_text(
        self,
        *,
        min_nodes: int = MIN_DIAGRAM_NODES,
        min_edges: int = MIN_DIAGRAM_EDGES,
    ) -> str:
        """Format diagram-like pages as ``Diagram connections (page N)`` lines."""
        if len(self.nodes) < min_nodes or not self.edges:
            return ""
        if self.ambiguous_components > 0:
            total_units = len(self.edges) + self.ambiguous_components
            if self.ambiguous_components / total_units > 0.25:
                return ""
        node_by_id = {node.id: node for node in self.nodes}
        rendered: list[
            tuple[tuple[float, float, float, float, str, str, bool], str, int, int, bool]
        ] = []
        seen_keys: set[tuple[int, int, bool]] = set()
        seen_lines: set[str] = set()

        for edge in self.edges:
            src_node = node_by_id.get(edge.src)
            dst_node = node_by_id.get(edge.dst)
            if src_node is None or dst_node is None or src_node.id == dst_node.id:
                continue
            src_label = _shorten_label(src_node.label)
            dst_label = _shorten_label(dst_node.label)
            if not src_label or not dst_label:
                continue

            if edge.directed:
                key = (src_node.id, dst_node.id, True)
                a_node, b_node = src_node, dst_node
                a_label, b_label = src_label, dst_label
                arrow = "->"
            else:
                lo_id, hi_id = min(src_node.id, dst_node.id), max(src_node.id, dst_node.id)
                key = (lo_id, hi_id, False)
                if _node_sort_key(src_node) <= _node_sort_key(dst_node):
                    a_node, b_node = src_node, dst_node
                    a_label, b_label = src_label, dst_label
                else:
                    a_node, b_node = dst_node, src_node
                    a_label, b_label = dst_label, src_label
                arrow = "--"

            if key in seen_keys:
                continue
            seen_keys.add(key)
            line = f"{a_label} {arrow} {b_label}"
            if line in seen_lines:
                continue
            seen_lines.add(line)
            sort_key = (
                *_node_sort_key(a_node),
                *_node_sort_key(b_node),
                a_label,
                b_label,
                not edge.directed,
            )
            rendered.append((sort_key, line, a_node.id, b_node.id, edge.directed))

        if len(rendered) < min_edges:
            return ""
        if len(rendered) < MIN_EDGE_TO_NODE_RATIO * len(self.nodes):
            return ""

        directed_count = sum(1 for item in rendered if item[4])
        if directed_count < MIN_DIRECTED_EDGE_RATIO * len(rendered):
            distinct_pairs = {(min(item[2], item[3]), max(item[2], item[3])) for item in rendered}
            if len(distinct_pairs) < MIN_UNDIRECTED_GATE_EDGES:
                return ""
            if _largest_component_size(distinct_pairs) < MIN_CONNECTED_NODE_RATIO * len(self.nodes):
                return ""

        rendered.sort(key=lambda item: item[0])
        edge_lines = [item[1] for item in rendered[: MAX_TEXT_LINES - 1]]
        heading = (
            f"Diagram connections (page {self.page}, some connections could not be resolved)"
            if self.ambiguous_components > 0
            else f"Diagram connections (page {self.page})"
        )
        return "\n".join([heading, *edge_lines])


@dataclass(frozen=True)
class _TextPiece:
    bbox: BBox
    raw_text: str

    @property
    def height(self) -> float:
        return max(self.bbox[3] - self.bbox[1], 4.0)


@dataclass
class _TextLine:
    pieces: list[_TextPiece]
    bbox: BBox
    text: str

    @property
    def height(self) -> float:
        return max(self.bbox[3] - self.bbox[1], 4.0)


@dataclass
class _TextBlock:
    lines: list[_TextLine]
    bbox: BBox
    text: str

    @property
    def last_line_height(self) -> float:
        return self.lines[-1].height


@dataclass(frozen=True)
class _Subpath:
    pts: list[Point]
    raw_vertices: list[Point]
    bbox: BBox
    n_segments: int
    is_closed: bool
    has_bezier: bool
    fillmode: int
    stroke: int

    @property
    def width(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]


@dataclass(frozen=True)
class _RawConnector:
    pts: list[Point]
    bbox: BBox
    seg_bboxes: tuple[BBox, ...]
    thickness: float


@dataclass(frozen=True)
class _Connector:
    pts: list[Point]
    bbox: BBox
    seg_bboxes: tuple[BBox, ...]
    thickness: float
    start: Point
    end: Point
    start_vec: Point
    end_vec: Point
    start_arrow: BBox | None = None
    end_arrow: BBox | None = None


def enabled() -> bool:
    """Return True unless ``VOICE_AGENT_RAG_PDF_DIAGRAM`` disables extraction."""
    return os.environ.get(DIAGRAM_ENV, "1").strip().lower() not in ("0", "false", "no", "off")


def _pdfium_modules() -> tuple[Any, Any] | None:
    try:
        import pypdfium2 as pdfium  # type: ignore[import-untyped]
        from pypdfium2 import raw  # type: ignore[import-untyped]
    except ImportError:
        return None
    return pdfium, raw


def _shorten_label(label: str, limit: int = MAX_LABEL_CHARS) -> str:
    collapsed = " ".join(label.split())
    if len(collapsed) > DEGREE_TAIL_THRESHOLD_CHARS and " \u2014 " in collapsed:
        head = collapsed.split(" \u2014 ", 1)[0].strip()
        if head:
            collapsed = head
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 3].rstrip() + "..."


def _largest_component_size(edges: set[tuple[int, int]]) -> int:
    if not edges:
        return 0
    adj: dict[int, list[int]] = {}
    for u, v in edges:
        adj.setdefault(u, []).append(v)
        adj.setdefault(v, []).append(u)
    visited: set[int] = set()
    best = 0
    for node in adj:
        if node in visited:
            continue
        stack = [node]
        visited.add(node)
        size = 0
        while stack:
            cur = stack.pop()
            size += 1
            for nxt in adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        if size > best:
            best = size
    return best


def _node_sort_key(node: DiagramNode) -> tuple[float, float]:
    left, _bottom, _right, top = node.bbox
    return (-top, left)


def _bbox_center(bbox: BBox) -> Point:
    return ((bbox[0] + bbox[2]) * 0.5, (bbox[1] + bbox[3]) * 0.5)


def _bbox_area(bbox: BBox) -> float:
    return max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])


def _bbox_intersection_area(a: BBox, b: BBox) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0)


def _union_bbox(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _points_bbox(pts: list[Point]) -> BBox:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _obj_bounds(obj: Any) -> BBox | None:
    try:
        raw_bounds = obj.get_bounds()
        left, bottom, right, top = (
            float(raw_bounds[0]),
            float(raw_bounds[1]),
            float(raw_bounds[2]),
            float(raw_bounds[3]),
        )
    except Exception:
        return None
    if not all(math.isfinite(val) for val in (left, bottom, right, top)):
        return None
    if right < left:
        left, right = right, left
    if top < bottom:
        bottom, top = top, bottom
    return (left, bottom, right, top)


def _extract_text_obj_str(obj: Any, textpage: Any, bounds: BBox) -> str:
    get_text = getattr(obj, "get_text", None)
    if callable(get_text):
        try:
            res = get_text(textpage)
            if isinstance(res, str):
                return res
        except TypeError:
            try:
                res = get_text()
                if isinstance(res, str):
                    return res
            except Exception:
                pass
        except Exception:
            pass
    try:
        res = textpage.get_text_bounded(*bounds)
        return res if isinstance(res, str) else ""
    except Exception:
        return ""


def _sample_cubic_bezier(p0: Point, p1: Point, p2: Point, p3: Point) -> list[Point]:
    out: list[Point] = []
    for t in (0.25, 0.5, 0.75, 1.0):
        mt = 1.0 - t
        mt2 = mt * mt
        t2 = t * t
        x = mt2 * mt * p0[0] + 3.0 * mt2 * t * p1[0] + 3.0 * mt * t2 * p2[0] + t2 * t * p3[0]
        y = mt2 * mt * p0[1] + 3.0 * mt2 * t * p1[1] + 3.0 * mt * t2 * p2[1] + t2 * t * p3[1]
        out.append((x, y))
    return out


def _bbox_fit_error(pts: list[Point], bounds: BBox) -> float:
    if not pts:
        return float("inf")
    pb = _points_bbox(pts)
    return max(
        abs(pb[0] - bounds[0]),
        abs(pb[1] - bounds[1]),
        abs(pb[2] - bounds[2]),
        abs(pb[3] - bounds[3]),
    )


def _resolve_raw_segments(
    obj: Any,
    raw: Any,
    raw_segs: list[tuple[Point, int, bool]],
    bounds: BBox | None,
) -> list[tuple[Point, int, bool]]:
    mat_cls = getattr(raw, "FS_MATRIX", None)
    get_mat = getattr(raw, "FPDFPageObj_GetMatrix", None) or getattr(
        raw, "FPDFPath_GetMatrix", None
    )
    if mat_cls is None or get_mat is None:
        return raw_segs
    try:
        mat = mat_cls()
        if not get_mat(obj.raw, ctypes.byref(mat)):
            return raw_segs
        a, b, c, d, e, f = (
            float(mat.a),
            float(mat.b),
            float(mat.c),
            float(mat.d),
            float(mat.e),
            float(mat.f),
        )
    except Exception:
        return raw_segs
    if (
        abs(a - 1.0) <= 1e-6
        and abs(b) <= 1e-6
        and abs(c) <= 1e-6
        and abs(d - 1.0) <= 1e-6
        and abs(e) <= 1e-6
        and abs(f) <= 1e-6
    ):
        return raw_segs
    tx_segs = [
        ((a * x + c * y + e, b * x + d * y + f), seg_type, is_close)
        for (x, y), seg_type, is_close in raw_segs
    ]
    if bounds is None:
        return tx_segs
    raw_err = _bbox_fit_error([pt for pt, _, _ in raw_segs], bounds)
    tx_err = _bbox_fit_error([pt for pt, _, _ in tx_segs], bounds)
    return tx_segs if tx_err <= raw_err + 1e-3 else raw_segs


def _extract_path_subpaths(obj: Any, raw: Any) -> list[_Subpath]:
    try:
        fillmode = ctypes.c_int(0)
        stroke = ctypes.c_int(0)
        raw.FPDFPath_GetDrawMode(obj.raw, ctypes.byref(fillmode), ctypes.byref(stroke))
        fill_val = int(fillmode.value)
        stroke_val = int(stroke.value)
        if fill_val == 0 and stroke_val == 0:
            return []
        n_seg = int(raw.FPDFPath_CountSegments(obj.raw))
    except Exception:
        return []
    if n_seg <= 0:
        return []

    raw_segs: list[tuple[Point, int, bool]] = []
    x_val = ctypes.c_float()
    y_val = ctypes.c_float()
    for idx in range(n_seg):
        try:
            seg = raw.FPDFPath_GetPathSegment(obj.raw, idx)
            if not seg or not raw.FPDFPathSegment_GetPoint(
                seg, ctypes.byref(x_val), ctypes.byref(y_val)
            ):
                continue
            seg_type = int(raw.FPDFPathSegment_GetType(seg))
            is_close = bool(raw.FPDFPathSegment_GetClose(seg))
        except Exception:
            continue
        px, py = float(x_val.value), float(y_val.value)
        if math.isfinite(px) and math.isfinite(py):
            raw_segs.append(((px, py), seg_type, is_close))

    if not raw_segs:
        return []

    segs = _resolve_raw_segments(obj, raw, raw_segs, _obj_bounds(obj))
    groups: list[list[tuple[Point, int, bool]]] = []
    for item in segs:
        if item[1] == _SEGMENT_MOVETO or not groups:
            groups.append([item])
        else:
            groups[-1].append(item)

    subpaths: list[_Subpath] = []
    for grp in groups:
        pts: list[Point] = []
        raw_vertices: list[Point] = []
        has_bezier = False
        idx = 0
        while idx < len(grp):
            pt, seg_type, _ = grp[idx]
            if seg_type == _SEGMENT_BEZIERTO and pts:
                has_bezier = True
                if idx + 2 < len(grp) and (
                    grp[idx + 1][1] == _SEGMENT_BEZIERTO and grp[idx + 2][1] == _SEGMENT_BEZIERTO
                ):
                    p0 = raw_vertices[-1]
                    p1, p2, p3 = pt, grp[idx + 1][0], grp[idx + 2][0]
                    pts.extend(_sample_cubic_bezier(p0, p1, p2, p3))
                    raw_vertices.append(p3)
                    idx += 3
                    continue
                pts.append(pt)
                raw_vertices.append(pt)
            else:
                pts.append(pt)
                raw_vertices.append(pt)
            idx += 1

        if len(pts) < 2:
            continue
        last_close = grp[-1][2]
        endpoint_gap = math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
        is_closed = last_close or endpoint_gap <= 1.5
        subpaths.append(
            _Subpath(
                pts=pts,
                raw_vertices=raw_vertices,
                bbox=_points_bbox(pts),
                n_segments=len(grp),
                is_closed=is_closed,
                has_bezier=has_bezier,
                fillmode=fill_val,
                stroke=stroke_val,
            )
        )
    return subpaths


def _join_line_pieces(pieces: list[_TextPiece]) -> str:
    ordered = sorted(pieces, key=lambda p: p.bbox[0])
    parts: list[str] = []
    for idx, piece in enumerate(ordered):
        if idx > 0:
            prev = ordered[idx - 1]
            gap = piece.bbox[0] - prev.bbox[2]
            avg_h = 0.5 * (prev.height + piece.height)
            need_space = (
                not prev.raw_text.endswith(" ")
                and not piece.raw_text.startswith(" ")
                and gap > max(1.0, 0.15 * avg_h)
            )
            if need_space:
                parts.append(" ")
        parts.append(piece.raw_text)
    return " ".join("".join(parts).split())


def _group_text_blocks(pieces: list[_TextPiece]) -> list[_TextBlock]:
    if not pieces:
        return []
    ordered_pieces = sorted(pieces, key=lambda p: (-p.bbox[3], p.bbox[0]))
    lines: list[_TextLine] = []

    for piece in ordered_pieces:
        best_line: _TextLine | None = None
        best_dx = float("inf")
        p_l, p_b, p_r, p_t = piece.bbox
        p_cy = 0.5 * (p_b + p_t)

        for line in lines:
            l_l, l_b, l_r, l_t = line.bbox
            l_cy = 0.5 * (l_b + l_t)
            min_h = min(piece.height, line.height)
            max_h = max(piece.height, line.height)
            v_overlap = min(p_t, l_t) - max(p_b, l_b)
            if v_overlap <= 0.25 * min_h and abs(p_cy - l_cy) > 0.4 * min_h:
                continue
            dx = max(0.0, max(p_l, l_l) - min(p_r, l_r))
            if dx <= 1.2 * max_h and dx < best_dx:
                best_dx = dx
                best_line = line

        if best_line is not None:
            best_line.pieces.append(piece)
            best_line.bbox = _union_bbox([p.bbox for p in best_line.pieces])
            best_line.text = _join_line_pieces(best_line.pieces)
        else:
            text = " ".join(piece.raw_text.split())
            if text:
                lines.append(_TextLine(pieces=[piece], bbox=piece.bbox, text=text))

    lines = [ln for ln in lines if ln.text]
    lines.sort(key=lambda ln: (-ln.bbox[3], ln.bbox[0]))
    blocks: list[_TextBlock] = []

    for line in lines:
        ln_l, ln_b, ln_r, ln_t = line.bbox
        ln_w = max(ln_r - ln_l, 1.0)
        ln_cx = 0.5 * (ln_l + ln_r)
        best_block: _TextBlock | None = None
        best_score = float("inf")

        for blk in blocks:
            b_l, b_b, b_r, _b_t = blk.bbox
            b_w = max(b_r - b_l, 1.0)
            b_cx = 0.5 * (b_l + b_r)
            min_h = min(blk.last_line_height, line.height)
            max_h = max(blk.last_line_height, line.height)
            if max_h > 1.8 * min_h:
                continue
            dy = b_b - ln_t
            if dy < -0.4 * min_h or dy > 0.85 * max_h:
                continue
            overlap_x = min(b_r, ln_r) - max(b_l, ln_l)
            aligned = overlap_x > 0.0 or (
                overlap_x > -4.0 and abs(b_cx - ln_cx) <= 0.5 * max(b_w, ln_w)
            )
            if not aligned:
                continue
            score = abs(dy) + 0.1 * abs(b_cx - ln_cx)
            if score < best_score:
                best_score = score
                best_block = blk

        if best_block is not None:
            best_block.lines.append(line)
            best_block.bbox = _union_bbox([ln.bbox for ln in best_block.lines])
            best_block.text = " ".join(ln.text for ln in best_block.lines)
        else:
            blocks.append(_TextBlock(lines=[line], bbox=line.bbox, text=line.text))

    return blocks


def _polygon_area(pts: list[Point]) -> float:
    if len(pts) < 3:
        return 0.0
    total = 0.0
    n = len(pts)
    for idx in range(n):
        x1, y1 = pts[idx]
        x2, y2 = pts[(idx + 1) % n]
        total += x1 * y2 - x2 * y1
    return 0.5 * abs(total)


def _distinct_vertices(pts: list[Point], tol: float = 0.5) -> list[Point]:
    out: list[Point] = []
    for pt in pts:
        if not out or math.hypot(pt[0] - out[-1][0], pt[1] - out[-1][1]) > tol:
            out.append(pt)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


def _is_axis_aligned_rect(vertices: list[Point], bbox: BBox) -> bool:
    if len(vertices) != 4:
        return False
    left, bottom, right, top = bbox
    w = right - left
    h = top - bottom
    if w <= 0.0 or h <= 0.0:
        return False
    for x, y in vertices:
        on_x = min(abs(x - left), abs(x - right)) <= 1.5
        on_y = min(abs(y - bottom), abs(y - top)) <= 1.5
        if not (on_x and on_y):
            return False
    return _polygon_area(vertices) >= 0.9 * w * h


def _is_arrowhead(sp: _Subpath) -> bool:
    w, h = sp.width, sp.height
    if w >= 12.0 or h >= 12.0 or max(w, h) < 1.5:
        return False
    if sp.has_bezier and _polygon_area(sp.pts) >= 0.65 * w * h:
        return False
    distinct = _distinct_vertices(sp.raw_vertices)
    if not (3 <= len(distinct) <= 6):
        return False
    if len(distinct) >= 5 and _polygon_area(sp.pts) >= 0.65 * w * h:
        return False
    if _is_axis_aligned_rect(distinct, sp.bbox):
        return False
    if sp.is_closed or sp.fillmode != 0:
        return True
    if len(distinct) == 3 and sp.stroke != 0:
        v1 = (distinct[0][0] - distinct[1][0], distinct[0][1] - distinct[1][1])
        v2 = (distinct[2][0] - distinct[1][0], distinct[2][1] - distinct[1][1])
        len1 = math.hypot(*v1)
        len2 = math.hypot(*v2)
        if len1 < 1.5 or len2 < 1.5:
            return False
        return abs(v1[0]) > 0.5 and abs(v1[1]) > 0.5 and abs(v2[0]) > 0.5 and abs(v2[1]) > 0.5
    return False


def _is_pointer_marker(sp: _Subpath) -> bool:
    """Return True for small filled dot or square markers near connector tips."""
    if sp.fillmode == 0:
        return False
    w, h = sp.width, sp.height
    if w >= 12.0 or h >= 12.0 or min(w, h) < 2.0:
        return False
    return max(w, h) <= 2.2 * min(w, h)


def _is_thin_rect_connector(sp: _Subpath, text_pieces: list[_TextPiece]) -> bool:
    if not sp.is_closed or sp.fillmode == 0 or sp.n_segments < 4:
        return False
    w, h = sp.width, sp.height
    min_dim = min(w, h)
    max_dim = max(w, h)
    if min_dim > 6.0 or max_dim < 2.0 or max_dim < 4.0 * min_dim:
        return False
    if _polygon_area(sp.pts) < 0.72 * w * h:
        return False
    left, bottom, right, top = sp.bbox
    for tp in text_pieces:
        cx, cy = _bbox_center(tp.bbox)
        if left <= cx <= right and bottom <= cy <= top:
            return False
        tp_area = _bbox_area(tp.bbox)
        if tp_area > 0.0 and _bbox_intersection_area(sp.bbox, tp.bbox) >= 0.5 * tp_area:
            return False
    return True


def _thin_rect_to_raw_connector(sp: _Subpath) -> _RawConnector:
    left, bottom, right, top = sp.bbox
    w, h = right - left, top - bottom
    if w >= h:
        cy = 0.5 * (bottom + top)
        pts = [(left, cy), (right, cy)]
    else:
        cx = 0.5 * (left + right)
        pts = [(cx, bottom), (cx, top)]
    return _RawConnector(
        pts=pts,
        bbox=_points_bbox(pts),
        seg_bboxes=(sp.bbox,),
        thickness=min(w, h),
    )


def _is_box_candidate(sp: _Subpath, page_w: float, page_h: float) -> bool:
    if not sp.is_closed or sp.n_segments < 4:
        return False
    w, h = sp.width, sp.height
    if w <= 20.0 or h <= 8.0:
        return False
    if sp.fillmode != 0 and w < 12.0 and h < 12.0:
        return False
    if page_w > 0.0 and page_h > 0.0 and w >= 0.85 * page_w and h >= 0.85 * page_h:
        return False
    area = _polygon_area(sp.pts)
    return area >= 0.72 * (w * h)


def _deduplicate_boxes(boxes: list[BBox], page_w: float, page_h: float) -> list[BBox]:
    merged: list[BBox] = []
    for box in boxes:
        area = _bbox_area(box)
        if area <= 0.0:
            continue
        matched_idx: int | None = None
        for idx, existing in enumerate(merged):
            inter = _bbox_intersection_area(box, existing)
            min_area = min(area, _bbox_area(existing))
            if min_area > 0.0 and inter / min_area > 0.80:
                cx1, cy1 = _bbox_center(box)
                cx2, cy2 = _bbox_center(existing)
                if math.hypot(cx1 - cx2, cy1 - cy2) <= 6.0:
                    matched_idx = idx
                    break
        if matched_idx is not None:
            merged[matched_idx] = _union_bbox([merged[matched_idx], box])
        else:
            merged.append(box)

    page_area = page_w * page_h if page_w > 0.0 and page_h > 0.0 else 0.0
    if page_area <= 0.0 or len(merged) < 3:
        return merged

    filtered: list[BBox] = []
    for idx, box in enumerate(merged):
        area = _bbox_area(box)
        if area > 0.25 * page_area:
            contained = 0
            for jdx, other in enumerate(merged):
                if idx == jdx:
                    continue
                other_area = _bbox_area(other)
                if (
                    other_area < 0.6 * area
                    and _bbox_intersection_area(box, other) >= 0.9 * other_area
                ):
                    contained += 1
            if contained >= 2:
                continue
        filtered.append(box)
    return filtered


def _cluster_coord_count(values: list[float], tol: float = 3.0) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    clusters = 1
    anchor = ordered[0]
    for val in ordered[1:]:
        if val - anchor > tol:
            clusters += 1
            anchor = val
    return clusters


def _find_table_grid_bboxes(boxes: list[BBox]) -> list[BBox]:
    n = len(boxes)
    if n < 6:
        return []
    adj: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        li, bi, ri, ti = boxes[i]
        for j in range(i + 1, n):
            lj, bj, rj, tj = boxes[j]
            same_row = abs(bi - bj) <= 3.0 and abs(ti - tj) <= 3.0
            gap_x = max(li, lj) - min(ri, rj)
            same_col = abs(li - lj) <= 3.0 and abs(ri - rj) <= 3.0
            gap_y = max(bi, bj) - min(ti, tj)
            if (same_row and -3.0 <= gap_x <= 4.0) or (same_col and -3.0 <= gap_y <= 4.0):
                adj[i].append(j)
                adj[j].append(i)

    visited = [False] * n
    grids: list[BBox] = []
    for start in range(n):
        if visited[start] or not adj[start]:
            continue
        stack = [start]
        visited[start] = True
        comp: list[int] = []
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nxt in adj[cur]:
                if not visited[nxt]:
                    visited[nxt] = True
                    stack.append(nxt)
        if len(comp) < 6:
            continue
        comp_boxes = [boxes[k] for k in comp]
        n_rows = _cluster_coord_count([0.5 * (b[1] + b[3]) for b in comp_boxes])
        n_cols = _cluster_coord_count([0.5 * (b[0] + b[2]) for b in comp_boxes])
        if n_rows >= 2 and n_cols >= 2:
            grids.append(_union_bbox(comp_boxes))
    return grids


def _should_split_course_blocks(contained: list[_TextBlock]) -> bool:
    if len(contained) < 2:
        return False
    if not all(_COURSE_CODE_RE.match(blk.text.strip()) for blk in contained):
        return False
    for prev_blk, cur_blk in zip(contained, contained[1:], strict=False):
        line_h = max(0.5 * (prev_blk.last_line_height + cur_blk.lines[0].height), 4.0)
        v_gap = prev_blk.bbox[1] - cur_blk.bbox[3]
        if v_gap <= 1.5 * line_h:
            return False
    return True


def _assign_text_to_boxes(
    boxes: list[BBox],
    blocks: list[_TextBlock],
) -> tuple[list[tuple[BBox, str]], list[_TextBlock]]:
    box_blocks: dict[int, list[_TextBlock]] = {idx: [] for idx in range(len(boxes))}
    unboxed: list[_TextBlock] = []

    for blk in blocks:
        cx, cy = _bbox_center(blk.bbox)
        blk_area = max(_bbox_area(blk.bbox), 1.0)
        best_idx: int | None = None
        best_area = float("inf")
        for idx, box in enumerate(boxes):
            left, bottom, right, top = box
            center_in = (left - 2.0 <= cx <= right + 2.0) and (bottom - 2.0 <= cy <= top + 2.0)
            overlap = _bbox_intersection_area(box, blk.bbox)
            if center_in or overlap >= 0.5 * blk_area:
                box_area = _bbox_area(box)
                if box_area < best_area:
                    best_area = box_area
                    best_idx = idx
        if best_idx is not None:
            box_blocks[best_idx].append(blk)
        else:
            unboxed.append(blk)

    box_nodes: list[tuple[BBox, str]] = []
    for idx, box in enumerate(boxes):
        contained = sorted(box_blocks[idx], key=lambda blk: (-blk.bbox[3], blk.bbox[0]))
        if not contained:
            continue
        if _should_split_course_blocks(contained):
            for blk in contained:
                label = " ".join(blk.text.split())
                if label:
                    box_nodes.append((blk.bbox, label))
            continue
        all_lines = [ln for blk in contained for ln in blk.lines]
        all_lines.sort(key=lambda ln: (-ln.bbox[3], ln.bbox[0]))
        label = " ".join(ln.text for ln in all_lines)
        label = " ".join(label.split())
        if label:
            box_nodes.append((box, label))
    return box_nodes, unboxed


def _dist_point_to_rect_boundary(pt: Point, bbox: BBox) -> float:
    px, py = pt
    left, bottom, right, top = bbox
    cx = min(max(px, left), right)
    cy = min(max(py, bottom), top)
    if left <= px <= right and bottom <= py <= top:
        return min(px - left, right - px, py - bottom, top - py)
    return math.hypot(px - cx, py - cy)


def _dist_bbox_to_bbox(a: BBox, b: BBox) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def _dist_point_to_segment(pt: Point, a: Point, b: Point) -> tuple[float, float]:
    px, py = pt
    ax, ay = a
    bx, by = b
    vx, vy = bx - ax, by - ay
    seg_len2 = vx * vx + vy * vy
    if seg_len2 <= 1e-9:
        return math.hypot(px - ax, py - ay), 0.0
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / seg_len2))
    proj_x = ax + t * vx
    proj_y = ay + t * vy
    return math.hypot(px - proj_x, py - proj_y), t


def _dist_point_to_polyline(pt: Point, pts: list[Point]) -> float:
    best = float("inf")
    for idx in range(len(pts) - 1):
        d, _ = _dist_point_to_segment(pt, pts[idx], pts[idx + 1])
        if d < best:
            best = d
    return best


def _endpoint_near_arrowhead(
    rc: _RawConnector,
    arrowheads: list[_Subpath],
    snap_tolerance: float,
) -> bool:
    p0, p1 = rc.pts[0], rc.pts[-1]
    b0 = (p0[0], p0[1], p0[0], p0[1])
    b1 = (p1[0], p1[1], p1[0], p1[1])
    for ah in arrowheads:
        if _dist_bbox_to_bbox(b0, ah.bbox) <= snap_tolerance:
            return True
        if _dist_bbox_to_bbox(b1, ah.bbox) <= snap_tolerance:
            return True
    return False


def _is_table_rule_or_border(
    rc: _RawConnector,
    boxes: list[BBox],
    table_grid_bboxes: list[BBox],
    blocks: list[_TextBlock],
    has_arrow: bool,
) -> bool:
    rl, rb, rr, rt = rc.bbox
    if not has_arrow:
        for gl, gb, gr, gt in table_grid_bboxes:
            if rl >= gl - 3.0 and rb >= gb - 3.0 and rr <= gr + 3.0 and rt <= gt + 3.0:
                return True

    if len(rc.pts) != 2:
        return False

    (x1, y1), (x2, y2) = rc.pts
    dx = abs(x2 - x1)
    dy = abs(y2 - y1)
    seg_len = math.hypot(dx, dy)
    if seg_len <= 1e-4:
        return True

    if dy <= 2.0 and dx >= 4.0:
        y_mid = 0.5 * (y1 + y2)
        x_lo, x_hi = min(x1, x2), max(x1, x2)
        for bl, bb, br, bt in boxes:
            if min(abs(y_mid - bb), abs(y_mid - bt)) <= 3.0:
                overlap_x = min(x_hi, br) - max(x_lo, bl)
                if overlap_x >= min(8.0, 0.4 * dx):
                    return True
        if not has_arrow:
            for blk in blocks:
                tl, tb, tr, _tt = blk.bbox
                blk_w = max(tr - tl, 1.0)
                if tb - 3.5 <= y_mid <= tb + 2.0:
                    overlap_x = min(x_hi, tr + 2.0) - max(x_lo, tl - 2.0)
                    if overlap_x >= min(8.0, 0.5 * dx) and dx <= blk_w + 10.0:
                        return True
    elif dx <= 2.0 and dy >= 4.0:
        x_mid = 0.5 * (x1 + x2)
        y_lo, y_hi = min(y1, y2), max(y1, y2)
        for bl, bb, br, bt in boxes:
            if min(abs(x_mid - bl), abs(x_mid - br)) <= 3.0:
                overlap_y = min(y_hi, bt) - max(y_lo, bb)
                if overlap_y >= min(8.0, 0.4 * dy):
                    return True

    return False


def _point_inside_any_box(pt: Point, boxes: list[BBox], margin: float = 0.5) -> bool:
    px, py = pt
    for bl, bb, br, bt in boxes:
        if bl + margin <= px <= br - margin and bb + margin <= py <= bt - margin:
            return True
    return False


def _has_transverse_connector_at_junction(
    a: _RawConnector,
    b: _RawConnector,
    junction_pt: Point,
    is_vertical_pair: bool,
    all_segments: list[_RawConnector],
) -> bool:
    pair_thick = max(a.thickness, b.thickness)
    tol = max(2.5, 0.5 * pair_thick + 2.0)
    min_transverse_span = max(3.0, pair_thick + 0.5)
    for other in all_segments:
        if other is a or other is b:
            continue
        ol, ob, or_, ot = other.bbox
        if is_vertical_pair:
            if or_ - ol <= min_transverse_span:
                continue
        elif ot - ob <= min_transverse_span:
            continue
        other_tol = max(tol, 0.5 * (pair_thick + other.thickness) + 1.5)
        if _dist_point_to_polyline(junction_pt, other.pts) <= other_tol:
            return True
    return False


def _merge_collinear_connectors(
    segments: list[_RawConnector],
    boxes: list[BBox],
) -> list[_RawConnector]:
    items = list(segments)
    changed = True
    while changed:
        changed = False
        next_items: list[_RawConnector] = []
        used = [False] * len(items)
        for i in range(len(items)):
            if used[i]:
                continue
            cur = items[i]
            if len(cur.pts) == 2:
                for j in range(i + 1, len(items)):
                    if used[j] or len(items[j].pts) != 2:
                        continue
                    other = items[j]
                    merged = _try_merge_collinear_pair(cur, other, boxes, items)
                    if merged is not None:
                        cur = merged
                        used[j] = True
                        changed = True
            used[i] = True
            next_items.append(cur)
        items = next_items
    return items


def _try_merge_collinear_pair(
    a: _RawConnector,
    b: _RawConnector,
    boxes: list[BBox],
    all_segments: list[_RawConnector],
) -> _RawConnector | None:
    (ax1, ay1), (ax2, ay2) = a.pts
    (bx1, by1), (bx2, by2) = b.pts
    trans_tol = max(2.0, 0.5 * (a.thickness + b.thickness) + 0.5)
    long_tol = 2.5

    a_horiz = abs(ay1 - ay2) <= 1.5 and abs(ax1 - ax2) >= 1.5
    b_horiz = abs(by1 - by2) <= 1.5 and abs(bx1 - bx2) >= 1.5
    if a_horiz and b_horiz:
        ay = 0.5 * (ay1 + ay2)
        by = 0.5 * (by1 + by2)
        if abs(ay - by) > trans_tol:
            return None
        alo, ahi = min(ax1, ax2), max(ax1, ax2)
        blo, bhi = min(bx1, bx2), max(bx1, bx2)
        gap = max(alo, blo) - min(ahi, bhi)
        if gap > long_tol:
            return None
        mid_y = 0.5 * (ay + by)
        if gap >= -2.5:
            mid_x = 0.5 * (max(alo, blo) + min(ahi, bhi))
            if gap > 0.0 and _point_inside_any_box((mid_x, mid_y), boxes):
                return None
            if _has_transverse_connector_at_junction(a, b, (mid_x, mid_y), False, all_segments):
                return None
        new_pts = [(min(alo, blo), mid_y), (max(ahi, bhi), mid_y)]
        return _RawConnector(
            pts=new_pts,
            bbox=_points_bbox(new_pts),
            seg_bboxes=a.seg_bboxes + b.seg_bboxes,
            thickness=max(a.thickness, b.thickness),
        )

    a_vert = abs(ax1 - ax2) <= 1.5 and abs(ay1 - ay2) >= 1.5
    b_vert = abs(bx1 - bx2) <= 1.5 and abs(by1 - by2) >= 1.5
    if a_vert and b_vert:
        ax = 0.5 * (ax1 + ax2)
        bx = 0.5 * (bx1 + bx2)
        if abs(ax - bx) > trans_tol:
            return None
        alo, ahi = min(ay1, ay2), max(ay1, ay2)
        blo, bhi = min(by1, by2), max(by1, by2)
        gap = max(alo, blo) - min(ahi, bhi)
        if gap > long_tol:
            return None
        mid_x = 0.5 * (ax + bx)
        if gap >= -2.5:
            mid_y = 0.5 * (max(alo, blo) + min(ahi, bhi))
            if gap > 0.0 and _point_inside_any_box((mid_x, mid_y), boxes):
                return None
            if _has_transverse_connector_at_junction(a, b, (mid_x, mid_y), True, all_segments):
                return None
        new_pts = [(mid_x, min(alo, blo)), (mid_x, max(ahi, bhi))]
        return _RawConnector(
            pts=new_pts,
            bbox=_points_bbox(new_pts),
            seg_bboxes=a.seg_bboxes + b.seg_bboxes,
            thickness=max(a.thickness, b.thickness),
        )

    return None


def _point_touches_connector(
    pt: Point,
    pt_thickness: float,
    pt_seg_bboxes: tuple[BBox, ...],
    other_pts: list[Point],
    other_thickness: float,
    other_seg_bboxes: tuple[BBox, ...],
) -> tuple[bool, float, int | None]:
    """Return ``(touches, dist_to_poly, other_end_idx_or_none_if_interior)``."""
    d_poly = _dist_point_to_polyline(pt, other_pts)
    pt_tol = max(_JUNCTION_TOLERANCE, 0.5 * (pt_thickness + other_thickness) + 1.5)
    if pt_seg_bboxes and other_seg_bboxes:
        box_dist = min(
            _dist_bbox_to_bbox(sb_a, sb_b) for sb_a in pt_seg_bboxes for sb_b in other_seg_bboxes
        )
        touches = box_dist <= 2.5 and d_poly <= pt_tol + 2.0
    elif other_seg_bboxes:
        pt_box = (pt[0] - 1.0, pt[1] - 1.0, pt[0] + 1.0, pt[1] + 1.0)
        box_dist = min(_dist_bbox_to_bbox(pt_box, sb_b) for sb_b in other_seg_bboxes)
        touches = box_dist <= 2.5 and d_poly <= pt_tol + 2.0
    else:
        touches = d_poly <= pt_tol

    if not touches:
        return False, d_poly, None

    end_tol = max(_JUNCTION_TOLERANCE, 0.5 * (pt_thickness + other_thickness) + 2.0)
    d_start = math.hypot(pt[0] - other_pts[0][0], pt[1] - other_pts[0][1])
    d_end = math.hypot(pt[0] - other_pts[-1][0], pt[1] - other_pts[-1][1])
    if d_start <= end_tol and d_start <= d_end:
        return True, d_poly, 0
    if d_end <= end_tol:
        return True, d_poly, 1
    return True, d_poly, None


def _thin_rect_crosses_interior(
    ci_pts: list[Point],
    ci_thick: float,
    ci_seg_bboxes: tuple[BBox, ...],
    cj_pts: list[Point],
    cj_thick: float,
    cj_seg_bboxes: tuple[BBox, ...],
) -> bool:
    """Return True when an orthogonal thin-rect segment crosses ``cj`` in its interior."""
    if not ci_seg_bboxes or not cj_seg_bboxes or len(ci_pts) < 2 or len(cj_pts) < 2:
        return False
    pad = 0.5 * (ci_thick + cj_thick) + 2.0
    end_tol = max(_JUNCTION_TOLERANCE, pad)
    for idx in range(len(ci_pts) - 1):
        (ix1, iy1), (ix2, iy2) = ci_pts[idx], ci_pts[idx + 1]
        ci_vert = abs(ix1 - ix2) <= 1.5 and abs(iy1 - iy2) >= 2.0
        ci_horiz = abs(iy1 - iy2) <= 1.5 and abs(ix1 - ix2) >= 2.0
        if not (ci_vert or ci_horiz):
            continue
        for jdx in range(len(cj_pts) - 1):
            (jx1, jy1), (jx2, jy2) = cj_pts[jdx], cj_pts[jdx + 1]
            if ci_vert and abs(jy1 - jy2) <= 1.5 and abs(jx1 - jx2) >= 2.0:
                cx = 0.5 * (ix1 + ix2)
                cy_lo, cy_hi = min(iy1, iy2), max(iy1, iy2)
                jy = 0.5 * (jy1 + jy2)
                jx_lo, jx_hi = min(jx1, jx2), max(jx1, jx2)
                if (cy_lo - pad <= jy <= cy_hi + pad) and (jx_lo + end_tol < cx < jx_hi - end_tol):
                    return True
            if ci_horiz and abs(jx1 - jx2) <= 1.5 and abs(jy1 - jy2) >= 2.0:
                cy = 0.5 * (iy1 + iy2)
                cx_lo, cx_hi = min(ix1, ix2), max(ix1, ix2)
                jx = 0.5 * (jx1 + jx2)
                jy_lo, jy_hi = min(jy1, jy2), max(jy1, jy2)
                if (cx_lo - pad <= jx <= cx_hi + pad) and (jy_lo + end_tol < cy < jy_hi - end_tol):
                    return True
    return False


def _chain_elbow_connectors(
    segments: list[_RawConnector],
    boxes: list[BBox],
) -> list[_RawConnector]:
    items = list(segments)
    changed = True
    while changed and len(items) >= 2:
        changed = False
        n = len(items)
        has_interior_touch = [False] * n
        end_links: dict[tuple[int, int], list[tuple[int, int | None]]] = {}

        for i in range(n):
            ci = items[i]
            for j in range(n):
                if i == j:
                    continue
                cj = items[j]
                max_pad = 0.5 * (ci.thickness + cj.thickness) + 4.0
                if _dist_bbox_to_bbox(ci.bbox, cj.bbox) > max(6.0, max_pad):
                    continue
                if _thin_rect_crosses_interior(
                    ci.pts, ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                ):
                    has_interior_touch[j] = True
                hit_s, ds, end_s = _point_touches_connector(
                    ci.pts[0], ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                )
                hit_e, de, end_e = _point_touches_connector(
                    ci.pts[-1], ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                )
                if hit_s and hit_e:
                    if ds <= de:
                        hit_e = False
                    else:
                        hit_s = False
                if hit_s:
                    end_links.setdefault((i, 0), []).append((j, end_s))
                    if end_s is None:
                        has_interior_touch[j] = True
                if hit_e:
                    end_links.setdefault((i, 1), []).append((j, end_e))
                    if end_e is None:
                        has_interior_touch[j] = True

        merged_pair: tuple[int, int, int, int] | None = None
        for i in range(n):
            if has_interior_touch[i]:
                continue
            for end_i in (0, 1):
                links_i = end_links.get((i, end_i), [])
                if len(links_i) != 1:
                    continue
                j, end_j = links_i[0]
                if j <= i or end_j is None or has_interior_touch[j]:
                    continue
                links_j = end_links.get((j, end_j), [])
                if len(links_j) != 1 or links_j[0] != (i, end_i):
                    continue
                pt_i = items[i].pts[0] if end_i == 0 else items[i].pts[-1]
                pt_j = items[j].pts[0] if end_j == 0 else items[j].pts[-1]
                if _point_inside_any_box(pt_i, boxes, margin=-1.5) or _point_inside_any_box(
                    pt_j, boxes, margin=-1.5
                ):
                    continue
                merged_pair = (i, end_i, j, end_j)
                break
            if merged_pair is not None:
                break

        if merged_pair is not None:
            i, end_i, j, end_j = merged_pair
            pts_i = list(items[i].pts)
            pts_j = list(items[j].pts)
            if end_i == 0:
                pts_i.reverse()
            if end_j == 1:
                pts_j.reverse()
            if math.hypot(pts_i[-1][0] - pts_j[0][0], pts_i[-1][1] - pts_j[0][1]) <= 0.5:
                combined_pts = pts_i + pts_j[1:]
            else:
                combined_pts = pts_i + pts_j
            combined = _RawConnector(
                pts=combined_pts,
                bbox=_points_bbox(combined_pts),
                seg_bboxes=items[i].seg_bboxes + items[j].seg_bboxes,
                thickness=max(items[i].thickness, items[j].thickness),
            )
            items = [items[k] for k in range(n) if k not in (i, j)]
            items.append(combined)
            changed = True

    return items


def _segment_clips_rect_len(a: Point, b: Point, rect: BBox) -> float:
    left, bottom, right, top = rect
    if right <= left or top <= bottom:
        return 0.0
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, a[0] - left),
        (dx, right - a[0]),
        (-dy, a[1] - bottom),
        (dy, top - a[1]),
    ):
        if abs(p) <= 1e-9:
            if q < 0.0:
                return 0.0
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return 0.0
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return 0.0
                if r < t1:
                    t1 = r
    if t1 <= t0:
        return 0.0
    return (t1 - t0) * math.hypot(dx, dy)


def _crosses_intermediate_node(
    pts: list[Point],
    src_idx: int,
    dst_idx: int,
    targets: list[tuple[bool, BBox, str]],
) -> bool:
    if len(pts) != 2:
        return False
    p0, p1 = pts[0], pts[1]
    border_hits = 0
    for idx, (_is_box, bbox, _label) in enumerate(targets):
        if idx in (src_idx, dst_idx):
            continue
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        pad_x = min(4.0, 0.25 * w)
        pad_y = min(4.0, 0.25 * h)
        shrunk = (bbox[0] + pad_x, bbox[1] + pad_y, bbox[2] - pad_x, bbox[3] - pad_y)
        clip_len = _segment_clips_rect_len(p0, p1, shrunk)
        if clip_len > max(6.0, 0.45 * min(w, h)):
            return True
        expanded = (bbox[0] - 2.0, bbox[1] - 2.0, bbox[2] + 2.0, bbox[3] + 2.0)
        if _segment_clips_rect_len(p0, p1, expanded) > 4.0:
            border_hits += 1
    return border_hits >= 2


def _snap_endpoint(
    pt: Point,
    arrow_bbox: BBox | None,
    targets: list[tuple[bool, BBox, str]],
    snap_tolerance: float,
) -> tuple[int | None, float]:
    best_idx: int | None = None
    best_dist = float("inf")
    best_key = (float("inf"), 1)
    for idx, (is_box, bbox, _label) in enumerate(targets):
        dist = _dist_point_to_rect_boundary(pt, bbox)
        if arrow_bbox is not None:
            dist = min(dist, _dist_bbox_to_bbox(arrow_bbox, bbox))
        if dist <= snap_tolerance:
            key = (dist, 0 if is_box else 1)
            if key < best_key:
                best_key = key
                best_dist = dist
                best_idx = idx
    return best_idx, best_dist


def _pair_connector_touch(
    ci: _Connector,
    cj: _Connector,
) -> tuple[bool, float, int | None, bool, float, int | None]:
    """Return endpoint-touch flags, distances, and target end indices for ``ci`` onto ``cj``."""
    hit_s, ds, end_s = _point_touches_connector(
        ci.start, ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
    )
    hit_e, de, end_e = _point_touches_connector(
        ci.pts[-1], ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
    )
    if hit_s and hit_e:
        if ds <= de:
            hit_e = False
        else:
            hit_s = False
    return hit_s, ds, end_s, hit_e, de, end_e


def _find_endpoints_touching_connectors(connectors: list[_Connector]) -> list[list[bool]]:
    """Return ``[start_touches, end_touches]`` for each connector."""
    touches = [[False, False] for _ in connectors]
    for idx, ci in enumerate(connectors):
        for jdx, cj in enumerate(connectors):
            if idx == jdx:
                continue
            max_pad = 0.5 * (ci.thickness + cj.thickness) + 4.0
            if _dist_bbox_to_bbox(ci.bbox, cj.bbox) > max(6.0, max_pad):
                continue
            hit_s, _ds, _end_s, hit_e, _de, _end_e = _pair_connector_touch(ci, cj)
            if hit_s:
                touches[idx][0] = True
            if hit_e:
                touches[idx][1] = True
    return touches


def _outward_end_segment(pts: list[Point], end_idx: int) -> tuple[float, float, float] | None:
    """Return ``(length, ux, uy)`` pointing outward from the connector endpoint."""
    if len(pts) < 2:
        return None
    if end_idx == 0:
        tip = pts[0]
        neighbors = pts[1:]
    else:
        tip = pts[-1]
        neighbors = list(reversed(pts[:-1]))
    for other in neighbors:
        ox, oy = tip[0] - other[0], tip[1] - other[1]
        seg_len = math.hypot(ox, oy)
        if seg_len > 0.5:
            return seg_len, ox / seg_len, oy / seg_len
    return None


def _is_aligned_with_box_side(pt: Point, bbox: BBox, *, vertical: bool) -> bool:
    bl, bb, br, bt = bbox
    px, py = pt
    if vertical:
        return (bl - 1.0 <= px <= br + 1.0) and (py > bt or py < bb)
    return (bb - 1.0 <= py <= bt + 1.0) and (px < bl or px > br)


def _stub_points_at_box(
    pt: Point,
    end_seg: tuple[float, float, float] | None,
    bbox: BBox,
) -> bool:
    """Return True when a short end segment points along its axis at ``bbox`` center."""
    if end_seg is None:
        return False
    seg_len, ux, uy = end_seg
    box_w = bbox[2] - bbox[0]
    box_h = bbox[3] - bbox[1]
    if seg_len < 2.0 or seg_len >= 1.5 * box_h:
        return False
    if max(abs(ux), abs(uy)) < 0.94:
        return False
    cx, cy = _bbox_center(bbox)
    dx, dy = cx - pt[0], cy - pt[1]
    if ux * dx + uy * dy <= 0.0:
        return False
    is_vert = abs(uy) >= abs(ux)
    if not _is_aligned_with_box_side(pt, bbox, vertical=is_vert):
        return False
    perp_dist = abs(ux * dy - uy * dx)
    cross_span = box_w if is_vert else box_h
    return perp_dist <= 0.4 * cross_span


def _marker_bridges_to_box(
    pt: Point,
    bbox: BBox,
    markers: list[BBox],
    snap_tolerance: float,
) -> bool:
    """Return True when a small marker/arrowhead bridges ``pt`` to ``bbox``."""
    if not markers or snap_tolerance <= 0.0:
        return False
    bl, bb, br, bt = bbox
    px, py = pt
    vert_align = (bl - 2.0 <= px <= br + 2.0) and (py > bt or py < bb)
    horiz_align = (bb - 2.0 <= py <= bt + 2.0) and (px < bl or px > br)
    if not (vert_align or horiz_align):
        return False

    pt_box = (px, py, px, py)
    marker_box_tol = snap_tolerance + _MARKER_BOX_EXTENSION
    for m_bbox in markers:
        if _dist_bbox_to_bbox(pt_box, m_bbox) > snap_tolerance:
            continue
        if _dist_bbox_to_bbox(m_bbox, bbox) > marker_box_tol:
            continue
        mcx, mcy = _bbox_center(m_bbox)
        if (
            vert_align
            and (bl - 2.0 <= mcx <= br + 2.0)
            and ((py > bt and mcy >= bt - 2.0) or (py < bb and mcy <= bb + 2.0))
        ):
            return True
        if (
            horiz_align
            and (bb - 2.0 <= mcy <= bt + 2.0)
            and ((px < bl and mcx <= bl + 2.0) or (px > br and mcx >= br - 2.0))
        ):
            return True
    return False


def _snap_endpoint_stub_or_marker(
    conn: _Connector,
    end_idx: int,
    targets: list[tuple[bool, BBox, str]],
    markers: list[BBox],
    snap_tolerance: float,
) -> tuple[int | None, float]:
    """Recover ~6-10 pt stub or marker-bridged snaps onto boxes without widening base snap."""
    if snap_tolerance <= 0.0:
        return None, float("inf")
    pt = conn.start if end_idx == 0 else conn.end
    stub_tol = snap_tolerance + _STUB_SNAP_EXTENSION
    end_seg = _outward_end_segment(conn.pts, end_idx)

    best_idx: int | None = None
    best_dist = float("inf")
    for idx, (is_box, bbox, _label) in enumerate(targets):
        if not is_box:
            continue
        dist = _dist_point_to_rect_boundary(pt, bbox)
        if dist <= snap_tolerance or dist > stub_tol:
            continue
        if (
            _stub_points_at_box(pt, end_seg, bbox)
            or _marker_bridges_to_box(pt, bbox, markers, snap_tolerance)
        ) and dist < best_dist:
            best_dist = dist
            best_idx = idx
    return best_idx, best_dist


def _build_connectors(
    raw_connectors: list[_RawConnector],
    arrowheads: list[_Subpath],
    snap_tolerance: float,
) -> list[_Connector]:
    start_arrows: dict[int, tuple[float, BBox]] = {}
    end_arrows: dict[int, tuple[float, BBox]] = {}

    for ah in arrowheads:
        best_conn = -1
        best_end = -1
        best_dist = float("inf")
        for idx, rc in enumerate(raw_connectors):
            p0, p1 = rc.pts[0], rc.pts[-1]
            d0 = _dist_bbox_to_bbox((p0[0], p0[1], p0[0], p0[1]), ah.bbox)
            d1 = _dist_bbox_to_bbox((p1[0], p1[1], p1[0], p1[1]), ah.bbox)
            if d0 <= snap_tolerance and d0 < best_dist:
                best_dist = d0
                best_conn = idx
                best_end = 0
            if d1 <= snap_tolerance and d1 < best_dist:
                best_dist = d1
                best_conn = idx
                best_end = 1
        if best_conn >= 0:
            if best_end == 0:
                prev = start_arrows.get(best_conn)
                if prev is None or best_dist < prev[0]:
                    start_arrows[best_conn] = (best_dist, ah.bbox)
            else:
                prev = end_arrows.get(best_conn)
                if prev is None or best_dist < prev[0]:
                    end_arrows[best_conn] = (best_dist, ah.bbox)

    connectors: list[_Connector] = []
    for idx, rc in enumerate(raw_connectors):
        pts = rc.pts
        start_vec = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        for pt in pts[1:]:
            vx, vy = pt[0] - pts[0][0], pt[1] - pts[0][1]
            if math.hypot(vx, vy) > 1e-4:
                start_vec = (vx, vy)
                break
        end_vec = (pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])
        for pt in reversed(pts[:-1]):
            vx, vy = pts[-1][0] - pt[0], pts[-1][1] - pt[1]
            if math.hypot(vx, vy) > 1e-4:
                end_vec = (vx, vy)
                break
        sa = start_arrows[idx][1] if idx in start_arrows else None
        ea = end_arrows[idx][1] if idx in end_arrows else None
        connectors.append(
            _Connector(
                pts=pts,
                bbox=rc.bbox,
                seg_bboxes=rc.seg_bboxes,
                thickness=rc.thickness,
                start=pts[0],
                end=pts[-1],
                start_vec=start_vec,
                end_vec=end_vec,
                start_arrow=sa,
                end_arrow=ea,
            )
        )
    return connectors


def _is_strictly_above(bbox_a: BBox, bbox_b: BBox) -> bool:
    cy_a = 0.5 * (bbox_a[1] + bbox_a[3])
    cy_b = 0.5 * (bbox_b[1] + bbox_b[3])
    if abs(cy_a - cy_b) <= 1.0:
        return False
    upper, lower = (bbox_a, bbox_b) if cy_a > cy_b else (bbox_b, bbox_a)
    min_h = max(min(upper[3] - upper[1], lower[3] - lower[1]), 1.0)
    return upper[1] >= lower[3] - max(6.0, 0.5 * min_h)


def _is_top_down_org_edge(
    vec_a: Point,
    vec_b: Point,
    bbox_a: BBox,
    bbox_b: BBox,
) -> bool:
    if not _is_strictly_above(bbox_a, bbox_b):
        return False
    vert_a = abs(vec_a[1]) > abs(vec_a[0])
    vert_b = abs(vec_b[1]) > abs(vec_b[0])
    return vert_a or vert_b


def _resolve_edges_and_nodes(
    box_nodes: list[tuple[BBox, str]],
    unboxed_blocks: list[_TextBlock],
    connectors: list[_Connector],
    snap_tolerance: float,
    markers: list[BBox] | None = None,
) -> tuple[list[DiagramNode], list[DiagramEdge]]:
    targets: list[tuple[bool, BBox, str]] = [(True, bbox, label) for bbox, label in box_nodes] + [
        (False, blk.bbox, blk.text) for blk in unboxed_blocks
    ]

    if not targets:
        return [], []

    # Step 1: snap endpoints of each connector (base tolerance first, then stub/marker fallback).
    raw_snaps: list[list[int | None]] = []
    raw_dists: list[list[float]] = []
    has_unsnapped = False
    for conn in connectors:
        s0, d0 = _snap_endpoint(conn.start, conn.start_arrow, targets, snap_tolerance)
        s1, d1 = _snap_endpoint(conn.end, conn.end_arrow, targets, snap_tolerance)
        raw_snaps.append([s0, s1])
        raw_dists.append([d0, d1])
        if s0 is None or s1 is None:
            has_unsnapped = True

    if has_unsnapped and snap_tolerance > 0.0:
        marker_list = markers or []
        raw_touches = _find_endpoints_touching_connectors(connectors)
        for conn_idx, conn in enumerate(connectors):
            for end_idx in (0, 1):
                if raw_snaps[conn_idx][end_idx] is not None or raw_touches[conn_idx][end_idx]:
                    continue
                s_fb, d_fb = _snap_endpoint_stub_or_marker(
                    conn, end_idx, targets, marker_list, snap_tolerance
                )
                if s_fb is not None:
                    raw_snaps[conn_idx][end_idx] = s_fb
                    raw_dists[conn_idx][end_idx] = d_fb

    snaps: list[tuple[int | None, int | None]] = [(s0, s1) for s0, s1 in raw_snaps]
    snap_dists: list[tuple[float, float]] = [(d0, d1) for d0, d1 in raw_dists]
    direct_edges: list[tuple[int, tuple[int, int, bool, Point, Point]]] = []
    has_leftover = False

    for conn_idx, conn in enumerate(connectors):
        s0, s1 = snaps[conn_idx]
        if s0 is not None and s1 is not None and s0 != s1:
            if _crosses_intermediate_node(conn.pts, s0, s1, targets):
                continue
            has_s = conn.start_arrow is not None
            has_e = conn.end_arrow is not None
            if has_s and not has_e:
                direct_edges.append((conn_idx, (s1, s0, True, conn.end_vec, conn.start_vec)))
            elif has_e and not has_s:
                direct_edges.append((conn_idx, (s0, s1, True, conn.start_vec, conn.end_vec)))
            elif has_s and has_e:
                direct_edges.append((conn_idx, (s0, s1, True, conn.start_vec, conn.end_vec)))
                direct_edges.append((conn_idx, (s1, s0, True, conn.end_vec, conn.start_vec)))
            else:
                direct_edges.append((conn_idx, (s0, s1, False, conn.start_vec, conn.end_vec)))
        else:
            has_leftover = True

    # Step 2: resolve split elbows and org-chart T-bar / vertical-comb trees.
    component_edges: list[tuple[int, int, bool, Point, Point]] = []
    resolved_comp_connectors: set[int] = set()
    if has_leftover and len(connectors) >= 2:
        n_conn = len(connectors)
        adj: list[list[int]] = [[] for _ in range(n_conn)]
        end_touches_other: list[list[bool]] = [[False, False] for _ in range(n_conn)]
        for idx, ci in enumerate(connectors):
            s0, s1 = snaps[idx]
            d_node_0, d_node_1 = snap_dists[idx]
            for jdx, cj in enumerate(connectors):
                if idx == jdx:
                    continue
                max_pad = 0.5 * (ci.thickness + cj.thickness) + 4.0
                if _dist_bbox_to_bbox(ci.bbox, cj.bbox) > max(6.0, max_pad):
                    continue
                crosses = _thin_rect_crosses_interior(
                    ci.pts, ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                )
                hit_s, ds, end_s, hit_e, de, end_e = _pair_connector_touch(ci, cj)
                if crosses or hit_s or hit_e:
                    adj[idx].append(jdx)
                    adj[jdx].append(idx)
                if hit_s or hit_e:
                    if hit_s and (s0 is None or end_s is None or ds < d_node_0 - 0.5):
                        end_touches_other[idx][0] = True
                    if hit_e and (s1 is None or end_e is None or de < d_node_1 - 0.5):
                        end_touches_other[idx][1] = True

        visited = [False] * n_conn
        for start_i in range(n_conn):
            if visited[start_i] or not adj[start_i]:
                continue
            stack = [start_i]
            visited[start_i] = True
            comp: list[int] = []
            while stack:
                cur = stack.pop()
                comp.append(cur)
                for nxt in adj[cur]:
                    if not visited[nxt]:
                        visited[nxt] = True
                        stack.append(nxt)

            if not any(snaps[c][0] is None or snaps[c][1] is None for c in comp):
                continue

            # Collect leaf/free endpoints attached to nodes.
            attachments: list[tuple[int, bool, Point, Point]] = []
            for c_idx in comp:
                s0, s1 = snaps[c_idx]
                s_touch, e_touch = end_touches_other[c_idx]
                conn = connectors[c_idx]
                if s0 is not None and not s_touch:
                    attachments.append(
                        (s0, conn.start_arrow is not None, conn.start, conn.start_vec)
                    )
                if s1 is not None and not e_touch:
                    attachments.append((s1, conn.end_arrow is not None, conn.end, conn.end_vec))

            # Deduplicate by target node id.
            by_node: dict[int, tuple[bool, Point, Point]] = {}
            for nid, has_arr, pt, vec in attachments:
                prev = by_node.get(nid)
                if prev is None or (has_arr and not prev[0]):
                    by_node[nid] = (has_arr, pt, vec)

            if len(by_node) < 2:
                continue

            node_items = list(by_node.items())
            dst_nodes = [(nid, vec) for nid, (has_arr, _pt, vec) in node_items if has_arr]
            src_nodes = [(nid, vec) for nid, (has_arr, _pt, vec) in node_items if not has_arr]

            emitted_before = len(component_edges)
            if dst_nodes and src_nodes:
                for sid, svec in src_nodes:
                    for did, dvec in dst_nodes:
                        if sid != did:
                            component_edges.append((sid, did, True, svec, dvec))
            elif len(node_items) == 2 and not dst_nodes:
                (n0, (_, _, v0)), (n1, (_, _, v1)) = node_items
                if n0 != n1:
                    component_edges.append((n0, n1, False, v0, v1))
            elif len(node_items) >= 3 and not dst_nodes:
                # Tree bus (T-bar or vertical comb): unique top-most parent above children.
                ordered = sorted(
                    node_items,
                    key=lambda item: -_bbox_center(targets[item[0]][1])[1],
                )
                parent_id, (_, _, p_vec) = ordered[0]
                parent_bbox = targets[parent_id][1]
                children = ordered[1:]
                all_below = all(
                    _is_strictly_above(parent_bbox, targets[cid][1])
                    and _bbox_center(parent_bbox)[1] > _bbox_center(targets[cid][1])[1]
                    for cid, _ in children
                )
                has_vertical_attach = abs(p_vec[1]) > abs(p_vec[0]) or all(
                    abs(c_vec[1]) > abs(c_vec[0]) for _cid, (_, _, c_vec) in children
                )
                if all_below and has_vertical_attach:
                    for cid, (_, _, c_vec) in children:
                        if cid != parent_id:
                            component_edges.append((parent_id, cid, False, p_vec, c_vec))
            if len(component_edges) > emitted_before:
                resolved_comp_connectors.update(comp)

    raw_edges = [
        edge for conn_idx, edge in direct_edges if conn_idx not in resolved_comp_connectors
    ] + component_edges
    if not raw_edges:
        nodes_only = [
            DiagramNode(id=idx, bbox=bbox, label=label)
            for idx, (bbox, label) in enumerate(box_nodes)
        ]
        return nodes_only, []

    # Step 3: apply vertical-only org-chart directionality when arrowless connectors
    # connect upper parent nodes to strictly lower child nodes.
    arrowless = [e for e in raw_edges if not e[2]]
    all_vertical = bool(arrowless) and all(
        _is_top_down_org_edge(v_a, v_b, targets[a][1], targets[b][1])
        for a, b, _dir, v_a, v_b in arrowless
    )

    oriented_edges: list[tuple[int, int, bool]] = []
    for a, b, is_dir, _va, _vb in raw_edges:
        if is_dir:
            oriented_edges.append((a, b, True))
        elif all_vertical:
            cy_a = _bbox_center(targets[a][1])[1]
            cy_b = _bbox_center(targets[b][1])[1]
            if cy_a >= cy_b:
                oriented_edges.append((a, b, True))
            else:
                oriented_edges.append((b, a, True))
        else:
            oriented_edges.append((a, b, False))

    used_target_ids: set[int] = {
        idx for idx, (is_box, _bbox, _label) in enumerate(targets) if is_box
    }
    for src, dst, _ in oriented_edges:
        used_target_ids.add(src)
        used_target_ids.add(dst)

    sorted_target_ids = sorted(
        used_target_ids,
        key=lambda idx: (-targets[idx][1][3], targets[idx][1][0]),
    )
    id_map = {old_idx: new_idx for new_idx, old_idx in enumerate(sorted_target_ids)}
    final_nodes = [
        DiagramNode(id=id_map[old_idx], bbox=targets[old_idx][1], label=targets[old_idx][2])
        for old_idx in sorted_target_ids
    ]
    final_edges: list[DiagramEdge] = []
    seen_edges: set[tuple[int, int, bool]] = set()
    for src, dst, is_dir in oriented_edges:
        if src not in id_map or dst not in id_map or src == dst:
            continue
        mapped_src = id_map[src]
        mapped_dst = id_map[dst]
        edge_key = (
            (mapped_src, mapped_dst, True)
            if is_dir
            else (min(mapped_src, mapped_dst), max(mapped_src, mapped_dst), False)
        )
        if edge_key in seen_edges:
            continue
        seen_edges.add(edge_key)
        final_edges.append(DiagramEdge(src=mapped_src, dst=mapped_dst, directed=is_dir))
    return final_nodes, final_edges


def _extract_page_diagram(
    page: Any,
    page_num: int,
    raw: Any,
    snap_tolerance: float,
) -> PageDiagram | None:
    page_w = float(page.get_width()) if hasattr(page, "get_width") else 612.0
    page_h = float(page.get_height()) if hasattr(page, "get_height") else 792.0

    text_pieces: list[_TextPiece] = []
    subpaths: list[_Subpath] = []

    textpage = page.get_textpage()
    try:
        for obj in page.get_objects():
            obj_type = getattr(obj, "type", None)
            if obj_type == _PAGEOBJ_TEXT:
                bounds = _obj_bounds(obj)
                if bounds is None:
                    continue
                txt = _extract_text_obj_str(obj, textpage, bounds)
                cleaned = txt.replace("\r", " ").replace("\n", " ").replace("\t", " ")
                if cleaned.strip():
                    text_pieces.append(_TextPiece(bbox=bounds, raw_text=cleaned))
            elif obj_type == _PAGEOBJ_PATH:
                subpaths.extend(_extract_path_subpaths(obj, raw))
    finally:
        with contextlib.suppress(Exception):
            textpage.close()

    blocks = _group_text_blocks(text_pieces)

    raw_boxes: list[BBox] = []
    arrowheads: list[_Subpath] = []
    pointer_markers: list[BBox] = []
    raw_connectors: list[_RawConnector] = []

    for sp in subpaths:
        if _is_thin_rect_connector(sp, text_pieces):
            raw_connectors.append(_thin_rect_to_raw_connector(sp))
            continue

        w, h = sp.width, sp.height
        if w < 12.0 and h < 12.0:
            if len(sp.pts) == 2 and sp.stroke != 0 and sp.fillmode == 0:
                raw_connectors.append(
                    _RawConnector(pts=sp.pts, bbox=sp.bbox, seg_bboxes=(), thickness=0.0)
                )
            elif _is_arrowhead(sp):
                arrowheads.append(sp)
            elif _is_pointer_marker(sp):
                pointer_markers.append(sp.bbox)
            continue

        if _is_box_candidate(sp, page_w, page_h):
            raw_boxes.append(sp.bbox)
            continue

        if (not sp.is_closed or len(sp.raw_vertices) == 2) and (
            math.hypot(sp.pts[-1][0] - sp.pts[0][0], sp.pts[-1][1] - sp.pts[0][1]) >= 1.0
            or max(w, h) >= 2.0
        ):
            raw_connectors.append(
                _RawConnector(pts=sp.pts, bbox=sp.bbox, seg_bboxes=(), thickness=0.0)
            )

    deduped_boxes = _deduplicate_boxes(raw_boxes, page_w, page_h)
    table_grid_bboxes = _find_table_grid_bboxes(deduped_boxes)
    filtered_connectors = [
        rc
        for rc in raw_connectors
        if not _is_table_rule_or_border(
            rc,
            deduped_boxes,
            table_grid_bboxes,
            blocks,
            _endpoint_near_arrowhead(rc, arrowheads, snap_tolerance),
        )
    ]
    merged_connectors = _merge_collinear_connectors(filtered_connectors, deduped_boxes)
    chained_connectors = _chain_elbow_connectors(merged_connectors, deduped_boxes)

    box_nodes, unboxed_blocks = _assign_text_to_boxes(deduped_boxes, blocks)
    connectors = _build_connectors(chained_connectors, arrowheads, snap_tolerance)
    markers = [ah.bbox for ah in arrowheads] + pointer_markers
    nodes, edges = _resolve_edges_and_nodes(
        box_nodes, unboxed_blocks, connectors, snap_tolerance, markers=markers
    )
    if not nodes and not edges:
        return None
    return PageDiagram(page=page_num, nodes=nodes, edges=edges)


def extract_diagram(
    pdf_bytes: bytes,
    *,
    snap_tolerance: float = DEFAULT_SNAP_TOLERANCE,
) -> list[PageDiagram]:
    """Extract vector-diagram graphs from each page of ``pdf_bytes``.

    Returns an empty list if ``pypdfium2`` is not importable, ``pdf_bytes`` is
    empty/invalid, or no page contains diagram nodes/edges. Never raises.
    """
    if not pdf_bytes:
        return []
    mods = _pdfium_modules()
    if mods is None:
        return []
    pdfium, raw = mods
    tol = max(0.0, float(snap_tolerance))
    diagrams: list[PageDiagram] = []

    try:
        doc = pdfium.PdfDocument(pdf_bytes)
    except Exception:
        return []

    try:
        num_pages = len(doc)
        for page_idx in range(num_pages):
            try:
                page = doc[page_idx]
            except Exception:
                continue
            try:
                diag = _extract_page_diagram(page, page_idx + 1, raw, tol)
                if diag is not None:
                    diagrams.append(diag)
            except Exception:
                continue
            finally:
                with contextlib.suppress(Exception):
                    page.close()
    except Exception:
        return []
    finally:
        with contextlib.suppress(Exception):
            doc.close()

    return diagrams
