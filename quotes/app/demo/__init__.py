"""只读演示包。每次生成使用全新目录，CURRENT 仅在完整校验成功后原子切换。"""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from uuid import uuid4

from ..config import ROOT

HOME = ROOT.parent / "demo"
VERSION = "quoteintel-demo-v1"
INQUIRIES = ("01-整线询价.xlsx", "02-铆接与涂胶.xlsx", "03-混合工位.xlsx")
DATABASE = "data/demo.db"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _guard(path, *, file=False):
    # resolve 会展开父目录的符号链接和 Windows 目录联接。
    if path.resolve(strict=True) != path.absolute():
        raise ValueError(f"路演路径存在重定向，已拒绝使用 {path.name}")
    if file and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError(f"路演文件必须是独立文件 {path.name}")
    return path


class Bundle:
    def __init__(self, base, expected):
        self.base = _guard(base)
        manifest = _guard(base / "manifest.json", file=True)
        if digest(manifest) != expected:
            raise ValueError("模拟数据清单不一致，请重置路演数据")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data["format"] != VERSION:
            raise ValueError("路演数据版本不同，请重置路演数据")
        self.files = data["files"]
        for key in self.files:
            self.checked(key)
        for folder in ("raw_data", "SAP", "inquiry", "contacts"):
            _guard(base / folder)
        self.samples = {self.files["inquiry/" + name] for name in INQUIRIES}
        self.database = self.checked(DATABASE)
        conn = self.connect()
        try:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("路演库检查未通过")
            for table, prefix in (("source_files", "raw_data/"), ("sap_po_files", "SAP/")):
                for path, sha in conn.execute(f"SELECT path,content_hash FROM {table}"):
                    if not path.startswith(prefix) or self.files.get(path) != sha:
                        raise ValueError("路演库包含未知来源")
        finally:
            conn.close()

    def checked(self, key):
        if key not in self.files or not key or "\\" in key or ":" in key:
            raise ValueError("仅允许访问本次生成的模拟文件")
        path = self.base / key
        if not path.is_relative_to(self.base) or ".." in path.parts:
            raise ValueError("路演路径越界")
        if digest(_guard(path, file=True)) != self.files[key]:
            raise ValueError(f"路演文件已变化，请重置路演数据 {path.name}")
        return path

    def source(self, rel):
        if not rel.startswith(("raw_data/", "SAP/")):
            raise ValueError("非法路演来源")
        return self.checked(rel)

    def connect(self):
        # 绝不调用正式库用的自动建表/迁移函数；语义兜底只读预建向量，运行时不写库。
        path = self.checked(DATABASE)
        conn = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1",
                               uri=True, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            if conn.execute("SELECT version FROM demo_identity").fetchone()[0] != VERSION:
                raise ValueError("缺少路演数据库标识")
            return conn
        except Exception:
            conn.close()
            raise

    def configure(self, cfg):
        return dict(cfg, db_path_abs=self.database, data_root_abs=self.base / "raw_data",
                    sap_root_abs=self.base / "SAP", db_path=str(self.database),
                    data_root=str(self.base / "raw_data"), sap_root=str(self.base / "SAP"),
                    query_model="", query_api_key="", query_base_url="")


def current():
    pointer = _guard(_guard(HOME) / "CURRENT", file=True)
    name, sha = pointer.read_text(encoding="ascii").split()
    if not re.fullmatch("set-[0-9a-f]{12}", name):
        raise ValueError("无法定位路演数据包")
    return Bundle(HOME / name, sha)


def rebuild():
    from .generate import populate
    HOME.mkdir(exist_ok=True)
    _guard(HOME)
    pointer = HOME / "CURRENT"
    if pointer.exists():
        _guard(pointer, file=True)
    folder = HOME / ("set-" + uuid4().hex[:12])
    folder.mkdir()
    populate(folder)
    files = {path.relative_to(folder).as_posix(): digest(path)
             for path in folder.rglob("*") if path.is_file()}
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps({"format": VERSION, "files": files},
                                    ensure_ascii=False, indent=2), encoding="utf-8")
    sha = digest(manifest)
    bundle = Bundle(folder, sha)
    with tempfile.NamedTemporaryFile("w", dir=HOME, encoding="ascii", delete=False) as tmp:
        tmp.write(f"{folder.name} {sha}\n")
    os.replace(tmp.name, pointer)
    return bundle


def reseal(bundle=None):
    """离线更新 demo.db（如预建 item_vectors）后重算清单哈希并原子更新 CURRENT。"""
    pointer = _guard(_guard(HOME) / "CURRENT", file=True)
    folder = (bundle.base if bundle is not None
              else _guard(HOME / pointer.read_text(encoding="ascii").split()[0]))
    manifest = _guard(folder / "manifest.json", file=True)
    old_manifest = manifest.read_bytes()
    data = json.loads(old_manifest.decode("utf-8"))
    if data.get("format") != VERSION:
        raise ValueError("路演数据版本不同，请重置路演数据")
    for suffix in ("-wal", "-shm", "-journal"):
        if (folder / (DATABASE + suffix)).exists():
            raise ValueError(f"路演库存在未清理的伴随文件：{DATABASE}{suffix}")
    data["files"][DATABASE] = digest(_guard(folder / DATABASE, file=True))
    try:
        manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        sha = digest(manifest)
        sealed = Bundle(folder, sha)
    except Exception:
        manifest.write_bytes(old_manifest)
        raise
    with tempfile.NamedTemporaryFile("w", dir=HOME, encoding="ascii", delete=False) as tmp:
        tmp.write(f"{folder.name} {sha}\n")
    os.replace(tmp.name, pointer)
    return sealed
