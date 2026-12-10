"""四档匹配：规则优先（品类/品牌/文本相似度），LLM 仅兜底品类分类。建议价仅供参考。"""
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import median

from .. import masking, pricing

log = logging.getLogger(__name__)

# 弱匹配参考条数上限：仅品类相同时全量返回会混入大量无关项目，
# 只取品类内文本最相近的前 N 条作参考（稳定排序保留日期新优先）
WEAK_TOP_K = 10

@dataclass
class CurrencyPrice:
    currency: str
    suggested_price: float
    price_range: tuple
    item_ids: list
    unit: str = None
    tax_included: bool = None
    basis: str = None


@dataclass
class MatchResult:
    line_id: int
    tier: str                 # 精确匹配/相似匹配/弱匹配/无匹配
    suggested_price: float = None
    price_range: tuple = None
    quote_item_ids: list = field(default_factory=list)
    basis: str = None         # 参考依据：项目/供应商/日期/状态
    explanation: str = None   # 差异说明

    currency: str = None
    currency_prices: list[CurrencyPrice] = field(default_factory=list)
    unit: str = None
    tax_included: bool = None
    needs_confirmation: bool = True
    sources: dict = None
    comparison: dict = None


def review_reasons(line, match):
    reasons = [line.qty_issue] if line.qty_issue else []
    if not match.needs_confirmation:
        return reasons
    groups = [group for group in match.currency_prices or [match] if group.suggested_price is not None]
    if match.tier == "无匹配":
        reasons.append("缺少历史参考，需询价")
    elif not groups:
        reasons.append("缺少符合条件的历史单价")
    else:
        if match.tier == "相似匹配":
            reasons.append("品牌或规格需核对")
        if match.tier == "弱匹配":
            reasons.append("仅品类相同，需核对设备")
        if any(group.tax_included is None for group in groups):
            reasons.append("税况未标注")
        if any(not group.unit for group in groups):
            reasons.append("计价单位未标注")
        if any(not group.currency or group.currency == "币种未标注" for group in groups):
            reasons.append("币种未标注")
    return reasons or ["需核对价格依据"]


def _aggregate_prices(rows, basis_of):
    groups = defaultdict(list)
    for row in rows:
        if pricing.comparable(row):
            groups[pricing.price_key(row)].append(row)
    amounts = []
    for (currency, unit, tax), group in sorted(groups.items(), key=lambda group: str(group[0])):
        prices = [r["unit_price"] for r in group]
        amounts.append(CurrencyPrice(currency, median(prices), (min(prices), max(prices)),
                                     [r["id"] for r in group], unit, tax, basis_of(group)))
    single = amounts[0] if len(amounts) == 1 else None
    return dict(currency_prices=amounts, currency=single.currency if single else None,
                suggested_price=single.suggested_price if single else None,
                price_range=single.price_range if single else None,
                unit=single.unit if single else None,
                tax_included=single.tax_included if single else None)


def _tokens(s) -> set:
    if not s:
        return set()
    s = str(s).lower()
    words = set(re.findall(r"[a-z0-9]+", s))
    cjk = {s[i] for i in range(len(s)) if "\u4e00" <= s[i] <= "\u9fff"}
    return words | cjk

def similarity(a, b) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))

def _brand_equal(a, b) -> bool:
    if not a or not b:
        return False
    return _norm_brand(a) == _norm_brand(b)

def _norm_brand(s):
    return re.sub(r"\s+", "", str(s)).lower()

def guess_category(conn, line, client=None, cats=None):
    """品类猜测：品类词在清单行文本中的覆盖率 ≥0.5 即命中，取覆盖最全者；LLM 兜底。"""
    if cats is None:
        cats = _categories(conn)
    if line.category:
        explicit = next((c for c in cats if line.category.casefold() == c.casefold()), None)
        if explicit:
            return explicit
    text = _tokens(" ".join(
        str(x) for x in (line.category, line.product, line.spec) if x))
    if not text:
        return None

    def cover(c):
        ct = _tokens(c)
        return len(ct & text) / len(ct) if ct else 0.0

    best = max(cats, key=cover, default=None)
    if best and cover(best) >= 0.5:
        return best
    if client is not None:  # LLM 兜底分类
        try:
            description = _line_text(line)
            if masking.is_enabled():
                description = masking.redact_amounts(description)
            out = client.chat_json(
                "从给定品类列表中为设备选择最接近的品类，只输出JSON:{\"category\":\"...\"}；都不合适输出null。",
                f"品类列表：{','.join(cats)}\n设备：{description}")
            c = out.get("category")
            if c in cats:
                log.debug("LLM 品类兜底命中：行 %s -> %s", line.row_index, c)
                return c
            log.debug("LLM 品类兜底返回无效品类 %r", c)
        except Exception as e:
            log.debug("LLM 品类兜底失败（降级为无品类）：%s", e)
    return None

def _line_text(line) -> str:
    return " ".join(str(x) for x in (line.product, line.spec, line.category) if x)

def _categories(conn):
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT category FROM quote_items WHERE category IS NOT NULL ORDER BY category")]


def match_line(conn, line, client=None, *, categories=None, cache=None) -> MatchResult:
    if cache is None:
        cache = {}
    requested_model = _norm_brand(line.model) if line.model else None
    model_rows = []
    query = ("SELECT qi.*, sf.path AS source_path, sf.content_hash FROM quote_items qi "
             "JOIN source_files sf ON sf.id=qi.source_file_id WHERE ")
    order = " ORDER BY qi.quote_date DESC, qi.id"
    if requested_model:
        key = ("model", requested_model)
        if key not in cache:
            cache[key] = [dict(row) for row in conn.execute(
                query + "LOWER(REPLACE(qi.model, ' ', ''))=?" + order, (requested_model,))]
        model_rows = [row for row in cache[key] if not line.brand or not row["brand"]
                      or _brand_equal(line.brand, row["brand"])]
    cat = model_rows[0]["category"] if model_rows else guess_category(conn, line, client, categories)
    cands = model_rows
    model_ids = {row["id"] for row in model_rows}
    if cat:
        key = ("category", cat)
        if key not in cache:
            cache[key] = [dict(row) for row in conn.execute(
                query + "LOWER(qi.category)=?" + order, (cat.lower(),))]
        cands = model_rows + [row for row in cache[key] if row["id"] not in model_ids]
    if not cands:
        log.debug("行 %d %r：无匹配（品类 %s，库中无历史报价）",
                  line.row_index, line.product, cat)
        return MatchResult(line_id=line.row_index, tier="无匹配",
                           explanation="库中无该品类历史报价，需发起新询价")
    lt = _line_text(line)
    requested_unit = pricing.normalize_unit(line.unit)
    scored = []
    for c in cands:
        model = _norm_brand(c["model"]) if c["model"] else None
        model_match = bool(requested_model and model == requested_model and
                           (not line.brand or not c["brand"] or _brand_equal(line.brand, c["brand"])))
        model_conflict = bool(requested_model and model and model != requested_model)
        score = max(similarity(lt, f"{c['product_name']} {c['spec'] or ''} {model or ''}"),
                    similarity(lt, f"{c['category']} {c['product_name']}"))
        if model_match:
            score = 1.0
        exact_match = not model_conflict and (model_match or
            (score >= 0.5 and _brand_equal(line.brand, c["brand"])))
        scored.append((c, score, exact_match))
    ranked = sorted(scored, key=lambda entry: (
        entry[0]["id"] not in model_ids, -entry[1], entry[0]["price_status"] != "成交价"))
    exact = [c for c, _, is_exact in ranked if is_exact]
    similar = [c for c, score, _ in ranked if score >= 0.25]

    def eligible(row):
        return pricing.comparable(row) and (requested_unit is None or
                                             pricing.normalize_unit(row["unit"]) == requested_unit)

    def _by_recent(lst):
        # 日期字符串降序（新报价优先），供后续稳定排序作次级键
        return sorted(lst, key=lambda c: c["quote_date"] or "", reverse=True)

    def basis_of(lst):
        seen, parts = set(), []
        for c in sorted(_by_recent(lst), key=lambda x: x["price_status"] != "成交价"):
            key = (c["project_code"], c["supplier"], c["price_status"])
            if key not in seen:
                seen.add(key)
                parts.append(f"{c['project_code']}/{c['supplier']}/{c['quote_date'] or '?'}/{c['price_status']}")
            if len(parts) >= 3:
                break
        return "；".join(parts)

    def sources_for(rows):
        return {r["id"]: (r["source_path"], r["source_location"], r["content_hash"]) for r in rows}

    def comparison_for(row):
        fields = ("brand", "model", "spec", "unit")
        requested = {key: getattr(line, key) for key in fields}
        historical = {key: row[key] for key in fields}
        normalizers = {"unit": pricing.normalize_unit, "brand": _norm_brand,
                       "model": _norm_brand, "spec": str.casefold}
        statuses = {}
        for key in fields:
            left, right = requested[key], historical[key]
            if not left or not right:
                statuses[key] = "缺失"
            else:
                normalize = normalizers[key]
                statuses[key] = "一致" if normalize(left) == normalize(right) else "有差异"
        return {
            "requested": requested,
            "historical": historical,
            "statuses": statuses,
            "source_path": row["source_path"],
            "source_location": row["source_location"],
            "source_version": row["content_hash"],
        }

    if exact:
        best = next((row for row in exact if eligible(row)), None)
        if best is None:
            return MatchResult(line.row_index, "精确匹配",
                               quote_item_ids=[exact[0]["id"]], sources=sources_for(exact[:1]),
                               basis=basis_of(exact[:1]), comparison=comparison_for(exact[0]),
                               explanation="设备匹配，缺少同单位的有效价格，需重新询价")
        currency, unit, tax = pricing.price_key(best)
        return MatchResult(line.row_index, "精确匹配", suggested_price=best["unit_price"],
                           currency=currency, unit=unit, tax_included=tax,
                           quote_item_ids=[best["id"]], sources=sources_for([best]), basis=basis_of([best]),
                           comparison=comparison_for(best),
                           needs_confirmation=(currency == "币种未标注" or unit is None
                                               or tax is None),
                           explanation="型号或同品牌规格相近，可核对历史报价依据")
    if similar:
        brands = {c["brand"] for c in similar if c["brand"]}
        diffs = []
        if line.brand and brands and not any(_brand_equal(line.brand, b) for b in brands):
            diffs.append(f"品牌差异：清单 {line.brand} vs 历史 {'/'.join(sorted(brands)[:3])}")
        priced = [row for row in similar if eligible(row)]
        return MatchResult(line.row_index, "相似匹配", **_aggregate_prices(priced, basis_of),
                           comparison=comparison_for((priced or similar)[0]),
                           quote_item_ids=[c["id"] for c in similar], sources=sources_for(similar),
                           basis=basis_of(similar),
                           explanation="；".join(filter(None, diffs + ["同品类，品牌/规格存在差异"])))
    refs = [c for c, _, _ in ranked[:WEAK_TOP_K]]
    priced = [row for row in refs if eligible(row)]
    return MatchResult(line.row_index, "弱匹配", **_aggregate_prices(priced, basis_of),
                       comparison=comparison_for((priced or refs)[0]),
                       quote_item_ids=[c["id"] for c in refs], sources=sources_for(refs),
                       basis=basis_of(refs),
                       explanation="仅品类相同，价格区间跨度大，务必人工判断")

def match_batch(conn, client, lines) -> list:
    categories, cache = _categories(conn), {}
    results = [match_line(conn, ln, client, categories=categories, cache=cache) for ln in lines]
    dist = Counter(m.tier for m in results)
    log.info("清单匹配完成：%d 行（%s）", len(results),
             " ".join(f"{k} {v}" for k, v in dist.items()) or "空")
    return results
