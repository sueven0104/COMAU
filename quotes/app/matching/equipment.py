"""正式库设备表。只修改目标工作表 XML，保留 VBA、控件、公式和扩展验证。"""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
import re
from xml.dom import minidom
from zipfile import ZipFile

import openpyxl
from openpyxl.utils import get_column_letter, column_index_from_string, range_boundaries

from . import tesla
from .inquiry import InquiryLine
from .matcher import MatchResult
from .. import db
from ..pricing import (comparable, confidence, prefer_ba_deal, reference_price,
                       unit_compatible, unit_key)


@dataclass
class Equipment(InquiryLine):
    sheet: str = ""
    part: str = ""
    target: str = ""
    header: str = ""
    currency: str = "CNY"
    scale: int = 1
    tax: int = 0
    detail: str = ""
    code: str = ""
    general: str = ""
    style: int = 0


def norm(value):
    return "".join(str(value or "").lower().split())


def parse(data):
    lines = []
    with closing(openpyxl.load_workbook(BytesIO(data), read_only=True)) as book:
        for sheet in book:
            if sheet.sheet_state != "visible":
                continue
            rows = enumerate(sheet.values, 1)
            for n, row in rows:
                if n > 30:
                    break
                keys = list(map(norm, row))
                if n == 1:
                    title = " ".join(keys).replace("％", "%")
                names = [i for i,k in enumerate(keys) if k in
                         ("设备描述","设备名称","equipment","equipmentname","costdetaildescription(freetext)","product","productname")]
                qty = [i for i,k in enumerate(keys) if k in ("数量","qty","qty.","quantity")]
                prices = [i for i,k in enumerate(keys) if re.fullmatch(
                    r"(?:(?:未税|不含税|含税|含13%税?)?单价(?:[（(](?:万?元)[）)])?|unitprice(?:\((?:cny|eur|usd)\))?)", k)]
                if len(names)!=1 or len(qty)!=1:
                    continue
                extra = not prices and keys[:7]==["line","station","equipment","qty","brand","scope","remark"] and len(keys)==7
                if len(prices)!=1 and not extra:
                    continue
                p = 7 if extra else prices[0]
                col = get_column_letter(p+1)
                label = "" if extra else keys[p]
                currency = "EUR" if "eur" in label else "USD" if "usd" in label else "CNY"
                if sheet.title == "CostBreakdown":
                    if (names[0],p,qty[0]) != (5,10,11) or "GeneralInfo" not in book:
                        break
                    if (sheet.max_column or len(keys)) > 38 or book["GeneralInfo"]["D24"].value not in ("CNY","EUR"):
                        raise ValueError("请使用未回填的 Tesla 原始空表")
                    with closing(openpyxl.load_workbook(BytesIO(data),read_only=True,data_only=True)) as cached:
                        codes = {i:r[7] for i,r in enumerate(cached[sheet.title].values,1)}
                    currency = "CNY"
                scale = 10000 if "万元" in label else 1
                # 明确列名优先于标题。只处理设备模板约定的 13% 增值税。
                tax_text = label if re.search(r"未税|不含|13%", label) else title
                explicit_rate = re.search(r"含(?:税|增值税)?(\d+(?:\.\d+)?)%", tax_text)
                if re.search(r"不含|未税", tax_text):
                    tax = int("含税" in label and "不含" not in label)
                elif explicit_rate and float(explicit_rate[1]) != 13:
                    tax = None
                else:
                    tax = int(bool(explicit_rate or re.search(r"含(?:增值)?税", tax_text + label)))
                if sheet.title == "CostBreakdown":
                    tax = 0
                    keep_max = 13  # 保留到 M 列（单位），隐藏 K 列及 N:AL
                    hide_cols = (p + 1,)
                else:
                    context = [names[0], qty[0]] + [
                        i for i, k in enumerate(keys)
                        if k in ("规格型号", "spec", "specification", "品牌", "brand",
                                 "单位", "unit", "unitofmeasure", "备注", "remark", "remarks")
                    ]
                    keep_max = max(context) + 1
                    hide_cols = () if extra else (p + 1,)
                def field(*aliases):
                    return next((str(values[i]).strip() for i,k in enumerate(keys)
                                 if k in aliases and values[i]), None)
                if sheet.title=="CostBreakdown":
                    rows = enumerate(sheet.iter_rows(min_row=n+1, max_col=len(keys)),n+1)
                for r, values in rows:
                    if sheet.title=="CostBreakdown":
                        if values[p].value is not None and book["GeneralInfo"]["D24"].value != "CNY":
                            raise ValueError("已有外币单价，不能直接改变表头币种")
                        style = getattr(values[p],"_style_id",0)
                        values = tuple(c.value for c in values)
                    # 未声明工作表范围的导出表会省略行尾空单元格，按表头补齐后再取列。
                    if len(values) < len(keys):
                        values = tuple(values) + (None,) * (len(keys) - len(values))
                    name, count = values[names[0]], values[qty[0]]
                    if not isinstance(name,str) or not name.strip() or name.startswith("="):
                        continue
                    if not isinstance(count,(int,float)) or count<=0 or (not extra and values[p] is not None):
                        continue
                    if field("利旧/新增")=="利旧" or (sheet.title=="CostBreakdown" and values[4]!="Material"):
                        continue
                    lines.append(Equipment(r,name.strip(),field("规格型号","spec","specification"),
                        field("品牌","brand"),count,field("单位","unit","unitofmeasure"),sheet=sheet.title,
                        source_header=n, source_part=sheet._worksheet_path,
                        source_hide_cols=hide_cols, source_keep_max=keep_max,
                        part=sheet._worksheet_path,target=col+str(r),header=col+str(n) if extra else "",
                        currency=currency,scale=scale,tax=tax))
                    if sheet.title=="CostBreakdown":
                        line = lines[-1]
                        line.general = book["GeneralInfo"]._worksheet_path
                        line.detail = str(values[6] or "").strip()
                        line.code = str(codes.get(r) or "").strip()
                        line.style = style
                break
    return lines


ALIASES = {
    "换枪盘-工具侧":"工具快换装置-工具侧", "换枪盘-机器人侧":"工具快换装置-机器人侧",
    "robot":"机器人本体（标配）", "turntable":"Turntable 转台", "robotbase":"机器人底座",
    "robotriser":"机器人底座", "robot7-axis":"机器人七轴（含底座）",
    "rollerbed":"滚床", "tipdresser":"修磨器", "fence":"围栏", "safetyfance":"围栏",
    "lightcurtain":"安全光栅", "autoweldinggun":"机器人焊枪", "handlingdressing":"搬运管线包",
    "sealingdressing":"涂胶管线包",
}

def match(conn, lines, *, use_review=True):
    reviewed = {}
    if use_review and any(line.general for line in lines):
        from .tesla_ai import reviewed_matches
        reviewed = reviewed_matches(conn, lines)
    lookup = defaultdict(list)
    for rec in conn.execute(db.QUOTE_ITEMS_SQL + " WHERE unit_price>0 ORDER BY quote_date DESC,id DESC"):
        item = dict(rec)
        if comparable(item):
            lookup[norm(item["product_name"])].append(item)
    results = []
    for line in lines:
        if line.general:
            results.append(reviewed.get((line.sheet,line.row_index)) or tesla.match(line,lookup))
            continue
        if line.tax is None:
            results.append(MatchResult(line.row_index, "无匹配", currency=line.currency,
                confidence_label="待核价", explanation="设备表注明其他税率，无法套用 13% 换算，请人工核价"))
            continue
        key = norm(line.product)
        candidates = list(lookup[key])
        if key == "robot":
            bare_210 = [i for i in lookup[norm("裸机器人")] if re.search(r"(?<![0-9])210(?![0-9])", i.get("spec") or "")]
            candidates.extend(bare_210 or lookup[norm(ALIASES[key])])
        elif key in ALIASES:
            candidates.extend(lookup[norm(ALIASES[key])])
        unit = norm(line.unit)
        valid = []
        for item in candidates:
            if item["currency"]!=line.currency or item["tax_included"] not in (0,line.tax):
                continue
            if line.brand and norm(line.brand)!=norm(item["brand"]):
                continue
            if line.spec and norm(line.spec) not in (norm(item["spec"]),norm(item["model"])):
                continue
            if not unit_compatible(unit, item["unit"]):
                continue
            valid.append(item)
        if not valid:
            msg = "未找到同名设备"
            if candidates:
                item = candidates[0]
                msg = f"币种、税别、单位或规格不符，未填。候选 {item['product_name']} {item['currency'] or '币种未知'}"
            results.append(MatchResult(line.row_index,"无匹配",explanation=msg, quote_item_ids=[i["id"] for i in candidates]))
            continue
        exact_unit = [i for i in valid if unit and unit_key(i["unit"]) == unit_key(unit)]
        compatible = exact_unit or valid
        scopes = {unit_key(i["unit"]) for i in compatible}
        if len(scopes) != 1 or not next(iter(scopes)):
            results.append(MatchResult(line.row_index, "弱匹配", currency=line.currency,
                quote_item_ids=[i["id"] for i in compatible], confidence_label="待核价",
                explanation="存在多种计量单位或单位未知，请确认单位后核价"))
            continue
        chosen = prefer_ba_deal(compatible)
        cross_units = sorted({i["unit"] for i in chosen if unit and unit_key(i["unit"]) != unit_key(unit)})
        prices = [i["unit_price"]*(1.13 if line.tax and not i["tax_included"] else 1) for i in chosen]
        value, method = reference_price(chosen, prices)
        bounds = min(prices), max(prices)
        note = ("含税，未税价加13%" if line.tax else "未税参考价") + "，请核对型号"
        if cross_units:
            note += f"；单位兼容参考（清单 {line.unit} vs 历史 {'/'.join(cross_units)}）"
        tier = "相似匹配" if (key in ALIASES or cross_units) else "精确匹配"
        if value is None:
            tier, note = "弱匹配", method
        results.append(MatchResult(line.row_index, tier,
            round(value, 2) if value is not None else None, bounds, [i["id"] for i in chosen],
            basis=f'{chosen[0]["product_name"]} · {method}',
            explanation=note, currency=line.currency, tax_included=line.tax,
            unit=line.unit or chosen[0]["unit"], sample_count=len(chosen),
            confidence_label=confidence(chosen, value, bounds, exact=tier == "精确匹配" and line.spec)))
    return results


def extension(data):
    with ZipFile(BytesIO(data)) as z:
        return ".xlsm" if b"macroEnabled" in z.read("[Content_Types].xml") else ".xlsx"


def fill(data, lines, matches):
    """干净回填正式原表：只写入最终单价（及必要币种/表头），不加颜色、不留备注。"""
    edits = defaultdict(dict)
    general = set()
    for line, result in zip(lines, matches, strict=True):
        if line.header:
            edits[line.part][line.header] = "Unit Price (CNY)"
        if result.suggested_price is not None:
            if line.general:
                general.add(line.general)
                edits[line.general]["D24"] = "CNY"
            amount = round(result.suggested_price)
            edits[line.part][line.target] = int(amount) if line.scale == 1 else round(amount / line.scale, 6)
    out = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(out, "w") as dst:
        for info in src.infolist():
            raw = src.read(info)
            if info.filename in edits:
                raw = patch(raw, edits[info.filename], {}, info.filename in general)
            dst.writestr(info, raw)
    return out.getvalue()


def patch(raw, changes, styles=None, general=False):
    styles = styles or {}
    with minidom.parseString(raw) as doc:
        root = doc.documentElement
        ns = root.namespaceURI
        prefix = root.prefix + ":" if root.prefix else ""
        def child(parent, tag):
            return parent.appendChild(doc.createElementNS(ns,prefix+tag))
        rows = {r.getAttribute("r"):r for r in doc.getElementsByTagNameNS(ns,"row")}
        max_col = 0
        max_row = 0
        for addr,value in changes.items():
            col = addr.rstrip("0123456789")
            row_num = int(addr[len(col):])
            col_num = column_index_from_string(col)
            max_col = max(max_col, col_num)
            max_row = max(max_row, row_num)
            row = rows[addr[len(col):]]
            cells = row.getElementsByTagNameNS(ns,"c")
            cell = next((c for c in cells if c.getAttribute("r")==addr),None)
            if cell is None:
                cell = doc.createElementNS(ns,prefix+"c")
                cell.setAttribute("r",addr)
                later = next((c for c in cells if column_index_from_string(
                    c.getAttribute("r").rstrip("0123456789"))>col_num),None)
                row.insertBefore(cell,later)
                if row.hasAttribute("spans"):
                    row.removeAttribute("spans")
            if general and addr=="D24" and not cell.getElementsByTagNameNS(ns,"f"):
                for node in list(cell.childNodes):
                    cell.removeChild(node)
            if addr in styles:
                cell.setAttribute("s",styles[addr])
            if value is None:
                continue
            if any(cell.getElementsByTagNameNS(ns,t) for t in ("f","v","is")):
                raise ValueError("目标已有内容 "+addr)
            if isinstance(value,str):
                cell.setAttribute("t","inlineStr")
                node = child(child(cell,"is"),"t")
            else:
                cell.setAttribute("t","n")
                node = child(cell,"v")
            node.appendChild(doc.createTextNode(str(value)))
        if max_col:
            for dim in doc.getElementsByTagNameNS(ns, "dimension"):
                left, top, right, bottom = range_boundaries(dim.getAttribute("ref"))
                if max_col > right or max_row > bottom:
                    dim.setAttribute("ref", f"{get_column_letter(left)}{top}:{get_column_letter(max(right, max_col))}{max(bottom, max_row)}")
        return doc.toxml(encoding="utf-8")
