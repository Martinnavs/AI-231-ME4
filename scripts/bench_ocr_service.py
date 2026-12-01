"""EliteBook + Pi OCR-service throughput benchmark (ticket 313 / OCR S-3).

Implements the benchmark spec of neon's review
(``docs/research/OCR-SERVICE-REVIEW-NEON-2026-12-01.md``, sections 4-6) against
the locked contract ``docs/OCR-SERVICE-CONTRACT.md`` v1.1. The shared module
``src/voice_agent/rag/ocr_protocol.py`` is the source of truth for every
protocol shape and constant - it is IMPORTED, never re-declared (its
``OcrOptions`` defaults drive the tesseract/rapidocr options, and its
``parse_health`` / ``parse_ocr_response`` / ``parse_error`` validators check
every ``--mode lan-e2e`` response, exactly like the S-0 fixtures).

Stages:

  A) page render (``--mode render``)
     PDF -> PNG via pypdfium2 at 150 and 200 dpi, Pillow ``compress_level`` 1
     vs 6, 1/2/3 worker PROCESSES (PDFium is not thread-safe): render/encode
     p50/p90, effective s/page, PNG size p50/p90, peak RSS, CPU temperature,
     ``vcgencmd get_throttled`` on the Pi.
  B) local OCR (``--mode ocr``)
     tesseract (the CLI binary, or the tesserocr module when the binary is
     absent - which one is used is reported in the meta and the table) and
     RapidOCR when importable, at 1/2/4 parallel processes: s/page p50/p90,
     peak RSS, CPU temperature, throttled.
  C) projection (part of the A/B report)
     a 4,000-page wall-time projection from the measured rates under the
     two-stage routing assumption: tesseract on ALL pages, RapidOCR on a
     configurable share (--rapid-share, default 30%), the two stages run
     sequentially so the times add.
  D) live LAN end-to-end (``--mode lan-e2e``, once S-1 exists)
     send N rendered pages over the cable to a running ``lan_ocr`` server at a
     given concurrency; skips with a clear message when the server or the
     token is absent.

Pure stdlib plus what the harness already uses (pypdfium2/Pillow for A,
rapidocr or tesseract for B); everything is lazy-imported so the module loads
on a machine with none of them. Runs on the Pi (aarch64, Python 3.12/3.13, no
GPU) and on the EliteBook. ``--synthetic`` builds a tiny built-in page set
(a hand-rolled minimal PDF, no third-party writer) so the script runs anywhere.

Output: a Markdown table + a JSON file (+ one CSV per stage) under ``out/``
(untracked). Every number is labelled with the host (CPU model, logical CPU
count, Python version), the engine versions and the dpi. The LAN token is
never printed, logged, or written to the output.

Run (from the repo root; the harness venv has pypdfium2/Pillow/rapidocr):

  PYTHONPATH=$PWD/src:$PWD/pipeline/src /path/to/.venv/bin/python \
      scripts/bench_ocr_service.py --synthetic                     # anywhere
  PYTHONPATH=$PWD/src:$PWD/pipeline/src /path/to/.venv/bin/python \
      scripts/bench_ocr_service.py --limit-pages 40 \
      --png-dir /path/to/out/mmlongdoc/ocr_pages_pngs              # 40 real pages
  PYTHONPATH=$PWD/src:$PWD/pipeline/src /path/to/.venv/bin/python \
      scripts/bench_ocr_service.py --mode lan-e2e \
      --e2e-url http://169.254.x.x:8797 --e2e-concurrency 4
"""

from __future__ import annotations

import argparse
import glob
import http.client
import importlib.metadata
import importlib.util
import io
import json
import multiprocessing as mp
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC = REPO_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

# the locked contract (S-0): shapes + constants, imported - never re-declared
from voice_agent.rag import ocr_protocol  # noqa: E402

DEFAULT_PAGES = REPO_ROOT / "eval" / "mmlongdoc" / "ocr_pages.jsonl"
DEFAULT_PNG_DIR = REPO_ROOT / "out" / "mmlongdoc" / "ocr_pages_pngs"
DEFAULT_CORPUS_DIR = Path(
    "/mnt/jfs_hpc/home/anthony.martin.navarez/AI-231-ME4-w250/out/mmlongdoc/corpus25/corpus"
)
DEFAULT_OUT_DIR = REPO_ROOT / "out" / "ocr_service_bench"

DEFAULT_DPIS = (150, 200)
DEFAULT_COMPRESS_LEVELS = (1, 6)
DEFAULT_RENDER_WORKERS = (1, 2, 3)
DEFAULT_OCR_WORKERS = (1, 2, 4)
DEFAULT_PROJECTION_PAGES = 4000
DEFAULT_RAPID_SHARE = 0.30
DEFAULT_SYNTHETIC_PAGES = 8
DEFAULT_RAPID_THREADS = 2  # the contract's rapidocr core_cost (2 slots x intra_op 2)

OCR_ENGINES: tuple[str, ...] = ocr_protocol.ENGINES  # ("tesseract", "rapidocr")


# ---------------------------------------------------------------------------
# pure stats (unit-tested)
# ---------------------------------------------------------------------------
def _r(value: float | None, nd: int = 3) -> float | None:
    return round(float(value), nd) if value is not None else None


def p50(values: Sequence[float]) -> float | None:
    """Median (None on empty)."""
    if not values:
        return None
    return float(statistics.median(values))


def p90(values: Sequence[float]) -> float | None:
    """90th percentile: ``statistics.quantiles`` (exclusive) at n=10 with
    >= 10 values, else ``max`` (same convention as bench_ocr_pages.py)."""
    if not values:
        return None
    if len(values) >= 10:
        return float(statistics.quantiles(values, n=10)[8])
    return float(max(values))


def aggregate_records(records: list[dict[str, Any]], wall_s: float) -> dict[str, Any]:
    """Common timing stats over per-page records.

    Each record carries ``ok`` and (for ok pages) ``latency_s`` (submit ->
    completion, the client view) and ``service_s`` (the worker's own clock).
    ``eff_s_per_page`` is the throughput number the projection uses.
    """
    ok = [r for r in records if r.get("ok")]
    lat = [float(r["latency_s"]) for r in ok if "latency_s" in r]
    svc = [float(r["service_s"]) for r in ok if "service_s" in r]
    return {
        "n_pages": len(records),
        "n_ok": len(ok),
        "n_errors": len(records) - len(ok),
        "wall_s": _r(wall_s, 2),
        "eff_s_per_page": _r(wall_s / len(ok)) if ok else None,
        "latency_p50_s": _r(p50(lat)),
        "latency_p90_s": _r(p90(lat)),
        "service_p50_s": _r(p50(svc)),
        "service_p90_s": _r(p90(svc)),
    }


def project_pages(
    tess_eff_s_per_page: float | None,
    rapid_eff_s_per_page: float | None,
    n_pages: int = DEFAULT_PROJECTION_PAGES,
    rapid_share: float = DEFAULT_RAPID_SHARE,
) -> dict[str, Any]:
    """The 4,000-page wall-time projection in MINUTES under the two-stage
    routing assumption: tesseract on ALL pages (stage 1), RapidOCR on
    ``rapid_share`` of the pages (stage 2, default 30%). The stages run
    sequentially (the contract's Pi schedule), so the times ADD.

    A scenario whose rate was not measured is ``None`` (never guessed);
    ``rapid_share_only_min`` is a partial estimate when only RapidOCR ran.
    """
    n = int(n_pages)
    share = min(max(float(rapid_share), 0.0), 1.0)
    tess = tess_eff_s_per_page
    rapid = rapid_eff_s_per_page
    tess_only = n * tess / 60.0 if tess is not None else None
    two_stage = (
        (n * tess + n * share * (rapid if rapid is not None else 0.0)) / 60.0
        if (tess is not None and (rapid is not None or share == 0.0))
        else None
    )
    both = n * (tess + rapid) / 60.0 if (tess is not None and rapid is not None) else None
    rapid_only = n * share * rapid / 60.0 if rapid is not None else None
    return {
        "n_pages": n,
        "rapid_share": share,
        "tess_eff_s_per_page": _r(tess),
        "rapid_eff_s_per_page": _r(rapid),
        "tess_only_min": _r(tess_only, 1),
        "two_stage_min": _r(two_stage, 1),
        "both_engines_100_min": _r(both, 1),
        "rapid_share_only_min": _r(rapid_only, 1),
        "assumption": (
            "two-stage: tesseract on ALL pages, then RapidOCR on "
            f"{share:.0%} of the pages; stages sequential so minutes add; "
            "rates are the measured effective s/page (wall / pages)"
        ),
    }


def count_tsv_lines(tsv_text: str) -> int:
    """Tesseract TSV line count under the contract's grouping rule: level-5
    words with ``conf >= 0`` and non-empty text, grouped by
    ``(block_num, par_num, line_num)`` (structural ``-1`` rows excluded)."""
    lines = (tsv_text or "").splitlines()
    if len(lines) < 2:
        return 0
    header = lines[0].split("\t")
    try:
        idx = {name: i for i, name in enumerate(header)}
        need = ("level", "conf", "text", "block_num", "par_num", "line_num")
        assert all(k in idx for k in need)
    except (AssertionError, ValueError):
        return 0
    keys: set[tuple[str, str, str]] = set()
    for line in lines[1:]:
        f = line.split("\t")
        if len(f) < len(header):
            continue
        if f[idx["level"]] != "5":
            continue
        try:
            conf = float(f[idx["conf"]])
        except ValueError:
            continue
        if conf < 0 or not f[idx["text"]].strip():
            continue
        keys.add((f[idx["block_num"]], f[idx["par_num"]], f[idx["line_num"]]))
    return len(keys)


# ---------------------------------------------------------------------------
# host / engine detection (pure: which / find_spec are injectable for tests)
# ---------------------------------------------------------------------------
def detect_engines(
    which: Callable[[str], str | None] = shutil.which,
    find_spec: Callable[[str], Any] = importlib.util.find_spec,
) -> dict[str, dict[str, Any]]:
    """Which optional engines exist on THIS machine.

    tesseract: the CLI binary is preferred (the S-1 server shape,
    ``stdin stdout tsv``); the tesserocr module is the fallback (S-2's local
    Pi path). RapidOCR / pypdfium2 are detected by import spec only - the
    real import happens in the worker process (slow + ONNX threads).
    """
    out: dict[str, dict[str, Any]] = {}
    tess_path = which("tesseract")
    if tess_path:
        out["tesseract"] = {"available": True, "kind": "binary", "version": None}
    elif find_spec("tesserocr") is not None:
        out["tesseract"] = {"available": True, "kind": "tesserocr", "version": None}
    else:
        out["tesseract"] = {
            "available": False,
            "kind": None,
            "version": None,
            "reason": "no tesseract binary and no tesserocr module",
        }
    if find_spec("rapidocr") is not None:
        out["rapidocr"] = {
            "available": True,
            "kind": "module",
            "version": _meta_version("rapidocr"),
        }
    else:
        out["rapidocr"] = {
            "available": False,
            "kind": None,
            "version": None,
            "reason": "rapidocr not importable",
        }
    if find_spec("pypdfium2") is not None:
        out["pdfium"] = {"available": True, "version": _meta_version("pypdfium2")}
    else:
        out["pdfium"] = {
            "available": False,
            "version": None,
            "reason": "pypdfium2 not importable",
        }
    return out


def _meta_version(dist: str) -> str:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _tesseract_binary_version() -> str:
    try:
        proc = subprocess.run(
            ["tesseract", "--version"], capture_output=True, timeout=10, check=False
        )
        first = (proc.stderr or proc.stdout).decode("utf-8", "replace").splitlines()
        return first[0].strip() if first else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _cpu_model() -> str:
    """The CPU model string (``model name`` on x86, ``Processor`` on the Pi)."""
    try:
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "unknown"
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() in ("model name", "Processor") and value.strip():
            return value.strip()
    return "unknown"


def host_info() -> dict[str, Any]:
    return {
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "cpu_model": _cpu_model(),
        "logical_cpus": os.cpu_count(),
        "python": platform.python_version(),
        "protocol_version": ocr_protocol.PROTOCOL_VERSION,
    }


def engine_versions(engines: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The meta block: what actually ran here, version-labelled."""
    out: dict[str, Any] = dict(engines)
    if engines.get("tesseract", {}).get("available") and engines["tesseract"]["kind"] == "binary":
        out["tesseract"] = dict(engines["tesseract"], version=_tesseract_binary_version())
    out["pillow"] = _meta_version("pillow")
    return out


# ---------------------------------------------------------------------------
# temperature / throttled sampling (graceful on hosts without either)
# ---------------------------------------------------------------------------
def read_vcgencmd_throttled(binary: str | None) -> int | None:
    """``vcgencmd get_throttled`` bitmask (Pi only), or None when the binary
    is absent or the call fails - never an error."""
    if not binary:
        return None
    try:
        proc = subprocess.run(
            [binary, "get_throttled"], capture_output=True, timeout=5, check=False
        )
        return int(proc.stdout.decode("utf-8", "replace").strip().split()[0], 16)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def _read_max_temp_c() -> float | None:
    best: float | None = None
    paths = glob.glob("/sys/class/thermal/thermal_zone*/temp")
    paths += glob.glob("/sys/class/hwmon/hwmon*/temp*_input")
    for path in paths:
        try:
            value = int(Path(path).read_text(encoding="utf-8").strip()) / 1000.0
        except (OSError, ValueError):
            continue
        if best is None or value > best:
            best = value
    return best


class ThermalSampler:
    """Background sampler for CPU temperature + Pi throttling flags.

    Every source is optional: on a host with neither ``/sys`` thermal zones
    nor ``vcgencmd`` the snapshot is ``{"temp_c_max": None, "throttled": None}``
    and nothing fails.
    """

    def __init__(self, interval: float = 0.5) -> None:
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._vcgencmd = shutil.which("vcgencmd")
        self.temp_c_max: float | None = None
        self.throttled: int | None = None

    def _sample_once(self) -> None:
        temp = _read_max_temp_c()
        if temp is not None and (self.temp_c_max is None or temp > self.temp_c_max):
            self.temp_c_max = temp
        flags = read_vcgencmd_throttled(self._vcgencmd)
        if flags:
            self.throttled = (self.throttled or 0) | flags

    def start(self) -> None:
        self._sample_once()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self._sample_once()

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        self._sample_once()
        return {
            "temp_c_max": _r(self.temp_c_max, 1),
            "throttled": self.throttled if self._vcgencmd else None,
        }


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------
def load_rows(pages_file: Path, limit_pages: int = 0) -> list[dict[str, Any]]:
    if not pages_file.is_file():
        raise FileNotFoundError(f"pages jsonl not found: {pages_file}")
    rows = [
        json.loads(line)
        for line in pages_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if limit_pages > 0:
        rows = rows[:limit_pages]
    return rows


def synthetic_rows(n_pages: int) -> list[dict[str, Any]]:
    """The built-in tiny page set (``--synthetic``): the same row schema as
    ocr_pages.jsonl, pointing at a hand-rolled minimal PDF."""
    return [
        {
            "id": f"syn-p{i + 1:03d}",
            "doc_id": "__bench_synthetic__.pdf",
            "page": i + 1,
            "subset": "synthetic",
            "transform": "",
            "truth_source": "synthetic (built-in)",
            "truth_text": "",
            "must_contain": [],
            "table_rows": [],
        }
        for i in range(n_pages)
    ]


def _pdf_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def build_synthetic_pdf(n_pages: int = 8, lines_per_page: int = 40) -> bytes:
    """A minimal valid N-page Letter PDF (Helvetica, deterministic dummy
    text), hand-rolled so the benchmark runs anywhere without a PDF writer.

    Exact xref offsets; the stream is a single BT/ET with T* leading.
    """
    words = [
        "the",
        "quick",
        "brown",
        "fox",
        "jumps",
        "over",
        "the",
        "lazy",
        "dog",
        "while",
        "the",
        "sphinx",
        "of",
        "black",
        "quartz",
        "judge",
        "my",
        "vow",
        "0123456789",
    ]
    contents_streams: list[bytes] = []
    for i in range(n_pages):
        body = ["BT", "/F1 10 Tf", "13 TL", "56 730 Td"]
        for k in range(lines_per_page):
            seed = (i * 7 + k) % 11
            line = f"Page {i + 1} line {k + 1}: " + " ".join(words[seed : seed + 9])
            body.append(("" if k == 0 else "T*\n") + f"({_pdf_escape(line)}) Tj")
        body.append("ET")
        contents_streams.append("\n".join(body).encode("ascii"))

    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n_pages))
    num_objs = 3 + 2 * n_pages
    bodies: list[bytes] = [b""] * (num_objs + 1)  # 1-based
    bodies[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    bodies[2] = f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode("ascii")
    bodies[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for i in range(n_pages):
        page_num, cont_num = 4 + 2 * i, 5 + 2 * i
        bodies[page_num] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cont_num} 0 R >>"
        ).encode("ascii")
        stream = contents_streams[i]
        bodies[cont_num] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for num in range(1, num_objs + 1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode("ascii")
        out += bodies[num]
        out += b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {num_objs + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {num_objs + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _render_page_from_pdf(pdf_path: Path, page: int, dpi: int) -> bytes:
    """Parent-side render (on-the-fly fallback + synthetic set): compress
    level 1, the contract's Pi-side setting."""
    import pypdfium2 as pdfium  # noqa: PLC0415

    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        pg = doc[page - 1]
        try:
            img = pg.render(scale=dpi / 72.0).to_pil()
        finally:
            pg.close()
    finally:
        doc.close()
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def stage_a_targets(
    rows: list[dict[str, Any]],
    corpus_dir: Path,
    synthetic_pdf: Path | None,
) -> list[tuple[str, int]]:
    """(pdf path, 1-based page) for stage A: every row with a readable PDF.
    Synthetic rows (fixed PNGs, no PDF) and missing files are dropped."""
    targets: list[tuple[str, int]] = []
    for row in rows:
        if row.get("png"):
            continue
        if synthetic_pdf is not None and row["doc_id"] == "__bench_synthetic__.pdf":
            path = synthetic_pdf
        else:
            path = corpus_dir / str(row["doc_id"])
        if path.is_file():
            targets.append((str(path), int(row["page"])))
    return targets


def load_stage_b_pngs(
    rows: list[dict[str, Any]],
    dpi: int,
    png_dir: Path,
    corpus_dir: Path,
    synthetic_pdf: Path | None,
) -> dict[str, bytes]:
    """row id -> PNG bytes at the requested dpi.

    Same resolution convention as bench_ocr_pages.py: synthetic rows carry a
    fixed 150-dpi PNG (used for BOTH dpi runs - documented in the report);
    pdf rows use the pre-rendered PNG when present, else render on the fly.
    """
    out: dict[str, bytes] = {}
    render_cache: dict[tuple[str, int, int], bytes] = {}
    for row in rows:
        key = str(row["id"])
        if row.get("png"):
            p = png_dir / str(row["png"])
            if p.is_file():
                out[key] = p.read_bytes()
            continue
        if row["doc_id"] == "__bench_synthetic__.pdf" and synthetic_pdf is not None:
            out[key] = _synthetic_png(synthetic_pdf, int(row["page"]), dpi, render_cache)
            continue
        stem = Path(str(row["doc_id"])).stem[:40]
        pre = png_dir / "pdf" / f"{stem}-p{int(row['page']):03d}-{dpi}.png"
        if pre.is_file():
            out[key] = pre.read_bytes()
            continue
        ckey = (str(row["doc_id"]), int(row["page"]), dpi)
        pdf = corpus_dir / str(row["doc_id"])
        if pdf.is_file():
            if ckey not in render_cache:
                try:
                    render_cache[ckey] = _render_page_from_pdf(pdf, int(row["page"]), dpi)
                except Exception:  # noqa: BLE001 - a bad page is skipped, not fatal
                    continue
            out[key] = render_cache[ckey]
    return out


def _synthetic_png(
    pdf: Path, page: int, dpi: int, cache: dict[tuple[str, int, int], bytes]
) -> bytes:
    ckey = (str(pdf), page, dpi)
    if ckey not in cache:
        cache[ckey] = _render_page_from_pdf(pdf, page, dpi)
    return cache[ckey]


# ---------------------------------------------------------------------------
# worker functions (module-level: picklable under fork and spawn; heavy
# imports inside the per-worker initializers, which also stamp the ready
# anchor so measured windows start at steady state)
# ---------------------------------------------------------------------------
def _rss_mb() -> float:
    """Peak RSS in MB of this process + its children (Linux ru_maxrss KB)."""
    try:
        import resource  # noqa: PLC0415

        return (
            max(
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
            )
            / 1024.0
        )
    except (ImportError, AttributeError):
        return 0.0


_RENDER_DOCS: dict[str, Any] = {}  # worker-local: pdf path -> open PdfDocument
_WORKER_READY_TS = 0.0  # worker-local: perf_counter ts when the worker's init finished
_WORKER_INIT_ERROR: str | None = None  # worker-local: set if init failed (fail fast, no crash-loop)


def _render_init(_args: Any = None) -> None:
    """Per-worker (once per worker process): import the render stack, then
    stamp the ready anchor. The first render task must not pay the
    pypdfium2/Pillow import (a process startup cost, not a per-page cost).
    Never raises: a failed init is recorded and every task fails fast."""
    global _WORKER_READY_TS
    global _WORKER_INIT_ERROR
    try:
        import PIL  # noqa: F401, PLC0415
        import pypdfium2 as pdfium  # noqa: F401, PLC0415

        _WORKER_READY_TS = time.perf_counter()
    except BaseException as exc:  # noqa: BLE001 - recorded, tasks fail fast
        _WORKER_INIT_ERROR = f"{type(exc).__name__}: {exc}"


def _get_pdf_doc(pdf: str) -> Any:
    import pypdfium2 as pdfium  # noqa: PLC0415

    doc = _RENDER_DOCS.get(pdf)
    if doc is None:
        doc = pdfium.PdfDocument(pdf)
        _RENDER_DOCS[pdf] = doc  # kept open: a page render must not pay the open cost
    return doc


def _render_task(task: dict[str, Any]) -> dict[str, Any]:
    """One (pdf, page, dpi, compress_level) in a worker process: PDFium is
    not thread-safe, so each worker is a process (the review's mandate)."""
    pdf, page, dpi, level = task["pdf"], task["page"], task["dpi"], task["level"]
    out: dict[str, Any] = {
        "pdf": pdf,
        "page": page,
        "dpi": dpi,
        "compress_level": level,
        "ok": False,
        "ready_ts": _WORKER_READY_TS,
    }
    if _WORKER_INIT_ERROR:
        out.update(error=f"worker init failed: {_WORKER_INIT_ERROR}", worker_rss_mb=_rss_mb())
        return out
    try:
        t0 = time.perf_counter()
        doc = _get_pdf_doc(pdf)
        pg = doc[page - 1]
        try:
            img = pg.render(scale=dpi / 72.0).to_pil()
        finally:
            pg.close()
        render_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        buf = io.BytesIO()
        img.save(buf, "PNG", compress_level=level)
        encode_s = time.perf_counter() - t1
        out.update(
            ok=True,
            render_s=render_s,
            encode_s=encode_s,
            png_bytes=len(buf.getvalue()),
            worker_rss_mb=_rss_mb(),
        )
    except Exception as exc:  # noqa: BLE001 - the bench records and continues
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


_OCR_ENGINE: Any = None  # worker-local: RapidOCR instance or tesserocr API


def _ocr_init(kind: str, dpi: int, limit_side_len: int, threads: int) -> None:
    """Per-worker engine init (once per worker process, not per page): load
    the heavy engine (the ONNX models for rapidocr - the S-1 server pool does
    the same preload at startup), then stamp the ready anchor so the measured
    window starts at steady state. Never raises: a failed init is recorded
    and every task fails fast (a raising initializer crash-loops the pool).
    The Pool calls this as initializer(*initargs), hence positional args.
    """
    global _OCR_ENGINE
    global _WORKER_READY_TS
    global _WORKER_INIT_ERROR
    try:
        if kind == "module":  # rapidocr: detect_engines kind for an importable module
            from rapidocr import RapidOCR  # noqa: PLC0415

            _OCR_ENGINE = RapidOCR(
                params={
                    "Det.limit_side_len": limit_side_len,
                    "Det.limit_type": "max",
                    "Global.use_cls": False,
                    "EngineConfig.onnxruntime.intra_op_num_threads": threads,
                    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                }
            )
        elif kind == "tesserocr":
            import tesserocr  # noqa: PLC0415

            api = tesserocr.PyTessBaseAPI()
            api.SetPageSegMode(tesserocr.PSM_AUTO)
            api.SetVariable("tessedit_pageseg_mode", str(tesserocr.PSM_AUTO))
            api.SetVariable("user_defined_dpi", str(dpi))
            _OCR_ENGINE = api
        _WORKER_READY_TS = time.perf_counter()
    except BaseException as exc:  # noqa: BLE001 - recorded, tasks fail fast
        _WORKER_INIT_ERROR = f"{type(exc).__name__}: {exc}"


def _ocr_task(task: dict[str, Any]) -> dict[str, Any]:
    """One page OCR in a worker process.

    tesseract binary: the EXACT S-1 command - ``tesseract stdin stdout``
    (in-memory, no temp files) with ``OMP_THREAD_LIMIT=1``, TSV output and
    the ocr_protocol defaults (psm/lang); tesserocr: the S-2 Pi-local path;
    rapidocr: in-memory bytes, the contract's det/threads settings.
    """
    engine, kind, dpi, png = task["engine"], task["kind"], task["dpi"], task["png"]
    out: dict[str, Any] = {
        "engine": engine,
        "kind": kind,
        "dpi": dpi,
        "ok": False,
        "n_lines": 0,
        "ready_ts": _WORKER_READY_TS,
    }
    if _WORKER_INIT_ERROR:
        out.update(error=f"worker init failed: {_WORKER_INIT_ERROR}", worker_rss_mb=_rss_mb())
        return out
    t0 = time.perf_counter()
    try:
        if engine == "tesseract":
            if kind == "binary":
                from voice_agent.rag import ocr_protocol as _op  # noqa: PLC0415

                opts = _op.parse_options({"dpi_hint": dpi})
                env = dict(os.environ, OMP_THREAD_LIMIT="1")
                proc = subprocess.run(
                    [
                        "tesseract",
                        "stdin",
                        "stdout",
                        "-l",
                        opts.lang,
                        "--oem",
                        "1",
                        "--psm",
                        str(opts.psm),
                        "--dpi",
                        str(dpi),
                        "tsv",
                    ],
                    input=png,
                    env=env,
                    capture_output=True,
                    timeout=300,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"tesseract rc={proc.returncode}")
                out["n_lines"] = count_tsv_lines(proc.stdout.decode("utf-8", "replace"))
            else:  # tesserocr (the S-2 local Pi path)
                from PIL import Image  # noqa: PLC0415

                api = _OCR_ENGINE
                api.SetImage(Image.open(io.BytesIO(png)))
                dag = api.DaG()
                tsv = dag[1] if isinstance(dag, tuple) else str(dag)
                out["n_lines"] = count_tsv_lines(tsv)
        else:  # rapidocr
            res = _OCR_ENGINE(png)
            out["n_lines"] = len(res.txts or [])
        out["ok"] = True
    except Exception as exc:  # noqa: BLE001 - the bench records and continues
        out["error"] = f"{type(exc).__name__}: {exc}"
    out["service_s"] = time.perf_counter() - t0
    out["worker_rss_mb"] = _rss_mb()
    return out


def _run_pool(
    worker: Callable[[dict[str, Any]], dict[str, Any]],
    tasks: list[dict[str, Any]],
    workers: int,
    init: Callable | None = None,
    initargs: tuple | None = None,
    on_ready: Callable[[], None] | None = None,
) -> tuple[list[dict[str, Any]], float, float, float]:
    """Run ``tasks`` through a process pool -> (records, t_start, t_end, ready_ts).

    Fork on Linux (the Pi and EliteBook default; children copy memory and pay
    no re-import - spawn stalls for minutes per worker on this cluster's
    networked FS), spawn elsewhere. Each worker runs ``init`` (the heavy
    imports / model load) and stamps ``ready_ts`` (monotonic, continuous
    across fork); the caller measures the STEADY-STATE wall as
    ``t_end - ready_ts``, so interpreter/model warmup (paid once at S-1
    server startup, not per page) does not skew the rates. Per-page latency
    stays the raw client view (submit -> completion).
    """
    ctx = mp.get_context("fork") if hasattr(os, "fork") else mp.get_context("spawn")
    records: list[dict[str, Any]] = []
    t_start = time.perf_counter()
    # Bounded safety valve: each task has at most the tesseract subprocess
    # timeout (300 s) plus queue slack per worker, plus a 600 s startup
    # allowance. A pool that cannot return tasks fails loudly instead of
    # hanging the whole bench (worker crash-loops have bitten us here).
    deadline = t_start + 600.0 + (360.0 * len(tasks)) / max(workers, 1)
    with ctx.Pool(processes=workers, initializer=init, initargs=initargs or ()) as pool:
        if on_ready is not None:
            on_ready()
        pending = [(pool.apply_async(worker, (task,)), time.perf_counter()) for task in tasks]
        for async_res, submit_ts in pending:
            remaining = max(deadline - time.perf_counter(), 1.0)
            try:
                rec = async_res.get(timeout=remaining)
            except Exception as exc:  # noqa: BLE001 - fail loudly, never hang
                raise RuntimeError(
                    f"pool task did not return within {remaining:.0f}s "
                    f"(workers={workers}, budget={deadline - t_start:.0f}s): {exc!r}"
                ) from exc
            rec["latency_s"] = time.perf_counter() - submit_ts
            records.append(rec)
    t_end = time.perf_counter()
    ready_ts = max([float(r.get("ready_ts") or t_start) for r in records] + [t_start])
    return records, t_start, t_end, ready_ts


# ---------------------------------------------------------------------------
# stage A: page render
# ---------------------------------------------------------------------------
def run_render_stage(
    targets: list[tuple[str, int]],
    dpis: Sequence[int],
    levels: Sequence[int],
    workers_list: Sequence[int],
    pdfium_available: bool,
    progress: bool = True,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not pdfium_available:
        records.append({"skipped": "pypdfium2 not importable - stage A (page render) needs it"})
        return records
    if not targets:
        records.append({"skipped": "no PDF pages available - pass --corpus-dir or use --synthetic"})
        return records
    for dpi in dpis:
        for level in levels:
            for workers in workers_list:
                label = f"render dpi={dpi} lvl={level} workers={workers}"
                if progress:
                    print(f"stage A {label} ...", file=sys.stderr)
                sampler = ThermalSampler()
                tasks = [
                    {"pdf": pdf, "page": page, "dpi": dpi, "level": level} for pdf, page in targets
                ]
                try:
                    results, t_start, t_end, ready_ts = _run_pool(
                        _render_task, tasks, workers, _render_init, None, sampler.start
                    )
                finally:
                    snap = sampler.stop()
                ok = [r for r in results if r.get("ok")]
                render_p50 = p50([r["render_s"] for r in ok])
                render_p90 = p90([r["render_s"] for r in ok])
                encode_p50 = p50([r["encode_s"] for r in ok])
                encode_p90 = p90([r["encode_s"] for r in ok])
                rec: dict[str, Any] = {
                    "stage": "render",
                    "dpi": dpi,
                    "compress_level": level,
                    "workers": workers,
                    "skipped": None,
                    **aggregate_records(results, t_end - ready_ts),
                    "raw_wall_s": _r(t_end - t_start, 2),
                    "render_p50_ms": _r(render_p50 * 1000.0) if render_p50 is not None else None,
                    "render_p90_ms": _r(render_p90 * 1000.0) if render_p90 is not None else None,
                    "encode_p50_ms": _r(encode_p50 * 1000.0) if encode_p50 is not None else None,
                    "encode_p90_ms": _r(encode_p90 * 1000.0) if encode_p90 is not None else None,
                    "png_kb_p50": _r(p50([r["png_bytes"] / 1024.0 for r in ok]), 1),
                    "png_kb_p90": _r(p90([r["png_bytes"] / 1024.0 for r in ok]), 1),
                    "peak_rss_mb": _r(
                        max([r.get("worker_rss_mb", 0.0) for r in results] + [_rss_mb()]), 0
                    ),
                    **snap,
                }
                if progress:
                    print(
                        f"  eff={rec['eff_s_per_page']} s/page "
                        f"render_p50={rec['render_p50_ms']}ms encode_p50={rec['encode_p50_ms']}ms "
                        f"png_kb_p50={rec['png_kb_p50']}",
                        file=sys.stderr,
                    )
                records.append(rec)
    return records


# ---------------------------------------------------------------------------
# stage B: local OCR
# ---------------------------------------------------------------------------
def run_ocr_stage(
    pngs_by_dpi: dict[int, dict[str, bytes]],
    engines: dict[str, dict[str, Any]],
    dpis: Sequence[int],
    workers_list: Sequence[int],
    repeats: int,
    rapid_limit_side_len: int,
    rapid_threads: int,
    progress: bool = True,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for engine in OCR_ENGINES:
        eng = engines.get(engine, {})
        if not eng.get("available"):
            if progress:
                print(f"stage B {engine}: SKIPPED ({eng.get('reason')})", file=sys.stderr)
            records.append(
                {
                    "stage": "ocr",
                    "engine": engine,
                    "kind": None,
                    "dpi": None,
                    "workers": None,
                    "skipped": f"{engine} unavailable: {eng.get('reason')}",
                }
            )
            continue
        kind = eng["kind"]
        for dpi in dpis:
            pngs = pngs_by_dpi.get(dpi, {})
            if not pngs:
                records.append(
                    {
                        "stage": "ocr",
                        "engine": engine,
                        "kind": kind,
                        "dpi": dpi,
                        "workers": None,
                        "skipped": f"{engine} dpi={dpi}: no page PNGs loaded",
                    }
                )
                continue
            for workers in workers_list:
                label = f"ocr {engine}({kind}) dpi={dpi} workers={workers}"
                if progress:
                    print(f"stage B {label} ...", file=sys.stderr)
                sampler = ThermalSampler()
                base = list(pngs.items())
                tasks = [
                    {
                        "engine": engine,
                        "kind": kind,
                        "dpi": dpi,
                        "png": png,
                        "page_id": page_id,
                    }
                    for _rep in range(repeats)
                    for page_id, png in base
                ]
                initargs = (kind, dpi, rapid_limit_side_len, rapid_threads)
                try:
                    results, t_start, t_end, ready_ts = _run_pool(
                        _ocr_task, tasks, workers, _ocr_init, initargs, sampler.start
                    )
                finally:
                    snap = sampler.stop()
                rec: dict[str, Any] = {
                    "stage": "ocr",
                    "engine": engine,
                    "kind": kind,
                    "dpi": dpi,
                    "workers": workers,
                    "repeats": repeats,
                    "skipped": None,
                    **aggregate_records(results, t_end - ready_ts),
                    "raw_wall_s": _r(t_end - t_start, 2),
                    "peak_rss_mb": _r(
                        max([r.get("worker_rss_mb", 0.0) for r in results] + [_rss_mb()]), 0
                    ),
                    **snap,
                }
                if progress:
                    print(
                        f"  p50={rec['latency_p50_s']}s p90={rec['latency_p90_s']}s "
                        f"eff={rec['eff_s_per_page']} s/page rss={rec['peak_rss_mb']}MB",
                        file=sys.stderr,
                    )
                records.append(rec)
    return records


# ---------------------------------------------------------------------------
# stage D: live LAN end-to-end (against the S-1 lan_ocr server)
# ---------------------------------------------------------------------------
def resolve_token(env: dict[str, str] | None = None, home: str | Path | None = None) -> str | None:
    """The ONE shared LAN token (contract v1.1 auth section): $LAN_OCR_TOKEN
    override, then $LAN_SPEECH_TOKEN, then ~/.config/lan_speech_token.
    Never printed by this script."""
    env = env if env is not None else os.environ
    for var in ("LAN_OCR_TOKEN", "LAN_SPEECH_TOKEN"):
        value = (env.get(var) or "").strip()
        if value:
            return value
    token_file = Path(home if home is not None else Path.home()) / ".config" / "lan_speech_token"
    try:
        value = token_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def _http_request(
    method: str,
    url: str,
    token: str | None,
    body: bytes | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, bytes, float]:
    """Minimal stdlib HTTP/1.1 request (no third-party deps on the Pi).
    The token rides in the Authorization header only - never in argv, URLs,
    or logs."""
    parts = urllib.parse.urlsplit(url)
    conn = http.client.HTTPConnection(
        parts.hostname or "127.0.0.1", parts.port or 80, timeout=timeout
    )
    try:
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        headers.update(extra_headers or {})
        t0 = time.perf_counter()
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, data, time.perf_counter() - t0
    finally:
        conn.close()


def _e2e_one_request(
    url: str,
    token: str,
    png: bytes,
    engine: str,
    dpi: int,
    http_request: Callable[..., tuple[int, bytes, float]],
    timeout: float,
) -> dict[str, Any]:
    """One POST /v1/ocr?engine=... with the raw PNG body and an
    X-OCR-Options header built from the ocr_protocol defaults (psm/dpi_hint/
    limit_side_len/lang) for the chosen dpi. 200s are validated with
    parse_ocr_response; non-200s with parse_error (fixture shapes)."""
    q = url.rstrip("/") + f"/v1/ocr?engine={urllib.parse.quote(engine)}"
    opts = ocr_protocol.OcrOptions(dpi_hint=dpi)
    headers = {
        "Content-Type": "image/png",
        "X-OCR-Options": opts.to_json(),
    }
    rec: dict[str, Any] = {"engine": engine, "dpi": dpi, "ok": False, "n_lines": 0}
    status, body, wall = http_request("POST", q, token, png, headers, timeout)
    text = body.decode("utf-8", "replace")
    rec["wall_s"] = wall
    rec["status"] = status
    try:
        if status == 200:
            resp = ocr_protocol.parse_ocr_response(text)
            rec.update(
                ok=True,
                ms=resp.ms,
                queued_ms=resp.queued_ms,
                engine_version=resp.engine_version,
                mean_confidence=resp.mean_confidence,
                n_lines=len(resp.lines),
            )
        else:
            err = ocr_protocol.parse_error(text)
            rec["error"] = err.error
            rec["detail"] = err.detail  # safe short text: never a token
            if status == 429 and err.retry_after_s is not None:
                time.sleep(min(err.retry_after_s, 3.0))
    except ocr_protocol.ProtocolError as exc:
        rec["error"] = "bad_server_response"
        rec["detail"] = str(exc)[:200]
    return rec


def run_lan_e2e(
    pngs: list[tuple[str, bytes, int]],
    url: str,
    token: str | None,
    engine: str,
    concurrency: int,
    http_request: Callable[..., tuple[int, bytes, float]] = _http_request,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Stage D: stream N pages at a given concurrency against a running
    lan_ocr server. Skips (with a clear, token-free message) when the token
    or the server is absent. Every response is validated against the S-0
    protocol module; the token is never printed or written."""

    def _skip(reason: str) -> dict[str, Any]:
        return {"mode": "lan-e2e", "url": url, "skipped": reason}

    if not token:
        return _skip(
            "no LAN token: set $LAN_OCR_TOKEN or $LAN_SPEECH_TOKEN, or create "
            "~/.config/lan_speech_token (mode 0600) - the token is never printed"
        )
    if engine not in OCR_ENGINES:
        return _skip(f"engine {engine!r} not in the contract's ENGINES {list(OCR_ENGINES)}")
    health_url = url.rstrip("/") + "/v1/health"
    try:
        status, body, rtt = http_request("GET", health_url, token, None, None, 5.0)
    except (OSError, http.client.HTTPException) as exc:
        return _skip(
            f"cannot reach the lan_ocr server at {url} ({type(exc).__name__}: {exc}) - "
            "start it (S-1, e.g. `up.sh` on the EliteBook), then re-run with --mode lan-e2e"
        )
    if status != 200:
        detail = body.decode("utf-8", "replace")[:200]
        if status == 401:
            detail = "token rejected by the server (401 unauthorized)"
        return _skip(f"GET /v1/health returned {status}: {detail}")
    try:
        health = ocr_protocol.parse_health(body.decode("utf-8", "replace"))
    except ocr_protocol.ProtocolError as exc:
        return _skip(f"health failed contract v{ocr_protocol.PROTOCOL_VERSION} validation: {exc}")
    if not pngs:
        return _skip("no page PNGs to send (pass --pages / --synthetic)")
    big = [p for p in pngs if len(p[1]) > ocr_protocol.MAX_IMAGE_BYTES]
    to_send = [p for p in pngs if len(p[1]) <= ocr_protocol.MAX_IMAGE_BYTES]
    sampler = ThermalSampler()
    sampler.start()
    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = [
            pool.submit(_e2e_one_request, url, token, png, engine, dpi, http_request, timeout)
            for _pid, png, dpi in to_send
        ]
        results = [f.result() for f in futures]
    wall = time.perf_counter() - t_start
    snap = sampler.stop()
    ok = [r for r in results if r.get("ok")]
    http_429 = sum(1 for r in results if r.get("status") == 429)
    errors: dict[str, int] = {}
    for r in results:
        if not r.get("ok") and r.get("error"):
            errors[str(r["error"])] = errors.get(str(r["error"]), 0) + 1
    return {
        "mode": "lan-e2e",
        "url": url,
        "skipped": None,
        "protocol_version": health.version,
        "server_engines": {name: eh.engine_version for name, eh in health.engines.items()},
        "net_rtt_ms": _r(rtt * 1000.0, 2),
        "engine": engine,
        "concurrency": concurrency,
        "n_pages": len(results) + len(big),
        "n_too_large": len(big),
        "n_ok": len(ok),
        "n_errors": len(results) - len(ok),
        "errors": errors,
        "http_429": http_429,
        "wall_s": _r(wall, 2),
        "eff_s_per_page": _r(wall / len(ok)) if ok else None,
        "queued_ms_p50": _r(p50([r["queued_ms"] for r in ok]), 1),
        "queued_ms_p90": _r(p90([r["queued_ms"] for r in ok]), 1),
        "server_ms_p50": _r(p50([r["ms"] for r in ok]), 1),
        "server_ms_p90": _r(p90([r["ms"] for r in ok]), 1),
        "wall_p50_s": _r(p50([r["wall_s"] for r in ok]), 3),
        "wall_p90_s": _r(p90([r["wall_s"] for r in ok]), 3),
        "peak_rss_mb": _r(max([_rss_mb()]), 0),
        **snap,
    }


# ---------------------------------------------------------------------------
# output: Markdown + CSV + JSON
# ---------------------------------------------------------------------------
RENDER_COLUMNS = [
    "dpi",
    "compress_level",
    "workers",
    "n_ok",
    "n_errors",
    "wall_s",
    "render_p50_ms",
    "encode_p50_ms",
    "encode_p90_ms",
    "eff_s_per_page",
    "latency_p50_s",
    "latency_p90_s",
    "png_kb_p50",
    "png_kb_p90",
    "peak_rss_mb",
    "temp_c_max",
    "throttled",
]
OCR_COLUMNS = [
    "engine",
    "kind",
    "dpi",
    "workers",
    "n_ok",
    "n_errors",
    "wall_s",
    "latency_p50_s",
    "latency_p90_s",
    "service_p50_s",
    "service_p90_s",
    "eff_s_per_page",
    "peak_rss_mb",
    "temp_c_max",
    "throttled",
]


def _cell(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def records_to_csv(records: list[dict[str, Any]], columns: list[str]) -> str:
    """CSV rendering (also used for the per-stage .csv files)."""
    lines = [",".join(columns)]
    for rec in records:
        lines.append(",".join(_csv_cell(rec.get(c)) for c in columns))
    return "\n".join(lines) + "\n"


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if any(ch in text for ch in ',"'):
        return '"' + text.replace('"', '""') + '"'
    return text


def _md_table(header: list[str], rows: list[list[str]]) -> list[str]:
    out = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join([" :--- "] + [" ---: "] * (len(header) - 1)) + "|",
    ]
    for row in rows:
        out.append("| " + " | ".join(row) + " |")
    return out


def _fmt(value: Any, spec: str = ".3g") -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return format(value, spec)
    return str(value)


def render_markdown(meta: dict[str, Any], stages: dict[str, Any]) -> str:
    """The Markdown report. Every number is labelled with the host, the
    engine versions and the dpi; skipped stages say why; no token appears."""
    host = meta["host"]
    eng = meta["engines"]

    def eng_line(name: str) -> str:
        e = eng.get(name, {})
        if not e.get("available"):
            return f"{name}: UNAVAILABLE ({e.get('reason', 'unknown')})"
        kind = f" [{e['kind']}]" if e.get("kind") else ""
        ver = e.get("version") or "n/a"
        return f"{name}: {ver}{kind}"

    L: list[str] = []
    title = "OCR service throughput benchmark (ticket 313 / S-3, contract v"
    L.append(f"# {title}{host['protocol_version']})")
    L.append("")
    L.append("## Host")
    L.append("")
    L.extend(
        _md_table(
            ["field", "value"],
            [
                ["hostname", host["hostname"]],
                ["os", host["os"]],
                ["cpu_model", host["cpu_model"]],
                ["logical_cpus", str(host["logical_cpus"])],
                ["python", host["python"]],
            ],
        )
    )
    L.append("")
    L.append("## Engines (as detected on this host)")
    L.append("")
    L.extend(
        _md_table(
            ["engine", "detected"],
            [
                [eng_line("tesseract")],
                [eng_line("rapidocr")],
                [eng_line("pdfium")],
                ["pillow", _fmt(eng.get("pillow"))],
            ],
        )
    )
    L.append("")
    L.append(
        f"pages: {meta['n_pages']} from `{meta['pages_file']}`"
        + (" (synthetic built-in set)" if meta.get("synthetic") else "")
        + (f"; png dir `{meta['png_dir']}`" if not meta.get("synthetic") else "")
        + (f"; corpus dir `{meta['corpus_dir']}`" if not meta.get("synthetic") else "")
        + "; synthetic rows use their fixed 150-dpi PNG in BOTH dpi runs"
    )
    L.append("")

    render = stages.get("render") or []
    if render:
        L.append("## Stage A - page render (pypdfium2 -> PNG, per worker process)")
        L.append("")
        rows: list[list[str]] = []
        for rec in render:
            if rec.get("skipped"):
                rows.append(["SKIPPED: " + rec["skipped"]] + [""] * (len(RENDER_COLUMNS) - 1))
                continue
            rows.append(
                [
                    _cell(rec.get("dpi")),
                    _cell(rec.get("compress_level")),
                    _cell(rec.get("workers")),
                    _cell(rec.get("n_ok")),
                    _cell(rec.get("n_errors")),
                    _fmt(rec.get("wall_s"), ".2f"),
                    _fmt(rec.get("render_p50_ms"), ".1f"),
                    _fmt(rec.get("encode_p50_ms"), ".1f"),
                    _fmt(rec.get("encode_p90_ms"), ".1f"),
                    _fmt(rec.get("eff_s_per_page"), ".3f"),
                    _fmt(rec.get("latency_p50_s"), ".3f"),
                    _fmt(rec.get("latency_p90_s"), ".3f"),
                    _fmt(rec.get("png_kb_p50"), ".0f"),
                    _fmt(rec.get("png_kb_p90"), ".0f"),
                    _fmt(rec.get("peak_rss_mb"), ".0f"),
                    _fmt(rec.get("temp_c_max"), ".1f"),
                    _cell(rec.get("throttled")),
                ]
            )
        L.extend(_md_table(RENDER_COLUMNS, rows))
        L.append("")

    ocr = stages.get("ocr") or []
    if ocr:
        L.append("## Stage B - local OCR (tesseract binary|tesserocr, RapidOCR)")
        L.append("")
        rows = []
        for rec in ocr:
            if rec.get("skipped"):
                rows.append(["SKIPPED: " + rec["skipped"]] + [""] * (len(OCR_COLUMNS) - 1))
                continue
            rows.append(
                [
                    str(rec.get("engine")),
                    str(rec.get("kind")),
                    _cell(rec.get("dpi")),
                    _cell(rec.get("workers")),
                    _cell(rec.get("n_ok")),
                    _cell(rec.get("n_errors")),
                    _fmt(rec.get("wall_s"), ".2f"),
                    _fmt(rec.get("latency_p50_s"), ".3f"),
                    _fmt(rec.get("latency_p90_s"), ".3f"),
                    _fmt(rec.get("service_p50_s"), ".3f"),
                    _fmt(rec.get("service_p90_s"), ".3f"),
                    _fmt(rec.get("eff_s_per_page"), ".3f"),
                    _fmt(rec.get("peak_rss_mb"), ".0f"),
                    _fmt(rec.get("temp_c_max"), ".1f"),
                    _cell(rec.get("throttled")),
                ]
            )
        L.extend(_md_table(OCR_COLUMNS, rows))
        L.append("")

    proj = stages.get("projection")
    if proj:
        L.append(f"## Stage C - {proj['n_pages']}-page projection (two-stage routing)")
        L.append("")
        L.append(proj["assumption"] + ".")
        L.append("")
        L.extend(
            _md_table(
                ["scenario", "minutes"],
                [
                    [
                        f"tesseract only (all {proj['n_pages']} pages, "
                        f"eff={_fmt(proj['tess_eff_s_per_page'])} s/page)",
                        _fmt(proj["tess_only_min"], ".1f"),
                    ],
                    [
                        f"two-stage: tesseract all + RapidOCR on {proj['rapid_share']:.0%} "
                        f"(eff tess={_fmt(proj['tess_eff_s_per_page'])}, "
                        f"rapid={_fmt(proj['rapid_eff_s_per_page'])} s/page)",
                        _fmt(proj["two_stage_min"], ".1f"),
                    ],
                    [
                        "both engines on 100% of the pages",
                        _fmt(proj["both_engines_100_min"], ".1f"),
                    ],
                    [
                        "RapidOCR on the escalated share only (partial, no stage 1)",
                        _fmt(proj["rapid_share_only_min"], ".1f"),
                    ],
                ],
            )
        )
        missing = [
            name
            for name, key in (
                ("tesseract", "tess_eff_s_per_page"),
                ("rapidocr", "rapid_eff_s_per_page"),
            )
            if proj.get(key) is None
        ]
        if missing:
            L.append("")
            L.append(
                "n/a = the rate for "
                + " and ".join(missing)
                + " was not measured on this host (engine unavailable); run it where the "
                "engine exists."
            )
        L.append("")

    e2e = stages.get("lan_e2e")
    if e2e:
        L.append("## Stage D - live LAN end-to-end (Pi -> lan_ocr server)")
        L.append("")
        if e2e.get("skipped"):
            L.append("**SKIPPED:** " + e2e["skipped"])
        else:

            def _pair(a: str, b: str, spec: str) -> str:
                return f"{_fmt(e2e.get(a), spec)} / {_fmt(e2e.get(b), spec)}"

            L.extend(
                _md_table(
                    ["field", "value"],
                    [
                        ["server", e2e["url"]],
                        ["protocol_version", _cell(e2e.get("protocol_version"))],
                        [
                            "server_engines",
                            json.dumps(e2e.get("server_engines", {}), sort_keys=True),
                        ],
                        ["engine / concurrency", f"{e2e.get('engine')} / {e2e.get('concurrency')}"],
                        ["net_rtt_ms", _fmt(e2e.get("net_rtt_ms"), ".2f")],
                        [
                            "pages (sent/ok/errors)",
                            f"{e2e.get('n_pages')} / {e2e.get('n_ok')} / {e2e.get('n_errors')}",
                        ],
                        ["http_429", _cell(e2e.get("http_429"))],
                        ["queued_ms p50/p90", _pair("queued_ms_p50", "queued_ms_p90", ".1f")],
                        ["server_ms p50/p90", _pair("server_ms_p50", "server_ms_p90", ".1f")],
                        ["wall s p50/p90", _pair("wall_p50_s", "wall_p90_s", ".3f")],
                        ["total wall s", _fmt(e2e.get("wall_s"), ".2f")],
                        ["eff s/page", _fmt(e2e.get("eff_s_per_page"), ".3f")],
                        ["peak_rss_mb", _fmt(e2e.get("peak_rss_mb"), ".0f")],
                        [
                            "temp_c_max / throttled",
                            f"{_fmt(e2e.get('temp_c_max'), '.1f')} / {_cell(e2e.get('throttled'))}",
                        ],
                    ],
                )
            )
        L.append("")
    L.append(f"generated: {meta['generated']} (elapsed {meta['elapsed_s']} s)")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _csv_ints(s: str) -> list[int]:
    return [int(x) for x in (t.strip() for t in s.split(",")) if x]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="bench_ocr_service",
        description="EliteBook + Pi OCR-service throughput benchmark (ticket 313 / S-3)",
    )
    ap.add_argument("--mode", choices=["all", "render", "ocr", "lan-e2e"], default="all")
    ap.add_argument("--pages", type=Path, default=DEFAULT_PAGES, help="the ocr_pages.jsonl set")
    ap.add_argument("--png-dir", type=Path, default=DEFAULT_PNG_DIR)
    ap.add_argument("--corpus-dir", type=Path, default=DEFAULT_CORPUS_DIR, help="PDFs for stage A")
    ap.add_argument("--limit-pages", type=int, default=0, help="only the first N rows (0 = all)")
    ap.add_argument(
        "--synthetic", action="store_true", help="built-in tiny page set; runs anywhere"
    )
    ap.add_argument(
        "--synthetic-pages",
        type=int,
        default=DEFAULT_SYNTHETIC_PAGES,
        help="pages in the synthetic set",
    )
    ap.add_argument("--dpi", default=",".join(str(d) for d in DEFAULT_DPIS))
    ap.add_argument("--compress-levels", default=",".join(str(c) for c in DEFAULT_COMPRESS_LEVELS))
    ap.add_argument("--render-workers", default=",".join(str(w) for w in DEFAULT_RENDER_WORKERS))
    ap.add_argument("--ocr-workers", default=",".join(str(w) for w in DEFAULT_OCR_WORKERS))
    ap.add_argument("--ocr-repeats", type=int, default=1, help="repeat each page N times (stage B)")
    ap.add_argument("--projection-pages", type=int, default=DEFAULT_PROJECTION_PAGES)
    ap.add_argument(
        "--rapid-share", type=float, default=DEFAULT_RAPID_SHARE, help="two-stage share, 0..1"
    )
    ap.add_argument("--rapid-limit-side-len", type=int, default=960)
    ap.add_argument("--rapid-threads", type=int, default=DEFAULT_RAPID_THREADS)
    ap.add_argument("--e2e-url", default=None, help="default http://127.0.0.1:<PORT_OCR>")
    ap.add_argument("--e2e-engine", default="tesseract", choices=list(OCR_ENGINES))
    ap.add_argument("--e2e-concurrency", type=int, default=4)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--out-name", default=None, help="base name (default: timestamped)")
    ap.add_argument("--no-progress", action="store_true")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    dpis = _csv_ints(args.dpi)
    t0 = time.time()

    if args.synthetic:
        rows = synthetic_rows(args.synthetic_pages)
        pages_file = Path("<synthetic built-in set>")
        png_dir = args.png_dir
        corpus_dir = args.corpus_dir
    else:
        try:
            rows = load_rows(args.pages, args.limit_pages)
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        pages_file = args.pages
        png_dir = args.png_dir
        corpus_dir = args.corpus_dir
    if not rows:
        print("no page rows to benchmark", file=sys.stderr)
        return 2

    engines = detect_engines()
    meta: dict[str, Any] = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "elapsed_s": 0.0,
        "mode": args.mode,
        "synthetic": bool(args.synthetic),
        "pages_file": str(pages_file),
        "n_pages": len(rows),
        "png_dir": str(png_dir),
        "corpus_dir": str(corpus_dir),
        "host": host_info(),
        "engines": engine_versions(engines),
    }
    tess = engines["tesseract"]
    tess_label = f"yes({tess['kind']})" if tess["available"] else "NO"
    rapid_label = "yes" if engines["rapidocr"]["available"] else "NO"
    pdfium_label = "yes" if engines["pdfium"]["available"] else "NO"
    print(
        f"bench: {len(rows)} pages | host={meta['host']['cpu_model']} "
        f"py={meta['host']['python']} | tesseract={tess_label} "
        f"| rapidocr={rapid_label} | pdfium={pdfium_label}",
        file=sys.stderr,
    )

    synthetic_pdf: Path | None = None
    tmp_pdf: Path | None = None
    if args.synthetic:
        import tempfile as _tempfile

        fd, tmp_name = _tempfile.mkstemp(suffix=".pdf", prefix="bench_ocr_service_syn_")
        with os.fdopen(fd, "wb") as fh:
            fh.write(build_synthetic_pdf(args.synthetic_pages))
        tmp_pdf = Path(tmp_name)
        synthetic_pdf = tmp_pdf

    stages: dict[str, Any] = {}
    progress = not args.no_progress
    try:
        # stage A
        if args.mode in ("all", "render"):
            targets = stage_a_targets(rows, corpus_dir, synthetic_pdf)
            stages["render"] = run_render_stage(
                targets,
                dpis,
                _csv_ints(args.compress_levels),
                _csv_ints(args.render_workers),
                engines["pdfium"]["available"],
                progress,
            )
        # stage B
        if args.mode in ("all", "ocr"):
            pngs_by_dpi: dict[int, dict[str, bytes]] = {}
            for dpi in dpis:
                pngs_by_dpi[dpi] = load_stage_b_pngs(rows, dpi, png_dir, corpus_dir, synthetic_pdf)
                if progress:
                    print(
                        f"stage B dpi={dpi}: {len(pngs_by_dpi[dpi])}/{len(rows)} PNGs loaded",
                        file=sys.stderr,
                    )
            stages["ocr"] = run_ocr_stage(
                pngs_by_dpi,
                engines,
                dpis,
                _csv_ints(args.ocr_workers),
                args.ocr_repeats,
                args.rapid_limit_side_len,
                args.rapid_threads,
                progress,
            )
        # stage C: projection from the measured effective rates (best = most
        # workers measured for each engine)
        if args.mode in ("all", "ocr", "render"):

            def best_eff(engine_name: str) -> float | None:
                vals = [
                    r["eff_s_per_page"]
                    for r in stages.get("ocr", [])
                    if r.get("engine") == engine_name
                    and r.get("skipped") is None
                    and r.get("eff_s_per_page")
                ]
                return min(vals) if vals else None

            stages["projection"] = project_pages(
                best_eff("tesseract"),
                best_eff("rapidocr"),
                args.projection_pages,
                args.rapid_share,
            )
        # stage D
        if args.mode == "lan-e2e":
            url = args.e2e_url or f"http://127.0.0.1:{ocr_protocol.PORT_OCR}"
            dpi_send = dpis[0]
            png_map = load_stage_b_pngs(rows, dpi_send, png_dir, corpus_dir, synthetic_pdf)
            pngs = [(pid, png, dpi_send) for pid, png in png_map.items()]
            token = resolve_token()
            lo, hi = ocr_protocol.DPI_HINT_RANGE
            if not (lo <= dpi_send <= hi):
                stages["lan_e2e"] = {
                    "mode": "lan-e2e",
                    "url": url,
                    "skipped": (
                        f"dpi {dpi_send} outside the contract's DPI_HINT_RANGE "
                        f"({lo}..{hi}) - the server would reject X-OCR-Options"
                    ),
                }
            else:
                print(
                    f"lan-e2e: {len(pngs)} pages @ concurrency {args.e2e_concurrency} -> {url} "
                    f"(token {'present' if token else 'ABSENT'})",
                    file=sys.stderr,
                )
                stages["lan_e2e"] = run_lan_e2e(
                    pngs,
                    url,
                    token,
                    args.e2e_engine,
                    args.e2e_concurrency,
                )
    finally:
        if tmp_pdf is not None:
            tmp_pdf.unlink(missing_ok=True)

    meta["elapsed_s"] = round(time.time() - t0, 1)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    name = args.out_name or f"bench_ocr_service-{time.strftime('%Y%m%d-%H%M%S')}"
    out_json = args.out_dir / f"{name}.json"
    out_md = args.out_dir / f"{name}.md"
    out_json.write_text(
        json.dumps({"meta": meta, "stages": stages}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    md = render_markdown(meta, stages)
    out_md.write_text(md, encoding="utf-8")
    for stage_name, columns in (("render", RENDER_COLUMNS), ("ocr", OCR_COLUMNS)):
        records = [r for r in stages.get(stage_name, []) if r.get("skipped") is None]
        if records:
            (args.out_dir / f"{name}.{stage_name}.csv").write_text(
                records_to_csv(records, columns), encoding="utf-8"
            )
    print(f"wrote {out_json}", file=sys.stderr)
    print(f"wrote {out_md}", file=sys.stderr)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
