"""全面测试统一成本测算模块（Top-Down、Bottom-Up、双引擎融合、清单解析、方案库、原版 V13 .xlsm 无损导出与 HTTP 接口）。"""
from io import BytesIO
from pathlib import Path
import sys
import zipfile

import openpyxl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.cost import calculate_cost, get_presets_payload, seed_bottomup
from app.cost.parser import parse_confirmed_workbook
from app.cost.v13_export import export_v13_xlsm, find_template_path


def _make_sample_list_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "设备清单"
    ws.append(["序号", "设备描述", "规格型号", "数量", "品牌", "修改单价", "币种"])
    ws.append([1, "六轴点焊机器人", "R-2000iC/210F", 10, "Fanuc", 280000, "CNY"])
    ws.append([2, "PLC 主控柜", "S7-1500", 2, "Siemens", 120000, "CNY"])
    ws.append([3, "下车体定位夹具", "定制工装", 4, "COMAU", 150000, "CNY"])
    ws.append([4, "激光焊接头", "PFO33", 1, "Trumpf", 20000, "EUR"])
    ws.append([5, "易损件备件包", "1年备件", 1, "COMAU", 50000, "CNY"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_four_presets_v13_closure_and_reconciliation():
    for biz in ("biw", "powertrain"):
        for reg in ("domestic", "overseas"):
            res = calculate_cost({
                "business": biz,
                "region": reg,
                "anchor_amount": 20_000_000,
                "meta": {"client": "TestOEM", "project": f"{biz}-{reg}", "commodity": biz.upper()},
            })
            f = res["fused"]
            amt = f["amounts"]
            direct = sum(amt[f"D{i}"] for i in range(4, 20))
            assert abs(amt["D20"] - direct * 0.01) < 1e-6
            assert (amt["D21"] == 0.0) if reg == "domestic" else (amt["D21"] > 0)
            assert abs(amt["D22"] - (direct + amt["D20"] + amt["D21"]) / 0.99 * 0.01) < 1e-6
            assert abs(amt["D23"] - (direct + amt["D20"] + amt["D21"] + amt["D22"]) * 0.0149) < 1e-6
            assert abs(sum(amt.values()) - f["total_cost"]) < 1e-6
            assert abs(sum(f["shares"].values()) - 1.0) < 1e-9
            assert abs(f["price_ex_vat"] - f["total_cost"] / (1.0 - f["margin"])) < 1e-6
            assert abs(f["price_inc_vat"] - f["price_ex_vat"] * 1.13) < 1e-6
            assert res["fca"]["reconcile_diff"] == 0.0
            assert res["exec_summary"]["reconcile_diff"] == 0.0


def test_topdown_locked_amount_and_multiplier_warning():
    res = calculate_cost({
        "business": "biw",
        "region": "overseas",
        "anchor_amount": 15_700_000,
        "topdown": {"locked_amounts": {"D19": 1_000_000}},
    })
    assert res["topdown"]["amounts"]["D5"] == 0.0
    assert res["topdown"]["amounts"]["D19"] == pytest.approx(1_000_000.0)
    assert res["topdown"]["multiplier"] > 5.0
    assert res["topdown"]["multiplier_warning"] is True
    assert abs(sum(res["fused"]["shares"].values()) - 1.0) < 1e-9


def test_topdown_100_percent_auto_rebalance_on_share_edit():
    # 1. 所有 4 套预设默认 D5 (Local Comau) 均为 0，全部机械采购进 D4
    for biz in ("biw", "powertrain"):
        for reg in ("domestic", "overseas"):
            r0 = calculate_cost({"business": biz, "region": reg, "anchor_amount": 15_700_000})
            assert r0["fused"]["amounts"]["D5"] == 0.0
            assert r0["fused"]["amounts"]["D4"] > 0.0

    # 2. 编辑非锚点行 D7 -> 10.00%：自动配平到 100.00%，总成本及关联行全部重算
    r_base = calculate_cost({"business": "biw", "region": "overseas", "anchor_amount": 15_700_000})
    r_edit = calculate_cost({
        "business": "biw",
        "region": "overseas",
        "anchor_amount": 15_700_000,
        "topdown": {"weights": r_base["topdown"]["weights"], "edited_share": {"key": "D7", "pct": 10.0}},
    })
    assert r_edit["fused"]["shares"]["D7"] == pytest.approx(0.10, abs=1e-6)
    assert abs(sum(r_edit["fused"]["shares"].values()) - 1.0) < 1e-9
    assert r_edit["fused"]["total_cost"] > r_base["fused"]["total_cost"]
    assert r_edit["fused"]["shares"]["D8"] < r_base["fused"]["shares"]["D8"]

    # 3. 带草稿分项锚点（D4=10M, D10=2M）时，编辑锚点行 D4 -> 40.00%：
    #    D4 保持 10M，总成本重算为 25M，D10 保持 2M (8%)，其余自由行全部按新总成本重算，合计精确 100.00%
    r_draft = calculate_cost({
        "business": "powertrain",
        "region": "domestic",
        "anchor_amount": 12_000_000,
        "anchor_rows": ["D4", "D10"],
        "anchor_breakdown": {"D4": 10_000_000, "D10": 2_000_000},
        "anchor_status": {"D4": "complete", "D10": "complete"},
        "use_anchor_breakdown": True,
        "topdown": {"edited_share": {"key": "D4", "pct": 40.0}},
    })
    assert r_draft["fused"]["amounts"]["D4"] == pytest.approx(10_000_000.0)
    assert r_draft["fused"]["amounts"]["D10"] == pytest.approx(2_000_000.0)
    assert r_draft["fused"]["total_cost"] == pytest.approx(25_000_000.0, rel=1e-5)
    assert r_draft["fused"]["shares"]["D4"] == pytest.approx(0.40, abs=1e-6)
    assert r_draft["fused"]["shares"]["D10"] == pytest.approx(0.08, abs=1e-6)
    assert abs(sum(r_draft["fused"]["shares"].values()) - 1.0) < 1e-9

    # 4. 直接修改非锚点行金额（如 D19 投标费改 100 万）：D8 等其他直接成本不乱变，D20..D24 实时重算，20 行占比自动配平 100%
    r_amt_non = calculate_cost({
        "business": "biw",
        "region": "overseas",
        "anchor_amount": 15_700_000,
        "topdown": {"locked_amounts": {"D19": 1_000_000}},
    })
    assert r_amt_non["fused"]["amounts"]["D19"] == pytest.approx(1_000_000.0)
    assert r_amt_non["fused"]["amounts"]["D8"] == pytest.approx(r_base["fused"]["amounts"]["D8"], rel=1e-6)
    assert r_amt_non["fused"]["total_cost"] > r_base["fused"]["total_cost"]
    assert abs(sum(r_amt_non["fused"]["shares"].values()) - 1.0) < 1e-9

    # 5. 直接修改锚点行金额（如 D4 改 1000 万）：有效锚点总额同步更新，所有未锁定行 + 总成本全表重算，占比恒为 100%
    r_amt_anc = calculate_cost({
        "business": "biw",
        "region": "overseas",
        "anchor_amount": 15_700_000,
        "topdown": {"locked_amounts": {"D4": 10_000_000}},
    })
    assert r_amt_anc["fused"]["amounts"]["D4"] == pytest.approx(10_000_000.0)
    assert r_amt_anc["topdown"]["anchor_amount"] == pytest.approx(10_000_000.0 + r_base["fused"]["amounts"]["D10"], rel=1e-6)
    assert r_amt_anc["fused"]["amounts"]["D8"] > r_base["fused"]["amounts"]["D8"]
    assert abs(sum(r_amt_anc["fused"]["shares"].values()) - 1.0) < 1e-9


def test_bottomup_and_hybrid_fusion_divergence_alerts():
    request = {"business": "biw", "region": "domestic", "anchor_amount": 10_000_000}
    seeded = seed_bottomup(request)
    # 单独锁定对照组 D9，使单项偏差从 0 增至 100%，不假设两套模型的默认估价相等。
    original = calculate_cost(request)["bottomup"]["amounts"]["D9"]
    assert original > 0
    request["topdown"] = {"locked_amounts": {"D9": original}}
    before = calculate_cost(request)
    assert not next(r for r in before["comparison"]["rows"] if r["key"] == "D9")["alert"]
    for j in seeded["jobs"]:
        if j["row"] in (14, 20):
            j.update(hours=round(j["hours"] * 2.0, 2), source="manual")
    res = calculate_cost({
        **request,
        "bottomup": seeded,
        "fusion": {
            "default_mode": "topdown",
            "sources": {"D9": "bottomup", "D19": "manual"},
            "manual_amounts": {"D19": 250_000},
        },
    })
    d9_cmp = next(r for r in res["comparison"]["rows"] if r["key"] == "D9")
    assert d9_cmp["alert"] is True
    assert d9_cmp["diff_pct"] == pytest.approx(100.0)
    assert res["comparison"]["verified_jobs"] == 2
    assert res["bottomup"]["amounts"]["D9"] == pytest.approx(original * 2)
    assert res["topdown"]["amounts"] == before["topdown"]["amounts"]
    assert res["fused"]["amounts"]["D9"] == pytest.approx(res["bottomup"]["amounts"]["D9"], rel=1e-4)
    assert res["fused"]["amounts"]["D19"] == pytest.approx(250_000.0)
    assert res["fca"]["reconcile_diff"] == 0.0
    assert res["exec_summary"]["reconcile_diff"] == 0.0


def test_parse_confirmed_workbook():
    raw = _make_sample_list_xlsx()
    parsed = parse_confirmed_workbook(raw, "客户确定版清单.xlsx", eur_cny=7.5)
    assert parsed["priced_count"] == 5
    # D4: 10*280000 + 20000*7.5 = 2,950,000; D10: 2*120000 = 240,000; D6: 4*150000 = 600,000; D17: 50,000
    assert parsed["buckets"]["D4"] == pytest.approx(2_950_000.0)
    assert parsed["buckets"]["D10"] == pytest.approx(240_000.0)
    assert parsed["buckets"]["D6"] == pytest.approx(600_000.0)
    assert parsed["buckets"]["D17"] == pytest.approx(50_000.0)
    assert parsed["detected_robot_qty"] == 10
    assert parsed["detected_plc_qty"] == 2


def test_v13_xlsm_lossless_export_preserves_macros_and_fixes_bugs():
    tpl_path = find_template_path()
    with zipfile.ZipFile(tpl_path) as z_orig:
        orig_vba = z_orig.read("xl/vbaProject.bin")

    res = calculate_cost({
        "business": "powertrain",
        "region": "domestic",
        "anchor_amount": 35_000_000,
        "meta": {"client": "GEELY", "project": "GEP4 Assembly", "commodity": "Powertrain", "robot_qty": 4, "plc_qty": 6},
        "opp_risk": [
            {"item": "PLC localization", "cost_now": 800_000, "cost_to_be": 680_000, "action": "Switch", "agree": "Y", "include": "Y"},
        ],
    })
    out_bytes = export_v13_xlsm(res)

    with zipfile.ZipFile(BytesIO(out_bytes)) as z_out:
        assert "xl/vbaProject.bin" in z_out.namelist()
        assert z_out.read("xl/vbaProject.bin") == orig_vba
        assert "xl/calcChain.xml" not in z_out.namelist()
        assert 'fullCalcOnLoad="1"' in z_out.read("xl/workbook.xml").decode("utf-8")

    wb_f = openpyxl.load_workbook(BytesIO(out_bytes), data_only=False)
    wb_v = openpyxl.load_workbook(BytesIO(out_bytes), data_only=True)

    # 第 4 页 Total Cost
    tc_v = wb_v["Total Cost"]
    tc_f = wb_f["Total Cost"]
    assert tc_v["D24"].value == pytest.approx(res["fused"]["total_cost"], rel=1e-6)
    assert tc_v["D31"].value == pytest.approx(res["fused"]["price_ex_vat"], rel=1e-6)
    assert tc_v["E31"].value == pytest.approx(res["fused"]["price_inc_vat"], rel=1e-6)
    assert tc_v["A21"].value == "N"
    assert str(tc_f["D24"].value).startswith("=SUM")
    assert str(tc_f["D31"].value).startswith("=D24")

    # 第 1 页 China&IC FCA（验证原模板 4 处 Bug 已修复）
    fca_f = wb_f["China&IC FCA"]
    fca_v = wb_v["China&IC FCA"]
    assert fca_v["D29"].value == pytest.approx(res["fca"]["a_total"], rel=1e-6)
    assert fca_v["K32"].value == pytest.approx(res["fca"]["b_price"], rel=1e-6)
    assert fca_v["R32"].value == pytest.approx(res["fca"]["c_price"], rel=1e-6)
    assert "!D9:D11" in str(fca_f["C13"].value)
    assert "#REF!" not in str(fca_f["C75"].value)
    assert "GEELY" in str(fca_v["B56"].value)
    assert "VOLVO" not in str(fca_v["B56"].value)

    # 第 2 页 Executive Summary（验证 US 表 #DIV/0! 已修复且总成本闭环）
    ex_v = wb_v["Executive Summary"]
    assert ex_v["C7"].value == pytest.approx(res["fused"]["total_cost"], rel=1e-6)
    assert ex_v["D43"].value == pytest.approx(res["fx"]["eur_cny"])
    assert ex_v["D51"].value > 0
    assert "GEELY" in str(ex_v["A1"].value)

    # 第 3 页 Cost Opp&Risk（验证旧样例 HIP/RIP 已清空，新条目已写入）
    or_v = wb_v["Cost Opp&Risk"]
    assert or_v["C4"].value == "PLC localization"
    assert or_v["C5"].value is None
    assert or_v["D15"].value == pytest.approx(800_000.0)
    assert or_v["E15"].value == pytest.approx(680_000.0)


def test_http_cost_apis_and_plans_roundtrip():
    from .http_client import signed_in_client
    from app.web.server import app

    client = signed_in_client(app)

    r = client.get("/api/cost/presets")
    assert r.status_code == 200
    assert set(r.json()["presets"]) == {"biw_overseas", "biw_domestic", "powertrain_domestic", "powertrain_overseas"}

    r = client.post(
        "/api/cost/parse-list",
        files={"file": ("sample.xlsx", _make_sample_list_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r.status_code == 200
    assert r.json()["priced_count"] == 5

    payload = {"business": "biw", "region": "overseas", "anchor_amount": 15_700_000, "meta": {"client": "OEM", "project": "API_Test"}}
    r = client.post("/api/cost/calculate", json=payload)
    assert r.status_code == 200
    calc = r.json()
    assert calc["fused"]["total_cost"] > 90_000_000
    assert "_export" not in calc

    r = client.post("/api/cost/export-v13", json=payload)
    assert r.status_code == 200
    assert r.content[:2] == b"PK"

    # 方案保存、查询、对比与清理
    p1 = client.post("/api/cost/plans", json={"name": "pytest_plan_A", "payload": payload}).json()
    payload2 = dict(payload, anchor_amount=18_000_000)
    p2 = client.post("/api/cost/plans", json={"name": "pytest_plan_B", "payload": payload2}).json()
    try:
        listed = client.get("/api/cost/plans").json()
        assert any(x["id"] == p1["id"] for x in listed)
        loaded = client.get(f"/api/cost/plans/{p1['id']}").json()
        assert loaded["summary"]["name"] == "pytest_plan_A"
        cmp_res = client.get(f"/api/cost/plans/{p2['id']}/compare/{p1['id']}").json()
        assert len(cmp_res["diffs"]) > 0
    finally:
        client.delete(f"/api/cost/plans/{p1['id']}")
        client.delete(f"/api/cost/plans/{p2['id']}")
