"""结构化检索：QueryFilter 构造 SQL，大小写不敏感，支持日期区间与统计。"""
import logging
import re
from dataclasses import dataclass
from statistics import median

from .. import db
from ..pricing import comparable

log = logging.getLogger(__name__)

@dataclass
class QueryFilter:
    categories: list = None
    suppliers: list = None
    projects: list = None
    date_from: str = None
    date_to: str = None
    price_status: str = None
    keyword: str = None
    exact_project: bool = False
    model: str = None
    product_name: str = None
    spec: str = None
    brand: str = None
    origin: str = None
    product_aliases: tuple = ()

def filter_from_dict(d: dict) -> QueryFilter:
    def clean(v):
        # 模型偶尔不按约定类型输出（标量给数组、keyword 给词列表），统一归一成去空白的字符串或 None
        if v is None:
            return None
        if isinstance(v, list):
            v = v[0] if v else None
            if v is None:
                return None
        return str(v).strip() or None

    def lst(k):
        v = d.get(k)
        v = [v] if isinstance(v, str) else v
        if not isinstance(v, list):
            return None
        return [c for c in (clean(x) for x in v) if c] or None

    kw = d.get("keyword")
    if isinstance(kw, list):  # 词数组拼成空格分隔串，_where 按词 OR 匹配
        kw = " ".join(c for c in (clean(x) for x in kw) if c)
    return QueryFilter(
        categories=lst("categories"), suppliers=lst("suppliers"),
        projects=lst("projects"), date_from=clean(d.get("date_from")),
        date_to=clean(d.get("date_to")), price_status=clean(d.get("price_status")),
        keyword=clean(kw))

def _sql_lower(value):
    # SQLite 内置 LOWER 只转换 ASCII，不能把 Ö 等字母单方面转成小写。
    return re.sub("[A-Z]", lambda m: m[0].lower(), value)


def _where(f: QueryFilter):
    # 统一数据源已把报价与 SAP 采购行对齐，列名全限定避免歧义
    q, args = " WHERE 1=1", []
    for col, vals in (("LOWER(v.category)", f.categories),
                      ("LOWER(v.supplier)", f.suppliers)):
        if vals:
            q += f" AND {col} IN ({','.join('?' * len(vals))})"
            args += [_sql_lower(v) for v in vals]
    for field in ("model", "product_name", "spec", "brand", "origin"):
        value = getattr(f, field)
        if value:
            q += f" AND LOWER(v.{field})=?"
            args.append(_sql_lower(value))
    if f.product_aliases:
        # Only complete product names qualify. A mention in a robot package is not a gun price.
        q += (" AND LOWER(REPLACE(REPLACE(v.product_name,' ',''),'　','')) IN ("
              + ",".join("?" * len(f.product_aliases)) + ")")
        args.extend(f.product_aliases)
    if f.projects and f.exact_project:
        vals = [_sql_lower(v) for v in f.projects]
        q += f" AND LOWER(COALESCE(NULLIF(v.item_project,''),v.project_code)) IN ({','.join('?' * len(vals))})"
        args += vals
    elif f.projects:
        # 条目级真实项目优先，folder 级 project_code 兜底：两者任一命中即可
        vals = [_sql_lower(v) for v in f.projects]
        q += (f" AND (LOWER(COALESCE(v.item_project,'')) IN ({','.join('?' * len(vals))})"
              f" OR LOWER(v.project_code) IN ({','.join('?' * len(vals))}))")
        args += vals + vals
    if f.price_status:
        if f.price_status == "未标注":
            # 与结果显示一致：NULL 和空字符串也视为未标注。
            q += " AND COALESCE(NULLIF(v.price_status,''),'未标注')=?"
        else:
            q += " AND v.price_status=?"
        args.append(f.price_status)
    if f.date_from:
        q += " AND v.quote_date>=?"; args.append(f.date_from)
    if f.date_to:
        q += " AND v.quote_date < date(?, '+1 day')"; args.append(f.date_to)
    if f.keyword:
        # 多词 keyword 按空格分词 OR 匹配：词可能分布在不同列（如 brand=Fronius + name=CMT）
        terms = [t for t in re.split(r"\s+", f.keyword.strip()) if t] or [f.keyword]
        conds = []
        for t in terms:
            # model 承载 SAP 的 Material 物料号，是 SAP 侧最主要的查询入口；
            # 项目/WBS 代号存于 item_project/project_code，快捷问句与直接输入代号都靠这两列召回
            conds.append("(" + " OR ".join(f"v.{col} LIKE ? ESCAPE '!'"
                         for col in ("product_name", "spec", "brand", "model", "item_project", "project_code")) + ")")
            literal = t.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            args += [f"%{literal}%"] * 6
        q += " AND (" + " OR ".join(conds) + ")"
    return q, args

def iter_search(conn, f: QueryFilter, limit=-1):
    q, args = _where(f)
    return conn.execute(
        "SELECT v.* FROM (" + db.ALL_ITEMS_SQL + ") v" + q +
        " ORDER BY v.quote_date DESC, v.origin, v.id LIMIT ?", (*args, limit))


def search(conn, f: QueryFilter, limit=200):
    rows = list(iter_search(conn, f, limit))
    log.debug("检索条件=%s 命中 %d 条（上限 %d）", f, len(rows), limit)
    return rows

def stats(conn, f: QueryFilter):
    where, args = _where(f)
    rows = conn.execute("SELECT v.currency, v.unit_price, v.qty, v.price_status, v.product_name, v.spec "
                        "FROM (" + db.ALL_ITEMS_SQL + ") v" +
                        where, args)
    groups = {}
    count = 0
    for row in rows:
        count += 1
        if comparable(dict(row)):
            currency = (row["currency"] or "").strip().upper() or "币种未标注"
            groups.setdefault(currency, []).append(row["unit_price"])
    summaries = {cur: {"min": min(values), "max": max(values), "median": median(values)}
                 for cur, values in groups.items()}
    single = next(iter(summaries.values())) if len(summaries) == 1 else dict.fromkeys(
        ("min", "max", "median"))
    return {"count": count, **single, "by_currency": summaries}
