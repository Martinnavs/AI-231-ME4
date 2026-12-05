"""OCR engine wrapper: RapidOCR + Tesseract fallback, pre-checks, dedupe, chunking."""

from __future__ import annotations

import contextlib
import io
import logging
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from voice_agent.rag import vision_ocr
from voice_agent.rag.images import IMAGE_RENDER_DPI, ImageRef
from voice_agent.rag.ocr_client import OcrClient, OcrClientError

_log = logging.getLogger("voice_agent.rag.ocr")

# pypdfium2 and PIL ship no usable type stubs in this environment: the PDF
# document / page / image objects below are duck-typed (only the documented
# calls are used).
PdfDoc = Any
PilImage = Any

OCR_MODELS_DIR = Path(os.environ.get("VOICE_AGENT_OCR_MODELS", "assets/ocr"))
OCR_CHUNK_CHARS = 1200
OCR_CHUNK_SPLIT = 900
OCR_LINE_CONF_MIN = 0.60
OCR_LINE_ASCII_MIN = 0.50
OCR_TIMEOUT_S = 30
MIN_SIDE_PX = 64
MIN_AREA_PX2 = 8192
MIN_NBYTES = 2048
MAX_ASPECT = 12
NARROW_MIN = 40
SOLID_WINDOW = 32
SOLID_STDDEV = 5.0


@dataclass(frozen=True)
class OcrResult:
    """Text extracted from one image."""

    rel_key: str
    locator: str
    kind: str
    text: str
    confidence: float

    @property
    def chars(self) -> int:
        return len(re.sub(r"\s", "", self.text))


def _normalize_image(raw: bytes, *, max_long: int = 960) -> bytes:
    """Composite alpha, EXIF transpose, RGB, cap longest side."""
    from PIL import Image, ImageOps  # type: ignore[import-untyped]

    img = Image.open(io.BytesIO(raw)).convert("RGBA")
    img = ImageOps.exif_transpose(img) or img
    if img.mode != "RGB":
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img, mask=img.split()[3])
        img = bg
    else:
        img = img.convert("RGB")
    w, h = img.size
    longest = max(w, h)
    if longest > max_long:
        scale = max_long / longest
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    # compress_level=1 (ticket 312 / S-2): pages are rendered for OCR, not for
    # display; the default zlib level 6 wasted 150-500 ms/page of encode time
    # on the Pi (review H, ocr.py:167 finding) with no quality benefit.
    img.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def should_skip(ref: ImageRef, raw: bytes) -> bool:
    """Cheap pre-checks: skip tiny, solid, extreme aspect-ratio images."""
    w, h = ref.w, ref.h
    if min(w, h) < MIN_SIDE_PX:
        return True
    if w * h < MIN_AREA_PX2:
        return True
    if len(raw) < MIN_NBYTES:
        return True
    aspect = max(w, h) / max(min(w, h), 1)
    if aspect > MAX_ASPECT and min(w, h) < NARROW_MIN:
        return True
    # Near-solid check
    try:
        from PIL import Image  # type: ignore[import-untyped]

        img = Image.open(io.BytesIO(raw)).convert("L")
        img = img.resize((SOLID_WINDOW, SOLID_WINDOW))
        pixels = list(img.getdata())
        mean = sum(pixels) / len(pixels)
        variance = sum((p - mean) ** 2 for p in pixels) / len(pixels)
        if variance**0.5 < SOLID_STDDEV:
            return True
    except Exception:
        pass
    return False


def extract_image_bytes(ref: ImageRef, raw_root: Path) -> bytes:
    """Read image bytes from source (zip, PDF, or file).

    For ``pdf_image`` the bytes are a PNG crop of the embedded object itself
    (rendered from a cached IMAGE_RENDER_DPI page render via the object's
    bounds), NOT a whole-page render — the old code re-rendered and re-OCR'd
    the entire 72-dpi page once per embedded image (ticket 301 / O-1).
    ``pdf_page`` refs (ticket 301b page-level fallback: sparse figure pages
    and pages whose images cover most of the area) render the WHOLE page
    once at IMAGE_RENDER_DPI — the superset of the per-image crops, OCR'd
    exactly once per page.
    """
    if ref.kind == "pptx_media":
        parts = ref.locator.split(" / ", 1)
        zip_name = parts[1] if len(parts) == 2 else ref.locator
        zip_path = raw_root / ref.rel_key
        import zipfile  # noqa: PLC0415

        zf = zipfile.ZipFile(zip_path)
        try:
            return zf.read(zip_name)
        finally:
            zf.close()

    if ref.kind in ("pdf_image", "pdf_scan_page", "pdf_page"):
        pdf_path = raw_root / ref.rel_key
        doc = _pdf_doc_get(pdf_path)
        try:
            page_num = 0
            m = re.search(r"page\s+(\d+)", ref.locator)
            if m:
                page_num = max(0, min(int(m.group(1)) - 1, len(doc) - 1))
            pil_img: PilImage | None = None
            file_key = str(pdf_path)
            if ref.kind == "pdf_image":
                pil_img = _render_image_crop(doc, page_num, ref, file_key)
            if pil_img is None:
                if ref.kind == "pdf_page":
                    # Page-level fallback (ticket 301b): the whole page once,
                    # at the crop render dpi — every caption and the
                    # inter-figure text the per-image crops would miss.
                    pil_img = _render_page(
                        doc,
                        page_num,
                        f"{file_key}::{IMAGE_RENDER_DPI:g}dpi",
                        dpi=float(IMAGE_RENDER_DPI),
                        max_side=_PDF_IMAGE_RENDER_MAX_SIDE,
                    )
                elif ref.kind == "pdf_image":
                    # No usable object/bounds: the old whole-page fallback so
                    # the image is still readable (never silently dropped).
                    pil_img = _render_page(
                        doc, page_num, f"{file_key}::72dpi", dpi=72.0, max_side=960
                    )
                else:
                    pil_img = _render_page(
                        doc, page_num, f"{file_key}::150dpi", dpi=150.0, max_side=1280
                    )
            if pil_img is None:
                raise OSError(f"cannot render page {page_num + 1} of {ref.rel_key}")
            if pil_img.mode != "RGB":
                pil_img = pil_img.convert("RGB")
            png = io.BytesIO()
            pil_img.save(png, format="PNG", compress_level=1)  # ticket 312 / S-2
            return png.getvalue()
        finally:
            _pdf_doc_release(str(pdf_path))

    if ref.kind == "image_file":
        return (raw_root / ref.rel_key).read_bytes()

    raise OSError(f"cannot extract image for {ref.kind}: {ref.rel_key}")


# Caches for the PDF render path: one PdfDocument per file (LRU) plus a small
# per-(file, page) render LRU so the several embedded images of a page share
# one render. The OCR phase processes images sequentially on one thread; the
# lock keeps the module safe under concurrent callers (tests).
_PDF_DOCS: dict[str, PdfDoc] = {}
_PDF_RENDER_CACHE: dict[tuple[str, int], PilImage] = {}
_PDF_CACHE_LOCK = threading.Lock()
_PDF_DOC_MAX = 4
_PDF_RENDER_MAX = 3
_PDF_IMAGE_RENDER_MAX_SIDE = 2400  # cap for the 200-dpi crop render (huge pages)
# Crop padding, as a fraction of the PAGE size (not the image size): captions
# sit a page-relative distance from the figure (measured on corpus25: 3-34 pt
# away on 842-pt pages). An image-relative 2% pad missed them, so the crops
# lost the "Figure N:" line that a whole-page render used to carry.
_PDF_CROP_PAD_X_FRAC = 0.02  # left/right, x page width
_PDF_CROP_PAD_TOP_FRAC = 0.02  # above the image, x page height
_PDF_CROP_PAD_BOTTOM_FRAC = 0.04  # below the image (caption zone), x page height


def _pdf_doc_get(pdf_path: Path) -> PdfDoc:
    """Open (or reuse) the PdfDocument for a file, LRU-bounded."""
    key = str(pdf_path)
    with _PDF_CACHE_LOCK:
        doc = _PDF_DOCS.get(key)
        if doc is not None:
            # refresh LRU position
            _PDF_DOCS.pop(key)
            _PDF_DOCS[key] = doc
            return doc
        import pypdfium2 as pdfium  # type: ignore[import-untyped]

        doc = pdfium.PdfDocument(str(pdf_path))
        _PDF_DOCS[key] = doc
        while len(_PDF_DOCS) > _PDF_DOC_MAX:
            oldest_key, oldest_doc = next(iter(_PDF_DOCS.items()))
            _PDF_DOCS.pop(oldest_key, None)
            for k in [k for k in _PDF_RENDER_CACHE if k[0] == oldest_key]:
                _PDF_RENDER_CACHE.pop(k, None)
            with contextlib.suppress(Exception):
                oldest_doc.close()
        return doc


def _pdf_doc_release(path_key: str) -> None:
    """Refresh the file's LRU position after one image was processed."""
    with _PDF_CACHE_LOCK:
        doc = _PDF_DOCS.get(path_key)
        if doc is not None:
            _PDF_DOCS.pop(path_key)
            _PDF_DOCS[path_key] = doc


def _render_page(
    doc: PdfDoc, page_num: int, path_key: str, *, dpi: float, max_side: int
) -> PilImage | None:
    """Render one page at ``dpi`` (long side capped at ``max_side`` px),
    cached per (file, page). Returns a PIL image or None on failure."""
    cache_key = (path_key, page_num)
    with _PDF_CACHE_LOCK:
        hit = _PDF_RENDER_CACHE.get(cache_key)
    if hit is not None:
        return hit
    page = doc[page_num]
    try:
        pw = page.get_width()
        ph = page.get_height()
        scale = dpi / 72.0
        longest = max(pw, ph)
        if longest * scale > max_side:
            scale = max_side / longest
        bitmap = page.render(scale=scale)
        pil_img = bitmap.to_pil()
    except Exception:
        return None
    finally:
        page.close()
    with _PDF_CACHE_LOCK:
        _PDF_RENDER_CACHE[cache_key] = pil_img
        while len(_PDF_RENDER_CACHE) > _PDF_RENDER_MAX:
            _PDF_RENDER_CACHE.pop(next(iter(_PDF_RENDER_CACHE)), None)
    return pil_img


def _render_image_crop(doc: PdfDoc, page_num: int, ref: ImageRef, file_key: str) -> PilImage | None:
    """Crop the embedded image object (locator ``page N / image M``) out of a
    cached IMAGE_RENDER_DPI page render. Returns None when the object cannot
    be located (caller falls back to the whole-page render). ``file_key`` is
    the full path of the PDF — the render cache must key on the path, not the
    rel_key, or two files with the same name collide."""
    m = re.search(r"image\s+(\d+)", ref.locator)
    idx = int(m.group(1)) if m else -1
    page = doc[page_num]
    try:
        page_w = page.get_width()
        page_h = page.get_height()
        page_img = _render_page(
            doc,
            page_num,
            f"{file_key}::{IMAGE_RENDER_DPI:g}dpi",
            dpi=float(IMAGE_RENDER_DPI),
            max_side=_PDF_IMAGE_RENDER_MAX_SIDE,
        )
        if page_img is None:
            return None
        render_scale = page_img.width / page_w  # type: ignore[union-attr]
        img_w, img_h = page_img.size  # type: ignore[union-attr]
        if idx < 0:
            return None
        try:
            objects = list(page.get_objects())
        except Exception:
            return None
        if idx >= len(objects):
            return None
        obj = objects[idx]
        if not (type(obj).__name__ == "PdfImage" or hasattr(obj, "get_px_size")):
            return None
        try:
            x0, y0, x1, y1 = (float(v) for v in obj.get_bounds())  # type: ignore[union-attr]
        except Exception:
            return None
        w_pt = x1 - x0
        h_pt = y1 - y0
        if w_pt <= 0 or h_pt <= 0:
            return None
        pad_x = _PDF_CROP_PAD_X_FRAC * float(page_w)
        pad_top = _PDF_CROP_PAD_TOP_FRAC * float(page_h)
        pad_bottom = _PDF_CROP_PAD_BOTTOM_FRAC * float(page_h)
        x0 = max(0.0, x0 - pad_x)
        y0 = max(0.0, y0 - pad_bottom)
        x1 = min(float(page_w), x1 + pad_x)
        y1 = min(float(page_h), y1 + pad_top)
        # PDF origin is bottom-left; PIL origin is top-left.
        left = max(0, min(int(x0 * render_scale), img_w))
        top = max(0, min(int((page_h - y1) * render_scale), img_h))
        right = max(0, min(int(x1 * render_scale), img_w))
        bottom = max(0, min(int((page_h - y0) * render_scale), img_h))
        if right - left < 8 or bottom - top < 8:
            return None
        return page_img.crop((left, top, right, bottom))  # type: ignore[union-attr]
    finally:
        page.close()


def _run_cached_engine(image_bytes: bytes) -> tuple[str, list[float]] | None:
    """Run the *cached* engine without building one.

    Returns (text, per-line confidences) or None: None means "no engine
    cached / engine failed", ("", []) means "engine ran, no lines".
    """
    if _ENGINE is None:
        return None
    try:
        result = _ENGINE(image_bytes)  # type: ignore[operator]
    except Exception:
        return None
    if result is None:
        return "", []
    try:
        lines, _confidences = _extract_lines_and_confs(result)
    except Exception:
        return None
    if not lines:
        return "", []
    return "\n".join(line[0] for line in lines), [line[1] for line in lines]


def run_rapidocr(image_bytes: bytes) -> tuple[str, float] | None:
    """Run RapidOCR on image bytes using the cached engine only.

    Returns (text, mean_confidence), or None when no engine is cached (the
    engine is built by :func:`engine_available` / :func:`run_rapidocr_lines`).
    """
    lines = _run_cached_engine(image_bytes)
    if lines is None:
        return None
    text, line_confs = lines
    conf = sum(line_confs) / len(line_confs) if line_confs else 0.0
    return text, conf


def run_rapidocr_lines(image_bytes: bytes) -> tuple[str, list[float]] | None:
    """Run RapidOCR on image bytes (building the engine if needed).

    Returns (text, per-line confidences) — one confidence for every line of
    ``text``, in order — or None when the engine could not run.
    """
    if not _build_rapidocr_engine():
        return None
    return _run_cached_engine(image_bytes)


def _extract_lines_and_confs(result: object) -> tuple[list[tuple[str, float]], list[float]]:
    """Extract sorted text lines and confidences from a RapidOCR result.

    Supports both the rapidocr>=3 ``RapidOCROutput`` object (``.boxes`` /
    ``.txts`` / ``.scores``) and the legacy v1/v2 ``(boxes, recs)`` tuple.
    """
    lines: list[tuple[str, float, float, float]] = []
    confidences: list[float] = []
    boxes = None
    if isinstance(result, (list, tuple)):
        if len(result) >= 2:
            boxes = result[0] if result[0] is not None else []
            recs = result[1] if len(result) > 1 and result[1] is not None else []
            for i, box in enumerate(boxes):
                if not isinstance(box, (list, tuple)) or len(box) < 4:
                    continue
                xs = [b[0] for b in box]
                ys = [b[1] for b in box]
                cx, cy = sum(xs) / 4, sum(ys) / 4
                text = ""
                conf = -1.0
                if i < len(recs):
                    r = recs[i]
                    if isinstance(r, (list, tuple)) and len(r) >= 1:
                        text = str(r[0])
                    if isinstance(r, (list, tuple)) and len(r) >= 2:
                        try:
                            conf = float(r[1])
                        except (ValueError, TypeError):
                            conf = -1.0
                lines.append((text, conf, cx, cy))
                if conf >= 0:
                    confidences.append(conf)
    elif hasattr(result, "txts") and hasattr(result, "boxes"):
        # rapidocr>=3: RapidOCROutput dataclass. ``boxes`` is a numpy array
        # — never use ``or`` on it (ambiguous truth value).
        boxes_raw = getattr(result, "boxes", None)
        boxes = [] if boxes_raw is None else list(boxes_raw)
        txts = list(getattr(result, "txts", None) or [])  # type: ignore[attr-defined]
        scores = list(getattr(result, "scores", None) or [])  # type: ignore[attr-defined]
        for i, box in enumerate(boxes):
            try:
                xs = [b[0] for b in box]
                ys = [b[1] for b in box]
                cx, cy = sum(xs) / 4, sum(ys) / 4
            except (TypeError, IndexError):
                continue
            text = str(txts[i]) if i < len(txts) else ""
            conf = float(scores[i]) if i < len(scores) else 1.0
            lines.append((text, conf, cx, cy))
            confidences.append(conf)
    if boxes is None:
        return [], []
    lines.sort(key=lambda item: (round(item[3] / 20) * 20, item[2]))
    return [(item[0], item[1]) for item in lines], confidences


_ENGINE: object | None = None


def _engine_params() -> dict[str, object]:
    """The RapidOCR engine params (exposed for tests; see ticket 301)."""
    # Keys validated against rapidocr 3.x's config.yaml; engine_type stays
    # at the default (onnxruntime) — in rapidocr 3 the value must be the
    # EngineType enum, and older v1/v2 string keys no longer parse.
    # 4 onnxruntime threads: ~2x faster per page than single-threaded on
    # a multicore box, still far below the core count.
    # Det.limit_type "max" (ticket 301): cap the MAX side at limit_side_len.
    # The rapidocr default is "min", which UP-samples portrait pages until
    # the short side reaches limit_side_len — wasted interpolation that
    # blurs the det input.
    params: dict[str, object] = {
        "Global.use_cls": False,
        "Det.limit_side_len": 960,
        "Det.limit_type": "max",
        "EngineConfig.onnxruntime.intra_op_num_threads": 4,
        "EngineConfig.onnxruntime.inter_op_num_threads": 4,
        "EngineConfig.onnxruntime.enable_cpu_mem_arena": False,
    }
    det = OCR_MODELS_DIR / "ch_PP-OCRv4_det_infer.onnx"
    rec = OCR_MODELS_DIR / "en_PP-OCRv4_mobile_rec.onnx"
    keys = OCR_MODELS_DIR / "en_dict.txt"
    if det.exists():
        params["Det.model_path"] = str(det)
    if rec.exists():
        params["Rec.model_path"] = str(rec)
    if keys.exists():
        params["Rec.rec_keys_path"] = str(keys)
    return params


def _build_rapidocr_engine() -> bool:
    """Lazily build the RapidOCR engine. Returns True on success."""
    global _ENGINE  # noqa: PLW0603
    if _ENGINE is not None:
        return True
    try:
        from rapidocr import RapidOCR  # type: ignore[import-not-found]

        _ENGINE = RapidOCR(params=_engine_params())
        return True
    except Exception:
        return False


def _local_engine_available() -> bool:
    """True when RapidOCR (with models) or the tesseract binary can serve."""
    return _build_rapidocr_engine() or shutil.which("tesseract") is not None


def engine_available() -> bool:
    """True when an OCR engine can serve, per the active ``OCR_BACKEND``.

    ``local`` (default): RapidOCR (with models) or the tesseract binary —
    unchanged behaviour. ``remote``: the OCR service answers an authenticated
    ``GET /v1/health`` (no silent fallback in strict mode). ``auto``: the
    remote service OR a local engine. ``vision`` (ticket 336): the OpenRouter
    key file exists and ``$VISION_OCR_MAX_USD`` is a valid USD amount — a
    fully offline check (no model call, no network, no local engine build).
    """
    backend = _ocr_backend()
    if backend == "vision":
        return vision_ocr.engine_available()
    local_ok = _local_engine_available()
    if backend == "local":
        return local_ok
    remote_ok = get_ocr_client().health() is not None
    if backend == "remote":
        return remote_ok
    return local_ok or remote_ok


def backend_with_fallback_available() -> bool:
    """True when the OCR phase can make progress (ticket 432).

    For the ``vision`` backend this is true when vision is configured OR a
    local engine can stand in — so the phase's "no ocr engine" skip in
    :func:`voice_agent.rag.ingest._run_ocr_phase` does not drop image pages a
    local engine could still read. Every other backend keeps
    :func:`engine_available`'s answer unchanged.
    """
    if _ocr_backend() == "vision":
        return vision_ocr.engine_available() or _local_engine_available()
    return engine_available()


# ------------------------------------------------------------------- backend
# Ticket 312 / S-2: OCR_BACKEND=local|remote|auto (default local — unchanged
# behaviour, no network). remote: the OCR service only, errors surface.
# auto: the service while its circuit breaker is closed, else the local path,
# decided per page in :func:`run_ocr`. S-4 does the ingest pipelining.
# Ticket 336: vision — a hosted vision model (OpenRouter) transcribes the
# SAME image bytes the ingest already produced; cost-capped, see vision_ocr.

OCR_BACKEND_ENV = "OCR_BACKEND"
_BACKENDS = ("local", "remote", "auto", "vision")
REMOTE_DEFAULT_ENGINE = "tesseract"  # pass 1 of the two-stage schedule (contract)

_OCR_CLIENT: OcrClient | None = None
_OCR_CLIENT_LOCK = threading.Lock()
_PROVENANCE = threading.local()


def _ocr_backend() -> str:
    """The active OCR backend from ``$OCR_BACKEND``; unknown values fall back
    to ``local`` (the safe default) with a warning."""
    raw = os.environ.get(OCR_BACKEND_ENV, "").strip().lower()
    if not raw:
        return "local"
    if raw not in _BACKENDS:
        _log.warning("OCR_BACKEND=%r is not one of %s; using local", raw, list(_BACKENDS))
        return "local"
    return raw


def get_ocr_client() -> OcrClient:
    """The process-wide OCR client (lazy; base URL / token / cache from env)."""
    global _OCR_CLIENT  # noqa: PLW0603
    if _OCR_CLIENT is None:
        with _OCR_CLIENT_LOCK:
            if _OCR_CLIENT is None:
                _OCR_CLIENT = OcrClient()
    return _OCR_CLIENT


def _record_provenance(
    backend: str,
    engine: str,
    engine_version: str,
    image_sha256: str = "",
    *,
    fallback_from: str | None = None,
    fallback_reason: str | None = None,
) -> None:
    """Remember who produced the current page's OCR (thread-local; picked up
    by :func:`ocr_image` into ``OcrSession.ocr_meta`` — S-4 persists it).

    Ticket 432: ``fallback_from`` / ``fallback_reason`` are added ONLY when
    the page was served by a fallback engine (the vision backend declined and
    the local engine stood in). The keys are additive: existing readers see
    the same four keys they always did and ignore the extras.
    """
    meta: dict[str, str] = {
        "backend": backend,
        "engine": engine,
        "engine_version": engine_version,
        "image_sha256": image_sha256,
    }
    if fallback_from is not None:
        meta["fallback_from"] = fallback_from
    if fallback_reason is not None:
        meta["fallback_reason"] = fallback_reason
    _PROVENANCE.meta = meta


def _take_provenance() -> dict[str, str] | None:
    meta = getattr(_PROVENANCE, "meta", None)
    if meta is not None:
        _PROVENANCE.meta = None
    return meta


# -------------------------------------------------------- vision fallback
# Ticket 432: when OCR_BACKEND=vision declines a page (spend cap, failed call,
# missing key) or returns nothing usable, the local engine reads it instead of
# the page being skipped. These per-run counters (thread-safe: the OCR phase
# can drive pages from a worker thread) let the ingest log how often it fired.
_VISION_FALLBACK_LOCK = threading.Lock()
_VISION_FALLBACK_REASONS = ("cap", "call", "nokey")
_VISION_FALLBACK_COUNTS: dict[str, int] = dict.fromkeys(_VISION_FALLBACK_REASONS, 0)


def reset_vision_fallback_counts() -> None:
    """Zero the per-run vision-fallback counters (called at the OCR-phase start)."""
    with _VISION_FALLBACK_LOCK:
        for reason in _VISION_FALLBACK_REASONS:
            _VISION_FALLBACK_COUNTS[reason] = 0


def _record_vision_fallback(reason: str) -> None:
    with _VISION_FALLBACK_LOCK:
        _VISION_FALLBACK_COUNTS[reason] = _VISION_FALLBACK_COUNTS.get(reason, 0) + 1


def vision_fallback_counts() -> dict[str, int]:
    """A snapshot {reason: count} of the vision->local fallbacks this run."""
    with _VISION_FALLBACK_LOCK:
        return dict(_VISION_FALLBACK_COUNTS)


def vision_fallback_count() -> int:
    """Total pages served by the local engine after the vision backend declined."""
    with _VISION_FALLBACK_LOCK:
        return sum(_VISION_FALLBACK_COUNTS.values())


def vision_fallback_line() -> str | None:
    """The end-of-phase log line, or None when no fallback happened this run."""
    counts = vision_fallback_counts()
    total = sum(counts.values())
    if total <= 0:
        return None
    return (
        f"ocr: vision fallback to local on {total} page(s)"
        f" (cap={counts.get('cap', 0)}, call={counts.get('call', 0)},"
        f" nokey={counts.get('nokey', 0)})"
    )


# ------------------------------------------------------------- Tesseract TSV
# Ticket 312 / S-2: the local runner now uses TSV output so its per-line
# confidences sit on the SAME scale as the remote tesseract (the old hardcoded
# ``conf = 0.9`` broke the < 0.90 escalation rule). TSV columns:
#   level page_num block_num par_num line_num word_num left top width height conf text

TESS_DPI_HINT = 200  # renders are IMAGE_RENDER_DPI (200) dpi; the remote default


def _parse_tesseract_tsv(
    tsv: str,
) -> tuple[str, list[float], list[tuple[int, int, int, int]]] | None:
    """Parse tesseract TSV stdout into (text, per-line confidences, per-line boxes).

    Words are level-5 rows with a numeric conf >= 0 and non-empty text, grouped
    by (block, par, line) in tesseract's own order. A line's confidence is the
    mean of its word confidences / 100 (the remote service uses the identical
    formula, contract 'Engine-specific text/confidence contract'); a line's box
    is the union of its word boxes. Returns None when the output is not TSV at
    all (wrong command or tesseract crashed); ("", [], []) for a real TSV with
    no words (a blank page).
    """
    lines = tsv.splitlines()
    if not lines or not lines[0].startswith("level\t"):
        return None
    groups: dict[tuple[int, int, int], list[tuple[int, int, int, int, float, str]]] = {}
    for row in lines[1:]:
        cols = row.split("\t")
        if len(cols) < 12:
            continue
        try:
            level = int(cols[0])
            block = int(cols[2])
            par = int(cols[3])
            line = int(cols[4])
            left = int(cols[6])
            top = int(cols[7])
            width = int(cols[8])
            height = int(cols[9])
            conf = float(cols[10])
        except ValueError:
            continue
        text = cols[11].strip()
        if level != 5 or conf < 0 or not text:
            continue
        groups.setdefault((block, par, line), []).append(
            (left, top, left + width, top + height, conf, text)
        )
    if not groups:
        return "", [], []
    out_lines: list[str] = []
    out_confs: list[float] = []
    out_boxes: list[tuple[int, int, int, int]] = []
    for words in groups.values():
        out_lines.append(" ".join(word[5] for word in words))
        out_confs.append(sum(word[4] for word in words) / len(words) / 100.0)
        out_boxes.append(
            (
                min(word[0] for word in words),
                min(word[1] for word in words),
                max(word[2] for word in words),
                max(word[3] for word in words),
            )
        )
    return "\n".join(out_lines), out_confs, out_boxes


_TESS_VERSION: str | None = None


def _tesseract_version() -> str:
    """The local tesseract version (best effort, fetched once; '' if unknown)."""
    global _TESS_VERSION  # noqa: PLW0603
    if _TESS_VERSION is None:
        version = ""
        try:
            proc = subprocess.run(["tesseract", "--version"], capture_output=True, timeout=10)
            m = re.search(
                r"tesseract\s+(\d+\.\d+\.\d+)", proc.stderr.decode("utf-8", errors="replace")
            )
            if m:
                version = m.group(1)
        except (OSError, subprocess.SubprocessError):
            pass
        _TESS_VERSION = version
    return _TESS_VERSION or ""


_RAPIDOCR_VERSION: str | None = None


def _rapidocr_version() -> str:
    """The installed rapidocr package version (best effort, fetched once)."""
    global _RAPIDOCR_VERSION  # noqa: PLW0603
    if _RAPIDOCR_VERSION is None:
        version = ""
        try:
            from importlib import metadata as _md  # noqa: PLC0415

            version = _md.version("rapidocr")
        except Exception:
            pass
        _RAPIDOCR_VERSION = version
    return _RAPIDOCR_VERSION or ""


def run_tesseract_lines(
    image_bytes: bytes,
) -> tuple[str, list[float], list[tuple[int, int, int, int]]] | None:
    """Run the Tesseract CLI in TSV mode.

    Returns (text, per-line confidences, per-line boxes) with REAL per-line
    confidences (mean word conf / 100), or None when tesseract is unavailable
    or failed. Runs with ``OMP_THREAD_LIMIT=1`` (one tesseract process must not
    spawn OpenMP threads that thrash the Pi, contract Concurrency section).
    """
    if not shutil.which("tesseract"):
        return None
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    try:
        proc = subprocess.run(
            [
                "tesseract",
                "stdin",
                "stdout",
                "-l",
                "eng",
                "--oem",
                "1",
                "--psm",
                "3",
                "--dpi",
                str(TESS_DPI_HINT),
                "tsv",
            ],
            input=image_bytes,
            capture_output=True,
            timeout=OCR_TIMEOUT_S,
            env=env,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    return _parse_tesseract_tsv(proc.stdout.decode("utf-8", errors="replace"))


def run_tesseract(image_bytes: bytes) -> tuple[str, float] | None:
    """Run Tesseract CLI on PNG bytes. Returns (text, confidence) or None.

    The confidence is the mean of the REAL per-line TSV confidences (the old
    fake ``0.9`` is gone — ticket 312 / S-2).
    """
    result = run_tesseract_lines(image_bytes)
    if result is None:
        return None
    text, line_confs, _boxes = result
    conf = sum(line_confs) / len(line_confs) if line_confs else 0.0
    return text, conf


def _run_ocr_local(
    image_bytes: bytes, *, kind: str = "", fallback_reason: str | None = None
) -> tuple[str, float, list[float]]:
    """The original local path: RapidOCR primary, Tesseract (TSV) fallback.

    Ticket 432: ``fallback_reason`` (cap/call/nokey) marks the provenance as a
    vision->local fallback; it is passed straight to :func:`_record_provenance`
    so ``ocr_meta`` carries ``fallback_from="vision"`` for the page.
    """
    fb: dict[str, str] = (
        {"fallback_from": "vision", "fallback_reason": fallback_reason} if fallback_reason else {}
    )
    lines_result = run_rapidocr_lines(image_bytes)
    if lines_result is not None:
        text, line_confs = lines_result
        if text.strip():
            conf = sum(line_confs) / len(line_confs) if line_confs else 0.0
            _record_provenance("local", "rapidocr", _rapidocr_version(), **fb)
            return text, conf, line_confs
    tess = run_tesseract_lines(image_bytes)
    if tess is not None:
        text, line_confs, _boxes = tess
        conf = sum(line_confs) / len(line_confs) if line_confs else 0.0
        _record_provenance("local", "tesseract", _tesseract_version(), **fb)
        return text, conf, line_confs
    # Neither engine produced output: still record provenance so a stale
    # thread-local entry from an earlier image can never be attributed here.
    _record_provenance("local", "", "", **fb)
    return "", 0.0, []


def _run_ocr_vision(image_bytes: bytes) -> tuple[str, float, list[float], bool]:
    """Ticket 336 backend: a hosted vision model (OpenRouter) transcribes the
    SAME image bytes the ingest already produced (an embedded-object crop or
    the 200-dpi page render). The model's plain text is the OCR text with a
    fixed 0.9 confidence; the provenance engine_version is ``vision:<model>``.
    A ``NO_TEXT`` reply yields no text. ``VisionCapError`` (spend cap) and
    ``VisionCallError`` (missing key/cap, call failed after the one retry)
    propagate so :func:`ocr_image` can skip the item without failing the
    ingest.

    Returns ``(text, confidence, per_line_confidences, no_text)``: the fourth
    element is True ONLY when the model replied exactly ``NO_TEXT`` (a genuine
    "no text here" answer, ticket 432 AC 2) — an empty non-NO_TEXT reply is
    distinguished from it so the caller can fall back on the latter.
    """
    model = vision_ocr.vision_model()
    result = vision_ocr.describe_image(image_bytes)
    raw = result.text.strip()
    no_text = raw.upper() == vision_ocr.NO_TEXT
    text = "" if no_text else raw
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    _record_provenance("vision", model, f"vision:{model}")
    if not lines:
        return "", 0.0, [], no_text
    return (
        "\n".join(lines),
        vision_ocr.VISION_CONFIDENCE,
        [vision_ocr.VISION_CONFIDENCE] * len(lines),
        no_text,
    )


def _vision_local_fallback(
    image_bytes: bytes,
    *,
    kind: str,
    reason: str,
    exc: Exception | None = None,
) -> tuple[str, float, list[float]]:
    """Ticket 432: serve one page with the local engine after vision declined.

    Falls back only when a local engine is installed AND it yields usable
    text; if the local engine is absent or produced nothing, the original
    ``exc`` is re-raised (or an empty result returned when there was no
    exception) so :func:`ocr_image` keeps today's ``skipped vision ...``
    behaviour — a fallback that reads nothing has gained nothing.
    """
    if _local_engine_available():
        text, conf, line_confs = _run_ocr_local(image_bytes, kind=kind, fallback_reason=reason)
        if text.strip():
            _record_vision_fallback(reason)
            _log.info("ocr: vision declined (%s); served the page locally", reason)
            return text, conf, line_confs
    if exc is not None:
        raise exc
    return "", 0.0, []


def _run_ocr_vision_or_fallback(
    image_bytes: bytes, *, kind: str = ""
) -> tuple[str, float, list[float]]:
    """Ticket 432: the vision backend, falling back to the local engine.

    A ``VisionCapError`` / ``VisionCallError`` / missing key (``VisionCallError``
    with no key file) or an unusable empty reply makes the page fall back to
    the local engine (reason ``cap`` / ``call`` / ``nokey``). A genuine
    ``NO_TEXT`` reply is a valid answer and does NOT fall back (AC 2).
    """
    try:
        text, conf, line_confs, no_text = _run_ocr_vision(image_bytes)
    except vision_ocr.VisionCapError as exc:
        return _vision_local_fallback(image_bytes, kind=kind, reason="cap", exc=exc)
    except vision_ocr.VisionCallError as exc:
        reason = "nokey" if vision_ocr.load_api_key() is None else "call"
        return _vision_local_fallback(image_bytes, kind=kind, reason=reason, exc=exc)
    if text.strip() or no_text:
        return text, conf, line_confs
    # A successful call that produced nothing usable (empty, not NO_TEXT).
    return _vision_local_fallback(image_bytes, kind=kind, reason="call")


def run_ocr(
    image_bytes: bytes, *, kind: str = "", remote_engine: str | None = None
) -> tuple[str, float, list[float]]:
    """Run OCR through the active backend. Returns (text, confidence, per_line_confidences).

    ``local`` (default): RapidOCR primary, Tesseract TSV fallback — unchanged
    behaviour. ``remote``: the OCR service only (via :func:`get_ocr_client`);
    its errors surface. ``auto``: the service while its circuit breaker is
    closed, else the local path — decided per page, per the contract.
    ``vision`` (ticket 336): a hosted vision model via OpenRouter
    (:func:`_run_ocr_vision`); cap refusals and call failures raise
    ``vision_ocr.VisionCapError``/``VisionCallError`` for the caller to turn
    into a skipped item. ``per_line_confidences`` has one entry per line of
    ``text`` (the engine's real confidences; a fixed 0.9 for vision). The
    provenance of the result (backend, engine, engine_version) is recorded
    thread-locally and picked up by :func:`ocr_image` into
    ``OcrSession.ocr_meta``.
    """
    backend = _ocr_backend()
    if backend == "vision":
        return _run_ocr_vision_or_fallback(image_bytes, kind=kind)
    if backend in ("remote", "auto"):
        try:
            resp = get_ocr_client().recognize(
                image_bytes, remote_engine or REMOTE_DEFAULT_ENGINE, None
            )
        except OcrClientError as exc:
            if backend == "remote":
                raise
            _log.debug("ocr remote unavailable (%s); falling back to local", exc)
        else:
            text = "\n".join(resp.lines)
            _record_provenance("remote", resp.engine, resp.engine_version, resp.image_sha256)
            return text, resp.mean_confidence, list(resp.confidences)
    return _run_ocr_local(image_bytes, kind=kind)


def filter_lines(
    text: str,
    raw_lines: list[str] | None = None,
    line_confs: list[float] | None = None,
) -> tuple[str, float]:
    """Drop low-confidence or non-ASCII lines. Returns (filtered_text, mean_conf).

    When ``raw_lines`` is None the text is split into lines. ``line_confs``
    carries the engine's real per-line confidences (aligned with the lines);
    lines below ``OCR_LINE_CONF_MIN`` are dropped and the returned confidence
    is the mean of the kept lines' real confidences (1.0 per line when the
    engine provides none).
    """
    if raw_lines is None:
        raw_lines = text.splitlines()

    kept: list[str] = []
    kept_conf: list[float] = []
    for i, line in enumerate(raw_lines):
        stripped = line.strip()
        if not stripped:
            continue
        ascii_ratio = sum(
            1 for c in stripped if c.isprintable() and (c.isalnum() or c in " .,;:!?()-+/=%$")
        ) / max(len(stripped), 1)
        if ascii_ratio < OCR_LINE_ASCII_MIN:
            continue
        conf = 1.0
        if line_confs is not None and i < len(line_confs):
            conf = line_confs[i]
            if conf < OCR_LINE_CONF_MIN:
                continue
        kept.append(stripped)
        kept_conf.append(conf)

    text = "\n".join(kept)
    conf = sum(kept_conf) / len(kept_conf) if kept_conf else 0.0
    return text, conf


def chunk_ocr_text(text: str) -> list[str]:
    """Split OCR text into chunks at ~900 chars if > 1200 chars total."""
    if len(text) <= OCR_CHUNK_CHARS:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = start + OCR_CHUNK_SPLIT
        if end >= len(text):
            chunks.append(text[start:])
            break
        # Find a line break near end
        br = text.rfind("\n", start + OCR_CHUNK_SPLIT - 100, end)
        if br < 0:
            br = text.find("\n", end - 50, end + 50)
        if br < 0:
            br = end
        chunks.append(text[start:br].strip())
        start = br + 1
    return chunks


@dataclass
class OcrSession:
    """State for a single OCR phase-2 run."""

    seen_hashes: dict[str, tuple[str, float]] = field(default_factory=dict)
    # (rel_key, page, text): exact-duplicate page text already turned into a
    # chunk (ticket 301). The whole-page re-render bug stored the same
    # (file, page, text) once per embedded image; with per-image crops the
    # remaining same-page twins are identical texts from different objects.
    seen_texts: set[tuple[str, int, str]] = field(default_factory=set)
    # ref.sha256 -> OCR provenance {"backend", "engine", "engine_version",
    # "image_sha256"} for images OCR'd this run (ticket 312 / S-2; S-4
    # persists it as the chunk/image ocr_meta per the contract).
    ocr_meta: dict[str, dict[str, str]] = field(default_factory=dict)
    read_count: int = 0
    skipped_count: int = 0
    unread_count: int = 0
    empty_count: int = 0
    duplicate_count: int = 0


def _locator_page(ref: ImageRef) -> int | None:
    """The 1-based page/slide number in the locator, or None."""
    m = re.search(r"(?:page|slide)\s+(\d+)", ref.locator)
    return int(m.group(1)) if m else None


def ocr_image(
    ref: ImageRef,
    raw: bytes,
    session: OcrSession,
    *,
    max_long: int = 960,
) -> tuple[str, float, str]:
    """Process one image through pre-check, OCR, and filtering.

    Returns (text, confidence, status_note).
    """
    h = ref.sha256
    if h in session.seen_hashes:
        cached = session.seen_hashes[h]
        session.duplicate_count += 1
        return cached[0], cached[1], "duplicate"

    if should_skip(ref, raw):
        return "", 0.0, "skipped pre-check"

    if ref.kind in ("pdf_image", "pdf_scan_page", "pdf_page"):
        # extract_image_bytes already returns a fresh RGB render PNG (crop,
        # page-level render or page): compositing/EXIF/resize/re-encode would
        # only downsample it again (ticket 301).
        normalized = raw
    else:
        try:
            normalized = _normalize_image(raw, max_long=max_long)
        except Exception:
            return "", 0.0, "skipped normalize"

    # run_ocr returns (text, conf, line_confs); external overrides (tests) may
    # still return the legacy (text, conf) pair — handle both.
    try:
        result = run_ocr(normalized, kind=ref.kind)
    except vision_ocr.VisionCapError as exc:
        # Ticket 336: the spend cap is reached — record the item as skipped
        # with a note; the ingest continues (the ledger total carries over).
        return "", 0.0, f"skipped vision spend cap: {exc}"
    except vision_ocr.VisionCallError as exc:
        # Ticket 336: the vision call failed after its one retry (or the
        # key/cap vanished mid-run) — skip the item, never fail the ingest.
        return "", 0.0, f"skipped vision call: {exc}"
    text, _mean_conf = result[0], result[1]
    line_confs: list[float] | None = result[2] if len(result) > 2 else None
    # Per-page OCR provenance (ticket 312 / S-2): which backend/engine produced
    # this page. A test monkeypatched run_ocr records nothing — fine, S-4 only
    # persists rows that exist.
    meta = _take_provenance()
    if meta is not None:
        session.ocr_meta[h] = meta
    if meta is not None and meta.get("backend") == "vision":
        # Ticket 336: the model already returned clean plain text; the local
        # line filters (ASCII ratio, per-line confidences) could drop valid
        # table (" | ") and "Figure:" lines, so bypass filter_lines for the
        # vision backend only (the fixed 0.9 confidence is kept).
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        conf = _mean_conf
    else:
        text, conf = filter_lines(text, line_confs=line_confs)

    note = ""
    if text.strip():
        page = _locator_page(ref)
        if page is not None and (ref.rel_key, page, text) in session.seen_texts:
            # Same (file, page, text) already chunked: drop this twin instead
            # of storing an exact duplicate (ticket 301).
            session.duplicate_count += 1
            return "", 0.0, "duplicate page text"
        if page is not None:
            session.seen_texts.add((ref.rel_key, page, text))
        session.read_count += 1
        note = "read"
    else:
        session.unread_count += 1
        note = "ocr returned empty"

    if text.strip():
        session.seen_hashes[h] = (text, conf)
    return text, conf, note
