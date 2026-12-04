# Ticket 436: conflict detection when the attribute is named in a VALUE (role/contact rows), generic

Found on the fresh generic hard set (`eval/generic_hard/`, question gh-019): "Who is the pharmacist-in-charge of branch LRP-07?". A profile key-value sheet says `Pharmacist-in-charge | Imelda Okonkwo-Hart`; a directory table (docx) row says `entity_id LRP-07 | entity Larkspur Road Pharmacy | role Pharmacist-in-charge | contact Desmond Achterberg | phone 555-0142`. The agent answered one name and `doc_conflict.find_conflicts(db, question)` returned `[]`. Reproduced on the corpus DB `/home/anthony.martin.navarez/AI-231-ME4-w250/out/gh-on/corpus.db.sheets.db` (read-only; copy it before experiments). Cause: ticket 414d matches conflicting attributes by COLUMN header stems (manager vs branch_manager); here the attribute is the VALUE of a `role` column and the compared value sits in a `contact`/`person` column. Other generic instances: a `type` or `relationship` column naming the attribute (`Approver`, `Phone (front desk)`), `label | value` rows in a second table. Read `docs/TOMBSTONES.md`, `pipeline/src/voice_pipeline/doc_conflict.py` (`find_conflicts`, `_compare_row_pair`, `_compare_row_to_kv`, `_extract_kv_entries`, `_rows_linked`, `_row_links_to_kv`, `_attribute_stems_match_question`), `pipeline/tests/test_doc_conflict_414d.py` and `pipeline/tests/test_doc_packs_416.py` (conflict fixtures).

## Design (generic, no dataset names; flag unchanged: `DOC_CONFLICT`, off = byte-identical)
1. ROLE-VALUE ATTRIBUTES: in a row-per-entity table, detect a "role-like" text column (header stems among role|type|relationship|position|title|function|kind|category|label and low cardinality or phrase-like values) next to a "person/contact/value-like" column (header stems among contact|person|name|holder|owner|assignee|approver|manager|phone|email, or any single remaining text column). Each such row yields virtual attribute facts `(entity row, attribute = role value, value = the person/contact cell)`; the phone/email column of the same row yields secondary virtual facts `(attribute = role value + " " + that column header stem, value)`.
2. LINK + COMPARE: a virtual attribute fact is compared with (a) key-value labels of other tables (label stems vs the role value stems: `Pharmacist-in-charge` ~ `pharmacist in charge`), (b) the same role value in another row-per-entity table for the same linked entity, (c) ordinary column-header attributes as today. Entity linking is unchanged (code-like value shared, name cell equal, kv value contains the row's code or name).
3. QUESTION GATE (unchanged): only attributes whose stems overlap the question's content stems are returned; values compared after normalisation; differing and both non-empty -> a Conflict with both sources and values; a single source -> no conflict.
4. Performance: same 2 s deadline and entity-row cap; cache normalisations.
5. `scan_all_conflicts_ranked` (the all-entity scan used for open-ended asks) must also include these virtual attributes.

## Files
- pipeline/src/voice_pipeline/doc_conflict.py (edit)
- pipeline/tests/test_doc_conflict_436.py (new: fixtures built with openpyxl + a hand-built .docx (stdlib zipfile) in tmp_path, THREE unrelated domains)
- docs/tickets/436-conflict-attribute-in-value.md (append Execution Log)

## Acceptance Criteria
1. Pharmacy fixture mirroring the case above (kv profile label `Pharmacist-in-charge` vs directory row role/contact) -> exactly one Conflict naming both files and both people for the question "Who is the pharmacist-in-charge of branch LRP-07?"; same sentence via `conflict_sentence`.
2. Library fixture (a `type` column with `Fine waiver approver` and a `name` column vs an info sheet label `Fine waiver approver | <other name>`) and HR fixture (a `relationship` column `Approver` / `contact`) each yield the conflict; equal values (case/space/punctuation) yield none; an unrelated role (question about hours) yields none; a role present in only one file yields none.
3. The existing 414d, 416 and 414b/c suites untouched and green; on the real corpus DB `out/all1-probe/corpus.db.sheets.db` the San Juan Corner question still names Glenn Borja vs Maria Santos and the unrelated questions return no conflict in < 1 s (run these two checks and paste the output in the Execution Log).
4. On the generic DB path above the pharmacist question now returns the conflict (paste the output).
5. Ruff-clean (line length 100, sorted imports, `from __future__ import annotations`).

## Non-Goals
No model calls, no change to routing or rendering, no new flag, no commits by the implementer.

## Execution Log
