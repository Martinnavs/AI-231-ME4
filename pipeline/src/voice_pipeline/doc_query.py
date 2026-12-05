"""The question as the documents see it: spoken forms normalised, scope filler dropped, a
follow-up tied to the previous document question.

Why (2026-12-05 Pi session, 26 spoken questions, 15 document misses, 9 of them sent to the web):
- "How many Seven Eleven stores are there in the document?" ranked the curriculum PDF first,
  because the filler "in the document" scored as a content term (10.7 against 1.2 for the
  files that mention 7-Eleven), and "Seven Eleven" never matched "7-Eleven" / "7-11". The
  answer ("only one") came from a one-store inventory; the Branch Directory says 88.
- "MT211" and "AI three zero five" do not match "MT 211" / "AI 305" as written in the tables.
- "Are you sure?", "How about the final semester?", "which courses does it require?" carry
  no subject, so the lookup missed and the web answered about other universities.

Everything here is rules, no model call. ``DOC_QUERY_REWRITE=0`` turns it off (the question
goes through exactly as heard).
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

CONTEXT_TTL_S = 600.0  # a follow-up reaches back this far, no further
CONTEXT_MAX_CHARS = 240  # the carried subject is cut here, so a long chat does not snowball

_DIGITS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}  # fmt: skip
_DIGIT_WORD = "|".join(_DIGITS)
# "AI three zero five" -> "AI 305": a 2-4 letter code word followed by 2-4 spoken digits
_SPOKEN_CODE = re.compile(
    rf"\b([A-Za-z]{{2,4}})\s+((?:{_DIGIT_WORD})(?:[\s-]+(?:{_DIGIT_WORD})){{1,3}})\b", re.I
)
_GLUED_CODE = re.compile(r"\b([A-Za-z]{2,4})[\s-]?(\d{3})([A-Za-z]?)\b")
# brands and numbers people say and the files write as digits
_SPOKEN_ALIASES = ((re.compile(r"\bseven[\s-]+eleven\b", re.I), "7-Eleven 7-11"),)

# "in the document", "based on the documents", "look at the files and tell me": the question
# is about the documents, the retrieval query is not
_SCOPE = re.compile(
    r"(?:\b(?:based\s+on|according\s+to|from|in|within|using|per|look(?:ing)?\s+(?:at|in|through)|"
    r"check(?:ing)?|search(?:ing)?)\s+(?:the|my|our|these|those|this)\s+"
    r"(?:uploaded\s+|attached\s+)?(?:documents?|docs?|files?|pdfs?|corpus|notes|folder)\b"
    r"(?:\s+and\s+(?:tell|show|give)\s+me)?)",
    re.I,
)
_SCOPE_TAIL = re.compile(r"[\s,;:.-]+$")
_SCOPE_HEAD = re.compile(r"^[\s,;:.-]*(?:no|yes|okay|ok|so|and|well)?[\s,;:.-]*", re.I)

# a store is also a branch/outlet in the files: add the other word, the originals stay
_SYNONYMS = (
    (re.compile(r"\bstores?\b", re.I), "branches"),
    (re.compile(r"\bbranch(?:es)?\b", re.I), "stores"),
)

_PRONOUN = re.compile(
    r"\b(?:it|its|that|those|them|these|this|he|his|him|she|her|hers|they|their|there|same|"
    r"former|latter|first\s+one|last\s+one)\b",
    re.I,
)
_OPENER = re.compile(
    r"^\s*(?:and|also|then|so|but|how\s+about|what\s+about|which|what\s+else|"
    r"how\s+many\s+of|yes|no|yeah|okay)\b",
    re.I,
)
# "are you sure", "double check": the same question again, nothing new
_CONFIRM = re.compile(
    r"\b(?:are\s+you\s+(?:sure|certain)|double[\s-]?check|is\s+that\s+(?:right|correct|true)|"
    r"really|verify\s+that|check\s+again)\b",
    re.I,
)
_ANCHOR = re.compile(
    r"\b[A-Za-z]{2,4}\s?\d{3}[A-Za-z]?\b|\b\d{1,2}-\d{1,2}\b|\.(?:pdf|xlsx|docx)\b", re.I
)
_STOP = frozenset(
    "a an the of to in on for and or is are was were be been do does did how what which who "
    "when where why can could would will you your me my i we us about based document documents "
    "tell look please many much sure check double".split()
)
_COUNT = re.compile(
    r"\bhow\s+many\b|\bnumber\s+of\b|\bcount\b|\btotal\b|\bhow\s+much\s+in\s+total\b", re.I
)


def enabled() -> bool:
    return os.environ.get("DOC_QUERY_REWRITE", "1") != "0"


def count_multifile_enabled() -> bool:
    return enabled() and os.environ.get("DOC_COUNT_MULTIFILE", "1") != "0"


def is_count_question(text: str) -> bool:
    """'How many ...' over the corpus: the answer may sit in a different file than the first
    one that mentions the thing (the inventory of one store versus the directory of 88)."""
    return _COUNT.search(text or "") is not None


def _content_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in _STOP]


def is_confirmation(text: str) -> bool:
    """'Are you sure? Could you double check?' and nothing else of substance."""
    return _CONFIRM.search(text) is not None and len(_content_words(_CONFIRM.sub(" ", text))) <= 2


def is_scoped(text: str) -> bool:
    """The user said the question is about their documents ('based on the document ...')."""
    return _SCOPE.search(text or "") is not None


def is_followup(text: str) -> bool:
    """True when the question depends on an earlier one: it opens with a connective, points
    back with a pronoun, or is too short to name a subject, and carries no anchor of its own
    (a course code, a file name, a number pair)."""
    if _ANCHOR.search(text):
        return False
    if is_confirmation(text) or _OPENER.search(text):
        return True
    return bool(_PRONOUN.search(text)) or len(_content_words(text)) <= 2


def normalize_spoken(text: str, codes: Collection[str] = ()) -> str:
    """Spoken forms as the files write them: digits for spoken digits after a code word,
    one space inside a code ("MT211" -> "MT 211"), and a near-miss code snapped to the
    corpus's own ("MP 211" -> "MT 211" when only MT 211 exists)."""

    def spoken(m: re.Match[str]) -> str:
        digits = "".join(_DIGITS[w.lower()] for w in re.split(r"[\s-]+", m.group(2)))
        return f"{m.group(1).upper()} {digits}"

    out = _SPOKEN_CODE.sub(spoken, text)
    for pat, repl in _SPOKEN_ALIASES:
        out = pat.sub(repl, out)

    known = {c.upper() for c in codes}

    def glued(m: re.Match[str]) -> str:
        code = f"{m.group(1).upper()} {m.group(2)}{m.group(3).upper()}"
        if code in known or not known:
            return code
        # one letter off, same digits, exactly one candidate: the recognizer's slip
        letters, digits = code.split(" ")
        near = [
            k
            for k in known
            if k.split(" ")[-1] == digits
            and len(k.split(" ")[0]) == len(letters)
            and sum(a != b for a, b in zip(k.split(" ")[0], letters, strict=False)) == 1
        ]
        return near[0] if len(near) == 1 else code

    return _GLUED_CODE.sub(glued, out)


def strip_scope(text: str) -> str:
    """The question without 'in the document' style filler (kept when nothing else is left)."""
    out = _SCOPE.sub(" ", text)
    out = _SCOPE_HEAD.sub("", out)
    out = _SCOPE_TAIL.sub("", re.sub(r"\s{2,}", " ", out)).strip()
    return out if _content_words(out) else text


def add_synonyms(text: str) -> str:
    """The question plus the other word for the same thing, once each."""
    extra: list[str] = []
    low = text.lower()
    for pat, alt in _SYNONYMS:
        if pat.search(text) and alt not in low and alt not in extra:
            extra.append(alt)
    return f"{text} ({' '.join(extra)})" if extra else text


@dataclass
class Carry:
    """What the last document questions were about, for the next follow-up: the last
    standalone question (the subject) and the question after it, kept flat."""

    base: str = ""
    last: str = ""
    at: float = 0.0

    def get(self, now: float | None = None) -> str:
        if not self.base or ((now or time.monotonic()) - self.at) > CONTEXT_TTL_S:
            return ""
        parts = [self.base] + ([self.last] if self.last and self.last != self.base else [])
        return " | ".join(parts)[:CONTEXT_MAX_CHARS]

    def put(self, core: str, *, followup: bool, now: float | None = None) -> None:
        if followup and self.base:
            self.last = core
        else:
            self.base, self.last = core, ""
        self.at = now or time.monotonic()


def _tidy(text: str) -> str:
    return re.sub(r"\s+([?.,!])", r"\1", re.sub(r"\s{2,}", " ", text)).strip()


def rewrite(said: str, carry: Carry | None = None, codes: Collection[str] = ()) -> str:
    """The question to send to the documents. ``carry`` is updated with this turn's subject."""
    if not enabled() or not said.strip():
        return said
    prev = carry.get() if carry is not None else ""
    if prev and is_confirmation(said):
        # the same question again, subject included; the carry stays as it was
        base, _, last = prev.partition(" | ")
        return f"{last} (context: {base})" if last else base
    normal = normalize_spoken(said, codes)
    core = _tidy(strip_scope(normal))
    query = add_synonyms(core)
    followup = bool(prev) and is_followup(normal)
    if followup:
        query = f"{query} (context: {prev})"
    if carry is not None:
        carry.put(core, followup=followup)
    return query


def codes_from_db(db_path: str | Path) -> frozenset[str]:
    """Course/part codes written in the corpus ("MT 211", "AI 305"), upper-cased, one space."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            found: set[str] = set()
            pat = re.compile(r"\b([A-Z]{2,4})[ -]?(\d{3}[A-Z]?)\b")
            for (text,) in conn.execute("SELECT text FROM chunk_data"):
                found.update(f"{a} {b}" for a, b in pat.findall(text or ""))
            return frozenset(found)
        finally:
            conn.close()
    except Exception:
        return frozenset()
