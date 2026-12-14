from app.ingestion.normalize import validate_item
from app.ingestion.quality import check_items
from app.ingestion.xlsx_parser import SheetData


def _check(header, row, **item):
    clean, _ = validate_item({"source_location": "报价!R2", "product_name": "泵", **item})
    [result], issues = check_items([clean], [SheetData("报价", [header, row])])
    return result, issues


def test_single_price_column_is_authoritative_including_scale_and_currency():
    item, issues = _check(["产品名称", "数量", "未税单价（万元）", "未税总价（万元）"],
                          ["泵", "2", "2.35", "4.7"], unit_price=235000, currency="USD")
    assert (item["unit_price"], item["qty"], item["tax_included"], item["currency"]) == (
        23500, 2, False, "CNY")
    assert issues[0][0] == "CORRECT"


def test_total_only_is_converted_once_from_quantity_on_the_same_row():
    header = ["设备名称", "数量", "含税总价（万元）"]
    row = ["泵", "4", "1.6"]
    for extracted in (None, 1.6, 4000, 16000):
        item, _ = _check(header, row, unit_price=extracted, qty=2)
        assert (item["unit_price"], item["tax_included"], item["currency"]) == (4000, True, "CNY")
    missing, _ = _check(header, ["泵", "", "1.6"], unit_price=16000, qty=1)
    assert missing["unit_price"] is None


def test_total_only_preserves_named_summary_and_excludes_implicit_fx():
    summary, _ = _check(["名称", "数量", "总价"], ["设备合计", "", "4000"],
                        product_name="设备合计", unit_price=4000)
    assert summary["unit_price"] == 4000
    item, _ = _check(["名称", "数量", "单价", "总价", "币种"],
                     ["泵", "2", "300", "600", "USD"], unit_price=600, currency="CNY")
    assert (item["unit_price"], item["currency"]) == (300, "USD")


def test_matrix_with_alternatives_does_not_overwrite_supplier_or_missing_prices():
    item, _ = _check(["设备", "数量", "供应商", "单价", "B单价", "总价"],
                     ["泵", "2", "A", "100", "120", "200"], supplier="B")
    assert (item["supplier"], item["unit_price"]) == ("B", None)


def test_missing_location_can_be_restored_only_with_supporting_evidence():
    header = ["设备名称", "数量", "单价"]
    row = ["泵", "2", "100"]
    item, _ = _check(header, row, source_location=None, qty=2)
    assert (item["source_location"], item["unit_price"]) == ("报价!R2", 100)
    unknown, _ = _check(header, row, source_location=None, qty=4)
    assert unknown["source_location"] is None and unknown["unit_price"] is None


def test_repeated_name_with_conflicting_specs_does_not_silently_change_price():
    rows = [["名称", "规格", "数量", "单价"], ["泵", "A", "2", "100"], ["泵", "B", "2", "200"]]
    item, _ = validate_item({"product_name": "泵", "spec": "B", "unit_price": 200, "source_location": "报价!R2"})
    [result], issues = check_items([item], [SheetData("报价", rows)])
    assert result["unit_price"] == 200
    assert result["source_location"] == "报价!R3" or any(issue[0] == "CHECK" for issue in issues)


def test_cross_check_totals_reports_mismatch():
    items = [
        validate_item({"product_name": "泵", "qty": 2, "unit_price": 100, "currency": "CNY"})[0],
        validate_item({"product_name": "阀", "qty": 1, "unit_price": 50, "currency": "CNY"})[0],
        validate_item({"product_name": "设备合计", "unit_price": 500, "currency": "CNY",
                       "source_location": "报价!R5"})[0],
    ]
    kept, issues = check_items(items)
    assert len(kept) == 3
    assert any(kind == "CHECK" and "交叉核对" in msg for kind, _, msg in issues)
