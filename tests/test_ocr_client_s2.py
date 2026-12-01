"""Tests for the Pi OCR client, hash cache and local TSV tesseract (ticket 312, S-2).

Every recorded fixture in ``tests/fixtures/ocr_service_v1/`` is replayed through
the client against a fake HTTP server. Covers: retry with ``Retry-After`` and
jittered backoff on 429/503/transport errors (never on 400/401/413/422/504);
the circuit breaker (5 consecutive failures open it for 60 s, ONE single
half-open ``GET /v1/health`` probe, a 400 never trips it); the SQLite hash
cache (key = sha256(png):engine:engine_version:options_hash; a hit skips HTTP
and survives a restart; the key changes with engine_version; a corrupt cache
is ignored, never fatal; ``VOICE_AGENT_OCR_CACHE=0`` disables it); the
``OCR_BACKEND`` switch (default ``local`` — zero network; ``remote`` errors
surface; ``auto`` falls back to local per page and records the backend in the
session metadata); local TSV confidence/box parsing; and token hygiene (the
bearer token never appears in logs or exceptions).
"""

from __future__ import annotations

import io
import json
import logging
import socket
import sqlite3
import threading
import time
import traceback
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import voice_agent.rag.ocr_client as ocr_client_mod
from voice_agent.rag import ocr_protocol as op
from voice_agent.rag.ocr_client import (
    CircuitOpen,
    OcrCache,
    OcrClient,
    OcrClientError,
    load_token,
    make_key,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "ocr_service_v1"
# A throwaway test credential (no real token is used anywhere in this file).
TOKEN = "ocr-s2" + "-unit" + "-probe" + "-42"
PNG_A = b"\x89PNG-fake-page-A"  # the client never decodes the body; any bytes do
PNG_B = b"\x89PNG-fake-page-B"
DEFAULT_OPTS_HASH = op.options_hash(op.parse_options(None))
TESS_VERSION_1 = "tesseract-5.5.4/eng-fast-a1b2c3d4"
TESS_VERSION_2 = "tesseract-5.5.4/eng-fast-ffff0000"
RESET = object()  # fake-server sentinel: drop the connection with no response


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class SleepRecorder:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def _make_handler(server: FakeOcrServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # silence stderr log
            del format, args

        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            server.requests.append(
                (self.command, self.path, {k: v for k, v in self.headers.items()}, body)
            )
            if server.latency:
                time.sleep(server.latency)
            status, payload, extra = server.route(self.command, self.path, dict(self.headers), body)
            if payload is RESET:
                self.close_connection = True
                self.connection.close()
                return
            data = (
                payload if isinstance(payload, (bytes, bytearray)) else json.dumps(payload).encode()
            )
            self.send_response(status)
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._handle()

        def do_POST(self) -> None:  # noqa: N802
            self._handle()

    return Handler


class FakeOcrServer:
    """A stdlib HTTP server whose behaviour is a test-provided route callable:
    ``route(method, path, headers, body) -> (status, payload, extra_headers)``
    where payload is a JSON-serialisable dict, raw bytes, or ``RESET`` (drop
    the connection with no response)."""

    def __init__(
        self,
        route: Callable[[str, str, dict[str, str], bytes], tuple[int, Any, dict[str, str]]],
        latency: float = 0.0,
    ) -> None:
        self.route = route
        self.latency = latency
        self.requests: list[tuple[str, str, dict[str, str], bytes]] = []
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        assert self._httpd is not None
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> FakeOcrServer:
        class _Httpd(ThreadingHTTPServer):
            daemon_threads = True

        self._httpd = _Httpd(("127.0.0.1", 0), _make_handler(self))
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def post_count(self) -> int:
        return sum(1 for method, _p, _h, _b in self.requests if method == "POST")

    def get_count(self) -> int:
        return sum(1 for method, _p, _h, _b in self.requests if method == "GET")


def _client(
    base_url: str,
    cache_path: Path | None = None,
    *,
    clock: FakeClock | None = None,
    sleeps: SleepRecorder | None = None,
    cache_disabled: bool = False,
) -> OcrClient:
    cache = (
        OcrCache(path=cache_path)
        if (cache_path is not None and not cache_disabled)
        else OcrCache(enabled=False)
    )
    return OcrClient(
        base_url=base_url,
        token=TOKEN,
        cache=cache,
        sleep=sleeps if sleeps is not None else (lambda _s: None),
        clock=clock if clock is not None else time.monotonic,
    )


def _test_png(w: int = 200, h: int = 200) -> bytes:
    """A gradient-with-jitter PNG that passes every ocr_image pre-check.

    (Per-pixel noise aliases away when the solid-check downsamples to
    32x32, so a smooth gradient + per-pixel jitter is used instead — same
    construction as _png_gradient in tests/test_ocr_o1_301.py.)"""
    import random  # noqa: PLC0415

    from PIL import Image  # type: ignore[import-untyped]

    rng = random.Random(312)
    img = Image.new("RGB", (w, h), "white")
    img.putdata(
        [
            (
                (i * 255 // max(w - 1, 1) + rng.randrange(0, 40)) % 256,
                (120 + rng.randrange(0, 40)) % 256,
                (255 - i * 255 // max(w - 1, 1) + rng.randrange(0, 40)) % 256,
            )
            for i in range(w * h)
        ]
    )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _img_ref(sha: str, raw: bytes, rel_key: str = "photo.png") -> Any:
    from voice_agent.rag.images import ImageRef

    return ImageRef(
        rel_key=rel_key,
        locator=rel_key,
        kind="image_file",
        w=200,
        h=200,
        nbytes=len(raw),
        sha256=sha,
    )


def _dead_port() -> int:
    """A local port that nothing is listening on (connection refused)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ----------------------------------------------------------------- replay


def test_health_replays_fixture() -> None:
    srv = FakeOcrServer(lambda m, p, h, b: (200, _fixture("health_ok"), {})).start()
    try:
        client = _client(srv.url, cache_disabled=True)
        assert client.health() == op.parse_health(_fixture("health_ok"))
        method, path, headers, _body = srv.requests[0]
        assert (method, path) == ("GET", "/v1/health")
        assert headers["Authorization"] == f"Bearer {TOKEN}"
    finally:
        srv.stop()


@pytest.mark.parametrize(
    ("name", "engine"),
    [("ocr_tess_ok", "tesseract"), ("ocr_rapid_boxes_ok", "rapidocr")],
)
def test_replay_success_fixtures(name: str, engine: str, tmp_path: Path) -> None:
    srv = FakeOcrServer(lambda m, p, h, b: (200, _fixture(name), {})).start()
    try:
        client = _client(srv.url, tmp_path / "cache.db")
        resp = client.recognize(PNG_A, engine, None)
        assert resp == op.parse_ocr_response(_fixture(name))
        method, path, headers, body = srv.requests[0]
        assert (method, path) == ("POST", f"/v1/ocr?engine={engine}")
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        assert headers["Content-Type"] == "image/png"
        assert body == PNG_A
        # the full options object (with defaults) is sent as X-OCR-Options
        assert json.loads(headers["X-OCR-Options"]) == op.parse_options(None).to_dict()
        assert resp.image_sha256 != "" and len(resp.image_sha256) == 64
    finally:
        srv.stop()


ERR_CASES = (
    ("err_400", 400, 1),  # bad request: 1 attempt, no retry
    ("err_401", 401, 1),
    ("err_413", 413, 1),
    ("err_422", 422, 1),
    ("err_429", 429, 3),  # retried: 1 + 2 retries
    ("err_503", 503, 3),
    ("err_504", 504, 1),  # not retried (per S-2), but it IS a service failure
)


@pytest.mark.parametrize(("name", "status", "attempts"), ERR_CASES)
def test_replay_error_fixtures(name: str, status: int, attempts: int, tmp_path: Path) -> None:
    body = _fixture(name)
    srv = FakeOcrServer(lambda m, p, h, b: (status, body, {})).start()
    sleeps = SleepRecorder()
    try:
        client = _client(srv.url, tmp_path / "cache.db", sleeps=sleeps)
        with pytest.raises(OcrClientError) as ei:
            client.recognize(PNG_A, "tesseract", None)
        err = ei.value
        assert err.status == status
        assert err.code == body["error"]
        assert err.detail == body["detail"]
        assert err.retry_after_s == body["retry_after_s"]
        assert srv.post_count() == attempts
        if status in (429, 503):
            assert len(sleeps.sleeps) == 2
            assert sleeps.sleeps[0] >= body["retry_after_s"]  # honours Retry-After
            assert sleeps.sleeps[1] >= 3.0  # second backoff base
        else:
            assert sleeps.sleeps == []
        # one failed request never opens the breaker (threshold is 5)
        assert client.breaker.state() == "closed"
    finally:
        srv.stop()


def test_retry_honours_retry_after_then_succeeds(tmp_path: Path) -> None:
    calls = {"n": 0}

    def route(m: str, p: str, h: dict[str, str], b: bytes) -> tuple[int, Any, dict[str, str]]:
        calls["n"] += 1
        if calls["n"] == 1:
            return 429, _fixture("err_429"), {"Retry-After": "2"}
        return 200, _fixture("ocr_tess_ok"), {}

    srv = FakeOcrServer(route).start()
    sleeps = SleepRecorder()
    try:
        client = _client(srv.url, tmp_path / "cache.db", sleeps=sleeps)
        resp = client.recognize(PNG_A, "tesseract", None)
        assert resp.engine == "tesseract"
        assert srv.post_count() == 2
        assert len(sleeps.sleeps) == 1
        assert sleeps.sleeps[0] >= 2.0  # Retry-After dominates the 1 s base
        assert sleeps.sleeps[0] <= 15.0  # capped
    finally:
        srv.stop()


def test_retry_on_connection_error_then_succeeds(tmp_path: Path) -> None:
    calls = {"n": 0}

    def route(m: str, p: str, h: dict[str, str], b: bytes) -> tuple[int, Any, dict[str, str]]:
        calls["n"] += 1
        if calls["n"] == 1:
            return 0, RESET, {}
        return 200, _fixture("ocr_tess_ok"), {}

    srv = FakeOcrServer(route).start()
    sleeps = SleepRecorder()
    try:
        client = _client(srv.url, tmp_path / "cache.db", sleeps=sleeps)
        resp = client.recognize(PNG_A, "tesseract", None)
        assert resp.engine == "tesseract"
        assert srv.post_count() == 2
        assert len(sleeps.sleeps) == 1
        assert 1.0 <= sleeps.sleeps[0] <= 1.5  # jittered 1 s base
    finally:
        srv.stop()


def test_options_change_the_cache_key_and_are_sent_canonical(tmp_path: Path) -> None:
    srv = FakeOcrServer(lambda m, p, h, b: (200, _fixture("ocr_tess_ok"), {})).start()
    try:
        client = _client(srv.url, tmp_path / "cache.db")
        client.recognize(PNG_A, "tesseract", {"psm": 6, "dpi_hint": 150})
        _h1 = srv.requests[0][2]
        assert json.loads(_h1["X-OCR-Options"]) == {
            "psm": 6,
            "dpi_hint": 150,
            "limit_side_len": 960,
            "limit_type": "max",
            "lang": "eng",
        }
        # same png, same engine, different options -> a different cache key
        client.recognize(PNG_A, "tesseract", {"psm": 4})
        assert srv.post_count() == 2
        # and the first options set still hits the cache
        client.recognize(PNG_A, "tesseract", {"psm": 6, "dpi_hint": 150})
        assert srv.post_count() == 2
    finally:
        srv.stop()


# ------------------------------------------------------------- circuit breaker


def test_breaker_opens_after_5_failures_then_half_open_probe(tmp_path: Path) -> None:
    clock = FakeClock()
    state = {"healthy": False}

    def route(m: str, p: str, h: dict[str, str], b: bytes) -> tuple[int, Any, dict[str, str]]:
        if m == "GET" and p == "/v1/health":
            return (
                (200, _fixture("health_ok"), {})
                if state["healthy"]
                else (503, _fixture("err_503"), {})
            )
        return (
            (200, _fixture("ocr_tess_ok"), {})
            if state["healthy"]
            else (503, _fixture("err_503"), {})
        )

    srv = FakeOcrServer(route).start()
    try:
        client = _client(srv.url, tmp_path / "cache.db", clock=clock, sleeps=SleepRecorder())
        # 5 consecutive failed requests (each 429-free 503: 3 attempts) -> open
        for _ in range(5):
            with pytest.raises(OcrClientError):
                client.recognize(PNG_A, "tesseract", None)
        assert client.breaker.state() == "open"
        assert srv.post_count() == 15  # 5 requests x (1 + 2 retries)
        # while open (inside the 60 s cooldown): fast CircuitOpen, ZERO HTTP
        with pytest.raises(CircuitOpen):
            client.recognize(PNG_A, "tesseract", None)
        assert srv.post_count() == 15 and srv.get_count() == 0
        # after the cooldown: ONE single half-open health probe; it fails
        clock.advance(60)
        with pytest.raises(CircuitOpen):
            client.recognize(PNG_A, "tesseract", None)
        assert client.breaker.state() == "open"  # re-opened for another 60 s
        assert srv.get_count() == 1 and srv.post_count() == 15  # only the probe went out
        # second cooldown: the probe succeeds -> close -> the request goes through
        clock.advance(60)
        state["healthy"] = True
        resp = client.recognize(PNG_A, "tesseract", None)
        assert resp.engine == "tesseract"
        assert client.breaker.state() == "closed"
        assert srv.get_count() == 2 and srv.post_count() == 16
    finally:
        srv.stop()


def test_400_does_not_trip_the_breaker(tmp_path: Path) -> None:
    srv = FakeOcrServer(lambda m, p, h, b: (400, _fixture("err_400"), {})).start()
    try:
        client = _client(srv.url, tmp_path / "cache.db", sleeps=SleepRecorder())
        for _ in range(10):  # far more than the threshold of 5
            with pytest.raises(OcrClientError) as ei:
                client.recognize(PNG_A, "tesseract", None)
            assert ei.value.code == "bad_options"
        # the service is fine; only the request is bad -> breaker stays closed
        assert client.breaker.state() == "closed"
        assert srv.post_count() == 10  # one attempt each: no retry on 400
    finally:
        srv.stop()


def test_504_counts_toward_breaker_but_is_not_retried(tmp_path: Path) -> None:
    srv = FakeOcrServer(lambda m, p, h, b: (504, _fixture("err_504"), {})).start()
    try:
        client = _client(srv.url, tmp_path / "cache.db", sleeps=SleepRecorder())
        for _ in range(5):
            with pytest.raises(OcrClientError):
                client.recognize(PNG_A, "tesseract", None)
        assert client.breaker.state() == "open"  # 5 service failures
        assert srv.post_count() == 5  # never retried
    finally:
        srv.stop()


def test_success_resets_the_failure_streak(tmp_path: Path) -> None:
    calls = {"n": 0}

    def route(m: str, p: str, h: dict[str, str], b: bytes) -> tuple[int, Any, dict[str, str]]:
        if m == "POST":
            calls["n"] += 1
            if calls["n"] % 3 == 0:  # every third request succeeds
                return 200, _fixture("ocr_tess_ok"), {}
            return 503, _fixture("err_503"), {}
        return 200, _fixture("health_ok"), {}

    srv = FakeOcrServer(route).start()
    try:
        client = _client(srv.url, tmp_path / "cache.db", sleeps=SleepRecorder())
        for i in range(4):
            # 2 failures then a success (reset) x4: the streak never reaches 5
            client.recognize(
                PNG_A, "tesseract", None, engine_version=f"tesseract-5.5.4/eng-fast-ffff000{i}"
            )
        assert client.breaker.state() == "closed"
    finally:
        srv.stop()


# ------------------------------------------------------------------- cache


def test_cache_hit_skips_http_and_survives_restart(tmp_path: Path) -> None:
    srv = FakeOcrServer(lambda m, p, h, b: (200, _fixture("ocr_tess_ok"), {})).start()
    db = tmp_path / "cache.db"
    try:
        client1 = _client(srv.url, db, sleeps=SleepRecorder())
        r1 = client1.recognize(PNG_A, "tesseract", None)
        assert srv.post_count() == 1
        # second pass, same client: 100% hit, zero HTTP
        r2 = client1.recognize(PNG_A, "tesseract", None)
        assert srv.post_count() == 1
        assert r2 == r1
        # a fresh client over the SAME db file simulates a process restart:
        # the persisted prefix->version map lets it hit the exact key
        client2 = _client(srv.url, db, sleeps=SleepRecorder())
        r3 = client2.recognize(PNG_A, "tesseract", None)
        assert srv.post_count() == 1
        assert r3 == op.parse_ocr_response(_fixture("ocr_tess_ok"))
        # a different rendered page is a miss
        client2.recognize(PNG_B, "tesseract", None)
        assert srv.post_count() == 2
        # the cache stores the real per-line data
        assert r3.confidences == (0.93, 0.88, 0.91)
        assert r3.boxes == ((120, 88, 640, 132), (120, 240, 512, 284), (120, 300, 512, 344))
        assert r3.mean_confidence == pytest.approx(0.9067)
    finally:
        srv.stop()


def test_cache_key_changes_with_engine_version(tmp_path: Path) -> None:
    fixture_v2 = dict(_fixture("ocr_tess_ok"))
    fixture_v2["engine_version"] = TESS_VERSION_2
    state = {"body": _fixture("ocr_tess_ok")}

    srv = FakeOcrServer(lambda m, p, h, b: (200, state["body"], {})).start()
    db = tmp_path / "cache.db"
    try:
        client = _client(srv.url, db, sleeps=SleepRecorder())
        r1 = client.recognize(PNG_A, "tesseract", None, engine_version=TESS_VERSION_1)
        assert r1.engine_version == TESS_VERSION_1
        assert srv.post_count() == 1
        # same engine_version -> same key -> hit
        r1b = client.recognize(PNG_A, "tesseract", None, engine_version=TESS_VERSION_1)
        assert srv.post_count() == 1 and r1b == r1
        # a model swap changes the composite engine_version: different key,
        # so the result is fetched fresh (this is how swaps bust the cache)
        state["body"] = fixture_v2
        r2 = client.recognize(PNG_A, "tesseract", None, engine_version=TESS_VERSION_2)
        assert r2.engine_version == TESS_VERSION_2
        assert srv.post_count() == 2
        # the old version's row is still valid under the old key
        r3 = client.recognize(PNG_A, "tesseract", None, engine_version=TESS_VERSION_1)
        assert r3.engine_version == TESS_VERSION_1
        assert srv.post_count() == 2
        assert client.cache.row_count() == 2
    finally:
        srv.stop()


def test_corrupt_cache_file_is_ignored_never_fatal(tmp_path: Path) -> None:
    db = tmp_path / "cache.db"
    db.write_bytes(b"this is not a sqlite database at all, just garbage")
    cache = OcrCache(path=db)
    resp = op.parse_ocr_response(_fixture("ocr_tess_ok"))
    assert cache.lookup("a" * 64, "tesseract", DEFAULT_OPTS_HASH, TESS_VERSION_1) is None
    cache.store("a" * 64, "tesseract", resp, DEFAULT_OPTS_HASH)  # must not raise
    assert cache.lookup("a" * 64, "tesseract", DEFAULT_OPTS_HASH, TESS_VERSION_1) is None
    assert not cache.enabled  # silently disabled, the caller just gets misses


def test_corrupt_cache_row_is_dropped_and_treated_as_miss(tmp_path: Path) -> None:
    db = tmp_path / "cache.db"
    cache = OcrCache(path=db)
    resp = op.parse_ocr_response(_fixture("ocr_tess_ok"))
    cache.store("a" * 64, "tesseract", resp, DEFAULT_OPTS_HASH)
    assert cache.lookup("a" * 64, "tesseract", DEFAULT_OPTS_HASH, TESS_VERSION_1) == resp
    # corrupt the stored payload out-of-band
    conn = sqlite3.connect(str(db))
    key = make_key("a" * 64, "tesseract", TESS_VERSION_1, DEFAULT_OPTS_HASH)
    conn.execute("UPDATE ocr_cache SET payload = 'not-json{{' WHERE key = ?", (key,))
    conn.commit()
    conn.close()
    assert cache.lookup("a" * 64, "tesseract", DEFAULT_OPTS_HASH, TESS_VERSION_1) is None
    # the bad row was dropped, the cache keeps working
    assert cache.lookup("a" * 64, "tesseract", DEFAULT_OPTS_HASH, TESS_VERSION_1) is None
    assert cache.enabled


def test_voice_agent_ocr_cache_0_disables(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("VOICE_AGENT_OCR_CACHE", "0")
    cache = OcrCache(path=tmp_path / "c.db")
    assert not cache.enabled
    resp = op.parse_ocr_response(_fixture("ocr_tess_ok"))
    cache.store("a" * 64, "tesseract", resp, DEFAULT_OPTS_HASH)  # no-op
    assert cache.lookup("a" * 64, "tesseract", DEFAULT_OPTS_HASH, TESS_VERSION_1) is None
    assert not (tmp_path / "c.db").exists()  # never even created the file


def test_cache_path_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    p = tmp_path / "custom" / "ocr_cache.db"
    monkeypatch.setenv("VOICE_AGENT_OCR_CACHE_PATH", str(p))
    cache = OcrCache()
    assert cache.path == p
    cache.store(
        "a" * 64, "tesseract", op.parse_ocr_response(_fixture("ocr_tess_ok")), DEFAULT_OPTS_HASH
    )
    assert p.exists()


# ------------------------------------------------------- local TSV tesseract

TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)
TSV_SAMPLE = "\n".join(
    [
        TSV_HEADER,
        "1\t0\t1\t0\t0\t0\t0\t0\t300\t300\t-1\t",
        "2\t0\t1\t1\t0\t0\t10\t10\t280\t100\t-1\t",
        "3\t0\t1\t1\t1\t0\t12\t20\t200\t60\t-1\t",
        "4\t0\t1\t1\t1\t0\t12\t20\t200\t60\t-1\t",
        "5\t0\t1\t1\t1\t1\t12\t20\t90\t30\t93.5\tRevenue",
        "5\t0\t1\t1\t1\t2\t108\t20\t100\t30\t88.2\t2021",
        "5\t0\t1\t1\t1\t3\t220\t20\t30\t30\t-\t",
        "6\t0\t1\t1\t1\t4\t255\t20\t8\t30\t85.0\t|",
        "4\t0\t1\t1\t2\t0\t15\t80\t105\t28\t-1\t",
        "5\t0\t1\t1\t2\t1\t15\t80\t60\t28\t91.0\tTotal",
        "5\t0\t1\t1\t2\t2\t80\t80\t40\t28\t90.0\t100",
    ]
)


def test_parse_tesseract_tsv_groups_words_computes_conf_and_boxes() -> None:
    from voice_agent.rag.ocr import _parse_tesseract_tsv

    text, confs, boxes = _parse_tesseract_tsv(TSV_SAMPLE)
    assert text == "Revenue 2021\nTotal 100"
    # line conf = mean of the line's word confs / 100 (the remote's formula)
    assert confs == pytest.approx([(93.5 + 88.2) / 2 / 100, (91.0 + 90.0) / 2 / 100])
    # box = union of the line's word boxes (x0, y0, x1, y1)
    assert boxes == [(12, 20, 208, 50), (15, 80, 120, 108)]


def test_parse_tesseract_tsv_garbage_and_blank() -> None:
    from voice_agent.rag.ocr import _parse_tesseract_tsv

    assert _parse_tesseract_tsv("not a tsv at all") is None
    assert _parse_tesseract_tsv("") is None
    assert _parse_tesseract_tsv(TSV_HEADER) == ("", [], [])  # blank page


def test_run_tesseract_uses_tsv_with_omp_thread_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from voice_agent.rag import ocr as ocr_mod

    captured: dict[str, Any] = {}

    class FakeProc:
        returncode = 0
        stdout = TSV_SAMPLE.encode()
        stderr = b"tesseract 9.9.9"

    def fake_run(cmd: list[str], **kw: Any) -> Any:
        captured["cmd"] = cmd
        captured["env"] = kw.get("env")
        return FakeProc()

    monkeypatch.setattr(ocr_mod.shutil, "which", lambda _name: "/usr/bin/tesseract")
    monkeypatch.setattr(ocr_mod.subprocess, "run", fake_run)
    text, line_confs, boxes = ocr_mod.run_tesseract_lines(b"png-bytes")
    assert text == "Revenue 2021\nTotal 100"
    assert line_confs == pytest.approx([0.9085, 0.905])  # REAL confs, not the old fake 0.9
    assert boxes == [(12, 20, 208, 50), (15, 80, 120, 108)]
    assert captured["cmd"][:2] == ["tesseract", "stdin"]
    assert "tsv" in captured["cmd"] and "--dpi" in captured["cmd"]
    assert captured["env"]["OMP_THREAD_LIMIT"] == "1"
    t, conf = ocr_mod.run_tesseract(b"png-bytes")
    assert t == text
    assert conf == pytest.approx((0.9085 + 0.905) / 2)  # mean of the line confs


def test_run_tesseract_nonzero_exit_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    from voice_agent.rag import ocr as ocr_mod

    class FakeProc:
        returncode = 1
        stdout = b""
        stderr = b"eng.traineddata not found"

    monkeypatch.setattr(ocr_mod.shutil, "which", lambda _name: "/usr/bin/tesseract")
    monkeypatch.setattr(ocr_mod.subprocess, "run", lambda *a, **k: FakeProc())
    assert ocr_mod.run_tesseract_lines(b"png-bytes") is None
    assert ocr_mod.run_tesseract(b"png-bytes") is None


def test_run_ocr_uses_real_tesseract_line_confs(monkeypatch: pytest.MonkeyPatch) -> None:
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setenv("OCR_BACKEND", "local")
    monkeypatch.setattr(ocr_mod, "run_rapidocr_lines", lambda _img: None)
    monkeypatch.setattr(
        ocr_mod,
        "run_tesseract_lines",
        lambda _img: ("Line A\nLine B", [0.80, 0.60], [(0, 0, 5, 5), (0, 10, 5, 15)]),
    )
    text, conf, line_confs = ocr_mod.run_ocr(b"png-bytes")
    # the per-line confidences are the engine's REAL values (the old code
    # repeated the whole-image confidence, faking 0.9)
    assert (text, conf, line_confs) == ("Line A\nLine B", 0.70, [0.80, 0.60])


# ---------------------------------------------------------- backend switch


def test_ocr_backend_default_is_local_and_unknown_falls_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.delenv("OCR_BACKEND", raising=False)
    assert ocr_mod._ocr_backend() == "local"
    monkeypatch.setenv("OCR_BACKEND", "totally-bogus")
    with caplog.at_level(logging.WARNING):
        assert ocr_mod._ocr_backend() == "local"
    assert any("OCR_BACKEND" in r.message for r in caplog.records)
    for value in ("local", "remote", "auto"):
        monkeypatch.setenv("OCR_BACKEND", value)
        assert ocr_mod._ocr_backend() == value


def test_local_backend_never_touches_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.delenv("OCR_BACKEND", raising=False)

    def _explode() -> Any:
        raise AssertionError("the OCR client must not be used in local mode")

    monkeypatch.setattr(ocr_mod, "get_ocr_client", _explode)
    monkeypatch.setattr(ocr_mod, "run_rapidocr_lines", lambda _img: ("LOCAL TEXT", [0.9]))
    text, conf, line_confs = ocr_mod.run_ocr(b"png-bytes")
    assert (text, conf, line_confs) == ("LOCAL TEXT", 0.9, [0.9])


def test_remote_backend_errors_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setenv("OCR_BACKEND", "remote")
    client = OcrClient(
        base_url=f"http://127.0.0.1:{_dead_port()}",
        token=TOKEN,
        cache=OcrCache(enabled=False),
        sleep=lambda _s: None,
    )
    monkeypatch.setattr(ocr_mod, "_OCR_CLIENT", client)
    raw = _test_png()
    with pytest.raises(OcrClientError):
        ocr_mod.run_ocr(raw)
    with pytest.raises(OcrClientError):
        ocr_mod.ocr_image(_img_ref("b" * 64, raw), raw, ocr_mod.OcrSession())


def test_auto_falls_back_to_local_when_service_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setenv("OCR_BACKEND", "auto")
    client = OcrClient(
        base_url=f"http://127.0.0.1:{_dead_port()}",
        token=TOKEN,
        cache=OcrCache(enabled=False),
        sleep=lambda _s: None,  # no real backoff waits in this test
    )
    monkeypatch.setattr(ocr_mod, "_OCR_CLIENT", client)
    monkeypatch.setattr(ocr_mod, "run_rapidocr_lines", lambda _img: None)
    monkeypatch.setattr(
        ocr_mod,
        "run_tesseract_lines",
        lambda _img: ("LOCAL LINE ONE\nLOCAL LINE TWO", [0.81, 0.86], []),
    )
    raw = _test_png()
    session = ocr_mod.OcrSession()
    for i in range(6):  # 6 distinct pages
        ref = _img_ref(("a1" + "0" * 62)[:64] if i == 0 else format(i, "064x"), raw)
        text, _conf, note = ocr_mod.ocr_image(ref, raw, session)
        assert text == "LOCAL LINE ONE\nLOCAL LINE TWO" and note == "read"
    # every page fell back to local (service never came up)
    assert all(meta["backend"] == "local" for meta in session.ocr_meta.values())
    assert list(session.ocr_meta.values())[0]["engine"] == "tesseract"
    # 5 consecutive failures opened the breaker; page 6 was served with zero
    # connection attempts (CircuitOpen, then straight to local)
    assert client.breaker.state() == "open"


def test_auto_uses_remote_and_records_backend_when_service_is_up(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setenv("OCR_BACKEND", "auto")
    srv = FakeOcrServer(
        lambda m, p, h, b: (
            (200, _fixture("health_ok"), {}) if m == "GET" else (200, _fixture("ocr_tess_ok"), {})
        )
    ).start()
    try:
        client = _client(srv.url, tmp_path / "cache.db", sleeps=SleepRecorder())
        monkeypatch.setattr(ocr_mod, "_OCR_CLIENT", client)
        raw = _test_png()
        session = ocr_mod.OcrSession()
        ref = _img_ref("c" * 64, raw)
        text, conf, note = ocr_mod.ocr_image(ref, raw, session)
        fixture = _fixture("ocr_tess_ok")
        assert text == "\n".join(fixture["lines"])
        assert note == "read"
        meta = session.ocr_meta[ref.sha256]
        assert meta["backend"] == "remote"
        assert meta["engine"] == "tesseract"
        assert meta["engine_version"] == TESS_VERSION_1
        assert meta["image_sha256"] == fixture["image_sha256"]
        # conf is the mean of the per-line confidences (the server's
        # mean_confidence is that value rounded to 4 dp in the fixture)
        assert conf == pytest.approx(sum(fixture["confidences"]) / len(fixture["confidences"]))
        assert srv.post_count() == 1
    finally:
        srv.stop()


def test_engine_available_is_backend_aware(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from voice_agent.rag import ocr as ocr_mod

    dead_client = OcrClient(
        base_url=f"http://127.0.0.1:{_dead_port()}",
        token=TOKEN,
        cache=OcrCache(enabled=False),
    )
    monkeypatch.setattr(ocr_mod, "_build_rapidocr_engine", lambda: False)

    # remote + no local engine + service down -> False
    monkeypatch.setenv("OCR_BACKEND", "remote")
    monkeypatch.setattr(ocr_mod.shutil, "which", lambda _name: None)
    monkeypatch.setattr(ocr_mod, "_OCR_CLIENT", dead_client)
    assert ocr_mod.engine_available() is False

    # remote + service healthy -> True
    srv = FakeOcrServer(lambda m, p, h, b: (200, _fixture("health_ok"), {})).start()
    try:
        monkeypatch.setattr(
            ocr_mod, "_OCR_CLIENT", _client(srv.url, tmp_path / "c.db", cache_disabled=True)
        )
        assert ocr_mod.engine_available() is True
        # auto + service down + local tesseract present -> True (local path)
        monkeypatch.setenv("OCR_BACKEND", "auto")
        monkeypatch.setattr(ocr_mod.shutil, "which", lambda _name: "/usr/bin/tesseract")
        monkeypatch.setattr(ocr_mod, "_OCR_CLIENT", dead_client)
        assert ocr_mod.engine_available() is True
    finally:
        srv.stop()
        monkeypatch.setenv("OCR_BACKEND", "local")


# ------------------------------------------------------------- token hygiene


def test_token_never_in_logs_or_exceptions(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    body = {"error": "internal", "detail": "boom", "retry_after_s": None}
    srv = FakeOcrServer(lambda m, p, h, b: (500, body, {})).start()
    try:
        with caplog.at_level(logging.DEBUG, logger="voice_agent.rag.ocr_client"):
            client = OcrClient(base_url=srv.url, token=TOKEN, cache=OcrCache(enabled=False))
            exc_text = ""
            tb_text = ""
            try:
                client.recognize(PNG_A, "tesseract", None)
            except OcrClientError as exc:
                exc_text = str(exc)
                tb_text = traceback.format_exc()
        log_text = " ".join(r.getMessage() for r in caplog.records)
        blob = exc_text + " " + tb_text + " " + log_text + " " + repr(client)
        assert TOKEN not in blob  # never in the exception, its traceback, or logs
        assert "boom" in exc_text  # the server's safe detail does surface
        # but the token WAS sent on the wire (auth works)
        assert srv.requests[0][2]["Authorization"] == f"Bearer {TOKEN}"
    finally:
        srv.stop()


def test_missing_token_fails_without_http(tmp_path: Path) -> None:
    srv = FakeOcrServer(lambda m, p, h, b: (200, _fixture("ocr_tess_ok"), {})).start()
    try:
        client = OcrClient(base_url=srv.url, token="", cache=OcrCache(enabled=False))
        with pytest.raises(OcrClientError, match="missing LAN token"):
            client.recognize(PNG_A, "tesseract", None)
        assert srv.requests == []  # rejected client-side, nothing went out
    finally:
        srv.stop()


def test_load_token_prefers_env_then_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("LAN_SPEECH_TOKEN", raising=False)
    tokfile = tmp_path / "lan_speech_token"
    tokfile.write_text("file-" + "value\n")
    monkeypatch.setattr(ocr_client_mod, "TOKEN_FILE", tokfile)
    assert load_token() == "file-" + "value"
    monkeypatch.setenv("LAN_SPEECH_TOKEN", "env-" + "value")
    assert load_token() == "env-" + "value"
    monkeypatch.delenv("LAN_SPEECH_TOKEN", raising=False)
    tokfile.unlink()
    assert load_token() is None


# ----------------------------------------------------------- compress_level


def test_normalize_image_encodes_with_compress_level_1() -> None:
    from PIL import Image  # type: ignore[import-untyped]

    from voice_agent.rag.ocr import _normalize_image

    raw = _test_png(240, 200)  # below max_long: no resize
    out = _normalize_image(raw, max_long=960)
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    expected = io.BytesIO()
    img.save(expected, format="PNG", compress_level=1)
    assert out == expected.getvalue()
    six = io.BytesIO()
    img.save(six, format="PNG", compress_level=6)  # the old default
    assert out != six.getvalue()  # it really is the faster level-1 encoding
