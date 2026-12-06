"""数据脱敏：价格按随机系数缩放，供应商名称打码。

默认开启（重启服务后随机系数重新抽取），可在「数据管理」页关闭。
开启期间所有价格统一乘该系数，保证同一次演示内的数字自洽。
"""
import logging
import random
from dataclasses import replace

log = logging.getLogger(__name__)

_enabled = True
_coefficient = round(random.uniform(0.80, 1.25), 2)

# 供应商名称保留前 N 个字符，其余替换为星号（最多 3 个）
SUPPLIER_KEEP = 1


def state() -> dict:
    return {"enabled": _enabled, "coefficient": _coefficient}


def is_enabled() -> bool:
    return _enabled


def set_enabled(flag: bool) -> dict:
    """切换脱敏。开启时抽取新的随机系数，关闭时系数复位。"""
    global _enabled, _coefficient
    _enabled = bool(flag)
    _coefficient = round(random.uniform(0.80, 1.25), 2) if _enabled else 1.0
    log.info("数据脱敏已%s（系数 %.2f）", "开启" if _enabled else "关闭", _coefficient)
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
    )


def mask_matches(matches) -> list:
    return [mask_match(m) for m in matches]