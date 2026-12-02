"""Vision OCR backend (ticket 336): a hosted vision model as another OCR engine.

The ingest's OCR step already decides WHICH items get OCR'd and produces the
bytes (an embedded-object crop or the 200-dpi page render); this module is the
``OCR_BACKEND=vision`` backend that sends those SAME bytes to a hosted vision
model through OpenRouter (one chat-completions call) and treats the model's
transcription as the OCR text. The Pi keeps parsing, FTS5 and routing — the
vision model is just a model call used for preprocessing.

Cost rails (all testable offline via the module-level ``_post`` hook):

- ``$VISION_OCR_MAX_USD`` is REQUIRED in vision mode (no default): an
  append-only CSV ledger (``$VISION_OCR_LEDGER``, default
  ``out/vision_ocr_ledger.csv``) whose TOTAL carries over between runs; a call
  is REFUSED (:class:`VisionCapError`) when the total plus a 0.002 USD
  pre-call estimate would pass the cap.
- Content-addressed cache (sqlite, ``$VISION_OCR_CACHE``, default
  ``out/vision_ocr_cache.sqlite``): key = sha256(image bytes + model +
  VISION_PROMPT); a hit costs nothing and is recorded with ``cached=1``.
- 60 s per-call timeout, ONE retry on 429/5xx/timeout with 2 s backoff, then
  the item is skipped (never the ingest).

The OpenRouter key is read from ``~/.secrets/openrouter/api-key.txt`` at call
time and never printed, logged, or placed in an exception message.
"""

from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import http.client
import json
import logging
import math
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

_log = logging.getLogger("voice_agent.rag.vision_ocr")

API_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL_ENV = "VISION_OCR_MODEL"
DEFAULT_MODEL = "google/gemini-3.1-flash-lite"
CAP_ENV = "VISION_OCR_MAX_USD"
LEDGER_ENV = "VISION_OCR_LEDGER"
DEFAULT_LEDGER_PATH = "out/vision_ocr_ledger.csv"
CACHE_ENV = "VISION_OCR_CACHE"
DEFAULT_CACHE_PATH = "out/vision_ocr_cache.sqlite"
WORKERS_ENV = "VISION_OCR_WORKERS"
DEFAULT_WORKERS = 4
TIMEOUT_S = 60.0
RETRY_BACKOFF_S = 2.0
PRE_CALL_ESTIMATE_USD = 0.002
VISION_CONFIDENCE = 0.9
NO_TEXT = "NO_TEXT"
MAX_TOKENS = 1500

KEY_FILE = Path.home() / ".secrets" / "openrouter" / "api-key.txt"

VISION_PROMPT = (
    "Transcribe ALL readable text in the image in reading order. Keep each table "
    'row on one line, with cells separated by " | ". Then, only if the image holds '
    'a chart, graph, diagram or figure, add lines that start with "Figure:" that '
    "state its title, its axes, its series and the values readable from it, in "
    "plain sentences. Never invent numbers. Reply with plain text only (no "
    f'markdown, no preamble). If the image holds no readable content, reply exactly "{NO_TEXT}".'
)

__all__ = [
    "API_URL",
    "CAP_ENV",
    "CACHE_ENV",
    "DEFAULT_MODEL",
    "LEDGER_ENV",
    "MAX_TOKENS",
    "MODEL_ENV",
    "NO_TEXT",
    "PRE_CALL_ESTIMATE_USD",
    "RETRY_BACKOFF_S",
    "TIMEOUT_S",
    "VISION_CONFIDENCE",
    "VISION_PROMPT",
    "WORKERS_ENV",
    "VisionCache",
    "VisionCapError",
    "VisionCallError",
    "VisionResult",
    "SpendLedger",
    "cap_usd",
    "describe_image",
    "engine_available",
    "load_api_key",
    "make_cache_key",
    "prefetch",
    "reset_stores",
    "vision_model",
]


class VisionCapError(Exception):
    """The spend cap would be exceeded; the item is skipped, ingest continues."""


class VisionCallError(Exception):
    """The vision call is unusable or failed after its one retry.

    The message is safe to log: never the API key.
    """


class _TransportError(Exception):
    """Internal: a connection-level failure (refused, reset, timeout)."""


@dataclass(frozen=True)
class VisionResult:
    """The transcription of one image plus its exact usage/cost."""

    text: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    cached: bool


def vision_model() -> str:
    """``$VISION_OCR_MODEL`` (default ``google/gemini-3.1-flash-lite``)."""
    return os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL


def cap_usd() -> float | None:
    """The spend cap in USD, or None when missing/invalid (required in vision)."""
    raw = os.environ.get(CAP_ENV, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def load_api_key() -> str | None:
    """The OpenRouter key, read from the key file at call time. Never logged."""
    try:
        key = KEY_FILE.read_text()
    except OSError:
        return None
    return key.strip() or None


def _workers() -> int:
    raw = os.environ.get(WORKERS_ENV, "").strip()
    if not raw:
        return DEFAULT_WORKERS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_WORKERS
    return max(1, value)


def _safe(message: str, key: str | None) -> str:
    """Defensive: the key must never appear in an exception message."""
    if key and key in message:
        return message.replace(key, "***")
    return message


class SpendLedger:
    """An append-only CSV spend ledger; its TOTAL carries over between runs.

    Columns: timestamp, model, tokens_in, tokens_out, cost_usd, sha256_16,
    cached. ``total()`` re-reads the file, so a fresh instance (the next
    ingest run) sees the previous runs' spend. Malformed rows are skipped,
    never fatal.
    """

    COLUMNS = (
        "timestamp",
        "model",
        "tokens_in",
        "tokens_out",
        "cost_usd",
        "sha256_16",
        "cached",
    )

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def total(self) -> float:
        """The sum of every recorded cost_usd (this process' and earlier runs')."""
        with self._lock:
            self._ensure_file()
            total = 0.0
            with self._path.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    try:
                        total += float(row.get("cost_usd") or 0.0)
                    except ValueError:
                        continue
            return total

    def record(
        self,
        *,
        model: str,
        tokens_in: int,
        tokens_out: int,
        cost_usd: float,
        sha256_16: str,
        cached: bool,
    ) -> None:
        """Append one row (a cache hit is recorded with cost 0.0, cached=1)."""
        with self._lock:
            self._ensure_file()
            with self._path.open("a", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(
                    (
                        datetime.now(UTC).isoformat(timespec="seconds"),
                        model,
                        tokens_in,
                        tokens_out,
                        f"{cost_usd:.6f}",
                        sha256_16,
                        1 if cached else 0,
                    )
                )

    def _ensure_file(self) -> None:
        if self._path.exists():
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerow(self.COLUMNS)


class VisionCache:
    """SQLite content-addressed cache: a hit costs nothing (ticket 336).

    A corrupt cache file or row is ignored, never fatal: the cache silently
    disables itself and every call degrades to a miss.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._disabled = False

    @property
    def path(self) -> Path:
        return self._path

    def close(self) -> None:
        with self._lock:
            self._close()

    def _connect(self) -> bool:
        with self._lock:
            if self._conn is not None:
                return True
            if self._disabled:
                return False
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(self._path), check_same_thread=False)
                # Same pragmas as the OCR hash cache: a performance
                # optimization, so skip per-commit fsyncs on network FSes.
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS vision_cache ("
                    " key TEXT PRIMARY KEY,"
                    " text TEXT NOT NULL,"
                    " tokens_in INTEGER NOT NULL,"
                    " tokens_out INTEGER NOT NULL,"
                    " cost_usd REAL NOT NULL,"
                    " stored_at REAL NOT NULL)"
                )
                conn.execute("SELECT 1 FROM vision_cache LIMIT 0")
                conn.commit()
            except (sqlite3.Error, OSError) as exc:
                _log.warning(
                    "vision cache unusable at %s (%s); continuing without it", self._path, exc
                )
                self._disabled = True
                return False
            self._conn = conn
            return True

    def get(self, key: str) -> tuple[str, int, int, float] | None:
        """(text, tokens_in, tokens_out, cost_usd) for the key, or None."""
        if not self._connect():
            return None
        with self._lock:
            conn = self._conn
            if conn is None:
                return None
            try:
                row = conn.execute(
                    "SELECT text, tokens_in, tokens_out, cost_usd FROM vision_cache WHERE key = ?",
                    (key,),
                ).fetchone()
            except sqlite3.Error:
                self._disabled = True
                self._close()
                return None
        if row is None:
            return None
        return str(row[0]), int(row[1]), int(row[2]), float(row[3])

    def put(self, key: str, text: str, tokens_in: int, tokens_out: int, cost_usd: float) -> None:
        if not self._connect():
            return
        with self._lock:
            conn = self._conn
            if conn is None:
                return
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO vision_cache "
                    "(key, text, tokens_in, tokens_out, cost_usd, stored_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (key, text, tokens_in, tokens_out, cost_usd, time.time()),
                )
                conn.commit()
            except sqlite3.Error:
                self._disabled = True
                self._close()

    def _close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(sqlite3.Error):
                self._conn.close()
            self._conn = None


# The process-wide store handles, keyed by their env-resolved path: when the
# env changes (tests) a fresh instance is built for the new path.
_STORE_LOCK = threading.Lock()
_LEDGER: SpendLedger | None = None
_CACHE: VisionCache | None = None

# Module-level hooks for offline tests: ``_post`` is the one network call,
# ``_sleep`` the retry backoff.
_post: Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]]
_sleep: Callable[[float], None] = time.sleep


def _ledger() -> SpendLedger:
    global _LEDGER  # noqa: PLW0603
    path = Path(os.environ.get(LEDGER_ENV, "").strip() or DEFAULT_LEDGER_PATH)
    with _STORE_LOCK:
        if _LEDGER is None or _LEDGER.path != path:
            _LEDGER = SpendLedger(path)
    return _LEDGER


def _cache() -> VisionCache:
    global _CACHE  # noqa: PLW0603
    path = Path(os.environ.get(CACHE_ENV, "").strip() or DEFAULT_CACHE_PATH)
    with _STORE_LOCK:
        if _CACHE is None or _CACHE.path != path:
            _CACHE = VisionCache(path)
    return _CACHE


def reset_stores() -> None:
    """Drop the process-wide ledger/cache handles (used by tests)."""
    global _LEDGER, _CACHE  # noqa: PLW0603
    with _STORE_LOCK:
        if _CACHE is not None:
            _CACHE.close()
        _LEDGER = None
        _CACHE = None


def _post_default(
    url: str, body: bytes, headers: dict[str, str], timeout: float
) -> tuple[int, bytes]:
    """The real network call: one POST to OpenRouter (stdlib urllib).

    Returns (status, body). Transport-level failures (refused, reset,
    timeout) raise :class:`_TransportError`.
    """
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise _TransportError(str(exc) or type(exc).__name__) from exc


_post = _post_default


def make_cache_key(image_bytes: bytes, model: str) -> str:
    """The content-addressed key: sha256(image bytes + model + VISION_PROMPT)."""
    return hashlib.sha256(
        image_bytes + model.encode("utf-8") + VISION_PROMPT.encode("utf-8")
    ).hexdigest()


def _request_payload(image_bytes: bytes, model: str) -> dict[str, object]:
    b64 = base64.b64encode(image_bytes).decode("ascii")
    mime = "image/jpeg" if image_bytes.startswith(b"\xff\xd8") else "image/png"
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": VISION_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
                ],
            },
        ],
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "usage": {"include": True},  # so the reply carries the exact usage.cost
    }


def _as_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _as_float(value: object) -> float:
    try:
        result = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return result if math.isfinite(result) else 0.0


def _finish_success(data: bytes, model: str, ckey: str, sha256_16: str, key: str) -> VisionResult:
    """Parse a 200 body, record it (cache + ledger), and return the result."""
    try:
        obj = json.loads(data.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise VisionCallError(_safe("OpenRouter returned an unparseable body", key)) from exc
    try:
        content = obj["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise VisionCallError(
            _safe("OpenRouter response missing choices[0].message.content", key)
        ) from exc
    if not isinstance(content, str):
        raise VisionCallError(_safe("OpenRouter response content is not a string", key))
    usage = obj.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    tokens_in = _as_int(usage.get("prompt_tokens"))
    tokens_out = _as_int(usage.get("completion_tokens"))
    cost = _as_float(usage.get("cost"))
    _cache().put(ckey, content, tokens_in, tokens_out, cost)
    _ledger().record(
        model=model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost,
        sha256_16=sha256_16,
        cached=False,
    )
    return VisionResult(
        text=content, tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=cost, cached=False
    )


def describe_image(png_or_jpeg_bytes: bytes) -> VisionResult:
    """One vision-model transcription of an image (the OCR step, ticket 336).

    Raises :class:`VisionCapError` (spend cap) or :class:`VisionCallError`
    (missing key/cap, failed call after the one retry) — the caller must skip
    the item, never fail the ingest.
    """
    model = vision_model()
    key = load_api_key()
    if key is None:
        raise VisionCallError(_safe(f"missing OpenRouter key: write a non-empty {KEY_FILE}", key))
    cap = cap_usd()
    if cap is None:
        raise VisionCallError(
            f"missing or invalid {CAP_ENV} (required in vision mode; a USD amount)"
        )

    sha256_16 = hashlib.sha256(png_or_jpeg_bytes).hexdigest()[:16]
    ckey = make_cache_key(png_or_jpeg_bytes, model)

    cached = _cache().get(ckey)
    if cached is not None:
        # A hit costs nothing: the original cost is already in the ledger.
        text, tokens_in, tokens_out, _stored_cost = cached
        _ledger().record(
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=0.0,
            sha256_16=sha256_16,
            cached=True,
        )
        return VisionResult(
            text=text, tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=0.0, cached=True
        )

    total = _ledger().total()
    if total + PRE_CALL_ESTIMATE_USD > cap:
        raise VisionCapError(
            f"spend cap {cap:.4f} USD would be exceeded: ledger total {total:.4f} USD + "
            f"{PRE_CALL_ESTIMATE_USD:.4f} USD pre-call estimate"
        )

    body = json.dumps(_request_payload(png_or_jpeg_bytes, model)).encode("utf-8")
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    last_error = "unknown error"
    for attempt in range(2):  # the call, then ONE retry on 429/5xx/timeout
        try:
            status, data = _post(API_URL, body, headers, TIMEOUT_S)
        except _TransportError as exc:
            last_error = f"transport error: {_safe(str(exc) or 'unknown', key)}"
        else:
            if 200 <= status < 300:
                return _finish_success(data, model, ckey, sha256_16, key)
            if status == 429 or status >= 500:
                last_error = f"HTTP {status}"
            else:
                # A 4xx (not 429) is a client fault: fail fast, no retry.
                raise VisionCallError(_safe(f"OpenRouter refused the request (HTTP {status})", key))
        if attempt == 0:
            _sleep(RETRY_BACKOFF_S)
    raise VisionCallError(_safe(f"vision OCR failed after 2 attempts: {last_error}", key))


def prefetch(
    items: Sequence[bytes], *, workers: int | None = None
) -> dict[str, VisionResult | VisionCapError | VisionCallError]:
    """Transcribe ``items`` with up to ``workers`` parallel calls (ticket 336).

    Returns {sha256(item): result-or-exception} for every UNIQUE item, in
    any order. A per-item failure (cap, call error) is RETURNED for that item,
    never raised, so one bad item never cancels the batch. Items already in
    the content-addressed cache are served from it without a network call.
    ``workers`` defaults to ``$VISION_OCR_WORKERS`` (4).
    """
    if workers is None:
        workers = _workers()
    unique = list(dict.fromkeys(items))
    results: dict[str, VisionResult | VisionCapError | VisionCallError] = {}
    lock = threading.Lock()

    def _one(item: bytes) -> None:
        try:
            out: VisionResult | VisionCapError | VisionCallError = describe_image(item)
        except (VisionCapError, VisionCallError) as exc:
            out = exc
        with lock:
            results[hashlib.sha256(item).hexdigest()] = out

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        list(pool.map(_one, unique))
    return results


def engine_available() -> bool:
    """True iff the key file exists and the spend cap is valid (ticket 336).

    The check is fully offline (no model call, no network). Each missing
    piece is refused with a clear logged message; the ingest then takes the
    existing "no engine" skip path.
    """
    key_ok = load_api_key() is not None
    cap = cap_usd()
    if not key_ok:
        _log.warning("vision OCR unavailable: missing or empty key file %s", KEY_FILE)
    if cap is None:
        _log.warning(
            "vision OCR unavailable: %s is missing or invalid "
            "(required in vision mode; a USD amount)",
            CAP_ENV,
        )
    return key_ok and cap is not None
