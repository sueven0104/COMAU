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


def _apply_v13_tail(direct: dict[str, float], rates: dict[str, float], region: str) -> dict[str, Any]:
    """根据 D4..D19 直接成本，按 V13 原生公式计算 D20..D24、E4..E24、D25..D27、D31、E31。"""
    infl_r = _clamp(_f(rates.get("inflation"), 0.01), 0.0, 0.5)
    duty_r = _clamp(_f(rates.get("duty_rate"), 0.0), 0.0, 1.0) if region == "overseas" else 0.0
    cont_r = _clamp(_f(rates.get("contingency"), 0.01), 0.0, 0.5)
    oh_r = _clamp(_f(rates.get("overhead"), 0.0149), 0.0, 0.5)
    margin = _clamp(_f(rates.get("margin"), 0.13), 0.0, 0.95)
    vat_r = _clamp(_f(rates.get("vat_rate"), 0.13), 0.0, 0.5)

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


def _compute_topdown(payload: dict, preset: dict, region: str, rates: dict[str, float]) -> dict[str, Any]:
    """严格 100% 闭环的 Top-Down 求解器：
    - 尾部 4 项 (D20..D23) 严格服从 V13 原生公式，其合计占总成本比例由 4 个费率唯一决定：
        K = (1 + i + duty) * (1 + oh) / (1 - cont),  S_direct = 1 / K
    - D4..D19 全部直接成本占比之和恒等于 S_direct，从而保证全部 20 项占总成本比例之和恒等于 100.00%！
    - 支持两种编辑：
        1) 编辑任意直接成本行的「占总成本 %」(edited_share)：自动按比例配平其余未锁定行，
           使该行精确等于输入百分比、全部 20 行合计精确 100.00%，并重算所有关联金额；
        2) 锁定任意行的「固定金额」(locked_amounts)：闭式解出总成本 T = (M_anchor + M_locked) / (S_direct - S_free)，
           保持锁定行和锚点行金额精确不变，其余行全部同步重算。
    """
    td = payload.get("topdown") or {}
    anchor_amount = max(0.0, _f(payload.get("anchor_amount"), preset["default_anchor_amount"]))
    anchor_rows = payload.get("anchor_rows") or preset["default_anchor_rows"]
    anchor_rows = [k for k in anchor_rows if k in DIRECT_ROW_KEYS]
    if not anchor_rows:
        anchor_rows = list(preset["default_anchor_rows"])

    infl_r = _clamp(_f(rates.get("inflation"), 0.01), 0.0, 0.5)
    duty_r = _clamp(_f(rates.get("duty_rate"), 0.0), 0.0, 1.0) if region == "overseas" else 0.0
    cont_r = _clamp(_f(rates.get("contingency"), 0.01), 0.0, 0.5)
    oh_r = _clamp(_f(rates.get("overhead"), 0.0149), 0.0, 0.5)

    # V13 尾部 4 项公式决定的总成本/直接成本恒定倍数 K，以及直接成本总占比 S_direct
    k_mult = (1.0 + infl_r + duty_r) * (1.0 + oh_r) / (1.0 - cont_r)
    s_direct = 1.0 / k_mult

    # 1. 读取当前权重并归一化到总和 = s_direct（即每行占总成本 T 的真实目标比例）
    raw_weights = td.get("weights") or {}
    base_w = {k: max(0.0, _f(raw_weights.get(k), preset["direct_weights"][k])) for k in DIRECT_ROW_KEYS}
    w_sum = sum(base_w.values())
    if w_sum <= 1e-9:
        base_w = dict(preset["direct_weights"])
        w_sum = sum(base_w.values()) or 1.0
    shares_t = {k: base_w[k] / w_sum * s_direct for k in DIRECT_ROW_KEYS}

    # 2. 用户显式锁定为固定金额的行（例如 Bidding Cost = 1,000,000）
    raw_locked = td.get("locked_amounts") or {}
    locked = {k: max(0.0, _f(v)) for k, v in raw_locked.items() if k in DIRECT_ROW_KEYS and v is not None and v != ""}

    # 3. 清单锚点分项金额
    bucket_amounts = payload.get("anchor_breakdown") or {}
    use_breakdown = bool(payload.get("use_anchor_breakdown")) and sum(
        max(0.0, _f(bucket_amounts.get(k), 0.0)) for k in anchor_rows
    ) > 0
    if use_breakdown:
        anchor_amount = sum(max(0.0, _f(bucket_amounts.get(k), 0.0)) for k in anchor_rows)

    # 4. 如果用户本次直接修改了某一行 k 的「占总成本 %」(edited_share = {"key": "D7", "pct": 10.0})
    #    自动按比例配平其他直接成本行，使 k 精确等于目标占比，且全部 20 行总和精确 100.00%
    edited = td.get("edited_share")
    if isinstance(edited, dict) and edited.get("key") in DIRECT_ROW_KEYS:
        ek = edited["key"]
        target_s = _clamp(_f(edited.get("pct"), 0.0) / 100.0, 0.0, s_direct - 1e-4)
        # 若该行此前锁了金额，改比例意味着解除金额锁定
        locked.pop(ek, None)

        if ek in anchor_rows and use_breakdown and _f(bucket_amounts.get(ek), 0.0) > 0 and target_s > 1e-6:
            # 锚点行直接由真实草稿金额决定总成本 T = M_ek / target_s，其他锚点行保持草稿金额，其余自由行等比填满剩余空间
            t_target = _f(bucket_amounts.get(ek)) / target_s
            other_fixed_s = 0.0
            for k in anchor_rows:
                if k == ek:
                    shares_t[k] = target_s
                else:
                    shares_t[k] = _f(bucket_amounts.get(k), 0.0) / t_target
                    other_fixed_s += shares_t[k]
            rem_s = max(0.0, s_direct - target_s - other_fixed_s)
            free_others = [k for k in DIRECT_ROW_KEYS if k not in anchor_rows]
            old_free = sum(shares_t[k] for k in free_others)
            if old_free > 1e-9:
                for k in free_others:
                    shares_t[k] = shares_t[k] * (rem_s / old_free)
            elif free_others:
                for k in free_others:
                    shares_t[k] = rem_s / len(free_others)
        else:
            # 通用配平：将剩余直接成本空间 (s_direct - target_s) 按原比例分配给所有其他直接成本行
            others = [k for k in DIRECT_ROW_KEYS if k != ek]
            old_others = sum(shares_t[k] for k in others)
            rem_s = max(0.0, s_direct - target_s)
            shares_t[ek] = target_s
            if old_others > 1e-9:
                scale = rem_s / old_others
                for k in others:
                    shares_t[k] = shares_t[k] * scale
            else:
                # 兜底按预设权重分配
                p_sum = sum(preset["direct_weights"][k] for k in others) or 1.0
                for k in others:
                    shares_t[k] = rem_s * (preset["direct_weights"][k] / p_sum)

    # 5. 确保锚点占比之和为正，计算各直接成本行金额（无重复计入、无意外联动放大）
    anchor_s_sum = sum(shares_t[k] for k in anchor_rows)
    if anchor_s_sum <= 1e-6:
        for k in anchor_rows:
            shares_t[k] = max(0.01, preset["direct_weights"][k] / 100.0 * s_direct)
        tot_s = sum(shares_t.values())
        shares_t = {k: v / tot_s * s_direct for k, v in shares_t.items()}
        anchor_s_sum = sum(shares_t[k] for k in anchor_rows)

    direct: dict[str, float] = {}
    # 5a. 先确定锚点行金额（若用户直接修改了某个锚点行金额，则同步更新有效锚点总额，驱动所有未锁定行重算）
    for k in anchor_rows:
        if k in locked:
            direct[k] = locked[k]
        elif use_breakdown:
            direct[k] = max(0.0, _f(bucket_amounts.get(k), 0.0))
        else:
            direct[k] = anchor_amount * (shares_t[k] / anchor_s_sum)
    effective_anchor_amount = sum(direct[k] for k in anchor_rows)

    # 5b. 非锚点直接成本行：锁定行保持用户输入的固定金额；其余行按当前锚点总额与比例实时反推
    for k in DIRECT_ROW_KEYS:
        if k in anchor_rows:
            continue
        if k in locked:
            direct[k] = locked[k]
        else:
            direct[k] = effective_anchor_amount * (shares_t[k] / anchor_s_sum)

    res = _apply_v13_tail(direct, rates, region)
    # 返回精确归一化后的实际占总成本百分比 (0..100) 作为下一次编辑的基准，确保界面永远精确 100.00%
    normalized_weights = {k: round(res["shares"][k] * 100.0, 4) for k in DIRECT_ROW_KEYS}
    multiplier = (res["total_cost"] / effective_anchor_amount) if effective_anchor_amount > 0 else 0.0
    res.update({
        "anchor_amount": effective_anchor_amount,
        "anchor_rows": anchor_rows,
        "weights": normalized_weights,
        "locked_amounts": locked,
        "multiplier": multiplier,
        "multiplier_warning": multiplier > 5.0,
        "direct_share_target": round(s_direct * 100.0, 4),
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


def seed_bottomup_from_topdown(topdown_res: dict, business: str, region: str) -> dict[str, Any]:
    """把 Top-Down 倒推出的金额按 V13 工种拆分权重反算成 42 工种的初始工时与直接费用，
    让正式版用户切到 Bottom-Up 时立刻有可微调的合理基准，而不是从 42 个 0 开始。"""
    amounts = topdown_res["amounts"]
    total_cost = topdown_res["total_cost"]
    preset = _preset_for(business, region)
    w_r = preset["rates"]["warranty_rate"]
    q_r = preset["rates"]["quality_rate"]

    manpower_amounts = _split_total_cost_to_manpower(amounts, total_cost, region, w_r, q_r)

    jobs_state = []
    for job in BOTTOMUP_JOBS:
        row = job["row"]
        blended, _, _ = _job_blended_rate(job, region)
        amt = manpower_amounts.get(row, 0.0)
        hrs = round(amt / blended, 2) if blended > 0 else 0.0
        jobs_state.append({
            "row": row,
            "hours": hrs,
            "rates": list(job["rates"]),
            "shares": list(job["shares"]),
        })

    direct_inputs = {
        "D4": round(amounts["D4"], 2),
        "D5": round(amounts["D5"], 2),
        "D6": round(amounts["D6"], 2),
        "D10": round(amounts["D10"], 2),
        "D13": round(amounts["D13"], 2),
        "D14": round(amounts["D14"], 2),
        "D17": round(amounts["D17"], 2),
        "D18": round(amounts["D18"], 2),
        "D19": round(amounts["D19"], 2),
        "pack_freight": round(manpower_amounts.get(44, 0.0), 2),
        "measurement": round(manpower_amounts.get(49, 0.0) + manpower_amounts.get(50, 0.0), 2),
        "lifting": round(manpower_amounts.get(51, 0.0) + manpower_amounts.get(52, 0.0), 2),
        "consumables": round(manpower_amounts.get(53, 0.0), 2),
        "certification": round(manpower_amounts.get(54, 0.0), 2),
        "workshop_rent": round(manpower_amounts.get(55, 0.0), 2),
    }
    return {
        "jobs": jobs_state,
        "direct_inputs": direct_inputs,
        "travel_rate": OVERSEAS_TRAVEL_RATE if region == "overseas" else 0.0,
    }


def _compute_bottomup(payload: dict, topdown_res: dict, business: str, region: str, rates: dict[str, float]) -> dict[str, Any]:
    bu = payload.get("bottomup")
    if not bu or not bu.get("jobs"):
        bu = seed_bottomup_from_topdown(topdown_res, business, region)

    travel_rate = max(0.0, _f(bu.get("travel_rate"), OVERSEAS_TRAVEL_RATE if region == "overseas" else 0.0))
    job_by_row = {int(j["row"]): j for j in (bu.get("jobs") or []) if "row" in j}
    di = bu.get("direct_inputs") or {}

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
        hrs = max(0.0, _f(inp.get("hours"), 0.0))
        blended, travel, share_sum = _job_blended_rate(
            tpl, region, inp.get("rates"), inp.get("shares"), travel_rate
        )
        if abs(share_sum - 1.0) > 1e-4:
            share_warnings.append(f"{tpl['cn']} 占比合计 {share_sum*100:.1f}% ≠ 100%")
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
            "rates": inp.get("rates") or list(tpl["rates"]),
            "shares": inp.get("shares") or list(tpl["shares"]),
        })

    # 2. 组装非质保/质量的直接成本 P
    measurement = max(0.0, _f(di.get("measurement"), 0.0))
    lifting = max(0.0, _f(di.get("lifting"), 0.0))
    pack_freight = max(0.0, _f(di.get("pack_freight"), 0.0))
    consumables = max(0.0, _f(di.get("consumables"), 0.0))
    certification = max(0.0, _f(di.get("certification"), 0.0))
    workshop_rent = max(0.0, _f(di.get("workshop_rent"), 0.0))

    d4 = max(0.0, _f(di.get("D4"), topdown_res["amounts"]["D4"]))
    d5 = max(0.0, _f(di.get("D5"), topdown_res["amounts"]["D5"]))
    d6 = max(0.0, _f(di.get("D6"), topdown_res["amounts"]["D6"]))
    d10 = max(0.0, _f(di.get("D10"), topdown_res["amounts"]["D10"]))
    d13 = max(0.0, _f(di.get("D13"), 0.0))
    d14 = max(0.0, _f(di.get("D14"), 0.0))
    d17 = max(0.0, _f(di.get("D17"), topdown_res["amounts"]["D17"]))
    d18 = max(0.0, _f(di.get("D18"), topdown_res["amounts"]["D18"]))
    d19 = max(0.0, _f(di.get("D19"), topdown_res["amounts"]["D19"]))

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
    w_r = _clamp(_f(rates.get("warranty_rate"), 0.0025), 0.0, 0.2)
    q_r = _clamp(_f(rates.get("quality_rate"), 0.0020), 0.0, 0.2)
    infl_r = _clamp(_f(rates.get("inflation"), 0.01), 0.0, 0.5)
    duty_r = _clamp(_f(rates.get("duty_rate"), 0.0), 0.0, 1.0) if region == "overseas" else 0.0
    cont_r = _clamp(_f(rates.get("contingency"), 0.01), 0.0, 0.5)
    oh_r = _clamp(_f(rates.get("overhead"), 0.0149), 0.0, 0.5)

    p_direct = d4 + d5 + d6 + d7 + d8 + d9 + d10 + d11 + d12 + d13 + d14 + d15 + d16_no_reserves + d17 + d18 + d19
    factor = (1.0 + infl_r + duty_r) * (1.0 + oh_r)
    denom = (1.0 - cont_r) - (w_r + q_r) * factor
    t_base = (p_direct * factor / denom) if denom > 1e-6 else 0.0
    warranty_cost = t_base * w_r
    quality_cost = t_base * q_r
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
        "total_hours": round(total_hours, 2),
        "total_labour_cost": round(total_labour_cost, 2),
        "warranty_cost": round(warranty_cost, 2),
        "quality_cost": round(quality_cost, 2),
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
    w_r = _clamp(_f(rates.get("warranty_rate"), 0.0025), 0.0, 0.2)
    q_r = _clamp(_f(rates.get("quality_rate"), 0.0020), 0.0, 0.2)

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
            bu_group_sum = sum(bu_cost.get(r, 0.0) for r in rows)
            target_sum = fused_amounts[cost_key]
            ratio = (target_sum / bu_group_sum) if bu_group_sum > 1e-9 else 1.0
            for r in rows:
                mp_cost[r] = bu_cost.get(r, 0.0) * ratio
                if r in job_map:
                    mp_rates[r] = bu_rate.get(r, 0.0)
                    mp_hours[r] = bu_hrs.get(r, 0.0) * ratio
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
            "hours": round(hours_map.get(cid, 0.0), 2),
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

    rates_in = payload.get("rates") or {}
    rates = {k: _f(rates_in.get(k), v) for k, v in preset["rates"].items()}
    if region == "domestic":
        rates["duty_rate"] = 0.0

    fx_in = payload.get("fx") or {}
    fx = {
        "eur_cny": max(0.01, _f(fx_in.get("eur_cny"), preset["fx"]["eur_cny"])),
        "usd_cny": max(0.01, _f(fx_in.get("usd_cny"), preset["fx"]["usd_cny"])),
    }

    # 1. 运行 Top-Down 引擎
    topdown = _compute_topdown(payload, preset, region, rates)

    # 2. 运行 Bottom-Up 引擎
    bottomup = _compute_bottomup(payload, topdown, business, region, rates)

    # 3. 成本对比与融合
    fusion_cfg = payload.get("fusion") or {}
    default_mode = fusion_cfg.get("default_mode") or payload.get("active_engine") or "topdown"
    if default_mode not in ("topdown", "bottomup"):
        default_mode = "topdown"
    row_sources_in = fusion_cfg.get("sources") or {}
    manual_in = fusion_cfg.get("manual_amounts") or {}

    fusion_sources: dict[str, str] = {}
    fused_direct: dict[str, float] = {}
    comparison_rows = []
    alert_count = 0

    for row_meta in V13_ROWS:
        k = row_meta["key"]
        if row_meta["kind"] != "direct":
            continue
        td_val = topdown["amounts"][k]
        bu_val = bottomup["amounts"][k]
        src = row_sources_in.get(k, default_mode)
        if src not in ("topdown", "bottomup", "manual"):
            src = default_mode
        fusion_sources[k] = src

        if src == "manual":
            chosen = max(0.0, _f(manual_in.get(k), td_val))
        elif src == "bottomup":
            chosen = bu_val
        else:
            chosen = td_val
        fused_direct[k] = chosen

        diff = bu_val - td_val
        denom = max(td_val, bu_val)
        diff_pct = (diff / td_val) if td_val > 1.0 else (1.0 if bu_val > 1.0 else 0.0)
        is_alert = denom > 1000.0 and abs(diff_pct) > 0.20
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
            "diff_pct": round(diff_pct * 100.0, 2),
            "alert": is_alert,
            "source": src,
            "fused": round(chosen, 2),
        })

    fused = _apply_v13_tail(fused_direct, rates, region)
    for row_meta in V13_ROWS:
        if row_meta["kind"] == "formula":
            k = row_meta["key"]
            td_val = topdown["amounts"][k]
            bu_val = bottomup["amounts"][k]
            f_val = fused["amounts"][k]
            diff = bu_val - td_val
            diff_pct = (diff / td_val) if td_val > 1.0 else 0.0
            comparison_rows.append({
                "key": k,
                "row": row_meta["row"],
                "group_cn": row_meta["group_cn"],
                "cn": row_meta["cn"],
                "en": row_meta["en"],
                "topdown": round(td_val, 2),
                "bottomup": round(bu_val, 2),
                "diff": round(diff, 2),
                "diff_pct": round(diff_pct * 100.0, 2),
                "alert": False,
                "source": "formula",
                "fused": round(f_val, 2),
            })

    # 4. 构造闭环 Manpower 明细 + 计算 FCA & Executive Summary
    mp_cost, mp_hours, mp_rates = _build_fused_manpower(
        fused["amounts"], fused["total_cost"], fusion_sources, bottomup, region, rates
    )
    commercial = _compute_fca_and_exec(fused, mp_cost, mp_hours, payload, fx)

    meta_in = payload.get("meta") or {}
    robot_qty = max(1, int(_f(meta_in.get("robot_qty"), preset["robot_qty"])))
    plc_qty = max(1, int(_f(meta_in.get("plc_qty"), preset["plc_qty"])))

    return {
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
            "rows": comparison_rows,
            "alert_count": alert_count,
            "total_diff": round(bottomup["total_cost"] - topdown["total_cost"], 2),
            "total_diff_pct": round(
                ((bottomup["total_cost"] - topdown["total_cost"]) / topdown["total_cost"] * 100.0)
                if topdown["total_cost"] > 0 else 0.0, 2
            ),
        },
        "kpi": {
            "cost_per_robot": round(fused["amounts"]["D9"] / robot_qty, 2),
            "cost_per_plc": round(sum(fused["amounts"][k] for k in ("D10", "D11", "D12")) / plc_qty, 2),
            "manpower_per_plc": round((fused["amounts"]["D11"] + fused["amounts"]["D12"]) / plc_qty, 2),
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
