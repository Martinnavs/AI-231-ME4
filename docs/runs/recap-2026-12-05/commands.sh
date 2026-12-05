#!/usr/bin/env bash
# Exact commands behind the RECAP evidence pack (docs/runs/recap-2026-12-05).
# Run from the repo root. me4.zip is NOT in git (see WHAT-WAS-EXECUTED.md §2).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"; cd "$REPO"
O="$REPO/out"                      # run dirs land here (out/ is a symlink on the build box)
PY="$REPO/.venv/bin/python"        # repo venv

FLAGS="DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1,\
DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1,DOC_READER_RETRY=1,DOC_INTENT_COMPARE=1,DOC_QUOTE_NORM=1,\
DOC_LOOP_SQL_DEDUP=1,DOC_ANALYZE_V2=1,DOC_CONFLICT=1,DOC_EXPORT=1,DOC_HARD_RECAP=1,\
DOC_ZERO_EVIDENCE=1,DOC_DOCWEB=1,DOC_TRUSTED_SOURCES=1"

# --- corpus (once): ingest me4 with insight cards; needs VOICE_AGENT_RAG_INSIGHTS=1 ---
# VOICE_AGENT_RAG_SHEET_SQL=1 VOICE_AGENT_RAG_INSIGHTS=1 \
#   $PY scripts/ci_gate.py --stage parse --corpus-src <dir with the 6 me4 files> \
#   --out "$O/ins1" --golden eval/golden --flags "$FLAGS"

# --- DeepSeek v4.1 flash ---
export DOC_TRUSTED_SOURCES=1 CI_GATE_HARD_MODE=1 CI_GATE_TODAY=2026-12-04 CI_GATE_BUDGET_S=600
$PY scripts/ci_gate.py --stage questions --reuse-corpus --out "$O/sf-a" \
  --answerer openrouter --or-model deepseek/deepseek-v4.1-flash --or-effort medium \
  --max-usd 1.00 --ledger "$O/spend_ledger_sf_a.csv" --tier all --golden eval/me4zip_hard --flags "$FLAGS"
$PY scripts/ci_gate.py --stage questions --reuse-corpus --out "$O/sf-b" \
  --answerer openrouter --or-model deepseek/deepseek-v4.1-flash --or-effort medium \
  --max-usd 1.00 --ledger "$O/spend_ledger_sf_b.csv" --tier all --golden eval/me4zip_sealed_hard --flags "$FLAGS"

# --- GLM 5.3 flash pinned to the Cohere provider ---
export CI_GATE_OR_PROVIDER=Cohere CI_GATE_WEB_OR_MODEL=z-ai/glm-5.3-flash \
       CI_GATE_WEB_OR_PROVIDER=Cohere CI_GATE_WEB_MAX_CALLS=14
$PY scripts/ci_gate.py --stage questions --reuse-corpus --out "$O/glm-a" \
  --answerer openrouter --or-model z-ai/glm-5.3-flash --or-effort medium \
  --max-usd 1.00 --ledger "$O/spend_ledger_glm_a.csv" --tier all --golden eval/me4zip_hard --flags "$FLAGS"
$PY scripts/ci_gate.py --stage questions --reuse-corpus --out "$O/glm-b" \
  --answerer openrouter --or-model z-ai/glm-5.3-flash --or-effort medium \
  --max-usd 1.00 --ledger "$O/spend_ledger_glm_b.csv" --tier all --golden eval/me4zip_sealed_hard --flags "$FLAGS"

# --- judge (OpenRouter Qwen rubric), spoken / +sections ---
JUDGE_BACKEND=openrouter python3 scripts/qwen_rubric_judge.py /tmp/j_sf_a.json  "$O/sf-a:eval/me4zip_hard"
JUDGE_BACKEND=openrouter python3 scripts/qwen_rubric_judge.py /tmp/j_sf_b.json  "$O/sf-b:eval/me4zip_sealed_hard"
JUDGE_BACKEND=openrouter python3 scripts/qwen_rubric_judge.py /tmp/j_glm_a.json "$O/glm-a:eval/me4zip_hard"
JUDGE_BACKEND=openrouter python3 scripts/qwen_rubric_judge.py /tmp/j_glm_b.json "$O/glm-b:eval/me4zip_sealed_hard"
