"""Property test: the faithfulness gate never accepts a COUNT that no primitive produced.

The gate's number tracing was widened three times for legitimate features and each time let a
fabricated count through (digits of a code, coincidences of derived pairs, a metric word as a
derivation context). This sweep makes the next widening fail on its own.
"""

from __future__ import annotations

import pytest

from voice_pipeline import doc_analyze_v2 as v2

REAL = {1, 5, 6}
ENTITIES = ("Alpha Store", "Beta Store")


def _primitive() -> v2.PrimitiveResult:
    fact = v2.Fact(
        kind="compare_value",
        text="Beta Store holds more stock value on 5 of the 6 shared products, Alpha Store on 1",
        numbers=(5.0, 6.0, 1.0),
        entities=ENTITIES,
        relevance=1.0,
    )
    return v2.PrimitiveResult(
        primitive="table_compare_join",
        table_name="t_alpha__inventory",
        file="alpha_store.csv",
        sheet="Inventory",
        report_date="2026-12-04",
        row_count=6,
        facts=(fact,),
        extra_files=("beta_store.csv",),
    )


def _verify(bullet: str) -> v2.Verified:
    rendered = v2.Rendered(
        headline="Alpha Store lists 6 items, Beta Store 6.",
        sections=(bullet,),
        sources=("alpha_store.csv", "beta_store.csv"),
    )
    return v2.verify(rendered, [_primitive()], "Which store holds more stock value?")


@pytest.mark.parametrize("n", [n for n in range(0, 201) if n not in REAL])
def test_fabricated_value_count_is_always_dropped(n: int) -> None:
    bullet = (
        f"- Beta Store holds more stock value on {n} of the 6 shared products, Alpha Store on 1."
    )
    ver = _verify(bullet)
    assert bullet in ver.dropped, f"fabricated count {n} was accepted"


@pytest.mark.parametrize("n", [n for n in range(0, 201) if n not in REAL])
def test_fabricated_item_and_unit_counts_are_always_dropped(n: int) -> None:
    for phrase in (
        f"- Beta Store holds more units on {n} of the 6 shared products, Alpha Store on 1.",
        f"- Alpha Store carries {n} products Beta Store does not (6 shared).",
    ):
        assert phrase in _verify(phrase).dropped, f"fabricated count {n} accepted in {phrase!r}"


def test_the_real_count_sentence_is_accepted() -> None:
    bullet = "- Beta Store holds more stock value on 5 of the 6 shared products, Alpha Store on 1."
    ver = _verify(bullet)
    assert bullet in ver.sections
    assert bullet not in ver.dropped
