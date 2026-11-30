"""Build eval/mmlongdoc/ocr_pages.jsonl - the FREE page-level OCR test set
(ticket 303 / OCR O-3; spec: docs/research/OCR-REVIEW-NEON-2026-11-30.md
section 4.3 and docs/research/OCR-IDEAS-FABLE-2026-11-30.md section 7.1).

145 pages in four subsets, every dollar of it free (no Gemini / web / paid
call, no test split):

  born-digital  (60)  15 dense prose + 15 native tables + 15 small-font /
                      multi-column + 15 brochure / guidebook pages. Truth =
                      the native pypdfium2 text layer (exact, free). Each
                      page is rendered to PNG at 150 and 200 dpi under
                      out/ (never committed). must_contain carries the
                      first-line title so the sweep also measures
                      title-survival; table_rows carries the auto-extracted
                      native table rows (label + trailing number cells).
  gold          (35)  the FOUND-BOTH rows of out/mmlongdoc/
                      extraction-dev.jsonl (ticket 275), de-duplicated per
                      (doc_id, gold) -> 35 pages. Truth = the dev gold
                      string(s) (must_contain); survival is checked with the
                      ticket-275 normaliser (scripts/bench_mmlongdoc_
                      extraction.py) by scripts/bench_ocr_pages.py.
  scan          (30)  15 slides from the two image decks
                      (indonesiamobilemarketresearch 10,
                      digitalmeasurementframework 5), 8 CMap-garbled pages
                      from afe620b9 p.1-8, 7 thin / vector pages from
                      c31e6580 (incl. p.12) and 3276a5b9. must_contain =
                      the dev gold strings (q0251 q0264 q0277 q0364 q0366
                      q0375 q0935) plus 3-5 salient strings per page keyed
                      with the LOCAL vision relay (Qwen, free - the
                      Fable-doc "quality proxy"; relay responses are cached
                      in out/ so re-runs are offline). Pages whose keying
                      the relay could not corroborate keep must_contain
                      short and carry a key_note.
  synthetic     (20)  5 rotated (90 deg / 180 deg / 2 deg skew), 5
                      dark-background inverted, 5 low-res JPEG q=35 +
                      Gaussian blur (all PIL transforms of born-digital
                      pages, truth = the source native text), and 5
                      Taglish / currency-symbol pages rendered with PIL
                      (peso sign, n-tilde, plus-minus, x).

The PDFs are referenced by path (default: the AI-231-ME4-w250 worktree's
corpus, read-only) and are NEVER copied into git. Only the jsonl and this
generator are committed; PNGs and the keying cache live under out/ (never
committed).

Run (free; the relay is only touched for the scan keying and only when
--no-key-cache is not set and the cache misses):

  cd <worktree>
  PYTHONPATH=$PWD/src:$PWD/pipeline/src /path/to/.venv/bin/python \
      eval/mmlongdoc/make_ocr_pages.py
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "scripts"

# the corpus lives in the AI-231-ME4-w250 worktree's out/ (read-only here;
# referenced by path, never copied into git)
DEFAULT_CORPUS_DIR = Path(
    "/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/out/mmlongdoc/corpus25/corpus"
)
DEFAULT_EXTRACTION_DEV = Path(
    "/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/out/mmlongdoc/extraction-dev.jsonl"
)
DEFAULT_OUT_DIR = REPO_ROOT / "out" / "mmlongdoc"
DEFAULT_JSONL_OUT = REPO_ROOT / "eval" / "mmlongdoc" / "ocr_pages.jsonl"

DEFAULT_RELAY = "http://127.0.0.1:18080/v1"
DEFAULT_MODEL = "Qwen/Qwen3.8-27B"
DEFAULT_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

DPIS = (150, 200)  # the spec's two render resolutions

SUBSET_ORDER = ("born-digital", "gold", "scan", "synthetic")
REQUIRED_KEYS = (
    "id",
    "doc_id",
    "page",
    "subset",
    "transform",
    "truth_source",
    "truth_text",
    "must_contain",
    "table_rows",
)

# --- the corpus documents per born-digital stratum (fixed order) -------------
DOC_PROSE = (
    "AMAZON_2017_10K.pdf",
    "BESTBUY_2023_10K.pdf",
    "COSTCO_2021_10K.pdf",
    "NETFLIX_2015_10K.pdf",
    "NIKE_2021_10K.pdf",
    "2303.05039v2.pdf",
    "2305.13186v3.pdf",
    "2310.07609v1.pdf",
    "2023.acl-long.386.pdf",
    "f86d073b0d735ac873a65d906ba82758.pdf",
    "efd88e41c5f2606c57929cac6c1c0605.pdf",
)
DOC_TABLE = (
    "COSTCO_2021_10K.pdf",
    "AMAZON_2017_10K.pdf",
    "BESTBUY_2023_10K.pdf",
    "NIKE_2021_10K.pdf",
    "NETFLIX_2015_10K.pdf",
    "2305.13186v3.pdf",
    "2023.acl-long.386.pdf",
    "2303.05039v2.pdf",
    "f86d073b0d735ac873a65d906ba82758.pdf",
)
DOC_MULTICOL = (
    "2303.05039v2.pdf",
    "2305.13186v3.pdf",
    "2305.14160v4.pdf",
    "2310.07609v1.pdf",
    "2023.acl-long.386.pdf",
)
DOC_BROCHURE = (
    "Guide-for-international-students-web.pdf",
    "Campaign_038_Introducing_AC_Whitepaper_v5e.pdf",
    "e79deb02a0c0e87511080836c5d4347b.pdf",
    "a5879805d70c854ea4361e43a84e3bb2.pdf",
    "936c0e2c2e6c8e0c07c51bfaf7fd0a83.pdf",
    "8dfc21ec151fb9d3578fc32d5c4e5df9.pdf",
)

STRATUM_N = 15

# the scan subset (30 pages): (doc_id, 1-based page, [dev gold strings])
DECK_INDO = "indonesiamobilemarketresearch-ag-150106055934-conversion-gate02_95.pdf"
DECK_DIGI = "digitalmeasurementframework22feb2011v6novideo-110221233835-phpapp01_95.pdf"
SCAN_AFE = "afe620b9beac86c1027b96d31d396407.pdf"
SCAN_C31 = "c31e6580d0175ab3f9d99d1ff0bfa000.pdf"
SCAN_3276 = "3276a5b991c49cf5f9a4af0f7d6fce67.pdf"
SCAN_PAGES: list[tuple[str, int, list[str]]] = [
    # 15 slides from the two image decks (the dev gold pages first)
    (DECK_INDO, 3, ["198"]),  # q0251
    (DECK_INDO, 18, ["24"]),  # q0264
    (DECK_INDO, 19, ["24"]),
    (DECK_INDO, 20, ["24"]),
    (DECK_INDO, 21, ["24"]),
    (DECK_INDO, 23, ["24"]),
    (DECK_INDO, 25, ["24"]),
    (DECK_INDO, 26, ["24"]),
    (DECK_INDO, 27, ["24"]),
    (DECK_INDO, 28, ["24"]),
    (DECK_DIGI, 11, ["3%"]),  # q0277
    (DECK_DIGI, 1, []),
    (DECK_DIGI, 60, []),
    (DECK_INDO, 1, []),
    (DECK_INDO, 38, []),
    # 8 CMap-garbled pages from afe620b9 p.1-8
    (SCAN_AFE, 1, ["2.4%", "5.3%", "5.2%"]),  # q0366, q0375
    (SCAN_AFE, 2, []),
    (SCAN_AFE, 3, []),
    (SCAN_AFE, 4, []),
    (SCAN_AFE, 5, []),
    (SCAN_AFE, 6, []),
    (SCAN_AFE, 7, []),
    (
        SCAN_AFE,
        8,
        [
            "State Bank of India",
            "Bank of Baroda",
            "Bank of India",
            "Citibank N.A.",
            "State Bank of Hyderabad",
            "State Bank of Travancore",
            "The Hongkong and Shanghai Banking Corporation",
            "Unioon Bank of India",
        ],  # q0364 (the dev gold verbatim, incl. its 'Unioon' typo)
    ),
    # 7 thin / vector pages: c31e6580 (incl. p.12) and 3276a5b9
    (SCAN_C31, 12, ["2005", "2006"]),  # q0935
    (SCAN_C31, 2, []),
    (SCAN_C31, 4, []),
    (SCAN_C31, 8, []),
    (SCAN_3276, 2, []),
    (SCAN_3276, 8, []),
    (SCAN_3276, 14, []),
]

# the Taglish / currency-symbol pages (PIL-rendered; truth is exact)
TAGLISH_PAGES: list[list[str]] = [
    [
        "KONBITYA MEGA MART",
        "Petsa: 2026-11-30",
        "Kargador: 1,299.00",
        "Diskuento: 5%",
        "Kabuuang Bill: 1,234.05",
        "Sala: no 2",
        "Salamat po!",
    ],
    [
        "Bills ng Kuryente",
        "Bawat kWh: 12.50",
        "Gamit: 240 x 12.50",
        "Impuesto: 96.00",
        "Bayaran: 3,120.00",
    ],
    [
        "Talaan ng Benta",
        "Lubid x 3 = 375.00",
        "Pang-anino x 2",
        "Diskuento 10%",
        "Neto: 1,120.00",
    ],
    [
        "Rehab na Bahay",
        "Bilyer: 45 +/- 3 mm",
        "Kable x 100 m",
        "Bayad: 25,400",
        "Tip: 2,540",
    ],
    [
        "Menu: Adobo 185",
        "Sinigang 210",
        "Isda +/- 95",
        "Kape x 2 = 140",
        "Total: 730",
    ],
]
# the actual glyphs drawn (the truth_text above is what a reader expects the
# page to SAY; the rendered glyphs stand in for the symbols where the system
# font may lack them) - the sweep measures whether the glyphs survive OCR.
TAGLISH_GLYPHS: list[list[str]] = [
    [
        "KONBITYA MEGA MART",
        "Petsa: 2026-11-30",
        "Kargador: \u20b1 1,299.00",
        "Diskuento: \u00b1 5%",
        "Kabuuang Bill: \u20b1 1,234.05",
        "Sala: \u00f1o 2",
        "Salamat po!",
    ],
    [
        "Bills ng Kuryente",
        "Bawat kWh: \u20b1 12.50",
        "Gamit: 240 \u00d7 \u20b1 12.50",
        "Impuesto: \u00b1 \u20b1 96.00",
        "Bayaran: \u20b1 3,120.00",
    ],
    [
        "Talaan ng Benta",
        "Lubid \u00d7 3 = \u20b1 375.00",
        "Pang-\u00f1ano \u00d7 2",
        "Diskuento \u00f1 10%",
        "Neto: \u20b1 1,120.00",
    ],
    [
        "Rehab na Bahay",
        "Bilyer: 45 \u00b1 3 mm",
        "Kable \u00d7 100 m",
        "Bayad: \u20b1 25,400",
        "Tip: \u20b1 2,540",
    ],
    [
        "Menu: Adobo \u20b1 185",
        "Sinigang \u20b1 210",
        "Isda \u00b1 \u20b1 95",
        "Kape \u00d7 2 = \u20b1 140",
        "Total: \u20b1 730",
    ],
]
TAGLISH_MUST_CONTAIN = [
    ["KONBITYA MEGA MART", "1,299.00", "1,234.05"],
    ["Bills ng Kuryente", "3,120.00", "240"],
    ["Talaan ng Benta", "1,120.00", "375.00"],
    ["Rehab na Bahay", "25,400", "2,540"],
    ["Menu: Adobo", "730", "140"],
]

KEYING_PROMPT = (
    "Transcribe ALL visible text on this scanned page, verbatim, top to bottom. "
    "If parts are unreadable, transcribe what is visible and mark the gaps with "
    "[unreadable]. Do not add commentary, headings of your own, or markdown."
)


# --- the ticket-275 normaliser (reused, not reimplemented) --------------------
def load_extraction_module() -> Any:
    """Import scripts/bench_mmlongdoc_extraction.py (the normaliser) by path,
    with its own `import bench_mmlongdoc` resolved the same way the ticket-275
    tests do it."""
    import importlib.util

    def _load(name: str, path: Path) -> Any:
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    _load("bench_mmlongdoc", SCRIPTS / "bench_mmlongdoc.py")
    return _load("bench_mmlongdoc_extraction", SCRIPTS / "bench_mmlongdoc_extraction.py")


# --- native text + table-row extraction ---------------------------------------
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?%?")
_ASCII_RE = re.compile(r"[\x20-\x7e\t\n\r]")


def ascii_ratio(text: str) -> float:
    return len(_ASCII_RE.findall(text)) / max(1, len(text))


def extract_table_rows(text: str, max_rows: int = 8) -> list[list[str]]:
    """Auto-extract native PDF table rows: short lines whose TAIL is >= 2
    number tokens (the label is the leading run of non-number tokens). This is
    what a native text layer emits for 10-K / arXiv tables (single-space
    cells); it is deliberately conservative - the row score measures whether
    the OCR keeps every cell of a row on ONE line."""
    rows: list[list[str]] = []
    for ln in re.split(r"[\r\n]+", text):
        ln = ln.strip()
        if not ln or len(ln) > 80 or len(rows) >= max_rows:
            continue
        toks = ln.split()
        if len(toks) < 3 or len(toks) > 12:
            continue
        trail = 0
        for t in reversed(toks):
            if _NUM.fullmatch(t):
                trail += 1
            else:
                break
        if trail >= 2 and any(re.match(r"^[A-Za-z]", t) for t in toks):
            label = " ".join(toks[: len(toks) - trail])
            rows.append([label] + toks[len(toks) - trail :])
    return rows


def first_line_title(text: str) -> str:
    for ln in re.split(r"[\r\n]+", text):
        ln = ln.strip()
        if len(ln) >= 5 and any(c.isalpha() for c in ln):
            return ln[:80]
    return ""


# --- rendering ----------------------------------------------------------------
_DOC_CACHE: dict[str, Any] = {}
_DOC_CACHE_ORDER: list[str] = []
_DOC_CACHE_MAX = 8


def _open_doc(corpus_dir: Path, doc_id: str) -> Any:
    import pypdfium2 as pdfium

    key = str(corpus_dir / doc_id)
    if key not in _DOC_CACHE:
        if len(_DOC_CACHE) >= _DOC_CACHE_MAX:
            old = _DOC_CACHE_ORDER.pop(0)
            _DOC_CACHE.pop(old, None).close()
        _DOC_CACHE[key] = pdfium.PdfDocument(key)
        _DOC_CACHE_ORDER.append(key)
    return _DOC_CACHE[key]


def close_docs() -> None:
    for key in list(_DOC_CACHE):
        _DOC_CACHE.pop(key, None).close()
        _DOC_CACHE_ORDER.remove(key)


def render_page_png(corpus_dir: Path, doc_id: str, page: int, dpi: int, max_side: int = 0) -> bytes:
    """Render one PDF page to PNG bytes at the given dpi (no longest-side cap
    by default - the sweep's det limit_side_len does the capping)."""
    doc = _open_doc(corpus_dir, doc_id)
    pg = doc[page - 1]
    try:
        scale = dpi / 72.0
        if max_side:
            longest = max(pg.get_width(), pg.get_height())
            if longest * scale > max_side:
                scale = max_side / longest
        bm = pg.render(scale=scale)
        img = bm.to_pil()
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()
    finally:
        pg.close()


# --- the born-digital selection -------------------------------------------------
def pick_born_digital(
    texts: dict[str, dict[int, str]], used: set[tuple[str, int]]
) -> list[tuple[str, int, str, str]]:
    """(doc_id, page, stratum, truth_text) picks: 15 pages per stratum,
    round-robin over the stratum's document list so the picks spread across
    files. Deterministic (no RNG)."""
    out: list[tuple[str, int, str, str]] = []
    for stratum, docs, qualifies in (
        (
            "prose",
            DOC_PROSE,
            lambda t: 2500 <= len(t) <= 9000 and ascii_ratio(t) >= 0.95,
        ),
        ("table", DOC_TABLE, lambda t: len(extract_table_rows(t)) >= 3),
        (
            "multicol",
            DOC_MULTICOL,
            lambda t: len(t) >= 3200 and ascii_ratio(t) >= 0.95,
        ),
        ("brochure", DOC_BROCHURE, lambda t: 250 <= len(t) <= 4000),
    ):
        picks: list[tuple[str, int, str]] = []
        cursor = {d: 1 for d in docs}
        while len(picks) < STRATUM_N:
            progress = False
            for d in docs:
                if len(picks) >= STRATUM_N:
                    break
                pages = texts.get(d) or {}
                n = len(pages)
                p = cursor[d]
                while p <= n:
                    t = pages[p]
                    cursor[d] = p + 1
                    if (d, p) not in used and qualifies(t):
                        picks.append((d, p, t))
                        used.add((d, p))
                        progress = True
                        break
                    p += 1
            if not progress:
                break
        if len(picks) < STRATUM_N:
            print(
                f"warning: stratum {stratum}: only {len(picks)}/{STRATUM_N} pages",
                file=sys.stderr,
            )
        out.extend((d, p, stratum, t) for d, p, t in picks)
    return out


# --- the gold subset -----------------------------------------------------------
def pick_gold(extraction_dev: Path) -> list[dict[str, Any]]:
    """The FOUND-BOTH rows de-duplicated per (doc_id, gold): 39 rows -> 35
    pages. Page = the row's first used evidence page; the row ids of every
    merged duplicate are kept for provenance."""
    lines = extraction_dev.read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    fb = [r for r in rows if r.get("class") == "FOUND-BOTH"]
    out: list[dict[str, Any]] = []
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for r in fb:
        doc_id = str(r["doc_id"])
        gold = r.get("gold")
        key = (doc_id, str(gold))
        if key not in by_key:
            ev = [p for p in (r.get("evidence_pages_used") or []) if isinstance(p, int) and p > 0]
            if not ev:
                continue
            g = r.get("gold")
            items = [str(x) for x in g] if isinstance(g, list) else [str(g)]
            by_key[key] = {
                "doc_id": doc_id,
                "page": int(ev[0]),
                "must_contain": items,
                "rows": [str(r["id"])],
            }
            out.append(by_key[key])
        else:
            by_key[key]["rows"].append(str(r["id"]))
    return out


# --- the scan keying (local vision relay, free; cached) --------------------------
def _clean_key_strings(items: list[str], gold: list[str]) -> list[str]:
    keep: list[str] = []
    for s in items:
        s = str(s or "").strip()
        if not (2 <= len(s) <= 60) or not any(c.isalnum() for c in s):
            continue
        if s.casefold() in {g.casefold() for g in gold}:
            continue
        if s.casefold() in {k.casefold() for k in keep}:
            continue
        keep.append(s)
    return keep


def _salient_from_transcript(text: str, gold: list[str], n: int = 5) -> list[str]:
    """Deterministic salient strings from a transcription: distinctive numbers
    (>= 3 chars) first, then short line fragments (4-40 chars with letters).
    These are VERBATIM substrings of the page text."""
    gold_cf = {g.casefold() for g in gold}
    out: list[str] = []
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?%?", text):
        s = m.group(0)
        if len(s) >= 3 and s.casefold() not in gold_cf and s not in out:
            out.append(s)
        if len(out) >= n:
            break
    for ln in re.split(r"[\r\n]+", text):
        if len(out) >= n:
            break
        ln = ln.strip()
        if 4 <= len(ln) <= 40 and any(c.isalpha() for c in ln) and ln not in out:
            out.append(ln)
    return out


def key_scan_pages(
    rows: list[dict[str, Any]],
    pngs: dict[str, bytes],
    cache: dict[str, Any],
    relay: Any | None,
    model: str,
    norm_gold: Any,
) -> None:
    """Attach must_contain (dev gold + relay-keyed title/salient) to each scan
    row. The relay call is per (doc_id, page), cached in ``cache`` (persisted
    to out/) so re-runs are offline. A relay string is kept only when RapidOCR
    (the current production params) corroborates >= 2 of them, or else the row
    keeps must_contain short (gold + title) and carries a key_note."""
    from rapidocr import RapidOCR

    eng = None
    try:
        eng = RapidOCR(
            params={
                "Global.use_cls": False,
                "Det.limit_side_len": 960,
                "Det.limit_type": "max",
                "EngineConfig.onnxruntime.intra_op_num_threads": 4,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            }
        )
    except Exception as exc:  # no rapidocr: key with the relay only
        print(f"warning: rapidocr unavailable for keying cross-check ({exc})", file=sys.stderr)

    for rec in rows:
        doc_id, page = rec["doc_id"], rec["page"]
        gold = list(rec.get("_gold") or [])
        ckey = f"{doc_id}::p{page}"
        entry = cache.get(ckey)
        # an empty, error-free entry (the old JSON-prompt era) is re-keyed
        if (
            entry is not None
            and not entry.get("error")
            and not (entry.get("title") or entry.get("transcript"))
        ):
            entry = None
        if entry is None:
            if relay is None:
                entry = {"error": "relay unavailable (--skip-keying)"}
            else:
                import PIL.Image  # noqa: N813

                png = pngs[ckey]
                im = PIL.Image.open(io.BytesIO(png))
                jbuf = io.BytesIO()
                im.convert("RGB").save(jbuf, "JPEG", quality=85)
                payload = {
                    "model": model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": KEYING_PROMPT},
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": "data:image/jpeg;base64,"
                                        + base64.b64encode(jbuf.getvalue()).decode()
                                    },
                                },
                            ],
                        }
                    ],
                    "max_tokens": 600,
                    "temperature": 0,
                }
                last_exc: Exception | None = None
                data = None
                for _attempt in range(3):  # the relay intermittently returns
                    try:  # empty content; retry before giving up
                        data = relay.post(payload)
                        break
                    except Exception as exc:
                        last_exc = exc
                msg = ((data or {}).get("choices") or [{}])[0].get("message") or {}
                content = str(msg.get("content") or "").strip()
                if content:
                    entry = {"transcript": content}
                else:
                    entry = {
                        "error": f"relay keying failed: {last_exc or 'empty content after 3 tries'}"
                    }
            if not entry.get("error"):  # failed keying is NOT cached: retry next run
                cache[ckey] = entry

        transcript = str(entry.get("transcript") or "")
        if transcript:
            title_lines = [ln.strip() for ln in re.split(r"[\r\n]+", transcript) if ln.strip()]
            relay_title = title_lines[0][:80] if title_lines else ""
            relay_salient = _salient_from_transcript(transcript, gold)
        else:  # the legacy cache shape (structured JSON prompt)
            relay_title = str(entry.get("title") or "").strip()[:80]
            salient_raw = entry.get("salient")
            relay_salient = _clean_key_strings(
                salient_raw if isinstance(salient_raw, list) else [], gold
            )
        if relay_title and relay_title.casefold() in {g.casefold() for g in gold}:
            relay_title = ""

        # cross-check against RapidOCR on the same 150-dpi PNG
        n_conf = 0
        n_checked = 0
        ocr_keyed = False
        ocr_text = ""
        if eng is not None:
            try:
                res = eng(pngs[ckey])
                ocr_text = "\n".join(res.txts or [])
                if entry.get("error"):
                    # the relay failed: fall back to the RapidOCR read of the
                    # SAME PNG (an independent pixel read, not the truth -
                    # flagged in key_note); its strings are verbatim, so no
                    # cross-check counting is possible/needed
                    ocr_keyed = True
                else:
                    ocr_norm = norm_gold(ocr_text)
                    for s in [relay_title] + relay_salient:
                        ns = norm_gold(s)
                        if ns:
                            n_checked += 1
                            if ns in ocr_norm:
                                n_conf += 1
            except Exception as exc:
                print(f"warning: rapidocr cross-check failed for {ckey}: {exc}", file=sys.stderr)

        if ocr_keyed:
            ocr_lines = [ln.strip() for ln in ocr_text.splitlines() if ln.strip()]
            relay_title = ocr_lines[0][:80] if ocr_lines else ""
            if relay_title and relay_title.casefold() in {g.casefold() for g in gold}:
                relay_title = ""
            relay_salient = _salient_from_transcript(ocr_text, gold)

        kept = list(gold)
        if relay_title:
            kept.append(relay_title)
        low_conf = eng is not None and n_checked >= 2 and n_conf < 2
        if not low_conf:
            kept.extend(relay_salient[: 5 - (1 if relay_title else 0)])
        note = ""
        if entry.get("error") and ocr_keyed:
            note = (
                f"relay keying failed ({entry['error']}); keyed from the RapidOCR read of "
                "the same PNG instead (an independent pixel read, not the truth)"
            )
        elif entry.get("error"):
            note = f"keying failed: {entry['error']}; must_contain = dev gold strings only"
        elif low_conf:
            note = (
                f"low keying confidence: RapidOCR corroborated {n_conf}/{n_checked} relay "
                "strings; must_contain kept short (dev gold + title only)"
            )
        elif eng is None:
            note = "keyed by the local relay only (no RapidOCR cross-check in this run)"
        rec["must_contain"] = kept
        rec["key_note"] = note
        rec["key_detail"] = {
            "relay_title": relay_title,
            "relay_salient": relay_salient,
            "rapidocr_corroborated": n_conf,
            "rapidocr_checked": n_checked,
        }
        rec["truth_source"] = (
            "dev gold strings + local vision relay keying (Qwen, free; "
            "cross-checked against RapidOCR)"
            if not note
            else "dev gold strings (relay keying degraded - see key_note)"
        )


# --- the synthetic subset --------------------------------------------------------
def _transform(name: str, img: Any) -> Any:
    from PIL import Image, ImageFilter, ImageOps

    if name == "rotate90":
        return img.rotate(90, expand=True)
    if name == "rotate180":
        return img.rotate(180, expand=True)
    if name == "skew2":
        return img.rotate(2, expand=True, resample=Image.BICUBIC, fillcolor=(255, 255, 255))
    if name == "invert":
        return ImageOps.invert(img.convert("L")).convert("RGB")
    if name == "jpeg35_blur":
        w, h = img.size
        small = img.resize((max(8, w // 2), max(8, h // 2)), Image.BILINEAR)
        back = small.resize((w, h), Image.BILINEAR)
        back = back.filter(ImageFilter.GaussianBlur(1.5))
        buf = io.BytesIO()
        back.convert("RGB").save(buf, "JPEG", quality=35)
        return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    raise ValueError(f"unknown transform {name}")


def _render_taglish(lines: list[str], font_path: str, size: int = 40) -> Any:
    from PIL import Image, ImageDraw, ImageFont

    w, h = 1240, 1754  # US letter at 150 dpi
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(font_path, size)
    except OSError:
        font = ImageFont.load_default()
    y = 120
    for ln in lines:
        d.text((90, y), ln, fill="black", font=font)
        y += 90
    return img


def build_synthetic(
    born_digital: list[dict[str, Any]],
    corpus_dir: Path,
    png_dir: Path,
    font_path: str,
) -> list[dict[str, Any]]:
    """20 degraded pages: 15 PIL transforms of 10 born-digital source pages
    (5 rotate / 5 invert / 5 jpeg35_blur) + 5 Taglish/currency renders.
    Truth for the transforms = the source page's native text (the transform
    must not change what is written)."""
    from PIL import Image  # noqa: N813

    # one source per document, for diversity (first born-digital page per doc)
    sources: list[dict[str, Any]] = []
    seen_docs: set[str] = set()
    for rec in born_digital:
        if rec["doc_id"] not in seen_docs:
            seen_docs.add(rec["doc_id"])
            sources.append(rec)
        if len(sources) >= 10:
            break
    if len(sources) < 10:
        print(
            f"warning: only {len(sources)} distinct source docs for the synthetic subset",
            file=sys.stderr,
        )

    plan: list[tuple[str, int]] = [
        ("rotate90", 0),
        ("rotate180", 1),
        ("skew2", 2),
        ("rotate90", 3),
        ("skew2", 4),
        ("invert", 5),
        ("invert", 6),
        ("invert", 7),
        ("invert", 8),
        ("invert", 9),
        ("jpeg35_blur", 0),
        ("jpeg35_blur", 1),
        ("jpeg35_blur", 2),
        ("jpeg35_blur", 3),
        ("jpeg35_blur", 4),
    ]
    out: list[dict[str, Any]] = []
    for i, (name, si) in enumerate(plan, start=1):
        src = sources[si % len(sources)]
        png = render_page_png(corpus_dir, src["doc_id"], src["page"], 150)
        img = _transform(name, Image.open(io.BytesIO(png)).convert("RGB"))
        out_path = png_dir / "synthetic" / f"syn-{name}-{i:02d}.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "PNG")
        # must_contain: the source title + the first two multi-digit numbers
        nums: list[str] = []
        for m in re.finditer(r"\d[\d,]*\d", src["truth_text"]):
            if m.group(0) not in nums:
                nums.append(m.group(0))
            if len(nums) >= 2:
                break
        title = str(src.get("_title") or "")
        out.append(
            {
                "id": f"syn-{name}-{i:02d}",
                "doc_id": src["doc_id"],
                "page": 0,
                "subset": "synthetic",
                "transform": name,
                "truth_source": (
                    f"synthetic PIL: {name} of {src['doc_id']} p.{src['page']} "
                    "(truth = the source page's native pypdfium2 text)"
                ),
                "truth_text": src["truth_text"],
                "must_contain": ([title] + nums) if title else nums,
                "table_rows": [],
                "png": f"synthetic/syn-{name}-{i:02d}.png",
                "source": {"doc_id": src["doc_id"], "page": src["page"]},
            }
        )
    for i in range(len(TAGLISH_GLYPHS)):
        lines = TAGLISH_GLYPHS[i]
        img = _render_taglish(lines, font_path)
        out_path = png_dir / "synthetic" / f"syn-taglish-{i + 1:02d}.png"
        img.save(out_path, "PNG")
        out.append(
            {
                "id": f"syn-taglish-{i + 1:02d}",
                "doc_id": "synthetic",
                "page": 0,
                "subset": "synthetic",
                "transform": "taglish",
                "truth_source": "synthetic PIL text (exact render; Taglish + currency symbols)",
                "truth_text": "\n".join(TAGLISH_PAGES[i]),
                "must_contain": TAGLISH_MUST_CONTAIN[i],
                "table_rows": [],
                "png": f"synthetic/syn-taglish-{i + 1:02d}.png",
            }
        )
    return out


# --- the main build ----------------------------------------------------------------
def build(
    corpus_dir: Path,
    extraction_dev: Path,
    out_dir: Path,
    jsonl_out: Path,
    relay: Any | None,
    model: str,
    font_path: str,
    key_cache: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import pypdfium2 as pdfium  # noqa: F401

    bee = load_extraction_module()
    norm_gold = bee.norm_gold

    png_dir = out_dir / "ocr_pages_pngs"
    pdf_png_dir = png_dir / "pdf"
    pdf_png_dir.mkdir(parents=True, exist_ok=True)

    # 1) profile the native text of every corpus page (cached in memory)
    print(f"profiling native text in {corpus_dir}", file=sys.stderr)
    texts: dict[str, dict[int, str]] = {}
    n_pages = 0
    for p in sorted(corpus_dir.glob("*.pdf")):
        doc = pdfium.PdfDocument(str(p))
        try:
            pages: dict[int, str] = {}
            for i in range(len(doc)):
                try:
                    pages[i + 1] = doc[i].get_textpage().get_text_range() or ""
                except Exception:
                    pages[i + 1] = ""
            texts[p.name] = pages
            n_pages += len(pages)
        finally:
            doc.close()
    print(f"  {len(texts)} PDFs, {n_pages} pages", file=sys.stderr)

    records: list[dict[str, Any]] = []
    used: set[tuple[str, int]] = set()

    # 2) born-digital (60)
    bd = pick_born_digital(texts, used)
    bd_records: list[dict[str, Any]] = []
    for doc_id, page, stratum, text in bd:
        title = first_line_title(text)
        rec = {
            "id": f"bd-{stratum}-{doc_id[:8]}-p{page:03d}",
            "doc_id": doc_id,
            "page": page,
            "subset": "born-digital",
            "transform": "",
            "truth_source": "native pypdfium2 text (born-digital)",
            "truth_text": text,
            "must_contain": [title] if title else [],
            "table_rows": extract_table_rows(text),
        }
        rec["_title"] = title  # internal, stripped before writing
        bd_records.append(rec)
        records.append(rec)
    print(f"born-digital: {len(bd_records)} pages", file=sys.stderr)

    # 3) gold-evidence (35 rows, de-duplicated per (doc_id, gold); two rows can
    #    share a page - the id gets a -b/-c suffix to stay unique)
    gold = pick_gold(extraction_dev)
    page_uses: dict[tuple[str, int], int] = {}
    for rec in gold:
        uses = page_uses.get((rec["doc_id"], rec["page"]), 0)
        page_uses[(rec["doc_id"], rec["page"])] = uses + 1
        suffix = "" if uses == 0 else chr(ord("a") + uses)
        rec = {
            "id": f"gold-{rec['doc_id'][:8]}-p{rec['page']:03d}{suffix}",
            "doc_id": rec["doc_id"],
            "page": rec["page"],
            "subset": "gold",
            "transform": "",
            "truth_source": f"extraction-dev FOUND-BOTH gold (rows: {', '.join(rec['rows'])})",
            "truth_text": "",
            "must_contain": rec["must_contain"],
            "table_rows": [],
        }
        records.append(rec)
    print(f"gold: {len(gold)} pages", file=sys.stderr)

    # 4) real scans (30) - render 150 dpi for keying, then both dpis for the bench
    scan: list[dict[str, Any]] = []
    pngs_150: dict[str, bytes] = {}
    for doc_id, page, golds in SCAN_PAGES:
        ckey = f"{doc_id}::p{page}"
        if ckey not in pngs_150:
            pngs_150[ckey] = render_page_png(corpus_dir, doc_id, page, 150)
        scan.append({"doc_id": doc_id, "page": page, "_gold": list(golds)})
    print(f"scan: {len(scan)} pages; keying with the local relay (free)...", file=sys.stderr)
    key_scan_pages(scan, pngs_150, key_cache, relay, model, norm_gold)
    for rec in scan:
        records.append(
            {
                "id": f"scan-{rec['doc_id'][:8]}-p{rec['page']:03d}",
                "doc_id": rec["doc_id"],
                "page": rec["page"],
                "subset": "scan",
                "transform": "",
                "truth_source": rec.pop("truth_source"),
                "truth_text": "",
                "must_contain": rec["must_contain"],
                "table_rows": [],
                "key_note": rec.get("key_note", ""),
                "key_detail": rec.get("key_detail"),
            }
        )

    # 5) synthetic degraded (20)
    syn = build_synthetic(bd_records, corpus_dir, png_dir, font_path)
    records.extend(syn)
    print(f"synthetic: {len(syn)} pages", file=sys.stderr)

    # 6) pre-render the PDF-backed pages at both dpis (the spec's 150/200 dpi)
    pdf_keys = {
        (r["doc_id"], r["page"]) for r in records if r["subset"] in ("born-digital", "gold", "scan")
    }
    print(f"rendering {len(pdf_keys)} pages x {len(DPIS)} dpi to {pdf_png_dir}", file=sys.stderr)
    for doc_id, page in sorted(pdf_keys):
        stem = Path(doc_id).stem[:40]
        for dpi in DPIS:
            out_path = pdf_png_dir / f"{stem}-p{page:03d}-{dpi}.png"
            if not out_path.exists():
                out_path.write_bytes(render_page_png(corpus_dir, doc_id, page, dpi))

    # 7) write the jsonl (strip internal fields)
    final: list[dict[str, Any]] = []
    for r in records:
        r.pop("_gold", None)
        r.pop("_title", None)
        final.append(r)
    jsonl_out.parent.mkdir(parents=True, exist_ok=True)
    with jsonl_out.open("w", encoding="utf-8") as fh:
        for r in final:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    counts = {s: sum(1 for r in final if r["subset"] == s) for s in SUBSET_ORDER}
    build_meta = {
        "corpus_dir": str(corpus_dir),
        "extraction_dev": str(extraction_dev),
        "n_records": len(final),
        "counts": counts,
        "png_dir": str(png_dir),
    }
    return final, build_meta


def parse_args(argv: Any = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="make_ocr_pages",
        description="build eval/mmlongdoc/ocr_pages.jsonl (ticket 303, free)",
    )
    ap.add_argument("--corpus-dir", type=Path, default=DEFAULT_CORPUS_DIR)
    ap.add_argument("--extraction-dev", type=Path, default=DEFAULT_EXTRACTION_DEV)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--jsonl-out", type=Path, default=DEFAULT_JSONL_OUT)
    ap.add_argument(
        "--font", default=DEFAULT_FONT, help="TTF with U+20B1/U+00D7/U+00B1 (DejaVu Sans)"
    )
    ap.add_argument("--relay", default=DEFAULT_RELAY, help="local vision relay base URL")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument(
        "--skip-keying",
        action="store_true",
        help="no relay at all: scan must_contain = dev gold strings only",
    )
    ap.add_argument("--force-keying", action="store_true", help="ignore the keying cache")
    return ap.parse_args(argv)


def main(argv: Any = None) -> int:
    args = parse_args(argv)
    if not args.corpus_dir.is_dir():
        print(f"corpus dir not found: {args.corpus_dir}", file=sys.stderr)
        return 2
    if not args.extraction_dev.is_file():
        print(f"extraction-dev jsonl not found: {args.extraction_dev}", file=sys.stderr)
        return 2

    key_path = args.out_dir / "ocr_pages_keycache.json"
    key_cache: dict[str, Any] = {}
    if key_path.is_file() and not args.force_keying:
        try:
            key_cache = json.loads(key_path.read_text(encoding="utf-8"))
        except ValueError:
            key_cache = {}

    relay = None
    if not args.skip_keying:
        try:
            sys.path.insert(0, str(SCRIPTS))
            import judge_eval  # noqa: PLC0415
            import sufficiency_eval  # noqa: PLC0415

            relay = sufficiency_eval.Relay(
                args.relay, judge_eval.read_key(), args.model, timeout=180
            )
        except Exception as exc:
            print(
                f"warning: relay unavailable ({exc}); scan must_contain = dev gold strings only",
                file=sys.stderr,
            )

    t0 = time.time()
    records, meta = build(
        args.corpus_dir,
        args.extraction_dev,
        args.out_dir,
        args.jsonl_out,
        relay,
        args.model,
        args.font,
        key_cache,
    )
    args.out_dir.mkdir(parents=True, exist_ok=True)
    key_path.write_text(json.dumps(key_cache, ensure_ascii=False, indent=1), encoding="utf-8")

    counts = {s: sum(1 for r in records if r["subset"] == s) for s in SUBSET_ORDER}
    print(f"wrote {args.jsonl_out} ({len(records)} rows)", file=sys.stderr)
    for s in SUBSET_ORDER:
        print(f"  {s}: {counts.get(s, 0)}", file=sys.stderr)
    print(f"PNGs under {meta['png_dir']}", file=sys.stderr)
    print(f"elapsed {time.time() - t0:.0f}s", file=sys.stderr)
    # the schema the bench harness + tests validate
    for r in records[:1]:
        for k in REQUIRED_KEYS:
            assert k in r, f"missing key {k}"
    return 0


if __name__ == "__main__":
    sys.exit(main())
