"""scripts/mmlongdoc_score_clean.py: the ticket-278 (T1) shadow metric.

Offline only: the vendored official rules stay byte-identical (the sha256 is
pinned here so an accidental edit fails CI), each clean rule has a positive
and a negative case (the motivating rows from the Reconvene E review, section
2), the versioned gold-override file loads with a reason and a source per
override, the unanswerable strata are assigned correctly (fixture rows), and
the clean aggregates keep the official denominators (excluded/disputed rows
count 0.0, never credit the corrupted gold).
"""

from __future__ import annotations

import contextlib
import hashlib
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
# scripts/mmlongdoc_eval_score.py, vendored VERBATIM (ticket 272): do not edit
OFFICIAL_SHA256 = "f01387ba591452192f6864a4852dc6065b59047806813eeb07f2350dc3fbb274"


def _official(gold: Any, pred: Any, fmt: str) -> float:
    with contextlib.redirect_stdout(io.StringIO()):
        return float(OFFICIAL.eval_score(gold, pred, fmt))


def _clean(gold: Any, pred: Any, fmt: str) -> tuple[float, list[str]]:
    return scc.clean_score(OFFICIAL, gold, pred, fmt)


# --- the vendored official file is byte-identical --------------------------------
def test_vendored_official_rules_are_byte_identical() -> None:
    path = REPO / "scripts" / "mmlongdoc_eval_score.py"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest == OFFICIAL_SHA256


def test_score_clean_never_scores_below_untouched_official() -> None:
    # rows no rule touches: the clean score equals the official score exactly
    for gold, pred, fmt in [
        ("abc", "abc", "Str"),
        ("abc", "xyz", "Str"),
        ("10", "10", "Int"),
        ("10.5", "10.5", "Float"),
        ("Not answerable", "Not answerable", "None"),
    ]:
        score, rules = _clean(gold, pred, fmt)
        assert score == _official(gold, pred, fmt)
        assert rules == []


# --- rule 1: unit/comma/word strip (q1022) ----------------------------------------
def test_unit_comma_strip_positive() -> None:
    # the q1022 normalization proper: currency symbols and thousands
    # separators are stripped before the numeric comparison (the official
    # get_clean_string strips neither, so the official scores this 0.0)
    assert _official("41190", "$41,190", "Float") == 0.0
    score, rules = _clean("41190", "$41,190", "Float")
    assert score == 1.0 and rules == ["unit_comma_strip"]
    score, rules = _clean("41190", "$41,190", "Int")
    assert score == 1.0 and rules == ["unit_comma_strip"]


def test_unit_comma_strip_negative() -> None:
    # the same normalization must not credit a wrong number (the official
    # Float rule already tolerates rel_tol 0.01, so the negative must be
    # further off than 1%)
    score, _ = _clean("41190", "$99,999", "Float")
    assert score == 0.0
    score, _ = _clean("41190", "41250", "Int")
    assert score == 0.0


# --- rule 1 (ticket 321 item 1): the scale-aware comparison -----------------------
def test_unit_scale_same_unit_on_both_sides() -> None:
    # both sides carry the same unit word: equal
    score, _ = _clean("41 million", "41 million", "Float")
    assert score == 1.0
    score, _ = _clean("5%", "5%", "Float")
    assert score == 1.0
    # lakh = lac = lacs (1e5): the same scale
    score, _ = _clean("5 lacs", "5 lac", "Float")
    assert score == 1.0


def test_unit_scale_different_units_do_not_match() -> None:
    # both sides carry a unit word, different units: the 1000x / 100x error
    # the old strip-without-scaling credited as 1.0
    score, _ = _clean("41 billion", "41 million", "Float")
    assert score == 0.0
    score, _ = _clean("41 million", "41 billion", "Float")
    assert score == 0.0
    score, _ = _clean("41 billion", "41190 million", "Float")
    assert score == 0.0
    # a lakh-vs-crore error is no longer invisible
    score, _ = _clean("5 lakh", "5 crore", "Float")
    assert score == 0.0
    score, _ = _clean("5 crore", "5 lakh", "Float")
    assert score == 0.0


def test_unit_scale_marker_on_one_side_only() -> None:
    # a scale marker on exactly one side: the numbers must agree AFTER
    # SCALING the marked side (ticket 321 item 1, critique A6 - the old
    # strip-without-scaling let "41,190 million" pass as 41190)
    score, _ = _clean("41190", "$41,190 million", "Float")
    assert score == 0.0  # 4.119e10 != 41190
    score, _ = _clean("41190", "$41,190 million", "Int")
    assert score == 0.0
    score, _ = _clean("5", "5 million", "Float")
    assert score == 0.0  # 5 != 5e6
    score, _ = _clean("41 million", "41190", "Float")
    assert score == 0.0
    # but the ticket's "scale explicit on exactly one side" case: the numbers
    # agree after scaling
    score, _ = _clean("5 million", "5000000", "Float")
    assert score == 1.0
    score, _ = _clean("5000000", "5 million", "Float")
    assert score == 1.0
    # and the A6 example stays refused: "5 million" must NOT match "0.05"
    score, _ = _clean("5 million", "0.05", "Float")
    assert score == 0.0
    score, _ = _clean("0.05", "5 million", "Float")
    assert score == 0.0


def test_percent_restores_the_official_semantics_ticket_321b() -> None:
    # ticket 321b (the orchestrator's 40-row hand grading): the percent sign
    # must NOT make a numerically equal pair unequal - the official
    # include_percentage semantics are restored exactly, so "3%" == "3" ==
    # "0.03" (the item-1 fix scored "5%" vs "5" 0.0, below the official 1.0,
    # and regressed q0277/q0366/q1039)
    score, _ = _clean("5%", "5", "Float")
    assert score == 1.0
    score, _ = _clean("5", "5%", "Float")
    assert score == 1.0
    score, _ = _clean("5%", "0.05", "Float")
    assert score == 1.0
    score, _ = _clean("0.05", "5%", "Float")
    assert score == 1.0
    score, _ = _clean("5%", "5%", "Float")
    assert score == 1.0
    score, _ = _clean("50%", "0.5", "Float")
    assert score == 1.0
    # and the percent rows score exactly the official value
    for gold, pred in [("5%", "5"), ("5%", "0.05"), ("50%", "0.5"), ("5%", "50")]:
        assert _clean(gold, pred, "Float")[0] == _official(gold, pred, "Float")
    # percent and scale words are different families: a unit word on one
    # side and a % on the other is never equal
    score, _ = _clean("5 million", "5%", "Float")
    assert score == 0.0
    score, _ = _clean("5%", "5 million", "Float")
    assert score == 0.0


def test_ticket_321b_percent_regression_rows() -> None:
    # the exact rows the hand grading found regressed: gold "X%", the
    # spoken/extracted answer "X" (a percentage-point answer), official 1.0
    # - the fixed clean must agree (and an identical pair always scores 1.0)
    for qid, gold, pred in [
        ("q0366", "2.4%", "2.4"),
        ("q1039", "30.3%", "30.3"),
        ("q0277", "3%", "3"),
    ]:
        assert _official(gold, pred, "Float") == 1.0, qid
        score, rules = _clean(gold, pred, "Float")
        assert score == 1.0, (qid, gold, pred, score, rules)
        # the ticket's "identical strings" case: the spoken answer as-is
        assert _clean(gold, gold, "Float")[0] == 1.0, qid
        assert _clean(pred, pred, "Float")[0] == 1.0, qid
    # the ticket's negatives: percent and scale-word errors stay refused
    score, _ = _clean("41 billion", "41 million", "Float")
    assert score == 0.0
    score, _ = _clean("5 million", "0.05", "Float")
    assert score == 0.0
    score, _ = _clean("5%", "50", "Float")
    assert score == 0.0


def test_unit_scale_plain_numbers_keep_the_official_comparison() -> None:
    # no scale marker on either side: exactly the official comparison
    # (the official percent-candidate semantics stay, so clean >= official
    # on plain rows; plain Int stays exact)
    score, rules = _clean("5", "0.05", "Float")
    assert score == _official("5", "0.05", "Float") == 1.0
    assert rules == []
    score, _ = _clean("41190", "41191", "Int")
    assert score == 0.0
    # within the 1% tolerance, as before
    score, _ = _clean("41190", "41195", "Float")
    assert score == 1.0


def test_float_list_rule_is_scale_aware() -> None:
    # the float-list rule (q0642) uses the same scale-aware element match
    score, _ = _clean(["5 million"], ["5"], "List")
    assert score == 0.0  # 5e6 != 5
    score, rules = _clean(["5 million"], ["5000000"], "List")
    assert score == 1.0 and "float_list_tolerance" in rules
    score, _ = _clean(["5 million"], ["0.05"], "List")
    assert score == 0.0
    score, _ = _clean(["0.05"], ["5%"], "List")
    assert score == 1.0
    # plain elements keep the tolerance behavior (q0642 itself)
    score, _ = _clean(["64.3"], ["64.4"], "List")
    assert score == 1.0


# --- ticket 321b: identical answers always match; human-label agreement ---------
def _dev_run_2a_rows() -> list[dict[str, Any]] | None:
    """The stored rows of the dev-reader-2a run (the local, gitignored run
    artifact; the ticket-321 re-scored copy carries a .t321 suffix)."""
    for name in ("score-dev-reader-2a.t321.json", "score-dev-reader-2a.json"):
        p = REPO / "out" / "mmlongdoc" / name
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))["rows"]
    return None


def test_identical_answers_always_match_over_the_dev_gold_corpus() -> None:
    # ticket 321b property: for any string s, score_clean(s, s) == 1.0 -
    # an identical answer must always match - over every gold value of the
    # stored dev-reader-2a rows, scored in the row's own answer format
    rows = _dev_run_2a_rows()
    if rows is None:
        pytest.skip("out/mmlongdoc/score-dev-reader-2a*.json absent (local run artifact)")
    bad: list[tuple[str, str, str, float]] = []
    for r in rows:
        s = r.get("gold")
        fmt = str(r.get("answer_format") or "Str")
        score, _ = scc.clean_score(OFFICIAL, s, s, fmt)
        if score != 1.0:
            bad.append((str(r.get("id")), str(s), fmt, score))
    assert not bad, bad


def test_clean_agreement_with_human_labels_at_least_official() -> None:
    # ticket 321b: on the 38 hand-graded rows of the 40-row sheet (tag
    # dev-reader-2a, tests/fixtures/grade40_human_labels.json), the clean
    # agreement with the orchestrator's labels must be at least the official
    # agreement. Measured baseline: official 36/38 (kappa 0.89); the
    # item-1-fixed clean had regressed to 34/38 (kappa 0.78) - the three
    # percent rows q0277/q0366/q1039 plus the list row q1060.
    labels_doc = json.loads(
        (REPO / "tests" / "fixtures" / "grade40_human_labels.json").read_text(encoding="utf-8")
    )
    rows = _dev_run_2a_rows()
    if rows is None:
        pytest.skip("out/mmlongdoc/score-dev-reader-2a*.json absent (local run artifact)")
    by_id = {str(r.get("id")): r for r in rows}
    missing = [
        qid
        for qid, lab in labels_doc["labels"].items()
        if lab is not None and qid not in by_id
    ]
    assert not missing, missing
    overrides = scc.load_gold_overrides()
    n = agree_official = agree_clean = 0
    official_disagree: list[str] = []
    clean_disagree: list[str] = []
    for qid, label in labels_doc["labels"].items():
        if label is None:  # excluded as disputed: never graded
            continue
        r = by_id[qid]
        official = float(r.get("score") or 0.0)
        rec = scc.score_clean_row(
            qid,
            r["gold"],
            r["extracted"],
            str(r.get("answer_format") or "Str"),
            overrides=overrides,
            official=OFFICIAL,
        )
        clean = rec["score_clean"]
        clean_b = 1 if (clean is not None and float(clean) >= 0.5) else 0
        official_b = 1 if official >= 0.5 else 0
        n += 1
        agree_official += int(official_b == label)
        agree_clean += int(clean_b == label)
        if official_b != label:
            official_disagree.append(qid)
        if clean_b != label:
            clean_disagree.append(qid)
    assert n == 38, n
    # the orchestrator's measured baseline: the official agrees on 36/38
    assert agree_official == 36, (agree_official, n, official_disagree)
    assert agree_clean >= agree_official, (agree_clean, agree_official, clean_disagree)
    assert agree_clean >= 36, (agree_clean, clean_disagree)


# --- rule 2: acronym in parentheses (q0996) ----------------------------------------
def test_acronym_parens_positive() -> None:
    # q0996: gold "NTIC", pred "Nottingham Trent International College (NTIC)"
    assert _official("NTIC", "Nottingham Trent International College (NTIC)", "Str") == 0.0
    score, rules = _clean("NTIC", "Nottingham Trent International College (NTIC)", "Str")
    assert score == 1.0 and "acronym_parens" in rules


def test_acronym_parens_negative() -> None:
    # a different acronym in the parentheses is not a match
    score, _ = _clean("NTIC", "Nottingham Trent International College (XXIC)", "Str")
    assert score < 1.0


# --- rule 3: x vs U+00D7 (q0985) ----------------------------------------------------
def test_x_times_positive() -> None:
    # q0985: gold "2.5x", pred "2.5\u00d7"
    assert _official("2.5x", "2.5\u00d7", "Str") < 1.0
    score, rules = _clean("2.5x", "2.5\u00d7", "Str")
    assert score == 1.0 and "x_times" in rules


def test_x_times_negative() -> None:
    # a different number stays off (ANLS < 1 after the x normalization)
    score, _ = _clean("2.5x", "3.5\u00d7", "Str")
    assert score < 1.0


# --- rule 4: article-insensitive, order-insensitive list assignment (q1060) --------
def test_assignment_match_positive() -> None:
    # q1060: gold items vs the same items without "the " on item 1, reordered
    # (the official sorted()+zip() misaligns and scores 0.0)
    gold = [
        "the purchase price paid to suppliers",
        "digital marketing services",
        "packaging, labels, and shipping supplies",
    ]
    pred = [
        "digital marketing services",
        "purchase price paid to suppliers",
        "packaging, labels, and shipping supplies",
    ]
    assert _official(gold, pred, "List") < 1.0
    score, rules = _clean(gold, pred, "List")
    assert score == 1.0 and "assignment_match" in rules


def test_assignment_match_positive_substring_suffix() -> None:
    # q0822: a generic "County" suffix dropped/added on the items scores 1.0
    gold = ["Hamilton", "Lucas", "Murphy", "York", "Aurora"]
    pred = ["Hamilton County", "Lucas County", "Murphy County", "York County", "Aurora County"]
    score, rules = _clean(gold, pred, "List")
    assert score == 1.0 and "assignment_match" in rules


def test_assignment_match_negative() -> None:
    gold = ["Hamilton", "Lucas", "Murphy"]
    pred = ["Hamilton County", "Lucas County", "Madison County"]
    score, _ = _clean(gold, pred, "List")
    assert score < 1.0


# --- rule 4 (ticket 321 item 2): substring credit restricted to safe tokens ----
def test_substring_credit_safe_suffix_and_list_number_prefix() -> None:
    # the motivating q0822 pattern: a generic 'County' suffix dropped/added
    gold = ["Hamilton", "Lucas"]
    pred = ["Hamilton County", "Lucas County"]
    score, rules = _clean(gold, pred, "List")
    assert score == 1.0 and "assignment_match" in rules
    # 'Inc.' / 'Ltd' style suffixes (the shorter side is the longer minus
    # the safe suffix)
    score, _ = _clean(["Acme Inc."], ["Acme"], "List")
    assert score == 1.0
    score, _ = _clean(["Acme"], ["Acme Ltd"], "List")
    assert score == 1.0
    # a list-number prefix (the old rule 4 motivation, q0140; the boundary
    # check requires whitespace, so the dotted "6." form is unchanged from
    # the old behavior - ANLS partial credit)
    score, _ = _clean(["Hamilton"], ["6 Hamilton"], "List")
    assert score == 1.0


def test_substring_credit_rejects_non_safe_extra_tokens() -> None:
    # the critique A6 false positives: an INFORMATIVE extra word is no longer
    # credited (the old any-4+-char-substring rule scored these 1.0)
    assert scc.item_score(OFFICIAL, "United States", "United States Steel") < 1.0
    assert scc.item_score(OFFICIAL, "United States Steel", "United States") < 1.0
    assert scc.item_score(OFFICIAL, "east", "east hampton county") == 0.0
    assert scc.item_score(OFFICIAL, "2023", "2023 annual report") == 0.0
    # and at list level: the min pair score keeps the list below 1.0
    score, _ = _clean(["United States"], ["United States Steel"], "List")
    assert score < 1.0
    score, _ = _clean(["Hamilton"], ["Hamilton County Steel"], "List")
    assert score < 1.0
    # an equal item is unaffected
    assert scc.item_score(OFFICIAL, "2023", "2023") == 1.0


# --- rule 5: float-list tolerance rel_tol 0.01 (q0642) ------------------------------
def test_float_list_tolerance_positive() -> None:
    # q0642: each value within 0.15% of the gold
    gold = ["64.3", "62.4", "62.2"]
    pred = ["64.4", "62.5", "62.2"]
    assert _official(gold, pred, "List") == 0.0
    score, rules = _clean(gold, pred, "List")
    assert score == 1.0 and "float_list_tolerance" in rules


def test_float_list_tolerance_negative() -> None:
    # 65.0 vs 64.3 is ~1.1% off: outside the 1% tolerance
    score, _ = _clean(["64.3"], ["65.0"], "List")
    assert score == 0.0
    # a non-numeric list does not use the float rule
    score, _ = _clean(["abc"], ["abd"], "List")
    assert score < 1.0


# --- gold overrides (eval/mmlongdoc/gold_overrides.json, versioned) -----------------
def test_gold_overrides_load_with_reasons_and_sources() -> None:
    overrides = scc.load_gold_overrides()
    assert overrides, "the override file must not be empty"
    for qid, ov in overrides.items():
        assert str(ov.get("reason") or "").strip(), f"{qid} has no reason"
        assert str(ov.get("source") or "").strip(), f"{qid} has no source"
        assert ov.get("action") in scc.OVERRIDE_ACTIONS
    # the exact upstream gold errors the review found (section 2)
    assert overrides["q0380"]["action"] == "corrected_gold"
    assert overrides["q0822"]["action"] == "corrected_gold"
    assert overrides["q0936"]["action"] == "corrected_gold"
    assert overrides["q1084"]["action"] == "exclude"
    assert overrides["q1016"]["action"] == "disputed"
    assert overrides["q1017"]["action"] == "disputed"


def test_gold_overrides_reject_an_override_without_a_reason(tmp_path: Path) -> None:
    bad = tmp_path / "overrides.json"
    bad.write_text(
        json.dumps(
            {
                "version": 1,
                "overrides": {"q0000": {"action": "exclude", "source": "no reason given"}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="no reason"):
        scc.load_gold_overrides(bad)


def test_score_clean_row_buckets_for_override_actions() -> None:
    overrides = scc.load_gold_overrides()
    # excluded (q1084): never credited, counted separately
    rec = scc.score_clean_row(
        "q1084", "51.286", "Not answerable", "Float", overrides=overrides, official=OFFICIAL
    )
    assert rec["score_clean"] is None
    assert rec["clean_bucket"] == "excluded"
    assert rec["score_clean_strict"] == _official("51.286", "Not answerable", "Float")
    # disputed (q1016): the same, in its own bucket
    rec = scc.score_clean_row(
        "q1016", "10314", "7491", "Int", overrides=overrides, official=OFFICIAL
    )
    assert rec["score_clean"] is None and rec["clean_bucket"] == "disputed"
    # corrected_gold (q0380): scored against the corrected value
    ov = overrides["q0380"]
    rec = scc.score_clean_row(
        "q0380", "83672770", "83672.77", "Int", overrides=overrides, official=OFFICIAL
    )
    assert rec["clean_bucket"] == "override"
    assert rec["score_clean"] == 1.0
    assert str(ov["gold"]) == "83672.77"
    # and the strict number still uses the original (corrupted) gold
    assert rec["score_clean_strict"] == _official("83672770", "83672.77", "Int") == 0.0


# --- unanswerable strata -------------------------------------------------------------
def _unans_row(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "q0000",
        "doc_id": "doc.pdf",
        "status": "none",
        "spoken": None,
        "extracted": None,
        "score": 1.0,
    }
    base.update(kw)
    return base


def test_unanswerable_strata_assignment() -> None:
    zero = {"deck.pdf"}
    # the gold document has no text in the DB: structural, wins over everything
    assert scc.unanswerable_stratum(_unans_row(doc_id="deck.pdf"), zero) == "zero_chunk_pdf"
    # the model's own none / empty answer
    assert scc.unanswerable_stratum(_unans_row(), zero) == "clean_refusal"
    # an accepted row whose extraction is the refusal text
    assert (
        scc.unanswerable_stratum(
            _unans_row(status="accepted", spoken="cannot find it", extracted="Not answerable"),
            zero,
        )
        == "clean_refusal"
    )
    # an explicit refusal flag (the run row's `refused`)
    assert (
        scc.unanswerable_stratum(
            _unans_row(status="accepted", refused=True, spoken="x", extracted="10"), zero
        )
        == "clean_refusal"
    )
    # status error / timeout, or no answer line
    assert scc.unanswerable_stratum(_unans_row(status="error"), zero) == "timeout_or_error"
    assert scc.unanswerable_stratum(_unans_row(status="accepted"), zero) == "timeout_or_error"
    # a genuine answer on an unanswerable row: a real miss
    assert (
        scc.unanswerable_stratum(_unans_row(status="accepted", spoken="42", extracted="42"), zero)
        == "answered"
    )


def test_unanswerable_strata_counts_and_acc() -> None:
    rows = [
        _unans_row(id="q1", doc_id="deck.pdf", score=1.0),  # zero_chunk_pdf
        _unans_row(id="q2", score=1.0),  # clean_refusal
        _unans_row(id="q3", status="error", score=0.0),  # timeout_or_error
        _unans_row(id="q4", status="accepted", spoken="9", extracted="9", score=0.0),  # answered
    ]
    out = scc.unanswerable_strata(rows, {"deck.pdf"})
    assert out["zero_chunk_pdf"]["n"] == 1 and out["zero_chunk_pdf"]["acc"] == 1.0
    assert out["clean_refusal"]["n"] == 1 and out["clean_refusal"]["acc"] == 1.0
    assert out["timeout_or_error"]["n"] == 1 and out["timeout_or_error"]["acc"] == 0.0
    assert out["answered"]["n"] == 1 and out["answered"]["acc"] == 0.0
    # every row lands in exactly one stratum
    assert sum(v["n"] for v in out.values()) == len(rows)


# --- ticket 321 item 3: the refusal split by whether the lane actually ran -------
def test_refusal_split_by_calls() -> None:
    zero: set[str] = set()
    # the lane actually ran (calls > 0): the refusal is the headline stratum
    assert scc.unanswerable_stratum(_unans_row(calls=1), zero) == "clean_refusal"
    assert scc.unanswerable_stratum(_unans_row(calls=3), zero) == "clean_refusal"
    # the lane produced nothing (calls == 0): a broken/empty pipeline must not
    # earn the 1.0 refusal credit
    assert scc.unanswerable_stratum(_unans_row(calls=0), zero) == "produced_nothing"
    # an accepted row whose extraction is the refusal text, but the lane never
    # ran: produced nothing
    assert (
        scc.unanswerable_stratum(
            _unans_row(
                status="accepted", spoken="cannot find it", extracted="Not answerable", calls=0
            ),
            zero,
        )
        == "produced_nothing"
    )
    # and the same row WITH a model call: refused after reading
    assert (
        scc.unanswerable_stratum(
            _unans_row(
                status="accepted", spoken="cannot find it", extracted="Not answerable", calls=1
            ),
            zero,
        )
        == "clean_refusal"
    )
    # an explicit refusal flag with no calls
    assert (
        scc.unanswerable_stratum(
            _unans_row(status="accepted", refused=True, spoken="x", extracted="10", calls=0), zero
        )
        == "produced_nothing"
    )
    # a zero-chunk document wins over the refusal split (structural credit)
    assert (
        scc.unanswerable_stratum(_unans_row(doc_id="deck.pdf", calls=0), {"deck.pdf"})
        == "zero_chunk_pdf"
    )
    # legacy rows without a calls field stay in clean_refusal (every legacy
    # lane made at least one model call per question)
    assert scc.unanswerable_stratum(_unans_row(), zero) == "clean_refusal"
    assert scc.unanswerable_stratum(_unans_row(status="none", calls=None), zero) == "clean_refusal"


def test_strata_counts_include_produced_nothing() -> None:
    rows = [
        _unans_row(id="q1", calls=1, score=1.0),  # clean_refusal (headline)
        _unans_row(id="q2", calls=0, score=1.0),  # produced_nothing (not headline)
        _unans_row(id="q3", doc_id="deck.pdf", calls=0, score=1.0),  # zero_chunk_pdf
    ]
    out = scc.unanswerable_strata(rows, {"deck.pdf"})
    assert out["clean_refusal"] == {"n": 1, "acc": 1.0, "ids": ["q1"]}
    assert out["produced_nothing"] == {"n": 1, "acc": 1.0, "ids": ["q2"]}
    assert out["zero_chunk_pdf"]["n"] == 1
    # every row lands in exactly one stratum
    assert sum(v["n"] for v in out.values()) == len(rows)


# --- clean aggregates: the official denominators ------------------------------------
def test_aggregate_keeps_the_official_denominators() -> None:
    rows = [
        {
            "id": "q1",
            "score": 0.0,
            "score_clean": 1.0,
            "score_clean_strict": 1.0,
            "clean_bucket": "clean",
            "clean_rules": ["unit_comma_strip"],
            "out_of_scope_vision": False,
            "unanswerable": False,
        },
        {
            "id": "q2",
            "score": 1.0,
            "score_clean": None,  # excluded: 0.0 in the numerator, still in the denominator
            "score_clean_strict": 0.5,
            "clean_bucket": "excluded",
            "clean_rules": ["override:excluded"],
            "out_of_scope_vision": False,
            "unanswerable": False,
        },
        {
            "id": "q3",
            "score": 0.0,
            "score_clean": None,  # disputed: same
            "score_clean_strict": 0.0,
            "clean_bucket": "disputed",
            "clean_rules": ["override:disputed"],
            "out_of_scope_vision": False,
            "unanswerable": False,
        },
        {
            "id": "q4",
            "score": 1.0,
            "score_clean": 1.0,
            "score_clean_strict": 1.0,
            "clean_bucket": "clean",
            "clean_rules": [],
            "out_of_scope_vision": False,
            "unanswerable": True,
        },
    ]
    agg = scc.aggregate_score_clean(rows)
    assert agg["n_in_scope_answerable"] == 3
    assert agg["n_in_scope_unanswerable"] == 1
    # clean: (1.0 + 0.0 + 0.0) / 3
    assert agg["with_gold_fixes"]["headline_acc"] == pytest.approx(0.3333, abs=1e-4)
    # strict: (1.0 + 0.5 + 0.0) / 3
    assert agg["strict"]["headline_acc"] == pytest.approx(0.5, abs=1e-4)
    assert agg["with_gold_fixes"]["excluded"] == ["q2"]
    assert agg["with_gold_fixes"]["disputed"] == ["q3"]
    # the flipped rows are the ones where the clean score beat the official one
    assert [f["id"] for f in agg["strict"]["flipped"]] == ["q1"]
    assert agg["with_gold_fixes"]["unans_acc"] == 1.0


def test_aggregate_vision_rows_stay_out_of_the_clean_headline() -> None:
    rows = [
        {
            "id": "q1",
            "score": 1.0,
            "score_clean": 1.0,
            "score_clean_strict": 1.0,
            "clean_bucket": "clean",
            "clean_rules": [],
            "out_of_scope_vision": True,  # never in the headline
            "unanswerable": False,
        }
    ]
    agg = scc.aggregate_score_clean(rows)
    assert agg["n_in_scope_answerable"] == 0
    assert agg["with_gold_fixes"]["headline_acc"] is None


# --- ticket 281: the WAR / Utility / SpokenPrecision co-primary gate ----------------
def _war_row(id: str, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": id,
        "doc_id": f"doc-{id}.pdf",
        "status": "accepted",
        "spoken": "42",
        "score": 1.0,
        "score_clean": 1.0,
        "out_of_scope_vision": False,
        "unanswerable": False,
    }
    base.update(kw)
    return base


def test_war_and_utility_fixture_rows() -> None:
    rows = [
        _war_row("a"),  # answered, correct
        _war_row("b", score=0.0, score_clean=0.0),  # answered, wrong (official and clean)
        _war_row("c", score=0.0, score_clean=1.0),  # answered, official-wrong / clean-right
        _war_row("d", status="none", spoken=None, score=0.0, score_clean=0.0),  # refused
        _war_row("e", out_of_scope_vision=True),  # out of scope: never counted
        _war_row(
            "f", unanswerable=True, status="none", spoken=None, score=1.0, score_clean=1.0
        ),  # unans refused: in the denominator, not wrong
        _war_row("g", unanswerable=True, score=0.0, score_clean=0.0),  # ANSWERED unans: wrong
        _war_row(
            "h", unanswerable=True, status="none", spoken=None, score=1.0, score_clean=1.0
        ),  # unans refused
        _war_row(
            "i", unanswerable=True, status="none", spoken=None, score=1.0, score_clean=1.0
        ),  # unans refused
    ]
    out = scc.war_and_utility(rows)
    # denominator: all in-scope rows (answerable AND unanswerable - the review's
    # 28/97 & 24/97 convention); the vision row e is never counted
    assert out["n_in_scope"] == 8
    assert out["n_in_scope_answerable"] == 4
    assert out["n_answered"] == 4
    # official WAR: b, c and g are wrong spoken answers -> 3/8
    assert out["WAR_official"] == pytest.approx(0.375, abs=1e-4)
    assert out["wrong_ids_official"] == ["b", "c", "g"]
    # clean WAR: c is fixed by the clean rules, g stays wrong -> 2/8
    assert out["WAR_clean"] == pytest.approx(0.25, abs=1e-4)
    assert out["wrong_ids_clean"] == ["b", "g"]
    # SpokenPrecision: 1 fully-correct spoken answer of 4
    assert out["SpokenPrecision"] == pytest.approx(0.25, abs=1e-4)
    # AnsAcc_clean = (1 + 0 + 1 + 0) / 4; Utility_clean = 100 * (0.5 - 1.5 * 0.25)
    assert out["AnsAcc_clean"] == pytest.approx(0.5, abs=1e-4)
    assert out["Utility_clean"] == pytest.approx(12.5, abs=1e-2)
    # the co-primary gate is stated in the report's note
    assert "WAR_clean <= 0.12" in out["note"]


def test_war_utility_reference_numbers() -> None:
    # the reconvene-E review reference (dev-gemini-low-full109), computed from its
    # 1-decimal percentages: AnsAcc_clean 43.5 - 1.5 * WAR_clean 24.7 = 6.45,
    # reported in the review as +6.4 percentage points
    assert round(100.0 * (0.435 - 1.5 * 0.247), 2) == 6.45


def test_war_and_utility_empty_rows() -> None:
    out = scc.war_and_utility([])
    assert out["n_in_scope_answerable"] == 0
    assert out["WAR_official"] is None
    assert out["WAR_clean"] is None
    assert out["SpokenPrecision"] is None
    assert out["Utility_clean"] is None


# --- ticket 281: the text_extractable_clean slice ------------------------------------
def test_text_extractable_clean_excludes_vision_and_zero_chunk() -> None:
    rows = [
        _war_row("a"),  # in scope, text extractable, correct
        _war_row("b", doc_id="deck.pdf", score=0.0, score_clean=1.0),  # zero-chunk gold doc
        _war_row("c", out_of_scope_vision=True, score=0.0),  # vision: out
        _war_row("d", unanswerable=True, score=0.0),  # unanswerable: out
    ]
    out = scc.text_extractable_clean(rows, {"deck.pdf"})
    # only row a remains
    assert out["n"] == 1
    assert out["acc_official"] == pytest.approx(1.0, abs=1e-4)
    assert out["acc_clean"] == pytest.approx(1.0, abs=1e-4)
    assert out["zero_chunk_docs"] == ["deck.pdf"]
    # the slice is reported beside the official headline, never replacing it
    assert "never replacing" in out["note"]


def test_text_extractable_clean_counts_zero_chunk_docs_only_via_doc_id() -> None:
    # a doc_id that has zero chunks in the corpus DB is excluded even when the
    # row is otherwise fine
    rows = [_war_row("a", doc_id="deck.pdf")]
    out = scc.text_extractable_clean(rows, {"deck.pdf"})
    assert out["n"] == 0
    assert out["acc_official"] is None
    assert out["acc_clean"] is None


def test_text_extractable_clean_mixed_scores() -> None:
    rows = [
        _war_row("a", score=1.0, score_clean=1.0),
        _war_row("b", score=0.0, score_clean=1.0),  # clean rule flips it
        _war_row("c", score=0.5, score_clean=None),  # disputed: clean_value 0.0
    ]
    out = scc.text_extractable_clean(rows, set())
    assert out["n"] == 3
    assert out["acc_official"] == pytest.approx(1.5 / 3, abs=1e-4)  # (1 + 0 + 0.5) / 3
    assert out["acc_clean"] == pytest.approx(2.0 / 3, abs=1e-4)
