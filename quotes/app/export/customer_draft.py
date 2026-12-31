"""正式版核价草稿与草稿回填：
1. 草稿保留原工作簿格式，自动隐藏空白单价列与冗余尾列，右侧追加：
   建议单价（7档置信度绿色 + 整数格式）、修改单价（复制建议单价，改动自动标黄）、
   币种、价格区间（取整）、来源文件及位置、匹配档位、参考依据、差异说明、需人工确认。
2. 人工在 Excel 修改「修改单价」列后，上传草稿即可干净回填正式原表：
   无颜色、无备注、无草稿列，完全还原客户原表结构，如同手工填写。
"""
from collections import defaultdict
from contextlib import closing
import hashlib
from io import BytesIO
import json
import math
import re
from xml.dom import minidom
from zipfile import ZipFile

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries

from ..matching import equipment, tesla
from ..matching.matcher import MatchResult
from ..pricing import price_scope
from .draft import NEED_CONFIRM, source_trace

DRAFT_META_NAME = "_QuoteIntelDraft"
SOURCE_META_NAME = "_QuoteIntelSource"
YELLOW_RGB = "FFFFF066"
HEADER_FILL_RGB = "FFEFEFF2"
DARK_GREEN_LEVELS = {"强匹配", "多条参考", "单条参考"}

# ECMA-376 CT_Worksheet 中位于 conditionalFormatting 之后的元素顺序
AFTER_CF_TAGS = (
    "dataValidations", "hyperlinks", "printOptions", "pageMargins", "pageSetup",
    "headerFooter", "rowBreaks", "colBreaks", "customProperties", "cellWatches",
    "ignoredErrors", "smartTags", "drawing", "drawingHF", "picture", "oleObjects",
    "controls", "webPublishItems", "tableParts", "extLst",
)
# ECMA-376 CT_Stylesheet 中位于 dxfs 之后的元素顺序
AFTER_DXFS_TAGS = ("tableStyles", "colors", "extLst")


def _layout_digest(raw, *, starts=None, lines=()):
    """按工作表、行列位置核对原始内容。仅忽略新增草稿列及无内容的格式单元格。"""
    original_rows = {(line.sheet, line.row_index) for line in lines}
    seen = {}
    digest = hashlib.sha256()

    def record(value):
        digest.update(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
        digest.update(b"\n")

    with closing(openpyxl.load_workbook(BytesIO(raw), read_only=True)) as book:
        for ws in book.worksheets:
            record([ws.title, ws.sheet_state])
            start = (starts or {}).get(ws._worksheet_path.lstrip("/"))
            for n, row in enumerate(ws.iter_rows(max_col=start - 1 if start else None), 1):
                values = []
                for col, cell in enumerate(row, 1):
                    v = cell.value
                    if v is None or v == "":
                        continue
                    # Excel 重存后数值 2.0 可能变为 2，公式则核对表达式，忽略缓存。
                    if type(v) in (float, int):
                        v = format(v, ".15g")
                    values.append((col, cell.data_type, str(getattr(v, "text", v))))
                if values:
                    record([n, values])
                if (ws.title, n) in original_rows:
                    # 以序号、工位、设备名、规格、数量等全部原始静态列区分重复设备。
                    key = ws.title, tuple(v for v in values if v[1] != "f")
                    if key in seen:
                        raise ValueError(f"{ws.title} 第 {seen[key]}、{n} 行无法唯一识别，请给原表增加序号后重新匹配")
                    seen[key] = n
    return digest.hexdigest()


def _suggestion_digest(prices):
    """识别仅重排了右侧报价列的草稿。允许增删、修改「修改单价」。"""
    values = sorted((sheet, row, _parse_number(price, f"{sheet} 第 {row} 行建议单价"))
                    for sheet, row, price in prices if price is not None)
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def customer_draft(source, conn, lines, matches, data_root):
    sheets = defaultdict(list)
    for line, match in zip(lines, matches, strict=True):
        sheets[line.source_part.lstrip("/")].append((line, match))
    output = BytesIO()
    with ZipFile(BytesIO(source)) as original:
        styles_raw = original.read("xl/styles.xml")
        styles_new, style_ids = _add_draft_styles(styles_raw)
        sheet_meta = {}
        part_to_sheet_idx = _map_parts_to_sheet_index(original)
        updated_parts = {}
        for item in original.infolist():
            if item.filename in sheets:
                pairs = sheets.pop(item.filename)
                first = pairs[0][0]
                header = first.source_header
                hide_cols = getattr(first, "source_hide_cols", ()) or ()
                keep_max = getattr(first, "source_keep_max", 0) or 0
                columns, values, cell_styles, edit_pairs = _columns(conn, pairs, data_root, style_ids)
                raw, info = _append(
                    original.read(item), header, columns, values, cell_styles,
                    hide_cols, keep_max, style_ids, edit_pairs,
                )
                updated_parts[item.filename] = raw
                sheet_idx = part_to_sheet_idx.get(item.filename)
                if sheet_idx is not None:
                    sheet_meta[sheet_idx] = info
        if sheets:
            raise ValueError("找不到原工作表，请重新上传清单")

        binding = None
        if lines and isinstance(lines[0], equipment.Equipment):
            suggestions = _suggestion_digest(
                (ln.sheet, ln.row_index, _round_int(m.suggested_price)) for ln, m in zip(lines, matches, strict=True))
            binding = ":".join((hashlib.sha256(source).hexdigest(), _layout_digest(source), suggestions))
        wb_raw = _update_workbook_for_draft(original.read("xl/workbook.xml"), sheet_meta, binding)
        with ZipFile(output, "w") as result:
            for item in original.infolist():
                if item.filename in updated_parts:
                    raw = updated_parts[item.filename]
                elif item.filename == "xl/styles.xml":
                    raw = styles_new
                elif item.filename == "xl/workbook.xml":
                    raw = wb_raw
                else:
                    raw = original.read(item)
                result.writestr(item, raw)
    return output.getvalue()


def _confidence(line, match, price, ids):
    if price.suggested_price is None:
        return "弱匹配" if match.tier == "弱匹配" else "无匹配"
    if match.tier == "弱匹配":
        return "弱匹配"
    if match.tier == "精确匹配":
        return "强匹配"
    if getattr(match, "budget_label", ""):
        return tesla.grade(line, match)
    sample_count = getattr(match, "sample_count", 0) or len(ids or [])
    return "多条参考" if sample_count > 1 else "单条参考"


def _round_int(value):
    return None if value is None else int(round(value))


def _format_interval(interval):
    if not interval:
        return None
    return f"{round(interval[0]):,}~{round(interval[1]):,}"


def _columns(conn, pairs, data_root, style_ids):
    count = max(1, max(len(m.currency_prices) for _, m in pairs))
    columns = []
    edit_pairs = []  # (suggested_offset, modified_offset) 0-based within appended columns
    for i in range(count):
        suffix = f" {i+1}" if count > 1 else ""
        base = len(columns)
        edit_pairs.append((base, base + 1))
        columns.extend((name + suffix, width) for name, width in (
            ("建议单价", 15), ("修改单价", 15), ("币种", 10), ("价格区间", 24), ("来源文件及位置", 54)))
    columns.extend([("匹配档位", 14), ("参考依据", 42), ("差异说明", 50), ("需人工确认", 14)])
    with_scope = not isinstance(pairs[0][0], equipment.Equipment)
    if with_scope:
        columns.extend(("价格口径" + (f" {i+1}" if count > 1 else ""), 22) for i in range(count))
    values = {}
    cell_styles = {}
    for line, match in pairs:
        row = [None] * (5 * count)
        styles_row = {}
        for i, group in enumerate(match.currency_prices or [None]):
            ids = group.item_ids if group else match.quote_item_ids
            traces, _ = source_trace(conn, ids, data_root)
            price = group or match
            suggested = _round_int(price.suggested_price)
            level = _confidence(line, match, price, ids)
            offset = 5 * i
            row[offset:offset + 5] = [
                suggested,
                suggested,
                price.currency or getattr(line, "currency", None),
                _format_interval(price.price_range),
                "\n".join(traces),
            ]
            if suggested is not None:
                styles_row[offset] = style_ids["greens"][level]
            styles_row[offset + 1] = style_ids["edit"]
        confirm = (hasattr(line, "sheet") or match.tier in NEED_CONFIRM or len(match.currency_prices) > 1
                   or match.suggested_price is None or "复核" in match.confidence_label)
        note = "；".join(filter(None, (match.explanation, match.confidence_label)))
        row.extend([match.tier, match.basis, note, "是" if confirm else None])
        if with_scope:
            row.extend(price_scope(g) for g in (match.currency_prices or [match]))
        values[line.row_index] = row
        cell_styles[line.row_index] = styles_row
    return columns, values, cell_styles, edit_pairs


def _add_draft_styles(raw):
    with minidom.parseString(raw) as doc:
        root = doc.documentElement
        ns = root.namespaceURI
        prefix = root.prefix + ":" if root.prefix else ""

        def make(tag, **attrs):
            el = doc.createElementNS(ns, prefix + tag)
            for key, value in attrs.items():
                el.setAttribute(key, str(value))
            return el

        def direct(tag):
            return next((n for n in root.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == tag), None)

        def append_item(container, child_tag, element):
            existing = [n for n in container.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == child_tag]
            index = len(existing)
            container.appendChild(element)
            container.setAttribute("count", str(index + 1))
            return str(index)

        fonts = direct("fonts")
        fills = direct("fills")
        cell_xfs = direct("cellXfs")

        base_font = next(n for n in fonts.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "font")
        base_xf = next(n for n in cell_xfs.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "xf")

        def make_font(rgb=None, bold=False):
            font = base_font.cloneNode(True)
            if bold and not any(n.nodeType == n.ELEMENT_NODE and n.localName == "b" for n in font.childNodes):
                font.insertBefore(make("b"), font.firstChild)
            if rgb:
                color = next((n for n in font.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "color"), None)
                if color is None:
                    color = font.appendChild(make("color"))
                for attr in list(color.attributes.keys()):
                    color.removeAttribute(attr)
                color.setAttribute("rgb", rgb)
            return append_item(fonts, "font", font)

        def make_fill(rgb):
            fill = make("fill")
            pat = fill.appendChild(make("patternFill", patternType="solid"))
            pat.appendChild(make("fgColor", rgb=rgb))
            return append_item(fills, "fill", fill)

        def make_xf(*, font_id=None, fill_id=None, num_fmt_id=None):
            xf = base_xf.cloneNode(True)
            if font_id is not None:
                xf.setAttribute("fontId", font_id)
                xf.setAttribute("applyFont", "1")
            if fill_id is not None:
                xf.setAttribute("fillId", fill_id)
                xf.setAttribute("applyFill", "1")
            if num_fmt_id is not None:
                xf.setAttribute("numFmtId", str(num_fmt_id))
                xf.setAttribute("applyNumberFormat", "1")
            return append_item(cell_xfs, "xf", xf)

        white_font = make_font("FFFFFFFF")
        dark_font = make_font("FF0B311F")
        bold_font = make_font(bold=True)
        header_fill = make_fill(HEADER_FILL_RGB)

        green_styles = {}
        for level, rgb in tesla.GREENS.items():
            fill_id = make_fill(rgb)
            font_id = white_font if level in DARK_GREEN_LEVELS else dark_font
            green_styles[level] = make_xf(font_id=font_id, fill_id=fill_id, num_fmt_id=3)

        edit_style = make_xf(fill_id="0", num_fmt_id=3)
        header_style = make_xf(font_id=bold_font, fill_id=header_fill)

        dxfs = direct("dxfs")
        if dxfs is None:
            dxfs = make("dxfs", count="0")
            anchor = next((n for n in root.childNodes
                           if n.nodeType == n.ELEMENT_NODE and n.localName in AFTER_DXFS_TAGS), None)
            root.insertBefore(dxfs, anchor)
        dxf = make("dxf")
        pat = dxf.appendChild(make("fill")).appendChild(make("patternFill", patternType="solid"))
        pat.appendChild(make("fgColor", rgb=YELLOW_RGB))
        pat.appendChild(make("bgColor", rgb=YELLOW_RGB))
        yellow_dxf_id = append_item(dxfs, "dxf", dxf)

        return doc.toxml(encoding="utf-8"), {
            "greens": green_styles,
            "edit": edit_style,
            "header": header_style,
            "yellow_dxf": yellow_dxf_id,
        }


def _compress_ranges(nums):
    if not nums:
        return ""
    ordered = sorted(set(nums))
    parts = []
    start = end = ordered[0]
    for n in ordered[1:]:
        if n == end + 1:
            end = n
        else:
            parts.append(f"{start}-{end}" if start != end else str(start))
            start = end = n
    parts.append(f"{start}-{end}" if start != end else str(start))
    return ",".join(parts)


def _expand_ranges(text):
    out = set()
    if not text:
        return out
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out


def _contiguous_runs(nums):
    if not nums:
        return []
    ordered = sorted(set(nums))
    runs = []
    start = end = ordered[0]
    for n in ordered[1:]:
        if n == end + 1:
            end = n
        else:
            runs.append((start, end))
            start = end = n
    runs.append((start, end))
    return runs


def _apply_col_hidden(cols, doc, ns, make, hide_set, right):
    """在 1..right 范围内隐藏 hide_set 中的列，并返回原本未隐藏的新增隐藏列集合。"""
    if not hide_set:
        return set()
    originally_hidden = set()
    covered = set()
    for col in list(cols.getElementsByTagNameNS(ns, "col")):
        start, end = int(col.getAttribute("min")), int(col.getAttribute("max"))
        was_hidden = col.getAttribute("hidden") in ("1", "true")
        overlap_start = max(start, 1)
        overlap_end = min(end, right)
        if overlap_start <= overlap_end:
            for c in range(overlap_start, overlap_end + 1):
                if c in hide_set:
                    covered.add(c)
                    if was_hidden:
                        originally_hidden.add(c)
        if was_hidden:
            continue
        hits = sorted(c for c in hide_set if start <= c <= end)
        if not hits:
            continue
        # 将 col 切分为不隐藏与隐藏子段，保留原有列宽与样式
        segments = []
        cursor = start
        for h_start, h_end in _contiguous_runs(hits):
            if cursor < h_start:
                segments.append((cursor, h_start - 1, False))
            segments.append((h_start, h_end, True))
            cursor = h_end + 1
        if cursor <= end:
            segments.append((cursor, end, False))
        for seg_start, seg_end, seg_hide in segments:
            piece = col.cloneNode(True)
            piece.setAttribute("min", str(seg_start))
            piece.setAttribute("max", str(seg_end))
            if seg_hide:
                piece.setAttribute("hidden", "1")
            cols.insertBefore(piece, col)
        cols.removeChild(col)

    # 未被任何已有 <col> 覆盖的待隐藏列，按 min 顺序插入
    uncovered = hide_set - covered
    for h_start, h_end in _contiguous_runs(uncovered):
        anchor = next(
            (c for c in cols.getElementsByTagNameNS(ns, "col") if int(c.getAttribute("min")) > h_start),
            None,
        )
        cols.insertBefore(make("col", min=h_start, max=h_end, width=9, hidden=1), anchor)
    return hide_set - originally_hidden


def _append(raw, header, columns, values, cell_styles, hide_cols, keep_max, style_ids, edit_pairs):
    with minidom.parseString(raw) as doc:
        root = doc.documentElement
        ns = root.namespaceURI
        prefix = root.prefix + ":" if root.prefix else ""

        def elements(tag):
            return root.getElementsByTagNameNS(ns, tag)

        def make(tag, **attrs):
            element = doc.createElementNS(ns, prefix + tag)
            for key, value in attrs.items():
                element.setAttribute(key, str(value))
            return element

        rows = {int(r.getAttribute("r")): r for r in elements("row")}
        right = max((range_boundaries(c.getAttribute("r"))[2]
                     for c in elements("c") if c.hasAttribute("r")), default=0)
        for tag in ("dimension", "mergeCell"):
            for area in elements(tag):
                right = max(right, range_boundaries(area.getAttribute("ref"))[2])
        last = right + len(columns)
        if last > 16384:
            raise ValueError("原工作表右侧没有足够的空列，请先清理末尾未使用的列")
        for dim in elements("dimension"):
            left, top, _, bottom = range_boundaries(dim.getAttribute("ref"))
            dim.setAttribute("ref", f"{get_column_letter(left)}{top}:{get_column_letter(last)}{max(bottom, max(values))}")

        # 若原表处于分页预览模式，切换为普通视图，避免新增列落入灰色不可见区域
        was_page_break = False
        for sv in elements("sheetView"):
            if sv.getAttribute("view") == "pageBreakPreview":
                sv.removeAttribute("view")
                was_page_break = True

        # 隐藏空白单价列与多余尾列；拆分新增列区间并保留两侧原有列属性
        if elements("cols"):
            cols = elements("cols")[0]
        else:
            cols = root.insertBefore(make("cols"), elements("sheetData")[0])

        explicit_hide = {c for c in hide_cols if 1 <= c <= right}
        trailing_hide = set(range(keep_max + 1, right + 1)) if keep_max and keep_max < right else set()
        hide_set = explicit_hide | trailing_hide
        newly_hidden = _apply_col_hidden(cols, doc, ns, make, hide_set, right)

        after = None
        for col in list(cols.getElementsByTagNameNS(ns, "col")):
            start, end = int(col.getAttribute("min")), int(col.getAttribute("max"))
            if end <= right:
                continue
            if start <= right:
                before = col.cloneNode(True)
                before.setAttribute("max", str(right))
                cols.insertBefore(before, col)
            if end <= last:
                cols.removeChild(col)
            else:
                col.setAttribute("min", str(max(start, last + 1)))
                after = col
                break
        for j, (_, width) in enumerate(columns, right + 1):
            cols.insertBefore(make("col", min=j, max=j, width=width, customWidth=1), after)

        data_rows = sorted(values)
        values[header] = [name for name, _ in columns]
        cell_styles[header] = {idx: style_ids["header"] for idx in range(len(columns))}

        for index, data in values.items():
            row = rows[index]
            if row.hasAttribute("spans"):
                row.removeAttribute("spans")
            ext = next(iter(row.getElementsByTagNameNS(ns, "extLst")), None)
            row_styles = cell_styles.get(index, {})
            for offset, value in enumerate(data):
                j = right + 1 + offset
                style = row_styles.get(offset)
                if (value is None or value == "") and style is None:
                    continue
                attrs = {"r": f"{get_column_letter(j)}{index}"}
                if style is not None:
                    attrs["s"] = style
                if value is not None and value != "":
                    text = isinstance(value, str)
                    attrs["t"] = "inlineStr" if text else "n"
                    cell = make("c", **attrs)
                    row.insertBefore(cell, ext)
                    node = cell.appendChild(make("is")).appendChild(make("t")) if text else cell.appendChild(make("v"))
                    node.appendChild(doc.createTextNode(str(value)[:32767]))
                else:
                    cell = make("c", **attrs)
                    row.insertBefore(cell, ext)

        # 为「修改单价」列添加原生条件格式：与「建议单价」不同即自动标黄
        if data_rows and edit_pairs:
            max_prio = max(
                (int(r.getAttribute("priority")) for r in elements("cfRule") if r.hasAttribute("priority")),
                default=0,
            )
            cf_anchor = next(
                (n for n in root.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName in AFTER_CF_TAGS),
                None,
            )
            runs = _contiguous_runs(data_rows)
            for sug_off, mod_off in edit_pairs:
                sug_col = get_column_letter(right + 1 + sug_off)
                mod_col = get_column_letter(right + 1 + mod_off)
                for r_start, r_end in runs:
                    max_prio += 1
                    sqref = f"{mod_col}{r_start}:{mod_col}{r_end}" if r_start != r_end else f"{mod_col}{r_start}"
                    cf = make("conditionalFormatting", sqref=sqref)
                    rule = cf.appendChild(make(
                        "cfRule", type="expression", dxfId=style_ids["yellow_dxf"], priority=max_prio,
                    ))
                    formula = rule.appendChild(make("formula"))
                    formula.appendChild(doc.createTextNode(f"${mod_col}{r_start}<>${sug_col}{r_start}"))
                    root.insertBefore(cf, cf_anchor)

        return doc.toxml(encoding="utf-8"), {
            "draft_start": right + 1,
            "last_col": last,
            "newly_hidden": newly_hidden,
            "page_break": was_page_break,
        }


def _map_parts_to_sheet_index(zf):
    """返回 {xl/worksheets/sheetN.xml: 0-based sheet index}。"""
    rels = {}
    with minidom.parseString(zf.read("xl/_rels/workbook.xml.rels")) as rdoc:
        for rel in rdoc.getElementsByTagName("Relationship"):
            target = rel.getAttribute("Target").lstrip("/")
            if not target.startswith("xl/"):
                target = "xl/" + target
            rels[rel.getAttribute("Id")] = target
    mapping = {}
    with minidom.parseString(zf.read("xl/workbook.xml")) as wdoc:
        for idx, sh in enumerate(wdoc.getElementsByTagName("sheet")):
            rid = sh.getAttribute("r:id")
            if rid in rels:
                mapping[rels[rid]] = idx
    return mapping


def _expand_print_area(formula, new_last_col):
    """将形如 'Sheet'!$A$1:$O$53 的打印区域右边界扩展到 new_last_col。"""
    pattern = re.compile(r"(\$?)([A-Z]+)(\$?\d+):(\$?)([A-Z]+)(\$?\d+)")

    def repl(match):
        d1, c1, r1, d2, c2, r2 = match.groups()
        if column_index_from_string(c2) < new_last_col:
            c2 = get_column_letter(new_last_col)
        return f"{d1}{c1}{r1}:{d2}{c2}{r2}"

    return pattern.sub(repl, formula)


def _update_workbook_for_draft(raw, sheet_meta, binding=None):
    if not sheet_meta:
        return raw
    with minidom.parseString(raw) as doc:
        root = doc.documentElement
        ns = root.namespaceURI
        prefix = root.prefix + ":" if root.prefix else ""

        def make(tag, **attrs):
            el = doc.createElementNS(ns, prefix + tag)
            for key, value in attrs.items():
                el.setAttribute(key, str(value))
            return el

        dnames_el = next((n for n in root.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "definedNames"), None)
        orig_prints = {}
        if dnames_el is not None:
            for dn in list(dnames_el.getElementsByTagNameNS(ns, "definedName")):
                if dn.getAttribute("name") in (DRAFT_META_NAME, SOURCE_META_NAME):
                    dnames_el.removeChild(dn)
                    continue
                if dn.getAttribute("name") == "_xlnm.Print_Area" and dn.hasAttribute("localSheetId"):
                    sidx = int(dn.getAttribute("localSheetId"))
                    if sidx in sheet_meta and dn.firstChild and dn.firstChild.nodeValue:
                        orig = dn.firstChild.nodeValue
                        orig_prints[sidx] = orig
                        dn.firstChild.nodeValue = _expand_print_area(orig, sheet_meta[sidx]["last_col"])

        # 紧凑记录隐藏列与分页视图状态（供跨会话独立回填还原），限制在 Excel 255 字符内
        entries = []
        for sidx, info in sorted(sheet_meta.items()):
            hidden_str = _compress_ranges(info["newly_hidden"])
            pb = "1" if info["page_break"] else "0"
            entries.append(f"{sidx}:{info['draft_start']}:{pb}:{hidden_str}")
        token = ";".join(entries)
        for name, text in ((DRAFT_META_NAME, token), (SOURCE_META_NAME, binding)):
            if not text or len(text) > 240:
                continue
            if dnames_el is None:
                dnames_el = make("definedNames")
                anchor = next((n for n in root.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName in (
                    "calcPr", "oleSize", "customWorkbookViews", "pivotCaches", "smartTagPr",
                    "smartTagTypes", "webPublishing", "fileRecoveryPr", "webPublishObjects", "extLst")), None)
                root.insertBefore(dnames_el, anchor)
            meta_dn = make("definedName", name=name, hidden="1")
            meta_dn.appendChild(doc.createTextNode(f'"{text}"'))
            dnames_el.appendChild(meta_dn)
        return doc.toxml(encoding="utf-8")


def _parse_number(value, cell_label):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{cell_label} 的修改单价不是有效数字：{value!r}")
    if isinstance(value, (int, float)):
        num = float(value)
    else:
        text = str(value).strip().replace(",", "")
        if not text:
            return None
        try:
            num = float(text)
        except ValueError as exc:
            raise ValueError(f"{cell_label} 的修改单价不是有效数字：{value!r}") from exc
    if not math.isfinite(num) or num < 0:
        raise ValueError(f"{cell_label} 的修改单价必须是非负数字：{value!r}")
    return num


def read_draft_prices(draft_bytes):
    """读取用户编辑后的核价草稿中各工作表的「建议单价」与「修改单价」列原始值。"""
    sheet_prices = {}
    sheet_starts = {}
    sheet_mod_cols = {}
    with closing(openpyxl.load_workbook(BytesIO(draft_bytes), read_only=True, data_only=True)) as wb:
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            rows_iter = enumerate(ws.iter_rows(values_only=True), 1)
            header_row = sug_col = mod_col = None
            for r, row in rows_iter:
                if r > 30:
                    break
                headers = [str(v).strip() if v is not None else "" for v in row]
                for idx, text in enumerate(headers):
                    if text in ("修改单价", "修改单价 1"):
                        mod_col = idx
                        if idx > 0 and headers[idx - 1] in ("建议单价", "建议单价 1"):
                            sug_col = idx - 1
                        header_row = r
                        break
                if header_row is not None:
                    break
            if header_row is None or mod_col is None:
                continue
            mod_letter = get_column_letter(mod_col + 1)
            draft_start = (sug_col if sug_col is not None else mod_col) + 1
            sheet_starts[ws._worksheet_path.lstrip("/")] = draft_start
            sheet_mod_cols[ws.title] = mod_letter
            prices = {}
            for r, row in rows_iter:
                mod_raw = row[mod_col] if mod_col < len(row) else None
                sug_raw = row[sug_col] if sug_col is not None and sug_col < len(row) else None
                if mod_raw is not None or sug_raw is not None:
                    prices[r] = (sug_raw, mod_raw)
            sheet_prices[ws.title] = prices
    if not sheet_prices:
        raise ValueError("未在上传文件中找到「修改单价」列，请上传从本系统导出的核价草稿")
    return sheet_prices, sheet_starts, sheet_mod_cols


def _parse_draft_meta(zf):
    meta = {}
    with minidom.parseString(zf.read("xl/workbook.xml")) as doc:
        for dn in doc.getElementsByTagName("definedName"):
            if dn.getAttribute("name") == DRAFT_META_NAME and dn.firstChild and dn.firstChild.nodeValue:
                raw = dn.firstChild.nodeValue.strip().strip('"')
                for entry in raw.split(";"):
                    parts = entry.split(":")
                    if len(parts) >= 4:
                        meta[int(parts[0])] = {
                            "draft_start": int(parts[1]),
                            "page_break": parts[2] == "1",
                            "newly_hidden": _expand_ranges(parts[3]),
                        }
    return meta


def _source_binding(raw):
    with ZipFile(BytesIO(raw)) as zf, minidom.parseString(zf.read("xl/workbook.xml")) as doc:
        for dn in doc.getElementsByTagNameNS("*", "definedName"):
            if dn.getAttribute("name") == SOURCE_META_NAME:
                value = dn.firstChild.nodeValue.strip().strip('"') if dn.firstChild else ""
                if not re.fullmatch(r"[0-9a-f]{64}(?::[0-9a-f]{64}){2}", value):
                    raise ValueError("草稿的原表标识异常，请重新下载草稿")
                return value.split(":")
    return None


def _strip_sheet_draft(raw, draft_start, newly_hidden, restore_page_break):
    with minidom.parseString(raw) as doc:
        root = doc.documentElement
        ns = root.namespaceURI
        prefix = root.prefix + ":" if root.prefix else ""

        def elements(tag):
            return root.getElementsByTagNameNS(ns, tag)

        # 1. 删除草稿追加的单元格
        for row in elements("row"):
            removed = False
            for cell in list(row.getElementsByTagNameNS(ns, "c")):
                ref = cell.getAttribute("r")
                if ref and range_boundaries(ref)[0] >= draft_start:
                    row.removeChild(cell)
                    removed = True
            if removed and row.hasAttribute("spans"):
                row.removeAttribute("spans")

        # 2. 删除草稿追加的条件格式
        for cf in list(elements("conditionalFormatting")):
            sqref = cf.getAttribute("sqref") or ""
            refs = sqref.split()
            if refs and all(range_boundaries(part)[0] >= draft_start for part in refs):
                cf.parentNode.removeChild(cf)

        # 3. 还原列隐藏状态并移除草稿列定义
        if elements("cols"):
            cols = elements("cols")[0]
            for col in list(cols.getElementsByTagNameNS(ns, "col")):
                start, end = int(col.getAttribute("min")), int(col.getAttribute("max"))
                if start >= draft_start:
                    cols.removeChild(col)
                    continue
                if end >= draft_start:
                    col.setAttribute("max", str(draft_start - 1))
                    end = draft_start - 1
                if newly_hidden and col.getAttribute("hidden") in ("1", "true"):
                    hits = sorted(c for c in newly_hidden if start <= c <= end)
                    if not hits:
                        continue
                    segments = []
                    cursor = start
                    for h_start, h_end in _contiguous_runs(hits):
                        if cursor < h_start:
                            segments.append((cursor, h_start - 1, True))
                        segments.append((h_start, h_end, False))
                        cursor = h_end + 1
                    if cursor <= end:
                        segments.append((cursor, end, True))
                    for seg_start, seg_end, keep_hidden in segments:
                        piece = col.cloneNode(True)
                        piece.setAttribute("min", str(seg_start))
                        piece.setAttribute("max", str(seg_end))
                        if not keep_hidden and piece.hasAttribute("hidden"):
                            piece.removeAttribute("hidden")
                        cols.insertBefore(piece, col)
                    cols.removeChild(col)

        # 4. 收缩 dimension 到原表右边界
        for dim in elements("dimension"):
            left, top, right, bottom = range_boundaries(dim.getAttribute("ref"))
            if right >= draft_start:
                dim.setAttribute("ref", f"{get_column_letter(left)}{top}:{get_column_letter(draft_start - 1)}{bottom}")

        # 5. 还原分页预览视图
        if restore_page_break:
            for sv in elements("sheetView"):
                if not sv.hasAttribute("view"):
                    sv.setAttribute("view", "pageBreakPreview")

        return doc.toxml(encoding="utf-8")


def _strip_workbook_draft(raw, sheet_starts_by_idx):
    with minidom.parseString(raw) as doc:
        root = doc.documentElement
        ns = root.namespaceURI
        dnames_el = next((n for n in root.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "definedNames"), None)
        if dnames_el is not None:
            pattern = re.compile(r"(\$?)([A-Z]+)(\$?\d+):(\$?)([A-Z]+)(\$?\d+)")
            for dn in list(dnames_el.getElementsByTagNameNS(ns, "definedName")):
                if dn.getAttribute("name") in (DRAFT_META_NAME, SOURCE_META_NAME):
                    dnames_el.removeChild(dn)
                    continue
                if dn.getAttribute("name") == "_xlnm.Print_Area" and dn.hasAttribute("localSheetId"):
                    sidx = int(dn.getAttribute("localSheetId"))
                    if sidx in sheet_starts_by_idx and dn.firstChild and dn.firstChild.nodeValue:
                        limit = sheet_starts_by_idx[sidx] - 1
                        def shrink(m):
                            d1, c1, r1, d2, c2, r2 = m.groups()
                            if column_index_from_string(c2) > limit:
                                c2 = get_column_letter(limit)
                            return f"{d1}{c1}{r1}:{d2}{c2}{r2}"
                        dn.firstChild.nodeValue = pattern.sub(shrink, dn.firstChild.nodeValue)
            if not dnames_el.getElementsByTagNameNS(ns, "definedName"):
                dnames_el.parentNode.removeChild(dnames_el)
        return doc.toxml(encoding="utf-8")


def _strip_draft_from_workbook(draft_bytes, sheet_starts):
    """独立剥离草稿追加列、条件格式与隐藏改动，还原干净的原表。"""
    out = BytesIO()
    with ZipFile(BytesIO(draft_bytes)) as src:
        part_to_idx = _map_parts_to_sheet_index(src)
        meta = _parse_draft_meta(src)
        starts_by_idx = {}
        with ZipFile(out, "w") as dst:
            for item in src.infolist():
                raw = src.read(item)
                if item.filename in sheet_starts:
                    sidx = part_to_idx.get(item.filename)
                    info = meta.get(sidx, {})
                    draft_start = info.get("draft_start") or sheet_starts[item.filename]
                    if sidx is not None:
                        starts_by_idx[sidx] = draft_start
                    newly_hidden = info.get("newly_hidden")
                    if newly_hidden is None:
                        # 兜底：无元数据时取消隐藏原表内所有隐藏列中位于表头前的空白单价/尾列
                        newly_hidden = set(range(1, draft_start))
                    raw = _strip_sheet_draft(raw, draft_start, newly_hidden, info.get("page_break", False))
                elif item.filename == "xl/workbook.xml":
                    for part, start in sheet_starts.items():
                        sidx = part_to_idx.get(part)
                        if sidx is not None:
                            starts_by_idx[sidx] = meta.get(sidx, {}).get("draft_start") or start
                    raw = _strip_workbook_draft(raw, starts_by_idx)
                dst.writestr(item, raw)
    return out.getvalue()


def fill_from_draft(draft_bytes, *, original_source=None, lines=None):
    """读取改好的核价草稿「修改单价」列，回填为干净的正式客户原表。
    返回 (filled_bytes, stats, suffix)。
    """
    sheet_prices, sheet_starts, sheet_mod_cols = read_draft_prices(draft_bytes)
    binding = _source_binding(draft_bytes)
    if original_source is not None and lines is not None:
        if binding and hashlib.sha256(original_source).hexdigest() != binding[0]:
            raise ValueError("草稿与当前批次的原始工作簿不一致，请上传对应草稿")
        base_source = original_source
        target_lines = lines
        missing_sheets = {ln.sheet for ln in target_lines} - set(sheet_prices)
        if missing_sheets:
            raise ValueError(f"上传的草稿缺少当前批次的工作表：{', '.join(sorted(missing_sheets))}，请确认上传的是对应草稿")
    else:
        base_source = _strip_draft_from_workbook(draft_bytes, sheet_starts)
        target_lines = equipment.parse(base_source)
        if not target_lines:
            raise ValueError("该草稿不是可回填的设备表（未识别到待填单价列）")

    # 新草稿按导出时的原始内容复核。旧版同批草稿没有绑定信息，逐表比对当前原表。
    expected = binding[1] if binding else _layout_digest(base_source)
    if _layout_digest(draft_bytes, starts=sheet_starts, lines=target_lines) != expected:
        raise ValueError("草稿原表内容、列位置或行顺序已改变，请在对应草稿中仅编辑修改单价列")
    if binding and binding[2] != _suggestion_digest(
            (sheet, n, sug) for sheet, prices in sheet_prices.items() for n, (sug, _) in prices.items()):
        raise ValueError("建议单价或报价行顺序已改变，请在对应草稿中仅编辑修改单价列")
    valid = {(ln.sheet, ln.row_index) for ln in target_lines}
    if any((sheet, row) not in valid for sheet, prices in sheet_prices.items() for row in prices):
        raise ValueError("草稿含有不属于原表待回填设备的单价，请核对行号")

    stats = {"total": len(target_lines), "filled": 0, "modified": 0, "added": 0, "cleared": 0}
    updated_matches = []
    for line in target_lines:
        sug_raw, mod_raw = sheet_prices.get(line.sheet, {}).get(line.row_index, (None, None))
        mod_letter = sheet_mod_cols.get(line.sheet, "?")
        mod_val = _parse_number(mod_raw, f"{line.sheet}!{mod_letter}{line.row_index}")
        sug_val = None
        if sug_raw is not None and not isinstance(sug_raw, bool):
            try:
                v = float(str(sug_raw).strip().replace(",", ""))
                if math.isfinite(v):
                    sug_val = v
            except ValueError:
                pass
        if mod_val is not None:
            stats["filled"] += 1
            if sug_val is None:
                stats["added"] += 1
            elif round(mod_val) != round(sug_val):
                stats["modified"] += 1
        elif sug_val is not None:
            stats["cleared"] += 1
        updated_matches.append(MatchResult(line.row_index, "人工确认", suggested_price=mod_val))

    filled_bytes = equipment.fill(base_source, target_lines, updated_matches)
    return filled_bytes, stats, equipment.extension(base_source)
