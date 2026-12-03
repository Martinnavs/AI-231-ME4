"""Ticket 371: offline unit & integration tests for scripts/ci_gate.py.

All tests run completely offline with tiny fixture files, fake transports,
fake OCR DBs, and no network / paid API calls / secrets.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)

_SPEC = importlib.util.spec_from_file_location("ci_gate_371", REPO / "scripts" / "ci_gate.py")
assert _SPEC and _SPEC.loader
cg = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_371"] = cg
_SPEC.loader.exec_module(cg)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_fake_ingest_db(
    db_path: Path,
    files_rows: list[tuple[str, str, str, int]],
    chunk_rows: list[tuple[str, str, int, str, int | None]],
    image_rows: list[tuple[str, str, str, str, str]] | None = None,
) -> None:
    """Create a minimal SQLite DB matching voice_agent.rag.ingest's schema."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS files ("
            "rel_key TEXT PRIMARY KEY, status TEXT, error TEXT, kind TEXT, size INTEGER,"
            " mtime_ns INTEGER, ctime_ns INTEGER, sha256 TEXT, canonical_key TEXT,"
            " note TEXT, dates_json TEXT, n_chunks INTEGER)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS chunk_data ("
            "chunk_id TEXT PRIMARY KEY, rel_key TEXT, ord INTEGER, file_sha256 TEXT,"
            " chunk_sha256 TEXT, position INTEGER, page INTEGER, section TEXT,"
            " file_date TEXT, source TEXT, header TEXT, text TEXT, fmt TEXT,"
            " slide INTEGER, sheet TEXT, canonical_sha256 TEXT, converter TEXT,"
            " ocr_confidence REAL DEFAULT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS images ("
            "id INTEGER PRIMARY KEY, rel_key TEXT, locator TEXT, sha256 TEXT,"
            " w INTEGER, h INTEGER, status TEXT, kind TEXT, error TEXT, note TEXT)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS file_cards "
            "(rel_key TEXT PRIMARY KEY, card_text TEXT NOT NULL)"
        )
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('complete', '1')")
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('ocr_complete', '1')")
        for rk, status, error, n_chunks in files_rows:
            conn.execute(
                "INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (rk, status, error, "text", 100, 0, 0, "abc", rk, "", "[]", n_chunks),
            )
            conn.execute("INSERT INTO file_cards VALUES (?, ?)", (rk, json.dumps({"rel_key": rk})))
        for cid, rk, ord_i, text, page in chunk_rows:
            csha = hashlib.sha256(text.encode()).hexdigest()
            conn.execute(
                "INSERT INTO chunk_data VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    cid,
                    rk,
                    ord_i,
                    "fsha",
                    csha,
                    0,
                    page,
                    "",
                    "",
                    rk,
                    "",
                    text,
                    "txt",
                    None,
                    None,
                    csha,
                    "fake",
                    0.95,
                ),
            )
        for idx, (rk, loc, status, kind, error) in enumerate(image_rows or [], start=1):
            conn.execute(
                "INSERT INTO images VALUES (?,?,?,?,?,?,?,?,?,?)",
                (idx, rk, loc, f"isha{idx}", 100, 100, status, kind, error, ""),
            )
        conn.commit()
    finally:
        conn.close()


def _write_golden_fixture(tmp_path: Path) -> tuple[Path, Path]:
    """Create a tiny golden fixture dir + tiny corpus_src."""
    corpus_src = tmp_path / "standin_src"
    corpus_src.mkdir(parents=True)
    (corpus_src / "alpha.txt").write_text(
        "Kestrel Marine Research Institute grant KMR-2026-418 total 184,500 USD.",
        encoding="utf-8",
    )
    (corpus_src / "edge").mkdir()
    (corpus_src / "edge" / ".DS_Store").write_bytes(b"junk")

    golden = tmp_path / "golden"
    (golden / "corpus_extra" / "scans").mkdir(parents=True)
    (golden / "corpus_extra" / "scans" / "memo.txt").write_text(
        "Cryo-vault target -78.5 C backup 48 hours.",
        encoding="utf-8",
    )
    (golden / "ocr_ground_truth").mkdir(parents=True)
    (golden / "ocr_ground_truth" / "memo.txt").write_text(
        "Cryo-vault target -78.5 C backup 48 hours.",
        encoding="utf-8",
    )

    expectations = {
        "schema_version": 1,
        "corpus_counts": {"standin": 2, "extras": 1, "junk_ignored": 1, "corrupt_unreadable": 0},
        "files": {
            "alpha.txt": {
                "expected_status": "ok",
                "min_chunks": 1,
                "must_contain": ["KMR-2026-418", "184,500"],
            },
            "edge/.DS_Store": {
                "expected_status": "ignored_junk",
            },
            "extra/scans/memo.txt": {
                "expected_status": "ok",
                "requires_ocr": True,
                "min_chunks": 1,
                "must_contain": ["-78.5", "48 hours"],
                "ocr_truth_file": "ocr_ground_truth/memo.txt",
                "ocr_metric": "cer_f",
                "max_cer": 0.15,
                "min_number_recall": 0.90,
            },
        },
    }
    pe_path = golden / "parse_expectations.json"
    pe_path.write_text(json.dumps(expectations, indent=2), encoding="utf-8")

    questions = [
        {
            "id": "gld-001",
            "tier": "core",
            "stratum": "single_fact",
            "question": "What is the Kestrel grant award?",
            "gold_answer": "$184,500",
            "accepted": ["184500 USD"],
            "files": [{"path": "alpha.txt"}],
            "unanswerable": False,
            "needs_369": False,
            "needs_359c": False,
            "scoring": {"type": "float", "rel_tol": 0.01, "abs_tol": 0.0, "comma_strip": True},
        },
        {
            "id": "gld-002",
            "tier": "core",
            "stratum": "aggregate",
            "question": "Which station jumped most and by how much?",
            "gold_answer": "North Dock, up 18.4%",
            "accepted": ["North Dock, 18.4%"],
            "files": [{"path": "extra/scans/memo.txt"}],
            "unanswerable": False,
            "needs_369": False,
            "needs_359c": False,
            "scoring": {"type": "entity_and_float", "rel_tol": 0.01, "abs_tol": 0.1, "unit": "%"},
        },
        {
            "id": "gld-003",
            "tier": "core",
            "stratum": "decoy",
            "question": "What is the secret launch code for Falcon Base?",
            "gold_answer": "not in the documents",
            "accepted": [],
            "files": [],
            "unanswerable": True,
            "needs_369": False,
            "needs_359c": False,
            "scoring": {"type": "refusal", "refusal_expected": True},
        },
        {
            "id": "gld-004",
            "tier": "core",
            "stratum": "alt_formats",
            "question": "When is the autoclave run in orchid_lab_schedule.odt?",
            "gold_answer": "05:15",
            "files": [{"path": "extra/alt/orchid_lab_schedule.odt"}],
            "unanswerable": False,
            "needs_369": True,
            "needs_359c": False,
            "scoring": {"type": "exact"},
        },
        {
            "id": "gld-005",
            "tier": "core",
            "stratum": "chart_or_figure",
            "question": "What was Q3 Field Ops in the budget chart?",
            "gold_answer": "$62,400",
            "files": [{"path": "extra/decks/kestrel_budget_2026.pptx"}],
            "unanswerable": False,
            "needs_369": False,
            "needs_359c": True,
            "scoring": {"type": "float", "rel_tol": 0.01},
        },
        {
            "id": "gld-006",
            "tier": "extended",
            "stratum": "doc_plus_web_new",
            "question": "Combine doc fact with live 2026 web report.",
            "gold_answer": "42",
            "files": [{"path": "alpha.txt"}],
            "unanswerable": False,
            "web_fact": "2026 web fact",
            "scoring": {"type": "int"},
        },
    ]
    q_path = golden / "questions.jsonl"
    q_path.write_text("\n".join(json.dumps(r) for r in questions) + "\n", encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "files": {
            "questions.jsonl": _sha256(q_path),
            "parse_expectations.json": _sha256(pe_path),
            "ocr_ground_truth/memo.txt": _sha256(golden / "ocr_ground_truth" / "memo.txt"),
            "extra/scans/memo.txt": _sha256(golden / "corpus_extra" / "scans" / "memo.txt"),
        },
    }
    (golden / "MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return corpus_src, golden


# --- 1. Argument validation & --help -------------------------------------------
def test_cli_help_documents_all_flags(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cg.build_parser().parse_args(["--help"])
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    for flag in (
        "--stage",
        "--answerer",
        "--max-usd",
        "--tier",
        "--flags",
        "--lane",
        "--golden",
        "--corpus-src",
        "--out",
        "--baseline",
        "--pi-limits",
    ):
        assert flag in help_text
    for val in ("parse|ocr|questions|all", "qwen|gemini"):
        assert val in help_text


def test_cli_rejects_invalid_answerer(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cg.main(["--answerer", "openai"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "invalid choice" in err


def test_cli_gemini_without_max_usd_refuses_before_any_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    called = {"manifest": False}

    def _boom(_golden: Path) -> dict[str, Any]:
        called["manifest"] = True
        return {}

    monkeypatch.setattr(cg, "verify_manifest", _boom)
    rc = cg.main(["--answerer", "gemini", "--out", str(tmp_path / "out")])
    assert rc != 0
    assert called["manifest"] is False
    err = capsys.readouterr().err
    assert "--max-usd" in err


# --- 2. Strict loaders & seal verification -------------------------------------
def test_strict_loaders_fail_loudly_with_field_name(tmp_path: Path) -> None:
    bad_pe = tmp_path / "bad_pe.json"
    bad_pe.write_text(
        json.dumps({"schema_version": 1, "files": {"a.txt": {"min_chunks": 1}}}), encoding="utf-8"
    )
    with pytest.raises(cg.SchemaError, match="expected_status"):
        cg.load_parse_expectations(bad_pe)

    bad_q = tmp_path / "bad_q.jsonl"
    bad_q.write_text(
        json.dumps(
            {
                "id": "g1",
                "tier": "core",
                "stratum": "single_fact",
                "question": "Q?",
                "gold_answer": "A",
                "unanswerable": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(cg.SchemaError, match="scoring"):
        cg.load_golden_questions(bad_q)


def test_manifest_seal_refuses_tampered_file(tmp_path: Path) -> None:
    _corpus_src, golden = _write_golden_fixture(tmp_path)
    assert cg.verify_manifest(golden)["status"] == "verified"

    (golden / "questions.jsonl").write_text('{"tampered": true}\n', encoding="utf-8")
    with pytest.raises(cg.SealMismatchError, match="questions.jsonl"):
        cg.verify_manifest(golden)


# --- 3. Corpus build (copies, never symlinks) ----------------------------------
def test_corpus_build_copies_never_symlinks(tmp_path: Path) -> None:
    corpus_src, golden = _write_golden_fixture(tmp_path)
    target_real = tmp_path / "outside_target.txt"
    target_real.write_text("dereferenced content", encoding="utf-8")
    (corpus_src / "linked.txt").symlink_to(target_real)

    out_dir = tmp_path / "out"
    corpus_dir, copied = cg.build_corpus(corpus_src, golden, out_dir)
    assert copied >= 4
    assert (corpus_dir / "alpha.txt").is_file()
    assert (corpus_dir / "extra" / "scans" / "memo.txt").is_file()
    assert (corpus_dir / "linked.txt").read_text(encoding="utf-8") == "dereferenced content"
    for entry in corpus_dir.rglob("*"):
        assert not entry.is_symlink()


# --- 4. Pi-like limits (systemd-run + taskset fallback) ------------------------
def test_pi_limits_systemd_and_taskset_fallback() -> None:
    cfg_sys = cg.select_pi_limits("on", systemd_probe=lambda: True)
    assert cfg_sys.mechanism == "systemd-run --user --scope"
    assert cfg_sys.cmd_prefix[:3] == ("systemd-run", "--user", "--scope")
    assert "MemoryMax=2500M" in cfg_sys.cmd_prefix
    assert "CPUQuota=400%" in cfg_sys.cmd_prefix
    assert cfg_sys.rlimit_as_bytes is None

    cfg_fb = cg.select_pi_limits(
        "on",
        systemd_probe=lambda: False,
        which_fn=lambda name: "/usr/bin/taskset" if name == "taskset" else None,
        cpu_count_fn=lambda: 8,
    )
    assert cfg_fb.mechanism == "taskset+ulimit"
    assert cfg_fb.cmd_prefix == ("/usr/bin/taskset", "-c", "0-3")
    assert cfg_fb.rlimit_as_bytes == cg.PI_LIMIT_AS_MB * 1024 * 1024

    cfg_off = cg.select_pi_limits("off")
    assert cfg_off.enabled is False
    assert cfg_off.mechanism == "off"

    # Execute a real tiny python command under limits (without exceeding RLIMIT_AS)
    rc, out, _err, wall_s, peak_rss_mb = cg.run_with_pi_limits(
        [sys.executable, "-c", "print('pi-ok')"],
        cg.PiLimitsConfig(
            enabled=True,
            mechanism="taskset+ulimit",
            cmd_prefix=(),
            rlimit_as_bytes=None,
            note="test",
        ),
    )
    assert rc == 0
    assert out.strip() == "pi-ok"
    assert wall_s >= 0.0
    assert peak_rss_mb > 0.0


# --- 5. Stage parse ------------------------------------------------------------
def test_parse_stage_pass_and_mismatch(tmp_path: Path) -> None:
    _corpus_src, golden = _write_golden_fixture(tmp_path)
    expectations = cg.load_parse_expectations(golden / "parse_expectations.json")
    expectations["files"]["edge/corrupt.pdf"] = {"expected_status": "unreadable", "min_chunks": 0}
    expectations["files"]["extra/alt/bad.odt"] = {"expected_status": "ok", "needs_369": True}

    good_db = tmp_path / "good.db"
    _create_fake_ingest_db(
        good_db,
        files_rows=[
            ("alpha.txt", "ok", "", 1),
            ("extra/scans/memo.txt", "ok", "", 1),
            ("edge/corrupt.pdf", "unreadable", "invalid pdf", 0),
            ("extra/alt/bad.odt", "unsupported", "no reader", 0),
        ],
        chunk_rows=[
            ("c1", "alpha.txt", 0, "Kestrel KMR-2026-418 award 184,500 USD", 1),
            ("c2", "extra/scans/memo.txt", 0, "Cryo-vault -78.5 C 48 hours", 1),
        ],
    )
    res_ok = cg.evaluate_parse_expectations(good_db, expectations, ocr_ran=True)
    assert res_ok["passed"] is True
    assert res_ok["ignored_junk_ok"] == 1
    assert res_ok["unreadable_expected_ok"] == 1
    assert res_ok["pending_369"] == ["extra/alt/bad.odt"]

    # Mismatch: missing must_contain + junk indexed + unexpected unreadable
    bad_db = tmp_path / "bad.db"
    _create_fake_ingest_db(
        bad_db,
        files_rows=[
            ("alpha.txt", "ok", "", 1),
            ("extra/scans/memo.txt", "ok", "", 0),
            ("edge/.DS_Store", "ok", "", 1),
            ("unexpected.pdf", "unreadable", "boom", 0),
        ],
        chunk_rows=[("c1", "alpha.txt", 0, "Truncated text", 1)],
    )
    res_bad = cg.evaluate_parse_expectations(bad_db, expectations, ocr_ran=True)
    assert res_bad["passed"] is False
    reasons = " | ".join(m["reason"] for m in res_bad["mismatches"])
    assert "must_contain" in reasons
    assert "ignored_junk" in reasons
    assert "min_chunks" in reasons
    assert "unexpected unreadable" in reasons


def test_parse_stage_real_ingest_tiny_corpus(tmp_path: Path) -> None:
    """Run real voice_agent.rag.ingest on a tiny 3-file corpus + warm re-ingest check."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    out_dir = tmp_path / "parse_real_out"
    expectations = cg.load_parse_expectations(golden / "parse_expectations.json")
    limits = cg.PiLimitsConfig(
        enabled=False,
        mechanism="off",
        cmd_prefix=(),
        rlimit_as_bytes=None,
        note="test",
    )
    res = cg.run_parse_stage(
        corpus_src=corpus_src,
        golden=golden,
        out_dir=out_dir,
        expectations=expectations,
        limits=limits,
        flags={},
        run_warm_check=True,
        run_resume_check=False,
    )
    assert res["passed"] is True
    assert res["symlinks_found"] == 0
    assert res["warm_reingest"]["passed"] is True
    assert res["ignored_junk_ok"] == 1


def test_warm_reingest_ignores_global_ord_relayout(tmp_path: Path) -> None:
    """Ticket 374: identical per-file chunk content must pass the warm check
    even when the absolute `ord` layout differs (cold builds append a file's
    OCR chunks after all text chunks; a warm rebuild keeps them inside the
    file's block)."""
    # Cold layout: alpha c1(0) c2(1), memo c3(2), then alpha's OCR chunk c4(3)
    # appended at the end of the table.
    cold_db = tmp_path / "cold.db"
    _create_fake_ingest_db(
        cold_db,
        files_rows=[("alpha.txt", "ok", "", 3), ("extra/scans/memo.txt", "ok", "", 1)],
        chunk_rows=[
            ("alpha.txt#0", "alpha.txt", 0, "alpha one", 1),
            ("alpha.txt#1", "alpha.txt", 1, "alpha two", 1),
            ("extra/scans/memo.txt#0", "extra/scans/memo.txt", 2, "memo text", 1),
            ("alpha.txt#ocr-abc12345-0", "alpha.txt", 3, "alpha ocr page", 2),
        ],
    )
    # Warm layout: same content, OCR chunk re-inserted inside alpha's block.
    warm_db = tmp_path / "warm.db"
    _create_fake_ingest_db(
        warm_db,
        files_rows=[("alpha.txt", "ok", "", 3), ("extra/scans/memo.txt", "ok", "", 1)],
        chunk_rows=[
            ("alpha.txt#0", "alpha.txt", 0, "alpha one", 1),
            ("alpha.txt#1", "alpha.txt", 1, "alpha two", 1),
            ("alpha.txt#ocr-abc12345-0", "alpha.txt", 2, "alpha ocr page", 2),
            ("extra/scans/memo.txt#0", "extra/scans/memo.txt", 3, "memo text", 1),
        ],
    )
    before = cg.snapshot_db_state(cold_db)
    after = cg.snapshot_db_state(warm_db)
    assert cg.compare_db_snapshots(before, after) == []


def test_warm_reingest_detects_content_and_count_changes(tmp_path: Path) -> None:
    """Ticket 374: the warm check must still fail on real content changes."""
    good_db = tmp_path / "good.db"
    _create_fake_ingest_db(
        good_db,
        files_rows=[("alpha.txt", "ok", "", 2)],
        chunk_rows=[
            ("alpha.txt#0", "alpha.txt", 0, "alpha one", 1),
            ("alpha.txt#1", "alpha.txt", 1, "alpha two", 1),
        ],
    )
    before = cg.snapshot_db_state(good_db)

    # text changed -> per-file content diff naming the file
    bad_text_db = tmp_path / "bad_text.db"
    _create_fake_ingest_db(
        bad_text_db,
        files_rows=[("alpha.txt", "ok", "", 2)],
        chunk_rows=[
            ("alpha.txt#0", "alpha.txt", 0, "alpha one", 1),
            ("alpha.txt#1", "alpha.txt", 1, "alpha CHANGED", 1),
        ],
    )
    diffs = cg.compare_db_snapshots(before, cg.snapshot_db_state(bad_text_db))
    assert any("chunk_data content changed for 'alpha.txt'" in d for d in diffs)
    assert any("alpha CHANGED" in d for d in diffs)

    # within-file order changed -> diff
    bad_order_db = tmp_path / "bad_order.db"
    _create_fake_ingest_db(
        bad_order_db,
        files_rows=[("alpha.txt", "ok", "", 2)],
        chunk_rows=[
            ("alpha.txt#1", "alpha.txt", 0, "alpha two", 1),
            ("alpha.txt#0", "alpha.txt", 1, "alpha one", 1),
        ],
    )
    assert cg.compare_db_snapshots(before, cg.snapshot_db_state(bad_order_db)) != []

    # row count changed -> diff naming both counts
    bad_count_db = tmp_path / "bad_count.db"
    _create_fake_ingest_db(
        bad_count_db,
        files_rows=[("alpha.txt", "ok", "", 1)],
        chunk_rows=[("alpha.txt#0", "alpha.txt", 0, "alpha one", 1)],
    )
    diffs = cg.compare_db_snapshots(before, cg.snapshot_db_state(bad_count_db))
    assert any("chunk_data changed (2 vs 1 rows)" in d for d in diffs)

    # files table changed -> diff
    bad_files_db = tmp_path / "bad_files.db"
    _create_fake_ingest_db(
        bad_files_db,
        files_rows=[("alpha.txt", "ok", "", 99)],
        chunk_rows=[
            ("alpha.txt#0", "alpha.txt", 0, "alpha one", 1),
            ("alpha.txt#1", "alpha.txt", 1, "alpha two", 1),
        ],
    )
    diffs = cg.compare_db_snapshots(before, cg.snapshot_db_state(bad_files_db))
    assert any("files table changed" in d for d in diffs)

    # file_cards changed -> diff
    conn = sqlite3.connect(bad_files_db)
    try:
        conn.execute("UPDATE file_cards SET card_text = ? WHERE rel_key = 'alpha.txt'", ("{}",))
        conn.commit()
    finally:
        conn.close()
    diffs = cg.compare_db_snapshots(before, cg.snapshot_db_state(bad_files_db))
    assert any("file_cards changed" in d for d in diffs)


def test_main_relative_out_parse_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ticket 374: ``--out`` as a relative path must run the full parse stage.

    Before the fix this crashed with
    ``ValueError: relative path can't be expressed as a file URI`` (DbIndex
    as_uri) once the interrupted-OCR resume check opened the relative DB path.
    """
    corpus_src, golden = _write_golden_fixture(tmp_path)
    monkeypatch.chdir(tmp_path)
    rc = cg.main(
        [
            "--stage",
            "parse",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            "rel_out_374",
            "--pi-limits",
            "off",
        ]
    )
    assert rc == 0, capsys.readouterr().err
    out_dir = tmp_path / "rel_out_374"
    assert (out_dir / "report.json").is_file()
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    parse_s = rep["stages"]["parse"]
    assert parse_s["passed"] is True
    assert parse_s["warm_reingest"]["passed"] is True
    assert parse_s["ocr_resume"]["passed"] is True


def test_ocr_stage_scores_mixed_pdf_on_ocr_chunks_only(tmp_path: Path) -> None:
    """A mixed native+scan PDF is scored on its OCR chunks, not its born-digital page."""
    golden = tmp_path / "golden"
    (golden / "ocr_ground_truth").mkdir(parents=True)
    truth = "Valve V-19 pressure: 6.4 bar Retest due: 2027-02-15"
    (golden / "ocr_ground_truth" / "mixed.txt").write_text(truth, encoding="utf-8")
    expectations = {
        "schema_version": 1,
        "files": {
            "extra/scans/mixed.pdf": {
                "expected_status": "ok",
                "requires_ocr": True,
                "must_contain": ["V-19", "Harbor Pipeline"],
                "ocr_truth_file": "ocr_ground_truth/mixed.txt",
                "ocr_metric": "cer_f",
                "max_cer": 0.05,
                "min_number_recall": 0.95,
            },
        },
    }
    db = tmp_path / "mixed.db"
    _create_fake_ingest_db(
        db,
        files_rows=[("extra/scans/mixed.pdf", "ok", "", 2)],
        chunk_rows=[
            ("m1", "extra/scans/mixed.pdf", 0, "Harbor Pipeline Inspection Report Inspector", 1),
            ("m2", "extra/scans/mixed.pdf", 1, truth, 2),
        ],
    )
    conn = sqlite3.connect(db)
    try:
        conn.execute("UPDATE chunk_data SET converter = 'legacy' WHERE chunk_id = 'm1'")
        conn.execute("UPDATE chunk_data SET converter = 'ocr' WHERE chunk_id = 'm2'")
        conn.commit()
    finally:
        conn.close()
    eng = {"rapidocr_available": True, "tesseract_available": False, "tesseract_status": "SKIPPED"}
    res = cg.evaluate_ocr_stage(db, golden, expectations, engines_info=eng)
    assert res["passed"] is True
    assert res["files"][0]["cer_f"] == 0.0


# --- 6. Stage ocr (CER-F, CER-UF, number recall, no-text pages) ----------------
def test_ocr_stage_cer_f_cer_uf_ceilings_and_failures(tmp_path: Path) -> None:
    golden = tmp_path / "golden"
    (golden / "ocr_ground_truth").mkdir(parents=True)
    (golden / "ocr_ground_truth" / "clean.txt").write_text(
        "Grant ID KMR-2026-418 award $184,500 PI Dr. Liora Vance", encoding="utf-8"
    )
    (golden / "ocr_ground_truth" / "twocol.txt").write_text(
        "Left col telescope mirror 2.4 meters. Right col elevation 2,815 m.", encoding="utf-8"
    )
    expectations = {
        "schema_version": 1,
        "files": {
            "extra/scans/clean.pdf": {
                "expected_status": "ok",
                "requires_ocr": True,
                "must_contain": ["KMR-2026-418", "184,500"],
                "ocr_truth_file": "ocr_ground_truth/clean.txt",
                "ocr_metric": "cer_f",
                "max_cer": 0.10,
                "min_number_recall": 0.95,
            },
            "extra/scans/twocol.pdf": {
                "expected_status": "ok",
                "requires_ocr": True,
                "must_contain": ["2.4 meters", "2,815"],
                "ocr_truth_file": "ocr_ground_truth/twocol.txt",
                "ocr_metric": "cer_uf",
                "max_cer": 0.12,
                "min_number_recall": 0.90,
            },
        },
    }

    # Passing DB: twocol has column-swapped order (high strict CER, ~0 CER-UF!)
    good_db = tmp_path / "ocr_good.db"
    _create_fake_ingest_db(
        good_db,
        files_rows=[
            ("extra/scans/clean.pdf", "ok", "", 1),
            ("extra/scans/twocol.pdf", "ok", "", 1),
        ],
        chunk_rows=[
            (
                "o1",
                "extra/scans/clean.pdf",
                0,
                "Grant ID KMR-2026-418 award $184,500 PI Dr. Liora Vance",
                1,
            ),
            (
                "o2",
                "extra/scans/twocol.pdf",
                0,
                "Right col elevation 2,815 m. Left col telescope mirror 2.4 meters.",
                1,
            ),
        ],
        image_rows=[("extra/scans/clean.pdf", "page=1", "read", "pdf_scan_page", "")],
    )
    eng = {
        "rapidocr_available": True,
        "tesseract_available": False,
        "tesseract_status": "SKIPPED (binary absent)",
    }
    ok_res = cg.evaluate_ocr_stage(good_db, golden, expectations, engines_info=eng)
    assert ok_res["passed"] is True
    assert ok_res["engines"]["tesseract_status"].startswith("SKIPPED")
    twocol_row = next(f for f in ok_res["files"] if f["rel_key"] == "extra/scans/twocol.pdf")
    assert twocol_row["cer_strict"] > 0.30
    assert twocol_row["cer_uf"] <= 0.05

    # Failing DB: corrupted numbers, high CER, and unread page reported
    bad_db = tmp_path / "ocr_bad.db"
    _create_fake_ingest_db(
        bad_db,
        files_rows=[
            ("extra/scans/clean.pdf", "ok", "", 1),
            ("extra/scans/twocol.pdf", "ok", "", 1),
        ],
        chunk_rows=[
            ("o1", "extra/scans/clean.pdf", 0, "garbled wrong text 999", 1),
            (
                "o2",
                "extra/scans/twocol.pdf",
                0,
                "Right col elevation 2,815 m. Left col telescope mirror 2.4 meters.",
                1,
            ),
        ],
        image_rows=[("extra/scans/blank.pdf", "page=1", "unread", "pdf_scan_page", "")],
    )
    bad_res = cg.evaluate_ocr_stage(bad_db, golden, expectations, engines_info=eng)
    assert bad_res["passed"] is False
    assert len(bad_res["pages_no_text"]) == 1
    assert bad_res["pages_no_text"][0]["rel_key"] == "extra/scans/blank.pdf"
    assert any("clean.pdf" in msg for msg in bad_res["failures"])


# --- 7. Questions stage, scoring, baseline, exit codes & Gemini cap -----------
def test_questions_scoring_rules_indian_commas_and_hygiene() -> None:
    row_indian = {
        "id": "q-ind",
        "tier": "core",
        "stratum": "table_lookup",
        "question": "Population?",
        "gold_answer": "30216492",
        "unanswerable": False,
        "scoring": {"type": "int", "rel_tol": 0.01, "abs_tol": 0.0},
    }
    res_ok = cg.score_question_row(
        row_indian, {"status": "accepted", "spoken": "As per report: 3,02,16,492 people."}
    )
    assert res_ok["verdict"] == "right"

    row_list = {
        "id": "q-list",
        "tier": "core",
        "stratum": "single_fact",
        "question": "Which bays?",
        "gold_answer": "B-14, C-02",
        "unanswerable": False,
        "scoring": {"type": "list"},
    }
    assert (
        cg.score_question_row(row_list, {"status": "accepted", "spoken": "C-02; B-14"})["verdict"]
        == "right"
    )

    # Judge fallback
    row_free = {
        "id": "q-free",
        "tier": "core",
        "stratum": "single_fact",
        "question": "Why closed?",
        "gold_answer": "Storm maintenance",
        "unanswerable": False,
        "scoring": {"type": "judge"},
    }
    res_j = cg.score_question_row(
        row_free,
        {"status": "accepted", "spoken": "Closed due to severe weather repairs."},
        judge_fn=lambda _r, _s: ("right", "matches meaning"),
    )
    assert res_j["verdict"] == "right"

    assert "raw_url" in cg.check_spoken_hygiene("See https://example.com/a.pdf")
    assert "raw_file_extension" in cg.check_spoken_hygiene("From report.xlsx it is 5.")
    assert cg.check_spoken_hygiene("From your budget report: 5 million dollars.") == []


def test_questions_stage_strata_baseline_and_exit_codes(tmp_path: Path) -> None:
    corpus_src, golden = _write_golden_fixture(tmp_path)
    out1 = tmp_path / "run1"
    db1 = tmp_path / "db1.db"
    _create_fake_ingest_db(
        db1,
        files_rows=[("alpha.txt", "ok", "", 1), ("extra/scans/memo.txt", "ok", "", 1)],
        chunk_rows=[("c1", "alpha.txt", 0, "184,500", 1)],
    )

    async def fake_ask_pass(row: dict[str, Any]) -> dict[str, Any]:
        if row["id"] == "gld-001":
            return {
                "status": "accepted",
                "spoken": "184,500 dollars",
                "file": "alpha.txt",
                "calls": 1,
                "seconds": 0.2,
            }
        if row["id"] == "gld-002":
            return {
                "status": "accepted",
                "spoken": "North Dock rose 18.4%",
                "file": "extra/scans/memo.txt",
                "calls": 1,
                "seconds": 0.3,
            }
        if row["id"] == "gld-003":
            return {
                "status": "none",
                "spoken": "I cannot find that in your documents.",
                "file": None,
                "calls": 1,
                "seconds": 0.1,
            }
        raise AssertionError(f"unexpected active row {row['id']}")

    # Run 1 (no baseline -> passes with no-baseline note)
    q1 = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db1,
        corpus_dir=corpus_src,
        out_dir=out1,
        answerer="qwen",
        tier="core",
        ask_fn=fake_ask_pass,
    )
    assert q1["passed"] is True
    assert q1["no_baseline_note"] is not None
    assert q1["counts"]["pending_369"] == 1
    assert q1["counts"]["pending_359c"] == 1
    assert q1["counts"]["active"] == 3
    assert q1["overall"]["accuracy"] == 1.0
    assert q1["overall"]["right_file_rate"] == 1.0
    assert q1["per_stratum"]["single_fact"]["right_file_rate"] == 1.0

    # Write report1 as baseline
    rep1 = {
        "run_id": "run1",
        "timestamp": "2026-12-03T00:00:00+00:00",
        "git_sha": "deadbeef",
        "stage": "questions",
        "answerer": "qwen",
        "lane": "wholedoc",
        "tier": "core",
        "flags": {},
        "flags_raw": "",
        "pi_limits": {"enabled": False, "mechanism": "off", "note": "off"},
        "manifest": {"status": "verified"},
        "stages": {"questions": q1},
        "passed": True,
        "exit_code": 0,
    }
    (out1 / "report.json").write_text(json.dumps(rep1), encoding="utf-8")
    (out1 / "report.md").write_text(cg.format_report_md(rep1), encoding="utf-8")
    assert "Right-File Rate" in (out1 / "report.md").read_text(encoding="utf-8")

    # Run 2: same pass against baseline -> passes
    out2 = tmp_path / "run2"
    q2 = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db1,
        corpus_dir=corpus_src,
        out_dir=out2,
        answerer="qwen",
        tier="core",
        baseline=out1,
        ask_fn=fake_ask_pass,
    )
    assert q2["passed"] is True
    assert q2["baseline_comparison"]["passed"] is True

    # Run 3: a right row turns wrong -> FAILS baseline gate
    async def fake_ask_regress_wrong(row: dict[str, Any]) -> dict[str, Any]:
        if row["id"] == "gld-001":
            return {
                "status": "accepted",
                "spoken": "999 dollars",
                "file": "alpha.txt",
                "calls": 1,
                "seconds": 0.2,
            }
        return await fake_ask_pass(row)

    q3 = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db1,
        corpus_dir=corpus_src,
        out_dir=tmp_path / "run3",
        answerer="qwen",
        tier="core",
        baseline=out1,
        ask_fn=fake_ask_regress_wrong,
    )
    assert q3["passed"] is False
    assert q3["baseline_comparison"]["regressions"][0]["id"] == "gld-001"

    # Run 4: a right row turns abstained -> FAILS baseline gate
    async def fake_ask_regress_abstain(row: dict[str, Any]) -> dict[str, Any]:
        if row["id"] == "gld-002":
            return {
                "status": "none",
                "spoken": "Not found.",
                "file": None,
                "calls": 1,
                "seconds": 0.2,
            }
        return await fake_ask_pass(row)

    q4 = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db1,
        corpus_dir=corpus_src,
        out_dir=tmp_path / "run4",
        answerer="qwen",
        tier="core",
        baseline=out1,
        ask_fn=fake_ask_regress_abstain,
    )
    assert q4["passed"] is False
    assert q4["baseline_comparison"]["regressions"][0]["current"] == "abstain"


# --- 8. Gemini fake-transport cap, SpendLedger, PROVIDER_FAILOVER, LOOKS.md ----
def test_gemini_fake_transport_cap_ledger_and_looks_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus_src, golden = _write_golden_fixture(tmp_path)
    out_dir = tmp_path / "gem_out"
    db_path = out_dir / "corpus.db"
    cg.build_corpus(corpus_src, golden, out_dir)
    from voice_agent.rag.ingest import ingest

    ingest(out_dir / "corpus", db_path, workers=0, ocr_run=False)

    # Stub voice_pipeline modules so this runs in root .venv without pipecat
    async def fake_read_documents(question: str, *, context: Any, request: Any, **_kw: Any) -> Any:
        _ctx = await context(question)
        reply = await request(
            "SYS", "X" * 40_000, {"type": "object"}, thinking="low", max_output_tokens=1500
        )
        obj = json.loads(reply)
        return SimpleNamespace(
            status=obj["status"],
            spoken=obj["answer"],
            file=obj.get("file"),
            files=[obj["file"]] if obj.get("file") else [],
            calls=1,
        )

    fake_vp = types.ModuleType("voice_pipeline")
    fake_ask_mod = types.ModuleType("voice_pipeline.ask_documents")
    fake_ask_mod.ask_documents = fake_read_documents  # type: ignore[attr-defined]
    fake_ans_mod = types.ModuleType("voice_pipeline.doc_answer")
    fake_ans_mod.passages_with_meta = lambda raw: [{"text": raw, "source": "alpha.txt"}]  # type: ignore[attr-defined]
    fake_rdr_mod = types.ModuleType("voice_pipeline.doc_reader")
    fake_rdr_mod.read_documents = fake_read_documents  # type: ignore[attr-defined]
    # ticket 380: ci_gate also imports the arm-A segment splitter from doc_reader;
    # this test runs DOC_MULTIFILE off, so the stub is never called
    fake_rdr_mod.multifile_segments = lambda _q: []  # type: ignore[attr-defined]
    # ticket 368: ci_gate gates the multi-file path with the rules-only intent parser
    fake_intent_mod = types.ModuleType("voice_pipeline.intent_parser")
    fake_intent_mod.use_multifile = lambda _q, _files: False  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "voice_pipeline", fake_vp)
    monkeypatch.setitem(sys.modules, "voice_pipeline.ask_documents", fake_ask_mod)
    monkeypatch.setitem(sys.modules, "voice_pipeline.doc_answer", fake_ans_mod)
    monkeypatch.setitem(sys.modules, "voice_pipeline.doc_reader", fake_rdr_mod)
    monkeypatch.setitem(sys.modules, "voice_pipeline.intent_parser", fake_intent_mod)

    transport_calls: list[dict[str, Any]] = []

    class FakeGeminiTransport:
        def post(self, payload: dict[str, Any]) -> dict[str, Any]:
            transport_calls.append(payload)
            idx = len(transport_calls)
            if idx == 1:
                reply = {"status": "answer", "answer": "184,500 USD", "file": "alpha.txt"}
            else:
                reply = {
                    "status": "answer",
                    "answer": "North Dock, up 18.4%",
                    "file": "extra/scans/memo.txt",
                }
            return {
                "text": json.dumps(reply),
                "usage": {"prompt_tokens": 10_000, "completion_tokens": 400},
            }

    ledger_path = tmp_path / "spend_ledger.csv"
    # Each call costs: 10000*0.30/1e6 + 400*2.50/1e6 = 0.003 + 0.001 = $0.004.
    # Pre-call check uses est_in = ~10000 tokens ($0.003).
    # With max_usd=0.0075: call 1 fits ($0.003 <= 0.0075, records $0.004),
    # call 2 fits ($0.004 + $0.003 = $0.007 <= 0.0075, records $0.004 -> total $0.008),
    # call 3 is REFUSED BEFORE hitting transport ($0.008 + $0.003 > $0.0075)!
    monkeypatch.delenv("PROVIDER_FAILOVER", raising=False)
    q_res = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=out_dir / "corpus",
        out_dir=out_dir,
        answerer="gemini",
        max_usd=0.0075,
        tier="core",
        ledger_path=ledger_path,
        transport=FakeGeminiTransport(),
    )

    printed = capsys.readouterr().out
    assert "Gemini estimate:" in printed
    assert "cap = $0.0075" in printed
    assert os.environ.get("PROVIDER_FAILOVER") == "off"
    assert len(transport_calls) == 2
    assert q_res["stopped_at_cap"] is True
    assert q_res["passed"] is False
    assert q_res["counts"]["answered"] == 2
    assert ledger_path.is_file()
    lines = ledger_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3  # header + 2 calls

    # A second invocation sharing the same ledger refuses before calling transport
    calls_before = len(transport_calls)
    q_res2 = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db_path,
        corpus_dir=out_dir / "corpus",
        out_dir=tmp_path / "gem_out2",
        answerer="gemini",
        max_usd=0.0075,
        tier="core",
        ledger_path=ledger_path,
        transport=FakeGeminiTransport(),
    )
    assert len(transport_calls) == calls_before
    assert q_res2["stopped_at_cap"] is True
    assert q_res2["counts"]["answered"] == 0

    # Verify CLI end-to-end with patched run_questions_stage writes report.json, report.md, LOOKS.md
    # CI_GATE_QUESTIONS_INPROC: test-only switch (ticket 379) so the patched
    # in-process run_questions_stage is used instead of spawning the pipeline child.
    monkeypatch.setenv("CI_GATE_QUESTIONS_INPROC", "1")
    monkeypatch.setattr(
        cg,
        "run_questions_stage",
        lambda **_kw: {
            "enabled": True,
            "passed": True,
            "no_baseline_note": "no baseline",
            "stopped_at_cap": False,
            "tier": "core",
            "lane": "wholedoc",
            "answerer": "gemini",
            "counts": {
                "total_loaded": 1,
                "in_tier": 1,
                "active": 1,
                "answered": 1,
                "skipped_web": 0,
                "pending_369": 0,
                "pending_359c": 0,
            },
            "overall": {
                "n": 1,
                "answerable": 1,
                "unanswerable": 0,
                "right": 1,
                "wrong": 0,
                "abstain": 0,
                "error": 0,
                "accuracy": 1.0,
                "right_file_rate": 1.0,
                "acc_when_right_file": 1.0,
                "acc_when_wrong_file": None,
                "war_clean": 0.0,
                "decoys_answered": 0,
                "decoys_total": 0,
                "p50_s": 0.1,
                "p95_s": 0.1,
                "tokens_in": 100,
                "tokens_out": 20,
                "usd": 0.004,
            },
            "safety_subgate": {
                "passed": True,
                "decoys_answered": 0,
                "decoys_total": 0,
                "max_decoys_allowed": 1,
                "war_clean": 0.0,
                "max_war_clean": 0.12,
                "hygiene_violations": 0,
                "hygiene_details": [],
            },
            "per_stratum": {
                "single_fact": {
                    "n": 1,
                    "right": 1,
                    "wrong": 0,
                    "abstain": 0,
                    "accuracy": 1.0,
                    "right_file_rate": 1.0,
                    "war_clean": 0.0,
                    "decoys_answered": 0,
                    "decoys_total": 0,
                }
            },
            "spend": {
                "est_usd_before": 0.01,
                "run_usd": 0.004,
                "ledger_total_usd": 0.004,
                "max_usd": 0.5,
                "stopped_at_cap": False,
            },
            "rows": [],
        },
    )
    cli_out = tmp_path / "cli_gem_out"
    (cli_out).mkdir(parents=True)
    _create_fake_ingest_db(
        cli_out / "corpus.db", [("alpha.txt", "ok", "", 1)], [("c1", "alpha.txt", 0, "184,500", 1)]
    )
    rc = cg.main(
        [
            "--stage",
            "questions",
            "--answerer",
            "gemini",
            "--max-usd",
            "0.5",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(cli_out),
            "--pi-limits",
            "off",
        ]
    )
    assert rc == 0
    assert (cli_out / "report.json").is_file()
    assert (cli_out / "report.md").is_file()
    looks = golden / "LOOKS.md"
    assert looks.is_file()
    looks_txt = looks.read_text(encoding="utf-8")
    assert "gemini" in looks_txt
    assert "$0.0040" in looks_txt


# --- Ticket 378: input pre-validation & always-write reports ---------------------


def test_main_missing_questions_fails_before_stages_and_writes_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing questions.jsonl must fail in pre-validation -- before parse/ocr --
    and report.json/report.md must still be written."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    (golden / "questions.jsonl").unlink()
    (golden / "MANIFEST.json").unlink()  # its seal references the deleted file
    stages_ran = {"parse": False, "ocr": False, "questions": False}

    def _no_parse(*a, **k):
        stages_ran["parse"] = True
        raise AssertionError("parse stage must not run when questions.jsonl is missing")

    def _no_ocr(*a, **k):
        stages_ran["ocr"] = True
        raise AssertionError("ocr stage must not run when questions.jsonl is missing")

    monkeypatch.setattr(cg, "run_parse_stage", _no_parse)
    monkeypatch.setattr(cg, "evaluate_ocr_stage", _no_ocr)
    out_dir = tmp_path / "out378_missing_q"
    rc = cg.main(
        [
            "--stage",
            "all",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--pi-limits",
            "off",
            "--answerer",
            "qwen",
        ]
    )
    assert rc == 1
    assert stages_ran == {"parse": False, "ocr": False, "questions": False}
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    assert rep["error"] is not None and "questions.jsonl" in rep["error"]
    assert rep["stages"] == {}
    md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "Error" in md and "questions.jsonl" in md


def test_main_invalid_questions_schema_fails_fast_and_writes_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A schema-invalid questions.jsonl (valid JSON) fails pre-validation, before
    any stage, and the report is written."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    q_path = golden / "questions.jsonl"
    # valid JSON, invalid schema (missing 'tier')
    q_path.write_text(
        json.dumps(
            {
                "id": "gld-001",
                "stratum": "single_fact",
                "question": "x?",
                "gold_answer": "y",
                "unanswerable": False,
                "scoring": {"type": "int"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    man = json.loads((golden / "MANIFEST.json").read_text(encoding="utf-8"))
    man["files"]["questions.jsonl"] = _sha256(q_path)
    (golden / "MANIFEST.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
    stages_ran = {"parse": False}

    def _no_parse(*a, **k):
        stages_ran["parse"] = True
        raise AssertionError("parse must not run")

    monkeypatch.setattr(cg, "run_parse_stage", _no_parse)
    out_dir = tmp_path / "out378_bad_q"
    rc = cg.main(
        [
            "--stage",
            "all",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--pi-limits",
            "off",
            "--answerer",
            "qwen",
        ]
    )
    assert rc == 1
    assert stages_ran["parse"] is False
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    assert "tier" in rep["error"]
    assert (out_dir / "report.md").is_file()


def test_main_later_stage_failure_still_writes_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a later stage raises, report.json/report.md are still written with
    the stage results gathered so far (parse + ocr here)."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    # Test-only switch (ticket 379): keep the questions stage in-process so the
    # monkeypatched run_questions_stage is the one that raises.
    monkeypatch.setenv("CI_GATE_QUESTIONS_INPROC", "1")
    monkeypatch.setattr(
        cg, "evaluate_ocr_stage", lambda *a, **k: {"enabled": False, "passed": True, "stub": True}
    )
    monkeypatch.setattr(
        cg,
        "run_questions_stage",
        lambda *a, **k: (_ for _ in ()).throw(cg.GateError("synthetic questions-stage failure")),
    )
    out_dir = tmp_path / "out378_later_fail"
    rc = cg.main(
        [
            "--stage",
            "all",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--pi-limits",
            "off",
            "--answerer",
            "qwen",
        ]
    )
    assert rc == 1
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    # earlier stage results are preserved in the report
    assert rep["stages"]["parse"]["passed"] is True
    assert rep["stages"]["ocr"]["stub"] is True
    assert "questions" not in rep["stages"]
    assert rep["error"] is not None and "synthetic questions-stage failure" in rep["error"]
    md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "synthetic questions-stage failure" in md


# --- Ticket 379: pipeline-venv questions child, preflight, crash-safe report ---


def _canned_questions_stage() -> dict[str, Any]:
    """A complete, JSON-safe questions stage result for fake-child handoff tests."""
    stratum = {
        "n": 3,
        "answerable": 2,
        "unanswerable": 1,
        "right": 3,
        "wrong": 0,
        "abstain": 0,
        "error": 0,
        "accuracy": 1.0,
        "right_file_rate": 1.0,
        "acc_when_right_file": 1.0,
        "acc_when_wrong_file": None,
        "abstained_on_answerable": 0,
        "decoys_answered": 0,
        "decoys_total": 1,
        "war_clean": 0.0,
        "p50_s": 0.1,
        "p95_s": 0.2,
        "tokens_in": 10,
        "tokens_out": 5,
        "usd": 0.0,
    }
    return {
        "enabled": True,
        "passed": True,
        "no_baseline_note": "no baseline provided; reporting metrics only",
        "stopped_at_cap": False,
        "tier": "core",
        "lane": "wholedoc",
        "answerer": "qwen",
        "limit": 3,
        "counts": {
            "total_loaded": 3,
            "in_tier": 3,
            "active": 3,
            "answered": 3,
            "skipped_web": 0,
            "pending_369": 0,
            "pending_359c": 0,
        },
        "overall": stratum,
        "safety_subgate": {
            "passed": True,
            "decoys_answered": 0,
            "decoys_total": 1,
            "max_decoys_allowed": 1,
            "war_clean": 0.0,
            "max_war_clean": 0.12,
            "hygiene_violations": 0,
            "hygiene_details": [],
        },
        "per_stratum": {"single_fact": stratum},
        "skipped_web_rows": [],
        "pending_369_rows": [],
        "pending_359c_rows": [],
        "baseline_comparison": None,
        "spend": {
            "est_usd_before": 0.0,
            "run_usd": 0.0,
            "ledger_total_usd": 0.0,
            "max_usd": None,
            "stopped_at_cap": False,
        },
        "rows": [],
    }


def test_questions_child_handoff_with_fake_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unit: parent->child argv+spec handoff and child->parent result merge, with a
    fake child executable standing in for the pipeline venv python (ticket 379)."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    out_dir = tmp_path / "out379_handoff"
    out_dir.mkdir(parents=True)
    _create_fake_ingest_db(
        out_dir / "corpus.db",
        files_rows=[("alpha.txt", "ok", "", 1)],
        chunk_rows=[("c1", "alpha.txt", 0, "184,500", 1)],
    )
    canned = _canned_questions_stage()
    argv_seen = tmp_path / "argv_seen.json"
    fake_exe = tmp_path / "fake_pipeline_py"
    fake_exe.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"canned = {canned!r}\n"
        "spec = json.load(open(sys.argv[3]))\n"
        f"json.dump(list(sys.argv[1:]), open({str(argv_seen)!r}, 'w'))\n"
        "assert spec['marker'] == 'ci-gate-questions-child'\n"
        "assert spec['answerer'] == 'qwen'\n"
        "open(spec['result_path'], 'w').write(json.dumps({'ok': True, 'result': canned}))\n"
        "print('fake-child-ok')\n",
        encoding="utf-8",
    )
    fake_exe.chmod(0o755)
    monkeypatch.setenv("CI_GATE_PIPELINE_PYTHON", str(fake_exe))
    monkeypatch.setattr(
        cg,
        "preflight_pipeline_import",
        lambda p, **k: {"ok": True, "python": str(p), "reason": "", "detail": "fake"},
    )
    rc = cg.main(
        [
            "--stage",
            "questions",
            "--answerer",
            "qwen",
            "--tier",
            "core",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--reuse-corpus",
            "--pi-limits",
            "off",
            "--limit",
            "3",
        ]
    )
    err = capsys.readouterr().err
    assert rc == 0, err
    # Child was invoked as <python> scripts/ci_gate.py --child-questions <spec.json>
    argv_seen_list = json.loads(argv_seen.read_text(encoding="utf-8"))
    assert argv_seen_list[0].endswith("scripts/ci_gate.py")
    assert argv_seen_list[1] == "--child-questions"
    spec = json.loads((out_dir / "questions_child_spec.json").read_text(encoding="utf-8"))
    assert argv_seen_list[2] == str(out_dir / "questions_child_spec.json")
    # Arg handoff via the JSON spec
    assert spec["answerer"] == "qwen"
    assert spec["tier"] == "core"
    assert spec["limit"] == 3
    assert spec["db_path"] == str(out_dir / "corpus.db")
    assert spec["questions_path"] == str(golden / "questions.jsonl")
    assert spec["flags"] == {}
    assert spec["max_usd"] is None
    assert spec["baseline"] is None
    # Parent merged the child's result into the report
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    q = rep["stages"]["questions"]
    assert q["counts"]["answered"] == 3
    assert q["overall"]["accuracy"] == 1.0
    assert q["child"]["python"] == str(fake_exe)
    assert q["child"]["rc"] == 0
    assert rep["pipeline_python"] == str(fake_exe)
    assert rep["limit"] == 3
    assert (out_dir / "report.md").is_file()
    md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "Child" in md and "Limit" in md


def test_preflight_pipeline_import_reports_failure_reason(tmp_path: Path) -> None:
    """Preflight returns ok/failure-reason/timeout for good/bad/slow pythons."""
    bad = tmp_path / "badpy"
    bad.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "sys.stderr.write('ImportError: cannot import name MCPError from mcp.shared."
        "exceptions\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    bad.chmod(0o755)
    res = cg.preflight_pipeline_import(bad)
    assert res["ok"] is False
    assert "MCPError" in res["reason"]

    good = tmp_path / "goodpy"
    good.write_text("#!/usr/bin/env python3\nprint('ok /x/ask_documents.py')\n", encoding="utf-8")
    good.chmod(0o755)
    res2 = cg.preflight_pipeline_import(good)
    assert res2["ok"] is True
    assert res2["reason"] == ""
    assert "ask_documents" in res2["detail"]

    slow = tmp_path / "slowpy"
    slow.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(10)\n", encoding="utf-8")
    slow.chmod(0o755)
    res3 = cg.preflight_pipeline_import(slow, timeout_s=1)
    assert res3["ok"] is False
    assert "timed out" in res3["reason"]


def test_locate_pipeline_python_env_and_fail_fast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path / "some_python"
    p.write_text("x", encoding="utf-8")
    monkeypatch.setenv("CI_GATE_PIPELINE_PYTHON", str(p))
    assert cg.locate_pipeline_python() == p

    monkeypatch.setenv("CI_GATE_PIPELINE_PYTHON", str(tmp_path / "missing_python"))
    with pytest.raises(cg.GateError, match="CI_GATE_PIPELINE_PYTHON"):
        cg.locate_pipeline_python()

    monkeypatch.delenv("CI_GATE_PIPELINE_PYTHON")
    monkeypatch.setattr(cg, "REPO_ROOT", tmp_path)  # tmp dir has no pipeline/.venv
    with pytest.raises(cg.GateError, match="pipeline venv python not found"):
        cg.locate_pipeline_python()


def test_main_unexpected_import_error_still_writes_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 379 repro of the missing-report crash: a stage raising a non-GateError
    (the observed crash was an ImportError from voice_pipeline.ask_documents in the
    root venv) must still yield report.json/report.md with the stages completed so
    far plus an error field, and a nonzero exit code."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    monkeypatch.setattr(
        cg,
        "preflight_pipeline_import",
        lambda p, **k: {"ok": True, "python": str(p), "reason": "", "detail": "fake"},
    )
    monkeypatch.setattr(
        cg,
        "run_parse_stage",
        lambda **_kw: (_ for _ in ()).throw(
            ImportError("cannot import name 'MCPError' from 'mcp.shared.exceptions'")
        ),
    )
    out_dir = tmp_path / "out379_crash"
    rc = cg.main(
        [
            "--stage",
            "all",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--pi-limits",
            "off",
            "--answerer",
            "qwen",
        ]
    )
    assert rc == 1
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    assert rep["error"] is not None and "ImportError" in rep["error"] and "MCPError" in rep["error"]
    assert rep["stages"] == {}
    md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "Error" in md and "MCPError" in md


def test_main_unexpected_error_in_later_stage_preserves_earlier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-GateError (RuntimeError) in a later stage: earlier stage results are
    preserved in the report, the error is recorded, rc != 0 (ticket 379)."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    monkeypatch.setenv("CI_GATE_QUESTIONS_INPROC", "1")
    monkeypatch.setattr(
        cg,
        "preflight_pipeline_import",
        lambda p, **k: {"ok": True, "python": str(p), "reason": "", "detail": "fake"},
    )

    def _ocr_boom(*_a, **_k):
        raise RuntimeError("synthetic ocr engine crash")

    monkeypatch.setattr(cg, "evaluate_ocr_stage", _ocr_boom)
    monkeypatch.setattr(
        cg,
        "run_questions_stage",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("questions must not run")),
    )
    out_dir = tmp_path / "out379_later"
    rc = cg.main(
        [
            "--stage",
            "all",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--pi-limits",
            "off",
            "--answerer",
            "qwen",
        ]
    )
    assert rc == 1
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["stages"]["parse"]["passed"] is True
    assert "ocr" not in rep["stages"]
    assert "questions" not in rep["stages"]
    assert "RuntimeError" in rep["error"] and "synthetic ocr engine crash" in rep["error"]
    md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "synthetic ocr engine crash" in md


def test_main_questions_child_failure_writes_report_with_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A crashing questions child (nonzero exit + ok:false result JSON) must surface
    in the report's error field with the child's reason; rc != 0 (ticket 379)."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    out_dir = tmp_path / "out379_child_fail"
    out_dir.mkdir(parents=True)
    _create_fake_ingest_db(
        out_dir / "corpus.db",
        files_rows=[("alpha.txt", "ok", "", 1)],
        chunk_rows=[("c1", "alpha.txt", 0, "184,500", 1)],
    )
    fake_exe = tmp_path / "fake_pipeline_py"
    fake_exe.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "spec = json.load(open(sys.argv[3]))\n"
        "payload = {\n"
        "    'ok': False,\n"
        "    'error': \"ImportError: cannot import name 'MCPError' from mcp.shared."
        "exceptions'\",\n"
        "    'traceback': 'Traceback (most recent call last):\\nImportError: MCPError\\n',\n"
        "}\n"
        "open(spec['result_path'], 'w').write(json.dumps(payload))\n"
        "sys.exit(3)\n",
        encoding="utf-8",
    )
    fake_exe.chmod(0o755)
    monkeypatch.setenv("CI_GATE_PIPELINE_PYTHON", str(fake_exe))
    monkeypatch.setattr(
        cg,
        "preflight_pipeline_import",
        lambda p, **k: {"ok": True, "python": str(p), "reason": "", "detail": "fake"},
    )
    rc = cg.main(
        [
            "--stage",
            "questions",
            "--answerer",
            "qwen",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--reuse-corpus",
            "--pi-limits",
            "off",
        ]
    )
    assert rc == 1
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "report.md").is_file()
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    assert rep["stages"] == {}
    assert "questions child failed" in rep["error"]
    assert "MCPError" in rep["error"]
    md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "MCPError" in md


def test_main_preflight_failure_fails_fast_before_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--stage all with a pipeline python that cannot import voice_pipeline must
    print the failure reason and fail BEFORE the long parse stage (ticket 379)."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    bad = tmp_path / "badpy"
    bad.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "sys.stderr.write('ImportError: cannot import name MCPError from mcp.shared."
        "exceptions\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    bad.chmod(0o755)
    monkeypatch.setenv("CI_GATE_PIPELINE_PYTHON", str(bad))
    stages_ran = {"parse": False, "ocr": False}

    def _no_parse(*a, **k):
        stages_ran["parse"] = True
        raise AssertionError("parse must not run when the preflight fails")

    def _no_ocr(*a, **k):
        stages_ran["ocr"] = True
        raise AssertionError("ocr must not run when the preflight fails")

    monkeypatch.setattr(cg, "run_parse_stage", _no_parse)
    monkeypatch.setattr(cg, "evaluate_ocr_stage", _no_ocr)
    out_dir = tmp_path / "out379_preflight"
    rc = cg.main(
        [
            "--stage",
            "all",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--pi-limits",
            "off",
            "--answerer",
            "qwen",
        ]
    )
    err = capsys.readouterr().err
    assert rc == 1
    assert stages_ran == {"parse": False, "ocr": False}
    assert "preflight" in err and "MCPError" in err
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    assert rep["stages"] == {}
    assert "preflight failed" in rep["error"] and "MCPError" in rep["error"]
    assert rep["pipeline_python"] == str(bad)
    assert rep["pipeline_preflight"]["ok"] is False


def test_main_pipeline_python_missing_fails_fast_before_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CI_GATE_PIPELINE_PYTHON pointing at a missing file must fail fast at input
    validation (no stages) and still write the report (ticket 379)."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    monkeypatch.setenv("CI_GATE_PIPELINE_PYTHON", str(tmp_path / "no_such_python"))
    out_dir = tmp_path / "out379_nopy"
    rc = cg.main(
        [
            "--stage",
            "questions",
            "--answerer",
            "qwen",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--pi-limits",
            "off",
        ]
    )
    err = capsys.readouterr().err
    assert rc == 1
    assert "not found" in err
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    assert rep["stages"] == {}
    assert "CI_GATE_PIPELINE_PYTHON" in rep["error"]
    assert (out_dir / "report.md").is_file()


def test_main_reuse_corpus_missing_db_fails_fast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--reuse-corpus with no existing corpus.db must fail fast at input validation
    (before the pipeline preflight even runs) and still write the report."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    preflight_ran = {"v": False}

    def _boom_preflight(*_a, **_k):
        preflight_ran["v"] = True
        raise AssertionError("preflight must not run when --reuse-corpus finds no DB")

    monkeypatch.setattr(cg, "preflight_pipeline_import", _boom_preflight)
    out_dir = tmp_path / "out379_reuse"
    rc = cg.main(
        [
            "--stage",
            "questions",
            "--answerer",
            "qwen",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--reuse-corpus",
            "--pi-limits",
            "off",
        ]
    )
    assert rc == 1
    assert preflight_ran["v"] is False
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is False
    assert rep["stages"] == {}
    assert "--reuse-corpus" in rep["error"] and "no existing corpus DB" in rep["error"]
    assert rep["reuse_corpus"] is True


def test_run_questions_stage_limit_caps_active_rows(tmp_path: Path) -> None:
    """--limit N caps the ACTIVE rows (after tier/web/369/359c filtering)."""
    corpus_src, golden = _write_golden_fixture(tmp_path)
    db1 = tmp_path / "db1.db"
    _create_fake_ingest_db(
        db1,
        files_rows=[("alpha.txt", "ok", "", 1)],
        chunk_rows=[("c1", "alpha.txt", 0, "184,500", 1)],
    )

    async def fake_ask(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "accepted",
            "spoken": str(row["gold_answer"]),
            "file": "alpha.txt",
            "calls": 1,
            "seconds": 0.1,
        }

    q = cg.run_questions_stage(
        questions_path=golden / "questions.jsonl",
        db_path=db1,
        corpus_dir=corpus_src,
        out_dir=tmp_path / "lim_out",
        answerer="qwen",
        tier="core",
        ask_fn=fake_ask,
        limit=2,
    )
    # fixture core rows: gld-001..003 active (004 needs_369, 005 needs_359c)
    assert q["counts"]["active"] == 2
    assert q["counts"]["answered"] == 2
    assert [r["id"] for r in q["rows"]] == ["gld-001", "gld-002"]
    assert q["limit"] == 2
    with pytest.raises(ValueError, match="limit"):
        cg.run_questions_stage(
            questions_path=golden / "questions.jsonl",
            db_path=db1,
            corpus_dir=corpus_src,
            out_dir=tmp_path / "lim_out2",
            answerer="qwen",
            tier="core",
            ask_fn=fake_ask,
            limit=-1,
        )


def test_integration_spawn_pipeline_python_fake_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Integration: really spawn the pipeline venv python as the questions child
    (test-only CI_GATE_FAKE_ASK switch) so the venv boundary, the import preflight,
    the JSON spec handoff, and the parent result merge are all exercised (379)."""
    monkeypatch.delenv("CI_GATE_PIPELINE_PYTHON", raising=False)
    try:
        pipeline_py = cg.locate_pipeline_python()
    except cg.GateError:
        pytest.skip("pipeline venv python not available")
    corpus_src, golden = _write_golden_fixture(tmp_path)
    out_dir = tmp_path / "out379_integration"
    out_dir.mkdir(parents=True)
    _create_fake_ingest_db(
        out_dir / "corpus.db",
        files_rows=[("alpha.txt", "ok", "", 1)],
        chunk_rows=[("c1", "alpha.txt", 0, "184,500", 1)],
    )
    monkeypatch.setenv("CI_GATE_FAKE_ASK", "1")
    rc = cg.main(
        [
            "--stage",
            "questions",
            "--answerer",
            "qwen",
            "--tier",
            "core",
            "--golden",
            str(golden),
            "--corpus-src",
            str(corpus_src),
            "--out",
            str(out_dir),
            "--reuse-corpus",
            "--pi-limits",
            "off",
        ]
    )
    err = capsys.readouterr().err
    assert rc == 0, err
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    q = rep["stages"]["questions"]
    assert q["counts"]["active"] == 3
    assert q["counts"]["answered"] == 3
    assert q["overall"]["accuracy"] == 1.0
    assert q["overall"]["right_file_rate"] == 1.0
    assert q["child"]["python"] == str(pipeline_py)
    assert q["child"]["rc"] == 0
    assert rep["pipeline_preflight"]["ok"] is True
    run_lines = (out_dir / "questions_run.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(run_lines) == 3
    assert (out_dir / "questions_child_spec.json").is_file()
    assert (out_dir / "questions_child_result.json").is_file()
    md = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "Child" in md
