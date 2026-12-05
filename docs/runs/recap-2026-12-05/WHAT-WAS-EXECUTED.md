# What was executed — RECAP evidence pack (2026-12-05)

Everything behind the RECAP fix tickets **460–464** (see `docs/tickets/README-recap-fixes.md`).
This folder is the *evidence*: the run logs, the judge logs, and a per-row trace extract so the
next agent can confirm the failure without re-running (and with the raw data if they do).

Read first, in order:
1. `docs/research/HARD-QUESTIONS-AND-RECAP-EXTERNAL-2026-12-05.md` — the diagnosis (self-contained).
2. `docs/tickets/460-*.md` … `464-*.md` — the fix queue.
3. this folder — the runs that produced the numbers.

---

## 1. Environments

| what | where |
|---|---|
| repo (root) venv — runs `scripts/ci_gate.py`, root tests, the judge | `<repo>/.venv/bin/python` (a.k.a. the `*-w250/.venv`) |
| pipeline venv — `pipeline/` tests **and the docweb tests** (they skip in any other venv) | `<repo>/pipeline/.venv/bin/python` |
| run ruff | the `AI-231-ME4-qwen/.venv` ruff (or pipeline venv) |

The gate is run **from the repo root**; `voice_pipeline` is resolved from `PYTHONPATH=<repo>/pipeline/src:<repo>/src`
(or the venv's editable install rooted at the run's CWD).

## 2. Corpus

- **Source:** `me4.zip` (788 KB) — **not in git**; on the build box at
  `/home/anthony.martin.navarez/me4-sources/me4.zip`. Copy it separately.
- **Insight corpus** (the one all runs used): `me4.zip` ingested with
  `VOICE_AGENT_RAG_SHEET_SQL=1 VOICE_AGENT_RAG_INSIGHTS=1` (the insight cards are built at
  ingest). With the fix on this branch the ingest now also writes the `files` row for
  `insights/corpus-insights.md` (previously missing — see §5).
- The exact ingest invocation: `--stage parse --corpus-src <dir with the 6 me4 files>
  --golden eval/golden` (note: the gate's parse stage demands `parse_expectations.json` in
  the golden dir; `eval/golden` has it, the me4 golden dirs do not).

## 3. The runs (what produced the numbers)

All four are the **same protocol**: every effective flag + `CI_GATE_HARD_MODE=1` + the web
seam, on the insight corpus, `$1.00` cap per set, `--tier all`, judged afterwards.

```
FLAGS = DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,
        DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,
        DOC_QUOTE_NORM=1,DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1,DOC_EXPORT=1,
        DOC_HARD_RECAP=1,DOC_ZERO_EVIDENCE=1,DOC_DOCWEB=1,DOC_TRUSTED_SOURCES=1
ENV   = DOC_TRUSTED_SOURCES=1 CI_GATE_HARD_MODE=1 CI_GATE_TODAY=2026-12-04 CI_GATE_BUDGET_S=600
```

**(a) DeepSeek v4.1 flash — `out/sf-a` (me4zip_hard), `out/sf-b` (me4zip_sealed_hard)**
```
.venv/bin/python scripts/ci_gate.py --stage questions --reuse-corpus --out out/sf-a \
  --answerer openrouter --or-model deepseek/deepseek-v4.1-flash --or-effort medium \
  --max-usd 1.00 --ledger out/spend_ledger_sf_a.csv --tier all \
  --golden eval/me4zip_hard --flags "$FLAGS"
# and the same for out/sf-b / eval/me4zip_sealed_hard / spend_ledger_sf_b.csv
```

**(b) GLM 5.3 flash pinned to Cohere — `out/glm-a` (me4zip_hard), `out/glm-b` (me4zip_sealed_hard)**
```
CI_GATE_OR_PROVIDER=Cohere CI_GATE_WEB_OR_MODEL=z-ai/glm-5.3-flash CI_GATE_WEB_OR_PROVIDER=Cohere \
CI_GATE_WEB_MAX_CALLS=14 \
.venv/bin/python scripts/ci_gate.py --stage questions --reuse-corpus --out out/glm-a \
  --answerer openrouter --or-model z-ai/glm-5.3-flash --or-effort medium \
  --max-usd 1.00 --ledger out/spend_ledger_glm_a.csv --tier all \
  --golden eval/me4zip_hard --flags "$FLAGS"
# and the same for out/glm-b / eval/me4zip_sealed_hard / spend_ledger_glm_b.csv
```
`CI_GATE_OR_PROVIDER` is the provider pin added on this branch (`allow_fallbacks: false`).

**Judge (all four), from the repo root, with the repo venv's python:**
```
JUDGE_BACKEND=openrouter python3 scripts/qwen_rubric_judge.py <scratch>/j_out.json out/<run>:eval/<golden>
```
(e.g. `out/glm-b:eval/me4zip_sealed_hard`). Output lands in `judge-*.log` here.

## 4. The numbers

`me4zip_hard` (spoken / +sections), the 10 rows the judge scored on both models:

| row | GLM 5.3 flash | DeepSeek v4.1 flash |
|---|---|---|
| hrd-001 | 0/6 · 0/6 | 0/6 · 0/6 |
| hrd-002 | 3/6 · 3/6 | 4/6 · 4/6 |
| hrd-003 | 5/6 · 5/6 | 0/6 · 0/6 |
| hrd-004 | 0/6 · 0/6 | 0/6 · 0/6 |
| hrd-005 | 3/6 · 3/6 | 4/6 · 4/6 |
| hrd-009 | 3/4 · 2/4 | 1/4 · 1/4 |
| hrd-010 | 2/4 · 3/4 | 1/4 · 1/4 |
| hrd-011 | 3/3 · 3/3 | 1/3 · 1/3 |
| hrd-013 | 2/6 · 6/6 | 4/6 · 6/6 |
| hrd-014 | 0/7 · 0/7 | 0/7 · 0/7 |
| **total** | **21/54 · 25/54** | **15/54 · 17/54** |

`me4zip_sealed_hard` (6 rows): GLM spoken 2/52, sections 15/52; DeepSeek spoken 2/52, sections 11/52.
Spend: GLM **$0.43** (44 + 7 calls); DeepSeek ≈ $0.67 (two ledgers, see the sf run notes).

## 5. The RECAP failure, in the data

`recap-traces.json` holds, per row, `verdict`, `stop_reason`, `sql_queries`, the RECAP
`contracts` (id/status/calls/evidence_kind), `rejected_answers`, `evidence_calls`, and the
spoken answer. The signature to look at — `hrd-006` (DeepSeek, `out/sf-a`):

```
sql_queries      : ["SELECT category, sku_count FROM ...__categories WHERE category = 'Beverages'"]  # CORRECT, ran
contract C1      : status="open", calls=[], evidence_kind=""
rejected_answers : 2
stop_reason      : "step_budget"
spoken           : "Here is what your files show: row_count: 1. I could not confirm: C1 (...)"
```

`calls == []` = the model never cited a call number → `recap.confirm()` could not fire →
the contract stayed `open` → the answer was rejected until the budget ran out → the partial
was spoken with `row_count: N` instead of the value. That is tickets **460** (confirmation
without citation) and **461** (value-bearing evidence). Same signature on `hrd-009`
(row_count 14), `hrd-011` (row_count 1, two contracts), `hrd-014` (row_count 2).

Tickets **462/463**: the `sh-*` rows finish `stop_reason: analysis_verified` with
`contracts: []` (the RECAP never engages — 462), and their spoken score is far below their
sections score (`sh-005` 1/9 spoken vs 8/9 sections — 463).

## 6. Files in this folder

| file | what |
|---|---|
| `WHAT-WAS-EXECUTED.md` | this file |
| `commands.sh` | the exact commands (copy-paste able) |
| `run-sf-a.log`, `run-sf-b.log` | DeepSeek run console tails (PASS + report path) |
| `run-glm-a.log`, `run-glm-b.log` | GLM/Cohere run console tails |
| `judge-j_sf_a.log`, `judge-j_sf_b.log` | DeepSeek judged rubric (spoken / +sections) |
| `judge-j_glm_a.log`, `judge-j_glm_b.log` | GLM judged rubric |
| `recap-traces.json` | per-row RECAP trace extract for all four runs |
| `per-row-summary.md` | one line per row: verdict / stop / rejected / #contracts / spoken head |
| `spend_ledger_glm_a.csv`, `spend_ledger_glm_b.csv` | GLM spend (per-call tokens + est_usd) |

**Not in git** (too large / machine-local): the run directories `out/sf-a`, `out/sf-b`,
`out/glm-a`, `out/glm-b` (each has `questions_run.jsonl` with the full `loop` trace,
`corpus.db`, `report.json`), and the corpora. Ask the owner for the box if you need them.
