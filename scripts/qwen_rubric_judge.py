"""Qwen as the rubric judge for the open-ended (hard) rows (2026-12-05).

usage: qwen_rubric_judge.py OUT.json RUN_DIR:GOLDEN_DIR [RUN_DIR:GOLDEN_DIR ...]
  RUN_DIR holds questions_run.jsonl (a CI gate run), GOLDEN_DIR holds questions.jsonl.
Each rubric row is judged twice: on the spoken answer alone and on spoken + detail sections.
The judge sees ONLY the question, the numbered must_do items and the answer text; it must quote
the answer for every item it marks met. Qwen judging Qwen's own answers is a biased judge (kept
honest in the report); web facts are never verified here (an item that asks for a source is met
only when the answer names one).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# JUDGE_BACKEND=openrouter (owner 2026-12-05: the free local Qwen is slow today): the same model
# family through OpenRouter, cents per judgement; default stays the local relay.
BACKEND = os.environ.get("JUDGE_BACKEND", "local").strip().lower()
if BACKEND == "openrouter":
    BASE_URL = "https://openrouter.ai/api/v1"
    MODEL = os.environ.get("JUDGE_OR_MODEL", "qwen/qwen3.8-27b")
else:
    BASE_URL = os.environ.get("JUDGE_BASE_URL", "http://127.0.0.1:18080/v1")
    MODEL = os.environ.get("JUDGE_MODEL", "Qwen/Qwen3.8-27B")

SYSTEM = (
    "You are a strict grader. You get a QUESTION, a numbered list of REQUIREMENTS and an ANSWER. "
    "For each requirement decide if the ANSWER text itself satisfies it. Use only the ANSWER "
    "text: no outside knowledge, no benefit of the doubt. Mark met=true only when the ANSWER "
    "states the required content, and copy the exact supporting words in 'quote' (max 25 words). "
    "A requirement about 'no invented numbers' or 'every figure traceable' is met=true only if "
    "the answer contains no numbers that look unsupported by its own wording; if you cannot "
    "tell, mark met=false with quote ''. Reply with JSON only: "
    '{"items":[{"n":1,"met":true,"quote":"..."}, ...]}'
)


def _key() -> str:
    if BACKEND == "openrouter":
        path = Path.home() / ".secrets" / "openrouter" / "api-key.txt"
        return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    env = os.environ.get("JUDGE_API_KEY", "").strip()
    if env:
        return env
    path = Path(os.environ.get("JUDGE_SECRETS_DIR") or Path.home() / ".secrets") / "api_key.txt"
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def _call(user: str) -> dict[str, Any]:
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
        "temperature": 0,
        "max_tokens": 8000,
        **(
            {"reasoning": {"effort": "low"}, "usage": {"include": True}}
            if BACKEND == "openrouter"
            else {"chat_template_kwargs": {"enable_thinking": False}}
        ),
    }
    req = urllib.request.Request(
        BASE_URL.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=240) as resp:
        text = json.load(resp)["choices"][0]["message"]["content"] or ""
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("judge returned no JSON")
    return json.loads(match.group(0))


def judge(question: str, must: list[str], answer: str) -> list[bool]:
    if not answer.strip():
        return [False] * len(must)
    reqs = "\n".join(f"{i + 1}. {m}" for i, m in enumerate(must))
    user = f"QUESTION:\n{question}\n\nREQUIREMENTS:\n{reqs}\n\nANSWER:\n{answer}"
    try:
        items = _call(user).get("items", [])
    except Exception as exc:  # noqa: BLE001 - a failed judgement counts as unmet, never as met
        print("  judge failed:", type(exc).__name__, str(exc)[:80], file=sys.stderr)
        return [False] * len(must)
    met = {int(i.get("n", 0)): bool(i.get("met")) for i in items if isinstance(i, dict)}
    return [met.get(i + 1, False) for i in range(len(must))]


def _attached_csv_text(run_dir: Path, row: Mapping[str, Any], max_lines: int = 60) -> str:
    """Read up to ``max_lines`` of exported CSV files under ``<run_dir>/outbox/``."""
    outbox_dir = (run_dir / "outbox").resolve()
    parts: list[str] = []
    for raw_name in row.get("export_files") or ():
        name = Path(str(raw_name)).name
        if not name.endswith(".csv"):
            continue
        cand = (outbox_dir / name).resolve()
        if cand.parent != outbox_dir or not cand.is_file():
            continue
        lines = cand.read_text(encoding="utf-8-sig").splitlines()[:max_lines]
        if lines:
            parts.append("ATTACHED FILE (csv):\n" + "\n".join(lines))
    return "\n\n".join(parts)


def main(argv: list[str]) -> int:
    out_path, pairs = Path(argv[1]), argv[2:]
    results: list[dict[str, Any]] = []
    for pair in pairs:
        run_dir, gold_dir = pair.split(":", 1)
        gold = {
            r["id"]: r
            for r in map(json.loads, Path(gold_dir, "questions.jsonl").read_text().splitlines())
        }
        for line in Path(run_dir, "questions_run.jsonl").read_text().splitlines():
            row = json.loads(line)
            g = gold.get(row["id"])
            sc = (g or {}).get("scoring") or {}
            if sc.get("type") != "rubric":
                continue
            must = list(sc.get("must_do") or [])
            spoken = str(row.get("spoken") or "")
            sections = "\n".join(str(s) for s in (row.get("analysis_sections") or []))
            attached = _attached_csv_text(Path(run_dir), row)
            full_answer = "\n".join(part for part in (spoken, sections, attached) if part)
            a = judge(g["question"], must, spoken)
            b = judge(g["question"], must, full_answer)
            results.append(
                {
                    "id": row["id"],
                    "n": len(must),
                    "spoken_met": sum(a),
                    "with_sections_met": sum(b),
                    "met_spoken": a,
                    "met_with_sections": b,
                    "spoken_chars": len(spoken),
                    "status": row.get("status"),
                }
            )
            print(row["id"], f"spoken {sum(a)}/{len(must)}  +sections {sum(b)}/{len(must)}")
    out_path.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
