"""Benchmark and test suite for proto_diagram.py on real PDFs + adversarial synthetic PDFs."""

from __future__ import annotations

import pathlib
import re
import sys

sys.path.insert(0, "/home/anthony.martin.navarez/AI-231-ME4-v2/src")
sys.path.insert(0, "/home/anthony.martin.navarez/AI-231-ME4-v2/.scratch/neon-411-work")

import proto_diagram as proto
from voice_agent.rag import pdf_diagram as base

PDF_DIR = pathlib.Path("/tmp/claude-1077000508/zipin/me4")
CURR_TXT = pathlib.Path(
    "/home/anthony.martin.navarez/AI-231-ME4-v2/docs/research/flowchart-data/curriculum-text.txt"
)


def parse_gt() -> set[tuple[str, str]]:
    text = CURR_TXT.read_text(encoding="utf-8")
    code_re = re.compile(r"\b([A-Z]{2,3}\s+\d{3})\b")
    row_re = re.compile(r"^([A-Z]{2,3}\s+\d{3})\s+.+?\s+(\d)\s+(.+)$")
    edges: set[tuple[str, str]] = set()
    in_sem = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Appendix A"):
            break
        if s.startswith("Course Code Descriptive Title"):
            in_sem = True
            continue
        if s.startswith("Semester Total"):
            in_sem = False
            continue
        if not in_sem:
            continue
        m = row_re.match(s)
        if not m:
            continue
        c = m.group(1)
        for pre in code_re.findall(m.group(3)):
            if pre != c:
                edges.add((pre, c))
    return edges


def code_of(label: str) -> str | None:
    m = re.match(r"^([A-Z]{2,3}\s+\d{3})\b", label.strip())
    return m.group(1) if m else None


def eval_flowchart(label: str, diag: proto.PageDiagramEx, gt: set[tuple[str, str]]) -> None:
    by_id = {n.id: code_of(n.label) for n in diag.nodes}
    pred = {(by_id[e.src], by_id[e.dst]) for e in diag.edges if by_id[e.src] and by_id[e.dst]}
    tp = pred & gt
    fp = pred - gt
    fn = gt - pred
    p = len(tp) / len(pred) if pred else 1.0
    r = len(tp) / len(gt) if gt else 1.0
    f1 = 2 * p * r / (p + r) if (p + r) else 0.0
    print(
        f"[{label}] nodes={len(diag.nodes)} edges={len(diag.edges)} "
        f"(direct={diag.direct_edges_count}, bus={diag.bus_edges_count}) "
        f"amb_comps={diag.ambiguous_components} unres={diag.unresolved_connectors} | "
        f"TP={len(tp)} FP={len(fp)} FN={len(fn)} | P={p:.4f} R={r:.4f} F1={f1:.4f} | "
        f"to_text_lines={len(diag.to_text().splitlines()) if diag.to_text() else 0}"
    )
    if fp:
        print(f"  FP: {sorted(fp)}")
    if fn:
        print(f"  FN: {sorted(fn)}")


# Synthetic PDF builder (same minimal PDF 1.4 pattern as tests/test_pdf_diagram_391.py)
def build_pdf(streams: list[str]) -> bytes:
    objs: list[bytes] = []
    n = len(streams)
    pids = [4 + 2 * i for i in range(n)]
    kids = " ".join(f"{pid} 0 R" for pid in pids)
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, content in enumerate(streams):
        cid = 4 + 2 * i + 1
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>".encode()
        )
        s = content.encode("latin-1")
        objs.append(f"<< /Length {len(s)} >>\nstream\n".encode() + s + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offs = [0]
    for i, body in enumerate(objs, 1):
        offs.append(len(out))
        out.extend(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xp = len(out)
    out.extend(f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode())
    for off in offs[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xp}\n%%EOF\n".encode())
    return bytes(out)


def box(x: float, y: float, w: float, h: float, lbl: str) -> str:
    return f"{x:g} {y:g} {w:g} {h:g} re S\nBT /F1 10 Tf {x+6:g} {y+h*0.5-3:g} Td ({lbl}) Tj ET"


def line(x1: float, y1: float, x2: float, y2: float) -> str:
    return f"{x1:g} {y1:g} m {x2:g} {y2:g} l S"


def arr_r(x: float, y: float) -> str:
    return f"{x-6:g} {y+3:g} m {x-6:g} {y-3:g} l {x:g} {y:g} l f"


def arr_d(x: float, y: float) -> str:
    return f"{x-3:g} {y+6:g} m {x+3:g} {y+6:g} l {x:g} {y:g} l f"


def frect(x: float, y: float, w: float, h: float) -> str:
    return f"{x:g} {y:g} {w:g} {h:g} re f"


def edge_set(d: proto.PageDiagramEx) -> set[tuple[str, str, bool]]:
    m = {n.id: n.label for n in d.nodes}
    return {(m[e.src], m[e.dst], e.directed) for e in d.edges}


def run_synthetic_tests() -> None:
    print("\n=== ADVERSARIAL SYNTHETIC TESTS ===")

    # 1. X-crossing WITHOUT junction dot (horizontal A->B crosses vertical C->D, both split or unsplit)
    s_cross = "\n".join([
        box(40, 500, 60, 30, "Node A"),
        box(240, 500, 60, 30, "Node B"),
        box(140, 600, 60, 30, "Node C"),
        box(140, 400, 60, 30, "Node D"),
        # Thin-rect A->B and C->D crossing at (170, 515) with NO dot
        frect(100, 513.5, 134, 3),
        arr_r(240, 515),
        frect(168.5, 436, 3, 164),
        arr_d(170, 430),
    ])
    d = proto.extract_diagram_proto(build_pdf([s_cross]))[0]
    got = edge_set(d)
    exp = {("Node A", "Node B", True), ("Node C", "Node D", True)}
    print(f"  Test 1 (X-crossing no dot): PASS={got == exp} got={got}")

    # 2. Shared-bus 1-to-3 fan-out tree (with arrowheads)
    s_bus = "\n".join([
        box(200, 650, 80, 30, "Parent"),
        box(50, 520, 80, 30, "Child 1"),
        box(200, 520, 80, 30, "Child 2"),
        box(350, 520, 80, 30, "Child 3"),
        line(240, 650, 240, 600),
        line(90, 600, 390, 600),
        line(90, 600, 90, 556), arr_d(90, 550),
        line(240, 600, 240, 556), arr_d(240, 550),
        line(390, 600, 390, 556), arr_d(390, 550),
    ])
    d = proto.extract_diagram_proto(build_pdf([s_bus]))[0]
    got = edge_set(d)
    exp = {("Parent", "Child 1", True), ("Parent", "Child 2", True), ("Parent", "Child 3", True)}
    print(f"  Test 2 (1-to-3 bus tree): PASS={got == exp} got={got}")

    # 3. Diamond merge (M-to-1 fan-in bus: A, B -> C)
    s_merge = "\n".join([
        box(60, 650, 80, 30, "Src A"),
        box(240, 650, 80, 30, "Src B"),
        box(150, 520, 80, 30, "Merge C"),
        line(100, 650, 100, 600),
        line(280, 650, 280, 600),
        line(100, 600, 280, 600),
        line(190, 600, 190, 556), arr_d(190, 550),
    ])
    d = proto.extract_diagram_proto(build_pdf([s_merge]))[0]
    got = edge_set(d)
    exp = {("Src A", "Merge C", True), ("Src B", "Merge C", True)}
    print(f"  Test 3 (M-to-1 merge bus): PASS={got == exp} got={got}")

    # 4. Ambiguous 2x2 shared bus (2 sources join trunk, 2 arrowed drops leave trunk -> MUST ABSTAIN!)
    s_amb = "\n".join([
        box(60, 650, 80, 30, "Src 1"),
        box(240, 650, 80, 30, "Src 2"),
        box(60, 520, 80, 30, "Dst 1"),
        box(240, 520, 80, 30, "Dst 2"),
        line(100, 650, 100, 600),
        line(280, 650, 280, 600),
        line(100, 600, 280, 600),
        line(100, 600, 100, 556), arr_d(100, 550),
        line(280, 600, 280, 556), arr_d(280, 550),
    ])
    d = proto.extract_diagram_proto(build_pdf([s_amb]))[0]
    got = edge_set(d)
    print(f"  Test 4 (Ambiguous 2x2 bus -> abstain): PASS={got == set() and d.ambiguous_components == 1} edges={got} amb={d.ambiguous_components}")

    # 5. Bidirectional arrowheads (A <-> B)
    s_bidir = "\n".join([
        box(50, 600, 80, 30, "Peer A"),
        box(200, 600, 80, 30, "Peer B"),
        line(136, 615, 194, 615),
        arr_r(200, 615),
        "136 618 m 136 612 l 130 615 l f",
    ])
    d = proto.extract_diagram_proto(build_pdf([s_bidir]))[0]
    got = edge_set(d)
    exp = {("Peer A", "Peer B", True), ("Peer B", "Peer A", True)}
    print(f"  Test 5 (Bidirectional A<->B): PASS={got == exp} got={got}")

    # 6. Thin-rect 3-level arrowless org chart (exact copy of test_pdf_diagram_391!)
    s_thin = "\n".join([
        box(246, 710, 120, 30, "Chancellor"),
        box(36, 610, 130, 30, "VC Academic"),
        box(241, 610, 130, 30, "VC Research"),
        box(446, 610, 130, 30, "VC Finance"),
        frect(304.5, 675, 3, 35),
        frect(99.5, 673, 413, 3),
        frect(99.5, 640, 3, 33),
        frect(304.5, 640, 3, 33),
        frect(509.5, 640, 3, 33),
        box(10, 480, 86, 44, "Dean A1"),
        box(106, 480, 82, 44, "Dean A2"),
        frect(99.5, 565, 3, 45),
        frect(51.5, 563, 97, 3),
        frect(51.5, 524, 3, 39),
        frect(145.5, 524, 3, 39),
        box(219, 480, 82, 44, "Dean R1"),
        box(311, 480, 82, 44, "Dean R2"),
        frect(304.5, 565, 3, 45),
        frect(258.5, 563, 95, 3),
        frect(258.5, 524, 3, 39),
        frect(350.5, 524, 3, 39),
        box(424, 480, 82, 44, "Dean F1"),
        box(516, 480, 82, 44, "Dean F2"),
        frect(483.5, 575, 3, 35),
        frect(463.5, 573, 23, 3),
        frect(463.5, 524, 3, 49),
        frect(533.5, 575, 3, 35),
        frect(533.5, 573, 25, 3),
        frect(555.5, 524, 3, 49),
    ])
    d = proto.extract_diagram_proto(build_pdf([s_thin]))[0]
    got = edge_set(d)
    exp = {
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
    print(f"  Test 6 (3-level thin-rect org tree): PASS={got == exp} ({len(got)}/9 edges)")
    if got != exp:
        print("    DIFF extra:", got - exp, "missing:", exp - got)


def main() -> None:
    gt = parse_gt()
    print(f"Ground truth prerequisite edges: {len(gt)}\n")

    fc_bytes = (PDF_DIR / "BS_Applied_Intelligence_Course_Flowchart.pdf").read_bytes()
    org_bytes = (PDF_DIR / "UAI_Org_Chart.pdf").read_bytes()
    cur_bytes = (PDF_DIR / "BS_Applied_Intelligence_Curriculum.pdf").read_bytes()

    print("=== REAL PDF BENCHMARKS: FLOWCHART ===")
    fc_proto = proto.extract_diagram_proto(fc_bytes, enable_stream_stitch=True)
    for d in fc_proto:
        if d.page == 1:
            print(f"[Flowchart p1 (full)] nodes={len(d.nodes)} edges={len(d.edges)} to_text_lines={len(d.to_text().splitlines()) if d.to_text() else 0}")
        else:
            eval_flowchart("Flowchart p2 (FULL: Layer1+Layer2)", d, gt)

    fc_nostream = proto.extract_diagram_proto(fc_bytes, enable_stream_stitch=False)
    for d in fc_nostream:
        if d.page == 2:
            eval_flowchart("Flowchart p2 (Layer2 ONLY / shuffled stream)", d, gt)

    print("\n=== REAL PDF BENCHMARKS: ORG CHART ===")
    for mode, flag in [("FULL: Layer1+Layer2", True), ("Layer2 ONLY / shuffled", False)]:
        org_d = proto.extract_diagram_proto(org_bytes, enable_stream_stitch=flag)[0]
        base_d = base.extract_diagram(org_bytes)[0]
        b_edges = {(base_d.nodes[e.src].label, base_d.nodes[e.dst].label, e.directed) for e in base_d.edges}
        p_edges = {(org_d.nodes[e.src].label, org_d.nodes[e.dst].label, e.directed) for e in org_d.edges}
        print(
            f"[Org Chart ({mode})] nodes={len(org_d.nodes)} edges={len(org_d.edges)} "
            f"(direct={org_d.direct_edges_count}, bus={org_d.bus_edges_count}) "
            f"amb={org_d.ambiguous_components} match_baseline_21={p_edges == b_edges}"
        )
        if p_edges != b_edges:
            print("  Extra:", len(p_edges - b_edges), "Missing:", len(b_edges - p_edges))
            for x in sorted(b_edges - p_edges):
                print("    MISS:", x[0][:40], "->", x[1][:40])

    print("\n=== REAL PDF BENCHMARKS: CURRICULUM (TABLE-ONLY) ===")
    cur_ds = proto.extract_diagram_proto(cur_bytes, enable_stream_stitch=True)
    emitted = sum(1 for d in cur_ds if d.to_text())
    print(f"[Curriculum 7 pages] pages_with_to_text={emitted} (expected 0)")

    run_synthetic_tests()


if __name__ == "__main__":
    main()
