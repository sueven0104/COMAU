"""项目名归一：合并 item_project 中大小写/空格/标点变体（确定性规则，不做语义合并）。
用法：python scripts/normalize_projects.py   （先预览映射，加 --apply 才写库）"""
import io
import json
import re
import sys
from collections import Counter

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from app import db
from app.config import load_config


def norm_key(s: str) -> str:
    """归一键：去空格与标点（含全角），转小写。VW AU 436 / vw au436 → 同键。"""
    return re.sub(r"[\s？?．。，,·()（）&\-]+", "", s).lower()


def main():
    apply = "--apply" in sys.argv
    conn = db.connect(load_config()["db_path_abs"])
    rows = conn.execute(
        "SELECT COALESCE(NULLIF(item_project,''), project_code) AS p, COUNT(*) AS n "
        "FROM quote_items GROUP BY p ORDER BY n DESC").fetchall()
    counts = {r["p"]: r["n"] for r in rows}

    groups = {}
    for name in counts:
        groups.setdefault(norm_key(name), []).append(name)

    mapping = {}
    for key, variants in groups.items():
        # 键相同视为同一项目：取出现最多的写法为规范名（并列取更长者，去标点更完整）
        canonical = max(variants, key=lambda v: (counts[v], len(v)))
        for v in variants:
            mapping[v] = canonical

    merges = {v: c for v, c in mapping.items() if v != c}
    print(f"归一前 {len(counts)} 个项目名 → 归一后 {len(set(mapping.values()))} 个")
    print(f"合并 {len(merges)} 个变体：")
    by_canon = {}
    for v, c in merges.items():
        by_canon.setdefault(c, []).append(v)
    for c, vs in sorted(by_canon.items(), key=lambda kv: -sum(counts[x] for x in kv[1])):
        detail = "、".join(f"{v}({counts[v]})" for v in vs)
        print(f"  → {c}({counts[c]}): {detail}")

    if apply:
        with conn:
            for v, c in merges.items():
                conn.execute(
                    "UPDATE quote_items SET item_project=? WHERE item_project=?", (c, v))
        conn.commit()
        out = db.__file__ and None
        alias_path = __import__("pathlib").Path(load_config()["db_path_abs"]).parent / "project_aliases.json"
        alias_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")
        after = conn.execute(
            "SELECT COUNT(DISTINCT COALESCE(NULLIF(item_project,''), project_code)) FROM quote_items").fetchone()[0]
        print(f"已写库，现 {after} 个项目；映射存档 {alias_path}")
    else:
        print("\n预览模式，未写库。确认后执行：python scripts/normalize_projects.py --apply")
    conn.close()


if __name__ == "__main__":
    main()
