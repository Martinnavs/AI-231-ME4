"""Offline unit tests for ticket 411-A: two-layer flowchart & diagram extractor (v2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from voice_agent.rag import pdf_diagram, pdf_diagram_v2
from voice_agent.rag.convert import convert_pdf
from voice_agent.rag.pdf_diagram import DiagramEdge, DiagramNode, PageDiagram


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_pdf_bytes(page_streams: list[str]) -> bytes:
    """Build a minimal valid PDF 1.4 with one content stream per page."""
    objects: list[bytes] = []
    num_pages = len(page_streams)
    page_ids = [4 + 2 * i for i in range(num_pages)]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {num_pages} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    for idx, content in enumerate(page_streams):
        page_id = 4 + 2 * idx
        content_id = page_id + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        stream = content.encode("latin-1")
        objects.append(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj_id, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    out.extend(trailer.encode("ascii"))
    return bytes(out)


def _write_pdf(tmp_path: Path, name: str, streams: list[str]) -> bytes:
    path = tmp_path / name
    path.write_bytes(_build_pdf_bytes(streams))
    return path.read_bytes()


def _box_op(x: float, y: float, w: float, h: float, label: str) -> str:
    tx = x + 6.0
    ty = y + h * 0.5 - 3.0
    return (
        f"{x:g} {y:g} {w:g} {h:g} re S\nBT /F1 10 Tf {tx:g} {ty:g} Td ({_pdf_escape(label)}) Tj ET"
    )


def _line_op(x1: float, y1: float, x2: float, y2: float) -> str:
    return f"{x1:g} {y1:g} m {x2:g} {y2:g} l S"


def _arrow_right_op(x_tip: float, y_tip: float) -> str:
    return f"{x_tip - 6:g} {y_tip + 3:g} m {x_tip - 6:g} {y_tip - 3:g} l {x_tip:g} {y_tip:g} l f"


def _arrow_left_op(x_tip: float, y_tip: float) -> str:
    return f"{x_tip + 6:g} {y_tip + 3:g} m {x_tip + 6:g} {y_tip - 3:g} l {x_tip:g} {y_tip:g} l f"


def _arrow_down_op(x_tip: float, y_tip: float) -> str:
    return f"{x_tip - 3:g} {y_tip + 6:g} m {x_tip + 3:g} {y_tip + 6:g} l {x_tip:g} {y_tip:g} l f"


def _fill_rect_op(x: float, y: float, w: float, h: float) -> str:
    return f"{x:g} {y:g} {w:g} {h:g} re f"


def _edge_labels(diag: PageDiagram) -> set[tuple[str, str, bool]]:
    by_id = {n.id: n.label for n in diag.nodes}
    return {(by_id[e.src], by_id[e.dst], e.directed) for e in diag.edges}


def test_x_crossing_without_junction_dot_does_not_merge(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(40, 500, 60, 30, "Node A"),
            _box_op(240, 500, 60, 30, "Node B"),
            _box_op(140, 600, 60, 30, "Node C"),
            _box_op(140, 400, 60, 30, "Node D"),
            # Thin-rect A->B and C->D crossing at (170, 515) with no junction dot.
            _fill_rect_op(100, 513.5, 134, 3),
            _arrow_right_op(240, 515),
            _fill_rect_op(168.5, 436, 3, 164),
            _arrow_down_op(170, 430),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "x_crossing.pdf", [stream])
    diagrams = pdf_diagram_v2.extract_diagram_v2(pdf_bytes)
    assert len(diagrams) == 1
    assert _edge_labels(diagrams[0]) == {
        ("Node A", "Node B", True),
        ("Node C", "Node D", True),
    }


def test_shared_bus_one_to_three_fanout_tree(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(200, 650, 80, 30, "Parent"),
            _box_op(50, 520, 80, 30, "Child 1"),
            _box_op(200, 520, 80, 30, "Child 2"),
            _box_op(350, 520, 80, 30, "Child 3"),
            _line_op(240, 650, 240, 600),
            _line_op(90, 600, 390, 600),
            _line_op(90, 600, 90, 556),
            _arrow_down_op(90, 550),
            _line_op(240, 600, 240, 556),
            _arrow_down_op(240, 550),
            _line_op(390, 600, 390, 556),
            _arrow_down_op(390, 550),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "fanout_1_to_3.pdf", [stream])
    diagrams = pdf_diagram_v2.extract_diagram_v2(pdf_bytes)
    assert len(diagrams) == 1
    assert _edge_labels(diagrams[0]) == {
        ("Parent", "Child 1", True),
        ("Parent", "Child 2", True),
        ("Parent", "Child 3", True),
    }


def test_diamond_merge_m_to_one_fanin_bus(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(60, 650, 80, 30, "Src A"),
            _box_op(240, 650, 80, 30, "Src B"),
            _box_op(150, 520, 80, 30, "Merge C"),
            _line_op(100, 650, 100, 600),
            _line_op(280, 650, 280, 600),
            _line_op(100, 600, 280, 600),
            _line_op(190, 600, 190, 556),
            _arrow_down_op(190, 550),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "fanin_merge.pdf", [stream])
    diagrams = pdf_diagram_v2.extract_diagram_v2(pdf_bytes)
    assert len(diagrams) == 1
    assert _edge_labels(diagrams[0]) == {
        ("Src A", "Merge C", True),
        ("Src B", "Merge C", True),
    }


def test_ambiguous_two_by_two_shared_bus_abstains(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(60, 650, 80, 30, "Src 1"),
            _box_op(240, 650, 80, 30, "Src 2"),
            _box_op(60, 520, 80, 30, "Dst 1"),
            _box_op(240, 520, 80, 30, "Dst 2"),
            _line_op(100, 650, 100, 600),
            _line_op(280, 650, 280, 600),
            _line_op(100, 600, 280, 600),
            _line_op(100, 600, 100, 556),
            _arrow_down_op(100, 550),
            _line_op(280, 600, 280, 556),
            _arrow_down_op(280, 550),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "ambiguous_2x2.pdf", [stream])
    diagrams = pdf_diagram_v2.extract_diagram_v2(pdf_bytes)
    assert len(diagrams) == 1
    diag = diagrams[0]
    assert diag.edges == []
    assert diag.ambiguous_components == 1
    assert diag.to_text() == ""


def test_bidirectional_arrowheads_emit_both_directions(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(50, 600, 80, 30, "Peer A"),
            _box_op(200, 600, 80, 30, "Peer B"),
            _line_op(136, 615, 194, 615),
            _arrow_right_op(200, 615),
            _arrow_left_op(130, 615),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "bidirectional.pdf", [stream])
    diagrams = pdf_diagram_v2.extract_diagram_v2(pdf_bytes)
    assert len(diagrams) == 1
    assert _edge_labels(diagrams[0]) == {
        ("Peer A", "Peer B", True),
        ("Peer B", "Peer A", True),
    }


def test_org_chart_thin_filled_rectangles_three_level_tree(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(246, 710, 120, 30, "Chancellor"),
            _box_op(36, 610, 130, 30, "VC Academic"),
            _box_op(241, 610, 130, 30, "VC Research"),
            _box_op(446, 610, 130, 30, "VC Finance"),
            _fill_rect_op(304.5, 675, 3, 35),
            _fill_rect_op(99.5, 673, 413, 3),
            _fill_rect_op(99.5, 640, 3, 33),
            _fill_rect_op(304.5, 640, 3, 33),
            _fill_rect_op(509.5, 640, 3, 33),
            _box_op(10, 480, 86, 44, "Dean A1"),
            _box_op(106, 480, 82, 44, "Dean A2"),
            _fill_rect_op(99.5, 565, 3, 45),
            _fill_rect_op(51.5, 563, 97, 3),
            _fill_rect_op(51.5, 524, 3, 39),
            _fill_rect_op(145.5, 524, 3, 39),
            _box_op(219, 480, 82, 44, "Dean R1"),
            _box_op(311, 480, 82, 44, "Dean R2"),
            _fill_rect_op(304.5, 565, 3, 45),
            _fill_rect_op(258.5, 563, 95, 3),
            _fill_rect_op(258.5, 524, 3, 39),
            _fill_rect_op(350.5, 524, 3, 39),
            _box_op(424, 480, 82, 44, "Dean F1"),
            _box_op(516, 480, 82, 44, "Dean F2"),
            _fill_rect_op(483.5, 575, 3, 35),
            _fill_rect_op(463.5, 573, 23, 3),
            _fill_rect_op(463.5, 524, 3, 49),
            _fill_rect_op(533.5, 575, 3, 35),
            _fill_rect_op(533.5, 573, 25, 3),
            _fill_rect_op(555.5, 524, 3, 49),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "thin_rect_org.pdf", [stream])
    diagrams = pdf_diagram_v2.extract_diagram_v2(pdf_bytes)
    assert len(diagrams) == 1
    diag = diagrams[0]
    assert len(diag.nodes) == 10
    assert _edge_labels(diag) == {
        ("Chancellor", "VC Academic", True),
        ("Chancellor", "VC Research", True),
        ("Chancellor", "VC Finance", True),
        ("VC Academic", "Dean A1", True),
        ("VC Academic", "Dean A2", True),
        ("VC Research", "Dean R1", True),
        ("VC Research", "Dean R2", True),
        ("VC Finance", "Dean F1", True),
        ("VC Finance", "Dean F2", True),
    }


def test_shared_gutter_dashed_skip_ahead_routes_no_bus_collapse(tmp_path: Path) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(40, 700, 80, 30, "C 101"),
            _box_op(40, 640, 80, 30, "C 102"),
            _box_op(180, 700, 80, 30, "C 201"),
            _box_op(180, 640, 80, 30, "C 202"),
            # Two dashed 5-segment routes sharing gutter x=150 and lane y=580.
            "[3 2] 0 d",
            _line_op(120, 715, 150, 715),
            _line_op(150, 715, 150, 580),
            _line_op(150, 580, 165, 580),
            _line_op(165, 580, 165, 655),
            _line_op(165, 655, 174, 655),
            "[] 0 d",
            _arrow_right_op(180, 655),
            "[3 2] 0 d",
            _line_op(120, 655, 150, 655),
            _line_op(150, 655, 150, 580),
            _line_op(150, 580, 165, 580),
            _line_op(165, 580, 165, 715),
            _line_op(165, 715, 174, 715),
            "[] 0 d",
            _arrow_right_op(180, 715),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "shared_gutter_dashed.pdf", [stream])
    diagrams = pdf_diagram_v2.extract_diagram_v2(pdf_bytes)
    assert len(diagrams) == 1
    assert _edge_labels(diagrams[0]) == {
        ("C 101", "C 202", True),
        ("C 102", "C 201", True),
    }


def test_convert_pdf_v2_flag_off_identical_to_v1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(60, 650, 80, 30, "Src 1"),
            _box_op(240, 650, 80, 30, "Src 2"),
            _box_op(60, 520, 80, 30, "Dst 1"),
            _box_op(240, 520, 80, 30, "Dst 2"),
            _line_op(100, 650, 100, 600),
            _line_op(280, 650, 280, 600),
            _line_op(100, 600, 280, 600),
            _line_op(100, 600, 100, 556),
            _arrow_down_op(100, 550),
            _line_op(280, 600, 280, 556),
            _arrow_down_op(280, 550),
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "flag_off_v1_v2.pdf", [stream])

    # Verify v1 directly emits the 4 Cartesian edges while v2 abstains when enabled.
    v1_diagrams = pdf_diagram.extract_diagram(pdf_bytes)
    assert len(v1_diagrams) == 1
    assert len(v1_diagrams[0].edges) == 4

    monkeypatch.delenv("VOICE_AGENT_RAG_PDF_DIAGRAM_V2", raising=False)
    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "1")
    res_v2 = convert_pdf(pdf_bytes, mode="pypdf")
    assert res_v2.status == "ok"
    assert "Diagram connections" not in res_v2.text
    assert "+diag" not in res_v2.converter

    # Verify V2=0 restores exact v1 output (identical to forcing v2 -> v1 fallback).
    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM_V2", "0")
    res_flag_off = convert_pdf(pdf_bytes, mode="pypdf")

    def _boom(_raw: bytes) -> list[PageDiagram]:
        raise RuntimeError("force v1")

    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM_V2", "1")
    monkeypatch.setattr(pdf_diagram_v2, "extract_diagram_v2", _boom)
    res_v1_fallback = convert_pdf(pdf_bytes, mode="pypdf")

    assert res_flag_off.status == "ok"
    assert "+diag" in res_flag_off.converter
    assert res_flag_off.text == res_v1_fallback.text
    assert res_flag_off.converter == res_v1_fallback.converter


def test_convert_pdf_v2_exception_falls_back_to_v1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(40, 650, 110, 30, "AI 203 Intro"),
            _box_op(200, 650, 110, 30, "AI 301 ML"),
            _box_op(360, 650, 110, 30, "AI 305 DL"),
            _box_op(360, 560, 110, 30, "AI 401 Project"),
            _line_op(150, 665, 194, 665),
            _arrow_right_op(200, 665),
            _line_op(310, 665, 354, 665),
            _arrow_right_op(360, 665),
            _line_op(415, 650, 415, 596),
            "412 596 m 418 596 l 415 590 l f",
        ]
    )
    pdf_bytes = _write_pdf(tmp_path, "v2_fallback.pdf", [stream])

    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "1")
    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM_V2", "0")
    res_v1 = convert_pdf(pdf_bytes, mode="pypdf")

    def _boom(_raw: bytes) -> list[PageDiagram]:
        raise RuntimeError("corrupt v2 state")

    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM_V2", "1")
    monkeypatch.setattr(pdf_diagram_v2, "extract_diagram_v2", _boom)
    res_fallback = convert_pdf(pdf_bytes, mode="pypdf")

    assert res_fallback.status == "ok"
    assert res_fallback.converter == res_v1.converter
    assert "+diag" in res_fallback.converter
    assert res_fallback.text == res_v1.text
    assert "AI 203 Intro -> AI 301 ML" in res_fallback.text


def test_page_diagram_to_text_ambiguity_gate() -> None:
    nodes = [
        DiagramNode(id=0, bbox=(10, 700, 90, 730), label="A"),
        DiagramNode(id=1, bbox=(150, 700, 230, 730), label="B"),
        DiagramNode(id=2, bbox=(10, 600, 90, 630), label="C"),
        DiagramNode(id=3, bbox=(150, 600, 230, 630), label="D"),
    ]
    edges = [
        DiagramEdge(src=0, dst=1, directed=True),
        DiagramEdge(src=1, dst=3, directed=True),
        DiagramEdge(src=0, dst=2, directed=True),
        DiagramEdge(src=2, dst=3, directed=True),
    ]

    clean = PageDiagram(page=1, nodes=nodes, edges=edges)
    assert clean.to_text().startswith("Diagram connections (page 1)\n")

    # 1 / (4 + 1) = 0.20 <= 0.25 -> partial heading + unambiguous edges kept.
    partial = PageDiagram(page=1, nodes=nodes, edges=edges, ambiguous_components=1)
    partial_lines = partial.to_text().splitlines()
    expected_heading = "Diagram connections (page 1, some connections could not be resolved)"
    assert partial_lines[0] == expected_heading
    assert len(partial_lines) == 5

    # 2 / (4 + 2) = 0.333 > 0.25 -> suppressed completely.
    suppressed = PageDiagram(page=1, nodes=nodes, edges=edges, ambiguous_components=2)
    assert suppressed.to_text() == ""
