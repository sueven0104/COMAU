"""V13 工程量法。只使用工程范围与交付条件，输出按工种拆分的人时。

专项工时参照内置 V13 的 Tooling、Simulation hours、VC、Robot Programme
及 app/demo/cost_schedules.mjs。未提供工装明细、机器人用途和 PLC 分区时，
采用下列代表性配置。场景数量、其他工种的单位工时和修正系数均为可校准的
起算假设，未经真实项目实绩拟合。工时不含差旅单价、材料或项目金额。
"""
from __future__ import annotations

import math


# 示例工程量与实际输入分开。元组顺序为机器人、工位、夹具、PLC、月数、班次。
_SCENARIOS = {
    ("biw", "domestic"): (24, 12, 24, 3, 9, 2),
    ("biw", "overseas"): (40, 20, 40, 4, 12, 2),
    ("powertrain", "domestic"): (2, 12, 12, 4, 8, 2),
    ("powertrain", "overseas"): (2, 12, 12, 4, 10, 2),
}
_COUNTS = ("robot_qty", "station_qty", "fixture_qty", "plc_qty")
COMPLEXITY_FACTORS = {"simple": 0.8, "standard": 1.0, "complex": 1.2}


def engineering_defaults(business: str, region: str) -> dict:
    if business not in ("biw", "powertrain") or region not in ("domestic", "overseas"):
        raise ValueError("工程预测需要指定焊装或动力业务、国内或海外交付")
    inputs = dict(zip((*_COUNTS, "duration_months", "shift_count"),
                      _SCENARIOS[business, region], strict=True))
    return {**inputs, "complexity": "standard", "productivity_factor": 1.0}


def normalize_engineering(engineering: dict, business: str, region: str) -> dict:
    """缺省字段沿用示例。显式零值表示不含该工作量，不能回退到示例。"""
    data = engineering_defaults(business, region)
    if not isinstance(engineering, dict) or engineering.keys() - data.keys():
        raise ValueError("工程参数字段无效")
    data.update(engineering)
    if not isinstance(data["complexity"], str) or data["complexity"] not in COMPLEXITY_FACTORS:
        raise ValueError("产线复杂度应为 simple、standard 或 complex")
    for key in (*_COUNTS, "shift_count", "duration_months", "productivity_factor"):
        raw = data[key]
        try:
            number = float(raw)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{key} 需要有效的数字") from exc
        if isinstance(raw, bool) or not math.isfinite(number):
            raise ValueError(f"{key} 需要有限数值")
        if key in _COUNTS or key == "shift_count":
            ceiling = 3 if key == "shift_count" else 100_000
            if not number.is_integer() or not 0 <= number <= ceiling:
                raise ValueError(f"{key} 需要 0 到 {ceiling} 之间的整数")
            data[key] = int(number)
        else:
            lo, hi = (0.25, 4.0) if key == "productivity_factor" else (0, 120)
            if not lo <= number <= hi:
                raise ValueError(f"{key} 需要 {lo:g} 到 {hi:g} 之间的数值")
            data[key] = number
    return data


def _vc_groups(robots: int, plcs: int, biw: bool):
    """无逐区配置时将机器人均分给 PLC，再按 V13 VC!E4:E10 逐台查档。"""
    if not plcs:
        return []
    low, remainder = divmod(robots, plcs)
    groups = []
    for density, count in ((low, plcs - remainder), (low + 1, remainder)):
        if not count:
            continue
        if density == 0:
            hours = 80  # 无机器人时按输送/缓存 PLC
        elif density <= 3:
            hours = 100
        elif density <= 7:
            hours = 160 if biw else 130
        else:
            hours = 200 if biw else 160
        groups.append((f"PLC（每台带{density}台机器人）", count, hours))
    return groups


def _programming(robots: int, unit_hours: float):
    # Robot Programme!M3:O3 的批量系数按增量分段。越过 50/150 台时，
    # 已有设备不追溯降档，避免增加一台机器人反而减少整线预测工时。
    groups = []
    for start, end, scale in ((0, 50, 1.15), (50, 149, 1.0), (149, robots, 0.9)):
        qty = min(end, robots) - start
        if qty > 0:
            groups.append((f"机器人（{unit_hours:g}h×{scale:g}）", qty, round(unit_hours * scale, 4)))
    return groups


def predict_hours(engineering: dict, business: str, region: str) -> dict[int, dict]:
    """返回 V13 第 4–43、45–46 行的预测工时与逐行计算依据。"""
    p = normalize_engineering(engineering, business, region)
    robots, stations, fixtures, plcs = (p[k] for k in _COUNTS)
    months, shifts = p["duration_months"], p["shift_count"]
    complexity = COMPLEXITY_FACTORS[p["complexity"]]
    calibration = p["productivity_factor"]
    biw = business == "biw"
    abroad = region == "overseas"
    result = {}

    # 参数缺项不补人头。项目经理、施工管理和陪产等按工期或班次计，
    # 不再按技术复杂度放大。统一校准系数只在工种输出时应用一次。
    if not any((robots, stations, fixtures, plcs)):
        return {i: {"hours": 0.0, "basis": "未录入设备、工位或夹具"}
                for i in (*range(4, 44), 45, 46)}

    def put(row, *terms, technical=True):
        active = [(label, qty, hours) for label, qty, hours in terms if qty and hours]
        if not active:
            result[row] = {"hours": 0.0, "basis": "对应工程量为零"}
            return
        base = sum(qty * hours for _, qty, hours in active)
        expr = " + ".join(f"{label}{qty:g}×{hours:g}" for label, qty, hours in active)
        factors = (f" × 复杂度{complexity:g}" if technical else "") + f" × 校准{calibration:g}"
        result[row] = {
            "hours": round(base * (complexity if technical else 1) * calibration, 2),
            "basis": f"({expr}){factors}",
        }

    def site(domestic_row, *terms, technical=True):
        put(domestic_row + int(abroad), *terms, technical=technical)
        result[domestic_row + int(not abroad)] = {
            "hours": 0.0, "basis": "海外项目不计国内现场" if abroad else "国内项目不计海外现场",
        }

    def station(hours):
        return "工位", stations, hours

    def robot(hours):
        return "机器人", robots, hours

    def fixture(hours):
        return "夹具", fixtures, hours

    def plc(hours):
        return "PLC", plcs, hours

    # 机械设计。以支撑、定位夹紧、固定销和底板组成代表性夹具，单件设计
    # 小时取 Tooling!D7/D8/D12/D22:D24。焊装按定位焊，动力按搬运估算。
    fixture_design = (6 * 6 + 8 * 10 + 4 * 6 + 20) if biw else (4 * 6 + 4 * 10 + 2 * 6 + 10)
    put(4, fixture(fixture_design), station(24 if biw else 40), robot(8))
    put(5, robot(80 + 32 if biw else 60 + 32))  # Simulation hours!I13:J13 / I11:J11
    put(6, *_vc_groups(robots, plcs, biw))
    put(7, station(12 if biw else 16), fixture(2), robot(4))
    put(8, station(2), fixture(1), plc(2))

    # 电气设计。PLC 软件与电气虚拟调试仅在控制器在范围内时计入。
    put(9, plc(56), station(12), fixture(3), robot(6))
    if plcs:
        put(10, plc(80 if biw else 100), station(20 if biw else 32))
        put(11, plc(48), robot(8), station(8))
    else:
        put(10)
        put(11)

    # 厂内预装与客户现场。编程按 Robot Programme!B7:E7 或 B6:E6
    # 分开计入预装、厂内以及现场安装和调试。海外差旅另由工价模块承担。
    put(12, station(48), fixture(24), robot(16))
    put(13, station(24 if biw else 36), fixture(12), robot(6))
    put(14, *_programming(robots, 3.6 + 3.6 if biw else 2.4 + 2.4))
    put(15, plc(40), station(24), fixture(6), robot(12))
    put(16, plc(16), station(6), robot(4))
    put(17, plc(32), station(16 if biw else 24), robot(8))
    put(18, station(40), fixture(16), robot(12))
    put(19, station(32 if biw else 40), fixture(16), robot(8))
    put(20, *_programming(robots, 9.6 + 12 if biw else 7.2 + 7.2))
    put(21, plc(32), station(20), fixture(4), robot(10))
    put(22, plc(24), station(8), robot(6))
    put(23, plc(48), station(24 if biw else 32), robot(12))

    # 按专业范围配置负责人。工期包含厂内与现场阶段，按月分摊两阶段
    # 协调时间；海外现场增加交接、属地协调和供应链跟进。
    put(24, station(8), fixture(4), robot(2))
    site(25, station(8 if abroad else 6), fixture(3), robot(2))
    put(27, ("工期月", months, 64), technical=False)
    site(28, ("工期月", months, 40 if abroad else 32), technical=False)
    put(30, ("工期月", months, 32), technical=False)
    site(31, ("工期月", months, 64 if abroad else 56), technical=False)
    site(33, ("工期月", months, 24 if abroad else 16), technical=False)
    put(35, plc(24), station(6), robot(2))
    site(36, plc(24 if abroad else 16), station(4), robot(2))
    put(38, robot(4))
    site(39, robot(6 if abroad else 4))
    site(41, ("工期月", months, 16 if abroad else 8), technical=False)

    # 每班各培训一组人员。陪产按 8 小时一个班，国内 3 天、海外 5 天。
    put(43, ("班次", shifts, 8), technical=False)
    site(45, ("班次", shifts, 8 * (5 if abroad else 3)), technical=False)
    return dict(sorted(result.items()))
