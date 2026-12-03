# Ticket 369: stdlib readers for `.odt`, `.ods`, `.odp`, `.json`, `.eml`

Queue: `docs/TICKET-QUEUE-2026-12-03.md` row 25. Predecessor finding: ticket 367 —
mfd-007's evidence files (`edge/canteen_hours.odt`, `edge/site_log.json`) were recorded
as `unsupported` and never reached the index, making the question unanswerable.

## Problem
Five document kinds were recorded as `unsupported` by ingest and spoken to the user
once as a count. Their content was unanswerable. The CI gate excluded the 16 affected
golden files via `needs_369` in `eval/golden/parse_expectations.json` (all pinned to
`expected_status: "unsupported"`).

## Design (stdlib only — no new dependencies, Pi-safe)
All five readers live in `src/voice_agent/rag/readers.py` and use only the standard
library (`zipfile`, `xml.etree.ElementTree`, `json`, `email`, `html.parser`) plus the
existing `zipguard` module. No pip installs; `uv` not run.

- **ODF family** (`read_odt`, `read_ods`, `read_odp`): open the archive, preflight it
  with `zipguard.preflight_zip` (member count/size/compression-ratio caps), locate
  `content.xml`, bound its uncompressed size (20 MB), reject forbidden DOCTYPE/ENTITY
  declarations (defused-XML-free: no external entities), then parse with
  `zipguard.parse_xml_bounded` (depth cap 100).
  - `.odt`: paragraphs and outline headings; `table:table` rendered as pipe rows.
  - `.ods`: one `## <sheet>` section per `table:table`; each sheet's rows become a pipe
    table that canonical post-processing turns into `<!-- rag:sheet=... -->` +
    `header: value; ...` lines (same locator semantics as xlsx/xls).
  - `.odp`: each `draw:page` is a slide emitted with the standard
    `<!-- Slide number: N -->` locator, post-processed to `<!-- rag:slide=N -->`
    (same semantics as pptx).
  - Caps: 64 sheets, 1000 slides, 20k rows, 200 cols, 200x repeated cells, 4000-char
    cells, 10k-char paragraphs, output budget tied to `MAX_CANONICAL_CHARS`.
- **`.json`** (`read_json_doc`): parse with a size cap (8 MB) and RecursionError
  guard; emit flattened `path: value` lines (dict keys joined by `.`, list items under
  `[i]`). Short scalar arrays inline; wide arrays flatten one line per element with a
  20k-line cap, so they stay chunkable. Scalars truncated to 400 chars.
- **`.eml`** (`read_eml`): stdlib `email` package (`message_from_bytes`, default
  policy). Emits From/To/Date/Subject headers, the text body (HTML part stripped to
  text via a stdlib `HTMLParser` subtree that drops script/style and caps node visits
  when no plain part exists), and a one-line `Attachments: ...` list (names only,
  capped at 50). Input cap 8 MB, body cap 100k chars.

Corrupt/hostile inputs fail soft — every reader returns a `ConvertResult`
(`unreadable` / `too_large` / `empty`) and never raises into ingest: bad zip, missing
`content.xml`, DOCTYPE/ENTITY bombs, truncation, zip-bomb member caps, over-depth XML,
oversize JSON, deep JSON nesting, binary EML junk are all covered by tests.

## Registration / pipeline
- `convert.py`: `SUPPORTED_DIRECT_KINDS` += odt/ods/odp/json/eml; dispatch in
  `convert_with_direct`.
- `docindex.py`: `SUPPORTED_EXTENSIONS` += the five extensions;
  `CANONICAL_CONVERTERS` += `direct`; `_VALID_CONVERTERS_BY_FORMAT` += `direct`;
  `_canonical_cache_key_for` += `direct-odf-1.0` / `direct-json-1.0` /
  `direct-eml-1.0`; `_DIRECT_LABEL_PREFIX_BY_KIND` += the new prefixes;
  `_has_valid_cache_markers` accepts `rag:slide` for odp and `rag:sheet` for ods;
  `chunk_canonical` routes odp -> slide sections, ods -> sheet sections, odt ->
  markdown-heading sections.
- `canonical.py`: `postprocess_markdown` emits slide markers for `odp` and sheet
  markers for `ods` (including the table-row break conditions).
- **In-process conversion**: `_should_use_inprocess` now also covers the five stdlib
  kinds (same 16 MiB cap; `VOICE_AGENT_RAG_CONVERT_ISOLATION=always` still forces the
  isolated subprocess). Rationale: the isolated engine spawns `python -I -m
  voice_agent.rag.convert` with a bare environment, so the child resolves
  `voice_agent` from the venv's installed copy. In the shared dev venv
  (`AI-231-ME4-w250/.venv`) the editable install points at a *different* worktree
  (h349), whose code predates this ticket — the child answered
  `unsupported format: odt` while the parent process worked. The stdlib readers have
  no third-party crash surface and hard size/depth bounds, so running them in-process
  is safe; on a properly provisioned Pi venv either path works.

## Golden expectations
The 16 `needs_369` entries in `eval/golden/parse_expectations.json` flipped from
`unsupported` to `ok` with `min_chunks: 1` and real `must_contain` facts (e.g.
`edge/canteen_hours.odt` -> `["Harbor Annex", "06:30"]`;
`extra/alt/orchid_lab_schedule.odt` -> `["Autoclave run: 05:15", ...]`).
`needs_369` stays `true`, so runs *without* `--expect-369` still only crash-check
them; with `--expect-369` the gate fully checks status, chunk counts, and content.
No runner logic change was needed — the flag already does exactly this.
Companion pin updates: `tests/test_golden_fixtures_372.py` (canteen status),
`tests/rag/test_canonical_index.py` (CANONICAL_CONVERTERS set), and
`tests/rag/test_unsupported_recorded.py` (ticket-252 "unsupported" fixtures switched
from `.json`/`.odt` to still-unsupported `.bin`/`.xyz`).

## Acceptance criteria (queue row 25)
- [x] Stand-in odt/json/eml files index with text (`edge/canteen_hours.odt`,
      `edge/site_log.json`, `edge/depot_closure.eml` + 8 worldbank `.json` verified in
      the gate DB with chunks and the planted facts).
- [x] mfd-007 becomes answerable: `06:30` (canteen open) and `2027-03-01`
      (gate code expiry) are present in indexed chunk text.
- [x] No change for supported types: `.txt`/`.md` still ok; unknown extensions
      (`.xyz`) still `unsupported`; ticket-252 unsupported-recording behaviour
      preserved (re-verified with new fixtures); full pytest suite green.
- [x] `ci_gate.py --stage parse --pi-limits off --expect-369` passes with the 16
      needs_369 files checked (pending_369=0).

## Execution Log
Branch `exp/h369` (from `v2/main`), worktree `AI-231-ME4-h369`.
Python `/home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python` (3.12.14),
`PYTHONPATH=src`. Ruff `AI-231-ME4-qwen/.venv/bin/ruff`. `uv` not run; no installs;
no dependency edits; no network.

- Read queue row 25, `readers.py`, `docindex.py` (SUPPORTED_EXTENSIONS,
  CANONICAL_CONVERTERS, cache-key/markers, chunk_canonical), `convert.py`
  (dispatch, isolated/inprocess split), `canonical.py` (postprocess markers),
  `ingest.py` (unsupported recording + spoken count path), `ci_gate.py`
  (`evaluate_parse_expectations`, `run_parse_stage`, `--expect-369`), and the golden
  fixtures (`parse_expectations.json`, `verify_golden.py`, MANIFEST).
- Implemented the five readers with the caps above; fixed an ODF tag-name bug
  (local tags are `table-cell`/`table-row`, not `cell`/`row`) found via the real
  `vespera_equipment.ods` fixture.
- Registered the kinds in convert/docindex/canonical as listed above.
- Updated the 16 golden expectations (verified every `must_contain` against the real
  extraction via `docindex.load_file` before flipping) and the three companion test
  pins.
- Discovered and documented the shared-venv stale-child issue (see "In-process
  conversion" above); fixed with the stdlib-kinds in-process allowance.

Verification (this run):
- `tests/test_readers_369.py`: 17/17 pass (planted facts for all five formats incl.
  the real `eval/golden/corpus_extra/alt/*` fixtures; corrupt/hostile soft-fail;
  supported-set listing; no change for existing types; cache-key distinctness).
- `ci_gate.py --stage parse --pi-limits off --expect-369 --out out/gate-parse-369`:
  **PASS** — checked=406, passed=406, failed=0, pending_369=0, no unexpected
  unreadables; warm re-ingest PASS; interrupted OCR resume PASS; wall 206.2 s,
  peak RSS 852.7 MB (under ceilings). All 16 needs_369 DB rows are `ok` with chunks
  (e.g. canteen 1 chunk, orchid 1, kestrel 2, worldbank 118-164).
- `pytest tests/rag tests/test_readers_369.py tests/test_ci_gate_371.py
  tests/test_golden_fixtures_372.py -q`: first full run 981 passed / 5 failed — the 5
  failures were the stale supported-set pins listed above; after the pin updates, a
  clean full re-run: **986 passed, 4 skipped, 3 xfailed, 0 failed** (19:14).
- Ruff check + format: clean on all touched files.
