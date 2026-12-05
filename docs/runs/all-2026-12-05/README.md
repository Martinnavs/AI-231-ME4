# Experiment run logs — `all-2026-12-05`

Archive of the harness's experiment run logs as of 2026-12-05, on branch
`exp/run-logs-2026-12-05`, for **tracking and investigation**. Nothing here is code
behaviour — it is data produced by `scripts/ci_gate.py` runs.

## What is included

For **every run directory** under `out/` (255 of them, ~4,800 scored rows total), this
folder holds the small, log-like artefacts only:

- `questions_run.jsonl` — **the main artefact**: one JSON object per golden row (see §how to read).
- `report.json`, `report.md` — the gate's per-run report.
- `questions_child_spec.json`, `questions_child_result.json` — the per-run child spec/result.
- `_loose/` — the loose run console logs (`*.log`), spend ledgers (`*.csv`) and web traces
  (`*.webtrace`) that sat at the top of `out/`.
- `MANIFEST.md` — every run directory with its row count.

## What is **excluded** (deliberately)

`corpus.db*`, `corpus/`, `*.fts*`, `*.sheets.db*` and any images — these are the heavy,
machine-local, regenerable parts (the full `out/` is ~14 GB; this pack is 18 MB). To
reproduce a run rather than read its log, use `docs/runs/recap-2026-12-05/commands.sh` and
`me4.zip`.

## How to read `questions_run.jsonl`

One object per row. The fields that matter:

```
id, stratum, tier, verdict        # verdict: right | wrong | abstain (strict, vs gold)
spoken                            # the read-aloud answer (the primary product)
status, reason                    # reader status (answer|none|web|error|timeout)
analysis_verified, analysis_sections, faithfulness_dropped, conflict_notes
loop {                           # present when the tool loop / hard mode ran
  loop_entered, loop_steps, loop_s, stop_reason,   # stop_reason: verified|analysis_verified|
                                                    #   unverified_answer|step_budget|not_eligible|None
  sql_calls, sql_queries, export_calls, export_files, zero_evidence,
  recap { contracts[{id,status,ask,calls,evidence_kind}], assumptions, edges_fired,
          evidence_calls, rejected_answers, forced_recap, fallback_recap, ... }   # hard mode only
}
file, file_matches_gold, score, seconds, tokens_in, tokens_out
```

Quick query (from the repo root):
```
python3 -c "import json,glob;[print(r['id'],r['verdict'],(r.get('loop') or {}).get('stop_reason'),str(r.get('spoken'))[:90])
  for f in sorted(glob.glob('docs/runs/all-2026-12-05/*/questions_run.jsonl')) for r in map(json.loads,open(f))]"
```

## Naming legend (run directory prefixes)

| prefix | meaning |
|---|---|
| `sf-a` / `sf-b` | the whole hard set on DeepSeek v4.1 flash (all flags + hard mode): `me4zip_hard` / `me4zip_sealed_hard` |
| `glm-a` / `glm-b` | the same on GLM 5.3 flash pinned to the Cohere provider |
| `sf1-b` | sealed hard with `DOC_RECAP_RELAX` + `DOC_TRUST_INSIGHTS` |
| `ins*`, `insfix*` | insight-card experiments (corpus built with `VOICE_AGENT_RAG_INSIGHTS=1`); `insfix*` = with the registered `files` row fix |
| `v2-noreg` / `v2-reg` | ship config (V2 on) without / with the registered-insight corpus |
| `docweb` / `docweb2` | `DOC_DOCWEB` doc+web runs |
| `sf0-*` | open-item-0 (insight) trust-flag arms |
| `h6*`, `p416*`, `fix*`, `recipe*`, `v[0-9]-*`, `gate-*`, `all[12]-*` | earlier iterations of the same harness (kept for tracking) |

## The judged headline runs

The DeepSeek and GLM runs above were scored by the OpenRouter Qwen rubric judge; their
judge logs are in `docs/runs/recap-2026-12-05/` together with the exact commands and a
`WHAT-WAS-EXECUTED.md`. See also `docs/HANDOFF-AGENT-PROMPT-2026-12-04-PM.md` §11.
