"""LAN outbox for long or non-speakable document answers (ticket 418).

When a document answer is too long or structured for text-to-speech (tables,
lists, code fences, comma-separated number runs, or detail sections), the
voice lane speaks a short headline plus a pointer line while this module writes
Markdown and self-contained HTML files and serves them on a tiny local page.
"""

from __future__ import annotations

import contextlib
import csv
import html
import io
import logging
import math
import os
import re
import socket
import threading
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

try:
    from voice_pipeline import outbox_ui as _outbox_ui_mod

    _outbox_ui: Any = _outbox_ui_mod
except Exception:
    _outbox_ui = None

_logger = logging.getLogger(__name__)

DEFAULT_MAX_ITEMS = 50
DEFAULT_MAX_WORDS = 60
DEFAULT_HEADLINE_WORDS = 45
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765
POINTER_LINE = "The full answer is on the page at the top of the list."

_TRUTHY = frozenset({"1", "true", "on", "yes"})
_ITEM_FILE_RE = re.compile(r"^(\d{8}-\d{6})-([a-z0-9-]+)\.(md|csv|html)$")
_TABLE_SEP_RE = re.compile(r"\|[\s:-]*-{3,}[\s:-]*\|")
_LIST_LINE_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\S")
_NUM_TOKEN = r"[+-]?[$€£₱]?\d+(?:,\d{3})*(?:\.\d+)?%?"
_COMMA_NUM_SEQ_RE = re.compile(
    rf"(?<![\w.,]){_NUM_TOKEN}(?:\s*,\s*(?:and\s+)?{_NUM_TOKEN}){{6,}}(?=\s|[.!?;:]|$)"
)
_SENTENCE_END_RE = re.compile(r"[.!?]+['\"\)\]]*(?=\s|$)")
_CLAUSE_END_RE = re.compile(r"(?:[,;:]|\s[—–-])(?=\s)")
_ABBREVS = frozenset(
    {"approx", "dr", "e.g", "fig", "i.e", "jr", "mr", "mrs", "ms", "no", "prof", "sr", "st", "vs"}
)

_PAGE_CSS = """\
:root { color-scheme: light; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  line-height: 1.55;
  color: #1a1d21;
  background: #f7f8fa;
  margin: 0;
  padding: 16px;
}
main {
  max-width: 760px;
  margin: 0 auto;
  background: #ffffff;
  border: 1px solid #e1e4e8;
  border-radius: 10px;
  padding: 18px 20px;
}
h1 { font-size: 1.25rem; margin: 0 0 8px; }
h2 { font-size: 1.05rem; margin: 18px 0 6px; color: #2d333b; }
.meta { font-size: 0.85rem; color: #57606a; margin-bottom: 14px; }
.answer {
  white-space: pre-wrap;
  word-break: break-word;
  background: #f6f8fa;
  border: 1px solid #e1e4e8;
  border-radius: 8px;
  padding: 12px 14px;
  font-size: 0.95rem;
}
ul.items { list-style: none; padding: 0; margin: 12px 0 0; }
li.item {
  border-top: 1px solid #e1e4e8;
  padding: 12px 0;
}
li.item:first-child { border-top: 0; }
.q { font-weight: 600; margin: 4px 0 8px; }
.links { display: flex; flex-wrap: wrap; gap: 8px; }
a.btn {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 6px;
  border: 1px solid #d0d7de;
  background: #f6f8fa;
  color: #0969da;
  text-decoration: none;
  font-size: 0.9rem;
}
a.btn:hover { background: #eaeef2; }
.sources { font-size: 0.9rem; color: #57606a; }
"""

_TABLE_CSS = """\
.table-wrap { overflow-x: auto; margin-top: 12px; }
table { border-collapse: collapse; width: 100%; font-size: 0.9rem; }
th, td { border: 1px solid #d0d7de; padding: 6px 8px; text-align: left; vertical-align: top; }
th { background: #f6f8fa; font-weight: 600; }
tr:nth-child(even) td { background: #fafbfc; }
"""


@dataclass(frozen=True)
class OutboxItem:
    """Published outbox entry paths returned by :meth:`Outbox.publish` and ``publish_table``."""

    name: str
    md_path: Path | None
    html_path: Path
    csv_path: Path | None = None


@dataclass(frozen=True)
class _OutboxEntry:
    name: str
    timestamp: str
    question: str
    seq: int
    mtime_ns: int
    data_ext: str = "md"


def outbox_enabled() -> bool:
    """Return True when ``DOC_OUTBOX`` is set to a truthy value."""
    return os.environ.get("DOC_OUTBOX", "").strip().lower() in _TRUTHY


def outbox_host() -> str:
    """Bind address for the outbox HTTP server (``OUTBOX_HOST`` or ``0.0.0.0``)."""
    return os.environ.get("OUTBOX_HOST", "").strip() or DEFAULT_HOST


def outbox_port() -> int:
    """TCP port for the outbox HTTP server (``OUTBOX_PORT`` or ``8765``)."""
    raw = os.environ.get("OUTBOX_PORT", "").strip()
    if not raw:
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError:
        return DEFAULT_PORT
    return port if 0 <= port <= 65535 else DEFAULT_PORT


def outbox_max_words() -> int:
    """Word threshold for ``needs_outbox`` (``OUTBOX_MAX_WORDS`` or ``60``)."""
    raw = os.environ.get("OUTBOX_MAX_WORDS", "").strip()
    if not raw:
        return DEFAULT_MAX_WORDS
    try:
        val = int(raw)
    except ValueError:
        return DEFAULT_MAX_WORDS
    return val if val > 0 else DEFAULT_MAX_WORDS


def resolve_outbox_dir(docs_db: str | Path | None = None) -> Path:
    """Resolve the outbox root directory from ``OUTBOX_DIR`` or ``docs_db``."""
    env_dir = os.environ.get("OUTBOX_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    if docs_db is not None and str(docs_db).strip():
        return Path(docs_db).expanduser().parent / "outbox"
    return Path("~/.cache/me4/outbox").expanduser()


def format_recap_lines(trace_recap: Mapping[str, Any] | None) -> list[str]:
    """ticket 420: the short outbox "Recap" section lines from a loop recap trace.

    Contracts (with final status), assumptions (verified/not) and the evidence
    sources (tool call numbers). Empty when there is no recap trace (flag off).
    """
    if not isinstance(trace_recap, Mapping):
        return []
    lines: list[str] = []
    for c in trace_recap.get("contracts") or ():
        if isinstance(c, Mapping):
            lines.append(f"- {c.get('id')} [{c.get('status')}]: {c.get('ask')}")
    for a in trace_recap.get("assumptions") or ():
        if isinstance(a, Mapping):
            mark = "verified" if a.get("verified") else "unverified"
            lines.append(f"- assumption {a.get('id')} [{mark}]: {a.get('text')}")
    calls = list(trace_recap.get("evidence_calls") or ())
    if calls:
        lines.append("- Evidence sources: tool calls " + ", ".join(str(x) for x in calls))
    return lines


def needs_outbox(
    spoken: str,
    sections: Sequence[str] = (),
    max_words: int = DEFAULT_MAX_WORDS,
) -> bool:
    """Return True when an accepted answer should be published to the outbox."""
    if any(str(section).strip() for section in sections):
        return True
    text = (spoken or "").strip()
    if not text:
        return False
    if len(text.split()) > max_words:
        return True
    if "```" in text:
        return True
    if _TABLE_SEP_RE.search(text):
        return True
    if sum(1 for line in text.splitlines() if _LIST_LINE_RE.match(line)) >= 4:
        return True
    return bool(_COMMA_NUM_SEQ_RE.search(text))


def _word_before(text: str, pos: int) -> str:
    idx = pos
    while idx > 0 and not text[idx - 1].isspace():
        idx -= 1
    return text[idx:pos].lstrip("(\"'[")


def speakable_headline(spoken: str, max_words: int = DEFAULT_HEADLINE_WORDS) -> str:
    """Return a clean spoken lead up to ``max_words`` without splitting mid-number."""
    text = " ".join((spoken or "").split())
    if not text or max_words <= 0:
        return ""
    words = text.split()
    if len(words) <= max_words:
        return text

    best_sentence = ""
    for match in _SENTENCE_END_RE.finditer(text):
        if match.group(0).startswith(".") and _word_before(text, match.start()).lower() in _ABBREVS:
            continue
        candidate = text[: match.end()].strip()
        if len(candidate.split()) <= max_words:
            best_sentence = candidate
        else:
            break
    if best_sentence:
        return best_sentence

    best_clause = ""
    min_clause_words = min(3, max_words)
    for match in _CLAUSE_END_RE.finditer(text):
        candidate = text[: match.start()].strip()
        wcount = len(candidate.split())
        if wcount <= max_words:
            if wcount >= min_clause_words:
                best_clause = candidate
        else:
            break
    if best_clause:
        cleaned = best_clause.rstrip(",;:-–— ")
        return cleaned if cleaned.endswith((".", "!", "?")) else f"{cleaned}."

    cut = " ".join(words[:max_words])
    return cut if cut.endswith((".", "!", "?")) else f"{cut}."


def _slugify(text: str) -> str:
    ascii_text = (
        unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if len(slug) > 48:
        slug = slug[:48].rstrip("-")
    return slug or "item"


def _safe_child(root: Path, candidate: Path) -> Path:
    resolved_root = root.resolve()
    resolved = candidate.resolve()
    if resolved.parent != resolved_root:
        raise ValueError(f"refusing outbox path outside root: {candidate}")
    return resolved


def _format_markdown(
    question: str,
    spoken: str,
    answer: str,
    sections: Sequence[str],
    sources: Sequence[str],
    kind: str,
    timestamp: str,
    recap_lines: Sequence[str] = (),
) -> str:
    lines = [
        f"# {question or 'Answer'}",
        "",
        f"- Time: {timestamp}",
        f"- Kind: {kind}",
        f"- Sources: {', '.join(sources) if sources else 'none'}",
        "",
        "## Headline",
        "",
        spoken,
        "",
        "## Answer",
        "",
        answer,
    ]
    clean_sections = [str(s).strip() for s in sections if str(s).strip()]
    if clean_sections:
        lines.extend(["", "## Details", ""])
        for section in clean_sections:
            lines.extend([section, ""])
    clean_recap = [str(s).strip() for s in recap_lines if str(s).strip()]
    if clean_recap:
        lines.extend(["", "## Recap", ""])
        lines.extend(clean_recap)
    return "\n".join(lines).rstrip() + "\n"


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _format_item_html(
    question: str,
    spoken: str,
    answer: str,
    sections: Sequence[str],
    sources: Sequence[str],
    kind: str,
    timestamp: str,
    md_filename: str,
    recap_lines: Sequence[str] = (),
) -> str:
    if _outbox_ui is not None:
        return str(
            _outbox_ui.render_item_html(
                question, spoken, answer, sections, sources, kind, timestamp, md_filename
            )
        )
    clean_sections = [str(s).strip() for s in sections if str(s).strip()]
    sec_html = ""
    if clean_sections:
        blocks = "".join(f'<div class="answer">{_esc(sec)}</div>' for sec in clean_sections)
        sec_html = f"<h2>Details</h2>{blocks}"
    clean_recap = [str(s).strip() for s in recap_lines if str(s).strip()]
    recap_html = ""
    if clean_recap:
        blocks = "".join(f'<div class="answer">{_esc(sec)}</div>' for sec in clean_recap)
        recap_html = f"<h2>Recap</h2>{blocks}"
    sources_text = ", ".join(str(s) for s in sources) if sources else "none"
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(question or 'Answer')}</title>\n"
        f"<style>{_PAGE_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        '<div class="links">'
        '<a class="btn" href="index.html">Back to list</a>'
        f'<a class="btn" href="{_esc(md_filename)}" download="{_esc(md_filename)}">'
        "Download Markdown</a>"
        "</div>\n"
        f"<h1>{_esc(question or 'Answer')}</h1>\n"
        f'<div class="meta">{_esc(timestamp)} &middot; {_esc(kind)}</div>\n'
        f"<h2>Headline</h2>\n<p>{_esc(spoken)}</p>\n"
        f'<h2>Full Answer</h2>\n<div class="answer">{_esc(answer)}</div>\n'
        f"{sec_html}\n"
        f"{recap_html}\n"
        f'<h2>Sources</h2>\n<p class="sources">{_esc(sources_text)}</p>\n'
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _format_index_html(entries: Sequence[_OutboxEntry]) -> str:
    if _outbox_ui is not None:
        return str(_outbox_ui.render_index_html(entries))
    if entries:
        rows: list[str] = []
        for entry in entries:
            html_name = f"{entry.name}.html"
            data_name = f"{entry.name}.{entry.data_ext}"
            data_label = "CSV" if entry.data_ext == "csv" else "Markdown"
            rows.append(
                '<li class="item">'
                f'<div class="meta">{_esc(entry.timestamp)}</div>'
                f'<div class="q">{_esc(entry.question)}</div>'
                '<div class="links">'
                f'<a class="btn" href="{_esc(html_name)}" download="{_esc(html_name)}">HTML</a>'
                f'<a class="btn" href="{_esc(data_name)}" download="{_esc(data_name)}">'
                f"{data_label}</a>"
                "</div>"
                "</li>"
            )
        body = f'<ul class="items">{"".join(rows)}</ul>'
    else:
        body = '<p class="meta">No answers published yet.</p>'
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>Outbox Answers</title>\n"
        f"<style>{_PAGE_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        "<h1>Outbox Answers</h1>\n"
        f"{body}\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _csv_cell(val: Any) -> str:
    """Format one cell for CSV, leaving NULLs empty and neutralising leading formula chars."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        if isinstance(val, float) and not math.isfinite(val):
            return ""
        return str(val)
    text = str(val)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _html_cell(val: Any) -> str:
    """Format and HTML-escape one table cell, leaving NULLs empty."""
    if val is None:
        return ""
    if isinstance(val, float) and not math.isfinite(val):
        return ""
    return _esc(str(val))


def _format_table_csv(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> bytes:
    """Encode a table as UTF-8 with BOM using stdlib ``csv``."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([_csv_cell(col) for col in columns])
    for row in rows:
        writer.writerow([_csv_cell(val) for val in row])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def _format_table_html(
    title: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    note: str,
    timestamp: str,
    csv_filename: str,
) -> str:
    """Render a self-contained HTML page containing the escaped ``<table>`` and CSV download."""
    if _outbox_ui is not None:
        return str(
            _outbox_ui.render_table_html(title, columns, rows, note, timestamp, csv_filename)
        )
    th_html = "".join(f"<th>{_html_cell(col)}</th>" for col in columns)
    body_rows: list[str] = []
    for row in rows:
        td_html = "".join(f"<td>{_html_cell(val)}</td>" for val in row)
        body_rows.append(f"<tr>{td_html}</tr>")
    note_html = f'<p class="sources">{_esc(note)}</p>\n' if note else ""
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(title)}</title>\n"
        f"<style>{_PAGE_CSS}{_TABLE_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<main>\n"
        '<div class="links">'
        '<a class="btn" href="index.html">Back to list</a>'
        f'<a class="btn" href="{_esc(csv_filename)}" download="{_esc(csv_filename)}">'
        "Download CSV</a>"
        "</div>\n"
        f"<h1>{_esc(title)}</h1>\n"
        f'<div class="meta">{_esc(timestamp)} &middot; {len(rows)} rows</div>\n'
        f"{note_html}"
        '<div class="table-wrap">\n'
        f"<table><thead><tr>{th_html}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody></table>\n"
        "</div>\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _read_disk_entry(path: Path) -> _OutboxEntry:
    question = path.stem
    timestamp = path.stem[:15]
    with contextlib.suppress(OSError, UnicodeDecodeError):
        lines = path.read_text(encoding="utf-8").splitlines()
        if lines and lines[0].startswith("# "):
            question = lines[0][2:].strip() or question
        for line in lines[1:6]:
            if line.startswith("- Time: "):
                timestamp = line[8:].strip() or timestamp
                break
    return _OutboxEntry(
        name=path.stem,
        timestamp=timestamp,
        question=question,
        seq=0,
        mtime_ns=path.stat().st_mtime_ns,
        data_ext="md",
    )


def _read_disk_table_entry(csv_path: Path) -> _OutboxEntry:
    title = csv_path.stem
    timestamp = csv_path.stem[:15]
    html_path = csv_path.with_suffix(".html")
    if html_path.is_file():
        with contextlib.suppress(OSError, UnicodeDecodeError):
            text = html_path.read_text(encoding="utf-8")
            m_title = re.search(r"<title>(.*?)</title>", text, re.DOTALL)
            if m_title:
                title = html.unescape(m_title.group(1)).strip() or title
            m_meta = re.search(r'<div class="meta">(.*?) &middot;', text)
            if m_meta:
                timestamp = html.unescape(m_meta.group(1)).strip() or timestamp
    return _OutboxEntry(
        name=csv_path.stem,
        timestamp=timestamp,
        question=title,
        seq=0,
        mtime_ns=csv_path.stat().st_mtime_ns,
        data_ext="csv",
    )


class Outbox:
    """Manages Markdown/HTML answer files and ``index.html`` under ``root``."""

    def __init__(self, root: Path, max_items: int = DEFAULT_MAX_ITEMS) -> None:
        self.root = Path(root).resolve()
        self.max_items = max(0, int(max_items))
        self._lock = threading.Lock()
        self._seq = 0
        self._entries: dict[str, _OutboxEntry] = {}

    def _next_stem(self, stamp: str, slug: str) -> str:
        base = f"{stamp}-{slug}"
        candidate = base
        idx = 2
        while (
            (self.root / f"{candidate}.md").exists()
            or (self.root / f"{candidate}.csv").exists()
            or (self.root / f"{candidate}.html").exists()
        ):
            candidate = f"{base}-{idx}"
            idx += 1
        return candidate

    def _refresh_index_locked(self) -> None:
        disk_entries: dict[str, _OutboxEntry] = {}
        for path in self.root.iterdir():
            if not path.is_file():
                continue
            match = _ITEM_FILE_RE.match(path.name)
            if match is None:
                continue
            ext = match.group(3)
            stem = f"{match.group(1)}-{match.group(2)}"
            if ext == "md":
                disk_entries[stem] = self._entries.get(stem) or _read_disk_entry(path)
            elif ext == "csv":
                disk_entries[stem] = self._entries.get(stem) or _read_disk_table_entry(path)

        ordered = sorted(
            disk_entries.values(),
            key=lambda item: (item.seq, item.mtime_ns, item.name),
            reverse=True,
        )
        keep = ordered[: self.max_items]
        keep_names = {item.name for item in keep}
        self._entries = {k: v for k, v in disk_entries.items() if k in keep_names}

        for path in self.root.iterdir():
            if not path.is_file():
                continue
            match = _ITEM_FILE_RE.match(path.name)
            if match is None:
                continue
            stem = f"{match.group(1)}-{match.group(2)}"
            if stem not in keep_names:
                _safe_child(self.root, path).unlink(missing_ok=True)

        index_path = _safe_child(self.root, self.root / "index.html")
        index_path.write_text(_format_index_html(keep), encoding="utf-8")

    def publish(
        self,
        question: str,
        spoken: str,
        answer: str | None,
        sections: Sequence[str] = (),
        sources: Sequence[str] = (),
        kind: str = "answer",
        recap_lines: Sequence[str] = (),
    ) -> OutboxItem:
        """Write ``.md`` and ``.html`` files, trim old items, and rewrite ``index.html``.

        ``recap_lines`` (ticket 420): the optional hard-mode Recap section (contracts,
        assumptions, evidence sources); empty (flag off) keeps the page byte-identical.
        """
        clean_question = " ".join((question or "").split()) or "Answer"
        clean_spoken = (spoken or "").strip()
        clean_answer = (answer if answer is not None else spoken) or ""
        clean_sources = [str(s) for s in sources if str(s).strip()]

        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            now = datetime.now().astimezone()
            stamp = now.strftime("%Y%m%d-%H%M%S")
            timestamp = now.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
            name = self._next_stem(stamp, _slugify(clean_question))

            md_path = _safe_child(self.root, self.root / f"{name}.md")
            html_path = _safe_child(self.root, self.root / f"{name}.html")

            md_text = _format_markdown(
                clean_question,
                clean_spoken,
                clean_answer,
                sections,
                clean_sources,
                kind,
                timestamp,
                recap_lines,
            )
            html_text = _format_item_html(
                clean_question,
                clean_spoken,
                clean_answer,
                sections,
                clean_sources,
                kind,
                timestamp,
                md_path.name,
                recap_lines,
            )
            md_path.write_text(md_text, encoding="utf-8")
            html_path.write_text(html_text, encoding="utf-8")

            self._seq += 1
            self._entries[name] = _OutboxEntry(
                name=name,
                timestamp=timestamp,
                question=clean_question,
                seq=self._seq,
                mtime_ns=md_path.stat().st_mtime_ns,
                data_ext="md",
            )
            self._refresh_index_locked()

        return OutboxItem(name=name, md_path=md_path, html_path=html_path)

    def publish_table(
        self,
        title: str,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
        note: str = "",
    ) -> OutboxItem:
        """Write ``.csv`` (UTF-8 BOM) and ``.html`` table files and refresh ``index.html``."""
        clean_title = " ".join((title or "").split()) or "Table"
        clean_note = (note or "").strip()
        clean_cols = [str(c) if c is not None else "" for c in columns]

        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            now = datetime.now().astimezone()
            stamp = now.strftime("%Y%m%d-%H%M%S")
            timestamp = now.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
            name = self._next_stem(stamp, _slugify(clean_title))

            csv_path = _safe_child(self.root, self.root / f"{name}.csv")
            html_path = _safe_child(self.root, self.root / f"{name}.html")

            csv_bytes = _format_table_csv(clean_cols, rows)
            html_text = _format_table_html(
                clean_title,
                clean_cols,
                rows,
                clean_note,
                timestamp,
                csv_path.name,
            )
            csv_path.write_bytes(csv_bytes)
            html_path.write_text(html_text, encoding="utf-8")

            self._seq += 1
            self._entries[name] = _OutboxEntry(
                name=name,
                timestamp=timestamp,
                question=clean_title,
                seq=self._seq,
                mtime_ns=csv_path.stat().st_mtime_ns,
                data_ext="csv",
            )
            self._refresh_index_locked()

        return OutboxItem(name=name, md_path=None, html_path=html_path, csv_path=csv_path)


def _is_unsafe_path(raw_target: str) -> bool:
    path_part = urlsplit(raw_target).path
    decoded = unquote(path_part)
    for candidate in (path_part, decoded):
        if "\x00" in candidate or "\\" in candidate:
            return True
        if ".." in candidate.split("/"):
            return True
    return False


class _OutboxHandler(SimpleHTTPRequestHandler):
    outbox_root: Path = Path(".")
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".csv": "text/csv; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
    }

    def _method_not_allowed(self) -> None:
        self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        if _is_unsafe_path(self.path):
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid path")
            return
        super().do_GET()

    def do_HEAD(self) -> None:
        if _is_unsafe_path(self.path):
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid path")
            return
        super().do_HEAD()

    do_POST = _method_not_allowed
    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_OPTIONS = _method_not_allowed
    do_TRACE = _method_not_allowed
    do_CONNECT = _method_not_allowed

    def list_directory(self, path: str | os.PathLike[str]) -> None:
        self.send_error(HTTPStatus.NOT_FOUND, "Directory listing disabled")
        return None

    def translate_path(self, path: str) -> str:
        translated = super().translate_path(path)
        root_resolved = self.outbox_root.resolve()
        resolved = Path(translated).resolve()
        if resolved != root_resolved and root_resolved not in resolved.parents:
            return str(root_resolved / "__forbidden__")
        return translated

    def log_message(self, format: str, *args: Any) -> None:
        _logger.debug("outbox http: %s", format % args)


def _make_handler(root: Path) -> type[_OutboxHandler]:
    root_str = str(root)

    class _BoundOutboxHandler(_OutboxHandler):
        outbox_root = root

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=root_str, **kwargs)

    return _BoundOutboxHandler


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


def site_url(port: int) -> str:
    """Return best-effort ``http://<LAN address>:<port>/`` using ``socket`` only."""
    return f"http://{_local_lan_ip()}:{port}/"


def serve(
    root: Path,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> ThreadingHTTPServer | None:
    """Start the outbox HTTP server in a daemon thread; return None if bind fails."""
    resolved_root = Path(root).resolve()
    resolved_root.mkdir(parents=True, exist_ok=True)
    try:
        httpd = ThreadingHTTPServer((host, port), _make_handler(resolved_root))
    except OSError as exc:
        _logger.warning("outbox disabled: could not bind %s:%s (%s)", host, port, exc)
        return None
    thread = threading.Thread(target=httpd.serve_forever, name="outbox-http", daemon=True)
    thread.start()
    return httpd
