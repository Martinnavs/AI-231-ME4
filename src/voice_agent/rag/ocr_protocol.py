"""Shared OCR service protocol (ticket 310, S-0): shapes, constants, validation, hashing.

Pure Python standard library, so the identical module imports in BOTH the Pi (``pi-rag``)
venv and the laptop venv. The server (S-1) and the Pi client (S-2) serialize and parse
against these shapes, so neither can drift from ``docs/OCR-SERVICE-CONTRACT.md`` (v1.1)
without a ``PROTOCOL_VERSION`` bump and fixture regeneration.

Mirrors the pattern of ``src/lan_speech/protocol.py``: frozen dataclasses with ``to_json``
and strict module-level ``parse_*`` validators that raise :class:`ProtocolError` on
unknown keys, wrong types, or out-of-range values.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "BODY_READ_TIMEOUT_S",
    "CORE_BUDGET",
    "DETAIL_MAX_LEN",
    "DPI_HINT_RANGE",
    "ENGINES",
    "ENGINE_TIMEOUT_S",
    "ERROR_CODES",
    "ErrorResponse",
    "EngineHealth",
    "HealthResponse",
    "LANG_ALLOWLIST",
    "LIMIT_SIDE_LEN_RANGE",
    "LIMIT_TYPES",
    "MAX_CONNECTIONS",
    "MAX_IMAGE_BYTES",
    "MAX_PIXELS",
    "MAX_QUEUE_WAIT_S",
    "MAX_QUEUED",
    "MAX_RETRY_AFTER_S",
    "MAX_SIDE_PX",
    "OcrOptions",
    "OcrResponse",
    "PORT_OCR",
    "PROTOCOL_VERSION",
    "ProtocolError",
    "PSM_RANGE",
    "SERVICE_NAME",
    "options_hash",
    "parse_error",
    "parse_health",
    "parse_options",
    "parse_ocr_response",
]

PROTOCOL_VERSION = "1.1"
SERVICE_NAME = "ocr"
PORT_OCR = 8797

MAX_IMAGE_BYTES = 12 * 1024 * 1024  # Content-Length pre-read cap (12 MiB)
MAX_SIDE_PX = 6000
MAX_PIXELS = 25_000_000  # w * h cap; the PNG-bomb guard

ENGINES: tuple[str, ...] = ("tesseract", "rapidocr")
# Languages the laptop image actually ships traineddata for (v1.1: eng only).
LANG_ALLOWLIST: frozenset[str] = frozenset({"eng"})

CORE_BUDGET = 4  # shared weighted semaphore budget (physical cores)
MAX_QUEUED = 8  # max waiters for a core unit; beyond this, immediate 429
MAX_QUEUE_WAIT_S = 15  # seconds a waiter may hold before it gets 429

ENGINE_TIMEOUT_S = 60  # per-image engine timeout (504)
MAX_CONNECTIONS = 16
BODY_READ_TIMEOUT_S = 15
MAX_RETRY_AFTER_S = 60.0  # cap on error.retry_after_s
DETAIL_MAX_LEN = 200  # error.detail length cap

PSM_RANGE = (0, 13)
DPI_HINT_RANGE = (72, 600)
LIMIT_SIDE_LEN_RANGE = (256, 4096)
LIMIT_TYPES = ("max", "min")

_DEFAULT_PSM = 3
_DEFAULT_DPI_HINT = 200
_DEFAULT_LIMIT_SIDE_LEN = 960
_DEFAULT_LIMIT_TYPE = "max"
_DEFAULT_LANG = "eng"

ERROR_CODES: frozenset[str] = frozenset(
    {
        "bad_image",
        "bad_options",
        "unauthorized",
        "image_too_large",
        "unsupported_media_type",
        "unknown_engine",
        "not_found",
        "method_not_allowed",
        "queue_full",
        "engine_unavailable",
        "engine_timeout",
        "internal",
    }
)

# Composite engine_version: '<engine>-<version>/<model ident>-<hash8>', e.g.
# 'tesseract-5.5.4/eng-fast-a1b2c3d4' or
# 'rapidocr-3.10.0/PP-OCRv6_det_small+rec_small-e5f6a7b8'. The hash makes model/tessdata
# swaps bust the Pi cache.
ENGINE_VERSION_RE = re.compile(r"[a-z]+-\d[A-Za-z0-9.]*/[A-Za-z0-9._+\-]+")
LANG_RE = re.compile(r"[a-z]{3}(\+[a-z]{3})*")
SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")


class ProtocolError(ValueError):
    """Raised when a payload is invalid: unknown key, wrong type, or out-of-range value."""


# --------------------------------------------------------------------------- helpers


def _coerce_obj(data: str | Mapping[str, Any] | None, what: str) -> dict[str, Any]:
    """Accept a JSON string, a mapping, or None (empty); always return a fresh dict."""
    if data is None:
        return {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            raise ProtocolError(f"{what}: not valid JSON") from None
    if not isinstance(data, Mapping):
        raise ProtocolError(f"{what}: expected JSON object, got {type(data).__name__}")
    return dict(data)


def _reject_unknown(obj: Mapping[str, Any], allowed: frozenset[str], what: str) -> None:
    extra = set(obj) - allowed
    if extra:
        raise ProtocolError(f"{what}: unknown keys {sorted(extra)!r}")


def _required(obj: Mapping[str, Any], key: str, what: str) -> Any:
    if key not in obj:
        raise ProtocolError(f"{what}.{key}: missing required key")
    return obj[key]


def _str(obj: Mapping[str, Any], key: str, what: str) -> str:
    value = _required(obj, key, what)
    if not isinstance(value, str):
        raise ProtocolError(f"{what}.{key}: expected string, got {type(value).__name__}")
    return value


def _str_if(obj: Mapping[str, Any], key: str, what: str, default: str) -> str:
    if key not in obj:
        return default
    return _str(obj, key, what)


def _bool(obj: Mapping[str, Any], key: str, what: str) -> bool:
    value = _required(obj, key, what)
    if not isinstance(value, bool):
        raise ProtocolError(f"{what}.{key}: expected boolean, got {type(value).__name__}")
    return value


def _int(obj: Mapping[str, Any], key: str, what: str, lo: int, hi: int) -> int:
    value = _required(obj, key, what)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError(f"{what}.{key}: expected integer, got {type(value).__name__}")
    if not lo <= value <= hi:
        raise ProtocolError(f"{what}.{key}: {value} out of range {lo}..{hi}")
    return value


def _int_if(obj: Mapping[str, Any], key: str, what: str, default: int, lo: int, hi: int) -> int:
    if key not in obj:
        return default
    return _int(obj, key, what, lo, hi)


def _number(obj: Mapping[str, Any], key: str, what: str, lo: float, hi: float | None) -> float:
    value = _required(obj, key, what)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError(f"{what}.{key}: expected number, got {type(value).__name__}")
    number = float(value)
    if number < lo or (hi is not None and number > hi):
        raise ProtocolError(f"{what}.{key}: {number} out of range {lo}..{hi}")
    return number


def _list(obj: Mapping[str, Any], key: str, what: str) -> list[Any]:
    value = _required(obj, key, what)
    if not isinstance(value, list):
        raise ProtocolError(f"{what}.{key}: expected list, got {type(value).__name__}")
    return value


def _dict(obj: Mapping[str, Any], key: str, what: str) -> dict[str, Any]:
    value = _required(obj, key, what)
    if not isinstance(value, Mapping):
        raise ProtocolError(f"{what}.{key}: expected object, got {type(value).__name__}")
    return dict(value)


def _str_list(obj: Mapping[str, Any], key: str, what: str) -> list[str]:
    out: list[str] = []
    for i, value in enumerate(_list(obj, key, what)):
        if not isinstance(value, str):
            raise ProtocolError(f"{what}.{key}[{i}]: expected string, got {type(value).__name__}")
        out.append(value)
    return out


def _check_range(what: str, value: int, lo: int, hi: int) -> None:
    if not lo <= value <= hi:
        raise ProtocolError(f"{what}: {value} out of range {lo}..{hi}")


def _check_engine_version(engine: str, engine_version: str, what: str) -> None:
    if ENGINE_VERSION_RE.fullmatch(engine_version) is None:
        raise ProtocolError(
            f"{what}.engine_version: {engine_version!r} is not the composite form "
            "'<engine>-<version>/<model>-<hash8>'"
        )
    head = engine_version.split("/", 1)[0]
    if not head.startswith(f"{engine}-"):
        raise ProtocolError(
            f"{what}.engine_version: {engine_version!r} does not belong to engine {engine!r}"
        )


# ------------------------------------------------------------------- OcrOptions


@dataclass(frozen=True)
class OcrOptions:
    """Per-request OCR options: the full allowlist, with the v1.1 defaults.

    Validation happens in :meth:`__post_init__` (and again in :func:`parse_options`,
    which additionally rejects unknown keys), so a hand-built instance is safe to pass
    to :func:`options_hash`.
    """

    psm: int = _DEFAULT_PSM
    dpi_hint: int = _DEFAULT_DPI_HINT
    limit_side_len: int = _DEFAULT_LIMIT_SIDE_LEN
    limit_type: str = _DEFAULT_LIMIT_TYPE
    lang: str = _DEFAULT_LANG

    def __post_init__(self) -> None:
        _check_range("psm", self.psm, *PSM_RANGE)
        _check_range("dpi_hint", self.dpi_hint, *DPI_HINT_RANGE)
        _check_range("limit_side_len", self.limit_side_len, *LIMIT_SIDE_LEN_RANGE)
        if self.limit_type not in LIMIT_TYPES:
            raise ProtocolError(f"limit_type: {self.limit_type!r} not in {list(LIMIT_TYPES)}")
        if LANG_RE.fullmatch(self.lang) is None:
            raise ProtocolError(f"lang: {self.lang!r} does not match 'xxx' or 'xxx+xxx'")
        if self.lang not in LANG_ALLOWLIST:
            raise ProtocolError(
                f"lang: {self.lang!r} not in LANG_ALLOWLIST {sorted(LANG_ALLOWLIST)!r}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "psm": self.psm,
            "dpi_hint": self.dpi_hint,
            "limit_side_len": self.limit_side_len,
            "limit_type": self.limit_type,
            "lang": self.lang,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


_OPTION_KEYS: frozenset[str] = frozenset(
    {"psm", "dpi_hint", "limit_side_len", "limit_type", "lang"}
)


def parse_options(data: str | Mapping[str, Any] | None) -> OcrOptions:
    """Validate an options payload (JSON string, mapping, or None = all defaults).

    Raises :class:`ProtocolError` on unknown keys, wrong types, or out-of-range values;
    the server maps that to ``400 bad_options``.
    """
    obj = _coerce_obj(data, "options")
    _reject_unknown(obj, _OPTION_KEYS, "options")
    return OcrOptions(
        psm=_int_if(obj, "psm", "options", _DEFAULT_PSM, *PSM_RANGE),
        dpi_hint=_int_if(obj, "dpi_hint", "options", _DEFAULT_DPI_HINT, *DPI_HINT_RANGE),
        limit_side_len=_int_if(
            obj, "limit_side_len", "options", _DEFAULT_LIMIT_SIDE_LEN, *LIMIT_SIDE_LEN_RANGE
        ),
        limit_type=_str_if(obj, "limit_type", "options", _DEFAULT_LIMIT_TYPE),
        lang=_str_if(obj, "lang", "options", _DEFAULT_LANG),
    )


def options_hash(options: OcrOptions) -> str:
    """Stable sha256 hex of the canonical (sorted, compact) options JSON.

    Key-order independent: parsing the same options from any key order yields the same
    hash. The Pi uses it as the last component of the per-image OCR cache key
    (``sha256(png) + ":" + engine + ":" + engine_version + ":" + options_hash``).
    """
    payload = json.dumps(options.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------- EngineHealth


@dataclass(frozen=True)
class EngineHealth:
    """Per-engine state inside the health object.

    ``engine_version`` is the composite string (see the contract) or ``""`` when the
    engine has never loaded. ``slots * core_cost`` is the engine's share of the weighted
    core budget.
    """

    available: bool
    engine_version: str
    slots: int
    core_cost: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "engine_version": self.engine_version,
            "slots": self.slots,
            "core_cost": self.core_cost,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


# -------------------------------------------------------------- HealthResponse


@dataclass(frozen=True)
class HealthResponse:
    """``GET /v1/health`` body (see the contract for the full field table)."""

    ok: bool
    service: str
    version: str
    engines: dict[str, EngineHealth]
    queue: dict[str, int]
    physical_cores: int
    logical_cpus: int
    core_budget: int
    max_image_bytes: int
    max_side_px: int
    max_pixels: int
    max_queued: int
    max_queue_wait_s: int
    uptime_s: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "service": self.service,
            "version": self.version,
            "engines": {name: eh.to_dict() for name, eh in self.engines.items()},
            "queue": dict(self.queue),
            "physical_cores": self.physical_cores,
            "logical_cpus": self.logical_cpus,
            "core_budget": self.core_budget,
            "max_image_bytes": self.max_image_bytes,
            "max_side_px": self.max_side_px,
            "max_pixels": self.max_pixels,
            "max_queued": self.max_queued,
            "max_queue_wait_s": self.max_queue_wait_s,
            "uptime_s": self.uptime_s,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


_ENGINE_HEALTH_KEYS: frozenset[str] = frozenset(
    {"available", "engine_version", "slots", "core_cost"}
)


def _parse_engine_health(raw: Mapping[str, Any], name: str) -> EngineHealth:
    what = f"health.engines.{name}"
    if not isinstance(raw, Mapping):
        raise ProtocolError(f"{what}: expected object, got {type(raw).__name__}")
    _reject_unknown(raw, _ENGINE_HEALTH_KEYS, what)
    available = _bool(raw, "available", what)
    engine_version = _str(raw, "engine_version", what)
    if available and engine_version == "":
        raise ProtocolError(f"{what}.engine_version: required while available")
    if engine_version != "":
        _check_engine_version(name, engine_version, what)
    return EngineHealth(
        available=available,
        engine_version=engine_version,
        slots=_int(raw, "slots", what, 1, 256),
        core_cost=_int(raw, "core_cost", what, 1, 64),
    )


_HEALTH_KEYS: frozenset[str] = frozenset(
    {
        "ok",
        "service",
        "version",
        "engines",
        "queue",
        "physical_cores",
        "logical_cpus",
        "core_budget",
        "max_image_bytes",
        "max_side_px",
        "max_pixels",
        "max_queued",
        "max_queue_wait_s",
        "uptime_s",
    }
)


def parse_health(data: str | Mapping[str, Any]) -> HealthResponse:
    """Validate a health object.

    Rejects unknown keys, wrong types, and drift from the pinned constants
    (``max_*`` must equal the module constants; ``version`` must equal
    ``PROTOCOL_VERSION``).
    """
    obj = _coerce_obj(data, "health")
    _reject_unknown(obj, _HEALTH_KEYS, "health")
    service = _str(obj, "service", "health")
    if service != SERVICE_NAME:
        raise ProtocolError(f"health.service: expected {SERVICE_NAME!r}, got {service!r}")
    version = _str(obj, "version", "health")
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"health.version: expected {PROTOCOL_VERSION!r}, got {version!r}")

    engines_raw = _dict(obj, "engines", "health")
    if set(engines_raw) != set(ENGINES):
        raise ProtocolError(f"health.engines: must list exactly {sorted(ENGINES)}")
    engines = {name: _parse_engine_health(engines_raw[name], name) for name in ENGINES}

    queue_raw = _dict(obj, "queue", "health")
    if set(queue_raw) != set(ENGINES):
        raise ProtocolError(f"health.queue: must list exactly {sorted(ENGINES)}")
    queue = {name: _int(queue_raw, name, "health.queue", 0, 10**6) for name in ENGINES}

    physical_cores = _int(obj, "physical_cores", "health", 1, 1024)
    logical_cpus = _int(obj, "logical_cpus", "health", 1, 4096)
    if logical_cpus < physical_cores:
        raise ProtocolError("health: logical_cpus must be >= physical_cores")
    core_budget = _int(obj, "core_budget", "health", 1, 1024)
    for name, eh in engines.items():
        if eh.slots * eh.core_cost > core_budget:
            raise ProtocolError(
                f"health.engines.{name}: slots*core_cost={eh.slots * eh.core_cost} "
                f"exceeds core_budget={core_budget}"
            )

    if _int(obj, "max_image_bytes", "health", 1, 10**12) != MAX_IMAGE_BYTES:
        raise ProtocolError("health.max_image_bytes must equal MAX_IMAGE_BYTES")
    if _int(obj, "max_side_px", "health", 1, 10**6) != MAX_SIDE_PX:
        raise ProtocolError("health.max_side_px must equal MAX_SIDE_PX")
    if _int(obj, "max_pixels", "health", 1, 10**9) != MAX_PIXELS:
        raise ProtocolError("health.max_pixels must equal MAX_PIXELS")
    if _int(obj, "max_queued", "health", 1, 10**6) != MAX_QUEUED:
        raise ProtocolError("health.max_queued must equal MAX_QUEUED")
    if _int(obj, "max_queue_wait_s", "health", 1, 10**4) != MAX_QUEUE_WAIT_S:
        raise ProtocolError("health.max_queue_wait_s must equal MAX_QUEUE_WAIT_S")

    return HealthResponse(
        ok=_bool(obj, "ok", "health"),
        service=service,
        version=version,
        engines=engines,
        queue=queue,
        physical_cores=physical_cores,
        logical_cpus=logical_cpus,
        core_budget=core_budget,
        max_image_bytes=MAX_IMAGE_BYTES,
        max_side_px=MAX_SIDE_PX,
        max_pixels=MAX_PIXELS,
        max_queued=MAX_QUEUED,
        max_queue_wait_s=MAX_QUEUE_WAIT_S,
        uptime_s=_number(obj, "uptime_s", "health", 0.0, None),
    )


# ----------------------------------------------------------------- OcrResponse


@dataclass(frozen=True)
class OcrResponse:
    """``POST /v1/ocr`` 200 body; ``lines``, ``confidences`` and ``boxes`` are equal-length.

    ``boxes`` is always present (v1.1): one axis-aligned ``[x0, y0, x1, y1]`` per line in
    input-image pixel coordinates, so the Pi can rebuild table rows.
    """

    engine: str
    engine_version: str
    lines: tuple[str, ...]
    confidences: tuple[float, ...]
    boxes: tuple[tuple[int, int, int, int], ...]
    mean_confidence: float
    image_sha256: str
    ms: int
    queued_ms: int
    width: int
    height: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "engine_version": self.engine_version,
            "lines": list(self.lines),
            "confidences": list(self.confidences),
            "boxes": [list(box) for box in self.boxes],
            "mean_confidence": self.mean_confidence,
            "image_sha256": self.image_sha256,
            "ms": self.ms,
            "queued_ms": self.queued_ms,
            "width": self.width,
            "height": self.height,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


_OCR_KEYS: frozenset[str] = frozenset(
    {
        "engine",
        "engine_version",
        "lines",
        "confidences",
        "boxes",
        "mean_confidence",
        "image_sha256",
        "ms",
        "queued_ms",
        "width",
        "height",
    }
)


def _unit_confidence(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError(f"{what}: expected number in 0..1, got {type(value).__name__}")
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ProtocolError(f"{what}: {number} outside 0..1")
    return number


def _box_list(
    obj: Mapping[str, Any], key: str, what: str, width: int, height: int
) -> list[tuple[int, int, int, int]]:
    out: list[tuple[int, int, int, int]] = []
    for i, value in enumerate(_list(obj, key, what)):
        if not isinstance(value, list) or len(value) != 4:
            raise ProtocolError(f"{what}.{key}[{i}]: expected [x0, y0, x1, y1]")
        if any(isinstance(c, bool) or not isinstance(c, int) for c in value):
            raise ProtocolError(f"{what}.{key}[{i}]: coordinates must be integers")
        x0, y0, x1, y1 = (int(value[0]), int(value[1]), int(value[2]), int(value[3]))
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ProtocolError(f"{what}.{key}[{i}]: box out of image bounds")
        out.append((x0, y0, x1, y1))
    return out


def parse_ocr_response(data: str | Mapping[str, Any]) -> OcrResponse:
    """Validate a 200 OCR response.

    Rejects unknown keys, wrong types, a non-composite ``engine_version``, and any
    length mismatch among ``lines`` / ``confidences`` / ``boxes``.
    """
    obj = _coerce_obj(data, "ocr response")
    _reject_unknown(obj, _OCR_KEYS, "ocr response")

    engine = _str(obj, "engine", "ocr response")
    if engine not in ENGINES:
        raise ProtocolError(f"ocr response.engine: unknown engine {engine!r}")
    engine_version = _str(obj, "engine_version", "ocr response")
    _check_engine_version(engine, engine_version, "ocr response")

    lines = _str_list(obj, "lines", "ocr response")
    confidences = [
        _unit_confidence(value, f"ocr response.confidences[{i}]")
        for i, value in enumerate(_list(obj, "confidences", "ocr response"))
    ]
    if len(confidences) != len(lines):
        raise ProtocolError(
            f"ocr response: confidences length {len(confidences)} != lines length {len(lines)}"
        )
    width = _int(obj, "width", "ocr response", 1, MAX_SIDE_PX)
    height = _int(obj, "height", "ocr response", 1, MAX_SIDE_PX)
    if width * height > MAX_PIXELS:
        raise ProtocolError(
            f"ocr response: width*height {width * height} exceeds MAX_PIXELS {MAX_PIXELS}"
        )
    boxes = _box_list(obj, "boxes", "ocr response", width, height)
    if len(boxes) != len(lines):
        raise ProtocolError(f"ocr response: boxes length {len(boxes)} != lines length {len(lines)}")

    image_sha256 = _str(obj, "image_sha256", "ocr response")
    if SHA256_HEX_RE.fullmatch(image_sha256) is None:
        raise ProtocolError("ocr response.image_sha256: expected 64 lowercase hex chars")

    return OcrResponse(
        engine=engine,
        engine_version=engine_version,
        lines=tuple(lines),
        confidences=tuple(confidences),
        boxes=tuple(boxes),
        mean_confidence=_number(obj, "mean_confidence", "ocr response", 0.0, 1.0),
        image_sha256=image_sha256,
        ms=_int(obj, "ms", "ocr response", 0, 10**9),
        queued_ms=_int(obj, "queued_ms", "ocr response", 0, 10**9),
        width=width,
        height=height,
    )


# ----------------------------------------------------------------- ErrorResponse


@dataclass(frozen=True)
class ErrorResponse:
    """The ONE error shape used by every non-200 response.

    ``retry_after_s`` is ``None`` (JSON null) when the same request cannot succeed,
    otherwise a positive number of seconds (capped at ``MAX_RETRY_AFTER_S``).
    """

    error: str
    detail: str
    retry_after_s: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": self.error,
            "detail": self.detail,
            "retry_after_s": self.retry_after_s,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)


_ERROR_KEYS: frozenset[str] = frozenset({"error", "detail", "retry_after_s"})


def parse_error(data: str | Mapping[str, Any]) -> ErrorResponse:
    """Validate the unified error body.

    ``retry_after_s`` must be present (null or a positive number of seconds <=
    ``MAX_RETRY_AFTER_S``); ``error`` must be a known code; ``detail`` must be a short
    safe string (1..DETAIL_MAX_LEN chars).
    """
    obj = _coerce_obj(data, "error")
    _reject_unknown(obj, _ERROR_KEYS, "error")
    code = _str(obj, "error", "error")
    if code not in ERROR_CODES:
        raise ProtocolError(f"error.error: unknown code {code!r}")
    detail = _str(obj, "detail", "error")
    if not 1 <= len(detail) <= DETAIL_MAX_LEN:
        raise ProtocolError(f"error.detail: must be 1..{DETAIL_MAX_LEN} chars, got {len(detail)}")
    if "retry_after_s" not in obj:
        raise ProtocolError("error.retry_after_s: required (use null when not retryable)")
    retry = obj["retry_after_s"]
    if retry is None:
        retry_after_s: float | None = None
    elif isinstance(retry, bool) or not isinstance(retry, (int, float)):
        raise ProtocolError(
            f"error.retry_after_s: expected number or null, got {type(retry).__name__}"
        )
    else:
        seconds = float(retry)
        if not 0 < seconds <= MAX_RETRY_AFTER_S:
            raise ProtocolError(f"error.retry_after_s: {seconds} outside (0, {MAX_RETRY_AFTER_S}]")
        retry_after_s = seconds
    return ErrorResponse(error=code, detail=detail, retry_after_s=retry_after_s)
