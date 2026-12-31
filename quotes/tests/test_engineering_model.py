"""工程量预测使用独立工时规则，以下对照数值来自专项表或明确的场景假设。"""
from contextlib import closing
import math
from pathlib import Path

import openpyxl
import pytest

from app.cost.engineering import engineering_defaults, normalize_engineering, predict_hours
from app.cost.presets import BOTTOMUP_JOBS, PRESETS


@pytest.mark.parametrize("business", ["biw", "powertrain"])
@pytest.mark.parametrize("region", ["domestic", "overseas"])
def test_prediction_covers_v13_jobs_and_only_the_selected_site(business, region):
    jobs = predict_hours({}, business, region)
    assert set(jobs) == {job["row"] for job in BOTTOMUP_JOBS}
    assert len(jobs) == 42
    assert all(math.isfinite(j["hours"]) and j["hours"] >= 0 and
               round(j["hours"], 2) == j["hours"] and j["basis"] for j in jobs.values())
    for domestic in (25, 28, 31, 33, 36, 39, 41, 45):
        assert jobs[domestic + (region == "overseas")]["hours"] > 0
        assert jobs[domestic + (region == "domestic")]["hours"] == 0


def test_historical_ratios_and_labour_prices_are_not_prediction_inputs(monkeypatch):
    before = predict_hours({}, "biw", "overseas")
    monkeypatch.setitem(PRESETS["biw_overseas"], "direct_weights", {})
    monkeypatch.setitem(PRESETS["biw_overseas"], "default_anchor_amount", 0)
    for job in BOTTOMUP_JOBS:
        monkeypatch.setitem(job, "rates", [1, 2, 3, 4, 5])
        monkeypatch.setitem(job, "shares", [0, 0, 1, 0, 0])
    assert predict_hours({}, "biw", "overseas") == before


def test_template_reference_hours_for_specialties():
    template = Path(__file__).resolve().parents[1] / "app/cost/templates/XXX Project Cost Summary_V13.xlsm"
    with closing(openpyxl.load_workbook(template, read_only=True, data_only=True)) as wb:
        tooling = wb["Tooling material&Design cost"]
        vc = wb["VC"]
        sim = wb["Simulation hours"]
        program = wb["Robot Programme"]
        for business, sim_row, program_row in (("biw", 13, 7), ("powertrain", 11, 6)):
            jobs = predict_hours(dict(station_qty=0, robot_qty=8, fixture_qty=1, plc_qty=1),
                                 business, "domestic")
            components = {7: 6, 8: 8, 12: 4, 24: 1} if business == "biw" else {7: 4, 8: 4, 12: 2, 22: 1}
            expected = sum(qty * tooling[f"D{row}"].value for row, qty in components.items())
            assert jobs[4]["hours"] == expected + 8 * 8
            assert jobs[5]["hours"] == 8 * (sim[f"I{sim_row}"].value + sim[f"J{sim_row}"].value)
            assert jobs[6]["hours"] == vc["E4" if business == "biw" else "E5"].value
            for row, cols in ((14, "BC"), (20, "DE")):
                unit = sum(program[f"{col}{program_row}"].value for col in cols)
                assert jobs[row]["hours"] == pytest.approx(unit * 8 * program["M3"].value)


def test_zero_scope_does_not_create_calendar_or_robot_hours():
    p = dict(robot_qty=0, station_qty=0, fixture_qty=0, plc_qty=0)
    assert not any(j["hours"] for j in predict_hours(p, "biw", "domestic").values())
    jobs = predict_hours({**p, "station_qty": 3}, "biw", "domestic")
    assert jobs[4]["hours"] > 0
    for row in (5, 6, 10, 11, 14, 20, 38, 39, 40):
        assert jobs[row]["hours"] == 0
    assert predict_hours({**p, "plc_qty": 3}, "biw", "domestic")[6]["hours"] == 240


def test_mixed_plc_density_and_robot_quantity_steps():
    # 7 台分给两个控制器，按 3 台和 4 台分别计入两档 VC。
    jobs = predict_hours({"robot_qty": 7, "plc_qty": 2}, "biw", "domestic")
    assert jobs[6]["hours"] == 100 + 160
    assert "3台" in jobs[6]["basis"] and "4台" in jobs[6]["basis"]
    for row, unit in ((14, 7.2), (20, 21.6)):
        for threshold, multiplier in ((51, 1.0), (150, .9)):
            new, old = (predict_hours({"robot_qty": n}, "biw", "overseas")[row]["hours"]
                        for n in (threshold, threshold - 1))
            assert new - old == pytest.approx(unit * multiplier)


def test_workload_months_and_shifts_have_different_effects():
    base = predict_hours({}, "biw", "domestic")
    revised = predict_hours({"duration_months": 5.5, "shift_count": 3}, "biw", "domestic")
    assert revised[27]["hours"] == 5.5 * 64
    assert revised[43]["hours"] == 3 * 8
    assert revised[45]["hours"] == 3 * 24
    assert revised[4] == base[4] and revised[14] == base[14]
    for field, row, change in (("station_qty", 7, 12), ("fixture_qty", 4, 160),
                               ("plc_qty", 9, 56), ("robot_qty", 5, 112)):
        initial = engineering_defaults("biw", "domestic")
        after = predict_hours({field: initial[field] + 1}, "biw", "domestic")
        assert after[row]["hours"] - base[row]["hours"] == change


def test_correction_factors_apply_once_and_only_to_relevant_work():
    base = predict_hours({}, "biw", "domestic")
    complex_jobs = predict_hours({"complexity": "complex", "productivity_factor": 1.5},
                                 "biw", "domestic")
    assert complex_jobs[5]["hours"] == pytest.approx(base[5]["hours"] * 1.2 * 1.5)
    assert complex_jobs[27]["hours"] == pytest.approx(base[27]["hours"] * 1.5)
    assert "1.2" in complex_jobs[5]["basis"] and "1.5" in complex_jobs[5]["basis"]
    assert predict_hours({"complexity": "simple"}, "biw", "domestic")[5]["hours"] == pytest.approx(
        base[5]["hours"] * .8)


@pytest.mark.parametrize("payload", [
    None, [], {"robot_qty": True}, {"station_qty": -1}, {"fixture_qty": 1.6}, {"plc_qty": "abc"},
    {"duration_months": 121}, {"shift_count": 4}, {"shift_count": 1.5}, {"complexity": "?"},
    {"productivity_factor": .24}, {"productivity_factor": 4.01}, {"productivity_factor": math.inf},
    {"robot_qty": math.nan}, {"station_qty": 100_001}, {"station_count": 2},
])
def test_invalid_parameters_never_fall_back_to_example(payload):
    with pytest.raises(ValueError):
        predict_hours(payload, "biw", "domestic")


def test_defaults_are_copied_and_zeroes_survive_normalization():
    inputs = engineering_defaults("biw", "domestic")
    inputs.update(shift_count=0, duration_months=0, robot_qty=0, productivity_factor=4)
    assert inputs == normalize_engineering(inputs, "biw", "domestic")
    assert engineering_defaults("biw", "domestic")["robot_qty"] == 24
    assert not any(predict_hours(inputs, "biw", "domestic")[r]["hours"]
                   for r in (27, 28, 30, 31, 33, 41, 43, 45))
    with pytest.raises(ValueError):
        engineering_defaults("unknown", "domestic")
    with pytest.raises(ValueError):
        engineering_defaults("biw", "unknown")
