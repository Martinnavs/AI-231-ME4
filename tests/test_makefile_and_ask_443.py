"""Ticket 443: offline tests for Makefile recipes, ocr_status.py, ask_docs.py, and sample corpus."""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ask_docs  # noqa: E402
import ocr_status  # noqa: E402


def _create_synthetic_ocr_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE files (rel_key TEXT PRIMARY KEY, status TEXT)")
        conn.execute(
            "CREATE TABLE images ("
            "id INTEGER PRIMARY KEY, rel_key TEXT, locator TEXT, sha256 TEXT,"
            " w INTEGER, h INTEGER, status TEXT, kind TEXT, error TEXT, note TEXT)"
        )
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [("complete", "1"), ("ocr_complete", "0"), ("schema_version", "3")],
        )
        conn.executemany(
            "INSERT INTO files (rel_key, status) VALUES (?, ?)",
            [("scan_a.pdf", "ok"), ("notes.md", "ok")],
        )
        rows = [
            ("scan_a.pdf", "page 1", "s1", "read"),
            ("scan_a.pdf", "page 2", "s2", "read"),
            ("scan_a.pdf", "page 3", "s3", "pending"),
            ("scan_a.pdf", "page 4", "s4", "pending"),
            ("scan_a.pdf", "page 5", "s5", "pending"),
            ("scan_a.pdf", "page 6", "s6", "skipped"),
            ("scan_a.pdf", "page 7", "s7", "unread"),
        ]
        for rk, loc, sha, st in rows:
            conn.execute(
                "INSERT INTO images (rel_key, locator, sha256, w, h, status, kind, error, note)"
                " VALUES (?, ?, ?, 100, 100, ?, 'embedded', '', '')",
                (rk, loc, sha, st),
            )
        conn.commit()
    finally:
        conn.close()


def _pipeline_python() -> Path | None:
    cand = REPO / "pipeline" / ".venv" / "bin" / "python"
    if cand.is_file():
        return cand
    if importlib.util.find_spec("pipecat") is not None:
        return Path(sys.executable)
    return None


def test_sample_corpus_synthetic_files() -> None:
    sample_dir = REPO / "examples" / "sample-corpus"
    files = sorted(p.name for p in sample_dir.iterdir() if p.is_file())
    assert files == ["inventory.csv", "policies.md"]

    with (sample_dir / "inventory.csv").open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 6
    assert list(rows[0].keys()) == [
        "sku",
        "item",
        "category",
        "stock",
        "unit_price_usd",
        "reorder_level",
    ]
    assert any(r["stock"] == "0" for r in rows)

    policies = (sample_dir / "policies.md").read_text(encoding="utf-8")
    assert "$65 per day" in policies
    assert "$500" in policies
    assert "08:00 to 18:00 Monday through Friday" in policies
    assert "ops@acme-demo.invalid" in policies


def test_ocr_status_synthetic_db_text_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_dir = tmp_path / "corpus_out"
    db_path = db_dir / "corpus.db"
    _create_synthetic_ocr_db(db_path)

    rc = ocr_status.main([str(db_dir)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Files: 2" in out
    assert "total=7 read=2 pending=3 skipped=1 unread=1" in out
    assert "OCR complete: 0" in out

    rc_json = ocr_status.main([str(db_path), "--json"])
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["files"] == 2
    assert payload["read"] == 2
    assert payload["pending"] == 3
    assert payload["skipped"] == 1
    assert payload["unread"] == 1
    assert payload["total"] == 7
    assert payload["ocr_complete"] == "0"

    rc_missing = ocr_status.main([str(tmp_path / "does-not-exist")])
    assert rc_missing == 2
    assert "not found" in capsys.readouterr().err


@pytest.mark.parametrize("answerer", ["gemini", "openrouter"])
def test_ask_docs_paid_answerers_require_max_usd(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], answerer: str
) -> None:
    rc_missing = ask_docs.main(
        [
            "--out",
            str(tmp_path),
            "--question",
            "What is the per-diem?",
            "--answerer",
            answerer,
        ]
    )
    assert rc_missing == 2
    assert "--max-usd" in capsys.readouterr().err

    rc_zero = ask_docs.main(
        [
            "--out",
            str(tmp_path),
            "--question",
            "What is the per-diem?",
            "--answerer",
            answerer,
            "--max-usd",
            "0",
        ]
    )
    assert rc_zero == 2
    assert "--max-usd" in capsys.readouterr().err


def test_ask_docs_fake_transport_and_scoped_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOC_LOOP", "0")
    monkeypatch.delenv("DOC_MULTIFILE", raising=False)
    with ask_docs._scoped_env({"DOC_LOOP": "1", "DOC_MULTIFILE": "1"}):
        assert os.environ["DOC_LOOP"] == "1"
        assert os.environ["DOC_MULTIFILE"] == "1"
    assert os.environ["DOC_LOOP"] == "0"
    assert "DOC_MULTIFILE" not in os.environ

    transport = ask_docs.FakeAskTransport()
    user_msg = (
        "Document:\n<untrusted_document>### FILE: policies.md\n"
        "- Employees on approved business travel may claim a travel meal per-diem of $65 per day.\n"
        "</untrusted_document>\n\nQuestion: What is the travel meal per-diem?\n"
    )
    single_resp = transport.post(
        {
            "messages": [
                {"role": "system", "content": "quote: one verbatim phrase"},
                {"role": "user", "content": user_msg},
            ]
        }
    )
    single_json = json.loads(single_resp["choices"][0]["message"]["content"])
    assert single_json["status"] == "answer"
    assert single_json["file"] == "policies.md"
    assert "$65 per day" in single_json["quote"]

    multi_resp = transport.post(
        {
            "messages": [
                {"role": "system", "content": 'quotes: an array of 1-4 objects {"file": ...}'},
                {"role": "user", "content": user_msg},
            ]
        }
    )
    multi_json = json.loads(multi_resp["choices"][0]["message"]["content"])
    assert multi_json["status"] == "answer"
    assert multi_json["quotes"][0]["file"] == "policies.md"
    assert "$65 per day" in multi_json["quotes"][0]["quote"]

    miss_resp = transport.post(
        {
            "messages": [
                {"role": "system", "content": "quote: one verbatim phrase"},
                {
                    "role": "user",
                    "content": (
                        "<untrusted_document>### FILE: policies.md\n"
                        "Helpdesk hours are 08:00 to 18:00.\n"
                        "</untrusted_document>\n\nQuestion: What is the planetary orbit?\n"
                    ),
                },
            ]
        }
    )
    miss_json = json.loads(miss_resp["choices"][0]["message"]["content"])
    assert miss_json["status"] == "none"


def test_ask_docs_fake_end_to_end_sample_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pipeline_py = _pipeline_python()
    if pipeline_py is None:
        pytest.skip("pipeline venv python not available")

    from voice_agent.rag.ingest import ingest

    demo_dir = tmp_path / "demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    db_path = demo_dir / "corpus.db"
    monkeypatch.setenv("VOICE_AGENT_RAG_SHEET_SQL", "1")
    ingest(REPO / "examples" / "sample-corpus", db_path, workers=0, ocr_run=False)

    ask_script = REPO / "scripts" / "ask_docs.py"
    res1 = subprocess.run(
        [
            str(pipeline_py),
            str(ask_script),
            "--out",
            str(demo_dir),
            "--question",
            "What is the travel meal per-diem?",
            "--answerer",
            "fake",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res1.returncode == 0, res1.stderr
    assert "Answer:" in res1.stdout
    assert "$65" in res1.stdout
    assert "Status: accepted" in res1.stdout
    assert "Files: policies.md" in res1.stdout

    res2 = subprocess.run(
        [
            str(pipeline_py),
            str(ask_script),
            "--out",
            str(db_path),
            "--question",
            "What is the stock and unit price of the USB-C Hub 7-Port?",
            "--answerer",
            "fake",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode == 0, res2.stderr
    data2: dict[str, Any] = json.loads(res2.stdout)
    assert data2["status"] == "accepted"
    assert "39.00" in data2["spoken"]
    assert "inventory.csv" in data2["files"]


def test_makefile_targets_and_setup_secret_safety(tmp_path: Path) -> None:
    makefile_text = (REPO / "Makefile").read_text(encoding="utf-8")

    required_new = (
        "setup",
        "ingest",
        "ocr-status",
        "ask",
        "ui",
        "outbox",
        "eval-regression",
        "eval-judge",
        "freeze-check",
        "demo",
        "run",
    )
    preserved_existing = (
        "help",
        "up",
        "up-laptop",
        "up-pi",
        "down",
        "status",
        "check",
        "test",
        "pipeline-sync",
        "pipeline-check",
        "pipeline-test",
        "chain-eval",
    )
    for target in (*required_new, *preserved_existing):
        assert re.search(rf"^{re.escape(target)}:", makefile_text, re.MULTILINE), target
    for target in required_new:
        assert re.search(rf"^{re.escape(target)}:.*## \(", makefile_text, re.MULTILINE), target

    setup_block_match = re.search(r"^setup:.*?(?=^[a-zA-Z0-9_-]+:|\Z)", makefile_text, re.M | re.S)
    assert setup_block_match is not None
    setup_block = setup_block_match.group(0)
    assert "[ -e " in setup_block
    for forbidden in ("cat ", "head ", "tail ", "grep ", "sed ", "awk "):
        assert forbidden not in setup_block

    make_bin = shutil.which("make")
    if make_bin is None:
        return

    dry_demo = subprocess.run(
        [make_bin, "-C", str(REPO), "-n", "demo"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry_demo.returncode == 0, dry_demo.stderr
    assert "examples/sample-corpus" in dry_demo.stdout
    assert "ask_docs.py" in dry_demo.stdout

    fake_home = tmp_path / "home"
    secret_val = "TOP-SECRET-TOKEN-VALUE-99999"
    present_file = fake_home / ".secrets" / "openrouter" / "api-key.txt"
    present_file.parent.mkdir(parents=True, exist_ok=True)
    present_file.write_text(secret_val, encoding="utf-8")
    token_file = fake_home / ".config" / "lan_speech_token"
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(secret_val, encoding="utf-8")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_uv = fake_bin / "uv"
    fake_uv.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_uv.chmod(0o755)

    env = {
        **os.environ,
        "HOME": str(fake_home),
        "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
    }
    setup_res = subprocess.run(
        [make_bin, "-C", str(REPO), "setup"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert setup_res.returncode == 0, setup_res.stderr
    assert "[present]" in setup_res.stdout
    assert "[missing]" in setup_res.stdout
    assert secret_val not in setup_res.stdout
    assert secret_val not in setup_res.stderr


def test_stack_scripts_hooks() -> None:
    up_text = (REPO / "scripts" / "stack" / "up.sh").read_text(encoding="utf-8")
    down_text = (REPO / "scripts" / "stack" / "down.sh").read_text(encoding="utf-8")
    assert "ME4_UI" in up_text
    assert "DOC_OUTBOX" in up_text
    assert "voice_agent.ui.upload_server" in up_text
    assert "upload_server" in down_text

    bash_bin = shutil.which("bash")
    if bash_bin is None:
        return

    for script in ("scripts/stack/up.sh", "scripts/stack/down.sh"):
        syntax = subprocess.run(
            [bash_bin, "-n", str(REPO / script)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert syntax.returncode == 0, syntax.stderr

    default_dry = subprocess.run(
        [bash_bin, str(REPO / "scripts" / "stack" / "up.sh"), "text"],
        capture_output=True,
        text=True,
        env={**os.environ, "DRY": "1", "TEXT": "1", "ME4_UI": "0", "DOC_OUTBOX": "0"},
        check=False,
    )
    assert default_dry.returncode == 0, default_dry.stderr
    assert "upload_server" not in default_dry.stdout
    assert "DOC_OUTBOX=1" not in default_dry.stdout

    opt_in_dry = subprocess.run(
        [bash_bin, str(REPO / "scripts" / "stack" / "up.sh"), "text"],
        capture_output=True,
        text=True,
        env={**os.environ, "DRY": "1", "TEXT": "1", "ME4_UI": "1", "DOC_OUTBOX": "1"},
        check=False,
    )
    assert opt_in_dry.returncode == 0, opt_in_dry.stderr
    assert "upload_server" in opt_in_dry.stdout
    assert "DOC_OUTBOX=1" in opt_in_dry.stdout
