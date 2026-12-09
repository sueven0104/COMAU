"""抽取结果归一化：数字/状态/供应商清洗，字段校验与小计交叉核对。"""
import re

SEED_CATEGORIES = [
    "7-Axis", "AGV", "Air Chuck", "APC Conveyor", "Arc Welding", "Deburring",
    "Dressing 管线包", "EMS", "Exhaust 除尘", "Hemming 滚边", "Hoist 吊具", "Laser 激光",
    "Marking 打码", "NC Locator", "PE Stamp", "Robot 机器人", "Roller bed 滚床",
    "Room 房体", "Sealing 涂胶", "Tip Dresser 修磨器", "Tool Changer 换枪盘",
    "Vision 视觉", "Welding Gun 焊枪",
    # 2026-11-15 扩充：原"其他"高频物项的细分品类
    "Tooling 工具刀具", "Tightening 拧紧工具", "Cable 线缆", "RIP/HIP 单元",
    "Shuttle/Turntable 转台", "Gauge 检具", "Spare Parts 备件维保",
    "Commercial 商务费用",
    # 2026-11-15 补充：零点定位系统（锁紧单元/法兰/拉钉/快换模块/夹紧系统），
    # 注意与 NC Locator（数控定位器）区分
    "Zero-point 零点定位",
]

# 2026-11-15 全量审计经用户确认的语义品类别名（归一脚本与入库管道共用）。
# 注意 SIC(华普)≠西刻 等已核实不合并，勿加入。
# Dressing 实为管线包：2026-11-16 经用户确认改名 Dressing 管线包（仅加中文名，
# 仍独立品类，不并入修磨器/线缆；纯英文名曾导致意图解析把"管线包"误映射到 Cable 线缆）
CATEGORY_ALIASES = {
    "Dressing": "Dressing 管线包",
    "HIP RIP": "RIP/HIP 单元",
    "Roller bed_Roller bed": "Roller bed 滚床",
    "Gun": "Welding Gun 焊枪",
    "APC": "APC Conveyor",
    "Shuttle": "Shuttle/Turntable 转台",
    "Turntable": "Shuttle/Turntable 转台",
    "0 point system": "Zero-point 零点定位",
    "MFG_检具": "Gauge 检具",
    "Bolting": "Tightening 拧紧工具",
    "FDS 摩擦线": "FDS 自流钻",
    "Tool": "Tooling 工具刀具",
    "Other": "其他",
}

# 2026-11-15 全量审计经用户确认的供应商语义别名（中英文同名/简称/笔误，品牌样例已核实）
SUPPLIER_ALIASES = {
    "柯马": "Comau", "上海柯马": "Comau",
    "上海发那科": "Fanuc",
    "伏能士智能设备（上海）有限公司": "Fronius",
    "上海固都自动化工程有限公司": "Gudel",
    "上海鲁兹贸易有限公司": "Lutz",
    "西克": "Sick",
    "江苏冠宇": "江苏冠宇机械设备制造有限公司",
    "沃恩斯": "上海沃恩斯自动化技术有限公司",
    "武汉新耐视智能科技有限责任公司": "新耐视",
    "武汉东尤科": "武汉东尤",
    "上海凯钉": "凯钉",
    "杭州海茨": "海茨",
    "河南豫信": "豫信",
    "七所": "天津七所",
    "康诗特": "常州康诗特",
    "Siasun 新松": "SIASUN",
    "IPG Photonics": "IPG",
    "万物集志": "万物集",
    "普格斯": "合肥普格思",
    "During": "Duering",
    "博士": "博世",
}

def category_key(s: str) -> str:
    """品类归一键：小写、去空白/中文/连字符。'7 axis'/'7-Axis' → 同键。"""
    return re.sub(r"[\s\u4e00-\u9fff\-]+", "", s).lower()

SEED_CATEGORY_MAP = {category_key(c): c for c in SEED_CATEGORIES}
_CATEGORY_ALIASES_LOWER = {k.lower(): v for k, v in CATEGORY_ALIASES.items()}

def normalize_category(name):
    """品类归一：语义别名 → 种子规则键；无匹配原样返回（strip 后）。"""
    if not name:
        return None
    s = str(name).strip()
    if not s:
        return None
    if s in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[s]
    if s.lower() in _CATEGORY_ALIASES_LOWER:
        return _CATEGORY_ALIASES_LOWER[s.lower()]
    return SEED_CATEGORY_MAP.get(category_key(s), s)

PRICE_STATUS_MAP = [
    ("成交", "成交价"), ("本次报价", "本次报价"), ("历史报价", "历史报价"),
    ("历史", "历史报价"), ("预估", "预估价"), ("报价", "本次报价"),
]

def normalize_price_status(raw):
    if not raw:
        return "未标注"
    s = str(raw)
    for key, val in PRICE_STATUS_MAP:
        if key in s:
            return val
    return "未标注"

def clean_number(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("，", "")
    s = re.sub(r"[￥¥$]|元|RMB", "", s).strip()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group()) if m else None

def normalize_supplier(name, known_suppliers):
    if not name:
        return None
    strip = lambda s: re.sub(r"[（(].*?[)）]|\s+", "", str(s))
    n = strip(name)
    if not n:
        return str(name).strip()
    for k in known_suppliers:
        k2 = strip(k)
        if k2 and (n in k2 or k2 in n):
            return k
    return str(name).strip()

def _clean_tax(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    s = str(v)
    if s.lower() in ("true", "1", "含税", "含税价", "13%", "是"):
        return True
    if s.lower() in ("false", "0", "未税", "不含税", "否"):
        return False
    return None

def validate_item(item: dict):
    """清洗单条抽取记录；返回 (clean_item, warnings)。

    有多少字段保留多少：缺字段置空即入库，不打复核标记；
    warnings 仅描述数据质量供参考。
    """
    warnings = []
    price = clean_number(item.get("unit_price"))
    qty = clean_number(item.get("qty"))
    source_amount = clean_number(item.get("source_amount"))
    basis = clean_number(item.get("price_basis_qty"))
    source_currency = str(item.get("source_currency") or "").strip().upper() or None
    if price is None and source_amount is not None and basis is not None and basis > 0:
        price = source_amount / basis
    currency = ((str(item["currency"]).strip().upper() or None)
                if item.get("currency") else None)
    currency = currency or source_currency
    tax = _clean_tax(item.get("tax_included"))
    status = normalize_price_status(item.get("price_status"))
    if price is not None:
        if currency is None:
            warnings.append("缺少币种")
        if tax is None:
            warnings.append("未识别含税/未税")
    if not (item.get("product_name") or item.get("spec")):
        warnings.append("缺设备名与规格")
    clean = {
        "item_project": ((str(item["project"]).strip() or None)
                         if item.get("project") else None),
        "supplier": item.get("supplier"), "category": item.get("category"),
        "product_name": item.get("product_name"), "spec": item.get("spec"),
        "brand": item.get("brand"), "model": item.get("model"),
        "qty": qty, "unit": item.get("unit"),
        "unit_price": price, "currency": currency, "tax_included": tax,
        "source_amount": source_amount, "source_currency": source_currency,
        "price_basis_qty": basis, "price_status": status, "quote_date": item.get("quote_date"),
        "terms": item.get("terms"), "source_location": item.get("source_location"),
    }
    return clean, warnings

def cross_check_totals(items, total_value, tol=0.05):
    """数量×单价 之和 与报价单合计交叉核对（无合计值时跳过）。"""
    if total_value is None:
        return []
    total = float(total_value)
    if total <= 0 or not items:
        return []
    calc = sum((i.get("qty") or 0) * (i.get("unit_price") or 0) for i in items)
    if calc <= 0:
        return []
    if abs(calc - total) / total > tol:
        return [f"小计交叉核对不符: 计算值{calc:.0f} vs 合计{total_value}"]
    return []
