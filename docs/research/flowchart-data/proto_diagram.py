"""Prototype two-layer style-aware stream + junction-graph PDF diagram extractor (Brief 411).

Reuses low-level geometry & text helpers from ``voice_agent.rag.pdf_diagram``
and replaces connector extraction, stitching, merging, chaining, and edge resolution.
"""

from __future__ import annotations

import contextlib
import ctypes
import math
import sys
from dataclasses import dataclass, field
from typing import Any

sys.path.insert(0, "/home/anthony.martin.navarez/AI-231-ME4-v2/src")
from voice_agent.rag import pdf_diagram as base

BBox = base.BBox
Point = base.Point


@dataclass(frozen=True)
class PathStyle:
    is_thin_rect: bool = False
    is_dashed: bool = False
    stroke_width: float = 0.0
    color_rgb: tuple[int, int, int] | None = None


@dataclass(frozen=True)
class SubpathEx:
    sp: base._Subpath
    style: PathStyle
    stream_idx: int


@dataclass(frozen=True)
class RawConnEx:
    pts: list[Point]
    bbox: BBox
    seg_bboxes: tuple[BBox, ...]
    thickness: float
    style: PathStyle
    has_bezier: bool
    stream_start: int
    stream_end: int


@dataclass(frozen=True)
class ConnEx:
    pts: list[Point]
    bbox: BBox
    seg_bboxes: tuple[BBox, ...]
    thickness: float
    style: PathStyle
    has_bezier: bool
    start: Point
    end: Point
    start_vec: Point
    end_vec: Point
    start_arrow: BBox | None = None
    end_arrow: BBox | None = None


@dataclass(frozen=True)
class PageDiagramEx:
    page: int
    nodes: list[base.DiagramNode] = field(default_factory=list)
    edges: list[base.DiagramEdge] = field(default_factory=list)
    ambiguous_components: int = 0
    unresolved_connectors: int = 0
    direct_edges_count: int = 0
    bus_edges_count: int = 0

    def to_base(self) -> base.PageDiagram:
        return base.PageDiagram(page=self.page, nodes=self.nodes, edges=self.edges)

    def to_text(self) -> str:
        # Confidence gate: suppress page if ambiguity ratio is too high.
        total_units = len(self.edges) + self.ambiguous_components
        if total_units > 0 and self.ambiguous_components / total_units > 0.25:
            return ""
        return self.to_base().to_text()


def _extract_path_style(obj: Any, raw: Any, *, is_thin_rect: bool) -> PathStyle:
    sw = 0.0
    is_dashed = False
    color_rgb: tuple[int, int, int] | None = None
    try:
        get_sw = getattr(raw, "FPDFPageObj_GetStrokeWidth", None)
        if callable(get_sw):
            v = ctypes.c_float(0.0)
            if get_sw(obj.raw, ctypes.byref(v)):
                sw = round(float(v.value), 2)
    except Exception:
        pass
    try:
        get_dc = getattr(raw, "FPDFPageObj_GetDashCount", None)
        if callable(get_dc):
            dc = int(get_dc(obj.raw))
            is_dashed = dc > 0
    except Exception:
        pass
    try:
        fn_name = "FPDFPageObj_GetFillColor" if is_thin_rect else "FPDFPageObj_GetStrokeColor"
        get_col = getattr(raw, fn_name, None)
        if callable(get_col):
            r, g, b, a = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
            if get_col(obj.raw, ctypes.byref(r), ctypes.byref(g), ctypes.byref(b), ctypes.byref(a)):
                color_rgb = (int(r.value), int(g.value), int(b.value))
    except Exception:
        pass
    return PathStyle(
        is_thin_rect=is_thin_rect,
        is_dashed=is_dashed,
        stroke_width=sw,
        color_rgb=color_rgb,
    )


def _styles_compatible(a: PathStyle, b: PathStyle) -> bool:
    if a.is_thin_rect != b.is_thin_rect:
        return False
    if a.is_dashed != b.is_dashed:
        return False
    if a.stroke_width > 0.0 and b.stroke_width > 0.0:
        if abs(a.stroke_width - b.stroke_width) > max(1.0, 0.5 * min(a.stroke_width, b.stroke_width)):
            return False
    if a.color_rgb is not None and b.color_rgb is not None:
        if max(abs(x - y) for x, y in zip(a.color_rgb, b.color_rgb, strict=True)) > 40:
            return False
    return True


def _extract_subpaths_fixed(obj: Any, raw: Any) -> list[base._Subpath]:
    """Same as base._extract_path_subpaths, but 2-vertex open lines are never marked closed."""
    sps = base._extract_path_subpaths(obj, raw)
    out: list[base._Subpath] = []
    for sp in sps:
        if sp.is_closed and len(sp.raw_vertices) == 2 and sp.fillmode == 0 and sp.stroke != 0:
            # 2-vertex stroked segment (e.g. 1-pt vertical stub) should not be treated as closed.
            out.append(
                base._Subpath(
                    pts=sp.pts,
                    raw_vertices=sp.raw_vertices,
                    bbox=sp.bbox,
                    n_segments=sp.n_segments,
                    is_closed=False,
                    has_bezier=sp.has_bezier,
                    fillmode=sp.fillmode,
                    stroke=sp.stroke,
                )
            )
        else:
            out.append(sp)
    return out


def _stitch_stream_polylines(
    segments: list[RawConnEx],
    boxes: list[BBox],
    arrowheads: list[base._Subpath],
    *,
    enable_stream_stitch: bool = True,
) -> list[RawConnEx]:
    """Layer 1: stitch consecutive open stroked segments in PDF stream order."""
    if not enable_stream_stitch or len(segments) < 2:
        return list(segments)

    out: list[RawConnEx] = []
    cur: RawConnEx | None = None

    for seg in segments:
        can_extend = False
        if (
            cur is not None
            and not cur.style.is_thin_rect
            and not seg.style.is_thin_rect
            and not cur.has_bezier
            and not seg.has_bezier
            and seg.stream_start == cur.stream_end + 1
            and _styles_compatible(cur.style, seg.style)
            and len(seg.pts) >= 2
        ):
            p_end = cur.pts[-1]
            p_next = seg.pts[0]
            if (
                math.hypot(p_end[0] - p_next[0], p_end[1] - p_next[1]) <= 0.75
                and not base._point_inside_any_box(p_end, boxes, margin=-1.5)
            ):
                # Reject 180-degree fold-back onto the same segment.
                v1 = (cur.pts[-1][0] - cur.pts[-2][0], cur.pts[-1][1] - cur.pts[-2][1])
                v2 = (seg.pts[1][0] - seg.pts[0][0], seg.pts[1][1] - seg.pts[0][1])
                l1, l2 = math.hypot(*v1), math.hypot(*v2)
                if l1 > 1e-4 and l2 > 1e-4:
                    cos_a = (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)
                    if cos_a > -0.98:
                        can_extend = True
        if can_extend and cur is not None:
            new_pts = list(cur.pts) + list(seg.pts[1:])
            cur = RawConnEx(
                pts=new_pts,
                bbox=base._points_bbox(new_pts),
                seg_bboxes=cur.seg_bboxes + seg.seg_bboxes,
                thickness=max(cur.thickness, seg.thickness),
                style=cur.style,
                has_bezier=False,
                stream_start=cur.stream_start,
                stream_end=seg.stream_end,
            )
        else:
            if cur is not None:
                out.append(cur)
            cur = seg
    if cur is not None:
        out.append(cur)
    return out


def _try_merge_collinear_safe(
    a: RawConnEx,
    b: RawConnEx,
    boxes: list[BBox],
    all_segments: list[RawConnEx],
) -> RawConnEx | None:
    """Merge ONLY end-to-end collinear abutments of same style (never deep overlaps!)."""
    if not _styles_compatible(a.style, b.style):
        return None
    if a.has_bezier or b.has_bezier or len(a.pts) != 2 or len(b.pts) != 2:
        return None
    (ax1, ay1), (ax2, ay2) = a.pts
    (bx1, by1), (bx2, by2) = b.pts
    trans_tol = max(2.0, 0.5 * (a.thickness + b.thickness) + 0.5)
    long_tol = 2.5
    overlap_tol = max(2.5, 0.5 * (a.thickness + b.thickness) + 1.0)

    def _has_transverse(jpt: Point, is_vert: bool) -> bool:
        pair_thick = max(a.thickness, b.thickness)
        tol = max(2.5, 0.5 * pair_thick + 2.0)
        min_span = max(3.0, pair_thick + 0.5)
        for other in all_segments:
            if other is a or other is b or not _styles_compatible(a.style, other.style):
                continue
            ol, ob, or_, ot = other.bbox
            if is_vert:
                if or_ - ol <= min_span:
                    continue
            elif ot - ob <= min_span:
                continue
            otol = max(tol, 0.5 * (pair_thick + other.thickness) + 1.5)
            if base._dist_point_to_polyline(jpt, other.pts) <= otol:
                return True
        return False

    a_horiz = abs(ay1 - ay2) <= 1.5 and abs(ax1 - ax2) >= 1.5
    b_horiz = abs(by1 - by2) <= 1.5 and abs(bx1 - bx2) >= 1.5
    if a_horiz and b_horiz:
        ay, by = 0.5 * (ay1 + ay2), 0.5 * (by1 + by2)
        if abs(ay - by) > trans_tol:
            return None
        alo, ahi = min(ax1, ax2), max(ax1, ax2)
        blo, bhi = min(bx1, bx2), max(bx1, bx2)
        gap = max(alo, blo) - min(ahi, bhi)
        if gap > long_tol or gap < -overlap_tol:
            return None
        mid_y = 0.5 * (ay + by)
        mid_x = 0.5 * (max(alo, blo) + min(ahi, bhi))
        if gap > 0.0 and base._point_inside_any_box((mid_x, mid_y), boxes):
            return None
        if _has_transverse((mid_x, mid_y), False):
            return None
        new_pts = [(min(alo, blo), mid_y), (max(ahi, bhi), mid_y)]
        return RawConnEx(
            pts=new_pts,
            bbox=base._points_bbox(new_pts),
            seg_bboxes=a.seg_bboxes + b.seg_bboxes,
            thickness=max(a.thickness, b.thickness),
            style=a.style,
            has_bezier=False,
            stream_start=min(a.stream_start, b.stream_start),
            stream_end=max(a.stream_end, b.stream_end),
        )

    a_vert = abs(ax1 - ax2) <= 1.5 and abs(ay1 - ay2) >= 1.5
    b_vert = abs(bx1 - bx2) <= 1.5 and abs(by1 - by2) >= 1.5
    if a_vert and b_vert:
        ax, bx = 0.5 * (ax1 + ax2), 0.5 * (bx1 + bx2)
        if abs(ax - bx) > trans_tol:
            return None
        alo, ahi = min(ay1, ay2), max(ay1, ay2)
        blo, bhi = min(by1, by2), max(by1, by2)
        gap = max(alo, blo) - min(ahi, bhi)
        if gap > long_tol or gap < -overlap_tol:
            return None
        mid_x = 0.5 * (ax + bx)
        mid_y = 0.5 * (max(alo, blo) + min(ahi, bhi))
        if gap > 0.0 and base._point_inside_any_box((mid_x, mid_y), boxes):
            return None
        if _has_transverse((mid_x, mid_y), True):
            return None
        new_pts = [(mid_x, min(alo, blo)), (mid_x, max(ahi, bhi))]
        return RawConnEx(
            pts=new_pts,
            bbox=base._points_bbox(new_pts),
            seg_bboxes=a.seg_bboxes + b.seg_bboxes,
            thickness=max(a.thickness, b.thickness),
            style=a.style,
            has_bezier=False,
            stream_start=min(a.stream_start, b.stream_start),
            stream_end=max(a.stream_end, b.stream_end),
        )
    return None


def _merge_collinear_safe(segments: list[RawConnEx], boxes: list[BBox]) -> list[RawConnEx]:
    items = list(segments)
    changed = True
    while changed:
        changed = False
        next_items: list[RawConnEx] = []
        used = [False] * len(items)
        for i in range(len(items)):
            if used[i]:
                continue
            cur = items[i]
            if len(cur.pts) == 2 and not cur.has_bezier:
                for j in range(i + 1, len(items)):
                    if used[j] or len(items[j].pts) != 2 or items[j].has_bezier:
                        continue
                    merged = _try_merge_collinear_safe(cur, items[j], boxes, items)
                    if merged is not None:
                        cur = merged
                        used[j] = True
                        changed = True
            used[i] = True
            next_items.append(cur)
        items = next_items
    return items


def _is_orthogonal_t_junction(
    ci: ConnEx,
    cj: ConnEx,
    junction_dots: list[BBox],
) -> bool:
    """Return True if orthogonal thin-rects form a T-junction OR dotted X-crossing (NOT plain X)."""
    if not ci.seg_bboxes or not cj.seg_bboxes or len(ci.pts) < 2 or len(cj.pts) < 2:
        return False
    pad = 0.5 * (ci.thickness + cj.thickness) + 2.0
    end_tol = max(base._JUNCTION_TOLERANCE, pad)
    for idx in range(len(ci.pts) - 1):
        (ix1, iy1), (ix2, iy2) = ci.pts[idx], ci.pts[idx + 1]
        ci_v = abs(ix1 - ix2) <= 1.5 and abs(iy1 - iy2) >= 2.0
        ci_h = abs(iy1 - iy2) <= 1.5 and abs(ix1 - ix2) >= 2.0
        if not (ci_v or ci_h):
            continue
        for jdx in range(len(cj.pts) - 1):
            (jx1, jy1), (jx2, jy2) = cj.pts[jdx], cj.pts[jdx + 1]
            if ci_v and abs(jy1 - jy2) <= 1.5 and abs(jx1 - jx2) >= 2.0:
                cx = 0.5 * (ix1 + ix2)
                cy_lo, cy_hi = min(iy1, iy2), max(iy1, iy2)
                jy = 0.5 * (jy1 + jy2)
                jx_lo, jx_hi = min(jx1, jx2), max(jx1, jx2)
                if (cy_lo - pad <= jy <= cy_hi + pad) and (jx_lo + end_tol < cx < jx_hi - end_tol):
                    # True T-junction if ci terminates near jy; otherwise 4-way X-crossing.
                    if min(abs(jy - cy_lo), abs(jy - cy_hi)) <= end_tol:
                        return True
                    if _has_junction_dot((cx, jy), junction_dots):
                        return True
            if ci_h and abs(jx1 - jx2) <= 1.5 and abs(jy1 - jy2) >= 2.0:
                cy = 0.5 * (iy1 + iy2)
                cx_lo, cx_hi = min(ix1, ix2), max(ix1, ix2)
                jx = 0.5 * (jx1 + jx2)
                jy_lo, jy_hi = min(jy1, jy2), max(jy1, jy2)
                if (cx_lo - pad <= jx <= cx_hi + pad) and (jy_lo + end_tol < cy < jy_hi - end_tol):
                    if min(abs(jx - cx_lo), abs(jx - cx_hi)) <= end_tol:
                        return True
                    if _has_junction_dot((jx, cy), junction_dots):
                        return True
    return False


def _has_junction_dot(pt: Point, junction_dots: list[BBox]) -> bool:
    for dot in junction_dots:
        cx, cy = base._bbox_center(dot)
        if math.hypot(cx - pt[0], cy - pt[1]) <= 3.5:
            return True
    return False


def _dotted_segment_crossing(
    ci: ConnEx,
    cj: ConnEx,
    junction_dots: list[BBox],
) -> bool:
    """Return True if two stroked segments cross at a point with an explicit junction dot."""
    if not junction_dots:
        return False
    for dot in junction_dots:
        dpt = base._bbox_center(dot)
        if (
            base._dist_point_to_polyline(dpt, ci.pts) <= 3.5
            and base._dist_point_to_polyline(dpt, cj.pts) <= 3.5
        ):
            return True
    return False


def _chain_elbows_safe(segments: list[RawConnEx], boxes: list[BBox]) -> list[RawConnEx]:
    """Degree-2 elbow chaining restricted to style-compatible non-Bezier segments."""
    items = list(segments)
    changed = True
    while changed and len(items) >= 2:
        changed = False
        n = len(items)
        has_interior = [False] * n
        end_links: dict[tuple[int, int], list[tuple[int, int | None]]] = {}

        for i in range(n):
            ci = items[i]
            if ci.has_bezier:
                continue
            for j in range(n):
                if i == j:
                    continue
                cj = items[j]
                if cj.has_bezier or not _styles_compatible(ci.style, cj.style):
                    continue
                max_pad = 0.5 * (ci.thickness + cj.thickness) + 4.0
                if base._dist_bbox_to_bbox(ci.bbox, cj.bbox) > max(6.0, max_pad):
                    continue
                if base._thin_rect_crosses_interior(
                    ci.pts, ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                ):
                    has_interior[j] = True
                hs, ds, es = base._point_touches_connector(
                    ci.pts[0], ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                )
                he, de, ee = base._point_touches_connector(
                    ci.pts[-1], ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                )
                if hs and he:
                    if ds <= de:
                        he = False
                    else:
                        hs = False
                if hs:
                    end_links.setdefault((i, 0), []).append((j, es))
                    if es is None:
                        has_interior[j] = True
                if he:
                    end_links.setdefault((i, 1), []).append((j, ee))
                    if ee is None:
                        has_interior[j] = True

        merged_pair: tuple[int, int, int, int] | None = None
        for i in range(n):
            if has_interior[i] or items[i].has_bezier:
                continue
            for end_i in (0, 1):
                links_i = end_links.get((i, end_i), [])
                if len(links_i) != 1:
                    continue
                j, end_j = links_i[0]
                if j <= i or end_j is None or has_interior[j] or items[j].has_bezier:
                    continue
                links_j = end_links.get((j, end_j), [])
                if len(links_j) != 1 or links_j[0] != (i, end_i):
                    continue
                pt_i = items[i].pts[0] if end_i == 0 else items[i].pts[-1]
                pt_j = items[j].pts[0] if end_j == 0 else items[j].pts[-1]
                if base._point_inside_any_box(pt_i, boxes, margin=-1.5) or base._point_inside_any_box(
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
            combined = RawConnEx(
                pts=combined_pts,
                bbox=base._points_bbox(combined_pts),
                seg_bboxes=items[i].seg_bboxes + items[j].seg_bboxes,
                thickness=max(items[i].thickness, items[j].thickness),
                style=items[i].style,
                has_bezier=False,
                stream_start=min(items[i].stream_start, items[j].stream_start),
                stream_end=max(items[i].stream_end, items[j].stream_end),
            )
            items = [items[k] for k in range(n) if k not in (i, j)]
            items.append(combined)
            changed = True
    return items


def _build_connectors_ex(
    raw_connectors: list[RawConnEx],
    arrowheads: list[base._Subpath],
    snap_tolerance: float,
) -> list[ConnEx]:
    start_arrows: dict[int, tuple[float, BBox]] = {}
    end_arrows: dict[int, tuple[float, BBox]] = {}

    for ah in arrowheads:
        best_conn, best_end, best_dist = -1, -1, float("inf")
        for idx, rc in enumerate(raw_connectors):
            p0, p1 = rc.pts[0], rc.pts[-1]
            d0 = base._dist_bbox_to_bbox((p0[0], p0[1], p0[0], p0[1]), ah.bbox)
            d1 = base._dist_bbox_to_bbox((p1[0], p1[1], p1[0], p1[1]), ah.bbox)
            if d0 <= snap_tolerance and d0 < best_dist:
                best_dist, best_conn, best_end = d0, idx, 0
            if d1 <= snap_tolerance and d1 < best_dist:
                best_dist, best_conn, best_end = d1, idx, 1
        if best_conn >= 0:
            target_map = start_arrows if best_end == 0 else end_arrows
            prev = target_map.get(best_conn)
            if prev is None or best_dist < prev[0]:
                target_map[best_conn] = (best_dist, ah.bbox)

    out: list[ConnEx] = []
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
        out.append(
            ConnEx(
                pts=pts,
                bbox=rc.bbox,
                seg_bboxes=rc.seg_bboxes,
                thickness=rc.thickness,
                style=rc.style,
                has_bezier=rc.has_bezier,
                start=pts[0],
                end=pts[-1],
                start_vec=start_vec,
                end_vec=end_vec,
                start_arrow=start_arrows[idx][1] if idx in start_arrows else None,
                end_arrow=end_arrows[idx][1] if idx in end_arrows else None,
            )
        )
    return out


def _resolve_edges_ex(
    box_nodes: list[tuple[BBox, str]],
    unboxed_blocks: list[base._TextBlock],
    connectors: list[ConnEx],
    snap_tolerance: float,
    markers: list[BBox],
    junction_dots: list[BBox],
) -> tuple[list[base.DiagramNode], list[base.DiagramEdge], int, int, int, int]:
    targets: list[tuple[bool, BBox, str]] = [(True, b, l) for b, l in box_nodes] + [
        (False, blk.bbox, blk.text) for blk in unboxed_blocks
    ]
    if not targets:
        return [], [], 0, 0, 0, 0

    # Step 1: Snap endpoints (base tolerance, then stub/marker fallback for non-junction ends).
    raw_snaps: list[list[int | None]] = []
    raw_dists: list[list[float]] = []
    has_unsnapped = False
    for conn in connectors:
        s0, d0 = base._snap_endpoint(conn.start, conn.start_arrow, targets, snap_tolerance)
        s1, d1 = base._snap_endpoint(conn.end, conn.end_arrow, targets, snap_tolerance)
        raw_snaps.append([s0, s1])
        raw_dists.append([d0, d1])
        if s0 is None or s1 is None:
            has_unsnapped = True

    if has_unsnapped and snap_tolerance > 0.0:
        # Check which unsnapped endpoints touch another same-style connector.
        raw_touches = [[False, False] for _ in connectors]
        for i, ci in enumerate(connectors):
            for j, cj in enumerate(connectors):
                if i == j or not _styles_compatible(ci.style, cj.style):
                    continue
                max_pad = 0.5 * (ci.thickness + cj.thickness) + 4.0
                if base._dist_bbox_to_bbox(ci.bbox, cj.bbox) > max(6.0, max_pad):
                    continue
                hs, ds, _es, he, de, _ee = base._pair_connector_touch(ci, cj)  # type: ignore[arg-type]
                if hs:
                    raw_touches[i][0] = True
                if he:
                    raw_touches[i][1] = True
        for idx, conn in enumerate(connectors):
            for end_idx in (0, 1):
                if raw_snaps[idx][end_idx] is not None or raw_touches[idx][end_idx]:
                    continue
                s_fb, d_fb = base._snap_endpoint_stub_or_marker(
                    conn, end_idx, targets, markers, snap_tolerance  # type: ignore[arg-type]
                )
                if s_fb is not None:
                    raw_snaps[idx][end_idx] = s_fb
                    raw_dists[idx][end_idx] = d_fb

    snaps: list[tuple[int | None, int | None]] = [(s0, s1) for s0, s1 in raw_snaps]

    # Partition connectors into SEALED atomic direct connectors vs UNRESOLVED network segments.
    # Rule: any connector whose BOTH ends snap to distinct nodes (and doesn't cross a box)
    # is SEALED unless it is arrowless AND an unsnapped same-style segment T-junctions onto its interior.
    unsnapped_idxs = [i for i, (s0, s1) in enumerate(snaps) if s0 is None or s1 is None]

    sealed_direct_edges: list[tuple[int, int, bool, Point, Point]] = []
    sealed_directed_trunks: list[tuple[int, int, int]] = []  # (conn_idx, src_id, dst_id)
    unresolved_idxs: list[int] = []

    for idx, conn in enumerate(connectors):
        s0, s1 = snaps[idx]
        if s0 is None or s1 is None:
            unresolved_idxs.append(idx)
            continue
        if s0 == s1:
            continue
        if base._crosses_intermediate_node(conn.pts, s0, s1, targets):
            continue
        has_s = conn.start_arrow is not None
        has_e = conn.end_arrow is not None
        # Check if arrowless connector has an unsnapped same-style T-junction on its interior (rare bus).
        if not has_s and not has_e and unsnapped_idxs:
            has_t_on_interior = False
            for u_idx in unsnapped_idxs:
                cu = connectors[u_idx]
                if not _styles_compatible(conn.style, cu.style):
                    continue
                if base._dist_bbox_to_bbox(conn.bbox, cu.bbox) > 6.0:
                    continue
                us0, us1 = snaps[u_idx]
                for end_u, pt_u in ((0, cu.start), (1, cu.end)):
                    if (us0 if end_u == 0 else us1) is not None:
                        continue
                    hit, _d, end_on_c = base._point_touches_connector(
                        pt_u, cu.thickness, cu.seg_bboxes, conn.pts, conn.thickness, conn.seg_bboxes
                    )
                    if hit and end_on_c is None:
                        has_t_on_interior = True
                        break
                if has_t_on_interior:
                    break
            if has_t_on_interior:
                unresolved_idxs.append(idx)
                continue

        # SEALED direct edge!
        if has_s and not has_e:
            sealed_direct_edges.append((s1, s0, True, conn.end_vec, conn.start_vec))
            sealed_directed_trunks.append((idx, s1, s0))
        elif has_e and not has_s:
            sealed_direct_edges.append((s0, s1, True, conn.start_vec, conn.end_vec))
            sealed_directed_trunks.append((idx, s0, s1))
        elif has_s and has_e:
            sealed_direct_edges.append((s0, s1, True, conn.start_vec, conn.end_vec))
            sealed_direct_edges.append((s1, s0, True, conn.end_vec, conn.start_vec))
        else:
            sealed_direct_edges.append((s0, s1, False, conn.start_vec, conn.end_vec))

    # Step 2: Style-aware Junction Graph over UNRESOLVED connectors only.
    component_edges: list[tuple[int, int, bool, Point, Point]] = []
    ambiguous_components = 0
    resolved_unresolved: set[int] = set()

    if unresolved_idxs:
        m = len(unresolved_idxs)
        adj: list[list[int]] = [[] for _ in range(m)]
        end_touches_other: list[list[bool]] = [[False, False] for _ in range(m)]

        for li in range(m):
            i = unresolved_idxs[li]
            ci = connectors[i]
            s0_i, s1_i = snaps[i]
            for lj in range(li + 1, m):
                j = unresolved_idxs[lj]
                cj = connectors[j]
                if not _styles_compatible(ci.style, cj.style):
                    continue
                max_pad = 0.5 * (ci.thickness + cj.thickness) + 4.0
                if base._dist_bbox_to_bbox(ci.bbox, cj.bbox) > max(6.0, max_pad):
                    continue
                s0_j, s1_j = snaps[j]

                connected = False
                # (a) Thin-rect T-junction or dotted X-crossing (NEVER plain X-crossing!).
                if _is_orthogonal_t_junction(ci, cj, junction_dots) or _is_orthogonal_t_junction(
                    cj, ci, junction_dots
                ):
                    connected = True
                # (b) Explicit junction dot at stroked X-crossing.
                if _dotted_segment_crossing(ci, cj, junction_dots):
                    connected = True

                # (c) Unsnapped endpoint of ci touching cj (corner or T-junction).
                # CRITICAL: NEVER connect two segments just because both snap to the SAME node port!
                for end_i, pt_i, snap_i in ((0, ci.start, s0_i), (1, ci.end, s1_i)):
                    if snap_i is not None:
                        continue
                    hit, _d, end_on_j = base._point_touches_connector(
                        pt_i, ci.thickness, ci.seg_bboxes, cj.pts, cj.thickness, cj.seg_bboxes
                    )
                    if hit:
                        # If touching an endpoint of cj that is ALREADY snapped to a node,
                        # don't treat that node port as a free junction unless cj is unsnapped there.
                        if end_on_j is not None and (s0_j if end_on_j == 0 else s1_j) is not None:
                            continue
                        connected = True
                        end_touches_other[li][end_i] = True
                        if end_on_j is not None:
                            end_touches_other[lj][end_on_j] = True

                for end_j, pt_j, snap_j in ((0, cj.start, s0_j), (1, cj.end, s1_j)):
                    if snap_j is not None:
                        continue
                    hit, _d, end_on_i = base._point_touches_connector(
                        pt_j, cj.thickness, cj.seg_bboxes, ci.pts, ci.thickness, ci.seg_bboxes
                    )
                    if hit:
                        if end_on_i is not None and (s0_i if end_on_i == 0 else s1_i) is not None:
                            continue
                        connected = True
                        end_touches_other[lj][end_j] = True
                        if end_on_i is not None:
                            end_touches_other[li][end_on_i] = True

                if connected:
                    adj[li].append(lj)
                    adj[lj].append(li)

        visited = [False] * m
        for start_l in range(m):
            if visited[start_l]:
                continue
            stack = [start_l]
            visited[start_l] = True
            comp_local: list[int] = []
            while stack:
                cur = stack.pop()
                comp_local.append(cur)
                for nxt in adj[cur]:
                    if not visited[nxt]:
                        visited[nxt] = True
                        stack.append(nxt)

            # Collect source (non-arrow) and destination (arrow) node terminals separately.
            src_map: dict[int, tuple[Point, Point]] = {}
            dst_map: dict[int, tuple[Point, Point]] = {}
            free_unsnapped_pts: list[tuple[Point, ConnEx]] = []

            for l_idx in comp_local:
                c_idx = unresolved_idxs[l_idx]
                conn = connectors[c_idx]
                s0, s1 = snaps[c_idx]
                st, et = end_touches_other[l_idx]
                if s0 is not None:
                    if conn.start_arrow is not None:
                        dst_map.setdefault(s0, (conn.start, conn.start_vec))
                    else:
                        src_map.setdefault(s0, (conn.start, conn.start_vec))
                elif not st:
                    free_unsnapped_pts.append((conn.start, conn))

                if s1 is not None:
                    if conn.end_arrow is not None:
                        dst_map.setdefault(s1, (conn.end, conn.end_vec))
                    else:
                        src_map.setdefault(s1, (conn.end, conn.end_vec))
                elif not et:
                    free_unsnapped_pts.append((conn.end, conn))

            # Upstream trunk tap: if an unresolved arrowed branch has NO source node,
            # check if its free unsnapped tail T-junctions onto a sealed directed trunk
            # (e.g., UAI_Org_Chart lower-right chairs tapping off the Dean's vertical stem).
            if not src_map and dst_map and free_unsnapped_pts and sealed_directed_trunks:
                matched_trunk_srcs: dict[int, tuple[Point, Point]] = {}
                for pt_u, cu in free_unsnapped_pts:
                    for t_idx, t_src, _t_dst in sealed_directed_trunks:
                        ct = connectors[t_idx]
                        if not _styles_compatible(cu.style, ct.style):
                            continue
                        if base._dist_bbox_to_bbox(cu.bbox, ct.bbox) > 6.0:
                            continue
                        hit, _d, end_on_t = base._point_touches_connector(
                            pt_u, cu.thickness, cu.seg_bboxes, ct.pts, ct.thickness, ct.seg_bboxes
                        )
                        if hit and end_on_t is None:
                            # Do not tap off the arrowhead tip itself.
                            arr_pt = ct.start if ct.start_arrow is not None else ct.end
                            if math.hypot(pt_u[0] - arr_pt[0], pt_u[1] - arr_pt[1]) > 4.0:
                                matched_trunk_srcs.setdefault(t_src, (ct.start, ct.start_vec))
                if len(matched_trunk_srcs) == 1:
                    src_map.update(matched_trunk_srcs)

            all_node_ids = set(src_map) | set(dst_map)
            if len(all_node_ids) < 2:
                continue

            emitted_before = len(component_edges)
            if dst_map and src_map:
                # UNAMBIGUOUS CASES ONLY: 1-to-N fan-out OR M-to-1 fan-in.
                # NEVER emit Cartesian product when |src| >= 2 AND |dst| >= 2!
                if len(src_map) == 1:
                    sid, (_spt, svec) = next(iter(src_map.items()))
                    for did, (_dpt, dvec) in dst_map.items():
                        if sid != did:
                            component_edges.append((sid, did, True, svec, dvec))
                elif len(dst_map) == 1:
                    did, (_dpt, dvec) = next(iter(dst_map.items()))
                    for sid, (_spt, svec) in src_map.items():
                        if sid != did:
                            component_edges.append((sid, did, True, svec, dvec))
                else:
                    # Ambiguous M x N shared-bus collapse: ABSTAIN!
                    ambiguous_components += 1
            elif not dst_map and len(src_map) == 2:
                (n0, (_p0, v0)), (n1, (_p1, v1)) = list(src_map.items())
                if n0 != n1:
                    component_edges.append((n0, n1, False, v0, v1))
            elif not dst_map and len(src_map) >= 3:
                # Arrowless top-down tree bus: unique strictly-above parent with vertical attach.
                ordered = sorted(
                    src_map.items(),
                    key=lambda item: -base._bbox_center(targets[item[0]][1])[1],
                )
                parent_id, (_ppt, p_vec) = ordered[0]
                parent_bbox = targets[parent_id][1]
                children = ordered[1:]
                all_below = all(
                    base._is_strictly_above(parent_bbox, targets[cid][1])
                    and base._bbox_center(parent_bbox)[1] > base._bbox_center(targets[cid][1])[1]
                    for cid, _ in children
                )
                has_vertical_attach = abs(p_vec[1]) > abs(p_vec[0]) or all(
                    abs(c_vec[1]) > abs(c_vec[0]) for _cid, (_cpt, c_vec) in children
                )
                if all_below and has_vertical_attach:
                    for cid, (_cpt, c_vec) in children:
                        if cid != parent_id:
                            component_edges.append((parent_id, cid, False, p_vec, c_vec))
                else:
                    ambiguous_components += 1

            if len(component_edges) > emitted_before:
                for l_idx in comp_local:
                    resolved_unresolved.add(unresolved_idxs[l_idx])

    raw_edges = sealed_direct_edges + component_edges
    unresolved_left = len(unresolved_idxs) - len(resolved_unresolved)

    if not raw_edges:
        nodes_only = [
            base.DiagramNode(id=idx, bbox=bbox, label=label)
            for idx, (bbox, label) in enumerate(box_nodes)
        ]
        return nodes_only, [], ambiguous_components, unresolved_left, 0, 0

    # Step 3: Vertical org-chart directionality for arrowless connectors.
    arrowless = [e for e in raw_edges if not e[2]]
    all_vertical = bool(arrowless) and all(
        base._is_top_down_org_edge(va, vb, targets[a][1], targets[b][1])
        for a, b, _dir, va, vb in arrowless
    )

    oriented_edges: list[tuple[int, int, bool]] = []
    for a, b, is_dir, _va, _vb in raw_edges:
        if is_dir:
            oriented_edges.append((a, b, True))
        elif all_vertical:
            cy_a = base._bbox_center(targets[a][1])[1]
            cy_b = base._bbox_center(targets[b][1])[1]
            oriented_edges.append((a, b, True) if cy_a >= cy_b else (b, a, True))
        else:
            oriented_edges.append((a, b, False))

    used_ids: set[int] = {idx for idx, (is_box, _b, _l) in enumerate(targets) if is_box}
    for src, dst, _ in oriented_edges:
        used_ids.add(src)
        used_ids.add(dst)

    sorted_ids = sorted(used_ids, key=lambda idx: (-targets[idx][1][3], targets[idx][1][0]))
    id_map = {old: new for new, old in enumerate(sorted_ids)}
    final_nodes = [
        base.DiagramNode(id=id_map[old], bbox=targets[old][1], label=targets[old][2])
        for old in sorted_ids
    ]
    final_edges: list[base.DiagramEdge] = []
    seen: set[tuple[int, int, bool]] = set()
    for src, dst, is_dir in oriented_edges:
        if src not in id_map or dst not in id_map or src == dst:
            continue
        ms, md = id_map[src], id_map[dst]
        key = (ms, md, True) if is_dir else (min(ms, md), max(ms, md), False)
        if key in seen:
            continue
        seen.add(key)
        final_edges.append(base.DiagramEdge(src=ms, dst=md, directed=is_dir))

    return (
        final_nodes,
        final_edges,
        ambiguous_components,
        unresolved_left,
        len(sealed_direct_edges),
        len(component_edges),
    )


def extract_diagram_proto(
    pdf_bytes: bytes,
    *,
    snap_tolerance: float = base.DEFAULT_SNAP_TOLERANCE,
    enable_stream_stitch: bool = True,
) -> list[PageDiagramEx]:
    mods = base._pdfium_modules()
    if not pdf_bytes or mods is None:
        return []
    pdfium, raw = mods
    tol = max(0.0, float(snap_tolerance))
    out: list[PageDiagramEx] = []
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            try:
                page_w = float(page.get_width())
                page_h = float(page.get_height())
                text_pieces: list[base._TextPiece] = []
                subpaths_ex: list[SubpathEx] = []
                tp = page.get_textpage()
                try:
                    for obj_idx, obj in enumerate(page.get_objects()):
                        otype = getattr(obj, "type", None)
                        if otype == base._PAGEOBJ_TEXT:
                            b = base._obj_bounds(obj)
                            if b is not None:
                                txt = base._extract_text_obj_str(obj, tp, b)
                                cleaned = txt.replace("\r", " ").replace("\n", " ").replace("\t", " ")
                                if cleaned.strip():
                                    text_pieces.append(base._TextPiece(bbox=b, raw_text=cleaned))
                        elif otype == base._PAGEOBJ_PATH:
                            sps = _extract_subpaths_fixed(obj, raw)
                            for sp in sps:
                                is_tr = base._is_thin_rect_connector(sp, text_pieces)
                                st = _extract_path_style(obj, raw, is_thin_rect=is_tr)
                                subpaths_ex.append(SubpathEx(sp=sp, style=st, stream_idx=obj_idx))
                finally:
                    with contextlib.suppress(Exception):
                        tp.close()

                blocks = base._group_text_blocks(text_pieces)
                raw_boxes: list[BBox] = []
                arrowheads: list[base._Subpath] = []
                pointer_markers: list[BBox] = []
                junction_dots: list[BBox] = []
                raw_conns: list[RawConnEx] = []

                for item in subpaths_ex:
                    sp = item.sp
                    if base._is_thin_rect_connector(sp, text_pieces):
                        rc = base._thin_rect_to_raw_connector(sp)
                        st = PathStyle(
                            is_thin_rect=True,
                            is_dashed=item.style.is_dashed,
                            stroke_width=item.style.stroke_width,
                            color_rgb=item.style.color_rgb,
                        )
                        raw_conns.append(
                            RawConnEx(
                                pts=rc.pts,
                                bbox=rc.bbox,
                                seg_bboxes=rc.seg_bboxes,
                                thickness=rc.thickness,
                                style=st,
                                has_bezier=False,
                                stream_start=item.stream_idx,
                                stream_end=item.stream_idx,
                            )
                        )
                        continue

                    w, h = sp.width, sp.height
                    if w < 12.0 and h < 12.0:
                        if len(sp.pts) == 2 and sp.stroke != 0 and sp.fillmode == 0:
                            raw_conns.append(
                                RawConnEx(
                                    pts=sp.pts,
                                    bbox=sp.bbox,
                                    seg_bboxes=(),
                                    thickness=0.0,
                                    style=item.style,
                                    has_bezier=sp.has_bezier,
                                    stream_start=item.stream_idx,
                                    stream_end=item.stream_idx,
                                )
                            )
                        elif base._is_arrowhead(sp):
                            arrowheads.append(sp)
                        elif base._is_pointer_marker(sp):
                            pointer_markers.append(sp.bbox)
                            # Small filled dot (<= 7pt, roughly circular/square) may be a junction dot.
                            if max(w, h) <= 7.0 and min(w, h) >= 2.0 and max(w, h) <= 1.4 * min(w, h):
                                junction_dots.append(sp.bbox)
                        continue

                    if base._is_box_candidate(sp, page_w, page_h):
                        raw_boxes.append(sp.bbox)
                        continue

                    if (not sp.is_closed or len(sp.raw_vertices) == 2) and (
                        math.hypot(sp.pts[-1][0] - sp.pts[0][0], sp.pts[-1][1] - sp.pts[0][1]) >= 1.0
                        or max(w, h) >= 2.0
                    ):
                        raw_conns.append(
                            RawConnEx(
                                pts=sp.pts,
                                bbox=sp.bbox,
                                seg_bboxes=(),
                                thickness=0.0,
                                style=item.style,
                                has_bezier=sp.has_bezier,
                                stream_start=item.stream_idx,
                                stream_end=item.stream_idx,
                            )
                        )

                deduped_boxes = base._deduplicate_boxes(raw_boxes, page_w, page_h)
                table_grids = base._find_table_grid_bboxes(deduped_boxes)
                filtered = [
                    rc
                    for rc in raw_conns
                    if not base._is_table_rule_or_border(
                        base._RawConnector(rc.pts, rc.bbox, rc.seg_bboxes, rc.thickness),
                        deduped_boxes,
                        table_grids,
                        blocks,
                        base._endpoint_near_arrowhead(
                            base._RawConnector(rc.pts, rc.bbox, rc.seg_bboxes, rc.thickness),
                            arrowheads,
                            tol,
                        ),
                    )
                ]

                stitched = _stitch_stream_polylines(
                    filtered, deduped_boxes, arrowheads, enable_stream_stitch=enable_stream_stitch
                )
                merged = _merge_collinear_safe(stitched, deduped_boxes)
                chained = _chain_elbows_safe(merged, deduped_boxes)

                box_nodes, unboxed_blocks = base._assign_text_to_boxes(deduped_boxes, blocks)
                connectors = _build_connectors_ex(chained, arrowheads, tol)
                markers = [ah.bbox for ah in arrowheads] + pointer_markers
                nodes, edges, amb, unres, n_dir, n_bus = _resolve_edges_ex(
                    box_nodes, unboxed_blocks, connectors, tol, markers, junction_dots
                )
                if nodes or edges:
                    out.append(
                        PageDiagramEx(
                            page=page_idx + 1,
                            nodes=nodes,
                            edges=edges,
                            ambiguous_components=amb,
                            unresolved_connectors=unres,
                            direct_edges_count=n_dir,
                            bus_edges_count=n_bus,
                        )
                    )
            finally:
                with contextlib.suppress(Exception):
                    page.close()
    finally:
        with contextlib.suppress(Exception):
            doc.close()
    return out
