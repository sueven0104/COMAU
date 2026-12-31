"""清单与草稿解析。已定价明细折算人民币未税，设备及工位数量独立于价格提取。"""
from __future__ import annotations

import math
import re
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from itertools import islice
from typing import Any

import openpyxl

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

# 仅用明确的设备名称辨识整机。规格、品牌或大类中出现 ABB、机器人等字样不足以证明是整机。
_EQUIPMENT = {
    "fixture": re.compile(r"夹具|胎具|(?:焊接|定位|装配)工装|\b(?:fixtures?|jigs?)\b"),
    "plc": re.compile(r"(?<![a-z])plcs?(?![a-z])|可编程(?:逻辑)?控制器|\bprogrammable logic controller\b"),
    "robot": re.compile(r"机器人|机械臂|机械手|\b(?:robots?|cobots?|(?:industrial|robotic) arms?)\b"),
}
_PART_OR_SERVICE = re.compile(
    r"底座|底板|基座|支架|支座|立柱|框架|夹紧|气缸|油缸|定位销|定位块|零件|部件|配件|附件|备件|易损|"
    r"管线|线束|线缆|电缆|电源|模块|端子|传感器|接头|接口|通讯|通信|驱动|抓手|焊枪|焊钳|换枪|七轴|第7轴|"
    r"示教|维保|维修|软件|授权|培训|服务|编程|设计|调试|安装|仿真|工时|改造|"
    r"\b(?:bases?|baseplates?|plates?|risers?|pedestals?|stands?|brackets?|frames?|clamps?|cylinders?|"
    r"pins?|parts?|spares?|accessor(?:y|ies)|cables?|tracks?|rails?|modules?|sensors?|grippers?|guns?|dress(?:ing)?|"
    r"pendants?|software|licen[cs]es?|programs?|programming|training|services?|maintenance|power supply|"
    r"design|installation|simulation|commissioning)\b|7(?:th)?[- ]axis"
)
_ROBOT_PART = re.compile(r"控制柜|控制箱|控制器|\b(?:controllers?|cabinets?|panels?)\b")
_SUMMARY_ROW = re.compile(r"合计|总计|小计|项目总成本|项目未税报价|whole project|\b(?:grand\s*|sub\s*)?total\b", re.I)
_SCOPE_HEADERS = {
    "line": {"线体", "线体编号", "线体号", "产线", "产线号", "产线编号", "line", "lineid", "lineno", "linename"},
    "station": {"工位", "工位号", "工位名称", "工位编号", "工位编码", "工位id",
                "station", "stationid", "stationno", "stationnumber", "stationname", "stationcode", "workstation"},
    "station_qty": {"工位数", "工位总数", "工位数量", "stationqty", "stationcount", "stationquantity",
                    "noofstations", "numberofstations"},
}

_HEADER_SYNONYMS = {
    "product": ("设备描述", "设备名称", "名称", "品名", "物料描述", "产品名称", "产品", "项目名称",
                "equipment", "equipment name", "product", "product name", "cost detail description", "description", "item"),
    "spec": ("规格型号", "技术要求", "规格", "型号", "描述", "specification", "spec", "model", "scope / rating",
             "description", "descripton"),
    "qty": ("数量", "需求量", "台数", "qty", "qty.", "quantity", "pcs"),
    "unit": ("单位", "计量单位", "unit", "unit of measure", "uom"),
    "currency": ("币种", "货币", "currency", "curr"),
    "basis": ("价格口径",),
    "source_row": ("行号",),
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
    s = re.sub(r"[￥¥$€,，\s]", "", s)
    try:
        x = float(s)
        return x if math.isfinite(x) else None
    except ValueError:
        return None


def _norm_header(v: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(v or "")).strip()).lower()


def _scope_key(value):
    return re.sub(r"[\s._#-]", "", _norm_header(value))


def _scope_fields(row):
    # 不能把普通的“编号”、Station Qty 或工位编号中的数字当成工位总数。
    fields = {}
    for col, header in enumerate(row):
        name = _scope_key(header)
        for key, labels in _SCOPE_HEADERS.items():
            if name in labels and (key not in fields or name.endswith(("id", "no", "code", "号", "编码"))):
                fields[key] = col
    return fields


def _identifier(value):
    code = _norm_header(value)
    return "" if code in ("-", "/", "—", "n/a", "na", "tbd", "待定", "通用", "公共", "unknown") else code


def _engineering_counts(items):
    """每个原始采购行只计一次。工位按产线及工位号去重，无产线时按工作表区分。"""
    counts = dict.fromkeys(_EQUIPMENT, 0)
    station_ids, station_totals = {}, {}
    seen = set()
    for item in items:
        product = _norm_header(item["product"])
        qty = item["qty"]
        if _SUMMARY_ROW.search(product) or (qty is not None and (qty <= 0 or not qty.is_integer())):
            continue
        scope = _identifier(item.get("line")) or item["sheet"]
        explicit = _to_float(item.get("station_qty"))
        if _scope_key(product) in _SCOPE_HEADERS["station_qty"]:
            explicit = qty
        if explicit and explicit > 0 and explicit.is_integer():
            station_totals.setdefault(scope, set()).add(int(explicit))
        if not qty:
            continue
        station = _identifier(item.get("station"))
        if station:
            station_ids.setdefault(scope, set()).add(station)
        source = item["sheet"], item.get("source_row", item["row"])
        if source in seen:
            continue
        seen.add(source)
        unit = _norm_header(item.get("unit"))
        if unit and unit not in ("个", "套", "台", "件", "组", "台套", "set", "sets", "ea", "each",
                                 "pc", "pcs", "nr", "unit", "units"):
            continue
        # “机器人本体（含底座）”仍是一台整机；“机器人底座（含支架）”则是配件。
        main = re.split(r"\(\s*(?:含|包含|including|with\b)", product, maxsplit=1)[0]
        if _PART_OR_SERVICE.search(main) or _SPARE_RE.search(item["category"]):
            continue
        for kind, pattern in _EQUIPMENT.items():
            if pattern.search(main) and not (kind == "robot" and _ROBOT_PART.search(main)):
                counts[kind] += int(qty)
                break

    # 同一产线的总数在每行重复时只取一次。若存在冲突就交给使用者确认。
    stations = 0
    for scope in station_ids.keys() | station_totals.keys():
        ids = len(station_ids.get(scope, ()))
        reported = station_totals.get(scope, set())
        if len(reported) > 1 or (reported and min(reported) < ids):
            stations = 0
            break
        stations += next(iter(reported), ids)
    counts["station"] = stations
    return {f"detected_{key}_qty": value or None for key, value in counts.items()}


# 合价必须先于 price 判定。修改列与确认列有最终决定权，人工清空后不能再取建议值。
_TOTAL = re.compile(r"合价|小计|总价|金额|合计|\b(?:sub\s*total|total|amount|extended cost)\b")
_UNIT = re.compile(r"单价|建议价|\b(?:unit\s*price|price)\b|^rate\s*\(")
_EXCL_TAX = re.compile(r"未税|不含\s*(?:\d+(?:\.\d+)?\s*%|(?:增值)?税)|除税|\b(?:excl\w*|without|net|w/o)\b")
_INCL_TAX = re.compile(r"含(?:增值)?税|含\s*\d+(?:\.\d+)?\s*%|\b(?:incl\w*|gross)\b")
_MONEY = {"CNY": "CNY", "RMB": "CNY", "人民币": "CNY", "￥": "CNY", "¥": "CNY",
          "USD": "USD", "$": "USD", "美元": "USD", "EUR": "EUR", "欧元": "EUR", "€": "EUR"}
_CURRENCY = re.compile(r"(?<![A-Z])(?:CNY|RMB|USD|EUR|JPY|GBP|CAD|HKD|AUD|KRW|CHF|INR|MXN|SGD|THB|BRL)(?![A-Z])"
                       r"|人民币|美元|欧元|日元|英镑|港币|港元|韩元|澳元|加元|[￥¥$€£₹]", re.I)


def _tax_rate(text: str, default: float) -> float | None:
    if _EXCL_TAX.search(text):
        return 0.0
    if not _INCL_TAX.search(text):
        return None
    percent = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    return float(percent[1]) / 100 if percent else default


def _currency(text: str) -> str | None:
    symbols = {_MONEY.get(c.upper(), c.upper()) for c in _CURRENCY.findall(text)}
    if len(symbols) > 1:
        return "币种冲突"
    return next(iter(symbols), None)


@dataclass(frozen=True)
class _Column:
    index: int
    label: str
    total: bool
    group: str = ""


def _header(row):
    """按列名匹配，精确优先。编号修改单价、币种和价格口径按相同编号配对。"""
    labels = [_norm_header(cell) for cell in row]
    fields = {}
    for field, synonyms in _HEADER_SYNONYMS.items():
        candidates = [(h != s, rank, i) for i, h in enumerate(labels) for rank, s in enumerate(synonyms)
                      if h == s or (field != "unit" and len(s) >= 3 and h.startswith(s + " ")) or h.startswith(s + "(")]
        if candidates:
            fields[field] = min(candidates)[2]
    if fields.get("product") == fields.get("spec"):
        fields.pop("spec", None)
    columns = []
    for i, h in enumerate(labels):
        numbered = re.fullmatch(r"(修改单价|币种|价格口径)\s*(\d+)", h)
        group = ""
        if numbered:
            group = numbered[2]
            if numbered[1] != "修改单价":
                key = "currency" if numbered[1] == "币种" else "basis"
                fields[key + group] = i
                continue
        if h == "修改单价" and labels[i + 1:i + 2] == ["币种"]:
            # 原工作表也可能含有“币种”列，草稿金额以追加的配对列为准。
            fields["currency"] = i + 1
        if re.search(r"区间|价差|差异|price (?:range|variance|difference)|total (?:qty|quantity|hours)", h):
            continue
        if _TOTAL.search(h):
            columns.append(_Column(i, h, True))
        elif _UNIT.search(h):
            columns.append(_Column(i, h, False, group))
    return fields, columns


def _cell(row, idx):
    return row[idx] if idx is not None and idx < len(row) else None


def _choose_price(row, columns, qty, vat_rate):
    for name in ("修改单价", "确认单价"):
        confirmed = [c for c in columns if name in c.label]
        if confirmed:
            columns = confirmed
            break
    available = [c for c in columns if _cell(row, c.index) not in (None, "")]
    if not available:
        return None, "没有有效价格或公式未重算"
    # 有数量时以单价为准，缺数量时只认合价。同级别优先明确未税的列。
    def rank(c):
        return (c.total != (qty is None), "建议" in c.label, _tax_rate(c.label, vat_rate) != 0)
    best = min(map(rank, available))
    chosen = [c for c in available if rank(c) == best]
    if len(chosen) != 1:
        return None, "存在多组价格，请确认币种、单位和税别后仅保留一组"
    return chosen[0], None


def _read_amount(row, fields, columns, item, title, vat_rate):
    col, error = _choose_price(row, columns, item["qty"], vat_rate)
    if error:
        return error
    raw = row[col.index]
    price = _to_float(raw)
    if price is None or price < 0:
        return "价格无效或为负数"
    amount = price * (10000 if "万元" in col.label else 1)
    item["total_price" if col.total else "unit_price"] = amount

    # 草稿修改单价始终按原币种的元计，不能继承隐藏原表中万元列的倍率。
    cur_field = fields.get("currency" + col.group, fields.get("currency"))
    cur_value = str(_cell(row, cur_field) or "").strip().upper()
    cur = _MONEY.get(cur_value, "CNY" if cur_value == "元" else cur_value)
    label_cur = _currency(col.label)
    if not label_cur:
        code = re.search(r"\(([a-z]{3})\)", col.label)
        if code and code[1] != "vat":
            label_cur = code[1].upper()
    value_cur = _currency(str(raw))
    if len({c for c in (cur, label_cur, value_cur) if c}) > 1:
        return "价格列与金额或币种列的币种冲突"
    item["currency"] = (cur or label_cur or value_cur or _currency(title)
                        or (None if cur_field is not None else "CNY"))

    basis_field = fields.get("basis" + col.group, fields.get("basis"))
    basis = _norm_header(_cell(row, basis_field))
    rate = _tax_rate(basis, vat_rate)
    if basis_field is not None and rate is None:
        return "税别未确认"
    if rate is None:
        rate = _tax_rate(col.label, vat_rate)
    if rate is None and "修改单价" in col.label:
        # 设备原表的列名可明确覆盖标题，如标题含13%但单价列写明未税。
        if any(c.label == "建议单价" for c in columns):
            vat_rate = 0.13
        originals = [c for c in columns if not c.total and not re.search("修改|建议|确认", c.label)]
        if len(originals) == 1:
            rate = _tax_rate(originals[0].label, vat_rate)
    if rate is None:
        rate = _tax_rate(title, vat_rate) or 0.0
    item["tax_rate"] = rate
    return None


def _finalize_items(items: list[dict[str, Any]], source_name: str, eur_cny: float, usd_cny: float,
                    vat_rate: float) -> dict[str, Any]:
    if not all(math.isfinite(fx) and fx > 0 for fx in (eur_cny, usd_cny)):
        raise ValueError("欧元和美元汇率必须为正数")
    if not math.isfinite(vat_rate) or not 0 <= vat_rate <= 0.5:
        raise ValueError("增值税率必须在 0% 到 50% 之间")
    # 先逐行四舍五入，再按分汇总，改归类时前端明细与后端初始总额一致。
    bucket_cents = dict.fromkeys(("D4", "D5", "D6", "D10", "D14", "D17"), 0)
    fx_rates = {"CNY": 1, "EUR": eur_cny, "USD": usd_cny}
    priced_count = 0
    currency_notes = set()
    warnings = []
    for it in items:
        label = f"{it['product']} {it['spec']}"
        it["bucket"] = classify_v13_bucket(label, it["category"])
        qty, up, tp = it["qty"], it["unit_price"], it["total_price"]
        cur, rate = it.get("currency"), it.get("tax_rate")
        it["tax_included"] = bool(rate) if rate is not None else None
        it["unit_price_cny"] = it["subtotal_cny"] = None
        reason = it.get("warning")
        if not reason:
            if qty is not None and qty <= 0:
                reason = "数量为零或负数"
            elif up is None and tp is None:
                reason = "无确认价格"
            elif tp is None and qty is None:
                reason = "仅有单价，缺少有效数量"
            elif cur not in fx_rates:
                reason = f"币种未确认或暂不支持（{cur or '空白'}）"
            elif rate is None or not 0 <= rate <= 0.5:
                reason = "税别未确认或税率超出范围"
            elif any(v is not None and (v < 0 or not math.isfinite(v)) for v in (up, tp)):
                reason = "价格无效或为负数"
        if reason:
            it["warning"] = reason
            warnings.append(f"{it['sheet']} 第 {it['row']} 行：{reason}，未计入")
            continue
        raw_total = Decimal(str(tp)) if tp is not None else Decimal(str(up)) * Decimal(str(qty))
        total = raw_total * Decimal(str(fx_rates[cur])) / (1 + Decimal(str(rate)))
        cents = int((100 * total).to_integral_value(rounding=ROUND_HALF_UP))
        it["subtotal_cny"] = cents / 100
        if qty:
            it["unit_price_cny"] = float((total / Decimal(str(qty))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        bucket_cents[it["bucket"]] += cents
        priced_count += 1
        if cur != "CNY" or rate:
            note = cur if cur == "CNY" else f"{cur} × {fx_rates[cur]:g}"
            currency_notes.add(note + (f"（含税已除以 {1 + rate:g}）" if rate else ""))

    # 这些仅为有定价的科目，无法从行数推断整个科目是否报齐。
    recommended = [k for k, value in bucket_cents.items() if value > 0]
    total = sum(bucket_cents.values()) / 100
    return {
        "source_name": source_name,
        "item_count": len(items),
        "priced_count": priced_count,
        "total_cny": total,
        "anchor_total": total,
        "recommended_anchor_rows": recommended,
        "buckets": {k: cents / 100 for k, cents in bucket_cents.items()},
        **_engineering_counts(items),
        "conversion_notes": sorted(currency_notes),
        "warnings": warnings,
        "items": items,
    }


def parse_confirmed_workbook(raw: bytes, filename: str = "客户清单.xlsx", *,
                             eur_cny: float = 7.694, usd_cny: float = 7.20, vat_rate: float = 0.13) -> dict[str, Any]:
    """识别清单及核价草稿。无定价的采购行保留工程量，仅有确认价格的行参与金额汇总。"""
    items = []
    with closing(openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=True)) as wb:
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            rows = enumerate(ws.iter_rows(values_only=True), 1)
            preamble = []
            for _, row in islice(rows, 35):
                fields, columns = _header(row)
                if "product" in fields and (columns or "qty" in fields):
                    fields.update(_scope_fields(row))
                    break
                preamble.extend(_norm_header(v) for v in row if v)
            else:
                continue
            title = " ".join(preamble)
            original_rows = {}
            for n, row in rows:
                def value(field):
                    return _cell(row, fields.get(field))

                prod = str(value("product") or value("spec") or "").strip()
                if not prod or prod.lower() in ("(blank)", "x") or _SUMMARY_ROW.search(prod):
                    continue
                qty_raw = value("qty")
                item = dict(sheet=ws.title, row=n, product=prod, qty=_to_float(qty_raw),
                            unit_price=None, total_price=None, currency=None, tax_rate=None)
                for field in ("spec", "brand", "category", "unit", "station", "line", "station_qty"):
                    item[field] = str(value(field) or "").strip()
                if item["qty"] is None and qty_raw not in (None, ""):
                    item["warning"] = "数量无效"
                else:
                    item["warning"] = _read_amount(row, fields, columns, item, title, vat_rate)

                # 普通报价建议草稿将同一原行的多个候选拆成多行，不能将它们当成多件采购。
                source_row = value("source_row")
                if source_row and any(c.label == "建议价" for c in columns):
                    item["source_row"] = str(source_row).strip()
                    if item["unit_price"] is not None:
                        first = original_rows.setdefault(item["source_row"], item)
                        if first is not item:
                            first["warning"] = item["warning"] = "同一行有多个候选，请只保留一项"
                items.append(item)
    if not items:
        raise ValueError("未在文件中识别到设备及数量、单价或合价列，请检查清单")
    return _finalize_items(items, filename, eur_cny, usd_cny, vat_rate)


def _sheet_key(line):
    return (getattr(line, "source_part", "") or "").lstrip("/") or getattr(line, "sheet", "")


def _batch_scope(source, lines):
    """找回匹配批次未保留的产线和工位列，不从原表带入价格。"""
    buckets = {}
    for line in lines:
        part = _sheet_key(line)
        if part:
            buckets.setdefault(part, (getattr(line, "source_header", 0), set()))[1].add(line.row_index)
    if not buckets:
        return {}
    result = {}
    with closing(openpyxl.load_workbook(BytesIO(source), read_only=True, data_only=True)) as wb:
        for ws in wb.worksheets:
            part = ws._worksheet_path.lstrip("/")
            if part not in buckets:
                part = ws.title
            if part not in buckets:
                continue
            header, indices = buckets[part]
            if not header:
                # 路演 RFQ 的 FormLine 仅保留工作表名和原始行号。
                header = next((i for i, r in enumerate(ws.iter_rows(max_row=min(indices)-1, values_only=True), 1)
                               if _scope_fields(r) and "product" in _header(r)[0]), None)
                if not header:
                    continue
            rows = ws.iter_rows(min_row=header, max_row=max(indices), values_only=True)
            fields = _scope_fields(next(rows, ()))
            if not fields:
                continue
            for n, row in enumerate(rows, header + 1):
                if n in indices:
                    result[part, n] = {k: str(_cell(row, i) or "").strip() for k, i in fields.items()}
    return result


def extract_from_batch(lines, matches, source_name: str = "当前匹配清单", *,
                       eur_cny: float = 7.694, usd_cny: float = 7.20, vat_rate: float = 0.13,
                       round_prices: bool | None = None, source: bytes | None = None) -> dict[str, Any]:
    """仅带入币种、税别和单价唯一的结果，无价或待确认项保留在明细中。"""
    items = []
    if source:
        lines = list(lines)
    scope = _batch_scope(source, lines) if source else {}
    for ln, m in zip(lines, matches, strict=True):
        qty = _to_float(ln.qty)
        price = _to_float(m.suggested_price)
        groups = getattr(m, "currency_prices", None) or []
        cur = (m.currency or getattr(ln, "currency", None) or "").strip().upper()
        spec = (ln.spec or "").strip()
        item = dict(sheet=getattr(ln, "sheet", "") or "清单", row=ln.row_index,
                    product=(ln.product or spec).strip(), spec=spec, qty=qty,
                    category=ln.category or "", brand=ln.brand or "", unit=getattr(ln, "unit", "") or "",
                    currency=_MONEY.get(cur, cur),
                    unit_price=None, total_price=None, tax_rate=None)
        for k in _SCOPE_HEADERS:
            item[k] = str(getattr(ln, k, "") or "").strip()
        item.update(scope.get((_sheet_key(ln), ln.row_index), {}))
        if len(groups) > 1:
            item["warning"] = "有多组候选，请先确认币种、单位和税别"
        elif price is not None and price >= 0:
            # 原格式草稿写整数价格，普通建议草稿和路演 RFQ 则保留报价原精度。
            rounded = round_prices if round_prices is not None else bool(getattr(ln, "source_part", None))
            item["unit_price"] = round(price) if rounded else price
            tax = getattr(ln, "tax", getattr(ln, "tax_included", getattr(m, "tax_included", None)))
            if hasattr(ln, "price_cell"):
                tax = 0
            if tax in (0, 1):
                item["tax_rate"] = 0.13 if tax else 0.0
        items.append(item)
    return _finalize_items(items, source_name, eur_cny, usd_cny, vat_rate)
