"""溯源路径换算：库内绝对路径 ↔ raw_data 相对路径。

source_files.path 记录的是建库机器上的绝对路径，换机器后即失效。
展示与打开一律换算成以 raw_data 为锚点的相对路径（raw_data/<项目>/...）；
反向解析仅允许落在当前 raw_data 根内，防止目录穿越。
"""
from pathlib import Path, PurePosixPath

ANCHOR = "raw_data/"
SAP_PREFIX = "SAP/"

def to_relative(path: str, sap_root=None) -> str:
    """任意来源路径 → raw_data/... 相对路径；找不到锚点时原样返回（分隔符统一为 /）。
    传入 sap_root 时，SAP 目录下的文件转为 SAP/<文件名> 风格。"""
    if not path:
        return path
    p = str(path).replace("\\", "/")
    low = p.lower()
    i = low.rfind(ANCHOR)
    while i > 0 and p[i - 1] != "/":  # 排除 xxx_raw_data/ 这类误匹配
        i = low.rfind(ANCHOR, 0, i)
    if i >= 0:
        return p[i:]
    if sap_root:
        try:
            rel = Path(path).resolve().relative_to(Path(sap_root).resolve())
            return SAP_PREFIX + rel.as_posix()
        except ValueError:
            # 兼容数据库中其他机器上的 SAP 绝对路径。
            idx = low.rfind("/sap/")
            if idx >= 0:
                return SAP_PREFIX + p[idx + len("/sap/"):]
    return p

def resolve_relative(rel: str, data_root, sap_root=None) -> Path:
    """raw_data/... 或 SAP/... → 当前机器的绝对路径；越出对应根目录则拒绝。"""
    rel = (rel or "").replace("\\", "/")
    if rel.startswith(SAP_PREFIX):
        if not sap_root:
            raise ValueError(f"SAP 目录未配置：{rel}")
        sub = rel[len(SAP_PREFIX):]
        if not sub:
            raise ValueError(f"路径不合法：{rel}")
        root = Path(sap_root).resolve()
        real = (root / PurePosixPath(sub)).resolve()
        if real != root and root not in real.parents:
            raise ValueError(f"路径越出 SAP 根目录：{rel}")
        return real
    root = Path(data_root).resolve()
    real = (root.parent / PurePosixPath(rel)).resolve()
    if real != root and root not in real.parents:
        raise ValueError(f"路径越出数据根目录：{rel}")
    return real
