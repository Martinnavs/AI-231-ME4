"""Offline unit tests for ticket 283 (L2B: deterministic PDF outline, 0 LLM calls).

Covers: mock v5 ``PdfBookmark`` TOC and v4 namedtuple TOC, heading fallback on
TOC-less academic paper & 10-K text, page-range computation (``end_page``
bounded by the next sibling-or-above entry), ``chunk_text`` populating
non-empty ``section`` on PDFs, the PPTX first-line fallback, and zero crashes
on malformed/empty PDFs.
"""

from __future__ import annotations

from collections import namedtuple
from collections.abc import Sequence
from typing import Any

import pytest

from voice_agent.rag import docindex, pdf_outline

pytest.importorskip("pypdfium2")

_V4Item = namedtuple("PdfOutlineItem", ["level", "title", "page", "named_dest", "url", "action"])


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_pdf_bytes(page_texts: Sequence[str]) -> bytes:
    """Minimal valid PDF 1.4 with one content stream per page (Helvetica text)."""
    objects: list[bytes] = []
    num_pages = len(page_texts)
    page_ids = [4 + 2 * i for i in range(num_pages)]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {num_pages} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    for i, page_text in enumerate(page_texts):
        page_id = 4 + 2 * i
        content_id = page_id + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        if page_text:
            lines = [ln for ln in page_text.splitlines() if ln]
            ops = ["BT", "/F1 12 Tf", "72 720 Td"]
            for idx, ln in enumerate(lines):
                if idx > 0:
                    ops.append("0 -16 Td")
                ops.append(f"({_pdf_escape(ln)}) Tj")
            ops.append("ET")
            stream = "\n".join(ops).encode("latin-1")
        else:
            stream = b""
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


# --- fake pypdfium2 TOC shapes ----------------------------------------------------


class _FakeDest:
    def __init__(self, index: int) -> None:
        self._index = index

    def get_index(self) -> int:
        return self._index

    def close(self) -> None:
        pass


class _FakeV5Bookmark:
    """pypdfium2 >= 5.0 shape: get_title() / get_dest().get_index() / get_count()."""

    def __init__(self, title: str, dest_index: int | None, child_count: int = 0) -> None:
        self._title = title
        self._dest_index = dest_index
        self._child_count = child_count

    def get_title(self) -> str:
        return self._title

    def get_dest(self) -> _FakeDest | None:
        return _FakeDest(self._dest_index) if self._dest_index is not None else None

    def get_count(self) -> int:
        return self._child_count


def _fake_pdfium(toc_items: Any, *, get_toc_raises: bool = False) -> Any:
    class _Doc:
        def get_toc(self) -> Any:
            if get_toc_raises:
                raise RuntimeError("malformed toc")
            return iter(toc_items)

        def close(self) -> None:
            pass

    return type("FakePdfium", (), {"PdfDocument": staticmethod(lambda _b: _Doc())})


def test_v5_bookmark_toc(monkeypatch: pytest.MonkeyPatch) -> None:
    toc = [
        _FakeV5Bookmark("Intro", 0),
        _FakeV5Bookmark("Body One", 1),
        _FakeV5Bookmark("Deep", 4),
    ]
    monkeypatch.setattr(pdf_outline, "_pdfium_module", lambda: _fake_pdfium(toc))
    pages = [(n, "some extracted text on this page") for n in range(1, 7)]
    outline = pdf_outline.outline_for_pdf(b"whatever", pages)
    # flat TOC (no children): every entry is level 1, 1-based pages
    assert [(e.level, e.title, e.start_page) for e in outline] == [
        (1, "Intro", 1),
        (1, "Body One", 2),
        (1, "Deep", 5),
    ]
    # page ranges: 1-based, inclusive, bounded by the next entry
    assert [e.end_page for e in outline] == [1, 4, 6]
    sections = pdf_outline.page_sections(outline)
    expected = {1: "Intro", 2: "Body One", 3: "Body One", 4: "Body One", 5: "Deep", 6: "Deep"}
    assert sections == expected


def test_v5_nested_bookmark_toc(monkeypatch: pytest.MonkeyPatch) -> None:
    # Part I (3 descendants) > Chapter 1 (1 descendant) > 1.1 Intro, Chapter 2; Part II
    toc = [
        _FakeV5Bookmark("Part I", 0, child_count=3),
        _FakeV5Bookmark("Chapter 1", 1, child_count=1),
        _FakeV5Bookmark("1.1 Intro", 2),
        _FakeV5Bookmark("Chapter 2", 3),
        _FakeV5Bookmark("Part II", 5),
    ]
    monkeypatch.setattr(pdf_outline, "_pdfium_module", lambda: _fake_pdfium(toc))
    pages = [(n, "some extracted text on this page") for n in range(1, 7)]
    outline = pdf_outline.outline_for_pdf(b"whatever", pages)
    assert [(e.level, e.title, e.start_page, e.end_page) for e in outline] == [
        (1, "Part I", 1, 5),
        (2, "Chapter 1", 2, 3),  # subtree counts reconstruct the true nesting
        (3, "1.1 Intro", 3, 3),
        (2, "Chapter 2", 4, 5),
        (1, "Part II", 6, 6),
    ]
    sections = pdf_outline.page_sections(outline)
    assert sections[1] == "Part I"
    assert sections[3] == "1.1 Intro"
    assert sections[4] == "Chapter 2"


def test_v4_namedtuple_toc(monkeypatch: pytest.MonkeyPatch) -> None:
    toc = [
        _V4Item(1, "Intro", 0, None, None, None),
        _V4Item(2, "Deep", 4, None, None, None),
        _V4Item(1, "Part Two", 5, None, None, None),
    ]
    monkeypatch.setattr(pdf_outline, "_pdfium_module", lambda: _fake_pdfium(toc))
    pages = [(n, "some extracted text on this page") for n in range(1, 11)]
    outline = pdf_outline.outline_for_pdf(b"whatever", pages)
    assert [(e.level, e.title, e.start_page, e.end_page) for e in outline] == [
        (1, "Intro", 1, 5),  # end bounded by next sibling-or-above (Part Two at p6)
        (2, "Deep", 5, 5),
        (1, "Part Two", 6, 10),
    ]


def test_toc_error_falls_back_to_headings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pdf_outline,
        "_pdfium_module",
        lambda: _fake_pdfium([], get_toc_raises=True),
    )
    pages = [
        (1, "1 Introduction\nWe study long documents across many pages in this paper."),
        (2, "2 Method\nThe method uses deterministic outlines with no model calls at all."),
    ]
    outline = pdf_outline.outline_for_pdf(b"whatever", pages)
    assert [(e.title, e.start_page) for e in outline] == [("1 Introduction", 1), ("2 Method", 2)]


def test_heading_fallback_academic_paper() -> None:
    pages = [
        (
            1,
            "An Analysis of Long Documents\n"
            "Abstract\n"
            "We present a study of retrieval over very long documents and their sections.\n"
            "1 Introduction\n"
            "Long documents contain many sections that readers navigate by heading.",
        ),
        (
            2,
            "2 Related Work\n"
            "Prior work retrieves paragraphs without using the document structure at all.\n"
            "2.1 The OCEAN Model\n"
            "The OCEAN model ranks passages with a deterministic scoring function.",
        ),
        (3, "3 Experiments\nOur experiments span twenty four public documents."),
    ]
    outline = pdf_outline.outline_for_pdf(b"not even a pdf", pages)
    titles = [(e.level, e.title, e.start_page) for e in outline]
    assert (1, "Abstract", 1) in titles
    assert (1, "1 Introduction", 1) in titles
    assert (1, "2 Related Work", 2) in titles
    assert (2, "2.1 The OCEAN Model", 2) in titles  # numbered subsection -> level 2
    assert (1, "3 Experiments", 3) in titles
    # prose lines are not headings
    prose_starts = ("We present", "Long documents")
    assert not any(t.startswith(prose_starts) for _, t, _ in titles)


def test_heading_fallback_10k() -> None:
    pages = [
        (
            1,
            "UNITED STATES\n"
            "SECURITIES AND EXCHANGE COMMISSION\n"
            "FORM 10-K\n"
            "ACME CORP annual report page one with plenty of sentence text in this line.",
        ),
        (2, "PART I\nItem 1. Business\nWe operate retail stores and sell products to customers."),
        (
            3,
            "2021 FORM 10-K 2\nTOTAL 723\n"
            "More body text on this page that is not a heading at all.",
        ),
        (4, "PART II\nItem 7. Management's Discussion and Analysis\nOverview of fiscal results."),
    ]
    outline = pdf_outline.outline_for_pdf(b"not even a pdf", pages)
    titles = [e.title for e in outline]
    assert "PART I" in titles
    assert "Item 1. Business" in titles
    assert "PART II" in titles
    assert "Item 7. Management's Discussion and Analysis" in titles
    # running headers and table total rows are rejected
    assert not any("FORM 10-K 2" in t for t in titles)
    assert "TOTAL 723" not in titles


def test_end_page_bounded_by_next_sibling() -> None:
    entries = [
        (1, "Alpha", 1),
        (2, "Beta", 3),
        (2, "Gamma", 3),
        (1, "Delta", 5),
    ]
    outline = pdf_outline._finalize(entries, num_pages=10)
    assert [(e.title, e.start_page, e.end_page) for e in outline] == [
        ("Alpha", 1, 4),  # child Beta/Gamma do not shorten the parent's range
        ("Beta", 3, 3),  # bounded by same-page sibling Gamma (clamped to start)
        ("Gamma", 3, 4),
        ("Delta", 5, 10),  # last entry runs to the end of the document
    ]
    sections = pdf_outline.page_sections(outline)
    assert sections[1] == "Alpha"
    assert sections[3] == "Gamma"  # nearest (last-started) active heading wins
    assert sections[4] == "Gamma"
    assert sections[5] == "Delta"
    assert sections[10] == "Delta"


def test_outline_capped_at_25() -> None:
    # one numbered heading per page, 30 pages -> capped at 25 entries
    pages = [(n, f"{n} Section number {n} for the cap test") for n in range(1, 31)]
    outline = pdf_outline.outline_for_pdf(b"not even a pdf", pages)
    assert len(outline) == pdf_outline.MAX_OUTLINE_ENTRIES == 25
    assert outline[0].title == "1 Section number 1 for the cap test"
    assert outline[-1].title == "25 Section number 25 for the cap test"


def test_chunk_text_populates_section_on_pdfs() -> None:
    pages = [
        (1, "First page body text long enough to survive the minimum length checks for sure."),
        (2, "Second page body text long enough to survive the minimum length checks here."),
    ]
    chunks = docindex.chunk_text(
        "\n\n".join(t for _, t in pages),
        kind="pdf",
        source="report.pdf",
        file_sha256="abc",
        file_date="",
        pages=pages,
        page_sections={1: "Intro", 2: "Body One"},
    )
    assert [c.section for c in chunks] == ["Intro", "Body One"]
    assert chunks[0].header == "report.pdf > Intro"
    assert chunks[1].header == "report.pdf > Body One"
    # flag-off / no mapping: byte-identical sections to the legacy behaviour
    plain = docindex.chunk_text(
        "\n\n".join(t for _, t in pages),
        kind="pdf",
        source="report.pdf",
        file_sha256="abc",
        file_date="",
        pages=pages,
    )
    assert [c.section for c in plain] == ["", ""]
    assert plain[0].header == "report.pdf > p. 1"
    # pages without an active heading keep an empty section
    partial = docindex.chunk_text(
        "\n\n".join(t for _, t in pages),
        kind="pdf",
        source="report.pdf",
        file_sha256="abc",
        file_date="",
        pages=pages,
        page_sections={2: "Body One"},
    )
    assert [c.section for c in partial] == ["", "Body One"]


def test_chunk_canonical_pptx_first_line_fallback() -> None:
    chunks = docindex.chunk_canonical(
        "Quarterly results and outlook for the next period\n"
        "Revenue grew across all reported segments during the quarter.",
        kind="pptx",
        source="deck.pptx",
        file_sha256="abc",
        file_date="",
        canonical_sha256="cabc",
        converter="markitdown",
    )
    assert chunks
    assert chunks[0].section == "Quarterly results and outlook for the next period"
    # a slide with a markdown heading keeps the heading, not the first line
    headed = docindex.chunk_canonical(
        "# Real Heading\nBody text under the real heading for the slide.",
        kind="pptx",
        source="deck.pptx",
        file_sha256="abc",
        file_date="",
        canonical_sha256="cabc",
        converter="markitdown",
    )
    assert headed[0].section == "Real Heading"


def test_load_file_end_to_end_sections(tmp_path: Any) -> None:
    pdf_path = tmp_path / "acme.pdf"
    pdf_path.write_bytes(
        _build_pdf_bytes(
            [
                "ACME ANNUAL REPORT\nItem 1. Business\n"
                "We design and sell widgets for consumers around the world since 1998.",
                "Item 2. Properties\n"
                "We operate forty retail stores in twelve states across the country.",
            ]
        )
    )
    idx = docindex.DocIndex(tmp_path)
    report = idx.refresh()
    assert report.added == ["acme.pdf"]
    chunks = [c for c in idx.chunks if c.source == "acme.pdf"]
    assert chunks
    assert chunks[0].section == "Item 1. Business"
    assert chunks[1].section == "Item 2. Properties"


def test_load_file_end_to_end_flag_off(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOICE_AGENT_PDF_OUTLINE", "0")
    pdf_path = tmp_path / "acme.pdf"
    pdf_path.write_bytes(
        _build_pdf_bytes(
            [
                "ACME ANNUAL REPORT\nItem 1. Business\n"
                "We design and sell widgets for consumers around the world since 1998.",
            ]
        )
    )
    idx = docindex.DocIndex(tmp_path)
    idx.refresh()
    chunks = [c for c in idx.chunks if c.source == "acme.pdf"]
    assert chunks
    assert all(c.section == "" for c in chunks)


def test_malformed_and_empty_inputs_zero_crash() -> None:
    pages = [(1, "1 Introduction\nSome body text here that goes on and on for a while.")]
    assert pdf_outline.outline_for_pdf(b"not a pdf at all", pages) is not None  # no raise
    assert pdf_outline.outline_for_pdf(b"", pages) is not None
    assert pdf_outline.outline_for_pdf(b"%PDF-1.4 truncated", pages) is not None
    assert pdf_outline.outline_for_pdf(b"whatever", []) == []
    assert pdf_outline.outline_for_pdf(b"whatever", [(1, "")]) == []
    assert pdf_outline.outline_for_pdf(b"whatever", [(1, None)]) == []  # type: ignore[arg-type]
    assert pdf_outline.page_sections([]) == {}
    assert pdf_outline.page_sections(None) == {}  # type: ignore[arg-type]


def test_flag_off_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOICE_AGENT_PDF_OUTLINE", "0")
    pages = [(1, "1 Introduction\nSome body text here that goes on and on for a while.")]
    assert pdf_outline.outline_for_pdf(b"whatever", pages) == []
    monkeypatch.setenv("VOICE_AGENT_PDF_OUTLINE", "off")
    assert pdf_outline.outline_for_pdf(b"whatever", pages) == []
    monkeypatch.delenv("VOICE_AGENT_PDF_OUTLINE")
    assert pdf_outline.enabled() is True
