"""Offline unit tests for ticket 391: PDF vector diagram extraction."""

from __future__ import annotations

import sys

import pytest

from voice_agent.rag import canonical, pdf_diagram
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


def _box_op(x: float, y: float, w: float, h: float, label: str) -> str:
    tx = x + 6.0
    ty = y + h * 0.5 - 3.0
    return (
        f"{x:g} {y:g} {w:g} {h:g} re S\nBT /F1 10 Tf {tx:g} {ty:g} Td ({_pdf_escape(label)}) Tj ET"
    )


def _line_op(x1: float, y1: float, x2: float, y2: float) -> str:
    return f"{x1:g} {y1:g} m {x2:g} {y2:g} l S"


def _polyline_op(pts: list[tuple[float, float]]) -> str:
    head = f"{pts[0][0]:g} {pts[0][1]:g} m"
    rest = " ".join(f"{px:g} {py:g} l" for px, py in pts[1:])
    return f"{head} {rest} S"


def _arrow_right_op(x_tip: float, y_tip: float) -> str:
    return f"{x_tip - 6:g} {y_tip + 3:g} m {x_tip - 6:g} {y_tip - 3:g} l {x_tip:g} {y_tip:g} l f"


def _fill_rect_op(x: float, y: float, w: float, h: float) -> str:
    return f"{x:g} {y:g} {w:g} {h:g} re f"


def _text_op(x: float, y: float, label: str, size: float = 10.0) -> str:
    return f"BT /F1 {size:g} Tf {x:g} {y:g} Td ({_pdf_escape(label)}) Tj ET"


def _edge_labels(diag: PageDiagram) -> set[tuple[str, str, bool]]:
    by_id = {n.id: n.label for n in diag.nodes}
    return {(by_id[e.src], by_id[e.dst], e.directed) for e in diag.edges}


def test_three_box_chain_with_arrowheads() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(50, 600, 80, 30, "Box A"),
            _box_op(180, 600, 80, 30, "Box B"),
            _box_op(310, 600, 80, 30, "Box C"),
            _line_op(130, 615, 174, 615),
            _arrow_right_op(180, 615),
            _line_op(260, 615, 304, 615),
            _arrow_right_op(310, 615),
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    diag = diagrams[0]
    assert diag.page == 1
    assert len(diag.nodes) == 3
    assert _edge_labels(diag) == {
        ("Box A", "Box B", True),
        ("Box B", "Box C", True),
    }
    # Below the >= 4 nodes AND >= 3 edges threshold for to_text().
    assert diag.to_text() == ""


def test_org_chart_tree_without_arrowheads_uses_vertical_order() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(240, 700, 120, 30, "Chancellor"),
            _box_op(80, 600, 120, 30, "VC Academic"),
            _box_op(240, 600, 120, 30, "VC Finance"),
            _box_op(80, 500, 120, 30, "Dean AI"),
            _polyline_op([(300, 700), (300, 665), (140, 665), (140, 630)]),
            _line_op(300, 700, 300, 630),
            _line_op(140, 600, 140, 530),
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    diag = diagrams[0]
    assert _edge_labels(diag) == {
        ("Chancellor", "VC Academic", True),
        ("Chancellor", "VC Finance", True),
        ("VC Academic", "Dean AI", True),
    }
    text = diag.to_text()
    assert text.startswith("Diagram connections (page 1)\n")
    assert "Chancellor -> VC Academic" in text
    assert "Chancellor -> VC Finance" in text
    assert "VC Academic -> Dean AI" in text


def test_unboxed_org_chart_tbar_text_nodes() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _text_op(250, 710, "Chancellor"),
            _text_op(95, 610, "Vice Chancellor for"),
            _text_op(95, 598, "Academic Affairs"),
            _text_op(365, 610, "Vice Chancellor for"),
            _text_op(365, 598, "Research"),
            _text_op(95, 510, "Dean of Computing"),
            # Stem + horizontal bus + drops from Chancellor to both VCs.
            _line_op(275, 708, 275, 665),
            _line_op(140, 665, 410, 665),
            _line_op(140, 665, 140, 620),
            _line_op(410, 665, 410, 620),
            # Vertical drop from VC Academic to Dean of Computing.
            _line_op(140, 595, 140, 522),
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    diag = diagrams[0]
    assert _edge_labels(diag) == {
        ("Chancellor", "Vice Chancellor for Academic Affairs", True),
        ("Chancellor", "Vice Chancellor for Research", True),
        ("Vice Chancellor for Academic Affairs", "Dean of Computing", True),
    }
    text = diag.to_text()
    assert "Chancellor -> Vice Chancellor for Academic Affairs" in text
    assert "Chancellor -> Vice Chancellor for Research" in text
    assert "Vice Chancellor for Academic Affairs -> Dean of Computing" in text


def test_undirected_horizontal_lines_emit_double_dash() -> None:
    pytest.importorskip("pypdfium2")
    small_stream = "\n".join(
        [
            _box_op(40, 600, 70, 30, "Node 1"),
            _box_op(150, 600, 70, 30, "Node 2"),
            _box_op(260, 600, 70, 30, "Node 3"),
            _box_op(370, 600, 70, 30, "Node 4"),
            _line_op(110, 615, 150, 615),
            _line_op(220, 615, 260, 615),
            _line_op(330, 615, 370, 615),
        ]
    )
    small_diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([small_stream]))
    assert len(small_diagrams) == 1
    assert _edge_labels(small_diagrams[0]) == {
        ("Node 1", "Node 2", False),
        ("Node 2", "Node 3", False),
        ("Node 3", "Node 4", False),
    }
    # Fewer than 8 undirected edges stays gated out of to_text().
    assert small_diagrams[0].to_text() == ""

    # A connected undirected graph with >= 8 edges over >= 60% of nodes emits `--` lines.
    ops: list[str] = []
    for i in range(9):
        x = 20 + 60 * i
        ops.append(_box_op(x, 600, 45, 30, f"N{i + 1}"))
        if i > 0:
            ops.append(_line_op(x - 15, 615, x, 615))
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes(["\n".join(ops)]))
    assert len(diagrams) == 1
    text = diagrams[0].to_text()
    assert text.startswith("Diagram connections (page 1)\n")
    for i in range(1, 9):
        assert f"N{i} -- N{i + 1}" in text


def test_connector_ending_in_empty_space_is_dropped() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(50, 600, 80, 30, "Start"),
            _box_op(240, 600, 80, 30, "Target"),
            _line_op(130, 615, 175, 615),
            _arrow_right_op(181, 615),
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    assert diagrams[0].edges == []
    assert diagrams[0].to_text() == ""


def test_legend_swatch_is_not_a_node() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _box_op(50, 600, 80, 30, "Alpha"),
            _box_op(180, 600, 80, 30, "Beta"),
            _line_op(130, 615, 174, 615),
            _arrow_right_op(180, 615),
            # 8x8 filled legend swatch + adjacent legend caption.
            "50 500 8 8 re f",
            _text_op(66, 501, "Required Course"),
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    labels = {node.label for node in diagrams[0].nodes}
    assert labels == {"Alpha", "Beta"}


def test_plain_text_page_yields_nothing() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            _text_op(72, 720, "Course syllabus and grading policy for semester one."),
            _text_op(72, 700, "Students must complete all homework assignments on time."),
        ]
    )
    assert pdf_diagram.extract_diagram(_build_pdf_bytes([stream])) == []


def test_convert_pdf_flag_off_restores_legacy_and_on_adds_diag(
    monkeypatch: pytest.MonkeyPatch,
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
    pdf_bytes = _build_pdf_bytes([stream])

    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "0")
    res_off = convert_pdf(pdf_bytes, mode="pypdf")
    assert res_off.status == "ok"
    assert "Diagram connections" not in res_off.text
    assert "+diag" not in res_off.converter

    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "1")
    res_on = convert_pdf(pdf_bytes, mode="pypdf")
    assert res_on.status == "ok"
    assert res_on.converter == f"{res_off.converter}+diag"
    assert res_on.text.startswith("<!-- rag:page=1 -->\nDiagram connections (page 1)\n")
    assert "AI 203 Intro -> AI 301 ML" in res_on.text
    assert "AI 301 ML -> AI 305 DL" in res_on.text
    assert "AI 305 DL -> AI 401 Project" in res_on.text
    assert res_on.text.index("Diagram connections (page 1)") < res_on.text.rfind("AI 203 Intro")

    units, _ = canonical.split_units(res_on.text)
    assert [u.page for u in units] == [1]


def test_convert_pdf_without_diagrams_is_byte_identical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("pypdfium2")
    pdf_bytes = _build_pdf_bytes(
        [
            _text_op(72, 720, "Page one plain curriculum summary with enough text."),
            _text_op(72, 720, "Page two plain curriculum summary with enough text."),
        ]
    )
    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "0")
    res_off = convert_pdf(pdf_bytes, mode="pypdf")

    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "1")
    res_on = convert_pdf(pdf_bytes, mode="pypdf")

    assert res_on.status == "ok"
    assert res_on.text == res_off.text
    assert res_on.converter == res_off.converter
    assert "+diag" not in res_on.converter


def test_missing_pypdfium2_and_failure_swallowing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_bytes = _build_pdf_bytes(
        [_text_op(72, 720, "Plain page text exceeding twenty characters for pypdf.")]
    )

    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "pypdfium2", None)
        assert pdf_diagram.extract_diagram(pdf_bytes) == []

    def _boom(_raw: bytes) -> list[PageDiagram]:
        raise RuntimeError("corrupt vector path")

    monkeypatch.setattr(pdf_diagram, "extract_diagram", _boom)
    res = convert_pdf(pdf_bytes, mode="pypdf")
    assert res.status == "ok"
    assert "+diag" not in res.converter


def test_to_text_formatting_dedup_sorting_truncation_and_line_cap() -> None:
    long_label = "X" * 180
    medium_org_label = (
        "Dean, School of Computing & AI and Data Science Engineering Dr. L. P. Bautista"
    )
    degree_label = (
        "Vice Chancellor for Academic Affairs Dr. Juan Dela Cruz "
        "\u2014 Ph.D. in Artificial Intelligence & Data Science, University of Examples, 2015"
    )
    assert len(degree_label) > 120
    nodes = [
        DiagramNode(id=0, bbox=(10, 700, 90, 730), label=long_label),
        DiagramNode(id=1, bbox=(150, 700, 230, 730), label=medium_org_label),
        DiagramNode(id=2, bbox=(10, 600, 90, 630), label=degree_label),
        DiagramNode(id=3, bbox=(150, 600, 230, 630), label="Bottom Right"),
    ]
    edges = [
        DiagramEdge(src=2, dst=3, directed=True),
        DiagramEdge(src=2, dst=3, directed=True),
        DiagramEdge(src=0, dst=1, directed=True),
        DiagramEdge(src=0, dst=1, directed=True),
        DiagramEdge(src=1, dst=3, directed=True),
    ]
    text = PageDiagram(page=2, nodes=nodes, edges=edges).to_text()
    lines = text.splitlines()
    assert lines[0] == "Diagram connections (page 2)"
    assert len(lines) == 4
    left, right = lines[1].split(" -> ")
    assert len(left) == 160
    assert left.endswith("...")
    assert right == medium_org_label
    assert lines[2] == f"{medium_org_label} -> Bottom Right"
    assert lines[3] == "Vice Chancellor for Academic Affairs Dr. Juan Dela Cruz -> Bottom Right"

    # Line cap at 400 lines (1 heading + 399 edges).
    many_nodes = [
        DiagramNode(
            id=i,
            bbox=(
                10.0 * (i % 20),
                700.0 - 20.0 * (i // 20),
                10.0 * (i % 20) + 20.0,
                710.0 - 20.0 * (i // 20),
            ),
            label=f"N{i}",
        )
        for i in range(30)
    ]
    many_edges = [
        DiagramEdge(src=i, dst=j, directed=True) for i in range(30) for j in range(30) if i != j
    ]
    capped = PageDiagram(page=1, nodes=many_nodes, edges=many_edges).to_text()
    assert len(capped.splitlines()) == 400


def test_org_chart_thin_filled_rectangles_three_level_tree() -> None:
    pytest.importorskip("pypdfium2")
    long_dean_lines = [
        "Dean, School of Computing",
        "& Applied Intelligence",
        "Dr. Lorraine P. Bautista",
        "Senior Faculty Research",
        "Chair Fellow",
    ]
    dean_a1_box = "\n".join(
        [
            "10 480 86 44 re S",
            *[
                _text_op(12, 515 - idx * 7, line, size=4.5)
                for idx, line in enumerate(long_dean_lines)
            ],
        ]
    )
    long_dean_expected = " ".join(long_dean_lines)
    assert 100 <= len(long_dean_expected) <= 120

    stream = "\n".join(
        [
            # Root (level 1).
            _box_op(246, 710, 120, 30, "Chancellor"),
            # Children (level 2).
            _box_op(36, 610, 130, 30, "VC Academic"),
            _box_op(241, 610, 130, 30, "VC Research"),
            _box_op(446, 610, 130, 30, "VC Finance"),
            # Chancellor -> 3 VCs via T-bar of thin filled rectangles.
            _fill_rect_op(304.5, 675, 3, 35),
            _fill_rect_op(99.5, 673, 413, 3),
            _fill_rect_op(99.5, 640, 3, 33),
            _fill_rect_op(304.5, 640, 3, 33),
            _fill_rect_op(509.5, 640, 3, 33),
            # Grandchildren under VC Academic (T-bar of thin filled rectangles).
            dean_a1_box,
            _box_op(106, 480, 82, 44, "Dean A2"),
            _fill_rect_op(99.5, 565, 3, 45),
            _fill_rect_op(51.5, 563, 97, 3),
            _fill_rect_op(51.5, 524, 3, 39),
            _fill_rect_op(145.5, 524, 3, 39),
            # Grandchildren under VC Research (T-bar of thin filled rectangles).
            _box_op(219, 480, 82, 44, "Dean R1"),
            _box_op(311, 480, 82, 44, "Dean R2"),
            _fill_rect_op(304.5, 565, 3, 45),
            _fill_rect_op(258.5, 563, 95, 3),
            _fill_rect_op(258.5, 524, 3, 39),
            _fill_rect_op(350.5, 524, 3, 39),
            # Grandchildren under VC Finance (two 3-segment elbows of thin filled rectangles).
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
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    diag = diagrams[0]
    assert len(diag.nodes) == 10
    expected_edges = {
        ("Chancellor", "VC Academic", True),
        ("Chancellor", "VC Research", True),
        ("Chancellor", "VC Finance", True),
        ("VC Academic", long_dean_expected, True),
        ("VC Academic", "Dean A2", True),
        ("VC Research", "Dean R1", True),
        ("VC Research", "Dean R2", True),
        ("VC Finance", "Dean F1", True),
        ("VC Finance", "Dean F2", True),
    }
    assert _edge_labels(diag) == expected_edges
    text = diag.to_text()
    assert text.startswith("Diagram connections (page 1)\n")
    assert f"VC Academic -> {long_dean_expected}" in text
    assert "VC Finance -> Dean F1" in text
    assert "VC Finance -> Dean F2" in text


def test_table_pdf_grid_emits_nothing_and_no_diag_suffix() -> None:
    pytest.importorskip("pypdfium2")
    ops: list[str] = []
    rows, cols = 6, 4
    cell_w, cell_h = 110.0, 24.0
    x0, y0 = 60.0, 680.0
    for r in range(rows):
        y = y0 - r * cell_h
        for c in range(cols):
            x = x0 + c * cell_w
            ops.append(_box_op(x, y, cell_w, cell_h, f"R{r + 1}C{c + 1} Text"))
        # Extra horizontal table border rule across row.
        ops.append(_line_op(x0, y, x0 + cols * cell_w, y))
    for c in range(cols + 1):
        x = x0 + c * cell_w
        ops.append(_line_op(x, y0 + cell_h, x, y0 - (rows - 1) * cell_h))

    pdf_bytes = _build_pdf_bytes(["\n".join(ops)])
    diagrams = pdf_diagram.extract_diagram(pdf_bytes)
    assert all(diag.to_text() == "" for diag in diagrams)

    res = convert_pdf(pdf_bytes, mode="pypdf")
    assert res.status == "ok"
    assert "+diag" not in res.converter
    assert "Diagram connections" not in res.text


def test_course_code_block_splitting_rule() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            # Box 1: vertical gap 45 > 1.5 * 10 and both match [A-Z]{2,4} \d{3} -> splits to 2.
            "40 560 260 110 re S",
            _text_op(50, 640, "AI 102 Linear Algebra"),
            _text_op(50, 585, "CS 102 Object-Oriented Programming"),
            # Box 2: vertical gap 12 <= 1.5 * 10 -> stays 1 grouped node.
            "40 420 260 70 re S",
            _text_op(50, 462, "AI 201 Probability"),
            _text_op(50, 440, "CS 201 Data Structures"),
            # Box 3: second block lacks course code -> stays 1 grouped node.
            "40 260 260 110 re S",
            _text_op(50, 340, "AI 301 Machine Learning"),
            _text_op(50, 285, "Elective Track Overview"),
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    labels = {node.label for node in diagrams[0].nodes}
    assert labels == {
        "AI 102 Linear Algebra",
        "CS 102 Object-Oriented Programming",
        "AI 201 Probability CS 201 Data Structures",
        "AI 301 Machine Learning Elective Track Overview",
    }


def test_diagram_gate_rejects_sparse_and_disconnected_undirected_graphs() -> None:
    nodes_28 = [
        DiagramNode(
            id=i,
            bbox=(
                10.0 * (i % 7),
                700.0 - 30.0 * (i // 7),
                10.0 * (i % 7) + 20.0,
                720.0 - 30.0 * (i // 7),
            ),
            label=f"C{i}",
        )
        for i in range(28)
    ]
    sparse_edges = [DiagramEdge(src=i, dst=i + 1, directed=False) for i in range(7)]
    assert PageDiagram(page=1, nodes=nodes_28, edges=sparse_edges).to_text() == ""

    nodes_10 = [
        DiagramNode(id=i, bbox=(10.0 * i, 600.0, 10.0 * i + 5.0, 620.0), label=f"N{i}")
        for i in range(10)
    ]
    # 8 undirected edges split into two 5-node components (50% < 60%) -> rejected.
    split_edges = [
        DiagramEdge(src=0, dst=1, directed=False),
        DiagramEdge(src=1, dst=2, directed=False),
        DiagramEdge(src=2, dst=3, directed=False),
        DiagramEdge(src=3, dst=4, directed=False),
        DiagramEdge(src=5, dst=6, directed=False),
        DiagramEdge(src=6, dst=7, directed=False),
        DiagramEdge(src=7, dst=8, directed=False),
        DiagramEdge(src=8, dst=9, directed=False),
    ]
    assert PageDiagram(page=1, nodes=nodes_10, edges=split_edges).to_text() == ""

    # 8 undirected edges in one connected component over 7/10 nodes (70% >= 60%) -> accepted.
    connected_edges = [
        DiagramEdge(src=0, dst=1, directed=False),
        DiagramEdge(src=1, dst=2, directed=False),
        DiagramEdge(src=2, dst=3, directed=False),
        DiagramEdge(src=3, dst=4, directed=False),
        DiagramEdge(src=4, dst=5, directed=False),
        DiagramEdge(src=5, dst=6, directed=False),
        DiagramEdge(src=0, dst=2, directed=False),
        DiagramEdge(src=1, dst=3, directed=False),
    ]
    assert (
        PageDiagram(page=1, nodes=nodes_10, edges=connected_edges)
        .to_text()
        .startswith("Diagram connections (page 1)\n")
    )


def test_org_chart_top_stub_chair_connectors_recovered() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            # Level 1 and Level 2.
            _box_op(240, 700, 120, 30, "Chancellor"),
            _box_op(80, 580, 120, 30, "Dean Left"),
            _box_op(360, 580, 120, 30, "Dean Right"),
            _fill_rect_op(298.5, 650, 3, 50),
            _fill_rect_op(138.5, 648.5, 283, 3),
            _fill_rect_op(138.5, 610, 3, 40),
            _fill_rect_op(418.5, 610, 3, 40),
            # Level 3 under Dean Left: short top stubs ending 8 pt above the chair boxes.
            _box_op(20, 460, 100, 30, "Chair L1"),
            _box_op(160, 460, 100, 30, "Chair L2"),
            _fill_rect_op(138.5, 530, 3, 50),
            _fill_rect_op(68.5, 528.5, 143, 3),
            _fill_rect_op(68.5, 498, 3, 32),
            _fill_rect_op(208.5, 498, 3, 32),
            # Level 3 under Dean Right: horizontal bar + 1 pt stub + 7x7 filled dot 8 pt above box.
            _box_op(440, 460, 100, 30, "Chair R1"),
            _fill_rect_op(418.5, 499, 3, 81),
            _fill_rect_op(418.5, 497.5, 71.5, 3),
            _line_op(490, 499, 490, 498),
            _fill_rect_op(486.5, 498, 7, 7),
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    diag = diagrams[0]
    assert len(diag.nodes) == 6
    assert _edge_labels(diag) == {
        ("Chancellor", "Dean Left", True),
        ("Chancellor", "Dean Right", True),
        ("Dean Left", "Chair L1", True),
        ("Dean Left", "Chair L2", True),
        ("Dean Right", "Chair R1", True),
    }
    text = diag.to_text()
    assert "Dean Left -> Chair L1" in text
    assert "Dean Left -> Chair L2" in text
    assert "Dean Right -> Chair R1" in text


def test_flowchart_17pt_row_spacing_emits_no_false_edges() -> None:
    pytest.importorskip("pypdfium2")
    stream = "\n".join(
        [
            # Row 1 (y = 700..730) and Row 2 (y = 653..683): exact 17 pt vertical row spacing.
            _box_op(40, 700, 100, 30, "AI 101"),
            _box_op(180, 700, 100, 30, "AI 102"),
            _box_op(320, 700, 100, 30, "AI 103"),
            _box_op(40, 653, 100, 30, "AI 201"),
            _box_op(180, 653, 100, 30, "AI 202"),
            _box_op(320, 653, 100, 30, "AI 203"),
            # Row-internal horizontal arrows.
            _line_op(140, 715, 174, 715),
            _arrow_right_op(180, 715),
            _line_op(280, 715, 314, 715),
            _arrow_right_op(320, 715),
            _line_op(140, 668, 174, 668),
            _arrow_right_op(180, 668),
            _line_op(280, 668, 314, 668),
            _arrow_right_op(320, 668),
            # Split bus in the 17 pt gap: stem at x=90 stops 8.5 pt above AI 201 at junction.
            _line_op(90, 700, 90, 691.5),
            _line_op(90, 691.5, 370, 691.5),
            _line_op(230, 691.5, 230, 689),
            "227 689 m 233 689 l 230 683 l f",
            _line_op(370, 691.5, 370, 689),
            "367 689 m 373 689 l 370 683 l f",
        ]
    )
    diagrams = pdf_diagram.extract_diagram(_build_pdf_bytes([stream]))
    assert len(diagrams) == 1
    assert _edge_labels(diagrams[0]) == {
        ("AI 101", "AI 102", True),
        ("AI 102", "AI 103", True),
        ("AI 201", "AI 202", True),
        ("AI 202", "AI 203", True),
        ("AI 101", "AI 202", True),
        ("AI 101", "AI 203", True),
    }


def test_table_with_row_rules_and_bullet_markers_emits_nothing() -> None:
    pytest.importorskip("pypdfium2")
    ops: list[str] = []
    for row in range(5):
        y = 680.0 - row * 30.0
        ops.append(_fill_rect_op(48, y + 7, 6, 6))
        for col in range(3):
            x = 64.0 + col * 120.0
            ops.append(_text_op(x + 4, y + 6, f"Row{row + 1} Col{col + 1}"))
        ops.append(_line_op(60, y, 420, y))

    pdf_bytes = _build_pdf_bytes(["\n".join(ops)])
    diagrams = pdf_diagram.extract_diagram(pdf_bytes)
    assert all(diag.to_text() == "" for diag in diagrams)

    res = convert_pdf(pdf_bytes, mode="pypdf")
    assert res.status == "ok"
    assert "+diag" not in res.converter
    assert "Diagram connections" not in res.text


def test_convert_pdf_prepends_diagram_only_on_diagram_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("pypdfium2")
    diag_page = "\n".join(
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
    plain_page = _text_op(72, 720, "Plain second page curriculum summary with enough text.")
    pdf_bytes = _build_pdf_bytes([diag_page, plain_page])

    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "0")
    res_off = convert_pdf(pdf_bytes, mode="pypdf")
    monkeypatch.setenv("VOICE_AGENT_RAG_PDF_DIAGRAM", "1")
    res_on = convert_pdf(pdf_bytes, mode="pypdf")

    units_off, _ = canonical.split_units(res_off.text)
    units_on, _ = canonical.split_units(res_on.text)
    assert len(units_off) == 2
    assert len(units_on) == 2
    assert units_on[0].body.startswith("Diagram connections (page 1)\n")
    assert units_on[0].body.endswith(units_off[0].body)
    assert units_on[1].body == units_off[1].body
