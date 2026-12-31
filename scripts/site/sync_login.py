"""Stage only the shared login experience. Never include local auth or credentials."""
from pathlib import Path
import shutil


def sync(root: Path, dest: Path):
    shared = root / "quotes/app/web/login"
    template = root / "scripts/site/template"
    page = (shared / "index.html").read_text(encoding="utf-8")
    if page.count("<body>") != 1 or "data-demo-pass=" in page or "data-demo-user=" in page:
        raise ValueError("Check the shared login template before building the Site")
    page = page.replace("<body>", '<body data-login="password" data-mode="demo">')
    for folder in ("worker", "scripts", "login"):
        (dest / folder).mkdir(exist_ok=True)
    (dest / "worker/login.html").write_text(page, encoding="utf-8")
    for name in ("login.css", "sculpture.js", "login.js", "tunnel.js", "still.webp"):
        shutil.copyfile(shared / name, dest / "login" / name)
    # Compile the Three.js bundle inside the Site from its pinned dependencies.
    for name in ("scripts/login.mjs", "login/scene.js", "login/parts.js", "login/robot.js", "login/stage.js", "login/weld.js"):
        shutil.copyfile(template / name, dest / name)
