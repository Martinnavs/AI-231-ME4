"""Report OCR image status and counts from a corpus SQLite DB in read-only mode."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

IMAGE_STATUSES = ("read", "pending", "skipped", "unread")


def resolve_db_path(target: str | Path) -> Path:
    """Resolve an output directory or direct `.db` path to a `corpus.db` path."""
    path = Path(target).expanduser()
    if path.is_dir() or (path.suffix != ".db" and not path.is_file()):
        return path / "corpus.db"
    return path


def read_ocr_status(db_path: Path) -> dict[str, Any]:
    """Read image OCR counts, file count, and OCR metadata from `db_path` read-only."""
    resolved = db_path.resolve()
    uri = resolved.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        conn.execute("PRAGMA query_only = ON")
        counts: dict[str, int] = {status: 0 for status in IMAGE_STATUSES}
        other_total = 0
        for status, count in conn.execute("SELECT status, COUNT(*) FROM images GROUP BY status"):
            key = str(status or "")
            n = int(count or 0)
            if key in counts:
                counts[key] = n
            else:
                other_total += n
        files_count = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] or 0)
        meta: dict[str, str] = {}
        for key, value in conn.execute(
            "SELECT key, value FROM meta"
            " WHERE key IN ('complete', 'ocr_complete', 'schema_version')"
        ):
            meta[str(key)] = str(value)
    finally:
        conn.close()

    total = sum(counts.values()) + other_total
    return {
        "db": str(resolved),
        "files": files_count,
        "read": counts["read"],
        "pending": counts["pending"],
        "skipped": counts["skipped"],
        "unread": counts["unread"],
        "total": total,
        "ocr_complete": meta.get("ocr_complete", ""),
        "complete": meta.get("complete", ""),
        "schema_version": meta.get("schema_version", ""),
    }


def format_status_text(summary: dict[str, Any]) -> str:
    """Format an OCR status summary dictionary for human-readable terminal output."""
    ocr_done = summary["ocr_complete"] or "unknown"
    return "\n".join(
        [
            f"DB: {summary['db']}",
            f"Files: {summary['files']}",
            (
                "Images: "
                f"total={summary['total']} "
                f"read={summary['read']} "
                f"pending={summary['pending']} "
                f"skipped={summary['skipped']} "
                f"unread={summary['unread']}"
            ),
            f"OCR complete: {ocr_done}",
        ]
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for `ocr_status.py`."""
    parser = argparse.ArgumentParser(
        prog="ocr_status.py",
        description="Inspect OCR image progress in an ME4 corpus.db (read-only).",
    )
    parser.add_argument("target", help="Output directory containing corpus.db or direct .db path")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `scripts/ocr_status.py`."""
    args = build_parser().parse_args(argv)
    db_path = resolve_db_path(args.target)
    if not db_path.is_file():
        print(f"error: corpus DB not found: {db_path}", file=sys.stderr)
        return 2
    try:
        summary = read_ocr_status(db_path)
    except sqlite3.Error as exc:
        print(f"error: failed to read {db_path}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_status_text(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
