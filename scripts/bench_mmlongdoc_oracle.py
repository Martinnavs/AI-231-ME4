# ruff: noqa: E501
"""Oracle ceiling for MMLongBench-Doc (free, Qwen only): give the model the GOLD evidence pages of the gold
document (no retrieval, no acceptance checks) and let it answer. Compared with the real lane (tag dev-faithful)
the gap says how much is lost to retrieval + the verify-then-refuse checks; what is still lost is the model,
the extracted text, the scorer or the benchmark itself. Writes a run jsonl that `bench_mmlongdoc.py score` reads.

    cd pipeline && PYTHONPATH=../src uv run python ../scripts/bench_mmlongdoc_oracle.py --split dev --tag dev-oracle
    cd pipeline && uv run python ../scripts/bench_mmlongdoc.py score --tag dev-oracle
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
OUT = REPO / "out" / "mmlongdoc"
MAX_CHARS = 14_000  # about the lane's own context size
SYSTEM = (
    "You answer a question about one document using ONLY the pages below. Never use outside knowledge. "
    "If the pages do not contain what is needed, answer exactly 'Not answerable'. You may compute from "
    'numbers on the pages. Reply as JSON: {"answer": "<short answer>"}. Keep lists as lists.'
)


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def pages_text(conn: sqlite3.Connection, doc_id: str, pages: list[int]) -> str:
    """Chunk text of the gold document on the evidence pages (all pages if none are known), in order."""
    rows = conn.execute(
        "SELECT page, text FROM chunk_data WHERE rel_key LIKE ? ORDER BY ord", (f"%{doc_id}",)
    ).fetchall()
    want = set(pages)
    parts = [str(t) for p, t in rows if (not want) or (p is not None and int(p) in want)]
    return "\n".join(parts)[:MAX_CHARS]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    bench = _load("bench_mmlongdoc", HERE / "bench_mmlongdoc.py")
    se = bench.load_sufficiency_eval()
    transport = se.Relay(bench.base_url_default(), bench.read_key(), bench.DEFAULT_MODEL)
    conn = sqlite3.connect(f"file:{OUT / 'corpus25' / 'corpus.db'}?mode=ro", uri=True)
    rows = [r for r in bench.load_questions(bench.DEFAULT_QUESTIONS) if r["split"] == args.split]
    if args.limit:
        rows = rows[: args.limit]
    out_path = OUT / f"run-{args.tag}.jsonl"
    done = bench.read_done_ids(out_path)
    with out_path.open("a") as fh:
        for r in rows:
            if str(r["id"]) in done:
                continue
            gold_pages = [int(p) for p in r.get("evidence_pages") or []]
            ctx = pages_text(conn, str(r["doc_id"]), gold_pages)
            payload = se.relay_payload(
                bench.DEFAULT_MODEL, SYSTEM, f"Question: {r['question']}\n\nPages:\n{ctx}"
            )
            try:
                data = transport.post(payload)
                text = data["choices"][0]["message"]["content"]
                answer = str(json.loads(text).get("answer", "")).strip()
            except Exception as exc:  # noqa: BLE001
                print(f"{r['id']} error {exc}", file=sys.stderr)
                answer = ""
            refused = (not answer) or "not answerable" in answer.lower()
            rec = {
                "id": r["id"],
                "doc_id": r["doc_id"],
                "split": r["split"],
                "question": r["question"],
                "status": "none" if refused else "accepted",
                "spoken": None if refused else answer,
                "file": r["doc_id"],
                "file_matches_doc_id": True,
                "quotes": [],
                "cited_pages": [],
                "quote_files": [],
                "calls": 1,
                "fallback": None,
                "lane_mode": "oracle-pages",
                "seconds": 0.0,
                "context_chars": len(ctx),
            }
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"{r['id']} {rec['status']} ctx={len(ctx)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
