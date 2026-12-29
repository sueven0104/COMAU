"""数据脱敏：价格按随机系数缩放，供应商名称打码。

模块初始开启保护，Web 服务启动时关闭，可在「数据管理」页手动开启。
开启期间所有价格统一乘该系数，保证同一次演示内的数字自洽。
"""
import hashlib
import logging
import random
import re
import secrets
from dataclasses import replace

log = logging.getLogger(__name__)

def _new_coefficient():
    return random.choice((*range(80, 100), *range(101, 126))) / 100


_enabled = True
_coefficient = _new_coefficient()

# 供应商名称保留前 N 个字符，其余替换为星号（最多 3 个）
SUPPLIER_KEEP = 1


def state() -> dict:
    return {"enabled": _enabled}


def is_enabled() -> bool:
    return _enabled


def set_enabled(flag: bool) -> dict:
    """切换脱敏。开启时抽取新的随机系数，关闭时系数复位。"""
    global _enabled, _coefficient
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


def mask_supplier(name):
    """保留首字符，其余打星号：盛允 → 盛*，上海通锦 → 上***。"""
    if not _enabled or not name:
        return name
    s = str(name).strip()
    if len(s) <= SUPPLIER_KEEP:
        return s + "*"
    return s[:SUPPLIER_KEEP] + "*" * min(len(s) - SUPPLIER_KEEP, 3)


def mask_phone(value):
    """保留前 3 位和后 2 位数字，中间打星号，分隔符保持原样。"""
    if not _enabled or not value:
        return value
    s = str(value).strip()
    digits = [i for i, ch in enumerate(s) if ch.isdigit()]
    if len(digits) <= 5:
        return "".join("*" if ch.isdigit() else ch for ch in s)
    keep = set(digits[:3]) | set(digits[-2:])
    return "".join(ch if i in keep or not ch.isdigit() else "*" for i, ch in enumerate(s))


def mask_email(value):
    """本地部分和域名各段保留首字符：chen@example.com → c***@e***.com。"""
    if not _enabled or not value:
        return value
    s = str(value).strip()
    if "@" not in s:
        return mask_supplier(s)

    def part(x):
        if not x:
            return x
        return x[0] + "*" * min(max(len(x) - 1, 1), 3)

    local, _, domain = s.rpartition("@")
    labels = domain.split(".")
    masked_domain = ".".join([part(l) for l in labels[:-1]] + [labels[-1]]) if len(labels) > 1 else part(domain)
    return part(local) + "@" + masked_domain


_ref_salt = secrets.token_hex(8)


def company_ref(name):
    """脱敏结果里引用一家公司的稳定短标识，进程内有效。"""
    normalized = " ".join(str(name or "").casefold().split())
    return hashlib.sha256((_ref_salt + normalized).encode()).hexdigest()[:10]


def mask_basis(text):
    """参考依据形如「项目/供应商/日期/状态」，逐段给供应商打码。"""
    if not _enabled or not text:
        return text
    parts = []
    for seg in str(text).split("；"):
        fields = seg.split("/")
        if len(fields) >= 4:
            fields[1] = mask_supplier(fields[1])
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


def mask_match(m):
    """复制一条清单匹配结果，缩放建议价/价格区间并脱敏依据。"""
    if not _enabled:
        return m
    rng = m.price_range
    return replace(
        m,
        suggested_price=mask_price(m.suggested_price),
        price_range=tuple(mask_price(p) for p in rng) if rng else rng,
        basis=mask_basis(m.basis),
        currency_prices=[replace(group, suggested_price=mask_price(group.suggested_price),
                                 price_range=tuple(mask_price(p) for p in group.price_range))
                         for group in m.currency_prices],
    )


def mask_matches(matches) -> list:
    return [mask_match(m) for m in matches]


class QueryNames:
    """单次查询的本地标识映射及价格系数快照。"""

    def __init__(self, suppliers, projects):
        self.coefficient = _coefficient
        self.names = {}
        self.hex_originals = {}
        for prefix, values in (("供应商", suppliers), ("项目", projects)):
            for value in values:
                if value and value.strip():
                    token = secrets.token_hex(6)
                    self.names[value.casefold()] = (value, f"{prefix}【{token}】")
                    self.hex_originals[token] = value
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
        # 模型回写占位符时可能丢掉「项目【】」外壳只留 hex，还原需兼容这种形态
        self.bare_hex_pattern = re.compile(r"(?<![0-9a-zA-Z])[0-9a-f]{12}(?![0-9a-zA-Z])", re.I)

    def hide(self, text):
        if not text or not self.pattern:
            return text
        return self.pattern.sub(lambda m: self.names.get(m[0].casefold(), (None, m[0]))[1], text)

    def embedding_text(self, text):
        # 向量索引可跨请求复用，避免把查询级随机标识编码进持久向量。
        return self.alias_pattern.sub("匿名实体", self.hide(self.alias_pattern.sub("匿名实体", text)))

    def mentioned(self, values, question):
        used = set(self.alias_pattern.findall(question))
        return sorted({self.names[v.casefold()][1] for v in values if v and v.strip()
                       and self.names[v.casefold()][1] in used})

    def restore(self, text):
        text = self.alias_pattern.sub(lambda m: self.originals.get(m[0].lower(), m[0]), text)
        return self.bare_hex_pattern.sub(lambda m: self.hex_originals.get(m[0].lower(), m[0]), text)

    def strip_aliases(self, text):
        """清除还原后仍残留的占位符：它们是传输替身，不是检索词。"""
        if not text:
            return text
        cleaned = " ".join(self.alias_pattern.sub(" ", text).split())
        return cleaned or None

    def identifiers(self, text):
        """原始问句中逐字出现的供应商标识，不依赖模型回写占位符。"""
        suppliers, projects = set(), set()
        if text and self.pattern:
            for m in self.pattern.finditer(text):
                value, alias = self.names.get(m[0].casefold(), (None, None))
                if value is None:
                    continue
                (suppliers if alias.startswith("供应商") else projects).add(value)
        return sorted(suppliers), sorted(projects)

    def price(self, value):
        return None if value is None else round(value * self.coefficient, 2)

    def model_row(self, row):
        protected = dict(row)
        for key in ("supplier", "project_code", "item_project", "product_name", "spec",
                    "brand", "model", "source_location", "source_path"):
            protected[key] = self.hide(row.get(key))
        return protected
