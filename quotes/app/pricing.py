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


def is_ba_summary(row):
    return (row.get("project_code") == "BA汇总"
            or "BA汇总" in (row.get("source_path") or ""))


def prefer_ba_deal(rows):
    """优先取 BA汇总 成交价 → BA汇总 其他报价 → 其他资源成交价 → 其他资源报价。"""
    if not rows:
        return []
    for pred in (
        lambda r: is_ba_summary(r) and r.get("price_status") == "成交价",
        lambda r: is_ba_summary(r),
        lambda r: r.get("price_status") == "成交价",
    ):
        picked = [r for r in rows if pred(r)]
        if picked:
            return picked
    return list(rows)


def trimmed_mean(prices):
    """截尾均值：n≤2 求平均；n=3 去首尾取中间；4≤n≤9 去首尾各1条求平均；n≥10 去首尾各15%求平均。"""
    vals = sorted(prices)
    n = len(vals)
    if not n:
        raise ValueError("prices cannot be empty")
    if n <= 2:
        return sum(vals) / n
    if n == 3:
        return vals[1]
    k = 1 if n < 10 else max(1, int(n * 0.15))
    core = vals[k : n - k]
    return sum(core) / len(core)


def price_summary_label(n):
    if n <= 1:
        return f"{n} 条参考价"
    if n == 2:
        return "2 条均价"
    return f"{n} 条去极值均价"
