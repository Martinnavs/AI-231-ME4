"""File cards: per-file metadata summary built at ingest time."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from voice_agent.rag.docindex import Chunk

MAX_SECTIONS = 20
MAX_ENTITIES = 25
MAX_CARD_BYTES = 2048

_TABULAR_KINDS = frozenset({"csv", "tsv", "xlsx", "xls"})

_DATE_RE1 = re.compile(r"\b(19|20)\d{2}[-/](0[1-9]|1[0-2])[-/](0[1-9]|[12]\d|3[01])\b")
_DATE_RE2 = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}\b",
    re.I,
)
_ENTITY_RE = re.compile(r"(?<!^)[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]+)*|[A-Z]{3,}")
_MONTH_MAP = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


@dataclass
class FileCard:
    rel_key: str
    title: str
    kind: str
    sections: list[str] = field(default_factory=list)
    table_columns: list[str] = field(default_factory=list)
    top_entities: list[str] = field(default_factory=list)
    date_min: str | None = None
    date_max: str | None = None
    row_count: int = 0
    chunk_count: int = 0


def build_card(
    rel_key: str,
    chunks: list[Chunk],
    *,
    kind: str,
) -> FileCard:
    """Build a FileCard from parsed chunks (static text analysis only)."""
    if not chunks:
        return FileCard(rel_key=rel_key, title="", kind=kind)

    # Title
    title = _extract_title(chunks, kind, rel_key)

    # Sections
    sections = _extract_sections(chunks)

    # Table columns
    table_columns = _extract_table_columns(chunks, kind)

    # Entities
    top_entities = _extract_entities(chunks)

    # Date range
    date_min, date_max = _extract_dates(chunks)

    # Row count
    row_count = _count_rows(chunks, kind)

    # Chunk count
    chunk_count = len(chunks)

    return FileCard(
        rel_key=rel_key,
        title=title,
        kind=kind,
        sections=sections,
        table_columns=table_columns,
        top_entities=top_entities,
        date_min=date_min,
        date_max=date_max,
        row_count=row_count,
        chunk_count=chunk_count,
    )


def card_to_json(card: FileCard) -> str:
    """Compact JSON, capped at MAX_CARD_BYTES (truncate sections if needed)."""
    data = {
        "rel_key": card.rel_key,
        "title": card.title,
        "kind": card.kind,
        "sections": card.sections,
        "table_columns": card.table_columns,
        "top_entities": card.top_entities,
        "date_min": card.date_min,
        "date_max": card.date_max,
        "row_count": card.row_count,
        "chunk_count": card.chunk_count,
    }
    text = json.dumps(data, separators=(",", ":"))
    if len(text.encode("utf-8")) <= MAX_CARD_BYTES:
        return text
    # Truncate sections to fit
    half = len(card.sections)
    while half > 0 and len(text.encode("utf-8")) > MAX_CARD_BYTES:
        half = max(0, half // 2)
        data["sections"] = card.sections[:half]
        text = json.dumps(data, separators=(",", ":"))
    return text


# ---- private helpers ----


# Title extraction (ticket 339, defect 2): the first meaningful heading or
# line of page 1. Page markers ("page 1", "[OCR] p. 3"), URLs, copyright
# lines, and the known 10-K cover-page boilerplate are skipped; a raw text
# line must look like a title (>= 2 words, or >= 8 chars with a digit) while
# parser-provided section headings are trusted as-is. A short raw-text title
# is joined with the following meaningful lines (max 3, capped at 140 chars).
TITLE_MAX_CHARS = 140
TITLE_JOIN_TARGET = 20
TITLE_MAX_JOIN = 3
TITLE_MAX_CANDIDATES = 16
TITLE_CHUNK_SAMPLE = 4

_TITLE_PAGE_MARKER_RE = re.compile(
    r"^(?:\[ocr\]\s*)?(?:page|p)\.?\s*\d+(?:\s*(?:of|/)\s*\d+)?(?:\s*\[ocr\])?$", re.I
)
# The OCR ingest locator ("harbor_cafe_receipt.jpg [OCR]", "page 10 / image 4 [OCR]")
# is parser text, not a document name (ticket 352): the title must come from the
# content. The [OCR] marker is what distinguishes it from the text/md parser's
# bare-filename header convention (ticket 339), which is kept.
_TITLE_OCR_LOCATOR_RE = re.compile(
    r"^\s*(?:\[ocr\]\s+)?\S+?\.\w{1,8}\s*\[ocr\]\s*$"
    r"|^\s*(?:page|p)\.?\s*\d+(?:\s*/\s*(?:image|img|figure|fig)\.?\s*\d+)?\s*\[ocr\]\s*$",
    re.IGNORECASE,
)
_TITLE_URL_RE = re.compile(r"^(?:https?://|www\.)\S+", re.I)
_TITLE_GENERATED_HEADER_RE = re.compile(r">\s*p{1,2}\.\s*\d+$", re.I)
_TITLE_CHECKBOX_RE = re.compile(r"^[xo☑☒]\s+")
_TITLE_BOILERPLATE: frozenset[str] = frozenset(
    {
        "table of contents",
        "contents",
        "united states",
        "securities and exchange commission",
        "washington, d.c. 20549",
        "mark one",
        "all rights reserved",
        "confidential",
    }
)
_TITLE_SKIP_PREFIXES: tuple[str, ...] = (
    "annual report pursuant to",
    "transition report pursuant to",
    "for the fiscal year",
    "for the transition period",
    "indicate by check mark",
    "as of",
)


def _clean_title_line(line: str) -> str | None:
    """A line worth considering as a title (cleaned), or ``None`` when it is
    a page marker, URL, junk, or known cover-page boilerplate."""
    s = line.strip()
    if not s or _TITLE_URL_RE.match(s):
        return None
    s = re.sub(r"\[ocr\]", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"_{3,}", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    if not s or s.isdigit():
        return None
    low = s.lower()
    low = _TITLE_CHECKBOX_RE.sub("", low).strip(" .")
    low = low.strip("()").strip(" .")
    if not low:
        return None
    if _TITLE_PAGE_MARKER_RE.fullmatch(low):
        return None
    if _TITLE_GENERATED_HEADER_RE.search(low):
        return None
    if low in _TITLE_BOILERPLATE:
        return None
    if any(low.startswith(p) for p in _TITLE_SKIP_PREFIXES):
        return None
    if low.startswith("#"):  # markdown heading: keep the text, drop the hashes
        s = s.lstrip("#").strip()
        if not s:
            return None
    # OCR garbage: a line made entirely of doubled characters
    # ("NNEEBBRRAASSKKAA HHIISSTTOORRIICC") is a scan artifact, not a title.
    compact = re.sub(r"\s+", "", low)
    if (
        len(compact) >= 6
        and len(compact) % 2 == 0
        and all(compact[i] == compact[i + 1] for i in range(0, len(compact), 2))
    ):
        return None
    # OCR garbage (no real letters) is never a title.
    letters = sum(1 for ch in low if ch.isalpha())
    if letters < 2 or letters * 4 < len(low):
        return None
    return s[:200]


def _title_line_ok(line: str, *, structural: bool) -> bool:
    """A parser-provided heading (section) is trusted as-is; a raw text line
    must look like a title: >= 2 words, or >= 8 chars containing a digit."""
    if structural:
        return True
    return len(line.split()) >= 2 or (len(line) >= 8 and any(ch.isdigit() for ch in line))


def extract_title_from_chunks(chunks: Sequence[Chunk], rel_key: str) -> str:
    """The first meaningful heading/line of a document's first pages
    (ticket 339, defect 2), shared by the ingest-time card title and the
    v2 routing title channel (see ``DbIndex._v2_file_title``). Skips page
    markers and ``[OCR]`` tags, the OCR ingest locator section
    ("<file> [OCR]", ticket 352), generated ``file > p. N`` page headers,
    URLs, and known cover-page boilerplate; a bare filename header (the
    text/md parser convention) is kept, so text-file card titles are
    exactly what they were before this fix while PDFs (whose header is the
    generated page marker) get their first meaningful page-1 line. Falls
    back to ``rel_key``."""
    if not chunks:
        return rel_key
    candidates: list[str] = []
    structural = False
    seen: set[str] = set()

    def _add(line: str, is_structural: bool) -> bool:
        """Try ``line`` as the next title candidate. Returns False only when
        the candidate list is full (stop scanning); rejected/seen lines
        return True so the scan continues."""
        nonlocal structural
        if len(candidates) >= TITLE_MAX_CANDIDATES:
            return False
        if is_structural and _TITLE_OCR_LOCATOR_RE.match(line):
            # the OCR ingest section ("<file> [OCR]") is the file's locator, not a
            # title (ticket 352): keep scanning, the content lines stand
            return True
        s = _clean_title_line(line)
        if s is None or not _title_line_ok(s, structural=is_structural):
            return True
        key = s.casefold()
        if key in seen:
            return True
        seen.add(key)
        if is_structural and not candidates:
            structural = True
        candidates.append(s)
        return len(candidates) < TITLE_MAX_CANDIDATES

    for c in chunks[:TITLE_CHUNK_SAMPLE]:
        for line in (c.section or "", c.header or ""):
            if line.strip() and not _add(line, is_structural=True):
                break
        if len(candidates) >= TITLE_MAX_CANDIDATES:
            break
        for line in (c.text or "").splitlines():
            if not _add(line, is_structural=False):
                break
        if len(candidates) >= TITLE_MAX_CANDIDATES:
            break
    if not candidates:
        return rel_key
    if structural:
        return candidates[0][:TITLE_MAX_CHARS]
    title = candidates[0]
    if len(title) < TITLE_JOIN_TARGET:
        for extra in candidates[1:TITLE_MAX_JOIN]:
            if len(title) >= TITLE_JOIN_TARGET:
                break
            title = f"{title} {extra}"
    return title[:TITLE_MAX_CHARS]


def _extract_title(chunks: list[Chunk], kind: str, rel_key: str) -> str:
    # Tabular: use filename
    if kind in _TABULAR_KINDS:
        base = rel_key.rsplit(".", 1)[0] if "." in rel_key else rel_key
        return base.rsplit("/", 1)[-1]

    # Presentation: first slide title text
    if kind in ("pptx", "ppt"):
        for c in chunks:
            if c.text.strip():
                return c.text.strip().split("\n")[0]
        return rel_key

    # Document: first meaningful heading/line of page 1 (ticket 339)
    return extract_title_from_chunks(chunks, rel_key)


def _extract_sections(chunks: list[Chunk]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for c in chunks:
        s = (c.section or "").strip()
        if s and s not in seen:
            seen.add(s)
            result.append(s)
            if len(result) >= MAX_SECTIONS:
                break
    return result


def _extract_table_columns(chunks: list[Chunk], kind: str) -> list[str]:
    if kind not in _TABULAR_KINDS or not chunks:
        return []
    text = chunks[0].text.strip()
    if not text:
        return []
    # Try to parse header row
    sep = "," if kind in ("csv",) else "\t" if kind == "tsv" else ","
    cols = [c.strip() for c in text.split(sep)]
    return [c for c in cols if c][:20]


def _extract_entities(chunks: list[Chunk]) -> list[str]:
    from collections import Counter

    counter: Counter[str] = Counter()
    sample = chunks[:5]
    for c in sample:
        text = c.text
        if not text:
            continue
        # Process line by line to handle ^ anchor
        for line in text.split("\n"):
            entities = _ENTITY_RE.findall(line)
            for e in entities:
                e = e.strip()
                if len(e) >= 3:
                    counter[e] += 1
    return [e for e, _ in counter.most_common(MAX_ENTITIES)]


def _extract_dates(
    chunks: list[Chunk],
) -> tuple[str | None, str | None]:
    from datetime import date

    dates: list[date] = []
    for c in chunks:
        text = c.text
        if not text:
            continue
        for m in _DATE_RE1.finditer(text):
            try:
                y, mo, d = m.group(0).replace("/", "-").split("-")
                dates.append(date(int(y), int(mo), int(d)))
            except (ValueError, OverflowError):
                pass
        for m in _DATE_RE2.finditer(text):
            try:
                parts = m.group(0)
                month_str = parts[0:3].lower()
                month = _MONTH_MAP.get(month_str)
                if month is None:
                    continue
                nums = re.findall(r"\d+", parts)
                if len(nums) >= 2:
                    dates.append(date(int(nums[1]), month, int(nums[0])))
            except (ValueError, OverflowError, IndexError):
                pass

    if not dates:
        return None, None
    mn = min(dates)
    mx = max(dates)
    return mn.isoformat(), mx.isoformat()


def _count_rows(chunks: list[Chunk], kind: str) -> int:
    if kind in _TABULAR_KINDS:
        # Data chunks = all except the header chunk (index 0)
        return max(0, len(chunks) - 1)
    # Count distinct pages
    pages: set[int | None] = set()
    for c in chunks:
        if c.page is not None:
            pages.add(c.page)
    return len(pages)
