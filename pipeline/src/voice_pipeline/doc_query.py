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
from collections import Counter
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
_SPOKEN_ALIASES = (
    (re.compile(r"\bseven[\s-]+eleven\b", re.I), "7-Eleven 7-11"),
    (re.compile(r"\borgani[sz]ational\s+chart\b", re.I), "org chart organizational chart"),
)

# "in the document", "based on the documents", "look at the files and tell me": the question
# is about the documents, the retrieval query is not
_SCOPE = re.compile(
    r"(?:\b(?:(?:as\s+)?(?:stated|described|shown|written|listed|given|mentioned)\s+in|as\s+per|"
    r"based\s+on|according\s+to|from|in|within|using|per|look(?:ing)?\s+(?:at|in|through)|"
    r"check(?:ing)?|search(?:ing)?)\s+(?:the|my|our|these|those|this)\s+"
    r"(?:uploaded\s+|attached\s+)?(?:documents?|docs?|files?|pdfs?|corpus|notes|folder|spreadsheets?)\b"
    r"(?:\s+and\s+(?:tell|show|give)\s+me)?)",
    re.I,
)
_SCOPE_TAIL = re.compile(r"[\s,;:.-]+$")
_SCOPE_HEAD = re.compile(r"^[\s,;:.-]*(?:(?:no|yes|okay|ok|so|and|well)\b)?[\s,;:.-]*", re.I)

# a store is also a branch/outlet in the files: add the other word, the originals stay
_SYNONYMS = (
    (re.compile(r"\bstores?\b", re.I), "branches"),
    (re.compile(r"\bbranch(?:es)?\b", re.I), "stores"),
)

# words that point back at an earlier answer; "there" and "this/that" alone do not ("how many
# deans are there", "a student that ...") and a short question is not a follow-up by length
_PRONOUN = re.compile(
    r"\b(?:it|its|those|them|these|he|his|him|she|her|hers|they|their|same|former|latter|"
    r"(?:that|this)\s+(?:one|course|student|person|store|branch|item|file|document|semester|year)|"
    r"first\s+one|last\s+one|of\s+those|from\s+those)\b",
    re.I,
)
_OPENER = re.compile(
    r"^\s*(?:and|also|then|but|how\s+about|what\s+about|what\s+else|"
    r"how\s+many\s+of|yes|no|yeah|okay)\b",
    re.I,
)
# "are you sure", "double check": the same question again, nothing new
_CONFIRM = re.compile(
    r"\b(?:are\s+you\s+(?:sure|certain)|double[\s-]?check|is\s+that\s+(?:right|correct|true)|"
    r"really|verify\s+that|check\s+again)\b",
    re.I,
)
_ANCHOR_CODE = re.compile(
    r"\b[A-Za-z]{2,4}\s?\d{3}[A-Za-z]?\b|\b\d{1,2}-\d{1,2}\b|\.(?:pdf|xlsx|docx)\b", re.I
)
_ANCHOR_CAPS = re.compile(r"\b[A-Z]{3,6}\b")  # UAI, CMU, BSAI: the question names its own subject
_STOP = frozenset(
    "a an the of to in on for and or is are was were be been do does did how what which who "
    "when where why can could would will you your me my i we us about based document documents "
    "tell look please many much sure check double".split()
)


def enabled() -> bool:
    return os.environ.get("DOC_QUERY_REWRITE", "1") != "0"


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
    if is_confirmation(text):
        return True
    if _ANCHOR_CODE.search(text) or _ANCHOR_CAPS.search(text):
        return False
    return _OPENER.search(text) is not None or _PRONOUN.search(text) is not None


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
        # "MT211" and "MT 211" are codes; "Cola 330" (a word and a size) is not
        looks_like_code = m.group(1).isupper() or not re.search(r"[\s-]", m.group(0)[:-3])
        if code in known:
            return code
        if not known:
            return code if looks_like_code else m.group(0)
        # one letter off, same digits, exactly one candidate: the recognizer's slip
        letters, digits = code.split(" ")
        near = [
            k
            for k in known
            if k.split(" ")[-1] == digits
            and len(k.split(" ")[0]) == len(letters)
            and sum(a != b for a, b in zip(k.split(" ")[0], letters, strict=False)) == 1
        ]
        if len(near) == 1 and looks_like_code:
            return near[0]
        return code if looks_like_code else m.group(0)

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
    glm: bool = False  # the last document turn asked for GLM; an immediate follow-up stays in it

    def get(self, now: float | None = None) -> str:
        if not self.base or ((now or time.monotonic()) - self.at) > CONTEXT_TTL_S:
            return ""
        parts = [self.base] + ([self.last] if self.last and self.last != self.base else [])
        return " | ".join(parts)[:CONTEXT_MAX_CHARS]

    def put(self, core: str, *, followup: bool, glm: bool = False, now: float | None = None) -> None:
        self.glm = glm
        core = _tidy(_GLM_CUE.sub("", core)) or core
        if followup and self.base:
            self.last = core
        else:
            self.base, self.last = core, ""
        self.at = now or time.monotonic()


# the spoken "use GLM" cue (hard_mode.py owns the real detector; this copy only keeps it out of the
# carried context, where it would turn the next plain follow-up into a GLM turn by accident)
_GLM = r"(?:glm|g\s+l\s+m)"
_GLM_CUE = re.compile(
    rf"(?:\b(?:use|using|with|via|ask|try)\s+{_GLM}(?:[\s-]+(?:v?5(?:\.3)?|flash|mode))*\b"
    rf"|\b{_GLM}(?:[\s-]+(?:v?5(?:\.3)?|flash))*\s+mode\b)[,;:\s]*",
    re.I,
)


def has_glm_cue(text: str) -> bool:
    return _GLM_CUE.search(text or "") is not None


def _quiet(text: str) -> str:
    """Title-case words of 4+ letters in lowercase: what the rewrite adds must not look like a
    name the user said (the answer check wants every capitalised question word in the cited
    passage); codes like 'MT 211' and acronyms are left alone."""
    return re.sub(r"\b[A-Z][a-z]{3,}\b", lambda m: m.group(0).lower(), text)


def _tidy(text: str) -> str:
    return re.sub(r"\s+([?.,!])", r"\1", re.sub(r"\s{2,}", " ", text)).strip()


def rewrite(
    said: str,
    carry: Carry | None = None,
    codes: Collection[str] = (),
    acronyms: Lexicon | None = None,
) -> str:
    """The question to send to the documents. ``carry`` is updated with this turn's subject."""
    if not enabled() or not said.strip():
        return said
    prev = carry.get() if carry is not None else ""
    if prev and is_confirmation(said):
        # the same question again, subject included; the carry stays as it was
        base, _, last = prev.partition(" | ")
        return f"{last} (context: {_quiet(base)})" if last else base
    normal = normalize_spoken(said, codes)
    core = _tidy(expand_acronyms(strip_scope(normal), acronyms))
    query = add_synonyms(core)
    followup = bool(prev) and is_followup(normal)
    glm = has_glm_cue(core)
    if followup:
        query = f"{query} (context: {_quiet(prev)})"
        if carry is not None and carry.glm and not glm:
            query = f"use GLM {query}"  # the task goes on in the mode it started in
            glm = True
    if carry is not None:
        carry.put(core, followup=followup, glm=glm)
    return query


_PHRASE = re.compile(
    r"\b((?:[A-Z]{2} )?[A-Z][a-z]+(?:(?: (?:of|and|for|in)) [A-Z][a-z]+| [A-Z][a-z]+){1,4})\b"
)
# "Bachelor of Science in Applied Intelligence (BSAI)": the document defines it itself
_DEFINED = re.compile(r"\b([A-Z][\w&'-]*(?: (?:[A-Z][\w&'-]*|of|and|in|for|the))*) \(([A-Z]{2,8})\)")
# the course-coding legend ("AI      Applied Intelligence (major core ...)") and the category table
# ("Computing & Systems     CS      6      18")
_LEGEND = re.compile(
    r"^([A-Z]{2,4})(?:[ \t]*/[ \t]*([A-Z]{2,4}))?[ \t]+([A-Z][a-z][^\n(]{2,70}?)(?:[ \t]*\(|[ \t]{2,}|$)",
    re.M,
)
_CATEGORY = re.compile(
    r"^([A-Z][A-Za-z&]+(?: [A-Za-z&]+){0,4}?)(?: Core)?[ \t]+([A-Z]{2,4})[ \t]+\d+[ \t]+\d+", re.M
)
_LEGEND_HEAD = re.compile(r"Coding System[^\n]*\n((?:[^\n]*\n){0,14})")
# plain-English abbreviations a document uses without defining; kept only when it uses them
_GENERIC = {
    "AY": "Academic Year", "GWA": "General Weighted Average", "CIO": "Chief Information Officer",
    "CEO": "Chief Executive Officer", "CFO": "Chief Financial Officer",
    "NSTP": "National Service Training Program",
}  # fmt: skip
_PREFIX_CUE = re.compile(r"\b([A-Z]{2,4})(?= (?:courses?|subjects?|classes|prefix|major)\b)")


@dataclass(frozen=True)
class Lexicon:
    """What the corpus's own abbreviations stand for."""

    acronyms: dict[str, str]  # 'BSAI' -> 'BS Applied Intelligence', 'VC' -> 'Vice Chancellor'
    prefixes: dict[str, str]  # course-code prefixes: 'AI' -> 'Applied Intelligence'


def _initials(phrase: str) -> list[str]:
    words = phrase.split()
    caps = [w for w in words if w[0].isupper()]
    forms = ["".join(w[0] for w in caps)]
    if len(words[0]) == 2 and words[0].isupper() and len(caps) > 1:
        forms.append(words[0] + "".join(w[0] for w in caps[1:]))
    return forms


def acronyms_from_phrases(phrases: Collection[str], present: Collection[str] = ()) -> dict[str, str]:
    """'BSAI' -> 'BS Applied Intelligence', 'UAI' -> 'University of Applied Intelligence': the
    initials of a capitalised phrase (a leading two-letter degree word counts whole). Two-letter
    forms ('VC' for Vice Chancellor) only when the corpus itself writes them (``present``).
    ``phrases`` come most frequent first; the first phrase to claim an acronym keeps it."""
    out: dict[str, str] = {}
    here = {p.upper() for p in present}
    for phrase in phrases:
        for f in _initials(phrase):
            if 3 <= len(f) <= 6 or (len(f) == 2 and f in here):
                out.setdefault(f, phrase)
    return out


def _ngrams(text: str) -> Counter[str]:
    """Every run of 2-5 capitalised words (small joiners allowed inside) in the prose."""
    seen: Counter[str] = Counter()
    for phrase in _PHRASE.findall(text):
        words = phrase.split()
        for i in range(len(words)):
            for j in range(i + 2, min(len(words), i + 5) + 1):
                run = words[i:j]
                if run[0].islower() or run[-1].islower():
                    continue
                seen[" ".join(run)] += 1
    return seen


def lexicon_from_text(text: str) -> Lexicon:
    """The acronyms and course prefixes a corpus's prose defines or implies. ``text`` is the
    prose files only: product and person names in a spreadsheet make 'Virginia Can' -> VC."""
    acr: dict[str, str] = {}
    pre: dict[str, str] = {}
    for phrase, abbr in _DEFINED.findall(text):
        phrase = re.sub(r"^(?:of|and|in|for|the) ", "", phrase.strip())
        if len(phrase.split()) >= 2 and any(abbr == f or abbr in f for f in _initials(phrase)):
            acr.setdefault(abbr, phrase)
    for title, code in _CATEGORY.findall(text):
        pre.setdefault(code, title.strip())
    for block in _LEGEND_HEAD.findall(text):
        for code, code2, title in _LEGEND.findall(block):
            title = title.strip(" ,")
            if len(title) >= 4:
                for c in (code, code2):
                    if c:
                        pre.setdefault(c, title)
    for code, title in pre.items():
        if len(code) >= 3:
            acr.setdefault(code, title)
    caps_n: Counter[str] = Counter(re.findall(r"\b[A-Z]{2,6}\b", text))
    caps = set(caps_n)
    best: dict[str, tuple[int, int, str]] = {}
    for phrase, n in _ngrams(text).items():
        for f in _initials(phrase):
            # a phrase seen once still counts when the corpus writes its letters 2+ times
            if n < 2 and not (len(f) >= 3 and caps_n[f] >= 2):
                continue
            # two letters are usually something else in a table ('UP' unit price, 'BS'): only
            # when written 3+ times and the phrase is at least as common as the letters
            if len(f) == 2 and (caps_n[f] < 3 or n < caps_n[f]):
                continue
            if f in caps and f not in acr and f not in pre:
                key = (-n, len(phrase), phrase)
                if f not in best or key < best[f]:
                    best[f] = key
    for f, (_n, _l, phrase) in best.items():
        acr.setdefault(f, phrase)
    for k, v in _GENERIC.items():
        if k in caps:
            acr.setdefault(k, v)
    return Lexicon(acr, pre)


def acronyms_from_db(db_path: str | Path) -> Lexicon:
    """The corpus's acronyms ('BSAI', 'VC', 'UAI') and course prefixes ('AI', 'CS', 'MT')."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            names = " ".join(
                re.sub(r"[_/.-]", " ", r) for (r,) in conn.execute("SELECT DISTINCT rel_key FROM chunk_data")
            )
            text = names + "\n" + "\n".join(
                t or ""
                for (t,) in conn.execute(
                    "SELECT text FROM chunk_data WHERE fmt NOT IN ('xlsx','xls','csv','tsv','ods')"
                )
            )
        finally:
            conn.close()
        return lexicon_from_text(text)
    except Exception:
        return Lexicon({}, {})


def expand_acronyms(text: str, lex: Lexicon | None) -> str:
    """'a BSAI student' -> 'a BSAI (BS Applied Intelligence) student', 'AI courses' ->
    'AI (Applied Intelligence) courses': the files write the phrase, people say the letters."""
    if lex is None or not (lex.acronyms or lex.prefixes):
        return text
    low = text.lower()

    def spell(abbr: str, phrase: str, whole: str) -> str:
        return whole if phrase.lower() in low else f"{whole} ({_quiet(phrase)})"

    def prefix(m: re.Match[str]) -> str:
        phrase = lex.prefixes.get(m.group(1))
        return spell(m.group(1), phrase, m.group(0)) if phrase else m.group(0)

    out = _PREFIX_CUE.sub(prefix, text)

    def one(m: re.Match[str]) -> str:
        tok = m.group(0)
        phrase = lex.acronyms.get(tok.upper())
        if not phrase or (len(tok) == 2 and not tok.isupper()):
            return tok
        return spell(tok, phrase, tok)

    return re.sub(r"(?<![\w(])[A-Za-z]{2,6}(?![\w)])", one, out)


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
