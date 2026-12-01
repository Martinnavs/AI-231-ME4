"""Pi-side OCR service client (ticket 312, S-2): HTTP, retries, breaker, hash cache.

The laptop hosts the thin OCR model server (S-1); this module is the Pi's only
network path to it. Everything is stdlib (``http.client`` + ``socket`` +
``sqlite3``) so the ``pi-rag`` venv needs no new dependency. Request and
response bodies are parsed by the shared ``ocr_protocol`` module (the LOCKED
contract, v1.1) — nothing here re-declares its shapes.

Contract rules implemented here (``docs/OCR-SERVICE-CONTRACT.md``):

- ``POST /v1/ocr?engine=...`` with the raw rendered-PNG body, bearer token from
  ``$LAN_SPEECH_TOKEN`` / ``~/.config/lan_speech_token`` (never logged, never in
  any exception message), base URL from ``OCR_SERVICE_URL`` (default: the
  laptop's point-to-point cable address, ``http://169.254.0.1:8797``).
- Timeouts: connect 3 s, read 90 s.
- 2 retries with backoff (1 s, 3 s, jittered, capped at 15 s) on 429/503 and
  transport errors, honouring ``Retry-After``. NEVER on 400/401/413/415/422/504
  — those are client faults and fail fast.
- Circuit breaker: 5 consecutive service failures (transport errors, 429s and
  503s that exhaust their retries, or 504s) open it for 60 s; a 400/413/422
  never counts. After 60 s ONE single ``GET /v1/health`` probe is half-open;
  200 closes the breaker, a failure re-opens it for another 60 s.
- Hash cache (SQLite, ``~/.cache/me4/ocr_cache.db`` by default): key is
  ``sha256(rendered PNG bytes) + ":" + engine + ":" + engine_version + ":" +
  options_hash`` (the exact contract form). A corrupt cache file or row is
  ignored, never fatal. ``VOICE_AGENT_OCR_CACHE=0`` disables it.

The cache stores the parsed :class:`ocr_protocol.OcrResponse` (lines,
confidences, boxes, mean_confidence + the metadata needed to rebuild it).
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import logging
import os
import random
import socket
import sqlite3
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from voice_agent.rag import ocr_protocol as op

__all__ = [
    "BASE_URL_ENV",
    "CACHE_DB",
    "CACHE_PATH_ENV",
    "CONNECT_TIMEOUT_S",
    "COOLDOWN_S",
    "CircuitBreaker",
    "CircuitOpen",
    "DEFAULT_BASE_URL",
    "FAILURE_THRESHOLD",
    "MAX_RETRIES",
    "OcrCache",
    "OcrClient",
    "OcrClientError",
    "READ_TIMEOUT_S",
    "RETRY_AFTER_CAP_S",
    "RETRY_STATUSES",
    "TOKEN_ENV",
    "TOKEN_FILE",
    "load_token",
    "make_key",
    "make_prefix",
]

_log = logging.getLogger("voice_agent.rag.ocr_client")

TOKEN_ENV = "LAN_SPEECH_TOKEN"
TOKEN_FILE = Path.home() / ".config" / "lan_speech_token"
BASE_URL_ENV = "OCR_SERVICE_URL"
# The laptop's point-to-point cable address (config/pi.env example: LAPTOP_IP).
DEFAULT_BASE_URL = f"http://169.254.0.1:{op.PORT_OCR}"

CACHE_ENV = "VOICE_AGENT_OCR_CACHE"
CACHE_PATH_ENV = "VOICE_AGENT_OCR_CACHE_PATH"
CACHE_DB = Path.home() / ".cache" / "me4" / "ocr_cache.db"

CONNECT_TIMEOUT_S = 3.0
READ_TIMEOUT_S = 90.0
MAX_RETRIES = 2
BACKOFF_S: tuple[float, ...] = (1.0, 3.0)  # per retry; jittered up by +50%
RETRY_STATUSES: tuple[int, ...] = (429, 503)  # 429/503 are retried; everything else fails fast
CLIENT_FAULT_STATUSES: frozenset[int] = frozenset({400, 401, 404, 405, 413, 415, 422})
RETRY_AFTER_CAP_S = 15.0  # contract: backoff honouring Retry-After, capped at 15 s
FAILURE_THRESHOLD = 5  # consecutive service failures that open the breaker
COOLDOWN_S = 60.0  # breaker open duration before the single half-open probe

_DISABLE_VALUES = frozenset({"0", "false", "no", "off"})


class OcrClientError(Exception):
    """A failed OCR service request. The message is safe to log: never the token."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        detail: str | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.detail = detail if detail is not None else message
        self.retry_after_s = retry_after_s


class CircuitOpen(OcrClientError):
    """The circuit breaker is open (or half-open probing): no request may go out."""


class _TransportError(Exception):
    """Internal: a connection-level failure (refused, reset, timeout)."""


def load_token() -> str | None:
    """The shared LAN bearer token: ``$LAN_SPEECH_TOKEN`` else the token file.

    The same token every LAN service already uses (contract, Auth section).
    Never logged; returned stripped, or None when unavailable.
    """
    env = os.environ.get(TOKEN_ENV)
    if env and env.strip():
        return env.strip()
    try:
        token = TOKEN_FILE.read_text()
    except OSError:
        return None
    return token.strip() or None


def make_prefix(png_sha: str, engine: str) -> str:
    """The cache-key prefix ``<sha256(png)>:<engine>:`` (engine_version varies)."""
    return f"{png_sha}:{engine}:"


def make_key(png_sha: str, engine: str, engine_version: str, options_hash: str) -> str:
    """The full contract cache key: sha256(png):engine:engine_version:options_hash."""
    return f"{png_sha}:{engine}:{engine_version}:{options_hash}"


class CircuitBreaker:
    """5-consecutive-failure / 60 s cooldown / one-half-open-probe breaker.

    ``record_failure`` counts service failures only (transport errors and
    429/503/504 responses that exhausted their retries); client-fault errors
    (400/413/422/...) are never counted and never reset the streak. ``record_success``
    resets it. The half-open probe is single-flight: exactly one caller probes
    ``GET /v1/health`` after the cooldown; the others get :class:`CircuitOpen`.
    """

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"

    def __init__(
        self,
        failure_threshold: int = FAILURE_THRESHOLD,
        cooldown_s: float = COOLDOWN_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._failure_threshold = failure_threshold
        self._cooldown_s = cooldown_s
        self._clock = clock
        self._lock = threading.Lock()
        self._state = self.CLOSED
        self._consecutive_failures = 0
        self._opened_at = 0.0

    def state(self) -> str:
        with self._lock:
            return self._state

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            if self._state != self.CLOSED:
                self._state = self.CLOSED

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            if self._state == self.CLOSED and self._consecutive_failures >= self._failure_threshold:
                self._state = self.OPEN
                self._opened_at = self._clock()
                _log.warning(
                    "ocr circuit OPEN after %d consecutive failures; local fallback for %.0f s",
                    self._consecutive_failures,
                    self._cooldown_s,
                )

    def cooldown_elapsed(self) -> bool:
        return self.remaining_cooldown() <= 0.0

    def remaining_cooldown(self) -> float:
        """Seconds left on the open cooldown (0 when closed or cooled down)."""
        with self._lock:
            if self._state != self.OPEN:
                return 0.0
            return max(0.0, self._cooldown_s - (self._clock() - self._opened_at))

    def begin_probe(self) -> bool:
        """True iff this caller may run the single half-open health probe."""
        with self._lock:
            if self._state == self.HALF_OPEN:
                return False  # someone else is probing
            if self._state == self.OPEN and (self._clock() - self._opened_at) >= self._cooldown_s:
                self._state = self.HALF_OPEN
                return True
            return False

    def finish_probe(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self._state = self.CLOSED
                self._consecutive_failures = 0
                _log.info("ocr circuit CLOSED: half-open health probe succeeded")
            else:
                self._state = self.OPEN
                self._opened_at = self._clock()
                _log.warning("ocr circuit re-OPENED: half-open health probe failed")


class OcrCache:
    """SQLite OCR hash cache: sha256(png) + engine + engine_version + options_hash.

    Thread-safe (one connection behind a lock). A corrupt cache file or row is
    ignored, never fatal: the cache silently disables itself and every call
    degrades to a miss. ``VOICE_AGENT_OCR_CACHE=0`` disables it without ever
    touching the file.
    """

    def __init__(self, path: str | Path | None = None, *, enabled: bool | None = None) -> None:
        if path is not None:
            self._path = Path(path)
        elif os.environ.get(CACHE_PATH_ENV):
            self._path = Path(os.environ[CACHE_PATH_ENV])
        else:
            self._path = CACHE_DB
        if enabled is None:
            enabled = os.environ.get(CACHE_ENV, "").strip().lower() not in _DISABLE_VALUES
        self._base_enabled = bool(enabled)
        self._disabled = False
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()
        # prefix -> latest engine_version seen (in-memory mirror of the DB table)
        self._versions: dict[str, str] = {}

    @property
    def path(self) -> Path:
        return self._path

    @property
    def enabled(self) -> bool:
        return self._base_enabled and not self._disabled

    def _close_conn(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(sqlite3.Error):
                self._conn.close()
            self._conn = None

    def _connect(self) -> bool:
        # Under the lock: concurrent first-use must not race on connect +
        # journal_mode=WAL (two simultaneous switches of the same file trip
        # "database is locked" and would wrongly disable the cache).
        with self._lock:
            if self._conn is not None:
                return True
            if not self._base_enabled:
                return False
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(self._path), check_same_thread=False)
                # The cache is a performance optimization: every entry is
                # recomputable from the server. WAL + synchronous=NORMAL skips
                # the per-commit fsync (dozens of ms on network filesystems,
                # ~ms on the Pi eMMC) while staying corruption-safe — a torn
                # WAL page fails the open/SELECT and the cache disables
                # itself, never fatal.
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS ocr_cache ("
                    " key TEXT PRIMARY KEY,"
                    " prefix TEXT NOT NULL,"
                    " payload TEXT NOT NULL,"
                    " stored_at REAL NOT NULL)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS ocr_cache_prefix_idx ON ocr_cache (prefix)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS ocr_prefix_version ("
                    " prefix TEXT PRIMARY KEY,"
                    " engine_version TEXT NOT NULL,"
                    " updated_at REAL NOT NULL)"
                )
                conn.execute("SELECT 1 FROM ocr_cache LIMIT 0")  # validates the file
                conn.commit()
            except (sqlite3.Error, OSError) as exc:
                _log.warning(
                    "ocr cache unusable at %s (%s); continuing without it", self._path, exc
                )
                self._disabled = True
                self._close_conn()
                return False
            self._conn = conn
            return True

    def close(self) -> None:
        with self._lock:
            self._close_conn()

    def known_version(self, prefix: str) -> str | None:
        """The engine_version this process (or a previous one) saw for a prefix."""
        version = self._versions.get(prefix)
        if version is not None:
            return version
        if not self._connect():
            return None
        with self._lock:
            conn = self._conn
            if conn is None:
                return None
            try:
                row = conn.execute(
                    "SELECT engine_version FROM ocr_prefix_version WHERE prefix = ?", (prefix,)
                ).fetchone()
            except sqlite3.Error:
                self._disabled = True
                self._close_conn()
                return None
        if row is not None:
            self._versions[prefix] = row[0]
            return row[0]
        return None

    def lookup(
        self,
        png_sha: str,
        engine: str,
        options_hash: str,
        engine_version: str | None = None,
    ) -> op.OcrResponse | None:
        """Return the cached response for the full key, or None (miss / corrupt)."""
        if not self.enabled:
            return None
        prefix = make_prefix(png_sha, engine)
        version = engine_version or self.known_version(prefix)
        if version is None:
            return None
        key = make_key(png_sha, engine, version, options_hash)
        if not self._connect():
            return None
        with self._lock:
            conn = self._conn
            if conn is None:
                return None
            try:
                row = conn.execute("SELECT payload FROM ocr_cache WHERE key = ?", (key,)).fetchone()
            except sqlite3.Error:
                self._disabled = True
                self._close_conn()
                return None
        if row is None:
            return None
        try:
            return op.parse_ocr_response(row[0])
        except (op.ProtocolError, ValueError, json.JSONDecodeError):
            # Corrupt row: drop it, treat as a miss, never fatal.
            _log.warning("ocr cache row corrupt for key %s...; dropped", key[:24])
            with self._lock:
                conn = self._conn
                if conn is not None:
                    with contextlib.suppress(sqlite3.Error):
                        conn.execute("DELETE FROM ocr_cache WHERE key = ?", (key,))
                        conn.commit()
            return None

    def store(self, png_sha: str, engine: str, resp: op.OcrResponse, options_hash: str) -> None:
        """Store a parsed response under the key derived from ITS engine_version."""
        if not self.enabled:
            return
        prefix = make_prefix(png_sha, engine)
        key = make_key(png_sha, engine, resp.engine_version, options_hash)
        if not self._connect():
            return
        with self._lock:
            conn = self._conn
            if conn is None:
                return
            try:
                now = time.time()
                conn.execute(
                    "INSERT OR REPLACE INTO ocr_cache (key, prefix, payload, stored_at) "
                    "VALUES (?, ?, ?, ?)",
                    (key, prefix, resp.to_json(), now),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO ocr_prefix_version "
                    "(prefix, engine_version, updated_at) VALUES (?, ?, ?)",
                    (prefix, resp.engine_version, now),
                )
                conn.commit()
            except sqlite3.Error:
                self._disabled = True
                self._close_conn()
                return
        self._versions[prefix] = resp.engine_version

    def row_count(self) -> int:
        if not self._connect():
            return 0
        with self._lock:
            conn = self._conn
            if conn is None:
                return 0
            try:
                return int(conn.execute("SELECT COUNT(*) FROM ocr_cache").fetchone()[0])
            except sqlite3.Error:
                self._disabled = True
                self._close_conn()
                return 0

    def __repr__(self) -> str:
        return f"OcrCache(path={str(self._path)!r}, enabled={self.enabled})"


class OcrClient:
    """HTTP client for the laptop OCR service, with retries, breaker and cache.

    ``sleep``/``clock``/``rng`` are injectable for deterministic tests; with the
    defaults the client uses real time. The token is never logged and never
    appears in any exception raised by this class.
    """

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        cache: OcrCache | None = None,
        *,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        read_timeout_s: float = READ_TIMEOUT_S,
        max_retries: int = MAX_RETRIES,
        failure_threshold: int = FAILURE_THRESHOLD,
        cooldown_s: float = COOLDOWN_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        url = (base_url or os.environ.get(BASE_URL_ENV) or DEFAULT_BASE_URL).rstrip("/")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or not parts.port:
            raise ValueError(f"OCR base URL must be http(s)://host:port, got {url!r}")
        self.base_url = url
        self._host = parts.hostname
        self._port = parts.port
        self._token = token if token is not None else load_token()
        self.cache = cache if cache is not None else OcrCache()
        self.connect_timeout_s = connect_timeout_s
        self.read_timeout_s = read_timeout_s
        self.max_retries = max_retries
        self.breaker = CircuitBreaker(
            failure_threshold=failure_threshold, cooldown_s=cooldown_s, clock=clock
        )
        self._sleep = sleep
        self._rng = rng if rng is not None else random.Random()

    def __repr__(self) -> str:
        return f"OcrClient(base_url={self.base_url!r}, token={'***' if self._token else None})"

    # ------------------------------------------------------------------ HTTP

    def _connect(self) -> http.client.HTTPConnection:
        """Dial with the short connect timeout, then switch to the read timeout.

        ``socket.create_connection`` enforces the 3 s connect bound; the socket
        is handed to ``http.client`` (which reuses a pre-set ``sock``) so the
        90 s bound applies to the response read.
        """
        sock = socket.create_connection((self._host, self._port), timeout=self.connect_timeout_s)
        sock.settimeout(self.read_timeout_s)
        conn = http.client.HTTPConnection(self._host, self._port)
        conn.sock = sock  # type: ignore[assignment]
        return conn

    def _request_once(
        self,
        method: str,
        path: str,
        body: bytes,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes, str | None]:
        headers: dict[str, str] = {
            "Authorization": f"Bearer {self._token}" if self._token else "Bearer",
            "Content-Length": str(len(body)),
        }
        headers.update(extra_headers or {})
        conn: http.client.HTTPConnection | None = None
        try:
            conn = self._connect()
            conn.request(method, path, body=body or None, headers=headers)
            resp = conn.getresponse()
            status = resp.status
            data = resp.read()
            return status, data, resp.getheader("Retry-After")
        except (OSError, http.client.HTTPException) as exc:
            raise _TransportError(str(exc) or type(exc).__name__) from exc
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def _decode(data: bytes) -> str:
        """The protocol parsers take JSON strings; the wire gives us bytes."""
        return data.decode("utf-8", errors="replace")

    @classmethod
    def _parse_error(cls, status: int, data: bytes, retry_header: str | None) -> OcrClientError:
        """Build a safe OcrClientError from a non-200 body (unified error shape)."""
        code: str | None = None
        detail = ""
        retry_after: float | None = None
        try:
            err = op.parse_error(cls._decode(data))
            code, detail, retry_after = err.error, err.detail, err.retry_after_s
        except (op.ProtocolError, ValueError, json.JSONDecodeError):
            detail = "unparseable error body"
        if retry_after is None and retry_header:
            with contextlib.suppress(ValueError):
                retry_after = float(retry_header)
        if retry_after is not None:
            retry_after = min(retry_after, op.MAX_RETRY_AFTER_S)
        if not detail:
            detail = f"HTTP {status}"
        message = f"OCR service error {status} {code or ''}: {detail}".strip()
        return OcrClientError(
            message, status=status, code=code, detail=detail, retry_after_s=retry_after
        )

    def _retry_delay(self, attempt: int, retry_after_s: float | None) -> float:
        base = BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)] * (1.0 + 0.5 * self._rng.random())
        return min(RETRY_AFTER_CAP_S, max(base, retry_after_s or 0.0))

    # ------------------------------------------------------- breaker / probe

    def _gate(self) -> None:
        """Raise :class:`CircuitOpen` unless the breaker allows a request now."""
        br = self.breaker
        state = br.state()
        if state == br.CLOSED:
            return
        if state == br.OPEN:
            remaining = br.remaining_cooldown()
            if remaining > 0.0:
                raise CircuitOpen(
                    f"OCR circuit open; no remote requests for another {remaining:.0f} s"
                )
        if not br.begin_probe():
            raise CircuitOpen("OCR circuit half-open: the single health probe is in flight")
        ok = self.health() is not None
        br.finish_probe(ok)
        if not ok:
            raise CircuitOpen("OCR circuit half-open probe failed; circuit re-opened for 60 s")

    def health(self) -> op.HealthResponse | None:
        """``GET /v1/health`` (authenticated), or None on any failure.

        Probes do NOT count toward the breaker; they are the gate itself.
        """
        if not self._token:
            return None
        try:
            status, data, _hdr = self._request_once("GET", "/v1/health", b"")
        except _TransportError:
            return None
        if status != 200:
            return None
        try:
            return op.parse_health(self._decode(data))
        except op.ProtocolError:
            return None

    # ---------------------------------------------------------------- main

    def recognize(
        self,
        png: bytes,
        engine: str,
        options: op.OcrOptions | dict[str, Any] | str | None = None,
        *,
        engine_version: str | None = None,
    ) -> op.OcrResponse:
        """OCR one rendered page: cache lookup, breaker gate, POST with 2 retries.

        ``engine`` is ``tesseract`` or ``rapidocr``; ``options`` is an
        :class:`ocr_protocol.OcrOptions`, a mapping, a JSON string, or None
        (all defaults) and is sent as the ``X-OCR-Options`` header. An explicit
        ``engine_version`` pins the cache key (used after a ``/v1/health``
        probe); otherwise the cache resolves the version it last saw for this
        image. Raises :class:`OcrClientError` (transport / service error) or
        :class:`CircuitOpen` (breaker) — never with the token in the message.
        """
        if engine not in op.ENGINES:
            raise OcrClientError(f"unknown engine {engine!r} (expected one of {list(op.ENGINES)})")
        if not self._token:
            raise OcrClientError(
                f"missing LAN token: set {TOKEN_ENV} or write {TOKEN_FILE} "
                "(never logged; see the contract Auth section)"
            )
        opts = op.parse_options(options)
        png_sha = hashlib.sha256(png).hexdigest()
        opts_hash = op.options_hash(opts)

        cached = self.cache.lookup(png_sha, engine, opts_hash, engine_version)
        if cached is not None:
            _log.debug("ocr cache hit sha=%s... engine=%s", png_sha[:12], engine)
            return cached

        self._gate()

        path = f"/v1/ocr?engine={urllib.parse.quote(engine)}"
        attempts = self.max_retries + 1
        last_error: OcrClientError | None = None
        for attempt in range(attempts):
            try:
                status, data, retry_hdr = self._request_once(
                    "POST",
                    path,
                    png,
                    {"Content-Type": "image/png", "X-OCR-Options": opts.to_json()},
                )
            except _TransportError as exc:
                last_error = OcrClientError(f"OCR service transport error: {exc}")
            else:
                if status == 200:
                    try:
                        resp = op.parse_ocr_response(self._decode(data))
                    except op.ProtocolError as exc:
                        raise OcrClientError(
                            f"OCR service returned a malformed 200 body: {exc}", status=200
                        ) from exc
                    if resp.image_sha256 != png_sha:
                        _log.warning(
                            "ocr image_sha256 mismatch: server=%s... client=%s...",
                            resp.image_sha256[:12],
                            png_sha[:12],
                        )
                    self.breaker.record_success()
                    self.cache.store(png_sha, engine, resp, opts_hash)
                    return resp
                last_error = self._parse_error(status, data, retry_hdr)
                if status in CLIENT_FAULT_STATUSES:
                    # 400/401/404/405/413/415/422: the request (or the body) is
                    # bad, not the service — no retry, and the breaker is NOT
                    # tripped (a corrupt-image 400 must never open it).
                    raise last_error
                if status not in RETRY_STATUSES:
                    # 500/504: a service-side failure that is not worth an
                    # immediate retry, but it DOES count toward the breaker.
                    self.breaker.record_failure()
                    raise last_error
            if attempt < attempts - 1:
                delay = self._retry_delay(attempt, last_error.retry_after_s)
                _log.debug(
                    "ocr retry %d/%d in %.2fs (status=%s)",
                    attempt + 1,
                    self.max_retries,
                    delay,
                    last_error.status,
                )
                self._sleep(delay)
        assert last_error is not None
        self.breaker.record_failure()
        raise last_error
