"""Ticket 333: tests for scripts/bench_combos.py — all offline, fakes only.

Covered (per the ticket): the sealed guard (refuses without the
--i-know-this-is-the-final-run flag, refuses a second run when
out/combos/sealed-final.json already exists, refuses a sha256 mismatch — all
before any relay/corpus/model work), the metrics arithmetic on fixed row
records (kind accuracy, the strict both-halves rate, the false-trigger count
on the 'single' rows, mean seconds), the strict both-halves check itself
(both a document-derived sentence and the web sentence present, or False),
and the row loader (the sealed set keeps stratum == combo ONLY; the stand-in
set keeps the dw-* ids).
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

_SPEC = importlib.util.spec_from_file_location(
    "bench_combos_333_test", REPO / "scripts" / "bench_combos.py"
)
assert _SPEC and _SPEC.loader
bc = importlib.util.module_from_spec(_SPEC)
sys.modules["bench_combos_333_test"] = bc
_SPEC.loader.exec_module(bc)


# --- fixtures: a synthetic sealed set (combo rows + the strata that must be skipped) ---
def _sealed_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(3):  # office
        rows.append(
            {"id": f"off-{i:02d}", "stratum": "office", "question": f"office q{i}?", "gold": "1"}
        )
    for i in range(2):  # web
        rows.append(
            {
                "id": f"web-{i:02d}",
                "stratum": "web",
                "question": f"web q{i}?",
                "gold": "2",
                "web_fact": f"web fact {i}",
            }
        )
    for i in range(5):  # sheet_math
        rows.append(
            {
                "id": f"sheet-{i:02d}",
                "stratum": "sheet_math",
                "question": f"math q{i}?",
                "gold": "3",
            }
        )
    for i in range(2):  # unanswerable
        rows.append(
            {
                "id": f"unans-{i:02d}",
                "stratum": "unanswerable",
                "question": f"unans q{i}?",
                "gold": "not in the documents",
            }
        )
    for i in range(bc.SEAL_FINAL_ROWS):  # the 8 combo rows
        rows.append(
            {
                "id": f"rep-{100 + i}",
                "stratum": "combo",
                "question": f"combo q{i}?",
                "gold": f"combo gold {i}",
                "web_fact": f"combo web fact {i}",
            }
        )
    return rows


def _write_sealed(
    tmp_path: Path, name: str, rows: list[dict[str, Any]], corrupt: bool = False
) -> tuple[Path, Path]:
    content = "".join(json.dumps(r) + "\n" for r in rows)
    jsonl = tmp_path / name
    jsonl.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if corrupt:
        digest = "0" * 64  # a recorded sum that cannot match
    sha = tmp_path / (name + ".sha256")
    sha.write_text(digest + "  " + name + "\n", encoding="utf-8")
    return jsonl, sha


@pytest.fixture()
def sealed_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the module's sealed paths (and the output dir) at tmp_path; the set is
    correctly sealed."""
    jsonl, sha = _write_sealed(tmp_path, "sealed.jsonl", _sealed_rows())
    monkeypatch.setattr(bc, "SEALED_JSONL", jsonl)
    monkeypatch.setattr(bc, "SEALED_SHA", sha)
    monkeypatch.setattr(bc, "OUT_DIR", tmp_path / "combos")
    return tmp_path / "combos"


# --- the sealed guard (item 3: refuses without the flag, on a second run, on a hash mismatch) ---
def test_sealed_refuses_without_the_flag(sealed_env: Path, capsys: pytest.CaptureFixture[str]):
    rc = bc.main(["--set", "sealed", "--lane", "wholedoc"])
    err = capsys.readouterr().err
    assert rc == 2
    assert "i-know-this-is-the-final-run" in err
    assert not (sealed_env / bc.SEAL_FINAL_NAME).exists()  # nothing was written


def test_sealed_refuses_a_second_run(sealed_env: Path, capsys: pytest.CaptureFixture[str]):
    sealed_env.mkdir(parents=True, exist_ok=True)
    (sealed_env / bc.SEAL_FINAL_NAME).write_text("{}", encoding="utf-8")
    rc = bc.main(["--set", "sealed", "--lane", "wholedoc", "--i-know-this-is-the-final-run"])
    err = capsys.readouterr().err
    assert rc == 2
    assert "already exists" in err and "refusing to run again" in err


def test_sealed_refuses_a_hash_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    jsonl, sha = _write_sealed(tmp_path, "sealed.jsonl", _sealed_rows(), corrupt=True)
    monkeypatch.setattr(bc, "SEALED_JSONL", jsonl)
    monkeypatch.setattr(bc, "SEALED_SHA", sha)
    monkeypatch.setattr(bc, "OUT_DIR", tmp_path / "combos")
    rc = bc.main(["--set", "sealed", "--lane", "wholedoc", "--i-know-this-is-the-final-run"])
    err = capsys.readouterr().err
    assert rc == 2
    assert "SEAL MISMATCH" in err and "refusing to run" in err
    assert not (tmp_path / "combos" / bc.SEAL_FINAL_NAME).exists()


def test_check_sealed_final_allowed_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(bc, "OUT_DIR", tmp_path)
    assert bc.check_sealed_final_allowed() is None  # nothing exists: allowed
    (tmp_path / bc.SEAL_FINAL_NAME).write_text("{}", encoding="utf-8")
    with pytest.raises(bc.RefuseError, match="refusing to run again"):
        bc.check_sealed_final_allowed()
    assert issubclass(bc.RefuseError, RuntimeError)
    assert issubclass(bc.SealMismatchError, RuntimeError)


# --- the metrics arithmetic (item 3: fixed row records, no relay) ----------------------
def _rec(
    rid: str,
    expected: str | None,
    predicted: str | None,
    *,
    both: bool = False,
    trig: bool = False,
    seconds: float = 1.0,
    split_calls: int = 1,
) -> dict[str, Any]:
    return {
        "id": rid,
        "expected_kind": expected,
        "kind_match": (predicted == expected) if expected else None,
        "predicted_kind": predicted,
        "both_halves": both,
        "false_trigger": trig,
        "seconds": seconds,
        "split_calls_e2e": split_calls,
    }


def test_metrics_arithmetic():
    rows = [
        _rec("r01", "doc_and_web", "doc_and_web", both=True, seconds=1.0),
        _rec("r02", "doc_then_web", "single", seconds=2.0),
        _rec("r03", "single", "single", seconds=0.5),
        _rec("r04", "single", "doc_and_web", trig=True, seconds=3.0),
        _rec("r05", "doc_vs_web", "doc_vs_web", seconds=1.5),
        _rec("r06", None, "doc_and_web", both=True, seconds=2.5),  # sealed-style row
    ]
    m = bc.compute_metrics("sealed", "wholedoc", rows, sealed={"sha256": "b" * 64})
    assert m["n_rows"] == 6
    # kind accuracy: only the rows WITH an expected kind (5 of 6): r01, r03, r05 match
    assert m["kind_rows"] == 5 and m["kind_matches"] == 3
    assert m["kind_accuracy"] == 0.6
    # sealed: every row counts for the both-halves rate (r01, r06)
    assert m["both_halves_rows"] == 6 and m["both_halves"] == 2
    assert m["both_halves_rate"] == round(2 / 6, 4)
    # false triggers: on the 'single' rows only (r04; r03 stays clean)
    assert m["single_rows"] == 2 and m["false_triggers"] == 1
    assert m["mean_seconds"] == round((1.0 + 2.0 + 0.5 + 3.0 + 1.5 + 2.5) / 6, 3)
    assert m["split_calls_e2e_total"] == 6
    assert m["sealed"] == {"sha256": "b" * 64}


def test_metrics_dev_denominators():
    rows = [
        _rec("d01", "doc_and_web", "doc_and_web", both=True),
        _rec("d02", "doc_then_web", "doc_then_web", both=True),
        _rec("d03", "single", "single"),
        _rec("d04", "doc_vs_web", "doc_and_web"),  # kind miss, still a compound row
    ]
    m = bc.compute_metrics("dev", "wholedoc", rows, sealed=None)
    assert m["kind_accuracy"] == 0.75  # 3 of 4 with an expected kind
    assert m["both_halves_rows"] == 3  # the single row is not a compound row
    assert m["both_halves"] == 2 and m["both_halves_rate"] == round(2 / 3, 4)
    assert m["single_rows"] == 1 and m["false_triggers"] == 0
    assert m["sealed"] is None


def test_metrics_empty_rows():
    m = bc.compute_metrics("dev", "wholedoc", [], sealed=None)
    assert m["n_rows"] == 0 and m["kind_accuracy"] is None
    assert m["both_halves_rate"] is None and m["mean_seconds"] is None
    assert m["false_triggers"] == 0


# --- the strict both-halves check (item 3) ------------------------------------------------
def test_both_halves_strict():
    doc, web = "As per notes/X.md: 16.1 square kilometers.", "Monaco is 2.02 km2."
    # both halves present (compound.answer joins the doc text then the web text)
    assert bc.both_halves_spoken(doc, web, f"{doc} {web}") is True
    # doc half only (the honest web-miss tail is not a web half)
    assert bc.both_halves_spoken(doc, web, f"{doc} I couldn't check the web part.") is False
    # web half only (the DOCS_DONT_SAY lead is not a document sentence)
    assert bc.both_halves_spoken(doc, web, f"Your documents don't say. {web}") is False
    # nothing spoken
    assert bc.both_halves_spoken(doc, web, "") is False
    assert bc.both_halves_spoken(doc, web, None) is False
    # a missing document sentence (the doc half failed) or a missing web fact
    assert bc.both_halves_spoken(None, web, web) is False
    assert bc.both_halves_spoken(doc, None, doc) is False
    # whitespace folding: the containment is not brittle about spacing
    assert bc.both_halves_spoken("Doc  sentence.", "Web fact", "Doc sentence.  Web  fact") is True


def test_false_trigger_definition():
    # a trigger: a non-single split verdict AND the web sentence spoken
    assert bc.false_trigger("doc_and_web", "W.", "Doc sentence. W.") is True
    assert bc.false_trigger("doc_then_web", "W.", "Doc. W.") is True
    assert bc.false_trigger("doc_vs_web", "W.", "Doc. W.") is True
    # 'single' never triggers; a non-single verdict that speaks no web half does not
    assert bc.false_trigger("single", "W.", "Doc. W.") is False
    assert bc.false_trigger(None, "W.", "Doc. W.") is False
    assert bc.false_trigger("<timeout>", "W.", "Doc. W.") is False
    assert bc.false_trigger("doc_and_web", "W.", "Doc sentence only.") is False
    assert bc.false_trigger("doc_and_web", None, "Doc. W.") is False


# --- the split-call counting (the 2 s budget abandons the relay call; it must still count) ---
def _fake_pipeline_modules(monkeypatch: pytest.MonkeyPatch) -> tuple[object, object]:
    """Stand-in voice_pipeline modules in sys.modules so the counter's lazy schema-tag
    imports resolve offline (no pipeline chain, no MCP import)."""
    from types import SimpleNamespace

    split_schema = object()
    reader_schema = object()
    parent = SimpleNamespace()
    parent.compound = SimpleNamespace(SPLIT_SCHEMA=split_schema)
    parent.doc_reader = SimpleNamespace(READER_SCHEMA=reader_schema)
    monkeypatch.setitem(sys.modules, "voice_pipeline", parent)
    monkeypatch.setitem(
        sys.modules, "voice_pipeline.compound", SimpleNamespace(SPLIT_SCHEMA=split_schema)
    )
    monkeypatch.setitem(
        sys.modules, "voice_pipeline.doc_reader", SimpleNamespace(READER_SCHEMA=reader_schema)
    )
    return split_schema, reader_schema


def test_counter_counts_a_split_call_that_times_out(monkeypatch: pytest.MonkeyPatch):
    import asyncio

    split_schema, _ = _fake_pipeline_modules(monkeypatch)

    async def fake_request(system: str, content: str, schema=None, **kwargs) -> str:
        await asyncio.sleep(5.0)  # longer than the wait below: the caller abandons it
        return "{}"

    counter = bc.RequestCounter(fake_request)

    async def go() -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(counter("S", "Question: q?", split_schema), timeout=0.01)

    asyncio.run(go())
    assert counter.split_calls == 1  # counted at the moment it is made
    assert counter.split_replies == [None]  # abandoned: no reply recorded
    # the e2e interpretation of an abandoned call: a fall-through, not a verdict
    rec = {
        "both_halves": False,
        "compound": False,
        "e2e_kind": "<timeout>",
        "doc_status": None,
        "doc_rejected": None,
        "spoken": None,
        "doc_spoken": None,
    }
    assert "timed out" in bc.failure_reason(rec)


def test_counter_tags_split_reader_and_other_calls(monkeypatch: pytest.MonkeyPatch):
    import asyncio

    split_schema, reader_schema = _fake_pipeline_modules(monkeypatch)

    async def fake_request(system: str, content: str, schema=None, **kwargs) -> str:
        return "{}"

    counter = bc.RequestCounter(fake_request)

    async def go() -> None:
        await counter("S", "q", split_schema)
        await counter("S", "q", reader_schema)
        await counter("S", "q", object())

    asyncio.run(go())
    assert (counter.split_calls, counter.reader_calls, counter.other_calls) == (1, 1, 1)
    assert counter.split_replies == ["{}"]


# --- the row loaders (item 3: the sealed set keeps stratum == combo only) ------------------
def test_sealed_loader_keeps_combo_stratum_only(sealed_env: Path):
    rows = bc.load_sealed_rows()
    assert len(rows) == bc.SEAL_FINAL_ROWS == 8
    assert [r["id"] for r in rows] == [f"rep-{100 + i}" for i in range(8)]
    assert all(r["stratum"] == "combo" for r in rows)
    # the other strata (office/web/sheet_math/unanswerable, 12 rows) are skipped
    loaded_ids = {r["id"] for r in rows}
    assert not any(r["id"] in loaded_ids for r in _sealed_rows() if r["stratum"] != "combo")


def test_sealed_loader_refuses_the_wrong_row_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rows = _sealed_rows()[:-1]  # one combo row short
    jsonl, sha = _write_sealed(tmp_path, "sealed.jsonl", rows)
    monkeypatch.setattr(bc, "SEALED_JSONL", jsonl)
    monkeypatch.setattr(bc, "SEALED_SHA", sha)
    with pytest.raises(RuntimeError, match="expected the 8 combo rows"):
        bc.load_sealed_rows()


def test_standin_loader_keeps_the_dw_ids():
    rows = bc.load_standin_rows()
    assert [r["id"] for r in rows] == ["dw-1", "dw-2", "dw-3", "dw-4"]
    assert all(str(r.get("question") or "").strip() for r in rows)


def test_dev_loader_loads_the_fifteen_rows():
    rows = bc.load_dev_rows()
    assert len(rows) == 15
    assert all(r.get("expected_kind") for r in rows)
    # the two 'single' rows carry no usable web fact (the fake web returns nothing on them)
    singles = [r for r in rows if r["expected_kind"] == "single"]
    assert len(singles) == 2
    assert all(str(r["web_fact"]).strip().lower() == "none" for r in singles)


def test_row_spec_normalization(sealed_env: Path):
    # dev: expected_kind from the field; web_fact "none" -> None
    dev = bc.row_spec(
        {
            "id": "dc-003",
            "stratum": "single",
            "question": "Who bought the stake, per my notes?",
            "expected_kind": "single",
            "web_fact": "none",
        },
        "dev",
    )
    assert dev["expected_kind"] == "single" and dev["web_text"] is None
    # stand-in: the ticket 331 mapping; unknown id refuses
    assert (
        bc.row_spec({"id": "dw-3", "question": "q", "expected": "x"}, "stand-in")["expected_kind"]
        == "single"
    )
    assert (
        bc.row_spec({"id": "dw-2", "question": "q", "expected": "web text"}, "stand-in")["web_text"]
        == "web text"
    )
    with pytest.raises(RuntimeError, match="no expected split kind"):
        bc.row_spec({"id": "dw-9", "question": "q", "expected": "x"}, "stand-in")
    # sealed: no expected kind (measured, never judged ex post); web_fact kept
    spec = bc.row_spec(
        {"id": "rep-004", "stratum": "combo", "question": "q", "web_fact": "flight 1903"}, "sealed"
    )
    assert spec["expected_kind"] is None and spec["web_text"] == "flight 1903"
