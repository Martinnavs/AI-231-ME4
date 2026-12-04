# Measured behaviour of the analysis mode on the hard rows (local Qwen, 2026-12-04)

Corpus: me4.zip ingested with SQL side tables, report dates and diagram edges. Gate: `ci_gate --answerer qwen`, rubric scorer 407a, `CI_GATE_TODAY=2026-12-04`. Rows are BURNED (sealed_hard) or tuning (hrd). Flags: DOC_LANE=wholedoc,DOC_MULTIFILE,DOC_LOOP,DOC_BRIDGE_HOP,DOC_SHEET_SQL,DOC_SHEET_DATES,DOC_AGG_ROUTE; `+DOC_ANALYZE=1` where stated.

| run | budget | row | verdict | rubric | seconds | spoken answer (first 160 chars) |
|---|---|---|---|---|---|---|
| hard-off15 | 15 s, analysis OFF | sh-001 | abstain | abstained on answerable row (status='none') | 14.478 |  |
| hard-off15 | 15 s, analysis OFF | sh-003 | abstain | abstained on answerable row (status='none') | 6.563 |  |
| hard-off15 | 15 s, analysis OFF | sh-005 | abstain | abstained on answerable row (status='none') | 13.241 |  |
| hard-off15 | 15 s, analysis OFF | sh-006 | abstain | abstained on answerable row (status='none') | 14.193 |  |
| hard-an15 | 15 s, DOC_ANALYZE=1 | sh-001 | abstain | abstained on answerable row (status='none') | 14.498 |  |
| hard-an15 | 15 s, DOC_ANALYZE=1 | sh-003 | wrong | rubric met 0/8; unmet: [0] Gives the longest prerequisite ch | 9.827 | 7 11 Store Inventory v2 no circular refs (Categories): 14 rows, total total units 77609, total total stock value php 2727742.23. 7 11 Store Inventory v2 no circ |
| hard-an15 | 15 s, DOC_ANALYZE=1 | sh-005 | wrong | rubric met 0/9; unmet: [0] Reports the manager conflict for  | 8.194 | 7 11 Store Inventory v2 no circular refs (Categories): 14 rows, total out of stock skus 1, total total units 77609. 7 11 Store Inventory v2 no circular refs (Cy |
| hard-an15 | 15 s, DOC_ANALYZE=1 | sh-006 | wrong | rubric met 0/9; unmet: [0] Identifies the branch as 7-Eleven | 0.511 | 7 11 Store Inventory v2 no circular refs (Categories): 14 rows, total total units 77609, total total stock value php 2727742.23. 7 11 Store Inventory v2 no circ |
| hard-an45 | 45 s, DOC_ANALYZE=1 | sh-001 | abstain | abstained on answerable row (status='none') | 12.951 |  |
| hard-an45 | 45 s, DOC_ANALYZE=1 | sh-003 | wrong | rubric met 0/8; unmet: [0] Gives the longest prerequisite ch | 8.538 | 7 11 Store Inventory v2 no circular refs (Categories): 14 rows, total total units 77609, total total stock value php 2727742.23. 7 11 Store Inventory v2 no circ |
| hard-an45 | 45 s, DOC_ANALYZE=1 | sh-005 | wrong | rubric met 0/9; unmet: [0] Reports the manager conflict for  | 8.249 | 7 11 Store Inventory v2 no circular refs (Categories): 14 rows, total out of stock skus 1, total total units 77609. 7 11 Store Inventory v2 no circular refs (Cy |
| hard-an45 | 45 s, DOC_ANALYZE=1 | sh-006 | wrong | rubric met 0/9; unmet: [0] Identifies the branch as 7-Eleven | 0.633 | 7 11 Store Inventory v2 no circular refs (Categories): 14 rows, total total units 77609, total total stock value php 2727742.23. 7 11 Store Inventory v2 no circ |
| hrd-an45 | 45 s, DOC_ANALYZE=1 (hrd rows) | hrd-001 | wrong | rubric met 0/6; unmet: [0] names both stores and their basic | 0.896 | 7 11 Store Inventory v2 no circular refs (Categories): 14 rows, total out of stock skus 1, total total units 77609. 7 11 Store Inventory v2 no circular refs (Cy |

## What stands out
- Analysis OFF: every hard row abstains (no wrong answers).
- DOC_ANALYZE=1: sh-003, sh-005 and sh-006 (three different questions) all return the SAME canned sentence, a digest of the 7-Eleven workbook Categories sheet ("14 rows, total ..."), rubric 0/8 or 0/9: the mode does not decompose the question; a larger budget (45 s) changes nothing. It is a confident irrelevant answer, which is worse than abstaining.
- sh-001 abstains in every configuration.
