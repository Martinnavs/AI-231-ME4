"""Offline unit and integration tests for uncached XLSX formula evaluation (ticket 390a)."""

from __future__ import annotations

import datetime as dt
import importlib.metadata
import io
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest

from voice_agent.rag import readers
from voice_agent.rag.xlsx_formulas import Overlay, evaluate_workbook, has_uncached_formulas

openpyxl = pytest.importorskip("openpyxl")


def _save_and_eval(
    wb: Any,
    tmp_path: Path,
    *,
    name: str = "book.xlsx",
    today: dt.date = dt.date(2026, 12, 4),
    read_only: bool = True,
) -> tuple[bytes, Overlay]:
    path = tmp_path / name
    wb.save(path)
    raw = path.read_bytes()
    wb_f = openpyxl.load_workbook(io.BytesIO(raw), read_only=read_only, data_only=False)
    wb_v = openpyxl.load_workbook(io.BytesIO(raw), read_only=read_only, data_only=True)
    try:
        overlay = evaluate_workbook(wb_f, wb_v, today=today)
    finally:
        wb_f.close()
        wb_v.close()
    return raw, overlay


def _wb_bytes(wb: Any) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_arithmetic_unary_concat_and_comparisons(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Ops"
    ws.append(["A", "B", "Label", "Add", "Sub", "Mul", "Div", "Pow", "Neg", "Cat", "Cmp"])
    ws.append(
        [
            10,
            2,
            "SKU",
            "=A2+B2",
            "=A2-B2",
            "=A2*B2",
            "=A2/B2",
            "=A2^B2",
            "=-A2",
            '=C2&"-"&A2',
            "=A2>B2",
        ]
    )
    ws.append(
        [
            3,
            3,
            "ok",
            "=A3=B3",
            "=A3<>B3",
            "=A3<=B3",
            "=A3>=B3",
            "=A3<B3",
            '=UPPER(C3)="OK"',
            "=TRUE",
            "=FALSE",
        ]
    )

    _, ov = _save_and_eval(wb, tmp_path)
    assert ov[("Ops", 2, 4)] == 12
    assert ov[("Ops", 2, 5)] == 8
    assert ov[("Ops", 2, 6)] == 20
    assert ov[("Ops", 2, 7)] == 5
    assert ov[("Ops", 2, 8)] == 100
    assert ov[("Ops", 2, 9)] == -10
    assert ov[("Ops", 2, 10)] == "SKU-10"
    assert ov[("Ops", 2, 11)] is True

    assert ov[("Ops", 3, 4)] is True
    assert ov[("Ops", 3, 5)] is False
    assert ov[("Ops", 3, 6)] is True
    assert ov[("Ops", 3, 7)] is True
    assert ov[("Ops", 3, 8)] is False
    assert ov[("Ops", 3, 9)] is True
    assert ov[("Ops", 3, 10)] is True
    assert ov[("Ops", 3, 11)] is False


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ('=IF(A2>5,"Big","Small")', "Big"),
        ('=IF(A2=0,"Zero",100/A2)', 10),
        ('=IFERROR(1/0,"caught")', "caught"),
        ("=IFERROR(A2+5,0)", 15),
        ("=AND(A2>5,B2<5)", True),
        ("=AND(A2>20,B2<5)", False),
        ("=OR(A2>20,B2<5)", True),
        ("=OR(A2>20,B2>20)", False),
        ("=NOT(A2>20)", True),
        ("=SUM(A2:A4)", 18),
        ("=COUNT(A2:A4)", 3),
        ("=COUNTA(C2:C4)", 2),
        ('=COUNTIF(C2:C4,"Active")', 2),
        ('=COUNTIFS(C2:C4,"Active",A2:A4,">4")', 2),
        ('=SUMIF(C2:C4,"Active",A2:A4)', 15),
        ('=SUMIFS(A2:A4,C2:C4,"Active",B2:B4,">=2")', 15),
        ("=SUMPRODUCT(A2:A4,B2:B4)", 42),
        ("=AVERAGE(A2:A4)", 6),
        ('=AVERAGEIF(C2:C4,"Active",A2:A4)', 7.5),
        ('=AVERAGEIF(A2:A4,">4")', 7.5),
        ('=AVERAGEIFS(A2:A4,C2:C4,"Active",B2:B4,"=2")', 7.5),
        ('=MINIFS(A2:A4,C2:C4,"Active")', 5),
        ('=MAXIFS(A2:A4,C2:C4,"Active")', 10),
        ('=IFERROR(AVERAGEIF(C2:C4,"Missing",A2:A4),0)', 0),
        ('=COUNTIF(C2:C4,"=Active")', 2),
        ('=COUNTIF(C2:C4,"")', 1),
        ("=MIN(A2:A4)", 3),
        ("=MAX(A2:A4)", 10),
        ("=ROUND(14.925,2)", 14.93),
        ("=ROUND(1234,-2)", 1200),
        ("=ABS(-42.5)", 42.5),
        ('=VLOOKUP("K2",D2:E4,2,FALSE)', 200),
        ('=VLOOKUP("K3",D2:E4,2,0)', 300),
        ('=INDEX(E2:E4,MATCH("K2",D2:D4,0))', 200),
        ('=MATCH("K3",D2:D4,0)', 3),
        ('=DATEVALUE("2026-12-10")', dt.date(2026, 12, 10)),
        ("=DATEVALUE(46360)", dt.date(2026, 12, 4)),
        ("=TODAY()", dt.date(2026, 12, 4)),
        ("=DATE(2026,13,2)", dt.date(2027, 1, 2)),
        ('=LEFT("Inventory",3)', "Inv"),
        ('=RIGHT("Inventory",4)', "tory"),
        ('=LEN("Inventory")', 9),
        ('=UPPER("Inventory")', "INVENTORY"),
        ('=LOWER("Inventory")', "inventory"),
    ],
)
def test_supported_functions(tmp_path: Path, formula: str, expected: Any) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Funcs"
    ws.append(["A", "B", "Status", "Key", "Val", "Out"])
    ws.append([10, 2, "Active", "K1", 100, formula])
    ws.append([5, 2, "Active", "K2", 200, None])
    ws.append([3, 4, None, "K3", 300, None])

    _, ov = _save_and_eval(wb, tmp_path, today=dt.date(2026, 12, 4))
    assert ov[("Funcs", 2, 6)] == expected


def test_relative_ref_column_and_consistency_report(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(["X", "Y", "Consistent", "Inconsistent"])
    for r in range(2, 7):
        ws.append([r, r * 10, f"=A{r}+B{r}", f"=A{r}*2" if r != 4 else f"=A{r}*3"])

    _, ov = _save_and_eval(wb, tmp_path)
    for r in range(2, 7):
        assert ov[("Sheet1", r, 3)] == r + r * 10
        assert ov[("Sheet1", r, 4)] == (r * 3 if r == 4 else r * 2)

    by_col = {(c.sheet, c.col): c for c in ov.columns}
    col_c = by_col[("Sheet1", 3)]
    col_d = by_col[("Sheet1", 4)]
    assert col_c.consistent is True
    assert col_c.row_count == 5
    assert col_c.patterns == ("=A2+B2",)
    assert col_d.consistent is False
    assert col_d.row_count == 5
    assert len(col_d.patterns) == 2


def test_cross_sheet_vlookup_and_quoted_sheet_ref(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    inv = wb.active
    assert inv is not None
    inv.title = "Inventory"
    inv.append(["SKU", "SupID", "Supplier Name", "Unit Cost"])
    inv.append(["SE7-BESO-0001", "SUP-01", "=VLOOKUP(B2,'Supplier List'!$A:$C,2,FALSE)", 30.5])

    sup = wb.create_sheet("Supplier List")
    sup.append(["SupID", "Name", "LeadDays"])
    sup.append(["SUP-01", "Nestlé Philippines", 3])

    _, ov = _save_and_eval(wb, tmp_path)
    assert ov[("Inventory", 2, 3)] == "Nestlé Philippines"


def test_dependency_order_across_computed_columns(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Inventory"
    # Deliberately put Stock Value BEFORE Total Qty to verify topological sort, not col order.
    ws.append(["UnitCost", "StockValue", "StoreQty", "WhseQty", "TotalQty"])
    ws.append([30.5, "=E2*A2", 38, 13, "=C2+D2"])
    ws.append([10.0, "=E3*A3", 5, 15, "=C3+D3"])

    dash = wb.create_sheet("Dashboard")
    dash.append(["KPI", "Value"])
    dash.append(["Total Stock Value", "=SUM(Inventory!$B:$B)"])
    dash.append(["Total Units", "=SUM(Inventory!$E:$E)"])
    dash.append(["Double Value", "=B2*2"])

    _, ov = _save_and_eval(wb, tmp_path)
    assert ov[("Inventory", 2, 5)] == 51
    assert ov[("Inventory", 2, 2)] == 1555.5
    assert ov[("Inventory", 3, 5)] == 20
    assert ov[("Inventory", 3, 2)] == 200
    assert ov[("Dashboard", 2, 2)] == 1755.5
    assert ov[("Dashboard", 3, 2)] == 71
    assert ov[("Dashboard", 4, 2)] == 3511


def test_cycles_marked_unsupported_and_sibling_still_computes(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Cycles"
    ws.append(["A", "B", "Self", "Good", "Input"])
    ws.append(["=B2+1", "=A2+1", "=C2+1", "=E2*10", 7])

    _, ov = _save_and_eval(wb, tmp_path)
    assert ("Cycles", 2, 1) not in ov
    assert ("Cycles", 2, 2) not in ov
    assert ("Cycles", 2, 3) not in ov
    assert ov[("Cycles", 2, 4)] == 70

    unsup_cols = {(u.sheet, u.col): u.reason for u in ov.unsupported}
    assert unsup_cols[("Cycles", 1)] == "cycle"
    assert unsup_cols[("Cycles", 2)] == "cycle"
    assert unsup_cols[("Cycles", 3)] == "cycle"


def test_unsupported_function_leaves_blank_and_reports(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "S"
    ws.append(["Date", "Week", "Good"])
    ws.append([dt.date(2026, 12, 4), "=WEEKNUM(A2)", "=10+5"])

    _, ov = _save_and_eval(wb, tmp_path)
    assert ("S", 2, 2) not in ov
    assert ov[("S", 2, 3)] == 15
    assert ov.unsupported_column_count == 1
    assert ov.unsupported[0].col_letter == "B"
    assert "WEEKNUM" in ov.unsupported[0].reason


def test_countif_sumif_operators_and_cell_criterion(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    inv = wb.active
    assert inv is not None
    inv.title = "Inventory"
    inv.append(["Category", "Qty", "Value"])
    inv.append(["Drinks", 10, 100])
    inv.append(["Drinks", 2, 20])
    inv.append(["Snacks", 8, 80])

    cat = wb.create_sheet("Categories")
    cat.append(["Category", "Count", "SumVal", "GtFiveCount", "GtFiveSum"])
    cat.append(
        [
            "Drinks",
            "=COUNTIF(Inventory!$A:$A,$A2)",
            "=SUMIF(Inventory!$A:$A,$A2,Inventory!$C:$C)",
            '=COUNTIF(Inventory!$B:$B,">5")',
            '=SUMIF(Inventory!$B:$B,">5",Inventory!$C:$C)',
        ]
    )
    cat.append(
        [
            "Snacks",
            "=COUNTIF(Inventory!$A:$A,$A3)",
            "=SUMIF(Inventory!$A:$A,$A3,Inventory!$C:$C)",
            None,
            None,
        ]
    )

    _, ov = _save_and_eval(wb, tmp_path)
    assert ov[("Categories", 2, 2)] == 2
    assert ov[("Categories", 2, 3)] == 120
    assert ov[("Categories", 2, 4)] == 2
    assert ov[("Categories", 2, 5)] == 180
    assert ov[("Categories", 3, 2)] == 1
    assert ov[("Categories", 3, 3)] == 80


def test_today_policy_workbook_report_date_vs_ingest_fallback(tmp_path: Path) -> None:
    wb_with = openpyxl.Workbook()
    dash = wb_with.active
    assert dash is not None
    dash.title = "Dashboard"
    dash.append(["Report Date", "2026-03-15"])
    dash.append(["As Of Formula", "=TODAY()"])
    dash.append(["Days Left", '=DATEVALUE("2026-03-20")-TODAY()'])

    _, ov_with = _save_and_eval(
        wb_with, tmp_path, name="with_date.xlsx", today=dt.date(2026, 12, 4)
    )
    assert ov_with.today == dt.date(2026, 3, 15)
    assert ov_with.today_source == "workbook"
    assert ov_with[("Dashboard", 2, 2)] == dt.date(2026, 3, 15)
    assert ov_with[("Dashboard", 3, 2)] == 5

    wb_without = openpyxl.Workbook()
    ws = wb_without.active
    assert ws is not None
    ws.title = "Summary"
    ws.append(["Today", "=TODAY()"])

    _, ov_without = _save_and_eval(
        wb_without, tmp_path, name="no_date.xlsx", today=dt.date(2026, 12, 4)
    )
    assert ov_without.today == dt.date(2026, 12, 4)
    assert ov_without.today_source == "ingest"
    assert ov_without[("Summary", 1, 2)] == dt.date(2026, 12, 4)


def test_read_xlsx_unchanged_without_uncached_formulas_and_flag_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wb_plain = openpyxl.Workbook()
    ws_p = wb_plain.active
    assert ws_p is not None
    ws_p.title = "Plain"
    ws_p.append(["Item", "Qty"])
    ws_p.append(["Water", 5])
    plain_bytes = _wb_bytes(wb_plain)
    assert not has_uncached_formulas(plain_bytes)

    monkeypatch.delenv("VOICE_AGENT_RAG_XLSX_FORMULAS", raising=False)
    res_on = readers.read_xlsx(plain_bytes)
    monkeypatch.setenv("VOICE_AGENT_RAG_XLSX_FORMULAS", "0")
    res_off = readers.read_xlsx(plain_bytes)
    assert res_on == res_off
    assert "+xf" not in res_on.converter
    assert "Formula values computed" not in res_on.text

    # Cached formula workbook (inject <v>42</v> inside <c><f>...</f></c>)
    wb_cached = openpyxl.Workbook()
    ws_c = wb_cached.active
    assert ws_c is not None
    ws_c.title = "Cached"
    ws_c.append(["Val", "Formula"])
    ws_c.append([40, "=A2+2"])
    uncached_bytes = _wb_bytes(wb_cached)
    assert has_uncached_formulas(uncached_bytes)

    buf = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(uncached_bytes), "r") as zin,
        zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = data.replace(b"<f>A2+2</f>", b"<f>A2+2</f><v>42</v>")
            zout.writestr(item, data)
    cached_bytes = buf.getvalue()
    assert not has_uncached_formulas(cached_bytes)

    monkeypatch.delenv("VOICE_AGENT_RAG_XLSX_FORMULAS", raising=False)
    c_on = readers.read_xlsx(cached_bytes)
    monkeypatch.setenv("VOICE_AGENT_RAG_XLSX_FORMULAS", "0")
    c_off = readers.read_xlsx(cached_bytes)
    assert c_on == c_off
    assert "42" in c_on.text
    assert "+xf" not in c_on.converter


def test_read_xlsx_renders_computed_values_and_respects_flag_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wb = openpyxl.Workbook()
    dash = wb.active
    assert dash is not None
    dash.title = "Dashboard"
    dash.append(["As of", "2026-12-01"])
    dash.append(["Total", "=SUM(Items!$D:$D)"])
    dash.append(["Unsupported", "=WEEKNUM(A1)"])

    items = wb.create_sheet("Items")
    items.append(["SKU", "Store", "Whse", "TotalQty"])
    items.append(["SKU-1", 38, 13, "=B2+C2"])

    raw = _wb_bytes(wb)
    expected_label = f"direct-openpyxl-{importlib.metadata.version('openpyxl')}+xf"

    monkeypatch.delenv("VOICE_AGENT_RAG_XLSX_FORMULAS", raising=False)
    res_on = readers.read_xlsx(raw)
    assert res_on.status == "ok"
    assert res_on.converter == expected_label
    assert "| SKU-1 | 38 | 13 | 51 |" in res_on.text
    assert "| Total | 51 |" in res_on.text
    assert "| Unsupported |  |" in res_on.text
    assert "Formula values computed at ingest on " in res_on.text
    assert "(as of 2026-12-01); 1 columns could not be computed" in res_on.text

    monkeypatch.setenv("VOICE_AGENT_RAG_XLSX_FORMULAS", "0")
    res_off = readers.read_xlsx(raw)
    assert res_off.status == "ok"
    assert "+xf" not in res_off.converter
    assert "| SKU-1 | 38 | 13 |  |" in res_off.text
    assert "Formula values computed" not in res_off.text


def test_read_xlsx_all_unsupported_no_xf_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "OnlyBad"
    ws.append(["Date", "Bad"])
    ws.append(["2026-12-04", "=WEEKNUM(A2)"])
    raw = _wb_bytes(wb)

    monkeypatch.delenv("VOICE_AGENT_RAG_XLSX_FORMULAS", raising=False)
    res = readers.read_xlsx(raw)
    assert res.status == "ok"
    assert "+xf" not in res.converter
    assert "1 columns could not be computed" in res.text
    assert "| 2026-12-04 |  |" in res.text


def test_seven_eleven_style_inventory_and_perf(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    dash = wb.active
    assert dash is not None
    dash.title = "Dashboard"
    dash.append(["Report Date", dt.date(2026, 12, 4)])
    dash.append(["Total SKUs", "=COUNTA(Inventory!$A$2:$A$1556)"])
    dash.append(["Active SKUs", '=COUNTIF(Inventory!$G:$G,"Active")'])
    dash.append(["Total Units on Hand", "=SUM(Inventory!$E:$E)"])
    dash.append(["Total Stock Value", "=SUMPRODUCT(Inventory!$E:$E,Inventory!$C:$C)"])
    dash.append(["Out-of-Stock SKUs", '=COUNTIF(Inventory!$H:$H,"Out of Stock")'])

    sup = wb.create_sheet("Suppliers")
    sup.append(["ID", "Name"])
    sup.append(["SUP-1", "Nestlé Philippines"])

    inv = wb.create_sheet("Inventory")
    inv.append(
        [
            "SKU",
            "SellingPrice",
            "UnitCost",
            "StoreQty",
            "TotalQty",
            "StockValue",
            "Active",
            "ItemStatus",
            "SupplierID",
            "SupplierName",
            "ProfitUnit",
            "Expiry",
            "DaysToExpiry",
            "ExpiryStatus",
        ]
    )
    inv.append(
        [
            "SE7-BESO-0001",
            45.43,
            30.5,
            38,
            "=D2+13",
            "=E2*C2",
            "Active",
            '=IF(E2=0,"Out of Stock",IF(E2<=10,"Reorder","OK"))',
            "SUP-1",
            "=VLOOKUP(I2,Suppliers!$A:$B,2,FALSE)",
            "=B2-C2",
            "2026-12-10",
            "=DATEVALUE(L2)-TODAY()",
            '=IF(L2<TODAY(),"Expired",IF(L2-TODAY()<=7,"Critical",IF(L2-TODAY()<=30,"Soon","OK")))',
        ]
    )
    for r in range(3, 1557):
        qty = 0 if r == 3 else 10
        inv.append(
            [
                f"SKU-{r}",
                20.0,
                10.0,
                qty,
                f"=D{r}+0",
                f"=E{r}*C{r}",
                "Active",
                f'=IF(E{r}=0,"Out of Stock",IF(E{r}<=10,"Reorder","OK"))',
                "SUP-1",
                f"=VLOOKUP(I{r},Suppliers!$A:$B,2,FALSE)",
                f"=B{r}-C{r}",
                "2027-02-01",
                f"=DATEVALUE(L{r})-TODAY()",
                f'=IF(L{r}<TODAY(),"Expired",IF(L{r}-TODAY()<=7,"Critical",'
                f'IF(L{r}-TODAY()<=30,"Soon","OK")))',
            ]
        )

    t0 = time.monotonic()
    _, ov = _save_and_eval(wb, tmp_path, name="perf.xlsx")
    elapsed = time.monotonic() - t0

    assert elapsed < 2.0
    assert ov[("Inventory", 2, 5)] == 51
    assert ov[("Inventory", 2, 6)] == 1555.5
    assert ov[("Inventory", 2, 8)] == "OK"
    assert ov[("Inventory", 2, 10)] == "Nestlé Philippines"
    assert ov[("Inventory", 2, 11)] == 14.93
    assert ov[("Inventory", 2, 13)] == 6
    assert ov[("Inventory", 2, 14)] == "Critical"

    assert ov[("Dashboard", 2, 2)] == 1555
    # whole-column COUNTIF counts the header cell too (its text is "Active"), as Excel does
    assert ov[("Dashboard", 3, 2)] == 1556
    assert ov[("Dashboard", 4, 2)] == 51 + 1553 * 10
    assert ov[("Dashboard", 5, 2)] == 1555.5 + 1553 * 100.0
    assert ov[("Dashboard", 6, 2)] == 1
