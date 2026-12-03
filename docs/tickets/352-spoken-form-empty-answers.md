# Ticket 352 — spoken-form and empty-answer fixes (spoken citation lead, honest-miss names, [OCR] title)

## Problem (measured, not observed)

The golden gate's safety sub-gate failed on `out/gate-core-v2` (baseline,
qwen/wholedoc/core) with **33 `raw_file_extension` hygiene violations**
(gld-036 … gld-055): the wholedoc lane's spoken answers opened with the
filename, e.g. `As per Alexander_Wade_House.html: 256 Prairie St., ...` —
`format_citation`'s text-mode lead is what the lane spoke. A voice agent
must never say a filename, extension, folder path, or URL.

From the queue row, three more defects:

1. **mf-020 / gld-014**: an empty `"As per file:"` answer (the lane built a
   citation lead with no usable file name).
2. **Honest-miss wording**: `"Your documents don't cover that."` never names
   the document the user asked about.
3. **`[OCR]` title bug** (`src/voice_agent/rag/file_cards.py` ~141): OCR-ingest
   chunks carry `section="<basename> [OCR]"` / `"page N / image M [OCR]"`; the
   title scan took that locator line as the card title, so the harbor receipt's
   card title was `harbor_cafe_receipt.jpg` instead of its content
   (`Harbor Cafe Receipt #HC-9042`).

## Design

One shared spoken-label helper in `voice_pipeline.doc_route`, applied at the
lane call sites (the gate hygiene-checks `res["spoken"]` directly, so the lane
itself must produce the clean lead):

- **`spoken_source_label(file_path, title=None, kind=None)`** — `"the <name>
  <kind word>"`. The name is the file card's title when it looks like a name,
  else the humanized stem (basename only, extension dropped,
  `_`/`-`/`.` as spaces, leading all-number tokens and trailing `vN` token
  dropped). Unsuitable titles fall back to the stem: ingest-locator text
  (`[OCR]`, `/`), URLs, trailing extensions, auto table descriptions,
  sentence punctuation / prose length, a colon (clock times would break the
  lead's single `": "` separator), `#`-ID tokens (receipt numbers). The kind
  word comes from `_KIND_NOUN` (pdf/html/docx/odt → "report", md/txt →
  "note", csv/tsv → "table", xlsx/xls/ods → "spreadsheet", pptx/ppt/odp →
  "presentation", default "document"). `None` when nothing is sayable.
- **`format_citation_spoken(answer, meta, all_files, title=None, kind=None)`**
  — `"As per the <name> <kind word>: <answer>"`. Never an empty lead: empty
  answer → `""` (the lane treats it as a miss), unknown file → `"As per your
  documents: ..."`, unsayable file → the bare answer. `format_citation`
  (text lead, kept for anything that still parses it) is unchanged; the
  offline evals strip any `As per …:` lead before scoring, so scoring is
  lead-agnostic.
- **`docs_miss_phrase(paths, limit=3)`** — the checked documents in the same
  human form for the honest-miss prefix: one doc → `("your Panchalimedu
  document", True)`, several → `("your documents on Panchalimedu and
  population total", False)`, capped with an `"and N more"` tail, `None`
  when there is nothing to name (the generic prefix stands).
- **`card_field(card, key)`** — a card's `title`/`kind` (non-empty string or
  None) shared by the lanes.

Call sites (citation/spoken formatting only):

- `doc_reader.py`: the three wholedoc spoken-lead sites — `finalize_multifile_answer`,
  the `status=="web"` branch, and the single-file accepted path — now build the
  lead via `format_citation_spoken(answer, {"file": file_}, list(file_names),
  title=card_field(card_,"title"), kind=card_field(card_,"kind"))`; the
  web-hedge line is stripped so an empty doc part can never leave a
  bare/leading-space lead (the mf-020 shape).
- `ask_documents.py` (legacy lane): the single call site likewise; the dead
  `Path(file_).name` expression removed; `card_` hoisted.
- `agent_server.py`: the race lane (`doc_race`) and the docs-first claim path
  now return the spoken lead (the agent speaks its row text); the docs-miss
  prefix names the checked documents: `"Your test document doesn't cover that."`
  / `"I couldn't confirm that in your test document."` — the generic
  `DOCS_NO_COVER_PREFIX` / `DOCS_UNCONFIRMED_PREFIX` stand when the miss
  carries no nameable document (and on the Pi path, per 243, the prefix is
  only spoken for document questions).
- `file_cards.py`: `extract_title_from_chunks` skips a structural line matching
  `_TITLE_OCR_LOCATOR_RE` (`<basename> [OCR]`, `page N [/ image M] [OCR]`,
  case-insensitive) so the title comes from content; the rel_key fallback
  stands when nothing else qualifies. Deliberately scoped to `[OCR]`-marked
  lines only: ticket 339's byte-identical bare-filename card titles for
  text/md files (the `enumerate_files` identity contract) are untouched.

## Verification

- New unit tests: `pipeline/tests/test_spoken_citation_352.py` (34 tests:
  paths, extensions, URLs, `[OCR]` marker, unicode, clock times, `#`-IDs,
  version tags, prose/table rejections, empty answer, unknown file, miss
  phrase, `card_field`) and `tests/rag/test_file_cards.py::TestOcrTitle352`
  (5 tests incl. the ticket-339 bare-filename regression guard).
- Pinned tests updated to the new lead where they asserted the old text-mode
  lead on the lane's spoken output (ask_documents, compound_331,
  doc_reader_280, doc_route, agent_server_race, predeploy_235/242/247,
  docs_first_routing).
- Pipeline suites (22 files, pipeline venv): only the 4 pre-existing failures
  remain (reproduced identical on a clean-HEAD worktree batch:
  `test_docs_miss_fallthrough_is_logged` — documented environment failure,
  `test_bench_fakes::test_no_network_probe...` — test-ordering interference,
  `test_sufficiency_review` ×2).
- Root suites: `pytest tests/rag tests/test_routing_v2_339.py` — see
  `.scratch/t/352.report.md` (compared with the ticket-358 pre-existing set).
- **Golden gate** (`--stage questions --reuse-corpus --answerer qwen
  --tier core`, baseline `out/gate-core-v2`, new `out/gate-core-v2-352`,
  $0.00): **hygiene_violations 33 → 0**, `safety_subgate.passed false →
  true`, accuracy 0.566 (40 right / 3 wrong / 20 abstain of 53 answerable) —
  identical to baseline, **zero verdict changes across all 63 rows**
  (no right→wrong), decoys 0/10, war_clean 0.0476. `gld-036` now speaks
  `"As per the Alexander Wade House report: 256 Prairie St., Morgantown,
  West Virginia"`; `gld-014` (mf-020) stays a clean abstain with an empty
  spoken line (the bare-lead defect cannot be produced: empty answer → no
  lead).
