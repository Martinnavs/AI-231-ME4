"""Grounded, deterministic open-ended table analysis V2 (ticket 414a).

Replaces the removed 407c ``doc_analyze`` script behind ``DOC_ANALYZE_V2`` (default OFF):
Gate 0 corpus-grounding guard -> deterministic 7-class cue router -> ``table_rollup``
over SQLite side tables -> bounded deterministic renderer -> number/entity faithfulness
gate. Tickets 414b-414f add execution for the remaining router classes (``compare``,
``graph``, ``conflict``, ``web``, ``transform``); in 414a only ``rollup`` (and ``plan``
when its first step is a rollup) executes, while all other classes return ``None`` so
the normal document lane runs untouched.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import math
import os
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from voice_pipeline.ask_documents import DocResult
from voice_pipeline.doc_route import non_document_intent
from voice_pipeline.intent_parser import parse_intent

DEFAULT_SQL_TIMEOUT_S = 2.0
DEFAULT_SQL_MAX_ROWS = 500
MIN_BUDGET_REMAINING_S = 2.0

_GENERAL_INTENT_KINDS: frozenset[str] = frozenset(
    {
        "chitchat",
        "general",
        "weather",
        "time",
        "device",
        "reminder",
        "fun",
        "math",
        "define",
        "advice",
        "chat",
    }
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "across",
        "after",
        "all",
        "also",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "before",
        "being",
        "between",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "done",
        "during",
        "each",
        "every",
        "for",
        "from",
        "get",
        "give",
        "got",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "like",
        "make",
        "many",
        "me",
        "more",
        "most",
        "much",
        "must",
        "my",
        "need",
        "no",
        "nor",
        "not",
        "now",
        "of",
        "off",
        "on",
        "one",
        "only",
        "or",
        "other",
        "our",
        "out",
        "over",
        "per",
        "please",
        "pull",
        "right",
        "same",
        "say",
        "see",
        "shall",
        "she",
        "should",
        "show",
        "so",
        "some",
        "such",
        "tell",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "today",
        "tomorrow",
        "tonight",
        "too",
        "under",
        "until",
        "up",
        "us",
        "use",
        "using",
        "very",
        "want",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "whose",
        "why",
        "will",
        "with",
        "within",
        "without",
        "would",
        "you",
        "your",
    }
)

# Words too generic on their own to ground a question in the corpus catalog.
_GENERIC_SCHEMA_WORDS: frozenset[str] = frozenset(
    {
        "add",
        "amount",
        "average",
        "avg",
        "bad",
        "best",
        "better",
        "breakdown",
        "check",
        "close",
        "combined",
        "compare",
        "comparison",
        "cost",
        "costs",
        "count",
        "counts",
        "data",
        "date",
        "dates",
        "day",
        "days",
        "detail",
        "details",
        "document",
        "documents",
        "file",
        "files",
        "find",
        "first",
        "good",
        "group",
        "groups",
        "high",
        "highest",
        "hour",
        "hours",
        "id",
        "ids",
        "info",
        "information",
        "item",
        "items",
        "kind",
        "last",
        "least",
        "less",
        "level",
        "levels",
        "list",
        "lists",
        "look",
        "low",
        "lowest",
        "mean",
        "month",
        "months",
        "name",
        "names",
        "new",
        "note",
        "notes",
        "number",
        "numbers",
        "old",
        "open",
        "overall",
        "part",
        "parts",
        "plan",
        "plans",
        "price",
        "prices",
        "rate",
        "rates",
        "recommend",
        "recommendation",
        "record",
        "records",
        "report",
        "reports",
        "row",
        "rows",
        "run",
        "set",
        "sheet",
        "sheets",
        "sort",
        "start",
        "status",
        "statuses",
        "sum",
        "summary",
        "table",
        "tables",
        "time",
        "times",
        "title",
        "top",
        "total",
        "totals",
        "turn",
        "type",
        "types",
        "unit",
        "units",
        "update",
        "value",
        "values",
        "week",
        "weeks",
        "work",
        "year",
        "years",
    }
)

# Everyday nouns/words that cannot ground a question as a single schema match on their own.
_EVERYDAY_COMMON_WORDS: frozenset[str] = frozenset(
    {
        "address",
        "book",
        "car",
        "city",
        "country",
        "credit",
        "date",
        "day",
        "department",
        "door",
        "email",
        "floor",
        "food",
        "full",
        "game",
        "home",
        "house",
        "label",
        "light",
        "member",
        "music",
        "name",
        "note",
        "number",
        "office",
        "person",
        "phone",
        "price",
        "program",
        "project",
        "room",
        "school",
        "section",
        "service",
        "state",
        "store",
        "system",
        "team",
        "time",
        "track",
        "type",
        "water",
    }
)

# Generic container/place nouns that can never ground or scope an entity by themselves
# unless paired in a >= 2-token distinctive phrase.
_GENERIC_ENTITY_WORDS: frozenset[str] = frozenset(
    {
        "branch",
        "branches",
        "data",
        "depot",
        "depots",
        "file",
        "files",
        "inventory",
        "inventories",
        "item",
        "items",
        "list",
        "lists",
        "location",
        "locations",
        "outlet",
        "outlets",
        "product",
        "products",
        "record",
        "records",
        "report",
        "reports",
        "sheet",
        "sheets",
        "shop",
        "shops",
        "stock",
        "store",
        "stores",
        "table",
        "tables",
        "warehouse",
        "warehouses",
    }
)

# Closed class of device and general-assistant commands that veto Gate 0 before anything else.
_DEVICE_ASSISTANT_COMMAND_PATTERNS: tuple[str, ...] = (
    r"^\s*(?:please\s+)?turn\s+(?:on|off)\b",
    r"^\s*(?:please\s+)?switch\s+(?:on|off)\b",
    r"^\s*(?:please\s+)?set\s+(?:a|an|the)\s+(?:timer|alarm|volume|brightness|thermostat)\b",
    r"^\s*(?:please\s+)?remind\s+me\b",
    r"^\s*(?:please\s+)?play\b",
    r"^\s*(?:please\s+)?pause\b",
    r"^\s*(?:please\s+)?skip\b",
    r"^\s*(?:please\s+)?call\b",
    r"^\s*(?:please\s+)?text\b",
    r"^\s*(?:please\s+)?open\b",
    r"^\s*(?:please\s+)?lock\b",
    r"^\s*(?:please\s+)?unlock\b",
    r"^\s*(?:please\s+)?dim\b",
    r"^\s*(?:please\s+)?add\b.*\bto\s+my\s+(?:shopping\s+)?list\b",
    r"\bwhat\s+time\s+is\s+it\b",
    r"\bwhat(?:'s|\s+is)\s+(?:the|today'?s)\s+date\b",
    r"\bwhat(?:'s|\s+is)\s+the\s+weather\b",
    r"\btell\s+me\s+a\s+joke\b",
    r"^\s*(?:please\s+)?sing\b",
)
_DEVICE_ASSISTANT_COMMAND_RE = re.compile(
    "|".join(_DEVICE_ASSISTANT_COMMAND_PATTERNS),
    re.IGNORECASE,
)

_EXPLICIT_DOC_CUE_RE = re.compile(
    r"\b(?:my|our|these|those)\s+(?:files?|documents?|docs|notes|sheets?|tables?"
    r"|workbooks?|spreadsheets?|inventories|inventory|records?|catalogs?|rosters?"
    r"|schedules?|curriculums?|curricula|directories|directory)\b"
    r"|\bthis\s+(?:workbook|spreadsheet|file|document|sheet|table|inventory"
    r"|curriculum|catalog|directory|roster|schedule)\b"
    r"|\bthe\s+(?:workbook|spreadsheet|inventory|curriculum|directory|roster|files?"
    r"|documents?|tables?|sheets?)\b"
    r"|\bboth\s+(?:stores?|clinics?|warehouses?|branches?|locations?|sites?"
    r"|shops?|outlets?|markets?|departments?|files?|tables?|sheets?|workbooks?)\b",
    re.IGNORECASE,
)

# Role heuristics over column names and headers.
_DATE_ROLE_RE = re.compile(
    r"\b(?:date|expiry|expiration|exp_?date|exp|delivered|delivery|expected"
    r"|created|updated|due|hire|start|end|as_?of|timestamp)\b",
    re.IGNORECASE,
)
_EXPIRY_DATE_HINT_RE = re.compile(
    r"\b(?:expir\w*|due|expected|valid_?until|shelf_?life)\b", re.IGNORECASE
)
_THRESHOLD_ROLE_RE = re.compile(
    r"\b(?:reorder|min_?(?:stock|qty|quantity|level)?|minimum|threshold|safety"
    r"|par_?level|cutoff|limit|target_?(?:stock|qty)|alert_?level)\b",
    re.IGNORECASE,
)
_QUANTITY_ROLE_RE = re.compile(
    r"\b(?:qty|quantity|stock|on_?hand|onhand|units?|count|balance|available|sold"
    r"|volume|remaining|inventory|headcount|capacity|hours|closing)\b",
    re.IGNORECASE,
)
_PRICE_ROLE_RE = re.compile(
    r"\b(?:price|srp|retail|unit_?price|selling|rate|fee|fare|tariff)\b",
    re.IGNORECASE,
)
_EXPLICIT_COST_VALUE_RE = re.compile(
    r"\b(?:cost|unit_?cost|cogs|wholesale|purchase|value|amount|revenue"
    r"|sales|subtotal|spend|salary|pay|payroll|budget)\b",
    re.IGNORECASE,
)
_TOTAL_COST_FALLBACK_RE = re.compile(r"\btotal\b", re.IGNORECASE)
_STATUS_ROLE_RE = re.compile(
    r"\b(?:status|state|condition|flag|active|stage|tier|grade|expiry_?status"
    r"|stock_?status|clearance|priority)\b",
    re.IGNORECASE,
)
_STATUS_VAL_HINT_RE = re.compile(
    r"\b(?:ok|low|critical|expired|active|inactive|discontinued|open|closed"
    r"|pending|received|in\s+transit|overdue|out\s+of\s+stock|reorder|on\s+leave"
    r"|completed|blocked|pass|fail)\b",
    re.IGNORECASE,
)
_KEY_ROLE_RE = re.compile(
    r"\b(?:sku|code|id|name|product|item|medication|drug|employee|staff|person"
    r"|member|course|branch|store|clinic|warehouse|task|project|title|label|key)\b",
    re.IGNORECASE,
)
_NAME_KEY_PREF_RE = re.compile(
    r"\b(?:name|product|item|medication|drug|employee|staff|person|member|course"
    r"|branch|task|project|title|label|description)\b",
    re.IGNORECASE,
)
_GROUP_ROLE_RE = re.compile(
    r"\b(?:category|dept|department|group|type|class|brand|supplier|vendor"
    r"|branch|store|clinic|warehouse|location|section|role|team|unit|semester"
    r"|region|division|program)\b",
    re.IGNORECASE,
)
_EXPIRY_STATUS_HEADER_RE = re.compile(r"\b(?:expir\w*|due|overdue)\b", re.IGNORECASE)
_NON_NAME_INT_COL_RE = re.compile(r"\b(?:id|year|code|row|index|seq)\b", re.IGNORECASE)
_IDENTIFIER_COL_RE = re.compile(
    r"\b(?:barcode|upc|ean|gtin|isbn|sku|code|phone|telephone|mobile|cell|fax"
    r"|zip|postal|account|acct|serial|lot|batch|invoice|receipt|pin|tin|ssn"
    r"|license|permit|year|row|index|seq|id|ids)\b"
    r"|\b(?:account|phone|serial|lot|batch|order|invoice|receipt|tracking|card"
    r"|member|employee|emp|staff|student|patient|customer|branch|store|item"
    r"|product|ref|reference)[\s_]*(?:no|num|number)\b"
    r"|^(?:no|num|number)$",
    re.IGNORECASE,
)
_EXPLICIT_MEASURE_RE = re.compile(
    r"\b(?:qty|quantity|stock|on_?hand|units?|balance|available|sold|volume"
    r"|remaining|inventory|headcount|capacity|hours|days|credits|salary|pay"
    r"|payroll|budget|cost|cogs|wholesale|value|amount|total|revenue|sales"
    r"|subtotal|spend|price|srp|retail|rate|fee|fare|tariff|reorder|threshold"
    r"|minimum|safety|par_?level|cutoff|limit)\b",
    re.IGNORECASE,
)
_PARTIAL_QTY_RE = re.compile(
    r"\b(?:shelf|store|stockroom|backroom|display|floor|warehouse|reserve|reserved"
    r"|damaged|pending|ordered|incoming|transit|sold|used|allocated|partial)\b",
    re.IGNORECASE,
)
_PREFERRED_ON_HAND_QTY_RE = re.compile(
    r"\b(?:total|on[\s_]?hand|onhand|stock|balance|closing|available"
    r"|qty[\s_]?total|total[\s_]?qty|total[\s_]?stock|total[\s_]?units?)\b",
    re.IGNORECASE,
)
_CONTRADICTING_STATUS_RE = re.compile(
    r"\b(?:reorder|low(?:\s+stock)?|out\s+of\s+stock|below)\b", re.IGNORECASE
)
_FLAG_STATUS_HEADER_RE = re.compile(
    r"\b(?:is_?active|active|inactive|enabled|disabled|discontinued|flag)\b|\?\s*$",
    re.IGNORECASE,
)
_FLAG_BINARY_VALUES: frozenset[str] = frozenset({"yes", "no", "y", "n", "true", "false", "1", "0"})
_FLAG_ACTIVE_VALUES: frozenset[str] = _FLAG_BINARY_VALUES | frozenset(
    {
        "active",
        "inactive",
        "discontinued",
        "enabled",
        "disabled",
        "archived",
        "retired",
    }
)
_COLLECTIVE_CUE_RE = re.compile(
    r"\b(?:both|all|each|every|either|the\s+two)\s+(?:of\s+)?(?:the\s+)?"
    r"(?:stores?|clinics?|warehouses?|branches?|locations?|sites?|depots?"
    r"|shops?|outlets?|markets?|pharmacies|pharmacy|files?|tables?|sheets?"
    r"|workbooks?|directories|schedules?|curriculums?|curricula|departments?|teams?)\b"
    r"|\bacross\s+(?:(?:both|all|each|every|either|the)\s+)?(?:(?:two|2)\s+)?"
    r"(?:stores?|branches?|clinics?|shops?|sites?|warehouses?|locations?|depots?"
    r"|outlets?|markets?|files?|tables?|sheets?|workbooks?|departments?|teams?)\b"
    r"|\bacross\s+(?:both|all|every|each)\b"
    r"|\bbetween\s+(?:the\s+)?(?:two\s+)?(?:stores?|branches?|clinics?|shops?|sites?"
    r"|warehouses?|locations?|depots?|outlets?|markets?|files?|tables?|sheets?)\b",
    re.IGNORECASE,
)

# 7-class deterministic router cues (order reflects specificity).
_TRANSFORM_CUE_RE = re.compile(
    r"\bcreate\s+the\s+same\b.*\b(?:but|with)\b"
    r"|\bcreate\s+the\s+same\s+structure\b"
    r"|\bsame\s+structure\b.*\b(?:but|with)\b"
    r"|\breproduce\s+the\s+(?:structure|tree|org\s*chart|hierarchy)\b"
    r"|\brebuild\s+the\s+(?:same\s+)?(?:structure|hierarchy|org\s*chart)\b"
    r"|\b(?:populate|template|slots?)\b"
    r"|\bfill\s+(?:in|out|the)\b"
    r"|\breplace\b.*\bwith\b",
    re.IGNORECASE,
)
_GRAPH_CUE_RE = re.compile(
    r"\b(?:longest\s+chain|prerequisite\s+chain|critical\s+path|prerequisites?"
    r"|prereqs?|least\s+afford\s+to\s+fail|bottlenecks?|downstream|org\s*chart"
    r"|hierarchy|layers?|span\s+of\s+control|widest\s+span|reporting\s+chain"
    r"|depends\s+on|dependency\s+chain|fan[- ]in|fan[- ]out|subtree)\b",
    re.IGNORECASE,
)
_CONFLICT_CUE_RE = re.compile(
    r"\b(?:disagree\w*|conflicts?|conflicting|suspicious|mismatch(?:es)?|discrepanc(?:y|ies)"
    r"|inconsisten(?:t|cy|cies)|contradict\w*|anomal(?:y|ies)|out\s+of\s+sync)\b",
    re.IGNORECASE,
)
_COMPARE_CUE_RE = re.compile(
    r"\b(?:cheaper|more\s+expensive|compare(?:\s+stores|\s+clinics|\s+warehouses"
    r"|\s+branches|\s+departments|\s+tables)?"
    r"|comparison|versus|vs\.?|raise\s+prices?|price\s+gap|side\s+by\s+side)\b"
    r"|\b(?:more|less|fewer|higher|lower)\s+(?:\w+\s+){0,3}than\b"
    r"|\bwhich\s+(?:store|clinic|warehouse|branch|site|department|team|table|one)\b"
    r"[^?.]{0,40}\b(?:is|has)\s+(?:more|less|fewer|cheaper|higher|lower|better|worse)\b",
    re.IGNORECASE,
)
_WEB_STRONG_CUE_RE = re.compile(
    r"\b(?:market\s+(?:price|prices|rate|rates|average|benchmark|standard)"
    r"|other\s+(?:universit(?:y|ies)|schools?|colleges?|companies|vendors?|clinics?|stores?)"
    r"|(?:industry|national|global|public|external)\s+"
    r"(?:average|norm|norms|benchmark|benchmarks|standard|standards|rate|rates)"
    r"|recommended\s+retail|\bsrp\b|market\s+benchmarks?)\b",
    re.IGNORECASE,
)
_WEB_FRESH_CUE_RE = re.compile(r"\b(?:current|currently|latest|market)\b", re.IGNORECASE)
_LOCAL_INVENTORY_NOUN_RE = re.compile(
    r"\b(?:stock|inventory|reorder|expir\w*|threshold|sku|headcount|staff|roster"
    r"|balance|salary|payroll|overdue|schedule|status|units?|qty|quantity)\b",
    re.IGNORECASE,
)
_PLAN_CUE_RE = re.compile(
    r"\b(?:first\s+week|day\s+by\s+day|day-by-day|action\s+plan|week\s+plan"
    r"|what\s+should\s+(?:i|we)|how\s+should\s+(?:i|we)|step\s+by\s+step|step-by-step"
    r"|prioritiz(?:e|ation)|priority\s+order|roadmap|onboarding\s+plan)\b"
    r"|\b(?:give|build|make|create)\s+(?:me\s+)?(?:a\s+)?(?:\w+\s+)?plan\b",
    re.IGNORECASE,
)
_ROLLUP_CUE_RE = re.compile(
    r"\b(?:reorder|pull|running\s+low|out\s+of\s+stock|zero\s+stock|expir\w*"
    r"|overdue|past\s+due|total|totals|sum|average|mean|count|how\s+many"
    r"|breakdown|mix|below\s+threshold|threshold|status|summary|overview|remaining"
    r"|shortfall|urgent|critical)\b",
    re.IGNORECASE,
)
_HOW_MUCH_AGG_RE = re.compile(
    r"\bhow\s+much\b[^?.!]{0,60}\b(?:total|overall|combined|all|worth|stock|inventory"
    r"|value|spend|budget|payroll|units?|left|remaining|reorder|needed|in\s+stock)\b",
    re.IGNORECASE,
)
_SINGLE_COST_LOOKUP_RE = re.compile(
    r"^\s*how\s+much\s+does\s+(?:a|an|the)\s+.+?\s+cost\b",
    re.IGNORECASE,
)

_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![A-Za-z0-9_])")
_CODE_ENTITY_RE = re.compile(r"\b[A-Z]{2,6}[-\s]?\d{1,5}\b")
_PROPER_PHRASE_RE = re.compile(r"\b[A-Z][A-Za-z0-9'-]+(?:\s+[A-Z][A-Za-z0-9'-]+)+\b")

_SAFE_TITLE_PHRASES: frozenset[str] = frozenset(
    {
        "from your files",
        "out of stock",
        "in transit",
        "on leave",
        "past due",
        "running low",
    }
)

_ROLLUP_CAPABLE_ROLES: frozenset[str] = frozenset(
    {"quantity", "threshold", "date", "status", "cost", "price"}
)

_OPEN_ENDED_PLAN_RE = re.compile(
    r"\b(?:what|which|how|where)\s+(?:[^?.!]{0,50}\s+)?should\s+(?:i|we)\b"
    r"|\bshould\s+(?:i|we)\b"
    r"|\brecommend(?:s|ed|ing|ation|ations)?\b"
    r"|\bprioriti[sz](?:e|es|ed|ing|ation)\b"
    r"|\bfirst\s+week\b"
    r"|\bday[\s-]+by[\s-]+day\b"
    r"|\b(?:action|onboarding|week|restock(?:ing)?)\s+plan\b"
    r"|\b(?:give|build|make|create|outline|draft)\s+(?:me\s+)?(?:an?\s+)?(?:\w+\s+){0,2}plan\b"
    r"|\bwhich\b[^?.!]{0,60}\bfirst\b"
    r"|\bwhat\s+(?:needs|requires)\s+(?:immediate\s+)?attention\b",
    re.IGNORECASE,
)
_OPEN_ENDED_ANALYSIS_RE = re.compile(
    r"\bcompare\b[^?.!]*\band\s+(?:tell\s+me|explain|show|recommend|advise|suggest)\b"
    r"|\b(?:assess|analy[sz]e|advise|evaluate|audit|triage)\b",
    re.IGNORECASE,
)
_SINGLE_ASK_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"how\s+(?:many|much)\b"
    r"|what(?:'s|\s+is|\s+are)\s+the\s+(?:total|number|count|average|mean|sum"
    r"|highest|lowest|most|least|price|cost|name|address|phone|date|time|status"
    r"|balance|qty|quantity)\b"
    r"|which\b[^?.!]{0,60}\b(?:has|have|is|are)\s+the\s+(?:most|least|highest|lowest"
    r"|largest|smallest|more|less)\b"
    r"|which\b[^?.!]{0,60}\b(?:more|less|fewer|higher|lower)\s+than\b"
    r")",
    re.IGNORECASE,
)
_INTERROGATIVE_CLAUSE_RE = re.compile(
    r"\b(?:what|which|who|where|when|how|should|do|does|did|is|are|can|will|would)\b",
    re.IGNORECASE,
)
_MULTI_ASK_VERBS: frozenset[str] = frozenset(
    {
        "advise",
        "assess",
        "audit",
        "calculate",
        "check",
        "compare",
        "compute",
        "contact",
        "count",
        "discount",
        "evaluate",
        "explain",
        "fill",
        "find",
        "flag",
        "highlight",
        "identify",
        "list",
        "move",
        "notify",
        "order",
        "plan",
        "populate",
        "prioritise",
        "prioritize",
        "pull",
        "recommend",
        "remove",
        "reorder",
        "replace",
        "restock",
        "review",
        "schedule",
        "show",
        "summarise",
        "summarize",
        "transfer",
    }
)
_MULTI_ASK_VERB_RE = re.compile(
    r"\b(" + "|".join(sorted(_MULTI_ASK_VERBS)) + r")\b",
    re.IGNORECASE,
)

_FACT_OVERLAP_STOPWORDS: frozenset[str] = _STOPWORDS | frozenset(
    {
        "avg",
        "average",
        "count",
        "counts",
        "date",
        "dates",
        "day",
        "days",
        "earliest",
        "file",
        "files",
        "item",
        "items",
        "max",
        "maximum",
        "min",
        "minimum",
        "month",
        "months",
        "row",
        "rows",
        "sheet",
        "sheets",
        "table",
        "tables",
        "time",
        "times",
        "top",
        "total",
        "totals",
        "week",
        "weeks",
        "year",
        "years",
    }
)
_THRESHOLD_FACT_CUE_RE = re.compile(
    r"\b(?:reorder|threshold|low\s+stock|running\s+low|out\s+of\s+stock|zero\s+stock"
    r"|below\s+reorder|below\s+par|shortfall|restock|pull|flagged\s+for\s+reorder"
    r"|under\s+minimum|at\s+or\s+below)\b",
    re.IGNORECASE,
)
_DATE_FACT_CUE_RE = re.compile(
    r"\b(?:expir\w*|overdue|past\s+due|imminent|shelf|pull|clearance|valid\s+until"
    r"|due\s+date|expiring\s+soon)\b",
    re.IGNORECASE,
)
_VALUE_FACT_CUE_RE = re.compile(
    r"\b(?:stock\s+value|inventory\s+value|worth|payroll|budget|total\s+value)\b",
    re.IGNORECASE,
)
_QTY_HAND_CUE_RE = re.compile(
    r"\b(?:units?\s+on\s+hand|total\s+units?|on\s+hand)\b",
    re.IGNORECASE,
)
_STATUS_FACT_CUE_RE = re.compile(
    r"\b(?:status(?:es)?|active|inactive|on\s+leave|discontinued|flagged)\b",
    re.IGNORECASE,
)
_GROUP_FACT_CUE_RE = re.compile(
    r"\b(?:by|per|across|each)\s+(?:category|categories|department|departments|group|groups"
    r"|semester|semesters|region|regions|branch|branches|store|stores|clinic|clinics)\b"
    r"|\bbreakdown\b",
    re.IGNORECASE,
)
_CATEGORY_CUE_RE = re.compile(
    r"\b(?:categor(?:y|ies)|types?|groups?|kinds?|mix|breakdown|segments?)\b",
    re.IGNORECASE,
)
_ACTIVE_INACTIVE_CUE_RE = re.compile(
    r"\b(?:active|inactive|discontinued|enabled|disabled|flag|status\s+of\s+items?)\b",
    re.IGNORECASE,
)
_ROW_COUNT_CUE_RE = re.compile(
    r"\b(?:how\s+many\s+rows|total\s+rows|row\s+count|total\s+records|total\s+entries"
    r"|how\s+many\s+(?:records|entries))\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ColumnInfo:
    """Schema and inferred analytical roles for one table column."""

    column: str
    original_header: str
    sqltype: str
    roles: tuple[str, ...]
    distinct_values: tuple[str, ...] = ()
    sample_values: tuple[Any, ...] = ()
    date_min: str | None = None
    date_max: str | None = None


@dataclass(frozen=True)
class TableEntry:
    """Catalog entry describing one SQLite side table."""

    table_name: str
    file: str
    sheet: str
    row_count: int
    columns: tuple[ColumnInfo, ...]
    report_date: str | None = None
    roles: dict[str, tuple[str, ...]] = field(default_factory=dict)
    searchable_tokens: frozenset[str] = field(default_factory=frozenset)
    phrase_values: tuple[str, ...] = ()
    code_values: tuple[str, ...] = ()
    entity_phrases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Catalog:
    """Corpus-wide schema catalog used by Gate 0, router, and table selection."""

    tables: tuple[TableEntry, ...]
    file_names: tuple[str, ...] = ()
    report_date: str | None = None
    vocab_tokens: frozenset[str] = field(default_factory=frozenset)
    schema_tokens: frozenset[str] = field(default_factory=frozenset)
    entity_tokens: frozenset[str] = field(default_factory=frozenset)
    schema_freq: dict[str, int] = field(default_factory=dict)
    phrase_values: tuple[str, ...] = ()
    code_values: tuple[str, ...] = ()
    entity_phrases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Grounding:
    """Positive Gate 0 grounding result."""

    matched_tokens: tuple[str, ...]
    explicit_cue: bool
    matched_tables: tuple[str, ...]
    intent_kind: str


@dataclass(frozen=True)
class Fact:
    """One verified analytical fact extracted by a deterministic primitive."""

    kind: str
    text: str
    numbers: tuple[float, ...] = ()
    entities: tuple[str, ...] = ()
    relevance: float = 1.0
    magnitude: float | None = None
    role: str = ""


@dataclass(frozen=True)
class PrimitiveResult:
    """Structured output returned by a deterministic primitive."""

    primitive: str
    table_name: str
    file: str
    sheet: str
    report_date: str
    row_count: int
    facts: tuple[Fact, ...]
    metrics: dict[str, Any] = field(default_factory=dict)
    matched_tokens: tuple[str, ...] = ()
    dropped_facts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rendered:
    """Bounded spoken headline plus detail bullets before verification."""

    headline: str
    sections: tuple[str, ...]
    sources: tuple[str, ...]
    fact_numbers: tuple[float, ...] = ()
    fact_entities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Verified:
    """Output of the faithfulness and number-traceability gate."""

    accepted: bool
    headline: str
    sections: tuple[str, ...]
    dropped: tuple[str, ...]
    sources: tuple[str, ...]
    reason: str = ""

    def as_doc_result(self) -> DocResult:
        """Convert this verified result into a ``DocResult``."""
        if not self.accepted:
            return DocResult(
                "none",
                sources=list(self.sources),
                calls=0,
                faithfulness_dropped=list(self.dropped),
            )
        src_list = list(dict.fromkeys(self.sources))
        return DocResult(
            "accepted",
            spoken=self.headline,
            answer=self.headline,
            file=src_list[0] if src_list else None,
            sources=src_list,
            calls=0,
            analysis_verified=True,
            analysis_sections=list(self.sections),
            faithfulness_dropped=list(self.dropped),
        )


def _import_sheet_sql() -> Any | None:
    try:
        from voice_agent.rag import sheet_sql

        return sheet_sql
    except ImportError:
        return None


_NUMBER_WORD_UNITS: dict[str, int] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
_NUMBER_WORD_TEENS: dict[str, int] = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_NUMBER_WORD_TENS: dict[str, int] = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}


def _singular_stem(tok: str) -> str:
    if tok == "ids":
        return "id"
    if tok == "statuses":
        return "status"
    if len(tok) > 3 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith(("ches", "shes", "xes", "zes", "sses")):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is", "as", "os")):
        return tok[:-1]
    return tok


def _norm_name(text: str) -> str:
    """Normalise an entity/schema name across punctuation, number words, and plurals."""
    s = (text or "").casefold()
    s = re.sub(r"(?:'|’)s\b", "", s)
    s = re.sub(r"&|\band\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"([a-z])(\d)", r"\1 \2", s)
    s = re.sub(r"(\d)([a-z])", r"\1 \2", s)
    raw_tokens = s.split()
    out: list[str] = []
    i = 0
    n = len(raw_tokens)
    while i < n:
        tok = raw_tokens[i]
        if (
            tok in _NUMBER_WORD_TENS
            and i + 1 < n
            and raw_tokens[i + 1] in _NUMBER_WORD_UNITS
            and raw_tokens[i + 1] != "zero"
        ):
            out.append(str(_NUMBER_WORD_TENS[tok] + _NUMBER_WORD_UNITS[raw_tokens[i + 1]]))
            i += 2
            continue
        if tok in _NUMBER_WORD_UNITS:
            out.append(str(_NUMBER_WORD_UNITS[tok]))
        elif tok in _NUMBER_WORD_TEENS:
            out.append(str(_NUMBER_WORD_TEENS[tok]))
        elif tok in _NUMBER_WORD_TENS:
            out.append(str(_NUMBER_WORD_TENS[tok]))
        elif tok == "hundred":
            out.append("100")
        else:
            out.append(_singular_stem(tok))
        i += 1
    return " ".join(out)


def _extract_entity_phrases(text: str) -> tuple[str, ...]:
    """Extract contiguous multi-token entity phrases from a file/sheet name."""
    toks = _norm_name(text).split()
    if len(toks) < 2:
        return ()
    phrases: list[str] = []
    n = len(toks)
    i = 0
    while i < n:
        if toks[i].isdigit():
            j = i
            while j < n and toks[j].isdigit():
                j += 1
            if j - i >= 2:
                phrases.append(" ".join(toks[i:j]))
            i = j
            continue
        i += 1
    for i in range(n - 1):
        a, b = toks[i], toks[i + 1]
        if a in _STOPWORDS or b in _STOPWORDS:
            continue
        if a in _GENERIC_ENTITY_WORDS and b in _GENERIC_ENTITY_WORDS:
            continue
        if a.isalpha() and (b.isalpha() or b.isdigit()):
            phrases.append(f"{a} {b}")
    return tuple(dict.fromkeys(phrases))


def _name_match_tokens(name: str, question: str) -> set[str]:
    if not name or not question:
        return set()
    q_norm = _norm_name(question)
    q_padded = f" {q_norm} " if q_norm else ""
    hits = (_domain_tokens(name) & _domain_tokens(question)) - _GENERIC_ENTITY_WORDS
    for phrase in _extract_entity_phrases(name):
        if q_padded and f" {phrase} " in q_padded:
            hits.add(phrase)
    return hits


def _stem_variants(token: str) -> set[str]:
    t = token.lower().strip()
    if not t:
        return set()
    forms = {t, _singular_stem(t)}
    if len(t) > 3 and t.endswith("ies"):
        forms.add(t[:-3] + "y")
    elif len(t) > 3 and t.endswith("es"):
        forms.add(t[:-2])
        forms.add(t[:-1])
    elif len(t) > 2 and t.endswith("s") and not t.endswith("ss"):
        forms.add(t[:-1])
    if len(t) > 4 and t.endswith("ing"):
        forms.add(t[:-3])
        forms.add(t[:-3] + "e")
    if len(t) > 3 and t.endswith("ed"):
        forms.add(t[:-2])
        forms.add(t[:-1])
    return {f for f in forms if len(f) >= 2}


def _domain_tokens(text: str) -> set[str]:
    out: set[str] = set()
    for raw in _norm_name(text).split():
        if raw in _STOPWORDS or raw in _GENERIC_SCHEMA_WORDS or raw.isdigit():
            continue
        for v in _stem_variants(raw):
            if v not in _STOPWORDS and v not in _GENERIC_SCHEMA_WORDS:
                out.add(v)
    return out


def _content_stems(text: str, *, exclude: frozenset[str] = _FACT_OVERLAP_STOPWORDS) -> set[str]:
    out: set[str] = set()
    for raw in _norm_name(text).split():
        if raw in exclude or raw.isdigit():
            continue
        for v in _stem_variants(raw):
            if v not in exclude:
                out.add(v)
    return out


def _has_big_int_sample(samples: Sequence[Any]) -> bool:
    for val in samples:
        if isinstance(val, bool):
            continue
        if isinstance(val, int) and abs(val) >= 1_000_000_000:
            return True
        if isinstance(val, float) and val.is_integer() and abs(val) >= 1_000_000_000:
            return True
    return False


def _infer_column_roles(col: Mapping[str, Any]) -> tuple[str, ...]:
    cname = str(col.get("column") or "")
    orig = str(col.get("original_header") or cname)
    sqltype = str(col.get("sqltype") or "TEXT").upper()
    distinct = col.get("distinct_values") or ()
    samples = col.get("sample_values") or ()
    label = f"{cname.replace('_', ' ')} {orig}".strip()

    roles: list[str] = []
    if sqltype == "DATE" or _DATE_ROLE_RE.search(label):
        roles.append("date")

    is_numeric = sqltype in ("INTEGER", "REAL", "NUMERIC", "FLOAT", "INT")
    if is_numeric:
        is_id_like = bool(_IDENTIFIER_COL_RE.search(label)) or (
            isinstance(samples, Sequence)
            and not isinstance(samples, (str, bytes))
            and _has_big_int_sample(samples)
        )
        if is_id_like:
            roles.append("key")
        elif _THRESHOLD_ROLE_RE.search(label):
            roles.append("threshold")
        elif _PRICE_ROLE_RE.search(label):
            roles.append("price")
        elif _EXPLICIT_COST_VALUE_RE.search(label):
            roles.append("cost")
        elif (
            _QUANTITY_ROLE_RE.search(label)
            or sqltype == "INTEGER"
            and not _NON_NAME_INT_COL_RE.search(label)
        ):
            roles.append("quantity")
        elif _TOTAL_COST_FALLBACK_RE.search(label):
            roles.append("cost")

    if sqltype == "TEXT":
        distinct_list = [str(v) for v in distinct if v is not None and str(v).strip()]
        has_status_vals = any(_STATUS_VAL_HINT_RE.search(v) for v in distinct_list)
        if _STATUS_ROLE_RE.search(label) or (distinct_list and has_status_vals):
            roles.append("status")
        if _KEY_ROLE_RE.search(label):
            roles.append("key")
        if (
            distinct_list
            and 2 <= len(distinct_list) <= 20
            and "status" not in roles
            and (_GROUP_ROLE_RE.search(label) or "key" not in roles)
        ) or (_GROUP_ROLE_RE.search(label) and "group" not in roles):
            roles.append("group")
        if (
            not roles
            and not distinct_list
            and any(isinstance(v, str) and v.strip() for v in samples)
        ):
            roles.append("key")

    return tuple(dict.fromkeys(roles))


def _extract_qualified_values(raw_values: Sequence[Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Extract multi-word phrases and code-like values (letter+digit) from categorical values."""
    phrases: list[str] = []
    codes: list[str] = []
    for raw in raw_values:
        if not isinstance(raw, str):
            continue
        cleaned = " ".join(raw.strip().split())
        if not cleaned or _ISO_DATE_RE.match(cleaned):
            continue
        low = cleaned.lower()
        if " " in low:
            words = re.findall(r"[a-z0-9]+", low)
            non_stop = [w for w in words if w not in _STOPWORDS]
            has_letter = any(re.search(r"[a-z]", w) for w in words)
            has_code_word = any(re.search(r"[a-z]", w) and re.search(r"\d", w) for w in words)
            if (
                len(words) >= 2
                and has_letter
                and len(low) >= 5
                and (len(non_stop) >= 2 or has_code_word)
            ):
                phrases.append(low)
        elif re.search(r"[A-Za-z]", cleaned) and re.search(r"\d", cleaned) and len(cleaned) >= 2:
            codes.append(low)
    return tuple(dict.fromkeys(phrases)), tuple(dict.fromkeys(codes))


def _match_qualified_values(
    question: str,
    phrases: Sequence[str],
    codes: Sequence[str],
) -> list[str]:
    q_raw = " ".join((question or "").lower().split())
    if not q_raw:
        return []
    q_norm = _norm_name(question)
    q_padded = f" {q_norm} " if q_norm else ""
    hits: list[str] = []
    for phrase in phrases:
        if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", q_raw):
            hits.append(phrase)
        else:
            p_norm = _norm_name(phrase)
            if p_norm and q_padded and f" {p_norm} " in q_padded:
                hits.append(phrase)
    for code in codes:
        if re.search(rf"(?<!\w){re.escape(code)}(?!\w)", q_raw):
            hits.append(code)
        else:
            c_norm = _norm_name(code)
            if c_norm and q_padded and f" {c_norm} " in q_padded:
                hits.append(code)
    return list(dict.fromkeys(hits))


def _card_to_table_entry(card: Mapping[str, Any]) -> TableEntry:
    tname = str(card.get("table_name") or "")
    file_rel = str(card.get("rel_key") or card.get("file") or "")
    sheet = str(card.get("sheet_name") or card.get("sheet") or "")
    row_count = int(card.get("row_count") or 0)
    report_date = str(card["report_date"]) if card.get("report_date") else None

    cols: list[ColumnInfo] = []
    role_map: dict[str, list[str]] = {}
    schema_toks: set[str] = set()
    raw_cat_values: list[Any] = []

    file_stem = Path(file_rel).stem if file_rel else ""
    human_tname = tname.removeprefix("t_").replace("__", " ").replace("_", " ")
    entity_phrases: list[str] = []
    for source_txt in (file_stem, sheet, human_tname):
        schema_toks.update(_domain_tokens(source_txt))
    for name_part in (file_stem, sheet):
        entity_phrases.extend(_extract_entity_phrases(name_part))

    for raw_col in card.get("columns") or ():
        if not isinstance(raw_col, Mapping):
            continue
        cname = str(raw_col.get("column") or "")
        orig = str(raw_col.get("original_header") or cname)
        sqltype = str(raw_col.get("sqltype") or "TEXT").upper()
        distinct_raw = raw_col.get("distinct_values")
        distinct_vals = (
            tuple(str(v) for v in distinct_raw if v is not None and str(v).strip())
            if isinstance(distinct_raw, Sequence) and not isinstance(distinct_raw, (str, bytes))
            else ()
        )
        sample_raw = raw_col.get("sample_values") or ()
        sample_vals = (
            tuple(sample_raw)
            if isinstance(sample_raw, Sequence) and not isinstance(sample_raw, (str, bytes))
            else ()
        )
        roles = _infer_column_roles(raw_col)
        cols.append(
            ColumnInfo(
                column=cname,
                original_header=orig,
                sqltype=sqltype,
                roles=roles,
                distinct_values=distinct_vals,
                sample_values=sample_vals,
                date_min=str(raw_col["date_min"]) if raw_col.get("date_min") else None,
                date_max=str(raw_col["date_max"]) if raw_col.get("date_max") else None,
            )
        )
        for r in roles:
            role_map.setdefault(r, []).append(cname)
        schema_toks.update(_domain_tokens(cname.replace("_", " ")))
        schema_toks.update(_domain_tokens(orig))
        if sqltype == "TEXT":
            raw_cat_values.extend(distinct_vals)
            raw_cat_values.extend(sv for sv in sample_vals if isinstance(sv, str))

    phrase_vals, code_vals = _extract_qualified_values(raw_cat_values)
    return TableEntry(
        table_name=tname,
        file=file_rel,
        sheet=sheet,
        row_count=row_count,
        columns=tuple(cols),
        report_date=report_date,
        roles={k: tuple(v) for k, v in role_map.items()},
        searchable_tokens=frozenset(schema_toks),
        phrase_values=phrase_vals,
        code_values=code_vals,
        entity_phrases=tuple(dict.fromkeys(entity_phrases)),
    )


def _load_sheet_cards_any(sheets_db: Path | str) -> list[dict[str, Any]]:
    mod = _import_sheet_sql()
    if mod is not None:
        return list(mod.load_sheet_cards(sheets_db))
    from voice_pipeline import doc_loop

    return doc_loop.load_sheet_cards(sheets_db)


def corpus_catalog(
    cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None = None,
    sheets_db: Path | str | None = None,
    *,
    file_names: Sequence[str] = (),
) -> Catalog:
    """Build a schema and vocabulary catalog from sheet cards and optional file cards."""
    sheet_cards: list[Mapping[str, Any]] = []
    extra_file_cards: list[tuple[str, Mapping[str, Any]]] = []

    if sheets_db is not None and Path(sheets_db).is_file():
        sheet_cards.extend(_load_sheet_cards_any(sheets_db))

    if isinstance(cards, Mapping):
        for rel_key, cdict in cards.items():
            if isinstance(cdict, Mapping):
                extra_file_cards.append((str(rel_key), cdict))
    elif isinstance(cards, Sequence) and not isinstance(cards, (str, bytes)):
        for item in cards:
            if not isinstance(item, Mapping):
                continue
            if item.get("table_name") and "columns" in item and not sheets_db:
                sheet_cards.append(item)
            elif not (item.get("table_name") and "columns" in item):
                rk = str(item.get("rel_key") or item.get("file") or "")
                extra_file_cards.append((rk, item))

    entries = tuple(_card_to_table_entry(c) for c in sheet_cards if c.get("table_name"))
    schema_toks: set[str] = set()
    entity_toks: set[str] = set()
    schema_freq: dict[str, int] = {}
    all_phrases: list[str] = []
    all_codes: list[str] = []
    all_entity_phrases: list[str] = []
    fnames: list[str] = list(file_names)
    seen_table_files: set[str] = set()

    def _bump_unit(unit_tokens: set[str]) -> None:
        for tok in unit_tokens:
            schema_freq[tok] = schema_freq.get(tok, 0) + 1
            schema_toks.add(tok)

    report_date: str | None = None
    for entry in entries:
        if entry.file:
            seen_table_files.add(entry.file)
            if entry.file not in fnames:
                fnames.append(entry.file)
        if report_date is None and entry.report_date:
            report_date = entry.report_date

        file_stem = Path(entry.file).stem if entry.file else ""
        human_tname = entry.table_name.removeprefix("t_").replace("__", " ").replace("_", " ")
        tbl_unit = (
            _domain_tokens(file_stem) | _domain_tokens(entry.sheet) | _domain_tokens(human_tname)
        )
        _bump_unit(tbl_unit)

        for col in entry.columns:
            col_unit = _domain_tokens(col.column.replace("_", " ")) | _domain_tokens(
                col.original_header
            )
            _bump_unit(col_unit)
            for dv in col.distinct_values:
                entity_toks.update(_domain_tokens(dv))
            for sv in col.sample_values:
                if isinstance(sv, str):
                    entity_toks.update(_domain_tokens(sv))

        all_phrases.extend(entry.phrase_values)
        all_codes.extend(entry.code_values)
        all_entity_phrases.extend(entry.entity_phrases)

    for rk, _cdict in extra_file_cards:
        if rk and rk not in fnames:
            fnames.append(rk)
        if rk and rk not in seen_table_files:
            _bump_unit(_domain_tokens(Path(rk).stem))
            seen_table_files.add(rk)

    for fn in fnames:
        if fn and fn not in seen_table_files:
            _bump_unit(_domain_tokens(Path(fn).stem))
            seen_table_files.add(fn)

    frozen_schema = frozenset(schema_toks)
    return Catalog(
        tables=entries,
        file_names=tuple(dict.fromkeys(f for f in fnames if f)),
        report_date=report_date,
        vocab_tokens=frozen_schema,
        schema_tokens=frozen_schema,
        entity_tokens=frozenset(entity_toks),
        schema_freq=schema_freq,
        phrase_values=tuple(dict.fromkeys(all_phrases)),
        code_values=tuple(dict.fromkeys(all_codes)),
        entity_phrases=tuple(dict.fromkeys(all_entity_phrases)),
    )


def _match_entity_phrases(question: str, phrases: Sequence[str]) -> list[str]:
    q_norm = _norm_name(question)
    if not q_norm or not phrases:
        return []
    q_padded = f" {q_norm} "
    return [p for p in dict.fromkeys(phrases) if f" {p} " in q_padded]


def _table_query_overlap(entry: TableEntry, q_tokens: set[str], question: str = "") -> list[str]:
    effective_q = q_tokens - _GENERIC_ENTITY_WORDS
    hits = list(effective_q & entry.searchable_tokens) if effective_q else []
    if question:
        hits.extend(_match_qualified_values(question, entry.phrase_values, entry.code_values))
        hits.extend(_match_entity_phrases(question, entry.entity_phrases))
    return sorted(set(hits))


def _file_stem_name(entry: TableEntry) -> str:
    if entry.file:
        return Path(entry.file).stem
    return entry.table_name.removeprefix("t_").split("__")[0]


def _filter_non_dominated(
    entries: Sequence[TableEntry],
    hits_map: dict[str, set[str]],
) -> list[TableEntry]:
    non_empty = [hits_map[e.table_name] for e in entries if hits_map[e.table_name]]
    if not non_empty:
        return list(entries)
    kept = [
        e
        for e in entries
        if not any(hits_map[e.table_name] < other_hits for other_hits in non_empty)
    ]
    return kept or list(entries)


def _scope_tables(catalog: Catalog, question: str) -> list[TableEntry]:
    """Restrict tables to explicitly named file/sheet entities unless a collective cue appears."""
    tables = list(catalog.tables)
    if len(tables) <= 1 or _COLLECTIVE_CUE_RE.search(question or ""):
        return tables
    file_hits = {e.table_name: _name_match_tokens(_file_stem_name(e), question) for e in tables}
    after_file = _filter_non_dominated(tables, file_hits)
    sheet_hits = {e.table_name: _name_match_tokens(e.sheet, question) for e in after_file}
    return _filter_non_dominated(after_file, sheet_hits)


def rank_tables(catalog: Catalog, question: str) -> list[TableEntry]:
    """Rank tables by (query-token overlap descending, row_count descending).

    Never selects tables alphabetically: alphabetical name is only a final stability
    tiebreaker when overlap and row count are identical.
    """
    q_tokens = _domain_tokens(question)
    scored: list[tuple[int, int, str, TableEntry]] = []
    for entry in catalog.tables:
        hits = _table_query_overlap(entry, q_tokens, question)
        scored.append((len(hits), entry.row_count, entry.table_name, entry))
    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [item[3] for item in scored]


def grounded(
    question: str,
    catalog: Catalog,
    intent: Mapping[str, Any] | None = None,
) -> Grounding | None:
    """Gate 0: return ``Grounding`` only when the question is non-general and grounded.

    Declines (``None``) when:
    - a closed device/assistant command matches, ``non_document_intent`` fires, or it is a
      bare single-item price lookup (``how much does a ... cost``);
    - intent is ``chitchat`` or a general-assistant intent kind;
    - neither an explicit document/collective cue, nor strong schema grounding (>= 2 distinct
      schema matches, or 1 rare non-everyday schema token appearing in <= 2 catalog
      names/headers), nor a multi-word or code-like categorical value matches.
    """
    q = str(question or "").strip()
    if (
        not q
        or _DEVICE_ASSISTANT_COMMAND_RE.search(q)
        or non_document_intent(q)
        or _SINGLE_COST_LOOKUP_RE.search(q)
    ):
        return None

    resolved_intent = intent if intent is not None else parse_intent(q, list(catalog.file_names))
    kind = str(resolved_intent.get("kind") or "single_fact").lower()
    if kind in _GENERAL_INTENT_KINDS:
        return None

    q_tokens = _domain_tokens(q)
    schema_matches = sorted((q_tokens - _GENERIC_ENTITY_WORDS) & catalog.schema_tokens)
    value_matches = _match_qualified_values(q, catalog.phrase_values, catalog.code_values)
    entity_phrase_matches = _match_entity_phrases(q, catalog.entity_phrases)
    explicit_cue = _EXPLICIT_DOC_CUE_RE.search(q) is not None

    rare_schema_matches = [
        tok
        for tok in schema_matches
        if catalog.schema_freq.get(tok, 0) <= 2 and tok not in _EVERYDAY_COMMON_WORDS
    ]
    strong_grounding = (
        explicit_cue
        or len(schema_matches) >= 2
        or bool(rare_schema_matches)
        or bool(value_matches)
        or bool(entity_phrase_matches)
    )
    if not strong_grounding:
        return None

    matched_tokens = tuple(dict.fromkeys([*schema_matches, *value_matches, *entity_phrase_matches]))
    matched_tables = tuple(
        t.table_name for t in rank_tables(catalog, q) if _table_query_overlap(t, q_tokens, q)
    )
    return Grounding(
        matched_tokens=matched_tokens,
        explicit_cue=explicit_cue,
        matched_tables=matched_tables,
        intent_kind=kind,
    )


def route(question: str, grounding: Grounding | None) -> str | None:
    """Deterministic 7-class router over grounded questions.

    Classes: ``rollup``, ``compare``, ``graph``, ``conflict``, ``plan``, ``web``,
    ``transform``. Returns ``None`` when ``grounding`` is ``None`` or no analytical
    cue matches.
    """
    if grounding is None:
        return None
    q = str(question or "").strip()
    if not q:
        return None

    if _TRANSFORM_CUE_RE.search(q):
        return "transform"
    if _GRAPH_CUE_RE.search(q):
        return "graph"
    if _CONFLICT_CUE_RE.search(q):
        return "conflict"
    if _WEB_STRONG_CUE_RE.search(q) or (
        _WEB_FRESH_CUE_RE.search(q) and not _LOCAL_INVENTORY_NOUN_RE.search(q)
    ):
        return "web"
    if _COMPARE_CUE_RE.search(q):
        return "compare"
    if _PLAN_CUE_RE.search(q):
        return "plan"
    if _ROLLUP_CUE_RE.search(q) or _HOW_MUCH_AGG_RE.search(q):
        return "rollup"
    return None


def _has_multiple_asks(q: str) -> bool:
    clause_sep = (
        r"[?;]+|\.\s+|(?:,\s*|\s+)(?:and|or)\s+"
        r"(?=(?:what|which|who|where|when|how|should|can|do|does|is|are)\b)"
    )
    clauses = [
        c.strip() for c in re.split(clause_sep, q, flags=re.IGNORECASE) if len(c.strip()) >= 6
    ]
    if sum(1 for c in clauses if _INTERROGATIVE_CLAUSE_RE.search(c)) >= 2:
        return True
    if "," in q or re.search(r"\b(?:and|or)\b", q, re.IGNORECASE):
        distinct_verbs = {m.group(1).lower() for m in _MULTI_ASK_VERB_RE.finditer(q)}
        if len(distinct_verbs) >= 2:
            return True
    return False


def is_open_ended(question: str) -> bool:
    """Return True only for genuinely open-ended asks eligible for pre-lane V2 analysis.

    Single-fact and single-aggregate questions return False so the normal lane runs first
    and V2 only serves as a fallback after a miss.
    """
    q = " ".join((question or "").strip().split())
    if not q:
        return False
    has_plan_cue = _OPEN_ENDED_PLAN_RE.search(q) is not None
    has_analysis_cue = _OPEN_ENDED_ANALYSIS_RE.search(q) is not None
    has_multi_ask = _has_multiple_asks(q)
    if _SINGLE_ASK_PREFIX_RE.search(q) and not (has_plan_cue or has_analysis_cue or has_multi_ask):
        return False
    return has_plan_cue or has_analysis_cue or has_multi_ask


def _table_label(file_rel: str, sheet: str, table_name: str = "") -> str:
    stem = Path(file_rel).stem.strip() if file_rel else ""
    sheet_clean = (sheet or "").strip()
    if stem and sheet_clean:
        return f"{stem} / {sheet_clean}"
    return stem or sheet_clean or table_name


def _result_label(res: PrimitiveResult) -> str:
    return _table_label(res.file, res.sheet, res.table_name)


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _run_sql(
    db: Path | str,
    sql: str,
    *,
    max_rows: int = DEFAULT_SQL_MAX_ROWS,
    timeout_s: float = DEFAULT_SQL_TIMEOUT_S,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    mod = _import_sheet_sql()
    if mod is not None:
        res = mod.run_readonly_sql(db, sql, max_rows=max_rows, timeout_s=timeout_s)
        return list(res.columns), list(res.rows)

    from voice_pipeline import doc_loop

    cleaned = doc_loop.validate_readonly_sql(sql)
    doc_loop._require_table_read(cleaned)
    p = Path(db)
    conn = sqlite3.connect(f"{p.as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    deadline = time.monotonic() + max(0.05, float(timeout_s))
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        cur = conn.execute(cleaned)
        cols = [str(d[0]) for d in (cur.description or ())]
        rows = [tuple(r) for r in cur.fetchmany(max_rows)]
        return cols, rows
    finally:
        conn.set_progress_handler(None, 0)
        conn.close()


def _fmt_num(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val)):,}"
    return f"{val:,.2f}".rstrip("0").rstrip(".")


def _ensure_table_entry(table_card: TableEntry | Mapping[str, Any]) -> TableEntry:
    if isinstance(table_card, TableEntry):
        return table_card
    return _card_to_table_entry(table_card)


def _pick_name_column(entry: TableEntry) -> ColumnInfo | None:
    key_cols = [c for c in entry.columns if "key" in c.roles]
    for col in key_cols:
        label = f"{col.column.replace('_', ' ')} {col.original_header}"
        if _NAME_KEY_PREF_RE.search(label):
            return col
    if key_cols:
        return key_cols[0]
    text_cols = [c for c in entry.columns if c.sqltype == "TEXT" and "date" not in c.roles]
    return text_cols[0] if text_cols else None


def _pick_date_column(entry: TableEntry) -> ColumnInfo | None:
    date_cols = [c for c in entry.columns if "date" in c.roles]
    if not date_cols:
        return None
    for col in date_cols:
        label = f"{col.column.replace('_', ' ')} {col.original_header}"
        if _EXPIRY_DATE_HINT_RE.search(label):
            return col
    return date_cols[0]


def _resolve_report_date(report_date: str | dt.date | None, entry: TableEntry) -> dt.date:
    if isinstance(report_date, dt.date):
        return report_date
    raw = str(report_date or entry.report_date or "").strip()
    if raw:
        return dt.date.fromisoformat(raw[:10])
    return dt.date.today()


def _parse_iso_date_val(raw: Any) -> dt.date | None:
    if raw is None:
        return None
    txt = str(raw).strip()
    if len(txt) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", txt):
        with contextlib.suppress(ValueError):
            return dt.date.fromisoformat(txt[:10])
    mod = _import_sheet_sql()
    if mod is not None:
        parsed = mod.parse_date_text(txt)
        if parsed:
            with contextlib.suppress(ValueError):
                return dt.date.fromisoformat(parsed)
    return None


def _has_any_cue(q_low: str, cues: tuple[str, ...]) -> bool:
    return any(c in q_low for c in cues)


def _pick_threshold_qty_column(qty_cols: Sequence[ColumnInfo]) -> ColumnInfo | None:
    if not qty_cols:
        return None
    if len(qty_cols) == 1:
        return qty_cols[0]

    scored: list[tuple[int, ColumnInfo]] = []
    for col in qty_cols:
        label = f"{col.column.replace('_', ' ')} {col.original_header}".lower()
        if _PARTIAL_QTY_RE.search(label):
            score = 0
        elif _PREFERRED_ON_HAND_QTY_RE.search(label):
            score = 2
        else:
            score = 1
        scored.append((score, col))

    best_score = max(s for s, _ in scored)
    if best_score == 0:
        return None
    winners = [col for s, col in scored if s == best_score]
    return winners[0] if len(winners) == 1 else None


def _is_identifier_measure_col(db: Path | str, q_tbl: str, col: ColumnInfo) -> bool:
    label = f"{col.column.replace('_', ' ')} {col.original_header}".strip()
    if _IDENTIFIER_COL_RE.search(label):
        return True
    if (
        isinstance(col.sample_values, Sequence)
        and not isinstance(col.sample_values, (str, bytes))
        and _has_big_int_sample(col.sample_values)
    ):
        return True
    qc = _quote_ident(col.column)
    _, meta_rows = _run_sql(
        db,
        f"SELECT COUNT({qc}), COUNT(DISTINCT {qc}), "
        f"SUM(CASE WHEN ABS({qc}) >= 1000000000 AND {qc} = CAST({qc} AS INTEGER) "
        f"THEN 1 ELSE 0 END) FROM {q_tbl} WHERE {qc} IS NOT NULL",
    )
    if not meta_rows or not meta_rows[0][0]:
        return True
    cnt = int(meta_rows[0][0] or 0)
    distinct_cnt = int(meta_rows[0][1] or 0)
    big_int_cnt = int(meta_rows[0][2] or 0)
    if big_int_cnt > 0:
        return True
    return bool(not _EXPLICIT_MEASURE_RE.search(label) and cnt >= 3 and distinct_cnt == cnt)


def table_rollup(
    db: Path | str,
    table_card: TableEntry | Mapping[str, Any],
    question: str,
    report_date: str | dt.date | None,
    top_k: int = 5,
) -> PrimitiveResult:
    """Compute exact single-table rollups via read-only SQLite queries.

    Computes row counts, numeric aggregates (SUM/AVG/MIN/MAX excluding identifiers),
    threshold alerts (on-hand total ``qty <= threshold`` including zero-stock counts
    and first-K names), categorical status counts (excluding broken text expiry-status
    columns when a date column exists, and cross-checking zero-threshold against
    positive reorder/low-stock status counts), and ISO date-window buckets against
    ``report_date``.
    """
    entry = _ensure_table_entry(table_card)
    rep_date = _resolve_report_date(report_date, entry)
    rep_iso = rep_date.isoformat()
    q_low = (question or "").lower()
    q_tokens = _domain_tokens(question)
    matched = tuple(_table_query_overlap(entry, q_tokens, question))

    q_tbl = _quote_ident(entry.table_name)
    sheet_label = entry.sheet or entry.table_name
    table_label = _table_label(entry.file, sheet_label, entry.table_name)
    facts: list[Fact] = []
    dropped_facts: list[str] = []
    metrics: dict[str, Any] = {}
    lim = max(1, int(top_k))

    # 1. Total rows
    _, cnt_rows = _run_sql(db, f"SELECT COUNT(*) FROM {q_tbl}")
    total_rows = int(cnt_rows[0][0]) if cnt_rows and cnt_rows[0][0] is not None else 0
    metrics["row_count"] = total_rows
    count_rel = 2.0 if _has_any_cue(q_low, ("how many", "count", "total", "rows")) else 0.8
    facts.append(
        Fact(
            kind="row_count",
            text=f"{table_label} has {total_rows} rows",
            numbers=(float(total_rows),),
            entities=(table_label,),
            relevance=count_rel,
            magnitude=float(total_rows),
        )
    )

    name_col = _pick_name_column(entry)
    qty_cols = [c for c in entry.columns if "quantity" in c.roles]
    thr_cols = [c for c in entry.columns if "threshold" in c.roles]
    val_cols = [
        c for c in entry.columns if any(r in ("quantity", "cost", "price") for r in c.roles)
    ]

    # 2. SUM/AVG/MIN/MAX for quantity/price/cost columns (never identifier columns)
    num_stats: dict[str, dict[str, float]] = {}
    want_val = _has_any_cue(
        q_low,
        (
            "total",
            "sum",
            "average",
            "mean",
            "value",
            "cost",
            "price",
            "worth",
            "payroll",
            "budget",
            "how much",
        ),
    )
    summarized = 0
    for col in val_cols:
        if summarized >= 4:
            break
        if _is_identifier_measure_col(db, q_tbl, col):
            continue
        qc = _quote_ident(col.column)
        _, agg_rows = _run_sql(
            db,
            f"SELECT SUM({qc}), AVG({qc}), MIN({qc}), MAX({qc}), COUNT({qc}) FROM {q_tbl}",
        )
        if not agg_rows or not agg_rows[0][4]:
            continue
        summarized += 1
        s_val = float(agg_rows[0][0] or 0.0)
        a_val = float(agg_rows[0][1] or 0.0)
        mn_val = float(agg_rows[0][2] or 0.0)
        mx_val = float(agg_rows[0][3] or 0.0)
        num_stats[col.column] = {
            "sum": s_val,
            "avg": a_val,
            "min": mn_val,
            "max": mx_val,
        }
        col_toks = _domain_tokens(col.original_header) | _domain_tokens(
            col.column.replace("_", " ")
        )
        rel = 2.6 if (want_val or (q_tokens & col_toks)) else 1.0
        primary_role = next((r for r in col.roles if r in ("cost", "price", "quantity")), "")
        facts.append(
            Fact(
                kind="numeric_summary",
                text=(
                    f"{col.original_header}: total {_fmt_num(s_val)}, "
                    f"avg {_fmt_num(a_val)}, min {_fmt_num(mn_val)}, max {_fmt_num(mx_val)}"
                ),
                numbers=(s_val, a_val, mn_val, mx_val),
                entities=(col.original_header,),
                relevance=rel,
                magnitude=abs(s_val),
                role=primary_role,
            )
        )
    if num_stats:
        metrics["numeric"] = num_stats

    # 3. Threshold check (prefer on-hand total qty column; skip if ambiguous; cross-check later)
    thr_fact_candidate: Fact | None = None
    thr_count_val = 0
    chosen_qty_col = _pick_threshold_qty_column(qty_cols)
    if chosen_qty_col is not None and thr_cols:
        qty_col = chosen_qty_col
        thr_col = thr_cols[0]
        qq = _quote_ident(qty_col.column)
        qt = _quote_ident(thr_col.column)
        _, thr_cnt_rows = _run_sql(
            db,
            f"SELECT COUNT(*), SUM(CASE WHEN {qq} = 0 THEN 1 ELSE 0 END) "
            f"FROM {q_tbl} WHERE {qq} IS NOT NULL AND {qt} IS NOT NULL AND {qq} <= {qt}",
        )
        thr_count_val = int(thr_cnt_rows[0][0] or 0) if thr_cnt_rows else 0
        zero_in_thr = int(thr_cnt_rows[0][1] or 0) if thr_cnt_rows else 0
        _, zero_all_rows = _run_sql(db, f"SELECT COUNT(*) FROM {q_tbl} WHERE {qq} = 0")
        zero_count = int(zero_all_rows[0][0] or 0) if zero_all_rows else zero_in_thr

        sel_name = _quote_ident(name_col.column) if name_col is not None else qq
        _, thr_items_rows = _run_sql(
            db,
            f"SELECT {sel_name}, {qq}, {qt} FROM {q_tbl} "
            f"WHERE {qq} IS NOT NULL AND {qt} IS NOT NULL AND {qq} <= {qt} "
            f"ORDER BY {qq} ASC, ({qq} - {qt}) ASC, {sel_name} ASC LIMIT {lim}",
        )
        item_names = [str(r[0]) for r in thr_items_rows if r[0] is not None and str(r[0]).strip()]
        item_nums: list[float] = [float(thr_count_val), float(zero_count)]
        for r in thr_items_rows:
            if r[1] is not None:
                item_nums.append(float(r[1]))
            if r[2] is not None:
                item_nums.append(float(r[2]))

        metrics["threshold"] = {
            "count": thr_count_val,
            "zero_count": zero_count,
            "items": item_names,
            "qty_column": qty_col.column,
            "threshold_column": thr_col.column,
        }
        want_thr = _has_any_cue(
            q_low,
            ("reorder", "threshold", "low", "out of stock", "zero", "shortfall", "pull", "stock"),
        )
        names_str = f": {', '.join(item_names)}" if item_names else ""
        zero_str = f" ({zero_count} at zero stock)" if zero_count > 0 else ""
        thr_fact_candidate = Fact(
            kind="threshold",
            text=(
                f"{thr_count_val} items with {qty_col.original_header} at or below "
                f"{thr_col.original_header}{zero_str}{names_str}"
            ),
            numbers=tuple(item_nums),
            entities=tuple([*item_names, qty_col.original_header, thr_col.original_header]),
            relevance=3.0 if want_thr else 1.8,
            magnitude=float(thr_count_val),
            role="threshold",
        )
    elif chosen_qty_col is not None:
        qty_col = chosen_qty_col
        qq = _quote_ident(qty_col.column)
        _, zero_rows = _run_sql(db, f"SELECT COUNT(*) FROM {q_tbl} WHERE {qq} = 0")
        zero_count = int(zero_rows[0][0] or 0) if zero_rows else 0
        metrics["zero_stock_count"] = zero_count
        if zero_count > 0 and name_col is not None:
            qn = _quote_ident(name_col.column)
            _, z_items = _run_sql(
                db,
                f"SELECT {qn} FROM {q_tbl} WHERE {qq} = 0 ORDER BY {qn} ASC LIMIT {lim}",
            )
            z_names = [str(r[0]) for r in z_items if r[0] is not None and str(r[0]).strip()]
            facts.append(
                Fact(
                    kind="zero_stock",
                    text=(
                        f"{zero_count} items at zero {qty_col.original_header}: "
                        f"{', '.join(z_names)}"
                    ),
                    numbers=(float(zero_count),),
                    entities=tuple([*z_names, qty_col.original_header]),
                    relevance=2.5,
                    magnitude=float(zero_count),
                    role="threshold",
                )
            )

    # 4. Date-window buckets computed ONLY by ISO arithmetic against report_date
    date_col = _pick_date_column(entry)
    if date_col is not None:
        qd = _quote_ident(date_col.column)
        d7_iso = (rep_date + dt.timedelta(days=7)).isoformat()
        d8_iso = (rep_date + dt.timedelta(days=8)).isoformat()
        d30_iso = (rep_date + dt.timedelta(days=30)).isoformat()
        iso_expr = f"substr({qd}, 1, 10)"
        _, win_rows = _run_sql(
            db,
            f"SELECT "
            f"SUM(CASE WHEN {iso_expr} < '{rep_iso}' THEN 1 ELSE 0 END), "
            f"SUM(CASE WHEN {iso_expr} >= '{rep_iso}' AND {iso_expr} <= '{d7_iso}' "
            f"THEN 1 ELSE 0 END), "
            f"SUM(CASE WHEN {iso_expr} >= '{d8_iso}' AND {iso_expr} <= '{d30_iso}' "
            f"THEN 1 ELSE 0 END), "
            f"COUNT(*) "
            f"FROM {q_tbl} WHERE {qd} IS NOT NULL AND {iso_expr} LIKE '____-__-__'",
        )
        iso_matched = int(win_rows[0][3] or 0) if win_rows else 0
        if iso_matched > 0:
            past_due = int(win_rows[0][0] or 0)
            imminent = int(win_rows[0][1] or 0)
            soon = int(win_rows[0][2] or 0)
        else:
            _, raw_dates = _run_sql(
                db,
                f"SELECT {qd} FROM {q_tbl} WHERE {qd} IS NOT NULL",
                max_rows=5000,
            )
            past_due = 0
            imminent = 0
            soon = 0
            for (raw_val,) in raw_dates:
                parsed_d = _parse_iso_date_val(raw_val)
                if parsed_d is None:
                    continue
                delta = (parsed_d - rep_date).days
                if delta < 0:
                    past_due += 1
                elif delta <= 7:
                    imminent += 1
                elif delta <= 30:
                    soon += 1

        metrics["date_windows"] = {
            "column": date_col.column,
            "report_date": rep_iso,
            "past_due": past_due,
            "imminent_7d": imminent,
            "soon_30d": soon,
        }
        want_date = _has_any_cue(
            q_low,
            ("expir", "overdue", "past due", "due", "pull", "imminent", "week", "soon", "date"),
        )
        facts.append(
            Fact(
                kind="date_windows",
                text=(
                    f"{date_col.original_header} as of {rep_iso}: "
                    f"{past_due} past due, {imminent} within 7 days, {soon} in 8 to 30 days"
                ),
                numbers=(float(past_due), float(imminent), float(soon), 7.0, 8.0, 30.0),
                entities=(date_col.original_header, rep_iso),
                relevance=3.1 if want_date else 1.7,
                magnitude=float(past_due + imminent + soon),
                role="date",
            )
        )

        if name_col is not None:
            qn = _quote_ident(name_col.column)
            _, exp_rows = _run_sql(
                db,
                f"SELECT {qn}, {iso_expr} FROM {q_tbl} "
                f"WHERE {qd} IS NOT NULL AND {iso_expr} LIKE '____-__-__' "
                f"ORDER BY {iso_expr} ASC, {qn} ASC LIMIT {lim}",
            )
            if exp_rows:
                urg_names = [str(r[0]) for r in exp_rows if r[0] is not None and str(r[0]).strip()]
                urg_dates = [str(r[1]) for r in exp_rows if r[1] is not None]
                metrics["earliest_dates"] = [
                    {"item": str(r[0]), "date": str(r[1])} for r in exp_rows
                ]
                facts.append(
                    Fact(
                        kind="urgent_dates",
                        text=(
                            f"Earliest {date_col.original_header} items: "
                            + ", ".join(f"{r[0]} ({r[1]})" for r in exp_rows)
                        ),
                        entities=tuple([*urg_names, *urg_dates, date_col.original_header]),
                        relevance=2.6 if want_date else 1.3,
                        magnitude=float(len(urg_names)),
                        role="date",
                    )
                )

    # 5. Status roll-up (never trust a text expiry-status column when date column exists)
    status_counts: dict[str, dict[str, int]] = {}
    status_fact_indices: dict[str, int] = {}
    want_status = _has_any_cue(
        q_low, ("status", "active", "inactive", "leave", "count", "how many", "breakdown")
    )
    for col in entry.columns:
        if "status" not in col.roles:
            continue
        label = f"{col.column.replace('_', ' ')} {col.original_header}"
        if date_col is not None and _EXPIRY_STATUS_HEADER_RE.search(label):
            continue
        qs = _quote_ident(col.column)
        _, st_rows = _run_sql(
            db,
            f"SELECT {qs}, COUNT(*) FROM {q_tbl} "
            f"WHERE {qs} IS NOT NULL AND TRIM({qs}) != '' "
            f"GROUP BY {qs} ORDER BY COUNT(*) DESC, {qs} ASC LIMIT 20",
        )
        if not st_rows:
            continue
        counts_map = {str(r[0]): int(r[1]) for r in st_rows if r[0] is not None}
        val_keys = {k.strip().lower() for k in counts_map}
        is_flag_col = bool(val_keys) and (
            val_keys <= _FLAG_ACTIVE_VALUES
            or (
                _FLAG_STATUS_HEADER_RE.search(label) is not None
                and not any(_CONTRADICTING_STATUS_RE.search(k) for k in val_keys)
            )
        )
        if is_flag_col and question.strip() and not _ACTIVE_INACTIVE_CUE_RE.search(question):
            continue
        status_counts[col.column] = counts_map
        parts = [f"{k} ({v})" for k, v in counts_map.items()]
        status_fact_indices[col.column] = len(facts)
        facts.append(
            Fact(
                kind="flag_status_rollup" if is_flag_col else "status_rollup",
                text=f"{col.original_header} counts: {', '.join(parts)}",
                numbers=tuple(float(v) for v in counts_map.values()),
                entities=tuple([*counts_map.keys(), col.original_header]),
                relevance=2.7 if want_status else 1.5,
                magnitude=float(sum(counts_map.values())),
                role="status",
            )
        )
    if status_counts:
        metrics["status_counts"] = status_counts

    # Cross-check: drop vacuous 0-threshold fact when a status column reports reorder/low/out
    if thr_fact_candidate is not None:
        contradicted_cols = [
            col_name
            for col_name, cmap in status_counts.items()
            if thr_count_val == 0
            and any(
                cnt > 0 and _CONTRADICTING_STATUS_RE.search(st_val) for st_val, cnt in cmap.items()
            )
        ]
        if contradicted_cols:
            dropped_facts.append(f"contradicted_by_status: {thr_fact_candidate.text}")
            metrics["threshold"]["dropped_reason"] = "contradicted_by_status"
            metrics["dropped_facts"] = list(dropped_facts)
            for col_name in contradicted_cols:
                f_idx = status_fact_indices.get(col_name)
                if f_idx is not None:
                    old_f = facts[f_idx]
                    facts[f_idx] = Fact(
                        kind=old_f.kind,
                        text=old_f.text,
                        numbers=old_f.numbers,
                        entities=old_f.entities,
                        relevance=max(old_f.relevance, 3.2),
                        magnitude=old_f.magnitude,
                        role=old_f.role,
                    )
        else:
            facts.append(thr_fact_candidate)

    # 6. Group breakdown (top-K categories / departments)
    group_cols = [c for c in entry.columns if "group" in c.roles]
    want_group = _has_any_cue(
        q_low,
        (
            "category",
            "categories",
            "department",
            "departments",
            "group",
            "per",
            "each",
            "breakdown",
        ),
    )
    if group_cols:
        gcol = next(
            (
                c
                for c in group_cols
                if (_domain_tokens(c.original_header) | _domain_tokens(c.column.replace("_", " ")))
                & q_tokens
            ),
            group_cols[0],
        )
        qg = _quote_ident(gcol.column)
        grp_qty = (
            chosen_qty_col
            if chosen_qty_col is not None
            else (qty_cols[0] if len(qty_cols) == 1 else None)
        )
        if grp_qty is not None:
            qq = _quote_ident(grp_qty.column)
            _, grp_rows = _run_sql(
                db,
                f"SELECT {qg}, COUNT(*), SUM({qq}) FROM {q_tbl} "
                f"WHERE {qg} IS NOT NULL AND TRIM({qg}) != '' "
                f"GROUP BY {qg} ORDER BY COUNT(*) DESC, {qg} ASC LIMIT {lim}",
            )
            qty_hdr = grp_qty.original_header
            grp_parts = [
                f"{r[0]} ({int(r[1])}, {_fmt_num(float(r[2] or 0.0))} {qty_hdr})" for r in grp_rows
            ]
            grp_nums = tuple(float(x) for r in grp_rows for x in (r[1], r[2]) if x is not None)
        else:
            _, grp_rows = _run_sql(
                db,
                f"SELECT {qg}, COUNT(*) FROM {q_tbl} "
                f"WHERE {qg} IS NOT NULL AND TRIM({qg}) != '' "
                f"GROUP BY {qg} ORDER BY COUNT(*) DESC, {qg} ASC LIMIT {lim}",
            )
            grp_parts = [f"{r[0]} ({int(r[1])})" for r in grp_rows]
            grp_nums = tuple(float(r[1]) for r in grp_rows if r[1] is not None)
        if grp_rows:
            metrics["group_counts"] = {
                gcol.column: {str(r[0]): int(r[1]) for r in grp_rows if r[0] is not None}
            }
            grp_ents = [str(r[0]) for r in grp_rows if r[0] is not None]
            grp_ents.append(gcol.original_header)
            facts.append(
                Fact(
                    kind="group_rollup",
                    text=f"Top {gcol.original_header}: {', '.join(grp_parts)}",
                    numbers=grp_nums,
                    entities=tuple(grp_ents),
                    relevance=2.3 if want_group else 1.2,
                    magnitude=float(sum(int(r[1]) for r in grp_rows if r[1] is not None)),
                    role="group",
                )
            )

    return PrimitiveResult(
        primitive="table_rollup",
        table_name=entry.table_name,
        file=entry.file,
        sheet=sheet_label,
        report_date=rep_iso,
        row_count=total_rows,
        facts=tuple(facts),
        metrics=metrics,
        matched_tokens=matched,
        dropped_facts=tuple(dropped_facts),
    )


def _res_matches_question(res: PrimitiveResult, question: str) -> bool:
    if res.matched_tokens:
        return True
    file_stem = Path(res.file).stem if res.file else ""
    if _name_match_tokens(res.sheet, question) or _name_match_tokens(file_stem, question):
        return True
    q_toks = _domain_tokens(question)
    if not q_toks:
        return (
            _EXPLICIT_DOC_CUE_RE.search(question) is not None
            or _COLLECTIVE_CUE_RE.search(question) is not None
        )
    res_toks = (
        _domain_tokens(res.sheet)
        | _domain_tokens(file_stem)
        | _domain_tokens(res.table_name.replace("_", " "))
    )
    return bool(q_toks & res_toks) or (
        _EXPLICIT_DOC_CUE_RE.search(question) is not None
        or _COLLECTIVE_CUE_RE.search(question) is not None
    )


def _fact_matches_question(
    fact: Fact,
    res: PrimitiveResult,
    question: str,
    *,
    route_class: str | None = None,
) -> tuple[bool, float]:
    q = (question or "").strip()
    if not q:
        return True, fact.relevance

    q_stems = _content_stems(q)
    q_all_stems = _content_stems(q, exclude=_STOPWORDS)
    ent_stems = _content_stems(" ".join(fact.entities))
    direct_hits = (q_stems & ent_stems) if fact.kind != "row_count" else set()

    cue_hit = False
    header_hit_count = 0
    if fact.kind in ("threshold", "zero_stock"):
        cue_hit = _THRESHOLD_FACT_CUE_RE.search(q) is not None
    elif fact.kind in ("date_windows", "urgent_dates"):
        cue_hit = _DATE_FACT_CUE_RE.search(q) is not None
    elif fact.kind == "numeric_summary":
        col_header = fact.entities[0] if fact.entities else ""
        col_stems = _content_stems(col_header, exclude=_STOPWORDS)
        header_hits = q_all_stems & col_stems
        header_hit_count = len(header_hits)
        cue_hit = (
            bool(header_hits)
            or (
                fact.role in ("cost", "price", "quantity")
                and _VALUE_FACT_CUE_RE.search(q) is not None
            )
            or (fact.role == "quantity" and _QTY_HAND_CUE_RE.search(q) is not None)
        )
    elif fact.kind == "status_rollup":
        cue_hit = _STATUS_FACT_CUE_RE.search(q) is not None or bool(direct_hits)
    elif fact.kind == "flag_status_rollup":
        cue_hit = _ACTIVE_INACTIVE_CUE_RE.search(q) is not None
    elif fact.kind == "group_rollup":
        col_header = fact.entities[-1] if fact.entities else ""
        col_stems = _content_stems(col_header, exclude=_STOPWORDS)
        header_hits = q_all_stems & col_stems
        header_hit_count = len(header_hits)
        group_col_cue = any(
            re.search(
                r"\b(?:by|per|across|each|top|breakdown(?:\s+of)?|how\s+many|which"
                r"|grouped\s+by)\s+"
                + (
                    re.escape(st[:-1]) + r"(?:y|ies)"
                    if st.endswith("y") and len(st) > 2
                    else re.escape(st) + r"\w*"
                )
                + r"\b",
                q,
                re.IGNORECASE,
            )
            for st in col_stems
        )
        cue_hit = (
            _CATEGORY_CUE_RE.search(q) is not None
            or _GROUP_FACT_CUE_RE.search(q) is not None
            or group_col_cue
        )
    elif fact.kind == "row_count":
        cue_hit = _ROW_COUNT_CUE_RE.search(q) is not None

    plan_kinds = (
        "threshold",
        "zero_stock",
        "date_windows",
        "urgent_dates",
        "status_rollup",
    )
    is_plan = (route_class == "plan") or (_PLAN_CUE_RE.search(q) is not None)
    if is_plan and _res_matches_question(res, q):
        if fact.kind in plan_kinds:
            strength = (
                1.0 + float(len(direct_hits)) + (2.0 if cue_hit else 0.0) + 0.5 * header_hit_count
            )
            return True, strength
        if fact.kind == "numeric_summary" and fact.role in ("cost", "price"):
            strength = (2.5 if cue_hit else 0.5) + float(len(direct_hits)) + 0.5 * header_hit_count
            return True, strength

    if fact.kind in ("numeric_summary", "row_count", "group_rollup", "flag_status_rollup"):
        if not cue_hit:
            return False, 0.0
    elif not (direct_hits or cue_hit):
        return False, 0.0

    strength = float(len(direct_hits)) + (2.0 if cue_hit else 0.0) + 0.5 * header_hit_count
    return True, strength


def _plan_priority(fact: Fact) -> int:
    mag = fact.magnitude if fact.magnitude is not None else 0.0
    if fact.kind in ("threshold", "zero_stock"):
        return 5 if mag > 0 else 2
    if fact.kind == "date_windows":
        return 4 if mag > 0 else 2
    if fact.kind == "urgent_dates":
        return 3
    if fact.kind == "status_rollup":
        return 1
    return 0


def _rank_facts(
    primitive_results: Sequence[PrimitiveResult],
    question: str,
    *,
    route_class: str | None = None,
) -> list[tuple[PrimitiveResult, Fact]]:
    is_plan = (route_class == "plan") or (_PLAN_CUE_RE.search(question or "") is not None)
    items: list[tuple[int, float, float, float, str, PrimitiveResult, Fact]] = []
    for res in primitive_results:
        for fact in res.facts:
            eligible, overlap_strength = _fact_matches_question(
                fact, res, question, route_class=route_class
            )
            if not eligible:
                continue
            magnitude = (
                fact.magnitude
                if fact.magnitude is not None
                else max((abs(n) for n in fact.numbers), default=0.0)
            )
            plan_tier = _plan_priority(fact) if is_plan else 0
            items.append(
                (-plan_tier, -overlap_strength, -magnitude, -fact.relevance, fact.text, res, fact)
            )
    items.sort(key=lambda t: (t[0], t[1], t[2], t[3], t[4]))
    return [(res, fact) for _, _, _, _, _, res, fact in items]


def _truncate_words(text: str, budget_words: int) -> str:
    words = text.split()
    if len(words) <= budget_words:
        return text
    trimmed = " ".join(words[:budget_words]).rstrip(",;:")
    if not trimmed.endswith((".", "!", "?")):
        trimmed += "."
    return trimmed


def _compact_fact_clause(clause: str, max_list_items: int) -> str:
    if ": " not in clause:
        return clause
    head, tail = clause.split(": ", 1)
    if "," not in tail:
        return clause
    if max_list_items <= 0:
        return head
    parts = [p.strip() for p in tail.split(",") if p.strip()]
    if len(parts) <= max_list_items:
        return clause
    return f"{head}: {', '.join(parts[:max_list_items])}"


def _pick_headline_pairs(
    ranked: Sequence[tuple[PrimitiveResult, Fact]],
) -> list[tuple[PrimitiveResult, Fact]]:
    if not ranked:
        return []
    distinct_tables: list[str] = []
    per_table_first: list[tuple[PrimitiveResult, Fact]] = []
    seen: set[str] = set()
    for res, fact in ranked:
        if res.table_name not in seen:
            seen.add(res.table_name)
            distinct_tables.append(res.table_name)
            per_table_first.append((res, fact))
            if len(per_table_first) >= 3:
                break
    if len(distinct_tables) <= 1:
        return list(ranked[:3])
    chosen = list(per_table_first)
    for pair in ranked:
        if pair not in chosen:
            chosen.append(pair)
            if len(chosen) >= 3:
                break
    return chosen


def _build_headline_from_facts(
    ranked: Sequence[tuple[PrimitiveResult, Fact]],
    budget_words: int = 45,
) -> str:
    if not ranked:
        return ""
    selected = _pick_headline_pairs(ranked)
    distinct_table_count = len({res.table_name for res, _ in selected})
    lead_res = selected[0][0]
    lead_label = _result_label(lead_res)
    prefix = f"From your files, in {lead_label}: "

    def _assemble(pairs: Sequence[tuple[PrimitiveResult, Fact]], list_cap: int | None) -> str:
        chosen_clauses: list[str] = []
        for res, fact in pairs:
            clause = fact.text.strip().rstrip(".")
            if list_cap is not None and fact.kind in (
                "threshold",
                "zero_stock",
                "urgent_dates",
                "group_rollup",
            ):
                clause = _compact_fact_clause(clause, list_cap)
            res_label = _result_label(res)
            if res_label != lead_label and not clause.startswith(res_label):
                clause = f"in {res_label}, {clause}"
            cand = prefix + "; ".join([*chosen_clauses, clause]) + "."
            if len(cand.split()) <= budget_words:
                chosen_clauses.append(clause)
            elif not chosen_clauses:
                return _truncate_words(cand, budget_words)
            else:
                break
        if not chosen_clauses:
            return _truncate_words(prefix + pairs[0][1].text.strip(), budget_words)
        return prefix + "; ".join(chosen_clauses) + "."

    if distinct_table_count > 1:
        for list_cap in (None, 2, 1, 0):
            headline = _assemble(selected, list_cap)
            if _result_label(selected[1][0]) in headline:
                return headline
    return _assemble(selected, None)


def render(
    primitive_results: Sequence[PrimitiveResult],
    budget_words: int = 45,
    *,
    question: str = "",
    route_class: str | None = None,
) -> Rendered:
    """Deterministically render a <=45-word spoken headline plus detail sections."""
    if not primitive_results:
        return Rendered(headline="", sections=(), sources=())

    ranked = _rank_facts(primitive_results, question, route_class=route_class)
    headline = _build_headline_from_facts(ranked, budget_words=budget_words)
    sections = tuple(f"- {_result_label(res)}: {fact.text}" for res, fact in ranked)
    sources = tuple(dict.fromkeys(res.file for res in primitive_results if res.file))
    fact_nums = tuple(n for _, fact in ranked for n in fact.numbers)
    fact_ents = tuple(dict.fromkeys(e for _, fact in ranked for e in fact.entities if e))
    return Rendered(
        headline=headline,
        sections=sections,
        sources=sources,
        fact_numbers=fact_nums,
        fact_entities=fact_ents,
    )


def _extract_dates_and_numbers(text: str) -> tuple[list[str], list[float]]:
    dates = _ISO_DATE_RE.findall(text or "")
    stripped = _ISO_DATE_RE.sub(" ", text or "")
    nums: list[float] = []
    for raw in _NUMBER_RE.findall(stripped):
        with contextlib.suppress(ValueError):
            nums.append(float(raw.replace(",", "")))
    return dates, nums


def _collect_numbers_recursive(obj: Any, out: list[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        val = float(obj)
        if math.isfinite(val):
            out.append(val)
    elif isinstance(obj, str):
        _, nums = _extract_dates_and_numbers(obj)
        out.extend(nums)
    elif isinstance(obj, Mapping):
        for v in obj.values():
            _collect_numbers_recursive(v, out)
    elif isinstance(obj, Sequence):
        for v in obj:
            _collect_numbers_recursive(v, out)


def _collect_strings_recursive(obj: Any, out: list[str]) -> None:
    if isinstance(obj, str):
        if obj.strip():
            out.append(obj.strip())
    elif isinstance(obj, Mapping):
        for v in obj.values():
            _collect_strings_recursive(v, out)
    elif isinstance(obj, Sequence):
        for v in obj:
            _collect_strings_recursive(v, out)


def _matches_with_tolerance(val: float, ref: float) -> bool:
    if not (math.isfinite(val) and math.isfinite(ref)):
        return False
    tol = max(0.005 * abs(ref), 0.5)
    if abs(val - ref) <= tol:
        return True
    if ref != 0.0 and val != 0.0:
        exp = math.floor(math.log10(abs(ref)))
        step = 10.0 ** (exp - 2 + 1)
        rounded_2sf = round(ref / step) * step
        if abs(val - rounded_2sf) <= 1e-9 * max(1.0, abs(val)):
            return True
    return False


def _derived_pool(base_nums: Sequence[float]) -> list[float]:
    uniq: list[float] = []
    seen: set[float] = set()
    for n in base_nums:
        if math.isfinite(n) and n not in seen:
            seen.add(n)
            uniq.append(n)
        if len(uniq) >= 40:
            break
    derived: list[float] = []
    for i, a in enumerate(uniq):
        for b in uniq[i:]:
            derived.append(a + b)
            derived.append(a - b)
            derived.append(b - a)
            derived.append(a * b)
            if abs(b) > 1e-12:
                derived.append(a / b)
                derived.append(100.0 * a / b)
            if abs(a) > 1e-12 and a != b:
                derived.append(b / a)
                derived.append(100.0 * b / a)
    return derived


def _number_traces(val: float, base_nums: Sequence[float], derived_nums: Sequence[float]) -> bool:
    return any(_matches_with_tolerance(val, ref) for ref in base_nums) or any(
        _matches_with_tolerance(val, d) for d in derived_nums
    )


_SAFE_TITLE_PHRASES_NORM: frozenset[str] = frozenset(_norm_name(p) for p in _SAFE_TITLE_PHRASES)


def _norm_entity(text: str) -> str:
    return _norm_name(text)


def _text_is_faithful(
    text: str,
    *,
    base_nums: Sequence[float],
    derived_nums: Sequence[float],
    allowed_dates: set[str],
    allowed_entities_norm: set[str],
    allowed_blob_norm: str,
) -> bool:
    dates, nums = _extract_dates_and_numbers(text)
    for d in dates:
        if d not in allowed_dates:
            return False
    for n in nums:
        if not _number_traces(n, base_nums, derived_nums):
            return False

    for code in _CODE_ENTITY_RE.findall(text):
        nc = _norm_entity(code)
        if nc not in allowed_entities_norm and nc not in allowed_blob_norm:
            return False

    for phrase in _PROPER_PHRASE_RE.findall(text):
        np = _norm_entity(phrase)
        if np in _SAFE_TITLE_PHRASES or np in _SAFE_TITLE_PHRASES_NORM:
            continue
        words = np.split()
        while words and words[0] in _STOPWORDS:
            words.pop(0)
        trimmed = " ".join(words)
        if not trimmed or trimmed in _SAFE_TITLE_PHRASES or trimmed in _SAFE_TITLE_PHRASES_NORM:
            continue
        if trimmed not in allowed_entities_norm and trimmed not in allowed_blob_norm:
            return False
    return True


def _has_question_overlap(
    primitive_results: Sequence[PrimitiveResult],
    question: str,
) -> bool:
    q_tokens = _domain_tokens(question)
    if any(res.matched_tokens for res in primitive_results):
        return True
    for res in primitive_results:
        file_stem = Path(res.file).stem if res.file else ""
        if _name_match_tokens(res.sheet, question) or _name_match_tokens(file_stem, question):
            return True
    if not q_tokens:
        return (
            _EXPLICIT_DOC_CUE_RE.search(question) is not None
            or _COLLECTIVE_CUE_RE.search(question) is not None
        )
    for res in primitive_results:
        res_toks: set[str] = set()
        res_toks.update(_domain_tokens(res.sheet))
        res_toks.update(_domain_tokens(Path(res.file).stem if res.file else ""))
        res_toks.update(_domain_tokens(res.table_name.replace("_", " ")))
        for fact in res.facts:
            res_toks.update(_domain_tokens(fact.text))
            for ent in fact.entities:
                res_toks.update(_domain_tokens(ent))
        if q_tokens & res_toks:
            return True
    return False


def verify(
    rendered: Rendered,
    primitive_results: Sequence[PrimitiveResult],
    question: str,
    *,
    route_class: str | None = None,
) -> Verified:
    """Faithfulness gate: trace every number, date, code, and entity to primitives."""
    pre_dropped = [d for res in primitive_results for d in res.dropped_facts]
    if not primitive_results or not any(res.facts for res in primitive_results):
        return Verified(
            accepted=False,
            headline="",
            sections=(),
            dropped=tuple([*pre_dropped, *rendered.sections]),
            sources=(),
            reason="no_primitive_results",
        )

    ranked_eligible = _rank_facts(primitive_results, question, route_class=route_class)
    if not _has_question_overlap(primitive_results, question) or (
        question.strip() and not ranked_eligible
    ):
        return Verified(
            accepted=False,
            headline="",
            sections=(),
            dropped=tuple([*pre_dropped, *rendered.sections]),
            sources=(),
            reason="zero_overlap",
        )

    prim_nums: list[float] = []
    allowed_dates: set[str] = set()
    allowed_strings: list[str] = [question]

    q_dates, q_nums = _extract_dates_and_numbers(question)
    allowed_dates.update(q_dates)
    prim_nums.extend(q_nums)

    for res in primitive_results:
        if res.report_date:
            allowed_dates.add(res.report_date)
        res_label = _result_label(res)
        file_stem = Path(res.file).stem if res.file else ""
        allowed_strings.extend([res.sheet, res.file, file_stem, res_label, res.table_name])
        lbl_dates, lbl_nums = _extract_dates_and_numbers(res_label)
        allowed_dates.update(lbl_dates)
        prim_nums.extend(lbl_nums)
        _collect_numbers_recursive(res.metrics, prim_nums)
        _collect_strings_recursive(res.metrics, allowed_strings)
        for fact in res.facts:
            prim_nums.extend(fact.numbers)
            f_dates, f_nums = _extract_dates_and_numbers(fact.text)
            allowed_dates.update(f_dates)
            prim_nums.extend(f_nums)
            allowed_strings.append(fact.text)
            allowed_strings.extend(fact.entities)

    derived_nums = _derived_pool(prim_nums)
    allowed_entities_norm = {_norm_entity(s) for s in allowed_strings if s.strip()}
    allowed_blob_norm = " | ".join(allowed_entities_norm)

    kept_sections: list[str] = []
    dropped: list[str] = list(pre_dropped)
    for bullet in rendered.sections:
        if _text_is_faithful(
            bullet,
            base_nums=prim_nums,
            derived_nums=derived_nums,
            allowed_dates=allowed_dates,
            allowed_entities_norm=allowed_entities_norm,
            allowed_blob_norm=allowed_blob_norm,
        ):
            kept_sections.append(bullet)
        else:
            dropped.append(bullet)

    headline = (rendered.headline or "").strip()
    headline_ok = bool(headline) and _text_is_faithful(
        headline,
        base_nums=prim_nums,
        derived_nums=derived_nums,
        allowed_dates=allowed_dates,
        allowed_entities_norm=allowed_entities_norm,
        allowed_blob_norm=allowed_blob_norm,
    )
    if not headline_ok:
        fallback = _build_headline_from_facts(ranked_eligible, budget_words=45)
        if fallback and _text_is_faithful(
            fallback,
            base_nums=prim_nums,
            derived_nums=derived_nums,
            allowed_dates=allowed_dates,
            allowed_entities_norm=allowed_entities_norm,
            allowed_blob_norm=allowed_blob_norm,
        ):
            headline = fallback
            headline_ok = True

    if not headline_ok:
        return Verified(
            accepted=False,
            headline="",
            sections=(),
            dropped=tuple(dropped),
            sources=(),
            reason="untraceable_headline",
        )

    sources = tuple(dict.fromkeys(res.file for res in primitive_results if res.file))
    return Verified(
        accepted=True,
        headline=headline,
        sections=tuple(kept_sections),
        dropped=tuple(dropped),
        sources=sources,
        reason="ok",
    )


def _is_rollup_capable(entry: TableEntry) -> bool:
    return any(r in entry.roles for r in _ROLLUP_CAPABLE_ROLES)


def _select_target_tables(
    ranked_matching: Sequence[TableEntry], *, max_tables: int = 4
) -> list[TableEntry]:
    """Pick top matching tables, ensuring distinct files are represented first."""
    chosen: list[TableEntry] = []
    seen_files: set[str] = set()
    for entry in ranked_matching:
        fkey = entry.file or entry.table_name
        if fkey not in seen_files:
            chosen.append(entry)
            seen_files.add(fkey)
            if len(chosen) >= max_tables:
                return chosen
    for entry in ranked_matching:
        if entry not in chosen:
            chosen.append(entry)
            if len(chosen) >= max_tables:
                break
    return chosen


def analyze(
    question: str,
    *,
    cards: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None = None,
    sheets_db: Path | str | None = None,
    now: dt.datetime | None = None,
    budget_s: float = 6.0,
    started: float | None = None,
    file_names: Sequence[str] = (),
    top_k: int = 5,
) -> DocResult | None:
    """Run the V2 analysis pipeline: Gate 0 -> route -> table_rollup -> render -> verify.

    Returns ``None`` when budget is below 2.0 s, Gate 0 declines, the router selects
    a class not yet executed in 414a (``compare``/``graph``/``conflict``/``web``/
    ``transform``), or the faithfulness gate abstains.
    """
    now_mono = time.monotonic()
    t0 = now_mono if started is None else float(started)
    remaining = float(budget_s) - max(0.0, now_mono - t0)
    if remaining < MIN_BUDGET_REMAINING_S:
        return None

    resolved_db: Path | str | None = sheets_db or os.environ.get("VOICE_AGENT_SHEETS_DB") or None
    if resolved_db is None or not Path(resolved_db).is_file():
        return None

    catalog = corpus_catalog(cards, resolved_db, file_names=file_names)
    if not catalog.tables:
        return None

    intent = parse_intent(question, list(catalog.file_names))
    grounding = grounded(question, catalog, intent)
    if grounding is None:
        return None

    route_class = route(question, grounding)
    if route_class not in ("rollup", "plan"):
        return None

    scoped_tables = _scope_tables(catalog, question)
    scoped_catalog = Catalog(
        tables=tuple(scoped_tables),
        file_names=catalog.file_names,
        report_date=catalog.report_date,
        vocab_tokens=catalog.vocab_tokens,
        schema_tokens=catalog.schema_tokens,
        entity_tokens=catalog.entity_tokens,
        schema_freq=catalog.schema_freq,
        phrase_values=catalog.phrase_values,
        code_values=catalog.code_values,
        entity_phrases=catalog.entity_phrases,
    )
    ranked = rank_tables(scoped_catalog, question)
    if not ranked:
        return None

    q_tokens = _domain_tokens(question)
    matching = [t for t in ranked if _table_query_overlap(t, q_tokens, question)]
    if route_class == "plan":
        rollup_matching = [t for t in matching if _is_rollup_capable(t)]
        if rollup_matching:
            matching = rollup_matching
    if matching:
        targets = _select_target_tables(matching, max_tables=4)
    else:
        capable = [t for t in ranked if _is_rollup_capable(t)]
        if not capable:
            return None
        targets = capable[:4] if _COLLECTIVE_CUE_RE.search(question) else capable[:1]

    if route_class == "plan" and not any(_is_rollup_capable(t) for t in targets):
        return None

    fallback_date = now.date().isoformat() if now is not None else dt.date.today().isoformat()
    primitive_results: list[PrimitiveResult] = []
    for entry in targets:
        rep_date = entry.report_date or catalog.report_date or fallback_date
        primitive_results.append(table_rollup(resolved_db, entry, question, rep_date, top_k=top_k))

    rendered = render(
        primitive_results, budget_words=45, question=question, route_class=route_class
    )
    verified = verify(rendered, primitive_results, question, route_class=route_class)
    if not verified.accepted:
        return None
    return verified.as_doc_result()
