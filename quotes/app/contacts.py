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


PRICE = re.compile('报价|价格|成交|比价|多少钱|最低价|最高价|单价|订单|均价|采购价|净价')
CONTACT = re.compile(r'联系|邮箱|邮件|电话|手机|通讯录|供应商信息|供应商资料|哪家公司|代理商|e-?mail|@|1[3-9]\d{9}', re.I)
FILLER = re.compile(
    r'请问|麻烦|帮我|给我|查一下|查询|搜索|搜一下|找一下|提供|推荐|告诉我|列出|查找|一下|'
    r'还有哪些|还有哪几家|有哪些|有什么|有没有|哪些|哪家公司的?|哪几家|哪家|有几家|哪个公司|怎么|如何|是谁|是什么|是多少|'
    r'联系方式|联系人|联系信息|联系|电子邮箱|邮件地址|邮箱地址|邮件|邮箱|电话|手机号码|手机号|手机|'
    r'供应商|供应厂家|代理商|代理|通讯录|供应|公司名称|信息|资料|名单|清单|品牌|商品|厂家|他们|这家|那家|'
    r'e-?mail|能做|[请查搜找做的和与呢吗谁是有那，、？?。！!]', re.I)
PAGE = 5


def lookup(conn, question, page=0, company='', version='', mode=''):
    q = norm(question)
    explicit = CONTACT.search(q)
    if PRICE.search(q) and not explicit and mode != 'directory':
        return None
    terms = supplier_search.split_terms(FILLER.sub(' ', PRICE.sub(' ', q)))
    directory = (explicit or '供应商' in q or '厂家' in q or mode == 'directory'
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
    subject = re.sub(r'^(请问|帮我|查询|查一下|查)+', '', q)
    subject = re.sub(r'的?(联系人|联系方式|邮箱|电话|供应商信息)[?？]?$', '', subject)
    named = subject and conn.execute(
        'SELECT 1 FROM supplier_contacts WHERE lower(company_name)=? OR lower(contact_name)=? LIMIT 1',
        (subject, subject)).fetchone()
    if named:
        terms = [subject]
    if EMAIL.fullmatch(q):
        terms = [q]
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
        if '代理' in q and row['agency_raw'] != '是':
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
    if terms and not (company or named or '代理' in q or '@' in q or re.search(r'1[3-9]\d{9}', q)):
        history = supplier_search.from_quotes(conn, terms, masked, equipment)
    if not total:
        result['answer'] = '通讯录未找到匹配的联系人。' if current else '尚未导入供应商通讯录。'
    else:
        related = '相关' if not any(score[0] for score in scores.values()) else ''
        result['answer'] = f'通讯录找到 {count} 家{related}公司，共 {total} 条记录。'
    if history and history['company_count']:
        result['history'] = history
        result['answer'] += f"历史报价匹配 {history['company_count']} 家供应商，共 {history['item_count']} 条明细。"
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
