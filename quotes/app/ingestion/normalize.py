"""抽取结果归一化：数字/状态/供应商清洗，字段校验与小计交叉核对。"""
from .. import fds, timer
import math
import re
from datetime import date, datetime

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
    "Zero-point 零点定位", fds.LINE, fds.DRILL, "Timer",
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
    "Flow drill screw": fds.DRILL,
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
    if timer.device(s):
        return "Timer"
    if equipment := fds.device(s):
        return equipment
    if s in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[s]
    if s.lower() in _CATEGORY_ALIASES_LOWER:
        return _CATEGORY_ALIASES_LOWER[s.lower()]
    return SEED_CATEGORY_MAP.get(category_key(s), s)

PRICE_STATUS_MAP = [
    ("预估", "预估价"), ("估算", "预估价"),
    ("成交", "成交价"), ("本次报价", "本次报价"), ("历史报价", "历史报价"),
    ("历史", "历史报价"), ("报价", "本次报价"),
]

def normalize_price_status(raw):
    if not raw:
        return "未标注"
    s = str(raw)
    if re.search(r"(?:未|无|不|非|待|没有|尚未)(?:成交|报价)", s):
        return "未标注"
    for key, val in PRICE_STATUS_MAP:
        if key in s:
            return val
    return "未标注"

_MONEY = r"(?:人民币|RMB|CNY|USD|EUR|JPY|GBP|HKD|THB|美元|欧元|日元|元|[￥¥$€£])"
_QUANTITY = r"(?:台|套|件|个|条|只|根|组|项|把|米|吨|小时|人天|pcs?|sets?|m|kg|nr)"
_NUMBER = re.compile(
    rf"(?P<prefix>{_MONEY})?\s*(?P<num>[+-]?(?:(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?|\.\d+))"
    rf"\s*(?P<scale>万)?\s*(?:(?P<currency>{_MONEY})|(?P<unit>{_QUANTITY}))?", re.I)


def clean_number(v, *, kind=None):
    """仅接受一个完整、有限的数。不能把百分比、型号、区间或损坏的千分位截成金额。"""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        return None
    if isinstance(v, str):
        m = _NUMBER.fullmatch(v.strip().replace("，", ","))
        if not m or (kind == "price" and m["unit"]) or (
                kind == "qty" and (m["prefix"] or m["currency"])):
            return None
        v = float(m["num"].replace(",", "")) * (10000 if m["scale"] else 1)
    try:
        return float(v) if math.isfinite(v) else None
    except OverflowError:
        return None


def clean_text(v):
    if type(v) not in (str, int, float):
        return None
    s = str(v).strip()
    return None if s.casefold() in ("", "-", "—", "null", "none", "n/a", "nan") else s


def clean_date(value):
    """设备采购日期。剔除 Excel 早期序列值误作日期及无效日历日期，未知不推测。"""
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        text = (clean_text(value) or "").replace("/", "-")
        if not text:
            return None
        text = re.sub(r"^(\d{4})年(\d{1,2})月(\d{1,2})日$", r"\1-\2-\3", text)
        text = re.sub(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})$", r"\1-\2-\3", text)
        try:
            if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", text):
                value = date(*map(int, text.split("-")))
            else:
                value = datetime.fromisoformat(text).date()
        except ValueError:
            return None
    return value.isoformat() if value.year >= 1950 else None


_CURRENCIES = {"人民币": "CNY", "RMB": "CNY", "元": "CNY", "美元": "USD",
               "欧元": "EUR", "日元": "JPY", "英镑": "GBP", "€": "EUR"}


def clean_currency(v):
    s = (clean_text(v) or "").upper()
    return _CURRENCIES.get(s, s if re.fullmatch(r"[A-Z]{3}", s) else None)

def normalize_supplier(name, known_suppliers):
    name = clean_text(name)
    if name is None:
        return None
    key = re.sub(r"\s+", "", name).casefold()
    known = {k: re.sub(r"\s+", "", k).casefold() for k in known_suppliers if k}
    exact = [k for k, s in known.items() if s == key]
    if exact:
        return name if name in exact else exact[0]
    # 只允许唯一的简称补全。单个字母、同名不同地区和多家候选都保留原文。
    if len(key) >= 2:
        candidates = [k for k, s in known.items() if key in s]
        if len(candidates) == 1:
            return candidates[0]
    return name

def _clean_tax(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    s = str(v).strip()
    if s.lower() in ("true", "1", "含税", "含税价", "是"):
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
    price = clean_number(item.get("unit_price"), kind="price")
    qty = clean_number(item.get("qty"), kind="qty")
    currency = clean_currency(item.get("currency"))
    quote_date = clean_date(item.get("quote_date"))
    for key, label, value in (("unit_price", "单价", price), ("qty", "数量", qty),
                              ("quote_date", "日期", quote_date), ("currency", "币种", currency)):
        if item.get(key) not in (None, "") and value is None:
            warnings.append(f"{label}格式无效，已留空")
    status = normalize_price_status(clean_text(item.get("price_status")))
    tax = False if status == "成交价" else _clean_tax(item.get("tax_included"))
    if price is not None:
        if currency is None:
            warnings.append("缺少币种")
        if tax is None:
            warnings.append("未识别含税/未税")
    fields = {k: clean_text(item.get(k)) for k in (
        "supplier", "category", "product_name", "spec", "brand", "model",
        "unit", "terms", "source_location")}
    if not (fields["product_name"] or fields["spec"]):
        warnings.append("缺设备名与规格")
    clean = {
        **fields, "item_project": clean_text(item.get("project")), "qty": qty,
        "unit_price": price, "currency": currency, "tax_included": tax,
        "price_status": status, "quote_date": quote_date,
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
