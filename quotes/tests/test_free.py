"""自由提问覆盖率、范围边界与复核候选。"""
from datetime import date

import pytest

from app import db, masking
from app.query import chat, free, home, retriever
from app.web import server
from .test_chat import _seed, ScopeClient
from .test_server import _client, _seed as server_seed


def test_brand_is_distinct_from_supplier(conn):
    result = chat.answer_question(conn, None, "型号 RB 21_1 报价")
    assert "供应商 | 品牌 | 产品 / 规格" in result["answer"]
    for c in result["citations"]:
        assert c["brand"] == conn.execute(
            "SELECT brand FROM quote_items WHERE id=?", (c["item_id"],)).fetchone()[0]
    assert " | Acme | " in result["answer"]
    header, lines = chat._fmt_rows([dict(supplier="代理商", brand=None)])
    assert "供应商 | 品牌 | 产品/规格" in header
    assert lines.startswith("代理商 | — | ")


def test_weld_timer_is_not_robot_or_software(conn):
    from app.ingestion.normalize import normalize_category
    from app.matching.inquiry import InquiryLine
    from app.matching.matcher import match_batch
    assert normalize_category("钢电焊机") == "Timer"
    assert normalize_category("点焊机器人") != "Timer"
    db.insert_quote_items(conn, 1, "BAIC", [
        dict(product_name=name, category=cat, supplier="模拟", brand="Demo", spec="150kVA",
             unit_price=price, currency="CNY", price_status="成交价")
        for name, cat, price in [("自动钢点焊机", "Timer", 100), ("人工铝点焊机", "Timer", 300),
                                 ("群控软件", "Timer", 20), ("点焊机器人", "Robot 机器人", 900),
                                 ("自动MIG焊机", "Arc Welding", 80)]])
    for q, prices in [("焊机", {100, 300}), ("查询焊机", {100, 300}), ("TIMER", {100, 300}),
                      ("钢电焊机", {100}), ("钢点焊机报价", {100}), ("铝点焊机", {300}),
                      ("点焊机器人报价", {900})]:
        result = chat.answer_question(conn, None, q)
        assert {r["unit_price"] for r in result["citations"]} == prices
    lines = [InquiryLine(i, name, "150kVA", "Demo", 1)
             for i, name in enumerate(["钢电焊机", "铝点焊机", "焊机"], 2)]
    uncertain = match_batch(conn, None, lines)
    assert [m.tier for m in uncertain] == ["精确匹配", "精确匹配", "无匹配"]
    assert all(m.suggested_price is None for m in uncertain)
    conn.execute("UPDATE quote_items SET unit='台', tax_included=0 WHERE spec='150kVA' AND brand='Demo'")
    assert [r.suggested_price for r in match_batch(conn, None, lines)] == [100, 300, None]


def test_fds_separates_legacy_line_drill_and_spares(conn):
    from app.ingestion.normalize import normalize_category
    from app.matching.inquiry import InquiryLine
    from app.matching.matcher import match_batch
    assert normalize_category("FDS 摩擦线") == "FDS 摩擦线"
    assert normalize_category("Flow Drill Screw") == "FDS 自流钻"
    db.insert_quote_items(conn, 1, "BAIC", [
        dict(product_name=name, category="FDS 自流钻", supplier="模拟", brand="Demo",
             spec="M6", unit_price=price, currency="CNY", price_status="成交价")
        for name, price in [("FDS 摩擦线", 900000), ("FDS自流钻系统", 120000), ("送钉管", 30)]])
    for question, expected in [("FDS摩擦线", 900000), ("FDS 自流钻报价", 120000),
                               ("Flow drill screw", 120000), ("FDS自流钻（Flow drill screw）", 120000)]:
        result = chat.answer_question(conn, None, question)
        assert [r["unit_price"] for r in result["citations"]] == [expected]
    ambiguous = chat.answer_question(conn, None, "FDS")
    assert not ambiguous["citations"] and "摩擦线" in ambiguous["answer"] and "自流钻" in ambiguous["answer"]
    lines = [InquiryLine(i, name, "M6", "Demo", 1)
             for i, name in enumerate(["FDS摩擦线", "FDS自流钻", "FDS"], 2)]
    uncertain = match_batch(conn, None, lines)
    assert [m.tier for m in uncertain] == ["精确匹配", "精确匹配", "无匹配"]
    assert all(m.suggested_price is None for m in uncertain)
    conn.execute("UPDATE quote_items SET unit='套', tax_included=0 WHERE spec='M6' AND brand='Demo'")
    assert [m.suggested_price for m in match_batch(conn, None, lines)] == [900000, 120000, None]


def test_dimple_device_aliases(conn):
    names = ["Dimple枪", "Dimple 冲凸枪", "Dimple枪/TOX", "搬运+Dimple 冲凸枪", "机器人系统"]
    db.insert_quote_items(conn, 1, "BAIC", [
        dict(product_name=name, spec="Handling+Dimple", unit_price=100, currency="CNY",
             supplier="模拟", category="Arplas", price_status="成交价") for name in names])
    for query in ("Dimple", "Dimple枪", "DIMPLE 枪", "dimple 冲凸枪", "查一下Dimple枪的价格"):
        result = chat.answer_question(conn, None, query)
        assert {c["product_name"] for c in result["citations"]} == set(names[:3])
    assert free.resolve("Dimple-123", {}) is None
    assert free.resolve("Dimple枪报价", {}, status="成交价")[1].price_status == "成交价"


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setattr(masking, "_enabled", False)
    c = _seed()
    c.execute("UPDATE quote_items SET model='RB 21_1', brand='Acme', quote_date='2026-09-30 23:59:59'")
    db.insert_quote_items(c, 1, "BAIC", [
        dict(supplier=sup, category="7-Axis", product_name="直线滑台", spec="12M", unit_price=price,
             currency="CNY", model=model, item_project=item, price_status=status, quote_date=day)
        for sup, price, model, item, status, day in [
            ("盛允", 75, "RB 21A1", "BAIC", "本次报价", "2026-10-01"),
            ("其他公司", 25, "RB 21_1", "BAIC", "成交价", "2026-09-01"),
            ("盛允", 5, "RB 21_1", "BAIC 2", "成交价", "2026-09-30"),
        ]])
    return c


@pytest.mark.parametrize("q,expected", [
    ("帮我查一下BAIC项目的七轴有哪些报价？", {1, 2, 3}),
    ("BAIC 七轴价格", {1, 2, 3}),
    ("七轴历史价格多少", {1, 2, 3, 4}),
    ("BAIC 2 项目的七轴，多少钱", {4}),
    ("BAIC 项目盛允报价", {1, 2}),
    ("BAIC 七轴 盛允 各家报价对比？", {1, 2}),
    ("BAIC 七轴 11.5m的报价记录", {1}),
    ("帮我看看BAIC的七轴本次报价", {2}),
    ("查2026年9月 BAIC 七轴 盛允 成交价格", {1}),
    ("查2026-09-30到2026-10-01 BAIC项目价格", {1, 2}),
    ("BAIC 物料号 RB 21_1 成交价", {1, 3}),
    ("BAIC 物料号「RB 21_1」价格", {1, 3}),
    ("BAIC 物料号 NOPE_7 成交价", set()),
    ("品牌Acme的报价记录", {1}),
    ("查询BAIC项目的品名「直线滑台」的明细", {2, 3}),
    ("BAIC 2的七轴历史报价", set()),
    ("BAIC 七轴的供应商「不存在」报价", set()),
    ("原问题「BAIC七轴盛允报价明细」，保留查询对象和规格，改问：价格区间是多少？", {1, 2}),
])
def test_local_fields_and_no_implicit_expansion(conn, q, expected):
    out = chat.answer_question(conn, None, q)
    assert out["matched_count"] == len(expected)
    assert {r["item_id"] for r in out["citations"]} == expected
    assert out["selection"]["route"] == "自由提问精确匹配"


def test_latest_and_relative_dates(conn):
    out = chat.answer_question(conn, None, "查一下 BAIC 七轴最新价格")
    assert out["citations"][0]["item_id"] == 2
    assert "2026-10-01" in out["answer"]
    index = free.vocabulary(conn, *chat._vocabulary(conn))
    f = free.resolve("去年 BAIC 七轴价格", index)[1]
    assert f.date_from == f"{date.today().year-1}-01-01"
    assert f.date_to == f"{date.today().year-1}-12-31"


def test_symbols_and_model_scope(conn):
    conn.execute("UPDATE quote_items SET model='AB%12',product_name='ÖLFLEX' WHERE id=2")
    conn.execute("UPDATE quote_items SET model='ABC12' WHERE id=1")
    for term in ("AB%12", "21_1"):
        rows = retriever.search(conn, retriever.QueryFilter(keyword=term))
        assert rows and all(term in r["model"] for r in rows)
    assert chat.answer_question(conn, None, "品名「ÖLFLEX」报价")["matched_count"] == 1
    assert not chat.answer_question(conn, None, "型号 ABC12-X 价格")["citations"]
    assert chat.answer_question(conn, None, "查BAIC七轴报价", category="7-Axis")["matched_count"] == 3


@pytest.mark.parametrize("column,field,value", [
    ("product_name", "品名", '"DEMO CORSA=12,7"'),
    ("product_name", "品名", '"DEMO MICRO M12 ""SAMPLE"""'),
    ("spec", "规格", "样品框架价（不含选配加价）"),
    ("spec", "规格", "组合，2025年成交价"),
    ("product_name", "品名", "为了通风安装的"),
    ("product_name", "品名", ":Example plated,male，6mm2"),
])
def test_pasted_field_preserves_literal(conn, column, field, value):
    conn.execute(f"UPDATE quote_items SET {column}=? WHERE id=1", (value,))
    out = chat.answer_question(conn, None, f"查询BAIC项目的{field} {value} 报价明细")
    assert [r["item_id"] for r in out["citations"]] == [1]
    assert out["overview"]["action"] == home.DETAIL


def test_free_text_honors_constraints_even_if_intent_is_wrong(conn):
    client = ScopeClient([dict(projects=["BAIC 2"], price_status="历史报价", date_to="2000-01-01",
                               keyword="BAIC 七轴", categories=["Vision"]),
                          {"matched": [1, 2, 3]}, "已分析"])
    out = chat.answer_question(conn, client, "分析 BAIC 七轴的价格为什么差别很大")
    assert out["matched_count"] == 3
    assert {r["item_id"] for r in out["citations"]} == {1, 2, 3}
    assert out["answer"] == "已分析"


def test_exclusions_do_not_turn_into_local_inclusions(conn):
    index = free.vocabulary(conn, *chat._vocabulary(conn))
    for q in ["BAIC七轴不含盛允的价格", "排除BAIC的七轴成交价", "BAIC七轴未税价",
              "BAIC七轴 50米以上的报价", "BAIC七轴这两款哪一个适合预算"]:
        assert free.resolve(q, index) is None


@pytest.mark.parametrize("question", [
    "BAIC 七轴净价", "BAIC 七轴的净价明细", "BAIC 七轴净价价格区间是多少？",
])
def test_net_price_is_not_silently_treated_as_unfiltered_price(conn, question):
    index = free.vocabulary(conn, *chat._vocabulary(conn))
    assert free.resolve(question, index) is None


@pytest.mark.parametrize("question", [
    "品名 净价测试泵 报价明细", "品名「净价测试泵」的报价明细",
])
def test_net_price_inside_exact_product_name_remains_searchable(conn, question):
    conn.execute("UPDATE quote_items SET product_name='净价测试泵' WHERE id=1")
    result = chat.answer_question(conn, None, question)
    assert result["selection"]["route"] == "自由提问精确匹配"
    assert [row["item_id"] for row in result["citations"]] == [1]


@pytest.mark.parametrize("project", ["DEMO X2411", "DEMO51175I0013S03", "SAMPLE-2025-11", "SAMPLE 2025"])
def test_code_digits_are_not_dates(conn, project):
    conn.execute("UPDATE quote_items SET item_project=?", (project,))
    index = free.vocabulary(conn, *chat._vocabulary(conn))
    for when, start, end in [("", None, None), ("2026年9月", "2026-09-01", "2026-09-30")]:
        f = retriever.QueryFilter(date_to="2000-01-01", keyword="七轴", price_status="历史报价")
        free.reinforce(f, f"分析{project}项目{when}七轴报价是否适合作预算", index, None, None)
        assert f.projects == [project] and f.exact_project and not f.keyword
        assert (f.date_from, f.date_to, f.price_status) == (start, end, None)


def test_reinforce_does_not_lock_compound_noun_to_prefix_category(conn):
    db.insert_quote_items(conn, 1, "BAIC", [
        dict(supplier="SCA", category="Sealing 涂胶", product_name="自动涂胶系统", unit_price=100,
             currency="CNY", item_project="BAIC", price_status="成交价"),
        dict(supplier="ISV", category="Vision 视觉", product_name="涂胶检测系统", unit_price=50,
             currency="CNY", item_project="BAIC", price_status="成交价"),
    ])
    index = free.vocabulary(conn, *chat._vocabulary(conn))
    f = retriever.QueryFilter(categories=["Vision 视觉"], keyword="涂胶检测")
    free.reinforce(f, "BAIC 涂胶检测多少钱", index, None, None)
    assert f.categories == ["Vision 视觉"]
    assert f.keyword == "涂胶检测"
    f2 = retriever.QueryFilter(categories=None, keyword="涂胶检测")
    free.reinforce(f2, "BAIC 涂胶检测多少钱", index, None, None)
    assert f2.categories is None
    assert f2.keyword == "涂胶检测"


def test_paged_candidate_view_is_separate_and_masked(tmp_path, monkeypatch):
    tc, c = _client(monkeypatch, tmp_path)
    fid = server_seed(c)
    db.insert_quote_items(c, fid, "BAIC", [
        dict(category="7-Axis", product_name=f"滑车 {i}", supplier="盛允", unit_price=10+i,
             price_status="成交价", currency="CNY") for i in range(26)])
    monkeypatch.setattr(masking, "_enabled", True)
    client = ScopeClient([dict(categories=["7-Axis"], purchase_type="设备本体"),
                          {"uncertain": list(range(1, 25))}])
    monkeypatch.setattr(server, "get_query_llm", lambda: client)
    q = "BAIC 七轴本体采购预算怎么定"
    out = tc.post("/api/chat", json={"question": q}).json()
    assert out["matched_count"] == 27 and not out["citations"]
    key = out["selection"]["raw_id"]
    keys = set()
    for page in [0, 1]:
        body = dict(question=q, raw_id=key, page=page)
        raw = tc.post("/api/chat", json=body).json()
        assert "不作价格推荐" in raw["answer"]
        assert not raw["groups"] and "source_path" not in str(raw) and "盛允" not in str(raw)
        keys.update(cite["key"] for cite in raw["citations"])
    assert len(keys) == 27 and len(client.requests) == 2
    monkeypatch.setattr(masking, "_enabled", False)
    assert tc.post("/api/chat", json=body).status_code == 409
