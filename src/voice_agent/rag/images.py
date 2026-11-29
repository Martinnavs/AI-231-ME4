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


@dataclass(frozen=True)
class ImageRef:
    rel_key: str
    locator: str
    kind: str  # pptx_media | pdf_image | pdf_scan_page | image_file
    w: int
    h: int
    nbytes: int
    sha256: str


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
            for page_idx in range(num_pages):
                page_num = page_idx + 1
                page_w, page_h = 612.0, 792.0
                # (idx, raw_bytes, px_w, px_h, bounds_area_pt2)
                page_data: list[tuple[int, bytes, int, int, float]] = []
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
                                    page_data.append((idx, raw_data, pw, ph, _bounds_area_pt2(obj)))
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
                page_area = page_w * page_h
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
                else:
                    seen: set[str] = set()
                    for idx, raw_data, pw, ph, _area_pt2 in page_data:
                        if pw < MIN_SIDE_PX and ph < MIN_SIDE_PX:
                            continue
                        h = hashlib.sha256(raw_data).hexdigest()
                        if h in seen:
                            continue
                        seen.add(h)
                        refs.append(
                            ImageRef(
                                rel_key=rel_key,
                                locator=f"page {page_num} / image {idx}",
                                kind="pdf_image",
                                w=pw,
                                h=ph,
                                nbytes=len(raw_data),
                                sha256=h,
                            )
                        )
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
