#!/usr/bin/env python
"""Deterministically regenerate the synthetic golden-gate extras (ticket 372).

This materializes section 2.2 of docs/research/GOLDEN-SET-NEON-2026-12-03.md.
Every file is small, single-purpose, and carries UNIQUE planted facts (guaranteed
0 grep hits across the 387-file stand-in corpus -- verified separately).

Determinism contract:
  * No network, no paid APIs, no randomness except fixed seeds.
  * Every zip-based artifact (xlsx/pptx/docx/odt/ods/odp) is written with a fixed
    ZIP timestamp so two runs into different directories are byte-identical.
  * PNG/JPEG encoding and the Pillow text rendering are deterministic for a fixed
    font (DejaVuSans) and fixed inputs.

Missing-library policy (recorded, never faked): reportlab and python-docx are not
installed in the build venv, so native-text PDFs and DOCX are hand-rolled as
minimal, standards-conformant PDF / OOXML (real text layer, real tables) instead
of using those libraries. ODT/ODS/ODP are hand-written OpenDocument XML zips.

Usage:
    python build_extras.py                 # write into ./corpus_extra (default)
    python build_extras.py <out_dir>       # write into <out_dir>
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

# --- Fixed, stable values used everywhere for reproducibility -----------------
FIXED_ZIP_DATE = (2020, 1, 1, 0, 0, 0)
FIXED_ISO = "2026-01-01T00:00:00Z"
FONT_REGULAR = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# rel_key prefix: the extras are mounted by the CI gate as corpus/extra/...
EXTRA_PREFIX = "extra"


# ---------------------------------------------------------------------------
# Minimal, deterministic ZIP helpers
# ---------------------------------------------------------------------------
_DCTERMS_TS_RE = re.compile(
    r"(<dcterms:(?:created|modified)(?:\s[^>]*)?>)([^<]*)(</dcterms:(?:created|modified)>)"
)


def _is_zip(data: bytes) -> bool:
    return zipfile.is_zipfile(io.BytesIO(data))


def _fix_xml_timestamps(data: bytes) -> bytes:
    """Pin any dcterms:created/modified timestamp to a fixed ISO value."""
    if b"dcterms:" not in data:
        return data
    text = data.decode("utf-8")
    text = _DCTERMS_TS_RE.sub(lambda m: m.group(1) + FIXED_ISO + m.group(3), text)
    return text.encode("utf-8")


def rezip_stable(data: bytes) -> bytes:
    """Re-pack a zip deterministically (fixed timestamps, sorted members).

    Normalizes dcterms:created/modified timestamps in XML members and recursively
    re-packs any nested zip (e.g. the embedded chart workbook inside a PPTX), so
    openpyxl / python-pptx wall-clock stamps never leak into the output.
    """
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data), "r") as zin,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout,
    ):
        for name in sorted(zin.namelist()):
            payload = zin.read(name)
            if _is_zip(payload):
                payload = rezip_stable(payload)
            elif b"dcterms:" in payload:
                payload = _fix_xml_timestamps(payload)
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(info, payload)
    return out.getvalue()


def _write_zip(entries: list[tuple[str, bytes]], *, first_uncompressed: bool = False) -> bytes:
    """Write a zip with fixed timestamps. ``entries`` is an ordered (name, data) list.

    When ``first_uncompressed`` is true, the first entry is stored (needed for the
    ODF mimetype member, which must be the first member and uncompressed).
    """
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for idx, (name, data) in enumerate(entries):
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_DATE)
            if first_uncompressed and idx == 0:
                info.compress_type = zipfile.ZIP_STORED
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Minimal PDF writers (no reportlab available)
# ---------------------------------------------------------------------------
def _pdf_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def image_only_pdf(pages: list[tuple[bytes, int, int]]) -> bytes:
    """Build a multi-page image-only PDF (DCTDecode JPEG XObjects), no text layer.

    ``pages`` is a list of (jpeg_bytes, width, height). Each page is a raster
    image; there is no text layer, so a text extractor sees nothing (=> 'scanned').
    """
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}

    def obj(n: int, body: str | bytes) -> None:
        offsets[n] = out.tell()
        out.write(f"{n} 0 obj\n".encode())
        out.write(body if isinstance(body, bytes) else body.encode())
        out.write(b"\nendobj\n")

    n = len(pages)
    # object layout: 1 catalog, 2 pages, then per page i: page=3+3i, content=4+3i, img=5+3i
    page_nums = [3 + 3 * i for i in range(n)]
    img_nums = [5 + 3 * i for i in range(n)]
    obj(1, "<</Type /Catalog /Pages 2 0 R>>")
    kids = " ".join(f"{p} 0 R" for p in page_nums)
    obj(2, f"<</Type /Pages /Kids [{kids}] /Count {n}>>")
    for i in range(n):
        jpeg, w, h = pages[i]
        content = f"q {w} 0 0 {h} 0 0 cm /Im0 Do Q".encode()
        obj(
            page_nums[i],
            f"<</Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] "
            f"/Resources <</XObject <</Im0 {img_nums[i]} 0 R>> /ProcSet [/PDF /ImageC]>> "
            f"/Contents {4 + 3 * i} 0 R>>",
        )
        obj(4 + 3 * i, f"<</Length {len(content)}>>\nstream\n{content.decode()}\nendstream")
        # The JPEG stream is raw bytes: pass it as ``bytes`` so ``obj`` does not
        # re-encode it (a latin-1->utf-8 round-trip mangled every high byte and
        # made the DCT stream undecodable, so pages rendered blank).
        obj(
            img_nums[i],
            (
                f"<</Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceRGB "
                f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg)}>>\nstream\n"
            ).encode("ascii")
            + jpeg
            + b"\nendstream",
        )
    xref_pos = out.tell()
    last = 5 + 3 * (n - 1)
    out.write(f"xref\n0 {last + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for k in range(1, last + 1):
        out.write(f"{offsets[k]:010d} 00000 n \n".encode())
    trailer = f"trailer\n<</Size {last + 1} /Root 1 0 R>>\nstartxref\n{xref_pos}\n%%EOF\n"
    out.write(trailer.encode())
    return out.getvalue()


def text_pdf(pages: list[list[str]]) -> bytes:
    """Build a native multi-page PDF with a real text layer (Helvetica / Tj)."""
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}

    def obj(n: int, body: str | bytes) -> None:
        offsets[n] = out.tell()
        out.write(f"{n} 0 obj\n".encode())
        out.write(body if isinstance(body, bytes) else body.encode())
        out.write(b"\nendobj\n")

    n = len(pages)
    page_nums = [3 + 2 * i for i in range(n)]
    cont_nums = [4 + 2 * i for i in range(n)]
    obj(1, "<</Type /Catalog /Pages 2 0 R>>")
    kids = " ".join(f"{p} 0 R" for p in page_nums)
    obj(2, f"<</Type /Pages /Kids [{kids}] /Count {n}>>")
    obj(3, "<</Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding>>")
    for i in range(n):
        stream = ["BT", "/F1 11 Tf", "14 TL"]
        y = 740
        for line in pages[i]:
            stream.append(f"1 0 0 1 60 {y} Td ({_pdf_escape(line)}) Tj")
            stream.append("0 -14 Td")
            y -= 14
        stream.append("ET")
        content = "\n".join(stream).encode("latin-1")
        obj(
            page_nums[i],
            f"<</Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources <</Font <</F1 3 0 R>>>> /Contents {cont_nums[i]} 0 R>>",
        )
        obj(
            cont_nums[i],
            f"<</Length {len(content)}>>\nstream\n{content.decode('latin-1')}\nendstream",
        )
    xref_pos = out.tell()
    last = 4 + 2 * (n - 1)
    out.write(f"xref\n0 {last + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for k in range(1, last + 1):
        out.write(f"{offsets[k]:010d} 00000 n \n".encode())
    trailer = f"trailer\n<</Size {last + 1} /Root 1 0 R>>\nstartxref\n{xref_pos}\n%%EOF\n"
    out.write(trailer.encode())
    return out.getvalue()


# ---------------------------------------------------------------------------
# Pillow scan rendering
# ---------------------------------------------------------------------------
def render_scan(
    lines: list[str],
    *,
    dpi: int = 200,
    bg: int = 255,
    fg: int = 10,
    font_pt: int = 30,
    skew_deg: float = 0.0,
    noise_sigma: float = 0.0,
    contrast: float = 1.0,
    two_column: bool = False,
    table: list[list[str]] | None = None,
    seed: int = 7,
) -> object:
    """Render text (optionally a table, optionally two-column) to an RGB scan image.

    ``dpi`` is 150-200 per the design. Returns a PIL Image (RGB).
    """
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    # 8.5x11 inch at the given dpi
    w = int(8.5 * dpi)
    h = int(11.0 * dpi)
    img = Image.new("RGB", (w, h), (bg, bg, bg))
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT_REGULAR, font_pt)
    bold = ImageFont.truetype(FONT_BOLD, font_pt)

    def _is_heading(t: str) -> bool:
        if not t:
            return False
        return t[0].isupper() and " " not in t[:18] or t.startswith(("Note", "Zone", "Figure"))

    def draw_lines(col_left: int, col_width: int, text_lines: list[str], start_y: int, step: int):
        y = start_y
        for ln in text_lines:
            f = bold if _is_heading(ln) else font
            d.text((col_left, y), ln, font=f, fill=(fg, fg, fg))
            y += step

    left_x = int(0.6 * dpi)
    if two_column:
        mid = w // 2
        gap = int(0.5 * dpi)
        first = lines[: len(lines) // 2] if len(lines) > 1 else lines
        second = lines[len(lines) // 2 :] if len(lines) > 1 else []
        draw_lines(left_x, mid - left_x - gap, first, int(0.7 * dpi), int(0.32 * dpi))
        draw_lines(
            mid + gap, w - (mid + gap) - int(0.6 * dpi), second, int(0.7 * dpi), int(0.32 * dpi)
        )
    else:
        draw_lines(left_x, w - 2 * left_x, lines, int(0.7 * dpi), int(0.34 * dpi))

    if table is not None:
        # draw a simple bordered grid below the text
        ty = int(0.7 * dpi) + int(0.34 * dpi) * max(len(lines), 1) + int(0.3 * dpi)
        cell_h = int(0.3 * dpi)
        col_w = (w - 2 * left_x) // max(len(table[0]), 1)
        for r, row in enumerate(table):
            for c, val in enumerate(row):
                x0 = left_x + c * col_w
                y0 = ty + r * cell_h
                d.rectangle([x0, y0, x0 + col_w, y0 + cell_h], outline=(fg, fg, fg), width=2)
                d.text((x0 + 10, y0 + int(0.05 * dpi)), val, font=font, fill=(fg, fg, fg))

    if contrast != 1.0:
        img = img.point(lambda v: int(v * (1 - contrast) + (v * contrast)))
    if noise_sigma > 0:
        arr = np.asarray(img, dtype=np.float32)
        arr = arr + np.random.default_rng(seed).normal(0, noise_sigma, arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if skew_deg:
        img = img.rotate(skew_deg, expand=True, fillcolor=(255, 255, 255), resample=Image.BICUBIC)
    return img


def _to_jpeg(img: object, quality: int) -> tuple[bytes, int, int]:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue(), img.width, img.height


# ---------------------------------------------------------------------------
# Hand-written OOXML DOCX (no python-docx available)
# ---------------------------------------------------------------------------
def build_docx(
    paragraphs: list[str],
    tables: list[list[list[str]]],
    *,
    footnotes: dict[str, str] | None = None,
) -> bytes:
    """Build a minimal valid DOCX (zip of OOXML) with paragraphs and tables."""
    W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    body: list[str] = []
    for p in paragraphs:
        body.append(f'<w:p><w:r><w:t xml:space="preserve">{esc(p)}</w:t></w:r></w:p>')
    for table in tables:
        grid = "<w:tblGrid>" + "<w:gridCol/>" * len(table[0]) + "</w:tblGrid>"
        rows = []
        for ri, row in enumerate(table):
            cells = []
            for c in row:
                cell_xml = (
                    f'<w:tc><w:p><w:r><w:t xml:space="preserve">{esc(c)}</w:t></w:r></w:p></w:tc>'
                )
                cells.append(cell_xml)
            hdr = "<w:trPr><w:tblHeader/></w:trPr>" if ri == 0 else ""
            rows.append(f"<w:tr>{hdr}{''.join(cells)}</w:tr>")
        body.append("<w:tbl><w:tblPr/>" + grid + "".join(rows) + "</w:tbl>")

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}"><w:body>' + "".join(body) + "<w:sectPr/></w:body></w:document>"
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
        'content-types">'
        '<Default Extension="rels" ContentType="'
        'application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="'
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    return _write_zip(
        [
            ("[Content_Types].xml", ct.encode()),
            ("_rels/.rels", rels.encode()),
            ("word/document.xml", document.encode()),
        ]
    )


# ---------------------------------------------------------------------------
# Hand-written OpenDocument (ODF) files
# ---------------------------------------------------------------------------
def _odf_manifest(members: list[str], mime: str) -> str:
    rows = [
        f'<file-entry full-path="{m}" media-type="application/xml"/>'
        for m in members
        if m.endswith(".xml")
    ]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.2">'
        f'<file-entry full-path="{mimetype_name()}" media-type="{mime}"/>'
        + "".join(rows)
        + "</manifest:manifest>"
    )


def mimetype_name() -> str:
    return "mimetype"


def build_odf(kind: str, content_body: str, *, meta: str = "") -> bytes:
    """Build a minimal ODT/ODS/ODP from an OpenDocument content.xml body."""
    mime_map = {
        "odt": "application/vnd.oasis.opendocument.text",
        "ods": "application/vnd.oasis.opendocument.spreadsheet",
        "odp": "application/vnd.oasis.opendocument.presentation",
    }
    ns = {
        "odt": 'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"',
        "ods": 'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"',
        "odp": 'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"',
    }[kind]
    mime = mime_map[kind]
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {ns} office:version="1.2"><office:body>'
        + content_body
        + "</office:body></office:document-content>"
    )
    entries = [
        (mimetype_name(), mime.encode()),
        ("META-INF/manifest.xml", _odf_manifest(["content.xml"], mime).encode()),
        ("content.xml", content.encode()),
    ]
    return _write_zip(entries, first_uncompressed=True)


# ---------------------------------------------------------------------------
# The 19 extras
# ---------------------------------------------------------------------------
def _e01() -> tuple[bytes, list[str]]:
    img = render_scan(
        [
            "Kestrel Marine Research Institute",
            "Grant Notice KMR-2026-418",
            "Award amount: $184,500",
            "Principal Investigator: Dr. Liora Vance",
            "Award expiry: 14 Nov 2027",
        ],
        dpi=200,
        fg=15,
        font_pt=40,
    )
    jpeg, w, h = _to_jpeg(img, quality=90)
    return image_only_pdf([(jpeg, w, h)]), [
        "Kestrel Marine Research Institute",
        "KMR-2026-418",
        "$184,500",
        "Dr. Liora Vance",
        "14 Nov 2027",
    ]


def _e02() -> tuple[bytes, list[str]]:
    img = render_scan(
        [
            "Vespera Lab - Internal Memo",
            "Cryo-vault target temperature: -78.5 C",
            "Alarm threshold: -71.0 C",
            "Backup generator run time: 48 hours",
        ],
        dpi=150,
        fg=25,
        font_pt=30,
        skew_deg=2.2,
        noise_sigma=18.0,
    )
    jpeg, w, h = _to_jpeg(img, quality=55)
    return image_only_pdf([(jpeg, w, h)]), [
        "Vespera Lab",
        "-78.5",
        "-71.0",
        "48 hours",
    ]


def _e03() -> tuple[bytes, list[str]]:
    # low-contrast: grey text on cream; the ink must stay above the OCR
    # pre-check's near-solid floor (SOLID_STDDEV on the 32x32 downsample) or
    # the page is skipped before the engine runs (ticket 359).
    img = render_scan(
        [
            "Orchid Bay Clinic",
            "Evening hours: 17:30 to 20:45",
            "Triage desk extension: 6294",
        ],
        dpi=150,
        bg=248,
        fg=80,
        font_pt=48,
    )
    jpeg, w, h = _to_jpeg(img, quality=90)
    return image_only_pdf([(jpeg, w, h)]), [
        "Orchid Bay Clinic",
        "17:30",
        "20:45",
        "6294",
    ]


def _e04() -> tuple[bytes, list[str]]:
    img = render_scan(
        [
            "Saffron Ridge Observatory",
            "Winter bulletin",
            "Mirror diameter: 2.4 meters",
            "Seeing report: stable skies",
            "Winter closure: 18 Dec to 04 Jan",
            "Site elevation: 2,815 m",
            "Nightly program: photometry",
        ],
        dpi=150,
        fg=15,
        font_pt=34,
        two_column=True,
    )
    jpeg, w, h = _to_jpeg(img, quality=90)
    return image_only_pdf([(jpeg, w, h)]), [
        "Saffron Ridge Observatory",
        "2.4 meters",
        "18 Dec to 04 Jan",
        "2,815 m",
    ]


def _e05() -> tuple[bytes, list[str]]:
    img = render_scan(
        [
            "Brambleton Transit Authority - Fares",
        ],
        dpi=200,
        fg=15,
        font_pt=30,
        table=[
            ["Zone", "Single", "Monthly"],
            ["1", "2.20", "44.00"],
            ["2", "3.10", "62.00"],
            ["3", "4.50", "118.50"],
            ["4", "5.90", "152.00"],
            ["Senior discount", "35%", ""],
        ],
    )
    jpeg, w, h = _to_jpeg(img, quality=90)
    return image_only_pdf([(jpeg, w, h)]), [
        "Brambleton Transit Authority",
        "118.50",
        "Senior discount",
        "35%",
    ]


def _e06() -> tuple[bytes, list[str]]:
    # photographed-style receipt PNG: 1200x1600, vignette + slight tilt + grain
    import numpy as np
    from PIL import Image

    img = render_scan(
        [
            "Harbor Cafe",
            "Receipt #HC-9042",
            "2026-08-19",
            "Subtotal: $46.80",
            "Service charge: $4.68",
            "Total: $51.48",
        ],
        dpi=150,
        fg=20,
        font_pt=34,
    )
    # scale to ~1200x1600
    img = img.resize((1200, 1600), Image.LANCZOS)
    # grain + vignette
    arr = np.asarray(img, dtype=np.float32)
    arr = arr + np.random.default_rng(11).normal(0, 10.0, arr.shape)
    H, W = arr.shape[:2]
    yy, xx = np.mgrid[0:H, 0:W]
    cx, cy = W / 2, H / 2
    r = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2)
    vig = 1.0 - 0.35 * np.clip(r, 0, 1) ** 2
    arr = np.clip(arr * vig[:, :, None], 0, 255)
    img = Image.fromarray(arr.astype(np.uint8))
    img = img.rotate(1.5, expand=False, fillcolor=(255, 255, 255), resample=Image.BICUBIC)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=78)
    return buf.getvalue(), [
        "Harbor Cafe",
        "HC-9042",
        "2026-08-19",
        "46.80",
        "4.68",
        "51.48",
    ]


def _e07() -> tuple[bytes, list[str]]:
    # 2-page PDF: page 1 native text, page 2 image-only scan
    p1 = [
        "Harbor Pipeline Inspection Report",
        "Inspector: M. Solis",
        "Pier 7 rating: Pass",
        "Report date: 2026-09-02",
    ]
    p1_pdf = text_pdf([p1])
    p2_img = render_scan(
        ["Valve V-19 pressure: 6.4 bar", "Retest due: 2027-02-15", "Hydro test passed"],
        dpi=150,
        fg=15,
        font_pt=40,
    )
    p2_jpeg, w, h = _to_jpeg(p2_img, quality=90)
    # merge: take page 1 from the native pdf and page 2 from the image pdf
    merged = _merge_pdfs([p1_pdf, image_only_pdf([(p2_jpeg, w, h)])])
    native_facts = ["M. Solis", "Pier 7", "Pass", "2026-09-02"]
    return merged, native_facts


def _e08() -> tuple[bytes, list[str]]:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Ridership_2024_2025"
    ws.merge_cells("A1:C1")
    ws["A1"] = "Brambleton Transit Authority - Ridership (thousands)"
    ws.append([])  # spacer
    ws.append(["Station", "2024", "2025"])
    riders = [
        ("North Dock", 412.5, 488.4),
        ("Central Terminal", 520.0, 580.5),
        ("Harbor Line", 300.0, 350.0),
        ("Westgate", 210.0, 245.0),
        ("Eastfield", 175.0, 205.0),
        ("Southbank", 130.0, 150.5),
        ("University", 95.0, 112.0),
        ("Millbrook", 60.0, 70.0),
        ("Lakeshore", 48.0, 55.2),
        ("Airport Link", 220.0, 250.8),
    ]
    for name, a, b in riders:
        ws.append([name, a, b])
    ws.append(["* excludes shuttle", "", ""])
    ws2 = wb.create_sheet("Station_Meta")
    ws2.append(["Station", "Capacity", "Opened"])
    meta = [
        ("North Dock", 5500, 1998),
        ("Central Terminal", 9000, 1965),
        ("Harbor Line", 4000, 2004),
        ("Westgate", 3000, 1988),
        ("Eastfield", 2500, 1999),
        ("Southbank", 1800, 1975),
        ("University", 1500, 2010),
        ("Millbrook", 900, 2015),
        ("Lakeshore", 700, 2018),
        ("Airport Link", 3500, 2001),
    ]
    for name, cap, yr in meta:
        ws2.append([name, cap, yr])
    _fix_core_props_wb(wb)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return rezip_stable(buf.getvalue()), [
        "Brambleton Transit Authority",
        "thousands",
        "North Dock",
        "412.5",
        "488.4",
        "excludes shuttle",
    ]


def _fix_core_props_wb(wb: object) -> None:
    fixed = datetime(2026, 1, 1, 0, 0, 0)
    try:
        wb.properties.created = fixed
        wb.properties.modified = fixed
        wb.properties.creator = "build_extras"
    except Exception:
        pass


def _e09() -> tuple[bytes, list[str]]:
    # 2 preamble lines + header + 18 data rows + trailing Note
    lines = ["Kestrel Sensor Readings", "Buoy KMR-B7 - 2026 season"]
    header = ["timestamp", "buoy_depth_m", "salinity_PSU", "temp_C", "battery_pct", "wave_height_m"]
    data = [
        ("2026-03-01 00:00", 12.5, 34.2, 15.1, 98, 0.40),
        ("2026-03-02 00:00", 12.6, 34.4, 15.3, 97, 0.45),
        ("2026-03-03 00:00", 12.4, 34.1, 14.9, 96, 0.50),
        ("2026-03-04 00:00", 12.7, 34.8, 15.6, 95, 0.62),
        ("2026-03-05 00:00", 12.5, 34.3, 15.2, 94, 0.48),
        ("2026-03-06 00:00", 12.8, 35.0, 16.0, 93, 0.70),
        ("2026-03-07 00:00", 12.6, 34.5, 15.4, 92, 0.55),
        ("2026-03-08 00:00", 12.4, 34.0, 14.8, 91, 0.52),
        ("2026-03-09 00:00", 12.7, 34.7, 15.7, 90, 0.66),
        ("2026-03-10 00:00", 12.5, 34.2, 15.0, 89, 0.44),
        ("2026-03-11 00:00", 12.9, 35.2, 16.2, 88, 0.75),
        ("2026-03-12 00:00", 12.6, 34.6, 15.5, 87, 0.58),
        ("2026-03-13 00:00", 12.4, 34.1, 14.9, 86, 0.50),
        ("2026-03-14 00:00", 12.8, 34.9, 15.8, 85, 0.68),
        ("2026-03-15 00:00", 12.5, 34.3, 15.1, 84, 0.46),
        ("2026-03-16 00:00", 12.7, 34.7, 15.6, 83, 0.64),
        ("2026-03-17 00:00", 12.6, 34.4, 15.3, 82, 0.54),
        ("2026-03-18 00:00", 12.5, 34.2, 15.0, 81, 0.47),
    ]
    out = io.StringIO()
    for ln in lines:
        out.write(ln + "\n")
    out.write(",".join(header) + "\n")
    for row in data:
        out.write(",".join(str(v) for v in row) + "\n")
    out.write("Note: salinity logged at 1 m depth\n")
    return out.getvalue().encode("utf-8"), [
        "Kestrel Sensor Readings",
        "salinity_PSU",
        "buoy_depth_m",
        "2026-03-01 00:00",
    ]


def _e10() -> tuple[bytes, list[str]]:
    tables = [["Chemical", "Bay", "Max Volume (L)"]]
    rows = [
        ("Dichloromethane", "B-02", "10"),
        ("Acetone", "B-03", "20"),
        ("Toluene", "B-04", "15"),
        ("Methanol", "B-05", "30"),
        ("Ethanol", "B-06", "40"),
        ("Xylene", "B-07", "12"),
        ("Pyridine", "B-08", "8"),
        ("Formaldehyde", "B-09", "6"),
        ("Chloroform", "B-11", "9"),
        ("Diethyl ether", "B-12", "14"),
        ("Novec-7200", "B-14", "25"),
        ("Hydrazine", "B-15", "5"),
    ]
    for r in rows:
        tables[0].append(list(r))
    paras = [
        "Vespera Lab Safety Handbook",
        "Chemical storage follows the bay limits below, except Class D oxidizers "
        "which use a separate cabinet.",
        "Reference: bay limits table.",
    ]
    data = build_docx(paras, [tables[0]])
    return data, ["Novec-7200", "B-14", "25", "Vespera Lab Safety Handbook", "except Class D"]


def _e11() -> tuple[bytes, list[str]]:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[0])
    s1.shapes.title.text_frame.text = "Kestrel Budget 2026"
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text_frame.text = "Quarterly spend"
    cd = CategoryChartData()
    cd.categories = ["Q1", "Q2", "Q3", "Q4"]
    cd.add_series("Field Ops", (48200, 55000, 62400, 60100))
    cd.add_series("Lab", (39000, 40500, 41000, 41800))
    s2.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1.5), Inches(6), Inches(4), cd
    )
    s3 = prs.slides.add_slide(prs.slide_layouts[5])
    s3.shapes.title.text_frame.text = "Staffing"
    tbl = s3.shapes.add_table(4, 2, Inches(1), Inches(2), Inches(5), Inches(2.5)).table
    tbl.cell(0, 0).text = "Team"
    tbl.cell(0, 1).text = "Staff"
    tbl.cell(1, 0).text = "Marine Acoustics"
    tbl.cell(1, 1).text = "7"
    tbl.cell(2, 0).text = "Cryo"
    tbl.cell(2, 1).text = "3"
    tbl.cell(3, 0).text = "Logistics"
    tbl.cell(3, 1).text = "5"
    _fix_core_props_pptx(prs)
    buf = io.BytesIO()
    prs.save(buf)
    return rezip_stable(buf.getvalue()), [
        "Kestrel Budget 2026",
        "Quarterly spend",
        "Marine Acoustics",
        "7",
        "Logistics",
        "5",
    ]


def _fix_core_props_pptx(prs: object) -> None:
    fixed = datetime(2026, 1, 1, 0, 0, 0)
    try:
        prs.core_properties.created = fixed
        prs.core_properties.modified = fixed
        prs.core_properties.last_modified_by = "build_extras"
        prs.core_properties.author = "build_extras"
    except Exception:
        pass


def _e12() -> tuple[bytes, list[str]]:
    pages = [
        [
            "Saffron Ridge Observatory - Annual Summary 2025",
            "Program overview: photometry and monitoring.",
        ],
        [
            "Observing seasons 2025",
            "Season  Clear nights  Median seeing (arcsec)",
            "Winter  214  0.68",
            "Spring  188  0.81",
            "Summer  142  0.74",
            "Autumn  197  0.77",
        ],
        ["Figure 2: Seeing arcseconds by season (Winter median 0.68)"],
        [
            "The observatory did not operate during the total solar eclipse; "
            "all scheduled programs were suspended."
        ],
    ]
    return text_pdf(pages), [
        "Saffron Ridge Observatory",
        "214",
        "0.68",
        "Figure 2",
    ]


def _e13() -> tuple[bytes, list[str]]:
    md = (
        "# Travel Reimbursement Policy (2024)\n\n"
        "Effective 2024-01-01. Applies to all staff travel.\n\n"
        "## Limits\n"
        "- Meal cap: $55/day.\n"
        "- Mileage: $0.62/mile.\n"
        "- Approval threshold: $500.\n"
    )
    return md.encode("utf-8"), ["$55/day", "0.62", "500", "2024-01-01"]


def _e14() -> tuple[bytes, list[str]]:
    md = (
        "# Travel Reimbursement Policy (2025 revised)\n\n"
        "Effective 2025-07-01. This revision supersedes the 2024 edition.\n\n"
        "## Limits\n"
        "- Meal cap: $68/day.\n"
        "- Mileage: $0.70/mile.\n"
        "- Approval threshold: $750.\n"
    )
    return md.encode("utf-8"), [
        "$68/day",
        "0.70",
        "750",
        "2025-07-01",
        "supersedes the 2024 edition",
    ]


def _e15a() -> tuple[bytes, list[str]]:
    body = (
        "<office:automatic-styles/>"
        "<office:text><text:p>Orchid Bay Clinic - Lab Schedule</text:p>"
        "<text:p>Autoclave run: 05:15</text:p>"
        "<text:p>Biosafety cabinet 2: 14:00</text:p>"
        "</office:text>"
    )
    return build_odf("odt", body), ["Orchid Bay Clinic", "05:15", "Biosafety cabinet 2"]


def _e15b() -> tuple[bytes, list[str]]:
    def cell(v: str) -> str:
        return f"<table:table-cell><text:p>{v}</text:p></table:table-cell>"

    rows = [
        cell("Equipment") + cell("Setting"),
        cell("Centrifuge-3") + cell("4,200 rpm"),
        cell("Autoclave") + cell("121 C"),
        cell("Fridge B") + cell("-20 C"),
    ]
    body = (
        "<office:automatic-styles/>"
        "<office:spreadsheet><office:body><office:spreadsheet>"
        '<table:table table:name="Calibration">'
        + "".join(f"<table:table-row>{r}</table:table-row>" for r in rows)
        + "</table:table></office:spreadsheet></office:body></office:spreadsheet>"
    )
    return build_odf("ods", body), ["Centrifuge-3", "4,200 rpm", "121 C"]


def _e15c() -> tuple[bytes, list[str]]:
    def frame(paras: list[str]) -> str:
        p = "".join(f"<text:p>{x}</text:p>" for x in paras)
        return (
            '<draw:frame draw:name="f" draw:x="0.3in" draw:y="0.3in" '
            'draw:width="9in" draw:height="5in">'
            f"<draw:text-box>{p}</draw:text-box></draw:frame>"
        )

    s1 = frame(["Kestrel Marine Research - Operations brief", "Briefing"])
    s2 = frame(["Dock C berth 12", "mooring inspection 06:30"])
    slides = (
        "<office:presentation>"
        f'<draw:page draw:name="s1">{s1}</draw:page>'
        f'<draw:page draw:name="s2">{s2}</draw:page>'
        "</office:presentation>"
    )
    return build_odf("odp", slides), ["Kestrel Marine Research", "Dock C berth 12", "06:30"]


def _e16a() -> tuple[bytes, list[str]]:
    obj = {
        "station": "Saffron Ridge Observatory",
        "wind_cutoff_kmh": 72,
        "dome_lock_code_note": "rotates weekly",
        "last_calibration": "2026-06-11",
    }
    data = (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return data, ["Saffron Ridge Observatory", "72", "rotates weekly", "2026-06-11"]


def _e16b() -> tuple[bytes, list[str]]:
    eml = (
        "From: dispatch@brambleton.example\r\n"
        "To: allstaff@brambleton.example\r\n"
        "Subject: Service notice - Line 4 express\r\n"
        "Date: 2026-10-19T06:00:00Z\r\n"
        "\r\n"
        "Brambleton Transit Authority dispatch:\r\n"
        "Line 4 express suspended 19 Oct.\r\n"
        "Replacement bus B-22 in service.\r\n"
    )
    return eml.encode("utf-8"), [
        "Line 4 express suspended 19 Oct",
        "B-22",
        "Brambleton Transit Authority",
    ]


# --- merge two single-purpose PDFs (page 1 of A + page 2 of B) ---------------
def _merge_pdfs(parts: list[bytes]) -> bytes:
    """Concatenate PDF pages via pypdf (available) into one multi-page PDF."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as err:  # pragma: no cover
        raise RuntimeError("pypdf is required to build the mixed scan PDF (E07)") from err
    writer = PdfWriter()
    for part in parts:
        for page in PdfReader(io.BytesIO(part)).pages:
            writer.add_page(page)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# --- spec table: rel_key, kind, builder, extra metadata ----------------------
def _specs() -> list[dict]:
    return [
        {
            "rel_key": f"{EXTRA_PREFIX}/scans/kestrel_grant_clean.pdf",
            "kind": "scan_pdf",
            "build": _e01,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/scans/vespera_memo_noisy.pdf",
            "kind": "scan_pdf",
            "build": _e02,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/scans/orchid_notice_lowcontrast.pdf",
            "kind": "scan_pdf",
            "build": _e03,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/scans/saffron_bulletin_twocol.pdf",
            "kind": "scan_pdf",
            "build": _e04,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/scans/brambleton_fares_table_scan.pdf",
            "kind": "scan_pdf",
            "build": _e05,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/scans/harbor_cafe_receipt.jpg",
            "kind": "scan_image",
            "build": _e06,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/scans/mixed_inspection_report.pdf",
            "kind": "mixed_pdf",
            "build": _e07,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/sheets/brambleton_ridership.xlsx",
            "kind": "xlsx",
            "build": _e08,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/sheets/kestrel_sensor_readings.csv",
            "kind": "csv",
            "build": _e09,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/docs/vespera_safety_handbook.docx",
            "kind": "docx",
            "build": _e10,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/decks/kestrel_budget_2026.pptx",
            "kind": "pptx",
            "build": _e11,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/docs/saffron_annual_summary.pdf",
            "kind": "pdf",
            "build": _e12,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/policies/travel_reimbursement_2024.md",
            "kind": "md",
            "build": _e13,
        },
        {
            "rel_key": f"{EXTRA_PREFIX}/policies/travel_reimbursement_2025_revised.md",
            "kind": "md",
            "build": _e14,
        },
        {"rel_key": f"{EXTRA_PREFIX}/alt/orchid_lab_schedule.odt", "kind": "odt", "build": _e15a},
        {"rel_key": f"{EXTRA_PREFIX}/alt/vespera_equipment.ods", "kind": "ods", "build": _e15b},
        {"rel_key": f"{EXTRA_PREFIX}/alt/kestrel_brief.odp", "kind": "odp", "build": _e15c},
        {"rel_key": f"{EXTRA_PREFIX}/alt/saffron_alerts.json", "kind": "json", "build": _e16a},
        {"rel_key": f"{EXTRA_PREFIX}/alt/brambleton_dispatch.eml", "kind": "eml", "build": _e16b},
    ]


# distinctive synthetic entity names per extra (design check #6: 0 grep hits in corpus)
UNIQUE_ENTITIES = {
    "extra/scans/kestrel_grant_clean.pdf": [
        "Kestrel Marine Research Institute",
        "Dr. Liora Vance",
        "KMR-2026-418",
    ],
    "extra/scans/vespera_memo_noisy.pdf": ["Vespera Lab", "Cryo-vault"],
    "extra/scans/orchid_notice_lowcontrast.pdf": ["Orchid Bay Clinic"],
    "extra/scans/saffron_bulletin_twocol.pdf": ["Saffron Ridge Observatory"],
    "extra/scans/brambleton_fares_table_scan.pdf": ["Brambleton Transit Authority"],
    "extra/scans/harbor_cafe_receipt.jpg": ["Harbor Cafe", "HC-9042"],
    "extra/scans/mixed_inspection_report.pdf": ["M. Solis", "Valve V-19"],
    "extra/sheets/brambleton_ridership.xlsx": ["Brambleton Transit Authority", "North Dock"],
    "extra/sheets/kestrel_sensor_readings.csv": ["Kestrel Sensor Readings", "KMR-B7"],
    "extra/docs/vespera_safety_handbook.docx": ["Vespera Lab", "Novec-7200"],
    "extra/decks/kestrel_budget_2026.pptx": ["Kestrel Budget 2026", "Marine Acoustics"],
    "extra/docs/saffron_annual_summary.pdf": ["Saffron Ridge Observatory"],
    "extra/policies/travel_reimbursement_2024.md": ["$55/day", "$0.62/mile"],
    "extra/policies/travel_reimbursement_2025_revised.md": ["$68/day", "$0.70/mile"],
    "extra/alt/orchid_lab_schedule.odt": ["Orchid Bay Clinic"],
    "extra/alt/vespera_equipment.ods": ["Vespera Lab", "Centrifuge-3"],
    "extra/alt/kestrel_brief.odp": ["Kestrel Marine Research", "Dock C berth 12"],
    "extra/alt/saffron_alerts.json": ["Saffron Ridge Observatory", "dome_lock_code_note"],
    "extra/alt/brambleton_dispatch.eml": ["Brambleton Transit Authority", "Line 4 express"],
}


# exact planted text rendered on each scanned page (the OCR ground truth).
# Each scan's facts_planted are guaranteed substrings of its text here.
SCAN_OCR_TEXT = {
    "extra/scans/kestrel_grant_clean.pdf": (
        "Kestrel Marine Research Institute\n"
        "Grant Notice KMR-2026-418\n"
        "Award amount: $184,500\n"
        "Principal Investigator: Dr. Liora Vance\n"
        "Award expiry: 14 Nov 2027"
    ),
    "extra/scans/vespera_memo_noisy.pdf": (
        "Vespera Lab - Internal Memo\n"
        "Cryo-vault target temperature: -78.5 C\n"
        "Alarm threshold: -71.0 C\n"
        "Backup generator run time: 48 hours"
    ),
    "extra/scans/orchid_notice_lowcontrast.pdf": (
        "Orchid Bay Clinic\nEvening hours: 17:30 to 20:45\nTriage desk extension: 6294"
    ),
    "extra/scans/saffron_bulletin_twocol.pdf": (
        "Saffron Ridge Observatory\n"
        "Winter bulletin\n"
        "Mirror diameter: 2.4 meters\n"
        "Seeing report: stable skies\n"
        "Winter closure: 18 Dec to 04 Jan\n"
        "Site elevation: 2,815 m\n"
        "Nightly program: photometry"
    ),
    "extra/scans/brambleton_fares_table_scan.pdf": (
        "Brambleton Transit Authority - Fares\n"
        "Zone Single Monthly\n"
        "1 2.20 44.00\n"
        "2 3.10 62.00\n"
        "3 4.50 118.50\n"
        "4 5.90 152.00\n"
        "Senior discount 35%"
    ),
    "extra/scans/harbor_cafe_receipt.jpg": (
        "Harbor Cafe\n"
        "Receipt #HC-9042\n"
        "2026-08-19\n"
        "Subtotal: $46.80\n"
        "Service charge: $4.68\n"
        "Total: $51.48"
    ),
    "extra/scans/mixed_inspection_report.pdf": (
        "Valve V-19 pressure: 6.4 bar\nRetest due: 2027-02-15\nHydro test passed"
    ),
}


def ocr_ground_truth_texts() -> dict:
    """Return {ocr_ground_truth/<stem>.txt: exact planted text} for the 7 scans."""
    out: dict = {}
    for rel, text in SCAN_OCR_TEXT.items():
        stem = Path(rel).stem
        out[f"ocr_ground_truth/{stem}.txt"] = text
    return out


def build_all(out_dir: str | Path) -> dict:
    """Build every extra into ``out_dir`` and return the MANIFEST structure.

    The MANIFEST records, per extra: rel_key, kind, sha256, bytes, facts_planted,
    needs_369, needs_359c, and (for scans) ocr_truth_file + metric + ceilings.
    """
    out_dir = Path(out_dir)
    needs_369 = {"odt", "ods", "odp", "json", "eml"}
    needs_359c = {"pptx"}
    ocr_metric_by_name = {
        "extra/scans/kestrel_grant_clean.pdf": ("cer_f", 0.05, 0.98),
        "extra/scans/vespera_memo_noisy.pdf": ("cer_f", 0.15, 0.90),
        "extra/scans/orchid_notice_lowcontrast.pdf": ("cer_f", 0.25, 0.85),
        "extra/scans/saffron_bulletin_twocol.pdf": ("cer_uf", 0.12, 0.90),
        "extra/scans/brambleton_fares_table_scan.pdf": ("cer_uf", 0.12, 0.90),
        "extra/scans/harbor_cafe_receipt.jpg": ("cer_f", 0.15, 0.90),
        "extra/scans/mixed_inspection_report.pdf": ("cer_f", 0.05, 0.98),
    }
    files: list[dict] = []
    for spec in _specs():
        data, facts = spec["build"]()
        rel = spec["rel_key"]
        sub = rel[
            len(EXTRA_PREFIX) + 1 :
        ]  # on-disk path is under corpus_extra/ (mounted as extra/)
        dest = out_dir / sub
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        entry: dict = {
            "rel_key": rel,
            "kind": spec["kind"],
            "sha256": sha,
            "bytes": len(data),
            "facts_planted": facts,
            "needs_369": spec["kind"] in needs_369,
            "needs_359c": spec["kind"] in needs_359c,
            "unique_entities": UNIQUE_ENTITIES.get(rel, []),
        }
        if rel in ocr_metric_by_name:
            metric, max_cer, min_recall = ocr_metric_by_name[rel]
            stem = Path(rel).stem
            entry["ocr_truth_file"] = f"ocr_ground_truth/{stem}.txt"
            entry["ocr_metric"] = metric
            entry["max_cer"] = max_cer
            entry["min_number_recall"] = min_recall
            entry["ocr_truth"] = SCAN_OCR_TEXT[rel]  # exact planted text for the OCR gate
        files.append(entry)
    return {
        "schema_version": 1,
        "generated_by": "build_extras.py",
        "files": {f["rel_key"]: f for f in files},
    }


def main(argv: list[str]) -> int:
    default_out = Path(__file__).resolve().parent / "corpus_extra"
    out_dir = Path(argv[1]) if len(argv) > 1 else default_out
    manifest = build_all(out_dir)
    # Stage-1 base MANIFEST (extras). verify_golden later adds the seal
    # (ocr_ground_truth / parse_expectations / questions.jsonl hashes).
    manifest_path = out_dir.resolve().parent / "MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Built {len(manifest['files'])} extras into {out_dir}")
    print(f"Wrote {manifest_path}")
    for rel, entry in manifest["files"].items():
        print(f"  {rel}  [{entry['kind']}]  {entry['bytes']} B  sha256={entry['sha256'][:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
