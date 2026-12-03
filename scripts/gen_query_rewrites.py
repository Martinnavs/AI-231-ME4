"""Ticket 345: precompute query rewrites ONCE and cache them (free: the local
Qwen relay only, temperature 0, no network beyond the relay, no paid call).

HyDE and keyword query expansion for file routing (docs/
RAG-PRACTICES-VS-ME4-2026-12-03.md item 4, tip 11: "not tried"). One relay
call per (row, variant); the reply is cached so the routing harness
(scripts/eval_routing.py --query-rewrite) can be re-run any number of times
without another model call:

  out/routing/hyde/<set>.jsonl
  one line per (id, variant):
    {"id", "question", "variant", "rewrite", "tokens_in", "tokens_out", "tokens"}

Variants (per the ticket):
  hyde   a 2-sentence document-style passage that would answer the question
         (no invented numbers or names unless implied by the question)
  terms  8 to 12 search terms/phrases (synonyms, likely headings, units), one
         line

Sets (the same row loaders as scripts/eval_routing.py):
  unsealed100  eval/routing/unsealed100.jsonl (100 rows)
  dev          the dev answerable in-scope rows (eval/mmlongdoc/questions.jsonl)
  disjoint60   SEALED (sha256 verified first, the ticket 330 convention)
  rep40        SEALED, the doc rows (office / sheet_math / html_md)

The sealed multifile set (eval/multifile) is NOT touched.

The relay is the OpenAI-compatible Qwen relay (http://127.0.0.1:18080/v1 by
default, model Qwen/Qwen3.8-27B), called the way scripts/bench_baselines.py /
scripts/judge_eval.py call it: scripts/sufficiency_eval.py Relay +
relay_payload (temperature 0, JSON-only), the key from judge_eval.read_key
(JUDGE_API_KEY or ~/.secrets/api_key.txt, never printed). Calls run one at a
time: the relay is shared with coding runs. The run is RESUMABLE: (id,
variant) pairs already in the cache file are skipped; a row whose call or
parse failed is left absent and retried on the next pass. Three consecutive
failed rows abort loudly (the bench convention).

Run from the repo root:
  PYTHONPATH=src:pipeline/src <venv-python> scripts/gen_query_rewrites.py
  (default: all four sets, both variants)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = os.environ.get("JUDGE_BASE_URL", "http://127.0.0.1:18080/v1")
DEFAULT_MODEL = "Qwen/Qwen3.8-27B"
DEFAULT_OUT_DIR = REPO_ROOT / "out" / "routing" / "hyde"
CONSECUTIVE_ERROR_LIMIT = 3

UNSEALED100 = REPO_ROOT / "eval" / "routing" / "unsealed100.jsonl"

# --- the two variants (prompts fixed for this ticket; temperature 0) ----------
VARIANTS = ("hyde", "terms")

HYDE_SYSTEM = (
    "You rewrite spoken document questions for lexical document search. "
    "You never answer the question yourself; you only produce the search text."
)
HYDE_USER = (
    "Question: {question}\n"
    "Write a 2-sentence passage, in the style of an excerpt from the document "
    "that contains the answer, that would answer this question. Use only "
    "information implied by the question itself: do not invent numbers, dates, "
    "names, or organisations. Plain text, no headings, no quotes.\n"
    'Reply with JSON only: {{"rewrite": "<the 2-sentence passage>"}}'
)
TERMS_SYSTEM = HYDE_SYSTEM
TERMS_USER = (
    "Question: {question}\n"
    "Write 8 to 12 search terms or short phrases that would find the document "
    "answering this question: synonyms of the question's key words, likely "
    "document headings or section titles, and units or formats the answer is "
    "likely stated in. Plain one line, comma-separated, no numbering, no "
    "explanation, no quotes around individual terms.\n"
    'Reply with JSON only: {{"rewrite": "<the one line of comma-separated terms>"}}'
)


# --- module loading (the sibling scripts/ files, not a package) -----------------
def _load_module(name: str, filename: str) -> Any:
    module = sys.modules.get(name)
    if module is not None:
        return module
    path = Path(__file__).resolve().with_name(filename)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_se() -> Any:
    """scripts/sufficiency_eval.py: the Relay and relay_payload (temperature 0,
    JSON-only request, the judge_eval convention)."""
    return _load_module("sufficiency_eval_345", "sufficiency_eval.py")


def load_judge_eval() -> Any:
    """scripts/judge_eval.py: read_key (JUDGE_API_KEY or ~/.secrets/api_key.txt)."""
    return _load_module("judge_eval_345", "judge_eval.py")


def load_eval_routing() -> Any:
    """scripts/eval_routing.py: the set row loaders (dev_rows, disjoint_rows,
    rep40_rows, file_rows) and the sealed-set verification."""
    return _load_module("eval_routing_345", "eval_routing.py")


# --- the sets ---------------------------------------------------------------------


def set_rows(set_name: str, er: Any) -> list[Any]:
    """The eval rows of a set, exactly as scripts/eval_routing.py loads them
    (the sealed sets are verified first)."""
    if set_name == "unsealed100":
        return er.file_rows(UNSEALED100)
    if set_name == "dev":
        return er.dev_rows()
    if set_name == "disjoint60":
        er.verify_sealed("disjoint60")
        return er.disjoint_rows()
    if set_name == "rep40":
        er.verify_sealed("rep40")
        return er.rep40_rows()
    raise RuntimeError(f"unknown set {set_name!r}")


def prompt_for(variant: str, question: str) -> tuple[str, str]:
    if variant == "hyde":
        return HYDE_SYSTEM, HYDE_USER.format(question=question)
    if variant == "terms":
        return TERMS_SYSTEM, TERMS_USER.format(question=question)
    raise RuntimeError(f"unknown variant {variant!r}")


def parse_reply(text: Any) -> str:
    """The rewrite text from the relay's JSON reply. Raises ValueError when the
    reply is unusable (the row is left uncached and retried on the next pass)."""
    t = str(text or "").strip()
    try:
        obj = json.loads(t)
    except ValueError:
        start, end = t.find("{"), t.rfind("}")
        if start == -1 or end <= start:
            raise ValueError(f"relay reply is not JSON: {t[:120]!r}") from None
        try:
            obj = json.loads(t[start : end + 1])
        except ValueError:
            raise ValueError(f"relay reply is not a JSON object: {t[:120]!r}") from None
    if not isinstance(obj, dict):
        raise ValueError(f"relay reply is not a JSON object: {t[:120]!r}")
    rw = str(obj.get("rewrite") or "").strip()
    if not rw:
        raise ValueError("relay reply has no non-empty rewrite")
    return rw


def cached_pairs(path: Path) -> set[tuple[str, str]]:
    done: set[tuple[str, str]] = set()
    if not path.is_file():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        done.add((str(r.get("id") or ""), str(r.get("variant") or "")))
    return done


def generate_set(
    set_name: str,
    rows: list[Any],
    variants: list[str],
    transport: Any,
    model: str,
    se: Any,
    out_dir: Path,
) -> dict[str, Any]:
    """One set: for every row and variant not already cached, one relay call;
    each successful reply is appended to the cache file IMMEDIATELY (the file
    is resumable). Returns the summary."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{set_name}.jsonl"
    done = cached_pairs(path)
    work = [(row, variant) for row in rows for variant in variants if (row.id, variant) not in done]
    print(
        f"[{set_name}] {len(rows)} rows x {len(variants)} variant(s): "
        f"{len(work)} call(s) to make, {len(done)} already cached",
        file=sys.stderr,
    )
    calls = 0
    failures = 0
    consecutive = 0
    tokens_in = tokens_out = 0
    t0 = time.time()
    with path.open("a", encoding="utf-8") as fh:
        for row, variant in work:
            system, user = prompt_for(variant, row.question)
            try:
                payload = se.relay_payload(model, system + se.JSON_ONLY_SUFFIX, user)
                data = transport.post(payload)
                choices = data.get("choices") or []
                message = choices[0].get("message") if choices else None
                text = message.get("content") if isinstance(message, dict) else None
                rewrite = parse_reply(text)
            except Exception as exc:  # relay down, non-JSON, malformed
                failures += 1
                consecutive += 1
                print(
                    f"  {row.id} {variant}: call failed ({exc}); left uncached "
                    "(the next pass retries)",
                    file=sys.stderr,
                )
                if consecutive >= CONSECUTIVE_ERROR_LIMIT:
                    raise RuntimeError(
                        f"{CONSECUTIVE_ERROR_LIMIT} consecutive failed rows "
                        f"(last {row.id} {variant}); the relay is likely down - "
                        "the cache file is resumable"
                    ) from None
                continue
            usage = data.get("usage") or {}
            tin = int(usage.get("prompt_tokens") or 0)
            tout = int(usage.get("completion_tokens") or 0)
            tokens_in += tin
            tokens_out += tout
            calls += 1
            consecutive = 0
            fh.write(
                json.dumps(
                    {
                        "id": row.id,
                        "question": row.question,
                        "variant": variant,
                        "rewrite": rewrite,
                        "tokens_in": tin,
                        "tokens_out": tout,
                        "tokens": tin + tout,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            fh.flush()
    total_pairs = cached_pairs(path)
    return {
        "set": set_name,
        "rows": len(rows),
        "calls_this_pass": calls,
        "failures_this_pass": failures,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cached_pairs": len(total_pairs),
        "expected_pairs": len(rows) * len(variants),
        "seconds": round(time.time() - t0, 1),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="ticket 345: precompute the HyDE / terms query rewrites "
        "(free Qwen relay, temperature 0, cached)",
    )
    ap.add_argument(
        "--sets",
        default=",".join(("unsealed100", "dev", "disjoint60", "rep40")),
        help="comma list (default: unsealed100,dev,disjoint60,rep40)",
    )
    ap.add_argument(
        "--variants", default=",".join(VARIANTS), help="comma list (default: hyde,terms)"
    )
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="default: out/routing/hyde")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL, help="the Qwen relay base URL")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    args = ap.parse_args(argv)
    sets = [s.strip() for s in args.sets.split(",") if s.strip()]
    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    for v in variants:
        if v not in VARIANTS:
            raise RuntimeError(f"unknown variant {v!r} (want {', '.join(VARIANTS)})")
    try:
        er = load_eval_routing()
        se = load_se()
        je = load_judge_eval()
        transport = se.Relay(args.base_url, str(je.read_key()), args.model)
        payload = se.relay_payload(args.model, "Reply with JSON only.", 'Say {"ok": 1}')
        transport.post(payload)  # preflight: one tiny free call (the bench convention)
        print(f"relay preflight OK ({args.base_url}, {args.model})", file=sys.stderr)
        summaries = []
        for set_name in sets:
            rows = set_rows(set_name, er)
            summaries.append(
                generate_set(
                    set_name, rows, variants, transport, args.model, se, Path(args.out_dir)
                )
            )
        for s in summaries:
            complete = s["cached_pairs"] >= s["expected_pairs"]
            print(
                f"{s['set']}: {s['calls_this_pass']} calls "
                f"(tokens in/out {s['tokens_in']}/{s['tokens_out']}), "
                f"{s['cached_pairs']}/{s['expected_pairs']} pairs cached "
                f"({'complete' if complete else 'INCOMPLETE - re-run to retry the failures'}), "
                f"{s['seconds']}s"
            )
        incomplete = [s["set"] for s in summaries if s["cached_pairs"] < s["expected_pairs"]]
        return 0 if not incomplete else 3
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"gen_query_rewrites: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
