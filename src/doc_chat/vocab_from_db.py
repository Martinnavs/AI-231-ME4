"""Speech vocabulary for --entities from an ingest DB, after ingest (ticket 219):
name -> category ("name" | "acronym" | "term" | "id") for
src/lan_speech/hotwords.py load_entities. Sources: chunk text, file names and
file-card titles (when the table exists)."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from pathlib import Path

from doc_chat.names import extract_names
from lan_speech.transcript_repair import COMMON_WORDS

_ACRONYM_RE = re.compile(r"\b[A-Z]{2,10}\b")
_ID_RE = re.compile(r"\b[A-Za-z]{1,6} ?\d{1,5}(?:[A-Za-z]\d{0,5}|-\d{1,4})?\b")
_TERM_RE = re.compile(r"\b[a-z]{5,24}\b")
# always kept, whatever their count and outside the `limit` (they appear once or twice in a
# corpus and the common words outrank them): course/part codes, the title written beside a
# code, and people named with a title - the things people say aloud and recognizers get wrong
# ("MT 211" heard as "MP 211", "Mei L. Castro" as "May Castro")
_CODE_RE = re.compile(r"\b[A-Z]{2,4} \d{3}[A-Z]?\b")
_CODE_TITLE_RE = re.compile(
    r"\b[A-Z]{2,4} \d{3}[A-Z]?\s+([A-Z][A-Za-z&,'\-]*(?: (?:[A-Z][A-Za-z&,'\-]*|and|of|for|in|to|the))"
    r"{0,7})(?=\s+\d|\s*$|\s{2,})",
    re.M,
)
_TITLED_RE = re.compile(
    r"\b(?:Dr|Mr|Ms|Mrs|Prof|Engr|Atty)\. ([A-Z][\w'-]+(?: [A-Z]\.(?= )| [A-Z][\w'-]+){1,3})"
)
_BOOST = 100  # added to the score when a candidate appears in a file name/card title


def _tables(conn: sqlite3.Connection) -> set[str]:
    """The table names of a DB (the file_cards table may not exist)."""
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _boosted(cand: str, where: str) -> bool:
    """True when cand appears as a whole word in a file name or card title."""
    pat = r"(?<![0-9a-zA-Z])" + re.escape(cand.casefold()) + r"(?![0-9a-zA-Z])"
    return re.search(pat, where.casefold()) is not None


def _file_phrases(rel_keys: list[str]) -> list[str]:
    """What the file names call things: 'Mighty_Mart_Inventory.xlsx' -> 'Mighty Mart Inventory',
    'Mighty Mart', 'Mart Inventory'. People say these aloud ('the Mighty Mart inventory')."""
    out: list[str] = []
    for rk in rel_keys:
        stem = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", rk.rsplit("/", 1)[-1])
        words = [w for w in re.split(r"[_\s-]+", stem) if w and not w.isdigit()]
        words = [re.sub(r"^v\d+$", "", w) for w in words]
        words = [w for w in words if w and w.lower() not in {"no", "circular", "refs", "v2"}]
        for i in range(len(words)):
            for j in range(i + 2, min(len(words), i + 4) + 1):
                out.append(" ".join(words[i:j]))
    return list(dict.fromkeys(out))


def vocab_from_db(db_path: Path | str, *, limit: int = 400) -> dict[str, str]:
    """The top `limit` vocabulary items of the corpus in db_path as
    name -> category, ranked by corpus count plus a file-name/card-title boost
    (ticket 219)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = _tables(conn)
        text = "\n".join(r[0] for r in conn.execute("SELECT text FROM chunk_data"))
        file_names = ""
        if "files" in tables:
            file_names = " ".join(r[0] for r in conn.execute("SELECT rel_key FROM files"))
        cards = ""
        if "file_cards" in tables:
            cards = " ".join(r[0] for r in conn.execute("SELECT card_text FROM file_cards"))
    finally:
        conn.close()
    ranked = _rank(text, file_names + " " + cards, limit)
    for phrase in _file_phrases(file_names.split()):
        ranked.setdefault(phrase, "name")
    return ranked


def _rank(text: str, where: str, limit: int) -> dict[str, str]:
    """The candidates as name -> category, top `limit` by (score desc, name).
    Categories in precedence order: name (extract_names), acronym (ALL-CAPS),
    id (mixed letters and digits), term (lowercase, not an English common
    word). Score = corpus count + _BOOST when found in a file name/card title."""
    common = {w.lower() for w in COMMON_WORDS}
    cands: dict[str, tuple[str, int]] = {}

    def add(name: str, category: str, count: int) -> None:
        if name.casefold() in common or name in cands:
            return
        cands[name] = (category, count + (_BOOST if _boosted(name, where) else 0))

    for name, count in extract_names(text, min_count=2, max_words=5).items():
        add(name, "name", count)
    for token, count in Counter(_ACRONYM_RE.findall(text)).items():
        if count >= 2:
            add(token, "acronym", count)
    for token, count in Counter(_ID_RE.findall(text)).items():
        if count >= 2:
            add(token, "id", count)
    for token, count in Counter(_TERM_RE.findall(text.lower())).items():
        if count >= 3:
            add(token, "term", count)
    ranked = sorted(cands.items(), key=lambda kv: (-kv[1][1], kv[0]))
    out = {name: cat for name, (cat, _score) in ranked[:limit]}
    for code in sorted(set(_CODE_RE.findall(text))):
        out.setdefault(code, "id")
    for title in sorted({m.strip(" ,") for m in _CODE_TITLE_RE.findall(text)}):
        if len(title) >= 6 and title.casefold() not in common:
            out.setdefault(title, "term")
    for person in sorted(set(_TITLED_RE.findall(text))):
        out.setdefault(person.rstrip("."), "name")
    return out
