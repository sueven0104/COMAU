"""重分类：把 category='其他'/NULL 的条目用 LLM 重新归类到扩充后的品类表。
用法：python scripts/reclassify_other.py [--apply]"""
import io
import sys
from collections import Counter
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_config
from app.db import connect
from app.ingestion.llm_client import LLMClient, LLMError
from app.ingestion.normalize import SEED_CATEGORIES
from app.logsetup import setup_logging

SYSTEM = """你是汽车焊装线采购物项分类助手。把每条物项分配到给定的品类表中，category 只能从品类表选，一字不差。
分类规则：
1. 商务行（运费/包装运输/增值税/合计/小计/设计费/管理费/安装调试费/陪产费/培训/差旅等）→ Commercial 商务费用
2. 手工工具与刀具（钻头、丝锥、板牙、铰刀、批头、塞尺、白板笔等）→ Tooling 工具刀具
3. 动力/拧紧工具（拧紧枪、电动/气动/扭力扳手、拉铆枪、FDS返修扳手等）→ Tightening 拧紧工具
4. 各类线缆/电缆（机器人线缆、示教器线缆、编码器/动力/强电电缆、管线包等）→ Cable 线缆
5. RIP/HIP 水气单元、断水模块等 → RIP/HIP 单元
6. Shuttle、转台、转毂等输送/换乘装置 → Shuttle/Turntable 转台
7. 检具/测量夹具（四门检具、冲孔机构等）→ Gauge 检具
8. 备件及维保 → Spare Parts 备件维保
9. 属于标准焊装设备的（机器人、焊枪、涂胶、滚床等）→ 对应的标准品类
10. 实在无法判断才选"其他"。
输出 JSON：{"assign":[{"id":数字,"category":"品类"}]}，列表中每一条 id 都必须给出结果。"""

BATCH = 50
VALID = set(SEED_CATEGORIES) | {"其他"}


def main():
    apply = "--apply" in sys.argv
    setup_logging()
    cfg = load_config()
    conn = connect(cfg["db_path_abs"])
    rows = conn.execute("""SELECT id, product_name, spec FROM quote_items
        WHERE category='其他' OR category IS NULL ORDER BY id""").fetchall()
    total_batches = (len(rows) + BATCH - 1) // BATCH
    print(f"待重分类 {len(rows)} 条，共 {total_batches} 批")
    llm = LLMClient(cfg)
    assign = {}
    for bi in range(total_batches):
        chunk = rows[bi * BATCH:(bi + 1) * BATCH]
        lines = "\n".join(
            f"{r['id']} | {r['product_name'] or '（无名）'} | {str(r['spec'] or '')[:60]}"
            for r in chunk)
        user = ("品类表：" + "、".join(SEED_CATEGORIES) +
                "\n\n物项列表（id | 名称 | 规格）：\n" + lines)
        try:
            data = llm.chat_json(SYSTEM, user)
            for a in data.get("assign", []):
                try:
                    rid = int(a.get("id"))
                except (TypeError, ValueError):
                    continue
                cat = str(a.get("category") or "").strip()
                if cat in VALID:
                    assign[rid] = cat
            print(f"批 {bi + 1}/{total_batches} 完成，累计 {len(assign)}")
        except (LLMError, Exception) as e:
            print(f"批 {bi + 1}/{total_batches} 失败，该批保留原类：{e}")
    dist = Counter(assign.values())
    print("\n分类分布：")
    for c, n in dist.most_common():
        print(f"  {n:4d}  {c}")
    print(f"\n未覆盖（保留原类）: {len(rows) - len(assign)}")
    if apply:
        with conn:
            for rid, cat in assign.items():
                conn.execute("UPDATE quote_items SET category=? WHERE id=?", (cat, rid))
        conn.commit()
        print("已写库")
    else:
        print("预览模式，未写库。确认后加 --apply 执行")
    conn.close()


if __name__ == "__main__":
    main()
