"""Crash-safety: a power cut during the OCR phase must not wipe the ingest DB.

Ticket 300. Phase A (parse + FTS5) is durable once it is written; the long OCR
phase (up to 15 minutes) must be interruptible without forcing a full rebuild
on the next run. The DB stays usable (``complete='1'``) and the OCR phase
resumes only the images that are still ``pending``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import voice_agent.rag.ingest as ingest_mod
from voice_agent.rag.images import ImageRef
from voice_agent.rag.ingest import ingest


class SimulatedPowerLoss(Exception):
    """A kill mid-OCR-phase: the process dies with no cleanup possible."""


FAKE_SHA = "f" * 64
MARKER = "::CRASH_MARKER"


def _read_meta(db: Path) -> dict[str, str]:
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = conn.execute("SELECT key, value FROM meta").fetchall()
    conn.close()
    return {r[0]: r[1] for r in rows}


def _chunk_rows(db: Path, rel_key: str) -> list[tuple[str, str]]:
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = conn.execute(
        "SELECT chunk_id, text FROM chunk_data WHERE rel_key = ? ORDER BY ord", (rel_key,)
    ).fetchall()
    conn.close()
    return [(r[0], r[1]) for r in rows]


def _files_note(db: Path, rel_key: str) -> str:
    conn = sqlite3.connect(str(db))
    rows = conn.execute("SELECT note FROM files WHERE rel_key = ?", (rel_key,)).fetchall()
    conn.close()
    return rows[0][0] or ""


def _mark_images_read(conn: sqlite3.Connection) -> int:
    """Fake-OCR success path: read every pending image."""
    pending = conn.execute("SELECT id FROM images WHERE status = 'pending'").fetchall()
    for (img_id,) in pending:
        conn.execute("UPDATE images SET status = 'read', note = 'ocr text' WHERE id = ?", (img_id,))
    conn.commit()
    return len(pending)


def _image_status(db: Path) -> list[tuple[str, str]]:
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    rows = conn.execute("SELECT rel_key, status FROM images ORDER BY rowid").fetchall()
    conn.close()
    return [(r[0], r[1]) for r in rows]


@pytest.fixture
def ocr_corpus(tmp_path: Path) -> Path:
    """A tiny folder: two text files, one of which 'contains' a scanned image."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.md").write_text(
        "# Invoice\n\nTotal is 4417 pesos. Paid in full on 2026-03-15.\n", encoding="utf-8"
    )
    (src / "b.txt").write_text("Meeting notes from November 18, 2026. Action items assigned.\n")
    return src


@pytest.fixture
def patched_ocr(monkeypatch: pytest.MonkeyPatch, ocr_corpus: Path) -> dict:
    """Pending-image stand-in + a _run_ocr_phase that dies on call 1, succeeds on call 2."""
    state: dict = {"ocr_calls": 0, "remove_calls": 0, "parse_calls": 0}

    monkeypatch.setattr(
        ingest_mod,
        "_image_refs",
        lambda rel_key, lf, chunks, fpath: (
            [
                ImageRef(
                    rel_key=rel_key,
                    locator="page 1",
                    kind="pdf_scan_page",
                    w=200,
                    h=100,
                    nbytes=0,
                    sha256=FAKE_SHA,
                )
            ]
            if rel_key == "a.md"
            else []
        ),
    )

    real_load_file = ingest_mod.load_file

    def counting_load_file(*args, **kwargs):
        state["parse_calls"] += 1
        return real_load_file(*args, **kwargs)

    monkeypatch.setattr(ingest_mod, "load_file", counting_load_file)

    def fake_ocr_phase(conn, src, fts_path, retriever, *, ocr_deadline_s, raw_root):
        state["ocr_calls"] += 1
        if state["ocr_calls"] == 1:
            raise SimulatedPowerLoss("power cut during OCR")
        # Success path (resume): read the pending images, same as the real phase.
        return _mark_images_read(conn), 0, 0

    monkeypatch.setattr(ingest_mod, "_run_ocr_phase", fake_ocr_phase)

    real_remove_db = ingest_mod._remove_db

    def counting_remove_db(out):
        state["remove_calls"] += 1
        real_remove_db(out)

    monkeypatch.setattr(ingest_mod, "_remove_db", counting_remove_db)

    return state


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "ingest.db"


def test_ocr_crash_survives_and_resumes(
    ocr_corpus: Path, db_path: Path, patched_ocr: dict, tmp_path: Path
) -> None:
    """Repro (ticket 300): kill mid-OCR, then re-ingest the same folder.

    Before the fix the second ingest saw complete='0', called _remove_db and
    re-parsed everything from scratch (Phase A work wiped). After the fix the
    DB survives, Phase A rows are intact, and only the OCR phase resumes.
    """
    db = db_path

    # Run 1: Phase A + FTS finish, then power dies inside the OCR phase.
    with pytest.raises(SimulatedPowerLoss):
        ingest(ocr_corpus, db, workers=0, ocr_run=True)

    meta1 = _read_meta(db)
    assert _image_status(db) == [("a.md", "pending")]
    chunks_after_phase_a = _chunk_rows(db, "a.md")
    assert chunks_after_phase_a, "Phase A must have produced a.md chunks"
    # A marker in `files` that a full rebuild would discard (the re-parse does
    # INSERT OR REPLACE on the files row, overwriting any post-parse note).
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE files SET note = note || ? WHERE rel_key = 'a.md'", (MARKER,))
    conn.commit()
    conn.close()

    # Run 2: same inputs, OCR requested again.
    report2 = ingest(ocr_corpus, db, workers=0, ocr_run=True)
    assert report2.failed == 0

    meta2 = _read_meta(db)
    problems = []
    if meta1.get("complete") != "1":
        problems.append(
            f"after the OCR crash the DB is marked incomplete (complete={meta1.get('complete')!r},"
            f" ocr_complete={meta1.get('ocr_complete')!r}); Phase A is done, so it must be usable"
        )
    if patched_ocr["remove_calls"] != 0:
        problems.append(
            f"second ingest WIPED the DB (_remove_db called {patched_ocr['remove_calls']}x)"
        )
    if MARKER not in _files_note(db, "a.md"):
        problems.append("files row was re-written from scratch (marker lost): the DB was rebuilt")
    if _chunk_rows(db, "a.md") != chunks_after_phase_a:
        problems.append("Phase A chunks were lost or changed")
    if patched_ocr["parse_calls"] != 2:
        problems.append(
            f"files were re-parsed from scratch ({patched_ocr['parse_calls']} load_file calls over"
            " both runs; 2 = only the first run)"
        )
    if patched_ocr["ocr_calls"] != 2:
        problems.append("OCR phase did not run again to resume the pending image")
    if _image_status(db) != [("a.md", "read")]:
        problems.append(f"pending OCR image did not resume: {_image_status(db)}")
    if meta2.get("complete") != "1" or meta2.get("ocr_complete") != "1":
        problems.append(
            f"final meta wrong: complete={meta2.get('complete')!r},"
            f" ocr_complete={meta2.get('ocr_complete')!r}"
        )
    assert not problems, (
        "REPRODUCED (ticket 300): a power cut during OCR loses the ingest:\n  - "
        + "\n  - ".join(problems)
    )


def test_normal_ocr_run_unchanged(ocr_corpus: Path, db_path: Path, tmp_path: Path) -> None:
    """A normal run with OCR (no crash) yields the same content rows as before."""
    # Control run: no OCR requested.
    control = tmp_path / "control.db"
    report_c = ingest(ocr_corpus, control, workers=0)
    c_chunks = _chunk_rows(control, "a.md")
    c_meta = _read_meta(control)

    # OCR run whose fake phase succeeds immediately.
    def fast_ocr_phase(conn, src, fts_path, retriever, *, ocr_deadline_s, raw_root):
        return _mark_images_read(conn), 0, 0

    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        ingest_mod,
        "_image_refs",
        lambda rk, lf, ch, fp: (
            [ImageRef(rk, "page 1", "pdf_scan_page", 200, 100, 0, FAKE_SHA)] if rk == "a.md" else []
        ),
    )
    monkey.setattr(ingest_mod, "_run_ocr_phase", fast_ocr_phase)
    try:
        report_o = ingest(ocr_corpus, db_path, workers=0, ocr_run=True)
    finally:
        monkey.undo()

    assert report_o.ok == report_c.ok and report_o.failed == 0
    assert _chunk_rows(db_path, "a.md") == c_chunks, "OCR run must not change Phase A rows"
    meta = _read_meta(db_path)
    assert meta["complete"] == "1"
    assert meta["ocr_complete"] == "1"
    assert c_meta["complete"] == "1" and "ocr_complete" not in c_meta


def test_incremental_without_ocr_unchanged(ocr_corpus: Path, db_path: Path) -> None:
    """Two runs without OCR: second run reuses everything, no wipe, no new keys."""
    ingest(ocr_corpus, db_path, workers=0)
    first = _chunk_rows(db_path, "a.md")
    created_at = _read_meta(db_path)["created_at"]

    ingest(ocr_corpus, db_path, workers=0)
    assert _chunk_rows(db_path, "a.md") == first
    meta = _read_meta(db_path)
    assert meta["complete"] == "1"
    assert meta["created_at"] == created_at, "DB was rebuilt (created_at changed)"
    assert "ocr_complete" not in meta


def test_crash_before_phase_a_still_rebuilds(
    ocr_corpus: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash during parsing (before Phase A completes) still leaves complete=0
    and the next run rebuilds from scratch — unchanged by the fix."""
    from voice_agent.rag.docindex import load_file as real_load_file  # noqa: PLC0415

    calls: dict[str, int] = {"n": 0}

    def dying_load_file(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise SimulatedPowerLoss("power cut during parsing")
        return real_load_file(*args, **kwargs)

    monkeypatch.setattr(ingest_mod, "load_file", dying_load_file)
    with pytest.raises(SimulatedPowerLoss):
        ingest(ocr_corpus, db_path, workers=0)

    assert _read_meta(db_path)["complete"] == "0"
    db_inode = db_path.stat().st_ino

    # Second run: a rebuild re-parses every file from scratch.
    report2 = ingest(ocr_corpus, db_path, workers=0)
    assert report2.failed == 0
    assert calls["n"] == 3, f"expected full re-parse of run 2 (2 files), saw {calls['n']} total"
    assert db_path.stat().st_ino != db_inode, "DB file was not deleted and recreated (no rebuild?)"
    assert _read_meta(db_path)["complete"] == "1"
