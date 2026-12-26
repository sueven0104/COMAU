"""路演增强样表与原格式回填。新表独立于可重置的模拟账本。"""
import base64
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess

import openpyxl
from openpyxl.utils import get_column_letter

from . import _guard
from ..matching.inquiry import InquiryLine

HOME = Path(__file__).with_name("forms")
FORMS = json.loads((HOME / "manifest.json").read_text(encoding="utf-8"))
COLUMNS = {
    "product": ("设备描述", "设备名称", "Cost detail description", "Equipment"),
    "spec": ("规格型号", "技术要求", "Specification", "Scope / rating"),
    "qty": ("数量", "需求量", "Quantity", "Qty"),
    "brand": ("品牌", "指定品牌", "Make", "Brand"),
    "unit": ("单位", "UoM", "Unit"),
    "price": ("单价（万元）", "未税单价（元）", "Unit price", "Rate (CNY)"),
    "ref": ("报价索引", "Quote ref."),
}


@dataclass
class FormLine(InquiryLine):
    sheet: str = ""
    price_cell: str = ""
    ref_cell: str = ""
    scale: int = 1


def original(key):
    path = _guard(HOME / FORMS[key], file=True)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != key:
        raise ValueError("模拟空表校验失败")
    return data


def parse(stream):
    fields = {name: key for key, names in COLUMNS.items() for name in names}
    lines = []
    with closing(openpyxl.load_workbook(stream, read_only=True, data_only=True)) as book:
        for ws in book:
            mapping = None
            for n, row in enumerate(ws.values, 1):
                if not mapping:
                    header = {fields[v]: i for i, v in enumerate(row) if v in fields}
                    if len(header) == len(COLUMNS):
                        mapping = header
                        scale = 10000 if "万元" in row[header["price"]] else 1
                    continue
                if not row[mapping["product"]]:
                    continue
                values = {k: row[mapping[k]] for k in ("product", "spec", "brand", "qty", "unit")}
                if not all(values.values()) or values["qty"] <= 0:
                    raise ValueError("缺少必填项")
                lines.append(FormLine(n, **values, sheet=ws.title, scale=scale,
                                      price_cell=get_column_letter(mapping["price"]+1) + str(n),
                                      ref_cell=get_column_letter(mapping["ref"]+1) + str(n)))
            if not mapping:
                raise ValueError("模拟清单缺少表头")
    return lines


def runtime():
    root = Path.home() / ".cache/codex-runtimes/codex-primary-runtime"
    pointer = root / "selected-framework"
    if pointer.is_file():
        root = Path(pointer.read_text(encoding="utf-8").strip())
    folder = root / "dependencies/node"
    exe = folder / "bin" / ("node.exe" if os.name == "nt" else "node")
    if not exe.is_file() or not (folder / "node_modules/@oai/artifact-tool").is_dir():
        raise FileNotFoundError("未找到表格运行环境")
    return exe, folder


def _cost_materials(conn, masked):
    """配套件也按本次路演库取价。未匹配时保留空值，不以零元替代。"""
    from .rfq_match import _eligible
    from .. import masking

    rates = {}
    for group in _eligible(conn):
        row = group[0]
        model = row["model"]
        if model not in ("PLC32", "CB15", "RC210", "SC16", "LG8") or "加强型" in row["spec"]:
            continue
        rates[model] = {
            "price": masking.mask_price(row["unit_price"]) if masked else row["unit_price"],
            "ref": "Masked" if masked else f"Q-{row['id']:04d}",
        }
    return rates


class EstimateMismatch(ValueError):
    """工作簿重算和已展示的报价不一致，禁止下载旧的结果。"""


def fill(key, lines, matches, masked, *, conn=None, preview=False, settings=None):
    edits = []
    for line, match in zip(lines, matches, strict=True):
        if match.suggested_price is None:
            continue
        if match.currency != "CNY" or len(match.quote_item_ids) != 1:
            raise ValueError("不支持跨币种或无唯一来源的回填")
        ref = "Q-" + str(match.quote_item_ids[0]).zfill(4) if not masked else "Masked"
        edits.append([line.sheet, line.price_cell, round(match.suggested_price / line.scale, 6),
                      line.ref_cell, ref])
    exe, folder = runtime()
    payload = {"template": base64.b64encode(original(key)).decode("ascii"), "edits": edits,
               "preview": preview, "settings": settings}
    if conn is not None:
        qty_column = {"CN01": "G", "CN02": "G", "EN01": "I", "EN02": "D"}
        project = FORMS[key].split("_")[0]
        items = [{"tab": ln.sheet, "price": ln.price_cell, "ref": ln.ref_cell,
                  "scale": ln.scale, "product": ln.product, "qty": ln.qty,
                  "quantity": qty_column[project] + str(ln.row_index)} for ln in lines]
        payload["estimate"] = {"project": project, "items": items,
                               "materials": _cost_materials(conn, masked), "masked": masked}
    # 每次独立处理一个批次。通过管道传送数据，不在日志、命令行或临时目录落价格。
    result = subprocess.run(
        [str(exe), str(Path(__file__).with_name("fill.mjs")), str(folder)],
        input=json.dumps(payload).encode(), capture_output=True, check=True, timeout=45,
        env={k: v for k, v in os.environ.items() if not k.startswith(("QUOTES_", "NODE_"))},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if preview:
        return json.loads(result.stdout)
    if result.stdout in (b"estimate-mismatch", b"invalid-settings"):
        raise EstimateMismatch()
    if not result.stdout.startswith(b"PK"):
        raise ValueError("未生成有效的 Excel 文件")
    return result.stdout
