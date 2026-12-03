"""Ticket 336: the vision OCR backend (OCR_BACKEND=vision, via OpenRouter).

OFFLINE tests only: the one network call is the module-level ``vision_ocr._post``
hook, replaced here by a scripted fake — no OpenRouter call, no network, no
read of the real ``~/.secrets`` (a canary key in a tmp file stands in for it).

Covers:
- the default backend is unchanged and ``vision`` is a new accepted value
- vision mode refuses without a valid ``$VISION_OCR_MAX_USD`` (and without the
  key file), with a clear message, offline
- the SAME image bytes are sent (data-URL round-trip) with the pinned request
  shape (system VISION_PROMPT, temperature 0, max_tokens 1500, usage include)
- a cache hit makes no call and costs 0 (recorded cached=1)
- the cap refuses BEFORE the call and the ledger total carries over between
  instances
- 429 is retried exactly once (2 s backoff), then the item is skipped
- "NO_TEXT" yields no chunk
- table (" | ") and "Figure:" lines survive into chunks, conf fixed at 0.9
- the key never appears in any log record or exception text (canary)
- the engine_version provenance is "vision:<model>"
- parallel prefetch returns the same results as sequential
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import logging
import os
from collections.abc import Generator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from voice_agent.rag import ocr as ocr_mod
from voice_agent.rag import vision_ocr
from voice_agent.rag.images import ImageRef

# A canary standing in for the real key: the tests must never read or print
# anything under ~/.secrets, and must prove the real key path is leak-free.
CANARY_KEY = "sk-or-canary-336-not-a-real-key"


# ---- fakes -----------------------------------------------------------------


class FakePost:
    """The fake module-level ``_post``: scripted (status, body) responses."""

    def __init__(self, responses: Sequence[tuple[int, bytes] | Exception]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, url: str, body: bytes, headers: dict[str, str], timeout: float
    ) -> tuple[int, bytes]:
        self.calls.append({"url": url, "body": body, "headers": dict(headers), "timeout": timeout})
        if not self.responses:
            raise AssertionError("fake _post called more times than scripted")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _ok_body(
    content: str, cost: float = 0.001, tokens_in: int = 100, tokens_out: int = 20
) -> bytes:
    """A valid OpenRouter chat-completions 200 body with exact usage."""
    return json.dumps(
        {
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {
                "prompt_tokens": tokens_in,
                "completion_tokens": tokens_out,
                "total_tokens": tokens_in + tokens_out,
                "cost": cost,
            },
        }
    ).encode("utf-8")


def _striped_jpeg(w: int = 400, h: int = 300) -> bytes:
    """A non-solid JPEG that passes should_skip's pre-checks."""
    from PIL import Image, ImageDraw  # type: ignore[import-untyped]

    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)
    step = max(16, w // 12)
    for x in range(-h, w, step):
        draw.line([(x, 0), (x + h, h)], fill="black", width=max(8, step // 2))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _ref(raw: bytes) -> ImageRef:
    return ImageRef(
        rel_key="doc.pdf",
        locator="page 3",
        kind="image_file",
        w=400,
        h=300,
        nbytes=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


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
    yield SimpleNamespace(
        key_file=key_file,
        ledger=Path(os.environ[vision_ocr.LEDGER_ENV]),
        cache=Path(os.environ[vision_ocr.CACHE_ENV]),
    )
    vision_ocr.reset_stores()


def _ledger_rows(ledger_path: Path) -> list[dict[str, str]]:
    with ledger_path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


# ---- backend dispatch --------------------------------------------------------


def test_backend_values_and_default_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OCR_BACKEND", raising=False)
    assert ocr_mod._ocr_backend() == "local"
    for value in ("local", "remote", "auto", "vision"):
        monkeypatch.setenv("OCR_BACKEND", value)
        assert ocr_mod._ocr_backend() == value
    monkeypatch.setenv("OCR_BACKEND", "Vision")
    assert ocr_mod._ocr_backend() == "vision"
    monkeypatch.setenv("OCR_BACKEND", "totally-bogus")
    assert ocr_mod._ocr_backend() == "local"


def test_vision_mode_refuses_without_cap(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # missing cap -> refused, with a clear message, fully offline
    monkeypatch.delenv(vision_ocr.CAP_ENV)
    with caplog.at_level(logging.WARNING, logger="voice_agent.rag.vision_ocr"):
        assert ocr_mod.engine_available() is False
    assert any(vision_ocr.CAP_ENV in r.getMessage() for r in caplog.records)

    # invalid caps -> refused
    for bad in ("abc", "0", "-1", "nan"):
        monkeypatch.setenv(vision_ocr.CAP_ENV, bad)
        assert ocr_mod.engine_available() is False

    # valid cap but missing key file -> refused, with a clear message
    monkeypatch.setenv(vision_ocr.CAP_ENV, "1.00")
    vision_env.key_file.unlink()
    with caplog.at_level(logging.WARNING, logger="voice_agent.rag.vision_ocr"):
        assert ocr_mod.engine_available() is False
    assert any("key file" in r.getMessage() for r in caplog.records)

    # both present -> True, and still no call goes out
    vision_env.key_file.write_text(CANARY_KEY + "\n", encoding="utf-8")
    fake = FakePost([])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    assert ocr_mod.engine_available() is True
    assert fake.calls == []

    # defense in depth: a call with the cap gone skips the item, never raises
    monkeypatch.delenv(vision_ocr.CAP_ENV)
    raw = _striped_jpeg()
    text, _conf, note = ocr_mod.ocr_image(_ref(raw), raw, ocr_mod.OcrSession())
    assert text == ""
    assert note.startswith("skipped vision call")
    assert vision_ocr.CAP_ENV in note


# ---- the request -------------------------------------------------------------


def test_request_sends_same_bytes_with_pinned_shape(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _striped_jpeg()
    fake = FakePost([(200, _ok_body("HELLO", cost=0.0008))])
    monkeypatch.setattr(vision_ocr, "_post", fake)

    result = vision_ocr.describe_image(raw)
    assert result.cached is False
    assert result.text == "HELLO"
    assert result.tokens_in == 100
    assert result.tokens_out == 20
    assert result.cost_usd == pytest.approx(0.0008)

    assert fake.calls[0]["url"] == vision_ocr.API_URL
    assert fake.calls[0]["timeout"] == vision_ocr.TIMEOUT_S
    assert fake.calls[0]["headers"]["Authorization"] == f"Bearer {CANARY_KEY}"
    payload = json.loads(fake.calls[0]["body"].decode("utf-8"))
    assert payload["model"] == vision_ocr.DEFAULT_MODEL
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == vision_ocr.MAX_TOKENS
    assert payload["usage"] == {"include": True}
    assert payload["messages"][0] == {"role": "system", "content": vision_ocr.VISION_PROMPT}
    data_url = payload["messages"][1]["content"][0]["image_url"]["url"]
    assert data_url.startswith("data:image/jpeg;base64,")
    sent = base64.b64decode(data_url.split("base64,")[1])
    assert sent == raw  # the SAME image bytes the ingest produced


# ---- cache -------------------------------------------------------------------


def test_cache_hit_makes_no_call_and_costs_zero(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _striped_jpeg()
    fake = FakePost([(200, _ok_body("HELLO", cost=0.0008))])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    first = vision_ocr.describe_image(raw)
    assert first.cached is False and first.cost_usd == pytest.approx(0.0008)

    # same bytes again: a hit costs nothing and makes NO call
    fake2 = FakePost([])
    monkeypatch.setattr(vision_ocr, "_post", fake2)
    hit = vision_ocr.describe_image(raw)
    assert hit.cached is True
    assert hit.text == "HELLO"
    assert hit.cost_usd == 0.0
    assert fake2.calls == []

    rows = _ledger_rows(vision_env.ledger)
    assert [r["cached"] for r in rows] == ["0", "1"]
    assert rows[1]["cost_usd"] == "0.000000"

    # the cache key also covers the model: a model change is a miss
    monkeypatch.setenv(vision_ocr.MODEL_ENV, "other/model")
    fake3 = FakePost([(200, _ok_body("OTHER"))])
    monkeypatch.setattr(vision_ocr, "_post", fake3)
    again = vision_ocr.describe_image(raw)
    assert again.cached is False
    assert len(fake3.calls) == 1


# ---- spend cap ----------------------------------------------------------------


def test_cap_refuses_before_call_and_ledger_carries_over(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(vision_ocr.CAP_ENV, "0.0025")
    fake = FakePost([(200, _ok_body("T1", cost=0.001))])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    vision_ocr.describe_image(_striped_jpeg())  # 0.001 recorded
    assert len(fake.calls) == 1

    # the total carries over into a FRESH ledger instance (the next run)
    fresh = vision_ocr.SpendLedger(vision_env.ledger)
    assert fresh.total() == pytest.approx(0.001)

    # 0.001 + 0.002 estimate > 0.0025 cap -> refused BEFORE any call
    fake2 = FakePost([])
    monkeypatch.setattr(vision_ocr, "_post", fake2)
    with pytest.raises(vision_ocr.VisionCapError):
        vision_ocr.describe_image(_striped_jpeg(500, 320))
    assert fake2.calls == []


# ---- retry / skip -------------------------------------------------------------


def test_429_retried_once_then_skipped(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(vision_ocr, "_sleep", sleeps.append)

    fake = FakePost([(429, b"rate limited"), (429, b"rate limited")])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    with pytest.raises(vision_ocr.VisionCallError):
        vision_ocr.describe_image(_striped_jpeg())
    assert len(fake.calls) == 2  # exactly one retry
    assert sleeps == [vision_ocr.RETRY_BACKOFF_S]  # 2 s backoff between them

    # at the ocr_image level: the item is skipped with a note, never an exception
    raw = _striped_jpeg(500, 320)
    fake2 = FakePost([(500, b"boom"), (500, b"boom")])
    monkeypatch.setattr(vision_ocr, "_post", fake2)
    session = ocr_mod.OcrSession()
    text, conf, note = ocr_mod.ocr_image(_ref(raw), raw, session)
    assert text == "" and conf == 0.0
    assert note.startswith("skipped vision call")
    assert len(fake2.calls) == 2


def test_4xx_client_fault_fails_fast(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakePost([(401, b'{"error": "bad key"}')])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    with pytest.raises(vision_ocr.VisionCallError) as excinfo:
        vision_ocr.describe_image(_striped_jpeg())
    assert len(fake.calls) == 1  # no retry on client faults
    assert "401" in str(excinfo.value)


# ---- output shaping ------------------------------------------------------------


def test_no_text_yields_no_chunk(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakePost([(200, _ok_body("NO_TEXT"))])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    raw = _striped_jpeg()
    session = ocr_mod.OcrSession()
    text, conf, note = ocr_mod.ocr_image(_ref(raw), raw, session)
    assert text == ""
    assert note == "ocr returned empty"
    assert session.unread_count == 1
    assert session.read_count == 0
    assert ocr_mod.chunk_ocr_text(text) == [""]


def test_table_and_figure_lines_survive_into_chunks(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [f"Q{i} | {i}.5 | +{i}%" for i in range(1, 120)]  # >1200 chars -> chunked
    content = "\n".join(
        ["Quarterly results"]
        + rows
        + [
            "Figure: Bar chart titled 'Quarterly revenue', y-axis in millions USD,",
            "one series Q1-Q24 with the readable values above.",
        ]
    )
    fake = FakePost([(200, _ok_body(content))])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    raw = _striped_jpeg()
    session = ocr_mod.OcrSession()
    text, conf, note = ocr_mod.ocr_image(_ref(raw), raw, session)
    assert note == "read"
    assert conf == vision_ocr.VISION_CONFIDENCE  # fixed 0.9
    for line in rows:
        assert line in text
    assert "Figure: Bar chart" in text

    chunks = ocr_mod.chunk_ocr_text(text)
    assert len(chunks) > 1  # the long text is split through the existing path
    joined = "\n".join(chunks)
    for line in rows + ["Figure: Bar chart titled 'Quarterly revenue', y-axis in millions USD,"]:
        assert line in joined  # no table/Figure line garbled or dropped


def test_engine_version_provenance_recorded(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakePost([(200, _ok_body("SOME TEXT"))])
    monkeypatch.setattr(vision_ocr, "_post", fake)
    raw = _striped_jpeg()
    ref = _ref(raw)
    session = ocr_mod.OcrSession()
    text, _conf, note = ocr_mod.ocr_image(ref, raw, session)
    assert note == "read" and text == "SOME TEXT"
    meta = session.ocr_meta[ref.sha256]
    assert meta["backend"] == "vision"
    assert meta["engine"] == vision_ocr.DEFAULT_MODEL
    assert meta["engine_version"] == f"vision:{vision_ocr.DEFAULT_MODEL}"


# ---- key hygiene ---------------------------------------------------------------


def test_key_never_in_logs_or_exceptions(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake = FakePost(
        [
            (200, _ok_body("ok")),  # success (a cache write + ledger append)
            (401, b'{"error": "bad key"}'),  # client fault
            (500, b"boom"),  # service failure...
            (500, b"boom"),  # ...retried once, then skipped
        ]
    )
    monkeypatch.setattr(vision_ocr, "_post", fake)

    vision_ocr.describe_image(_striped_jpeg())  # 200
    exc_texts: list[str] = []
    try:
        vision_ocr.describe_image(_striped_jpeg(500, 320))  # 401
    except vision_ocr.VisionCallError as exc:
        exc_texts.append(str(exc))
        exc_texts.append(repr(exc))
    try:
        vision_ocr.describe_image(_striped_jpeg(600, 400))  # 500, 500
    except vision_ocr.VisionCallError as exc:
        exc_texts.append(str(exc))
        exc_texts.append(repr(exc))

    haystacks = [r.getMessage() for r in caplog.records] + exc_texts
    for haystack in haystacks:
        assert CANARY_KEY not in haystack
    # the key WAS used (on the wire), it is just never exposed
    assert fake.calls[0]["headers"]["Authorization"] == f"Bearer {CANARY_KEY}"


# ---- prefetch --------------------------------------------------------------------


def test_prefetch_matches_sequential(
    vision_env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def echo_fake(
        url: str, body: bytes, headers: dict[str, str], timeout: float
    ) -> tuple[int, bytes]:
        payload = json.loads(body.decode("utf-8"))
        data_url = payload["messages"][1]["content"][0]["image_url"]["url"]
        data = base64.b64decode(data_url.split("base64,")[1])
        return 200, _ok_body(f"TRANSCRIPT {hashlib.sha256(data).hexdigest()[:8]}")

    monkeypatch.setattr(vision_ocr, "_post", echo_fake)
    items = [_striped_jpeg(), _striped_jpeg(500, 320), _striped_jpeg(300, 200), _striped_jpeg()]

    results = vision_ocr.prefetch(items, workers=2)
    unique = {hashlib.sha256(item).hexdigest() for item in items}
    assert set(results) == unique  # the duplicate item appears once
    for out in results.values():
        assert isinstance(out, vision_ocr.VisionResult)  # no per-item failure

    # sequential now: the cache serves the identical results
    for item in dict.fromkeys(items):
        parallel = results[hashlib.sha256(item).hexdigest()]
        assert isinstance(parallel, vision_ocr.VisionResult)
        sequential = vision_ocr.describe_image(item)
        assert sequential.cached is True
        assert sequential.text == parallel.text
        assert (sequential.tokens_in, sequential.tokens_out) == (
            parallel.tokens_in,
            parallel.tokens_out,
        )
