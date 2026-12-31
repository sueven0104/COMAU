"""报价建议草稿导出：原清单行 + 建议价 + 档位 + 依据 + 溯源 + 人工确认标记。"""
import logging
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill

from ..relpath import resolve_relative, to_relative
from ..pricing import price_scope

log = logging.getLogger(__name__)

COLUMNS = ["行号", "产品", "规格", "品牌", "数量", "建议价", "价格区间",
           "匹配档位", "参考依据", "差异说明", "溯源", "需人工确认", "币种", "价格口径"]

NEED_CONFIRM = {"弱匹配", "无匹配"}
TRACE_COL = 11  # "溯源"列（K）

def source_trace(conn, ids, data_root):
    traces = []
    link = None
    if ids:
        marks = ",".join("?" for _ in ids)
        records = conn.execute(
            f"""SELECT sf.path, qi.source_location FROM quote_items qi
                JOIN source_files sf ON sf.id=qi.source_file_id
                WHERE qi.id IN ({marks}) ORDER BY qi.id""", ids)
        for record in records:
            rel = to_relative(record["path"])
            traces.append(f"{rel} {record['source_location'] or ''}".strip())
            if data_root and len(ids) == 1:
                try:
                    link = resolve_relative(rel, data_root)
                except ValueError:
                    pass
    return traces, link

def export_draft(conn, lines, matches, out_path, data_root=None):
    """data_root：当前机器的 raw_data 根；给出时溯源单元格附本地超链接（点击打开源文件）。"""
    if not hasattr(out_path, "write"):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "报价建议草稿"
    ws.append(COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="EFEFF2")
    for ln, m in zip(lines, matches):
        # 汇总价每个币种单独一行，关联所有实际参与该组计算的原始记录。
        for group in m.currency_prices or [None]:
            ids = group.item_ids if group else m.quote_item_ids
            price = group.suggested_price if group else m.suggested_price
            interval = group.price_range if group else m.price_range
            currency = group.currency if group else m.currency
            traces, link = source_trace(conn, ids, data_root)
            ws.append([
                f"{ln.sheet}!{ln.row_index}" if hasattr(ln, "sheet") else ln.row_index,
                ln.product, ln.spec, ln.brand, ln.qty, price,
                f"{interval[0]:g}~{interval[1]:g}" if interval else None,
                m.tier, m.basis, m.explanation, "\n".join(traces),
                "是" if hasattr(ln, "sheet") or m.tier in NEED_CONFIRM or len(m.currency_prices) > 1
                or price is None or "复核" in m.confidence_label else "",
                currency, f"未税 / {ln.unit or '单位未知'}" if hasattr(ln, "price_cell") else price_scope(group or m)])
            if link is not None and link.is_file():
                cell = ws.cell(row=ws.max_row, column=TRACE_COL)
                cell.hyperlink = link.as_uri()
                cell.font = Font(color="0563C1", underline="single")
    for col, width in zip("ABCDEFGHIJKLMN", [6, 22, 28, 12, 8, 12, 22, 10, 40, 36, 42, 10, 13, 22]):
        ws.column_dimensions[col].width = width
    if lines and hasattr(lines[0], "sheet"):
        ws.column_dimensions["A"].width = 22
        ws.column_dimensions["B"].width = 45
    wb.save(out_path)
    n_confirm = sum(1 for m in matches if m.tier in NEED_CONFIRM)
    log.info("草稿导出 %s：共 %d 行，其中需人工确认 %d 行", out_path, len(lines), n_confirm)
    return out_path
