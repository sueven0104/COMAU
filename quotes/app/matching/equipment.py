"""正式库设备表。只修改目标工作表 XML，保留 VBA、控件、公式和扩展验证。"""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from statistics import median
from xml.dom import minidom
from zipfile import ZipFile

import openpyxl
from openpyxl.utils import get_column_letter, column_index_from_string

from . import tesla
from .inquiry import InquiryLine
from .matcher import MatchResult
from .. import db
from ..pricing import comparable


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
                names = [i for i,k in enumerate(keys) if k in
                         ("设备描述","设备名称","equipment","equipmentname","costdetaildescription(freetext)","product","productname")]
                qty = [i for i,k in enumerate(keys) if k in ("数量","qty","qty.","quantity")]
                prices = [i for i,k in enumerate(keys) if k in
                          ("单价","单价（万元）","单价（元）","未税单价（元）","unitprice","unitprice(cny)","unitprice(eur)")]
                if len(names)!=1 or len(qty)!=1:
                    continue
                extra = not prices and keys[:7]==["line","station","equipment","qty","brand","scope","remark"] and len(keys)==7
                if len(prices)!=1 and not extra:
                    continue
                p = 7 if extra else prices[0]
                col = get_column_letter(p+1)
                label = "" if extra else keys[p]
                currency = "EUR" if "eur" in label else "CNY"
                if sheet.title == "CostBreakdown":
                    if (names[0],p,qty[0]) != (5,10,11) or "GeneralInfo" not in book:
                        break
                    if sheet.max_column > 38 or book["GeneralInfo"]["D24"].value not in ("CNY","EUR"):
                        raise ValueError("请使用未回填的 Tesla 原始空表")
                    with closing(openpyxl.load_workbook(BytesIO(data),read_only=True,data_only=True)) as cached:
                        codes = {i:r[7] for i,r in enumerate(cached[sheet.title].values,1)}
                    currency = "CNY"
                scale = 10000 if "万元" in label else 1
                title = "".join(map(str,sheet[1]))
                tax = 1 if "含13%" in title else 0
                def field(*aliases):
                    return next((str(values[i]).strip() for i,k in enumerate(keys)
                                 if k in aliases and values[i]), None)
                if sheet.title=="CostBreakdown":
                    rows = enumerate(sheet.iter_rows(min_row=n+1),n+1)
                for r, values in rows:
                    if sheet.title=="CostBreakdown":
                        if values[p].value is not None and book["GeneralInfo"]["D24"].value != "CNY":
                            raise ValueError("已有外币单价，不能直接改变表头币种")
                        style = getattr(values[p],"_style_id",0)
                        values = tuple(c.value for c in values)
                    name, count = values[names[0]], values[qty[0]]
                    if not isinstance(name,str) or not name.strip() or name.startswith("="):
                        continue
                    if not isinstance(count,(int,float)) or count<=0 or (not extra and values[p] is not None):
                        continue
                    if field("利旧/新增")=="利旧" or (sheet.title=="CostBreakdown" and values[4]!="Material"):
                        continue
                    lines.append(Equipment(r,name.strip(),field("规格型号","spec","specification"),
                        field("品牌","brand"),count,field("单位","unit","unitofmeasure"),sheet=sheet.title,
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
        key = norm(line.product)
        candidates = list(lookup[key])
        if key in ALIASES:
            candidates.extend(lookup[norm(ALIASES[key])])
        valid = []
        for item in candidates:
            if item["currency"]!=line.currency or item["tax_included"] not in (0,line.tax):
                continue
            if line.brand and norm(line.brand)!=norm(item["brand"]):
                continue
            if line.spec and norm(line.spec) not in (norm(item["spec"]),norm(item["model"])):
                continue
            unit = norm(line.unit)
            if unit and norm(item["unit"]) not in {"each":("台","套","个","件","each"),"set":("套","set")}.get(unit,(unit,)):
                continue
            valid.append(item)
        if not valid:
            msg = "未找到同名设备"
            if candidates:
                item = candidates[0]
                msg = f"币种、税别、单位或规格不符，未填。候选 {item['product_name']} {item['currency'] or '币种未知'}"
            results.append(MatchResult(line.row_index,"无匹配",explanation=msg, quote_item_ids=[i["id"] for i in candidates]))
            continue
        prices = [i["unit_price"]*(1.13 if line.tax and not i["tax_included"] else 1) for i in valid]
        results.append(MatchResult(line.row_index,"相似匹配" if key in ALIASES else "精确匹配",
            round(median(prices),2), (min(prices),max(prices)), [i["id"] for i in valid],
            basis=f'{valid[0]["product_name"]} · {len(valid)} 条中位价',
            explanation=("含税，未税价加13%" if line.tax else "未税参考价")+"，请核对型号",currency=line.currency))
    return results


def extension(data):
    with ZipFile(BytesIO(data)) as z:
        return ".xlsm" if b"macroEnabled" in z.read("[Content_Types].xml") else ".xlsx"


def fill(data, lines, matches):
    edits = defaultdict(dict)
    styles = {}
    general = set()
    for line, result in zip(lines,matches,strict=True):
        if line.general:
            general.add(line.general)
            edits[line.general]["D24"] = "CNY"
            edits[line.part]["AM6"] = "人民币未税 | 深→浅　" + " · ".join(map(tesla.grade_text,tesla.GREENS))
            level = tesla.grade(line,result)
            styles[line.target] = (line.style,level)
            edits[line.part].setdefault(line.target,None)
            notes = (tesla.grade_text(level),result.budget_label,result.explanation,result.basis)
            edits[line.part]["AM"+str(line.row_index)] = " · ".join(filter(None,notes))
        if line.header:
            edits[line.part][line.header] = "Unit Price (CNY)"
        if result.suggested_price is not None:
            edits[line.part][line.target] = round(result.suggested_price/line.scale,6)
    out = BytesIO()
    with ZipFile(BytesIO(data)) as src, ZipFile(out,"w") as dst:
        css = tesla.colors(src.read("xl/styles.xml"),styles) if styles else None
        for info in src.infolist():
            raw = src.read(info)
            if info.filename in edits:
                raw = patch(raw,edits[info.filename],styles if info.filename not in general else {},
                            info.filename in general)
            if css and info.filename=="xl/styles.xml":
                raw = css
            dst.writestr(info,raw)
    return out.getvalue()


def patch(raw, changes, styles, general):
    with minidom.parseString(raw) as doc:
        root = doc.documentElement
        ns = root.namespaceURI
        prefix = root.prefix + ":" if root.prefix else ""
        def child(parent, tag):
            return parent.appendChild(doc.createElementNS(ns,prefix+tag))
        rows = {r.getAttribute("r"):r for r in doc.getElementsByTagNameNS(ns,"row")}
        if "AM6" in changes:
            for column in doc.getElementsByTagNameNS(ns,"col"):
                if column.getAttribute("min")=="39" and column.getAttribute("max")=="40":
                    after = column.cloneNode(True)
                    after.setAttribute("min","40")
                    column.parentNode.insertBefore(after,column.nextSibling)
                    column.setAttribute("max","39")
                    column.setAttribute("width","143")
                    column.setAttribute("customWidth","1")
                    break
        for addr,value in changes.items():
            col = addr.rstrip("0123456789")
            row = rows[addr[len(col):]]
            cells = row.getElementsByTagNameNS(ns,"c")
            cell = next((c for c in cells if c.getAttribute("r")==addr),None)
            if cell is None:
                cell = doc.createElementNS(ns,prefix+"c")
                cell.setAttribute("r",addr)
                later = next((c for c in cells if column_index_from_string(
                    c.getAttribute("r").rstrip("0123456789"))>column_index_from_string(col)),None)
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
                for dim in doc.getElementsByTagNameNS(ns,"dimension"):
                    dim.setAttribute("ref",dim.getAttribute("ref").replace(":AL",":AM") if col=="AM" else dim.getAttribute("ref").replace(":G",":H") if col=="H" else dim.getAttribute("ref"))
            else:
                cell.setAttribute("t","n")
                node = child(cell,"v")
            node.appendChild(doc.createTextNode(str(value)))
        return doc.toxml(encoding="utf-8")
