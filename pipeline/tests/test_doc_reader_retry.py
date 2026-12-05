"""DOC_READER_RETRY: one more reader attempt after a request failure or a non-JSON reply."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline.doc_reader import read_documents

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
FILE = "gsa/fy2026_per_diem.md"
OK = json.dumps(
    {
        "status": "answer",
        "answer": "342 dollars",
        "quote": "New York City; $342 per night",
        "file": FILE,
    }
)


async def _context(_q: str) -> list[dict[str, Any]]:
    return [
        {
            "source": FILE,
            "id": f"{FILE}#whole",
            "section": "",
            "page": None,
            "file_date": "2025-10-01",
            "text": "City; Lodging\nNew York City; $342 per night",
            "score": 0.0,
            "coverage": 0.0,
            "part": "whole",
        }
    ]


def _flaky(replies: list[Any]) -> Any:
    calls = {"n": 0}

    async def request(*_a: Any, **_k: Any) -> str:
        r = replies[min(calls["n"], len(replies) - 1)]
        calls["n"] += 1
        if isinstance(r, Exception):
            raise r
        return r

    request.calls = calls  # type: ignore[attr-defined]
    return request


async def _go(request: Any) -> Any:
    return await read_documents(
        "What is the New York per diem?",
        context=_context,
        request=request,
        file_names=[FILE],
        card=None,
        now=NOW,
        budget_s=15.0,
    )


@pytest.mark.asyncio
async def test_flag_off_single_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOC_READER_RETRY", raising=False)
    req = _flaky([RuntimeError("boom"), OK])
    res = await _go(req)
    assert res.status == "error"
    assert req.calls["n"] == 1


@pytest.mark.asyncio
async def test_flag_on_retries_once_after_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_READER_RETRY", "1")
    req = _flaky([RuntimeError("boom"), OK])
    res = await _go(req)
    assert res.status != "error"
    assert req.calls["n"] == 2


@pytest.mark.asyncio
async def test_flag_on_gives_up_after_two_bad_replies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_READER_RETRY", "1")
    req = _flaky(["{not json", "still {not json"])
    res = await _go(req)
    assert res.status == "error"
    assert req.calls["n"] == 2


def test_spreadsheet_citation_year_ignores_future_cell_dates() -> None:
    from voice_pipeline.doc_reader import _label_year

    sheet = {"kind": "xlsx", "title": "Store Inventory", "date_max": "2028-01-11"}
    assert _label_year(sheet, "me4/Store_Inventory.xlsx") is None
    named = {"kind": "xlsx", "title": "Store Inventory 2026", "date_max": "2028-01-11"}
    assert _label_year(named, "me4/Store_Inventory.xlsx") == "2026"
    doc = {"kind": "pdf", "title": "Annual report", "date_max": "2025-06-30"}
    assert _label_year(doc, "me4/report.pdf") == "2025"


def test_boilerplate_card_titles_fall_back_to_the_file_stem() -> None:
    from voice_pipeline.doc_route import spoken_source_label

    stem = "me4/BS_Applied_Intelligence_Curriculum.pdf"
    assert (
        spoken_source_label(stem, title="Effective AY 2027-2028", kind="pdf")
        == "the BS Applied Intelligence Curriculum report"
    )
    flow = "me4/Course_Flowchart.pdf"
    assert (
        spoken_source_label(flow, title="FIRST YEAR - FIRST SEMESTER 20 UNITS", kind="pdf")
        == "the Course Flowchart report"
    )
    assert (
        spoken_source_label("a/x.pdf", title="Annual Water Quality Report", kind="pdf")
        == "the Annual Water Quality Report report"
    )


def test_slide_and_page_titles_fall_back_to_the_file_stem() -> None:
    from voice_pipeline.doc_route import spoken_source_label

    stem = "me4/UPD_Graduate_Programs_in_AI.pdf"
    for title in ("Slide 1", "Slide 12", "Page 3", "Table 2", "Figure 4"):
        assert (
            spoken_source_label(stem, title=title, kind="pdf")
            == "the UPD Graduate Programs in AI report"
        ), title
    # a real title that merely contains such a word is kept
    assert (
        spoken_source_label(stem, title="Tablet Safety Report", kind="pdf")
        == "the Tablet Safety Report report"
    )


def test_quote_with_ellipsis_is_grounded_when_each_segment_is_verbatim_and_in_order() -> None:
    from voice_pipeline.doc_reader import _ellipsis_segments_in_order, _normalize_quote

    text = _normalize_quote(
        "Cross-file conflict on manager for San Juan Corner (2 differing fields; record "
        "mismatch): 7-11 Branch Directory says Glenn Borja, 7-11 Store says Maria Santos"
    )
    ok = _normalize_quote(
        "Cross-file conflict on manager for San Juan Corner... "
        "7-11 Branch Directory says Glenn Borja, 7-11 Store says Maria Santos"
    )
    assert _ellipsis_segments_in_order(ok, text)
    # segments out of order, missing, too short, or no ellipsis at all: not grounded
    swapped = _normalize_quote("7-11 Store says Maria Santos ... Cross-file conflict on manager")
    assert not _ellipsis_segments_in_order(swapped, text)
    invented = _normalize_quote(
        "Cross-file conflict on manager for San Juan Corner... says Bob Jones"
    )
    assert not _ellipsis_segments_in_order(invented, text)
    short = _normalize_quote("Cross-file conflict on manager for San Juan Corner ... says")
    assert not _ellipsis_segments_in_order(short, text)
    assert not _ellipsis_segments_in_order(text, text)
