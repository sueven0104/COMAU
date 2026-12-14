from app import db
from app.matching.inquiry import InquiryLine
from app.matching.matcher import similarity, match_batch

def _seed():
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/BAIC/七轴/盛允.xlsx", "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "盛允", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "11.5m 含底座", "brand": "盛允", "model": None, "qty": 1, "unit": "套",
         "unit_price": 100.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": "2026-09-01", "terms": None,
         "source_location": "R2", "confidence": 0.9, "needs_review": 0},
        {"supplier": "KUKA", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "5m", "brand": "KUKA", "model": None, "qty": 1, "unit": "套",
         "unit_price": 200.0, "currency": "CNY", "tax_included": True,
         "price_status": "本次报价", "quote_date": "2026-09-02", "terms": None,
         "source_location": "R3", "confidence": 0.9, "needs_review": 0},
        {"supplier": "大铭", "category": "Sealing 涂胶", "product_name": "自动涂胶设备",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 500.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": None, "terms": None,
         "source_location": "R4", "confidence": 0.9, "needs_review": 0}])
    return conn

def test_similarity():
    assert similarity("机器人七轴 11.5m 含底座", "机器人七轴 含底座 11.5m") > 0.8
    assert similarity("机器人七轴", "除尘系统") < 0.2

def test_match_batch_tiers():
    conn = _seed()
    lines = [
        InquiryLine(2, "7-Axis七轴", "机器人七轴 含底座 11.5m", "盛允", 2),
        InquiryLine(3, "7-Axis七轴", "机器人七轴", "其他品牌", 1),
        InquiryLine(4, "7-Axis七轴", "机器人七轴", None, 1),
        InquiryLine(5, "涂胶", "自动涂胶设备", None, 1),
        InquiryLine(6, "吊具 Hoist", "升降吊具", None, 1),   # 库中无品类
    ]
    results = match_batch(conn, None, lines)   # client=None：品类规则命中，不触发LLM
    tiers = [r.tier for r in results]
    assert tiers[0] == "精确匹配" and results[0].suggested_price == 100.0
    assert tiers[1] == "相似匹配"
    assert tiers[2] == "相似匹配"          # 无品牌信息降档
    assert tiers[3] == "相似匹配"          # 品类+产品名命中
    assert tiers[4] == "无匹配" and results[4].suggested_price is None

def test_weak_match_caps_to_top_k():
    """弱匹配不再返回全品类条目：只参考品类内最相近的前 N 条。"""
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": f"s{i}", "category": "Conveyor 输送", "product_name": f"无关设备{i}型",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 1000.0 + i, "currency": "CNY", "tax_included": True,
         "price_status": "历史报价", "quote_date": "2026-01-01", "terms": None,
         "source_location": None, "confidence": 0.9, "needs_review": 0}
        for i in range(15)])
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "滚轴厂", "category": "Conveyor 输送", "product_name": "滚轴模块支架防护罩组",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 5000.0, "currency": "CNY", "tax_included": True,
         "price_status": "历史报价", "quote_date": "2026-02-01", "terms": None,
         "source_location": None, "confidence": 0.9, "needs_review": 0}])
    roller_id = conn.execute(
        "SELECT id FROM quote_items WHERE product_name='滚轴模块支架防护罩组'").fetchone()[0]
    line = InquiryLine(10, "输送滚筒", "动力滚筒输送机", None, 1)
    (m,) = match_batch(conn, None, [line])
    assert m.tier == "弱匹配"
    assert len(m.quote_item_ids) == 10          # 16 条候选只截取 Top-K
    assert m.quote_item_ids[0] == roller_id     # 最相近的排第一


def test_mixed_currency_and_selected_source_in_workbook(tmp_path):
    import openpyxl
    from app.export.draft import export_draft
    conn = _seed()
    conn.execute("UPDATE quote_items SET currency='EUR', brand='盛允' WHERE source_location='R3'")
    lines = [InquiryLine(2, "7-Axis七轴", "机器人七轴 11.5m 含底座", brand, 1) for brand in ("盛允", "另一品牌")]
    exact, similar = match_batch(conn, None, lines)
    assert (exact.suggested_price, exact.currency) == (100, "CNY")
    assert similar.suggested_price is None and similar.price_range is None
    assert [(g.currency, g.suggested_price) for g in similar.currency_prices] == [("CNY", 100), ("EUR", 200)]
    path = export_draft(conn, lines, [exact, similar], tmp_path / "draft.xlsx")
    book = openpyxl.load_workbook(path)
    rows = list(book.active.values)
    assert [(r[5], r[12], r[10].split()[-1]) for r in rows[1:]] == [
        (100, "CNY", "R2"), (100, "CNY", "R2"), (200, "EUR", "R3")]
    book.close()


def test_exact_match_prefers_matching_spec_over_newer_transaction():
    conn = _seed()
    conn.execute("UPDATE quote_items SET brand='盛允', price_status='成交价', spec='5m 含底座' WHERE source_location='R3'")
    conn.execute("UPDATE quote_items SET quote_date='2026-09-03' WHERE source_location='R3'")
    line = InquiryLine(2, "7-Axis七轴", "11.5m 含底座", "盛允", 1)
    result, = match_batch(conn, None, [line])
    assert (result.tier, result.suggested_price) == ("精确匹配", 100)


def test_suggestions_exclude_tax_totals_estimates_and_invalid_prices():
    conn = _seed()
    conn.execute("UPDATE quote_items SET price_status='预估价' WHERE source_location='R2'")
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"category": "7-Axis", "product_name": name, "unit_price": price, "currency": "CNY",
         "brand": "盛允", "spec": "11.5m 含底座", "price_status": "本次报价", "qty": qty}
        for name, price, qty in (("七轴合计", 5000, 1), ("增值税(13%)", 55, 1),
                                 ("机器人七轴", 2, 0), ("机器人七轴", -1, 1))])
    line = InquiryLine(2, "7-Axis七轴", "机器人七轴 11.5m 含底座", "盛允", 1)
    result, = match_batch(conn, None, [line])
    assert result.tier == "相似匹配"
    assert result.suggested_price == 200 and result.quote_item_ids == [2]
    conn.execute("DELETE FROM quote_items WHERE id=2")
    result, = match_batch(conn, None, [line])
    assert result.tier == "无匹配" and result.quote_item_ids == []


def test_match_batch_uses_item_project_in_basis_and_masks_llm_fallback(monkeypatch):
    from app import masking
    conn = _seed()
    conn.execute("UPDATE quote_items SET project_code='BA汇总', item_project='VW431' WHERE id=1")
    monkeypatch.setattr(masking, "_enabled", True)
    calls = []

    class RecordingLLM:
        def chat_json(self, system, user):
            calls.append(user)
            assert "盛允" not in user and "VW431" not in user
            return {"items": [{"id": 1, "category": "7-Axis"}]}

    lines = [
        InquiryLine(2, "未知设备A", "盛允 VW431 定制", None, 1),
        InquiryLine(3, "未知设备A", "盛允 VW431 定制", None, 1),  # 同描述应去重，仅调用一次 LLM
    ]
    results = match_batch(conn, RecordingLLM(), lines)
    assert len(calls) == 1
    assert results[0].tier == "弱匹配"
    assert "VW431/" in results[0].basis and "BA汇总/" not in results[0].basis
