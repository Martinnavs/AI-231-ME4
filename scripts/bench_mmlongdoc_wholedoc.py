"""Whole-document lane experiments for MMLongBench-Doc dev rows (no acceptance checks).

Variants, all scored by `bench_mmlongdoc.py score --tag <tag>` on the same rows:
  --select top|model    FTS5 order, or the model picks one of the top-N files from short previews
  --scratchpad-rounds N  0: one answer call; N: the model keeps a scratchpad over up to N turns
  --context file|oracle  the (page-fitted) whole file, or the GOLD evidence pages (an oracle
                        ceiling)
  --backend qwen|gemini  free Qwen relay, or Gemini (PAID: usage is counted, --spend-cap-usd
                        stops it)

    cd pipeline && PYTHONPATH=../src uv run python ../scripts/bench_mmlongdoc_wholedoc.py \\
        --tag dev-x --select model --files 5 --scratchpad-rounds 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "out" / "mmlongdoc"
DOCS = Path.home() / "bench_data" / "mmlongdoc" / "hermes_run" / "docs"
# ticket 278 (T1): the whole file fits Flash-Lite's window (reconvene E: the
# biggest 10-K is ~502k chars; 450k keeps the page-window fallback for the rest)
CAP_CHARS = 450_000
# the gold evidence pages plus their neighbors fit with headroom at 100k
# (the old 14k cap truncated q0591/q0713/q0717/q0985 - reconvene E row 2)
ORACLE_CHARS = 100_000
SYSTEM = (
    "You answer a question about a document using ONLY the document text below (pages are "
    "marked '=== page N ==='). Never use outside knowledge. If the document does not contain "
    "what is needed, answer exactly 'Not answerable'. You may compute from numbers in the "
    'document. Reply as JSON: {"answer": "<short answer>"}. Lists as JSON lists.'
)
PICK_SYSTEM = (
    "Pick the ONE file most likely to hold the answer to the question. Each file is shown by "
    'name and its first words. Reply as JSON: {"file": <the number of the file, or null>}.'
)
SCRATCH_SYSTEM = (
    "You work on ONE question over the document below, keeping a SCRATCHPAD. You must use it: "
    "do not answer from memory of the text. Every turn: (1) return the full updated scratchpad, "
    'a list of entries {"page": N, "fact": "<quote or value copied from the document>", '
    '"use": "<why it matters>"} plus {"calc": "<arithmetic with the numbers>", "result": '
    '"<value>"} entries for any computation; fix or drop entries that the document does not '
    "support; keep entries that are still valid (your returned scratchpad REPLACES the previous "
    "one); (2) in 'missing' say what is still unknown; (3) set done=true only when the "
    "scratchpad alone supports the final answer, and then give 'answer', derived only from the "
    "scratchpad ('Not answerable' if the document does not have it). Reply as JSON: "
    '{"scratchpad": [...], "missing": "<text>", "done": <bool>, "answer": "<short answer>"}.'
)
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}
PICK_SCHEMA = {
    "type": "object",
    "properties": {"file": {"type": ["integer", "null"]}},
    "required": ["file"],
}
SCRATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "scratchpad": {"type": "array", "items": {"type": "object"}},
        "missing": {"type": "string"},
        "done": {"type": "boolean"},
        "answer": {"type": ["string", "null"]},
    },
    "required": ["scratchpad", "done"],
}
STOP = {"what", "which", "that", "this", "with", "from", "have", "many", "page", "the", "and"}


class SpendCapError(RuntimeError):
    """The estimated Gemini spend would pass the cap; the run stops (resumable)."""


_IDF: dict[str, float] | None = None


def _idf_weights(question: str) -> dict[str, float]:
    """IDF weight per question term (ticket 278 T1, reconvene E row 2: the old
    fit() used raw unweighted term counts, which drowned rare answer terms in
    common ones on 10-Ks): df is the number of corpus files containing the
    term (over the DOCS folder, computed once per process) and
    idf = log(1 + n_files / df); a term absent from every file gets the
    maximum weight (rarest possible)."""
    global _IDF
    terms = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 3 and w not in STOP]
    if _IDF is None:
        files = sorted(DOCS.glob("*.txt"))
        df: dict[str, int] = {}
        for fp in files:
            text = fp.read_text(errors="replace").lower()
            for w in set(re.findall(r"[a-z0-9]+", text)):
                df[w] = df.get(w, 0) + 1
        n = max(len(files), 1)
        _IDF = {w: math.log(1.0 + n / d) for w, d in df.items()}
    n = max(len(list(DOCS.glob("*.txt"))), 1)
    unknown = math.log(1.0 + n)
    return {t: _IDF.get(t, unknown) for t in terms}


def fit(text: str, question: str, cap: int) -> str:
    """Whole text if it fits, else the pages with the most IDF-weighted
    question-term hits (rare question terms count more than common ones), in
    page order."""
    if len(text) <= cap:
        return text
    pages = re.split(r"(?=\n=== page )", text)
    weights = _idf_weights(question)
    lower = [p.lower() for p in pages]

    def page_score(i: int) -> float:
        return sum(weights[t] * lower[i].count(t) for t in weights)

    ranked = sorted(range(len(pages)), key=lambda i: -page_score(i))
    keep: set[int] = set()
    used = 0
    for i in ranked:
        if used + len(pages[i]) <= cap:
            keep.add(i)
            used += len(pages[i])
    return "".join(pages[i] for i in sorted(keep))


def oracle_context(
    conn: sqlite3.Connection,
    doc_id: str,
    pages: list[int],
    *,
    cap: int = ORACLE_CHARS,
    adjacent: bool = True,
) -> str:
    """Chunk text of the gold document on the gold evidence pages (all pages if
    none known), with `=== page N ===` markers so the model can cite pages.

    Ticket 278 (T1): `adjacent` (default on) also includes the pages next to
    each gold page - the review (reconvene E section 2, row 2) found the
    upstream evidence_pages are off-by-1 for some rows (q0140: answer p.7 vs
    gold [6]; q0832: answer p.3 vs gold [1,2]), so the answer page can sit
    just next to the listed one. If the result would exceed `cap`, the gold
    pages win: they are kept in order (the last one truncated to fit) and
    adjacent pages are dropped first."""
    rows = conn.execute(
        "SELECT page, text FROM chunk_data WHERE rel_key LIKE ? ORDER BY ord", (f"%{doc_id}",)
    ).fetchall()
    by_page: dict[int, list[str]] = {}
    for p, t in rows:
        if p is None:
            continue
        by_page.setdefault(int(p), []).append(str(t))
    all_pages = sorted(by_page)
    want = set(pages)
    if not want:
        gold, extra = all_pages, []
    else:
        gold = [p for p in all_pages if p in want]
        extra = [
            p for p in all_pages if p not in gold and adjacent and (p - 1 in want or p + 1 in want)
        ]

    def block(p: int) -> str:
        return f"=== page {p} ===\n" + "\n".join(by_page[p])

    parts: list[str] = []
    used = 0
    for p in [*gold, *extra]:
        blk = block(p)
        if used + len(blk) > cap:
            if p in gold:
                room = cap - used
                if room > 0:
                    parts.append(blk[:room])
                return "\n\n".join(parts)
            continue  # adjacent page dropped: the gold pages win
        parts.append(blk)
        used += len(blk)
    return "\n\n".join(parts)


async def scratch_answer(llm: Any, question: str, ctx: str, rounds: int) -> tuple[str, list, int]:
    """Up to `rounds` turns over the same text with a model-kept scratchpad (min 2 turns)."""
    pad: list = []
    answer = ""
    calls = 0
    for k in range(1, rounds + 1):
        if k == 1:
            note = "Read the document and start the scratchpad."
        else:
            note = (
                "Verify every entry against the document (re-read the pages cited), fix errors, "
                "fill what is missing, compute, then decide whether the answer follows."
            )
        if k == rounds:
            note += " This is the last turn: set done=true and give the answer."
        content = (
            f"Question: {question}\n\nTurn {k} of {rounds}. {note}\n\n"
            f"Current scratchpad:\n{json.dumps(pad)[:6000]}\n\nDocument:\n{ctx}"
        )
        try:
            reply = json.loads(await llm(SCRATCH_SYSTEM, content, SCRATCH_SCHEMA))
        except SpendCapError:
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"scratch turn {k} error {exc}", file=sys.stderr)
            break
        calls += 1
        if isinstance(reply.get("scratchpad"), list):
            pad = reply["scratchpad"]
        if reply.get("answer") is not None:
            answer = str(reply["answer"]).strip()
        if reply.get("done") is True and answer and k >= min(2, rounds):
            break
    return answer, pad, calls


def loads_first(raw: str) -> Any:
    """The first JSON value in a model reply (a model without schema enforcement may add text
    after the object)."""
    text = raw.strip()
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=0)
    return json.JSONDecoder().raw_decode(text[start:])[0]


def make_llm(
    args: argparse.Namespace, transport: Any, se: Any, bench: Any, spent: dict, row_usage: dict
) -> Any:
    """One async `llm(system, content, schema) -> json text` for either backend.
    Every call also accumulates into the shared `spent` (run totals, the spend
    cap) and `row_usage` (per-row tokens_in/tokens_out, reset by the caller
    before each row)."""
    if args.backend == "openrouter":
        import urllib.request

        key = (Path.home() / ".secrets" / "openrouter" / "api-key.txt").read_text().strip()
        model_id = args.model or "anthropic/claude-haiku-5.5"
        effort = "low" if args.thinking == "minimal" else args.thinking

        def post(payload: dict) -> dict:
            last: Exception | None = None
            for attempt in range(3):
                req = urllib.request.Request(
                    "https://openrouter.ai/api/v1/chat/completions",
                    data=json.dumps(payload).encode(),
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                )
                try:
                    with urllib.request.urlopen(req, timeout=240) as resp:
                        return json.load(resp)
                except Exception as exc:  # noqa: BLE001 - retried then re-raised
                    last = exc
                    time.sleep(3 * (attempt + 1))
            assert last is not None
            raise last

        async def openrouter(system: str, content: str, schema: dict) -> str:
            est_in = (len(system) + len(content)) / 4
            if spent["usd"] + est_in * args.usd_per_m_in / 1e6 > args.spend_cap_usd:
                raise SpendCapError(f"estimated spend ${spent['usd']:.3f} at the cap")
            data = await asyncio.to_thread(
                post,
                {
                    "model": model_id,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": content},
                    ],
                    # reasoning tokens count against max_tokens: the Gemini run's 3000 plus room
                    "max_tokens": 3000 + 4000,
                    "reasoning": {"effort": effort},
                    "response_format": {"type": "json_object"},
                },
            )
            u = data.get("usage") or {}
            in_tok = int(u.get("prompt_tokens") or est_in)
            out_tok = int(u.get("completion_tokens") or 0)
            think = int((u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
            spent["in"] += in_tok
            spent["out"] += out_tok
            spent["think"] += think
            spent["usd"] = (
                spent["in"] * args.usd_per_m_in + spent["out"] * args.usd_per_m_out
            ) / 1e6
            row_usage["in"] += in_tok
            row_usage["out"] += out_tok
            return str(data["choices"][0]["message"]["content"] or "")

        return openrouter

    if args.backend == "gemini":
        from google import genai
        from google.genai import types
        from voice_pipeline.ask_documents import MODEL, read_key

        client = genai.Client(api_key=read_key("google-ai-studio"))
        model_id = args.model or MODEL
        level = getattr(types.ThinkingLevel, args.thinking.upper())

        async def gemini(system: str, content: str, schema: dict) -> str:
            est_in = (len(system) + len(content)) / 4
            if spent["usd"] + est_in * args.usd_per_m_in / 1e6 > args.spend_cap_usd:
                raise SpendCapError(f"estimated spend ${spent['usd']:.3f} at the cap")
            cfg = types.GenerateContentConfig(
                system_instruction=system,
                thinking_config=types.ThinkingConfig(thinking_level=level),
                response_mime_type="application/json",
                response_json_schema=schema,
                max_output_tokens=3000,  # a looping scratchpad once emitted 200k tokens
            )
            reply = await client.aio.models.generate_content(
                model=model_id, contents=content, config=cfg
            )
            u = reply.usage_metadata
            think = getattr(u, "thoughts_token_count", 0) or 0
            in_tok = getattr(u, "prompt_token_count", 0) or 0
            out_tok = (getattr(u, "candidates_token_count", 0) or 0) + think
            spent["in"] += in_tok
            spent["out"] += out_tok
            spent["think"] += think
            spent["usd"] = (
                spent["in"] * args.usd_per_m_in + spent["out"] * args.usd_per_m_out
            ) / 1e6
            row_usage["in"] += in_tok
            row_usage["out"] += out_tok
            return reply.text or ""

        return gemini

    async def qwen(system: str, content: str, schema: dict) -> str:
        payload = se.relay_payload(bench.DEFAULT_MODEL, system, content)
        payload["max_tokens"] = 2500  # scratchpad replies are long; the shared 700 truncates
        data = await asyncio.to_thread(transport.post, payload)
        usage = data.get("usage") or {}
        row_usage["in"] += int(usage.get("prompt_tokens") or 0)
        row_usage["out"] += int(usage.get("completion_tokens") or 0)
        return str(data["choices"][0]["message"]["content"])

    return qwen


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--sample", type=int, default=None, help="seeded subset size")
    ap.add_argument("--rows", type=int, default=None, help="take only the first N of the sample")
    ap.add_argument("--cap-chars", type=int, default=CAP_CHARS)
    ap.add_argument("--files", type=int, default=1, help="top FTS5 files to include")
    ap.add_argument("--select", choices=("top", "model"), default="top")
    ap.add_argument("--candidates", type=int, default=5)
    ap.add_argument("--context", choices=("file", "oracle"), default="file")
    ap.add_argument(
        "--oracle-adjacent",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "oracle context: also include the pages adjacent to each gold evidence "
            "page (the upstream evidence_pages are off-by-1 for some rows - "
            "reconvene E section 2, row 2: q0140 p.7 vs [6], q0832 p.3 vs [1,2]); "
            "pass --no-oracle-adjacent to disable"
        ),
    )
    ap.add_argument("--scratchpad-rounds", type=int, default=0)
    ap.add_argument("--backend", choices=("qwen", "gemini", "openrouter"), default="qwen")
    ap.add_argument("--model", default=None, help="gemini model id (default: production MODEL)")
    ap.add_argument("--thinking", choices=("minimal", "low", "medium", "high"), default="minimal")
    ap.add_argument("--usd-per-m-in", type=float, default=0.30)
    ap.add_argument("--usd-per-m-out", type=float, default=2.50)
    ap.add_argument("--spend-cap-usd", type=float, default=0.25)
    args = ap.parse_args()
    sys.path.insert(0, str(HERE))
    import bench_mmlongdoc as bench
    import bench_mmlongdoc_hermes as hb
    from voice_pipeline.doc_answer import passages_with_meta

    from voice_agent.rag.dbindex import DbIndex

    se = bench.load_sufficiency_eval()
    transport = se.Relay(bench.base_url_default(), bench.read_key(), bench.DEFAULT_MODEL)
    spent = {"usd": 0.0, "in": 0, "out": 0, "think": 0}
    row_usage = {"in": 0, "out": 0}
    llm = make_llm(args, transport, se, bench, spent, row_usage)
    # ticket 278 (T1): the run row records who answered (the score header must
    # say the real backend, not a hardcoded "local Qwen")
    if args.backend == "openrouter":
        answerer = (
            f"OpenRouter ({args.model or 'anthropic/claude-haiku-5.5'}, reasoning={args.thinking})"
        )
        thinking = args.thinking
    elif args.backend == "gemini":
        answerer = f"Gemini ({args.model or 'production MODEL'}, thinking={args.thinking})"
        thinking = args.thinking
    else:
        answerer = f"local Qwen relay ({bench.DEFAULT_MODEL})"
        thinking = None
    db = OUT / "corpus25" / "corpus.db"
    ix = DbIndex(db, raw_root=OUT / "corpus25" / "corpus")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    all_rows = [
        r for r in bench.load_questions(bench.DEFAULT_QUESTIONS) if r["split"] == args.split
    ]
    rows = hb.pick(all_rows, args.sample)
    rows = rows[: args.rows] if args.rows else rows
    out_path = OUT / f"run-{args.tag}.jsonl"
    done = bench.read_done_ids(out_path)
    stopped = False
    with out_path.open("a") as fh:
        for i, r in enumerate(rows, 1):
            if str(r["id"]) in done:
                continue
            row_usage["in"] = 0
            row_usage["out"] = 0
            q = str(r["question"]).strip()
            t0 = time.perf_counter()
            srcs: list[str] = []
            n_calls = 0
            try:
                if args.context == "oracle":
                    pages = [int(p) for p in r.get("evidence_pages") or []]
                    ctx = oracle_context(
                        conn, str(r["doc_id"]), pages, adjacent=args.oracle_adjacent
                    )
                    srcs = [str(r["doc_id"])]
                else:
                    n_files = args.candidates if args.select == "model" else 3
                    ps = passages_with_meta(ix.file_context(q, n_files=n_files))
                    srcs = list(dict.fromkeys(p["source"] for p in ps))[: args.files]
                    if args.select == "model" and len(srcs) > 1:
                        previews = []
                        for k, sfile in enumerate(srcs, 1):
                            fp = DOCS / (Path(sfile).stem + ".txt")
                            head = (
                                re.sub(r"\s+", " ", fp.read_text()[:1500])[:400]
                                if fp.exists()
                                else ""
                            )
                            previews.append(f"{k}. {Path(sfile).name}: {head}")
                        content = f"Question: {q}\n\nFiles:\n" + "\n".join(previews)
                        try:
                            pick = loads_first(await llm(PICK_SYSTEM, content, PICK_SCHEMA)).get(
                                "file"
                            )
                        except SpendCapError:
                            raise
                        except Exception as exc:  # noqa: BLE001
                            print(f"{r['id']} pick error {exc}", file=sys.stderr)
                            pick = None
                        n_calls += 1
                        if isinstance(pick, int) and 1 <= pick <= len(srcs):
                            srcs = [srcs[pick - 1]]
                        else:
                            srcs = srcs[:1]
                    parts = []
                    for sfile in srcs:
                        f = DOCS / (Path(sfile).stem + ".txt")
                        if f.exists():
                            body = fit(f.read_text(), q, args.cap_chars // max(len(srcs), 1))
                            parts.append(
                                f"### FILE: {Path(sfile).name}\n{body}" if len(srcs) > 1 else body
                            )
                    ctx = "\n\n".join(parts)
                answer = ""
                pad: list = []
                if ctx and args.scratchpad_rounds > 0:
                    answer, pad, c = await scratch_answer(llm, q, ctx, args.scratchpad_rounds)
                    n_calls += c
                elif ctx:
                    try:
                        raw = await llm(SYSTEM, f"Question: {q}\n\nDocument:\n{ctx}", ANSWER_SCHEMA)
                        answer = str(loads_first(raw).get("answer", "")).strip()
                    except SpendCapError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        print(f"{r['id']} error {exc}", file=sys.stderr)
                    n_calls += 1
            except SpendCapError as exc:
                print(f"{exc}; stopping before {r['id']}", file=sys.stderr)
                stopped = True
                break
            refused = (not answer) or "not answerable" in answer.lower()
            rec = {
                "id": r["id"],
                "doc_id": r["doc_id"],
                "split": r["split"],
                "question": r["question"],
                "status": "none" if refused else "accepted",
                "spoken": None if refused else answer,
                "file": srcs[0] if srcs else None,
                "file_matches_doc_id": any(Path(x).name == r["doc_id"] for x in srcs),
                "quotes": [],
                "cited_pages": [],
                "quote_files": [],
                "calls": n_calls,
                "scratchpad": pad,
                "fallback": None,
                "lane_mode": f"wholedoc-{args.backend}-{args.context}",
                # ticket 278 (T1): the real answerer + per-row tokens + the
                # refusal flag the score_clean unanswerable strata read
                "answerer": answerer,
                "thinking": thinking,
                "refused": refused,
                "tokens_in": row_usage["in"],
                "tokens_out": row_usage["out"],
                "seconds": round(time.perf_counter() - t0, 1),
                "context_chars": len(ctx),
            }
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(
                f"[{i}/{len(rows)}] {r['id']} {rec['status']} calls={n_calls} "
                f"{rec['seconds']}s est_usd={spent['usd']:.3f}",
                file=sys.stderr,
            )
    if args.backend in ("gemini", "openrouter"):
        print(
            f"{args.backend} model={args.model or 'prod'} thinking={args.thinking} "
            f"in={spent['in']} out={spent['out']} thinking_tokens={spent['think']} "
            f"est_usd=${spent['usd']:.3f} stopped_at_cap={stopped}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
