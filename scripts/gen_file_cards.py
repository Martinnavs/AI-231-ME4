"""Ticket 360: per-file retrieval cards (pre-parse, model-generated).

For every file in an ingest corpus DB, build a small model input from the
ingest-time card (title, headings/sections, table columns - the static
extraction of src/voice_agent/rag/file_cards.py) plus the first ~3,000
characters of the file's text, and ask a model for one JSON object:

  {"title": str, "aliases": [str], "summary": str, "questions": [str]}

title    - the document's real title (no file extension)
aliases  - a few other names / phrasings people would use for this file
summary  - at most 2 sentences
questions- 5 to 10 short spoken-style questions this file answers

Prompt rules: only facts stated in the input; no invented numbers or names;
every question must be answerable from the file; no file extensions.

The cards are the DOCUMENT side of the ticket 345 lesson: extra terms that
come from the file, not the query. Stage 2 indexes them as their own
weighted lexical field (DbIndex(cards_v2=...), off by default).

Backends
  qwen    (default) - the local OpenAI-compatible relay the other scripts
          use (scripts/bench_baselines.py / scripts/judge_eval.py):
          $JUDGE_BASE_URL or http://127.0.0.1:18080/v1, model
          Qwen/Qwen3.8-27B. FREE. Key: $JUDGE_API_KEY or ~/.secrets/api_key.txt.
  gemini  - OpenRouter chat completions (model google/gemini-3.1-flash-lite),
          PAID. Requires --max-usd (refused without it, no default) and a
          key from $OPENROUTER_API_KEY (refused without one). Not used by
          this ticket's runs.

Cache: out/cards/<db-stem>.jsonl (disambiguated with the DB's parent dir
name when the stem is not unique, e.g. out/cards/corpus25-corpus.jsonl),
one line per finished file, keyed by the file's sha256 (from the files
table) so reruns skip finished files. Parallel workers (default 4). A
failed file gets no card and never blocks the run.

Examples (from the repo root):
  python scripts/gen_file_cards.py --db out/mmlongdoc/corpus25/corpus.db
  python scripts/gen_file_cards.py --db out/routing/unsealed500/corpus.db \
      --priority eval/routing/unsealed100.jsonl
  python scripts/gen_file_cards.py --db <db> --backend gemini --max-usd 2
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

#: first ~3,000 characters of the file's text go into the model input
TEXT_PREFIX_CHARS = 3000
#: headings / sections and column headers shown in the model input
MAX_HEADINGS = 25
MAX_COLUMNS = 30
MAX_ALIASES = 8
MAX_QUESTIONS = 10
MIN_QUESTIONS = 5
TABULAR_KINDS = frozenset({"csv", "tsv", "xlsx", "xls"})
#: consecutive per-file failures that abort the run (the relay is down)
MAX_CONSECUTIVE_FAILURES = 8

DEFAULT_QWEN_BASE_URL = os.environ.get("JUDGE_BASE_URL", "http://127.0.0.1:18080/v1")
DEFAULT_QWEN_MODEL = "Qwen/Qwen3.8-27B"
GEMINI_URL = "https://openrouter.ai/api/v1/chat/completions"
GEMINI_MODEL = "google/gemini-3.1-flash-lite"
#: conservative Gemini prices (ticket 360): $/M tokens
GEMINI_PRICE_IN = 0.30
GEMINI_PRICE_OUT = 2.50

_EXT_RE = re.compile(
    r"\.(pdf|docx?|xlsx?|csv|tsv|pptx?|odt|ods|odp|rtf|txt|md|html?|json|xml|log|tex|epub)\s*$",
    re.I,
)
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")

SYSTEM_PROMPT = """You write retrieval cards for document files in a searchable corpus.
Given a file's title, its headings/sheet-and-column names and the start of its text,
output ONE JSON object and nothing else, with exactly these keys:

{"title": string, "aliases": [string], "summary": string, "questions": [string]}

- "title": the document's real title as a person would say it. No file extension.
- "aliases": 0 to 4 short alternative names or phrasings people might use to ask for
  this file (company + document type, year, acronym). May be empty. No file extension.
- "summary": what this file is and covers, in at most 2 sentences.
- "questions": 5 to 10 short questions, in the style of a spoken voice query, that
  THIS FILE answers. Each must be answerable from the file's content alone.

Hard rules:
- Use ONLY facts stated in the input. Never invent numbers, names, dates or claims.
- Every question must be answerable from this file.
- Nowhere in any field may a file extension appear (.pdf, .xlsx, ...).
- Output raw JSON only: no markdown, no code fences, no commentary."""


def build_user_prompt(
    rel_key: str, kind: str, title: str, headings: list[str], columns: list[str], text_prefix: str
) -> str:
    lines: list[str] = []
    if title:
        lines.append(f"TITLE (from the document): {title}")
    if headings:
        lines.append("HEADINGS / SECTIONS:\n" + "\n".join(f"- {h}" for h in headings))
    if columns:
        lines.append("COLUMN / SHEET NAMES:\n" + ", ".join(columns))
    lines.append(f"FILE NAME: {rel_key}")
    lines.append(f"FILE KIND: {kind}")
    lines.append(f"CONTENT (first {len(text_prefix)} characters):\n{text_prefix}")
    return "\n\n".join(lines)


@dataclass
class FileSpec:
    """One file of the corpus DB to card."""

    rel_key: str
    kind: str
    sha256: str
    title: str = ""
    sections: list[str] = field(default_factory=list)
    table_columns: list[str] = field(default_factory=list)
    text_prefix: str = ""


@dataclass
class CardResult:
    rel_key: str
    status: str  # "ok" | "cached" | "failed" | "skipped"
    error: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    card: dict[str, Any] | None = None


def _clean_str(value: Any, *, cap: int = 300) -> str:
    s = str(value or "").strip()
    s = re.sub(r"\s+", " ", s)
    return s[:cap]


def strip_extension(title: str) -> str:
    return _EXT_RE.sub("", title.strip()).strip()


def _clean_summary(s: str) -> str:
    """Cap the summary at 2 sentences (deterministic post-processing of a
    model that overran the prompt)."""
    s = re.sub(r"\s+", " ", str(s or "").strip())
    if not s:
        return s
    parts = _SENT_SPLIT_RE.split(s)
    # a split piece without a terminal punctuation is the trailing fragment;
    # keep only the first two complete-ish sentences.
    kept = []
    for i, p in enumerate(parts[:3]):
        p = p.strip()
        if not p:
            continue
        if i and not kept[-1].endswith((".", "!", "?", '"', ")")):
            kept[-1] += " " + p
            continue
        kept.append(p)
        if len(kept) == 2:
            break
    return " ".join(kept)[:400]


def parse_card_reply(raw: str) -> dict[str, Any]:
    """Tolerant parse (the loads_first convention of
    scripts/bench_mmlongdoc_wholedoc.py) plus validation. Raises ValueError
    when the reply is not a usable card; the caller then gives the file no
    card (never blocks)."""
    text = raw.strip()
    # strip a markdown code fence if the model added one
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise ValueError("no JSON object in the model reply")
    obj = json.JSONDecoder().raw_decode(text[start:])[0]
    if not isinstance(obj, dict):
        raise ValueError("the JSON reply is not an object")
    title = strip_extension(_clean_str(obj.get("title"), cap=200))
    if not title:
        raise ValueError("missing/empty title")
    aliases_raw = obj.get("aliases") or []
    if not isinstance(aliases_raw, list):
        aliases_raw = [aliases_raw]
    aliases: list[str] = []
    for a in aliases_raw:
        a = strip_extension(_clean_str(a, cap=120))
        if a and a not in aliases and a.casefold() != title.casefold():
            aliases.append(a)
    aliases = aliases[:MAX_ALIASES]
    summary = _clean_summary(obj.get("summary"))
    if not summary:
        raise ValueError("missing/empty summary")
    questions_raw = obj.get("questions") or []
    if not isinstance(questions_raw, list):
        raise ValueError("questions is not a list")
    questions: list[str] = []
    for q in questions_raw:
        q = _clean_str(q, cap=200)
        q = q.strip().rstrip(".")
        if q and q not in questions:
            questions.append(q)
    if not questions:
        raise ValueError("no usable questions")
    questions = questions[:MAX_QUESTIONS]
    return {"title": title, "aliases": aliases, "summary": summary, "questions": questions}


# --- corpus DB reading -------------------------------------------------------------


def load_file_specs(db: Path) -> list[FileSpec]:
    """Every status='ok' file of the corpus, with its ingest-time card fields
    (title / sections / table columns - the static extraction of
    voice_agent.rag.file_cards) and the first ~3,000 chars of its text."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        out: list[FileSpec] = []
        rows = conn.execute(
            "SELECT rel_key, kind, sha256, status FROM files ORDER BY rel_key"
        ).fetchall()
        for rel_key, kind, sha256, status in rows:
            if status != "ok":
                continue
            spec = FileSpec(rel_key=rel_key, kind=str(kind or ""), sha256=str(sha256 or ""))
            card = conn.execute(
                "SELECT card_text FROM file_cards WHERE rel_key = ?", (rel_key,)
            ).fetchone()
            if card and card[0]:
                try:
                    data = json.loads(card[0])
                    spec.title = str(data.get("title") or "")
                    spec.sections = [str(s) for s in (data.get("sections") or [])][:MAX_HEADINGS]
                    spec.table_columns = [str(c) for c in (data.get("table_columns") or [])][
                        :MAX_COLUMNS
                    ]
                except ValueError:
                    pass
            chunks = [
                str(t or "")
                for (t,) in conn.execute(
                    "SELECT text FROM chunk_data WHERE rel_key = ? ORDER BY ord", (rel_key,)
                )
            ]
            if not spec.title:
                spec.title = rel_key
            buf: list[str] = []
            total = 0
            for t in chunks:
                if not t:
                    continue
                room = TEXT_PREFIX_CHARS - total
                if room <= 0:
                    break
                buf.append(t[:room])
                total += min(len(t), room)
            spec.text_prefix = "\n".join(buf)[:TEXT_PREFIX_CHARS]
            out.append(spec)
        return out
    finally:
        conn.close()


def order_by_priority(specs: list[FileSpec], priority_jsonl: Path) -> list[FileSpec]:
    """Priority order (ticket 360, time budget): the gold files of the given
    questions JSONL first (in order of first appearance), then the rest."""
    seen: list[str] = []
    for line in priority_jsonl.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        g = Path(str(r.get("gold_file") or "")).name
        if g and g not in seen:
            seen.append(g)
    rank = {g: i for i, g in enumerate(seen)}
    return sorted(specs, key=lambda s: (rank.get(s.rel_key, len(seen)), s.rel_key))


# --- cache --------------------------------------------------------------------------


def load_cache(path: Path) -> dict[str, dict[str, Any]]:
    """sha256 -> cached card line; a second map file->line is rebuilt here too
    (files with identical content share a sha, so the sha is the key)."""
    cache: dict[str, dict[str, Any]] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            sha = str(row.get("sha256") or "")
            if sha:
                cache[sha] = row
    return cache


def append_cache(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


# --- backends -----------------------------------------------------------------------


def read_qwen_key() -> str:
    env_key = os.environ.get("JUDGE_API_KEY", "").strip()
    if env_key:
        return env_key
    path = Path.home() / ".secrets" / "api_key.txt"
    try:
        key = path.read_text(encoding="utf-8").strip()
    except OSError:
        raise RuntimeError(f"cannot read the relay key from {path}") from None
    if not key:
        raise RuntimeError(f"the relay key file is empty: {path}")
    return key


def relay_chat(
    base_url: str, api_key: str, model: str, system: str, user: str, timeout: float = 180.0
) -> tuple[str, int, int]:
    """One chat completion: (reply text, tokens_in, tokens_out). Retries once
    on HTTP/connection errors (the judge_eval.Relay convention)."""
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.0,
        "max_tokens": 2048,
        # the relay model is a thinking model; an empty thinking budget is
        # not guaranteed, so ask for no reasoning - otherwise the full
        # max_tokens can be spent on reasoning and the content comes back
        # empty (the model's JSON is short enough to need no thinking).
        "chat_template_kwargs": {"enable_thinking": False},
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    last: Exception | None = None
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(
                url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not isinstance(data, dict):
                raise RuntimeError("the relay answered with a non-JSON object")
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            if not content.strip():
                raise RuntimeError("the relay returned empty content (thinking ate the budget?)")
            usage = data.get("usage") or {}
            tokens_in = int(usage.get("prompt_tokens") or len(system + user) // 4)
            tokens_out = int(usage.get("completion_tokens") or len(content) // 4)
            return str(content), tokens_in, tokens_out
        except (
            urllib.error.URLError,
            urllib.error.HTTPError,
            TimeoutError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            last = exc
            time.sleep(2.0 * attempt)
    raise RuntimeError(f"the relay failed twice ({type(last).__name__}: {last})") from last


def gemini_chat(
    max_usd_budget: float, system: str, user: str, state: dict[str, float]
) -> tuple[str, int, int]:
    """The PAID Gemini path through OpenRouter. Refused without --max-usd (no
    default) and without a key. ``state`` accumulates the spend and aborts
    past the cap. NOT RUN by this ticket."""
    if max_usd_budget <= 0:
        raise RuntimeError("gemini backend requires --max-usd (a spend cap; no default)")
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("gemini backend requires $OPENROUTER_API_KEY (none is set)")
    payload = {
        "model": GEMINI_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.0,
        "max_tokens": 1536,
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    last: Exception | None = None
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(
                GEMINI_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=180.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not isinstance(data, dict):
                raise RuntimeError("openrouter answered with a non-JSON object")
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            usage = data.get("usage") or {}
            tokens_in = int(usage.get("prompt_tokens") or len(system + user) // 4)
            tokens_out = int(usage.get("completion_tokens") or len(content) // 4)
            spend = tokens_in * GEMINI_PRICE_IN / 1e6 + tokens_out * GEMINI_PRICE_OUT / 1e6
            state["usd"] = state.get("usd", 0.0) + spend
            if state["usd"] > max_usd_budget:
                raise RuntimeError(
                    f"gemini spend ${state['usd']:.4f} exceeds --max-usd {max_usd_budget}"
                )
            return str(content), tokens_in, tokens_out
        except (
            urllib.error.URLError,
            urllib.error.HTTPError,
            TimeoutError,
            OSError,
            ValueError,
        ) as exc:
            last = exc
            time.sleep(2.0 * attempt)
    raise RuntimeError(f"openrouter failed twice ({type(last).__name__}: {last})") from last


# --- one file ------------------------------------------------------------------------


def card_one(
    spec: FileSpec,
    *,
    backend: str,
    base_url: str,
    model: str,
    api_key: str,
    max_usd: float,
    spend: dict[str, float],
) -> CardResult:
    prompt = build_user_prompt(
        spec.rel_key,
        spec.kind,
        spec.title,
        spec.sections,
        spec.table_columns,
        spec.text_prefix,
    )
    if backend == "gemini":
        raw, tin, tout = gemini_chat(max_usd, SYSTEM_PROMPT, prompt, spend)
    else:
        raw, tin, tout = relay_chat(base_url, api_key, model, SYSTEM_PROMPT, prompt)
    card = parse_card_reply(raw)
    return CardResult(rel_key=spec.rel_key, status="ok", tokens_in=tin, tokens_out=tout, card=card)


def store_cards_in_db(db: Path, cards_jsonl: Path) -> int:
    """Upsert every card line into the corpus DB's ``file_cards_v2`` table
    (file, title, aliases, summary, questions; aliases/questions as JSON
    arrays) so ``DbIndex(cards_v2="auto")`` can pick them up. Returns the
    number of rows stored."""
    rows: list[tuple[str, str, str, str, str]] = []
    for line in cards_jsonl.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        f = str(r.get("file") or "").strip()
        if not f:
            continue
        rows.append(
            (
                f,
                str(r.get("title") or ""),
                json.dumps(r.get("aliases") or [], ensure_ascii=False),
                str(r.get("summary") or ""),
                json.dumps(r.get("questions") or [], ensure_ascii=False),
            )
        )
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS file_cards_v2 ("
            " file TEXT PRIMARY KEY, title TEXT, aliases TEXT,"
            " summary TEXT, questions TEXT)"
        )
        conn.executemany(
            "INSERT OR REPLACE INTO file_cards_v2 "
            "(file, title, aliases, summary, questions) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


# --- driver ---------------------------------------------------------------------------


def run(args: argparse.Namespace) -> int:
    db = Path(args.db).expanduser().absolute()
    if not db.is_file():
        print(f"gen_file_cards: corpus DB not found: {db}", file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out).expanduser().absolute()
    else:
        # out/cards/<db-stem>.jsonl, disambiguated with the DB's parent dir
        # name: the corpus DBs are all named corpus.db (corpus25,
        # unsealed500, ...) and the caches must not collide.
        stem = f"{db.parent.name}-{db.stem}"
        out = REPO_ROOT / "out" / "cards" / f"{stem}.jsonl"
    if args.backend == "gemini":
        if args.max_usd is None or args.max_usd <= 0:
            print(
                "gen_file_cards: --backend gemini requires --max-usd > 0 "
                "(no default; refusing to spend)",
                file=sys.stderr,
            )
            return 2
    else:
        if args.max_usd:
            print(
                "gen_file_cards: note: --max-usd is ignored for the free qwen backend",
                file=sys.stderr,
            )

    specs = load_file_specs(db)
    if args.priority:
        prio = Path(args.priority).expanduser().absolute()
        if not prio.is_file():
            print(f"gen_file_cards: priority file not found: {prio}", file=sys.stderr)
            return 2
        specs = order_by_priority(specs, prio)
    if args.limit:
        specs = specs[: args.limit]
    cache = load_cache(out)
    todo: list[FileSpec] = []
    for s in specs:
        if s.sha256 and s.sha256 in cache:
            if args.force:
                todo.append(s)
            continue
        todo.append(s)

    if args.backend == "qwen":
        try:
            api_key = read_qwen_key()
        except RuntimeError as exc:
            print(f"gen_file_cards: {exc}", file=sys.stderr)
            return 2
    else:
        api_key = ""
    spend: dict[str, float] = {}
    results: list[CardResult] = []
    lock = __import__("threading").Lock()
    consecutive_failures = 0
    aborted = False

    def worker(spec: FileSpec) -> CardResult:
        nonlocal consecutive_failures, aborted
        if aborted:
            return CardResult(rel_key=spec.rel_key, status="skipped", error="aborted: relay down")
        try:
            res = card_one(
                spec,
                backend=args.backend,
                base_url=args.base_url,
                model=args.model,
                api_key=api_key,
                max_usd=args.max_usd or 0.0,
                spend=spend,
            )
        except Exception as exc:  # noqa: BLE001 - a failed file gets no card
            res = CardResult(rel_key=spec.rel_key, status="failed", error=str(exc))
        with lock:
            if res.status == "failed":
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    aborted = True
                    print(
                        f"gen_file_cards: {MAX_CONSECUTIVE_FAILURES} consecutive "
                        f"failures - aborting (relay down?)",
                        file=sys.stderr,
                    )
            else:
                consecutive_failures = 0
            if res.status == "ok":
                row = {
                    "file": spec.rel_key,
                    "sha256": spec.sha256,
                    "kind": spec.kind,
                    "backend": args.backend,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "tokens_in": res.tokens_in,
                    "tokens_out": res.tokens_out,
                    **res.card,
                }
                append_cache(out, [row])
        return res

    workers = max(1, args.workers)
    if todo:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for res in pool.map(worker, todo):
                results.append(res)
                n = len(results)
                if n % 25 == 0 or n == len(todo):
                    print(
                        f"  {n}/{len(todo)} done "
                        f"({sum(1 for r in results if r.status == 'ok')} ok, "
                        f"{sum(1 for r in results if r.status == 'failed')} failed)",
                        flush=True,
                    )

    n_ok = sum(1 for r in results if r.status == "ok")
    n_failed = sum(1 for r in results if r.status == "failed")
    n_cached = len(specs) - len(todo)
    tin = sum(r.tokens_in for r in results if r.status == "ok")
    tout = sum(r.tokens_out for r in results if r.status == "ok")
    coverage = (n_ok + n_cached) / len(specs) if specs else 0.0
    summary = {
        "db": str(db),
        "backend": args.backend,
        "out": str(out),
        "files_total": len(specs),
        "cards_this_run": n_ok,
        "cards_cached": n_cached,
        "cards_total": n_ok + n_cached,
        "failed": [{"file": r.rel_key, "error": r.error} for r in results if r.status == "failed"],
        "failed_count": n_failed,
        "coverage": round(coverage, 4),
        "tokens_in": tin,
        "tokens_out": tout,
        "tokens_per_file_in": round(tin / n_ok, 1) if n_ok else 0,
        "tokens_per_file_out": round(tout / n_ok, 1) if n_ok else 0,
    }
    if spend:
        summary["gemini_usd"] = round(spend.get("usd", 0.0), 6)
    summary_path = out.with_suffix(".summary.json")
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if args.store_db:
        n_stored = store_cards_in_db(db, out)
        summary["stored_in_db"] = n_stored
        summary_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"stored {n_stored} cards into the file_cards_v2 table of {db}")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if aborted:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="ticket 360: per-file retrieval cards (pre-parse, model-generated)"
    )
    ap.add_argument("--db", required=True, help="corpus DB (an ingest artifact)")
    ap.add_argument("--out", help="cache JSONL (default out/cards/<db-stem>.jsonl)")
    ap.add_argument(
        "--backend",
        choices=("qwen", "gemini"),
        default="qwen",
        help="qwen = the free local relay (default); gemini = PAID, requires --max-usd",
    )
    ap.add_argument("--workers", type=int, default=4, help="parallel workers (default 4)")
    ap.add_argument(
        "--max-usd",
        type=float,
        default=None,
        help="gemini spend cap (REQUIRED for --backend gemini)",
    )
    ap.add_argument(
        "--priority", metavar="JSONL", help="questions JSONL whose gold files are carded first"
    )
    ap.add_argument("--limit", type=int, default=None, help="card at most N files (smoke)")
    ap.add_argument("--force", action="store_true", help="re-card files already in the cache")
    ap.add_argument(
        "--store-db",
        action="store_true",
        help="also upsert the cached cards into the corpus DB's "
        "file_cards_v2 table (DbIndex cards_v2='auto')",
    )
    ap.add_argument(
        "--base-url",
        default=DEFAULT_QWEN_BASE_URL,
        help="relay base URL (default $JUDGE_BASE_URL or 127.0.0.1:18080/v1)",
    )
    ap.add_argument("--model", default=DEFAULT_QWEN_MODEL, help="relay model name")
    args = ap.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
