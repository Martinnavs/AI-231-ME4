from __future__ import annotations

from voice_pipeline import doc_analyze_v2 as v2


def _catalog() -> v2.Catalog:
    return v2.Catalog(
        tables=(),
        file_names=("corpus/Larkspur_Pharmacy_Stock.xlsx", "corpus/Orchard_Employees.xlsx"),
        vocab_tokens=frozenset(
            {"priya", "narayan", "ibuprofen", "400", "mg", "tablets", "balance", "leave", "finance"}
        ),
        schema_tokens=frozenset({"balance", "leave", "expiry", "lot", "status"}),
        entity_tokens=frozenset({"priya", "narayan", "ibuprofen"}),
        phrase_values=("Ibuprofen 400 mg tablets", "Priya Narayan", "Finance"),
        code_values=("E-2004", "LOT-A101"),
        entity_phrases=("Priya Narayan",),
    )


def test_unknown_person_is_unresolved() -> None:
    cat = _catalog()
    assert v2._unresolved_named_entity("What is Priya Nambiar's remaining leave balance?", cat)
    assert not v2._unresolved_named_entity("What is Priya Narayan's remaining leave balance?", cat)


def test_unknown_product_spec_is_unresolved() -> None:
    cat = _catalog()
    assert v2._unresolved_named_entity("What is the expiry date of the Ibuprofen 600 mg lot?", cat)
    assert not v2._unresolved_named_entity("What is the expiry of the Ibuprofen 400 mg lot?", cat)


def test_unknown_code_is_unresolved() -> None:
    cat = _catalog()
    assert v2._unresolved_named_entity("How many leave days does E-2007 accrue per month?", cat)
    assert not v2._unresolved_named_entity("How many leave days does E-2004 accrue?", cat)


def test_plain_questions_and_file_names_are_resolved() -> None:
    cat = _catalog()
    for q in (
        "How many lots expire in the next 30 days?",
        "Which items are at or below the reorder point?",
        "Compare the Larkspur Pharmacy and the Orchard Employees files",
        "How many approved days do Finance employees have?",
        "What is the total balance?",
        "Where do these files disagree or look suspicious?",
    ):
        assert not v2._unresolved_named_entity(q, cat), q


def test_aggregate_subject_must_be_covered_by_the_facts() -> None:
    ev = "Orchard Employees: Status counts: Active (11), On leave (1)."
    # the subject (fine accrued / approved annual-leave days) is not in the facts
    assert not v2._aggregate_metric_covered(
        "What is the total fine accrued on the loans that are overdue?", ev
    )
    assert not v2._aggregate_metric_covered(
        "How many approved annual-leave days do Finance employees have?", ev
    )
    # the subject is covered
    assert v2._aggregate_metric_covered("How many employees are on leave?", ev)
    ev2 = "Mighty Mart: Expiry Date as of 2026-12-04: 0 past due, 281 within 7 days."
    assert v2._aggregate_metric_covered(
        "How many Mighty Mart products expire within the next week?", ev2
    )
    # not an aggregate ask: never blocked here
    assert v2._aggregate_metric_covered("Which store has more money tied up in stock?", ev2)


def test_unknown_product_spec_is_unresolved_even_when_its_head_word_is_unknown() -> None:
    cat = _catalog()
    assert v2._unresolved_named_entity("What is the price of the Warfarin 5 mg tablet?", cat)


def test_spec_phrase_match_exact_numbers_fuzzy_words_prefix_units() -> None:
    m = v2.spec_phrase_match
    assert m("virginia can 150", "virginia can 150 g")
    assert m("virginia can 150 g", "virginia can 150 g")
    assert m("coke bottle 1 5 liter", "coke bottle 1 5 l")
    assert m("virgnia can 150 g", "virginia can 150 g")  # typo
    assert not m("marby slice 100 g", "marby slice 200 g")  # numbers must be exact
    assert not m("marby slice 100 g", "marby pack 100 g")
    assert not m("ibuprofen 600 mg", "ibuprofen 400 mg tablets")
    assert m("ibuprofen 400 mg", "ibuprofen 400 mg tablets")
    assert not m("tide mango 30 ml", "tide original sachet 30 ml pack of ten extra")  # far longer


def test_unit_written_differently_from_the_data_still_resolves() -> None:
    cat = v2.Catalog(
        tables=(),
        file_names=("corpus/Store_Stock.xlsx",),
        vocab_tokens=frozenset({"virginia", "can", "150", "g"}),
        entity_phrases=("Virginia Can 150g",),
        phrase_values=("Virginia Can 150g",),
    )
    assert not v2._unresolved_named_entity("How many Virginia Can 150 are in stock?", cat)
    assert not v2._unresolved_named_entity("How many Virginia Can 150 g are in stock?", cat)
    assert v2._unresolved_named_entity("How many Virginia Can 250 g are in stock?", cat)
    # a year after a capitalised word is not a product spec
    assert not v2._unresolved_named_entity("What expires in December 2026?", cat)
