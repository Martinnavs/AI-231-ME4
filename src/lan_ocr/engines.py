"""OCR engine runners for the laptop model server (ticket 311, S-1).

Two engines, both in-memory only (zero temp files, zero disk writes):

- :class:`TesseractEngine` runs the ``tesseract`` binary as
  ``tesseract stdin stdout -l <lang> --oem 1 --psm <psm> --dpi <dpi> tsv`` with
  ``OMP_THREAD_LIMIT=1`` (a Tesseract process without that cap silently spawns 4
  OpenMP threads). Per-line confidences come from the TSV: level-5 words with
  ``conf >= 0`` and non-empty text, grouped by ``(block_num, par_num, line_num)``.
  If the binary is missing, tesserocr is used in-process via ``PyTessBaseAPI``
  + ``GetTSVText`` (parsed by the SAME ``parse_tsv_text`` as the binary path;
  one API instance per request - the instances are not thread-safe; its deadline
  cannot be enforced by killing a process, so the binary path is the contract's
  killable path). An in-process API that cannot initialize (no tessdata) degrades
  the engine to unavailable (503), never a startup crash.
- :class:`RapidOcrEngine` runs RapidOCR (PP-OCRv6 small, the model shipped in the
  venv) in a KILLABLE 2-process pool (``intra_op=2, inter_op=1``). A stuck C++
  ONNX call cannot be interrupted inside a Python thread, so the hung worker
  PROCESS is killed and respawned on a timeout. RapidOCR is imported only inside
  the workers, so the server starts without it (the engine then reports
  unavailable and the server answers 503).

The composite ``engine_version`` strings follow ``docs/OCR-SERVICE-CONTRACT.md``
(v1.1) and are validated by ``voice_agent.rag.ocr_protocol``.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import logging
import multiprocessing
import multiprocessing.process
import multiprocessing.queues
import multiprocessing.synchronize
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from multiprocessing import Process
from pathlib import Path
from typing import Any

from voice_agent.rag.ocr_protocol import OcrOptions

logger = logging.getLogger("lan_ocr.engines")

# RapidOCR threading (contract: 2 slots x 2 intra-op threads, inter_op 1)
RAPID_INTRA_OP = 2
RAPID_INTER_OP = 1
# Worker recycling (contract: recycle if RSS grows, e.g. > 1.5 GB or every ~500 pages)
RECYCLE_EVERY_JOBS = 500
RECYCLE_RSS_MB = 1500.0
WORKER_READY_TIMEOUT_S = 120.0


class EngineError(Exception):
    """The engine ran but failed on this image (server maps this to 500)."""


class EngineUnavailable(EngineError):
    """The engine (or one of its workers) is not usable right now (server maps to 503)."""

    def __init__(self, detail: str, retry_after_s: float | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.retry_after_s = retry_after_s


class EngineTimeout(EngineError):
    """The engine exceeded the per-image deadline (server maps to 504)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class EngineOutput:
    """Equal-length ``lines`` / ``confidences`` / ``boxes`` for one image.

    ``confidences`` are in 0..1; ``boxes`` are axis-aligned ``[x0, y0, x1, y1]``
    in input-image pixel coordinates.
    """

    lines: tuple[str, ...]
    confidences: tuple[float, ...]
    boxes: tuple[tuple[int, int, int, int], ...]


class Engine:
    """Interface the server drives: ``available``, ``engine_version``, ``run``."""

    name: str
    core_cost: int = 1

    @property
    def available(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    @property
    def engine_version(self) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def run(self, image: bytes, options: OcrOptions, deadline_s: float) -> EngineOutput:
        raise NotImplementedError


# --------------------------------------------------------------- Tesseract


def _tess_variant_tag(path: Path | None) -> str:
    """The installed traineddata variant tag ('fast'/'best') from its path."""
    if path is None:
        return "fast"
    parts = [p.lower() for p in path.parts]
    if any("best" in p for p in parts):
        return "best"
    return "fast"


# PageSegMode int (the contract's PSM_RANGE 0..13) -> PSM member name, in
# canonical tesseract order. The PSM enum of the available tesserocr builds is a
# C enum (PSM(3) is not constructible), so the int maps by member name.
_PSM_NAMES = (
    "OSD_ONLY",
    "AUTO_OSD",
    "AUTO_ONLY",
    "AUTO",
    "SINGLE_COLUMN",
    "SINGLE_BLOCK_VERT_TEXT",
    "SINGLE_BLOCK",
    "SINGLE_LINE",
    "SINGLE_WORD",
    "CIRCLE_WORD",
    "SINGLE_CHAR",
    "SPARSE_TEXT",
    "SPARSE_TEXT_OSD",
    "RAW_LINE",
)


def _tesserocr_psm(tesserocr: Any, psm: int) -> Any:
    if not 0 <= psm < len(_PSM_NAMES):
        raise EngineError(f"psm {psm} out of range 0..{len(_PSM_NAMES) - 1}")
    return getattr(tesserocr.PSM, _PSM_NAMES[psm])


def _tesserocr_datapath() -> str | None:
    """The tessdata directory for the in-process engine (TESSDATA_PREFIX /
    TESSDATA_PATH); None lets the API try its compiled-in default search."""
    prefix = os.environ.get("TESSDATA_PREFIX") or os.environ.get("TESSDATA_PATH")
    if prefix and Path(prefix).is_dir():
        return prefix
    return None


def _tesserocr_init_kwargs(tesserocr: Any, lang: str, psm: int | None = None) -> dict[str, Any]:
    """Constructor kwargs for ONE PyTessBaseAPI - the same flags as the binary
    path (``--oem 1`` LSTM-only, the requested lang/psm)."""
    kwargs: dict[str, Any] = {"lang": lang, "oem": tesserocr.OEM.LSTM_ONLY}
    if psm is not None:
        kwargs["psm"] = _tesserocr_psm(tesserocr, psm)
    datapath = _tesserocr_datapath()
    if datapath is not None:
        kwargs["path"] = datapath
    return kwargs


def _tesserocr_version(tesserocr: Any) -> str:
    """Bare semver from ``PyTessBaseAPI.Version()`` ('5.5.4'; builds returning a
    full string like 'tesseract v5.3.0 ...' contribute their number)."""
    raw = str(tesserocr.PyTessBaseAPI.Version())
    match = re.search(r"(\d+\.\d+\.\d+)", raw)
    return match.group(1) if match else raw


def aggregate_tsv_rows(rows: Iterable[Mapping[str, Any]]) -> EngineOutput:
    """Group TSV level-5 rows into lines (contract grouping rule).

    A word is a level-5 row with ``conf >= 0`` and non-empty text; lines are the
    distinct ``(block_num, par_num, line_num)`` groups in reading order. A line's
    confidence is the mean of its word confidences / 100; its box is the union of
    the word boxes. An empty page yields empty output.
    """
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    order: list[tuple[str, str, str]] = []
    for row in rows:
        if row.get("level") != "5":
            continue
        text = row.get("text", "")
        try:
            conf = float(row.get("conf", "-1"))
        except (TypeError, ValueError):
            continue
        if conf < 0 or not text:
            continue
        try:
            left, top = int(row.get("left", 0)), int(row.get("top", 0))
            width, height = int(row.get("width", 0)), int(row.get("height", 0))
        except (TypeError, ValueError):
            continue
        key = (row.get("block_num", ""), row.get("par_num", ""), row.get("line_num", ""))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(
            {"conf": conf, "box": (left, top, left + width, top + height), "text": text}
        )
    lines: list[str] = []
    confs: list[float] = []
    boxes: list[tuple[int, int, int, int]] = []
    for key in order:
        words = groups[key]
        confs.append(round(sum(w["conf"] for w in words) / len(words) / 100.0, 4))
        x0 = min(w["box"][0] for w in words)
        y0 = min(w["box"][1] for w in words)
        x1 = max(w["box"][2] for w in words)
        y1 = max(w["box"][3] for w in words)
        boxes.append((x0, y0, x1, y1))
        lines.append(" ".join(w["text"] for w in words))
    return EngineOutput(tuple(lines), tuple(confs), tuple(boxes))


def parse_tsv_text(tsv: str) -> EngineOutput:
    """Parse ``tesseract ... tsv`` output (tab-separated, one header line)."""
    rows: list[dict[str, str]] = []
    for line in tsv.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) < 12:
            continue
        rows.append(
            {
                "level": cols[0],
                "block_num": cols[2],
                "par_num": cols[3],
                "line_num": cols[4],
                "left": cols[6],
                "top": cols[7],
                "width": cols[8],
                "height": cols[9],
                "conf": cols[10],
                "text": cols[11],
            }
        )
    return aggregate_tsv_rows(rows)


class TesseractEngine(Engine):
    """Tesseract via the binary on stdin (killable per request) or tesserocr."""

    name = "tesseract"
    core_cost = 1

    def __init__(self, binary: str | None = None, default_lang: str = "eng") -> None:
        if binary is not None:
            self._bin = binary if Path(binary).is_file() else None
        else:
            self._bin = shutil.which("tesseract")
        self._mode: str | None = None
        self._version = ""
        self._engine_version = ""
        if self._bin:
            self._mode = "binary"
            self._version = self._probe_binary_version()
        else:
            try:
                import tesserocr  # noqa: F401  (lazy: the server starts without it)

                self._version = _tesserocr_version(tesserocr)
                # probe: an API that cannot initialize (e.g. no tessdata) degrades
                # the engine to unavailable (503 on use), never a startup crash
                try:
                    probe = tesserocr.PyTessBaseAPI(
                        **_tesserocr_init_kwargs(tesserocr, default_lang)
                    )
                except Exception:
                    self._version = ""
                else:
                    self._mode = "tesserocr"
                    with suppress(Exception):
                        probe.End()
            except ImportError:
                self._mode = None
                self._version = ""
        if self._mode is not None:
            self._engine_version = self._build_version(default_lang)

    def _probe_binary_version(self) -> str:
        assert self._bin is not None
        try:
            proc = subprocess.run(
                [self._bin, "--version"], capture_output=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        match = re.search(r"tesseract v?(\d+\.\d+\.\d+)", proc.stderr.decode("utf-8", "replace"))
        return match.group(1) if match else ""

    def _traineddata_path(self, lang: str) -> Path | None:
        if self._mode != "binary" or not self._bin:
            prefix = os.environ.get("TESSDATA_PREFIX") or os.environ.get("TESSDATA_PATH")
            if prefix:
                candidate = Path(prefix) / f"{lang}.traineddata"
                return candidate if candidate.is_file() else None
            return None
        try:
            proc = subprocess.run(
                [self._bin, "--print-parameters", "-l", lang],
                capture_output=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        match = re.search(r"Using data from '(.+)'", proc.stderr.decode("utf-8", "replace"))
        if match:
            path = Path(match.group(1))
            if path.is_file():
                return path
        return None

    def _build_version(self, lang: str) -> str:
        path = self._traineddata_path(lang)
        if path is not None:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:8]
        else:  # path undeterminable: deterministic placeholder (documented)
            digest = hashlib.sha256(b"").hexdigest()[:8]
        return f"tesseract-{self._version}/{lang}-{_tess_variant_tag(path)}-{digest}"

    @property
    def available(self) -> bool:
        return self._mode is not None

    @property
    def engine_version(self) -> str:
        return self._engine_version

    def run(self, image: bytes, options: OcrOptions, deadline_s: float) -> EngineOutput:
        if self._mode is None:
            raise EngineUnavailable("tesseract not loaded")
        if self._mode == "binary":
            return self._run_binary(image, options, deadline_s)
        return self._run_tesserocr(image, options)

    def _run_binary(self, image: bytes, options: OcrOptions, deadline_s: float) -> EngineOutput:
        assert self._bin is not None
        env = dict(os.environ)
        env["OMP_THREAD_LIMIT"] = "1"  # one engine thread per process (contract)
        cmd = [
            self._bin,
            "stdin",
            "stdout",
            "-l",
            options.lang,
            "--oem",
            "1",
            "--psm",
            str(options.psm),
            "--dpi",
            str(options.dpi_hint),
            "tsv",
        ]
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
            )
        except OSError as exc:
            raise EngineUnavailable("tesseract failed to start") from exc
        try:
            out, _ = proc.communicate(input=image, timeout=deadline_s)
        except subprocess.TimeoutExpired:
            # kill the stuck process (contract: 504 kills and respawns the worker)
            proc.kill()
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=10)
            raise EngineTimeout(
                f"tesseract exceeded the {deadline_s:.0f} s per-image timeout; "
                "worker killed and respawned"
            ) from None
        if proc.returncode != 0:
            raise EngineError("tesseract exited with an error")
        return parse_tsv_text(out.decode("utf-8", "replace"))

    def _run_tesserocr(self, image: bytes, options: OcrOptions) -> EngineOutput:
        import io

        import tesserocr  # lazy (type: ignore[import-untyped])
        from PIL import Image

        # one API instance per request: the instances have no internal lock
        try:
            api = tesserocr.PyTessBaseAPI(
                **_tesserocr_init_kwargs(tesserocr, options.lang, options.psm)
            )
        except Exception:
            raise EngineUnavailable(
                f"tesseract could not initialize for lang {options.lang!r} (no tessdata?)"
            ) from None
        try:
            api.SetSourceResolution(options.dpi_hint)  # the --dpi flag of the binary path
            api.SetImage(Image.open(io.BytesIO(image)))
            tsv = api.GetTSVText(0)  # the same TSV the binary path emits
        finally:
            with suppress(Exception):
                api.End()
        return parse_tsv_text(tsv)  # the SAME grouping rule as the binary path


def _suppress() -> _SuppressedExit:
    return _SuppressedExit()


class _SuppressedExit:
    """Swallow any exception from cleanup calls (queue puts, process joins, ...)."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> bool:
        return True


# --------------------------------------------------------------- RapidOCR


def _rapidocr_detect() -> tuple[str, Path, Path] | None:
    """(package version, det model path, rec model path) or None.

    Uses ``find_spec``/metadata only: importing rapidocr is deferred to the
    workers so the server can start without it.
    """
    try:
        spec = importlib.util.find_spec("rapidocr")
        version = importlib.metadata.version("rapidocr")
    except (ImportError, ModuleNotFoundError, importlib.metadata.PackageNotFoundError):
        return None
    if spec is None or spec.origin is None:
        return None
    models = Path(spec.origin).parent / "models"
    if not models.is_dir():
        return None
    det = rec = None
    for f in sorted(models.glob("*.onnx")):
        if "det" in f.name.lower():
            det = f
        elif "rec" in f.name.lower():
            rec = f
    if det is None or rec is None:
        return None
    return version, det, rec


def _model_ident(det_stem: str, rec_stem: str) -> str:
    """'PP-OCRv6_det_small' + 'PP-OCRv6_rec_small' -> 'PP-OCRv6_det_small+rec_small'."""

    def parts(stem: str) -> tuple[str, str, str]:
        m = re.match(r"^(?:(.*?)[_-])?(det|rec)_(\w+)$", stem)
        if m:
            return (m.group(1) or "", m.group(2), m.group(3))
        return (stem, "", "")

    db, dk, ds = parts(det_stem)
    rb, rk, rs = parts(rec_stem)
    if db == rb and dk == "det" and rk == "rec" and ds == rs:
        return f"{db}_det_{ds}+rec_{ds}"
    return f"{det_stem}+{rec_stem}"


def _rss_mb(proc: Process) -> float:
    try:
        status = (Path("/proc") / str(proc.pid) / "status").read_text()
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def _rapidocr_worker_main(
    req_q: multiprocessing.queues.Queue[Any],
    res_q: multiprocessing.queues.Queue[Any],
    ready: multiprocessing.synchronize.Event,
    det_path: str,
    rec_path: str,
) -> None:
    """One killable RapidOCR worker: loads the models, then serves jobs forever.

    Results go to the shared ``res_q`` tagged with the job's ``seq``; the
    parent's reader thread routes each result to the request that owns it, so
    concurrent requests never consume each other's results. ``ready`` is set
    only after a model build succeeds; a load failure exits without setting it,
    so the parent marks the engine unavailable.
    """
    try:
        from rapidocr import RapidOCR  # lazy: in the worker process only

        cache: dict[tuple[int, str], Any] = {}

        def build(limit_side_len: int, limit_type: str) -> Any:
            key = (limit_side_len, limit_type)
            if key not in cache:
                cache[key] = RapidOCR(
                    params={
                        "Global.use_cls": False,
                        "Det.limit_side_len": limit_side_len,
                        "Det.limit_type": limit_type,
                        "Global.return_word_box": False,
                        "EngineConfig.onnxruntime.intra_op_num_threads": RAPID_INTRA_OP,
                        "EngineConfig.onnxruntime.inter_op_num_threads": RAPID_INTER_OP,
                    }
                )
            return cache[key]

        build(960, "max")  # warm the default config before reporting ready
        ready.set()
        while True:
            item = req_q.get()
            if item is None:
                break
            seq, png, limit_side_len, limit_type = item
            try:
                res = build(limit_side_len, limit_type)(png)
                boxes: list[list[int]] = []
                if res.boxes is not None:
                    for poly in res.boxes.tolist():
                        xs = [int(round(p[0])) for p in poly]
                        ys = [int(round(p[1])) for p in poly]
                        boxes.append([min(xs), min(ys), max(xs), max(ys)])
                texts = [str(t) for t in res.txts]
                scores = [float(s) for s in res.scores]
                res_q.put((seq, True, (texts, scores, boxes)))
            except Exception as exc:  # a worker error is a 500 for that image, not a crash
                res_q.put((seq, False, type(exc).__name__))
    except Exception:
        logger.warning("rapidocr worker failed to load models", exc_info=True)


@dataclass
class _Worker:
    proc: Process
    req_q: multiprocessing.queues.Queue[Any]
    ready: multiprocessing.synchronize.Event
    jobs_done: int = 0
    busy: bool = False


class RapidOcrEngine(Engine):
    """RapidOCR in a killable process pool (default: 2 workers, PP-OCRv6 small)."""

    name = "rapidocr"
    core_cost = 2

    def __init__(
        self,
        n_workers: int = 2,
        worker_main: Callable[..., None] | None = None,
        force: bool = False,
        recycle_every: int = RECYCLE_EVERY_JOBS,
        recycle_rss_mb: float = RECYCLE_RSS_MB,
    ) -> None:
        self._n_workers = n_workers
        self._worker_main = worker_main or _rapidocr_worker_main
        self._recycle_every = recycle_every
        self._recycle_rss_mb = recycle_rss_mb
        self._ctx = multiprocessing.get_context()
        self._res_q = self._ctx.Queue()
        self._workers: list[_Worker] = []
        self._results: dict[int, tuple[bool, Any]] = {}
        self._res_cond = threading.Condition()
        self._reader: threading.Thread | None = None
        self._stopped = False
        self._det_path: Path | None = None
        self._rec_path: Path | None = None
        self._version = ""
        self._engine_version = ""
        self._available = False
        if force:  # tests with a fake worker_main: no real package needed
            self._available = True
            self._version = "0.0.0"
            self._engine_version = "rapidocr-0.0.0/fake+fake-01234567"
            return
        found = _rapidocr_detect()
        if found is None:
            return
        self._version, self._det_path, self._rec_path = found
        det_digest = hashlib.sha256(self._det_path.read_bytes()).hexdigest()
        rec_digest = hashlib.sha256(self._rec_path.read_bytes()).hexdigest()
        hash8 = hashlib.sha256((det_digest + rec_digest).encode("ascii")).hexdigest()[:8]
        self._engine_version = (
            f"rapidocr-{self._version}/"
            f"{_model_ident(self._det_path.stem, self._rec_path.stem)}-{hash8}"
        )
        self._available = True

    @property
    def available(self) -> bool:
        return self._available

    @property
    def engine_version(self) -> str:
        return self._engine_version

    def start(self, ready_timeout_s: float = WORKER_READY_TIMEOUT_S) -> None:
        """Spawn the worker pool; wait for every worker to load its models."""
        if not self._available or self._workers:
            return
        for _ in range(self._n_workers):
            self._spawn_worker()
        deadline = time.monotonic() + ready_timeout_s
        for w in self._workers:
            if not w.ready.wait(max(0.1, deadline - time.monotonic())):
                self._kill_worker(w)
                self._available = False
                raise EngineUnavailable("rapidocr worker did not load its models in time")
        self._reader = threading.Thread(
            target=self._reader_loop, name="lan-ocr-rapid-results", daemon=True
        )
        self._reader.start()
        logger.info("rapidocr pool ready: %d workers", len(self._workers))

    def _reader_loop(self) -> None:
        """Route each worker result to the request that owns it (by seq)."""
        while not self._stopped:
            try:
                seq, ok, payload = self._res_q.get(timeout=0.25)
            except queue.Empty:
                continue
            with self._res_cond:
                self._results[seq] = (ok, payload)
                self._res_cond.notify_all()

    def _spawn_worker(self) -> _Worker:
        req_q = self._ctx.Queue()
        ready = self._ctx.Event()
        args: tuple[object, ...] = (req_q, self._res_q, ready)
        if self._det_path is not None and self._rec_path is not None:
            args = args + (str(self._det_path), str(self._rec_path))
        proc = self._ctx.Process(
            target=self._worker_main,
            args=args,
            daemon=True,
            name=f"lan-ocr-rapid-{time.monotonic_ns()}",
        )
        proc.start()
        worker = _Worker(proc=proc, req_q=req_q, ready=ready)
        self._workers.append(worker)
        return worker

    def _kill_worker(self, w: _Worker) -> None:
        self._workers.remove(w)
        self._reap(w.proc)

    @staticmethod
    def _reap(proc: Process) -> None:
        """Kill a worker process and reap it, even if a scheduler SIGSTOPped it.

        On throttled machines (e.g. the HPC job scheduler) a SIGKILLed child can
        stay in a stopped state until it is continued; SIGCONT unblocks the kill.
        """
        import signal

        if proc.is_alive():
            proc.kill()
        with _suppress():
            proc.join(timeout=10)  # join reaps like wait (typeshed's Process lacks wait)
        if proc.is_alive():
            pid = proc.pid
            if pid is not None:
                with _suppress():
                    os.kill(pid, signal.SIGCONT)
            with _suppress():
                proc.join(timeout=10)

    def _free_worker(self) -> _Worker | None:
        for w in self._workers:
            if not w.busy and w.ready.is_set():
                return w
        return None

    def run(self, image: bytes, options: OcrOptions, deadline_s: float) -> EngineOutput:
        if not self._available:
            raise EngineUnavailable("rapidocr not loaded")
        worker = self._free_worker()
        if worker is None:
            if any(w.ready.is_set() for w in self._workers):
                raise EngineUnavailable("rapidocr workers busy")  # cannot happen under the gate
            raise EngineUnavailable("rapidocr worker pool is reloading", retry_after_s=5)
        seq = int(time.monotonic_ns())
        worker.busy = True
        worker.req_q.put((seq, image, options.limit_side_len, options.limit_type))
        t0 = time.monotonic()
        try:
            with self._res_cond:
                while seq not in self._results:
                    remaining = deadline_s - (time.monotonic() - t0)
                    if remaining <= 0:
                        break
                    self._res_cond.wait(remaining)
                result = self._results.pop(seq, None)  # a late result after the deadline: dropped
            if result is None:
                self._kill_and_respawn(worker)
                raise EngineTimeout(
                    f"rapidocr exceeded the {deadline_s:.0f} s per-image timeout; "
                    "worker killed and respawned"
                )
            ok, payload = result
            if not ok:
                raise EngineError(f"rapidocr worker error: {payload}")
            texts, scores, boxes = payload
            return EngineOutput(
                lines=tuple(texts),
                confidences=tuple(scores),
                boxes=tuple(tuple(b) for b in boxes),
            )
        finally:
            worker.busy = False
            if worker in self._workers:
                worker.jobs_done += 1
                self._maybe_recycle(worker)

    def _kill_and_respawn(self, w: _Worker) -> None:
        logger.warning("killing hung rapidocr worker pid=%s and respawning", w.proc.pid)
        self._kill_worker(w)
        self._spawn_worker()

    def _maybe_recycle(self, w: _Worker) -> None:
        if w.jobs_done % self._recycle_every != 0 and _rss_mb(w.proc) <= self._recycle_rss_mb:
            return
        rss = _rss_mb(w.proc)
        logger.info("recycling rapidocr worker (jobs=%d, rss=%.0f MB)", w.jobs_done, rss)
        self._kill_and_respawn(w)

    def stop(self) -> None:
        self._stopped = True
        for w in list(self._workers):
            with _suppress():
                w.req_q.put(None)
            w.proc.join(5)
            if w.proc.is_alive():
                self._reap(w.proc)
        self._workers.clear()
        self._available = False
        if self._reader is not None:
            self._reader.join(5)
            self._reader = None
