"""The laptop OCR model server (ticket 311, S-1).

A thin, stateless single-image HTTP service over stdlib (no new dependencies):

- ``GET /v1/health``  -> the health object from ``ocr_protocol``
- ``POST /v1/ocr?engine=tesseract|rapidocr`` with a raw PNG/JPEG body -> the OCR
  response from ``ocr_protocol`` (boxes always present, v1.1)

Implements the locked contract (``docs/OCR-SERVICE-CONTRACT.md`` v1.1) on top of
the shared schema module ``src/voice_agent/rag/ocr_protocol.py`` (imported, never
re-declared): bearer auth on EVERY route (``hmac.compare_digest``, refused file
mode ``& 0o077 != 0``, refused ``0.0.0.0``/``::`` binds), the unified error JSON
``{"error", "detail", "retry_after_s"}``, ``Content-Length <= 12 MiB`` checked
BEFORE reading the body, the 25 MP / 6000 px dimension guard, the weighted
4-core gate (tesseract weight 1, rapidocr weight 2; ``max_queued=8`` immediate
429, 15 s waiter cap), the 60 s per-image engine timeout, ``max_connections=16``,
in-memory only (zero temp files, zero image/text in logs) and
``Cache-Control: no-store`` on every response.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from lan_ocr.engines import Engine, EngineError, EngineTimeout, EngineUnavailable
from voice_agent.rag.ocr_protocol import (
    BODY_READ_TIMEOUT_S,
    CORE_BUDGET,
    DETAIL_MAX_LEN,
    ENGINE_TIMEOUT_S,
    ENGINES,
    ERROR_CODES,  # noqa: F401  (re-exported for tests)
    MAX_CONNECTIONS,
    MAX_IMAGE_BYTES,
    MAX_PIXELS,
    MAX_QUEUE_WAIT_S,
    MAX_QUEUED,
    MAX_SIDE_PX,
    PORT_OCR,
    PROTOCOL_VERSION,
    SERVICE_NAME,
    EngineHealth,
    ErrorResponse,
    HealthResponse,
    OcrOptions,
    ProtocolError,
    parse_options,
)

logger = logging.getLogger("lan_ocr.server")

Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # the PNG-bomb guard (contract)

# Suggested Retry-After values (contract: 429 waits are 1..15 s)
QUEUE_FULL_RETRY_AFTER_S = 2.0
WAITER_TIMEOUT_RETRY_AFTER_S = 5.0

TOKEN_ENV = "LAN_SPEECH_TOKEN"
DEFAULT_TOKEN_FILE = Path.home() / ".config" / "lan_speech_token"

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8"


def load_token(env_token: str | None = None, token_file: str | Path | None = None) -> str:
    """The ONE shared LAN token: ``$LAN_SPEECH_TOKEN`` or the token file.

    The file must be 0600 or stricter (any group/other bit refuses startup).
    Never passed on argv, never logged, never written anywhere.
    """
    if env_token:
        return env_token
    path = Path(token_file) if token_file is not None else DEFAULT_TOKEN_FILE
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        raise FileNotFoundError(f"no token file {path}: create one (docs/PI-BRIDGE.md)") from None
    if mode & 0o077:
        bits = oct(mode & 0o777)
        raise PermissionError(f"token file {path} has group/other bits ({bits}): must be 0600")
    token = path.read_text().strip()
    if not token:
        raise ValueError(f"token file {path} is empty")
    return token


def physical_core_count() -> int:
    """Physical cores via sysfs topology (Linux), falling back to cpu_count()."""
    logical = os.cpu_count() or 1
    try:
        core_ids: set[str] = set()
        for cpu in sorted(Path("/sys/devices/system/cpu").glob("cpu[0-9]*")):
            try:
                core_ids.add((cpu / "topology" / "core_id").read_text().strip())
            except OSError:
                continue
        if core_ids:
            return max(1, len(core_ids))
    except OSError:
        pass
    return logical


@dataclass(frozen=True)
class AcquireResult:
    """Outcome of a gate acquire: granted (with queue time) or rejected (with reason)."""

    ok: bool
    queued_ms: int = 0
    reason: str | None = None  # "full" (queue cap) or "timeout" (waiter cap)


class WeightedCoreGate:
    """The shared weighted core-budget semaphore with a bounded FIFO wait queue.

    ``budget`` core units total; each engine request costs its weight (tesseract
    1, rapidocr 2). At most ``max_queued`` requests may wait; beyond that the
    request is rejected immediately (429), and a waiter that still has no unit
    after ``max_wait_s`` seconds also gets 429. FIFO first-fit: waiters are
    granted oldest-first, skipping a waiter that does not yet fit. A
    lower-weight request may never take units from an OLDER higher-weight
    waiter (see :meth:`_bypasses_higher_weight`) - plain FIFO first-fit
    starves the 2-core engine under a continuous stream of 1-core jobs.
    """

    def __init__(
        self,
        budget: int = CORE_BUDGET,
        max_queued: int = MAX_QUEUED,
        max_wait_s: float = MAX_QUEUE_WAIT_S,
    ) -> None:
        self._budget = budget
        self._free = budget
        self._cond = threading.Condition()
        self._waiters: deque[_Waiter] = deque()
        self._max_queued = max_queued
        self._max_wait_s = max_wait_s
        self._peak_used = 0

    @property
    def budget(self) -> int:
        return self._budget

    @property
    def free_units(self) -> int:
        with self._cond:
            return self._free

    @property
    def peak_used_units(self) -> int:
        """High-water mark of concurrently held core units (load-test assertion)."""
        with self._cond:
            return self._peak_used

    def _bypasses_higher_weight(self, weight: int, before: int) -> bool:
        """True if taking ``weight`` units at position ``before`` would bypass
        an older waiter of strictly higher weight.

        That bypass is what starves the 2-core engine: under a continuous
        stream of 1-core jobs each freed unit (one at a time) is consumed by
        the next 1-core request before the older 2-core waiter can see two
        free units - measured in the 311b load run, 17 of 400 requests hit
        the 15 s wait cap, all of them starved like this. The rule: a
        lower-weight request may not run ahead of an older higher-weight one;
        equal-weight order stays FIFO.
        """
        return any(self._waiters[j].weight > weight for j in range(before))

    def acquire(self, engine: str, weight: int) -> AcquireResult:
        t0 = time.monotonic()
        waiter: _Waiter | None = None
        with self._cond:
            # the fast path is a grant at the tail of the queue, so it is
            # subject to the same no-bypass rule as _grant
            if self._free >= weight and not self._bypasses_higher_weight(
                weight, len(self._waiters)
            ):
                self._take(weight)
                return AcquireResult(True)
            if len(self._waiters) >= self._max_queued:
                return AcquireResult(False, reason="full")
            waiter = _Waiter(engine, weight)
            self._waiters.append(waiter)
        waiter.event.wait(self._max_wait_s)  # the cond is released while waiting
        with self._cond:
            if waiter in self._waiters:
                # Still queued: the wait expired before any grant, so we hold no
                # units. The membership check (not the event flag) decides the
                # outcome, because a grant that lands in the same instant the
                # wait times out has already removed us from the queue AND taken
                # our units - on the flag we would report timeout and LEAK the
                # budget forever (the server then 429s everything, slowly).
                self._waiters.remove(waiter)
                return AcquireResult(False, reason="timeout")
            # _grant removed us from the queue; _grant only removes waiters it
            # grants (it has taken our units), so this is the granted path.
        return AcquireResult(True, queued_ms=int((time.monotonic() - t0) * 1000))

    def release(self, engine: str, weight: int) -> None:
        with self._cond:
            self._free += weight
            self._grant()

    def _take(self, weight: int) -> None:
        self._free -= weight
        self._peak_used = max(self._peak_used, self._budget - self._free)

    def _grant(self) -> None:
        i = 0
        while i < len(self._waiters):
            waiter = self._waiters[i]
            if self._free >= waiter.weight and not self._bypasses_higher_weight(waiter.weight, i):
                del self._waiters[i]
                self._take(waiter.weight)
                waiter.event.set()
                continue  # next waiter at the same index
            i += 1

    def queue_depth(self, engine: str) -> int:
        with self._cond:
            return sum(1 for w in self._waiters if w.engine == engine)


@dataclass
class _Waiter:
    engine: str
    weight: int
    event: threading.Event = field(default_factory=threading.Event)


def _error_body(code: str, detail: str, retry_after_s: float | None = None) -> dict[str, Any]:
    """The ONE unified error shape (built through the shared schema module)."""
    return ErrorResponse(
        error=code, detail=detail[:DETAIL_MAX_LEN] or "error", retry_after_s=retry_after_s
    ).to_dict()


def _health(
    engines: dict[str, Engine],
    gate: WeightedCoreGate,
    started_at: float,
) -> HealthResponse:
    """The /v1/health object. ``max_*`` always report the locked protocol
    constants (the shared validator rejects any drift, so a runtime override of
    the caps must not leak into health); an engine that never loaded reports
    ``available: false`` with its configured slot count (the protocol parser
    requires slots >= 1) and an empty engine_version."""
    engines_out: dict[str, EngineHealth] = {}
    for name in ENGINES:
        eng = engines[name]
        engines_out[name] = EngineHealth(
            available=eng.available,
            engine_version=eng.engine_version if eng.available else "",
            slots=CORE_BUDGET // eng.core_cost,
            core_cost=eng.core_cost,
        )
    return HealthResponse(
        ok=True,
        service=SERVICE_NAME,
        version=PROTOCOL_VERSION,
        engines=engines_out,
        queue={name: gate.queue_depth(name) for name in ENGINES},
        physical_cores=physical_core_count(),
        logical_cpus=os.cpu_count() or 1,
        core_budget=CORE_BUDGET,
        max_image_bytes=MAX_IMAGE_BYTES,
        max_side_px=MAX_SIDE_PX,
        max_pixels=MAX_PIXELS,
        max_queued=MAX_QUEUED,
        max_queue_wait_s=MAX_QUEUE_WAIT_S,
        uptime_s=round(time.monotonic() - started_at, 2),
    )


class _OcrHTTPServer(ThreadingHTTPServer):
    """The ThreadingHTTPServer carrying the OCR service state (set in OcrServer.start)."""

    ocr_secret: bytes
    ocr_engines: dict[str, Engine]
    ocr_gate: WeightedCoreGate
    ocr_timeout_s: float
    ocr_max_conns: int
    ocr_max_queued: int
    ocr_max_queue_wait_s: float
    ocr_started_at: float
    ocr_active: int = 0


class _Handler(BaseHTTPRequestHandler):  # self.server is an _OcrHTTPServer at runtime
    """One request per connection (Connection: close on every response).

    The BaseHTTPRequestHandler request line/headers are already parsed when
    ``do_*`` runs; the body is read only after auth + caps, so 401/413 pre-read
    rejections never touch the body.
    """

    server_version = "ocr"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30  # socket timeout for the request line/headers (slow-loris guard)

    @property
    def _srv(self) -> _OcrHTTPServer:
        """The bound server, narrowed to its OCR state (set in OcrServer.start)."""
        server = self.server
        assert isinstance(server, _OcrHTTPServer)
        return server

    # --- plumbing ----------------------------------------------------------

    def _log(
        self,
        status: int,
        t0: float,
        req_id: str,
        engine: str,
        nbytes: int,
        sha12: str | None,
        queued_ms: int,
    ) -> None:
        # contract: log only {ts, req_id, engine, bytes, sha256[:12], status, queued_ms, ms}
        # - never the Authorization header, never query params, never image/text
        logger.info(
            json.dumps(
                {
                    "ts": time.time(),
                    "req_id": req_id,
                    "engine": engine,
                    "bytes": nbytes,
                    "sha256": sha12,
                    "status": status,
                    "queued_ms": queued_ms,
                    "ms": int((time.monotonic() - t0) * 1000),
                }
            )
        )

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # the default would log the request line (query params) and the peer
        return

    def _send_json(self, status: int | HTTPStatus, obj: dict[str, Any]) -> None:
        code = int(status)
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        retry = obj.get("retry_after_s")
        if isinstance(retry, (int, float)) and retry is not None:
            self.send_header("Retry-After", str(retry))
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(data)

    def _error(
        self, status: int, code: str, detail: str, retry_after_s: float | None = None
    ) -> None:
        self._send_json(status, _error_body(code, detail, retry_after_s))

    def _authorized(self) -> bool:
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith("Bearer "):
            return False
        given = auth[len("Bearer ") :].encode("utf-8", "surrogateescape")
        return hmac.compare_digest(given, self._srv.ocr_secret)

    # --- dispatch ----------------------------------------------------------

    def _dispatch(self, method: str) -> None:
        t0 = time.monotonic()
        req_id = uuid.uuid4().hex[:8]
        status = 500
        engine = ""
        nbytes = 0
        sha12: str | None = None
        queued_ms = 0
        srv = self._srv
        if srv.ocr_active >= srv.ocr_max_conns:
            self.close_connection = True
            return  # hard connection cap: drop (no error shape is defined for this)
        srv.ocr_active += 1
        try:
            if not self._authorized():
                status = 401
                self._error(401, "unauthorized", "missing or invalid bearer token")
                return
            url = urlsplit(self.path)
            path = url.path
            if path == "/v1/health":
                if method != "GET":
                    status = 405
                    self._error(405, "method_not_allowed", "use GET /v1/health")
                else:
                    status = 200
                    health = _health(srv.ocr_engines, srv.ocr_gate, srv.ocr_started_at)
                    self._send_json(200, health.to_dict())
            elif path == "/v1/ocr":
                if method != "POST":
                    status = 405
                    self._error(405, "method_not_allowed", "use POST /v1/ocr?engine=...")
                else:
                    outcome = self._handle_ocr(url, t0)
                    status, engine, nbytes, sha12, queued_ms = outcome
                    if status == 200:
                        pass  # response already sent inside _handle_ocr
            else:
                status = 404
                self._error(404, "not_found", "unknown path")
        except Exception:
            logger.exception("internal error req=%s", req_id)
            status = 500
            self._error(500, "internal", "unexpected server error")
        finally:
            srv.ocr_active -= 1
            self._log(status, t0, req_id, engine, nbytes, sha12, queued_ms)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    # --- POST /v1/ocr --------------------------------------------------------

    def _handle_ocr(self, url: Any, t0: float) -> tuple[int, str, int, str | None, int]:
        """Returns (status, engine, nbytes, sha256[:12], queued_ms); the 200 is sent here."""
        srv = self._srv
        qs = parse_qs(url.query)
        engine = (qs.get("engine") or [""])[0]
        if engine not in ENGINES:
            detail = f"engine must be 'tesseract' or 'rapidocr', got {engine[:40]!r}"
            self._error(422, "unknown_engine", detail)
            return 422, engine, 0, None, 0

        raw_opts = self.headers.get("X-OCR-Options")
        try:
            options: OcrOptions = parse_options(raw_opts)
        except ProtocolError as exc:
            # the recorded fixtures pin details without the 'options.' prefix
            # (e.g. 'psm: 14 out of range 0..13')
            self._error(400, "bad_options", str(exc).removeprefix("options."))
            return 400, engine, 0, None, 0

        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype not in ("image/png", "image/jpeg"):
            self._error(415, "unsupported_media_type", "content-type must be png or jpeg")
            return 415, engine, 0, None, 0

        cl_raw = self.headers.get("Content-Length")
        if cl_raw is None:
            self._error(400, "bad_image", "content-length header is required")
            return 400, engine, 0, None, 0
        try:
            length = int(cl_raw)
        except ValueError:
            self._error(400, "bad_image", "content-length is not an integer")
            return 400, engine, 0, None, 0
        if length < 0 or length > MAX_IMAGE_BYTES:
            # the pre-read cap: reject BEFORE reading any of the body
            self._error(
                413,
                "image_too_large",
                f"content-length {length} exceeds max_image_bytes {MAX_IMAGE_BYTES}",
            )
            return 413, engine, 0, None, 0

        self.connection.settimeout(BODY_READ_TIMEOUT_S)
        try:
            body = self.rfile.read(length)
        except (TimeoutError, OSError):
            self._error(500, "internal", "body read timed out")
            return 500, engine, 0, None, 0
        if len(body) < length:
            self._error(400, "bad_image", "truncated body")
            return 400, engine, 0, None, 0
        image_sha = hashlib.sha256(body).hexdigest()
        nbytes = length

        if body[:8] == PNG_MAGIC:
            kind = "png"
        elif body[:2] == JPEG_MAGIC:
            kind = "jpeg"
        else:
            self._error(400, "bad_image", "not a png or jpeg")
            return 400, engine, nbytes, None, 0
        if (kind == "png") != (ctype == "image/png"):
            self._error(415, "unsupported_media_type", "content-type and magic bytes disagree")
            return 415, engine, nbytes, None, 0

        # header-only dimension check (before any full decode): the PNG-bomb guard
        try:
            with Image.open(io.BytesIO(body)) as im:
                width, height = im.size
        except Exception:
            self._error(400, "bad_image", "image header not decodable")
            return 400, engine, nbytes, None, 0
        if width > MAX_SIDE_PX or height > MAX_SIDE_PX:
            self._error(
                413,
                "image_too_large",
                f"side {max(width, height)} px exceeds max_side_px {MAX_SIDE_PX}",
            )
            return 413, engine, nbytes, None, 0
        if width * height > MAX_PIXELS:
            self._error(
                413,
                "image_too_large",
                f"{width}x{height} = {width * height} px exceeds max_pixels {MAX_PIXELS}",
            )
            return 413, engine, nbytes, None, 0

        eng: Engine = srv.ocr_engines[engine]
        gate: WeightedCoreGate = srv.ocr_gate
        if not eng.available:
            self._error(
                503, "engine_unavailable", f"{engine} engine not loaded", retry_after_s=None
            )
            return 503, engine, nbytes, image_sha[:12], 0

        acquired = gate.acquire(engine, eng.core_cost)
        if not acquired.ok:
            if acquired.reason == "full":
                detail = (
                    f"all {gate.budget} core units busy and {srv.ocr_max_queued} requests "
                    f"already queued"
                )
                retry = QUEUE_FULL_RETRY_AFTER_S
            else:
                detail = f"no core unit within {srv.ocr_max_queue_wait_s:g} s"
                retry = WAITER_TIMEOUT_RETRY_AFTER_S
            self._error(429, "queue_full", detail, retry_after_s=retry)
            return 429, engine, nbytes, image_sha[:12], 0

        queued_ms = acquired.queued_ms
        try:
            out = eng.run(body, options, srv.ocr_timeout_s)
        except EngineTimeout as exc:
            self._error(504, "engine_timeout", str(exc.detail))
            return 504, engine, nbytes, image_sha[:12], queued_ms
        except EngineUnavailable as exc:
            self._error(503, "engine_unavailable", exc.detail, retry_after_s=exc.retry_after_s)
            return 503, engine, nbytes, image_sha[:12], queued_ms
        except EngineError:
            self._error(500, "internal", "engine failed on this image")
            return 500, engine, nbytes, image_sha[:12], queued_ms
        finally:
            gate.release(engine, eng.core_cost)

        confs = list(out.confidences)
        body_out = {
            "engine": engine,
            "engine_version": eng.engine_version,
            "lines": list(out.lines),
            "confidences": confs,
            "boxes": [list(b) for b in out.boxes],
            "mean_confidence": round(sum(confs) / len(confs), 4) if confs else 0.0,
            "image_sha256": image_sha,
            "ms": int((time.monotonic() - t0) * 1000),
            "queued_ms": queued_ms,
            "width": width,
            "height": height,
        }
        self._send_json(200, body_out)
        return 200, engine, nbytes, image_sha[:12], queued_ms


class OcrServer:
    """The bound HTTP server plus the engine registry and the weighted core gate."""

    def __init__(
        self,
        *,
        token: str,
        engines: dict[str, Engine],
        host: str = "127.0.0.1",
        port: int = PORT_OCR,
        engine_timeout_s: float = ENGINE_TIMEOUT_S,
        core_budget: int = CORE_BUDGET,
        max_queued: int = MAX_QUEUED,
        max_queue_wait_s: float = MAX_QUEUE_WAIT_S,
        max_connections: int = MAX_CONNECTIONS,
    ) -> None:
        if host in ("0.0.0.0", "", "::"):  # refuse every interface (music_resolver pattern)
            raise ValueError("refusing to bind every interface; use 127.0.0.1 or the cable address")
        missing = [name for name in ENGINES if name not in engines]
        if missing:
            raise ValueError(f"engines missing: {missing}")
        if not token:
            raise ValueError("a bearer token is required")
        self.token = token
        self.engines = engines
        self.host = host
        self.port = port
        self.engine_timeout_s = engine_timeout_s
        self.gate = WeightedCoreGate(core_budget, max_queued, max_queue_wait_s)
        self.max_queued = max_queued
        self.max_queue_wait_s = max_queue_wait_s
        self.max_connections = max_connections
        self._httpd: _OcrHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._started_at = 0.0

    @property
    def address(self) -> tuple[str, int]:
        if self._httpd is not None:
            host, port = self._httpd.server_address[:2]
            return str(host), int(port)
        return self.host, self.port

    def start(self) -> None:
        if self._httpd is not None:
            return
        self._httpd = _OcrHTTPServer((self.host, self.port), _Handler)
        self._httpd.daemon_threads = True
        self._httpd.ocr_secret = self.token.encode("utf-8")
        self._httpd.ocr_engines = self.engines
        self._httpd.ocr_gate = self.gate
        self._httpd.ocr_timeout_s = self.engine_timeout_s
        self._httpd.ocr_max_conns = self.max_connections
        self._httpd.ocr_max_queued = self.max_queued
        self._httpd.ocr_max_queue_wait_s = self.max_queue_wait_s
        self._httpd.ocr_started_at = time.monotonic()
        self._httpd.ocr_active = 0
        self._started_at = time.monotonic()
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True
        )
        self._thread.start()
        logger.info("ocr server listening on %s:%s", self.host, self.address[1])

    def stop(self) -> None:
        if self._httpd is None:
            return
        self._httpd.shutdown()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and self._httpd.ocr_active:
            time.sleep(0.05)
        self._httpd.server_close()
        self._httpd = None
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None
        logger.info("ocr server stopped")
