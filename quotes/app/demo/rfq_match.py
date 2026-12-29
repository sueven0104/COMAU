"""仅用于通过指纹校验的路演 RFQ。模型只选设备编号，单价取自只读模拟报价。"""
from collections import defaultdict
from dataclasses import dataclass
import json
import logging
import re

from .. import db, fds, timer
from ..matching.matcher import MatchResult
from ..pricing import comparable

log = logging.getLogger(__name__)

_UNITS = {"set": {"套"}, "ea": {"台", "把", "个", "只", "件"}, "section": {"段"}, "m": {"米"}}


@dataclass
class FormMatch(MatchResult):
    method: str = ""
    matched_name: str = ""


def _eligible(conn):
    # 同设备的报价按成交优先、日期倒序排列。保留原始记录便于从草稿打开凭证。
    rows = conn.execute(f"""
        SELECT * FROM ({db.QUOTE_ITEMS_SQL})
        WHERE currency = 'CNY' AND tax_included = 0 AND unit_price > 0
          AND price_status IN ('成交价', '本次报价', '历史报价')
          AND quote_date IS NOT NULL AND source_file_id IS NOT NULL
        ORDER BY (price_status = '成交价') DESC, quote_date DESC, id DESC
    """)
    groups = defaultdict(list)
    for row in rows:
        rec = dict(row)
        if comparable(rec):
            key = (rec["brand"], rec["unit"], rec["product_name"], rec["spec"])
            groups[key].append(rec)
    return list(groups.values())


def _measurements(text):
    # 规格型号中的编码不算参数。允许英文表的千分位，防止 5 与 55 加仑误选。
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.casefold())
    return set(re.findall(r"(?<![a-z0-9.])\d+(?:\.\d+)?", text))


def _choose(client, pending, groups, stats):
    ids = sorted({i for item in pending for i in item["options"]})
    options = [[i, groups[i][0]["product_name"], groups[i][0]["spec"]] for i in ids]
    prompt = (
        "你是汽车工厂设备采购工程师。将清单中的中文别称或英文描述匹配到等价的中文历史设备。"
        "每行只能选该行 options 中的整数编号。按用途、参数、供货范围核对，不得擅自选择加强型。"
        "规格开头可能是厂商型号，清单未指定型号时按描述及参数判断。"
        "不确定或参数矛盾时选 null。仅输出 JSON，格式为 "
        '{"items":[{"line":1,"choice":2}]}。')
    def received(usage):
        if usage is not None:
            stats["tokens"] = getattr(usage, "total_tokens", None)

    answer = client.chat_json(prompt, json.dumps({"catalog": options, "requests": pending},
                                                 ensure_ascii=False), on_usage=received)
    choices = {}
    for item in answer["items"]:
        line, choice = item["line"], item["choice"]
        if type(line) is int:
            choices[line] = choice if type(choice) is int and line not in choices else None
    return choices


def match_forms(conn, client, lines):
    groups = _eligible(conn)
    stats = dict(rules=0, ai=0, requested=0, tokens=None, failed=False)
    selected, pending = {}, []
    for n, line in enumerate(lines, 1):
        units = _UNITS.get(line.unit, {line.unit})
        family = fds.device(line.product)
        controller = timer.device(line.product)
        if (line.product or "").strip().lower() == "fds":
            continue
        options = [i for i, group in enumerate(groups)
                   if group[0]["brand"] == line.brand and group[0]["unit"] in units
                   and (not family or fds.device(group[0]["product_name"]) == family)
                   and (not controller or timer.compatible(controller, group[0]["product_name"]))]
        direct = [i for i in options if groups[i][0]["spec"] == line.spec]
        if len(direct) == 1:
            selected[n] = (direct[0], "规格核对")
            stats["rules"] += 1
        elif options:
            pending.append(dict(line=n, text=line.product, spec=line.spec, options=options))
    if pending:
        stats["requested"] = len(pending)
        try:
            choices = _choose(client, pending, groups, stats)
        except Exception as exc:
            log.warning("路演语义匹配失败，保留未确认项：%s", type(exc).__name__)
            stats["failed"] = True
            choices = {}
        for item in pending:
            idx = choices.get(item["line"])
            if idx not in item["options"]:
                continue
            spec = groups[idx][0]["spec"]
            if not _measurements(item["spec"]) <= _measurements(spec):
                continue
            if "加强型" in spec and "加强型" not in item["spec"]:
                continue
            selected[item["line"]] = (idx, "AI 语义匹配")
            stats["ai"] += 1
    matches = []
    for n, line in enumerate(lines, 1):
        if n not in selected:
            why = "模型未能返回有效结果，建议重试" if stats["failed"] else "缺少可确认的同规格报价，请复核"
            matches.append(MatchResult(line.row_index, "无匹配", explanation=why))
            continue
        idx, method = selected[n]
        rows = groups[idx]
        ref = rows[0]
        prices = [r["unit_price"] for r in rows]
        project = ref["item_project"] or ref["project_code"]
        basis = f"{project}/{ref['supplier']}/{ref['quote_date']}/{ref['price_status']}"
        matches.append(FormMatch(
            line.row_index, "精确匹配" if method == "规格核对" else "相似匹配",
            ref["unit_price"], (min(prices), max(prices)), [ref["id"]], basis,
            f"{method}，对应「{ref['product_name']}」 {ref['spec']}。"
            f"同品牌、同单位有 {len(rows)} 条人民币未税参考价，成交优先，同档取最近一笔。",
            currency="CNY", method=method, matched_name=ref["product_name"]))
    return matches, stats
