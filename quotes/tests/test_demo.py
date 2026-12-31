"""路演测试始终生成独立临时包。离线运行，不连接正式库和 AI。"""
from collections import Counter
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
import threading
from urllib.parse import unquote

from fastapi.testclient import TestClient
from .http_client import signed_in_client
import openpyxl
import pytest

from app import db, demo, launcher, masking
from app.demo.catalog import FREQUENT_PRODUCTS, PRODUCTS
from app.query import embeddings, retriever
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
    with signed_in_client(server.app) as tc:
        yield tc


def test_read_only_bundle_and_counts(bundle, client):
    with closing(bundle.connect()) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM quote_items")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT COUNT(*) FROM supplier_contacts").fetchone()[0] == 110
        assert conn.execute("SELECT COUNT(DISTINCT price_status) FROM quote_items").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM sap_po_items WHERE abs(net_price*po_qty-order_value)>.001").fetchone()[0] == 0
    assert server.CFG["db_path_abs"] == bundle.database
    assert server.CFG["embed_model"] == "other"
    assert server.CFG["embed_base_url"] == "http://localhost:1234/v1"
    assert server.CFG["embed_api_key"] == "lm-studio"
    assert not server.CFG["query_model"]
    assert client.get("/api/environment").json()["mode"] == "demo"
    with TestClient(server.app) as guest:
        assert 'data-mode="demo"' in guest.get("/").text
        assert guest.get("/api/environment").json() == {"app": "QuoteIntel", "mode": "demo"}
        assert guest.get("/api/demo/forms/1").status_code == 401
    for path in ("/", "/static/index.html"):
        assert 'data-demo="true"' in client.get(path).text
    meta = client.get("/api/meta").json()
    assert meta["counts"] == {"quote": 1020, "sap": 937}
    assert sum(meta["counts"].values()) <= 2000
    assert len(meta["suppliers"]) == 60 and all("（模拟）" in s for s in meta["suppliers"])
    assert len(meta["projects"]) == 6
    assert set(meta["categories"]) == {p.category for p in PRODUCTS}
    assert len(meta["categories"]) == 82
    coverage = client.get("/api/coverage", params={"project": "AURORA", "category": "7-Axis"}).json()
    assert coverage["quote"] == coverage["sap"] == 5
    assert coverage["years"] == [dict(year=y, quote=1, sap=1) for y in range(2022, 2027)]


def test_demo_names_and_order_provenance(bundle):
    with closing(bundle.connect()) as conn:
        pairs = set(map(tuple, conn.execute("SELECT DISTINCT category,product_name FROM quote_items")))
        assert {("7-Axis", "七轴滑台"), ("Robot 机器人", "机器人本体"),
                ("Welding Gun 焊枪", "电伺服焊枪"), ("Vision 视觉", "抓件视觉引导"),
                ("Commercial 商务费用", "机器人调试"),
                ("Sealing 涂胶", "55加仑自动涂胶系统（线状轨迹胶）"),
                ("Sealing 涂胶", "5加仑自动涂胶系统（线状轨迹胶）")} <= pairs
        # 订单只能从同一项目、供方、设备、规格和币种的未税报价产生，每笔报价最多一次。
        links = conn.execute("""
            SELECT s.id, q.id FROM sap_po_items s LEFT JOIN quote_items q
            ON s.wbs_element LIKE q.item_project || '-BIW-%' AND s.vendor_name=q.supplier
            AND s.category=q.category AND s.material_desc=q.product_name
            AND s.manufacturer_part_no=q.spec AND s.manufacturer=q.brand
            AND s.order_unit=q.unit AND s.po_qty=q.qty AND s.currency=q.currency
            AND s.po_date=date(q.quote_date,'+7 days') AND q.tax_included=0
            AND s.net_price<q.unit_price AND q.price_status IN ('本次报价','历史报价')
        """).fetchall()
        assert all(q is not None for s, q in links)
        assert set(map(tuple, links)) == set(map(tuple, conn.execute(
            "SELECT sap_id,quote_id FROM demo_sap_quotes")))
        assert len(links) == len({s for s, q in links}) == len({q for s, q in links})


def test_frequent_products_and_sap_vectors(bundle):
    added = {(p.category, p.name, p.spec) for p in FREQUENT_PRODUCTS}
    assert len(added) == len(FREQUENT_PRODUCTS) == 755
    assert ("Robot 机器人", "机器人系统（工位均价）") in {(c, n) for c, n, _ in added}
    assert {("7-Axis", "机器人七轴（含底座）", "9M"),
            ("APC Conveyor", "APC输送线", "4m，8托盘，托物式"),
            ("其他", "接近开关", "BES M12MI-PSC40B-S04G"),
            ("其他", "直线导轨", "SHS25C2QZSSC1+340L")} <= added
    # 用内存副本模拟只读预建索引。两表的自增编号不能直接互用。
    with closing(bundle.connect()) as src, closing(sqlite3.connect(":memory:")) as conn:
        src.backup(conn)
        conn.row_factory = sqlite3.Row
        assert len(conn.execute("SELECT DISTINCT category,product_name FROM quote_items").fetchall()) >= 600
        sap, quote = conn.execute("""
            SELECT s.id,l.quote_id FROM sap_po_items s JOIN demo_sap_quotes l ON l.sap_id=s.id
            WHERE s.material_desc='接近开关' AND s.id<>l.quote_id LIMIT 1
        """).fetchone()
        conn.execute("INSERT INTO item_vectors(item_id,text,vector) VALUES(?,'test','[1,0]')", (quote,))
        conn.execute("PRAGMA query_only=ON")

        class LocalEmbedding:
            def embed(self, texts):
                assert texts == ["接近开关"]
                return [[1, 0]]

        for origin, uid in [(None, {f"s:{sap}", f"q:{quote}"}), ("sap", {f"s:{sap}"}),
                            ("quote", {f"q:{quote}"})]:
            hits = embeddings.semantic_search(conn, LocalEmbedding(), "接近开关",
                                              scope=retriever.QueryFilter(origin=origin))
            assert {r["uid"] for r in hits} == uid
            assert all(r["product_name"] == "接近开关" and "vector" not in r for r in hits)


def test_sources_and_restricted_paths(bundle, client, tmp_path):
    files = client.get("/api/files").json()["files"]
    assert Counter(f["file_type"] for f in files) == {".xlsx":35, ".pdf":1, ".png":1, ".msg":1}
    for item in files:
        key = item["path"]
        result = client.get("/api/source", params={"path": key})
        assert result.status_code == 200 and result.content == bundle.source(key).read_bytes()
        if key.endswith(".msg"):
            letter = parse_msg(bundle.source(key), tmp_path)
            assert letter.subject == item["email_subject"] and "气动拉铆枪" in letter.body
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
        assert checked == {"quote": 1017, "sap": 937}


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
    from app.matching import inquiry, matcher

    for i, count in enumerate([31, 19, 38], 1):
        content = client.get(f"/api/demo/inquiry/{i}").content
        with closing(bundle.connect()) as conn:
            for line in inquiry.parse_inquiry_xlsx(BytesIO(content)):
                assert matcher.guess_category(conn, line) == line.category, line.product
        result = client.post("/api/inquiry/upload", files={"file": ("sample.xlsx", content)}).json()
        assert result["count"] == count
        rows = result["results"]
        if i == 1:
            assert Counter(r["tier"] for r in rows) == {"精确匹配": 28, "相似匹配": 1, "弱匹配": 1, "无匹配": 1}
            assert any(len(r["currency_prices"]) > 1 for r in rows)
        draft = client.get("/api/inquiry/" + result["batch_id"] + "/draft.xlsx")
        assert "模拟" in unquote(draft.headers["content-disposition"])
        with closing(openpyxl.load_workbook(BytesIO(draft.content))) as book:
            exported = list(book.active.iter_rows(min_row=2))
            assert len(exported) == sum(max(1, len(r["currency_prices"])) for r in rows)
            for record in exported:
                match = rows[record[0].value - 2]
                assert record[1].value == match["product"] and record[7].value == match["tier"]
                prices = {}
                for p in match["currency_prices"] or [match]:
                    tax = {0: "未税", 1: "含13%"}.get(p["tax_included"], "税别未知")
                    scope = f"{tax} / {p['unit'] or '单位未知'}"
                    prices[p["currency"], scope] = p["suggested_price"]
                assert record[5].value == pytest.approx(prices[record[12].value, record[13].value])
                if record[10].hyperlink:
                    assert record[10].hyperlink.target.startswith((bundle.base / "raw_data").as_uri() + "/")
    assert client.post("/api/inquiry/upload", files={"file": ("other.xlsx", b"unapproved")}).status_code == 422


def test_form_templates_are_sealed_and_distinct(client, bundle):
    from app.demo import rfq

    info = client.get("/api/environment").json()
    assert len(info["forms"]) == 4
    with closing(bundle.connect()) as conn:
        names = {r[0] for r in conn.execute("SELECT DISTINCT product_name FROM quote_items")}
    for i, name in enumerate(info["forms"], 1):
        template = client.get(f"/api/demo/forms/{i}").content
        lines = rfq.parse(BytesIO(template))
        assert len(lines) == 10 and all(ln.product not in names for ln in lines)
        assert len({(ln.sheet, ln.price_cell) for ln in lines}) == len(lines)
        assert all(ln.qty > 0 and ln.scale == (10000 if i == 1 else 1) for ln in lines)
        resp = client.post("/api/inquiry/upload", files={"file": (name, template+b"edit")})
        assert resp.status_code == 422 or not resp.json().get("form") or resp.json()["form"].get("equipment")
    assert len({ln.sheet for ln in lines}) == 2
    assert client.get("/api/demo/forms/0").status_code == 404
    assert client.get("/api/demo/forms/5").status_code == 404


def test_form_semantic_choice_and_price_guard(client, monkeypatch, bundle):
    import json
    from types import SimpleNamespace

    class Model:
        def chat_json(self, system, user, *, on_usage):
            payload = json.loads(user)
            catalog = {spec.split()[0]: i for i, _, spec in payload["catalog"] if "加强型" not in spec}
            assert all(len(entry) == 3 for entry in payload["catalog"])
            assert "（模拟）" not in user and "unit_price" not in user
            on_usage(SimpleNamespace(total_tokens=321))
            # 第 2 条错选第 1 条的 4m 动力滚床，第 3 条返回不存在的编号。
            return {"items": [{"line": 1, "choice": catalog["PB4"], "price": 0.01},
                              {"line": 2, "choice": catalog["PB4"]},
                              {"line": 3, "choice": -4},
                              {"line": 7, "choice": catalog["SL5"]}]}

    monkeypatch.setattr(server, "get_query_llm", Model)
    template = client.get("/api/demo/forms/3").content
    result = client.post("/api/inquiry/upload", files={"file": ("any.xlsx", template)}).json()
    assert result["form"]["tokens"] == 321 and result["form"]["ai"] == 1
    assert all(r["suggested_price"] is None for r in result["results"][1:])
    first = result["results"][0]
    assert first["matched_name"] == "Fixed Power Roller Bed" and first["target"] == "G8"
    with closing(bundle.connect()) as conn:
        source = conn.execute("SELECT * FROM quote_items WHERE id=?", (int(first["ref"][2:]),)).fetchone()
        assert source["unit_price"] == first["suggested_price"] > 1
        assert source["currency"] == "CNY" and source["tax_included"] == 0
    assert client.get("/api/inquiry/expired/filled.xlsx").status_code == 404


def test_form_outage_does_not_invent_usage_or_prices(client, monkeypatch):
    from app.demo import rfq

    class Unavailable:
        def chat_json(self, *args, **kwargs):
            raise TimeoutError()

    monkeypatch.setattr(server, "get_query_llm", Unavailable)
    template = client.get("/api/demo/forms/1").content
    result = client.post("/api/inquiry/upload", files={"file": ("cn.xlsx", template)}).json()
    f = result["form"]
    assert f["tokens"] is None and f["failed"] and f["ai"] == 0 and f["rules"] == 7
    rows = result["results"]
    assert sum(r["suggested_price"] is not None for r in rows) == 7
    assert client.get(f"/api/inquiry/{result['batch_id']}/cost",
                      params={"revision":f["revision"]}).status_code == 409
    assert rows[0]["scale"] == 10000 and rows[0]["target"] == "I7"
    try:
        rfq.runtime()
    except FileNotFoundError:
        pytest.skip("验证原格式回填需要 Codex 表格运行环境")
    url = "/api/inquiry/" + result["batch_id"] + "/filled.xlsx"
    monkeypatch.setattr(masking, "_enabled", True)
    filled = client.get(url)
    assert filled.status_code == 200 and "已回填" in unquote(filled.headers["content-disposition"])
    with closing(openpyxl.load_workbook(BytesIO(filled.content), data_only=True)) as book:
        ws = book.active
        assert ws["I7"].value == pytest.approx(masking.mask_price(rows[0]["suggested_price"]) / 10000)
        assert ws["K7"].value == "Masked"
        assert ws["I11"].value is None and not ws["J17"].value
        assert not book["Total Cost"]["D31"].value
        assert book["Basis"]["G11"].value.startswith("Masked")
    resp_re = client.post("/api/inquiry/upload", files={"file": ("cn.xlsx", filled.content)})
    assert resp_re.status_code == 422 or resp_re.json().get("form", {}).get("equipment")


def test_demo_customer_equipment_draft_and_clean_fill_roundtrip(client):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "设备清单"
    ws.append(["设备名称", "数量", "单位", "单价", "备注"])
    ws.append(["换枪盘-工具侧", 2, "套", None, "搬运"])
    ws.append(["换枪盘-工具侧", 1, "个", None, "搬运"])
    ws.append(["未命中设备", 1, "套", None, ""])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = client.post("/api/inquiry/upload", files={"file": ("customer.xlsx", buf)})
    assert r.status_code == 200
    body = r.json()
    assert body["form"]["equipment"] is True
    assert body["results"][0]["suggested_price"] is not None
    assert body["results"][1]["suggested_price"] == body["results"][0]["suggested_price"]
    assert body["results"][2]["suggested_price"] is None

    bid = body["batch_id"]
    draft = client.get(f"/api/inquiry/{bid}/draft.xlsx")
    assert draft.status_code == 200
    dwb = openpyxl.load_workbook(BytesIO(draft.content))
    dws = dwb["设备清单"]
    assert dws["F1"].value == "建议单价" and dws["G1"].value == "修改单价"
    assert dws["F2"].value == round(body["results"][0]["suggested_price"])
    assert dws["G2"].value == dws["F2"].value
    assert dws["F2"].fill.fill_type == "solid"
    assert dws["G2"].fill.fill_type is None
    assert "模拟询比价.xlsx" in (dws["J2"].value or "")

    # 编辑「修改单价」并上传回填为干净无色正式原表
    dws["G2"] = 33000
    dws["G4"] = 9000
    edited = BytesIO()
    dwb.save(edited)
    edited_bytes = edited.getvalue()
    for url in (f"/api/inquiry/{bid}/fill-from-draft", "/api/inquiry/fill-from-draft"):
        r_fill = client.post(url, files={"file": ("customer_核价草稿.xlsx", BytesIO(edited_bytes))})
        assert r_fill.status_code == 200
        assert r_fill.headers["X-Fill-Filled"] == "3"
        assert r_fill.headers["X-Fill-Modified"] == "1"
        assert r_fill.headers["X-Fill-Added"] == "1"
        fwb = openpyxl.load_workbook(BytesIO(r_fill.content))
        fws = fwb["设备清单"]
        assert fws["D2"].value == 33000
        assert fws["D3"].value == dws["F3"].value
        assert fws["D4"].value == 9000
        assert fws["D2"].fill.fill_type is None
        assert fws["F1"].value is None and fws["G2"].value is None


@pytest.mark.parametrize("index,overseas", [(1, False), (4, True)])
def test_demo_project_costs(client, bundle, index, overseas):
    from app.demo import rfq
    from app.matching.matcher import MatchResult
    try:
        rfq.runtime()
    except FileNotFoundError:
        pytest.skip("成本回填需要 Codex 表格运行环境")
    key = list(rfq.FORMS)[index-1]
    lines = rfq.parse(BytesIO(rfq.original(key)))
    matches = [MatchResult(ln.row_index, "精确匹配", 1000, currency="CNY", quote_item_ids=[1])
               for ln in lines]
    with closing(bundle.connect()) as conn:
        content = rfq.fill(key, lines, matches, False, conn=conn)
    with closing(openpyxl.load_workbook(BytesIO(content), data_only=True)) as wb:
        sc, labour, basis = wb["Total Cost"], wb["Manpower"], wb["Basis"]
        assert sc["D3"].value and labour["F3"].value
        assert basis["F30"].value == pytest.approx(basis["F17"].value * .60)
        original = sum(ln.qty for ln in lines)*1000
        assert basis["F6"].value == pytest.approx(original)
        extra = sum(basis[f"F{n}"].value for n in range(11, 15))
        assert sc["D4"].value + sc["D10"].value == pytest.approx(original + extra)
        assert (sc["D21"].value > 0) == overseas
        if overseas:
            tax_base = sum(sc[f"D{n}"].value for n in (4, 5, 6, 10, 14, 17)) + basis["F30"].value
            assert sc["D21"].value == pytest.approx(tax_base * .023 / .85)
        cost = sc["D24"].value
        assert labour["F47"].value == pytest.approx(cost * .0025)
        assert labour["F48"].value == pytest.approx(cost * .002)
        assert sc["D31"].value == pytest.approx(cost / .87)
        assert sc["D48"].value + sc["D49"].value == pytest.approx(1)
        assert sc["D50"].value == pytest.approx(labour["F56"].value / cost)
        assert labour["J23"].value == pytest.approx(max(0, basis["F37"].value - 70))
        assert [sc[f"D{n}"].value for n in range(37, 40)] == [0, 0, 0]
        assert not any(c.data_type == "e" for sheet in wb for row in sheet for c in row)


def test_cost_scenario_api(client):
    from app.demo import rfq
    from app.matching.matcher import MatchResult
    try:
        rfq.runtime()
    except FileNotFoundError:
        pytest.skip("路演成本预览需要 Codex 表格运行环境")
    key = list(rfq.FORMS)[2]
    lines = rfq.parse(BytesIO(rfq.original(key)))
    matches = [MatchResult(ln.row_index, "相似匹配", 1000, currency="CNY", quote_item_ids=[1])
               for ln in lines]
    server.BATCHES["scenario"] = (lines, matches, key)
    prefix = "/api/inquiry/scenario/"
    revision = server._MASK_REVISION
    assert client.get(prefix + "cost?revision=wrong").status_code == 409
    response = client.get(prefix + "cost", params={"revision":revision})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    model = response.json()
    assert model["ready"] and model["project"] == "EN01"
    assert len(model["jobs"]) == 42 and len(model["lines"]) == 20
    assert [r["bp"] for r in model["rates"]] == [25,20,100,100,149,1300]
    hours = [j["hours"] for j in model["jobs"]]
    hours[5] += 40.5
    assert model["jobs"][5]["row"] == 9
    # Independently calculate the new gross-up, changing all rates.
    direct = sum(x["value"] for x in model["lines"] if x["row"] <= 19) - model["reserves"]
    tax = next(x["value"] for x in model["lines"] if x["row"] == 21)
    direct += model["jobs"][5]["rate"] * 40.5
    cost = (direct * 1.02 + tax) * 1.015 / (.985 - .008 * 1.02 * 1.015)
    params = dict(revision=revision, hours=hours, basis_points=[50,30,200,150,150,1500],
                  cost_cents=round(cost*100), price_cents=round(cost/.85*100))
    url = prefix + "filled.xlsx"
    for change in ({"hours":hours[:-1]}, {"hours":[-1]*42}, {"hours":[1.001]*42},
                   {"basis_points":[10000]*6}, {"hours":["=A1"]*42}, {"equipment":100}):
        assert client.post(url, json=params | change).status_code == 422
    assert client.post(url, json=params | {"revision":"expired"}).status_code == 409
    assert client.post(url, json=params | {"price_cents":1}).status_code == 409
    result = client.post(url, json=params)
    assert result.status_code == 200
    with closing(openpyxl.load_workbook(BytesIO(result.content), data_only=True)) as book:
        assert book["Manpower"]["D9"].value == hours[5]
        assert book["Basis"]["D46"].value == .15
        assert book["Total Cost"]["D24"].value == pytest.approx(cost)
        assert book["Cost Breakdown"]["J21"].value == pytest.approx(cost/.85)
        assert book["Manpower"]["F47"].value == pytest.approx(cost*.005)
    with closing(openpyxl.load_workbook(BytesIO(result.content))) as book:
        assert book["Total Cost"]["D31"].data_type == "f"
    # Online overrides are ranked above manual hours. Recompute the new cost
    # independently of both the web calculation graph and the export engine.
    changes = {f"Resources!{col}9": value for col, value in zip(
        "DEFGHIJKLM", [265, 196, 202, 150, 295, 20, 20, 10, 30, 20], strict=True)}
    changes.update({"Plan!E9": 1, "Monthly!D24": 0.8, "FCA!G31": 15, "FCA!J31": 16})
    blended = (265 * 20 + 196 * 20 + 202 * 10 + 150 * 30 + 295 * 20) / 100
    direct += blended * 160 - model["jobs"][5]["rate"] * hours[5]
    updated = (direct * 1.02 + tax) * 1.015 / (.985 - .008 * 1.02 * 1.015)
    revised = params | dict(advanced=changes, cost_cents=round(updated * 100),
                            price_cents=round(updated / .85 * 100))
    result = client.post(url, json=revised)
    assert result.status_code == 200
    with closing(openpyxl.load_workbook(BytesIO(result.content), data_only=True)) as book:
        assert book["Plan"]["D9"].value == hours[5]
        assert book["Resources"]["N9"].value == pytest.approx(1)
        assert book["Manpower"]["D9"].value == 160
        assert book["Manpower"]["E9"].value == pytest.approx(blended)
        assert book["Manpower"]["F9"].value == pytest.approx(34624)
        assert book["Total Cost"]["D24"].value == pytest.approx(updated, abs=.005)
        assert book["FCA"]["G32"].value > 0 and book["FCA"]["J32"].value > 0
    # A bad work split on a zero-hour line must not slip through the price check.
    assert client.post(url, json=revised | {"advanced": changes | {"Resources!I25": 50}}).status_code == 409
    assert client.post(url, json=revised | {"fca_cents": [1, 2]}).status_code == 409
    assert client.post(url, json=revised | {"advanced": changes | {"Total Cost!D31": 1}}).status_code == 409
    lines0, matches0, _ = server.BATCHES["scenario"]
    assert all(m.suggested_price == 1000 for m in matches0)
    server.BATCHES["scenario"] = (lines0, matches0, None)
    assert client.post(url, json=params).status_code == 404


def test_saved_demo_quotes(client, monkeypatch, tmp_path):
    from app.demo import rfq, rfq_match
    monkeypatch.setattr(demo, "HOME", tmp_path / "demo")
    key = next(iter(rfq.FORMS))
    lines = rfq.parse(BytesIO(rfq.original(key)))
    matches = [rfq_match.FormMatch(line.row_index, "相似匹配", 1000, currency="CNY",
                                  quote_item_ids=[1], method="AI 语义匹配") for line in lines]
    batch = server._register_batch(lines, matches, key, {"ai": 10}, {"ready": True})
    checked = []
    monkeypatch.setattr(server, "_form_output", lambda batch_id, **kw: checked.append(kw))
    settings = dict(hours=[10]*42, basis_points=[25,20,100,100,149,1300],
                    advanced={"Resources!I9": 50}, revision=server._MASK_REVISION,
                    price_cents=10000, cost_cents=8700, fca_cents=[9700,9200])
    url = "/api/inquiry/" + batch["batch_id"] + "/plans"
    library = "/api/demo/plans"
    for name in ("初始", "调整"):
        res = client.post(url, json=dict(name=name, settings=settings))
        assert res.status_code == 200
        settings["hours"][5] += 40
    assert len(checked) == 2
    assert client.post(url, json=dict(name=" ", settings=settings)).status_code == 422
    server.BATCHES.clear()
    monkeypatch.setattr(server, "FORM_META", {})
    monkeypatch.setattr(server, "_MASK_REVISION", "new")
    monkeypatch.setattr(server, "get_query_llm", lambda: pytest.fail("方案载入不应调用模型"))
    plans = client.get(library).json()
    assert [p["name"] for p in plans] == ["调整", "初始"]
    for plan,hours in zip(plans, [50,10], strict=True):
        path = library + "/" + plan["id"]
        restored = client.post(path + "/open").json()
        assert restored["settings"]["hours"][5] == hours
        assert restored["settings"]["advanced"] == {"Resources!I9": 50}
        assert restored["form"]["revision"] == "new"
        assert restored["results"][0]["ref"] == "Q-0001"
        assert server.BATCHES[restored["batch_id"]][1] == matches
    monkeypatch.setattr(masking, "_enabled", True)
    assert client.get(library).status_code == 409
    assert client.post(path + "/open").status_code == 409
    monkeypatch.setattr(masking, "_enabled", False)
    assert client.delete(path).status_code == 200
    assert client.post(path + "/open").status_code == 404
    assert len(client.get(library).json()) == 1
    monkeypatch.setattr(server, "DEMO", None)
    assert client.get(library).status_code == 404
    assert client.post(url, json=dict(name="正式", settings=settings)).status_code == 404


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
