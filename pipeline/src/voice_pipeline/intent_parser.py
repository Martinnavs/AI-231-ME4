"""The rules-only intent parser in front of the document lane (ticket 368).

One cheap, deterministic parse of a spoken question into a routing decision:

    {
      "kind": single_fact | multi_file | computed | comparison | multi_hop
              | aggregate | doc_plus_web | chitchat,
      "entities": [...],    # the named things / facts the question asks about
      "needs_calc": bool,   # the answer needs arithmetic over extracted numbers
      "needs_web": bool,    # the compound-split cue fired (doc+web split, 331)
      "reasons": [...],     # which rules fired (for the measurement report)
    }

Rules only (owner, 2026-12-03): no model call, no network, no latency - a
deterministic cascade over the question text. It reuses the existing detectors
instead of re-implementing them:

* the arm-A segment split and its closed cue list (``doc_reader.multifile_segments``,
  ``doc_reader.multifile_cue``, ``doc_reader._SEGMENT_CONNECTORS_RE``),
* the closed comparison-cue list (``doc_reader.comparison_cue``, ticket 367 stage 2),
* the reader's calc cue (``doc_reader.calc_cue``),
* the compound split's detection (``compound.compound_cue``, ticket 331).

The multi-file path (ticket 349 arm A) runs ONLY when the parser routes the
question there - :func:`use_multifile`: kind in {multi_file, comparison,
multi_hop}, or a ``computed`` question with two or more entities
("computed-with-two-entities" - two facts to combine). Everything else - in
particular everything the parser calls ``single_fact``, ``aggregate`` or
``chitchat`` - takes exactly the flag-off single-pass path, so for those
questions DOC_MULTIFILE on == off (the context build AND the reader prompt are
gated by the same decision; pinned by a test with a fake model that records the
context).

Why the rules require a two-thing STRUCTURE, not just a cue (the ticket 380
failure mode): arm A fired the multi-file path when the question EITHER split
into two or more comma/connector segments OR carried one of the closed cues. So
"In the paper on multi-user voice agent benchmarks, what ... did X get?" (a
comma before the single question word split into two "segments") and "GDP per
person" (a per-capita cue on ONE fact) both took the multi-file path with a
different top file, and two baseline-right golden rows flipped right->abstain
(gld-041, gld-083). A cue alone no longer routes: a cue must be paired with the
structure it describes (two named things joined, an anaphoric hop, a two-fact
calculation). The arm-A cue lists are still read (``multifile_cue`` lands in
``reasons`` when present) so the report can show exactly what over-fired before.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

#: The eight routing kinds (ticket 368, row 24 of the 2026-12-03 ticket queue).
KINDS: tuple[str, ...] = (
    "single_fact",
    "multi_file",
    "computed",
    "comparison",
    "multi_hop",
    "aggregate",
    "doc_plus_web",
    "chitchat",
)

#: The kinds that take the multi-file path (arm A context + reader mode).
#: ``computed`` joins them only with two or more entities (a two-fact
#: calculation); a single-fact calculation (per-capita rates, one series'
#: average, a one-document date difference) stays on the single-pass path,
#: which carries the same safe-calc guards (ticket 281 / 367).
MULTIFILE_KINDS: frozenset[str] = frozenset({"multi_file", "comparison", "multi_hop"})

#: A question word (followup rows join turns with newlines; \b handles it).
_WH_RE = re.compile(r"\b(?:what|who|whom|whose|where|when|which|how)\b", re.IGNORECASE)
#: A content word (3+ letters/digits) - the arm-A segment rule's notion of "names a thing".
_CONTENT_RE = re.compile(r"[a-z0-9]{3,}", re.IGNORECASE)

#: Sentence-start / filler capitals a token is NOT a proper noun for.
_SENTENCE_START_STOPS: frozenset[str] = frozenset(
    {
        "The",
        "A",
        "An",
        "In",
        "On",
        "At",
        "By",
        "For",
        "From",
        "With",
        "After",
        "Before",
        "During",
        "Over",
        "Under",
        "Around",
        "About",
        "Since",
        "When",
        "Where",
        "Which",
        "Who",
        "Whose",
        "Whom",
        "What",
        "How",
        "Why",
        "Was",
        "Were",
        "Is",
        "Are",
        "Did",
        "Does",
        "Do",
        "Had",
        "Has",
        "Have",
        "I",
        "We",
        "You",
        "He",
        "She",
        "They",
        "It",
        "That",
        "This",
        "These",
        "Those",
        "So",
        "And",
        "Or",
        "But",
        "If",
        "Then",
        "There",
        "Here",
        "Um",
        "Uh",
        "Okay",
        "Ok",
        "Hi",
        "Hello",
        "Yes",
        "No",
        "Thanks",
        "Thank",
        "Please",
        "Just",
        "Really",
        "Basically",
        "Quick",
    }
)

#: A run of 2+ consecutive capitalized tokens ("Merrill Elam", "Where Do I Begin").
_PROPER_RUN_RE = re.compile(r"\b[A-Z][A-Za-z0-9'-]*(?:[ \t]+[A-Z][A-Za-z0-9'-]*)+")
#: A capitalized token directly joined to a number ("Gemini 3.8", "Wretch 32").
_PROPER_NUM_RE = re.compile(r"\b[A-Z][A-Za-z0-9'-]*[ \t]+\d[\d.,]*\b")
#: A definite/possessive noun phrase of 2+ content words ("the old travel policy",
#: "its total GDP"). The ticket 380 rows' fragments ("the inspector", "the
#: committee") are ONE word after the determiner and do not match.
_DET_NP_RE = re.compile(
    r"\b(?:the|a|an|its|their|her|his|my|your|that|this|these|those)\s+[\w'-]+(?:\s+[\w'-]+)+",
    re.IGNORECASE,
)
#: The compare-as-verb cue ("compared with/to", "comparison") - arm A's list
#: matches the bare word "compare", which hits the proper noun "Compare the
#: Market" (gld-042); the verb forms require the preposition, so a fine named
#: after Compare the Market stays single-file.
_COMPARE_VERB_RE = re.compile(r"\bcompared\s+(?:with|to)\b|\bcomparison\b", re.IGNORECASE)
#: "using its total GDP and its population" / "Use the share of users and the
#: population" - the user names the two facts to combine.
_USING_FACTS_RE = re.compile(
    r"\b(?:using|use)\s+(?P<x>[^.?!]{2,60}?)\s+and\s+(?P<y>[^.?!]{2,60}?)(?=[,.?!]|$)",
    re.IGNORECASE,
)
#: An explicit calendar date in the question ("2 May 2025", "May 2, 2025", ISO).
_EXPLICIT_DATE_RE = re.compile(
    r"\b\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September"
    r"|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+\d{4}\b"
    r"|\b(?:January|February|March|April|May|June|July|August|September|October"
    r"|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+\d{1,2},?\s+\d{4}\b"
    r"|\b\d{4}-\d{1,2}-\d{1,2}\b",
    re.IGNORECASE,
)
#: A how-many temporal unit ("how many days/years/months") - a date difference.
_TEMPORAL_UNIT_RE = re.compile(r"\bhow many (?:days?|years?|months?)\b", re.IGNORECASE)
#: A temporal difference ("how many years before/after/between/apart ...").
_TEMPORAL_DIFF_RE = re.compile(
    r"\bhow many (?:years?|days?|months?)\s+(?:before|after|between|apart|passed|ago)\b",
    re.IGNORECASE,
)
#: "before that / after it" - the referenced fact is stated inline in the
#: question itself (a doc+web row: the doc fact is given, the other side is
#: public), not a fact to look up in a second file.
_INLINE_FACT_REF_RE = re.compile(r"\b(?:before|after)\s+(?:that|it)\b", re.IGNORECASE)
#: The anaphoric hop: a later clause points back at a thing an earlier clause
#: introduced ("that country's population", "that same city", "her country's
#: mortality", "that school", "whose men's ice hockey team", "a certain
#: country ... that country").
_ANAPHOR_RE = re.compile(
    r"\b(?:that|this|her|his|their|its|same)\s+"
    r"(?:country|city|state|province|town|region|school|university|college|team"
    r"|label|building|house|firm|company|organization|agency|project|actor|event"
    r"|paper|station|depot|museum|annex|suite|place|record)\b"
    r"|\bthat\s+same\s+(?:country|city|state|province|town|school|university|college"
    r"|team|label|building|house|firm|company|project|actor|paper|station|place)\b"
    r"|\bwhose\b"
    r"|\bin\s+a\s+certain\s+(?:country|city|state|province|town|region)\b",
    re.IGNORECASE,
)
#: A location context a later clause then queries ("is in an Indian state; what
#: was India's total population?").
_LOCATION_CONTEXT_RE = re.compile(
    r"\bis\s+in\s+(?:a|an|the)\s+[\w-]+\s+(?:state|country|province|region|city)\b",
    re.IGNORECASE,
)
#: A "X, Y and Z" list of short items ("alpha, beta and gamma teams").
_LIST_RE = re.compile(r"\b([A-Za-z][\w'-]*),\s*([A-Za-z][\w'-]*)\s+and\s+([A-Za-z][\w'-]*)\b")
#: Aggregate superlatives (one file, many rows: "highest", "grew the most").
_SUPERLATIVE_RE = re.compile(
    r"\b(?:highest|lowest|biggest|smallest|longest|shortest|greatest|fastest|slowest"
    r"|most|least)\b",
    re.IGNORECASE,
)
#: Average/total words (a mean over a set, not a two-fact calculation).
_AGG_MEAN_RE = re.compile(r"\b(?:average|mean|overall|total|sum|combined)\b", re.IGNORECASE)
#: A range over the set ("across the countries", "over 2012 to 2022", "all the
#: stations"). "total GDP" (a quantity name, no range) does not match.
_AGG_RANGE_RE = re.compile(
    r"\b(?:across|over|through|all|of all|the logged|between)\b", re.IGNORECASE
)
#: A freshness / public-current cue (kind labelling only: a single-wh question
#: without one and without a second wh-clause is a plain document lookup, not
#: doc+web - the compound cue list is deliberately fail-open for the SPLIT,
#: which is a different decision than the kind label).
_FRESH_RE = re.compile(
    r"\b(?:this week|this month|this year|today|now|currently|recent(?:ly)?|latest"
    r"|as of|since when|up to date)\b",
    re.IGNORECASE,
)
_CLAUSE_BREAK_RE = re.compile(r"[.?!;:]")
# A 4-digit year stated in the question (inline fact, not a file lookup).
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")

# --- count and two-entity comparative cues (ticket 403; DOC_INTENT_COUNTS) ---
_FLAG_ON = frozenset({"1", "true", "on", "yes"})
_COMP_WORDS = (
    r"more|less|fewer|most|least|larger|smaller|bigger|greater|cheaper"
    r"|higher|lower|older|younger|earlier|later|longer|shorter|faster|slower"
    r"|better|worse"
)
_COMP_WORD_RE = re.compile(rf"\b(?:{_COMP_WORDS})\b", re.IGNORECASE)
_PREP_WHICH_RE = re.compile(
    r"\b(?:in|on|at|by|for|from|to|of|during|under)\s+which\b", re.IGNORECASE
)
_WHICH_NOUN_VERB_RE = re.compile(
    r"\bwhich\s+(?!of\b)[\w'-]+(?:\s+[\w'-]+){0,3}\s+"
    r"(?:has|have|had|holds?|carries|carry|carried|is|are|was|were|offers?|shows?"
    r"|gets?|got|pays?|paid|earns?|spends?|spent|costs?|ships?|sells?|sold|uses?"
    r"|contains?|maintains?|runs?|keeps?|generates?|requires?)\b",
    re.IGNORECASE,
)
_NUMERIC_THAN_RE = re.compile(
    r"\bthan\s+(?:about\s+|around\s+|roughly\s+|over\s+|at\s+least\s+)?[$€£¥]?\d",
    re.IGNORECASE,
)
_IS_THAN_COMP_RE = re.compile(
    rf"(?:^|[.?!;:,]\s*)(?:is|are|was|were|does|do|did|has|have)\s+.+?"
    rf"\b(?:{_COMP_WORDS})\b.+?\bthan\b\s+"
    r"(?!(?:about|around|roughly|over|at\s+least)?\s*[$€£¥]?\d)\S+",
    re.IGNORECASE,
)
_OR_PAIR_RE = re.compile(
    r"\b([A-Za-z0-9][\w'-]*(?:\s+[A-Za-z0-9][\w'-]*){0,3})\s+or\s+"
    r"([A-Za-z0-9][\w'-]*(?:\s+[A-Za-z0-9][\w'-]*){0,3})",
    re.IGNORECASE,
)
_OR_NON_ENTITY_RHS: frozenset[str] = frozenset(
    {
        "not",
        "so",
        "more",
        "less",
        "fewer",
        "most",
        "least",
        "higher",
        "lower",
        "larger",
        "smaller",
        "bigger",
        "greater",
        "cheaper",
        "older",
        "younger",
        "longer",
        "shorter",
        "earlier",
        "later",
        "faster",
        "slower",
        "better",
        "worse",
        "highest",
        "lowest",
        "largest",
        "smallest",
        "cheapest",
    }
)
_HOW_MUCH_TOTAL_RE = re.compile(r"\bhow\s+(?:much|many)\b.+\bin\s+total\b", re.IGNORECASE)
_HOW_OFTEN_RE = re.compile(r"\bhow\s+often\b", re.IGNORECASE)
_TOTAL_COUNT_OF_RE = re.compile(r"\b(?:total\s+number|count)\s+of\b", re.IGNORECASE)
_NUMBER_OF_RE = re.compile(r"\bnumber\s+of\b", re.IGNORECASE)
_ID_NUMBER_PREFIX_RE = re.compile(
    r"\b(?:phone|telephone|fax|serial|model|part|item|order|invoice|ticket|account"
    r"|tracking|reference|room|badge|lot|batch|case|file|page|line|row|id|pin|zip"
    r"|postal|code|tax|vat|policy|contract|permit|license|chassis|vin|ssn|isbn|sku)"
    r"\s+number\s+of\b",
    re.IGNORECASE,
)
_HOW_MANY_RE = re.compile(r"\bhow\s+many\b", re.IGNORECASE)
_HM_OF_PREFIX_RE = re.compile(r"^of\s+(?:(?:the|these|those|our|your|their)\s+)?", re.IGNORECASE)
_HM_BOUNDARY_RE = re.compile(
    r"\b(?:is|are|was|were|do|does|did|have|has|had|can|could|will|would|shall|should"
    r"|may|might|must|in|on|at|from|to|for|with|by|per|than|that|which|who|whom|whose"
    r"|where|when)\b",
    re.IGNORECASE,
)
_DIVERSITY_CUE_RE = re.compile(
    r"\b(?:different|distinct|unique|separate|types\s+of|kinds\s+of|varieties\s+of"
    r"|categories\s+of)\b",
    re.IGNORECASE,
)
_SINGLE_ATTR_VERB_RE = re.compile(
    r"\b(?:does|did)\s+(?:the|a|an|this|that|each|one)\s+[\w'-]+(?:\s+[\w'-]+){0,2}\s+"
    r"(?:have|contain|take|cost|weigh|include|feature|measure|last)\b",
    re.IGNORECASE,
)
_ROW_ID_RE = re.compile(
    r"(?i:\b(?:this|that)\s+(?:item|product|part|sku|row|entry|record|order|ticket"
    r"|invoice|unit|model|device|machine|turbine|pump|cabin|room|suite|van|truck"
    r"|manual|form|bar|bottle|box|package|shipment)\b)"
    r"|(?i:\b(?:item|sku|part|unit|model|room|turbine|pump|order|ticket|invoice)\s+)"
    r"(?:#?\d+|[A-Z]\b|[A-Za-z0-9-]*\d[A-Za-z0-9-]*\b)"
    r"|#\d+\b"
    r"|\b[A-Z]{2,}-\d+\b"
)
_UNIT_NOUNS: frozenset[str] = frozenset(
    {
        "second",
        "seconds",
        "minute",
        "minutes",
        "hour",
        "hours",
        "day",
        "days",
        "week",
        "weeks",
        "month",
        "months",
        "year",
        "years",
        "decade",
        "decades",
        "century",
        "centuries",
        "gram",
        "grams",
        "kilogram",
        "kilograms",
        "kg",
        "milligram",
        "milligrams",
        "ounce",
        "ounces",
        "pound",
        "pounds",
        "ton",
        "tons",
        "tonne",
        "tonnes",
        "milliliter",
        "milliliters",
        "liter",
        "liters",
        "gallon",
        "gallons",
        "quart",
        "quarts",
        "pint",
        "pints",
        "cup",
        "cups",
        "millimeter",
        "millimeters",
        "centimeter",
        "centimeters",
        "meter",
        "meters",
        "kilometer",
        "kilometers",
        "km",
        "inch",
        "inches",
        "foot",
        "feet",
        "yard",
        "yards",
        "mile",
        "miles",
        "acre",
        "acres",
        "hectare",
        "hectares",
        "dollar",
        "dollars",
        "cent",
        "cents",
        "euro",
        "euros",
        "peso",
        "pesos",
        "calorie",
        "calories",
        "watt",
        "watts",
        "kilowatt",
        "kilowatts",
        "megawatt",
        "megawatts",
        "volt",
        "volts",
        "amp",
        "amps",
        "degree",
        "degrees",
        "percent",
        "percentage",
        "point",
        "points",
        "page",
        "pages",
        "word",
        "words",
        "character",
        "characters",
        "byte",
        "bytes",
        "kilobyte",
        "kilobytes",
        "megabyte",
        "megabytes",
        "gigabyte",
        "gigabytes",
        "terabyte",
        "terabytes",
        "time",
        "times",
    }
)
_IRREG_PLURALS: frozenset[str] = frozenset(
    {
        "people",
        "children",
        "men",
        "women",
        "staff",
        "personnel",
        "faculty",
        "sheep",
        "fish",
        "deer",
        "aircraft",
        "species",
        "series",
    }
)
_SINGULAR_S_WORDS: frozenset[str] = frozenset(
    {"this", "his", "its", "has", "was", "does", "yes", "less", "plus", "thus"}
)


def doc_intent_counts_enabled() -> bool:
    """Count/comparison intent routing flag (ticket 403): env ``DOC_INTENT_COUNTS``,
    default OFF. Flag off keeps parser behaviour byte-identical."""
    return os.environ.get("DOC_INTENT_COUNTS", "").strip().lower() in _FLAG_ON


def doc_intent_compare_enabled() -> bool:
    """Two-entity comparative routing flag: env ``DOC_INTENT_COMPARE``, default OFF. The
    comparative half of ``DOC_INTENT_COUNTS`` on its own (the count half forced the loop and
    measured worse: Qwen sealed 9/21 vs 14/21), so a comparison ("which store has more ...",
    "is X cheaper at A or B") reaches the multi-file loop without forcing every count."""
    return os.environ.get("DOC_INTENT_COMPARE", "").strip().lower() in _FLAG_ON


def doc_docweb_enabled() -> bool:
    """Wider ``needs_web`` detection flag (ticket 412): env ``DOC_DOCWEB``,
    default OFF. Flag off keeps parser behaviour byte-identical."""
    return os.environ.get("DOC_DOCWEB", "").strip().lower() in _FLAG_ON


_DOCWEB_TERM_RE = re.compile(
    r"\b(?:current|currently|latest|today(?:'s)?|this\s+year|as\s+of\s+now"
    r"|retail\s+prices?|srp|benchmarks?|industry)\b",
    re.IGNORECASE,
)
_DOCWEB_MARKET_RE = re.compile(r"(?:^Market\b|\bmarket\b)")
_DOCWEB_ANALOG_RE = re.compile(
    r"\b(?:analog(?:ous|ue)?|equivalent)(?:\s+[\w'-]+){0,2}\s+(?:at|in|from)\b"
    r"|\b(?:analog(?:ous|ue)?|equivalent|comparable)\s+(?:to|of|with)\b"
    r"|\b(?:at|in|from|with|by)\s+(?:other|another|external|outside)\s+"
    r"(?:universit(?:y|ies)|schools?|colleges?|institutions?|compan(?:y|ies)"
    r"|organizations?|firms?|businesses|vendors?|providers?|competitors?"
    r"|hospitals?|agencies)\b",
    re.IGNORECASE,
)
_DOCWEB_COMPARE_RE = re.compile(
    r"\b(?:compa(?:re|red|ring|rison)|versus|vs\.?|than)\b",
    re.IGNORECASE,
)
_DOCWEB_EXT_CONCEPT_RE = re.compile(
    r"\b(?:external|outside|competitors?|rivals?|peers?|public|published"
    r"|national|global|international|federal|government|official|recommended"
    r"|standards?|norms?|guidelines?"
    r"|(?:national|global|industry|market|sector|published|regional|peer)\s+averages?)\b",
    re.IGNORECASE,
)
_DOCWEB_LOCAL_REF_RE = re.compile(
    r"\b(?:our|my|us|we|(?:the\s+|this\s+(?:[A-Za-z0-9&-]+\s+){0,5})(?:file|files|doc|docs|document|documents|report"
    r"|reports|sheet|sheets|table|tables|catalog|policy|curriculum|record"
    r"|records|log|logs|budget|inventory|plan|program|schedule))\b",
    re.IGNORECASE,
)
_DOCWEB_RHS_SEP_RE = re.compile(
    r"\b(?:compared\s+(?:with|to|against)|compare\b[^.?!]*?\b(?:with|to|against)"
    r"|versus|vs\.?|than)\s+(?P<rhs>.+)",
    re.IGNORECASE,
)
_DOCWEB_LEAD_COMPARE_RE = re.compile(
    r"^\s*compare\s+(?P<lhs>.+?)\s+(?:with|to|against)\s+(?P<rhs>.+)$", re.IGNORECASE | re.DOTALL
)
_DOCWEB_SELF_SIDE_RE = re.compile(r"^(?:our|my|the\s+same)\b", re.IGNORECASE)


def _has_external_named_entity(side: str, file_stems: set[str], *, skip_start: bool) -> bool:
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9'-]*\b", side):
        tok = m.group(0)
        if skip_start and m.start() == 0 and not tok.isupper():
            continue
        if tok in _SENTENCE_START_STOPS or tok.lower() in file_stems:
            continue
        return True
    return False


def _compare_against_external(question: str, file_names: Sequence[str] = ()) -> bool:
    """True when a comparative targets an external norm, standard, or named entity."""
    if _DOCWEB_COMPARE_RE.search(question) is None:
        return False
    if _DOCWEB_EXT_CONCEPT_RE.search(question) is not None:
        return True
    m = _DOCWEB_RHS_SEP_RE.search(question)
    if m is None:
        return False
    lhs = question[: m.start()].strip()
    rhs = m.group("rhs").strip()
    if not lhs:
        lead = _DOCWEB_LEAD_COMPARE_RE.search(question)
        if lead is not None:
            lhs, rhs = lead.group("lhs").strip(), lead.group("rhs").strip()
    file_stems = {
        piece.lower()
        for fn in file_names
        for piece in re.split(r"[/_.\-]", Path(str(fn)).stem)
        if len(piece) >= 3
    }
    if _DOCWEB_LOCAL_REF_RE.search(lhs) is not None and not _DOCWEB_SELF_SIDE_RE.match(rhs):
        return _has_external_named_entity(rhs, file_stems, skip_start=False)
    if _DOCWEB_LOCAL_REF_RE.search(rhs) is not None and not _DOCWEB_SELF_SIDE_RE.match(lhs):
        return _has_external_named_entity(lhs, file_stems, skip_start=True)
    return False


def _docweb_cue(question: str, file_names: Sequence[str] = ()) -> bool:
    """Broadened ``needs_web`` detection behind ``DOC_DOCWEB`` (ticket 412)."""
    q = str(question or "")
    if (
        _DOCWEB_TERM_RE.search(q) is not None
        or _DOCWEB_MARKET_RE.search(q) is not None
        or _DOCWEB_ANALOG_RE.search(q) is not None
    ):
        return True
    return _compare_against_external(q, file_names)


_EXPLICIT_FILE_SCOPE_RE = re.compile(
    r"\b(?:using|from|based on)\s+(?:the\s+)?(?:files?\s+on\s+hand|provided files?)\b"
    r"|\busing\s+what\s+we\s+have\s+on\s+file\b"
    r"|\baccording\s+to\s+(?:its|their|the|our|my)\s+[\w -]+\s+sheet\b"
    r"|\bwithin\s+(?:the\s+)?[\w -]+\s+sheet\b"
    r"|\b(?:in|on|within)\s+(?:the\s+)?[\w -]+\s+sheet\b",
    re.IGNORECASE,
)
_FIT_CUE_RE = re.compile(
    r"\b(?:fit|readiness|ready|prepared|qualif(?:y|ied)|eligible|aligned|thrive)\b", re.I
)
_PROGRAM_CODE_RE = re.compile(r"(?<![A-Za-z])([A-Z]{1,6})[\s_-]*(\d{2,4})(?!\d)")


def _explicit_local_scope(question: str) -> bool:
    """Recognize requests that explicitly constrain evidence to supplied files/sheets."""
    return _EXPLICIT_FILE_SCOPE_RE.search(question or "") is not None


def _external_program_fit(question: str, file_names: Sequence[str]) -> bool:
    """Detect fit/readiness asks joining a file-backed program to an outside program."""
    if _FIT_CUE_RE.search(question or "") is None:
        return False
    codes = [m.group(0) for m in _PROGRAM_CODE_RE.finditer(question or "")]

    def norm_code(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.casefold())

    local_codes = {
        norm_code(m.group(0)) for name in file_names for m in _PROGRAM_CODE_RE.finditer(name)
    }
    matched_local = [code for code in codes if norm_code(code) in local_codes]
    if matched_local:
        for match in _PROGRAM_CODE_RE.finditer(question or ""):
            if norm_code(match.group(0)) in local_codes:
                continue
            before = (question or "")[: match.start()]
            institution = re.search(
                r"\b(?:for|at|from|in)\s+([A-Z][A-Za-z&.-]*(?:\s+[A-Z][A-Za-z&.-]*){0,2})\s*$",
                before,
            )
            if (
                institution
                and institution.group(1).casefold() not in " ".join(file_names).casefold()
            ):
                return True

    # Some curricula are named by an initialism or title rather than a course
    # number. Require a clear file-backed title overlap and a separately named
    # external degree/program phrase plus institution.
    local_tokens = {
        t
        for name in file_names
        for t in re.findall(r"[a-z0-9]+", name.casefold())
        if len(t) > 2 and t not in {"curriculum", "program", "programs", "degree", "file", "pdf"}
    }
    question_tokens = {
        t for t in re.findall(r"[a-z0-9]+", (question or "").casefold()) if len(t) > 2
    }
    local_overlap = local_tokens & question_tokens
    q_upper = set(re.findall(r"\b[A-Z]{3,}\b", question or ""))
    local_acronyms: set[str] = set()
    for name in file_names:
        parts = re.split(r"[/_.\-\s]+", Path(name).stem)
        stop = next(
            (
                i
                for i, p in enumerate(parts)
                if p.casefold() in {"curriculum", "program", "course", "degree"}
            ),
            len(parts),
        )
        title_parts = parts[:stop]
        if len(title_parts) >= 2 and title_parts[0].isupper() and len(title_parts[0]) <= 3:
            local_acronyms.add(title_parts[0] + "".join(p[0].upper() for p in title_parts[1:] if p))
    local_named = len(local_overlap) >= 2 or bool(local_acronyms & q_upper)
    outside_program = re.search(
        r"\b(?P<institution>[A-Z][A-Za-z&.-]*(?:\s+[A-Z][A-Za-z&.-]*){0,3})['’]s\s+"
        r"(?:MEng|MSc|MBA|PhD|BSc|BS|BA|MS)\s+[A-Z][\w-]+\s+(?:program|degree|curriculum)\b",
        question or "",
    )
    return bool(
        local_named
        and outside_program is not None
        and outside_program.group("institution").casefold() not in " ".join(file_names).casefold()
    )


# --- spreadsheet aggregate routing (ticket 406; DOC_AGG_ROUTE) -----------------
#: env flag: deterministic routing of SPREADSHEET aggregates to the loop's
#: ``sql`` tool (default OFF; flag off keeps routing byte-identical).
DOC_AGG_ROUTE_ENV = "DOC_AGG_ROUTE"
#: The aggregate cues the router looks for (a cue alone never routes - the
#: router also requires a spreadsheet side table for the SELECTED file, which
#: doc_loop checks; see ``doc_loop.cascade``).
_SHEET_AGG_ROUTE_CUE_RE = re.compile(
    r"\b(?:how\s+many|count|number\s+of|sum|total|average|mean|avg"
    r"|per\s+[a-z0-9_-]+|top\s+\d+|most|least)\b",
    re.IGNORECASE,
)


def doc_agg_route_enabled() -> bool:
    """Spreadsheet aggregate routing flag (ticket 406): env ``DOC_AGG_ROUTE``,
    default OFF. Flag off keeps routing behaviour byte-identical."""
    return os.environ.get(DOC_AGG_ROUTE_ENV, "").strip().lower() in _FLAG_ON


def sheet_aggregate_cue(question: str) -> bool:
    """Deterministic aggregate cue for the spreadsheet router (ticket 406):
    ``how many`` / ``count`` / ``number of`` / ``sum`` / ``total`` /
    ``average`` / ``per <group>`` / ``most`` / ``top N``. Cue only - the
    routing decision (which also requires a spreadsheet side table for the
    selected file) lives in ``voice_pipeline.doc_loop.cascade``."""
    return _SHEET_AGG_ROUTE_CUE_RE.search(str(question or "")) is not None


def _is_plural_noun(word: str) -> bool:
    """True when ``word`` looks like a plural/set noun rather than singular."""
    w = word.lower()
    if w in _IRREG_PLURALS:
        return True
    if len(w) < 3 or w in _SINGULAR_S_WORDS:
        return False
    return w.endswith("s") and not w.endswith(("ss", "us", "is", "as", "os"))


def _has_or_comparative(question: str) -> bool:
    """True when ``question`` pairs two alternatives with ``or`` and a comparative."""
    if _COMP_WORD_RE.search(question) is None and _SUPERLATIVE_RE.search(question) is None:
        return False
    for m in _OR_PAIR_RE.finditer(question):
        lhs = m.group(1).strip()
        rhs = m.group(2).strip()
        if rhs.split()[0].lower() in _OR_NON_ENTITY_RHS:
            continue
        if re.fullmatch(r"[\d.,]+", lhs):
            continue
        if re.search(r"[A-Za-z]{2,}", lhs) and re.search(r"[A-Za-z]{2,}", rhs):
            return True
    return False


def _two_entity_comparative(question: str) -> bool:
    """Two-entity comparative cue (ticket 403): ``which <noun> has more|...``,
    ``is X more|less ... than Y``, or ``X or Y`` with a comparative."""
    if (
        _PREP_WHICH_RE.search(question) is None
        and _WHICH_NOUN_VERB_RE.search(question) is not None
        and _COMP_WORD_RE.search(question) is not None
        and _NUMERIC_THAN_RE.search(question) is None
    ):
        return True
    return _IS_THAN_COMP_RE.search(question) is not None or _has_or_comparative(question)


def _is_set_count(question: str) -> bool:
    """Count/frequency over a set (ticket 403), guarded against single-row attributes."""
    if _HOW_MUCH_TOTAL_RE.search(question) is not None:
        return True
    if _HOW_OFTEN_RE.search(question) is not None:
        return True
    if _ROW_ID_RE.search(question) is not None:
        return False
    if _TOTAL_COUNT_OF_RE.search(question) is not None:
        return True
    num_m = _NUMBER_OF_RE.search(question)
    if num_m is not None and _ID_NUMBER_PREFIX_RE.search(question) is None:
        tail = _HM_BOUNDARY_RE.split(question[num_m.end() :].strip(), maxsplit=1)[0]
        tail_words = re.findall(r"[A-Za-z][A-Za-z'-]*", tail)[:4]
        if any(_is_plural_noun(w) and w.lower() not in _UNIT_NOUNS for w in tail_words):
            return True
    hm_m = _HOW_MANY_RE.search(question)
    if hm_m is None:
        return False
    after = _HM_OF_PREFIX_RE.sub("", question[hm_m.end() :].strip())
    chunk = _HM_BOUNDARY_RE.split(after, maxsplit=1)[0]
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", chunk)[:4]
    if not words or any(w.lower() in _UNIT_NOUNS for w in words):
        return False
    has_diversity = _DIVERSITY_CUE_RE.search(question) is not None
    if _SINGLE_ATTR_VERB_RE.search(question) is not None and not has_diversity:
        return False
    return any(_is_plural_noun(w) for w in words)


def _join_parts(question: str) -> list[str]:
    """The question split on the arm-A segment connectors (and / or / versus /
    vs / against / compared with / compared to - the same
    ``doc_reader._SEGMENT_CONNECTORS_RE`` the arm-A split uses; commas are the
    split's separate job in ``multifile_segments``). Each surviving part must
    hold a content word (the arm-A rule)."""
    # local import: the arm-A split lives in doc_reader, whose module-level
    # imports are heavy (agent stack) - intent_parser stays light at import
    # time (the rules are the module; the detectors are reused at call time)
    from voice_pipeline.doc_reader import _SEGMENT_CONNECTORS_RE

    parts = _SEGMENT_CONNECTORS_RE.split(str(question or ""))
    out: list[str] = []
    for part in parts:
        seg = part.strip(" \t\n\r;:?!()-[]\"'")
        if len(seg) >= 3 and _CONTENT_RE.search(seg):
            out.append(seg)
    return out


def _intro_single(question: str) -> bool:
    """A single-thing question wearing an introductory clause: exactly ONE
    question word, with a clause break (comma / semicolon / colon) and some
    context before it - "In the paper on X, what Y did Z get?", "Across the
    logged days at X, what was the average Y?". The break is the user's pause,
    not a thing-separator: the one wh-clause is the question, everything before
    it is context (which file, which period, which style). These are exactly
    the rows arm A mis-routed to the multi-file path (gld-041, gld-083): the
    comma split gave two "segments" and the pair fired the cue."""
    q = str(question or "")
    wh = list(_WH_RE.finditer(q))
    if len(wh) != 1:
        return False
    before = q[: wh[0].start()]
    return len(before.strip()) >= 3 and re.search(r"[,;:]", before) is not None


def _proper_tokens(question: str) -> list[str]:
    """The question's proper-noun tokens: every capitalized token that is not a
    sentence start and not a filler word ("Kestrel", "Pairpoint", "Tiffany",
    "New", "Bedford"). Reporting + the two-named-things count of the temporal
    difference rule."""
    q = str(question or "")
    out: list[str] = []
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9'-]*", q):
        tok = m.group(0)
        if not tok[0].isupper():
            continue
        prev = q[: m.start()].rstrip()
        if prev and prev[-1] in ".?!:;":
            continue  # sentence start
        if tok in _SENTENCE_START_STOPS:
            continue
        out.append(tok)
    return out


def _entity_like(part: str) -> bool:
    """A joined part that names a thing: a proper-noun run ("Merrill Elam") or
    a definite/possessive noun phrase of 2+ content words ("the old travel
    policy", "the 2026 film Reminders of Him"). Clauses like "roughly how much?"
    (no determiner) and one-word definite phrases ("the inspector") do not."""
    return _PROPER_RUN_RE.search(part) is not None or _DET_NP_RE.search(part) is not None


def _named_entities(question: str) -> list[str]:
    """The question's named entities for the report: proper-noun runs, capital
    tokens joined to a number, and mid-sentence single proper words - in first
    occurrence order, de-duplicated."""
    q = str(question or "")
    out: list[str] = []
    for rx in (_PROPER_RUN_RE, _PROPER_NUM_RE):
        for m in rx.finditer(q):
            if m.group(0) not in out:
                out.append(m.group(0))
    for tok in _proper_tokens(q):
        if tok not in out and not any(tok in e for e in out):
            out.append(tok)
    return out


def _multi_hop(question: str) -> bool:
    """The referential-chain cue (ticket 349's multi-hop rows, dev kind
    multi_hop): a later clause points back at a thing an earlier clause
    introduced ("that country's population", "that same city", "her country's
    mortality", "that school", "whose ...", "a certain country"). The answer
    needs the first thing's file to RESOLVE the reference and a second file
    for the queried fact - the single-pass top file cannot hold both. The
    back-reference must sit AFTER a clause break (the thing was introduced in
    an earlier clause): "In that paper about X, what's Y?" points at the
    document itself, not a second file (gld-051 stays single-file)."""
    q = str(question or "")
    first_break = None
    for m in _CLAUSE_BREAK_RE.finditer(q):
        first_break = m.start()
        break
    for m in _ANAPHOR_RE.finditer(q):
        if "a certain" in m.group(0):
            return True  # an indefinite antecedent is inherently back-referential
        if first_break is not None and m.start() > first_break:
            return True
    # "Panchalimedu hill station is in an Indian state; what was India's total
    # population?" - a location context, then a wh-clause about the place's
    # country-level fact (two clauses required; one clause = a plain lookup)
    return (
        _LOCATION_CONTEXT_RE.search(q) is not None
        and _CLAUSE_BREAK_RE.search(q) is not None
        and len(list(_WH_RE.finditer(q))) >= 1
    )


def _using_two_facts(question: str) -> list[str]:
    """'using its total GDP and its population' / 'Use the share of users and
    the population': the two fact references the user names to combine ([] when
    absent - a "use" without a two-fact join is a single fact)."""
    q = str(question or "")
    m = _USING_FACTS_RE.search(q)
    if m is None:
        return []
    x = m.group("x").strip(" \t,;:()[]\"'")
    y = m.group("y").strip(" \t,;:()[]\"'?")
    if not x or not y:
        return []
    return [x, y]


def _temporal_difference(question: str, proper: list[str]) -> bool:
    """A temporal difference between two NAMED things: "How many years before
    Pairpoint went out of business did Tiffany get the patent?" (each date
    lives in its own file). Requires the how-many-temporal-unit + difference
    word, two or more proper-noun tokens, and no inline-fact reference
    ("before that" = the referenced date is stated in the question: a
    doc+web row, not a two-file one). A how-many with a non-temporal unit
    ("How many wounded did ... after ...") is one entity and stays single."""
    q = str(question or "")
    if _TEMPORAL_DIFF_RE.search(q) is None:
        return False
    if _INLINE_FACT_REF_RE.search(q) is not None:
        return False
    return len(proper) >= 2


def _date_between_stated(question: str) -> bool:
    """A date difference where at least one date is STATED in the question and
    the other must be looked up: "How many days are there between the release
    of Wretch 32's album Home on 2 May 2025 and the RAF 15 event?" (mfd-008:
    the stated date and the event live in different files). 'between the date
    of X and Y' with no stated date (gld-067: both dates sit in one report)
    stays single-file - the single pass carries the same date-function calc
    (days_between, ticket 367 stage 3)."""
    q = str(question or "")
    if _TEMPORAL_UNIT_RE.search(q) is None:
        return False
    if re.search(r"\bbetween\b", q, re.IGNORECASE) is None:
        return False
    if re.search(r"\band\b", q, re.IGNORECASE) is None:
        return False
    return _EXPLICIT_DATE_RE.search(q) is not None


def parse_intent(
    question: str,
    file_names: Sequence[str] = (),
) -> dict[str, Any]:
    """Parse one spoken question into its routing decision (the ticket 368
    contract: kind / entities / needs_calc / needs_web / reasons). Rules only:
    deterministic, offline, no latency. See the module docstring for why each
    rule requires a two-thing structure, not just a cue."""
    # local imports: the reused detectors live in doc_reader / compound, whose
    # module-level imports are heavy (agent stack) - intent_parser stays light
    # at import time so importing it (e.g. the gate's parent process, or the
    # offline stub tests) never drags in the relay stack
    from voice_pipeline import compound
    from voice_pipeline.doc_reader import (
        calc_cue,
        comparison_cue,
        multifile_cue,
        multifile_segments,
        version_comparison,
    )

    q = str(question or "").strip()
    out: dict[str, Any] = {
        "kind": "single_fact",
        "entities": [],
        "needs_calc": False,
        "needs_web": False,
        "reasons": [],
    }
    if not q or _CONTENT_RE.search(q) is None:
        out["kind"] = "chitchat"
        out["reasons"].append("no content words (not a document question)")
        return out

    segs = multifile_segments(q)  # arm A's split (connectors + commas)
    joined = _join_parts(q)  # arm A's connectors only (no commas)
    proper = _proper_tokens(q)
    entities = _named_entities(q)
    reasons: list[str] = out["reasons"]
    if multifile_cue(q):
        # informational: the arm-A cue that fired (alone it no longer routes)
        reasons.append("arm-A cue present (not routing by itself)")

    local_scope = _explicit_local_scope(q)
    strong_external = bool(
        _DOCWEB_EXT_CONCEPT_RE.search(q)
        or _DOCWEB_MARKET_RE.search(q)
        or _DOCWEB_ANALOG_RE.search(q)
        or re.search(r"\b(?:retail\s+prices?|srp)\b", q, re.I)
    )
    freshness_only = _DOCWEB_TERM_RE.search(q) is not None and not strong_external
    docweb_hit = (
        doc_docweb_enabled() and _docweb_cue(q, file_names) and not (local_scope and freshness_only)
    )

    def route(kind: str, reason: str, extra_entities: Sequence[str] = ()) -> dict[str, Any]:
        out["kind"] = kind
        reasons.append(reason)
        for e in extra_entities:
            if e not in entities:
                entities.append(e)
        out["entities"] = entities
        if docweb_hit:
            out["needs_web"] = True
            reasons.append("doc+web external/freshness cue (DOC_DOCWEB)")
        return out

    # A fit/readiness comparison may name a local program (often in a corpus
    # filename) and a separate outside program. Route it before generic
    # two-name comparisons so it reaches the existing doc+web seam.
    if doc_docweb_enabled() and _external_program_fit(q, file_names):
        routed = route(
            "doc_plus_web", "fit/readiness of a file-backed program against an outside program"
        )
        routed["needs_web"] = True
        if "external program fit (DOC_DOCWEB)" not in reasons:
            reasons.append("external program fit (DOC_DOCWEB)")
        return routed

    # R0 the anaphoric hop (strongest: an explicit back-reference)
    if _multi_hop(q):
        return route("multi_hop", "anaphoric reference to a thing an earlier clause introduced")
    # R1 a comparison between two NAMED things (closed cue list + a two-thing
    # join whose alternatives name entities - a proper-noun run: "Dragan
    # Vujkovic", "See You Later Alligator", "Novoorsky District"). Bare
    # single-word alternatives ("Germany or Brazil", gld-015) are
    # in-document comparisons (two rows of the same table), not two files:
    # the comparison cue alone no longer routes, the cue describes the
    # relation between the things the question names.
    if (
        (comparison_cue(q) or _COMPARE_VERB_RE.search(q) is not None)
        and len(joined) >= 2
        and any(_PROPER_RUN_RE.search(p) for p in joined)
    ):
        return route("comparison", "comparison cue + named things joined")
    # R3 a two-fact calculation the user names ("using X and Y")
    facts = _using_two_facts(q)
    if facts:
        return route(
            "computed",
            "two named facts to combine (using/use X and Y)",
            extra_entities=tuple(facts),
        )
    # R5a a date difference with a stated date + a looked-up one (two files)
    if _date_between_stated(q):
        return route(
            "computed",
            "date difference with a stated date and a looked-up event",
            extra_entities=tuple(proper[:2]),
        )
    # R5b a temporal difference between two named things ("years before X did Y")
    if _temporal_difference(q, proper):
        return route(
            "multi_file",
            "temporal difference between two named things",
            extra_entities=tuple(proper[:2]),
        )
    # R2 two thing-segments joined by the arm-A connectors (intro-clause
    # questions excluded: "In the paper on X, what Y?" is one thing). A pure
    # date difference with no stated date ("between the date of X and the Y
    # retest", gld-067) is a single-file calculation over one report: both
    # dates live in the same file, and the single pass carries the same
    # date-function calc (days_between, ticket 367 stage 3). The two-fact
    # temporal cases already routed above (R5a/R5b) are unaffected.
    if not _intro_single(q) and not (
        _TEMPORAL_UNIT_RE.search(q) is not None and _EXPLICIT_DATE_RE.search(q) is None
    ):
        hits = [p for p in joined if _entity_like(p)]
        if len(hits) >= 2:
            return route("multi_file", "two thing-segments joined", extra_entities=tuple(hits))
        if _LIST_RE.search(q) is not None:
            return route("multi_file", "a list of 3+ items joined by 'and'")

    # R1b a version comparison (ticket 384): "how much MORE <metric> under
    # <definite NP> than under the old ONE" - two editions of the same document,
    # exactly one side a definite pronominal noun phrase ("the old one"). The
    # pronominal side is unretrievable on its own (it names no document's
    # subject); routing to ``comparison`` opens the multi-file path (whose
    # segments inherit the anchor noun into the pronominal side,
    # doc_reader.comparison_segments) and the agentic loop (comparison is
    # loop-eligible). Class check shared with the context side:
    # doc_reader.version_comparison.
    if version_comparison(q):
        return route("comparison", "version comparison (more/less than; 'the X one' + anchor noun)")
    # R1c (ticket 403, behind DOC_INTENT_COUNTS): two-entity comparatives
    if (doc_intent_counts_enabled() or doc_intent_compare_enabled()) and _two_entity_comparative(q):
        return route("comparison", "two-entity comparative (DOC_INTENT_COUNTS)")

    # --- single-file kinds ----------------------------------------------------
    compound_hit = compound.compound_cue(q, file_names)  # ticket 331 (fail-open split cue)
    if doc_docweb_enabled():
        # ticket 412: the fail-open compound cue also fires on plain local questions
        # ("compare policy A with policy B", "average over the logged days"); with the web
        # actually called under DOC_DOCWEB it must carry a freshness word or a second
        # wh-clause, exactly like the kind labelling below
        needs_web = docweb_hit or (
            compound_hit
            and not _explicit_local_scope(q)
            and (_FRESH_RE.search(q) is not None or len(list(_WH_RE.finditer(q))) >= 2)
        )
    else:
        needs_web = compound_hit or docweb_hit
    out["needs_web"] = needs_web
    if docweb_hit:
        reasons.append("doc+web external/freshness cue (DOC_DOCWEB)")
    elif needs_web:
        reasons.append("compound-split cue (doc+web)")
    # Kind labelling only (never routes to the multi-file path): doc+web needs
    # the compound cue PLUS a freshness word or a second wh-clause; a single-wh
    # question without either is a plain document lookup (gld-041's comma-then-
    # "what" fires the fail-open split cue but is a single_fact).
    web_like = needs_web and (
        _FRESH_RE.search(q) is not None or len(list(_WH_RE.finditer(q))) >= 2 or docweb_hit
    )
    if _SUPERLATIVE_RE.search(q) is not None or (
        _AGG_MEAN_RE.search(q) is not None and _AGG_RANGE_RE.search(q) is not None
    ):
        out["kind"] = "aggregate"
        reasons.append("aggregate over a set (superlative or mean+range)")
    elif doc_intent_counts_enabled() and _is_set_count(q):
        out["kind"] = "aggregate"
        reasons.append("count over a set (DOC_INTENT_COUNTS)")
    elif calc_cue(q) or _TEMPORAL_UNIT_RE.search(q) is not None:
        out["kind"] = "computed"
        reasons.append("calculation cue (one fact)")
    elif web_like:
        out["kind"] = "doc_plus_web"
        reasons.append("compound cue + freshness / second wh-clause")
    else:
        reasons.append("one thing (or none) named: single pass")
    out["needs_calc"] = calc_cue(q) or _TEMPORAL_UNIT_RE.search(q) is not None
    out["entities"] = entities
    if segs:
        reasons.append(f"arm-A segments: {len(segs)} (comma/connector split, not routing)")
    return out


def use_multifile(question: str, file_names: Sequence[str] = ()) -> bool:
    """The ticket 368 gate: True when the multi-file path (arm A context +
    reader mode) should run for this question - kind in {multi_file,
    comparison, multi_hop}, or a ``computed`` question with two or more
    entities (computed-with-two-entities). Every other kind - in particular
    single_fact, aggregate, chitchat - takes exactly the flag-off single-pass
    path: the context build and the reader prompt are BOTH gated on this same
    decision, so for those questions DOC_MULTIFILE on == off (pinned by a test
    with a fake model that records the context)."""
    parsed = parse_intent(question, file_names)
    if parsed["kind"] in MULTIFILE_KINDS:
        return True
    # computed-with-two-entities: a two-fact calculation (two or more named
    # entities) takes the multi-file path; one fact stays single-pass
    return parsed["kind"] == "computed" and len(parsed["entities"]) >= 2
