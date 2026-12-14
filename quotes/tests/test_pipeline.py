import openpyxl

from datetime import datetime, timezone

from app import db
from app.ingestion import pipeline
from app.ingestion.llm_client import FakeLLMClient, LLMError
from app.ingestion.pipeline import build_work_units

XLSX_REPLY = {"items": [
    {"supplier": "冠宇", "category": "Roller bed 滚床", "product_name": "高速固定滚床",
     "spec": None, "qty": 9, "unit_price": 30375, "currency": "CNY",
     "tax_included": False, "price_status": "成交价", "terms": None}],
    "email_terms": None, "supplier_name": "江苏冠宇"}

MSG_BODY_REPLY = {"items": [], "email_terms": "价格为电汇价格，承兑需重新议价",
                  "supplier_name": "FANUC"}

def _make_data(tmp_path):
    d = tmp_path / "BAIC" / "Roller bed"
    d.mkdir(parents=True)
    wb = openpyxl.Workbook(); wb.active.append(["设备", "数量", "单价"])
    wb.active.append(["高速固定滚床", 9, 30375]); wb.save(d / "冠宇报价.xlsx")
    return d

def test_pipeline_ingests_and_is_idempotent(tmp_path, monkeypatch):
    d = _make_data(tmp_path)
    # 邮件附件名与数据文件同名 -> 条款应关联到该报价文件
    class _Msg:
        subject = "回复: 询价-滚床"; sender = "a@b.c"
        # parse_msg 会调用 date.isoformat()，stub 须与真实 extract_msg 一致返回 datetime
        date = datetime(2026, 9, 4, tzinfo=timezone.utc)
        body = "正文"
        attachments = []
        def close(self): pass
    monkeypatch.setattr(pipeline.msg_parser.extract_msg, "openMsg", lambda p: _Msg())
    (d.parent / "回复-滚床.msg").write_bytes(b"m")
    class Attachment:
        longFilename = "冠宇报价.xlsx"
        data = (d / longFilename).read_bytes()
    _Msg.attachments = [Attachment()]
    _Msg.body = "电汇价"

    conn = db.connect(":memory:")
    # 文件按路径排序：BAIC/Roller bed/冠宇报价.xlsx 先于 BAIC/回复-滚床.msg
    # （'R' U+0052 < '回' U+56DE），Fake 响应按此顺序
    fake = FakeLLMClient(chat_responses=[XLSX_REPLY, MSG_BODY_REPLY])
    report = pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    assert db.count_items(conn) == 1
    row = db.search_items(conn)[0]
    assert row["terms"] == "电汇价"                    # 邮件条款已关联
    sf = conn.execute("SELECT email_subject FROM source_files WHERE path LIKE '%冠宇%'").fetchone()
    assert sf["email_subject"] == "回复: 询价-滚床"    # 附件文件带邮件元数据

    # 幂等：哈希未变 -> 不再调用 LLM、不重复入库。
    # 旧版仅靠 fake2 响应耗尽抛错保护，但异常会被管道 except 吞掉导致假绿；
    # 这里额外对 chat_json 计数，硬断言未变化文件不触发任何 LLM 调用。
    fake2 = FakeLLMClient(chat_responses=[])
    calls = []
    orig_chat = fake2.chat_json
    def _counting(*a, **k):
        calls.append(1)
        return orig_chat(*a, **k)
    fake2.chat_json = _counting
    pipeline.run_ingestion(tmp_path, conn, fake2, tmp_path / "review2.csv")
    assert db.count_items(conn) == 1
    assert not calls   # 未变化文件不得触发任何 LLM 调用
    assert (tmp_path / "review.csv").exists()

def _make_big_data(tmp_path, n_rows=500):
    d = tmp_path / "CM" / "ledger"
    d.mkdir(parents=True)
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["设备", "数量", "单价"])
    for i in range(n_rows - 1):
        ws.append([f"滚床{i}", 1, 1000 + i])
    f = d / "台账.xlsx"; wb.save(f)
    return d

class _Rec:
    def __init__(self, path, file_type=".xlsx"):
        self.path = str(path); self.file_type = file_type

def test_build_work_units_small_xlsx_single(tmp_path):
    d = _make_big_data(tmp_path, n_rows=10)
    units = build_work_units(_Rec(d / "台账.xlsx"), tmp_path,
                             payload_max_chars=60_000, xlsx_max_rows=400,
                             chunk_rows=220, chunk_chars=30_000)
    assert len(units) == 1 and units[0].chunk_index == 0 and units[0].n_chunks == 1

def test_build_work_units_large_xlsx_chunked(tmp_path):
    d = _make_big_data(tmp_path, n_rows=500)      # 500 行 > 400 → 分片
    units = build_work_units(_Rec(d / "台账.xlsx"), tmp_path,
                             payload_max_chars=60_000, xlsx_max_rows=400,
                             chunk_rows=220, chunk_chars=30_000)
    assert len(units) == 3                        # 220+220+59
    assert [u.chunk_index for u in units] == [0, 1, 2]
    assert all(u.n_chunks == 3 for u in units)
    assert all(u.images is None for u in units)
    assert "第1/3片" in units[0].payload and "第3/3片" in units[2].payload

def test_build_work_units_unsupported_type(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        build_work_units(_Rec(tmp_path / "a.doc", file_type=".doc"), tmp_path,
                         60_000, 400, 220, 30_000)

def _reply(tag):
    return {"items": [{"supplier": "冠宇", "category": "Roller bed 滚床",
                       "product_name": f"滚床-{tag}", "spec": None, "qty": 1,
                       "unit_price": 100, "currency": "CNY", "tax_included": False,
                       "price_status": "成交价", "terms": None,
                       "source_location": f"台账!R{tag}"}],
            "email_terms": None, "supplier_name": "冠宇"}

def test_pipeline_chunks_large_xlsx_and_resumes(tmp_path):
    d = _make_big_data(tmp_path, n_rows=500)      # > 400 行 → 3 片（220+220+59）
    conn = db.connect(":memory:")
    fake = FakeLLMClient(chat_responses=[_reply(1), _reply(2), _reply(3)])
    report = pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    assert db.count_items(conn) == 3
    rows = conn.execute("SELECT chunk_index, chunk_total FROM source_files "
                        "WHERE path LIKE '%台账%' ORDER BY chunk_index").fetchall()
    assert [r["chunk_index"] for r in rows] == [0, 1, 2]
    assert all(r["chunk_total"] == 3 for r in rows)
    # 续跑：全部片已完成 → 零 LLM 调用
    fake2 = FakeLLMClient(chat_responses=[])
    calls = []
    orig = fake2.chat_json
    fake2.chat_json = lambda *a, **k: calls.append(1) or orig(*a, **k)
    pipeline.run_ingestion(tmp_path, conn, fake2, tmp_path / "review2.csv")
    assert not calls and db.count_items(conn) == 3
    assert report.exists()

def test_pipeline_chunk_failure_isolation_and_resume(tmp_path):
    d = _make_big_data(tmp_path, n_rows=500)
    conn = db.connect(":memory:")
    # extractor 单元抽取共尝试 3 次，每次重试消耗一个预设响应：
    # 失败片需 3 个异常实例才能三次重试皆败，最终按片隔离失败
    fake = FakeLLMClient(chat_responses=[_reply(1), LLMError("boom"),
                                         LLMError("boom"), LLMError("boom"),
                                         _reply(3)])
    pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    assert db.count_items(conn) == 2              # 失败片不拖垮其余片
    text = (tmp_path / "review.csv").read_text(encoding="utf-8-sig")
    assert "ERROR" in text and "第2/3片" in text
    # 续跑：只补失败的第 2 片
    fake2 = FakeLLMClient(chat_responses=[_reply(2)])
    calls = []
    orig = fake2.chat_json
    fake2.chat_json = lambda *a, **k: calls.append(1) or orig(*a, **k)
    pipeline.run_ingestion(tmp_path, conn, fake2, tmp_path / "review3.csv")
    assert len(calls) == 1                        # 仅重跑缺失片
    assert db.count_items(conn) == 3

def test_pipeline_small_xlsx_stays_single_row(tmp_path):
    d = _make_big_data(tmp_path, n_rows=10)
    conn = db.connect(":memory:")
    fake = FakeLLMClient(chat_responses=[_reply(1)])
    pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    rows = conn.execute("SELECT chunk_index, chunk_total FROM source_files "
                        "WHERE path LIKE '%台账%'").fetchall()
    assert len(rows) == 1 and rows[0]["chunk_index"] == 0 and rows[0]["chunk_total"] == 1

MSG_ITEM_REPLY = {"items": [
    {"supplier": "FANUC", "category": "Robot", "product_name": "邮件报价品",
     "spec": None, "qty": 1, "unit_price": 5000, "currency": "CNY",
     "tax_included": False, "price_status": "成交价", "terms": None}],
    "email_terms": "电汇价", "supplier_name": "FANUC"}

def test_pipeline_msg_ingests_without_error(tmp_path, monkeypatch):
    d = tmp_path / "BAIC"
    d.mkdir(parents=True)
    class _Msg:
        subject = "回复: 询价-滚床"; sender = "a@b.c"
        # parse_msg 会调用 date.isoformat()，stub 须与真实 extract_msg 一致返回 datetime
        date = datetime(2026, 9, 4, tzinfo=timezone.utc)
        body = "正文"
        attachments = []
        def close(self): pass
    monkeypatch.setattr(pipeline.msg_parser.extract_msg, "openMsg", lambda p: _Msg())
    (d / "询价邮件.msg").write_bytes(b"m")
    conn = db.connect(":memory:")
    fake = FakeLLMClient(chat_responses=[MSG_ITEM_REPLY])
    pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    assert db.count_items(conn) == 1               # .msg 必须实际入库
    text = (tmp_path / "review.csv").read_text(encoding="utf-8-sig")
    assert "ERROR" not in text                     # 失败不得被吞进 ERROR 行

def test_pipeline_corrupt_xlsx_isolated_to_review(tmp_path):
    d = tmp_path / "CM"
    d.mkdir(parents=True)
    (d / "坏文件.xlsx").write_bytes(b"not xlsx")   # 损坏 xlsx（BadZipFile）
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["设备", "数量", "单价"]); ws.append(["高速固定滚床", 9, 30375])
    wb.save(d / "好文件.xlsx")
    conn = db.connect(":memory:")
    fake = FakeLLMClient(chat_responses=[XLSX_REPLY])
    pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")  # 整轮不得抛异常
    assert db.count_items(conn) == 1               # 正常文件照常入库
    text = (tmp_path / "review.csv").read_text(encoding="utf-8-sig")
    assert "ERROR" in text and "坏文件" in text    # 坏文件按文件进报告

def test_clean_supplier():
    assert pipeline._clean_supplier("FESTO", {"FESTO": "Festo"}) == "Festo"  # 别名存档
    assert pipeline._clean_supplier("柯马", {}) == "Comau"                    # 语义别名
    assert pipeline._clean_supplier("BA_summary_part010.xlsx", {}) is None   # 文件名守护
    assert pipeline._clean_supplier("NA", {}) is None
    assert pipeline._clean_supplier("BAIC BE22 Inquiry list",
                                    {"BAIC BE22 Inquiry list": None}) is None  # 垃圾→null
    assert pipeline._clean_supplier(None, {}) is None

def test_prune_removes_missing_keeps_live_and_foreign(tmp_path):
    d = _make_data(tmp_path)                      # BAIC/Roller bed/冠宇报价.xlsx
    conn = db.connect(":memory:")
    fake = FakeLLMClient(chat_responses=[XLSX_REPLY])
    pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    assert db.count_items(conn) == 1
    # 库里造一个 root 外的路径 + 一个 root 内但磁盘上没有的路径
    base = {"file_type": ".xlsx", "project_code": "P", "email_subject": None,
            "email_from": None, "email_date": None, "email_body": None,
            "processed_at": db.now()}
    with conn:
        db.upsert_source_file(conn, {**base, "path": "D:/elsewhere/x.xlsx",
                                     "content_hash": "h", "chunk_index": 0,
                                     "chunk_total": 1})
        sf = conn.execute("SELECT path FROM source_files "
                          "WHERE path LIKE '%冠宇%'").fetchone()
        gone_id = db.upsert_source_file(conn, {**base, "path": sf["path"] + ".gone",
                                               "content_hash": "h", "chunk_index": 0,
                                               "chunk_total": 1})
        db.insert_quote_items(conn, gone_id, "P", [{"product_name": "失存件"}])
    assert db.count_items(conn) == 2             # 前置：gone 行已挂 1 条条目
    review_rows = []
    pipeline.prune_missing_files(conn, tmp_path, review_rows)
    paths = {r["path"] for r in conn.execute("SELECT path FROM source_files")}
    assert db.count_items(conn) == 1             # gone 条目级联清零，存活条目保留
    assert not any(p.endswith(".gone") for p in paths)      # 失存路径已删
    assert "D:/elsewhere/x.xlsx" in paths         # root 外路径不动
    assert any(r[1] == "PRUNE" for r in review_rows)

def test_prune_skips_when_scan_empty_but_root_has_db_paths(tmp_path):
    d = _make_data(tmp_path)
    conn = db.connect(":memory:")
    fake = FakeLLMClient(chat_responses=[XLSX_REPLY])
    pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    (d / "冠宇报价.xlsx").unlink()               # root 内库存路径磁盘全失存
    review_rows = []
    # 守护：扫描 0 个文件但 root 内仍有库存路径 → 疑似未挂载，跳过不删
    pipeline.prune_missing_files(conn, tmp_path, review_rows, n_scanned=0)
    assert db.count_items(conn) == 1
    paths = {r["path"] for r in conn.execute("SELECT path FROM source_files")}
    assert any(p.endswith(".xlsx") for p in paths)
    # 扫描非空 → 照常清理
    pipeline.prune_missing_files(conn, tmp_path, review_rows, n_scanned=1)
    assert db.count_items(conn) == 0
    assert any(r[1] == "PRUNE" for r in review_rows)


def test_attachment_links_follow_content_and_report_ambiguous_messages(tmp_path, monkeypatch):
    from pathlib import Path
    from app.ingestion import scanner, msg_parser
    directory = _make_data(tmp_path)
    workbook = directory / "冠宇报价.xlsx"
    source = scanner.FileRecord(str(workbook), ".xlsx", "BAIC", scanner.file_hash(workbook))
    emails = [scanner.FileRecord(str(directory / name), ".msg", "BAIC", name)
              for name in ("first.msg", "second.msg")]

    def parse(path, workdir):
        workdir.mkdir(parents=True)
        attachment = workdir / workbook.name
        attachment.write_bytes(workbook.read_bytes() if Path(path).name == "second.msg" else b"other")
        return msg_parser.EmailContent(Path(path).name, "", "", "", [
            msg_parser.Attachment(attachment.name, str(attachment))])

    monkeypatch.setattr(msg_parser, "parse_msg", parse)
    hashes, names, meta = pipeline.build_email_map(emails, tmp_path / "parsed")
    email, issue = pipeline._linked_email(source, hashes, names, meta)
    assert email.subject == "second.msg" and not issue
    hashes[source.content_hash][emails[0].path] = emails[0]
    email, issue = pipeline._linked_email(source, hashes, names, meta)
    assert email is None and "无法唯一确定" in issue


def test_incomplete_extraction_preserves_existing_quote(tmp_path):
    folder = _make_data(tmp_path)
    path = next(folder.glob("*.xlsx"))
    conn = db.connect(":memory:")
    report = tmp_path / "review.csv"
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([XLSX_REPLY]), report)
    wb = openpyxl.load_workbook(path)
    wb.active["C2"] = 42
    wb.save(path)
    wb.close()
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([{}, {}, {}]), report)
    assert db.count_items(conn) == 1
    assert "ERROR" in report.read_text(encoding="utf-8-sig")
    assert conn.execute("SELECT unit_price FROM quote_items").fetchone()[0] == 30375


def test_move_raw_data_reuses_existing_source(tmp_path):
    old_parent, new_parent = tmp_path / "old", tmp_path / "new"
    old_root = old_parent / "raw_data"
    _make_data(old_root)
    conn = db.connect(":memory:")
    report = tmp_path / "review.csv"
    pipeline.run_ingestion(old_root, conn, FakeLLMClient([XLSX_REPLY]), report)
    new_parent.mkdir()
    new_root = new_parent / "raw_data"
    old_root.rename(new_root)
    pipeline.run_ingestion(new_root, conn, FakeLLMClient([XLSX_REPLY]), report, prune=True)
    assert db.count_items(conn) == 1
    assert conn.execute("SELECT path FROM source_files").fetchone()[0] == str(next(new_root.rglob("*.xlsx")))


def test_po_export_is_not_sent_to_quote_extractor(tmp_path):
    conn = db.connect(":memory:")
    wb = openpyxl.Workbook()
    wb.active.append(["Purchase Order", "PO Item", "Material Description", "PO Net Price"])
    wb.active.append(["45001", 1, "Pump", 100])
    wb.save(tmp_path / "orders.xlsx")
    report = pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([XLSX_REPLY]), tmp_path / "review.csv")
    assert db.count_items(conn) == 0
    assert "SAP" in report.read_text(encoding="utf-8-sig")


def test_same_file_only_deduplicated_inside_one_project(tmp_path):
    folder = _make_data(tmp_path)
    data = next(folder.glob("*.xlsx")).read_bytes()
    (folder / "copy.xlsx").write_bytes(data)
    (tmp_path / "OTHER").mkdir()
    (tmp_path / "OTHER" / "copy.xlsx").write_bytes(data)
    conn = db.connect(":memory:")
    report = pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([XLSX_REPLY]*3), tmp_path / "review.csv")
    assert sorted(r["project_code"] for r in db.search_items(conn)) == ["BAIC", "OTHER"]
    assert "DUPLICATE" in report.read_text(encoding="utf-8-sig")


def test_replacement_never_publishes_mixed_revisions(tmp_path):
    path = _make_big_data(tmp_path, n_rows=7) / "台账.xlsx"
    conn = db.connect(":memory:")
    report = tmp_path / "review.csv"

    def ingest(responses):
        pipeline.run_ingestion(tmp_path, conn, FakeLLMClient(responses), report,
                               xlsx_max_rows=2, xlsx_chunk_rows=2)

    ingest([_reply(1), _reply(2), _reply(3)])
    old = [tuple(r) for r in conn.execute("SELECT * FROM quote_items ORDER BY id")]
    wb = openpyxl.load_workbook(path)
    wb.active["C2"] = 42
    wb.save(path)
    wb.close()
    ingest([_reply(4), *[LLMError("boom")]*3, _reply(6)])
    assert [tuple(r) for r in conn.execute("SELECT * FROM quote_items ORDER BY id")] == old
    assert "ERROR" in report.read_text(encoding="utf-8-sig")
    ingest([{"items": []}]*3)
    assert [tuple(r) for r in conn.execute("SELECT * FROM quote_items ORDER BY id")] == old
    ingest([_reply(4), _reply(5), _reply(6)])
    assert {q["product_name"] for q in db.search_items(conn)} == {"滚床-4", "滚床-5", "滚床-6"}


def test_write_failure_rolls_back_replacement_including_vectors(tmp_path):
    path = _make_data(tmp_path) / "冠宇报价.xlsx"
    conn = db.connect(":memory:")
    report = tmp_path / "review.csv"
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([XLSX_REPLY]), report)
    conn.execute("INSERT INTO item_vectors VALUES(1,'old','[1]')")
    conn.execute("""CREATE TRIGGER fail_supplier BEFORE INSERT ON suppliers
                    BEGIN SELECT RAISE(ABORT,'write failed'); END""")
    conn.commit()
    wb = openpyxl.load_workbook(path)
    wb.active["C2"] = 42
    wb.save(path)
    wb.close()
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([_reply(4)]), report)
    assert "ERROR" in report.read_text(encoding="utf-8-sig")
    assert db.search_items(conn)[0]["unit_price"] == 30375
    assert conn.execute("SELECT text FROM item_vectors").fetchone()[0] == "old"


def test_bad_extractions_are_reported_and_real_unpriced_rows_survive(tmp_path):
    conn = db.connect(":memory:")
    (tmp_path / "shot.png").write_bytes(b"fixture")
    reply = {"items": [{}, {"product_name": "数量", "spec": "单价"},
                       {"product_name": "未选项", "qty": 0, "unit_price": 0},
                       {"product_name": "电箱", "quote_date": "2025-02-29", "unit_price": "13%"},
                       {"product_name": "电缆", "qty": 3, "unit_price": None}],
             "supplier_name": ["供应商"], "email_terms": {}}
    report = pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([reply]), tmp_path / "review.csv")
    assert {(r["product_name"], r["unit_price"], r["quote_date"])
            for r in db.search_items(conn)} == {("电箱", None, None), ("电缆", None, None)}
    problems = report.read_text(encoding="utf-8-sig")
    assert "FILTER" in problems and "日期" in problems and "单价" in problems


def test_reconcile_row_number_quantity_and_total_with_excel(tmp_path):
    wb = openpyxl.Workbook()
    sheet = wb.active
    sheet.title = "报价"
    sheet.append(["项目报价清单"])
    sheet.append(["序号", "产品名称", "数量", "单价（含税元）", "含税总价", "供应商"])
    sheet.append([1, "门", 3, 100, 300, "甲"])
    sheet.append([])
    sheet.append([2, "电机", 2, 650, 1300, "乙"])
    wb.save(tmp_path / "a.xlsx")
    first = {"product_name": "门", "qty": 3, "unit_price": 300, "source_location": "Sheet 报价!R1"}
    second = {"product_name": "电机", "qty": 5, "unit_price": 650, "source_location": "报价!第5行"}
    conn = db.connect(":memory:")
    report = pipeline.run_ingestion(tmp_path, conn,
        FakeLLMClient([{"items": [first, first, second]}]), tmp_path / "review.csv",
        xlsx_max_rows=2, xlsx_chunk_rows=5)
    rows = conn.execute("SELECT source_location,qty,unit_price,supplier,tax_included "
                        "FROM quote_items ORDER BY id")
    assert list(map(tuple, rows)) == [("报价!R3", 3, 100, "甲", 1), ("报价!R5", 2, 650, "乙", 1)]
    assert "CORRECT" in report.read_text(encoding="utf-8-sig")


def test_distinct_vendors_on_one_row_do_not_collapse(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.append(["设备", "数量", "甲未税单价", "乙未税单价"])
    wb.active.append(["七轴", 2, 33, 42])
    wb.save(tmp_path / "a.xlsx")
    items = [{"product_name": "七轴", "qty": 2, "unit_price": p,
              "supplier": s, "source_location": "Sheet!R2"} for s, p in (("甲", 33), ("乙", 42))]
    conn = db.connect(":memory:")
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([{"items": items}]), tmp_path / "out.csv")
    assert [(q["supplier"], q["unit_price"]) for q in db.search_items(conn)] == [("甲", 33), ("乙", 42)]


def test_explicit_row_labels_and_real_header_on_later_chunks(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.append(["生产线"])
    wb.active.append(["名称", "数量", "单价", "总价"])
    wb.active.append(["泵", 3, 100, 300])
    wb.active.append(["柜", 2, 55, 110])
    path = tmp_path / "a.xlsx"
    wb.save(path)
    large = build_work_units(_Rec(path), tmp_path, 60000, 2, 2, 30000)
    assert "R4" in large[-1].payload and "名称 | 数量 | 单价 | 总价" in large[-1].payload
    small = build_work_units(_Rec(path), tmp_path, 60000, 10, 10, 30000)
    assert "R3" in small[0].payload and "R4" in small[0].payload


def test_cover_before_sap_header_does_not_bypass_po_detection(tmp_path):
    book = openpyxl.Workbook()
    book.active.append(["采购订单导出"])
    book.active.append([" Purchase Order ", "PO Item", "Material Description"])
    book.active.append(["P01", 10, "Pump"])
    book.save(tmp_path / "sap.xlsx")
    conn = db.connect(":memory:")
    report = pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([XLSX_REPLY]), tmp_path / "out.csv")
    assert db.count_items(conn) == 0
    assert "SAP" in report.read_text(encoding="utf-8-sig")


def test_version_change_when_first_chunk_is_missing_keeps_old_data_on_failure(tmp_path):
    path = _make_big_data(tmp_path, 7) / "台账.xlsx"
    conn = db.connect(":memory:")
    def run(replies):
        pipeline.run_ingestion(tmp_path, conn, FakeLLMClient(replies), tmp_path / "report.csv",
                               xlsx_max_rows=2, xlsx_chunk_rows=2)
    run([*[LLMError("timeout")]*3, _reply(2), _reply(3)])
    book = openpyxl.load_workbook(path)
    book.active["C2"] = 42
    book.save(path)
    run([_reply(4), *[LLMError("timeout")]*3, _reply(6)])
    assert {r["product_name"] for r in db.search_items(conn)} == {"滚床-2", "滚床-3"}


def test_truncated_first_pass_is_retried(tmp_path):
    _make_data(tmp_path)
    conn = db.connect(":memory:")
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([XLSX_REPLY]), tmp_path / "out.csv",
                           payload_max_chars=10)
    assert db.count_items(conn) == 0
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient([XLSX_REPLY]), tmp_path / "out.csv")
    assert db.count_items(conn) == 1


def test_detail_supplier_normalized_and_pdf_vision_chunked(tmp_path, monkeypatch):
    from app.ingestion import pdf_parser
    conn = db.connect(":memory:")
    conn.execute("INSERT INTO suppliers(name) VALUES('江苏冠宇机械设备制造有限公司')")
    conn.commit()
    raw = tmp_path / "raw"
    raw.mkdir()
    pdf = raw / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    img_dir = tmp_path / "rendered"
    img_dir.mkdir()
    imgs = [img_dir / f"p{i}.png" for i in range(1, 8)]
    for p in imgs:
        p.write_bytes(b"\x89PNG")
    monkeypatch.setattr(pdf_parser, "parse_pdf",
                        lambda path: pdf_parser.PdfContent([""] * 7, needs_vision=True))
    monkeypatch.setattr(pdf_parser, "render_pages_to_png", lambda path, out_dir: imgs)
    replies = [
        {"items": [{"supplier": "冠宇机械", "product_name": "滚床A", "unit_price": 100}]},
        {"items": [{"supplier": "冠宇机械", "product_name": "滚床B", "unit_price": 200}]},
    ]
    pipeline.run_ingestion(raw, conn, FakeLLMClient(replies), tmp_path / "out.csv",
                           pdf_chunk_pages=4)
    rows = conn.execute("SELECT supplier, product_name FROM quote_items ORDER BY id").fetchall()
    assert [(r["supplier"], r["product_name"]) for r in rows] == [
        ("江苏冠宇机械设备制造有限公司", "滚床A"),
        ("江苏冠宇机械设备制造有限公司", "滚床B"),
    ]
    chunks = conn.execute("SELECT chunk_index, chunk_total FROM source_files ORDER BY chunk_index").fetchall()
    assert [tuple(c) for c in chunks] == [(0, 2), (1, 2)]
