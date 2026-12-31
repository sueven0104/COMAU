"""工程数量独立于价格，所有清单在内存中合成。"""
from io import BytesIO

import openpyxl
import pytest

from app.cost.parser import extract_from_batch, parse_confirmed_workbook
from app.demo.rfq import FormLine
from app.matching.equipment import parse
from app.matching.inquiry import parse_inquiry_xlsx
from app.matching.matcher import MatchResult


def _book(*sheets):
    book = openpyxl.Workbook(write_only=True)
    for i, rows in enumerate(sheets):
        ws = book.create_sheet(f"清单{i}")
        for row in rows:
            ws.append(row)
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def _counts(data):
    return tuple(data[f"detected_{key}_qty"] for key in ("robot", "plc", "fixture", "station"))


def test_quantities_do_not_depend_on_price_or_price_column():
    rows = [
        ["产线", "工位编号", "设备名称", "数量"],
        ["A", "ST10", "机器人本体", 3],
        ["A", " st10 ", "PLC控制柜", 2],
        ["A", "ST20", "焊接夹具", 4],
        ["B", "ST10", "定位夹具总成", 2],
    ]
    missing = parse_confirmed_workbook(_book(rows))
    priced = parse_confirmed_workbook(_book([rows[0] + ["单价"], *[r + [50] for r in rows[1:]]]))
    assert _counts(missing) == _counts(priced) == (3, 2, 6, 3)
    assert missing["priced_count"] == 0 and len(missing["warnings"]) == 4
    assert priced["total_cny"] == 550


def test_distinct_stations_across_sheets_use_line_when_available():
    header = ["设备名称", "工位号", "数量", "单价"]
    a = [header.copy(), ["机器人", 100, 2, 500]]
    b = [header.copy(), ["PLC", 100, 1, 300]]
    # 表中没有产线时，另一张表相同的工位编号未必是同一工位。
    assert _counts(parse_confirmed_workbook(_book(a, b))) == (2, 1, None, 2)
    for rows in (a, b):
        rows[0].append("产线号")
        rows[1].append("L1")
    assert _counts(parse_confirmed_workbook(_book(a, b))) == (2, 1, None, 1)


@pytest.mark.parametrize("name", ["工位数量", "工位数", "Station Qty", "No. of Stations"])
def test_explicit_station_totals_are_not_station_ids(name):
    rows = [["Line", "Station No.", "Equipment", "Qty", name, "Unit Price (USD)"],
            ["A", "ST10", "Robot", 1, 12, None], ["A", "ST20", "Jig", 2, 12, 50],
            ["B", "ST10", "PLC Panel", 1, 5, 10]]
    assert _counts(parse_confirmed_workbook(_book(rows))) == (1, 1, 2, 17)
    rows[2][4] = 9
    assert parse_confirmed_workbook(_book(rows))["detected_station_qty"] is None


def test_plain_serial_and_station_mentions_cannot_infer_stations():
    rows = [["编号", "产品", "数量", "价格"],
            [1, "双工位转台", 3, 100], [2, "工位监视屏", 12, 100], [3, "16工位监控软件", 1, 100]]
    assert _counts(parse_confirmed_workbook(_book(rows))) == (None, None, None, None)
    rows.append([4, "工位数量", 12])
    assert _counts(parse_confirmed_workbook(_book(rows))) == (None, None, None, 12)


def test_do_not_infer_whole_units_from_accessories_categories_brand_services_or_summaries():
    rows = [["Product", "Qty", "Brand", "Category", "Description", "Unit", "Unit Price"]]
    for name in (
        "ABB", "KUKA", "Fanuc", "Comau NJ", "机器人控制柜", "机器人底座", "Robot 7-axis",
        "Robot Controller", "机器人管线包", "PLC电缆", "PLC I/O模块", "PLC Programming",
        "NC控制柜", "控制柜", "夹具定位销", "夹具备件", "夹具底板", "夹具气缸", "夹具设计", "夹具部件",
        "Fixture base", "Fixture spare parts", "Jig clamp", "Robot Total", "PLC 小计",
    ):
        rows.append([name, 10, "ABB", "Robot", "用于机器人和PLC", "set", 5])
    rows.extend([["机器人", 20, None, None, None, "小时", 1],
                 ["Robot (including controller)", 1, "Fanuc", None, "含底座", "ea", 10],
                 ["Robot", 7, None, "备件", "备用", "台", 20],
                 ["PLC 主控柜", 2], ["Welding fixtures", 3], ["Cobot", 1]])
    assert _counts(parse_confirmed_workbook(_book(rows))) == (2, 2, 3, None)


def test_bad_quantities_and_duplicated_candidates_do_not_inflate_counts():
    rows = [["行号", "产品", "数量", "建议价", "币种", "价格口径", "工位编号"],
            [1, "机器人", 2, 100, "USD", "未税 / 台", "A"],
            [1, "机器人", 2, 750, "CNY", "未税 / 台", "A"],
            [2, "PLC", 1, None, "USD", "未税 / 台", "B"],
            [2, "PLC", 1, 500, "CNY", "未税 / 台", "B"]]
    for i, qty in enumerate([0, -4, 2.8, "无效", None, True], 3):
        rows.append([i, "夹具", qty, 100, "CNY", "未税 / 台", str(i)])
    data = parse_confirmed_workbook(_book(rows))
    assert _counts(data) == (2, 1, None, 2)
    assert data["items"][0]["subtotal_cny"] is None
    assert data["items"][3]["subtotal_cny"] == 500


@pytest.mark.parametrize("equipment", [False, True])
def test_real_batch_line_objects_recover_station_columns_without_unconfirmed_prices(equipment):
    rows = [["Line", "Station", "Product", "Qty", "Brand", "Unit"],
            ["A", 500, "Robot", 3, "ABB", "set"],
            ["A", 500, "PLC", 4, "Demo", "ea"],
            ["B", 500, "Fixture", 5, "Demo", "set"]]
    if equipment:
        rows[0].append("Unit Price")
    raw = _book(rows)
    lines = parse(raw) if equipment else parse_inquiry_xlsx(BytesIO(raw))
    assert len(lines) == 3
    matches = [MatchResult(ln.row_index, "无匹配") for ln in lines]
    direct = extract_from_batch(lines, matches, source=raw)
    assert _counts(direct) == _counts(parse_confirmed_workbook(raw)) == (3, 4, 5, 2)
    assert direct["total_cny"] == 0


def test_form_line_source_recovers_station_without_worksheet_path_or_header():
    rows = [["工艺清单"], ["工位", "设备描述", "数量", "单价"],
            ["A", "焊接机械臂（仅本体）", 4], ["A", "机械臂增高支座", 4],
            ["A", "焊接机械臂防磨线束总成", 4], ["B", "Linear travel track for a robot arm", 1],
            ["B", "Articulated industrial arm, body only", 2]]
    raw = _book(rows)
    lines = [FormLine(i, r[1], qty=r[2], sheet="清单0", price_cell=f"D{i}") for i, r in enumerate(rows[2:], 3)]
    direct = extract_from_batch(lines, [MatchResult(i, "无匹配") for i in range(len(lines))], source=raw)
    assert _counts(direct) == _counts(parse_confirmed_workbook(raw)) == (6, None, None, 2)
