"""Tests for the relevance-floor primitive (ticket 344):
``voice_agent.rag.floor.retrieval_below_floor`` and the ``DOC_FLOOR`` flag.

Pure and offline - no DB, no fixture corpus, no model, no network. Covers
both sides of every threshold (strict ``<``: exactly AT the threshold
passes), empty ranking, one-file-only rankings (margin unknown), missing
features, the any/all combination modes, config coercion, and the flag's
default-OFF semantics.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from voice_agent.rag.floor import (
    BEST_RULE_344,
    DOC_FLOOR_ENV,
    FloorConfig,
    doc_floor_enabled,
    retrieval_below_floor,
)


def feats(
    top_score: float | None = 20.0,
    margin: float | None = 5.0,
    coverage: float | None = 0.8,
    n_matched: int | float | None = 7,
) -> dict[str, Any]:
    """A full feature dict in the shape scripts/eval_floor.py writes."""
    return {
        "top_score": top_score,
        "margin": margin,
        "coverage": coverage,
        "n_matched": n_matched,
        "n_terms": 8,
        "top_file": "example.pdf",
    }


# --- both sides of every threshold (strict <) --------------------------------------


@pytest.mark.parametrize(
    ("value", "threshold", "expected"),
    [
        (9.9, 10.0, True),  # below -> refuse
        (10.0, 10.0, False),  # exactly AT the threshold -> passes
        (10.1, 10.0, False),  # above -> passes
    ],
)
def test_score_threshold_both_sides(value: float, threshold: float, expected: bool) -> None:
    cfg = FloorConfig(min_score=threshold)
    assert retrieval_below_floor(feats(top_score=value), cfg) is expected


@pytest.mark.parametrize(
    ("value", "threshold", "expected"),
    [
        (0.4, 0.5, True),
        (0.5, 0.5, False),
        (0.6, 0.5, False),
    ],
)
def test_margin_threshold_both_sides(value: float, threshold: float, expected: bool) -> None:
    cfg = FloorConfig(min_margin=threshold)
    assert retrieval_below_floor(feats(margin=value), cfg) is expected


@pytest.mark.parametrize(
    ("value", "threshold", "expected"),
    [
        (0.49, 0.55, True),
        (0.55, 0.55, False),
        (0.56, 0.55, False),
    ],
)
def test_coverage_threshold_both_sides(value: float, threshold: float, expected: bool) -> None:
    cfg = FloorConfig(min_coverage=threshold)
    assert retrieval_below_floor(feats(coverage=value), cfg) is expected


@pytest.mark.parametrize(
    ("value", "threshold", "expected"),
    [
        (2, 3, True),
        (3, 3, False),
        (4, 3, False),
    ],
)
def test_matched_threshold_both_sides(value: int, threshold: int, expected: bool) -> None:
    cfg = FloorConfig(min_matched=threshold)
    assert retrieval_below_floor(feats(n_matched=value), cfg) is expected


# --- empty ranking -------------------------------------------------------------------


def test_empty_ranking_always_refuses() -> None:
    cfg = FloorConfig(min_score=1.0)
    assert retrieval_below_floor(None, cfg) is True
    assert retrieval_below_floor({}, cfg) is True
    assert retrieval_below_floor(feats(top_score=None), cfg) is True
    # an empty ranking refuses even when no condition could be evaluated
    assert retrieval_below_floor(None, FloorConfig()) is True


def test_no_config_never_refuses() -> None:
    assert retrieval_below_floor(None, None) is False
    assert retrieval_below_floor(feats(), None) is False
    # no active condition: never refuses
    assert retrieval_below_floor(feats(), FloorConfig()) is False
    assert retrieval_below_floor(feats(top_score=None), FloorConfig()) is True  # empty wins


# --- one file only (margin unknown) ---------------------------------------------------


def test_one_file_margin_condition_skipped() -> None:
    feats_one_file = feats(margin=None)
    # margin-only rule: cannot be evaluated -> abstains (does not refuse)
    assert retrieval_below_floor(feats_one_file, FloorConfig(min_margin=0.1)) is False
    # combined "all": the unknown margin abstains, coverage decides
    weak = feats(margin=None, coverage=0.3, n_matched=1)
    assert retrieval_below_floor(weak, BEST_RULE_344) is True
    strong = feats(margin=None, coverage=0.9, n_matched=8)
    assert retrieval_below_floor(strong, BEST_RULE_344) is False
    # combined "any": the margin condition cannot fire, the other one can
    assert retrieval_below_floor(weak, FloorConfig(min_margin=0.1, min_coverage=0.5)) is True


# --- missing features -----------------------------------------------------------------


def test_missing_features_skip_their_condition() -> None:
    partial: Mapping[str, Any] = {"top_score": 20.0}
    # only the score condition is evaluable; the rest abstain
    assert retrieval_below_floor(partial, FloorConfig(min_score=30.0)) is True
    assert retrieval_below_floor(partial, FloorConfig(min_score=10.0)) is False
    assert retrieval_below_floor(partial, FloorConfig(min_margin=0.1)) is False
    assert retrieval_below_floor(partial, FloorConfig(min_coverage=0.9)) is False
    assert retrieval_below_floor(partial, FloorConfig(min_matched=9)) is False
    # "all" with only the score condition evaluable: it decides
    assert retrieval_below_floor(partial, FloorConfig(min_score=30.0, min_margin=0.1)) is True
    no_margin = {"top_score": 20.0, "coverage": 0.3, "n_matched": 1}
    assert retrieval_below_floor(no_margin, BEST_RULE_344) is True
    # "all" mode with one condition missing: the known condition decides
    no_matched = {"top_score": 20.0, "coverage": 0.3, "margin": 1.0}
    assert retrieval_below_floor(no_matched, BEST_RULE_344) is True
    no_matched_ok = {"top_score": 20.0, "coverage": 0.9, "margin": 1.0}
    assert retrieval_below_floor(no_matched_ok, BEST_RULE_344) is False


# --- combination modes ------------------------------------------------------------------


def test_mode_any_and_all() -> None:
    cfg_any = FloorConfig(min_score=15.0, min_coverage=0.9, mode="any")
    cfg_all = FloorConfig(min_score=15.0, min_coverage=0.9, mode="all")
    one_fires = feats(top_score=10.0, coverage=0.95)  # only score fires
    assert retrieval_below_floor(one_fires, cfg_any) is True
    assert retrieval_below_floor(one_fires, cfg_all) is False
    both_fire = feats(top_score=10.0, coverage=0.8)
    assert retrieval_below_floor(both_fire, cfg_any) is True
    assert retrieval_below_floor(both_fire, cfg_all) is True
    none_fire = feats(top_score=30.0, coverage=0.95)
    assert retrieval_below_floor(none_fire, cfg_any) is False
    assert retrieval_below_floor(none_fire, cfg_all) is False


def test_bad_mode_raises() -> None:
    with pytest.raises(ValueError, match="mode"):
        retrieval_below_floor(feats(), FloorConfig(min_score=1.0, mode="some"))


# --- config coercion --------------------------------------------------------------------


def test_dict_config_accepted() -> None:
    as_dict: dict[str, Any] = {"min_coverage": 0.65, "min_matched": 4, "mode": "all"}
    assert retrieval_below_floor(feats(coverage=0.5, n_matched=2), as_dict) is True
    assert retrieval_below_floor(feats(coverage=0.9, n_matched=8), as_dict) is False


def test_dict_config_unknown_key_raises() -> None:
    with pytest.raises(ValueError, match="unknown FloorConfig keys"):
        retrieval_below_floor(feats(), {"min_score": 1.0, "min_nonsense": 2})


def test_bad_config_type_raises() -> None:
    with pytest.raises(TypeError, match="config must be"):
        retrieval_below_floor(feats(), "all")  # type: ignore[arg-type]


# --- the DOC_FLOOR flag (default OFF) ---------------------------------------------------


def test_doc_floor_flag_default_off() -> None:
    assert doc_floor_enabled({}) is False
    assert doc_floor_enabled({DOC_FLOOR_ENV: ""}) is False
    assert doc_floor_enabled({DOC_FLOOR_ENV: "0"}) is False
    assert doc_floor_enabled({DOC_FLOOR_ENV: "off"}) is False


def test_doc_floor_flag_on_values() -> None:
    for value in ("1", "on", "true", "yes", "YES", " on "):
        assert doc_floor_enabled({DOC_FLOOR_ENV: value}) is True, value


def test_doc_floor_flag_bad_value_raises() -> None:
    with pytest.raises(ValueError, match=DOC_FLOOR_ENV):
        doc_floor_enabled({DOC_FLOOR_ENV: "banana"})


def test_doc_floor_flag_reads_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DOC_FLOOR_ENV, raising=False)
    assert doc_floor_enabled() is False
    monkeypatch.setenv(DOC_FLOOR_ENV, "1")
    assert doc_floor_enabled() is True


# --- the chosen rule (ticket 344 best trade-off) ---------------------------------------


def test_best_rule_344_is_documented_config() -> None:
    assert FloorConfig(min_coverage=0.65, min_matched=4, mode="all") == BEST_RULE_344
    assert BEST_RULE_344.active() is True


def test_best_rule_344_behaviour() -> None:
    # refuse: weak coverage AND few matched terms (both conditions)
    assert retrieval_below_floor(feats(coverage=0.5, n_matched=2), BEST_RULE_344) is True
    # each condition alone is NOT enough (mode "all")
    assert retrieval_below_floor(feats(coverage=0.5, n_matched=6), BEST_RULE_344) is False
    assert retrieval_below_floor(feats(coverage=0.9, n_matched=2), BEST_RULE_344) is False
    # exactly at the thresholds: passes (strict <) - with "all" both must fire
    assert retrieval_below_floor(feats(coverage=0.65, n_matched=4), BEST_RULE_344) is False
    # just below BOTH thresholds: both fire -> refuse
    assert retrieval_below_floor(feats(coverage=0.649999, n_matched=3), BEST_RULE_344) is True
    # one side at its threshold: "all" needs both, so it passes
    assert retrieval_below_floor(feats(coverage=0.65, n_matched=3), BEST_RULE_344) is False
    assert retrieval_below_floor(feats(coverage=0.649999, n_matched=4), BEST_RULE_344) is False


def test_numeric_coercion_of_features() -> None:
    # eval-floor JSON round-trips numbers; ints/floats must both work
    as_json: dict[str, Any] = {
        "top_score": 20.0,
        "margin": 1.5,
        "coverage": 0.5,
        "n_matched": 2.0,  # float is fine
    }
    assert retrieval_below_floor(as_json, BEST_RULE_344) is True
