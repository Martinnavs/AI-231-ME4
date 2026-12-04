"""Offline tests for ticket 418: LAN outbox for long or non-speakable doc answers."""

from __future__ import annotations

import http.client
import logging
import re
import socket
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import voice_pipeline.agent_server as agent_server_mod
from voice_pipeline import outbox
from voice_pipeline.agent_server import AgentServer
from voice_pipeline.ask_documents import DocResult

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Asia/Manila"))


class _ScriptedAgent:
    """Minimal agent stub for AgentServer unit tests."""

    def __init__(self) -> None:
        self.hidden: list[frozenset[str]] = []
        self.tap = SimpleNamespace(usage={"requests": 0, "prompt": 0, "completion": 0, "cached": 0})

    async def ask(
        self, messages: Any, *, reset: bool, on_text: Any = None, **_: Any
    ) -> dict[str, Any]:
        if on_text:
            await on_text("ok")
        return {"status": "ok", "text": "ok", "cancelled": False}

    def hide(self, names: frozenset[str]) -> None:
        self.hidden.append(names)


@pytest.fixture(autouse=True)
def _clean_outbox_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DOC_OUTBOX",
        "OUTBOX_DIR",
        "OUTBOX_HOST",
        "OUTBOX_PORT",
        "OUTBOX_MAX_WORDS",
    ):
        monkeypatch.delenv(var, raising=False)


def _words(n: int) -> str:
    return " ".join(f"word{i}" for i in range(n))


def _make_server(tmp_path: Path) -> AgentServer:
    async def default_request(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("default Gemini request must not run with fake read_documents")

    server = AgentServer(
        _ScriptedAgent(), [], tmp_path / "turns.jsonl", doc_json_request=default_request
    )

    async def fake_call_tool(name: str, args: dict[str, Any]) -> Any:
        return []

    server.call_tool = fake_call_tool  # type: ignore[method-assign]
    return server


# --- 1. needs_outbox ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spoken", "sections", "max_words", "expected"),
    [
        ("The per diem in New York is $79.", [], 60, False),
        ("", [], 60, False),
        (_words(60), [], 60, False),
        (_words(61), [], 60, True),
        (_words(10), [], 10, False),
        (_words(11), [], 10, True),
        ("Short summary.", ["Detailed section line."], 60, True),
        ("Short summary.", ["", "   "], 60, False),
        ("| Item | Cost |\n|---|---|\n| Taxi | $18 |", [], 60, True),
        ("| Item | Cost |\n| :--- | ---: |\n| Taxi | $18 |", [], 60, True),
        ("Items:\n- One\n- Two\n- Three\n- Four", [], 60, True),
        ("Steps:\n1. First\n2. Second\n3. Third\n4. Fourth", [], 60, True),
        ("Short list:\n- One\n- Two", [], 60, False),
        ("Query:\n```sql\nSELECT 1;\n```", [], 60, True),
        ("Total revenue reached 1,116 million last year.", [], 60, False),
        ("Values: 1, 2, 3, 4, 5, 6.", [], 60, False),
        ("Values: 1, 2, 3, 4, 5, 6, 7.", [], 60, True),
        ("Totals: 1,116, 2,200, 3,300, 4,400, 5,500, 6,600, 7,700.", [], 60, True),
    ],
)
def test_needs_outbox_table(
    spoken: str, sections: list[str], max_words: int, expected: bool
) -> None:
    assert outbox.needs_outbox(spoken, sections, max_words) is expected


# --- 2. Outbox.publish ----------------------------------------------------------------------


def test_publish_writes_md_html_and_newest_first_index(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    first = box.publish(
        "First question?",
        "First headline.",
        "First full answer.",
        ["First detail"],
        ["a.pdf"],
    )
    second = box.publish(
        "Second question?",
        "Second headline.",
        "Second full answer.",
        [],
        ["b.pdf"],
    )
    third = box.publish(
        "Third question?",
        "Third headline.",
        "Third full answer.",
        [],
        ["c.pdf"],
    )

    for item in (first, second, third):
        assert item.md_path.is_file()
        assert item.html_path.is_file()
        assert item.md_path.parent == tmp_path.resolve()
        assert item.html_path.parent == tmp_path.resolve()

    md_text = first.md_path.read_text(encoding="utf-8")
    assert "First question?" in md_text
    assert "First headline." in md_text
    assert "First full answer." in md_text
    assert "First detail" in md_text
    assert "a.pdf" in md_text

    item_html = first.html_path.read_text(encoding="utf-8")
    assert "<style>" in item_html
    assert "http://" not in item_html
    assert "https://" not in item_html

    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")
    pos_third = index_html.index("Third question?")
    pos_second = index_html.index("Second question?")
    pos_first = index_html.index("First question?")
    assert pos_third < pos_second < pos_first

    anchors = re.findall(r"<a\b[^>]*>", index_html)
    assert len(anchors) == 6
    for tag in anchors:
        assert "download=" in tag
        href_match = re.search(r'href="([^"]+)"', tag)
        assert href_match is not None
        href = href_match.group(1)
        assert not href.startswith("/")
        assert "://" not in href
        assert (tmp_path / href).is_file()


def test_publish_html_escapes_script_in_question_and_answer(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    item = box.publish(
        'Q <script>alert("q")</script>?',
        'Lead <script>alert("h")</script>.',
        'Answer <script>alert("a")</script> & <b>tag</b>',
        ['Section <script>alert("s")</script>'],
        ["src<script>.pdf"],
    )
    item_html = item.html_path.read_text(encoding="utf-8")
    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")

    for doc in (item_html, index_html):
        assert "<script>" not in doc
        assert "&lt;script&gt;" in doc
    assert "&lt;b&gt;tag&lt;/b&gt;" in item_html


def test_publish_slug_sanitizes_unicode_and_traversal(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    items = [
        box.publish("../../x", "Head.", "Body.", [], []),
        box.publish("../../../etc/passwd", "Head.", "Body.", [], []),
        box.publish("Café résumé — 100%", "Head.", "Body.", [], []),
        box.publish("你好世界", "Head.", "Body.", [], []),
    ]
    for item in items:
        assert item.md_path.resolve().parent == tmp_path.resolve()
        assert item.html_path.resolve().parent == tmp_path.resolve()
        assert re.match(r"^\d{8}-\d{6}-[a-z0-9-]+$", item.name)
        assert ".." not in item.name
        assert "/" not in item.name
    assert items[0].name.endswith("-x")


def test_publish_trims_to_max_items_and_preserves_foreign_files(tmp_path: Path) -> None:
    foreign_md = tmp_path / "foreign.md"
    foreign_txt = tmp_path / "notes.txt"
    foreign_html = tmp_path / "20260101-custom.html"
    foreign_md.write_text("keep md", encoding="utf-8")
    foreign_txt.write_text("keep txt", encoding="utf-8")
    foreign_html.write_text("keep html", encoding="utf-8")

    box = outbox.Outbox(tmp_path, max_items=3)
    created = [box.publish(f"Question {i}", f"Head {i}.", f"Answer {i}.", [], []) for i in range(5)]

    assert foreign_md.read_text(encoding="utf-8") == "keep md"
    assert foreign_txt.read_text(encoding="utf-8") == "keep txt"
    assert foreign_html.read_text(encoding="utf-8") == "keep html"

    for old in created[:2]:
        assert not old.md_path.exists()
        assert not old.html_path.exists()
    for kept in created[2:]:
        assert kept.md_path.is_file()
        assert kept.html_path.is_file()

    md_items = [p for p in tmp_path.glob("*.md") if p.name != "foreign.md"]
    assert len(md_items) == 3

    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Question 0" not in index_html
    assert "Question 1" not in index_html
    assert "Question 4" in index_html
    assert "Question 3" in index_html
    assert "Question 2" in index_html


# --- 3. speakable_headline ------------------------------------------------------------------


def test_speakable_headline_respects_max_words_and_sentence_boundary() -> None:
    text = (
        "Revenue grew 3.49% to 1,116 million in the quarter. "
        "Operating costs fell by 2.1% across all plants. "
        "See the detailed regional breakdown below."
    )
    headline = outbox.speakable_headline(text, max_words=18)
    assert len(headline.split()) <= 18
    assert headline == (
        "Revenue grew 3.49% to 1,116 million in the quarter. "
        "Operating costs fell by 2.1% across all plants."
    )
    assert "regional breakdown" not in headline
    assert "3.49%" in headline
    assert "1,116" in headline


def test_speakable_headline_keeps_numbers_intact_without_sentence_end() -> None:
    text = (
        "Total volume reached 1,116 units with a 3.49% margin, "
        "which beat prior guidance across every plant and region."
    )
    headline = outbox.speakable_headline(text, max_words=10)
    assert len(headline.split()) <= 10
    assert "1,116" in headline
    assert "3.49%" in headline

    run_on = "Alpha beta gamma 1,116 delta epsilon 3.49% zeta eta theta iota"
    cut = outbox.speakable_headline(run_on, max_words=7)
    assert len(cut.split()) <= 7
    assert "1,116" in cut
    assert "3.49%" in cut


def test_speakable_headline_ignores_abbreviation_periods() -> None:
    text = "Dr. Reyes reported 1,116 units at 3.49% growth. Next quarter stays flat."
    headline = outbox.speakable_headline(text, max_words=10)
    assert headline == "Dr. Reyes reported 1,116 units at 3.49% growth."


# --- 4. serve & site_url --------------------------------------------------------------------


def test_serve_endpoints_traversal_and_methods(tmp_path: Path) -> None:
    box = outbox.Outbox(tmp_path)
    item = box.publish("Q1 total?", "It is 1,116.", "Full Q1 details: 1,116.", [], ["q1.pdf"])
    httpd = outbox.serve(tmp_path, "127.0.0.1", 0)
    assert httpd is not None
    try:
        port = httpd.server_port
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            body = resp.read()
            assert resp.status == 200
            assert body == (tmp_path / "index.html").read_bytes()

            conn.request("GET", f"/{item.md_path.name}")
            resp_md = conn.getresponse()
            body_md = resp_md.read()
            assert resp_md.status == 200
            assert body_md == item.md_path.read_bytes()

            conn.request("HEAD", "/")
            resp_head = conn.getresponse()
            resp_head.read()
            assert resp_head.status == 200

            for bad_path in ("/../", "/../secret.txt", "/%2e%2e/secret.txt"):
                conn.request("GET", bad_path)
                resp_bad = conn.getresponse()
                resp_bad.read()
                assert resp_bad.status in (400, 404)

            conn.request("POST", "/")
            resp_post = conn.getresponse()
            resp_post.read()
            assert resp_post.status == 405
        finally:
            conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_serve_disables_directory_listing(tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("hidden", encoding="utf-8")
    httpd = outbox.serve(tmp_path, "127.0.0.1", 0)
    assert httpd is not None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 404
        finally:
            conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_serve_port_in_use_returns_none(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        busy_port = busy.getsockname()[1]
        caplog.set_level(logging.WARNING)
        srv = outbox.serve(tmp_path, "127.0.0.1", busy_port)
    assert srv is None
    assert any("outbox disabled" in rec.message for rec in caplog.records)


def test_site_url_format() -> None:
    url = outbox.site_url(8765)
    assert re.match(r"^http://\d+\.\d+\.\d+\.\d+:8765/$", url)


# --- 5. agent_server._ask_docs & startup wiring ---------------------------------------------


async def test_ask_docs_outbox_on_long_accepted_publishes_and_rewrites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "outbox"
    monkeypatch.setenv("DOC_OUTBOX", "1")
    monkeypatch.setenv("OUTBOX_DIR", str(out_dir))
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)

    long_spoken = "Total output reached 1,116 units at a 3.49% margin. " + _words(70)
    full_answer = "Full structured answer with details."

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        return DocResult(
            "accepted",
            spoken=long_spoken,
            answer=full_answer,
            analysis_sections=["Plant A: 600", "Plant B: 516"],
            sources=["report.pdf"],
        )

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _make_server(tmp_path)

    res = await server._ask_docs("What is the total output?", "s1", NOW)
    assert res.status == "accepted"
    assert res.answer == full_answer
    assert res.analysis_sections == ["Plant A: 600", "Plant B: 516"]
    assert res.spoken == (
        f"Total output reached 1,116 units at a 3.49% margin. {outbox.POINTER_LINE}"
    )

    assert (out_dir / "index.html").is_file()
    md_files = list(out_dir.glob("*.md"))
    html_files = [p for p in out_dir.glob("*.html") if p.name != "index.html"]
    assert len(md_files) == 1
    assert len(html_files) == 1
    assert full_answer in md_files[0].read_text(encoding="utf-8")


async def test_ask_docs_outbox_on_short_plain_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "outbox"
    monkeypatch.setenv("DOC_OUTBOX", "true")
    monkeypatch.setenv("OUTBOX_DIR", str(out_dir))
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        return DocResult("accepted", spoken="The rate is $79.", sources=["travel.pdf"])

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _make_server(tmp_path)

    res = await server._ask_docs("What is the rate?", "s1", NOW)
    assert res.spoken == "The rate is $79."


async def test_ask_docs_outbox_on_miss_never_publishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "outbox"
    monkeypatch.setenv("DOC_OUTBOX", "1")
    monkeypatch.setenv("OUTBOX_DIR", str(out_dir))
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)

    miss_spoken = "Miss details. " + _words(70)

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        return DocResult("none", spoken=miss_spoken, analysis_sections=["S1"])

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _make_server(tmp_path)

    res = await server._ask_docs("Unknown question?", "s1", NOW)
    assert res.status == "none"
    assert res.spoken == miss_spoken
    assert not out_dir.exists()


async def test_ask_docs_outbox_off_byte_identical_and_no_server_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "outbox"
    monkeypatch.setenv("DOC_OUTBOX", "0")
    monkeypatch.setenv("OUTBOX_DIR", str(out_dir))
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)

    long_spoken = "First sentence. " + _words(75)

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        return DocResult(
            "accepted",
            spoken=long_spoken,
            answer="Full answer.",
            analysis_sections=["Section 1"],
            sources=["doc.pdf"],
        )

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _make_server(tmp_path)
    agent_server_mod._start_outbox(server, tmp_path / "docs.db")
    assert server.outbox is None
    assert server.outbox_server is None

    res = await server._ask_docs("Tell me everything.", "s1", NOW)
    assert res.spoken == long_spoken
    assert not out_dir.exists()


async def test_ask_docs_outbox_publish_error_keeps_original_spoken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOC_OUTBOX", "on")
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)

    long_spoken = "First sentence. " + _words(75)

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        return DocResult("accepted", spoken=long_spoken, sources=["doc.pdf"])

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)
    server = _make_server(tmp_path)

    class _BrokenOutbox(outbox.Outbox):
        def publish(self, *args: Any, **kwargs: Any) -> outbox.OutboxItem:
            raise OSError("disk full")

    server.outbox = _BrokenOutbox(tmp_path / "outbox")
    res = await server._ask_docs("Tell me everything.", "s1", NOW)
    assert res.spoken == long_spoken


async def test_start_outbox_port_in_use_disables_outbox_for_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "outbox"
    monkeypatch.setenv("DOC_OUTBOX", "yes")
    monkeypatch.setenv("OUTBOX_DIR", str(out_dir))
    monkeypatch.setenv("OUTBOX_HOST", "127.0.0.1")
    monkeypatch.setattr(agent_server_mod, "DOC_LANE", "wholedoc")
    monkeypatch.setattr(agent_server_mod, "DOC_NARRATION", False)

    long_spoken = "First sentence. " + _words(75)

    async def fake_read_documents(*args: Any, **kwargs: Any) -> DocResult:
        return DocResult("accepted", spoken=long_spoken, sources=["doc.pdf"])

    monkeypatch.setattr(agent_server_mod, "read_documents", fake_read_documents)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        monkeypatch.setenv("OUTBOX_PORT", str(busy.getsockname()[1]))

        server = _make_server(tmp_path)
        agent_server_mod._start_outbox(server, None)

    assert server.outbox is None
    assert server.outbox_server is None
    assert server._outbox_disabled is True

    res = await server._ask_docs("Tell me everything.", "s1", NOW)
    assert res.spoken == long_spoken
    assert not out_dir.exists() or not any(out_dir.iterdir())
