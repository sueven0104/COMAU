"""Rebuild the browser's read-only Python query engine from the COMAU checkout.

Called by build_site.py with the COMAU root and a fresh staging directory.
Only demo.current() provides input data. No environment files or production DBs.
"""
import ast
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import tokenize
from contextlib import closing

SITE = Path(sys.argv[2]).resolve()
ENGINE = SITE / "engine"
ROOT = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else
        next(p for p in SITE.parents if (p / "quotes/app/demo/__init__.py").is_file()))
SOURCE = ROOT / "quotes/app"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SOURCE.parent))

from app import db, demo
from app.query import chat, selection
from app.ingestion.normalize import CATEGORY_ALIASES, SEED_CATEGORIES, SUPPLIER_ALIASES


def excerpt(module, names):
    """Select query-only definitions and fail if upstream changes the interface."""
    code = (SOURCE / module).read_text(encoding="utf-8")
    lines = code.splitlines(keepends=True)
    definitions = {}
    for node in ast.parse(code).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            key = node.name
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
        else:
            continue
        definitions[key] = "".join(lines[node.lineno - 1:node.end_lineno])
    return "\n".join(definitions[k] for k in names.split())


def model_prompts():
    prompts = {
        "intent": chat.SYSTEM_INTENT.format(types="、".join(selection.TARGETS), vocab="{vocab}"),
        "review": chat.SYSTEM_RELEVANCE,
        "answer": chat.SYSTEM_ANSWER,
    }
    for op, func in (("expand", "_keyword_fallback"), ("category", "_category_fallback")):
        tree = ast.parse(excerpt("query/chat.py", func))
        call, = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and n.func.attr == "chat_json"]
        prompts[op] = ast.literal_eval(call.args[0])
    return prompts


def query_modules():
    modules = {name: (SOURCE / name).read_text(encoding="utf-8") for name in (
        "fds.py", "timer.py", "pricing.py", "supplier_search.py", "masking.py",
        "query/chat.py", "query/free.py", "query/retriever.py", "query/home.py",
        "query/selection.py",
    )}
    for name in ("__init__.py", "query/__init__.py", "ingestion/__init__.py"):
        modules[name] = ""
    modules["ingestion/normalize.py"] = (
        f"SEED_CATEGORIES = {SEED_CATEGORIES!r}\nCATEGORY_ALIASES = {CATEGORY_ALIASES!r}\n"
        "SUPPLIER_ALIASES = {}\n")
    modules["ingestion/llm_client.py"] = "import json, re\n" + excerpt(
        "ingestion/llm_client.py", "parse_json_loose")
    modules["db.py"] = "from . import fds\n" + excerpt("db.py", "QUOTE_TAX_SQL ALL_ITEMS_SQL")
    modules["contacts.py"] = (
        "from collections import defaultdict\nimport json, re\nfrom . import masking, supplier_search\n"
        + excerpt("contacts.py", "norm EMAIL PRICE CONTACT VENDOR FILLER SUBJECT_PREFIX "
                  "SUBJECT_SUFFIX PAGE _category_fallback_terms lookup"))
    # This demo has no embedding service configured. Keep the original disabled
    # semantic_search branch, without the indexing CLI, NumPy or the vector table.
    embeddings = (SOURCE / "query/embeddings.py").read_text(encoding="utf-8")
    modules["query/embeddings.py"] = (
        "import json, logging, math\nfrom .. import db\nfrom . import retriever\n_np = None\n"
        + embeddings[embeddings.index("log = logging."):embeddings.index("def main(")])
    modules["relpath.py"] = "from pathlib import Path\n" + excerpt(
        "relpath.py", "ANCHOR SAP_PREFIX to_relative")
    route = excerpt("web/server.py", "ChatIn _RECENT_SCOPES _SCOPE_LOCK _save_scope "
                    "_raw_scope _directory _public_result")
    modules["routes.py"] = '''from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3
import threading
from typing import Literal
from uuid import uuid4
from . import contacts, masking
from .query import chat as chat_mod
from .relpath import to_relative

CFG = {"db_path_abs": Path(__file__).resolve().parents[1] / "demo.db", "sap_root_abs": None}
_conn = None


def get_conn():
    global _conn
    if _conn is None:
        path = CFG["db_path_abs"]
        con = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        if con.execute("SELECT version FROM demo_identity").fetchone()[0] != "quoteintel-demo-v1":
            con.close()
            raise ValueError("缺少路演数据库标识")
        _conn = con
    return _conn


def HTTPException(status, detail):
    return ValueError(detail)


''' + route.replace("class ChatIn(BaseModel):", "@dataclass\nclass ChatIn:")
    for name, code in modules.items():
        # Local comments include examples from internal imports.
        tokens = tokenize.generate_tokens(io.StringIO(code).readline)
        clean = tokenize.untokenize(t._replace(string="") if t.type == tokenize.COMMENT
                                    else t for t in tokens)
        clean = "\n".join(line.rstrip() for line in clean.splitlines()).strip() + "\n"
        compile(clean, name, "exec")
        yield name, clean


COLUMNS = {
    "demo_identity": "version",
    "source_files": "id path",
    "quote_items": ("id source_file_id project_code item_project supplier category product_name "
                    "spec brand model qty unit unit_price currency tax_included price_status "
                    "quote_date terms source_location confidence needs_review created_at"),
    "sap_po_files": "id path",
    "sap_po_items": ("id sap_file_id row_no purchase_order po_item material material_desc "
                     "manufacturer manufacturer_part_no wbs_element po_qty order_unit vendor_name "
                     "po_date net_price order_value currency category"),
    "supplier_contacts": ("id company_name contact_name phone brand product agency_raw remarks "
                          "emails_json review_flags_json row_no content_hash"),
    "demo_sap_quotes": "sap_id quote_id",
}


def require_demo(bundle, conn):
    for row in conn.execute("SELECT * FROM supplier_contacts"):
        if (bundle.files.get("contacts/" + row["source_file"]) != row["content_hash"]
                or not row["company_name"].endswith("（模拟）")
                or not row["contact_name"].startswith("模拟")
                or not row["phone"].startswith("000-")
                or any(not e["address"].endswith(".example") for e in json.loads(row["emails_json"]))):
            raise ValueError("通讯录不符合模拟数据规则")
    for row in conn.execute(db.ALL_ITEMS_SQL):
        if (not row["supplier"].endswith("（模拟）")
                or row["source_path"] not in bundle.files
                or not re.fullmatch(r"[A-Z]+", row["item_project"] or row["project_code"])):
            raise ValueError("非模拟报价或订单")


def copy_database(bundle, dest):
    # Build a fresh DB from selected columns. Never copy deleted pages, source
    # email bodies, original workbook records, supplier aliases or vectors.
    with closing(bundle.connect()) as src, closing(sqlite3.connect(dest)) as out:
        require_demo(bundle, src)
        with out:
            for name, columns in COLUMNS.items():
                fields = columns.split()
                schema = {x["name"]: x for x in src.execute(f"PRAGMA table_info({name})")}
                specs = [f"{k} {schema[k]['type']}" + (" PRIMARY KEY" if schema[k]["pk"] else "")
                         for k in fields]
                out.execute(f"CREATE TABLE {name} ({', '.join(specs)})")
                rows = src.execute(f"SELECT {','.join(fields)} FROM {name} ORDER BY rowid")
                out.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(fields))})", rows)
            out.execute("CREATE INDEX idx_items_category ON quote_items(category)")
            out.execute("CREATE INDEX idx_items_supplier ON quote_items(supplier)")
            out.execute("CREATE INDEX idx_sap_items_split ON sap_po_items "
                        "(sap_file_id, purchase_order, po_item, currency)")
        sql = f"SELECT * FROM ({db.ALL_ITEMS_SQL}) ORDER BY uid"
        if list(map(tuple, src.execute(sql))) != out.execute(sql).fetchall():
            raise ValueError("导出前后可检索的明细不一致")
        if out.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("导出的模拟库损坏")


def main():
    bundle = demo.current()
    modules = dict(query_modules())
    prompts = json.dumps(model_prompts(), ensure_ascii=False, indent=2) + "\n"
    with closing(bundle.connect()) as conn:
        cats, suppliers, projects = chat._vocabulary(conn)
    vocabulary = json.dumps({"categories": cats, "suppliers": suppliers, "projects": projects},
                            ensure_ascii=False, indent=2) + "\n"
    with tempfile.TemporaryDirectory(dir=ENGINE) as tmp:
        db_file = Path(tmp) / "demo.db"
        copy_database(bundle, db_file)
        data = db_file.read_bytes() + ("".join(modules.values()) + prompts + vocabulary).encode()
        if any(name.encode() in data for name in SUPPLIER_ALIASES) or any(
                marker in data for marker in (b"/Users/", b"QUOTES_API_KEY", b"sk-proj-")):
            raise ValueError("拒绝导出正式环境信息")
        for name, text in modules.items():
            target = ENGINE / "app" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        (ENGINE / "prompts.json").write_text(prompts, encoding="utf-8")
        (ENGINE / "vocabulary.json").write_text(vocabulary, encoding="utf-8")
        db_file.replace(ENGINE / "demo.db")
    print(f"{bundle.base.name}: {len(modules)} modules; read-only demo.db verified")


if __name__ == "__main__":
    main()
