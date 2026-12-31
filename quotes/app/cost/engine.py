"""双引擎统一计算内核：
1. Engine A (Top-Down)：按确定版采购锚点金额 + 4套历史项目比例模型（支持单行改比例/锁定金额）倒推 V13 总价。
2. Engine B (Bottom-Up)：按 42 工种工时、5地 Make-or-Buy 加权工价、海外差旅、直采物料与费用正向累加。
3. Hybrid Fusion：逐项对比 Top-Down 与 Bottom-Up（偏差预警 >20%），支持逐行选源融合（模型/工时/手动）。
4. Commercial Simulation：统一计算 V13 第 4 页 Total Cost、第 1 页 China&IC FCA（A/B/C 三栏）、
   第 2 页 Executive Summary（中欧/美元双表）与第 3 页 Cost Opp&Risk，并做严密闭环校验。
"""
from __future__ import annotations

import math
from typing import Any

from .engineering import normalize_engineering, predict_hours
from .presets import (
    BOTTOMUP_JOBS,
    DIRECT_ROW_KEYS,
    DOMESTIC_SITE_ALLOWANCE,
    FCA_COMPONENTS,
    OVERSEAS_TRAVEL_RATE,
    PRESETS,
    TOPDOWN_MANPOWER_SPLIT,
    V13_ROWS,
)


def _f(val: Any, default: float = 0.0) -> float:
    try:
        x = float(val)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _preset_for(business: str, region: str) -> dict:
    key = f"{business}_{region}"
    return PRESETS.get(key, PRESETS["biw_overseas"])


_RATE_LIMITS = {
    "inflation": .5, "duty_rate": 1., "contingency": .5, "overhead": .5,
    "warranty_rate": .2, "quality_rate": .2, "margin": .95, "vat_rate": .5,
}


def _number(value, name, maximum=math.inf):
    x = _f(value, math.nan)
    if isinstance(value, bool) or not math.isfinite(x) or not 0 <= x <= maximum:
        limit = f"至 {maximum:g}" if math.isfinite(maximum) else "以上"
        raise ValueError(f"{name} 请输入 0 {limit}的有限数值")
    return x


def _coverage(payload, preset):
    """只有显式报齐的、有历史权重的科目能确定估算规模。局部明细只提供金额下限。"""
    weights = preset["direct_weights"]
    allowed = {row["key"] for row in V13_ROWS if row.get("anchorable")}
    keys = list(dict.fromkeys(payload.get("anchor_rows") or preset["default_anchor_rows"]))
    if any(k not in allowed for k in keys):
        raise ValueError("采购锚点含无效科目")
    if not payload.get("use_anchor_breakdown"):
        if any(weights[k] <= 0 for k in keys):
            raise ValueError("零历史权重科目不能用于反推，请将已知金额录入对应成本行")
        return keys, {}, {}
    amounts = payload.get("anchor_breakdown") or {}
    if not isinstance(amounts, dict) or set(amounts) - allowed:
        raise ValueError("清单含无效的分项科目")
    known = {k: _number(v, k) for k, v in amounts.items()}
    status = payload.get("anchor_status") or {}
    if not isinstance(status, dict) or any(
        k not in allowed or s not in ("unknown", "partial", "complete") for k, s in status.items()
    ):
        raise ValueError("采购科目报齐状态无效")
    complete = [k for k, s in status.items() if s == "complete"]
    if not complete:
        raise ValueError("请确认至少一个已报齐、金额和历史权重均大于零的采购科目")
    if any(weights[k] <= 0 or known.get(k, 0) <= 0 for k in complete):
        raise ValueError("零金额或零历史权重科目不能作为反推依据")
    partial = {k: v for k, v in known.items() if v > 0 and k not in complete}
    return complete, known, partial


def _apply_v13_tail(direct: dict[str, float], rates: dict[str, float], region: str) -> dict[str, Any]:
    """根据 D4..D19 直接成本，按 V13 原生公式计算 D20..D24、E4..E24、D25..D27、D31、E31。"""
    infl_r = rates["inflation"]
    duty_r = rates["duty_rate"]
    cont_r = rates["contingency"]
    oh_r = rates["overhead"]
    margin = rates["margin"]
    vat_r = rates["vat_rate"]

    d_sum = sum(max(0.0, _f(direct.get(k), 0.0)) for k in DIRECT_ROW_KEYS)
    d20 = d_sum * infl_r
    d21 = d_sum * duty_r
    d22 = (d_sum + d20 + d21) / (1.0 - cont_r) * cont_r if cont_r > 0 else 0.0
    d23 = (d_sum + d20 + d21 + d22) * oh_r
    total_cost = d_sum + d20 + d21 + d22 + d23

    amounts = {k: max(0.0, _f(direct.get(k), 0.0)) for k in DIRECT_ROW_KEYS}
    amounts["D20"] = d20
    amounts["D21"] = d21
    amounts["D22"] = d22
    amounts["D23"] = d23

    shares = {k: (amounts[k] / total_cost if total_cost > 0 else 0.0) for k in amounts}

    controls_share = shares["D10"] + shares["D11"] + shares["D12"] + shares["D13"]
    purch_share = shares["D4"] + shares["D5"] + shares["D6"] + shares["D10"] + shares["D14"] + shares["D17"]
    manpower_share = 1.0 - purch_share if total_cost > 0 else 0.0

    price_ex_vat = total_cost / (1.0 - margin) if (total_cost > 0 and margin < 1.0) else 0.0
    price_inc_vat = price_ex_vat * (1.0 + vat_r)
    gross_profit = price_ex_vat - total_cost

    return {
        "direct_sum": d_sum,
        "amounts": amounts,
        "shares": shares,
        "total_cost": total_cost,
        "controls_cost": amounts["D10"] + amounts["D11"] + amounts["D12"] + amounts["D13"],
        "controls_share": controls_share,
        "purch_cost": amounts["D4"] + amounts["D5"] + amounts["D6"] + amounts["D10"] + amounts["D14"] + amounts["D17"],
        "purch_share": purch_share,
        "manpower_share": manpower_share,
        "margin": margin,
        "vat_rate": vat_r,
        "gross_profit": gross_profit,
        "price_ex_vat": price_ex_vat,
        "price_inc_vat": price_inc_vat,
    }


def _apply_share_edit(direct, key, ratio, anchors, locked, imported, floors, weights):
    """ratio 是占直接成本比例。已报齐金额、固定金额和部分报价下限优先。"""
    invalid = "目标占比与采购金额、固定金额或已知报价冲突"
    if key not in anchors:
        # 锚点决定的其余金额不变，解 x = ratio × (x + others)。
        if ratio >= 1:
            raise ValueError(invalid)
        value = sum(v for k, v in direct.items() if k != key) * ratio / (1 - ratio)
        if value < floors.get(key, 0) - .005:
            raise ValueError(invalid)
        direct[key] = value
        return

    free = [k for k in direct if k not in anchors and k not in locked]
    base = sum(direct[k] for k in direct if k not in free)
    if imported:
        # 分项锚点金额固定，目标占比唯一确定直接成本总和。
        if ratio <= 0:
            raise ValueError(invalid)
        available = direct[key] / ratio - base
        while free:
            weight = sum(weights[k] for k in free)
            if available < -.005 or (weight <= 0 and available > .005):
                raise ValueError(invalid)
            scale = max(0., available) / (weight or 1)
            constrained = [k for k in free if weights[k] * scale < floors.get(k, 0)]
            if not constrained:
                for k in free:
                    direct[k] = weights[k] * scale
                return
            for k in constrained:
                direct[k] = floors[k]
                available -= direct[k]
                free.remove(k)
        if abs(available) > .005:
            raise ValueError(invalid)
    else:
        # 仅确认总额时，其他未锁定的锚点科目与自由行共用同一缩放倍数。
        others = [k for k in anchors if k != key and k not in locked]
        budget = direct[key] + sum(direct[k] for k in others)
        denominator = sum(weights[k] for k in others) + ratio * sum(weights[k] for k in free)
        if denominator <= 0 or budget < ratio * base - .005:
            raise ValueError(invalid)
        scale = max(0., budget - ratio * base) / denominator
        for k in others + free:
            direct[k] = weights[k] * scale
        direct[key] = budget - sum(direct[k] for k in others)


def _compute_topdown(payload: dict, preset: dict, region: str, rates: dict[str, float]) -> dict[str, Any]:
    """按已报齐科目确定规模，按历史权重计算其余项，最后满足固定额和分项下限。"""
    td = payload.get("topdown") or {}
    # 在历史模型中锁定某个采购行只改变该模型的假设，不改写原始采购总额。
    shared_amount = payload.get("anchor_amount", preset["default_anchor_amount"])
    anchor_amount = _number(td.get("reference_amount", shared_amount), "采购金额")
    anchor_rows, bucket_amounts, partial = _coverage(payload, preset)

    infl_r = rates["inflation"]
    duty_r = rates["duty_rate"]
    cont_r = rates["contingency"]
    oh_r = rates["overhead"]

    # V13 尾部 4 项公式决定的总成本/直接成本恒定倍数 K，以及直接成本总占比 S_direct
    k_mult = (1.0 + infl_r + duty_r) * (1.0 + oh_r) / (1.0 - cont_r)
    s_direct = 1.0 / k_mult

    # 1. 读取当前权重并归一化到总和 = s_direct（即每行占总成本 T 的真实目标比例）
    raw_weights = td.get("weights") or {}
    base_w = {k: _number(raw_weights.get(k, preset["direct_weights"][k]), f"{k} 权重") for k in DIRECT_ROW_KEYS}
    w_sum = sum(base_w.values())
    if w_sum <= 1e-9:
        raise ValueError("采购科目权重不可全部为零")
    shares_t = {k: base_w[k] / w_sum * s_direct for k in DIRECT_ROW_KEYS}

    # 2. 用户显式锁定为固定金额的行（例如 Bidding Cost = 1,000,000）
    raw_locked = td.get("locked_amounts") or {}
    locked = {k: _number(v, f"{k} 固定金额") for k, v in raw_locked.items() if k in DIRECT_ROW_KEYS and v is not None and v != ""}

    # 3. 清单锚点分项金额
    use_breakdown = bool(payload.get("use_anchor_breakdown"))
    if use_breakdown:
        anchor_amount = sum(bucket_amounts[k] for k in anchor_rows)
        for k, value in locked.items():
            if k in anchor_rows and abs(value - bucket_amounts[k]) > .005:
                raise ValueError(f"{k} 已报齐，请先解除固定金额或调整清单")
            if value < partial.get(k, 0) - .005:
                raise ValueError(f"{k} 固定金额不能低于已报金额")

    edited = td.get("edited_share") or {}
    key = edited.get("key")
    if key in DIRECT_ROW_KEYS:
        locked.pop(key, None)
    elif edited:
        raise ValueError("待调整的占比科目无效")
    anchor_s_sum = sum(shares_t[k] for k in anchor_rows)
    if anchor_s_sum <= 1e-6:
        raise ValueError("反推依据的有效占比为零，请检查采购科目及权重")

    direct: dict[str, float] = {}
    # 锁定已选采购行时，同步更新有效反推金额。
    for k in anchor_rows:
        if k in locked:
            direct[k] = locked[k]
        elif use_breakdown:
            direct[k] = max(0.0, _f(bucket_amounts.get(k), 0.0))
        else:
            direct[k] = anchor_amount * (shares_t[k] / anchor_s_sum)
    effective_anchor_amount = sum(direct[k] for k in anchor_rows)

    # 已知成本作为同一科目估算值的下限，不能再累加一次。
    for k in DIRECT_ROW_KEYS:
        if k in anchor_rows:
            continue
        if k in locked:
            direct[k] = locked[k]
        else:
            estimate = effective_anchor_amount * (shares_t[k] / anchor_s_sum)
            direct[k] = max(estimate, partial.get(k, 0.0))

    if key in DIRECT_ROW_KEYS:
        target = _number(edited.get("pct"), "目标占比", 100 * s_direct) / 100
        _apply_share_edit(direct, key, target / s_direct, anchor_rows, locked,
                          use_breakdown, partial, base_w)
    res = _apply_v13_tail(direct, rates, region)
    if key in DIRECT_ROW_KEYS and abs(res["shares"][key] - target) > 1e-7:
        raise ValueError("目标占比与已知金额或固定金额冲突，请调整后重试")
    normalized_weights = {k: res["shares"][k] * 100.0 for k in DIRECT_ROW_KEYS}
    multiplier = (res["total_cost"] / effective_anchor_amount) if effective_anchor_amount > 0 else 0.0
    res.update({
        "anchor_amount": effective_anchor_amount,
        "anchor_rows": anchor_rows,
        "partial_amounts": partial,
        "weights": normalized_weights,
        "locked_amounts": locked,
        "multiplier": multiplier,
        "multiplier_warning": multiplier > 5.0,
        "direct_share_target": s_direct * 100.0,
    })
    return res


def _job_blended_rate(job: dict, region: str, custom_rates: list[float] | None = None,
                      custom_shares: list[float] | None = None, travel_rate: float = OVERSEAS_TRAVEL_RATE) -> tuple[float, float, float]:
    """返回 (综合工价, 差旅补差/h, 占比合计)。"""
    r = custom_rates if (custom_rates and len(custom_rates) == 5) else job["rates"]
    s = custom_shares if (custom_shares and len(custom_shares) == 5) else job["shares"]
    r = [max(0.0, _f(x)) for x in r]
    s = [max(0.0, _f(x)) for x in s]
    share_sum = sum(s)
    inhouse_share = s[0] + s[1] + s[2]
    travel = 0.0
    if region == "overseas" and job["travel"]:
        travel = max(0.0, travel_rate - DOMESTIC_SITE_ALLOWANCE) if job["deduct"] else travel_rate
    blended = (
        r[0] * s[0] + r[1] * s[1] + r[2] * s[2]
        + r[3] * s[3] + r[4] * s[4]
        + travel * inhouse_share
    )
    return blended, travel, share_sum


_PURCHASE_KEYS = tuple(r["key"] for r in V13_ROWS if r.get("anchorable"))
_EXPENSE_KEYS = ("D13", "D18", "D19", "measurement", "lifting", "pack_freight",
                 "consumables", "certification", "workshop_rent")


def _engineering_inputs(payload, business, region):
    supplied = payload.get("engineering", (payload.get("bottomup") or {}).get("engineering", {}))
    if not isinstance(supplied, dict):
        raise ValueError("工程参数应为对象")
    # 旧方案的机器人和 PLC 数量保存在项目抬头；新方案以工程表为准。
    meta = payload.get("meta") or {}
    original = {k: meta[k] for k in ("robot_qty", "plc_qty") if k in meta}
    return normalize_engineering({**original, **supplied}, business, region)


def _direct_cost_inputs(payload, bu):
    """工程核算只接受已知的采购金额、分项和显式费用，不拿历史模型补齐缺项。"""
    entered = bu.get("direct_inputs") or {}
    if not isinstance(entered, dict):
        raise ValueError("工程费用应为分项金额")
    # 浏览器会回传展示值。只有用户明确改过的行才覆盖本次清单。
    edited = bu.get("edited_inputs", entered)
    if "edited_inputs" not in bu and any(j.get("source") == "estimated" for j in bu.get("jobs", [])):
        edited = []  # 旧版自动拆出的金额不可当作实付费用
    if any(k not in entered or k not in _PURCHASE_KEYS + _EXPENSE_KEYS for k in edited):
        raise ValueError("工程直接费用包含未知或缺失的录入项")
    values = {k: _number(entered[k], k) for k in edited}
    allocation = []
    if payload.get("use_anchor_breakdown"):
        amounts = payload.get("anchor_breakdown") or {}
        if not isinstance(amounts, dict) or set(amounts) - set(_PURCHASE_KEYS):
            raise ValueError("清单含无效的采购科目")
        for k, v in amounts.items():
            known = _number(v, k)
            if known:
                values.setdefault(k, known)
    else:
        keys = list(dict.fromkeys(payload.get("anchor_rows") or ["D4", "D10"]))
        if any(k not in _PURCHASE_KEYS for k in keys):
            raise ValueError("采购科目无效")
        amount = _number(payload.get("anchor_amount", 0), "采购总额")
        missing = [k for k in keys if k not in values]
        if missing and amount:
            remainder = amount - sum(values.get(k, 0) for k in keys)
            if remainder < -.005:
                raise ValueError("工程采购分项超过采购总额，请核对分项或修改总额")
            # 无分项单据时只计采购总额一次，不借用历史比例伪造采购拆分。
            values[missing[0]] = max(0., remainder)
            if len(missing) > 1 and remainder > 0:
                allocation = missing
    return values, allocation, list(edited)


def _rates(payload, preset, region):
    user = payload.get("rates") or {}
    rates = {k: _number(user.get(k, v), k, _RATE_LIMITS[k]) for k, v in preset["rates"].items()}
    if region == "domestic":
        rates["duty_rate"] = 0.
    return rates


def seed_bottomup(payload: dict) -> dict:
    """仅由工程输入生成基准，可在采购未报齐时单独请求。"""
    business, region = payload.get("business", "biw"), payload.get("region", "overseas")
    eng = _engineering_inputs(payload, business, region)
    rates = _rates(payload, _preset_for(business, region), region)
    # 重置预测时仍保留自定义工价、配比及已录入的费用。
    bu = payload.get("bottomup") or {}
    jobs = [{**j, "source": "predicted"} for j in bu.get("jobs", [])]
    result = _compute_bottomup({**payload, "bottomup": {**bu, "jobs": jobs}}, eng, business, region, rates)
    return {"engineering": eng, **{k: result[k] for k in (
        "jobs", "direct_inputs", "edited_inputs", "travel_rate", "predicted_hours", "total_hours")}}


def _reserves(base_direct: float, rates: dict[str, float]) -> tuple[float, float]:
    """对不含准备金的直接成本求解 T = (P + (w+q)T) × K。"""
    factor = (1 + rates["inflation"] + rates["duty_rate"]) * (1 + rates["overhead"])
    w, q = rates["warranty_rate"], rates["quality_rate"]
    denom = 1 - rates["contingency"] - (w + q) * factor
    if denom <= 1e-6:
        raise ValueError("质保、质量及附加费率组合无有效解，请降低费率")
    total = base_direct * factor / denom
    return total * w, total * q


def _compute_bottomup(payload: dict, engineering: dict, business: str, region: str, rates: dict[str, float]) -> dict[str, Any]:
    bu = payload.get("bottomup") or {}
    predictions = predict_hours(engineering, business, region)
    travel_rate = _number(bu.get("travel_rate", OVERSEAS_TRAVEL_RATE if region == "overseas" else 0.0), "差旅单价")
    jobs = bu.get("jobs") or []
    job_by_row = {int(j["row"]): j for j in jobs}
    if len(job_by_row) != len(jobs) or job_by_row.keys() - {j["row"] for j in BOTTOMUP_JOBS}:
        raise ValueError("工种行号无效或重复")
    di, allocation, edited = _direct_cost_inputs(payload, bu)

    # 1. 计算 42 个工种的人工费
    job_details = []
    manpower_row_cost: dict[int, float] = {}
    manpower_row_hours: dict[int, float] = {}
    manpower_row_rate: dict[int, float] = {}
    share_warnings = []
    total_hours = 0.0
    total_labour_cost = 0.0

    for tpl in BOTTOMUP_JOBS:
        row = tpl["row"]
        inp = job_by_row.get(row, {})
        prediction = predictions[row]
        source = inp.get("source", "unverified" if "hours" in inp else "predicted")
        if source == "estimated":
            source = "predicted"  # 旧方案的反算缓存不作为实绩沿用
        if source not in ("predicted", "manual", "historical", "unverified"):
            raise ValueError(f"M{row} 工时来源无效")
        hrs = prediction["hours"] if source == "predicted" else _number(inp.get("hours"), f"M{row} 工时")
        r, s = inp.get("rates", tpl["rates"]), inp.get("shares", tpl["shares"])
        if not isinstance(r, list) or not isinstance(s, list) or len(r) != 5 or len(s) != 5:
            raise ValueError(f"M{row} 需要五地工价及配比")
        r = [_number(x, f"M{row} 工价") for x in r]
        s = [_number(x, f"M{row} 占比", 1) for x in s]
        blended, travel, share_sum = _job_blended_rate(tpl, region, r, s, travel_rate)
        if abs(share_sum - 1.0) > 1e-8 or any(price == 0 and share > 0 for price, share in zip(r, s)):
            raise ValueError(f"M{row} 配比合计须为 100%，有配比的地区工价须为正")
        cost = hrs * blended
        manpower_row_cost[row] = cost
        manpower_row_hours[row] = hrs
        manpower_row_rate[row] = blended
        total_hours += hrs
        total_labour_cost += cost
        job_details.append({
            "row": row,
            "stage": tpl["stage"],
            "cn": tpl["cn"],
            "en": tpl["en"],
            "cost_row": tpl["cost_row"],
            "hours": hrs,
            "blended_rate": round(blended, 2),
            "travel_add": round(travel, 2),
            "cost": round(cost, 2),
            "rates": r,
            "shares": s,
            "source": source,
            "predicted_hours": prediction["hours"],
            "basis": prediction["basis"],
            "custom_mix": bool(inp.get("custom_mix")),
        })

    # 2. 组装非质保/质量的直接成本 P
    measurement, lifting, pack_freight, consumables, certification, workshop_rent = (
        di.get(k, 0.) for k in _EXPENSE_KEYS[3:])
    d4, d5, d6, d10, d13, d14, d17, d18, d19 = (
        di.get(k, 0.) for k in ("D4", "D5", "D6", "D10", "D13", "D14", "D17", "D18", "D19"))

    d7 = sum(manpower_row_cost[r] for r in range(4, 9))
    d8 = manpower_row_cost[12] + manpower_row_cost[13] + manpower_row_cost[18] + manpower_row_cost[19] + measurement + lifting
    d9 = manpower_row_cost[14] + manpower_row_cost[20]
    d11 = manpower_row_cost[9] + manpower_row_cost[10] + manpower_row_cost[11]
    d12 = sum(manpower_row_cost[r] for r in (15, 16, 17, 21, 22, 23))
    d15 = sum(manpower_row_cost[r] for r in range(24, 43))
    d16_no_reserves = (
        manpower_row_cost[43] + manpower_row_cost[45] + manpower_row_cost[46]
        + pack_freight + consumables + certification + workshop_rent
    )

    # 3. 代数反解 Warranty (w) 与 Quality (q)，消除与 Total Cost 的循环引用
    # T = ((P + (w+q)T) * (1 + i + duty_on_direct)) * (1 + o) / (1 - c)
    p_direct = d4 + d5 + d6 + d7 + d8 + d9 + d10 + d11 + d12 + d13 + d14 + d15 + d16_no_reserves + d17 + d18 + d19
    warranty_cost, quality_cost = _reserves(p_direct, rates)
    d16 = d16_no_reserves + warranty_cost + quality_cost

    direct = {
        "D4": d4, "D5": d5, "D6": d6, "D7": d7, "D8": d8, "D9": d9,
        "D10": d10, "D11": d11, "D12": d12, "D13": d13, "D14": d14,
        "D15": d15, "D16": d16, "D17": d17, "D18": d18, "D19": d19,
    }
    res = _apply_v13_tail(direct, rates, region)

    # 填充完整 4..55 行用于无损写入 V13 第 7 页
    manpower_row_cost[44] = pack_freight
    manpower_row_cost[47] = warranty_cost
    manpower_row_cost[48] = quality_cost
    if region == "overseas":
        manpower_row_cost[49] = 0.0
        manpower_row_cost[50] = measurement
        manpower_row_cost[51] = 0.0
        manpower_row_cost[52] = lifting
    else:
        manpower_row_cost[49] = measurement
        manpower_row_cost[50] = 0.0
        manpower_row_cost[51] = lifting
        manpower_row_cost[52] = 0.0
    manpower_row_cost[53] = consumables
    manpower_row_cost[54] = certification
    manpower_row_cost[55] = workshop_rent

    res.update({
        "predicted_hours": round(sum(x["hours"] for x in predictions.values()), 2),
        "total_hours": round(total_hours, 2),
        "unallocated_keys": allocation,
        "missing_inputs": [k for k in _PURCHASE_KEYS + _EXPENSE_KEYS if k not in di and k not in allocation],
        "edited_inputs": edited,
        "legacy_estimates": any(j.get("source") == "estimated" for j in jobs),
        "total_labour_cost": round(total_labour_cost, 2),
        "warranty_cost": round(warranty_cost, 2),
        "quality_cost": round(quality_cost, 2),
        "d16_before_reserves": d16_no_reserves,
        "jobs": job_details,
        "direct_inputs": {
            "D4": d4, "D5": d5, "D6": d6, "D10": d10, "D13": d13, "D14": d14,
            "D17": d17, "D18": d18, "D19": d19,
            "pack_freight": pack_freight, "measurement": measurement, "lifting": lifting,
            "consumables": consumables, "certification": certification, "workshop_rent": workshop_rent,
        },
        "manpower_row_cost": manpower_row_cost,
        "manpower_row_hours": manpower_row_hours,
        "manpower_row_rate": manpower_row_rate,
        "travel_rate": travel_rate,
        "share_warnings": share_warnings,
    })
    return res


def _split_total_cost_to_manpower(
    amounts: dict[str, float],
    total_cost: float,
    region: str,
    warranty_rate: float,
    quality_rate: float,
) -> dict[int, float]:
    """将 V13 Total Cost 金额精确拆分到 Total Manpower & Make or buy 第 4..55 行，确保任意汇总公式零差额。"""
    mp = {r: 0.0 for r in range(4, 56)}
    suffix = "overseas" if region == "overseas" else "domestic"

    def alloc(key: str, total_val: float):
        weights = TOPDOWN_MANPOWER_SPLIT[key]
        for row, w in weights.items():
            mp[row] = total_val * w

    alloc("D7", amounts["D7"])
    alloc(f"D8_{suffix}", amounts["D8"])
    alloc(f"D9_{suffix}", amounts["D9"])
    alloc("D11", amounts["D11"])
    alloc(f"D12_{suffix}", amounts["D12"])
    alloc(f"D15_{suffix}", amounts["D15"])

    # D16 = F43..F48 + F53..F55；优先扣出质保 F47 与质量 F48，若 D16 不够则按比例缩放
    d16 = amounts["D16"]
    raw_w = total_cost * warranty_rate
    raw_q = total_cost * quality_rate
    if raw_w + raw_q <= d16:
        mp[47] = raw_w
        mp[48] = raw_q
        rem = d16 - raw_w - raw_q
    else:
        scale = d16 / (raw_w + raw_q) if (raw_w + raw_q) > 0 else 0.0
        mp[47] = raw_w * scale
        mp[48] = raw_q * scale
        rem = 0.0
    alloc(f"D16_rem_{suffix}", rem)
    return mp


def _build_fused_manpower(
    fused_amounts: dict[str, float],
    fused_total: float,
    fusion_sources: dict[str, str],
    bottomup_res: dict[str, Any],
    region: str,
    rates: dict[str, float],
) -> tuple[dict[int, float], dict[int, float], dict[int, float]]:
    """根据每行融合来源生成与 Total Cost 100% 闭环的 Total Manpower (cost, hours, rate)。"""
    w_r = rates["warranty_rate"]
    q_r = rates["quality_rate"]

    mp_cost = _split_total_cost_to_manpower(fused_amounts, fused_total, region, w_r, q_r)
    bu_cost = bottomup_res["manpower_row_cost"]
    bu_hrs = bottomup_res["manpower_row_hours"]
    bu_rate = bottomup_res["manpower_row_rate"]

    # 若某个成本行选择了 bottomup，直接采用该组真实的 Bottom-Up 工种明细（保证之和精确等于 fused_amounts[k]）
    row_groups = {
        "D7":  list(range(4, 9)),
        "D8":  [12, 13, 18, 19, 49, 50, 51, 52],
        "D9":  [14, 20],
        "D11": [9, 10, 11],
        "D12": [15, 16, 17, 21, 22, 23],
        "D15": list(range(24, 43)),
        "D16": [43, 44, 45, 46, 47, 48, 53, 54, 55],
    }

    mp_hours = {r: 0.0 for r in range(4, 56)}
    mp_rates = {r: 0.0 for r in range(4, 56)}
    job_map = {j["row"]: j for j in BOTTOMUP_JOBS}

    for cost_key, rows in row_groups.items():
        if fusion_sources.get(cost_key) == "bottomup":
            for r in rows:
                if r in (47, 48):
                    continue  # 质保和质量按融合后的项目总额计提，保留其他费用及工时原值
                mp_cost[r] = bu_cost.get(r, 0.0)
                if r in job_map:
                    mp_rates[r] = bu_rate.get(r, 0.0)
                    mp_hours[r] = bu_hrs.get(r, 0.0)
        else:
            for r in rows:
                if r in job_map:
                    rate = bu_rate.get(r, 0.0)
                    if rate <= 0:
                        rate, _, _ = _job_blended_rate(job_map[r], region)
                    mp_rates[r] = rate
                    mp_hours[r] = (mp_cost[r] / rate) if rate > 0 else 0.0

    return mp_cost, mp_hours, mp_rates


def _compute_fca_and_exec(
    fused: dict[str, Any],
    mp_cost: dict[int, float],
    mp_hours: dict[int, float],
    payload: dict,
    fx: dict[str, float],
) -> dict[str, Any]:
    """计算 V13 可见第 1 页 (China&IC FCA)、第 2 页 (Executive Summary) 与第 3 页 (Cost Opp&Risk)。"""
    amt = fused["amounts"]
    eur_fx = max(0.01, _f(fx.get("eur_cny"), 7.694))
    usd_fx = max(0.01, _f(fx.get("usd_cny"), 7.20))

    # 1. 第 3 页 Cost Opp&Risk
    opp_items_raw = payload.get("opp_risk") or []
    opp_items = []
    dev_total = 0.0
    for idx, item in enumerate(opp_items_raw[:11], 1):
        now_v = _f(item.get("cost_now"), 0.0)
        tobe_v = _f(item.get("cost_to_be"), now_v)
        agree = str(item.get("agree", "Y")).upper() in ("Y", "YES", "1", "TRUE")
        include = str(item.get("include", "Y")).upper() in ("Y", "YES", "1", "TRUE")
        delta = (tobe_v - now_v) if include else 0.0
        dev_total += delta
        opp_items.append({
            "no": idx,
            "item": str(item.get("item", "")).strip(),
            "cost_now": now_v,
            "cost_to_be": tobe_v,
            "action": str(item.get("action", "")).strip(),
            "agree": "Y" if agree else "N",
            "deviation": "Y" if include else "N",
            "delta": delta,
        })

    # 2. 第 1 页 China&IC FCA 18 项（严格对应原版 FCA 公式，修复了原表漏项）
    fca_cfg = payload.get("fca") or {}
    best_discounts = fca_cfg.get("best_discounts") or {}
    bid_discounts = fca_cfg.get("bid_discounts") or {}

    base_map = {
        1:  amt["D6"],
        2:  amt["D4"] + amt["D5"] + amt["D14"],
        3:  amt["D10"],
        4:  sum(mp_cost[r] for r in (9, 10, 11, 15, 16, 17, 21, 22, 23, 35, 36, 37)),
        5:  sum(mp_cost[r] for r in (14, 20, 38, 39, 40)),
        6:  sum(mp_cost[r] for r in (4, 5, 6, 7, 8, 24)),
        7:  mp_cost[12] + mp_cost[18],
        8:  sum(mp_cost[r] for r in (13, 19, 25, 26, 30, 31, 32, 33, 34, 51, 52)),
        9:  sum(mp_cost[r] for r in (27, 28, 29, 41, 42, 43, 45, 46, 49, 50)),
        10: amt["D13"],
        11: amt["D17"] + mp_cost[44] + mp_cost[53] + mp_cost[54] + mp_cost[55],
        12: amt["D18"],
        13: amt["D19"],
        14: dev_total,
        15: amt["D23"] + mp_cost[47] + mp_cost[48],
        16: amt["D20"],
        17: amt["D22"],
        18: amt["D21"],
    }
    hours_map = {
        4: sum(mp_hours[r] for r in (9, 10, 11, 15, 16, 17, 21, 22, 23, 35, 36, 37)),
        5: sum(mp_hours[r] for r in (14, 20, 38, 39, 40)),
        6: sum(mp_hours[r] for r in (4, 5, 6, 7, 8, 24)),
        7: mp_hours[12] + mp_hours[18],
        8: sum(mp_hours[r] for r in (13, 19, 25, 26, 30, 31, 32, 33, 34)),
        9: sum(mp_hours[r] for r in (27, 28, 29, 41, 42, 43, 45, 46)),
    }

    fca_rows = []
    a_sub = b_sub = c_sub = 0.0
    a_ovh = b_ovh = c_ovh = 0.0
    for comp in FCA_COMPONENTS:
        cid = comp["id"]
        base_val = base_map[cid]
        b_dis = _clamp(_f(best_discounts.get(str(cid)), comp["best_dis"]), 0.0, 2.0)
        c_dis = _clamp(_f(bid_discounts.get(str(cid)), comp["bid_dis"]), 0.0, 2.0)
        b_val = base_val * b_dis
        c_val = base_val * c_dis
        if cid <= 14:
            a_sub += base_val
            b_sub += b_val
            c_sub += c_val
        else:
            a_ovh += base_val
            b_ovh += b_val
            c_ovh += c_val
        fca_rows.append({
            "id": cid,
            "row": comp["row"],
            "cn": comp["cn"],
            "en": comp["en"],
            "hours": hours_map.get(cid, 0.0),
            "base_cny": base_val,
            "best_dis": b_dis,
            "best_cny": b_val,
            "bid_dis": c_dis,
            "bid_cny": c_val,
        })

    a_total = a_sub + a_ovh
    b_total = b_sub + b_ovh
    c_total = c_sub + c_ovh

    a_margin = fused["margin"]
    b_margin = _clamp(_f(fca_cfg.get("best_margin"), a_margin), 0.0, 0.95)
    c_margin = _clamp(_f(fca_cfg.get("bid_margin"), a_margin), 0.0, 0.95)

    a_price = a_total / (1.0 - a_margin) if a_margin < 1.0 else 0.0
    b_price = b_total / (1.0 - b_margin) if b_margin < 1.0 else 0.0
    c_price = c_total / (1.0 - c_margin) if c_margin < 1.0 else 0.0

    target_price = max(0.0, _f(fca_cfg.get("target_price"), 0.0))
    target_margin = _clamp(_f(fca_cfg.get("target_margin"), a_margin), 0.0, 0.95)
    target_cost_cap = target_price * (1.0 - target_margin)

    # 3. 第 2 页 Executive Summary（精确对齐原表行号 C9..C29）
    exec_c9 = amt["D6"]
    exec_c11 = amt["D4"] + amt["D5"] + amt["D14"] + amt["D17"]
    exec_c13 = amt["D10"]
    exec_c15 = sum(mp_cost[r] for r in (4, 5, 6, 7, 8, 9, 10, 11, 24, 25, 26, 35, 36, 37))
    exec_c17 = sum(mp_cost[r] for r in range(12, 18))
    exec_c19 = (
        sum(mp_cost[r] for r in range(18, 24))
        + mp_cost[49] + mp_cost[50] + mp_cost[51] + mp_cost[52]
        + mp_cost[45] + mp_cost[46] + amt["D13"]
    )
    exec_c21 = 0.0
    exec_c23 = amt["D15"] - sum(mp_cost[r] for r in (24, 25, 26, 35, 36, 37))
    exec_c25 = amt["D16"] + amt["D18"] + amt["D19"] + amt["D20"] + amt["D21"] - mp_cost[45] - mp_cost[46]
    exec_c27 = amt["D22"]
    exec_c29 = amt["D23"]
    exec_total = exec_c9 + exec_c11 + exec_c13 + exec_c15 + exec_c17 + exec_c19 + exec_c21 + exec_c23 + exec_c25 + exec_c27 + exec_c29

    return {
        "opp_risk": opp_items,
        "deviation_total": dev_total,
        "fca": {
            "rows": fca_rows,
            "a_subtotal": a_sub, "b_subtotal": b_sub, "c_subtotal": c_sub,
            "a_total": a_total,  "b_total": b_total,  "c_total": c_total,
            "a_margin": a_margin, "b_margin": b_margin, "c_margin": c_margin,
            "a_price": a_price,  "b_price": b_price,  "c_price": c_price,
            "a_price_eur": a_price / eur_fx,
            "b_price_eur": b_price / eur_fx,
            "c_price_eur": c_price / eur_fx,
            "target_price": target_price,
            "target_margin": target_margin,
            "target_cost_cap": target_cost_cap,
            "reconcile_diff": round((a_total - dev_total) - fused["total_cost"], 2),
        },
        "exec_summary": {
            "eur_fx": eur_fx,
            "usd_fx": usd_fx,
            "rows": {
                "C9": exec_c9, "C11": exec_c11, "C13": exec_c13, "C15": exec_c15,
                "C17": exec_c17, "C19": exec_c19, "C21": exec_c21, "C23": exec_c23,
                "C25": exec_c25, "C27": exec_c27, "C29": exec_c29,
            },
            "total_cny": exec_total,
            "total_eur": exec_total / eur_fx,
            "total_usd": exec_total / usd_fx,
            "general_detail": {
                "package_shipping": mp_cost[44],
                "financial": amt["D18"],
                "tax": amt["D21"],
                "warranty": mp_cost[47],
                "consumables": mp_cost[53],
                "others": exec_c25 - (mp_cost[44] + amt["D18"] + amt["D21"] + mp_cost[47] + mp_cost[53]),
            },
            "reconcile_diff": round(exec_total - fused["total_cost"], 2),
        },
    }


def calculate_cost(payload: dict) -> dict[str, Any]:
    """双引擎统一计算入口（Top-Down + Bottom-Up + 对比融合 + FCA + Executive Summary）。"""
    business = payload.get("business") if payload.get("business") in ("biw", "powertrain") else "biw"
    region = payload.get("region") if payload.get("region") in ("domestic", "overseas") else "overseas"
    preset = _preset_for(business, region)

    rates = _rates(payload, preset, region)
    engineering = _engineering_inputs(payload, business, region)
    fx_in = payload.get("fx") or {}
    fx = {k: _number(fx_in.get(k, v), k) for k, v in preset["fx"].items()}
    if min(fx.values()) < .01:
        raise ValueError("汇率不能小于 0.01")

    # 两条计算路径仅共享订单事实、业务场景和费率。没有可反推的采购依据时仍能独立核算工时。
    bottomup = _compute_bottomup(payload, engineering, business, region, rates)

    # 3. 成本对比与融合
    fusion_cfg = payload.get("fusion") or {}
    default_mode = fusion_cfg.get("default_mode") or payload.get("active_engine") or "topdown"
    if default_mode not in ("topdown", "bottomup"):
        default_mode = "topdown"
    row_sources_in = fusion_cfg.get("sources") or {}
    manual_in = fusion_cfg.get("manual_amounts") or {}

    standalone = default_mode == "bottomup" and all(src == "bottomup" for src in row_sources_in.values())
    no_anchor = ("complete" not in (payload.get("anchor_status") or {}).values()
                 if payload.get("use_anchor_breakdown") else not _f(payload.get("anchor_amount")))
    available = not (standalone and no_anchor)
    topdown = _compute_topdown(payload, preset, region, rates) if available else None
    if topdown:
        topdown.update(warranty_rate=rates["warranty_rate"], quality_rate=rates["quality_rate"])

    fusion_sources: dict[str, str] = {}
    fused_direct: dict[str, float] = {}
    comparison_rows = []
    alert_count = 0

    for row_meta in V13_ROWS:
        k = row_meta["key"]
        if row_meta["kind"] != "direct":
            continue
        td_val = topdown["amounts"][k] if topdown else 0.
        bu_val = bottomup["amounts"][k]
        src = row_sources_in.get(k, default_mode)
        if src not in ("topdown", "bottomup", "manual"):
            src = default_mode
        fusion_sources[k] = src

        if src == "manual":
            chosen = _number(manual_in.get(k, td_val), f"{k} 手动金额")
        elif src == "bottomup":
            chosen = bu_val
        else:
            chosen = td_val
        fused_direct[k] = chosen

        diff = bu_val - td_val
        diff_pct = diff / td_val if td_val > 0 else None
        unallocated = k in bottomup["unallocated_keys"]
        is_alert = (available and not unallocated and max(td_val, bu_val) > 1000
                    and (diff_pct is None or abs(diff_pct) > .20))
        if is_alert:
            alert_count += 1
        comparison_rows.append({
            "key": k,
            "row": row_meta["row"],
            "group_cn": row_meta["group_cn"],
            "cn": row_meta["cn"],
            "en": row_meta["en"],
            "topdown": round(td_val, 2),
            "bottomup": round(bu_val, 2),
            "diff": round(diff, 2),
            "diff_pct": round(diff_pct * 100.0, 2) if diff_pct is not None else None,
            "unallocated": unallocated,
            "alert": is_alert,
            "source": src,
            "fused": round(chosen, 2),
        })

    if fusion_sources["D16"] == "bottomup":
        before = bottomup["d16_before_reserves"]
        base = before + sum(v for k, v in fused_direct.items() if k != "D16")
        fused_direct["D16"] = before + sum(_reserves(base, rates))
        next(r for r in comparison_rows if r["key"] == "D16")["fused"] = round(fused_direct["D16"], 2)
    if payload.get("use_anchor_breakdown"):
        for k, value in (payload.get("anchor_breakdown") or {}).items():
            if (payload.get("anchor_status") or {}).get(k) == "complete" and abs(fused_direct[k] - float(value)) > .005:
                raise ValueError(f"{k} 已报齐，融合金额必须与清单一致。如需调整请先修改清单")
            if fused_direct[k] < float(value) - .005:
                raise ValueError(f"{k} 融合金额不能低于清单已知金额")
    group = bottomup["unallocated_keys"]
    if len({fusion_sources[k] for k in group}) > 1:
        raise ValueError("请先拆分工程采购总额，再逐行融合这些采购科目")
    fused = _apply_v13_tail(fused_direct, rates, region)
    for row_meta in V13_ROWS:
        if available and row_meta["kind"] == "formula":
            k = row_meta["key"]
            td_val = topdown["amounts"][k]
            bu_val = bottomup["amounts"][k]
            f_val = fused["amounts"][k]
            diff = bu_val - td_val
            diff_pct = diff / td_val if td_val > 0 else None
            comparison_rows.append({
                "key": k,
                "row": row_meta["row"],
                "group_cn": row_meta["group_cn"],
                "cn": row_meta["cn"],
                "en": row_meta["en"],
                "topdown": round(td_val, 2),
                "bottomup": round(bu_val, 2),
                "diff": round(diff, 2),
                "diff_pct": round(diff_pct * 100.0, 2) if diff_pct is not None else None,
                "alert": False,
                "source": "formula",
                "fused": round(f_val, 2),
            })

    # 4. 构造闭环 Manpower 明细 + 计算 FCA & Executive Summary
    mp_cost, mp_hours, mp_rates = _build_fused_manpower(
        fused["amounts"], fused["total_cost"], fusion_sources, bottomup, region, rates
    )
    commercial = _compute_fca_and_exec(fused, mp_cost, mp_hours, payload, fx)
    fused["reserve_shortfall"] = round(max(0., fused["total_cost"] * (
        rates["warranty_rate"] + rates["quality_rate"]) - mp_cost[47] - mp_cost[48]), 2)
    verified = [j for j in bottomup["jobs"] if j["source"] in ("manual", "historical")]

    meta_in = payload.get("meta") or {}
    robot_qty, plc_qty = engineering["robot_qty"], engineering["plc_qty"]
    # 比较相同工作范围，避免未录入的材料和财务费用掩盖工程量本身的偏差。
    work_keys = ("D7", "D8", "D9", "D11", "D12", "D15")
    def work_cost(result):
        return sum(result["amounts"][k] for k in work_keys)
    gap = bottomup["total_cost"] - topdown["total_cost"] if available else None
    work_delta = work_cost(bottomup) - work_cost(topdown) if available else None
    return {
        "engineering": engineering,
        "business": business,
        "region": region,
        "preset_id": preset["id"],
        "preset_title": preset["title"],
        "rates": rates,
        "fx": fx,
        "meta": {
            "client": str(meta_in.get("client", "")).strip() or "COMAU Customer",
            "project": str(meta_in.get("project", "")).strip() or preset["title"],
            "commodity": str(meta_in.get("commodity", "")).strip() or ("BIW" if business == "biw" else "Powertrain"),
            "robot_qty": robot_qty,
            "plc_qty": plc_qty,
        },
        "topdown": topdown,
        "bottomup": {k: v for k, v in bottomup.items() if k not in ("manpower_row_cost", "manpower_row_hours", "manpower_row_rate")},
        "fused": fused,
        "fusion_sources": fusion_sources,
        "comparison": {
            "available": available,
            "verified_jobs": len(verified),
            "predicted_jobs": sum(j["source"] == "predicted" for j in bottomup["jobs"]),
            "job_count": len(bottomup["jobs"]),
            "rows": comparison_rows if available else [],
            "alert_count": alert_count,
            "total_diff": round(gap, 2) if available else None,
            "total_diff_pct": round(gap / topdown["total_cost"] * 100, 2)
                if available and topdown["total_cost"] else None,
            "work_keys": list(work_keys),
            "work_topdown": round(work_cost(topdown), 2) if available else None,
            "work_bottomup": round(work_cost(bottomup), 2),
            "work_diff": round(work_delta, 2) if available else None,
            "work_diff_pct": round(work_delta / work_cost(topdown) * 100, 2)
                if available and work_cost(topdown) else None,
        },
        "kpi": {
            "cost_per_robot": round(fused["amounts"]["D9"] / robot_qty, 2) if robot_qty else None,
            "cost_per_plc": round(sum(fused["amounts"][k] for k in ("D10", "D11", "D12")) / plc_qty, 2) if plc_qty else None,
            "manpower_per_plc": round((fused["amounts"]["D11"] + fused["amounts"]["D12"]) / plc_qty, 2) if plc_qty else None,
            "price_eur": round(fused["price_ex_vat"] / fx["eur_cny"], 2),
            "price_usd": round(fused["price_ex_vat"] / fx["usd_cny"], 2),
        },
        "opp_risk": commercial["opp_risk"],
        "deviation_total": commercial["deviation_total"],
        "fca": commercial["fca"],
        "exec_summary": commercial["exec_summary"],
        # 供导出模块使用（API 响应会按需裁剪内部字段）
        "_export": {
            "mp_cost": mp_cost,
            "mp_hours": mp_hours,
            "mp_rates": mp_rates,
        },
    }
