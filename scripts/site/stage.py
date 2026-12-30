"""Copy a tested build into the clean checkout of its own Site for publication."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "outputs/quoteintel-site"
CHECKOUT = ROOT / "sites/quoteintel-roadshow"


def git(*args):
    return subprocess.check_output(["git", "-C", str(CHECKOUT), *args]).decode("utf-8")


def stage():
    if (CHECKOUT.resolve() != CHECKOUT or not (CHECKOUT / ".git").is_dir()
            or Path(git("rev-parse", "--show-toplevel").strip()).resolve() != CHECKOUT):
        raise ValueError("请先用 Sites 打开目标源码库")
    if git("status", "--porcelain", "-uall"):
        raise ValueError("站点源码目录内有未提交的修改，已保留现场")
    config = Path(".openai/hosting.json")
    if json.loads((BUILD/config).read_bytes()) != json.loads((CHECKOUT/config).read_bytes()):
        raise ValueError("站点标识或托管配置有变化，需先检查")
    digest = hashlib.sha256((BUILD / "dist/server/index.js").read_bytes()).hexdigest()
    if digest != (BUILD / ".quoteintel-build").read_text().strip():
        raise ValueError("待发布构建已变化，请重新执行构建")
    source = {}
    for top in BUILD.iterdir():
        if top.name in {"node_modules", "dist", ".quoteintel-build", ".DS_Store"}:
            continue
        if top.name not in {"public", "scripts", "engine", "tests", "login", "worker", "vendor",
                            ".openai", ".gitignore", "QUERY.md", "package.json", "package-lock.json"}:
            raise ValueError(f"意外的构建文件 {top.name}")
        for item in [top, *top.rglob("*")]:
            if item.is_symlink():
                raise ValueError(f"拒绝符号链接 {item.name}")
            if item.is_file() and item.name != ".DS_Store":
                source[item.relative_to(BUILD)] = item
    tracked = {Path(s) for s in git("ls-files", "-z").split("\0") if s}
    old = tracked - source.keys()
    for rel in old:
        if not (rel.parts[0] in {"public", "engine", "tests"} or rel == Path("scripts/sync_python.py")):
            raise ValueError(f"存在无法自动迁移的站点文件 {rel}")
    for rel in tracked | source.keys():
        path = CHECKOUT / rel
        if path.resolve() != path or (rel not in tracked and path.exists()):
            raise ValueError(f"保留本地文件，未发布 {rel}")
    # Once checks pass, retain the previous generated files until the copy completes.
    with tempfile.TemporaryDirectory(dir=ROOT / "outputs") as tmp:
        moved, added = [], []
        try:
            for rel in tracked:
                path = CHECKOUT / rel
                if rel in source and path.read_bytes() == source[rel].read_bytes():
                    continue
                backup = Path(tmp) / rel
                backup.parent.mkdir(exist_ok=True, parents=True)
                path.rename(backup)
                moved.append((backup, path))
            for rel, src in source.items():
                path = CHECKOUT / rel
                if not path.exists():
                    path.parent.mkdir(exist_ok=True, parents=True)
                    added.append(path)
                    shutil.copy2(src, path)
            subprocess.run(["npm", "run", "build"], cwd=CHECKOUT, check=True)
            if (CHECKOUT / "dist/server/index.js").read_bytes() != (BUILD / "dist/server/index.js").read_bytes():
                raise ValueError("站点与已测试的构建内容不同")
        except BaseException:
            for path in added:
                path.unlink(missing_ok=True)
            for backup, path in moved:
                os.replace(backup, path)
            raise
    print(f"已核对 {len(source)} 个源文件，待发布内容与本次构建一致。")


if __name__ == "__main__":
    stage()
