"""Trusted-source priority lists for web answers (ticket 431).

A generic registry of topics (UP is the first) with per-topic domain lists, used by
the web lanes when the flag ``DOC_TRUSTED_SOURCES`` is ON (default OFF; off = every web
path byte-identical to before). For a question that matches a topic:

  * ``search_hint`` is appended to the web system prompt (check the official sites first);
  * citation hosts are classified ``official`` / ``secondary`` / ``avoid`` / ``other``
    (exact host or subdomain only; lookalikes, userinfo, ports and casing never
    classify official) and ``tag`` turns the ``Provenance`` into a short spoken
    suffix appended to the reply;
  * the OpenRouter web seams (``voice_pipeline.hard_mode.make_hard_web``,
    ``scripts/ci_gate.make_openrouter_web``) retry ONCE with the official domains named
    in the question text when the first reply carried no official citation, and drop
    ``avoid`` hosts from the ``Sources:`` list.

The registry is data: ``config/trusted_sources.json`` (override with the
``TRUSTED_SOURCES_FILE`` env var), falling back to the built-in UP default when the
file is missing or invalid. This module is stdlib only (no I/O except the optional
JSON read of the registry file).
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: env flag gating every trusted-source behaviour; default OFF (byte-identical paths)
FLAG_ENV = "DOC_TRUSTED_SOURCES"
_FLAG_ON = frozenset({"1", "true", "on", "yes"})
#: env override for the registry file
FILE_ENV = "TRUSTED_SOURCES_FILE"
#: the registry file shipped with the repo (the UP seed)
DEFAULT_FILE = Path(__file__).resolve().parents[2] / "config" / "trusted_sources.json"


@dataclass(frozen=True)
class Topic:
    """One topic's trusted-source lists.

    ``cues`` are regex patterns (matched case-insensitively; word boundaries, a bare
    "up" never matches). The domain lists match by exact host or subdomain only.
    """

    name: str
    cues: tuple[str, ...]
    official: tuple[str, ...]
    secondary: tuple[str, ...]
    avoid: tuple[str, ...]
    note: str = ""


@dataclass
class Provenance:
    """The distinct citation hosts of a reply, bucketed by ``classify`` for the matched
    topics (first-seen order, de-duplicated). ``topic`` is the name of the first matched
    topic ("" for an empty topic list)."""

    official: list[str] = field(default_factory=list)
    secondary: list[str] = field(default_factory=list)
    other: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    topic: str = ""


def flag_on() -> bool:
    """``DOC_TRUSTED_SOURCES``: ON only for 1/true/on/yes (case-insensitive); default OFF."""
    return os.environ.get(FLAG_ENV, "").strip().lower() in _FLAG_ON


# the built-in default (also the seed in config/trusted_sources.json): the UP topic.
# Official pages verified 2026-12-05 (upd.edu.ph officials, coe.upd.edu.ph MEng AI,
# pages.upd.edu.ph AI program/catalog, crs.upd.edu.ph catalog); a UP OVPDX page described
# a different campus offering; engineerdee.com (an unverified blog) produced a claim the
# agent had repeated.
_UP_CAMPUS = r"(?:Diliman|Cebu|Manila|Los\s+Ba[n\u00f1]os|Visayas|Mindanao)"
_UP_UNIT = (
    r"(?:College|School|Institute|Hospital|Centre|Center|University|Law|Engineering|"
    r"Business|Arts|Science)"
)
UP_TOPIC = Topic(
    name="UP",
    cues=(
        rf"\bUP\s+{_UP_CAMPUS}\b",
        r"\bUPD\b",
        r"\bUniversity\s+of\s+the\s+Philippines\b",
        rf"\bUP\s+{_UP_UNIT}\b",
    ),
    official=("upd.edu.ph", "up.edu.ph"),
    secondary=("ched.gov.ph", "gov.ph", "edu.ph"),
    avoid=("engineerdee.com",),
    note=(
        "Official UP sites first (upd.edu.ph, up.edu.ph, subdomains included); CHED/gov.ph "
        "and other institutions' edu.ph pages are secondary for UP facts; engineerdee.com "
        "is an unverified blog (2026-12-05 web verification)."
    ),
)


def _parse_topic(raw: Any) -> Topic | None:
    """One ``topics[]`` entry of the registry file; None when it is malformed."""
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    cues = raw.get("cues")
    if not isinstance(name, str) or not name.strip():
        return None
    if not isinstance(cues, list) or not cues or any(not isinstance(c, str) for c in cues):
        return None

    def domains(key: str) -> tuple[str, ...] | None:
        val = raw.get(key, [])
        if val is None:
            return ()
        if not isinstance(val, list) or any(not isinstance(d, str) or not d.strip() for d in val):
            return None
        return tuple(d.strip().lower() for d in val)

    official, secondary, avoid = domains("official"), domains("secondary"), domains("avoid")
    if official is None or secondary is None or avoid is None:
        return None
    note = raw.get("note", "")
    return Topic(
        name=name.strip(),
        cues=tuple(cues),
        official=official,
        secondary=secondary,
        avoid=avoid,
        note=note if isinstance(note, str) else "",
    )


def load_registry(path: Path | str | None = None) -> tuple[Topic, ...]:
    """The topic registry from ``TRUSTED_SOURCES_FILE`` (or ``path``), falling back to the
    built-in UP default when the file is missing or invalid. File shape:
    ``{"comment": ..., "topics": [{name, cues[], official[], secondary[], avoid[], note}]}``.
    """
    raw_path = os.environ.get(FILE_ENV, "").strip() or str(path or DEFAULT_FILE)
    try:
        data = json.loads(Path(raw_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return (UP_TOPIC,)
    if not isinstance(data, dict) or not isinstance(data.get("topics"), list):
        return (UP_TOPIC,)
    topics = [t for t in (_parse_topic(x) for x in data["topics"]) if t is not None]
    return tuple(topics) if topics else (UP_TOPIC,)


def _compiled(cue: str) -> re.Pattern[str] | None:
    try:
        return re.compile(cue, re.IGNORECASE)
    except re.error:
        return None  # a cue that cannot compile is skipped, never fatal


def match_topics(text: str, registry: Sequence[Topic] = ()) -> list[Topic]:
    """The topics whose cues occur in ``text`` (case-insensitive, word-boundary; a bare
    "up" never matches). Registry order; the default registry when none is given."""
    topics = tuple(registry) if registry else load_registry()
    hits: list[Topic] = []
    for topic in topics:
        if any((rx := _compiled(cue)) is not None and rx.search(text) for cue in topic.cues):
            hits.append(topic)
    return hits


def _host_of(url: str) -> str:
    """The lowercased hostname of ``url`` with any trailing dot removed; '' when it has
    none. The parser handles userinfo (``https://***@evil.com/`` gives ``evil.com``),
    ports, uppercase and a trailing dot on the host; a scheme-less string has no host."""
    try:
        host = urllib.parse.urlsplit(str(url)).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def _is_domain(host: str, domain: str) -> bool:
    """Exact host or subdomain ONLY: ``host == domain`` or ``host.endswith('.' + domain)``
    (so ``upd.edu.ph.evil.com`` and ``notup.edu.ph`` never match ``upd.edu.ph``)."""
    d = domain.lower().rstrip(".")
    return host == d or host.endswith("." + d)


def classify(url: str, topics: Sequence[Topic]) -> str:
    """``'official' | 'secondary' | 'avoid' | 'other'`` for the host of ``url`` against
    ``topics``. Lookalikes (``upd.edu.ph.evil.com``, ``notup.edu.ph``, ``upd-edu.ph``),
    userinfo tricks (``https://***@evil.com/``), ports and uppercase all classify by the
    real host only - none of them may come back ``official`` for a domain they do not own."""
    host = _host_of(url)
    if not host:
        return "other"
    for topic in topics:
        if any(_is_domain(host, d) for d in topic.official):
            return "official"
    for topic in topics:
        if any(_is_domain(host, d) for d in topic.secondary):
            return "secondary"
    for topic in topics:
        if any(_is_domain(host, d) for d in topic.avoid):
            return "avoid"
    return "other"


def provenance(sources: Sequence[tuple[str, str]], topics: Sequence[Topic]) -> Provenance:
    """The distinct hosts of ``sources`` (a sequence of (title, uri) pairs, as carried by
    ``gemini_grounding.Grounded.sources`` or an OpenRouter ``url_citation`` annotation)
    bucketed by ``classify``."""
    prov = Provenance(topic=topics[0].name if topics else "")
    for _title, uri in sources:
        host = _host_of(uri)
        if not host:
            continue
        bucket = {
            "official": prov.official,
            "secondary": prov.secondary,
            "other": prov.other,
            "avoid": prov.avoid,
        }[classify(uri, topics)]
        if host not in bucket:
            bucket.append(host)
    return prov


def official_domains(topics: Sequence[Topic]) -> list[str]:
    """The official domains of the matched topics, in registry order, de-duplicated."""
    domains: list[str] = []
    for topic in topics:
        for domain in topic.official:
            if domain not in domains:
                domains.append(domain)
    return domains


def search_hint(topics: Sequence[Topic]) -> str:
    """The one-or-two-sentence instruction appended to the web system prompt for a matched
    topic: check the official sites first, corroboration only from others, and never
    present a fact that only a non-official site supports as confirmed."""
    return (
        f"Check these sites first: {', '.join(official_domains(topics))}. "
        "Use other sites only to corroborate and say so. "
        "Never present a fact that only a non-official site supports as confirmed."
    )


def tag(prov: Provenance) -> str:
    """The short spoken provenance suffix appended to a matched topic's reply:

    * an official citation present -> `` Official source: <first official host>``
      (spoken without a leading ``www``);
    * no official citation -> the unconfirmed sentence (an honest miss, which the
      doc_reader hedge path treats as uncertainty, never a confirmed fact);
    * only ``avoid`` sources -> the would-not-rely sentence.
    """
    if prov.official:
        name = prov.official[0]
        if name.startswith("www."):
            name = name[len("www.") :]
        return f" Official source: {name}."
    if prov.avoid and not prov.secondary and not prov.other:
        return " This comes from an unofficial source I would not rely on."
    topic = f" {prov.topic}" if prov.topic else ""
    return f" I could not confirm this on an official{topic} page."
