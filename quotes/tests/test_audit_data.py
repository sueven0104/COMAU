import json
import sqlite3

import pytest
from app import db


def _seed(tmp_path):
    path = tmp_path / "audit.db"
    conn = db.connect(path)
    common = dict(file_type=".xlsx", project_code="P", email_subject=None,
                  email_from=None, email_date=None, email_body=None, processed_at="today")
    fid = db.upsert_source_file(conn, dict(common, path="quote.xlsx", content_hash="quote"))
    db.insert_quote_items(conn, fid, "P", [
        {"product_name": "电机", "unit_price": "1,240", "quote_date": "1910-11-07"},
        {"product_name": "备件", "qty": 2},
        {"product_name": "占位", "qty": 0, "unit_price": 0},
        {"product_name": "折扣", "unit_price": -10},
        {"product_name": "赠品", "qty": 1, "unit_price": 0},
    ])
    second = db.upsert_source_file(conn, dict(common, path="old.xlsx", content_hash="orders",
                                             chunk_total=3))
    db.insert_quote_items(conn, second, "P", [{"product_name": "重复订单", "unit_price": 1}])
    conn.execute("INSERT INTO item_vectors VALUES(6, 'old', '[]')")
    conn.execute("INSERT INTO sap_po_files(id,path,file_name,content_hash,row_count,imported_at) "
                 "VALUES (1,'sap.xlsx','sap.xlsx','orders',1,'today')")
    conn.execute("INSERT INTO sap_po_items(sap_file_id,po_date,orig_confirm_date,created_at) "
                 "VALUES (1,'2024-09-30 00:00:00','0000-09-15','today')")
    conn.commit()
    conn.close()
    return path


def test_dry_run_backup_archive_and_second_run(tmp_path):
    from scripts.audit_data import audit
    path = _seed(tmp_path)
    before = path.read_bytes()
    preview = audit(path)
    assert path.read_bytes() == before
    assert preview["deleted_quotes"] == 2 and preview["changed_quotes"] == 1
    assert preview["changed_orders"] == 1
    applied = audit(path, apply=True)
    folder = applied["folder"]
    with sqlite3.connect(folder / "before.db") as backup:
        assert db.count_items(backup) == 6
    with (folder / "changes.jsonl").open(encoding="utf-8") as stream:
        changes = [json.loads(line) for line in stream]
    assert any(c["before"].get("product_name") == "占位" and c["after"] is None for c in changes)
    with db.connect(path) as conn:
        assert db.count_items(conn) == 4
        assert conn.execute("SELECT count(*) FROM item_vectors").fetchone()[0] == 0
        assert tuple(conn.execute("SELECT unit_price, quote_date FROM quote_items WHERE id=1").fetchone()) == (1240, None)
        assert tuple(conn.execute("SELECT po_date, orig_confirm_date FROM sap_po_items").fetchone()) == (
            "2024-09-30 00:00:00", None)
    assert audit(path, apply=True)["actions"] == 0


def test_automatic_removal_requires_complete_sap_copy(tmp_path):
    from scripts.audit_data import audit
    path = _seed(tmp_path)
    with db.connect(path) as conn:
        conn.execute("UPDATE sap_po_files SET row_count=2")
    audit(path, apply=True)
    with db.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM item_vectors").fetchone()[0] == 1
        assert db.count_items(conn) == 5


def test_failed_audit_does_not_delete_anything(tmp_path):
    from scripts.audit_data import audit
    path = _seed(tmp_path)
    with db.connect(path) as conn:
        conn.execute("""CREATE TRIGGER prevent_delete BEFORE DELETE ON quote_items
                        BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        audit(path, apply=True)
    with db.connect(path) as conn:
        assert db.count_items(conn) == 6
        assert conn.execute("SELECT quote_date FROM quote_items WHERE id=1").fetchone()[0] == "1910-11-07"
