"""Ticket 412: offline tests for format-tolerant quote guard, wider web intent,
web-only fallback, and doc_loop web composition."""

from __future__ import annotations

import asyncio
import json
import socket
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline import doc_loop as dl
from voice_pipeline.ask_documents import DocResult
from voice_pipeline.doc_reader import (
    doc_docweb_enabled,
    doc_quote_norm_enabled,
    finalize_multifile_answer,
    multifile_guard,
    read_documents,
)
from voice_pipeline.intent_parser import parse_intent

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE_INV = "catalog/inventory.xlsx"
FILE_POLICY = "policies/handbook.txt"
INV_TEXT = (
    "SKU | Product | Price | Updated\n"
    "SE7-BESO-0001 | Alaska 500ml | 1555.5 | 2026-12-04\n"
    "SE7-BESO-0002 | Bear 250ml | 200 | 2026-12-01\n"
    "SE7-BESO-0003 | Cedar 1L | 1000 | 2026-11-30"
)
POLICY_TEXT = "Handbook. Standard shipping takes 3 business days. AI 301 covers linear models."

PURE_LOCAL_QUESTIONS: list[str] = [
    "Who built the harbor buoy in 2024?",
    "What was the buoy builder in 2024 and the alpha sensor reading on 2 May 2025?",
    "Which is older, Dragan Vujkovic or Ivan Petrov?",
    "How does the 2026 film compare with the 2006 film?",
    "Compare the North depot policy with the South depot policy.",
    "What is the phone number of the night dispatcher?",
    "What is the reorder point for item SKU-1042?",
    "Across the logged days, what was the average water temperature?",
    "What is the total revenue in the Q3 summary?",
    "How many days are there between 2 May 2025 and 15 June 2025?",
    "Who is the manager of the billing department?",
    "What are the prerequisites for CS 301?",
    "How many items are listed in the safety manual?",
    "How many different products does Oakridge Market carry?",
    "What was the shipping fee in the revised travel policy?",
]

DOC_WEB_QUESTIONS: list[str] = [
    "What courses at other universities are analogous to CS 301?",
    "What is an equivalent course at another institution for ENG 204?",
    "What is the current market price of Arabica coffee beans?",
    "What is the latest retail price for this barcode scanner?",
    "What is the manufacturer SRP for model XR-400?",
    "What is today's inflation rate compared with our annual price increase?",
    "How does our delivery turnaround compare with industry benchmarks?",
    "What is the national benchmark for employee turnover in this sector?",
    "How do our team spans compare with Gallup norms?",
    "Are our warehouse wages competitive as of now?",
    "What is the inflation rate this year versus our contract escalation?",
    "Compare our shipping policy with Acme Logistics's public policy.",
    "Is our server building taller than the Eiffel Tower?",
    "Who built the buoy, and what company makes the sensor in that report?",
]


@pytest.fixture(autouse=True)
def _no_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect

    def _boom(self: Any, *_a: Any, **_k: Any) -> None:
        if getattr(self, "family", None) == socket.AF_UNIX:
            return real_connect(self, *_a, **_k)
        raise AssertionError("ticket 412 tests must run completely offline")

    monkeypatch.setattr(socket.socket, "connect", _boom)


def _ctx(passages: Sequence[Mapping[str, Any]] | None = None) -> Any:
    items = (
        [dict(p) for p in passages]
        if passages is not None
        else [
            {
                "source": FILE_INV,
                "id": f"{FILE_INV}#whole",
                "section": "",
                "page": None,
                "file_date": "2026-12-04",
                "text": INV_TEXT,
                "score": 0.0,
                "coverage": 0.0,
                "part": "whole",
            }
        ]
    )

    async def context(_q: str) -> list[dict[str, Any]]:
        return [dict(p) for p in items]

    return context


def _scripted_request(replies: Sequence[str]) -> Any:
    idx = {"n": 0}
    calls: list[dict[str, Any]] = []

    async def request(system: str, content: str, schema: Any = None, **kwargs: Any) -> str:
        calls.append({"system": system, "content": content, "schema": schema, **kwargs})
        r = replies[min(idx["n"], len(replies) - 1)]
        idx["n"] += 1
        return r

    request.calls = calls  # type: ignore[attr-defined]
    return request


def _fake_web(result: str | Exception | None) -> Any:
    calls: list[str] = []

    async def web(q: str) -> str | None:
        calls.append(q)
        if isinstance(result, Exception):
            raise result
        return result

    web.calls = calls  # type: ignore[attr-defined]
    return web


def test_flags_off_match_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)
    monkeypatch.delenv("DOC_DOCWEB", raising=False)
    assert doc_quote_norm_enabled() is False
    assert doc_docweb_enabled() is False
    for val in ("0", "off", "false", "", "2"):
        monkeypatch.setenv("DOC_QUOTE_NORM", val)
        assert doc_quote_norm_enabled() is False
    for val in ("1", "true", "TRUE", "on", "yes"):
        monkeypatch.setenv("DOC_QUOTE_NORM", val)
        assert doc_quote_norm_enabled() is True
    monkeypatch.delenv("DOC_QUOTE_NORM", raising=False)

    # Quote normalization off: spreadsheet formatting mismatch is rejected as before.
    trace_off: dict[str, Any] = {}
    veto, _ = multifile_guard(
        "What is the price of Alaska 500ml?",
        "1,555.50",
        [(FILE_INV, "| SE7-BESO-0001 | Alaska 500ml | 1,555.50 |")],
        None,
        {FILE_INV: INV_TEXT},
        file_names=[FILE_INV],
        trace=trace_off,
    )
    assert veto == "quote_not_verbatim"
    assert trace_off == {}

    # Intent parser off vs "0": identical baseline output.
    baseline = [parse_intent(q, [FILE_INV, FILE_POLICY]) for q in DOC_WEB_QUESTIONS]
    monkeypatch.setenv("DOC_DOCWEB", "0")
    with_zero = [parse_intent(q, [FILE_INV, FILE_POLICY]) for q in DOC_WEB_QUESTIONS]
    assert with_zero == baseline

    # Web-only fallback off: no web call on local miss.
    web_off = _fake_web("Should not run.")
    miss_reply = json.dumps({"status": "none", "answer": None, "file": None, "quote": None})
    res_off = asyncio.run(
        read_documents(
            "What courses at other universities are analogous to AI 301?",
            context=_ctx(),
            request=_scripted_request([miss_reply]),
            web=web_off,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert res_off.status == "none"
    assert web_off.calls == []


def test_quote_normalizer_passes_and_rejects_correctly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_QUOTE_NORM", "1")
    files_text = {FILE_INV: INV_TEXT}
    file_names = [FILE_INV]

    # Pipes, padding, thousands separator, trailing decimal zero.
    trace1: dict[str, Any] = {}
    veto1, ans1 = multifile_guard(
        "Price of Alaska 500ml?",
        "1555.5",
        [(FILE_INV, "| SE7-BESO-0001 | Alaska 500ml | 1,555.50 |")],
        None,
        files_text,
        file_names=file_names,
        trace=trace1,
    )
    assert veto1 is None
    assert ans1 == "1555.5"
    assert trace1["quote_norm_used"] is True

    # Trailing .00 vs integer + thousands separator.
    veto_int, _ = multifile_guard(
        "Price of Cedar 1L?",
        "1000",
        [(FILE_INV, "| SE7-BESO-0003 | Cedar 1L | 1,000.00 |")],
        None,
        files_text,
        file_names=file_names,
    )
    assert veto_int is None

    # ISO timestamp 2026-12-04 00:00:00 vs 2026-12-04.
    trace_dt: dict[str, Any] = {}
    veto_dt, _ = multifile_guard(
        "Updated date?",
        "2026-12-04",
        [(FILE_INV, "SE7-BESO-0001 | Alaska 500ml | 1555.5 | 2026-12-04 00:00:00")],
        None,
        files_text,
        file_names=file_names,
        trace=trace_dt,
    )
    assert veto_dt is None
    assert trace_dt["quote_norm_used"] is True

    # Case, whitespace, and Unicode dash differences pass.
    veto_dash, _ = multifile_guard(
        "Code?",
        "SE7-BESO-0001",
        [(FILE_INV, "se7\u2013beso\u22120001  |  alaska   500ml | 1555.5")],
        None,
        files_text,
        file_names=file_names,
    )
    assert veto_dash is None

    # Changed digit fails.
    veto_digit, _ = multifile_guard(
        "Price?",
        "1555.51",
        [(FILE_INV, "| SE7-BESO-0001 | Alaska 500ml | 1,555.51 |")],
        None,
        files_text,
        file_names=file_names,
    )
    assert veto_digit == "quote_not_verbatim"

    # Dropped word fails (not contiguous).
    veto_drop, _ = multifile_guard(
        "Price?",
        "1555.5",
        [(FILE_INV, "| SE7-BESO-0001 | 500ml | 1,555.50 |")],
        None,
        files_text,
        file_names=file_names,
    )
    assert veto_drop == "quote_not_verbatim"

    # Words from different rows fail.
    veto_cross, _ = multifile_guard(
        "Products?",
        "Alaska and Bear",
        [(FILE_INV, "SE7-BESO-0001 | Bear 250ml | 200")],
        None,
        files_text,
        file_names=file_names,
    )
    assert veto_cross == "quote_not_verbatim"

    # Invented quote still fails.
    veto_fake, _ = multifile_guard(
        "Price?",
        "999",
        [(FILE_INV, "SE7-BESO-9999 | Fabricated Item | 999.00")],
        None,
        files_text,
        file_names=file_names,
    )
    assert veto_fake == "quote_not_verbatim"


def test_quote_normalizer_unblocks_multifile_docweb_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_QUOTE_NORM", "1")
    monkeypatch.setenv("DOC_DOCWEB", "1")
    reply = json.dumps(
        {
            "status": "web",
            "answer": "Our Alaska 500ml price is 1555.5.",
            "quotes": [
                {
                    "file": FILE_INV,
                    "quote": "| SE7-BESO-0001 | Alaska 500ml | 1,555.50 |",
                }
            ],
            "web_question": "What is the current retail price of Alaska 500ml?",
        }
    )
    web = _fake_web("Retail SRP is 1620.")
    res = asyncio.run(
        read_documents(
            "How does our Alaska 500ml price compare with current retail price?",
            context=_ctx(),
            request=_scripted_request([reply]),
            web=web,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=15.0,
            multifile=True,
        )
    )
    assert res.status == "accepted"
    assert len(web.calls) == 1
    assert res.spoken is not None
    assert "From your files" in res.spoken
    assert "On the web" in res.spoken


@pytest.mark.parametrize("question", PURE_LOCAL_QUESTIONS)
def test_needs_web_pure_local_stays_false(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    parsed = parse_intent(question, [FILE_INV, FILE_POLICY])
    assert parsed["needs_web"] is False, question


@pytest.mark.parametrize("question", DOC_WEB_QUESTIONS)
def test_needs_web_doc_plus_web_cues_fire(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    parsed = parse_intent(question, [FILE_INV, FILE_POLICY])
    assert parsed["needs_web"] is True, question


def test_docweb_explicit_file_scope_stays_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    for question in (
        "What value is listed in the Inventory sheet, and what date window does the sheet cover?",
        "What is the date window according to its Categories sheet, and what is the report date?",
        "Using what we have on file, what is the latest order date and what is the prior date?",
    ):
        parsed = parse_intent(question, [FILE_INV])
        assert parsed["needs_web"] is False, question


def test_docweb_external_program_fit_reaches_web(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    fit_question = (
        "Will graduates of the BS Applied Intelligence curriculum thrive in UP Diliman's "
        "MEng AI program?"
    )
    parsed = parse_intent(fit_question, ["programs/BS_Applied_Intelligence_Curriculum.pdf"])
    assert parsed["kind"] == "doc_plus_web"
    assert parsed["needs_web"] is True
    question = fit_question
    web = _fake_web("Stanford CS 229 covers machine learning foundations.")
    reply = json.dumps(
        {
            "status": "web",
            "answer": "AI 301 covers linear models.",
            "file": FILE_POLICY,
            "quote": "AI 301 covers linear models.",
            "web_question": "What does UP Diliman's MEng AI program require?",
        }
    )
    local_passage = {
        "source": FILE_POLICY,
        "id": f"{FILE_POLICY}#whole",
        "section": "",
        "page": None,
        "file_date": "2026-12-04",
        "text": POLICY_TEXT,
        "score": 0.0,
        "coverage": 0.0,
        "part": "whole",
    }
    result = asyncio.run(
        read_documents(
            question,
            context=_ctx([local_passage]),
            request=_scripted_request([reply]),
            web=web,
            file_names=["programs/BS_Applied_Intelligence_Curriculum.pdf", FILE_POLICY],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert result.status == "accepted"
    assert web.calls == [
        "What does UP Diliman's MEng AI program require?\n"
        "Document finding: AI 301 covers linear models."
    ]


def test_docweb_program_fit_requires_an_outside_institution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    files = ["programs/AI_301_curriculum.pdf", "references/Stanford_CS_229.pdf"]
    for question in (
        "Is AI 301 ready for AI 302?",
        "Is AI 301 ready for Stanford CS 229?",
    ):
        assert parse_intent(question, files)["needs_web"] is False


def test_docweb_external_failure_keeps_local_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    from voice_pipeline.doc_reader import attach_web_half

    local = DocResult(
        "accepted",
        answer="AI 301 covers linear models.",
        spoken="AI 301 covers linear models.",
        file=FILE_POLICY,
        quotes=["AI 301 covers linear models."],
        sources=[FILE_POLICY],
        quote_found=True,
        quote_files=[FILE_POLICY],
    )
    failed = _fake_web(RuntimeError("offline"))
    result = asyncio.run(
        attach_web_half(
            local, web=failed, web_q="Stanford CS 229", budget_s=15.0, started=time.monotonic()
        )
    )
    assert result.status == "accepted"
    assert result.answer == local.answer
    assert result.sources == [FILE_POLICY]
    assert result.web_text is None
    assert "AI 301 covers linear models." in (result.spoken or "")
    assert len(failed.calls) == 1


@pytest.mark.parametrize("enabled,verified", [(True, True), (True, False), (False, True)])
def test_web_answer_adds_only_verified_metric_details(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, verified: bool
) -> None:
    from voice_pipeline import doc_analyze_v2

    monkeypatch.setenv("DOC_DOCWEB", "1")
    local = "Standard shipping takes 3 business days."
    measure = "Typical shipping on file takes 3 days."
    monkeypatch.setattr(
        doc_analyze_v2,
        "analyze",
        lambda *_a, **_kw: DocResult(
            "accepted",
            analysis_verified=verified,
            analysis_sections=[measure],
            sources=[FILE_POLICY],
        ),
    )
    web = _fake_web("The industry benchmark is four business days.")
    request = _scripted_request(
        [json.dumps({"status": "answer", "answer": local, "file": FILE_POLICY, "quote": local})]
    )
    result = asyncio.run(
        read_documents(
            "How does our shipping turnaround compare with industry benchmarks?",
            context=_ctx([{"source": FILE_POLICY, "text": POLICY_TEXT}]),
            request=request,
            web=web,
            file_names=[FILE_POLICY],
            now=NOW,
            doc_analyze_v2=True,
            metric_details=enabled,
        )
    )
    assert result.status == "accepted"
    assert result.answer == local and "four business days" in (result.spoken or "")
    assert result.analysis_sections == ([measure] if enabled and verified else [])
    assert result.analysis_verified is False
    assert len(request.calls) == len(web.calls) == 1


def test_metric_details_recovers_the_primary_org_chart(monkeypatch: pytest.MonkeyPatch) -> None:
    from voice_pipeline import doc_analyze_v2

    monkeypatch.setenv("DOC_DOCWEB", "1")
    chart = "people/Harbor_Org_Chart.pdf"
    insight = "The leadership hierarchy has four layers."
    queries: list[str] = []

    async def context(query: str) -> list[dict[str, Any]]:
        queries.append(query)
        source = chart if query == "Harbor Org Chart" else FILE_POLICY
        return [{"source": source, "text": insight}]

    def analyze(_question: str, *, passages: Sequence[Mapping[str, Any]], **_kw: Any) -> Any:
        if passages[0]["source"] != chart:
            return None
        return DocResult(
            "accepted",
            analysis_verified=True,
            analysis_sections=["Harbor Org Chart: four hierarchy layers."],
            sources=[chart],
        )

    monkeypatch.setattr(doc_analyze_v2, "analyze", analyze)
    question = "How deep is our leadership structure compared with management span norms?"
    request = _scripted_request(
        [json.dumps({"status": "answer", "answer": insight, "file": FILE_POLICY, "quote": insight})]
    )
    result = asyncio.run(
        read_documents(
            question,
            context=context,
            request=request,
            web=_fake_web("Typical spans depend on role complexity."),
            file_names=[FILE_POLICY, chart],
            now=NOW,
            doc_analyze_v2=True,
            metric_details=True,
        )
    )
    assert queries == [question, "Harbor Org Chart"]
    assert result.analysis_sections == ["Harbor Org Chart: four hierarchy layers."]
    assert result.sources == [FILE_POLICY, chart]
    assert len(request.calls) == 1


def test_web_only_fallback_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    q_web = "What courses at other universities are analogous to AI 301?"
    miss_reply = json.dumps({"status": "none", "answer": None, "file": None, "quote": None})

    # No local half + needs_web -> honest "files do not cover it" line + On the web, ...
    web_ok = _fake_web("Stanford CS 229 and MIT 6.036 cover similar introductory ML material.")
    res_ok = asyncio.run(
        read_documents(
            q_web,
            context=_ctx(
                [
                    {
                        "source": FILE_POLICY,
                        "id": f"{FILE_POLICY}#whole",
                        "section": "",
                        "page": None,
                        "file_date": "2026-12-04",
                        "text": POLICY_TEXT,
                        "score": 0.0,
                        "coverage": 0.0,
                        "part": "whole",
                    }
                ]
            ),
            request=_scripted_request([miss_reply]),
            web=web_ok,
            file_names=[FILE_POLICY],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert res_ok.status == "accepted"
    assert web_ok.calls == [q_web]
    assert res_ok.spoken is not None
    assert res_ok.spoken.startswith("Your files do not cover that.")
    assert "On the web, " in res_ok.spoken

    # Web None / raises / hedged -> honest miss ("none"), no exception.
    for outcome in (
        None,
        "",
        RuntimeError("web offline"),
        "I couldn't confirm that with a search, so I won't guess.",
    ):
        web_fail = _fake_web(outcome)
        res_fail = asyncio.run(
            read_documents(
                q_web,
                context=_ctx([]),
                request=_scripted_request([miss_reply]),
                web=web_fail,
                file_names=[FILE_POLICY],
                now=NOW,
                budget_s=15.0,
            )
        )
        assert res_fail.status == "none"
        assert len(web_fail.calls) == 1

    # needs_web False -> fake web callable is never called.
    web_local = _fake_web("Should never be called.")
    res_local = asyncio.run(
        read_documents(
            "What is the phone number of the night dispatcher?",
            context=_ctx(),
            request=_scripted_request([miss_reply]),
            web=web_local,
            file_names=[FILE_INV],
            now=NOW,
            budget_s=15.0,
        )
    )
    assert res_local.status == "none"
    assert web_local.calls == []


def test_doc_loop_cascade_web_composition(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    monkeypatch.setenv("DOC_QUOTE_NORM", "1")
    q_loop_web = "How does our Alaska 500ml price compare with industry benchmarks?"
    assert parse_intent(q_loop_web, [FILE_INV, FILE_POLICY])["kind"] == "doc_plus_web"

    async def _search(_q: str) -> list[str]:
        return [FILE_INV]

    async def _read(_f: str, _q: str) -> list[dict[str, Any]]:
        return []

    loop_reply_ok = json.dumps(
        {
            "status": "web",
            "answer": "Alaska 500ml is priced at 1555.5.",
            "quotes": [
                {
                    "file": FILE_INV,
                    "quote": "| SE7-BESO-0001 | Alaska 500ml | 1,555.50 |",
                }
            ],
            "web_question": "What is the industry benchmark price for 500ml dairy cans?",
        }
    )
    step0_local = DocResult("none", sources=[FILE_INV], calls=1)

    # Web succeeds: same provenance wording as step 0 ("From your files, ... On the web, ...").
    web_ok = _fake_web("Industry average is 1600.")
    res_ok, trace_ok = asyncio.run(
        dl.cascade(
            q_loop_web,
            step0_local,
            context=_ctx(),
            request=_scripted_request([loop_reply_ok]),
            search_files=_search,
            read_segments=_read,
            file_names=[FILE_INV, FILE_POLICY],
            now=NOW,
            budget_s=15.0,
            elapsed_s=0.1,
            web=web_ok,
        )
    )
    assert res_ok.status == "accepted"
    assert trace_ok["loop_entered"] is True
    assert trace_ok["stop_reason"] == "verified"
    assert trace_ok["quote_norm_used"] is True
    assert web_ok.calls == [
        "What is the industry benchmark price for 500ml dairy cans?\n"
        "Document finding: Alaska 500ml is priced at 1555.5."
    ]
    assert res_ok.spoken is not None
    assert res_ok.spoken.startswith("From your files, ")
    assert "On the web, Industry average is 1600." in res_ok.spoken

    # Web failure keeps the local half with the exact step-0 hedge.
    for outcome in (None, RuntimeError("timeout"), "I couldn't confirm that."):
        web_fail = _fake_web(outcome)
        res_fail, trace_fail = asyncio.run(
            dl.cascade(
                q_loop_web,
                step0_local,
                context=_ctx(),
                request=_scripted_request([loop_reply_ok]),
                search_files=_search,
                read_segments=_read,
                file_names=[FILE_INV, FILE_POLICY],
                now=NOW,
                budget_s=15.0,
                elapsed_s=0.1,
                web=web_fail,
            )
        )
        assert res_fail.status == "accepted"
        assert res_fail.web_text is None
        assert trace_fail["stop_reason"] == "verified"
        assert res_fail.spoken is not None
        assert "From your files" in res_fail.spoken
        assert "couldn't confirm the rest on the web" in res_fail.spoken.lower()

    # Pure-local loop question never calls web even when web callable is provided.
    q_two = "What was the buoy builder in 2024 and the alpha sensor reading on 2 May 2025?"
    local_reply = json.dumps(
        {
            "status": "answer",
            "answer": "Alaska 500ml is 1555.5 and Bear 250ml is 200.",
            "quotes": [
                {"file": FILE_INV, "quote": "SE7-BESO-0001 | Alaska 500ml | 1555.5"},
                {"file": FILE_INV, "quote": "SE7-BESO-0002 | Bear 250ml | 200"},
            ],
        }
    )
    web_never = _fake_web("Should never be called.")
    res_pure, trace_pure = asyncio.run(
        dl.cascade(
            q_two,
            step0_local,
            context=_ctx(),
            request=_scripted_request([local_reply]),
            search_files=_search,
            read_segments=_read,
            file_names=[FILE_INV, FILE_POLICY],
            now=NOW,
            budget_s=15.0,
            elapsed_s=0.1,
            web=web_never,
        )
    )
    assert res_pure.status == "accepted"
    assert trace_pure["stop_reason"] == "verified"
    assert web_never.calls == []


def test_finalize_multifile_answer_forwards_quote_norm_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOC_QUOTE_NORM", "1")
    trace: dict[str, Any] = {}
    reply = {
        "status": "answer",
        "answer": "Alaska 500ml costs 1555.5.",
        "quotes": [{"file": FILE_INV, "quote": "| SE7-BESO-0001 | Alaska 500ml | 1,555.50 |"}],
    }
    res = finalize_multifile_answer(
        reply,
        "What does Alaska 500ml cost?",
        {FILE_INV: INV_TEXT},
        file_names=[FILE_INV],
        card=None,
        now=NOW,
        sources=[FILE_INV],
        calls=1,
        trace=trace,
    )
    assert res.status == "accepted"
    assert trace == {"quote_norm_used": True}


def test_leading_compare_with_external_named_entity_needs_web(monkeypatch) -> None:
    monkeypatch.setenv("DOC_DOCWEB", "1")
    from voice_pipeline import intent_parser as ip

    files = ["me4/x.pdf"]
    ext = "Compare this BS Applied Intelligence curriculum with UP Diliman's AI program curriculum"
    assert ip.parse_intent(ext, files).get("needs_web") is True
    assert ip.parse_intent("Compare this curriculum with Stanford's CS curriculum", files)[
        "needs_web"
    ]
    for local in (
        "Compare this inventory with last month's inventory",
        "Compare this curriculum with our other curriculum",
        "Compare this report with the other report",
    ):
        assert ip.parse_intent(local, files).get("needs_web") is False
