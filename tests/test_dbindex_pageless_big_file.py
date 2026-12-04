"""A page-less file above whole_max_chars must still yield context for doc_context (the real
test zip's ~1 MB spreadsheets returned nothing and every question about them abstained)."""

from __future__ import annotations

import csv
from pathlib import Path

from voice_agent.rag.dbindex import DbIndex
from voice_agent.rag.ingest import ingest


def _build(tmp_path: Path) -> DbIndex:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    with (corpus / "big_inventory.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["SKU", "Product Name", "Category", "Notes"])
        for i in range(3000):
            name = "Hallmark Mug 1pc" if i == 1777 else f"Widget model {i}"
            w.writerow([f"SKU-{i:05d}", name, "Misc", "x" * 150])
    (corpus / "small_note.md").write_text("A short note about unrelated gardening tools.\n")
    db = tmp_path / "idx.db"
    ingest(corpus, db, workers=0)
    return DbIndex(db, raw_root=corpus)


def test_pageless_file_above_the_budget_returns_a_window_with_the_hit(tmp_path: Path) -> None:
    idx = _build(tmp_path)
    passages = idx.doc_context("price of the Hallmark mug", whole_max_chars=50_000)
    assert passages, "a big page-less file must not return an empty context"
    assert passages[0]["source"].endswith("big_inventory.csv")
    text = passages[0]["text"]
    assert "Hallmark Mug 1pc" in text
    assert len(text) <= 60_000


def test_small_pageless_file_is_still_returned_whole(tmp_path: Path) -> None:
    idx = _build(tmp_path)
    passages = idx.doc_context("gardening tools note")
    assert passages[0]["source"].endswith("small_note.md")
    assert passages[0]["part"] == "whole"
