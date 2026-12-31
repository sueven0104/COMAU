"""四档匹配：规则优先（品类/品牌/文本相似度），LLM 仅兜底品类分类。建议价仅供参考。"""
import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import median

from .. import db, masking, fds, timer
from ..pricing import comparable, is_ba_summary, prefer_ba_deal, trimmed_mean

log = logging.getLogger(__name__)

# 弱匹配参考条数上限：仅品类相同时全量返回会混入大量无关项目，
# 只取品类内文本最相近的前 N 条作参考（稳定排序保留日期新优先）
WEAK_TOP_K = 10
LLM_CAT_BATCH = 20

@dataclass
class CurrencyPrice:
    currency: str
    suggested_price: float
    price_range: tuple
    item_ids: list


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
    budget_label: str = ''
    sample_count: int = 0


def _aggregate_prices(rows):
    ba = [r for r in rows if is_ba_summary(r)]
    pool = ba or rows
    groups = defaultdict(list)
    for row in pool:
        if row["unit_price"] is not None and row["unit_price"] > 0:
            groups[(row["currency"] or "").strip().upper() or "币种未标注"].append(row)
    amounts = []
    used = []
    for currency, group in sorted(groups.items()):
        chosen = prefer_ba_deal(group)
        used.extend(chosen)
        prices = [r["unit_price"] for r in chosen]
        amounts.append(CurrencyPrice(currency, trimmed_mean(prices), (min(prices), max(prices)),
                                     [r["id"] for r in chosen]))
    single = amounts[0] if len(amounts) == 1 else None
    return dict(currency_prices=amounts, currency=single.currency if single else None,
                suggested_price=single.suggested_price if single else None,
                price_range=single.price_range if single else None), used


def _tokens(s) -> set:
    if not s:
        return set()
    s = str(s).lower()
    words = set(re.findall(r"[a-z0-9]+", s))
    cjk = {s[i] for i in range(len(s)) if "\u4e00" <= s[i] <= "\u9fff"}
    return words | cjk


def _token_similarity(ta: set, tb: set) -> float:
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))


def similarity(a, b) -> float:
    return _token_similarity(_tokens(a), _tokens(b))


def _brand_equal(a, b) -> bool:
    if not a or not b:
        return False
    return _norm_brand(a) == _norm_brand(b) or _norm_brand(a) in _norm_brand(b) \
        or _norm_brand(b) in _norm_brand(a)


def _norm_brand(s):
    return re.sub(r"\s+", "", str(s)).lower()


def _rule_category(line, cats, cat_tokens):
    if timer.device(line.product):
        return "Timer"
    if equipment := fds.device(line.product) or fds.device(line.category):
        return equipment
    text = _tokens(" ".join(
        str(x) for x in (line.category, line.product, line.spec) if x))
    if not text or not cats:
        return None

    def cover(c):
        ct = cat_tokens[c]
        return len(ct & text) / len(ct) if ct else 0.0

    best = max(cats, key=cover, default=None)
    return best if best and cover(best) >= 0.5 else None


def _privacy_for_inquiry(conn):
    if not masking.is_enabled():
        return None
    sups = [r[0] for r in conn.execute(
        "SELECT DISTINCT supplier FROM quote_items WHERE supplier IS NOT NULL")]
    projs = [r[0] for r in conn.execute(
        "SELECT DISTINCT item_project FROM quote_items WHERE item_project IS NOT NULL "
        "UNION SELECT DISTINCT project_code FROM quote_items WHERE project_code IS NOT NULL")]
    return masking.QueryNames(sups, projs)


def _llm_categories_batch(conn, client, cats, unique_items):
    """批量调用 LLM 为规则未命中的清单行归类；脱敏开启时先隐藏已知供应商与项目名。"""
    resolved = {}
    if not client or not cats or not unique_items:
        return resolved
    privacy = _privacy_for_inquiry(conn)
    cat_set = set(cats)
    items_list = list(unique_items)
    for start in range(0, len(items_list), LLM_CAT_BATCH):
        chunk = items_list[start:start + LLM_CAT_BATCH]
        payload = []
        for idx, (cat, prod, spec) in enumerate(chunk, 1):
            desc = f"{prod or ''} {spec or ''}".strip()
            if privacy:
                desc = privacy.hide(desc)
            payload.append({"id": idx, "text": desc})
        try:
            out = client.chat_json(
                "从给定品类列表中为每条设备选择最接近的品类，只输出JSON:"
                "{\"items\":[{\"id\":1,\"category\":\"...\"}]}；都不合适则 category 填 null。",
                f"品类列表：{','.join(cats)}\n设备列表：{json.dumps(payload, ensure_ascii=False)}")
            for entry in (out.get("items") or []):
                if not isinstance(entry, dict):
                    continue
                idx = entry.get("id")
                c = entry.get("category")
                if isinstance(idx, int) and 1 <= idx <= len(chunk) and c in cat_set:
                    resolved[chunk[idx - 1]] = c
        except Exception as e:
            log.debug("LLM 批量品类兜底失败（降级为无品类）：%s", e)
    return resolved


def guess_category(conn, line, client=None):
    """品类猜测：品类词在清单行文本中的覆盖率 ≥0.5 即命中，取覆盖最全者；LLM 兜底。"""
    cats = [r[0] for r in conn.execute(
        "SELECT DISTINCT category FROM quote_items WHERE category IS NOT NULL")]
    cat_tokens = {c: _tokens(c) for c in cats}
    hit = _rule_category(line, cats, cat_tokens)
    if hit:
        return hit
    if client is not None:  # LLM 兜底分类
        privacy = _privacy_for_inquiry(conn)
        desc = f"{line.product or ''} {line.spec or ''}".strip()
        if privacy:
            desc = privacy.hide(desc)
        try:
            out = client.chat_json(
                "从给定品类列表中为设备选择最接近的品类，只输出JSON:{\"category\":\"...\"}；都不合适输出null。",
                f"品类列表：{','.join(cats)}\n设备：{desc}")
            c = out.get("category")
            if c in cats:
                log.debug("LLM 品类兜底命中：行 %s -> %s", line.row_index, c)
                return c
            log.debug("LLM 品类兜底返回无效品类 %r", c)
        except Exception as e:
            log.debug("LLM 品类兜底失败（降级为无品类）：%s", e)
    return None

def _compatible_specs(requested, historical):
    if not requested or not historical:
        return False
    requested_tokens, historical_tokens = _tokens(requested), _tokens(historical)
    if not requested_tokens or not historical_tokens:
        return False
    measurements = r"\d+(?:[.,]\d+)?[a-z]*"
    requested_values = set(re.findall(measurements, requested.lower()))
    historical_values = set(re.findall(measurements, historical.lower()))
    return requested_values == historical_values and (
        requested_tokens <= historical_tokens or historical_tokens <= requested_tokens)


def _line_text(line) -> str:
    return " ".join(str(x) for x in (line.product, line.spec, line.category) if x)


def _prepare_candidates(conn, cat):
    cands = [c for c in map(dict, db.search_items(conn, categories=[cat], limit=-1))
             if comparable(c)]
    return [(c, _tokens(f"{c['product_name']} {c['spec'] or ''}"),
             _tokens(f"{c['category']} {c['product_name']}")) for c in cands]


def _match_with_candidates(line, cat, prepared) -> MatchResult:
    if controller := timer.device(line.product):
        if not controller["metal"]:
            controller = timer.device(line.spec) or controller
        if not controller["metal"]:
            return MatchResult(line_id=line.row_index, tier="无匹配", explanation="请区分钢点焊机与铝点焊机")
        prepared = [item for item in prepared if timer.compatible(controller, item[0]["product_name"])]
    if (line.product or "").strip().lower() == "fds" and not fds.device(line.category):
        return MatchResult(line_id=line.row_index, tier="无匹配", explanation="请区分 FDS 摩擦线与 FDS 自流钻")
    if cat in fds.NAMES and (fds.device(line.product) or not line.product):
        prepared = [item for item in prepared if fds.device(item[0]["product_name"]) == cat]
    if not prepared:
        log.debug("行 %d %r：无匹配（品类 %s，库中无历史报价）",
                  line.row_index, line.product, cat)
        return MatchResult(line_id=line.row_index, tier="无匹配",
                           explanation="库中无该品类历史报价，需发起新询价")
    lt_tokens = _tokens(_line_text(line))
    scored = []
    for c, t_ps, t_cp in prepared:
        s = max(_token_similarity(lt_tokens, t_ps),
                _token_similarity(lt_tokens, t_cp))
        scored.append((c, s))
    exact = [
        c for c, s in scored
        if s >= 0.5 and _brand_equal(line.brand, c["brand"])
        and _compatible_specs(line.spec, c["spec"])
    ]
    similar = [c for c, s in scored if s >= 0.25]

    def _by_recent(lst):
        # 日期字符串降序（新报价优先），供后续稳定排序作次级键
        return sorted(lst, key=lambda c: c["quote_date"] or "", reverse=True)

    prefer = lambda lst: sorted(
        _by_recent(lst),
        key=lambda c: (not is_ba_summary(c), c["price_status"] != "成交价"),
    )[0]

    def basis_of(lst):
        seen, parts = set(), []
        for c in sorted(_by_recent(lst),
                        key=lambda x: (not is_ba_summary(x), x["price_status"] != "成交价")):
            proj = c.get("item_project") or c["project_code"]
            key = (proj, c["supplier"], c["price_status"])
            if key not in seen:
                seen.add(key)
                parts.append(f"{proj}/{c['supplier']}/{c['quote_date'] or '?'}/{c['price_status']}")
            if len(parts) >= 3:
                break
        return "；".join(parts)

    if exact:
        best = prefer(exact)
        log.debug("行 %d：精确匹配 %d 条候选，建议价 %s（品类 %s）",
                  line.row_index, len(exact), best["unit_price"], cat)
        return MatchResult(line.row_index, "精确匹配", suggested_price=best["unit_price"],
                           currency=(best["currency"] or "币种未标注").strip().upper(),
                           quote_item_ids=[best["id"]],
                           basis=basis_of([best]),
                           explanation="同品类同品牌规格相近，BA汇总及成交价优先")
    if similar:
        agg, used = _aggregate_prices(similar)
        source_rows = used or similar
        brands = {c["brand"] for c in source_rows if c["brand"]}
        diffs = []
        if line.brand and brands and not any(_brand_equal(line.brand, b) for b in brands):
            diffs.append(f"品牌差异：清单 {line.brand} vs 历史 {'/'.join(list(brands)[:3])}")
        return MatchResult(line.row_index, "相似匹配", **agg,
                           quote_item_ids=[c["id"] for c in source_rows],
                           basis=basis_of(source_rows),
                           explanation="；".join(filter(None, diffs + ["同品类，品牌/规格存在差异"])))
    refs = sorted(scored, key=lambda cs: -cs[1])[:WEAK_TOP_K]
    refs = [c for c, _ in refs]
    agg, used = _aggregate_prices(refs)
    source_rows = used or refs
    return MatchResult(line.row_index, "弱匹配", **agg,
                       quote_item_ids=[c["id"] for c in source_rows],
                       basis=basis_of(source_rows),
                       explanation="仅品类相同，价格区间跨度大，务必人工判断")


def match_line(conn, line, client=None) -> MatchResult:
    cat = guess_category(conn, line, client)
    prepared = _prepare_candidates(conn, cat) if cat else []
    return _match_with_candidates(line, cat, prepared)


def match_batch(conn, client, lines) -> list:
    cats = [r[0] for r in conn.execute(
        "SELECT DISTINCT category FROM quote_items WHERE category IS NOT NULL")]
    cat_tokens = {c: _tokens(c) for c in cats}
    guessed = [_rule_category(ln, cats, cat_tokens) for ln in lines]
    if client is not None:
        unknown_keys = list(dict.fromkeys(
            (ln.category, ln.product, ln.spec)
            for ln, cat in zip(lines, guessed)
            if cat is None and (ln.category or ln.product or ln.spec)))
        if unknown_keys:
            llm_map = _llm_categories_batch(conn, client, cats, unknown_keys)
            guessed = [
                cat if cat is not None else llm_map.get((ln.category, ln.product, ln.spec))
                for ln, cat in zip(lines, guessed)]
    cand_cache = {}
    results = []
    for ln, cat in zip(lines, guessed):
        if cat and cat not in cand_cache:
            cand_cache[cat] = _prepare_candidates(conn, cat)
        results.append(_match_with_candidates(ln, cat, cand_cache.get(cat, [])))
    dist = Counter(m.tier for m in results)
    log.info("清单匹配完成：%d 行（%s）", len(results),
             " ".join(f"{k} {v}" for k, v in dist.items()) or "空")
    return results
