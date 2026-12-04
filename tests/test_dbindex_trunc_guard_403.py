"""Ticket 403: DbIndex._windowed_file truncation metadata and partial-view guard."""

from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from voice_agent.rag.dbindex import DbIndex
from voice_agent.rag.ingest import ingest

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))
PARTIAL_RE = re.compile(
    r"^\[PARTIAL VIEW: first (\d+) of (\d+) characters; "
    r"counts or totals computed from this view are NOT reliable\]\n"
)


def _vp_or_skip() -> None:
    """Real voice_pipeline imports only in the pipeline venv (ticket 379)."""
    pipe_src = str(REPO / "pipeline" / "src")
    if pipe_src not in sys.path:
        sys.path.insert(0, pipe_src)
    pytest.importorskip(
        "voice_pipeline.doc_reader",
        exc_type=ImportError,
        reason="real voice_pipeline only imports in the pipeline venv (ticket 379)",
    )


def _build(tmp_path: Path) -> DbIndex:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    with (corpus / "big_catalog.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["SKU", "Product Name", "Category", "Price", "Notes"])
        for i in range(600):
            name = "Hallmark Mug 1pc" if i == 333 else f"Widget model {i}"
            w.writerow([f"SKU-{i:05d}", name, "Misc", "12.50", "x" * 150])
    (corpus / "small_note.md").write_text("A short note about unrelated gardening tools.\n")
    db = tmp_path / "idx.db"
    ingest(corpus, db, workers=0)
    return DbIndex(db, raw_root=corpus)


def test_pageless_file_larger_than_window_marks_truncated_when_enabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idx = _build(tmp_path)
    try:
        monkeypatch.setenv("DOC_TRUNC_GUARD", "1")
        passages = idx.doc_context("price of the Hallmark mug", whole_max_chars=20_000)
        assert passages
        p = passages[0]
        assert p["source"].endswith("big_catalog.csv")
        assert p["part"] == "window"
        assert p.get("truncated") is True
        m = PARTIAL_RE.match(p["text"])
        assert m is not None, f"missing partial-view header in {p['text'][:120]!r}"
        shown_chars, total_chars = int(m.group(1)), int(m.group(2))
        assert 0 < shown_chars < total_chars
        assert "Hallmark Mug 1pc" in p["text"]
    finally:
        idx.close()


def test_file_that_fits_is_unchanged_byte_for_byte(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idx = _build(tmp_path)
    try:
        monkeypatch.delenv("DOC_TRUNC_GUARD", raising=False)
        off_passages = idx.doc_context("gardening tools note")
        monkeypatch.setenv("DOC_TRUNC_GUARD", "1")
        on_passages = idx.doc_context("gardening tools note")
        assert on_passages == off_passages
        assert on_passages[0]["part"] == "whole"
        assert "truncated" not in on_passages[0]
        assert "[PARTIAL VIEW:" not in on_passages[0]["text"]
    finally:
        idx.close()


def test_pageless_window_flag_off_is_identical_to_baseline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idx = _build(tmp_path)
    try:
        monkeypatch.delenv("DOC_TRUNC_GUARD", raising=False)
        unset_passages = idx.doc_context("price of the Hallmark mug", whole_max_chars=20_000)
        monkeypatch.setenv("DOC_TRUNC_GUARD", "0")
        zero_passages = idx.doc_context("price of the Hallmark mug", whole_max_chars=20_000)
        assert zero_passages == unset_passages
        assert "truncated" not in zero_passages[0]
        assert "[PARTIAL VIEW:" not in zero_passages[0]["text"]
    finally:
        idx.close()


async def test_dbindex_truncated_view_blocks_counts_and_allows_lookup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _vp_or_skip()
    from voice_pipeline.doc_reader import read_documents

    idx = _build(tmp_path)
    try:
        monkeypatch.setenv("DOC_TRUNC_GUARD", "1")
        passages = idx.doc_context("Hallmark Mug 1pc", whole_max_chars=20_000)
        assert passages[0].get("truncated") is True
        source = passages[0]["source"]
        quote = next(ln for ln in passages[0]["text"].splitlines() if "Hallmark Mug 1pc" in ln)

        async def _ctx(_q: str) -> list[dict[str, Any]]:
            return [dict(p) for p in passages]

        async def _count_req(*_a: Any, **_k: Any) -> str:
            return json.dumps(
                {
                    "status": "answer",
                    "answer": "42",
                    "file": source,
                    "quote": quote,
                    "pages": [],
                }
            )

        count_res = await read_documents(
            "How many items are in Misc?",
            context=_ctx,
            request=_count_req,
            file_names=[source],
            now=NOW,
        )
        assert count_res.status == "none"
        assert count_res.rejected == {"check": "truncated_partial_view"}

        async def _lookup_req(*_a: Any, **_k: Any) -> str:
            return json.dumps(
                {
                    "status": "answer",
                    "answer": "12.50",
                    "file": source,
                    "quote": quote,
                    "pages": [],
                }
            )

        lookup_res = await read_documents(
            "What is the price of the Hallmark Mug 1pc?",
            context=_ctx,
            request=_lookup_req,
            file_names=[source],
            now=NOW,
        )
        assert lookup_res.status == "accepted"
        assert lookup_res.answer == "12.50"
    finally:
        idx.close()
