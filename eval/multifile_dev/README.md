# multifile_dev (UNSEALED dev set)

Built blind of all system results, judge files, and out/docs folders. Corpus: /tmp/standin/corpus. The sealed set (eval/multifile/final_set.jsonl) was read only for its `question` and `files` fields, to avoid overlap. This set is UNSEALED: use it to tune on.

File: questions.jsonl, 18 items (mfd-001 to mfd-018). Every evidence snippet was machine-checked against the extracted file text; cross-file necessity (no single file holds both facts) was grep-checked.

## Counts
- By kind: two_file 8, multi_hop 6, computed_single_file_pair 2, decoy 2.
- Evidence slots by file type: md 11, docx 8, pdf 6, html 4, txt 3, odt 1, json 1, pptx 1, xls 1 (36 slots).
- By folder: notes 13, reports 8, papers 6, edge 4, wiki 4, decks 1 (6 folders; no data/ folder, deliberately).
- No file is used in more than 2 items. No file from the sealed set's `files` is used.
- Two_file type pairs: docx+docx (2), docx+md (2), docx+txt, pdf+pdf, odt+json, md+txt.

## What it covers that the sealed set does not
- Two real arXiv PDF papers combined (counts, percentage gains) and a PDF-to-PDF hop.
- docx-to-docx, docx-to-md, md-to-html and pptx-to-html hops (document-to-document, no World Bank value hop).
- Edge-folder files: odt, json, xls roster (blank cell), and a name with spaces/accents.
- Computed ratios from papers and from md articles, not World Bank series.
- Decoys: a missing budget (md pair) and a blank spreadsheet cell (xls plus txt).

## Caveats
- No non-World-Bank xlsx exists in the corpus; the only other spreadsheet is edge/depot_roster.xls (used in the decoy).
- Many items have wiki html or notes md duplicates; listed in `duplicates`. Cairn PDF exists in cs-CV and cs-RO.
- mfd-014 (Bradford Wood to Williams hockey) is the weakest hop (Williams is one of four trustee-ships named).
- mfd-002 and mfd-006 involve a derived age gap or count difference; gold answers include the number.
