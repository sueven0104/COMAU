import openpyxl
from urllib.parse import unquote

from app import db
from app.export.draft import export_draft
from app.matching.inquiry import InquiryLine
from app.matching.matcher import MatchResult

def test_export_draft_columns_and_rows(tmp_path):
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/BAIC/盛允.xlsx", "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    ids = db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "盛允", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "11.5m", "brand": "盛允", "model": None, "qty": 1, "unit": "套",
         "unit_price": 100.0, "currency": "CNY", "tax_included": True,
         "price_status": "成交价", "quote_date": "2026-09-01", "terms": None,
         "source_location": "R2", "confidence": 0.9, "needs_review": 0}])
    lines = [InquiryLine(2, "7-Axis七轴", "机器人七轴 11.5m", "盛允", 2)]
    matches = [MatchResult(2, "精确匹配", suggested_price=100.0,
                           quote_item_ids=ids, basis="BAIC/盛允/2026-09-01/成交价",
                           explanation="参考成交价")]
    out = tmp_path / "draft.xlsx"
    export_draft(conn, lines, matches, out)
    ws = openpyxl.load_workbook(out).active
    header = [c.value for c in ws[1]]
    assert header[:3] == ["行号", "产品", "规格"]
    assert "建议价" in header and "溯源" in header and "需人工确认" in header
    row2 = [c.value for c in ws[2]]
    assert row2[0] == 2 and row2[header.index("建议价")] == 100.0
    assert "盛允.xlsx" in row2[header.index("溯源")]

def test_export_draft_trace_relative_and_hyperlink(tmp_path):
    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/OldMachine/COMAU/raw_data/BAIC/7-axis/盛允报价.xlsx",
        "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    ids = db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "盛允", "category": "7-Axis", "product_name": "机器人七轴",
         "spec": "11.5m", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 100.0, "currency": "CNY", "tax_included": True,
         "price_status": "本次报价", "quote_date": "2026-09-01", "terms": None,
         "source_location": "R3", "confidence": 0.9, "needs_review": 0}])
    lines = [InquiryLine(1, "7-Axis七轴", "机器人七轴 11.5m", None, 1)]
    matches = [MatchResult(1, "相似匹配", quote_item_ids=ids, basis="b",
                           explanation="e")]
    root = tmp_path / "raw_data"
    (root / "BAIC" / "7-axis").mkdir(parents=True)
    (root / "BAIC" / "7-axis" / "盛允报价.xlsx").write_bytes(b"x")
    out = tmp_path / "draft.xlsx"
    export_draft(conn, lines, matches, out, data_root=root)
    ws = openpyxl.load_workbook(out).active
    header = [c.value for c in ws[1]]
    trace = ws.cell(row=2, column=header.index("溯源") + 1)
    assert trace.value == "raw_data/BAIC/7-axis/盛允报价.xlsx R3"
    assert unquote(trace.hyperlink.target).endswith("盛允报价.xlsx")


def test_customer_draft_keeps_original_styles_and_rows():
    from io import BytesIO
    from zipfile import ZipFile
    from app.export.customer_draft import customer_draft
    from app.matching import equipment

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.merge_cells("A1:E1")
    sheet["A1"] = "设备清单"
    sheet.append(["设备名称", "数量", "单价", "合计"])
    sheet.append(["设备甲", 2, None, "=B3*C3"])
    sheet["C3"].fill = openpyxl.styles.PatternFill("solid", fgColor="FFFFCC00")
    sheet["C3"].font = openpyxl.styles.Font(color="FF112233", bold=True)
    sheet["C3"].number_format = "#,##0.00"
    sheet.column_dimensions["C"].width = 22
    sheet.column_dimensions.group("F", "Z", hidden=True)
    book.create_sheet("附件")["A1"] = "保留"
    source = BytesIO()
    book.save(source)
    raw = source.getvalue()
    lines = equipment.parse(raw)
    result = customer_draft(raw, None, lines, [MatchResult(3, "相似匹配", 120.6, (100.2, 149.8))], None)
    with ZipFile(BytesIO(raw)) as old, ZipFile(BytesIO(result)) as new:
        for name in old.namelist():
            if name not in ("xl/worksheets/sheet1.xml", "xl/styles.xml", "xl/workbook.xml"):
                assert old.read(name) == new.read(name)
    draft = openpyxl.load_workbook(BytesIO(result)).active
    assert draft["C3"].value is None
    assert draft["C3"]._style == sheet["C3"]._style
    assert draft.column_dimensions["C"].width == 22
    assert draft.column_dimensions["C"].hidden
    assert draft["D3"].value == "=B3*C3"
    assert str(draft.merged_cells) == "A1:E1"
    assert not draft.column_dimensions["F"].hidden
    assert not draft.column_dimensions["G"].hidden
    assert draft["F2"].value == "建议单价" and draft["F3"].value == 121
    assert draft["G2"].value == "修改单价" and draft["G3"].value == 121
    assert draft["I3"].value == "100~150"
    assert draft["F3"].fill.fill_type == "solid"
    assert draft["F3"].number_format == "#,##0"
    assert draft["G3"].number_format == "#,##0"
    assert draft["G3"].fill.fill_type is None
    assert any("$G3<>$F3" in (r.formula or []) for cf in draft.conditional_formatting for r in cf.rules)
    assert draft.column_dimensions["O"].hidden


def test_tesla_costbreakdown_draft_hides_k_and_n_to_al_and_clean_roundtrip():
    from io import BytesIO
    from app.export.customer_draft import customer_draft, fill_from_draft
    from app.matching import equipment

    book = openpyxl.Workbook()
    gen = book.active
    gen.title = "GeneralInfo"
    gen["D24"] = "EUR"
    ws = book.create_sheet("CostBreakdown")
    headers = [""] * 38
    headers[4] = "General Cost Category"
    headers[5] = "Cost Detail Description (Free Text)"
    headers[6] = "Cost Code Description"
    headers[7] = "Cost Code"
    headers[10] = "Unit Price"
    headers[11] = "Quantity"
    headers[12] = "Unit of Measure"
    headers[37] = "WBS Ref"
    for row_i in range(1, 6):
        ws.append([None])
    ws.append(headers)
    r7 = [None] * 38
    r7[4], r7[5], r7[6], r7[7], r7[11], r7[12], r7[37] = "Material", "Robot", "Robots", "41.31.19.00", 2, "each", "ref"
    ws.append(r7)
    r8 = [None] * 38
    r8[4], r8[5], r8[6], r8[7], r8[11], r8[12], r8[37] = "Material", "Unknown Item", "Other", "41.99.00.00", 1, "each", "ref"
    ws.append(r8)
    r9 = [None] * 38
    r9[4], r9[5], r9[6], r9[7], r9[11], r9[12], r9[37] = "Material", "RIP", "RIP", "27.24.00.00", 4, "each", "ref"
    ws.append(r9)
    ws["K7"].number_format = "#,##0"
    orig_k7_style = ws["K7"]._style

    buf = BytesIO()
    book.save(buf)
    raw = buf.getvalue()
    lines = equipment.parse(raw)
    assert len(lines) == 3
    matches = [
        MatchResult(7, "精确匹配", 97261.43, (92250.2, 114834.9), [], basis="b", explanation="e", currency="CNY"),
        MatchResult(8, "无匹配", None, None, [], explanation="无报价", currency="CNY"),
        MatchResult(9, "相似匹配", 5139.6, (2911.0, 7368.0), [], basis="b2", explanation="e2", currency="CNY"),
    ]
    matches[2].sample_count = 2
    draft_bytes = customer_draft(raw, None, lines, matches, None)
    draft_wb = openpyxl.load_workbook(BytesIO(draft_bytes))
    dws = draft_wb["CostBreakdown"]
    # K 和 N:AL 隐藏，L（数量）和 M（单位）保持可见
    def is_hidden(ws, col_idx):
        for dim in ws.column_dimensions.values():
            if dim.min <= col_idx <= dim.max and dim.hidden:
                return True
        return False

    assert is_hidden(dws, 11)        # K
    assert not is_hidden(dws, 12)    # L (Quantity)
    assert not is_hidden(dws, 13)    # M (Unit of Measure)
    assert is_hidden(dws, 14)        # N
    assert is_hidden(dws, 38)        # AL
    assert not is_hidden(dws, 39)    # AM (建议单价)
    assert not is_hidden(dws, 40)    # AN (修改单价)
    # 建议单价取整 + 标绿；修改单价复制且不标绿
    assert dws["AM6"].value == "建议单价" and dws["AN6"].value == "修改单价"
    assert dws["AM7"].value == 97261 and dws["AN7"].value == 97261
    assert dws["AM8"].value is None and dws["AN8"].value is None
    assert dws["AM9"].value == 5140 and dws["AN9"].value == 5140
    assert dws["AP7"].value == "92,250~114,835"
    assert dws["AM7"].fill.fgColor.rgb == "FF004529"  # 强匹配深绿
    assert dws["AM8"].fill.fill_type is None          # 无价格空白格不标绿
    assert dws["AN7"].fill.fill_type is None
    assert any("$AN7<>$AM7" in (r.formula or []) for cf in dws.conditional_formatting for r in cf.rules)

    # 模拟用户在 Excel 修改「修改单价」：改价、补填、清空
    dws["AN7"] = 100000   # 改价
    dws["AN8"] = 8888     # 补填
    dws["AN9"] = None     # 清空
    edited_buf = BytesIO()
    draft_wb.save(edited_buf)
    edited_bytes = edited_buf.getvalue()

    # 同会话回填 & 跨会话独立回填，结果都应为干净无色原表
    for filled_bytes, stats, suffix in (
        fill_from_draft(edited_bytes, original_source=raw, lines=lines),
        fill_from_draft(edited_bytes),
    ):
        assert suffix == ".xlsx"
        assert stats == {"total": 3, "filled": 2, "modified": 1, "added": 1, "cleared": 1}
        wb_out = openpyxl.load_workbook(BytesIO(filled_bytes))
        assert wb_out["GeneralInfo"]["D24"].value == "CNY"
        assert "_QuoteIntelDraft" not in wb_out.defined_names
        ows = wb_out["CostBreakdown"]
        assert ows["K7"].value == 100000
        assert ows["K8"].value == 8888
        assert ows["K9"].value is None
        assert ows["K7"].fill.fill_type is None
        assert ows["K7"]._style == orig_k7_style
        assert not is_hidden(ows, 11)
        assert not is_hidden(ows, 14)
        assert not is_hidden(ows, 38)
        assert ows["AM6"].value is None and ows["AM7"].value is None and ows["AN7"].value is None
        assert len(ows.conditional_formatting) == 0
