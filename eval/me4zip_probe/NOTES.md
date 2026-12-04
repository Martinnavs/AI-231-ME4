# me4.zip probe set (the real test file)

`questions.jsonl` (16 rows, tier core): lookups, aggregates, computed KPIs and decoys over the six files of `~/me4-sources/me4.zip`
(two ~1 MB inventory workbooks with ~14,000 uncached formulas, a branch-directory docx, an org-chart pdf, a curriculum pdf and a
course-flowchart pdf). Gold values were computed directly from the workbooks (formula columns recomputed by hand).
`questions_hard.jsonl` (5 rows, tier extended, rubric scoring): the owner's "limit" questions (7-Eleven vs Mighty Mart comparison;
course analogs; SRP comparison with buy/don't-buy advice; curriculum comparison with UP Diliman and graduate fit; the org structure
filled with UP Diliman officials). The file facts are verified against the zip; every WEB fact is marked PENDING WEB VERIFICATION and
must be verified (URL + date) before the row is used as gold. Rows are for optimising the harness; officials and prices expire (`valid_until`).
