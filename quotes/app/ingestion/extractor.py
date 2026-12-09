"""LLM 结构化抽取：任意格式内容 → 统一 quote_items 记录（含重试）。"""
import logging
from math import isfinite
from .llm_client import LLMError
from .normalize import validate_item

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
 "supplier_name":"本文件/邮件所属供应商，判断不出则null",
 "no_quotes_reason":"仅在明确没有报价且 items 为空时填写原因，否则 null"}
规则：
1. 价格一律转纯数字（去掉货币符号、千分位）；百分比、编号不是价格。
2. 汇总行/合计行/设计费管理费等非设备行也要抽取（product_name 写明"机械设计费"等），便于总价核对。
3. 拿不准的字段填 null，禁止编造；币种按文件注明的货币（人民币/美元/欧元）填写，未注明则填 null。
4. 品类从"已知品类"列表中选最接近的；supplier 优先从"已知供应商"列表选最接近的，都不符合才自拟。
5. 同一文件多 Sheet/多页都要覆盖，不要遗漏。
6. 若内容是图片（截图/PDF扫描页），逐张图片中的表格逐行抽取，不要遗漏；source_location 写"第N张图"。
7. 表格若含"Supplier/供应商"列：该列的值必须逐行写入 supplier 字段，不得留空或省略；
   "Brand/品牌"列写 brand。两者常不同：Brand 是设备品牌，Supplier 是供应商/代理商/采购平台。
8. 内容可能按片提供（Sheet 标题含"第k/n片"）：每片自带表头行，严格按该片表头逐列对应抽取，
   不要因内容是分片而省略任何列。
9. 表格若含"Project/项目"列：该列的值必须逐行写入 project 字段，不得留空或省略；
   Configuration/配置列写 spec，禁止把项目代号混入 spec。
10. 汇总类工作簿（如 BA汇总）的 Sheet 名本身就是品类：该 Sheet/分片所有条目的 category
    必须直接使用 Sheet 名原文（含续片标记的取主名，如"Tool (续2)"→"Tool"），
    不要翻译、不要映射到其他标准品类表。
11. 单价、行总额分别写入 unit_price、source_amount，原金额币种写入 source_currency。
    价格数值统一为基础货币单位（万元乘 10000）。没有单价但有行总额及对应数量时，
    填写 price_basis_qty 并把 unit_price 留空，由程序换算；计价基数未知时单价留空。
    不在 spec 重复写入价格。"""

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
            raw = data["items"]
            if not isinstance(raw, list):
                raise ValueError("items 必须是数组")
            for key in ("supplier_name", "email_terms", "no_quotes_reason"):
                if data.get(key) is not None and not isinstance(data[key], str):
                    raise ValueError(f"{key} 必须是文本或 null")
            if not raw and not (data.get("no_quotes_reason") or "").strip():
                raise ValueError("空明细必须明确说明没有报价的原因")
            for it in raw:
                if not isinstance(it, dict) or not any(
                    isinstance(it.get(key), str) and it[key].strip()
                    for key in ("product_name", "spec")
                ):
                    raise ValueError("每条明细必须有设备名称或规格")
                for key in ("project", "supplier", "category", "product_name", "spec",
                            "brand", "model", "unit", "quote_date", "terms", "source_location"):
                    if it.get(key) is not None and not isinstance(it[key], str):
                        raise ValueError(f"报价字段 {key} 必须是文本或 null")
            items = [validate_item(it)[0] for it in raw]
            if any(not isfinite(it[key]) for it in items for key in
                   ("unit_price", "qty", "source_amount", "price_basis_qty")
                   if it[key] is not None):
                raise ValueError("金额或数量超出可处理范围")
            log.debug("抽取 %s：原始条目 %d 条", file_label, len(items))
            return {"items": items,
                    "email_terms": data.get("email_terms"),
                    "supplier_name": data.get("supplier_name")}
        except (ValueError, LLMError, KeyError, TypeError, AttributeError) as e:
            last_err = e
            if attempt < max_tries:
                log.warning("抽取解析失败（第 %d/%d 次），重试 %s：%s",
                            attempt, max_tries, file_label, e)
            hint = f"{hint}\n\n[上次输出无法解析: {e}。请严格只输出一个合法 JSON 对象。]"
    log.error("抽取最终失败 %s（已重试 %d 次）：%s", file_label, max_tries, last_err)
    raise LLMError(f"抽取失败 {file_label}: {last_err}")
