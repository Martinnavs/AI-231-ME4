"""Tests for the laptop OCR model server (ticket 311, S-1).

A real server on 127.0.0.1 with an ephemeral port; fakes for the engines.
Every response is validated through ``voice_agent.rag.ocr_protocol.parse_*``
and checked against the recorded fixtures in tests/fixtures/ocr_service_v1/.
"""

from __future__ import annotations

import hashlib
import json
import socket
import struct
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from lan_ocr.engines import (
    Engine,
    EngineOutput,
    EngineTimeout,
    EngineUnavailable,
    RapidOcrEngine,
    TesseractEngine,
    parse_tsv_text,
)
from lan_ocr.server import OcrServer, WeightedCoreGate, load_token
from voice_agent.rag.ocr_protocol import (
    MAX_IMAGE_BYTES,
    MAX_PIXELS,
    MAX_QUEUE_WAIT_S,
    MAX_QUEUED,
    MAX_SIDE_PX,
    OcrOptions,
    ProtocolError,
    parse_error,
    parse_health,
    parse_ocr_response,
)

FIXTURES = Path(__file__).parent / "fixtures" / "ocr_service_v1"
TOKEN = "unit-test-token-0123456789"


# ----------------------------------------------------------------- helpers


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def make_png(width: int, height: int, data: bytes | None = None) -> bytes:
    """A real PNG (data=None -> white RGB). Header-only chunks never allocate pixels."""

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    if data is None:
        from PIL import Image

        buf = __import__("io").BytesIO()
        Image.new("RGB", (width, height), "white").save(buf, format="PNG")
        return buf.getvalue()
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


class FakeEngine(Engine):
    """A controllable stand-in engine with a valid composite engine_version."""

    available: bool = True  # plain attributes shadowing the base class properties
    engine_version: str = ""

    def __init__(
        self,
        name: str,
        lines: tuple[str, ...] = ("Quarterly Revenue Summary",),
        confidences: tuple[float, ...] = (0.95,),
        boxes: tuple[tuple[int, int, int, int], ...] = ((10, 10, 200, 40),),
        sleep_s: float = 0.0,
        hang: bool = False,
        available: bool = True,
    ) -> None:
        self.name = name
        self.core_cost = 1 if name == "tesseract" else 2
        self.lines, self.confidences, self.boxes = lines, confidences, boxes
        self.available = available
        self._sleep_s, self._hang = sleep_s, hang
        self.engine_version = f"{name}-9.9.9/eng-fast-01234567"
        self.calls: list[tuple[int, OcrOptions, float]] = []
        self._in_flight = 0

    @property
    def in_flight(self) -> int:
        return self._in_flight

    def run(self, image: bytes, options: OcrOptions, deadline_s: float) -> EngineOutput:
        self.calls.append((len(image), options, deadline_s))
        self._in_flight += 1
        try:
            if self._hang:
                time.sleep(max(deadline_s, 0.05))
                raise EngineTimeout(
                    f"{self.name} exceeded the {deadline_s:.0f} s per-image timeout; "
                    "worker killed and respawned"
                )
            if self._sleep_s:
                time.sleep(self._sleep_s)
            return EngineOutput(self.lines, self.confidences, self.boxes)
        finally:
            self._in_flight -= 1


def http_request(
    host: str,
    port: int,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any] | bytes]:
    import http.client

    conn = http.client.HTTPConnection(host, port, timeout=30)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        try:
            return resp.status, hdrs, json.loads(raw)
        except json.JSONDecodeError:
            return resp.status, hdrs, raw
    finally:
        conn.close()


def raw_http_request(host: str, port: int, request: bytes) -> tuple[int, dict[str, str], bytes]:
    with socket.create_connection((host, port), timeout=30) as sock:
        sock.sendall(request)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        status = int(lines[0].split(b" ")[1])
        hdrs = {}
        for line in lines[1:]:
            if b":" in line:
                k, v = line.split(b": ", 1)
                hdrs[k.decode().lower()] = v.decode()
        try:
            length = int(hdrs.get("content-length", "0"))
        except ValueError:
            length = 0
        while len(rest) < length:
            rest += sock.recv(65536)
        return status, hdrs, rest[:length]


def auth_headers(**extra: str) -> dict[str, str]:
    h = {"Authorization": f"Bearer {TOKEN}"}
    h.update(extra)
    return h


@pytest.fixture()
def server():
    """A real server on 127.0.0.1:port-0 with fake engines and default gate caps."""
    tess = FakeEngine("tesseract")
    rapid = FakeEngine("rapidocr")
    srv = OcrServer(
        token=TOKEN, engines={"tesseract": tess, "rapidocr": rapid}, host="127.0.0.1", port=0
    )
    srv.start()
    yield srv, tess, rapid
    srv.stop()


def ocr_host_port(server: OcrServer) -> tuple[str, int]:
    return server.address


# ----------------------------------------------------------------- auth


def test_401_missing_and_wrong_token(server):
    srv, _, _ = server
    host, port = srv.address
    st, _, body = http_request(host, port, "GET", "/v1/health")
    assert st == 401
    err = parse_error(body)  # validates the unified error shape
    assert err.error == "unauthorized"
    assert err.retry_after_s is None

    st, _, body = http_request(
        host, port, "GET", "/v1/health", headers={"Authorization": "Bearer wrong"}
    )
    assert st == 401
    assert parse_error(body).error == "unauthorized"

    st, _, body = http_request(
        host, port, "POST", "/v1/ocr?engine=tesseract", headers={"Authorization": "Basic abc"}
    )
    assert st == 401
    assert parse_error(body).error == "unauthorized"


def test_401_matches_fixture(server):
    srv, _, _ = server
    host, port = srv.address
    st, _, body = http_request(host, port, "GET", "/v1/health")
    assert st == 401
    assert set(body) == set(fixture("err_401"))
    parse_error(body)


def test_token_file_mode(tmp_path):
    good = tmp_path / "token_0600"
    good.write_text("secret-token\n")
    good.chmod(0o600)
    assert load_token(token_file=good) == "secret-token"

    world = tmp_path / "token_0644"
    world.write_text("secret-token\n")
    world.chmod(0o644)
    with pytest.raises(PermissionError):
        load_token(token_file=world)

    group = tmp_path / "token_0640"
    group.write_text("secret-token\n")
    group.chmod(0o640)
    with pytest.raises(PermissionError):
        load_token(token_file=group)

    empty = tmp_path / "token_empty"
    empty.write_text("   \n")
    empty.chmod(0o600)
    with pytest.raises(ValueError):
        load_token(token_file=empty)

    with pytest.raises(FileNotFoundError):
        load_token(token_file=tmp_path / "missing")

    assert load_token(env_token="from-env") == "from-env"  # env wins, no file check


# ----------------------------------------------------------------- binding


@pytest.mark.parametrize("host", ["0.0.0.0", "::", ""])
def test_refuses_to_bind_every_interface(host):
    with pytest.raises(ValueError):
        OcrServer(
            token=TOKEN,
            engines={"tesseract": FakeEngine("tesseract"), "rapidocr": FakeEngine("rapidocr")},
            host=host,
        )


# ----------------------------------------------------------------- caps


def test_413_pre_read_cap_no_body_read(server):
    srv, _, _ = server
    host, port = srv.address
    # Declare 13,000,000 bytes (> 12 MiB) and send NO body: the server must answer
    # 413 before reading anything, so this returns instantly with an empty socket.
    request = (
        b"POST /v1/ocr?engine=tesseract HTTP/1.1\r\n"
        b"Host: x\r\n"
        b"Authorization: Bearer " + TOKEN.encode() + b"\r\n"
        b"Content-Type: image/png\r\n"
        b"Content-Length: 13000000\r\n"
        b"\r\n"
    )
    st, hdrs, body = raw_http_request(host, port, request)
    assert st == 413
    err = parse_error(json.loads(body))
    assert err.error == "image_too_large"
    assert err.retry_after_s is None
    assert set(json.loads(body)) == set(fixture("err_413"))
    assert "content-length 13000000" in err.detail and str(MAX_IMAGE_BYTES) in err.detail


def test_25mp_png_bomb_rejected(server):
    srv, _, _ = server
    host, port = srv.address
    # 5001x5001 = 25,010,001 px > max_pixels; header-only PNG (a handful of bytes)
    bomb = make_png(5001, 5001)
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=bomb,
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 413
    err = parse_error(body)
    assert err.error == "image_too_large" and str(MAX_PIXELS) in err.detail

    # side cap: 6001x10 > max_side_px even though w*h < max_pixels
    side = make_png(6001, 10)
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=side,
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 413
    err = parse_error(body)
    assert err.error == "image_too_large" and str(MAX_SIDE_PX) in err.detail


def test_415_media_type_mismatches(server):
    srv, _, _ = server
    host, port = srv.address
    png = make_png(240, 160)

    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=png,
        headers=auth_headers(**{"Content-Type": "application/octet-stream"}),
    )
    assert st == 415
    assert parse_error(body).error == "unsupported_media_type"

    # magic bytes are PNG but the content type claims JPEG
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=png,
        headers=auth_headers(**{"Content-Type": "image/jpeg"}),
    )
    assert st == 415
    assert parse_error(body).error == "unsupported_media_type"


def test_400_bad_image(server):
    srv, _, _ = server
    host, port = srv.address
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=b"not an image at all",
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 400
    err = parse_error(body)
    assert err.error == "bad_image"
    assert set(body) == set(fixture("err_400"))


def test_422_unknown_engine(server):
    srv, _, _ = server
    host, port = srv.address
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=gpt",
        body=make_png(240, 160),
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 422
    err = parse_error(body)
    assert err.error == "unknown_engine"
    assert set(body) == set(fixture("err_422"))
    assert "gpt" in err.detail

    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr",
        body=make_png(240, 160),
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 422  # missing engine parameter


def test_400_bad_options(server):
    srv, tess, _ = server
    host, port = srv.address
    png = make_png(240, 160)

    for opts in ('{"psm": 14}', '{"bogus": 1}', '{"psm": "three"}', "not json"):
        st, _, body = http_request(
            host,
            port,
            "POST",
            "/v1/ocr?engine=tesseract",
            body=png,
            headers=auth_headers(**{"Content-Type": "image/png", "X-OCR-Options": opts}),
        )
        assert st == 400, opts
        err = parse_error(body)
        assert err.error == "bad_options"

    # the fixture's exact case reproduces the fixture's detail
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=png,
        headers=auth_headers(**{"Content-Type": "image/png", "X-OCR-Options": '{"psm": 14}'}),
    )
    assert body == fixture("err_400")

    # valid options pass through to the engine
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=png,
        headers=auth_headers(**{"Content-Type": "image/png", "X-OCR-Options": '{"psm": 6}'}),
    )
    assert st == 200
    assert tess.calls[-1][1].psm == 6


def test_404_and_405(server):
    srv, _, _ = server
    host, port = srv.address
    for method, path in [("GET", "/nope"), ("POST", "/v1/health"), ("GET", "/v1/ocr")]:
        st, _, body = http_request(
            host,
            port,
            method,
            path,
            body=make_png(240, 160) if method == "POST" else None,
            headers=auth_headers(**{"Content-Type": "image/png"}),
        )
        expected = 404 if path == "/nope" else 405
        assert st == expected, (method, path)
        err = parse_error(body)
        assert err.error == ("not_found" if path == "/nope" else "method_not_allowed")


# ----------------------------------------------------------------- 200 path


def test_200_ocr_response_validates_and_matches_fixture_keys(server):
    srv, tess, rapid = server
    host, port = srv.address
    png = make_png(240, 160)
    tess.lines = ("Quarterly Revenue Summary", "Revenue 2021 $12,450")
    tess.confidences = (0.93, 0.88)
    tess.boxes = ((10, 10, 100, 30), (10, 50, 90, 70))
    rapid.lines, rapid.confidences = tess.lines, tess.confidences
    rapid.boxes = ((5, 5, 200, 40), (5, 50, 180, 70))

    for engine in ("tesseract", "rapidocr"):
        st, hdrs, body = http_request(
            host,
            port,
            "POST",
            f"/v1/ocr?engine={engine}",
            body=png,
            headers=auth_headers(**{"Content-Type": "image/png"}),
        )
        assert st == 200, engine
        assert hdrs.get("cache-control") == "no-store"
        parsed = parse_ocr_response(body)  # strict validation through the shared module
        assert set(body) == set(fixture("ocr_tess_ok"))  # same keys as the recorded fixture
        assert parsed.engine == engine
        assert parsed.engine_version == (tess if engine == "tesseract" else rapid).engine_version
        assert parsed.image_sha256 == hashlib.sha256(png).hexdigest()
        assert parsed.width == 240 and parsed.height == 160
        assert parsed.ms >= 0 and parsed.queued_ms >= 0
        assert parsed.mean_confidence == pytest.approx(
            round(sum(tess.confidences) / 2, 4), abs=1e-9
        )
        assert len(parsed.lines) == len(parsed.confidences) == len(parsed.boxes)


def test_200_empty_page(server):
    srv, tess, _ = server
    host, port = srv.address
    tess.lines = ()
    tess.confidences = ()
    tess.boxes = ()
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=make_png(240, 160),
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 200
    parsed = parse_ocr_response(body)
    assert parsed.lines == () and parsed.mean_confidence == 0.0


def test_health_validates_and_matches_fixture_keys(server):
    srv, tess, rapid = server
    host, port = srv.address
    st, _, body = http_request(host, port, "GET", "/v1/health", headers=auth_headers())
    assert st == 200
    health = parse_health(body)  # enforces the pinned constants too
    assert set(body) == set(fixture("health_ok"))
    assert health.ok is True and health.version == "1.1"
    assert health.engines["tesseract"].engine_version == tess.engine_version
    assert health.engines["rapidocr"].engine_version == rapid.engine_version
    assert health.engines["tesseract"].slots * health.engines["tesseract"].core_cost == 4
    assert health.engines["rapidocr"].slots * health.engines["rapidocr"].core_cost == 4
    assert health.physical_cores >= 1
    assert health.logical_cpus >= health.physical_cores
    assert health.core_budget == 4
    assert health.max_queued == MAX_QUEUED
    assert health.max_queue_wait_s == MAX_QUEUE_WAIT_S
    assert health.uptime_s >= 0


def test_health_reports_unavailable_engine_with_slots(server):
    srv, tess, _ = server
    host, port = srv.address
    tess.available = False
    st, _, body = http_request(host, port, "GET", "/v1/health", headers=auth_headers())
    assert st == 200
    health = parse_health(body)  # available=false + engine_version "" must validate
    assert health.engines["tesseract"].available is False
    assert health.engines["tesseract"].engine_version == ""
    # 503 on use, never a crash
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=make_png(240, 160),
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 503
    err = parse_error(body)
    assert err.error == "engine_unavailable"
    assert set(body) == set(fixture("err_503"))


# ----------------------------------------------------------------- queue / backpressure


def test_429_queue_cap_immediate(server_factory=None):
    tess = FakeEngine("tesseract", sleep_s=3.0)
    rapid = FakeEngine("rapidocr")
    srv = OcrServer(
        token=TOKEN,
        engines={"tesseract": tess, "rapidocr": rapid},
        host="127.0.0.1",
        port=0,
        max_queued=2,
        max_queue_wait_s=30.0,
    )
    srv.start()
    try:
        host, port = srv.address
        png = make_png(240, 160)
        headers = auth_headers(**{"Content-Type": "image/png"})
        results: list[tuple[int, dict[str, Any]]] = []

        def call(engine: str) -> tuple[int, dict[str, Any]]:
            st, _, body = http_request(
                host, port, "POST", f"/v1/ocr?engine={engine}", body=png, headers=headers
            )
            return st, (body if isinstance(body, dict) else {})

        with ThreadPoolExecutor(max_workers=11) as pool:
            inflight = [pool.submit(call, "tesseract") for _ in range(4)]
            deadline = time.monotonic() + 10
            while tess.in_flight < 4 and time.monotonic() < deadline:
                time.sleep(0.02)
            assert tess.in_flight == 4
            # health now shows queued waiters once we have some
            extra = [pool.submit(call, "tesseract") for _ in range(3)]
            got_queue_seen = False
            for _ in range(50):
                st, _, body = http_request(host, port, "GET", "/v1/health", headers=auth_headers())
                if st == 200 and parse_health(body).queue["tesseract"] >= 1:
                    got_queue_seen = True
                    break
                time.sleep(0.05)
            for f in inflight:
                results.append(f.result(timeout=30))
            for f in extra:
                results.append(f.result(timeout=30))
        statuses = [st for st, _ in results]
        assert statuses.count(429) == 1  # 4 busy + 2 queued + 1 rejected
        assert statuses.count(200) == 6
        assert got_queue_seen, "health.queue never showed a waiter"
        for st, body in results:
            if st == 429:
                err = parse_error(body)
                assert err.error == "queue_full"
                assert set(body) == set(fixture("err_429"))
                assert err.retry_after_s is not None and 1 <= err.retry_after_s <= 15
    finally:
        srv.stop()


def test_429_waiter_timeout():
    tess = FakeEngine("tesseract", sleep_s=2.0)
    rapid = FakeEngine("rapidocr")
    srv = OcrServer(
        token=TOKEN,
        engines={"tesseract": tess, "rapidocr": rapid},
        host="127.0.0.1",
        port=0,
        max_queue_wait_s=0.5,
    )
    srv.start()
    try:
        host, port = srv.address
        png = make_png(240, 160)
        headers = auth_headers(**{"Content-Type": "image/png"})

        def call() -> tuple[int, dict[str, Any]]:
            st, hdrs, body = http_request(
                host, port, "POST", "/v1/ocr?engine=tesseract", body=png, headers=headers
            )
            return st, (hdrs, body if isinstance(body, dict) else {})

        with ThreadPoolExecutor(max_workers=5) as pool:
            inflight = [pool.submit(call) for _ in range(4)]
            deadline = time.monotonic() + 10
            while tess.in_flight < 4 and time.monotonic() < deadline:
                time.sleep(0.02)
            t0 = time.monotonic()
            st, (hdrs, body) = pool.submit(call).result(timeout=20)
            waited = time.monotonic() - t0
        assert st == 429 and 0.4 <= waited <= 2.0
        err = parse_error(body)
        assert err.error == "queue_full"
        assert err.retry_after_s is not None and 1 <= err.retry_after_s <= 15
        assert "retry-after" in hdrs
        for f in inflight:
            assert f.result(timeout=30)[0] == 200
    finally:
        srv.stop()


def test_504_engine_timeout(server_factory=None):
    tess = FakeEngine("tesseract", hang=True)
    rapid = FakeEngine("rapidocr")
    srv = OcrServer(
        token=TOKEN,
        engines={"tesseract": tess, "rapidocr": rapid},
        host="127.0.0.1",
        port=0,
        engine_timeout_s=0.3,
    )
    srv.start()
    try:
        host, port = srv.address
        st, _, body = http_request(
            host,
            port,
            "POST",
            "/v1/ocr?engine=tesseract",
            body=make_png(240, 160),
            headers=auth_headers(**{"Content-Type": "image/png"}),
        )
        assert st == 504
        err = parse_error(body)
        assert err.error == "engine_timeout"
        assert set(body) == set(fixture("err_504"))
    finally:
        srv.stop()


# ----------------------------------------------------------------- gate unit tests


def test_weighted_gate_never_over_budget():
    gate = WeightedCoreGate(budget=4, max_queued=8, max_wait_s=5.0)
    # 4 x weight-1 takes the whole budget
    for _ in range(4):
        assert gate.acquire("tesseract", 1).ok
    assert gate.free_units == 0
    assert gate.peak_used_units == 4
    # a weight-2 waiter must queue (it does not fit until 2 units are free)
    results: list[Any] = []
    waiter = threading.Thread(target=lambda: results.append(gate.acquire("rapidocr", 2)))
    waiter.start()
    time.sleep(0.1)
    assert gate.queue_depth("rapidocr") == 1
    assert gate.peak_used_units == 4  # the waiter holds nothing while queued
    gate.release("tesseract", 1)  # free=1: still not enough for weight 2
    time.sleep(0.1)
    assert gate.queue_depth("rapidocr") == 1
    gate.release("tesseract", 1)  # free=2: the waiter is granted
    waiter.join(timeout=5)
    assert not waiter.is_alive()
    assert len(results) == 1 and results[0].ok is True
    assert results[0].queued_ms >= 0
    # the waiter holds 2 units; the other two tesseract units are still held
    for _ in range(2):
        gate.release("tesseract", 1)
    assert gate.free_units == 2
    assert gate.peak_used_units == 4  # never above the budget
    gate.release("rapidocr", 2)
    assert gate.free_units == 4


def test_weighted_gate_queue_cap():
    gate = WeightedCoreGate(budget=4, max_queued=2, max_wait_s=5.0)
    for _ in range(4):
        assert gate.acquire("tesseract", 1).ok
    out: list[Any] = []
    waiters = [
        threading.Thread(target=lambda: out.append(gate.acquire("tesseract", 1))) for _ in range(2)
    ]
    for t in waiters:
        t.start()
    time.sleep(0.1)
    assert gate.queue_depth("tesseract") == 2
    full = gate.acquire("tesseract", 1)  # over the cap: rejected immediately, no blocking
    assert not full.ok and full.reason == "full"
    for _ in range(4):
        gate.release("tesseract", 1)
    for t in waiters:
        t.join(timeout=5)
    assert all(r.ok for r in out)


# ----------------------------------------------------------------- tesseract (fake binary)


FAKE_TESS = """#!/bin/sh
# fake tesseract: serves --version/--print-parameters and a fixed TSV on stdin
case "$1" in
  --version) echo "tesseract v9.8.7" >&2; exit 0 ;;
  --print-parameters) echo "Using data from '$TESS_FAKE_DATA'" >&2; exit 0 ;;
esac
cat > /dev/null
if [ -n "$TESS_SLOW" ]; then sleep 30; exit 0; fi
if [ -n "$TESS_DUMP" ]; then
  echo "OMP_THREAD_LIMIT=$OMP_THREAD_LIMIT" > "$TESS_DUMP"; echo "$@" >> "$TESS_DUMP"
fi
header='level\\tpage_num\\tblock_num\\tpar_num'
header="$header\\tline_num\\tword_num\\tleft\\ttop"
header="$header\\twidth\\theight\\tconf\\ttext"
printf "%s\\n" "$header"
printf '3\\t1\\t1\\t1\\t1\\t-1\\t10\\t20\\t160\\t20\\t-1\\t\\n'
printf '5\\t1\\t1\\t1\\t1\\t1\\t10\\t20\\t100\\t20\\t95\\tHello\\n'
printf '5\\t1\\t1\\t1\\t1\\t2\\t110\\t20\\t60\\t20\\t85\\tworld\\n'
printf '5\\t1\\t1\\t1\\t1\\t3\\t10\\t20\\t50\\t20\\t-1\\t(\\n'
printf '5\\t1\\t1\\t2\\t1\\t1\\t10\\t60\\t120\\t20\\t90\\tsecond\\n'
exit 0
"""


def make_fake_tess(tmp_path: Path) -> tuple[str, Path]:
    script = tmp_path / "tesseract"
    script.write_text(FAKE_TESS)
    script.chmod(0o755)
    data = tmp_path / "eng.traineddata"
    data.write_bytes(b"fake traineddata bytes")
    return str(script), data


def test_parse_tsv_grouping():
    out = parse_tsv_text(
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t10\t20\t100\t20\t95\tHello\n"
        "5\t1\t1\t1\t1\t2\t110\t20\t60\t20\t85\tworld\n"
        "5\t1\t1\t2\t1\t1\t10\t60\t120\t20\t90\tsecond\n"
    )
    assert out.lines == ("Hello world", "second")
    assert out.confidences == (0.90, 0.90)
    assert out.boxes == ((10, 20, 170, 40), (10, 60, 130, 80))
    assert parse_tsv_text("level\n") == EngineOutput((), (), ())


def test_tesseract_fake_binary_e2e(tmp_path, monkeypatch):
    script, data = make_fake_tess(tmp_path)

    monkeypatch.setenv("TESS_FAKE_DATA", str(data))
    eng = TesseractEngine(binary=script)
    assert eng.available
    digest = hashlib.sha256(b"fake traineddata bytes").hexdigest()[:8]
    assert eng.engine_version == f"tesseract-9.8.7/eng-fast-{digest}"

    dump = tmp_path / "env_dump"
    monkeypatch.setenv("TESS_DUMP", str(dump))
    out = eng.run(b"png-bytes", OcrOptions(), deadline_s=10.0)
    assert out.lines == ("Hello world", "second")
    assert out.confidences == (0.90, 0.90)
    assert out.boxes == ((10, 20, 170, 40), (10, 60, 130, 80))
    dump_text = dump.read_text()
    assert "OMP_THREAD_LIMIT=1" in dump_text  # the env cap is actually passed
    assert "--psm 3" in dump_text and "--dpi 200" in dump_text and "-l eng" in dump_text


def test_tesseract_fake_binary_504_kills_process(tmp_path, monkeypatch):
    script, data = make_fake_tess(tmp_path)
    monkeypatch.setenv("TESS_FAKE_DATA", str(data))
    monkeypatch.setenv("TESS_SLOW", "1")
    eng = TesseractEngine(binary=script)
    t0 = time.monotonic()
    with pytest.raises(EngineTimeout):
        eng.run(b"png-bytes", OcrOptions(), deadline_s=0.5)
    assert time.monotonic() - t0 < 10  # the sleep-30 process was killed, not awaited


def test_missing_tesseract_is_unavailable(tmp_path):
    eng = TesseractEngine(binary=str(tmp_path / "definitely-missing"))
    assert not eng.available
    assert eng.engine_version == ""
    with pytest.raises(EngineUnavailable):
        eng.run(b"x", OcrOptions(), 1.0)


# ----------------------------------------------------------------- rapidocr pool (fake workers)


def fake_fast_worker(req_q, res_q, ready, *args) -> None:
    ready.set()
    while True:
        item = req_q.get()
        if item is None:
            break
        seq, png, lsl, ltype = item
        res_q.put((seq, True, (["hello world"], [0.99], [[1, 2, 30, 40]])))


def fake_stale_then_fast_worker(req_q, res_q, ready, *args) -> None:
    ready.set()
    while True:
        item = req_q.get()
        if item is None:
            break
        seq, png, lsl, ltype = item
        res_q.put((987654321, True, (["stale result"], [0.5], [])))  # stale seq: must be dropped
        res_q.put((seq, True, (["real result"], [0.87], [[5, 5, 9, 9]])))


def fake_hang_worker(req_q, res_q, ready, *args) -> None:
    ready.set()
    req_q.get()
    while True:
        time.sleep(3600)


def test_rapid_pool_roundtrip_and_stale_drop():
    for worker_main in (fake_fast_worker, fake_stale_then_fast_worker):
        eng = RapidOcrEngine(n_workers=1, worker_main=worker_main, force=True)
        assert eng.available
        eng.start()
        try:
            out = eng.run(b"png", OcrOptions(), deadline_s=10.0)
        finally:
            eng.stop()
        assert out.lines == (
            ("hello world",) if worker_main is fake_fast_worker else ("real result",)
        )


def fake_echo_worker(req_q, res_q, ready, *args) -> None:
    ready.set()
    while True:
        item = req_q.get()
        if item is None:
            break
        seq, png, lsl, ltype = item
        time.sleep(0.2)  # force overlap so concurrent jobs actually run together
        res_q.put((seq, True, ([f"echo-{png.decode()}"], [0.9], [[1, 2, 3, 4]])))


def test_rapid_pool_concurrent_runs_get_their_own_results():
    """Regression: concurrent requests must never consume each other's results."""
    gate = WeightedCoreGate()
    eng = RapidOcrEngine(n_workers=2, worker_main=fake_echo_worker, force=True)
    eng.start()
    try:
        results: dict[int, str] = {}
        errors: list[str] = []

        def caller(job: int) -> None:
            ar = gate.acquire("rapidocr", 2)
            if not ar.ok:
                errors.append(f"{job}: gate denied ({ar.reason})")
                return
            try:
                out = eng.run(str(job).encode(), OcrOptions(), deadline_s=30.0)
                results[job] = out.lines[0]
            except Exception as exc:  # noqa: BLE001 - surfaced by the assert below
                errors.append(f"{job}: {exc!r}")
            finally:
                gate.release("rapidocr", 2)

        threads = [threading.Thread(target=caller, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert results == {i: f"echo-{i}" for i in range(8)}
        assert gate.peak_used_units <= gate.budget
    finally:
        eng.stop()


def test_rapid_pool_504_kills_and_respawns():
    eng = RapidOcrEngine(n_workers=1, worker_main=fake_hang_worker, force=True)
    eng.start()
    try:
        old_pid = eng._workers[0].proc.pid
        old_proc = eng._workers[0].proc
        t0 = time.monotonic()
        with pytest.raises(EngineTimeout):
            eng.run(b"png", OcrOptions(), deadline_s=1.0)
        assert time.monotonic() - t0 < 10
        assert not old_proc.is_alive()  # the hung worker process was killed
        assert len(eng._workers) == 1
        new_proc = eng._workers[0].proc
        assert new_proc.pid != old_pid and new_proc.is_alive()  # and respawned
    finally:
        eng.stop()


def test_rapid_pool_unavailable_when_missing(monkeypatch):
    # simulate a venv without rapidocr: detection fails -> unavailable, 503 on use
    import lan_ocr.engines as engines_mod

    monkeypatch.setattr(engines_mod, "_rapidocr_detect", lambda: None)
    eng = RapidOcrEngine()
    assert not eng.available
    assert eng.engine_version == ""
    with pytest.raises(EngineUnavailable):
        eng.run(b"x", OcrOptions(), 1.0)


def test_rapid_engine_version_shape():
    eng = RapidOcrEngine()
    if not eng.available:
        pytest.skip("rapidocr not installed in this venv")
    from voice_agent.rag.ocr_protocol import ENGINE_VERSION_RE

    assert ENGINE_VERSION_RE.fullmatch(eng.engine_version)
    assert eng.engine_version.startswith("rapidocr-")


# ----------------------------------------------------------------- hygiene


def test_zero_temp_files(server, monkeypatch):
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a temp file was created")

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _boom)
    monkeypatch.setattr(tempfile, "TemporaryFile", _boom)
    monkeypatch.setattr(tempfile, "mkstemp", _boom)
    monkeypatch.setattr(tempfile, "mkdtemp", _boom)
    srv, _, _ = server
    host, port = srv.address
    st, _, body = http_request(
        host,
        port,
        "POST",
        "/v1/ocr?engine=tesseract",
        body=make_png(240, 160),
        headers=auth_headers(**{"Content-Type": "image/png"}),
    )
    assert st == 200
    parse_ocr_response(body)


def test_logs_never_contain_token_or_query(server, caplog):
    import logging

    srv, _, _ = server
    host, port = srv.address
    with caplog.at_level(logging.INFO, logger="lan_ocr.server"):
        http_request(
            host,
            port,
            "POST",
            "/v1/ocr?engine=rapidocr",
            body=make_png(240, 160),
            headers=auth_headers(**{"Content-Type": "image/png"}),
        )
        http_request(host, port, "GET", "/v1/health")  # 401: no token
    text = "\n".join(caplog.messages)
    assert TOKEN not in text
    assert "Authorization" not in text
    assert "engine=rapidocr" not in text  # no raw query params
    assert "bearer" not in text.lower()


def test_options_reject_contract_cases():
    # the shared validator is the source of truth; spot-check the contract's cases
    with pytest.raises(ProtocolError):
        from voice_agent.rag.ocr_protocol import parse_options

        parse_options('{"lang": "eng; rm -rf"}')
    with pytest.raises(ProtocolError):
        parse_options('{"dpi_hint": 601}')
    with pytest.raises(ProtocolError):
        parse_options('{"limit_type": "medium"}')
