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
