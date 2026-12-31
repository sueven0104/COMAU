import io
import openpyxl
import pytest
from fastapi.testclient import TestClient
from .http_client import signed_in_client
from app import db
from app.web import server

def _client(monkeypatch, tmp_path):
    # 每个测试独立数据库连接，避免模块级缓存串库
    conn = db.connect(tmp_path / "test.db")
    server._CONN = conn
    monkeypatch.setattr(server, "get_conn", lambda: conn)
    return signed_in_client(server.app), conn

def _seed(conn):
    fid = conn.execute("""INSERT INTO source_files(path,content_hash,file_type,
        project_code,processed_at) VALUES('D:/a.xlsx','h','.xlsx','BAIC',?)
        RETURNING id""", (server.db.now(),)).fetchone()[0]
    conn.execute("""INSERT INTO quote_items(source_file_id,project_code,supplier,
        category,product_name,spec,brand,model,qty,unit,unit_price,currency,
        tax_included,price_status,quote_date,terms,source_location,confidence,
        needs_review,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (fid, "BAIC", "盛允", "7-Axis", "机器人七轴", "11.5m", "盛允", None, 1, "套",
         100.0, "CNY", 1, "成交价", "2026-09-01", None, "R2", 0.9, 0, server.db.now()))
    conn.commit()
    return fid

def test_chat_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(server.masking, "_enabled", False)
    from app.ingestion.llm_client import FakeLLMClient
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    fake = FakeLLMClient(chat_responses=[
        {"categories": ["7-Axis"]}, "七轴成交价100元 [来源:a.xlsx R2]"])
    monkeypatch.setattr(server, "get_query_llm", lambda: fake)
    r = tc.post("/api/chat", json={"question": "七轴价格"})
    assert r.status_code == 200
    body = r.json()
    assert "100" in body["answer"] and body["matched_count"] == 1


@pytest.mark.parametrize("column,label,value", [
    ("product_name", "品名", "样品抓手机加外包"),
    ("product_name", "品名", "电话线接头"),
    ("spec", "规格", "邮箱安装座"),
    ("model", "型号", "手机ABC-001"),
    ("brand", "品牌", "电话牌"),
])
@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/chat/stream"])
def test_contact_words_in_quote_fields_do_not_route_to_directory(monkeypatch, tmp_path, column, label, value, endpoint):
    import json

    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    conn.execute(f"UPDATE quote_items SET {column}=?", (value,))
    conn.commit()
    monkeypatch.setattr(server.masking, "_enabled", False)

    def unexpected(*args, **kwargs):
        raise AssertionError("精确报价查询不应进入通讯录或调用模型")

    monkeypatch.setattr(server.contacts, "lookup", unexpected)
    monkeypatch.setattr(server, "get_query_llm", unexpected)
    r = tc.post(endpoint, json={"question": f"查询{label} {value} 报价明细"})
    assert r.status_code == 200
    if endpoint.endswith("stream"):
        done = next(b for b in r.text.strip().split("\n\n") if b.startswith("event: done"))
        body = json.loads(done.split("data: ", 1)[1])
    else:
        body = r.json()
    assert body["matched_count"] == 1
    assert body["selection"]["route"] == "自由提问精确匹配"
    assert len(body["citations"]) == 1


@pytest.mark.parametrize("question", [
    "样品抓手机加外包报价明细",
    "查询品名「样品抓手机加外包」报价明细",
    '查询品名"样品抓手机加外包"报价明细',
    "查询品名“样品抓手机加外包”报价明细",
])
def test_quote_field_with_contact_word_unlabelled_or_quoted(monkeypatch, tmp_path, question):
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    conn.execute("UPDATE quote_items SET product_name='样品抓手机加外包'")
    conn.commit()
    monkeypatch.setattr(server.masking, "_enabled", False)
    response = tc.post("/api/chat", json={"question": question})
    assert response.status_code == 200
    assert response.json()["matched_count"] == 1
    assert response.json()["selection"]["route"] == "自由提问精确匹配"


@pytest.mark.parametrize("question,mode", [
    ("盛允的联系电话是多少？", ""),
    ("盛允的报价和联系人电话是什么？", ""),
    ("查询品名 样品抓手机加外包 报价明细", "directory"),
])
@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/chat/stream"])
def test_contact_intent_and_explicit_directory_mode(monkeypatch, tmp_path, question, mode, endpoint):
    import json

    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    conn.execute("UPDATE quote_items SET product_name='样品抓手机加外包'")
    conn.commit()
    calls = []

    def lookup(conn, question, page, company, version, mode):
        calls.append((page, company, version, mode))
        return {"kind": "supplier_contacts", "matched_count": 0, "masked": False}

    monkeypatch.setattr(server.contacts, "lookup", lookup)
    response = tc.post(endpoint, json={"question": question, "mode": mode,
        "directory_page": 2, "directory_company": "盛允", "directory_version": "v1"})
    assert response.status_code == 200
    if endpoint.endswith("stream"):
        done = next(b for b in response.text.strip().split("\n\n") if b.startswith("event: done"))
        body = json.loads(done.split("data: ", 1)[1])
    else:
        body = response.json()
    assert body["kind"] == "supplier_contacts"
    assert calls == [(2, "盛允", "v1", mode)]


def test_mixed_price_and_contact_query_preserves_choice(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    response = tc.post("/api/chat", json={"question": "盛允的报价和联系人电话是什么？"})
    assert response.status_code == 200
    assert response.json()["kind"] == "supplier_contacts"
    assert response.json()["choose"] is True

def test_query_llm_splits_chat_and_embed(monkeypatch):
    from app.ingestion.llm_client import SplitLLMClient
    # api_key 显式补齐：测试不依赖本机 .env，无 .env 的机器（新克隆/CI）也能跑
    monkeypatch.setattr(server, "CFG", dict(server.CFG, query_model="local-model",
        query_base_url="http://localhost:11434/v1", query_api_key="ollama",
        query_extra_body={"reasoning_effort": "none"}, api_key="test-key"))
    monkeypatch.setattr(server, "_QUERY_LLM", None)
    monkeypatch.setattr(server, "_LLM", None)
    client = server.get_query_llm()
    assert isinstance(client, SplitLLMClient)
    assert client.chat_client.text_model == "local-model"
    assert str(client.chat_client.client.base_url).rstrip("/") == "http://localhost:11434/v1"
    assert client.chat_client.chat_extra_body == {"reasoning_effort": "none"}
    assert client.embed_client is server.get_llm() and server.get_llm().text_model != "local-model"

def test_inquiry_upload_and_draft(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    from app.ingestion.llm_client import FakeLLMClient
    monkeypatch.setattr(server, "get_llm", lambda: FakeLLMClient())
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Inquiry table"
    ws.append(["Product", "Brand", "Qty", "Description"])
    ws.append(["7-Axis七轴 机器人七轴", "盛允", 2, "11.5m"])
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    r = tc.post("/api/inquiry/upload", files={"file": ("inq.xlsx", buf,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200
    data = r.json()
    assert data["results"][0]["tier"] == "精确匹配"
    r2 = tc.get(f"/api/inquiry/{data['batch_id']}/draft.xlsx")
    assert r2.status_code == 200 and len(r2.content) > 1000
    draft = openpyxl.load_workbook(io.BytesIO(r2.content))["Inquiry table"]
    assert draft["A1"].value == "Product" and draft["D2"].value == "11.5m"
    assert draft["E1"].value == "建议单价"
    assert draft["E2"].value == round(data["results"][0]["suggested_price"])
    assert draft["F1"].value == "修改单价"
    assert draft["F2"].value == round(data["results"][0]["suggested_price"])
    assert tc.get(f"/api/inquiry/{data['batch_id']}/filled.xlsx").status_code == 404


def test_equipment_draft_edit_and_fill_from_draft_endpoints(monkeypatch, tmp_path):
    monkeypatch.setattr(server.masking, "_enabled", False)
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    conn.execute("UPDATE quote_items SET tax_included=0, unit_price=1234.6")
    conn.commit()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "设备清单"
    ws.append(["设备名称", "规格型号", "数量", "单位", "单价", "备注"])
    ws.append(["机器人七轴", "11.5m", 2, "套", None, "测试"])
    ws.append(["未命中设备", "", 1, "套", None, ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = tc.post("/api/inquiry/upload", files={"file": ("eq.xlsx", buf,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200
    batch_id = r.json()["batch_id"]
    assert r.json()["form"]["equipment"] is True

    # 1. 下载核价草稿：检查整数、绿色、修改单价列与条件格式
    r_draft = tc.get(f"/api/inquiry/{batch_id}/draft.xlsx")
    assert r_draft.status_code == 200
    dwb = openpyxl.load_workbook(io.BytesIO(r_draft.content))
    dws = dwb["设备清单"]
    assert dws["G1"].value == "建议单价" and dws["G2"].value == 1235
    assert dws["H1"].value == "修改单价" and dws["H2"].value == 1235
    assert dws["G2"].fill.fill_type == "solid"
    assert dws["H2"].fill.fill_type is None

    # 2. 修改「修改单价」并上传回填原表（同会话 + 独立接口）
    dws["H2"] = 2000
    dws["H3"] = 500
    edited = io.BytesIO()
    dwb.save(edited)
    edited_bytes = edited.getvalue()

    for url in (f"/api/inquiry/{batch_id}/fill-from-draft", "/api/inquiry/fill-from-draft"):
        r_fill = tc.post(url, files={"file": ("eq_核价草稿.xlsx", io.BytesIO(edited_bytes),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert r_fill.status_code == 200
        assert r_fill.headers["X-Fill-Filled"] == "2"
        assert r_fill.headers["X-Fill-Modified"] == "1"
        assert r_fill.headers["X-Fill-Added"] == "1"
        fwb = openpyxl.load_workbook(io.BytesIO(r_fill.content))
        fws = fwb["设备清单"]
        assert fws["E2"].value == 2000 and fws["E3"].value == 500
        assert fws["E2"].fill.fill_type is None
        assert fws["G1"].value is None and fws["H2"].value is None
        assert not fws.column_dimensions["E"].hidden

    # 3. 非法非数字修改单价应返回 422
    dws["H2"] = "待定"
    bad = io.BytesIO()
    dwb.save(bad)
    r_bad = tc.post(f"/api/inquiry/{batch_id}/fill-from-draft", files={"file": ("eq_核价草稿.xlsx",
        io.BytesIO(bad.getvalue()), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r_bad.status_code == 422 and "H2" in r_bad.json()["detail"]

def test_files_endpoint(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    fid = _seed(conn)
    # 同一路径再造两个分片行 + 各 1 条目 → /api/files 应聚合成一行、条目数 3
    now = server.db.now()
    extra = []
    for idx in (1, 2):
        extra.append(conn.execute(
            """INSERT INTO source_files(path,chunk_index,chunk_total,content_hash,
               file_type,project_code,processed_at)
               VALUES('D:/a.xlsx',?,3,'h','.xlsx','BAIC',?) RETURNING id""",
            (idx, now)).fetchone()[0])
    for sf_id in extra:
        conn.execute("""INSERT INTO quote_items(source_file_id,project_code,supplier,
            category,product_name,spec,brand,model,qty,unit,unit_price,currency,
            tax_included,price_status,quote_date,terms,source_location,confidence,
            needs_review,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sf_id, "BAIC", "盛允", "7-Axis", "机器人七轴", "11.5m", "盛允", None, 1,
             "套", 100.0, "CNY", 1, "成交价", "2026-09-01", None, "R2", 0.9, 0, now))
    conn.commit()
    r = tc.get("/api/files")
    assert r.status_code == 200
    files = r.json()["files"]
    assert len(files) == 1                        # 3 个分片行聚合为一行
    assert files[0]["item_count"] == 3

def test_paths_returned_relative(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    fid = conn.execute("""INSERT INTO source_files(path,content_hash,file_type,
        project_code,processed_at) VALUES('D:/Old/COMAU/raw_data/BAIC/报价.xlsx',
        'h','.xlsx','BAIC',?) RETURNING id""", (server.db.now(),)).fetchone()[0]
    conn.commit()
    files = tc.get("/api/files").json()["files"]
    assert files[0]["path"] == "raw_data/BAIC/报价.xlsx"

def test_source_endpoint(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    root = tmp_path / "raw_data"
    (root / "BAIC").mkdir(parents=True)
    (root / "BAIC" / "a.pdf").write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(server, "CFG", dict(server.CFG, data_root_abs=root))
    r = tc.get("/api/source", params={"path": "raw_data/BAIC/a.pdf"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    # 越出 raw_data 根 → 拒绝
    assert tc.get("/api/source", params={"path": "quotes/app/config.py"}).status_code == 400
    assert tc.get("/api/source", params={"path": "raw_data/BAIC/missing.pdf"}).status_code == 404


def test_static_assets():
    tc = TestClient(server.app)
    for path in ("/", "/static/index.html"):
        response = tc.get(path)
        assert response.status_code == 200 and 'data-login="local"' in response.text
        assert 'data-mode="live"' in response.text and 'id="view-chat"' not in response.text
        assert 'data-demo-user="demo"' in response.text and 'data-demo-pass="QuoteIntel2026"' in response.text
    assert tc.post("/api/login", json={}, headers={"X-QuoteIntel": "roadshow"}).status_code == 401
    assert tc.get("/api/files").status_code == 401
    tc = signed_in_client(server.app)
    assert 'id="view-chat"' in tc.get("/").text
    assert tc.get("/static/assets/logo-mark.png").status_code == 200
    assert tc.get("/favicon.ico").status_code == 200


def test_inquiry_upload_releases_file_after_bad_workbook(monkeypatch, tmp_path):
    tc, _ = _client(monkeypatch, tmp_path)
    parse = server.inquiry_mod.parse_inquiry_xlsx
    files = []

    def capture(file):
        files.append(file)
        return parse(file)

    monkeypatch.setattr(server.inquiry_mod, "parse_inquiry_xlsx", capture)
    response = tc.post("/api/inquiry/upload", files={"file": ("invalid.xlsx", b"invalid")})
    assert response.status_code == 422
    assert len(files) == 1 and files[0].closed


def test_slow_inquiry_upload_keeps_other_routes_responsive(monkeypatch, tmp_path):
    import asyncio
    from starlette.testclient import httpx
    from threading import Event
    tc, _ = _client(monkeypatch, tmp_path)
    entered, release = Event(), Event()

    def pause_parse(file):
        entered.set()
        assert release.wait(timeout=5)
        return []

    monkeypatch.setattr(server.inquiry_mod, "parse_inquiry_xlsx", pause_parse)

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=tc.app),
                                     base_url=tc.base_url, cookies=tc.cookies) as client:
            upload = asyncio.create_task(
                client.post("/api/inquiry/upload", files={"file": ("list.xlsx", b"data")}))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                assert not upload.done()
                assert (await client.get("/api/masking")).status_code == 200
                assert not upload.done()
            finally:
                release.set()
                response = await upload
            assert response.status_code == 422

    asyncio.run(check())


def test_quote_workspace(monkeypatch, tmp_path):
    from app.ingestion.llm_client import FakeLLMClient
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    conn.execute("UPDATE quote_items SET price_status='本次报价'")
    assert tc.get('/api/meta').json()['counts'] == {'quote': 1, 'sap': 0}
    monkeypatch.setattr(server.masking, '_enabled', True)
    fake = FakeLLMClient(chat_responses=[{'categories':['错误']},'询价结果'])
    monkeypatch.setattr(server, 'get_query_llm', lambda: fake)
    result = tc.post('/api/chat', json={'question':'比价', 'category':'7-Axis'}).json()
    assert result['masked'] and result['matched_count'] == 1
    ref = result['citations'][0]
    assert ref['key'].startswith('q:') and ref['price_status'] == '本次报价'
    assert not ref.get('source_path') and '盛允' not in str(ref)
    assert result['groups'][0]['报价'] == ref['unit_price']


def test_price_preview(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    tmp_path = tmp_path / 'raw_data'
    tmp_path.mkdir()
    monkeypatch.setitem(server.CFG, 'data_root_abs', str(tmp_path))
    book = openpyxl.Workbook()
    book.active.append(['设备', '单价'])
    book.active.append(['七轴', 100])
    book.save(tmp_path / 'test.xlsx')
    conn.execute("UPDATE source_files SET path='raw_data/test.xlsx'")
    monkeypatch.setattr(server.masking, '_enabled', True)
    assert tc.get('/api/preview/q:1').status_code == 403
    monkeypatch.setattr(server.masking, '_enabled', False)
    assert tc.get('/api/preview/q:1').json()['cell'] == 'B2'
    conn.execute("UPDATE quote_items SET source_location='Sheet Sheet!R2'")
    assert tc.get('/api/preview/q:1').json()['cell'] == 'B2'
    conn.execute('UPDATE quote_items SET unit_price=99')
    assert not tc.get('/api/preview/q:1').json().get('cell')


def test_chat_stream_keeps_masked_citations_and_model_summary(monkeypatch, tmp_path):
    import json
    from app.ingestion.llm_client import FakeLLMClient

    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    monkeypatch.setattr(server.masking, "_enabled", True)

    class StreamClient(FakeLLMClient):
        def chat_stream(self, system, user):
            assert "记录 1" in user and "盛允" not in user
            yield "供应商 A [来源:记录 1]"
            yield "\n这笔已成交，可以用来核对预算。"

    monkeypatch.setattr(server, "get_query_llm", lambda: StreamClient(chat_responses=[{}]))
    r = tc.post("/api/chat/stream", json={"question": "查价", "project": "BAIC", "status": "成交价"})
    blocks = r.text.strip().split("\n\n")
    assert [b.splitlines()[0] for b in blocks] == [
        "event: meta", "event: delta", "event: delta", "event: done"]
    meta, first, last, done = [json.loads(b.split("data: ")[1]) for b in blocks]
    assert meta["citations"] == done["citations"]
    assert meta["citations"][0]["source_location"] == "第 2 行"
    assert "source_path" not in r.text and "盛允" not in r.text
    assert done["answer"] == first["text"] + last["text"]


def test_project_coverage_excludes_other_projects(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    fid = _seed(conn)
    db.insert_quote_items(conn, fid, "BAIC", [
        {"category": "7-Axis", "product_name": "七轴"},
        {"category": "Cable 线缆", "product_name": "线缆"},
    ])
    conn.execute("UPDATE quote_items SET item_project='CD6' WHERE category='Cable 线缆'")
    meta = tc.get("/api/meta").json()
    assert meta["project_category_counts"] == {"BAIC": {"7-Axis": 2}, "CD6": {"Cable 线缆": 1}}
    assert len(meta["category_stats"]) == 2


def test_meta_lists_all_searchable_categories(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    fid = _seed(conn)
    names = [f"分类{i}" for i in range(10)]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"category": name} for name in names + ["其他", "Commercial 商务费用"]
    ])
    stats = tc.get("/api/meta").json()["category_stats"]
    assert {row["name"] for row in stats[:-2]} == {"7-Axis", *names}
    assert {row["name"] for row in stats[-2:]} == {"其他", "Commercial 商务费用"}


def test_home_local_paging_and_stream(monkeypatch, tmp_path):
    import json
    tc, conn = _client(monkeypatch, tmp_path)
    fid = _seed(conn)
    db.insert_quote_items(conn, fid, "BAIC", [
        {"category": "7-Axis", "supplier": "盛允", "product_name": "滑台",
         "unit_price": 88, "price_status": "本次报价"} for _ in range(25)])
    monkeypatch.setattr(server.masking, "_enabled", True)
    monkeypatch.setattr(server, "get_query_llm", lambda: 1 / 0)
    body = dict(question="BAIC 七轴 各家报价对比？", project="BAIC", category="7-Axis")
    stream = tc.post("/api/chat/stream", json=body).text
    assert "盛允" not in stream and "source_path" not in stream
    meta, delta, done = [json.loads(b.split("data: ")[1]) for b in stream.strip().split("\n\n")]
    assert meta["citations"] == done["citations"] and delta["text"] == done["answer"]
    assert done["matched_count"] == 26 and done["overview"]["pages"] == 2
    last = tc.post("/api/chat", json=dict(body, page=1)).json()
    assert len(last["citations"]) == 2
    assert len({r["key"] for r in done["citations"] + last["citations"]}) == 26


def test_scope_coverage(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    empty = {"quote": 0, "sap": 0, "suppliers": 0, "years": []}
    assert tc.get("/api/coverage").json() == empty
    fid = _seed(conn)
    db.insert_quote_items(conn, fid, "BAIC", [
        {"item_project": "CD6", "category": "7-Axis", "supplier": "乙",
         "quote_date": "2023-02-29"},
        {"category": "Cable 线缆", "supplier": "   "},
    ])
    sap_id = conn.execute("""
        INSERT INTO sap_po_files(path,file_name,content_hash,imported_at)
        VALUES ('orders.xlsx','orders.xlsx','h',?) RETURNING id""", (db.now(),)).fetchone()[0]
    conn.executemany("""
        INSERT INTO sap_po_items(sap_file_id,wbs_element,category,vendor_name,po_date,created_at)
        VALUES (?,?,?,?,?,?)""", [
        (sap_id, "BAIC-01-2", "7-Axis", "盛允", "2024-02-29 00:00:00", db.now()),
        (sap_id, "CD6", "7-Axis", "乙", "2026-01-02", db.now()),
        (sap_id, None, "其他", None, None, db.now()),
    ])
    assert tc.get("/api/coverage").json() == {
        "quote": 3, "sap": 3, "suppliers": 2,
        "years": [{"year": 2024, "quote": 0, "sap": 1},
                  {"year": 2026, "quote": 1, "sap": 1}],
    }
    assert tc.get("/api/coverage", params={"project": "baic", "category": "7-axis"}).json() == {
        "quote": 1, "sap": 1, "suppliers": 1,
        "years": [{"year": 2024, "quote": 0, "sap": 1},
                  {"year": 2026, "quote": 1, "sap": 0}],
    }
    assert tc.get("/api/coverage", params={"project": "CD6"}).json() == {
        "quote": 1, "sap": 1, "suppliers": 1,
        "years": [{"year": 2026, "quote": 0, "sap": 1}],
    }
    assert tc.get("/api/coverage", params={"category": "Cable 线缆"}).json() == dict(empty, quote=1)
    assert tc.get("/api/coverage", params={"project": "BAIC", "category": "其他"}).json() == empty


def test_home_totals_do_not_count_returns_and_allocation_lines(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    conn.execute("INSERT INTO sap_po_files(id,path,file_name,content_hash,imported_at) "
                 "VALUES (1,'orders.xlsx','orders.xlsx','h','today')")
    conn.executemany("INSERT INTO sap_po_items(sap_file_id,po_qty,order_value,category,"
                     "vendor_name,created_at) VALUES (1,?,?,?,?, 'today')",
                     [(1, 200, "A", "甲"), (0, 0, "A", "甲"), (2, -100, "B", "乙")])
    meta = tc.get("/api/meta").json()
    assert meta["counts"]["sap"] == tc.get("/api/coverage").json()["sap"] == 1
    assert meta["category_stats"] == [{"name": "A", "count": 1}]
    assert meta["suppliers"] == ["甲"] and meta["categories"] == ["A"]


def test_files_includes_sap_and_static_no_cache_and_preview_tolerance(monkeypatch, tmp_path):
    from app.web.preview import excel_excerpt
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    sap_root = tmp_path / "SAP"
    sap_root.mkdir()
    sap_file = sap_root / "CD6.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["Product", "Price"])
    wb.active.append(["Pump", 100.000000001])
    wb.save(sap_file)
    monkeypatch.setattr(server, "CFG", dict(server.CFG, sap_root_abs=sap_root))
    conn.execute("INSERT INTO sap_po_files(id,path,file_name,content_hash,purchasing_group,row_count,imported_at) "
                 "VALUES(1,?,'CD6.xlsx','h','CD6',1,'2026-10-01')", (str(sap_file),))
    conn.execute("INSERT INTO sap_po_items(sap_file_id,row_no,purchase_order,po_item,material_desc,created_at) "
                 "VALUES(1,2,'PO1','10','Pump','2026-10-01')")
    conn.commit()
    files = tc.get("/api/files").json()["files"]
    assert {f["origin"] for f in files} == {"quote", "sap"}
    sap_entry = next(f for f in files if f["origin"] == "sap")
    assert sap_entry["path"] == "SAP/CD6.xlsx" and sap_entry["item_count"] == 1
    for asset in ("/static/app.css", "/static/app.js", "/static/chat.js", "/static/theme-light.css",
                  "/static/depth.css", "/static/depth.js", "/static/chat-motion.css",
                  "/static/insights.css", "/static/insights.js", "/static/price-chart.css",
                  "/static/price-chart.js", "/static/match-chart.css", "/static/match-chart.js"):
        r = tc.get(asset)
        assert r.status_code == 200 and r.headers.get("cache-control") == "no-cache"
    excerpt = excel_excerpt(sap_file, {"origin": "sap", "source_location": "PO PO1/10 行2", "unit_price": 100.0})
    assert excerpt["cell"] == "B2"
