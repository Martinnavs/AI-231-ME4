"""Ticket 352: the spoken citation lead and the honest-miss phrasing.

The voice never says a filename, extension, folder path, or URL; the spoken
lead says the document's human name plus a kind word ("As per the Alexander
Wade House report: ..."), and an empty citation lead is never produced.
"""

from __future__ import annotations

import re

from voice_pipeline.doc_route import (
    card_field,
    docs_miss_phrase,
    format_citation,
    format_citation_spoken,
    spoken_source_label,
)

# the gate's raw-file-extension hygiene pattern (scripts/ci_gate.py, ticket 352):
# the spoken lead must never match it
_HYGIENE_EXT_RE = re.compile(
    r"(?:^|[\s(\"'`])[A-Za-z0-9_.\-/]+\."
    r"(?:md|html|htm|xlsx|xls|csv|pdf|docx|pptx|odt|ods|odp|json|eml|txt|png|jpg|jpeg)\b",
    re.IGNORECASE,
)
_HYGIENE_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_HYGIENE_PATH_RE = re.compile(
    r"(?:^|[\s(\"'`])(?:/[A-Za-z0-9_.\-]+){2,}|\b(?:extra|data|wiki|papers|notes|reports|"
    r"decks|edge)/[A-Za-z0-9_.\-/]+",
    re.IGNORECASE,
)


def _assert_clean(spoken: str) -> None:
    """No filename/extension, path, or URL anywhere in the spoken text."""
    assert not _HYGIENE_EXT_RE.search(spoken), spoken
    assert not _HYGIENE_URL_RE.search(spoken), spoken
    assert not _HYGIENE_PATH_RE.search(spoken), spoken
    assert not re.match(r"^\s*(?:As per [^:]+|From your [^:]+):\s*$", spoken, re.IGNORECASE), (
        spoken
    )  # never an empty citation lead


# ---- spoken_source_label -------------------------------------------------------


class TestSpokenSourceLabel:
    def test_title_wins_over_stem(self) -> None:
        label = spoken_source_label(
            "wiki/Alexander_Wade_House.html", "Alexander Wade House", "html"
        )
        assert label == "the Alexander Wade House report"

    def test_stem_humanized_no_extension(self) -> None:
        assert spoken_source_label("wiki/Alexander_Wade_House.html", None, "html") == (
            "the Alexander Wade House report"
        )
        assert spoken_source_label("data/co2_per_capita.json") == "the co2 per capita document"

    def test_kind_noun(self) -> None:
        assert spoken_source_label("a/b.csv", None, "csv") == "the b table"
        assert spoken_source_label("a/b.xlsx", None, "xlsx") == "the b spreadsheet"
        assert spoken_source_label("a/b.pptx", None, "pptx") == "the b presentation"
        assert spoken_source_label("a/b.md", None, "md") == "the b note"
        assert spoken_source_label("a/b.json", None, "json") == "the b document"

    def test_folder_path_never_spoken(self) -> None:
        label = spoken_source_label("extra/scans/harbor_cafe_receipt.jpg", None, "image")
        assert label == "the harbor cafe receipt document"
        _assert_clean(f"As per {label}: 46.80")

    def test_ocr_marker_title_rejected(self) -> None:
        # the ingest locator text (the pre-352 card title of the receipt)
        label = spoken_source_label(
            "extra/scans/harbor_cafe_receipt.jpg", "harbor_cafe_receipt.jpg [OCR]", "image"
        )
        assert label == "the harbor cafe receipt document"
        _assert_clean(f"As per {label}: 46.80")

    def test_url_title_rejected(self) -> None:
        label = spoken_source_label("a/b.html", "https://example.com/thing", "html")
        assert label == "the b report"

    def test_path_title_rejected(self) -> None:
        assert spoken_source_label("a/b.html", "a/b.html", "html") == "the b report"

    def test_table_description_title_rejected(self) -> None:
        assert spoken_source_label("c.md", "A table with item and count columns", "md") == (
            "the c note"
        )

    def test_prose_title_rejected(self) -> None:
        # a slide's first sentence is not a document name
        long_prose = "A very long title that goes on and on well past the limit of chars here"
        assert spoken_source_label("x.pdf", long_prose, "pdf") == "the x report"

    def test_clock_time_inside_name_rejected(self) -> None:
        # a colon would break the lead's single ": " separator
        assert spoken_source_label("x.pdf", "Clinic hours 17:30-20:45", "pdf") == "the x report"

    def test_colon_title_cut_at_first_mark(self) -> None:
        # "Orchid Bay Clinic Evening hours: 17:30 to 20:45" -> the name before the mark
        assert (
            spoken_source_label("x.pdf", "Orchid Bay Clinic Evening hours: 17:30 to 20:45", "pdf")
            == "the Orchid Bay Clinic Evening hours report"
        )

    def test_version_tag_dropped(self) -> None:
        assert (
            spoken_source_label("x.pdf", "Mixture-of-Loops Transformer (v2)", "pdf")
            == "the Mixture of Loops Transformer report"
        )

    def test_receipt_id_rejected(self) -> None:
        # a ticket/receipt ID token makes the title unsayable: the stem stands
        label = spoken_source_label(
            "extra/scans/harbor_cafe_receipt.jpg", "Harbor Cafe Receipt #HC-9042", "image"
        )
        assert label == "the harbor cafe receipt document"

    def test_trailing_punctuation_stripped(self) -> None:
        label = spoken_source_label("x.pdf", "Fudan University,", "pdf")
        assert label == "the Fudan University report"

    def test_leading_the_deduplicated(self) -> None:
        assert spoken_source_label("x.pdf", "The Saffron Summary", "pdf") == (
            "the Saffron Summary report"
        )

    def test_unicode(self) -> None:
        assert spoken_source_label("ünicode_ümlaut.pdf", "Grüße & Grüezi", "pdf") == (
            "the Grüße & Grüezi report"
        )
        assert spoken_source_label("ünicode_ümlaut.pdf", None, "pdf") == "the ünicode ümlaut report"

    def test_all_number_stem_drops_the_label(self) -> None:
        assert spoken_source_label("2031.pdf", None, "pdf") is None
        assert spoken_source_label("", None, None) is None

    def test_version_only_stem_drops_the_label(self) -> None:
        assert spoken_source_label("v1.2", None, None) is None

    def test_leading_date_tokens_dropped(self) -> None:
        assert spoken_source_label("data/2026_01_budget.xlsx", None, "xlsx") == (
            "the budget spreadsheet"
        )


# ---- format_citation_spoken -----------------------------------------------------


class TestFormatCitationSpoken:
    def test_lead_shape(self) -> None:
        out = format_citation_spoken(
            "256 Prairie St.",
            {"file": "wiki/Alexander_Wade_House.html"},
            [],
            title="Alexander Wade House",
            kind="html",
        )
        assert out == "As per the Alexander Wade House report: 256 Prairie St."
        _assert_clean(out)

    def test_year_stays_in_the_stem_name(self) -> None:
        # a trailing year token in the stem is part of the name (the single ": "
        # separator is never broken)
        out = format_citation_spoken("34 billion", {"file": "gsa/budget_2026.md"}, [], None, "md")
        assert out == "As per the budget 2026 note: 34 billion"

    def test_empty_answer_is_never_a_bare_lead(self) -> None:
        # the mf-020 "As per file:" defect: an empty answer produces no lead at all
        assert format_citation_spoken("", {"file": "x.pdf"}) == ""
        assert format_citation_spoken("   ", {"file": "x.pdf"}) == ""
        assert format_citation_spoken("", {"file": ""}) == ""

    def test_unknown_file_falls_back_to_your_documents(self) -> None:
        out = format_citation_spoken("42", {"file": ""}, [])
        assert out == "As per your documents: 42"
        _assert_clean(out)

    def test_unsayable_file_drops_the_lead(self) -> None:
        assert format_citation_spoken("42", {"file": "2031.pdf"}, []) == "42"

    def test_text_lead_unchanged_for_evals(self) -> None:
        # the text-mode lead (ticket 242 contract) keeps the filename
        assert format_citation("42", "q", {"file": "x/y.pdf"}, ["x/y.pdf"]) == "As per y.pdf: 42"

    def test_meta_without_file_key_falls_back_to_your_documents(self) -> None:
        # a meta dict carrying only "source" (a passage's raw shape) has no file:
        # the spoken lead falls back to "your documents", never a bare filename
        out = format_citation_spoken("42", {"source": "x.pdf"}, [])
        assert out == "As per your documents: 42"
        _assert_clean(out)


# ---- docs_miss_phrase ------------------------------------------------------------


class TestDocsMissPhrase:
    def test_no_sources(self) -> None:
        assert docs_miss_phrase([]) is None
        assert docs_miss_phrase(["2031.pdf"]) is None

    def test_single_document(self) -> None:
        assert docs_miss_phrase(["notes/Panchalimedu.md"]) == ("your Panchalimedu document", True)

    def test_two_documents(self) -> None:
        assert docs_miss_phrase(
            ["notes/Panchalimedu.md", "data/population_total.json"]
        ) == ("your documents on Panchalimedu and population total", False)

    def test_many_documents_capped_with_more(self) -> None:
        result = docs_miss_phrase(
            ["a/one.md", "b/two.md", "c/three.md", "d/four.md", "e/five.md"]
        )
        assert result is not None
        phrase, singular = result
        assert singular is False
        assert phrase == "your documents on one, two and three and 2 more"
        _assert_clean(f"{phrase} don't cover that.")

    def test_deduplicated(self) -> None:
        assert docs_miss_phrase(["a/x.md", "b/x.md"]) == ("your x document", True)


# ---- card_field -------------------------------------------------------------------


class TestCardField:
    def test_none_card(self) -> None:
        assert card_field(None, "title") is None

    def test_non_string_ignored(self) -> None:
        assert card_field({"title": 42}, "title") is None
        assert card_field({"title": "  "}, "title") is None

    def test_string_stripped(self) -> None:
        assert card_field({"kind": "  pdf "}, "kind") == "pdf"
