"""Offline tests for ticket 442: finalized responsive light/dark outbox UI."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from voice_pipeline import outbox, outbox_ui


def test_index_features_search_badges_reltime_refresh_dark_and_offline(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    md_item = box.publish(
        "First markdown question?",
        "First headline.",
        "First full answer.",
        ["Detail block"],
        ["report.pdf"],
    )
    csv_item = box.publish_table(
        "Second table export",
        ["sku", "qty"],
        [["SKU-1", 10]],
        note="Daily snapshot",
    )

    assert md_item.html_path.is_file()
    assert csv_item.html_path.is_file()

    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")

    # Newest-first order preserved.
    assert index_html.index("Second table export") < index_html.index("First markdown question?")

    # Search input and filter helpers.
    assert 'id="outbox-search"' in index_html
    assert 'type="search"' in index_html

    # File type badges for HTML, MD, and CSV entries.
    assert "badge-html" in index_html
    assert "badge-md" in index_html
    assert "badge-csv" in index_html
    assert ">HTML<" in index_html
    assert ">MD<" in index_html
    assert ">CSV<" in index_html

    # Relative time hooks.
    assert 'class="rel-time"' in index_html
    assert "data-ts=" in index_html
    assert "data-mtime-ms=" in index_html

    # 15 s auto-refresh (noscript meta + JS interval/timeout).
    assert '<noscript><meta http-equiv="refresh" content="15"></noscript>' in index_html
    assert "15000" in index_html

    # Mobile viewport, responsive CSS, dark mode media query, zero external assets.
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in index_html
    assert "@media (max-width: 600px)" in index_html
    assert "prefers-color-scheme: dark" in index_html
    assert "http://" not in index_html
    assert "https://" not in index_html

    # Test compatibility: no literal <script> tag, only <script defer>.
    assert "<script>" not in index_html
    assert "<script defer>" in index_html

    # Exactly 2 <a download=...> links per entry with relative hrefs.
    anchors = re.findall(r"<a\b[^>]*>", index_html)
    assert len(anchors) == 4
    for tag in anchors:
        assert "download=" in tag
        href_match = re.search(r'href="([^"]+)"', tag)
        assert href_match is not None
        href = href_match.group(1)
        assert not href.startswith("/")
        assert "://" not in href
        assert (tmp_path / href).is_file()


def test_item_and_table_pages_render_badges_dark_mode_and_empty_null_cells(
    tmp_path: Path,
) -> None:
    box = outbox.Outbox(tmp_path)
    item = box.publish(
        "Item question?",
        "Short lead.",
        "Full detailed answer.",
        ["Extra detail"],
        ["doc.pdf"],
    )
    tbl = box.publish_table(
        "Inventory Table",
        ["sku", "counted", "float_nan"],
        [["SKU-1", None, float("nan")], ["SKU-2", 5, float("inf")]],
        note="Pending count",
    )

    item_html = item.html_path.read_text(encoding="utf-8")
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in item_html
    assert "prefers-color-scheme: dark" in item_html
    assert "badge-html" in item_html
    assert "badge-md" in item_html
    assert 'href="index.html"' in item_html
    assert "download=" in item_html
    assert "<script" not in item_html
    assert "http://" not in item_html
    assert "https://" not in item_html

    table_html = tbl.html_path.read_text(encoding="utf-8")
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in table_html
    assert "prefers-color-scheme: dark" in table_html
    assert "badge-html" in table_html
    assert "badge-csv" in table_html
    assert 'href="index.html"' in table_html
    assert "download=" in table_html
    assert "<table>" in table_html
    assert "<td></td>" in table_html
    assert "None" not in table_html
    assert "<script" not in table_html
    assert "http://" not in table_html
    assert "https://" not in table_html


def test_xss_escaping_across_all_fields() -> None:
    xss = "<script>alert(\"x\")</script> & 'quote'"

    item_html = outbox_ui.render_item_html(
        question=f"Q {xss}",
        spoken=f"Spoken {xss}",
        answer=f"Answer {xss}",
        sections=[f"Section {xss}"],
        sources=[f"Source {xss}"],
        kind=f"kind_{xss}",
        timestamp=f"2026-12-05 {xss}",
        md_filename=f"file_{xss}.md",
    )
    assert "<script>" not in item_html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in item_html
    assert "&amp;" in item_html
    assert "&#x27;quote&#x27;" in item_html

    table_html = outbox_ui.render_table_html(
        title=f"Title {xss}",
        columns=[f"Col {xss}"],
        rows=[[f"Cell {xss}", None]],
        note=f"Note {xss}",
        timestamp=f"2026-12-05 {xss}",
        csv_filename=f"table_{xss}.csv",
    )
    assert "<script>" not in table_html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in table_html
    assert "<td></td>" in table_html
    assert "None" not in table_html

    entries = [
        SimpleNamespace(
            name=f"20261205-120000-q-{xss}",
            timestamp=f"2026-12-05 {xss}",
            question=f"EntryQ {xss}",
            data_ext="md",
            mtime_ns=1_700_000_000_000_000_000,
        ),
        SimpleNamespace(
            name=f"20261205-120001-t-{xss}",
            timestamp=f"2026-12-05 {xss}",
            question=f"EntryT {xss}",
            data_ext="csv",
            mtime_ns=1_700_000_001_000_000_000,
        ),
    ]
    index_html = outbox_ui.render_index_html(entries)
    assert "<script>" not in index_html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in index_html
    assert "&#x27;quote&#x27;" in index_html
    assert index_html.index("EntryQ") < index_html.index("EntryT")


def test_outbox_ui_none_fallback_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(outbox, "_outbox_ui", None)
    box = outbox.Outbox(tmp_path)

    item = box.publish(
        "Fallback Question?",
        "Fallback headline.",
        "Fallback answer.",
        ["Fallback detail"],
        ["fallback.pdf"],
    )
    tbl = box.publish_table(
        "Fallback Table",
        ["col_a", "col_b"],
        [["val", None]],
        note="Fallback note",
    )

    item_html = item.html_path.read_text(encoding="utf-8")
    table_html = tbl.html_path.read_text(encoding="utf-8")
    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")

    assert "Fallback Question?" in item_html
    assert "Fallback Table" in table_html
    assert "<td></td>" in table_html
    assert "None" not in table_html
    assert "Fallback Question?" in index_html
    assert "Fallback Table" in index_html
    assert 'id="outbox-search"' not in index_html
    assert "badge-html" not in index_html


def test_disk_reload_read_disk_table_entry_compatibility(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    md_item = box.publish('Q & "Quote" <tag>', "Head.", "Body.", [], [])
    tbl_item = box.publish_table('Table & "Quote" <tag>', ["a"], [[1]], note="Note")
    assert md_item.md_path is not None
    assert tbl_item.csv_path is not None

    disk_tbl = outbox._read_disk_table_entry(tbl_item.csv_path)
    assert disk_tbl.question == 'Table & "Quote" <tag>'
    assert disk_tbl.data_ext == "csv"
    assert disk_tbl.timestamp != tbl_item.csv_path.stem[:15]

    reloaded_box = outbox.Outbox(tmp_path)
    with reloaded_box._lock:
        reloaded_box._refresh_index_locked()

    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Table &amp; &quot;Quote&quot; &lt;tag&gt;" in index_html
    assert "Q &amp; &quot;Quote&quot; &lt;tag&gt;" in index_html
    assert index_html.index("Table &amp; &quot;Quote&quot; &lt;tag&gt;") < index_html.index(
        "Q &amp; &quot;Quote&quot; &lt;tag&gt;"
    )
