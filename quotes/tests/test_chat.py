from app import db
from app.query import chat
from app.ingestion.llm_client import FakeLLMClient, LLMError

def _seed():
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/BAIC/七轴/盛允.xlsx", "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "盛允", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "11.5m", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 100.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": "2026-09-01", "terms": "电汇价",
         "source_location": "Tabelle1!R2", "confidence": 0.9, "needs_review": 0}])
    return conn

INTENT = {"categories": ["7-Axis"], "suppliers": None, "projects": None,
          "date_from": None, "date_to": None, "price_status": None,
          "keyword": None, "metrics": ["table"]}

def test_answer_with_citation():
    conn = _seed()
    fake = FakeLLMClient(chat_responses=[INTENT, "七轴成交价 100 元/套 [来源:盛允.xlsx Tabelle1!R2]"])
    out = chat.answer_question(conn, fake, "七轴历史价格多少")
    assert out["price_summaries"][0]["currency"] == "CNY"
    assert out["matched_count"] == 1
    assert out["citations"][0]["source_path"].endswith("盛允.xlsx")

def test_no_result_falls_back_to_semantic():
    conn = _seed()
    # 意图过滤无命中 -> 品类兜底也无果 -> 走语义兜底（向量：item0 与查询同向、item1 正交）
    fake = FakeLLMClient(
        chat_responses=[{"categories": ["不存在的品类"]}, {"categories": []},
                        "语义兜底找到相关记录 100 元"],
        embed_responses=[[[1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0]]])
    out = chat.answer_question(conn, fake, "机器人第七轴多少钱")
    assert out["matched_count"] >= 1

def test_rank_prefers_keyword_relevance_over_price():
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    # 清洗机：更便宜、更旧，但与"清洗 胶泵"两个词都相关（name+spec 命中"清洗"）
    # 涂胶泵：更贵、更新、成交价，但只命中"胶泵"——旧排序会把它排前面
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "SCA", "category": "Sealing 涂胶", "product_name": "涂胶清洗机",
         "spec": "200L单泵清洗机", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 51000.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": "2024-09-13", "terms": None,
         "source_location": "R3", "confidence": 0.9, "needs_review": 0},
        {"supplier": "Durr", "category": "Sealing 涂胶", "product_name": "自动涂胶泵",
         "spec": "单泵双枪", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 335000.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": "2025-06-01", "terms": None,
         "source_location": "R5", "confidence": 0.9, "needs_review": 0}])
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=None, keyword="清洗 胶泵"),
        {"irrelevant": []},
        "清洗机 51,000 元为当前最低成交价"])
    out = chat.answer_question(conn, fake, "清洗胶泵什么价格")
    clean_id = conn.execute(
        "SELECT id FROM quote_items WHERE product_name='涂胶清洗机'").fetchone()[0]
    assert out["matched_count"] == 2
    assert out["citations"][0]["item_id"] == clean_id   # 相关行排到首位

def test_no_result_falls_back_to_keyword_expansion():
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "SCA", "category": "Sealing 涂胶", "product_name": "涂胶清洗机",
         "spec": "200L单泵", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 51000.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": "2024-09-13", "terms": None,
         "source_location": "R3", "confidence": 0.9, "needs_review": 0}])
    # 整词"清洗胶泵"在数据中不连续出现 → 结构化检索 0 命中，
    # 关键词扩展兜底拆成"清洗 胶泵"后 OR 命中清洗机条目
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=None, keyword="清洗胶泵"),
        {"terms": ["清洗", "胶泵"]},
        "清洗机成交价 51,000 元"])
    out = chat.answer_question(conn, fake, "清洗胶泵什么价格")
    assert out["matched_count"] == 1
    assert out["citations"][0]["source_path"].endswith("盛允.xlsx")

def test_no_result_falls_back_to_category():
    conn = _seed()
    # 意图无命中 -> 品类兜底把口语词归一到库内品类 -> 命中
    fake = FakeLLMClient(
        chat_responses=[{"categories": ["七轴不存在"]},
                        {"categories": ["7-Axis"]},
                        "七轴品类兜底命中 100 元"])
    out = chat.answer_question(conn, fake, "机器人第七轴多少钱")
    assert out["matched_count"] == 1
    assert out["price_summaries"][0]["currency"] == "CNY"

def _seed2(conn):
    """补一条与七轴无关的品类条目，制造兜底检索混入无关行的场景。"""
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "视界", "category": "Vision", "product_name": "涂胶视觉",
         "spec": "2D", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 2.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": None, "terms": None,
         "source_location": "R9", "confidence": 0.9, "needs_review": 0}])

def test_relevance_filter_drops_unrelated():
    conn = _seed()
    _seed2(conn)
    # 检索同时命中两品类，排序后第 2 行（涂胶视觉）与问题无关，展示前被剔除
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=["7-Axis", "Vision"]),
        {"irrelevant": [2]},
        "七轴成交价 100 元/套 [来源:盛允.xlsx Tabelle1!R2]"])
    out = chat.answer_question(conn, fake, "七轴历史价格多少")
    axis_id = conn.execute(
        "SELECT id FROM quote_items WHERE product_name='机器人七轴'").fetchone()[0]
    assert out["matched_count"] == 2            # 库中命中数口径不变
    assert len(out["citations"]) == 1           # 无关行不进回答与引用
    assert out["citations"][0]["item_id"] == axis_id

def test_relevance_filter_failure_keeps_rows():
    conn = _seed()
    _seed2(conn)
    # 过滤调用失败（LLM 异常）→ 降级保留全部行，不影响正常回答
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=["7-Axis", "Vision"]),
        LLMError("模拟相关性识别失败"),
        "命中 2 条"])
    out = chat.answer_question(conn, fake, "对比这两类")
    assert out["matched_count"] == 2
    assert len(out["citations"]) == 2


def test_fallback_preserves_project_supplier_date_and_status():
    from app.query import retriever, embeddings
    conn = _seed()
    cases = ({"projects": ["其他项目"]}, {"suppliers": ["其他供应商"]},
             {"date_to": "2000-01-01"}, {"price_status": "预估价"})
    for restriction in cases:
        filters = retriever.QueryFilter(keyword="设备", **restriction)
        fake = FakeLLMClient(chat_responses=[{"terms": ["机器人"]}, {"categories": ["7-Axis"]}])
        assert not chat._keyword_fallback(conn, fake, "历史报价", filters)[0]
        assert not chat._category_fallback(conn, fake, "历史报价", ["7-Axis"], filters)
        assert not embeddings.semantic_search(conn, fake, "历史报价", scope=retriever.QueryFilter(**restriction))


def test_masked_query_protects_outbound_names_and_maps_intent(monkeypatch):
    import re
    from app import masking
    conn = _seed()
    conn.execute("UPDATE quote_items SET spec='11.5m 原始总价 12345 元'")
    monkeypatch.setattr(masking, "_enabled", True)
    monkeypatch.setattr(masking, "_coefficient", 1.1)

    class RecordingClient:
        def chat_json(self, system, user):
            assert "盛允" not in system + user and "BAIC" not in system + user
            return {"suppliers": [re.search(r"供应商【[0-9a-f]+】", user)[0]],
                    "projects": [re.search(r"项目【[0-9a-f]+】", user)[0]]}

        def chat(self, system, user):
            assert "盛允" not in system + user and "BAIC" not in system + user
            assert "110 CNY" in user and "100 CNY" not in user
            assert "12345" not in user and "11.5m" in user
            return "110 CNY"

    out = chat.answer_question(conn, RecordingClient(), "BAIC 项目盛允报价")
    assert out["matched_count"] == 1
    assert out["citations"][0]["source_path"].endswith("盛允.xlsx")
    assert "盛允" not in out["citations"][0]["model_citation"]
    assert all(masking._new_coefficient() != 1 for _ in range(200))


def test_stats_include_older_rows_and_separate_currencies(monkeypatch):
    from app import masking
    conn = _seed()
    monkeypatch.setattr(masking, "_enabled", False)
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        dict(product_name="轴", unit_price=200, currency="EUR", category="7-Axis",
             quote_date="2026-10-01") for _ in range(205)])

    class StatsClient(FakeLLMClient):
        def chat(self, system, user, images=None):
            assert "命中 206 条" in user
            assert "CNY 套 含税 最低 100 / 中位 100 / 最高 100" in user
            assert "EUR 单位未标注 税况未知 最低 200 / 中位 200 / 最高 200" in user
            return "206 条"

    out = chat.answer_question(conn, StatsClient(chat_responses=[INTENT, {"irrelevant": []}]), "七轴")
    assert out["matched_count"] == 206


def test_no_match_returns_local_message_even_when_model_would_guess():
    conn = _seed()
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=None, projects=["其他项目"], keyword="七轴"),
        {"terms": ["机器人"]}, {"categories": ["7-Axis"]}, "错误的跨项目价格"])
    deltas = []
    result = chat.answer_question(conn, fake, "其他项目的七轴价格", on_delta=deltas.append)
    assert result["matched_count"] == 0 and result["citations"] == []
    assert "没有找到" in result["answer"]
    assert deltas == [result["answer"]]
    assert fake.chat_responses == ["错误的跨项目价格"]


def test_comparison_excludes_filtered_prices_and_attaches_evidence(monkeypatch):
    from app import masking
    conn = _seed()
    _seed2(conn)
    monkeypatch.setattr(masking, "_enabled", False)
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=["7-Axis", "Vision"]), {"irrelevant": [2]},
        "最低二元",])
    result = chat.answer_question(conn, fake, "七轴多少钱")
    assert (result["matched_count"], result["compared_count"]) == (2, 1)
    group, = result["price_summaries"]
    assert group["min"]["amount"] == 100
    assert group["min"]["sources"][0]["uid"] == result["citations"][0]["uid"]
    assert group["min"]["sources"][0]["source_location"] == "Tabelle1!R2"
    assert "二元" not in result["answer"]


def test_explanation_accepts_evidence_dimensions_without_money():
    conn = _seed()
    for explanation, expected in [
        ("历史规格为 11.5m，需核对安装条件。", "历史规格为 11.5m，需核对安装条件。"),
        ("历史规格为 20m。", ""),
        ("历史报价为 100 元。", ""),
    ]:
        fake = FakeLLMClient(chat_responses=[INTENT, explanation])
        result = chat.answer_question(conn, fake, "七轴规格")
        assert result["explanation"] == expected


def test_count_request_returns_explicit_origin_counts():
    conn = _seed()
    fake = FakeLLMClient(chat_responses=[dict(INTENT, metrics=["count"])])
    result = chat.answer_question(conn, fake, "七轴有多少条报价明细")
    assert result["origin_counts"] == {"quote": 1, "sap": 0}
    assert result["query_filters"] == {"categories": ["7-Axis"]}
    assert result["metrics"] == ["count"]
    assert result["answer"] == "初步命中报价明细 1 条，SAP 采购明细 0 条。"


def test_supplier_comparison_keeps_separate_groups(monkeypatch):
    monkeypatch.setattr(chat.masking, "is_enabled", lambda: False)
    monkeypatch.setattr(chat.masking, "_enabled", False)
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()["id"]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "另一供应商", "category": "7-Axis", "product_name": "机器人七轴",
         "unit_price": 300, "currency": "CNY", "tax_included": True, "unit": "套"}
    ])
    fake = FakeLLMClient(chat_responses=[dict(INTENT, metrics=["supplier_compare"]),
                                        {"irrelevant": []}, "请核对配置。"])
    result = chat.answer_question(conn, fake, "七轴各家供应商报价对比")
    assert {group["supplier"]: group["min"]["amount"]
            for group in result["price_summaries"]} == {"盛允": 100, "另一供应商": 300}


def test_median_sources_include_both_displayed_amounts(monkeypatch):
    monkeypatch.setattr(chat.masking, "_enabled", False)
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()["id"]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "另一供应商", "category": "7-Axis", "product_name": "另一套七轴",
         "unit_price": 300, "currency": "CNY", "tax_included": True, "unit": "套",
         "source_location": "R2"}
    ])
    client = FakeLLMClient(chat_responses=[dict(INTENT, metrics=["median"]), {"irrelevant": []},
                                          "按报价记录核对。"])
    result = chat.answer_question(conn, client, "七轴中位价")
    middle = result["price_summaries"][0]["median"]
    assert middle["amount"] == 200
    assert [source["amount"] for source in middle["sources"]] == [100, 300]
    assert middle["sources"][1]["source_location"] == "R2"
    assert middle["sources"][1]["product"] == "另一套七轴"


def test_followup_removes_only_project_and_reuses_other_filters(monkeypatch):
    monkeypatch.setattr(chat.masking, "_enabled", False)
    conn = _seed()
    intent = dict(INTENT, projects=["BAIC"], keyword="七轴", date_from="2026-01-01")
    first = chat.answer_question(conn, FakeLLMClient(chat_responses=[intent, "核对配置。"]), "项目报价")
    action, deal = first["followups"]
    assert action["query"] == {
        "categories": ["7-Axis"], "keyword": "七轴", "date_from": "2026-01-01", "metrics": ["table"]
    }
    assert deal["query"]["projects"] == ["BAIC"]
    assert deal["query"]["price_status"] == "成交价"
    result = chat.answer_question(conn, FakeLLMClient(chat_responses=["核对配置。"]),
                                  action["label"], explicit_query=action["query"])
    assert result["matched_count"] == 1
    assert result["query_filters"] == {
        "categories": ["7-Axis"], "keyword": "七轴", "date_from": "2026-01-01"
    }


def test_masked_comparison_distinguishes_suppliers_with_the_same_initial(monkeypatch):
    from app import masking

    monkeypatch.setattr(masking, "_enabled", True)
    conn = _seed()
    conn.execute("UPDATE quote_items SET supplier = 'Shanghai One'")
    other = dict(conn.execute("SELECT * FROM quote_items").fetchone())
    other.update(supplier="Shanghai Two", unit_price=200, source_location="R3")
    db.insert_quote_items(conn, other["source_file_id"], "BAIC", [other])
    fake = FakeLLMClient(chat_responses=[{"irrelevant": []}, ""])
    answer = chat.answer_question(conn, fake, "比较七轴供应商",
                                  explicit_query=dict(INTENT, metrics=["supplier_compare"]))

    groups = answer["price_summaries"]
    labels = {group["supplier"] for group in groups}
    assert labels == {"供应商 1", "供应商 2"}
    assert {row["supplier"] for row in answer["evidence_rows"]} == labels
    for group in groups:
        assert group["median"]["sources"][0]["supplier"] == group["supplier"]
