import sqlite3

from app import db

ITEM = {
    "supplier": "盛允", "category": "7-Axis", "product_name": "机器人七轴（含底座）",
    "spec": "11.5m", "brand": None, "model": None, "qty": 1.0, "unit": "套",
    "unit_price": 47900.0, "currency": "CNY", "tax_included": 1,
    "price_status": "成交价", "quote_date": "2026-09-09", "terms": "电汇价",
    "source_location": "Tabelle1!R2", "confidence": 0.95, "needs_review": 0,
}

def _conn():
    return db.connect(":memory:")

def test_schema_and_insert_search():
    conn = _conn()
    fid = db.upsert_source_file(conn, {
        "path": "D:/x/a.xlsx", "content_hash": "h1", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    ids = db.insert_quote_items(conn, fid, "BAIC", [ITEM])
    assert len(ids) == 1
    rows = db.search_items(conn, categories=["7-axis"])  # 品类大小写不敏感
    assert len(rows) == 1 and rows[0]["unit_price"] == 47900.0
    rows = db.search_items(conn, suppliers=["不存在"])
    assert rows == []

def test_upsert_idempotent_and_reingest():
    conn = _conn()
    rec = {"path": "D:/x/a.xlsx", "content_hash": "h1", "file_type": ".xlsx",
           "project_code": "BAIC", "email_subject": None, "email_from": None,
           "email_date": None, "email_body": None, "processed_at": db.now()}
    fid = db.upsert_source_file(conn, rec)
    rec2 = {**rec, "content_hash": "h2"}
    fid2 = db.upsert_source_file(conn, rec2)
    assert fid == fid2  # 同路径覆盖更新，不产生新行
    db.insert_quote_items(conn, fid, "BAIC", [ITEM])
    db.delete_items_for_file(conn, fid)
    assert db.count_items(conn, source_file_id=fid) == 0

def test_search_keyword_status_limit():
    conn = _conn()
    fid = db.upsert_source_file(conn, {
        "path": "D:/x/b.xlsx", "content_hash": "h2", "file_type": ".xlsx",
        "project_code": "TESLA", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    items = []
    for i in range(3):
        items.append({**ITEM, "product_name": "滚床", "spec": f"型号{i}",
                      "project_code": None, "price_status": "成交价" if i < 2 else "预估价",
                      "quote_date": f"2026-09-0{i+1}"})
    db.insert_quote_items(conn, fid, "TESLA", items)
    # keyword 命中
    assert len(db.search_items(conn, keyword="滚床")) == 3
    # price_status 精确过滤
    assert len(db.search_items(conn, price_status="成交价")) == 2
    # projects 过滤（大小写不敏感）
    assert len(db.search_items(conn, projects=["tesla"])) == 3
    # limit 生效
    assert len(db.search_items(conn, limit=2)) == 2
    # 组合：keyword+status
    assert len(db.search_items(conn, keyword="滚床", price_status="预估价")) == 1

LEGACY_SCHEMA = """CREATE TABLE source_files(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, content_hash TEXT NOT NULL,
  file_type TEXT NOT NULL, project_code TEXT NOT NULL,
  email_subject TEXT, email_from TEXT, email_date TEXT, email_body TEXT,
  processed_at TEXT NOT NULL);"""

def test_migration_preserves_legacy_rows(tmp_path):
    p = tmp_path / "legacy.db"
    raw = sqlite3.connect(p)
    raw.executescript(LEGACY_SCHEMA)
    raw.execute("INSERT INTO source_files(path,content_hash,file_type,project_code,"
                "processed_at) VALUES('D:/x/a.xlsx','h1','.xlsx','BAIC','t')")
    raw.commit(); raw.close()
    conn = db.connect(str(p))                     # 旧库自动迁移
    cols = [r[1] for r in conn.execute("PRAGMA table_info(source_files)")]
    assert "chunk_index" in cols and "chunk_total" in cols
    row = conn.execute("SELECT path, chunk_index, chunk_total, content_hash "
                       "FROM source_files").fetchone()
    assert (row["path"], row["chunk_index"], row["chunk_total"]) == ("D:/x/a.xlsx", 0, 1)
    assert row["content_hash"] == "h1"

def test_upsert_chunk_rows_and_conflict():
    conn = _conn()
    def rec(idx, total):
        return {"path": "D:/x/big.xlsx", "chunk_index": idx, "chunk_total": total,
                "content_hash": "h1", "file_type": ".xlsx", "project_code": "CM",
                "email_subject": None, "email_from": None, "email_date": None,
                "email_body": None, "processed_at": db.now()}
    id0 = db.upsert_source_file(conn, rec(0, 3))
    id1 = db.upsert_source_file(conn, rec(1, 3))
    assert id0 != id1                             # 同路径不同片 → 不同行
    assert db.upsert_source_file(conn, rec(0, 3)) == id0   # 同片冲突 → 覆盖同行
    rows = db.chunks_for_file(conn, "D:/x/big.xlsx", "h1")
    assert {r["chunk_index"] for r in rows} == {0, 1}
    assert all(r["chunk_total"] == 3 for r in rows)

def test_chunks_for_file_filters_by_hash():
    conn = _conn()
    base = {"path": "D:/x/f.xlsx", "file_type": ".xlsx", "project_code": "P",
            "email_subject": None, "email_from": None, "email_date": None,
            "email_body": None, "processed_at": db.now()}
    db.upsert_source_file(conn, {**base, "chunk_index": 0, "chunk_total": 2,
                                 "content_hash": "old"})
    db.upsert_source_file(conn, {**base, "chunk_index": 1, "chunk_total": 2,
                                 "content_hash": "new"})
    rows = db.chunks_for_file(conn, "D:/x/f.xlsx", "new")
    assert len(rows) == 1 and rows[0]["chunk_index"] == 1  # 只命中新 hash 的片
    # 反证：旧 hash 查不到新 hash 的行（若过滤失效，此处会返回两片）
    assert all(r["chunk_index"] != 1
               for r in db.chunks_for_file(conn, "D:/x/f.xlsx", "old"))

def test_delete_extra_chunks_cascades_items():
    conn = _conn()
    base = {"path": "D:/x/g.xlsx", "content_hash": "h", "file_type": ".xlsx",
            "project_code": "P", "email_subject": None, "email_from": None,
            "email_date": None, "email_body": None, "processed_at": db.now()}
    ids = [db.upsert_source_file(conn, {**base, "chunk_index": i, "chunk_total": 4})
           for i in range(4)]
    db.insert_quote_items(conn, ids[2], "P", [ITEM])
    with conn:
        n = db.delete_extra_chunks(conn, "D:/x/g.xlsx", keep_total=2)
    assert n == 2                                 # 删掉 chunk 2、3
    left = {r["chunk_index"] for r in conn.execute(
        "SELECT chunk_index FROM source_files WHERE path='D:/x/g.xlsx'")}
    assert left == {0, 1}
    assert db.count_items(conn) == 0              # 条目随分片行级联删除
