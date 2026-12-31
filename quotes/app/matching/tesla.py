"""Tesla CostBreakdown. F、G、H 联合识别，独立核对单位与历史报价范围。"""
import re
from xml.dom import minidom

from .matcher import MatchResult
from ..pricing import confidence, prefer_ba_deal, reference_price

RULES = {
    ("Robot 7-axis","Manufacturing-Line Robot 7th Axis","41.31.19.03"):
        (["机器人七轴（含底座）"], "台", "含底座，长度待核，勿重复计底座"),
    ("HIP","Data Communications Peripheral Data Equipment","27.24.00.00"):
        (["HIP水加气"], "套", "按水加气配置，待核"),
    ("RIP","Data Communications Peripheral Data Equipment","27.24.00.00"):
        (["RIP气","RIP水加气"], "套", "纯气或水加气未定"),
    ("Handling dressing","Manufacturing-Line Robot Dress Packs","41.31.19.02"):
        (["搬运管线包+固定焊接(含地线等)"], "套", "历史价含固定焊接"),
    ("Robot","Manufacturing-Line Robots","41.31.19.00"):
        (["机器人本体"], "台", "型号未定，仅有预估价时跳过"),
}


def match(line, lookup):
    rule = RULES.get((line.product,line.detail,line.code))
    empty = MatchResult(line.row_index,"无匹配",explanation="无对应人民币未税报价")
    if not rule or line.unit != "each":
        return empty
    names, unit, note = rule
    items = [i for name in names for i in lookup["".join(name.lower().split())]
             if i["unit"]==unit and i["tax_included"]==0 and i["currency"]=="CNY"]
    if line.product=="Robot 7-axis":
        items = [i for i in items if re.fullmatch(r"(含七轴底座[,，])?\d+(\.\d+)?m",
                 "".join((i["spec"] or "").lower().split()))]
    if not items:
        return empty
    items = prefer_ba_deal(items)
    ids = [i["id"] for i in items]
    basis = " / ".join(dict.fromkeys(i["product_name"] for i in items))
    if line.product not in ("Robot 7-axis","HIP"):
        return MatchResult(line.row_index,"弱匹配",quote_item_ids=ids,basis=basis,explanation=note)
    prices = [i["unit_price"] for i in items]
    value, method = reference_price(items, prices)
    bounds = min(prices), max(prices)
    return MatchResult(line.row_index, "相似匹配" if value is not None else "弱匹配",
        round(value, 2) if value is not None else None, bounds, ids, f"{basis} · {method}", note, "CNY",
        tax_included=0, unit=line.unit, sample_count=len(items),
        confidence_label=confidence(items, value, bounds))


GREENS = {
    "强匹配":"FF004529", "多条参考":"FF006D3C", "单条参考":"FF21834D",
    "规格近似":"FF61B87C", "关键项待核":"FF9BD8A8",
    "弱匹配":"FFC8EBCF", "无匹配":"FFEBF8ED",
}


def grade(line, result):
    if result.suggested_price is None:
        return "弱匹配" if result.tier=="弱匹配" else "无匹配"
    if result.tier=="精确匹配":
        return "强匹配"
    if result.budget_label:
        if line.product.startswith(("Manual lift assist","3D vision","Sealing gun with pump+",
                                    "IP67 ","Light Curt","Light Court","Sealing dressing",
                                    "System seal kits","400VAC","Primary Feed")):
            return "关键项待核"
        return "规格近似"
    return "多条参考" if result.sample_count>1 else "单条参考"


def grade_text(level):
    return f"{list(GREENS).index(level)+1}级 {level}"


def colors(raw, targets):
    with minidom.parseString(raw) as doc:
        fills = doc.getElementsByTagNameNS("*","fills")[0]
        styles = doc.getElementsByTagNameNS("*","cellXfs")[0]
        def append(parent, element):
            index = int(parent.getAttribute("count"))
            parent.appendChild(element)
            parent.setAttribute("count",str(index+1))
            return str(index)
        def add(parent,tag):
            return parent.appendChild(doc.createElement((parent.prefix+":" if parent.prefix else "")+tag))
        palette = {}
        fonts = doc.getElementsByTagNameNS("*","fonts")[0]
        font_cache = {}
        for level,rgb in GREENS.items():
            fill = doc.createElement((fills.prefix+":" if fills.prefix else "")+"fill")
            pat = add(fill,"patternFill")
            pat.setAttribute("patternType","solid")
            add(pat,"fgColor").setAttribute("rgb",rgb)
            palette[level] = append(fills,fill)
        cache = {}
        for addr,(style,level) in targets.items():
            if (style,level) not in cache:
                xf = styles.getElementsByTagNameNS("*","xf")[style].cloneNode(True)
                xf.setAttribute("fillId",palette[level])
                xf.setAttribute("applyFill","1")
                original = int(xf.getAttribute("fontId") or "0")
                white = level in ("强匹配","多条参考","单条参考")
                if (original,white) not in font_cache:
                    font = fonts.getElementsByTagNameNS("*","font")[original].cloneNode(True)
                    colors = font.getElementsByTagNameNS("*","color")
                    color = colors[0] if colors else add(font,"color")
                    for key in list(color.attributes.keys()):
                        color.removeAttribute(key)
                    color.setAttribute("rgb","FFFFFFFF" if white else "FF0B311F")
                    font_cache[original,white] = append(fonts,font)
                xf.setAttribute("fontId",font_cache[original,white])
                xf.setAttribute("applyFont","1")
                if level not in ("弱匹配","无匹配"):
                    xf.setAttribute("numFmtId","4")
                    xf.setAttribute("applyNumberFormat","1")
                cache[style,level] = append(styles,xf)
            targets[addr] = cache[style,level]
        return doc.toxml(encoding="utf-8")
