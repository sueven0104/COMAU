"""LLM 结构化抽取：任意格式内容 → 统一 quote_items 记录（含重试）。"""
import json
import logging
import re
from .llm_client import LLMError
from .normalize import clean_text, validate_item

log = logging.getLogger(__name__)

SYSTEM_EXTRACT = """你是采购报价数据抽取助手，从汽车焊装线设备询价/报价内容中抽取每一条报价明细。
只输出 JSON，不要任何解释。格式：
{"items":[
  {"project":"本项目所属项目代号，如 VW Qingdao431；源内容无项目列则填 null",
   "supplier":"供应商","category":"品类","product_name":"设备名称","spec":"规格/配置描述",
   "brand":"品牌","model":"型号","qty":数字或null,"unit":"台/套/m/条等",
   "unit_price":数字或null,"currency":"CNY/USD/EUR等，拿不准填null","tax_included":true/false/null,
   "price_status":"成交价/本次报价/历史报价/预估价/未标注","quote_date":"YYYY-MM-DD或null",
   "terms":"付款/交付等商务条款","source_location":"来源位置，如 Sheet名!R行号 或 第N页"}],
 "email_terms":"邮件正文中的商务条款汇总，无则null",
 "supplier_name":"本文件/邮件所属供应商，判断不出则null"}
规则：
1. 价格一律转纯数字（去掉货币符号、千分位）。百分比、产品编号、序号、数量不是价格。
   单价和总价均空的子件保留名称、型号和数量，unit_price 必须是 null，禁止分摊整单合计。
2. 汇总行/合计行/设计费管理费等非设备行也要抽取（product_name 写明"机械设计费"等），便于总价核对。
3. 拿不准的字段填 null，禁止编造；币种按文件注明的货币（人民币/美元/欧元）填写，未注明则填 null。
4. 品类从"已知品类"列表中选最接近的；supplier 优先从"已知供应商"列表选最接近的，都不符合才自拟。
5. 同一文件多 Sheet/多页都要覆盖，不要遗漏。
6. 若内容是图片（截图/PDF扫描页），逐张图片中的表格逐行抽取，不要遗漏；source_location 写"第N张图"。
7. 表格若含"Supplier/供应商"列：该列的有效值必须逐行写入 supplier 字段。
   Vendor list 是候选名单，不能把多家名单、推荐、买方或文件名当成实际供应商。
   "Brand/品牌"列写 brand。两者常不同：Brand 是设备品牌，Supplier 是供应商/代理商/采购平台。
8. 内容可能按片提供（Sheet 标题含"第k/n片"）：每片自带表头行，严格按该片表头逐列对应抽取，
   每行前缀 R数字 是真实 Excel 行号，source_location 只写 工作表名!R数字。不可使用序号列或片内行号。
9. 表格若含"Project/项目"列：该列的值必须逐行写入 project 字段，不得留空或省略；
   Configuration/配置列写 spec，禁止把项目代号混入 spec。
10. 汇总类工作簿（如 BA汇总）的 Sheet 名本身就是品类：该 Sheet/分片所有条目的 category
    必须直接使用 Sheet 名原文（含续片标记的取主名，如"Tool (续2)"→"Tool"），
    不要翻译、不要映射到其他标准品类表。
11. 同一口径同时有单价和总价时，unit_price 只读单价。仅有行总价时，按正数量换算单价，
    无数量或数量为零时单价留空。万元乘 10000 换算为元。合计、税金、折扣必须在名称注明。
    内部预算、方案计算和预估填预估价，供应商报价不得仅因有折扣就标为成交价。
12. 不要抽取表头、空行、零数量且没有金额的占位行。不得重复抽取同一个价格单元格。"""


def _product_numbers(payload):
    """部分 PDF 的产品编号带千分位，价格列却留空。兼容末组被误读为小数的情形。"""
    codes = {}
    if not re.search(r"产品编号|物料编号|物料编码|part\s+(?:no\.?|number)", payload, re.I):
        return codes
    for m in re.finditer(r"^[ \t]*(\d{1,3}(?:[,.]\d{3}){2,})(?:,[A-Z]+)?[ \t]+(.+)$",
                         payload, re.M):
        digits = re.sub(r"[,.]", "", m[1])
        for amount in (float(digits), float(digits) / 1000):
            codes.setdefault(amount, []).append(m[2].casefold())
    return codes

def extract_from_payload(client, file_label, payload_text, images=None,
                         known_categories=(), known_suppliers=()):
    hint = (f"已知品类：{','.join(known_categories) or '无'}\n"
            f"已知供应商：{','.join(known_suppliers) or '无'}\n\n"
            f"文件：{file_label}\n内容：\n{payload_text}")
    last_err = None
    max_tries = 3
    for attempt in range(1, max_tries + 1):  # 初次 + 2 次重试
        try:
            data = client.chat_json(SYSTEM_EXTRACT, hint, images=images)
            if not isinstance(data.get("items"), list):
                raise LLMError("抽取响应缺少有效的 items 列表")
            items, issues = [], []
            codes = _product_numbers(payload_text)
            for i, raw in enumerate(data["items"], 1):
                item, warnings = validate_item(raw)
                name = (item["product_name"] or "").casefold()
                if name and any(name in line for line in codes.get(item["unit_price"], ())):
                    item["unit_price"] = None
                    warnings.append("单价与同一行产品编号重合，已留空")
                for warning in warnings:
                    if "已留空" in warning:
                        issues.append(("CHECK", item["source_location"] or f"条目{i}", warning))
                items.append(item)
            log.debug("抽取 %s：原始条目 %d 条", file_label, len(items))
            return {"items": items, "issues": issues,
                    "email_terms": clean_text(data.get("email_terms")),
                    "supplier_name": clean_text(data.get("supplier_name"))}
        except (json.JSONDecodeError, LLMError, KeyError, TypeError, AttributeError) as e:
            last_err = e
            if attempt < max_tries:
                log.warning("抽取解析失败（第 %d/%d 次），重试 %s：%s",
                            attempt, max_tries, file_label, e)
            hint = f"{hint}\n\n[上次输出无法解析: {e}。请严格只输出一个合法 JSON 对象。]"
    log.error("抽取最终失败 %s（已重试 %d 次）：%s", file_label, max_tries, last_err)
    raise LLMError(f"抽取失败 {file_label}: {last_err}")
