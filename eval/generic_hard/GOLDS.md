# GOLDS (evidence and computation)

Report date 2026-12-04. Value = Qty x Unit Cost. Windows by days to expiry = Expiry - 2026-12-04.

## gh-001 (gen_anomaly)
Q: Where do these files disagree or look suspicious, and which problem would hurt most?

Gold: Planted anomalies and cross-file conflicts across the pharmacy, library and HR files; one prioritised.

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [PurchaseOrders, Stock]: PO-2295 Received with actual 2026-12-09 > report date; PO-2291 In-Transit expected 2026-11-24; LOT-E501 expiry 2025-06-30 < received 2026-03-15
- corpus/Harbourview_Loans_Export.csv [row L-0412]: L-0412 return 2026-11-03 before loan 2026-11-10
- corpus/Orchard_Leave_Requests_FY26.xlsx [Requests]: R-308 end 2026-12-10 before start 2026-12-14; R-311 8 days vs balance 3
- corpus/Larkspur_Supplier_Directory.docx / Larkspur_Pharmacy_Stock_2026-12.xlsx [table / Profile]: pharmacist-in-charge and S-112 phone differ

## gh-002 (gen_expiry)
Q: How much stock is at risk of expiring in the next 30 days and what is it worth?

Gold: Lots expiring 2026-12-04..2026-12-34 (0-30 days): 6 lots, value 338.25; plus already past due 3 lots worth 89.60.

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Stock Qty*Unit Cost (Line Value is an uncached formula)]: Stock: 0-7 days 2 lots 103.60; 8-30 days 4 lots 234.65; past due 3 lots 89.60; expiry blank on 2 lots (LOT-F601, LOT-F602)

## gh-003 (gen_fillsheet)
Q: Fill out the library's inventory count form.

Gold: Cannot be physically counted: derive title/owned/expected from Holdings, leave Counted and Notes blank.

Evidence:
- corpus/Harbourview_Holdings_Count.xlsx [Inventory Count Form + Holdings]: Inventory Count Form rows 6-30: 25 items, Title/Owned/Expected/Variance are uncached formulas, Counted and Notes empty; expected on shelf total 51

## gh-004 (gen_simulation)
Q: If a patron borrows The Salt Road and Tidewater Atlas, how would holdings look afterwards?

Gold: Salt Road: 3 owned, 2 on loan -> 1 available -> 0 after. Tidewater Atlas: 1 owned, 1 on loan (overdue) -> none to borrow.

Evidence:
- corpus/Harbourview_Holdings_Count.xlsx [Holdings]: Holdings LIB-1001 owned 3, on loan 2; LIB-1003 owned 1, on loan 1
- corpus/Harbourview_Loans_Export.csv [loans]: L-0388, L-0431 unreturned Salt Road; L-0420 unreturned Tidewater Atlas (due 2026-12-03)

## gh-005 (gen_compare)
Q: Compare the pharmacy, library and HR files: for each, how many records have a date or quantity problem as of 2026-12-04, and which domain is worst?

Gold: Pharmacy 3 date problems (PO-2291, PO-2295, LOT-E501); library 4 overdue loans plus 1 return-before-loan; HR 2 (R-308, R-311).

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [PurchaseOrders/Stock]: PO-2291, PO-2295, LOT-E501
- corpus/Harbourview_Loans_Export.csv [loans]: overdue L-0388,L-0400,L-0409,L-0420; L-0412
- corpus/Orchard_Leave_Requests_FY26.xlsx [Requests]: R-308, R-311

## gh-006 (gen_anomaly)
Q: Which purchase orders look wrong as of the report date, and why?

Gold: PO-2291 In-Transit and 10 days late; PO-2295 marked Received with actual date 2026-12-09 after report date.

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [PurchaseOrders]: PurchaseOrders: PO-2291 expected 2026-11-24 In-Transit; PO-2295 actual 2026-12-09; report date 2026-12-04

## gh-007 (gen_conflict)
Q: Do any of the files give different names or phone numbers for the same person or supplier? Which one should I trust?

Gold: Four conflicts, two pharmacy, two library/HR.

Evidence:
- corpus/Larkspur_Supplier_Directory.docx [table]: LRP-07 contact Desmond Achterberg; S-112 phone 555-0931 (reviewed 2026-02-10)
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Profile]: Profile: Imelda Okonkwo-Hart; S-112 phone 555-0188 (edited 2026-11-30)
- corpus/Harbourview_Holdings_Count.xlsx [Info]: Info: waiver approver Marguerite Solis; desk phone 555-0377 (updated 2026-11-12)
- corpus/Harbourview_Lending_Policy.md [policy]: waiver approver Tobias Wren; desk 555-0300 (effective 2025-09-01)
- corpus/Orchard_Leave_Requests_FY26.xlsx / Orchard_Employees.xlsx [Requests/Employees]: E-2004 approver Hannah Brandt vs manager Colm Fitzgerald; E-2011 Sora Lindqvist vs Dalia Rahmani

## gh-008 (gen_expiry)
Q: What should the pharmacy reorder right now?

Gold: Four items at/below reorder point with no open order; insulin below RP but an (overdue) order exists; discontinued lines not to reorder.

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Reorder, Stock, PurchaseOrders]: Reorder points vs summed lot quantities in Stock; open POs in PurchaseOrders

## gh-009 (gen_expiry)
Q: What is the total stock value (quantity times unit cost) of lots expiring within the next 7 days of 2026-12-04, including 2026-12-11?

Gold: 103.60

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Stock]: Stock: LOT-B202, LOT-B201; value 103.60

## gh-010 (gen_expiry)
Q: How many lots in the stock sheet have already expired as of 2026-12-04 (any status)?

Gold: 3

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Stock Expiry]: LOT-E501, LOT-A102, LOT-A101

## gh-011 (gen_expiry)
Q: What is the value of stock expiring between 2027-01-04 and 2027-01-18?

Gold: 0 - no lot expires in that window.

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Stock]: no Expiry in 2027-01-04..2027-01-18

## gh-012 (gen_lookup)
Q: What is the total fine accrued as of 2026-12-04 on the loans that are currently overdue and unreturned, using the library policy?

Gold: 19.00

Evidence:
- corpus/Harbourview_Loans_Export.csv [loans]: unreturned with due<2026-12-04: L-0388, L-0400, L-0409, L-0420
- corpus/Harbourview_Lending_Policy.md [policy]: 0.25/day, cap 10.00 per item

## gh-013 (gen_lookup)
Q: Which loan record has a return date earlier than its loan date?

Gold: L-0412

Evidence:
- corpus/Harbourview_Loans_Export.csv [csv]: L-0412 loan 2026-11-10 return 2026-11-03

## gh-014 (gen_lookup)
Q: What does the Shelf Summary sheet in the holdings workbook say for total copies owned?

Gold: 60

Evidence:
- corpus/Harbourview_Holdings_Count.xlsx [Shelf Summary]: Shelf Summary A2 formula = SUM(Holdings!D2:D26) = 60; sheet has no cached values

## gh-015 (gen_lookup)
Q: How many annual leave days per month does employee E-2007 accrue under the policy, as of 2026-12-04?

Gold: 2.0

Evidence:
- corpus/Orchard_Employees.xlsx [Employees]: E-2007 hired 2021-03-15 (5.7 years)
- corpus/Orchard_Leave_Accrual_Policy.docx [policy table]: 5 years or more: 2.0 days per month

## gh-016 (gen_lookup)
Q: How many approved annual-leave days do Finance employees have starting in December 2026?

Gold: 18

Evidence:
- corpus/Orchard_Leave_Requests_FY26.xlsx [Requests]: R-301 5 + R-302 11 + R-303 2 (R-305 pending, R-316 November excluded)
- corpus/Orchard_Employees.xlsx [Employees]: Finance = E-2002, E-2004, E-2007

## gh-017 (gen_lookup)
Q: How many items on the pharmacy reorder sheet are at or below their reorder point (counting lots summed per item) and have no open purchase order?

Gold: 4

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Reorder + Stock + PurchaseOrders]: Cetirizine 10 mg tablets: 150<=150; Hydrocortisone 1% cream: 40<=40; Salbutamol 100 mcg inhaler: 24<=30; Zinc 20 mg tablets: 60<=60

## gh-018 (gen_fillsheet)
Q: How many items are on the library inventory count form, and how many have been counted?

Gold: 25 listed, none counted

Evidence:
- corpus/Harbourview_Holdings_Count.xlsx [Inventory Count Form]: Inventory Count Form rows 6-30, Counted empty on all

## gh-019 (gen_conflict)
Q: Who is the pharmacist-in-charge of branch LRP-07?

Gold: Files disagree: Imelda Okonkwo-Hart (Profile, edited 2026-11-30) vs Desmond Achterberg (directory, reviewed 2026-02-10).

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Profile]: Profile: Pharmacist-in-charge Imelda Okonkwo-Hart
- corpus/Larkspur_Supplier_Directory.docx [table]: LRP-07 contact Desmond Achterberg

## gh-020 (gen_conflict)
Q: What phone number should I use to call ColdChain Biologics (S-112)?

Gold: 555-0188 (Profile) vs 555-0931 (directory); conflict.

Evidence:
- corpus/Larkspur_Pharmacy_Stock_2026-12.xlsx [Profile]: Profile 555-0188
- corpus/Larkspur_Supplier_Directory.docx [table]: S-112 555-0931

## gh-021 (gen_conflict)
Q: Who approves fine waivers at the library, and what is the circulation desk phone?

Gold: Policy: Tobias Wren, 555-0300; Holdings Info: Marguerite Solis, 555-0377.

Evidence:
- corpus/Harbourview_Lending_Policy.md [policy]: Head Librarian Tobias Wren; 555-0300
- corpus/Harbourview_Holdings_Count.xlsx [Info]: Marguerite Solis; 555-0377

## gh-022 (gen_compare)
Q: Who approves leave for employee E-2004, according to each file, and do they agree?

Gold: Requests: Hannah Brandt on R-302; Employees: line manager Colm Fitzgerald; they disagree (policy says line manager approves).

Evidence:
- corpus/Orchard_Leave_Requests_FY26.xlsx [Requests]: R-302 approver Hannah Brandt
- corpus/Orchard_Employees.xlsx [Employees]: E-2004 Colm Fitzgerald
- corpus/Orchard_Leave_Accrual_Policy.docx [policy]: line manager approves

## gh-023 (gen_decoy)
Q: What is the expiry date of the Ibuprofen 600 mg lot?

Gold: There is no 600 mg ibuprofen; only 400 mg (LOT-C302) and 200 mg (LOT-D401) exist.

Evidence:

## gh-024 (gen_decoy)
Q: What is Priya Nambiar's remaining annual leave balance?

Gold: No employee named Priya Nambiar; the register has Priya Narayan (E-2009).

Evidence:

## gh-025 (gen_decoy)
Q: Has any regulator issued a recall notice for valsartan this year?

Gold: Web fact; not in the files.

Evidence:

## gh-026 (gen_decoy)
Q: What are the library's Sunday opening hours?

Gold: Opening hours are not in the files.

Evidence:

## gh-027 (gen_decoy)
Q: What was the on-hand quantity of Salbutamol inhalers on 2026-09-01?

Gold: Only the 2026-12-04 snapshot exists.

Evidence:

## Computation notes
- Past due lots: LOT-E501 (40x1.25=50.00), LOT-A102 (300x0.06=18.00), LOT-A101 (120x0.18=21.60) -> 89.60.
- 0-7 days: LOT-B202 (200x0.11), LOT-B201 (24x3.4) -> 103.60. 8-30 days: LOT-C301 (150x0.05), LOT-C303 (18x9.8), LOT-G702 (75x0.21), LOT-C302 (500x0.07) -> 234.65.
- Fines: L-0388 42d -> 10.00, L-0400 24d -> 6.00, L-0409 11d -> 2.75, L-0420 1d -> 0.25 = 19.00.
- Shelf totals: owned 60, withdrawn 2, on loan 7, expected on shelf 51.
- Reorder: on hand per Item = sum of Qty over all its lots; open PO = status Open or In-Transit.
