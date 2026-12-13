"""检查历史库并可选地修复确定性错误。运行 python -m scripts.audit_data --help。"""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile

from app.ingestion.normalize import clean_date, clean_number
from app.ingestion.quality import invalid_reason

DATES = ("po_date", "orig_confirm_date", "confirm_date", "sched_date", "delivery_date", "gr_date")
TABLES = ("quote_items", "source_files", "sap_po_items")


class Plan:
    """一个主键只归档一次，保留修改前后的完整行和全部原因。"""

    def __init__(self, conn):
        self.sources = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM source_files")}
        self.quotes = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM quote_items")}
        self.changes = {}

    def _record(self, table, row, reason, after):
        if table not in TABLES:
            raise ValueError(table)
        key = (table, row["id"])
        change = self.changes.setdefault(key, {"table": table, "before": row.copy(), "reason": []})
        if reason not in change["reason"]:
            change["reason"].append(reason)
        change["after"] = after
        if change["before"] == after:
            del self.changes[key]

    def edit(self, table, row, reason, **values):
        if not values.keys() <= row.keys() or "id" in values:
            raise ValueError("字段不属于该记录或试图修改主键")
        if any(row[k] != v for k, v in values.items()):
            self._record(table, row, reason, {**row, **values})
            row.update(values)

    def drop_quote(self, qid, reason):
        self._record("quote_items", self.quotes.pop(qid), reason, None)

    def drop_source(self, fid, reason):
        for qid in [q["id"] for q in self.quotes.values() if q["source_file_id"] == fid]:
            self.drop_quote(qid, reason)
        self._record("source_files", self.sources.pop(fid), reason, None)

    def check(self, conn):
        sap = {r[0] for r in conn.execute("""
            SELECT f.content_hash FROM sap_po_files f
            JOIN sap_po_items s ON s.sap_file_id=f.id
            WHERE f.content_hash<>'' GROUP BY f.id HAVING COUNT(*)=f.row_count
        """)}
        for fid, source in list(self.sources.items()):
            if source["file_type"].lower() == ".xlsx" and source["content_hash"] in sap:
                self.drop_source(fid, "同一文件已完整导入 SAP 订单表")
        for qid, q in list(self.quotes.items()):
            for col, kind in (("unit_price", "price"), ("qty", "qty")):
                self.edit("quote_items", q, "修正异常数值格式",
                          **{col: clean_number(q[col], kind=kind)})
            if q["quote_date"] is not None and not clean_date(q["quote_date"]):
                self.edit("quote_items", q, "无效或异常早期报价日期", quote_date=None)
            body = self.sources[q["source_file_id"]]["email_body"] or ""
            if body.lstrip().startswith("[WARNING]") and q["terms"] == body[:200]:
                self.edit("quote_items", q, "邮件安全警告误填为商务条款", terms=None)
            reason = invalid_reason(q)
            if reason:
                self.drop_quote(qid, reason)
        for order in conn.execute("SELECT * FROM sap_po_items"):
            invalid = {k: None for k in DATES if order[k] is not None and not clean_date(order[k])}
            if invalid:
                self.edit("sap_po_items", dict(order), "无效或异常早期订单日期", **invalid)

    def summary(self):
        counts = Counter((c["table"], c["after"] is None) for c in self.changes.values())
        return {
            "actions": len(self.changes),
            "deleted_quotes": counts["quote_items", True],
            "deleted_sources": counts["source_files", True],
            "changed_quotes": counts["quote_items", False],
            "changed_sources": counts["source_files", False],
            "changed_orders": counts["sap_po_items", False],
            "reasons": dict(Counter(r for c in self.changes.values() for r in c["reason"])),
        }

    def write(self, conn):
        # 先处理子行，避免级联删除导致归档和实际变更不一致。
        for (table, key), c in sorted(self.changes.items(), key=lambda pair: TABLES.index(pair[0][0])):
            if c["after"] is None:
                cur = conn.execute(f"DELETE FROM {table} WHERE id=?", (key,))
            else:
                changed = {k: v for k, v in c["after"].items() if c["before"][k] != v}
                if table == "quote_items":
                    conn.execute("DELETE FROM item_vectors WHERE item_id=?", (key,))
                sets = ", ".join(f'"{k}"=?' for k in changed)
                cur = conn.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*changed.values(), key))
            if cur.rowcount != 1:
                raise RuntimeError(f"记录数量不符 {table} id={key}")


def verify(conn):
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("数据库完整性检查失败")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("外键检查失败")


def _connect(path, writable=False):
    mode = "rw" if writable else "ro"
    conn = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def audit(path, *, apply=False, review=None):
    """默认只读。review 可在同一快照上执行按原件人工核验的附加规则。"""
    path = Path(path).resolve(strict=True)
    with closing(_connect(path, apply)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        verify(conn)
        plan = Plan(conn)
        if review:
            review(plan)
        plan.check(conn)
        result = plan.summary()
        if not apply or not plan.changes:
            return result
        parent = path.parent / "audits"
        parent.mkdir(exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=parent))
        # 仍持有写锁，单独的只读连接备份同一快照（含已提交的 WAL 记录）。
        with closing(_connect(path)) as src, closing(sqlite3.connect(folder / "before.db")) as dest:
            src.backup(dest)
            verify(dest)
        pending = folder / "pending.jsonl"
        with pending.open("x", encoding="utf-8") as stream:
            for change in plan.changes.values():
                stream.write(json.dumps(change, ensure_ascii=False) + "\n")
        plan.write(conn)
        verify(conn)
        conn.commit()
        pending.rename(folder / "changes.jsonl")
        return {**result, "folder": folder}


def main():
    parser = argparse.ArgumentParser(description="预览报价与 SAP 历史数据质量检查")
    parser.add_argument("--db", type=Path, required=True, help="已有的 SQLite 库路径")
    parser.add_argument("--apply", action="store_true", help="先备份并归档，再写入修正")
    args = parser.parse_args()
    result = audit(args.db, apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
