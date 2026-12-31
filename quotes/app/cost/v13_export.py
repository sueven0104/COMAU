"""原版 XXX_Project_Cost_Summary_V13.xlsm 无损回填导出器：
- 使用 ZIP + XML 原位补丁，100% 保留原模板样式、列宽、打印区域与 VBA 宏 (xl/vbaProject.bin)；
- 同步回填可见第 4 页 (Total Cost)、第 1 页 (China&IC FCA)、第 2 页 (Executive Summary)、
  第 3 页 (Cost Opp&Risk) 及底层联动页 (Tax、Total Manpower & Make or buy)；
- 顺手修复原模板内 5 处已知公式 Bug（#REF!、#DIV/0!、漏行汇总、C13 错引金额列、残留旧客户名与幽灵小数）。
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import re
from xml.dom import minidom
from zipfile import ZIP_DEFLATED, ZipFile

from ..config import ROOT
from .presets import BOTTOMUP_JOBS

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

TEMPLATE_CANDIDATES = (
    ROOT.parent / "raw_data" / "Fill" / "Template" / "XXX Project Cost Summary_V13.xlsm",
    ROOT / "app" / "cost" / "templates" / "XXX Project Cost Summary_V13.xlsm",
)


def find_template_path() -> Path:
    for p in TEMPLATE_CANDIDATES:
        if p.is_file():
            return p
    raise FileNotFoundError("未找到原版模板 XXX Project Cost Summary_V13.xlsm")


def _col_idx(col_letters: str) -> int:
    n = 0
    for ch in col_letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _split_ref(ref: str) -> tuple[str, int]:
    m = re.fullmatch(r"([A-Z]+)(\d+)", ref)
    if not m:
        raise ValueError(f"非法单元格地址: {ref}")
    return m.group(1), int(m.group(2))


class _SheetPatcher:
    """对单张 OOXML worksheet 执行原位单元格编辑，严格保留原节点属性与样式索引。"""

    def __init__(self, xml_bytes: bytes):
        self.doc = minidom.parseString(xml_bytes)
        self.sheet_data = self.doc.getElementsByTagName("sheetData")[0]
        self.rows: dict[int, minidom.Element] = {}
        self.cells: dict[str, minidom.Element] = {}
        for row_el in self.sheet_data.getElementsByTagName("row"):
            r_attr = row_el.getAttribute("r")
            if r_attr and r_attr.isdigit():
                self.rows[int(r_attr)] = row_el
            for c_el in row_el.getElementsByTagName("c"):
                ref = c_el.getAttribute("r")
                if ref:
                    self.cells[ref] = c_el

    def _ensure_cell(self, ref: str) -> minidom.Element:
        if ref in self.cells:
            return self.cells[ref]
        col_str, row_num = _split_ref(ref)
        row_el = self.rows.get(row_num)
        if row_el is None:
            row_el = self.doc.createElement("row")
            row_el.setAttribute("r", str(row_num))
            # 按行号有序插入
            inserted = False
            for existing_r in sorted(self.rows):
                if existing_r > row_num:
                    self.sheet_data.insertBefore(row_el, self.rows[existing_r])
                    inserted = True
                    break
            if not inserted:
                self.sheet_data.appendChild(row_el)
            self.rows[row_num] = row_el

        cell = self.doc.createElement("c")
        cell.setAttribute("r", ref)
        target_col = _col_idx(col_str)
        inserted = False
        for sibling in list(row_el.childNodes):
            if sibling.nodeType == sibling.ELEMENT_NODE and sibling.tagName == "c":
                s_col, _ = _split_ref(sibling.getAttribute("r"))
                if _col_idx(s_col) > target_col:
                    row_el.insertBefore(cell, sibling)
                    inserted = True
                    break
        if not inserted:
            row_el.appendChild(cell)
        self.cells[ref] = cell
        return cell

    @staticmethod
    def _clear_children(el: minidom.Element, keep_tags: set[str] | None = None):
        keep = keep_tags or set()
        for ch in list(el.childNodes):
            if ch.nodeType == ch.ELEMENT_NODE and ch.tagName in keep:
                continue
            el.removeChild(ch)

    def set_number(self, ref: str, value: float, *, keep_formula: bool = False):
        cell = self._ensure_cell(ref)
        if not keep_formula:
            self._clear_children(cell)
            if cell.hasAttribute("t"):
                cell.removeAttribute("t")
        else:
            # 保留 <f> 标签，只更新 <v>
            for ch in list(cell.childNodes):
                if ch.nodeType == ch.ELEMENT_NODE and ch.tagName == "v":
                    cell.removeChild(ch)
            if cell.hasAttribute("t") and cell.getAttribute("t") in ("e", "s", "str", "inlineStr"):
                cell.removeAttribute("t")
        v_el = self.doc.createElement("v")
        txt = "0" if abs(value) < 1e-12 else repr(round(float(value), 8))
        v_el.appendChild(self.doc.createTextNode(txt))
        cell.appendChild(v_el)

    def set_formula(self, ref: str, formula: str, cached_value: float | str | None = None):
        cell = self._ensure_cell(ref)
        self._clear_children(cell)
        f_text = formula[1:] if formula.startswith("=") else formula
        f_el = self.doc.createElement("f")
        f_el.appendChild(self.doc.createTextNode(f_text))
        cell.appendChild(f_el)
        if cached_value is not None:
            if isinstance(cached_value, str):
                cell.setAttribute("t", "str")
                v_el = self.doc.createElement("v")
                v_el.appendChild(self.doc.createTextNode(cached_value))
                cell.appendChild(v_el)
            else:
                if cell.hasAttribute("t"):
                    cell.removeAttribute("t")
                v_el = self.doc.createElement("v")
                txt = "0" if abs(cached_value) < 1e-12 else repr(round(float(cached_value), 8))
                v_el.appendChild(self.doc.createTextNode(txt))
                cell.appendChild(v_el)
        elif cell.hasAttribute("t"):
            cell.removeAttribute("t")

    def set_text(self, ref: str, text: str):
        cell = self._ensure_cell(ref)
        self._clear_children(cell)
        cell.setAttribute("t", "inlineStr")
        is_el = self.doc.createElement("is")
        t_el = self.doc.createElement("t")
        if text != text.strip():
            t_el.setAttribute("xml:space", "preserve")
        t_el.appendChild(self.doc.createTextNode(text))
        is_el.appendChild(t_el)
        cell.appendChild(is_el)

    def clear_value(self, ref: str):
        if ref not in self.cells:
            return
        cell = self.cells[ref]
        self._clear_children(cell)
        if cell.hasAttribute("t"):
            cell.removeAttribute("t")

    def to_bytes(self) -> bytes:
        return self.doc.toxml(encoding="utf-8")


def _patch_workbook_xml(xml_bytes: bytes) -> bytes:
    """设置 fullCalcOnLoad=1，确保 Excel 打开时无条件重算全部公式。"""
    doc = minidom.parseString(xml_bytes)
    calc_prs = doc.getElementsByTagName("calcPr")
    if calc_prs:
        calc_prs[0].setAttribute("fullCalcOnLoad", "1")
    else:
        cp = doc.createElement("calcPr")
        cp.setAttribute("fullCalcOnLoad", "1")
        doc.documentElement.appendChild(cp)
    return doc.toxml(encoding="utf-8")


def _strip_calc_chain_ref(xml_bytes: bytes, *, is_content_types: bool = False) -> bytes:
    doc = minidom.parseString(xml_bytes)
    tag = "Override" if is_content_types else "Relationship"
    attr = "PartName" if is_content_types else "Target"
    for el in list(doc.getElementsByTagName(tag)):
        if "calcchain" in el.getAttribute(attr).lower():
            el.parentNode.removeChild(el)
    return doc.toxml(encoding="utf-8")


def _patch_manpower_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 7: Total Manpower & Make or buy（消除原表 1e-10 残留小数，写入精确联动工时与金额）。"""
    sp = _SheetPatcher(xml_bytes)
    exp = result["_export"]
    mp_cost: dict[int, float] = exp["mp_cost"]
    mp_hours: dict[int, float] = exp["mp_hours"]
    mp_rates: dict[int, float] = exp["mp_rates"]
    fx = result["fx"]
    fused = result["fused"]

    # 修复汇率（M3 = USD/CNY，M5 = EUR/CNY -> 消除 Executive Summary!D43 的 #DIV/0!）
    sp.set_number("M3", fx["usd_cny"])
    sp.set_number("M5", fx["eur_cny"])

    # 42 个工种行：直接写入精确工时与综合工价，保留 F{r} = D{r} * E{r} 公式
    job_rows = {j["row"] for j in BOTTOMUP_JOBS}
    for r in sorted(job_rows):
        h = mp_hours.get(r, 0.0)
        rate = mp_rates.get(r, 0.0)
        cost = mp_cost.get(r, 0.0)
        sp.set_number(f"D{r}", h)
        sp.set_number(f"E{r}", rate)
        sp.set_formula(f"F{r}", f"D{r}*E{r}", cost)

    # 非工时行（44 包装运输、49..52 测量与吊装、53..55 辅材/认证/场租）：写入精确金额
    for r in (44, 49, 50, 51, 52, 53, 54, 55):
        sp.set_number(f"F{r}", mp_cost.get(r, 0.0))

    # 47 质保、48 质量：用融合总成本作为 D47 静态基数（避免 Excel 循环引用），保留 F47=D47*E47, F48=D47*E48
    tot = fused["total_cost"]
    w_eff = (mp_cost.get(47, 0.0) / tot) if tot > 0 else 0.0
    q_eff = (mp_cost.get(48, 0.0) / tot) if tot > 0 else 0.0
    sp.set_number("D47", tot)
    sp.set_number("E47", w_eff)
    sp.set_formula("F47", "D47*E47", mp_cost.get(47, 0.0))
    sp.set_number("E48", q_eff)
    sp.set_formula("F48", "D47*E48", mp_cost.get(48, 0.0))

    # 汇总行 F56
    sp.set_formula("F56", "SUM(F4:F55)", sum(mp_cost.get(r, 0.0) for r in range(4, 56)))
    return sp.to_bytes()


def _patch_tax_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 6: Tax（确保 Tax!G9 精确等于 Total Cost!D21，国内外切换零误差）。"""
    sp = _SheetPatcher(xml_bytes)
    d21 = result["fused"]["amounts"]["D21"]
    sp.set_number("H2", 0.15)
    sp.set_number("G4", d21)
    for r in (5, 6, 7, 8):
        sp.set_number(f"G{r}", 0.0)
    sp.set_formula("G9", "SUM(G4:G8)", d21)
    return sp.to_bytes()


def _patch_total_cost_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 5 (可见第 4 页): Total Cost。"""
    sp = _SheetPatcher(xml_bytes)
    meta = result["meta"]
    fused = result["fused"]
    amt = fused["amounts"]
    shares = fused["shares"]
    rates = result["rates"]
    kpi = result["kpi"]

    sp.set_text("B2", f"{meta['project']} Cost Summary (w/o VAT)")
    sp.set_text("D3", f"{result['preset_title']} · CNY")

    # 直接输入行
    for key in ("D4", "D5", "D6", "D10", "D13", "D14", "D17", "D18", "D19"):
        sp.set_number(key, amt[key])

    # 联动 Total Manpower 的公式行（保留原生公式 + 刷新缓存值）
    for key in ("D7", "D8", "D9", "D11", "D12", "D15", "D16"):
        sp.set_number(key, amt[key], keep_formula=True)

    # V13 尾部公式行（保留公式结构，允许自定义费率与网页一致）
    sp.set_formula("D20", f"SUM(D4:D19)*{rates['inflation']}", amt["D20"])
    sp.set_text("A21", "Y" if result["region"] == "overseas" else "N")
    sp.set_formula("D21", 'IF(A21="Y",Tax!G4+Tax!G5+Tax!G6+Tax!G7+Tax!G8,0)', amt["D21"])
    sp.set_number("E22", rates["contingency"])
    sp.set_formula("D22", "SUM(D4:D21)/(1-E22)*E22", amt["D22"])
    sp.set_formula("D23", f"SUM(D4:D22)*{rates['overhead']}", amt["D23"])
    sp.set_formula("D24", "SUM(D4:D23)", fused["total_cost"])

    # 占比列 E4:E24（E22 原表放的是风险率 0.01，保持原表约定）
    for r in range(4, 24):
        if r == 22:
            continue
        sp.set_number(f"E{r}", shares[f"D{r}"], keep_formula=True)
    e24_sum = sum(shares[f"D{r}"] for r in range(4, 24) if r != 22) + rates["contingency"]
    sp.set_number("E24", e24_sum, keep_formula=True)

    # 管理指标与单台指标
    sp.set_number("D25", fused["controls_share"], keep_formula=True)
    sp.set_number("D26", fused["purch_share"], keep_formula=True)
    sp.set_number("D27", fused["manpower_share"], keep_formula=True)

    sp.set_number("H8", meta["robot_qty"])
    sp.set_number("H9", kpi["cost_per_robot"], keep_formula=True)
    sp.set_number("H10", meta["plc_qty"])
    sp.set_number("H11", kpi["cost_per_plc"], keep_formula=True)
    sp.set_number("H12", kpi["manpower_per_plc"], keep_formula=True)

    # 报价与含税价
    sp.set_number("E29", 1.0 + fused["vat_rate"])
    sp.set_number("C31", fused["margin"])
    sp.set_formula("D31", "D24/(1-C31)", fused["price_ex_vat"])
    sp.set_formula("E31", "D31*$E$29", fused["price_inc_vat"])
    return sp.to_bytes()


def _patch_opp_risk_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 4 (可见第 3 页): Cost Opp&Risk（清空旧样例 HIP/RIP，写入当前项目偏差）。"""
    sp = _SheetPatcher(xml_bytes)
    items = result["opp_risk"]
    sum_now = 0.0
    sum_tobe = 0.0
    for r in range(4, 15):
        idx = r - 4
        if idx < len(items):
            it = items[idx]
            # 仅勾选计入偏差 (deviation=='Y') 的项才会产生 to_be - now 的净差额，避免未勾选项影响 FCA!D23
            now_v = it["cost_now"]
            tobe_v = it["cost_to_be"] if it["deviation"] == "Y" else now_v
            sum_now += now_v
            sum_tobe += tobe_v
            sp.set_text(f"C{r}", it["item"])
            sp.set_number(f"D{r}", now_v)
            sp.set_number(f"E{r}", tobe_v)
            sp.set_text(f"F{r}", it["action"])
            sp.set_text(f"G{r}", it["agree"])
            sp.set_text(f"H{r}", it["deviation"])
        else:
            for col in ("C", "D", "E", "F", "G", "H"):
                sp.clear_value(f"{col}{r}")
    sp.set_formula("D15", "SUM(D4:D14)", sum_now)
    sp.set_formula("E15", "SUM(E4:E14)", sum_tobe)
    return sp.to_bytes()


def _patch_fca_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 2 (可见第 1 页): China&IC FCA（完整联动 + 修复原模板 4 处 Bug + 替换残留 VOLVO 头）。"""
    sp = _SheetPatcher(xml_bytes)
    meta = result["meta"]
    fca = result["fca"]
    eur_fx = result["fx"]["eur_cny"]
    rows = fca["rows"]

    sp.set_number("C2", meta["robot_qty"])
    sp.set_number("C3", meta["plc_qty"])
    sp.set_number("C7", eur_fx)
    sp.set_number("J2", meta["robot_qty"], keep_formula=True)
    sp.set_number("J3", meta["plc_qty"], keep_formula=True)
    sp.set_number("J7", eur_fx, keep_formula=True)
    sp.set_number("Q2", meta["robot_qty"], keep_formula=True)
    sp.set_number("Q3", meta["plc_qty"], keep_formula=True)
    sp.set_number("Q7", eur_fx, keep_formula=True)

    # 修复原表 C13（错引金额列 F -> 改为工时列 D）和 C15（末尾混入 F24 -> D24）
    sp.set_formula(
        "C13",
        "SUM('Total Manpower & Make or buy'!D9:D11,'Total Manpower & Make or buy'!D15:D17,'Total Manpower & Make or buy'!D21:D23,'Total Manpower & Make or buy'!D35:D37)",
        rows[3]["hours"],
    )
    sp.set_formula(
        "C15",
        "SUM('Total Manpower & Make or buy'!D4:D8,'Total Manpower & Make or buy'!D24)",
        rows[5]["hours"],
    )

    a_tot = fca["a_total"] or 1.0
    b_tot = fca["b_total"] or 1.0
    c_tot = fca["c_total"] or 1.0

    # 写入 18 项折扣系数及刷新全部三栏缓存值
    for item in rows:
        r = item["row"]
        sp.set_number(f"H{r}", item["best_dis"])
        sp.set_number(f"O{r}", item["bid_dis"])
        if r in (14, 16, 17, 18):
            sp.set_number(f"C{r}", item["hours"], keep_formula=True)
            sp.set_number(f"J{r}", item["hours"] * item["best_dis"], keep_formula=True)
            sp.set_number(f"Q{r}", item["hours"] * item["bid_dis"], keep_formula=True)
        elif r in (13, 15):
            sp.set_number(f"J{r}", item["hours"] * item["best_dis"], keep_formula=True)
            sp.set_number(f"Q{r}", item["hours"] * item["bid_dis"], keep_formula=True)

        sp.set_number(f"D{r}", item["base_cny"], keep_formula=True)
        sp.set_number(f"E{r}", item["base_cny"] / eur_fx, keep_formula=True)
        sp.set_number(f"F{r}", item["base_cny"] / a_tot, keep_formula=True)

        sp.set_number(f"K{r}", item["best_cny"], keep_formula=True)
        sp.set_number(f"L{r}", item["best_cny"] / eur_fx, keep_formula=True)
        sp.set_number(f"M{r}", item["best_cny"] / b_tot, keep_formula=True)

        sp.set_number(f"R{r}", item["bid_cny"], keep_formula=True)
        sp.set_number(f"S{r}", item["bid_cny"] / eur_fx, keep_formula=True)
        sp.set_number(f"T{r}", item["bid_cny"] / c_tot, keep_formula=True)

    # 小计与总计
    sp.set_number("D24", fca["a_subtotal"], keep_formula=True)
    sp.set_number("E24", fca["a_subtotal"] / eur_fx, keep_formula=True)
    sp.set_number("K24", fca["b_subtotal"], keep_formula=True)
    sp.set_number("L24", fca["b_subtotal"] / eur_fx, keep_formula=True)
    sp.set_number("R24", fca["c_subtotal"], keep_formula=True)
    sp.set_number("S24", fca["c_subtotal"] / eur_fx, keep_formula=True)

    sp.set_number("D29", fca["a_total"], keep_formula=True)
    sp.set_number("E29", fca["a_total"] / eur_fx, keep_formula=True)
    sp.set_number("F29", 1.0, keep_formula=True)
    sp.set_number("K29", fca["b_total"], keep_formula=True)
    sp.set_number("L29", fca["b_total"] / eur_fx, keep_formula=True)
    sp.set_number("M29", 1.0, keep_formula=True)
    sp.set_number("R29", fca["c_total"], keep_formula=True)
    sp.set_number("S29", fca["c_total"] / eur_fx, keep_formula=True)
    sp.set_number("T29", 1.0, keep_formula=True)

    # 修复顶部汇总区（原表 L3/S3 漏第 19 行，F4/L4/M4/S4/T4 漏第 22 行 Bidding Cost）
    a_mat = sum(x["base_cny"] for x in rows[0:3])
    b_mat = sum(x["best_cny"] for x in rows[0:3])
    c_mat = sum(x["bid_cny"] for x in rows[0:3])
    a_lab = sum(x["base_cny"] for x in rows[3:10])
    b_lab = sum(x["best_cny"] for x in rows[3:10])
    c_lab = sum(x["bid_cny"] for x in rows[3:10])
    a_fin = sum(x["base_cny"] for x in rows[10:13])
    b_fin = sum(x["best_cny"] for x in rows[10:13])
    c_fin = sum(x["bid_cny"] for x in rows[10:13])
    a_ovh = sum(x["base_cny"] for x in rows[14:18])
    b_ovh = sum(x["best_cny"] for x in rows[14:18])
    c_ovh = sum(x["bid_cny"] for x in rows[14:18])
    a_dev = rows[13]["base_cny"]
    b_dev = rows[13]["best_cny"]
    c_dev = rows[13]["bid_cny"]

    sp.set_number("E2", a_mat, keep_formula=True)
    sp.set_number("F2", a_mat / a_tot, keep_formula=True)
    sp.set_number("L2", b_mat, keep_formula=True)
    sp.set_number("M2", b_mat / b_tot, keep_formula=True)
    sp.set_number("S2", c_mat, keep_formula=True)
    sp.set_number("T2", c_mat / c_tot, keep_formula=True)

    sp.set_number("E3", a_lab, keep_formula=True)
    sp.set_number("F3", a_lab / a_tot, keep_formula=True)
    sp.set_formula("L3", "SUM(K13:K19)", b_lab)
    sp.set_number("M3", b_lab / b_tot, keep_formula=True)
    sp.set_formula("S3", "SUM(R13:R19)", c_lab)
    sp.set_number("T3", c_lab / c_tot, keep_formula=True)

    sp.set_number("E4", a_fin, keep_formula=True)
    sp.set_formula("F4", "SUM(F20:F22)", a_fin / a_tot)
    sp.set_formula("L4", "SUM(K20:K22)", b_fin)
    sp.set_formula("M4", "SUM(M20:M22)", b_fin / b_tot)
    sp.set_formula("S4", "SUM(R20:R22)", c_fin)
    sp.set_formula("T4", "SUM(T20:T22)", c_fin / c_tot)

    sp.set_number("E5", a_ovh, keep_formula=True)
    sp.set_number("F5", a_ovh / a_tot, keep_formula=True)
    sp.set_number("L5", b_ovh, keep_formula=True)
    sp.set_number("M5", b_ovh / b_tot, keep_formula=True)
    sp.set_number("S5", c_ovh, keep_formula=True)
    sp.set_number("T5", c_ovh / c_tot, keep_formula=True)

    sp.set_number("E6", a_dev, keep_formula=True)
    sp.set_number("F6", a_dev / a_tot, keep_formula=True)
    sp.set_number("L6", b_dev, keep_formula=True)
    sp.set_number("M6", b_dev / b_tot, keep_formula=True)
    sp.set_number("S6", c_dev, keep_formula=True)
    sp.set_number("T6", c_dev / c_tot, keep_formula=True)

    sp.set_number("E7", fca["a_total"], keep_formula=True)
    sp.set_number("F7", 1.0, keep_formula=True)
    sp.set_number("L7", fca["b_total"], keep_formula=True)
    sp.set_number("M7", 1.0, keep_formula=True)
    sp.set_number("S7", fca["c_total"], keep_formula=True)
    sp.set_number("T7", 1.0, keep_formula=True)

    # 毛利率与三栏未税报价
    sp.set_number("D31", fca["a_margin"])
    sp.set_number("K31", fca["b_margin"])
    sp.set_number("R31", fca["c_margin"])
    sp.set_formula("D32", "D29/(1-D31)", fca["a_price"])
    sp.set_formula("K32", "K29/(1-K31)", fca["b_price"])
    sp.set_formula("R32", "R29/(1-R31)", fca["c_price"])

    if fca["target_price"] > 0:
        sp.set_number("K34", fca["target_price"])
    else:
        sp.clear_value("K34")
    sp.set_number("K35", fca["target_margin"])
    sp.set_formula("K36", "K34*(1-K35)", fca["target_cost_cap"])

    # 替换第 56..59 行残留的 VOLVO 项目头 + 修复第 75 行 #REF!
    for col in ("B", "I", "P"):
        sp.set_text(f"{col}56", f"Client : {meta['client']}")
        sp.set_text(f"{col}57", f"Project : {meta['project']}")
        sp.set_text(f"{col}58", f"Commodity : {meta['commodity']}")
        sp.set_text(f"{col}59", "Currency: CNY")
    sp.set_formula("C75", "C18", rows[8]["hours"])
    sp.set_formula("J75", "J18", rows[8]["hours"] * rows[8]["best_dis"])
    sp.set_formula("Q75", "Q18", rows[8]["hours"] * rows[8]["bid_dis"])
    return sp.to_bytes()


def _patch_exec_summary_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 3 (可见第 2 页): Executive Summary（统一汇率、修复 US 表 #DIV/0!、刷新全部汇总缓存值）。"""
    sp = _SheetPatcher(xml_bytes)
    meta = result["meta"]
    ex = result["exec_summary"]
    eur_fx = ex["eur_fx"]
    usd_fx = ex["usd_fx"]
    rows = ex["rows"]
    tot = ex["total_cny"] or 1.0
    gd = ex["general_detail"]

    sp.set_text("A1", f"Client: {meta['client']}")
    sp.set_text("A2", f"Project: {meta['project']}")
    sp.set_text("A3", f"Commodity: {meta['commodity']}")
    sp.set_number("D4", eur_fx)

    # 上半段中欧表
    mp_h = result["_export"]["mp_hours"]
    b15 = sum(mp_h.get(r, 0.0) for r in (4, 5, 6, 7, 8, 9, 10, 11, 24, 25, 26, 35, 36, 37))
    b17 = sum(mp_h.get(r, 0.0) for r in range(12, 18))
    b19 = sum(mp_h.get(r, 0.0) for r in range(18, 24)) + (result["fused"]["amounts"]["D13"] / 50.0)
    b23 = sum(mp_h.get(r, 0.0) for r in (27, 28, 29, 30, 31, 32, 33, 34, 38, 39, 40, 41, 42))
    b29 = rows["C29"] / 30.17 / eur_fx if eur_fx > 0 else 0.0
    sp.set_number("B15", b15, keep_formula=True)
    sp.set_number("B17", b17, keep_formula=True)
    sp.set_number("B19", b19, keep_formula=True)
    sp.set_number("B23", b23, keep_formula=True)
    sp.set_number("B29", b29, keep_formula=True)
    sp.set_number("B7", b15 + b17 + b19 + b23 + b29, keep_formula=True)
    sp.set_number("B53", b15, keep_formula=True)
    sp.set_number("B57", b17, keep_formula=True)
    sp.set_number("B59", b19, keep_formula=True)
    sp.set_number("B63", b23, keep_formula=True)
    for r in (9, 11, 13, 15, 17, 19, 21, 23, 25, 27, 29):
        val = rows[f"C{r}"]
        sp.set_number(f"C{r}", val, keep_formula=(r != 21))
        sp.set_number(f"D{r}", val / eur_fx, keep_formula=True)
        sp.set_number(f"G{r}", val / tot, keep_formula=True)
    sp.set_number("C7", ex["total_cny"], keep_formula=True)
    sp.set_number("D7", ex["total_eur"], keep_formula=True)
    sp.set_number("G7", 1.0, keep_formula=True)

    # General Items 明细 (B32:B38)
    sp.set_number("B32", rows["C25"], keep_formula=True)
    sp.set_number("B33", gd["package_shipping"], keep_formula=True)
    sp.set_number("B34", gd["financial"], keep_formula=True)
    sp.set_number("B35", gd["tax"], keep_formula=True)
    sp.set_number("B36", gd["warranty"], keep_formula=True)
    sp.set_number("B37", gd["consumables"], keep_formula=True)
    sp.set_number("B38", gd["others"], keep_formula=True)

    # 下半段 Comau US 表（D43 已通过 Sheet7 M5 = eur_fx 消除 #DIV/0!）
    sp.set_number("D43", eur_fx, keep_formula=True)
    sp.set_number("E43", usd_fx, keep_formula=True)
    sp.set_formula("A45", "A1", f"Client: {meta['client']}")
    sp.set_formula("A46", "A2", f"Project: {meta['project']}")
    sp.set_formula("A47", "A3", f"Commodity: {meta['commodity']}")

    us_rows = {
        53: rows["C15"],
        55: rows["C9"] + rows["C11"] + rows["C13"],
        57: rows["C17"],
        59: rows["C19"],
        61: rows["C21"] + rows["C25"] + rows["C27"] + rows["C29"],
        63: rows["C23"],
    }
    for r, val in us_rows.items():
        sp.set_number(f"C{r}", val, keep_formula=True)
        sp.set_number(f"D{r}", val / eur_fx, keep_formula=True)
        sp.set_number(f"E{r}", val / usd_fx, keep_formula=True)
        sp.set_number(f"F{r}", val / tot, keep_formula=True)
    sp.set_number("C51", ex["total_cny"], keep_formula=True)
    sp.set_number("D51", ex["total_eur"], keep_formula=True)
    sp.set_number("E51", ex["total_usd"], keep_formula=True)
    sp.set_number("F51", 1.0, keep_formula=True)

    us_turnkey = result["fused"]["amounts"]["D13"] * 1.015
    sp.set_number("C67", us_turnkey, keep_formula=True)
    sp.set_number("D67", us_turnkey / eur_fx, keep_formula=True)
    sp.set_number("E67", us_turnkey / usd_fx, keep_formula=True)

    sp.set_number("B70", us_rows[61] / usd_fx, keep_formula=True)
    sp.set_number("B71", gd["package_shipping"] / usd_fx, keep_formula=True)
    sp.set_number("B72", gd["financial"] / usd_fx, keep_formula=True)
    sp.set_number("B73", gd["tax"] / usd_fx, keep_formula=True)
    sp.set_number("B74", gd["warranty"] / usd_fx, keep_formula=True)
    sp.set_number("B75", gd["consumables"] / usd_fx, keep_formula=True)
    sp.set_number("B76", rows["C27"] / usd_fx, keep_formula=True)
    b77 = (us_rows[61] - (gd["package_shipping"] + gd["financial"] + gd["tax"] + gd["warranty"] + gd["consumables"] + rows["C27"])) / usd_fx
    sp.set_number("B77", b77, keep_formula=True)
    return sp.to_bytes()


def export_v13_xlsm(result: dict, template_path: Path | None = None) -> bytes:
    """以原版 XXX_Project_Cost_Summary_V13.xlsm 为底板无损导出 .xlsm（完整保留格式与 VBA 宏）。"""
    src_path = template_path or find_template_path()
    out = BytesIO()
    with ZipFile(src_path, "r") as zin, ZipFile(out, "w", compression=ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            name = info.filename
            # 移除旧的 calcChain，让 Excel 打开时结合 fullCalcOnLoad=1 自动重建干净计算链
            if name == "xl/calcChain.xml":
                continue
            raw = zin.read(name)
            if name == "xl/workbook.xml":
                raw = _patch_workbook_xml(raw)
            elif name == "xl/_rels/workbook.xml.rels":
                raw = _strip_calc_chain_ref(raw, is_content_types=False)
            elif name == "[Content_Types].xml":
                raw = _strip_calc_chain_ref(raw, is_content_types=True)
            elif name == "xl/worksheets/sheet2.xml":
                raw = _patch_fca_sheet(raw, result)
            elif name == "xl/worksheets/sheet3.xml":
                raw = _patch_exec_summary_sheet(raw, result)
            elif name == "xl/worksheets/sheet4.xml":
                raw = _patch_opp_risk_sheet(raw, result)
            elif name == "xl/worksheets/sheet5.xml":
                raw = _patch_total_cost_sheet(raw, result)
            elif name == "xl/worksheets/sheet6.xml":
                raw = _patch_tax_sheet(raw, result)
            elif name == "xl/worksheets/sheet7.xml":
                raw = _patch_manpower_sheet(raw, result)
            zout.writestr(info, raw)
    return out.getvalue()
