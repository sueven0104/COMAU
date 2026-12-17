"""本地 Web 服务：对话、清单上传匹配、草稿下载、数据管理。"""
from collections import OrderedDict
import hashlib
import json
import logging
import os
import queue
import re
from typing import Literal
from io import BytesIO
from urllib.parse import quote
import threading
import time
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import db, masking, contacts, demo
from ..config import load_config
from ..ingestion.llm_client import LLMClient, LLMError, SplitLLMClient
from ..logsetup import setup_logging
from ..relpath import resolve_relative, to_relative
from ..query import chat as chat_mod
from ..matching import inquiry as inquiry_mod, matcher as matcher_mod
from ..export import draft as draft_mod

logger = logging.getLogger(__name__)

app = FastAPI(title="AI 报价查询系统")
# 运行模式在启动进程时确定，网页和上传参数不能切换数据库。
MODE = os.environ.get("QUOTEINTEL_WEB_MODE", "production")
if MODE not in ("demo", "production"):
    raise ValueError("未知运行模式")
DEMO = demo.current() if MODE == "demo" else None
CFG = load_config()
if DEMO:
    CFG = DEMO.configure(CFG)
    os.environ.pop("QUOTES_LOG_FILE", None)
    masking.set_enabled(False)  # 仅模拟数据，方便直接演示原件和通讯录。
setup_logging()
logger.info("服务初始化：db=%s text=%s vision=%s embed=%s query=%s",
            CFG["db_path_abs"], CFG["text_model"], CFG["vision_model"],
            CFG["embed_model"] or "无", CFG["query_model"] or CFG["text_model"])

# 内存态：batch_id -> (lines, matches)，最多保留最近 20 个批次防内存无限增长
MAX_BATCHES = 20
BATCHES: OrderedDict[str, tuple] = OrderedDict()
_CONN = None
_DB_LOCAL = threading.local()

def get_conn():
    """懒加载正式库连接：按线程复用独立连接；测试直接设置 _CONN 或 monkeypatch 时优先使用。"""
    if _CONN is not None:
        return _CONN
    db_path = CFG["db_path_abs"]
    conn = getattr(_DB_LOCAL, "conn", None)
    if conn is None or getattr(_DB_LOCAL, "path", None) != db_path:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if DEMO:
            conn = DEMO.connect()
        else:
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
            conn = db.connect(db_path)
        _DB_LOCAL.conn = conn
        _DB_LOCAL.path = db_path
        logger.info("数据库连接就绪：%s", db_path)
    return conn

_LLM = None

def get_llm():
    global _LLM
    if _LLM is None:
        _LLM = LLMClient(CFG)
    return _LLM

_QUERY_LLM = None

def get_query_llm():
    """对话查询客户端：配置了 query_model 则对话走该模型，embedding 仍走 get_llm()。"""
    global _QUERY_LLM
    if CFG["query_model"] and _QUERY_LLM is None:
        qcfg = dict(CFG, text_model=CFG["query_model"],
                    base_url=CFG["query_base_url"] or CFG["base_url"],
                    api_key=CFG["query_api_key"] or CFG["api_key"],
                    chat_extra_body=CFG["query_extra_body"])
        _QUERY_LLM = SplitLLMClient(LLMClient(qcfg), embed=get_llm())
    return _QUERY_LLM or get_llm()

class ChatIn(BaseModel):
    question: str
    page: int = 0
    raw_id: str = ""
    original: str = ''
    directory_page: int = 0
    directory_company: str = ''
    directory_version: str = ''
    mode: Literal["", "directory"] = ""
    project: str | None = None
    category: str | None = None
    status: Literal["成交价"] | None = None


_RECENT_SCOPES = OrderedDict()
_SCOPE_LOCK = threading.Lock()


def _save_scope(filters, masked):
    # 只保留 SQL 查询条件，不缓存价格、答案或未经脱敏的结果集。
    key = uuid4().hex
    with _SCOPE_LOCK:
        _RECENT_SCOPES[key] = (CFG["db_path_abs"], masked, filters)
        if len(_RECENT_SCOPES) > 100:
            _RECENT_SCOPES.popitem(last=False)
    return key


def _raw_scope(body):
    if not body.raw_id:
        return None
    with _SCOPE_LOCK:
        saved = _RECENT_SCOPES.get(body.raw_id)
    if not saved or saved[:2] != (CFG["db_path_abs"], masking.is_enabled()):
        raise HTTPException(409, "检索范围已过期或脱敏设置已变化，请重新提问。")
    return saved[2]


def _directory(body):
    if body.raw_id:
        return None
    if not body.mode:
        question = re.sub("「[^」]*」", "", body.question)
        if not re.search("联系人|邮箱|邮件|电话|手机|联系方式|通讯录", question):
            if re.search("报价|明细|成交|单价|物料号|物料编码|价格|多少钱", question):
                return None
            if "供应商" in question and ("项目" in question or body.project):
                return None
        elif not (body.directory_page or body.directory_company or body.directory_version):
            # 通讯录词可能只是产品字段的一部分（如“抓手机加”）。只有整句能确定性
            # 解析为报价查询时才跳过通讯录；混合意图仍由通讯录提示用户选择。
            conn = get_conn()
            cats, suppliers, projects = chat_mod._vocabulary(conn)
            index = chat_mod.free.vocabulary(conn, cats, suppliers, projects)
            if chat_mod.free.resolve(body.question, index, body.project, body.category, body.status):
                return None
    return contacts.lookup(get_conn(), body.original.strip() or body.question,
                           max(0, body.directory_page), body.directory_company,
                           body.directory_version, body.mode)


def _public_result(result):
    result = dict(result, citations=[dict(c) for c in result.get("citations", [])])
    for c in result["citations"]:
        if result.get("masked"):
            c.pop("source_path", None)
            row = re.search(r"(?:R|行)([0-9]+)$", c.get("source_location") or "")
            c["source_location"] = "第 " + row[1] + " 行" if row else ""
        else:
            c["source_path"] = to_relative(c.get("source_path") or "", CFG["sap_root_abs"])
    return result


class MaskIn(BaseModel):
    enabled: bool

@app.get("/api/environment")
def environment():
    return {"app": "QuoteIntel", "mode": MODE, "samples": demo.INQUIRIES if DEMO else ()}


@app.get("/api/demo/inquiry/{number}")
def demo_inquiry(number: int):
    if not DEMO or not 1 <= number <= len(demo.INQUIRIES):
        raise HTTPException(404, "没有该演示清单")
    name = demo.INQUIRIES[number - 1]
    try:
        return FileResponse(DEMO.checked("inquiry/" + name), filename=name)
    except (OSError, ValueError):
        raise HTTPException(409, "清单已变更，请重置路演数据")


@app.get("/api/masking")
def api_masking_state():
    return masking.state()

@app.post("/api/masking")
def api_masking_toggle(body: MaskIn):
    st = masking.set_enabled(body.enabled)
    with _SCOPE_LOCK:
        _RECENT_SCOPES.clear()
    logger.info("数据脱敏开关切换：%s", st)
    return st

@app.post("/api/chat")
def api_chat(body: ChatIn):
    if not body.question.strip():
        logger.warning("对话请求被拒绝：问题为空")
        raise HTTPException(400, "问题不能为空")
    t0 = time.perf_counter()
    try:
        directory = _directory(body)
        if directory is not None:
            return directory
        out = _public_result(chat_mod.answer_question(
            get_conn(), None, body.question, client_factory=get_query_llm, project=body.project,
            category=body.category, status=body.status, page=body.page,
            save_scope=_save_scope, raw_scope=_raw_scope(body)))
        logger.info("对话接口完成：耗时 %.1fs，命中 %d 条",
                    time.perf_counter() - t0, out["matched_count"])
        return out
    except HTTPException:
        raise
    except LLMError as exc:
        # 配置/鉴权类问题：直接告知原因，避免前端只看到 500
        logger.error("对话接口 LLM 错误：%s", exc)
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        logger.exception("对话处理失败")
        raise HTTPException(500, f"问答处理失败：{exc}") from exc

@app.post("/api/chat/stream")
def api_chat_stream(body: ChatIn):
    """SSE 流式问答：meta 推送命中数与溯源，delta 推送答案增量，
    done 推送完整结果。"""
    if not body.question.strip():
        logger.warning("流式对话请求被拒绝：问题为空")
        raise HTTPException(400, "问题不能为空")
    t0 = time.perf_counter()
    events: "queue.Queue[tuple[str, object]]" = queue.Queue()
    cancel_event = threading.Event()

    def worker():
        try:
            directory = _directory(body)
            if directory is not None:
                events.put(("meta", {k: directory[k] for k in ("kind", "matched_count", "masked")}))
                events.put(("done", directory))
                return
            out = chat_mod.answer_question(
                get_conn(), None, body.question, client_factory=get_query_llm,
                project=body.project, category=body.category, status=body.status, page=body.page,
                save_scope=_save_scope, raw_scope=_raw_scope(body),
                on_delta=lambda text: events.put(("delta", text)),
                # 检索完成即推送命中数和溯源，前端可先渲染溯源按钮
                on_meta=lambda meta: events.put(("meta", _public_result(meta))),
                cancel_event=cancel_event)
            out = _public_result(out)
            events.put(("done", out))
            logger.info("流式对话完成：耗时 %.1fs，命中 %d 条",
                        time.perf_counter() - t0, out["matched_count"])
        except chat_mod.QueryCancelled:
            logger.info("流式对话已由客户端取消：耗时 %.1fs", time.perf_counter() - t0)
        except Exception as exc:
            logger.exception("流式对话失败")
            events.put(("error", str(exc) or exc.__class__.__name__))

    def gen():
        threading.Thread(target=worker, daemon=True).start()
        try:
            while True:
                try:
                    kind, payload = events.get(timeout=15)
                except queue.Empty:  # 检索阶段可能长时间无增量，发心跳防连接被断开
                    yield ": ping\n\n"
                    continue
                if kind == "delta":
                    yield ("event: delta\ndata: "
                           + json.dumps({"text": payload}, ensure_ascii=False)
                           + "\n\n")
                elif kind in ("meta", "done"):
                    yield (f"event: {kind}\ndata: "
                           + json.dumps(payload, ensure_ascii=False) + "\n\n")
                    if kind == "done":
                        return
                else:
                    yield ("event: error\ndata: "
                           + json.dumps({"message": payload}, ensure_ascii=False)
                           + "\n\n")
                    return
        finally:
            cancel_event.set()

    return StreamingResponse(
        gen(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache",
                 "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"})

@app.post("/api/inquiry/upload")
def api_inquiry_upload(file: UploadFile = File(...)):
    t0 = time.perf_counter()
    suffix = Path(file.filename or "").suffix.lower()
    if suffix != ".xlsx":
        logger.warning("清单上传被拒绝：%r 不是 .xlsx", file.filename)
        raise HTTPException(400, "只支持 .xlsx 询价清单")
    if DEMO:
        if hashlib.file_digest(file.file, "sha256").hexdigest() not in DEMO.samples:
            raise HTTPException(400, "路演版仅接受内置的三份模拟清单，请在上传区选择样例")
        file.file.seek(0)
    # FastAPI 在线程池内执行同步路由。直接使用 UploadFile 自带的可寻址文件。
    try:
        lines = inquiry_mod.parse_inquiry_xlsx(file.file)
    except (BadZipFile, OSError, KeyError, ValueError) as exc:
        logger.warning("无法读取询价清单 %r：%s", file.filename, exc)
        raise HTTPException(422, "无法读取 Excel 清单，请检查文件格式与内容") from exc
    if not lines:
        logger.warning("清单解析为空：%r（未识别到表头）", file.filename)
        raise HTTPException(422, "未识别到询价清单表头（需含 Product/Qty 等列）")
    try:
        matches = matcher_mod.match_batch(get_conn(), get_query_llm(), lines)
    except LLMError as exc:
        logger.error("清单匹配 LLM 错误：%s", exc)
        raise HTTPException(503, str(exc)) from exc
    batch_id = uuid4().hex
    BATCHES[batch_id] = (lines, matches)
    BATCHES.move_to_end(batch_id)
    while len(BATCHES) > MAX_BATCHES:
        BATCHES.popitem(last=False)
    logger.info("清单上传完成：%r 共 %d 行，批次 %s…，耗时 %.1fs",
                file.filename, len(lines), batch_id[:8],
                time.perf_counter() - t0)
    return {"batch_id": batch_id,
            "count": len(lines),
            "results": [{"row_index": ln.row_index, "product": ln.product,
                         "tier": m.tier, "suggested_price": m.suggested_price,
                         "price_range": m.price_range, "currency": m.currency,
                         "currency_prices": [{"currency": g.currency, "suggested_price": g.suggested_price,
                                              "price_range": g.price_range} for g in m.currency_prices],
                         "basis": m.basis,
                         "explanation": m.explanation}
                        for ln, m in zip(lines, masking.mask_matches(matches))]}

@app.get("/api/inquiry/{batch_id}/draft.xlsx")
def api_inquiry_draft(batch_id: str):
    if batch_id not in BATCHES:
        logger.warning("草稿下载失败：批次 %s… 不存在或已过期", batch_id[:8])
        raise HTTPException(404, "批次不存在或已过期，请重新上传")
    lines, matches = BATCHES[batch_id]
    out = BytesIO()
    draft_mod.export_draft(get_conn(), lines, masking.mask_matches(matches), out,
                           data_root=CFG["data_root_abs"])
    filename = quote("模拟报价建议草稿.xlsx" if DEMO else "报价建议草稿.xlsx")
    return Response(out.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})

@app.get("/api/preview/{key}")
def api_preview(key: str):
    from .preview import excel_excerpt
    if masking.is_enabled():
        raise HTTPException(403, "脱敏状态下仅提供记录摘要")
    match = re.fullmatch(r"([qs]):([0-9]{1,18})", key)
    if not match:
        raise HTTPException(400, "无效记录")
    record = get_conn().execute(
        f"SELECT * FROM ({db.ALL_ITEMS_SQL}) WHERE origin=? AND id=?",
        ("sap" if match[1] == "s" else "quote", int(match[2]))).fetchone()
    if not record:
        raise HTTPException(404, "记录不存在")
    try:
        rel = to_relative(record["source_path"], CFG["sap_root_abs"])
        path = _source_file(rel)
        return excel_excerpt(path, record)
    except Exception:
        logger.info("原表无法定位，回退记录摘要")
        return {}


def _source_file(path):
    if DEMO:
        return DEMO.source(path)
    return resolve_relative(path, CFG["data_root_abs"], CFG["sap_root_abs"])


@app.get("/api/source")
def api_source(path: str):
    """按相对路径返回 raw_data 内的源文件，浏览器可直接预览 PDF/图片。"""
    try:
        real = _source_file(path)
    except (ValueError, OSError):
        logger.warning("源文件请求被拒绝（路径越界）：%r", path)
        raise HTTPException(400, "路径不合法")
    if not real.is_file():
        logger.warning("源文件不存在：%s", real)
        raise HTTPException(404, "文件不存在或已被移动")
    return FileResponse(real, filename=real.name, content_disposition_type="inline")

@app.get("/api/files")
def api_files():
    conn = get_conn()
    rows = conn.execute(
        """SELECT sf.path, sf.project_code, sf.file_type,
                  MIN(sf.email_subject) AS email_subject,
                  MIN(sf.email_date) AS email_date,
                  COUNT(qi.id) AS item_count
           FROM source_files sf LEFT JOIN quote_items qi ON qi.source_file_id=sf.id
           GROUP BY sf.path ORDER BY sf.project_code, sf.path""").fetchall()
    sap_rows = conn.execute(
        """SELECT f.path, f.purchasing_group, f.imported_at,
                  COUNT(s.id) AS item_count
           FROM sap_po_files f LEFT JOIN sap_po_items s ON s.sap_file_id=f.id
           GROUP BY f.id ORDER BY f.path""").fetchall()
    logger.debug("文件列表查询：%d 个报价文件，%d 个 SAP 文件", len(rows), len(sap_rows))
    files = []
    for r in rows:
        d = dict(r)
        d["origin"] = "quote"
        d["path"] = to_relative(d["path"])
        files.append(d)
    for r in sap_rows:
        p = r["path"] or ""
        files.append({
            "origin": "sap",
            "path": to_relative(p, CFG["sap_root_abs"]),
            "project_code": "SAP",
            "file_type": Path(p).suffix.lower() or ".xlsx",
            "email_subject": f"SAP 采购订单（采购组 {r['purchasing_group']}）" if r["purchasing_group"] else "SAP 采购订单",
            "email_date": r["imported_at"],
            "item_count": r["item_count"],
        })
    return {"files": files}

@app.get("/api/meta")
def api_meta():
    conn = get_conn()
    cats_set, sups_set = set(), set()
    projects = {}
    cat_counts = {}
    quote_total = sap_total = 0
    # 单次扫描统一数据源，避免 4 次重复执行 ALL_ITEMS_SQL
    for row in conn.execute(
        f"SELECT origin, category, supplier, project_code, item_project FROM ({db.ALL_ITEMS_SQL})"
    ):
        origin, cat, sup, pcode, iproj = row
        if origin == "quote":
            quote_total += 1
        elif origin == "sap":
            sap_total += 1
        if cat is not None:
            cats_set.add(cat)
            if cat:
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
        if sup is not None:
            sups_set.add(sup)
        if origin == "quote" or iproj is not None:
            proj = iproj or pcode
            if proj and proj != "_root":
                item = projects.setdefault(proj, {"quotes": 0, "total": 0, "categories": {}})
                if origin == "quote":
                    item["quotes"] += 1
                item["total"] += 1
                if cat:
                    item["categories"][cat] = item["categories"].get(cat, 0) + 1
    def category_order(pair):
        name, count = pair
        return (name in ("其他", "Commercial 商务费用"), -count, name)

    for item in projects.values():
        item["categories"] = dict(sorted(item["categories"].items(), key=category_order))
    projs = sorted(projects, key=lambda p: (-projects[p]["quotes"], -projects[p]["total"], p))
    cat_stats = [{"name": k, "count": v}
                 for k, v in sorted(cat_counts.items(), key=category_order)]
    return {"project_categories": {p: list(projects[p]["categories"]) for p in projs},
            "project_category_counts": {p: projects[p]["categories"] for p in projs},
            "counts": {"quote": quote_total, "sap": sap_total},
            "categories": sorted(cats_set), "suppliers": sorted(sups_set), "projects": projs,
            "category_stats": cat_stats,
            "category_labels": {c: chat_mod.home.label(c) for c in cats_set}}


@app.get("/api/coverage")
def api_coverage(project: str | None = None, category: str | None = None):
    """所选范围的入库行数，包含未定价和缺日期的记录。"""
    filters, args = [], []
    if project:
        filters.append("COALESCE(NULLIF(item_project,''),project_code) = ? COLLATE NOCASE")
        args.append(project)
    if category:
        filters.append("category = ? COLLATE NOCASE")
        args.append(category)
    where = "WHERE " + " AND ".join(filters) if filters else ""
    # 两组统计共用一次扫描。首行汇总跨年份去重，后续行只统计通过日期回转校验的记录。
    rows = get_conn().execute(f"""
        WITH scoped AS MATERIALIZED (
            SELECT origin, NULLIF(TRIM(supplier),'') AS name,
                   CASE WHEN DATE(quote_date,'+0 days') = SUBSTR(quote_date,1,10)
                        THEN CAST(SUBSTR(quote_date,1,4) AS INTEGER) END AS year
              FROM ({db.ALL_ITEMS_SQL}) {where}
        )
        SELECT NULL AS year, COUNT(*) FILTER (WHERE origin='quote'),
               COUNT(*) FILTER (WHERE origin='sap'), COUNT(DISTINCT name)
          FROM scoped
        UNION ALL
        SELECT year, SUM(origin='quote'), SUM(origin='sap'), NULL
          FROM scoped WHERE year IS NOT NULL GROUP BY year
        ORDER BY year""", args)
    _, quotes, sap, suppliers = rows.fetchone()
    return {"quote": quotes, "sap": sap, "suppliers": suppliers,
            "years": [{"year": y, "quote": q, "sap": s} for y, q, s, _ in rows]}


@app.get("/favicon.ico")
def favicon():
    return FileResponse(Path(__file__).parent / "static" / "assets" / "favicon.svg", media_type="image/svg+xml")


class NoCacheStaticFiles(StaticFiles):
    """下发协商缓存头，避免前端更新后浏览器长期命中旧版静态脚本/样式。"""
    async def get_response(self, path: str, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "no-cache"
        return resp


@app.get("/static/index.html", include_in_schema=False)
@app.get("/")
def index():
    # 前端更新后避免浏览器沿用旧页面缓存
    path = Path(__file__).parent / "static" / "index.html"
    headers = {"Cache-Control": "no-store"}
    if DEMO:
        html = path.read_text(encoding="utf-8").replace("<body>", '<body data-demo="true">', 1)
        return HTMLResponse(html.replace("<title>", "<title>模拟路演 | ", 1), headers=headers)
    return FileResponse(path, headers=headers)


app.mount("/static", NoCacheStaticFiles(directory=Path(__file__).parent / "static"),
          name="static")
