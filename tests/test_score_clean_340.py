"""scripts/mmlongdoc_score_clean.py: ticket 340 (shadow rules for extractor-wrapped values).

Offline only: the vendored official rules stay byte-identical (its sha256 is
pinned in tests/test_mmlongdoc_score_clean.py), each new shadow rule has a
positive and a negative case (the negatives are plausible WRONG answers and
must stay 0.0 / at the official value - the rules never turn a wrong answer
right), the "identical answers always match" property still holds over every
gold of every stored dev run, and score_clean's agreement with the committed
human labels (tests/fixtures/grade40_human_labels.json, the 40-row sheet, tag
dev-reader-2a) does not drop below the ticket-321b baseline: at least 37 of
38 labelled rows, kappa not lower than 0.943 (exactly 0.9426 for 37/38,
which is 0.943 to three decimals), and at least the official's agreement.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "mmlongdoc_score_clean", REPO / "scripts" / "mmlongdoc_score_clean.py"
)
assert _SPEC and _SPEC.loader
scc = importlib.util.module_from_spec(_SPEC)
sys.modules["mmlongdoc_score_clean"] = scc
_SPEC.loader.exec_module(scc)

OFFICIAL = scc.load_official()


def _official(gold: Any, pred: Any, fmt: str) -> float:
    with contextlib.redirect_stdout(io.StringIO()):
        return float(OFFICIAL.eval_score(gold, pred, fmt))


def _clean(gold: Any, pred: Any, fmt: str) -> tuple[float, list[str]]:
    return scc.clean_score(OFFICIAL, gold, pred, fmt)


def _dev_rows() -> list[dict[str, Any]] | None:
    """The stored rows of one saved dev run; None when out/ is absent (the
    local, gitignored run artifacts)."""
    p = REPO / "out" / "mmlongdoc" / "score-dev-reader-2a.json"
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))["rows"]


def _all_dev_runs() -> list[tuple[str, list[dict[str, Any]]]] | None:
    """Every stored dev run (out/mmlongdoc/score-*.json)."""
    out_dir = REPO / "out" / "mmlongdoc"
    if not out_dir.is_dir():
        return None
    runs = []
    for p in sorted(out_dir.glob("score-*.json")):
        runs.append((p.name, json.loads(p.read_text(encoding="utf-8"))["rows"]))
    return runs


# --- rule 6: unwrap_singleton_list (Haiku q0141/q0382) -----------------------------
def test_unwrap_singleton_list_positive() -> None:
    # the Haiku extractor wrapped the right single value in a one-element
    # list; the official int(float("['3']")) raises -> 0.0
    assert _official("3", "['3']", "Int") == 0.0
    score, rules = _clean("3", "['3']", "Int")  # q0141
    assert score == 1.0 and rules == ["unwrap_singleton_list"]
    score, rules = _clean("2", "['2']", "Int")  # q0382
    assert score == 1.0 and "unwrap_singleton_list" in rules
    # unquoted int element (the ticket's `[3]` shape)
    score, rules = _clean("3", "[3]", "Int")
    assert score == 1.0 and "unwrap_singleton_list" in rules
    # Float (q1043) and Str (the ticket's `["Blue"]` shape)
    score, rules = _clean("9.67", "['9.67']", "Float")
    assert score == 1.0 and "unwrap_singleton_list" in rules
    score, rules = _clean("Blue", '["Blue"]', "Str")
    assert score == 1.0 and "unwrap_singleton_list" in rules
    # a real one-element list (not just the string form) is unwrapped too
    score, rules = _clean("3", ["3"], "Int")
    assert score == 1.0 and "unwrap_singleton_list" in rules
    # combined with the comma strip (Haiku q1022: the wrapped "$41,190")
    score, rules = _clean("41190", "['41,190']", "Float")
    assert score == 1.0 and set(rules) == {"unwrap_singleton_list", "unit_comma_strip"}


def test_unwrap_singleton_list_negative() -> None:
    # a plausible WRONG answer must not earn credit: every negative below
    # stays at the official score (never above it, never 1.0)
    # multi-element lists are NOT unwrapped (a genuine multi-part answer)
    score, rules = _clean("3", "['3', '4']", "Int")
    assert score == _official("3", "['3', '4']", "Int") == 0.0
    assert "unwrap_singleton_list" not in rules
    # a wrong element is still wrong
    score, _ = _clean("Blue", "['Green']", "Str")
    assert score == _official("Blue", "['Green']", "Str") == 0.0
    score, _ = _clean("3", "['4']", "Int")
    assert score == 0.0
    # a list string with trailing junk is not a list
    score, _ = _clean("3", "['3'] extra", "Int")
    assert score == 0.0
    # a nested one-element list is not unwrapped
    score, _ = _clean("3", "[['3']]", "Int")
    assert score == 0.0
    # a scalar that merely looks list-ish to a naive parser
    score, _ = _clean("3", "[3x]", "Int")
    assert score == 0.0


def test_unwrap_keeps_the_list_branch_for_list_gold() -> None:
    # a List gold keeps today's behaviour: the singleton unwrap is a scalar
    # rule (Int/Float/Str) and never fires in the List branch
    score, rules = _clean(["Blue"], "['Blue']", "List")
    assert score == 1.0 and "unwrap_singleton_list" not in rules
    score, _ = _clean(["Blue"], "Blue", "List")
    assert score == 1.0
    # and a wrapped MULTI-element list against a List gold is untouched
    score, rules = _clean(["a", "b"], "['a', 'b']", "List")
    assert score == 1.0 and "unwrap_singleton_list" not in rules


# --- rule 7: list_item_prefix_strip (Haiku q0832) ----------------------------------
def test_list_item_prefix_strip_positive() -> None:
    # q0832: the Haiku extractor phrased the two unit names with a "Unit N:"
    # label; the official sorted-then-zip pairing cross-matches them -> 0.0
    gold = [
        "Understanding Economic Systems and Business",
        "Making Ethical Decisions and Managing a Socially Responsible Business",
    ]
    pred = [
        "Unit 1: Understanding Economic Systems and Business",
        "Unit 2: Making Ethical Decisions and Managing a Socially Responsible Business",
    ]
    assert _official(gold, pred, "List") == 0.0
    score, rules = _clean(gold, pred, "List")
    assert score == 1.0 and "list_item_prefix_strip" in rules
    # case-insensitive label
    score, _ = _clean(gold, [u.lower() for u in pred], "List")
    assert score == 1.0


def test_list_item_prefix_strip_negative() -> None:
    # a plausible WRONG answer with the same prefix shape must not earn
    # credit: the item still has to match its gold
    gold = ["Understanding Economic Systems and Business", "Making Ethical Decisions"]
    pred = ["Unit 1: Completely Different Name", "Unit 2: Another Wrong Name"]
    score, _ = _clean(gold, pred, "List")
    assert score < 0.5
    # one right, one wrong: the min of the pair scores keeps the list low
    pred = [
        "Unit 1: Understanding Economic Systems and Business",
        "Unit 2: A Totally Different Second Name",
    ]
    score, _ = _clean(gold, pred, "List")
    assert score < 1.0
    # an item that is nothing but the label is left alone (no empty items)
    assert scc.strip_item_prefix("Unit 1:") == "Unit 1:"
    # only the "Unit N:" prefix shape is stripped
    assert scc.strip_item_prefix("The first unit is Understanding") == (
        "The first unit is Understanding"
    )


# --- rule 8: conjunct_split (q0375) ---------------------------------------------------
def test_conjunct_split_positive() -> None:
    # q0375: gold is a two-item list, the extraction is the prose-joined
    # "5.3% and 5.2%" - the official sees one item, lengths differ -> 0.0
    gold = ["5.3%", "5.2%"]
    assert _official(gold, "5.3% and 5.2%", "List") == 0.0
    score, rules = _clean(gold, "5.3% and 5.2%", "List")
    assert score == 1.0 and "conjunct_split" in rules
    # the ";" join and plain-text items
    score, rules = _clean(["a", "b"], "a and b", "List")
    assert score == 1.0 and "conjunct_split" in rules
    score, rules = _clean(["a", "b"], "a; b", "List")
    assert score == 1.0 and "conjunct_split" in rules
    # reordering inside the split is fine (the list pipeline is
    # order-insensitive, as for any equal-length list)
    score, _ = _clean(gold, "5.2% and 5.3%", "List")
    assert score == 1.0


def test_conjunct_split_negative() -> None:
    # a plausible WRONG answer must not earn credit
    # a wrong value: each split part still has to match its gold item
    score, _ = _clean(["5.3%", "5.2%"], "5.3% and 5.9%", "List")
    assert score < 0.5
    # a split that yields the wrong number of parts keeps the official 0.0
    score, rules = _clean(["a", "b"], "a and b and c", "List")
    assert score == 0.0 and "conjunct_split" not in rules
    score, rules = _clean(["a", "b", "c"], "a and b", "List")
    assert score == 0.0 and "conjunct_split" not in rules
    # the rule fires only for LIST gold: the q0370 human-labeled row (gold is
    # ONE name, the model answered TWO) must stay wrong - the grader's label
    # is 0 (wrong)
    score, _ = _clean("Mr. S.V. Shanbhag", "Mr. K.K. Modi and Mr. S.V. Shanbhag", "Str")
    assert score == 0.0
    # a comma-joined string is already handled by the existing _to_list
    # behaviour, not by the new rule
    score, rules = _clean(["a", "b"], "a, b", "List")
    assert score == 1.0 and "conjunct_split" not in rules


# --- the new rules never go below the official ---------------------------------------
def test_new_rules_never_score_below_the_official() -> None:
    # every wrapped-variant row: the clean score is >= the official score
    cases: list[tuple[Any, Any, str]] = [
        ("3", "['3']", "Int"),
        ("3", "['4']", "Int"),
        ("3", "['3', '4']", "Int"),
        ("3", "['3'] extra", "Int"),
        ("41190", "['41,190']", "Float"),
        ("41190", "['41,190 million']", "Float"),
        ("Blue", '["Blue"]', "Str"),
        ("Blue", "['Green']", "Str"),
        (
            ["Understanding Economic Systems and Business", "Making Ethical Decisions"],
            ["Unit 1: Understanding Economic Systems and Business", "Unit 2: No Match"],
            "List",
        ),
        (["5.3%", "5.2%"], "5.3% and 5.2%", "List"),
        (["5.3%", "5.2%"], "5.3% and 5.9%", "List"),
        (["a", "b"], "a and b and c", "List"),
    ]
    for gold, pred, fmt in cases:
        score, _ = _clean(gold, pred, fmt)
        assert score >= _official(gold, pred, fmt), (gold, pred, fmt, score)


# --- the ticket-321b property over every stored dev run --------------------------------
def test_identical_answers_always_match_over_every_stored_dev_run() -> None:
    # score_clean(s, s) == 1.0 for every gold of every stored dev run row,
    # in the row's own answer format (ticket 321b property, extended from
    # the single dev-reader-2a run to all stored runs by the ticket-340
    # audit, which reads the same files)
    runs = _all_dev_runs()
    if runs is None:
        pytest.skip("out/mmlongdoc/score-*.json absent (local run artifacts)")
    bad: list[tuple[str, str, str, float]] = []
    for name, rows in runs:
        for r in rows:
            s = r.get("gold")
            fmt = str(r.get("answer_format") or "Str")
            score, _ = scc.clean_score(OFFICIAL, s, s, fmt)
            if score != 1.0:
                bad.append((name, str(r.get("id")), str(s), score))
    assert not bad, bad


# --- the human-label gate (the 40-row sheet, tag dev-reader-2a) ------------------------
def _cohen_kappa(a: list[int], b: list[int]) -> float:
    n = len(a)
    po = sum(1 for x, y in zip(a, b, strict=True) if x == y) / n
    p1, p2 = sum(a) / n, sum(b) / n
    pe = p1 * p2 + (1 - p1) * (1 - p2)
    return (po - pe) / (1 - pe)


def test_human_label_agreement_at_least_ticket_321b_baseline() -> None:
    # ticket 340 gate: score_clean must still agree with the orchestrator's
    # hand labels on at least 37 of 38 labelled rows, with kappa not lower
    # than 0.943 (for 37/38 the exact kappa is 0.9426 - 0.943 to three
    # decimals), and at least the official's agreement. If a ticket-340
    # rule lowered this, the rule must be dropped.
    labels_doc = json.loads(
        (REPO / "tests" / "fixtures" / "grade40_human_labels.json").read_text(encoding="utf-8")
    )
    rows = _dev_rows()
    if rows is None:
        pytest.skip("out/mmlongdoc/score-dev-reader-2a.json absent (local run artifact)")
    by_id = {str(r.get("id")): r for r in rows}
    missing = [
        qid for qid, lab in labels_doc["labels"].items() if lab is not None and qid not in by_id
    ]
    assert not missing, missing
    overrides = scc.load_gold_overrides()
    official_bits: list[int] = []
    clean_bits: list[int] = []
    clean_disagree: list[str] = []
    for qid, label in labels_doc["labels"].items():
        if label is None:  # excluded as disputed: never graded
            continue
        r = by_id[qid]
        official_bits.append(1 if float(r.get("score") or 0.0) >= 0.5 else 0)
        rec = scc.score_clean_row(
            qid,
            r["gold"],
            r["extracted"],
            str(r.get("answer_format") or "Str"),
            overrides=overrides,
            official=OFFICIAL,
        )
        clean = rec["score_clean"]
        cb = 1 if (clean is not None and float(clean) >= 0.5) else 0
        clean_bits.append(cb)
        if cb != label:
            clean_disagree.append(qid)
    labels = [lab for lab in labels_doc["labels"].values() if lab is not None]
    n = len(labels)
    assert n == 38, n
    agree_official = sum(1 for x, y in zip(official_bits, labels, strict=True) if x == y)
    agree_clean = sum(1 for x, y in zip(clean_bits, labels, strict=True) if x == y)
    kappa = _cohen_kappa(clean_bits, labels)
    # the measured baselines: the official agrees on 36/38 (kappa 0.887);
    # the ticket-321b clean agreed on 37/38 (kappa 0.9426 = 0.943 to 3dp)
    assert agree_official == 36, (agree_official, n)
    assert agree_clean >= 37, (agree_clean, n, clean_disagree)
    assert round(kappa, 3) >= 0.943, (kappa, agree_clean, clean_disagree)
    assert agree_clean >= agree_official, (agree_clean, agree_official, clean_disagree)
