"""Spot-welding controllers. 焊机 is also a substring of 点焊机器人."""
import re

_MODES = ("", "自动", "人工", "手动")
_TYPES = {"钢": ("钢点焊机", "钢电焊机", "钢焊机", "钢timer"),
          "铝": ("铝点焊机", "铝电焊机", "铝焊机", "铝timer"),
          "": ("焊机", "点焊机", "timer", "weldtimer", "焊机一拖一")}
QUERY = re.compile(
    r"(?<![a-z0-9])(?P<mode>自动|人工|手动)?(?P<metal>[钢铝]?)s*"
    r"(?:(?:点|电)?焊机|(?:welds*)?timer)(?!器人|群控|控制器|配件|线缆|管线包|[a-z0-9])", re.I)


def names(match):
    mode, metal = match.group("mode", "metal")
    return tuple(m + name for m in _MODES if not mode or m == mode
                 for key, words in _TYPES.items() if not metal or key == metal
                 for name in words)


def device(text):
    return QUERY.fullmatch("".join(str(text or "").split()))


def compatible(request, candidate):
    # A generic RFQ must be clarified before recommending a single price.
    return bool(request["metal"]) and "".join((candidate or "").lower().split()) in names(request)
