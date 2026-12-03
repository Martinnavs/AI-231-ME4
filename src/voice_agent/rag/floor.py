"""Ticket 344: relevance floor - let retrieval say "nothing good".

A pure, model-free decision over the retrieval features computed from the
EXISTING file ranking (``DbIndex._file_ranking`` / ``rank_files``, the
ticket 338 ranking). Measured offline by ``scripts/eval_floor.py`` (no
model call, no network). This module is a candidate primitive: it is NOT
wired into ``pipeline/src`` or ``ask_documents`` (release code) by this
ticket - wiring is a later decision - and it sits behind the ``DOC_FLOOR``
flag, default OFF (``doc_floor_enabled``).

Feature dict (same keys ``scripts/eval_floor.py`` writes):

    top_score  float | None  the top file's score (None = empty ranking)
    margin     float | None  top1 - top2 file score (None = fewer than 2 files)
    coverage   float         share of the query's content terms present
                             in the top file (0.0 for an empty ranking)
    n_matched  int           how many of the query's content terms are
                             present in the top file

Rule semantics (``retrieval_below_floor``): each configured threshold is a
condition ``feature < threshold`` (strict: a feature exactly AT its
threshold passes). ``mode="any"`` refuses when ANY active condition fires;
``mode="all"`` only when ALL active conditions fire. An empty ranking
(``top_score`` missing or None) is always below the floor - there is
nothing to retrieve. A condition whose feature is missing/None is SKIPPED
(it can abstain, never refuse, on a signal it cannot measure - this makes
the margin condition safe for single-file rankings).

Sweep result (ticket 344, tables in docs/MMLONGDOC-BENCH.md): no rule of
this family met the acceptance bar on the disjoint60 validation set
(refusing even one unanswerable there costs at least 3 answerable rows),
so this is a negative result. ``BEST_RULE_344`` (below the dataclass) is
the best trade-off chosen on dev + rep40 only (most unanswerable refused
subject to at most 2 answerable refused on dev and at most 1 rank-1
answerable refused): refuse when the top file's coverage of the
question's content terms is below 0.65 AND it matches fewer than 4 of
them.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: Environment flag name. Default OFF: the floor is a candidate, not a
#: shipped gate (ticket 344 deliberately leaves wiring to a later ticket).
DOC_FLOOR_ENV = "DOC_FLOOR"
_TRUE_VALUES = frozenset({"1", "on", "true", "yes"})
_FALSE_VALUES = frozenset({"0", "off", "false", "no", ""})

#: The feature keys the decision reads (``n_terms``/``top_file`` may be
#: present in the dict but are unused).
FEATURE_KEYS: tuple[str, ...] = ("top_score", "margin", "coverage", "n_matched")


@dataclass(frozen=True)
class FloorConfig:
    """One floor rule. ``None`` disables a condition; with no active
    condition the rule never refuses. ``mode`` is "any" (refuse when any
    active condition fires) or "all" (refuse only when all do)."""

    min_score: float | None = None
    min_margin: float | None = None
    min_coverage: float | None = None
    min_matched: int | None = None
    mode: str = "any"

    def active(self) -> bool:
        return any(
            v is not None
            for v in (self.min_score, self.min_margin, self.min_coverage, self.min_matched)
        )


#: The best trade-off rule from the ticket 344 sweep (chosen on dev + rep40
#: ONLY, then validated once on disjoint60). It did NOT meet the acceptance
#: bar (needs >=2 of the 10 disjoint60 unanswerable refused; it refuses 0),
#: so it ships as a documented candidate behind DOC_FLOOR (default OFF):
#: dev 1/24 unanswerable refused + 2/82 answerable (1 rank-1), rep40 4/6 +
#: 4/20 (0 rank-1), disjoint60 0/10 + 1/50 (0 rank-1). See docs/
#: MMLONGDOC-BENCH.md, "Relevance floor sweep (ticket 344)".
BEST_RULE_344 = FloorConfig(min_coverage=0.65, min_matched=4, mode="all")


def _coerce_config(config: FloorConfig | Mapping[str, Any] | None) -> FloorConfig | None:
    """Accept a ``FloorConfig`` or a plain dict (``min_*``/``mode`` keys)."""
    if config is None or isinstance(config, FloorConfig):
        return config
    if isinstance(config, Mapping):
        known = {k: v for k, v in config.items() if k in FloorConfig.__dataclass_fields__}
        if set(config) - set(known):
            unknown = sorted(set(config) - set(known))
            raise ValueError(f"unknown FloorConfig keys: {unknown}")
        return FloorConfig(**known)
    name = type(config).__name__
    raise TypeError(f"config must be a FloorConfig, a mapping, or None, got {name}")


def doc_floor_enabled(env: Mapping[str, str] | None = None) -> bool:
    """The ``DOC_FLOOR`` flag: default OFF. "1"/"on"/"true"/"yes" (any case)
    enable; "0"/"off"/"false"/"no"/unset disable; anything else raises."""
    value = (env if env is not None else os.environ).get(DOC_FLOOR_ENV, "")
    low = value.strip().lower()
    if low in _TRUE_VALUES:
        return True
    if low in _FALSE_VALUES:
        return False
    raise ValueError(f"{DOC_FLOOR_ENV} must be one of on/off, got {value!r}")


def _top_score(features: Mapping[str, Any] | None) -> float | None:
    if not features:
        return None
    value = features.get("top_score")
    if value is None:
        return None
    return float(value)


def retrieval_below_floor(
    features: Mapping[str, Any] | None,
    config: FloorConfig | Mapping[str, Any] | None,
) -> bool:
    """True when the floor says "nothing good" for this ranking.

    - ``config`` None -> False (no floor configured: never refuse).
    - empty ranking (``top_score`` missing/None) -> True (nothing to retrieve).
    - otherwise: strict ``feature < threshold`` per active condition;
      missing/None features skip their condition; "any"/"all" combine.
    """
    cfg = _coerce_config(config)
    if cfg is None:
        return False
    top = _top_score(features)
    if top is None:
        return True
    if cfg.mode not in ("any", "all"):
        raise ValueError(f"FloorConfig.mode must be 'any' or 'all', got {cfg.mode!r}")
    if not cfg.active():
        return False

    conditions: list[bool] = []
    if cfg.min_score is not None:
        conditions.append(top < cfg.min_score)
    if cfg.min_margin is not None and features is not None:
        margin = features.get("margin")
        if margin is not None:
            conditions.append(float(margin) < cfg.min_margin)
    if cfg.min_coverage is not None and features is not None:
        coverage = features.get("coverage")
        if coverage is not None:
            conditions.append(float(coverage) < cfg.min_coverage)
    if cfg.min_matched is not None and features is not None:
        matched = features.get("n_matched")
        if matched is not None:
            conditions.append(int(matched) < cfg.min_matched)
    if not conditions:
        return False
    return any(conditions) if cfg.mode == "any" else all(conditions)
