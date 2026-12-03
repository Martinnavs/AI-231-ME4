"""Tests for ticket 360: per-file retrieval cards.

- scripts/gen_file_cards.py: tolerant JSON handling, the sha256 cache,
  failure tolerance (a failed file gets no card and never blocks; mass
  failure aborts).
- DbIndex cards_v2: flag-off byte-identical ranking (with and without the
  file_cards_v2 table present, and the DOC_CARDS_V2 env var), the card field
  as its own weighted lexical field (a card-only match still becomes a
  candidate; the weight scales the card contribution), the source specs
  (jsonl path, DB table, "auto", numeric weight) and the error cases.
- scripts/eval_routing.py --cards: the CLI flag, the payload record, and the
  ranking change on a real (synthetic, text-only) fixture corpus.

Offline: no relay call, no network; the model call is monkeypatched in the
driver tests.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag.dbindex import DbIndex, DbIndexError
from voice_agent.rag.ingest import ingest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str, module_name: str) -> Any:
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS / name)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gfc = _load("gen_file_cards.py", "gfc_360")
er = _load("eval_routing.py", "eval_routing_360")


# --- gen_file_cards: JSON handling ----------------------------------------------------


def test_parse_card_reply_clean() -> None:
    raw = json.dumps(
        {
            "title": "Alpha 2024 Annual Report.pdf",
            "aliases": ["Alpha 2024", "alpha earnings"],
            "summary": "The annual report of Alpha. It covers revenue.",
            "questions": [f"Q{i}?" for i in range(5)],
        }
    )
    card = gfc.parse_card_reply(raw)
    assert card["title"] == "Alpha 2024 Annual Report"  # extension stripped
    assert card["aliases"] == ["Alpha 2024", "alpha earnings"]
    assert card["summary"] == "The annual report of Alpha. It covers revenue."
    assert len(card["questions"]) == 5


def test_parse_card_reply_fenced_and_trailing_text() -> None:
    raw = (
        "```json\n"
        + json.dumps(
            {
                "title": "Beta Manual",
                "aliases": [],
                "summary": "A manual.",
                "questions": ["How do I configure the beta product?"],
            }
        )
        + "\n```\n hope that helps!"
    )
    card = gfc.parse_card_reply(raw)
    assert card["title"] == "Beta Manual"
    assert card["summary"] == "A manual."


def test_parse_card_reply_summary_capped_at_two_sentences() -> None:
    raw = json.dumps(
        {
            "title": "T",
            "aliases": [],
            "summary": "First. Second. Third. Fourth.",
            "questions": ["Q?"],
        }
    )
    card = gfc.parse_card_reply(raw)
    assert card["summary"] == "First. Second."


def test_parse_card_reply_rejects() -> None:
    base = {"title": "T", "aliases": [], "summary": "S", "questions": ["Q?"]}
    with pytest.raises(ValueError):
        gfc.parse_card_reply("no json here at all")
    with pytest.raises(ValueError):
        gfc.parse_card_reply(json.dumps({**base, "title": ""}))
    with pytest.raises(ValueError):
        gfc.parse_card_reply(json.dumps({**base, "summary": ""}))
    with pytest.raises(ValueError):
        gfc.parse_card_reply(json.dumps({**base, "questions": []}))
    with pytest.raises(ValueError):
        gfc.parse_card_reply(json.dumps({**base, "questions": "not a list"}))
    with pytest.raises(ValueError):
        gfc.parse_card_reply("[1, 2, 3]")


def test_parse_card_reply_caps_questions() -> None:
    raw = json.dumps(
        {"title": "T", "aliases": [], "summary": "S", "questions": [f"Q{i}?" for i in range(14)]}
    )
    card = gfc.parse_card_reply(raw)
    assert len(card["questions"]) == 10


# --- gen_file_cards: cache and failure tolerance (driver, model monkeypatched) --------


@pytest.fixture()
def corpus_db(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    (src / "alpha.md").write_text("# Alpha Report\n\nAlpha revenue grew.\n", encoding="utf-8")
    (src / "beta.md").write_text("# Beta Manual\n\nConfigure the beta product.\n", encoding="utf-8")
    db = tmp_path / "corpus.db"
    ingest(src, db)
    return db


def _args(db: Path, out: Path, **kw: Any) -> argparse.Namespace:
    base = dict(
        db=str(db),
        out=str(out),
        backend="qwen",
        workers=2,
        max_usd=None,
        priority=None,
        limit=None,
        force=False,
        store_db=False,
        base_url="http://127.0.0.1:18080/v1",
        model="m",
    )
    base.update(kw)
    return argparse.Namespace(**base)


def _ok(rel_key: str) -> Any:
    return gfc.CardResult(
        rel_key=rel_key,
        status="ok",
        tokens_in=10,
        tokens_out=5,
        card={"title": f"T {rel_key}", "aliases": [], "summary": "S", "questions": ["Q?" * 5]},
    )


def test_driver_cache_skips_finished(
    corpus_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "cards.jsonl"
    calls: list[str] = []
    monkeypatch.setattr(gfc, "read_qwen_key", lambda: "k")
    monkeypatch.setattr(
        gfc, "card_one", lambda spec, **kw: (calls.append(spec.rel_key), _ok(spec.rel_key))[1]
    )
    rc = gfc.run(_args(corpus_db, out))
    assert rc == 0
    first = set(calls)
    assert len(first) == 2
    # rerun: everything is cached, nothing is called, cache has exactly 2 lines
    calls.clear()
    rc = gfc.run(_args(corpus_db, out))
    assert rc == 0
    assert calls == []
    assert len(out.read_text(encoding="utf-8").splitlines()) == 2
    # and the summary reports full coverage
    summary = json.loads(out.with_suffix(".summary.json").read_text(encoding="utf-8"))
    assert summary["coverage"] == 1.0
    assert summary["cards_cached"] == 2
    assert summary["cards_this_run"] == 0


def test_driver_failed_file_gets_no_card_and_never_blocks(
    corpus_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "cards.jsonl"

    def fake_card_one(spec: Any, **kw: Any) -> Any:
        if spec.rel_key.startswith("alpha"):
            return gfc.CardResult(rel_key=spec.rel_key, status="failed", error="relay 500")
        return _ok(spec.rel_key)

    monkeypatch.setattr(gfc, "read_qwen_key", lambda: "k")
    monkeypatch.setattr(gfc, "card_one", fake_card_one)
    rc = gfc.run(_args(corpus_db, out))
    assert rc == 0  # one failure does not fail the run
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["file"].startswith("beta")
    summary = json.loads(out.with_suffix(".summary.json").read_text(encoding="utf-8"))
    assert summary["failed_count"] == 1
    assert summary["coverage"] == 0.5
    # the failed file is NOT cached: a rerun retries exactly it
    calls: list[str] = []

    def retrying(spec: Any, **kw: Any) -> Any:
        calls.append(spec.rel_key)
        return _ok(spec.rel_key)

    monkeypatch.setattr(gfc, "card_one", retrying)
    rc = gfc.run(_args(corpus_db, out))
    assert rc == 0
    assert calls and calls[0].startswith("alpha")
    summary = json.loads(out.with_suffix(".summary.json").read_text(encoding="utf-8"))
    assert summary["coverage"] == 1.0


def test_driver_aborts_on_mass_failure(
    corpus_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "cards.jsonl"
    monkeypatch.setattr(gfc, "read_qwen_key", lambda: "k")
    monkeypatch.setattr(
        gfc,
        "card_one",
        lambda spec, **kw: gfc.CardResult(rel_key=spec.rel_key, status="failed", error="down"),
    )
    monkeypatch.setattr(gfc, "MAX_CONSECUTIVE_FAILURES", 2)
    rc = gfc.run(_args(corpus_db, out, workers=1))
    assert rc == 1  # the relay is down: abort loudly, but the cache is safe
    assert not out.exists() or not out.read_text(encoding="utf-8").strip()


def test_load_cache_ignores_bad_lines(tmp_path: Path) -> None:
    p = tmp_path / "c.jsonl"
    p.write_text(
        "not json\n" + json.dumps({"file": "a.md", "sha256": "a" * 64, "title": "A"}) + "\n",
        encoding="utf-8",
    )
    cache = gfc.load_cache(p)
    assert list(cache) == ["a" * 64]


# --- DbIndex cards_v2 ------------------------------------------------------------------


@pytest.fixture(scope="module")
def db_with_cards(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    src = tmp_path_factory.mktemp("src360")
    (src / "alpha.md").write_text(
        "# Alpha Company Report\n\nAlpha revenue grew by twelve percent.\n", encoding="utf-8"
    )
    (src / "beta.md").write_text(
        "# Beta Product Manual\n\nTo configure the beta product, enable sync.\n", encoding="utf-8"
    )
    (src / "gamma.txt").write_text(
        "Notes on the quarterly planning cycle and the budget review.\n", encoding="utf-8"
    )
    db = tmp_path_factory.mktemp("db360") / "corpus.db"
    ingest(src, db)
    cards = {
        "alpha.md": {
            "title": "Alpha Company 2024 Annual Report",
            "aliases": ["Alpha earnings call 2024", "Alpha zanzibar expansion"],
            "summary": "The annual report of Alpha Company.",
            "questions": [
                "What was Alpha's revenue growth in 2024?",
                "How did the Alpha zanzibar expansion go?",
            ],
        },
        "beta.md": {
            "title": "Beta Product User Manual",
            "aliases": [],
            "summary": "How to configure the beta product.",
            "questions": ["How do I enable sync on the beta product?"],
        },
    }
    # cards JSONL (the gen_file_cards cache format)
    jsonl = tmp_path_factory.mktemp("cards360") / "cards.jsonl"
    with open(jsonl, "w", encoding="utf-8") as f:
        for file_, card in cards.items():
            f.write(json.dumps({"file": file_, **card}) + "\n")
    # the same cards in the corpus DB's file_cards_v2 table
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS file_cards_v2 ("
        " file TEXT PRIMARY KEY, title TEXT, aliases TEXT,"
        " summary TEXT, questions TEXT)"
    )
    for file_, card in cards.items():
        conn.execute(
            "INSERT OR REPLACE INTO file_cards_v2 VALUES (?, ?, ?, ?, ?)",
            (
                file_,
                card["title"],
                json.dumps(card["aliases"]),
                card["summary"],
                json.dumps(card["questions"]),
            ),
        )
    conn.commit()
    conn.close()
    return {"db": db, "jsonl": jsonl}


QUERIES = (
    "How did Alpha's revenue grow?",
    "How do I configure the beta product?",
    "What is in the quarterly planning notes?",
    "Tell me about the zanzibar expansion",
)


def test_flag_off_identity_with_table_present(
    db_with_cards: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    db = db_with_cards["db"]
    monkeypatch.delenv("DOC_CARDS_V2", raising=False)
    base = DbIndex(db)
    for spec in (None, False, "0", "off"):
        idx = DbIndex(db, cards_v2=spec)
        assert idx.cards_v2 is None
        for q in QUERIES:
            assert idx.rank_files(q, n_files=10) == base.rank_files(q, n_files=10)
    # env off values too
    for env in ("", "0", "off"):
        monkeypatch.setenv("DOC_CARDS_V2", env)
        idx = DbIndex(db)
        assert idx.cards_v2 is None
        for q in QUERIES:
            assert idx.rank_files(q, n_files=10) == base.rank_files(q, n_files=10)
    monkeypatch.delenv("DOC_CARDS_V2", raising=False)
    assert base.cards_v2 is None


def test_card_only_match_becomes_candidate(db_with_cards: dict[str, Any]) -> None:
    """'zanzibar' appears NOWHERE in the corpus bodies, only in alpha's card."""
    db = db_with_cards["db"]
    jsonl = db_with_cards["jsonl"]
    q = "How did the zanzibar expansion go"
    off = DbIndex(db)
    on = DbIndex(db, cards_v2=jsonl)
    off_top = [rk for rk, _ in off.rank_files(q, n_files=10)]
    on_top = [rk for rk, _ in on.rank_files(q, n_files=10)]
    assert "alpha.md" not in off_top
    assert on_top[0] == "alpha.md"


def test_card_field_weight_scales_the_contribution(db_with_cards: dict[str, Any]) -> None:
    db = db_with_cards["db"]
    jsonl = db_with_cards["jsonl"]
    q = "How did the zanzibar expansion go"
    half = dict(DbIndex(db, cards_v2=jsonl, cards_weight=0.5).rank_files(q, n_files=10))
    full = dict(DbIndex(db, cards_v2=jsonl, cards_weight=1.0).rank_files(q, n_files=10))
    doubled = dict(DbIndex(db, cards_v2=jsonl, cards_weight=2.0).rank_files(q, n_files=10))
    # the card-only file's whole score is the weighted card channel: it must
    # scale linearly with the weight
    assert half["alpha.md"] > 0.0
    assert full["alpha.md"] == pytest.approx(2 * half["alpha.md"])
    assert doubled["alpha.md"] == pytest.approx(4 * half["alpha.md"])
    # and the weight is reported for the run record
    assert DbIndex(db, cards_v2=jsonl, cards_weight=0.5).cards_v2 == {
        "source": str(jsonl),
        "weight": 0.5,
        "files": 2,
    }


def test_card_sources_auto_table_numeric_and_errors(
    db_with_cards: dict[str, Any], tmp_path: Path
) -> None:
    db = db_with_cards["db"]
    # auto: the DB's own table
    assert DbIndex(db, cards_v2="auto").cards_v2 is not None
    # auto via env
    import os

    os.environ["DOC_CARDS_V2"] = "auto"
    try:
        assert DbIndex(db).cards_v2 is not None
    finally:
        del os.environ["DOC_CARDS_V2"]
    # numeric spec: auto source at that weight
    info = DbIndex(db, cards_v2=0.5).cards_v2
    assert info is not None and info["weight"] == 0.5
    info = DbIndex(db, cards_v2="1.0").cards_v2
    assert info is not None and info["weight"] == 1.0
    # explicit DB path (its table)
    info = DbIndex(db, cards_v2=db).cards_v2
    assert info is not None and info["files"] == 2
    # missing sources raise
    with pytest.raises(DbIndexError):
        DbIndex(db, cards_v2=tmp_path / "nope.jsonl")
    empty_db = tmp_path / "empty.db"
    import shutil

    shutil.copy(db, empty_db)
    conn = sqlite3.connect(str(empty_db))
    conn.execute("DROP TABLE file_cards_v2")
    conn.commit()
    conn.close()
    with pytest.raises(DbIndexError):
        DbIndex(empty_db, cards_v2=empty_db)


# --- eval_routing --cards ----------------------------------------------------------------


def test_eval_routing_cards_flag(db_with_cards: dict[str, Any], tmp_path: Path) -> None:
    db = db_with_cards["db"]
    jsonl = db_with_cards["jsonl"]
    qjsonl = tmp_path / "questions.jsonl"
    qjsonl.write_text(
        json.dumps(
            {"id": "q1", "question": "How did the zanzibar expansion go", "gold_file": "alpha.md"}
        )
        + "\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    rc = er.main(
        [
            "--set",
            f"file:{qjsonl}",
            "--db",
            str(db),
            "--tag",
            "t360-cards",
            "--cards",
            str(jsonl),
            "--out-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    payload = json.loads((out_dir / "questions-t360-cards.json").read_text(encoding="utf-8"))
    assert payload["cards"] == {"source": str(jsonl), "weight": 1.0, "files": 2}
    assert payload["rows"][0]["rank"] == 1
    # without the flag: the gold file is never found (card-only match)
    rc = er.main(
        [
            "--set",
            f"file:{qjsonl}",
            "--db",
            str(db),
            "--tag",
            "t360-nocards",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    payload = json.loads((out_dir / "questions-t360-nocards.json").read_text(encoding="utf-8"))
    assert payload["cards"] is None
    assert payload["rows"][0]["rank"] is None
    # and the weight is honoured through the CLI
    rc = er.main(
        [
            "--set",
            f"file:{qjsonl}",
            "--db",
            str(db),
            "--tag",
            "t360-w05",
            "--cards",
            str(jsonl),
            "--cards-weight",
            "0.5",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    payload = json.loads((out_dir / "questions-t360-w05.json").read_text(encoding="utf-8"))
    assert payload["cards"]["weight"] == 0.5
    assert payload["rows"][0]["rank"] == 1


def test_gen_file_cards_store_db(
    corpus_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "cards.jsonl"
    monkeypatch.setattr(gfc, "read_qwen_key", lambda: "k")
    monkeypatch.setattr(gfc, "card_one", lambda spec, **kw: _ok(spec.rel_key))
    rc = gfc.run(_args(corpus_db, out, store_db=True))
    assert rc == 0
    conn = sqlite3.connect(str(corpus_db))
    rows = conn.execute(
        "SELECT file, title, aliases, summary, questions FROM file_cards_v2 ORDER BY file"
    ).fetchall()
    conn.close()
    assert len(rows) == 2
    assert all(json.loads(r[2]) == [] and json.loads(r[4]) for r in rows)
    # and DbIndex picks the table up with cards_v2="auto"
    idx = DbIndex(corpus_db, cards_v2="auto")
    info = idx.cards_v2
    assert info is not None
    assert info["files"] == 2
