"""Run the engineering and historical paths through the same requests as the browser."""
from copy import deepcopy
from io import BytesIO

import openpyxl
import pytest
from .http_client import signed_in_client

from app.cost import calculate_cost, seed_bottomup, plans
from app.cost import engine
from app.web.server import app


def preview(payload):
    return calculate_cost({"anchor_amount": 15_700_000, **payload})


def test_engineering_ignores_historical_amounts_weights_and_share_edits():
    base = preview({})
    for overrides in ({"locked_amounts":{"D4":10_000_000, "D16":2000}},
                      {"weights":{"D7":14, "D4": 22}},
                      {"edited_share":{"key":"D8", "pct":8}}):
        other = preview({"topdown": overrides})
        assert other["topdown"]["total_cost"] != base["topdown"]["total_cost"]
        assert other["bottomup"] == base["bottomup"]
    assert base["bottomup"]["direct_inputs"]["D6"] == 0
    assert base["bottomup"]["direct_inputs"]["pack_freight"] == 0
    assert "pack_freight" in base["bottomup"]["missing_inputs"]


def test_private_historical_reference_does_not_change_actual_procurement():
    before = preview({})
    scenario = preview({"topdown":{"reference_amount":22_000_000}})
    assert scenario["topdown"]["anchor_amount"] == 22_000_000
    assert scenario["bottomup"]["purch_cost"] == 15_700_000
    assert scenario["bottomup"] == before["bottomup"]
    seed = seed_bottomup({"engineering":{"robot_qty":3, "station_qty":4}})
    after = preview({"bottomup":seed})
    assert after["engineering"]["robot_qty"] == 3
    assert after["bottomup"]["total_hours"] == seed["total_hours"]


@pytest.mark.parametrize("key,value", [
    ("robot_qty",41), ("fixture_qty",60), ("station_qty",25), ("plc_qty",8),
    ("complexity","complex"), ("duration_months",14), ("shift_count",3), ("productivity_factor",1.1),
])
def test_engineering_drivers_do_not_move_historical_estimate(key, value):
    before = preview({})
    after = preview({"engineering": {key:value}, "bottomup":before["bottomup"]})
    assert before["topdown"] == after["topdown"]
    assert after["bottomup"]["predicted_hours"] > before["bottomup"]["predicted_hours"]
    assert after["bottomup"]["total_cost"] > before["bottomup"]["total_cost"]
    assert after["bottomup"]["amounts"]["D4"] == before["bottomup"]["amounts"]["D4"]
    c = after["comparison"]
    assert c["available"]
    assert c["work_diff"] == pytest.approx(c["work_bottomup"]-c["work_topdown"], abs=.011)
    assert c["work_bottomup"] == round(sum(after["bottomup"]["amounts"][k] for k in c["work_keys"]),2)


def test_use_raw_purchase_only_once_and_prevent_partial_mix():
    r = preview({})
    assert r["bottomup"]["unallocated_keys"] == ["D4","D10"]
    assert r["bottomup"]["purch_cost"] == 15_700_000
    assert all(not x["alert"] for x in r["comparison"]["rows"] if x.get("unallocated"))
    with pytest.raises(ValueError, match="拆分"):
        preview({"fusion":{"sources":{"D4":"bottomup"}}})
    split = preview({"bottomup":{"direct_inputs":{"D10":4_000_000}}})
    assert split["bottomup"]["unallocated_keys"] == []
    assert split["bottomup"]["amounts"]["D4"] == 11_700_000
    assert split["bottomup"]["purch_cost"] == 15_700_000


def test_unpriced_project_uses_no_historical_estimate_or_phantom_money(monkeypatch):
    def forbidden(*args):
        pytest.fail("cannot depend on a historical estimate for an unpriced project")
    monkeypatch.setattr(engine, "_compute_topdown", forbidden)
    payload = dict(active_engine="bottomup", engineering=dict(station_qty=9))
    seed = seed_bottomup(payload)
    assert seed["total_hours"] > 0
    result = calculate_cost(payload)
    assert result["bottomup"]["purch_cost"] == 0
    assert result["topdown"] is None
    assert result["comparison"]["rows"] == []
    assert result["comparison"]["work_diff_pct"] is None
    assert result["fused"]["total_cost"] == pytest.approx(result["bottomup"]["total_cost"])
    result = calculate_cost({**payload,"bottomup":{"direct_inputs":{"D4":12500}}})
    assert result["bottomup"]["purch_cost"] == 12500


def test_legacy_estimates_are_not_evidence():
    old = dict(jobs=[{"row":4, "source":"estimated", "hours":999999},
                     {"row":5, "source":"manual", "hours":111},
                     {"row":6, "source":"historical", "hours":98}],
               direct_inputs={"D6":99999999})
    recalc = preview({"bottomup": old})["bottomup"]
    assert recalc["legacy_estimates"]
    assert recalc["direct_inputs"]["D6"] == 0
    assert recalc["jobs"][0]["source"] == "predicted"
    assert recalc["jobs"][0]["hours"] == recalc["jobs"][0]["predicted_hours"] != 999999
    assert [j["hours"] for j in recalc["jobs"][1:3]] == [111,98]
    assert preview({"bottomup":recalc})["bottomup"]["direct_inputs"]["D6"] == 0


def test_partial_list_predict_save_compare_restore_export(tmp_path, monkeypatch):
    monkeypatch.setattr(plans, "ROOT", tmp_path/"quotes")
    client = signed_in_client(app)
    payload = dict(active_engine="bottomup", engineering=dict(robot_qty=2, plc_qty=1),
                   anchor_breakdown={"D6":6000}, anchor_status={"D6":"partial"}, use_anchor_breakdown=True)
    def post(endpoint, req):
        res = client.post("/api/cost/"+endpoint, json=req)
        assert res.status_code == 200, res.text[:500]
        return res
    first = post("calculate", payload).json()
    assert first["topdown"] is None
    assert first["bottomup"]["purch_cost"] == 6000
    seed = post("seed-bottomup",payload).json()
    assert seed["total_hours"] == first["bottomup"]["total_hours"]
    assert len(seed["jobs"]) == 42
    payload["bottomup"] = seed
    a = post("plans", dict(name="standard",payload=payload)).json()
    second = deepcopy(payload)
    second["engineering"]["complexity"]="complex"
    b = post("plans",dict(name="complex",payload=second)).json()
    assert b["engineering_hours"] > a["engineering_hours"]
    comparison = client.get(f"/api/cost/plans/{b['id']}/compare/{a['id']}").json()
    assert {"工程预测总工时","产线复杂度系数","工程核算成本"} <= {x["label"] for x in comparison["diffs"]}
    restored = client.get(f"/api/cost/plans/{b['id']}").json()
    xlsm = post("export-v13",restored["payload"])
    wb = openpyxl.load_workbook(BytesIO(xlsm.content), read_only=True, data_only=True)
    assert round(wb["Total Cost"]["D31"].value,2) == b["price_ex_vat"]
    assert "未报齐" in wb["Total Cost"]["B28"].value
    wb.close()
    for endpoint in ("calculate","seed-bottomup","export-v13"):
        assert client.post("/api/cost/"+endpoint, json=dict(engineering={"robot_qty":-1})).status_code == 422
