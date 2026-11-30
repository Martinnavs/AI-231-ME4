"""Ticket 302 (OCR O-2): per-file OCR durability, resumable deadlines, and the
priority queue on the experimental branch.

Covers (with the REAL ``_run_ocr_phase`` and a mocked OCR engine):

- a simulated crash mid-OCR keeps Phase A plus the OCR files already done
  (``_remove_db`` NOT called; the in-flight file rolls back to pending)
- a 1-second deadline pauses the phase and leaves the remaining images
  ``status='pending'``; the second run resumes only those images and ends
  with the same chunk set (count + text hashes) as one uninterrupted run
- incremental re-ingest preserves ``chunk.ocr_confidence``
- the queue orders zero-chunk files first, then ``pdf_scan_page``, then
  ``pdf_image``/media
- a crash before Phase A finishes still rebuilds
"""

from __future__ import annotations

import hashlib
import io
import sqlite3
import time
from pathlib import Path

import pytest

import voice_agent.rag.ingest as ingest_mod
from voice_agent.rag.images import ImageRef
from voice_agent.rag.ingest import ingest


class SimulatedPowerLoss(Exception):
    """A kill mid-OCR-phase: the process dies with no cleanup possible."""


# ---- helpers -----------------------------------------------------------------


def _read_meta(db: Path) -> dict[str, str]:
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = conn.execute("SELECT key, value FROM meta").fetchall()
    conn.close()
    return {r[0]: r[1] for r in rows}


def _img_status(db: Path) -> dict[str, str]:
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = conn.execute("SELECT rel_key, status FROM images").fetchall()
    conn.close()
    return {r[0]: r[1] for r in rows}


def _ocr_chunks(db: Path) -> dict[str, list[str]]:
    """rel_key -> [chunk_id, ...] for converter='ocr' rows, in ord order."""
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = conn.execute(
        "SELECT rel_key, chunk_id FROM chunk_data WHERE converter = 'ocr' ORDER BY ord"
    ).fetchall()
    conn.close()
    out: dict[str, list[str]] = {}
    for rel_key, chunk_id in rows:
        out.setdefault(rel_key, []).append(chunk_id)
    return out


def _chunk_set(db: Path) -> list[str]:
    """Sorted chunk_sha256 of every chunk: the corpus' full text hash set."""
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = [r[0] for r in conn.execute("SELECT chunk_sha256 FROM chunk_data")]
    conn.close()
    return sorted(rows)


def _noise_png(w: int, h: int) -> bytes:
    """A deterministic test image that reliably passes should_skip.

    64 px checkerboard cells, each a random colour, plus fine per-pixel noise
    so the PNG stays well above MIN_NBYTES (a flat checkerboard compresses to
    ~1 KB). should_skip's 32x32 downsample averages each cell back to its
    colour, so the near-solid variance check stays far above threshold --
    unlike pure fine-grained noise, which averages out and reads as solid.
    """
    import random

    from PIL import Image  # type: ignore[import-untyped]

    cell = 64
    rng = random.Random(w * 1000 + h)

    def _cell() -> tuple[int, int, int]:
        return (rng.randrange(256), rng.randrange(256), rng.randrange(256))

    ncols, nrows = (w + cell - 1) // cell, (h + cell - 1) // cell
    grid = [[_cell() for _ in range(ncols)] for _ in range(nrows)]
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


def _fake_engine_on(monkeypatch: pytest.MonkeyPatch) -> None:
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setattr(ocr_mod, "engine_available", lambda: True)


# ---- 1. crash mid-OCR: done files survive, no wipe ----------------------------


def test_crash_mid_ocr_keeps_done_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.md").write_text(
        "# Invoice\n\nTotal is 4417 pesos. Paid in full on 2026-03-15.\n", encoding="utf-8"
    )
    (src / "img1.png").write_bytes(_noise_png(300, 220))
    (src / "img2.png").write_bytes(_noise_png(340, 260))
    db = tmp_path / "ingest.db"

    state: dict[str, int] = {"extract_calls": 0, "remove_calls": 0, "parse_calls": 0}

    real_load_file = ingest_mod.load_file

    def counting_load_file(*args, **kwargs):
        state["parse_calls"] += 1
        return real_load_file(*args, **kwargs)

    monkeypatch.setattr(ingest_mod, "load_file", counting_load_file)

    real_remove_db = ingest_mod._remove_db

    def counting_remove_db(out):
        state["remove_calls"] += 1
        real_remove_db(out)

    monkeypatch.setattr(ingest_mod, "_remove_db", counting_remove_db)

    _fake_engine_on(monkeypatch)
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setattr(ocr_mod, "run_ocr", lambda img, kind="": ("OCR invoice text 9823", 0.9))

    real_extract = ocr_mod.extract_image_bytes

    def dying_extract(ref, raw_root):
        state["extract_calls"] += 1
        if state["extract_calls"] == 2:  # second image of run 1: power cut
            raise SimulatedPowerLoss("power cut during OCR")
        return real_extract(ref, raw_root)

    monkeypatch.setattr(ocr_mod, "extract_image_bytes", dying_extract)

    # Run 1: Phase A + FTS finish, img1.png is OCR'd and committed, then the
    # power dies while img2.png's image is being extracted.
    with pytest.raises(SimulatedPowerLoss):
        ingest(src, db, workers=0, ocr_run=True)

    meta1 = _read_meta(db)
    assert meta1["complete"] == "1", "post-Phase-A DB must be marked usable"
    assert meta1["ocr_complete"] == "0", "img2.png is still pending"
    assert _img_status(db) == {"img1.png": "read", "img2.png": "pending"}
    done_chunks = _ocr_chunks(db)
    assert done_chunks.get("img1.png"), "img1.png's OCR chunks must be durable after the crash"
    assert "img2.png" not in done_chunks, "in-flight file must not have partial OCR chunks"

    # Run 2: same inputs, OCR requested again.
    report2 = ingest(src, db, workers=0, ocr_run=True)
    assert report2.failed == 0

    assert state["remove_calls"] == 0, "second ingest must not wipe the DB (_remove_db)"
    assert state["parse_calls"] == 3, (
        f"files were re-parsed from scratch ({state['parse_calls']} load_file calls over both"
        " runs; 3 = only the first run)"
    )
    assert _ocr_chunks(db).get("img1.png") == done_chunks["img1.png"], (
        "img1.png's committed OCR chunks changed on resume"
    )
    assert _img_status(db) == {"img1.png": "read", "img2.png": "read"}
    meta2 = _read_meta(db)
    assert meta2["complete"] == "1" and meta2["ocr_complete"] == "1"
    assert len(_ocr_chunks(db)["img2.png"]) >= 1


# ---- 2. deadline pause + resume == uninterrupted full run ---------------------


def test_deadline_pause_resume_matches_full_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    n_imgs = 6
    src = tmp_path / "src"
    src.mkdir()
    (src / "notes.txt").write_text("Meeting notes from November 18, 2026.\n", encoding="utf-8")
    sizes = [(300 + 10 * i, 220 + 10 * i) for i in range(n_imgs)]
    for i, (w, h) in enumerate(sizes, 1):
        (src / f"img{i}.png").write_bytes(_noise_png(w, h))

    _fake_engine_on(monkeypatch)
    from voice_agent.rag import ocr as ocr_mod

    calls: dict[str, int] = {"n": 0}

    def slow_ocr(img: bytes, kind: str = "") -> tuple[str, float]:
        calls["n"] += 1
        time.sleep(0.3)  # a real OCR call costs time
        return (f"OCR text for {hashlib.sha256(img).hexdigest()[:8]}", 0.9)

    monkeypatch.setattr(ocr_mod, "run_ocr", slow_ocr)

    # Control: one uninterrupted full run.
    control = tmp_path / "control.db"
    ingest(src, control, workers=0, ocr_run=True, ocr_deadline_min=0)
    full_set = _chunk_set(control)
    assert len(full_set) > 1, "control run must have produced text + OCR chunks"
    base_calls = calls["n"]

    # Run 1: a 1-second deadline (1/60 minute) must pause mid-phase.
    db = tmp_path / "resume.db"
    ingest(src, db, workers=0, ocr_run=True, ocr_deadline_min=1.0 / 60.0)
    read1 = calls["n"] - base_calls
    assert 0 < read1 < n_imgs, f"the deadline must stop mid-phase, not before/after: {read1}"
    statuses1 = _img_status(db)
    pending1 = sum(1 for s in statuses1.values() if s == "pending")
    assert pending1 == n_imgs - read1, "the deadline must leave the rest 'pending' (not skipped)"
    assert all(s != "skipped" for s in statuses1.values())
    assert _read_meta(db)["ocr_complete"] == "0"

    # Run 2: resumes only the remaining pending images.
    ingest(src, db, workers=0, ocr_run=True, ocr_deadline_min=0)
    assert calls["n"] - base_calls == n_imgs, (
        f"the resume run must OCR only the remaining images"
        f" ({calls['n'] - base_calls - read1} extra calls; {n_imgs - read1} expected)"
    )
    statuses2 = _img_status(db)
    assert all(s == "read" for s in statuses2.values())
    assert _read_meta(db)["ocr_complete"] == "1"
    assert _chunk_set(db) == full_set, (
        "resumed result must equal the full run's chunk set (count and text hashes)"
    )


# ---- 3. incremental re-ingest keeps ocr_confidence ----------------------------


def test_incremental_keeps_ocr_confidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "notes.txt").write_text("Meeting notes from November 18, 2026.\n", encoding="utf-8")
    (src / "pic.png").write_bytes(_noise_png(300, 220))
    db = tmp_path / "ingest.db"

    _fake_engine_on(monkeypatch)
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setattr(
        ocr_mod,
        "run_ocr",
        lambda img, kind="": ("Invoice total 4417 pesos", 0.87, [0.87]),
    )

    ingest(src, db, workers=0, ocr_run=True)

    def confs() -> list[float]:
        conn = sqlite3.connect(str(db))
        conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        rows = [
            r[0]
            for r in conn.execute(
                "SELECT ocr_confidence FROM chunk_data WHERE converter = 'ocr' ORDER BY ord"
            )
        ]
        conn.close()
        return rows

    first = confs()
    assert first and all(c == 0.87 for c in first), "OCR run must store its confidence"

    # Incremental re-ingest (everything unchanged, no OCR): the reuse path
    # must keep ocr_confidence (it was zeroed there before ticket 302).
    ingest(src, db, workers=0)
    second = confs()
    assert second == first == [0.87] * len(first), (
        f"incremental re-ingest zeroed ocr_confidence: {second}"
    )


# ---- 4. queue order: zero-chunk first, then pdf_scan_page, then pdf_image -----


def test_queue_orders_zero_chunk_files_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.md").write_text(
        "# Doc A\n\n"
        "Quarterly revenue grew steadily across every region and the board approved the "
        "capital plan for the next twelve months. Operating margins improved on lower "
        "commodity costs and the logistics network now covers three additional markets. "
        "Headcount remained flat while automation reduced cycle time on the assembly line. "
        "Customer satisfaction scores rose for the fourth consecutive quarter and the "
        "sales pipeline ended the period ahead of the internal forecast.\n",
        encoding="utf-8",
    )
    (src / "b.md").write_text(
        "# Doc B\n\n"
        "The engineering team shipped the search index rewrite and latency dropped below "
        "the service level target for the first time. The database migration completed "
        "without downtime and the backup retention window was extended. Support ticket "
        "volume fell after the onboarding redesign and the billing portal reached general "
        "availability. Security review findings were closed out and the annual audit "
        "scheduled for the spring quarter confirmed the control framework.\n",
        encoding="utf-8",
    )
    (src / "c.png").write_bytes(_noise_png(300, 220))  # zero text chunks
    db = tmp_path / "ingest.db"

    monkeypatch.setattr(
        ingest_mod,
        "_image_refs",
        lambda rel_key, lf, chunks, fpath: [
            ImageRef(
                rel_key=rel_key,
                locator="page 1",
                kind={
                    "a.md": "pdf_scan_page",
                    "b.md": "pdf_image",
                    "c.png": "image_file",
                }[rel_key],
                w=200,
                h=100,
                nbytes=0,
                sha256=f"{hashlib.sha256(rel_key.encode()).hexdigest()}",
            )
        ],
    )

    order: list[str] = []

    def recording_ocr_image(ref, raw, session, *, max_long: int = 960):
        order.append(ref.rel_key)
        return "Invoice total 4417 pesos", 0.9, "read"

    _fake_engine_on(monkeypatch)
    from voice_agent.rag import ocr as ocr_mod

    monkeypatch.setattr(ocr_mod, "extract_image_bytes", lambda ref, raw_root: b"\x89PNG fake")
    monkeypatch.setattr(ocr_mod, "ocr_image", recording_ocr_image)

    ingest(src, db, workers=0, ocr_run=True)

    assert order == ["c.png", "a.md", "b.md"], (
        f"expected zero-chunk file first, then pdf_scan_page, then pdf_image/media: {order}"
    )


# ---- 5. crash before Phase A still rebuilds -----------------------------------


def test_crash_before_phase_a_still_rebuilds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.md").write_text("# Doc\n\nFirst file content with words.\n", encoding="utf-8")
    (src / "b.txt").write_text("Second file content with words.\n", encoding="utf-8")
    db = tmp_path / "ingest.db"

    real_load_file = ingest_mod.load_file
    calls: dict[str, int] = {"n": 0}

    def dying_load_file(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise SimulatedPowerLoss("power cut during parsing")
        return real_load_file(*args, **kwargs)

    monkeypatch.setattr(ingest_mod, "load_file", dying_load_file)
    with pytest.raises(SimulatedPowerLoss):
        ingest(src, db, workers=0)

    assert _read_meta(db)["complete"] == "0"

    # Second run: a rebuild re-parses every file from scratch.
    report2 = ingest(src, db, workers=0)
    assert report2.failed == 0
    assert calls["n"] == 3, f"expected full re-parse of run 2 (2 files), saw {calls['n']} total"
    assert _read_meta(db)["complete"] == "1"
