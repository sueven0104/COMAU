import io
import openpyxl
from fastapi.testclient import TestClient
from app import db
from app.web import server

def _client(monkeypatch, tmp_path):
    # 每个测试独立数据库连接，避免模块级缓存串库
    conn = db.connect(tmp_path / "test.db")
    server._CONN = conn
    monkeypatch.setattr(server, "get_conn", lambda: conn)
    return TestClient(server.app), conn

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
    from app.ingestion.llm_client import FakeLLMClient
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    fake = FakeLLMClient(chat_responses=[
        {"categories": ["7-Axis"]}, "七轴成交价100元 [来源:a.xlsx R2]"])
    monkeypatch.setattr(server, "get_query_llm", lambda: fake)
    r = tc.post("/api/chat", json={"question": "七轴价格"})
    assert r.status_code == 200
    body = r.json()
    assert body["price_summaries"][0]["currency"] == "CNY" and body["matched_count"] == 1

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
    from app import masking
    monkeypatch.setattr(masking, "_enabled", True)
    monkeypatch.setattr(masking, "_coefficient", 0.8)
    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    from app.ingestion.llm_client import FakeLLMClient
    monkeypatch.setattr(server, "get_llm", lambda: FakeLLMClient())
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Inquiry table"
    ws.append(["Product", "Brand", "Qty"])
    ws.append(["7-Axis七轴 机器人七轴 11.5m", "盛允", 2])
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    r = tc.post("/api/inquiry/upload", files={"file": ("inq.xlsx", buf,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200
    data = r.json()
    assert data["results"][0]["tier"] == "精确匹配"
    assert data["masked"]
    tc.post("/api/masking", json={"enabled": False})
    with conn:
        conn.execute("UPDATE source_files SET path='D:/renamed.xlsx', content_hash='next'")
        conn.execute("UPDATE quote_items SET source_location='R99', unit_price=900")
    r2 = tc.get(f"/api/inquiry/{data['batch_id']}/draft.xlsx")
    assert r2.status_code == 200 and len(r2.content) > 1000
    with io.BytesIO(r2.content) as stream:
        draft = openpyxl.load_workbook(stream)
        assert draft.active["F2"].value == data["results"][0]["suggested_price"] == 80
        assert draft.active["P2"].value == "演示金额"
        assert list(draft["溯源明细"].values)[1][2:] == ("D:/a.xlsx", "R2", "h")
        draft.close()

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


def test_static_assets(monkeypatch, tmp_path):
    tc, _ = _client(monkeypatch, tmp_path)
    assert tc.get("/").status_code == 200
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
    import httpx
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
                                     base_url="http://test") as client:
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


def test_sap_project_is_consistent_in_meta_and_chat(monkeypatch, tmp_path):
    from app import masking
    from app.ingestion.llm_client import FakeLLMClient
    tc, conn = _client(monkeypatch, tmp_path)
    with conn:
        fid = conn.execute(
            "INSERT INTO sap_po_files(path,file_name,content_hash,imported_at) "
            "VALUES ('D:/COMAU/SAP/po.xlsx','po.xlsx','h',?) RETURNING id", (db.now(),)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO sap_po_items(sap_file_id,wbs_element,material_desc,net_price,"
            "currency,order_unit,created_at,purchase_order,po_item,row_no) "
            "VALUES (?,'WBS123-A1','驱动器',99,'CNY','套',?,'123','10',3)", (fid, db.now()))
    monkeypatch.setattr(masking, "_enabled", False)
    monkeypatch.setattr(server, "get_query_llm", lambda: FakeLLMClient(
        chat_responses=[{"projects": ["WBS123"]}, "可核对订单约定。"]))
    assert "WBS123" in tc.get("/api/meta").json()["projects"]
    result = tc.post("/api/chat", json={"question": "WBS123 驱动器价格"}).json()
    assert result["matched_count"] == 1
    assert result["price_summaries"][0]["min"]["amount"] == 99
    assert result["citations"][0]["source_path"] == "SAP/po.xlsx"


def test_stream_publishes_structured_prices_even_if_explanation_fails(monkeypatch, tmp_path):
    import json
    from app import masking
    from app.ingestion.llm_client import FakeLLMClient, LLMError

    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    monkeypatch.setattr(masking, "_enabled", False)
    monkeypatch.setattr(server, "get_query_llm", lambda: FakeLLMClient(
        chat_responses=[{"projects": ["BAIC"]}, LLMError("模型暂不可用")]))
    response = tc.post("/api/chat/stream", json={"question": "BAIC 七轴价格"})
    assert response.status_code == 200
    payloads = {}
    for message in response.text.strip().split("\n\n"):
        event, data = message.splitlines()
        payloads[event.removeprefix("event: ")] = json.loads(data.removeprefix("data: "))
    assert payloads["meta"]["price_summaries"] == payloads["done"]["price_summaries"]
    assert payloads["done"]["price_summaries"][0]["min"]["amount"] == 100
    assert not payloads["done"]["explanation"]


def test_ambiguous_quantity_needs_review_in_upload_and_xlsx(monkeypatch, tmp_path):
    from app import masking
    from app.ingestion.llm_client import FakeLLMClient

    tc, conn = _client(monkeypatch, tmp_path)
    _seed(conn)
    monkeypatch.setattr(masking, "_enabled", False)
    monkeypatch.setattr(server, "get_llm", lambda: FakeLLMClient())
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Product", "Brand", "Qty"])
    ws.append(["7-Axis七轴 机器人七轴 11.5m", "盛允", "2×3"])
    ws.append(["7-Axis七轴 机器人七轴 11.5m", "盛允", "2套"])
    buf = io.BytesIO()
    wb.save(buf)
    response = tc.post("/api/inquiry/upload", files={"file": ("inq.xlsx", buf.getvalue())})
    assert response.status_code == 200
    data = response.json()
    ambiguous, valid = data["results"]
    assert ambiguous["tier"] == "精确匹配"
    assert ambiguous["qty"] is None and ambiguous["qty_original"] == "2×3"
    assert ambiguous["needs_confirmation"] and ambiguous["review_reasons"] == ["数量格式需核对"]
    assert valid["qty"] == 2 and not valid["needs_confirmation"]
    assert ambiguous["comparison"]["requested"]["brand"] == "盛允"
    assert ambiguous["comparison"]["historical"]["spec"] == "11.5m"
    assert ambiguous["comparison"]["statuses"]["brand"] == "一致"
    draft_url = f"/api/inquiry/{data['batch_id']}/draft.xlsx"
    with monkeypatch.context() as context:
        context.setattr(masking, "_enabled", True)
        assert tc.get(draft_url).status_code == 409
    exported = tc.get(draft_url)
    assert exported.status_code == 200
    draft = openpyxl.load_workbook(io.BytesIO(exported.content))
    sheet = draft.active
    assert (sheet["E2"].value, sheet["L2"].value, sheet["Q2"].value, sheet["R2"].value) == (
        None, "是", "2×3", "数量格式需核对")
    assert (sheet["E3"].value, sheet["L3"].value, sheet["Q3"].value) == (2, None, "2套")
    draft.close()


def test_exact_material_and_recent_purchases(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(server, "get_query_llm", lambda: (_ for _ in ()).throw(
        AssertionError("精确物料查询应直接读取订单")))
    with conn:
        conn.execute("INSERT INTO sap_po_files(id,path,file_name,content_hash,imported_at) "
                     "VALUES (1,'SAP/orders.xlsx','orders.xlsx','hash',?)", (db.now(),))
        rows = [('M-10', 'A', '2023-02-01', 3), ('M-10', 'B', '2025-03-05 08:00:00', 5),
                ('M-10', 'B', '2025-03-05 08:00:00', 5), ('M-100', 'C', '2026-01-01', 8)]
        conn.executemany("INSERT INTO sap_po_items(sap_file_id,material,vendor_name,po_date,"
                         "net_price,currency,order_unit,material_desc,purchase_order,po_item,row_no,created_at) "
                         "VALUES (1,?,?,?,?,'CNY','NR','零件','123',?,?,?)",
                         [(*row, str(i), i, db.now()) for i, row in enumerate(rows, 2)])
    result = tc.post("/api/chat", json={"question": "m-10"}).json()
    assert result["origin_counts"] == {"quote": 0, "sap": 3}
    assert result["comparison_limited"] is False
    actions = {action["label"]: action["query"] for action in result["followups"]}
    for label in ("最近成交年份", "最近采购日"):
        follow = tc.post("/api/chat", json={"question": label, "query": actions[label]}).json()
        assert follow["matched_count"] == 2
        assert len({row["source_location"] for row in follow["citations"]}) == 2
        assert follow["evidence_rows"][0]["supplier"] == result["evidence_rows"][0]["supplier"]
    missing = tc.post("/api/chat", json={"question": "SAP 物料号 M-1"}).json()
    assert missing["matched_count"] == 0
