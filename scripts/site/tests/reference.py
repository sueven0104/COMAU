"""Local /api/chat reference responses for parity.mjs. Always use the sealed demo."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]) / "quotes"))
os.environ.update(QUOTEINTEL_WEB_MODE="demo", QUOTES_LOG_LEVEL="ERROR")
from app.web import server
from app.ingestion.llm_client import parse_json_loose

from parity_checks import prepare

assert server.DEMO
snapshot = prepare(server.get_conn())


class Replay:
    """Use the same text responses in both runtimes, recording the actual prompts."""
    has_embed = False

    def __init__(self, replies):
        self.steps = list(replies.items())
        self.calls = []

    def chat(self, system, user):
        op, response = self.steps[len(self.calls)]
        text = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
        self.calls.append(dict(op=op, system=system, user=user, text=text))
        return text

    def chat_json(self, system, user):
        return parse_json_loose(self.chat(system, user))


cases = []


def case(question, *, replies=None, masked=False, **filters):
    client = Replay(replies or {})
    server.get_query_llm = lambda: client
    if masked != server.masking.is_enabled():
        server.api_masking_toggle(server.MaskIn(enabled=masked))
    body = dict(question=question, **filters)
    result = server.api_chat(server.ChatIn(**body))
    assert len(client.calls) == len(client.steps), question
    cases.append(dict(body={**body, "masked": masked}, calls=client.calls, result=result))
    return result


# Check the whole set including equal-date ordering, independent of the model.
first = case("弧焊明细")
second = case("弧焊明细", page=1)
assert first["overview"]["statuses"] == {"本次报价": 14, "成交价": 14}
assert len(first["citations"]) == 24 and len(second["citations"]) == 4
assert len({r["key"] for r in first["citations"] + second["citations"]}) == 28
assert case("Arc Welding 明细")["citations"] == first["citations"]
assert case("弧焊成交价明细")["matched_count"] == 14
case("原问题「弧焊明细」，保留查询对象和规格，改问：价格区间是多少？")
mig = case("品名「自动MIG焊机」报价")["citations"]
assert [r["unit_price"] for r in mig] == [47800, 49179.51, 45015.65, 42889.8]
assert all(r["source_location"] and server.DEMO.source(r["source_path"]) for r in mig)
case("品名「接近开关」规格「BES M12MI-PSC40B-S04G」明细")
assert case("品名「不存在的测试设备」报价")["matched_count"] == 0
case("2026年AURORA七轴报价明细")
scope = dict(project="AURORA", category="7-Axis")
case("AURORA 七轴 各家报价对比？", **scope)
case("AURORA 七轴 最低成交价是多少？", status="成交价", **scope)
case("AURORA 七轴 成交价明细", status="成交价", **scope)
case("七轴价格区间是多少？")
case("七轴最新价格")
assert "摩擦线" in case("FDS")["answer"]
case("FDS 摩擦线")
case("FDS 自流钻")
case("Timer")

# Directory routing, pagination, mixed intent, history and follow-up.
case("铆接枪")
contacts = case("弧焊供应商")
assert contacts["more"] and contacts["history"]["item_count"] == 5
case("弧焊供应商", directory_page=1, directory_version=contacts["version"])
case("那邮箱呢？", mode="directory", directory_company=contacts["suppliers"][0]["company"],
     directory_version=contacts["version"])
case("供应商有哪些？", mode="directory", category="Roller bed 滚床")
assert case("滚床供应商联系方式和报价")["choose"]

# The bare question “弧焊” requires model calls. Use synthetic replies for each stage.
intent = dict(categories=["Arc Welding"], purchase_type="不限", metrics=["table"])
review = dict(matched=[1, 3, 4, 5, 6, 7, 8, 10, 11, 12],
              excluded=[{"row": 2, "reason": "配件"}], bundled=[9], uncertain=list(range(13, 25)))
answer = "测试回放。\n建议价为参考，需人工确认。"
model = case("弧焊", replies=dict(intent=intent, review=review, answer=answer))
s = model["selection"]
assert (model["matched_count"], s["candidates"], s["kept"], s["shown"]) == (28, 24, 10, 8)
case("弧焊", raw_id=s["raw_id"])
case("弧焊", raw_id=s["raw_id"], page=1)
case("弧焊", replies=dict(intent={**intent, "keyword": "弧焊"},
                         review={"matched": [1, 2]}, answer=answer))
case("弧焊", replies=dict(intent={"keyword": "模拟查无此词"}, expand={"terms": []},
                         category={"categories": ["Arc Welding"]}, review=review, answer=answer))

# Verify masked source visibility, directory follow-up and switching back to normal prices.
masked = case("品名「自动MIG焊机」报价", masked=True)
assert all("source_path" not in row for row in masked["citations"])
assert masked["citations"][0]["unit_price"] == 47800 * .86
private = case("弧焊供应商", masked=True)
case("那邮箱呢？", masked=True, mode="directory",
     directory_company=private["suppliers"][0]["ref"])
case("弧焊", masked=True, replies=dict(intent=intent, review=review, answer=answer))
case("弧焊明细")

print(json.dumps(dict(snapshot=snapshot, cases=cases), ensure_ascii=False))
