from app.ingestion.normalize import (normalize_price_status, clean_number,
                                     normalize_supplier, validate_item,
                                     cross_check_totals, SEED_CATEGORIES,
                                     normalize_category)

def test_price_status():
    assert normalize_price_status("成交价") == "成交价"
    assert normalize_price_status(None) == "未标注"
    assert normalize_price_status("历史") == "历史报价"
    assert normalize_price_status("随便") == "未标注"

def test_clean_number():
    assert clean_number("￥47,900元") == 47900.0
    assert clean_number(2) == 2.0
    assert clean_number("") is None
    assert clean_number("N/A") is None

def test_number_requires_one_finite_amount():
    for value in ("13%", "12～20", "4,100,803,CK", "型号 123", "3.5.0",
                  "1,23", True, float("nan"), float("inf"), {"code": 3}):
        assert clean_number(value) is None, value
    assert clean_number("人民币 1.25 万元") == 12500
    assert clean_number("€ 1,200.50") == 1200.5
    assert clean_number("-14,293") == -14293
    assert clean_number("2台") == 2

def test_validate_removes_bad_fields_but_keeps_real_item():
    row, warnings = validate_item({"product_name": "  立柱 ", "spec": "  ", "unit_price": "13%",
                                   "currency": "人民币", "qty": True, "quote_date": "2026-02-30",
                                   "supplier": ["甲", "乙"], "model": 123})
    assert row["product_name"] == "立柱" and row["model"] == "123"
    assert row["spec"] is row["supplier"] is row["qty"] is row["unit_price"] is row["quote_date"] is None
    assert row["currency"] == "CNY"
    assert all(any(field in w for w in warnings) for field in ("单价", "数量", "日期"))

def test_date_and_price_status_are_not_inferred_from_fragments():
    for bad in ("1910-11-07", "0000-09-15", "2025-02-29", "2026-09-09 extra"):
        assert validate_item({"quote_date": bad})[0]["quote_date"] is None
    assert validate_item({"quote_date": "2024/2/29"})[0]["quote_date"] == "2024-02-29"
    assert normalize_price_status("按成交价预估") == "预估价"
    assert normalize_price_status("未成交") == "未标注"
    assert normalize_price_status("未报价") == "未标注"

def test_tax_rate_alone_is_not_a_tax_basis():
    assert validate_item({"tax_included": "13%"})[0]["tax_included"] is None
    assert validate_item({"tax_included": " 含税 "})[0]["tax_included"] is True

def test_money_and_quantity_units_must_not_be_interchanged():
    item, _ = validate_item({"unit_price": "7台", "qty": "￥42"})
    assert item["unit_price"] is item["qty"] is None
    item, _ = validate_item({"unit_price": "￥1.2万元", "qty": "1,200 pcs"})
    assert (item["unit_price"], item["qty"]) == (12000, 1200)

def test_supplier_alias():
    assert normalize_supplier("盛允科技", ["上海盛允"]) is not None  # 无包含关系返回原名
    assert normalize_supplier("盛允", ["上海盛允机械(盛允)"]) == "上海盛允机械(盛允)"

def test_validate_item_keeps_partial_fields():
    item, warnings = validate_item({"supplier": "KUKA", "category": "7-Axis",
        "product_name": "七轴", "spec": "5m", "qty": "2", "unit_price": "111,375",
        "currency": None, "tax_included": None, "price_status": "成交价"})
    assert item["unit_price"] == 111375.0 and item["qty"] == 2.0
    assert "needs_review" not in item            # 缺字段不阻断入库，不打复核标记
    assert any("币种" in w or "含税" in w for w in warnings)

def test_validate_item_blank_currency():
    item, warnings = validate_item({"product_name": "七轴", "qty": 1,
        "unit_price": 100.0, "currency": " ", "tax_included": True,
        "price_status": "成交价"})
    assert item["currency"] is None
    assert any("币种" in w for w in warnings)

def test_validate_item_clean():
    item, warnings = validate_item({"supplier": "KUKA", "category": "7-Axis",
        "product_name": "七轴", "spec": "5m", "qty": 1, "unit_price": 100.0,
        "currency": "cny", "tax_included": True, "price_status": "成交价"})
    assert item["currency"] == "CNY" and item["tax_included"] is False
    assert item["unit_price"] == 100.0
    assert warnings == []

def test_cross_check():
    items = [{"qty": 2, "unit_price": 100.0}, {"qty": 1, "unit_price": 50.0}]
    assert cross_check_totals(items, 250.0) == []                  # 偏差 0
    assert cross_check_totals(items, 300.0, tol=0.05)              # 偏差 20% -> 警告
    assert cross_check_totals(items, None) == []

def test_cross_check_zero_total():
    items = [{"qty": 2, "unit_price": 100.0}, {"qty": 1, "unit_price": 50.0}]
    assert cross_check_totals(items, 0) == []                      # 合计为 0 跳过，不除零

def test_seed_categories():
    assert "7-Axis" in SEED_CATEGORIES and len(SEED_CATEGORIES) >= 15

def test_normalize_category():
    assert normalize_category("Robot") == "Robot 机器人"      # 种子双语变体
    assert normalize_category("7 axis") == "7-Axis"           # 连字符/空格变体
    assert normalize_category("Tool") == "Tooling 工具刀具"    # 语义别名
    assert normalize_category("Other") == "其他"
    assert normalize_category("Dressing") == "Dressing 管线包"  # 加中文名，仍独立不并入修磨器
    assert normalize_category(None) is None


def test_supplier_matching_never_chooses_an_arbitrary_substring():
    assert normalize_supplier("盛允", ["盛允科技", "上海盛允"]) == "盛允"
    assert normalize_supplier("盛允科技", ["盛允", "盛允科技"]) == "盛允科技"
    assert normalize_supplier("A", ["ABC"]) == "A"
    assert normalize_supplier("fanuc", ["Fanuc"]) == "Fanuc"
    assert normalize_supplier("上海甲（北京）", ["上海甲（上海）"]) == "上海甲（北京）"


def test_unambiguous_local_calendar_dates_preserved():
    from app.ingestion.normalize import clean_date
    assert clean_date("2026年9月5日") == "2026-09-05"
    assert clean_date("2024.2.29") == "2024-02-29"
    assert clean_date("2026年2月29日") is None
    assert clean_date("03/04/2025") is None
