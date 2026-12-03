"""Tests for the ticket 372 golden-gate fixtures (no questions).

Covers: the parse_expectations.json schema, MANIFEST.json sha256 match, the
verify_golden Layer-2 pre-check passing on the real fixtures, the build_extras
generator being byte-deterministic (two builds into temp dirs -> identical hashes),
and a gold_calc spot-check against the real extras' data.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
GOLDEN = REPO / "eval" / "golden"
CORPUS_EXTRA = GOLDEN / "corpus_extra"
STANDIN = Path("/tmp/standin/corpus")

REQUIRED_ENTRY_FIELDS = {
    "expected_status",
    "expected_status_no_ocr",
    "requires_ocr",
    "needs_369",
    "needs_359c",
    "min_chunks",
    "must_contain",
}
VALID_STATUS = {"ok", "unsupported", "unreadable", "ignored_junk"}


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve cls.__module__ via sys.modules
    spec.loader.exec_module(mod)
    return mod


build_extras = _load("be372", GOLDEN / "build_extras.py")
gold_calc = _load("gc372", GOLDEN / "gold_calc.py")
verify_golden = _load("vg372", GOLDEN / "verify_golden.py")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _all_hashes(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): _sha(p) for p in sorted(Path(root).rglob("*")) if p.is_file()}


def _parse_expectations() -> dict[str, Any]:
    return json.loads((GOLDEN / "parse_expectations.json").read_text(encoding="utf-8"))


def _manifest() -> dict[str, Any]:
    return json.loads((GOLDEN / "MANIFEST.json").read_text(encoding="utf-8"))


# --- 1. parse_expectations schema --------------------------------------------------


def test_parse_expectations_schema() -> None:
    pe = _parse_expectations()
    assert pe["schema_version"] == 1
    assert pe["corpus_counts"] == {
        "standin": 387,
        "extras": 19,
        "junk_ignored": 5,
        "corrupt_unreadable": 1,
    }
    files = pe["files"]
    assert isinstance(files, dict)
    assert len(files) == 406
    for rel, e in files.items():
        assert REQUIRED_ENTRY_FIELDS.issubset(e), rel
        assert e["expected_status"] in VALID_STATUS, rel
        assert isinstance(e["must_contain"], list), rel
        assert isinstance(e["min_chunks"], int) and e["min_chunks"] >= 0, rel
        assert isinstance(e["requires_ocr"], bool) and isinstance(e["needs_369"], bool), rel
    scans = [r for r, e in files.items() if e.get("ocr_truth_file")]
    assert len(scans) == 7
    for rel in scans:
        e = files[rel]
        for k in ("ocr_metric", "max_cer", "min_number_recall"):
            assert k in e, (rel, k)
    # every entry is either a stand-in file or an extra
    assert sum(1 for r in files if r.startswith("extra/")) == 19
    assert sum(1 for r in files if not r.startswith("extra/")) == 387


def test_parse_expectations_statuses() -> None:
    files = _parse_expectations()["files"]
    assert files["edge/corrupt.pdf"]["expected_status"] == "unreadable"
    assert files["edge/.DS_Store"]["expected_status"] == "ignored_junk"
    # ticket 369: ODF/JSON/EML now have stdlib readers, so these index as ok
    assert files["edge/canteen_hours.odt"]["expected_status"] == "ok"
    assert files["edge/canteen_hours.odt"]["needs_369"] is True
    assert files["extra/decks/kestrel_budget_2026.pptx"]["needs_359c"] is True
    assert files["extra/scans/vespera_memo_noisy.pdf"]["requires_ocr"] is True
    assert files["extra/scans/vespera_memo_noisy.pdf"]["expected_status_no_ocr"] == "ok_empty"


# --- 2. MANIFEST hashes match ------------------------------------------------------


def test_manifest_hashes_match() -> None:
    files = _manifest()["files"]
    assert len(files) == 19
    for rel, e in files.items():
        p = CORPUS_EXTRA / rel[len("extra/") :]
        assert p.exists(), rel
        assert _sha(p) == e["sha256"], rel
        assert e["bytes"] == p.stat().st_size, rel


# --- 3. verify_golden pre-check passes on the real fixtures -----------------------


@pytest.mark.skipif(not STANDIN.exists(), reason="stand-in corpus /tmp/standin/corpus absent")
def test_verify_golden_precheck_passes() -> None:
    rep = verify_golden.run(verify_golden.Report())
    failing = [f"{c.name}: {c.detail}" for c in rep.checks if not c.ok]
    assert rep.all_ok, failing
    names = {c.name for c in rep.checks}
    expected = {
        "manifest_sha256",
        "extras_uniqueness",
        "parse_precheck_ok",
        "parse_precheck_scans",
    }
    assert expected <= names


# --- 4. generator is deterministic -------------------------------------------------


def test_build_extras_deterministic(tmp_path: Path) -> None:
    t1, t2 = tmp_path / "b1", tmp_path / "b2"
    build_extras.build_all(t1)
    build_extras.build_all(t2)
    h1, h2 = _all_hashes(t1), _all_hashes(t2)
    assert len(h1) == 19
    assert h1 == h2
    # the committed corpus_extra is reproducible by the generator
    assert h1 == _all_hashes(CORPUS_EXTRA)


# --- 5. gold_calc deterministic values (from the real extras) ----------------------


def test_gold_calc_values() -> None:
    c = gold_calc.build_calcs(CORPUS_EXTRA)
    assert c["brambleton_max_pct_change_24_25"] == "North Dock, 18.4%"
    assert c["brambleton_largest_2025"] == "Central Terminal, 580.5"
    assert c["brambleton_capacity_max"] == "Central Terminal, 9000"
    assert c["brambleton_total_2024"] == "2170.5"
    assert c["brambleton_growth_rank_top"] == "North Dock"
    assert c["kestrel_n_readings"] == "18"
    assert c["policy_meal_cap_delta_24_25"] == "$13/day"
    assert gold_calc.calc("brambleton_growth_rank_top") == "North Dock"
    with pytest.raises(KeyError):
        gold_calc.calc("no_such_calc")
