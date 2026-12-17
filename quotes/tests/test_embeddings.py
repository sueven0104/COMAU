from app import db
from app.query import embeddings

def _seed_conn():
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/a.xlsx", "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    ids = db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "s", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "导轨", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 1.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": None, "terms": None,
         "source_location": None, "confidence": 0.9, "needs_review": 0},
        {"supplier": "s", "category": "Vision", "product_name": "涂胶视觉",
         "spec": "2D", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 2.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": None, "terms": None,
         "source_location": None, "confidence": 0.9, "needs_review": 0}])
    return conn, ids

def test_ensure_and_semantic_search():
    conn, ids = _seed_conn()
    # 向量：item0 与查询同向，item0 与 item1 正交
    v_q, v0, v1 = [1.0, 0.0], [1.0, 0.0], [0.0, 1.0]
    class FakeEmb:
        def embed(self, texts):
            if len(texts) == 1:
                return [v_q]
            return [v0, v1]
    embeddings.ensure_vectors(conn, FakeEmb())
    hits = embeddings.semantic_search(conn, FakeEmb(), "机器人第七轴导轨", k=2)
    assert hits[0]["id"] == ids[0]      # 语义最近的排第一
    assert len(hits) == 1               # 正交条目（相似度 0）低于门槛被过滤，不再硬凑

def test_semantic_search_all_below_threshold_returns_empty():
    conn, _ = _seed_conn()
    v0, v1 = [1.0, 0.0], [0.0, 1.0]
    class FakeEmb:
        def embed(self, texts):
            if len(texts) == 1:
                return [[-1.0, 0.0]]    # 与两条目反向/正交，相似度均低于门槛
            return [v0, v1]
    embeddings.ensure_vectors(conn, FakeEmb())
    hits = embeddings.semantic_search(conn, FakeEmb(), "完全不相关的查询", k=5)
    assert hits == []                   # 库中无相关数据时应返回空，而非无关联条目

def test_ensure_vectors_idempotent():
    conn, ids = _seed_conn()
    calls = []
    class FakeEmb:
        def embed(self, texts):
            calls.append(len(texts)); return [[1.0, 0.0]] * len(texts)
    embeddings.ensure_vectors(conn, FakeEmb())
    embeddings.ensure_vectors(conn, FakeEmb())   # 第二次应无新增
    assert calls == [2]                          # 只在首次 embed 了 2 条


def test_readonly_semantic_search_uses_prebuilt_without_writing():
    conn, ids = _seed_conn()
    v_q, v0, v1 = [1.0, 0.0], [1.0, 0.0], [0.0, 1.0]
    calls = []

    class FakeEmb:
        def embed(self, texts):
            calls.append(list(texts))
            if len(texts) == 1:
                return [v_q]
            return [v0, v1]

    embeddings.ensure_vectors(conn, FakeEmb())
    calls.clear()
    conn.execute("PRAGMA query_only=ON")
    hits = embeddings.semantic_search(
        conn, FakeEmb(), "机器人七轴", k=2, redact=lambda s: s + " [脱敏]")
    assert len(hits) == 1 and hits[0]["id"] == ids[0]
    assert calls == [["机器人七轴"]]


def test_readonly_semantic_search_empty_vectors_returns_empty():
    conn, _ = _seed_conn()
    conn.execute("PRAGMA query_only=ON")

    class FakeEmb:
        def embed(self, texts):
            raise AssertionError("无预建向量时不应调用 embed")

    assert embeddings.semantic_search(conn, FakeEmb(), "机器人七轴", k=5) == []
