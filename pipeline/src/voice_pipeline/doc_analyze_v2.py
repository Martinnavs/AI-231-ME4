"""Grounded, deterministic open-ended table and graph analysis V2 (tickets 414a-414c).

Replaces the removed 407c ``doc_analyze`` script behind ``DOC_ANALYZE_V2`` (default OFF):
Gate 0 corpus-grounding guard -> deterministic 7-class cue router -> ``table_rollup``,
``table_compare_join`` over SQLite side tables, and ``graph_analyze`` over prerequisite
tables and diagram connection blocks -> bounded de-duplicated, entity-balanced
deterministic renderer -> number/entity faithfulness gate. Tickets 414d-414f add
execution for the remaining router classes (``conflict``, ``web``, ``transform``).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import difflib
import math
import os
import re
import sqlite3
import statistics
import time
from collections import deque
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
    r"|\b(?:both|the\s+two)\s+(?:stores?|clinics?|warehouses?|branches?|locations?|sites?"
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
    r"|hierarchy|layers?|span\s+of\s+control|widest\s+span|largest\s+span"
    r"|direct\s+reports?|reporting\s+chain|depends\s+on|dependency\s+chain"
    r"|fan[- ]in|fan[- ]out|subtree"
    r"|(?:heaviest|lightest)\s+(?:semester|term|quarter|trimester|year)"
    r"|which\s+(?:semester|term|quarter|trimester|year)\s+is\s+(?:the\s+)?(?:heaviest|lightest)"
    r"|(?:semester|term|quarter|trimester)\s+(?:load|units?|credits?)"
    r"|what\s+do\s+(?:i|we)\s+need\s+(?:before|prior\s+to))\b",
    re.IGNORECASE,
)
_GRAPH_OPEN_ENDED_RE = re.compile(
    r"\b(?:longest\s+(?:prerequisite\s+)?chain|critical\s+path|bottlenecks?"
    r"|least\s+afford\s+to\s+fail|span\s+of\s+control|widest\s+span|largest\s+span"
    r"|(?:heaviest|lightest)\s+(?:semester|term|quarter|trimester|year)"
    r"|which\s+(?:semester|term|quarter|trimester|year)\s+is\s+(?:the\s+)?(?:heaviest|lightest)"
    r"|overloaded\b[^?.!]{0,40}\b(?:org|hierarchy|span|reports?|unit)"
    r"|layers?\b[^?.!]{0,40}\b(?:span|widest|largest|org|hierarchy|chart|reporting)"
    r"|(?:org\s*chart|hierarchy|reporting\s+chain)\b[^?.!]{0,40}\b"
    r"(?:layers?|levels?|depth|span|widest|largest|overloaded))\b",
    re.IGNORECASE,
)
_GRAPH_CHAIN_CUE_RE = re.compile(
    r"\b(?:longest\s+(?:prerequisite\s+)?chain|prerequisite\s+chain|critical\s+path"
    r"|chain|sequence|path|depth\s+of\s+prereq\w*)\b",
    re.IGNORECASE,
)
_GRAPH_BOTTLENECK_CUE_RE = re.compile(
    r"\b(?:bottlenecks?|least\s+afford\s+to\s+fail|fail|downstream|blocking"
    r"|dependents?|fan[- ]?in|fan[- ]?out|impact|unlock)\b",
    re.IGNORECASE,
)
_GRAPH_LOAD_CUE_RE = re.compile(
    r"\b(?:semester|semesters|term|terms|quarter|quarters|trimester|trimesters"
    r"|heaviest|lightest|load|workload|credit\s+load|unit\s+load)\b",
    re.IGNORECASE,
)
_GRAPH_TREE_CUE_RE = re.compile(
    r"\b(?:org\s*chart|hierarchy|layers?|levels?|depth|span(?:\s+of\s+control)?"
    r"|widest|largest\s+span|overloaded|direct\s+reports?|reporting\s+chain"
    r"|leaves|leaf\s+nodes?|subtree)\b",
    re.IGNORECASE,
)
_GRAPH_SPAN_CUE_RE = re.compile(
    r"\b(?:span(?:\s+of\s+control)?|widest\s+span|largest\s+span|overloaded"
    r"|direct\s+reports?)\b",
    re.IGNORECASE,
)
_GRAPH_LAYER_CUE_RE = re.compile(
    r"\b(?:layers?|levels?|depth|widest\s+layer|leaves|leaf)\b",
    re.IGNORECASE,
)
_CONFLICT_CUE_RE = re.compile(
    r"\b(?:disagree\w*|conflicts?|conflicting|suspicious|mismatch(?:es)?|discrepanc(?:y|ies)"
    r"|inconsisten(?:t|cy|cies)|contradict\w*|anomal(?:y|ies)|out\s+of\s+sync)\b"
    r"|\bwhat\s+looks?\s+(?:wrong|off|suspicious|broken|inconsistent)\b",
    re.IGNORECASE,
)
_COMPARE_CUE_RE = re.compile(
    r"\b(?:cheaper|more\s+expensive|compare(?:\s+stores|\s+clinics|\s+warehouses"
    r"|\s+branches|\s+departments|\s+tables|\s+bakeries|\s+shops|\s+files|\s+sheets)?"
    r"|comparison|versus|vs\.?|raise\s+prices?|price\s+gap|side\s+by\s+side)\b"
    r"|\b(?:more|less|fewer|higher|lower)\s+(?:\w+\s+){0,3}than\b"
    r"|\bwhich\s+(?:store|clinic|warehouse|branch|depot|pharmacy|site|department|team"
    r"|table|bakery|shop|outlet|market|file|sheet|one)\b"
    r"[^?.]{0,40}\b(?:is|has|holds?|carr(?:y|ies))\s+(?:more|less|fewer|cheaper|higher|lower"
    r"|bigger|larger|smaller|better|worse)\b"
    r"|\bwhich\s+is\s+(?:bigger|larger|smaller|cheaper|more\s+expensive)\b"
    r"|\bafter\s+a\s+\d+(?:\.\d+)?\s*(?:%|percent)\s+(?:price\s+)?(?:rise|increase|hike|cut|drop)\b"
    r"|\b\d+(?:\.\d+)?\s*(?:%|percent)\s+(?:price\s+)?(?:rise|increase|hike)\b",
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
_HYPHEN_CODE_RE = re.compile(
    r"\b(?!(?:early|mid|late|in|by|before|after|around|during|circa)-(?:19|20)\d{2}\b)"
    r"[A-Za-z][A-Za-z0-9]*(?=(?:-[A-Za-z0-9]+)*-[A-Za-z0-9]*\d)(?:-[A-Za-z0-9]+)+\b"
)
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
_STRUCTURE_ROLES: frozenset[str] = frozenset({"quantity", "threshold", "price", "cost"})
_KEY_HEADER_PREF_RE = re.compile(r"\b(?:name|product|item|sku|title|id)\b", re.IGNORECASE)
_EXPLICIT_VALUE_COL_RE = re.compile(
    r"\b(?:stock_?value|inventory_?value|total_?value|total_?cost|line_?total"
    r"|subtotal|revenue|sales|worth|value|amount)\b",
    re.IGNORECASE,
)
_COMPARE_SHIFT_VERB_PCT_RE = re.compile(
    r"\b(?P<verb>raise|increase|hike|rise|lift|bump|grow|inflation|drop|cut|lower|reduce|decrease)"
    r"\b[^?.!]{0,45}?(?P<pct>\d+(?:\.\d+)?)\s*(?:%|percent\b)",
    re.IGNORECASE,
)
_COMPARE_PCT_NOUN_RE = re.compile(
    r"(?P<pct>[+-]?\d+(?:\.\d+)?)\s*(?:%|percent\b)\s*(?:price\s+)?"
    r"(?P<verb>raise|increase|rise|hike|bump|jump|growth|inflation|cut|drop|reduction|decrease)",
    re.IGNORECASE,
)
_COMPARE_CAP_RE = re.compile(
    r"\b(?:cap|band|limit|ceiling|threshold|margin|above|exceed\w*|within)"
    r"\s*(?:of|at|by)?\s*(?P<pct>\d+(?:\.\d+)?)\s*(?:%|percent\b)"
    r"|(?P<pct2>\d+(?:\.\d+)?)\s*(?:%|percent\b)\s*"
    r"(?:cap|band|limit|ceiling|threshold|margin|above)\b",
    re.IGNORECASE,
)
_POLICY_BAND_RE = re.compile(r"\b(?:policy|band)\b", re.IGNORECASE)
_COMPARE_VAL_CUE_RE = re.compile(
    r"\b(?:value|worth|revenue|sales|total|bigger|larger|size|exclusive|only|share"
    r"|anti[- ]?join)\b",
    re.IGNORECASE,
)
_COMPARE_GAP_CUE_RE = re.compile(
    r"\b(?:gap|gaps|diff(?:erence)?s?|median|mean|average|cheaper|more\s+expensive"
    r"|higher|lower|price|prices|cost|costs|largest|biggest)\b",
    re.IGNORECASE,
)
_COMPARE_PRICE_CUE_RE = re.compile(
    r"\b(?:price|prices|pricing|cheaper|cheapest|expensive|dearer)\b",
    re.IGNORECASE,
)
_COMPARE_COST_CUE_RE = re.compile(r"\b(?:cost|costs)\b", re.IGNORECASE)
_COMPARE_VALUE_CUE_RE = re.compile(
    r"\b(?:stock\s+value|inventory\s+value|total\s+value|worth|revenue|sales|stock|value)\b",
    re.IGNORECASE,
)
_COMPARE_QTY_CUE_RE = re.compile(
    r"\b(?:units(?!\s*(?:/|per)\s*(?:day|week|month|year|hour|wk|mo|yr|hr)\b)"
    r"|qty|quantity|quantities|on[\s_]?hand)\b"
    r"|\bunit\b(?!\s+(?:price|cost)\b)",
    re.IGNORECASE,
)
_COMPARE_DEICTIC_CONTAINER_RE = re.compile(
    r"\bwhich\s+(?:store|clinic|warehouse|branch|depot|pharmacy|shop|outlet|market|bakery)\b",
    re.IGNORECASE,
)
_NON_ON_HAND_QTY_RE = re.compile(
    r"\b(?:cap|capacity|per[\s_]?day|per[\s_]?week|per[\s_]?month|per[\s_]?year"
    r"|daily|weekly|monthly|yearly|annual|turnover|velocity|lead[\s_]?(?:time|days?)"
    r"|pack[\s_]?size|case[\s_]?size|lot[\s_]?size|batch[\s_]?size|slot|aisle"
    r"|margin|discount|tax|weight|height|width|length|days?|hours?)\b"
    r"|/\s*(?:day|week|month|year|hour|wk|mo|yr|hr)\b",
    re.IGNORECASE,
)
_DISPLAY_EXT_RE = re.compile(
    r"\.(?:csv|xlsx|xls|xlsm|xlsb|tsv|ods|docx|doc|pdf|txt|json|db)$",
    re.IGNORECASE,
)
_DISPLAY_DATE_RE = re.compile(
    r"(?:^|[_\-\s])(?:19|20)\d{2}(?:[-_](?:0?[1-9]|1[0-2])(?:[-_](?:0?[1-9]|[12]\d|3[01]))?)?"
    r"(?=$|[_\-\s])"
)
_DISPLAY_COMPACT_DATE_RE = re.compile(
    r"(?:^|[_\-\s])(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?=$|[_\-\s])"
)
_DISPLAY_TRAILING_DATE_RE = re.compile(
    r"[_\-\s]+(?:(?:19|20)\d{2}(?:[-_](?:0?[1-9]|1[0-2])(?:[-_](?:0?[1-9]|[12]\d|3[01]))?)?"
    r"|(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))$"
)
_DISPLAY_TRUNCATE_RE = re.compile(
    r"[_\-\s]+(?:v\d+(?:\.\d+)*|version|final|copy|draft|new|old|backup)"
    r"(?=$|[_\-\s]+)",
    re.IGNORECASE,
)
_DISPLAY_VERSION_RE = re.compile(r"(?:^|[_\-\s])v\d+(?:\.\d+)*(?=$|[_\-\s])", re.IGNORECASE)
_DISPLAY_NOISE_PHRASES_RE = re.compile(
    r"\b(?:no[\s_-]+circular[\s_-]+ref(?:erence)?s?|circular[\s_-]+ref(?:erence)?s?"
    r"|read[\s_-]*only)\b",
    re.IGNORECASE,
)
_DISPLAY_NOISE_WORDS: frozenset[str] = frozenset(
    {
        "inventory",
        "inventories",
        "workbook",
        "workbooks",
        "sheet",
        "sheets",
        "spreadsheet",
        "spreadsheets",
        "export",
        "exports",
        "data",
        "final",
        "draft",
        "copy",
        "stock",
        "backup",
        "bak",
        "clean",
        "cleaned",
        "updated",
        "latest",
    }
)
_GENERIC_SHEET_WORDS: frozenset[str] = frozenset(
    {
        "inventory",
        "inventories",
        "sheet",
        "data",
        "stock",
        "main",
        "default",
        "export",
        "list",
        "items",
        "products",
        "records",
        "summary",
        "overview",
        "table",
        "tab",
        "workbook",
    }
)
_GENERIC_SHEET_NUM_RE = re.compile(r"^(?:sheet|tab|table|page)\s*\d*$", re.IGNORECASE)
_QTY_SYNONYMS: frozenset[str] = frozenset({"qty", "quantity", "quantities", "onhand"})
_COL_GENERIC_MODIFIERS: frozenset[str] = _STOPWORDS | frozenset(
    {"unit", "units", "total", "avg", "average", "per", "net", "gross"}
)
_ROLE_PRIORITY: dict[str, int] = {"price": 0, "value": 1, "cost": 2, "quantity": 3}

_YEAR_RANGE_RE = re.compile(
    r"\b(?:early|mid|late|in|by|before|after|around|during|circa)[-\s]+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_DERIV_CONTEXT_WORDS: frozenset[str] = frozenset(
    {
        "percent",
        "percentage",
        "share",
        "gap",
        "gaps",
        "ratio",
        "times",
        "higher",
        "lower",
        "difference",
        "differences",
        "diff",
    }
)
_EXACT_COUNT_OF_RE = re.compile(r"^\s+(?:out\s+)?of\s+(?:the\s+)?\d", re.IGNORECASE)
_EXACT_COUNT_ON_RE = re.compile(r"\bon\s+$", re.IGNORECASE)
_EXACT_COUNT_UNIT_RE = re.compile(
    r"^\s+(?:shared\s+)?(?:items?|products?|rows?)\b",
    re.IGNORECASE,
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
    r"|\b(?:assess|analy[sz]e|advise|evaluate|audit|triage)\b"
    r"|\b(?:disagree\w*|suspicious|inconsisten(?:t|cy|cies)|discrepanc(?:y|ies)"
    r"|anomal(?:y|ies)|contradict\w*|out\s+of\s+sync)\b"
    r"|\bwhat\s+looks?\s+(?:wrong|off|suspicious|broken|inconsistent)\b",
    re.IGNORECASE,
)
_SINGLE_ASK_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"how\s+(?:many|much)\b"
    r"|what\s+do\s+(?:i|we)\s+need\s+(?:before|prior\s+to)\b"
    r"|what(?:'s|\s+is|\s+are)\s+the\s+(?:total|number|count|average|mean|sum"
    r"|highest|lowest|most|least|price|cost|name|address|phone|date|time|status"
    r"|balance|qty|quantity|prerequisites?|prereqs?|units?|credits?)\b"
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
_ANOMALY_INACTIVE_CUE_RE = re.compile(
    r"\b(?:discontinued|inactive|retired|archived|obsolete|anomal(?:y|ies)|suspicious"
    r"|inconsisten(?:t|cy|cies)|discrepanc(?:y|ies)|contradict\w*|disagree\w*|conflicts?)\b"
    r"|\bwhat\s+looks?\s+(?:wrong|off|suspicious|broken|inconsistent)\b",
    re.IGNORECASE,
)
_DATA_QUALITY_CUE_RE = re.compile(
    r"\b(?:missing|blank|empty|null|quality|incomplete|invalid|corrupt|bad\s+dates?)\b",
    re.IGNORECASE,
)
_PACK_FACT_KINDS: frozenset[str] = frozenset(
    {
        "expiry_window_stock",
        "expiry_window_groups",
        "expiry_zero_contrast",
        "date_data_quality",
        "anomaly_date_order",
        "anomaly_future_completed",
        "anomaly_overdue_open",
        "anomaly_inactive_stock",
        "anomaly_reorder_order_gap",
        "open_orders_summary",
        "conflict_scan",
    }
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
    source_file: str = ""
    source_label: str = ""
    covered_files: tuple[str, ...] = ()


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
    extra_files: tuple[str, ...] = ()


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


@dataclass(frozen=True)
class PrereqNode:
    """One course/entity row parsed from a prerequisite table."""

    id: str
    code: str
    title: str
    units: float | None = None
    group: str = ""
    condition: str = ""


@dataclass(frozen=True)
class GraphEdge:
    """One directed or undirected edge in a prerequisite or diagram graph."""

    src: str
    dst: str
    directed: bool = True
    src_label: str = ""
    dst_label: str = ""


@dataclass(frozen=True)
class AltPrereqGroup:
    """One ``CODE or CODE`` alternative prerequisite group (never expanded into both)."""

    target: str
    options: tuple[str, ...]


@dataclass(frozen=True)
class PrereqTable:
    """Parsed prerequisite table with group unit totals and unparsed row count."""

    nodes: tuple[PrereqNode, ...]
    edges: tuple[GraphEdge, ...]
    alt_groups: tuple[AltPrereqGroup, ...] = ()
    group_units: dict[str, float] = field(default_factory=dict)
    stated_group_units: dict[str, float] = field(default_factory=dict)
    stated_total_units: float | None = None
    total_units: float | None = None
    unparsed: int = 0
    duplicate_rows: int = 0


@dataclass(frozen=True)
class GraphNode:
    """Unified graph node produced by ``build_graph``."""

    id: str
    label: str
    code: str = ""
    title: str = ""
    units: float | None = None
    group: str = ""
    condition: str = ""


@dataclass(frozen=True)
class GraphData:
    """Unified prerequisite DAG and/or diagram tree ready for ``graph_analyze``."""

    nodes: dict[str, GraphNode]
    edges: tuple[GraphEdge, ...]
    cyclic: bool = False
    has_prereq_table: bool = False
    has_tree: bool = False
    alt_groups: tuple[AltPrereqGroup, ...] = ()
    group_units: dict[str, float] = field(default_factory=dict)
    stated_group_units: dict[str, float] = field(default_factory=dict)
    stated_total_units: float | None = None
    total_units: float | None = None
    unparsed: int = 0
    tree_nodes: dict[str, GraphNode] = field(default_factory=dict)
    tree_edges: tuple[GraphEdge, ...] = ()
    source_files: tuple[str, ...] = ()
    table_sources: tuple[str, ...] = ()
    tree_sources: tuple[str, ...] = ()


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
    explicit_cue = _EXPLICIT_DOC_CUE_RE.search(q) is not None or (
        len(catalog.tables) >= 2
        and _COMPARE_DEICTIC_CONTAINER_RE.search(q) is not None
        and _COMPARE_CUE_RE.search(q) is not None
        and bool(q_tokens & catalog.schema_tokens)
    )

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
    has_graph_cue = _GRAPH_OPEN_ENDED_RE.search(q) is not None
    has_multi_ask = _has_multiple_asks(q)
    if _SINGLE_ASK_PREFIX_RE.search(q) and not (
        has_plan_cue or has_analysis_cue or has_graph_cue or has_multi_ask
    ):
        return False
    return has_plan_cue or has_analysis_cue or has_graph_cue or has_multi_ask


def _strip_stem(file_or_stem: str) -> str:
    raw = (file_or_stem or "").strip()
    if not raw:
        return ""
    if "/" in raw or "\\" in raw:
        raw = Path(raw).name
    return _DISPLAY_EXT_RE.sub("", raw).strip()


def _title_token(tok: str, *, all_upper_src: bool = False) -> str:
    if not tok:
        return ""
    if "-" in tok:
        return "-".join(_title_token(part, all_upper_src=all_upper_src) for part in tok.split("-"))
    if tok.isdigit():
        return tok
    if not all_upper_src and len(tok) <= 3 and tok.isupper() and tok.isalpha():
        return tok
    return tok[0].upper() + tok[1:].lower()


def _clean_stem_tokens(stem: str) -> list[str]:
    s = stem
    m_trunc = _DISPLAY_TRUNCATE_RE.search(s)
    if m_trunc is not None and m_trunc.start() > 0:
        s = s[: m_trunc.start()]
    while True:
        next_s = _DISPLAY_TRAILING_DATE_RE.sub("", s)
        if next_s == s:
            break
        s = next_s
    s = _DISPLAY_DATE_RE.sub(" ", s)
    s = _DISPLAY_COMPACT_DATE_RE.sub(" ", s)
    s = _DISPLAY_VERSION_RE.sub(" ", s)
    s = re.sub(r"[_-]+", " ", s)
    s = _DISPLAY_NOISE_PHRASES_RE.sub(" ", s)
    raw_toks = [t for t in s.split() if t]
    if not raw_toks:
        raw_toks = [t for t in re.sub(r"[_-]+", " ", stem).split() if t]
    distinctive = [t for t in raw_toks if t.lower() not in _DISPLAY_NOISE_WORDS]
    kept = distinctive if distinctive else raw_toks
    merged: list[str] = []
    i = 0
    while i < len(kept):
        if (
            i + 1 < len(kept)
            and kept[i].isdigit()
            and kept[i + 1].isdigit()
            and len(kept[i]) <= 2
            and len(kept[i + 1]) <= 2
        ):
            merged.append(f"{kept[i]}-{kept[i + 1]}")
            i += 2
        else:
            merged.append(kept[i])
            i += 1
    return merged


def _format_sheet_display(sheet: str) -> str:
    cleaned = " ".join(re.sub(r"_+", " ", (sheet or "").strip()).split())
    if not cleaned:
        return ""
    words: list[str] = []
    all_upper = cleaned.isupper()
    for w in cleaned.split():
        if w.islower() or all_upper:
            words.append(_title_token(w, all_upper_src=all_upper))
        else:
            words.append(w)
    return " ".join(words)


def _is_generic_or_redundant_sheet(stem: str, sheet: str) -> bool:
    s_clean = " ".join((sheet or "").strip().split())
    if not s_clean:
        return True
    if _GENERIC_SHEET_NUM_RE.match(s_clean):
        return True
    s_toks = _norm_name(s_clean).split()
    if not s_toks:
        return True
    if all(tok in _GENERIC_SHEET_WORDS for tok in s_toks):
        return True
    stem_toks = set(_norm_name(stem).split())
    return bool(stem_toks) and set(s_toks) <= stem_toks


def _surface_stem_tokens(text: str) -> list[str]:
    s = (text or "").casefold()
    s = re.sub(r"(?:'|’)s\b", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return [_singular_stem(tok) for tok in s.split() if tok]


def _find_question_wording(base_disp: str, question: str) -> str:
    if not base_disp or not question:
        return base_disp
    q_spans = [
        (m.start(), m.end(), m.group(0))
        for m in re.finditer(r"[A-Za-z0-9]+(?:[-'’][A-Za-z0-9]+)*", question)
    ]
    if not q_spans:
        return base_disp
    disp_toks = base_disp.split()
    disp_norm_toks = _norm_name(base_disp).split()
    if not disp_norm_toks:
        return base_disp
    disp_surface = _surface_stem_tokens(base_disp)

    # 1. Exact full match against a contiguous question span (only when non-trivial diff)
    max_w = min(len(q_spans), len(disp_norm_toks) + 2)
    for w in range(max_w, 0, -1):
        for i in range(len(q_spans) - w + 1):
            if (
                q_spans[i][2].casefold() in _STOPWORDS
                or q_spans[i + w - 1][2].casefold() in _STOPWORDS
            ):
                continue
            raw_span = question[q_spans[i][0] : q_spans[i + w - 1][1]]
            if _norm_name(raw_span).split() == disp_norm_toks:
                if _surface_stem_tokens(raw_span) == disp_surface:
                    continue
                if raw_span.islower() and raw_span == base_disp.lower():
                    return base_disp
                return raw_span

    # 2. Distinctive prefix match (only when question wording differs beyond case/plural/punct)
    for k in range(len(disp_toks) - 1, 0, -1):
        prefix_str = " ".join(disp_toks[:k])
        prefix_norm = _norm_name(prefix_str).split()
        if not prefix_norm:
            continue
        if len(prefix_norm) == 1 and prefix_norm[0] in (
            _GENERIC_ENTITY_WORDS | _GENERIC_SCHEMA_WORDS | _STOPWORDS
        ):
            continue
        suffix_norm = _norm_name(" ".join(disp_toks[k:])).split()
        if not all(
            st in (_GENERIC_ENTITY_WORDS | _GENERIC_SCHEMA_WORDS | _DISPLAY_NOISE_WORDS)
            for st in suffix_norm
        ):
            continue
        prefix_surface = _surface_stem_tokens(prefix_str)
        max_pw = min(len(q_spans), len(prefix_norm) + 2)
        for w in range(max_pw, 0, -1):
            for i in range(len(q_spans) - w + 1):
                if (
                    q_spans[i][2].casefold() in _STOPWORDS
                    or q_spans[i + w - 1][2].casefold() in _STOPWORDS
                ):
                    continue
                raw_span = question[q_spans[i][0] : q_spans[i + w - 1][1]]
                if _norm_name(raw_span).split() == prefix_norm:
                    if _surface_stem_tokens(raw_span) == prefix_surface:
                        continue
                    chosen_prefix = (
                        prefix_str
                        if (raw_span.islower() and raw_span == prefix_str.lower())
                        else raw_span
                    )
                    return f"{chosen_prefix} {' '.join(disp_toks[k:])}"
    return base_disp


def display_name(file_stem: str, sheet: str = "", question: str = "") -> str:
    """Turn a file stem and optional sheet into a speakable display name."""
    stem = _strip_stem(file_stem)
    if not stem:
        return _format_sheet_display(sheet)
    stem_toks = _clean_stem_tokens(stem)
    all_upper = stem.isupper()
    stem_disp = " ".join(_title_token(t, all_upper_src=all_upper) for t in stem_toks)
    if not stem_disp:
        stem_disp = stem

    keep_sheet = not _is_generic_or_redundant_sheet(stem, sheet)
    sheet_disp = _format_sheet_display(sheet) if keep_sheet else ""
    if question:
        if sheet_disp:
            full_q = _find_question_wording(f"{stem_disp}, {sheet_disp}", question)
            if full_q != f"{stem_disp}, {sheet_disp}":
                return full_q
        stem_disp = _find_question_wording(stem_disp, question)
    if sheet_disp:
        return f"{stem_disp}, {sheet_disp}"
    return stem_disp


def display_names_for(
    sources: Sequence[tuple[str, str]],
    question: str = "",
) -> list[str]:
    """Resolve distinct display names for ``(file_or_stem, sheet)`` pairs."""
    base = [display_name(f, s, question=question) for f, s in sources]
    counts: dict[str, int] = {}
    for name in base:
        counts[name] = counts.get(name, 0) + 1
    if all(c == 1 for c in counts.values()):
        return base

    by_name: dict[str, list[int]] = {}
    for idx, name in enumerate(base):
        if counts[name] > 1:
            by_name.setdefault(name, []).append(idx)

    out = list(base)
    for name, idxs in by_name.items():
        raw_sheets: list[str] = []
        sheets_useful = True
        for idx in idxs:
            f_raw, s_raw = sources[idx]
            s_clean = " ".join((s_raw or "").strip().split())
            f_stem = _strip_stem(f_raw)
            if not s_clean or _norm_name(s_clean) == _norm_name(f_stem):
                sheets_useful = False
                break
            raw_sheets.append(s_clean)
        if sheets_useful and len(set(raw_sheets)) == len(idxs):
            for idx, s_clean in zip(idxs, raw_sheets, strict=True):
                out[idx] = f"{name} ({_format_sheet_display(s_clean)})"
        else:
            for pos, idx in enumerate(idxs, start=1):
                out[idx] = f"{name} ({pos})"
    return out


def _table_label(file_rel: str, sheet: str, table_name: str = "") -> str:
    stem = Path(file_rel).stem.strip() if file_rel else ""
    sheet_clean = (sheet or "").strip()
    if stem and sheet_clean:
        return f"{stem} / {sheet_clean}"
    return stem or sheet_clean or table_name


def _result_label(res: PrimitiveResult) -> str:
    return _table_label(res.file, res.sheet, res.table_name)


def _result_display_label(res: PrimitiveResult, question: str = "") -> str:
    if res.primitive == "table_compare_join":
        ta = res.metrics.get("table_a") if isinstance(res.metrics, Mapping) else None
        tb = res.metrics.get("table_b") if isinstance(res.metrics, Mapping) else None
        if isinstance(ta, Mapping) and isinstance(tb, Mapping):
            da = str(ta.get("display_name") or "").strip()
            db = str(tb.get("display_name") or "").strip()
            if da and db:
                return f"{da} vs {db}"
    return display_name(res.file or res.table_name, res.sheet, question=question)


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
        if _PARTIAL_QTY_RE.search(label) or _NON_ON_HAND_QTY_RE.search(label):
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
    disp_label = display_name(entry.file or entry.table_name, sheet_label, question=question)
    facts: list[Fact] = []
    dropped_facts: list[str] = []
    metrics: dict[str, Any] = {"display_name": disp_label}
    lim = max(1, int(top_k))

    # 1. Total rows
    _, cnt_rows = _run_sql(db, f"SELECT COUNT(*) FROM {q_tbl}")
    total_rows = int(cnt_rows[0][0]) if cnt_rows and cnt_rows[0][0] is not None else 0
    metrics["row_count"] = total_rows
    count_rel = 2.0 if _has_any_cue(q_low, ("how many", "count", "total", "rows")) else 0.8
    facts.append(
        Fact(
            kind="row_count",
            text=f"{disp_label} has {total_rows} rows",
            numbers=(float(total_rows),),
            entities=(disp_label,),
            relevance=count_rel,
            magnitude=float(total_rows),
            source_file=entry.file,
            source_label=disp_label,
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


def _discover_join_key(
    db: Path | str,
    entry_a: TableEntry,
    entry_b: TableEntry,
) -> tuple[ColumnInfo, ColumnInfo, int, float] | None:
    """Find the best shared TEXT entity key column pair between two tables."""

    def _candidates(entry: TableEntry) -> list[ColumnInfo]:
        cands = [
            c
            for c in entry.columns
            if c.sqltype == "TEXT"
            and "date" not in c.roles
            and not ("status" in c.roles and "key" not in c.roles)
        ]
        return cands or [c for c in entry.columns if c.sqltype == "TEXT" and "date" not in c.roles]

    cands_a = _candidates(entry_a)
    cands_b = _candidates(entry_b)
    if not cands_a or not cands_b:
        return None

    def _load_norm_sets(entry: TableEntry, cols: Sequence[ColumnInfo]) -> dict[str, set[str]]:
        q_tbl = _quote_ident(entry.table_name)
        out: dict[str, set[str]] = {}
        for col in cols:
            qc = _quote_ident(col.column)
            _, rows = _run_sql(
                db,
                f"SELECT DISTINCT {qc} FROM {q_tbl} "
                f"WHERE {qc} IS NOT NULL AND TRIM(CAST({qc} AS TEXT)) != '' LIMIT 20000",
                max_rows=20_000,
            )
            normed = {_norm_name(str(r[0])) for r in rows if r[0] is not None}
            out[col.column] = {v for v in normed if v}
        return out

    sets_a = _load_norm_sets(entry_a, cands_a)
    sets_b = _load_norm_sets(entry_b, cands_b)

    best: tuple[tuple[int, int, int, float, str, str], ColumnInfo, ColumnInfo, int, float] | None
    best = None
    for ca in cands_a:
        sa = sets_a.get(ca.column, set())
        if not sa:
            continue
        la = f"{ca.column.replace('_', ' ')} {ca.original_header}"
        pref_a = int("key" in ca.roles or bool(_KEY_HEADER_PREF_RE.search(la)))
        name_a = int(bool(_NAME_KEY_PREF_RE.search(la)))
        for cb in cands_b:
            sb = sets_b.get(cb.column, set())
            if not sb:
                continue
            overlap = len(sa & sb)
            if overlap < 5:
                continue
            union = len(sa | sb)
            jaccard = overlap / union if union > 0 else 0.0
            if jaccard < 0.02:
                continue
            lb = f"{cb.column.replace('_', ' ')} {cb.original_header}"
            pref_b = int("key" in cb.roles or bool(_KEY_HEADER_PREF_RE.search(lb)))
            name_b = int(bool(_NAME_KEY_PREF_RE.search(lb)))
            score = (
                -(pref_a + pref_b),
                -overlap,
                -(name_a + name_b),
                -jaccard,
                ca.column,
                cb.column,
            )
            if best is None or score < best[0]:
                best = (score, ca, cb, overlap, jaccard)

    if best is None:
        return None
    return best[1], best[2], best[3], best[4]


def _resolve_value_spec(
    db: Path | str, entry: TableEntry
) -> tuple[str, str, str | None, str] | None:
    """Return ``(kind, col1, col2_or_none, label)`` for a table's total-value calculation."""
    q_tbl = _quote_ident(entry.table_name)
    num_cols = [
        c
        for c in entry.columns
        if c.sqltype in ("INTEGER", "REAL", "NUMERIC", "FLOAT", "INT")
        and not _is_identifier_measure_col(db, q_tbl, c)
    ]
    for col in num_cols:
        label = f"{col.column.replace('_', ' ')} {col.original_header}"
        if _EXPLICIT_VALUE_COL_RE.search(label) and not re.search(r"\bunit\b", label, re.I):
            return ("column", col.column, None, col.original_header)

    qty_cols = [c for c in num_cols if "quantity" in c.roles]
    qty_col = _pick_threshold_qty_column(qty_cols)
    if qty_col is None:
        return None
    price_cols = [c for c in num_cols if "price" in c.roles]
    cost_cols = [c for c in num_cols if "cost" in c.roles]
    unit_col = price_cols[0] if price_cols else (cost_cols[0] if cost_cols else None)
    if unit_col is None:
        return None
    return (
        "product",
        qty_col.column,
        unit_col.column,
        f"{qty_col.original_header} * {unit_col.original_header}",
    )


def _is_on_hand_quantity_col(col: ColumnInfo) -> bool:
    if "quantity" not in col.roles:
        return False
    label = f"{col.column.replace('_', ' ')} {col.original_header}"
    return not (_PARTIAL_QTY_RE.search(label) or _NON_ON_HAND_QTY_RE.search(label))


def _effective_gap_role(col: ColumnInfo, matched_role: str) -> str:
    label = f"{col.column.replace('_', ' ')} {col.original_header}"
    if matched_role == "price" or "price" in col.roles:
        return "price"
    if _EXPLICIT_VALUE_COL_RE.search(label) and not re.search(r"\bunit\b", label, re.I):
        return "value"
    if matched_role == "cost" or "cost" in col.roles:
        return "cost"
    if _is_on_hand_quantity_col(col):
        return "quantity"
    return "other"


def _compare_role_priority(eff_role: str, question: str) -> int:
    q = question or ""
    has_price = _COMPARE_PRICE_CUE_RE.search(q) is not None
    has_cost = _COMPARE_COST_CUE_RE.search(q) is not None
    has_value = _COMPARE_VALUE_CUE_RE.search(q) is not None
    has_qty = _COMPARE_QTY_CUE_RE.search(q) is not None

    if has_price:
        order = {"price": 0, "cost": 1, "value": 2, "quantity": 3}
    elif has_cost:
        order = {"cost": 0, "price": 1, "value": 2, "quantity": 3}
    elif has_value:
        order = {
            "value": 0,
            "quantity": 1 if has_qty else 3,
            "price": 2 if has_qty else 1,
            "cost": 3 if has_qty else 2,
        }
    elif has_qty:
        order = {"quantity": 0, "price": 1, "cost": 2, "value": 3}
    else:
        order = {"price": 0, "cost": 1, "value": 2, "quantity": 3}
    return order.get(eff_role, 9)


def _humanize_column_header(header: str) -> str:
    raw = re.sub(r"[_\-]+", " ", (header or "").strip())
    tokens = [t for t in raw.split() if t]
    if not tokens:
        return "value"
    out = [t if (t.isupper() and len(t) <= 4 and t.isalpha()) else t.lower() for t in tokens]
    return " ".join(out)


def _format_compare_gap_text(
    eff_role: str,
    col_header: str,
    disp_a: str,
    disp_b: str,
    a_lt_b: int,
    b_lt_a: int,
    equal: int,
    n_shared: int,
    median_gap: float,
) -> tuple[str, str]:
    """Build metric-specific compare_gap sentence and humanized column name."""
    eq_part = f", with {equal} equal" if equal > 0 else ""
    med_str = _fmt_num(abs(median_gap))
    col_disp = _humanize_column_header(col_header)

    if eff_role in ("price", "cost"):
        if b_lt_a > a_lt_b:
            win_lbl, win_cnt, lose_lbl, lose_cnt = disp_b, b_lt_a, disp_a, a_lt_b
        else:
            win_lbl, win_cnt, lose_lbl, lose_cnt = disp_a, a_lt_b, disp_b, b_lt_a
        metric_word = "price" if eff_role == "price" else "cost"
        text = (
            f"{win_lbl} is cheaper on {win_cnt} of the {n_shared} products "
            f"both carry, {lose_lbl} on {lose_cnt}{eq_part}; "
            f"the typical {metric_word} gap is about {med_str}%"
        )
        return text, col_disp

    # For non-price/cost roles, va > vb (b_lt_a) means side A holds more / is higher.
    if a_lt_b > b_lt_a:
        hi_lbl, hi_cnt, lo_lbl, lo_cnt = disp_b, a_lt_b, disp_a, b_lt_a
    else:
        hi_lbl, hi_cnt, lo_lbl, lo_cnt = disp_a, b_lt_a, disp_b, a_lt_b

    if eff_role == "value":
        text = (
            f"{hi_lbl} holds more stock value on {hi_cnt} of the {n_shared} shared products, "
            f"{lo_lbl} on {lo_cnt}{eq_part}; the typical gap is about {med_str}%"
        )
    elif eff_role == "quantity":
        text = (
            f"{hi_lbl} holds more units on {hi_cnt} of the {n_shared} shared products, "
            f"{lo_lbl} on {lo_cnt}{eq_part}; the typical gap is about {med_str}%"
        )
    else:
        text = (
            f"{hi_lbl} is higher on {hi_cnt} of the {n_shared} shared products for {col_disp}, "
            f"{lo_lbl} on {lo_cnt}{eq_part}; the typical gap is about {med_str}%"
        )
    return text, col_disp


def _gap_col_overlap_count(
    ca: ColumnInfo,
    cb: ColumnInfo,
    eff_role: str,
    question: str,
) -> int:
    if not question:
        return 0
    q_stems = _content_stems(question, exclude=_STOPWORDS)
    if not q_stems:
        return 0
    col_text = (
        f"{ca.original_header} {ca.column.replace('_', ' ')} "
        f"{cb.original_header} {cb.column.replace('_', ' ')}"
    )
    col_stems_full = _content_stems(col_text, exclude=_STOPWORDS)
    col_stems = _content_stems(col_text, exclude=_COL_GENERIC_MODIFIERS)
    if not col_stems:
        col_stems = col_stems_full
    hits = set(q_stems & col_stems)
    if eff_role == "quantity":
        q_has_qty = (
            bool(q_stems & _QTY_SYNONYMS)
            or ("on hand" in _norm_name(question))
            or (_COMPARE_QTY_CUE_RE.search(question) is not None)
        )
        c_has_qty = bool(col_stems_full & _QTY_SYNONYMS) or ("on hand" in _norm_name(col_text))
        if q_has_qty and c_has_qty:
            hits.add("quantity")
    elif eff_role == "value" and _COMPARE_VALUE_CUE_RE.search(question) is not None:
        hits.add("value")
    if hits:
        hits |= q_stems & col_stems_full
    return len(hits)


def _match_comparison_columns(
    db: Path | str,
    entry_a: TableEntry,
    entry_b: TableEntry,
) -> list[tuple[ColumnInfo, ColumnInfo, str]]:
    """Pair shared numeric comparison columns ordered: price, cost/value, then quantity."""

    def _num_cols(entry: TableEntry) -> list[ColumnInfo]:
        q_tbl = _quote_ident(entry.table_name)
        return [
            c
            for c in entry.columns
            if c.sqltype in ("INTEGER", "REAL", "NUMERIC", "FLOAT", "INT")
            and "threshold" not in c.roles
            and not _is_identifier_measure_col(db, q_tbl, c)
        ]

    nums_a = _num_cols(entry_a)
    nums_b = _num_cols(entry_b)
    pairs: list[tuple[ColumnInfo, ColumnInfo, str]] = []
    used_a: set[str] = set()
    used_b: set[str] = set()

    for role in ("price", "cost", "quantity"):
        ra = [c for c in nums_a if role in c.roles and c.column not in used_a]
        rb = [c for c in nums_b if role in c.roles and c.column not in used_b]
        if role == "quantity":
            ra = [c for c in ra if _is_on_hand_quantity_col(c)]
            rb = [c for c in rb if _is_on_hand_quantity_col(c)]
        if not ra or not rb:
            continue
        if role == "quantity" and (len(ra) > 1 or len(rb) > 1):
            pa = _pick_threshold_qty_column(ra)
            pb = _pick_threshold_qty_column(rb)
            if pa is not None and pb is not None:
                pairs.append((pa, pb, role))
                used_a.add(pa.column)
                used_b.add(pb.column)
                continue
        for ca in ra:
            na = _norm_name(ca.original_header)
            exact = next(
                (
                    cb
                    for cb in rb
                    if cb.column not in used_b and _norm_name(cb.original_header) == na
                ),
                None,
            )
            if exact is not None:
                pairs.append((ca, exact, role))
                used_a.add(ca.column)
                used_b.add(exact.column)
        rem_a = [c for c in ra if c.column not in used_a]
        rem_b = [c for c in rb if c.column not in used_b]
        for ca, cb in zip(rem_a, rem_b, strict=False):
            pairs.append((ca, cb, role))
            used_a.add(ca.column)
            used_b.add(cb.column)

    for ca in nums_a:
        if ca.column in used_a:
            continue
        na = _norm_name(ca.original_header)
        cb = next(
            (x for x in nums_b if x.column not in used_b and _norm_name(x.original_header) == na),
            None,
        )
        if cb is not None:
            role = _effective_gap_role(ca, "")
            pairs.append((ca, cb, role))
            used_a.add(ca.column)
            used_b.add(cb.column)
    return pairs


def _parse_sensitivity_cues(question: str) -> tuple[float, float] | None:
    """Extract ``(shift_pct, cap_pct)`` when the question specifies a percentage change."""
    q = question or ""
    m = _COMPARE_SHIFT_VERB_PCT_RE.search(q) or _COMPARE_PCT_NOUN_RE.search(q)
    if m is None:
        return None
    raw_pct = float(m.group("pct"))
    verb = (m.group("verb") or "").lower()
    if verb in ("drop", "cut", "lower", "reduce", "decrease", "reduction"):
        shift_pct = -abs(raw_pct)
    else:
        shift_pct = raw_pct

    shift_span = m.span("pct")
    cap_pct: float | None = None
    for cm in _COMPARE_CAP_RE.finditer(q):
        grp = "pct" if cm.group("pct") is not None else "pct2"
        if cm.span(grp) == shift_span:
            continue
        cap_pct = float(cm.group(grp))
        break
    if cap_pct is None:
        cap_pct = 12.0 if _POLICY_BAND_RE.search(q) else 0.0
    return shift_pct, cap_pct


def _fetch_compare_side(
    db: Path | str,
    entry: TableEntry,
    key_col: ColumnInfo,
    extra_num_cols: Sequence[ColumnInfo],
    date_col: ColumnInfo | None,
    value_spec: tuple[str, str, str | None, str] | None,
) -> dict[str, Any]:
    """Fetch up to 20,000 rows via ``sheet_sql.run_readonly_sql`` and index by normalised key."""
    sel_cols: list[str] = [key_col.column]
    for c in extra_num_cols:
        if c.column not in sel_cols:
            sel_cols.append(c.column)
    if date_col is not None and date_col.column not in sel_cols:
        sel_cols.append(date_col.column)
    if value_spec is not None:
        for vc in (value_spec[1], value_spec[2]):
            if vc is not None and vc not in sel_cols:
                sel_cols.append(vc)

    col_idx = {name: i for i, name in enumerate(sel_cols)}
    select_list = ", ".join(_quote_ident(c) for c in sel_cols)
    q_tbl = _quote_ident(entry.table_name)
    _, rows = _run_sql(db, f"SELECT {select_list} FROM {q_tbl} LIMIT 20000", max_rows=20_000)

    display_names: dict[str, str] = {}
    num_lists: dict[str, dict[str, list[float]]] = {}
    dates_map: dict[str, str] = {}
    row_values_by_key: dict[str, float] = {}
    total_value = 0.0

    def _to_float(val: Any) -> float | None:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
        except (ValueError, TypeError):
            return None
        return f if math.isfinite(f) else None

    for row in rows:
        raw_key = row[0]
        if raw_key is None:
            continue
        raw_str = str(raw_key).strip()
        k_norm = _norm_name(raw_str)
        if not k_norm:
            continue
        display_names.setdefault(k_norm, raw_str)
        k_nums = num_lists.setdefault(k_norm, {})
        for c in extra_num_cols:
            fv = _to_float(row[col_idx[c.column]])
            if fv is not None:
                k_nums.setdefault(c.column, []).append(fv)

        if date_col is not None:
            parsed_d = _parse_iso_date_val(row[col_idx[date_col.column]])
            if parsed_d is not None:
                iso = parsed_d.isoformat()
                if k_norm not in dates_map or iso < dates_map[k_norm]:
                    dates_map[k_norm] = iso

        if value_spec is not None:
            v_kind, vc1, vc2, _ = value_spec
            f1 = _to_float(row[col_idx[vc1]])
            if v_kind == "column":
                rv = f1 if f1 is not None else 0.0
            else:
                f2 = _to_float(row[col_idx[vc2]]) if vc2 is not None else None
                rv = (f1 * f2) if (f1 is not None and f2 is not None) else 0.0
            total_value += rv
            row_values_by_key[k_norm] = row_values_by_key.get(k_norm, 0.0) + rv

    col_roles = {c.column: c.roles for c in extra_num_cols}
    agg_nums: dict[str, dict[str, float]] = {}
    for k_norm, col_map in num_lists.items():
        agg_nums[k_norm] = {}
        for cname, vals in col_map.items():
            if not vals:
                continue
            roles = col_roles.get(cname, ())
            if "quantity" in roles and "price" not in roles and "cost" not in roles:
                agg_nums[k_norm][cname] = sum(vals)
            else:
                agg_nums[k_norm][cname] = sum(vals) / len(vals)

    return {
        "keys": set(display_names),
        "display_names": display_names,
        "nums": agg_nums,
        "dates": dates_map,
        "row_values": row_values_by_key,
        "total_value": total_value,
    }


def _find_named_lookup_keys(
    question: str,
    keys_all: set[str],
    entry_a: TableEntry,
    entry_b: TableEntry,
    top_k: int,
) -> list[str]:
    """Match >=2-token item phrases named in ``question`` against discovered entity keys."""
    q_norm = _norm_name(question)
    if not q_norm or not keys_all:
        return []
    q_padded = f" {q_norm} "
    table_name_toks = set(
        _norm_name(
            f"{_file_stem_name(entry_a)} {entry_a.sheet} {_file_stem_name(entry_b)} {entry_b.sheet}"
        ).split()
    )
    q_phrases = [
        p
        for p in _extract_entity_phrases(question)
        if not (set(p.split()) <= (table_name_toks | _GENERIC_ENTITY_WORDS))
    ]
    candidates: list[tuple[int, int, str]] = []
    for k_norm in keys_all:
        k_toks = k_norm.split()
        if len(k_toks) >= 2 and f" {k_norm} " in q_padded:
            candidates.append((1, len(k_norm), k_norm))
            continue
        k_padded = f" {k_norm} "
        for phrase in q_phrases:
            if f" {phrase} " in k_padded:
                candidates.append((0, len(phrase), k_norm))
                break
    candidates.sort(key=lambda t: (-t[0], -t[1], t[2]))
    chosen: list[str] = []
    for _, _, k_norm in candidates:
        if any(k_norm in prev or prev in k_norm for prev in chosen):
            continue
        chosen.append(k_norm)
        if len(chosen) >= top_k:
            break
    return chosen


def _lookup_side_summary(
    k_norm: str,
    present: bool,
    side_data: dict[str, Any],
    label: str,
    q_col: ColumnInfo | None,
    p_col: ColumnInfo | None,
    d_col: ColumnInfo | None,
) -> tuple[str, dict[str, Any] | None, list[float], list[str]]:
    if not present:
        return f"not found in {label}", None, [], []
    info: dict[str, Any] = {}
    parts: list[str] = []
    nums: list[float] = []
    ents: list[str] = []
    nums_k = side_data["nums"].get(k_norm, {})
    if q_col is not None and q_col.column in nums_k:
        qv = float(nums_k[q_col.column])
        info["qty"] = qv
        parts.append(f"qty {_fmt_num(qv)}")
        nums.append(qv)
    if p_col is not None and p_col.column in nums_k:
        pv = float(nums_k[p_col.column])
        info["price"] = pv
        parts.append(f"{p_col.original_header} {_fmt_num(pv)}")
        nums.append(pv)
        ents.append(p_col.original_header)
    if d_col is not None and k_norm in side_data["dates"]:
        dv = side_data["dates"][k_norm]
        info["date"] = dv
        parts.append(f"date {dv}")
        ents.append(dv)
    summary = f"{label} " + (", ".join(parts) if parts else "present")
    return summary, info, nums, ents


def table_compare_join(
    db: Path | str,
    table_a: TableEntry | Mapping[str, Any],
    table_b: TableEntry | Mapping[str, Any],
    question: str,
    report_date: str | dt.date | None,
    top_k: int = 5,
) -> PrimitiveResult:
    """Compare two tables via key discovery, side-by-side rollups, inner/anti-join, and lookup.

    Reuses ``table_rollup`` for per-table status/date/threshold facts, discovers the best
    shared TEXT entity key (requiring ``overlap >= 5`` and ``Jaccard >= 0.02``), computes
    a<b / b<a / equal counts, mean/median/min/max relative gaps ``(a-b)/b``, anti-join
    exclusive counts and value shares, top-K gap items, entity-level lookups, and optional
    uniform-shift sensitivity when the question specifies a percentage change.
    """
    entry_a = _ensure_table_entry(table_a)
    entry_b = _ensure_table_entry(table_b)
    rep_a = _resolve_report_date(report_date, entry_a).isoformat()
    rep_b = _resolve_report_date(report_date, entry_b).isoformat()
    lim = max(1, int(top_k))

    sheet_a = entry_a.sheet or entry_a.table_name
    sheet_b = entry_b.sheet or entry_b.table_name
    label_a = _table_label(entry_a.file, sheet_a, entry_a.table_name)
    label_b = _table_label(entry_b.file, sheet_b, entry_b.table_name)
    disp_a, disp_b = display_names_for(
        [
            (entry_a.file or entry_a.table_name, sheet_a),
            (entry_b.file or entry_b.table_name, sheet_b),
        ],
        question=question,
    )
    both_files = tuple(dict.fromkeys(f for f in (entry_a.file, entry_b.file) if f))

    q_tokens = _domain_tokens(question)
    matched = tuple(
        dict.fromkeys(
            [
                *_table_query_overlap(entry_a, q_tokens, question),
                *_table_query_overlap(entry_b, q_tokens, question),
            ]
        )
    )

    roll_a = table_rollup(db, entry_a, question, rep_a, top_k=lim)
    roll_b = table_rollup(db, entry_b, question, rep_b, top_k=lim)
    val_spec_a = _resolve_value_spec(db, entry_a)
    val_spec_b = _resolve_value_spec(db, entry_b)

    want_cat = (
        _CATEGORY_CUE_RE.search(question or "") is not None
        or _GROUP_FACT_CUE_RE.search(question or "") is not None
    )

    facts: list[Fact] = []
    dropped_facts: list[str] = [*roll_a.dropped_facts, *roll_b.dropped_facts]

    def _append_side_facts(roll: PrimitiveResult, entry: TableEntry, disp: str) -> None:
        for f in roll.facts:
            if f.kind == "group_rollup" and not want_cat:
                continue
            facts.append(
                Fact(
                    kind=f.kind,
                    text=f.text,
                    numbers=f.numbers,
                    entities=f.entities,
                    relevance=f.relevance,
                    magnitude=f.magnitude,
                    role=f.role,
                    source_file=entry.file,
                    source_label=disp,
                    covered_files=(entry.file,) if entry.file else (),
                )
            )

    _append_side_facts(roll_a, entry_a, disp_a)
    _append_side_facts(roll_b, entry_b, disp_b)

    facts.append(
        Fact(
            kind="compare_sizes",
            text=f"{disp_a} lists {roll_a.row_count} items, {disp_b} {roll_b.row_count}",
            numbers=(float(roll_a.row_count), float(roll_b.row_count)),
            entities=(disp_a, disp_b),
            relevance=3.6,
            magnitude=float(roll_a.row_count + roll_b.row_count),
            role="compare",
            source_label=f"{disp_a} vs {disp_b}",
            covered_files=both_files,
        )
    )

    metrics: dict[str, Any] = {
        "table_a": {
            "table_name": entry_a.table_name,
            "file": entry_a.file,
            "sheet": sheet_a,
            "label": label_a,
            "display_name": disp_a,
            "row_count": roll_a.row_count,
        },
        "table_b": {
            "table_name": entry_b.table_name,
            "file": entry_b.file,
            "sheet": sheet_b,
            "label": label_b,
            "display_name": disp_b,
            "row_count": roll_b.row_count,
        },
    }

    key_pair = _discover_join_key(db, entry_a, entry_b)
    if key_pair is None:
        side_totals: list[tuple[str, str, float]] = []
        for side_key, entry, disp, val_spec in (
            ("table_a", entry_a, disp_a, val_spec_a),
            ("table_b", entry_b, disp_b, val_spec_b),
        ):
            if val_spec is None:
                continue
            q_tbl = _quote_ident(entry.table_name)
            v_kind, vc1, vc2, _ = val_spec
            if v_kind == "column":
                sql_v = f"SELECT SUM(COALESCE({_quote_ident(vc1)}, 0.0)) FROM {q_tbl}"
            else:
                sql_v = (
                    f"SELECT SUM(COALESCE({_quote_ident(vc1)}, 0.0) * "
                    f"COALESCE({_quote_ident(vc2 or vc1)}, 0.0)) FROM {q_tbl}"
                )
            _, v_rows = _run_sql(db, sql_v)
            tot_v = float(v_rows[0][0] or 0.0) if v_rows else 0.0
            metrics[side_key]["total_value"] = tot_v
            side_totals.append((entry.file, disp, tot_v))
        if len(side_totals) == 2:
            tot_a_v = side_totals[0][2]
            tot_b_v = side_totals[1][2]
            facts.append(
                Fact(
                    kind="side_total_value",
                    text=(
                        f"{disp_a} holds about {_fmt_num(tot_a_v)} in stock value "
                        f"against {disp_b}'s {_fmt_num(tot_b_v)}"
                    ),
                    numbers=(tot_a_v, tot_b_v),
                    entities=(disp_a, disp_b),
                    relevance=2.2,
                    magnitude=max(abs(tot_a_v), abs(tot_b_v)),
                    role="cost",
                    source_label=f"{disp_a} vs {disp_b}",
                    covered_files=both_files,
                )
            )
        elif len(side_totals) == 1:
            f_path, disp_s, tot_v = side_totals[0]
            facts.append(
                Fact(
                    kind="side_total_value",
                    text=f"{disp_s} holds about {_fmt_num(tot_v)} in stock value",
                    numbers=(tot_v,),
                    entities=(disp_s,),
                    relevance=2.1,
                    magnitude=abs(tot_v),
                    role="cost",
                    source_file=f_path,
                    source_label=disp_s,
                    covered_files=(f_path,) if f_path else (),
                )
            )
        metrics["key_discovery"] = {"found": False}
        return PrimitiveResult(
            primitive="table_compare_join",
            table_name=f"{entry_a.table_name}__vs__{entry_b.table_name}",
            file=entry_a.file,
            sheet=f"{sheet_a} vs {sheet_b}",
            report_date=rep_a,
            row_count=roll_a.row_count + roll_b.row_count,
            facts=tuple(facts),
            metrics=metrics,
            matched_tokens=matched,
            dropped_facts=tuple(dropped_facts),
            extra_files=both_files,
        )

    key_a, key_b, key_overlap, key_jaccard = key_pair
    metrics["key_discovery"] = {
        "found": True,
        "column_a": key_a.column,
        "column_b": key_b.column,
        "header_a": key_a.original_header,
        "header_b": key_b.original_header,
        "overlap_count": key_overlap,
        "jaccard": round(key_jaccard, 6),
    }

    comp_pairs = _match_comparison_columns(db, entry_a, entry_b)
    qty_a = _pick_threshold_qty_column([c for c in entry_a.columns if "quantity" in c.roles])
    qty_b = _pick_threshold_qty_column([c for c in entry_b.columns if "quantity" in c.roles])
    price_a = next((c for c in entry_a.columns if "price" in c.roles), None) or next(
        (c for c in entry_a.columns if "cost" in c.roles), None
    )
    price_b = next((c for c in entry_b.columns if "price" in c.roles), None) or next(
        (c for c in entry_b.columns if "cost" in c.roles), None
    )
    date_a = _pick_date_column(entry_a)
    date_b = _pick_date_column(entry_b)

    cols_a_fetch = [ca for ca, _, _ in comp_pairs]
    for extra in (qty_a, price_a):
        if extra is not None and extra not in cols_a_fetch:
            cols_a_fetch.append(extra)
    cols_b_fetch = [cb for _, cb, _ in comp_pairs]
    for extra in (qty_b, price_b):
        if extra is not None and extra not in cols_b_fetch:
            cols_b_fetch.append(extra)

    side_a = _fetch_compare_side(db, entry_a, key_a, cols_a_fetch, date_a, val_spec_a)
    side_b = _fetch_compare_side(db, entry_b, key_b, cols_b_fetch, date_b, val_spec_b)

    if val_spec_a is not None:
        metrics["table_a"]["total_value"] = float(side_a["total_value"])
    if val_spec_b is not None:
        metrics["table_b"]["total_value"] = float(side_b["total_value"])
    if val_spec_a is not None and val_spec_b is not None:
        tot_a = float(side_a["total_value"])
        tot_b = float(side_b["total_value"])
        facts.append(
            Fact(
                kind="side_total_value",
                text=(
                    f"{disp_a} holds about {_fmt_num(tot_a)} in stock value "
                    f"against {disp_b}'s {_fmt_num(tot_b)}"
                ),
                numbers=(tot_a, tot_b),
                entities=(disp_a, disp_b),
                relevance=2.2,
                magnitude=max(abs(tot_a), abs(tot_b)),
                role="cost",
                source_label=f"{disp_a} vs {disp_b}",
                covered_files=both_files,
            )
        )
    elif val_spec_a is not None:
        tot_a = float(side_a["total_value"])
        facts.append(
            Fact(
                kind="side_total_value",
                text=f"{disp_a} holds about {_fmt_num(tot_a)} in stock value",
                numbers=(tot_a,),
                entities=(disp_a,),
                relevance=2.1,
                magnitude=abs(tot_a),
                role="cost",
                source_file=entry_a.file,
                source_label=disp_a,
                covered_files=(entry_a.file,) if entry_a.file else (),
            )
        )
    elif val_spec_b is not None:
        tot_b = float(side_b["total_value"])
        facts.append(
            Fact(
                kind="side_total_value",
                text=f"{disp_b} holds about {_fmt_num(tot_b)} in stock value",
                numbers=(tot_b,),
                entities=(disp_b,),
                relevance=2.1,
                magnitude=abs(tot_b),
                role="cost",
                source_file=entry_b.file,
                source_label=disp_b,
                covered_files=(entry_b.file,) if entry_b.file else (),
            )
        )

    keys_a: set[str] = side_a["keys"]
    keys_b: set[str] = side_b["keys"]
    shared_keys = sorted(keys_a & keys_b)
    excl_a_keys = keys_a - keys_b
    excl_b_keys = keys_b - keys_a
    shared_count = len(shared_keys)
    exclusive_a = len(excl_a_keys)
    exclusive_b = len(excl_b_keys)

    join_metrics: dict[str, Any] = {
        "shared_count": shared_count,
        "exclusive_a": exclusive_a,
        "exclusive_b": exclusive_b,
        "comparisons": {},
    }
    if exclusive_a > 0 and exclusive_b > 0:
        antijoin_text = (
            f"{disp_a} carries {exclusive_a} products {disp_b} does not, "
            f"and {disp_b} carries {exclusive_b} {disp_a} does not ({shared_count} shared)"
        )
    elif exclusive_a > 0:
        antijoin_text = (
            f"{disp_a} carries {exclusive_a} products {disp_b} does not ({shared_count} shared)"
        )
    elif exclusive_b > 0:
        antijoin_text = (
            f"{disp_b} carries {exclusive_b} products {disp_a} does not ({shared_count} shared)"
        )
    else:
        antijoin_text = f"{disp_a} and {disp_b} share {shared_count} products with none exclusive"
    facts.append(
        Fact(
            kind="compare_counts",
            text=antijoin_text,
            numbers=(float(shared_count), float(exclusive_a), float(exclusive_b)),
            entities=(disp_a, disp_b, key_a.original_header),
            relevance=3.2,
            magnitude=float(shared_count),
            role="compare",
            source_label=f"{disp_a} vs {disp_b}",
            covered_files=both_files,
        )
    )

    if val_spec_a is not None or val_spec_b is not None:
        share_parts: list[str] = []
        share_nums: list[float] = []
        if val_spec_a is not None:
            tot_a = float(side_a["total_value"])
            excl_val_a = sum(side_a["row_values"].get(k, 0.0) for k in excl_a_keys)
            share_a = (100.0 * excl_val_a / tot_a) if tot_a > 0 else 0.0
            join_metrics["exclusive_value_a"] = excl_val_a
            join_metrics["exclusive_value_share_a_pct"] = share_a
            share_parts.append(
                f"{disp_a} {_fmt_num(excl_val_a)} ({_fmt_num(share_a)}% of {_fmt_num(tot_a)})"
            )
            share_nums.extend([excl_val_a, share_a, tot_a])
        if val_spec_b is not None:
            tot_b = float(side_b["total_value"])
            excl_val_b = sum(side_b["row_values"].get(k, 0.0) for k in excl_b_keys)
            share_b = (100.0 * excl_val_b / tot_b) if tot_b > 0 else 0.0
            join_metrics["exclusive_value_b"] = excl_val_b
            join_metrics["exclusive_value_share_b_pct"] = share_b
            share_parts.append(
                f"{disp_b} {_fmt_num(excl_val_b)} ({_fmt_num(share_b)}% of {_fmt_num(tot_b)})"
            )
            share_nums.extend([excl_val_b, share_b, tot_b])
        facts.append(
            Fact(
                kind="compare_antijoin_share",
                text=f"Exclusive value share ({disp_a} vs {disp_b}): {'; '.join(share_parts)}",
                numbers=tuple(share_nums),
                entities=(disp_a, disp_b),
                relevance=2.4,
                magnitude=max(share_nums, default=0.0),
                role="compare",
                source_label=f"{disp_a} vs {disp_b}",
                covered_files=both_files,
            )
        )

    comp_records: list[dict[str, Any]] = []
    for idx, (ca, cb, role) in enumerate(comp_pairs):
        a_lt_b = 0
        b_lt_a = 0
        equal = 0
        gaps: list[float] = []
        gap_records: list[dict[str, Any]] = []
        raw_pairs: list[tuple[float, float]] = []

        for k in shared_keys:
            va = side_a["nums"].get(k, {}).get(ca.column)
            vb = side_b["nums"].get(k, {}).get(cb.column)
            if va is None or vb is None:
                continue
            raw_pairs.append((va, vb))
            diff = va - vb
            if abs(diff) <= 1e-9:
                equal += 1
            elif va < vb:
                a_lt_b += 1
            else:
                b_lt_a += 1
            gap_pct = (100.0 * diff / vb) if abs(vb) > 1e-12 else None
            if gap_pct is not None:
                gaps.append(gap_pct)
            disp = side_a["display_names"].get(k) or side_b["display_names"].get(k) or k
            gap_records.append(
                {
                    "entity": disp,
                    "a": va,
                    "b": vb,
                    "abs_diff": abs(diff),
                    "gap_pct": gap_pct,
                }
            )

        if not raw_pairs:
            continue

        mean_gap = sum(gaps) / len(gaps) if gaps else 0.0
        median_gap = statistics.median(gaps) if gaps else 0.0
        min_gap = min(gaps) if gaps else 0.0
        max_gap = max(gaps) if gaps else 0.0
        gap_records.sort(key=lambda r: (-float(r["abs_diff"]), str(r["entity"])))
        top_gaps = gap_records[:lim]

        comp_entry = {
            "column_a": ca.column,
            "column_b": cb.column,
            "header_a": ca.original_header,
            "header_b": cb.original_header,
            "role": role,
            "compared_count": len(raw_pairs),
            "a_lt_b": a_lt_b,
            "b_lt_a": b_lt_a,
            "equal": equal,
            "mean_gap_pct": mean_gap,
            "median_gap_pct": median_gap,
            "min_gap_pct": min_gap,
            "max_gap_pct": max_gap,
            "top_gaps": top_gaps,
        }
        join_metrics["comparisons"][ca.column] = comp_entry

        eff_role_a = _effective_gap_role(ca, role)
        eff_role_b = _effective_gap_role(cb, role)
        eff_role = (
            eff_role_a
            if eff_role_a == eff_role_b
            else (eff_role_a if eff_role_a in ("price", "value", "cost") else "other")
        )
        overlap = _gap_col_overlap_count(ca, cb, eff_role, question)
        comp_records.append(
            {
                "idx": idx,
                "ca": ca,
                "cb": cb,
                "role": role,
                "eff_role": eff_role,
                "overlap": overlap,
                "max_abs_diff": float(top_gaps[0]["abs_diff"]) if top_gaps else 0.0,
                "raw_pairs": raw_pairs,
                "a_lt_b": a_lt_b,
                "b_lt_a": b_lt_a,
                "equal": equal,
                "mean_gap": mean_gap,
                "median_gap": median_gap,
                "min_gap": min_gap,
                "max_gap": max_gap,
                "top_gaps": top_gaps,
            }
        )

    eligible_comps = [
        c for c in comp_records if c["eff_role"] in ("price", "cost", "value", "quantity")
    ]
    overlapping_comps = [c for c in eligible_comps if c["overlap"] > 0]
    if overlapping_comps:
        selected_gap_comps = sorted(
            overlapping_comps,
            key=lambda c: (
                _compare_role_priority(str(c["eff_role"]), question),
                -int(c["overlap"]),
                -float(c["max_abs_diff"]),
                int(c["idx"]),
            ),
        )[:3]
    else:
        fallback_comps = [c for c in eligible_comps if c["eff_role"] in ("price", "value")]
        if not fallback_comps:
            fallback_comps = [c for c in eligible_comps if c["eff_role"] in ("cost", "quantity")]
        selected_gap_comps = sorted(
            fallback_comps,
            key=lambda c: (
                _compare_role_priority(str(c["eff_role"]), question),
                -float(c["max_abs_diff"]),
                int(c["idx"]),
            ),
        )[:3]

    primary_comp: tuple[ColumnInfo, ColumnInfo, str, list[tuple[float, float]]] | None = None
    fallback_rec = comp_records[0] if comp_records else None
    primary_rec = next(
        (c for c in selected_gap_comps if c["eff_role"] in ("price", "cost", "value")),
        selected_gap_comps[0] if selected_gap_comps else fallback_rec,
    )
    if primary_rec is not None:
        primary_comp = (
            primary_rec["ca"],
            primary_rec["cb"],
            str(primary_rec["eff_role"]),
            primary_rec["raw_pairs"],
        )
        join_metrics["primary_column"] = primary_rec["ca"].column

    for rank_idx, rec in enumerate(selected_gap_comps):
        ca = rec["ca"]
        cb = rec["cb"]
        eff_role = str(rec["eff_role"])
        raw_pairs = rec["raw_pairs"]
        a_lt_b = int(rec["a_lt_b"])
        b_lt_a = int(rec["b_lt_a"])
        equal = int(rec["equal"])
        mean_gap = float(rec["mean_gap"])
        median_gap = float(rec["median_gap"])
        min_gap = float(rec["min_gap"])
        max_gap = float(rec["max_gap"])
        top_gaps = rec["top_gaps"]

        gap_text, col_disp = _format_compare_gap_text(
            eff_role,
            ca.original_header or ca.column,
            disp_a,
            disp_b,
            a_lt_b,
            b_lt_a,
            equal,
            len(raw_pairs),
            median_gap,
        )
        gap_entities = [disp_a, disp_b, ca.original_header, cb.original_header]
        if col_disp and col_disp not in gap_entities:
            gap_entities.append(col_disp)

        rel_gap = 3.5 if rank_idx == 0 else 2.4
        facts.append(
            Fact(
                kind="compare_gap",
                text=gap_text,
                numbers=(
                    float(a_lt_b),
                    float(b_lt_a),
                    float(equal),
                    float(len(raw_pairs)),
                    mean_gap,
                    median_gap,
                    min_gap,
                    max_gap,
                ),
                entities=tuple(gap_entities),
                relevance=rel_gap,
                magnitude=float(len(raw_pairs)),
                role=eff_role,
                source_label=f"{disp_a} vs {disp_b}",
                covered_files=both_files,
            )
        )

        if top_gaps:
            top_parts = [
                f"{g['entity']} ({_fmt_num(float(g['a']))} vs {_fmt_num(float(g['b']))})"
                for g in top_gaps
            ]
            top_nums = [float(x) for g in top_gaps for x in (g["a"], g["b"])]
            top_ents = [str(g["entity"]) for g in top_gaps]
            facts.append(
                Fact(
                    kind="compare_top_gaps",
                    text=f"Largest {ca.original_header} gaps ({disp_a} vs {disp_b}): "
                    + ", ".join(top_parts),
                    numbers=tuple(top_nums),
                    entities=tuple([disp_a, disp_b, ca.original_header, *top_ents]),
                    relevance=2.3 if rank_idx == 0 else 1.6,
                    magnitude=float(top_gaps[0]["abs_diff"]),
                    role=eff_role,
                    source_label=f"{disp_a} vs {disp_b}",
                    covered_files=both_files,
                )
            )

    metrics["join"] = join_metrics

    # Entity-level lookup for named items in the question
    lookup_keys = _find_named_lookup_keys(question, keys_a | keys_b, entry_a, entry_b, lim)
    if lookup_keys:
        lookups: list[dict[str, Any]] = []
        for k_norm in lookup_keys:
            in_a = k_norm in keys_a
            in_b = k_norm in keys_b
            disp = (
                side_a["display_names"].get(k_norm) or side_b["display_names"].get(k_norm) or k_norm
            )
            lookup_nums: list[float] = []
            lookup_ents: list[str] = [disp, disp_a, disp_b]
            sum_a, info_a, nums_a_l, ents_a_l = _lookup_side_summary(
                k_norm, in_a, side_a, disp_a, qty_a, price_a, date_a
            )
            sum_b, info_b, nums_b_l, ents_b_l = _lookup_side_summary(
                k_norm, in_b, side_b, disp_b, qty_b, price_b, date_b
            )
            lookup_nums.extend(nums_a_l)
            lookup_nums.extend(nums_b_l)
            lookup_ents.extend(ents_a_l)
            lookup_ents.extend(ents_b_l)
            lookups.append(
                {
                    "entity": disp,
                    "in_a": in_a,
                    "in_b": in_b,
                    "a": info_a,
                    "b": info_b,
                }
            )
            facts.append(
                Fact(
                    kind="entity_lookup",
                    text=f"{disp}: {sum_a}; {sum_b}",
                    numbers=tuple(lookup_nums),
                    entities=tuple(dict.fromkeys(lookup_ents)),
                    relevance=4.0,
                    magnitude=max((abs(x) for x in lookup_nums), default=1.0),
                    role="compare",
                    source_label=f"{disp_a} vs {disp_b}",
                    covered_files=both_files,
                )
            )
        metrics["entity_lookups"] = lookups

    # Optional uniform-shift sensitivity ONLY when the question carries a percentage change
    sens = _parse_sensitivity_cues(question)
    if sens is not None and primary_comp is not None:
        shift_pct, cap_pct = sens
        p = shift_pct / 100.0
        cap = cap_pct / 100.0
        ca, cb, _, raw_pairs = primary_comp
        exceed_cnt = sum(1 for va, vb in raw_pairs if va * (1.0 + p) > vb * (1.0 + cap))
        base_exceed = sum(1 for va, vb in raw_pairs if va > vb * (1.0 + cap))
        metrics["sensitivity"] = {
            "shift_pct": shift_pct,
            "cap_pct": cap_pct,
            "column_a": ca.column,
            "column_b": cb.column,
            "compared_count": len(raw_pairs),
            "exceed_count": exceed_cnt,
            "baseline_exceed_count": base_exceed,
        }
        sign = "+" if shift_pct >= 0 else ""
        facts.append(
            Fact(
                kind="compare_sensitivity",
                text=(
                    f"With {sign}{_fmt_num(shift_pct)}% on {disp_a} "
                    f"vs +{_fmt_num(cap_pct)}% cap on {disp_b}, "
                    f"{exceed_cnt} of {len(raw_pairs)} shared items exceed cap"
                ),
                numbers=(
                    shift_pct,
                    cap_pct,
                    float(exceed_cnt),
                    float(len(raw_pairs)),
                    float(base_exceed),
                ),
                entities=(disp_a, disp_b, ca.original_header),
                relevance=3.8,
                magnitude=float(exceed_cnt),
                role="compare",
                source_label=f"{disp_a} vs {disp_b}",
                covered_files=both_files,
            )
        )

    return PrimitiveResult(
        primitive="table_compare_join",
        table_name=f"{entry_a.table_name}__vs__{entry_b.table_name}",
        file=entry_a.file,
        sheet=f"{sheet_a} vs {sheet_b}",
        report_date=rep_a,
        row_count=roll_a.row_count + roll_b.row_count,
        facts=tuple(facts),
        metrics=metrics,
        matched_tokens=matched,
        dropped_facts=tuple(dropped_facts),
        extra_files=both_files,
    )


_COURSE_CODE_STRICT_RE = re.compile(r"^[A-Za-z]{2,4}[-\s]?\d{2,4}[A-Za-z]?$")
_COURSE_CODE_FIND_RE = re.compile(r"\b([A-Za-z]{2,4}[-\s]?\d{2,4}[A-Za-z]?)\b")
_COURSE_ROW_LEAD_RE = re.compile(r"^([A-Za-z]{2,4}[-\s]?\d{2,4}[A-Za-z]?)\s+(.+)$")
_PREREQ_NONE_RE = re.compile(r"^(?:none|n/?a|nil|-|--|—|\(none\))$", re.IGNORECASE)
_PREREQ_CONDITION_CLAUSE_RE = re.compile(
    r"^(?:"
    r"(?:1st|2nd|3rd|4th|5th|first|second|third|fourth|fifth|junior|senior|graduating)"
    r"\s+(?:year\s+)?standing(?:\s+only)?"
    r"|(?:instructor|department|dept\.?|dean|chair|advisor|faculty)\s+"
    r"(?:consent|permission|approval)"
    r"|consent\s+of\s+(?:the\s+)?(?:instructor|chair|dean|department)"
    r"|permission|standing"
    r"|(?:>=|<=|>|<|at\s+least|min(?:imum)?(?:\s+of)?)\s*\d+(?:\.\d+)?\s*"
    r"(?:units?|credits?|cr|hours?|hrs?)?(?:\s+(?:earned|completed|required))?"
    r"|\d{2,4}(?:\.\d+)?\s*(?:units?|credits?|cr|hours?|hrs?)"
    r"(?:\s+(?:earned|completed|required))?"
    r"|(?:completion\s+of|completed|pass(?:ed|ing)?|enrolled\s+in|co-?requisite:?)"
    r"\s+[A-Za-z0-9][A-Za-z0-9 ,.&/\-]{1,50}"
    r")$",
    re.IGNORECASE,
)
_PREREQ_LIST_VALIDATE_RE = re.compile(
    r"^(?:\(?[A-Za-z]{2,4}[-\s]?\d{2,4}[A-Za-z]?\)?)"
    r"(?:\s*(?:,|;|/|&|\band(?:/or)?\b|\bor\b)\s*"
    r"\(?[A-Za-z]{2,4}[-\s]?\d{2,4}[A-Za-z]?\)?)*"
    r"(?:\s*(?:,|;|/|&|\band(?:/or)?\b|\bor\b))?$",
    re.IGNORECASE,
)
_UNITS_TOKEN_RE = re.compile(r"^(0\.5|\d{1,2}(?:\.[05])?)(?:\s*(?:units?|credits?|cr))?$", re.I)
_UNITS_INLINE_RE = re.compile(
    r"(?<!\S)(0\.5|\d{1,2}(?:\.[05])?)(?:\s*(?:units?|credits?|cr))?(?=\s|$)",
    re.IGNORECASE,
)
_TITLE_BAD_END_RE = re.compile(
    r"(?:>=|<=|>|<|[,;]|\b(?:and|or|at\s+least|min|minimum))\s*$",
    re.IGNORECASE,
)
_TRAILING_CONN_RE = re.compile(r"(?:,|;|/|&|\band(?:/or)?|\bor)\s*$", re.IGNORECASE)
_LEADING_CONN_RE = re.compile(r"^(?:and(?:/or)?|or|&)\s+", re.IGNORECASE)
# term patterns are tried in PRIORITY order: "Semester 2" before "2 Semester", so that in
# "Year 1 Semester 2" the digit that precedes the word (the YEAR) is never read as the term
_GROUP_TERM_WORD_FIRST_RE = re.compile(
    r"\b(semester|term|quarter|trimester)\s+(\d+(?!\s*(?:units?|credits?|cr\b))|summer|midyear"
    r"|fall|spring|winter)\b",
    re.IGNORECASE,
)
_GROUP_TERM_SEASON_FIRST_RE = re.compile(
    r"\b(summer|midyear|fall|spring|winter)\s+(semester|term|quarter|trimester)\b",
    re.IGNORECASE,
)
_GROUP_TERM_NUM_FIRST_RE = re.compile(
    r"(?<!year )(?<!year\t)\b(\d+)\s+(semester|term|quarter|trimester)\b",
    re.IGNORECASE,
)
_GROUP_YEAR_RE = re.compile(r"\b(?:year\s+(\d+)|(\d+)\s+year)\b", re.IGNORECASE)
_STATED_UNITS_RE = re.compile(
    r"\(?\s*(\d{1,4}(?:\.\d+)?)\s*(?:units?|credits?|cr)\s*\)?", re.IGNORECASE
)
_SUMMARY_HEAD_RE = re.compile(
    r"^\s*(?:grand\s+|overall\s+|curriculum\s+|program\s+|sub[-\s]*"
    r"|(?:semester|term|quarter|trimester|year)\s+)?"
    r"(?:sub[-\s]*total|total|sum)\b",
    re.IGNORECASE,
)
_SUMMARY_WORDS_TOTAL_RE = re.compile(
    r"^\s*[A-Za-z][A-Za-z0-9 ,.&/\-]{0,60}\btotal\s*[:\-]?\s*"
    r"(\d+(?:\.\d+)?)(?:\s*(?:units?|credits?|cr))?\s*$",
    re.IGNORECASE,
)
_SUMMARY_COURSES_ONLY_RE = re.compile(r"\btotal\s+courses\b|\bcourses\b", re.IGNORECASE)
_TABLE_COL_HEADER_RE = re.compile(
    r"\b(?:code|course)\b.*\b(?:units?|credits?|prereq\w*|description)\b", re.IGNORECASE
)
_NON_ROW_META_RE = re.compile(
    r"^\s*(?:page|table|figure|fig\.?|chapter|section)\s+\d+\b"
    r"|^\s*(?:appendix|annex)\b(?:\s+[A-Za-z0-9]{1,3}\b)?(?:\s*[-:–—.]|\s*$)"
    r"|^=+\s*page\s+\d+\b",
    re.IGNORECASE,
)
_DIAGRAM_HEADER_RE = re.compile(r"^\s*diagram\s+connections\s*\([^)]*\)\s*$", re.IGNORECASE)
_TITLE_WRAP_RE = re.compile(r"^[A-Za-z][A-Za-z0-9,&'()\- ]*$")
_UNPARSEABLE_PROSE_RE = re.compile(
    r"\b(?:unparseable|malformed|invalid|broken|corrupt|garbage|cannot|missing|unknown|error)\b",
    re.IGNORECASE,
)
_ORDINAL_MAP: dict[str, str] = {
    "first": "1",
    "1st": "1",
    "second": "2",
    "2nd": "2",
    "third": "3",
    "3rd": "3",
    "fourth": "4",
    "4th": "4",
    "fifth": "5",
    "5th": "5",
    "sixth": "6",
    "6th": "6",
}
_ORDINAL_WORD_RE = re.compile(
    r"\b(" + "|".join(_ORDINAL_MAP) + r")\b",
    re.IGNORECASE,
)
_ROMAN_MAP: dict[str, str] = {
    "i": "1",
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
}
_ROMAN_BEFORE_RE = re.compile(
    r"\b(I|II|III|IV|V|VI)\s+(?=(?:year|semester|term|quarter|trimester)\b)",
    re.IGNORECASE,
)
_ROMAN_AFTER_RE = re.compile(
    r"\b(year|semester|term|quarter|trimester)(\s+)(I|II|III|IV|V|VI)\b",
    re.IGNORECASE,
)
_DEGREE_TAIL_RE = re.compile(
    r",?\s*\b(?:Ph\.?D\.?|M\.?D\.?|M\.?B\.?A\.?|M\.?S\.?c?\.?|M\.?A\.?|B\.?S\.?"
    r"|C\.?P\.?A\.?|D\.?B\.?A\.?|Ed\.?D\.?|J\.?D\.?|LL\.?M\.?|CESO\s+[IVX]+"
    r"|D\.?Sc\.?|Fellow|Emeritus|Professor(?:\s+Emeritus)?)\b.*$",
    re.IGNORECASE,
)
_GRAPH_EXACT_FACT_KINDS: frozenset[str] = frozenset(
    {
        "graph_longest_chain",
        "graph_bottlenecks",
        "graph_fan",
        "graph_group_load",
        "graph_summary",
        "graph_cyclic",
        "graph_node_lookup",
        "tree_layers",
        "tree_layer_breakdown",
        "tree_spans",
        "tree_span_breakdown",
    }
)


def _norm_code_display(code: str) -> str:
    return re.sub(r"\s+", " ", (code or "").strip()).upper()


def _parse_group_header(
    line: str,
    current_year: str,
) -> tuple[str | None, str, float | None]:
    """Parse a curriculum group header line into ``(norm_group, new_year, stated_units)``."""
    if not re.search(r"\b(?:semester|term|quarter|trimester|year)\b", line, re.IGNORECASE):
        return None, current_year, None
    cleaned = _ORDINAL_WORD_RE.sub(lambda m: _ORDINAL_MAP[m.group(1).lower()], line)
    cleaned = _ROMAN_BEFORE_RE.sub(lambda m: f"{_ROMAN_MAP[m.group(1).lower()]} ", cleaned)
    cleaned = _ROMAN_AFTER_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{_ROMAN_MAP[m.group(3).lower()]}", cleaned
    )
    if len(cleaned.split()) > 9 or re.search(
        r"\bno\s+(?:summer|midyear|fall|spring|winter)\b", cleaned, re.IGNORECASE
    ):
        return None, current_year, None
    stated: float | None = None
    m_u = _STATED_UNITS_RE.search(cleaned)
    if m_u:
        with contextlib.suppress(ValueError):
            stated = float(m_u.group(1))
    m_yr = _GROUP_YEAR_RE.search(cleaned)
    year_str = f"Year {m_yr.group(1) or m_yr.group(2)}" if m_yr else ""
    t_kind = t_val = ""
    if m_w := _GROUP_TERM_WORD_FIRST_RE.search(cleaned):
        t_kind, t_val = m_w.group(1).title(), m_w.group(2).title()
    elif m_s := _GROUP_TERM_SEASON_FIRST_RE.search(cleaned):
        t_kind, t_val = m_s.group(2).title(), m_s.group(1).title()
    elif m_yn := re.search(
        r"\b\d+\s+year\s+(\d+)\s+(semester|term|quarter|trimester)\b", cleaned, re.IGNORECASE
    ):
        # "2nd Year 2nd Semester" (after ordinal folding "2 Year 2 Semester"): number-first year
        t_kind, t_val = m_yn.group(2).title(), m_yn.group(1)
    elif m_n := _GROUP_TERM_NUM_FIRST_RE.search(cleaned):
        t_kind, t_val = m_n.group(2).title(), m_n.group(1)
    m_tm = t_kind
    if not m_tm:
        if year_str and (m_season := re.search(r"\b(summer|midyear)\b", cleaned, re.IGNORECASE)):
            term_str = f"Term {m_season.group(1).title()}"
            return f"{year_str} {term_str}", year_str, stated
        if year_str and len(cleaned.split()) <= 6:
            return None, year_str, stated
        return None, current_year, None
    term_str = f"{t_kind} {t_val}"
    new_year = year_str or current_year
    full_group = f"{new_year} {term_str}".strip() if new_year else term_str
    return full_group, new_year, stated


def _parse_summary_line(line: str) -> tuple[bool, float | None]:
    """Return ``(is_summary, unit_total)`` for total/subtotal/summary rows."""
    if m_wt := _SUMMARY_WORDS_TOTAL_RE.match(line):
        if _COURSE_ROW_LEAD_RE.match(line):
            return False, None
        has_units = bool(re.search(r"\b(?:units?|credits?|cr)\b", line, re.IGNORECASE))
        if _SUMMARY_COURSES_ONLY_RE.search(line) and not has_units:
            return True, None
        with contextlib.suppress(ValueError):
            return True, float(m_wt.group(1))
        return True, None
    if not _SUMMARY_HEAD_RE.match(line):
        return False, None
    has_units = bool(re.search(r"\b(?:units?|credits?|cr)\b", line, re.IGNORECASE))
    if m_explicit := re.search(
        r"(?:total|subtotal|sum)\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*(?:units?|credits?|cr)\b",
        line,
        re.IGNORECASE,
    ):
        with contextlib.suppress(ValueError):
            return True, float(m_explicit.group(1))
    if _SUMMARY_COURSES_ONLY_RE.search(line) and not has_units:
        return True, None
    nums = re.findall(r"\b(\d+(?:\.\d+)?)\b", line)
    if len(nums) == 1:
        with contextlib.suppress(ValueError):
            return True, float(nums[0])
    return True, None


def _is_valid_prereq_text(raw: str) -> bool:
    s = (raw or "").strip()
    if not s:
        return True
    if (
        _PREREQ_NONE_RE.match(s)
        or _PREREQ_CONDITION_CLAUSE_RE.match(s)
        or _PREREQ_LIST_VALIDATE_RE.match(s)
    ):
        return True
    if _LEADING_CONN_RE.match(s):
        return False
    chunks = [
        c.strip(" ()") for c in re.split(r"\s*(?:,|;|/|&|\band(?:/or)?\b|\bor\b)\s*", s, flags=re.I)
    ]
    non_empty = [c for c in chunks if c]
    if not non_empty:
        return False
    has_meaningful = False
    for chunk in non_empty:
        if _PREREQ_NONE_RE.match(chunk):
            continue
        if _PREREQ_LIST_VALIDATE_RE.match(chunk) or _PREREQ_CONDITION_CLAUSE_RE.match(chunk):
            has_meaningful = True
        else:
            return False
    return has_meaningful


def _parse_prereq_expr(
    raw: str,
    target_id: str,
) -> tuple[list[str], list[AltPrereqGroup], str]:
    s = (raw or "").strip()
    if not s or _PREREQ_NONE_RE.match(s):
        return [], [], ""
    if not _COURSE_CODE_FIND_RE.search(s):
        return [], [], s
    s = re.sub(r"\band\s*/\s*or\b", " or ", s, flags=re.IGNORECASE)
    s = _TRAILING_CONN_RE.sub("", s).strip()
    if not s:
        return [], [], ""
    if s.startswith("(") and s.endswith(")") and s.count("(") == 1 and s.count(")") == 1:
        s = s[1:-1].strip()
    chunks = [c.strip(" ()") for c in re.split(r"\s*(?:,|;|/|&|\band\b)\s*", s, flags=re.I)]
    req_ids: list[str] = []
    alts: list[AltPrereqGroup] = []
    cond_parts: list[str] = []
    for chunk in chunks:
        if not chunk or _PREREQ_NONE_RE.match(chunk):
            continue
        codes = _COURSE_CODE_FIND_RE.findall(chunk)
        if not codes:
            cond_parts.append(chunk)
            continue
        normed = tuple(dict.fromkeys(_norm_name(c) for c in codes if _norm_name(c)))
        if re.search(r"\bor\b", chunk, re.IGNORECASE) and len(normed) >= 2:
            alts.append(AltPrereqGroup(target=target_id, options=normed))
        else:
            for nid in normed:
                if nid not in req_ids:
                    req_ids.append(nid)
            rem = _COURSE_CODE_FIND_RE.sub("", chunk)
            rem = re.sub(r"\b(?:and|or)\b", " ", rem, flags=re.IGNORECASE).strip(" ,;()/&")
            if rem and _PREREQ_CONDITION_CLAUSE_RE.match(rem):
                cond_parts.append(rem)
    return req_ids, alts, "; ".join(cond_parts)


def _parse_row_fields(line: str) -> tuple[str, str, float, str, bool] | None:
    """Parse ``(code, title, units, raw_prereq, has_explicit_prereq)`` from one line."""
    raw = line.strip()
    if not raw or _NON_ROW_META_RE.match(raw):
        return None
    if raw.count("|") >= 2:
        cells = [c.strip() for c in raw.strip("|").split("|")]
        if len(cells) in (3, 4):
            code_c, title_c, units_c = cells[0], cells[1], cells[2]
            prereq_c = cells[3] if len(cells) == 4 else ""
            m_u = _UNITS_TOKEN_RE.match(units_c)
            if (
                _COURSE_CODE_STRICT_RE.match(code_c)
                and re.search(r"[A-Za-z]{2,}", title_c)
                and m_u is not None
                and _is_valid_prereq_text(prereq_c)
            ):
                return code_c, title_c, float(m_u.group(1)), prereq_c, bool(prereq_c)

    tab_cols = [c.strip() for c in re.split(r"\t|\s{2,}", raw) if c.strip()]
    if len(tab_cols) in (3, 4):
        code_c, title_c, units_c = tab_cols[0], tab_cols[1], tab_cols[2]
        prereq_c = tab_cols[3] if len(tab_cols) == 4 else ""
        m_u = _UNITS_TOKEN_RE.match(units_c)
        if (
            _COURSE_CODE_STRICT_RE.match(code_c)
            and re.search(r"[A-Za-z]{2,}", title_c)
            and m_u is not None
            and _is_valid_prereq_text(prereq_c)
        ):
            return code_c, title_c, float(m_u.group(1)), prereq_c, bool(prereq_c)

    m_lead = _COURSE_ROW_LEAD_RE.match(raw)
    if not m_lead:
        return None
    code_c, rest = m_lead.group(1), m_lead.group(2).strip()
    for m_u in reversed(list(_UNITS_INLINE_RE.finditer(rest))):
        title_c = rest[: m_u.start()].strip()
        prereq_c = rest[m_u.end() :].strip()
        if not prereq_c or not title_c or not re.search(r"[A-Za-z]{2,}", title_c):
            continue
        if _COURSE_CODE_FIND_RE.search(title_c) or _TITLE_BAD_END_RE.search(title_c):
            continue
        u_tok = m_u.group(1)
        if u_tok.isdigit() and len(u_tok) >= 2 and re.search(r"(?:^|\s)[A-Z]{2,4}$", title_c):
            continue
        if _is_valid_prereq_text(prereq_c):
            return code_c, title_c, float(u_tok), prereq_c, True

    m_end = re.match(
        r"^(?P<title>.+?)\s+(?P<units>0\.5|\d{1,2}(?:\.[05])?)"
        r"(?:\s*(?:units?|credits?|cr))?\s*$",
        rest,
        re.IGNORECASE,
    )
    if m_end:
        t_end = m_end.group("title").strip()
        u_end = m_end.group("units")
        if (
            re.search(r"[A-Za-z]{2,}", t_end)
            and not _COURSE_CODE_FIND_RE.search(t_end)
            and not (
                u_end.isdigit() and len(u_end) >= 2 and re.search(r"(?:^|\s)[A-Z]{2,4}$", t_end)
            )
        ):
            return code_c, t_end, float(u_end), "", False
    return None


def parse_prereq_table(text: str) -> PrereqTable:
    """Parse a course prerequisite table from extracted PDF/DOCX text."""
    lines = (text or "").splitlines()
    rows: list[dict[str, Any]] = []
    seen_row_ids: set[str] = set()
    group_row_counts: dict[str, int] = {}
    stated_group_units: dict[str, float] = {}
    stated_total_units: float | None = None
    unparsed = 0
    duplicate_rows = 0
    in_table = False
    in_diagram = False
    can_wrap_last = False
    current_group = ""
    current_year = ""
    pending_line: str | None = None

    def _commit_row(
        code_raw: str, title: str, units: float, raw_prereq: str, has_explicit: bool
    ) -> None:
        nonlocal in_table, duplicate_rows, can_wrap_last
        in_table = True
        code = _norm_code_display(code_raw)
        nid = _norm_name(code)
        if nid in seen_row_ids:
            duplicate_rows += 1
            can_wrap_last = False
            return
        seen_row_ids.add(nid)
        rows.append(
            {
                "id": nid,
                "code": code,
                "title": " ".join(title.split()),
                "units": units,
                "group": current_group,
                "raw_prereq": raw_prereq.strip(),
                "has_explicit": has_explicit,
            }
        )
        if current_group:
            group_row_counts[current_group] = group_row_counts.get(current_group, 0) + 1
        can_wrap_last = True

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            if pending_line is not None:
                unparsed += 1
                pending_line = None
            in_diagram = False
            can_wrap_last = False
            continue
        if _DIAGRAM_HEADER_RE.match(line):
            if pending_line is not None:
                unparsed += 1
                pending_line = None
            in_diagram = True
            can_wrap_last = False
            continue
        if in_diagram:
            if "->" in line or re.search(r"\s+--\s+", line):
                continue
            in_diagram = False
        if re.fullmatch(r"[-=_|+:\s]+", line) or _NON_ROW_META_RE.match(line):
            can_wrap_last = False
            continue
        if _TABLE_COL_HEADER_RE.search(line):
            in_table = True
            if pending_line is not None:
                unparsed += 1
                pending_line = None
            can_wrap_last = False
            continue

        is_sum, tot_val = _parse_summary_line(line)
        if is_sum:
            if pending_line is not None:
                unparsed += 1
                pending_line = None
            can_wrap_last = False
            if tot_val is not None:
                grp_name, _, _ = _parse_group_header(line, current_year)
                has_grp_kw = bool(
                    re.search(r"\b(?:semester|term|quarter|trimester|sub)\b", line, re.IGNORECASE)
                )
                has_global_kw = bool(
                    re.search(
                        r"\b(?:grand|overall|curriculum|program|total\s+units)\b",
                        line,
                        re.IGNORECASE,
                    )
                )
                if grp_name:
                    stated_group_units[grp_name] = tot_val
                elif (
                    has_grp_kw
                    and not has_global_kw
                    and current_group
                    or (
                        current_group
                        and current_group not in stated_group_units
                        and not has_global_kw
                        and group_row_counts.get(current_group, 0) > 0
                    )
                ):
                    stated_group_units[current_group] = tot_val
                else:
                    stated_total_units = tot_val
            continue

        parsed_direct = _parse_row_fields(line)
        if parsed_direct is not None:
            if pending_line is not None:
                unparsed += 1
                pending_line = None
            _commit_row(*parsed_direct)
            continue

        grp_name, new_year, grp_units = _parse_group_header(line, current_year)
        if grp_name is not None or new_year != current_year:
            if pending_line is not None:
                unparsed += 1
                pending_line = None
            can_wrap_last = False
            current_year = new_year
            if grp_name is not None:
                current_group = grp_name
                in_table = True
                if grp_units is not None:
                    stated_group_units[grp_name] = grp_units
            continue

        if pending_line is not None:
            combined = f"{pending_line} {line}"
            parsed_comb = _parse_row_fields(combined)
            if parsed_comb is not None:
                pending_line = None
                _commit_row(*parsed_comb)
                continue
            unparsed += 1
            pending_line = None
            can_wrap_last = False

        if m_lead := _COURSE_ROW_LEAD_RE.match(line):
            if rows and can_wrap_last and _TRAILING_CONN_RE.search(rows[-1]["raw_prereq"]):
                prev_raw = rows[-1]["raw_prereq"]
                if _is_valid_prereq_text(f"{prev_raw} {line}"):
                    rows[-1]["raw_prereq"] = f"{prev_raw} {line}".strip()
                    rows[-1]["has_explicit"] = True
                    can_wrap_last = True
                    continue
            lead_nid = _norm_name(_norm_code_display(m_lead.group(1)))
            if lead_nid in seen_row_ids:
                duplicate_rows += 1
                can_wrap_last = False
                continue
            pending_line = line
            can_wrap_last = False
            continue

        if rows and can_wrap_last:
            last = rows[-1]
            cont_line = line.strip("|").strip() if line.startswith("|") else line
            wants_prereq_cont = (
                bool(_TRAILING_CONN_RE.search(last["raw_prereq"]))
                or bool(_LEADING_CONN_RE.match(cont_line))
                or (not last["has_explicit"] and not last["raw_prereq"])
            )
            if wants_prereq_cont and cont_line:
                cand_prereq = f"{last['raw_prereq']} {cont_line}".strip()
                if _is_valid_prereq_text(cand_prereq):
                    last["raw_prereq"] = cand_prereq
                    last["has_explicit"] = True
                    can_wrap_last = True
                    continue
            words = line.split()
            if (
                len(words) <= 4
                and _TITLE_WRAP_RE.match(line)
                and not _COURSE_CODE_FIND_RE.search(line)
                and not _UNPARSEABLE_PROSE_RE.search(line)
                and (words[0][0].isupper() or words[0].lower() in ("and", "of", "for", "in", "to"))
            ):
                last["title"] = f"{last['title']} {line}".strip()
                can_wrap_last = True
                continue

        can_wrap_last = False
        if in_table:
            unparsed += 1

    if pending_line is not None:
        unparsed += 1

    nodes_by_id: dict[str, PrereqNode] = {}
    edges: list[GraphEdge] = []
    seen_edges: set[tuple[str, str]] = set()
    alt_groups: list[AltPrereqGroup] = []
    for r in rows:
        nid = r["id"]
        req_ids, alts, cond = _parse_prereq_expr(r["raw_prereq"], nid)
        nodes_by_id[nid] = PrereqNode(
            id=nid,
            code=r["code"],
            title=r["title"],
            units=r["units"],
            group=r["group"],
            condition=cond,
        )
        for pid in req_ids:
            if (pid, nid) not in seen_edges:
                seen_edges.add((pid, nid))
                edges.append(GraphEdge(src=pid, dst=nid, directed=True))
        alt_groups.extend(alts)

    group_units: dict[str, float] = {}
    total_units = 0.0
    has_units = False
    for node in nodes_by_id.values():
        if node.units is not None:
            has_units = True
            total_units += node.units
            if node.group:
                group_units[node.group] = group_units.get(node.group, 0.0) + node.units

    return PrereqTable(
        nodes=tuple(nodes_by_id.values()),
        edges=tuple(edges),
        alt_groups=tuple(alt_groups),
        group_units=group_units,
        stated_group_units=stated_group_units,
        stated_total_units=stated_total_units,
        total_units=total_units if has_units else None,
        unparsed=unparsed,
        duplicate_rows=duplicate_rows,
    )


def _diagram_label_to_id(label: str) -> str:
    m = _COURSE_CODE_FIND_RE.search(label or "")
    if m:
        return _norm_name(m.group(1))
    return _norm_name(label or "")


def parse_diagram_edges(text: str) -> list[GraphEdge]:
    """Parse ``Diagram connections (page N...)`` blocks into ``GraphEdge`` entries."""
    edges: list[GraphEdge] = []
    in_block = False
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            in_block = False
            continue
        if _DIAGRAM_HEADER_RE.match(line):
            in_block = True
            continue
        if not in_block:
            continue
        if "->" in line:
            parts = [p.strip() for p in line.split("->", 1)]
            directed = True
        elif re.search(r"\s+--\s+", line):
            parts = [p.strip() for p in re.split(r"\s+--\s+", line, maxsplit=1)]
            directed = False
        else:
            in_block = False
            continue
        if len(parts) != 2 or not parts[0] or not parts[1]:
            continue
        src_lbl, dst_lbl = parts
        src_id = _diagram_label_to_id(src_lbl)
        dst_id = _diagram_label_to_id(dst_lbl)
        if src_id and dst_id:
            edges.append(
                GraphEdge(
                    src=src_id,
                    dst=dst_id,
                    directed=directed,
                    src_label=src_lbl,
                    dst_label=dst_lbl,
                )
            )
    return edges


def _has_directed_cycle(node_ids: Sequence[str], edges: Sequence[GraphEdge]) -> bool:
    adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
    for e in edges:
        if not e.directed:
            continue
        if e.src == e.dst:
            return True
        adj.setdefault(e.src, []).append(e.dst)
        adj.setdefault(e.dst, [])
    state: dict[str, int] = {}
    for start in list(adj):
        if state.get(start, 0) != 0:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        state[start] = 1
        while stack:
            node, idx = stack[-1]
            nbrs = adj.get(node, [])
            if idx < len(nbrs):
                stack[-1] = (node, idx + 1)
                nxt = nbrs[idx]
                nxt_state = state.get(nxt, 0)
                if nxt_state == 1:
                    return True
                if nxt_state == 0:
                    state[nxt] = 1
                    stack.append((nxt, 0))
            else:
                state[node] = 2
                stack.pop()
    return False


def _is_rooted_tree(node_ids: Sequence[str], edges: Sequence[GraphEdge]) -> bool:
    directed = [e for e in edges if e.directed]
    if not directed or len(directed) != len(edges):
        return False
    if _has_directed_cycle(node_ids, directed):
        return False
    in_deg: dict[str, int] = {nid: 0 for nid in node_ids}
    for e in directed:
        in_deg[e.dst] = in_deg.get(e.dst, 0) + 1
        in_deg.setdefault(e.src, 0)
    roots = [nid for nid, deg in in_deg.items() if deg == 0]
    if len(roots) != 1:
        return False
    return all(deg <= 1 for deg in in_deg.values())


def build_graph(
    table: PrereqTable | None,
    edges: Sequence[GraphEdge] | None,
    *,
    source_files: Sequence[str] = (),
    table_sources: Sequence[str] = (),
    tree_sources: Sequence[str] = (),
) -> GraphData:
    """Merge prerequisite table (authority) and diagram edges with cycle detection."""
    nodes: dict[str, GraphNode] = {}
    merged_edges: list[GraphEdge] = []
    seen_directed: set[tuple[str, str]] = set()
    has_table = bool(table and table.nodes)

    if table and table.nodes:
        for tn in table.nodes:
            nodes[tn.id] = GraphNode(
                id=tn.id,
                label=tn.code,
                code=tn.code,
                title=tn.title,
                units=tn.units,
                group=tn.group,
                condition=tn.condition,
            )
        for te in table.edges:
            if te.src in nodes and te.dst in nodes and (te.src, te.dst) not in seen_directed:
                seen_directed.add((te.src, te.dst))
                merged_edges.append(
                    GraphEdge(
                        src=te.src,
                        dst=te.dst,
                        directed=True,
                        src_label=nodes[te.src].label,
                        dst_label=nodes[te.dst].label,
                    )
                )

    disjoint_edges: list[GraphEdge] = []
    for de in edges or ():
        if has_table:
            looks_like_course = (
                de.src in nodes
                or de.dst in nodes
                or bool(_COURSE_CODE_FIND_RE.search(de.src_label or de.src))
                or bool(_COURSE_CODE_FIND_RE.search(de.dst_label or de.dst))
            )
            if looks_like_course:
                if (
                    de.directed
                    and de.src in nodes
                    and de.dst in nodes
                    and (de.dst, de.src) not in seen_directed
                    and (de.src, de.dst) not in seen_directed
                ):
                    seen_directed.add((de.src, de.dst))
                    merged_edges.append(
                        GraphEdge(
                            src=de.src,
                            dst=de.dst,
                            directed=True,
                            src_label=nodes[de.src].label,
                            dst_label=nodes[de.dst].label,
                        )
                    )
            else:
                disjoint_edges.append(de)
        else:
            if de.src not in nodes:
                nodes[de.src] = GraphNode(id=de.src, label=de.src_label or de.src)
            if de.dst not in nodes:
                nodes[de.dst] = GraphNode(id=de.dst, label=de.dst_label or de.dst)
            if de.directed:
                if (de.src, de.dst) not in seen_directed:
                    seen_directed.add((de.src, de.dst))
                    merged_edges.append(de)
            else:
                merged_edges.append(de)

    tree_nodes: dict[str, GraphNode] = {}
    tree_edges: tuple[GraphEdge, ...] = ()
    has_tree = False
    if has_table and len(disjoint_edges) >= 4:
        d_nodes: dict[str, GraphNode] = {}
        d_edges: list[GraphEdge] = []
        d_seen: set[tuple[str, str]] = set()
        for de in disjoint_edges:
            if de.src not in d_nodes:
                d_nodes[de.src] = GraphNode(id=de.src, label=de.src_label or de.src)
            if de.dst not in d_nodes:
                d_nodes[de.dst] = GraphNode(id=de.dst, label=de.dst_label or de.dst)
            if de.directed and (de.src, de.dst) not in d_seen:
                d_seen.add((de.src, de.dst))
                d_edges.append(de)
        if d_edges and _is_rooted_tree(list(d_nodes), d_edges):
            has_tree = True
            tree_nodes = d_nodes
            tree_edges = tuple(d_edges)
    elif not has_table and merged_edges and _is_rooted_tree(list(nodes), merged_edges):
        has_tree = True
        tree_nodes = dict(nodes)
        tree_edges = tuple(merged_edges)

    cyclic = _has_directed_cycle(list(nodes), merged_edges) if nodes else False
    return GraphData(
        nodes=nodes,
        edges=tuple(merged_edges),
        cyclic=cyclic,
        has_prereq_table=has_table,
        has_tree=has_tree,
        alt_groups=table.alt_groups if table else (),
        group_units=dict(table.group_units) if table else {},
        stated_group_units=dict(table.stated_group_units) if table else {},
        stated_total_units=table.stated_total_units if table else None,
        total_units=table.total_units if table else None,
        unparsed=table.unparsed if table else 0,
        tree_nodes=tree_nodes,
        tree_edges=tree_edges,
        source_files=tuple(dict.fromkeys(f for f in source_files if f)),
        table_sources=tuple(dict.fromkeys(f for f in table_sources if f)),
        tree_sources=tuple(dict.fromkeys(f for f in tree_sources if f)),
    )


def _clean_tree_label(label: str) -> str:
    s = " ".join((label or "").strip().split())
    if len(s) <= 60:
        return s
    parts = re.split(r"\s+(?:-|—)\s+", s)
    if len(parts) >= 2:
        cleaned_last = _DEGREE_TAIL_RE.sub("", parts[-1]).strip(" ,;-—")
        if not cleaned_last:
            parts.pop()
        else:
            parts[-1] = cleaned_last
        joined = " - ".join(parts)
        while len(joined) > 60 and len(parts) > 1:
            parts.pop()
            joined = " - ".join(parts)
        s = joined
    if len(s) > 60:
        s = _DEGREE_TAIL_RE.sub("", s).strip(" ,;-—")
    return s


def _analyze_dag_facts(
    graph: GraphData,
    question: str,
    top_k: int,
) -> tuple[list[Fact], dict[str, Any]]:
    facts: list[Fact] = []
    metrics: dict[str, Any] = {}
    directed_edges = [e for e in graph.edges if e.directed]
    n_nodes = len(graph.nodes)
    n_edges = len(directed_edges)
    metrics["total_nodes"] = n_nodes
    metrics["total_edges"] = n_edges
    if graph.total_units is not None:
        metrics["total_units"] = graph.total_units
    if graph.stated_total_units is not None:
        metrics["stated_total_units"] = graph.stated_total_units
    if graph.stated_group_units:
        metrics["stated_group_units"] = dict(graph.stated_group_units)
    if graph.unparsed > 0:
        metrics["unparsed"] = graph.unparsed

    node_labels = {nid: (n.code or n.label or nid) for nid, n in graph.nodes.items()}

    if graph.cyclic:
        metrics["cyclic"] = True
        facts.append(
            Fact(
                kind="graph_cyclic",
                text=(
                    f"Graph is cyclic ({n_nodes} nodes, {n_edges} edges); "
                    "longest chain and bottleneck facts skipped"
                ),
                numbers=(float(n_nodes), float(n_edges)),
                entities=tuple(node_labels.values()),
                relevance=10.0,
                magnitude=float(n_nodes),
            )
        )
        return facts, metrics

    metrics["cyclic"] = False
    parents: dict[str, list[str]] = {nid: [] for nid in graph.nodes}
    children: dict[str, list[str]] = {nid: [] for nid in graph.nodes}
    in_deg: dict[str, int] = {nid: 0 for nid in graph.nodes}
    out_deg: dict[str, int] = {nid: 0 for nid in graph.nodes}
    for e in directed_edges:
        parents.setdefault(e.dst, []).append(e.src)
        children.setdefault(e.src, []).append(e.dst)
        in_deg[e.dst] = in_deg.get(e.dst, 0) + 1
        out_deg[e.src] = out_deg.get(e.src, 0) + 1

    roots = sorted((nid for nid, d in in_deg.items() if d == 0), key=lambda k: node_labels[k])
    leaves = sorted((nid for nid, d in out_deg.items() if d == 0), key=lambda k: node_labels[k])
    metrics["roots_count"] = len(roots)
    metrics["leaves_count"] = len(leaves)

    # Topological sort (Kahn)
    deg_rem = dict(in_deg)
    ready = sorted(roots, key=lambda k: node_labels[k])
    topo: list[str] = []
    while ready:
        cur = ready.pop(0)
        topo.append(cur)
        for nxt in children.get(cur, []):
            deg_rem[nxt] -= 1
            if deg_rem[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=lambda k: node_labels[k])

    # Longest chain exact DP
    best_len: dict[str, int] = {}
    ways_to: dict[str, int] = {}
    prev_best: dict[str, str | None] = {}
    for nid in topo:
        ps = parents.get(nid, [])
        if not ps:
            best_len[nid] = 1
            ways_to[nid] = 1
            prev_best[nid] = None
        else:
            best_p_len = max(best_len[p] for p in ps)
            best_ps = sorted(
                (p for p in ps if best_len[p] == best_p_len),
                key=lambda k: node_labels[k],
            )
            best_len[nid] = best_p_len + 1
            ways_to[nid] = sum(ways_to[p] for p in best_ps)
            prev_best[nid] = best_ps[0]

    if best_len:
        max_chain_len = max(best_len.values())
        end_nodes = sorted(
            (nid for nid, ln in best_len.items() if ln == max_chain_len),
            key=lambda k: node_labels[k],
        )
        tie_count = sum(ways_to[nid] for nid in end_nodes)
        chain_ids: list[str] = []
        cur_id: str | None = end_nodes[0]
        while cur_id is not None:
            chain_ids.append(cur_id)
            cur_id = prev_best.get(cur_id)
        chain_ids.reverse()
        chain_codes = [node_labels[nid] for nid in chain_ids]
        metrics["longest_chain_length"] = max_chain_len
        metrics["longest_chain"] = chain_codes
        metrics["longest_chain_ties"] = tie_count
        chain_str = " -> ".join(chain_codes)
        if tie_count > 1:
            chain_text = (
                f"Longest prerequisite chain is {max_chain_len} courses "
                f"({tie_count} tied chains), e.g. {chain_str}"
            )
            chain_nums: tuple[float, ...] = (float(max_chain_len), float(tie_count))
        else:
            chain_text = f"Longest prerequisite chain is {max_chain_len} courses: {chain_str}"
            chain_nums = (float(max_chain_len),)
        facts.append(
            Fact(
                kind="graph_longest_chain",
                text=chain_text,
                numbers=chain_nums,
                entities=tuple(chain_codes),
                relevance=3.0,
                magnitude=float(max_chain_len),
            )
        )

    # Transitive downstream reachability (reverse topo exact sets)
    reach: dict[str, set[str]] = {nid: set() for nid in topo}
    for nid in reversed(topo):
        rset: set[str] = set()
        for ch in children.get(nid, []):
            rset.add(ch)
            rset.update(reach.get(ch, set()))
        reach[nid] = rset
    downstream_counts = {node_labels[nid]: len(rset) for nid, rset in reach.items()}
    metrics["downstream_counts"] = downstream_counts

    bottleneck_rank = sorted(
        ((nid, len(reach[nid])) for nid in topo if reach[nid]),
        key=lambda item: (-item[1], -out_deg.get(item[0], 0), node_labels[item[0]]),
    )[: max(1, top_k)]
    metrics["bottlenecks"] = [(node_labels[nid], cnt) for nid, cnt in bottleneck_rank]
    if bottleneck_rank:
        bn_parts = [f"{node_labels[nid]} ({cnt} downstream)" for nid, cnt in bottleneck_rank]
        bn_nums = tuple(float(cnt) for _, cnt in bottleneck_rank)
        bn_ents = tuple(node_labels[nid] for nid, _ in bottleneck_rank)
        facts.append(
            Fact(
                kind="graph_bottlenecks",
                text=f"Top prerequisite bottlenecks: {', '.join(bn_parts)}",
                numbers=bn_nums,
                entities=bn_ents,
                relevance=2.8,
                magnitude=float(bottleneck_rank[0][1]),
            )
        )

    fan_out_val = max((out_deg.get(nid, 0) for nid in graph.nodes), default=0)
    fan_in_val = max((in_deg.get(nid, 0) for nid in graph.nodes), default=0)
    if fan_out_val > 0 or fan_in_val > 0:
        fan_out_nodes = sorted(
            (node_labels[nid] for nid in graph.nodes if out_deg.get(nid, 0) == fan_out_val),
        )
        fan_in_nodes = sorted(
            (node_labels[nid] for nid in graph.nodes if in_deg.get(nid, 0) == fan_in_val),
        )
        metrics["max_fan_out"] = (fan_out_nodes[0], fan_out_val) if fan_out_val > 0 else None
        metrics["max_fan_in"] = (fan_in_nodes[0], fan_in_val) if fan_in_val > 0 else None
        fan_parts: list[str] = []
        fan_nums: list[float] = []
        fan_ents: list[str] = []
        if fan_out_val > 0:
            fan_parts.append(f"highest fan-out is {fan_out_nodes[0]} ({fan_out_val} dependents)")
            fan_nums.append(float(fan_out_val))
            fan_ents.append(fan_out_nodes[0])
        if fan_in_val > 0:
            fan_parts.append(f"highest fan-in is {fan_in_nodes[0]} ({fan_in_val} prerequisites)")
            fan_nums.append(float(fan_in_val))
            fan_ents.append(fan_in_nodes[0])
        facts.append(
            Fact(
                kind="graph_fan",
                text="; ".join(fan_parts).capitalize(),
                numbers=tuple(fan_nums),
                entities=tuple(fan_ents),
                relevance=2.2,
                magnitude=float(max(fan_out_val, fan_in_val)),
            )
        )

    # Group load (units and course count per group)
    group_counts: dict[str, int] = {}
    group_units: dict[str, float] = {}
    for node in graph.nodes.values():
        if not node.group:
            continue
        group_counts[node.group] = group_counts.get(node.group, 0) + 1
        if node.units is not None:
            group_units[node.group] = group_units.get(node.group, 0.0) + node.units
    if group_counts:
        metrics["group_counts"] = dict(group_counts)
        if group_units:
            metrics["group_units"] = dict(group_units)
            heaviest_u = max(
                group_counts,
                key=lambda g: (group_units.get(g, 0.0), group_counts[g], g),
            )
            metrics["heaviest_group"] = heaviest_u
            metrics["heaviest_group_units"] = group_units.get(heaviest_u, 0.0)
            heaviest_c = max(
                group_counts,
                key=lambda g: (group_counts[g], group_units.get(g, 0.0), g),
            )
            metrics["heaviest_group_by_count"] = heaviest_c
            grp_order = sorted(
                group_counts,
                key=lambda g: (-group_units.get(g, 0.0), -group_counts[g], g),
            )
            grp_parts = [
                f"{g} ({_fmt_num(group_units.get(g, 0.0))} units, {group_counts[g]} courses)"
                for g in grp_order[: max(top_k, len(grp_order))]
            ]
            grp_nums: list[float] = [
                float(group_units.get(heaviest_u, 0.0)),
                float(group_counts[heaviest_u]),
            ]
            for g in grp_order:
                grp_nums.extend((float(group_units.get(g, 0.0)), float(group_counts[g])))
            facts.append(
                Fact(
                    kind="graph_group_load",
                    text=(
                        f"Heaviest group is {heaviest_u} with "
                        f"{_fmt_num(group_units.get(heaviest_u, 0.0))} units "
                        f"({group_counts[heaviest_u]} courses); "
                        f"group totals: {', '.join(grp_parts)}"
                    ),
                    numbers=tuple(grp_nums),
                    entities=tuple(grp_order),
                    relevance=2.9,
                    magnitude=float(group_units.get(heaviest_u, 0.0)),
                )
            )
        else:
            heaviest_c = max(group_counts, key=lambda g: (group_counts[g], g))
            metrics["heaviest_group"] = heaviest_c
            grp_order = sorted(group_counts, key=lambda g: (-group_counts[g], g))
            grp_parts = [f"{g} ({group_counts[g]} courses)" for g in grp_order]
            grp_nums = [
                float(group_counts[heaviest_c]),
                *(float(group_counts[g]) for g in grp_order),
            ]
            facts.append(
                Fact(
                    kind="graph_group_load",
                    text=(
                        f"Heaviest group is {heaviest_c} ({group_counts[heaviest_c]} courses); "
                        f"group totals: {', '.join(grp_parts)}"
                    ),
                    numbers=tuple(grp_nums),
                    entities=tuple(grp_order),
                    relevance=2.9,
                    magnitude=float(group_counts[heaviest_c]),
                )
            )

    # Summary fact
    sum_nums: list[float] = [float(n_nodes), float(n_edges), float(len(roots)), float(len(leaves))]
    unit_clause = ""
    if graph.total_units is not None:
        unit_clause = f", {_fmt_num(graph.total_units)} total units"
        sum_nums.append(float(graph.total_units))
    facts.append(
        Fact(
            kind="graph_summary",
            text=(
                f"Graph has {n_nodes} nodes{unit_clause}, {n_edges} edges, "
                f"{len(roots)} roots, and {len(leaves)} leaves"
            ),
            numbers=tuple(sum_nums),
            entities=tuple(node_labels.values()),
            relevance=1.8,
            magnitude=float(n_nodes),
        )
    )

    # Optional named-node lookup
    q_norm = f" {_norm_name(question)} "
    for nid, node in graph.nodes.items():
        if nid and f" {nid} " in q_norm:
            p_codes = [
                node_labels[p] for p in sorted(parents.get(nid, []), key=lambda x: node_labels[x])
            ]
            c_codes = [
                node_labels[c] for c in sorted(children.get(nid, []), key=lambda x: node_labels[x])
            ]
            if p_codes and node.condition:
                p_str = f"{', '.join(p_codes)}; {node.condition}"
            elif p_codes:
                p_str = ", ".join(p_codes)
            elif node.condition:
                p_str = node.condition
            else:
                p_str = "none"
            c_str = ", ".join(c_codes) if c_codes else "none"
            unit_part = f" ({_fmt_num(node.units)} units)" if node.units is not None else ""
            nums_lk: list[float] = [float(node.units)] if node.units is not None else []
            ents_lk = [node_labels[nid], *p_codes, *c_codes]
            if node.condition:
                _, cond_nums = _extract_dates_and_numbers(node.condition)
                nums_lk.extend(cond_nums)
                ents_lk.append(node.condition)
            facts.append(
                Fact(
                    kind="graph_node_lookup",
                    text=(
                        f"{node_labels[nid]}{unit_part}: prerequisites {p_str}; "
                        f"direct dependents {c_str}"
                    ),
                    numbers=tuple(nums_lk),
                    entities=tuple(dict.fromkeys(ents_lk)),
                    relevance=2.4,
                    magnitude=float(node.units) if node.units is not None else 1.0,
                )
            )
            break

    return facts, metrics


def _analyze_tree_facts(
    nodes: Mapping[str, GraphNode],
    edges: Sequence[GraphEdge],
    top_k: int,
) -> tuple[list[Fact], dict[str, Any]]:
    facts: list[Fact] = []
    metrics: dict[str, Any] = {}
    directed = [e for e in edges if e.directed]
    if not directed:
        return facts, metrics

    in_deg: dict[str, int] = {nid: 0 for nid in nodes}
    children: dict[str, list[str]] = {nid: [] for nid in nodes}
    for e in directed:
        in_deg[e.dst] = in_deg.get(e.dst, 0) + 1
        children.setdefault(e.src, []).append(e.dst)
        children.setdefault(e.dst, [])

    roots = [nid for nid, d in in_deg.items() if d == 0]
    if not roots:
        return facts, metrics
    root = roots[0]

    clean_labels: dict[str, str] = {}
    raw_labels: dict[str, str] = {}
    for nid, n in nodes.items():
        raw_lbl = n.label or nid
        raw_labels[nid] = raw_lbl
        clean_labels[nid] = _clean_tree_label(raw_lbl)

    layers: dict[str, int] = {root: 1}
    queue: deque[str] = deque([root])
    while queue:
        cur = queue.popleft()
        for ch in children.get(cur, []):
            if ch not in layers:
                layers[ch] = layers[cur] + 1
                queue.append(ch)

    nodes_per_layer: dict[int, int] = {}
    for lvl in layers.values():
        nodes_per_layer[lvl] = nodes_per_layer.get(lvl, 0) + 1

    layer_count = max(nodes_per_layer) if nodes_per_layer else 0
    widest_layer = max(nodes_per_layer, key=lambda lv: (nodes_per_layer[lv], -lv), default=1)
    widest_count = nodes_per_layer.get(widest_layer, 0)
    total_nodes = len(layers)
    leaves_count = sum(1 for nid in layers if not children.get(nid))
    root_span = len(children.get(root, []))

    spans_ranked = sorted(
        ((nid, len(children.get(nid, []))) for nid in layers if children.get(nid)),
        key=lambda item: (-item[1], layers[item[0]], clean_labels[item[0]]),
    )
    top_spans = spans_ranked[: max(1, top_k)]
    largest_span_nid, largest_span_val = top_spans[0] if top_spans else (root, 0)

    metrics["tree_layers"] = layer_count
    metrics["nodes_per_layer"] = dict(sorted(nodes_per_layer.items()))
    metrics["widest_layer"] = widest_layer
    metrics["widest_layer_count"] = widest_count
    metrics["tree_nodes"] = total_nodes
    metrics["tree_leaves"] = leaves_count
    metrics["root_span"] = root_span
    metrics["largest_span"] = (clean_labels[largest_span_nid], largest_span_val)
    metrics["top_spans"] = [(clean_labels[nid], cnt) for nid, cnt in top_spans]

    layer_parts = [f"Layer {lv} ({nodes_per_layer[lv]})" for lv in sorted(nodes_per_layer)]
    layer_nums = [
        float(layer_count),
        float(total_nodes),
        float(leaves_count),
        float(widest_layer),
        float(widest_count),
    ]
    for lv in sorted(nodes_per_layer):
        layer_nums.extend((float(lv), float(nodes_per_layer[lv])))
    all_tree_ents = tuple(dict.fromkeys([*clean_labels.values(), *raw_labels.values()]))
    facts.append(
        Fact(
            kind="tree_layers",
            text=(
                f"Hierarchy has {layer_count} layers ({total_nodes} nodes, {leaves_count} leaves), "
                f"widest Layer {widest_layer} ({widest_count} nodes)"
            ),
            numbers=(
                float(layer_count),
                float(total_nodes),
                float(leaves_count),
                float(widest_layer),
                float(widest_count),
            ),
            entities=all_tree_ents,
            relevance=3.0,
            magnitude=float(layer_count),
        )
    )
    facts.append(
        Fact(
            kind="tree_layer_breakdown",
            text=f"Nodes per layer: {', '.join(layer_parts)}",
            numbers=tuple(layer_nums),
            entities=all_tree_ents,
            relevance=2.0,
            magnitude=float(widest_count),
        )
    )

    span_parts = [f"{clean_labels[nid]} ({cnt})" for nid, cnt in top_spans]
    span_nums = [float(largest_span_val), float(root_span), *(float(c) for _, c in top_spans)]
    span_ents = tuple(
        dict.fromkeys(
            [
                clean_labels[largest_span_nid],
                raw_labels[largest_span_nid],
                clean_labels[root],
                raw_labels[root],
                *(clean_labels[nid] for nid, _ in top_spans),
                *(raw_labels[nid] for nid, _ in top_spans),
            ]
        )
    )
    facts.append(
        Fact(
            kind="tree_spans",
            text=(
                f"largest span is {clean_labels[largest_span_nid]} "
                f"({largest_span_val} direct reports)"
            ),
            numbers=(float(largest_span_val),),
            entities=(clean_labels[largest_span_nid], raw_labels[largest_span_nid]),
            relevance=2.9,
            magnitude=float(largest_span_val),
        )
    )
    facts.append(
        Fact(
            kind="tree_span_breakdown",
            text=(
                f"Root {clean_labels[root]} has {root_span} direct reports; "
                f"top spans: {', '.join(span_parts)}"
            ),
            numbers=tuple(span_nums),
            entities=span_ents,
            relevance=2.1,
            magnitude=float(root_span),
        )
    )
    return facts, metrics


def graph_analyze(
    graph: GraphData,
    question: str,
    top_k: int = 5,
) -> PrimitiveResult:
    """Analyze a prerequisite DAG and/or diagram tree deterministically."""
    q = (question or "").strip()
    has_dag = bool(graph.nodes) and (graph.has_prereq_table or not graph.has_tree)
    has_tree = graph.has_tree and bool(graph.tree_nodes) and bool(graph.tree_edges)

    run_dag = has_dag
    run_tree = has_tree
    if has_dag and has_tree and q:
        wants_dag = bool(
            _GRAPH_CHAIN_CUE_RE.search(q)
            or _GRAPH_BOTTLENECK_CUE_RE.search(q)
            or _GRAPH_LOAD_CUE_RE.search(q)
        )
        wants_tree = bool(_GRAPH_TREE_CUE_RE.search(q))
        if wants_dag and not wants_tree:
            run_tree = False
        elif wants_tree and not wants_dag:
            run_dag = False

    facts: list[Fact] = []
    metrics: dict[str, Any] = {}
    if run_dag:
        d_facts, d_metrics = _analyze_dag_facts(graph, q, top_k=top_k)
        facts.extend(d_facts)
        metrics.update(d_metrics)
    if run_tree:
        t_facts, t_metrics = _analyze_tree_facts(graph.tree_nodes, graph.tree_edges, top_k=top_k)
        facts.extend(t_facts)
        metrics.update(t_metrics)

    if run_dag and not run_tree and graph.table_sources:
        src_files = list(graph.table_sources)
    elif run_tree and not run_dag and graph.tree_sources:
        src_files = list(graph.tree_sources)
    else:
        src_files = list(graph.source_files)
    primary_file = src_files[0] if src_files else ""
    extra_files = tuple(src_files) if len(src_files) > 1 else ()
    stem_tok = Path(primary_file).stem if primary_file else "graph"
    node_count = len(graph.nodes) if run_dag else len(graph.tree_nodes)
    return PrimitiveResult(
        primitive="graph_analyze",
        table_name=f"graph__{_norm_name(stem_tok).replace(' ', '_') or 'graph'}",
        file=primary_file,
        sheet="",
        report_date="",
        row_count=node_count,
        facts=tuple(facts),
        metrics=metrics,
        extra_files=extra_files,
    )


def _extract_graph_from_passages(
    passages: Sequence[Mapping[str, Any]],
    question: str = "",
) -> tuple[GraphData, tuple[str, ...]] | None:
    """Extract a ``GraphData`` object and matched tokens from retrieved passages."""
    by_source: dict[str, list[tuple[int, int, str]]] = {}
    for idx, p in enumerate(passages):
        if not isinstance(p, Mapping):
            continue
        text = str(p.get("text") or p.get("content") or "")
        if not text.strip():
            continue
        src = str(p.get("source") or p.get("file") or p.get("rel_key") or p.get("path") or "")
        raw_page = p.get("page")
        if isinstance(raw_page, (int, float)):
            page_num = int(raw_page)
        elif isinstance(raw_page, str) and raw_page.strip().isdigit():
            page_num = int(raw_page.strip())
        else:
            page_num = 0
        by_source.setdefault(src, []).append((page_num, idx, text))

    if not by_source:
        return None

    # If the question names a specific source file, scope to matched sources when non-empty.
    all_srcs = list(by_source)
    if len(all_srcs) > 1 and question:
        q_matched_srcs = [s for s in all_srcs if s and _name_match_tokens(Path(s).stem, question)]
        if q_matched_srcs and not _COLLECTIVE_CUE_RE.search(question):
            selected_srcs = q_matched_srcs
        else:
            selected_srcs = all_srcs
    else:
        selected_srcs = all_srcs

    all_nodes: dict[str, PrereqNode] = {}
    all_t_edges: list[GraphEdge] = []
    seen_t_edges: set[tuple[str, str]] = set()
    all_alts: list[AltPrereqGroup] = []
    merged_grp_units: dict[str, float] = {}
    merged_stated_grp: dict[str, float] = {}
    merged_stated_total: float | None = None
    merged_unparsed = 0
    merged_dups = 0
    diagram_edges: list[GraphEdge] = []
    used_sources: list[str] = []
    table_sources: list[str] = []
    tree_sources: list[str] = []

    for src in selected_srcs:
        chunks = sorted(by_source[src], key=lambda item: (item[0], item[1]))
        src_text = "\n".join(c[2] for c in chunks)
        if src:
            used_sources.append(src)
        sub_tbl = parse_prereq_table(src_text)
        if sub_tbl.nodes and src:
            table_sources.append(src)
        for pn in sub_tbl.nodes:
            if pn.id not in all_nodes:
                all_nodes[pn.id] = pn
        for pe in sub_tbl.edges:
            if (pe.src, pe.dst) not in seen_t_edges:
                seen_t_edges.add((pe.src, pe.dst))
                all_t_edges.append(pe)
        all_alts.extend(sub_tbl.alt_groups)
        merged_grp_units.update(sub_tbl.group_units)
        merged_stated_grp.update(sub_tbl.stated_group_units)
        if sub_tbl.stated_total_units is not None:
            merged_stated_total = sub_tbl.stated_total_units
        merged_unparsed += sub_tbl.unparsed
        merged_dups += sub_tbl.duplicate_rows
        sub_diag = parse_diagram_edges(src_text)
        if sub_diag:
            diagram_edges.extend(sub_diag)
            if src and any(
                not _COURSE_CODE_FIND_RE.search(de.src_label or de.src)
                and not _COURSE_CODE_FIND_RE.search(de.dst_label or de.dst)
                for de in sub_diag
            ):
                tree_sources.append(src)

    if not all_nodes and not diagram_edges:
        return None

    tot_units = sum(n.units for n in all_nodes.values() if n.units is not None)
    has_units = any(n.units is not None for n in all_nodes.values())
    merged_table = (
        PrereqTable(
            nodes=tuple(all_nodes.values()),
            edges=tuple(all_t_edges),
            alt_groups=tuple(all_alts),
            group_units=merged_grp_units,
            stated_group_units=merged_stated_grp,
            stated_total_units=merged_stated_total,
            total_units=tot_units if has_units else None,
            unparsed=merged_unparsed,
            duplicate_rows=merged_dups,
        )
        if all_nodes
        else None
    )

    graph = build_graph(
        merged_table,
        diagram_edges,
        source_files=used_sources,
        table_sources=table_sources,
        tree_sources=tree_sources,
    )
    dag_ok = len(graph.nodes) >= 6 and len([e for e in graph.edges if e.directed]) >= 4
    tree_ok = (
        graph.has_tree
        and len(graph.tree_nodes) >= 6
        and len([e for e in graph.tree_edges if e.directed]) >= 4
    )
    if not (dag_ok or tree_ok):
        return None

    q_toks = _domain_tokens(question)
    g_toks: set[str] = set()
    for src in used_sources:
        g_toks.update(_domain_tokens(Path(src).stem))
    for n in (*graph.nodes.values(), *graph.tree_nodes.values()):
        g_toks.update(_domain_tokens(n.label))
        g_toks.update(_domain_tokens(n.group))
    if merged_table is not None:
        g_toks.update({"course", "curriculum", "prerequisite", "prereq", "unit"})
    if graph.has_tree:
        g_toks.update({"org", "chart", "hierarchy", "layer", "span", "reporting"})
    matched = tuple(sorted(q_toks & g_toks))
    return graph, matched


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


def _graph_fact_strength(fact: Fact, q: str, direct_hits: set[str]) -> tuple[bool, float]:
    has_chain = _GRAPH_CHAIN_CUE_RE.search(q) is not None
    has_bn = _GRAPH_BOTTLENECK_CUE_RE.search(q) is not None
    has_load = _GRAPH_LOAD_CUE_RE.search(q) is not None
    has_tree = _GRAPH_TREE_CUE_RE.search(q) is not None
    has_span = _GRAPH_SPAN_CUE_RE.search(q) is not None
    has_layer = _GRAPH_LAYER_CUE_RE.search(q) is not None

    if fact.kind == "graph_cyclic":
        return True, 12.0
    if fact.kind == "graph_longest_chain":
        if has_chain:
            return True, 10.0
        return True, (3.0 if (has_bn or has_load or has_tree) else 8.0)
    if fact.kind == "graph_bottlenecks":
        return True, (10.0 if has_bn else 2.5)
    if fact.kind == "graph_fan":
        return True, (6.0 if has_bn else 1.5)
    if fact.kind == "graph_group_load":
        if has_load:
            return True, 10.0
        return True, (2.5 if (has_chain or has_bn or has_tree) else 6.0)
    if fact.kind == "graph_summary":
        want_sum = re.search(r"\b(?:total|how\s+many|summary|overview|units?|courses?)\b", q, re.I)
        return True, (3.5 if want_sum else 1.8)
    if fact.kind == "graph_node_lookup":
        if direct_hits and not (has_chain or has_bn or has_load or has_tree):
            return True, 10.0
        return True, 4.0 + float(len(direct_hits))
    if fact.kind == "tree_layers":
        if has_layer:
            return True, 10.0
        return True, (7.5 if has_tree else 5.0)
    if fact.kind == "tree_layer_breakdown":
        return True, (3.2 if has_layer else 2.2)
    if fact.kind == "tree_spans":
        if has_span:
            return True, (9.5 if has_layer else 10.0)
        return True, (7.0 if has_tree else 4.5)
    if fact.kind == "tree_span_breakdown":
        return True, (3.1 if has_span else 2.1)
    return False, 0.0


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

    if fact.kind in _GRAPH_EXACT_FACT_KINDS:
        return _graph_fact_strength(fact, q, direct_hits)

    cue_hit = False
    header_hit_count = 0
    if fact.kind in ("threshold", "zero_stock"):
        cue_hit = _THRESHOLD_FACT_CUE_RE.search(q) is not None
    elif fact.kind in ("date_windows", "urgent_dates"):
        cue_hit = _DATE_FACT_CUE_RE.search(q) is not None
    elif fact.kind in ("expiry_window_stock", "expiry_window_groups", "expiry_zero_contrast"):
        cue_hit = (
            _DATE_FACT_CUE_RE.search(q) is not None
            or route_class in ("plan", "conflict")
            or _CONFLICT_CUE_RE.search(q) is not None
        )
    elif fact.kind == "date_data_quality":
        has_missing = (fact.magnitude or 0.0) > 0.0
        cue_hit = (
            has_missing
            or _DATA_QUALITY_CUE_RE.search(q) is not None
            or route_class == "conflict"
            or _CONFLICT_CUE_RE.search(q) is not None
        )
    elif fact.kind in (
        "anomaly_date_order",
        "anomaly_future_completed",
        "anomaly_overdue_open",
        "anomaly_inactive_stock",
        "anomaly_reorder_order_gap",
        "open_orders_summary",
        "conflict_scan",
    ):
        cue_hit = (
            route_class in ("conflict", "plan")
            or _CONFLICT_CUE_RE.search(q) is not None
            or (
                fact.kind == "anomaly_inactive_stock"
                and _ANOMALY_INACTIVE_CUE_RE.search(q) is not None
            )
            or (
                fact.kind in ("anomaly_overdue_open", "open_orders_summary")
                and _DATE_FACT_CUE_RE.search(q) is not None
            )
            or (
                fact.kind == "anomaly_reorder_order_gap"
                and _THRESHOLD_FACT_CUE_RE.search(q) is not None
            )
        )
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
    elif fact.kind == "entity_lookup":
        cue_hit = True
    elif fact.kind == "compare_sensitivity":
        cue_hit = _parse_sensitivity_cues(q) is not None
    elif fact.kind in ("compare_sizes", "compare_counts", "compare_gap"):
        cue_hit = (route_class == "compare") or (_COMPARE_CUE_RE.search(q) is not None)
    elif fact.kind == "compare_antijoin_share":
        cue_hit = (
            route_class == "compare"
            or _COMPARE_CUE_RE.search(q) is not None
            or _COMPARE_VAL_CUE_RE.search(q) is not None
        )
    elif fact.kind == "compare_top_gaps":
        cue_hit = (
            route_class == "compare"
            or _COMPARE_CUE_RE.search(q) is not None
            or _COMPARE_GAP_CUE_RE.search(q) is not None
        )
    elif fact.kind == "side_total_value":
        cue_hit = _VALUE_FACT_CUE_RE.search(q) is not None or (
            route_class == "compare" and _COMPARE_VAL_CUE_RE.search(q) is not None
        )

    plan_kinds = (
        "threshold",
        "zero_stock",
        "date_windows",
        "urgent_dates",
        "status_rollup",
        "expiry_window_stock",
        "expiry_window_groups",
        "expiry_zero_contrast",
        "anomaly_date_order",
        "anomaly_future_completed",
        "anomaly_overdue_open",
        "anomaly_reorder_order_gap",
        "open_orders_summary",
        "conflict_scan",
    )
    is_conflict = (route_class == "conflict") or (_CONFLICT_CUE_RE.search(q) is not None)
    if is_conflict and fact.kind in _PACK_FACT_KINDS:
        return True, float(fact.relevance) + float(len(direct_hits)) + (2.0 if cue_hit else 0.0)
    is_plan = (route_class == "plan") or (_PLAN_CUE_RE.search(q) is not None)
    if is_plan and (_res_matches_question(res, q) or fact.kind in _PACK_FACT_KINDS):
        if fact.kind in plan_kinds:
            strength = (
                1.0 + float(len(direct_hits)) + (2.0 if cue_hit else 0.0) + 0.5 * header_hit_count
            )
            return True, strength
        if fact.kind == "numeric_summary" and fact.role in ("cost", "price"):
            strength = (2.5 if cue_hit else 0.5) + float(len(direct_hits)) + 0.5 * header_hit_count
            return True, strength

    if fact.kind in (
        "numeric_summary",
        "row_count",
        "group_rollup",
        "flag_status_rollup",
        "side_total_value",
    ):
        if not cue_hit:
            return False, 0.0
    elif not (direct_hits or cue_hit):
        return False, 0.0

    if fact.kind in (
        "entity_lookup",
        "compare_sensitivity",
        "compare_sizes",
        "compare_gap",
        "compare_counts",
        "compare_antijoin_share",
        "compare_top_gaps",
    ):
        bonus = 0.0
        if fact.kind == "compare_antijoin_share" and _COMPARE_VAL_CUE_RE.search(q):
            bonus = 1.2
        elif fact.kind == "compare_top_gaps" and _COMPARE_GAP_CUE_RE.search(q):
            bonus = 0.8
        elif fact.kind == "compare_gap":
            bonus = 0.5 if fact.relevance >= 3.0 else 0.0
        return True, fact.relevance + float(len(direct_hits)) + bonus

    strength = float(len(direct_hits)) + (2.0 if cue_hit else 0.0) + 0.5 * header_hit_count
    return True, strength


def _plan_priority(fact: Fact) -> int:
    mag = fact.magnitude if fact.magnitude is not None else 0.0
    if fact.kind in ("threshold", "zero_stock"):
        return 5 if mag > 0 else 2
    if fact.kind in ("expiry_zero_contrast", "expiry_window_stock", "date_windows"):
        return 4 if mag > 0 else 2
    if fact.kind == "anomaly_reorder_order_gap":
        return 4 if mag > 0 else 2
    if fact.kind in (
        "expiry_window_groups",
        "anomaly_overdue_open",
        "open_orders_summary",
        "anomaly_future_completed",
        "anomaly_date_order",
        "urgent_dates",
    ):
        return 3
    if fact.kind in ("conflict_scan", "anomaly_inactive_stock"):
        return 2
    if fact.kind in ("status_rollup", "date_data_quality"):
        return 1
    return 0


def _conflict_priority(fact: Fact) -> int:
    """Rank combined anomaly + conflict facts by business impact (operational/financial first)."""
    mag = fact.magnitude if fact.magnitude is not None else 0.0
    if fact.kind in ("expiry_zero_contrast", "expiry_window_stock"):
        return 6 if mag > 0 else 2
    if fact.kind == "anomaly_reorder_order_gap":
        return 5 if mag > 0 else 2
    if fact.kind in ("anomaly_inactive_stock", "anomaly_overdue_open"):
        return 4 if mag > 0 else 2
    if fact.kind in (
        "anomaly_date_order",
        "anomaly_future_completed",
        "expiry_window_groups",
        "open_orders_summary",
        "threshold",
        "zero_stock",
    ):
        return 3
    if fact.kind == "conflict_scan":
        return 2
    if fact.kind == "date_data_quality":
        return 2 if mag > 0 else 1
    return 1


def _fact_label(
    res: PrimitiveResult,
    fact: Fact,
    *,
    display_labels: Mapping[int, str] | None = None,
    question: str = "",
) -> str:
    if fact.source_label:
        return fact.source_label
    if display_labels is not None and id(res) in display_labels:
        return display_labels[id(res)]
    return _result_display_label(res, question=question)


def _compute_render_labels(
    primitive_results: Sequence[PrimitiveResult],
    question: str = "",
) -> tuple[dict[int, str], dict[int, str]]:
    """Return ``(headline_labels_by_id, section_labels_by_id)``."""
    non_cmp = [r for r in primitive_results if r.primitive != "table_compare_join"]
    cmp_res = [r for r in primitive_results if r.primitive == "table_compare_join"]
    headline_labels: dict[int, str] = {}
    if non_cmp:
        unique_keys: list[tuple[str, str]] = []
        for r in non_cmp:
            key = (r.file or r.table_name, r.sheet)
            if key not in unique_keys:
                unique_keys.append(key)
        resolved_unique = display_names_for(unique_keys, question=question)
        key_to_name = dict(zip(unique_keys, resolved_unique, strict=True))
        for r in non_cmp:
            headline_labels[id(r)] = key_to_name[(r.file or r.table_name, r.sheet)]
    for r in cmp_res:
        headline_labels[id(r)] = _result_display_label(r, question=question)

    sheets_by_file: dict[str, set[str]] = {}
    for r in primitive_results:
        if r.file:
            sheets_by_file.setdefault(r.file, set()).add(r.sheet)

    section_labels: dict[int, str] = {}
    for r in primitive_results:
        if (
            r.file
            and len(sheets_by_file.get(r.file, set())) > 1
            and r.primitive != "table_compare_join"
        ):
            section_labels[id(r)] = _result_label(r)
        else:
            section_labels[id(r)] = headline_labels[id(r)]
    return headline_labels, section_labels


def _fact_file_key(res: PrimitiveResult, fact: Fact) -> str:
    return fact.source_file or res.file or res.table_name


def _sheet_match_score(sheet: str, question: str) -> tuple[int, int, int]:
    if not sheet or not question:
        return (0, 0, 0)
    s_norm = _norm_name(sheet)
    q_norm = _norm_name(question)
    exact_hit = 1 if (s_norm and q_norm and f" {s_norm} " in f" {q_norm} ") else 0
    name_hits = len(_name_match_tokens(sheet, question))
    stem_hits = len(
        _content_stems(question, exclude=_STOPWORDS) & _content_stems(sheet, exclude=_STOPWORDS)
    )
    return (exact_hit, name_hits, stem_hits)


def _rank_facts(
    primitive_results: Sequence[PrimitiveResult],
    question: str,
    *,
    route_class: str | None = None,
) -> list[tuple[PrimitiveResult, Fact]]:
    is_conflict = (route_class == "conflict") or (
        _CONFLICT_CUE_RE.search(question or "") is not None
    )
    is_plan = (not is_conflict) and (
        (route_class == "plan") or (_PLAN_CUE_RE.search(question or "") is not None)
    )
    items: list[tuple[int, float, float, float, tuple[int, int, int], str, PrimitiveResult, Fact]]
    items = []
    for res in primitive_results:
        sh_score = _sheet_match_score(res.sheet, question)
        neg_sh = (-sh_score[0], -sh_score[1], -sh_score[2])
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
            if is_conflict:
                plan_tier = _conflict_priority(fact)
            elif is_plan:
                plan_tier = _plan_priority(fact)
            else:
                plan_tier = 0
            items.append(
                (
                    -plan_tier,
                    -overlap_strength,
                    -magnitude,
                    -fact.relevance,
                    neg_sh,
                    fact.text,
                    res,
                    fact,
                )
            )
    items.sort(key=lambda t: (t[0], t[1], t[2], t[3], t[4], t[5]))
    return [(res, fact) for _, _, _, _, _, _, res, fact in items]


def _truncate_words(text: str, budget_words: int) -> str:
    words = text.split()
    if len(words) <= budget_words:
        return text
    trimmed = " ".join(words[:budget_words]).rstrip(",;:")
    if not trimmed.endswith((".", "!", "?")):
        trimmed += "."
    return trimmed


def _compact_fact_clause(clause: str, max_list_items: int) -> str:
    if " -> " in clause and max_list_items <= 2:
        for sep in (", e.g. ", ": "):
            if sep in clause:
                head, tail = clause.split(sep, 1)
                chain_parts = [p.strip() for p in tail.split(" -> ") if p.strip()]
                if len(chain_parts) > 2:
                    return f"{head}{sep}{chain_parts[0]} -> ... -> {chain_parts[-1]}"
    if "; " in clause and len(clause.split()) > 22 and max_list_items <= 2:
        semi_parts = [p.strip() for p in clause.split("; ") if p.strip()]
        if len(semi_parts) > 1:
            return semi_parts[0] if max_list_items <= 1 else "; ".join(semi_parts[:2])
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


def _deduplicate_headline_pairs(
    ranked: Sequence[tuple[PrimitiveResult, Fact]],
    question: str = "",
    *,
    display_labels: Mapping[int, str] | None = None,
) -> list[tuple[PrimitiveResult, Fact]]:
    """Merge identical facts across sheets of one file, keeping the best sheet match."""
    kept: list[
        tuple[
            PrimitiveResult,
            Fact,
            tuple[int, int, int],
            str,
            str,
            tuple[float, ...],
            tuple[str, ...],
        ]
    ] = []
    for res, fact in ranked:
        if len(fact.covered_files) > 1:
            kept.append((res, fact, (0, 0, 0), "", "", (), ()))
            continue
        file_key = _fact_file_key(res, fact)
        label = _fact_label(res, fact, display_labels=display_labels, question=question)
        raw_label = _result_label(res)
        body = fact.text.strip()
        for pfx in (label, raw_label):
            if pfx and body.startswith(pfx):
                body = body[len(pfx) :].lstrip(" :,-")
                break
        norm_body = _norm_name(body)
        sig_nums = tuple(round(n, 6) for n in fact.numbers)
        label_norms = {_norm_name(label), _norm_name(raw_label)}
        sig_ents = tuple(
            sorted(_norm_name(e) for e in fact.entities if e and _norm_name(e) not in label_norms)
        )
        sh_score = _sheet_match_score(res.sheet, question)
        dup_idx: int | None = None
        for idx, (_kr, kf, _ksh, kfile, knorm, knums, kents) in enumerate(kept):
            if len(kf.covered_files) > 1 or kfile != file_key:
                continue
            same_body = bool(norm_body) and norm_body == knorm
            same_sig = (
                (bool(sig_nums) or bool(sig_ents)) and sig_nums == knums and sig_ents == kents
            )
            if same_body or same_sig:
                dup_idx = idx
                break
        if dup_idx is None:
            kept.append((res, fact, sh_score, file_key, norm_body, sig_nums, sig_ents))
        elif sh_score > kept[dup_idx][2]:
            kept[dup_idx] = (res, fact, sh_score, file_key, norm_body, sig_nums, sig_ents)
    return [(res, fact) for res, fact, *_ in kept]


def _pick_headline_pairs(
    ranked: Sequence[tuple[PrimitiveResult, Fact]],
    question: str = "",
    *,
    display_labels: Mapping[int, str] | None = None,
) -> list[tuple[PrimitiveResult, Fact]]:
    deduped = _deduplicate_headline_pairs(ranked, question, display_labels=display_labels)
    if not deduped:
        return []
    in_scope_files: list[str] = []
    for res, fact in deduped:
        cov = fact.covered_files if fact.covered_files else (_fact_file_key(res, fact),)
        for f in cov:
            if f not in in_scope_files:
                in_scope_files.append(f)

    if len(in_scope_files) <= 1:
        return list(deduped[:3])

    chosen: list[tuple[PrimitiveResult, Fact]] = []
    covered_files: set[str] = set()
    for res, fact in deduped:
        cov = set(fact.covered_files) if fact.covered_files else {_fact_file_key(res, fact)}
        if cov - covered_files:
            chosen.append((res, fact))
            covered_files |= cov
            if len(covered_files) >= len(in_scope_files) or len(chosen) >= 3:
                break
    for pair in deduped:
        if pair not in chosen:
            chosen.append(pair)
            if len(chosen) >= 3:
                break
    return chosen


def _build_compare_headline(
    ranked: Sequence[tuple[PrimitiveResult, Fact]],
    budget_words: int,
    question: str = "",
) -> str:
    sizes_pair = next(((r, f) for r, f in ranked if f.kind == "compare_sizes"), None)
    others = [(r, f) for r, f in ranked if f.kind != "compare_sizes"]
    ordered: list[tuple[PrimitiveResult, Fact]] = []
    if sizes_pair is not None:
        ordered.append(sizes_pair)
    # Prioritize primary compare_gap (price/cost unless cued) + at most one secondary compare_gap
    entity_pairs = [(r, f) for r, f in others if f.kind == "entity_lookup"]
    gap_pairs = [(r, f) for r, f in others if f.kind == "compare_gap"]
    sens_pairs = [(r, f) for r, f in others if f.kind == "compare_sensitivity"]
    rest_pairs = [
        (r, f)
        for r, f in others
        if f.kind not in ("entity_lookup", "compare_gap", "compare_sensitivity")
    ]
    selected_gaps: list[tuple[PrimitiveResult, Fact]] = []
    if gap_pairs:
        q_stems = _content_stems(question or "", exclude=_STOPWORDS)

        def _col_overlap(fact: Fact) -> int:
            col_stems = _content_stems(" ".join(fact.entities[2:]), exclude=_STOPWORDS)
            return len(q_stems & col_stems)

        ordered_gaps = sorted(
            gap_pairs,
            key=lambda rf: (
                _compare_role_priority(rf[1].role, question),
                -_col_overlap(rf[1]),
                -float(rf[1].relevance),
            ),
        )
        selected_gaps.append(ordered_gaps[0])
        if len(ordered_gaps) > 1:
            sec_prio = {"value": 0, "quantity": 1, "price": 2, "cost": 3}
            best_sec = min(
                ordered_gaps[1:],
                key=lambda rf: (
                    -_col_overlap(rf[1]),
                    sec_prio.get(rf[1].role, 9),
                    -float(rf[1].relevance),
                ),
            )
            selected_gaps.append(best_sec)

    ordered.extend([*entity_pairs, *selected_gaps, *sens_pairs, *rest_pairs])

    sentences: list[str] = []
    for _res, fact in ordered:
        sent = fact.text.strip().rstrip(".")
        if not sent:
            continue
        sent += "."
        cand = " ".join([*sentences, sent])
        if len(cand.split()) <= budget_words:
            sentences.append(sent)
        elif not sentences:
            return _truncate_words(cand, budget_words)
        elif fact.kind == "compare_gap" and len(sentences) == 1 and sizes_pair is not None:
            # Ensure primary gap line is not skipped just because an earlier sentence ran long
            continue
    return " ".join(sentences)


_GRAPH_CHAIN_PATH_RE = re.compile(
    r"^(?P<lead>.*?\bchain is \d+ courses?)\s*:\s*(?P<path>.+)$", re.I | re.S
)


def _graph_headline_clause(kind: str, clause: str) -> str:
    """Shorten graph and pack facts so several asks fit one spoken headline."""
    if kind == "graph_group_load":
        return clause.split("; group totals", 1)[0].strip()
    if kind == "graph_bottlenecks":
        head, sep, rest = clause.partition(":")
        if sep:
            items = [i.strip() for i in re.split(r"\),\s*", rest) if i.strip()]
            if len(items) > 1:
                first = items[0].rstrip(")") + ")"
                return f"{head}:{' ' if not first.startswith(' ') else ''}{first}"
        return clause
    if kind == "graph_longest_chain":
        m = _GRAPH_CHAIN_PATH_RE.match(clause)
        if m:
            nodes = [n.strip() for n in re.split(r"\s*->\s*", m.group("path")) if n.strip()]
            if len(nodes) >= 2:
                return f"{m.group('lead')}, {nodes[0]} to {nodes[-1]}"
    if kind == "expiry_window_stock":
        short = re.sub(r"\s*\(dates compared as written[^)]*\)", "", clause)
        short = re.sub(r",\s*\d+\s+in\s+\d+\s+to\s+\d+\s+days(?:\s*\([^)]*\))?", "", short)
        return short.strip()
    if kind == "expiry_zero_contrast":
        short = re.sub(r"\s*\(dates compared as written[^)]*\)", "", clause)
        short = short.split("; within ", 1)[0]
        return short.strip()
    if kind == "conflict_scan":
        short = re.sub(r"\s*\(\d+\s+differing\s+fields?;\s*[^)]*\)", "", clause)
        return short.strip()
    if kind in ("anomaly_date_order", "anomaly_future_completed", "anomaly_overdue_open"):
        short = re.sub(r"\s*\([^)]*dates compared as written[^)]*\)", "", clause)
        short = short.split(", e.g. ", 1)[0]
        return short.strip()
    return clause


def _build_headline_from_facts(
    ranked: Sequence[tuple[PrimitiveResult, Fact]],
    budget_words: int = 45,
    *,
    question: str = "",
    display_labels: Mapping[int, str] | None = None,
    route_class: str | None = None,
) -> str:
    if not ranked:
        return ""
    is_compare = route_class == "compare" or any(
        f.kind in ("compare_sizes", "compare_gap", "compare_counts") for _, f in ranked
    )
    if is_compare:
        cmp_headline = _build_compare_headline(ranked, budget_words, question=question)
        if cmp_headline:
            return cmp_headline

    # A conflict route often has already computed several useful operational
    # findings, while the general selector favors broad file coverage. Put the
    # highest impact operational facts first when a real conflict is also
    # present; verification still runs over the ordinary rendered sections.
    if route_class == "conflict":
        impact = _build_impact_headline(
            ranked, budget_words, question=question, display_labels=display_labels
        )
        if impact is not None:
            return impact

    selected = _pick_headline_pairs(ranked, question=question, display_labels=display_labels)
    lead_res, lead_fact = selected[0]
    lead_label = _fact_label(lead_res, lead_fact, display_labels=display_labels, question=question)
    lead_clause = _graph_headline_clause(lead_fact.kind, lead_fact.text.strip().rstrip("."))
    multi_file_lead = len(lead_fact.covered_files) > 1 or lead_clause.startswith(lead_label)
    prefix = "From your files, " if multi_file_lead else f"From your files, in {lead_label}: "

    required_labels: list[str] = []
    seen_req_files: set[str] = set()
    for res, fact in selected:
        if len(fact.covered_files) > 1:
            lbls = (
                [p.strip() for p in fact.source_label.split(" vs ") if p.strip()]
                if " vs " in fact.source_label
                else list(fact.entities[:2])
            )
            for lbl in lbls:
                if lbl and lbl not in required_labels:
                    required_labels.append(lbl)
            seen_req_files.update(fact.covered_files)
        else:
            fk = _fact_file_key(res, fact)
            lbl = _fact_label(res, fact, display_labels=display_labels, question=question)
            if fk not in seen_req_files:
                seen_req_files.add(fk)
                if lbl not in required_labels:
                    required_labels.append(lbl)

    def _assemble(
        pairs: Sequence[tuple[PrimitiveResult, Fact]],
        list_cap: int | None,
        per_clause_words: int | None = None,
    ) -> str:
        chosen_clauses: list[str] = []
        for idx, (res, fact) in enumerate(pairs):
            clause = _graph_headline_clause(fact.kind, fact.text.strip().rstrip("."))
            if list_cap is not None and fact.kind in (
                "threshold",
                "zero_stock",
                "urgent_dates",
                "group_rollup",
                "compare_top_gaps",
            ):
                clause = _compact_fact_clause(clause, list_cap)
            res_label = _fact_label(res, fact, display_labels=display_labels, question=question)
            need_label = (
                len(fact.covered_files) <= 1
                and res_label != lead_label
                and not clause.startswith(res_label)
            )
            if idx == 0 and multi_file_lead:
                need_label = False
            if per_clause_words is not None:
                c_words = clause.split()
                if len(c_words) > per_clause_words:
                    clause = " ".join(c_words[:per_clause_words]).rstrip(",;:")
            if need_label:
                clause = f"in {res_label}, {clause}"
            cand = prefix + "; ".join([*chosen_clauses, clause]) + "."
            if len(cand.split()) <= budget_words:
                chosen_clauses.append(clause)
            elif not chosen_clauses:
                for cap in (2, 1, 0):
                    comp = _compact_fact_clause(clause, cap)
                    comp_cand = prefix + comp + "."
                    if len(comp_cand.split()) <= budget_words:
                        return comp_cand
                return _truncate_words(cand, budget_words)
            else:
                break
        if not chosen_clauses:
            return _truncate_words(prefix + pairs[0][1].text.strip(), budget_words)
        return prefix + "; ".join(chosen_clauses) + "."

    if len(required_labels) > 1:
        for list_cap in (None, 2, 1, 0):
            headline = _assemble(selected, list_cap)
            if all(lbl in headline for lbl in required_labels):
                return headline
        per_clause = max(
            6, (budget_words - len(prefix.split()) - 2 * len(selected)) // len(selected)
        )
        for cap_w in (per_clause + 4, per_clause, max(5, per_clause - 2)):
            headline = _assemble(selected, 0, per_clause_words=cap_w)
            if all(lbl in headline for lbl in required_labels):
                return headline
    return _assemble(selected, None)


def _build_impact_headline(
    ranked: Sequence[tuple[PrimitiveResult, Fact]],
    budget_words: int,
    *,
    question: str,
    display_labels: Mapping[int, str] | None,
) -> str | None:
    """Pack high impact operational evidence and a named conflict into speech."""
    operational = [
        pair
        for pair in ranked
        if pair[1].kind.startswith(("expiry_", "anomaly_", "urgent_dates", "open_orders"))
    ]
    conflicts = [pair for pair in ranked if pair[1].kind == "conflict_scan"]
    if not operational or not conflicts:
        return None
    operational.sort(key=lambda pair: _conflict_priority(pair[1]), reverse=True)
    chosen = [operational[0]]

    def aspect(kind: str) -> str:
        return "expiry" if kind.startswith("expiry_") else kind

    first_kind = aspect(operational[0][1].kind)
    second = next((p for p in operational[1:] if aspect(p[1].kind) != first_kind), None)
    if second is not None:
        chosen.append(second)
    chosen.append(max(conflicts, key=lambda pair: _conflict_priority(pair[1])))

    res, fact = chosen[0]
    clause = _impact_compact_clause(fact)
    if fact.kind == "anomaly_reorder_order_gap":
        # The producer's first sentence is a complete summary; its example
        # list can consume the whole speech budget without adding scope.
        clause = clause.split("; only ", 1)[0]
    label = _fact_label(res, fact, display_labels=display_labels, question=question)
    prefix = "From your files: "
    # Mention priority explicitly where positive expiry/order-gap evidence is
    # the lead finding, while leaving its supported values and entity together.
    if (
        fact.kind in ("expiry_zero_contrast", "expiry_window_stock", "anomaly_reorder_order_gap")
        and _conflict_priority(fact) >= 4
    ):
        clause = f"Priority: {clause}"
    clauses = [clause]
    for res, fact in chosen[1:]:
        part = _impact_compact_clause(fact)
        part_label = _fact_label(res, fact, display_labels=display_labels, question=question)
        if part_label != label and not part.startswith(part_label) and fact.kind != "conflict_scan":
            part = f"in {part_label}, {part}"
        candidate = prefix + "; ".join([*clauses, part]) + "."
        if len(candidate.split()) <= budget_words:
            clauses.append(part)
    result = prefix + "; ".join(clauses) + "."
    return result if len(result.split()) <= budget_words else None


def _impact_compact_clause(fact: Fact) -> str:
    """Keep the decision-bearing value pairs while dropping producer detail."""
    text = _graph_headline_clause(fact.kind, fact.text.strip().rstrip("."))
    if fact.kind == "expiry_zero_contrast":
        m = re.match(r"(.+?) has 0 past-due items vs (.+?) with (\d+[\d,]*) past-due lines", text)
        if m:
            return f"{m.group(2)} has {m.group(3)} past-due lines"
    if fact.kind == "anomaly_reorder_order_gap":
        m = re.match(
            r"Of (\d+[\d,]*) items at or below (.+?), (\d+[\d,]*) have no open order", text
        )
        if m:
            return f"{m.group(3)} of {m.group(1)} items at or below {m.group(2)} have no open order"
    if fact.kind == "conflict_scan":
        if len(fact.entities) >= 6:
            entity, attribute, file_a, file_b, value_a, value_b = fact.entities[:6]
            return f"{entity} {attribute}: {file_a} says {value_a}, {file_b} says {value_b}"
        match = re.search(
            r"Cross-file conflict on (.+?) for (.+?): (.+?) says (.+?), (.+?) says (.+)$",
            text,
        )
        if match:
            attribute, entity, file_a, value_a, file_b, value_b = match.groups()
            return f"{entity} {attribute}: {file_a} says {value_a}, {file_b} says {value_b}"
    return text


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

    headline_labels, section_labels = _compute_render_labels(primitive_results, question=question)
    ranked = _rank_facts(primitive_results, question, route_class=route_class)
    headline = _build_headline_from_facts(
        ranked,
        budget_words=budget_words,
        question=question,
        display_labels=headline_labels,
        route_class=route_class,
    )
    sections_list: list[str] = []
    for res, fact in ranked:
        if fact.kind in (
            "compare_sizes",
            "compare_counts",
            "compare_gap",
            "compare_top_gaps",
            "compare_antijoin_share",
            "compare_sensitivity",
            "entity_lookup",
            "expiry_zero_contrast",
            "conflict_scan",
        ) or (fact.kind == "side_total_value" and len(fact.covered_files) > 1):
            sections_list.append(f"- {fact.text}")
        else:
            sec_lbl = _fact_label(res, fact, display_labels=section_labels, question=question)
            if fact.text.startswith(sec_lbl):
                sections_list.append(f"- {fact.text}")
            else:
                sections_list.append(f"- {sec_lbl}: {fact.text}")
    sections = tuple(sections_list)
    sources = tuple(
        dict.fromkeys(
            f
            for res in primitive_results
            for f in ([res.file, *res.extra_files] if res.extra_files else [res.file])
            if f
        )
    )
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
    stripped = _HYPHEN_CODE_RE.sub(" ", stripped)
    stripped = _CODE_ENTITY_RE.sub(" ", stripped)
    nums: list[float] = []
    for raw in _NUMBER_RE.findall(stripped):
        with contextlib.suppress(ValueError):
            nums.append(float(raw.replace(",", "")))
    return dates, nums


def _extract_numbers_with_deriv_context(text: str) -> list[tuple[float, bool, bool]]:
    stripped = _ISO_DATE_RE.sub(" ", text or "")
    stripped = _HYPHEN_CODE_RE.sub(" ", stripped)
    stripped = _CODE_ENTITY_RE.sub(" ", stripped)
    out: list[tuple[float, bool, bool]] = []
    for m in _NUMBER_RE.finditer(stripped):
        with contextlib.suppress(ValueError):
            raw = m.group(0)
            val = float(raw.replace(",", ""))
            after_tail = stripped[m.end() :]
            after = after_tail[:2].lstrip()
            has_pct_sign = after.startswith("%")
            win = stripped[max(0, m.start() - 24) : min(len(stripped), m.end() + 24)]
            win_words = {w.lower() for w in re.findall(r"[A-Za-z]+", win)}
            in_ctx = has_pct_sign or bool(win_words & _DERIV_CONTEXT_WORDS)
            is_plain_int = "." not in raw and not raw.startswith("-") and not has_pct_sign
            require_exact_int = is_plain_int and (
                _EXACT_COUNT_OF_RE.match(after_tail) is not None
                or _EXACT_COUNT_ON_RE.search(stripped[: m.start()]) is not None
                or _EXACT_COUNT_UNIT_RE.match(after_tail) is not None
            )
            out.append((val, in_ctx and not require_exact_int, require_exact_int))
    return out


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


@dataclass(frozen=True)
class _ResTracePool:
    deriv_pairs: tuple[tuple[float, float, tuple[float, ...]], ...]
    fact_entries: tuple[tuple[frozenset[str], tuple[float, ...]], ...]
    add_diff_entries: tuple[tuple[frozenset[str], tuple[float, ...]], ...]


def _pair_derivations(a: float, b: float) -> tuple[float, ...]:
    out = [a + b, a - b, b - a, a * b]
    if abs(b) > 1e-12:
        out.extend((a / b, 100.0 * a / b, 100.0 * (a - b) / b, 100.0 * abs(a - b) / b))
    if abs(a) > 1e-12 and a != b:
        out.extend((b / a, 100.0 * b / a, 100.0 * (b - a) / a, 100.0 * abs(b - a) / a))
    return tuple(out)


def _build_res_trace_pool(
    res: PrimitiveResult,
    allowed_dates: set[str],
    allowed_strings: list[str],
    global_direct_nums: list[float],
    *,
    question: str = "",
) -> _ResTracePool:
    res_direct: list[float] = []
    deriv_base: list[float] = []
    seen_deriv: set[float] = set()

    def _add_deriv(val: float) -> None:
        if math.isfinite(val) and val not in seen_deriv and len(deriv_base) < 80:
            seen_deriv.add(val)
            deriv_base.append(val)

    fact_entries: list[tuple[frozenset[str], tuple[float, ...]]] = []
    add_diff_entries: list[tuple[frozenset[str], tuple[float, ...]]] = []
    for fact in res.facts:
        f_dates, f_text_nums = _extract_dates_and_numbers(fact.text)
        allowed_dates.update(f_dates)
        explicit_nums = [float(n) for n in fact.numbers if math.isfinite(n)]
        f_nums_all = list(explicit_nums)
        for tn in f_text_nums:
            if not any(abs(tn - en) <= 0.005 for en in explicit_nums):
                f_nums_all.append(tn)
        res_direct.extend(explicit_nums)
        res_direct.extend(f_text_nums)
        for n in explicit_nums:
            _add_deriv(n)
        for tn in f_text_nums:
            if not any(abs(tn - en) <= 0.005 for en in explicit_nums):
                _add_deriv(tn)
        f_stems = frozenset(_content_stems(fact.text, exclude=_STOPWORDS))
        fact_entries.append((f_stems, tuple(f_nums_all)))
        # Never mix compare percentages with counts in 1-step add/diff tracing (e.g. 100% - 1 = 99)
        if fact.kind == "compare_sensitivity":
            sens_counts = tuple(float(n) for n in fact.numbers[2:] if math.isfinite(n))
            if sens_counts:
                add_diff_entries.append((f_stems, sens_counts))
        elif fact.kind not in ("compare_gap", "compare_antijoin_share", *_GRAPH_EXACT_FACT_KINDS):
            add_diff_entries.append((f_stems, tuple(f_nums_all)))
        allowed_strings.append(fact.text)
        allowed_strings.extend(fact.entities)

    res_label = _result_label(res)
    file_stem = Path(res.file).stem if res.file else ""
    allowed_strings.extend([res.sheet, res.file, file_stem, res_label, res.table_name])
    # Map display names <-> raw labels so display-form entities always trace
    sheet_parts = [s.strip() for s in (res.sheet or "").split(" vs ") if s.strip()]
    files_all = [f for f in (res.file, *res.extra_files) if f]
    for f_item in files_all or [res.table_name]:
        f_stem = Path(f_item).stem if f_item else ""
        allowed_strings.extend(
            [
                f_item,
                f_stem,
                display_name(f_item, ""),
                display_name(f_item, "", question=question),
            ]
        )
        for sp in sheet_parts or [res.sheet]:
            allowed_strings.extend(
                [
                    sp,
                    display_name(f_item, sp),
                    display_name(f_item, sp, question=question),
                ]
            )
    allowed_strings.extend(
        [
            display_name(res.file or res.table_name, res.sheet),
            display_name(res.file or res.table_name, res.sheet, question=question),
        ]
    )
    lbl_dates, lbl_nums = _extract_dates_and_numbers(res_label)
    allowed_dates.update(lbl_dates)
    res_direct.extend(lbl_nums)

    metric_nums: list[float] = []
    metrics_for_nums = (
        {k: v for k, v in res.metrics.items() if k != "unparsed"}
        if res.primitive == "graph_analyze"
        else res.metrics
    )
    _collect_numbers_recursive(metrics_for_nums, metric_nums)
    _collect_strings_recursive(res.metrics, allowed_strings)
    res_direct.extend(metric_nums)
    for mn in metric_nums:
        if not any(abs(mn - db) <= 0.005 for db in deriv_base):
            _add_deriv(mn)
    for ln in lbl_nums:
        _add_deriv(ln)

    neg_nums = [-n for n in res_direct if n < 0]
    global_direct_nums.extend(res_direct)
    global_direct_nums.extend(neg_nums)

    deriv_pairs: list[tuple[float, float, tuple[float, ...]]] = []
    for i, a in enumerate(deriv_base):
        for b in deriv_base[i:]:
            deriv_pairs.append((a, b, _pair_derivations(a, b)))
    return _ResTracePool(
        deriv_pairs=tuple(deriv_pairs),
        fact_entries=tuple(fact_entries),
        add_diff_entries=tuple(add_diff_entries),
    )


def _number_traces(
    val: float,
    text_stems: frozenset[str],
    base_nums: Sequence[float],
    res_pools: Sequence[_ResTracePool],
    *,
    allow_ratio_deriv: bool = True,
) -> bool:
    if any(_matches_with_tolerance(val, ref) for ref in base_nums):
        return True
    for pool in res_pools:
        if not allow_ratio_deriv:
            if not text_stems:
                continue
            for f_stems, f_nums in pool.add_diff_entries:
                if not (text_stems & f_stems):
                    continue
                for i, a in enumerate(f_nums):
                    for b in f_nums[i + 1 :]:
                        if any(_matches_with_tolerance(val, d) for d in (a + b, a - b, b - a)):
                            return True
            continue
        matched_pairs: dict[tuple[float, float], tuple[float, float]] = {}
        for a, b, dvals in pool.deriv_pairs:
            if any(_matches_with_tolerance(val, d) for d in dvals):
                key = (round(min(a, b), 4), round(max(a, b), 4))
                matched_pairs.setdefault(key, (a, b))
        if not matched_pairs:
            continue
        if len(matched_pairs) < 3:
            return True
        if not text_stems:
            continue
        for a, b in matched_pairs.values():
            for f_stems, f_nums in pool.fact_entries:
                if (
                    (text_stems & f_stems)
                    and any(abs(x - a) <= 1e-6 for x in f_nums)
                    and any(abs(x - b) <= 1e-6 for x in f_nums)
                ):
                    return True
    return False


_SAFE_TITLE_PHRASES_NORM: frozenset[str] = frozenset(_norm_name(p) for p in _SAFE_TITLE_PHRASES)


def _norm_entity(text: str) -> str:
    return _norm_name(text)


def _text_is_faithful(
    text: str,
    *,
    base_nums: Sequence[float],
    res_pools: Sequence[_ResTracePool],
    allowed_dates: set[str],
    allowed_entities_norm: set[str],
    allowed_blob_norm: str,
    allowed_years: set[int] | frozenset[int] = frozenset(),
    require_exact_graph_nums: bool = False,
) -> bool:
    dates, _ = _extract_dates_and_numbers(text)
    for d in dates:
        if d not in allowed_dates:
            return False
    range_years = {int(m.group(1)) for m in _YEAR_RANGE_RE.finditer(text or "")}
    text_stems = frozenset(_content_stems(text, exclude=_STOPWORDS))
    exact_prim_ints = {
        int(round(ref)) for ref in base_nums if math.isfinite(ref) and abs(ref - round(ref)) <= 1e-9
    }
    for n, in_deriv_ctx, require_exact_int in _extract_numbers_with_deriv_context(text):
        if require_exact_int:
            if n.is_integer() and int(round(n)) in exact_prim_ints:
                continue
            return False
        if require_exact_graph_nums and not in_deriv_ctx:
            if any(abs(n - ref) <= 1e-6 for ref in base_nums):
                continue
            if (
                allowed_years
                and n.is_integer()
                and int(n) in allowed_years
                and int(n) in range_years
            ):
                continue
            return False
        if _number_traces(n, text_stems, base_nums, res_pools, allow_ratio_deriv=in_deriv_ctx):
            continue
        if allowed_years and n.is_integer() and int(n) in allowed_years and int(n) in range_years:
            continue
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
        for ef in res.extra_files:
            if _name_match_tokens(Path(ef).stem, question):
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
        for ef in res.extra_files:
            res_toks.update(_domain_tokens(Path(ef).stem))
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

    res_pools: list[_ResTracePool] = []
    for res in primitive_results:
        if res.report_date:
            allowed_dates.add(res.report_date)
        res_pools.append(
            _build_res_trace_pool(res, allowed_dates, allowed_strings, prim_nums, question=question)
        )
    headline_labels, section_labels = _compute_render_labels(primitive_results, question=question)
    for lbl in (*headline_labels.values(), *section_labels.values()):
        if lbl:
            allowed_strings.append(lbl)
            _, lbl_n = _extract_dates_and_numbers(lbl)
            prim_nums.extend(lbl_n)

    allowed_years: set[int] = set()
    parsed_dates: list[dt.date] = []
    for d_str in allowed_dates:
        if len(d_str) >= 10:
            with contextlib.suppress(ValueError):
                pd = dt.date.fromisoformat(d_str[:10])
                allowed_years.add(pd.year)
                parsed_dates.append(pd)
    if 2 <= len(parsed_dates) <= 30:
        for i, d1 in enumerate(parsed_dates):
            for d2 in parsed_dates[i + 1 :]:
                prim_nums.append(float(abs((d1 - d2).days)))

    allowed_entities_norm = {_norm_entity(s) for s in allowed_strings if s.strip()}
    allowed_blob_norm = " | ".join(allowed_entities_norm)
    exact_graph = all(r.primitive == "graph_analyze" for r in primitive_results)

    kept_sections: list[str] = []
    dropped: list[str] = list(pre_dropped)
    for bullet in rendered.sections:
        if _text_is_faithful(
            bullet,
            base_nums=prim_nums,
            res_pools=res_pools,
            allowed_dates=allowed_dates,
            allowed_entities_norm=allowed_entities_norm,
            allowed_blob_norm=allowed_blob_norm,
            allowed_years=allowed_years,
            require_exact_graph_nums=exact_graph,
        ):
            kept_sections.append(bullet)
        else:
            dropped.append(bullet)

    headline = (rendered.headline or "").strip()
    headline_ok = bool(headline) and _text_is_faithful(
        headline,
        base_nums=prim_nums,
        res_pools=res_pools,
        allowed_dates=allowed_dates,
        allowed_entities_norm=allowed_entities_norm,
        allowed_blob_norm=allowed_blob_norm,
        allowed_years=allowed_years,
        require_exact_graph_nums=exact_graph,
    )
    if not headline_ok:
        fallback = _build_headline_from_facts(
            ranked_eligible,
            budget_words=45,
            question=question,
            display_labels=headline_labels,
            route_class=route_class,
        )
        if fallback and _text_is_faithful(
            fallback,
            base_nums=prim_nums,
            res_pools=res_pools,
            allowed_dates=allowed_dates,
            allowed_entities_norm=allowed_entities_norm,
            allowed_blob_norm=allowed_blob_norm,
            allowed_years=allowed_years,
            require_exact_graph_nums=exact_graph,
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

    sources = tuple(
        dict.fromkeys(
            f
            for res in primitive_results
            for f in ([res.file, *res.extra_files] if res.extra_files else [res.file])
            if f
        )
    )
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


def _same_role_structure(a: TableEntry, b: TableEntry) -> bool:
    roles_a = set(a.roles) & _STRUCTURE_ROLES
    roles_b = set(b.roles) & _STRUCTURE_ROLES
    return bool(roles_a) and roles_a == roles_b


def _select_compare_pair(
    db: Path | str,
    catalog: Catalog,
    scoped_tables: Sequence[TableEntry],
    question: str,
) -> tuple[TableEntry, TableEntry] | None:
    """Pick the best comparable pair of tables, preferring cross-file key overlap."""
    if len(scoped_tables) < 2:
        return None
    scoped_files = {t.file for t in scoped_tables if t.file}
    if len(scoped_tables) < len(catalog.tables) and len(scoped_files) <= 1:
        sheet_hits = sum(1 for t in scoped_tables if _name_match_tokens(t.sheet, question))
        if sheet_hits < 2 and not re.search(r"\b(?:sheets?|tabs?)\b", question or "", re.I):
            return None

    capable = [t for t in scoped_tables if _is_rollup_capable(t)]
    if len(capable) < 2:
        return None

    q_tokens = _domain_tokens(question)
    q_overlaps = {t.table_name: len(_table_query_overlap(t, q_tokens, question)) for t in capable}

    cross_pairs: list[tuple[TableEntry, TableEntry]] = []
    same_pairs: list[tuple[TableEntry, TableEntry]] = []
    for i, a in enumerate(capable):
        for b in capable[i + 1 :]:
            if not _same_role_structure(a, b):
                continue
            if a.file and b.file and a.file != b.file:
                cross_pairs.append((a, b))
            elif a.file == b.file and a.table_name != b.table_name:
                same_pairs.append((a, b))

    def _best_from(
        pairs: Sequence[tuple[TableEntry, TableEntry]],
    ) -> tuple[TableEntry, TableEntry] | None:
        scored: list[tuple[int, int, int, str, str, TableEntry, TableEntry]] = []
        for a, b in pairs:
            key_res = _discover_join_key(db, a, b)
            if key_res is None:
                continue
            overlap = key_res[2]
            scored.append(
                (
                    -overlap,
                    -(q_overlaps.get(a.table_name, 0) + q_overlaps.get(b.table_name, 0)),
                    -(a.row_count + b.row_count),
                    a.table_name,
                    b.table_name,
                    a,
                    b,
                )
            )
        if not scored:
            return None
        scored.sort(key=lambda t: (t[0], t[1], t[2], t[3], t[4]))
        return scored[0][5], scored[0][6]

    return _best_from(cross_pairs) or _best_from(same_pairs)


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


def _augment_catalog_with_graph(catalog: Catalog, graph: GraphData) -> Catalog:
    """Enrich ``catalog`` with graph source, group, and code schema tokens for Gate 0."""
    schema_toks = set(catalog.schema_tokens)
    schema_freq = dict(catalog.schema_freq)
    phrases = list(catalog.phrase_values)
    codes = list(catalog.code_values)
    ent_phrases = list(catalog.entity_phrases)
    fnames = list(catalog.file_names)

    def _bump(unit: set[str]) -> None:
        for tok in unit:
            schema_freq[tok] = schema_freq.get(tok, 0) + 1
            schema_toks.add(tok)

    for src in graph.source_files:
        if src and src not in fnames:
            fnames.append(src)
        if src:
            _bump(_domain_tokens(Path(src).stem))

    if graph.has_prereq_table and graph.nodes:
        table_unit: set[str] = {
            "course",
            "courses",
            "curriculum",
            "curricula",
            "prerequisite",
            "prerequisites",
            "prereq",
            "prereqs",
            "bottleneck",
            "bottlenecks",
        }
        for node in graph.nodes.values():
            if node.group:
                for tok in _domain_tokens(node.group):
                    if not tok.isdigit():
                        table_unit.add(tok)
            if node.code:
                c_low = node.code.strip().lower()
                if c_low:
                    codes.append(c_low)
            if node.title:
                ent_phrases.extend(_extract_entity_phrases(node.title))
                words = [w for w in _norm_name(node.title).split() if w not in _STOPWORDS]
                if len(words) >= 2:
                    phrases.append(" ".join(words))
        _bump(table_unit)

    if graph.has_tree and graph.tree_nodes:
        tree_unit: set[str] = {
            "org",
            "chart",
            "hierarchy",
            "layer",
            "layers",
            "span",
            "reporting",
            "subtree",
        }
        for node in graph.tree_nodes.values():
            if node.label:
                ent_phrases.extend(_extract_entity_phrases(node.label))
                cleaned = _clean_tree_label(node.label)
                ent_phrases.extend(_extract_entity_phrases(cleaned))
        _bump(tree_unit)

    frozen_schema = frozenset(schema_toks)
    return Catalog(
        tables=catalog.tables,
        file_names=tuple(dict.fromkeys(f for f in fnames if f)),
        report_date=catalog.report_date,
        vocab_tokens=frozen_schema,
        schema_tokens=frozen_schema,
        entity_tokens=catalog.entity_tokens,
        schema_freq=schema_freq,
        phrase_values=tuple(dict.fromkeys(phrases)),
        code_values=tuple(dict.fromkeys(codes)),
        entity_phrases=tuple(dict.fromkeys(ent_phrases)),
    )


_UNRES_SPEC_FUNCTION_WORDS = (
    "a an and are as at be been by can could did do does for from had has have how if in is it "
    "of on or per than that the their there these this those to was were what when where which "
    "who whom whose why will with would"
)
_UNRES_SPEC_RE = re.compile(
    r"\b([A-Z][A-Za-z-]+(?:\s+[A-Za-z][A-Za-z-]+){0,2}\s+\d+(?:\.\d+)?"
    r"(?:[A-Za-z%]{1,12}|\s+(?!(?:"
    + "|".join(_UNRES_SPEC_FUNCTION_WORDS.split())
    + r")\b)[A-Za-z%]{1,12})?)"
    r"(?![A-Za-z])"
)
_SPEC_WORD_FUZZY = 0.85
_SPEC_MAX_EXTRA_TOKENS = 4
_YEAR_TOKEN_RE = re.compile(r"^(?:19|20)\d{2}$")


def spec_phrase_match(query_norm: str, phrase_norm: str) -> bool:
    """Nearest-match test for a product-like phrase with a size ("virginia can 150 g").

    Numbers must be EXACTLY present (a 100 g item is not a 200 g item, however similar the
    words look); words match fuzzily (typos, plurals) and short unit words match when one is a
    prefix of the other ("l" ~ "liter", "g" ~ "gram"). No unit list is needed: any
    alphabetic suffix is just another word. Used so a size written differently from the data
    still resolves, while a size the data does not hold does not."""
    q = query_norm.split()
    c = phrase_norm.split()
    if not q or not c or len(c) > len(q) + _SPEC_MAX_EXTRA_TOKENS:
        return False
    q_nums = {t for t in q if t[0].isdigit()}
    c_nums = {t for t in c if t[0].isdigit()}
    if not q_nums or not q_nums <= c_nums:
        return False
    c_words = [t for t in c if not t[0].isdigit()]
    for w in (t for t in q if not t[0].isdigit()):
        hit = False
        for cw in c_words:
            if cw == w:
                hit = True
            elif min(len(w), len(cw)) <= 3:
                hit = cw.startswith(w) or w.startswith(cw)
            else:
                hit = difflib.SequenceMatcher(None, w, cw).ratio() >= _SPEC_WORD_FUZZY
            if hit:
                break
        if not hit:
            return False
    return True


_UNRES_NAME_RE = re.compile(r"\b[A-Z][a-z]+(?:[ ]+[A-Z][a-z]+)*\b")
_UNRES_CODE_RE = re.compile(r"\b[A-Z]{1,5}-?\d{2,6}\b")
_UNRES_STOP = frozenset(
    [
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "where",
        "when",
        "why",
        "how",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "can",
        "could",
        "will",
        "would",
        "should",
        "may",
        "might",
        "tell",
        "give",
        "show",
        "list",
        "find",
        "the",
        "a",
        "an",
        "if",
        "please",
        "and",
        "or",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "i",
    ]
)


def _unresolved_named_entity(question: str, catalog: Catalog) -> bool:
    """True when the question names a specific person, product spec or code that exists
    nowhere in the corpus (so an unscoped total or count would answer the wrong question).

    Candidates: capitalised names that are not the first word of the sentence, a capitalised
    product followed by a number and a unit ("Ibuprofen 600 mg"), and code-like ids. A
    candidate is resolved when it occurs inside a known phrase/code/file name, or (plain
    names only) when every one of its tokens is in the corpus vocabulary."""
    q = re.sub(r"(?:'|\u2019)s\b", "", str(question or ""))
    if not q.strip():
        return False
    phrases = [
        _norm_name(x)
        for x in (*catalog.entity_phrases, *catalog.phrase_values, *catalog.code_values)
    ]
    phrases.extend(_norm_name(Path(f).stem) for f in catalog.file_names)
    for tbl in catalog.tables:
        phrases.extend(
            _norm_name(x)
            for x in (tbl.sheet, tbl.table_name, Path(tbl.file).stem if tbl.file else "")
            if x
        )
        phrases.extend(
            _norm_name(x) for x in (*tbl.entity_phrases, *tbl.phrase_values, *tbl.code_values)
        )
    blob = " " + " | ".join(phrases) + " "
    universe = set(catalog.vocab_tokens) | set(catalog.entity_tokens) | set(catalog.schema_tokens)
    for f in catalog.file_names:
        universe.update(_norm_name(Path(f).stem).split())
    if not universe and not phrases:
        return False

    def in_phrases(span: str) -> bool:
        return f" {_norm_name(span)} " in blob or f" {_norm_name(span)} " in blob.replace("|", " ")

    spec_spans = [m.group(1) for m in _UNRES_SPEC_RE.finditer(q)]

    def spec_resolved(span: str) -> bool:
        norm = _norm_name(span)
        if not norm or _YEAR_TOKEN_RE.match(norm.split()[-1]):
            return True  # not a product spec (a year or nothing)
        return in_phrases(span) or any(spec_phrase_match(norm, ph) for ph in phrases)

    for span in spec_spans:
        words = span.split()
        # the span may start with a capitalised sentence opener ("Compare Bakery 7"): the spec
        # is resolved when the span or any suffix that starts at a capitalised word is known
        starts = [i for i, w in enumerate(words) if w[:1].isupper() and len(words) - i >= 2]
        if not starts:
            continue
        if not any(spec_resolved(" ".join(words[i:])) for i in starts):
            return True  # a product/spec the data does not hold, whether or not its head word is
    for m in _UNRES_CODE_RE.finditer(q):
        if not in_phrases(m.group(0)):
            return True
    spec_words = {w for sp in spec_spans for w in _norm_name(sp).split()}
    for m in _UNRES_NAME_RE.finditer(q):
        before = q[: m.start()].rstrip()
        if not before or before[-1] in ".!?:;":
            continue  # the first word of a sentence is capitalised by grammar, not by name
        span = m.group(0)
        toks = [t for t in _norm_name(span).split() if t and t not in spec_words]
        toks = [t for t in toks if t not in _UNRES_STOP]
        if not toks:
            continue
        if in_phrases(span):
            continue
        if any(t not in universe for t in toks if t.isalpha() and len(t) >= 3):
            return True
    return False


_AGG_ASK_RE = re.compile(
    r"\b(?:how\s+many|how\s+much|total|sum\s+of|average|avg|mean|count\s+of|number\s+of)\s+"
    r"(?P<x>[^?.,;:]+)",
    re.IGNORECASE,
)
_AGG_X_STOP_TEXT = (
    "item items record records entry entries thing things number count total all any each "
    "every current currently today now do does did have has had are is was were be been of in "
    "on at for from to by with as per the a an and or that which who whom whose this these "
    "those january february march april may june july august september october november "
    "december monday tuesday wednesday thursday friday saturday sunday start starting begin "
    "beginning end ending since until before after during within next last past coming "
    "upcoming still yet already"
)
_AGG_X_STOP = frozenset(_AGG_X_STOP_TEXT.split())
_AGG_X_MAX_WORDS = 7


def _aggregate_metric_covered(question: str, evidence_text: str) -> bool:
    """True unless the question asks for an aggregate ("how many X", "total X") whose subject X
    is mostly absent from the facts V2 would speak.

    A bare aggregate request is the SQL lane's job. V2 may answer it after a miss only when the
    words naming what is being counted or summed appear in the facts (table, column, group or
    entity names); otherwise it would answer a different question with a verified-looking fact.
    At least half of the subject's content stems must be covered."""
    m = _AGG_ASK_RE.search(question or "")
    if m is None:
        return True
    words = m.group("x").split()[:_AGG_X_MAX_WORDS]
    subject = [
        w
        for w in _norm_name(" ".join(words)).split()
        if w not in _STOPWORDS and w not in _AGG_X_STOP and not w.isdigit()
    ]
    if not subject:
        return True
    ev_stems = _content_stems(evidence_text)
    covered = sum(1 for w in subject if any(v in ev_stems for v in _stem_variants(w)))
    return covered / len(subject) >= 0.5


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
    passages: Sequence[Mapping[str, Any]] | None = None,
) -> DocResult | None:
    """Run V2 analysis: Gate 0 -> route -> rollup/compare/graph -> render -> verify.

    Returns ``None`` when budget is below 2.0 s, Gate 0 declines, the router selects
    a class not yet executed (``conflict``/``web``/``transform``), ``graph`` has no
    non-trivial graph from ``passages``, or the faithfulness gate abstains.
    """
    now_mono = time.monotonic()
    t0 = now_mono if started is None else float(started)
    remaining = float(budget_s) - max(0.0, now_mono - t0)
    if remaining < MIN_BUDGET_REMAINING_S:
        return None

    resolved_db: Path | str | None = sheets_db or os.environ.get("VOICE_AGENT_SHEETS_DB") or None
    has_db = resolved_db is not None and Path(resolved_db).is_file()
    graph_extracted: tuple[GraphData, tuple[str, ...]] | None = None
    if passages:
        graph_extracted = _extract_graph_from_passages(passages, question)

    if not has_db and graph_extracted is None:
        return None

    extra_file_names = list(file_names)
    if passages:
        for p in passages:
            if isinstance(p, Mapping):
                src = str(p.get("source") or p.get("file") or p.get("rel_key") or "").strip()
                if src and src not in extra_file_names:
                    extra_file_names.append(src)

    catalog = corpus_catalog(
        cards,
        resolved_db if has_db else None,
        file_names=extra_file_names,
    )
    if graph_extracted is not None:
        catalog = _augment_catalog_with_graph(catalog, graph_extracted[0])
    if not catalog.tables and graph_extracted is None:
        return None

    intent = parse_intent(question, list(catalog.file_names))
    grounding = grounded(question, catalog, intent)
    if grounding is None:
        return None

    route_class = route(question, grounding)
    if route_class not in ("rollup", "plan", "compare", "graph", "conflict"):
        return None
    if route_class != "graph" and _unresolved_named_entity(question, catalog):
        return None  # the question names an entity the data does not hold: never answer a total

    primitive_results: list[PrimitiveResult] = []
    if route_class == "graph":
        if graph_extracted is None:
            return None
        graph_obj, g_matched = graph_extracted
        g_res = graph_analyze(graph_obj, question, top_k=top_k)
        if not g_res.facts:
            return None
        if g_matched and not g_res.matched_tokens:
            g_res = PrimitiveResult(
                primitive=g_res.primitive,
                table_name=g_res.table_name,
                file=g_res.file,
                sheet=g_res.sheet,
                report_date=g_res.report_date,
                row_count=g_res.row_count,
                facts=g_res.facts,
                metrics=g_res.metrics,
                matched_tokens=g_matched,
                dropped_facts=g_res.dropped_facts,
                extra_files=g_res.extra_files,
            )
        primitive_results.append(g_res)
    else:
        if not has_db or not catalog.tables or resolved_db is None:
            return None
        scoped_tables = _scope_tables(catalog, question)
        fallback_date = now.date().isoformat() if now is not None else dt.date.today().isoformat()
        if route_class == "compare":
            pair = _select_compare_pair(resolved_db, catalog, scoped_tables, question)
            if pair is None:
                return None
            entry_a, entry_b = pair
            rep_date = (
                entry_a.report_date or entry_b.report_date or catalog.report_date or fallback_date
            )
            primitive_results.append(
                table_compare_join(resolved_db, entry_a, entry_b, question, rep_date, top_k=top_k)
            )
        elif route_class == "conflict":
            from voice_pipeline import doc_packs as _doc_packs

            conflict_tables = (
                scoped_tables
                if len({t.file for t in scoped_tables if t.file}) >= 2
                else list(catalog.tables)
            )
            cat_rep = catalog.report_date or fallback_date
            conflict_files = list(dict.fromkeys(t.file for t in conflict_tables if t.file))
            exp_res = _doc_packs.expiry_window_stock(
                resolved_db, conflict_tables, question, cat_rep, top_k=3
            )
            anom_res = _doc_packs.anomaly_scan(
                resolved_db,
                conflict_tables,
                question,
                cat_rep,
                include_inactive_stock=True,
            )
            conf_res = _doc_packs.conflict_scan_pack(
                resolved_db,
                question,
                allowed_files=conflict_files,
                report_date=cat_rep,
            )
            has_missing_dates = any(
                f.kind == "date_data_quality" and (f.magnitude or 0.0) > 0.0
                for r in exp_res
                for f in r.facts
            )
            if not anom_res and not conf_res and not has_missing_dates:
                return None
            primitive_results.extend(exp_res)
            primitive_results.extend(anom_res)
            primitive_results.extend(conf_res)
        else:
            from voice_pipeline import doc_packs as _doc_packs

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

            cat_rep = catalog.report_date or fallback_date
            want_expiry_pack = (
                route_class == "plan" or _DATE_FACT_CUE_RE.search(question) is not None
            )
            expiry_pack_results = (
                _doc_packs.expiry_window_stock(
                    resolved_db,
                    scoped_tables if route_class == "plan" else targets,
                    question,
                    cat_rep,
                    top_k=3,
                )
                if want_expiry_pack
                else []
            )
            expiry_covered_tables = {
                r.table_name for r in expiry_pack_results if "__vs__" not in r.table_name
            }

            anomaly_pack_results: list[PrimitiveResult] = []
            conflict_pack_results: list[PrimitiveResult] = []
            if route_class == "plan":
                anomaly_pack_results = _doc_packs.anomaly_scan(
                    resolved_db,
                    scoped_tables,
                    question,
                    cat_rep,
                    include_inactive_stock=bool(_ANOMALY_INACTIVE_CUE_RE.search(question)),
                )
                matched_files = list(
                    dict.fromkeys(
                        t.file
                        for t in scoped_tables
                        if t.file and _table_query_overlap(t, q_tokens, question)
                    )
                )
                scoped_files = list(dict.fromkeys(t.file for t in scoped_tables if t.file))
                conflict_files_for_plan = scoped_files if len(scoped_files) <= 2 else matched_files
                if len(conflict_files_for_plan) >= 2:
                    conflict_pack_results = _doc_packs.conflict_scan_pack(
                        resolved_db,
                        question,
                        allowed_files=conflict_files_for_plan,
                        report_date=cat_rep,
                    )
            elif _ANOMALY_INACTIVE_CUE_RE.search(question):
                anomaly_pack_results = _doc_packs.anomaly_scan(
                    resolved_db,
                    targets,
                    question,
                    cat_rep,
                    include_inactive_stock=True,
                )

            overdue_covered_tables = {
                r.table_name
                for r in anomaly_pack_results
                if any(f.kind in ("anomaly_overdue_open", "open_orders_summary") for f in r.facts)
            }

            for entry in targets:
                rep_date = entry.report_date or catalog.report_date or fallback_date
                rollup_res = table_rollup(resolved_db, entry, question, rep_date, top_k=top_k)
                if (
                    entry.table_name in expiry_covered_tables
                    or entry.table_name in overdue_covered_tables
                ):
                    filtered_facts = tuple(f for f in rollup_res.facts if f.kind != "date_windows")
                    rollup_res = PrimitiveResult(
                        primitive=rollup_res.primitive,
                        table_name=rollup_res.table_name,
                        file=rollup_res.file,
                        sheet=rollup_res.sheet,
                        report_date=rollup_res.report_date,
                        row_count=rollup_res.row_count,
                        facts=filtered_facts,
                        metrics=rollup_res.metrics,
                        matched_tokens=rollup_res.matched_tokens,
                        dropped_facts=rollup_res.dropped_facts,
                        extra_files=rollup_res.extra_files,
                    )
                primitive_results.append(rollup_res)

            primitive_results.extend(expiry_pack_results)
            primitive_results.extend(anomaly_pack_results)
            primitive_results.extend(conflict_pack_results)

    rendered = render(
        primitive_results, budget_words=45, question=question, route_class=route_class
    )
    verified = verify(rendered, primitive_results, question, route_class=route_class)
    if not verified.accepted:
        return None
    if route_class in ("rollup", "plan") and not is_open_ended(question):
        evidence = " ".join(
            [
                str(rendered.headline or ""),
                *[str(x) for x in rendered.sections],
                *[str(x) for x in rendered.fact_entities],
            ]
        )
        if not _aggregate_metric_covered(question, evidence):
            return None
    return verified.as_doc_result()
