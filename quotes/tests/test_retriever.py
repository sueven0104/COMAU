from app import db
from app.query import retriever

def _seed():
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/a.xlsx", "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "盛允", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "11.5m", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 100.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": "2026-09-01", "terms": None,
         "source_location": "R2", "confidence": 0.9, "needs_review": 0},
        {"supplier": "KUKA", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "5m", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 200.0, "currency": "CNY", "tax_included": True,
         "price_status": "本次报价", "quote_date": "2026-09-02", "terms": None,
         "source_location": "R3", "confidence": 0.9, "needs_review": 0}])
    return conn

def test_filter_from_dict_ignores_garbage():
    f = retriever.filter_from_dict({"categories": ["7-axis"], "suppliers": None,
                                    "foo": 1, "date_from": "2026-01-01"})
    assert f.categories == ["7-axis"] and f.date_from == "2026-01-01"
    assert f.suppliers is None

def test_filter_from_dict_normalizes_llm_shapes():
    # 小模型偶尔不按约定类型输出：keyword 给数组、列表字段给单个字符串、标量给数组
    f = retriever.filter_from_dict({"categories": "7-Axis", "keyword": ["桁架", " 机械手 ", ""],
                                    "price_status": ["本次报价"], "date_from": []})
    assert f.categories == ["7-Axis"]
    assert f.keyword == "桁架 机械手"
    assert f.price_status == "本次报价" and f.date_from is None
    assert retriever.filter_from_dict({"keyword": "七轴"}).keyword == "七轴"
    assert retriever.filter_from_dict({"keyword": []}).keyword is None
    rows = retriever.search(_seed(), retriever.filter_from_dict(
        {"categories": ["7-Axis"], "keyword": ["盛允", "11.5m"]}))
    assert [r["supplier"] for r in rows] == ["盛允"]

def test_search_case_insensitive_and_dates():
    conn = _seed()
    f = retriever.QueryFilter(categories=["7-AXIS"])
    rows = retriever.search(conn, f)
    assert len(rows) == 2
    f2 = retriever.QueryFilter(date_from="2026-09-02")
    assert [r["supplier"] for r in retriever.search(conn, f2)] == ["KUKA"]

def test_stats():
    conn = _seed()
    s = retriever.stats(conn, retriever.QueryFilter(categories=["7-axis"]))
    assert s["count"] == 2 and s["min"] == 100.0 and s["max"] == 200.0

def test_stats_and_chat_use_consistent_comparable_prices():
    from app.query import chat
    conn = _seed()
    db.insert_quote_items(conn, 1, "BAIC", [
        {"product_name": name, "unit_price": price, "qty": qty, "currency": "CNY",
         "price_status": status}
        for name, price, qty, status in [
            ("未税总售价", 600, None, "本次报价"), ("13％增值税", 78, 1, "本次报价"),
            ("税金 (13%)", 78, 1, "本次报价"), ("七轴", 1, 1, "预估价"),
            ("七轴", 20, 0, "本次报价"), ("七轴", -10, 1, "本次报价"),
            ("七轴", 0, 1, "本次报价"), ("七轴", float("inf"), 1, "本次报价")]])
    filters = retriever.QueryFilter()
    stats = retriever.stats(conn, filters)
    assert (stats["count"], stats["min"], stats["max"], stats["median"]) == (10, 100, 200, 150)
    _, _, candidates, _ = chat._summarize(retriever.search(conn, filters), [], None, ["max"])
    assert candidates[0]["unit_price"] == 200

def test_projects_filter_no_ambiguous_column():
    # JOIN source_files 后两表均有 project_code，裸列名会报 ambiguous column
    conn = _seed()
    rows = retriever.search(conn, retriever.QueryFilter(projects=["baic"]))
    assert len(rows) == 2
    assert all(r["source_path"] == "D:/a.xlsx" for r in rows)

def test_projects_filter_matches_item_project():
    # 条目级真实项目优先：item_project 或 folder project_code 任一命中即可
    conn = _seed()
    conn.execute("UPDATE quote_items SET item_project='VW Qingdao431' "
                 "WHERE product_name='机器人七轴' AND supplier='盛允'")
    conn.commit()
    assert len(retriever.search(conn, retriever.QueryFilter(projects=["VW Qingdao431"]))) == 1
    # folder 名仍可召回全部（含已有条目级项目的行）
    assert len(retriever.search(conn, retriever.QueryFilter(projects=["BAIC"]))) == 2
    assert len(retriever.search(conn, retriever.QueryFilter(projects=["Tesla"]))) == 0

def test_keyword_terms_or_match():
    # 多词 keyword 按空格分词后 OR 匹配：词分布在不同列也能召回
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/a.xlsx", "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "伏能士", "category": "Arc Welding", "product_name": "Welding Package CMT",
         "spec": "焊机", "brand": "Fronius", "model": None, "qty": 1, "unit": "套",
         "unit_price": 1.0, "currency": "CNY", "tax_included": True,
         "price_status": "本次报价", "quote_date": None, "terms": None,
         "source_location": None, "confidence": 0.9, "needs_review": 0}])
    rows = retriever.search(conn, retriever.QueryFilter(keyword="Fronius CMT"))
    assert len(rows) == 1   # 两词分列存放，OR 匹配召回

def _seed_sap(conn, wbs="HWRA9123020I8000S01"):
    conn.execute("INSERT INTO sap_po_files(path,file_name,content_hash,imported_at) "
                 "VALUES ('SAP/a.xlsx','a.xlsx','h',?)", (db.now(),))
    fid = conn.execute("SELECT id FROM sap_po_files").fetchone()[0]
    conn.execute(
        "INSERT INTO sap_po_items(sap_file_id,row_no,material,material_desc,vendor_name,"
        "wbs_element,net_price,currency,po_date,category,created_at) "
        "VALUES (?,1,'MAT-1','电缆接头','Shanghai Colan',?,1.13,'CNY','2026-09-01','Cable 线缆',?)",
        (fid, wbs, db.now()))
    conn.commit()

def test_keyword_matches_sap_project_code():
    # 首页选中 SAP 项目后快捷问句会把代号带进 keyword；代号存于 item_project，
    # 关键词匹配必须覆盖项目标识列，否则项目筛选命中的行会被 keyword 清零
    conn = _seed()
    _seed_sap(conn)
    code = "HWRA9123020I8000S01"
    assert len(retriever.search(conn, retriever.QueryFilter(keyword=code))) == 1
    f = retriever.QueryFilter(projects=[code], exact_project=True, keyword=code)
    assert len(retriever.search(conn, f)) == 1


def test_packaged_bids_do_not_become_equipment_unit_prices():
    from app.pricing import comparable
    for name in ("安装和钢构打包价", "输送线改造打包", "整包价", "项目总报价"):
        assert not comparable({"product_name": name, "unit_price": 1200000})
    assert comparable({"product_name": "打包机", "unit_price": 12000})


def test_unlabelled_status_includes_null_and_empty_statuses():
    conn = _seed()
    db.insert_quote_items(conn, 1, "BAIC", [
        {"supplier": "丙", "category": "7-Axis", "price_status": None},
        {"supplier": "丁", "category": "7-Axis", "price_status": ""},
        {"supplier": "戊", "category": "7-Axis", "price_status": "未标注"},
    ])
    unlabelled = retriever.QueryFilter(categories=["7-Axis"], price_status="未标注")
    assert {row["supplier"] for row in retriever.search(conn, unlabelled)} == {"丙", "丁", "戊"}
    assert retriever.stats(conn, unlabelled)["count"] == 3
    assert [row["supplier"] for row in retriever.search(conn, retriever.QueryFilter(price_status="成交价"))] == ["盛允"]
    assert len(retriever.search(conn, retriever.QueryFilter())) == 5
