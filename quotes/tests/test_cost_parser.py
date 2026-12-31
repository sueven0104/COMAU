"""核价清单与匹配批次按同一未税口径带入 V13。所有输入都在内存中构造。"""
from io import BytesIO

import openpyxl
import pytest

from app.cost.parser import extract_from_batch, parse_confirmed_workbook
from app.demo.rfq import FormLine
from app.export.customer_draft import customer_draft
from app.export.draft import export_draft
from app.matching.equipment import parse
from app.matching.inquiry import InquiryLine, parse_inquiry_xlsx
from app.matching.matcher import CurrencyPrice, MatchResult


def _xlsx(*rows):
    wb = openpyxl.Workbook()
    wb.active.title = "清单"
    for row in rows:
        wb.active.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize(("header", "price", "expected"), [
    ("不含税单价", 10000, 20000), ("未税单价", 10000, 20000),
    ("Unit price excl. VAT", 10000, 20000), ("含税单价", 10900, 20000),
    ("含13%单价", 11300, 20000), ("含9%合价（万元）", 2.18, 20000),
])
def test_price_header_tax_overrides_title(header, price, expected):
    src = _xlsx(["报价含13%增值税"], ["设备名称", "数量", header], ["PLC", 2, price])
    result = parse_confirmed_workbook(src, vat_rate=.09)
    assert result["total_cny"] == expected
    assert not result["warnings"]


def test_tax_sibling_not_inherited_and_total_fallback_uses_own_currency_scale_tax():
    src = _xlsx(["设备名称", "数量", "含税单价", "未税单价", "未税合价（万元）", "Total Price (USD)"],
                ["甲", 2, 11300, 10000, None, None],
                ["乙", 4, None, None, None, 1000],
                ["丙", 3, None, None, 2.5, None])
    parsed = parse_confirmed_workbook(src)
    assert [x["subtotal_cny"] for x in parsed["items"]] == [20000, 7200, 25000]


@pytest.mark.parametrize("title", ["Total Price (USD)", "Total (USD)", "Subtotal (USD)", "Amount (USD)"])
def test_total_not_multiplied_by_qty(title):
    data = parse_confirmed_workbook(_xlsx(["Product", "Qty", title], ["Pump", 4, 1000]))
    assert data["total_cny"] == 7200
    assert data["items"][0]["unit_price_cny"] == 1800


def test_qty_blank_zero_negative_and_unpriced_rows_are_distinct():
    data = parse_confirmed_workbook(_xlsx(
        ["设备名称", "数量", "单价", "小计"],
        ["机器人", 0, 10000, 5000], ["X2", -3, 5000], ["X3", None, 6000],
        ["X4", None, None, 2000], ["X5", 5], ["X6", 1, 10], ["X7", "待定", 5],
        ["合计", None, None, 50000]))
    assert data["item_count"] == 7 and data["priced_count"] == 2
    assert data["detected_robot_qty"] is None
    assert [x["subtotal_cny"] for x in data["items"]] == [None, None, None, 2000, None, 10, None]
    assert len(data["warnings"]) == 5 and data["total_cny"] == 2010
    assert data["items"][0]["qty"] == 0


def test_clear_confirmed_price_does_not_reinstate_suggestion_or_old_total():
    src = _xlsx(["设备名称", "数量", "建议单价", "修改单价", "总价"], ["泵", 1, 9, None, 9])
    data = parse_confirmed_workbook(src)
    assert not data["priced_count"] and data["warnings"] and not data["recommended_anchor_rows"]


def test_currency_unsupported_blank_and_conflicting_are_not_cny():
    data = parse_confirmed_workbook(_xlsx(["设备名称", "数量", "单价", "币种"],
        ["甲", 1, 10, "JPY"], ["乙", 1, 10], ["丙", 1, "€10", "CNY"],
        ["丁", 1, 10, "人民币"], ["戊", 1, 10, "EUR"]), eur_cny=7.5)
    assert data["priced_count"] == 2 and len(data["warnings"]) == 3
    assert data["total_cny"] == 85
    data = parse_confirmed_workbook(_xlsx(["Product", "Qty", "Unit Price (JPY)"], ["Pump", 1, 1000]))
    assert not data["priced_count"] and data["warnings"]


def test_501_lines_returned_and_rounded_consistently():
    data = parse_confirmed_workbook(_xlsx(["设备名称", "数量", "单价"],
        *[["甲", 1, 10.005]] * 500, ["乙", 1, 1000000]))
    assert len(data["items"]) == data["priced_count"] == data["item_count"] == 501
    assert sum(round(x["subtotal_cny"] * 100) for x in data["items"]) == 100500500
    assert data["total_cny"] == data["anchor_total"] == data["buckets"]["D4"] == 1005005


def test_numbered_draft_candidates_require_unique_choice_and_pair_with_correct_scope():
    src = _xlsx(["产品", "数量", "修改单价 1", "币种 1", "修改单价 2", "币种 2", "价格口径 1", "价格口径 2"],
        ["甲", 3, 110, "CNY", 113, "EUR", "未税 / 套", "含13% / 套"],
        ["乙", 3, None, "CNY", 113, "EUR", "未税 / 套", "含13% / 套"],
        ["丙", 3, 110, "CNY", None, "EUR", "税别未知 / 套", "含13% / 套"])
    result = parse_confirmed_workbook(src, eur_cny=7.5)
    assert [x["subtotal_cny"] for x in result["items"]] == [None, 2250, None]
    assert len(result["warnings"]) == 2


def test_draft_duplicate_source_rows_are_alternatives():
    src = _xlsx(["行号", "产品", "数量", "建议价", "币种", "价格口径"],
        [1, "甲", 1, 100, "USD", "未税 / 台"], [1, "甲", 1, 777, "CNY", "未税 / 台"],
        [2, "乙", 2, 30, "CNY", "未税 / 台"])
    data = parse_confirmed_workbook(src)
    assert data["priced_count"] == 1 and data["total_cny"] == 60
    assert len(data["warnings"]) == 2


def test_batch_skips_ambiguous_unknown_unpriced_and_bad_qty():
    groups = [CurrencyPrice(cur, p, (p, p), [], 0, "套") for cur, p in [("USD", 100), ("CNY", 750)]]
    lines = [InquiryLine(i, "设备", qty=q) for i, q in enumerate([1, 1, 1, 1, 0, None, -1, 2])]
    matches = [MatchResult(0, "相似匹配", currency_prices=groups),
               MatchResult(1, "精确匹配", 100, currency="CNY", tax_included=None),
               MatchResult(2, "精确匹配", 100, currency="JPY", tax_included=0),
               MatchResult(3, "无匹配")]
    matches.extend(MatchResult(i, "精确匹配", 113, currency="CNY", tax_included=1) for i in range(4, 8))
    result = extract_from_batch(lines, matches)
    assert result["priced_count"] == 1 and result["total_cny"] == 200
    assert len(result["warnings"]) == 7
    with pytest.raises(ValueError):
        extract_from_batch(lines, matches[:-1])


@pytest.mark.parametrize(("header", "amount", "expected"), [
    ("单价", 11300, 20000), ("单价（万元）", 11300, 20000), ("未税单价（元）", 10000, 20000),
])
def test_equipment_draft_and_batch_tax_parity(header, amount, expected):
    source = _xlsx(["设备报价含13%增值税"], ["设备名称", "数量", header], ["机器人", 2])
    lines = parse(source)
    matches = [MatchResult(3, "精确匹配", amount, currency="CNY")]
    direct = extract_from_batch(lines, matches, vat_rate=.09)
    draft = parse_confirmed_workbook(customer_draft(source, None, lines, matches, None), vat_rate=.09)
    assert draft["total_cny"] == direct["total_cny"] == expected


def test_demo_rfq_preserves_original_precision():
    line = FormLine(1, "设备", qty=4, sheet="A", price_cell="A1")
    result = extract_from_batch([line], [MatchResult(1, "相似匹配", 300.49, currency="CNY")])
    assert result["total_cny"] == 1201.96


@pytest.mark.parametrize(("original", "expected"), [(True, 1754.19), (False, 1747.52)])
def test_ordinary_draft_export_and_batch_parity(original, expected):
    raw = _xlsx(["Product", "Description", "Qty", "Brand", "Unit"],
                ["PLC", "X1", 2, "A", "set"], ["机器人", "X2", 2, "B", "set"], ["围栏", "白色", 1, "C", "m"])
    lines = parse_inquiry_xlsx(BytesIO(raw))
    matches = [
        MatchResult(2, "相似匹配", 113.49, currency="CNY", tax_included=1, unit="套"),
        MatchResult(3, "精确匹配", 100.51, currency="EUR", tax_included=0, unit="套"),
        MatchResult(4, "相似匹配", currency_prices=[
            CurrencyPrice("CNY", 222, (222, 222), [], 0, "m"),
            CurrencyPrice("EUR", 33, (33, 33), [], 0, "m")]),
    ]
    if original:
        draft = customer_draft(raw, None, lines, matches, None)
    else:
        stream = BytesIO()
        export_draft(None, lines, matches, stream)
        draft = stream.getvalue()
    from_file = parse_confirmed_workbook(draft)
    direct = extract_from_batch(lines, matches, round_prices=original)
    assert from_file["total_cny"] == direct["total_cny"] == expected
    assert from_file["buckets"] == direct["buckets"]
    assert from_file["priced_count"] == direct["priced_count"] == 2
    assert from_file["warnings"] and direct["warnings"]


@pytest.mark.parametrize("args", [dict(usd_cny=0), dict(eur_cny=float("nan")), dict(vat_rate=-1)])
def test_invalid_conversion_parameters(args):
    with pytest.raises(ValueError):
        parse_confirmed_workbook(_xlsx(["名称", "数量", "单价"], ["甲", 2, 10]), **args)
