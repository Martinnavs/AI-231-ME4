# ruff: noqa: E501
"""Vision ceiling test (research K follow-up): do page IMAGES fix the dev rows the text lane gets wrong?

For the dev rows where Gemini 3.1 Flash-Lite cited the RIGHT file, had chart/figure/table evidence and still
failed (plus a few visual-evidence rows it already got right, as a control), answer each question twice from
the GOLD evidence pages (an oracle: no retrieval error, so this is a CEILING for the image idea):

  text   arm: the pages' extracted text only (``bench_mmlongdoc_wholedoc.oracle_context``)
  hybrid arm: the same text PLUS the rendered page images (pypdfium2, JPEG)

Both arms use the wholedoc SYSTEM prompt and ``google/gemini-3.1-flash-lite`` through OpenRouter (the Gemini
API credits are depleted). The real cost comes from OpenRouter's ``usage.cost``; ``--max-usd`` is a hard cap.
Rows are written as ``out/mmlongdoc/run-<tag>-<arm>.jsonl`` in the run-file shape, so the usual
``bench_mmlongdoc.py score --tag <tag>-<arm>`` (Qwen extractor, official rules) scores them for free.

  PYTHONPATH=$PWD/src <w250 .venv python> scripts/bench_vision_oracle.py --tag dev-vorc --max-usd 0.25
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import io
import json
import re
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
OUT = REPO / "out" / "mmlongdoc"
MODEL = "google/gemini-3.1-flash-lite"
URL = "https://openrouter.ai/api/v1/chat/completions"
VISUAL = {"Chart", "Figure", "Table"}
MAX_PAGES = 8


def load_wholedoc() -> Any:
    spec = importlib.util.spec_from_file_location("bmw_vorc", HERE / "bench_mmlongdoc_wholedoc.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bmw_vorc"] = mod
    spec.loader.exec_module(mod)
    return mod


def pick_rows(n_control: int) -> list[dict[str, Any]]:
    """Right-file visual failures (all) + the first ``n_control`` visual rows already right."""
    score = json.loads((OUT / "score-dev-gemini-low-full109.json").read_text())["rows"]
    ok = lambda r: (r.get("score") or 0) >= 0.5  # noqa: E731
    rows = [r for r in score if not r.get("unanswerable") and not r.get("out_of_scope_vision")]
    vis = [r for r in rows if set(r.get("evidence_sources") or []) & VISUAL]
    fails = [r for r in vis if not ok(r) and r.get("file_matches_doc_id")]
    ctrl = [r for r in vis if ok(r)][:n_control]
    for r in fails:
        r["_group"] = "failure"
    for r in ctrl:
        r["_group"] = "control"
    return fails + ctrl


def gold_pages(row: dict[str, Any], limit: int = MAX_PAGES) -> list[int]:
    """Gold evidence pages plus their neighbours (upstream pages are off by one for some rows),
    gold first, capped at ``limit`` pages."""
    gold = [int(p) for p in row.get("evidence_pages") or []]
    out: list[int] = []
    for p in gold + [q for g in gold for q in (g - 1, g + 1)]:
        if p >= 1 and p not in out:
            out.append(p)
    return sorted(out[:limit])


def render_pages(pdf_path: Path, pages: list[int], dpi: int = 130) -> list[str]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf_path))
    urls: list[str] = []
    try:
        for p in pages:
            if p - 1 >= len(doc):
                continue
            img = doc[p - 1].render(scale=dpi / 72).to_pil().convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            urls.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode())
    finally:
        doc.close()
    return urls


def post(key: str, payload: dict[str, Any]) -> dict[str, Any]:
    last: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(
            URL,
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                return json.load(resp)
        except Exception as exc:  # noqa: BLE001 - retried then re-raised
            last = exc
            time.sleep(3 * (attempt + 1))
    assert last is not None
    raise last


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--max-usd", type=float, required=True)
    ap.add_argument("--controls", type=int, default=6)
    ap.add_argument("--dpi", type=int, default=130)
    ap.add_argument("--model", default=MODEL)
    args = ap.parse_args()
    bmw = load_wholedoc()
    key = (Path.home() / ".secrets" / "openrouter" / "api-key.txt").read_text().strip()
    questions = {
        q["id"]: q for q in map(json.loads, (REPO / "eval/mmlongdoc/questions.jsonl").open())
    }
    conn = sqlite3.connect(f"file:{OUT / 'corpus25' / 'corpus.db'}?mode=ro", uri=True)
    rows = pick_rows(args.controls)
    print(
        f"{len(rows)} rows: {sum(r['_group'] == 'failure' for r in rows)} failures, "
        f"{sum(r['_group'] == 'control' for r in rows)} controls",
        file=sys.stderr,
    )
    spent = 0.0
    for arm in ("text", "hybrid"):
        path = OUT / f"run-{args.tag}-{arm}.jsonl"
        done = {json.loads(line)["id"] for line in path.open()} if path.exists() else set()
        with path.open("a") as fh:
            for r in rows:
                if r["id"] in done:
                    continue
                if spent > args.max_usd:
                    print(f"cap ${args.max_usd} reached", file=sys.stderr)
                    return 0
                q = questions[r["id"]]
                pages = gold_pages(q)
                ctx = bmw.oracle_context(conn, q["doc_id"], q["evidence_pages"], adjacent=True)
                text = f"Question: {q['question']}\n\nDocument:\n{ctx}"
                if arm == "hybrid":
                    imgs = render_pages(OUT / "corpus25" / "corpus" / q["doc_id"], pages, args.dpi)
                    content: Any = [{"type": "text", "text": text}] + [
                        {"type": "image_url", "image_url": {"url": u}} for u in imgs
                    ]
                    system = bmw.SYSTEM + (
                        " Page images of the same pages are attached: use them for charts, figures "
                        "and tables; read values from the image when the text lacks them."
                    )
                else:
                    content, system, imgs = text, bmw.SYSTEM, []
                t0 = time.perf_counter()
                answer = ""
                err = None
                tin = tout = 0
                try:
                    data = post(
                        key,
                        {
                            "model": args.model,
                            "messages": [
                                {"role": "system", "content": system},
                                {"role": "user", "content": content},
                            ],
                            "max_tokens": 7000,
                            "reasoning": {"effort": "low"},
                            "response_format": {"type": "json_object"},
                            "usage": {"include": True},
                        },
                    )
                    u = data.get("usage") or {}
                    spent += float(u.get("cost") or 0.0)
                    tin, tout = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
                    raw = str(data["choices"][0]["message"]["content"] or "")
                    answer = str(bmw.loads_first(raw).get("answer", "")).strip()
                except Exception as exc:  # noqa: BLE001
                    err = re.sub(r"\s+", " ", repr(exc))[:120]
                refused = (not answer) or "not answerable" in answer.lower()
                rec = {
                    "id": r["id"],
                    "doc_id": q["doc_id"],
                    "split": q["split"],
                    "question": q["question"],
                    "status": "none" if refused else "accepted",
                    "spoken": None if refused else answer,
                    "file": q["doc_id"],
                    "file_matches_doc_id": True,
                    "quotes": [],
                    "cited_pages": [],
                    "quote_files": [],
                    "calls": 1,
                    "scratchpad": [],
                    "fallback": None,
                    "lane_mode": f"wholedoc-vision-oracle-{arm}",
                    "answerer": f"OpenRouter ({args.model}, reasoning=low, oracle pages, {arm})",
                    "thinking": "low",
                    "refused": refused,
                    "tokens_in": tin,
                    "tokens_out": tout,
                    "seconds": round(time.perf_counter() - t0, 1),
                    "context_chars": len(ctx),
                    "group": r["_group"],
                    "n_images": len(imgs),
                    "error": err,
                }
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                print(
                    f"[{arm}] {r['id']} {r['_group']:<7} {rec['status']:<8} imgs={len(imgs)} "
                    f"tin={tin} spent=${spent:.4f} {err or ''}",
                    file=sys.stderr,
                )
    print(f"done; OpenRouter cost ${spent:.4f}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
