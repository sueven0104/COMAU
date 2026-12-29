import json
import re

import pytest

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

def test_answer_with_citation(monkeypatch):
    monkeypatch.setattr(chat.masking, "_enabled", False)
    conn = _seed()
    fake = FakeLLMClient(chat_responses=[INTENT, "七轴成交价 100 元/套 [来源:盛允.xlsx Tabelle1!R2]"])
    out = chat.answer_question(conn, fake, "七轴历史价格多少")
    assert "100" in out["answer"]
    assert out["matched_count"] == 1
    assert out["citations"][0]["source_path"].endswith("盛允.xlsx")

def test_no_result_falls_back_to_semantic():
    conn = _seed()
    # 意图过滤无命中 -> 品类兜底也无果 -> 走语义兜底（向量：item0 与查询同向、item1 正交）
    fake = FakeLLMClient(
        chat_responses=[{"categories": ["不存在的品类"]}, {"categories": []},
                        {"matched": [1]},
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
                        {"matched": [1]},
                        "七轴品类兜底命中 100 元"])
    out = chat.answer_question(conn, fake, "机器人第七轴多少钱")
    assert out["matched_count"] == 1
    assert "100" in out["answer"]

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
    out = chat.answer_question(conn, fake, "结合供货条件分析七轴历史价格多少")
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
            assert "CNY 设备单价 最低 100 / 中位 100 / 最高 100" in user
            assert "EUR 设备单价 最低 200 / 中位 200 / 最高 200" in user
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


def test_irrelevant_rows_do_not_affect_price_statistics(monkeypatch):
    from app import masking
    monkeypatch.setattr(masking, "_enabled", False)
    conn = _seed()
    _seed2(conn)

    class StatsClient(FakeLLMClient):
        def chat(self, system, user, images=None):
            assert "最低 100 / 中位 100 / 最高 100" in user
            return "最低 100 元"

    client = StatsClient(chat_responses=[
        dict(INTENT, categories=["7-Axis", "Vision"], metrics=["min"]),
        {"irrelevant": [1]}])
    result = chat.answer_question(conn, client, "结合供货条件分析七轴最低价")
    assert len(result["citations"]) == 1


def test_comparison_keeps_quotes_deals_and_estimates_separate(monkeypatch):
    from app import masking
    monkeypatch.setattr(masking, "_enabled", False)
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        dict(product_name="机器人七轴", supplier="乙", spec="11.5m", unit="套",
             unit_price=price, price_status=status, tax_included=tax,
             currency="CNY", category="7-Axis")
        for status, price, tax in [("本次报价", 120, True), ("历史报价", 115, True),
                                   ("预估价", 60, True), ("成交价", 80, None)]])

    class CheckPrompt(FakeLLMClient):
        def chat(self, system, user, images=None):
            assert "最低 60" not in user
            assert "中位" not in user
            return "含税报价 115，未税成交 80"

    result = chat.answer_question(conn, CheckPrompt(chat_responses=[INTENT, {}]), "比价")
    groups = {g["tax_included"]: g for g in result["groups"]}
    assert groups[1]["报价"] == 115
    assert groups[0]["成交价"] == 80
    assert all("报价减成交价" not in g for g in groups.values())


def test_explicit_project_uses_line_before_directory(monkeypatch):
    from app import masking
    monkeypatch.setattr(masking, "_enabled", False)
    conn = _seed()
    conn.execute("UPDATE quote_items SET item_project='line'")
    fake = FakeLLMClient(chat_responses=[INTENT, {}])
    assert chat.answer_question(conn, fake, "报价", project="BAIC")["matched_count"] == 0


class _ManglingClient(FakeLLMClient):
    """模拟模型把本次问句里的占位符丢壳回写为裸 hex。"""

    def __init__(self, field):
        super().__init__(chat_responses=["成交价 100"])
        self.field = field
        self.first = True

    def chat_json(self, system, user):
        if self.first:
            self.first = False
            token = re.search(r"(?:供应商|项目)【([0-9a-f]{12})】", user)[1]
            return dict(INTENT, **{self.field: token})
        return {}


def test_masked_identifier_survives_bare_hex_echo(monkeypatch):
    # 模型回写占位符时可能只给裸 hex；还原必须识别，否则过滤条件变成无意义串
    from app import masking
    monkeypatch.setattr(masking, "_enabled", True)
    conn = _seed()
    assert chat.answer_question(conn, _ManglingClient("projects"), "BAIC")["matched_count"] == 1


def test_masked_keyword_bare_hex_restored(monkeypatch):
    from app import masking
    monkeypatch.setattr(masking, "_enabled", True)
    conn = _seed()
    assert chat.answer_question(conn, _ManglingClient("keyword"), "BAIC 价格")["matched_count"] == 1


def test_masked_keyword_drops_unresolved_placeholder(monkeypatch):
    # 模型臆造的占位符不是检索词，残留进 keyword 会把命中清零
    from app import masking
    monkeypatch.setattr(masking, "_enabled", True)
    conn = _seed()
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, keyword="项目【ffffffffffff】"), "成交价 100"])
    assert chat.answer_question(conn, fake, "BAIC 价格")["matched_count"] == 1


def _robot_db(names):
    conn = _seed()
    db.insert_quote_items(conn, 1, "BAIC", [
        dict(category="Robot 机器人", product_name=name, spec="R1", unit="台",
             unit_price=i + 1, currency="CNY", tax_included=True, price_status="成交价")
        for i, name in enumerate(names)])
    return conn


class ScopeClient(FakeLLMClient):
    """记录外发的实际问题和候选，模型响应由每个场景指定。"""
    has_embed = False

    def __init__(self, responses):
        super().__init__(responses)
        self.requests = []

    def chat_json(self, system, user):
        self.requests.append(user)
        return super().chat_json(system, user)

    def chat(self, system, user):
        self.requests.append(user)
        return super().chat(system, user)


def _scope_in(message):
    return next((json.loads(line.split("范围：", 1)[1]) for line in message.splitlines()
                 if "范围：{" in line), {})


@pytest.mark.parametrize("masked", [False, True])
@pytest.mark.parametrize("shortcut", [False, True])
def test_project_comparison_with_only_one_suppliers_deals(monkeypatch, masked, shortcut):
    monkeypatch.setattr(chat.masking, "_enabled", masked)
    project, category = "DEMO X03&X04", "Hoist 吊具"
    conn = _seed()
    conn.execute("UPDATE quote_items SET item_project=?, category=?, product_name='导轨'",
                 (project, category))
    db.insert_quote_items(conn, 1, "BAIC", [
        dict(supplier="盛允", category=category, product_name=f"滑车{i}", unit_price=200+i,
             currency="CNY", price_status="成交价", source_location=f"Sheet Hoist!R{i+3}")
        for i in range(21)])
    conn.execute("UPDATE quote_items SET item_project=?", (project,))
    db.insert_quote_items(conn, 1, project, [
        dict(supplier="乙", category=category, product_name="其他项目", price_status="本次报价")])
    conn.execute("UPDATE quote_items SET item_project='DEMO X03' WHERE supplier='乙'")
    meta, deltas = [], []
    scope = dict(project=project, category=category) if shortcut else {}
    out = chat.answer_question(conn, None, project + " 吊具 各家报价对比？",
                               on_meta=meta.append, on_delta=deltas.append, **scope)
    assert out["matched_count"] == len(out["citations"]) == 22
    assert meta[0]["citations"] == out["citations"]
    assert "".join(deltas) == out["answer"]
    assert "1 家供应商" in out["answer"] and "22 条成交" in out["answer"]
    assert "无法" in out["answer"] and "最低" not in out["answer"] and not out["groups"]
    assert "导轨" in out["answer"] and "滑车20" in out["answer"]
    assert ("盛允" in out["answer"]) == (not masked)
    assert all(r["model_citation"] in out["answer"] for r in out["citations"])


@pytest.mark.parametrize("suffix,status", [
    ("M12 各家报价对比？", "成交价"), ("盛允含调试 各家报价对比？", "历史报价")])
def test_comparison_keeps_specific_filters(suffix, status):
    conn = _seed()
    conn.execute("UPDATE quote_items SET category='Hoist 吊具', price_status=?", (status,))
    client = ScopeClient([{"purchase_type": "设备本体"}, {"matched": [1]}, "正常复核"])
    out = chat.answer_question(conn, client, "BAIC 吊具 " + suffix,
                               project="BAIC", category="Hoist 吊具")
    assert out["answer"] == "正常复核"


@pytest.mark.parametrize("project,category,label,product", [
    ("LYRA", "Robot 机器人", "机器人", "工业机器人本体"),
    ("CEDAR2", "Sealing 涂胶", "涂胶", "双泵涂胶系统"),
    ("P.11+A", "Vision 视觉", "视觉", "双目定位系统"),
    ("Robot-1", "7-Axis", "七轴", "七轴地轨"),
])
@pytest.mark.parametrize("masked", [False, True])
def test_home_price_keeps_scope_separate_from_product(monkeypatch, project, category, label, product, masked):
    monkeypatch.setattr(chat.masking, "_enabled", masked)
    conn = _seed()
    conn.execute("UPDATE quote_items SET item_project=?, category=?, product_name=?",
                 (project, category, product))
    client = ScopeClient([{"purchase_type": "设备本体"}, {"matched": [1]}, "结果"])
    result = chat.answer_question(conn, client, f"{project} {label} 价格是否适合作预算",
                                  project=project, category=category)
    assert [r["product_name"] for r in result["citations"]] == [product]
    assert result["selection"]["target"] == "设备本体"
    assert len(client.requests) == 3
    for request in client.requests:
        scope = _scope_in(request)
        assert scope.get("品类") == [category]
        assert label + " 价格" in request
        assert f"{project} {label}" not in request
        if masked:
            assert project not in request and "盛允" not in request
            assert re.fullmatch(r"项目【[a-f0-9]{12}】", scope["项目代号"][0])
        else:
            assert scope["项目代号"] == [project]


def test_project_inferred_from_free_text_is_labelled_in_review(monkeypatch):
    monkeypatch.setattr(chat.masking, "_enabled", False)
    client = ScopeClient([dict(INTENT, projects=["BAIC"], purchase_type="设备本体"),
                          {"matched": [1]}, "结果"])
    result = chat.answer_question(_seed(), client, "BAIC 七轴价格是否适合作预算")
    assert result["matched_count"] == 1
    assert _scope_in(client.requests[1]).get("项目代号") == ["BAIC"]


@pytest.mark.parametrize("project", ["BAIC", "Line A+1"])
def test_selected_project_echo_cannot_broaden_model_search(monkeypatch, project):
    monkeypatch.setattr(chat.masking, "_enabled", False)
    conn = _robot_db(["工业机器人本体", "协作机器人本体"])
    conn.execute("UPDATE quote_items SET item_project=?", (project,))
    conn.execute("UPDATE quote_items SET model='RB210' WHERE product_name='工业机器人本体'")
    client = ScopeClient([{"keyword": f"{project} RB210", "purchase_type": "设备本体"},
                          {"matched": [1]}, "结果"])
    result = chat.answer_question(conn, client, f"{project} 机器人 RB210 价格是否适合作预算",
                                  project=project, category="Robot 机器人")
    assert result["matched_count"] == 1
    assert result["citations"][0]["product_name"] == "工业机器人本体"
    assert "RB210" in client.requests[1]


def test_masked_unknown_project_stays_private_and_returns_no_quotes(monkeypatch):
    monkeypatch.setattr(chat.masking, "_enabled", True)
    client = ScopeClient([INTENT])
    out = chat.answer_question(_seed(), client, "七轴价格适合作预算吗", project="UNKNOWN-23", category="7-Axis")
    assert out["matched_count"] == 0 and not out["citations"]
    assert "UNKNOWN-23" not in client.requests[0]


def test_object_filter_before_ranking_and_minimum(monkeypatch):
    from app import masking
    monkeypatch.setattr(masking, "_enabled", False)
    names = [f"机器人调试 {i}" for i in range(28)] + ["机器人底座", "机器人本体含安装调试", "裸机器人"]
    class Check(FakeLLMClient):
        def chat(self, system, user, images=None):
            assert "最低 31" in user and "机器人调试" not in user
            return "31"
    out = chat.answer_question(_robot_db(names), Check([{"metrics":["min"]}, {"matched":[1]}]),
                               "机器人最低价", category="Robot 机器人")
    assert out["matched_count"] == 31
    assert [c["product_name"] for c in out["citations"]] == ["裸机器人"]
    assert out["groups"][0]["成交价"] == 31
    info = out["selection"]
    assert info["excluded"] == 29 and info["bundled"] == 1 and info["kept"] == 1
    assert "最低" in info["order"]


def test_commissioning_only_and_stream_metadata():
    conn = _robot_db(["机器人", "机器人站位调试", "机器人维修", "机器人本体含调试"])
    events = []
    fake = FakeLLMClient([{"keyword":"机器人 调试"}, {"matched":[1]}, "服务"])
    out = chat.answer_question(conn, fake, "机器人调试多少钱", category="Robot 机器人",
                               on_meta=events.append, on_delta=lambda t: None)
    assert [r["product_name"] for r in out["citations"]] == ["机器人站位调试"]
    assert events[0]["selection"] == out["selection"]
    assert out["selection"]["target"] == "调试服务"


def test_review_partitions_exclude_noncomparable_from_sources():
    conn = _robot_db(["机器人A","机器人B","机器人C","机器人D"])
    fake = FakeLLMClient([{}, {"matched":[1],"bundled":[2],"uncertain":[3],
                               "excluded":[{"row":4,"reason":"配件"}]}, "结果"])
    out = chat.answer_question(conn, fake, "机器人报价", category="Robot 机器人")
    assert len(out["citations"]) == len(out["groups"]) == 1
    assert out["sample_only"]
    assert out["selection"]["uncertain"] == out["selection"]["bundled"] == 1
    assert out["selection"]["excluded"] == 1
    assert out["selection"]["reasons"] == {"配件": 1}


def test_single_wrong_object_does_not_generate_price():
    out = chat.answer_question(_robot_db(["机器人调试"]), FakeLLMClient([{}, "错误价格"]),
                               "机器人本体多少钱", category="Robot 机器人")
    assert not out["citations"] and out["matched_count"] == 1
    assert "错误价格" not in out["answer"]


def test_spec_service_and_bundle_are_not_body_prices():
    conn = _robot_db(["机器人", "机器人", "机器人本体不含调试"])
    conn.execute("UPDATE quote_items SET spec='现场调试服务费' WHERE id=2")
    conn.execute("UPDATE quote_items SET spec='含安装调试' WHERE id=3")
    result = chat.answer_question(conn, FakeLLMClient([{}, {"matched":[1]}, "ok"]),
                                  "机器人本体", category="Robot 机器人")
    assert [c["product_name"] for c in result["citations"]] == ["机器人本体不含调试"]
    assert result["selection"]["bundled"] == result["selection"]["excluded"] == 1


def test_explicit_bundle_and_accessory_do_not_use_body_minimum():
    for question, expected in [("机器人含调试价格","机器人+调试"), ("机器人底座","机器人底座")]:
        conn = _robot_db(["裸机器人", "机器人调试", "机器人+调试", "机器人底座"])
        out = chat.answer_question(conn, FakeLLMClient([{"metrics":["min"]}, {"irrelevant":[]}, "ok"]),
                                   question, category="Robot 机器人")
        assert [c["product_name"] for c in out["citations"]] == [expected]


def test_service_scope_across_categories_but_honors_manual_category():
    conn = _robot_db(["机器人站位调试", "机器人调试服务费", "机器人"])
    conn.execute("UPDATE quote_items SET category='Commercial 商务费用' WHERE id=3")
    for category, expected in [(None, 2), ("Robot 机器人", 1)]:
        fake = FakeLLMClient([{"categories":["Robot 机器人"], "keyword":"机器人调试"},
                              {"irrelevant":[]}, "ok"])
        out = chat.answer_question(conn, fake, "机器人调试", category=category)
        assert len(out["citations"]) == expected


def test_failed_targeted_review_is_not_a_price_recommendation():
    out = chat.answer_question(_robot_db(["机器人A"]), FakeLLMClient([{}, LLMError("error")]),
                               "机器人", category="Robot 机器人")
    assert out["selection"]["uncertain"] == 1 and not out["citations"]


def test_no_unreviewed_prices_in_object_stats_and_visible_criteria():
    conn = _robot_db([f"机器人{i}" for i in range(30)])
    fake = FakeLLMClient([{"keyword":"机器人"}, {"matched":list(range(1,25))}, "ok"])
    out = chat.answer_question(conn, fake, "机器人价格", category="Robot 机器人", status="成交价")
    info = out["selection"]
    assert out["sample_only"] and info["kept"] == 24 and info["shown"] == 8
    assert "Robot 机器人" in info["criteria"] and "成交价" in info["criteria"]
    assert "关键词" in info["criteria"] and info["omitted"] == 6


def test_non_robot_equipment_and_commissioning_are_distinct():
    conn = _robot_db(["焊枪", "焊枪调试"])
    conn.execute("UPDATE quote_items SET category='Welding Gun' WHERE id>1")
    for target, expected in [("设备本体", "焊枪"), ("调试服务", "焊枪调试")]:
        fake = FakeLLMClient([{"purchase_type":target}, {"matched":[1]}, "ok"])
        out = chat.answer_question(conn, fake, expected, category="Welding Gun")
        assert [c["product_name"] for c in out["citations"]] == [expected]


def test_cancel_event_stops_query_early():
    import threading
    import pytest
    conn = _seed()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(chat.QueryCancelled):
        chat.answer_question(conn, FakeLLMClient([]), "七轴价格", cancel_event=cancel)


def test_comparison_normalizes_whitespace_and_case(monkeypatch):
    from app import masking
    monkeypatch.setattr(masking, "_enabled", False)
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        dict(product_name="机器人七轴", supplier="甲", spec="11.5 m", unit="套",
             unit_price=120, price_status="本次报价", tax_included=False,
             currency="CNY", category="7-Axis"),
    ])
    out = chat.answer_question(conn, FakeLLMClient([INTENT, {"matched": [1, 2]}, "ok"]), "七轴")
    assert len(out["groups"]) == 1
    assert out["groups"][0]["报价减成交价"] == 20


def test_vocabulary_returns_all_projects_across_quotes_and_sap():
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "Tesla", [
        {"item_project": "R05", "category": "Robot 机器人", "supplier": "甲", "product_name": "机器人"}
    ])
    conn.execute("INSERT INTO sap_po_files(id,path,file_name,content_hash,imported_at) VALUES(1,'a','a','h','now')")
    conn.execute("INSERT INTO sap_po_items(sap_file_id,wbs_element,category,vendor_name,created_at) "
                 "VALUES(1,'CD6-01','Robot 机器人','Fanuc','now')")
    cats, sups, projs = chat._vocabulary(conn)
    assert {"BAIC", "Tesla", "R05", "CD6", "SAP"} <= set(projs)


def test_no_result_skips_semantic_when_embed_disabled():
    conn = _seed()
    fake = FakeLLMClient(chat_responses=[{"categories": ["不存在的品类"]}, {"categories": []}])
    fake.has_embed = False
    out = chat.answer_question(conn, fake, "机器人第七轴多少钱")
    assert out["matched_count"] == 0
    assert out["selection"]["route"] != "历史报价语义检索"


def test_cross_category_fallback_finds_misclassified_compound_equipment(monkeypatch):
    monkeypatch.setattr(chat.masking, "_enabled", False)
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "SCA", "category": "Sealing 涂胶", "product_name": "自动涂胶系统",
         "spec": "单泵", "unit_price": 200000.0, "currency": "CNY", "tax_included": False,
         "price_status": "成交价", "quote_date": "2026-09-01", "source_location": "R3"},
        {"supplier": "检具厂", "category": "Gauge 检具", "product_name": "焊缝检测装置",
         "spec": "常规", "unit_price": 50000.0, "currency": "CNY", "tax_included": False,
         "price_status": "成交价", "quote_date": "2026-10-01", "source_location": "R4"},
        {"supplier": "ISV", "category": "Vision 视觉", "product_name": "涂胶检测系统",
         "spec": "一拖一", "unit_price": 100000.0, "currency": "CNY", "tax_included": False,
         "price_status": "成交价", "quote_date": "2026-08-01", "source_location": "R5"},
        {"supplier": "爱特视", "category": "Vision 视觉", "product_name": "涂胶视觉检测设备",
         "spec": "一拖一", "unit_price": 28500.0, "currency": "CNY", "tax_included": False,
         "price_status": "本次报价", "quote_date": "2026-08-01", "source_location": "R6"},
    ])
    # 1) 模型把“涂胶检测”误判为 Sealing 涂胶 + keyword="涂胶 检测"（reinforce 剔除“涂胶”后仅剩“检测”）
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=["Sealing 涂胶"], keyword="涂胶 检测", purchase_type="设备本体"),
        {"matched": [1, 2], "excluded": [{"row": 3, "reason": "其他设备"}]},
        "找到涂胶检测记录",
    ])
    out = chat.answer_question(conn, fake, "涂胶检测")
    assert out["selection"]["route"] == "跨品类检索"
    assert [c["product_name"] for c in out["citations"]] == ["涂胶检测系统", "涂胶视觉检测设备"]

    # 2) 模型输出整词 keyword="涂胶检测" + 误判品类：直接跨品类命中，无需扩词
    fake2 = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=["Sealing 涂胶"], keyword="涂胶检测", purchase_type="设备本体"),
        {"matched": [1]},
        "找到涂胶检测系统",
    ])
    out2 = chat.answer_question(conn, fake2, "涂胶检测")
    assert out2["selection"]["route"] == "跨品类检索"
    assert [c["product_name"] for c in out2["citations"]] == ["涂胶检测系统"]

    # 3) 用户前端手动限定 Sealing 涂胶时，必须尊重手动品类筛选，不能跨品类越界
    fake3 = FakeLLMClient(chat_responses=[
        dict(INTENT, categories=["Sealing 涂胶"], keyword="涂胶检测", purchase_type="设备本体"),
        {"terms": ["检测", "视觉检测"]},
    ])
    fake3.has_embed = False
    out3 = chat.answer_question(conn, fake3, "涂胶检测", category="Sealing 涂胶")
    assert out3["matched_count"] == 0 and not out3["citations"]


def test_cross_category_keyword_expansion_when_exact_phrase_absent(monkeypatch):
    monkeypatch.setattr(chat.masking, "_enabled", False)
    conn = _seed()
    fid = conn.execute("SELECT id FROM source_files").fetchone()[0]
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "SCA", "category": "Sealing 涂胶", "product_name": "自动涂胶系统",
         "spec": "单泵", "unit_price": 200000.0, "currency": "CNY", "tax_included": False,
         "price_status": "成交价", "quote_date": "2026-09-01", "source_location": "R3"},
        {"supplier": "爱特视", "category": "Vision 视觉", "product_name": "涂胶视觉检测设备",
         "spec": "一拖一", "unit_price": 28500.0, "currency": "CNY", "tax_included": False,
         "price_status": "本次报价", "quote_date": "2026-08-01", "source_location": "R6"},
    ])
    fake = FakeLLMClient(chat_responses=[
        dict(INTENT, projects=["BAIC"], categories=["Sealing 涂胶"], keyword="涂胶检测"),
        {"terms": ["涂胶", "检测", "视觉检测"]},
        {"matched": [1], "excluded": [{"row": 2, "reason": "其他设备"}]},
        "BAIC 涂胶视觉检测设备 28,500 CNY",
    ])
    out = chat.answer_question(conn, fake, "BAIC 涂胶检测")
    assert out["selection"]["route"] == "关键词扩展"
    assert [c["product_name"] for c in out["citations"]] == ["涂胶视觉检测设备"]
