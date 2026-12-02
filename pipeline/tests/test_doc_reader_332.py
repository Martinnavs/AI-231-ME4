"""Tests for ticket 332: L1B calc operand guard accepts the injected clock's current year."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_pipeline.doc_reader import l1b_guard, read_documents

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
WADE_FILE = "docs/wade_house.html"
WADE_DOC = "The Alexander Wade House in Morgantown was constructed in 1860."


class _SpyRequest:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def __call__(self, system: str, content: str, schema: Any = None, **kwargs: Any) -> str:
        return self.reply


def _wade_ctx(doc_text: str = WADE_DOC) -> Any:
    async def context(q: str) -> list[dict[str, Any]]:
        return [
            {
                "source": WADE_FILE,
                "id": f"{WADE_FILE}#whole",
                "section": "",
                "page": None,
                "file_date": None,
                "text": doc_text,
                "score": 0.0,
                "coverage": 0.0,
                "part": "whole",
            }
        ]

    return context


def _reply(answer: str, calc: str, quote: str = WADE_DOC) -> str:
    return json.dumps(
        {
            "status": "answer",
            "answer": answer,
            "file": WADE_FILE,
            "quote": quote,
            "calc": calc,
            "pages": [],
        }
    )


@pytest.mark.asyncio
async def test_wade_house_current_year_calc_passes_and_speaks_result() -> None:
    req = _SpyRequest(
        _reply(answer="The Wade house is 166 years old.", calc="2026 - 1860"),
    )
    r = await read_documents(
        "How old is the Wade house?",
        context=_wade_ctx(),
        request=req,
        file_names=[WADE_FILE],
        card=None,
        now=NOW,
    )
    assert r.status == "accepted"
    assert r.rejected is None
    assert r.spoken is not None
    assert "166" in r.spoken


@pytest.mark.asyncio
async def test_absent_operand_with_current_year_still_vetoes() -> None:
    req = _SpyRequest(
        _reply(answer="The Wade house is 165 years old.", calc="2026 - 1861"),
    )
    r = await read_documents(
        "How old is the Wade house?",
        context=_wade_ctx(),
        request=req,
        file_names=[WADE_FILE],
        card=None,
        now=NOW,
    )
    assert r.status == "none"
    assert r.rejected == {"check": "calc_operand_absent"}


@pytest.mark.asyncio
async def test_stale_year_2025_with_now_2026_vetoes_unless_in_doc() -> None:
    req = _SpyRequest(
        _reply(answer="The Wade house is 165 years old.", calc="2025 - 1860"),
    )
    r_absent = await read_documents(
        "How old is the Wade house?",
        context=_wade_ctx(),
        request=req,
        file_names=[WADE_FILE],
        card=None,
        now=NOW,
    )
    assert r_absent.status == "none"
    assert r_absent.rejected == {"check": "calc_operand_absent"}

    doc_with_2025 = f"{WADE_DOC} Inspected in 2025."
    req_present = _SpyRequest(
        _reply(
            answer="The Wade house was 165 years old in 2025.",
            calc="2025 - 1860",
            quote=doc_with_2025,
        ),
    )
    r_present = await read_documents(
        "How old was the Wade house in 2025?",
        context=_wade_ctx(doc_with_2025),
        request=req_present,
        file_names=[WADE_FILE],
        card=None,
        now=NOW,
    )
    assert r_present.status == "accepted"
    assert r_present.spoken is not None
    assert "165" in r_present.spoken


@pytest.mark.asyncio
async def test_corrected_number_substitution_still_works_with_current_year() -> None:
    req = _SpyRequest(
        _reply(answer="The Wade house is 150 years old.", calc="2026 - 1860"),
    )
    r = await read_documents(
        "How old is the Wade house?",
        context=_wade_ctx(),
        request=req,
        file_names=[WADE_FILE],
        card=None,
        now=NOW,
    )
    assert r.status == "accepted"
    assert r.spoken is not None
    assert "166" in r.spoken
    assert "150" not in r.spoken


def test_date_difference_month_and_day_operands_and_now_none_legacy_guard() -> None:
    may_15 = datetime(2026, 5, 15, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
    doc = "Founded on 1860-03-04."
    veto, corrected = l1b_guard(
        "How many years since founding?",
        "It has been 166.166667 years.",
        doc,
        "(2026 - 1860) + (5 - 3) / 12",
        doc,
        now=may_15,
    )
    assert veto is None
    assert "166" in corrected

    # Non-date-difference calc with an invented day-like number still vetoes.
    veto_non_date, _ = l1b_guard(
        "What is the ratio?",
        "The ratio is 1.5.",
        doc,
        "15 / 10",
        doc,
        now=may_15,
    )
    assert veto_non_date == "calc_operand_absent"

    # Without now (direct/legacy caller), 2026 is not exempt.
    veto_no_now, _ = l1b_guard(
        "How old is the Wade house?",
        "The Wade house is 166 years old.",
        WADE_DOC,
        "2026 - 1860",
        WADE_DOC,
    )
    assert veto_no_now == "calc_operand_absent"
