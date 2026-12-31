"""Package the shared cost model for the offline Python worker."""
from io import StringIO
from pathlib import Path
import tokenize

from sync_workbooks import _definitions


def _replace(text, anchor, replacement):
    if text.count(anchor) != 1:
        raise ValueError(f"成本测算代码已更新，请核对站点适配：{anchor[:48]}")
    return text.replace(anchor, replacement)


def _between(text, start, end, replacement):
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError(f"成本测算代码已更新，请检查 {start} 至 {end} 的适配")
    return text[:text.index(start)] + replacement + text[text.index(end):]


def _plans(source):
    # Reuse the summary, snapshot and full comparison. Browser storage replaces
    # the desktop SQLite database and owns the scoping of each local demo.
    save = _definitions(source, "save_plan")
    save = _replace(save, "def save_plan(scope: str, ", "def snapshot_for(")
    save = save[:save.index("    with closing(_connect())")] + '    return {"summary": summary, **snapshot}\n'
    compare = _definitions(source, "compare_plans")
    compare = _between(compare, "def compare_plans(", "    ra, rb =", "def compare_snapshots(a, b):\n")
    return ("import time\nfrom uuid import uuid4\n"
            "from .engineering import COMPLEXITY_FACTORS\nfrom .presets import V13_ROWS\n\n"
            + save + "\n" + compare)


def _exporter(source):
    # Only the generated demo workbook is available to the worker. Keep the
    # actual cell patches and formula/cache calculations from the desktop.
    source = source[source.index("from __future__ import annotations"):]
    source = _replace(source, "from ..config import ROOT", "from .template import template_bytes")
    source = _between(source, "TEMPLATE_CANDIDATES =", "def _col_idx(", "")
    source = source.replace("VOLVO", "原项目")
    return _between(source, "def export_v13_xlsm(", "    with ZipFile(src_path,",
                    "def export_v13_xlsm(result):\n    src_path = BytesIO(template_bytes())\n"
                    "    out = BytesIO()\n")


def _api(server):
    handlers = _definitions(server, """
        api_cost_presets api_cost_parse_list api_cost_from_batch _validate_cost_totals
        api_cost_calculate api_cost_seed_bottomup api_cost_export_v13 api_cost_plans_save
    """, web=True).replace("from ..", "from app.")
    handlers = _replace(handlers, "file: UploadFile = File(...)", "file: UploadFile")
    handlers = _replace(handlers, "rfq.original(form)", 'meta["original"]')
    handlers = _replace(handlers, "cost_plans.save_plan(_cost_plan_scope(), ", "cost_plans.snapshot_for(")
    handlers = _replace(handlers, "_Cost_Summary_V13.xlsm", "_Cost_Summary_V13.xlsx")
    handlers = _replace(handlers, "application/vnd.ms-excel.sheet.macroEnabled.12",
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    handlers = _replace(handlers, "导出原版 V13 失败", "导出 V13 路演版失败")
    return Path(__file__).with_name("cost_hub.py").read_text(encoding="utf-8") + "\n\n" + handlers


def sync(root: Path, engine: Path):
    src = root / "quotes/app/cost"
    dest = engine / "app/cost"
    dest.mkdir(parents=True, exist_ok=True)
    modules = {name: (src / name).read_text(encoding="utf-8") for name in
               ("__init__.py", "engineering.py", "engine.py", "parser.py", "presets.py")}
    modules["plans.py"] = _plans((src / "plans.py").read_text(encoding="utf-8"))
    modules["v13_export.py"] = _exporter((src / "v13_export.py").read_text(encoding="utf-8"))
    modules["site.py"] = _api((src.parent / "web/server.py").read_text(encoding="utf-8"))

    # Retain the numeric demo presets, without identifiers from the original
    # projects in their captions or source annotations.
    modules["presets.py"] = _replace(modules["presets.py"],
        "基于 UB SUB / BS / ML / RPC 4 包实绩加权均值", "基于焊装项目历史成本的加权均值")
    modules["presets.py"] = _replace(modules["presets.py"],
        "基于 7 个动力总成项目（VOLVO/FCA/GEELY/GETRAG/JF/JMH）实绩均值", "基于动力总成项目历史成本均值")
    for name, code in modules.items():
        tokens = tokenize.generate_tokens(StringIO(code).readline)
        clean = tokenize.untokenize(t._replace(string="") if t.type == tokenize.COMMENT else t for t in tokens)
        clean = "\n".join(line.rstrip() for line in clean.splitlines()).strip() + "\n"
        compile(clean, name, "exec")
        if any(k in clean for k in ("raw_data", "UB SUB", "VOLVO", "JMH", "QUOTES_API_KEY", "/Users/")):
            raise ValueError(f"请检查成本测算模块 {name} 是否含本机数据")
        (dest / name).write_text(clean, encoding="utf-8")
