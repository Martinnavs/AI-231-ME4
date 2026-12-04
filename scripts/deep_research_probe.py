"""Deep-research probe: ONE open question answered from the user's local files AND the web.

The ME4 pieces, composed outside the voice turn (a probe of the report-writing ability, not
a gate row):

  1. plan      Gemini (JSON) splits the question into LOCAL lookups (files) and WEB lookups.
  2. local     each local lookup runs through DbIndex.doc_context (the wholedoc lane's own
               retrieval: whole small files / per-file page windows), so the report is
               grounded in the same text the reader sees.
  3. web       each web lookup runs through gemini_grounding.ask(research=True): Gemini with
               Google Search grounding, returning text and the pages it used.
  4. report    Gemini writes the report: a coverage audit, findings tagged [L:<file>] /
               [W<n>], a comparison table, a ranked recommendation, trade-offs, risks, what
               to verify next (report_v1.md).
  5. verify    code checks (unused web items, numbers matching no evidence) + a model audit
               against the same evidence, then ONE repair call -> report.md (verify.json).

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
import re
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
MAX_WEB_QUERIES = 10
LOCAL_CHARS_CAP = 90_000  # total local text handed to the report call
LOCAL_FILES_PER_QUERY = 3  # ranked files fetched per local query; the first UNSEEN ones are kept
NEW_FILES_PER_QUERY = 2

PLAN_SYSTEM = (
    "You plan research over TWO evidence sources: the user's own files (tables, notes, "
    "articles, reports) and the live web. Split the question into small lookups. "
    "You also get a CATALOG of the user's files (names only). The files are the user's own "
    "data: when a file name suggests it helps, use it even if the question never names that "
    "topic (a question about where to pilot something needs the need, readiness and scale "
    "data the catalog offers). local_queries: ONE query per fact family, written from the "
    "words of the catalog file name that holds it (a file called 'river_flow_levels' is "
    "reached by 'river flow levels') plus EVERY entity (place, person, product, period) the "
    "question names; never mix several unrelated topics in one query, and cover every topic "
    "the question lists. web_queries: ONE query per (entity x topic) for what "
    "the files cannot know (recent figures, status, programmes, policies, news): each names "
    "exactly one entity and one topic, is self-contained, and asks for specific figures or "
    "named items with their dates. Never put several entities in one web query. At most {nl} "
    "local and {nw} web queries. JSON only."
)
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "local_queries": {"type": "array", "items": {"type": "string"}},
        "web_queries": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["local_queries", "web_queries"],
}
WEB_SYSTEM = (
    "You are a research assistant. Today is {today}. Search the web and answer the question "
    "with specific figures: for every figure give the number, its unit written out (million, "
    "billion; a crore is ten million), the year or date it refers to, and the organisation "
    "that published it. Prefer official and primary sources. If sources disagree or a figure "
    "is not available, say so plainly. At most eight sentences, no speculation, no advice."
)
REPORT_SYSTEM = (
    "You write a decision report for a program adviser. Today is {today}. Use ONLY the two "
    "evidence blocks you are given: LOCAL (passages from the user's own files, each with its "
    "file name) and WEB (answers from live web search, each with numbered sources). Never "
    "use outside knowledge for a figure, a name, an agency or a programme; if something "
    "the question asks for is missing from both blocks, say it is missing. Tag every factual "
    "sentence with its evidence: [L:<file name>] for a local passage, [W<n>] for web item n; "
    "write your own judgement as a sentence starting 'Judgement:' without a tag and never "
    "state a risk or trade-off as fact unless an evidence block supports it. Start with a "
    "'## Coverage audit' section: one line per thing the question asked for (every "
    "topic for every entity it names, from the files and from the web) marked FOUND with "
    "its tag or NOT RETRIEVED. Never drop a "
    "WEB item that carries a figure: use it, or say why it is not comparable. Then: (1) "
    "Answer in three sentences. (2) Evidence table: one row per entity with every requested "
    "figure or fact from the files (state the unit and the file; say so when the file has "
    "another year or no value) and the web findings with their dates. (3) Ranked "
    "recommendation of the options the question asks about, each tied to the specific "
    "evidence. (4) "
    "Trade-offs. (5) Main risks and data caveats, including any conflict between a local "
    "figure and a web figure. (6) What to verify next, as a short numbered list. (7) Source "
    "list: local files, then web URLs. Plain markdown; no filler."
)
VERIFY_SYSTEM = (
    "You audit a report against the evidence it was written from. LOCAL and WEB evidence "
    "blocks are the ONLY truth. List every issue: kind 'unsupported' (a factual claim, "
    "figure, name, agency or programme that is in neither block), 'contradicted' (it "
    "conflicts with a block), 'unit_error' (a magnitude or unit differs from the block, for "
    "example million vs crore), 'tag_mismatch' (a [L:..]/[W<n>] tag points to evidence "
    "that does not contain the claim), 'missing_item' (something the question asked for "
    "that the blocks contain but the report omits or marks NOT RETRIEVED although the "
    "evidence has it). For each: the claim (quote it), and the fix in one sentence. "
    "Do not report style. JSON only."
)
VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": [
                            "unsupported",
                            "contradicted",
                            "unit_error",
                            "tag_mismatch",
                            "missing_item",
                        ],
                    },
                    "claim": {"type": "string"},
                    "fix": {"type": "string"},
                },
                "required": ["kind", "claim", "fix"],
            },
        }
    },
    "required": ["issues"],
}
REPAIR_SYSTEM = (
    "You repair a report. You get the report, the evidence blocks it was written from, and "
    "a list of issues found by an audit (some found by code). Rewrite the WHOLE report "
    "fixing every issue: delete or soften an unsupported claim (a softened claim becomes a "
    "'Judgement:' sentence with no tag), correct a figure or unit to the evidence, fix a "
    "wrong tag, and add a missing item from the evidence with its tag. Keep the same "
    "structure, the coverage audit (update it), and the tagging rules. Never add facts that "
    "are not in the evidence blocks. Output only the repaired report."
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


_FORMAT_RANK = ("csv", "md", "txt", "html", "xlsx", "xls", "docx", "pptx", "pdf", "json")


def _format_rank(src: str) -> int:
    ext = src.rsplit(".", 1)[-1].lower() if "." in src else ""
    return _FORMAT_RANK.index(ext) if ext in _FORMAT_RANK else len(_FORMAT_RANK)


def _doc_stem(src: str) -> str:
    return src.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()


def _local_context(index: Any, queries: list[str]) -> list[dict[str, Any]]:
    """Per query, the wholedoc lane's retrieval for the top LOCAL_FILES_PER_QUERY files; the
    first NEW_FILES_PER_QUERY documents not yet seen are kept (an earlier query's file never
    crowds out the next topic's). A document that exists in several formats (same stem:
    csv/xlsx/xls/json, md/html/txt) is kept ONCE, in the most text-friendly format, and a
    twin of an already-kept document is never added again."""
    from voice_pipeline.doc_answer import passages_with_meta

    seen_stems: set[str] = set()
    out: list[dict[str, Any]] = []
    total = 0
    for q in queries:
        raw = index.doc_context(q[:2000], n_files=LOCAL_FILES_PER_QUERY, whole_max_chars=60_000)
        passages = passages_with_meta(raw)
        best: dict[str, str] = {}  # stem -> preferred source within this batch
        for p in passages:
            src = str(p.get("source") or "")
            st = _doc_stem(src)
            if st not in best or _format_rank(src) < _format_rank(best[st]):
                best[st] = src
        added: set[str] = set()
        for p in passages:
            src = str(p.get("source") or "")
            st = _doc_stem(src)
            if best[st] != src or (st in seen_stems and st not in added):
                continue
            if st not in added and len(added) >= NEW_FILES_PER_QUERY:
                continue
            text = str(p.get("text") or "")
            if total + len(text) > LOCAL_CHARS_CAP:
                continue
            added.add(st)
            total += len(text)
            out.append(
                {
                    "query": q,
                    "source": src,
                    "id": str(p.get("id") or ""),
                    "page": p.get("page"),
                    "text": text,
                }
            )
        seen_stems |= added
    return out


async def _web_lookup(
    http: httpx.AsyncClient, key: str, query: str, today: str
) -> tuple[str, list[list[str]], int, int]:
    """One Google-Search-grounded lookup with the research prompt (no voice cap)."""
    body = {
        "systemInstruction": {"parts": [{"text": WEB_SYSTEM.format(today=today)}]},
        "contents": [{"parts": [{"text": query}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"thinkingConfig": {"thinkingLevel": "low"}, "maxOutputTokens": 2500},
    }
    resp = await http.post(_gen_url(), json=body, headers={"x-goog-api-key": key})
    resp.raise_for_status()
    data = resp.json()
    text, searches, _titles, tokens = g.parse(data)
    sources, _lead = g.parse_sources(data)
    return text, [list(x) for x in sources], int(searches or 0), int(tokens or 0)


_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_SCALES = (1.0, 1e3, 1e6, 1e7, 1e9, 1e12)
_SCALE = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12, "crore": 1e7}


def _numbers(text: str) -> list[float]:
    """Numbers in a text, plus the magnitude-scaled value when a scale word follows."""
    out: list[float] = []
    for m in _NUM_RE.finditer(text):
        try:
            v = float(m.group(0).replace(",", ""))
        except ValueError:
            continue
        out.append(v)
        tail = text[m.end() : m.end() + 12].lower().lstrip(" -$")
        for word, mult in _SCALE.items():
            if tail.startswith(word) or tail.startswith(word[0] + " "):
                out.append(v * mult)
    return out


def code_checks(report: str, local: list[dict[str, Any]], web: list[dict[str, Any]]) -> list[dict]:
    """The deterministic half of the verification gate."""
    issues: list[dict] = []
    evidence = " ".join(p["text"] for p in local) + " " + " ".join(w["answer"] for w in web)
    ev_nums = _numbers(evidence)
    cut = report.lower().rfind("source list")
    body = report[:cut] if cut > 0 else report  # a mention in the source list is not a use
    for n in sorted({w["n"] for w in web}):
        if not re.search(rf"\bW{n}\b", body):
            issues.append(
                {
                    "kind": "missing_item",
                    "claim": f"web item W{n} is never used in the report",
                    "fix": f"use W{n}'s findings (query: {web[n - 1]['query']}) or say why not",
                }
            )
    seen: set[float] = set()
    for m in _NUM_RE.finditer(report):
        raw = m.group(0).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        if v in seen or (v < 1000 and "." not in raw) or 1900 <= v <= 2100:
            continue
        seen.add(v)
        cands = [v]
        tail = report[m.end() : m.end() + 12].lower().lstrip(" -$")
        for word, mult in _SCALE.items():
            if tail.startswith(word) or tail.startswith(word[0] + " "):
                cands.append(v * mult)
        # a table header may carry the unit ("Population (millions)"): compare across the
        # usual magnitudes; a real unit error is the model audit's job, not this check's
        if not any(
            abs(c * k - e) <= 0.006 * abs(e) for c in cands for e in ev_nums if e for k in _SCALES
        ):
            issues.append(
                {
                    "kind": "unsupported",
                    "claim": f"the number {m.group(0)} matches no number in the evidence",
                    "fix": "correct it to the evidence value or remove it",
                }
            )
    return issues


def _catalog(db: Path, limit_chars: int = 14_000) -> str:
    """The user's files as a compact name list (one line per document stem, formats merged):
    what a person would know about their own folder, given to the planner so a vague
    question can still reach the data that helps."""
    import sqlite3

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        keys = [
            str(r[0])
            for r in conn.execute("SELECT rel_key FROM files WHERE status = 'ok' ORDER BY rel_key")
        ]
    finally:
        conn.close()
    by_stem: dict[str, set[str]] = {}
    for k in keys:
        parts = k.rsplit("/", 1)
        stem = parts[-1].rsplit(".", 1)[0]
        folder = parts[0].split("/", 1)[0] if len(parts) > 1 else ""
        by_stem.setdefault(stem, set()).add(folder)
    lines = [
        f"{stem} ({', '.join(sorted(f for f in dirs if f))})" for stem, dirs in by_stem.items()
    ]
    text = "\n".join(lines)
    return text[:limit_chars]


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
    est = 3 * sl.estimate_usd(60_000, 6_000) + 10 * sl.estimate_usd(2_000, 1_500)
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
                f"QUESTION:\n{args.question}\n\nCATALOG of the user's files:\n{_catalog(args.db)}",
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

            async def one(n: int, wq: str) -> dict[str, Any]:
                t1 = time.perf_counter()
                text, sources, searches, tok = await _web_lookup(http, key, wq, today)
                record(
                    f"web-{n}",
                    int(tok * 0.8) or 800,
                    int(tok * 0.2) or 200,
                    time.perf_counter() - t1,
                )
                return {
                    "n": n,
                    "query": wq,
                    "answer": text,
                    "searches": searches,
                    "sources": sources,
                }

            if not ledger.fits(1500 * len(plan["web_queries"]), args.max_usd):
                raise SystemExit("spend cap reached before the web lookups")
            web = list(
                await asyncio.gather(*(one(n, wq) for n, wq in enumerate(plan["web_queries"], 1)))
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
            (args.out / "report_v1.md").write_text(report)

            # the verification gate: code checks + a model audit against the same evidence,
            # then ONE targeted repair call (the report the judge sees is the repaired one)
            issues = code_checks(report, local, web)
            t3 = time.perf_counter()
            vuser = f"{user}\n\nREPORT:\n{report}"
            if not ledger.fits(len(vuser) // 3, args.max_usd):
                raise SystemExit("spend cap reached before the audit")
            vtext, vi, vo = await _generate(
                http, key, VERIFY_SYSTEM, vuser, schema=VERIFY_SCHEMA, max_tokens=3000
            )
            record("verify", vi, vo, time.perf_counter() - t3)
            try:
                model_issues = json.loads(vtext).get("issues", [])
            except (json.JSONDecodeError, AttributeError):
                model_issues = []
            all_issues = issues + [i for i in model_issues if isinstance(i, dict)]
            (args.out / "verify.json").write_text(
                json.dumps(
                    {"code_issues": issues, "model_issues": model_issues},
                    indent=2,
                    ensure_ascii=False,
                )
            )
            if all_issues:
                t4 = time.perf_counter()
                ruser = f"{user}\n\nREPORT:\n{report}\n\nISSUES:\n" + "\n".join(
                    f"- [{i.get('kind')}] {i.get('claim')} -> {i.get('fix')}" for i in all_issues
                )
                if not ledger.fits(len(ruser) // 3, args.max_usd):
                    raise SystemExit("spend cap reached before the repair")
                report, rpi, rpo = await _generate(http, key, REPAIR_SYSTEM, ruser, max_tokens=7000)
                record("repair", rpi, rpo, time.perf_counter() - t4)
            trace["issues_found"] = len(all_issues)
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
