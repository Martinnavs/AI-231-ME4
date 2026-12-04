"""Deep-research probe: ONE open question answered from the user's local files AND the web.

The ME4 pieces, composed outside the voice turn (a probe of the report-writing ability, not
a gate row):

  1. plan      Gemini (JSON) splits the question into LOCAL lookups (files) and WEB lookups.
  2. local     each local lookup runs through DbIndex.doc_context (the wholedoc lane's own
               retrieval: whole small files / per-file page windows), so the report is
               grounded in the same text the reader sees.
  3. web       each web lookup runs through gemini_grounding.ask(research=True): Gemini with
               Google Search grounding, returning text and the pages it used.
  4. report    Gemini writes the report: findings tagged [L:<file>] / [W<n>], a comparison
               table, a ranked recommendation, trade-offs, risks, what to verify next.

Everything the evaluator needs lands in <out>/: plan.json, local_context.json, web.json,
report.md, trace.json (calls, tokens, seconds, spend). Spend is capped by the SpendLedger
(`--max-usd` is the ledger-total cap like ci_gate: ledger + the budget you approve); without
`--yes` nothing is sent. The key is read by gemini_grounding.load_key and never printed.

  PYTHONPATH=src:pipeline/src pipeline/.venv/bin/python scripts/deep_research_probe.py \
      --db out/gate-full-off/corpus.db --corpus out/gate-full-off/corpus \
      --out docs/research/deep-research-probe --max-usd <ledger+0.30> --yes
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO / "src", REPO / "pipeline" / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from voice_agent.mcp_servers import gemini_grounding as g  # noqa: E402

DEFAULT_QUESTION = (
    "I'm advising a small program that wants to pilot a digital-health service for under-five "
    "care in one country first. Using the country data I have on hand (population, GDP, life "
    "expectancy, under-five mortality, internet use, adult literacy, CO2 per person) compare "
    "Kenya, Pakistan, India and Brazil for 2022, and add what current web sources say about "
    "each country's recent child-immunization coverage and any recent national digital-health "
    "programme or policy. Then give me a report with a ranked recommendation of where to pilot "
    "first, the trade-offs, the main risks, and what I should verify next."
)
MAX_LOCAL_QUERIES = 9
MAX_WEB_QUERIES = 5
LOCAL_CHARS_CAP = 90_000  # total local text handed to the report call

PLAN_SYSTEM = (
    "You plan research over TWO evidence sources: the user's own files (tables of country "
    "indicators, notes, articles) and the live web. Split the question into small lookups. "
    "local_queries: ONE query per indicator or topic (not per country): name the indicator "
    "and every country asked about, for example 'life expectancy at birth 2022 Kenya "
    "Pakistan India Brazil'; each query is answered by the single best-matching file, so a "
    "query that mixes several indicators finds none. web_queries: self-contained questions "
    "for a web search about what the files cannot know (recent coverage figures, "
    "programmes, policies), each naming the country "
    "and the year range. At most {nl} local and {nw} web queries. JSON only."
)
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "local_queries": {"type": "array", "items": {"type": "string"}},
        "web_queries": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["local_queries", "web_queries"],
}
REPORT_SYSTEM = (
    "You write a decision report for a program adviser. Today is {today}. Use ONLY the two "
    "evidence blocks you are given: LOCAL (passages from the user's own files, each with its "
    "file name) and WEB (answers from live web search, each with numbered sources). Never "
    "use outside knowledge for a figure; if a figure is missing from both blocks, say it is "
    "missing. Tag every factual sentence with its evidence: [L:<file name>] for a local "
    "passage, [W<n>] for web item n. Do not tag your own judgement. Structure: (1) Answer in "
    "three sentences. (2) Evidence table: one row per country with the 2022 local figures "
    "(state the unit and the file each came from) and the web findings. (3) Ranked "
    "recommendation: first, second, third, fourth, each with the specific reasons tied to the "
    "evidence. (4) Trade-offs. (5) Main risks and data caveats, including any conflict "
    "between a local figure and a web figure. (6) What to verify next, as a short numbered "
    "list. (7) Source list: local files, then web URLs. Plain markdown; no filler."
)


def _gen_url() -> str:
    return g.GEMINI_URL


async def _generate(
    http: httpx.AsyncClient,
    key: str,
    system: str,
    user: str,
    *,
    schema: dict[str, Any] | None = None,
    max_tokens: int = 6000,
) -> tuple[str, int, int]:
    gen: dict[str, Any] = {
        "maxOutputTokens": max_tokens,
        "thinkingConfig": {"thinkingLevel": "low"},
    }
    if schema is not None:
        gen["responseMimeType"] = "application/json"
        gen["responseSchema"] = schema
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"parts": [{"text": user}]}],
        "generationConfig": gen,
    }
    resp = await http.post(_gen_url(), json=body, headers={"x-goog-api-key": key})
    resp.raise_for_status()
    data = resp.json()
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    usage = data.get("usageMetadata") or {}
    return (
        text,
        int(usage.get("promptTokenCount") or 0),
        int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0),
    )


def _local_context(index: Any, queries: list[str]) -> list[dict[str, Any]]:
    """Per query, the wholedoc lane's retrieval (file windows), deduped by (file, passage id)."""
    from voice_pipeline.doc_answer import passages_with_meta

    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    total = 0
    for q in queries:
        raw = index.doc_context(f"{q[:1900]} csv", whole_max_chars=60_000)
        for p in passages_with_meta(raw):
            key = (str(p.get("source") or ""), str(p.get("id") or ""))
            if key in seen:
                continue
            text = str(p.get("text") or "")
            if total + len(text) > LOCAL_CHARS_CAP:
                continue
            seen.add(key)
            total += len(text)
            out.append(
                {
                    "query": q,
                    "source": key[0],
                    "id": key[1],
                    "page": p.get("page"),
                    "text": text,
                }
            )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--question", default=DEFAULT_QUESTION)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-usd", type=float, required=True, help="ledger-total cap")
    parser.add_argument("--ledger", type=Path, default=REPO / "out" / "spend_ledger.csv")
    parser.add_argument("--yes", action="store_true", help="send the requests (else dry run)")
    args = parser.parse_args(argv)

    import importlib.util

    spec = importlib.util.spec_from_file_location("spend_ledger", REPO / "scripts/spend_ledger.py")
    assert spec and spec.loader
    sl = importlib.util.module_from_spec(spec)
    sys.modules["spend_ledger"] = sl
    spec.loader.exec_module(sl)
    ledger = sl.SpendLedger(
        args.ledger, tag="deep-research-probe", backend="gemini", model="gemini"
    )
    est = sl.estimate_usd(120_000, 6_000) + 5 * sl.estimate_usd(2_000, 1_500)
    print(
        f"deep-research probe: ~${est:.3f} estimated | cap = ${args.max_usd:.3f} "
        f"(ledger now ${ledger.total_usd():.4f}, remaining ${ledger.remaining(args.max_usd):.4f})"
    )
    if not args.yes:
        print("nothing sent (add --yes)")
        return 0

    key = g.load_key()
    if not key:
        print("no Gemini key found")
        return 1
    from voice_agent.rag.dbindex import DbIndex

    index = DbIndex(args.db, raw_root=args.corpus)
    args.out.mkdir(parents=True, exist_ok=True)
    today = f"{datetime.now(ZoneInfo(g.TIMEZONE)):%A, %B %-d, %Y}"
    trace: dict[str, Any] = {"question": args.question, "today": today, "calls": []}

    def record(name: str, p_tok: int, o_tok: int, seconds: float) -> None:
        if not ledger.fits(p_tok, args.max_usd):
            raise SystemExit(f"spend cap reached before {name}")
        ledger.record(p_tok, o_tok)
        trace["calls"].append(
            {"name": name, "tokens_in": p_tok, "tokens_out": o_tok, "seconds": round(seconds, 2)}
        )

    async def go() -> None:
        async with httpx.AsyncClient(timeout=120) as http:
            t0 = time.perf_counter()
            if not ledger.fits(1500, args.max_usd):
                raise SystemExit("spend cap reached before the plan")
            plan_text, pi, po = await _generate(
                http,
                key,
                PLAN_SYSTEM.format(nl=MAX_LOCAL_QUERIES, nw=MAX_WEB_QUERIES),
                args.question,
                schema=PLAN_SCHEMA,
                max_tokens=1500,
            )
            record("plan", pi, po, time.perf_counter() - t0)
            plan = json.loads(plan_text)
            plan["local_queries"] = [str(x) for x in plan["local_queries"]][:MAX_LOCAL_QUERIES]
            plan["web_queries"] = [str(x) for x in plan["web_queries"]][:MAX_WEB_QUERIES]
            (args.out / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False))

            local = _local_context(index, plan["local_queries"])
            (args.out / "local_context.json").write_text(
                json.dumps(local, indent=2, ensure_ascii=False)
            )

            web: list[dict[str, Any]] = []
            for n, wq in enumerate(plan["web_queries"], start=1):
                t1 = time.perf_counter()
                if not ledger.fits(1500, args.max_usd):
                    raise SystemExit("spend cap reached before a web lookup")
                got = await g.ask(http, wq, key, research=True)
                secs = time.perf_counter() - t1
                tok = int(got.tokens or 0) if got else 0
                record(f"web-{n}", int(tok * 0.8), int(tok * 0.2), secs)
                web.append(
                    {
                        "n": n,
                        "query": wq,
                        "answer": got.text if got else "",
                        "searches": got.searches if got else 0,
                        "sources": [list(s) for s in (got.sources if got else [])],
                    }
                )
            (args.out / "web.json").write_text(json.dumps(web, indent=2, ensure_ascii=False))

            local_block = "\n\n".join(
                f"### {p['source']}"
                + (f" (page {p['page']})" if p.get("page") else "")
                + f"\n{p['text']}"
                for p in local
            )
            web_block = "\n\n".join(
                f"### W{w['n']}: {w['query']}\n{w['answer']}\nSources: "
                + "; ".join(f"{t} <{u}>" for t, u in w["sources"])
                for w in web
            )
            user = (
                f"QUESTION:\n{args.question}\n\nLOCAL evidence:\n{local_block}\n\n"
                f"WEB evidence:\n{web_block}"
            )
            t2 = time.perf_counter()
            if not ledger.fits(len(user) // 3, args.max_usd):
                raise SystemExit("spend cap reached before the report")
            report, ri, ro = await _generate(
                http, key, REPORT_SYSTEM.format(today=today), user, max_tokens=7000
            )
            record("report", ri, ro, time.perf_counter() - t2)
            (args.out / "report.md").write_text(report)

    asyncio.run(go())
    trace["spend_usd"] = round(ledger.total_usd(), 4)
    trace["total_seconds"] = round(sum(c["seconds"] for c in trace["calls"]), 1)
    (args.out / "trace.json").write_text(json.dumps(trace, indent=2, ensure_ascii=False))
    print(
        f"done: {args.out}/report.md | calls {len(trace['calls'])} | "
        f"ledger ${ledger.total_usd():.4f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
