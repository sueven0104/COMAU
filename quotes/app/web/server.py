"""本地 Web 服务：对话、清单上传匹配、草稿下载、数据管理。"""
from collections import OrderedDict
from contextlib import closing
from dataclasses import asdict
import gzip
import hashlib
import json
import logging
import os
import queue
import re
import subprocess
from typing import Annotated, Literal
from io import BytesIO
from urllib.parse import quote
import threading
import time
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .. import db, masking, contacts, demo
from ..config import load_config
from ..ingestion.llm_client import LLMClient, LLMError, SplitLLMClient
from ..logsetup import setup_logging
from ..relpath import resolve_relative, to_relative
from ..query import chat as chat_mod
from ..matching import inquiry as inquiry_mod, matcher as matcher_mod
from ..export import draft as draft_mod
from . import local_access

logger = logging.getLogger(__name__)

app = FastAPI(title="AI 报价查询系统")
# 运行模式在启动进程时确定，网页和上传参数不能切换数据库。
MODE = os.environ.get("QUOTEINTEL_WEB_MODE", "production")
if MODE not in ("demo", "production"):
    raise ValueError("未知运行模式")
DEMO = demo.current() if MODE == "demo" else None
CFG = load_config()
app.state.access = local_access.LocalAccess.from_environment(MODE)
app.add_middleware(local_access.LoginGate)
app.include_router(local_access.router)
if DEMO:
    CFG = DEMO.configure(CFG)
    os.environ.pop("QUOTES_LOG_FILE", None)
# 只在服务启动时初始化，刷新页面不覆盖用户手动选择的脱敏状态。
masking.set_enabled(False)
setup_logging()
logger.info("服务初始化：db=%s text=%s vision=%s embed=%s query=%s",
            CFG["db_path_abs"], CFG["text_model"], CFG["vision_model"],
            CFG["embed_model"] or "无", CFG["query_model"] or CFG["text_model"])

# 内存态：batch_id -> (lines, matches, form_key)，最多保留最近 20 个批次
MAX_BATCHES = 20
BATCHES: OrderedDict[str, tuple] = OrderedDict()
FORM_META = {}
_MASK_REVISION = uuid4().hex
_CONN = None
_DB_LOCAL = threading.local()
_DB_INIT = threading.Lock()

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
            # 首页会并发请求多个接口。首次建库时切换 WAL 和迁移表结构只能串行执行。
            with _DB_INIT:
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
        if not contacts.CONTACT.search(question):
            if contacts.PRICE.search(question):
                return None
            if contacts.VENDOR.search(question) and ("项目" in question or body.project):
                return None
        elif not (body.directory_page or body.directory_company or body.directory_version):
            # 通讯录词可能只是产品字段的一部分（如“抓手机加”）。只有整句能确定性
            # 解析为报价查询时才跳过通讯录；混合意图仍由通讯录提示用户选择。
            conn = get_conn()
            cats, suppliers, projects = chat_mod._vocabulary(conn)
            index = chat_mod.free.vocabulary(conn, cats, suppliers, projects)
            if chat_mod.free.resolve(body.question, index, body.project, body.category, body.status):
                return None
    kwargs = {"category": body.category} if body.category else {}
    return contacts.lookup(get_conn(), body.original.strip() or body.question,
                           max(0, body.directory_page), body.directory_company,
                           body.directory_version, body.mode, **kwargs)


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


def _environment_info():
    """Full workspace metadata shared by the signed-in app and the offline Site build."""
    info = {"app": "QuoteIntel", "mode": MODE, "samples": demo.INQUIRIES if DEMO else ()}
    if DEMO:
        from ..demo import rfq
        info["forms"] = list(rfq.FORMS.values())
    return info


@app.get("/api/environment")
def environment(request: Request):
    # The local launcher only needs the application identity and mode before login.
    if not app.state.access.signed_in(request):
        return {"app": "QuoteIntel", "mode": MODE}
    return _environment_info()


def _spreadsheet(data, name):
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
                             "Cache-Control": "no-store"})


@app.get("/api/demo/forms/{number}")
def demo_form(number: int):
    if not DEMO:
        raise HTTPException(404)
    from ..demo import rfq
    if not 1 <= number <= len(rfq.FORMS):
        raise HTTPException(404)
    key = list(rfq.FORMS)[number - 1]
    try:
        return _spreadsheet(rfq.original(key), rfq.FORMS[key])
    except (OSError, ValueError):
        raise HTTPException(409, "路演空表缺失或已变更，请恢复原文件")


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
    global _MASK_REVISION
    st = masking.set_enabled(body.enabled)
    _MASK_REVISION = uuid4().hex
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
    if suffix not in (".xlsx", ".xlsm"):
        logger.warning("清单上传被拒绝：%r 不是 Excel 清单", file.filename)
        raise HTTPException(400, "只支持 .xlsx 或 .xlsm 询价清单")
    form = stats = None
    demo_sample = False
    if DEMO:
        from ..demo import rfq, rfq_match
        key = hashlib.file_digest(file.file, "sha256").hexdigest()
        if key in rfq.FORMS:
            form = key
        elif key in DEMO.samples:
            demo_sample = True
        file.file.seek(0)
    # FastAPI 在线程池内执行同步路由。直接使用 UploadFile 自带的可寻址文件。
    try:
        from ..matching import equipment
        from zipfile import is_zipfile
        file.file.seek(0)
        source = None
        if not form and is_zipfile(file.file):
            file.file.seek(0)
            source = file.file.read()
        lines = equipment.parse(source) if (source and not demo_sample) else []
        if lines:
            matches = equipment.match(get_conn(), lines)
            result = _register_batch(lines, matches, None, None)
            batch = result["batch_id"]
            name = Path(file.filename).stem + "_参考回填" + equipment.extension(source)
            if lines[0].general:
                name = Path(file.filename).stem + "_人民币未税参考" + equipment.extension(source)
            FORM_META[batch] = dict(source=source, name=name, revision=_MASK_REVISION)
            result["form"] = dict(equipment=True, name=name, revision=_MASK_REVISION,
                                  filled=sum(m.suggested_price is not None for m in matches))
            for row, line in zip(result["results"], lines):
                row.update(sheet=line.sheet, target=line.target, scale=line.scale, method=" / ".join(filter(None, (line.currency, line.detail, line.code))))
            return result
        file.file.seek(0)
        lines = rfq.parse(file.file) if form else inquiry_mod.parse_inquiry_xlsx(file.file)
    except (BadZipFile, OSError, KeyError, ValueError) as exc:
        logger.warning("无法读取询价清单 %r：%s", file.filename, exc)
        raise HTTPException(422, "无法读取 Excel 清单，请检查文件格式与内容") from exc
    if not lines:
        logger.warning("清单解析为空：%r（未识别到表头）", file.filename)
        raise HTTPException(422, "未识别到询价清单表头（需含 Product/Qty 等列）")
    try:
        if form:
            matches, stats = rfq_match.match_forms(get_conn(), get_query_llm(), lines)
        else:
            matches = matcher_mod.match_batch(get_conn(), get_query_llm(), lines)
    except LLMError as exc:
        logger.error("清单匹配 LLM 错误：%s", exc)
        raise HTTPException(503, str(exc)) from exc
    result = _register_batch(lines, matches, form, stats)
    if source and not demo_sample:
        FORM_META[result["batch_id"]] = dict(draft_source=source, stem=Path(file.filename).stem)
    logger.info("清单上传完成：%r 共 %d 行，批次 %s…，耗时 %.1fs",
                file.filename, len(lines), result["batch_id"][:8], time.perf_counter() - t0)
    return result


def _register_batch(lines, matches, form, stats, base=None):
    from ..demo import rfq
    batch_id = uuid4().hex
    if form:
        FORM_META[batch_id] = dict(stats=stats, base=base)
    BATCHES[batch_id] = (lines, matches, form)
    BATCHES.move_to_end(batch_id)
    while len(BATCHES) > MAX_BATCHES:
        old, _ = BATCHES.popitem(last=False)
        FORM_META.pop(old, None)
    revision = _MASK_REVISION
    result = {"batch_id": batch_id,
            "count": len(lines),
            "results": [{"row_index": ln.row_index, "product": ln.product,
                         "tier": m.tier, "suggested_price": m.suggested_price,
                         "price_range": m.price_range, "currency": m.currency,
                         "tax_included": m.tax_included, "unit": m.unit,
                         "confidence_label": m.confidence_label,
                         "currency_prices": [{"currency": g.currency, "suggested_price": g.suggested_price,
                                              "tax_included": g.tax_included, "unit": g.unit,
                                              "confidence_label": g.confidence_label,
                                              "price_range": g.price_range} for g in m.currency_prices],
                         "basis": m.basis,
                         "explanation": m.explanation}
                        for ln, m in zip(lines, masking.mask_matches(matches))]}
    if form:
        result["form"] = dict(stats, name=rfq.FORMS[form], revision=revision, masked=masking.is_enabled())
        for row, ln, m in zip(result["results"], lines, matches):
            row.update(sheet=ln.sheet, target=ln.price_cell, scale=ln.scale,
                       method=getattr(m, "method", ""), matched_name=getattr(m, "matched_name", ""))
            if m.quote_item_ids and not masking.is_enabled():
                row["ref"] = f"Q-{m.quote_item_ids[0]:04d}"
        if revision != _MASK_REVISION:
            raise HTTPException(409, "脱敏设置已变化，请重新匹配")
    return result


class CostSettings(BaseModel):
    """高级参数仅接受数值，导出程序根据当前模板白名单校验单元格和输入范围。"""
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str
    hours: list[Annotated[float, Field(ge=0, le=1000000, multiple_of=0.01,
                                      allow_inf_nan=False)]] = Field(min_length=42, max_length=42)
    # Basis D41:D46 依次为质保、质量、通胀、风险、间接费和毛利，每基点为 0.01%。
    basis_points: list[Annotated[int, Field(ge=0, lt=10000)]] = Field(min_length=6, max_length=6)
    cost_cents: int = Field(gt=0)
    price_cents: int = Field(gt=0)
    advanced: dict[str, Annotated[float, Field(ge=0, le=1e8, allow_inf_nan=False)]] = Field(default_factory=dict, max_length=6500)
    fca_cents: list[int] | None = Field(default=None, min_length=2, max_length=2)


class SaveQuote(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    settings: CostSettings


def _plan_scope():
    if not DEMO:
        raise HTTPException(404, "仅路演版支持报价方案")
    if masking.is_enabled():
        raise HTTPException(409, "展示脱敏期间暂停使用本机方案库")
    return DEMO.base.name


def _plan_db():
    import sqlite3
    directory = demo.HOME.parent / "outputs" / "路演报价方案"
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "plans.sqlite3")
    db.execute("""CREATE TABLE IF NOT EXISTS plans (
        id TEXT PRIMARY KEY, scope TEXT, summary TEXT, snapshot BLOB)""")
    return db


@app.get("/api/demo/plans")
def list_plans():
    scope = _plan_scope()
    with closing(_plan_db()) as db:
        rows = [json.loads(r[0]) for r in db.execute(
            "SELECT summary FROM plans WHERE scope=? ORDER BY rowid DESC", (scope,))]
    _plan_scope()
    return rows


@app.post("/api/inquiry/{batch_id}/plans")
def save_plan(batch_id: str, body: SaveQuote):
    from ..demo import rfq
    scope = _plan_scope()
    name = body.name.strip()
    if not name or not body.settings.fca_cents:
        raise HTTPException(422, "请填写方案名称并确认 FCA 价格")
    batch = BATCHES.get(batch_id)
    meta = FORM_META.get(batch_id)
    if not batch or not meta or not meta.get("base"):
        raise HTTPException(409, "批次已过期，请重新载入")
    _, matches, form = batch
    settings = body.settings.model_dump()
    # Saving uses the same independent workbook reconciliation as downloading.
    _form_output(batch_id, revision=settings["revision"], settings=settings)
    _plan_scope()
    summary = dict(id=uuid4().hex, name=name, project=rfq.FORMS[form][:4],
                   created=time.strftime("%Y-%m-%d %H:%M:%S"),
                   cost=settings["cost_cents"], price=settings["price_cents"],
                   margin=settings["basis_points"][5], fca=settings["fca_cents"])
    snapshot = dict(form=form, matches=[asdict(m) for m in matches],
                    stats=meta["stats"], base=meta["base"], settings=settings)
    with closing(_plan_db()) as db, db:
        db.execute("INSERT INTO plans VALUES (?,?,?,?)",
                   (summary["id"], scope, json.dumps(summary), gzip.compress(json.dumps(snapshot).encode())))
    return summary


@app.post("/api/demo/plans/{plan_id}/open")
def open_plan(plan_id: str):
    from ..demo import rfq, rfq_match
    scope = _plan_scope()
    revision = _MASK_REVISION
    with closing(_plan_db()) as db:
        row = db.execute("SELECT summary,snapshot FROM plans WHERE scope=? AND id=?",
                         (scope, plan_id)).fetchone()
    if not row:
        raise HTTPException(404, "未找到当前模拟数据包的报价方案")
    snap = json.loads(gzip.decompress(row[1]))
    key = snap["form"]
    if key not in rfq.FORMS:
        raise HTTPException(409, "原空表版本已变更")
    lines = rfq.parse(BytesIO(rfq.original(key)))
    matches = [rfq_match.FormMatch(**m) for m in snap["matches"]]
    if revision != _MASK_REVISION:
        raise HTTPException(409, "展示设置已变化，请刷新页面")
    data = _register_batch(lines, matches, key, snap["stats"], snap["base"])
    data.update(plan=json.loads(row[0]), settings=snap["settings"], base=snap["base"])
    return data


@app.get("/api/demo/plans/{plan_id}/compare/{baseline}")
def compare_plans(plan_id: str, baseline: str):
    scope = _plan_scope()
    with closing(_plan_db()) as db:
        pair = []
        for key in (baseline, plan_id):
            row = db.execute("SELECT snapshot FROM plans WHERE scope=? AND id=?", (scope, key)).fetchone()
            if not row:
                raise HTTPException(404, "未找到方案，请刷新方案库")
            pair.append(json.loads(gzip.decompress(row[0])))
    a, b = pair
    if a["form"] != b["form"]:
        raise HTTPException(409, "请选择同一项目的两个方案")
    first, second = a["settings"], b["settings"]
    base = a["base"]
    advanced = base["advanced"]
    diff = []

    def add(label, old, new, unit=""):
        if old != new:
            diff.append([label, str(old) + unit, str(new) + unit])

    for i, rate in enumerate(base["rates"]):
        add(rate["name"], first["basis_points"][i]/100, second["basis_points"][i]/100, "%")
    for i, job in enumerate(base["jobs"]):
        add(advanced["labels"][str(job["row"])] + " · 手动工时",
            first["hours"][i], second["hours"][i], " h")
    for old, new in zip(a["matches"], b["matches"], strict=True):
        add(old["matched_name"] + " · 匹配原价", old["suggested_price"], new["suggested_price"], " 元")

    labels = {s["key"]: s["title"] + " · 计入报价" for s in advanced["switches"]}
    for table in advanced["tables"]:
        for title, *cells in table["rows"]:
            for col, cell in zip(table["columns"], cells):
                prefix = " · ".join([table["title"], title, col])
                if isinstance(cell, list):
                    labels[cell[0]] = prefix + "占比"
                    labels[cell[1]] = prefix + "工价"
                elif cell:
                    labels[cell] = prefix

    def display(snap, key):
        adv = snap["base"]["advanced"]
        kind = adv["fields"][key]
        percent = kind in ("share", "rate", "factor")
        changes = snap["settings"]["advanced"]
        if key in changes:
            value = changes[key]
        elif key in adv["graph"]["values"]:
            scale = 100 if percent else 10000 if kind == "wan" else 1
            value = adv["graph"]["values"][key] * scale
        else:
            return "公式联动"
        if kind == "flag":
            return "开启" if value else "关闭"
        return f"{value:,.{4 if kind == 'fx' else 2}f}" + ("%" if percent else "")

    for key in sorted(first["advanced"].keys() | second["advanced"].keys()):
        add(labels.get(key, key), display(a, key), display(b, key))
    _plan_scope()
    return diff


@app.delete("/api/demo/plans/{plan_id}")
def delete_plan(plan_id: str):
    scope = _plan_scope()
    with closing(_plan_db()) as db, db:
        db.execute("DELETE FROM plans WHERE id=? AND scope=?", (plan_id, scope))
    return {"ok": True}


@app.get("/api/inquiry/{batch_id}/cost")
def api_cost_snapshot(batch_id: str, revision: str):
    return _form_output(batch_id, preview=True, revision=revision)


@app.post("/api/inquiry/{batch_id}/filled.xlsx")
def api_export_estimate(batch_id: str, body: CostSettings):
    return _form_output(batch_id, revision=body.revision, settings=body.model_dump())


@app.get("/api/inquiry/{batch_id}/filled.xlsx")
def api_inquiry_filled(batch_id: str):
    meta = FORM_META.get(batch_id, {})
    batch = BATCHES.get(batch_id)
    if batch and "source" in meta:
        from ..matching import equipment
        if meta["revision"] != _MASK_REVISION:
            raise HTTPException(409, "脱敏设置已变化，请重新匹配")
        content = equipment.fill(meta["source"], batch[0], masking.mask_matches(batch[1]))
        if meta["revision"] != _MASK_REVISION:
            raise HTTPException(409, "脱敏设置已变化，请重新匹配")
        mime = ("application/vnd.ms-excel.sheet.macroEnabled.12" if meta["name"].endswith(".xlsm")
                else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        return Response(content, media_type=mime, headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(meta["name"])})
    return _form_output(batch_id)


def _form_output(batch_id, *, preview=False, revision=None, settings=None):
    batch = BATCHES.get(batch_id)
    if not DEMO or not batch or not batch[2]:
        raise HTTPException(404, "本批次没有可回填的模拟空表，请重新上传")
    from ..demo import rfq
    lines, matches, key = batch
    current = _MASK_REVISION
    if revision is not None and revision != current:
        raise HTTPException(409, "脱敏设置已变化，请重新匹配")
    if (preview or settings) and any(m.suggested_price is None for m in matches):
        raise HTTPException(409, "设备单价不完整，请先完成匹配")
    name = rfq.FORMS[key].replace("空表", "已回填").replace("Blank", "Filled")
    masked = masking.is_enabled()
    try:
        data = rfq.fill(key, lines, masking.mask_matches(matches), masked, conn=get_conn(),
                        preview=preview, settings=settings)
    except rfq.EstimateMismatch as exc:
        raise HTTPException(409, "Excel 重算金额与网页不一致，请检查参数或重新匹配") from exc
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.warning("原表导出失败：%s", type(exc).__name__)
        raise HTTPException(503, "成本计算失败，请检查本机 Codex 表格运行环境。仍可下载草稿。") from exc
    if current != _MASK_REVISION or masked != masking.is_enabled():
        raise HTTPException(409, "脱敏设置已变化，请重新匹配")
    if preview:
        if batch_id in FORM_META and not masked:
            FORM_META[batch_id]["base"] = data
        return Response(json.dumps(data, ensure_ascii=False), media_type="application/json",
                        headers={"Cache-Control": "no-store"})
    return _spreadsheet(data, name)

@app.get("/api/inquiry/{batch_id}/draft.xlsx")
def api_inquiry_draft(batch_id: str):
    if batch_id not in BATCHES:
        logger.warning("草稿下载失败：批次 %s… 不存在或已过期", batch_id[:8])
        raise HTTPException(404, "批次不存在或已过期，请重新上传")
    lines, matches, _ = BATCHES[batch_id]
    out = BytesIO()
    meta = FORM_META.get(batch_id, {})
    source = meta.get("source") or meta.get("draft_source")
    if source:
        from ..matching.equipment import extension
        from ..export.customer_draft import customer_draft
        suffix = extension(source)
        stem = meta.get("stem") or Path(meta["name"]).stem.rsplit("_", 1)[0]
        try:
            content = customer_draft(source, get_conn(), lines, masking.mask_matches(matches),
                                     CFG["data_root_abs"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        mime = ("application/vnd.ms-excel.sheet.macroEnabled.12" if suffix == ".xlsm"
                else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        filename = quote(stem + "_核价草稿" + suffix)
        return Response(content, media_type=mime, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})
    draft_mod.export_draft(get_conn(), lines, masking.mask_matches(matches), out,
                           data_root=CFG["data_root_abs"])
    filename = quote("模拟报价建议草稿.xlsx" if DEMO else "报价建议草稿.xlsx")
    return Response(out.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})


def _fill_from_draft_response(file: UploadFile, *, original_source=None, lines=None, fallback_stem=None):
    from zipfile import is_zipfile
    from ..export.customer_draft import fill_from_draft
    raw = file.file.read()
    if not raw or not is_zipfile(BytesIO(raw)):
        raise HTTPException(422, "请上传有效的 .xlsx 或 .xlsm 核价草稿文件")
    try:
        content, stats, suffix = fill_from_draft(raw, original_source=original_source, lines=lines)
    except (BadZipFile, OSError, KeyError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    stem = fallback_stem or Path(file.filename or "报价单").stem
    for tail in ("_核价草稿", "_参考回填", "_人民币未税参考", "_已回填"):
        if stem.endswith(tail):
            stem = stem[:-len(tail)]
            break
    mime = ("application/vnd.ms-excel.sheet.macroEnabled.12" if suffix == ".xlsm"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    filename = quote(stem + "_已回填" + suffix)
    return Response(content, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
        "X-Fill-Total": str(stats["total"]),
        "X-Fill-Filled": str(stats["filled"]),
        "X-Fill-Modified": str(stats["modified"]),
        "X-Fill-Added": str(stats["added"]),
        "X-Fill-Cleared": str(stats["cleared"]),
        "Access-Control-Expose-Headers": (
            "Content-Disposition, X-Fill-Total, X-Fill-Filled, "
            "X-Fill-Modified, X-Fill-Added, X-Fill-Cleared"),
    })


@app.post("/api/inquiry/{batch_id}/fill-from-draft")
def api_inquiry_fill_from_draft(batch_id: str, file: UploadFile = File(...)):
    meta = FORM_META.get(batch_id, {})
    batch = BATCHES.get(batch_id)
    if batch and "source" in meta:
        stem = Path(meta["name"]).stem.rsplit("_", 1)[0]
        return _fill_from_draft_response(
            file, original_source=meta["source"], lines=batch[0], fallback_stem=stem)
    raise HTTPException(409, "批次已过期或不支持回填，请重新上传对应原表")


@app.post("/api/inquiry/fill-from-draft")
def api_standalone_fill_from_draft(file: UploadFile = File(...)):
    return _fill_from_draft_response(file)


# ============ 统一成本测算（Top-Down + Bottom-Up + 融合 + 原版 V13 .xlsm 导出） ============

def _cost_plan_scope() -> str:
    if DEMO:
        return f"demo:{DEMO.base.name}"
    return "production"


@app.get("/api/cost/presets")
def api_cost_presets():
    from ..cost import get_presets_payload
    return get_presets_payload()


@app.post("/api/cost/parse-list")
def api_cost_parse_list(
    file: UploadFile = File(...),
    eur_cny: float = 7.694,
    usd_cny: float = 7.20,
    vat_rate: float = 0.13,
):
    from zipfile import is_zipfile
    from ..cost.parser import parse_confirmed_workbook
    raw = file.file.read()
    if not raw or not is_zipfile(BytesIO(raw)):
        raise HTTPException(422, "请上传有效的 .xlsx 或 .xlsm 确定版清单或核价草稿")
    try:
        return parse_confirmed_workbook(
            raw,
            filename=file.filename or "客户清单.xlsx",
            eur_cny=eur_cny,
            usd_cny=usd_cny,
            vat_rate=vat_rate,
        )
    except (BadZipFile, OSError, KeyError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/cost/from-batch/{batch_id}")
def api_cost_from_batch(
    batch_id: str,
    eur_cny: float = 7.694,
    usd_cny: float = 7.20,
    vat_rate: float = 0.13,
):
    from ..cost.parser import extract_from_batch
    batch = BATCHES.get(batch_id)
    if not batch:
        raise HTTPException(404, "匹配批次不存在或已过期，请重新上传清单")
    lines, matches, form = batch
    meta = FORM_META.get(batch_id, {})
    name = meta.get("name") or (form and f"路演空表_{batch_id[:6]}") or "当前匹配清单"
    if form:
        from ..demo import rfq
        name = rfq.FORMS.get(form, name)
    try:
        return extract_from_batch(
            lines, masking.mask_matches(matches), source_name=name,
            round_prices=("source" in meta or "draft_source" in meta),
            source=rfq.original(form) if form else meta.get("source") or meta.get("draft_source"),
            eur_cny=eur_cny, usd_cny=usd_cny, vat_rate=vat_rate,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _validate_cost_totals(payload, result):
    """落盘前按页面已确认的成本和报价逐项核验，旧 API 客户端可以不传。"""
    expected = payload.get("expected_totals")
    if expected is None:
        return
    fused, fca = result["fused"], result["fca"]
    totals = [fused["total_cost"], fused["price_ex_vat"], fused["price_inc_vat"],
              fca["b_price"], fca["c_price"]]
    if not isinstance(expected, list) or len(expected) != len(totals) or any(
        type(a) not in (float, int) or round(a, 2) != round(b, 2)
        for a, b in zip(expected, totals)
    ):
        raise HTTPException(409, "复算结果与页面金额不一致，请重新测算后再保存或导出")


@app.post("/api/cost/calculate")
def api_cost_calculate(body: dict):
    from ..cost.engine import calculate_cost
    try:
        res = calculate_cost(body or {})
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, f"成本测算参数错误：{exc}") from exc
    return {k: v for k, v in res.items() if k != "_export"}


@app.post("/api/cost/seed-bottomup")
def api_cost_seed_bottomup(body: dict):
    from ..cost.engine import seed_bottomup
    try:
        return seed_bottomup(body)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, f"工程量预测失败：{exc}") from exc


@app.post("/api/cost/export-v13")
def api_cost_export_v13(body: dict):
    from ..cost.engine import calculate_cost
    from ..cost.v13_export import export_v13_xlsm
    try:
        res = calculate_cost(body or {})
        _validate_cost_totals(body, res)
        content = export_v13_xlsm(res)
    except FileNotFoundError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, f"导出原版 V13 失败：{exc}") from exc
    proj = re.sub(r'[\\/:*?"<>|]+', "_", res["meta"]["project"]).strip() or "Project"
    filename = quote(f"{proj}_Cost_Summary_V13.xlsm")
    return Response(
        content,
        media_type="application/vnd.ms-excel.sheet.macroEnabled.12",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/cost/plans")
def api_cost_plans_list():
    from ..cost import plans as cost_plans
    return cost_plans.list_plans(_cost_plan_scope())


@app.post("/api/cost/plans")
def api_cost_plans_save(body: dict):
    from ..cost.engine import calculate_cost
    from ..cost import plans as cost_plans
    name = str((body or {}).get("name", "")).strip()
    if not name or len(name) > 60:
        raise HTTPException(422, "请填写 1 至 60 字的方案名称")
    payload = (body or {}).get("payload") or {}
    try:
        res = calculate_cost(payload)
        _validate_cost_totals(payload, res)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, f"方案参数无效：{exc}") from exc
    return cost_plans.save_plan(_cost_plan_scope(), name, payload, res)


@app.get("/api/cost/plans/{plan_id}")
def api_cost_plans_get(plan_id: str):
    from ..cost import plans as cost_plans
    data = cost_plans.get_plan(_cost_plan_scope(), plan_id)
    if not data:
        raise HTTPException(404, "未找到该报价测算方案")
    return data


@app.get("/api/cost/plans/{plan_id}/compare/{baseline_id}")
def api_cost_plans_compare(plan_id: str, baseline_id: str):
    from ..cost import plans as cost_plans
    diff = cost_plans.compare_plans(_cost_plan_scope(), plan_id, baseline_id)
    if not diff:
        raise HTTPException(404, "未找到用于对比的方案")
    return diff


@app.delete("/api/cost/plans/{plan_id}")
def api_cost_plans_delete(plan_id: str):
    from ..cost import plans as cost_plans
    if not cost_plans.delete_plan(_cost_plan_scope(), plan_id):
        raise HTTPException(404, "未找到要删除的方案")
    return {"ok": True}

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
def index(request: Request):
    if not app.state.access.signed_in(request):
        return local_access.welcome(app.state.access, DEMO)
    # 前端更新后避免浏览器沿用旧页面缓存
    path = Path(__file__).parent / "static" / "index.html"
    headers = {"Cache-Control": "no-store"}
    if DEMO:
        html = path.read_text(encoding="utf-8").replace("<body>", '<body data-demo="true">', 1)
        return HTMLResponse(html.replace("<title>", "<title>模拟路演 | ", 1), headers=headers)
    return FileResponse(path, headers=headers)


app.mount("/static", NoCacheStaticFiles(directory=Path(__file__).parent / "static"),
          name="static")
