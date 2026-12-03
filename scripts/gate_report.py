"""Gate report: accuracy printed next to retrieval quality, so a miss is not read as a model error.

Reads one or more ``out/mmlongdoc/score-<tag>.json`` files (written by ``bench_mmlongdoc.py
score``) and prints, per run: the right-file rate, accuracy overall / when the right file was
cited / when it was not, the failure split (wrong or no file vs right file), the wrong-answer
rate and how many unanswerable questions were answered. No accuracy number should be quoted in
a gate or a review without the right-file rate beside it.

  python scripts/gate_report.py out/mmlongdoc/score-dev-gemini-low-full109.json [more.json ...]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PASS = 0.5


def split_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """In-scope answerable rows, and in-scope unanswerable rows."""
    scoped = [r for r in rows if not r.get("out_of_scope_vision")]
    answerable = [r for r in scoped if not r.get("unanswerable")]
    return answerable, [r for r in scoped if r.get("unanswerable")]


def rate(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "n/a"


def report(path: Path) -> list[str]:
    data = json.loads(path.read_text())
    answerable, unanswerable = split_rows(data["rows"])
    ok = [r for r in answerable if (r.get("score") or 0.0) >= PASS]
    right_file = [r for r in answerable if r.get("file_matches_doc_id")]
    right_file_ok = [r for r in right_file if (r.get("score") or 0.0) >= PASS]
    wrong_file = [r for r in answerable if not r.get("file_matches_doc_id")]
    wrong_file_ok = [r for r in wrong_file if (r.get("score") or 0.0) >= PASS]
    answered_unans = [r for r in unanswerable if r.get("status") == "accepted"]
    war = data.get("war_utility") or {}
    return [
        f"== {path.name} ({data.get('model', '?')}, {data.get('tag', '?')})",
        f"  retrieval   right file cited    {rate(len(right_file), len(answerable))}",
        f"  generation  accuracy (official) {rate(len(ok), len(answerable))}",
        f"              when right file     {rate(len(right_file_ok), len(right_file))}",
        f"              when wrong/no file  {rate(len(wrong_file_ok), len(wrong_file))}",
        f"  failures    wrong or no file    {len(wrong_file) - len(wrong_file_ok)}"
        f"   right file {len(right_file) - len(right_file_ok)}",
        f"  safety      unanswerable answered {rate(len(answered_unans), len(unanswerable))}"
        f"   WAR_clean {war.get('WAR_clean', 'n/a')}",
    ]


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    for arg in argv:
        print("\n".join(report(Path(arg))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
