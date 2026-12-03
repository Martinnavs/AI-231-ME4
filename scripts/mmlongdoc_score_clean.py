"""score_clean - the MMLongBench-Doc shadow diagnostic metric (ticket 278, T1).

A WRAPPER around the vendored official rules: the official file
(``scripts/mmlongdoc_eval_score.py``) stays byte-identical (its sha256 is pinned
in ``tests/test_mmlongdoc_score_clean.py``) and the official score is always
reported first. score_clean is applied on top of the official score, reported
NEXT TO it, and never replaces it - it exists so the harness/gold-error rows
found by the Reconvene E review (section 2) can be read without touching the
official rules.

Rules (each named after the row that motivated it, Reconvene E section 2):

1. ``unit_comma_strip`` (q1022) - Int/Float answers are normalized before
   numeric comparison: currency symbols and thousands separators are
   stripped, and the trailing unit word (thousand/million/billion/
   trillion/crore/lakh/lac) is compared SCALE-AWARE (ticket 321, critique
   A6 / flaw 5 - the old strip-without-scaling let a 1000x error pass):
   a unit word on both sides requires the SAME unit (``41 billion`` !=
   ``41 million``, ``5 lakh`` != ``5 crore``); a unit word on exactly one
   side credits only when the numbers agree AFTER SCALING the marked side
   (``$41,190 million`` = 4.119e10 must NOT match 41190, while
   ``5 million`` == ``5000000``); a unit word on one side and a % on the
   other is never equal. A trailing % ALONE is NOT a scale marker for this
   rule (ticket 321b: the orchestrator's 40-row hand grading found the item-
   1 fix scoring ``X%`` vs ``X`` 0.0 where the official scores 1.0 - q0277,
   q0366, q1039): percent rows take the plain official path, so the official
   percent semantics are restored exactly (``3%`` == ``3`` == ``0.03``,
   ``5%`` != ``50``) and an identical pair always scores 1.0. Plain numbers
   (no marker) keep the official comparison exactly; the official headline
   is reported first and is never touched. (The official
   ``get_clean_string`` strips neither commas nor "million" - its
   ``rstrip("million")`` lines are no-ops.)
2. ``acronym_parens`` (q0996) - a Str answer is also compared against the
   content of its parentheticals, so "NTIC" matches
   "Nottingham Trent International College (NTIC)". The base (paren-stripped)
   candidate is always kept, so the score never drops below the official.
3. ``x_times`` (q0985) - the multiplication sign U+00D7 is normalized to "x"
   (and vice versa) in Str answers and list items.
4. ``assignment_match`` (q1060) - list answers are matched order-INsensitive
   by best-pair assignment instead of the official ``sorted()``+``zip()``,
   which misaligns the moment an article shifts the sort order ("the purchase
   price..." vs "purchase price..."). Items are article-insensitive (a leading
   a/an/the is ignored) and an item that is the other item minus only explicit
   safe tokens (a generic suffix like "County" / "Inc." / "Ltd" or a list
   number like "6. ", the shorter side still covering >= 80% of the longer
   side's non-safe tokens) scores 1.0 (ticket 321 item 2: the old rule
   credited ANY 4+ char word-boundary substring, so "United States" matched
   "United States Steel"). The list score is the min of the assigned
   pair scores, the same min(ANLS) aggregation as the official.
5. ``float_list_tolerance`` (q0642) - when every element on both sides is a
   number, the lists are matched (order-insensitively) with
   ``is_float_equal(..., rel_tol=0.01)``: 1.0 when all elements match within
   tolerance, 0.0 otherwise (the official exact join scores 0.0).
6. ``unwrap_singleton_list`` (ticket 340, Haiku q0141/q0382) - for
   Int/Float/Str answers, when the extracted prediction is a ONE-element
   list (``"['3']"``, ``"[3]"``, ``'["Blue"]'`` - the Qwen/Haiku extractor
   sometimes wraps a correct single value in a list, which makes the
   official ``int(float("['3']"))`` raise and score 0.0), the single
   element is used. Multi-element lists are NOT unwrapped and a List gold
   keeps today's behaviour (the List branch is untouched by this rule).
7. ``list_item_prefix_strip`` (ticket 340, Haiku q0832) - a leading
   "Unit N:" label on a LIST item (the Haiku extractor's "Unit 1: ..."
   phrasing of two distinct unit names, which the official
   sorted-then-zip pairing cross-matches) carries no answer content: it is
   stripped from the items and the list re-scored; the stripped score is
   used only when it beats the un-stripped one, so a wrong item can never
   earn credit through the prefix (the item still has to match its gold).
8. ``conjunct_split`` (ticket 340, q0375) - when the gold is an n-item
   LIST and the extraction is a single PROSE string joining the items with
   " and " / ";" (``"5.3% and 5.2%"`` - the official List branch sees one
   item, the lengths differ, and the row scores 0.0), the string is split
   on the conjunction and scored through the normal list pipeline - but
   only when the split yields exactly n non-empty parts (any other count
   keeps the official 0.0). Each part still has to match its gold item
   (the usual item/float-list scoring), so a wrong value never earns
   credit through the split.

Gold overrides (``eval/mmlongdoc/gold_overrides.json``, versioned): the
upstream gold errors the review found, each with a reason and a source.
Actions: ``corrected_gold`` (score against the corrected value, counted in the
clean headline), ``exclude`` (q1084: corrupted row, counted separately, never
in the clean headline) and ``disputed`` (q1016/q1017: disputed definition,
separate bucket, never in the clean). Excluded/disputed rows contribute 0.0 to
the clean numerator and stay in the denominator - the review's own arithmetic
(the +3.8 to +6.2 pp estimate) uses the same denominator as the official
headline, so the two stay comparable.

Unanswerable strata (diagnostic partition of the unanswerable rows, first
match wins): ``zero_chunk_pdf`` (the gold document has no text in the corpus
DB - any status, the credit is structural), ``clean_refusal`` (the model said
not answerable AFTER THE LANE ACTUALLY RAN: the real lane's status "none" is
the model's own none/empty answer, an accepted row whose extraction is
"Not answerable", or an explicit ``refused`` flag - with ``calls > 0`` and a
gold document that has chunks, the zero-chunk docs being taken by
``zero_chunk_pdf`` first), ``produced_nothing`` (ticket 321 item 3: the same
refusal signals, but the lane produced nothing - ``calls == 0``: a
broken/empty pipeline must not earn the 1.0 refusal credit; the old
``clean_refusal`` did not separate "the model judged it unanswerable" from
"retrieval or the pipeline produced nothing", so a dead lane scored 100% on
unanswerables), ``timeout_or_error`` (status error/timeout or no answer line)
and ``answered`` (the model gave an answer line - a genuine miss on an
unanswerable row). The headline unanswerable accuracy is ``clean_refusal``
only (refused after reading); the other strata are reported beside it.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
DEFAULT_OVERRIDES = REPO_ROOT / "eval" / "mmlongdoc" / "gold_overrides.json"

NOT_ANSWERABLE = "Not answerable"
FLOAT_REL_TOL = 0.01
#: The scale multiplier of each unit word (ticket 321 item 1: scale-aware
#: comparison; lakh = lac = lacs = 1e5, crore = 1e7 - the Indian units).
UNIT_MULTIPLIERS: dict[str, float] = {
    "thousand": 1_000.0,
    "lakh": 100_000.0,
    "lac": 100_000.0,
    "lacs": 100_000.0,
    "crore": 10_000_000.0,
    "million": 1_000_000.0,
    "billion": 1_000_000_000.0,
    "trillion": 1_000_000_000_000.0,
}
UNIT_WORDS = tuple(UNIT_MULTIPLIERS)
_UNIT_WORD_RE = re.compile(
    r"\s+(" + "|".join(sorted(UNIT_MULTIPLIERS, key=len, reverse=True)) + r")$"
)
_NUM_STRIP_CHARS = ("$", ",", "\u20b9", "\u00a2", "\u00a3", "\u20ac", "\u00a5")
ARTICLES = ("the", "a", "an")
OVERRIDE_ACTIONS = ("corrected_gold", "exclude", "disputed")
UNANS_STRATA = (
    "clean_refusal",
    "produced_nothing",
    "zero_chunk_pdf",
    "timeout_or_error",
    "answered",
)


def load_official() -> Any:
    """``scripts/mmlongdoc_eval_score.py``: the vendored official rules,
    byte-identical (do not edit; the sha256 is pinned in the tests)."""
    name = "mmlongdoc_eval_score"
    module = sys.modules.get(name)
    if module is not None:
        return module
    path = HERE / "mmlongdoc_eval_score.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --- the clean rules (pure; the official file is never modified) ---------------
def clean_number(value: Any) -> str:
    """Rule 1 (q1022): strip currency symbols, thousands separators, trailing
    unit words (million/.../lacs) and a trailing %; lowercase. Never raises."""
    t = str(value or "").strip().lower()
    for ch in _NUM_STRIP_CHARS:
        t = t.replace(ch, "")
    t = re.sub(r"\s+", " ", t).strip()
    prev = None
    while prev != t:
        prev = t
        for unit in UNIT_WORDS:
            if t == unit:
                t = ""
            elif t.endswith(" " + unit):
                t = t[: len(t) - len(unit)].rstrip()
    return t.rstrip("%").strip()


def is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def parse_scaled_number(value: Any) -> tuple[float, str | None, bool] | None:
    """Rule 1 (ticket 321 item 1): ``(number, unit, percent)`` after stripping
    currency symbols, thousands separators, a trailing unit word and a
    trailing %. ``unit`` is the unit word (None when absent), ``percent`` is
    True for a trailing %. None when the remainder is not a number."""
    t = str(value or "").strip().lower()
    for ch in _NUM_STRIP_CHARS:
        t = t.replace(ch, "")
    t = re.sub(r"\s+", " ", t).strip()
    percent = t.endswith("%")
    if percent:
        t = t[:-1].rstrip()
    unit = None
    m = _UNIT_WORD_RE.search(t)
    if m:
        unit = m.group(1)
        t = t[: m.start()].rstrip()
    if not t:
        return None
    try:
        return float(t), unit, percent
    except ValueError:
        return None


def _numbers_agree(official: Any, a: float, b: float) -> bool:
    """The official numeric tolerance (rel_tol 0.01) WITHOUT the percent
    candidate: the scale marker is handled by ``numeric_match``, not by
    fudging the comparison."""
    return bool(official.is_float_equal(a, b, include_percentage=False, is_close=True))


def numeric_match(official: Any, gold: Any, pred: Any) -> bool:
    """Rule 1 (ticket 321 item 1, corrected by ticket 321b): the scale-aware
    numeric comparison.

    A unit word (thousand/million/billion/trillion/crore/lakh/lac) on at
    least one side:

    - a unit word on both sides: the SAME unit and the numbers agree
      (``41 billion`` != ``41 million``, ``5 lakh`` != ``5 crore``);
    - a unit word on exactly one side: the numbers must agree AFTER
      SCALING the marked side (the ticket's rule: the scale is
      explicit on one side, so ``$41,190 million`` = 4.119e10 != 41190,
      while ``5 million`` == ``5000000``);
    - a unit word on one side and a % on the other: never equal.

    No unit word on either side (plain numbers, or a trailing % on one or
    both sides): EXACTLY the official comparison (rel_tol 0.01, incl. the
    official percent-candidate semantics - ticket 321b: the percent sign
    must NOT make a numerically equal pair unequal, ``3%`` == ``3`` ==
    ``0.03``, ``5%`` != ``50``; the item-1 "scale the % side by 0.01"
    branch scored the official-1.0 rows q0277/q0366/q1039 0.0 and was
    removed). Percent and scale words are different families: only unit
    words are scaled; the official headline is reported first and is never
    touched."""
    ga = parse_scaled_number(gold)
    pa = parse_scaled_number(pred)
    if ga is None or pa is None:
        return False
    an, au, ap = ga
    bn, bu, bp = pa
    if au is not None and bu is not None:
        if ap != bp:
            return False
        return UNIT_MULTIPLIERS[au] == UNIT_MULTIPLIERS[bu] and _numbers_agree(official, an, bn)
    if (au is not None) != (bu is not None):
        if ap or bp:
            return False  # a unit word on one side and a % on the other
        if au is not None and bu is None:
            return _numbers_agree(official, an * UNIT_MULTIPLIERS[au], bn)
        if bu is not None and au is None:
            return _numbers_agree(official, an, bn * UNIT_MULTIPLIERS[bu])
        return False
    return bool(official.is_float_equal(an, bn, include_percentage=True, is_close=True))


def norm_text(value: Any) -> str:
    """Rules 3+4 normalization for text items (q0985, q1060): U+00D7 -> 'x',
    spaces after commas dropped (the gold 'Food Safety,Nutrition' style),
    whitespace collapsed, lowercased."""
    t = str(value or "").replace("\u00d7", "x").lower()
    t = t.replace(" ,", ",").replace(", ", ",")
    return re.sub(r"\s+", " ", t).strip()


def strip_articles(text: str) -> str:
    """Rule 4 (q1060): article-insensitive matching - one leading a/an/the."""
    t = text.strip()
    for a in ARTICLES:
        if t == a:
            return ""
        if t.startswith(a + " "):
            return t[len(a) + 1 :].strip()
    return t


#: Rule 7 (ticket 340, q0832): the one list-item prefix shape that carries
#: no answer content - a "Unit N:" label (the Haiku extractor's phrasing).
_ITEM_PREFIX_RE = re.compile(r"^\s*unit\s+\d+\s*:\s*", re.IGNORECASE)


def strip_item_prefix(text: Any) -> str:
    """Rule 7 (ticket 340, q0832): drop a leading "Unit N:" label from a
    list item when the item still has content after it. Only this one
    prefix shape is stripped (case-insensitive); an item that is nothing
    but the label is left alone, as is every item without the label."""
    t = str(text or "")
    m = _ITEM_PREFIX_RE.match(t)
    if m is not None and t[m.end() :].strip():
        return t[m.end() :].strip()
    return t


#: Rule 8 (ticket 340, q0375): the prose conjunctions under which a single
#: string extraction may be split into list items - "and" or ";". (Commas
#: are not here on purpose: a comma-joined string is already split by
#: ``_to_list`` under today's behaviour.)
_CONJUNCT_RE = re.compile(r"\s+and\s+|\s*;\s*", re.IGNORECASE)


def conjunct_split(value: Any, n: int) -> list[str] | None:
    """Rule 8 (ticket 340, q0375): split a prose-joined extraction into
    ``n`` items when - and only when - the split on " and " / ";" yields
    exactly ``n`` non-empty parts (the gold is an n-item list and the
    extraction is one string, e.g. ``"5.3% and 5.2%"``). None otherwise;
    the caller then keeps the official behaviour (0.0 on the length
    mismatch)."""
    t = str(value or "").strip()
    if not t or n <= 1:
        return None
    parts = [p.strip() for p in _CONJUNCT_RE.split(t) if p.strip()]
    if len(parts) != n:
        return None
    return parts


def singleton_list_element(value: Any) -> Any | None:
    """Rule 6 (ticket 340, q0141/q0382): the element of a ONE-element list.
    ``value`` is a real list/tuple or a ``[...]`` string (the Qwen/Haiku
    extractor sometimes wraps a correct single value in a list: ``"['3']"``,
    ``"[3]"``, ``'["Blue"]'``). None otherwise - in particular a
    MULTI-element list is never unwrapped, and a nested one-element list
    of lists is not (a genuinely multi-part answer must keep going through
    the List branch)."""
    if isinstance(value, (list, tuple)):
        seq: Any = value
    else:
        s = str(value or "").strip()
        if not (s.startswith("[") and s.endswith("]")):
            return None
        try:
            seq = eval(s)  # noqa: S307 - same trust as _to_list / the official rule
        except Exception:
            return None
    if not isinstance(seq, (list, tuple)) or len(seq) != 1:
        return None
    elem = seq[0]
    if isinstance(elem, (list, tuple)):
        return None
    return elem


def paren_candidates(text: str) -> list[str]:
    """Rule 2 (q0996): the base string (parentheticals removed) plus the
    content of every parenthetical. With no parentheses this is [text]."""
    base = re.sub(r"\s*\([^)]*\)", "", text).strip()
    out = [base] if base else []
    for m in re.finditer(r"\(([^)]*)\)", text):
        inner = m.group(1).strip()
        if inner:
            out.append(inner)
    return out or [text]


def _boundary(haystack: str, needle: str) -> bool:
    """``needle`` occurs in ``haystack`` at a word boundary."""
    start = 0
    while True:
        i = haystack.find(needle, start)
        if i < 0:
            return False
        before = haystack[i - 1] if i > 0 else " "
        j = i + len(needle)
        after = haystack[j] if j < len(haystack) else " "
        if not before.strip() and not after.strip():
            return True
        start = i + 1


#: Rule 4 (ticket 321 item 2): the generic, low-information tokens that may
#: differ between an item pair and still earn the 1.0 substring credit -
#: legal/geographic suffixes in the 'County' / 'Inc.' / 'Ltd' style (q0822).
SAFE_ITEM_TOKENS = frozenset(
    {
        "county",
        "inc",
        "ltd",
        "llc",
        "pllc",
        "plc",
        "corp",
        "corporation",
        "co",
        "company",
        "incorporated",
    }
)
_SAFE_NUM_TOKEN_RE = re.compile(r"[0-9]{1,3}")


def _safe_item_token(token: str) -> bool:
    """A safe token: one of the explicit generic suffix words, or a
    list-number token like '6' / '2)' (the 'list number like 6. ' prefix of
    the old rule 4 motivation, q0140). Dots/parens carry no meaning here."""
    t = token.rstrip(".):")
    return bool(t) and (t in SAFE_ITEM_TOKENS or _SAFE_NUM_TOKEN_RE.fullmatch(t) is not None)


def _safe_suffix_credit(shorter: str, longer: str) -> bool:
    """Rule 4 (ticket 321 item 2): the 1.0 substring credit, restricted. The
    shorter item is credited against the longer one only when the longer
    item is the shorter item plus ONLY explicit safe tokens (a generic
    suffix like 'County' / 'Inc.' / 'Ltd', or a list-number prefix like
    '6.') AND the shorter side still covers at least 80% of the longer
    side's non-safe tokens. The old rule credited ANY 4+ char word-boundary
    substring, so 'United States' matched 'United States Steel' and 'east'
    matched a full phrase (critique A6 / flaw 5)."""
    short = re.findall(r"[0-9a-z]+", shorter)
    long = re.findall(r"[0-9a-z]+", longer)
    if not short or not long or len(short) > len(long):
        return False
    idx = None
    for i in range(len(long) - len(short) + 1):
        if long[i : i + len(short)] == short:
            idx = i
            break
    if idx is None:
        return False
    extra = long[:idx] + long[idx + len(short) :]
    if any(not _safe_item_token(t) for t in extra):
        return False
    core = [t for t in long if not _safe_item_token(t)]
    if not core:
        return False
    return len(short) / len(core) >= 0.8


def item_score(official: Any, gold_item: str, pred_item: str) -> float:
    """One list-item pair (rule 4): official ANLS on the official-cleaned,
    x-normalized, article-stripped items, or 1.0 when one item is the other
    minus only explicit safe tokens (a generic suffix like 'County' /
    'Inc.' / 'Ltd' or a list number like '6. ', the shorter side still
    covering >= 80% of the longer side's non-safe tokens - q0822, q0140;
    ticket 321 item 2 replaced the old any-4+-char-substring credit, which
    let 'United States' match 'United States Steel')."""
    g = strip_articles(norm_text(official.get_clean_string(gold_item)))
    p = strip_articles(norm_text(official.get_clean_string(pred_item)))
    if g and p:
        if g == p:
            return 1.0
        if len(g) >= 4 and _boundary(p, g) and _safe_suffix_credit(g, p):
            return 1.0
        if len(p) >= 4 and _boundary(g, p) and _safe_suffix_credit(p, g):
            return 1.0
    return float(official.anls_compute(g, p))


def _to_list(value: Any) -> list[str] | None:
    """List branch input: real lists pass through; a '[...]' string is parsed
    the official way (``eval``); a plain string with commas is split (the
    extractor sometimes returns a comma-joined string - q0822). None when the
    value cannot become a list (the official is called instead)."""
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    s = str(value or "").strip()
    if s.startswith("["):
        try:
            parsed = eval(s)  # noqa: S307 - the official rule does the same
        except Exception:
            return None
        if isinstance(parsed, (list, tuple)):
            return [str(v) for v in parsed]
        return None
    if "," in s:
        return [x.strip() for x in s.split(",") if x.strip()]
    return [s]


def _float_list_score(official: Any, gt: list[str], pred: list[str]) -> float | None:
    """Rule 5 (q0642): every element on both sides is a number -> the lists
    are matched order-insensitively with the scale-aware numeric comparison
    (rule 1, ticket 321: rel_tol 0.01 for plain numbers; a scale marker is
    handled by ``numeric_match``): 1.0 when all elements match, 0.0 otherwise
    (the official exact join scores 0.0). None when either side is not a pure
    number list."""
    nums = []
    for items in (gt, pred):
        out: list[float] = []
        for x in items:
            t = clean_number(x)
            if not is_number(t):
                return None
            out.append(float(t))
        nums.append(out)
    g, p = nums
    remaining = list(range(len(p)))
    for gi in range(len(g)):
        for i in remaining:
            if numeric_match(official, gt[gi], pred[i]):
                remaining.remove(i)
                break
        else:
            return 0.0
    return 1.0


def _assign_score(official: Any, gt: list[str], pred: list[str]) -> float:
    """Rule 4 (q1060): order-insensitive best-pair assignment; the list score
    is the min of the assigned pair scores (the official's min(ANLS)
    aggregation, minus the sorted-zip misalignment)."""
    scores = [[item_score(official, g, p) for p in pred] for g in gt]
    used_g: set[int] = set()
    used_p: set[int] = set()
    pairs: list[float] = []
    for _ in range(len(gt)):
        best = (0.0, None, None)
        for i in range(len(gt)):
            if i in used_g:
                continue
            for j in range(len(pred)):
                if j in used_p:
                    continue
                if scores[i][j] > best[0]:
                    best = (scores[i][j], i, j)
        pairs.append(best[0])
        used_g.add(best[1])
        used_p.add(best[2])
    return min(pairs)


def _official(official: Any, gold: Any, pred: Any, fmt: str) -> float:
    """The vendored official rule, called exactly as the official pipeline
    calls it (the List branch prints debug output; it is silenced, not
    removed)."""
    with contextlib.redirect_stdout(io.StringIO()):
        return float(official.eval_score(gold, pred, fmt))


def _list_branch(
    official: Any, base: float, gt: list[str], pd: list[str]
) -> tuple[float, list[str]]:
    """The List scoring pipeline (ticket 340 refactor of the inline tail of
    ``clean_score``): the float-list tolerance (rule 5) when both sides are
    pure number lists, else the order-insensitive best-pair assignment
    (rule 4). ``base`` is the official score for the SAME row; a rule name
    is returned only when it beats the official."""
    fl = _float_list_score(official, gt, pd)
    if fl is not None:
        if fl > base:
            return fl, ["float_list_tolerance"]
        return fl, []
    score = _assign_score(official, gt, pd)
    if score > base:
        return score, ["assignment_match"]
    return score, []


def clean_score(official: Any, gold: Any, pred: Any, fmt: str) -> tuple[float, list[str]]:
    """The clean score for one (gold, pred, format) triple + the rules that
    actually applied (empty when the clean score equals the plain official
    path). Equals the official score for rows no rule touches."""
    fmt = str(fmt or "Str")
    rules: list[str] = []
    # Rule 6 (ticket 340, q0141/q0382): a one-element list wrapping a single
    # scalar value - unwrap it before the scalar branch sees it. Multi-element
    # lists are not unwrapped and the List branch (List gold) keeps today's
    # behaviour, so this only fires for Int/Float/Str formats.
    if fmt in ("Int", "Float", "Str", "None"):
        elem = singleton_list_element(pred)
        if elem is not None:
            rules.append("unwrap_singleton_list")
            pred = elem
    if fmt in ("Int", "Float"):
        g, p = clean_number(gold), clean_number(pred)
        if is_number(g) and is_number(p):
            if g != str(gold or "").strip() or p != str(pred or "").strip():
                rules.append("unit_comma_strip")
            ga, pa = parse_scaled_number(gold), parse_scaled_number(pred)
            if ga is not None and pa is not None and (ga[1] is not None or pa[1] is not None):
                # a unit word (scale marker) on at least one side: the
                # scale-aware comparison (ticket 321 item 1). A trailing %
                # ALONE is NOT routed here (ticket 321b): percent rows fall
                # through to the plain official path below, so the official
                # percent semantics are restored exactly ("3%" == "3" ==
                # "0.03") and an identical pair always scores 1.0
                return float(numeric_match(official, gold, pred)), rules
            if fmt == "Int":
                try:
                    return float(int(g) == int(float(p))), rules
                except ValueError:
                    pass  # a decimal gold/pred is compared as Float (q0380)
            ok = official.is_float_equal(float(g), float(p), include_percentage=True, is_close=True)
            return float(ok), rules
        # the unwrap (rule 6) may still have applied: keep its name
        return _official(official, gold, pred, fmt), rules
    if fmt in ("Str", "None"):
        base = _official(official, gold, pred, fmt)
        g_raw, p_raw = norm_text(gold), norm_text(pred)
        best, best_rule = float(base), None
        g_cands = paren_candidates(g_raw)
        p_cands = paren_candidates(p_raw)
        if official.is_exact_match(official.get_clean_string(g_raw)):
            gc = official.get_clean_string(g_raw)
            for idx, pc in enumerate(p_cands):
                v = float(gc == official.get_clean_string(pc))
                if v > best:
                    best, best_rule = v, ("acronym_parens" if idx else None)
        else:
            for gi, gc_cand in enumerate(g_cands):
                g2 = official.get_clean_string(gc_cand)
                for pi, pc_cand in enumerate(p_cands):
                    v = float(official.anls_compute(g2, official.get_clean_string(pc_cand)))
                    if v > best:
                        best, best_rule = v, ("acronym_parens" if (gi or pi) else None)
        if best > base:
            if best_rule:
                rules.append(best_rule)
            if "\u00d7" in str(gold or "") or "\u00d7" in str(pred or ""):
                rules.append("x_times")
            elif not rules:
                rules.append("text_norm")
        return best, rules
    # List (and any other format): the official's list branch
    gt_l, pd_l = _to_list(gold), _to_list(pred)
    if gt_l is None or pd_l is None:
        return _official(official, gold, pred, fmt), []
    split = False
    if len(gt_l) != len(pd_l):
        # Rule 8 (ticket 340, q0375): a prose-joined extraction against an
        # n-item gold list: split on the conjunctions, but only when the
        # split yields exactly n non-empty parts (any other count keeps the
        # official 0.0).
        if len(gt_l) > 1 and len(pd_l) == 1:
            conj = conjunct_split(pd_l[0], len(gt_l))
            if conj is not None:
                pd_l = conj
                split = True
            else:
                return 0.0, []
        else:
            return 0.0, []
    base = _official(official, gold, pred, fmt)
    score, score_rules = _list_branch(official, base, gt_l, pd_l)
    if split and score > base:
        score_rules.append("conjunct_split")
    # Rule 7 (ticket 340, q0832): re-score the items with any "Unit N:"
    # label stripped; the stripped score wins only when it beats the
    # un-stripped one (a wrong item never earns credit through the prefix).
    gt_s = [strip_item_prefix(x) for x in gt_l]
    pd_s = [strip_item_prefix(x) for x in pd_l]
    if gt_s != gt_l or pd_s != pd_l:
        score2, rules2 = _list_branch(official, base, gt_s, pd_s)
        if score2 > score:
            if split and score2 > base:
                rules2.append("conjunct_split")
            return score2, rules2 + ["list_item_prefix_strip"]
    return score, score_rules


def score_clean_row(
    qid: str,
    gold: Any,
    pred: Any,
    answer_format: str,
    *,
    overrides: Mapping[str, Mapping[str, Any]] | None = None,
    official: Any | None = None,
) -> dict[str, Any]:
    """One scored row under the clean metric. Returns:

    - ``score_clean``: float, or None for excluded/disputed rows (they
      contribute 0.0 to the clean numerator, counted separately);
    - ``score_clean_strict``: float - the normalization rules only (no gold
      overrides; the review's "strict scorer/extractor fixes" number);
    - ``clean_bucket``: 'clean' | 'override' | 'excluded' | 'disputed';
    - ``clean_rules``: the rule names that applied.

    ``strict`` always uses the ORIGINAL gold and format; ``clean`` uses the
    override's corrected gold/format when the action is ``corrected_gold``."""
    official = official or load_official()
    overrides = overrides or {}
    ov = overrides.get(qid)
    bucket = "clean"
    gold_use, fmt_use = gold, answer_format
    if ov is not None:
        action = str(ov.get("action") or "")
        if action == "corrected_gold":
            bucket = "override"
            if "gold" in ov:
                gold_use = ov["gold"]
            if ov.get("answer_format"):
                fmt_use = str(ov["answer_format"])
        elif action in ("exclude", "disputed"):
            bucket = "excluded" if action == "exclude" else "disputed"
    strict, strict_rules = clean_score(official, gold, pred, str(answer_format or "Str"))
    if bucket in ("excluded", "disputed"):
        return {
            "score_clean": None,
            "score_clean_strict": strict,
            "clean_bucket": bucket,
            "clean_rules": strict_rules + [f"override:{bucket}"],
        }
    score, rules = clean_score(official, gold_use, pred, str(fmt_use or "Str"))
    if bucket == "override":
        rules = rules + ["override:corrected_gold"]
    return {
        "score_clean": score,
        "score_clean_strict": strict,
        "clean_bucket": bucket,
        "clean_rules": rules,
    }


# --- gold overrides (eval/mmlongdoc/gold_overrides.json, versioned) -------------
def load_gold_overrides(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load and validate the versioned override file: every override must carry
    a ``reason`` and a ``source`` (the audit trail for each upstream gold
    error) and a known action."""
    p = Path(path) if path else DEFAULT_OVERRIDES
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "version" not in data:
        raise ValueError(f"{p}: missing 'version'")
    overrides = data.get("overrides") or {}
    if not isinstance(overrides, dict):
        raise ValueError(f"{p}: 'overrides' must be an object keyed by qid")
    for qid, ov in overrides.items():
        if not isinstance(ov, dict):
            raise ValueError(f"{p}: {qid} is not an object")
        if not str(ov.get("reason") or "").strip():
            raise ValueError(f"{p}: {qid} has no reason")
        if not str(ov.get("source") or "").strip():
            raise ValueError(f"{p}: {qid} has no source")
        action = str(ov.get("action") or "")
        if action not in OVERRIDE_ACTIONS:
            raise ValueError(f"{p}: {qid} has unknown action {action!r}")
        if action == "corrected_gold" and "gold" not in ov:
            raise ValueError(f"{p}: {qid} corrected_gold has no corrected 'gold'")
    return overrides


# --- unanswerable strata ---------------------------------------------------------
def is_refusal_text(value: Any) -> bool:
    return str(value or "").strip() == NOT_ANSWERABLE


def _refusal_stratum(row: Mapping[str, Any]) -> str:
    """Ticket 321 item 3: the refusal signals (status "none", an accepted row
    whose extraction is "Not answerable", an explicit ``refused`` flag) split
    by whether the lane actually ran: ``calls > 0`` -> ``clean_refusal``
    (refused after reading - the gold document has chunks by construction
    here: the zero-chunk docs were taken by ``zero_chunk_pdf`` first);
    ``calls == 0`` -> ``produced_nothing`` (the lane produced nothing: a
    broken/empty pipeline must not earn the 1.0 refusal credit - the old
    ``clean_refusal`` did not separate this, so a dead lane scored 100% on
    unanswerables). Rows that predate the ``calls`` field (legacy runs) stay
    in ``clean_refusal``: every legacy lane made at least one model call per
    question, so absence of the field is not evidence the lane did not run."""
    calls = row.get("calls")
    if calls is None:
        return "clean_refusal"
    try:
        ran = int(calls) > 0
    except (TypeError, ValueError):
        ran = False
    return "clean_refusal" if ran else "produced_nothing"


def unanswerable_stratum(row: Mapping[str, Any], zero_chunk_docs: set[str]) -> str:
    """The unanswerable stratum of one row (first match wins; see the module
    docstring for the definitions and the precedence). ``zero_chunk_docs`` is
    the set of gold documents with no text chunks in the corpus DB. The
    refusal strata need the run row's ``calls`` (the lane's model-call count;
    absent on legacy runs - see ``_refusal_stratum``)."""
    doc = str(row.get("doc_id") or "")
    if doc and doc in zero_chunk_docs:
        return "zero_chunk_pdf"
    status = str(row.get("status") or "")
    spoken = row.get("spoken")
    extracted = row.get("extracted")
    if row.get("refused") is True or status == "none":
        return _refusal_stratum(row)
    if status == "accepted" and is_refusal_text(extracted):
        return _refusal_stratum(row)
    if status in ("error", "timeout") or spoken is None:
        return "timeout_or_error"
    return "answered"


def unanswerable_strata(
    rows: Sequence[Mapping[str, Any]], zero_chunk_docs: set[str]
) -> dict[str, dict[str, Any]]:
    """Counts + official acc per stratum over the given (unanswerable) rows."""
    out: dict[str, dict[str, Any]] = {}
    for name in UNANS_STRATA:
        rs = [r for r in rows if unanswerable_stratum(r, zero_chunk_docs) == name]
        acc = round(sum(float(r.get("score") or 0.0) for r in rs) / len(rs), 4) if rs else None
        out[name] = {"n": len(rs), "acc": acc, "ids": [str(r.get("id")) for r in rs]}
    return out


# --- clean aggregates -------------------------------------------------------------
def clean_value(row: Mapping[str, Any]) -> float:
    """The row's clean score; excluded/disputed rows (None) count 0.0 in the
    numerator and stay in the denominator (the review's methodology keeps the
    same denominator as the official headline)."""
    v = row.get("score_clean")
    return 0.0 if v is None else float(v)


def _flipped(rows: Sequence[Mapping[str, Any]], key: str) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        v = r.get(key)
        if v is not None and float(v) > float(r.get("score") or 0.0):
            out.append(
                {
                    "id": str(r.get("id")),
                    "official": float(r.get("score") or 0.0),
                    key: float(v),
                    "delta": round(float(v) - float(r.get("score") or 0.0), 4),
                    "rules": r.get("clean_rules") or [],
                }
            )
    return sorted(out, key=lambda x: (-x["delta"], x["id"]))


def aggregate_score_clean(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The clean shadow aggregates over the bench's scored rows (which carry
    ``score_clean`` / ``score_clean_strict`` / ``clean_bucket`` per row and
    the official ``score``). The denominators are the official ones:
    in-scope answerable rows (text/table/layout, vision excluded) and the
    in-scope unanswerable rows. ``rows`` must already carry the clean fields
    (see ``score_clean_row``); the unanswerable strata are computed by the
    caller (they need the corpus DB) and passed in via ``unanswerable_strata``
    when present on the rows list - not required here."""
    headline = [r for r in rows if not r.get("out_of_scope_vision") and not r.get("unanswerable")]
    unans = [r for r in rows if not r.get("out_of_scope_vision") and r.get("unanswerable")]

    def acc(rs: list[Mapping[str, Any]], key: str | None) -> float | None:
        if not rs:
            return None
        vals = [r.get(key) if key else r.get("score") for r in rs]
        if key:
            vals = [0.0 if v is None else float(v) for v in vals]
        return round(sum(float(v or 0.0) for v in vals) / len(rs), 4)

    return {
        "n_in_scope_answerable": len(headline),
        "n_in_scope_unanswerable": len(unans),
        "strict": {
            "headline_acc": acc(headline, "score_clean_strict"),
            "unans_acc": acc(unans, "score_clean_strict"),
            "flipped": _flipped(headline + unans, "score_clean_strict"),
            "note": (
                "normalization rules only (no gold overrides): the review's "
                "'strict scorer/extractor fixes' number; same denominator as the "
                "official headline"
            ),
        },
        "with_gold_fixes": {
            "headline_acc": acc(headline, "score_clean"),
            "unans_acc": acc(unans, "score_clean"),
            "flipped": _flipped(headline + unans, "score_clean"),
            "excluded": sorted(
                str(r.get("id")) for r in rows if r.get("clean_bucket") == "excluded"
            ),
            "disputed": sorted(
                str(r.get("id")) for r in rows if r.get("clean_bucket") == "disputed"
            ),
            "overridden": sorted(
                str(r.get("id")) for r in rows if r.get("clean_bucket") == "override"
            ),
            "note": (
                "normalization + the versioned gold overrides "
                "(eval/mmlongdoc/gold_overrides.json); excluded/disputed rows "
                "contribute 0.0 and are counted separately, never credited "
                "against the corrupted/disputed gold"
            ),
        },
    }


# --- WAR / Utility / SpokenPrecision (ticket 281, L1B: the co-primary gate) ------
#
# In a voice assistant "the documents don't cover that" is recoverable (the web
# fallback runs, the user can clarify); a confidently spoken wrong number silently
# corrupts the user's decision. WAR measures the unrecoverable kind of error, and
# Utility prices it at 1.5x a miss (Layers-F section 4.1):
#
#     Utility_clean = AnsAcc_clean - 1.5 * WAR_clean      (percentage points)
#
# with the co-primary gates WAR_clean <= 12% and unans_answered <= 1/20.
def _answered(row: Mapping[str, Any]) -> bool:
    """The row's lane actually spoke an answer (an accepted row with a spoken line)."""
    return str(row.get("status") or "") == "accepted" and bool(row.get("spoken"))


def _clean_wrong(row: Mapping[str, Any]) -> bool:
    """The row was answered and is WRONG under the clean score (score_clean 0.0).
    Excluded/disputed rows (score_clean None) are not counted: their gold is
    corrupted or disputed, so the answer cannot be called wrong (the review's
    24/97 WAR_clean excludes both the disputed and the eval-bug rows)."""
    v = row.get("score_clean")
    return v is not None and float(v) == 0.0


def war_and_utility(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """WAR_official / WAR_clean / SpokenPrecision / Utility_clean over the bench's
    scored rows (which carry ``score``, ``score_clean``, ``status`` and
    ``spoken``; see ``score_rows``/``score_clean_row``).

    WAR: the wrong spoken answers (official: score 0; clean: score_clean 0)
    over ALL in-scope rows - answerable AND unanswerable, the convention of
    the review's reference numbers (dev-gemini-low-full109: WAR_official
    28/97 = 28.9%, WAR_clean 24/97 = 24.7%, where 97 is the in-scope set incl.
    the 24 unanswerable rows). Refusals are recoverable, so they lower WAR;
    an ANSWERED unanswerable row is a wrong spoken answer (the unans strata
    report it separately, the gate unans_answered <= 1/20). SpokenPrecision:
    the share of spoken in-scope answers that are fully correct (official
    score 1). Utility_clean: AnsAcc_clean - 1.5*WAR_clean in percentage points
    (43.5 - 1.5*24.7 = +6.4 on dev-gemini-low-full109)."""
    in_scope = [r for r in rows if not r.get("out_of_scope_vision")]
    answerable = [r for r in in_scope if not r.get("unanswerable")]
    n = len(answerable)
    answered = [r for r in in_scope if _answered(r)]
    wrong_official = [r for r in answered if float(r.get("score") or 0.0) == 0.0]
    wrong_clean = [r for r in answered if _clean_wrong(r)]
    correct_spoken = [r for r in answered if float(r.get("score") or 0.0) == 1.0]
    ans_acc_clean = round(sum(clean_value(r) for r in answerable) / n, 4) if n else None
    war_official = round(len(wrong_official) / len(in_scope), 4) if in_scope else None
    war_clean = round(len(wrong_clean) / len(in_scope), 4) if in_scope else None
    utility_clean = (
        round(100.0 * (ans_acc_clean - 1.5 * war_clean), 2)
        if ans_acc_clean is not None and war_clean is not None
        else None
    )
    spoken_precision = round(len(correct_spoken) / len(answered), 4) if answered else None
    return {
        "n_in_scope": len(in_scope),
        "n_in_scope_answerable": n,
        "n_answered": len(answered),
        "n_wrong_official": len(wrong_official),
        "n_wrong_clean": len(wrong_clean),
        "WAR_official": war_official,
        "WAR_clean": war_clean,
        "SpokenPrecision": spoken_precision,
        "AnsAcc_clean": ans_acc_clean,
        "Utility_clean": utility_clean,
        "wrong_ids_official": sorted(str(r.get("id")) for r in wrong_official),
        "wrong_ids_clean": sorted(str(r.get("id")) for r in wrong_clean),
        "note": (
            "WAR over the in-scope rows (denominator: all in-scope, answerable "
            "and unanswerable, incl. answered-unanswerable as wrong; refusals "
            "are recoverable and lower WAR); Utility_clean = "
            "AnsAcc_clean - 1.5*WAR_clean in percentage points (co-primary gate: "
            "WAR_clean <= 0.12)"
        ),
    }


def text_extractable_clean(
    rows: Sequence[Mapping[str, Any]], zero_chunk_docs: set[str]
) -> dict[str, Any]:
    """The ``text_extractable_clean`` slice (Layers-F section 2.2): the in-scope
    ANSWERABLE rows whose evidence is text the corpus can actually load - the
    out-of-scope vision rows and the rows whose gold document is corrupted
    (no text chunks in the corpus DB) are excluded. The official headline stays
    untouched; this slice is reported beside it so refusal improvements are not
    masked as accuracy drops. ``rows`` must carry the official ``score`` and the
    clean ``score_clean`` fields."""
    rs = [
        r
        for r in rows
        if not r.get("out_of_scope_vision")
        and not r.get("unanswerable")
        and str(r.get("doc_id") or "") not in zero_chunk_docs
    ]
    n = len(rs)
    official = round(sum(float(r.get("score") or 0.0) for r in rs) / n, 4) if n else None
    clean = round(sum(clean_value(r) for r in rs) / n, 4) if n else None
    return {
        "n": n,
        "acc_official": official,
        "acc_clean": clean,
        "zero_chunk_docs": sorted(zero_chunk_docs),
        "note": (
            "in-scope answerable rows without vision or zero-chunk (corrupted) gold "
            "documents; reported beside the official headline, never replacing it"
        ),
    }
