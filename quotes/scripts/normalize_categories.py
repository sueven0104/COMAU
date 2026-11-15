"""品类归一：把库里英文简写/无中文后缀的品类合并到 SEED_CATEGORIES 规范双语名。
规则确定性（忽略大小写、空格与中文字符），不做语义合并。
用法：python scripts/normalize_categories.py [--apply]"""
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.config import load_config
from app.ingestion.normalize import SEED_CATEGORIES


def cat_key(s: str) -> str:
    """归一键：小写、去空白与中文。'Welding Gun 焊枪'/'welding gun' → 同键。"""
    return re.sub(r"[\s\u4e00-\u9fff]+", "", s).lower()


def main():
    apply = "--apply" in sys.argv
    conn = db.connect(load_config()["db_path_abs"])
    counts = {r[0]: r[1] for r in conn.execute(
        "SELECT category, COUNT(*) FROM quote_items WHERE category IS NOT NULL "
        "GROUP BY category")}
    seed_map = {cat_key(c): c for c in SEED_CATEGORIES}
    mapping = {}
    for name in counts:
        key = cat_key(name)
        canon = seed_map.get(key)
        if canon and name != canon:
            mapping[name] = canon
    print(f"库里 {len(counts)} 个品类名 → 合并 {len(mapping)} 个变体：")
    by_canon = {}
    for v, c in mapping.items():
        by_canon.setdefault(c, []).append(v)
    for c, vs in sorted(by_canon.items(), key=lambda kv: -sum(counts[x] for x in kv[1])):
        detail = "、".join(f"{v}({counts[v]})" for v in vs)
        print(f"  → {c}({counts[c]}): {detail}")
    unknown = [n for n in counts if cat_key(n) not in seed_map and n not in SEED_CATEGORIES]
    print(f"\n非标准且未合并的品类（保留原样）: {len(unknown)} 个")
    for n, c in sorted(counts.items(), key=lambda kv: -kv[1]):
        if n in unknown and c >= 2:
            print(f"  {c:5d}  {n}")
    if apply:
        with conn:
            for v, c in mapping.items():
                conn.execute("UPDATE quote_items SET category=? WHERE category=?", (c, v))
        conn.commit()
        alias_path = Path(load_config()["db_path_abs"]).parent / "category_aliases.json"
        alias_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")
        after = conn.execute(
            "SELECT COUNT(DISTINCT category) FROM quote_items WHERE category IS NOT NULL").fetchone()[0]
        print(f"已写库，现 {after} 个品类名；映射存档 {alias_path}")
    else:
        print("\n预览模式，未写库。确认后加 --apply 执行")
    conn.close()


if __name__ == "__main__":
    main()
