"""品类归一：种子大小写/空格/连字符变体（确定性规则）+ 用户确认的语义别名。
规则见 app.ingestion.normalize.normalize_category，不做临时语义推断。
用法：python scripts/normalize_categories.py [--apply]"""
import io
import json
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.config import load_config
from app.ingestion.normalize import SEED_CATEGORIES, category_key, normalize_category


def main():
    apply = "--apply" in sys.argv
    conn = db.connect(load_config()["db_path_abs"])
    counts = {r[0]: r[1] for r in conn.execute(
        "SELECT category, COUNT(*) FROM quote_items WHERE category IS NOT NULL "
        "GROUP BY category")}
    mapping = {}
    for name in counts:
        canon = normalize_category(name)
        if canon and canon != name:
            mapping[name] = canon
    print(f"库里 {len(counts)} 个品类名 → 合并 {len(mapping)} 个变体：")
    by_canon = {}
    for v, c in mapping.items():
        by_canon.setdefault(c, []).append(v)
    for c, vs in sorted(by_canon.items(), key=lambda kv: -sum(counts[x] for x in kv[1])):
        detail = "、".join(f"{v}({counts[v]})" for v in vs)
        print(f"  → {c}({counts.get(c, 0)}): {detail}")
    seed_keys = {category_key(c) for c in SEED_CATEGORIES}
    unknown = [n for n in counts if n not in mapping
               and category_key(n) not in seed_keys and n not in SEED_CATEGORIES]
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
