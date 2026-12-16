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
            assert '@' not in stream and '示例公司' not in stream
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
