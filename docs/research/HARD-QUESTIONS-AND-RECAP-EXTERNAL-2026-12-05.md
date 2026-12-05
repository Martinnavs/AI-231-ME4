# Hard-question failure analysis — grounded document-QA harness (external brief)

Written 2026-12-05. Self-contained and repository-independent: everything an external
agent needs to reason about the problem is described here in full. No code access is
required or assumed.

---

## 1. What the system is

A voice-facing question-answering harness over a **small, fixed, mixed-format document
corpus**. A user asks a business/academic question in natural language; the harness must
answer it **grounded in the corpus** (or explicitly say it cannot), then **speak** the
answer aloud as a short summary. Correctness matters more than fluency, and a fabricated
number is treated as the worst possible outcome.

The corpus is a fictional convenience-store / university package (`me4.zip`), and it is the
**only** permitted source of facts (plus the public web for a few questions).

### 1.1 Corpus contents (6 files)

| file | format | what it holds |
|---|---|---|
| `7-11_Store_Inventory_v2_no_circular_refs.xlsx` | Excel workbook, many sheets | per-SKU stock rows; key columns include Total Qty, Reorder Point, Expiry, Unit Cost, plus derived columns (Days to Expiry, Expired / Critical / Soon, Reorder, Out) whose **formula cells have no cached values** — they must be recomputed; also Categories, Cycle Count, Deliveries, and some intentionally-blank sheets |
| `Mighty_Mart_Inventory.xlsx` | Excel workbook | a **second, smaller, differently-shaped** store: same *concept*, different columns/sheet names |
| `7-11_Branch_Directory.docx` | Word document | branch profiles: manager names, staff, store codes, POS/DC info, a quick-reference table |
| `UAI_Org_Chart.pdf` | PDF, born-digital (text layer **and** connector lines) | a university org hierarchy (chancellor → deans → chairs) |
| `BS_Applied_Intelligence_Course_Flowchart.pdf` | PDF | a course prerequisite **graph** (nodes + arrows) |
| `BS_Applied_Intelligence_Curriculum.pdf` | PDF | the curriculum table (courses, units, semesters) |

Time is fixed to **2026-12-04** for the evaluation. Several questions are date-relative
("expired as of today", "last 30 days").

### 1.2 The harness pipeline (generic description)

1. **Ingest** — files are converted to text/table representations and indexed (full-text +
   a relational side-DB for the spreadsheets where formulas are re-evaluated in code).
2. **Route** — a rules-based intent parser decides: is this a document question, a
   comparison, a computation that needs the web, an open-ended analysis, etc.
3. **Reader (step 0)** — one model call answers from the retrieved passages, returning
   strict JSON: a `status` (`answer` / `none` / `web` / `error`), the spoken `answer`, and
   `quotes` (each a `{file, quote}` pair).
4. **Verified-quote guard ("L1B")** — every answer must carry a **verbatim quote** from a
   real corpus file, and arithmetic must be justified. A failure here is a **veto**: the
   reader's answer is thrown away and treated as an honest miss (`status: none`).
5. **Bounded tool loop (optional, for multi-step questions)** — the model may call tools
   (`sql` over the relational side-DB, `export` to write a completed sheet, web search).
   Tool results are recorded as **evidence** with call numbers.
6. **RECAP contract checking (optional, "hard mode")** — see §4. A plan of *contracts*
   (one per thing the user asked) must be **met** before the final answer is allowed.
7. **Speak** — the accepted answer is read aloud; when nothing is accepted, the harness
   speaks an honest partial or abstains.

Almost every behaviour above is behind a **feature flag, default OFF**; the "hard mode"
configuration turns several on at once.

---

## 2. The question sets

Three tiers exist. The relevant ones:

- **Core set** (21 answerable rows + decoys): single-file lookups, straightforward counts,
  one-hop comparisons. The reported headline metric.
- **Hard set** — the subject of this document. Two parts:
  - **`me4zip_hard`** (14 rows, `hrd-*`): formula-sheet questions, agentic fill/simulate,
    cross-file comparisons, and doc+web questions.
  - **`me4zip_sealed_hard`** (6 rows, `sh-*`): **open-ended, multi-part, judgement and
    cross-file** questions. These are the hardest and are held back (not tuned against).

Each row is graded by an **LLM rubric judge** (a separate model), scored two ways:
**spoken** (the read-aloud summary alone) and **+sections** (the summary *plus* the
detailed analysis sections the harness also produces). A row also has a strict
correct/abstain/wrong verdict.

### 2.1 The 6 sealed-hard questions (the core of the problem)

| id | question (abridged) | what it demands |
|---|---|---|
| `sh-001` | "I run both stores. Based on stock, reorder points and expiry dates, what should I reorder first, move between stores, or pull off the shelf?" | join **two differently-shaped workbooks**, recompute uncached formula columns, apply date logic, produce a **prioritised action list** |
| `sh-002` | "Inflation is hot. Should Mighty Mart raise prices vs the 7-Eleven, and by how much before we lose our price edge?" | compute a price gap from the two workbooks **and** apply live economic data from the **web** |
| `sh-003` | "Which courses can I least afford to fail, how long is the longest chain, and which semester is heaviest?" | graph algorithms over the curriculum + flowchart: longest prerequisite chain, downstream counts, load per semester |
| `sh-004` | "How many leadership layers, which unit is most overloaded, and how does that compare with typical management spans?" | read a PDF org chart **image/text**, compute spans, then compare against a **web** benchmark |
| `sh-005` | "Where do the store files and the branch directory disagree or look suspicious, and which problems hurt the business most?" | **cross-file conflict detection** (docx vs xlsx), anomaly scan, ranking by business impact |
| `sh-006` | "I'm taking over the biggest Luzon 7-Eleven on Monday. Using what we have on file, what should I do in my first week, day by day?" | entity selection from the directory + a **plan generation grounded in file facts**, date-relative |

The 14 `hrd-*` rows add: formula-sheet questions (`hrd-006..012` — counts, "which category
has the most X", blank-sheet detection), an **agentic sheet fill** (`hrd-013`), an
**inventory simulation** (`hrd-014`), cross-store comparison (`hrd-001`), and four
**doc+web** questions (`hrd-002..005`).

---

## 3. Why the hard questions are hard (independent of the harness)

Even a careful human needs several of these properties at once:

1. **Format heterogeneity.** The two workbooks are *conceptually* similar but
   *structurally* different (sheet names, column names, column order). Any cross-store
   question is a schema-matching problem before it is a data problem.
2. **Uncached formulas + a moving clock.** The status columns (Expired/Critical/Reorder…)
   have no stored values; they are functions of Expiry and **today**. Correct answers
   require recomputing them — text extraction alone yields blanks.
3. **Graph reasoning in a PDF.** Prerequisite chains require parsing nodes *and* edges out
   of a flowchart, then running a longest-path / ancestor-closure computation.
4. **Image-level reading.** The org chart's connector structure (who reports to whom) is
   partly in the rendering, not the text layer.
5. **Multi-part questions with a judgement component.** `sh-001`, `sh-005`, `sh-006` ask
   for a *ranked recommendation*, not a single fact — the answer must be both correct and
   prioritised.
6. **A block of questions needs the open web**, and must separate document facts from web
   facts in the answer.
7. **Grounding pressure.** The harness forbids ungrounded numbers, so a wrong *path*
   yields an abstention rather than a guess — which is safe, but scores zero.

These are genuinely hard; the failure is not merely "the model is weak".

---

## 4. The RECAP mechanism, and why it makes things worse

### 4.1 What RECAP is meant to do

"Hard mode" forces a **plan-then-verify** discipline:

- **Plan (contracts).** Before answering, the model must emit a *RECAP*: a list of
  **contracts** — one per deliverable in the user's question (max 8), each with a **proof**
  describing which tool result would show it met.
- **Evidence.** As the model runs tools (`sql`, `export`, web), each result is stored as
  **evidence** with a **call number** (1, 2, 3…) and its text.
- **Code-side confirmation.** Before the final answer is allowed, the harness checks the
  RECAP: a contract becomes **`met` only when code confirms it** — the cited tool results
  must exist *and* the numbers the answer uses must be found in those results. (The intent
  is explicitly *not* to trust the model's claim that it is done.)
- **Gate.** If any contract is still **`open`**, the answer is **rejected** and the model is
  sent back to work, up to a limited number of revisions / a step budget.
- **Honest partial.** When the step/budget bound is hit with contracts still open, the
  harness **speaks a partial answer** built from the recorded evidence — "Here is what your
  files show: …; I could not confirm: …" — never a guess.

The stated design goal (from its own header) is that a contract is `met` only when **code**
confirms it: *"the model names the call numbers, the loop checks the stored output."*

### 4.2 The observed failure

The **RECAP rejects correct, available answers.** Concretely, for a *simple count* question
(`hrd-006`, "How many SKUs does the 7-Eleven Categories sheet show for Beverages?"):

- The tool loop issued the **correct** SQL —
  `SELECT category, sku_count FROM …__categories WHERE category = 'Beverages'` —
  and it executed.
- Yet the contract came back as:

  ```
  contract C1: status = "open", calls = []      # no cited call numbers
  rejected_answers = 2                          # the answer was rejected twice
  stop_reason = "step_budget"                   # the loop gave up
  ```

- The harness then **spoke the partial** instead of the answer:

  > "Here is what your files show: **row_count: 1**. I could not confirm: C1 (How many SKUs
  > does the 7-Eleven Categories sheet show for Beverages?): no result confirms it yet. I am
  > not guessing at the rest."

So the row that should have answered *"N SKUs"* instead said *"row_count: 1"* — the **shape**
of the result, not its **value** — and scored 0.

The same signature repeats across the formula-sheet rows:

| row | what the harness said (spoken) | what was actually available |
|---|---|---|
| `hrd-006` | "…row_count: 1. I could not confirm: C1…" | the Beverages SKU count (1 row, 1 value) |
| `hrd-009` | "…row_count: 14. I could not confirm: C1…" | the 14 categories to rank |
| `hrd-011` | "…row_count: 1. I could not confirm: C1…; C2…" | two counts (total items, counted items) |
| `hrd-014` | "…row_count: 2. I could not confirm: C1…" | the two affected inventory rows |

### 4.3 Diagnosis (two coupled defects)

**Defect A — confirmation depends on the model citing call numbers.** A contract is only
marked `met` when the model's answer **cites the evidence call numbers** (or the numbers the
answer uses are found in the cited results). In the runs above the contract recorded
`calls: []` — the model produced a correct answer but did not cite `[1]` — so **code
confirmation could never fire**, the contract stayed `open`, and the answer was rejected
(`rejected_answers`), repeatedly, until `step_budget`. The check is *too trusting of its own
protocol and too dependent on model compliance with a citation convention*.

**Defect B — the evidence/partial path speaks structure, not values.** The partial answer is
built from the recorded evidence's "key lines", and for a single-row/aggregate result the
salient recorded line is `row_count: N`. So even the fallback communicates the *size of the
result set*, not the *result*. A correct scalar answer is therefore spoken as
"row_count: 1".

**Net effect:** on the formula-sheet and agentic rows, hard mode converts *correct, computed
answers* into structured abstentions. Turning hard mode **ON measures strictly worse** than
leaving it off (e.g. `hrd-011` 3/3 → 1/3, `hrd-009` 2/4 → 1/4, `hrd-014` 3/7 → 0/7, and two
rows that were right became wrong). The mechanism is sound as a *concept*; its
**confirmation rule and its fallback rendering** are what break it.

### 4.4 Where RECAP does *not* even engage

The open-ended `sh-*` rows are often handled by a separate **analysis path** (a multi-part
"analysis mode" that produces detailed sections) which runs **before** the loop. Those rows
finish with `stop_reason: analysis_verified` and **no contracts at all** — so the RECAP
neither helps nor hurts them; they bypass it. This matters because the hard set's best
partial result is on exactly this path: `sh-005` scores **1/9 spoken but 8/9 with sections**
— the *content* is computed correctly, but the **spoken summary** is thin. So there are two
distinct hard-set failures: (i) formula rows defeated by the RECAP, (ii) open-ended rows
whose detailed content is right but whose spoken form loses the rubric.

---

## 5. What the other "fixes" did (so the external agent doesn't re-propose them)

- **Insight cards.** At ingest, the system precomputes verified analytical "cards" (corpus
  profile, table rollups, expiry windows, anomalies, cross-file conflicts, comparisons) and
  indexes them as a virtual document. They are genuinely useful — the model reads and quotes
  them well. There was a **structural bug**: the virtual document had index rows but was not
  registered as a *first-class corpus file*, so any answer quoting it was vetoed as citing an
  "unknown file" → abstention. Registration is now fixed; on the plain-reader path it turns
  two of four sealed-hard rows from abstain into partial answers (rubric 0/37 → 5/37). It
  does **not** change the analysis-path rows.
- **doc+web.** Combining a local answer with a web answer now works mechanically
  (provenance-separated: "From your files, … On the web, …"), and with the insight fix it
  composes on one sealed row. But it **misroutes pure-local questions to the web** ("Your
  files do not cover that…") for a couple of rows, so it is unsafe as a blanket default.
- **Forced RECAP / recon / zero-result evidence.** See §4 — currently net-negative.
- **A "recap relaxation"** (record result *values* as evidence; accept an answer whose
  numbers all appear in recorded evidence without a citation; don't fail an open-but-covered
  contract; speak the values) was implemented but measured **no improvement** on the sealed
  hard set — largely because the rows it would fix take the analysis path and never reach the
  RECAP. It is a plausible fix for *Defect A/B* in the *formula* rows; it has not been shown
  to work end-to-end there under the current configuration.

---

## 6. Current state, in numbers

- **Core set** (the headline metric): ~**14–15 / 21** answerable-right (~67–71%), **1 wrong
  answer** (down from 3), decoys **4/4**. Essentially at target on the "no wrong answers"
  requirement.
- **Hard set**: weak. `me4zip_hard` mostly 0–4 correct per question in spoken terms;
  `me4zip_sealed_hard` spoken is near-zero with `sh-005`'s **8/9 with sections** the one
  bright spot. The honest characterisation: *the harness can compute the right content into
  the analysis sections, but it cannot (a) get the RECAP to accept a computed scalar answer,
  or (b) surface the analysis content in the spoken form the rubric scores.*

---

## 7. Where an outside agent could help (specific, bounded questions)

1. **Confirmation without citation.** Design a code-side rule that marks a contract `met`
   when the answer's values provably occur in the recorded evidence — *without* requiring the
   model to cite call numbers — while staying safe against using an unrecorded number.
   (This is "recap relaxation", reconsidered.)
2. **Value-bearing evidence.** What should a tool result's recorded "key line" be so that a
   scalar/aggregate answer is recoverable? (e.g. store the result's own rendered row(s), or a
   typed value, instead of `row_count: N`.)
3. **Plan-shaped questions.** For multi-part questions ("which X, which Y, and which Z"),
   what is a robust contract/proof decomposition that does not collapse correct partial work
   into an abstention?
4. **Spoken-vs-sections gap.** How should a multi-part analysis be compressed into the spoken
   form without losing the rubric-bearing specifics? (Currently the analysis is right, the
   spoken is thin.)
5. **Cross-file conflict / ranking.** A principled way to (a) detect conflicts between a
   prose document and a spreadsheet, and (b) rank "problems that would hurt the business
   most" so the ranking is defensible.
6. **Grounding vs. abstention trade-off.** Given the hard rule *never fabricate*, what is the
   best policy for a computed-but-uncited answer — speak it with attribution, or abstain?
   The current design's answer ("abstain / speak structure") is what costs the most points.

---

## 8. Glossary

- **Reader / step 0** — the first model call that answers from retrieved passages.
- **Veto** — the verified-quote guard rejecting the reader's answer (→ honest miss).
- **Loop** — the bounded multi-step tool-calling phase (`sql`/`export`/web).
- **Contract** — a planned deliverable in the RECAP; `open` until code confirms it `met`.
- **Evidence** — a recorded tool result with a call number.
- **RECAP / hard mode** — the plan-then-verify discipline (forced plan, code confirmation,
  honest partial); a feature toggle, currently net-negative.
- **Analysis path (V2)** — a separate open-ended analysis mode producing detailed sections;
  runs before the loop and bypasses the RECAP.
- **Spoken / +sections** — the two rubric views: the read-aloud summary, and the summary plus
  the detailed sections.
