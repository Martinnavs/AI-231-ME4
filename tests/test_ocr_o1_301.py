"""Ticket 301 (O-1): embedded images are cropped, logos/small images skipped,
same-page duplicate OCR text dropped, and RapidOCR det runs with
``limit_type="max"``.

The defect (verified on corpus25-ocr): ``extract_image_bytes`` rendered the
WHOLE page at 72 dpi once per embedded ``pdf_image`` (22 images on one page
= 22 identical whole-page OCR runs), so 1,230 OCR chunks held only 655
distinct (file, page, text).
"""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import pytest

from voice_agent.rag.images import (
    IMAGE_LOGO_MIN_PAGES,
    IMAGE_MIN_AREA_FRAC,
    ImageRef,
    list_pdf_images,
)
from voice_agent.rag.ocr import OcrSession, _engine_params, extract_image_bytes, ocr_image

# ---- synthetic multi-image PDF builder -------------------------------------


def _jpg_bytes(w: int, h: int, color: tuple[int, int, int]) -> bytes:
    from PIL import Image  # type: ignore[import-untyped]

    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _pattern_bytes(w: int, h: int, color: tuple[int, int, int]) -> bytes:
    """A JPEG with diagonal stripes (non-solid: passes should_skip's variance
    check, unlike a flat colour)."""
    from PIL import Image, ImageDraw  # type: ignore[import-untyped]

    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)
    step = max(16, w // 8)
    for x in range(-h, w, step):
        draw.line([(x, 0), (x + h, h)], fill=color, width=max(8, step // 2))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _page_text(i: int, n: int = 8) -> str:
    """~200 chars of dense text so the page is neither sparse nor a scan."""
    return (
        f"Page {i} body text: quarterly revenue grew to four point two million "
        "dollars and operating margin improved to eighteen percent. "
    ) * n


def _build_pdf(
    path: Path,
    pages: list[dict],
    page_w: float = 612.0,
    page_h: float = 792.0,
) -> dict:
    """Minimal multi-page PDF.

    ``pages``: one dict per page: ``{"text": str, "images": [(jpeg, px_w,
    px_h, x, y, dw, dh), ...]}``. Images are drawn via their own DCT XObject;
    identical bytes across pages may share one XObject id (returned mapping:
    tuple(bytes) -> xobject id).
    """
    objs: dict[int, bytes] = {}
    next_id = 1
    page_obj_ids: list[int] = []
    xobj_ids: dict[tuple[bytes], int] = {}

    def alloc() -> int:
        nonlocal next_id
        i = next_id
        next_id += 1
        return i

    n_pages = len(pages)
    catalog_id = alloc()
    pages_id = alloc()
    font_id = alloc()
    objs[font_id] = (
        f"{font_id} 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    ).encode()

    for pi, spec in enumerate(pages):
        page_id = alloc()
        content_id = alloc()
        xrefs: list[int] = []
        for jpeg, px_w, px_h, *_rest in spec.get("images", []):
            key = (jpeg,)
            if key not in xobj_ids:
                xid = alloc()
                xobj_ids[key] = xid
                objs[xid] = (
                    (
                        f"{xid} 0 obj\n<< /Type /XObject /Subtype /Image /Width {px_w} "
                        f"/Height {px_h} /ColorSpace /DeviceRGB /BitsPerComponent 8 "
                        f"/Filter /DCTDecode /Length {len(jpeg)} >>\nstream\n"
                    ).encode()
                    + jpeg
                    + b"\nendstream\nendobj\n"
                )
            xrefs.append(xobj_ids[key])
        # ONE single-line Tj carrying the FULL text: it stays a single
        # content object (pypdfium2 emits one PdfTextObj per Tj, so wrapped
        # multi-line text would push the image object indices past 1..N), and
        # pypdf's text layer still reports the full length — which is what the
        # ticket 301b sparse-text rule reads via ingest.
        text = spec.get("text", "body")
        esc = text.replace("\\", "\\\\").replace("(", r"\(").replace(")", r"\)")
        stream = f"BT /F1 12 Tf 40 {page_h - 60:g} Td ({esc}) Tj ET"
        for (_jpeg, _pw, _ph, x, y, dw, dh), xid in zip(spec.get("images", []), xrefs, strict=True):
            stream += f"\nq {dw:g} 0 0 {dh:g} {x:g} {y:g} cm /Im{pi}_{xid} Do Q"
        objs[content_id] = (
            f"{content_id} 0 obj\n<< /Length {len(stream)} >>\nstream\n"
            f"{stream}\nendstream\nendobj\n"
        ).encode()
        res = f"<< /Font << /F1 {font_id} 0 R >>"
        if xrefs:
            res += " /XObject <<"
            for (_jpeg, *_rest), xid in zip(spec.get("images", []), xrefs, strict=True):
                res += f" /Im{pi}_{xid} {xid} 0 R"
            res += " >>"
        res += " >>"
        objs[page_id] = (
            f"{page_id} 0 obj\n<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 {page_w:g} {page_h:g}] /Resources {res} "
            f"/Contents {content_id} 0 R >>\nendobj\n"
        ).encode()
        page_obj_ids.append(page_id)

    kids = " ".join(f"{i} 0 R" for i in page_obj_ids)
    objs[catalog_id] = (
        f"{catalog_id} 0 obj\n<< /Type /Catalog /Pages {pages_id} 0 R >>\nendobj\n"
    ).encode()
    objs[pages_id] = (
        f"{pages_id} 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>\nendobj\n"
    ).encode()

    body = b"".join(objs[i] for i in sorted(objs))
    pos = len(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for i in sorted(objs):
        offsets[i] = pos
        pos += len(objs[i])
    xref = f"xref\n0 {next_id}\n0000000000 65535 f \n"
    for i in range(1, next_id):
        xref += f"{offsets.get(i, 0):010d} 00000 n \n"
    trailer = f"trailer\n<< /Size {next_id} /Root {catalog_id} 0 R >>\nstartxref\n{pos}\n%%EOF\n"
    path.write_bytes(b"%PDF-1.4\n" + body + xref.encode() + trailer.encode())
    return {"page_ids": page_obj_ids, "xobj_ids": xobj_ids}


def _png_gradient(w: int = 300, h: int = 300) -> bytes:
    """A non-solid, incompressible PNG big enough to pass should_skip's
    pre-checks (a smooth gradient compresses below MIN_NBYTES)."""
    import random  # noqa: PLC0415

    from PIL import Image  # type: ignore[import-untyped]

    rng = random.Random(301)
    img = Image.new("RGB", (w, h), "white")
    img.putdata(
        [
            (
                (i * 255 // max(w - 1, 1) + rng.randrange(0, 40)) % 256,
                (120 + rng.randrange(0, 40)) % 256,
                (255 - i * 255 // max(w - 1, 1) + rng.randrange(0, 40)) % 256,
            )
            for i in range(w * h)
        ]
    )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---- crop: distinct per-image crops, not whole-page renders -----------------


def test_three_images_three_distinct_crops(tmp_path: Path) -> None:
    """A page with 3 embedded images yields 3 DISTINCT crops of the right
    size and content — not 3 identical 72-dpi whole-page renders (the O-1
    defect). (The page carries DENSE text: a sparse-text figure page takes
    the ticket 301b page-level whole-page path instead of per-image crops.)"""
    pytest.importorskip("pypdfium2")
    from PIL import Image  # type: ignore[import-untyped]

    red = _jpg_bytes(300, 300, (220, 40, 40))
    green = _jpg_bytes(300, 300, (40, 200, 60))
    blue = _jpg_bytes(300, 300, (50, 60, 220))
    text = _page_text(1, 24)  # dense: stays in the per-image crop branch
    pdf = tmp_path / "three.pdf"
    # 720x540 slide; three 180x180 pt images (8.3% area each) across the page.
    _build_pdf(
        pdf,
        [
            {
                "text": text,
                "images": [
                    (red, 300, 300, 40, 100, 180, 180),
                    (green, 300, 300, 270, 100, 180, 180),
                    (blue, 300, 300, 500, 100, 180, 180),
                ],
            }
        ],
        page_w=720.0,
        page_h=540.0,
    )
    refs = [r for r in list_pdf_images(pdf, "three.pdf", page_texts={1: text})]
    imgs = [r for r in refs if r.kind == "pdf_image"]
    assert len(imgs) == 3, f"expected 3 listed images, got {[r.locator for r in refs]}"
    assert [r.locator for r in imgs] == [
        "page 1 / image 1",
        "page 1 / image 2",
        "page 1 / image 3",
    ]
    # crop metadata recorded on the ref
    assert all(r.bounds is not None and r.area_frac >= IMAGE_MIN_AREA_FRAC for r in imgs)

    got = []
    for ref in imgs:
        raw = extract_image_bytes(ref, tmp_path)
        im = Image.open(io.BytesIO(raw))
        got.append((im.size, im.convert("RGB"), raw))

    page_px_w = 720 * 200 / 72  # a whole 200-dpi page render would be 2000x1500
    for (w, h), _rgb, _raw in got:
        # each crop is roughly 180 pt at 200 dpi (~500 px) + padding —
        # never the whole page
        assert max(w, h) < page_px_w * 0.5
        assert min(w, h) > 300  # and far larger than the old 72-dpi 180-pt box
    # the three crops are pairwise different (distinct content)
    (s0, rgb0, b0), (s1, rgb1, b1), (s2, rgb2, b2) = got
    assert b0 != b1 != b2 and b0 != b2

    # content check: each crop is dominated by its own colour
    def mean(im: object) -> tuple[int, int, int]:
        pix = im.convert("RGB").resize((8, 8))  # type: ignore[union-attr]
        data = list(pix.getdata())  # type: ignore[union-attr]
        n = len(data)
        return (
            sum(p[0] for p in data) // n,
            sum(p[1] for p in data) // n,
            sum(p[2] for p in data) // n,
        )

    m0, m1, m2 = mean(rgb0), mean(rgb1), mean(rgb2)
    assert m0[0] > 150 and m0[0] > m0[1] + 40 and m0[0] > m0[2] + 40  # red
    assert m1[1] > 120 and m1[1] > m1[0] + 40 and m1[1] > m1[2] + 40  # green
    assert m2[2] > 150 and m2[2] > m2[0] + 40 and m2[2] > m2[1] + 40  # blue


def test_missing_object_falls_back_to_whole_page(tmp_path: Path) -> None:
    """A pdf_image ref whose object index no longer exists falls back to the
    old whole-page render (the image must never be silently dropped)."""
    pytest.importorskip("pypdfium2")
    from PIL import Image  # type: ignore[import-untyped]

    red = _jpg_bytes(300, 300, (220, 40, 40))
    pdf = tmp_path / "one.pdf"
    _build_pdf(
        pdf,
        [{"text": _page_text(1), "images": [(red, 300, 300, 40, 500, 200, 200)]}],
    )
    ref = ImageRef(
        rel_key="one.pdf",
        locator="page 1 / image 99",
        kind="pdf_image",
        w=300,
        h=300,
        nbytes=len(red),
        sha256="x" * 64,
    )
    im = Image.open(io.BytesIO(extract_image_bytes(ref, tmp_path)))
    assert im.size == (612, 792)  # the 72-dpi whole-page fallback


# ---- listing hygiene: logo dedupe, area and rendered-size skips -------------


def test_logo_on_three_or_more_pages_skipped(tmp_path: Path) -> None:
    """A page with a small running logo (< 8% area) plus a unique per-page
    figure: the logo is never listed (area rule), the unique figure is
    listed once per page."""
    pytest.importorskip("pypdfium2")
    logo = _jpg_bytes(200, 200, (200, 190, 40))
    pdf = tmp_path / "logo4.pdf"
    pages = [
        {
            "text": _page_text(i, 24),  # dense: per-image crop branch
            "images": [
                (_pattern_bytes(400, 300, (60, 60, 160 + i * 20)), 400, 300, 40, 200, 350, 260),
                (logo, 200, 200, 452, 512, 140, 140),  # ~4% area: skipped
            ],
        }
        for i in range(4)
    ]
    _build_pdf(pdf, pages)
    refs = list_pdf_images(
        pdf,
        "logo4.pdf",
        page_texts={i: _page_text(i, 24) for i in range(1, 5)},
    )
    locs = [r.locator for r in refs if r.kind == "pdf_image"]
    assert locs == [
        "page 1 / image 1",
        "page 2 / image 1",
        "page 3 / image 1",
        "page 4 / image 1",
    ]


def test_large_logo_on_three_pages_skipped_but_not_two(tmp_path: Path) -> None:
    """A logo big enough to pass the area rule (>= 8%): skipped on 3+ pages,
    listed on 2."""
    pytest.importorskip("pypdfium2")
    logo = _jpg_bytes(500, 500, (200, 190, 40))

    def build(n_pages: int, name: str) -> list:
        pdf = tmp_path / name
        pages = [
            {
                "text": _page_text(i, 24),  # dense: per-image crop branch
                "images": [(logo, 500, 500, 40, 300, 450, 450)],  # 41% area
            }
            for i in range(n_pages)
        ]
        _build_pdf(pdf, pages)
        return list_pdf_images(
            pdf, name, page_texts={i: _page_text(i, 24) for i in range(1, n_pages + 1)}
        )

    assert IMAGE_LOGO_MIN_PAGES == 3
    refs3 = build(3, "logo3.pdf")
    assert [r.kind for r in refs3 if r.kind == "pdf_image"] == []
    refs2 = build(2, "logo2.pdf")
    assert [r.locator for r in refs2 if r.kind == "pdf_image"] == [
        "page 1 / image 1",
        "page 2 / image 1",
    ]


def test_thin_strip_passing_area_but_below_render_size_skipped(tmp_path: Path) -> None:
    """A 50x790 pt strip on a 612x792 page: 8.2% area (passes the area rule)
    but its rendered short side is 50*200/72 = 139 px < 150 px -> skipped."""
    pytest.importorskip("pypdfium2")
    strip = _jpg_bytes(60, 900, (90, 140, 90))
    text = _page_text(1, 24)  # dense: per-image crop branch
    pdf = tmp_path / "strip.pdf"
    _build_pdf(
        pdf,
        [{"text": text, "images": [(strip, 60, 900, 0, 1, 50, 790)]}],
    )
    refs = list_pdf_images(pdf, "strip.pdf", page_texts={1: text})
    assert [r.kind for r in refs if r.kind == "pdf_image"] == []


# ---- engine params: Det.limit_type = "max" ----------------------------------


def test_det_limit_type_is_max() -> None:
    """Ticket 301: rapidocr's default limit_type is 'min', which UP-samples
    portrait pages until the short side hits limit_side_len (blurry det
    input); 'max' caps the long side instead."""
    params = _engine_params()
    assert params["Det.limit_type"] == "max"
    assert params["Det.limit_side_len"] == 960


# ---- duplicate (file, page, text) chunks ------------------------------------


def _ref(sha: str, rel_key: str = "doc.pdf", locator: str = "page 1 / image 1") -> ImageRef:
    return ImageRef(
        rel_key=rel_key,
        locator=locator,
        kind="pdf_image",
        w=400,
        h=400,
        nbytes=100_000,
        sha256=sha,
    )


def test_same_page_text_deduped_in_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two different pdf_image objects on the same page yielding identical
    OCR text: the second is dropped (empty text, 'duplicate page text')
    instead of becoming an exact-duplicate chunk."""
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setattr(ocr_mod, "run_ocr", lambda img, kind="": ("SAME LINE\nMORE TEXT", 0.93))
    raw = _png_gradient()
    session = OcrSession()
    t1, c1, n1 = ocr_image(_ref("a" * 64), raw, session)
    assert t1 == "SAME LINE\nMORE TEXT" and n1 == "read"
    t2, _c2, n2 = ocr_image(_ref("b" * 64), raw, session)
    assert t2 == "" and n2 == "duplicate page text"
    assert session.read_count == 1 and session.duplicate_count == 1
    # same text on a DIFFERENT page is not a (file, page, text) duplicate
    t3, _c3, n3 = ocr_image(_ref("c" * 64, locator="page 2 / image 1"), raw, session)
    assert t3 == "SAME LINE\nMORE TEXT" and n3 == "read"
    # and on a different file it is kept too
    t4, _c4, n4 = ocr_image(_ref("d" * 64, rel_key="other.pdf"), raw, session)
    assert t4 == "SAME LINE\nMORE TEXT" and n4 == "read"


def test_zip_ocr_two_same_text_images_one_chunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end through ingest: a page with two large images that OCR to
    the same text yields exactly ONE OCR chunk (the 2310.07609v1 p.5 defect:
    22 images -> 22x3 identical chunks)."""
    pytest.importorskip("pypdfium2")
    from voice_agent.rag import ocr as ocr_mod
    from voice_agent.rag.ingest import ingest

    red = _pattern_bytes(400, 400, (220, 40, 40))
    green = _pattern_bytes(400, 400, (40, 200, 60))
    text = _page_text(1, 24)  # dense: per-image crop branch
    src = tmp_path / "src"
    src.mkdir()
    _build_pdf(
        src / "doc.pdf",
        [
            {
                "text": text,
                "images": [
                    (red, 400, 400, 30, 350, 250, 250),  # 12.9% area
                    (green, 400, 400, 330, 350, 250, 250),  # 12.9% area
                ],
            }
        ],
    )
    monkeypatch.setattr(ocr_mod, "engine_available", lambda: True)
    monkeypatch.setattr(
        ocr_mod,
        "run_ocr",
        lambda img, kind="": ("QUARTERLY REVENUE GREW TO 4.2 MILLION", 0.95),
    )
    db = tmp_path / "corpus.db"
    report = ingest(src, db, workers=0, ocr_run=True, ocr_deadline_min=1)
    assert report.ok == 1

    conn = sqlite3.connect(str(db))
    try:
        chunks = conn.execute(
            "SELECT page, text FROM chunk_data WHERE converter = 'ocr' ORDER BY ord"
        ).fetchall()
        assert len(chunks) == 1
        assert "QUARTERLY REVENUE" in chunks[0][1]
        # distinct (file, page, text) == total: zero exact duplicates
        total = conn.execute("SELECT COUNT(*) FROM chunk_data WHERE fmt = 'ocr'").fetchone()[0]
        distinct = conn.execute(
            "SELECT COUNT(*) FROM (SELECT 1 FROM chunk_data WHERE fmt = 'ocr'"
            " GROUP BY rel_key, page, text)"
        ).fetchone()[0]
        assert total == distinct == 1
        # one image read, one unread 'duplicate page text'
        notes = [n for n in conn.execute("SELECT note FROM images").fetchall()]
        assert any("duplicate page text" in (n or "") for n in notes)
    finally:
        conn.close()


def test_pdf_render_skips_normalize_reencode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For pdf kinds the render PNG is passed to the engine as-is (no
    _normalize_image re-open/re-encode/downsample); other kinds are still
    normalized."""
    from voice_agent.rag import ocr as ocr_mod

    seen: list[bytes] = []

    def _capture(img: bytes, kind: str = "") -> tuple:
        seen.append(img)
        return ("line one", 0.9)

    monkeypatch.setattr(ocr_mod, "run_ocr", _capture)
    raw = _png_gradient(1200, 800)  # > 960 px: normalize WOULD downsample it
    session = OcrSession()
    ocr_image(_ref("e" * 64), raw, session)
    assert seen[0] == raw  # pdf_image: untouched render bytes

    # a non-pdf kind still goes through _normalize_image (resized to max_long)
    from PIL import Image  # type: ignore[import-untyped]

    big = Image.open(io.BytesIO(seen[0]))
    assert big.size == (1200, 800)
    file_ref = ImageRef(
        rel_key="photo.png",
        locator="photo.png",
        kind="image_file",
        w=1200,
        h=800,
        nbytes=len(raw),
        sha256="f" * 64,
    )
    session2 = OcrSession()
    ocr_image(file_ref, raw, session2)
    normalized = Image.open(io.BytesIO(seen[1]))
    assert max(normalized.size) == 960  # downsampled by _normalize_image


# ---- page-level whole-page OCR (ticket 301b regressions) --------------------


def test_sparse_figure_page_listed_page_level_not_per_image(tmp_path: Path) -> None:
    """Regression class 1 (q0304): a page with LITTLE native text and one
    embedded figure (2305.13186v3 p.24/p.27: 377-1248 native chars, the
    'Figure N:' caption 200-480 pt below the image bounds, outside any crop
    pad). The page is listed ONCE as a page-level ref (kind "pdf_page",
    locator "page 1"), not per-image; extract_image_bytes renders the whole
    page at IMAGE_RENDER_DPI, not a crop."""
    pytest.importorskip("pypdfium2")
    from PIL import Image  # type: ignore[import-untyped]

    from voice_agent.rag.images import IMAGE_RENDER_DPI, PAGE_LEVEL_SPARSE_CHARS

    assert PAGE_LEVEL_SPARSE_CHARS == 1500
    fig = _pattern_bytes(400, 300, (80, 120, 160))
    text = _page_text(1, 4)  # ~500 native chars: sparse
    pdf = tmp_path / "figpage.pdf"
    _build_pdf(pdf, [{"text": text, "images": [(fig, 400, 300, 60, 300, 300, 200)]}])
    refs = list_pdf_images(pdf, "figpage.pdf", page_texts={1: text})
    assert [r.kind for r in refs] == ["pdf_page"]
    assert refs[0].locator == "page 1"
    im = Image.open(io.BytesIO(extract_image_bytes(refs[0], tmp_path)))
    # whole A4 page at IMAGE_RENDER_DPI (not a 300x200-pt crop, not 72 dpi)
    assert abs(im.width - 612 * IMAGE_RENDER_DPI / 72) <= 2
    assert abs(im.height - 792 * IMAGE_RENDER_DPI / 72) <= 2


def test_crops_covering_most_of_page_listed_page_level(tmp_path: Path) -> None:
    """Regression class 2: embedded objects covering >= PAGE_LEVEL_COVER_FRAC
    of the page (on a DENSE page, so the sparse rule does not fire): one
    whole-page OCR instead of N crops — equal cost, and the gaps between the
    subfigures are captured too."""
    pytest.importorskip("pypdfium2")
    from voice_agent.rag.images import PAGE_LEVEL_COVER_FRAC

    assert PAGE_LEVEL_COVER_FRAC == 0.50
    red = _pattern_bytes(400, 400, (220, 40, 40))
    green = _pattern_bytes(400, 400, (40, 200, 60))
    text = _page_text(1, 24)  # dense: the sparse rule must NOT fire
    pdf = tmp_path / "covered.pdf"
    # two 560x330 pt figures stacked: 38.1% each, 76.2% total of the page
    _build_pdf(
        pdf,
        [
            {
                "text": text,
                "images": [
                    (red, 400, 400, 20, 30, 560, 330),
                    (green, 400, 400, 20, 380, 560, 330),
                ],
            }
        ],
    )
    refs = list_pdf_images(pdf, "covered.pdf", page_texts={1: text})
    assert [r.kind for r in refs] == ["pdf_page"]
    assert refs[0].locator == "page 1"


def test_logo_only_sparse_pages_never_page_level(tmp_path: Path) -> None:
    """Logo dedupe wins over the page-level fallback: a sparse deck whose
    only image is a running logo (identical bytes on 3+ pages) gets NO refs
    at all — the pre-O-1 corpus re-rendered such pages whole at 72 dpi once
    per page for pure native-text redundancy (a5879805: 15 pages, one logo)."""
    pytest.importorskip("pypdfium2")
    logo = _jpg_bytes(300, 200, (200, 190, 40))
    pdf = tmp_path / "logodeck.pdf"
    pages = [
        {"text": _page_text(i, 3), "images": [(logo, 300, 200, 200, 700, 212, 141)]}
        for i in range(4)
    ]
    _build_pdf(pdf, pages)
    refs = list_pdf_images(
        pdf,
        "logodeck.pdf",
        page_texts={i: _page_text(i, 3) for i in range(1, 5)},
    )
    assert refs == []  # sparse, but the only image is a logo -> no OCR at all


def test_dense_page_with_figure_keeps_per_image_crop(tmp_path: Path) -> None:
    """Above PAGE_LEVEL_SPARSE_CHARS the page keeps the per-image crops (the
    page-level fallback must not over-trigger)."""
    pytest.importorskip("pypdfium2")
    fig = _pattern_bytes(400, 300, (80, 120, 160))
    text = _page_text(1, 30)  # ~3750 chars > 1500
    pdf = tmp_path / "densefig.pdf"
    _build_pdf(pdf, [{"text": text, "images": [(fig, 400, 300, 60, 300, 300, 200)]}])
    refs = list_pdf_images(pdf, "densefig.pdf", page_texts={1: text})
    assert [r.kind for r in refs] == ["pdf_image"]
    assert refs[0].locator == "page 1 / image 1"


def _build_figpage_with_caption(path: Path, caption: str) -> None:
    """A 612x792 PDF: a title line at the top, a striped figure in the
    upper-middle (y 440-700 pt), and a caption line FAR below the figure
    (y ~120 pt) — 306 pt below its bounds, outside any crop padding."""
    fig = _pattern_bytes(600, 400, (90, 130, 170))
    stream = (
        "BT /F1 14 Tf 60 740 Td (Sparse figure page) Tj ET\n"
        "q 400 0 0 260 60 440 cm /Im0 Do Q\n"
        f"BT /F1 14 Tf 60 120 Td ({caption}) Tj ET\n"
    )
    objs: dict[int, bytes] = {
        1: b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        2: b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        3: (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 5 0 R >> /XObject << /Im0 6 0 R >> >> "
            b"/Contents 4 0 R >>\nendobj\n"
        ),
        4: (f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n{stream}endstream\nendobj\n").encode(),
        5: b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        6: (
            (
                f"6 0 obj\n<< /Type /XObject /Subtype /Image /Width 600 /Height 400 "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                f"/Length {len(fig)} >>\nstream\n"
            ).encode()
            + fig
            + b"\nendstream\nendobj\n"
        ),
    }
    body = b"".join(objs[i] for i in sorted(objs))
    pos = len(b"%PDF-1.4\n")
    offsets = {}
    for i in sorted(objs):
        offsets[i] = pos
        pos += len(objs[i])
    xref = f"xref\n0 {max(objs) + 1}\n0000000000 65535 f \n"
    for i in range(1, max(objs) + 1):
        xref += f"{offsets[i]:010d} 00000 n \n"
    trailer = f"trailer\n<< /Size {max(objs) + 1} /Root 1 0 R >>\nstartxref\n{pos}\n%%EOF\n"
    path.write_bytes(b"%PDF-1.4\n" + body + xref.encode() + trailer.encode())


def test_page_level_ocr_captures_caption_below_figure(tmp_path: Path) -> None:
    """End-to-end through ingest with the REAL OCR engine: the q0304
    regression class — a sparse figure page whose caption sits far below the
    image bounds (outside any crop padding). The page-level whole-page OCR
    must capture the caption line; per-image crops would miss it entirely
    (2305.13186v3 p.24: 'Figure 11: ...' 206 pt below the nearest image)."""
    pytest.importorskip("pypdfium2")
    from voice_agent.rag import ocr as ocr_mod
    from voice_agent.rag.ingest import ingest

    # Force the REAL engine: a leaked fake _ENGINE from another test module
    # (tests/rag/test_ocr_stage_b.py's autouse fixture never restores it)
    # would make engine_available() lie. Save, reset, restore.
    saved_engine = ocr_mod._ENGINE
    ocr_mod._ENGINE = None
    try:
        if not ocr_mod.engine_available():
            pytest.skip("no OCR engine available (offline models missing)")
        caption = "Figure 9: The caption lives far below the figure image."
        src = tmp_path / "src"
        src.mkdir()
        _build_figpage_with_caption(src / "figpage.pdf", caption)
        db = tmp_path / "corpus.db"
        ingest(src, db, workers=0, ocr_run=True, ocr_deadline_min=2)
        conn = sqlite3.connect(str(db))
        try:
            texts = [r[0] for r in conn.execute("SELECT text FROM chunk_data WHERE fmt = 'ocr'")]
            assert any("Figure 9" in t for t in texts), texts
            # and exactly one image row: the page-level ref, not per-image crops
            rows = conn.execute("SELECT kind, locator FROM images").fetchall()
            assert rows == [("pdf_page", "page 1")]
        finally:
            conn.close()
    finally:
        ocr_mod._ENGINE = saved_engine
