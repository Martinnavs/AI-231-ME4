"""Read-only reader over an ingest DB (ticket 107).

Opens a pre-built sqlite DB + FTS5 sibling from ``voice_agent.rag.ingest`` and
exposes the same search/records/failures interface as ``DocIndex``.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from doc_chat.corpus import tokenize
from voice_agent.rag.docindex import (
    HEADER_WEIGHT,
    Chunk,
    FileRecord,
    RefreshReport,
    _tokenize_header,
    select_results,
)
from voice_agent.rag.file_cards import extract_title_from_chunks
from voice_agent.rag.fts5 import (
    _build_match_query,
    _match_terms,
)
from voice_agent.rag.fts5_store import (
    DEFAULT_COLUMNS,
    DEFAULT_TOKENIZER,
    Fts5Store,
)
from voice_agent.rag.ingest import INGEST_SCHEMA_VERSION

GREP_STOP: frozenset[str] = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "if",
        "in",
        "into",
        "is",
        "it",
        "no",
        "not",
        "of",
        "on",
        "or",
        "such",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "will",
        "with",
    ]
)
GREP_STOP = GREP_STOP | frozenset(
    ["what", "which", "according", "documents", "document", "file", "many", "much"]
)
ORDINAL_RE = re.compile(r"\b(first|earliest|last|latest|final|oldest|newest|most recent)\b", re.I)
TEXTLIKE = {".csv", ".tsv", ".log", ".txt", ".md", ".ini", ".toml", ".json"}
MAX_GREP_BYTES = 64 * 1024 * 1024  # 64 MiB
_IDENTIFY_CUE = re.compile(r"\bwhich\s+(?:other\s+)?files?\s+(?:are|is)\b", re.IGNORECASE)
_DOC_CUE_TERMS = frozenset({"file", "files", "document", "documents", "note", "notes"})

# --- lexical routing v2 (ticket 339) -------------------------------------------
# Three independent switches, all OFF by default (the ``route_v2`` DbIndex
# argument, or the DOC_ROUTE_V2 environment variable when the argument is
# None). Each is measured alone by scripts/eval_routing.py --route v2:<name>.

ROUTE_V2_SWITCHES: frozenset[str] = frozenset({"length", "fuzzy", "title"})
#: v2 length rule: query terms found on other pages of a file (scattered
#: matches, not co-located with the best page) keep this fraction of their
#: corpus IDF in the file score. 0.0 = page-local only: the scattered hits
#: ARE the length bias, so they count nothing. One adjustment round on dev
#: (ticket 339): 0.5 -> 0.0 kept R@1/R@10 and lost the same single row
#: (q0142) but raised R@3 0.817 -> 0.841 and MRR 0.781 -> 0.783.
V2_SCATTER_DISCOUNT = 0.0
#: v2 fuzzy rescue: a substituted vocabulary term counts with this fraction
#: of its corpus IDF.
V2_FUZZY_IDF_DISCOUNT = 0.7
#: v2 fuzzy rescue: minimum query-term length (shorter OOV words are too
#: ambiguous to rewrite).
V2_FUZZY_MIN_TERM_LEN = 4
#: v2 fuzzy rescue: terms of at least this length also get edit distance 2.
V2_FUZZY_D2_MIN_LEN = 8
#: v2 fuzzy rescue: the distance-2 scan is bounded to length-bucket pools of
#: at most this many terms (the four buckets L-2..L+2), so the fuzzy budget
#: (< 5 ms per query on a 500-file corpus) holds even on large corpora.
#: Distance-1 rescue is unaffected by the cap.
V2_FUZZY_D2_MAX_POOL = 16000
#: v2 fuzzy rescue: how many first chunks of a file the title is read from.
V2_TITLE_CHUNKS = 4
#: v2 fuzzy rescue: how many candidate lines the title scan keeps.
V2_TITLE_MAX_LINES = 16

#: Context budget for a page-less file above ``whole_max_chars`` in ``doc_context`` (the best
#: chunks for the query, merged into windows): the order of size of a 20-page window.
PAGELESS_WINDOW_CHARS = 60_000

_FUZZY_ALPHA = "abcdefghijklmnopqrstuvwxyz0123456789"
_FUZZY_BIT: dict[str, int] = {ch: 1 << i for i, ch in enumerate(_FUZZY_ALPHA)}


def parse_route_v2(spec: bool | str | None) -> frozenset[str]:
    """Resolve the v2 routing switch set (ticket 339).

    ``None`` reads the ``DOC_ROUTE_V2`` environment variable; a bool is a
    plain on/off; a string accepts ``1``/``on``/``v2``/``all`` (every
    switch), ``0``/``off``/``""`` (none), or a comma list of switch names
    with an optional ``v2:`` prefix (``"v2:length"``, ``"length,fuzzy"``).
    An unknown switch name raises ValueError.
    """
    if spec is None:
        spec = os.environ.get("DOC_ROUTE_V2", "")
    if spec is True:
        return ROUTE_V2_SWITCHES
    if spec is False:
        return frozenset()
    if not isinstance(spec, str):
        raise TypeError(f"route_v2 must be a bool, a str, or None, got {type(spec).__name__}")
    parts = [p.strip() for p in spec.strip().lower().split(",") if p.strip()]
    out: set[str] = set()
    for part in parts:
        if part.startswith("v2:"):
            part = part[3:]
        if part in ("0", "off"):
            continue
        if part in ("1", "on", "all", "v2"):
            out |= set(ROUTE_V2_SWITCHES)
            continue
        if part not in ROUTE_V2_SWITCHES:
            raise ValueError(
                f"unknown route v2 switch {part!r} "
                f"(want {', '.join(sorted(ROUTE_V2_SWITCHES))} or v2)"
            )
        out.add(part)
    return frozenset(out)


# --- per-file retrieval cards (ticket 360) ----------------------------------------
# A card per file (its real title, aliases, a 1-2 sentence summary and the
# questions the file answers) is indexed as its OWN weighted lexical field in
# the file ranking: the IDF-weighted overlap of the query terms with the
# card's tokens, at ``cards_weight`` of the body channel's weight (the body
# channel counts full IDF). The terms come from the DOCUMENT, not the query -
# the ticket 345 lesson. OFF by default: ``cards_v2=None`` reads the
# DOC_CARDS_V2 environment variable, off values keep today's ranking exactly.
#
# Source spec (argument or env):
#   None | False | "0" | "off" | ""            off
#   True | "auto" | "on"                       the ``file_cards_v2`` table in
#                                              the corpus DB, else the sidecar
#                                              <db>.cards.jsonl next to it
#   a number / numeric string                  "auto" source at that weight
#   a path (jsonl or a corpus DB with the
#    ``file_cards_v2`` table)                  explicit source, weight 1.0
#: the corpus-DB table holding the cards (file, title, aliases, summary,
#: questions; aliases/questions are JSON arrays).
CARDS_V2_TABLE = "file_cards_v2"
#: sidecar JSONL name next to the corpus DB for the "auto" source.
CARDS_V2_SIDECAR_SUFFIX = ".cards.jsonl"
_CARDS_OFF_STRS = frozenset({"", "0", "off", "false", "no"})
_CARDS_AUTO_STRS = frozenset({"auto", "on", "true", "yes", "1"})


def parse_cards_v2(spec: bool | str | Path | float | None) -> tuple[str | Path | None, float]:
    """Resolve the cards_v2 source spec to ``(source, weight)``.

    ``source`` is None (off), the string ``"auto"``, or a jsonl/DB path.
    A bare number (or numeric string) means the auto source at that weight.
    """
    if spec is None:
        spec = os.environ.get("DOC_CARDS_V2") or None
    if spec is None or spec is False:
        return None, 1.0
    if spec is True:
        return "auto", 1.0
    if isinstance(spec, (float, int)):
        weight = float(spec)
    elif isinstance(spec, (str, Path)):
        s = str(spec).strip()
        if s.lower() in _CARDS_OFF_STRS:
            return None, 1.0
        if s.lower() in _CARDS_AUTO_STRS:
            return "auto", 1.0
        try:
            return "auto", float(s)
        except ValueError:
            return Path(s), 1.0
    else:
        raise TypeError(
            f"cards_v2 must be a bool, a str/Path, a number, or None, got {type(spec).__name__}"
        )
    if weight <= 0:
        return None, 1.0
    return "auto", weight


def _card_tokens(
    title: str, aliases: list[str], summary: str, questions: list[str]
) -> frozenset[str]:
    """All tokens of the card text (the whole field is indexed as one bag)."""
    toks: set[str] = set()
    for part in [title, summary, " ".join(aliases), " ".join(questions)]:
        if part:
            toks.update(tokenize(part))
    return frozenset(toks)


def load_cards_from_table(conn: sqlite3.Connection) -> dict[str, frozenset[str]]:
    """rel_key -> card token set, from a ``file_cards_v2`` table of
    (file, title, aliases, summary, questions); aliases/questions are JSON
    arrays. Returns {} when the table is absent or empty."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (CARDS_V2_TABLE,),
    ).fetchone()
    if row is None:
        return {}
    out: dict[str, frozenset[str]] = {}
    for f, title, aliases, summary, questions in conn.execute(
        f"SELECT file, title, aliases, summary, questions FROM {CARDS_V2_TABLE}"
    ):
        try:
            al = json.loads(aliases) if aliases else []
            qs = json.loads(questions) if questions else []
            al = [str(x) for x in al] if isinstance(al, list) else []
            qs = [str(x) for x in qs] if isinstance(qs, list) else []
        except ValueError:
            al, qs = [], []
        toks = _card_tokens(str(title or ""), al, str(summary or ""), qs)
        if toks:
            out[str(f)] = toks
    return out


def load_cards_from_jsonl(path: Path) -> dict[str, frozenset[str]]:
    """rel_key -> card token set from a cards JSONL (one line per file with
    file/title/aliases/summary/questions - the scripts/gen_file_cards.py
    cache format; extra keys are ignored)."""
    out: dict[str, frozenset[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        f = str(row.get("file") or "").strip()
        if not f:
            continue
        toks = _card_tokens(
            str(row.get("title") or ""),
            [str(x) for x in (row.get("aliases") or [])]
            if isinstance(row.get("aliases"), list)
            else [],
            str(row.get("summary") or ""),
            [str(x) for x in (row.get("questions") or [])]
            if isinstance(row.get("questions"), list)
            else [],
        )
        if toks:
            out[f] = toks
    return out


def load_card_tokens(db: Path, source: str | Path) -> dict[str, frozenset[str]]:
    """The cards for a corpus DB from a resolved source: a jsonl path, a DB
    path (its ``file_cards_v2`` table), or "auto" (the corpus DB's own table,
    else the <db>.cards.jsonl sidecar next to it). Raises DbIndexError when
    the source is given but nothing is found."""
    if source == "auto":
        table = load_cards_from_table(_ro_conn(db))
        if table:
            return table
        sidecar = Path(db).with_name(Path(db).name + CARDS_V2_SIDECAR_SUFFIX)
        if sidecar.is_file():
            table = load_cards_from_jsonl(sidecar)
            if table:
                return table
        raise DbIndexError(
            f"cards_v2 auto source not found for {db}: no {CARDS_V2_TABLE} table "
            f"and no {sidecar.name} sidecar"
        )
    path = Path(source)
    if not path.exists():
        raise DbIndexError(f"cards_v2 source not found: {path}")
    if path.suffix == ".jsonl":
        table = load_cards_from_jsonl(path)
    else:
        table = load_cards_from_table(_ro_conn(path))
    if not table:
        raise DbIndexError(f"cards_v2 source has no cards: {path}")
    return table


def _ro_conn(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _osa_at_most(a: str, b: str, k: int) -> bool:
    """True when the optimal-string-alignment (Damerau) distance of
    ``a``/``b`` is <= ``k`` (a transposition of adjacent chars counts as
    one edit), with row-wise early exit."""
    la, lb = len(a), len(b)
    if abs(la - lb) > k:
        return False
    prev2 = list(range(la + 1))
    prev = list(range(la + 1))
    for i in range(1, lb + 1):
        cur = [i] + [0] * la
        row_min = i
        for j in range(1, la + 1):
            best = min(
                prev[j] + 1,
                cur[j - 1] + 1,
                prev[j - 1] + (0 if b[i - 1] == a[j - 1] else 1),
            )
            if i > 1 and j > 1 and b[i - 1] == a[j - 2] and b[i - 2] == a[j - 1]:
                best = min(best, prev2[j - 2] + 1)
            cur[j] = best
            if best < row_min:
                row_min = best
        if row_min > k:
            return False
        prev2, prev = prev, cur
    return prev[la] <= k


def _ed1_candidates(term: str, vocab: set[str]) -> set[str]:
    """Every vocabulary term at edit distance exactly <= 1 from ``term``
    (substitution, insertion, deletion, or one adjacent transposition), by
    generating the edits and set-membership-testing them (O(len) work per
    edit, independent of the corpus size)."""
    out: set[str] = set()
    L = len(term)
    for i in range(L):
        c = term[:i] + term[i + 1 :]
        if c in vocab:
            out.add(c)
    for i in range(L - 1):
        if term[i] != term[i + 1]:
            c = term[:i] + term[i + 1] + term[i] + term[i + 2 :]
            if c in vocab:
                out.add(c)
    for i, orig in enumerate(term):
        pre, post = term[:i], term[i + 1 :]
        for ch in _FUZZY_ALPHA:
            if ch != orig:
                c = pre + ch + post
                if c in vocab:
                    out.add(c)
    for ch in _FUZZY_ALPHA:
        for i in range(L + 1):
            c = term[:i] + ch + term[i:]
            if c in vocab:
                out.add(c)
    return out


def _common_chars(a: str, b: str) -> int:
    """Size of the common character multiset of ``a`` and ``b`` (cheap O(len)
    pre-filter: an edit-distance-<=2 pair always shares at least
    ``min(len(a), len(b)) - 2`` characters)."""
    counts: dict[str, int] = {}
    for ch in a:
        counts[ch] = counts.get(ch, 0) + 1
    n = 0
    for ch in b:
        c = counts.get(ch, 0)
        if c:
            counts[ch] = c - 1
            n += 1
    return n


def fuzzy_candidates(
    term: str,
    vocab: set[str],
    by_len: dict[int, list[str]] | None = None,
    masks: dict[str, int] | None = None,
) -> list[str]:
    """The vocabulary terms to rescue an absent query term (ticket 339,
    defect 3): everything at edit distance 1 (transpositions included);
    when nothing is that close and ``len(term) >= V2_FUZZY_D2_MIN_LEN``,
    everything at distance 2, found by pre-filtering the length-bucketed
    pool (``by_len``; falls back to scanning ``vocab``) with a 3-piece
    substring check plus a shared-character check (a precomputed per-term
    bitmask when ``masks`` is given, else a common-multiset count) and
    confirmed by an exact OSA distance check. The pre-filters are complete
    for distance-<=2 pairs under the plain edits (substitution, insertion,
    deletion); the d2 path is a best-effort bonus rescue, so a pair whose
    transpositions happen to span piece boundaries can be missed.
    Deterministic: sorted list, empty when nothing is close enough."""
    near = _ed1_candidates(term, vocab)
    if near:
        return sorted(near)
    if len(term) < V2_FUZZY_D2_MIN_LEN:
        return []
    L = len(term)
    pool: list[str]
    if by_len is not None:
        pool = [t for d in (-2, -1, 1, 2) for t in by_len.get(L + d, ())]
    else:
        pool = sorted(vocab)
    if len(pool) > V2_FUZZY_D2_MAX_POOL:
        return []  # budget guard: distance 1 only on huge pools
    q = max(2, L // 3)
    pieces = (term[:q], term[q : 2 * q], term[2 * q :])
    if masks is not None:
        t_mask = 0
        for ch in term:
            t_mask |= _FUZZY_BIT.get(ch, 0)
        min_distinct = t_mask.bit_count() - 2
        out: list[str] = []
        for cand in pool:
            if (masks.get(cand, 0) & t_mask).bit_count() < min_distinct:
                continue
            if not any(p in cand for p in pieces):
                continue
            if _osa_at_most(term, cand, 2):
                out.append(cand)
        return out
    out = []
    for cand in pool:
        if not any(p in cand for p in pieces):
            continue
        if _common_chars(term, cand) < min(L, len(cand)) - 2:
            continue
        if _osa_at_most(term, cand, 2):
            out.append(cand)
    return out


def grep_terms(question: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", question.lower())
    terms: list[str] = []
    seen: set[str] = set()
    for t in tokens:
        if t in GREP_STOP or len(t) <= 1:
            continue
        key = t[:5]
        if key not in seen:
            seen.add(key)
            terms.append(key)
    return sorted(terms)


def grep_lines(text: str, question: str, top: int) -> list[str]:
    lines = text.split("\n")
    terms = grep_terms(question)
    if not terms:
        return []
    scored: list[tuple[int, int]] = []
    for i, line in enumerate(lines):
        low = line.lower()
        s = sum(1 for t in terms if t in low)
        if s > 0:
            scored.append((i, s))
    if not scored:
        return []
    best = sorted(scored, key=lambda x: (-x[1], x[0]))[:top]
    keep: set[int] = {0} | {idx for idx, _ in best}
    if ORDINAL_RE.search(question):
        mx = max(s for _, s in scored)
        good = sorted(
            (idx for idx, s in scored if s >= max(1, mx - 1)),
        )
        keep |= set(good[:3]) | set(good[-3:])
    return [f"L{i + 1}: {lines[i]}" for i in sorted(keep)]


# --- whole-document context (ticket 279, T2) ------------------------------------

#: Question cues for ratio/amount questions; when one is present, doc_context
#: always pins the pages that contain financial statements/tables.
_FIN_CUE_RE = re.compile(
    r"\b(?:ratio|margin|turnover|revenue|income|assets|liabilities|debt|dividend)s?\b",
    re.IGNORECASE,
)
_STATEMENT_PHRASES = (
    "balance sheet",
    "income statement",
    "statement of operations",
    "statement of cash flows",
    "cash flow statement",
    "financial statement",
    "statement of shareholders",
    "statement of equity",
    "consolidated statement",
    "condensed consolidated",
    "notes to the",
    "cost of sales",
    "cost of revenue",
    "total assets",
    "total liabilities",
)
_THOUSANDS_GROUP_RE = re.compile(r"\d{1,3}(?:,\d{3}){1,3}")

#: Ticket 281 (L1B): the big-file window pins at most this many financial-statement
#: pages (ranked by statement strength); the old code pinned EVERY matching page and
#: then truncated the union to the first ``max_pages_big`` page NUMBERS, which on a
#: 10-K kept the front-of-document pages and dropped the consolidated statements.
MAX_PINNED_STATEMENT_PAGES = 6


def has_financial_content(text: str) -> bool:
    """Heuristic: the page text is a financial statement or a data table."""
    low = text.lower()
    if any(phrase in low for phrase in _STATEMENT_PHRASES):
        return True
    money_lines = sum(
        1 for line in low.splitlines() if "$" in line or _THOUSANDS_GROUP_RE.search(line)
    )
    return money_lines >= 3


def _statement_rank(page_chunks: list[Chunk]) -> tuple[int, int]:
    """Sort key for pinned statement pages (ticket 281): more statement phrases
    first, then more money/thousands lines, then the lower page number."""
    low = "\n".join(c.text for c in page_chunks).lower()
    phrases = sum(1 for ph in _STATEMENT_PHRASES if ph in low)
    money = sum(1 for line in low.splitlines() if "$" in line or _THOUSANDS_GROUP_RE.search(line))
    return (-phrases, -money)


# Column layout written by ingest: (chunk_id, rel_key, ord, file_sha256,
# chunk_sha256, position, page, section, file_date, source, header, text,
# fmt, slide, sheet, canonical_sha256, converter, ocr_confidence)
_CHUNK_COLS = (
    "chunk_id, rel_key, ord, file_sha256, chunk_sha256, position, page,"
    " section, file_date, source, header, text, fmt, slide, sheet,"
    " canonical_sha256, converter, ocr_confidence"
)
_FILE_COLS = (
    "rel_key, status, error, kind, size, mtime_ns, ctime_ns,"
    " sha256, canonical_key, note, dates_json, n_chunks"
)


class DbIndexError(OSError):
    """Raised when the ingest DB cannot be opened."""


def _make_chunk(row: tuple[Any, ...]) -> Chunk:
    ocr_val = None
    if len(row) > 17 and row[17] is not None:
        try:  # noqa: SIM105
            ocr_val = float(row[17])
        except (ValueError, TypeError):
            pass
    return Chunk(
        id=str(row[0]),
        file_sha256=str(row[3]),
        chunk_sha256=str(row[4]),
        position=int(row[5]),
        page=int(row[6]) if row[6] is not None else None,
        section=str(row[7]) if row[7] else "",
        file_date=str(row[8]) if row[8] else "",
        source=str(row[9]),
        header=str(row[10]),
        text=str(row[11]),
        fmt=str(row[12]),
        slide=int(row[13]) if row[13] is not None else None,
        sheet=str(row[14]) if row[14] else None,
        canonical_sha256=str(row[15]) if row[15] else "",
        converter=str(row[16]) if row[16] else "",
        ocr_confidence=ocr_val,
    )


@dataclass(frozen=True)
class _FakeRetriever:
    """Minimal duck-type for ``index.retriever`` so ``docs_status`` works."""

    def status(self) -> str:
        return "fts5-db"


@dataclass(frozen=True, eq=False)
class _FileRanking:
    """One query's file-level ranking (ticket 338): the ranked
    ``(rel_key, score)`` pairs (best first) plus the per-term FTS5 hits and
    corpus IDF the big-file page window of ``doc_context`` reuses. ``fuzzy``
    (ticket 339, v2 only) is the ``(absent_term, substitute)`` pair list of
    the typo rescue; empty when the fuzzy switch is off or nothing was
    rescued."""

    order: tuple[tuple[str, float], ...]
    term_hits: dict[str, list[tuple[str, float]]]
    idf: dict[str, float]
    fuzzy: tuple[tuple[str, str], ...] = ()


class DbIndex:
    """Read-only document index backed by an ingest DB artifact."""

    def __init__(
        self,
        db: Path | str,
        *,
        raw_root: Path | None = None,
        route_v2: bool | str | None = None,
        cards_v2: bool | str | Path | float | None = None,
        cards_weight: float | None = None,
    ) -> None:
        # Ticket 374: accept relative DB paths — the path is later turned into
        # a file:// URI (Path.as_uri raises ValueError for relative paths).
        db = Path(db)
        if not db.is_absolute():
            db = db.resolve()
        self.folder = db.parent
        self._raw_root = raw_root
        #: v2 routing switches (ticket 339); empty = today's behaviour.
        self._route_v2 = parse_route_v2(route_v2)
        #: per-file retrieval cards (ticket 360): rel_key -> card token set,
        #: or None when the flag is off (then the ranking is byte-identical
        #: to the flag-less behaviour).
        self._cards_v2: dict[str, frozenset[str]] | None = None
        self._cards_v2_weight = 1.0
        self._cards_v2_source: str | None = None
        fts_db = db.with_name(db.name + ".fts")

        if not db.exists():
            raise DbIndexError(f"ingest DB not found: {db}")
        if not fts_db.exists():
            raise DbIndexError(f"FTS5 sibling not found: {fts_db}")

        # Validate meta
        self._meta = self._read_meta(db)
        if self._meta.get("complete") != "1":
            raise DbIndexError(f"ingest DB is incomplete (complete={self._meta.get('complete')!r})")
        sv = self._meta.get("schema_version", "")
        if sv != INGEST_SCHEMA_VERSION:
            raise DbIndexError(f"schema mismatch: expected {INGEST_SCHEMA_VERSION!r}, got {sv!r}")

        # Create missing indexes on already-built DBs (writable open only)
        if db.is_file() and db.parent.is_dir():
            try:
                rw = sqlite3.connect(str(db))
                try:
                    rw.execute(
                        "CREATE INDEX IF NOT EXISTS idx_chunk_rel_ord ON chunk_data(rel_key, ord)"
                    )
                    rw.execute("CREATE INDEX IF NOT EXISTS idx_images_status ON images(status)")
                    rw.commit()
                finally:
                    rw.close()
            except sqlite3.Error:
                pass

        # Open main DB read-only
        uri = db.as_uri() + "?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=30)
        self._conn.execute("PRAGMA query_only = ON")

        # Open FTS5 store — opened in rw mode but we never write
        tok = self._meta.get("tokenizer", DEFAULT_TOKENIZER)
        cols_str = self._meta.get("columns", "")
        if cols_str:
            self._cols = tuple(cols_str.split(","))
        else:
            self._cols = DEFAULT_COLUMNS
        self._fts = Fts5Store(fts_db, db.parent, tokenizer=tok, columns=self._cols)
        self._weights = (1.0, HEADER_WEIGHT)

        self._lock = threading.Lock()
        self._chunks_cache: tuple[Chunk, ...] | None = None
        # v2 routing (ticket 339): lazily built caches, only touched when a
        # v2 switch is on.
        self._v2_title_cache: dict[str, str] | None = None
        self._v2_vocab: set[str] | None = None
        self._v2_vocab_by_len: dict[int, list[str]] | None = None
        self._v2_vocab_mask: dict[str, int] | None = None
        self._v2_page_of: dict[str, int] | None = None

        # per-file cards (ticket 360); off by default, the DOC_CARDS_V2
        # environment variable when the argument is None.
        source, w = parse_cards_v2(cards_v2)
        if source is not None:
            if cards_weight is not None:
                w = float(cards_weight)
            self._cards_v2 = load_card_tokens(db, source)
            self._cards_v2_weight = w
            self._cards_v2_source = "auto" if source == "auto" else str(source)

    @property
    def cards_v2(self) -> dict[str, Any] | None:
        """The active cards_v2 field (source + weight), or None when off.
        Recorded by scripts/eval_routing.py in the run JSON."""
        if self._cards_v2 is None:
            return None
        return {
            "source": self._cards_v2_source,
            "weight": self._cards_v2_weight,
            "files": len(self._cards_v2),
        }

    @property
    def route_v2(self) -> frozenset[str]:
        """The active v2 routing switches (ticket 339); empty = default."""
        return self._route_v2

    @property
    def retriever(self) -> _FakeRetriever:
        return _FakeRetriever()

    @property
    def chunks(self) -> tuple[Chunk, ...]:
        with self._lock:
            if self._chunks_cache is None:
                rows = self._conn.execute(
                    f"SELECT {_CHUNK_COLS} FROM chunk_data ORDER BY ord"
                ).fetchall()
                self._chunks_cache = tuple(_make_chunk(r) for r in rows)
            return self._chunks_cache

    def search(
        self,
        query: str,
        k: int = 4,
        *,
        per_file_cap: int | None = None,
        adaptive_cap: bool = False,
        whole_files: int = 0,
        whole_max_chunks: int = 40,
    ) -> list[dict[str, Any]]:
        if k <= 0 or not query.strip():
            return []
        match = _build_match_query(query)
        if not match:
            return []
        q_tokens = set(tokenize(query))

        with self._lock:
            conn = self._conn
            limits = (64, 512, None)
            for idx, limit in enumerate(limits):
                hits = self._fts.query(match, limit=limit, weights=self._weights)
                if not hits:
                    return []
                hit_ids = [cid for cid, _ in hits]
                chunks_by_id = self._load_chunks(conn, hit_ids)
                ranked: Sequence[tuple[Chunk, float]] = [
                    (chunks_by_id[cid], score) for cid, score in hits if cid in chunks_by_id
                ]
                if not ranked:
                    return []
                results, filled = select_results(
                    ranked,
                    k,
                    q_tokens,
                    per_file_cap=per_file_cap,
                    adaptive_cap=adaptive_cap,
                    whole_files=whole_files,
                    whole_max_chunks=whole_max_chunks,
                )
                if filled or idx == len(limits) - 1:
                    return results
        return []

    def _load_chunks(self, conn: sqlite3.Connection, hit_ids: list[str]) -> dict[str, Chunk]:
        chunks: dict[str, Chunk] = {}
        batch_size = 500
        for i in range(0, len(hit_ids), batch_size):
            batch = hit_ids[i : i + batch_size]
            placeholders = ",".join("?" for _ in batch)
            sql = f"SELECT {_CHUNK_COLS} FROM chunk_data WHERE chunk_id IN ({placeholders})"
            rows = conn.execute(sql, batch).fetchall()
            for row in rows:
                chunks[str(row[0])] = _make_chunk(row)
        return chunks

    def _file_context_legacy(
        self,
        question: str,
        *,
        n_files: int = 3,
        whole_max_chars: int = 15_000,
        per_big: int = 4,
        grep_top: int = 20,
        rank_k: int = 300,
    ) -> list[dict[str, Any]]:
        """Original implementation kept for parity testing (remove after verification)."""
        ranked = self.search(question, rank_k, per_file_cap=rank_k)
        seen: set[str] = set()
        order: list[str] = []
        for p in ranked:
            src = p["source"]
            if src not in seen:
                seen.add(src)
                order.append(src)
        order = order[:n_files]

        file_chunks: dict[str, list[Chunk]] = {}
        file_date: dict[str, str] = {}
        for f in order:
            with self._lock:
                rows = self._conn.execute(
                    f"SELECT {_CHUNK_COLS} FROM chunk_data WHERE rel_key = ? ORDER BY ord",
                    (f,),
                ).fetchall()
            chunks = [_make_chunk(r) for r in rows]
            file_chunks[f] = chunks
            file_date[f] = chunks[0].file_date if chunks else ""

        passages: list[dict[str, Any]] = []
        for f in order:
            chunks = file_chunks[f]
            full = "\n".join(c.text for c in chunks)
            if len(full) <= whole_max_chars:
                passages.append(
                    {
                        "source": f,
                        "id": f"{f}#whole",
                        "section": "",
                        "page": None,
                        "file_date": file_date[f],
                        "text": full,
                        "score": 0.0,
                        "coverage": 0.0,
                        "part": "whole",
                    }
                )
            else:
                if grep_top > 0:
                    raw = self._get_source_text(f, full)
                    glines = grep_lines(raw, question, grep_top)
                    if glines:
                        passages.append(
                            {
                                "source": f,
                                "id": f"{f}#grep",
                                "section": "",
                                "page": None,
                                "file_date": file_date[f],
                                "text": "\n".join(glines),
                                "score": 0.0,
                                "coverage": 0.0,
                                "part": "grep",
                            }
                        )
                file_ranked = [p for p in ranked if p["source"] == f]
                for p in file_ranked[:per_big]:
                    passages.append(
                        {
                            "source": p["source"],
                            "id": p["id"],
                            "section": p["section"],
                            "page": p["page"],
                            "file_date": p["file_date"],
                            "text": p["text"],
                            "score": p["score"],
                            "coverage": p["coverage"],
                            "part": "chunk",
                        }
                    )
        return passages

    def file_context(
        self,
        question: str,
        *,
        n_files: int = 3,
        whole_max_chars: int = 15_000,
        per_big: int = 4,
        grep_top: int = 20,
        rank_k: int = 300,
    ) -> list[dict[str, Any]]:
        match = _build_match_query(question)
        if not match:
            return []

        hits = self._fts.query(match, limit=rank_k, weights=self._weights)
        if not hits:
            return []

        order: list[str] = []
        hits_by_file: dict[str, list[tuple[str, float]]] = {}
        for cid, score in hits:
            rk = cid.rsplit("#", 1)[0]
            if rk not in hits_by_file:
                if len(order) >= n_files:
                    continue
                order.append(rk)
                hits_by_file[rk] = []
            hits_by_file[rk].append((cid, score))

        passages: list[dict[str, Any]] = []
        for f in order:
            row = self._conn.execute(
                "SELECT SUM(length(text)), file_date FROM chunk_data WHERE rel_key = ?", (f,)
            ).fetchone()
            char_count = row[0] or 0
            file_date_val = row[1] or "" if row[1] else ""

            if char_count <= whole_max_chars:
                rows = self._conn.execute(
                    f"SELECT {_CHUNK_COLS} FROM chunk_data WHERE rel_key = ? ORDER BY ord", (f,)
                ).fetchall()
                full = "\n".join(str(r[11]) for r in rows)
                passages.append(
                    {
                        "source": f,
                        "id": f"{f}#whole",
                        "section": "",
                        "page": None,
                        "file_date": file_date_val,
                        "text": full,
                        "score": 0.0,
                        "coverage": 0.0,
                        "part": "whole",
                    }
                )
            else:
                if grep_top > 0:
                    text_rows = self._conn.execute(
                        "SELECT text FROM chunk_data WHERE rel_key = ? ORDER BY ord", (f,)
                    ).fetchall()
                    full = "\n".join(str(r[0]) for r in text_rows)
                    raw = self._get_source_text(f, full)
                    glines = grep_lines(raw, question, grep_top)
                    if glines:
                        passages.append(
                            {
                                "source": f,
                                "id": f"{f}#grep",
                                "section": "",
                                "page": None,
                                "file_date": file_date_val,
                                "text": "\n".join(glines),
                                "score": 0.0,
                                "coverage": 0.0,
                                "part": "grep",
                            }
                        )
                hit_ids = [cid for cid, _ in hits_by_file[f][:per_big]]
                if hit_ids:
                    chunks = self._load_chunks(self._conn, hit_ids)
                    for cid, _ in hits_by_file[f][:per_big]:
                        c = chunks.get(cid)
                        if c:
                            passages.append(
                                {
                                    "source": c.source,
                                    "id": c.id,
                                    "section": c.section,
                                    "page": c.page,
                                    "file_date": c.file_date,
                                    "text": c.text,
                                    "score": 0.0,
                                    "coverage": 0.0,
                                    "part": "chunk",
                                }
                            )
        return passages

    def _file_ranking(self, query: str) -> _FileRanking | None:
        """The file-level ranking behind ``doc_context`` and ``rank_files``
        (ticket 338): for every candidate file the best-chunk BM25 score plus
        the corpus-IDF sum over the distinct query terms the file contains
        (rare terms weigh more), plus the same IDF-weighted overlap with the
        file's own name tokens, sorted best-first with the rel_key as
        tie-break. Returns ``None`` when the query has no usable terms or
        nothing matches. ``term_hits``/``idf`` are the per-term FTS5 hits and
        corpus IDF the big-file page window reuses. Must be called under
        ``self._lock``.

        Ticket 339 (all behind the v2 switches, off by default):
        - ``fuzzy``: a query term absent from the whole corpus (df = 0) is
          rescued by the nearest vocabulary term (edit distance 1, 2 for
          terms >= 8 chars), added to the query at a discounted IDF
          (x V2_FUZZY_IDF_DISCOUNT) so its chunks and files score.
        - ``length``: the union-over-the-whole-file IDF sum becomes
          best-page IDF + V2_SCATTER_DISCOUNT x (union - best-page): terms
          co-occurring on one page count fully, scattered matches are
          discounted, so a 100-page file no longer wins on stray word hits.
        - ``title``: the file's own title tokens (first meaningful line of
          page 1, see file_cards.extract_title_from_chunks) join the
          filename-token channel.

        Ticket 360 (``cards_v2``, off by default): each file's retrieval card
        (title, aliases, summary, questions - the file_cards_v2 table or a
        sidecar JSONL) is its own weighted field: the IDF-weighted overlap of
        the query terms with the card tokens counts at ``cards_weight`` of
        the body channel's weight, and a file whose body does not match but
        whose card does still becomes a candidate.
        """
        v2 = self._route_v2
        match = _build_match_query(query)
        if not match:
            return None
        terms = _match_terms(query)

        fuzzy: tuple[tuple[str, str], ...] = ()
        if "fuzzy" in v2:
            fuzzy = self._v2_fuzzy_terms(terms)
            if fuzzy:
                rescued = [c for _, c in fuzzy]
                terms = terms + rescued
                match = (
                    match + " OR " + " OR ".join('"' + t.replace('"', '""') + '"' for t in rescued)
                )

        hits = self._fts.query(match, limit=300, weights=self._weights)
        term_hits = {
            t: self._fts.query('"' + t.replace('"', '""') + '"', limit=None) for t in terms
        }
        # cards_v2 (ticket 360): the card field's own overlap with the query
        # terms, per file. Computed BEFORE the early return so a file whose
        # body does not match but whose CARD does still becomes a candidate.
        tset = set(terms)
        card_hits: dict[str, set[str]] | None = None
        if self._cards_v2 is not None:
            card_hits = {rk: tset & toks for rk, toks in self._cards_v2.items() if tset & toks}
        if not hits and not any(term_hits.values()) and not card_hits:
            return None
        n_files_total = max(
            int(self._conn.execute("SELECT COUNT(DISTINCT rel_key) FROM chunk_data").fetchone()[0]),
            1,
        )
        idf: dict[str, float] = {}
        for t, hh in term_hits.items():
            df = len({cid.rsplit("#", 1)[0] for cid, _ in hh})
            idf[t] = (
                math.log((n_files_total - df + 0.5) / (df + 0.5)) + 1.0
                if df
                else math.log(n_files_total + 1.0) + 1.0
            )
        # v2 fuzzy: the rescued terms count at the discounted IDF everywhere
        # (body union, best page, filename/title channel).
        if fuzzy:
            for _, c in fuzzy:
                idf[c] = V2_FUZZY_IDF_DISCOUNT * idf[c]
        file_max: dict[str, float] = {}
        file_terms: dict[str, set[str]] = {}
        for cid, score in hits:
            rk = cid.rsplit("#", 1)[0]
            if score > file_max.get(rk, float("-inf")):
                file_max[rk] = score
        for t, hh in term_hits.items():
            for cid, _ in hh:
                file_terms.setdefault(cid.rsplit("#", 1)[0], set()).add(t)

        best_page: dict[str, float] = {}
        if "length" in v2:
            for rk, page_idf in self._v2_page_idf(term_hits, idf).items():
                if page_idf > best_page.get(rk, float("-inf")):
                    best_page[rk] = page_idf

        if "title" in v2:
            name_cache: dict[str, set[str]] = {}

            def name_tokens(rk: str) -> set[str]:
                toks = name_cache.get(rk)
                if toks is None:
                    toks = set(tokenize(rk)) | set(tokenize(self._v2_file_title(rk)))
                    name_cache[rk] = toks
                return toks
        else:

            def name_tokens(rk: str) -> set[str]:
                return set(tokenize(rk))

        def file_score(rk: str) -> float:
            score = file_max.get(rk, 0.0)
            ft = file_terms.get(rk)
            if ft:
                if "length" in v2:
                    union = sum(idf[t] for t in ft)
                    page_idf = best_page.get(rk, 0.0)
                    score += page_idf + V2_SCATTER_DISCOUNT * max(0.0, union - page_idf)
                else:
                    score += sum(idf[t] for t in ft)
            score += sum(idf[t] for t in tset & name_tokens(rk))
            # cards_v2 (ticket 360): the card field counts at
            # cards_weight of the body channel's weight.
            if card_hits:
                ch = card_hits.get(rk)
                if ch:
                    score += self._cards_v2_weight * sum(idf[t] for t in ch)
            return score

        candidates = set(file_max) | set(file_terms)
        if card_hits:
            candidates |= set(card_hits)
        order = tuple(sorted(((f, file_score(f)) for f in candidates), key=lambda p: (-p[1], p[0])))
        return _FileRanking(order=order, term_hits=term_hits, idf=idf, fuzzy=fuzzy)

    # --- v2 routing helpers (ticket 339; must be called under self._lock) ---

    def _v2_fuzzy_terms(self, terms: list[str]) -> tuple[tuple[str, str], ...]:
        """The ``(absent_term, substitute)`` rescues for this query: for each
        query term not in the FTS5 vocabulary (df = 0, nothing contains it),
        the most informative vocabulary term within the edit-distance cap —
        lowest document frequency first, then alphabetical (deterministic).
        """
        vocab, by_len = self._v2_vocab_set()
        if not vocab:
            return ()
        masks = self._v2_vocab_mask
        out: list[tuple[str, str]] = []
        for t in terms:
            if t in vocab or len(t) < V2_FUZZY_MIN_TERM_LEN:
                continue
            cands = fuzzy_candidates(t, vocab, by_len, masks)
            if not cands:
                continue
            if len(cands) == 1:
                out.append((t, cands[0]))
                continue
            best: tuple[tuple[int, str], str] | None = None
            for c in cands:
                hh = self._fts.query('"' + c.replace('"', '""') + '"', limit=None)
                dfc = len({cid.rsplit("#", 1)[0] for cid, _ in hh})
                key = (dfc, c)
                if best is None or key < best[0]:
                    best = (key, c)
            if best is not None:
                out.append((t, best[1]))
        return tuple(out)

    def _v2_vocab_set(self) -> tuple[set[str], dict[int, list[str]]]:
        """The FTS5 vocabulary as an in-memory term set plus length buckets,
        built lazily ONCE per index (ticket 339): every token the index
        contains — tokenized chunk text plus tokenized headers — so absence
        from it is exactly df = 0. (fts5vocab is unusable in this SQLite
        build, so the set is built from the chunk table instead.)"""
        if self._v2_vocab is None:
            vocab: set[str] = set()
            for txt, hdr in self._conn.execute("SELECT text, header FROM chunk_data"):
                vocab.update(tokenize(str(txt)))
                if hdr:
                    vocab.update(_tokenize_header(str(hdr)))
            by_len: dict[int, list[str]] = {}
            masks: dict[str, int] = {}
            for t in vocab:
                by_len.setdefault(len(t), []).append(t)
                m = 0
                for ch in t:
                    m |= _FUZZY_BIT.get(ch, 0)
                masks[t] = m
            self._v2_vocab = vocab
            self._v2_vocab_by_len = by_len
            self._v2_vocab_mask = masks
        return self._v2_vocab, self._v2_vocab_by_len or {}

    def _v2_file_title(self, rel_key: str) -> str:
        """The file's title, computed from the file's own first chunks with
        the same rule as the ingest-time card title fix (ticket 339).
        Computed from the chunks — not from the stored card — so DBs built
        before the fix (card titles like "page 1") behave identically to
        freshly built ones."""
        if self._v2_title_cache is None:
            self._v2_title_cache = {}
        cached = self._v2_title_cache.get(rel_key)
        if cached is None:
            rows = self._conn.execute(
                f"SELECT {_CHUNK_COLS} FROM chunk_data WHERE rel_key = ? ORDER BY ord"
                f" LIMIT {V2_TITLE_CHUNKS}",
                (rel_key,),
            ).fetchall()
            cached = extract_title_from_chunks([_make_chunk(r) for r in rows], rel_key)
            self._v2_title_cache[rel_key] = cached
        return cached

    def _v2_page_idf(
        self, term_hits: dict[str, list[tuple[str, float]]], idf: dict[str, float]
    ) -> dict[str, float]:
        """Per candidate file: the max, over its pages, of the IDF sum of the
        query terms co-occurring on that one page (the v2 length rule).
        Page-less chunks (non-paged formats) share one synthetic page.
        The chunk->page map is cached across queries (pages never change in
        an immutable corpus DB), so after the first query the cost is dict
        lookups only."""
        ids: set[str] = set()
        for hh in term_hits.values():
            for cid, _ in hh:
                ids.add(cid)
        if not ids:
            return {}
        if self._v2_page_of is None:
            self._v2_page_of = {}
        page_of = self._v2_page_of
        missing = [cid for cid in sorted(ids) if cid not in page_of]
        for i in range(0, len(missing), 500):
            batch = missing[i : i + 500]
            ph = ",".join("?" for _ in batch)
            rows = self._conn.execute(
                f"SELECT chunk_id, page FROM chunk_data WHERE chunk_id IN ({ph})", batch
            ).fetchall()
            for cid, pg in rows:
                page_of[str(cid)] = int(pg) if pg is not None else -1
        page_terms: dict[tuple[str, int], set[str]] = {}
        for t, hh in term_hits.items():
            for cid, _ in hh:
                page_terms.setdefault((cid.rsplit("#", 1)[0], page_of.get(cid, -1)), set()).add(t)
        best: dict[str, float] = {}
        for (rk, _pg), toks in page_terms.items():
            s = sum(idf[t] for t in toks)
            if s > best.get(rk, float("-inf")):
                best[rk] = s
        return best

    def rank_files(self, query: str, *, n_files: int = 10) -> list[tuple[str, float]]:
        """The file-level ranking ``doc_context`` uses (ticket 338), exposed
        for retrieval-only routing evaluation: the same ``(rel_key, score)``
        pairs, best-first, computed by the one private helper shared with
        ``doc_context`` so the two can never diverge.
        """
        if n_files <= 0 or not query.strip():
            return []
        with self._lock:
            ranked = self._file_ranking(query)
            if ranked is None:
                return []
            return list(ranked.order[:n_files])

    def doc_context(
        self,
        query: str,
        *,
        n_files: int = 1,
        whole_max_chars: int = 550_000,
        max_pages_big: int = 20,
    ) -> list[dict[str, Any]]:
        """Whole-document context for the best file(s) (ticket 279, T2).

        Files are ranked file-level (not by a single top chunk, fixing F23)
        by the shared ``_file_ranking`` helper (ticket 338, also exposed as
        ``rank_files`` so the two can never diverge): best chunk BM25 score +
        the corpus-IDF sum over the distinct query terms the file contains
        (rare terms weigh more) + the same IDF-weighted overlap with the
        file's own name tokens. For each of the top
        ``n_files``: the file's FULL text with ``=== page N ===`` markers when
        it is <= ``whole_max_chars`` (ticket 281 raised the default to 550k:
        it fits all 5 MMLongBench 10-Ks, incl. Nike at 502k chars); above
        that, the top ``max_pages_big`` pages - at most
        ``MAX_PINNED_STATEMENT_PAGES`` financial-statement pages pinned when
        the question carries a ratio/amount cue (ranked by statement
        strength), the remaining slots filled by IDF-weighted question-term
        hits, in page order (ticket 281: the old code truncated the union to
        the first page NUMBERS, dropping the consolidated statements).
        ``file_context`` is unchanged.
        """
        if n_files <= 0 or not query.strip():
            return []
        match = _build_match_query(query)
        if not match:
            return []

        with self._lock:
            ranked = self._file_ranking(query)
            if ranked is None:
                return []
            passages: list[dict[str, Any]] = []
            for f in (rk for rk, _ in ranked.order[:n_files]):
                passages.extend(
                    self._doc_context_file(
                        f, query, whole_max_chars, max_pages_big, ranked.term_hits, ranked.idf
                    )
                )
            return passages

    def _doc_context_file(
        self,
        f: str,
        query: str,
        whole_max_chars: int,
        max_pages_big: int,
        term_hits: dict[str, list[tuple[str, float]]],
        idf: dict[str, float],
    ) -> list[dict[str, Any]]:
        """One file's whole-doc passages; must be called under ``self._lock``."""
        rows = self._conn.execute(
            f"SELECT {_CHUNK_COLS} FROM chunk_data WHERE rel_key = ? ORDER BY ord", (f,)
        ).fetchall()
        if not rows:
            return []
        chunks = [_make_chunk(r) for r in rows]
        file_date = chunks[0].file_date
        char_count = sum(len(c.text) for c in chunks)

        pages: dict[int, list[Chunk]] = {}
        head: list[Chunk] = []
        for c in chunks:
            if c.page is None:
                head.append(c)
            else:
                pages.setdefault(c.page, []).append(c)

        if char_count <= whole_max_chars:
            parts: list[str] = []
            if head:
                parts.append("\n".join(c.text for c in head))
            for p in sorted(pages):
                parts.append(f"\n=== page {p} ===\n" + "\n".join(c.text for c in pages[p]))
            return [
                {
                    "source": f,
                    "id": f"{f}#whole",
                    "section": "",
                    "page": None,
                    "file_date": file_date,
                    "text": "\n".join(parts),
                    "score": 0.0,
                    "coverage": 0.0,
                    "part": "whole",
                }
            ]

        if not pages:
            # A PAGE-LESS file above the budget (a large spreadsheet, CSV or JSON dump; the
            # real test zip's two inventory workbooks are ~1 MB of text each): there are no
            # pages to window, so the page branch below kept nothing and the lane returned NO
            # context at all (rank_files had the right file first; the reader then abstained
            # in 0.1 s). Take the file's best chunks for this query instead: the same
            # chunk-level window the multi-file path uses (``_windowed_file``).
            # Budget: a window the size of whole_max_chars (550k chars = ~140k tokens) would
            # take a model many seconds to read (the first fix did exactly that and jammed the
            # relay); page windows are ~20 pages (~60k chars), so use the same order of size.
            return self._windowed_file(
                f, min(whole_max_chars, PAGELESS_WINDOW_CHARS), term_hits, idf
            )

        # Big file: pinned statement pages + IDF-weighted page window (OP-RAG
        # style). term_hits/idf were computed once per query in ``doc_context``.
        page_terms: dict[int, set[str]] = {}
        for term, hh in term_hits.items():
            hit_ids = [cid for cid, _ in hh if cid.rsplit("#", 1)[0] == f]
            if hit_ids:
                loaded = self._load_chunks(self._conn, hit_ids)
                for cid in hit_ids:
                    c = loaded.get(cid)
                    if c is not None and c.page is not None:
                        page_terms.setdefault(c.page, set()).add(term)
        scores = {p: sum(idf[t] for t in toks) for p, toks in page_terms.items() if toks}

        keep: set[int] = set()
        if _FIN_CUE_RE.search(query):
            # Pin at most MAX_PINNED_STATEMENT_PAGES statement pages, strongest
            # first (ticket 281: the old code pinned every matching page and the
            # later sorted-keep-truncation then kept the first 20 page NUMBERS -
            # the front of a 10-K - and dropped the consolidated statements).
            fin_pages = [
                p
                for p, page_chunks in pages.items()
                if has_financial_content("\n".join(c.text for c in page_chunks))
            ]
            fin_pages.sort(key=lambda p: (*_statement_rank(pages[p]), p))
            keep.update(fin_pages[:MAX_PINNED_STATEMENT_PAGES])
        for p in sorted(scores, key=lambda page: (-scores[page], page)):
            if len(keep) >= max_pages_big:
                break
            keep.add(p)
        if not keep:
            # Nothing scored (e.g. header-only FTS match): the first pages, in order.
            keep = set(sorted(pages)[:max_pages_big])

        out: list[dict[str, Any]] = []
        for p in sorted(keep):
            page_chunks = pages[p]
            page_text = "\n".join(c.text for c in page_chunks)
            out.append(
                {
                    "source": f,
                    "id": f"{f}#page:{p}",
                    "section": next((c.section for c in page_chunks if c.section), ""),
                    "page": p,
                    "file_date": file_date,
                    "text": f"=== page {p} ===\n{page_text}",
                    "score": 0.0,
                    "coverage": 0.0,
                    "part": "page",
                }
            )
        return out

    def multifile_context(
        self,
        query: str,
        *,
        segments: Sequence[str],
        n_files: int = 3,
        whole_max_chars: int = 550_000,
        max_pages_big: int = 20,
    ) -> list[dict[str, Any]]:
        """Multi-file whole-document context (ticket 349, arm A; behind DOC_MULTIFILE,
        default OFF). The question names several things (two entities, two metrics,
        a comparison): each ``segments`` entry is one thing, ranked with the same
        file ranking ``doc_context``/``rank_files`` share. The context is the
        overall top file for the whole question first, then the best file of each
        segment (de-duplicated), at most ``n_files`` files. The total passage
        chars are capped at ``whole_max_chars`` (the reader's existing limit):
        files are kept in that priority order and a file that would push the
        total past the cap is dropped (a single file above the cap gets its own
        page window instead, exactly as ``doc_context`` does).

        Returns the same passage shape as ``doc_context``; the caller joins them
        with one ``### FILE: <name>`` header per file (doc_reader.doc_text)."""
        if n_files <= 0 or not query.strip():
            return []
        segs: list[str] = []
        for s in segments:
            t = str(s or "").strip()
            if t and t not in segs:
                segs.append(t)
        with self._lock:
            ranked = self._file_ranking(query)
            if ranked is None:
                return []
            overall = [rk for rk, _ in ranked.order[:1]]
            chosen: list[str] = list(overall)
            for s in segs:
                if len(chosen) >= n_files:
                    break
                sub = self._file_ranking(s)
                if sub is None:
                    continue
                for rk, _ in sub.order[:1]:
                    if rk not in chosen:
                        chosen.append(rk)
                        break
            passages: list[dict[str, Any]] = []
            total_chars = 0
            for f in chosen[:n_files]:
                file_passages = self._doc_context_file(
                    f, query, whole_max_chars, max_pages_big, ranked.term_hits, ranked.idf
                )
                file_chars = sum(len(p["text"]) for p in file_passages)
                if file_chars and total_chars + file_chars > whole_max_chars and passages:
                    # over the reader's cap: drop the lower-priority file, keep the rest
                    continue
                passages.extend(file_passages)
                total_chars += file_chars
            return passages

    def doc_window_context(
        self,
        query: str,
        *,
        per_file_max_chars: int = 12_000,
    ) -> list[dict[str, Any]]:
        """One best file's BOUNDED context (ticket 367, stage 1; the per-question-
        segment context of arm A, replacing ticket 349's whole-file-per-segment
        merge). The file is ranked with the same ``_file_ranking`` helper
        ``doc_context``/``rank_files`` share; the file's FULL text (with page
        markers) is returned when it fits in ``per_file_max_chars`` - a small
        file is never cut - and above the cap its best page window: each selected
        page carries its existing neighbouring pages, and the selected pages come
        out in page order (contiguous windows), total chars capped at
        ``per_file_max_chars``.

        Returns the same passage shape as ``doc_context`` (one whole-file
        passage, or per-page passages)."""
        if not query.strip():
            return []
        with self._lock:
            ranked = self._file_ranking(query)
            if ranked is None:
                return []
            f = ranked.order[0][0]
            return self._windowed_file(f, per_file_max_chars, ranked.term_hits, ranked.idf)

    def _windowed_file(
        self,
        f: str,
        budget_chars: int,
        term_hits: dict[str, list[tuple[str, float]]],
        idf: dict[str, float],
    ) -> list[dict[str, Any]]:
        """One file's whole text (small files) or page window (ticket 367, stage
        1); must be called under ``self._lock``. Window selection: pages are
        scored by the IDF-weighted sum of the query terms present on them (the
        same ``term_hits``/``idf`` the file ranking computed for this query, so
        no re-ranking call), and the greedy pass takes pages in score order -
        each taken page also brings its existing neighbours (the Relevant
        Segment Extraction idea: merged adjacent pages, one contiguous window).
        A candidate that would push the window past ``budget_chars`` is skipped
        (a lower-ranked page may still fit); when nothing scored (no term hits)
        the first pages in order stand in, as in ``_doc_context_file``. A
        page-less file takes its first chunks; when even the first page alone
        exceeds the budget it is taken anyway (an empty context is worse)."""
        rows = self._conn.execute(
            f"SELECT {_CHUNK_COLS} FROM chunk_data WHERE rel_key = ? ORDER BY ord", (f,)
        ).fetchall()
        if not rows:
            return []
        trunc_guard = os.environ.get("DOC_TRUNC_GUARD", "").strip().lower() in {
            "1",
            "true",
            "on",
            "yes",
        }
        chunks = [_make_chunk(r) for r in rows]
        file_date = chunks[0].file_date
        head: list[Chunk] = []
        pages: dict[int, list[Chunk]] = {}
        for c in chunks:
            if c.page is None:
                head.append(c)
            else:
                pages.setdefault(c.page, []).append(c)

        def _page_text(p: int) -> str:
            return "\n".join(c.text for c in pages[p])

        page_chars = {p: len(_page_text(p)) + len(f"=== page {p} ===\n") for p in pages}
        total_chars = (len("\n".join(c.text for c in head)) if head else 0) + sum(
            page_chars.values()
        )
        if total_chars <= budget_chars:
            # small file: the whole file, exactly as ``_doc_context_file`` renders it
            parts: list[str] = []
            if head:
                parts.append("\n".join(c.text for c in head))
            for p in sorted(pages):
                parts.append(f"=== page {p} ===\n{_page_text(p)}")
            return [
                {
                    "source": f,
                    "id": f"{f}#whole",
                    "section": "",
                    "page": None,
                    "file_date": file_date,
                    "text": "\n".join(parts),
                    "score": 0.0,
                    "coverage": 0.0,
                    "part": "whole",
                }
            ]

        if not pages:
            # page-less file above the budget (ticket 367, stage 4): a fixed
            # prefix would cut the file's tail, where many notes/wiki articles
            # state the fact asked - score the file's OWN chunks by this query's
            # IDF-weighted term hits and take the best ones (each with its
            # existing neighbours), merged into contiguous windows in the budget
            chunk_terms: dict[str, set[str]] = {}
            for term, hh in term_hits.items():
                for cid, _w in hh:
                    if cid.rsplit("#", 1)[0] == f:
                        chunk_terms.setdefault(cid, set()).add(term)
            chunk_scores = {
                cid: sum(idf[t] for t in toks) for cid, toks in chunk_terms.items() if toks
            }
            idx_of = {c.id: i for i, c in enumerate(chunks)}
            keep_idx: set[int] = set()
            used = 0

            def _take(i: int) -> None:
                nonlocal used
                keep_idx.add(i)
                used += len(chunks[i].text) + 1

            def _take_head() -> None:
                for i in range(len(chunks)):
                    if keep_idx and used + len(chunks[i].text) + 1 > budget_chars:
                        break
                    _take(i)

            if chunk_scores:
                order = sorted(
                    (i for i in idx_of.values() if chunks[i].id in chunk_scores),
                    key=lambda i: (-chunk_scores[chunks[i].id], i),
                )
                for i in order:
                    if i in keep_idx:
                        continue
                    add = {n for n in (i - 1, i + 1) if 0 <= n < len(chunks) and n not in keep_idx}
                    add = {i, *add}
                    add_chars = sum(len(chunks[x].text) + 1 for x in add)
                    if keep_idx and used + add_chars > budget_chars:
                        continue  # over the budget: a lower-ranked chunk may still fit
                    for x in add:
                        _take(x)
                    if used >= budget_chars:
                        break
                if not keep_idx:
                    _take_head()  # nothing scored fit: the head chunks stand in
            else:
                _take_head()
            text = "\n".join(chunks[i].text for i in sorted(keep_idx))
            passage: dict[str, Any] = {
                "source": f,
                "id": f"{f}#window",
                "section": "",
                "page": None,
                "file_date": file_date,
                "text": text,
                "score": 0.0,
                "coverage": 0.0,
                "part": "window",
            }
            if trunc_guard and len(keep_idx) < len(chunks):
                notice = (
                    f"[PARTIAL VIEW: first {len(text)} of {total_chars} characters; "
                    "counts or totals computed from this view are NOT reliable]"
                )
                passage["text"] = f"{notice}\n{text}"
                passage["truncated"] = True
            return [passage]

        # score the pages by this query's IDF-weighted term hits (the same
        # machinery ``_doc_context_file`` uses for its big-file window)
        page_terms: dict[int, set[str]] = {}
        for term, hh in term_hits.items():
            hit_ids = [cid for cid, _ in hh if cid.rsplit("#", 1)[0] == f]
            if hit_ids:
                loaded = self._load_chunks(self._conn, hit_ids)
                for cid in hit_ids:
                    c = loaded.get(cid)
                    if c is not None and c.page is not None:
                        page_terms.setdefault(c.page, set()).add(term)
        scores = {p: sum(idf[t] for t in toks) for p, toks in page_terms.items() if toks}

        keep: set[int] = set()
        if not scores:
            # nothing scored (e.g. header-only FTS match): the first pages, in order
            used = 0
            for p in sorted(pages):
                if keep and used + page_chars[p] > budget_chars:
                    break
                keep.add(p)
                used += page_chars[p]
        else:
            all_pages = set(pages)
            used = 0
            # the file's first two pages (the abstract/lead pages) are always in
            # the window - a paper's headline numbers sit in the abstract, not in
            # the body pages the term scoring ranks (ticket 367, stage 4)
            first_p = min(pages)
            for p in (first_p, first_p + 1):
                if p in pages:
                    keep.add(p)
                    used += page_chars[p]
            for p in sorted(scores, key=lambda pg: (-scores[pg], pg)):
                if p in keep:
                    continue
                add = {n for n in (p - 1, p + 1) if n in all_pages and n not in keep}
                add = {p, *add}
                add_chars = sum(page_chars[x] for x in add)
                if used + add_chars > budget_chars:
                    # over the budget: skip this page, a lower-ranked one may still fit
                    continue
                keep |= add
                used += add_chars
                if used >= budget_chars:
                    break

        out: list[dict[str, Any]] = []
        for p in sorted(keep):
            out.append(
                {
                    "source": f,
                    "id": f"{f}#page:{p}",
                    "section": next((c.section for c in pages[p] if c.section), ""),
                    "page": p,
                    "file_date": file_date,
                    "text": f"=== page {p} ===\n{_page_text(p)}",
                    "score": 0.0,
                    "coverage": 0.0,
                    "part": "page",
                }
            )
        if trunc_guard and out and len(keep) < len(pages):
            shown_chars = sum(len(str(p["text"])) for p in out)
            notice = (
                f"[PARTIAL VIEW: first {shown_chars} of {total_chars} characters; "
                "counts or totals computed from this view are NOT reliable]"
            )
            out[0]["text"] = f"{notice}\n{out[0]['text']}"
            for p in out:
                p["truncated"] = True
        return out

    def file_window_capped(
        self,
        rel_key: str,
        query: str,
        *,
        per_file_max_chars: int = 12_000,
    ) -> list[dict[str, Any]]:
        """The BOUNDED window of ONE named file (ticket 366, the DOC_LOOP loop's
        ``read_segments`` tool): the file's FULL text (with page markers) when it
        fits in ``per_file_max_chars`` - a small file is never cut - and above
        the cap the SAME best-page window ``doc_window_context`` builds for its
        top file (ticket 367 arm A's per-segment window: IDF-scored pages, each
        with its neighbours, first two pages always in, budget-capped, page
        order). The page scores come from ``query``'s term hits (the same
        ``_file_ranking`` machinery ``doc_context`` / ``rank_files`` share); when
        the query has no usable terms the file's own name ranks (the
        ``file_window`` fallback), so a read never comes back empty on a small
        corpus. Returns the ``doc_context`` passage shape (one whole-file
        passage, or per-page / window passages)."""
        f = str(rel_key or "").strip()
        if not f:
            return []
        with self._lock:
            ranked = self._file_ranking(query) if query.strip() else None
            if ranked is None:
                ranked = self._file_ranking(f)
            if ranked is None:
                return []
            return self._windowed_file(f, per_file_max_chars, ranked.term_hits, ranked.idf)

    def file_window(
        self,
        rel_key: str,
        query: str,
        *,
        whole_max_chars: int = 550_000,
        max_pages_big: int = 20,
    ) -> list[dict[str, Any]]:
        """The whole text (or the page window, for a file above ``whole_max_chars``)
        of ONE named file, in the ``doc_context`` passage shape (ticket 349, arm B:
        the bounded tool loop's ``read_file(file, query)``). The page window is
        ranked by the ``query`` terms when they hit anything in the corpus; when
        they do not (or the file is not in the index at all) the file's own name
        is the ranking query, and a file with no usable ranking falls back to
        its first pages in order."""
        f = str(rel_key or "").strip()
        if not f:
            return []
        with self._lock:
            ranked = self._file_ranking(query) if query.strip() else None
            if ranked is None:
                ranked = self._file_ranking(f)
            if ranked is not None:
                return self._doc_context_file(
                    f, query or f, whole_max_chars, max_pages_big, ranked.term_hits, ranked.idf
                )
            rows = self._conn.execute(
                f"SELECT {_CHUNK_COLS} FROM chunk_data WHERE rel_key = ? ORDER BY ord", (f,)
            ).fetchall()
            if not rows:
                return []
            chunks = [_make_chunk(r) for r in rows]
            char_count = sum(len(c.text) for c in chunks)
            if char_count <= whole_max_chars:
                return [
                    {
                        "source": f,
                        "id": f"{f}#whole",
                        "section": "",
                        "page": None,
                        "file_date": chunks[0].file_date,
                        "text": "\n".join(c.text for c in chunks),
                        "score": 0.0,
                        "coverage": 0.0,
                        "part": "whole",
                    }
                ]
            pages: dict[int, list[Any]] = {}
            head: list[Any] = []
            for c in chunks:
                if c.page is None:
                    head.append(c)
                else:
                    pages.setdefault(c.page, []).append(c)
            out: list[dict[str, Any]] = []
            if head:
                out.append(
                    {
                        "source": f,
                        "id": f"{f}#head",
                        "section": "",
                        "page": None,
                        "file_date": chunks[0].file_date,
                        "text": "\n".join(c.text for c in head),
                        "score": 0.0,
                        "coverage": 0.0,
                        "part": "head",
                    }
                )
            for p in sorted(pages)[:max_pages_big]:
                page_text = "\n".join(c.text for c in pages[p])
                out.append(
                    {
                        "source": f,
                        "id": f"{f}#page:{p}",
                        "section": next((c.section for c in pages[p] if c.section), ""),
                        "page": p,
                        "file_date": chunks[0].file_date,
                        "text": f"=== page {p} ===\n{page_text}",
                        "score": 0.0,
                        "coverage": 0.0,
                        "part": "page",
                    }
                )
            return out

    def _get_source_text(self, f: str, full: str) -> str:
        if (
            self._raw_root is not None
            and (self._raw_root / f).is_file()
            and Path(f).suffix.lower() in TEXTLIKE
        ):
            raw_path = self._raw_root / f
            data = raw_path.read_bytes()
            if len(data) > MAX_GREP_BYTES:
                data = data[:MAX_GREP_BYTES]
            return data.decode("utf-8", errors="replace")
        return full

    def records(self) -> list[FileRecord]:
        with self._lock:
            rows = self._conn.execute(f"SELECT {_FILE_COLS} FROM files ORDER BY rel_key").fetchall()
        recs: list[FileRecord] = []
        for row in rows:
            mtime_ns = int(row[5]) if row[5] else 0
            recs.append(
                FileRecord(
                    path=str(self.folder / row[0]),
                    name=str(row[0]),
                    mtime=mtime_ns / 1e9,
                    ingested_at="",
                    sha256=str(row[7]) if row[7] else "",
                    size=int(row[4]) if row[4] else 0,
                    kind=str(row[3]) if row[3] else "unknown",
                    dates_in_text=[],
                    status=str(row[1]),
                    error=str(row[2]) if row[2] else None,
                )
            )
        return recs

    def failures(self) -> list[tuple[str, str, str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT rel_key, status, error FROM files WHERE status != 'ok' ORDER BY rel_key"
            ).fetchall()
        return [(str(r[0]), str(r[1]), str(r[2]) if r[2] else "") for r in rows]

    def refresh(self) -> RefreshReport:
        return RefreshReport()

    def parsing(self) -> str | None:
        return None

    def file_card(self, rel_key: str) -> dict[str, Any] | None:
        """Return the FileCard dict for a single file, or None."""
        row = self._conn.execute(
            "SELECT card_text FROM file_cards WHERE rel_key = ?", (rel_key,)
        ).fetchone()
        if row is None:
            return None
        return cast("dict[str, Any]", json.loads(row[0]))

    def overview_context(self, max_chars: int = 6000) -> list[dict[str, Any]]:
        """One compact line per file card, all files, grouped by folder, fitting max_chars."""
        try:
            rows = self._conn.execute(
                "SELECT rel_key, card_text FROM file_cards ORDER BY rel_key"
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        cards = [(str(rk), json.loads(ct)) for rk, ct in rows]
        if len(cards) > 120:
            return self._overview_rollup(cards, max_chars)
        lines: dict[str, str] = {}
        for depth in (6, 5, 4, 3, 2, 1, 0):
            lines = {rk: self._overview_line(rk, c, depth) for rk, c in cards}
            if len(self._overview_render(cards, lines)) <= max_chars:
                break
        if len(self._overview_render(cards, lines)) > max_chars:
            return []
        return [{"folder": self._folder(rk), "rel_key": rk, "line": lines[rk]} for rk, _ in cards]

    @staticmethod
    def _folder(rel_key: str) -> str:
        return rel_key.split("/", 1)[0] if "/" in rel_key else "(root)"

    @staticmethod
    def _overview_line(rk: str, card: dict[str, Any], depth: int) -> str:
        parts: list[str] = [rk]
        if depth >= 1:
            parts += [str(card.get("title") or ""), str(card.get("kind") or "")]
        if depth >= 2:
            parts.append(", ".join(str(s) for s in (card.get("sections") or [])[:3]))
        if depth >= 3:
            parts.append(", ".join(str(e) for e in (card.get("top_entities") or [])[:5]))
        if depth >= 4:
            dmin = card.get("date_min")
            dmax = card.get("date_max")
            if dmin and dmax:
                parts.append(f"{dmin} to {dmax}")
            elif dmin:
                parts.append(str(dmin))
        if depth >= 5:
            parts.append(f"{card.get('row_count', 0)} rows")
        return " | ".join(p for p in parts if p)

    @staticmethod
    def _overview_render(cards: list[tuple[str, dict[str, Any]]], lines: dict[str, str]) -> str:
        folders: dict[str, list[str]] = {}
        for rk, _ in cards:
            folders.setdefault(DbIndex._folder(rk), []).append(lines[rk])
        out = [f"{len(cards)} files in {len(folders)} folders:"]
        for f in sorted(folders):
            out.append(f"{f} ({len(folders[f])} files):")
            out.extend(folders[f])
        return "\n".join(out)

    @staticmethod
    def _overview_rollup(
        cards: list[tuple[str, dict[str, Any]]], max_chars: int
    ) -> list[dict[str, Any]]:
        folders: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        titles: dict[str, str] = {}
        for rk, card in cards:
            folders.setdefault(DbIndex._folder(rk), []).append((rk, card))
            titles[rk] = (str(card.get("title") or "") or Path(rk).stem)[:40]
        for n_titles in (3, 2, 1):
            out = [f"{len(cards)} files in {len(folders)} folders:"]
            for f in sorted(folders):
                files = folders[f]
                shown = "; ".join(titles[rk] for rk, _ in files[:n_titles])
                out.append(f"{f} ({len(files)} files): {shown}")
            if len("\n".join(out)) <= max_chars:
                return [
                    {
                        "folder": f,
                        "n_files": len(folders[f]),
                        "titles": [titles[rk] for rk, _ in folders[f][:n_titles]],
                    }
                    for f in sorted(folders)
                ]
        return []

    @staticmethod
    def _topic_terms(query: str) -> list[str]:
        return [t for t in dict.fromkeys(tokenize(query)) if t not in _DOC_CUE_TERMS]

    def enumerate_files(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        """Every file matching `query` (topic terms, not document-cue words), one best line each."""
        match = _build_match_query(query)
        if not match or limit <= 0:
            return []
        terms = self._topic_terms(query)
        identity = bool(_IDENTIFY_CUE.search(query)) and bool(terms)
        best: dict[str, str] = {}
        order: list[str] = []
        for cid, _ in self._fts.query(match, limit=None, weights=self._weights):
            rk = cid.rsplit("#", 1)[0]
            if rk not in best:
                best[rk] = cid
                if len(order) < limit:
                    order.append(rk)
        titles: dict[str, str] = {}
        if identity:
            titles = {
                str(rk): str(json.loads(ct).get("title") or "")
                for rk, ct in self._conn.execute(
                    "SELECT rel_key, card_text FROM file_cards"
                ).fetchall()
            }
        rows: list[dict[str, Any]] = []
        for rk in order:
            if identity and not (
                (set(tokenize(rk)) | set(tokenize(titles.get(rk, "")))) & set(terms)
            ):
                continue
            text = " ".join(
                str(r[0])
                for r in self._conn.execute(
                    "SELECT text FROM chunk_data WHERE rel_key = ? ORDER BY ord", (rk,)
                ).fetchall()
            )
            if not identity and not (set(tokenize(text)) & set(terms)):
                continue
            row = self._conn.execute(
                "SELECT text FROM chunk_data WHERE chunk_id = ?", (best[rk],)
            ).fetchone()
            chunk_text = str(row[0]) if row else ""
            line = next((ln for ln in chunk_text.splitlines() if ln.strip()), "")[:200]
            rows.append({"rel_key": rk, "line": line})
            if len(rows) >= limit:
                break
        return rows

    def catalog(self, max_chars: int = 2000) -> str:
        """Build a catalogue string for all files, capped at max_chars."""
        try:
            rows = self._conn.execute(
                "SELECT rel_key, card_text FROM file_cards ORDER BY rel_key"
            ).fetchall()
        except sqlite3.OperationalError:
            return ""
        lines: list[str] = []
        for rel_key, card_text in rows:
            card = json.loads(card_text)
            sections = card.get("sections", [])
            entities = card.get("top_entities", [])
            date_range = ""
            if card.get("date_min") and card.get("date_max"):
                date_range = f"{card['date_min']} to {card['date_max']}"
            elif card.get("date_min"):
                date_range = card["date_min"]
            line = (
                f"{rel_key} | {card.get('title', '')} | {card.get('kind', '')}"
                f" | {', '.join(sections[:3])}"
                f" | {', '.join(entities[:5])}"
                f" | {date_range}"
                f" | {card.get('row_count', 0)} rows"
            )
            full = "\n".join(lines + [line]) if lines else line
            if len(full.encode("utf-8")) > max_chars:
                break
            lines.append(line)
        return "\n".join(lines)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
            self._fts.close()

    @staticmethod
    def _read_meta(db: Path | str) -> dict[str, str]:
        # Ticket 374: relative paths cannot be expressed as file URIs.
        db = Path(db)
        if not db.is_absolute():
            db = db.resolve()
        uri = db.as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            rows = conn.execute("SELECT key, value FROM meta").fetchall()
            return {str(r[0]): str(r[1]) for r in rows}
        finally:
            conn.close()


def _normalize_ocr(s: str) -> str:
    s = s.lower()
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace("\u2013", "-").replace("\u2014", "-")
    return s


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def ocr_quote_ok(quote: str, passage_text: str) -> bool:
    """OCR-safe quote check: normalization + exact numeric subset + substring."""
    qn = _normalize_ocr(quote)
    pn = _normalize_ocr(passage_text)
    if qn not in pn:
        return False
    qnums = _NUM_RE.findall(qn)
    pnums = _NUM_RE.findall(pn)
    if not qnums:
        return True
    idx = 0
    for qn_val in qnums:
        found = False
        for i in range(idx, len(pnums)):
            if pnums[i] == qn_val:
                idx = i + 1
                found = True
                break
        if not found:
            return False
    return True
