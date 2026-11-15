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


# 语义合并（2026-11-15 业务确认）：确定性规则无法覆盖的跨写法归并。
# BE13/BE22 各变体统一归 BAIC；Tesla 询价归 Tesla；Leap 变体统一到 Leapmotor。
SEMANTIC_MERGES = {
    "BE22": "BAIC", "BAIC BE22": "BAIC", "BE13": "BAIC", "BE13 BS": "BAIC",
    "BE13 BE22": "BAIC", "北汽BE13": "BAIC", "北汽新能源BE13 BE22项目": "BAIC",
    "BE22 BS": "BAIC", "BE22 MB": "BAIC", "BE13 MB": "BAIC",
    "房山B13&B22项目": "BAIC", "AI-R261751": "BAIC",
    "BE22-上车身": "BAIC", "BE22-侧围": "BAIC",
    "Tesla CA R05 BIW low volume": "Tesla",
    "Leap JH3 C16": "Leapmotor C16", "Leap C16": "Leapmotor C16",
    "LeapC16": "Leapmotor C16",
}
# 占位符/无意义项目名：清空 item_project，查询时回退 folder 级 project_code。
PLACEHOLDERS = {"P7", "XXX项目"}


def resolve(mapping: dict) -> dict:
    """解析别名链到最终规范名（A→B→C 归一为 A→C），避免别名指向别名。"""
    out = {}
    for v in mapping:
        c, seen = mapping[v], {v}
        while c in mapping and mapping[c] != c and c not in seen:
            seen.add(c)
            c = mapping[c]
        out[v] = c
    return out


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

    # 叠加业务语义合并，再解析别名链到最终规范名
    mapping.update(SEMANTIC_MERGES)
    mapping = resolve(mapping)

    merges = {v: c for v, c in mapping.items() if v != c and v not in PLACEHOLDERS}
    print(f"归一前 {len(counts)} 个项目名 → 归一后 {len(set(mapping.values()))} 个")
    print(f"清空占位符：{sorted(PLACEHOLDERS & set(counts))}")
    print(f"合并 {len(merges)} 个变体：")
    by_canon = {}
    for v, c in merges.items():
        by_canon.setdefault(c, []).append(v)
    for c, vs in sorted(by_canon.items(), key=lambda kv: -sum(counts.get(x, 0) for x in kv[1])):
        detail = "、".join(f"{v}({counts.get(v, 0)})" for v in vs)
        print(f"  → {c}({counts.get(c, 0)}): {detail}")

    if apply:
        with conn:
            for v, c in merges.items():
                conn.execute(
                    "UPDATE quote_items SET item_project=? WHERE item_project=?", (c, v))
            for v in PLACEHOLDERS:
                conn.execute(
                    "UPDATE quote_items SET item_project=NULL WHERE item_project=?", (v,))
        conn.commit()
        alias_path = __import__("pathlib").Path(load_config()["db_path_abs"]).parent / "project_aliases.json"
        # 合并现有存档（保留历史别名），叠加本次解析后的映射，再解析链
        archive = {}
        if alias_path.exists():
            archive = json.loads(alias_path.read_text(encoding="utf-8"))
        archive.update(mapping)
        archive = resolve(archive)
        alias_path.write_text(json.dumps(archive, ensure_ascii=False, indent=1), encoding="utf-8")
        after = conn.execute(
            "SELECT COUNT(DISTINCT COALESCE(NULLIF(item_project,''), project_code)) FROM quote_items").fetchone()[0]
        print(f"已写库，现 {after} 个项目；映射存档 {alias_path}")
    else:
        print("\n预览模式，未写库。确认后执行：python scripts/normalize_projects.py --apply")
    conn.close()


if __name__ == "__main__":
    main()
