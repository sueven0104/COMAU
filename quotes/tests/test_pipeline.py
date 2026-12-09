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

MSG_BODY_REPLY = {"items": [], "no_quotes_reason": "正文只有付款条款", "email_terms": "价格为电汇价格，承兑需重新议价",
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
    assert db.count_items(conn) == 0              # 版本尚未发布
    assert conn.execute("SELECT COUNT(*) FROM pending_quote_chunks").fetchone()[0] == 2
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


def test_updated_workbook_publishes_all_chunks_and_can_roll_back(tmp_path):
    source = _make_big_data(tmp_path) / "台账.xlsx"
    conn = db.connect(":memory:")
    review = tmp_path / "review.csv"

    def names():
        return {r[0] for r in conn.execute("SELECT product_name FROM quote_items")}

    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient(
        chat_responses=[_reply(1), _reply(2), _reply(3)]), review)
    wb = openpyxl.load_workbook(source)
    wb.active["B2"] = 9
    wb.save(source)
    wb.close()
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient(
        chat_responses=[_reply(11), {}, {}, {}, _reply(33)]), review)
    assert names() == {"滚床-1", "滚床-2", "滚床-3"}
    assert "ERROR" in review.read_text(encoding="utf-8-sig")

    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient(chat_responses=[_reply(22)]), review)
    assert names() == {"滚床-11", "滚床-22", "滚床-33"}
    pipeline.rollback_quote_file(conn, str(source))
    assert names() == {"滚床-1", "滚床-2", "滚床-3"}


def test_empty_reimport_retains_previous_quote(tmp_path):
    source = _make_data(tmp_path) / "冠宇报价.xlsx"
    conn = db.connect(":memory:")
    review = tmp_path / "review.csv"
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient(chat_responses=[_reply(1)]), review)
    wb = openpyxl.load_workbook(source)
    wb.active["B2"] = 11
    wb.save(source)
    wb.close()
    pipeline.run_ingestion(tmp_path, conn, FakeLLMClient(
        chat_responses=[{"items": [], "no_quotes_reason": "未识别出报价"}]), review)
    assert db.count_items(conn) == 1
    assert "保留已发布版本" in review.read_text(encoding="utf-8-sig")
