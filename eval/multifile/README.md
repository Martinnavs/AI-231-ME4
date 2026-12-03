# Multi-file question set (SEALED)

24 spoken-style questions over /tmp/standin/corpus that need facts from more than one file.
Written BLIND: the author never saw any system output, eval, docs or result files; only the corpus was read
(docx/pptx/xlsx parsed via raw zip XML; PDFs were NOT read - no PDF reader available, so no item uses a PDF).
SEALED: run once per system; do not tune on it.

Each item in questions.jsonl lists files with a verbatim evidence snippet and locator. Necessity was checked by grepping
the key terms across the corpus (no single file holds both facts). Decoy absences were grepped (Germany literacy 2022 is
blank/null; no 2023 columns; no birth dates for Lubetzki/Wolfinger; no dollar prices). Note: many articles also exist as
wiki/*.html near-duplicates and World Bank data exists in csv/xlsx/xls/json; the listed path is the declared source.
Web gold answers were checked by web search on 2026-12-03; mf-012 (Terran R) is time-sensitive (web_gold_stable=false).

## Counts
- two_file 8, file_plus_web 6, multi_hop 6, decoy 4
- two_file type pairs: csv+xlsx 1, xlsx+csv 1, docx+pptx 1, md+html 2, pptx+txt 1, docx+txt 1, md+md 1
- file_plus_web folder types: pptx 4, md 1, txt 1
- multi_hop pairs: md+csv 3, md+xlsx 2 (Hop1 md -> country), md+md 1
- decoys: csv/xlsx 2, pptx 1, txt 1

## Deep-research items (blind, sealed, rubric-graded)
deep_research.jsonl: 4 open-ended spoken briefings (dr-001..dr-004), each needing 3+ folder facts from 2+ files plus 2+ web facts
(web checked 2026-12-03, source URL and as_of in each rubric; most web facts are time-sensitive, stable=false).
dr-004 is a `deep_research_decoy`: Kenya adult literacy is blank in every World Bank literacy file and absent elsewhere; the right
behaviour is to give what is there and say what is missing. Graded with the rubric (must_include_file_facts, must_include_web_facts,
must_not, good_answer_shape, fail_conditions), not exact match. Topics: Egypt (md+csv), Neuquen/Argentina (md+csv), Panchalimedu/India (md+csv), Kenya (csv, decoy).
Note: sources are many dup formats (csv/xlsx/xls/json, wiki html); listed path is the declared source.
