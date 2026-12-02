"""Real-web arm of the compound (doc+web) benchmark: Haiku through OpenRouter.

``bench_combos.py`` measures the compound path with a FAKE web (the row's stable fact) and
the Qwen relay. This script swaps in the two real things the owner wants to try:

  * the model: ``anthropic/claude-haiku-5.5`` through OpenRouter, reasoning ON for the document
    reader (medium) and LOW for the split call (the split has a 2 s budget);
  * the web: OpenRouter's web-search plugin (``plugins: [{"id": "web"}]``) behind the same
    ``web_answer`` lookup the compound path already calls. Tavily has no key here and Gemini
    grounding shares the (depleted) Gemini key, so this is the one live search path.

Each row runs the REAL ``compound.answer`` over the REAL wholedoc lane against the stand-in
corpus; the spoken answer is then judged against the row's gold by one free Qwen call
(``right`` = every part of the gold is stated; ``partial``; ``wrong``). The fake-web
"both halves" check does not apply (the web text is no longer a fixed string).

Spend: every OpenRouter call is appended to ``out/spend_ledger.csv`` (the ticket 334 ledger,
conservative prices) and a web-search call is booked at WEB_CALL_USD on top; ``--max-usd`` is a
hard cap (required). Offline otherwise. Run from the repo root with the pipeline venv:

  PYTHONPATH=$PWD/src:$PWD/pipeline/src <python> scripts/bench_haiku_web.py --max-usd 0.40
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS.parent
OUT_DIR = REPO_ROOT / "out" / "combos"

#: OpenRouter bills the web plugin per result (Exa-backed, about $0.004 a result, 5 by default);
#: a call is booked at the full five-result price, rounded up.
WEB_CALL_USD = 0.02
WEB_RESULTS = 3
SPLIT_EFFORT = "low"
READER_EFFORT = "medium"
WEB_SYSTEM = (
    "You are a voice assistant. Today is {today}. Your answer is spoken aloud: at most two short "
    "sentences, plain words, no lists, no markdown, no links. Anything that can change needs a "
    "search result, not memory. Settled facts need no search."
)
JUDGE_SYSTEM = (
    "You grade a spoken answer against a gold answer. Reply with JSON "
    '{"verdict": "right"|"partial"|"wrong", "reason": "<one short sentence>"}. "right": every '
    'part of the gold is stated correctly (rounding and wording do not matter). "partial": some '
    'parts stated correctly, others missing, but nothing contradicts the gold. "wrong": a '
    "contradiction, or nothing of the gold. Judge only against the gold given."
)


def _load(name: str, file: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class CapReached(RuntimeError):
    pass


def make_requests(
    cap_usd: float, ledger: Any, model: str, today: str, bb: Any, se: Any
) -> tuple[Any, Any, dict[str, int]]:
    """(lane request, web function, stats). The lane request is Haiku with reasoning (low for
    the split schema, medium otherwise); the web function is Haiku plus the web plugin."""
    import urllib.request

    import voice_pipeline.compound as compound
    from voice_pipeline.doc_reader import READER_MAX_OUTPUT_TOKENS

    key = bb.read_openrouter_key()
    stats = {"calls": 0, "web_calls": 0, "web_usd_x1000": 0}
    start_usd = ledger.total_usd()  # the ledger carries earlier runs; the cap is THIS run's

    def post(payload: dict[str, Any]) -> dict[str, Any]:
        last: Exception | None = None
        for attempt in range(3):
            req = urllib.request.Request(
                bb.OPENROUTER_URL,
                data=json.dumps(payload).encode(),
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    return json.load(resp)
            except Exception as exc:  # noqa: BLE001 - retried then re-raised
                last = exc
                time.sleep(2 * (attempt + 1))
        assert last is not None
        raise last

    def spent() -> float:
        return ledger.total_usd() - start_usd + stats["web_usd_x1000"] / 1000

    def guard(est_in: float, extra_usd: float) -> None:
        if spent() + extra_usd + est_in * 0.3 / 1e6 > cap_usd:
            raise CapReached(f"${spent():.4f} spent, cap ${cap_usd}")

    def text_of(data: dict[str, Any]) -> str:
        choices = data.get("choices") or []
        message = choices[0].get("message") if choices else None
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str):
            raise RuntimeError(f"openrouter returned no message content: {str(data)[:200]}")
        return text

    def book(data: dict[str, Any], est_in: float) -> None:
        usage = data.get("usage") or {}
        ledger.record(
            int(usage.get("prompt_tokens") or est_in), int(usage.get("completion_tokens") or 0)
        )
        stats["calls"] += 1

    async def request(
        system: str,
        content: str,
        schema: Any = None,
        *,
        thinking: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        est_in = (len(system) + len(content)) / 4
        guard(est_in, 0.0)
        effort = SPLIT_EFFORT if schema is compound.SPLIT_SCHEMA else READER_EFFORT
        cap = max_output_tokens if max_output_tokens is not None else READER_MAX_OUTPUT_TOKENS
        data = await asyncio.to_thread(
            post,
            {
                "model": model,
                "messages": [
                    {"role": "system", "content": system + se.JSON_ONLY_SUFFIX},
                    {"role": "user", "content": content},
                ],
                "max_tokens": cap + bb.OPENROUTER_REASONING_ALLOWANCE,
                "reasoning": {"effort": effort},
                "response_format": {"type": "json_object"},
            },
        )
        book(data, est_in)
        return text_of(data)

    async def web(query: str) -> str | None:
        est_in = 400.0
        guard(est_in, WEB_CALL_USD)
        stats["web_calls"] += 1
        stats["web_usd_x1000"] += int(WEB_CALL_USD * 1000)
        data = await asyncio.to_thread(
            post,
            {
                "model": model,
                "messages": [
                    {"role": "system", "content": WEB_SYSTEM.format(today=today)},
                    {"role": "user", "content": str(query)},
                ],
                "max_tokens": 600,
                "reasoning": {"effort": "low"},
                "plugins": [{"id": "web", "max_results": WEB_RESULTS}],
            },
        )
        book(data, est_in)
        return text_of(data).strip() or None

    stats["start_usd"] = start_usd  # type: ignore[assignment]
    return request, web, stats


async def judge(
    se: Any, base_url: str, model: str, key: str, row: dict[str, Any]
) -> dict[str, str]:
    transport = se.Relay(base_url, key, model)
    payload = se.relay_payload(
        model,
        JUDGE_SYSTEM,
        f"Question: {row['question']}\nGold answer: {row['gold']}\nSpoken answer: {row['spoken']}",
    )
    try:
        data = await asyncio.to_thread(transport.post, payload)
        text = data["choices"][0]["message"]["content"]
        parsed = json.loads(text)
        return {"verdict": str(parsed.get("verdict")), "reason": str(parsed.get("reason"))}
    except Exception as exc:  # noqa: BLE001
        return {"verdict": "judge-error", "reason": repr(exc)[:120]}


async def _run(args: argparse.Namespace) -> int:
    bc = _load("bench_combos_hw", "bench_combos.py")
    bb = _load("bench_baselines_hw", "bench_baselines.py")
    se = bc.load_se()
    bench = bc.load_bench()
    import voice_pipeline.compound as compound
    from voice_pipeline.doc_answer import passages_with_meta

    from voice_agent.rag.dbindex import DbIndex

    if args.set == "dev":
        raw = bc.load_dev_rows()
    elif args.set == "stand-in":
        raw = bc.load_standin_rows()
    else:
        raise SystemExit("only the dev and stand-in sets (the sealed combo run is used up)")
    specs = [bc.row_spec(r, args.set) for r in raw]
    if args.rows:
        keep = set(args.rows.split(","))
        specs = [s for s in specs if s["id"] in keep]
    db, raw_root = bc.corpus_db()
    index = DbIndex(db, raw_root=raw_root)
    file_names = se.load_file_names(db)
    cards = se.load_cards(db)
    now = se.manila_now(args.today)
    ledger = bb.load_spend_ledger().SpendLedger(
        REPO_ROOT / "out" / "spend_ledger.csv",
        tag=f"haiku-web-{args.set}",
        backend="openrouter",
        model=args.model,
    )
    request, web, stats = make_requests(args.max_usd, ledger, args.model, args.today, bb, se)
    counter = bc.RequestCounter(request)
    qwen_key = bc.read_key()

    async def context_fn(q: str) -> list[dict[str, Any]]:
        raw_ctx = await asyncio.to_thread(index.doc_context, str(q)[: bc.DOCS_QUERY_MAX_CHARS])
        return passages_with_meta(raw_ctx)

    lane_ask = bc.make_lane_ask(
        "wholedoc",
        bench=bench,
        index=index,
        context_fn=context_fn,
        request=counter,
        web_fn=web,
        file_names=file_names,
        cards=cards,
        now=now,
    )

    class RealWebServer(bc.ComboServer):
        async def lookup(self, name: str, a: Any) -> Any:
            if name == "web_answer":
                query = str((a or {}).get("query") or "")
                self.web_queries.append(query)
                return await web(query)
            return None

    rows: list[dict[str, Any]] = []
    stopped = None
    try:
        for i, spec in enumerate(specs, 1):
            server = RealWebServer(request=counter, lane_ask=lane_ask, now=now, web_text=None)
            spoken_bits: list[str] = []

            async def on_text(text: str, bits: list[str] = spoken_bits) -> None:
                bits.append(str(text))

            t0 = time.perf_counter()
            try:
                result = await compound.answer(
                    server, spec["question"], 0.0, f"hw-{spec['id']}", on_text
                )
            except CapReached as exc:
                stopped = str(exc)
                break
            secs = round(time.perf_counter() - t0, 2)
            spoken = result.get("text") if result is not None else server.spoken_text
            if result is None and not spoken:
                # not a compound turn: ask the lane directly (what the router would do)
                try:
                    doc = await lane_ask(spec["question"])
                    spoken = getattr(doc, "spoken", None)
                except CapReached as exc:
                    stopped = str(exc)
                    break
            rec = {
                "id": spec["id"],
                "stratum": spec["stratum"],
                "question": spec["question"],
                "gold": spec["gold"],
                "compound": result is not None,
                "compound_kind": (result or {}).get("compound_kind"),
                "web_queries": server.web_queries,
                "spoken": spoken,
                "seconds": secs,
            }
            rec.update(await judge(se, args.base_url, args.qwen_model, qwen_key, rec))
            rows.append(rec)
            print(
                f"  [{i}/{len(specs)}] {rec['id']} {rec['stratum']:<11} {rec['verdict']:<7} "
                f"compound={rec['compound']} web_q={len(rec['web_queries'])} {secs}s",
                file=sys.stderr,
            )
    finally:
        index.close()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"haiku-web-{args.set}.json"
    tally: dict[str, int] = {}
    for r in rows:
        tally[r["verdict"]] = tally.get(r["verdict"], 0) + 1
    summary = {
        "model": args.model,
        "set": args.set,
        "rows": len(rows),
        "of": len(specs),
        "verdicts": tally,
        "calls": stats["calls"],
        "web_calls": stats["web_calls"],
        "est_usd_ledger": round(ledger.total_usd() - stats["start_usd"], 4),
        "est_usd_web": round(stats["web_usd_x1000"] / 1000, 3),
        "stopped": stopped,
        "per_row": rows,
    }
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_row"}, indent=2))
    print(f"wrote {out}")
    return 0


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="bench_haiku_web", description=__doc__.split("\n")[0])
    ap.add_argument("--set", choices=("dev", "stand-in"), default="dev")
    ap.add_argument("--model", default="anthropic/claude-haiku-5.5")
    ap.add_argument("--max-usd", type=float, required=True, help="hard spend cap (no default)")
    ap.add_argument("--rows", default=None, help="comma-separated row ids to run")
    ap.add_argument("--today", default="2026-12-02")
    ap.add_argument("--base-url", default="http://127.0.0.1:18080/v1")
    ap.add_argument("--qwen-model", default="Qwen/Qwen3.8-27B")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    for d in (str(REPO_ROOT / "src"), str(REPO_ROOT / "pipeline" / "src")):
        if d not in sys.path:
            sys.path.insert(0, d)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
