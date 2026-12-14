"""SAP 采购订单 Excel 导入：固定表头按名映射，整文件快照替换。

用法（在 quotes 目录下）：
    python -m app.sap.importer                 # 扫描 sap_root 下全部 xlsx
    python -m app.sap.importer --dir ../SAP    # 指定目录
    python -m app.sap.importer --file CD6.XLSX --force
"""
import argparse
import hashlib
import logging
import sys
from collections import Counter
from pathlib import Path

import openpyxl

from .. import db
from ..config import load_config
from ..ingestion.normalize import (SUPPLIER_ALIASES, clean_currency, clean_date,
                                     clean_number)
from ..logsetup import setup_logging

log = logging.getLogger(__name__)

# Excel 表头 → sap_po_items 列；CD6 的重复表头/拼接列按“首次出现”取值，其余忽略
HEADER_MAP = {
    "Purchase Order": "purchase_order",
    "PO Item": "po_item",
    "Material": "material",
    "Material Description": "material_desc",
    "Manufacturer Name": "manufacturer",
    "Manufacturer Part No.": "manufacturer_part_no",
    "WBS Element": "wbs_element",
    "PO Quantity": "po_qty",
    "Order Unit": "order_unit",
    "Purchasing Group": "purchasing_group",
    "PO Vendor": "vendor_code",
    "Vendor Name": "vendor_name",
    "PO Date": "po_date",
    "Purchase Requisition": "pr_no",
    "PR Position": "pr_item",
    "POSchedDate": "sched_date",
    "Qty Delivered": "qty_delivered",
    "Orig.ConfirmationDate": "orig_confirm_date",
    "Confirmation Date": "confirm_date",
    "Company Code": "company_code",
    "Plant": "plant",
    "Open Quantity": "open_qty",
    "Requisitioner": "requisitioner",
    "Release status": "release_status",
    "PO Net Price": "net_price",
    "PO Order Value": "order_value",
    "PO Currency": "currency",
    "PO Delivery Date": "delivery_date",
    "GR Date": "gr_date",
    "On Time Delivery": "on_time",
}
COLUMNS = list(dict.fromkeys(HEADER_MAP.values()))
REQUIRED = ("Purchase Order", "PO Item", "Material Description")

# SAP 采购行没有品类字段，按物料描述做关键词归类；未命中归“其他”。
# 规则顺序即优先级（如 Tool Changer 先于 Tooling，避免被 "tool" 抢先命中）。
CATEGORY_RULES = [
    ("Commercial 商务费用", ("运费", "空运", "工时", "服务费", "差旅", "培训",
                             "包装费", "site service", "labor hours")),
    ("Cable 线缆", ("电缆", "线缆", "连接线", "光缆", "电线", "cable", "wire")),
    ("Tightening 拧紧工具", ("拧紧", "扭力", "torque", "扳手", "tightening")),
    ("Gauge 检具", ("检具", "gauge")),
    ("Spare Parts 备件维保", ("备件", "spare")),
    ("Robot 机器人", ("机器人", "robot")),
    ("Vision 视觉", ("视觉", "相机", "照相机", "camera", "vision", "镜头")),
    ("Laser 激光", ("激光", "laser")),
    ("Hoist 吊具", ("吊具", "hoist")),
    ("Sealing 涂胶", ("涂胶", "点胶", "sealing")),
    ("Welding Gun 焊枪", ("焊枪", "welding gun")),
    ("Arc Welding", ("焊接", "welding")),
    ("Marking 打码", ("打码", "喷码", "marking")),
    ("Tool Changer 换枪盘", ("换枪盘", "tool changer")),
    ("Zero-point 零点定位", ("零点定位", "zero point")),
    ("NC Locator", ("定位器", "locator")),
    ("Shuttle/Turntable 转台", ("转台", "shuttle", "turntable")),
    ("RIP/HIP 单元", ("水气单元",)),
    ("Dressing 管线包", ("管线包", "dressing")),
    ("Air Chuck", ("卡盘", "air chuck")),
    ("AGV", ("agv",)),
    ("7-Axis", ("七轴", "7-axis")),
    ("Deburring", ("去毛刺", "deburring")),
    ("Hemming 滚边", ("滚边", "hemming")),
    ("Exhaust 除尘", ("除尘", "exhaust")),
    ("Room 房体", ("房体",)),
    ("Roller bed 滚床", ("滚床", "roller bed")),
    ("Tooling 工具刀具", ("工具", "钻头", "丝锥", "铰刀", "批头", "刀片",
                          "刀具", "套筒", "延长杆", "塞尺")),
]


def classify_category(desc) -> str:
    """按物料描述做规则归类，无匹配返回“其他”。"""
    s = str(desc or "").lower()
    for cat, words in CATEGORY_RULES:
        if any(w in s for w in words):
            return cat
    return "其他"
DATE_FIELDS = {"po_date", "sched_date", "orig_confirm_date", "confirm_date",
               "delivery_date", "gr_date"}
NUM_FIELDS = {"po_qty", "qty_delivered", "open_qty", "net_price", "order_value"}
INT_FIELDS = {"on_time"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _text(v):
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return s or None


def _convert(name, v):
    if name in DATE_FIELDS:
        return clean_date(v)
    if name == "currency":
        return clean_currency(v)
    if name == "vendor_name":
        text = _text(v)
        return SUPPLIER_ALIASES.get(text, text) if text else None
    if name in NUM_FIELDS:
        return clean_number(v, kind="qty" if "qty" in name else "price")
    if name in INT_FIELDS:
        n = clean_number(v)
        return int(n) if n is not None and n.is_integer() and -(2**63) <= n < 2**63 else None
    return _text(v)


def _header_index(header) -> dict:
    """表头名 → 列下标；重名列只保留第一次出现的位置。"""
    idx = {}
    for pos, h in enumerate(header or ()):
        name = str(h).strip() if h is not None else ""
        if name in HEADER_MAP and name not in idx:
            idx[name] = pos
    return idx


def find_header(rows):
    """报价入口与 SAP 入口共享表头识别，容许前置标题、说明与空白行。"""
    nonempty = 0
    for number, row in enumerate(rows, 1):
        if not any(v is not None and str(v).strip() for v in row):
            continue
        index = _header_index(row)
        if all(k in index for k in REQUIRED):
            return number, index
        nonempty += 1
        if nonempty == 20:
            break
    return None


def parse_workbook(path: Path) -> tuple:
    """返回 (数据行列表, 采购组, 异常统计)。行格式：(Excel 行号, 31 个字段值)。"""
    rows, groups = [], Counter()
    zero_price = no_unit = no_desc = skipped = 0
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            ws.reset_dimensions()
            it = ws.iter_rows(values_only=True)
            header = find_header(it)
            if header is None:
                log.debug("%s / %s 缺少必需表头，跳过", path.name, ws.title)
                continue
            header_row, idx = header
            for rno, raw in enumerate(it, start=header_row + 1):
                if not raw or not any(v is not None and str(v).strip() for v in raw):
                    continue
                rec = []
                for name in HEADER_MAP:
                    pos = idx.get(name)
                    rec.append(_convert(HEADER_MAP[name], raw[pos] if pos is not None and pos < len(raw) else None))
                values = dict(zip(COLUMNS, rec))
                if (not values["purchase_order"] or not values["po_item"]
                        or values["purchase_order"].casefold() == "purchase order"
                        or values["po_item"].casefold() == "po item"):
                    skipped += 1
                    continue
                if values.get("purchasing_group"):
                    groups[values["purchasing_group"]] += 1
                if values.get("net_price") in (None, 0):
                    zero_price += 1
                if not values.get("order_unit"):
                    no_unit += 1
                if not values.get("material_desc"):
                    no_desc += 1
                rows.append([rno] + rec)
    finally:
        wb.close()
    stats = {"zero_price": zero_price, "no_unit": no_unit, "no_desc": no_desc,
             "skipped_rows": skipped}
    return rows, (groups.most_common(1)[0][0] if groups else None), stats


def import_file(conn, path: Path, force: bool = False) -> dict:
    path = path.resolve()
    digest = _sha256(path)
    existing = conn.execute(
        "SELECT id, content_hash FROM sap_po_files WHERE path=?", (str(path),)).fetchone()
    if existing and existing["content_hash"] != digest and conn.execute(
            "SELECT 1 FROM sap_po_files WHERE content_hash=? AND id<>?", (digest, existing["id"])).fetchone():
        raise ValueError("新版与另一个已导入文件重复，已保留旧版，请核对来源")
    if not existing:
        # 跨机器迁移或复制导出文件时，按字节内容判重。不同内容不能仅凭同名覆盖。
        same = conn.execute("SELECT id, path FROM sap_po_files WHERE content_hash=?",
                            (digest,)).fetchall()
        if same:
            if len(same) == 1 and not Path(same[0]["path"]).is_file():
                with conn:
                    conn.execute("UPDATE sap_po_files SET path=?,file_name=? WHERE id=?",
                                 (str(path), path.name, same[0]["id"]))
            else:
                return {"file": path.name, "skipped": True, "rows": 0}
            existing = {"content_hash": digest}
    if existing and existing["content_hash"] == digest and not force:
        return {"file": path.name, "skipped": True, "rows": 0}

    rows, group, qstats = parse_workbook(path)
    if not rows:
        raise ValueError(f"{path.name} 未解析到数据行（表头不匹配或文件为空）")
    placeholders = ",".join("?" * (len(COLUMNS) + 4))
    desc_pos = COLUMNS.index("material_desc") + 1
    with conn:
        cur = conn.execute(
            """INSERT INTO sap_po_files(path,file_name,content_hash,purchasing_group,row_count,imported_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(path) DO UPDATE SET
                 file_name=excluded.file_name, content_hash=excluded.content_hash,
                 purchasing_group=excluded.purchasing_group, row_count=excluded.row_count,
                 imported_at=excluded.imported_at
               RETURNING id""",
            (str(path), path.name, digest, group, len(rows), db.now()))
        file_id = cur.fetchone()[0]
        # 整文件快照替换：先清旧行再整批写入，保证重复导入幂等
        conn.execute("DELETE FROM sap_po_items WHERE sap_file_id=?", (file_id,))
        conn.executemany(
            f"INSERT INTO sap_po_items(sap_file_id,row_no,{','.join(COLUMNS)},category,created_at) "
            f"VALUES({placeholders})",
            [(file_id, r[0], *r[1:], classify_category(r[desc_pos]), db.now())
             for r in rows])

    currencies = Counter(r[COLUMNS.index("currency") + 1] for r in rows)
    vendors = {r[COLUMNS.index("vendor_name") + 1] for r in rows} - {None}
    return {"file": path.name, "skipped": False, "rows": len(rows),
            "purchasing_group": group, "currencies": currencies.most_common(),
            "vendors": len(vendors), **qstats}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="导入 SAP 采购订单 Excel 到独立表")
    parser.add_argument("--dir", help="SAP Excel 目录（默认取配置 sap_root）")
    parser.add_argument("--file", action="append", default=[], help="指定文件名，可重复")
    parser.add_argument("--force", action="store_true", help="忽略内容哈希，强制重导")
    parser.add_argument("--db", help="数据库路径（默认取配置 db_path）")
    args = parser.parse_args(argv)

    setup_logging()
    cfg = load_config()
    sap_root = Path(args.dir).resolve() if args.dir else Path(cfg["sap_root_abs"])
    db_path = args.db or cfg["db_path_abs"]
    if not sap_root.is_dir():
        print(f"目录不存在：{sap_root}")
        return 2

    if args.file:
        files = []
        for name in args.file:
            p = Path(name)
            files.append(p if p.is_absolute() else sap_root / p)
    else:
        files = sorted(
            (p for p in sap_root.iterdir()
             if p.suffix.lower() in (".xlsx", ".xlsm") and not p.name.startswith("~$")),
            key=lambda p: p.name)
    if not files:
        print(f"{sap_root} 下没有可导入的 xlsx")
        return 2

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(db_path)
    failed = 0
    try:
        for p in files:
            if not p.is_file():
                print(f"[跳过] 文件不存在：{p}")
                failed += 1
                continue
            try:
                st = import_file(conn, p, force=args.force)
            except Exception as exc:  # 单文件失败不影响其余文件
                log.exception("导入失败：%s", p)
                print(f"[失败] {p.name}：{exc}")
                failed += 1
                continue
            if st["skipped"]:
                print(f"[跳过] {p.name}：内容未变化（--force 可强制重导）")
            else:
                cur = "/".join(f"{k} {v}" for k, v in st["currencies"][:5] if k)
                print(f"[完成] {p.name}：{st['rows']} 行，采购组 {st['purchasing_group'] or '-'}，"
                      f"供应商 {st['vendors']} 家；零价 {st['zero_price']}，缺单位 {st['no_unit']}，"
                  f"缺描述 {st['no_desc']}；跳过表头或无订单行号 {st['skipped_rows']}；币种 {cur}")
    finally:
        total = conn.execute("SELECT COUNT(*) FROM sap_po_items").fetchone()[0]
        files_n = conn.execute("SELECT COUNT(*) FROM sap_po_files").fetchone()[0]
        print(f"库内合计：SAP 文件 {files_n} 个，采购行 {total} 条 -> {db_path}")
        conn.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
