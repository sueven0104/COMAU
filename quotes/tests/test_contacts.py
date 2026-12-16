import json
import openpyxl
import pytest
from fastapi.testclient import TestClient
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
    client = TestClient(server.app)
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
    client = TestClient(server.app)
    query = dict(question='搜索铆接枪的供应商')
    result = client.post('/api/chat', json=query).json()
    stream = client.post('/api/chat/stream', json=query).text
    assert json.loads(stream.split('event: done\ndata: ')[1]) == result
    assert result['history']['suppliers'][1]['products'] == ['拉铆枪']
    assert '内部项目' not in stream
