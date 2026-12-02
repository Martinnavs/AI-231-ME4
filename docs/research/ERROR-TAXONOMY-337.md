# Error taxonomy 337: why the non-routing failures fail (Gemini 3.1 Flash-Lite, dev-gemini-low-full109)

READ-ONLY analysis, ticket 337. No models, no network, no paid calls. Everything below was
derived from existing result files under `out/mmlongdoc/` (symlink to the shared out dir),
`eval/mmlongdoc/questions.jsonl`, `eval/mmlongdoc/gold_overrides.json`, the page text in
`out/mmlongdoc/corpus25/corpus.db` (with the `corpus25-ocr` variant for one check) and the
page-marked texts under `~/bench_data/mmlongdoc/hermes_run/docs/`, plus re-running the
vendored scorer rules in `scripts/mmlongdoc_eval_score.py` on the exact strings in question.

Companion data file: `out/mmlongdoc/error-taxonomy-337.csv` (40 rows: the 25 Gemini 3.1
right-file failures + 15 sampled rows where Gemini was right but Qwen 2a / Haiku were wrong).
Per-row fields: id, question (80 chars), gold, spoken, category, secondary, one-sentence
reason, deciding evidence excerpt (<=300 chars), whether the gold-page image ceiling run
(`dev-vorc-hybrid`) fixed it, and the cheapest fix class.

Legend for human-review flags: [HC] = a human should double-check this call before acting.

## 1. Scope and method

- Population: the 73 in-scope answerable dev rows of the Gemini 3.1 run (headline 29/73 = 39.4%).
  The 44 failures split into 19 wrong-file (routing, handled by other tickets) and 25
  right-file failures. This report classifies the 25, plus the 18 rows where Gemini was right
  but Qwen 2a (12) and/or Haiku (14) were wrong (15 sampled in the CSV; all 26 model-row
  failures counted in section 4).
- For each row I read the question, gold, the spoken answer, the extracted answer, and the
  text of the gold evidence pages +/- 1 from `corpus25/corpus.db` (table `chunk_data`;
  multiple rows per page are concatenated in `ord`). Where the db text was missing I fell
  back to the `=== page N ===`-marked txt files. Upstream `evidence_pages` is off by one for
  some rows, so +/- 1 was always checked.
- Categories (one primary + optional secondary per row): READ_TEXT, READ_TABLE,
  READ_CHART_FIGURE, AGGREGATE, ARITHMETIC_UNITS, SELECTION, OVER_REFUSAL, OVER_CONFIDENT,
  GOLD_DISPUTED, SCORER_ARTIFACT, TEXT_EXTRACTION, OTHER.
- No READ_TEXT, READ_TABLE, OVER_CONFIDENT, or (for Gemini) bare AGGREGATE rows occurred:
  every right-file failure that was "just reading" was really a visual, arithmetic,
  selection, refusal, extraction, gold, or scorer issue.

## 2. (a) Category x count, Gemini 3.1 right-file failures (n=25)

| Category | n | rows |
|---|---|---|
| READ_CHART_FIGURE | 7 | q0142, q0299, q0634, q0829, q0935, q0941, q0993 |
| ARITHMETIC_UNITS | 5 | q0303, q1018, q1043, q1044, q1048 |
| SELECTION | 4 | q0143, q0291, q0642, q1038 |
| GOLD_DISPUTED | 3 | q0822, q1016, q1017 |
| SCORER_ARTIFACT | 3 | q0939, q1022, q1025 |
| OVER_REFUSAL | 2 | q1042, q1045 |
| TEXT_EXTRACTION | 1 | q0364 |
| **total** | **25** | |

Secondaries (not counted in the table): AGGREGATE x3, GOLD_DISPUTED x2, SELECTION x4,
READ_CHART_FIGURE x2, ARITHMETIC_UNITS x4, OVER_REFUSAL x2, TEXT_EXTRACTION x1,
READ_TABLE x0. The two OVER_REFUSAL rows (q1042, q1045) are both ARITHMETIC secondaries:
the lane refused a ratio that is fully derivable from the text.

## 3. (b) Top 5 failure patterns

### Pattern 1 - Vision-only content the text lane cannot see (7/25)
Colour attributes, icons, figure node counts and highlighted text exist only in the page
images; the text layer carries titles/labels but no colour, no icon identity and no figure
geometry. The gold-page ceiling run (ticket 336, `dev-vorc-text`/`dev-vorc-hybrid`)
confirmed images do not rescue most of these: of the 16 right-file rows in the ceiling run,
images fixed only 3 (q0143, q1042, q1043 - none of them this pattern).

- q0829 "How many lines are highlighted in yellow on the first page?" gold=2, spoken=0.
  Deciding text (p1): plain course info - "BUSINESS MANAGEMENT AND ENTREPRENEURSHIP ...
  Basic Course Information / Title: BUSINESS MANAGEMENT AND ENTREPRENEURSHIP" - no highlight
  information exists in the text layer at all. [HC gold=2 unverifiable from text]
- q0941 "WHAT IS ITC LIMITED LOGO COLOR?" gold=Blue, spoken=Not answerable. Deciding text:
  none - the cover (evidence page 0) is image-only; all three lanes (Gemini, Qwen, Haiku)
  refused, which is defensible text-lane behaviour the benchmark still scores as a failure.
  [HC row is in the in-scope answerable set although the evidence is image-only]
(Also here: q0142 count human figures [HC gold=6 from the 312-page report, 20 pages
ingested], q0299 count Figure-1 reasoning-graph nodes [HC does gold count the "Fact
checker" node?], q0634 blue-background function boxes [HC gold lists 1 box; the hybrid
lane sees 3 function boxes], q0935 survey years in a chart [HC gold from image],
q0993 NTU social-media icons [HC gold=6 vs hybrid lane count 5].)

### Pattern 2 - Multi-step financial / statistical computation (5/25)
The numbers are in the text; the model must apply a formula (or a percent->absolute
conversion) and round. The official Float rule allows only 1% relative tolerance.

- q0303 "How many claims are with the highest percentage of reasoning steps in the
  author's proposed dataset?" gold=245, spoken=20. Deciding text: p4 Table 1 "Total # of
  Claims ... 1,225" and p5 Figure 3 histogram peak "20" (percent) at 5 steps. 20% x 1,225
  = 245. Every lane (Gemini, Qwen, Haiku, both ceiling lanes) answered 20 - the bottleneck
  is the multiplication, not the reading; images did not fix it.
- q1043 "What is payables turnover in FY2021 for Nike?" gold=9.67, spoken=10.05. Deciding
  text: p59 "Cost of sales 24,576" + p61 "Accounts payable 2,836 2,248" ->
  24,576 / ((2,836+2,248)/2) = 9.67. Gemini used wrong inputs; the hybrid lane's 9.73
  passes only via the scorer's 1% tolerance; Haiku's correct 9.67 scored 0.0 because its
  extractor wrapped it in a list.
(Also here: q1018 total-debt/EBITDA - "EBITDA" appears nowhere in the text layer and must
be derived [HC EBITDA derivation ~8,487]; q1044 cash ratio - gold uses cash-only / CCL =
1.02, image lanes use (cash+ST inv)/CCL = 1.40, definition ambiguous [HC]; q1048 quick
ratio - gold variant (cash+ST inv+AR)/CCL = 1.85, other variants give 1.92-2.16 [HC].)

### Pattern 3 - Picking the wrong entity/line among similar numbers (4/25)
The right file (and usually the right page) is read, but a different value of the same kind
is returned: wrong column, wrong dataset, wrong line item, or a whole-section list instead
of the requested subset.

- q1038 "what is operating leases occurred in FY 2015 for Netflix?" gold=34.7, spoken=79.9.
  Deciding text (p54): "Rent expense associated with the operating leases was $34.7
  million, $26.6 million and $27.9 million for the years ended December 31, 2015, 2014 and
  2013." The 79.9 is a different lease figure on p29: "other commitments of $79.9 million
  for facilities under non-cancelable operating leases".
- q0291 "average number of words per user ... in the dataset from which a data sample of a
  user's Receptiviti score is shown?" gold=466.43, spoken=728.455. Deciding text (p4,
  Table 3): "Dataset Amazon-beauty Amazon-music Personality'18 ... Avg. words/user 990.48
  466.43 -". Gemini's 728.455 is nowhere in the document; the paper's own prose
  ("Amazon-music ... average of 990.48 review words") contradicts the table columns, so
  Qwen (990.48) and Haiku (728.455) failed in different ways. [HC gold-vs-table
  inconsistency]
(Also here: q0143 listed all 11 sections instead of the 4 chapters with research
highlights - p12 says "Four chapters include research highlights: Temperature-Related
Death and Illness, Air Quality Impacts, Vector-Borne Disease, and Water-Related
Illness"; q0642 read four unrelated values instead of the three 80M ProgramFC points of
Figure 4 - "64.35 72.56 76.11 75.65 77.62" etc. - and the gold's one-decimal figures are
truncated, not rounded, so Haiku's correctly-read 64.4/62.5 also scored 0.0 [HC
rounding convention].)

### Pattern 4 - Scorer/extractor artifacts on well-formatted answers (3/25)
The spoken answer is exactly the gold value, but the extractor or the official scoring
rules mangle it. All three were reproduced by re-running
`scripts/mmlongdoc_eval_score.py` on the exact strings:

- q1022 "What is total liabilities for costco in FY 2021?" gold=41190, spoken="$41,190
  million". Deciding text (p38): "TOTAL LIABILITIES 41,190 36,851". `get_clean_string`
  strips "$" and "million" but leaves the comma; `float("41,190")` raises -> pred="" ->
  0.0. The shadow `score_clean` rule `unit_comma_strip` scores it 1.0.
- q1025 "How much shares did COSTCO repurchase in FY2021?" gold=1358000, spoken="1,358,000".
  Deciding text (p29): "we repurchased 1,358,000 and 643,000 shares of common stock ...
  totaling approximately $495 and $198". Same comma failure; the Qwen lane's extractor
  normalised the identical spoken answer to "1358000" and scored 1.0 - the delta is the
  extractor, not the model. Human label for the Qwen spoken answer: 1 (correct).
- q0939 "total dividend of Erstwhile ITC Hotels Limited ... 1999 to 2000" gold=30216492.00,
  spoken="3,02,16,492". Deciding text (p13): "1999-00 25th August, 2000 3,02,16,492.00".
  Indian digit grouping kills the same Float parse; `score_clean`=1.0.

### Pattern 5 - Disputed gold / benchmark definition (3/25)
The upstream gold is wrong or uses a definition the honest answer does not: these are
measurement noise, not model errors.

- q1016 "long-term debt of Costco in FY 2021" gold=10314, spoken=7491. Deciding text
  (p38): "Current portion of long-term debt 799 / Long-term debt, excluding current
  portion 6,692 / Long-term operating lease liabilities 2,642". `gold_overrides.json`:
  "the balance-sheet long-term debt is 7,491 (7,531 incl. current portion); the gold
  10314 adds operating leases" -> action `disputed`.
- q1017 "total debt of COSTCO in FY 2021" gold=11407, spoken=7491. Same override: "the
  gold adds operating leases to the balance-sheet long-term debt" -> action `disputed`.
(Also here: q0822 "What are the counties mentioned in the document?" gold=5 entries,
spoken=3. Override (corrected_gold): "Murphy and Aurora are cities/towns in Hamilton
County (NE), not counties; Qwen, Hermes, Gemini Flash-Lite and Hydrogen all answered the
same 3 counties" - Gemini's answer equals the corrected gold and `score_clean`=1.0.)

(Honourable mention, 2/25 - over-refusal of derivable answers: q1042 receivables turnover
12.35 and q1045 cash conversion cycle ~97.40, both fully computable from the p59/p61
text; the lane said "not in document". Both are fixed by the same calc-tool/prompt
measures as Pattern 2, so they are folded into that pattern's fix estimate.)

## 4. (item 2) Where the weaker models differ: all answerable rows Gemini got right but Qwen 2a / Haiku got wrong

Union: 18 distinct rows (Qwen wrong 12, Haiku wrong 14). Quick classification per model,
WITHOUT evidence excerpts (the 15 sampled rows with excerpts are in the CSV).

Qwen 2a (dev-reader-2a), n=12:

| Category | n | rows |
|---|---|---|
| OVER_REFUSAL | 7 | q0240, q0281, q0286, q0639, q0836, q0994, q1032 |
| OTHER (routing: answered from the wrong document) | 2 | q0140 (answered from 698bba53 Hamilton County), q0942 (cited BESTBUY_2023_10K -> 2023) |
| AGGREGATE | 1 | q0141 (2 vs 3 Columbia authors) |
| SELECTION | 1 | q0386 (1st instead of 2nd lettered objective) |
| SCORER_ARTIFACT | 1 | q0996 (correct "Nottingham Trent International College (NTIC)"; Str scorer strips the parenthesis, leaving the expansion, ANLS vs "ntic" = 0) |

Haiku (dev-haiku-or-med, plain prompt), n=14:

| Category | n | rows |
|---|---|---|
| OVER_REFUSAL | 6 | q0240, q0281, q0286, q0836, q1041, q1046 |
| SCORER_ARTIFACT | 4 | q0141, q0382, q0832, q1032 |
| AGGREGATE | 2 | q0398 (0 vs 5 appendices), q0994 (3 vs 4 pages) |
| OTHER (routing) | 1 | q0140 (answered from 698bba53 Hamilton County) |
| SELECTION | 1 | q1026 (496 cash-flow line vs 495 share-based repurchase total; the 10-K itself notes the amounts differ) |

Haiku's SCORER_ARTIFACTs are all extractor format failures, reproduced against the
vendored rules: q0141 and q0382 spoke the right integer but the extractor wrapped it in a
list (`int(float("['3']"))` raises -> 0.0); q0832 gave the right unit names prefixed with
"Unit N:" and the List scorer's sorted-then-zip pairing cross-matches the two distinct
names -> 0.0; q1032 spoke the two correct components (133.2 + 120.1 = 253.3) but the
extractor emitted "Not answerable". Reading: the weaker models differ from Gemini mostly
by (i) over-refusal on answers that are present (7/6 rows), (ii) routing to the wrong
document (Qwen 2, Haiku 1), and (iii) extractor format damage (Haiku 4). The two shared
routing failures (q0140, q0942) are the ticket's "handled elsewhere" class.

## 5. (c) Cheapest fixes, ranked (rows = Gemini 3.1 right-file failures)

Ranked by cost vs expected rows fixed. Gains are against the 73-row in-scope headline
(29 correct today). Conservative = count only rows where I verified the answer text and the
mechanism.

1. Scorer/extractor number normalisation (measurement-side, zero lane cost).
   Fixes: q0939, q1022, q1025 (comma-grouped Floats -> 0.0). Expected gain: +3 rows
   (29 -> 32/73, +4.1 pts). Confidence: very high - all three spoken answers equal the gold
   verbatim modulo commas; the shadow `score_clean` metric already scores all three 1.0
   (`unit_comma_strip`). Measure: report official vs score_clean side by side; check the
   comma-strip rule does not accept comma-grouped-but-wrong values on a held-out sample.
   Per-lane extractor fixes of the same class: Haiku list-wrapping (+4 rows for Haiku:
   q0141, q0382, q0832, q1032) and Qwen parenthesis word-order (+1: q0996).
2. A safe calculator step for derived quantities (lane cost: one extra tool call).
   Fixes for certain: q0303 (245 = 20% x 1,225), q1043 (24,576 / avg AP = 9.67).
   Probable if combined with fix 3: q1042 (12.35), q1045 (97.40).
   Uncertain (needs the right definition first): q1018, q1044, q1048.
   Expected gain: +2 certain, up to +4 (29 -> 31..33/73). Confidence: high for the two
   certain rows (inputs verified in text, arithmetic checked), medium for the refusal pair.
   Measure: A/B the 8 finance-cluster rows with the calc step; track which formulas the
   model chooses (cash/quick ratio have multiple defensible variants - see [HC] above).
3. Prompt: do not refuse when the value is present or derivable (cheap wording change).
   Fixes: q1042, q1045 (over-refusals of derivable ratios - overlaps fix 2), q1038 (right
   file, wrong lease line), q0143 (list scope: "chapters including research highlight").
   Expected gain: +1 to +3 rows (mostly the overlap with fix 2, so net-new ~+1, 29 -> 30/73
   on top of fixes 1-2). Confidence: low-medium - q1038/q0143 are single-model slips that
   larger-context or re-prompting may or may not hold.
   Measure: refusal rate on the 73 rows before/after; per-row spot check that refusals
   were genuinely absent answers (guard against trading refusal for hallucination).
4. Better extraction (OCR the garbled pages).
   Fixes: q0364 (the BANKERS box on p8 of afe620b9 is absent from the plain text layer;
   `corpus25-ocr` contains it verbatim - all 8 banks). Expected gain: +1 row. Confidence:
   high (answer verified in the OCR corpus; the reader-2a lane already produced the full
   list at 0.95). Measure: text-layer completeness spot check on the 20 garbled-page docs;
   ANLS of q0364-type list answers after OCR (the gold contains the typo "Unioon", so exact
   list scoring will still cap near 0.95 [HC gold typo]).
5. Not fixable by today's text-lane changes (do not spend here): 7 vision rows
   (Pattern 1) + 3 disputed-gold rows (Pattern 5) = 10 of the 25.

Conservative total: 29 -> 33-35/73 (+5 to +6 pts) from fixes 1-4; an optimistic read of
the calc+prompt overlap reaches ~36-37/73. The hard ceiling of this population is the 10
non-addressable rows plus routing (19 rows, other tickets).

## 6. (d) Measurement noise share

- GOLD_DISPUTED + SCORER_ARTIFACT = 6 of the 25 right-file failures = 24% (14% of all 44
  failures). 24% of what looks like "model error" in the right-file set is measurement
  (gold definition or scorer/extractor), not the model.
- Of the 6: 4 are already resolved in favour of the model by the shadow `score_clean`
  metric (q0822 via `override:corrected_gold`, q0939/q1022/q1025 via `unit_comma_strip`),
  and 2 (q1016, q1017) sit in the `disputed` override bucket and contribute 0.0 to the
  clean numerator by construction. Do not optimise the lane against these 6; optimise the
  scorer/extractor and the benchmark definitions instead.

## 7. (e) Honest limits

- n=25 (right-file) is small; single-row moves are ~4 pts of the 73-row headline, so every
  "expected gain" above is +/- 1 row of noise.
- Subjective calls: the OVER_REFUSAL label on the vision-adjacent rows (q0240, q0281, q0286
  in section 4) is arguable - a text lane cannot see colours, so "over" refusal depends on
  whether you believe the benchmark's in-scope framing. The Gemini q1042/q1045
  over-refusals are less arguable because the inputs are plain text.
- Golds I could not verify from the text layer (all [HC] in the CSV and above): q0142
  (figures of humans - the 312-page report is only 20 pages ingested), q0299 (does the gold
  count the "Fact checker" node?), q0634 (which boxes are blue; gold says one), q0829
  (yellow lines), q0935 (years inside the chart), q0941 (logo colour), q0993 (gold 6 vs
  hybrid-lane count 5), q0286 (gold yellow vs hybrid-lane purple), q0642 (gold truncates
  64.35->64.3 instead of rounding), q0291 (paper's own text contradicts its table),
  q0364 (gold typo "Unioon"), q1018 (EBITDA derivation), q1044/q1048 (ratio definitions).
- Evidence-page offsets: upstream `evidence_pages` is off by one for some rows (the ticket
  says so; I used +/-1 throughout), so a "page N" quote below may actually be page N-1/N+1.
- Some docs contribute only partial page text to the corpus (e.g. the climate report has
  20 pages here vs 312 in the full document), which caps how far text verification can go.
- I re-ran the vendored scorer on the exact extracted strings, but I did not re-run any
  model or any lane; all spoken/extracted values are as stored in the score files.
- Nothing here tunes, runs, or deploys anything.

## 8. Files

- `out/mmlongdoc/error-taxonomy-337.csv` - 40 rows (25 Gemini right-file + 15 sampled
  weaker-model), columns: id, question, gold, spoken, category, secondary, reason,
  evidence_excerpt, images_fixed (dev-vorc-hybrid), fixable_by.
- This report. Analysis scripts kept under `/tmp/zz240/h337/` (dump_context.py,
  build_csv.py); no repo files other than this report and the ticket log were touched.
