"""Standalone ingest writer: parse a source folder once, write sqlite DB + FTS5 sibling."""

from __future__ import annotations

import argparse
import collections.abc
import contextlib
import hashlib
import json
import os
import re
import resource
import shutil
import sqlite3
import sys
import time
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voice_agent.rag import sheet_sql
from voice_agent.rag.canonical_cache import CanonicalCache
from voice_agent.rag.docindex import (
    SUPPORTED_EXTENSIONS,
    Chunk,
    LoadedFile,
    _normalize_format,
    _resolve_converters,
    _walk_folder,
    load_file,
    looks_like_text,
    plain_fallback_enabled,
)
from voice_agent.rag.fts5_store import DEFAULT_TOKENIZER

INGEST_SCHEMA_VERSION = "3"

# Ticket 359a: local OCR runs by default in the shipped ingest. Opt out with
# --no-ocr or VOICE_AGENT_RAG_OCR=0 (off/false/no also disable).
OCR_ENV = "VOICE_AGENT_RAG_OCR"


def ocr_default_on() -> bool:
    """Shipped default for the OCR phase (ticket 359a): on, unless the
    ``VOICE_AGENT_RAG_OCR`` env var explicitly disables it.

    The phase stays a no-op when the corpus has no pending images
    (born-digital-only), so default-on never slows such corpora down.
    """
    return os.environ.get(OCR_ENV, "").strip().lower() not in ("0", "off", "false", "no")


# Generic OS/office junk that is never recorded in the files table, whatever the
# extension: well-known system/office artifacts and __MACOSX (matched by name in
# any path part), plus dotfiles/office temp names (see _is_junk) and zero-byte files.
JUNK = frozenset({".ds_store", "thumbs.db", "desktop.ini", "__macosx"})


def _is_junk(rel_key: str, size: int) -> bool:
    """True for generic junk (see ``JUNK``) that must not be recorded at all."""
    if size == 0:
        return True
    parts = rel_key.split("/")
    if any(part.lower() in JUNK for part in parts):
        return True
    # Dotfiles and office temp files: already skipped by _walk_folder, kept here
    # so the junk rule stays self-contained.
    return parts[-1].startswith((".", "~$", ".~lock"))


@dataclass(frozen=True)
class IngestReport:
    """Summary returned by :func:`ingest`."""

    files_total: int
    ok: int
    failed: int
    chunks: int
    reused: int
    seconds: float
    skipped: int = 0
    peak_rss_mb: float = 0.0


@dataclass(frozen=True)
class _MetaInfo:
    """Metadata from existing ingest DB."""

    complete: str
    schema_version: str
    tokenizer: str
    table_headers: str = "legacy"
    plain_fallback: str = "0"
    # "" on DBs written before the crash-safe OCR flag existed.
    ocr_complete: str = ""


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS files ("
        "rel_key TEXT PRIMARY KEY, status TEXT, error TEXT, kind TEXT, size INTEGER,"
        " mtime_ns INTEGER, ctime_ns INTEGER, sha256 TEXT, canonical_key TEXT,"
        " note TEXT, dates_json TEXT, n_chunks INTEGER)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chunk_data ("
        "chunk_id TEXT PRIMARY KEY, rel_key TEXT, ord INTEGER, file_sha256 TEXT,"
        " chunk_sha256 TEXT, position INTEGER, page INTEGER, section TEXT,"
        " file_date TEXT, source TEXT, header TEXT, text TEXT, fmt TEXT,"
        " slide INTEGER, sheet TEXT, canonical_sha256 TEXT, converter TEXT,"
        " ocr_confidence REAL DEFAULT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS images ("
        "id INTEGER PRIMARY KEY, rel_key TEXT, locator TEXT, sha256 TEXT,"
        " w INTEGER, h INTEGER, status TEXT, kind TEXT, error TEXT, note TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS file_cards (rel_key TEXT PRIMARY KEY, card_text TEXT NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunk_rel_ord ON chunk_data(rel_key, ord)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_images_status ON images(status)")
    conn.commit()


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Add missing columns for schema v3."""
    try:
        conn.execute("ALTER TABLE chunk_data ADD COLUMN ocr_confidence REAL DEFAULT NULL")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute("ALTER TABLE images ADD COLUMN error TEXT")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute("ALTER TABLE images ADD COLUMN note TEXT")
        conn.commit()
    except sqlite3.OperationalError:
        pass


# images table row: id, rel_key, locator, sha256, w, h, kind
_OcrRow = tuple[int, str, str, str, int, int, str]


def _ocr_page_sort_key(row: _OcrRow) -> tuple[int, int]:
    """(page, rowid): a file's images are OCR'd in page order."""
    m = re.search(r"(?:page|slide)\s+(\d+)", row[2])
    return (int(m.group(1)) if m else 0, row[0])


def _ocr_file_queue(conn: sqlite3.Connection) -> list[tuple[str, list[_OcrRow]]]:
    """Pending images grouped by file, ordered by priority (ticket 302).

    Files with zero text chunks first (for them OCR is the only source of
    text), then files with ``pdf_scan_page`` images, then ``pdf_image``/media.
    Ties keep the old rowid order.
    """
    by_file: dict[str, list[_OcrRow]] = {}
    for row in conn.execute(
        "SELECT id, rel_key, locator, sha256, w, h, kind FROM images"
        " WHERE status = 'pending' ORDER BY rowid"
    ):
        by_file.setdefault(row[1], []).append(row)
    queue: list[tuple[tuple[int, int, int], str, list[_OcrRow]]] = []
    for rel_key, rows in by_file.items():
        rows.sort(key=_ocr_page_sort_key)
        n_chunks = conn.execute(
            "SELECT COALESCE(n_chunks, 0) FROM files WHERE rel_key = ?", (rel_key,)
        ).fetchone()[0]
        has_scan_page = any(r[6] == "pdf_scan_page" for r in rows)
        priority = (
            0 if n_chunks == 0 else 1,
            0 if has_scan_page else 1,
            min(r[0] for r in rows),
        )
        queue.append((priority, rel_key, rows))
    queue.sort(key=lambda item: item[0])
    return [(rel_key, rows) for _prio, rel_key, rows in queue]


def _ocr_file_rebuild(
    conn: sqlite3.Connection, rel_key: str | None = None, *, commit: bool = True
) -> None:
    """Post-OCR bookkeeping (ticket 282): for every file that has OCR chunks,
    set ``files.status='ok'``, refresh ``files.n_chunks`` from chunk_data, and
    rebuild the file card over the file's full chunk set (text + OCR).

    With ``rel_key`` set (ticket 302 per-file commit) only that file is
    processed; with ``commit=False`` the caller commits the work atomically
    with the file's chunks and FTS sync.
    """
    from voice_agent.rag.file_cards import (  # noqa: PLC0415
        build_card,
        card_to_json,
    )

    if rel_key is None:
        keys = [
            r[0]
            for r in conn.execute("SELECT DISTINCT rel_key FROM chunk_data WHERE converter = 'ocr'")
        ]
    else:
        keys = [rel_key]

    for key in keys:
        total = conn.execute(
            "SELECT COUNT(*) FROM chunk_data WHERE rel_key = ?", (key,)
        ).fetchone()[0]
        conn.execute(
            "UPDATE files SET status = 'ok', n_chunks = ? WHERE rel_key = ?",
            (total, key),
        )
        kind_row = conn.execute("SELECT kind FROM files WHERE rel_key = ?", (key,)).fetchone()
        kind = str(kind_row[0]) if kind_row and kind_row[0] else "unknown"
        rows = conn.execute(
            "SELECT chunk_id, file_sha256, chunk_sha256, position, page, section,"
            " file_date, source, header, text, fmt, slide, sheet,"
            " canonical_sha256, converter, ocr_confidence FROM chunk_data"
            " WHERE rel_key = ? ORDER BY ord",
            (key,),
        ).fetchall()
        chunks = [
            Chunk(
                id=r[0],
                file_sha256=r[1],
                chunk_sha256=r[2],
                position=r[3],
                page=r[4],
                section=r[5],
                file_date=r[6],
                source=r[7],
                header=r[8],
                text=r[9],
                fmt=r[10],
                slide=r[11],
                sheet=r[12],
                canonical_sha256=r[13],
                converter=r[14] or "",
                ocr_confidence=float(r[15]) if r[15] is not None else None,
            )
            for r in rows
        ]
        try:
            card = build_card(key, chunks, kind=kind)
            conn.execute(
                "INSERT OR REPLACE INTO file_cards VALUES (?, ?)",
                (key, card_to_json(card)),
            )
        except Exception:
            pass
    if commit:
        conn.commit()


def _ocr_file_notes(
    conn: sqlite3.Connection, rel_key: str | None = None, *, commit: bool = True
) -> None:
    """Replace each file's 'N images waiting for OCR' note with 'N images read, M not read'."""
    if rel_key is None:
        keys = [r[0] for r in conn.execute("SELECT DISTINCT rel_key FROM images")]
    else:
        keys = [rel_key]
    for key in keys:
        read_c, other_c = conn.execute(
            "SELECT COALESCE(SUM(status = 'read'), 0), COALESCE(SUM(status != 'read'), 0)"
            " FROM images WHERE rel_key = ?",
            (key,),
        ).fetchone()
        row = conn.execute("SELECT note FROM files WHERE rel_key = ?", (key,)).fetchone()
        old = re.sub(r";?\s*\d+ images (?:waiting for OCR|read, \d+ not read)", "", row[0] or "")
        new = f"{read_c} images read, {other_c} not read"
        conn.execute(
            "UPDATE files SET note = ? WHERE rel_key = ?",
            (f"{old.strip('; ')}; {new}" if old.strip("; ") else new, key),
        )
    if commit:
        conn.commit()


def _commit_ocr_file(conn: sqlite3.Connection, retriever: Any, rel_key: str) -> int:
    """Make one file's finished OCR work durable (ticket 302).

    The file's OCR chunks are already in ``chunk_data`` (uncommitted, page
    ordered). This syncs its FTS5 rows, refreshes ``files.n_chunks``/status
    and the file card, updates the image note, renumbers ``ord`` and commits
    — so a crash later in the phase (or a deadline stop on a later file)
    cannot lose this file's OCR results.
    """
    rows = conn.execute(
        "SELECT chunk_id, file_sha256, chunk_sha256, position, page, section,"
        " file_date, source, header, text, fmt, slide, sheet,"
        " canonical_sha256, converter, ocr_confidence FROM chunk_data"
        " WHERE rel_key = ? AND converter = 'ocr' ORDER BY ord",
        (rel_key,),
    ).fetchall()
    if rows:
        chunks = [
            Chunk(
                id=r[0],
                file_sha256=r[1],
                chunk_sha256=r[2],
                position=r[3],
                page=r[4],
                section=r[5],
                file_date=r[6],
                source=r[7],
                header=r[8],
                text=r[9],
                fmt=r[10],
                slide=r[11],
                sheet=r[12],
                canonical_sha256=r[13],
                converter=r[14] or "",
                ocr_confidence=float(r[15]) if r[15] is not None else None,
            )
            for r in rows
        ]
        retriever.build_streaming(iter(chunks), prune_missing=False)
        _ocr_file_rebuild(conn, rel_key, commit=False)
        conn.execute(
            "UPDATE chunk_data SET ord = x.r FROM ("
            "SELECT chunk_id AS cid, row_number() OVER (ORDER BY ord) - 1 AS r"
            " FROM chunk_data) AS x WHERE chunk_data.chunk_id = x.cid"
        )
    _ocr_file_notes(conn, rel_key, commit=False)
    conn.commit()
    return len(rows)


def _run_ocr_phase(
    conn: sqlite3.Connection,
    src: Path,
    fts_path: Path,
    retriever: Any,
    *,
    ocr_deadline_s: float,
    raw_root: Path,
) -> tuple[int, int, int]:
    """OCR phase-2: process pending images per file, committing each file's
    chunks + FTS5 rows as the file finishes (ticket 302).

    Files are queued by priority: zero-chunk files first, then
    ``pdf_scan_page`` images, then ``pdf_image``/media. When the deadline
    expires the phase stops and the remaining images keep ``status='pending'``
    (not skipped) so the next ``--ocr`` run resumes them.

    Returns (read_count, skipped_count, unread_count).
    """
    pending_count = conn.execute("SELECT COUNT(*) FROM images WHERE status = 'pending'").fetchone()[
        0
    ]
    if pending_count == 0:
        # Born-digital corpus (ticket 359a): nothing to OCR — the phase is a
        # no-op (no engine import, no session, no state writes).
        return 0, 0, 0

    from voice_agent.rag import ocr as ocr_mod  # noqa: PLC0415
    from voice_agent.rag.images import ImageRef  # noqa: PLC0415

    if pending_count and not ocr_mod.backend_with_fallback_available():
        conn.execute(
            "UPDATE images SET status = 'skipped', error = 'no ocr engine' WHERE status = 'pending'"
        )
        conn.commit()
        _ocr_file_notes(conn)
        print(f"ocr: no engine (rapidocr models or tesseract); {pending_count} images not read")
        return 0, pending_count, 0

    start = time.monotonic()
    session = ocr_mod.OcrSession()
    # Ticket 432: vision->local fallback counters are per-run; zero them here
    # so the end-of-phase log line reflects only this phase.
    ocr_mod.reset_vision_fallback_counts()
    # Dedupe state: images committed read/unread by earlier runs (ticket 302:
    # a deadline-resume run must not re-OCR the twin of an image an earlier
    # run already stored) plus images resolved earlier in this phase.
    seen_hashes: dict[str, int] = {
        r[0]: r[1]
        for r in conn.execute("SELECT sha256, id FROM images WHERE status IN ('read', 'unread')")
    }
    deadline_hit = False

    for rel_key, rows in _ocr_file_queue(conn):
        # First ord available for this file's OCR chunks: after everything
        # committed so far (page-ordered, no ties — ticket 282).
        base_row = conn.execute("SELECT COALESCE(MAX(ord), -1) FROM chunk_data").fetchone()
        next_ord = int(base_row[0]) + 1
        for img_id, _rk, locator, sha256, w, h, kind in rows:
            # Deadline: leave the remaining images 'pending' (not skipped) so
            # the next --ocr run resumes them (ticket 302).
            if ocr_deadline_s > 0 and time.monotonic() - start > ocr_deadline_s:
                deadline_hit = True
                break

            # Dedupe
            if sha256 in seen_hashes:
                first = conn.execute(
                    "SELECT status FROM images WHERE id = ?", (seen_hashes[sha256],)
                ).fetchone()
                same = first[0] if first and first[0] in ("read", "unread") else "unread"
                conn.execute(
                    "UPDATE images SET status = ?, note = 'duplicate' WHERE id = ?", (same, img_id)
                )
                continue
            seen_hashes[sha256] = img_id

            ref = ImageRef(
                rel_key=rel_key, locator=locator, kind=kind, w=w, h=h, nbytes=0, sha256=sha256
            )

            try:
                raw = ocr_mod.extract_image_bytes(ref, raw_root)
            except OSError:
                conn.execute(
                    "UPDATE images SET status = 'skipped', error = 'extract failed' WHERE id = ?",
                    (img_id,),
                )
                session.skipped_count += 1
                continue

            result_holder: list[tuple[str, float, str] | None] = [None]

            def _ocr_target(
                _ref: Any = ref,
                _raw: bytes = raw,
                _session: Any = session,
                _kind: str = kind,
                _holder: list[tuple[str, float, str] | None] = result_holder,
            ) -> None:
                max_long = 1280 if _kind == "pdf_scan_page" else 960
                text, conf, note = ocr_mod.ocr_image(_ref, _raw, _session, max_long=max_long)
                _holder[0] = (text, conf, note)

            import threading  # noqa: PLC0415

            t = threading.Thread(target=_ocr_target, daemon=True)
            t.start()
            t.join(timeout=30)
            if t.is_alive():
                conn.execute(
                    "UPDATE images SET status = 'skipped', error = 'ocr timeout' WHERE id = ?",
                    (img_id,),
                )
                session.skipped_count += 1
                continue

            text, conf, note = result_holder[0]  # type: ignore[misc]

            if note.startswith("skipped"):  # too small, solid or unreadable: the engine never ran
                conn.execute(
                    "UPDATE images SET status = 'skipped', error = ? WHERE id = ?", (note, img_id)
                )
                session.skipped_count += 1
                continue

            if text.strip():
                page = None
                m = re.search(r"(?:page|slide)\s+(\d+)", locator)
                if m:
                    page = int(m.group(1))

                file_sha_row = conn.execute(
                    "SELECT sha256 FROM files WHERE rel_key = ?", (rel_key,)
                ).fetchone()
                file_sha_val = file_sha_row[0] if file_sha_row else ""
                file_date_row = conn.execute(
                    "SELECT dates_json FROM files WHERE rel_key = ?", (rel_key,)
                ).fetchone()
                file_date_val = ""
                if file_date_row and file_date_row[0]:
                    try:
                        dates = json.loads(file_date_row[0])
                        file_date_val = dates.get("first", "") if dates else ""
                    except Exception:
                        pass

                chunk_text_list = ocr_mod.chunk_ocr_text(text)
                for i, chunk_text in enumerate(chunk_text_list):
                    cid = f"{rel_key}#ocr-{sha256[:8]}-{i}"
                    c_sha = hashlib.sha256(chunk_text.encode()).hexdigest()

                    conn.execute(
                        "INSERT OR REPLACE INTO chunk_data "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            cid,
                            rel_key,
                            next_ord,
                            file_sha_val,
                            c_sha,
                            0,
                            page,
                            f"{locator} [OCR]",
                            file_date_val,
                            rel_key,
                            "",
                            chunk_text,
                            "ocr",
                            page,
                            None,
                            "",
                            "ocr",
                            conf,
                        ),
                    )
                    next_ord += 1

                conn.execute(
                    "UPDATE images SET status = 'read', note = ? WHERE id = ?",
                    (text[:80], img_id),
                )
            else:
                conn.execute(
                    "UPDATE images SET status = 'unread', note = ? WHERE id = ?",
                    (note or "ocr returned empty", img_id),
                )
                session.unread_count += 1

        if deadline_hit:
            # The in-flight file's work is uncommitted: roll it back so its
            # images stay 'pending' (and its half-written chunks vanish). The
            # files before it are already committed (per-file, ticket 302).
            conn.rollback()
            break
        _commit_ocr_file(conn, retriever, rel_key)

    print(
        f"ocr: {session.read_count} read, {session.skipped_count} skipped,"
        f" {session.unread_count} unread"
    )
    # Ticket 432: one line only when the vision backend fell back this phase.
    fallback_line = ocr_mod.vision_fallback_line()
    if fallback_line:
        print(fallback_line)
    return session.read_count, session.skipped_count, session.unread_count


def _remove_db(out: Path) -> None:
    """Remove the db file, its WAL sidecars, and the FTS5 sibling."""
    bases = [out.name, out.name + ".fts"]
    if sheet_sql.sheet_sql_enabled():
        bases.append(out.name + ".sheets.db")
    for base in bases:
        for suffix in ("", "-wal", "-shm", "-journal"):
            p = out.parent / (base + suffix)
            p.unlink(missing_ok=True)
    (out.parent / (out.name + ".insights.md")).unlink(missing_ok=True)


def _maybe_ingest_insights(
    conn: sqlite3.Connection,
    out: Path,
    retriever: Any,
) -> int:
    """Build and index the corpus-insights virtual document when enabled (ticket 450)."""
    from voice_agent.rag import insights  # noqa: PLC0415

    if not insights.insights_enabled():
        return 0
    try:
        return insights.apply_ingest_insights(conn, out, retriever)
    except Exception as exc:
        print(f"insights: failed ({type(exc).__name__}: {exc}); continuing", file=sys.stderr)
        return 0


def _maybe_ingest_sheet_sql(
    out: Path,
    file_path: Path | None,
    rel_key: str,
    lf: LoadedFile,
) -> None:
    """Populate ``<out>.sheets.db`` for a converted tabular/DOCX file when enabled."""
    if not sheet_sql.sheet_sql_enabled():
        return
    if lf.status != "ok" or file_path is None:
        return
    if file_path.suffix.lower() not in sheet_sql.SQL_TABLE_EXTENSIONS:
        return
    with contextlib.suppress(Exception):
        sheet_sql.ingest_spreadsheet_file(sheet_sql.sheets_db_path(out), file_path, rel_key)


def _init_meta(
    conn: sqlite3.Connection,
    src: Path,
    *,
    complete: bool = False,
    fts_optimized: int = 1,
) -> None:
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    rows = [
        ("schema_version", INGEST_SCHEMA_VERSION),
        ("created_at", now_iso),
        ("src", src.name),
        ("tokenizer", DEFAULT_TOKENIZER),
        ("chunker_version", "1"),
        ("complete", "0" if not complete else "1"),
        ("table_headers", os.environ.get("VOICE_AGENT_RAG_TABLE_HEADERS", "legacy")),
        ("plain_fallback", os.environ.get("VOICE_AGENT_RAG_PLAIN_FALLBACK", "0")),
        ("fts_optimized", str(fts_optimized)),
        ("has_file_cards", "1"),
    ]
    conn.execute("DELETE FROM meta")
    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", rows)
    conn.commit()


def _chunk_generator(
    conn: sqlite3.Connection, page_size: int = 5000
) -> collections.abc.Iterator[Chunk]:
    """Yield Chunk objects from chunk_data in pages, ordered by ord."""
    cursor = conn.execute(
        "SELECT chunk_id, file_sha256, chunk_sha256, position, page, section,"
        " file_date, source, header, text, fmt, slide, sheet,"
        " canonical_sha256, converter, ocr_confidence FROM chunk_data ORDER BY ord"
    )
    while True:
        rows = cursor.fetchmany(page_size)
        if not rows:
            break
        for r in rows:
            ocr_val = None
            if len(r) > 15 and r[15] is not None:
                try:  # noqa: SIM105
                    ocr_val = float(r[15])
                except (ValueError, TypeError):
                    pass
            yield Chunk(
                id=r[0],
                file_sha256=r[1],
                chunk_sha256=r[2],
                position=r[3],
                page=r[4],
                section=r[5],
                file_date=r[6],
                source=r[7],
                header=r[8],
                text=r[9],
                fmt=r[10],
                slide=r[11],
                sheet=r[12],
                canonical_sha256=r[13],
                converter=r[14] or "",
                ocr_confidence=ocr_val,
            )


def _auto_workers() -> int:
    """Compute workers from available RAM: min(3, max(1, (MemAvailable_MB - 800) // 600))."""
    try:
        memavail_kb = 0
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    memavail_kb = int(line.split()[1])
                    break
        memavail_mb = memavail_kb / 1024
        return min(3, max(1, int((memavail_mb - 800) // 600)))
    except (OSError, ValueError):
        return 1


def _check_disk_governor(
    path: Path, *, total_input_bytes: int, force: bool, min_free_mb: int
) -> None:
    """Refuse with exit 3 if free space is below threshold."""
    st = os.statvfs(str(path))
    free_mb = st.f_bavail * st.f_frsize / (1024 * 1024)
    threshold = max(1024, 3 * total_input_bytes / (1024 * 1024))
    if free_mb < threshold and not force:
        print(
            f"error: disk governor: free {free_mb:.0f} MB < required {threshold:.0f} MB"
            f" (use --force to override)",
            file=sys.stderr,
        )
        sys.exit(3)


def _mark_remaining_skipped(
    conn: sqlite3.Connection,
    remaining: list[tuple[Path, str]],
    reason: str,
) -> int:
    """Mark files as skipped in the files table. Returns count marked."""
    count = 0
    for fp, rk in remaining:
        try:
            st = fp.stat()
            conn.execute(
                "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rk,
                    "skipped",
                    reason,
                    "unknown",
                    st.st_size,
                    st.st_mtime_ns,
                    st.st_ctime_ns,
                    "",
                    "",
                    None,
                    "[]",
                    0,
                ),
            )
            count += 1
        except OSError:
            pass
    conn.commit()
    return count


def _image_refs(rel_key: str, lf: Any, chunks: list[Any], fpath: Path | None) -> list[Any]:
    """The images of one parsed file that wait for OCR (read while the file still exists)."""
    if fpath is None or lf.status != "ok":
        return []
    try:
        from voice_agent.rag.images import (  # noqa: PLC0415
            image_file_ref,
            list_pdf_images,
            list_pptx_images,
        )

        if lf.kind == "pptx":
            return list(list_pptx_images(fpath.read_bytes(), rel_key))
        if lf.kind == "pdf":
            page_texts: dict[int, str] = {}
            for c in chunks:
                if c.page is not None:
                    page_texts[c.page] = page_texts.get(c.page, "") + c.text
            return list(
                list_pdf_images(fpath, rel_key, page_texts=page_texts, file_sha256=lf.sha256)
            )
        if lf.kind == "image":
            ref = image_file_ref(fpath, rel_key)
            return [ref] if ref is not None else []
    except Exception:
        pass
    return []


def _write_image_rows(conn: sqlite3.Connection, rel_key: str, refs: list[Any]) -> int:
    """Replace the file's `images` rows (pending OCR); returns how many were written."""
    conn.execute("DELETE FROM images WHERE rel_key = ?", (rel_key,))
    for ir in refs:
        conn.execute(
            "INSERT INTO images (rel_key, locator, sha256, w, h, status, kind)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ir.rel_key, ir.locator, ir.sha256, ir.w, ir.h, "pending", ir.kind),
        )
    conn.commit()
    return len(refs)


def ingest(
    src: Path,
    out: Path,
    *,
    converters: Mapping[str, str] | None = None,
    workers: int | str = "auto",
    worker_mem_mb: int = 0,
    fts_build: str = "stream",
    no_optimize: bool = True,
    deadline_min: float = 0,
    max_file_chunks: int = 50_000,
    min_free_mb: int = 600,
    force: bool = False,
    ocr_run: bool | None = False,
    ocr_deadline_min: float = 15,
) -> IngestReport:
    """Ingest ``src`` folder into sqlite DB at ``out`` and FTS5 sibling ``out.fts``.

    ``ocr_run`` is tri-state (ticket 359a): ``True``/``False`` force the OCR
    phase on/off; ``None`` uses the shipped default (on, unless the
    ``VOICE_AGENT_RAG_OCR`` env opt-out is set). The API default stays
    ``False`` so existing library callers keep today's behaviour; the CLI
    passes ``None`` for the shipped default.

    Returns an :class:`IngestReport` with counts and timing.
    """
    if ocr_run is None:
        ocr_run = ocr_default_on()
    converters_resolved = _resolve_converters(converters)
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    cache = CanonicalCache(src / ".rag_cache" / "canonical", src)

    # Resolve workers
    if workers == "auto":
        resolved_workers: int = _auto_workers()
    else:
        resolved_workers = int(workers)
    if resolved_workers <= 0:
        resolved_workers = 0

    # Handle zip input
    if src.suffix.lower() == ".zip":
        from voice_agent.rag import zipguard, zipingest  # noqa: PLC0415

        # The upload-sized defaults (64 MB total, 1000 members) would refuse a real corpus zip;
        # the disk governor bounds the extraction, the ratio and member guards stay on.
        preflight_err = zipguard.preflight_zip(
            src,
            label="zip",
            scan_xml_members=False,  # each document is guarded again by its own reader
            max_members=200_000,
            max_member_bytes=512 * 1024 * 1024,
            max_total_bytes=64 * 1024 * 1024 * 1024,
        )
        if preflight_err is not None:
            print(f"error: zip preflight failed: {preflight_err}", file=sys.stderr)
            sys.exit(1)

        work_dir = out.parent / (out.name + ".work")
        # A crashed earlier run may have left staged members behind; start clean.
        shutil.rmtree(work_dir, ignore_errors=True)
        work_dir.mkdir(parents=True, exist_ok=True)

        zf = zipfile.ZipFile(src)
        accepted, refused, junk = zipingest.validate_members(
            zf.infolist(),
            work_dir,
            max_members=200_000,  # a corpus zip, not an upload: the disk governor bounds it
            max_total_bytes=64 * 1024**3,
        )

        # Record refused members
        if sheet_sql.sheet_sql_enabled():
            sheet_sql.sheets_db_path(out).unlink(missing_ok=True)
        zip_conn = sqlite3.connect(str(out))
        try:
            zip_conn.execute("PRAGMA journal_mode = WAL")
            _create_schema(zip_conn)
            _migrate_schema(zip_conn)
            _init_meta(zip_conn, src, complete=False, fts_optimized=0 if no_optimize else 1)
            for reason in refused:
                member_name = reason.split(":")[0].strip()
                zip_conn.execute(
                    "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (member_name, "refused", reason, "unknown", 0, 0, 0, "", "", None, "[]", 0),
                )
            zip_conn.commit()
        finally:
            zip_conn.close()

        # Extract, parse, commit per-file with staging limit. Files whose
        # images wait for OCR (ticket 282) are kept on disk in the work dir
        # until after the OCR phase — _run_ocr_phase renders pages straight
        # from the staging dir (raw_root=work_dir) — then the dir is removed.
        all_parsed: list[tuple[str, LoadedFile]] = []
        zip_images: dict[str, list[Any]] = {}
        staged_bytes = 0
        staging_files: list[Path] = []
        keep_for_ocr: set[Path] = set()

        for info, target in accepted:
            # Wait if staging limit exceeded (never evict OCR-kept files)
            if staged_bytes >= 512 * 1024 * 1024 and staging_files:
                for evict_idx, oldest in enumerate(staging_files):
                    if oldest in keep_for_ocr:
                        continue
                    staging_files.pop(evict_idx)
                    if oldest.exists():
                        staged_bytes -= oldest.stat().st_size
                        oldest.unlink()
                    break

            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src_member, target.open("wb") as dst:
                shutil.copyfileobj(src_member, dst)
            staged_bytes += target.stat().st_size
            staging_files.append(target)

            rel_key = info.filename.replace("\\", "/")
            lf = load_file(
                target,
                rel_key,
                converters=converters_resolved,
                canonical_cache=cache,
                prev=None,
                now_iso=now_iso,
            )
            _maybe_ingest_sheet_sql(out, target, rel_key, lf)
            all_parsed.append((rel_key, lf))
            refs = _image_refs(rel_key, lf, lf.chunks, target)
            zip_images[rel_key] = refs
            if refs:
                keep_for_ocr.add(target)
            else:
                # Clean up extracted file after parsing (no pending OCR images)
                size = target.stat().st_size if target.exists() else 0
                target.unlink(missing_ok=True)
                staged_bytes -= size
                if target in staging_files:
                    staging_files.remove(target)

        zf.close()

        # Write parsed results
        conn = sqlite3.connect(str(out))
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            total_ok = 0
            total_failed = 0
            total_chunks = 0
            zip_chunks: list[Chunk] = []  # kept only for the legacy FTS build

            for rel_key, lf in sorted(all_parsed, key=lambda x: x[0]):
                if lf.status != "ok":
                    total_failed += 1
                else:
                    if fts_build != "stream":
                        zip_chunks.extend(lf.chunks)
                    total_ok += 1
                    total_chunks += len(lf.chunks)

                conn.execute(
                    "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        rel_key,
                        lf.status,
                        lf.error,
                        lf.kind,
                        lf.size,
                        lf.mtime_ns,
                        lf.ctime_ns,
                        lf.sha256,
                        lf.canonical_key,
                        lf.note,
                        json.dumps(lf.dates),
                        len(lf.chunks) if lf.status == "ok" else 0,
                    ),
                )

                if zip_images.get(rel_key):
                    n_img = _write_image_rows(conn, rel_key, zip_images[rel_key])
                    conn.execute(
                        "UPDATE files SET note = ? WHERE rel_key = ?",
                        (
                            f"{lf.note}; {n_img} images waiting for OCR"
                            if lf.note
                            else f"{n_img} images waiting for OCR",
                            rel_key,
                        ),
                    )

                if lf.status == "ok":
                    global_ord_offset = total_chunks - len(lf.chunks)
                    for chunk in lf.chunks:
                        conn.execute(
                            "INSERT OR REPLACE INTO chunk_data "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                chunk.id,
                                rel_key,
                                global_ord_offset,
                                chunk.file_sha256,
                                chunk.chunk_sha256,
                                chunk.position,
                                chunk.page,
                                chunk.section,
                                chunk.file_date,
                                chunk.source,
                                chunk.header,
                                chunk.text,
                                chunk.fmt,
                                chunk.slide,
                                chunk.sheet,
                                chunk.canonical_sha256,
                                chunk.converter,
                                None,
                            ),
                        )
                        global_ord_offset += 1

                    # Build and insert file card
                    from voice_agent.rag.file_cards import (  # noqa: PLC0415
                        build_card,
                        card_to_json,
                    )

                    try:
                        card = build_card(rel_key, lf.chunks, kind=lf.kind)
                        conn.execute(
                            "INSERT OR REPLACE INTO file_cards VALUES (?, ?)",
                            (rel_key, card_to_json(card)),
                        )
                    except Exception:
                        pass

                conn.commit()

            # Renumber ord
            conn.execute(
                "UPDATE chunk_data SET ord = x.r FROM ("
                "SELECT chunk_id AS cid, row_number() OVER (ORDER BY ord) - 1 AS r"
                " FROM chunk_data) AS x WHERE chunk_data.chunk_id = x.cid"
            )
            conn.commit()

            # FTS build
            from voice_agent.rag.fts5 import Fts5Retriever  # noqa: PLC0415

            fts_path = out.with_name(out.name + ".fts")
            retriever = Fts5Retriever(db_path=fts_path, root=out.parent)
            if fts_build == "stream":
                retriever.build_streaming(_chunk_generator(conn))
            else:
                retriever.build(zip_chunks)

            # Crash-safety: Phase A + FTS are durable; make the DB usable now so a
            # power cut during the long OCR phase does not force a full rebuild.
            _mark_ocr_state(conn, ocr_run=ocr_run, started=True)
            if ocr_run:
                _run_ocr_phase(
                    conn,
                    src,
                    fts_path,
                    retriever,
                    ocr_deadline_s=ocr_deadline_min * 60,
                    raw_root=work_dir,
                )
                _mark_ocr_state(conn, ocr_run=True, started=False)

            total_chunks += _maybe_ingest_insights(conn, out, retriever)
            retriever.close()

            # The staged members are only needed for the OCR phase; drop the dir.
            shutil.rmtree(work_dir, ignore_errors=True)

            fts_opt_val = 0 if no_optimize else 1
            _update_meta(conn, src, complete=True, fts_optimized=fts_opt_val)
        finally:
            conn.close()

        peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        return IngestReport(
            files_total=total_ok + total_failed,
            ok=total_ok,
            failed=total_failed,
            chunks=total_chunks,
            reused=0,
            seconds=0.0,
            skipped=len(refused),
            peak_rss_mb=round(peak_rss, 1),
        )

    # Folder source path
    existing_meta: _MetaInfo | None = None
    existing_files: dict[str, Any] | None = None
    rebuild = True
    if out.exists():
        existing_meta, existing_files = _load_manifest(out)
        if existing_meta is not None:
            old_complete = existing_meta.complete
            if old_complete == "1":
                old_sv = existing_meta.schema_version
                old_tok = existing_meta.tokenizer
                if old_sv == INGEST_SCHEMA_VERSION and old_tok == DEFAULT_TOKENIZER:
                    cur_th = os.environ.get("VOICE_AGENT_RAG_TABLE_HEADERS", "legacy")
                    cur_pf = os.environ.get("VOICE_AGENT_RAG_PLAIN_FALLBACK", "0")
                    if (
                        existing_meta.table_headers == cur_th
                        and existing_meta.plain_fallback == cur_pf
                    ):
                        rebuild = False
            if rebuild:
                _remove_db(out)
        else:
            _remove_db(out)

    # Disk governor preflight
    total_input_bytes = sum(f.stat().st_size for f in src.iterdir() if f.is_file())
    _check_disk_governor(
        out.parent,
        total_input_bytes=total_input_bytes,
        force=force,
        min_free_mb=min_free_mb,
    )

    start = time.monotonic()
    deadline = start + deadline_min * 60 if deadline_min > 0 else 0.0
    conn = sqlite3.connect(str(out))
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        _create_schema(conn)
        _migrate_schema(conn)

        if rebuild or existing_meta is None:
            _init_meta(conn, src, complete=False, fts_optimized=0 if no_optimize else 1)
            existing_files = None
        else:
            conn.execute("UPDATE meta SET value = '0' WHERE key = 'complete'")
            conn.commit()

        files, _ = _walk_folder(src)
        # Generic junk (dotfiles, office temp files, __MACOSX, Thumbs.db,
        # .DS_Store, desktop.ini, zero-byte files) is never recorded at all, even
        # when the extension happens to be supported (desktop.ini is a .ini).
        scanned: list[Path] = []
        for file_path in files:
            try:
                size = file_path.stat().st_size
            except OSError:
                continue
            if _is_junk(file_path.relative_to(src).as_posix(), size):
                continue
            scanned.append(file_path)
        pf_on = plain_fallback_enabled()
        supported = [
            f
            for f in scanned
            if f.suffix.lower() in SUPPORTED_EXTENSIONS or (pf_on and looks_like_text(f))
        ]
        seen_keys: set[str] = set()

        # Collect rel_keys
        file_list: list[tuple[Path, str]] = []
        for file_path in supported:
            rel_key = file_path.relative_to(src).as_posix()
            seen_keys.add(rel_key)
            file_list.append((file_path, rel_key))

        # Unsupported files: recorded once so the agent can say "I couldn't
        # read that file"; they never produce chunks.
        unsupported_list: list[tuple[str, str, int, int, int]] = []
        for file_path in scanned:
            if file_path in supported:
                continue
            rel_key = file_path.relative_to(src).as_posix()
            try:
                st = file_path.stat()
            except OSError:
                continue
            seen_keys.add(rel_key)
            unsupported_list.append(
                (rel_key, file_path.suffix.lower(), st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            )
        for rel_key, ext, size, mtime_ns, ctime_ns in unsupported_list:
            conn.execute(
                "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rel_key,
                    "unsupported",
                    f"unsupported file extension: {ext or '(none)'}",
                    _normalize_format(ext) or "unknown",
                    size,
                    mtime_ns,
                    ctime_ns,
                    "",
                    "",
                    ext or "(none)",
                    "[]",
                    0,
                ),
            )
        conn.commit()

        # Separate unchanged files from files needing parsing
        parse_list: list[tuple[Path, str]] = []
        global_ord = 0
        total_ok = 0
        total_failed = 0
        total_reused = 0
        all_chunks: list[Chunk] = []  # kept only for the legacy FTS build
        keep_chunks = fts_build != "stream"
        n_chunks = 0

        for file_path, rel_key in file_list:
            old = existing_files.get(rel_key) if existing_files else None
            unchanged = False
            if old is not None and old["status"] == "ok":
                try:
                    st = file_path.stat()
                    unchanged = (
                        int(old["size"]) == st.st_size
                        and int(old["mtime_ns"]) == st.st_mtime_ns
                        and int(old["ctime_ns"]) == st.st_ctime_ns
                    )
                except OSError:
                    pass

            if unchanged:
                rows = conn.execute(
                    "SELECT chunk_id, file_sha256, chunk_sha256, position, page, section,"
                    " file_date, source, header, text, fmt, slide, sheet,"
                    " canonical_sha256, converter, ocr_confidence FROM chunk_data WHERE rel_key = ?"
                    " ORDER BY ord",
                    (rel_key,),
                ).fetchall()
                chunks = [
                    Chunk(
                        id=r[0],
                        file_sha256=r[1],
                        chunk_sha256=r[2],
                        position=r[3],
                        page=r[4],
                        section=r[5],
                        file_date=r[6],
                        source=r[7],
                        header=r[8],
                        text=r[9],
                        fmt=r[10],
                        slide=r[11],
                        sheet=r[12],
                        canonical_sha256=r[13],
                        converter=r[14] or "",
                        ocr_confidence=float(r[15]) if r[15] is not None else None,
                    )
                    for r in rows
                ]
                conn.execute("DELETE FROM chunk_data WHERE rel_key = ?", (rel_key,))
                for chunk in chunks:
                    conn.execute(
                        "INSERT INTO chunk_data VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            chunk.id,
                            rel_key,
                            global_ord,
                            chunk.file_sha256,
                            chunk.chunk_sha256,
                            chunk.position,
                            chunk.page,
                            chunk.section,
                            chunk.file_date,
                            chunk.source,
                            chunk.header,
                            chunk.text,
                            chunk.fmt,
                            chunk.slide,
                            chunk.sheet,
                            chunk.canonical_sha256,
                            chunk.converter,
                            # keep OCR chunks' confidence on incremental reuse
                            # (ticket 302; was zeroed here before)
                            chunk.ocr_confidence,
                        ),
                    )
                    global_ord += 1
                n_chunks += len(chunks)
                if keep_chunks:
                    all_chunks.extend(chunks)
                total_reused += len(chunks)
                total_ok += 1

                # Build and insert file card for unchanged file
                from voice_agent.rag.file_cards import (  # noqa: PLC0415
                    build_card,
                    card_to_json,
                )

                assert old is not None  # unchanged is only True when old exists
                file_kind: str = old["kind"]
                try:
                    card = build_card(rel_key, chunks, kind=file_kind)
                    conn.execute(
                        "INSERT OR REPLACE INTO file_cards VALUES (?, ?)",
                        (rel_key, card_to_json(card)),
                    )
                except Exception:
                    pass

                if (
                    sheet_sql.sheet_sql_enabled()
                    and file_path.suffix.lower() in sheet_sql.SQL_TABLE_EXTENSIONS
                    and not sheet_sql.has_file_tables(sheet_sql.sheets_db_path(out), rel_key)
                ):
                    with contextlib.suppress(Exception):
                        sheet_sql.ingest_spreadsheet_file(
                            sheet_sql.sheets_db_path(out), file_path, rel_key
                        )

                conn.commit()
            else:
                parse_list.append((file_path, rel_key))

        # Governor state
        governor_stopped = False
        total_skipped = 0

        # Governor-aware dispatch
        if parse_list:
            from voice_agent.rag.ingest_workers import supervisor_parse  # noqa: PLC0415

            def _governor_check(_in_flight: int) -> bool:
                nonlocal governor_stopped
                if governor_stopped:
                    return True
                # Time governor
                if deadline > 0 and time.monotonic() >= deadline:
                    governor_stopped = True
                    return True
                # Disk governor
                st = os.statvfs(str(out.parent))
                free_mb = st.f_bavail * st.f_frsize / (1024 * 1024)
                if free_mb < min_free_mb:
                    governor_stopped = True
                    return True
                return False

            parsed_map: dict[str, LoadedFile] = {}
            if resolved_workers > 0:
                results = supervisor_parse(
                    parse_list,
                    converters_resolved,
                    str(cache.directory) if cache.directory else "",
                    src,
                    workers=resolved_workers,
                    worker_mem_mb=worker_mem_mb,
                    window_check=_governor_check,
                )
                parsed_map = {rk: lf for rk, lf in results}
            else:
                for file_path, rel_key in parse_list:
                    if _governor_check(0):
                        break
                    lf = load_file(
                        file_path,
                        rel_key,
                        converters=converters_resolved,
                        canonical_cache=cache,
                        prev=None,
                        now_iso=now_iso,
                    )
                    parsed_map[rel_key] = lf

            # Mark remaining unparsed files as skipped
            parsed_rels = set()
            for _fp, rk in parse_list:
                if rk in parsed_map or not governor_stopped:
                    parsed_rels.add(rk)

            remaining = [(fp, rk) for fp, rk in parse_list if rk not in parsed_rels]
            if remaining:
                timed = deadline > 0 and time.monotonic() >= deadline
                reason = "time governor" if timed else "disk governor"
                total_skipped = _mark_remaining_skipped(conn, remaining, reason)

            # Write parsed results to DB in sorted rel_key order
            rel_key_to_path: dict[str, Path] = {rk: fp for fp, rk in file_list}
            parse_rels = [(rk, parsed_map[rk]) for rk in parsed_rels if rk in parsed_map]
            parse_rels.sort(key=lambda item: item[0])
            for rel_key, lf in parse_rels:
                if lf.status != "ok":
                    total_failed += 1
                    conn.execute(
                        "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            rel_key,
                            lf.status,
                            lf.error,
                            lf.kind,
                            lf.size,
                            lf.mtime_ns,
                            lf.ctime_ns,
                            lf.sha256,
                            lf.canonical_key,
                            lf.note,
                            json.dumps(lf.dates),
                            0,
                        ),
                    )
                    conn.commit()
                    continue

                # Bounded per-file chunks
                chunks = lf.chunks[:max_file_chunks]
                note = lf.note
                if len(lf.chunks) > max_file_chunks:
                    n_orig = len(lf.chunks)
                    note = (note or "") + f" [truncated: {n_orig} -> {max_file_chunks} chunks]"

                for chunk in chunks:
                    n_chunks += 1
                    if keep_chunks:
                        all_chunks.append(chunk)
                    conn.execute(
                        "INSERT OR REPLACE INTO chunk_data "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            chunk.id,
                            rel_key,
                            global_ord,
                            chunk.file_sha256,
                            chunk.chunk_sha256,
                            chunk.position,
                            chunk.page,
                            chunk.section,
                            chunk.file_date,
                            chunk.source,
                            chunk.header,
                            chunk.text,
                            chunk.fmt,
                            chunk.slide,
                            chunk.sheet,
                            chunk.canonical_sha256,
                            chunk.converter,
                            None,
                        ),
                    )
                    global_ord += 1
                total_ok += 1

                # Build and insert file card
                from voice_agent.rag.file_cards import (  # noqa: PLC0415
                    build_card,
                    card_to_json,
                )

                try:
                    card = build_card(rel_key, chunks, kind=lf.kind)
                    conn.execute(
                        "INSERT OR REPLACE INTO file_cards VALUES (?, ?)",
                        (rel_key, card_to_json(card)),
                    )
                except Exception:
                    pass

                _maybe_ingest_sheet_sql(out, rel_key_to_path.get(rel_key), rel_key, lf)

                refs = _image_refs(rel_key, lf, chunks, rel_key_to_path.get(rel_key))
                n_image_rows = _write_image_rows(conn, rel_key, refs)

                # Build file note with image count
                if n_image_rows > 0:
                    img_note = f"{n_image_rows} images waiting for OCR"
                    note = f"{note}; {img_note}" if note else img_note

                conn.execute(
                    "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        rel_key,
                        lf.status,
                        None,
                        lf.kind,
                        lf.size,
                        lf.mtime_ns,
                        lf.ctime_ns,
                        lf.sha256,
                        lf.canonical_key,
                        note,
                        json.dumps(lf.dates),
                        len(chunks),
                    ),
                )
                conn.commit()

        if existing_files:
            for old_key in existing_files:
                if old_key not in seen_keys:
                    conn.execute("DELETE FROM chunk_data WHERE rel_key = ?", (old_key,))
                    conn.execute("DELETE FROM images WHERE rel_key = ?", (old_key,))
                    conn.execute("DELETE FROM files WHERE rel_key = ?", (old_key,))
                    if sheet_sql.sheet_sql_enabled():
                        with contextlib.suppress(Exception):
                            sheet_sql.remove_file_tables(sheet_sql.sheets_db_path(out), old_key)
        # Clear derived insight rows so incremental rebuilds regenerate them cleanly.
        conn.execute("DELETE FROM chunk_data WHERE rel_key = ?", ("insights/corpus-insights.md",))
        conn.execute("DELETE FROM file_cards WHERE rel_key = ?", ("insights/corpus-insights.md",))
        conn.commit()

        # Renumber ord 0..N-1 in (rel_key, ord) order. This both fills gaps
        # left by removed files and normalizes the global sequence: the main
        # loop writes unchanged-file blocks in walk order and freshly parsed
        # files in sorted order, so the raw run-order interleaving differs
        # between a cold and a warm pass. Ordering by (rel_key, ord) makes the
        # final chunk order a pure function of the corpus content — cold and
        # warm re-ingests then produce identical chunk_data (the gate's warm
        # re-ingest check). Within a file the per-file ord order (page/chunk
        # order, OCR chunks page-ordered per ticket 282) is preserved.
        conn.execute(
            "UPDATE chunk_data SET ord = x.r FROM ("
            "SELECT chunk_id AS cid, row_number() OVER (ORDER BY rel_key, ord) - 1 AS r"
            " FROM chunk_data) AS x WHERE chunk_data.chunk_id = x.cid"
        )
        conn.commit()

        # Build FTS5
        from voice_agent.rag.fts5 import Fts5Retriever  # noqa: PLC0415

        fts_path = out.with_name(out.name + ".fts")
        retriever = Fts5Retriever(db_path=fts_path, root=out.parent)
        if fts_build == "stream":
            retriever.build_streaming(_chunk_generator(conn))
        else:
            retriever.build(all_chunks)

        # Crash-safety: Phase A + FTS are durable; make the DB usable now so a
        # power cut during the long OCR phase does not force a full rebuild.
        # Pending images survive and the next run resumes them (no wipe).
        _mark_ocr_state(conn, ocr_run=ocr_run, started=True)
        # OCR phase-2
        if ocr_run:
            ocr_read, _ocr_skipped, _ocr_unread = _run_ocr_phase(
                conn,
                src,
                fts_path,
                retriever,
                ocr_deadline_s=ocr_deadline_min * 60,
                raw_root=src,
            )
            _mark_ocr_state(conn, ocr_run=True, started=False)
            if ocr_read > 0:
                # OCR chunks were appended after all Phase-A rows (MAX(ord)+1,
                # ticket 282); fold them back into their file blocks so the
                # final (rel_key, ord) sequence matches a cold run in which the
                # same images were OCR'd in the same phase.
                conn.execute(
                    "UPDATE chunk_data SET ord = x.r FROM ("
                    "SELECT chunk_id AS cid, row_number() OVER (ORDER BY rel_key, ord) - 1 AS r"
                    " FROM chunk_data) AS x WHERE chunk_data.chunk_id = x.cid"
                )
                conn.commit()

        n_chunks += _maybe_ingest_insights(conn, out, retriever)
        retriever.close()

        fts_opt_val = 0 if no_optimize else 1
        _update_meta(conn, src, complete=True, fts_optimized=fts_opt_val)
    finally:
        conn.close()

    elapsed = time.monotonic() - start
    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    return IngestReport(
        files_total=len(file_list),
        ok=total_ok,
        failed=total_failed,
        chunks=n_chunks,
        reused=total_reused,
        seconds=round(elapsed, 3),
        skipped=total_skipped,
        peak_rss_mb=round(peak_rss, 1),
    )


def _load_manifest(out: Path) -> tuple[_MetaInfo | None, dict[str, Any] | None]:
    """Return ``(meta, files)`` where files is keyed by rel_key only."""
    try:
        conn = sqlite3.connect(str(out))
        try:
            tables = {
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "meta" not in tables or "files" not in tables:
                return None, None

            meta_rows = conn.execute("SELECT key, value FROM meta").fetchall()
            meta_dict = {str(r[0]): str(r[1]) for r in meta_rows}

            rows = conn.execute(
                "SELECT rel_key, status, error, kind, size, mtime_ns, ctime_ns,"
                " sha256, canonical_key, note, dates_json, n_chunks FROM files"
            ).fetchall()
            files: dict[str, Any] = {}
            for row in rows:
                files[str(row[0])] = {
                    "rel_key": str(row[0]),
                    "status": str(row[1]),
                    "error": row[2],
                    "kind": str(row[3]),
                    "size": str(row[4]),
                    "mtime_ns": str(row[5]),
                    "ctime_ns": str(row[6]),
                    "sha256": str(row[7]),
                    "canonical_key": row[8],
                    "note": row[9],
                    "dates_json": row[10],
                    "n_chunks": str(row[11]),
                }

            meta = _MetaInfo(
                complete=meta_dict.get("complete", ""),
                schema_version=meta_dict.get("schema_version", ""),
                tokenizer=meta_dict.get("tokenizer", ""),
                table_headers=meta_dict.get("table_headers", "legacy"),
                plain_fallback=meta_dict.get("plain_fallback", "0"),
                ocr_complete=meta_dict.get("ocr_complete", ""),
            )
            return meta, files
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return None, None


def _update_meta(
    conn: sqlite3.Connection, src: Path, *, complete: bool, fts_optimized: int = 1
) -> None:
    complete_val = "1" if complete else "0"
    conn.execute("UPDATE meta SET value = ? WHERE key = 'complete'", (complete_val,))
    conn.execute("UPDATE meta SET value = ? WHERE key = 'fts_optimized'", (str(fts_optimized),))
    conn.commit()


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Upsert one meta row; used to make the DB durable before the long OCR phase."""
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
    conn.commit()


def _mark_ocr_state(conn: sqlite3.Connection, *, ocr_run: bool, started: bool) -> None:
    """Crash-safety meta around the OCR phase (additive; old readers ignore it).

    ``started=True``: Phase A + FTS are done — mark the DB usable
    (``complete='1'``) and, if OCR was requested, flag pending OCR work
    (``ocr_complete='0'`` while images are still pending). A power cut during
    OCR then leaves a usable, resumable DB instead of one the next run
    deletes. ``started=False``: the OCR phase finished — ``ocr_complete='0'``
    while images are still pending (its deadline may have left them, ticket
    302), ``'1'`` when none remain.
    """
    _set_meta(conn, "complete", "1")
    if not ocr_run:
        return
    pending = conn.execute("SELECT COUNT(*) FROM images WHERE status = 'pending'").fetchone()[0]
    _set_meta(conn, "ocr_complete", "0" if pending else "1")


def main(argv: list[str] | None = None) -> int:
    """CLI entry-point: ``python -m voice_agent.rag.ingest SRC --out DB``."""
    parser = argparse.ArgumentParser(
        prog="voice_agent.rag.ingest",
        description="Ingest a source folder into a sqlite DB (DB) + FTS5 sibling (DB.fts)",
    )
    parser.add_argument("src", help="Source folder or .zip to index")
    parser.add_argument(
        "--out",
        default="index.db",
        help="Output sqlite DB path; FTS5 index goes to <path>.fts (default: index.db)",
    )
    parser.add_argument(
        "--workers",
        default="auto",
        help=(
            'Worker count: "auto" = min(3, max(1, (MemAvail_MB-800)//600)),'
            " 0=in-process (default: auto)"
        ),
    )
    parser.add_argument(
        "--worker-mem-mb",
        type=int,
        default=0,
        help=(
            "Per-worker address-space limit in MiB (0=unlimited). numpy and the PDF libraries "
            "map far more address space than they use: a small value fails files."
        ),
    )
    parser.add_argument(
        "--fts-build",
        choices=["stream", "legacy"],
        default="stream",
        help="FTS build mode (default: stream)",
    )
    parser.add_argument(
        "--no-optimize",
        action="store_true",
        default=True,
        help="Skip FTS5 optimize (default: on)",
    )
    parser.add_argument(
        "--deadline-min",
        type=float,
        default=0,
        help="Stop dispatching after M minutes (0=none, default: 0)",
    )
    parser.add_argument(
        "--max-file-chunks",
        type=int,
        default=50_000,
        help="Per-file chunk cap (default: 50000)",
    )
    parser.add_argument(
        "--min-free-mb",
        type=int,
        default=600,
        help="Stop dispatching when free disk < N MB (default: 600)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Override disk governor preflight",
    )
    parser.add_argument(
        "--file-timeout-s",
        type=int,
        default=300,
        help="Per-file wall-clock timeout in seconds (default: 300)",
    )
    parser.add_argument(
        "--ocr",
        action="store_true",
        default=False,
        help="Run OCR on pending images after ingest (explicit on; the shipped "
        "default is already on unless VOICE_AGENT_RAG_OCR=0)",
    )
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        default=False,
        help="Skip the OCR phase (opt out of the shipped default; equivalent to "
        "env VOICE_AGENT_RAG_OCR=0)",
    )
    parser.add_argument(
        "--ocr-deadline-min",
        type=int,
        default=15,
        help="OCR time budget in minutes (default: 15)",
    )
    args = parser.parse_args(argv)

    if args.ocr and args.no_ocr:
        parser.error("--ocr and --no-ocr are mutually exclusive")
    # Ticket 359a: shipped default is OCR-on; resolve via the env opt-out.
    ocr_run: bool | None = False if args.no_ocr else (True if args.ocr else None)

    # Resolve workers
    workers_val = "auto" if args.workers == "auto" else int(args.workers)

    src = Path(args.src)
    if not src.exists():
        print(f"error: source does not exist: {src}", file=sys.stderr)
        return 2

    report = ingest(
        src,
        Path(args.out),
        workers=workers_val,
        worker_mem_mb=args.worker_mem_mb,
        fts_build=args.fts_build,
        no_optimize=args.no_optimize,
        deadline_min=args.deadline_min,
        max_file_chunks=args.max_file_chunks,
        min_free_mb=args.min_free_mb,
        force=args.force,
        ocr_run=ocr_run,
        ocr_deadline_min=args.ocr_deadline_min,
    )
    print(
        f"ingest: {report.files_total} files, {report.ok} ok, {report.failed} failed,"
        f" {report.skipped} skipped (disk/time), {report.chunks} chunks,"
        f" {report.peak_rss_mb:.0f} MB RSS, {report.seconds:.1f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
