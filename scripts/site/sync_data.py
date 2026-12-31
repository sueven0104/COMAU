"""Materialize the read-only desktop metadata, coverage and source previews."""
import ast
from contextlib import closing
from functools import lru_cache
import json
import logging
from pathlib import Path
from types import FunctionType, SimpleNamespace

from app import db, demo
from app.query import home
from app.relpath import to_relative
from app.web import preview


def _api(root, bundle, conn):
    # Run just the desktop endpoint bodies. Importing the FastAPI server would
    # load .env, change global masking state and configure desktop logging.
    path = root / "quotes/app/web/server.py"
    wanted = {"api_meta", "api_files", "api_coverage", "_environment_info"}
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    tree.body = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name in wanted]
    if {f.name for f in tree.body} != wanted or len(tree.body) != len(wanted):
        raise ValueError("路演需要的本地查询接口已变更，请核对站点构建脚本")
    for fn in tree.body:
        fn.decorator_list = []
    ns = dict(__name__="app.web.server", __package__="app.web", db=db, demo=demo,
              chat_mod=SimpleNamespace(home=home), Path=Path, to_relative=to_relative,
              logger=logging.getLogger(__name__), get_conn=lambda: conn,
              MODE="demo", DEMO=bundle, CFG=bundle.configure({}))
    exec(compile(tree, str(path), "exec"), ns)
    return SimpleNamespace(**{key: ns[key] for key in wanted})


def _previews(conn, sources):
    # Full-mode openpyxl closes the archive on load. With rows sorted by source
    # we can reuse one in-memory workbook without changing preview's globals.
    @lru_cache(maxsize=1)
    def load(path, **kwargs):
        return preview.load_workbook(path, **dict(kwargs, read_only=False))

    excerpt = FunctionType(preview.excel_excerpt.__code__, dict(vars(preview), load_workbook=load))
    items = {}
    for row in conn.execute(f"SELECT * FROM ({db.ALL_ITEMS_SQL}) ORDER BY source_path, uid"):
        path = sources[row["source_path"]]
        data = excerpt(path, row)
        if data:
            items[row["uid"]] = data
    return items


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                               allow_nan=False) + "\n", encoding="utf-8")


def sync(root: Path, public: Path):
    """Export just the verified demo package. The target is a fresh staging tree."""
    if Path(demo.__file__).resolve().parent != root.resolve() / "quotes/app/demo":
        raise ValueError("请从当前 COMAU 工作区加载路演代码")
    bundle = demo.current()
    folder = public / "data"
    folder.mkdir(parents=True, exist_ok=True)
    with closing(bundle.connect()) as conn:
        if not conn.execute("PRAGMA query_only").fetchone()[0]:
            raise ValueError("路演库必须以只读方式打开")
        api = _api(root, bundle, conn)
        meta, files = api.api_meta(), api.api_files()
        meta["category_labels"] = dict(sorted(meta["category_labels"].items()))
        index = dict(meta=meta, files=files, environment=api._environment_info(), bundle=bundle.base.name)
        coverage = {
            project: {cat: api.api_coverage(project or None, cat or None)
                      for cat in ["", *meta["categories"]]}
            for project in ["", *meta["projects"]]
        }
        sources = {}
        for entry in files["files"]:
            rel = entry["path"]
            source = bundle.source(rel)
            dest = folder / "sources" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(source.read_bytes())
            if demo.digest(dest) != bundle.files[rel]:
                raise ValueError("模拟凭证在构建期间发生变化")
            sources[rel] = dest
        previews = _previews(conn, sources)
    _write(folder / "index.json", index)
    _write(folder / "coverage.json", coverage)
    _write(folder / "preview.json", previews)
    print(f"{bundle.base.name}: {sum(map(len, coverage.values()))} scopes, "
          f"{len(sources)} sources, {len(previews)} previews")
