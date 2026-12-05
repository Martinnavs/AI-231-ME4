"""Hard-mode RECAP (ticket 420): ONE structured plan written before the work,
evidence recorded by CODE during the work, and a check of the plan before the
answer.

Simplified from the ``feature-engineering`` skill (Edges, Contracts,
Assumptions, Proof) for the doc loop:

* ``contracts`` - the deliverables, one per thing the user asked (max 8); a
  ``"file"`` form means the answer must come through ``export`` (419);
* ``assumptions`` - what the answer will rely on that the user did not say
  (max 6), each with a ``verify`` note;
* ``edges`` - traps to watch (max 6), each with a ``behaviour``;
* ``proof`` - what evidence will show each contract is met (auto-added when
  missing).

ENFORCEMENT is in the loop (``voice_pipeline.doc_loop``, flag
``DOC_HARD_RECAP``, hard-mode turns only); this module is PURE - no I/O, no
model calls:

* EVIDENCE is recorded by the loop, never by the model: every tool result is
  stored with a call number and its key lines (``Evidence``);
* a contract is ``met`` only when CODE confirms it: the model names the call
  numbers in its answer step, the code locates the answer's numbers in those
  calls' stored output (the same normalisation as the verified-quote guard,
  ``doc_loop._numbers_in``);
* BEFORE THE FINAL ANSWER the loop checks the RECAP: open contracts send the
  loop back to work, a number in no confirmed evidence is refused, unverified
  assumptions are stated (the code appends one sentence when the answer
  lacks them), a fired edge must appear in the answer, and an ABSTAIN is
  refused while any contract is open or was blocked without an attempt
  (``can_abstain``);
* at the step/budget bound the code speaks the honest partial answer built
  from confirmed evidence (``partial_answer``): what was found, what could
  not be found and why, never a guess.

The rendered block (``render`` / ``render_into``) is the single source of
truth for the later loop steps: it is capped at ``RECAP_RENDER_CAP``
characters, folds old evidence first, and NEVER drops a contract.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

RECAP_MARKER = "RECAP (single source of truth)"
RECAP_RENDER_CAP = 6000
#: The stored text of one tool result (its key lines) for evidence.
EVIDENCE_MAX_CHARS = 6000
MAX_CONTRACTS = 8
MAX_ASSUMPTIONS = 6
MAX_EDGES = 6
CONTRACT_SOURCES: tuple[str, ...] = ("files", "web", "both")
CONTRACT_FORMS: tuple[str, ...] = ("number", "list", "table", "yes-no", "explanation", "file")
#: ticket 433: at most this many RECAP revisions per turn.
MAX_RECAP_REVISIONS = 3

#: The number normalisation is the SAME rules as ``doc_loop._numbers_in``
#: (commas, trailing zeros, leading zeros) - kept here so this module stays
#: pure (no doc_loop import: doc_loop imports this one).
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CITATION_RE = re.compile(r"\[\d+\]")


@dataclass
class Contract:
    """One deliverable the user asked for, with its lifecycle status."""

    id: str
    ask: str
    source: str = "files"
    form: str = "explanation"
    #: "open" | "met" (code-confirmed) | "blocked" (a tool was tried, with a reason)
    status: str = "open"
    #: the tool call numbers recorded as attempts/confirmation for this contract
    attempt_calls: list[int] = field(default_factory=list)
    #: the model's reason when blocked
    reason: str = ""
    #: ticket 435: how the contract was confirmed ("empty" when an EmptyResult
    #: proved a negative/zero answer); additive, "" for a normal confirmation.
    evidence_kind: str = ""


@dataclass
class Assumption:
    """What the answer relies on that the user did not say."""

    id: str
    text: str
    #: what to check to verify it (tool + what)
    verify: str = ""
    #: the model marks it verified in the answer step; code does not assume
    verified: bool = False


@dataclass
class Edge:
    """A trap to watch, with what to do if it fires."""

    id: str
    text: str
    behaviour: str = ""
    #: the model reports it fired in the answer step; the answer must state it
    fired: bool = False


@dataclass
class Proof:
    """What evidence will show a contract is met."""

    id: str
    contract: str
    evidence: str = ""


@dataclass
class Evidence:
    """One tool result recorded by CODE (never by the model)."""

    call_no: int
    tool: str
    text: str


@dataclass
class Recap:
    """The structured plan + the evidence the loop has recorded so far."""

    contracts: list[Contract]
    assumptions: list[Assumption]
    edges: list[Edge]
    proofs: list[Proof]
    evidence: list[Evidence] = field(default_factory=list)
    #: True when the loop built it from the question (the model skipped recap)
    auto: bool = False
    #: ticket 433: the question's raw spelling -> the canonical record the
    #: reconnaissance check resolved (only single-record ``found`` probes)
    resolved: dict[str, str] = field(default_factory=dict)


def _norm_ws(text: str) -> str:
    return " ".join(str(text or "").split())


def _clip(text: str, limit: int) -> str:
    t = _norm_ws(text)
    return t if len(t) <= limit else t[: max(0, limit - 3)].rstrip() + "..."


def _num_key(s: str) -> tuple[int, str]:
    return (len(s), s)


def numbers_in(text: str) -> set[str]:
    """The numbers of ``text`` normalised for comparison (same rules as
    ``doc_loop._numbers_in``: commas, trailing zeros, leading zeros)."""
    out: set[str] = set()
    for tok in _NUMBER_RE.findall(str(text or "")):
        t = tok.replace(",", "")
        if "." in t:
            t = t.rstrip("0").rstrip(".")
        out.add(t.lstrip("0") or "0")
    return out


def strip_citations(text: str) -> str:
    """Remove the tool-call citations (``[1]``, ``[2]``) so their digits are
    never read as answer values."""
    return _CITATION_RE.sub(" ", str(text or ""))


def cited_calls(answer_text: str) -> list[int]:
    """The tool call numbers the model cited in square brackets, in order."""
    out: list[int] = []
    for m in _CITATION_RE.finditer(str(answer_text or "")):
        n = int(m.group(0)[1:-1])
        if n not in out:
            out.append(n)
    return out


def default_recap(question: str) -> Recap:
    """The fallback RECAP when the model skips the recap tool: ONE contract =
    the whole question, proof = any verified tool result."""
    ask = _norm_ws(question) or "the question"
    return Recap(
        contracts=[Contract(id="C1", ask=ask, source="files", form="explanation")],
        assumptions=[],
        edges=[],
        proofs=[Proof(id="P1", contract="C1", evidence="any verified tool result")],
        auto=True,
    )


def parse_recap_args(args: Any, question: str) -> Recap:
    """Parse and validate the ``recap`` tool args into a :class:`Recap`.

    Caps: 8 contracts / 6 assumptions / 6 edges; unknown ``source`` /
    ``form`` values fall back to the defaults; a missing proof per contract is
    auto-added. Garbage args (or no contracts) fall back to
    :func:`default_recap` (one contract = the question)."""
    data: Any = args
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            data = None
    if not isinstance(data, dict):
        return default_recap(question)
    contracts: list[Contract] = []
    raw_contracts = data.get("contracts")
    if isinstance(raw_contracts, (list, tuple)):
        for item in raw_contracts[:MAX_CONTRACTS]:
            if isinstance(item, Mapping):
                ask = _norm_ws(str(item.get("ask") or ""))
                source = str(item.get("source") or "files").strip().lower()
                form = str(item.get("form") or "explanation").strip()
                cid = str(item.get("id") or "").strip()
            elif isinstance(item, str):
                ask, source, form, cid = _norm_ws(item), "files", "explanation", ""
            else:
                continue
            if not ask:
                continue
            contracts.append(
                Contract(
                    id=cid or f"C{len(contracts) + 1}",
                    ask=ask,
                    source=source if source in CONTRACT_SOURCES else "files",
                    form=form if form in CONTRACT_FORMS else "explanation",
                )
            )
    if not contracts:
        return default_recap(question)
    assumptions: list[Assumption] = []
    raw_assumptions = data.get("assumptions")
    if isinstance(raw_assumptions, (list, tuple)):
        for item in raw_assumptions[:MAX_ASSUMPTIONS]:
            if not isinstance(item, Mapping):
                continue
            text = _norm_ws(str(item.get("text") or ""))
            if not text:
                continue
            assumptions.append(
                Assumption(
                    id=str(item.get("id") or "").strip() or f"A{len(assumptions) + 1}",
                    text=text,
                    verify=_norm_ws(str(item.get("verify") or "")),
                )
            )
    edges: list[Edge] = []
    raw_edges = data.get("edges")
    if isinstance(raw_edges, (list, tuple)):
        for item in raw_edges[:MAX_EDGES]:
            if not isinstance(item, Mapping):
                continue
            text = _norm_ws(str(item.get("text") or ""))
            if not text:
                continue
            edges.append(
                Edge(
                    id=str(item.get("id") or "").strip() or f"E{len(edges) + 1}",
                    text=text,
                    behaviour=_norm_ws(str(item.get("behaviour") or "")),
                )
            )
    known = {c.id for c in contracts}
    proofs: list[Proof] = []
    raw_proofs = data.get("proof")
    if isinstance(raw_proofs, (list, tuple)):
        for item in raw_proofs:
            if not isinstance(item, Mapping):
                continue
            cid = str(item.get("contract") or "").strip()
            if cid not in known:
                continue
            proofs.append(
                Proof(
                    id=str(item.get("id") or "").strip() or f"P{len(proofs) + 1}",
                    contract=cid,
                    evidence=_norm_ws(str(item.get("evidence") or "")),
                )
            )
    for c in contracts:
        if not any(p.contract == c.id for p in proofs):
            proofs.append(
                Proof(id=f"P{len(proofs) + 1}", contract=c.id, evidence="any verified tool result")
            )
    return Recap(
        contracts=contracts, assumptions=assumptions, edges=edges, proofs=proofs, auto=False
    )


def confirm(contract: Contract, answer_numbers: set[str], evidence: Sequence[Evidence]) -> bool:
    """Code-side confirmation that a contract is met: the cited tool results
    must exist, and the value(s) the answer uses must appear in them (same
    number normalisation as the verified-quote guard - ``1,116`` confirms
    ``1116``). A numberless answer needs only the cited results to exist.
    Not confirmed -> the contract stays open."""
    pool: set[str] = set()
    for ev in evidence:
        pool |= numbers_in(ev.text)
    if not pool:
        return False
    ans: set[str] = set()
    for n in answer_numbers:
        ans |= numbers_in(str(n)) or {str(n)}
    if not ans:
        return True
    return bool(ans & pool)


def _find(items: list[Any], item_id: str) -> Any | None:
    for item in items:
        if getattr(item, "id", None) == item_id:
            return item
    return None


def apply_answer_claims(
    recap: Recap,
    claims: Mapping[str, Any] | None,
    cited_calls: Sequence[int],
    answer_numbers: set[str],
) -> None:
    """Update the RECAP state from the model's answer-step ``recap`` field.

    ``claims``: ``{"met": ["C1" | {"id": "C1", "calls": [1]}],
    "blocked": [{"id": "C2", "reason": "...", "calls": [2]}],
    "verified": ["A1"], "fired": ["E1"]}``. A ``met`` contract is confirmed by
    CODE (``confirm``) and stays open when it is not; a ``blocked`` contract
    keeps the model's reason and the calls it tried. Unknown ids are ignored.
    """
    data = claims if isinstance(claims, Mapping) else {}
    ev_by_call = {e.call_no: e for e in recap.evidence}

    def _calls_for(entry: Any) -> list[int]:
        if isinstance(entry, Mapping) and isinstance(entry.get("calls"), (list, tuple)):
            out = [int(n) for n in entry["calls"] if str(n).lstrip("-").isdigit()]
        else:
            out = list(cited_calls)
        return [n for n in dict.fromkeys(out) if n in ev_by_call]

    blocked_ids: set[str] = set()
    for entry in data.get("blocked") or ():
        if isinstance(entry, Mapping):
            cid = str(entry.get("id") or "").strip()
            reason = _norm_ws(str(entry.get("reason") or ""))
        elif isinstance(entry, str):
            cid, reason = entry.strip(), ""
        else:
            continue
        contract = _find(recap.contracts, cid)
        if contract is None:
            continue
        contract.status = "blocked"
        contract.reason = reason
        contract.attempt_calls = _calls_for(entry)
        blocked_ids.add(contract.id)
    for entry in data.get("met") or ():
        if isinstance(entry, Mapping):
            cid = str(entry.get("id") or "").strip()
        elif isinstance(entry, str):
            cid = entry.strip()
        else:
            continue
        contract = _find(recap.contracts, cid)
        if contract is None or contract.id in blocked_ids or contract.status == "met":
            continue
        calls = _calls_for(entry)
        evs = [ev_by_call[n] for n in calls]
        zero_answer = bool(answer_numbers) and answer_numbers <= {"0"}
        empty_evidence = any(is_empty_result(ev.text) for ev in evs)
        if confirm(contract, answer_numbers, evs) or (zero_answer and empty_evidence):
            contract.status = "met"
            contract.attempt_calls = calls
            # ticket 435: a negative/zero answer confirmed by an empty tool result
            # is evidence of kind "empty" (never a positive-number confirmation).
            if empty_evidence and (not answer_numbers or answer_numbers <= {"0"}):
                contract.evidence_kind = "empty"
    for a_id in data.get("verified") or ():
        assumption = _find(recap.assumptions, str(a_id).strip())
        if assumption is not None:
            assumption.verified = True
    for e_id in data.get("fired") or ():
        edge = _find(recap.edges, str(e_id).strip())
        if edge is not None:
            edge.fired = True


_WORD_RE = re.compile(r"[A-Za-z0-9_]{3,}")
_SIG_STOP: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "those",
        "these",
        "which",
        "what",
        "how",
        "many",
        "much",
        "does",
        "did",
        "was",
        "were",
        "are",
        "not",
        "all",
        "any",
        "each",
        "every",
        "per",
        "its",
        "his",
        "her",
        "their",
        "there",
        "you",
        "have",
        "has",
        "into",
        "over",
        "than",
        "then",
    }
)


def _sig_tokens(text: str) -> set[str]:
    """The significant (>=3 chars, non-stopword) tokens of a text - the basis
    for the code-side contradiction/evidence checks."""
    return {t for t in _WORD_RE.findall(str(text or "").casefold()) if t not in _SIG_STOP}


def is_empty_result(text: str) -> bool:
    """True when a tool result reports nothing found (0 rows / no rows)."""
    body = str(text or "")
    return not body.strip() or "(no rows)" in body or "row_count: 0" in body


def contradicted_assumption(recap: Recap, text: str) -> Assumption | None:
    """The first unverified assumption a tool result contradicts: the result is
    EMPTY and shares a significant token with the assumption (e.g. a zero-row
    query for the entity the assumption names)."""
    if not is_empty_result(text):
        return None
    result_tokens = _sig_tokens(text)
    for assumption in recap.assumptions:
        if assumption.verified:
            continue
        if _sig_tokens(assumption.text) & result_tokens:
            return assumption
    return None


def fired_edge(recap: Recap, text: str) -> Edge | None:
    """The first edge an EMPTY tool result fires (shares a significant token)."""
    if not is_empty_result(text):
        return None
    result_tokens = _sig_tokens(text)
    for edge in recap.edges:
        if edge.fired:
            continue
        if _sig_tokens(edge.text) & result_tokens:
            return edge
    return None


def adds_open_evidence(recap: Recap, text: str) -> bool:
    """Whether a (non-empty) tool result adds evidence for any open contract."""
    if is_empty_result(text):
        return False
    open_contracts = [c for c in recap.contracts if c.status == "open"]
    if not open_contracts:
        return True
    result_tokens = _sig_tokens(text)
    return any(_sig_tokens(c.ask) & result_tokens for c in open_contracts)


def add_verified_assumptions(recap: Recap, pairs: Sequence[tuple[str, str]]) -> None:
    """ticket 433: write the reconnaissance ``found`` resolutions into the RECAP
    as CODE-verified assumptions, so the model cannot misname the record. Each
    pair is ``(raw spelling the question used, canonical record)``."""
    existing = {a.text for a in recap.assumptions}
    for surface, canonical in pairs:
        if not surface or not canonical:
            continue
        text = f"{surface} = {canonical}"
        if text in existing:
            continue
        prev_auto = sum(1 for a in recap.assumptions if a.id.startswith("A_auto_"))
        recap.assumptions.append(
            Assumption(
                id=f"A_auto_{prev_auto + 1}",
                text=text,
                verify="reconnaissance check",
                verified=True,
            )
        )
        existing.add(text)


def merge_revision(previous: Recap, revised: Recap) -> Recap:
    """ticket 433: fold a revised RECAP into the previous one. Revised contracts
    keep their ids; a ``met`` contract stays met (and keeps its calls) unless the
    revision drops it; verified assumptions and fired edges carry over by id; the
    recorded evidence and the resolved-record map are preserved."""
    prev_contracts = {c.id: c for c in previous.contracts}
    for c in revised.contracts:
        prev = prev_contracts.get(c.id)
        if prev is not None and prev.status == "met":
            c.status = "met"
            c.attempt_calls = list(prev.attempt_calls)
    prev_assumptions = {a.id: a for a in previous.assumptions}
    for a in revised.assumptions:
        prev = prev_assumptions.get(a.id)
        if prev is not None and prev.verified:
            a.verified = True
    prev_edges = {e.id: e for e in previous.edges}
    for e in revised.edges:
        prev = prev_edges.get(e.id)
        if prev is not None and prev.fired:
            e.fired = True
    revised.evidence = list(previous.evidence)
    revised.resolved = dict(previous.resolved)
    return revised


def snapshot(recap: Recap, version: int, reason: str) -> dict[str, Any]:
    """The trace entry kept for each RECAP version before it is revised."""
    return {
        "version": int(version),
        "reason": str(reason or ""),
        "contracts": [
            {"id": c.id, "status": c.status, "ask": c.ask, "calls": list(c.attempt_calls)}
            for c in recap.contracts
        ],
        "assumptions": [
            {"id": a.id, "text": a.text, "verified": a.verified} for a in recap.assumptions
        ],
        "edges": [{"id": e.id, "text": e.text, "fired": e.fired} for e in recap.edges],
    }


def _mentioned(answer_text: str, name: str) -> bool:
    """Word-boundary mention of ``name`` in ``answer_text`` (so "Widget" is not
    counted inside "Widgets")."""
    if not name:
        return False
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", answer_text, re.IGNORECASE) is not None


def answer_failures(recap: Recap, answer_text: str, question: str) -> list[str]:
    """The pre-answer RECAP check. Returns the failure reasons (empty when the
    answer may stand):

    * a contract still ``open`` (the loop must work it or the model must mark
      it blocked with a reason);
    * a number in the answer (citations removed) that is in no confirmed
      evidence - the results cited for met/blocked contracts, or the
      question's own numbers;
    * an edge the model marked fired that the answer does not state.
    """
    failures: list[str] = []
    open_ids = [c.id for c in recap.contracts if c.status == "open"]
    if open_ids:
        failures.append(
            "open contract(s) " + ", ".join(open_ids) + " - work them or mark them blocked"
        )
    ev_by_call = {e.call_no: e for e in recap.evidence}
    pool = numbers_in(question)
    for c in recap.contracts:
        for n in c.attempt_calls:
            ev = ev_by_call.get(n)
            if ev is not None:
                pool |= numbers_in(ev.text)
    # ticket 433: the reconnaissance-resolved canonical records are allowed
    # evidence (their names/numbers).
    for _surface, canonical in recap.resolved.items():
        pool |= numbers_in(canonical)
    answer_clean = strip_citations(answer_text)
    unsupported = numbers_in(answer_clean) - pool
    if unsupported:
        failures.append(
            "number(s) " + ", ".join(sorted(unsupported, key=_num_key)) + " appear in no "
            "confirmed tool result"
        )
    # ticket 433: when the check resolved a DIFFERENT canonical record, the answer
    # must use the canonical name, not the question's raw spelling.
    for surface, canonical in recap.resolved.items():
        if (
            canonical
            and canonical != surface
            and _mentioned(answer_clean, surface)
            and not _mentioned(answer_clean, canonical)
        ):
            failures.append(f'the record is "{canonical}", not "{surface}" - use the exact name')
    for e in recap.edges:
        if e.fired and not _edge_stated(e, answer_clean):
            failures.append(f"edge {e.id} is marked fired but the answer does not state it")
    return failures


def _edge_stated(edge: Edge, answer_text: str) -> bool:
    if not edge.text:
        return True
    low = _norm_ws(answer_text).casefold()
    text = _norm_ws(edge.text).casefold()
    return text in low or text[:40] in low or edge.id.casefold() in low


def stated_assumptions(answer_text: str, recap: Recap) -> str:
    """Every unverified assumption must be STATED in the answer ("Assuming
    X, ..."). When the answer lacks one, the code appends one sentence."""
    missing = [a for a in recap.assumptions if not a.verified]
    if not missing:
        return str(answer_text or "")
    low = _norm_ws(answer_text).casefold()
    unstated: list[Assumption] = []
    for a in missing:
        text = _norm_ws(a.text).casefold()
        if text in low or text[:40] in low:
            continue
        unstated.append(a)
    if not unstated:
        return str(answer_text or "")
    clause = "; ".join(f"{a.id} {_norm_ws(a.text)}" for a in unstated)
    head = _norm_ws(answer_text)
    if not head:
        return f"Assuming {clause}."
    sep = "" if head.endswith((".", "!", "?")) else "."
    return f"{head}{sep} Assuming {clause}."


def can_abstain(recap: Recap) -> bool:
    """ABSTAIN (``status: none``) is refused while any contract is ``open`` or
    was ``blocked`` without a recorded attempt. All met, or all
    blocked-with-attempt -> the honest abstain may stand."""
    for c in recap.contracts:
        if c.status == "open":
            return False
        if c.status == "blocked" and not c.attempt_calls:
            return False
    return True


def _clean_phrase(text: str, limit: int = 80) -> str:
    """A plan phrase with its numbers removed: the partial answer must contain
    no number that is not in the confirmed evidence, so the user's own
    question words keep their shape but lose their digits."""
    stripped = _NUMBER_RE.sub(" ", str(text or ""))
    return _clip(stripped, limit)


def partial_answer(recap: Recap) -> str:
    """The honest partial answer spoken at the step/budget bound: what was
    found, what could not be found and why, never a guess. Every number it
    states comes from the recorded evidence."""
    ev_by_call = {e.call_no: e for e in recap.evidence}
    met = [c for c in recap.contracts if c.status == "met"]
    open_c = [c for c in recap.contracts if c.status == "open"]
    blocked = [c for c in recap.contracts if c.status == "blocked"]
    parts: list[str] = []
    if met:
        bits: list[str] = []
        for c in met:
            nums: set[str] = set()
            for n in c.attempt_calls:
                ev = ev_by_call.get(n)
                if ev is not None:
                    nums |= numbers_in(ev.text)
            if nums:
                bits.append(
                    f"{c.id} ({_clean_phrase(c.ask)}): " + " ".join(sorted(nums, key=_num_key))[:80]
                )
            else:
                bits.append(f"{c.id} ({_clean_phrase(c.ask)}): the cited result")
        parts.append("Here is what I found: " + "; ".join(bits) + ".")
    elif recap.evidence:
        keys: list[str] = []
        for ev in recap.evidence:
            for line in ev.text.splitlines():
                line = _norm_ws(line)
                if line and not line.startswith("SQL:"):
                    keys.append(_clip(line, 120))
                    break
            if len(keys) >= 3:
                break
        if keys:
            parts.append("Here is what your files show: " + "; ".join(keys) + ".")
    not_found: list[str] = []
    for c in open_c:
        not_found.append(f"{c.id} ({_clean_phrase(c.ask)}): no result confirms it yet")
    for c in blocked:
        why = _clean_phrase(c.reason, 60) if c.reason else "no result confirms it"
        not_found.append(f"{c.id} ({_clean_phrase(c.ask)}): {why}")
    if not_found:
        parts.append("I could not confirm: " + "; ".join(not_found) + ".")
    parts.append("I am not guessing at the rest.")
    return " ".join(parts)


def _evidence_line(ev: Evidence) -> str:
    body: list[str] = []
    for raw in ev.text.splitlines():
        line = _norm_ws(raw)
        if line:
            body.append(_clip(line, 160))
        if len(body) >= 3:
            break
    return f"- call {ev.call_no} ({ev.tool}): " + (" | ".join(body) if body else "(empty result)")


def _evidence_lines(recap: Recap) -> list[str]:
    evs = sorted(recap.evidence, key=lambda e: e.call_no, reverse=True)
    return [_evidence_line(e) for e in evs]


def _evidence_fold_order(recap: Recap) -> list[str]:
    """The folding order when the render is over the cap: the newest evidence
    of each attempted contract first, then the rest newest first (old
    evidence folds away; contracts never do)."""
    ev_by_call = {e.call_no: e for e in recap.evidence}
    order: list[int] = []
    for c in recap.contracts:
        for n in sorted(c.attempt_calls, reverse=True):
            if n in ev_by_call and n not in order:
                order.append(n)
    for ev in sorted(recap.evidence, key=lambda e: e.call_no, reverse=True):
        if ev.call_no not in order:
            order.append(ev.call_no)
    return [_evidence_line(ev_by_call[n]) for n in order]


def render(recap: Recap, cap: int = RECAP_RENDER_CAP) -> str:
    """The ``RECAP (single source of truth)`` block rendered into every later
    loop step: contracts with status open/met/blocked, assumptions with
    verified yes/no, edges (fired marked), and the evidence call numbers.
    Capped at ``cap`` characters: over the cap the OLDEST evidence folds away
    first (per contract, then overall) - a contract line is never dropped."""
    lines: list[str] = [RECAP_MARKER, "Contracts:"]
    for c in recap.contracts:
        line = f"- {c.id} [{c.status}] {_clip(c.ask, 200)} (form: {c.form}, source: {c.source})"
        if c.status == "blocked":
            reason = _clip(c.reason, 120) if c.reason else "no reason given"
            line += f" [blocked: {reason}]"
        if c.attempt_calls:
            line += " [calls: " + ", ".join(str(n) for n in c.attempt_calls) + "]"
        lines.append(line)
    for a in recap.assumptions:
        lines.append(
            f"- assumption {a.id} {'(verified)' if a.verified else '(unverified)'}: "
            f"{_clip(a.text, 200)}"
        )
    for e in recap.edges:
        lines.append(f"- edge {e.id}{' (FIRED)' if e.fired else ''}: {_clip(e.text, 200)}")
    header = "\n".join(lines)
    ev_lines = _evidence_lines(recap)
    if not ev_lines:
        return header
    header_block = header + "\nEvidence (newest first):\n"
    full = header_block + "\n".join(ev_lines)
    if len(full) <= cap:
        return full
    budget = cap - len(header_block)
    kept: list[str] = []
    for line in _evidence_fold_order(recap):
        if budget < len(line) + 1:
            break
        kept.append(line)
        budget -= len(line) + 1
    if not kept:
        return header
    return header_block + "\n".join(kept)


def render_into(transcript: str, recap: Recap, extra: str = "") -> str:
    """Append ``extra`` (a tool result or a nudge) and the rendered RECAP
    block to the transcript, replacing the previous block: the block always
    stays the LAST thing the model sees."""
    idx = transcript.rfind(RECAP_MARKER)
    if idx != -1:
        cut = transcript.rfind("\n\n", 0, idx)
        base = transcript[: cut if cut != -1 else idx].rstrip()
    else:
        base = transcript.rstrip()
    if extra:
        base = base + "\n\n" + extra
    return base + "\n\n" + render(recap) + "\n"
