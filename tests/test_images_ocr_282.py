"""Ticket 282: scan/CMap/vector page detection (pt^2 bounds), OCR line filter,
and .zip --ocr end-to-end (staged members + post-OCR file/card rebuild)."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path

import pytest

from voice_agent.rag.images import _is_cmap_garbage, list_pdf_images
from voice_agent.rag.ocr import filter_lines

# ---- synthetic PDF builder ----


def _jpg_bytes(w: int, h: int, color: tuple[int, int, int] = (240, 240, 240)) -> bytes:
    from PIL import Image  # type: ignore[import-untyped]

    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def _build_pdf(
    path: Path,
    page_w: float,
    page_h: float,
    content: str = "",
    image: tuple[bytes, int, int, float, float, float, float] | None = None,
) -> None:
    """Write a minimal one-page PDF: Helvetica text / vector ops in ``content``
    plus one optional DCT image XObject drawn at (x, y, draw_w, draw_h) pts."""
    has_img = image is not None
    stream = content
    if has_img:
        _jpeg, _px_w, _px_h, x, y, dw, dh = image
        draw = f"q {dw:g} 0 0 {dh:g} {x:g} {y:g} cm /Im0 Do Q"
        stream = f"{stream}\n{draw}" if stream else draw
    stream = stream or " "
    resources = "<< /Font << /F1 5 0 R >>"
    if has_img:
        resources += " /XObject << /Im0 6 0 R >>"
    resources += " >>"
    objs: dict[int, bytes] = {
        1: b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        2: b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        3: (
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w:g} {page_h:g}] "
            f"/Resources {resources} /Contents 4 0 R >>\nendobj\n"
        ).encode(),
        4: (
            f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n{stream}\nendstream\nendobj\n"
        ).encode(),
        5: b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    }
    if has_img:
        jpeg, px_w, px_h, _x, _y, _dw, _dh = image
        objs[6] = (
            (
                f"6 0 obj\n<< /Type /XObject /Subtype /Image /Width {px_w} /Height {px_h} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                f"/Length {len(jpeg)} >>\nstream\n"
            ).encode()
            + jpeg
            + b"\nendstream\nendobj\n"
        )
    body = b"".join(objs[i] for i in sorted(objs))
    offsets: dict[int, int] = {}
    pos = len(b"%PDF-1.4\n")
    for i in sorted(objs):
        offsets[i] = pos
        pos += len(objs[i])
    xref = f"xref\n0 {max(objs) + 1}\n0000000000 65535 f \n"
    for i in range(1, max(objs) + 1):
        xref += f"{offsets[i]:010d} 00000 n \n"
    trailer = f"trailer\n<< /Size {max(objs) + 1} /Root 1 0 R >>\nstartxref\n{pos}\n%%EOF\n"
    path.write_bytes(b"%PDF-1.4\n" + body + xref.encode() + trailer.encode())


# ---- slide scan: px^2 vs pt^2 ----


def test_full_page_low_dpi_image_is_scan(tmp_path: Path) -> None:
    """720x540 pt slide carrying a 360x270 px (36 dpi) full-page image.

    The old px^2 check (360*270 = 97,200 < 0.5 * 720*540 = 194,400) missed the
    scan; the get_bounds() area is 100% of the page in pt^2 -> flagged.
    """
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "slide.pdf"
    _build_pdf(pdf, 720, 540, image=(_jpg_bytes(360, 270), 360, 270, 0, 0, 720, 540))
    refs = list_pdf_images(pdf, "slide.pdf", page_texts={1: ""})
    assert [r.kind for r in refs] == ["pdf_scan_page"]
    assert refs[0].locator == "page 1"


def test_partial_high_dpi_image_is_not_scan(tmp_path: Path) -> None:
    """Same slide, but a 600x450 px photo only covers 9% of the page area.

    The old px^2 check (270,000 >= 194,400) flagged the page as a scan even
    though most of it is text; the bounds area (9% < 50%) does not.
    """
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "photo.pdf"
    text = (
        "Quarterly revenue grew to 4.2 million dollars as demand in the EMEA "
        "region continued to strengthen through the period. Operating margin "
        "improved to 18 percent on lower logistics costs. "
    ) * 20  # dense: stays in the per-image crop branch (ticket 301b)
    _build_pdf(
        pdf,
        720,
        540,
        content="BT /F1 12 Tf 40 500 Td (Quarterly results) Tj ET",
        image=(_jpg_bytes(600, 450), 600, 450, 0, 0, 216, 162),
    )
    refs = list_pdf_images(pdf, "photo.pdf", page_texts={1: text})
    assert not [r for r in refs if r.kind == "pdf_scan_page"]
    assert any(r.kind == "pdf_image" and (r.w, r.h) == (600, 450) for r in refs)


# ---- CMap garbage / sparse vector pages ----


def test_cmap_garbage_page_flagged(tmp_path: Path) -> None:
    """A page whose extracted text is CMap garbage (mostly non-printable
    control chars, alnum share far below 0.45) is flagged although it has
    many extracted chars (no full-page image, no tchars < 20)."""
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "cmap.pdf"
    _build_pdf(pdf, 612, 792, content="BT /F1 12 Tf 72 700 Td (Cover) Tj ET")
    garbage = ("\x01\x02\x03\x04#\x05\x06$%\x07\x08\x09\x10' ") * 300
    refs = list_pdf_images(pdf, "cmap.pdf", page_texts={1: garbage})
    assert [r.kind for r in refs] == ["pdf_scan_page"]


def test_dot_leader_toc_page_not_flagged(tmp_path: Path) -> None:
    """A TOC page of dotted leaders has a low alnum ratio but is fully
    printable -> not CMap garbage, not sparse, not flagged (the 10-K TOC
    regression class)."""
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "toc.pdf"
    _build_pdf(pdf, 612, 792, content="BT /F1 12 Tf 72 700 Td (TOC) Tj ET")
    toc = "Executive Summary" + "." * 120 + " 3\n" + "Financial discussion" + "." * 90 + " 21\n"
    refs = list_pdf_images(pdf, "toc.pdf", page_texts={1: toc})
    assert refs == []


def test_sparse_page_small_graphics_not_flagged(tmp_path: Path) -> None:
    """A 61-char 10-K TOC stub page with a small header rule: sparse text
    but no dominant vector/image object and few vector objects -> clean."""
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "stub.pdf"
    _build_pdf(
        pdf,
        612,
        792,
        content="100 700 60 4 re S\nBT /F1 12 Tf 72 600 Td (Table of Contents None.) Tj ET",
    )
    stub_text = "Table of Contents\nItem 1B.\nNone.\n15"
    refs = list_pdf_images(pdf, "stub.pdf", page_texts={1: stub_text})
    assert refs == []


def test_34char_vector_outline_page_flagged(tmp_path: Path) -> None:
    """A 34-char page around a dominant vector figure (afe620b9 p.8 shape):
    sparse text next to a vector-dominant page -> flagged. The old code
    skipped the page entirely because it has no image objects."""
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "vector.pdf"
    label = "Bankers: State Bank of India, Ltd."
    assert len(label) == 34
    _build_pdf(
        pdf,
        612,
        792,
        content=f"100 100 500 600 re S\nBT /F1 12 Tf 72 600 Td ({label}) Tj ET",
    )
    refs = list_pdf_images(pdf, "vector.pdf", page_texts={1: label})
    assert [r.kind for r in refs] == ["pdf_scan_page"]


def test_many_small_vector_objects_page_flagged(tmp_path: Path) -> None:
    """A vector-outlined page: the table is drawn as hundreds of small path
    objects, so no single object covers the page, but the count alone marks
    it (afe620b9 p.8 has ~300 tiny glyph paths)."""
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "outline.pdf"
    label = "Bankers: State Bank of India, Ltd."
    rects = " ".join(f"{160 + i % 10 * 40} {500 - i // 10 * 16} 4 7 re f" for i in range(60))
    _build_pdf(
        pdf,
        612,
        792,
        content=f"{rects}\nBT /F1 12 Tf 72 600 Td ({label}) Tj ET",
    )
    refs = list_pdf_images(pdf, "outline.pdf", page_texts={1: label})
    assert [r.kind for r in refs] == ["pdf_scan_page"]


def test_chart_slide_flagged_via_vector_coverage(tmp_path: Path) -> None:
    """A chart slide: title in the text layer, the chart drawn as one large
    vector object -> flagged on vector coverage even though the text layer
    is not sparse (140-char class)."""
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "chart.pdf"
    title = "Growth of Indian IT services industry by revenue segment, FY05 to FY06"
    _build_pdf(
        pdf,
        720,
        540,
        content=f"100 50 500 450 re S\nBT /F1 12 Tf 60 480 Td ({title[:60]}) Tj ET",
    )
    refs = list_pdf_images(pdf, "chart.pdf", page_texts={1: title})
    assert [r.kind for r in refs] == ["pdf_scan_page"]


def test_clean_10k_page_not_flagged(tmp_path: Path) -> None:
    """A dense 10-K text page with a small logo image is never flagged
    (ticket 282) — and since ticket 301 the small logo (< 8% of the page
    area, ~3.5"x1.7") is also not listed for OCR at all: it is exactly the
    logo class the whole-page re-render bug OCR'd dozens of times."""
    pytest.importorskip("pypdfium2")
    pdf = tmp_path / "10k.pdf"
    para = (
        "The Company's total assets increased to 4.8 billion dollars at "
        "December 31, 2021, compared with 4.5 billion dollars at December 31, "
        "2020. Net revenue for the fiscal year was 1.3 billion dollars, an "
        "increase of 22 percent, driven by volume and price. "
    )
    text = para * 8
    _build_pdf(
        pdf,
        612,
        792,
        content="BT /F1 10 Tf 50 750 Td (Financial discussion) Tj ET",
        image=(_jpg_bytes(100, 50), 100, 50, 462, 700, 100, 50),
    )
    refs = list_pdf_images(pdf, "10k.pdf", page_texts={1: text})
    assert refs == []


def test_content_image_over_8pct_area_is_listed(tmp_path: Path) -> None:
    """An image covering >= 8% of the page (a real figure) with a rendered
    short side >= 150 px is listed, and the ref carries its bounds and
    area_frac (ticket 301: the crop metadata)."""
    pytest.importorskip("pypdfium2")
    from voice_agent.rag.images import IMAGE_MIN_AREA_FRAC, _rendered_short_side_px

    pdf = tmp_path / "fig.pdf"
    # 612x792 page; figure drawn at (50, 200) 500x440 pt = 45.8% of the page.
    _build_pdf(
        pdf,
        612,
        792,
        content="BT /F1 12 Tf 40 740 Td (Results) Tj ET"
        + " " * 400
        + "More dense body text so the page is clearly not sparse in any way " * 3,
        image=(_jpg_bytes(1000, 880), 1000, 880, 50, 200, 500, 440),
    )
    refs = list_pdf_images(pdf, "fig.pdf", page_texts={1: "dense body text " * 200})
    imgs = [r for r in refs if r.kind == "pdf_image"]
    assert len(imgs) == 1
    r = imgs[0]
    assert r.bounds is not None
    assert abs(r.bounds[0] - 50.0) < 1.0 and abs(r.bounds[2] - 550.0) < 1.0
    assert r.area_frac >= IMAGE_MIN_AREA_FRAC
    assert _rendered_short_side_px(r.bounds, 612.0, 792.0) >= 150


def test_is_cmap_garbage() -> None:
    # mostly non-printable control chars with a few symbols -> garbage
    assert _is_cmap_garbage("\x01\x02\x03#\x04\x05$\x06\x07" * 50)
    # dot-leader TOC: low alnum ratio but fully printable -> clean
    toc = "Executive Summary" + "." * 120 + " 3\n"
    assert not _is_cmap_garbage(toc)
    assert not _is_cmap_garbage("Regular clean sentence with words")


# ---- filter_lines: split when raw_lines is None, real confidences ----


def test_filter_lines_splits_and_drops_garbage() -> None:
    text = "Growth was 5.3 percent\n\x01\x02\x03\x04\x05g\nSecond line kept"
    filtered, conf = filter_lines(text)
    assert filtered == "Growth was 5.3 percent\nSecond line kept"
    # no engine confidences -> 1.0 per kept line (the old code returned a fake 0.9)
    assert conf == 1.0


def test_filter_lines_drops_low_confidence_line() -> None:
    filtered, conf = filter_lines("Low conf line\nGood line", line_confs=[0.30, 0.99])
    assert filtered == "Good line"
    assert conf == 0.99


def test_filter_lines_preserves_real_confs() -> None:
    filtered, conf = filter_lines("alpha\nbeta", line_confs=[0.98, 0.94])
    assert filtered == "alpha\nbeta"
    assert conf == pytest.approx(0.96)


def test_filter_lines_explicit_raw_lines() -> None:
    filtered, conf = filter_lines("", raw_lines=["kept one", "kept two"], line_confs=[0.9, 0.8])
    assert filtered == "kept one\nkept two"
    assert conf == pytest.approx(0.85)


def test_filter_lines_empty() -> None:
    assert filter_lines("") == ("", 0.0)


def test_run_ocr_v3_output_object(monkeypatch: pytest.MonkeyPatch) -> None:
    """rapidocr>=3 returns a RapidOCROutput (numpy ``boxes``, ``txts``,
    ``scores``), not the v1/v2 tuple — run_ocr must parse the real
    per-line confidences (and never trip on numpy truthiness)."""
    import numpy as np  # type: ignore[import-untyped]

    from voice_agent.rag import ocr as ocr_mod

    class _Out:
        boxes = np.zeros((2, 4, 2), dtype=np.float32)
        txts = ("High confidence line", "Low confidence line")
        scores = (0.98, 0.31)

    monkeypatch.setattr(ocr_mod, "_ENGINE", lambda img: _Out())
    monkeypatch.setattr(ocr_mod, "_build_rapidocr_engine", lambda: True)
    text, conf, line_confs = ocr_mod.run_ocr(b"png-bytes", kind="pdf_image")
    assert text == "High confidence line\nLow confidence line"
    assert line_confs == [0.98, 0.31]
    assert conf == pytest.approx((0.98 + 0.31) / 2)
    # the low-confidence line must be dropped downstream
    filtered, fconf = ocr_mod.filter_lines(text, line_confs=line_confs)
    assert filtered == "High confidence line"
    assert fconf == pytest.approx(0.98)


# ---- .zip --ocr end-to-end ----


def _scanned_deck_pdf(tmp_path: Path, lines: list[str]) -> Path:
    """A multi-page slide deck where every page is a full-page image (no text layer)."""
    from PIL import Image, ImageDraw, ImageFont  # type: ignore[import-untyped]

    pages = []
    for line in lines:
        img = Image.new("RGB", (1000, 750), "white")
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.load_default(size=48)
        except TypeError:  # older Pillow
            font = ImageFont.load_default()
        draw.text((60, 300), line, fill="black", font=font)
        pages.append(img)
    deck = tmp_path / "deck.pdf"
    pages[0].save(deck, format="PDF", save_all=True, append_images=pages[1:])
    return deck


def test_zip_ocr_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A .zip of a scanned PDF ingested with ocr_run=True: the OCR phase
    renders the staged member (raw_root=work_dir), files.status is 'ok',
    n_chunks is updated, chunks are page-ordered and a file card is rebuilt."""
    pytest.importorskip("pypdfium2")
    from voice_agent.rag import ocr as ocr_mod
    from voice_agent.rag.ingest import ingest

    deck = _scanned_deck_pdf(
        tmp_path, ["GODFREY PHILLIPS grew 5.3 percent", "Bank of Baroda 2005 results"]
    )
    zip_path = tmp_path / "corpus.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.write(deck, "deck.pdf")

    monkeypatch.setattr(ocr_mod, "engine_available", lambda: True)
    # legacy 2-tuple shape: also exercises the compat unpack in ocr_image
    monkeypatch.setattr(
        ocr_mod,
        "run_ocr",
        lambda img, kind="": ("GODFREY PHILLIPS grew 5.3 percent in 2005", 0.95),
    )

    db = tmp_path / "corpus.db"
    report = ingest(zip_path, db, workers=0, ocr_run=True, ocr_deadline_min=1)
    assert report.ok == 1

    conn = sqlite3.connect(str(db))
    try:
        row = conn.execute(
            "SELECT status, n_chunks FROM files WHERE rel_key = 'deck.pdf'"
        ).fetchone()
        assert row is not None
        assert row[0] == "ok"
        assert row[1] >= 1

        chunks = conn.execute(
            "SELECT page, text, ocr_confidence FROM chunk_data WHERE converter = 'ocr' ORDER BY ord"
        ).fetchall()
        assert len(chunks) == 2
        assert "GODFREY" in chunks[0][1]
        assert chunks[0][2] is not None
        # page-ordered, no ord ties (the old code inserted every OCR chunk at ord 0)
        assert [c[0] for c in chunks] == [1, 2]
        ords = [r[0] for r in conn.execute("SELECT ord FROM chunk_data ORDER BY ord")]
        assert ords == list(range(len(ords)))

        card = conn.execute(
            "SELECT card_text FROM file_cards WHERE rel_key = 'deck.pdf'"
        ).fetchone()
        assert card is not None and len(card[0]) > 10

        read = conn.execute("SELECT COUNT(*) FROM images WHERE status = 'read'").fetchone()[0]
        assert read == 2
    finally:
        conn.close()

    # the staging dir must be cleaned up after the OCR phase
    assert not (tmp_path / "corpus.db.work").exists()


def test_zip_without_ocr_keeps_old_behaviour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without --ocr nothing is OCR'd: images stay pending, no OCR chunks."""
    pytest.importorskip("pypdfium2")
    from voice_agent.rag import ocr as ocr_mod
    from voice_agent.rag.ingest import ingest

    deck = _scanned_deck_pdf(tmp_path, ["GODFREY PHILLIPS grew 5.3 percent"])
    zip_path = tmp_path / "corpus.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.write(deck, "deck.pdf")

    monkeypatch.setattr(ocr_mod, "engine_available", lambda: False)
    db = tmp_path / "corpus.db"
    ingest(zip_path, db, workers=0, ocr_run=False)

    conn = sqlite3.connect(str(db))
    try:
        n_chunks = conn.execute("SELECT COUNT(*) FROM chunk_data").fetchone()[0]
        assert n_chunks == 0
        pending = conn.execute("SELECT COUNT(*) FROM images WHERE status = 'pending'").fetchone()[0]
        assert pending >= 1
    finally:
        conn.close()
    assert not (tmp_path / "corpus.db.work").exists()
