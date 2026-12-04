# Second opinion on the 2026-12-04 plan (Fable)

Read-only. No paid calls, nothing committed. Tags: **[V]** = I checked it in the repo or the zip myself; **[A]** = my judgement.

Files read:
- `docs/TICKET-QUEUE-2026-12-04.md`
- `eval/me4zip_probe/{NOTES.md,questions.jsonl,questions_hard.jsonl}`
- `docs/tickets/385-cards-v2-golden.md`
- `exp/h388:docs/tickets/388-deep-retry.md` and `388b-deep-retry-wiring.md`
- `docs/research/vague-asks-neon-2026-12-04.md` (verdict and autopsy)
- the scaffold A/B verdict lines
- the `EVAL-hydrogen.md` scorecards in `deep-research-probe{,-qwen1,-v2,-voice2}`

I also inspected both workbooks in `~/me4-sources/me4.zip` with openpyxl, using the repo `.venv`. The copy was extracted to my scratchpad, not the repo.

## 0. Where the repo contradicts the summary

1. **"Gemini loop stack ~72–83% after alignment fixes."** [V] The only full Gemini run is 72.3% (rescored), and it was made *before* the alignment fixes (b603777). After the fixes there is only an 8-row diagnostic. 83.1% is **local Qwen** (`gate-full-on2`).
   - No Gemini default-config run exists, so the loop stack's gain *on the production model* has never been measured (385: "the paired effect of the loop stack on Gemini is not measured").
2. **Budget.** [V] 385 still says "production default stays `DOCS_READER_BUDGET_S=10`". The queue says 15 s is done, and the release recipe sets 15. One of the two documents is stale.
3. **"~14,800 formulas."** [V] The real count is **15,013, and all 15,013 are uncached**: 7-Eleven has 14,877 (Inventory 13,995) and Mighty Mart has 136.
   - The 7-Eleven functions are IF 9,438, **TODAY 6,220**, VLOOKUP 1,955, DATEVALUE 1,555, then INDEX/MATCH/LARGE/SUMIF/AVERAGEIF/COUNTIFS and a few others.
   - The Dashboard says "Report date: 2026-12-04 … recalculates automatically each day the file is opened."
4. **Failover latency.** [V] The OpenRouter path for the *same* model lost 5 rows to timeouts with the loop (385: 9 timeouts at 10 s). On demo day the failover path will be slower than anything gated so far.

## (a) What is wrong, missing, or over-built

1. **Over-built for ship-today:**
   - 388/393 keep-digging: background stage, 60 s cap, a notices queue, cue detection, and 7 failing tests that hydrogen fixed partly by changing a test's decoy question.
   - 391 diagram edges from vector paths.
   - 395 rubric judge.
   - 396 web verification.
   - 392's porter stemming and normaliser. These are global ranking changes, and with **6 files** routing is close to trivial.
2. **Missing: a blind question set over me4.zip, written before 390 is tuned.** The 16 probe rows were written by the people building the fixes and are the acceptance gate for 390a/b and 391. That repeats the 331→332→333 mistake on the file the professor will actually use. Ticket 399 should cover me4.zip only, about 25 rows written by someone who has not seen the probe, *before* 390 lands.
3. **Missing: the TODAY() policy.** 6,220 formulas depend on the date, including Days to Expiry, Expiry Status, and the Dashboard's Expired / ≤7d / ≤30d counts. "TODAY = ingest date" gives answers that differ from the grader's Excel if the grader opens the file on a different day.
   - Evaluate with the workbook's stated report date (2026-12-04).
   - Speak date-dependent answers with "as of <date>".
   - Gold for date-dependent rows must name the date.
4. **Missing: an ambiguity rule for vague spreadsheet asks.** "How many mugs" can mean the number of matching SKUs or the sum of Total Qty, and with or without other mug products. The answer should state its interpretation ("Mighty Mart has one mug product, the Hallmark Mug, with 56 units"), not pick one silently.
5. **Measurement:** [V] the golden full tier has been tuned against repeatedly (alignment fixes, scorer fixes, budget sweep). 83% is in-sample. Quote it as "dev", not as the expected accuracy.
6. **100+ unpushed commits** [V, per the summary]. A disk or worktree accident loses the release. Push to a private backup branch now (owner's word), separate from the release push.

## (b) Spreadsheets: SQL-first or something simpler?

**Do the evaluator first; it has the best value per hour.** [V for the formula mix; A for the rest]
- The column formulas are one simple pattern per column: arithmetic, IF, DATEVALUE − TODAY, VLOOKUP into Suppliers.
- The Dashboard and Categories formulas are SUM / COUNTIF / SUMIF / AVERAGEIF / COUNTIFS / SUMPRODUCT over whole columns.
- Materialising the per-row columns and writing the **Dashboard and Categories values back into the parsed text** makes the KPI questions plain lookups in the existing text lane, with no tool call. Examples: total stock value, out-of-stock SKUs, expired SKUs, per-category rollups.
- Scope 390a to the functions above. Leave INDEX/MATCH/LARGE on the Sales Analysis and Reorder sheets as "not evaluated" and flagged, rather than chasing ~40 patterns.

**Then a structured aggregate tool, not free SQL.**
- Have the model emit a JSON spec, for example `{op: count|sum|avg|min|max|argmax, column, filters:[{column, op:=|contains|<|>, value}], file}`. Validate the columns against the real headers and execute it in Python over the materialised rows.
- Reasons:
  - Flash-Lite and Qwen produce JSON-schema output more reliably than correct SQL against quoted multi-word headers ("Stock Value (PHP)").
  - There is no SQL parser or allowlist to secure.
  - Errors are interpretable: unknown column → abstain.
  - Memory is trivial (about 1,500 × 35 values).
- Keep SQLite as storage if it is convenient, but don't expose SQL to the model.

**Traps:**
- *Two stores, the same schema.* The tool must require `file`, and the answer must name the store. If the question names neither store, answer both, or say which one was assumed.
- *Text lane vs tool disagreement.* On files over N rows with an aggregate cue, the tool result wins, and the text reader may not state counts or totals for those sheets.
- *`contains` matching inflates counts.* "Mug" matches "Mug Cake"; the 222-vs-56 incident is the warning. Return the matched row names (up to 5) with the result so the answer can say what it counted.
- *Empty result.* Abstain only when the filter value is absent from that column. Otherwise "0" is a real answer, for example "out of stock: 0".
- *Do not let the 60k text window answer aggregates at all.* "Gemini guessed 11, truth 40" is exactly the kind of confident wrong answer that hurts most.
- *pandas in a sandbox* adds dependencies, memory and a code-execution attack surface for no gain over the spec. *Window plus a count tool* is a subset of the spec.

## (c) Order, and what to cut or defer

1. Back up the commits (push to a private branch), then write the me4.zip blind set (about 25 rows, Sonnet, sealed). Both are cheap.
2. **390a** materialisation, with the Dashboard and Categories values written into the text. Gate it on the probe as dev and the blind set once.
3. **390b** as the structured aggregate tool, with the store-scoping and interpretation rules above.
4. **392, reduced:** only the post-miss catalog picker (one call after a miss; with 6 files the catalog is tiny) plus format-twin demotion. Defer porter and the normaliser.
5. Spoken-form guard (394): number and unit sanity. Small and visible.
6. Pi rehearsal (398) with the real zip, including the failover path on the loop.

**Defer, behind flags OFF:**
- 393 keep-digging.
- 391 diagram edges. A wrong edge in an org chart is a confident wrong answer about people; ship it only if every edge of both diagrams is checked by hand.
- 395 and 396.
- The deep-research probe (250 s per answer is not a voice turn).

## (d) Risks not on the list

- **Gemini on the loop is unmeasured after tuning, and the failover is slower still.** The 15 s budget was chosen on local Qwen, whose latency differs from both production paths. One paid confirmation run (full tier plus me4zip plus decoys) is the most important spend of the day.
- **Voice UX:** 15 s of narration ("checking…") on a hard ask is acceptable once. Keep-digging adds "Update:" speech arriving while the professor asks the next question; a late update can also be wrong.
- **Decoys under deep mode:** 8 steps over 60 s with the parser gate skipped gives many more chances to find a verbatim quote that sounds supportive. Decoy safety is measured only on 11 decoys at stage 1, plus the stage-2 sim.
- **Judge reliability:** a single hydrogen judge grades both the deep-research reports and the rubric rows, and its web "VERIFIED" marks come from search summaries. Don't use rubric scores to make ship decisions today.
- **hrd-001..005** are the owner's "limit" questions, and the professor may ask that style. There is no voice-speed path for them except a short tool-backed summary. Decide the spoken behaviour now: for example, "a short comparison from the files, and the web part only if asked".
- **Date drift:** TODAY()-based answers change daily; see (a)3.

## (e) What ships in this push

**Default ON** (measured, 0 regressions, decoys 0/11 on Qwen, plus the 774a1e2 fix):
- wholedoc + DOC_MULTIFILE + DOC_LOOP + DOC_BRIDGE_HOP
- the 60k window fix
- the OpenRouter failover
- 390a (deterministic, with the stated date) if it passes the blind set
- 394

Turn the stack ON only after one Gemini confirmation run of the full tier plus me4zip shows no WAR above 0.12 and no decoy answered.

**Behind flags, OFF:** 390b (until the blind set and decoys pass), 392 picker, 393 keep-digging, 391 diagrams, porter.

**Rollback:** 1421c7c, as written.
