import openpyxl
from app.ingestion.xlsx_parser import parse_xlsx

def test_parse_serializes_all_sheets(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "报价"
    ws.append(["设备", "数量", "单价"])
    ws.append(["七轴", 2, 47900.0])
    ws2 = wb.create_sheet("空表")
    ws2.append([None, None])
    f = tmp_path / "q.xlsx"
    wb.save(f)
    sheets = parse_xlsx(f)
    assert len(sheets) == 1                     # 全空 sheet 丢弃
    assert sheets[0].name == "报价"
    assert sheets[0].rows[0] == ["设备", "数量", "单价"]
    assert sheets[0].rows[1] == ["七轴", "2", "47900"]  # 数字字符串化、整数去 .0

def test_parse_datetime_cells(tmp_path):
    import datetime as dt
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append([dt.date(2026, 9, 9), dt.datetime(2026, 9, 9, 14, 30), 1.5])
    f = tmp_path / "d.xlsx"; wb.save(f)
    sheets = parse_xlsx(f)
    assert sheets[0].rows[0] == ["2026-09-09", "2026-09-09 14:30:00", "1.5"]

def test_parse_caps_rows_and_cols(tmp_path):
    wb = openpyxl.Workbook(); ws = wb.active
    for i in range(5):
        ws.append([f"a{i}", f"b{i}", f"c{i}"])
    f = tmp_path / "cap.xlsx"; wb.save(f)
    sheets = parse_xlsx(f, max_rows=2, max_cols=2)
    assert sheets[0].rows == [["a0", "b0"], ["a1", "b1"]]

def test_parse_reads_all_rows_by_default(tmp_path):
    wb = openpyxl.Workbook(); ws = wb.active
    for i in range(600):
        ws.append([f"a{i}"])
    f = tmp_path / "big.xlsx"; wb.save(f)
    sheets = parse_xlsx(f)                        # 默认不限行（分片模式全量读取）
    assert len(sheets[0].rows) == 600
    assert sheets[0].rows[-1] == ["a599"]  # 末行内容未被截断/串位


def test_read_prices_beyond_column_40_without_tail_padding(tmp_path):
    book = openpyxl.Workbook()
    book.active["BH4"] = "实际单价"
    book.active["BH9"] = 13500
    path = tmp_path / "wide.xlsx"
    book.save(path)
    [s] = parse_xlsx(path)
    assert s.row_numbers == [4, 9]
    assert len(s.rows[-1]) == 60 and s.rows[-1][-1] == "13500"
