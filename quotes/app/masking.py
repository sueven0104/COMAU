"""数据脱敏：价格按随机系数缩放，供应商名称打码。

默认开启（重启服务后随机系数重新抽取），可在「数据管理」页关闭。
开启期间所有价格统一乘该系数，保证同一次演示内的数字自洽。
"""
import logging
import random
import re
import secrets
from threading import Lock
from dataclasses import replace

log = logging.getLogger(__name__)

def _new_coefficient():
    return random.choice((*range(80, 100), *range(101, 126))) / 100


_enabled = True
_coefficient = _new_coefficient()
_lock = Lock()

# 供应商名称保留前 N 个字符，其余替换为星号（最多 3 个）
SUPPLIER_KEEP = 1


def state() -> dict:
    return {"enabled": _enabled}


def is_enabled() -> bool:
    return _enabled


def set_enabled(flag: bool) -> dict:
    """切换脱敏。开启时抽取新的随机系数，关闭时系数复位。"""
    global _enabled, _coefficient
    with _lock:
        _enabled = bool(flag)
        if _enabled:
            _coefficient = _new_coefficient()
    log.info("数据脱敏已%s", "开启" if _enabled else "关闭")
    return state()


def mask_price(value):
    if not _enabled or value is None:
        return value
    try:
        return round(float(value) * _coefficient, 2)
    except (TypeError, ValueError):
        return value


def mask_supplier(name, enabled=None):
    """保留首字符，其余打星号：盛允 → 盛*，上海通锦 → 上***。"""
    if enabled is None:
        enabled = _enabled
    if not enabled or not name:
        return name
    s = str(name).strip()
    if len(s) <= SUPPLIER_KEEP:
        return s + "*"
    return s[:SUPPLIER_KEEP] + "*" * min(len(s) - SUPPLIER_KEEP, 3)


def mask_basis(text, enabled=None):
    """参考依据形如「项目/供应商/日期/状态」，逐段给供应商打码。"""
    if enabled is None:
        enabled = _enabled
    if not enabled or not text:
        return text
    parts = []
    for seg in str(text).split("；"):
        fields = seg.split("/")
        if len(fields) >= 4:
            fields[1] = mask_supplier(fields[1], enabled)
        parts.append("/".join(fields))
    return "；".join(parts)


def mask_row(row) -> dict:
    """复制一行检索结果，缩放单价并给供应商打码。"""
    r = dict(row)
    r["unit_price"] = mask_price(r.get("unit_price"))
    r["supplier"] = mask_supplier(r.get("supplier"))
    return r


def mask_rows(rows) -> list:
    if not _enabled:
        return rows
    return [mask_row(r) for r in rows]


class DisplayMask:
    def __init__(self):
        with _lock:
            self.enabled, self.coefficient = _enabled, _coefficient

    def price(self, value):
        return round(value * self.coefficient, 2) if self.enabled and value is not None else value


def mask_match(m, display=None):
    """复制一条清单匹配结果，缩放建议价/价格区间并脱敏依据。"""
    display = display or DisplayMask()
    if not display.enabled:
        return m
    rng = m.price_range
    return replace(
        m,
        suggested_price=display.price(m.suggested_price),
        price_range=tuple(display.price(p) for p in rng) if rng else rng,
        basis=mask_basis(m.basis, display.enabled),
        comparison={**m.comparison, **{
            side: {key: redact_amounts(value) for key, value in m.comparison[side].items()}
            for side in ("requested", "historical")
        }} if m.comparison else None,
        currency_prices=[replace(group, suggested_price=display.price(group.suggested_price),
                                 price_range=tuple(display.price(p) for p in group.price_range),
                                 basis=mask_basis(group.basis, display.enabled))
                         for group in m.currency_prices],
    )


def mask_matches(matches, display=None) -> list:
    display = display or DisplayMask()
    return [mask_match(m, display) for m in matches]


_MONEY_NUMBER = r"[-+＋－]?[0-9０-９]+(?:[,，.．][0-9０-９]+)*"
_CURRENCY_TEXT = r"(?:人民币|美元|欧元|英镑|日元|港币|CNY|RMB|USD|EUR|GBP|JPY|HKD|[￥¥$€£])"
_MONEY_CONTEXT = r"(?:原始总价|含税总价|不含税总价|总价|单价|报价|金额|价格|price|amount|cost)"
_MONEY_UNIT = r"(?:[万千]?(?:元|圆|块)|[万千](?![a-z0-9]))"
_AMOUNT_TEXT = re.compile(
    rf"{_CURRENCY_TEXT}\s*{_MONEY_NUMBER}(?:\s*{_MONEY_UNIT})?"
    rf"|{_MONEY_NUMBER}\s*(?:{_CURRENCY_TEXT}|{_MONEY_UNIT})"
    rf"|{_MONEY_CONTEXT}\s*[:：=为约]?\s*{_MONEY_NUMBER}",
    re.I,
)


def redact_amounts(text):
    return _AMOUNT_TEXT.sub("【金额已隐藏】", text) if isinstance(text, str) else text


class QueryNames:
    """单次查询的本地标识映射及价格系数快照。"""

    def __init__(self, suppliers, projects, display=None):
        self.display = display or DisplayMask()
        self.names = {}
        for prefix, values in (("供应商", suppliers), ("项目", projects)):
            for value in values:
                if value and value.strip():
                    token = secrets.token_hex(6)
                    self.names[value.casefold()] = (value, f"{prefix}【{token}】")
        names = sorted(self.names, key=len, reverse=True)
        patterns = []
        for name in names:
            literal = re.escape(name)
            if name.isascii():
                literal = rf"(?<![A-Za-z0-9]){literal}(?![A-Za-z0-9])"
            patterns.append(literal)
        self.pattern = re.compile("|".join(patterns), re.I) if patterns else None
        self.originals = {alias: name for name, alias in self.names.values()}
        self.alias_pattern = re.compile(r"(?:供应商|项目)【[0-9a-f]{12}】", re.I)

    def hide(self, text):
        if not text or not self.pattern:
            return text
        return self.pattern.sub(lambda m: self.names.get(m[0].casefold(), (None, m[0]))[1], text)

    def embedding_text(self, text):
        # 向量索引可跨请求复用，避免把查询级随机标识编码进持久向量。
        return redact_amounts(self.alias_pattern.sub(
            "匿名实体", self.hide(self.alias_pattern.sub("匿名实体", text))))

    def mentioned(self, values, question):
        used = set(self.alias_pattern.findall(question))
        return sorted({self.names[v.casefold()][1] for v in values if v and v.strip()
                       and self.names[v.casefold()][1] in used})

    def restore(self, text):
        return self.alias_pattern.sub(lambda m: self.originals.get(m[0].lower(), m[0]), text)

    def price(self, value):
        return self.display.price(value)

    def model_row(self, row):
        protected = dict(row)
        for key in ("supplier", "project_code", "item_project", "product_name", "spec",
                    "model", "source_location", "source_path"):
            protected[key] = redact_amounts(self.hide(row.get(key)))
        return protected
