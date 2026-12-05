"""Offline tests for ticket T2: a question that names two corpus entities gets a
loop entry (flag ``DOC_TWO_ENTITY``, default OFF) and its final answer must state
a figure next to each entity - one retry, then ``unverified_answer``. Fake model
and fake tools only; no network, no paid calls."""

from __future__ import annotations

import pytest

from test_doc_loop_366 import (  # noqa: F401 - shared offline fakes and the socket guard
    _answer,
    _no_network_sockets,
    _passage,
    _run,
)
from voice_pipeline import doc_loop as dl
from voice_pipeline.ask_documents import DocResult

FILE_ALPHA = "stores/Alpha_Store_Stock.txt"
FILE_BETA = "stores/Beta_Store_Stock.txt"
TEXT_ALPHA = "Alpha store stock report. The alpha store total stock value is 12500 pesos."
TEXT_BETA = "Beta store stock report. The beta store total stock value is 9800 pesos."
QUOTE_ALPHA = {"file": FILE_ALPHA, "quote": "The alpha store total stock value is 12500 pesos."}
QUOTE_BETA = {"file": FILE_BETA, "quote": "The beta store total stock value is 9800 pesos."}
Q_EACH = "How much does Widget cost at each store?"
Q_WHICH = "Which store has the higher total stock value?"
Q_ONE_ENTITY = "What is the total stock value of the alpha store?"
Q_SINGLE = "What is the population of Poland in 2026?"
SOURCES = [FILE_ALPHA, FILE_BETA]


@pytest.fixture(autouse=True)
def _two_entity_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(dl.DOC_TWO_ENTITY_ENV, raising=False)


def _both_seed() -> list[dict]:
    return [_passage(FILE_ALPHA, TEXT_ALPHA), _passage(FILE_BETA, TEXT_BETA)]


def _miss() -> DocResult:
    return DocResult("none", sources=list(SOURCES), calls=1)


def _run_two(question: str, replies: list, **extra):  # type: ignore[no-untyped-def]
    return _run(
        question,
        _miss(),
        replies=replies,
        seed=_both_seed(),
        file_names=(FILE_ALPHA, FILE_BETA),
        **extra,
    )


def test_flag_default_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert dl.doc_two_entity_enabled() is False
    monkeypatch.setenv(dl.DOC_TWO_ENTITY_ENV, "1")
    assert dl.doc_two_entity_enabled() is True


def test_flag_off_each_store_question_stays_not_eligible() -> None:
    result, trace, request, _ = _run_two(Q_EACH, replies=[])
    assert result.status == "none"
    assert trace["stop_reason"] == "not_eligible"
    assert trace["loop_entered"] is False
    assert request.calls == []


def test_two_entities_eligible_then_retry_then_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(dl.DOC_TWO_ENTITY_ENV, "1")
    one_sided = _answer("answer", "The alpha store has 12500 pesos.", [QUOTE_ALPHA])
    both = _answer(
        "answer",
        "The alpha store has 12500 pesos and the beta store has 9800 pesos.",
        [QUOTE_ALPHA, QUOTE_BETA],
    )
    result, trace, request, _ = _run_two(Q_EACH, replies=[one_sided, both])
    assert trace["loop_entered"] is True
    assert result.status == "accepted", (result.status, result.rejected)
    assert trace["stop_reason"] == "verified"
    assert trace["loop_steps"] == 2
    assert FILE_BETA in request.calls[1]["content"]


def test_which_store_question_enters_and_asks_for_both_figures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(dl.DOC_TWO_ENTITY_ENV, "1")
    one_sided = _answer("answer", "The alpha store has 12500 pesos.", [QUOTE_ALPHA])
    _, trace, request, _ = _run_two(Q_WHICH, replies=[one_sided, one_sided])
    assert trace["loop_entered"] is True
    assert trace["loop_steps"] == 2
    assert FILE_BETA in request.calls[1]["content"]


def test_two_entities_each_store_question_enters_with_flag_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(dl.DOC_TWO_ENTITY_ENV, "1")
    both = _answer(
        "answer",
        "The alpha store has 12500 pesos and the beta store has 9800 pesos.",
        [QUOTE_ALPHA, QUOTE_BETA],
    )
    result, trace, _, _ = _run_two(Q_EACH, replies=[both])
    assert trace["loop_entered"] is True
    assert result.status == "accepted", (result.status, result.rejected)


def test_two_entities_one_sided_twice_is_unverified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(dl.DOC_TWO_ENTITY_ENV, "1")
    one_sided = _answer("answer", "The alpha store has 12500 pesos.", [QUOTE_ALPHA])
    result, trace, request, _ = _run_two(Q_EACH, replies=[one_sided, one_sided])
    assert result.status != "accepted"
    assert result.status == "none"
    assert trace["stop_reason"] == "unverified_answer"
    assert trace["loop_steps"] == 2
    assert len(request.calls) == 2


def test_one_entity_question_is_unchanged_by_the_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    assert dl._two_entity_names(Q_ONE_ENTITY, [FILE_ALPHA, FILE_BETA], SOURCES) is None
    off = _run_two(Q_SINGLE, replies=[])
    monkeypatch.setenv(dl.DOC_TWO_ENTITY_ENV, "1")
    on = _run_two(Q_SINGLE, replies=[])
    assert off[1] == on[1]
    assert on[1]["stop_reason"] == "not_eligible"


def test_detection_by_named_entities_and_cue_scope() -> None:
    named = dl._two_entity_names(
        "Compare the alpha store and the beta store totals.",
        [FILE_ALPHA, FILE_BETA],
        [],
    )
    assert named == {FILE_ALPHA: ("alpha store",), FILE_BETA: ("beta store",)}
    assert dl._two_entity_names(Q_EACH, [FILE_ALPHA, FILE_BETA], SOURCES) == {
        FILE_ALPHA: ("alpha store",),
        FILE_BETA: ("beta store",),
    }
    third = "stores/Gamma_Store_Stock.txt"
    assert dl._two_entity_names(Q_EACH, [FILE_ALPHA, FILE_BETA, third], [*SOURCES, third]) is None
    assert dl._two_entity_names(Q_EACH, [FILE_ALPHA, FILE_BETA], [FILE_ALPHA]) is None
    assert dl._two_entity_names(Q_SINGLE, [FILE_ALPHA, FILE_BETA], SOURCES) is None


def test_missing_entity_helper_requires_a_figure_next_to_the_name() -> None:
    names = {FILE_ALPHA: ("alpha store",), FILE_BETA: ("beta store",)}
    assert dl._two_entity_missing("The alpha store has 12500 pesos.", names) == [FILE_BETA]
    assert dl._two_entity_missing("The beta store has no figure.", names) == [FILE_ALPHA, FILE_BETA]
    assert (
        dl._two_entity_missing(
            "The alpha store has 12500 pesos. The beta store has 9800 pesos.", names
        )
        == []
    )
