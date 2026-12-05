# ME4 tombstones: closed decisions (read before proposing anything)

Rule: before you propose, build or "rediscover" something, grep this file. A tombstone is a decision that was measured or decided by the owner and is CLOSED. Reopen one only with NEW evidence of the kind in the last column, stated up front in your report; never reopen it silently or because an older research note recommends it. Add a line when you close something (date, evidence, what would reopen it). Briefs for subagents must say: "Read docs/TOMBSTONES.md first."

| # | Closed (do not do) | Evidence / owner decision | Reopen only if |
|---|---|---|---|
| 1 | Force count/aggregate routing (`DOC_INTENT_COUNTS`) and the truncation guard (`DOC_TRUNC_GUARD`, ticket 403) | Paired Qwen run: sealed 9/21 vs 14/21 without it; flags stay OFF. `DOC_INTENT_COMPARE` replaced it | A fresh paired run on a NEW dev set shows a gain and 0 right->wrong |
| 2 | LLM-planned tool calls on the 15 s normal path | Opus/neon measured duplicate SQL dumps and forged SQL; hard mode only ("use GLM", tickets 417/420) | A paired run on the normal path that keeps latency and adds no wrong claims |
| 3 | New "sealed" sets per stage; reading, tuning on or re-scoring the final holdout | Owner: "we are moving goalposts". `docs/EVAL-PROTOCOL-2026-12-04.md`: all existing sealed sets are BURNED (dev only); `eval/final_holdout/` is run ONCE per model after FREEZE, aggregates only, never opened | Never for the same set; a NEW holdout only if the owner asks |
| 4 | Tuning to specific burned rows or to a +/-2 row delta | Eval protocol: below ~15 points on 21-31 rows it is noise; general fixes are judged by tests and ground truth | - |
| 5 | Pushing to origin, moving tag `me4-rc-2026-11-27` / commit `1421c7c` | Owner: push only on the owner's word (origin `v2/main` is old; `v2-dev` holds a backup) | The owner says push |
| 6 | Paid runs without an estimate and a cap; Fable/Opus agents unless asked | Owner rules (paid runs: ask first; Fable only on request; Fable also needs usage credits). Web spend caps in the ledger | The owner approves a stated cap |
| 7 | OpenRouter SQL-authoring subagent as the default (`DOC_SQL_AUTHOR`) | Loop model writes SQL (free, local); author stays OFF until a measured latency AND accuracy win | A paired run on the spreadsheet rows showing both |
| 8 | Double-quoted unknown names in SQL (DQS) | Gemini silently returned 0 on a quoted nonexistent column; DQS is OFF, unknown names raise | - |
| 9 | Local CV line detection for image diagrams; vector-only edge reading with the v1 heuristics | v1 flowchart: 20 true / 62 false edges; v2 (style-aware two layers, abstain on M x N buses) 38/38, 0 false. Image diagrams go to the OpenRouter vision ticket 400 (not built) | Vision precision < 0.9 on the gold set (ticket 400 AC 6) |
| 10 | `DOC_ANALYZE` (407c planner) | Deleted; the env var is a documented no-op; the planner is demoted to opt-in | - |
| 11 | Direct Gemini API key at ingest on the Pi | The Pi has no key; OpenRouter is the agreed path; the Pi talks to the laptop only | The owner changes the deployment |
| 12 | Trusting a scorer or a gold over a reproduced fact | `entity_match` is unsupported by the scorer (pd-003 answers right, marked wrong); hrd-011 gold said 39, the sheet has 40 rows. Verify the gold/scorer before changing the agent | - |
| 13 | Reading the file name / column names of the real zip into code | Everything must be generic (detected from column roles). The zip is evidence only | - |
| 14 | python-docx / new heavy dependencies on the Pi | Not installed; DOCX tables use stdlib `zipfile` + XML | The owner approves a dependency |
| 15 | `git add -A`, committing the `.venv`, `pipeline/.venv`, `out` symlinks, relative worktree paths, `pkill -f` | Repeated session traps (see the orchestration-traps memory) | - |
| 16 | Quoting a number without set, scorer commit, flags, model, date | Eval protocol section 5 | - |
| 17 | Treating web rows as scored: the gate has no web unless `CI_GATE_WEB_OR_MODEL` is set; web golds are pending verification | hrd-002..005 runs are read by hand, not scored | An agent verifies each web fact against primary sources (URL + date) |
| 18 | Speaking long answers/tables aloud | Long or non-speakable answers go to the outbox page (418, `DOC_OUTBOX`); spoken headline <= 45 words | - |

## How to add a tombstone
One row: what is closed, the measurement or owner quote with the file/date, and the exact evidence that would reopen it. Commit it with the change that closed the question.
| 19 | The spoken hard-mode cue "use DeepSeek" | Owner 2026-12-05: hard mode now runs on GLM 5.3 flash (OpenRouter `z-ai/glm-5.3-flash`, upstream provider pinned to Cohere, `HARD_MODE_MODEL` / `HARD_MODE_PROVIDER` override it); the cue is "use GLM". GLM beat DeepSeek on both hard sets (handoff section 11.4) | A paired run on the hard sets showing another model beats GLM |
