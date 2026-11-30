"""Image listing at ingest: list every image and scanned page, report N images not read."""

from __future__ import annotations

import hashlib
import io
import posixpath
import zipfile
from dataclasses import dataclass
from pathlib import Path

IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"})
MIN_SIDE_PX = 64

# Page-scan detection thresholds (ticket 282). A page needs OCR when its text
# layer is unusable: (1) almost no text plus a full-page image (the classic
# scan), (2) CMap garbage text (mostly non-printable control chars), (3) a
# sparse page next to real page content (full-page scanned image, dominant
# vector object, or hundreds of small vector objects = vector-outlined page),
# or (4) a vector-outline page (chart slides whose content lives in vector
# objects and whose text layer only carries the title).
SCAN_MIN_CHARS = 20  # text chars below this make a full-page image a scan flag
CMAP_GARBAGE_RATIO = 0.45  # min share of printable chars that must be alnum
CMAP_CONTROL_SHARE_MIN = 0.20  # min share of non-space chars that are
# non-printable for the garbage call (dot-leader TOC pages are all printable)
SPARSE_ALPHA_MAX = 60  # below this many alpha chars the layer is "sparse"
VECTOR_PAGE_CHARS_MAX = 300  # sparse-text budget for vector-dominant pages
VECTOR_COVERAGE_MIN = 0.50  # min page-area share covered by a single object
SPARSE_VECTOR_COUNT_MIN = 50  # small vector objects marking a vector-outline page

# Embedded-image hygiene (ticket 301 / O-1): the old code OCR'd every embedded
# image as a whole 72-dpi page render, so a page with 22 images was rendered
# and OCR'd 22 times. Crops come from a page render at IMAGE_RENDER_DPI;
# images too small to carry content are not listed at all.
IMAGE_RENDER_DPI = 200  # dpi of the page render that pdf_image crops come from
IMAGE_MIN_AREA_FRAC = 0.08  # skip images covering < 8% of the page area
IMAGE_MIN_RENDER_PX = 150  # skip when the rendered crop is < 150 px on its short side
IMAGE_LOGO_MIN_PAGES = 3  # identical bytes on >= 3 pages of one PDF = a logo

# Page-level OCR fallback (ticket 301b). A page whose native text layer is
# sparse and that carries at least one embedded image is a *figure page*:
# its content lives in the pixels, and per-image crops structurally miss the
# captions / inter-figure text that sit OUTSIDE the object bounds (corpus25
# evidence: 2305.13186v3 p.24 "Figure 11:" sits ~206 pt below the nearest
# image bounds, p.27 "Figure 14:" ~480 pt below; p.25/p.26 captions are wider
# than the image + side pad and get cut). Such a page gets ONE whole-page
# OCR (kind "pdf_page") instead of N crops — the exact content the pre-O-1
# whole-page renders carried, stored exactly once (no duplicates). Likewise,
# when the embedded objects cover most of the page, one whole-page render is
# a superset of the crops at equal cost (the gaps between subfigures are
# captured too). Logo-only pages never qualify (logo dedupe wins).
PAGE_LEVEL_SPARSE_CHARS = 1500  # "little native text" for a figure page
PAGE_LEVEL_COVER_FRAC = 0.50  # crops cover this share of the page area


# Identical bytes on >= IMAGE_LOGO_MIN_PAGES pages of the same PDF are running
# logos/watermarks.
_BoundsPt = tuple[float, float, float, float] | None
# (idx, px_w, px_h, nbytes, sha256, bounds_pt, area_frac)
_ImgRec = tuple[int, int, int, int, str, _BoundsPt, float]
# (page_num, needs_ocr, page_w, page_h, native_chars, image records)
_PageRec = tuple[int, bool, float, float, int, list[_ImgRec]]


@dataclass(frozen=True)
class ImageRef:
    rel_key: str
    locator: str
    kind: str  # pptx_media | pdf_image | pdf_scan_page | image_file
    w: int
    h: int
    nbytes: int
    sha256: str
    # pdf_image only: the object's bounds (x0, y0, x1, y1) in PDF points
    # (bottom-left origin) and the page-area share it covers; unknown = None/0.
    bounds: _BoundsPt = None
    area_frac: float = 0.0


def _get_image_dims(raw: bytes) -> tuple[int, int]:
    try:
        from PIL import Image  # type: ignore[import-untyped]

        with Image.open(io.BytesIO(raw)) as img:
            return img.size
    except ImportError:
        return (0, 0)


def list_pptx_images(raw: bytes, rel_key: str) -> list[ImageRef]:
    """List every media image in a .pptx archive."""
    zf = zipfile.ZipFile(io.BytesIO(raw))
    try:
        # Map slide N -> set of normalized media paths
        slide_images: dict[int, set[str]] = {}
        {n.lower(): n for n in zf.namelist()}
        for name in zf.namelist():
            if not name.endswith(".rels"):
                continue
            base = posixpath.basename(name)
            if not base.startswith("slide") or not base.endswith(".xml.rels"):
                continue
            try:
                slide_num = int(base[len("slide") : -len(".xml.rels")])
            except ValueError:
                continue
            slide_images.setdefault(slide_num, set())
            rels_text = zf.read(name).decode("utf-8", errors="replace")
            for line in rels_text.splitlines():
                if 'Target="' not in line:
                    continue
                idx = line.index('Target="') + len('Target="')
                end = line.index('"', idx)
                target = line[idx:end]
                norm = target.lstrip("/").lower()
                if norm.startswith(".."):
                    parts = target.split("/")
                    if len(parts) >= 3:
                        norm = "/".join(parts[-2:]).lower()
                slide_images[slide_num].add(norm)
        # Build rel_key -> (slide_num, first_appearance) for dedupe
        seen_hashes: set[str] = set()
        refs: list[ImageRef] = []
        for name in sorted(zf.namelist()):
            lower = name.lower()
            if lower.startswith("ppt/media/") and lower.endswith(tuple(IMAGE_EXTS)):
                raw_data = zf.read(name)
                h = hashlib.sha256(raw_data).hexdigest()
                if h in seen_hashes:
                    continue
                seen_hashes.add(h)
                w, h_dim = _get_image_dims(raw_data)
                if w < MIN_SIDE_PX and h_dim < MIN_SIDE_PX:
                    continue
                # Find first slide using this image
                norm_name = lower.lstrip("/").lower()
                first_slide = None
                for sn, paths in sorted(slide_images.items()):
                    if norm_name in paths:
                        first_slide = sn
                        break
                locator = f"slide {first_slide} / {name}" if first_slide is not None else name
                refs.append(
                    ImageRef(
                        rel_key=rel_key,
                        locator=locator,
                        kind="pptx_media",
                        w=w,
                        h=h_dim,
                        nbytes=len(raw_data),
                        sha256=h,
                    )
                )
    finally:
        zf.close()
    return refs


def _bounds_area_pt2(obj: object) -> float:
    """Area of the object's bounds in pt^2 (0.0 when unknown)."""
    try:
        bounds = obj.get_bounds()  # type: ignore[attr-defined]
        return float(max(0.0, (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])))
    except Exception:
        return 0.0


def _rendered_short_side_px(
    bounds: tuple[float, float, float, float] | None, page_w: float, page_h: float
) -> int:
    """Short side of the object's crop when the page is rendered at
    IMAGE_RENDER_DPI (the dpi ``ocr.extract_image_bytes`` renders pdf_image
    crops from). Unknown bounds -> 0 (caller must then fall back to its own
    size rule)."""
    if bounds is None:
        return 0
    x0, y0, x1, y1 = bounds
    scale = IMAGE_RENDER_DPI / 72.0
    short = min(max(0.0, x1 - x0), max(0.0, y1 - y0)) * scale
    if short <= 0:
        return 0
    return int(short)


def _text_stats(text: str) -> tuple[int, float, float]:
    """(alpha_chars, printable_alnum_ratio, nonprintable_share)."""
    non_space = [c for c in text if not c.isspace()]
    alpha_chars = sum(1 for c in non_space if c.isalpha())
    if not non_space:
        return alpha_chars, 1.0, 0.0
    nonprint_share = sum(1 for c in non_space if not c.isprintable()) / len(non_space)
    printable = [c for c in non_space if c.isprintable()]
    ratio = (sum(1 for c in printable if c.isalnum()) / len(printable)) if printable else 0.0
    return alpha_chars, ratio, nonprint_share


def _is_cmap_garbage(text: str) -> bool:
    """CMap-garbled layer: most printable chars are symbols/control noise
    (ratio below CMAP_GARBAGE_RATIO) AND a visible share of the non-space
    chars are non-printable control chars. Dot-leader TOC pages drop the
    alnum ratio but are fully printable, so they stay clean."""
    _alpha, ratio, nonprint_share = _text_stats(text)
    return ratio < CMAP_GARBAGE_RATIO and nonprint_share >= CMAP_CONTROL_SHARE_MIN


def list_pdf_images(
    path: Path,
    rel_key: str,
    *,
    text_chars_by_page: dict[int, int] | None = None,
    page_texts: dict[int, str] | None = None,
    file_sha256: str = "",
) -> list[ImageRef]:
    """List images and OCR-needed pages in a PDF using pypdfium2.

    ``page_texts`` (page number -> extracted page text) enables the CMap-garbage
    and sparse/vector-outline detection; when omitted, only the classic
    low-text full-page-image scan check runs (from ``text_chars_by_page``).
    """
    try:
        import pypdfium2 as pdfium  # type: ignore[import-untyped]
    except ImportError:
        return []
    refs: list[ImageRef] = []
    try:
        doc = pdfium.PdfDocument(path)
        try:
            num_pages = len(doc)
            # Pass 1: per-page stats + image records (no raw bytes kept), and a
            # whole-document map of image sha256 -> set of pages (logo detection).
            pages: list[_PageRec] = []
            hash_pages: dict[str, set[int]] = {}
            for page_idx in range(num_pages):
                page_num = page_idx + 1
                page_w, page_h = 612.0, 792.0
                page_imgs: list[_ImgRec] = []
                n_vector = 0
                max_image_frac = 0.0
                max_vector_frac = 0.0
                try:
                    page = doc[page_idx]
                    try:
                        page_w = page.get_width()
                        page_h = page.get_height()
                        page_area = page_w * page_h
                        objects = list(page.get_objects())
                        for idx, obj in enumerate(objects):
                            obj_name = type(obj).__name__
                            is_text = obj_name in ("PdfTextObj", "PdfTextObject")
                            is_image = obj_name == "PdfImage" or hasattr(obj, "get_px_size")
                            area_frac = _bounds_area_pt2(obj) / page_area if page_area else 0.0
                            if is_image:
                                if area_frac > max_image_frac:
                                    max_image_frac = area_frac
                                try:
                                    raw_data = bytes(obj.get_data())  # type: ignore[union-attr]
                                    pw, ph = obj.get_px_size()  # type: ignore[union-attr]
                                    try:
                                        b = obj.get_bounds()  # type: ignore[union-attr]
                                        bounds: tuple[float, float, float, float] | None = (
                                            float(b[0]),
                                            float(b[1]),
                                            float(b[2]),
                                            float(b[3]),
                                        )
                                    except Exception:
                                        bounds = None
                                    h = hashlib.sha256(raw_data).hexdigest()
                                    page_imgs.append(
                                        (idx, pw, ph, len(raw_data), h, bounds, area_frac)
                                    )
                                    hash_pages.setdefault(h, set()).add(page_num)
                                except Exception:
                                    pass
                            elif not is_text:
                                n_vector += 1
                                if area_frac > max_vector_frac:
                                    max_vector_frac = area_frac
                    finally:
                        page.close()
                except Exception:
                    pass
                text_known = page_texts is not None
                text = (page_texts or {}).get(page_num, "") if text_known else ""
                tchars = len(text) if text_known else (text_chars_by_page or {}).get(page_num, 0)
                full_page_image = max_image_frac >= 0.5
                needs_ocr = tchars < SCAN_MIN_CHARS and full_page_image
                if text_known and not needs_ocr:
                    needs_ocr = _is_cmap_garbage(text)
                    if not needs_ocr:
                        alpha_chars, _ratio, _np = _text_stats(text)
                        if alpha_chars < SPARSE_ALPHA_MAX:
                            needs_ocr = (
                                full_page_image
                                or max_vector_frac >= VECTOR_COVERAGE_MIN
                                or n_vector >= SPARSE_VECTOR_COUNT_MIN
                            )
                        elif tchars < VECTOR_PAGE_CHARS_MAX:
                            needs_ocr = max_vector_frac >= VECTOR_COVERAGE_MIN
                pages.append((page_num, needs_ocr, page_w, page_h, tchars, page_imgs))

            # Identical bytes on >= IMAGE_LOGO_MIN_PAGES pages of the same PDF
            # are running logos/watermarks: skip them everywhere (the old
            # per-image sha dedupe could not catch whole-page re-renders of
            # them, because each page's render was a different image).
            logos = {h for h, ps in hash_pages.items() if len(ps) >= IMAGE_LOGO_MIN_PAGES}

            # Pass 2: emit refs in page order.
            for page_num, needs_ocr, page_w, page_h, tchars, page_imgs in pages:
                if needs_ocr:
                    scan_h = hashlib.sha256(
                        f"scan:{rel_key}:{page_num}:{file_sha256}".encode()
                    ).hexdigest()
                    refs.append(
                        ImageRef(
                            rel_key=rel_key,
                            locator=f"page {page_num}",
                            kind="pdf_scan_page",
                            w=int(page_w),
                            h=int(page_h),
                            nbytes=0,
                            sha256=scan_h,
                        )
                    )
                    continue
                # Per-image crops (subject to the O-1 hygiene filters) and the
                # page-level fallback decision (ticket 301b): a figure page
                # (sparse native text + at least one non-logo image) or a page
                # whose images cover most of the area gets ONE whole-page OCR
                # (kind "pdf_page") instead of N crops, so the captions and
                # inter-figure text outside the object bounds are captured and
                # the page's text is stored exactly once.
                listed: list[ImageRef] = []
                seen: set[str] = set()
                has_figure = False
                cover = 0.0
                for idx, pw, ph, nbytes, h, bounds, area_frac in page_imgs:
                    if pw < MIN_SIDE_PX and ph < MIN_SIDE_PX:
                        continue
                    if h in logos:
                        continue
                    if h not in seen:
                        seen.add(h)
                        has_figure = True
                        cover = min(1.0, cover + area_frac)
                    if area_frac < IMAGE_MIN_AREA_FRAC:
                        continue
                    # Rendered-size skip only when bounds are known (otherwise
                    # ocr.py would crop-fall back to the whole page).
                    if (
                        bounds is not None
                        and _rendered_short_side_px(bounds, page_w, page_h) < IMAGE_MIN_RENDER_PX
                    ):
                        continue
                    listed.append(
                        ImageRef(
                            rel_key=rel_key,
                            locator=f"page {page_num} / image {idx}",
                            kind="pdf_image",
                            w=pw,
                            h=ph,
                            nbytes=nbytes,
                            sha256=h,
                            bounds=bounds,
                            area_frac=area_frac,
                        )
                    )
                if (has_figure and tchars < PAGE_LEVEL_SPARSE_CHARS) or (
                    cover >= PAGE_LEVEL_COVER_FRAC
                ):
                    pl_h = hashlib.sha256(
                        f"pagelevel:{rel_key}:{page_num}:{file_sha256}".encode()
                    ).hexdigest()
                    refs.append(
                        ImageRef(
                            rel_key=rel_key,
                            locator=f"page {page_num}",
                            kind="pdf_page",
                            w=int(page_w),
                            h=int(page_h),
                            nbytes=0,
                            sha256=pl_h,
                        )
                    )
                else:
                    refs.extend(listed)
        finally:
            doc.close()
    except Exception:
        pass
    return refs


def image_file_ref(path: Path, rel_key: str) -> ImageRef | None:
    """Create one ImageRef for a standalone image file."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    w, h = _get_image_dims(raw)
    if w < MIN_SIDE_PX and h < MIN_SIDE_PX:
        return None
    return ImageRef(
        rel_key=rel_key,
        locator=path.name,
        kind="image_file",
        w=w,
        h=h,
        nbytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
    )
