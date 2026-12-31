"""Helpers used in both test runtimes. Compare workbook contents, not ZIP timestamps."""
from io import BytesIO
from pathlib import Path

import openpyxl


def save(book):
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def edit(draft, invalid=False):
    """Edit the actual runtime's draft, including a new price and a removed price."""
    book = openpyxl.load_workbook(BytesIO(draft))
    sheet = book["设备表"]
    column = next(c.column for c in sheet[2] if c.value == "修改单价")
    sheet.cell(3, column).value = -1 if invalid else "50,123"
    sheet.cell(4, column).value = 8888
    sheet.cell(5, column).value = None
    return save(book)


def change_locked_column(draft, header):
    """A valid number in the wrong column must not reach the customer sheet."""
    book = openpyxl.load_workbook(BytesIO(draft))
    ws = book["设备表"]
    column = next(c.column for c in ws[2] if c.value == header)
    ws.cell(3, column).value += 1
    return save(book)


def snapshot(data, *, local_masked=False, site=False):
    book = openpyxl.load_workbook(BytesIO(data))
    sheets = {}
    for ws in book:
        cells = {}
        for row in ws:
            for c in row:
                if site and c.hyperlink:
                    assert not c.hyperlink.target.startswith("file:"), c.coordinate
                value = c.value
                if local_masked and isinstance(value, str) and "raw_data/" in value:
                    # The local masked export retains trace paths. Sites intentionally omits them.
                    if c.hyperlink:
                        # Desktop trace links also apply Excel's default Hyperlink style.
                        continue
                    value = None
                if value is None and not c.has_style:
                    continue
                cells[c.coordinate] = [value, c.number_format, c.fill.fill_type,
                                       str(c.fill.fgColor.value), c.font.bold]
        sheets[ws.title] = dict(
            state=ws.sheet_state, cells=cells, merged=str(ws.merged_cells),
            freeze=ws.freeze_panes, print_area=ws.print_area,
            widths=[[d.min, d.max, d.width, d.hidden] for d in ws.column_dimensions.values()],
            rules=[[str(cf.sqref), rule.formula] for cf in ws.conditional_formatting
                   for rule in cf.rules])
    return dict(sheets=sheets, names=sorted(book.defined_names))


def check_prices(data, edits, missing):
    book = openpyxl.load_workbook(BytesIO(data))
    for sheet, cell, amount, locator, source in edits:
        ws = book[sheet]
        assert ws[cell].value == amount, (sheet, cell, ws[cell].value, amount)
        assert ws[locator].value == source, (sheet, locator, ws[locator].value, source)
    for sheet, cell in missing:
        assert book[sheet][cell].value is None, (sheet, cell)


def check_clean(data):
    book = openpyxl.load_workbook(BytesIO(data))
    ws = book["设备表"]
    assert not {"_QuoteIntelDraft", "_QuoteIntelSource"}.intersection(book.defined_names)
    assert not ws.conditional_formatting and ws.max_column == 8
    assert ws["F3"].value == 50123 and ws["F4"].value == 8888 and ws["F5"].value is None
    assert ws["F6"].value == 200 and ws["F7"].value is None
    assert ws["F3"].number_format == "#,##0.00" and ws["F3"].font.bold
    assert ws["F3"].fill.fgColor.rgb == "FFFFCC00"
    assert ws["G3"].value == "=D3*F3" and str(ws.merged_cells) == "A1:H1"
    assert not ws.column_dimensions["F"].hidden
    assert ws.freeze_panes == "A3" and book["附件"]["A1"].value == "保留原内容"
    assert all(c.value != "修改单价" for row in ws for c in row)
