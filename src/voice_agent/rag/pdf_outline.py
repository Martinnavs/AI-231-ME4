"""Deterministic PDF outline extraction (ticket 283, Layer 2B; 0 LLM calls).

Two sources, in order of preference:

1. PDF bookmarks via pypdfium2 ``doc.get_toc()`` (pypdfium2 >= 5.0
   ``PdfBookmark`` API, with a v4 ``PdfOutlineItem`` namedtuple fallback).
2. A conservative heading detector over the already-extracted page text
   (numbered sections, ``Item N.``, ``PART I``, ``Chapter N``, ``Appendix X``,
   short standalone ALL-CAPS / title-case lines).

The result is a flat list of ``(level, title, start_page, end_page)`` entries
capped at :data:`MAX_OUTLINE_ENTRIES`, with 1-based inclusive page ranges
bounded by the next sibling-or-above entry. Every failure mode (missing
engine, corrupt PDF, malformed TOC, empty input) returns an empty list;
nothing here ever raises. Disable at ingest with ``VOICE_AGENT_PDF_OUTLINE=0``.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

OUTLINE_ENV = "VOICE_AGENT_PDF_OUTLINE"
MAX_OUTLINE_ENTRIES = 25
MAX_TITLE_CHARS = 120
MAX_STRUCTURED_LINE_CHARS = 200
MAX_STANDALONE_LINE_CHARS = 60
MAX_HEADINGS_PER_PAGE = 3
MAX_LEVEL = 8

_PART_RE = re.compile(r"^PART\s+([IVXLC]+)\b[\.\-:\s]*(.*)$")
_ITEM_RE = re.compile(r"^Item\s+(\d{1,2}[A-Z]?)\s*[\.\:]\s*(\S.*)$")
_CHAPTER_RE = re.compile(r"^Chapter\s+(\d{1,3}|[IVXLC]+)\s*[\.\:]\s*(\S.*)$")
_APPENDIX_RE = re.compile(r"^Appendix\s+([A-Z0-9]{1,4})\s*[\.\:\-]?\s*(.*)$")
_NUMBERED_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3})[.\s]\s*(\S.*)$")
_DOT_LEADER_RE = re.compile(r"\s*(?:\.{2,}|\u2026+)\s*\d{0,4}\s*$")
_SPACE_LEADER_PAGE_RE = re.compile(r"\s{2,}\d{1,4}$")
_WHITESPACE_RE = re.compile(r"\s+")

_TITLE_CONNECTIVES = frozenset(
    {"a", "an", "the", "and", "or", "of", "in", "on", "to", "for", "at", "by", "with", "vs"}
)
_TITLE_REJECT_STARTERS = frozenset(
    {
        "a",
        "an",
        "the",
        "in",
        "on",
        "at",
        "to",
        "for",
        "of",
        "with",
        "as",
        "if",
        "when",
        "while",
        "per",
        "not",
        "no",
        "we",
        "our",
        "us",
        "you",
        "your",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "has",
        "have",
        "had",
        "will",
        "would",
        "can",
        "could",
        "should",
        "may",
        "might",
        "must",
        "and",
        "but",
        "each",
        "all",
        "any",
    }
)
# Standalone one-word lines that are unambiguously section headings.
_STANDALONE_ONE_WORD = frozenset(
    {
        "abstract",
        "introduction",
        "conclusion",
        "conclusions",
        "references",
        "acknowledgments",
        "acknowledgements",
        "discussion",
        "method",
        "methods",
        "results",
        "background",
        "appendix",
        "summary",
        "overview",
    }
)


@dataclass(frozen=True)
class OutlineEntry:
    """One outline node: 1-based inclusive page range."""

    level: int
    title: str
    start_page: int
    end_page: int


def enabled() -> bool:
    """Flag gate: on unless ``VOICE_AGENT_PDF_OUTLINE`` is 0/false/no/off."""
    return os.environ.get(OUTLINE_ENV, "1").strip().lower() not in ("0", "false", "no", "off")


def _pdfium_module() -> Any | None:
    try:
        import pypdfium2  # type: ignore[import-untyped]
    except ImportError:
        return None
    return pypdfium2


def _safe_close(obj: Any) -> None:
    with contextlib.suppress(Exception):
        obj.close()


def _clean_title(title: str) -> str:
    """Normalise a candidate heading line: strip dot leaders / page numbers,
    collapse whitespace, cap length. Empty string when nothing is left."""
    title = title.replace("\u2026", "...")
    title = _DOT_LEADER_RE.sub("", title)
    title = _WHITESPACE_RE.sub(" ", title).strip(" \t.:-")
    return title[:MAX_TITLE_CHARS].strip()


def _has_space_leader_page_number(line: str) -> bool:
    """True for TOC lines with a whitespace dot-leader and a trailing page
    number (``PART I            4``)."""
    return bool(_SPACE_LEADER_PAGE_RE.search(line))


def _ends_with_page_number(title: str) -> bool:
    """True when the last token is a bare 1-4 digit page number (TOC row)."""
    return bool(re.fullmatch(r"\d{1,4}", title.split()[-1])) if title.split() else False


# --- source 1: PDF bookmarks (pypdfium2 get_toc) --------------------------------


def _toc_item_fields(item: Any) -> tuple[int, str, int, int] | None:
    """``(level, title, page_index0, subtree_count)`` from one TOC item.

    Handles pypdfium2 >= 5.0 ``PdfBookmark`` (levels not exposed: returned as 0
    and reconstructed from ``get_count()`` subtree counts) and the 4.x
    ``PdfOutlineItem`` namedtuple (explicit levels, no child counts).
    ``None`` when the item is unusable.
    """
    try:
        if hasattr(item, "get_title"):  # pypdfium2 >= 5.0
            title = item.get_title()
            level = 0
            dest = item.get_dest()
            try:
                page = dest.get_index() if dest is not None and hasattr(dest, "get_index") else None
            finally:
                _safe_close(dest)
            try:
                count = int(item.get_count())
            except Exception:
                count = 0
        else:  # pypdfium2 4.x namedtuple: (level, title, page, ...)
            title = item.title
            level = int(item.level) if item.level is not None else 1
            page = int(item.page) if item.page is not None else None
            count = 0
    except Exception:
        return None
    if not isinstance(title, str) or page is None:
        return None
    title = _clean_title(title)
    if not title:
        return None
    return (max(1, int(level)) if level else 0, title, int(page), max(0, count))


def _toc_entries(pdfium: Any, raw_bytes: bytes) -> list[tuple[int, str, int, int]] | None:
    """Raw usable TOC items, or ``None`` when the doc/TOC cannot be read."""
    try:
        doc = pdfium.PdfDocument(raw_bytes)
    except Exception:
        return None
    try:
        try:
            toc = doc.get_toc()
        except Exception:
            return None
        if toc is None:
            return []
        if not isinstance(toc, list):
            toc = list(toc)
        items: list[tuple[int, str, int, int]] = []
        for item in toc:
            try:
                fields = _toc_item_fields(item)
            finally:
                _safe_close(item)
            if fields is not None:
                items.append(fields)
        return items
    except Exception:
        return None
    finally:
        _safe_close(doc)


def _derive_levels(entries: list[tuple[int, str, int, int]]) -> list[tuple[int, str, int]]:
    """Reconstruct levels for entries marked 0 (v5 TOC, no explicit levels).

    Walks the document-order list with each bookmark's subtree count
    (``get_count()``): an entry contained in the open subtree of the nearest
    enclosing earlier entry is one level deeper; otherwise it returns to the
    enclosing level. A flat TOC (all counts 0) stays level 1. Explicit levels
    (v4) are kept as-is. Malformed containment (count/page inconsistency)
    degrades gracefully to flat.
    """
    out: list[tuple[int, str, int]] = []
    stack: list[tuple[int, int, int]] = []  # (index, start_page, level)
    for i, (level, title, page, _count) in enumerate(entries):
        if level >= 1:
            out.append((level, title, page))
            continue
        while stack and (i > stack[-1][0] + entries[stack[-1][0]][3] or page < stack[-1][1]):
            stack.pop()
        new_level = stack[-1][2] + 1 if stack else 1
        out.append((min(new_level, MAX_LEVEL), title, page))
        stack.append((i, page, new_level))
    return out


def _toc_to_entries(
    raw: list[tuple[int, str, int, int]], num_pages: int
) -> list[tuple[int, str, int]]:
    """Filter/clamp raw TOC items to ``[0, num_pages)`` and normalise order."""
    usable: list[tuple[int, str, int, int]] = []
    for level, title, page0, count in raw:
        if 0 <= page0 < num_pages:
            usable.append((level, title, page0 + 1, count))
    seen: set[tuple[int, str, int]] = set()
    deduped: list[tuple[int, str, int, int]] = []
    for level, title, page, count in usable:
        key = (level, title, page)
        if key not in seen:
            seen.add(key)
            deduped.append((level, title, page, count))
    return _derive_levels(deduped)


# --- source 2: conservative heading detector ------------------------------------


def _classify_structured(line: str) -> tuple[int, str] | None:
    """Structured heading prefixes (10-K / academic / report conventions)."""
    if _has_space_leader_page_number(line):  # TOC line: "PART I        4"
        return None
    m = _ITEM_RE.match(line)
    if m:
        title = _clean_title(f"Item {m.group(1)}. {m.group(2)}")
        if title and len(title) <= 140 and title[0].isalpha() and not _ends_with_page_number(title):
            return 1, title
        return None
    m = _CHAPTER_RE.match(line)
    if m:
        title = _clean_title(f"Chapter {m.group(1)}. {m.group(2)}")
        if title and len(title) <= 140 and not _ends_with_page_number(title):
            return 1, title
        return None
    m = _APPENDIX_RE.match(line)
    if m:
        rest = m.group(2).strip()
        title = _clean_title(f"Appendix {m.group(1)}" + (f": {rest}" if rest else ""))
        if title and len(title) <= 140 and not _ends_with_page_number(title):
            return 1, title
        return None
    m = _PART_RE.match(line)
    if m:
        rest = m.group(2).strip()
        if rest and (rest[0].islower() or rest.isdigit()):  # prose / TOC page no.
            return None
        title = _clean_title(f"PART {m.group(1)}" + (f": {rest}" if rest else ""))
        if title and len(title) <= 140:
            return 1, title
        return None
    m = _NUMBERED_RE.match(line)
    if m:
        # Keep the number in the title ("1 Introduction", "2.1 The OCEAN Model"),
        # matching how PDF bookmarks are usually written.
        title = _clean_title(f"{m.group(1)} {m.group(2)}")
        level = m.group(1).count(".") + 1
        # A real section title is not a list item or a number: the name part
        # starts with a letter, has no colon, is short, and does not end with
        # sentence punctuation (long sentence-like lines are list items).
        if (
            title
            and len(title) <= 60
            and ":" not in title
            and m.group(2).strip()[:1].isalpha()
            and not title.endswith((".", "?", "!"))
        ):
            return min(level, MAX_LEVEL), title
    return None


def _is_all_caps(line: str) -> bool:
    words = line.split()
    if not (1 <= len(words) <= 8) or len(line) > MAX_STANDALONE_LINE_CHARS:
        return False
    if len(words) == 1 and line.strip().lower() not in _STANDALONE_ONE_WORD:
        return False
    if words[0][:1].isdigit():  # running headers such as "2021 FORM 10-K 12"
        return False
    if words[-1].isdigit():  # table total rows such as "TOTAL 723"
        return False
    letters = [c for c in line if c.isalpha()]
    if len(letters) < 4 or any(c.islower() for c in letters):
        return False
    return any(sum(c.isalpha() for c in word) >= 3 for word in words)


def _is_title_case(line: str, lines: Sequence[str], index: int) -> bool:
    words = line.split()
    if not (1 <= len(words) <= 10) or len(line) > MAX_STANDALONE_LINE_CHARS:
        return False
    if len(words) == 1:
        return line.strip().lower() in _STANDALONE_ONE_WORD
    if line[-1] in ".!?:" or ":" in line or "|" in line:
        return False
    if words[-1].isdigit():  # TOC rows such as "PART I 4"
        return False
    first = words[0]
    if first.lower() in _TITLE_REJECT_STARTERS or (first[:1].isdigit() and first.isalnum()):
        return False
    alpha_words = [w for w in words if any(c.isalpha() for c in w)]
    if len(alpha_words) < 2:
        return False
    upper = 0
    for word in alpha_words:
        lead = next(c for c in word if c.isalpha())
        if lead.isupper():
            upper += 1
        elif lead.lower() not in _TITLE_CONNECTIVES:
            return False
    if upper * 10 < len(alpha_words) * 7:  # fewer than 70% initial caps
        return False
    # A wrapped sentence continuation starts with a lowercase letter; a real
    # heading is followed by a new sentence (or another heading line).
    for j in range(index + 1, len(lines)):
        nxt = lines[j].strip()
        if nxt:
            return not nxt[0].islower()
    return True


def _classify_standalone(line: str, lines: Sequence[str], index: int) -> tuple[int, str] | None:
    if _is_all_caps(line):
        return 1, _clean_title(line)
    if _is_title_case(line, lines, index):
        return 1, _clean_title(line)
    return None


def _detect_headings(pages: Sequence[tuple[int, str]]) -> list[tuple[int, str, int]]:
    """Fallback detector over extracted page text (document order)."""
    entries: list[tuple[int, str, int]] = []
    last_title = ""
    for page, text in pages:
        if not isinstance(text, str) or not text:
            continue
        lines = text.splitlines()
        per_page = 0
        for i, raw in enumerate(lines):
            line = raw.strip()
            if not line or len(line) > MAX_STRUCTURED_LINE_CHARS:
                continue
            if any(ord(c) < 32 or ord(c) == 127 for c in line):  # CMap/binary garbage
                continue
            candidate = _classify_structured(line)
            if candidate is None and len(line) <= MAX_STANDALONE_LINE_CHARS:
                candidate = _classify_standalone(line, lines, i)
            if candidate is None:
                continue
            level, title = candidate
            if not title or title == last_title:  # running headers repeat
                continue
            entries.append((level, title, page))
            last_title = title
            per_page += 1
            if per_page >= MAX_HEADINGS_PER_PAGE:
                break
    return entries


# --- assembly ---------------------------------------------------------------------


def _finalize(entries: list[tuple[int, str, int]], num_pages: int) -> list[OutlineEntry]:
    """Cap at :data:`MAX_OUTLINE_ENTRIES`; compute inclusive end pages.

    Each entry's ``end_page`` is bounded by the next sibling-or-above entry
    (an entry of a shallower or equal level starting later), else the last
    page of the document.
    """
    if not entries:
        return []
    entries = entries[:MAX_OUTLINE_ENTRIES]
    out: list[OutlineEntry] = []
    for i, (level, title, start) in enumerate(entries):
        end = num_pages
        for j in range(i + 1, len(entries)):
            if entries[j][0] <= level:
                end = min(end, entries[j][2] - 1)
                break
        out.append(OutlineEntry(max(1, level), title, start, max(start, min(end, num_pages))))
    return out


def outline_for_pdf(raw_bytes: bytes, pages: Sequence[tuple[int, str]]) -> list[OutlineEntry]:
    """Deterministic outline for one PDF: bookmarks, else heading detection.

    ``pages`` is the already-extracted ``(1-based page, text)`` list, used only
    for the heading fallback (no re-extraction). Returns an empty list when
    the flag is off, the input is empty, or anything fails.
    """
    if not enabled():
        return []
    try:
        page_nums = [n for n, _ in pages if isinstance(n, int) and n >= 1]
        if not page_nums:
            return []
        num_pages = max(page_nums)
        raw_toc: list[tuple[int, str, int, int]] | None = None
        pdfium = _pdfium_module()
        if pdfium is not None:
            raw_toc = _toc_entries(pdfium, raw_bytes)
        entries = _toc_to_entries(raw_toc, num_pages) if raw_toc else _detect_headings(pages)
        return _finalize(entries, num_pages)
    except Exception:
        return []


def page_sections(outline: Sequence[OutlineEntry]) -> dict[int, str]:
    """Map each covered 1-based page to its nearest (last-started) active title."""
    sections: dict[int, str] = {}
    if not outline:
        return sections
    entries = sorted(outline, key=lambda e: e.start_page)
    active: list[OutlineEntry] = []
    for page in range(1, max(e.end_page for e in entries) + 1):
        while active and active[0].end_page < page:
            active.pop(0)
        for entry in entries:
            if entry.start_page == page:
                active.append(entry)
        if active:
            sections[page] = active[-1].title
    return sections
