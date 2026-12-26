"""本地供应商通讯录。python -m app.contacts 文件.xlsx [--apply]"""
import argparse
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl

from . import db, masking, supplier_search
from .config import load_config

FIELDS = '姓名 邮箱 电话 公司名称 是否代理 品牌 商品 备注'.split()
EMAIL = re.compile(r'(?<![\w.+%-])[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}(?![\w.-])', re.I | re.ASCII)
SOURCE = 'supplier-directory'


def text(v):
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return '' if v is None else str(v).strip()


def norm(v):
    return ' '.join(v.casefold().split())


def addresses(value):
    return list({a.lower(): a for a in EMAIL.findall(value)}.values())


def sheet_rows(sheet):
    rows = sheet.iter_rows(values_only=True)
    header = list(map(text, next(rows, ())))
    if not all(header.count(k) == 1 for k in FIELDS):
        raise ValueError('通讯录表头缺失或重复')
    idx = [header.index(k) for k in FIELDS]
    for n, raw in enumerate(rows, 2):
        values = tuple(text(raw[i]) if i < len(raw) else '' for i in idx)
        if any(values):
            yield n, values, json.dumps(raw, ensure_ascii=False, default=str)


def load(conn, path, apply=False):
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        if 'DB' not in wb.sheetnames:
            raise ValueError('未找到 DB 工作表')
        rows = list(sheet_rows(wb['DB']))
        other = list(sheet_rows(wb['Sheet1 (2)'])) if 'Sheet1 (2)' in wb else []
    finally:
        wb.close()
    if not rows or not any(v[0] or v[3] for _, v, _ in rows):
        raise ValueError('没有有效联系人，保留旧数据')
    keys = Counter(tuple(map(norm, v)) for _, v, _ in rows)
    diff = [i for i, v, _ in other if tuple(map(norm, v)) not in keys]
    old = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='supplier_contacts'").fetchone():
        old = dict(conn.execute('SELECT row_no,raw_row_json FROM supplier_contacts WHERE source_key=?', (SOURCE,)))
    new = {n: raw for n, _, raw in rows}
    owners = defaultdict(set)
    departed = set()
    for _, v, _ in rows:
        company = norm(v[3])
        for a in addresses(v[1]):
            owners[a.lower()].add(company)
            if '离职' in ''.join(v):
                departed.add((company, a.lower()))
    stats = Counter()
    records = []
    now = db.now()
    for n, v, raw in rows:
        name, email, phone, company, agency, brand, product, note = v
        found = addresses(email)
        flags = []
        if not email:
            flags.append('未登记邮箱')
        elif not found or email.count('@') != len(found):
            flags.append('邮箱格式待核对')
        if '离职' in ''.join(v):
            flags.append('离职提示')
        if not company or '@' in company + phone + name:
            flags.append('归属待核对')
        if len(found) > 1:
            stats['多个邮箱'] += 1
        emails = []
        for a in found:
            conflict = (norm(company), a.lower()) in departed
            emails.append(dict(address=a, copyable=not flags and not conflict,
                               shared=len(owners[a.lower()]) > 1))
        stats.update(flags)
        records.append((company, name, phone, email, json.dumps(emails), agency, brand,
                        product, note, raw, json.dumps(flags), SOURCE, path.name, digest, 'DB', n, now))
    stats.update({'主表': len(rows), '不同邮箱': len(owners), '重复': len(rows)-len(keys),
                  '新增行': len(new.keys()-old.keys()), '删除行': len(old.keys()-new.keys()),
                  '变化行': sum(new[i] != old[i] for i in new.keys() & old.keys())})
    result = {**stats, '副表差异行': diff, '已写入': False}
    if apply and conn.execute('SELECT count(*) FROM supplier_contacts WHERE source_key=? AND content_hash=?',
                              (SOURCE, digest)).fetchone()[0] != len(rows):
        with conn:
            conn.execute('DELETE FROM supplier_contacts WHERE source_key=?', (SOURCE,))
            conn.executemany('''INSERT INTO supplier_contacts
                (company_name, contact_name, phone, email_raw, emails_json, agency_raw,
                 brand, product, remarks, raw_row_json, review_flags_json, source_key,
                 source_file, content_hash, sheet_name, row_no, imported_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', records)
        result['已写入'] = True
    return result


PRICE = re.compile(
    r'报价|价格|价钱|成交|比价|多少钱|最低价?|最高价?|最便宜|便宜|单价|订单|均价|采购价|净价|明细|预算|成本|费用|物料号|物料编码'
)
CONTACT = re.compile(
    r'联系|联络|邮箱|邮件|电话|手机|座机|固话|分机|微信号?|通讯录|名片|'
    r'对接人|负责人|业务员|销售(?:人员|代表|经理|电话|邮箱)?|售前|客户经理|'
    r'(?:供应商|厂家|厂商)(?:信息|资料|名单|清单|通讯录|名录)|'
    r'哪家公司|代理商|e-?mail|@|1[3-9]\d{9}',
    re.I,
)
VENDOR = re.compile(
    r'供应商|供应厂家|供货商|厂家|厂商|生产厂家|生产商|制造商|制造厂|原厂|品牌方|'
    r'代理商|总代|经销商|分销商|渠道商|贸易商|'
    r'(?:找谁|跟谁|向谁|从哪|哪里|去哪|在哪)(?:买|采购|订|问)|'
    r'谁(?:在)?(?:卖|做|供应|供货|提供|生产|代理)|'
    r'哪(?:家|几家)(?:在做|做|卖|供|供应|供货|提供|生产|代理)|'
    r'(?:能|可以|可)?(?:选|找)哪(?:家|几家)|(?:能|可以)找谁|'
    r'(?:还有|都有|有)哪(?:几)?家|推荐(?:的)?(?:哪(?:家|几家)|厂家|厂商|供应商|供货商)'
)
FILLER = re.compile(
    r'请问一下|请问|麻烦|帮我|帮忙|帮查|给我看|给我|我想|我要|想要|需要|想知道|知道|'
    r'查一下|查一查|查查|查下|查询|搜索|搜一下|搜一搜|搜下|找一下|找一找|查找|看一下|看看|查看|问一下|问下|了解一下|了解下|提供|推荐|告诉我|发给我|发我|发一下|列出|一下|'
    r'还有哪几家|还有哪些|还有哪家|都有哪几家|都有哪些|有哪几家|有哪些|有什么|有没有|哪家公司的?|哪几家|哪家|有几家|哪个公司|哪些|'
    r'找谁买|跟谁买|向谁买|从哪买|哪里买|去哪买|在哪买|怎么买|如何买|能买|可以买|去买|'
    r'找谁采购|去哪采购|哪里采购|怎么采购|如何采购|在哪采购|找谁联系|找谁联络|找谁|'
    r'可以找谁|能找谁|能选|可选|可以选|选用|选择|能做|可以做|在做|在卖|谁做|谁卖|谁供应|谁供货|谁提供|谁生产|谁代理|'
    r'怎么联系|怎么联络|怎么找|如何联系|如何联络|怎么|如何|是谁|是什么|是多少|叫什么|叫啥|在哪里|在哪|哪里|'
    r'联系方式|联系方法|联系人员|联系人|联系信息|联系电话|联系邮箱|联系|'
    r'联络方式|联络方法|联络人员|联络人|联络信息|联络电话|联络邮箱|联络|'
    r'电子邮箱|邮件地址|邮箱地址|邮件|邮箱|电话号码|手机号码|手机号|电话|手机|座机|固话|分机|微信号|微信|通讯录|名片|'
    r'对接人|负责人|业务员|销售人员|销售代表|销售经理|销售|售前|客户经理|'
    r'供应厂家|供应商|供货商|生产厂家|生产商|制造商|制造厂|原厂|品牌方|厂家|厂商|代理商|总代|代理|经销商|分销商|渠道商|贸易商|供应|供货|'
    r'公司名称|公司(?=\s*(?:的)?(?:联系|联络|邮箱|邮件|电话|手机|座机|固话|微信|对接人|负责人|业务员|销售|怎么|在哪|是谁|是多少|$))|'
    r'信息|资料|名单|名录|清单|品牌|商品|他们|这家|那家|对方|'
    r'e-?mail|[请查搜找做的和与呢吗谁是有那啊呀吧嘛，、？?。！!]',
    re.I,
)
SUBJECT_PREFIX = re.compile(
    r'^(?:请问一下|请问|麻烦|帮我|帮忙|帮查|我想|我要|给我|查询|查一下|查一查|查查|查下|查|搜一下|搜索|搜|找一下|找|看一下|看看|问一下|问下)+'
)
SUBJECT_SUFFIX = re.compile(
    r'(?:的)?(?:供应商|厂家|厂商|供货商|代理商|公司)?(?:的)?'
    r'(?:联系人|联系人员|联系方式|联系方法|联系信息|联系电话|联系邮箱|联络人|联络人员|联络方式|联络信息|联络电话|'
    r'邮箱|电子邮箱|邮件|电话|电话号码|手机|手机号|手机号码|座机|固话|微信|微信号|对接人|负责人|业务员|销售|通讯录|'
    r'供应商信息|供应商资料|厂家|厂商|供应商|供货商|代理商|怎么联系|怎么联络|找谁联系|找谁买)'
    r'(?:是谁|是什么|是多少|叫什么|叫啥|在哪里|在哪|呢|吗|啊|呀)?[?？。！!]*$',
    re.I,
)
PAGE = 5


def _category_fallback_terms(category):
    if not category:
        return []
    text_val = norm(category)
    if not text_val:
        return []
    # 品类形如 "Roller bed 滚床" 时优先取中文短名，否则取完整值。
    _, _, tail = text_val.rpartition(' ')
    if tail and re.fullmatch(r'[\u4e00-\u9fff]{2,}', tail):
        return [tail]
    return [text_val]


def lookup(conn, question, page=0, company='', version='', mode='', category=''):
    q = norm(question)
    explicit = CONTACT.search(q)
    if PRICE.search(q) and not explicit and mode != 'directory':
        return None
    terms = supplier_search.split_terms(FILLER.sub(' ', PRICE.sub(' ', q)))
    directory = (explicit or VENDOR.search(q) or mode == 'directory'
                 or supplier_search.is_product_query(terms))
    if not directory and not conn.execute(
            'SELECT 1 FROM supplier_contacts WHERE lower(company_name)=? OR lower(contact_name)=? LIMIT 1',
            (q, q)).fetchone():
        return None
    masked = masking.is_enabled()
    result = dict(kind='supplier_contacts', answer='', matched_count=0, suppliers=[],
                  masked=masked, page=page)
    if not directory or (PRICE.search(q) and mode != 'directory'):
        result.update(answer='请选择查询内容。', choose=True)
        return result
    # 优先保留完整企业名，避免把“和”“有”等名称中的字当成停用词。
    subject = SUBJECT_PREFIX.sub('', q)
    subject = SUBJECT_SUFFIX.sub('', subject).strip()
    named = subject and conn.execute(
        'SELECT 1 FROM supplier_contacts WHERE lower(company_name)=? OR lower(contact_name)=? LIMIT 1',
        (subject, subject)).fetchone()
    if named:
        terms = [subject]
    if EMAIL.fullmatch(q):
        terms = [q]
    if not terms and not company and category:
        terms = _category_fallback_terms(category)
    if not terms and not company:
        result['answer'] = '请提供公司名称、联系人、品牌或商品。'
        return result
    equipment = {} if named or '@' in q else supplier_search.equipment_patterns(terms)
    related_products = set()
    groups = defaultdict(list)
    scores = {}
    current = None
    for row in conn.execute('''SELECT company_name,contact_name,phone,brand,product,agency_raw,
            remarks,emails_json,review_flags_json,row_no,content_hash
            FROM supplier_contacts ORDER BY row_no'''):
        current = row['content_hash']
        fields = [norm(row[k]) for k in ('company_name', 'contact_name', 'brand', 'product')]
        key = fields[0] or ('unknown', row['row_no'])
        if company:
            if masked:
                if masking.company_ref(row['company_name']) != company:
                    continue
            elif key != norm(company):
                continue
        if ('代理' in q or '总代' in q) and row['agency_raw'] != '是':
            continue
        # 连写的品牌和商品也可以命中同一行。
        if equipment:
            # 设备限定词不能由公司名中的“自动化”或联系人邮箱等满足。
            searchable = fields[2:] + [fields[2]+fields[3]]
        else:
            searchable = fields + [fields[2]+fields[3], fields[0]+fields[1], norm(row['phone'])]
            searchable.extend(a['address'].lower() for a in json.loads(row['emails_json']))
        match = supplier_search.match(terms, searchable, fields[3], equipment, directory=True)
        if not match:
            continue
        kind, hits = match
        related_products.update(hit for term, hit in zip(terms, hits) if term in equipment and term != hit)
        score = (kind == 'direct', sum(t in fields for t in terms))
        scores[key] = max(scores.get(key, score), score)
        groups[key].append((kind, row))
    if version and version != current:
        result['answer'] = '通讯录已更新，请重新输入公司名称查询。'
        return result
    total = sum(map(len, groups.values()))
    count = sum(isinstance(k, str) for k in groups)
    result.update(matched_count=total, company_count=count)
    history = None
    if terms and not (company or named or '代理' in q or '总代' in q or '@' in q or re.search(r'1[3-9]\d{9}', q)):
        history = supplier_search.from_quotes(conn, terms, masked, equipment)
    if not total:
        result['answer'] = '通讯录未找到匹配的联系人。' if current else '尚未导入供应商通讯录。'
    else:
        related = '相关' if not any(score[0] for score in scores.values()) else ''
        result['answer'] = f'通讯录找到 {count} 家{related}公司，共 {total} 条记录。'
    if history and history['company_count']:
        result['history'] = history
        result['answer'] += f"历史报价匹配 {history['company_count']} 家供应商，共 {history['item_count']} 条明细。"
        if not total and len(terms) > 1:
            core = supplier_search.broad_category_term(terms)
            if core:
                result['answer'] += f'如需查看大类通讯录联系人，可改搜「{core}」。'
    elif not total:
        result['answer'] += '请换用公司全称、品牌或商品。'
        return result
    if related_products:
        labels = '、'.join(sorted(related_products)[:3])
        result['answer'] += f'通讯录按「{labels}」补充推荐，整套设备供货能力需确认。'
    if masked:
        result['answer'] += '已脱敏显示。' + ('关闭脱敏后可查看完整联系方式并复制。' if total else '')
    start = page * PAGE
    result['more'] = start+PAGE < len(groups)
    if not masked:
        result['version'] = current
    for key in sorted(groups, key=scores.get, reverse=True)[start:start+PAGE]:
        people = {}
        rows = sorted(groups[key], key=lambda pair: pair[0] != 'direct')
        for kind, r in rows:
            identity = tuple(r)[:-2]
            if identity not in people:
                people[identity] = dict(match_kind=kind, name=r['contact_name'], phone=r['phone'], brand=r['brand'],
                    product=r['product'], agent=r['agency_raw']=='是', remarks=r['remarks'],
                    flags=json.loads(r['review_flags_json']), emails=json.loads(r['emails_json']), rows=[])
            people[identity]['rows'].append(r['row_no'])
        group_kind, first = rows[0]
        name = first['company_name']
        contacts = list(people.values())
        if masked:
            contacts = [dict(c, name=masking.mask_supplier(c['name']), phone=masking.mask_phone(c['phone']),
                             remarks='', emails=[dict(e, address=masking.mask_email(e['address']), copyable=False)
                                                 for e in c['emails']]) for c in contacts]
            company = masking.mask_supplier(name) if '@' not in name else ''
            ref = masking.company_ref(name) if company else ''
            result['suppliers'].append(dict(company=company, ref=ref, contacts=contacts, match_kind=group_kind))
        else:
            result['suppliers'].append(dict(company=name if '@' not in name else '', contacts=contacts, match_kind=group_kind))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--db', default=load_config()['db_path_abs'])
    args = parser.parse_args()
    if args.apply:
        conn = db.connect(args.db)
    elif Path(args.db).is_file():
        conn = sqlite3.connect(Path(args.db).resolve().as_uri() + '?mode=ro', uri=True)
    else:
        conn = db.connect(':memory:')
    print(load(conn, args.file, args.apply))
