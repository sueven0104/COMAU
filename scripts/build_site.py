#!/usr/bin/env python3
"""Build a standalone Sites bundle from the desktop application and sealed demo."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "scripts/site"
OUTPUT = ROOT / "outputs/quoteintel-site"
CHECKOUT = ROOT / "sites/quoteintel-roadshow"
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "quotes"), str(ADAPTER)]
os.environ["QUOTEINTEL_WEB_MODE"] = "demo"


def run(args, cwd, **options):
    env = {k: v for k, v in os.environ.items() if not k.startswith("QUOTES_")}
    env.update(COMAU_ROOT=str(ROOT), PYTHONDONTWRITEBYTECODE="1", QUOTEINTEL_WEB_MODE="demo")
    modules = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules"
    if modules.exists():
        env.setdefault("NODE_PATH", str(modules))
    return subprocess.run(args, cwd=cwd, env=env, check=True, **options)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dependencies(dest):
    # Use an existing installation only if the lock and the installed modules agree.
    for prior in (CHECKOUT, OUTPUT):
        lock = prior / "package-lock.json"
        modules = prior / "node_modules"
        if not lock.is_file() or sha(lock) != sha(dest / lock.name) or not modules.is_dir():
            continue
        deps = json.loads((dest / "package.json").read_bytes())["devDependencies"]
        if all((modules / name / "package.json").is_file() and
               json.loads((modules / name / "package.json").read_bytes())["version"] == version
               for name, version in deps.items()):
            shutil.copytree(modules, dest / "node_modules", symlinks=True)
            return
    run(["npm", "ci", "--no-audit", "--no-fund"], dest)


def generate(dest):
    import sync_cost, sync_cost_hub, sync_data, sync_frontend, sync_login, sync_workbooks, spreadsheets, site_v13
    from app import demo
    current = sha(demo.HOME / "CURRENT")
    for folder in ("template", "tests"):
        src = ADAPTER / folder
        for path in src.rglob("*"):
            if path.is_symlink() or path.name in (".git", "node_modules", ".env") or path.name.startswith(".env."):
                raise ValueError(f"拒绝发布未授权文件 {path.name}")
        shutil.copytree(src, dest if folder == "template" else dest / "tests",
                        dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    run([sys.executable, "-B", str(ADAPTER / "sync_python.py"), str(ROOT), str(dest)], ROOT)
    sync_login.sync(ROOT, dest)
    sync_frontend.sync(ROOT, dest / "public")
    sync_data.sync(ROOT, dest / "public")
    sync_cost.sync(ROOT, dest)
    sync_workbooks.sync(ROOT, dest / "engine")
    sync_cost_hub.sync(ROOT, dest / "engine")
    site_v13.sync(ROOT, dest / "engine")
    spreadsheets.bundle(dest / "engine")
    if current != sha(demo.HOME / "CURRENT"):
        raise RuntimeError("路演数据包已切换，请重新构建")
    for file in dest.rglob("*"):
        if not file.is_file():
            continue
        if file.suffix == ".db" and file != dest / "engine/demo.db":
            raise ValueError("发现非路演数据库")
        if any(s in file.read_bytes() for s in (b"/Users/", b"sk-proj-", b"BEGIN OPENSSH PRIVATE KEY", b"file:///")):
            raise ValueError(f"发布内容包含本机路径或凭据，请核对 {file.relative_to(dest)}")


def verify(dest, browser):
    for task in ["build", "validate", "test:parity", "test:home", "test:workbooks"]:
        run(["npm", "run", task], dest)
    if browser:
        for task in ["test:browser", "test:browser-workbooks", "test:browser-cost"]:
            run(["npm", "run", task], dest)


def main():
    parser = argparse.ArgumentParser(description="从本地源码生成 QuoteIntel 路演站点")
    parser.add_argument("--browser", action="store_true", help="额外执行 Chrome 端到端测试")
    args = parser.parse_args()
    if not shutil.which("node") or not shutil.which("npm"):
        raise SystemExit("构建站点需要 Node.js 和 npm")
    OUTPUT.parent.mkdir(exist_ok=True)
    if OUTPUT.is_symlink() or (OUTPUT.exists() and not (OUTPUT / ".quoteintel-build").is_file()):
        raise SystemExit(f"目录不是本脚本创建的构建产物，已保留原文件 {OUTPUT}")
    with tempfile.TemporaryDirectory(prefix=".site-", dir=OUTPUT.parent) as tmp:
        dest = Path(tmp) / "site"
        generate(dest)
        dependencies(dest)
        verify(dest, args.browser)
        worker = dest / "dist/server/index.js"
        (dest / ".quoteintel-build").write_text(sha(worker)+"\n", encoding="ascii")
        backup = Path(tmp) / "previous"
        if OUTPUT.exists():
            OUTPUT.rename(backup)
        try:
            dest.rename(OUTPUT)
        except BaseException:
            if backup.exists():
                backup.rename(OUTPUT)
            raise
    print(f"已生成并验证站点 {OUTPUT}。未更改线上版本。")


if __name__ == "__main__":
    main()
