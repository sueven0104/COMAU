"""报价审查 01、02、04、05。使用独立合成工作簿和内存数据。"""
from io import BytesIO

import openpyxl
import pytest

from app import db
from app.export.customer_draft import SOURCE_META_NAME, customer_draft, fill_from_draft
from app.matching import equipment, tesla_ai
from app.matching.inquiry import InquiryLine, parse_inquiry_xlsx
from app.matching.matcher import MatchResult, _aggregate_prices, match_batch
from app.pricing import reference_price


def save(book):
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def table(*rows):
    book = openpyxl.Workbook()
    book.active.title = "设备"
    for row in rows:
        book.active.append(row)
    return save(book)


def draft(raw, prices):
    lines = equipment.parse(raw)
    matches = [MatchResult(ln.row_index, "精确匹配", price, currency="CNY")
               for ln, price in zip(lines, prices, strict=True)]
    return openpyxl.load_workbook(BytesIO(customer_draft(raw, None, lines, matches, None)))


def test_batch_rejects_wrong_source_and_sorted_draft_even_with_same_sheet_name():
    header = ["设备名称", "数量", "单价"]
    original = table(header, ["机器人", 1], ["按钮", 1])
    other = table(header, ["按钮", 1], ["机器人", 1])
    options = dict(original_source=original, lines=equipment.parse(original))
    with pytest.raises(ValueError, match="批次"):
        fill_from_draft(save(draft(other, [30, 100000])), **options)
    book = draft(original, [100000, 30])
    ws = book.active
    for col in range(1, ws.max_column + 1):
        a, b = ws.cell(2, col), ws.cell(3, col)
        a.value, b.value = b.value, a.value
    for kwargs in (options, {}):
        with pytest.raises(ValueError, match="顺序"):
            fill_from_draft(save(book), **kwargs)
    # 只排序右侧生成的报价列，原始设备列保持不动。
    prices_only = draft(original, [100000, 30])
    prices_only.active["D2"] = prices_only.active["E2"] = 30
    prices_only.active["D3"] = prices_only.active["E3"] = 100000
    with pytest.raises(ValueError, match="建议单价"):
        fill_from_draft(save(prices_only), **options)


def test_legacy_batch_verifies_original_fields_and_accepts_price_only_changes():
    original = table(["设备名称", "数量", "单价", "规格型号", "单位"],
                     ["机器人", 1, None, "210kg", "台"])
    book = draft(original, [100000])
    del book.defined_names[SOURCE_META_NAME]
    options = dict(original_source=original, lines=equipment.parse(original))
    book.active["G2"] = 98000
    result, _, _ = fill_from_draft(save(book), **options)
    assert openpyxl.load_workbook(BytesIO(result)).active["C2"].value == 98000
    for address, new_value in [("D2", "130kg"), ("E2", "米"), ("B2", 2)]:
        old = book.active[address].value
        book.active[address] = new_value
        with pytest.raises(ValueError, match="原表内容"):
            fill_from_draft(save(book), **options)
        book.active[address] = old


def test_identical_unidentified_lines_rejected_but_distinct_serials_allowed():
    header = ["设备名称", "数量", "单价", "序号"]
    duplicate = table(header, ["机器人", 1], ["机器人", 1])
    with pytest.raises(ValueError, match="唯一识别"):
        fill_from_draft(save(draft(duplicate, [98000, 101000])))
    indexed = table(header, ["机器人", 1, None, "A"], ["机器人", 1, None, "B"])
    out, stats, _ = fill_from_draft(save(draft(indexed, [98000, 101000])))
    assert stats["filled"] == 2
    assert SOURCE_META_NAME not in openpyxl.load_workbook(BytesIO(out)).defined_names


def sample(n, value, **changes):
    return dict(id=n, uid=f"q:{n}", origin="quote", category="Fence", product_name="围栏",
                project_code="BA汇总", currency="CNY", qty=1, tax_included=0, unit="米",
                unit_price=value, price_status="成交价", source_location=f"R{n}",
                quote_date="2026-01-01", spec=None, supplier="甲", brand=None) | changes


def database(rows):
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, dict(path="example.xlsx", content_hash="h", file_type=".xlsx",
                                project_code="A", email_subject=None, email_from=None,
                                email_date=None, email_body=None, processed_at=db.now()))
    db.insert_quote_items(conn, fid, "A", rows)
    return conn


@pytest.mark.parametrize(("title", "column", "expected"), [
    ("含 13％ 增值税", "单价", 11300), ("含13%增值税", "未税单价（元）", 10000),
    ("不含13%税", "单价", 10000), ("供应商清单", "含税单价", 11300),
])
def test_first_row_tax_and_explicit_column_precedence(title, column, expected):
    raw = table([title], ["设备名称", "数量", "单位", column], ["围栏", 2, "米"])
    lines = equipment.parse(raw)
    result, = equipment.match(database([sample(1, 10000)]), lines)
    assert result.suggested_price == expected
    assert result.tax_included == lines[0].tax == int(expected == 11300)


def test_explicit_nonstandard_rate_cannot_use_13_percent():
    raw = table(["清单含9%税"], ["设备名称", "数量", "单位", "单价"], ["围栏", 2, "米"])
    result, = equipment.match(database([sample(1, 10000)]), equipment.parse(raw))
    assert result.suggested_price is None and "其他税率" in result.explanation


def test_only_comparable_units_and_tax_can_share_an_estimate():
    rows = [sample(1, 665, unit="m"), sample(2, 6650, unit="套"),
            sample(3, 720, tax_included=1, price_status="历史报价")]
    results, _ = _aggregate_prices(rows)
    assert results["suggested_price"] is None
    assert {(p.unit, p.tax_included, p.suggested_price) for p in results["currency_prices"]} == {
        ("米", 0, 665), ("米", 1, 720), ("套", 0, 6650)}
    pool = {"围栏": rows}
    for unit, expected in [("each", 6650), ("米", 665), ("kg", None)]:
        hit = tesla_ai._domain_match(equipment.Equipment(1, "Fence", unit=unit), pool)
        assert hit.suggested_price == expected
    raw = table(["Product", "Qty", "Category", "Unit"], ["围栏", 2, "Fence", "套"])
    line, = parse_inquiry_xlsx(BytesIO(raw))
    assert line.unit == "套"
    match, = match_batch(database(rows), None, [line])
    assert match.suggested_price == 6650


def test_prefer_deal_within_scope_only_and_do_not_price_unknown_currency():
    rows = [sample(1, 665, price_status="历史报价"), sample(2, 99, project_code="B", currency="EUR")]
    result, _ = _aggregate_prices(rows)
    assert [(g.currency, g.suggested_price) for g in result["currency_prices"]] == [("CNY", 665), ("EUR", 99)]
    assert result["suggested_price"] is None
    same, selected = _aggregate_prices([rows[0], sample(3, 600, project_code="B")])
    assert same["suggested_price"] == 600 and selected[0]["id"] == 3
    for missing in ("currency", "tax_included", "unit"):
        unknown, _ = _aggregate_prices([sample(4, 700, **{missing: None})])
        assert unknown["suggested_price"] is None
        assert "未知" in unknown["confidence_label"]


def test_matching_spec_precedes_source_and_outlier_pair_does_not_auto_fill():
    line = InquiryLine(1, "围栏", spec="1.8m", qty=1, unit="m")
    result, _ = _aggregate_prices([sample(1, 200, spec="1.2m"),
                                   sample(2, 350, spec="1.8m", project_code="B")], line=line)
    assert result["suggested_price"] == 350
    rows = [sample(1, 100), sample(2, 3000)]
    agg, _ = _aggregate_prices(rows)
    assert agg["suggested_price"] is None and agg["price_range"] == (100, 3000)
    raw = table(["设备名称", "单位", "数量", "单价"], ["围栏", "米", 1])
    lines = equipment.parse(raw)
    result, = equipment.match(database(rows), lines)
    assert result.suggested_price is None and "价差" in result.explanation
    out = equipment.fill(raw, lines, [result])
    assert openpyxl.load_workbook(BytesIO(out)).active["D2"].value is None


def test_weighted_estimate_and_missing_dates():
    rows = [sample(1, 100, quote_date="2024-01-02"), sample(2, 160)]
    assert reference_price(rows)[0] == pytest.approx(140)
    assert reference_price(rows[::-1])[0] == pytest.approx(140)
    rows[0]["quote_date"] = None
    assert reference_price(rows)[0] == 130
