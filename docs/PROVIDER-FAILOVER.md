# Provider failover (Gemini -> OpenRouter)

On 2026-12-02 the Gemini key returned HTTP 402 (credits depleted) and the whole system
answered nothing: the agent brain, the document lane and the web answer all call Gemini
(`gemini-3.1-flash-lite`) and there was no quota or provider failover. Ticket 350 adds
failover to OpenRouter with the **same model** (`google/gemini-3.1-flash-lite`) for the
lanes that can be wrapped in a few lines. Everything is off-able with one flag, and when
Gemini is healthy the behaviour is byte-identical to before (same prompts, same structured
output, same call count, zero OpenRouter traffic).

## What fails over

| Lane | Where | Fallback |
| --- | --- | --- |
| Doc lane (JSON) | `pipeline/src/voice_pipeline/ask_documents.py` `gemini_json_request` — covers `read_documents`, the sufficiency verdict and the compound split (they all share this request) | one OpenRouter chat-completions call, same model, `response_format` json_object, tolerant JSON parse |
| Doc answer (text) | `pipeline/src/voice_pipeline/doc_answer.py` `gemini_request` | one OpenRouter call, no `response_format`, reply untouched |
| Web answer | `src/voice_agent/mcp_servers/gemini_grounding.py` `ask` via `tavily_search.py` `grounded` | one OpenRouter call with the `web` plugin, same model; if that also fails, the existing fall-back stands (Tavily, then Wikipedia) |

Both implementations live in:

- `pipeline/src/voice_pipeline/provider_failover.py` — the shared wrapper for the
  one-shot doc-lane requests (`wrap`), the error classifier, the cool-down state, the
  OpenRouter call, and the optional spend ledger.
- `src/voice_agent/mcp_servers/gemini_grounding.py` — the web path (`ask_openrouter`,
  `is_provider_error`, `parse_openrouter`). The MCP web server runs in its own venv without
  `voice_pipeline` on the path, so the flags and key convention are re-read there instead
  of importing the shared module; both read the same environment and the same key file.

What does **not** fail over: the agent brain (Pipecat `GoogleLLMService`, see below).

## When a request switches

A Gemini failure fails over only when it is a provider outage, never when it is the
caller's own error:

- **fail over**: HTTP 402, 429 (after any existing retry), 5xx, a quota/billing refusal
  (message match: quota / billing / resource exhausted / credit / payment / insufficient /
  unpaid), transport timeouts and connection errors (httpx and aiohttp).
- **do NOT fail over**: 400 bad request, an undecodable reply, anything else. Failing over
  on a prompt/schema bug would only pay for a second guaranteed failure.

A failed Gemini call runs **exactly one** OpenRouter call with the same model and the same
system + user content (no rewording). A JSON reply is parsed tolerantly (the first JSON
value in the text, from `scripts/bench_mmlongdoc_wholedoc.py`'s `loads_first`) and
re-serialized, because OpenRouter may not enforce the schema. When both providers fail, the
last error is re-raised and the lane's existing error handling stands; one attempt per
provider keeps the total bounded by the lane's own time budget (`wait_for`).

## The cool-down

Once a lane fails over, it **sticks** to OpenRouter for a cool-down (default 5 minutes) so
every following turn does not pay the failing Gemini call first. One log line marks the
switch (`provider failover: gemini -> openrouter (cooldown 300s; ClientError)`) and one
marks the switch back (`provider failover: ... switched back to gemini`) when the cool-down
is over and Gemini answers again. The web path prints the same two lines to stderr.

## Flags (environment, read per call)

| Flag | Default | Meaning |
| --- | --- | --- |
| `PROVIDER_FAILOVER` | on | `0/false/off/no` disables failover entirely: request builders return the bare Gemini request and no OpenRouter call can ever be made |
| `PROVIDER_FAILOVER_ORDER` | `gemini,openrouter` | provider order; a request tries them in order, at most once each |
| `PROVIDER_FAILOVER_COOLDOWN_S` | `300` | stick-to-fallback seconds after a failover |
| `PROVIDER_FAILOVER_LEDGER` | the repo's `out/spend_ledger.csv` when that file exists, else off | CSV spend ledger for OpenRouter calls, in the `scripts/spend_ledger.py` format; `none` turns it off. Production never requires it: a missing or unwritable file is skipped silently |
| `FORCE_GEMINI_FAIL` | off | `1/true/on` forces the Gemini call to fail with a synthetic 402 **before any network call** — the live failover test with a healthy Gemini key |
| `OPENROUTER_KEY_FILE` | `~/.secrets/openrouter/api-key.txt` | where the OpenRouter key is read (lazily, only when a request actually fails over; never printed or logged) |

The Gemini key is read as before (`GEMINI_API_KEY` or `~/.secrets/google-ai-studio/api-key.txt`).

## Spend

Every OpenRouter call logs its token usage at INFO (`provider failover call: provider=
openrouter model=... prompt_tokens=... completion_tokens=... cost=...`) and, when a ledger
is active, appends one CSV line in the benchmark scripts' format (timestamp, tag,
`openrouter`, model, prompt/output tokens, est_usd — OpenRouter's reported cost when the
usage carries one, else the scripts' UNVERIFIED Flash-Lite-class estimate). The doc-lane
lines are tagged `doc-lane` / `doc-answer`.

Web provenance: every row in the web ledger (`~/.local/state/voice_agent/
web_answer_ledger.jsonl`) now carries a `provider` field. Non-Google web searches are
logged with their tokens but **do not count against the Google monthly search cap**
(4500) — they are not billed to Google. The answer's `Grounded` shape is unchanged
(`provider` is the new field, default `"gemini"`).

## The agent brain: no failover (verdict)

The brain (`pipeline/src/voice_pipeline/agent.py`) is a long-lived Pipecat pipeline around
one `GoogleLLMService` with native Gemini function calling: the LLM service is embedded in
the pipeline and its `LLMContextAggregatorPair` at startup, streaming frames, tool calls,
cancellation and context all run through it. Failing it over is **not a small, safe
change** and was not implemented:

1. It needs a second LLM service (Pipecat `OpenAILLMService` pointed at OpenRouter) plus a
   pipeline rebuild or a hot service swap on the 402 — the turn machinery, not a request
   wrapper.
2. OpenRouter's tool-calling compatibility for `google/gemini-3.1-flash-lite` (streaming
   tool-call format, parallel calls, the `reasoning` interaction) is unverified; the
   one-shot lanes need none of that.
3. `GoogleLLMService`'s `retry_on_timeout=True` covers connectivity stalls only, not a
   billing 402, so today a 402 ends the brain's turn with a failure sentence.

What that means in an outage: turns answered without the brain still work — the fast path
(time/date and common home commands), the no-router docs-first turns, and any lane call the
server reaches directly. The lanes that answer real questions (documents, web) now fail
over. The turns that still need the brain are the tool-orchestration turns (weather,
nearby/nearest, delegate, multi-step reasoning, and routing a web lookup the brain has not
already cached). If brain failover is wanted later, the shape is: build both services at
startup, detect the first 402 from the pipeline's error frame, rebuild the pipeline on the
OpenRouter service for the cool-down, and verify the tool-calling round trip first with a
fake transport.

## How to test

Offline (no network, no keys) — the suites that pin the behaviour:

```
cd <worktree>
PYTHONPATH=pipeline/src pipeline/.venv/bin/python -m pytest pipeline/tests/test_provider_failover_350.py -q -p no:cacheprovider
.venv/bin/python -m pytest tests/mcp_servers/test_openrouter_web_350.py -q -p no:cacheprovider
```

They cover: 402/429/5xx/timeout/connect fail over; 400 does not; both-down is the lane's
existing error result, bounded by the lane's time budget; the cool-down sticks and resets
with both log lines; flag off = the bare request unchanged and zero OpenRouter calls;
missing key = clean error, no crash; lazy key read; JSON tolerance; the web path (same
result shape, provenance row, the Google cap untouched, Tavily fall-back when both are
down); and the real request builders wiring (via `FORCE_GEMINI_FAIL`).

Live (the orchestrator's one test, with the owner's permission): `FORCE_GEMINI_FAIL=1`
replaces the Gemini call with a synthetic 402 before any network call, so the failover
path runs against the real OpenRouter key with Gemini untouched.

Doc lane (one OpenRouter call, sub-cent):

```
cd <worktree>
PYTHONPATH=pipeline/src FORCE_GEMINI_FAIL=1 PROVIDER_FAILOVER_LEDGER=none \
  pipeline/.venv/bin/python - <<'EOF'
import asyncio
from voice_pipeline.doc_answer import SYSTEM, gemini_request

async def main():
    req = await gemini_request()  # the production builder, failover-wrapped
    out = await req(SYSTEM, "Reply with the line 'ANSWER: <number>' and then 'QUOTE: the answer'. What is 6*7?")
    print("FAILOVER LIVE ANSWER:", out[:200])

asyncio.run(main())
EOF
```

A healthy run prints an OpenRouter reply (the Gemini key is never used). Web lane (one
OpenRouter call with the `web` plugin):

```
cd <worktree>
PYTHONPATH=src .venv/bin/python - <<'EOF'
import asyncio, httpx
from voice_agent.mcp_servers import gemini_grounding as gg

async def main():
    key = gg.load_openrouter_key()
    print("openrouter key present:", bool(key))
    async with httpx.AsyncClient(timeout=30) as http:
        g = await gg.ask_openrouter(http, "Who is the mayor of Cebu City?", key)
        print("PROVIDER:", g.provider, "| SEARCHES:", g.searches, "| TOKENS:", g.tokens)
        print("TEXT:", g.text[:300])
        for t, u in g.sources[:3]:
            print("SOURCE:", t, u)

asyncio.run(main())
EOF
```
