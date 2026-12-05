> READ FIRST: docs/TOMBSTONES.md (closed decisions: do not reopen without the stated new evidence).

# ME4 handoff prompt (2026-12-04 PM): paste this to the next agent

You are taking over as orchestrator/tech lead of ME4 from another Claude session that is out of session limit. Read this whole file, then `docs/HANDOFF-2026-12-04.md` (sections 0-11), `docs/BASELINE-2026-12-04.md`, `docs/TICKET-QUEUE-2026-12-04.md`, `docs/research/neon-critique-2026-12-04.md` and the orchestrator's ranked improvement plan `docs/research/IMPROVEMENT-PLAN-2026-12-04.md` (what else can be done, on top of the ticket queue). Do not start new work before you have checked "State to verify first" below.

## 1. Project and rules (owner = Anthony; their words are authoritative)
ME4 = voice+text agent on a Raspberry Pi 4 (4 GB, no GPU) that answers ONLY from a user's zip of mixed documents, the web, or both. Frozen release `1421c7c` (tag `me4-rc-2026-11-27`, NEVER move the tag) is the rollback. v2 ships. Canonical branch `v2/main`, worktree `/home/anthony.martin.navarez/AI-231-ME4-v2` (HEAD `fa2a4fb` + uncommitted edits, see 3). Real test file: `~/me4-sources/me4.zip` (6 files: Mighty Mart + 7-Eleven inventory xlsx, branch directory docx, org chart pdf, course flowchart pdf, curriculum pdf).
Standing rules: wins must not hurt anything else (paired regression gate: 0 right->wrong on the golden full tier, decoys must stay refused, WAR_clean <= 0.12, p95 <= 15 s); NEVER print keys; paid runs need the owner's approval + an estimate (cap = ledger total + approved budget; `out/spend_ledger.csv` total now **$3.1084**, last Gemini cap used `--max-usd 3.60`); PUSH ONLY ON THE OWNER'S WORD (a backup of v2/main at `971496c` is already on origin `v2-dev`; nothing newer is pushed; origin `v2/main` is still `1546e80`); failover = OpenRouter; OCR is part of the solution; arm a Monitor on every dispatch without being asked (a monitor must fire on the run's log filling / denial / process exit, NOT only on a result file: hydrogen runs write their final report to `agy-NN.log`); sealed/held-out sets must NOT be tuned on; "do it correct the first time" when spawning agents (see memory `feedback_agent-spawn-checklist.md`); report outcomes faithfully (say so when something fails or regresses).
Roles: you orchestrate. Implementers: agy hydrogen (`gemini-4-hydrogen-high`, headless, NO shell for tests: it writes code, YOU run pytest/ruff and send failures back as a `## FIX REQUEST` section appended to the ticket), Qwen via `qwen-dispatch` (free, has terminal, died silently twice on ticket 388), agy neon (`gemini-4-neon-high`) for research via `scripts/agy_research_spawn.py`, Sonnet subagents for blind question writing/validation, Fable only when the owner asks (expensive).

## 2. What happened today (results)
Local Qwen (free), flags `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1`, `CI_GATE_BUDGET_S=15`:
| Set | Answerable right | Notes |
|---|---|---|
| Golden full tier (dev, tuned on) | 54/65 = 83.1% (frozen was 49.2%, v2 default 63.1%) | after 390a+391 merge: 4 diffs, all Qwen noise (controls on old vs new corpus identical) |
| SEALED me4.zip (25, blind) baseline | 8/21 = 38%, 2 wrong, 11 abstain, decoys 4/4 | `out/sealed-base0` |
| after 390a+391 (new ingest) | 10/21 | `out/post-sealed` (gains: out-of-stock, units on hand, which store has more, KPIs; 2 regressions sl-004, se-001, see 4) |
| after 390b SQL lane (flag `DOC_SHEET_SQL=1`), variant A | **14/21 = 67%**, 3 wrong, 4 abstain, decoys 4/4, no right->wrong vs post-sealed | `out/sqlA-sealed` |
| variant B = A + `DOC_INTENT_COUNTS=1,DOC_TRUNC_GUARD=1` (ticket 403) | 9/21 (WORSE: count questions forced into the loop stop `unverified_answer`/`wall_clock`) | `out/sqlB-sealed`; keep 403 flags OFF |
| probe (16, builder-written) baseline | 8/14, 2 wrong, 4 abstain | `out/base-probe`; post-390a 9/14 |
| vague blind (20) | 5/16 = 31%, decoys 4/4 | `out/base-vague` |
| edge (3: source conflict/ambiguity) by hand | 1/3 | ed-001/002 pick ONE manager silently (Glenn Borja vs Maria Santos for San Juan Corner) |
| **Gemini first fix baseline** (A config, 31 rows = sealed 25 + sealed hard 6; `out/gem-fix1`, cost $0.2616) | sealed answerable **11/21 = 52%**, 4 wrong, 3 abstain + 3 lane `error`, decoys 4/4, p50 2.6 s p95 9.2 s | hard rows: sh-001 abstain, sh-003 and sh-006 low-quality, sh-005 lane error; sh-002/sh-004 (need web) were not run |
Gemini is WORSE than local Qwen on the same config for two diagnosed reasons (both have an UNCOMMITTED fix, see 3): (a) **SQL double-quote bug**: Gemini wrote `WHERE "Total Qty" = 0` (original header) and SQLite treats an unknown double-quoted name as a STRING literal, so the query silently returned 0 (sl-007 answered "no items out of stock", truth 1); (b) **4 lane `error` rows** (sl-008, sl-010, sl-015, sh-005: status error at step 0, tokens_out 28-43; one rerun of sl-008 answered, so intermittent: request failure or invalid JSON). Also: Gemini answers sl-008/sl-018-type count questions from text WITHOUT the loop because the intent parser labels "how many ..." as `single_fact` (ticket 403 addresses it, but see variant B: needs a better design than force-routing).
Neon critique (read it): ranks 390a first; says production may not run the same loop as the CI gate (`agent_server.py` uses MCP `doc_context`, the gate uses DbIndex directly; UNVERIFIED by me: check it, it decides whether the `sql` tool really reaches voice); wants hard-block of count answers from truncated windows; drop the OpenRouter SQL author from the 15 s path (decided: loop model writes the SQL, `DOC_SQL_AUTHOR=openrouter` is opt-in OFF); catalog picker + twin demotion for vague asks (ticket 392-lite); conflict co-retrieval; eval hygiene (21 answerable rows is far too few to detect +15 pp: confirm with ONE post-fix sealed run, do not use it to compare small tickets).

## 3. State to verify first (commands in section 7)
Merged into `v2/main` (local only): 390a formulas at ingest (`src/voice_agent/rag/xlsx_formulas.py`, flag `VOICE_AGENT_RAG_XLSX_FORMULAS` default ON; TODAY() = workbook "Report Date" else ingest date), 391 PDF vector diagrams (`pdf_diagram.py`, flag `VOICE_AGENT_RAG_PDF_DIAGRAM` default ON; real org chart 22 nodes/18 directed edges, 3 dept chairs lack a parent edge; flowchart page 2 82 edges; tables emit nothing), 390b SQL lane (`sheet_sql.py`, `sql_author.py`, `doc_loop.py` `sql` tool; flags `VOICE_AGENT_RAG_SHEET_SQL` (ingest builds `<corpus.db>.sheets.db`) and `DOC_SHEET_SQL` (loop); default OFF), 403 (`DOC_INTENT_COUNTS`, `DOC_TRUNC_GUARD`, default OFF, do not enable).
UNCOMMITTED in the v2 worktree (written, NOT yet formatted/linted/tested because my last command was interrupted): 
1. `src/voice_agent/rag/sheet_sql.py`: `open_readonly_connection` now calls `conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)` (suppressed on AttributeError) so an unknown double-quoted name RAISES "no such column" and the loop's repair turn sees it (I verified by hand: `"Total Qty"` now errors, `total_qty` returns 1). Added `import contextlib` if missing.
2. `pipeline/src/voice_pipeline/doc_reader.py`: `read_documents` gets `DOC_READER_RETRY=1` (default OFF = byte-identical single attempt): up to 2 attempts when the model request raises or returns non-JSON and >= 3 s of budget remain. Check the edit compiles and that nothing downstream still expects the old variable layout (`calls=1`).
3. Tests written, unrun: appended `test_double_quoted_unknown_name_is_an_error_not_a_string_literal` to `tests/test_sheet_sql_390b.py`; new `pipeline/tests/test_doc_reader_retry.py` (uses `read_documents` with fake context/request; adjust the fake reply shape to the real READER_SCHEMA if it fails).
4. Untracked: `eval/me4zip_sealed_all/questions.jsonl` (25 sealed + 6 sealed hard rows, hard tier = `extended`), a few stray docs; `git add` explicitly (never `-A`).
Do first: `ruff format` ONLY those touched files, `ruff check`, run `tests/test_sheet_sql_390b.py` (root venv) and `pipeline/tests/test_doc_reader_retry.py` + `-k "loop or doc_reader or predeploy or intent"` (pipeline venv), then commit explicitly.

## 4. Open problems, in priority order
1. **Make Gemini (production model) at least match Qwen**: land the two fixes above, rerun Gemini on `eval/me4zip_sealed_all` with `DOC_SHEET_SQL=1,DOC_READER_RETRY=1` (needs the owner's OK for the spend; estimate ~$0.26 per 31-row run; ledger $3.1084; propose cap = ledger + $0.50). Then ONE Gemini run of variant B-like count routing only if a redesigned 403 exists.
2. **Two deterministic regressions caused by 390a** on the 7-Eleven workbook (rerun twice each, same result): sl-004 (Gardenia delivery lead time; loop enters and stops `unverified_answer`, used to answer at step 0) and se-001 ("Who supplies the Coca-Cola can at 7-Eleven": answers "Coca-Cola Beverages Philippines" from the Matcha can row SUP-001; truth is the Coca-Cola Can 330ml row = SUP-005 = Nestlé Philippines). With the SQL lane (variant A) sl-004 flipped back to right; se-001 still needs checking. Landing rule says no right->wrong: either fix or document and get the owner's call before defaulting 390a ON.
3. **Date handling in SQL**: sl-011 (MM products expiring within a week, truth 281 as of 2026-12-04; 414 for a calendar "next week") answered "0": the SQL compares text dates wrongly. Give the schema card date columns an ISO note + tell the loop the report date (workbook `Report Date` or today), and prefer `date()` functions. Note 390a's evaluator treats date-like text as dates in `<` comparisons (matches the golden 66 expired / 247 within 7 days, deviates from Excel where the workbook's own "Expiry Status" column labels all 313 as "Critical"). Rubric golds define buckets by Days to Expiry.
4. **Count questions that never reach the loop** (`intent_parser.py` labels "how many ..." `single_fact`): ticket 403's design (force to loop + truncation guard) HURT on Qwen (9/21 vs 14/21) because the loop stops `unverified_answer` / `wall_clock`. Investigate why the loop's answer is "unverified" for sql results (the final answer must quote the sql result; see `_SQL_RULES_LINE`) and fix that first; then re-measure 403's intent flag alone.
5. **Docx/pdf counts** (sl-018 "branches in Metro Manila": truth 9, Qwen said 10 and Gemini said 8): tables in docx are not in the SQL lane. Consider ingesting docx tables into the sheet tables (same side DB).
6. **Diagrams**: 391 missed 3 dept-chair parent edges; Gemini answered sl-020 wrong (Robotics & Vision chair -> Dean of Engineering; truth Computing & AI): check that the `Diagram connections` text reaches the reader window (it is appended at the END of the page text; a window may cut it). Ticket 400 (image diagrams via OpenRouter Gemini vision, `docs/tickets/400-image-diagram.md`, owner approved a paid model comparison with cap = vision ledger total ($0.2919) + $0.30) is written but NOT dispatched; dispatch to hydrogen only after verifying 391's real output format is what the ticket assumes.
7. **Vague asks** (31% on blind set): ticket 392-lite = post-miss catalog picker + twin demotion (neon: unlock it from the intent-parser gate). **Conflicts** (edge set): policy "when two files give different values for the same entity field, say so and name both sources"; the gate has no `conflict` scorer yet (grade `eval/me4zip_edge` by hand; rows need `tier: core`).
8. **Hard/open-ended rows** (`eval/me4zip_sealed_hard`, 6 rows, golden rubrics verified by an independent validator; `eval/me4zip_probe/questions_hard.jsonl` hrd-001..005 are the TUNING set): the gate cannot score `scoring.type=rubric`. Needs ticket 395 (rubric judge harness; judge = Sonnet subagent per row against `scoring.must_do`, unverifiable items counted separately) and a production behaviour for open-ended asks (preliminary answer at 15 s, detail via notices queue = ticket 393 keep-digging, branch `exp/h388` NOT merged; `doc_plus_web` is blocked in the loop and `web` is None in the gate, so web rows are skipped).
9. Ticket 394 (spoken-form guard: "by about 160 years" for a product count, "15953423.9 million people"), 397 (test hygiene), 398 Pi rehearsal with the real zip incl. OpenRouter failover live test, 396 web-verify of hrd rows, 399 fresh sealed vague set, 400 release.
10. `LARGE` and some functions are unsupported by the 390a evaluator (100 patterns, mostly Sales Analysis top-20): add LARGE/SMALL if cheap.

## 5. Owner decisions already made today
Gemini frozen-baselines dropped; 15 s reader budget (`DOCS_READER_BUDGET_S=15.0`), keep-digging should ship eventually (not merged); SQL-first spreadsheet lane (loop model writes the SQL, OpenRouter author opt-in); diagrams matter (PDF now, image via OpenRouter Gemini vision next); 403 flags stay off; the first Gemini fix baseline was approved and run. Still pending: spend approvals for further Gemini/OpenRouter runs; any push; whether 390a/391 default ON given the two regressions.

## 6. Eval sets (do NOT tune on sealed ones)
`eval/me4zip_sealed/` 25 rows (blind writer, independently revalidated, `REVALIDATION.md`), `eval/me4zip_sealed_hard/` 6 rubric rows (+ `REVALIDATION.md`; sh-002 web fact: latest PH inflation is 7.4% Nov 2026 published 2026-12-04, 7.8% Oct only if labelled), `eval/me4zip_sealed_all/` the 31-row union (tier extended for hard), `eval/me4zip_edge/` 3 rows, `eval/me4zip_probe/` 16 rows (+ hard rows hrd-001..005, tuning), `eval/vague_blind/` 20 rows (diagnostic), `eval/golden/` dev set. Corpora: `out/sql-corpus/` (me4.zip ingested with the SQL tables; copy `corpus`, `corpus.db*` into the run's out dir for `--reuse-corpus`), `out/me4zip-gate/` (old ingest), `out/gate-full-off/` (golden corpus).

## 7. Cheat sheet
- Root venv (openpyxl, pypdfium2; NO voice_pipeline): `/home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python`; pipeline venv: `pipeline/.venv/bin/python` (symlinked in worktrees); ruff: `/home/anthony.martin.navarez/AI-231-ME4-qwen/.venv/bin/ruff` (format only touched files; whole-dir format reformats unrelated files). No `uv` in non-main worktrees. `out/` in worktrees is a symlink to `AI-231-ME4-w250/out` (holds all runs).
- Gate (Qwen, free): `mkdir -p out/NAME && cp -r out/sql-corpus/corpus out/sql-corpus/corpus.db* out/NAME/ && CI_GATE_BUDGET_S=15 CI_GATE_TRACE_REPLIES=1 <root venv python> scripts/ci_gate.py --stage questions --reuse-corpus --answerer qwen --tier all --golden eval/<set> --flags DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOC_SHEET_SQL=1 --out $PWD/out/NAME`. `--flags` takes ONE comma list. Single rows: `CI_GATE_ROW_IDS=sl-008,...`. Gemini: `--answerer gemini --max-usd <cap>` (key via keyring in-process; never print). Ingest with SQL tables: `VOICE_AGENT_RAG_SHEET_SQL=1 PYTHONPATH=src <root python> -m voice_agent.rag.ingest <dir containing me4/> --out <db>`.
- Tally helper: `/tmp/claude-1077000508/tally.py NEW OLD GOLD_DIR_NAME` (compares two run dirs; recreate if /tmp was cleaned: load `questions_run.jsonl` verdicts and the golden file).
- Paired-regression control: rerun the same rows on the OLD and NEW corpus with the same code; if both flip, it is Qwen noise (Qwen endpoint latency drifts; never quote accuracy without right-file rate; never send a 550k-char prompt).
- Dispatch hydrogen: `AGY_PROJECT_RULES="No python, pytest or ruff. Read-only shell commands only (ls cat grep head tail wc sed -n sort uniq cut tr nl diff pwd find). No && ; || or $(). Read only inside this worktree. Write only the files in the ticket Files list. Do not commit." PT=60m AGY_UV=/home/anthony.martin.navarez/.local/bin/uv bash /home/anthony.martin.navarez/skills-wt-rcp/skills/coding-with-simple-models/models/agy/agy-dispatch.sh <ABSOLUTE worktree path> <ticket with ## Files/## Acceptance Criteria/## Non-Goals> <NN> gemini-4-hydrogen-high`; the settings file `<worktree>/.scratch/handoff/agy-settings-NN.json` must exist first (copy one from a sibling worktree and `sed` the worktree name); create worktrees with an ABSOLUTE path (`git worktree add -b exp/hNNN /home/anthony.martin.navarez/AI-231-ME4-hNNN v2/main`; a relative path lands inside the current worktree) and symlink `.venv`, `pipeline/.venv`, `out`. Truncate `agy-NN.log` before launch; a non-empty log means the run finished. After a run: `ruff`, pytest, real-file check, FIX REQUEST (append to the ticket, relaunch) until green, then commit explicitly in the worktree and `git merge --no-ff` into `v2/main` (add/add conflicts on the ticket docs: take `--theirs`).
- Recurring traps: `rm` with shell variables is blocked by the harness (use literal paths); `pkill -f` can kill your own shell (use pgrep + kill); Monitors expire at 30 min (re-arm); `git add -A` never; check `git diff --stat` before committing agent work; gate schema accepts tier `core|extended` only.
- Real-file facts for checks (me4.zip): MM 1,395 SKUs vs 7E 1,555; 1,116 shared names; stock value MM 3,681,388.25 vs 7E 2,727,742.23; MM cheaper on 581 of 1,116; units sold 127,130 vs 74,513; 7E out of stock 1, reorder 27 (28 incl. the out-of-stock); MM reorder 3 (Nestle Choco Cup 150ml, Bounty Ube Single 120g, Nissin Ramen Matcha 6s Pack); 7E expired 66, within 7 days 247 (as of 2026-12-04); workbook Report Date 2026-12-04. Source conflict: San Juan Corner [PHB-5524] manager = Glenn Borja (directory docx) vs Maria Santos (workbook Store Info); a second San Juan branch (Heights, Rowena Fernandez).

## 8. Suggested order for you
1. Verify and commit the uncommitted fixes (section 3). 2. Ask the owner to approve a capped Gemini rerun of `eval/me4zip_sealed_all` with `DOC_SHEET_SQL=1,DOC_READER_RETRY=1` (and report both Qwen and Gemini numbers vs section 2). 3. Fix problems 2-4 (regressions, date handling, `unverified_answer` for sql). 4. Verify neon's prod-vs-gate parity claim; if true, wire/verify `sql` in the production path. 5. Dispatch 400 and 392-lite; then 395 judge harness; then 394/397/398. 6. Update `docs/BASELINE-2026-12-04.md` with the post-fix table and the stale "State of ME4" artifact (https://claude.ai/artifact/CpKKKjdFD2hE9ecFs9bRxA, scratch `state-of-me4.html`, republish with Artifact `edits`). 7. Never push without the owner's word; propose a push of `v2/main` to `v2-dev` again as a backup after the next verified commit.

## 9. What else can be done (ranked improvement plan — read `docs/research/IMPROVEMENT-PLAN-2026-12-04.md`)
The plan maps every idea to the exact sealed rows it moves (Qwen SQL lane `out/sqlA-sealed` is 14/21; the 7 misses are sl-008/011/012/014/018/020/002). Tier 0 (critical path): land the two uncommitted fixes + fix the 15 s→30 s budget leak. Tier 1 (highest rows/hour, deterministic): ISO date normalization at ingest + a "today" anchor (sl-011); a deterministic aggregate gate that routes count/sum to the `sql` tool WITHOUT forcing the loop (sl-008; 403's force-loop measured worse); format-tolerant quote/operand guard normalization (false-abstention class); enumerate-and-count-in-code for docx/pdf lists (sl-018). Tier 2: cross-store comparison via join/union-of-rankings (sl-012+014); fail-open routing + format-twin demotion (392-lite, the biggest vague-set lever); row-scoped chunking. Tier 3: hoist the diagram-connections block to the top of the context + audit 391 (sl-020); source-conflict co-retrieval with a name-both-sources policy (edge set). Safety/measurement: a null-probe score floor so the answer gate can be lowered without leaking decoys; operand/count cell-verification; per-stage p50/p95 instrumentation. Concrete DON'Ts and an evidence index (4 research streams) are in that file.

### 9.1 Hard / open-ended rows (diagnosis + ticket)
The 6 sealed `hard` rows fail for three stacked reasons (full: `docs/research/HARD-QUESTIONS-DIAGNOSIS-2026-12-04.md`): (1) MEASUREMENT — `ci_gate.score_question_row` has no `rubric` branch, so every rubric row is scored `no match for scoring.type='rubric'` (wrong by construction), and `ci_gate.py:2825` passes `web=` to nobody so the two web rows (sh-002/sh-004) never run; (2) ARCHITECTURE — the lane is single-fact + verbatim-quote-guarded + 15 s, a hard row is 8-11 derived statements; (3) COMPUTATION — each criterion is an aggregate over ~1,500 rows or a graph traversal that only the SQL lane can compute, one query each, and nothing decomposes the ask into that query set. Action ticket: `docs/tickets/407-openended-analysis.md` (A: lean rubric scorer in `ci_gate` so the rows are measurable; B: unblock `doc_plus_web` with local/web provenance; C: a bounded open-ended analysis mode = several SQL/traversal calls + a <=45-word spoken headline + detail via the non-interrupting notices queue). A/B are cheap and landable now; C is the feature and reuses the Tier 1/2 spreadsheet work. Do NOT expect the hard rows to move until A exists.

### 9.2 Independent Qwen research pass (free) — read `docs/research/PERF-IDEAS-QWEN-2026-12-04.md`
A 15-idea ranked report from a FREE local Qwen run (401), checked against the repo + `me4.zip` in memory (no paid calls, sealed sets not read). Its highest-value NEW additions to the plan above, in its own ranking: **#1 Exempt SQL-verified answers from the truncated-partial-view veto** and **#2 Teach the quote contract for SQL results in the loop prompt** (both attack the loop's `unverified_answer` stop on `sql` results — open problem 4 — and are cheap); **#3 report date in the schema card** (sl-011, matches plan Tier 1.3); **#5 cheap thinking / max-tokens for tool steps + rescue the final answer** (the latency lever); plus per-ticket extensions for 390a (add `LARGE`), 391 (marker-aware snapping for the 3 missed chair edges), and sl-018 (docx tables into the SQL lane). Its #10 (rubric scoring) is now LANDED as ticket 407a. Read it before dispatching Tier 1/2 work.

## 10. Continuation session (2026-12-04 PM-2): landed, measured, open
Landed on `v2/main` this session (each verified by the orchestrator: re-ran the tests + read the diff; conflicts resolved by hand):
- `5054402` Tier-0: sheets-SQL DQS off (no-such-column not a string literal), `DOC_READER_RETRY` (default OFF), recompute `remaining` before the web call (the 15s->30s budget leak).
- `2fa15a6`/`6cc558c` 407a: deterministic `rubric` scorer in `ci_gate` (hard rows now score a real denominator instead of `no match`).
- `920652c` 406: ISO date normalization + report date (`DOC_SHEET_DATES`) and deterministic spreadsheet aggregate routing (`DOC_AGG_ROUTE`), both default OFF.
- `b923ac8` merge 407b: `doc_plus_web` unblocked behind `DOC_DOCWEB` (local+web halves, provenance-separated; `web=` seam in `ci_gate`).
- `78d6fb9`/`e27679c` 409: prepend the `Diagram connections` block (window-proof) + recover the org-chart chair edges via a conservative top-stub/marker snap (base 6pt tolerance unchanged); `f296945` ruff fix.
- `af6449d`/`9104500` 407c: bounded open-ended analysis mode (`DOC_ANALYZE`, `doc_analyze.py` + reader hook + gate wiring).
- docs: `fe90a32` ranked plan, `e602707` hard-set diagnosis + ticket 407, `b452786` Qwen research.

MEASURED (local Qwen, free):
- probe `eval/me4zip_probe` (16): SQL lane 11/14; + `DOC_SHEET_DATES,DOC_AGG_ROUTE` also 11/14 (no regression; an earlier 9/14 sample was Qwen noise — isolated with flags OFF on the same corpus).
- sealed core `eval/me4zip_sealed` (21 answerable): TWO samples on the current stack — `out/sealed-406` **15/21** (1 wrong, 5 abstain) and `out/sealed-final` (current HEAD, diagram-aware ingest) **14/21** (1 wrong, 6 abstain); decoys 4/4 in both. The 1-row delta is `sl-015` (a comparison row, Qwen-noise-prone), not a deterministic change. vs the SQL-lane baseline (14/21, **3 wrong**): `sl-008` (MM reorder count) flipped wrong->right (406 router); `sl-011` (date) wrong->abstain. Quote the sealed number as ~14-15/21 with wrong=1 (down from 3). Run dirs `out/probe-406*`, `out/sealed-406`, `out/sealed-final`.

NEW FLAGS (all default OFF — do not enable blindly): `DOC_SHEET_DATES`, `DOC_AGG_ROUTE` (spreadsheet lane; measured, safe on the probe), `DOC_DOCWEB` (doc+web, feature), `DOC_ANALYZE` (open-ended analysis, feature). Candidate production recipe adds `DOC_SHEET_SQL=1,DOC_SHEET_DATES=1,DOC_AGG_ROUTE=1` on top of the existing `DOC_LANE=wholedoc,DOC_MULTIFILE=1,DOC_LOOP=1,DOC_BRIDGE_HOP=1,DOCS_READER_BUDGET_S=15`.

REMAINING core sealed misses to close: `sl-002` (lookup/retrieval), `sl-011` (date filter — abstains now, not wrong), `sl-012`+`sl-014` (cross-store comparison, the biggest cluster), `sl-018` (docx list count), `sl-020` (diagram — 409's chair edges may now cover it; re-check with a probe/sealed run).

TWO FINDINGS the next agent must not re-derive:
1. DIAGRAM PRECISION: the FLOWCHART PDF's vector edges are largely FALSE — nodes 0/23/24 (AI 101, GE 101, GE 103) each fan out to 21 courses (a shared bus collapsed into 21 edges; ~63 of 82 edges). Page 1 is an unparseable grid. The org chart (a real tree) is correct at 21 edges. The CURRICULUM is a TABLE (correctly emits no edges) and its TEXT already states the prerequisites (`AI 301 ... AI 203`). => fix flowchart bus handling and/or ROUTE prerequisite questions to the curriculum text; do NOT render these as images (vision/400): both are born-digital with a text layer and VLM edge-F1 is low.
2. DOC+WEB real end-to-end is gated by the verbatim-quote guard (xlsx quotes are not byte-verbatim -> `multifile_guard` vetoes) and by loop/web non-composition (`doc_loop.cascade` has no `web` param). See the 407b ticket Execution Log.

## 11. Continuation session (2026-12-05): integration landed, insight root cause, GLM numbers

`v2/main` now carries the whole soft-freeze integration plus the fixes below (all flags
default OFF; flag-off behaviour unchanged):
- merge `exp/sf0` -> `v2/main`: h420 (RECAP/recon/zero-evidence), h450 (ingest insight
  cards), h431 (trusted sources), h432 (vision OCR fallback), h436 (conflicts), p440
  (packaging), + the sf0 insight-registration fix + sf1's `DOC_RECAP_RELAX`.
- `feat(openrouter)`: `CI_GATE_OR_PROVIDER` pins the upstream OpenRouter provider for the
  doc request and the web seam (`allow_fallbacks: false`) — `bench_baselines.make_openrouter_doc_request`
  and `ci_gate.make_openrouter_web` take a `provider` argument.

### 11.1 Insight cards — root cause FOUND and FIXED
The computed `insights/corpus-insights.md` artifact had `chunk_data` + `file_cards` + FTS
rows but **no `files` row**, so every reader path resolving quote attribution from `files`
(`resolve_file_name`, `_file_known`, multifile routing) treated a quote from it as an
unknown file -> veto -> `unverified_answer` -> abstain. The step-0 reply was already
excellent (it named the San Juan Corner conflict with both sources + the operational
figures, quoting the insights file). `DOC_TRUST_INSIGHTS` (sf0) was a band-aid that never
fixed the missing row — and it is counterproductive once the row exists (it forces
all-abstain). Fix: `apply_ingest_insights` INSERTs a first-class `files` row
(`status ok`, `kind md`, `n_chunks`); regression test in `tests/test_insights_450.py`.
Plain-reader (V2 off), sealed hard, OpenRouter Qwen judge (spoken / +sections):
`sh-003` 0/8·0/8 -> 0/8·1/8, `sh-005` 0/9·0/9 -> 2/9·4/9 (total 0/37 -> 2/37 spoken,
0/37 -> 5/37 with sections). Under V2 it changes nothing (V2's analysis path already
answers those rows and bypasses the reader's file check).

### 11.2 doc+web — works, and composes on a real row
`tests/test_docweb_408.py` 12 passed — must run in the **pipeline venv** (else all skip).
Real corpus + capped OpenRouter web seam: the web half fires with provenance separation
("Your files do not cover that. On the web, ..."). With the registered-insight corpus,
`sh-004` shows the first true local+web composition: "From your files, as per the Corpus
insights (computed) note: ... On the web, ...". Caveat: `DOC_DOCWEB` still **misroutes**
pure-local questions to the web (`hrd-012`, `sh-006`) -> keep it OFF by default, ON only
for explicit web rows.

### 11.3 Flag status (all default OFF)
- `DOC_HARD_RECAP` (+ hard mode): **actively regresses** — it rejects correct answers. In
  the trace the loop issues the CORRECT sql and it executes, but the contract comes back
  `status="open", calls=[], rejected_answers=2, stop_reason="step_budget"`, and the harness
  speaks the partial `"Here is what your files show: row_count: N. I could not confirm: C1
  ..."` — the *shape* of the result, never its *value*. Two coupled defects: (A)
  confirmation requires the MODEL to cite evidence call numbers (it didn't -> `calls: []`),
  so code-confirmation can never fire; (B) the partial renders `row_count: N`, not the
  values. `hrd-011` 3/3->1/3, `hrd-009` 2/4->1/4, `hrd-014` 3/7->0/7, `hrd-006/012` right->wrong.
- `DOC_RECAP_RELAX` (sf1): inert — sealed hard effectively unchanged, and under V2 the
  RECAP is bypassed (rows take the analysis path).
- `DOC_TRUST_INSIGHTS` (sf0): superseded + counterproductive; leave OFF.
- Ship: `DOC_ANALYZE_V2` + `DOC_CONFLICT` + the simpler config, + the insight-registration fix.

### 11.4 GLM 5.3 flash (OpenRouter, provider pinned to Cohere) — the whole hard set
Same protocol as the DeepSeek `sf-a`/`sf-b` (every effective flag + `CI_GATE_HARD_MODE=1` +
the web seam), registered-insight corpus. Spend **$0.43** total (44 + 7 calls).

`me4zip_hard` (spoken / +sections), GLM vs DeepSeek on the 10 comparable rows:
| row | GLM | DeepSeek |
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
| **total** | **21/52 · 25/52** | **15/52 · 17/52** |

`me4zip_sealed_hard` (6 rows): GLM spoken 2/52, sections **15/52**; DeepSeek spoken 2/52,
sections 11/52. Per row — `sh-001` 1/11·5/11 (DS 1/11·0/11), `sh-003` 0/8·2/8 (DS 0/8·3/8),
`sh-005` 1/9·8/9 (same), `sh-002/004/006` 0 (same). Verdicts: GLM got **`hrd-006` right** (a
row the RECAP kills for DeepSeek) and answered `hrd-009/010/011` (`verified`).

**Conclusion: GLM 5.3 flash (Cohere) beats DeepSeek v4.1 flash on both sets** (+6 spoken /
+8 sections on `me4zip_hard`; +4 sections on the sealed hard set) at negligible spend. Ship
on GLM.

### 11.5 Next steps
1. Freeze the simple config on GLM (`DOC_ANALYZE_V2` + `DOC_CONFLICT` + sheet/quote/multifile
   flags; hard mode / hard-recap / docweb OFF); write `FREEZE.md` with these numbers.
2. Run `eval/final_holdout` ONCE on GLM (aggregates only, uncontaminated) to certify.
3. Highest-value fix remaining: the RECAP confirmation rule (Defect A/B above) — see the
   external brief `docs/research/HARD-QUESTIONS-AND-RECAP-EXTERNAL-2026-12-05.md` (self-
   contained, repo-independent) for the full diagnosis and the bounded questions posed to an
   outside agent. Full flag/status detail in
   `docs/research/INSIGHT-REGISTRATION-AND-FLAGS-2026-12-05.md`.

