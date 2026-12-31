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
from .presets import BOTTOMUP_JOBS, DOMESTIC_SITE_ALLOWANCE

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
        # 费率和工时是后续金额的输入，导出时只靠单元格样式控制展示精度。
        txt = repr(float(value))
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
                txt = repr(float(cached_value))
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

    def copy_style(self, ref: str, source: str):
        original = self.cells.get(source)
        if original is not None and original.hasAttribute("s"):
            self._ensure_cell(ref).setAttribute("s", original.getAttribute("s"))

    def has_content(self, ref: str) -> bool:
        """扩展信息只使用模板空位，保留本地自定义的公式、数值和文字。"""
        cell = self.cells.get(ref)
        return cell is not None and any(cell.getElementsByTagName(tag) for tag in ("f", "v", "is"))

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


# 原表已有 18 个工种的配比行。其余工种沿用表头，在第 81 行下方继续列出。
_STRATEGY_ROWS = {
    4: 61, 5: 62, 6: 63, 9: 73, 10: 74, 11: 75,
    12: 66, 13: 68, 14: 70, 15: 76, 16: 77, 17: 80,
    18: 67, 19: 69, 20: 71, 21: 78, 22: 79, 23: 81,
}
_EXTRA_JOBS = [j["row"] for j in BOTTOMUP_JOBS if j["row"] not in _STRATEGY_ROWS]
_STRATEGY_ROWS.update({row: n for n, row in enumerate(_EXTRA_JOBS, 82)})
# 引擎按上海、大连、昆山、国内外购、海外外购排列。模板把昆山放在末列。
_SHARE_INDEX = {"D": 0, "E": 1, "F": 3, "G": 4, "H": 2}
_HOUR_LABELS = {
    "predicted": "工程预测", "manual": "工程确认", "historical": "历史实绩",
    "unverified": "待核验", "estimated": "比例折算",
}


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

    # P40 为实际差旅综合单价。原表的 K43:L43 提示占用了培训工价列。
    bu = result["bottomup"]
    sp.set_text("N40", "Overseas travel allowance (CNY/h)")
    sp.set_number("P40", bu["travel_rate"] if result["region"] == "overseas" else 0)
    jobs = {job["row"]: job for job in bu["jobs"]}
    sp.set_text("I59", "采纳来源")
    sp.set_text("J59", "Make (h)")
    sp.set_text("K59", "Buy (h)")
    for col in "JK":
        sp.copy_style(f"{col}59", "I59")
    # 采纳工时与预测基准分列。手动调整或采纳历史比例时仍可追溯原始预测。
    show_prediction = any(j.get("predicted_hours") is not None for j in jobs.values()) and not any(
        sp.has_content(f"{col}{n}") for col in "LMN" for n in (59, *_STRATEGY_ROWS.values())
    )
    if show_prediction:
        for col, heading in (("L", "采纳 (h)"), ("M", "工程预测 (h)"), ("N", "预测依据（导出时的工程参数与工时定额）")):
            sp.set_text(f"{col}59", heading)
            sp.copy_style(f"{col}59", "I59")
    for tpl in BOTTOMUP_JOBS:
        r = tpl["row"]
        job = jobs[r]
        strategy = _STRATEGY_ROWS[r]
        if strategy >= 82:
            sp.set_text(f"C{strategy}", tpl["en"])
            for col in "CDEFGH":
                sp.copy_style(f"{col}{strategy}", f"{col}70")
        if r in (43, 45, 46):
            for col in "GHIJKL":
                sp.copy_style(f"{col}{r}", f"{col}4")
        for rc, (sc, idx) in zip("GHIJK", _SHARE_INDEX.items(), strict=True):
            sp.set_number(f"{rc}{r}", job["rates"][idx])
            sp.set_number(f"{sc}{strategy}", job["shares"][idx])

        blended = f"SUMPRODUCT(G{r}:K{r},D{strategy}:H{strategy})"
        if result["region"] == "overseas" and tpl["travel"]:
            allowance = f"MAX(0,$P$40-{DOMESTIC_SITE_ALLOWANCE})" if tpl["deduct"] else "$P$40"
            blended += f"+{allowance}*(D{strategy}+E{strategy}+H{strategy})"
        h = mp_hours.get(r, 0.0)
        rate = mp_rates.get(r, 0.0)
        cost = mp_cost.get(r, 0.0)
        mode = result["fusion_sources"][tpl["cost_row"]]
        if mode == "bottomup":
            label = _HOUR_LABELS.get(job.get("source"), "待核验")
        else:
            label = "手动折算" if mode == "manual" else "比例折算"
        sp.set_text(f"I{strategy}", label)
        if show_prediction:
            sp.set_formula(f"L{strategy}", f"D{r}", h)
            if job.get("predicted_hours") is not None:
                sp.set_number(f"M{strategy}", job["predicted_hours"])
                # 模板前几行空格预设了取整格式。使用通用格式展示小数，不改全局样式。
                sp.cells[f"M{strategy}"].setAttribute("s", "0")
                sp.set_text(f"N{strategy}", job.get("basis") or "")
        for col, local_cols in (("J", "DEH"), ("K", "FG")):
            share = sum(job["shares"][_SHARE_INDEX[c]] for c in local_cols)
            expression = "+".join(f"{c}{strategy}" for c in local_cols)
            sp.copy_style(f"{col}{strategy}", "D4")
            sp.set_formula(f"{col}{strategy}", f"D{r}*({expression})", h * share)
        sp.set_number(f"D{r}", h)
        sp.set_formula(f"L{r}", blended, rate)
        sp.set_formula(f"E{r}", f"L{r}", rate)
        sp.set_formula(f"F{r}", f"D{r}*E{r}", cost)

    dimension = sp.doc.getElementsByTagName("dimension")
    if dimension:
        start, _, end = dimension[0].getAttribute("ref").partition(":")
        if end:
            col, last = _split_ref(end)
            dimension[0].setAttribute("ref", f"{start}:{col}{max(last, max(_STRATEGY_ROWS.values()))}")

    # 机械设计右侧分工明细与工时、配比分别联动。原表仅列四地，补齐昆山列。
    sp.set_text("S5", "Make KS")
    sp.copy_style("S5", "R5")
    sp.set_text("N6", "Other engineering")
    sp.set_text("N13", "GSD")
    sp.copy_style("N13", "N12")
    for row, job_row in ((6, 7), (7, 4), (8, 5), (12, 6), (13, 8)):
        for col, (sc, idx) in zip("OPQRS", _SHARE_INDEX.items(), strict=True):
            sp.copy_style(f"{col}{row}", "O7")
            sp.set_formula(f"{col}{row}", f"$D{job_row}*{sc}{_STRATEGY_ROWS[job_row]}",
                           mp_hours[job_row] * jobs[job_row]["shares"][idx])
    for row, job_row in ((19, 31), (27, 32)):
        sp.set_number(f"O{row}", mp_rates[job_row], keep_formula=True)
    for row in range(44, 48):
        sp.set_number(f"R{row}", 75 * fx["usd_cny"], keep_formula=True)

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


def _patch_manpower_plan(xml_bytes: bytes, result: dict) -> bytes:
    """按融合结果回写工时计划的职能工时列，不虚构月度排班。"""
    sp = _SheetPatcher(xml_bytes)
    hours = result["_export"]["mp_hours"]
    jobs = {j["row"]: j for j in result["bottomup"]["jobs"]}
    source = "'Total Manpower & Make or buy'!"
    fixed = {6: 12, 10: 18, 17: 9, 18: 10, 19: 11, 20: 15, 21: 16, 22: 17,
             23: 21, 24: 22, 25: 23, 28: 14, 29: 20, **{r + 8: r for r in range(24, 43)}}
    plan = {}
    for row, job in fixed.items():
        plan[row] = hours[job]
        sp.set_formula(f"D{row}", f"{source}D{job}", plan[row])

    # 原计划表把机械调试拆为厂内 3 行、现场 4 行。大连并入上海组，国内外购分别列示。
    sp.set_text("B7", "Mech Commission in Comau SH + DL")
    sp.set_text("B11", "Mech Commission on site SH + DL")
    for start, job, groups in ((7, 13, ("DE", "H", "FG")), (11, 19, ("DE", "H", "F", "G"))):
        for row, group in enumerate(groups, start):
            shares = jobs[job]["shares"]
            plan[row] = hours[job] * sum(shares[_SHARE_INDEX[c]] for c in group)
            expression = "+".join(f"{source}{c}{_STRATEGY_ROWS[job]}" for c in group)
            sp.set_formula(f"D{row}", f"{source}D{job}*({expression})", plan[row])
    for row, value in plan.items():
        sp.set_number(f"C{row}", value, keep_formula=True)
    # 清理模板为避免除零预填的极小数。配比已独立写入，零小时无需占位。
    for row in (9, 13):
        sp.clear_value(f"E{row}")
        for col in ("BB", "BD"):
            sp.set_number(f"{col}{row}", 0, keep_formula=True)
    for start, end in ((6, 14), (17, 25), (28, 29), (32, 50)):
        value = sum(plan[r] for r in range(start, end + 1))
        for col in "CD":
            sp.set_number(f"{col}{end+1}", value, keep_formula=True)
    for col in ("E", "BB", "BD"):
        sp.set_number(f"{col}15", 0, keep_formula=True)
    return sp.to_bytes()


def _patch_tax_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 6: Tax（确保 Tax!G9 精确等于 Total Cost!D21，国内外切换零误差）。"""
    sp = _SheetPatcher(xml_bytes)
    d21 = result["fused"]["amounts"]["D21"]
    # 成本模型按全部直接成本乘综合税率。模板原有材料税率、毛利反推属于另一套算法。
    sp.set_number("H2", result["fused"]["margin"])
    sp.set_text("C4", "Direct costs")
    sp.set_formula("D4", "SUM('Total Cost'!D4:D19)", result["fused"]["direct_sum"])
    sp.set_number("E4", 0)
    sp.set_number("F4", result["rates"]["duty_rate"])
    sp.set_formula("G4", "D4*F4", d21)
    for r in (5, 6, 7, 8):
        for c in "DEF":
            sp.clear_value(f"{c}{r}")
        sp.set_number(f"G{r}", 0.0)
    sp.set_number("D9", result["fused"]["direct_sum"], keep_formula=True)
    sp.set_formula("G9", "SUM(G4:G8)", d21)
    return sp.to_bytes()


def _engineering_notes(result: dict) -> list[str]:
    """只标记最终采纳的工程核算科目，不能把历史模型已覆盖的费用标为缺失。"""
    used = {key for key, source in result["fusion_sources"].items() if source == "bottomup"}
    if not used:
        return []
    bu = result["bottomup"]
    notes = []
    if result["topdown"] is None:
        notes.append("采购范围尚未报齐，仅计已知金额。")
    group = bu.get("unallocated_keys", [])
    if group and group[0] in used:
        notes.append(f"{'、'.join(group)} 尚未拆分，采购余额暂列 {group[0]}。")
    missing = bu.get("missing_inputs", [])
    keys = [key for key in missing if key in used]
    if keys:
        notes.append(f"未录入科目按零计入：{'、'.join(keys)}。")
    extras = {
        "D8": {"measurement": "测量", "lifting": "吊装"},
        "D16": {"pack_freight": "包装运输", "consumables": "辅材",
                "certification": "认证", "workshop_rent": "场租"},
    }
    fees = [label for row, fields in extras.items() if row in used
            for key, label in fields.items() if key in missing]
    if fees:
        notes.append(f"未计入费用：{'、'.join(fees)}。")
    return notes


def _write_scope_notes(sp: _SheetPatcher, notes: list[str], shared_strings: bytes):
    """优先使用原打印区的备注占位符。自定义模板已有备注时只在空白边栏提示。"""
    if not notes:
        return
    placeholder = not sp.has_content("B28")
    cell = sp.cells.get("B28")
    if cell is not None and cell.getAttribute("t") == "s" and shared_strings:
        strings = minidom.parseString(shared_strings).getElementsByTagName("si")
        index = int(cell.getElementsByTagName("v")[0].firstChild.nodeValue)
        original = "".join(t.firstChild.nodeValue for t in strings[index].getElementsByTagName("t")
                           if t.firstChild)
        placeholder = original.strip() == "Remarks:"
    if placeholder:
        sp.set_text("B28", "\n".join(["工程核算（仅限已采纳的科目）", *notes]))
    else:
        for row, line in enumerate(notes, 21):
            if not sp.has_content(f"H{row}") and not sp.has_content(f"I{row}"):
                sp.set_text(f"H{row}", "工程核算")
                sp.set_text(f"I{row}", line)


def _patch_total_cost_sheet(xml_bytes: bytes, result: dict, shared_strings: bytes = b"") -> bytes:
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
    sp.set_text("C22", "Contingency (rate in E22)")
    sp.set_number("E22", rates["contingency"])
    sp.set_formula("D22", "SUM(D4:D21)/(1-E22)*E22", amt["D22"])
    sp.set_text("C23", f"Overhead ({rates['overhead']:.4%} of project volume)")
    sp.set_formula("D23", f"SUM(D4:D22)*{rates['overhead']}", amt["D23"])
    sp.set_formula("D24", "SUM(D4:D23)", fused["total_cost"])

    # 占比列 E4:E24（E22 原表放的是风险率 0.01，保持原表约定）
    for r in range(4, 24):
        if r == 22:
            continue
        sp.set_formula(f"E{r}", f"IF($D$24=0,0,D{r}/$D$24)", shares[f"D{r}"])
    sp.set_formula("E24", "IF(D24=0,0,SUM(E4:E21)+D22/D24+E23)", sum(shares.values()))

    # 管理指标与单台指标
    sp.set_number("D25", fused["controls_share"], keep_formula=True)
    sp.set_number("D26", fused["purch_share"], keep_formula=True)
    sp.set_formula("D27", "IF(D24=0,0,1-D26)", fused["manpower_share"])

    sp.set_number("H8", meta["robot_qty"])
    sp.set_formula("H9", 'IF(H8>0,ROUND(D9/H8,2),"")', kpi["cost_per_robot"])
    sp.set_number("H10", meta["plc_qty"])
    sp.set_formula("H11", 'IF(H10>0,ROUND(SUM(D10:D12)/H10,2),"")', kpi["cost_per_plc"])
    sp.set_formula("H12", 'IF(H10>0,ROUND((D11+D12)/H10,2),"")', kpi["manpower_per_plc"])

    # H8 与 H10 已有机器人和 PLC 数。其他参数置于下方空白区，保留原打印范围。
    params = result.get("engineering") or {}
    for row, (field, label) in enumerate((
        ("station_qty", "工位数量"), ("fixture_qty", "夹具数量"), ("complexity", "产线复杂度"),
        ("duration_months", "项目周期（月）"), ("shift_count", "班次数"),
        ("productivity_factor", "工时系数"),
    ), 14):
        if field not in params or sp.has_content(f"H{row}") or sp.has_content(f"I{row}"):
            continue
        value = params[field]
        if field == "complexity":
            sp.set_text(f"H{row}", {"simple": "简单", "standard": "标准", "complex": "复杂"}[value])
        else:
            sp.set_number(f"H{row}", value)
        sp.set_text(f"I{row}", label)
        sp.copy_style(f"I{row}", "I8")
    _write_scope_notes(sp, _engineering_notes(result), shared_strings)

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
            # 明细保留原始目标金额。是否计入偏差只由 FCA!D23 按 H 列筛选。
            now_v = it["cost_now"]
            tobe_v = it["cost_to_be"]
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

    # 保留机会与风险的两列原值，只将勾选项目的净变化计入三栏。
    sp.set_formula(
        "D23",
        """SUMIF('Cost Opp&Risk'!H4:H14,"Y",'Cost Opp&Risk'!E4:E14)-SUMIF('Cost Opp&Risk'!H4:H14,"Y",'Cost Opp&Risk'!D4:D14)""",
        result["deviation_total"],
    )
    fused = result["fused"]
    mp = result["_export"]["mp_cost"]
    reserves = (mp[47] + mp[48]) / fused["total_cost"] if fused["total_cost"] else 0
    sp.set_number("C25", fused["shares"]["D23"] + reserves, keep_formula=True)
    sp.set_number("C26", fused["shares"]["D20"], keep_formula=True)
    sp.set_number("C27", result["rates"]["contingency"], keep_formula=True)

    # 顶部和底部的分组与汇总均从同一批分项生成，公式与缓存使用相同来源。
    upper = {2: (10, 11, 12), 3: tuple(range(13, 20)), 4: (20, 21, 22),
             5: (25, 26, 27, 28), 6: (23,)}
    lower = {65: (14, 15), 67: (10, 11, 12), 69: (13, 16, 17), 71: (19,),
             73: (21, 22, 23, 25, 26, 27, 28), 75: (18, 20)}
    for label in "BIP":
        sp.set_text(f"{label}73", "GENERAL ITEMS (incl. overheads and duty)")
    for key, cols, amount_key, discount in (
        ("a", "CDEF", "base_cny", None),
        ("b", "JKLM", "best_cny", "best_dis"),
        ("c", "QRST", "bid_cny", "bid_dis"),
    ):
        hours_col, cost_col, eur_col, share_col = cols
        dis_col = {"b": "H", "c": "O"}.get(key)
        total = fca[f"{key}_total"]
        subtotal = fca[f"{key}_subtotal"]
        amounts = {item["row"]: item[amount_key] for item in rows}
        hours = {item["row"]: item["hours"] * (item[discount] if discount else 1)
                 for item in rows if 13 <= item["row"] <= 19}
        euros = {r: v / eur_fx for r, v in amounts.items()}
        shares = {r: v / total if total else 0 for r, v in amounts.items()}

        for item in rows:
            r = item["row"]
            if discount:
                sp.set_number(f"{dis_col}{r}", item[discount])
            if r in hours:
                if discount:
                    # 原表漏了 J13、Q13 的电气工时折算公式。
                    sp.set_formula(f"{hours_col}{r}", f"C{r}*{dis_col}{r}", hours[r])
                elif r != 19:
                    sp.set_number(f"C{r}", hours[r], keep_formula=True)
            sp.set_number(f"{cost_col}{r}", amounts[r], keep_formula=True)
            sp.set_number(f"{eur_col}{r}", euros[r], keep_formula=True)
            den = f"${cost_col}$29"
            sp.set_formula(f"{share_col}{r}", f"IF({den}=0,0,{cost_col}{r}/{den})", shares[r])

        for r, value in ((24, subtotal), (29, total)):
            sp.set_number(f"{hours_col}{r}", sum(hours.values()), keep_formula=True)
            sp.set_number(f"{cost_col}{r}", value, keep_formula=True)
            sp.set_number(f"{eur_col}{r}", value / eur_fx, keep_formula=True)
        sp.set_number(f"{share_col}29", float(bool(total)), keep_formula=True)

        # 顶部以人民币列为来源，底部同时展示人民币、欧元、占比与工时。
        for dst, source, values in ((eur_col, cost_col, amounts), (share_col, share_col, shares)):
            for r, group in upper.items():
                formula = f"SUM({source}{group[0]}:{source}{group[-1]})"
                sp.set_formula(f"{dst}{r}", formula, sum(values[i] for i in group))
            sp.set_number(f"{dst}7", sum(values.values()), keep_formula=True)
        for col, values in zip(cols, (hours, amounts, euros, shares)):
            for r, group in lower.items():
                members = [i for i in group if i in values]
                if members:
                    formula = "+".join(f"{col}{i}" for i in members)
                    sp.set_formula(f"{col}{r}", formula, sum(values[i] for i in members))
            sp.set_formula(f"{col}63", f"SUM({col}64:{col}75)", sum(values.values()))

    # 毛利率与三栏未税报价
    sp.set_text("P31", "Margin")
    sp.set_text("P32", "Price w/o VAT")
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
    return sp.to_bytes()


def _patch_exec_summary_sheet(xml_bytes: bytes, result: dict) -> bytes:
    """Sheet 3 (可见第 2 页): Executive Summary（统一汇率、修复 US 表 #DIV/0!、刷新全部汇总缓存值）。"""
    sp = _SheetPatcher(xml_bytes)
    meta = result["meta"]
    ex = result["exec_summary"]
    eur_fx = ex["eur_fx"]
    usd_fx = ex["usd_fx"]
    rows = ex["rows"]
    tot = ex["total_cny"]
    gd = ex["general_detail"]

    sp.set_text("A1", f"Client: {meta['client']}")
    sp.set_text("A2", f"Project: {meta['project']}")
    sp.set_text("A3", f"Commodity: {meta['commodity']}")
    sp.set_number("D4", eur_fx)

    # 上半段中欧表
    mp_h = result["_export"]["mp_hours"]
    groups = {
        15: (4, 5, 6, 7, 8, 9, 10, 11, 24, 25, 26, 35, 36, 37),
        17: range(12, 18), 19: range(18, 24),
        23: (27, 28, 29, 30, 31, 32, 33, 34, 38, 39, 40, 41, 42),
    }
    hours = {r: sum(mp_h[j] for j in group) for r, group in groups.items()}
    # 原表 B19 的机电安装总包按现场机械调试的实际综合工价折算工时。
    hours[19] += result["fused"]["amounts"]["D13"] / result["_export"]["mp_rates"][19]
    jobs = {job["row"]: job for job in result["bottomup"]["jobs"]}
    for r, group in groups.items():
        sp.set_number(f"B{r}", hours[r], keep_formula=True)
        make = sum(mp_h[j] * sum(jobs[j]["shares"][:3]) for j in group)
        sources = ",".join(f"'Total Manpower & Make or buy'!J{_STRATEGY_ROWS[j]}" for j in group)
        sp.set_formula(f"E{r}", f"IF(B{r}=0,0,SUM({sources})/B{r})", make / hours[r] if hours[r] else 0)
        sp.set_formula(f"F{r}", f"IF(B{r}=0,0,1-E{r})", 1 - make / hours[r] if hours[r] else 0)
    b29 = rows["C29"] / 30.17 / eur_fx if eur_fx > 0 else 0.0
    sp.set_number("B29", b29, keep_formula=True)
    sp.set_number("B7", sum(hours.values()) + b29, keep_formula=True)
    for r, src in ((53, 15), (57, 17), (59, 19), (63, 23)):
        sp.set_number(f"B{r}", hours[src], keep_formula=True)
    for r in (9, 11, 13, 15, 17, 19, 21, 23, 25, 27, 29):
        val = rows[f"C{r}"]
        sp.set_number(f"C{r}", val, keep_formula=(r != 21))
        sp.set_number(f"D{r}", val / eur_fx, keep_formula=True)
        sp.set_formula(f"G{r}", f"IF($C$7=0,0,C{r}/$C$7)", val / tot if tot else 0)
    sp.set_number("C7", ex["total_cny"], keep_formula=True)
    sp.set_number("D7", ex["total_eur"], keep_formula=True)
    sp.set_number("G7", float(bool(tot)), keep_formula=True)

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
        sp.set_formula(f"F{r}", f"IF($C$51=0,0,C{r}/$C$51)", val / tot if tot else 0)
    sp.set_number("C51", ex["total_cny"], keep_formula=True)
    sp.set_number("D51", ex["total_eur"], keep_formula=True)
    sp.set_number("E51", ex["total_usd"], keep_formula=True)
    sp.set_number("F51", float(bool(tot)), keep_formula=True)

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
                strings = zin.read("xl/sharedStrings.xml") if "xl/sharedStrings.xml" in zin.namelist() else b""
                raw = _patch_total_cost_sheet(raw, result, strings)
            elif name == "xl/worksheets/sheet6.xml":
                raw = _patch_tax_sheet(raw, result)
            elif name == "xl/worksheets/sheet7.xml":
                raw = _patch_manpower_sheet(raw, result)
            elif name == "xl/worksheets/sheet8.xml":
                raw = _patch_manpower_plan(raw, result)
            zout.writestr(info, raw)
    return out.getvalue()
