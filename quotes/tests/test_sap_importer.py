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
