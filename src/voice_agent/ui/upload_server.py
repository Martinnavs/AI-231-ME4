"""Lightweight LAN Upload UI HTTP server (ticket 441, stdlib only)."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import socket
import sqlite3
import stat
import threading
import uuid
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from urllib.parse import quote, unquote, urlsplit

from voice_agent.rag import vision_ocr, zipguard, zipingest

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8780
DEFAULT_WORKSPACE = "~/me4-workspace"
DEFAULT_MAX_MB = 200
DEFAULT_OUTBOX_PORT = 8765
DEFAULT_OCR_MODE = "auto"
DEFAULT_VISION_MAX_USD = 0.10

VALID_OCR_MODES = frozenset({"auto", "local", "vision"})
CORPUS_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_BOUNDARY_RE = re.compile(r';\s*boundary=(?:"([^"]+)"|([^;\s]+))', re.IGNORECASE)
_DISP_NAME_RE = re.compile(r';\s*name=(?:"([^"]*)"|([^;\s"]+))', re.IGNORECASE)
_DISP_FILENAME_QUOTED_RE = re.compile(r';\s*filename="([^"]*)"', re.IGNORECASE)
_DISP_FILENAME_UNQUOTED_RE = re.compile(r';\s*filename=([^;\s"]+)', re.IGNORECASE)
_DISP_FILENAME_STAR_RE = re.compile(r";\s*filename\*\s*=\s*(?:utf-8'')?([^;\s]+)", re.IGNORECASE)

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML_PATH = STATIC_DIR / "index.html"

_INGEST_ENV_LOCK = threading.Lock()
_CHUNK_BYTES = 65536
_ENCRYPTED_FLAG = 0x1
_PROVENANCE_COLS = (
    "ocr_backend",
    "backend",
    "ocr_provenance",
    "provenance",
    "ocr_engine",
    "engine",
)


class IngestFn(Protocol):
    """Callable signature for corpus ingest implementations."""

    def __call__(
        self,
        src_path: Path,
        db_path: Path,
        *,
        ocr_mode: str,
        vision_max_usd: float,
    ) -> Any: ...


@dataclass
class _JobRecord:
    job_id: str
    corpus: str
    requested_ocr: str
    src_path: Path
    db_path: Path
    vision_max_usd: float
    files_total_hint: int
    status: str = "running"
    errors: list[str] = field(default_factory=list)
    ingest_result: Any = None


@dataclass
class _ServerState:
    workspace: Path
    max_mb: int
    max_bytes: int
    outbox_url: str
    ingest_fn: IngestFn
    key_present_fn: Callable[[], bool]
    index_bytes: bytes
    jobs: dict[str, _JobRecord] = field(default_factory=dict)
    jobs_lock: threading.Lock = field(default_factory=threading.Lock)
    ingest_lock: threading.Lock = field(default_factory=threading.Lock)


class UploadHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server with clean socket reuse and daemon worker threads."""

    allow_reuse_address = True
    daemon_threads = True


def _local_lan_ip() -> str:
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("10.255.255.255", 1))
        ip = str(sock.getsockname()[0])
        if ip and not ip.startswith("127.") and ip != "0.0.0.0":
            return ip
    with contextlib.suppress(OSError):
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = str(info[4][0])
            if addr and not addr.startswith("127.") and addr != "0.0.0.0":
                return addr
    return "127.0.0.1"


def _resolve_workspace(workspace: Path | str | None) -> Path:
    raw = str(workspace) if workspace is not None else os.environ.get("UI_WORKSPACE", "").strip()
    target = Path(raw or DEFAULT_WORKSPACE).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def _resolve_max_mb(max_mb: int | None) -> int:
    if max_mb is not None:
        if max_mb <= 0:
            raise ValueError("max_mb must be a positive integer")
        return max_mb
    raw = os.environ.get("UI_MAX_MB", "").strip()
    if not raw:
        return DEFAULT_MAX_MB
    try:
        parsed = int(raw)
    except ValueError:
        return DEFAULT_MAX_MB
    return parsed if parsed > 0 else DEFAULT_MAX_MB


def _resolve_outbox_port(outbox_port: int | None = None) -> int:
    if outbox_port is not None:
        if outbox_port <= 0 or outbox_port > 65535:
            raise ValueError("outbox_port must be between 1 and 65535")
        return outbox_port
    raw = os.environ.get("OUTBOX_PORT", "").strip()
    if not raw:
        return DEFAULT_OUTBOX_PORT
    try:
        parsed = int(raw)
    except ValueError:
        return DEFAULT_OUTBOX_PORT
    return parsed if 1 <= parsed <= 65535 else DEFAULT_OUTBOX_PORT


def _resolve_outbox_url(outbox_url: str | None, outbox_port: int | None = None) -> str:
    if outbox_url is not None and outbox_url.strip():
        return outbox_url.strip()
    port = _resolve_outbox_port(outbox_port)
    return f"http://{_local_lan_ip()}:{port}/"


def default_ingest_fn(
    src_path: Path,
    db_path: Path,
    *,
    ocr_mode: str,
    vision_max_usd: float,
) -> Any:
    """Run ``voice_agent.rag.ingest.ingest`` with temporary OCR env overrides."""
    with _INGEST_ENV_LOCK:
        prev_backend = os.environ.get("OCR_BACKEND")
        prev_cap = os.environ.get("VISION_OCR_MAX_USD")
        try:
            os.environ["OCR_BACKEND"] = ocr_mode
            if ocr_mode in ("vision", "auto"):
                os.environ["VISION_OCR_MAX_USD"] = f"{vision_max_usd:.4f}"
            from voice_agent.rag.ingest import ingest  # noqa: PLC0415

            return ingest(src_path, db_path, ocr_run=True)
        finally:
            if prev_backend is None:
                os.environ.pop("OCR_BACKEND", None)
            else:
                os.environ["OCR_BACKEND"] = prev_backend
            if prev_cap is None:
                os.environ.pop("VISION_OCR_MAX_USD", None)
            else:
                os.environ["VISION_OCR_MAX_USD"] = prev_cap


def _is_unsafe_path(raw_target: str) -> bool:
    path_part = urlsplit(raw_target).path
    decoded = unquote(path_part)
    decoded_twice = unquote(decoded)
    for candidate in (raw_target, path_part, decoded, decoded_twice):
        if "\x00" in candidate or "\\" in candidate:
            return True
        if ".." in candidate.split("/"):
            return True
    return False


def _parse_multipart(
    content_type: str, body: bytes
) -> tuple[dict[str, str], list[tuple[str, bytes]]]:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type != "multipart/form-data":
        raise ValueError("Content-Type must be multipart/form-data")
    match = _BOUNDARY_RE.search(content_type)
    if match is None:
        raise ValueError("missing multipart boundary")
    boundary = (match.group(1) or match.group(2) or "").strip()
    if not boundary:
        raise ValueError("empty multipart boundary")

    delimiter = b"--" + boundary.encode("latin-1")
    start = body.find(delimiter)
    if start == -1:
        raise ValueError("missing multipart start boundary")

    fields: dict[str, str] = {}
    files: list[tuple[str, bytes]] = []
    pos = start + len(delimiter)

    while pos < len(body):
        if body[pos : pos + 2] == b"--":
            break
        if body[pos : pos + 2] == b"\r\n":
            pos += 2
        elif body[pos : pos + 1] == b"\n":
            pos += 1
        else:
            raise ValueError("malformed multipart boundary delimiter")

        crlf_hdr = body.find(b"\r\n\r\n", pos)
        lf_hdr = body.find(b"\n\n", pos)
        if crlf_hdr != -1 and (lf_hdr == -1 or crlf_hdr <= lf_hdr):
            hdr_end = crlf_hdr
            data_start = hdr_end + 4
        elif lf_hdr != -1:
            hdr_end = lf_hdr
            data_start = hdr_end + 2
        else:
            raise ValueError("malformed multipart part headers")

        raw_headers = body[pos:hdr_end].decode("utf-8", errors="replace")

        search_pos = data_start
        part_data: bytes | None = None
        while True:
            idx = body.find(delimiter, search_pos)
            if idx == -1:
                raise ValueError("unterminated multipart part")
            if idx >= 2 and body[idx - 2 : idx] == b"\r\n":
                end_data = idx - 2
            elif idx >= 1 and body[idx - 1 : idx] == b"\n":
                end_data = idx - 1
            else:
                search_pos = idx + len(delimiter)
                continue
            after = body[idx + len(delimiter) : idx + len(delimiter) + 2]
            if after.startswith((b"\r\n", b"\n", b"--")):
                part_data = body[data_start:end_data]
                pos = idx + len(delimiter)
                break
            search_pos = idx + len(delimiter)

        assert part_data is not None
        disp = ""
        for line in raw_headers.splitlines():
            if line.lower().startswith("content-disposition:"):
                disp = line.split(":", 1)[1].strip()
                break
        if not disp:
            continue

        name_match = _DISP_NAME_RE.search(disp)
        field_name = (name_match.group(1) or name_match.group(2) or "") if name_match else ""

        raw_filename: str | None = None
        fn_q = _DISP_FILENAME_QUOTED_RE.search(disp)
        if fn_q is not None:
            raw_filename = fn_q.group(1)
        else:
            fn_u = _DISP_FILENAME_UNQUOTED_RE.search(disp)
            if fn_u is not None:
                raw_filename = fn_u.group(1)
            else:
                fn_star = _DISP_FILENAME_STAR_RE.search(disp)
                if fn_star is not None:
                    raw_filename = unquote(fn_star.group(1))

        if raw_filename is not None:
            if raw_filename == "" and not part_data:
                continue
            files.append((raw_filename, part_data))
        elif field_name:
            fields[field_name] = part_data.decode("utf-8", errors="replace")

    return fields, files


def _validate_and_sanitize_filename(raw_name: str) -> str:
    if not raw_name or "\x00" in raw_name:
        raise ValueError("invalid filename")
    if "/" in raw_name or "\\" in raw_name:
        raise ValueError("filename must not contain path separators")
    if raw_name in (".", ".."):
        raise ValueError("invalid filename")

    cleaned = raw_name.lstrip(".")
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", cleaned).lstrip(".")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError("invalid filename")
    return cleaned


def _unique_target(raw_dir: Path, filename: str, reserved: set[str]) -> Path:
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    candidate = filename
    counter = 1
    while candidate in reserved or (raw_dir / candidate).exists():
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    reserved.add(candidate)
    return raw_dir / candidate


def _validate_zip_upload(zip_path: Path, staging_dir: Path) -> str | None:
    preflight_err = zipguard.preflight_zip(zip_path, label="upload", scan_xml_members=False)
    if preflight_err is not None:
        return preflight_err

    try:
        with zipfile.ZipFile(zip_path) as zf:
            infos = zf.infolist()
            for info in infos:
                raw_name = info.filename
                decoded = zipingest.decode_member_name(info)
                for candidate in (raw_name, decoded):
                    if "\x00" in candidate:
                        return f"zip member {raw_name!r} contains NUL byte"
                    if candidate.startswith(("/", "\\")) or _DRIVE_RE.match(candidate):
                        return f"zip member {raw_name!r} uses an absolute path"
                    parts = candidate.replace("\\", "/").split("/")
                    if ".." in parts or ".." in PurePosixPath(candidate).parts:
                        return f"zip member {raw_name!r} escapes archive root"
                if stat.S_ISLNK(info.external_attr >> 16):
                    return f"zip member {raw_name!r} is a symlink"
                if info.flag_bits & _ENCRYPTED_FLAG:
                    return f"zip member {raw_name!r} is encrypted"
                if not info.is_dir() and decoded.lower().endswith(zipingest.ARCHIVE_SUFFIXES):
                    return f"zip member {raw_name!r} is a nested archive"

            _accepted, refused, _junk = zipingest.validate_members(infos, staging_dir)
            if refused:
                return refused[0]
    except (zipfile.BadZipFile, OSError, EOFError, zlib.error, ValueError) as exc:
        return f"invalid zip upload: {exc}"
    return None


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _extract_backend_tokens(raw_value: str) -> tuple[set[str], str | None]:
    text = raw_value.strip()
    if not text:
        return set(), None

    candidates: list[str] = []
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            for key in ("actual_ocr_backend", "ocr_backend", "backend", "engine"):
                val = parsed.get(key)
                if isinstance(val, str) and val.strip():
                    candidates.append(val.strip())
            backends_val = parsed.get("backends")
            if isinstance(backends_val, list):
                for item in backends_val:
                    if isinstance(item, str) and item.strip():
                        candidates.append(item.strip())
    if not candidates:
        candidates.append(text)

    tokens: set[str] = set()
    explicit_special: str | None = None
    for item in candidates:
        low = item.lower()
        if low in ("skipped", "none", "unknown"):
            explicit_special = low
            continue
        if "local+vision" in low:
            tokens.add("local")
            tokens.add("vision")
            continue
        if any(k in low for k in ("vision", "openrouter", "gemini")):
            tokens.add("vision")
        if any(k in low for k in ("local", "rapidocr", "tesseract")):
            tokens.add("local")
        if any(k in low for k in ("remote", "lan_ocr")):
            tokens.add("remote")
    return tokens, explicit_special


def _inspect_corpus_db(db_path: Path, job: _JobRecord) -> dict[str, Any]:
    errors = list(job.errors)
    ocr_counts: dict[str, int] = {
        "read": 0,
        "pending": 0,
        "skipped": 0,
        "unread": 0,
        "vision_fallback": 0,
    }
    documents: list[dict[str, Any]] = []
    files_total = 0
    files_done = 0
    files_failed = 0
    chunks_total = 0
    actual_ocr_backend = "none"

    if db_path.is_file():
        uri = f"file:{quote(str(db_path.resolve()))}?mode=ro"
        try:
            with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=0.5)) as conn:
                tables = {
                    str(row[0])
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }

                meta_dict: dict[str, str] = {}
                if "meta" in tables:
                    meta_cols = _table_columns(conn, "meta")
                    if {"key", "value"} <= meta_cols:
                        for k, v in conn.execute("SELECT key, value FROM meta"):
                            meta_dict[str(k)] = str(v)

                chunk_cols: set[str] = set()
                chunks_by_file: dict[str, int] = {}
                ocr_chunks_by_file: dict[str, int] = {}
                observed_backends: set[str] = set()
                explicit_special: str | None = None

                if "chunk_data" in tables:
                    chunk_cols = _table_columns(conn, "chunk_data")
                    row_cnt = conn.execute("SELECT COUNT(*) FROM chunk_data").fetchone()
                    chunks_total = int(row_cnt[0]) if row_cnt else 0
                    if "rel_key" in chunk_cols:
                        for rk, cnt in conn.execute(
                            "SELECT rel_key, COUNT(*) FROM chunk_data GROUP BY rel_key"
                        ):
                            chunks_by_file[str(rk)] = int(cnt)
                        if "converter" in chunk_cols:
                            for rk, cnt in conn.execute(
                                "SELECT rel_key, COUNT(*) FROM chunk_data "
                                "WHERE converter = 'ocr' GROUP BY rel_key"
                            ):
                                ocr_chunks_by_file[str(rk)] = int(cnt)
                    for pcol in _PROVENANCE_COLS:
                        if pcol in chunk_cols:
                            for (pval,) in conn.execute(
                                f"SELECT DISTINCT {pcol} FROM chunk_data WHERE {pcol} IS NOT NULL"
                            ):
                                toks, spec = _extract_backend_tokens(str(pval))
                                observed_backends.update(toks)
                                if spec and explicit_special is None:
                                    explicit_special = spec

                images_read_by_file: dict[str, int] = {}
                images_seen_for_file: set[str] = set()
                images_total = 0
                vision_image_rows = 0

                if "images" in tables:
                    img_cols = _table_columns(conn, "images")
                    if "status" in img_cols:
                        for st_val, cnt in conn.execute(
                            "SELECT LOWER(COALESCE(status, '')), COUNT(*) "
                            "FROM images GROUP BY LOWER(COALESCE(status, ''))"
                        ):
                            st_str = str(st_val)
                            n = int(cnt)
                            images_total += n
                            if st_str in ("read", "pending", "skipped", "unread"):
                                ocr_counts[st_str] += n
                    else:
                        cnt_row = conn.execute("SELECT COUNT(*) FROM images").fetchone()
                        images_total = int(cnt_row[0]) if cnt_row else 0

                    if {"rel_key", "status"} <= img_cols:
                        for rk, st_val in conn.execute("SELECT rel_key, status FROM images"):
                            rk_str = str(rk)
                            images_seen_for_file.add(rk_str)
                            if str(st_val or "").lower() == "read":
                                images_read_by_file[rk_str] = images_read_by_file.get(rk_str, 0) + 1

                    want_cols = [
                        c
                        for c in (
                            "status",
                            "note",
                            "error",
                            "vision_fallback",
                            *_PROVENANCE_COLS,
                        )
                        if c in img_cols
                    ]
                    if want_cols:
                        query = f"SELECT {', '.join(want_cols)} FROM images"
                        for row in conn.execute(query):
                            rec = dict(zip(want_cols, row, strict=True))
                            st_low = str(rec.get("status") or "").lower()
                            err_val = str(rec.get("error") or "").strip()
                            note_val = str(rec.get("note") or "").strip()
                            if err_val and len(errors) < 50:
                                msg = f"ocr: {err_val}"
                                if msg not in errors:
                                    errors.append(msg)

                            row_tokens: set[str] = set()
                            for pcol in _PROVENANCE_COLS:
                                pval = rec.get(pcol)
                                if pval:
                                    toks, spec = _extract_backend_tokens(str(pval))
                                    row_tokens.update(toks)
                                    if spec and explicit_special is None:
                                        explicit_special = spec
                            if note_val and st_low != "skipped":
                                note_toks, _ = _extract_backend_tokens(note_val)
                                row_tokens.update(note_toks)
                            if st_low != "skipped":
                                observed_backends.update(row_tokens)

                            vf_col = rec.get("vision_fallback")
                            if vf_col:
                                with contextlib.suppress(TypeError, ValueError):
                                    ocr_counts["vision_fallback"] += int(vf_col)
                            elif "vision" in row_tokens and (
                                "fallback" in note_val.lower()
                                or "vision_fallback" in note_val.lower()
                            ):
                                ocr_counts["vision_fallback"] += 1
                            if "vision" in row_tokens and st_low == "read":
                                vision_image_rows += 1

                if "files" in tables:
                    file_cols = _table_columns(conn, "files")
                    select_cols = [
                        c
                        for c in ("rel_key", "status", "kind", "error", "n_chunks")
                        if c in file_cols
                    ]
                    if "rel_key" in select_cols:
                        rows = conn.execute(
                            f"SELECT {', '.join(select_cols)} FROM files ORDER BY rel_key"
                        ).fetchall()
                        for row in rows:
                            rec = dict(zip(select_cols, row, strict=True))
                            rk_str = str(rec["rel_key"])
                            st_str = str(rec.get("status") or "ok")
                            st_low = st_str.lower()
                            kind_str = str(rec.get("kind") or "unknown")
                            err_str = str(rec.get("error") or "").strip()
                            n_ch = rec.get("n_chunks")
                            ch_count = (
                                chunks_by_file[rk_str]
                                if rk_str in chunks_by_file
                                else int(n_ch or 0)
                            )
                            ocr_pages = (
                                images_read_by_file.get(rk_str, 0)
                                if rk_str in images_seen_for_file
                                else ocr_chunks_by_file.get(rk_str, 0)
                            )
                            documents.append(
                                {
                                    "name": rk_str,
                                    "kind": kind_str,
                                    "status": st_str,
                                    "chunks": ch_count,
                                    "ocr_pages": ocr_pages,
                                }
                            )
                            files_total += 1
                            if st_low in ("ok", "done", "reused"):
                                files_done += 1
                            elif st_low in ("failed", "error", "refused"):
                                files_failed += 1
                            if err_str and len(errors) < 50:
                                msg = f"{rk_str}: {err_str}"
                                if msg not in errors:
                                    errors.append(msg)

                if chunks_total == 0 and documents:
                    chunks_total = sum(int(d["chunks"]) for d in documents)

                for mkey in ("actual_ocr_backend", "ocr_backend", "ocr_provenance"):
                    mval = meta_dict.get(mkey, "").strip()
                    if mval:
                        toks, spec = _extract_backend_tokens(mval)
                        observed_backends.update(toks)
                        if spec and explicit_special is None:
                            explicit_special = spec

                if "vision_fallback" in meta_dict:
                    with contextlib.suppress(ValueError):
                        ocr_counts["vision_fallback"] = max(
                            ocr_counts["vision_fallback"], int(meta_dict["vision_fallback"])
                        )

                if "local" in observed_backends and "vision" in observed_backends:
                    actual_ocr_backend = "local+vision"
                    if ocr_counts["vision_fallback"] == 0 and vision_image_rows > 0:
                        ocr_counts["vision_fallback"] = vision_image_rows
                elif "vision" in observed_backends:
                    actual_ocr_backend = "vision"
                elif "local" in observed_backends:
                    actual_ocr_backend = "local"
                elif "remote" in observed_backends:
                    actual_ocr_backend = "remote"
                elif explicit_special is not None:
                    actual_ocr_backend = explicit_special
                elif images_total == 0 and sum(ocr_chunks_by_file.values()) == 0:
                    actual_ocr_backend = "none"
                elif ocr_counts["read"] == 0 and ocr_counts["skipped"] > 0:
                    actual_ocr_backend = "skipped"
                else:
                    actual_ocr_backend = "unknown"
        except sqlite3.Error:
            pass

    if files_total == 0:
        res = job.ingest_result
        if res is not None and hasattr(res, "files_total"):
            files_total = int(res.files_total)
            files_done = int(getattr(res, "ok", 0))
            files_failed = int(getattr(res, "failed", 0))
            if chunks_total == 0:
                chunks_total = int(getattr(res, "chunks", 0))
        elif job.status == "running":
            files_total = job.files_total_hint

    return {
        "actual_ocr_backend": actual_ocr_backend,
        "files_total": files_total,
        "files_done": files_done,
        "files_failed": files_failed,
        "chunks": chunks_total,
        "ocr": ocr_counts,
        "errors": errors,
        "documents": documents,
    }


def _list_corpora(workspace: Path) -> list[str]:
    corpora: list[str] = []
    with contextlib.suppress(OSError):
        for entry in workspace.iterdir():
            if (
                entry.is_dir()
                and not entry.is_symlink()
                and CORPUS_RE.fullmatch(entry.name)
                and (entry / "corpus.db").is_file()
            ):
                corpora.append(entry.name)
    corpora.sort()
    return corpora


def _make_handler(state: _ServerState) -> type[BaseHTTPRequestHandler]:
    class _UploadHandler(BaseHTTPRequestHandler):
        server_version = "voice-agent-upload-ui"
        sys_version = ""

        def log_message(self, format: str, *args: object) -> None:
            pass

        def _send_bytes(
            self,
            status: HTTPStatus,
            body: bytes,
            content_type: str,
            *,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if extra_headers:
                for key, value in extra_headers.items():
                    self.send_header(key, value)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_json(
            self,
            status: HTTPStatus,
            payload: object,
            *,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            encoded = json.dumps(payload).encode("utf-8")
            self._send_bytes(
                status,
                encoded,
                "application/json; charset=utf-8",
                extra_headers=extra_headers,
            )

        def _send_405(self, allow: str) -> None:
            self._send_json(
                HTTPStatus.METHOD_NOT_ALLOWED,
                {"error": "method not allowed"},
                extra_headers={"Allow": allow},
            )

        def _dispatch(self) -> None:
            if _is_unsafe_path(self.path):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "unsafe path"})
                return

            clean_path = unquote(urlsplit(self.path).path)
            method = self.command.upper()

            if clean_path in ("/", "/index.html"):
                if method != "GET":
                    self._send_405("GET")
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    state.index_bytes,
                    "text/html; charset=utf-8",
                    extra_headers={"X-Frame-Options": "DENY"},
                )
                return

            if clean_path == "/api/config":
                if method != "GET":
                    self._send_405("GET")
                    return
                self._handle_config()
                return

            if clean_path == "/api/upload":
                if method != "POST":
                    self._send_405("POST")
                    return
                self._handle_upload()
                return

            if clean_path.startswith("/api/status/"):
                job_id = clean_path[len("/api/status/") :]
                if job_id and "/" not in job_id:
                    if method != "GET":
                        self._send_405("GET")
                        return
                    self._handle_status(job_id)
                    return

            if clean_path.startswith("/api/download/"):
                corpus = clean_path[len("/api/download/") :]
                if corpus and "/" not in corpus:
                    if method != "GET":
                        self._send_405("GET")
                        return
                    self._handle_download(corpus)
                    return

            if method not in ("GET", "POST"):
                self._send_405("GET, POST")
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def _handle_config(self) -> None:
            key_present = bool(state.key_present_fn())
            self._send_json(
                HTTPStatus.OK,
                {
                    "workspace": str(state.workspace),
                    "max_mb": state.max_mb,
                    "openrouter_key_present": key_present,
                    "outbox_url": state.outbox_url,
                    "corpora": _list_corpora(state.workspace),
                },
            )

        def _handle_upload(self) -> None:
            raw_cl = self.headers.get("Content-Length")
            if raw_cl is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing Content-Length"})
                return
            try:
                content_length = int(raw_cl.strip())
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
                return
            if content_length < 0:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "negative Content-Length"})
                return
            if content_length > state.max_bytes:
                self.close_connection = True
                self._send_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": f"upload exceeds {state.max_mb} MB limit"},
                )
                return

            to_read = min(content_length, state.max_bytes + 1)
            body = self.rfile.read(to_read)
            if len(body) > state.max_bytes:
                self.close_connection = True
                self._send_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": f"upload exceeds {state.max_mb} MB limit"},
                )
                return
            if len(body) < content_length:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "incomplete request body"})
                return

            content_type = self.headers.get("Content-Type", "")
            try:
                fields, uploaded_files = _parse_multipart(content_type, body)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            corpus = fields["corpus"].strip() if "corpus" in fields else "default"
            if not CORPUS_RE.fullmatch(corpus):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid corpus name"})
                return

            ocr_mode = (fields.get("ocr_mode") or DEFAULT_OCR_MODE).strip().lower()
            if ocr_mode not in VALID_OCR_MODES:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid ocr_mode"})
                return

            raw_cap = fields.get("vision_max_usd", "").strip()
            if not raw_cap:
                vision_max_usd = DEFAULT_VISION_MAX_USD
            else:
                try:
                    vision_max_usd = float(raw_cap)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid vision_max_usd"})
                    return
                if not math.isfinite(vision_max_usd) or vision_max_usd <= 0:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST, {"error": "vision_max_usd must be positive"}
                    )
                    return

            if not uploaded_files:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "at least one file is required"})
                return

            sanitized_files: list[tuple[str, bytes]] = []
            for raw_name, file_bytes in uploaded_files:
                try:
                    clean_name = _validate_and_sanitize_filename(raw_name)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                sanitized_files.append((clean_name, file_bytes))

            ws_resolved = state.workspace.resolve()
            corpus_dir = (ws_resolved / corpus).resolve()
            if corpus_dir == ws_resolved or not corpus_dir.is_relative_to(ws_resolved):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid corpus path"})
                return
            raw_dir = (corpus_dir / "raw").resolve()
            if not raw_dir.is_relative_to(corpus_dir):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid staging path"})
                return
            raw_dir.mkdir(parents=True, exist_ok=True)

            staged_paths: list[Path] = []
            reserved_names: set[str] = set()
            try:
                for clean_name, file_bytes in sanitized_files:
                    target = _unique_target(raw_dir, clean_name, reserved_names)
                    resolved_target = target.resolve()
                    if not resolved_target.is_relative_to(ws_resolved):
                        raise ValueError("staged target escapes workspace")
                    target.write_bytes(file_bytes)
                    staged_paths.append(target)

                    if target.suffix.lower() == ".zip":
                        zip_err = _validate_zip_upload(target, raw_dir)
                        if zip_err is not None:
                            raise ValueError(zip_err)
            except ValueError as exc:
                for path in staged_paths:
                    with contextlib.suppress(OSError):
                        path.unlink(missing_ok=True)
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if len(staged_paths) == 1 and staged_paths[0].suffix.lower() == ".zip":
                src_path = staged_paths[0]
            else:
                src_path = raw_dir

            db_path = (corpus_dir / "corpus.db").resolve()
            if not db_path.is_relative_to(ws_resolved):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid database path"})
                return

            job_id = uuid.uuid4().hex[:12]
            job = _JobRecord(
                job_id=job_id,
                corpus=corpus,
                requested_ocr=ocr_mode,
                src_path=src_path,
                db_path=db_path,
                vision_max_usd=vision_max_usd,
                files_total_hint=len(staged_paths),
            )
            with state.jobs_lock:
                state.jobs[job_id] = job

            def _worker() -> None:
                with state.ingest_lock:
                    try:
                        res = state.ingest_fn(
                            src_path,
                            db_path,
                            ocr_mode=ocr_mode,
                            vision_max_usd=vision_max_usd,
                        )
                        with state.jobs_lock:
                            job.ingest_result = res
                            job.status = "done"
                    except Exception as exc:
                        with state.jobs_lock:
                            job.errors.append(f"{type(exc).__name__}: {exc}")
                            job.status = "error"

            threading.Thread(target=_worker, name=f"ui-ingest-{job_id}", daemon=True).start()
            self._send_json(
                HTTPStatus.ACCEPTED,
                {
                    "job_id": job_id,
                    "corpus": corpus,
                    "status": "running",
                    "requested_ocr": ocr_mode,
                },
            )

        def _handle_status(self, job_id: str) -> None:
            with state.jobs_lock:
                job = state.jobs.get(job_id)
                if job is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "job not found"})
                    return
                snapshot = _JobRecord(
                    job_id=job.job_id,
                    corpus=job.corpus,
                    requested_ocr=job.requested_ocr,
                    src_path=job.src_path,
                    db_path=job.db_path,
                    vision_max_usd=job.vision_max_usd,
                    files_total_hint=job.files_total_hint,
                    status=job.status,
                    errors=list(job.errors),
                    ingest_result=job.ingest_result,
                )

            db_info = _inspect_corpus_db(snapshot.db_path, snapshot)
            self._send_json(
                HTTPStatus.OK,
                {
                    "job_id": snapshot.job_id,
                    "corpus": snapshot.corpus,
                    "status": snapshot.status,
                    "requested_ocr": snapshot.requested_ocr,
                    "actual_ocr_backend": db_info["actual_ocr_backend"],
                    "files_total": db_info["files_total"],
                    "files_done": db_info["files_done"],
                    "files_failed": db_info["files_failed"],
                    "chunks": db_info["chunks"],
                    "ocr": db_info["ocr"],
                    "errors": db_info["errors"],
                    "documents": db_info["documents"],
                    "download_url": f"/api/download/{snapshot.corpus}",
                    "outbox_url": state.outbox_url,
                },
            )

        def _handle_download(self, corpus: str) -> None:
            if not CORPUS_RE.fullmatch(corpus):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid corpus name"})
                return
            ws_resolved = state.workspace.resolve()
            db_path = (ws_resolved / corpus / "corpus.db").resolve()
            if not db_path.is_relative_to(ws_resolved):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid corpus path"})
                return
            if db_path.is_symlink() or not db_path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "corpus database not found"})
                return

            size = db_path.stat().st_size
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/vnd.sqlite3")
            self.send_header("Content-Disposition", f'attachment; filename="{corpus}-corpus.db"')
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            with db_path.open("rb") as fh:
                while chunk := fh.read(_CHUNK_BYTES):
                    self.wfile.write(chunk)

        do_GET = _dispatch
        do_POST = _dispatch
        do_HEAD = _dispatch
        do_PUT = _dispatch
        do_DELETE = _dispatch
        do_PATCH = _dispatch
        do_OPTIONS = _dispatch
        do_TRACE = _dispatch
        do_CONNECT = _dispatch

    return _UploadHandler


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    workspace: Path | str | None = None,
    max_mb: int | None = None,
    ingest_fn: IngestFn | None = None,
    outbox_url: str | None = None,
    key_present_fn: Callable[[], bool] | None = None,
) -> ThreadingHTTPServer:
    """Create the configured ``ThreadingHTTPServer`` for the LAN upload UI."""
    resolved_ws = _resolve_workspace(workspace)
    resolved_max_mb = _resolve_max_mb(max_mb)
    resolved_outbox = _resolve_outbox_url(outbox_url)
    resolved_ingest = ingest_fn if ingest_fn is not None else default_ingest_fn
    resolved_key_fn = (
        key_present_fn
        if key_present_fn is not None
        else (lambda: vision_ocr.load_api_key() is not None)
    )
    index_bytes = INDEX_HTML_PATH.read_bytes()

    state = _ServerState(
        workspace=resolved_ws,
        max_mb=resolved_max_mb,
        max_bytes=resolved_max_mb * 1024 * 1024,
        outbox_url=resolved_outbox,
        ingest_fn=resolved_ingest,
        key_present_fn=resolved_key_fn,
        index_bytes=index_bytes,
    )
    return UploadHTTPServer((host, port), _make_handler(state))


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for the LAN upload UI server."""
    parser = argparse.ArgumentParser(description="Start the LAN corpus upload UI server.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--max-mb", type=int, default=None)
    parser.add_argument("--outbox-url", default=None)
    parser.add_argument("--outbox-port", type=int, default=None)
    args = parser.parse_args(argv)

    resolved_outbox = _resolve_outbox_url(args.outbox_url, args.outbox_port)
    server = create_server(
        host=args.host,
        port=args.port,
        workspace=args.workspace,
        max_mb=args.max_mb,
        outbox_url=resolved_outbox,
    )
    bound_host, bound_port = server.server_address[:2]
    print(f"upload ui listening on http://{bound_host}:{bound_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
