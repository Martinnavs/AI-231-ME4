"""Offline tests for the lightweight LAN Upload UI server (ticket 441)."""

from __future__ import annotations

import http.client
import io
import json
import os
import sqlite3
import threading
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag import vision_ocr
from voice_agent.ui.upload_server import IngestFn, create_server, default_ingest_fn


def _encode_multipart(
    fields: dict[str, str],
    files: list[tuple[str, bytes]],
    boundary: str = "----TestBoundary441",
) -> tuple[str, bytes]:
    parts: list[bytes] = []
    b_bytes = boundary.encode("ascii")
    for name, value in fields.items():
        parts.append(
            b"--"
            + b_bytes
            + b'\r\nContent-Disposition: form-data; name="'
            + name.encode("utf-8")
            + b'"\r\n\r\n'
            + value.encode("utf-8")
            + b"\r\n"
        )
    for filename, data in files:
        parts.append(
            b"--"
            + b_bytes
            + b'\r\nContent-Disposition: form-data; name="files"; filename="'
            + filename.encode("utf-8")
            + b'"\r\nContent-Type: application/octet-stream\r\n\r\n'
            + data
            + b"\r\n"
        )
    parts.append(b"--" + b_bytes + b"--\r\n")
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


@contextmanager
def _running_server(
    tmp_path: Path,
    *,
    max_mb: int = 10,
    ingest_fn: IngestFn | None = None,
    outbox_url: str = "http://127.0.0.1:8765/",
    key_present: bool = False,
) -> Iterator[tuple[ThreadingHTTPServer, int, Path]]:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    server = create_server(
        "127.0.0.1",
        0,
        workspace=ws,
        max_mb=max_mb,
        ingest_fn=ingest_fn,
        outbox_url=outbox_url,
        key_present_fn=lambda: key_present,
    )
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, port, ws
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        data = resp.read()
        return resp.status, resp_headers, data
    finally:
        conn.close()


def _poll_done(port: int, job_id: str, timeout_s: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status, _hdrs, data = _request(port, "GET", f"/api/status/{job_id}")
        assert status == 200
        payload = json.loads(data.decode("utf-8"))
        if payload["status"] in ("done", "error"):
            return dict(payload)
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish within {timeout_s}s")


def _write_minimal_db(
    db_path: Path,
    *,
    meta: dict[str, str],
    files: list[tuple[str, str, str, int]],
    chunks: list[tuple[str, str, str, str]],
    images: list[tuple[str, str, str, str]],
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            "CREATE TABLE files ("
            "rel_key TEXT PRIMARY KEY, status TEXT, kind TEXT, n_chunks INTEGER)"
        )
        conn.execute(
            "CREATE TABLE chunk_data ("
            "chunk_id TEXT PRIMARY KEY, rel_key TEXT, text TEXT, converter TEXT)"
        )
        conn.execute(
            "CREATE TABLE images ("
            "id INTEGER PRIMARY KEY, rel_key TEXT, status TEXT, note TEXT, error TEXT)"
        )
        for k, v in meta.items():
            conn.execute("INSERT INTO meta VALUES (?, ?)", (k, v))
        for rk, st, kind, n_ch in files:
            conn.execute("INSERT INTO files VALUES (?, ?, ?, ?)", (rk, st, kind, n_ch))
        for cid, rk, txt, conv in chunks:
            conn.execute("INSERT INTO chunk_data VALUES (?, ?, ?, ?)", (cid, rk, txt, conv))
        for rk, st, note, err in images:
            conn.execute(
                "INSERT INTO images (rel_key, status, note, error) VALUES (?, ?, ?, ?)",
                (rk, st, note, err),
            )
        conn.commit()
    finally:
        conn.close()


def test_index_html_served_and_self_contained(tmp_path: Path) -> None:
    with _running_server(tmp_path) as (_srv, port, _ws):
        status, hdrs, body = _request(port, "GET", "/")
        assert status == 200
        assert "text/html" in hdrs["content-type"]
        html = body.decode("utf-8")
        assert "http://" not in html
        assert "https://" not in html
        assert "@media (prefers-color-scheme: dark)" in html
        assert 'name="ocr_mode"' in html
        assert 'value="auto"' in html
        assert 'value="local"' in html
        assert 'value="vision"' in html
        assert 'name="vision_max_usd"' in html
        assert "OpenRouter key" in html
        assert "innerHTML" not in html

        status2, _hdrs2, body2 = _request(port, "GET", "/index.html")
        assert status2 == 200
        assert body2 == body


def test_api_config_fields_and_no_key_material(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_file = tmp_path / "api-key.txt"
    secret_val = "sk-or-v1-super-secret-do-not-leak"
    secret_file.write_text(secret_val, encoding="utf-8")
    monkeypatch.setattr(vision_ocr, "KEY_FILE", secret_file)

    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "alpha").mkdir()
    (ws / "alpha" / "corpus.db").write_bytes(b"sqlite-placeholder")

    server = create_server(
        "127.0.0.1",
        0,
        workspace=ws,
        max_mb=42,
        outbox_url="http://127.0.0.1:8765/",
    )
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, hdrs, data = _request(port, "GET", "/api/config")
        assert status == 200
        assert "application/json" in hdrs["content-type"]
        raw_text = data.decode("utf-8")
        assert secret_val not in raw_text
        cfg = json.loads(raw_text)
        assert cfg["max_mb"] == 42
        assert cfg["openrouter_key_present"] is True
        assert cfg["outbox_url"] == "http://127.0.0.1:8765/"
        assert cfg["workspace"] == str(ws.resolve())
        assert cfg["corpora"] == ["alpha"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_upload_loose_files_round_trip_and_db_provenance(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def fake_ingest(src_path: Path, db_path: Path, *, ocr_mode: str, vision_max_usd: float) -> None:
        calls.append(
            {
                "src_path": src_path,
                "db_path": db_path,
                "ocr_mode": ocr_mode,
                "vision_max_usd": vision_max_usd,
            }
        )
        _write_minimal_db(
            db_path,
            meta={"ocr_backend": "local"},
            files=[
                ("notes.txt", "ok", "text", 2),
                ("scan.pdf", "ok", "pdf", 1),
            ],
            chunks=[
                ("c1", "notes.txt", "hello", "text"),
                ("c2", "notes.txt", "world", "text"),
                ("c3", "scan.pdf", "ocr text", "ocr"),
            ],
            images=[
                ("scan.pdf", "read", "rapidocr", ""),
                ("scan.pdf", "skipped", "", "too small"),
            ],
        )

    with _running_server(tmp_path, ingest_fn=fake_ingest) as (_srv, port, ws):
        ctype, body = _encode_multipart(
            {"corpus": "alpha", "ocr_mode": "vision", "vision_max_usd": "0.25"},
            [("notes.txt", b"hello world"), ("scan.pdf", b"%PDF-1.4 fake")],
        )
        status, _hdrs, resp = _request(
            port,
            "POST",
            "/api/upload",
            body=body,
            headers={"Content-Type": ctype, "Content-Length": str(len(body))},
        )
        assert status == 202
        ack = json.loads(resp.decode("utf-8"))
        assert ack["corpus"] == "alpha"
        assert ack["requested_ocr"] == "vision"
        job_id = ack["job_id"]

        done = _poll_done(port, job_id)
        assert done["status"] == "done"
        assert done["requested_ocr"] == "vision"
        assert done["actual_ocr_backend"] == "local"
        assert done["files_total"] == 2
        assert done["files_done"] == 2
        assert done["files_failed"] == 0
        assert done["chunks"] == 3
        assert done["ocr"]["read"] == 1
        assert done["ocr"]["skipped"] == 1
        assert done["ocr"]["pending"] == 0
        assert done["ocr"]["unread"] == 0
        assert len(done["documents"]) == 2
        assert done["documents"][0]["name"] == "notes.txt"
        assert done["documents"][1]["name"] == "scan.pdf"
        assert done["documents"][1]["ocr_pages"] == 1
        assert done["download_url"] == "/api/download/alpha"

        assert len(calls) == 1
        assert calls[0]["src_path"] == (ws / "alpha" / "raw").resolve()
        assert calls[0]["ocr_mode"] == "vision"
        assert calls[0]["vision_max_usd"] == pytest.approx(0.25)

        dl_status, dl_hdrs, dl_bytes = _request(port, "GET", "/api/download/alpha")
        assert dl_status == 200
        assert dl_hdrs["content-type"] == "application/vnd.sqlite3"
        assert "alpha-corpus.db" in dl_hdrs["content-disposition"]
        assert dl_bytes == (ws / "alpha" / "corpus.db").read_bytes()


def test_upload_valid_zip_and_skipped_and_none_provenance(tmp_path: Path) -> None:
    mode_case = {"case": "skipped"}

    def fake_ingest(src_path: Path, db_path: Path, *, ocr_mode: str, vision_max_usd: float) -> None:
        assert src_path.suffix == ".zip"
        assert src_path.is_file()
        if mode_case["case"] == "skipped":
            _write_minimal_db(
                db_path,
                meta={},
                files=[("doc.pdf", "ok", "pdf", 1)],
                chunks=[("c1", "doc.pdf", "text", "pdf")],
                images=[("doc.pdf", "skipped", "", "no ocr engine")],
            )
        else:
            _write_minimal_db(
                db_path,
                meta={},
                files=[("plain.txt", "ok", "text", 1)],
                chunks=[("c1", "plain.txt", "plain", "text")],
                images=[],
            )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("docs/hello.txt", b"hello from zip")
    zip_bytes = buf.getvalue()

    with _running_server(tmp_path, ingest_fn=fake_ingest) as (_srv, port, _ws):
        ctype, body = _encode_multipart(
            {"corpus": "zipcorp", "ocr_mode": "vision"},
            [("bundle.zip", zip_bytes)],
        )
        status, _hdrs, resp = _request(
            port,
            "POST",
            "/api/upload",
            body=body,
            headers={"Content-Type": ctype, "Content-Length": str(len(body))},
        )
        assert status == 202
        done = _poll_done(port, json.loads(resp.decode("utf-8"))["job_id"])
        assert done["status"] == "done"
        assert done["requested_ocr"] == "vision"
        assert done["actual_ocr_backend"] == "skipped"

        mode_case["case"] = "none"
        ctype2, body2 = _encode_multipart(
            {"corpus": "zipnone", "ocr_mode": "vision"},
            [("bundle.zip", zip_bytes)],
        )
        status2, _hdrs2, resp2 = _request(
            port,
            "POST",
            "/api/upload",
            body=body2,
            headers={"Content-Type": ctype2, "Content-Length": str(len(body2))},
        )
        assert status2 == 202
        done2 = _poll_done(port, json.loads(resp2.decode("utf-8"))["job_id"])
        assert done2["status"] == "done"
        assert done2["requested_ocr"] == "vision"
        assert done2["actual_ocr_backend"] == "none"


def test_safety_path_traversal_rejected(tmp_path: Path) -> None:
    called = False

    def fake_ingest(src_path: Path, db_path: Path, *, ocr_mode: str, vision_max_usd: float) -> None:
        nonlocal called
        called = True

    with _running_server(tmp_path, ingest_fn=fake_ingest) as (_srv, port, ws):
        for target in ("/../etc/passwd", "/%2e%2e/secret", "/api/download/.."):
            status, _hdrs, _body = _request(port, "GET", target)
            assert status in (400, 404)

        ctype1, body1 = _encode_multipart(
            {"corpus": "../evil"},
            [("good.txt", b"safe")],
        )
        st1, _h1, _b1 = _request(
            port,
            "POST",
            "/api/upload",
            body=body1,
            headers={"Content-Type": ctype1, "Content-Length": str(len(body1))},
        )
        assert st1 == 400

        ctype2, body2 = _encode_multipart(
            {"corpus": "safe"},
            [("../../evil.txt", b"escape")],
        )
        st2, _h2, _b2 = _request(
            port,
            "POST",
            "/api/upload",
            body=body2,
            headers={"Content-Type": ctype2, "Content-Length": str(len(body2))},
        )
        assert st2 == 400

        assert not called
        assert [p.name for p in tmp_path.iterdir()] == [ws.name]
        assert not (tmp_path / "evil.txt").exists()


def test_safety_zip_slip_rejected_before_ingest(tmp_path: Path) -> None:
    called = False

    def fake_ingest(src_path: Path, db_path: Path, *, ocr_mode: str, vision_max_usd: float) -> None:
        nonlocal called
        called = True

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../escape.txt", b"pwned")

    with _running_server(tmp_path, ingest_fn=fake_ingest) as (_srv, port, ws):
        ctype, body = _encode_multipart(
            {"corpus": "zslip"},
            [("evil.zip", buf.getvalue())],
        )
        status, _hdrs, resp = _request(
            port,
            "POST",
            "/api/upload",
            body=body,
            headers={"Content-Type": ctype, "Content-Length": str(len(body))},
        )
        assert status == 400
        assert "error" in json.loads(resp.decode("utf-8"))
        assert not called
        assert not (tmp_path / "escape.txt").exists()
        assert not (ws / "zslip" / "raw" / "evil.zip").exists()


def test_safety_oversized_upload_413(tmp_path: Path) -> None:
    called = False

    def fake_ingest(src_path: Path, db_path: Path, *, ocr_mode: str, vision_max_usd: float) -> None:
        nonlocal called
        called = True

    with _running_server(tmp_path, max_mb=1, ingest_fn=fake_ingest) as (_srv, port, _ws):
        oversize = 1024 * 1024 + 4096
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.putrequest("POST", "/api/upload")
            conn.putheader("Content-Type", "multipart/form-data; boundary=----BigBound")
            conn.putheader("Content-Length", str(oversize))
            conn.endheaders()
            resp = conn.getresponse()
            assert resp.status == 413
            payload = json.loads(resp.read().decode("utf-8"))
            assert "error" in payload
        finally:
            conn.close()
        assert not called


def test_safety_wrong_http_methods_405_with_allow(tmp_path: Path) -> None:
    with _running_server(tmp_path) as (_srv, port, _ws):
        cases = [
            ("DELETE", "/", "GET"),
            ("PUT", "/api/upload", "POST"),
            ("POST", "/api/config", "GET"),
            ("GET", "/api/upload", "POST"),
        ]
        for method, path, expected_allow in cases:
            status, hdrs, _body = _request(port, method, path)
            assert status == 405
            assert expected_allow in hdrs.get("allow", "")

        st_404, _h404, _b404 = _request(port, "GET", "/nonexistent")
        assert st_404 == 404
        st_job404, _hj, _bj = _request(port, "GET", "/api/status/missing-job")
        assert st_job404 == 404


def test_default_ingest_fn_sets_and_restores_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import voice_agent.rag.ingest as ingest_mod

    seen: dict[str, Any] = {}

    def fake_rag_ingest(src: Path, out: Path, *, ocr_run: bool = False) -> str:
        seen["src"] = src
        seen["out"] = out
        seen["ocr_run"] = ocr_run
        seen["OCR_BACKEND"] = os.environ.get("OCR_BACKEND")
        seen["VISION_OCR_MAX_USD"] = os.environ.get("VISION_OCR_MAX_USD")
        return "ok"

    monkeypatch.setattr(ingest_mod, "ingest", fake_rag_ingest)
    monkeypatch.setenv("OCR_BACKEND", "local")
    monkeypatch.setenv("VISION_OCR_MAX_USD", "0.05")

    res = default_ingest_fn(
        tmp_path / "raw",
        tmp_path / "corpus.db",
        ocr_mode="vision",
        vision_max_usd=0.25,
    )
    assert res == "ok"
    assert seen["ocr_run"] is True
    assert seen["OCR_BACKEND"] == "vision"
    assert seen["VISION_OCR_MAX_USD"] == "0.2500"
    assert os.environ.get("OCR_BACKEND") == "local"
    assert os.environ.get("VISION_OCR_MAX_USD") == "0.05"


def test_status_local_plus_vision_provenance_and_fallback_count(tmp_path: Path) -> None:
    def fake_ingest(src_path: Path, db_path: Path, *, ocr_mode: str, vision_max_usd: float) -> None:
        _write_minimal_db(
            db_path,
            meta={"ocr_backend": "local+vision", "vision_fallback": "1"},
            files=[("mixed.pdf", "ok", "pdf", 2)],
            chunks=[
                ("c1", "mixed.pdf", "page 1", "ocr"),
                ("c2", "mixed.pdf", "page 2", "ocr"),
            ],
            images=[
                ("mixed.pdf", "read", "rapidocr", ""),
                ("mixed.pdf", "read", "vision fallback", ""),
            ],
        )

    with _running_server(tmp_path, ingest_fn=fake_ingest) as (_srv, port, _ws):
        ctype, body = _encode_multipart(
            {"corpus": "mixed", "ocr_mode": "auto"},
            [("mixed.pdf", b"%PDF-1.4 fake")],
        )
        status, _hdrs, resp = _request(
            port,
            "POST",
            "/api/upload",
            body=body,
            headers={"Content-Type": ctype, "Content-Length": str(len(body))},
        )
        assert status == 202
        done = _poll_done(port, json.loads(resp.decode("utf-8"))["job_id"])
        assert done["status"] == "done"
        assert done["requested_ocr"] == "auto"
        assert done["actual_ocr_backend"] == "local+vision"
        assert done["ocr"]["read"] == 2
        assert done["ocr"]["vision_fallback"] >= 1
