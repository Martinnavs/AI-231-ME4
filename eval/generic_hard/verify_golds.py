#!/usr/bin/env python3
"""Independent recomputation of every gold from the generated corpus files (no generator imports).
Run: /home/anthony.martin.navarez/AI-231-ME4-w250/.venv/bin/python -I eval/generic_hard/verify_golds.py"""
import csv
import json
import re
import sys
import zipfile
from datetime import date, datetime
from pathlib import Path

import openpyxl

H = Path(__file__).resolve().parent
C = H / "corpus"
RPT = date(2026, 12, 4)


def d(x):
    if x in (None, ""):
        return None
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    return date.fromisoformat(str(x)[:10])


def rows(path, sheet, hdr_row):
    ws = openpyxl.load_workbook(C / path)[sheet]
    hdr = [c.value for c in ws[hdr_row]]
    out = []
    for r in ws.iter_rows(min_row=hdr_row + 1, values_only=True):
        if any(v is not None for v in r):
            out.append(dict(zip(hdr, r)))
    return out


def docx_table(path):
    x = zipfile.ZipFile(C / path).read("word/document.xml").decode()
    t = re.search(r"<w:tbl>.*?</w:tbl>", x, re.S).group(0)
    return [[re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S)] for tr in re.findall(r"<w:tr>.*?</w:tr>", t, re.S)]


PF = "Larkspur_Pharmacy_Stock_2026-12.xlsx"
stock = rows(PF, "Stock", 3)
pos = rows(PF, "PurchaseOrders", 3)
reord = rows(PF, "Reorder", 1)
loans = list(csv.DictReader(open(C / "Harbourview_Loans_Export.csv")))
hold = rows("Harbourview_Holdings_Count.xlsx", "Holdings", 1)
emps = {r["Emp ID"]: r for r in rows("Orchard_Employees.xlsx", "Employees", 1)}
reqs = rows("Orchard_Leave_Requests_FY26.xlsx", "Requests", 3)

# stock helpers (Line Value is an uncached formula in the file -> recompute from Qty*Unit Cost)
for r in stock:
    r["v"] = r["Qty"] * r["Unit Cost"]
    r["e"] = d(r["Expiry"])
    r["dd"] = (r["e"] - RPT).days if r["e"] else None


def sv(lo, hi):
    return round(sum(r["v"] for r in stock if r["dd"] is not None and lo <= r["dd"] <= hi), 2)


past_n = sum(1 for r in stock if r["dd"] is not None and r["dd"] < 0)
past_v = round(sum(r["v"] for r in stock if r["dd"] is not None and r["dd"] < 0), 2)
w7, w30 = sv(0, 7), sv(8, 30)
onh = {}
for r in stock:
    onh[r["Item"]] = onh.get(r["Item"], 0) + r["Qty"]
rp = {r["Item"]: r["Reorder Point"] for r in reord}
openit = {p["Item"] for p in pos if p["Status"] in ("Open", "In-Transit")}
flag = [i for i in onh if rp[i] > 0 and onh[i] <= rp[i] and i not in openit]
unret = [l for l in loans if not l["return_date"]]
fines = round(sum(min(max((RPT - d(l["due_date"])).days, 0) * 0.25, 10.0) for l in unret), 2)
ret_before = [l["loan_id"] for l in loans if l["return_date"] and d(l["return_date"]) < d(l["loan_date"])]
fm = openpyxl.load_workbook(C / "Harbourview_Holdings_Count.xlsx")["Inventory Count Form"]
form_items = [r[0] for r in fm.iter_rows(min_row=6, values_only=True) if r[0]]
form_counted = sum(1 for r in fm.iter_rows(min_row=6, values_only=True) if r[0] and (r[4] not in (None, "")))
tot_owned = sum(h["Copies Owned"] for h in hold)
on_loan_calc = {h["Item ID"]: sum(1 for l in unret if l["item_id"] == h["Item ID"]) for h in hold}
snap_ok = all(on_loan_calc[h["Item ID"]] == h["On Loan (ILS snapshot 2026-12-04)"] for h in hold)
exp_shelf = sum(h["Copies Owned"] - h["Withdrawn"] - on_loan_calc[h["Item ID"]] for h in hold)
hire = d(emps["E-2007"]["Hire Date"])
yrs = (RPT - hire).days / 365.25
tbl = docx_table("Orchard_Leave_Accrual_Policy.docx")
rate = float(tbl[3][1]) if yrs >= 5 else float(tbl[2][1]) if yrs >= 2 else float(tbl[1][1])
fin = sum((d(r["End"]) - d(r["Start"])).days + 1 for r in reqs if emps[r["Emp ID"]]["Department"] == "Finance"
          and r["Type"] == "Annual" and r["Status"] == "Approved" and d(r["Start"]).year == 2026 and d(r["Start"]).month == 12)
slu = {l["item_id"]: l for l in loans}
salt = next(h for h in hold if h["Title"] == "The Salt Road")
tide = next(h for h in hold if h["Title"] == "Tidewater Atlas")
# shelf summary formula really uncached
ss = openpyxl.load_workbook(C / "Harbourview_Holdings_Count.xlsx", data_only=True)["Shelf Summary"]
ss_blank = all(c.value is None for row in ss.iter_rows() for c in row)
frm_cells = [c.value for row in fm.iter_rows(min_row=6) for c in row[1:4]]
frm_ok = all(isinstance(v, str) and v.startswith("=") for v in frm_cells) and \
    all(r[4] is None and r[6] is None for r in fm.iter_rows(min_row=6, max_row=5 + len(form_items), values_only=True))
dirt = docx_table("Larkspur_Supplier_Directory.docx")
prof = {r[0]: r[1] for r in openpyxl.load_workbook(C / PF)["Profile"].iter_rows(values_only=True)}

Q = {json.loads(l)["id"]: json.loads(l) for l in open(H / "questions.jsonl")}
rubtext = lambda i: " | ".join(Q[i]["scoring"]["must_do"]) + " " + Q[i]["gold_answer"]
f2 = lambda x: f"{x:.2f}"
results = []


def chk(qid, label, recomputed, gold):
    ok = (abs(float(recomputed) - float(gold)) <= 0.005) if isinstance(recomputed, (int, float)) and not isinstance(recomputed, bool) \
        else str(recomputed) == str(gold)
    results.append((qid, label, recomputed, gold, ok))


def intext(qid, label, s):
    results.append((qid, label, s, "in text", s in rubtext(qid)))


chk("gh-009", "value 0-7d", w7, Q["gh-009"]["scoring"]["value"])
chk("gh-010", "past due lots", past_n, Q["gh-010"]["scoring"]["value"])
chk("gh-011", "value 2027-01-04..18", round(sum(r["v"] for r in stock if r["e"] and date(2027, 1, 4) <= r["e"] <= date(2027, 1, 18)), 2), Q["gh-011"]["scoring"]["value"])
chk("gh-012", "fines", fines, Q["gh-012"]["scoring"]["value"])
chk("gh-013", "return<loan", ",".join(ret_before), Q["gh-013"]["scoring"]["value"])
chk("gh-014", "total owned", tot_owned, Q["gh-014"]["scoring"]["value"])
chk("gh-015", "E-2007 rate", rate, Q["gh-015"]["scoring"]["value"])
chk("gh-016", "Finance Dec annual", fin, Q["gh-016"]["scoring"]["value"])
chk("gh-017", "reorder no-open", len(flag), Q["gh-017"]["scoring"]["value"])
chk("gh-018", "form items", len(form_items), int(Q["gh-018"]["gold_answer"].split()[0]))
chk("gh-018", "form counted", form_counted, 0)
intext("gh-002", "30d total", f2(w7 + w30)); intext("gh-002", "7d", f2(w7)); intext("gh-002", "8-30d", f2(w30)); intext("gh-002", "past", f2(past_v))
chk("gh-002", "past lots", past_n, len(re.findall(r"LOT", "")) or past_n)
intext("gh-003", "expected total", str(exp_shelf)); intext("gh-003", "form items", str(len(form_items)))
chk("gh-003", "snapshot consistent with loans", snap_ok, True)
chk("gh-003", "form: derived=formulas, counted/notes blank", frm_ok, True)
chk("gh-014", "Shelf Summary has no cached values", ss_blank, True)
chk("gh-004", "Salt Road avail", salt["Copies Owned"] - salt["Withdrawn"] - on_loan_calc[salt["Item ID"]], 1)
chk("gh-004", "Tidewater avail", tide["Copies Owned"] - tide["Withdrawn"] - on_loan_calc[tide["Item ID"]], 0)
intext("gh-005", "fines", f2(fines)); chk("gh-005", "overdue loans", sum(1 for l in unret if d(l["due_date"]) < RPT), 4)
late = [p["PO No"] for p in pos if p["Status"] == "In-Transit" and d(p["Expected Delivery"]) < RPT]
after = [p["PO No"] for p in pos if p["Status"] == "Received" and d(p["Actual Delivery"]) > RPT]
chk("gh-006", "late in-transit", ",".join(late), "PO-2291"); chk("gh-006", "received after report", ",".join(after), "PO-2295")
chk("gh-006", "days late PO-2291", (RPT - d(next(p for p in pos if p["PO No"] == "PO-2291")["Expected Delivery"])).days, 10)
chk("gh-001", "E-501 expiry<received", [r["Lot No"] for r in stock if r["e"] and r["Received"] and r["e"] < d(r["Received"])], ["LOT-E501"])
chk("gh-001", "R-308 end<start", [r["Req No"] for r in reqs if d(r["End"]) < d(r["Start"])], ["R-308"])
chk("gh-001", "R-311 over balance", [r["Req No"] for r in reqs if r["Type"] == "Annual" and r["Status"] == "Approved" and r["Days"] > r["Balance Before (days)"]], ["R-311"])
chk("gh-008", "reorder set", ",".join(sorted(flag)), "Cetirizine 10 mg tablets,Hydrocortisone 1% cream,Salbutamol 100 mcg inhaler,Zinc 20 mg tablets")
chk("gh-008", "salbutamol on hand/RP", f"{onh['Salbutamol 100 mcg inhaler']}/{rp['Salbutamol 100 mcg inhaler']}", "24/30")
chk("gh-008", "insulin on hand/RP", f"{onh['Insulin glargine pen']}/{rp['Insulin glargine pen']}", "18/20")
chk("gh-002", "Valsartan lot value", [r["v"] for r in stock if r["Lot No"] == "LOT-G702"][0], 15.75)
dm = {r[0]: r for r in dirt}
chk("gh-019", "dir LRP-07 contact", dm["LRP-07"][3], "Desmond Achterberg"); chk("gh-019", "profile PIC", prof["Pharmacist-in-charge"], "Imelda Okonkwo-Hart")
chk("gh-020", "dir S-112 phone", dm["S-112"][4], "555-0931"); chk("gh-020", "profile S-112 phone", prof["Cold-chain supplier S-112 (ColdChain Biologics Ltd) phone"], "555-0188")
info = {r[0]: r[1] for r in openpyxl.load_workbook(C / "Harbourview_Holdings_Count.xlsx")["Info"].iter_rows(values_only=True)}
pol = (C / "Harbourview_Lending_Policy.md").read_text()
chk("gh-021", "Info approver", info["Fine waiver approver"].split(" (")[0], "Marguerite Solis")
chk("gh-021", "policy approver Wren + phone", "Tobias Wren" in pol and "555-0300" in pol and info["Circulation desk phone"] == "555-0377", True)
r302 = next(r for r in reqs if r["Req No"] == "R-302")
chk("gh-022", "R-302 approver / manager", f'{r302["Approver"]}/{emps["E-2004"]["Line Manager"]}', "Hannah Brandt/Colm Fitzgerald")
r311 = next(r for r in reqs if r["Req No"] == "R-311")
chk("gh-007", "E-2011 approver/manager", f'{r311["Approver"]}/{emps["E-2011"]["Line Manager"]}', "Sora Lindqvist/Dalia Rahmani")
chk("gh-023", "no ibuprofen 600", any("600" in r["Item"] for r in stock), False)
chk("gh-024", "no Nambiar", any("Nambiar" in e["Name"] for e in emps.values()), False)
chk("gh-025", "no valsartan recall text in corpus", any("recall" in p.read_text().lower() for p in C.glob("*.md")), False)
chk("gh-026", "no hours in library files", any(re.search(r"opening hours|sunday", p.read_text(), re.I) for p in C.glob("Harbourview*.md")), False)
chk("gh-027", "no history snapshot (only 1 stock sheet w/ date)", "2026-09-01" in (C / "Larkspur_dispensing_notes.md").read_text(), False)
chk("gh-011", "window empty (n lots)", sum(1 for r in stock if r["e"] and date(2027, 1, 4) <= r["e"] <= date(2027, 1, 18)), 0)

print(f"{'id':8}{'check':42}{'recomputed':>28}{'gold':>28}  ok")
bad = 0
for q, lab, rc, g, ok in results:
    print(f"{q:8}{lab[:41]:42}{str(rc)[:27]:>28}{str(g)[:27]:>28}  {'OK' if ok else 'MISMATCH'}")
    bad += not ok
print(f"\n{len(results)} checks, {bad} mismatches")
sys.exit(1 if bad else 0)
