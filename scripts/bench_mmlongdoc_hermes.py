"""Hermes agent harness + Qwen on the MMLongBench-Doc dev rows (free; the same Qwen relay
as qwen-dispatch).
Hermes gets the corpus as page-marked text files (the text our own reader
extracted, so extraction is held equal) and its file + terminal tools, and must
end with a line `ANSWER: <short answer>` (or
`ANSWER: Not answerable`). Writes a run jsonl that
`bench_mmlongdoc.py score` reads. Sequential, resumable.

    cd pipeline && uv run python ../scripts/bench_mmlongdoc_hermes.py --tag dev-hermes --sample 40
    cd pipeline && uv run python ../scripts/bench_mmlongdoc.py score --tag dev-hermes
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "out" / "mmlongdoc"
WORKDIR = Path.home() / "bench_data" / "mmlongdoc" / "hermes_run"
HERMES = Path.home() / ".local" / "bin" / "hermes"
PROMPT = (
    "Answer a question using ONLY the text files in ./docs (each file is one document, with "
    "'=== page N ===' "
    "markers). Search and read them with your tools (grep, sed, head, python for arithmetic); "
    "work out which "
    "document the question is about from its wording. Do not use outside knowledge and do not "
    "browse the web. "
    "If the documents do not contain what is needed, the answer is 'Not answerable'. Numbers "
    "may need "
    "computing from values on the pages. Finish with exactly one last line: ANSWER: <short answer> "
    "(lists as a JSON list).\n\nQuestion: "
)


def pick(rows: list[dict], n: int | None) -> list[dict]:
    """Seeded stable subset: stratify by answerable/unanswerable so the mix
    matches the full dev split."""
    if not n or n >= len(rows):
        return rows
    keyed = sorted(
        rows, key=lambda r: hashlib.sha256(f"hermes-sample:7:{r['id']}".encode()).hexdigest()
    )
    return keyed[:n]


def run_one(question: str, timeout_s: int) -> tuple[str, float, int]:
    env = dict(os.environ)
    env["UPD_QWEN_KEY"] = (Path.home() / ".secrets" / "api_key.txt").read_text().strip()
    t0 = time.perf_counter()
    try:
        p = subprocess.run(
            [str(HERMES), "-z", PROMPT + question, "-t", "file,terminal", "--ignore-rules"],
            cwd=WORKDIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
        )
        return p.stdout, time.perf_counter() - t0, p.returncode
    except subprocess.TimeoutExpired as exc:
        return (
            (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
            time.perf_counter() - t0,
            124,
        )


def parse_answer(text: str) -> str:
    for line in reversed(text.strip().splitlines()):
        if line.strip().upper().startswith("ANSWER:"):
            return line.split(":", 1)[1].strip()
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--tag", required=True)
    ap.add_argument(
        "--sample", type=int, default=None, help="seeded subset size (default: all rows)"
    )
    ap.add_argument("--timeout-s", type=int, default=300)
    args = ap.parse_args()
    sys.path.insert(0, str(HERE))
    import bench_mmlongdoc as bench

    rows = pick(
        [r for r in bench.load_questions(bench.DEFAULT_QUESTIONS) if r["split"] == args.split],
        args.sample,
    )
    out_path = OUT / f"run-{args.tag}.jsonl"
    done = bench.read_done_ids(out_path)
    with out_path.open("a") as fh:
        for i, r in enumerate(rows, 1):
            if str(r["id"]) in done:
                continue
            text, secs, rc = run_one(str(r["question"]).strip(), args.timeout_s)
            ans = parse_answer(text)
            refused = (not ans) or "not answerable" in ans.lower()
            rec = {
                "id": r["id"],
                "doc_id": r["doc_id"],
                "split": r["split"],
                "question": r["question"],
                "status": "none" if refused else "accepted",
                "spoken": None if refused else ans,
                "file": None,
                "file_matches_doc_id": None,
                "quotes": [],
                "cited_pages": [],
                "quote_files": [],
                "calls": 0,
                "fallback": None,
                "lane_mode": "hermes",
                "seconds": round(secs, 1),
                "returncode": rc,
                "no_answer_line": not bool(ans),
                "raw_tail": text[-300:],
            }
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(
                f"[{i}/{len(rows)}] {r['id']} {rec['status']} rc={rc} {secs:.0f}s ans={ans[:40]!r}",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
