"""V13 工作簿回归。独立核对公式和缓存，不打开 Excel，也不运行宏。"""
from contextlib import closing
from io import BytesIO
import re
from zipfile import ZipFile

import openpyxl
import pytest

from app.cost import BOTTOMUP_JOBS, calculate_cost
from app.cost.v13_export import export_v13_xlsm, find_template_path


MP = "Total Manpower & Make or buy"
FCA = "China&IC FCA"
EXEC = "Executive Summary"
TOTAL = "Total Cost"


def read_sheets(raw, *, formulas):
    with closing(openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=not formulas)) as wb:
        return {
            name: {cell.coordinate: cell.value for row in wb[name] for cell in row if cell.value is not None}
            for name in (MP, "Manpower Plan", FCA, "Cost Opp&Risk", EXEC, TOTAL, "Tax")
        }


def exported(**payload):
    result = calculate_cost(payload)
    raw = export_v13_xlsm(result)
    return result, read_sheets(raw, formulas=True), read_sheets(raw, formulas=False)


@pytest.mark.parametrize("name", ["inflation", "contingency", "overhead"])
def test_invalid_rate_cannot_reach_excel(name):
    with pytest.raises(ValueError):
        calculate_cost({"rates": {name: 0.60}})


@pytest.mark.parametrize("region", ["domestic", "overseas"])
def test_export_formula_totals_and_precise_rates(region):
    rates = dict(contingency=.5, inflation=.01456789876, overhead=.0222334455,
                 duty_rate=.13, margin=.123456789123)
    result, formulas, values = exported(region=region, rates=rates)
    f, tc, tax = formulas[TOTAL], values[TOTAL], values["Tax"]
    assert f["D22"] == "=SUM(D4:D21)/(1-E22)*E22"
    assert f["D20"] == f"=SUM(D4:D19)*{rates['inflation']}"
    assert f["D23"] == f"=SUM(D4:D22)*{rates['overhead']}"
    assert tc["E22"] == rates["contingency"]
    assert tc["C31"] == rates["margin"]
    direct = sum(tc[f"D{r}"] for r in range(4, 20))
    duty = direct * rates["duty_rate"] if region == "overseas" else 0
    assert tax["D4"] * tax["F4"] == pytest.approx(duty)
    assert tax["G9"] == tc["D21"] == pytest.approx(duty)
    cost = (direct * (1 + rates["inflation"]) + duty) / (1 - tc["E22"]) * (1 + rates["overhead"])
    assert tc["D24"] == pytest.approx(cost, rel=0, abs=.001)
    assert tc["D31"] == pytest.approx(cost / (1 - tc["C31"]), rel=0, abs=.001)
    assert round(tc["D31"], 2) == round(result["fused"]["price_ex_vat"], 2)
    assert "D22/D24" in f["E24"] and tc["E24"] == pytest.approx(1)
    assert values[EXEC]["C7"] == pytest.approx(cost)


def test_bid_labels_and_excluded_targets_with_mixed_risk_rows():
    risks = [
        dict(item="保留未启用的降本目标", cost_now=100000, cost_to_be=75000, include=False),
        dict(item="已启用降本", cost_now=50000, cost_to_be=40000, include=True),
        dict(item="风险增项", cost_now=0, cost_to_be=2000, include=True),
    ]
    r, formulas, values = exported(opp_risk=risks, fca=dict(bid_margin=.17, bid_discounts={"14": .5}))
    opp, fca = values["Cost Opp&Risk"], values[FCA]
    assert (opp["D4"], opp["E4"], opp["H4"]) == (100000, 75000, "N")
    assert (opp["D15"], opp["E15"]) == (150000, 117000)
    assert formulas[FCA]["D23"].count("SUMIF(") == 2
    assert formulas[FCA]["D23"].count('H4:H14,"Y"') == 2
    assert fca["D23"] == -8000 and fca["R23"] == -4000
    assert fca["P31"] == "Margin" and fca["P32"] == "Price w/o VAT"
    assert fca["R31"] == .17
    assert fca["R32"] == pytest.approx(fca["R29"] / .83)
    assert fca["D29"] == pytest.approx(r["fused"]["total_cost"] - 8000)
    for hours, cost, eur, share in ("CDEF", "JKLM", "QRST"):
        assert fca[f"{hours}13"] > 0
        subtotal = sum(fca[f"{hours}{i}"] for i in range(13, 19))
        for row in (24, 29, 63):
            assert fca[f"{hours}{row}"] == pytest.approx(subtotal)
        for col in (cost, eur, share):
            bottom = sum(fca[f"{col}{i}"] for i in (65, 67, 69, 71, 73, 75))
            assert fca[f"{col}63"] == pytest.approx(bottom)
            assert bottom == pytest.approx(fca[f"{col}29"])


@pytest.mark.parametrize(("region", "travel"), [("domestic", 165), ("overseas", 155.125), ("overseas", 55)])
def test_hourly_costs_by_location_and_travel(region, travel):
    jobs = [dict(row=job["row"], hours=100, source="manual", rates=[210, 168, 200, 105, 189],
                 shares=[0, 0, 1, 0, 0] if job["row"] == 4 else [.1, .25, .3, .15, .2])
            for job in BOTTOMUP_JOBS]
    r, formulas, values = exported(
        region=region, active_engine="bottomup",
        bottomup=dict(jobs=jobs, travel_rate=travel, direct_inputs={"D13": 12345.67}),
    )
    mp, plan = values[MP], values["Manpower Plan"]
    assert [mp[c+"61"] for c in "DEFGH"] == [0, 0, 0, 0, 1]
    assert (mp["L4"], mp["E4"], mp["F4"], mp["S7"]) == (200, 200, 20000, 100)
    assert mp["P40"] == (travel if region == "overseas" else 0)
    rows_used = set()
    for job in BOTTOMUP_JOBS:
        n = job["row"]
        formula = formulas[MP][f"L{n}"]
        row = re.match(rf"=SUMPRODUCT\(G{n}:K{n},D(\d+):H\1\)", formula)
        assert row, formula
        strategy = row.group(1)
        rows_used.add(strategy)
        assert [mp[f"{c}{n}"] for c in "GHIJK"] == [210, 168, 105, 189, 200]
        shares = [mp[f"{c}{strategy}"] for c in "DEFGH"]
        if n != 4:
            assert shares == [.1, .25, .15, .2, .3]
        assert mp["J"+strategy] + mp["K"+strategy] == pytest.approx(100)
        expected = sum(mp[f"{c}{n}"] * weight for c, weight in zip("GHIJK", shares))
        if job["travel"] and region == "overseas":
            extra = max(0, travel - 70) if job["deduct"] else travel
            assert "$P$40" in formula and ("MAX(" in formula) == job["deduct"]
            expected += extra * (shares[0] + shares[1] + shares[4])
        else:
            assert "$P$40" not in formula
        assert formulas[MP][f"E{n}"] == f"=L{n}"
        assert formulas[MP][f"F{n}"] == f"=D{n}*E{n}"
        assert mp[f"L{n}"] == mp[f"E{n}"] == pytest.approx(expected)
        assert mp[f"F{n}"] == pytest.approx(expected * 100)
    assert len(rows_used) == 42
    assert [plan[f"C{i}"] for i in (7, 8, 9, 11, 12, 13, 14)] == pytest.approx([35, 30, 35, 35, 30, 15, 20])
    assert [plan[f"C{i}"] for i in (15, 26, 30, 51)] == pytest.approx([400, 900, 200, 1900])
    assert values[FCA]["C29"] == pytest.approx(4200)
    assert values[EXEC]["B19"] == pytest.approx(600 + 12345.67 / mp["L19"])
    assert values[EXEC]["E17"] == pytest.approx(.65)
    assert values[EXEC]["F17"] == pytest.approx(.35)
    assert values[TOTAL]["D24"] == pytest.approx(r["bottomup"]["total_cost"])


def test_zero_totals_and_preserved_workbook_parts():
    raw = export_v13_xlsm(calculate_cost({"anchor_amount": 0}))
    with ZipFile(BytesIO(raw)) as actual, ZipFile(find_template_path()) as template:
        assert actual.testzip() is None
        for name in ("xl/vbaProject.bin", "xl/styles.xml"):
            assert actual.read(name) == template.read(name)
    formulas = read_sheets(raw, formulas=True)
    values = read_sheets(raw, formulas=False)
    for tab, cells in [(TOTAL, ("E4", "E24", "D27")), (FCA, ("F10", "M10", "T10")),
                       (EXEC, ("G9", "F53"))]:
        for ref in cells:
            assert "IF(" in formulas[tab][ref]
            assert values[tab][ref] == 0
    for sheet, cells in formulas.items():
        for ref, formula in cells.items():
            if isinstance(formula, str) and formula.startswith("="):
                assert "#REF!" not in formula
                assert ref in values[sheet] and values[sheet][ref] not in ("#REF!", "#DIV/0!", "#VALUE!")


@pytest.mark.parametrize("robots, plcs", [(0, 0), (0, 3), (8, 0)])
def test_engineering_parameters_and_absent_per_unit_indicators(robots, plcs):
    params = dict(robot_qty=robots, plc_qty=plcs, station_qty=25, fixture_qty=16, shift_count=1,
                  duration_months=12.5, complexity="complex", productivity_factor=.85)
    result, formulas, values = exported(active_engine="bottomup", engineering=params, anchor_amount=15_700_000)
    total, fca = values[TOTAL], values[FCA]
    assert total["H8"] == fca["C2"] == fca["J2"] == fca["Q2"] == robots
    assert total["H10"] == fca["C3"] == fca["J3"] == fca["Q3"] == plcs
    assert [total[f"H{i}"] for i in range(14, 20)] == [25, 16, "复杂", 12.5, 1, .85]
    for ref, qty, denominator, key in (
        ("H9", robots, "H8", "cost_per_robot"), ("H11", plcs, "H10", "cost_per_plc"),
        ("H12", plcs, "H10", "manpower_per_plc"),
    ):
        assert formulas[TOTAL][ref].startswith(f"=IF({denominator}>0,")
        assert total.get(ref) == result["kpi"][key]
        if not qty:
            assert ref not in total
    assert total["D31"] == pytest.approx(result["bottomup"]["price_ex_vat"])
    assert "D4、D10" in total["B28"] and "暂列 D4" in total["B28"]
    assert "未计入费用" in total["B28"]


def test_engineering_prediction_is_a_reference_not_an_override():
    jobs = [
        dict(row=4, hours=110.25, source="manual"),
        dict(row=5, hours=77.5, source="historical"),
        dict(row=6, hours=83.5, source="unverified"),
    ]
    payload = dict(engineering=dict(station_qty=7, fixture_qty=5), bottomup=dict(jobs=jobs))
    r, formulas, values = exported(**payload, active_engine="bottomup")
    mp = values[MP]
    for job in r["bottomup"]["jobs"]:
        row = job["row"]
        expression = formulas[MP][f"L{row}"]
        strategy = re.search(r",D(\d+):H", expression)[1]
        assert mp[f"I{strategy}"] == {4: "工程确认", 5: "历史实绩", 6: "待核验"}.get(row, "工程预测")
        assert mp[f"M{strategy}"] == job["predicted_hours"]
        assert mp[f"N{strategy}"] == job["basis"]
        assert mp[f"L{strategy}"] == mp[f"D{row}"] == job["hours"]
        assert formulas[MP][f"L{strategy}"] == f"=D{row}"
    assert mp["L61"] == 110.25 and mp["L61"] != mp["M61"]
    assert mp["L62"] == 77.5 and mp["L62"] != mp["M62"]
    _, _, td = exported(**payload)
    assert td[MP]["I61"] == "比例折算"
    assert td[MP]["M61"] == mp["M61"]
    assert td[MP]["L61"] == td[MP]["D4"] != mp["L61"]
    assert "工程核算" not in td[TOTAL]["B28"]
    _, _, hybrid = exported(**payload, fusion=dict(
        sources={"D7": "manual", "D8": "bottomup"}, manual_amounts={"D7": 1_000_000}))
    assert hybrid[MP]["I61"] == "手动折算"
    assert hybrid[MP]["I68"] == "工程预测"
    note = hybrid[TOTAL]["B28"]
    assert "测量、吊装" in note and "暂列" not in note and "包装运输" not in note


def test_standalone_cost_and_custom_template_keep_existing_notes(tmp_path):
    r = calculate_cost(dict(active_engine="bottomup", use_anchor_breakdown=True,
                            anchor_breakdown={"D4": 20000}, anchor_status={"D4": "partial"}))
    assert r["topdown"] is None
    values = read_sheets(export_v13_xlsm(r), formulas=False)
    assert "仅计已知金额" in values[TOTAL]["B28"]
    assert "暂列" not in values[TOTAL]["B28"]
    assert values[TOTAL]["D31"] == pytest.approx(r["bottomup"]["price_ex_vat"])

    # 自定义模板在原空白区域写有额外信息，导出不能覆盖。
    from app.cost.v13_export import _SheetPatcher
    template = tmp_path / "custom.xlsm"
    with ZipFile(find_template_path()) as orig, ZipFile(template, "w") as copy:
        for part in orig.infolist():
            raw = orig.read(part)
            if part.filename == "xl/worksheets/sheet5.xml":
                sp = _SheetPatcher(raw)
                sp.set_text("B28", "本地报价条款")
                sp.set_text("I14", "本地备注")
                raw = sp.to_bytes()
            if part.filename == "xl/worksheets/sheet7.xml":
                sp = _SheetPatcher(raw)
                sp.set_text("M61", "自定义工时字段")
                raw = sp.to_bytes()
            copy.writestr(part, raw)
    local = read_sheets(export_v13_xlsm(r, template), formulas=False)
    assert local[TOTAL]["B28"] == "本地报价条款"
    assert local[TOTAL]["I14"] == "本地备注"
    assert "仅计已知金额" in local[TOTAL]["I21"]
    assert local[MP]["M61"] == "自定义工时字段"
