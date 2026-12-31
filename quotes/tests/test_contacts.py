import json
import openpyxl
import pytest
from .http_client import signed_in_client
from app import db, masking, contacts
from app.web import server


def test_directory(tmp_path, monkeypatch):
    conn = db.connect(':memory:')
    path = tmp_path / 'contacts.xlsx'
    book = openpyxl.Workbook()
    s = book.active
    s.title = 'DB'
    s.append('姓名 邮箱 电话 公司名称 是否代理 品牌 商品 品牌商品 备注'.split())
    row = ['陈工','陈 <a@example.com>；b@example.com',123,'示例公司','是','ABC','滚床']
    s.append(row)
    s.append(row)
    s.append(['林工','a@example.com',None,'示例公司',None,None,'电机',None,'离职'])
    book.save(path)
    contacts.load(conn, path)
    assert not conn.execute('select * from supplier_contacts').fetchall()
    for _ in range(2):
        contacts.load(conn, path, True)
    assert conn.execute('select count(*) from supplier_contacts').fetchone()[0] == 3
    monkeypatch.setattr(server, 'get_conn', lambda: conn)
    monkeypatch.setattr(server, 'get_query_llm', lambda: pytest.fail('unexpected model call'))
    client = signed_in_client(server.app)
    q = dict(question='做滚床的供应商有哪些？')
    for masked in (True, False):
        monkeypatch.setattr(masking, '_enabled', masked)
        result = client.post('/api/chat', json=q).json()
        stream = client.post('/api/chat/stream', json=q).text
        assert json.loads(stream.split('event: done\ndata: ')[1]) == result
        assert result['matched_count'] == 2
        if masked:
            assert result['masked'] is True
            assert '示例公司' not in stream and '陈工' not in stream
            assert 'a@example.com' not in stream and 'b@example.com' not in stream
            card = result['suppliers'][0]
            assert card['company'] == '示***' and card['ref']
            people = card['contacts']
            assert len(people) == 1
            assert people[0]['name'] == '陈*'
            assert people[0]['phone'] == '***'
            assert [e['address'] for e in people[0]['emails']] == ['a*@e***.com', 'b*@e***.com']
            assert all(not e['copyable'] for e in people[0]['emails'])
            follow = client.post('/api/chat', json=dict(
                question='他们的邮箱呢？', original='他们的邮箱呢？',
                mode='directory', directory_company=card['ref'])).json()
            assert follow['matched_count'] == 3
            assert follow['suppliers'][0]['company'] == '示***'
        else:
            people = result['suppliers'][0]['contacts']
            assert len(people) == 1
            assert [e['address'] for e in people[0]['emails'] if e['copyable']] == ['b@example.com']
    assert contacts.lookup(conn,'滚床各家供应商报价对比') is None
    assert contacts.lookup(conn,'ABC滚床代理商怎么联系')['matched_count'] == 2
    assert not contacts.lookup(conn,'不存在的供应商邮箱')['matched_count']
    s.title = 'Other'
    book.save(path)
    with pytest.raises(ValueError):
        contacts.load(conn, path, True)
    assert conn.execute('select count(*) from supplier_contacts').fetchone()[0] == 3


def test_masked_pagination_and_remarks(tmp_path, monkeypatch):
    conn = db.connect(':memory:')
    path = tmp_path / 'contacts.xlsx'
    book = openpyxl.Workbook()
    s = book.active
    s.title = 'DB'
    s.append('姓名 邮箱 电话 公司名称 是否代理 品牌 商品 品牌商品 备注'.split())
    for i in range(6):
        s.append([f'联系人{i}', f'user{i}@example.com', f'1380013800{i}', f'示例公司{i}',
                  None, '品牌', '滚床', None, f'备注内部{i}'])
    book.save(path)
    contacts.load(conn, path, True)
    monkeypatch.setattr(masking, '_enabled', True)
    first = contacts.lookup(conn, '做滚床的供应商有哪些？')
    second = contacts.lookup(conn, '做滚床的供应商有哪些？', page=1)
    assert first['more'] and not second['more']
    assert len(first['suppliers']) == 5 and len(second['suppliers']) == 1
    assert first['company_count'] == 6 and first['matched_count'] == 6
    contact = first['suppliers'][0]['contacts'][0]
    assert contact['remarks'] == ''
    assert contact['phone'] == '138******00'
    assert contact['emails'][0]['address'] == 'u***@e***.com'
    dumped = json.dumps(first, ensure_ascii=False)
    for raw in ('示例公司', '联系人0', 'user0@example.com', '13800138000', '备注内部'):
        assert raw not in dumped
    ref = first['suppliers'][0]['ref']
    follow = contacts.lookup(conn, '他们的邮箱呢？', company=ref, mode='directory')
    assert follow['matched_count'] == 1
    assert follow['suppliers'][0]['company'] == '示***'


@pytest.fixture
def supplier_search(tmp_path, monkeypatch):
    monkeypatch.setattr(masking, '_enabled', False)
    conn = db.connect(':memory:')
    path = tmp_path / 'directory.xlsx'
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = 'DB'
    sheet.append(contacts.FIELDS)
    for company, brand, product, agent in [
        ('示例一厂', 'BOLLHOFF', 'RIVET铆接', '是'),
        ('示例二厂', 'BOLLHOFF', 'RIVET拉铆', ''),
        ('示例三厂', 'TOX', '冲铆', ''),
        ('示例四厂', 'ABC', '气动铆接枪', ''),
        ('配件厂', 'ABC', '铆模检测', ''),
        ('配件厂', 'ABC', '焊枪', ''),
        ('配件厂', 'ABC', '铆接管线包', ''),
        ('配件厂', 'ABC', '铆接枪支架', ''),
    ]:
        sheet.append(['赵工', 'zhao@example.com', None, company, agent, brand, product, None])
    book.save(path)
    contacts.load(conn, path, True)
    fid = db.upsert_source_file(conn, dict(
        path='内部报价.xlsx', content_hash='h', file_type='.xlsx', project_code='P',
        email_subject=None, email_from=None, email_date=None, email_body=None, processed_at=db.now()))
    db.insert_quote_items(conn, fid, 'P', [
        dict(supplier=supplier, brand=brand, product_name=product, unit_price=123456.78)
        for supplier, brand, product in [
            ('历史甲厂', 'BOLLHOFF', '气动拉铆枪'),
            ('历史甲厂', 'BOLLHOFF', '电动拉铆枪'),
            ('历史乙厂', 'ABC', '铆接枪'),
            ('历史丙厂', 'XYZ', '滚床'),
            ('配件厂', 'ABC', '铆接管线包'),
            ('维修厂', 'ABC', '拉铆枪维修服务'),
            ('汇总厂', 'ABC', '拉铆枪合计'),
            (None, 'ABC', '拉铆枪'),
        ]
    ])
    yield conn
    conn.close()


def test_supplier_search_ranks_and_separates_sources(supplier_search):
    result = contacts.lookup(supplier_search, '做铆接枪的供应商有哪些？')
    assert result['matched_count'] == result['company_count'] == 4
    assert result['suppliers'][0]['company'] == '示例四厂'
    assert [s['match_kind'] for s in result['suppliers']] == ['direct'] + ['related'] * 3
    assert {c['product']: c['match_kind'] for s in result['suppliers'] for c in s['contacts']} == {
        '气动铆接枪': 'direct', 'RIVET铆接': 'related', 'RIVET拉铆': 'related', '冲铆': 'related'}
    history = result['history']
    assert (history['company_count'], history['item_count']) == (2, 3)
    assert [(s['company'], s['match_kind'], s['item_count']) for s in history['suppliers']] == [
        ('历史乙厂', 'direct', 1), ('历史甲厂', 'related', 2)]
    assert contacts.lookup(supplier_search, '铆接枪各家供应商报价对比') is None


def test_supplier_search_respects_brand_and_agency(supplier_search):
    result = contacts.lookup(supplier_search, 'bollhoff 铆接枪供应商')
    assert {s['company'] for s in result['suppliers']} == {'示例一厂', '示例二厂'}
    assert [s['company'] for s in result['history']['suppliers']] == ['历史甲厂']
    agency = contacts.lookup(supplier_search, '铆接枪代理商怎么联系？')
    assert [s['company'] for s in agency['suppliers']] == ['示例一厂']
    assert not agency.get('history', {}).get('suppliers')
    assert contacts.lookup(supplier_search, 'BOLLHOFF铆接枪') == result
    pneumatic = contacts.lookup(supplier_search, '气动铆接枪')
    assert pneumatic['history']['item_count'] == 1
    assert pneumatic['history']['suppliers'][0]['products'] == ['气动拉铆枪']
    parts = contacts.lookup(supplier_search, '铆接枪支架供应商')
    assert [s['company'] for s in parts['suppliers']] == ['配件厂']


def test_supplier_search_without_contacts(supplier_search):
    result = contacts.lookup(supplier_search, '做滚床的供应商有哪些？')
    assert not result['matched_count'] and not result['suppliers']
    assert [s['company'] for s in result['history']['suppliers']] == ['历史丙厂']


def test_supplier_search_mixed_quote_matches(supplier_search):
    supplier_search.execute("UPDATE quote_items SET supplier='历史甲厂' WHERE supplier='历史乙厂'")
    history = contacts.lookup(supplier_search, '铆接枪')['history']
    assert history['company_count'] == 1
    supplier, = history['suppliers']
    assert supplier['direct_count'] == 1 and supplier['item_count'] == 3
    assert supplier['products'][0] == '铆接枪'


@pytest.mark.parametrize('question', ['铆接枪', '铆枪供应商', '拉铆枪供应商', 'Rivet Gun', '铆接枪的供应商有哪几家？'])
def test_supplier_search_masked_aliases(supplier_search, question, monkeypatch):
    monkeypatch.setattr(masking, '_enabled', True)
    result = contacts.lookup(supplier_search, question)
    assert result['kind'] == 'supplier_contacts' and result['matched_count']
    assert any(s['item_count'] == 2 for s in result['history']['suppliers'])
    dumped = json.dumps(result, ensure_ascii=False)
    for raw in ('历史甲厂', '历史乙厂', '示例一厂', '赵工', 'zhao@example.com', '内部报价.xlsx', '123456.78'):
        assert raw not in dumped


def test_supplier_search_stream_and_masked_product_labels(supplier_search, monkeypatch):
    monkeypatch.setattr(masking, '_enabled', True)
    monkeypatch.setattr(server, 'get_conn', lambda: supplier_search)
    monkeypatch.setattr(server, 'get_query_llm', lambda: pytest.fail('unexpected model call'))
    supplier_search.execute("UPDATE quote_items SET product_name='内部项目 气动拉铆枪' WHERE product_name='气动拉铆枪'")
    client = signed_in_client(server.app)
    query = dict(question='搜索铆接枪的供应商')
    result = client.post('/api/chat', json=query).json()
    stream = client.post('/api/chat/stream', json=query).text
    assert json.loads(stream.split('event: done\ndata: ')[1]) == result
    assert result['history']['suppliers'][1]['products'] == ['拉铆枪']
    assert '内部项目' not in stream


@pytest.fixture
def equipment_directory(supplier_search):
    conn = supplier_search
    rows = [
        ('甲厂', 'ABC', 'SEALING涂胶', '是'),
        ('乙厂', 'ABC', '涂胶设备', ''),
        ('丙厂', 'DEF', 'Sealing', '是'),
        ('视觉厂', '', '涂胶视觉检测设备', ''),
        ('改造厂', '', '涂胶设备利旧改造', ''),
        ('维修厂', '', '涂胶系统维修', ''),
        ('备件厂', '', '涂胶系统备件', ''),
        ('涂胶公司', '涂胶', '电机', ''),
        ('检测厂', '', 'Vision Sealing Check', ''),
        ('丁厂', '', 'EXHAUSTING除尘', ''),
        ('戊厂', '', '冷却设备', ''),
        ('己厂', '', '滚床、滑台', ''),
    ]
    conn.executemany("""INSERT INTO supplier_contacts
        (company_name, brand, product, agency_raw, row_no, contact_name, phone, emails_json,
         raw_row_json, review_flags_json, source_key, source_file, content_hash, sheet_name, imported_at)
        VALUES (?, ?, ?, ?, ?, '张工', '', '[]', '[]', '[]', 'test', 'test.xlsx', 'hash', 'DB', ?)""",
        [(*row, i, db.now()) for i, row in enumerate(rows, 20)])
    fid = conn.execute('SELECT id FROM source_files').fetchone()[0]
    db.insert_quote_items(conn, fid, 'P', [
        dict(supplier='整机厂', product_name='自动涂胶系统', brand='ABC'),
        dict(supplier='其他厂', product_name='手动涂胶设备'),
        dict(supplier='零件厂', product_name='涂胶系统管线包'),
        dict(supplier='检测厂', product_name='涂胶检测系统'),
        dict(supplier='备件厂', product_name='胶嘴', category='Sealing 涂胶'),
    ])
    return conn


def test_directory_expands_product_even_with_exact_quote(equipment_directory):
    result = contacts.lookup(equipment_directory, '做涂胶系统的供应商有哪些？')
    assert result['company_count'] == 3
    assert '涂胶' in result['answer']
    assert {s['company'] for s in result['suppliers']} == {'甲厂', '乙厂', '丙厂'}
    assert all(s['match_kind'] == 'related' for s in result['suppliers'])
    assert result['history']['item_count'] == 1
    assert result['history']['suppliers'][0]['company'] == '整机厂'
    assert result['history']['suppliers'][0]['match_kind'] == 'direct'


@pytest.mark.parametrize('question, companies', [
    ('涂胶系统', {'甲厂', '乙厂', '丙厂'}),
    ('涂胶系统的供应商还有哪些？', {'甲厂', '乙厂', '丙厂'}),
    ('Sealing System供应商', {'甲厂', '乙厂', '丙厂'}),
    ('SEALING系统供应商', {'甲厂', '乙厂', '丙厂'}),
    ('ABC涂胶系统供应商', {'甲厂', '乙厂'}),
    ('ABC 涂胶系统代理商怎么联系？', {'甲厂'}),
    ('除尘系统供应商', {'丁厂'}),
    ('冷却装置供应商', {'戊厂'}),
    ('滚床设备供应商', {'己厂'}),
    ('涂胶系统备件供应商', {'备件厂'}),
])
def test_equipment_names_preserve_scope(equipment_directory, question, companies):
    result = contacts.lookup(equipment_directory, question)
    assert result and {s['company'] for s in result['suppliers']} == companies
    if '代理商' in question:
        assert not result.get('history')


def test_equipment_matches_across_sources_keep_priority(equipment_directory):
    result = contacts.lookup(equipment_directory, '涂胶设备供应商')
    assert [(s['company'], s['match_kind']) for s in result['suppliers']] == [
        ('乙厂', 'direct'), ('甲厂', 'related'), ('丙厂', 'related')]
    result = contacts.lookup(equipment_directory, '滚床设备供应商')
    assert result['history']['suppliers'][0]['match_kind'] == 'related'
    assert result['history']['suppliers'][0]['products'] == ['滚床']
    assert contacts.lookup(equipment_directory, '涂胶系统各家供应商报价对比') is None
    assert contacts.lookup(equipment_directory, '自动涂胶系统供应商')['company_count'] == 0


def test_equipment_preserves_size_and_does_not_match_other_machines(equipment_directory):
    conn = equipment_directory
    fid = conn.execute('SELECT id FROM source_files').fetchone()[0]
    db.insert_quote_items(conn, fid, 'P', [
        dict(supplier='小容量厂', product_name='5加仑自动涂胶系统'),
        dict(supplier='大容量厂', product_name='55加仑自动涂胶系统'),
        dict(supplier='机器人厂', product_name='固定涂胶机器人'),
        dict(supplier='监控厂', product_name='涂胶AI监控'),
        dict(supplier='辅件厂', product_name='涂胶+视觉 双胶枪空包'),
    ])
    for query in ('5加仑自动涂胶系统', '5加仑的自动涂胶系统', '5 加仑自动涂胶系统', '自动涂胶系统 5加仑'):
        sized = contacts.lookup(conn, query + '供应商')
        assert [s['company'] for s in sized['history']['suppliers']] == ['小容量厂']
    machine = contacts.lookup(conn, '涂胶机供应商')
    assert {s['company'] for s in machine['history']['suppliers']} == {
        '小容量厂', '大容量厂', '整机厂', '其他厂'}


def test_equipment_qualifier_must_not_match_email(equipment_directory):
    conn = equipment_directory
    conn.execute("UPDATE supplier_contacts SET emails_json=? WHERE company_name='丙厂'",
                 (json.dumps([dict(address='abc@example.com', copyable=True)]),))
    result = contacts.lookup(conn, 'ABC 涂胶系统供应商')
    assert {s['company'] for s in result['suppliers']} == {'甲厂', '乙厂'}


def test_equipment_modifiers_and_accessory_categories(equipment_directory):
    conn = equipment_directory
    conn.execute("UPDATE supplier_contacts SET company_name='某自动化公司' WHERE company_name='乙厂'")
    assert not contacts.lookup(conn, '自动 涂胶系统供应商')['matched_count']
    fid = conn.execute('SELECT id FROM source_files').fetchone()[0]
    db.insert_quote_items(conn, fid, 'P', [
        dict(supplier='线缆厂', product_name='滚床', category='Cable 线缆'),
        dict(supplier='管线厂', product_name='拧紧 单枪/双枪', category='Dressing 管线包'),
        dict(supplier='软件厂', product_name='自动涂胶', category='Software'),
    ])
    assert contacts.lookup(conn, '滚床设备供应商')['history']['item_count'] == 1
    assert not contacts.lookup(conn, '拧紧系统供应商').get('history')
    assert '软件厂' not in {s['company'] for s in contacts.lookup(conn, '涂胶装置供应商')['history']['suppliers']}


@pytest.mark.parametrize('question', [
    '滚床找谁买？',
    '滚床能选哪几家？',
    '谁做滚床',
    '哪家做滚床',
    '滚床 厂家',
    '滚床 生产厂家',
    '滚床 厂商',
    '滚床 供货商',
    '滚床 制造商',
    '滚床 联系方式',
    '滚床 联系方法',
    '滚床 联系人',
    '滚床 联系人员',
    '滚床 联络人',
    '滚床 联络方式',
    '滚床 电话号码',
    '滚床 对接人',
    '滚床 负责人',
    '滚床 销售',
    '滚床 业务员',
    '滚床 座机',
    '滚床 微信',
    '帮我查下滚床的联络人',
    '看看滚床的联系人',
])
def test_natural_language_contact_and_vendor_synonyms(equipment_directory, question):
    result = contacts.lookup(equipment_directory, question)
    assert result and result['kind'] == 'supplier_contacts'
    assert [s['company'] for s in result['suppliers']] == ['己厂']


@pytest.mark.parametrize('question', [
    '视觉能选哪几家？',
    '视觉 联络人',
    '视觉 厂家',
    '我想查一下甲厂的联络人',
    '甲厂公司的联系方式',
])
def test_user_natural_queries_and_company_suffixes(equipment_directory, question):
    result = contacts.lookup(equipment_directory, question)
    assert result and result['matched_count'] >= 1


def test_modifier_product_split_and_broad_hint(equipment_directory):
    conn = equipment_directory
    fid = conn.execute('SELECT id FROM source_files').fetchone()[0]
    db.insert_quote_items(conn, fid, 'P', [
        dict(supplier='焊枪甲厂', product_name='手动钢点焊枪', category='Welding Gun 焊枪'),
        dict(supplier='焊枪乙厂', product_name='手动中频一体化焊枪', category='Welding Gun 焊枪'),
    ])
    result = contacts.lookup(conn, '手动焊枪有什么推荐厂家？')
    assert result and result['kind'] == 'supplier_contacts'
    assert {s['company'] for s in result['history']['suppliers']} == {'焊枪甲厂', '焊枪乙厂'}
    assert '焊枪' in result['answer']


def test_category_fallback_and_price_guards(equipment_directory):
    for q in ('联系方式', '厂家', '联系人', '联络人', '找谁买', '能选哪几家'):
        res = contacts.lookup(equipment_directory, q, category='Roller bed 滚床')
        assert res and [s['company'] for s in res['suppliers']] == ['己厂']
    for price_q in ('滚床各家厂家报价对比', '滚床哪家最便宜？', '滚床哪家最低？', '视觉预算大概多少'):
        assert contacts.lookup(equipment_directory, price_q) is None
    mixed = contacts.lookup(equipment_directory, '甲厂的报价和联络人是谁？')
    assert mixed and mixed['choose'] is True
