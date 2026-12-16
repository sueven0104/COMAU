"""供应商搜索共用的商品词匹配和历史报价汇总。"""
import re

from . import masking
from .pricing import is_summary


# 只在商品字段扩展。通讯录常用工艺名，报价明细则要求出现枪类品名。
_GENERAL = ('铆接枪', '铆钉枪', '铆枪', 'rivet gun', 'riveting gun')
_BLIND = ('拉铆枪', '拉钉枪', '拉铆钉枪', 'blind rivet gun')
_GUNS = sorted(_GENERAL + _BLIND, key=len, reverse=True)
_GUN_PATTERN = re.compile('(' + '|'.join(map(re.escape, _GUNS)) + ')')
_PROCESS = re.compile(r'(?:rivet(?:ing)?\s*)?(铆接|拉铆|冲铆|压铆)(?:设备)?|rivet(?:ing)?')
_ACCESSORY = re.compile(r'支架|管线包|检测|防错|备件|配件|维修|保养|维护|电缆')
# 允许 RIVET铆接 这种中英文连写，避免 SPR 误中 SPRING 等英文单词。
_CODES = {code: re.compile(rf'(?<![a-z]){code}(?![a-z])') for code in ('rivet', 'spr')}


def is_product_query(terms):
    # 支持直接输入品牌、动力类型加商品名。问价格仍由报价查询处理。
    return bool(terms) and terms[-1] in _GUNS


def split_terms(query):
    # 保留连写的品牌、动力类型等限定词，也保留英文短语内的空格。
    parts = _GUN_PATTERN.split(query)
    return [term for i, part in enumerate(parts)
            for term in ([part] if i % 2 else part.split())]


def match(terms, fields, product, *, directory=False):
    """所有条件必须在同一行满足。返回匹配级别和实际命中的词。"""
    hits = []
    for term in terms:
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


def from_quotes(conn, terms, masked):
    """按报价供应商分组。既不推断其代理关系，也不将其当成通讯录联系人。"""
    groups = {}
    for row in conn.execute('''SELECT supplier, product_name, brand, spec FROM quote_items
                               WHERE trim(supplier) <> '' ORDER BY id'''):
        product = ' '.join((row['product_name'] or '').casefold().split())
        brand = ' '.join((row['brand'] or '').casefold().split())
        result = match(terms, (product, brand, brand + product), product)
        if not result or is_summary(dict(row)):
            continue
        name = ' '.join(row['supplier'].split())
        key = name.casefold()
        if '@' in name or key in ('', '-', 'na', 'n/a', '未知', '未知供应商', '待定', '推荐'):
            continue
        kind, hits = result
        if key not in groups:
            groups[key] = dict(company=masking.mask_supplier(name) if masked else name,
                               match_kind=kind, item_count=0, direct_count=0, products=[])
        group = groups[key]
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
    suppliers = sorted(groups.values(), key=lambda s: (s['match_kind'] != 'direct', -s['item_count']))
    return dict(company_count=len(suppliers), item_count=sum(s['item_count'] for s in suppliers),
                suppliers=suppliers)
