"""报价入库前的确定性检查。仅在来源行和列都能明确定位时纠正字段。"""
import math
import re

from ..pricing import _TAX_LINE, is_summary
from .normalize import clean_currency, clean_number, clean_text, cross_check_totals
from .xlsx_parser import SheetData

_LOCATION = re.compile(r"(?:(.+)!)?(?:R(?:ow)?\s*(\d+)|第\s*(\d+)\s*行)", re.I)
_HEADERS = {"序号", "名称", "产品名称", "设备名称", "规格", "数量", "单价", "金额",
            "product", "description", "qty", "unit price"}


def invalid_reason(item):
    """保留未定价子件、真实免费项和折扣。只排除没有业务内容的行。"""
    fields = [item.get(k) for k in ("product_name", "spec", "model") if item.get(k)]
    if not fields:
        return "无名称、规格和型号"
    if all(v.lower() in _HEADERS for v in fields) and item.get("unit_price") is None:
        return "重复表头"
    if item.get("qty") == 0 and item.get("unit_price") in (None, 0):
        return "数量为零且无金额的占位行"
    return None


def _one_column(header, pattern):
    indices = [i for i, v in enumerate(header)
               if re.fullmatch(pattern, re.sub(r"\s+", "", v), re.I)]
    return indices[0] if len(indices) == 1 else None


def _cell(row, index):
    return clean_text(row[index]) if index is not None and index < len(row) else None


def _amount(row, header, index):
    value = _cell(row, index)
    number = clean_number(value, kind="price")
    if number is not None and "万" in header[index] and "万" not in value:
        return clean_number(number * 10000)
    return number


def _same(a, b):
    return a is not None and b is not None and math.isclose(a, b, abs_tol=0.005)


class QuoteSheet:
    """固定表头的单一单价表。报价矩阵不从任意一家或任一税别猜取价格。"""

    def __init__(self, sheet: SheetData):
        self.name = sheet.name
        index = sheet.header_index()
        self.header = sheet.rows[index]
        self.rows = dict(list(sheet.numbered())[index+1:])
        self.product = _one_column(self.header, r"产品名称|设备名称|名称|设备|产品|名称/描述|product(?:name)?|description/描述")
        self.spec = _one_column(self.header, r"规格|规格型号|配置|spec|configuration")
        self.qty = _one_column(self.header, r"数量|qty\.?|quantity(?:/数量)?")
        self.supplier = _one_column(self.header, r"supplier|供应商|供应商名称")
        self.currency = _one_column(self.header, r"币种|货币|currency")
        self.price = _one_column(self.header,
            r"(?:unitprice/)?(?:(?:含税|不含税|未税)?单价|unitprice)(?:[（(/](?:含税|未税|不含税)?万?元?[）)]?)?")
        self.total = _one_column(self.header,
            r"(?:totalprice/)?(?:(?:含税|不含税|未税)?总价|totalprice|intotal)(?:[（(/](?:含税|未税|不含税)?万?元?[）)]?)?")
        # 「单价、乙单价」也属于矩阵。只认识其中一列时也不能据此覆盖全行。
        self.matrix = any(i not in (self.price, self.total) and
                          re.search(r"单价|总价|unit\s*price|total\s*price", v, re.I)
                          for i, v in enumerate(self.header))

    def locate(self, item, number):
        name = item["product_name"]
        if not name or self.product is None:
            return None
        matches = {rn: row for rn, row in self.rows.items() if _cell(row, self.product) == name}
        if len(matches) > 1 and self.spec is not None and item.get("spec"):
            matches = {rn: row for rn, row in matches.items() if _cell(row, self.spec) == item["spec"]}
        if number in matches:
            return number
        # 序号或分片内行号错误时只能用同片内唯一的同名行，且价格或数量必须一致。
        candidates = [rn for rn, row in matches.items()
                      if (_same(item["unit_price"], _amount(row, self.header, self.price))
                           or _same(item["unit_price"], _amount(row, self.header, self.total))
                           or _same(item["qty"], clean_number(_cell(row, self.qty), kind="qty")))]
        return candidates[0] if len(candidates) == 1 else None

    def _price_fields(self, item, row, qty):
        column = self.price
        price = _amount(row, self.header, self.price)
        total = _amount(row, self.header, self.total)
        if price is None and total is not None and not is_summary(item):
            if qty is None or qty <= 0:
                return {"unit_price": None}
            price, column = clean_number(total / qty), self.total
        if price is None:
            return {}
        updates = {"unit_price": price}
        label = self.header[column]
        currency = clean_currency(_cell(row, self.currency))
        if currency:
            updates["currency"] = currency
        elif "元" in label:
            updates["currency"] = "CNY"
        if "未税" in label or "不含税" in label:
            updates["tax_included"] = False
        elif "含税" in label:
            updates["tax_included"] = True
        return updates

    def reconcile(self, item, number):
        row = self.rows[number]
        updates = {"source_location": f"{self.name}!R{number}"}
        qty = clean_number(_cell(row, self.qty), kind="qty")
        if qty is not None:
            updates["qty"] = qty
        if not self.matrix:
            supplier = _cell(row, self.supplier)
            if supplier:
                updates["supplier"] = supplier
            updates.update(self._price_fields(item, row, qty))
        changed = [k for k, v in updates.items() if item.get(k) != v]
        item.update(updates)
        return changed


def check_items(items, sheets=()):
    tables = {s.name: QuoteSheet(s) for s in sheets if s.rows}
    seen = set()
    kept, issues = [], []
    for i, item in enumerate(items, 1):
        loc = item.get("source_location") or ""
        match = _LOCATION.fullmatch(loc)
        if tables and (match or (not loc and len(tables) == 1)):
            name = match[1] if match else None
            if name and name not in tables:
                name = re.sub(r"^Sheet[:：\s]+", "", name, flags=re.I)
            table = tables.get(name) if name else next(iter(tables.values())) if len(tables) == 1 else None
            number = int(match[2] or match[3]) if match else None
            found = table.locate(item, number) if table else None
            if found:
                changed = table.reconcile(item, found)
                loc = item["source_location"]
                if changed:
                    issues.append(("CORRECT", loc, "按源表校正 " + ", ".join(changed)))
                # 页码或截图编号可能覆盖多条真实记录，只有明确到同一表格行才自动判重。
                key = tuple(sorted(item.items()))
                if key in seen:
                    issues.append(("FILTER", loc, "同一来源行重复抽取"))
                    continue
                seen.add(key)
            elif loc and (not table or number not in table.rows):
                issues.append(("CHECK", loc, "来源位置不在当前工作表或分片内"))
            elif loc and table.product is not None:
                issues.append(("CHECK", loc, "名称或规格与源表不符，未自动校正"))
        reason = invalid_reason(item)
        if reason:
            issues.append(("FILTER", loc or f"条目{i}", reason))
        else:
            kept.append(item)
    # 存在唯一明确的合计行且全部明细行均含正单价与正数量时，执行合计交叉核对。
    totals = [it for it in kept
              if is_summary(it) and not _TAX_LINE.match((it.get("product_name") or "").strip())
              and (it.get("unit_price") or 0) > 0]
    details = [it for it in kept if not is_summary(it)]
    if len(totals) == 1 and details and all(
            (d.get("unit_price") or 0) > 0 and (d.get("qty") or 0) > 0 for d in details):
        total_item = totals[0]
        total_cur = total_item.get("currency")
        if all(not total_cur or not d.get("currency") or d.get("currency") == total_cur for d in details):
            for msg in cross_check_totals(details, total_item["unit_price"]):
                issues.append(("CHECK", total_item.get("source_location") or "合计行", msg))
    return kept, issues
