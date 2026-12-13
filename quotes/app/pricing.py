"""对话、检索统计和清单建议价共用的比价条件。"""
import math
import re


_SUMMARY = re.compile(r"小计|合计|总计|总价|总额|总售价|总报价|整包价|打包(?:价|$)"
                      r"|\b(?:sub\s*|grand\s*)?total\b", re.I)
_TAX_LINE = re.compile(r"^(?:\d+(?:\.\d+)?\s*[%％]\s*)?(?:增值税|税金|税额|VAT)(?:$|[\s(（\d])", re.I)


def is_summary(row):
    name = (row.get("product_name") or "").strip()
    spec = row.get("spec") or ""
    return bool(_SUMMARY.search(name) or _TAX_LINE.match(name) or _SUMMARY.search(spec))


def has_price(row):
    price = row.get("unit_price")
    qty = row.get("qty")
    return (type(price) in (int, float) and math.isfinite(price) and price > 0
            and (qty is None or (type(qty) in (int, float) and math.isfinite(qty) and qty > 0)))


def comparable(row):
    return has_price(row) and not is_summary(row) and row.get("price_status") != "预估价"
