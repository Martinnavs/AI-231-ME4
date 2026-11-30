"""Free page-level OCR sweep harness (ticket 303 / OCR O-3).

Runs a config matrix - engine (rapidocr | tesseract), dpi, det
limit_side_len, Det.limit_type, Global.return_word_box - over
eval/mmlongdoc/ocr_pages.jsonl and reports, per config:

  CER (strict; plus CER-F with typographic folding and CER-UF with
  order-free character multisets as diagnostics), WER (vs the native
  pypdfium2 truth on born-digital + synthetic transform pages), number
  recall, gold-string recall (the ticket-275 normaliser from
  scripts/bench_mmlongdoc_extraction.py, reused, not
  reimplemented), table-row score (every cell of a native row on ONE OCR
  line), glued-token rate, seconds/page (p50/p90), peak RSS;

plus a composite quality score, the Pareto front (quality vs p90), and a
Pi 4 projection (laptop s/page x 4, the review's per-core gap assumption;
x 6 sensitivity).

Everything is free and offline: the venv's RapidOCR models (PP-OCRv6 small
is what rapidocr 3.10.0 ships with in this venv - tiny/medium and
en_PP-OCRv5_rec_mobile are NOT downloadable offline and are reported as
unavailable), the tesseract binary when present, and the local page set.
Outputs go under out/ (never committed): ocr_pages_sweep.json + .md.

Run from the repo root (the venv with rapidocr + pypdfium2):

  cd <worktree>
  PYTHONPATH=$PWD/src:$PWD/pipeline/src /path/to/.venv/bin/python \
      scripts/bench_ocr_pages.py --dpi 150,200 --limit-side-len 736,960,1280 \
      --word-box off,on --threads 4
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# scripts/ on the path so the ticket-275 normaliser imports (same convention
# as the ticket-275 tests)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench_mmlongdoc_extraction as bee  # noqa: E402  (norm_gold / gold_in_text / norm_numbers)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PAGES = REPO_ROOT / "eval" / "mmlongdoc" / "ocr_pages.jsonl"
DEFAULT_CORPUS_DIR = Path(
    "/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/out/mmlongdoc/corpus25/corpus"
)
DEFAULT_OUT_DIR = REPO_ROOT / "out" / "mmlongdoc"
DEFAULT_PNG_DIR = DEFAULT_OUT_DIR / "ocr_pages_pngs"

CER_MAX_CHARS = 4000  # texts are truncated to this before the banded edit distance
CER_BAND_FRAC = 0.20  # band = 20% of the truncated length (saturation -> CER 1.0)

# the composite quality weights (documented in the report):
QUALITY_WEIGHTS = {
    "gold_recall": 0.30,
    "number_recall": 0.25,
    "one_minus_cer": 0.20,
    "one_minus_wer": 0.10,
    "table_row_score": 0.15,
}

PI_SCALE = (4.0, 6.0)  # the review's laptop -> Pi 4 per-core gap assumption (range)


# --- pure metrics (unit-tested; no engine imports) ------------------------------
def norm_ws(s: str) -> str:
    """Collapse whitespace (the CER/WER comparison normalisation)."""
    return re.sub(r"\s+", " ", s or "").strip()


# typographic folds: pypdfium2's native text and the OCR's ASCII output
# systematically differ on these (superscript digits, curly quotes, en/em
# dashes, non-breaking spaces); the downstream lane treats them as identical
_CHAR_FOLD = str.maketrans(
    {
        "\u00b2": "2",
        "\u00b3": "3",
        "\u2070": "0",
        "\u2071": "1",
        "\u2074": "4",
        "\u2075": "5",
        "\u2076": "6",
        "\u2077": "7",
        "\u2078": "8",
        "\u2079": "9",
        "\u207a": "+",
        "\u207b": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
        "\u2007": " ",
        "\u2009": " ",
        "\u202f": " ",
    }
)


def fold_chars(s: str) -> str:
    """Fold typographic variants to ASCII (see _CHAR_FOLD)."""
    return (s or "").translate(_CHAR_FOLD)


def _banded_edit_distance_py(a: str, b: str, o: int, inf: int) -> int:
    """Pure-Python banded Levenshtein (fallback when numpy is absent)."""
    la, lb = len(a), len(b)
    prev = [inf] * (2 * o + 1)
    for i in range(0, la + 1):
        new = [inf] * (2 * o + 1)
        jlo = max(0, i - o)
        jhi = min(lb, i + o)
        for j in range(jlo, jhi + 1):
            k = j - (i - o)
            if i == 0:
                new[k] = j
                continue
            if j == 0:
                new[k] = i
                continue
            cost = 0 if a[i - 1] == b[j - 1] else 1
            # dp[i-1][j] sits at index k+1 of the previous row's band
            up = prev[k + 1] + 1 if k + 1 <= 2 * o else inf
            left = new[k - 1] + 1 if k - 1 >= 0 else inf
            diag = prev[k] + cost
            new[k] = min(up, left, diag)
        prev = new
    k_final = lb - (la - o)
    if 0 <= k_final <= 2 * o:
        return prev[k_final]
    return inf  # band saturated


def _edit_distance_myers(a: str, b: str) -> int:
    """Exact Levenshtein distance (insert/delete/substitute, cost 1) by
    Myers' 1999 bit-parallel algorithm on Python big ints: O(len(a) *
    len(b) / wordsize). For 4k-char page texts this is ~10-20x faster
    than the pure-Python banded DP below, with the EXACT distance (no
    band, no saturation). Bit j of each mask is set iff b[j] == that
    char; a is walked as scalars."""
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    masks: dict[int, int] = {}
    for j, ch in enumerate(b):
        c = ord(ch)
        masks[c] = masks.get(c, 0) | (1 << j)
    all_ones = (1 << lb) - 1
    top = 1 << (lb - 1)
    Pv = all_ones
    Mv = 0
    score = lb
    for ch in a:
        Eq = masks.get(ord(ch), 0)
        Xv = Eq | Mv
        Xh = (((Eq & Pv) + Pv) ^ Pv) | Eq
        Ph = Mv | ~(Xh | Pv)
        Mh = Pv & Xh
        if Ph & top:
            score += 1
        if Mh & top:
            score -= 1
        Ph = ((Ph & all_ones) << 1) | 1
        Mh = (Mh << 1) & all_ones
        Pv = (Mh | ~(Xv | Ph)) & all_ones
        Mv = Ph & Xv
    return score


def _banded_edit_distance(a: str, b: str, band: int) -> int:
    """Edit distance for the CER. Exact, via Myers' bit-parallel algorithm
    (``band`` is kept for API compatibility with the tests and is ignored -
    the old pure-Python banded DP, kept as _banded_edit_distance_py, is the
    slow path that this replaced)."""
    if a == b:
        return 0
    return _edit_distance_myers(a, b)


def cer(
    hyp: str,
    ref: str,
    max_chars: int = CER_MAX_CHARS,
    band_frac: float = CER_BAND_FRAC,
    fold: bool = False,
    order_free: bool = False,
) -> float:
    """Character error rate = edit distance / len(ref), whitespace-normalised,
    texts truncated to ``max_chars``. Default is the strict, order-sensitive
    spec metric. ``fold=True`` also folds typographic variants (superscript
    digits, curly quotes, dashes, non-breaking spaces) - pypdfium2 native text
    and OCR output differ on these systematically. ``order_free=True`` uses
    the character multisets, so multi-column pages (PDF content-stream order
    != visual reading order) do not saturate the metric. The distance is
    EXACT (Myers' bit-parallel algorithm), so CER = min(1, d / len(ref))."""
    a = norm_ws(fold_chars(hyp) if fold else hyp)[:max_chars]
    b = norm_ws(fold_chars(ref) if fold else ref)[:max_chars]
    if not b:
        return 0.0
    if order_free:
        # exact edit distance between the SORTED strings: the common
        # character multiset aligns in order (both sorted), so the distance
        # is max(insertions, deletions) - O(n), no DP needed
        from collections import Counter

        ca, cb = Counter(a), Counter(b)
        surplus = sum((ca - cb).values())
        deficit = sum((cb - ca).values())
        return min(1.0, max(surplus, deficit) / len(b))
    band = max(64, int(max_chars * band_frac))
    d = _banded_edit_distance(a, b, band)
    # _banded_edit_distance is exact (Myers): no saturation case
    return min(1.0, d / len(b))


def wer(hyp: str, ref: str) -> float:
    """Word error rate = token edit distance / len(ref tokens),
    whitespace-normalised (full DP; page text is a few thousand chars)."""
    a = norm_ws(hyp).split()
    b = norm_ws(ref).split()
    if not b:
        return 0.0
    if a == b:
        return 0.0
    la, lb = len(a), len(b)
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        new = [i] + [0] * lb
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            new[j] = min(prev[j] + 1, new[j - 1] + 1, prev[j - 1] + cost)
        prev = new
    return min(1.0, prev[lb] / lb)


def number_recall(ref: str, hyp: str) -> float | None:
    """Share of the ref's numeric tokens (thousands separators dropped - the
    ticket-275 norm_numbers) that the hyp reproduces. None when the ref has
    no numbers (undefined)."""
    rnums = bee.norm_numbers(ref)
    if not rnums:
        return None
    hnums = bee.norm_numbers(hyp)
    return len(rnums & hnums) / len(rnums)


_PURE_NUM_RE = re.compile(r"^[\d,]+(\.\d+)?$")


def gold_item_found(item: str, text: str) -> bool:
    """One must_contain string vs the OCR text, with the ticket-275 matcher:
    a pure-number item matches by EXACT number (separators dropped), any
    other item by the normalised substring (case, '$'/','/'%', 'and',
    fiscal/FY, whitespace packed)."""
    if _PURE_NUM_RE.match(str(item or "").strip()):
        found, _how = bee.gold_in_text(item, "Float", text)
        return bool(found)
    found, _how = bee.gold_in_text(item, "Str", text)
    return bool(found)


def gold_recall(must_contain: list[str], text: str) -> tuple[int, int]:
    """(found, total) over the must_contain strings."""
    total = len(must_contain)
    if total == 0:
        return 0, 0
    found = sum(1 for s in must_contain if gold_item_found(s, text))
    return found, total


_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_CAMEL_RE = re.compile(r"[a-z][A-Z]")


def glue_tokens(text: str) -> list[str]:
    """Glued tokens: camel-case joins (>= 8 chars, a lowercase->uppercase
    transition: 'MakingSenseOf') or long lowercase runs (>= 18 letters:
    'issignificantlyworse') - the ticket-274/Fable finding-0.4 classes."""
    toks = _WORD_RE.findall(text or "")
    return [
        t
        for t in toks
        if (len(t) >= 8 and _CAMEL_RE.search(t)) or (len(t) >= 18 and t.isalpha() and t.islower())
    ]


def glue_rate(text: str) -> float:
    """Glued tokens / total word tokens (0.0 on empty text)."""
    toks = _WORD_RE.findall(text or "")
    if not toks:
        return 0.0
    return len(glue_tokens(text)) / len(toks)


def table_row_score(table_rows: list[list[str]], ocr_lines: list[str]) -> float | None:
    """Share of the reference table rows whose EVERY cell (normalised) sits on
    ONE OCR line. None when the page has no reference rows."""
    rows = [r for r in table_rows if any(str(c).strip() for c in r)]
    if not rows:
        return None
    norm_lines = [bee.norm_gold(line) for line in ocr_lines]
    ok = 0
    for row in rows:
        cells = [bee.norm_gold(c) for c in row if str(c).strip()]
        if any(all(c in nl for c in cells) for nl in norm_lines):
            ok += 1
    return ok / len(rows)


def composite_quality(metrics: dict[str, Any]) -> float:
    """The composite quality score: the weighted mean of the quality terms
    (each the mean over the rows where it is defined; an all-undefined term
    contributes 0). All inputs are the config's aggregate metrics."""
    q = 0.0
    q += QUALITY_WEIGHTS["gold_recall"] * float(metrics.get("gold_recall") or 0.0)
    nr = metrics.get("number_recall")
    q += QUALITY_WEIGHTS["number_recall"] * (float(nr) if nr is not None else 0.0)
    cer_v = metrics.get("cer")
    q += QUALITY_WEIGHTS["one_minus_cer"] * (1.0 - float(cer_v) if cer_v is not None else 0.0)
    wer_v = metrics.get("wer")
    q += QUALITY_WEIGHTS["one_minus_wer"] * (1.0 - float(wer_v) if wer_v is not None else 0.0)
    trs = metrics.get("table_row_score")
    q += QUALITY_WEIGHTS["table_row_score"] * (float(trs) if trs is not None else 0.0)
    return round(q, 4)


# --- config ------------------------------------------------------------------
def config_id(cfg: dict[str, Any]) -> str:
    wb = "wb" if cfg.get("return_word_box") else "noWb"
    return f"{cfg['engine']}-dpi{cfg['dpi']}-lim{cfg['limit_side_len']}{cfg['limit_type']}-{wb}"


def build_matrix(
    engines: list[str],
    dpis: list[int],
    limit_side_lens: list[int],
    limit_type: str,
    word_boxes: list[bool],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for engine in engines:
        for dpi in dpis:
            for lim in limit_side_lens:
                for wb in word_boxes:
                    out.append(
                        {
                            "engine": engine,
                            "dpi": dpi,
                            "limit_side_len": lim,
                            "limit_type": limit_type,
                            "return_word_box": wb,
                        }
                    )
    return out


# --- engines (lazy imports: the metrics above need none of these) ---------------
_ENGINE_CACHE: dict[tuple, Any] = {}


def build_rapidocr_engine(cfg: dict[str, Any], threads: int) -> Any:
    """One RapidOCR per (limit_side_len, limit_type, return_word_box, threads)
    - the model is the venv default (PP-OCRv6 small in rapidocr 3.10.0)."""
    from rapidocr import RapidOCR  # noqa: PLC0415

    key = (
        cfg["limit_side_len"],
        cfg["limit_type"],
        bool(cfg["return_word_box"]),
        threads,
        cfg.get("det_model"),
        cfg.get("rec_model"),
    )
    if key not in _ENGINE_CACHE:
        params: dict[str, Any] = {
            "Global.use_cls": False,
            "Det.limit_side_len": cfg["limit_side_len"],
            "Det.limit_type": cfg["limit_type"],
            "Global.return_word_box": bool(cfg["return_word_box"]),
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        if cfg.get("det_model"):
            params["Det.model_path"] = str(cfg["det_model"])
        if cfg.get("rec_model"):
            params["Rec.model_path"] = str(cfg["rec_model"])
        _ENGINE_CACHE[key] = RapidOCR(params=params)
    return _ENGINE_CACHE[key]


def run_rapidocr(engine: Any, png: bytes) -> list[str]:
    res = engine(png)
    return [str(t) for t in (res.txts or [])]


def run_tesseract(png: bytes) -> list[str]:
    """tesseract 5 (PSM 3, auto): the word-level output keeps spaces."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fh:
        fh.write(png)
        tmp = fh.name
    try:
        proc = subprocess.run(
            ["tesseract", tmp, "-", "--psm", "3"],
            capture_output=True,
            timeout=300,
            check=False,
        )
        text = proc.stdout.decode("utf-8", "replace")
    finally:
        Path(tmp).unlink(missing_ok=True)
    return [ln for ln in text.splitlines() if ln.strip()]


# --- page images ----------------------------------------------------------------
def page_png(
    row: dict[str, Any],
    cfg: dict[str, Any],
    png_dir: Path,
    corpus_dir: Path,
    render_cache: dict[str, bytes],
) -> bytes | None:
    """The page PNG for the config: the generator's pre-render (150/200 dpi)
    when present, else an on-the-fly render from the corpus PDF. Synthetic
    rows are fixed 150-dpi PNGs (the transform was applied at 150 dpi; the
    config dpi does not apply to them)."""
    if row.get("png"):
        p = png_dir / str(row["png"])
        return p.read_bytes() if p.is_file() else None
    dpi = cfg["dpi"]
    stem = Path(str(row["doc_id"])).stem[:40]
    key = f"{stem}-p{int(row['page']):03d}-{dpi}.png"
    p = png_dir / "pdf" / key
    if p.is_file():
        return p.read_bytes()
    ckey = f"{row['doc_id']}::p{row['page']}::{dpi}"
    if ckey in render_cache:
        return render_cache[ckey]
    pdf_path = corpus_dir / str(row["doc_id"])
    if not pdf_path.is_file():
        return None
    import pypdfium2 as pdfium  # noqa: PLC0415

    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        pg = doc[int(row["page"]) - 1]
        try:
            img = pg.render(scale=dpi / 72.0).to_pil()
            import io as _io

            buf = _io.BytesIO()
            img.save(buf, "PNG")
            data = buf.getvalue()
        finally:
            pg.close()
    finally:
        doc.close()
    render_cache[ckey] = data
    return data


# --- the per-config sweep ---------------------------------------------------------
def sweep_config(
    cfg: dict[str, Any],
    rows: list[dict[str, Any]],
    png_dir: Path,
    corpus_dir: Path,
    threads: int,
    progress: bool = True,
) -> dict[str, Any]:
    """Run one config over every page row and aggregate the metrics."""
    tesseract_ok = shutil.which("tesseract") is not None
    if cfg["engine"] == "tesseract" and not tesseract_ok:
        return {"config": cfg, "skipped": "tesseract binary not found", "metrics": None}
    engine = None
    if cfg["engine"] == "rapidocr":
        try:
            engine = build_rapidocr_engine(cfg, threads)
        except Exception as exc:
            return {"config": cfg, "skipped": f"rapidocr unavailable: {exc}", "metrics": None}

    per_page: list[dict[str, Any]] = []
    times: list[float] = []
    cer_vals: list[float] = []
    cer_f_vals: list[float] = []
    cer_uf_vals: list[float] = []
    wer_vals: list[float] = []
    num_vals: list[float] = []
    trs_vals: list[float] = []
    glue_vals: list[float] = []
    gold_found = 0
    gold_total = 0
    n_errors = 0
    render_cache: dict[str, bytes] = {}

    for i, row in enumerate(rows):
        png = page_png(row, cfg, png_dir, corpus_dir, render_cache)
        rec: dict[str, Any] = {
            "id": row["id"],
            "subset": row["subset"],
            "transform": row.get("transform", ""),
        }
        if png is None:
            rec["error"] = "page image missing"
            n_errors += 1
            per_page.append(rec)
            continue
        t0 = time.perf_counter()
        try:
            lines = run_rapidocr(engine, png) if cfg["engine"] == "rapidocr" else run_tesseract(png)
        except Exception as exc:
            dt = time.perf_counter() - t0
            rec["error"] = f"engine failed: {exc}"
            rec["s"] = round(dt, 3)
            n_errors += 1
            per_page.append(rec)
            continue
        dt = time.perf_counter() - t0
        text = "\n".join(lines)
        times.append(dt)
        rec["s"] = round(dt, 3)
        rec["ocr_chars"] = len(text)
        rec["n_lines"] = len(lines)

        truth = str(row.get("truth_text") or "")
        if truth:
            c = cer(text, truth)
            cf = cer(text, truth, fold=True)
            cuf = cer(text, truth, fold=True, order_free=True)
            w = wer(text, truth)
            nr = number_recall(truth, text)
            rec["cer"], rec["cer_f"], rec["cer_uf"] = c, cf, cuf
            cer_vals.append(c)
            cer_f_vals.append(cf)
            cer_uf_vals.append(cuf)
            wer_vals.append(w)
            if nr is not None:
                num_vals.append(nr)
        trs = table_row_score(row.get("table_rows") or [], lines)
        if trs is not None:
            rec["table_row_score"] = trs
            trs_vals.append(trs)
        f, t = gold_recall(row.get("must_contain") or [], text)
        if t:
            rec["gold_found"], rec["gold_total"] = f, t
            gold_found += f
            gold_total += t
        if text:
            g = glue_rate(text)
            rec["glue_rate"] = g
            glue_vals.append(g)
        per_page.append(rec)
        if progress and (i + 1) % 20 == 0:
            print(f"  [{i + 1}/{len(rows)}] {config_id(cfg)}", file=sys.stderr)

    import resource  # noqa: PLC0415

    metrics: dict[str, Any] = {
        "n_pages": len(rows) - n_errors,
        "n_errors": n_errors,
        "cer": round(statistics.fmean(cer_vals), 4) if cer_vals else None,
        "cer_f": round(statistics.fmean(cer_f_vals), 4) if cer_f_vals else None,
        "cer_uf": round(statistics.fmean(cer_uf_vals), 4) if cer_uf_vals else None,
        "n_cer": len(cer_vals),
        "wer": round(statistics.fmean(wer_vals), 4) if wer_vals else None,
        "number_recall": round(statistics.fmean(num_vals), 4) if num_vals else None,
        "n_numbers": len(num_vals),
        "gold_recall": round(gold_found / gold_total, 4) if gold_total else None,
        "gold_strings": f"{gold_found}/{gold_total}",
        "table_row_score": round(statistics.fmean(trs_vals), 4) if trs_vals else None,
        "n_table_rows_pages": len(trs_vals),
        "glue_rate": round(statistics.fmean(glue_vals), 4) if glue_vals else None,
        "s_page_p50": round(statistics.median(times), 2) if times else None,
        "s_page_p90": (
            round(statistics.quantiles(times, n=10)[8], 2)
            if len(times) >= 10
            else round(max(times), 2)
            if times
            else None
        ),
        "s_page_mean": round(statistics.fmean(times), 2) if times else None,
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 0),
    }
    metrics["quality"] = composite_quality(metrics)
    return {"config": cfg, "skipped": None, "metrics": metrics, "per_page": per_page}


def pareto_front(results: list[dict[str, Any]]) -> list[str]:
    """The non-dominated configs on (quality, s_page_p90): a config survives
    when no other config has >= quality AND <= p90 with at least one strict.
    Returns config ids, best first."""
    live = [r for r in results if r.get("metrics")]
    kept: list[dict[str, Any]] = []
    for r in live:
        m = r["metrics"]
        dominated = False
        for o in live:
            if o is r:
                continue
            om = o["metrics"]
            if (
                om["quality"] >= m["quality"]
                and om["s_page_p90"] <= m["s_page_p90"]
                and (om["quality"] > m["quality"] or om["s_page_p90"] < m["s_page_p90"])
            ):
                dominated = True
                break
        if not dominated:
            kept.append(r)
    kept.sort(key=lambda r: (-r["metrics"]["quality"], r["metrics"]["s_page_p90"] or 0))
    return [config_id(r["config"]) for r in kept]


# --- the report ------------------------------------------------------------------
def render_report(results: list[dict[str, Any]], page_meta: dict[str, Any]) -> str:
    L: list[str] = []
    L.append("# Page-level OCR sweep (ticket 303 / OCR O-3, free)")
    L.append("")
    L.append(
        f"pages: {page_meta['n_pages']} ({page_meta['counts']}); corpus: {page_meta['corpus_dir']}"
    )
    L.append("")
    L.append(
        "CER/WER vs the native pypdfium2 truth (born-digital + synthetic transform "
        f"pages, truncated to {CER_MAX_CHARS} chars, exact Myers bit-parallel edit "
        "distance). CER is the strict order-sensitive metric; CER-F "
        "also folds typographic variants (superscript digits, curly quotes, dashes, "
        "non-breaking spaces - where pypdfium2 native text and OCR ASCII output "
        "differ systematically); CER-UF additionally ignores character order "
        "(character multisets), so multi-column pages whose PDF content-stream "
        "order differs from the visual reading order do not saturate the metric. "
        "number recall / gold-string recall with the "
        "ticket-275 normaliser; table-row score = every cell on one OCR line; glue "
        "= camel-glued (>=8 chars, lower->upper) or >=18-letter lowercase tokens."
    )
    L.append("")
    L.append(
        f"Composite quality = {QUALITY_WEIGHTS['gold_recall']:.2f}*gold_recall + "
        f"{QUALITY_WEIGHTS['number_recall']:.2f}*number_recall + "
        f"{QUALITY_WEIGHTS['one_minus_cer']:.2f}*(1-CER) + "
        f"{QUALITY_WEIGHTS['one_minus_wer']:.2f}*(1-WER) + "
        f"{QUALITY_WEIGHTS['table_row_score']:.2f}*table_row_score "
        "(each term over the rows where it is defined)."
    )
    L.append("")
    header = [
        "config",
        "quality",
        "CER",
        "CER-F",
        "CER-UF",
        "WER",
        "num-recall",
        "gold-recall",
        "table-row",
        "glue",
        "p50 s",
        "p90 s",
        "peak RSS MB",
    ]
    L.append("| " + " | ".join(header) + " |")
    L.append("| " + " | ".join([":---"] + ["---:"] * (len(header) - 1)) + " |")

    def _row(r: dict[str, Any]) -> list[str]:
        m = r.get("metrics")
        if m is None:
            return [
                f"{config_id(r['config'])} (SKIPPED: {r.get('skipped')})",
                "SKIPPED",
                *[""] * (len(header) - 3),
            ]
        cells = [
            config_id(r["config"]),
            f"{m['quality']:.3f}",
            f"{m['cer']:.3f}" if m["cer"] is not None else "-",
            f"{m['cer_f']:.3f}" if m.get("cer_f") is not None else "-",
            f"{m['cer_uf']:.3f}" if m.get("cer_uf") is not None else "-",
            f"{m['wer']:.3f}" if m["wer"] is not None else "-",
            f"{m['number_recall']:.3f}" if m["number_recall"] is not None else "-",
            f"{m['gold_recall']:.3f}" if m["gold_recall"] is not None else "-",
            f"{m['table_row_score']:.3f}" if m["table_row_score"] is not None else "-",
            f"{m['glue_rate']:.4f}" if m["glue_rate"] is not None else "-",
            f"{m['s_page_p50']:.2f}",
            f"{m['s_page_p90']:.2f}",
            f"{m['peak_rss_mb']:.0f}",
        ]
        return cells

    live = [r for r in results if r.get("metrics")]
    live.sort(key=lambda r: -r["metrics"]["quality"])
    for r in live:
        L.append("| " + " | ".join(_row(r)) + " |")
    for r in results:
        if not r.get("metrics"):
            L.append("| " + " | ".join(_row(r)) + " |")
    L.append("")
    front = pareto_front(results)
    L.append("## Pareto front (quality vs p90 s/page)")
    L.append("")
    L.append(
        "non-dominated configs, best first: "
        + (", ".join(f"`{c}`" for c in front) if front else "(none ran)")
    )
    L.append("")
    if live:
        L.append("## Pi 4 projection")
        L.append("")
        L.append(
            f"Assumption: laptop x86 -> Pi 4 (Cortex-A72, 4 threads) = x{PI_SCALE[0]:.0f} "
            f"per-page time (the review's per-core gap; sensitivity x{PI_SCALE[1]:.0f}). "
            "Model size is the same (PP-OCRv6 small - the only model in the offline venv); "
            "the det input size (limit_side_len) is the main free lever."
        )
        L.append("")
        L.append("| config | p90 laptop s | Pi x4 s | Pi x6 s |")
        L.append("| :--- | ---: | ---: | ---: |")
        for r in live:
            m = r["metrics"]
            p90 = m["s_page_p90"] or 0.0
            L.append(
                f"| {config_id(r['config'])} | {p90:.2f} | {p90 * PI_SCALE[0]:.1f} "
                f"| {p90 * PI_SCALE[1]:.1f} |"
            )
        L.append("")
    return "\n".join(L) + "\n"


# --- CLI ---------------------------------------------------------------------------
def _csv_ints(s: str) -> list[int]:
    return [int(x) for x in re.split(r"[,\s]+", s.strip()) if x]


def _csv_bools(s: str) -> list[bool]:
    out = []
    for x in re.split(r"[,\s]+", s.strip()):
        if x in ("on", "true", "1", "yes"):
            out.append(True)
        elif x in ("off", "false", "0", "no"):
            out.append(False)
        else:
            raise ValueError(f"not a bool: {x}")
    return out


def parse_args(argv: Any = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="bench_ocr_pages",
        description="free page-level OCR sweep over eval/mmlongdoc/ocr_pages.jsonl",
    )
    ap.add_argument("--pages", type=Path, default=DEFAULT_PAGES)
    ap.add_argument("--corpus-dir", type=Path, default=DEFAULT_CORPUS_DIR)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--png-dir", type=Path, default=DEFAULT_PNG_DIR)
    ap.add_argument("--engine", default="rapidocr,tesseract", help="comma list")
    ap.add_argument("--dpi", default="150,200")
    ap.add_argument("--limit-side-len", default="736,960,1280")
    ap.add_argument("--limit-type", default="max", choices=["max", "min"])
    ap.add_argument("--word-box", default="off,on", help="Global.return_word_box: off,on")
    ap.add_argument("--threads", type=int, default=4, help="onnxruntime intra_op threads")
    ap.add_argument("--det-model", default=None, help="onnx path overriding the venv det model")
    ap.add_argument("--rec-model", default=None, help="onnx path overriding the venv rec model")
    ap.add_argument(
        "--subset",
        default="born-digital,gold,scan,synthetic",
        help="comma list of subsets to run",
    )
    ap.add_argument("--limit-pages", type=int, default=0, help="debug: only the first N pages")
    ap.add_argument("--no-progress", action="store_true")
    ap.add_argument(
        "--out-name",
        default="ocr_pages_sweep",
        help="output base name under --out-dir (.json + .md)",
    )
    return ap.parse_args(argv)


def main(argv: Any = None) -> int:
    args = parse_args(argv)
    if not args.pages.is_file():
        print(
            f"pages jsonl not found: {args.pages} (run eval/mmlongdoc/make_ocr_pages.py)",
            file=sys.stderr,
        )
        return 2
    lines = args.pages.read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    subsets = [s for s in (x.strip() for x in args.subset.split(",")) if s]
    rows = [r for r in rows if r.get("subset") in subsets]
    if args.limit_pages > 0:
        rows = rows[: args.limit_pages]
    page_meta = {
        "n_pages": len(rows),
        "counts": {s: sum(1 for r in rows if r.get("subset") == s) for s in subsets},
        "corpus_dir": str(args.corpus_dir),
    }
    print(f"sweeping {len(rows)} pages: {page_meta['counts']}", file=sys.stderr)

    engines = [e.strip() for e in args.engine.split(",") if e.strip()]
    matrix = build_matrix(
        engines,
        _csv_ints(args.dpi),
        _csv_ints(args.limit_side_len),
        args.limit_type,
        _csv_bools(args.word_box),
    )
    for cfg in matrix:
        cfg["det_model"] = args.det_model
        cfg["rec_model"] = args.rec_model
    print(f"{len(matrix)} configs: " + ", ".join(config_id(c) for c in matrix), file=sys.stderr)

    t0 = time.time()
    results: list[dict[str, Any]] = []
    for cfg in matrix:
        print(f"config {config_id(cfg)} ...", file=sys.stderr)
        res = sweep_config(
            cfg, rows, args.png_dir, args.corpus_dir, args.threads, progress=not args.no_progress
        )
        results.append(res)
        m = res.get("metrics")
        if m:
            print(
                f"  quality={m['quality']:.3f} cer={m['cer']} gold={m['gold_recall']} "
                f"p50={m['s_page_p50']}s p90={m['s_page_p90']}s rss={m['peak_rss_mb']}MB",
                file=sys.stderr,
            )
        else:
            print(f"  skipped: {res.get('skipped')}", file=sys.stderr)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_json = args.out_dir / f"{args.out_name}.json"
    out_json.write_text(
        json.dumps(
            {
                "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "elapsed_s": round(time.time() - t0),
                "pages_file": str(args.pages),
                **page_meta,
                "weights": QUALITY_WEIGHTS,
                "pi_scale": list(PI_SCALE),
                "results": results,
                "pareto": pareto_front(results),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    md = render_report(results, page_meta)
    out_md = args.out_dir / f"{args.out_name}.md"
    out_md.write_text(md, encoding="utf-8")
    print(f"wrote {out_json}", file=sys.stderr)
    print(f"wrote {out_md}", file=sys.stderr)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
