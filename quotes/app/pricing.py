"""对话、检索统计和清单建议价共用的比价条件。"""
import math
import re
from datetime import date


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
    """仅在同规格、同计价口径内优选。先比较成交状态，同一档再优先 BA。"""
    if not rows:
        return []
    ranks = {"成交价": 0, "本次报价": 1, "历史报价": 2}

    def rank(r):
        return ranks.get(r.get("price_status"), 3), not is_ba_summary(r)

    best = min(map(rank, rows))
    return [r for r in rows if rank(r) == best]


_UNITS = {
    "米": {"米", "m", "meter", "meters", "metre", "metres"},
    "套": {"套", "set", "sets"},
    "个": {"个", "ea", "each", "pc", "pcs", "nr"},
}


def unit_key(unit):
    unit = "".join(str(unit or "").lower().split())
    return next((key for key, names in _UNITS.items() if unit in names), unit)


def unit_compatible(requested, historical):
    """计数单位可作为次级参考。不同口径仍须分组，长度和计数绝不互换。"""
    req, item = unit_key(requested), unit_key(historical)
    return not req or req == item or {req, item} <= {"台", "套", "个", "件"}


def price_scope(price):
    tax = {0: "未税", 1: "含13%"}.get(price.tax_included, "税别未知")
    return f"{tax} / {price.unit or '单位未知'}"


def _quoted_on(row):
    try:
        return date.fromisoformat(str(row.get("quote_date"))[:10])
    except ValueError:
        return None


def _trim_count(n):
    return 0 if n <= 2 else 1 if n < 10 else int(n * 0.15)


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
    k = _trim_count(n)
    core = vals[k : n - k]
    return sum(core) / len(core)


def price_summary_label(n):
    if n <= 1:
        return f"{n} 条参考价"
    if n == 2:
        return "2 条按日期加权"
    return f"{n} 条去极值后按日期加权"


def reference_price(rows, prices=None):
    """在已筛选的同口径样本中估价，返回金额与可直接展示的依据。

    只有两条且相差超过一倍时无法辨别哪条是异常值，只保留区间供人工核价。
    截尾后按相对最新样本的时间差加权，每两年权重减半。日期缺失时整组等权。
    """
    if prices is None:
        prices = [r["unit_price"] for r in rows]
    n = len(prices)
    if n == 2 and max(prices) > 2 * min(prices):
        return None, "2 条样本价差超过一倍，需核价"
    if n == 1:
        return prices[0], price_summary_label(n)
    samples = sorted(zip(prices, map(_quoted_on, rows), strict=True),
                     key=lambda p: (p[0], p[1] or date.min))
    trim = _trim_count(n)
    core = samples[trim:n-trim]
    dates = [d for _, d in core]
    if None in dates or len(set(dates)) == 1:
        return trimmed_mean(prices), f"{n} 条" + ("去极值均价" if trim else "均价")
    latest = max(dates)
    weights = [0.5 ** ((latest - d).days / 730) for d in dates]
    value = sum(p * w for (p, _), w in zip(core, weights)) / sum(weights)
    return value, price_summary_label(n)


def confidence(rows, amount, bounds, *, exact=False):
    """样本质量分档，不将检索相似度表示为成交概率。"""
    if amount is None:
        return "待核价"
    if len(rows) == 1:
        return "单条成交参考" if rows[0].get("price_status") == "成交价" else "单条报价参考"
    if bounds[1] > bounds[0] * 2:
        return "价格分散，需复核"
    if exact and all(r.get("price_status") == "成交价" for r in rows):
        return "同规格多笔成交"
    return "多条参考" if exact else "近似规格，需复核"
