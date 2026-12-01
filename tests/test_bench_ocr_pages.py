"""scripts/bench_ocr_pages.py + eval/mmlongdoc/ocr_pages.jsonl (ticket 303 /
OCR O-3).

Covers, all free and offline:
  1. the committed ocr_pages.jsonl schema (the spec's nine keys, the four
     subsets with their exact counts, unique ids, the dev gold strings on
     the right pages);
  2. the CER / WER / number-recall / glue metrics on synthetic strings
     (exact values; the banded edit distance's saturation; the CER-F
     typographic-fold and CER-UF order-free variants);
  3. the gold-string matcher (exact number vs substring, case, the loose
     '%' gold);
  4. the table-row score on a fixed example.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "bench_ocr_pages", _REPO / "scripts" / "bench_ocr_pages.py"
)
assert _SPEC and _SPEC.loader
bop = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_ocr_pages"] = bop
_SPEC.loader.exec_module(bop)

PAGES_JSONL = _REPO / "eval" / "mmlongdoc" / "ocr_pages.jsonl"
SUBSETS = ("born-digital", "gold", "scan", "synthetic")
EXPECTED_COUNTS = {"born-digital": 60, "gold": 35, "scan": 30, "synthetic": 20}
REQUIRED_KEYS = (
    "id",
    "doc_id",
    "page",
    "subset",
    "transform",
    "truth_source",
    "truth_text",
    "must_contain",
    "table_rows",
)


# --- 1. the JSONL schema --------------------------------------------------------
def _load_rows() -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in PAGES_JSONL.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_jsonl_schema_keys_and_types() -> None:
    rows = _load_rows()
    assert len(rows) == sum(EXPECTED_COUNTS.values()) == 145
    ids = [r["id"] for r in rows]
    assert len(set(ids)) == len(ids), "ids must be unique"
    for r in rows:
        for k in REQUIRED_KEYS:
            assert k in r, f"{r.get('id')}: missing key {k}"
        assert isinstance(r["id"], str) and r["id"]
        assert isinstance(r["doc_id"], str) and r["doc_id"]
        assert isinstance(r["page"], int) and r["page"] >= 0
        assert r["subset"] in SUBSETS
        assert isinstance(r["transform"], str)
        assert isinstance(r["truth_source"], str) and r["truth_source"]
        assert isinstance(r["truth_text"], str)
        assert isinstance(r["must_contain"], list)
        assert all(isinstance(s, str) and s for s in r["must_contain"])
        assert isinstance(r["table_rows"], list)
        assert all(isinstance(row, list) for row in r["table_rows"])
        assert all(isinstance(c, str) for row in r["table_rows"] for c in row)


def test_jsonl_subset_counts() -> None:
    rows = _load_rows()
    counts = {s: sum(1 for r in rows if r["subset"] == s) for s in SUBSETS}
    assert counts == EXPECTED_COUNTS


def test_jsonl_born_digital_truth() -> None:
    rows = [r for r in _load_rows() if r["subset"] == "born-digital"]
    assert len(rows) == 60
    # every born-digital page carries the native truth (CER/WER need it)
    assert all(len(r["truth_text"]) >= 250 for r in rows)
    strata = {r["id"].split("-")[1] for r in rows}
    assert strata == {"prose", "table", "multicol", "brochure"}
    assert {sum(1 for r in rows if r["id"].startswith(f"bd-{s}-")) for s in strata} == {15}
    # table-row pages exist for the table-row score to measure
    assert any(r["table_rows"] for r in rows)


def test_jsonl_gold_rows() -> None:
    rows = [r for r in _load_rows() if r["subset"] == "gold"]
    assert len(rows) == 35
    for r in rows:
        assert r["must_contain"], "gold rows must carry the gold string(s)"
        assert r["truth_text"] == ""  # gold survival, not full-text CER
        assert "FOUND-BOTH" in r["truth_source"]
    # de-duplicated per (doc_id, gold): the merged rows are listed
    assert any(", " in r["truth_source"] for r in rows)


def test_jsonl_scan_gold_pages() -> None:
    rows = {(r["doc_id"][:8], r["page"]): r for r in _load_rows() if r["subset"] == "scan"}
    assert len(rows) == 30

    # the seven dev gold strings live on the right pages
    def has(doc_prefix: str, page: int, s: str) -> bool:
        for (dp, pg), r in rows.items():
            if dp == doc_prefix and pg == page and s in r["must_contain"]:
                return True
        return False

    indo = "indonesi"  # indonesiamobilemarketresearch...
    digi = "digitalm"  # digitalmeasurementframework...
    afe = "afe620b9"
    c31 = "c31e6580"
    assert has(indo, 3, "198")  # q0251
    assert has(indo, 18, "24") and has(indo, 28, "24")  # q0264
    assert has(digi, 11, "3%")  # q0277
    assert has(afe, 1, "2.4%") and has(afe, 1, "5.3%")  # q0366, q0375
    assert has(afe, 8, "State Bank of India")  # q0364
    assert has(c31, 12, "2005") and has(c31, 12, "2006")  # q0935


def test_jsonl_synthetic() -> None:
    rows = [r for r in _load_rows() if r["subset"] == "synthetic"]
    assert len(rows) == 20
    transforms = [r["transform"] for r in rows]
    assert transforms.count("rotate90") == 2
    assert transforms.count("rotate180") == 1
    assert transforms.count("skew2") == 2
    assert transforms.count("invert") == 5
    assert transforms.count("jpeg35_blur") == 5
    assert transforms.count("taglish") == 5
    for r in rows:
        assert r["page"] == 0
        assert r.get("png"), "synthetic rows point at the out/ PNG"
        assert r["truth_text"], "synthetic rows carry the exact truth"
    taglish = [r for r in rows if r["transform"] == "taglish"]
    # the Taglish truths carry the numbers the must_contain checks
    assert any("1,299.00" in r["truth_text"] for r in taglish)


# --- 2. CER / WER / number recall / glue on synthetic strings --------------------
def test_cer_exact() -> None:
    assert bop.cer("hello world", "hello world") == 0.0
    # one deleted char of 11
    assert abs(bop.cer("hello wrld", "hello world") - 1 / 11) < 1e-9
    # kitten -> sitting is 3 edits of 6
    assert abs(bop.cer("sitting", "kitten") - 0.5) < 1e-9
    # empty hyp: distance = len(ref)
    assert bop.cer("", "abc") == 1.0
    # no truth: undefined -> 0.0 by convention
    assert bop.cer("anything", "") == 0.0
    # whitespace normalisation
    assert bop.cer("a  b\n\nc", "a b c") == 0.0


def test_cer_saturated() -> None:
    # wholly different texts of max length: exact distance = full length -> 1.0
    assert bop.cer("x" * 5000, "y" * 4000) == 1.0
    # identical long texts: exact 0.0 even past the truncation point
    long_text = ("word " * 1000).strip()
    assert bop.cer(long_text, long_text) == 0.0
    # one typo within the truncated prefix: small CER, not saturated
    hyp = long_text[:1000] + "W" + long_text[1001:]
    assert bop.cer(hyp, long_text) < 0.01


def test_cer_fold_and_orderfree() -> None:
    # strict: the typographic variants count as errors
    assert bop.cer("Kan\u00b2 \u201927\u2013March", "Kan2 '27-March") > 0
    # fold=True: superscript 2, curly quote and en dash fold to ASCII -> 0.0
    assert bop.cer("Kan\u00b2 \u201927\u2013March", "Kan2 '27-March", fold=True) == 0.0
    # order_free: a pure word-order swap of the same characters -> 0.0
    # (the multi-column case: content-stream order != visual reading order)
    assert bop.cer("banana split", "split banana", fold=True, order_free=True) == 0.0
    # order_free still counts missing characters
    assert 0 < bop.cer("banana split", "banana splitt", fold=True, order_free=True) < 0.2
    # the default stays order-sensitive
    assert bop.cer("banana split", "split banana") > 0.5


def test_banded_distance_exact_small() -> None:
    assert bop._banded_edit_distance("kitten", "sitting", 10) == 3
    assert bop._banded_edit_distance("", "", 4) == 0
    assert bop._banded_edit_distance("abc", "", 4) == 3
    assert bop._banded_edit_distance("", "abc", 4) == 3


def test_wer_exact() -> None:
    ref = "the cat sat on the mat"
    assert bop.wer(ref, ref) == 0.0
    # 3 insertions of 6 tokens
    assert abs(bop.wer("the cat sat", ref) - 0.5) < 1e-9
    # 1 substitution + 3 insertions of 6 tokens
    assert abs(bop.wer("the dog sat", ref) - 4 / 6) < 1e-9
    assert bop.wer("x", "") == 0.0  # no truth


def test_number_recall() -> None:
    # separators dropped on BOTH sides (the ticket-275 norm_numbers),
    # incl. the Indian grouping
    assert bop.number_recall("Revenue $1,234.50 and 3,02,16,492 rupees", "1234.50 30216492") == 1.0
    assert bop.number_recall("1,234.50 and 3,02,16,492", "1234.50") == 0.5
    assert bop.number_recall("no numbers here", "whatever 99") is None
    # EXACT number match, not substring: gold 24 never matches 124/25
    assert bop.number_recall("24", "124 25") == 0.0
    assert bop.number_recall("24", "count 24 items") == 1.0


def test_glue_metrics() -> None:
    assert bop.glue_tokens("MakingSenseOf the report") == ["MakingSenseOf"]
    assert bop.glue_tokens("issignificantlyworse nottinghamtrentuni fine") == [
        "issignificantlyworse",
        "nottinghamtrentuni",
    ]
    assert bop.glue_tokens("normal words here") == []
    assert abs(bop.glue_rate("MakingSenseOf the report") - 1 / 3) < 1e-9
    assert bop.glue_rate("normal words here") == 0.0
    assert bop.glue_rate("") == 0.0
    # short camel tokens are not glued (>= 8 chars)
    assert bop.glue_tokens("aBcDeFg words") == []


# --- 3. the gold-string matcher ---------------------------------------------------
def test_gold_item_found() -> None:
    # pure-number gold: exact number, separators dropped, no substring match
    assert bop.gold_item_found("24", "The count is 24 items") is True
    assert bop.gold_item_found("24", "total 241 items") is False
    assert bop.gold_item_found("3,02,16,492", "amount 30216492.00") is True
    # string gold: case + separator-normalised substring
    assert bop.gold_item_found("State Bank of India", "the STATE BANK OF INDIA branch") is True
    assert bop.gold_item_found("Bank of Baroda", "Baroda bank only") is False
    # the loose '%' gold (the ticket-275 normaliser strips % -> substring)
    assert bop.gold_item_found("3%", "down 3% year over year") is True
    assert (
        bop.gold_item_found("Elastic Compute Service", "the elastic compute service layer") is True
    )


def test_gold_recall_counts() -> None:
    found, total = bop.gold_recall(["24", "198"], "198 shown; 24 items")
    assert (found, total) == (2, 2)
    found, total = bop.gold_recall(["24", "198"], "only 198 shown")
    assert (found, total) == (1, 2)
    assert bop.gold_recall([], "anything") == (0, 0)


# --- 4. the table-row score on a fixed example ------------------------------------
ROWS = [
    ["Acme Corp", "47%", "55.3%"],
    ["Beta", "12", "13"],
]


def test_table_row_score_fixed_example() -> None:
    # every cell of every row on one line -> 1.0
    lines = ["Acme Corp 47% 55.3%", "some other line", "Beta 12 13"]
    assert bop.table_row_score(ROWS, lines) == 1.0
    # the first row split across two lines -> 1/2
    lines = ["Acme Corp 47%", "55.3%", "Beta 12 13"]
    assert bop.table_row_score(ROWS, lines) == 0.5
    # case/separator normalisation inside cells
    lines = ["acme corp 47 % 55.3 %", "BETA 12 13"]
    assert bop.table_row_score(ROWS, lines) == 1.0
    # no reference rows -> None (undefined)
    assert bop.table_row_score([], ["anything"]) is None


# --- the composite score -------------------------------------------------------------
def test_composite_quality() -> None:
    m = {
        "gold_recall": 1.0,
        "number_recall": 1.0,
        "cer": 0.0,
        "wer": 0.0,
        "table_row_score": 1.0,
    }
    assert bop.composite_quality(m) == 1.0
    m2 = {
        "gold_recall": 0.0,
        "number_recall": 0.0,
        "cer": 1.0,
        "wer": 1.0,
        "table_row_score": 0.0,
    }
    assert bop.composite_quality(m2) == 0.0
    # an undefined term contributes 0 (all-None metrics)
    assert bop.composite_quality({"cer": None, "gold_recall": None}) == 0.0


def test_config_matrix_shape() -> None:
    matrix = bop.build_matrix(["rapidocr"], [150, 200], [736, 960, 1280], "max", [False, True])
    assert len(matrix) == 12
    ids = {bop.config_id(c) for c in matrix}
    assert "rapidocr-dpi150-lim736max-noWb" in ids
    assert "rapidocr-dpi200-lim1280max-wb" in ids
