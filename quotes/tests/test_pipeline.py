import openpyxl

from datetime import datetime, timezone

from app import db
from app.ingestion import pipeline
from app.ingestion.llm_client import FakeLLMClient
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
    att_map = {("冠宇报价.xlsx").lower(): pipeline.msg_parser.EmailContent(
        "回复: 询价-滚床", "a@b.c", "2026-09-04", "电汇价", [])}
    monkeypatch.setattr(pipeline, "build_email_map", lambda recs, tmp: (att_map, {}))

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
