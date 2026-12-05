"""Ticket 432: the vision OCR backend falls back to the local engine.

OFFLINE tests only: the vision model call is never made — either
``vision_ocr.describe_image`` is replaced by a scripted fake (or raises), or
``ocr._run_ocr_vision`` is replaced — and the local engine is a fake
(``ocr.run_rapidocr_lines`` / ``ocr._build_rapidocr_engine`` monkeypatched).
No network, no real OCR, no real vision, no ``~/.secrets`` read.

Covers:
- AC1: VisionCapError -> local text, provenance fallback_from="vision",
  reason "cap"; VisionCallError -> "call"; a missing key -> "nokey".
- AC2: a genuine NO_TEXT reply yields no text and calls NO local engine.
- AC3: a successful vision reply uses no local engine and keeps today's
  provenance (no fallback keys).
- AC4: OCR_BACKEND unset/local never reaches the vision backend.
- AC5: the ingest OCR phase runs locally (not "skipped") when the vision key
  is missing but a local engine exists; with neither available it still marks
  pages skipped; the fallback log line appears only when a fallback happened.
- AC6: 8 concurrent failing pages give the right per-run counters.
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from voice_agent.rag import ocr as ocr_mod
from voice_agent.rag import vision_ocr
from voice_agent.rag.images import ImageRef

CANARY_KEY = "«redacted:sk-…»"


# ---- fakes -------------------------------------------------------------------


class LocalFake:
    """A fake local engine: every page reads ``text``; counts the calls."""

    def __init__(self, text: str = "LOCAL TEXT 123") -> None:
        self.text = text
        self.calls = 0
        self._lock = threading.Lock()

    def run(self, image_bytes: bytes) -> tuple[str, list[float]]:
        with self._lock:
            self.calls += 1
        return self.text, [0.95, 0.9]

    def run_per_image(self, image_bytes: bytes) -> tuple[str, list[float]]:
        with self._lock:
            self.calls += 1
        return f"LOCAL {image_bytes.decode('utf-8', 'replace')}", [0.9]


def _striped_jpeg(w: int = 400, h: int = 300) -> bytes:
    """A non-solid JPEG that passes ``should_skip``'s pre-checks."""
    from PIL import Image, ImageDraw  # type: ignore[import-untyped]

    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)
    step = max(16, w // 12)
    for x in range(-h, w, step):
        draw.line([(x, 0), (x + h, h)], fill="black", width=max(8, step // 2))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _noise_png(w: int, h: int) -> bytes:
    """A deterministic image that reliably passes ``should_skip`` (from O-2)."""
    import random

    from PIL import Image  # type: ignore[import-untyped]

    cell = 64
    rng = random.Random(w * 1000 + h)
    ncols, nrows = (w + cell - 1) // cell, (h + cell - 1) // cell
    grid = [
        [(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(ncols)]
        for _ in range(nrows)
    ]
    flat = []
    for y in range(h):
        gy = y // cell
        for x in range(w):
            base = grid[gy][x // cell]
            flat.append(tuple(min(255, max(0, c + rng.randrange(-40, 41))) for c in base))
    img = Image.new("RGB", (w, h))
    img.putdata(flat)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _ref(raw: bytes, rel_key: str = "doc.pdf", locator: str = "page 3") -> ImageRef:
    return ImageRef(
        rel_key=rel_key,
        locator=locator,
        kind="image_file",
        w=400,
        h=300,
        nbytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def _patch_describe(
    monkeypatch: pytest.MonkeyPatch,
    *,
    exc: Exception | None = None,
    text: str | None = None,
) -> None:
    """Replace the vision model call: raise ``exc`` or return ``text``."""

    def _fake(image_bytes: bytes) -> vision_ocr.VisionResult:
        if exc is not None:
            raise exc
        return vision_ocr.VisionResult(
            text=text or "", tokens_in=0, tokens_out=0, cost_usd=0.0, cached=False
        )

    monkeypatch.setattr(vision_ocr, "describe_image", _fake)


@pytest.fixture()
def vision_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[SimpleNamespace, None, None]:
    """Offline vision mode: canary key file, a cap, tmp ledger + cache."""
    key_file = tmp_path / "secrets" / "openrouter" / "api-key.txt"
    key_file.parent.mkdir(parents=True)
    key_file.write_text(CANARY_KEY + "\n", encoding="utf-8")
    monkeypatch.setattr(vision_ocr, "KEY_FILE", key_file)
    monkeypatch.setenv("OCR_BACKEND", "vision")
    monkeypatch.setenv(vision_ocr.CAP_ENV, "1.00")
    monkeypatch.setenv(vision_ocr.LEDGER_ENV, str(tmp_path / "vision_ocr_ledger.csv"))
    monkeypatch.setenv(vision_ocr.CACHE_ENV, str(tmp_path / "vision_ocr_cache.sqlite"))
    monkeypatch.setattr(vision_ocr, "_sleep", lambda _s: None)
    vision_ocr.reset_stores()
    ocr_mod.reset_vision_fallback_counts()
    yield SimpleNamespace(
        tmp_path=tmp_path,
        key_file=key_file,
        ledger=Path(os.environ[vision_ocr.LEDGER_ENV]),
        cache=Path(os.environ[vision_ocr.CACHE_ENV]),
    )
    vision_ocr.reset_stores()
    ocr_mod.reset_vision_fallback_counts()


@pytest.fixture()
def local_fake(monkeypatch: pytest.MonkeyPatch) -> LocalFake:
    """A working fake local engine (RapidOCR line path)."""
    fake = LocalFake()
    monkeypatch.setattr(ocr_mod, "_build_rapidocr_engine", lambda: True)
    monkeypatch.setattr(ocr_mod, "run_rapidocr_lines", fake.run)
    return fake


# ---- AC1: failures fall back to the local engine ------------------------------


def test_cap_falls_back_to_local(
    vision_env: SimpleNamespace, local_fake: LocalFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _striped_jpeg()
    _patch_describe(monkeypatch, exc=vision_ocr.VisionCapError("cap reached"))
    ref = _ref(raw)
    session = ocr_mod.OcrSession()

    text, _conf, note = ocr_mod.ocr_image(ref, raw, session)

    assert text == "LOCAL TEXT 123", "the cap failure must be served by the local engine"
    assert note == "read"
    assert local_fake.calls == 1
    meta = session.ocr_meta[ref.sha256]
    assert meta["backend"] == "local"
    assert meta["engine"] == "rapidocr"
    assert meta["fallback_from"] == "vision"
    assert meta["fallback_reason"] == "cap"
    assert ocr_mod.vision_fallback_counts()["cap"] == 1


def test_call_error_falls_back_to_local(
    vision_env: SimpleNamespace, local_fake: LocalFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _striped_jpeg()
    _patch_describe(monkeypatch, exc=vision_ocr.VisionCallError("boom after retry"))
    ref = _ref(raw)
    session = ocr_mod.OcrSession()

    text, _conf, note = ocr_mod.ocr_image(ref, raw, session)

    assert text == "LOCAL TEXT 123" and note == "read"
    meta = session.ocr_meta[ref.sha256]
    assert meta["backend"] == "local" and meta["fallback_from"] == "vision"
    assert meta["fallback_reason"] == "call"
    assert ocr_mod.vision_fallback_counts()["call"] == 1


def test_missing_key_falls_back_to_local(
    vision_env: SimpleNamespace, local_fake: LocalFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No key file: the REAL describe_image refuses before any network call.
    vision_env.key_file.unlink()
    raw = _striped_jpeg()
    ref = _ref(raw)
    session = ocr_mod.OcrSession()

    text, _conf, note = ocr_mod.ocr_image(ref, raw, session)

    assert text == "LOCAL TEXT 123" and note == "read"
    meta = session.ocr_meta[ref.sha256]
    assert meta["fallback_from"] == "vision" and meta["fallback_reason"] == "nokey"
    assert ocr_mod.vision_fallback_counts()["nokey"] == 1


def test_empty_non_no_text_falls_back(
    vision_env: SimpleNamespace, local_fake: LocalFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A successful call that returns nothing usable (empty, not NO_TEXT).
    _patch_describe(monkeypatch, text="")
    raw = _striped_jpeg()
    ref = _ref(raw)
    session = ocr_mod.OcrSession()

    text, _conf, note = ocr_mod.ocr_image(ref, raw, session)

    assert text == "LOCAL TEXT 123" and note == "read"
    assert ocr_mod.vision_fallback_count() == 1


# ---- AC2 / AC3: a genuine NO_TEXT and a normal reply do NOT fall back ----------


def test_no_text_reply_does_not_fall_back(
    vision_env: SimpleNamespace, local_fake: LocalFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_describe(monkeypatch, text="NO_TEXT")
    raw = _striped_jpeg()
    ref = _ref(raw)
    session = ocr_mod.OcrSession()

    text, _conf, note = ocr_mod.ocr_image(ref, raw, session)

    assert text == ""  # a genuine "no text here" answer
    assert note == "ocr returned empty"
    assert local_fake.calls == 0, "a real NO_TEXT must not double-read the page"
    assert ocr_mod.vision_fallback_count() == 0
    assert session.ocr_meta[ref.sha256]["backend"] == "vision"


def test_successful_vision_reply_keeps_provenance(
    vision_env: SimpleNamespace, local_fake: LocalFake, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_describe(monkeypatch, text="VISION ONLY TEXT")
    raw = _striped_jpeg()
    ref = _ref(raw)
    session = ocr_mod.OcrSession()

    text, conf, note = ocr_mod.ocr_image(ref, raw, session)

    assert text == "VISION ONLY TEXT" and note == "read"
    assert local_fake.calls == 0
    assert ocr_mod.vision_fallback_count() == 0
    meta = session.ocr_meta[ref.sha256]
    assert meta["backend"] == "vision"
    assert meta["engine"] == vision_ocr.DEFAULT_MODEL
    assert meta["engine_version"] == f"vision:{vision_ocr.DEFAULT_MODEL}"
    assert "fallback_from" not in meta and "fallback_reason" not in meta


# ---- AC4: the default / local backend never touches vision --------------------


@pytest.mark.parametrize("value", [None, "local"])
def test_local_backend_never_calls_vision(
    local_fake: LocalFake, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("OCR_BACKEND", raising=False)
    else:
        monkeypatch.setenv("OCR_BACKEND", value)
    assert ocr_mod._ocr_backend() == "local"

    def _boom(_image_bytes: bytes) -> Any:
        raise AssertionError("the vision backend must not run on a local backend")

    monkeypatch.setattr(vision_ocr, "describe_image", _boom)
    raw = _striped_jpeg()
    text, _conf, note = ocr_mod.ocr_image(_ref(raw), raw, ocr_mod.OcrSession())

    assert text == "LOCAL TEXT 123" and note == "read"
    assert local_fake.calls == 1


# ---- AC5: the ingest OCR phase ------------------------------------------------


def _ocr_phase_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, local_present: bool
) -> tuple[Path, Path]:
    """vision backend with NO key; optionally a (faked) local engine present."""
    monkeypatch.setenv("OCR_BACKEND", "vision")
    monkeypatch.setattr(vision_ocr, "KEY_FILE", tmp_path / "no-such-key.txt")
    monkeypatch.setenv(vision_ocr.CAP_ENV, "1.00")
    monkeypatch.setenv(vision_ocr.LEDGER_ENV, str(tmp_path / "ledger.csv"))
    monkeypatch.setenv(vision_ocr.CACHE_ENV, str(tmp_path / "cache.sqlite"))
    vision_ocr.reset_stores()
    ocr_mod.reset_vision_fallback_counts()
    src = tmp_path / "src"
    src.mkdir()
    (src / "photo.png").write_bytes(_noise_png(320, 240))
    if local_present:
        fake = LocalFake(text="FALLBACK PAGE TEXT")
        monkeypatch.setattr(ocr_mod, "_build_rapidocr_engine", lambda: True)
        monkeypatch.setattr(ocr_mod, "run_rapidocr_lines", fake.run)
    else:
        monkeypatch.setattr(ocr_mod, "_local_engine_available", lambda: False)
    return src, tmp_path / "index.db"


def test_ingest_phase_missing_key_uses_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import sqlite3

    from voice_agent.rag.ingest import ingest

    src, db = _ocr_phase_env(tmp_path, monkeypatch, local_present=True)
    ingest(src, db, workers=0, ocr_run=True, ocr_deadline_min=1)

    conn = sqlite3.connect(str(db))
    rows = conn.execute("SELECT status FROM images").fetchall()
    conn.close()
    assert rows and all(r[0] == "read" for r in rows), "pages must be OCR'd locally, not skipped"

    out = capsys.readouterr().out
    assert "vision fallback to local on 1 page(s)" in out
    assert "cap=0, call=0, nokey=1" in out
    assert ocr_mod.vision_fallback_counts()["nokey"] == 1


def test_ingest_phase_neither_engine_marks_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import sqlite3

    from voice_agent.rag.ingest import ingest

    src, db = _ocr_phase_env(tmp_path, monkeypatch, local_present=False)
    ingest(src, db, workers=0, ocr_run=True, ocr_deadline_min=1)

    conn = sqlite3.connect(str(db))
    rows = conn.execute("SELECT status, error FROM images").fetchall()
    conn.close()
    assert rows and all(r == ("skipped", "no ocr engine") for r in rows)

    out = capsys.readouterr().out
    assert "no engine" in out
    assert "vision fallback to local" not in out  # log line only when N > 0
    assert ocr_mod.vision_fallback_count() == 0


# ---- AC6: thread safety -------------------------------------------------------


def test_thread_safety_alternating_failures(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = LocalFake()
    monkeypatch.setattr(ocr_mod, "_build_rapidocr_engine", lambda: True)
    monkeypatch.setattr(ocr_mod, "run_rapidocr_lines", fake.run_per_image)

    def _fake_vision(image_bytes: bytes) -> Any:
        idx = int(image_bytes.decode().split("-")[1])
        if idx % 2 == 0:
            raise vision_ocr.VisionCapError("cap")
        raise vision_ocr.VisionCallError("call")

    monkeypatch.setattr(ocr_mod, "_run_ocr_vision", _fake_vision)
    ocr_mod.reset_vision_fallback_counts()

    images = [f"img-{i}".encode() for i in range(8)]
    results: list[str] = []
    lock = threading.Lock()

    def _one(image: bytes) -> None:
        text, _conf, _confs = ocr_mod.run_ocr(image, kind="image_file")
        with lock:
            results.append(text)

    threads = [threading.Thread(target=_one, args=(image,)) for image in images]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 8 and all(r.startswith("LOCAL img-") for r in results)
    counts = ocr_mod.vision_fallback_counts()
    assert counts["cap"] == 4 and counts["call"] == 4 and counts["nokey"] == 0
    assert ocr_mod.vision_fallback_count() == 8
