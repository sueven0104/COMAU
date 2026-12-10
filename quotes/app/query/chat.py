"""对话编排：意图解析 → SQL 检索 → 关键词扩展兜底 → 品类兜底 → 语义兜底 → 相关性过滤 → 带溯源汇总。"""
from collections import defaultdict
from dataclasses import replace
import logging
import re
from datetime import date
from itertools import batched, chain
from operator import itemgetter
from statistics import median

from .. import db, masking, pricing
from . import retriever
from .embeddings import semantic_search

log = logging.getLogger(__name__)

SYSTEM_INTENT = """把用户关于历史采购/报价的问题转成 JSON 查询条件。字段：
categories(品类列表), suppliers(供应商列表), projects(项目代号列表),
date_from, date_to("YYYY-MM-DD"或null), price_status("成交价/本次报价/历史报价/预估价"或null),
keyword(自由文本关键词或null；复合设备名词要拆成独立词以空格分隔，如"清洗胶泵"→"清洗 胶泵"，
因为数据描述里这些词往往是分开出现的，整词匹配会漏掉数据；普通型号代码原样放入),
material(用户明确查询 SAP 物料号时原样填入，不重复放入 keyword；否则 null),
metrics(["count","min","max","median","table","supplier_compare"]中若干)。
问明细条数时填 count；问最低、最高或中位价时填对应指标；
明确比较多家供应商时填 supplier_compare。报价事件次数与明细条数含义不同。
“历史报价明细”可泛指库内报价记录，只有用户明确指定价格状态时才设置 price_status。
显式给出的项目、型号、供应商、时间范围须保留；不要用相似型号替换指定型号。
price_status 仅在用户明确说出"成交价/本次报价/历史报价/预估价"等状态词时才设置，
否则一律 null（不要自行猜测价格状态，否则会漏掉其他状态的数据）。
供应商或项目使用带【】的替代标识时，须原样填入对应字段。
今天是{today}。只输出 JSON。

知识库当前可选值（用户口语词必须映射到其中最接近的标准值，
如"七轴"→"7-Axis"、"涂胶"→"Sealing 涂胶"、"BE22/BE13"→清单内对应项目；
映射不上则该字段置 null，并把原词放进 keyword）：
{vocab}"""

SYSTEM_ANSWER = """你是采购报价分析助手。用一到两句说明已给出记录的适用范围或规格差异。
型号、尺寸和数量只可按输入证据原文引用。
金额、币种、统计数字和来源由页面展示。说明里不要报价格、统计数字、表格或链接。
证据不足时说明需要人工核对。只依据输入中的记录，不推断缺失信息。"""

# 展示优先级：成交价最可信，未标注最次
STATUS_PRIORITY = {"成交价": 0, "本次报价": 1, "历史报价": 2, "预估价": 3, "未标注": 4}

# 最终输出前的相关性识别：兜底检索（品类归一/语义）会把相近品类整包数据带回来，
# 排序又偏向有价行，无关项目容易混进最终表格，展示前做一次 LLM 识别剔除
SYSTEM_RELEVANCE = """判断检索行与问题的相关性，找出明显无关的行。只输出JSON:
{"irrelevant":[行号,...]}，行号从1开始。
规则：只删与问题明显无关的行（如问题问七轴，行是涂胶设备）；拿不准的一律保留；
全部相关输出空数组 []。"""

TABLE_ROWS = 24   # 喂给模型的行上限：足够挑出前 8 行，同时避免超长 prompt
ANSWER_ROWS = 8   # 回答中表格行数上限（与 SYSTEM_ANSWER 中的约束保持一致）
PROD_CLIP = 40    # 产品/规格单元格字数上限：超长配置描述会撑爆表格
MATERIAL_CLIP = 22  # SAP Material 物料号字数上限
FILE_CLIP = 24    # 来源文件名字数上限
SUPPLIER_CLIP = 16  # 供应商字数上限：全称过长会挤占表格宽度
# 汇总行特征词：这类行是整包/区域合计，单价与单台设备不可比，
# 混入统计会让"最低价"失真（如 99 元的区域小计），展示时降权、统计时剔除
_is_summary = pricing.is_summary
_has_price = pricing.has_price


def _fmt_num(v) -> str:
    """显示历史单价的有效小数，并加千分位。"""
    if v is None:
        return "—"
    return f"{float(v):,.8f}".rstrip("0").rstrip(".")

def _fmt_price(r) -> str:
    """单价+币种+含税压成一格，避免表格列数膨胀；币种缺失时不占位。"""
    if r.get("unit_price") is None:
        return "—"
    tax = {True: "含税", False: "未税"}.get(r.get("tax_included"), "税不明")
    return " ".join(filter(None, [_fmt_num(r["unit_price"]),
                                  r.get("currency") or "", tax, pricing.normalize_unit(r.get("unit"))]))

def _fmt_status(r) -> str:
    """报价按月展示，SAP 采购保留订单日期以便核对。"""
    d = (r.get("quote_date") or "")[:10 if r.get("origin") == "sap" else 7]
    return f"{r.get('price_status') or '未标注'}{' ' + d if d else ''}"

def _clip(s, n) -> str:
    """截断过长文本：整段配置描述会撑爆表格单元格，保留前缀已足够定位。"""
    s = str(s or "").strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"

def _fmt_cite(r) -> str:
    if r.get("source_label"):
        return f"[来源:{r['source_label']}]"
    name = _clip((r.get("source_path") or "").replace("\\", "/").split("/")[-1], FILE_CLIP)
    inner = f"{name} {r.get('source_location') or ''}".strip()
    return f"[来源:{inner}]"

def _fmt_rows(rows) -> tuple:
    """按目标表格列预格式化，返回 (表头, 数据行文本)。

    模型只需照抄，不必自己从长串字段里挑列，这是减少冗余输出的关键。
    跨项目查询时才补"项目"列，单项目查询保持表格精简。
    """
    multi_proj = len({(r.get("item_project") or r.get("project_code")) for r in rows}) > 1
    show_material = any(r.get("origin") == "sap" for r in rows)
    header = ("项目 | " if multi_proj else "") + \
        ("物料号 | " if show_material else "") + \
        "供应商 | 产品/规格 | 单价 | 状态·日期 | 来源"
    lines = []
    for r in rows:
        prod = _clip(f"{r.get('product_name') or ''} {r.get('spec') or ''}", PROD_CLIP) or "—"
        material = _clip(r.get("model"), MATERIAL_CLIP) if r.get("origin") == "sap" else None
        cells = ([(r.get("item_project") or r.get("project_code") or "—")] if multi_proj else []) + \
            ([material or "—"] if show_material else []) + [
            _clip(r.get("supplier"), SUPPLIER_CLIP) or "—", prod,
            _fmt_price(r), _fmt_status(r), _fmt_cite(r)]
        lines.append(" | ".join(cells))
    return header, "\n".join(lines)

def _rel_score(r, terms) -> int:
    """行与关键词的相关性：命中词数加权求和。产品名权重最高（最能代表条目），
    规格与品牌次之；大小写不敏感（兼容英文品牌词）。"""
    name = (r.get("product_name") or "").lower()
    spec = (r.get("spec") or "").lower()
    brand = (r.get("brand") or "").lower()
    model = (r.get("model") or "").lower()  # SAP Material 物料号
    score = 0
    for t in terms:
        t = t.lower()
        if t in name:
            score += 2
        if t in spec:
            score += 1
        if t in brand:
            score += 1
        if t in model:
            score += 2
    return score

def _rank(rows, terms=()) -> list:
    """排序：与关键词更相关 > 有价格 > 非汇总行 > 有供应商 > 成交价 > 日期新。

    相关性放最前：兜底检索（关键词扩展/品类）会拉回宽结果集，比价的行未必是
    用户问的行（如问"清洗胶泵"，涂胶泵有价但不及清洗机相关）；无关键词或全部
    0 分时退化为原有的比价性排序，行为与旧版一致。

    真实库里无价格的子件行（减速机/拖链等）与区域小计行占比很高，不降权会占满
    表格前几行，导致回答看不出重点；先按可比价性排序，模型取前 N 行即最有价值的数据。
    """
    by_date = sorted(rows, key=lambda r: r.get("quote_date") or "", reverse=True)
    return sorted(by_date, key=lambda r: (
        -_rel_score(r, terms),
        0 if _has_price(r) else 1,
        1 if _is_summary(r) else 0,
        0 if r.get("supplier") else 1,
        STATUS_PRIORITY.get(r.get("price_status") or "未标注", 9)))

def _display_key(row):
    return (row.get("supplier"), row.get("product_name"), row.get("unit_price"),
            pricing.price_key(row), row.get("item_project") or row.get("project_code"),
            row.get("spec"), row.get("model"), row.get("price_status"), row.get("quote_date"))


def _query_rows(conn, filters):
    """空结果可直接判定；非空结果逐行读取，避免整库明细常驻内存。"""
    records = iter(retriever.iter_search(conn, filters))
    first = next(records, None)
    return chain((first,), records) if first is not None else ()


def _summarize(rows, rel_terms, privacy, by_supplier=False, distinct_key=_display_key):
    counts = {"quote": 0, "sap": 0}
    groups, candidates = defaultdict(list), []
    for page in batched(rows, 512):
        chunk = []
        for record in page:
            row = dict(record)
            if privacy:
                row["unit_price"] = privacy.price(row["unit_price"])
            counts[row.get("origin", "quote")] += 1
            chunk.append(row)
            if pricing.comparable(row):
                key = pricing.price_key(row)
                supplier = row.get("supplier")
                if by_supplier:
                    key = (*key, supplier)
                groups[key].append((
                    row["unit_price"], row.get("uid", str(row["id"])),
                    row["id"], row.get("source_path"), row.get("source_location"),
                    row.get("source_version"), row.get("product_name"),
                    row.get("item_project") or row.get("project_code"), supplier,
                    _fmt_status(row), (row.get("quote_date") or "")[:10]))
        candidates = _first_distinct(_rank(candidates + chunk, rel_terms), TABLE_ROWS, distinct_key)
    return counts, groups, candidates


def _price_summaries(groups, masked=False, supplier_label=lambda name: name):
    summaries = []
    for (currency, unit, tax, *supplier), values in sorted(groups.items(), key=lambda group: str(group[0])):
        values.sort(key=lambda row: (row[0], row[1]))
        middle = (len(values) - 1) // 2
        median_rows = values[middle:len(values) // 2 + 1]
        summary = {"currency": currency, "unit": unit, "tax_included": tax, "count": len(values)}
        dates = [row[-1] for row in values if row[-1]]
        if dates:
            summary.update(first_date=min(dates), last_date=max(dates))
        if supplier:
            summary["supplier"] = supplier_label(supplier[0]) or "供应商未标注"
        for key, evidence in (("min", [values[0]]), ("median", median_rows), ("max", [values[-1]])):
            summary[key] = {
                "amount": median([row[0] for row in evidence]),
                "sources": [{
                    "uid": uid, "item_id": item_id, "source_path": path,
                    "source_location": location, "source_version": version, "amount": value,
                    "product": masking.redact_amounts(product) if masked else product,
                    "project": project, "supplier": supplier_label(name),
                    "status": status,
                } for value, uid, item_id, path, location, version, product, project, name, status, _date
                    in evidence],
            }
        summaries.append(summary)
    return summaries


def _first_distinct(rows, limit, key):
    selected = {}
    for row in rows:
        selected.setdefault(key(row), row)
        if len(selected) == limit:
            break
    return list(selected.values())

def _vocabulary(conn):
    cats = [r[0] for r in conn.execute(
        "SELECT DISTINCT category FROM (" + db.ALL_ITEMS_SQL + ") v WHERE category IS NOT NULL")]
    sups = [r[0] for r in conn.execute(
        "SELECT DISTINCT supplier FROM (" + db.ALL_ITEMS_SQL + ") v "
        "WHERE supplier IS NOT NULL")]
    projs = db.project_names(conn)
    return cats, sups, projs

def _vocab(cats, sups, projs):
    return (f"品类：{'、'.join(cats)}\n"
            f"供应商：{'、'.join(sups)}\n"
            f"项目：{'、'.join(p for p in projs if p)}")

def _keyword_fallback(conn, client, question: str, filters, privacy=None) -> tuple:
    """关键词 0 命中时的扩展兜底：复合设备名（如"清洗胶泵"）在数据里往往是拆散的
    写法（"清洗机"、"胶管清洗"、"双组份清洗"），整词 LIKE 永远匹配不上。
    让 LLM 生成库中可能逐字出现的同义/成分词后 OR 重查（多词空格分隔即 OR）。
    返回 (命中行, 扩展词列表)，扩展词供相关性排序使用。"""
    try:
        # 限定数量与字数：开放式枚举下本地小模型（temperature=0）会无限生成直至撑满上下文
        out = client.chat_json(
            "把搜索关键词扩展为若干个可能逐字出现在采购报价数据中的搜索词："
            "同义词、用途词、部件词、把复合设备名拆开的成分词"
            "（如\"清洗胶泵\"→\"清洗\"、\"清洗机\"、\"胶泵\"）。"
            "最多 8 个，每个不超过 6 个字。"
            '只输出JSON:{"terms":["..."]}；无合适词则输出空数组。',
            f"关键词：{masking.redact_amounts(privacy.hide(filters.keyword)) if privacy else filters.keyword}\n问题：{question}")
        terms = [str(t).strip() for t in (out.get("terms") or []) if str(t).strip()]
    except Exception as e:
        log.warning("关键词扩展兜底失败：%s", e)
        return [], []
    if privacy:
        terms = [privacy.restore(t) for t in terms]
    if not terms:
        log.debug("关键词扩展未产出可用词")
        return [], []
    log.info("关键词扩展：%r → %s 后重查", filters.keyword, terms)
    rows = _query_rows(conn, replace(filters, keyword=" ".join(terms)))
    return rows, terms

def _category_fallback(conn, client, question: str, cats: list, filters, privacy=None) -> list:
    """0 命中时的品类兜底：让 LLM 把口语品类词归一到库内标准品类后重查。"""
    if not cats:
        return []
    try:
        out = client.chat_json(
            "从品类列表中为问题选择最相关的若干品类，只输出JSON:"
            "{\"categories\":[\"...\"]}；无合适则输出空数组。",
            f"品类列表：{'、'.join(cats)}\n问题：{question}")
        cs = [c for c in (out.get("categories") or []) if c in cats]
    except Exception as e:
        log.warning("品类兜底失败：%s", e)
        return []
    if privacy:
        cs = [privacy.restore(c) for c in cs]
    if not cs:
        log.debug("品类兜底未选出合适品类")
        return []
    log.info("品类兜底：口语词归一为 %s 后重查", cs)
    return _query_rows(conn, replace(filters, categories=cs, keyword=None))

def _filter_irrelevant(client, question: str, cands: list) -> list:
    """最终输出前的相关性过滤：LLM 识别 cands 中与问题无关的行并剔除。

    只作用于将要展示的行；识别失败时保留全部（宁可多展示也不误删）。
    单行结果没有筛选意义，直接跳过。
    """
    if len(cands) < 2:
        return cands
    lines = []
    for i, r in enumerate(cands, 1):
        prod = _clip(f"{r.get('product_name') or ''} {r.get('spec') or ''}", PROD_CLIP) or "—"
        lines.append(f"{i}. {r.get('item_project') or r.get('project_code') or '—'} | "
                     f"{_clip(r.get('supplier'), SUPPLIER_CLIP) or '—'} | "
                     f"{prod} | {_fmt_status(r)}")
    try:
        out = client.chat_json(SYSTEM_RELEVANCE,
                               f"问题：{question}\n检索行：\n" + "\n".join(lines))
        raw = (out.get("irrelevant") or []) if isinstance(out, dict) else []
        bad = set()
        for x in raw:
            try:
                idx = int(x)
            except (TypeError, ValueError):
                continue
            if 1 <= idx <= len(cands):
                bad.add(idx)
    except Exception as e:
        log.warning("相关性过滤失败，保留全部 %d 行：%s", len(cands), e)
        return cands
    kept = [r for i, r in enumerate(cands, 1) if i not in bad]
    if bad:
        log.info("相关性过滤：展示前剔除 %d 条无关行", len(cands) - len(kept))
    return kept

def _followups(filters, metrics, latest_date=None):
    if metrics == ["count"] or not (filters.categories or filters.keyword or filters.material):
        return []
    # 结果展示可使用脱敏值，续查条件必须保留实际检索值。
    query = {key: value for key, value in vars(filters).items() if value}
    query["metrics"] = metrics
    actions = []
    if filters.material and latest_date:
        year = latest_date[:4]
        start = max(filters.date_from or "", year + "-01-01")
        end = min(filters.date_to or year + "-12-31", year + "-12-31")
        if (filters.date_from, filters.date_to) != (start, end):
            actions.append({"label": "最近成交年份", "description": f"查看 {year} 年范围内的成交明细",
                            "query": dict(query, date_from=start, date_to=end)})
        if (filters.date_from, filters.date_to) != (latest_date, latest_date):
            actions.append({"label": "最近采购日", "description": f"查看 {latest_date} 的采购记录",
                            "query": dict(query, date_from=latest_date, date_to=latest_date,
                                          metrics=["table"])})
    if filters.projects:
        project = "、".join(filters.projects)
        across = {key: value for key, value in query.items() if key != "projects"}
        actions.append({"label": "跨项目查同款", "description": f"移除 {project} 项目限制，保留其他条件",
                        "query": across})
    if not filters.material and filters.price_status != "成交价":
        description = f"将价格状态由{filters.price_status}改为成交价" if filters.price_status else "增加成交价条件，保留其他条件"
        actions.append({"label": "只看成交价", "description": description,
                        "query": dict(query, price_status="成交价")})
    return actions


def answer_question(conn, client, question: str, on_delta=None, on_meta=None,
                    explicit_query=None) -> dict:
    """回答问题。on_delta 流式回调答案增量；on_meta 在检索完成、生成开始前
    回调命中数与溯源信息，便于前端提前展示表格和溯源按钮。"""
    log.info("收到提问：%s", question)
    local_material = explicit_query and explicit_query.get("material") and client is None
    cats, suppliers, projects = ([], [], []) if local_material else _vocabulary(conn)
    known_categories = {c.casefold() for c in cats}
    display = masking.DisplayMask()
    privacy = masking.QueryNames(suppliers, projects, display) if display.enabled else None
    if privacy:
        question = masking.redact_amounts(privacy.hide(question))
        # 只提供本次问题实际提到的标识，避免每次外发完整业务词表。
        suppliers = privacy.mentioned(suppliers, question)
        projects = privacy.mentioned(projects, question)
        cats = [privacy.hide(c) for c in cats]
    intent = explicit_query
    if intent is None:
        intent = client.chat_json(
            SYSTEM_INTENT.format(today=date.today().isoformat(), vocab=_vocab(cats, suppliers, projects)),
            question)
    f = retriever.filter_from_dict(intent)
    if privacy:
        for field in ("suppliers", "projects", "categories"):
            values = getattr(f, field)
            if values:
                setattr(f, field, [privacy.restore(v) for v in values])
        if f.keyword:
            f.keyword = privacy.restore(f.keyword)
    rows = _query_rows(conn, f)
    latest_date = None
    if f.material and rows:
        # _query_rows returns newest first, including when other filters are applied.
        first = next(rows)
        latest_date = (first["quote_date"] or "")[:10]
        rows = chain((first,), rows)
    approximate = not f.material and len((f.keyword or "").split()) > 1
    rel_terms = [t for t in re.split(r"\s+", (f.keyword or "").strip()) if t]
    if explicit_query is None and not f.material and not rows and f.keyword:  # 关键词兜底：复合词整词匹配不上（拆成分词重查）
        approximate = True
        rows, kw_terms = _keyword_fallback(conn, client, question, f, privacy)
        rel_terms += [t for t in kw_terms if t not in rel_terms]
    # 已经识别为库内标准品类时保留它；只有无法识别的品类才允许重新归类。
    known = [c for c in f.categories or [] if c.casefold() in known_categories]
    scope = replace(f, keyword=None, categories=known or None)
    if explicit_query is None and not f.material and not rows and not known:
        approximate = True
        rows = _category_fallback(conn, client, question, cats, scope, privacy)
    if explicit_query is None and not f.material and not rows:
        approximate = True
        try:
            query = privacy.embedding_text(question) if privacy else question
            rows = semantic_search(conn, client, query, scope=scope,
                                   redact=privacy.embedding_text if privacy else None)
        except Exception as e:
            log.warning("语义检索失败：%s", e)
            rows = []
    raw_metrics = intent.get("metrics")
    metrics = [m for m in ("count", "min", "max", "median", "table", "supplier_compare")
               if isinstance(raw_metrics, list) and m in raw_metrics]
    by_supplier = "supplier_compare" in metrics
    filters = {key: (masking.redact_amounts(value) if privacy and key == "keyword" else value)
               for key in ("categories", "suppliers", "projects", "date_from", "date_to",
                           "price_status", "material", "keyword") if (value := getattr(f, key))}
    followups = []
    # 只在浏览器可保留原有条件时提供结构化续查，避免把遮蔽值当作过滤条件。
    if not privacy or (not f.suppliers and filters.get("keyword") == f.keyword):
        followups = _followups(f, metrics, latest_date)
    counts, groups, candidates = _summarize(rows, rel_terms, privacy, by_supplier,
                                           itemgetter("uid") if f.material else _display_key)
    count = sum(counts.values())
    if not count:
        if privacy and "suppliers" in filters:
            filters["suppliers"] = [masking.mask_supplier(name, True) for name in f.suppliers]
        result = {"matched_count": 0, "compared_count": 0, "price_summaries": [],
                  "evidence_rows": [], "citations": [], "query_filters": filters, "metrics": metrics,
                  "masked": display.enabled}
        answer = "当前查询条件下没有找到对应的历史记录。"
        if on_meta:
            on_meta(result)
        if on_delta:
            on_delta(answer)
        return {"answer": answer, **result}
    # 本地引用保留原路径，模型只看到替代标识。
    if f.material:
        shown = candidates
        selected = [privacy.model_row(row) for row in shown] if privacy else shown
    elif privacy:
        protected = [privacy.model_row(r) for r in candidates]
        selected = _filter_irrelevant(client, question, protected)
        by_uid = {r.get("uid", r["id"]): r for r in candidates}
        shown = [by_uid[r.get("uid", r["id"])] for r in selected]
    else:
        selected = shown = _filter_irrelevant(client, question, candidates)
    narrowed = approximate or len(shown) != len(candidates)
    if narrowed:
        _, groups, _ = _summarize(shown, (), None, by_supplier)
    # Use the same display label in the chart, evidence and copied results.
    names = {row[8] for group in groups.values() for row in group if row[8]}
    names.update(row["supplier"] for row in shown if row.get("supplier"))
    if privacy and f.material:
        names.update(row[0] for row in conn.execute(
            "SELECT DISTINCT vendor_name FROM sap_po_items WHERE material = ? COLLATE NOCASE",
            (f.material,)) if row[0])
    names.update(f.suppliers or ())
    aliases = {name: f"供应商 {index}" for index, name in enumerate(sorted(names), 1)}

    def supplier_label(name):
        return aliases.get(name, "供应商未标注") if privacy else name

    if privacy and "suppliers" in filters:
        filters["suppliers"] = [supplier_label(name) for name in f.suppliers]
    summaries = _price_summaries(groups, display.enabled, supplier_label)
    compared_count = sum(group["count"] for group in summaries)
    stats_txt = f"初步命中 {count} 条，参与比价 {compared_count} 条"
    if narrowed:
        stats_txt += "（限已筛选候选）"
    if not summaries:
        stats_txt += "。当前范围内没有可用于比价的单价。"
    for group in summaries:
        dimensions = " ".join((group["currency"], group["unit"] or "单位未标注",
                               pricing.tax_label(group["tax_included"])))
        stats_txt += (f"；{dimensions} 最低 {_fmt_num(group['min']['amount'])} / "
                      f"中位 {_fmt_num(group['median']['amount'])} / "
                      f"最高 {_fmt_num(group['max']['amount'])}")
    visible = shown[:ANSWER_ROWS]
    model_rows = [dict(row, source_label=f"记录 {i}")
                  for i, row in enumerate(selected[:ANSWER_ROWS], 1)] if privacy else visible
    header, table = _fmt_rows(model_rows)
    citations = [{"uid": r.get("uid"), "item_id": r["id"], "source_path": r.get("source_path"),
                  "source_location": r.get("source_location"), "source_version": r.get("source_version"),
                  "model_citation": _fmt_cite(model_row)}
                 for r, model_row in zip(visible, model_rows)]
    evidence = [{"uid": r.get("uid"), "supplier": supplier_label(r.get("supplier")),
                 "product": (masking.redact_amounts(f"{r.get('product_name') or ''} {r.get('spec') or ''}")
                             if privacy else f"{r.get('product_name') or ''} {r.get('spec') or ''}"),
                 "project": r.get("item_project") or r.get("project_code"),
                 "origin": r.get("origin"), "unit_price": r.get("unit_price"), "currency": r.get("currency"),
                 "unit": r.get("unit"), "tax_included": r.get("tax_included"),
                 "status": _fmt_status(r)}
                for r in visible]
    result_meta = {"matched_count": count, "compared_count": compared_count,
                   "masked": display.enabled, "comparison_limited": narrowed, "price_summaries": summaries,
                   "evidence_rows": evidence, "citations": citations, "query_filters": filters,
                   "metrics": metrics, "origin_counts": counts, "followups": followups}
    if on_meta:
        on_meta(result_meta)
    answer_prompt = (f"问题：{question}\n统计：{stats_txt}\n"
                     f"检索结果：\n{header}\n{table}")
    explanation = ""
    if client is not None and visible and metrics != ["count"]:
        try:
            if on_delta is None:
                explanation = client.chat(SYSTEM_ANSWER, answer_prompt)
            else:
                explanation = "".join(client.chat_stream(SYSTEM_ANSWER, answer_prompt))
        except Exception:
            log.warning("模型说明生成失败，保留结构化报价", exc_info=True)
    explanation = (explanation or "").strip()
    numeric_tokens = re.compile(r"[A-Za-z0-9]+(?:[.\-_/][A-Za-z0-9]+)*")
    def numbers(text):
        return {token.casefold() for token in numeric_tokens.findall(text)
                if any(char.isdigit() for char in token)}
    allowed = set().union(*(numbers(" ".join(str(row.get(key) or "")
                                             for key in ("product_name", "spec", "model", "qty")))
                            for row in model_rows))
    if (numbers(explanation) - allowed or masking.redact_amounts(explanation) != explanation
            or re.search(r"\||来源[:：]|https?://|[一二两三四五六七八九十百千万亿]+\s*(?:元|美元|欧元|人民币)",
                         explanation) or len(explanation) > 220):
        explanation = ""
    if on_delta and explanation:
        on_delta(explanation)
    answer = (stats_txt + "\n" + explanation).strip()
    if metrics == ["count"]:
        answer = f"初步命中报价明细 {counts['quote']} 条，SAP 采购明细 {counts['sap']} 条。"
        if narrowed:
            answer += "包含尚待核对的记录。"
    log.info("回答完成：命中 %d 条，展示 %d 行，回答 %d 字",
             count, len(shown), len(answer or ""))
    return {"answer": answer, "explanation": explanation, **result_meta}
