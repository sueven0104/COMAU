"""采购对象判断与本轮筛选记录。规则处理明确的描述，模型复核候选。"""
import re
from collections import Counter

SERVICES = {
    "调试服务": r"调试|commissioning",
    "编程服务": r"编程|软件设计|programming",
    "维保服务": r"维修|维保|保养|maintenance|repair",
    "安装服务": r"安装(?!板|座|架|支架|孔)|installation",
    "培训服务": r"培训|training",
    "运输服务": r"运费|运输费|运输服务|freight",
}
PARTS = r"配件|备件|底座|控制柜|示教器|线缆|电缆|管线包|减速机|七轴|电机|spare parts?"
TARGETS = ("设备本体", "配件", *SERVICES, "整包", "不限")
ROBOT = re.compile("机器人|robot", re.I)


def _services(text):
    return [k for k, pattern in SERVICES.items() if re.search(pattern, text, re.I)]


def _package(text):
    return bool(re.search(r"含(?!税)|附带|打包|整包|[+＋]|本体[和及]|including", text, re.I)
                and not re.search("不含|未含|不包括", text))


def target_for(question, intent, robot):
    value = intent.get("purchase_type")
    if robot and not re.search(r"不含|排除|不要|除外|所有|全部|相关|分别|以及|对比.*和", question):
        services = _services(question)
        if _package(question) and services:
            return "整包"
        if services:
            return services[0]
        if re.search(PARTS, question, re.I):
            return "配件"
    if value in TARGETS:
        return value
    return "设备本体" if robot and not re.search("相关|所有|全部", question) else "不限"


def _decision(row, target, robot, part):
    if target == "不限":
        return None
    name = row.get("product_name") or ""
    spec = row.get("spec") or ""
    text = name + " " + spec
    services = _services(text)
    if robot and target in SERVICES and not ROBOT.search(text + " " + (row.get("category") or "")):
        return "其他设备"
    if _package(text) and services:
        return None if target == "整包" else "bundled"
    if target == "整包" and not _package(text):
        return "非整包"
    if target in SERVICES and (target not in services or re.search("不含|未含|不包括", text)):
        return "其他采购对象"
    if target == "配件" and part and part not in text.lower():
        return "其他采购对象"
    if target == "设备本体":
        if services and not re.search("不含|未含|不包括", text):
            if _services(name) or re.search("服务费|现场调试|服务外包|人工工时", spec):
                return services[0]
        if re.search("服务费|服务外包|人工工时", name):
            return "其他服务"
        if robot and re.search(PARTS, name, re.I):
            return "配件或附属设备"
    return None


class Selection:
    def __init__(self, target, robot, privacy, question):
        match = re.search(PARTS, question, re.I) if robot and target == "配件" else None
        self.part = match[0].lower() if match and match[0] not in ("配件", "备件") else None
        self.target, self.robot, self.privacy = target, robot, privacy
        self.raw = 0
        self.reasons = Counter()
        self.examples = {"bundled": [], "uncertain": []}
        self.review = "无候选"

    def record(self, row, reason):
        self.reasons[reason] += 1
        if reason in self.examples and len(self.examples[reason]) < 3:
            name = row.get("product_name") or "名称未注明"
            self.examples[reason].append((self.privacy.hide(name) if self.privacy else name)[:80])

    def apply(self, rows):
        for row in rows:
            self.raw += 1
            row = dict(row)
            reason = _decision(row, self.target, self.robot, self.part)
            if reason:
                self.record(row, reason)
            else:
                yield row

    def criteria(self, filters):
        parts = []
        for label, values in (("品类", filters.categories), ("项目", filters.projects),
                              ("供应商", filters.suppliers)):
            if values:
                if self.privacy and label != "品类":
                    parts.append(f"{label} {len(values)} 个（已脱敏）")
                else:
                    parts.append(label + " " + "、".join(values))
        if filters.price_status:
            parts.append(filters.price_status)
        for field, label in (("model", "型号/物料号"), ("product_name", "品名"),
                             ("spec", "规格"), ("brand", "品牌"), ("origin", "来源")):
            if getattr(filters, field):
                parts.append(label + " " + getattr(filters, field))
        if filters.date_from or filters.date_to:
            parts.append(f"{filters.date_from or '不限'} 至 {filters.date_to or '不限'}")
        if filters.keyword:
            parts.append("关键词（任一匹配） " + " / ".join(filters.keyword.split()))
        text = " · ".join(parts) or "未限定结构化条件"
        return self.privacy.hide(text) if self.privacy else text

    def report(self, route, order, eligible, candidates, kept, shown, omitted):
        reasons = {k: n for k, n in self.reasons.items() if k not in self.examples}
        return dict(target=self.target, route=route, order=order, eligible=eligible,
                    candidates=candidates, kept=kept, shown=shown, omitted=omitted,
                    review=self.review, excluded=sum(reasons.values()), reasons=reasons,
                    examples=self.examples, bundled=self.reasons["bundled"],
                    uncertain=self.reasons["uncertain"])
