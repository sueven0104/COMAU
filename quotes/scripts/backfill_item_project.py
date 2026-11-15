"""一次性维护：从源 xlsx 回填条目级项目（item_project），默认 BA汇总。
用法：python scripts/backfill_item_project.py [project_code]"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.config import load_config
from app.logsetup import setup_logging


def main():
    setup_logging()
    project_code = sys.argv[1] if len(sys.argv) > 1 else "BA汇总"
    cfg = load_config()
    conn = db.connect(cfg["db_path_abs"])
    filled, missed = db.backfill_item_project(conn, project_code)
    total = conn.execute(
        "SELECT COUNT(*) FROM quote_items WHERE project_code=?", (project_code,)).fetchone()[0]
    print(f"{project_code}: 共 {total} 条，回填 {filled} 条，未命中 {missed} 条")
    conn.close()


if __name__ == "__main__":
    main()
