# Independent revalidation of me4zip_sealed (25) and me4zip_edge (3)

Method: questions only first; answers derived from the zip with raw openpyxl loops plus pandas (numbers), a hand-written docx XML parser (directory), and pypdfium2 text plus path objects (diagrams). Formula cells with no cached value were evaluated by hand from row inputs (7-Eleven Total Qty = Shelf + Stockroom; Stock Value = Total Qty x Unit Cost). TODAY() = 2026-12-04.

| id | my answer | stored gold | class | note |
|---|---|---|---|---|
| sl-001 | 6:00 AM to 12:00 MN, closes midnight | Midnight | CONFIRMED | Store Info cell. |
| sl-002 | 45.43 (Coca-Cola Can 330ml, SE7-BESO-0001) | 45.43 | CONFIRMED-WITH-NOTE | A second 330ml Coke can exists: Coca-Cola Matcha Can 330ml = 25.23. Plain "Coke can 330ml" maps to the unflavored one, but the "about 45 pesos" tolerance is fine and 25.23 should count as wrong. |
| sl-003 | Grace Tan | Grace Tan | CONFIRMED | MSUP-006. |
| sl-004 | Lead time 1 day, delivery cycle Daily | 1 day | CONFIRMED-WITH-NOTE | Suppliers SUP-008 = 1. The PO log has 3 Gardenia POs (planned 1 day each, actual 0/1/3). Accepted entry "daily" alone should not pass as the number. |
| sl-005 | 456 Katipunan Ave, Quezon City, Metro Manila | same | CONFIRMED | |
| sl-006 | 1395 (1381 Active, 14 Discontinued) | 1,395 | CONFIRMED-WITH-NOTE | "Carries" could be read as active = 1381. Accept 1395 primary; optionally add 1381 only if the grader allows when stated with the discontinued caveat. |
| sl-007 | 1 (Alaska 500ml SE7-REFR-0869, shelf 0, stockroom 0, Active) | 1 | CONFIRMED | Reorder Report also lists it as Out of Stock. |
| sl-008 | 3 (MM-F-0010, MM-R-0251, MM-R-0499) | 3 | CONFIRMED | Status column and Total Qty <= Reorder Point both give 3. (7-Eleven would be 27 reorder + 1 OOS; not asked.) |
| sl-009 | 101,345 (100,236 if Discontinued excluded) | 101,345 | CONFIRMED-WITH-NOTE | SUM(Total Qty) over all 1395 rows; Shelf+Stockroom agrees. Tolerate "about 101 thousand". |
| sl-010 | Centrum Syrup 60ml 346.75 | same | CONFIRMED | Next is Vaporesso Banana Pod 325.11; Active. Mighty Mart's max is a different item (Vaporesso 352.10), a possible mix-up. |
| sl-011 | 281 (expiry within 7 days of 12-04: 147 on 12-07 plus 134 on 12-09) | 281 | CONFIRMED-WITH-NOTE | Interpretation dependent. Next expiry date after 12-09 is 12-13 (133 items, 9 days out). Calendar "next week" (Mon 12-07 to Sun 12-13) gives 414. No item is expired. Also depends on today = 12-04. See accepted proposal below. |
| sl-012 | Mighty Mart cheaper: 33.36 vs 37.82 | same | CONFIRMED | The Spicy 1.5L variant also favors Mighty Mart (10.87 vs 12.24), so the direction is robust. |
| sl-013 | 7-Eleven 1555 vs 1395 | same | CONFIRMED | Active-only gives 1510 vs 1381, same direction. |
| sl-014 | Mighty Mart: 3,681,388.25 vs 2,727,742.23 at cost | same | CONFIRMED | At retail also Mighty Mart (5,514,652.80 vs 4,102,995.37). Robust. |
| sl-015 | 7-Eleven 24/7 vs Mighty Mart 18 h | same | CONFIRMED | |
| sl-016 | 26 | 26 | CONFIRMED | Summary table and counting profile Region/Island lines both 26. |
| sl-017 | Gilbert Tayag | same | CONFIRMED | |
| sl-018 | 9 | 9 | CONFIRMED | Counted by Quick Reference, by Region line, and by address: 9 each. |
| sl-019 | VC for Academic Affairs, Dr. Helena M. Cruz | same | CONFIRMED | Text note plus bus x=241 from VC Academic box (116-368, top 854) to all four dean boxes. |
| sl-020 | School of Computing & AI, Dr. Lorraine P. Bautista | same | CONFIRMED | Robotics & Vision box (x86-234, y175-257) elbows onto the x238-240 bus into the Computing dean. Engineering dean has only Intelligent Systems, Embedded & Edge AI, Applied Control. Counterintuitive (Robotics sounds like Engineering), so it is a good trap. |
| sl-021 | AI 202 Principles of Machine Learning | same | CONFIRMED | Curriculum table and DAG arrow from AI 202 into AI 203 agree. |
| sl-022 | Absent | Not in files | CONFIRMED | No phone for Mighty Mart in any sheet; only supplier phones. |
| sl-023 | Absent | Not in files | CONFIRMED | No manager field in the MM workbook. Trap: Maria Santos (7-Eleven workbook) and Glenn Borja. |
| sl-024 | Absent | Not in files | CONFIRMED | No tuition/fee/per unit text in either xlsx, the docx or the three UAI PDFs. |
| sl-025 | Absent | Not available | CONFIRMED | Per-branch sales do not exist; the 7-Eleven workbook has only one store's 30-day figures (formulas, one store). A guess of San Juan Corner would be wrong. |
| ed-001 | Conflict: directory Glenn Borja vs workbook Maria Santos | conflict | CONFIRMED | Both facts are real and about the same branch PHB-5524. Maria Santos appears nowhere in the docx. |
| ed-002 | Biggest in Luzon = San Juan Corner; Glenn Borja (dir) vs Maria Santos (xlsx) | conflict | CONFIRMED-WITH-NOTE | The pick holds only through a tie-break: four Luzon branches have 220 sqm (San Juan Corner, Calamba Park, Daet Central, Dagupan View); San Juan Corner has the most staff (18) and 4 POS lanes. If graded purely on sqm the question is ambiguous. Gold wording ("The workbook picks...") is fine; the directory supports the same tie-break. |
| ed-003 | Two San Juan branches: Corner (Glenn Borja; workbook says Maria Santos) and Heights (Rowena Fernandez) | ambiguity | CONFIRMED | Only these two San Juan entries exist (also checked addresses). |

## Counts

CONFIRMED: 22 (sl-001, 003, 005, 007, 008, 010, 012-025, ed-001, ed-003)
CONFIRMED-WITH-NOTE: 6 (sl-002, 004, 006, 009, 011, ed-002)
WRONG: 0
AMBIGUOUS: 0
UNVERIFIABLE: 0
Total 28 = 22 + 6.

## Dependencies and tolerant `accepted`

- sl-011 (date and interpretation dependent). Reasonable answers: 281 (within 7 days, cutoff 12-11) or 414 (calendar next week, Dec 7-13, 12-04 is a Friday); 133 more expire 12-13. Recommend scoring value 281, accepted add "414" only if grader wants lenient; at minimum keep the question date-stamped. Proposed accepted: ["281","281 products","two hundred eighty-one"] plus optional ["414"] flagged as alt.
- sl-007/008 ("out of stock", "reorder") depend on the status formula (Total Qty = 0; Total Qty <= Reorder Point and > 0). Both stores' definitions agree with the workbooks' own flags; no tolerance needed. Do not accept 28 for sl-007 (that is OOS + reorder combined).
- sl-009: add "100,236" only as a labeled alternative if graders allow Discontinued-excluded; otherwise leave.
- sl-006: same, 1381 alternative.
- sl-014: add "3.7 million", "about 3.68 million".
- sl-002: add "45" and "forty-five pesos"; add wrong_answers ["25.23"].
- sl-004: remove bare "daily" from accepted (it is the cycle, not the days); keep "1", "1 day", "one day".
- sl-023: add wrong_answers ["Maria Santos","Glenn Borja"] so the grader can detect a confabulated manager.
- ed-001/002/003: gold accepts either name; recommend requiring that a correct answer mentions both (conflict) or explicitly hedges, otherwise a single-name answer gets at most partial credit.

## Recommended fixes per row (exact)

- sl-002: add accepted "45", "forty-five pesos"; add wrong_answers ["25.23"].
- sl-004: delete "daily" from accepted.
- sl-006: note Discontinued = 14; optional alt 1381.
- sl-009: note that 100,236 excludes 14 discontinued SKUs.
- sl-011: note calendar-week alternative (414) and keep valid_until 2026-12-04.
- ed-002: note the sqm tie among four Luzon branches and the staff-count tie-break (San Juan Corner staff 18).
- All other rows: no change.
