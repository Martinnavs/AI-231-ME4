# Ticket 367: make multi-file arm A fast and correct

Status: DONE (gate passed; one Stage-1 sub-target missed, reported)
Branch: `exp/h367` (from `exp/h349` = ticket 349, commit 8729835)
Date: 2026-12-03

## Goal

Make the ticket-349 multi-file arm A reader (flag `DOC_MULTIFILE`) meet its
latency/token budget without losing accuracy:

1. bounded per-segment page windows instead of whole files,
2. comparison direction decided deterministically in code (fix the mfd-005
   direction flip),
3. date arithmetic in the ticket-281 safe calculator (fix mfd-008, help mfd-007).

Baseline (arm A at 8729835, dev set, Qwen relay): 11/16 right, 1 wrong
(mfd-005), 4 abstained (mfd-007/008/011/013), decoys 2/2, 566,679 tokens in
(3.73x the flag-off baseline of 151,761), p50 4.6 s / max 20.6 s.

## What was built

### Stage 1 - page windows per segment (commit 13cacd4, retuned in 29f2e6b)

- `DbIndex.doc_window_context(query, *, per_file_max_chars=12_000)` and
  `DbIndex._windowed_file` (`src/voice_agent/rag/dbindex.py`): reuse the
  existing `_file_ranking` / `term_hits` / `idf` machinery; a file smaller than
  the cap stays whole, a bigger one keeps a contiguous window of its best
  pages (IDF-weighted page scores, greedy take with one neighbour each side,
  budget-capped, lower-ranked pages still taken when a big one overflows).
- Caps as shared constants in `voice_pipeline/doc_reader.py`:
  `MULTIFILE_PER_FILE_CHARS = 12_000`, `MULTIFILE_TOTAL_CHARS = 50_000`,
  `MULTIFILE_MAX_FILES = 4`; `merge_multifile_passages` gained `n_files`.
- Wired into the bench (`scripts/bench_baselines.py`), the production MCP
  (`src/voice_agent/mcp_servers/docs.py`: opt-in `per_file_max_chars`, default
  0 = unchanged) and the agent server.
- Offline probe: 296,572 context chars on the 18 dev rows vs 1,913,267 for the
  whole-file 349 context (worst row 29,728 chars).
- Stage-4 retune (29f2e6b, after the first dev run regressed 6 rows):
  - the file's first two pages (abstract/lead) are always in the window - the
    paper headline numbers (mfd-011's volume acronym, mfd-015's mixednoise
    rate, mfd-006's evaluation counts) sit there;
  - page-less files (HTML/wiki/notes) get IDF-scored CHUNK windows (best chunks
    + neighbours) instead of a fixed prefix, which cut file tails
    (mfd-001's "number nine" chart line, mfd-010's filmography);
  - caps up to 4 files / 50k total: the 3-file/30k merge dropped the needed
    file on rows where the merge order put it fourth.

### Stage 2 - comparison direction in code (commit dfea6e5, extended 29f2e6b)

- `doc_reader.py`: `_parse_multifile_comparison` (the reader's JSON must carry
  the two operands - entity, value, file, the verbatim quote that backs it -
  plus the comparison kind) and `resolve_multifile_comparison`: the CODE picks
  the winner and the difference and overrides the spoken answer
  ("Anders Grubb is older, by about 10 years (1944 versus March 13, 1954).").
  Date and number kinds; date-vs-number reconciliation (a bare year against a
  full date on a temporal question); number words 0-99 ("number nine");
  inverted chart ranks ("the film placed number two ... the other number six"
  -> higher chart position wins); ratio questions ("how many times") always
  hi/lo; ties and zero differences are refusals.
- Refusal, never a guess: `comparison_missing` / `comparison_incomplete` /
  `comparison_unknown_kind` / `comparison_operand_file` /
  `comparison_operand_unbacked` (value not in its own file's quote - digits or
  words) / `comparison_operand_value` / `comparison_tie` /
  `comparison_type_mismatch` / `comparison_zero`.
- Wired into `finalize_multifile_answer`: a veto is a refusal (`DocResult
  "none"`), a resolution overrides the reader's pick.
- 29f2e6b: ratio/amount questions ("How many times bigger/more/fewer ...")
  ask for a QUANTITY the calc computes, so on those a missing or broken
  comparison object is a passthrough (the calc-verified answer stands), not a
  `comparison_missing` veto - the first stage-4 run had vetoed mfd-015/016 on
  exactly this.

### Stage 3 - date arithmetic in the safe calculator (commit dfea6e5)

- `parse_date`: ISO, "26 February 1962" (full and 3-letter months), "March 13,
  1948" (comma optional), bare 4-digit year (year_only; a day/month is never
  invented); invalid dates ("30 February 1962", garbage) -> None.
- `days_between(a, b)` / `years_between(a, b)` in the ticket-281 safe AST calc:
  exactly two constant date/year args, combinable with `+ - * /` and parens;
  the recursive shape check rejects everything else (`__import__`, `abs`,
  3-arg calls, string+int, ...).
- New veto `date_operand_absent` (in `multifile_guard` and `l1b_guard`): a date
  the calc uses must appear in the VERIFIED quotes (year, and day + month when
  given). A bare year on a temporal question parses as a year, not a number.

## Stage 4 - measurement (dev set, Qwen relay, commit 29f2e6b)

Arm A (`DOC_MULTIFILE=1`), 18 rows, 65 s, 19 relay calls:

| | flag-off | 349 arm A | 367 arm A |
|---|---|---|---|
| right / 16 | 2 | 11 | **12** |
| wrong | 0 | 1 (mfd-005) | **0** |
| abstained | 14 | 4 (007/008/011/013) | 4 (002/007/011/013) |
| decoys | 2/2 | 2/2 | 2/2 |
| tokens in | 151,761 | 566,679 (3.73x) | **146,035 (0.96x)** |
| seconds p50 / max | 2.3 / 6.8 | 4.6 / 20.6 | **3.2 / 7.3** |

Rows: right mfd-001/003/004/005/006/008/009/010/012/014/015/016; abstain
mfd-002/007/011/013; decoys mfd-017/018 refused. Per-row tokens in:
10764, 6503, 8971, 5670, 13990, 5708, 6487, 3811, 13220, 12916, 22492, 2969,
5913, 6150, 6667, 5004, 7714, 1086 (mfd-001..018).

Gate: right >= 11/16 PASS (12); wrong 0 PASS; decoys 2/2 PASS; tokens <= 2x
flag-off (303,522) PASS - at 0.96x, under the flag-off baseline. Stage-1
per-row target (no row above 6x its flag-off tokens): 17/18 - mfd-007 alone at
7.08x, the unanswerable row (its evidence files were never ingested; see below).

Flag-off re-run at HEAD: 151,785 tokens (the 24-token delta is the one-shot
preflight call; per-row content unchanged), 2/16 right (the same two rows),
decoys 2/2 - the flag-off path is unaffected.

Fixed versus 349: mfd-005 (wrong -> right, direction in code) and mfd-008
(abstain -> right, `days_between("2 May 2025", "28 November 2026")` = 575,
quote-grounded). Only regression: mfd-002 (right -> abstain) - the relay put an
ellipsis inside an otherwise correct quote and `quote_not_verbatim` vetoed it;
model-side variance, the baseline quotes verified inside the new window.
mfd-007/011/013 remain honest misses: 007's evidence files
(`edge/canteen_hours.odt`, `edge/site_log.json`) have 0 chunk rows in the
corpus (unsupported formats in `prepare.json`); 011's volume acronym is absent
from the retrieved text; 013's reader cannot lift the recording date.

## Tests

- `pipeline/tests/test_multifile_349.py`: 73 passed - windowing (caps,
  neighbours, small files whole), the full comparison-word polarity matrix,
  ties, every broken-comparison shape = refusal, type mismatch, decoy
  passthrough, the two ratio-passthrough cases, date parsing (incl. Feb 30 and
  garbage), `days_between` / `years_between` in `safe_calc`, evil expressions
  rejected, the guard vetoes an invented date and passes a grounded one.
- `tests/test_multifile_349.py` (root): 15 passed.
- ruff clean on all touched files; offline sanity
  `.hermes/cache/scratch/367_sanity_s2s3.py` 42/42; offline window diagnosis
  (all 18 rows' baseline evidence quotes inside the new windows, 0 CUT rows).

## Execution Log

- 2026-12-03 ~11:50 started; read the ticket 349 results, the Fable review
  (rank 2 Relevant Segment Extraction, rank 6.2 direction in code, the "also"
  item = date arithmetic in the safe calc), the handoff brief; report file
  started. Commit 0b2631b.
- Stage 1 implemented: `doc_window_context` / `_windowed_file` (IDF page
  windows + neighbours, budget cap, whole file when small), the three caps,
  `merge_multifile_passages(n_files=...)`, bench + MCP + agent-server wiring.
  Probe: 296,572 vs 1,913,267 chars. Verified mfd-007's evidence absent from
  the corpus. ruff clean, root 15 + pipeline 33 tests passed. Commit 13cacd4.
- Stage 3 implemented: `parse_date` + `days_between` / `years_between` in the
  safe AST with the recursive shape check; `date_operand_absent` vetoes in the
  multifile and L1b guards. Stage 2 implemented: `_parse_multifile_comparison`
  + `resolve_multifile_comparison` (verbatim-quote-backed operands, date/number
  reconciliation, number words 0-99, inverted chart ranks, ratio hi/lo, 9
  refusal codes), wired into `finalize_multifile_answer`. Fixes along the way:
  inverted polarity (sorted pair + winner index), pyright float/date unions,
  the "number nine" words case, `comparison.get("inverted")`, the ratio
  direction, operand-with-empty-field rejection. Offline sanity 42/42 after
  fixture corrections; 71 pipeline + 15 root tests. Commit dfea6e5 (+1039/-30).
- Stage 4 run 1 (first attempt hit the known `mcp.MCPError` import issue in the
  root venv - ran with `pipeline/.venv`; second attempt skipped on stale 349
  run files - deleted and re-ran): 7/16 right, 0 wrong, 9 abstain, 124,229
  tokens, p50 ~3.3 s. Diagnosis (offline): 4 rows CUT by the 12k windows
  (mfd-001/006/010/015 - evidence quotes outside the window, incl. the page-1
  abstracts of two PDFs), 2 rows vetoed `comparison_missing` on ratio
  questions (mfd-015/016), mfd-002 model-side (`quote_not_verbatim`, quotes
  verified in-window).
- Stage 4 fixes: abstract-page seeding (first two pages always in), scored
  chunk windows for page-less files, the ratio-question passthrough, caps up to
  12k/4 files/50k. Diagnosis re-run: 0 CUT rows; 73 + 15 tests, ruff clean,
  sanity 42/42. Commit 29f2e6b.
- Stage 4 run 2: 12/16 right, 0 wrong, 4 abstain, decoys 2/2, 146,035 tokens in
  (0.96x flag-off), p50 3.2 s / max 7.3 s. Flag-off re-run at HEAD: 151,785
  tokens, 2/16, decoys 2/2 (unchanged). Per-row 6x check: 17/18. All gate
  lines above written up.
- Report, `docs/MMLONGDOC-BENCH.md` append, this ticket doc, exit file. Final
  commit.

## Follow-ups (not done, cheap in rough order)

1. mfd-002 class: accept a quote whose only non-verbatim span is an ellipsis
   the MODEL inserted (or instruct the prompt harder against mid-quote
   ellipses) - one relay artifact cost one right row.
2. mfd-007: ingest `edge/canteen_hours.odt` / `edge/site_log.json` (or a text
   stand-in) - the row is unanswerable in the corpus today; until then it also
   trips the per-row 6x sub-target (7.08x).
3. mfd-011: the volume acronym sits in the abstract; the retrieval still
   misses it - check whether the other paper of the hop is retrieved at all.
4. Sealed-set measurement (owner's call, needs the paid budget per the 349
   adoption note) to confirm the dev-set result holds on the blind 18 rows.
