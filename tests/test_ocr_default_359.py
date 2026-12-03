"""Ticket 359: OCR on by default in the shipped ingest + pptx chart extractor.

(a) Local OCR (RapidOCR; tesseract optional) runs by default in the shipped
    ingest for files with no text layer; explicit opt-out via ``--no-ocr`` or
    env ``VOICE_AGENT_RAG_OCR=0``; born-digital corpora are a no-op.
(c) ``shape.has_chart`` extractor in readers.py surfaces pptx chart data.

The pipeline-level tests monkeypatch ``voice_agent.rag.ocr.run_ocr`` (the
established pattern from the ticket 302 tests) so they are deterministic and
engine-independent; one end-to-end test exercises the real CLI with the
shipped default (no ``--ocr`` flag) and skips when no OCR engine is present.
"""

from __future__ import annotations

import importlib.util
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src",):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

from voice_agent.rag import ocr as ocr_mod  # noqa: E402
from voice_agent.rag.ingest import OCR_ENV, ingest, ocr_default_on  # noqa: E402
from voice_agent.rag.readers import read_pptx  # noqa: E402

DECK = REPO / "eval" / "golden" / "corpus_extra" / "decks" / "kestrel_budget_2026.pptx"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


build_extras = _load("be359", REPO / "eval" / "golden" / "build_extras.py")


def _ocr_chunks(db: Path, rel_key: str | None = None) -> list[tuple[str, str]]:
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    q = "SELECT rel_key, text FROM chunk_data WHERE converter = 'ocr'"
    args: tuple = ()
    if rel_key is not None:
        q += " AND rel_key = ?"
        args = (rel_key,)
    rows = conn.execute(q, args).fetchall()
    conn.close()
    return rows


def _image_rows(db: Path) -> list[tuple[str, str]]:
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = [(str(r[0]), str(r[1])) for r in conn.execute("SELECT rel_key, status FROM images")]
    conn.close()
    return rows


def _noise_png(w: int = 300, h: int = 220) -> bytes:
    """Deterministic non-solid image that passes should_skip's pre-checks.

    64 px checkerboard cells (each a random colour) plus fine per-pixel noise:
    the 32x32 downsample averages each cell back to its colour, so the
    near-solid variance check stays far above threshold.
    """
    import io
    import random

    from PIL import Image  # type: ignore[import-untyped]

    cell = 64
    rng = random.Random(w * 1000 + h)
    grid = [
        [
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range((w + cell - 1) // cell)
        ]
        for _ in range((h + cell - 1) // cell)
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


def _fake_engine(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Monkeypatch the OCR engine with a deterministic fake; return counters."""
    state = {"run_ocr_calls": 0}

    def fake_run_ocr(img: Any, kind: str = "") -> tuple[str, float]:
        state["run_ocr_calls"] += 1
        return ("OCR text 9823", 0.9)

    monkeypatch.setattr(ocr_mod, "engine_available", lambda: True)
    monkeypatch.setattr(ocr_mod, "run_ocr", fake_run_ocr)
    return state


def _scan_pdf(tmp_path: Path, name: str = "tiny_scan.pdf") -> Path:
    """A tiny one-page image-only PDF (no text layer) rendered by the golden
    builder's scan renderer; deterministic (fixed font, fixed seed)."""
    img = build_extras.render_scan(
        ["Ticket 359 scan check", "Page number: 4417"], dpi=150, fg=10, font_pt=40
    )
    jpeg, w, h = build_extras._to_jpeg(img, quality=90)
    path = tmp_path / name
    path.write_bytes(build_extras.image_only_pdf([(jpeg, w, h)]))
    return path


# --- (a) 1. shipped default: OCR on (real CLI, real engine) ---------------------


def test_cli_default_on_scanned_pdf_yields_ocr_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not ocr_mod.engine_available():
        pytest.skip("no OCR engine available (RapidOCR models or tesseract)")
    src = tmp_path / "src"
    src.mkdir()
    _scan_pdf(src)
    (src / "notes.md").write_text("# Notes\n\nBorn digital page.\n", encoding="utf-8")
    db = tmp_path / "index.db"

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    env.pop(OCR_ENV, None)
    proc = subprocess.run(
        [sys.executable, "-m", "voice_agent.rag.ingest", str(src), "--out", str(db)],
        capture_output=True,
        text=True,
        cwd=REPO,
        env=env,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr[-500:]

    rows = _ocr_chunks(db, "tiny_scan.pdf")
    assert len(rows) > 0, (
        "shipped default (no --ocr flag) must OCR the scanned page; "
        f"stdout={proc.stdout[-300:]}"
    )
    # The born-digital file contributes no OCR chunks.
    assert _ocr_chunks(db, "notes.md") == []


def test_cli_no_ocr_flag_yields_no_chunks(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    _scan_pdf(src)
    db = tmp_path / "index.db"

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    env.pop(OCR_ENV, None)
    proc = subprocess.run(
        [sys.executable, "-m", "voice_agent.rag.ingest", str(src), "--out", str(db), "--no-ocr"],
        capture_output=True,
        text=True,
        cwd=REPO,
        env=env,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    assert _ocr_chunks(db) == []
    # The phase never ran: the scan page stays pending (resumable, not skipped).
    statuses = [st for _rk, st in _image_rows(db) if _rk == "tiny_scan.pdf"]
    assert statuses == ["pending"]


def test_cli_ocr_no_ocr_mutually_exclusive(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.md").write_text("hello\n", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "voice_agent.rag.ingest",
            str(src),
            "--out",
            str(tmp_path / "x.db"),
            "--ocr",
            "--no-ocr",
        ],
        capture_output=True,
        text=True,
        cwd=REPO,
        env=env,
        timeout=120,
    )
    assert proc.returncode == 2
    assert "mutually exclusive" in proc.stderr


# --- (a) 2. env opt-out + tri-state default (API level, fake engine) -------------


def test_env_optout_disables_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _fake_engine(monkeypatch)
    src = tmp_path / "src"
    src.mkdir()
    (src / "img.png").write_bytes(_noise_png())
    (src / "a.md").write_text("# A\n\nText.\n", encoding="utf-8")

    monkeypatch.setenv(OCR_ENV, "0")
    db = tmp_path / "no.db"
    ingest(src, db, workers=0, ocr_run=None)  # shipped default, env opt-out
    assert state["run_ocr_calls"] == 0
    assert _ocr_chunks(db) == []
    assert [st for _rk, st in _image_rows(db) if _rk == "img.png"] == ["pending"]


@pytest.mark.parametrize("value", ["off", "false", "no", " 0 "])
def test_ocr_default_on_helper(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OCR_ENV, value)
    assert ocr_default_on() is False
    monkeypatch.setenv(OCR_ENV, "1")
    assert ocr_default_on() is True
    monkeypatch.delenv(OCR_ENV)
    assert ocr_default_on() is True


def test_default_on_ocrs_pending_image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _fake_engine(monkeypatch)
    monkeypatch.delenv(OCR_ENV, raising=False)
    src = tmp_path / "src"
    src.mkdir()
    (src / "img.png").write_bytes(_noise_png())
    db = tmp_path / "yes.db"
    ingest(src, db, workers=0, ocr_run=None)  # shipped default, env unset
    assert state["run_ocr_calls"] == 1
    rows = _ocr_chunks(db, "img.png")
    assert len(rows) == 1 and "OCR text 9823" in rows[0][1]
    assert [st for _rk, st in _image_rows(db) if _rk == "img.png"] == ["read"]


def test_explicit_false_still_disables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _fake_engine(monkeypatch)
    src = tmp_path / "src"
    src.mkdir()
    (src / "img.png").write_bytes(_noise_png())
    db = tmp_path / "explicit.db"
    ingest(src, db, workers=0, ocr_run=False)
    assert state["run_ocr_calls"] == 0
    assert _ocr_chunks(db) == []


# --- (a) 3. born-digital corpora: the OCR phase is a no-op -----------------------


def test_warm_reingest_identical_with_ocr_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cold (with OCR) and warm re-ingest must produce identical chunk_data.

    OCR chunks are appended after all Phase-A rows (ticket 282) and then
    folded back into their file blocks by the (rel_key, ord) renumber; a warm
    pass rewrites unchanged-file blocks in walk order and must land on the
    exact same global sequence (the gate's warm re-ingest check).
    """
    state = _fake_engine(monkeypatch)
    monkeypatch.delenv(OCR_ENV, raising=False)
    src = tmp_path / "src"
    sub = src / "sub"
    sub.mkdir(parents=True)
    (sub / "a_scan.pdf").write_bytes(_scan_pdf_bytes())
    (src / "z_note.md").write_text("# Note\n\nRoot file.\n", encoding="utf-8")
    db = tmp_path / "o.db"

    ingest(src, db, workers=0, ocr_run=True)
    assert state["run_ocr_calls"] == 1
    cold = _snapshot(db)

    ingest(src, db, workers=0, ocr_run=True)  # warm: images already read
    assert state["run_ocr_calls"] == 1  # no re-OCR on warm
    warm = _snapshot(db)

    assert cold == warm, "warm re-ingest changed files/chunk_data/file_cards"
    ords = [r[0] for r in _ords(db)]
    assert ords == list(range(len(ords))), "ord not contiguous after warm re-ingest"


def _scan_pdf_bytes() -> bytes:
    """One-page image-only PDF (no text layer); deterministic.

    Same 2-line/150dpi/40pt geometry as _scan_pdf, which clears the OCR
    near-solid pre-check in this environment.
    """
    img = build_extras.render_scan(
        ["Ticket 359 scan check", "Page number: 4417"], dpi=150, fg=10, font_pt=40
    )
    jpeg, w, h = build_extras._to_jpeg(img, quality=90)
    return build_extras.image_only_pdf([(jpeg, w, h)])


def _snapshot(db: Path) -> dict[str, list]:
    """Same three tables the CI gate's warm re-ingest check compares."""
    import sqlite3  # noqa: PLC0415

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    files = conn.execute(
        "SELECT rel_key, status, COALESCE(n_chunks, 0) FROM files ORDER BY rel_key"
    ).fetchall()
    chunks = conn.execute(
        "SELECT chunk_id, rel_key, ord, chunk_sha256, ocr_confidence "
        "FROM chunk_data ORDER BY rel_key, ord, chunk_id"
    ).fetchall()
    cards = conn.execute("SELECT rel_key, card_text FROM file_cards ORDER BY rel_key").fetchall()
    conn.close()
    return {"files": files, "chunks": chunks, "cards": cards}


def _ords(db: Path) -> list:
    import sqlite3  # noqa: PLC0415

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = conn.execute("SELECT ord FROM chunk_data ORDER BY ord").fetchall()
    conn.close()
    return rows


def test_born_digital_corpus_triggers_no_ocr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = _fake_engine(monkeypatch)
    monkeypatch.delenv(OCR_ENV, raising=False)
    src = tmp_path / "src"
    (src / "docs").mkdir(parents=True)
    (src / "a.md").write_text("# A\n\nBorn digital alpha.\n", encoding="utf-8")
    (src / "docs" / "b.txt").write_text("plain text beta.\n", encoding="utf-8")
    (src / "table.csv").write_text("x,y\n1,2\n", encoding="utf-8")

    db = tmp_path / "born.db"
    ingest(src, db, workers=0, ocr_run=None)  # shipped default (on)

    assert state["run_ocr_calls"] == 0, "born-digital corpus must not invoke the OCR engine"
    assert _ocr_chunks(db) == []
    assert _image_rows(db) == [], "no image refs expected in a born-digital corpus"
    out = capsys.readouterr().out
    assert "ocr:" not in out, "the OCR phase must be a no-op (no session, no reporting)"


# --- (c) pptx chart extractor ----------------------------------------------------


def test_chart_extractor_kestrel_deck() -> None:
    if not DECK.is_file():
        pytest.skip("golden deck fixture missing")
    result = read_pptx(DECK.read_bytes())
    assert result.status == "ok"
    text = result.text
    # Chart title slide text
    assert "Quarterly spend" in text
    # Category labels
    for cat in ("Q1", "Q2", "Q3", "Q4"):
        assert cat in text
    # Series names + values (the planted chart numbers)
    assert "| Field Ops | 48200 | 55000 | 62400 | 60100 |" in text
    assert "| Lab | 39000 | 40500 | 41000 | 41800 |" in text
    # The staffing table still extracts (no regression in the shape walker).
    assert "Marine Acoustics" in text and "Logistics" in text


def test_chart_extractor_tolerates_missing_chart() -> None:
    from voice_agent.rag.readers import _extract_pptx_chart_lines

    class _NoChart:
        """A shape/chart double that exposes nothing usable."""

        pass

    lines, truncated = _extract_pptx_chart_lines(_NoChart())
    assert lines == []
    assert truncated is False

    class _BrokenChart:
        @property
        def plots(self) -> Any:
            raise RuntimeError("boom")

    lines, truncated = _extract_pptx_chart_lines(_BrokenChart())
    assert lines == []
    assert truncated is False
