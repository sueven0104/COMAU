"""首页确定性查询与自由提问分流。"""
import pytest
from app import masking
from app.query import chat
from .test_chat import _seed

QUESTIONS = ("各家报价对比？", "最低成交价是多少？", "价格区间是多少？")


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setattr(masking, "_enabled", False)
    return _seed()


def add(conn, status, price, supplier="乙", spec="11.5m", currency="CNY", tax=1,
        unit="套", product="机器人七轴", project="BAIC", model=None):
    conn.execute("""INSERT INTO quote_items(source_file_id,project_code,item_project,supplier,
        category,product_name,spec,model,qty,unit,unit_price,currency,tax_included,price_status,
        quote_date,source_location,confidence,needs_review,created_at)
        VALUES(1,'汇总',?,?,'7-Axis',?,?,?,1,?,?,?,?,?,'2026-08-01','R3',1,0,'now')""",
        (project, supplier, product, spec, model, unit, price, currency, tax, status))


@pytest.mark.parametrize("i", range(3))
def test_shortcuts_and_typed_queries(conn, i):
    add(conn, "本次报价", 120)
    add(conn, "历史报价", 80, project="BAIC 2")
    q = "BAIC 七轴 " + QUESTIONS[i]
    out = chat.answer_question(conn, None, q, project="BAIC", category="7-Axis",
                               status="成交价" if i == 1 else None)
    assert out == chat.answer_question(conn, None, q)
    assert out["matched_count"] == 2 and len(out["citations"]) == 2
    assert "120" in out["answer"] and "100" in out["answer"]
    assert chat.answer_question(conn, None, "七轴" + QUESTIONS[i])["matched_count"] == 3
    assert chat.answer_question(conn, None, "BAIC 2 " + QUESTIONS[i])["matched_count"] == 1


def test_no_deal_reports_offers_and_estimates_separately(conn):
    conn.execute("UPDATE quote_items SET price_status='历史报价'")
    add(conn, "预估价", 1)
    add(conn, "未标注", 2)
    out = chat.answer_question(conn, None, "BAIC 七轴 最低成交价是多少？", status="成交价")
    assert "没有成交记录" in out["answer"] and "历史报价" in out["answer"]
    assert len(out["citations"]) == 3 and not out["groups"]


def test_group_extremes_use_all_rows_and_every_source_is_reachable(conn):
    for i in range(31):
        add(conn, "成交价", 10+i)
    add(conn, "成交价", 3)
    for kw in [dict(currency="USD"), dict(spec="3m"), dict(tax=0), dict(unit="件"),
               dict(tax=None), dict(spec=None), dict(product="总计"), dict(model="F2")]:
        add(conn, "成交价", 1, **kw)
    add(conn, "预估价", 0.1)
    add(conn, "历史报价", 0.2)
    q = "BAIC 七轴 最低成交价是多少？"
    out = chat.answer_question(conn, None, q)
    # 旧记录的空税别、含税标记和未税标记均按未税成交价同组比较。
    assert out["citations"][0]["unit_price"] == 1
    assert out["groups"][0]["min"] == 1 and "最低成交价" in out["answer"]
    other = chat.answer_question(conn, None, q, page=1)
    ids = [r["key"] for r in out["citations"] + other["citations"]]
    assert len(ids) == len(set(ids)) == out["matched_count"] == 43
    bands = chat.answer_question(conn, None, "BAIC 七轴 价格区间是多少？")
    assert (bands["groups"][0]["min"], bands["groups"][0]["max"]) == (1, 100)


def test_same_spec_competition_and_masked_paging(conn, monkeypatch):
    conn.execute("UPDATE quote_items SET price_status='本次报价'")
    add(conn, "本次报价", 95, tax=0)
    add(conn, "历史报价", 40)
    add(conn, "成交价", 60)
    add(conn, "预估价", 1)
    q = "BAIC 七轴 各家报价对比？"
    out = chat.answer_question(conn, None, q)
    assert out["groups"][0]["min"] == 95 and "乙" in out["answer"].splitlines()[0]
    monkeypatch.setattr(masking, "_enabled", True)
    monkeypatch.setattr(masking, "_coefficient", 1.1)
    out = chat.answer_question(conn, None, q)
    assert out["groups"][0]["min"] == 104.5
    assert "盛允" not in out["answer"] and "BAIC" not in out["answer"]
    assert "供应商 A" in out["answer"] and "供应商 B" in out["answer"]
