# Ticket queue, 2026-12-04 (revised after the real test file `me4.zip`)

Supersedes the open rows of `docs/TICKET-QUEUE-2026-12-03.md`. Owner decisions today: the paired Gemini frozen/flags-off baselines are DROPPED (the
Qwen difference is already large); vague asks are the top quality priority; "keep digging" (388) should ship; the budget for a hard document
turn is 15 s (done); "hard" questions (comparisons, web+document, org/curriculum transformations) go into the gold set to tune the harness.

## 0. What the real test file changed
`~/me4-sources/me4.zip` = 6 real files (+ 6 macOS junk files the ingest skips): two ~1 MB inventory workbooks (7-Eleven, Mighty Mart; ~1,500 SKUs each,
~1,116 shared product names), a 7-Eleven branch-directory docx, an org-chart pdf, a curriculum pdf and a course-flowchart pdf. Ingest: 6/6 ok, 3,218
chunks, 6.8 s, 88 MB. Probe (16 rows, `eval/me4zip_probe/`): local Qwen 10/16, Gemini 10/16 (same failures). Findings:
1. FIXED (774a1e2): a page-less file above 550k chars returned NO context, so every spreadsheet question abstained (8/8) -> 60k-char best-chunk window.
2. The 7-Eleven workbook has ~14,800 formulas with NO cached values (9 computed Inventory columns, Dashboard, Categories, Sales, Reorder, Cycle Count,
   Deliveries lookups); Mighty Mart has ~136 on Dashboard/Categories. Formula-derived questions (total stock value, out-of-stock SKUs) are unanswerable.
   Formulas are ONE pattern per column -> infer once, apply to all rows.
3. Aggregates over ~1,400 rows cannot be answered from a text window (Gemini guessed 11, truth 40; Qwen wrong on max stock value). Needs computation.
4. Diagram PDFs: text extraction already holds all the text (OCR adds only noise); the ARROWS/edges are vector paths (org chart 96 paths, flowchart up to
   228) and are lost. pd-003 ("what comes before NLP"): routing ranks the flowchart first (no prerequisite text); the curriculum states AI 203.
5. Near-duplicate topical files (two stores; flowchart vs curriculum) -> cross-file confusion on vague asks ("how many mugs" -> 222, truth 56).
6. Hard questions added to the gold set: `eval/me4zip_probe/questions_hard.jsonl` (5 rows, rubric; web facts PENDING VERIFICATION).

## 1. Queue (today) - lanes run in parallel, hydrogen (agy) implements, orchestrator tests and gates
Legend: H = hydrogen (agy hydrogen-high), Q = Qwen (free gate/eval), O = orchestrator, S = blind Sonnet writer, W = web-capable agy for verification.

### P0 - needed for the real test file
| # | Ticket | Scope | Files | Gate / acceptance | Owner | Depends |
|---|---|---|---|---|---|---|
| 393 | Land "keep digging" (388a/b) on v2/main | merge exp/h388 (2 commits) behind `DOC_DEEP_RETRY`; fix the flag-on stage-1 wording change (gld-002: the partial-contract note changes the answer tail); re-run gate-388 | agent_server.py, doc_reader.py (prompt note), tests | golden full tier Qwen 15 s: 0 stage-1 regressions on re-run, decoys 0 answered in prelim AND final, staged converts > 0, flag-off byte-identical; one Gemini confirmation (approval) | O + H | - |
| 390a | Formula inference + materialisation at ingest | per column: normalise formulas to relative form, check the column agrees, parse once, translate to an expression/computed column (COUNTA/COUNTIF/SUM/SUMIF/SUMPRODUCT/AVERAGE/VLOOKUP/IF/DATEVALUE/TODAY/arithmetic); fill uncached cells; unsupported pattern -> flagged, never guessed; `TODAY()` = ingest date, labelled | readers.py (xlsx), new `xlsx_formulas.py`, side table | me4zip se-002/se-003 right; a formula-free workbook byte-identical; 14.8k formulas -> ~40 patterns; unit tests incl. an unsupported function | H | - |
| 390b | `sheet_query` SQL tool over ingested sheets | side SQLite table per (file, sheet), typed columns, header-row detection, Field Guide text as column descriptions; read-only `SELECT`, allowlisted tables, 50-row cap, 2 s timeout; loop tool after a step-0 miss on a spreadsheet + aggregate cue; the answer must equal the result, SQL + rows are the cited evidence; empty result -> abstain | ingest.py/dbindex side table, doc_loop.py tool, prompt note | me4zip mz-002/mz-003/mz-004 right, hrd-001 judged, decoys still refused, golden 0 regressions, p95 <= 15 s | H | 390a (shares the side table) |
| 391 | PDF diagram -> graph text | `pypdfium2` text boxes = nodes, connector paths = edges (endpoint proximity), emitted as "A -> B" lines in the file's chunks; deterministic, no model; raster diagrams stay out (vision gated) | new `pdf_diagram.py`, readers hook | pd-003 right from the flowchart edges; org-chart parent-child edges present; text-only PDFs byte-identical | H | - |
| 392 | Vague / single-fact miss path (neon 395 #1-#3) | post-miss catalog-guided file picker (model picks 1-3 stems from the compact twin-deduped catalog; never rewrites the user's words), ungated by the intent parser; `DOC_CANONICAL_TWINS` (csv over raw json, tabular headers); deterministic query normaliser (demonyms, spoken numbers/years, `porter` stemming) | doc_loop.py, dbindex.py, corpus.py/fts5.py, intent_parser.py | blind vague set 31% (diagnostic only) up AND golden full tier 0 regressions AND decoys 0 AND easy-question latency unchanged; fresh held-out set (T399) for the final claim | H | 393 (same files as 388a) |

### P1 - production hygiene (parallel, small)
| # | Ticket | Scope | Owner |
|---|---|---|---|
| 394 | Spoken-form guard | big numbers spoken as words/rounded ("15953423.9 million" unit slip), unit/magnitude sanity on answers and on web figures (factor-of-ten error seen on ABHA 9.3 vs 93 crore) | H |
| 395 | Rubric judge harness | script that runs the librarian-method judge (per-key-point labels, five metrics) on rubric rows incl. `hrd-001..005`, with: unverifiable claims counted separately, primary-source URL required for VERIFIED, second-judge re-check of a random 10 claims | O + H |
| 396 | Verify the web facts of the hard rows | web-capable agent fills/verifies `hrd-002..005` rubric web items (analog NLP courses, SRPs, UP Diliman curriculum and officials) with URL + date; unverifiable -> removed | W (neon/hydrogen) |
| 397 | Test-suite hygiene | fix or waive `test_docs_miss_fallthrough_is_logged`, `test_relative_corpus_baby_onit_resolves_to_repo_root`; de-flake `test_named_file_perf` | H |
| 398 | Pi rehearsal with the REAL zip | ingest me4.zip on the Pi (expect ~7 s, <100 MB on this host), the 16 + 5 questions by voice, p50/p95, memory, DOC_NARRATION on; failover live test (P3) | owner + O |

### P2 - validation and release
| # | Ticket | Scope | Owner |
|---|---|---|---|
| 399 | Fresh held-out blind vague set | 56 rows (44 answerable + 12 near-miss decoys) incl. spreadsheet/diagram asks from the zip, SHA-sealed, never tuned on | S |
| 400 | Release | flags recipe (`DOC_LANE=wholedoc DOC_MULTIFILE=1 DOC_LOOP=1 DOC_BRIDGE_HOP=1 DOC_DEEP_RETRY=1 DOCS_READER_BUDGET_S=15 DOC_NARRATION=1`), rollback to `1421c7c`, changelog, push `v2/main` (100+ local commits) ON THE OWNER'S WORD | owner + O |

DROPPED today: paired Gemini frozen / flags-off baselines (owner decision); routing v2 + cards v2 (negative on the golden core); LLM query rewrites (ticket 345, 12/12 negative).
PARKED: clarifying-question fallback (design in neon 395 section 3: assume-and-state, one binary question only on a genuine collision) until 392 lands.

## 2. Order and lanes
Lane A (hydrogen): 390a -> 390b (producer/consumer, sequential). Lane B (hydrogen, second slot): 391, then 393 fix-ups, then 392 (after 393 merges).
Lane C (Qwen, free): gates for every landing: golden full tier paired vs the previous commit; me4zip probe (16 rows); blind vague set (monitor only).
Lane D (blind Sonnet, background): 399. Lane E (web agy): 396. The orchestrator tests, formats, merges and runs the gates; hydrogen does NOT run tests (headless shell denials end its run).
Every landing needs: 0 right->wrong or right->abstain on the golden full tier (re-run a flipped row 2-3 times before calling a latency/noise regression),
decoys 0 answered, `WAR_clean` <= 0.12, p95 <= 15 s, flag-off byte-identical where a flag is added.

## 3. Spend
Free (Qwen) for development. One Gemini confirmation after P0 lands: full tier + me4zip probe + hard rows, about $0.55-0.75 (ledger 2.84; cap = ledger + 1.00). Needs approval.
