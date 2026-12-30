"""Add the local Excel handlers to a demo engine made by sync_python.py."""
import ast
import hashlib
import json
from pathlib import Path
import sys


def _definitions(source, names, *, web=False):
    """Extract only named module-level definitions without FastAPI registrations."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    parts = {}
    for item in tree.body:
        if isinstance(item, (ast.ClassDef, ast.FunctionDef)):
            key = item.name
        elif isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name):
            key = item.targets[0].id
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            key = item.target.id
        else:
            continue
        line = item.lineno
        if not web and getattr(item, "decorator_list", None):
            line = item.decorator_list[0].lineno
        parts[key] = "".join(lines[line - 1:item.end_lineno])
    return "\n".join(parts[k] for k in names.split())


def _prompt(source, function):
    tree = ast.parse(_definitions(source, function))
    call, = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "chat_json"]
    arg = call.args[0]
    if isinstance(arg, ast.Name):
        arg, = [n.value for n in ast.walk(tree) if isinstance(n, ast.Assign)
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == arg.id]
    return ast.literal_eval(arg)


def _replays(engine, forms):
    """Bind preset answers to the exact offline options, never real uploads."""
    catalog = json.loads((engine.parent / "worker/rfq.json").read_bytes())
    result = {}
    for i in range(1, len(forms) + 1):
        name = f"forms-{i}"
        entry = catalog[name]
        payload = {key: entry[key] for key in ("catalog", "requests")}
        items = []
        for row in payload["requests"]:
            line = row["line"]
            choice = entry["correct"][str(line)]
            if type(choice) is not int or choice not in row["options"]:
                raise ValueError(f"{name} 的预设选项不在候选范围内")
            items.append({"line": line, "choice": choice})
        user = json.dumps(payload, ensure_ascii=False)
        result[name] = {"digest": hashlib.sha256(user.encode()).hexdigest(), "items": items}
    return result


def sync(root: Path, engine: Path):
    """Generate Python modules only. Runtime dependencies are bundled separately."""
    root, engine = Path(root).resolve(), Path(engine).resolve()
    src = root / "quotes/app"
    sys.path.insert(0, str(src.parent))
    try:
        from app import demo
        from app.demo import rfq
    finally:
        sys.path.pop(0)
    if Path(demo.__file__).resolve().parent != src / "demo":
        raise ValueError("请使用 COMAU 项目的 Python 环境同步清单代码")
    bundle = demo.current()
    inquiries = {bundle.files["inquiry/" + name]: f"inquiry-{i}"
                 for i, name in enumerate(demo.INQUIRIES, 1)}
    for key in rfq.FORMS:
        rfq.original(key)
    replays = _replays(engine, rfq.FORMS)
    from sync_cost import FACTOR

    def source(path):
        return (src / path).read_text(encoding="utf-8")

    def extend(path, extra):
        # Re-running sync on the same engine must not append definitions twice.
        mark = "# Workbook extensions\n"
        current = (engine / "app" / path).read_text(encoding="utf-8").split(mark)[0]
        return current.rstrip() + "\n\n" + mark + extra

    modules = {name: source(name) for name in (
        "matching/inquiry.py", "matching/equipment.py", "matching/matcher.py",
        "matching/tesla.py", "export/draft.py", "export/customer_draft.py", "demo/rfq_match.py",
    )}
    for name in ("matching", "export", "demo"):
        modules[name + "/__init__.py"] = ""
    modules["db.py"] = extend("db.py", _definitions(
        source("db.py"), "ITEM_COLUMNS QUOTE_ITEMS_SQL search_items"))
    modules["relpath.py"] = source("relpath.py")
    modules["ingestion/normalize.py"] = extend("ingestion/normalize.py", "import math, re\n" +
        _definitions(source("ingestion/normalize.py"), "_MONEY _QUANTITY _NUMBER clean_number"))
    modules["ingestion/llm_client.py"] = extend("ingestion/llm_client.py",
        _definitions(source("ingestion/llm_client.py"), "LLMError"))

    # The desktop-only Tesla review cache and network client are deliberately
    # absent. Preserve the local deterministic fallback for this workbook type.
    modules["matching/equipment.py"] = modules["matching/equipment.py"].replace(
        "use_review=True", "use_review=False")
    modules["export/draft.py"] = modules["export/draft.py"].replace(
        "def source_trace(conn, ids, data_root):",
        "def source_trace(conn, ids, data_root):\n"
        "    from .. import masking\n"
        "    if masking.is_enabled():\n"
        "        return [], None")

    form_source = source("demo/rfq.py")
    # Reuse the original unit conversion and reference checks. Pyodide cannot
    # start the desktop Node spreadsheet runtime. JS handles the cost sheets.
    edits = _definitions(form_source, "fill").split("    exe, folder = runtime()")[0]
    edits = edits[edits.index("    edits = []"):]
    modules["demo/rfq.py"] = (
        "from contextlib import closing\nfrom dataclasses import dataclass\n"
        "import openpyxl\nfrom openpyxl.utils import get_column_letter\n"
        "from ..matching.inquiry import InquiryLine\n"
        f"FORMS = {rfq.FORMS!r}\n"
        + _definitions(form_source, "COLUMNS FormLine parse")
        + "\n\ndef price_edits(lines, matches, masked):\n" + edits + "    return edits\n")
    modules["demo/presets.py"] = f"SAMPLE_FACTOR = {FACTOR!r}\nINQUIRIES = {inquiries!r}\nREPLAYS = {replays!r}\n"

    handlers = _definitions(source("web/server.py"), """
        MAX_BATCHES BATCHES FORM_META _spreadsheet _register_batch api_inquiry_upload
        api_inquiry_filled api_inquiry_draft _fill_from_draft_response
        api_inquiry_fill_from_draft api_standalone_fill_from_draft
    """, web=True)
    handlers = handlers.replace("from ..", "from app.").replace(
        "file: UploadFile = File(...)", "file: UploadFile")
    runtime = Path(__file__).with_name("workbooks.py").read_text(encoding="utf-8")
    # Reuse exactly the server's comparison logic. Both plans refer to the
    # same validated demo template. Storage is browser-local instead of SQLite.
    comparison = _definitions(source("web/server.py"), "compare_plans", web=True)
    body = comparison[comparison.index("    first, second ="):comparison.rindex("    _plan_scope()")]
    runtime += "\n\ndef compare_snapshots(a, b):\n" + body + "    return diff\n"
    prompts = {"classify": _prompt(modules["matching/matcher.py"], "_llm_categories_batch"),
               "rfq": _prompt(modules["demo/rfq_match.py"], "_choose")}
    output = {engine / "app" / path: text for path, text in modules.items()}
    output[engine / "workbooks.py"] = runtime + "\n\n" + handlers
    for path, text in output.items():
        compile(text, str(path.relative_to(engine)), "exec")
        if any(k in text for k in ("/Users/", "QUOTES_API_KEY", "urllib.request", "subprocess.")):
            raise ValueError(f"清单包包含不支持的本机依赖 {path.name}")
    for path, text in output.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (engine / "book_prompts.json").write_text(
        json.dumps(prompts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
