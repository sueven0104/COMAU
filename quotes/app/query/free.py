"""可完整解释的采购问题在本地查询。含未知限定词的问题仍交给意图模型。"""
import calendar
from datetime import date
from pathlib import Path
import re
from threading import Lock
import unicodedata

from .. import fds, timer
from ..ingestion.normalize import CATEGORY_ALIASES, SUPPLIER_ALIASES
from . import home, retriever

# 按完整实体从长到短匹配，避免 DEMO X03 抢先匹配 DEMO X03&X04。
_FIELDS = {"项目": "projects", "品类": "categories", "分类": "categories",
           "供应商": "suppliers", "物料号": "model", "物料编码": "model", "型号": "model",
           "品牌": "brand", "品名": "product_name", "产品名称": "product_name", "规格": "spec"}
_FIELD = re.compile("(" + "|".join(_FIELDS) + r")\s*[:=为是]?\s*")
_QUOTED = re.compile("(" + "|".join(_FIELDS) + r')\s*[:：=为是]?\s*(?:「([^」]+)」|“([^”]+)”|"([^"]+)")')
_TAIL = re.compile(r"(?:最新|历史|本次|最低)?(?:成交)?(?:报价|单价|价格|多少钱|记录|明细)(?:明细|记录|是多少)?[？?。]?$")
_LISTS = ("projects", "categories", "suppliers")
_SEPARATORS = re.compile(r"[\s,，、:。?？!！;；]+")
_FILL = re.compile(
    r"麻烦|请问|请|帮我|帮忙|给我|我想|想知道|知道|看一下|查一下|查一查|查询|查下|查查|查|"
    r"列出来|列一下|列出|找一下|找出|看看|查看|显示|提供|统计一下|统计|对比一下|对比|比较|"
    r"这个项目|项目下|项目中|项目|品类|供应商|各家|不同|各个|全部|所有|相关|详细|"
    r"历史价格|历史记录|历史采购|采购|报价单|报价|价格|价钱|单价|净价|价格区间|区间|范围|"
    r"最低价?|最高价?|最便宜|比价|明细|记录|数据|清单|分别|有多少|多少钱|多少|几条|几家|都|"
    r"哪些|有没有过|有没有|情况|有哪些|仅看|只看|最新|哪家|家|条|的|在|和|与|是|有|过|吗|呢|下|了|一下|里|中")
_QUERY = re.compile(r"价格|价钱|单价|净价|报价|成交|预估价|未标注|比价|多少钱|明细|记录|清单|有哪些|查|列出|统计|最低价|最高价|最便宜|多少家|几家")
_DATE = re.compile(r"(20\d\d)(?:年(?:(\d{1,2})月(?:(\d{1,2})[日号]?)?)?|[-/](\d{1,2})(?:[-/](\d{1,2}))?)(?!\d)")
_STATUS = re.compile(r"本次报价|历史报价|预估价|未标注|成交价格?|已成交|成交")
_BLOCK = re.compile(r"排除|不含|不要|除了|除外|不包括|以外|不算|而非|不是|非成交|不考虑")
_cache = {}
_lock = Lock()
_DIMPLE = re.compile(r"dimple(?:\s*(?:冲凸\s*)?枪)?(?![a-z0-9_./+-])")
_DIMPLE_NAMES = ("dimple", "dimple枪", "dimple冲凸枪", "dimple枪/tox")


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _index(conn, cats, suppliers, projects):
    index = {}

    def add(field, text, value):
        if text and text.strip():
            key = norm(text)
            values = index.setdefault(key, {})
            old = values.setdefault(field, value)
            if old and retriever._sql_lower(old) != retriever._sql_lower(value):
                values[field] = None  # 同一规范写法有歧义时不能任选一条

    for p in projects:
        if p not in ("_root", "SAP"):
            add("projects", p, p)
    for cat in cats:
        short = home.label(cat)
        for word in (cat, short, cat.removesuffix(" " + short)):
            add("categories", word, cat)
    for alias, cat in {**CATEGORY_ALIASES, "7 axis": "7-Axis", "7轴": "7-Axis",
                       "第七轴": "7-Axis", "弧焊": "Arc Welding"}.items():
        if cat in cats:
            add("categories", alias, cat)
    for sup in suppliers:
        add("suppliers", sup, sup)
    for alias, sup in SUPPLIER_ALIASES.items():
        if sup in suppliers and alias not in suppliers:
            add("suppliers", alias, sup)
    # 只读标识列，不为每个问题加载价格或执行 SAP 净价校验。
    for row in conn.execute("""
        SELECT DISTINCT model, product_name, brand, spec FROM quote_items
        UNION ALL
        SELECT DISTINCT material, material_desc, manufacturer,
               COALESCE(NULLIF(manufacturer_part_no,''), material) FROM sap_po_items"""):
        for field, value in zip(("model", "product_name", "brand", "spec"), row):
            if value:
                add(field, value, value)
    return index


def vocabulary(conn, cats, suppliers, projects):
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        return _index(conn, cats, suppliers, projects)
    # 流式请求每次新建线程。仅读取同一版本的共享词表，写入或 WAL 变化后重建。
    def stamp(file):
        try:
            st = Path(file).stat()
            return st.st_size, st.st_mtime_ns
        except FileNotFoundError:
            return None

    key = (path, stamp(path), stamp(path + "-wal"), conn.execute("PRAGMA data_version").fetchone()[0],
           conn.total_changes if conn.in_transaction else 0)
    with _lock:
        if key not in _cache:
            result = _index(conn, cats, suppliers, projects)
            _cache.clear()
            _cache[key] = result
        return _cache[key]


def _entity(text, index, field):
    for end in range(min(len(text), 256), 0, -1):
        token = text[:end]
        values = index.get(token)
        if not values:
            continue
        if end < len(text) and re.search(r"[a-z0-9]$", token) and re.match(r"[a-z0-9]", text[end]):
            continue
        if field:
            if values.get(field):
                return field, values[field], end
            continue
        if len(token) < 2 or token.isdecimal() or token in ("项目", "价格", "报价", "明细"):
            continue
        for key in (*_LISTS, "model", "brand", "product_name", "spec"):
            if not values.get(key):
                continue
            if key == "spec" and (not re.search(r"\d", token) or token.endswith("项目")):
                continue
            return key, values[key], end


def _period(m):
    year, m1, d1, m2, d2 = m.groups()
    y, month, day = int(year), m1 or m2, d1 or d2
    mo = int(month or 1)
    first = date(y, mo, int(day or 1))
    last = first if day else (date(y, mo, calendar.monthrange(y, mo)[1]) if month else date(y, 12, 31))
    return first.isoformat(), last.isoformat()


def _calendar_words(q):
    year = date.today().year
    return q.replace("今年", f"{year}年").replace("去年", f"{year - 1}年").replace("前年", f"{year - 2}年")


def _protect_value(question, index):
    # 直接粘贴的完整字段也可能自带引号、“不含”、年份等。先按库中原值确认边界。
    q = question.rstrip()
    tail = _TAIL.search(q)
    ends = [len(q)]
    if tail:
        ends.append(tail.start())
        if q[:tail.start()].endswith("的"):
            ends.append(tail.start() - 1)
    for prefix in _FIELD.finditer(q):
        field = _FIELDS[prefix[1]]
        if field in _LISTS:
            continue
        for start in dict.fromkeys((prefix.end(1), prefix.end())):
            for end in ends:
                raw = q[start:end].strip()
                if not raw or "」" in raw or "「" in raw:
                    continue
                if field in index.get(norm(raw), {}):
                    return q[:start] + "「" + raw + "」" + q[end:]
    return question


def resolve(question, index, project=None, category=None, status=None):
    """完整解析才直查。否定、条件冲突、相对日期和复杂采购对象留给模型。"""
    follow = re.fullmatch(r"原问题「(.+)」，保留查询对象和规格，改问：(.+?)[？?]?", question)
    if follow and follow[2] in home.ACTIONS and "原问题「" not in follow[1]:
        previous = resolve(follow[1], index, project, category)
        if previous:
            scope = previous[1]
            if follow[2] == home.ACTIONS[1]:
                scope.price_status = None
            return follow[2], scope
    literals = []

    def save(m):
        field = _FIELDS[m[1]]
        original = next(v for v in m.groups()[1:] if v)
        value = index.get(norm(original), {}).get(field) or original
        literals.append((field, value))
        return " \ue000 "

    if "\ue000" in question:
        return None
    q = _calendar_words(norm(_QUOTED.sub(save, _protect_value(question, index))))
    # 净价的含义不能从现有字段确定；避免当成普通价格忽略该限定。字段字面值已被保护。
    if not q or len(q) > 1024 or "净价" in q or _BLOCK.search(q) or re.search("其他(项目|供应商|品类)", q):
        return None
    if category in fds.NAMES and fds.BARE.fullmatch(q):
        q = re.sub("fds", category.lower(), q, count=1)
    bare_device = _DIMPLE.fullmatch(q.rstrip(" ?？。")) or fds.QUERY.fullmatch(q.rstrip(" ?？。"))
    bare_device = bare_device or timer.device(q.rstrip(" ?？。"))
    if not bare_device and not literals and not _QUERY.search(q) and not re.search(r"物料号|物料编码|型号", q):
        return None
    f = retriever.QueryFilter(projects=[project] if project else None, exact_project=True,
                              categories=[category] if category else None, price_status=status)
    action = home.DETAIL
    if re.search("最低成交|成交价最低|最低的成交", q):
        action = home.ACTIONS[1]
    elif re.search("区间|范围|最高|最低价|价格最低|最便宜", q):
        action = home.ACTIONS[2]
    elif re.search("比价|对比|比较|各家|最低报价", q):
        action = home.ACTIONS[0]
    elif "最新" in q:
        action = home.LATEST
    # 没有明确要求列明细时，机器人本体、服务和整包仍须复核。
    if re.search("本体|整包|调试|安装|配件|维保|维修|服务费|备件", q.replace("备件维保", "")) and not re.search("品类|品名|型号|物料号|规格", q):
        return None
    rest = q
    identified = False
    while rest:
        sep = _SEPARATORS.match(rest)
        if sep:
            rest = rest[sep.end():]
            continue
        prefix = _FIELD.match(rest)
        found = None
        if m := timer.QUERY.match(rest):
            if f.categories and "Timer" not in f.categories:
                return None
            f.categories = ["Timer"]
            f.product_aliases = timer.names(m)
            identified = True
            rest = rest[m.end():]
            continue
        if m := fds.QUERY.match(rest):
            cat = fds.LINE if "摩擦线" in m[0] else fds.DRILL
            if f.categories and cat not in f.categories:
                return None
            f.categories = [cat]
            f.product_aliases = fds.NAMES[cat]
            identified = True
            rest = rest[m.end():]
            continue
        if m := _DIMPLE.match(rest):
            f.product_aliases = _DIMPLE_NAMES
            identified = True
            rest = rest[m.end():]
            continue
        if rest[0] == "\ue000":
            found = (*literals.pop(0), 1)
        elif prefix:
            field = _FIELDS[prefix[1]]
            after = rest[prefix.end():]
            hit = _entity(after, index, field)
            code = re.match(r"[a-z0-9][a-z0-9_.%+/-]*", after)
            if field == "model" and code and hit and code.end() > hit[2]:
                hit = None
            if hit:
                found = (*hit[:2], prefix.end() + hit[2])
            if not found and field not in _LISTS:
                # 不存在的明确物料号也必须精确查空，不能靠扩词猜近似型号。
                if field == "model" and code:
                    found = field, code[0], prefix.end() + code.end()
                else:
                    return None
        if not found and (m := _DATE.match(rest)):
            try:
                begin, end = _period(m)
                span = re.match(r"\s*(?:到|至|~|—)\s*", rest[m.end():])
                pos = m.end()
                if span:
                    second = _DATE.match(rest[pos + span.end():])
                    if not second:
                        return None
                    end = _period(second)[1]
                    pos += span.end() + second.end()
            except ValueError:
                return None
            if f.date_from or end < begin:
                return None
            f.date_from, f.date_to = begin, end
            rest = rest[pos:]
            continue
        if not found and (m := _STATUS.match(rest)):
            kind = home.DEAL if "成交" in m[0] else m[0]
            if f.price_status and f.price_status != kind:
                return None
            f.price_status = kind
            rest = rest[m.end():]
            continue
        if not found and re.match(r"sap(?![a-z0-9])", rest):
            f.origin = "sap"
            rest = rest[3:]
            continue
        if not found:
            found = _entity(rest, index, None)
        if found:
            field, value, end = found
            values = getattr(f, field)
            if field in _LISTS:
                if values and value not in values:
                    if (field == "projects" and project) or (field == "categories" and category):
                        return None
                    values.append(value)
                else:
                    setattr(f, field, values or [value])
            elif values and value != values:
                return None
            else:
                setattr(f, field, value)
            identified = True
            rest = rest[end:]
            continue
        m = _FILL.match(rest)
        if not m:
            return None
        rest = rest[m.end():]

    if not identified and not (f.date_from and (f.projects or f.categories)):
        return None
    if any(c in ("Robot 机器人", "Robot", "机器人") for c in f.categories or ()) and not re.search(
            "明细|记录|品类|所有|全部|有哪些|各家|区间|清单|列出|型号|物料号", q) and (not f.projects or action != home.DETAIL):
        return None
    if action == home.ACTIONS[1] and not re.search("仅|只看|只要", q) and not status:
        # 最低成交价问题保留其他类型作无成交时的参考，明确只看成交时严格过滤。
        f.price_status = None
    return action, f


def reinforce(f, question, index, category, status):
    """复杂问句仍由模型解释，明确写出的范围、物料号和日期优先于模型回填。"""
    q = _calendar_words(norm(question))
    if _BLOCK.search(q) or re.search("其他(项目|供应商|品类)", q):
        return
    kinds = {"成交价" if "成交" in s else s for s in _STATUS.findall(q)}
    if not status and len(kinds) <= 1:
        f.price_status = next(iter(kinds), None)
    # 不把项目、供应商或已选品类当产品关键词，否则 OR 扩大范围，单词又可能清空结果。
    names = []
    rest = q[:1024]
    date_text = []
    explicit = {k: [] for k in _LISTS}
    while rest:
        hit = _entity(rest, index, None)
        if not hit:
            word = re.match(r"[a-z0-9_.+/-]+", rest)
            date_text.append(word[0] if word else rest[0])
            rest = rest[word.end() if word else 1:]
            continue
        field, value, end = hit
        date_text.append(" ")
        if field == "model" and re.search(r"物料号|物料编码|型号", q) and q.count("型号") <= 1:
            f.model = value
        if field in explicit and value not in explicit[field]:
            tail = rest[end:]
            # 品类词紧跟未知实词（如“涂胶检测”中的“涂胶”后接“检测”）属于复合设备名，不强行锁定为单一品类。
            if (field != "categories" or not tail or _SEPARATORS.match(tail)
                    or _FILL.match(tail) or _DATE.match(tail) or _STATUS.match(tail)):
                explicit[field].append(value)
        rest = rest[end:]
    # 先屏蔽已识别的项目、型号等字面量，X2411 和含年份的物料号都不是日期条件。
    when = "".join(date_text)
    dates = [m for m in _DATE.finditer(when) if not m.start() or
             not re.match(r"[a-z0-9_/-]", when[m.start() - 1])]
    if len(dates) == 1 and not re.search("之前|之后|至今|以来|以前|以后|季度|上半年|下半年", when):
        try:
            f.date_from, f.date_to = _period(dates[0])
        except ValueError:
            pass
    elif not dates and not re.search(
            r"(?<![a-z0-9_/-])20\d{2}(?![a-z0-9_/-])|年|月|日|周|季度|最近|过去|今天|昨天|近期|至今|以前|以来|last|since", when):
        f.date_from = f.date_to = None
    if explicit["projects"]:
        f.projects = explicit["projects"]
        f.exact_project = True
    if explicit["suppliers"] and not re.search("品牌|厂家|制造商|代理", q):
        f.suppliers = explicit["suppliers"]
    if not category and len(explicit["categories"]) == 1 and (explicit["projects"] or "品类" in q) and not re.search(
            "服务|调试|安装|配件|维保|维修|培训|备件|底座|整包|编程|保养|运输|含|相关", q):
        f.categories = explicit["categories"]
    if category:
        f.categories = [category]
    if status:
        f.price_status = status
    if f.model:
        names.append(f.model)
    names.extend(f.projects or ())
    names.extend(f.suppliers or ())
    for cat in f.categories or ():
        names.extend((cat, home.label(cat), cat.removesuffix(" " + home.label(cat))))
    if f.keyword:
        keyword = f.keyword
        for name in sorted(set(names), key=len, reverse=True):
            keyword = re.sub(rf"(?<!\S){re.escape(name)}(?!\S)", " ", keyword, flags=re.I)
        f.keyword = " ".join(keyword.split()) or None
