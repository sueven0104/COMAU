"""Checks shared by the native test process and its isolated Pyodide runtime."""
import hashlib
from itertools import count
import json
from types import SimpleNamespace

from app import db, masking


def prepare(conn):
    assert conn.execute("PRAGMA query_only").fetchone()[0]
    # Keep random display prices and pseudonyms reproducible only in these test processes.
    masking._new_coefficient = lambda: 0.86
    masking._ref_salt = "parity-test"
    serial = count(1)
    masking.secrets = SimpleNamespace(token_hex=lambda n: f"{next(serial):0{n * 2}x}")

    def snapshot(sql):
        rows = [dict(row) for row in conn.execute(sql)]
        data = json.dumps(rows, ensure_ascii=False, sort_keys=True, allow_nan=False)
        return dict(count=len(rows), sha256=hashlib.sha256(data.encode()).hexdigest())

    return {
        "items": snapshot(f"SELECT * FROM ({db.ALL_ITEMS_SQL}) ORDER BY origin, id"),
        "contacts": snapshot("""
            SELECT company_name, contact_name, phone, brand, product, agency_raw,
                   remarks, emails_json, review_flags_json, row_no, content_hash
            FROM supplier_contacts ORDER BY row_no, id"""),
    }
