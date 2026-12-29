"""首页三个固定问题：按原始范围取数，完整分组后分页，不调用模型删行。"""
from collections import Counter, defaultdict
import re

from ..pricing import has_price, is_summary
from .retriever import QueryFilter

ACTIONS = ("各家报价对比", "最低成交价是多少", "价格区间是多少")
DETAIL = "价格明细"
LATEST = "最新记录"
RAW = "检索原始记录"
LABELS = {"7-Axis": "七轴", "Sealing": "涂胶", "Roller bed": "滚床", "Robot": "机器人",
          "Tooling": "工具刀具", "Cable": "线缆", "Laser": "激光", "Hoist": "吊具",
          "Welding Gun": "焊枪", "Tool Changer": "换枪盘"}
OFFERS = ("本次报价", "历史报价")
DEAL = "成交价"
STATUSES = (*OFFERS, DEAL, "预估价", "未标注")
PAGE_SIZE = 24


def label(name):
    return LABELS.get(name, re.sub(r"^.+?\s+(?=[一-龥])", "", name))


def _norm(s):
    return " ".join((s or "").casefold().split())


def resolve(question, projects, categories, project, category, status):
    """仅精确识别项目、品类和操作，保留其他限定条件给自由提问。"""
    q = question.strip().rstrip("?？").strip()
    action = next((a for a in ACTIONS if q.endswith(a)), None)
    if not action or (status and (status != DEAL or action != ACTIONS[1])):
        return None
    topic = _norm(q[:-len(action)])
    prefixes = [(_norm(p), p) for p in ([project] if project else projects) if p]
    aliases = defaultdict(set)
    for cat in ([category] if category else categories):
        if cat:
            for name in (cat, label(cat), cat.removesuffix(" " + label(cat))):
                aliases[_norm(name)].add(cat)
    matches = set()
    for prefix, p in [("", project), *prefixes]:
        if prefix and topic != prefix and not topic.startswith(prefix + " "):
            continue
        rest = topic[len(prefix):].strip()
        if not rest and (category or p):
            matches.add((p, category))
        for cat in aliases.get(rest, ()):
            matches.add((p, cat))
    if len(matches) != 1:
        return None
    p, cat = matches.pop()
    return action, QueryFilter(projects=[p] if p else None, categories=[cat] if cat else None,
                               exact_project=True)


def _key(row):
    """规格、单位、税别等缺失时只列原记录。不同状态、型号和品类不混算。"""
    if row["price_status"] not in (*OFFERS, DEAL) or not has_price(row) or is_summary(row):
        return None
    dims = tuple(_norm(row[k]) for k in ("category", "product_name", "spec", "unit", "currency"))
    if not all(dims) or row["tax_included"] not in (0, 1):
        return None
    return (row["price_status"], *dims, row["tax_included"], _norm(row["model"]))


def _money(price):
    return f"{price:,.6f}".rstrip("0").rstrip(".")


def _cell(value):
    return " ".join(str(value or "—").split()).replace("|", "｜")


def _conclusion(action, counts, vendors, offers, bands):
    total = sum(counts.values())
    if not total:
        return "当前查询条件下没有找到对应的历史记录。"
    if action == RAW:
        return "以下为筛选前的候选记录，含未复核或不符合采购对象的明细，仅供核对，不作价格推荐。"
    if action == DETAIL:
        return "已按提问条件列出价格明细。"
    if action == ACTIONS[0]:
        if not sum(counts[s] for s in OFFERS):
            if len(vendors) == 1 and counts[DEAL] == total:
                return f"仅有 1 家供应商的 {total} 条成交记录，无法对比各家报价。"
            return "没有本次报价或历史报价，以下列出该范围已有记录。"
        if len(offers) < 2:
            return f"有报价的已知供应商共 {len(offers)} 家，无法对比各家报价。"
        if not bands:
            return f"{len(offers)} 家供应商有报价，未找到同口径的多家报价。"
        return f"{len(offers)} 家供应商有报价，{bands} 组可按相同口径比较。"
    if action == ACTIONS[1]:
        if not counts[DEAL]:
            return "没有成交记录，以下列出该范围已有记录。"
        if not bands:
            return "有成交记录，缺少可比较的同口径单价，以下逐笔列出。"
        return f"共 {bands} 组可分别查看最低成交价。"
    if not bands:
        return "没有两笔同口径的有效单价，以下逐笔列出。"
    return f"共 {bands} 组价格区间，报价和成交价分开统计。"


def prepare(rows, action):
    """输入按日期倒序。先用原值分组，脱敏和分页不改变分组或排序。"""
    counts, vendors, offers = Counter(), set(), set()
    buckets = defaultdict(list)
    for row in rows:
        status = row["price_status"] or "未标注"
        counts[status] += 1
        if row["supplier"]:
            vendors.add(row["supplier"])
            if status in OFFERS:
                offers.add(row["supplier"])
        key = _key(row) if action in ACTIONS else None
        if action == ACTIONS[0] and not row["supplier"]:
            key = None
        buckets[key].append(row)

    # 可比较组在前，其余按价格类型保留。每个源行均能翻页访问，包括重复价格。
    compare, lowest = action == ACTIONS[0], action == ACTIONS[1]
    priority = (DEAL, *OFFERS, "预估价", "未标注") if lowest else STATUSES
    ranked, rest = [], []
    for key, items in buckets.items():
        valid = key and (not lowest or key[0] == DEAL) and (not compare or key[0] in OFFERS)
        if valid and compare:
            valid = len({r["supplier"] for r in items if r["supplier"]}) >= 2
        if valid and (lowest or len(items) > 1):
            ranked.append(sorted(items, key=lambda r: r["unit_price"]))
        else:
            rest.extend(items)

    def rank(row):
        s = row["price_status"]
        return priority.index(s) if s in priority else len(priority)

    ranked.sort(key=lambda items: (rank(items[0]), -len(items)))
    rest.sort(key=lambda r: (rank(r), not has_price(r), is_summary(r)))
    if action == LATEST:
        rest.sort(key=lambda r: r["quote_date"] or "", reverse=True)
    ordered = [(i, r) for i, items in enumerate(ranked, 1) for r in items]
    ordered.extend((0, r) for r in rest)
    return counts, vendors, offers, ranked, ordered


def _line(r, scope, privacy, group):
    tax = {0: "未税", 1: "含税"}.get(r["tax_included"], "税别未知")
    amount = "—"
    if r["unit_price"] is not None:
        amount = _money(r["unit_price"]) + " " + (r["currency"] or "币种未知")
        amount += ("/" + r["unit"] if r["unit"] else "") + " " + tax
    product = " · ".join(dict.fromkeys(v for v in (r["product_name"], r["spec"], r["model"]) if v))
    if is_summary(r):
        product = "汇总项 · " + product
    cells = []
    if not scope.projects and not privacy:
        cells.append(r["item_project"] or r["project_code"])
    if not scope.categories:
        cells.append(r["category"])
    cells.extend([r["supplier"], r.get("brand"), product, amount,
                  (r["price_status"] or "未标注") + " " + (r["quote_date"] or "")[:10]])
    if group is not None:
        cells.append(group or "—")
    cells.append(f"[来源:{r['source_label']}]")
    return " | ".join(map(_cell, cells))


def render(prepared, action, scope, privacy, page):
    counts, vendors, offers, ranked, ordered = prepared
    compare, lowest = action == ACTIONS[0], action == ACTIONS[1]
    aliases = {}
    if privacy:
        for _, row in ordered:
            name = row["supplier"]
            if name and name not in aliases:
                n = len(aliases)
                aliases[name] = "供应商 " + (chr(65 + n) if n < 26 else str(n + 1))

    def price(row):
        if has_price(row):
            return privacy.price(row["unit_price"]) if privacy else row["unit_price"]

    total = len(ordered)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    start, stop = page * PAGE_SIZE, (page + 1) * PAGE_SIZE
    selected, shown, groups, lines = [], [], [], []
    headline = _conclusion(action, counts, vendors, offers, len(ranked))
    if action == LATEST and total:
        newest = (ordered[0][1]["quote_date"] or "")[:10]
        headline = f"最新记录日期为 {newest}，按日期从新到旧列出。" if newest else "记录均未标注日期，无法确定最新一笔。"
    bands = {}
    for offset, (number, row) in enumerate(ordered[start:stop], start + 1):
        if number and number not in bands:
            items = ranked[number - 1]
            lo, hi = items[0], items[-1]
            low, high = price(lo), price(hi)
            unit = _cell(lo["currency"]) + "/" + _cell(lo["unit"])
            if action == ACTIONS[2]:
                band = f"{_money(low)}–{_money(high)} {unit}"
            else:
                who = aliases.get(lo["supplier"], lo["supplier"]) or "供应商未标注"
                band = f"{_cell(who)} · {_money(low)} {unit}"
                if len(items) > 1 and items[1]["unit_price"] == lo["unit_price"]:
                    band += "（并列）"
            groups.append(dict(number=number, min=low, max=high, count=len(items),
                               currency=lo["currency"], status=lo["price_status"],
                               min_key=lo["uid"], max_key=hi["uid"]))
            if number == 1 and len(ranked) == 1:
                headline += " " + band + "。"
            bands[number] = f"第 {number} 组 · {band}"
        r = privacy.model_row(row) if privacy else dict(row)
        r.update(supplier=aliases.get(row["supplier"], row["supplier"]),
                 unit_price=price(row), source_label=f"记录 {offset}")
        shown.append(row)
        selected.append(r)
        lines.append(_line(r, scope, privacy, bands.get(number, "") if ranked else None))

    text = [f"**{headline}**"]
    if total:
        text.append(f"共 {total} 条，已知供应商 {len(vendors)} 家。"
                    + " · ".join(f"{s} {counts[s]} 条" for s in STATUSES if counts[s]))
        if action in (DETAIL, LATEST) and 1 < len(vendors) <= PAGE_SIZE:
            text.append("涉及供应商有 " + "、".join(sorted(_cell(aliases.get(s, s)) for s in vendors)) + "。")
        if action in ACTIONS:
            text.append("按品类、产品、规格、型号、单位、币种、税别及价格类型分组。"
                        "缺关键字段、汇总项、无效单价、预估价和未标注记录仅展示。")
        headers = (["项目"] if not scope.projects and not privacy else [])
        if not scope.categories:
            headers.append("品类")
        headers.extend(["供应商", "品牌", "产品 / 规格", "单价", "状态 · 日期"])
        if ranked:
            headers.append("同组最低报价" if compare else "同组最低成交价" if lowest else "同组区间")
        headers.append("来源")
        text.extend(["", " | ".join(headers), " | ".join(["---"] * len(headers)), *lines])
        if pages > 1:
            text.append(f"\n第 {page + 1} / {pages} 页 · 第 {start + 1}–{min(stop, total)} 条，共 {total} 条。")
    overview = dict(action=action, page=page, pages=pages, page_size=PAGE_SIZE,
                    statuses=dict(counts), group_count=len(ranked), supplier_count=len(vendors),
                    offer_supplier_count=len(offers))
    return "\n".join(text), overview, groups, shown, selected
