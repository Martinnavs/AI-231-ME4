"""Tests for the routing evaluation harness (ticket 338) and the
``DbIndex.rank_files`` extraction.

Offline: a tiny fixture corpus built with the repo's own ingest helpers
(text files only - no PDF parsing, no network, no model, no paid call).
Covers: the metrics maths on known ranks, ``rank_files`` vs ``doc_context``
file order on the fixture DB (the regression test: the two can never
diverge), missing-gold handling, the sealed banner + seal-mismatch refusal,
the ``--compare`` diff (including the refused tuning notes for sealed
sets), and the ``file:<jsonl>`` mode.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag.dbindex import DbIndex
from voice_agent.rag.ingest import ingest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load_eval_routing() -> Any:
    """Load scripts/eval_routing.py under its own module name (the sibling
    scripts/ convention: a plain file, not a package)."""
    spec = importlib.util.spec_from_file_location("eval_routing_338", SCRIPTS / "eval_routing.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve cls.__module__ via sys.modules
    spec.loader.exec_module(module)
    return module


er = _load_eval_routing()


# --- fixture corpus (text files through the real ingest) ----------------------------

CORPUS_FILES = {
    "alpha.txt": "Widget alpha handbook: pricing, maintenance and ordering the widget line\n",
    "beta.txt": "Zeta annual financial report: revenue, balance sheet and the zeta dividend\n",
    "gamma.txt": "Gamma meeting notes with common filler and agenda items\n",
    "delta.txt": "Delta equipment manual describing the zygotezzz specimen handling\n",
}

QUERIES = [
    "widget pricing",
    "zeta widget",
    "zygotezzz handling",
    "gamma meeting notes",
    "balance sheet revenue",
    "widget zeta revenue",
]


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    src = tmp_path_factory.mktemp("routing338_src")
    for name, text in CORPUS_FILES.items():
        (src / name).write_text(text, encoding="utf-8")
    db = tmp_path_factory.mktemp("routing338_db") / "corpus.db"
    ingest(src, db)
    return {"src": src, "db": db}


@pytest.fixture()
def index(fixture_db: dict[str, Path]) -> Any:
    idx = DbIndex(fixture_db["db"], raw_root=fixture_db["src"])
    yield idx
    idx.close()


# --- the metrics maths on known ranks ---------------------------------------------------


def test_metrics_math_on_known_ranks() -> None:
    m = er.metrics([1, 2, 3, None, 1])
    assert m["n"] == 5
    assert m["R@1"] == 0.4  # ranks 1, 1
    assert m["R@3"] == 0.8  # ranks 1, 2, 3, 1
    assert m["R@5"] == 0.8
    assert m["R@10"] == 0.8
    assert m["MRR"] == round((1.0 + 1 / 2 + 1 / 3 + 0.0 + 1.0) / 5, 3)
    assert m["not_in_top10"] == 1


def test_metrics_empty() -> None:
    m = er.metrics([])
    assert m["n"] == 0
    assert m["R@1"] == 0.0
    assert m["MRR"] == 0.0
    assert m["not_in_top10"] == 0


# --- rank_files vs doc_context: the order can never diverge -----------------------------


def test_rank_files_order_matches_doc_context(index: Any) -> None:
    """Regression (ticket 338): doc_context picks the same files in the same
    order as rank_files for several queries on the small fixture DB."""
    for q in QUERIES:
        dc_sources = [p["source"] for p in index.doc_context(q, n_files=10)]
        rf_order = [rk for rk, _ in index.rank_files(q, n_files=10)]
        assert dc_sources == rf_order, f"query {q!r}: {dc_sources} != {rf_order}"
        assert rf_order, f"query {q!r} should rank at least one file"


def test_rank_files_basics(index: Any) -> None:
    res = index.rank_files("widget", n_files=3)
    assert res
    assert all(isinstance(rk, str) and isinstance(score, float) for rk, score in res)
    scores = [score for _, score in res]
    assert scores == sorted(scores, reverse=True)
    assert len(index.rank_files("widget", n_files=1)) == 1
    assert index.rank_files("   ") == []
    assert index.rank_files("widget", n_files=0) == []
    assert index.rank_files("no such word anywhere zzz") == []


def test_missing_gold_handling(index: Any) -> None:
    hit = er.EvalRow("r1", "widget pricing", "alpha.txt")
    miss = er.EvalRow("r2", "widget pricing", "nope.pdf")
    rank_hit, top = er.rank_gold(index, hit)
    assert rank_hit == 1
    assert top[0].endswith("alpha.txt")
    rank_miss, _ = er.rank_gold(index, miss)
    assert rank_miss is None
    m = er.metrics([rank_hit, rank_miss])
    assert m["R@1"] == 0.5
    assert m["not_in_top10"] == 1


# --- the sealed discipline ------------------------------------------------------------------


class _FakeDbIndex:
    """Duck-type of DbIndex for the harness: a fixed deterministic file order,
    no DB opened (offline)."""

    FILES = [
        f"{n}.pdf"
        for n in ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
    ]

    def __init__(self, db: Path, *, raw_root: Path | None = None) -> None:
        pass

    def rank_files(self, query: str, *, n_files: int = 10) -> list[tuple[str, float]]:
        files = self.FILES[:n_files]
        return [(f, float(len(files) - i)) for i, f in enumerate(files)]

    def close(self) -> None:
        pass


@pytest.fixture()
def fake_index(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(er, "DbIndex", _FakeDbIndex)


def test_sealed_banner_and_payload(
    fake_index: None, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    rc = er.main(["--set", "disjoint60", "--tag", "test", "--out-dir", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out
    assert er.SEALED_BANNER in out
    payload = json.loads((tmp_path / "disjoint60-test.json").read_text(encoding="utf-8"))
    assert payload["sealed"] is True
    assert payload["metrics"]["n"] == 50  # the answerable rows of the sealed set
    assert (tmp_path / "disjoint60-test.md").is_file()


def test_sealed_mismatch_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(er, "_sha256_file", lambda _p: "0" * 64)
    rc = er.main(["--set", "disjoint60", "--out-dir", str(tmp_path)])
    assert rc == 2
    assert "SEAL MISMATCH" in capsys.readouterr().err


def test_sealed_compare_refuses_tuning_notes(
    fake_index: None, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert er.main(["--set", "disjoint60", "--tag", "t1", "--out-dir", str(tmp_path)]) == 0
    capsys.readouterr()
    run1 = tmp_path / "disjoint60-t1.json"
    assert (
        er.main(
            [
                "--set",
                "disjoint60",
                "--tag",
                "t2",
                "--out-dir",
                str(tmp_path),
                "--compare",
                str(run1),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert er.SEALED_BANNER in out
    assert "tuning notes: REFUSED" in out
    assert "tuning notes (this set is tunable)" not in out


# --- the --compare diff ---------------------------------------------------------------------


def test_compare_runs_pure() -> None:
    a = {
        "set": "dev",
        "tag": "new",
        "rows": [
            {"id": "a", "gold_file": "x.pdf", "rank": 1, "top10": ["x.pdf"]},
            {"id": "b", "gold_file": "y.pdf", "rank": 2, "top10": ["y.pdf", "x.pdf"]},
            {"id": "c", "gold_file": "c.pdf", "rank": None, "top10": []},
        ],
    }
    b = {
        "set": "dev",
        "tag": "old",
        "rows": [
            {"id": "a", "gold_file": "x.pdf", "rank": 2, "top10": ["x.pdf", "y.pdf"]},
            {"id": "b", "gold_file": "y.pdf", "rank": 1, "top10": ["y.pdf"]},
            {"id": "c", "gold_file": "c.pdf", "rank": 1, "top10": ["c.pdf"]},
        ],
    }
    out = er.compare_runs(a, b, sealed=False)
    assert "rows in both: 3" in out
    # R@1: this run has only {a}; other has {b, c}
    assert "R@1  gained (1): a" in out
    assert "R@1  lost   (2): b, c" in out
    # R@10: this run has {a, b}; other has {a, b, c}
    assert "R@10 gained (0): -" in out
    assert "R@10 lost   (1): c" in out
    assert "tuning notes (this set is tunable):" in out


def test_compare_diff_via_main(
    fake_index: None, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # The fake index ranks no real gold file: every dev row is missed in both
    # the real run and the flipped "previous" run (rank 5 = in top 10).
    assert er.main(["--set", "dev", "--tag", "t1", "--out-dir", str(tmp_path)]) == 0
    capsys.readouterr()
    p1 = json.loads((tmp_path / "dev-t1.json").read_text(encoding="utf-8"))
    other = {
        "set": "dev",
        "tag": "prev",
        "rows": [
            {"id": e["id"], "gold_file": e["gold_file"], "rank": 5, "top10": e["top10"]}
            for e in p1["rows"]
        ],
    }
    other_path = tmp_path / "dev-prev.json"
    other_path.write_text(json.dumps(other), encoding="utf-8")
    assert (
        er.main(
            [
                "--set",
                "dev",
                "--tag",
                "t2",
                "--out-dir",
                str(tmp_path),
                "--compare",
                str(other_path),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    n = p1["metrics"]["n"]
    assert f"R@10 lost   ({n}):" in out  # every row drops out of the top 10
    assert "tuning notes (this set is tunable):" in out


# --- file:<jsonl> mode ------------------------------------------------------------------------


def test_file_set_with_db_args(
    fake_index: None, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    j = tmp_path / "myset.jsonl"
    j.write_text(
        '{"id": "f1", "question": "hello", "gold_file": "one.pdf"}\n'
        '{"id": "f2", "question": "hi", "gold_file": "nope.pdf"}\n',
        encoding="utf-8",
    )
    rc = er.main(
        [
            "--set",
            f"file:{j}",
            "--db",
            str(tmp_path / "x.db"),
            "--tag",
            "t",
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert rc == 0
    payload = json.loads((tmp_path / "myset-t.json").read_text(encoding="utf-8"))
    assert payload["sealed"] is False
    assert payload["db"] == str((tmp_path / "x.db").absolute())
    # the fake index's top-10 is one.pdf..ten.pdf: f1 is rank 1, f2 is missed
    assert payload["metrics"]["R@1"] == 0.5
    assert payload["metrics"]["not_in_top10"] == 1
    # absolute path recorded (a relative path would break DbIndex's file URI)
    assert payload["db"].startswith("/")


def test_file_set_requires_db(
    fake_index: None, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    j = tmp_path / "myset.jsonl"
    j.write_text('{"id": "f1", "question": "hello", "gold_file": "one.pdf"}\n', encoding="utf-8")
    rc = er.main(["--set", f"file:{j}", "--out-dir", str(tmp_path)])
    assert rc == 2
    assert "--db" in capsys.readouterr().err
