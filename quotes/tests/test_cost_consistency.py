"""采购范围、计提、独立工时、存档和导出金额的一致性。"""
from io import BytesIO

import openpyxl
import pytest
from .http_client import signed_in_client

from app.cost import calculate_cost, seed_bottomup
from app.cost import plans
from app.web.server import app


def imported(**amounts):
    return dict(use_anchor_breakdown=True, anchor_breakdown=amounts,
                anchor_rows=list(amounts), anchor_status={k: "partial" for k in amounts})


def test_partial_coverage_is_a_floor_not_a_full_anchor():
    payload = imported(D4=1_000_000, D10=1, D6=1)
    with pytest.raises(ValueError, match="报齐"):
        calculate_cost(payload)
    # 旧请求未确认范围时，即使编辑占比也不可推断整单已报齐。
    legacy = {k:v for k, v in payload.items() if k != "anchor_status"}
    with pytest.raises(ValueError, match="报齐"):
        calculate_cost({**legacy, "topdown": {"edited_share": {"key": "D4", "pct": 10}}})
    payload["anchor_status"]["D4"] = "complete"
    result = calculate_cost(payload)
    reference = calculate_cost(dict(anchor_amount=1_000_000, anchor_rows=["D4"]))
    assert result["fused"]["total_cost"] == reference["fused"]["total_cost"]
    assert result["topdown"]["anchor_rows"] == ["D4"]
    old = result["fused"]["amounts"]
    payload["anchor_breakdown"].update(D6=old["D6"] + 500, D17=1000)
    updated = calculate_cost(payload)["fused"]
    assert updated["direct_sum"] == pytest.approx(result["fused"]["direct_sum"] + 1500)
    assert updated["amounts"]["D10"] == old["D10"]
    assert updated["amounts"]["D17"] == 1000
    payload["anchor_status"]["D10"] = "complete"
    assert calculate_cost(payload)["fused"]["amounts"]["D10"] == 1


@pytest.mark.parametrize("key", ["D5", "D14", "D17"])
def test_zero_weight_cannot_infer_cost(key):
    with pytest.raises(ValueError, match="零历史"):
        calculate_cost(dict(anchor_amount=100_000, anchor_rows=[key]))
    payload = imported(**{key: 100_000})
    payload["anchor_status"][key] = "complete"
    with pytest.raises(ValueError, match="历史权重"):
        calculate_cost(payload)


@pytest.mark.parametrize("mode", ["manual", "bottomup"])
@pytest.mark.parametrize("key", ["D4", "D6"])
def test_mixed_cost_must_respect_imported_prices(mode, key):
    payload = imported(D4=1_000_000, D6=20_000)
    payload["anchor_status"]["D4"] = "complete"
    payload["fusion"] = dict(sources={key: mode}, manual_amounts={key: 1})
    payload["bottomup"] = dict(jobs=[dict(row=4, hours=1)], direct_inputs={key: 1})
    with pytest.raises(ValueError, match=key):
        calculate_cost(payload)


def test_predicted_hours_ignore_price_and_stale_cache_but_preserve_confirmed_inputs():
    base = dict(business="biw", region="overseas", anchor_amount=15_700_000)
    initial = calculate_cost(base)
    assert initial["comparison"]["verified_jobs"] == 0
    assert initial["comparison"]["predicted_jobs"] == 42
    bu = seed_bottomup(base)
    bu["jobs"][0].update(hours=111, source="historical")
    bu["jobs"][1].update(hours=222, source="manual")
    bu["jobs"][2].update(hours=999_999, predicted_hours=999_999)
    bu["direct_inputs"]["lifting"] = 777
    bu["edited_inputs"] = ["lifting"]
    r = calculate_cost({**base, "bottomup": bu, "anchor_amount": 31_400_000})
    jobs = r["bottomup"]["jobs"]
    assert r["comparison"]["verified_jobs"] == 2
    assert r["comparison"]["predicted_jobs"] == 40
    assert [j["hours"] for j in jobs[:2]] == [111, 222]
    initial_jobs = initial["bottomup"]["jobs"]
    assert [j["hours"] for j in jobs[2:]] == [j["hours"] for j in initial_jobs[2:]]
    assert [j["predicted_hours"] for j in jobs] == [j["hours"] for j in initial_jobs]
    assert r["bottomup"]["direct_inputs"]["lifting"] == 777
    assert r["bottomup"]["amounts"]["D4"] + r["bottomup"]["amounts"]["D10"] == 31_400_000
    assert r["topdown"]["total_cost"] == pytest.approx(2 * initial["topdown"]["total_cost"])


def test_hourly_rate_changes_cost_not_predicted_hours_or_topdown():
    payload = dict(business="biw", region="domestic", anchor_amount=10_000_000)
    seeded = seed_bottomup(payload)
    job = seeded["jobs"][0]
    assert job["hours"] > 0
    job["rates"] = [2 * rate for rate in job["rates"]]
    before = calculate_cost(payload)
    after = calculate_cost({**payload, "bottomup": seeded})
    a, b = before["bottomup"], after["bottomup"]
    assert [j["hours"] for j in a["jobs"]] == [j["hours"] for j in b["jobs"]]
    assert b["jobs"][0]["cost"] == pytest.approx(2 * a["jobs"][0]["cost"], abs=.02)
    assert b["total_cost"] > a["total_cost"]
    assert before["topdown"] == after["topdown"]


@pytest.mark.parametrize("key", ["D4", "D7"])
@pytest.mark.parametrize("use_list", [False, True])
def test_share_edit_with_fixed_amount_preserves_cost_and_export_inputs(key, use_list):
    payload = {}
    if use_list:
        payload = imported(D4=10_000_000, D10=2_000_000, D17=50_000)
        payload["anchor_status"].update(D4="complete", D10="complete")
    payload["topdown"] = dict(locked_amounts={"D19":1_000_000}, edited_share=dict(key=key,pct=10))
    actual = calculate_cost(payload)
    assert actual["fused"]["shares"][key] == pytest.approx(.1)
    assert actual["fused"]["amounts"]["D19"] == 1_000_000
    payload["topdown"].pop("edited_share")
    payload["topdown"]["weights"] = actual["topdown"]["weights"]
    again = calculate_cost(payload)
    assert again["fused"]["amounts"] == pytest.approx(actual["fused"]["amounts"], rel=0, abs=.001)


@pytest.mark.parametrize("shares,rates", [
    ([.5] * 5, [100] * 5), ([1,0,0,0,0], [0]*5), ([1], [100]),
    ([1,0,0,0,0], [-2]*5), ([.6,.4,0,0,0], [100]*4)])
def test_invalid_mix_rejected_before_export(shares, rates):
    with pytest.raises(ValueError):
        calculate_cost(dict(bottomup=dict(jobs=[dict(row=4, hours=10, shares=shares, rates=rates)])))


@pytest.mark.parametrize("business", ["biw","powertrain"])
@pytest.mark.parametrize("region", ["domestic","overseas"])
def test_mixed_reserves_recalculated_without_scaling_fixed_costs(business, region):
    base = dict(business=business, region=region, anchor_amount=15_700_000)
    bu = seed_bottomup(base)
    bu["direct_inputs"]["pack_freight"] = 101_000
    bu["edited_inputs"] = ["pack_freight"]
    r = calculate_cost({**base, "bottomup":bu, "anchor_amount":31_400_000,
                        "fusion":{"sources":{"D16":"bottomup"}}})
    f, mp = r["fused"], r["_export"]["mp_cost"]
    assert mp[47] == pytest.approx(f["total_cost"] * r["rates"]["warranty_rate"])
    assert mp[48] == pytest.approx(f["total_cost"] * r["rates"]["quality_rate"])
    assert mp[44] == bu["direct_inputs"]["pack_freight"]
    assert r["_export"]["mp_hours"][43] == next(j["hours"] for j in bu["jobs"] if j["row"] == 43)
    assert r["exec_summary"]["reconcile_diff"] == r["fca"]["reconcile_diff"] == 0
    assert next(x for x in r["comparison"]["rows"] if x["key"] == "D16")["fused"] == round(f["amounts"]["D16"], 2)


def test_quote_preview_save_reload_and_macro_export_agree_to_cent(tmp_path, monkeypatch):
    monkeypatch.setattr(plans, "ROOT", tmp_path / "quotes")
    client = signed_in_client(app)
    r = client.post("/api/cost/calculate", json={}).json()
    f = r["fused"]
    totals = [f["total_cost"], f["price_ex_vat"], f["price_inc_vat"], r["fca"]["b_price"], r["fca"]["c_price"]]
    payload = dict(topdown=dict(weights=r["topdown"]["weights"]), expected_totals=totals,
                   parsed_list=None, bottomup=r["bottomup"])
    saved = client.post("/api/cost/plans", json=dict(name="报价",payload=payload)).json()
    assert saved["price_ex_vat"] == round(totals[1], 2)
    loaded = client.get("/api/cost/plans/" + saved["id"]).json()
    out = client.post("/api/cost/export-v13", json=loaded["payload"])
    assert out.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(out.content),read_only=True,data_only=True)
    assert round(wb["Total Cost"]["D31"].value,2) == saved["price_ex_vat"]
    wb.close()
    totals[1] += .01
    assert client.post("/api/cost/export-v13", json=payload).status_code == 409
    assert client.post("/api/cost/plans", json=dict(name="旧报价",payload=payload)).status_code == 409
    assert len(client.get("/api/cost/plans").json()) == 1
    for path in ["calculate", "export-v13", "seed-bottomup"]:
        response = client.post("/api/cost/" + path, json={"rates":{"contingency":.6}})
        assert response.status_code == 422
