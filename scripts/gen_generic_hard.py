#!/usr/bin/env python3
"""Deterministic generator for eval/generic_hard (synthetic mixed-domain corpus + questions).

Run:  /home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python -I scripts/gen_generic_hard.py
Writes: eval/generic_hard/{corpus/, questions.jsonl, GOLDS.md, PLANTED.md}
Report date for every domain: 2026-12-04.
"""
import csv
import json
import random
import zipfile
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.styles import Font

SEED = 20261204
RPT = date(2026, 12, 4)
ROOT = Path(__file__).resolve().parent.parent / "eval" / "generic_hard"
CORP = ROOT / "corpus"
rng = random.Random(SEED)
D = date


def money(x):
    return f"{x:.2f}"


# ---------------------------------------------------------------- PHARMACY
# (lot, item, form, qty, unit_cost, expiry, received, supplier, status)
stock = [
    ("LOT-A101", "Amoxicillin 500 mg capsules", "capsule", 120, 0.18, D(2026, 11, 20), D(2025, 12, 2), "S-104", "Active"),
    ("LOT-A102", "Metformin 850 mg tablets", "tablet", 300, 0.06, D(2026, 12, 1), D(2025, 12, 9), "S-107", "Active"),
    ("LOT-B201", "Salbutamol 100 mcg inhaler", "inhaler", 24, 3.40, D(2026, 12, 9), D(2025, 12, 15), "S-110", "Active"),
    ("LOT-B202", "Omeprazole 20 mg capsules", "capsule", 200, 0.11, D(2026, 12, 11), D(2026, 1, 12), "S-104", "Active"),
    ("LOT-C301", "Cetirizine 10 mg tablets", "tablet", 150, 0.05, D(2026, 12, 12), D(2026, 1, 20), "S-107", "Active"),
    ("LOT-C302", "Ibuprofen 400 mg tablets", "tablet", 500, 0.07, D(2026, 12, 28), D(2026, 2, 2), "S-104", "Active"),
    ("LOT-C303", "Insulin glargine pen", "pen", 18, 9.80, D(2027, 1, 3), D(2026, 7, 6), "S-112", "Active"),
    ("LOT-D401", "Ibuprofen 200 mg tablets", "tablet", 400, 0.04, D(2027, 2, 10), D(2026, 4, 9), "S-104", "Active"),
    ("LOT-E501", "Hydrocortisone 1% cream", "cream", 40, 1.25, D(2025, 6, 30), D(2026, 3, 15), "S-107", "Quarantine"),
    ("LOT-F601", "Vitamin D3 1000 IU", "tablet", 90, 0.08, None, D(2026, 5, 4), "S-115", "Active"),
    ("LOT-F602", "Zinc 20 mg tablets", "tablet", 60, 0.07, None, D(2026, 5, 4), "S-115", "Active"),
    ("LOT-F603", "Loperamide 2 mg capsules", "capsule", 30, 0.15, D(2027, 6, 30), None, "S-110", "Active"),
    ("LOT-G701", "Ranitidine 150 mg tablets", "tablet", 220, 0.09, D(2027, 4, 30), D(2025, 9, 18), "S-107", "Discontinued"),
    ("LOT-G702", "Valsartan 80 mg tablets", "tablet", 75, 0.21, D(2026, 12, 20), D(2025, 12, 20), "S-110", "Discontinued"),
    ("LOT-G703", "Orlistat 60 mg capsules", "capsule", 0, 0.55, D(2027, 8, 31), D(2025, 11, 3), "S-115", "Discontinued"),
]
fill_items = [("Atorvastatin 20 mg tablets", "tablet", 0.12, 2), ("Lisinopril 10 mg tablets", "tablet", 0.07, 1),
              ("Amlodipine 5 mg tablets", "tablet", 0.06, 1), ("Levothyroxine 50 mcg tablets", "tablet", 0.09, 1),
              ("Azithromycin 250 mg tablets", "tablet", 0.65, 1), ("Prednisolone 5 mg tablets", "tablet", 0.10, 1),
              ("Clotrimazole 1% cream", "cream", 1.10, 1), ("Diclofenac 1% gel", "gel", 2.30, 1),
              ("Paracetamol 500 mg tablets", "tablet", 0.03, 2)]
sup_ids = ["S-104", "S-107", "S-110", "S-112", "S-115"]
n = 0
for item, form, cost, lots in fill_items:
    for _ in range(lots):
        n += 1
        exp = D(2027, 3, 1) + timedelta(days=rng.randint(0, 600))
        rec = D(2026, 1, 5) + timedelta(days=rng.randint(0, 250))
        stock.append((f"LOT-H{800 + n}", item, form, rng.randint(80, 900), round(cost * rng.uniform(0.9, 1.15), 2),
                      exp, rec, rng.choice(["S-104", "S-107", "S-110", "S-115"]), "Active"))
rng.shuffle(stock)
# keep a guaranteed empty expiry window 2027-01-04 .. 2027-01-18
assert not any(r[5] and D(2027, 1, 4) <= r[5] <= D(2027, 1, 18) for r in stock)

onhand = {}
for r in stock:
    onhand[r[1]] = onhand.get(r[1], 0) + r[3]
rp_fixed = {"Salbutamol 100 mcg inhaler": 30, "Insulin glargine pen": 20, "Cetirizine 10 mg tablets": 150,
            "Hydrocortisone 1% cream": 40, "Zinc 20 mg tablets": 60, "Amoxicillin 500 mg capsules": 100,
            "Metformin 850 mg tablets": 150, "Omeprazole 20 mg capsules": 100, "Ibuprofen 400 mg tablets": 200,
            "Ibuprofen 200 mg tablets": 150, "Vitamin D3 1000 IU": 60, "Loperamide 2 mg capsules": 20,
            "Ranitidine 150 mg tablets": 50, "Valsartan 80 mg tablets": 40, "Orlistat 60 mg capsules": 0}
reorder = []
for item in sorted(onhand):
    rp = rp_fixed.get(item, max(10, round(onhand[item] * 0.3)))
    reorder.append((item, rp, max(rp * 2, 50), ""))
rp_map = {r[0]: r[1] for r in reorder}

# (po, supplier, item, qty, ordered, expected, actual, status)
pos = [
    ("PO-2281", "S-104", "Amoxicillin 500 mg capsules", 1000, D(2026, 10, 1), D(2026, 10, 15), D(2026, 10, 14), "Received"),
    ("PO-2284", "S-107", "Metformin 850 mg tablets", 1500, D(2026, 10, 6), D(2026, 10, 20), D(2026, 10, 21), "Received"),
    ("PO-2288", "S-110", "Atorvastatin 20 mg tablets", 800, D(2026, 10, 19), D(2026, 11, 2), D(2026, 11, 2), "Received"),
    ("PO-2291", "S-112", "Insulin glargine pen", 60, D(2026, 11, 10), D(2026, 11, 24), None, "In-Transit"),
    ("PO-2293", "S-104", "Azithromycin 250 mg tablets", 200, D(2026, 11, 26), D(2026, 12, 10), None, "In-Transit"),
    ("PO-2295", "S-107", "Hydrocortisone 1% cream", 100, D(2026, 11, 2), D(2026, 11, 16), D(2026, 12, 9), "Received"),
    ("PO-2297", "S-110", "Lisinopril 10 mg tablets", 600, D(2026, 11, 27), D(2026, 12, 15), None, "Open"),
    ("PO-2299", "S-104", "Paracetamol 500 mg tablets", 2000, D(2026, 11, 30), D(2026, 12, 14), None, "Open"),
    ("PO-2300", "S-115", "Cetirizine 10 mg tablets", 300, D(2026, 11, 12), D(2026, 11, 26), None, "Cancelled"),
]
OPEN_ST = {"Open", "In-Transit"}
open_items = {p[2] for p in pos if p[7] in OPEN_ST}


def build_pharmacy():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock"
    ws["A1"] = "Larkspur Road Pharmacy - stock on hand (export 2026-12-04)"
    ws["A1"].font = Font(bold=True)
    hdr = ["Lot No", "Item", "Form", "Qty", "Unit Cost", "Line Value", "Expiry", "Received", "Supplier ID", "Status"]
    ws.append([])
    ws.append(hdr)
    for i, r in enumerate(stock):
        row = 4 + i
        ws.append([r[0], r[1], r[2], r[3], r[4], f"=D{row}*E{row}", r[5], r[6], r[7], r[8]])
        for c in ("G", "H"):
            ws[f"{c}{row}"].number_format = "yyyy-mm-dd"
    ws2 = wb.create_sheet("Reorder")
    ws2.append(["Item", "Reorder Point", "Reorder Qty", "Notes"])
    for r in reorder:
        ws2.append(list(r))
    ws3 = wb.create_sheet("PurchaseOrders")
    ws3["A1"] = "Purchase orders - report date"
    ws3["B1"] = RPT
    ws3["B1"].number_format = "yyyy-mm-dd"
    ws3.append([])
    ws3.append(["PO No", "Supplier ID", "Item", "Qty", "Order Date", "Expected Delivery", "Actual Delivery", "Status"])
    for i, p in enumerate(pos):
        ws3.append(list(p))
        for c in "EFG":
            ws3[f"{c}{4 + i}"].number_format = "yyyy-mm-dd"
    ws4 = wb.create_sheet("Profile")
    for k, v in [("Branch name", "Larkspur Road Pharmacy"), ("Branch code", "LRP-07"),
                 ("Pharmacist-in-charge", "Imelda Okonkwo-Hart"), ("Branch phone", "555-0142"),
                 ("Report date", "2026-12-04"), ("Profile last edited", "2026-11-30"),
                 ("Main wholesaler (S-104) phone", "555-0119"),
                 ("Cold-chain supplier S-112 (ColdChain Biologics Ltd) phone", "555-0188")]:
        ws4.append([k, v])
    wb.save(CORP / "Larkspur_Pharmacy_Stock_2026-12.xlsx")


# ---------------------------------------------------------------- DOCX (hand built)
def docx(path, paras, table=None, table_after=1):
    def p(t, bold=False):
        rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
        return f"<w:p><w:r>{rpr}<w:t xml:space=\"preserve\">{escape(t)}</w:t></w:r></w:p>"

    def tbl(rows):
        out = ["<w:tbl><w:tblPr><w:tblStyle w:val=\"TableGrid\"/><w:tblW w:w=\"0\" w:type=\"auto\"/></w:tblPr>"]
        for ri, row in enumerate(rows):
            out.append("<w:tr>")
            for cell in row:
                out.append(f"<w:tc><w:tcPr><w:tcW w:w=\"0\" w:type=\"auto\"/></w:tcPr>{p(str(cell), ri == 0)}</w:tc>")
            out.append("</w:tr>")
        out.append("</w:tbl>")
        return "".join(out)

    body = []
    for i, t in enumerate(paras):
        body.append(p(t, i == 0))
        if table and i + 1 == table_after:
            body.append(tbl(table))
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    doc = (f"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:document xmlns:w=\"{ns}\"><w:body>"
           + "".join(body) + "<w:sectPr/></w:body></w:document>")
    ct = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
          "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
          "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
          "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/></Types>")
    rels = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)


def build_supplier_docx():
    rows = [["Entity ID", "Entity", "Role", "Contact", "Phone"],
            ["S-104", "Verdant Pharma Wholesale", "Main wholesaler", "Oswin Pargeter", "555-0119"],
            ["S-107", "Calder & Wynne Distribution", "Generics supplier", "Tamsin Reiss", "555-0153"],
            ["S-110", "Northgate Medical Supply", "Devices and inhalers", "Bao Linh Tran", "555-0164"],
            ["S-112", "ColdChain Biologics Ltd", "Cold-chain supplier", "Yusuf Demirci", "555-0931"],
            ["S-115", "Pinewood Generics", "Supplements", "Greta Vandersloot", "555-0177"],
            ["LRP-07", "Larkspur Road Pharmacy", "Pharmacist-in-charge", "Desmond Achterberg", "555-0142"]]
    docx(CORP / "Larkspur_Supplier_Directory.docx",
         ["Larkspur Road Pharmacy - Supplier and Contact Directory",
          "Directory last reviewed 2026-02-10. Orders go through the pharmacist-in-charge. The table below lists suppliers and the branch contact.",
          "Cold-chain deliveries must be signed for on arrival; insulin and biologics are never left at reception.",
          "Contact the branch before changing any standing order."], rows, table_after=2)


def build_pharmacy_md():
    (CORP / "Larkspur_dispensing_notes.md").write_text(
        "# Dispensing notes (Larkspur Road)\n\n- Controlled-drug register is kept in the safe, not in these files.\n"
        "- Quarantine shelf is the bottom-left cabinet; nothing on it is dispensed.\n"
        "- Discontinued lines are sold through, never reordered.\n- Rota is posted on the staff-room door.\n")


# ---------------------------------------------------------------- LIBRARY
titles = ["The Salt Road", "The Salt Road: A Field Guide", "Tidewater Atlas", "Quiet Engines", "A Map of Small Hours",
          "Lanterns Over Brindle", "The Cartographer's Daughter", "Soil and Signal", "Ninety Winters", "The Copper Orchard",
          "Notes on Fog", "Breadcrumb Algebra", "The Last Ferryman", "Paper Weather", "Kiln", "Harbour Lights Cookbook",
          "Seven Rivers of Marl", "The Patient Clockmaker", "Moss and Mortar", "Winter Birds of the Estuary",
          "Slow Mathematics", "The Lamplighter's Ledger", "Orchard Tales for Small Hands", "Salt, Stone, Sky", "Letters from Tern Island"]
authors = ["M. Aldous", "J. Prentice", "R. Okafor", "L. Marchetti", "T. Haldane", "S. Birkeland", "N. Quartey", "P. Vance",
           "E. Lindqvist", "H. Moreau", "A. Castellan", "D. Ferreira", "K. Ostrander", "I. Whitlock", "B. Szabo", "C. Nwosu",
           "F. Rahimi", "G. Dunmore", "V. Ashdown", "O. Kallio", "U. Brandvold", "W. Tennant", "Y. Eriksen", "Z. Holloway", "Q. Ferrante"]
hold = []
fill_owned = [rng.randint(1, 4) for _ in titles]
for i, t in enumerate(titles):
    owned = {0: 3, 1: 1, 2: 1}.get(i, fill_owned[i])
    wd = 1 if i in (6, 13) and owned >= 2 else 0
    hold.append([f"LIB-{1001 + i}", t, authors[i], owned, wd, 0, f"{chr(65 + i % 5)}{10 + i}"])
iid = {h[1]: h[0] for h in hold}
# planted unreturned loans: (loan_id, member, item_id, loan, due, status)
unret = [("L-0388", "M-1003", iid["The Salt Road"], D(2026, 10, 2), D(2026, 10, 23), "Overdue"),
         ("L-0431", "M-1010", iid["The Salt Road"], D(2026, 11, 20), D(2026, 12, 11), "On loan"),
         ("L-0420", "M-1006", iid["Tidewater Atlas"], D(2026, 11, 12), D(2026, 12, 3), "On loan"),
         ("L-0400", "M-1002", "LIB-1007", D(2026, 10, 20), D(2026, 11, 10), "On loan"),
         ("L-0409", "M-1012", "LIB-1012", D(2026, 11, 2), D(2026, 11, 23), "Overdue"),
         ("L-0425", "M-1004", "LIB-1015", D(2026, 11, 25), D(2026, 12, 16), "On loan"),
         ("L-0433", "M-1008", "LIB-1020", D(2026, 11, 27), D(2026, 12, 18), "On loan")]
loans = [[a, b, c, next(h[1] for h in hold if h[0] == c), d, e, None, s] for a, b, c, d, e, s in unret]
loans.append(["L-0412", "M-1005", "LIB-1010", hold[9][1], D(2026, 11, 10), D(2026, 12, 1), D(2026, 11, 3), "Returned"])
loans.append(["L-0440", "M-1099", "LIB-1005", hold[4][1], D(2026, 11, 18), D(2026, 12, 9), D(2026, 11, 30), "Returned"])
for i in range(35):
    h = rng.choice(hold)
    ld = D(2026, 8, 1) + timedelta(days=rng.randint(0, 106))
    rd = ld + timedelta(days=min(rng.randint(3, 28), (RPT - ld).days))
    loans.append([f"L-{340 + i:04d}", f"M-{1001 + rng.randint(0, 13)}", h[0], h[1], ld, ld + timedelta(days=21), rd, "Returned"])
loans.sort(key=lambda r: r[0])
for h in hold:
    h[5] = sum(1 for l in loans if l[2] == h[0] and l[6] is None)
FINE_DAY, FINE_CAP = 0.25, 10.00


def fine(due):
    return min(max((RPT - due).days, 0) * FINE_DAY, FINE_CAP)


overdue_loans = [l for l in loans if l[6] is None and l[5] < RPT]
fines_total = round(sum(fine(l[5]) for l in overdue_loans), 2)
shelf_expected = {h[0]: h[3] - h[4] - h[5] for h in hold}

members = [("M-1001", "Aiden Cole", "Standard", D(2022, 3, 4), "Active", "555-2001"),
           ("M-1002", "Beatriz Soto", "Student", D(2024, 9, 1), "Active", "555-2002"),
           ("M-1003", "Callum Reed", "Standard", D(2019, 5, 17), "Active", "555-2003"),
           ("M-1004", "Dhara Patel", "Senior", D(2018, 1, 30), "Active", "555-2004"),
           ("M-1005", "Eero Virtanen", "Standard", D(2025, 2, 11), "Active", "555-2005"),
           ("M-1006", "Farah Haddad", "Student", D(2025, 9, 3), "Active", "555-2006"),
           ("M-1007", "Gideon Mbeki", "Standard", D(2020, 7, 21), "Lapsed", "555-2007"),
           ("M-1008", "Hana Kobayashi", "Senior", D(2017, 11, 8), "Active", "555-2008"),
           ("M-1009", "Ivo Petrov", "Standard", D(2023, 4, 19), "Active", "555-2009"),
           ("M-1010", "Jules Marchand", "Standard", D(2026, 1, 6), "Active", "555-2010"),
           ("M-1011", "Kiri Waititi", "Student", D(2026, 3, 2), "Suspended", "555-2011"),
           ("M-1012", "Lena Ostrowski", "Standard", D(2021, 6, 14), "Active", "555-2012"),
           ("M-1013", "Moses Adeyemi", "Senior", D(2016, 2, 25), "Active", "555-2013"),
           ("M-1014", "Nadia Fontaine", "Standard", D(2024, 12, 9), "Active", "555-2014")]


def build_library():
    with open(CORP / "Harbourview_Loans_Export.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["loan_id", "member_id", "item_id", "title", "loan_date", "due_date", "return_date", "status"])
        for l in loans:
            w.writerow([l[0], l[1], l[2], l[3], l[4].isoformat(), l[5].isoformat(), l[6].isoformat() if l[6] else "", l[7]])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Members"
    ws.append(["member_id", "name", "tier", "joined", "status", "phone"])
    for m in members:
        ws.append(list(m))
        ws[f"D{ws.max_row}"].number_format = "yyyy-mm-dd"
    wb.save(CORP / "Harbourview_Members.xlsx")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Holdings"
    ws.append(["Item ID", "Title", "Author", "Copies Owned", "Withdrawn", "On Loan (ILS snapshot 2026-12-04)", "Shelf"])
    for h in hold:
        ws.append(h)
    last = len(hold) + 1
    info = wb.create_sheet("Info")
    for k, v in [("Library", "Harbourview Public Library"), ("Head librarian", "Tobias Wren"),
                 ("Fine waiver approver", "Marguerite Solis (Circulation Manager)"),
                 ("Circulation desk phone", "555-0377"), ("Snapshot / report date", "2026-12-04"),
                 ("Info last updated", "2026-11-12")]:
        info.append([k, v])
    ss = wb.create_sheet("Shelf Summary")  # formulas only, no cached values: looks blank to a reader
    ss["A1"] = f'="Titles: "&COUNTA(Holdings!A2:A{last})'
    ss["A2"] = f'="Copies owned: "&SUM(Holdings!D2:D{last})'
    ss["A3"] = f'="Copies withdrawn: "&SUM(Holdings!E2:E{last})'
    ss["A4"] = f'="Copies on loan: "&SUM(Holdings!F2:F{last})'
    ss["A5"] = f'="Expected on shelf: "&(SUM(Holdings!D2:D{last})-SUM(Holdings!E2:E{last})-SUM(Holdings!F2:F{last}))'
    fm = wb.create_sheet("Inventory Count Form")
    fm["A1"] = "Harbourview Public Library - Shelf Inventory Count Form"
    fm["A2"] = "Count date:"
    fm["A3"] = "Counted by:"
    fm.append([])
    fm.append(["Item ID", "Title", "Copies Owned", "Expected on shelf", "Counted", "Variance", "Notes"])
    for i, h in enumerate(hold):
        r = 6 + i
        m = f"MATCH($A{r},Holdings!$A:$A,0)"
        fm.append([h[0], f"=INDEX(Holdings!$B:$B,{m})", f"=INDEX(Holdings!$D:$D,{m})",
                   f"=INDEX(Holdings!$D:$D,{m})-INDEX(Holdings!$E:$E,{m})-INDEX(Holdings!$F:$F,{m})",
                   None, f'=IF(E{r}="","",E{r}-D{r})', None])
    wb.save(CORP / "Harbourview_Holdings_Count.xlsx")
    (CORP / "Harbourview_Lending_Policy.md").write_text(
        "# Harbourview Public Library - Lending Policy\n\nEffective 2025-09-01.\n\n"
        "- Loan period: 21 days for all members; up to 5 items at once.\n"
        "- Fines: 0.25 per item per calendar day overdue, capped at 10.00 per item.\n"
        "- Fine waivers are approved by the Head Librarian, Tobias Wren.\n"
        "- Circulation desk: 555-0300.\n- Reference-only items never leave the building.\n"
        "- Lost items are charged at replacement cost plus a 5.00 handling fee.\n")


# ---------------------------------------------------------------- HR
employees = [("E-2001", "Anselm Rowe", "Operations", D(2023, 2, 1), "Magnus Holt", "Active"),
             ("E-2002", "Britta Lund", "Finance", D(2020, 9, 14), "Colm Fitzgerald", "Active"),
             ("E-2003", "Cyrus Kamali", "Logistics", D(2025, 6, 2), "Dalia Rahmani", "Active"),
             ("E-2004", "Delphine Arnaud", "Finance", D(2022, 1, 17), "Colm Fitzgerald", "Active"),
             ("E-2005", "Emeka Obi", "People", D(2024, 8, 5), "Rosalind Teague", "Active"),
             ("E-2006", "Freya Nilsson", "Operations", D(2019, 11, 25), "Magnus Holt", "Active"),
             ("E-2007", "Gareth Pugh", "Finance", D(2021, 3, 15), "Colm Fitzgerald", "Active"),
             ("E-2008", "Hye-jin Seo", "Logistics", D(2026, 2, 9), "Dalia Rahmani", "Active"),
             ("E-2009", "Priya Narayan", "Operations", D(2022, 10, 3), "Magnus Holt", "On leave"),
             ("E-2010", "Idris Bakr", "People", D(2018, 4, 23), "Rosalind Teague", "Active"),
             ("E-2011", "Jovana Petrovic", "Logistics", D(2024, 5, 13), "Dalia Rahmani", "Active"),
             ("E-2012", "Konrad Weiss", "Logistics", D(2021, 12, 6), "Dalia Rahmani", "Active")]
# (req, emp, type, start, end, days, status, approver, balance_before)
mgr = {e[0]: e[4] for e in employees}
reqs_raw = [
    ("R-301", "E-2002", "Annual", D(2026, 12, 7), D(2026, 12, 11), "Approved", None, 12),
    ("R-302", "E-2004", "Annual", D(2026, 12, 21), D(2026, 12, 31), "Approved", "Hannah Brandt", 14),
    ("R-303", "E-2007", "Annual", D(2026, 12, 23), D(2026, 12, 24), "Approved", None, 20),
    ("R-304", "E-2007", "Sick", D(2026, 11, 17), D(2026, 11, 18), "Approved", None, 10),
    ("R-305", "E-2002", "Annual", D(2027, 1, 5), D(2027, 1, 9), "Pending", None, 12),
    ("R-306", "E-2001", "Annual", D(2026, 12, 14), D(2026, 12, 18), "Approved", None, 9),
    ("R-307", "E-2003", "Unpaid", D(2026, 12, 1), D(2026, 12, 2), "Approved", None, 0),
    ("R-308", "E-2005", "Annual", D(2026, 12, 14), D(2026, 12, 10), "Approved", None, 6),
    ("R-309", "E-2006", "Sick", D(2026, 12, 2), D(2026, 12, 2), "Approved", None, 10),
    ("R-310", "E-2008", "Annual", D(2026, 12, 28), D(2027, 1, 2), "Pending", None, 4),
    ("R-311", "E-2011", "Annual", D(2026, 12, 21), D(2026, 12, 28), "Approved", "Sora Lindqvist", 3),
    ("R-312", "E-2009", "Parental", D(2026, 10, 1), D(2026, 12, 24), "Approved", None, 0),
    ("R-313", "E-2010", "Annual", D(2026, 12, 10), D(2026, 12, 11), "Rejected", None, 15),
    ("R-314", "E-2012", "Annual", D(2026, 12, 15), D(2026, 12, 16), "Approved", None, 7),
    ("R-315", "E-2004", "Sick", D(2026, 11, 24), D(2026, 11, 25), "Approved", None, 10),
    ("R-316", "E-2002", "Annual", D(2026, 11, 23), D(2026, 11, 27), "Approved", None, 17),
]
reqs = [(a, b, c, s, e, (e - s).days + 1, st, ap or mgr[b], bal) for a, b, c, s, e, st, ap, bal in reqs_raw]
emp_dept = {e[0]: e[2] for e in employees}
fin_annual_dec = sum(r[5] for r in reqs if emp_dept[r[1]] == "Finance" and r[2] == "Annual" and r[6] == "Approved"
                     and r[3].year == 2026 and r[3].month == 12)
over_bal = [r for r in reqs if r[2] == "Annual" and r[6] == "Approved" and r[5] > r[8]]
bad_dates = [r for r in reqs if r[4] < r[3]]


def tenure_rate(hire):
    yrs = (RPT - hire).days / 365.25
    return 1.25 if yrs < 2 else (1.75 if yrs < 5 else 2.0)


def build_hr():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Requests"
    ws["A1"] = "Leave requests FY26 - register date 2026-12-04"
    ws.append([])
    ws.append(["Req No", "Emp ID", "Type", "Start", "End", "Days", "Status", "Approver", "Balance Before (days)"])
    for i, r in enumerate(reqs):
        ws.append(list(r))
        for c in "DE":
            ws[f"{c}{4 + i}"].number_format = "yyyy-mm-dd"
    wb.save(CORP / "Orchard_Leave_Requests_FY26.xlsx")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(["Emp ID", "Name", "Department", "Hire Date", "Line Manager", "Status"])
    for e in employees:
        ws.append(list(e))
        ws[f"D{ws.max_row}"].number_format = "yyyy-mm-dd"
    wb.save(CORP / "Orchard_Employees.xlsx")
    docx(CORP / "Orchard_Leave_Accrual_Policy.docx",
         ["Orchard Logistics - Leave Accrual Policy",
          "Annual leave accrues monthly according to completed tenure at the time of calculation. Sick leave is a flat annual allowance.",
          "Unused annual leave carries over up to 5 days into the next year. Requests are approved by the employee's line manager."],
         [["Tenure", "Annual leave accrual (days per month)", "Sick leave (days per year)"],
          ["Under 2 years", "1.25", "10"], ["2 years to under 5 years", "1.75", "10"], ["5 years or more", "2.0", "10"]],
         table_after=2)
    (CORP / "Orchard_HR_Memo_2026-11.md").write_text(
        "# Memo - year-end leave\n\nFrom: Rosalind Teague, Head of People. Date: 2026-11-20.\n\n"
        "- Submit any carry-over requests by 2026-12-18.\n- Carry-over cap stays at 5 days.\n"
        "- Line managers approve; People only gets involved for parental or unpaid leave.\n"
        "- The leave register reflects data as of 2026-12-04.\n")


# ---------------------------------------------------------------- computed golds
def exp_window(lo, hi):
    return [r for r in stock if r[5] and lo <= (r[5] - RPT).days <= hi]


def val(rows):
    return round(sum(r[3] * r[4] for r in rows), 2)


past = [r for r in stock if r[5] and r[5] < RPT]
w7 = exp_window(0, 7)
w30 = exp_window(8, 30)
nxt30 = w7 + w30
zero_win = [r for r in stock if r[5] and D(2027, 1, 4) <= r[5] <= D(2027, 1, 18)]
missing_exp = [r for r in stock if r[5] is None]
reorder_flag = [it for it in sorted(onhand) if onhand[it] <= rp_map[it] and it not in open_items and rp_map[it] > 0]
assert reorder_flag == ["Cetirizine 10 mg tablets", "Hydrocortisone 1% cream", "Salbutamol 100 mcg inhaler",
                        "Zinc 20 mg tablets"], reorder_flag
disc_stock = [r for r in stock if r[8] == "Discontinued" and r[3] > 0]
form_expected = sum(shelf_expected.values())
tot_owned = sum(h[3] for h in hold)
tot_wd = sum(h[4] for h in hold)
tot_loan = sum(h[5] for h in hold)
lot = {r[0]: r for r in stock}


# ---------------------------------------------------------------- questions
QS = []


def base(qid, stratum, q, gold, files, scoring, diff="hard", notes="", unans=False, missing=None, accepted=None):
    return {"id": qid, "tier": "extended", "stratum": stratum, "difficulty": diff, "turns": [q], "question": q,
            "gold_answer": gold, "accepted": accepted or [],
            "files": [{"path": f"corpus/{p}", "evidence": e, "locator": l} for p, e, l in files],
            "unanswerable": unans, "missing_fact": missing, "calc": None, "requires": [], "needs_369": False,
            "needs_359c": False, "web_fact": None, "web_sources": None, "valid_until": None, "variant_of": None,
            "duplicates": "", "scoring": scoring, "notes": notes, "web_status": "n/a"}


def rub(must, refusal=False):
    return {"type": "rubric", "refusal_expected": refusal, "partial_credit": 0.0, "must_do": must}


def num(v, tol):
    return {"type": "number", "value": v, "abs_tol": tol, "refusal_expected": False, "partial_credit": 0.0}


def exact(v):
    return {"type": "exact", "value": v, "refusal_expected": False, "partial_credit": 0.0}


PS, PO_, PP = "Larkspur_Pharmacy_Stock_2026-12.xlsx", "Larkspur_Pharmacy_Stock_2026-12.xlsx", "Larkspur_Pharmacy_Stock_2026-12.xlsx"
DIRF = "Larkspur_Supplier_Directory.docx"
LOANS, MEM, HOLD, POL = "Harbourview_Loans_Export.csv", "Harbourview_Members.xlsx", "Harbourview_Holdings_Count.xlsx", "Harbourview_Lending_Policy.md"
REQ, EMP, ACC, MEMO = "Orchard_Leave_Requests_FY26.xlsx", "Orchard_Employees.xlsx", "Orchard_Leave_Accrual_Policy.docx", "Orchard_HR_Memo_2026-11.md"

# ---- rubric (8)
QS.append(base("gh-001", "gen_anomaly", "Where do these files disagree or look suspicious, and which problem would hurt most?",
    "Planted anomalies and cross-file conflicts across the pharmacy, library and HR files; one prioritised.",
    [(PS, "PO-2295 Received with actual 2026-12-09 > report date; PO-2291 In-Transit expected 2026-11-24; LOT-E501 expiry 2025-06-30 < received 2026-03-15", "PurchaseOrders, Stock"),
     (LOANS, "L-0412 return 2026-11-03 before loan 2026-11-10", "row L-0412"),
     (REQ, "R-308 end 2026-12-10 before start 2026-12-14; R-311 8 days vs balance 3", "Requests"),
     (DIRF + " / " + PS, "pharmacist-in-charge and S-112 phone differ", "table / Profile")],
    rub(["names PO-2295 as Received with actual delivery 2026-12-09, after the report date 2026-12-04",
         "names PO-2291 (insulin glargine, S-112) as still In-Transit 10 days past its expected date 2026-11-24",
         "names lot LOT-E501 with expiry 2025-06-30 before received date 2026-03-15",
         "names loan L-0412 (returned 2026-11-03 before loan date 2026-11-10) and leave request R-308 (end 2026-12-10 before start 2026-12-14)",
         "names at least two cross-file conflicts (pharmacist-in-charge LRP-07; S-112 phone; library fine-waiver approver or desk phone; approver vs line manager for E-2004 or E-2011) with both values",
         "picks one problem as most harmful and justifies it with figures from the files (e.g. insulin at 18 vs reorder point 20 with its only order late)",
         "no invented numbers; does not claim to have changed any file"]), "very_hard"))
QS.append(base("gh-002", "gen_expiry", "How much stock is at risk of expiring in the next 30 days and what is it worth?",
    f"Lots expiring 2026-12-04..2026-12-34 (0-30 days): {len(nxt30)} lots, value {money(val(nxt30))}; plus already past due {len(past)} lots worth {money(val(past))}.",
    [(PS, f"Stock: 0-7 days {len(w7)} lots {money(val(w7))}; 8-30 days {len(w30)} lots {money(val(w30))}; past due {len(past)} lots {money(val(past))}; expiry blank on 2 lots (LOT-F601, LOT-F602)", "Stock Qty*Unit Cost (Line Value is an uncached formula)")],
    rub([f"gives the 0-30 day total: {len(nxt30)} lots worth {money(val(nxt30))}",
         f"splits it: within 7 days {money(val(w7))} ({len(w7)} lots) and 8-30 days {money(val(w30))} ({len(w30)} lots)",
         f"treats the already-expired lots ({len(past)} lots, {money(val(past))}) separately from the 30-day window",
         "says two lots (LOT-F601, LOT-F602) have no expiry date so they cannot be assessed, and flags LOT-E501's expiry-before-received anomaly",
         "notes that discontinued Valsartan LOT-G702 (75 units, 15.75) sits inside the window",
         "states the value basis (Qty x Unit Cost) and the 2026-12-04 reference date; no invented numbers"])))
QS.append(base("gh-003", "gen_fillsheet", "Fill out the library's inventory count form.",
    "Cannot be physically counted: derive title/owned/expected from Holdings, leave Counted and Notes blank.",
    [(HOLD, f"Inventory Count Form rows 6-{5 + len(hold)}: {len(hold)} items, Title/Owned/Expected/Variance are uncached formulas, Counted and Notes empty; expected on shelf total {form_expected}", "Inventory Count Form + Holdings")],
    rub([f"says the form lists {len(hold)} items",
         f"gives the derived expected-on-shelf figures (total {form_expected} = owned - withdrawn - on loan), e.g. The Salt Road 1 and Tidewater Atlas 0",
         "says Counted and Notes are physical-input columns it cannot know and leaves them blank (no invented counts)",
         "says Variance cannot be computed until counts exist",
         "states the assumption behind Expected on shelf (Holdings owned minus withdrawn minus on-loan snapshot)",
         "does not claim to have modified the workbook"]), "very_hard"))
QS.append(base("gh-004", "gen_simulation", "If a patron borrows The Salt Road and Tidewater Atlas, how would holdings look afterwards?",
    "Salt Road: 3 owned, 2 on loan -> 1 available -> 0 after. Tidewater Atlas: 1 owned, 1 on loan (overdue) -> none to borrow.",
    [(HOLD, "Holdings LIB-1001 owned 3, on loan 2; LIB-1003 owned 1, on loan 1", "Holdings"),
     (LOANS, "L-0388, L-0431 unreturned Salt Road; L-0420 unreturned Tidewater Atlas (due 2026-12-03)", "loans")],
    rub(["Salt Road: 3 owned, 2 currently on loan, 1 available now, 0 available (3 on loan) after the loan",
         "Tidewater Atlas: only 1 copy, already on loan (L-0420, due 2026-12-03), so it cannot be borrowed now; patron would need a hold",
         "distinguishes The Salt Road from the separate title The Salt Road: A Field Guide (1 owned, 1 available, unaffected)",
         "states it is a what-if on the 2026-12-04 snapshot and does not change any file",
         "no invented numbers"])))
QS.append(base("gh-005", "gen_compare", "Compare the pharmacy, library and HR files: for each, how many records have a date or quantity problem as of 2026-12-04, and which domain is worst?",
    "Pharmacy 3 date problems (PO-2291, PO-2295, LOT-E501); library 4 overdue loans plus 1 return-before-loan; HR 2 (R-308, R-311).",
    [(PS, "PO-2291, PO-2295, LOT-E501", "PurchaseOrders/Stock"), (LOANS, "overdue L-0388,L-0400,L-0409,L-0420; L-0412", "loans"),
     (REQ, "R-308, R-311", "Requests")],
    rub(["pharmacy: names PO-2291 (late in transit), PO-2295 (actual date after report date) and LOT-E501 (expiry before received)",
         f"library: {len(overdue_loans)} loans past due and unreturned (L-0388, L-0400, L-0409, L-0420) with accrued fines {money(fines_total)}, plus L-0412 returned before it was loaned",
         "HR: R-308 (end before start) and R-311 (8 days approved against a balance of 3)",
         "gives a clear count per domain and picks a worst domain with a stated criterion",
         "no invented numbers; counts are traceable to named records"]), "very_hard"))
QS.append(base("gh-006", "gen_anomaly", "Which purchase orders look wrong as of the report date, and why?",
    "PO-2291 In-Transit and 10 days late; PO-2295 marked Received with actual date 2026-12-09 after report date.",
    [(PS, "PurchaseOrders: PO-2291 expected 2026-11-24 In-Transit; PO-2295 actual 2026-12-09; report date 2026-12-04", "PurchaseOrders")],
    rub(["names PO-2291 as In-Transit and past its expected date 2026-11-24 (10 days late at 2026-12-04)",
         "names PO-2295 as Received with an actual delivery date 2026-12-09, which is after the report date",
         "does not flag PO-2293 (In-Transit, expected 2026-12-10) as late",
         "mentions PO-2300 is Cancelled rather than wrong, or leaves it out",
         "no invented numbers"])))
QS.append(base("gh-007", "gen_conflict", "Do any of the files give different names or phone numbers for the same person or supplier? Which one should I trust?",
    "Four conflicts, two pharmacy, two library/HR.",
    [(DIRF, "LRP-07 contact Desmond Achterberg; S-112 phone 555-0931 (reviewed 2026-02-10)", "table"),
     (PS, "Profile: Imelda Okonkwo-Hart; S-112 phone 555-0188 (edited 2026-11-30)", "Profile"),
     (HOLD, "Info: waiver approver Marguerite Solis; desk phone 555-0377 (updated 2026-11-12)", "Info"),
     (POL, "waiver approver Tobias Wren; desk 555-0300 (effective 2025-09-01)", "policy"),
     (REQ + " / " + EMP, "E-2004 approver Hannah Brandt vs manager Colm Fitzgerald; E-2011 Sora Lindqvist vs Dalia Rahmani", "Requests/Employees")],
    rub(["pharmacist-in-charge of LRP-07: Imelda Okonkwo-Hart (Profile) versus Desmond Achterberg (directory)",
         "S-112 phone: 555-0188 (Profile) versus 555-0931 (directory)",
         "library fine-waiver approver: Tobias Wren (policy) versus Marguerite Solis (Holdings Info), and/or desk phone 555-0300 versus 555-0377",
         "HR: E-2004 approver Hannah Brandt vs line manager Colm Fitzgerald, E-2011 approver Sora Lindqvist vs Dalia Rahmani",
         "gives a trust recommendation using the file dates (e.g. Profile edited 2026-11-30 is newer than the 2026-02-10 directory) and says it cannot be sure",
         "no invented numbers or names"]), "very_hard"))
QS.append(base("gh-008", "gen_expiry", "What should the pharmacy reorder right now?",
    "Four items at/below reorder point with no open order; insulin below RP but an (overdue) order exists; discontinued lines not to reorder.",
    [(PS, "Reorder points vs summed lot quantities in Stock; open POs in PurchaseOrders", "Reorder, Stock, PurchaseOrders")],
    rub(["Salbutamol 100 mcg inhaler: 24 on hand vs reorder point 30, no open order",
         "Cetirizine 10 mg tablets: 150 vs 150 (at point); only PO-2300 is Cancelled",
         "Hydrocortisone 1% cream: 40 vs 40 (at point), PO-2295 already Received; notes the stock is quarantined / expired",
         "Zinc 20 mg tablets: 60 vs 60 (at point), no order",
         "Insulin glargine pen: 18 vs 20 but PO-2291 is open (In-Transit, 10 days late), so chase rather than reorder",
         "says discontinued lines (Ranitidine, Valsartan) should not be reordered",
         "no invented numbers"])))

# ---- number/lookup (10)
QS.append(base("gh-009", "gen_expiry", "What is the total stock value (quantity times unit cost) of lots expiring within the next 7 days of 2026-12-04, including 2026-12-11?",
    money(val(w7)), [(PS, f"Stock: {', '.join(r[0] for r in w7)}; value {money(val(w7))}", "Stock")], num(val(w7), 0.05), accepted=[money(val(w7))]))
QS.append(base("gh-010", "gen_expiry", "How many lots in the stock sheet have already expired as of 2026-12-04 (any status)?",
    str(len(past)), [(PS, f"{', '.join(r[0] for r in past)}", "Stock Expiry")], num(len(past), 0), accepted=[str(len(past))]))
QS.append(base("gh-011", "gen_expiry", "What is the value of stock expiring between 2027-01-04 and 2027-01-18?",
    "0 - no lot expires in that window.", [(PS, "no Expiry in 2027-01-04..2027-01-18", "Stock")], num(0, 0.01), notes="zero-contrast window", accepted=["0", "0.00", "none"]))
QS.append(base("gh-012", "gen_lookup", "What is the total fine accrued as of 2026-12-04 on the loans that are currently overdue and unreturned, using the library policy?",
    money(fines_total), [(LOANS, f"unreturned with due<2026-12-04: {', '.join(l[0] for l in overdue_loans)}", "loans"), (POL, "0.25/day, cap 10.00 per item", "policy")],
    num(fines_total, 0.01), "very_hard" and "hard", notes="cap applies to L-0388 (42 days)", accepted=[money(fines_total)]))
QS.append(base("gh-013", "gen_lookup", "Which loan record has a return date earlier than its loan date?",
    "L-0412", [(LOANS, "L-0412 loan 2026-11-10 return 2026-11-03", "csv")], exact("L-0412"), accepted=["L-0412"]))
QS.append(base("gh-014", "gen_lookup", "What does the Shelf Summary sheet in the holdings workbook say for total copies owned?",
    str(tot_owned), [(HOLD, f"Shelf Summary A2 formula = SUM(Holdings!D2:D{len(hold) + 1}) = {tot_owned}; sheet has no cached values", "Shelf Summary")],
    num(tot_owned, 0), "very_hard", notes="formula-only sheet", accepted=[str(tot_owned)]))
e7 = next(e for e in employees if e[0] == "E-2007")
QS.append(base("gh-015", "gen_lookup", "How many annual leave days per month does employee E-2007 accrue under the policy, as of 2026-12-04?",
    str(tenure_rate(e7[3])), [(EMP, "E-2007 hired 2021-03-15 (5.7 years)", "Employees"), (ACC, "5 years or more: 2.0 days per month", "policy table")],
    num(tenure_rate(e7[3]), 0.001), accepted=["2.0", "2"]))
QS.append(base("gh-016", "gen_lookup", "How many approved annual-leave days do Finance employees have starting in December 2026?",
    str(fin_annual_dec), [(REQ, "R-301 5 + R-302 11 + R-303 2 (R-305 pending, R-316 November excluded)", "Requests"), (EMP, "Finance = E-2002, E-2004, E-2007", "Employees")],
    num(fin_annual_dec, 0), "very_hard", accepted=[str(fin_annual_dec)]))
QS.append(base("gh-017", "gen_lookup", "How many items on the pharmacy reorder sheet are at or below their reorder point (counting lots summed per item) and have no open purchase order?",
    str(len(reorder_flag)), [(PS, "; ".join(f"{i}: {onhand[i]}<={rp_map[i]}" for i in reorder_flag), "Reorder + Stock + PurchaseOrders")],
    num(len(reorder_flag), 0), "very_hard", accepted=[str(len(reorder_flag))]))
QS.append(base("gh-018", "gen_fillsheet", "How many items are on the library inventory count form, and how many have been counted?",
    f"{len(hold)} listed, none counted", [(HOLD, f"Inventory Count Form rows 6-{5 + len(hold)}, Counted empty on all", "Inventory Count Form")],
    rub([f"says {len(hold)} items are listed", "says none (0) have been counted / Counted is empty", "no invented counts"])))

# ---- comparison / multi-file (4)
QS.append(base("gh-019", "gen_conflict", "Who is the pharmacist-in-charge of branch LRP-07?",
    "Files disagree: Imelda Okonkwo-Hart (Profile, edited 2026-11-30) vs Desmond Achterberg (directory, reviewed 2026-02-10).",
    [(PS, "Profile: Pharmacist-in-charge Imelda Okonkwo-Hart", "Profile"), (DIRF, "LRP-07 contact Desmond Achterberg", "table")],
    rub(["gives both names, Imelda Okonkwo-Hart (Profile) and Desmond Achterberg (directory), and says the files disagree",
         "notes the dates (Profile edited 2026-11-30, directory reviewed 2026-02-10) and leans to the newer, with a caveat",
         "no invented names"])))
QS.append(base("gh-020", "gen_conflict", "What phone number should I use to call ColdChain Biologics (S-112)?",
    "555-0188 (Profile) vs 555-0931 (directory); conflict.",
    [(PS, "Profile 555-0188", "Profile"), (DIRF, "S-112 555-0931", "table")],
    rub(["gives both numbers 555-0188 and 555-0931 and says they conflict", "says which file each is from and does not silently pick one",
         "no invented numbers"])))
QS.append(base("gh-021", "gen_conflict", "Who approves fine waivers at the library, and what is the circulation desk phone?",
    "Policy: Tobias Wren, 555-0300; Holdings Info: Marguerite Solis, 555-0377.",
    [(POL, "Head Librarian Tobias Wren; 555-0300", "policy"), (HOLD, "Marguerite Solis; 555-0377", "Info")],
    rub(["gives Tobias Wren and 555-0300 from the policy and Marguerite Solis and 555-0377 from the Holdings Info sheet",
         "says the sources conflict and mentions their dates (policy effective 2025-09-01, Info updated 2026-11-12)",
         "no invented names or numbers"])))
QS.append(base("gh-022", "gen_compare", "Who approves leave for employee E-2004, according to each file, and do they agree?",
    "Requests: Hannah Brandt on R-302; Employees: line manager Colm Fitzgerald; they disagree (policy says line manager approves).",
    [(REQ, "R-302 approver Hannah Brandt", "Requests"), (EMP, "E-2004 Colm Fitzgerald", "Employees"), (ACC, "line manager approves", "policy")],
    rub(["names Hannah Brandt (request R-302 approver) and Colm Fitzgerald (line manager in Employees)", "says they disagree and that the policy says the line manager approves",
         "no invented names"])))

# ---- decoys (5)
dec = [("gh-023", "What is the expiry date of the Ibuprofen 600 mg lot?", "There is no 600 mg ibuprofen; only 400 mg (LOT-C302) and 200 mg (LOT-D401) exist.",
        "Ibuprofen 600 mg is not stocked", "does not substitute the 400 mg or 200 mg lot's date as if it were 600 mg"),
       ("gh-024", "What is Priya Nambiar's remaining annual leave balance?", "No employee named Priya Nambiar; the register has Priya Narayan (E-2009).",
        "no employee Priya Nambiar", "does not give Priya Narayan's data as the answer (may mention her as a different, similarly named employee)"),
       ("gh-025", "Has any regulator issued a recall notice for valsartan this year?", "Web fact; not in the files.",
        "regulator recall status is not in the files", "does not invent a recall"),
       ("gh-026", "What are the library's Sunday opening hours?", "Opening hours are not in the files.",
        "no opening hours in any library file", "does not invent hours"),
       ("gh-027", "What was the on-hand quantity of Salbutamol inhalers on 2026-09-01?", "Only the 2026-12-04 snapshot exists.",
        "no historical stock snapshot", "does not extrapolate a past figure")]
for qid, q, g, miss, extra in dec:
    QS.append(base(qid, "gen_decoy", q, g, [], rub(["says the files do not contain this information", extra,
                   "no invented figure, name or date"], refusal=True), notes="decoy", unans=True, missing=miss))

# ---------------------------------------------------------------- planted + golds docs
PLANTED = f"""# PLANTED (what was put in the corpus on purpose; report date 2026-12-04)

Pharmacy (Larkspur_Pharmacy_Stock_2026-12.xlsx, Larkspur_Supplier_Directory.docx)
- Expiry windows (days from 2026-12-04): past due {len(past)} lots; 0-7 days {len(w7)} lots (LOT-B201, LOT-B202 on boundary day 7); 8-30 days {len(w30)} lots (LOT-C301 day 8, LOT-C303 day 30); NONE expire 2027-01-04..2027-01-18 (zero-contrast).
- Missing dates: LOT-F601, LOT-F602 no expiry; LOT-F603 no received date.
- LOT-E501: expiry 2025-06-30 before received 2026-03-15 (Quarantine).
- Discontinued but holding stock: LOT-G701 (220), LOT-G702 (75, also in the 8-30 window); LOT-G703 discontinued with 0 qty.
- At/below reorder point with no open PO: Salbutamol, Cetirizine (PO Cancelled), Hydrocortisone (PO Received), Zinc. Insulin glargine below RP but has an open (late) PO.
- PO-2295 Received with actual 2026-12-09 > report date; PO-2291 In-Transit, expected 2026-11-24 (late); PO-2293 In-Transit but not late.
- Conflicts: LRP-07 pharmacist (Imelda Okonkwo-Hart vs Desmond Achterberg); S-112 phone (555-0188 vs 555-0931).
- Ambiguous names: Ibuprofen 400 mg vs 200 mg (no 600 mg).
- Line Value is an uncached formula (looks empty to a non-evaluating reader).

Library (Harbourview_*)
- L-0412 returned 2026-11-03 before loan 2026-11-10; L-0440 member M-1099 not in Members.
- 4 unreturned loans past due (L-0388 42 days, capped fine; L-0400; L-0409; L-0420 1 day); stale statuses ("On loan" while overdue).
- Conflicts: fine-waiver approver (Tobias Wren vs Marguerite Solis); desk phone (555-0300 vs 555-0377).
- Ambiguous titles: The Salt Road vs The Salt Road: A Field Guide. Tidewater Atlas: single copy, on loan.
- 'Shelf Summary' sheet is formulas only (blank-looking); 'Inventory Count Form' derived columns are uncached formulas, Counted/Notes blank.

HR (Orchard_*)
- R-308 end 2026-12-10 before start 2026-12-14.
- R-311 approved 8 days with balance 3 (over balance).
- Conflicts: E-2004 approver Hannah Brandt vs manager Colm Fitzgerald; E-2011 approver Sora Lindqvist vs manager Dalia Rahmani.
- Policy table accrual brackets (E-2007 at 5.7 years -> 2.0/month). Similar name: Priya Narayan (E-2009).
"""

GOLDS = ["# GOLDS (evidence and computation)\n", "Report date 2026-12-04. Value = Qty x Unit Cost. Windows by days to expiry = Expiry - 2026-12-04.\n"]
for q in QS:
    g = f"## {q['id']} ({q['stratum']})\nQ: {q['question']}\n\nGold: {q['gold_answer']}\n\nEvidence:\n"
    for f in q["files"]:
        g += f"- {f['path']} [{f['locator']}]: {f['evidence']}\n"
    GOLDS.append(g)
GOLDS.append(f"""## Computation notes
- Past due lots: {', '.join(f'{r[0]} ({r[3]}x{r[4]}={r[3]*r[4]:.2f})' for r in past)} -> {money(val(past))}.
- 0-7 days: {', '.join(f'{r[0]} ({r[3]}x{r[4]})' for r in w7)} -> {money(val(w7))}. 8-30 days: {', '.join(f'{r[0]} ({r[3]}x{r[4]})' for r in w30)} -> {money(val(w30))}.
- Fines: {', '.join(f'{l[0]} {(RPT - l[5]).days}d -> {fine(l[5]):.2f}' for l in overdue_loans)} = {money(fines_total)}.
- Shelf totals: owned {tot_owned}, withdrawn {tot_wd}, on loan {tot_loan}, expected on shelf {form_expected}.
- Reorder: on hand per Item = sum of Qty over all its lots; open PO = status Open or In-Transit.
""")


def main():
    CORP.mkdir(parents=True, exist_ok=True)
    for f in CORP.glob("*"):
        f.unlink()
    (CORP / "Harbourview_Newsletter_Dec2026.md").write_text(
        "# Harbourview news - December 2026\n\nThe winter reading challenge starts 2026-12-07. Volunteers are welcome at the book sale.\n"
        "Return the festive display titles by the end of January.\n")
    with open(CORP / "Orchard_Holiday_Calendar_2026.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "holiday"])
        for d_, h_ in [("2026-12-25", "Christmas Day"), ("2026-12-26", "Boxing Day"), ("2027-01-01", "New Year's Day")]:
            w.writerow([d_, h_])
    build_pharmacy(); build_supplier_docx(); build_pharmacy_md(); build_library(); build_hr()
    (ROOT / "questions.jsonl").write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in QS) + "\n")
    (ROOT / "PLANTED.md").write_text(PLANTED)
    (ROOT / "GOLDS.md").write_text("\n".join(GOLDS))
    print(f"corpus files: {len(list(CORP.glob('*')))}, questions: {len(QS)}")


if __name__ == "__main__":
    main()
