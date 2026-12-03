"""Tests for the ticket 345 query-rewrite flags of scripts/eval_routing.py
(``--query-rewrite`` / ``--rewrite-mode`` / ``--rewrite-variant``).

Offline, no model call: the mode semantics are pinned with a recording
duck-type index (deterministic rankings keyed on query content, every query
it is handed is recorded), the RRF maths with hand-computed lists, and one
real-fixture-DB test (text files through the repo's ingest) that the original
mode stays byte-for-byte the baseline.

Covers: the four mode semantics (original = baseline, rewrite-only, concat,
RRF k=60 of the two top-10 rankings), the RRF ordering and tie-break, missing
rewrite rows (and empty rewrites) falling back to the original query, the
CLI validation errors, and the payload's rewrite record.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag.ingest import ingest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load_eval_routing() -> Any:
    spec = importlib.util.spec_from_file_location("eval_routing_345", SCRIPTS / "eval_routing.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve cls.__module__ via sys.modules
    spec.loader.exec_module(module)
    return module


er = _load_eval_routing()


# --- the recording index (mode semantics) -------------------------------------------


class _RecordingIndex:
    """Duck-type of DbIndex: a deterministic file order decided by simple
    query content (zeta -> beta first, widget -> alpha first, else gamma
    first) and a ``queries`` list of EVERY query it was handed - the test
    asserts the exact query string each mode builds. No DB opened."""

    def __init__(self, db: Path, *, raw_root: Path | None = None, route_v2: Any = None) -> None:
        self.queries: list[str] = []
        self._route = route_v2

    @property
    def route_v2(self) -> frozenset[str]:
        if self._route is None:
            return frozenset()
        return frozenset(self._route)

    def rank_files(self, query: str, *, n_files: int = 10) -> list[tuple[str, float]]:
        self.queries.append(query)
        low = query.lower()
        if "zeta" in low:
            order = ["beta.txt", "alpha.txt", "gamma.txt", "delta.txt"]
        elif "widget" in low:
            order = ["alpha.txt", "beta.txt", "gamma.txt", "delta.txt"]
        else:
            order = ["gamma.txt", "delta.txt", "alpha.txt", "beta.txt"]
        files = order[:n_files]
        return [(f, float(len(files) - i)) for i, f in enumerate(files)]

    def close(self) -> None:
        pass


@pytest.fixture()
def recording_index(monkeypatch: pytest.MonkeyPatch) -> _RecordingIndex:
    idx = _RecordingIndex(Path("fake.db"))
    monkeypatch.setattr(er, "DbIndex", lambda db, **kw: idx)
    return idx


ROWS_JSONL = (
    '{"id": "r1", "question": "widget pricing", "gold_file": "alpha.txt"}\n'
    '{"id": "r2", "question": "zeta revenue", "gold_file": "beta.txt"}\n'
    '{"id": "r3", "question": "gamma meeting", "gold_file": "gamma.txt"}\n'
    '{"id": "r4", "question": "widget maintenance", "gold_file": "alpha.txt"}\n'
)
# r4's hyde rewrite is EMPTY: it must fall back like a missing row
REWRITE_JSONL = (
    '{"id": "r1", "question": "widget pricing", "variant": "hyde", '
    '"rewrite": "zeta revenue balance sheet", "tokens": 10}\n'
    '{"id": "r2", "question": "zeta revenue", "variant": "hyde", '
    '"rewrite": "widget alpha pricing handbook", "tokens": 10}\n'
    '{"id": "r4", "question": "widget maintenance", "variant": "hyde", '
    '"rewrite": "", "tokens": 0}\n'
    '{"id": "r1", "question": "widget pricing", "variant": "terms", '
    '"rewrite": "gamma meeting notes agenda items filler", "tokens": 10}\n'
    '{"id": "r2", "question": "zeta revenue", "variant": "terms", '
    '"rewrite": "delta equipment specimen handling manual", "tokens": 10}\n'
)


@pytest.fixture()
def set_files(tmp_path: Path) -> dict[str, Path]:
    rows = tmp_path / "rows.jsonl"
    rows.write_text(ROWS_JSONL, encoding="utf-8")
    rw = tmp_path / "rewrites.jsonl"
    rw.write_text(REWRITE_JSONL, encoding="utf-8")
    return {"rows": rows, "rw": rw, "out": tmp_path}


def _run(
    set_files: dict[str, Path],
    mode: str,
    variant: str | None,
    tag: str,
    extra: list[str] | None = None,
) -> tuple[int, dict[str, Any]]:
    argv = [
        "--set",
        f"file:{set_files['rows']}",
        "--db",
        str(set_files["out"] / "x.db"),
        "--tag",
        tag,
        "--out-dir",
        str(set_files["out"]),
    ]
    if mode != "original":
        argv += ["--query-rewrite", str(set_files["rw"]), "--rewrite-mode", mode]
        if variant is not None:
            argv += ["--rewrite-variant", variant]
    if extra:
        argv += extra
    rc = er.main(argv)
    payload = json.loads((set_files["out"] / f"rows-{tag}.json").read_text(encoding="utf-8"))
    return rc, payload


# --- the mode semantics -------------------------------------------------------------


def test_mode_original_is_the_baseline(
    recording_index: _RecordingIndex, set_files: dict[str, Path]
) -> None:
    """original (the default) is exactly today's behaviour: the rewrite file
    is not even required, and every row is ranked by its own question."""
    rc, payload = _run(set_files, "original", None, "orig")
    assert rc == 0
    assert recording_index.queries == [
        "widget pricing",
        "zeta revenue",
        "gamma meeting",
        "widget maintenance",
    ]
    assert "rewrite" not in payload
    rows = {e["id"]: e for e in payload["rows"]}
    assert rows["r1"]["top10"][0] == "alpha.txt"  # widget -> alpha first
    assert rows["r2"]["top10"][0] == "beta.txt"  # zeta -> beta first
    assert "rewrite" not in rows["r1"]


def test_mode_rewrite_uses_the_rewrite_only(
    recording_index: _RecordingIndex, set_files: dict[str, Path]
) -> None:
    rc, payload = _run(set_files, "rewrite", "hyde", "rw")
    assert rc == 0
    # r1/r2 by their rewrite; r3 (no line) and r4 (empty rewrite) fall back
    assert recording_index.queries == [
        "zeta revenue balance sheet",
        "widget alpha pricing handbook",
        "gamma meeting",
        "widget maintenance",
    ]
    rows = {e["id"]: e for e in payload["rows"]}
    assert rows["r1"]["rewrite"] == "used"
    assert rows["r1"]["top10"][0] == "beta.txt"  # the rewrite pulls zeta/beta first
    assert rows["r1"]["rank"] == 2
    assert rows["r2"]["rewrite"] == "used"
    assert rows["r2"]["top10"][0] == "alpha.txt"  # the rewrite pulls widget/alpha first
    assert rows["r2"]["rank"] == 2
    assert rows["r3"]["rewrite"] == "fallback"
    assert rows["r3"]["rank"] == 1
    assert rows["r4"]["rewrite"] == "fallback"
    assert rows["r4"]["rank"] == 1  # widget maintenance -> alpha first
    assert payload["rewrite"] == {
        "mode": "rewrite",
        "variant": "hyde",
        "file": str(set_files["rw"].absolute()),
        "used": 2,
        "fallback": 2,
    }


def test_mode_concat_joins_question_and_rewrite(
    recording_index: _RecordingIndex, set_files: dict[str, Path]
) -> None:
    rc, payload = _run(set_files, "concat", "hyde", "cc")
    assert rc == 0
    assert recording_index.queries == [
        "widget pricing zeta revenue balance sheet",
        "zeta revenue widget alpha pricing handbook",
        "gamma meeting",
        "widget maintenance",
    ]
    rows = {e["id"]: e for e in payload["rows"]}
    assert rows["r1"]["rewrite"] == "used"
    assert rows["r3"]["rewrite"] == "fallback"
    assert payload["rewrite"]["used"] == 2
    assert payload["rewrite"]["fallback"] == 2


def test_mode_rrf_calls_both_rankings_and_fuses(
    recording_index: _RecordingIndex, set_files: dict[str, Path]
) -> None:
    rc, payload = _run(set_files, "rrf", "hyde", "rrf")
    assert rc == 0
    # two calls (original, rewrite) per row with a rewrite; one for the fallbacks
    assert recording_index.queries == [
        "widget pricing",
        "zeta revenue balance sheet",
        "zeta revenue",
        "widget alpha pricing handbook",
        "gamma meeting",
        "widget maintenance",
    ]
    rows = {e["id"]: e for e in payload["rows"]}
    # r1: original -> [alpha, beta, ...], rewrite -> [beta, alpha, ...]:
    # alpha = 1/61 + 1/62, beta = 1/62 + 1/61 -> tied, tie-break on rel_key
    assert rows["r1"]["top10"][:2] == ["alpha.txt", "beta.txt"]
    assert rows["r1"]["rank"] == 1
    # r2: mirror image -> alpha first, gold beta rank 2
    assert rows["r2"]["top10"][:2] == ["alpha.txt", "beta.txt"]
    assert rows["r2"]["rank"] == 2
    # fallback rows keep the original ranking untouched
    assert rows["r3"]["top10"][0] == "gamma.txt"
    assert rows["r4"]["top10"][0] == "alpha.txt"
    assert payload["rewrite"]["used"] == 2
    assert payload["rewrite"]["fallback"] == 2


def test_terms_variant_selects_the_other_lines(
    recording_index: _RecordingIndex, set_files: dict[str, Path]
) -> None:
    rc, _ = _run(set_files, "rewrite", "terms", "tm")
    assert rc == 0
    assert recording_index.queries == [
        "gamma meeting notes agenda items filler",  # r1's terms line (gamma first)
        "delta equipment specimen handling manual",  # r2's terms line (delta first)
        "gamma meeting",  # r3 fallback
        "widget maintenance",  # r4 fallback (no terms line)
    ]


# --- the RRF maths (pure) -------------------------------------------------------------


def test_rrf_fuse_ordering() -> None:
    # b: 1/61 + 1/62 = .032522 > a: 1/61 + 1/64 = .032018
    #   > c: 1/62 + 1/63 = .032002 > d: 1/63 + 1/64 = .031498
    out = er.rrf_fuse(["a.pdf", "b.pdf", "c.pdf", "d.pdf"], ["b.pdf", "c.pdf", "d.pdf", "a.pdf"])
    assert out == ["b.pdf", "a.pdf", "c.pdf", "d.pdf"]


def test_rrf_fuse_both_lists_beat_a_singleton() -> None:
    # a: 1/61 = .016393, d: 1/63 = .015873: a file present in BOTH lists
    # (c: 1/62 + 1/63) beats a file that is rank 1 in only one (a)
    out = er.rrf_fuse(["a.pdf", "b.pdf", "c.pdf"], ["b.pdf", "c.pdf", "d.pdf"])
    assert out == ["b.pdf", "c.pdf", "a.pdf", "d.pdf"]


def test_rrf_fuse_tie_breaks_on_rel_key() -> None:
    # a and b score identically (1/61 + 1/62): alphabetical order
    out = er.rrf_fuse(["b.pdf", "a.pdf"], ["a.pdf", "b.pdf"])
    assert out == ["a.pdf", "b.pdf"]


def test_rrf_fuse_respects_n_and_k() -> None:
    files = [f"f{i:02d}.pdf" for i in range(12)]
    assert len(er.rrf_fuse(files, list(reversed(files)), n=10)) == 10
    # k changes the ordering: x is rank 1 in B and rank 8 in A (1 + 1/8 at
    # k=0 = 1.125; 1/61 + 1/68 = .031099 at k=60); y is rank 3 in both
    # (2/3 = .6667 at k=0; 2/63 = .031746 at k=60). At k=60 the two-mid-list
    # file beats the one-1st file; at k=0 it does not.
    a = ["p.pdf", "q.pdf", "y.pdf", "r.pdf", "s.pdf", "t.pdf", "u.pdf", "x.pdf"]
    b = ["x.pdf", "w.pdf", "y.pdf", "z.pdf"]
    got60 = er.rrf_fuse(a, b)
    # y .031746 > x .031099 > p 1/61 .016393 (q and w tie at 1/62 below)
    assert got60[:3] == ["y.pdf", "x.pdf", "p.pdf"]
    got0 = er.rrf_fuse(a, b, k=0)
    # x 1.125 > p 1.0 > y .6667
    assert got0[:3] == ["x.pdf", "p.pdf", "y.pdf"]


# --- the CLI validation -----------------------------------------------------------------


def test_rewrite_mode_requires_file_and_variant(
    set_files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    rc = er.main(
        [
            "--set",
            f"file:{set_files['rows']}",
            "--db",
            str(set_files["out"] / "x.db"),
            "--rewrite-mode",
            "rewrite",
            "--out-dir",
            str(set_files["out"]),
        ]
    )
    assert rc == 2
    assert "--query-rewrite" in capsys.readouterr().err
    rc = er.main(
        [
            "--set",
            f"file:{set_files['rows']}",
            "--db",
            str(set_files["out"] / "x.db"),
            "--query-rewrite",
            str(set_files["rw"]),
            "--rewrite-mode",
            "concat",
            "--out-dir",
            str(set_files["out"]),
        ]
    )
    assert rc == 2
    assert "--rewrite-variant" in capsys.readouterr().err


def test_rewrite_file_selects_variant_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """load_rewrites keeps only the requested variant's lines and drops
    empty rewrites (those rows fall back)."""
    p = tmp_path / "rw.jsonl"
    p.write_text(
        '{"id": "r1", "variant": "hyde", "rewrite": "hyde text"}\n'
        '{"id": "r1", "variant": "terms", "rewrite": "terms text"}\n'
        '{"id": "r2", "variant": "hyde", "rewrite": "  "}\n',
        encoding="utf-8",
    )
    assert er.load_rewrites(p, "hyde") == {"r1": "hyde text"}
    assert er.load_rewrites(p, "terms") == {"r1": "terms text"}
    capsys.readouterr()


# --- the real fixture DB (wiring, no divergence) -----------------------------------------

FIXTURE_CORPUS = {
    "alpha.txt": "Widget alpha handbook: pricing, maintenance and ordering the widget line\n",
    "beta.txt": "Zeta annual financial report: revenue, balance sheet and the zeta dividend\n",
    "gamma.txt": "Gamma meeting notes with common filler and agenda items\n",
}


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    src = tmp_path_factory.mktemp("routing345_src")
    for name, text in FIXTURE_CORPUS.items():
        (src / name).write_text(text, encoding="utf-8")
    db = tmp_path_factory.mktemp("routing345_db") / "corpus.db"
    ingest(src, db)
    return {"src": src, "db": db}


def test_original_mode_equals_the_baseline_run(fixture_db: dict[str, Path], tmp_path: Path) -> None:
    """With the real DB: original mode (rewrite file given but mode=original
    is not even wired) and a plain no-flag run rank every row identically."""
    rows = tmp_path / "rows.jsonl"
    rows.write_text(
        '{"id": "r1", "question": "widget pricing", "gold_file": "alpha.txt"}\n'
        '{"id": "r2", "question": "zeta revenue", "gold_file": "beta.txt"}\n'
        '{"id": "r3", "question": "gamma meeting notes", "gold_file": "gamma.txt"}\n',
        encoding="utf-8",
    )
    out = tmp_path / "out"
    assert (
        er.main(
            [
                "--set",
                f"file:{rows}",
                "--db",
                str(fixture_db["db"]),
                "--tag",
                "base",
                "--out-dir",
                str(out),
            ]
        )
        == 0
    )
    base = json.loads((out / "rows-base.json").read_text(encoding="utf-8"))
    assert (
        er.main(
            [
                "--set",
                f"file:{rows}",
                "--db",
                str(fixture_db["db"]),
                "--tag",
                "orig",
                "--rewrite-mode",
                "original",
                "--out-dir",
                str(out),
            ]
        )
        == 0
    )
    orig = json.loads((out / "rows-orig.json").read_text(encoding="utf-8"))
    assert [e["rank"] for e in orig["rows"]] == [e["rank"] for e in base["rows"]]
    assert [e["top10"] for e in orig["rows"]] == [e["top10"] for e in base["rows"]]
    assert "rewrite" not in orig


def test_rewrite_modes_change_the_real_ranking(fixture_db: dict[str, Path], tmp_path: Path) -> None:
    """With the real DB: a rewrite that names other files' vocabulary moves
    the gold's rank; the fallback row is untouched."""
    rows = tmp_path / "rows.jsonl"
    rows.write_text(
        '{"id": "r1", "question": "widget pricing", "gold_file": "alpha.txt"}\n'
        '{"id": "r2", "question": "widget maintenance", "gold_file": "alpha.txt"}\n',
        encoding="utf-8",
    )
    rw = tmp_path / "rw.jsonl"
    rw.write_text(
        '{"id": "r1", "question": "widget pricing", "variant": "hyde", '
        '"rewrite": "zeta annual financial report revenue balance sheet", "tokens": 10}\n',
        encoding="utf-8",
    )
    out = tmp_path / "out"
    assert (
        er.main(
            [
                "--set",
                f"file:{rows}",
                "--db",
                str(fixture_db["db"]),
                "--tag",
                "base",
                "--out-dir",
                str(out),
            ]
        )
        == 0
    )
    base = {
        e["id"]: e["rank"]
        for e in json.loads((out / "rows-base.json").read_text(encoding="utf-8"))["rows"]
    }
    assert (
        er.main(
            [
                "--set",
                f"file:{rows}",
                "--db",
                str(fixture_db["db"]),
                "--tag",
                "rw",
                "--query-rewrite",
                str(rw),
                "--rewrite-mode",
                "rewrite",
                "--rewrite-variant",
                "hyde",
                "--out-dir",
                str(out),
            ]
        )
        == 0
    )
    p = json.loads((out / "rows-rw.json").read_text(encoding="utf-8"))
    rows_out = {e["id"]: e for e in p["rows"]}
    # r1's hyde rewrite is all beta-file vocabulary: the gold (alpha) loses R@1
    assert rows_out["r1"]["rewrite"] == "used"
    assert rows_out["r1"]["top10"][0] == "beta.txt"
    assert base["r1"] == 1 and rows_out["r1"]["rank"] != 1
    # r2 has no rewrite line: the fallback row is scored exactly as the baseline
    assert rows_out["r2"]["rewrite"] == "fallback"
    assert rows_out["r2"]["rank"] == base["r2"] == 1
    assert p["rewrite"]["used"] == 1
    assert p["rewrite"]["fallback"] == 1
