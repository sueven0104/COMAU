"""供应商归一（2026-11-15 全量审计，用户确认）：
1. 确定性：大小写/标点变体、尾部规格括号后缀（公牛（10米）→公牛）；
2. 语义：SUPPLIER_ALIASES（中英文同名/简称/笔误，品牌样例已核实）；
3. 垃圾值（文件名/规格/NA）置空；
4. suppliers 注册表同步：删垃圾行、套用映射、补规范名。
用法：python scripts/normalize_suppliers.py   （预览，加 --apply 才写库）"""
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db
from app.config import load_config
from app.ingestion.normalize import SUPPLIER_ALIASES

# 审计确认的垃圾供应商：文件名/规格漏入/占位符 → 置空（映射写 null，入库管道同样套用）
JUNK_SUPPLIERS = {"BAIC BE22 Inquiry list", "BA_summary_part010.xlsx", "4.8*33米", "NA"}
_FILE_SUFFIX = re.compile(r"\.(xlsx|xls|pdf|docx?|pptx?|msg|eml|csv)$", re.I)


def strip_spec_suffix(s: str) -> str:
    """去尾部规格括号：公牛（10米）→公牛。名字中间的括号不动（浩穹(上海)…）。"""
    return re.sub(r"\s*[（(][^（）()]*[)）]\s*$", "", s).strip()


def sup_key(s: str) -> str:
    """归一键：去尾部规格括号后，去空白/标点，转小写。"""
    return re.sub(r"[\s．。，,·\-_/\\&'’\"“”]+", "", strip_spec_suffix(s)).lower()


def build_mapping(counts):
    groups = defaultdict(list)
    for name in counts:
        groups[sup_key(name)].append(name)
    mapping = {}
    for variants in groups.values():
        bases = {strip_spec_suffix(v) for v in variants}
        # 全组同基名（规格后缀变体）→ 基名为规范名；否则取最高频写法
        canonical = (next(iter(bases)) if len(bases) == 1
                     else max(variants, key=lambda v: (counts[v], len(v))))
        for v in variants:
            if v != canonical:
                mapping[v] = canonical
    for name in counts:  # 语义别名（可链在确定性结果之后）
        canon = SUPPLIER_ALIASES.get(mapping.get(name, name), mapping.get(name, name))
        if canon != name:
            mapping[name] = canon
    for name in counts:
        if name in JUNK_SUPPLIERS:
            mapping[name] = None
    return mapping


def main():
    apply = "--apply" in sys.argv
    conn = db.connect(load_config()["db_path_abs"])
    counts = {r[0]: r[1] for r in conn.execute(
        "SELECT supplier, COUNT(*) FROM quote_items "
        "WHERE supplier IS NOT NULL AND TRIM(supplier)<>'' GROUP BY supplier")}
    mapping = build_mapping(counts)
    merges = {v: c for v, c in mapping.items() if c is not None}
    junk = {v: counts[v] for v, c in mapping.items() if c is None}

    print(f"库里 {len(counts)} 个供应商名 → 合并 {len(merges)} 个变体，垃圾置空 {len(junk)} 个")
    by_canon = defaultdict(list)
    for v, c in merges.items():
        by_canon[c].append(v)
    for c, vs in sorted(by_canon.items(), key=lambda kv: -sum(counts[x] for x in kv[1])):
        base = counts.get(c, 0)
        detail = "、".join(f"{v}({counts[v]})" for v in vs)
        print(f"  → {c}({base}): {detail}")
    for v, n in junk.items():
        print(f"  → [置空] {v}({n})")

    reg = [r[0] for r in conn.execute("SELECT name FROM suppliers")]
    reg_junk = [n for n in reg if n in JUNK_SUPPLIERS or _FILE_SUFFIX.search(n)]
    reg_rename = {}
    for n in reg:
        if n in reg_junk:
            continue
        new = mapping.get(n, n)
        new = SUPPLIER_ALIASES.get(new, new)
        if new != n:
            reg_rename[n] = new
    print(f"\nsuppliers 注册表 {len(reg)} 行：删垃圾 {len(reg_junk)} 行"
          f"（{', '.join(reg_junk)}），改名 {len(reg_rename)} 行")
    for n, c in reg_rename.items():
        print(f"  {n} → {c}")

    if apply:
        with conn:
            for v, c in mapping.items():
                conn.execute("UPDATE quote_items SET supplier=? WHERE supplier=?", (c, v))
            for n in reg_junk:
                conn.execute("DELETE FROM suppliers WHERE name=?", (n,))
            for n, c in reg_rename.items():
                conn.execute("INSERT OR IGNORE INTO suppliers(name) VALUES(?)", (c,))
                conn.execute("DELETE FROM suppliers WHERE name=?", (n,))
            for c in set(mapping.values()):
                if c:
                    conn.execute("INSERT OR IGNORE INTO suppliers(name) VALUES(?)", (c,))
        conn.commit()
        alias_path = Path(load_config()["db_path_abs"]).parent / "supplier_aliases.json"
        alias_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")
        after = conn.execute(
            "SELECT COUNT(DISTINCT supplier) FROM quote_items "
            "WHERE supplier IS NOT NULL AND TRIM(supplier)<>''").fetchone()[0]
        n_null = conn.execute(
            "SELECT COUNT(*) FROM quote_items WHERE supplier IS NULL OR TRIM(supplier)=''").fetchone()[0]
        print(f"\n已写库，现 {after} 个供应商名（空供应商 {n_null} 条）；映射存档 {alias_path}")
    else:
        print("\n预览模式，未写库。确认后执行：python scripts/normalize_suppliers.py --apply")
    conn.close()


if __name__ == "__main__":
    main()
