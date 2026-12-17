"""本地路演数据生成器的源文件输出。仅从合成记录创建，不读取工作区样表。"""
from datetime import date
import struct

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def sheet(path, title, columns, rows, money=()):
    """保持原系统所需的首行表头、工作表名称和数值类型。"""
    book = Workbook()
    book.properties.creator = "QuoteIntel Demo"
    ws = book.active
    ws.title = title
    ws.freeze_panes = "B2"
    ws.append(list(columns))
    for pos, width in enumerate(columns.values(), 1):
        ws.column_dimensions[get_column_letter(pos)].width = width
    font = Font(name="Helvetica Neue", size=10, color="183352")
    heading = Font(name="Helvetica Neue", size=10, color="143961", bold=True)
    band = PatternFill("solid", fgColor="DFECFF")
    center = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 25
    for cell in ws[1]:
        cell.font, cell.fill, cell.alignment = heading, band, center
    for idx, row in enumerate(rows, 2):
        ws.append(row)
        ws.row_dimensions[idx].height = 17
        for col, name in enumerate(columns, 1):
            cell = ws.cell(idx, col)
            cell.font = font
            if name in money:
                cell.number_format = "#,##0.00"
            elif isinstance(cell.value, date):
                cell.number_format = "yyyy-mm-dd"
    ws.auto_filter.ref = ws.dimensions
    book.save(path)
    book.close()


def message(path, subject, sender, stamp, body):
    # Minimal Outlook Unicode message, using the existing extract-msg OLE writer.
    from extract_msg.ole_writer import OleWriter
    out = OleWriter()
    props = bytearray(32)
    props.extend(struct.pack("<IIII", 0x340D0003, 6, 0x40000, 0))
    ticks = ((stamp - date(1601, 1, 1)).days * 86400 + 28800) * 10_000_000
    props.extend(struct.pack("<IIQ", 0x00390040, 6, ticks))
    for tag, text in (("001A", "IPM.Note"), ("0037", subject), ("0C1A", "Demo Sales"),
                      ("0C1F", sender), ("0C1E", "SMTP"), ("1000", body)):
        binary = text.encode("utf-16-le")
        name = tag + "001F"
        out.addEntry("__substg1.0_" + name, binary)
        props.extend(struct.pack("<IIII", int(name, 16), 6, len(binary) + 2, 0))
    out.addEntry("__properties_version1.0", bytes(props))
    out.write(str(path))


def print_quote(path, subject, lines):
    import pymupdf
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=660, height=430)
        page.draw_rect((0, 0, 660, 84), fill=(0.07, 0.16, 0.32))
        page.insert_text((32, 33), "QUOTE INTEL    /    DEMO", fontsize=12, color=(0.7, 0.85, 1))
        page.insert_text((32, 65), subject, fontsize=18, fontname="china-s", color=(1, 1, 1))
        for idx, line in enumerate(lines):
            page.insert_text((32, 125 + 34 * idx), line, fontname="china-s", fontsize=14,
                             color=(0.1, 0.19, 0.3))
        if path.suffix == ".pdf":
            pdf.save(path)
        else:
            page.get_pixmap(dpi=144).save(path)
