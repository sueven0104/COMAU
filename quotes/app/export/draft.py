"""报价建议草稿和各价格口径的来源文件版本。"""
import logging
from pathlib import Path

import openpyxl
from openpyxl.styles import Font, PatternFill

from ..ingestion.scanner import file_hash
from ..matching.matcher import review_reasons
from ..pricing import tax_label
from ..relpath import resolve_relative, to_relative

log = logging.getLogger(__name__)

COLUMNS = ["行号", "产品", "规格", "品牌", "数量", "建议价", "价格区间",
           "匹配档位", "参考依据", "差异说明", "溯源", "需人工确认", "币种",
           "计价单位", "税口径", "金额模式", "原始数量", "待核对原因"]


def export_draft(conn, lines, matches, out_path, data_root=None, masked=None):
    if not hasattr(out_path, "write"):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "报价建议草稿"
    sources = wb.create_sheet("溯源明细")
    ws.append(COLUMNS)
    sources.append(["草稿行", "清单行", "来源文件", "位置", "来源版本 SHA-256"])
    for sheet in (ws, sources):
        sheet.freeze_panes = "A2"
        for c in sheet[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="EFEFF2")
    local_hashes = {}
    mode = None if masked is None else ("演示金额" if masked else "原始金额")
    for ln, m in zip(lines, matches):
        reasons = review_reasons(ln, m)
        for group in m.currency_prices or [m]:
            ids = group.item_ids if group is not m else m.quote_item_ids
            records = _sources(conn, m, ids)
            first = sources.max_row + 1
            trace = None
            for path, location, version in records:
                rel = to_relative(path)
                trace = f"{rel} {location or ''}".strip()
                sources.append([ws.max_row + 1, ln.row_index, rel, location, version])
                if data_root:
                    try:
                        local = resolve_relative(rel, data_root)
                        if local not in local_hashes:
                            local_hashes[local] = file_hash(local) if local.is_file() else None
                        if local_hashes[local] and local_hashes[local] == version:
                            cell = sources.cell(row=sources.max_row, column=3)
                            cell.hyperlink = local.as_uri()
                            cell.font = Font(color="0563C1", underline="single")
                    except (ValueError, OSError):
                        pass
            if len(records) > 1:
                trace = f"{len(records)} 条来源，见溯源明细第 {first}–{sources.max_row} 行"
            interval = group.price_range
            ws.append([
                ln.row_index, ln.product, ln.spec, ln.brand, ln.qty, group.suggested_price,
                "~".join(f"{v:.8f}".rstrip("0").rstrip(".") for v in interval) if interval else None,
                m.tier, group.basis, m.explanation, trace,
                "是" if reasons else "", group.currency,
                group.unit, tax_label(group.tax_included) if group.currency else None, mode,
                ln.qty_original, "、".join(reasons) or None])
    for sheet, widths in ((ws, [8, 22, 28, 12, 8, 12, 22, 10, 40, 36, 42, 14, 13, 12, 12, 12, 16, 34]),
                          (sources, [10, 10, 50, 28, 70])):
        for col, width in enumerate(widths, 1):
            sheet.column_dimensions[openpyxl.utils.get_column_letter(col)].width = width
        # 原始清单与溯源内容均作为普通文本保留。
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
    wb.save(out_path)
    log.info("草稿导出：%d 个清单行，%d 条溯源", len(lines), sources.max_row - 1)
    return out_path


def _sources(conn, match, ids):
    if match.sources is not None:
        return [match.sources[item_id] for item_id in ids if item_id in match.sources]
    if conn is None:
        return []
    records = []
    for item_id in ids:
        row = conn.execute(
            "SELECT sf.path, qi.source_location, sf.content_hash FROM quote_items qi "
            "JOIN source_files sf ON sf.id=qi.source_file_id WHERE qi.id=?", (item_id,)).fetchone()
        if row:
            records.append(tuple(row))
    return records
