"""确定版客户清单 / 核价草稿解析器：提取采购件明细、统一折算人民币未税、自动归类至 V13 科目并识别机器人/PLC 数量。"""
from __future__ import annotations

from contextlib import closing
from io import BytesIO
import math
import re
from typing import Any

import openpyxl

from ..matching import equipment

# 按品名/规格自动归类到 V13 采购科目（用户可在网页上自由改归类或勾选锚点）
_CONTROL_RE = re.compile(
    r"plc|控制柜|控制箱|电气|电控|光幕|安全门|急停|传感器|接近开关|光电|hmi|触摸屏|显示屏|"
    r"电缆|线缆|桥架|总线|profinet|阀岛|变频|伺服驱动|断路器|开关电源|监控软件|scada|"
    r"cabinet|control|electrical|cable|curtain|sensor|switch|display|panel|safety\s+plc|hmi",
    re.IGNORECASE,
)
_SPARE_RE = re.compile(r"备件|易损件|spare\s*part|wear\s*part", re.IGNORECASE)
_MFG_RE = re.compile(
    r"夹具|抓手|工装|胎膜|底座|支架|框架|停车架|料架|料车|机加|焊接抓手|转接件|"
    r"fixture|gripper|tooling|bracket|frame|jig|pedestal|riser|base\s+plate|machin",
    re.IGNORECASE,
)
_ROBOT_RE = re.compile(r"机器人|机械臂|机械手|\brobot\b|\bfanuc\b|\bkuka\b|\babb\b|\bcomau\s+nj\b", re.IGNORECASE)
_PLC_RE = re.compile(r"\bplc\b|控制柜|主控柜|control\s+cabinet", re.IGNORECASE)

_HEADER_SYNONYMS = {
    "product": ("设备描述", "设备名称", "名称", "品名", "物料描述", "产品名称", "产品", "项目名称",
                "equipment", "equipment name", "product", "product name", "cost detail description", "description", "item"),
    "spec": ("规格型号", "技术要求", "规格", "型号", "描述", "specification", "spec", "model", "scope / rating"),
    "qty": ("数量", "需求量", "台数", "qty", "qty.", "quantity", "pcs"),
    "unit_price": ("修改单价", "确认单价", "单价", "单价（元）", "未税单价", "未税单价（元）", "单价（万元）",
                   "含税单价", "建议单价", "unit price", "unit price (cny)", "unit price (eur)", "unit price (usd)", "rate (cny)", "price"),
    "total_price": ("合价", "小计", "总价", "金额", "总金额", "未税合价", "含税合价", "total", "total price", "amount", "subtotal"),
    "currency": ("币种", "货币", "currency", "curr"),
    "category": ("品类", "分类", "类别", "category", "commodity", "group"),
    "brand": ("品牌", "指定品牌", "制造商", "brand", "make", "vendor", "manufacturer"),
}


def classify_v13_bucket(text: str, category: str = "") -> str:
    combined = f"{category} {text}".strip()
    if _SPARE_RE.search(combined):
        return "D17"
    if _CONTROL_RE.search(combined):
        return "D10"
    if _MFG_RE.search(combined):
        return "D6"
    return "D4"


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        x = float(val)
        return x if math.isfinite(x) else None
    s = str(val).strip()
    if not s or s.startswith("="):
        return None
    s = re.sub(r"[¥$€,，\s]", "", s)
    try:
        x = float(s)
        return x if math.isfinite(x) else None
    except ValueError:
        return None


def _norm_header(v: Any) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v).strip()).lower()


def _detect_currency_tax_scale(header_text: str) -> tuple[str, bool, float]:
    h = header_text.lower()
    currency = "CNY"
    if "eur" in h or "欧元" in h or "€" in h:
        currency = "EUR"
    elif "usd" in h or "美元" in h or "$" in h:
        currency = "USD"
    tax_included = ("含税" in h or "含13%" in h or "incl" in h) and ("未税" not in h and "不含税" not in h and "excl" not in h)
    scale = 10000.0 if "万元" in h else 1.0
    return currency, tax_included, scale


def _finalize_items(items: list[dict[str, Any]], source_name: str, eur_cny: float = 7.694, usd_cny: float = 7.20,
                    vat_rate: float = 0.13) -> dict[str, Any]:
    buckets = {"D4": 0.0, "D5": 0.0, "D6": 0.0, "D10": 0.0, "D14": 0.0, "D17": 0.0}
    robot_qty = 0
    plc_qty = 0
    priced_count = 0
    total_cny = 0.0
    currency_notes = set()

    for it in items:
        cur = (it.get("currency") or "CNY").upper()
        if cur not in ("CNY", "EUR", "USD"):
            cur = "CNY"
        fx = 1.0 if cur == "CNY" else (eur_cny if cur == "EUR" else usd_cny)
        tax_inc = bool(it.get("tax_included", False))
        qty = float(it.get("qty") or 1.0)
        up = it.get("unit_price")
        tp = it.get("total_price")

        if up is not None and up >= 0:
            raw_total = up * qty
            priced_count += 1
        elif tp is not None and tp >= 0:
            raw_total = tp
            up = tp / qty if qty > 0 else tp
            priced_count += 1
        else:
            raw_total = 0.0

        cny_total = raw_total * fx
        if tax_inc and vat_rate > 0:
            cny_total = cny_total / (1.0 + vat_rate)
        cny_unit = cny_total / qty if qty > 0 else 0.0

        it["currency"] = cur
        it["unit_price_cny"] = round(cny_unit, 2)
        it["subtotal_cny"] = round(cny_total, 2)
        bucket = it.get("bucket") or classify_v13_bucket(f"{it.get('product', '')} {it.get('spec', '')}", it.get("category", ""))
        if bucket not in buckets:
            bucket = "D4"
        it["bucket"] = bucket
        buckets[bucket] += cny_total
        total_cny += cny_total
        if cur != "CNY" or tax_inc:
            currency_notes.add(f"{cur}{'(含税已除1.13)' if tax_inc else ''}")

        label_text = f"{it.get('product', '')} {it.get('spec', '')} {it.get('category', '')}"
        if _ROBOT_RE.search(label_text) and not re.search(r"控制柜|底座|抓手|电缆|管线|第七轴|七轴|controller|base|gripper|cable", label_text, re.IGNORECASE):
            robot_qty += int(round(qty))
        if _PLC_RE.search(label_text):
            plc_qty += int(round(qty))

    buckets = {k: round(v, 2) for k, v in buckets.items()}
    # 自动将草稿中实际有金额的所有采购/制造/备件科目纳入默认锚点，确保「草稿总数 = 带入锚点总额」一目了然
    recommended_anchors = [k for k in ("D4", "D5", "D10", "D6", "D17") if buckets.get(k, 0) > 0]
    if not recommended_anchors:
        recommended_anchors = ["D4", "D10"]
    anchor_total = round(sum(buckets[k] for k in recommended_anchors), 2)

    return {
        "source_name": source_name,
        "item_count": len(items),
        "priced_count": priced_count,
        "total_cny": round(total_cny, 2),
        "anchor_total": anchor_total if anchor_total > 0 else round(total_cny, 2),
        "recommended_anchor_rows": recommended_anchors,
        "buckets": buckets,
        "detected_robot_qty": max(1, robot_qty) if robot_qty > 0 else None,
        "detected_plc_qty": max(1, plc_qty) if plc_qty > 0 else None,
        "conversion_notes": sorted(currency_notes),
        "items": items[:500],
    }


def parse_confirmed_workbook(raw: bytes, filename: str = "客户清单.xlsx", *,
                             eur_cny: float = 7.694, usd_cny: float = 7.20, vat_rate: float = 0.13) -> dict[str, Any]:
    """解析任意已确认单价的客户清单或核价草稿（.xlsx / .xlsm）。"""
    items: list[dict[str, Any]] = []
    with closing(openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=True)) as wb:
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            rows_preview = []
            for r_idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                rows_preview.append((r_idx, row))
                if r_idx >= 35:
                    break
            header_idx = None
            col_map: dict[str, int] = {}
            price_hdr = ""
            # 优先识别「修改单价」（核价草稿人工确认列）
            for r_idx, row in rows_preview:
                found: dict[str, int] = {}
                price_candidates: list[tuple[int, int, str]] = []
                for c_idx, cell in enumerate(row):
                    h = _norm_header(cell)
                    if not h:
                        continue
                    for field, syns in _HEADER_SYNONYMS.items():
                        if field == "unit_price":
                            if any(h == s or (len(s) >= 2 and s in h) for s in syns):
                                prio = 0 if "修改单价" in h else (1 if "确认单价" in h else (2 if "单价" in h or "unit price" in h or "rate" in h else 3))
                                price_candidates.append((prio, c_idx, str(cell)))
                        elif field not in found and any(h == s or (len(s) >= 3 and s in h) for s in syns):
                            found[field] = c_idx
                if price_candidates:
                    price_candidates.sort(key=lambda x: x[0])
                    found["unit_price"] = price_candidates[0][1]
                    price_hdr = price_candidates[0][2]
                if "product" in found and ("unit_price" in found or "total_price" in found):
                    header_idx = r_idx
                    col_map = found
                    break
            if header_idx is None:
                continue

            default_cur, default_tax, scale = _detect_currency_tax_scale(price_hdr)
            # 也检查首行是否标了「含13%」
            first_row_txt = " ".join(str(x) for x in (rows_preview[0][1] if rows_preview else ()) if x)
            if "含13%" in first_row_txt or "含税" in first_row_txt:
                default_tax = True

            for r_idx, row in enumerate(ws.iter_rows(min_row=header_idx + 1, values_only=True), header_idx + 1):
                prod_raw = row[col_map["product"]] if col_map["product"] < len(row) else None
                prod = str(prod_raw).strip() if prod_raw is not None else ""
                if not prod:
                    continue
                low = prod.lower()
                if low in ("(blank)", "x", "total", "subtotal", "合计", "总计", "小计") or low.startswith(("合计", "总计", "项目总成本", "项目未税报价", "whole project")):
                    continue

                qty = 1.0
                if "qty" in col_map and col_map["qty"] < len(row):
                    q = _to_float(row[col_map["qty"]])
                    if q is not None and q > 0:
                        qty = q
                up = None
                if "unit_price" in col_map and col_map["unit_price"] < len(row):
                    v = _to_float(row[col_map["unit_price"]])
                    if v is not None and v >= 0:
                        up = v * scale
                tp = None
                if "total_price" in col_map and col_map["total_price"] < len(row):
                    v = _to_float(row[col_map["total_price"]])
                    if v is not None and v >= 0:
                        tp = v * scale
                if up is None and tp is None:
                    continue

                cur = default_cur
                if "currency" in col_map and col_map["currency"] < len(row) and row[col_map["currency"]]:
                    c_str = str(row[col_map["currency"]]).strip().upper()
                    if c_str in ("CNY", "RMB", "元"):
                        cur = "CNY"
                    elif c_str in ("EUR", "€", "欧元"):
                        cur = "EUR"
                    elif c_str in ("USD", "$", "美元"):
                        cur = "USD"
                spec = str(row[col_map["spec"]]).strip() if ("spec" in col_map and col_map["spec"] < len(row) and row[col_map["spec"]]) else ""
                cat = str(row[col_map["category"]]).strip() if ("category" in col_map and col_map["category"] < len(row) and row[col_map["category"]]) else ""
                brand = str(row[col_map["brand"]]).strip() if ("brand" in col_map and col_map["brand"] < len(row) and row[col_map["brand"]]) else ""

                items.append({
                    "sheet": ws.title,
                    "row": r_idx,
                    "product": prod,
                    "spec": spec,
                    "brand": brand,
                    "category": cat,
                    "qty": qty,
                    "unit_price": up,
                    "total_price": tp,
                    "currency": cur,
                    "tax_included": default_tax,
                    "bucket": classify_v13_bucket(f"{prod} {spec}", cat),
                })

    if not items:
        raise ValueError("未在文件中识别到带有效单价或金额的设备行，请先确认清单已填写价格")
    return _finalize_items(items, filename, eur_cny=eur_cny, usd_cny=usd_cny, vat_rate=vat_rate)


def extract_from_batch(lines, matches, source_name: str = "当前匹配清单", *,
                       eur_cny: float = 7.694, usd_cny: float = 7.20, vat_rate: float = 0.13) -> dict[str, Any]:
    """直接从服务器内存中的匹配批次（正式版或路演版）汇总采购锚点。"""
    items: list[dict[str, Any]] = []
    for ln, m in zip(lines, matches):
        price = m.suggested_price
        cur = m.currency or "CNY"
        if price is None and getattr(m, "currency_prices", None):
            for gp in m.currency_prices:
                if gp.suggested_price is not None:
                    price = gp.suggested_price
                    cur = gp.currency or "CNY"
                    break
        qty = float(getattr(ln, "qty", None) or 1.0)
        if qty <= 0:
            qty = 1.0
        prod = str(getattr(ln, "product", "") or getattr(ln, "spec", "") or "").strip()
        spec = str(getattr(ln, "spec", "") or "").strip()
        cat = str(getattr(ln, "category", "") or "").strip()
        brand = str(getattr(ln, "brand", "") or "").strip()
        tax_inc = bool(getattr(ln, "tax_included", False))
        items.append({
            "sheet": str(getattr(ln, "sheet", "") or ""),
            "row": int(getattr(ln, "row_index", 0) or 0),
            "product": prod,
            "spec": spec,
            "brand": brand,
            "category": cat,
            "qty": qty,
            "unit_price": float(price) if price is not None else None,
            "total_price": None,
            "currency": cur,
            "tax_included": tax_inc,
            "bucket": classify_v13_bucket(f"{prod} {spec}", cat),
        })
    return _finalize_items(items, source_name, eur_cny=eur_cny, usd_cny=usd_cny, vat_rate=vat_rate)
