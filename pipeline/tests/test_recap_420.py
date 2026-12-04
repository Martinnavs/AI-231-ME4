"""Offline unit tests for ticket 420 ``voice_pipeline.recap`` (the pure RECAP module)."""

from __future__ import annotations

from voice_pipeline import recap


def test_parse_recap_args_caps_and_defaults() -> None:
    args = {
        "contracts": [
            {"id": f"C{i}", "ask": f"ask {i}", "source": "web", "form": "table"}
            for i in range(1, 12)
        ],
        "assumptions": [{"id": f"A{i}", "text": f"assume {i}"} for i in range(1, 10)],
        "edges": [{"id": f"E{i}", "text": f"edge {i}"} for i in range(1, 10)],
    }
    r = recap.parse_recap_args(args, "question")
    assert len(r.contracts) == recap.MAX_CONTRACTS
    assert len(r.assumptions) == recap.MAX_ASSUMPTIONS
    assert len(r.edges) == recap.MAX_EDGES
    assert r.contracts[0].source == "web"
    assert r.contracts[0].form == "table"
    # a missing proof per contract is auto-added (one per contract)
    assert {p.contract for p in r.proofs} == {c.id for c in r.contracts}


def test_parse_recap_args_unknown_source_and_form_fall_back() -> None:
    r = recap.parse_recap_args(
        {"contracts": [{"id": "C1", "ask": "x", "source": "moon", "form": "poem"}]},
        "q",
    )
    assert r.contracts[0].source == "files"
    assert r.contracts[0].form == "explanation"


def test_parse_recap_args_garbage_falls_back_to_default() -> None:
    for bad in (None, "not json", {"contracts": []}, {"contracts": [{"ask": ""}]}):
        r = recap.parse_recap_args(bad, "what is the total?")
        assert r.auto is True
        assert len(r.contracts) == 1
        assert r.contracts[0].ask == "what is the total?"


def test_default_recap_has_one_contract_and_proof() -> None:
    r = recap.default_recap("how many rows?")
    assert r.auto is True
    assert [c.id for c in r.contracts] == ["C1"]
    assert r.proofs and r.proofs[0].contract == "C1"


def test_render_never_drops_a_contract_under_the_cap() -> None:
    contracts = [
        recap.Contract(id=f"C{i}", ask=f"deliverable number {i}", form="number")
        for i in range(1, recap.MAX_CONTRACTS + 1)
    ]
    r = recap.Recap(contracts=contracts, assumptions=[], edges=[], proofs=[])
    r.evidence = [
        recap.Evidence(call_no=n, tool="sql", text="x" * 500 + f" value {n}") for n in range(1, 20)
    ]
    for c in r.contracts:
        c.status = "met"
        c.attempt_calls = list(range(1, 20))
    out = recap.render(r, cap=recap.RECAP_RENDER_CAP)
    for c in contracts:
        assert c.id in out  # no contract is ever dropped
    assert len(out) <= recap.RECAP_RENDER_CAP


def test_render_includes_status_assumptions_edges_and_evidence_calls() -> None:
    r = recap.Recap(
        contracts=[recap.Contract(id="C1", ask="total", status="met", attempt_calls=[1])],
        assumptions=[recap.Assumption(id="A1", text="units", verified=False)],
        edges=[recap.Edge(id="E1", text="zero stock", fired=True)],
        proofs=[recap.Proof(id="P1", contract="C1", evidence="sql result")],
    )
    r.evidence = [recap.Evidence(call_no=1, tool="sql", text="row_count: 1\n| 136 |")]
    out = recap.render(r)
    assert recap.RECAP_MARKER in out
    assert "C1 [met]" in out
    assert "assumption A1 (unverified)" in out
    assert "edge E1 (FIRED)" in out
    assert "call 1 (sql)" in out


def test_confirm_numbers_present_absent_and_formatted_differently() -> None:
    ev = [recap.Evidence(call_no=1, tool="sql", text="row_count: 1\n| 1,116 |")]
    c = recap.Contract(id="C1", ask="total", attempt_calls=[1])
    assert recap.confirm(c, {"1116"}, ev) is True
    assert recap.confirm(c, {"1,116"}, ev) is True  # formatted differently still confirms
    assert recap.confirm(c, {"999"}, ev) is False
    # a numberless answer needs only the cited call to exist
    assert recap.confirm(c, set(), ev) is True
    # no recorded evidence -> cannot confirm
    assert recap.confirm(recap.Contract(id="C2", ask="x", attempt_calls=[7]), {"1"}, []) is False


def test_can_abstain_table() -> None:
    def _r(status: str, calls: list[int]) -> recap.Recap:
        return recap.Recap(
            contracts=[recap.Contract(id="C1", ask="x", status=status, attempt_calls=calls)],
            assumptions=[],
            edges=[],
            proofs=[],
        )

    assert recap.can_abstain(_r("met", [1])) is True
    assert recap.can_abstain(_r("open", [])) is False
    assert recap.can_abstain(_r("blocked", [1])) is True
    assert recap.can_abstain(_r("blocked", [])) is False  # blocked without an attempt
    mixed = recap.Recap(
        contracts=[
            recap.Contract(id="C1", ask="a", status="met", attempt_calls=[1]),
            recap.Contract(id="C2", ask="b", status="open"),
        ],
        assumptions=[],
        edges=[],
        proofs=[],
    )
    assert recap.can_abstain(mixed) is False


def test_partial_answer_names_found_and_not_found_without_absent_numbers() -> None:
    r = recap.Recap(
        contracts=[
            recap.Contract(id="C1", ask="how many units sold", status="met", attempt_calls=[1]),
            recap.Contract(id="C2", ask="how many 99 units remain", status="open"),
        ],
        assumptions=[],
        edges=[],
        proofs=[],
    )
    r.evidence = [recap.Evidence(call_no=1, tool="sql", text="row_count: 1\n| 6 |")]
    out = recap.partial_answer(r)
    assert "6" in out  # a number from the confirmed evidence
    assert "99" not in out  # a number absent from evidence is never spoken
    assert "I could not confirm" in out


def test_number_helpers() -> None:
    assert recap.numbers_in("1,116 and 1,116.00 and 007") == {"1116", "7"}
    assert recap.strip_citations("total is 136 [1] and 12 [2]") == "total is 136   and 12  "
    assert recap.cited_calls("total is 136 [1] and 12 [2] [1]") == [1, 2]
