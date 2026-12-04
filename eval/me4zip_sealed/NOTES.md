# Sealed question set: me4.zip (25 questions)

Inputs: the six files in me4.zip only (two inventory workbooks, branch directory docx, org chart PDF, course flowchart PDF, curriculum PDF). Gold answers were computed from raw values.

## Strata
- lookup (sl-001..005): single literal cells (store hours, address, a price, supplier contact, supplier lead time).
- aggregate (sl-006..011): counts, sums, max over the Inventory sheets. 
- comparison (sl-012..015): Mighty Mart vs 7-Eleven (price, catalog size, stock value, hours).
- doc (sl-016..018): branch directory (island counts, manager, Metro Manila count).
- diagram (sl-019..021): org chart reporting lines (2) and course prerequisite (1).
- decoy (sl-022..025): plausible but unanswerable (unanswerable=true, refusal expected).

## Diagram verification
Read with pypdfium2 text objects (type 1) and path objects (type 2), using bounding boxes.
- Org chart: box rectangles are 17-point rounded paths; connectors are thin line paths. The VC Academic Affairs box (x 116-368, y 792-854) has a vertical connector (x~242, y 687-793) to a horizontal bus (y~688, x 241-1349) with drops into the four Dean boxes. Each department column (x 86-392, 456-762, 825-1131, 1195-1501) has a vertical bus at x~240, 608, 978, 1348 that meets the Dean box above it. Robotics & Vision sits in the Computing & AI column, not Engineering. The printed caption "Schools report to the Vice Chancellor for Academic Affairs" agrees.
- Course flowchart page 2: 38 arrows reconstructed (polyline pieces grouped until a triangular arrowhead; arrowhead tip mapped to target box, polyline start to source box). Every edge matches the Pre-requisite(s) column in the curriculum PDF tables (non-course prerequisites such as senior standing are not arrows).

## Formula / date dependence
- sl-007 (7-Eleven out of stock): depends on formulas Total Qty = Shelf+Stockroom and Item Status = IF(M=0,"Out of Stock",IF(M<=ReorderPoint,"Reorder","OK")); no cached values, evaluated by hand (1 out of stock, 27 reorder).
- sl-014 (stock value comparison): 7-Eleven Stock Value = Total Qty * Unit Cost (formula, evaluated); Mighty Mart values are literal.
- sl-011 (expiring within a week at Mighty Mart): assumes today = 2026-12-04; valid_until = 2026-12-04. Dates are literal text.
- Deliberately avoided: the 7-Eleven Expiry Status formula (compares ISO text to TODAY(), spreadsheet-engine dependent) and the 7-Eleven "Store Manager" (Maria Santos in the workbook) vs directory branch manager for San Juan Corner (Glenn Borja), which conflict.
- Every number was computed twice (pandas and openpyxl).
