"""Tests for DbIndex.doc_context and the FTS5 query fixes (ticket 279, T2).

The doc_context fixtures are minimal hand-built multi-page PDFs (one Helvetica
line per page, correct xref — every extractor reads them) plus one .txt, all
run through the real ``ingest`` so the DB and its FTS5 sibling are genuine.
The golden test compares ``file_context`` outputs for 10 fixed MMLongBench dev
questions against a file captured from the pre-change code.
"""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import pytest

from voice_agent.rag.dbindex import DbIndex
from voice_agent.rag.fts5 import _build_match_query, _match_terms
from voice_agent.rag.ingest import ingest

# --- minimal multi-page PDF builder ------------------------------------------


def make_n_pages_pdf(path: Path, texts: list[str]) -> None:
    """A minimal N-page PDF with one Helvetica line per page and a correct
    xref, so every extractor (pypdf, pdfminer.six, pypdfium2) can read it.
    ASCII text only; no parentheses."""
    n = len(texts)
    objs: list[bytes] = []
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_no = 2 + 2 * n + 1
    for i, text in enumerate(texts):
        stream = f"BT /F1 12 Tf 72 {720 - 20 * i} Td ({text}) Tj ET".encode("latin-1")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {4 + 2 * i} 0 R /Resources << /Font << /F1 {font_no} 0 R >> >> >>".encode()
        )
        objs.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode())
        out.write(body)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(b"xref\n0 " + str(len(objs) + 1).encode() + b"\n")
    out.write(b"0000000000 65535 f \n")
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    trailer = f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    out.write(trailer.encode())
    path.write_bytes(out.getvalue())


SMALL_PAGES = [
    "Widget handbook page one overview",
    "Widget handbook page two details about widget pricing",
    "Widget handbook page three maintenance guide",
    "Widget handbook page four appendix notes",
]
BIG_PAGES = [
    f"commonfiller page {i + 1} filler filler filler" + (" zygotezzz specimen" if i == 6 else "")
    for i in range(30)
]
STATEMENT_PAGES = [f"company report page {i + 1} revenue total annual" for i in range(11)] + [
    "CONSOLIDATED BALANCE SHEET AS OF DECEMBER ASSETS 100000 "
    "LIABILITIES 40000 DEBT OBLIGATIONS 10000"
]


@pytest.fixture(scope="module")
def dc_fixture(tmp_path_factory: pytest.TempPathFactory) -> dict:
    src = tmp_path_factory.mktemp("dc279_src")
    db = tmp_path_factory.mktemp("dc279_db") / "dc.db"
    make_n_pages_pdf(src / "small.pdf", SMALL_PAGES)
    make_n_pages_pdf(src / "big.pdf", BIG_PAGES)
    make_n_pages_pdf(src / "statement.pdf", STATEMENT_PAGES)
    (src / "common.txt").write_text(
        "commonfiller appears here in the notes commonfiller again\n", encoding="utf-8"
    )
    ingest(src, db)
    return {"src": src, "db": db}


@pytest.fixture()
def index(dc_fixture: dict):
    idx = DbIndex(dc_fixture["db"], raw_root=dc_fixture["src"])
    yield idx
    idx.close()


def _pages_of(passages: list[dict], source: str) -> list[int]:
    return [p["page"] for p in passages if p["source"] == source and p["part"] == "page"]


# --- doc_context: whole file for small docs -----------------------------------


class TestDocContextWhole:
    def test_small_file_full_text_with_page_markers(self, index: DbIndex) -> None:
        passages = index.doc_context("widget")
        assert len(passages) == 1
        p = passages[0]
        assert p["source"] == "small.pdf"
        assert p["id"] == "small.pdf#whole"
        assert p["part"] == "whole"
        assert p["page"] is None
        text = p["text"]
        # every page's content, in order, each under its marker
        for i, line in enumerate(SMALL_PAGES, start=1):
            assert f"=== page {i} ===" in text
            assert line in text
        for a, b in zip(SMALL_PAGES, SMALL_PAGES[1:], strict=False):
            assert text.index(a) < text.index(b)
        # marker order is the page order
        markers = [text.index(f"=== page {i} ===") for i in range(1, 5)]
        assert markers == sorted(markers)

    def test_passage_keys_match_passages_with_meta(self, index: DbIndex) -> None:
        expected = {
            "source",
            "id",
            "section",
            "page",
            "file_date",
            "text",
            "score",
            "coverage",
            "part",
        }
        for p in index.doc_context("widget"):
            assert set(p.keys()) == expected

    def test_no_hits_returns_empty(self, index: DbIndex) -> None:
        assert index.doc_context("no such word anywhere zzz") == []

    def test_blank_query_returns_empty(self, index: DbIndex) -> None:
        assert index.doc_context("   ") == []

    def test_boilerplate_only_query_returns_empty(self, index: DbIndex) -> None:
        assert index.doc_context("round decimal places answer format") == []


# --- doc_context: big-file page window -----------------------------------------


class TestDocContextBig:
    def test_rare_term_page_included_within_cap_in_page_order(self, index: DbIndex) -> None:
        # big.pdf (1770 chars) forced onto the page-window path
        passages = index.doc_context("zygotezzz commonfiller", whole_max_chars=1000)
        pages = _pages_of(passages, "big.pdf")
        assert pages, "big.pdf must be the selected file"
        assert all(p["part"] == "page" for p in passages)
        assert len(pages) <= 20
        assert pages == sorted(pages), "pages must be in page order"
        assert 7 in pages, "the page with the rare term must be selected"
        p7 = next(p for p in passages if p["page"] == 7)
        assert p7["id"] == "big.pdf#page:7"
        assert "zygotezzz" in p7["text"]
        assert p7["text"].startswith("=== page 7 ===")

    def test_max_pages_big_caps_the_window(self, index: DbIndex) -> None:
        passages = index.doc_context(
            "zygotezzz commonfiller", whole_max_chars=1000, max_pages_big=2
        )
        pages = _pages_of(passages, "big.pdf")
        assert len(pages) <= 2
        assert pages == sorted(pages)
        # the rare term outweighs the common one: page 7 beats the plain filler pages
        assert 7 in pages

    def test_idf_rare_beats_common(self, index: DbIndex) -> None:
        passages = index.doc_context(
            "zygotezzz commonfiller", whole_max_chars=1000, max_pages_big=2
        )
        pages = _pages_of(passages, "big.pdf")
        assert pages == [1, 7], "page 7 (rare term) plus the first filler page"

    def test_n_files_two(self, index: DbIndex) -> None:
        passages = index.doc_context("zygotezzz commonfiller", n_files=2)
        sources = [p["source"] for p in passages]
        assert "big.pdf" in sources
        assert "common.txt" in sources
        # big.pdf first (it carries the rare term)
        assert sources.index("big.pdf") < sources.index("common.txt")


# --- doc_context: financial-statement pinning -----------------------------------


class TestDocContextPinning:
    def test_ratio_cue_pins_statement_page(self, index: DbIndex) -> None:
        # "revenue" is a cue; the statement page (12) carries none of the
        # question terms, so only pinning can bring it in.
        passages = index.doc_context(
            "What was the total revenue for the year?",
            whole_max_chars=500,
            max_pages_big=4,
        )
        pages = _pages_of(passages, "statement.pdf")
        assert pages, "statement.pdf must be the selected file"
        assert 12 in pages, "the financial statement page must be pinned"
        assert len(pages) <= 4
        assert pages == sorted(pages)

    def test_no_cue_does_not_pin(self, index: DbIndex) -> None:
        # "company"/"report" are not financial cues: the zero-score statement
        # page stays out of the window.
        passages = index.doc_context(
            "What did the company report say?",
            whole_max_chars=500,
            max_pages_big=4,
        )
        pages = _pages_of(passages, "statement.pdf")
        assert pages
        assert 12 not in pages

    def test_cue_with_table_like_numbers(self) -> None:
        from voice_agent.rag.dbindex import has_financial_content

        assert has_financial_content("CONSOLIDATED BALANCE SHEET, ASSETS 1,000,000")
        # a table page: three or more money/thousands lines
        table = "item amount\nalpha $1,234\nbeta $5,678\ngamma 9,012\n"
        assert has_financial_content(table)
        assert not has_financial_content("just plain prose about a meeting\n")


# --- doc_context: ticket 281 (L1B) - the 550k cap and the big-file fix -------------
#
# The fixture is a module-scoped second corpus: a 109-page fake 10-K whose STORED
# chunk text is ~502k chars (chunking overlaps by 15%, so the source pages are
# ~436k), a ~625k-stored-char fake 10-K whose consolidated statement sits on
# page 100 and a rare term on page 60 (both far beyond the first 20 pages), and
# a 12-page file that is financial statements everywhere (the pin cap).

PER_PAGE_502K = 3950  # source chars/page -> ~4546 stored/page -> ~495k stored total
PER_PAGE_625K = 4900  # source chars/page -> ~5733 stored/page -> ~625k stored total


def _pad_page(prefix: str, per_page: int) -> str:
    text = prefix if prefix.endswith(" ") else prefix + " "
    while len(text) < per_page:
        text += "filler "
    return text[:per_page]


def _fake_10k_pages(per_page: int, rare_page: int = 0, rare_word: str = "") -> list[str]:
    pages = []
    for i in range(1, 110):
        if rare_page and i == rare_page:
            pages.append(_pad_page(f"commonfiller page {i} {rare_word} specimen", per_page))
        else:
            pages.append(_pad_page(f"commonfiller page {i}", per_page))
    return pages


@pytest.fixture(scope="module")
def dc281_fixture(tmp_path_factory: pytest.TempPathFactory) -> dict:
    src = tmp_path_factory.mktemp("dc281_src")
    db = tmp_path_factory.mktemp("dc281_db") / "dc281.db"
    make_n_pages_pdf(
        src / "fake10k.pdf", _fake_10k_pages(PER_PAGE_502K, rare_page=3, rare_word="quixoticzzz")
    )
    big_pages = _fake_10k_pages(PER_PAGE_625K, rare_page=60, rare_word="quasarzzz")
    big_pages[99] = _pad_page(
        "CONSOLIDATED STATEMENTS OF INCOME REVENUE 1,000,000 2,000,000 3,000,000",
        PER_PAGE_625K,
    )
    make_n_pages_pdf(src / "big10k.pdf", big_pages)
    make_n_pages_pdf(
        src / "manyfin.pdf",
        [
            f"CONSOLIDATED BALANCE SHEET page {i} $1,000 $2,000 $3,000"
            + (" wunderkrazz" if i == 1 else "")
            for i in range(1, 13)
        ],
    )
    ingest(src, db)
    return {"src": src, "db": db}


@pytest.fixture()
def index281(dc281_fixture: dict):
    idx = DbIndex(dc281_fixture["db"], raw_root=dc281_fixture["src"])
    yield idx
    idx.close()


class TestDocContextTicket281:
    def test_default_whole_max_chars_is_550k(self) -> None:
        import inspect

        default = inspect.signature(DbIndex.doc_context).parameters["whole_max_chars"].default
        assert default == 550_000

    def test_502k_file_loads_whole(self, index281: DbIndex) -> None:
        # the fake 10-K's stored text is ~495k chars: above the OLD 450k cap
        # (which truncated it to the first 20 page numbers) and below the ticket-281
        # 550k default, so the whole file loads with its page markers
        passages = index281.doc_context("quixoticzzz commonfiller")
        assert len(passages) == 1
        p = passages[0]
        assert p["source"] == "fake10k.pdf"
        assert p["id"] == "fake10k.pdf#whole"
        assert p["part"] == "whole"
        assert p["page"] is None
        text = p["text"]
        assert 450_000 < len(text) < 570_000, (
            f"stored text is {len(text)} chars: it must sit between the old 450k cap and "
            "the 550k default (plus marker overhead)"
        )
        assert text.count("=== page ") == 109, "every page of the 10-K must be in the text"
        assert "quixoticzzz" in text

    def test_600k_file_keeps_statements_and_idf_pages_never_first_20(
        self, index281: DbIndex
    ) -> None:
        # the ~625k-stored 10-K goes through the big-file window: the query carries a
        # financial cue ("revenue"), so page 100 (the consolidated statement) is pinned,
        # and the remaining slots are the IDF-ranked pages (page 60 has the rare term).
        # The pre-281 bug kept the FIRST 20 page numbers and dropped both.
        passages = index281.doc_context("quasarzzz revenue")
        pages = _pages_of(passages, "big10k.pdf")
        assert pages, "big10k.pdf must be the selected file"
        assert len(pages) <= 20
        assert pages == sorted(pages), "pages must be in page order"
        assert 100 in pages, "the pinned consolidated-statement page must be kept"
        assert 60 in pages, "the IDF-ranked rare-term page must be kept"
        assert set(pages) != set(range(1, 21)), (
            "the window must not be the first 20 page numbers (the pre-281 bug)"
        )
        assert max(pages) > 20

    def test_statement_pinning_is_capped_at_six(self, index281: DbIndex) -> None:
        # all 12 pages are financial statements; the cue pins at most 6 of them (the
        # strongest, ties by page order) instead of every one - the pre-281 code
        # pinned all 12 and then truncated to the first page numbers.
        passages = index281.doc_context(
            "wunderkrazz revenue", whole_max_chars=100, max_pages_big=20
        )
        pages = _pages_of(passages, "manyfin.pdf")
        assert pages == [1, 2, 3, 4, 5, 6], (
            "the 6 strongest statement pages, no more; the rare term's page (1) is "
            "already pinned, so no IDF slot is left to fill"
        )


# --- fts5 query building (ticket 279) -------------------------------------------


class TestMatchQuery:
    def test_boilerplate_dropped(self) -> None:
        out = _build_match_query("Round your answer to 2 decimal places")
        for boiler in ("round", "decimal", "place", "places", "answer", "format", "list"):
            assert f'"{boiler}"' not in out, f"{boiler!r} must be dropped: {out}"
        assert _match_terms("Round your answer to 2 decimal places") == ["2"]

    def test_all_boilerplate_returns_empty(self) -> None:
        assert _match_terms("round decimal places answer format list integer float") == []
        assert _build_match_query("round decimal places answer format") == ""

    def test_no_tokens_returns_empty(self) -> None:
        assert _build_match_query("!!! ???") == ""
        assert _build_match_query("") == ""

    def test_fy2017_expands(self) -> None:
        out = _build_match_query("What was the net income in FY2017?")
        assert '"2017"' in out
        assert '"fiscal"' in out
        assert '"fy2017"' not in out

    def test_fy_space_expands(self) -> None:
        terms = _match_terms("What was the net income in FY 2018?")
        assert "2018" in terms
        assert "fiscal" in terms
        assert "fy" not in terms

    def test_fy_two_digit_year(self) -> None:
        terms = _match_terms("What was the net income in FY 21?")
        assert "2021" in terms
        assert "fiscal" in terms

    def test_plain_query_unchanged(self) -> None:
        assert _match_terms("Costco repurchase plan") == ["costco", "repurchase", "plan"]

    def test_term_limit_kept(self) -> None:
        terms = _match_terms(" ".join(f"word{i}" for i in range(70)))
        assert len(terms) == 64
        out = _build_match_query(" ".join(f"word{i}" for i in range(70)))
        assert out.count(" OR ") == 63

    def test_quoting_kept(self) -> None:
        out = _build_match_query("Costco repurchase")
        assert out == '"costco" OR "repurchase"'


# --- file_context golden (byte-identical to pre-change code) ---------------------

GOLDEN = Path(__file__).parent / "fixtures" / "doc_context_279_file_context_golden.json"
CORPUS_DB = Path(__file__).parent.parent / "out" / "mmlongdoc" / "corpus25" / "corpus.db"


@pytest.fixture(scope="module")
def corpus_index():
    if not CORPUS_DB.exists():
        pytest.skip("corpus25 corpus DB not present in this checkout")
    ix = DbIndex(CORPUS_DB)
    yield ix
    ix.close()


class TestFileContextGolden:
    def test_ten_fixed_queries_byte_identical(self, corpus_index: DbIndex) -> None:
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        assert len(golden["entries"]) == 10
        for entry in golden["entries"]:
            got = corpus_index.file_context(entry["question"], n_files=3)
            serialized = json.dumps(got, sort_keys=True, ensure_ascii=False)
            assert serialized == entry["output"], (
                f"file_context output for {entry['qid']} changed: {got[:1]!r}... vs golden"
            )

    def test_golden_db_matches_corpus(self, corpus_index: DbIndex) -> None:
        # the golden was captured against the corpus25 DB; guard against a stale
        # or different DB silently passing.
        conn = sqlite3.connect(f"file:{CORPUS_DB}?mode=ro", uri=True)
        try:
            n_files = int(
                conn.execute("SELECT COUNT(DISTINCT rel_key) FROM chunk_data").fetchone()[0]
            )
        finally:
            conn.close()
        assert n_files == 23
