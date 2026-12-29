"""FDS 有两种独立设备。只按完整设备名修正旧分类，不把附件归入整机。"""
import re

LINE = "FDS 摩擦线"
DRILL = "FDS 自流钻"
NAMES = {
    LINE: ("fds摩擦线", "摩擦线", "fds摩擦线系统"),
    DRILL: ("fds自流钻", "自流钻", "fds自流钻系统", "自流钻系统", "fds自流钻(flowdrillscrew)",
            "flowdrillscrew", "flowdrillscrews", "fdsflowdrillscrew"),
}


def device(text):
    key = "".join(str(text or "").lower().split())
    return next((cat for cat, names in NAMES.items() if key in names), None)


def category_sql(name, category):
    # 同时兼容只读路演库和归一化错误的旧报价，不改写原表。
    key = f"LOWER(REPLACE(REPLACE({name},' ',''),'　',''))"
    cases = " ".join(f"WHEN {key} IN {names} THEN '{cat}'" for cat, names in NAMES.items())
    return f"CASE {cases} ELSE {category} END"


QUERY = re.compile(r"(?<![a-z0-9])(?:fds\s*)?(?:摩擦线|自流钻(?:\s*\(flow\s*drill\s*screws?\))?|flow\s*drill\s*screws?)(?:系统)?(?![a-z0-9])", re.I)
BARE = re.compile(r"(?:请问|查询|查一下|查|搜一下|搜)?\s*fds\s*(?:的)?(?:各家报价对比|最低成交价是多少|价格区间是多少|价格|报价|单价|多少钱|明细|历史报价|成交价)?[?？。]*", re.I)
