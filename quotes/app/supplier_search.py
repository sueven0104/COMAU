"""供应商搜索共用的商品词匹配和历史报价汇总。"""
import re

from . import masking
from .ingestion.normalize import SEED_CATEGORIES
from .pricing import is_summary


# 只在商品字段扩展。通讯录常用工艺名，报价明细则要求出现枪类品名。
_GENERAL = ('铆接枪', '铆钉枪', '铆枪', 'rivet gun', 'riveting gun')
_BLIND = ('拉铆枪', '拉钉枪', '拉铆钉枪', 'blind rivet gun')
_GUNS = sorted(_GENERAL + _BLIND, key=len, reverse=True)
_PROCESS = re.compile(r'(?:rivet(?:ing)?\s*)?(铆接|拉铆|冲铆|压铆)(?:设备)?|rivet(?:ing)?')
_ACCESSORY = re.compile(r'支架|管线包|检测|防错|备件|配件|维修|保养|维护|电缆')
# 允许 RIVET铆接 这种中英文连写，避免 SPR 误中 SPRING 等英文单词。
_CODES = {code: re.compile(rf'(?<![a-z]){code}(?![a-z])') for code in ('rivet', 'spr')}

# 复用品类表中明确的中英文对照。品类本身不作为供货证据。
_HAN = r'[\u4e00-\u9fff]'
_ALIASES = {}
for _category in SEED_CATEGORIES:
    _en, _, _zh = _category.casefold().rpartition(' ')
    if _en and re.fullmatch(_HAN + r'{2,}', _zh):
        _ALIASES[_zh] = _en
        _ALIASES[_en] = _zh

_SUFFIX = r'(?:成套设备|系统|设备|装置)'
_EN_SUFFIX = r'(?:systems?|equipment|machines?)'
_EN_NAMES = '|'.join(re.escape(word) for word in _ALIASES if word.isascii())
_ZH_NAMES = '|'.join(sorted((re.escape(word) for word in _ALIASES if not word.isascii()), key=len, reverse=True))
_MODIFIER = (
    r'半自动|全自动|自动|手动|手工|人工|气动|电动|液压|伺服|'
    r'便携式?|固定式?|悬挂式?|分体式?|一体式?|高速|低速|中频|高频|直流|交流|在线|离线|干式|湿式|单边|双面'
)
_MODIFIER_SPLIT = re.compile(rf'(?<![非不无])({_MODIFIER})(?=(?:{_ZH_NAMES})(?:{_SUFFIX})?(?:\s|$))')
_PHRASE = re.compile('(' + '|'.join(map(re.escape, _GUNS))
                     + rf'|(?<![a-z])(?:{_EN_NAMES}|[a-z]+) {_EN_SUFFIX}\b)')
_NOT_EQUIPMENT = re.compile(r'配件|备件|管线包|维修|维保|保养|改造|调试|服务|spare parts?|repair|service')
_ANCILLARY_CATEGORIES = {'Dressing 管线包', 'Cable 线缆', 'Spare Parts 备件维保',
                         'Commercial 商务费用', 'Software', 'Service', 'Installation'}


def _equipment_core(term):
    """只去掉明确的设备后缀，保留工艺和规格，避免把“电机”等拆成单字。"""
    name = re.fullmatch(rf'(.{{2,}}?)(?:{_SUFFIX}| {_EN_SUFFIX})', term)
    if name and re.fullmatch(rf'(?:\d+(?:\.\d+)?)?{_HAN}{{2,}}|[a-z][a-z0-9 /-]+', name[1]):
        return name[1]
    if term.endswith(('机', '器')) and term[:-1] in _ALIASES:
        return term[:-1]


def equipment_patterns(terms):
    patterns = {}
    for term in terms:
        core = _equipment_core(term)
        if not core:
            continue
        # 只允许同一商品名及常见设备词尾。“涂胶视觉”“Sealing Check”属于其他对象。
        variants = []
        for word in (core, _ALIASES.get(core)):
            if not word:
                continue
            if word.isascii():
                variants.append(rf'(?<![a-z]){re.escape(word)}(?: {_EN_SUFFIX}|{_SUFFIX})?(?=$|[,，、/;；(（])')
            else:
                # 允许“涂胶SEALING”这类连写，但不能把“涂胶机器人”截成“涂胶机”。
                boundary = r'$|[^\w+＋]|\d'
                if word in _ALIASES:
                    boundary += '|' + re.escape(_ALIASES[word]) + r'(?![a-z])'
                start = r'(?<![\d.])' if word[0].isdigit() else ''
                variants.append(rf'{start}{re.escape(word)}(?:{_SUFFIX}|单机|机|器)?(?={boundary})')
        patterns[term] = re.compile('|'.join(variants))
    return patterns


def is_product_query(terms):
    return any(term in _GUNS or _equipment_core(term) for term in terms)


def broad_category_term(terms):
    for term in terms:
        if term in _ALIASES:
            return term
        core = _equipment_core(term)
        if core and core in _ALIASES:
            return core
    return ''


def split_terms(query):
    # 保留连写的品牌、动力类型等限定词，也保留英文短语内的空格。
    query = re.sub(rf'(?<={_HAN})\s+(?={_SUFFIX}(?:\s|$))', '', query)
    query = re.sub(rf'(?<=[a-z])(?={_HAN}{{2,}}{_SUFFIX}(?:\s|$))', ' ', query)
    query = _MODIFIER_SPLIT.sub(r' \1 ', query)
    parts = _PHRASE.split(query)
    return [term for i, part in enumerate(parts)
            for term in ([part] if i % 2 else part.split())]


def match(terms, fields, product, equipment, *, directory=False):
    """所有条件必须在同一行满足。返回匹配级别和实际命中的词。"""
    if equipment and any(not any(word in t for t in terms) for word in _NOT_EQUIPMENT.findall(product)):
        return None
    hits = []
    for term in terms:
        if term in equipment:
            matches = equipment[term].findall(product)
            if not matches:
                return None
            hits.append(term if term in matches else matches[0])
            continue
        if equipment and term[0].isdigit():
            # 即便规格与商品分开输入，5 加仑也不能命中 55 加仑。
            if not re.search(rf'(?<![\d.]){re.escape(term)}(?![\d.])', product):
                return None
            hits.append(term)
            continue
        if term in _GUNS and _ACCESSORY.search(product) and not any(_ACCESSORY.search(t) for t in terms):
            return None
        code = _CODES.get(term)
        if any(code.search(field) if code else term in field for field in fields):
            hits.append(term)
            continue
        if term not in _GUNS:
            return None
        alternatives = _GUNS if term in _GENERAL else _BLIND
        hit = next((word for word in alternatives if word in product), None)
        if not hit and directory:
            process = _PROCESS.fullmatch(product)
            if process and (term in _GENERAL or process[1] in ('拉铆', '铆接')):
                hit = product
        if not hit:
            return None
        hits.append(hit)
    return ('direct' if hits == terms else 'related'), hits


def from_quotes(conn, terms, masked, equipment):
    """按报价供应商分组。既不推断其代理关系，也不将其当成通讯录联系人。"""
    groups = {}
    fallback = {}
    for row in conn.execute('''SELECT supplier, product_name, brand, spec, category FROM quote_items
                               WHERE trim(supplier) <> '' ORDER BY id'''):
        product = ' '.join((row['product_name'] or '').casefold().split())
        brand = ' '.join((row['brand'] or '').casefold().split())
        result = match(terms, (product, brand, brand + product), product, equipment)
        if not result or is_summary(dict(row)):
            continue
        name = ' '.join(row['supplier'].split())
        key = name.casefold()
        if '@' in name or key in ('', '-', 'na', 'n/a', '未知', '未知供应商', '待定', '推荐'):
            continue
        kind, hits = result
        # 报价按整次查询优先保留完整品名，不把泛化的工艺记录计入已有的精确统计。
        expanded = bool(equipment) and kind == 'related'
        if expanded and row['category'] in _ANCILLARY_CATEGORIES:
            continue
        target = fallback if expanded else groups
        if key not in target:
            target[key] = dict(company=masking.mask_supplier(name) if masked else name,
                               match_kind=kind, item_count=0, direct_count=0, products=[])
        group = target[key]
        group['item_count'] += 1
        # 脱敏时不暴露自由文本中的供应商、项目、规格等信息。
        label = ' '.join(hits) if masked else (row['product_name'] or row['brand']).strip()
        if kind == 'direct':
            group['direct_count'] += 1
            group['match_kind'] = kind
        products = group['products']
        if label not in products:
            if kind == 'direct':
                products.insert(0, label)
                del products[3:]
            elif len(products) < 3:
                products.append(label)
    suppliers = sorted((groups or fallback).values(), key=lambda s: (s['match_kind'] != 'direct', -s['item_count']))
    return dict(company_count=len(suppliers), item_count=sum(s['item_count'] for s in suppliers),
                suppliers=suppliers)
