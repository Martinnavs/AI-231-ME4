"""Tests for ticket 332: compound split SYSTEM prompt rules, examples, and schema validity."""

from __future__ import annotations

import json
import re
from pathlib import Path

from voice_pipeline import compound

_REPO_ROOT = Path(__file__).resolve().parents[2]
_REP40_PATH = _REPO_ROOT / "eval" / "me4_rep40.jsonl"
_EXAMPLE_RE = re.compile(r"'([^']+)'\s*->\s*(\{.*?\})(?=\s+'|\s*$)")


def test_split_prompt_has_doc_placeholder_and_comparison_rules() -> None:
    assert "doc_then_web" in compound.SYSTEM
    assert "{doc}" in compound.SYSTEM
    assert "never 'single'" in compound.SYSTEM.lower()


def test_split_prompt_keeps_existing_and_adds_new_examples() -> None:
    expected_substrings = [
        # existing three examples
        "Zorblat bureau",
        "smallest country in my country sheet",
        "water level my field log gives for the Quenth river",
        # (a) document fact compared to a public date
        "did the Kestrel Annex open before or after the Suez Canal?",
        # (b) document value is a city whose country is asked
        "Kestrel Annex inspection was held in a certain city; which country is that city in?",
        # (c) document figure compared to a public figure
        "Is the plant in my budget bigger than the Eiffel Tower is tall?",
        # (d) pure single-source doc and pure web examples
        "What time does the Kestrel Annex canteen close?",
        "How tall is the Eiffel Tower?",
    ]
    lower_sys = compound.SYSTEM.lower()
    for sub in expected_substrings:
        assert sub.lower() in lower_sys, f"Missing expected substring: {sub}"


def test_split_prompt_example_jsons_conform_to_split_schema() -> None:
    matches = _EXAMPLE_RE.findall(compound.SYSTEM)
    assert len(matches) >= 7
    allowed_kinds = set(compound.SPLIT_SCHEMA["properties"]["kind"]["enum"])
    required_keys = set(compound.SPLIT_SCHEMA["required"])

    for question_text, raw_json in matches:
        obj = json.loads(raw_json)
        assert isinstance(obj, dict), question_text
        assert set(obj.keys()) == required_keys, question_text
        assert obj["kind"] in allowed_kinds, question_text
        assert obj["doc_question"] is None or isinstance(obj["doc_question"], str)
        assert obj["web_question"] is None or isinstance(obj["web_question"], str)
        if obj["kind"] == "doc_then_web":
            assert isinstance(obj["web_question"], str)
            assert "{doc}" in obj["web_question"]
        if obj["kind"] == "single":
            assert obj["doc_question"] is None
            assert obj["web_question"] is None


def test_split_prompt_examples_are_disjoint_from_rep40_eval() -> None:
    if not _REP40_PATH.exists():
        return
    eval_strings: set[str] = set()
    for line in _REP40_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        for val in row.values():
            if isinstance(val, str):
                eval_strings.add(val.strip().lower())

    for question_text, _ in _EXAMPLE_RE.findall(compound.SYSTEM):
        assert question_text.strip().lower() not in eval_strings
