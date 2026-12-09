"""统一采购报价的计价口径与可比性。"""
import math
import re

_UNIT_ALIASES = {
    "set": "套", "sets": "套", "kit": "套",
    "m": "米", "meter": "米", "metre": "米",
    "kg": "千克", "公斤": "千克",
    "pcs": "件", "pc": "件", "piece": "件", "pieces": "件",
}
_CURRENCY_ALIASES = {"RMB": "CNY", "人民币": "CNY", "美元": "USD", "欧元": "EUR"}
_SUMMARY = re.compile(r"小计|合计|总计|总额|^总价$|\b(?:sub)?total\b", re.I)


def normalize_unit(value):
    unit = str(value or "").strip().casefold()
    return _UNIT_ALIASES.get(unit, unit) or None


def price_key(row):
    currency = (row.get("currency") or "").strip().upper()
    return (_CURRENCY_ALIASES.get(currency, currency) or "币种未标注",
            normalize_unit(row.get("unit")), row.get("tax_included"))


def tax_label(tax):
    return {True: "含税", False: "未税"}.get(tax, "税况未知")


def is_summary(row):
    return bool(_SUMMARY.search((row.get("product_name") or "").strip()))


def has_price(row):
    price = row.get("unit_price")
    return isinstance(price, (int, float)) and math.isfinite(price) and price > 0


def comparable(row):
    return has_price(row) and not is_summary(row)
