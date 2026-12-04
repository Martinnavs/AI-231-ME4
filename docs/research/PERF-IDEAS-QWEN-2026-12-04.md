# ME4 performance ideas — free local research pass (Qwen, 2026-12-04)

Task 401 deliverable. Everything below was checked against the repo at `v2/main`
(trees as of this morning) and, where useful, against in-memory re-reads of
`~/me4-sources/me4.zip` (openpyxl / ElementTree / pypdfium2, no files written,
no network, no paid calls). Sealed sets were NOT read for question content and
are not used as targets anywhere; they are only the end-of-plan check, as per
the task rules. Cited line numbers are from this session's reads; a few
functions moved ±10 lines after the uncommitted 390/391/390b work — the
function name is the anchor.

Evidence tags:
- [R] = verified in this repo, this session (code or run artifact I read).
- [M] = verified by re-parsing `~/me4-sources/me4.zip` in memory.
- [T] = from run traces in `out/` (my own gate outputs, read-only).
- [N]/[F] = carried over from neon-critique / Fable-second-opinion, re-confirmed
  where marked.

---

## 0. The one-paragraph diagnosis

The loop stack is nearly right; it is being strangled in four places, all
cheap:

1. Correct SQL answers are killed by the truncation guard (`doc_reader.py`
   `multifile_guard`, lines 1208-1213): it vetoes ANY count answer when the
   file's window carries the `[PARTIAL VIEW]` marker — including answers whose
   quote is verbatim in the SQL result the loop just ran [R][T].
2. The loop is a cascade BEHIND step 0 (`doc_loop.py:371-380` `step0_missed`):
   a confidently wrong step-0 answer (se-001's wrong product row) never reaches
   the loop, so the SQL lane can never save it [R].
3. Every loop model call runs MEDIUM thinking with the calc token budget
   (`doc_loop.py:757-758`); on Gemini that eats the 15 s turn before the final
   answer call (sl-004: correct SQL query, then `wall_clock` at 10.8 s) [R][T].
4. Date semantics: the model anchors "expiring within a week" on its own sense
   of now, not on the workbook's report date 2026-12-04 (sl-011: query window
   `2026-11-28 .. 2026-12-05`, wrong) [T][M].

Fix 1+2+3+4 together and the sealed count/aggregate stratum (1/6 in the
baseline) becomes the SQL lane's job instead of the text window's. That is the
single biggest lever for the Gemini gap, and none of it needs a new model call.

---

## 1. Ranked ideas

Ranking = expected gain on the dev sets (probe / vague / edge / golden) per
unit of 15 s-budget risk. "Ticket status": NEW = not in the ticket queue;
otherwise the ticket it belongs to.

### #1 — Exempt SQL-verified answers from the truncated-partial-view veto  [NEW, cheap, high value]

- Change: `pipeline/src/voice_pipeline/doc_reader.py`, `multifile_guard`
  (1208-1213) + `finalize_multifile_answer` (1244+): add an optional
  `sql_quoted: bool = False` parameter; when True, skip the
  `truncated_partial_view` check. In `doc_loop.py` `_run_loop` (781-795),
  compute `sql_quoted` = (at least one successful sql call) AND every quote in
  the reply is a verbatim (whitespace/case-folded, same `_fold` as the guard)
  substring of the concatenated SQL result texts. The result texts are already
  in hand: `doc_loop.py:967-974` appends each `result_text` to
  `files_text[rk]` and to the transcript — keep a parallel
  `sql_result_texts: list[str]` for the check.
- Failure class: correct SQL counts/lookups dying as `unverified_answer` —
  exactly the variant-B outcome: sl-006/sl-008 ran the correct COUNT queries
  and stopped `unverified_answer` [T].
- Why it is safe: the veto's purpose is "do not count from an incomplete text
  window". A SQL result is complete by construction: the engine reads the
  whole table and reports `row_count` / `truncated` itself (`sheet_sql.py`
  `run_readonly_sql`, 1110+). Requiring the quote to be verbatim in the SQL
  result keeps the anti-hallucination contract intact — the model can still
  only say what the table returned.
- Expected gain: converts the B-variant abstentions on sheet-backed count rows
  to answers (probe/vague count rows of the same class, e.g. mz-002/mz-004/
  se-002/se-003 which stop `unverified_answer` [T]).
- Effort: ~30-50 lines + tests (one: sql result present, partial-view marker
  present, count question, quote-in-sql → accepted; same without sql → vetoed).
- Risk: low. Only widens an existing pass path, gated on verbatim-in-SQL.
- Measure: paired rerun on `eval/me4zip_probe` + `eval/vague_blind` +
  `eval/golden` (full tier) with `DOC_SHEET_SQL=1` and the truncation guard on
  (the variant-B flag set); tally `questions_run.jsonl` verdicts; require zero
  right→wrong flips and the `unverified_answer` stop count on rows with
  `sql_calls >= 1` to drop to 0.
- Ticket: NEW (390b's design did not include this; the handoff §4.2 asks
  "why is a correct SQL result unverified?" — this is the answer and the fix).

### #2 — Teach the quote contract for SQL results in the loop prompt  [NEW, cheap]

- Change: `doc_loop.py` `_SQL_RULES_LINE` (145-152) already says "cite the
  source file name from the schema card ... using an exact line or substring
  from the sql tool result", but two details cost retries: (a) for single-row
  lookups the model sometimes quotes the table's *rendered* row text instead
  of the markdown result line; (b) the retry nudge (811-819) is generic.
  Append one sentence: "The SQL result is printed as a markdown table; quote
  one of its lines EXACTLY (including the numbers as printed), and set the
  quote's file to the table name from the schema card." Also make the nudge
  mention the SQL table when `sql_calls > 0`.
- Failure class: `quote_not_verbatim` on otherwise-correct SQL answers (the
  other half of #1's `unverified_answer` population — the half where the
  truncation marker is NOT the killer).
- Expected gain: fewer wasted retry calls → fewer `wall_clock` stops (pairs
  with #5).
- Effort: ~10 lines + prompt regression test (existing fake-model tests in
  `tests/` already pin loop prompts).
- Risk: negligible (prompt-only, inside the flagged lane).
- Measure: same paired rerun as #1; count `stop_reason` distribution before/
  after.
- Ticket: NEW.

### #3 — Dates: report date in the schema card + window semantics in the prompt  [NEW, cheap, high value]

- Change, three small parts:
  1. `sheet_sql.py` `_build_card_text` (482+): when the source file has a
     detected workbook report date (`xlsx_formulas._detect_report_date`, 236+ —
     it already runs at ingest for the 390a overlay), add a line to every card
     of that file: `Workbook report date: 2026-12-04. Date columns are ISO
     text (YYYY-MM-DD); compare with string equality/range or date('...').
     'Expiring within N days' = dates in [report date, report date + N days)
     (date('<d>', '+N days')); already-expired dates are NOT included unless
     the question asks about expired items.` The Dashboard sheet itself says
     "Dates are stored as ISO text (YYYY-MM-DD)" [M] — the card can mirror the
     workbook's own convention.
  2. `doc_loop.py` `_SQL_TOOL_DIRECT_LINE` (134-139): add the same one-line
     semantics (the card may not be in context for non-sheet questions; the
     direct line always is).
  3. `xlsx_formulas.py`: `SUPPORTED_FUNCTIONS` (51-87) — verify `DATE`/
     `DATEVALUE` argument handling keeps ISO text consistent with the report
     date (TODAY at 1562 already uses the overlay's `today`; `today_source`
     "workbook" vs "ingest" is carried on the Overlay, 131-138 — prefer
     "workbook" when `_detect_report_date` hit, so materialised values and
     SQL-over-materialised-values stay on the same date).
- Failure class: wrong date windows — sl-011 "expiring within a week" →
  model wrote `WHERE expiry_date >= '2026-11-28' AND expiry_date <
  '2026-12-05'` (window anchored on its own "now", backwards) [T]; the handoff
  notes 0 (A-run) / 414 (wrong window) vs truth 281 as of 2026-12-04.
- Why the card: the gate's `[Now]` stamp is the run date; the workbook's
  report date is a CORPUS fact and belongs with the schema. Also makes
  390a's materialised values (Days-to-Expiry etc., computed at ingest)
  consistent with SQL queries over the same columns.
- Expected gain: fixes the whole "date window" failure class (sl-011 type)
  for both Qwen and Gemini, and de-risks every date-dependent gold row.
- Effort: ~40 lines + tests (card contains report date; evaluator TODAY
  source preference).
- Risk: low. The prompt line only activates in the sql lane.
- Measure: paired probe + edge rerun; date-stratum rows (probe has several
  "expiring / as of" rows) before/after.
- Ticket: NEW (Fable's [7] TODAY() policy is the design rationale; it was
  never turned into a change).

### #4 — Row-identity guard: near-duplicate entity rows (se-001)  [NEW, medium, high value]

- Evidence of the failure mode [M]: in the 7-Eleven workbook, row 2
  "Coca-Cola Can 330ml" (SKU SE7-BESO-0001) has Supplier ID **SUP-005** →
  Nestlé Philippines (the gold), while row 32 "Coca-Cola Matcha Can 330ml"
  has **SUP-001** → Coca-Cola Beverages Philippines. Pre-390a the Supplier
  Name column was an uncached VLOOKUP (the probe row's own evidence note), so
  the model joined SUP-005 against the Suppliers sheet and got it right.
  Post-390a the materialised name puts "Coca-Cola Beverages Philippines" on
  the same line as "Coca-Cola ... Can 330ml" — a self-contained near-duplicate
  answer that beats the exact row for the query "the Coca-Cola can" [M].
  Step 0 is wholedoc here (whole workbook in one call, `doc_reader.py`
  1766+), so this is NOT a window problem: both rows are visible and the model
  picks the wrong one, and because the quote is verbatim the guard accepts it
  (`doc_loop.py:371-380` — a confidently wrong accepted answer never reaches
  the loop, so the SQL lane cannot save it).
- Change: a deterministic post-acceptance check in the wholedoc/multifile
  acceptance path (`doc_reader.py` guard area, 1173-1241), active only when
  the corpus has sheets for the cited file:
  1. Extract the question's exact entity (quoted name, or the longest
     proper-noun/alphabetic run — the parser's entity extraction already
     exists in `intent_parser.py`).
  2. If a sheet table for the file has a text column whose VALUES contain the
     entity as a whole-word/substring match, and the accepted answer's quote
     does NOT come from the matching row's rendered text (the row's line is
     findable in the file text via its first-column value), veto with a new
     reason `row_identity_mismatch` → status "none" → the loop runs → the
     model (with the SQL lane) answers by exact row:
     `SELECT "Supplier Name" FROM <inventory table> WHERE "Product Name" =
     'Coca-Cola Can 330ml'`.
  3. When the entity matches MULTIPLE rows (the question is genuinely
     ambiguous — "the Coca-Cola can" matches 6+ products [M]), the loop gets
     the `matched_names` mechanism (`sheet_sql.py:1088-1107` returns names for
     1..10 row results) and the honest answer states the interpretation
     (see #9).
- Plus one READER_SYSTEM line (wholedoc + multifile prompts): "When a table
  has several similar rows (same product family, different size/variant),
  answer ONLY from the row matching every attribute in the question; if the
  exact row is not in your text, do not substitute a similar row — say the
  fact is not in the document."
- Failure class: entity-row confusion in near-duplicate rows (se-001; the
  same class hits "Mighty Mart vs 7-Eleven" product lookups).
- Expected gain: fixes se-001 on both models; protects the lookup stratum
  (4/5 sealed-class, dev probes have the same shape).
- Effort: ~100-150 lines (entity extraction reuse, row-line lookup, veto,
  tests on a synthetic near-duplicate sheet).
- Risk: medium — false vetoes turn right step-0 answers into loops (latency +
  a possible abstain if the loop fails). Mitigate: veto ONLY when the sheet
  lookup found an exact row AND the quote clearly belongs to a different row;
  when in doubt, do not veto. Measure false-veto rate on the golden full tier
  (it has many right lookups that must not flip).
- Measure: paired rerun golden + probe; se-001 must flip wrong→right with the
  quoted row's supplier; golden lookup rows must not flip right→abstain.
- Ticket: NEW. This is the structural fix the handoff's se-001 item points
  at ("answers from the Matcha can row instead of the Coca-Cola row").

### #5 — Loop latency: cheap thinking for tool steps; rescue the final answer  [NEW, cheap, high value]

- Change: `doc_loop.py` 751-761: use `READER_THINKING` (the normal level) for
  tool-PROPOSAL steps and keep `READER_THINKING_CALC` only for the ANSWER
  step — or lower both for proposal steps if the MEDIUM level is the
  bottleneck on Gemini (the bridge hop already proves LOW thinking produces
  verifiable extractions: `doc_bridge.py:267,345`). Also lower
  `max_output_tokens` for proposal steps (a tool call is ~40 tokens; 6000 is
  the calc-answer budget). Separately, fix the two stop paths that waste the
  turn: `doc_loop.py:764-767` returns `error` on a mid-loop relay failure with
  no retry (extend the `DOC_READER_RETRY` idea from `doc_reader.py:1855-1878`
  to ONE loop call, same flag), and `doc_reader.py:1850/1876` computes
  `remaining` once, so attempt 2's timeout is stale — recompute per attempt,
  and add the retry to the `TimeoutError` path too (currently a timeout ends
  the row immediately, 1878+).
- Failure class: `wall_clock` stops on correct work — sl-004 [T]: loop ran
  the CORRECT query (`SELECT ... FROM <7E suppliers> WHERE name = 'Gardenia
  Bakeries'`, true lead time = 1 day [M]) and died at 10.8 s before the
  answer call.
- Expected gain: 1-2 s per turn back on Gemini; a few more `verified` stops
  per run. Cheap insurance for every other fix in this report (all of them
  add at most a check, but they all depend on the answer call FITTING).
- Effort: ~20 lines + timing tests.
- Risk: low. Lower thinking on tool steps only (the verified-quote contract is
  code-checked, not thinking-dependent). If golden WAR moves, revert the
  thinking change and keep the timeout/retry fixes.
- Measure: p95/p99 turn seconds + `stop_reason=wall_clock` count on the
  paired probe/golden reruns, Qwen now, Gemini at the confirmation run.
- Ticket: NEW (neon Q9.4, never ticketed).

### #6 — 390a evaluator: add LARGE (100 cells)  [390a extension, cheap]

- Evidence [M]: function census of the 7-Eleven workbook (15,013 formulas):
  IF 9,438, TODAY 6,220, VLOOKUP 1,955, DATEVALUE 1,555, **LARGE 100**,
  INDEX/MATCH 80 each, SUMIF 57, AVERAGEIF 42, COUNTIFS 42, COUNTIF 20, SUM
  19, SUMPRODUCT 2, COUNTA/AVERAGE 1. Mighty Mart (136 formulas): no
  LARGE/SMALL at all. `SUPPORTED_FUNCTIONS` (`xlsx_formulas.py:51-87`) has no
  LARGE and no SMALL.
- Change: implement `LARGE(range, k)` in the evaluator (sort range values
  desc, k-th; empty range → #NUM!, non-numeric k → error) and add to
  `SUPPORTED_FUNCTIONS`. SMALL: 0 cells in this corpus — skip it (or add in
  the same 30 lines for parity).
- Failure class: the Sales Analysis "top-20 SKUs" columns (the 100 LARGE
  cells) are in `unsupported_column_count` → absent from the materialised
  390a text; any "top seller" question then has no text evidence (SQL could
  still do it via ORDER BY/LIMIT, but step 0 has no text to quote).
- Expected gain: one more complete table in the wholedoc text; de-risks
  top-N questions. SMALL gain today (no gold row is a top-20 lookup in the
  dev sets I checked) — but it is ~30 lines.
- Effort: ~30 lines + unit tests (existing `tests/test_xlsx_formulas_390.py`).
- Risk: low.
- Measure: after re-ingest, `unsupported_column_count` in the 390a
  cover-note drops; probe/golden top-N rows unchanged or better.
- Ticket: 390a extension (handoff §4.5 "LARGE ... add if cheap" — it is cheap;
  SMALL is NOT in the corpus).

### #7 — DOCX tables into the SQL lane (sl-018)  [NEW, medium, high value]

- Evidence [M]: `7-11_Branch_Directory.docx` has two tables: a 4-row island
  summary (Luzon 48 / Visayas 26 / Mindanao 14 / TOTAL 88) and an 88-row
  branch table with columns `#, Branch Name, Store Code, City / Region,
  Branch Manager`. Exactly **9** rows contain "Metro Manila" — the true count
  the model keeps getting wrong (10 and 8 were spoken across runs). The docx
  is small enough that step 0 sees ALL 88 rows (wholedoc) — this is pure LLM
  miscounting over an 88-row table, not a window problem. And the SQL lane
  does not see docx tables at all: `sheet_sql.py:31`
  `SPREADSHEET_EXTENSIONS = {.xlsx, .xlsm, .csv, .tsv, .xls}`, and the ingest
  gates on exactly that set (`ingest.py:561, 1248`).
- Change:
  1. `sheet_sql.py`: new `_extract_docx_tables` — parse `word/document.xml`
     `w:tbl` (docindex already has the full table-row/cell machinery,
     `_collect_docx_table_rows` 960+ / cell text extraction — reuse it,
     including gridSpan handling), one table per `w:tbl`, sheet names
     "Table 1"/"Table 2", rel_key = the docx path.
  2. `ingest.py:561,1248`: admit `.docx` files with at least one table
     (≥ `MIN_TABLE_DATA_ROWS`) into the side DB.
  3. Cards get the usual `_build_card_text` (distinct "City / Region" values
     include "Marikina (Metro Manila)" etc., so the model can even sanity-
     check without SQL).
- Failure class: table/list counts in DOCX (sl-018 class) — deterministic
  `SELECT COUNT(*) FROM ... WHERE "City / Region" LIKE '%Metro Manila%'`
  = 9, vs the model's 10/8.
- Expected gain: converts the docx count stratum from "model counts 88 rows"
  to "SQL counts"; the island-summary table also becomes a cross-check
  (48+26+14=88) the model can quote.
- Effort: ~80-120 lines (reuse docindex parsing; the grid→table path,
  `_grid_to_sheet_table` 505-583, already exists).
- Risk: low-medium. Docx tables are noisy (merged cells, captions); the
  existing header-detection guards (`_find_header_index` 459-479) apply. A
  garbage table in the cards costs prompt tokens — cap tables per file (e.g.
  3) and rows (existing MAX limits).
- Measure: re-ingest probe corpus; `sheet_cards` must gain the branch table
  (88 rows, 9 Metro Manila via a read-only SELECT); paired rerun — docx count
  rows must answer 9; decoys unchanged.
- Ticket: NEW (handoff §4.5 raises it as a question — the data says do it).

### #8 — Diagrams: recover the 3 missed chair edges with marker-aware snapping  [391 fix, medium]

- Root cause, verified to the PDF object level [M]: `UAI_Org_Chart.pdf` page 1
  has 22 boxes; the extractor (current v2/main, run in memory) emits 18 edges —
  exactly the "3 dept-chair parent edges" the handoff names. The 5 row-1
  chairs that DO connect (AI Systems, Machine Learning, Intelligent Systems,
  Data Analytics, AI & Society) each have a full bottom-elbow chain in the
  content stream: branch vertical (y 357.8-438.7) + elbow horizontal (y≈437.5)
  + a 7pt filled arrow-dot at the chair's bottom edge (y 353-360) + spine. The
  3 that DON'T (Embedded & Edge AI, Quant. Methods, AI Ethics & Policy) are
  drawn in a different style: a horizontal bar at y≈264 from the dean's spine
  to the chair's center, ending in a 1pt stub, with a 7pt filled dot in the
  gap ABOVE the box (y 257-264). The chain endpoint (the stub, y≈263) is
  ~8pt from the box's top edge (y=271), but `DEFAULT_SNAP_TOLERANCE = 6.0`
  (`pdf_diagram.py:20`) — the endpoint never snaps to the box, so
  `_build_connectors`/`_resolve_edges_and_nodes` drop the edge. (The 7pt dots
  are currently discarded: closed fill squares fail `_is_box_candidate`'s size
  floor and never reach the connector branch, 1734-1759.)
- Change: in `pdf_diagram.py`:
  1. Collect small filled squares (≈4-10pt, fill mode 1) as "pointer
     markers" alongside `arrowheads` (they are the arrowheads in this
     document's style).
  2. Endpoint attachment: a chain endpoint attaches to a box when it is
     within `snap_tolerance` of the box edge, OR within `snap_tolerance` of a
     pointer marker that is itself within `snap_tolerance` of a box edge on
     the same axis (stub axis = vertical here). That bridges exactly the
     8pt stub→dot→box path.
  3. Do NOT raise `DEFAULT_SNAP_TOLERANCE` globally: the flowchart page 2 has
     node rows ~17pt apart (bboxes 739-765 vs 704-730 [M]); a 12pt blanket
     tolerance would mint false edges there.
- Failure class: org/flow reasoning rows that need the missing parent edges
  (the "who does X report to" / chair-parent questions; sl-019 hit without
  edge reasoning in the baseline and should not be counted).
- Expected gain: org chart 18 → 21 edges; the 3 chair rows become answerable
  from "Diagram connections" text.
- Effort: ~60-100 lines + a regression test over the two me4 PDFs (pinned
  expected edge sets) — the tests can re-parse the PDFs from the source zip
  like I did here.
- Risk: medium (this is geometry code touching every diagram). Mitigate with
  the 391 ticket's existing gate: edge precision ≥ 0.95 on the edge set
  BEFORE flipping the flag on.
- Measure: `extract_diagram` output on both me4 PDFs before/after (org 18→21,
  flowchart edge set unchanged); then the 391 edge-precision gate; then a
  paired rerun of the diagram stratum.
- Ticket: 391 (the missed-edge symptom is its open item; this is the
  root-cause fix + why).

### #9 — Vague asks: stated-interpretation rule + the 403 flag  [403 + NEW, cheap]

- 403 status [R]: already IMPLEMENTED, flag off: `intent_parser.py`
  `doc_intent_counts_enabled()` (486-489, `DOC_INTENT_COUNTS` default off),
  `_is_set_count` → kind `aggregate` (857-859), `_two_entity_comparative` →
  `comparison` (839-840). `aggregate` is loop-eligible
  (`doc_loop.py:158-160`) and the sheet cue `_SHEET_AGG_CUE_RE` (127-132)
  already contains "how many"/"count" — so turning the flag on makes count
  questions loop-eligible (previously `single_fact` → blocked, neon's deadlock
  #1 [N], confirmed against the current parser code).
- Change A (measurement, no code): rerun the paired set with
  `DOC_INTENT_COUNTS=1` ALONE (handoff §4.2 "re-measure 403's intent flag
  alone") to separate its effect from #1-#5.
- Change B (NEW, prompt-only): the interpretation rule. Fable's "How many
  mugs" example [F]: matching-SKUs vs sum-of-qty are both defensible; the
  answer must state which one it chose. Add to the reader/loop prompts: "If a
  counting question is ambiguous (number of rows vs sum of quantities), pick
  the reading that matches the question's noun and SAY it: 'X products (rows)
  — Y units total'." For sheet-backed counts the SQL lane's `matched_names` +
  explicit `COUNT(*)` vs `SUM(qty)` makes both readings cheap, so the model
  can state both.
- Failure class: the 31% vague-blind stratum (8 of 11 baseline abstentions
  were intent-gated single_fact [N]) + ambiguous-count rows.
- Expected gain: with #1-#5 in, the loop is reachable AND can verify SQL
  counts, so 403's routing finally has something to do; expect the vague
  count rows to stop abstaining.
- Effort: A = zero (a run); B = ~5 prompt lines + tests.
- Risk: A: routing change touches every count question — pair on golden (the
  count rows there must not regress); the flag is byte-identical off, so
  rollback is a flag flip.
- Measure: paired rerun with the flag on top of the current tree; tally
  vague_blind + probe; then a second run with flag on + #1-#5 to see the
  interaction.
- Ticket: A = 403 (already queued, just unmeasured); B = NEW.

### #10 — Rubric scoring in the gate (scoring.type=rubric)  [395, medium, defer per plan]

- Status [R]: `ci_gate.py` `score_question_row` (1993-2202) has no rubric
  branch; `must_do` rubric rows fall into the free-form fallback (substring /
  ANLS / token-subset / numeric / judge) — they are scored as if the gold
  string were the whole answer. The hard-set open-ended rows (the `sh-`
  stratum, tier `extended`) therefore get a mechanical partial credit that
  says little.
- Change (when it is built): a rubric branch — every `must_do` bullet is
  checked by the existing judge (`judge_transport`, temp 0, 3083-3108) as a
  yes/no with a short evidence quote; row = right when all must_do pass
  (partial_credit per bullet if the row sets it). Keep the judge-only path
  (Fable's caveat [F]: one hydrogen judge also grades deep-research rows; do
  not let rubric scores drive ship decisions until a second judge sanity pass).
- Expected gain: none on today's dev sets (no rubric rows in probe/vague/edge/
  golden core) — it unblocks the hard/open-ended stratum for the future.
- Effort: ~80-120 lines + judge-prompt tests.
- Risk: judge cost + variance (paid calls → approval/ledger per owner rules).
- Measure: none locally beyond unit tests; a paid confirmation run when the
  hard set is the target.
- Ticket: 395 (queued; Fable says defer — I agree for ship-today).

### #11 — doc+web rows: architecturally blocked  [396-adjacent, expensive, DEFER]

- Verified chain [R][N]: gate skips web rows up front (`ci_gate.py:2939-2948`
  `_is_web_row` → `skipped_web`); `read_documents` is called with no web
  callable (2825-2834); the loop excludes `doc_plus_web`
  (`doc_loop.py:158-160`); `doc_reader.py` vetoes stray `status:"web"` in
  multifile finalize (1244+). Four independent walls.
- Verdict: do NOT spend this week. The hrd rows are the owner's "limit"
  questions and Fable's recommendation stands [F]: decide the SPOKEN
  behaviour now ("a short comparison from the files; the web part only if
  you ask again") and keep them out of the 15 s lane. A short tool-backed
  summary is the only voice-speed path.
- Ticket: 396 (web verification) already queued for later; no new work.

### #12 — Production/gate loop-wiring parity  [NEW, cheap, medium value]

- The two surfaces differ [R]: the gate's loop tools are
  `DbIndex.rank_files` + `file_window_capped(query, per_file 12k)`
  (`ci_gate.py:2780`, `doc_loop.py:1012-1063`), while production
  (`agent_server.py:992-1035`) uses MCP `search_docs(top_k=8)` deduped to 3
  sources for search, and `doc_context` with the query ANCHORED on the file
  name (`f"{rel} {query}"`, retried unanchored) for reads. The SQL lane IS
  wired in production (1030-1035) — so neon's "390b's file list omits
  agent_server" worry is partly stale [N], but the retrieval surfaces are
  still not the same code, so a question can pass the gate's loop and fail in
  voice (rank_files scores file-level best-chunk BM25 + corpus IDF;
  search_docs ranks chunks top_k=8 and dedupes by first hit).
- Change: a parity test — for the dev question sets, run the gate's
  `make_index_tools` closures and the agent_server `_loop_search`/`_loop_read`
  closures over the SAME corpus and assert the same top-3 files and the same
  window text (hash-compare); fix whichever side is worse if they diverge
  (likely: align production's `_loop_read` to `file_window_capped` semantics,
  or align the gate to the anchored query — decide by which ranks the named
  file first more often).
- Expected gain: gate results actually predict voice results (the whole point
  of the gate).
- Effort: ~50 lines of test + a small alignment change.
- Risk: low (test first; change only if the test fails).
- Measure: the parity test itself + one full gate run on the winner.
- Ticket: NEW (neon's parity point [N]; the file-list part resolved, the
  retrieval part open).

### #13 — Spoken-form unit slips  [394-adjacent, cheap, low-medium value]

- Status [R]: `check_spoken_hygiene` (`ci_gate.py:1958-1974`) flags raw URLs,
  `[tool:...]` tags, empty citation leads, raw paths, raw extensions — NOT
  unit slips ("56 units" for a "products" question, "PHP" vs "pesos", "1 day"
  vs "one day" is fine but "1 days" is not). Scoring already strips units
  (`_match_entity_tokens`, 1977-1990), so slips do not fail the gate — they
  just sound wrong to a human.
- Change: (a) prompt line in the reader/loop prompts: "State quantities in the
  question's own unit words ('products', not 'rows'; 'days', not '24 hours'
  unless asked)"; (b) extend `check_spoken_hygiene` with 2-3 cheap regexes
  for the observed slip classes (raw table/column names like `item_status`,
  `t_mighty_mart_...`, `SUP-005`-style codes when the question used the
  plain name) as WARNINGS in `hygiene_issues`, not verdict changes.
- Expected gain: cosmetic/quality; protects the "sounds like a person" bar.
- Effort: ~20 lines.
- Risk: ~0 (warnings only).
- Measure: `hygiene_issues` in `questions_run.jsonl` across the paired reruns.
- Ticket: 394 (spoken hygiene) is queued for the URL/path class; the unit-slip
  class is NEW.

### #14 — Diagram text placement: make "Diagram connections" window-proof  [NEW, cheap, low value on THIS corpus]

- Fact check [M]: the org-chart PDF page 1 is 2,280 chars of text + 3,141
  chars of diagram text ≈ 5.4k total — inside the 12k loop window and the
  550k whole-file cap, so on the current corpus the block is ALWAYS in the
  wholedoc step-0 context and in any full-page window. The risk is real only
  for big PDFs where the diagram's page is one of many and the page's text is
  long: `convert.py` `_attach_pdf_diagrams` (174-203) appends
  `diag.to_text()` to the END of that page's text, and tail-truncated
  windows cut the tail first.
- Change (cheap insurance): prepend the diagram block to the page text
  (head-truncation is rare) and/or emit it as its own passage/chunk headed
  "Diagram connections (page N)" so BM25 can retrieve it independently of the
  box-label chunks. Keep the `truncated` marker semantics honest (diagram
  text is full content, not a partial view).
- Expected gain: none on me4 today; protects 391 from the class of failure
  where the edges exist but the text never reaches the window.
- Effort: ~10-20 lines.
- Risk: ~0.
- Measure: an ingest diff test (page text order) + the existing diagram tests.
- Ticket: NEW (handoff §4.6 raises it as a question; the data says: low
  priority on this corpus, do it as 391 insurance).

### #15 — Schema-card quality for key-value sheets  [NEW, cheap, low-medium value]

- Observation [T/M]: the `Store Info` sheet (a 2-column key-value layout:
  "Store Manager" / "Maria Santos", "Report Date" / "2026-12-04" ...) is
  ingested as a table whose header is the FIRST DATA ROW — the card shows
  columns `report_date` / `col_2026_12_04` with samples that are actually
  other rows' labels (`sheet_cards` row for
  `t_7_11_store_inventory_v2_no_circular_refs__store_info`, read from
  `out/sql-corpus/corpus.db.sheets.db`). The conflict rows (San Juan Corner:
  directory docx says Glenn Borja, Store Info says Maria Santos [baseline
  finding]) live in exactly these key-value sheets, so a garbage card hurts
  the conflict/lookup stratum.
- Change: in `sheet_sql.py` `_grid_to_sheet_table`/`_find_header_index`
  (459-502): when a sheet is 2 columns (or header row has <2 filled cells
  distinct from the rows' shape) AND most rows have exactly 2 filled cells,
  render it as key/value pairs (transpose into a 2-row card: keys | values)
  instead of treating row 1 as a header.
- Expected gain: the Store Info table becomes queryable
  (`SELECT value FROM store_info WHERE key = 'Store Manager'`) and quotable —
  helps the conflict rows (answer must name BOTH sources — the co-retrieval
  half of that fix is neon's [N]; this is the SQL half).
- Effort: ~50 lines + tests.
- Risk: low (only changes the shape of key-value-looking sheets).
- Measure: card text for Store Info in a fresh ingest; a read-only SELECT
  returns the manager name; paired rerun of the edge set (conflict rows).
- Ticket: NEW.

---

## 2. Ideas NOT in the current plan at all (the short list)

1. #1 SQL-answer exemption from the truncation veto — the specific answer to
   "why is a correct SQL result unverified?" (it's the PARTIAL VIEW veto at
   `doc_reader.py:1208-1213` firing on count questions regardless of quote
   source; the SQL text itself is verbatim-quotable,
   `doc_loop.py:967-974`).
2. #2 the SQL quote-contract prompt line.
3. #3 report-date-in-card + date-window semantics line.
4. #4 the row-identity guard (se-001's structural fix — the loop cannot see a
   confidently wrong step 0, `doc_loop.py:371-380`).
5. #5 loop thinking/token budget split + retry gaps (mid-loop relay failure,
   stale `remaining`, no timeout retry).
6. #7 docx tables into the SQL lane.
8. #12 gate/prod retrieval parity test.
9. #13 unit-slip hygiene warnings.
10. #14 diagram-block placement insurance.
11. #15 key-value sheet cards.

(Numbers 7 and 10 of the ranked list — LARGE and rubric — ARE in the plan as
390a-extension and 395; #8 is the 391 open item with its root cause now
pinned to the 6pt snap vs 8pt stub gap.)

## 3. What I would NOT do this week (expensive / over-built for a same-day ship)

- **doc+web unblocking** (#11): four walls, paid-call territory, the rows are
  the owner's limit questions with no voice-speed path. Decide the spoken
  behaviour sentence instead.
- **Global snap-tolerance increase** for diagrams: would mint false edges on
  the dense flowchart (rows ~17pt apart) — do the marker-aware version (#8)
  only.
- **A "sheet_agg deterministic tool" replacing the SQL loop tool** (neon's
  suggestion [N]): the SQL lane already works in-trace (correct COUNT/lookup
  queries, `sheet_sql.py` read-only hardening incl. the sl-007 DQS fix is in
  the tree at `open_readonly_connection`, 1072+); the blockers are
  verification (#1/#2) and latency (#5), not SQL authorship. Keep
  OpenRouter-sql-author as the fallback (`sql_author.py`, `DOC_SQL_AUTHOR`),
  not the default.
- **Multi-agent debate for conflicts**: neon's cross-file co-retrieval + a
  conflict field is cheaper [N]; #15 adds the SQL side. No debate loop.
- **Porter stemming / 392 picker / 393 keep-digging**: Fable's over-built
  list [F] — the 6-file corpus makes routing near-trivial; ship 392-lite only
  if the vague stratum still lags after #1-#5+#9.

## 4. Suggested order and pairing

All of #1-#9 are small enough to land in one pass and must be measured as ONE
paired change (the count stratum needs all of them: routing (#9A) + loop
reaches SQL (already true) + SQL answers survive verification (#1/#2) + fit
the budget (#5) + correct date windows (#3)).

1. Land #1, #2, #3, #5, #13b (prompt/hygiene lines) — one PR, all behind the
   existing flags (`DOC_LOOP`/`DOC_SHEET_SQL`), Qwen paired rerun first
   (probe + vague + golden full + edge), then the Gemini confirmation run the
   plan already requires (WAR ≤ 0.12, no decoy answered).
2. Land #4 (row-identity guard) + #6 (LARGE) + #15 (key-value cards) — second
   PR; #4 is the only one with a real false-veto risk, so it gets its own
   paired run on the golden full tier before it ships.
3. Land #7 (docx tables) + #8 (diagram marker snap) + #14 — third PR, each
   with its own ingest-level regression test; #8 goes through the 391
   precision gate (≥0.95) before the flag flips.
4. #9A (403 flag measurement) runs alone first, then on top of #1.
5. Sealed sets: ONE run at the very end, as the check the baseline doc
   defines — never as a tuning target.

Per-run measurement (free, Qwen, per the baseline recipe): copy the corpus
into `out/NAME`, run `scripts/ci_gate.py --stage questions --reuse-corpus
--answerer qwen --tier all --golden eval/<set>` with
`CI_GATE_BUDGET_S=15` and the flag map, tally `out/NAME/questions_run.jsonl`
(verdict + `loop.stop_reason` + `sql_queries`). The pass bar per owner rule:
a win on the target stratum with ZERO right→wrong flips anywhere in the
paired sets.

## 5. Uncertainties (honest list)

- The exact veto reason for each B-variant `unverified_answer` row was not in
  the saved artifacts (no per-reply traces in `out/sqlB-*`); #1's mechanism is
  verified at the code level (the veto has no SQL exemption, 1208-1213) and is
  consistent with every observed stop, but a one-line debug log in the guard
  (record which check vetoed) is worth adding to make the next diagnosis
  cheaper — that log is a 5-line test-side addition, not a behaviour change.
- #4's entity extraction is the fuzzy part: I assumed the parser's existing
  entity list covers "the Coca-Cola can"-style partial names well enough to
  trigger the row lookup; it needs a quick offline pass over the probe
  questions to confirm coverage before the guard's threshold is set.
- Gemini latency numbers for #5 are inferred from the 15 s budget + trace
  loop times (10.8 s for 3 calls + step 0 [T]) — the confirmation run is the
  real test.
- Nothing here touches the OCR path, the failover path, or the ledger; all
  estimates are local-math, no paid calls were made for this report.
