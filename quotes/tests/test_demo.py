"""路演测试始终生成独立临时包。离线运行，不连接正式库和 AI。"""
from collections import Counter
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
import threading
from urllib.parse import unquote

from fastapi.testclient import TestClient
import openpyxl
import pytest

from app import db, demo, launcher, masking
from app.demo.catalog import PRODUCTS
from app.ingestion.llm_client import FakeLLMClient
from app.ingestion.msg_parser import parse_msg
from app.ingestion.pdf_parser import parse_pdf
from app.web import server


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(demo, "HOME", tmp_path_factory.mktemp("showcase") / "demo")
        mp.setattr("app.ingestion.llm_client.LLMClient.__init__",
                   lambda *a, **k: pytest.fail("生成路演数据不应初始化模型"))
        demo.rebuild()
        yield demo.current()


@pytest.fixture
def client(bundle, monkeypatch):
    cfg = bundle.configure(dict(
        server.CFG, db_path_abs=Path("forbidden"),
        embed_model="other", embed_base_url="http://localhost:1234/v1", embed_api_key="lm-studio"))
    monkeypatch.setattr(server, "CFG", cfg)
    monkeypatch.setattr(server, "MODE", "demo")
    monkeypatch.setattr(server, "DEMO", bundle)
    monkeypatch.setattr(server, "_DB_LOCAL", threading.local())
    monkeypatch.setattr(server, "_CONN", None)
    monkeypatch.setattr(server, "BATCHES", server.OrderedDict())
    monkeypatch.setattr(masking, "_enabled", False)
    monkeypatch.setattr(masking, "_coefficient", 1.12)
    monkeypatch.setattr(db, "connect", lambda *a: pytest.fail("路演不能走正式写库入口"))
    monkeypatch.setattr(server, "get_query_llm", lambda: FakeLLMClient())
    with TestClient(server.app) as tc:
        yield tc


def test_read_only_bundle_and_counts(bundle, client):
    with closing(bundle.connect()) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM quote_items")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT COUNT(*) FROM supplier_contacts").fetchone()[0] == 150
        assert conn.execute("SELECT COUNT(DISTINCT price_status) FROM quote_items").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM sap_po_items WHERE abs(net_price*po_qty-order_value)>.001").fetchone()[0] == 0
    assert server.CFG["db_path_abs"] == bundle.database
    assert server.CFG["embed_model"] == "other"
    assert server.CFG["embed_base_url"] == "http://localhost:1234/v1"
    assert server.CFG["embed_api_key"] == "lm-studio"
    assert not server.CFG["query_model"]
    assert client.get("/api/environment").json()["mode"] == "demo"
    for path in ("/", "/static/index.html"):
        assert 'data-demo="true"' in client.get(path).text
    meta = client.get("/api/meta").json()
    assert meta["counts"] == {"quote": 5000, "sap": 10000}
    assert len(meta["suppliers"]) == 80 and all("（模拟）" in s for s in meta["suppliers"])
    assert len(meta["projects"]) == 30
    assert set(meta["categories"]) == {p.category for p in PRODUCTS}
    assert len(meta["categories"]) == 83
    coverage = client.get("/api/coverage", params={"project": "AURORA", "category": "7-Axis"}).json()
    assert coverage["quote"] == coverage["sap"] == 5
    assert coverage["years"] == [dict(year=y, quote=1, sap=1) for y in range(2022, 2027)]


def test_sources_and_restricted_paths(bundle, client, tmp_path):
    files = client.get("/api/files").json()["files"]
    assert Counter(f["file_type"] for f in files) == {".xlsx":105, ".pdf":1, ".png":1, ".msg":1}
    for item in files:
        key = item["path"]
        result = client.get("/api/source", params={"path": key})
        assert result.status_code == 200 and result.content == bundle.source(key).read_bytes()
        if key.endswith(".msg"):
            letter = parse_msg(bundle.source(key), tmp_path)
            assert letter.subject == item["email_subject"] and "铆接枪" in letter.body
        elif key.endswith(".pdf"):
            assert not parse_pdf(bundle.source(key)).needs_vision
        elif key.endswith(".png"):
            assert result.content.startswith(b"\x89PNG")
    for path in ["../raw_data/file.xlsx", "data/demo.db", "SAP/../CURRENT",
                 "raw_data/../../quotes/.env", "raw_data/unlisted.xlsx", "SAP/C:/unknown"]:
        assert client.get("/api/source", params={"path": path}).status_code == 400
    assert client.get("/api/demo/inquiry/4").status_code == 404
    assert client.get("/api/preview/q:1").json()["cell"] == "I2"
    assert client.get("/api/preview/s:1").json()["cell"] == "M2"


def test_source_rows_agree_with_every_spreadsheet(bundle):
    """直接读取每个工作表，对照库内引用及关键原始字段。"""
    with closing(bundle.connect()) as conn:
        checked = Counter()
        for origin, table in (("quote", "source_files"), ("sap", "sap_po_files")):
            for file in conn.execute(f"SELECT id,path FROM {table} WHERE path LIKE '%.xlsx'"):
                book = openpyxl.load_workbook(bundle.source(file["path"]), read_only=True, data_only=True)
                with closing(book):
                    source = book.active.iter_rows(min_row=2, values_only=True)
                    if origin == "quote":
                        sql = "SELECT * FROM quote_items WHERE source_file_id=? ORDER BY id"
                    else:
                        sql = "SELECT * FROM sap_po_items WHERE sap_file_id=? ORDER BY row_no"
                    stored = conn.execute(sql, (file["id"],))
                    for n, (r, item) in enumerate(zip(source, stored, strict=True), 2):
                        checked[origin] += 1
                        if origin == "quote":
                            assert item["source_location"] == f"{book.active.title}!R{n}"
                            assert r[:10] == tuple(item[k] for k in (
                                "item_project", "supplier", "category", "product_name", "spec",
                                "brand", "qty", "unit", "unit_price", "currency"))
                            assert r[10] == {0: "未税", 1: "含税", None: "待确认"}[item["tax_included"]]
                            assert r[11] == item["price_status"]
                            assert (r[12].date().isoformat() if r[12] else None) == item["quote_date"]
                        else:
                            assert item["row_no"] == n
                            assert r[:9] == tuple(item[k] for k in (
                                "purchase_order", "po_item", "wbs_element", "material", "material_desc",
                                "manufacturer", "manufacturer_part_no", "vendor_name", "vendor_code"))
                            assert r[9].date().isoformat() == item["po_date"]
                            assert r[10:15] == tuple(item[k] for k in (
                                "po_qty", "order_unit", "net_price", "currency", "order_value"))
                        price = r[8] if origin == "quote" else r[12]
                        if price is not None:
                            assert r.count(price) == 1
        assert checked == {"quote": 4997, "sap": 10000}


def test_demo_contacts_and_privacy(client):
    for text in ("做铆接枪的供应商有哪些？", "做滚床的供应商有哪些？", "七轴设备供应商", "视觉系统供应商"):
        body = client.post("/api/chat", json={"question": text}).json()
        assert body["history"]["company_count"] and body["company_count"] >= 5
    assert body["more"]
    mail = body["suppliers"][0]["contacts"][0]["emails"][0]
    assert mail["copyable"] and mail["address"].endswith(".example")
    assert client.post("/api/chat", json={"question":"涂胶代理商怎么联系？"}).json()["matched_count"]
    assert client.post("/api/masking", json={"enabled": True}).json()["enabled"]
    hidden = client.post("/api/chat", json={"question":"做铆接枪的供应商有哪些？"}).json()
    assert hidden["masked"] and "（模拟）" not in str(hidden)
    assert not hidden["suppliers"][0]["contacts"][0]["emails"][0]["copyable"]
    assert client.get("/api/preview/q:1").status_code == 403


def test_demo_three_inquiries_and_export(client, bundle):
    for i, count in enumerate([31, 19, 38], 1):
        content = client.get(f"/api/demo/inquiry/{i}").content
        result = client.post("/api/inquiry/upload", files={"file": ("sample.xlsx", content)}).json()
        assert result["count"] == count
        rows = result["results"]
        if i == 1:
            assert {r["tier"] for r in rows} == {"精确匹配", "相似匹配", "弱匹配", "无匹配"}
            assert any(len(r["currency_prices"]) > 1 for r in rows)
        draft = client.get("/api/inquiry/" + result["batch_id"] + "/draft.xlsx")
        assert "模拟" in unquote(draft.headers["content-disposition"])
        with closing(openpyxl.load_workbook(BytesIO(draft.content))) as book:
            exported = list(book.active.iter_rows(min_row=2))
            assert len(exported) == sum(max(1, len(r["currency_prices"])) for r in rows)
            for record in exported:
                match = rows[record[0].value - 2]
                assert record[1].value == match["product"] and record[7].value == match["tier"]
                prices = {p["currency"]: p["suggested_price"] for p in match["currency_prices"] or [match]}
                assert record[5].value == pytest.approx(prices[record[12].value])
                if record[10].hyperlink:
                    assert record[10].hyperlink.target.startswith((bundle.base / "raw_data").as_uri() + "/")
    assert client.post("/api/inquiry/upload", files={"file": ("other.xlsx", b"unapproved")}).status_code == 400


def test_demo_chat_citations_and_stream(client, monkeypatch):
    for enabled in (False, True):
        monkeypatch.setattr(masking, "_enabled", enabled)
        fake = FakeLLMClient([{"categories": ["7-Axis"], "metrics":["min"]},
                              {"matched": list(range(1, 6))}, "模拟最低成交价"])
        monkeypatch.setattr(server, "get_query_llm", lambda: fake)
        question = {"question": "七轴最低成交价", "project": "AURORA", "status": "成交价"}
        body = client.post("/api/chat", json=question).json()
        assert body["matched_count"] == 5 and body["masked"] == enabled
        assert min(r["unit_price"] for r in body["citations"]) == pytest.approx(98000 * (1.12 if enabled else 1))
        assert all(("source_path" in r) != enabled for r in body["citations"])
    stream = client.post("/api/chat/stream", json={"question": "滚床供应商"}).text
    assert "event: done" in stream and "supplier_contacts" in stream


def test_closed_on_missing_or_changed_file(bundle, monkeypatch):
    pointer = demo.HOME / "CURRENT"
    original = pointer.read_bytes()
    try:
        pointer.write_text("../escape 0")
        with pytest.raises(ValueError):
            demo.current()
        pointer.unlink()
        with pytest.raises(FileNotFoundError):
            demo.current()
    finally:
        pointer.write_bytes(original)
    victim = bundle.base / "inquiry" / demo.INQUIRIES[0]
    before = victim.read_bytes()
    try:
        victim.write_bytes(b"changed")
        with pytest.raises(ValueError):
            demo.current()
    finally:
        victim.write_bytes(before)
    def interrupted(folder):
        raise RuntimeError("interrupted")
    monkeypatch.setattr("app.demo.generate.populate", interrupted)
    with pytest.raises(RuntimeError, match="interrupted"):
        demo.rebuild()
    assert demo.current().database == bundle.database


def test_ports_cannot_cross_or_reset_running_service(monkeypatch):
    opened = []
    monkeypatch.setattr(launcher, "occupied", lambda _: True)
    monkeypatch.setattr(launcher, "running_mode", lambda port: "demo")
    monkeypatch.setattr(launcher, "open_when_ready", opened.append)
    launcher.launch("demo")
    with pytest.raises(RuntimeError):
        launcher.launch("production")
    with pytest.raises(RuntimeError):
        launcher.launch("reset")
    assert opened == ["demo"]


def test_demo_reseal_after_vector_prebuild(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "HOME", tmp_path / "demo")
    monkeypatch.setattr("app.ingestion.llm_client.LLMClient.__init__",
                       lambda *a, **k: pytest.fail("生成路演数据不应初始化模型"))
    sealed_orig = demo.rebuild()
    conn = db.connect(sealed_orig.database)
    try:
        with conn:
            conn.execute(
                "INSERT INTO item_vectors(item_id, text, vector) VALUES(1, 't', '[1.0, 0.0]')")
        conn.execute("PRAGMA journal_mode=DELETE")
    finally:
        conn.close()
    resealed = demo.reseal(sealed_orig)
    assert resealed.database == demo.current().database
    with closing(resealed.connect()) as ro_conn:
        assert ro_conn.execute("SELECT COUNT(*) FROM item_vectors").fetchone()[0] == 1
