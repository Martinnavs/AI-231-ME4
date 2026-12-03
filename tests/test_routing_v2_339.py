"""Tests for lexical routing v2 (ticket 339): the flag (DOC_ROUTE_V2 /
route_v2), flag-off byte-identity with the ticket 338 ranking, and the three
independent switches (length, fuzzy, title) with positive and negative cases.

Offline: fixture corpora built with the repo's own ingest helpers (text files
plus the minimal multi-page PDF builder shared from
tests/test_dbindex_doc_context.py). No network, no model, no paid call.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from doc_chat.corpus import tokenize
from voice_agent.rag.dbindex import (
    V2_FUZZY_IDF_DISCOUNT,
    DbIndex,
    fuzzy_candidates,
    parse_route_v2,
)
from voice_agent.rag.docindex import Chunk
from voice_agent.rag.file_cards import extract_title_from_chunks
from voice_agent.rag.ingest import ingest

try:  # the shared minimal PDF builder (sibling test module, not a package)
    from test_dbindex_doc_context import make_n_pages_pdf
except ImportError:  # pragma: no cover - depends on pytest sys.path ordering
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_dbindex_doc_context import make_n_pages_pdf

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load_eval_routing() -> Any:
    spec = importlib.util.spec_from_file_location("eval_routing_339", SCRIPTS / "eval_routing.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


er = _load_eval_routing()


def _mk_chunk(
    text: str,
    *,
    section: str = "",
    header: str = "",
    page: int | None = 1,
    source: str = "doc.pdf",
    ord_: int = 0,
) -> Chunk:
    return Chunk(
        id=f"{source}#{ord_}",
        file_sha256="abc",
        chunk_sha256="def",
        position=ord_,
        page=page,
        section=section,
        file_date="",
        source=source,
        header=header,
        text=text,
    )


# --- fixture corpora (real ingest, text files; plus PDFs for the length rule) ----


@pytest.fixture(scope="module")
def text_db(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Small text corpus: a fuzzy-rescue target (netflix), a distractor with
    the shared term (video streaming), a d2 target (activision), and fillers.
    Exactly 5 files so the corpus IDF is hand-computable."""
    src = tmp_path_factory.mktemp("v2_339_src")
    (src / "netflix.md").write_text(
        "The netflix streaming service launched in 1997 and now streams everywhere.\n",
        encoding="utf-8",
    )
    (src / "video.md").write_text(
        "A video streaming platform about streaming services and streaming content streaming.\n",
        encoding="utf-8",
    )
    (src / "shoes.md").write_text(
        "Shoes and apparel for running and casual wear.\n", encoding="utf-8"
    )
    (src / "games.md").write_text(
        "The activision console platform and retro gaming collection.\n", encoding="utf-8"
    )
    (src / "notes.md").write_text(
        "Meeting notes with common filler about the quarterly planning agenda.\n",
        encoding="utf-8",
    )
    db = tmp_path_factory.mktemp("v2_339_db") / "corpus.db"
    ingest(src, db)
    return {"src": src, "db": db}


@pytest.fixture(scope="module")
def paged_db(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Paged PDF corpus for the length rule: a 1-page file with the query
    terms co-located, a 12-page file with the same terms scattered across
    far-apart pages (the length bias), and a filler file."""
    pytest.importorskip("pypdf", reason="PDF ingest needs pypdf (project .venv has it)")
    src = tmp_path_factory.mktemp("v2_339_paged_src")
    make_n_pages_pdf(src / "short.pdf", ["quantum entanglement protocol document notes"])
    long_pages = [f"filler alpha beta gamma page {i + 1}" for i in range(12)]
    long_pages[0] = "quantum research notes page one"
    long_pages[2] = "entanglement studies page three"
    long_pages[4] = "protocol details page five"
    make_n_pages_pdf(src / "long.pdf", long_pages)
    make_n_pages_pdf(src / "filler.pdf", [f"irrelevant filler page {i + 1}" for i in range(4)])
    db = tmp_path_factory.mktemp("v2_339_paged_db") / "corpus.db"
    ingest(src, db)
    return {"src": src, "db": db}


# --- flag parsing (DOC_ROUTE_V2) ----------------------------------------------------


class TestParseRouteV2:
    def test_default_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DOC_ROUTE_V2", raising=False)
        assert parse_route_v2(None) == frozenset()
        assert parse_route_v2(False) == frozenset()
        assert parse_route_v2("0") == frozenset()
        assert parse_route_v2("off") == frozenset()
        assert parse_route_v2("") == frozenset()

    def test_env_var(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DOC_ROUTE_V2", "v2")
        assert parse_route_v2(None) == frozenset({"length", "fuzzy", "title"})
        monkeypatch.setenv("DOC_ROUTE_V2", "length,fuzzy")
        assert parse_route_v2(None) == frozenset({"length", "fuzzy"})
        monkeypatch.setenv("DOC_ROUTE_V2", "v2:title")
        assert parse_route_v2(None) == frozenset({"title"})
        monkeypatch.setenv("DOC_ROUTE_V2", "1")
        assert parse_route_v2(None) == frozenset({"length", "fuzzy", "title"})
        monkeypatch.setenv("DOC_ROUTE_V2", "0")
        assert parse_route_v2(None) == frozenset()

    def test_bool_and_names(self) -> None:
        all_three = frozenset({"length", "fuzzy", "title"})
        assert parse_route_v2(True) == all_three
        assert parse_route_v2("v2") == all_three
        assert parse_route_v2("all") == all_three
        assert parse_route_v2("length") == frozenset({"length"})
        assert parse_route_v2("length , fuzzy") == frozenset({"length", "fuzzy"})
        assert parse_route_v2("v2:length") == frozenset({"length"})
        assert parse_route_v2("v2:all") == all_three

    def test_unknown_switch_raises(self) -> None:
        with pytest.raises(ValueError, match="bogus"):
            parse_route_v2("bogus")
        with pytest.raises(ValueError, match="bogus"):
            parse_route_v2("v2:bogus")

    def test_bad_type_raises(self) -> None:
        with pytest.raises(TypeError):
            parse_route_v2(3)  # type: ignore[arg-type]

    def test_dbindex_route_v2_property(
        self, text_db: dict[str, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DOC_ROUTE_V2", raising=False)
        idx = DbIndex(text_db["db"])
        assert idx.route_v2 == frozenset()
        idx.close()
        idx = DbIndex(text_db["db"], route_v2="v2:fuzzy")
        assert idx.route_v2 == frozenset({"fuzzy"})
        idx.close()
        monkeypatch.setenv("DOC_ROUTE_V2", "v2")
        idx2 = DbIndex(text_db["db"])
        assert idx2.route_v2 == frozenset({"length", "fuzzy", "title"})
        idx2.close()


# --- flag off: byte-identical to the ticket 338 ranking --------------------------------


class TestFlagOffUnchanged:
    def test_rank_files_identical(self, text_db: dict[str, Path]) -> None:
        off = DbIndex(text_db["db"], raw_root=text_db["src"])
        q = "netflix streaming service"
        ref = off.rank_files(q, n_files=10)
        off.close()
        for spec in (None, False, "0", "off"):
            idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2=spec)
            assert idx.rank_files(q, n_files=10) == ref
            idx.close()

    def test_doc_context_identical(self, text_db: dict[str, Path]) -> None:
        off = DbIndex(text_db["db"], raw_root=text_db["src"])
        a = off.doc_context("netflix streaming service", n_files=2)
        off.close()
        idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2=False)
        b = idx.doc_context("netflix streaming service", n_files=2)
        idx.close()
        assert a == b

    def test_v2_on_still_answers(self, text_db: dict[str, Path]) -> None:
        # every switch on: same interface, sane results (the ranking may move)
        idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2=True)
        res = idx.rank_files("netflix streaming service", n_files=10)
        assert res
        idx.close()


# --- the length rule (defect 1) ----------------------------------------------------------


class TestLengthRule:
    def test_scattered_terms_discounted(self, paged_db: dict[str, Path]) -> None:
        """Positive: with the length switch, a file whose query terms are
        scattered over many pages loses score relative to the flag-off
        ranking; a file with the terms co-located on one page is unchanged."""
        off = DbIndex(paged_db["db"], raw_root=paged_db["src"])
        on = DbIndex(paged_db["db"], raw_root=paged_db["src"], route_v2="length")
        q = "quantum entanglement protocol"
        scores_off = dict(off.rank_files(q, n_files=10))
        scores_on = dict(on.rank_files(q, n_files=10))
        assert scores_off and scores_on
        # the 12-page file: every term on a different page -> the scattered
        # IDF is fully discounted (V2_SCATTER_DISCOUNT == 0.0)
        assert scores_on["long.pdf"] < scores_off["long.pdf"]
        # the 1-page file: all terms co-located on its only page -> unchanged
        assert scores_on["short.pdf"] == scores_off["short.pdf"]
        off.close()
        on.close()

    def test_scattered_discount_is_exact(self, paged_db: dict[str, Path]) -> None:
        """Positive (exact): the length switch removes exactly the scattered
        IDF — the union over the whole file minus the best single page."""
        off = DbIndex(paged_db["db"], raw_root=paged_db["src"])
        on = DbIndex(paged_db["db"], raw_root=paged_db["src"], route_v2="length")
        q = "quantum entanglement protocol"
        with off._lock:
            fr_off = off._file_ranking(q)
        assert fr_off is not None
        idf = fr_off.idf
        off_scores = dict(fr_off.order)
        with on._lock:
            fr_on = on._file_ranking(q)
        assert fr_on is not None
        on_scores = dict(fr_on.order)
        # long.pdf: the three terms sit on three separate pages, so only the
        # single best page counts at full weight
        union = idf["quantum"] + idf["entanglement"] + idf["protocol"]
        best_page = max(idf["quantum"], idf["entanglement"], idf["protocol"])
        assert off_scores["long.pdf"] - on_scores["long.pdf"] == pytest.approx(union - best_page)
        # short.pdf: all terms co-located on its only page -> unchanged
        assert off_scores["short.pdf"] == pytest.approx(on_scores["short.pdf"])
        off.close()
        on.close()

    def test_focused_file_wins_with_length(self, paged_db: dict[str, Path]) -> None:
        """Positive (ranking): the focused 1-page file outranks the
        scattered 12-page file once the length switch is on."""
        on = DbIndex(paged_db["db"], raw_root=paged_db["src"], route_v2="length")
        top = [rk for rk, _ in on.rank_files("quantum entanglement protocol", n_files=10)]
        assert top.index("short.pdf") < top.index("long.pdf")
        on.close()

    def test_fuzzy_alone_does_not_discount_length(self, paged_db: dict[str, Path]) -> None:
        """Negative: the fuzzy switch alone does not change the
        scattered-file score (all query terms are in the vocabulary here, so
        nothing is rescued and the full union IDF is kept)."""
        off = DbIndex(paged_db["db"], raw_root=paged_db["src"])
        fuzzy = DbIndex(paged_db["db"], raw_root=paged_db["src"], route_v2="fuzzy")
        q = "quantum entanglement protocol"
        assert dict(fuzzy.rank_files(q, n_files=10)) == dict(off.rank_files(q, n_files=10))
        off.close()
        fuzzy.close()


# --- the title fix (defect 2) ---------------------------------------------------------------


class TestTitleFirstPageTexts:
    """Unit tests on 6 realistic first-page texts (ticket 339): a 10-K cover,
    a doubled-character OCR scan page, an arXiv proceedings page, a slide
    cover, a generated 'file > p. 1' header page, and a junk page."""

    def test_10k_cover(self) -> None:
        text = (
            "UNITED STATES\n"
            "SECURITIES AND EXCHANGE COMMISSION\n"
            "Washington, D.C. 20549\n"
            "\n__________\nFORM 10-K\n__________\n\n"
            "(Mark One)\n\n"
            "x ANNUAL REPORT PURSUANT TO SECTION 13 OR 15(d) OF THE "
            "SECURITIES EXCHANGE ACT OF 1934\n"
            "For the fiscal year ended December 31, 2017\n\n"
            "Indicate by check mark whether the registrant is a large accelerated filer.\n\n"
            "As of March 31, 2018, the aggregate market value of the voting and non-voting "
            "common equity held by non-affiliates was $2,000,000,000.\n\n"
            "AMAZON.COM, INC.\n"
            "Securities registered pursuant to Section 12(b) of the Exchange Act.\n"
        )
        title = extract_title_from_chunks([_mk_chunk(text)], "co_10k.pdf")
        assert title.startswith("FORM 10-K")
        assert "UNITED STATES" not in title
        assert "SECURITIES" not in title
        assert "fiscal year" not in title.lower()

    def test_doubled_char_ocr_page(self) -> None:
        text = (
            "NNEEBBRRAASSKKAA HHIISSTTOORRIICC\n"
            "BBUUIILLDDIINNGGSS SSUURRVVEEYY\n"
            "HAMILTON\n"
            "COUNTY\n"
            "Hamilton County\n"
            "Nebraska Historic Buildings Survey\n"
        )
        title = extract_title_from_chunks([_mk_chunk(text)], "survey.pdf")
        assert "NNEEBBRRAASSKKAA" not in title
        assert "Hamilton County" in title
        assert "Nebraska Historic Buildings Survey" in title

    def test_arxiv_proceedings_page(self) -> None:
        text = (
            "Proceedings of the 61st Annual Meeting of the "
            "Association for Computational Linguistics\n"
            "Volume 1: Long Papers, pages 6981-7004\n"
            "July 10-15, 2023\n"
            "Fact-Checking Complex Claims with Program-Guided Reasoning\n"
        )
        title = extract_title_from_chunks([_mk_chunk(text)], "paper.pdf")
        assert title.startswith("Proceedings of the 61st Annual Meeting")

    def test_slide_cover(self) -> None:
        text = "INTRODUCING\nALIBABA CLOUD\n© Alibaba Cloud 2018\nAll rights reserved.\n"
        title = extract_title_from_chunks([_mk_chunk(text)], "slides.pdf")
        assert title.startswith("ALIBABA CLOUD")

    def test_generated_header_page(self) -> None:
        text = (
            "Annual Review of Operations 2024\n"
            "Prepared by the strategy office for the board of directors.\n"
            "This report covers the full fiscal year.\n"
        )
        title = extract_title_from_chunks(
            [_mk_chunk(text, header="Report.pdf > p. 1")], "report.pdf"
        )
        assert title == "Annual Review of Operations 2024"

    def test_junk_page(self) -> None:
        text = (
            "https://example.com/docs\n"
            "page 1\n"
            "[OCR] 12\n"
            "Some Real Title Here\n"
            "Body text follows on this page.\n"
        )
        title = extract_title_from_chunks([_mk_chunk(text, header="Notes.pdf > p. 1")], "notes.pdf")
        assert title == "Some Real Title Here"

    def test_empty_falls_back_to_rel_key(self) -> None:
        assert extract_title_from_chunks([], "x.pdf") == "x.pdf"
        assert (
            extract_title_from_chunks([_mk_chunk("https://x.y\npage 2\n[OCR] 9")], "x.pdf")
            == "x.pdf"
        )


def _file_titles(db: Path) -> dict[str, str]:
    """Every file's v2 title, computed from its first chunks with the shared
    rule (exactly what DbIndex._v2_file_title does, re-read from the DB)."""
    conn = sqlite3.connect(str(db))
    try:
        out: dict[str, str] = {}
        for (rk,) in conn.execute("SELECT DISTINCT rel_key FROM chunk_data"):
            rows = conn.execute(
                "SELECT text, section, header, page FROM chunk_data "
                "WHERE rel_key = ? ORDER BY ord LIMIT 4",
                (rk,),
            ).fetchall()
            chunks = [
                Chunk(
                    id=f"{rk}#{i}",
                    file_sha256="",
                    chunk_sha256="",
                    position=i,
                    page=page,
                    section=section,
                    file_date="",
                    source=rk,
                    header=header,
                    text=text,
                )
                for i, (text, section, header, page) in enumerate(rows)
            ]
            out[rk] = extract_title_from_chunks(chunks, rk)
        return out
    finally:
        conn.close()


class TestTitleChannel:
    def test_title_tokens_join_filename_channel(self, paged_db: dict[str, Path]) -> None:
        """Positive (exact): with the title switch, each file gains exactly
        the IDF sum of the query terms that are in its page-1 title but not
        already in its filename tokens; files whose title has no query term
        are unchanged."""
        pytest.importorskip("pypdf", reason="PDF ingest needs pypdf (project .venv has it)")
        off = DbIndex(paged_db["db"], raw_root=paged_db["src"])
        on = DbIndex(paged_db["db"], raw_root=paged_db["src"], route_v2="title")
        q = "quantum entanglement protocol"
        titles = _file_titles(paged_db["db"])
        with off._lock:
            fr_off = off._file_ranking(q)
        assert fr_off is not None
        idf = fr_off.idf
        off_scores = dict(fr_off.order)
        tset = set(fr_off.term_hits)
        with on._lock:
            fr_on = on._file_ranking(q)
        assert fr_on is not None
        on_scores = dict(fr_on.order)
        for rk, s_off in off_scores.items():
            extra = sum(
                idf[t]
                for t in tset
                if t in set(tokenize(titles[rk])) and t not in set(tokenize(rk))
            )
            assert on_scores[rk] == pytest.approx(s_off + extra)
        # the 1-page file's title is all three query terms -> real bonus
        assert on_scores["short.pdf"] > off_scores["short.pdf"]
        off.close()
        on.close()

    def test_title_switch_off_unchanged(self, text_db: dict[str, Path]) -> None:
        """Negative: the length switch alone leaves every score untouched by
        the title channel."""
        off = DbIndex(text_db["db"], raw_root=text_db["src"])
        only_length = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2="length")
        q = "netflix streaming service"
        assert (
            dict(only_length.rank_files(q, n_files=10)).keys()
            == dict(off.rank_files(q, n_files=10)).keys()
        )
        off.close()
        only_length.close()


# --- the fuzzy rescue (defect 3) ---------------------------------------------------------------


class TestFuzzyRescue:
    def test_d1_rescue_positive(self, text_db: dict[str, Path]) -> None:
        """Positive: 'netfilx' (OOV, edit distance 1 from 'netflix') is
        rescued and the netflix file wins; the rescue pair is recorded and
        the substitute counts at the discounted IDF."""
        idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2="fuzzy")
        with idx._lock:
            fr = idx._file_ranking("netfilx streaming")
        idx.close()
        assert fr is not None
        assert fr.fuzzy == (("netfilx", "netflix"),)
        top = [rk for rk, _ in fr.order]
        assert top[0] == "netflix.md"
        # the substitute counts at 0.7 x its corpus IDF
        n_files, df = 5, 1  # 5 files, 'netflix' only in netflix.md
        raw_idf = math.log((n_files - df + 0.5) / (df + 0.5)) + 1.0
        assert fr.idf["netflix"] == pytest.approx(V2_FUZZY_IDF_DISCOUNT * raw_idf)

    def test_d2_rescue_positive(self, text_db: dict[str, Path]) -> None:
        """Positive: 'activsion' (OOV, edit distance 2, len >= 8) is rescued
        to 'activision'."""
        idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2="fuzzy")
        with idx._lock:
            fr = idx._file_ranking("activsion console platform")
        idx.close()
        assert fr is not None
        assert fr.fuzzy == (("activsion", "activision"),)
        top = [rk for rk, _ in fr.order]
        assert top[0] == "games.md"

    def test_known_term_not_rewritten(self, text_db: dict[str, Path]) -> None:
        """Negative: a term that IS in the vocabulary is never rewritten."""
        idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2="fuzzy")
        with idx._lock:
            fr = idx._file_ranking("netflix streaming")
        idx.close()
        assert fr is not None
        assert fr.fuzzy == ()

    def test_short_term_not_rewritten(self, text_db: dict[str, Path]) -> None:
        """Negative: terms shorter than V2_FUZZY_MIN_TERM_LEN are not
        rescues candidates (too ambiguous)."""
        idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2="fuzzy")
        with idx._lock:
            fr = idx._file_ranking("kqz streaming")  # 'kqz' is OOV, len 3
        idx.close()
        assert fr is not None
        assert fr.fuzzy == ()

    def test_far_unknown_not_rewritten(self, text_db: dict[str, Path]) -> None:
        """Negative (ticket requirement): a real unknown name must NOT be
        rewritten into a different known name when the edit distance is
        large — no candidate is produced at all."""
        idx = DbIndex(text_db["db"], raw_root=text_db["src"], route_v2="fuzzy")
        with idx._lock:
            # the only OOV term is the far gibberish word; the rest are in the
            # vocabulary, so nothing may be rescued at all
            fr = idx._file_ranking("zzzqqqxxccv activision console platform")
        idx.close()
        assert fr is not None
        assert fr.fuzzy == ()

    def test_flag_off_no_rescue(self, text_db: dict[str, Path]) -> None:
        """Negative: with the flag off the typo term simply does not match
        (the ticket 338 behaviour, unchanged)."""
        idx = DbIndex(text_db["db"], raw_root=text_db["src"])
        with idx._lock:
            fr = idx._file_ranking("netfilx streaming")
        idx.close()
        assert fr is not None
        assert fr.fuzzy == ()
        top = [rk for rk, _ in fr.order]
        assert top[0] != "netflix.md"  # the distractor 'video.md' wins

    def test_fuzzy_candidates_unit(self) -> None:
        vocab = {"netflix", "nike", "guide", "guided", "activation", "activision"}
        by_len: dict[int, list[str]] = {}
        for t in vocab:
            by_len.setdefault(len(t), []).append(t)
        assert fuzzy_candidates("netfilx", vocab, by_len) == ["netflix"]
        assert fuzzy_candidates("activsion", vocab, by_len) == ["activision"]
        assert fuzzy_candidates("activision", vocab, by_len) == []  # already present
        assert fuzzy_candidates("zzzqqq", vocab, by_len) == []
        # distance 2 is not offered for terms shorter than the threshold
        assert fuzzy_candidates("actvn", vocab, by_len) == []


# --- the harness --route plumbing ----------------------------------------------------------------


class TestHarnessRouteFlag:
    def _jsonl(self, tmp_path: Path) -> Path:
        j = tmp_path / "rows.jsonl"
        j.write_text(
            json.dumps(
                {"id": "f1", "question": "netfilx streaming service", "gold_file": "netflix.md"}
            )
            + "\n",
            encoding="utf-8",
        )
        return j

    def test_route_recorded(self, text_db: dict[str, Path], tmp_path: Path) -> None:
        j = self._jsonl(tmp_path)
        rc = er.main(
            [
                "--set",
                f"file:{j}",
                "--db",
                str(text_db["db"]),
                "--raw-root",
                str(text_db["src"]),
                "--route",
                "v2:length",
                "--tag",
                "len",
                "--out-dir",
                str(tmp_path),
            ]
        )
        assert rc == 0
        payload = json.loads((tmp_path / "rows-len.json").read_text(encoding="utf-8"))
        assert payload["route_v2"] == ["length"]
        assert payload["rows"][0]["rank"] is not None

    def test_route_all(self, text_db: dict[str, Path], tmp_path: Path) -> None:
        j = self._jsonl(tmp_path)
        rc = er.main(
            [
                "--set",
                f"file:{j}",
                "--db",
                str(text_db["db"]),
                "--raw-root",
                str(text_db["src"]),
                "--route",
                "v2",
                "--tag",
                "all",
                "--out-dir",
                str(tmp_path),
            ]
        )
        assert rc == 0
        payload = json.loads((tmp_path / "rows-all.json").read_text(encoding="utf-8"))
        assert payload["route_v2"] == ["fuzzy", "length", "title"]

    def test_route_default_off(self, text_db: dict[str, Path], tmp_path: Path) -> None:
        j = self._jsonl(tmp_path)
        rc = er.main(
            [
                "--set",
                f"file:{j}",
                "--db",
                str(text_db["db"]),
                "--raw-root",
                str(text_db["src"]),
                "--tag",
                "off",
                "--out-dir",
                str(tmp_path),
            ]
        )
        assert rc == 0
        payload = json.loads((tmp_path / "rows-off.json").read_text(encoding="utf-8"))
        assert payload["route_v2"] == []

    def test_route_rejects_unknown(
        self, text_db: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        j = self._jsonl(tmp_path)
        rc = er.main(
            [
                "--set",
                f"file:{j}",
                "--db",
                str(text_db["db"]),
                "--route",
                "v2:bogus",
                "--out-dir",
                str(tmp_path),
            ]
        )
        assert rc == 2
        assert "unknown route v2 switch" in capsys.readouterr().err
