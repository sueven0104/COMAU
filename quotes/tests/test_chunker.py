from app.ingestion.chunker import chunk_xlsx_sheets
from app.ingestion.xlsx_parser import SheetData

def _sheet(name, n_data):
    rows = [["c1", "c2"]] + [[f"v{i}a", f"v{i}b"] for i in range(n_data)]
    return SheetData(name=name, rows=rows)

def test_row_budget_and_header_repeat():
    chunks = chunk_xlsx_sheets([_sheet("S", 500)], max_rows=220, max_chars=30_000)
    assert len(chunks) == 3                       # 220 + 220 + 60
    for c in chunks:
        lines = c.splitlines()
        assert lines[1] == "c1 | c2"              # 每片重复表头（第0行是标题）
        assert len(lines) - 2 <= 220
    assert sum(len(c.splitlines()) - 2 for c in chunks) == 500   # 行数守恒

def test_char_budget():
    long_row = ["x" * 200, "y" * 200]             # 每行序列化约 403 字符
    rows = [["H1", "H2"]] + [long_row[:] for _ in range(200)]
    chunks = chunk_xlsx_sheets([SheetData("S", rows)], max_rows=10_000, max_chars=30_000)
    assert len(chunks) >= 2
    for c in chunks[:-1]:                         # 除末片外都应满预算（单行超长除外）
        assert len(c) <= 30_000
    assert sum(len(c.splitlines()) - 2 for c in chunks) == 200

def test_oversized_single_row_no_infinite_loop():
    chunks = chunk_xlsx_sheets(
        [SheetData("S", [["H"], ["z" * 50_000]])], max_rows=220, max_chars=30_000)
    assert len(chunks) == 1
    assert len(chunks[0]) > 30_000                # 单行超长强制收 1 行

def test_multi_sheet_not_mixed_and_numbering():
    chunks = chunk_xlsx_sheets([_sheet("A", 5), _sheet("B", 3)], max_rows=3, max_chars=30_000)
    assert len(chunks) == 3                       # A: 3+2，B: 3
    assert "Sheet A" in chunks[0] and "第1/3片" in chunks[0]
    assert "对应源文件第2-4行" in chunks[0]        # 数据行源行号（表头=第1行）
    assert "对应源文件第5-6行" in chunks[1]
    assert "Sheet B" in chunks[2] and "第3/3片" in chunks[2]

def test_header_only_sheet():
    chunks = chunk_xlsx_sheets([SheetData("S", [["H1", "H2"]])], max_rows=220, max_chars=30_000)
    assert len(chunks) == 1
    assert "H1 | H2" in chunks[0] and "第1/1片" in chunks[0]

def test_empty_sheet_skipped():
    assert chunk_xlsx_sheets([SheetData("空", [])], max_rows=220, max_chars=30_000) == []


def test_chunk_labels_use_excel_rows_after_blank_rows(tmp_path):
    from openpyxl import Workbook
    from app.ingestion.xlsx_parser import parse_xlsx
    path = tmp_path / "gap.xlsx"
    book = Workbook()
    book.active["A1"] = "Product"
    book.active["A2"] = "Pump"
    book.active["A4"] = "Motor"
    book.active["A10"] = "Valve"
    book.save(path)
    chunks = chunk_xlsx_sheets(parse_xlsx(path), max_rows=10, max_chars=30000)
    # 少量空行（≤3 行）合并为同一片，避免碎片化调用；大空行间隔（>3 行）自动切分
    assert len(chunks) == 2
    assert "对应源文件第2-4行" in chunks[0] and "R4 | Motor" in chunks[0]
    assert "对应源文件第10-10行" in chunks[1] and "R10 | Valve" in chunks[1]


def test_cover_and_header_do_not_generate_empty_data_chunks():
    from app.ingestion.chunker import worksheet_chunks
    sheet = SheetData("报价", [["供应商报价"], ["币种 CNY"], ["名称", "数量", "单价"],
                             ["泵", "1", "300"], ["阀", "2", "400"]], [1, 3, 8, 9, 10])
    parts = list(worksheet_chunks([sheet], max_rows=1, max_chars=500))
    assert len(parts) == 2
    for i, (payload, part) in enumerate(parts):
        assert payload.count("名称 | 数量 | 单价") == 1
        assert "币种 CNY" in payload
        assert part.row_numbers == [8, i + 9]
        assert f"第{i+9}-{i+9}行" in payload
