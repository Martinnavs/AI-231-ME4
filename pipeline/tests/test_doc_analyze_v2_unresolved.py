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
