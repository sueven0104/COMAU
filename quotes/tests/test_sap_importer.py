from datetime import datetime

from openpyxl import Workbook

from app import db
from app.query import retriever
from app.sap.importer import import_file


def test_import_sap_amount_and_filter_legacy_dates(tmp_path):
    path = tmp_path / "orders.xlsx"
    book = Workbook()
    book.active.append(["Purchase Order", "PO Item", "Material Description",
                        "PO Date", "PO Net Price", "PO Currency"])
    book.active.append(["PO123", 10, "Pump", datetime(2025, 1, 31), "1,234.50", "CNY"])
    book.save(path)
    conn = db.connect(":memory:")
    import_file(conn, path)
    row = conn.execute("SELECT po_date, net_price FROM sap_po_items").fetchone()
    assert tuple(row) == ("2025-01-31", 1234.5)

    conn.execute("UPDATE sap_po_items SET po_date='2025-01-31 15:00:00', net_price='1,234.50'")
    filters = retriever.QueryFilter(date_from="2025-01-31", date_to="2025-01-31")
    rows = retriever.search(conn, filters)
    assert [row["unit_price"] for row in rows] == [1234.5]


def test_sap_skips_headers_and_footers_and_sanitizes_invalid_fields(tmp_path):
    path = tmp_path / "po.xlsx"
    book = Workbook()
    header = ["Purchase Order", "PO Item", "Material Description",
              "PO Date", "PO Net Price", "PO Currency", "PO Quantity"]
    book.active.append(header)
    book.active.append(["PO123", 10, "Pump", "0000-09-15", "NaN", "rmb", "1,25"])
    book.active.append(header)
    book.active.append([None, None, "Grand total", None, 1000])
    book.active.append(["PO124", 1, "Motor", "2026-02-30", "inf", "usd", True])
    book.save(path)
    conn = db.connect(":memory:")
    info = import_file(conn, path)
    assert info["rows"] == 2
    rows = conn.execute("SELECT purchase_order, po_date, net_price, currency, po_qty "
                        "FROM sap_po_items ORDER BY row_no")
    assert list(map(tuple, rows)) == [("PO123", None, None, "CNY", None),
                                      ("PO124", None, None, "USD", None)]


def test_same_sap_export_relocated_or_copied_is_not_counted_twice(tmp_path):
    original = tmp_path / "orders.xlsx"
    book = Workbook()
    book.active.append(["Purchase Order", "PO Item", "Material Description"])
    book.active.append(["PO123", 1, "Pump"])
    book.save(original)
    conn = db.connect(":memory:")
    import_file(conn, original)
    other = tmp_path / "copy.xlsx"
    other.write_bytes(original.read_bytes())
    import_file(conn, other)
    assert conn.execute("SELECT count(*) FROM sap_po_items").fetchone()[0] == 1
    moved = tmp_path / "new" / original.name
    moved.parent.mkdir()
    original.rename(moved)
    import_file(conn, moved)
    assert [r[0] for r in conn.execute("SELECT path FROM sap_po_files")] == [str(moved)]


def test_order_splits_returns_and_ambiguous_units_remain_in_source_only(tmp_path):
    path = tmp_path / "po.xlsx"
    book = Workbook()
    book.active.append(["Purchase Order", "PO Item", "Material Description", "PO Quantity",
                        "PO Net Price", "PO Order Value", "PO Currency"])
    book.active.append(["PO1", 1, "Pump", 2, 120, 240, "CNY"])
    book.active.append(["PO1", 1, "Pump", 0, 0, 0, "CNY"])
    book.active.append(["PO1", 2, "Return", 1, 200, -200, "CNY"])
    book.active.append(["PO1", 3, "Pack", 1, 2, 200, "CNY"])
    book.active.append(["PO1", 4, "Split", 1, 500, 120, "CNY"])
    book.active.append(["PO1", 4, "Split", 0, 0, 380, "CNY"])
    book.save(path)
    conn = db.connect(":memory:")
    import_file(conn, path)
    assert conn.execute("SELECT count(*) FROM sap_po_items").fetchone()[0] == 6
    rows = retriever.search(conn, retriever.QueryFilter())
    assert sorted((r["product_name"], r["unit_price"]) for r in rows) == [
        ("Pack", None), ("Pump", 120), ("Split", 500)]
    assert retriever.stats(conn, retriever.QueryFilter())["median"] == 310


def test_sap_header_after_cover_and_blank_lines(tmp_path):
    path = tmp_path / "title.xlsx"
    book = Workbook()
    book.active.append(["采购订单导出"])
    book.active.append([])
    book.active.append(["Purchase Order", "PO Item", "Material Description"])
    book.active.append(["P123", 10, "Pump"])
    book.save(path)
    conn = db.connect(":memory:")
    import_file(conn, path)
    assert tuple(conn.execute("SELECT row_no, material_desc FROM sap_po_items").fetchone()) == (4, "Pump")


def test_sap_overwrite_with_existing_export_preserves_last_good_snapshot(tmp_path):
    import pytest
    conn = db.connect(":memory:")
    for order in ("First", "Other"):
        book = Workbook()
        book.active.append(["Purchase Order", "PO Item", "Material Description"])
        book.active.append([order, 1, "Pump"])
        path = tmp_path / f"{order}.xlsx"
        book.save(path)
        import_file(conn, path)
    path.write_bytes((tmp_path / "First.xlsx").read_bytes())
    with pytest.raises(ValueError, match="重复"):
        import_file(conn, path)
    assert sorted(r[0] for r in conn.execute("SELECT purchase_order FROM sap_po_items")) == ["First", "Other"]


def test_legacy_malformed_grouping_never_becomes_a_real_price():
    conn = db.connect(":memory:")
    conn.execute("INSERT INTO sap_po_files VALUES(1,'a','a','h',NULL,3,'now')")
    conn.executemany("INSERT INTO sap_po_items(sap_file_id,net_price,po_qty,order_value,created_at) "
                     "VALUES(1,?,1,?,'now')", [("1,23", None), ("1,234.50", 1234.50), ("1,23,456", None)])
    assert [r[0] for r in conn.execute("SELECT unit_price FROM (" + db.ALL_ITEMS_SQL +
                                      ") ORDER BY id")] == [None, 1234.5, None]


def test_sap_normalizes_vendor_aliases(tmp_path):
    path = tmp_path / "vendor.xlsx"
    book = Workbook()
    book.active.append(["Purchase Order", "PO Item", "Material Description", "Vendor Name"])
    book.active.append(["PO99", 10, "机器人本体", "上海发那科"])
    book.save(path)
    conn = db.connect(":memory:")
    import_file(conn, path)
    vendor = conn.execute("SELECT vendor_name FROM sap_po_items").fetchone()[0]
    assert vendor == "Fanuc"
