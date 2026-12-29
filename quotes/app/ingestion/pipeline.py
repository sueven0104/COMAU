"""建库管道编排：扫描→解析→抽取→关联邮件条款→入库（幂等/断点续跑/复核报告）。"""
import argparse
import csv
import json
import logging
import re
import sqlite3
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from pathlib import Path

from .. import db
from ..config import load_config
from ..relpath import ANCHOR, to_relative
from ..logsetup import setup_logging
from ..sap.importer import find_header as find_sap_header
from . import chunker, msg_parser, pdf_parser, scanner, xlsx_parser
from .extractor import extract_from_payload
from .llm_client import LLMClient
from .. import fds, timer
from .normalize import (SEED_CATEGORIES, SUPPLIER_ALIASES, normalize_category,
                        normalize_supplier)
from .quality import check_items

log = logging.getLogger(__name__)

SKIP_TYPES = {".doc", ".pptx"}  # v1 暂不支持，进报告提示人工处理
PAYLOAD_MAX_CHARS = 60_000      # 单文件 payload 上限：超限截断并记复核，防止超大表格拖垮 LLM
PDF_VISION_CHUNK_PAGES = 5      # 扫描版 PDF 每片页数上限：避免长文档一次塞入过多页图超时
_SUPPLIER_FILE_RE = re.compile(r"\.(xlsx|xls|pdf|docx?|pptx?|msg|eml|csv)$", re.I)


def _load_alias_maps(conn):
    """从 db 文件所在目录读别名存档（project/category/supplier_aliases.json）。
    内存库无存档 → 空映射。存档由 scripts/normalize_*.py --apply 生成。"""
    maps = {"project": {}, "category": {}, "supplier": {}}
    main = next((r for r in conn.execute("PRAGMA database_list")
                 if r["name"] == "main"), None)
    if main and main["file"]:
        d = Path(main["file"]).parent
        for key, fname in (("project", "project_aliases.json"),
                           ("category", "category_aliases.json"),
                           ("supplier", "supplier_aliases.json")):
            p = d / fname
            if p.exists():
                maps[key] = json.loads(p.read_text(encoding="utf-8"))
    return maps


def _clean_supplier(s, supplier_aliases):
    """供应商防复发归一：别名存档（含垃圾→null）→ 语义别名 → 文件名/NA 守护。"""
    if not s:
        return None
    s = supplier_aliases.get(s, s)
    if not s:
        return None
    s = SUPPLIER_ALIASES.get(s, s)
    if _SUPPLIER_FILE_RE.search(s) or s.upper() in ("NA", "N/A", "未知", "待定", "推荐", "未知供应商"):
        return None
    return s

@dataclass
class WorkUnit:
    """一个 LLM 抽取工作单元：小文件=整个文件（chunk_index=0），
    大 xlsx=一个分片。n_chunks 为该文件总单元数。"""
    payload: str
    images: list | None
    chunk_index: int
    n_chunks: int
    sheets: tuple = ()


class SapWorkbook(ValueError):
    """采购订单必须由固定字段导入器处理。"""

def build_work_units(rec, tmpdir, payload_max_chars, xlsx_max_rows,
                     chunk_rows, chunk_chars, force_vision=False,
                     pdf_chunk_pages=PDF_VISION_CHUNK_PAGES) -> list[WorkUnit]:
    """按类型构造工作单元列表。xlsx 全量读取：不超限走单单元（与旧行为一致），
    超限（payload>payload_max_chars 或任一 sheet 行数>xlsx_max_rows）走内存分片；
    扫描版长 PDF 按 pdf_chunk_pages 分片抽取。"""
    if rec.file_type == ".xlsx":
        sheets = xlsx_parser.parse_xlsx(rec.path)          # 全量读取，不再静默截断
        if any(find_sap_header(s.rows) for s in sheets):
            raise SapWorkbook("检测到 SAP 采购订单表头，请使用 app.sap.importer")
        if all((s.row_numbers[-1] if s.row_numbers else len(s.rows)) <= xlsx_max_rows
               for s in sheets):
            sections = []
            for sheet in sheets:
                lines = [xlsx_parser.row_text(n, row) for n, row in sheet.numbered()]
                sections.append(f"## Sheet {sheet.name}\n" + "\n".join(lines))
            text = "\n\n".join(sections)
            if len(text) <= payload_max_chars:
                return [WorkUnit(text, None, 0, 1, tuple(sheets))]
        parts = list(chunker.worksheet_chunks(sheets, chunk_rows, min(chunk_chars, payload_max_chars)))
        return [WorkUnit(p, None, i, len(parts), (s,)) for i, (p, s) in enumerate(parts)]
    if rec.file_type == ".pdf":
        pdf = pdf_parser.parse_pdf(rec.path)
        # force_vision：价格列可能不在文本层（扫描件/价格以图嵌入），强制走视觉
        if not pdf.needs_vision and not force_vision:
            payload = "\n\n".join(f"## 第{i+1}页\n{t}" for i, t in enumerate(pdf.pages))
            return [WorkUnit(payload, None, 0, 1)]
        imgs = pdf_parser.render_pages_to_png(rec.path, Path(tmpdir) / "pdf_pages")
        if not imgs or pdf_chunk_pages <= 0 or len(imgs) <= pdf_chunk_pages:
            return [WorkUnit("这是一份报价单 PDF，请从图片中完整抽取报价明细。", imgs, 0, 1)]
        batches = [imgs[i:i + pdf_chunk_pages] for i in range(0, len(imgs), pdf_chunk_pages)]
        n_chunks = len(batches)
        units = []
        for idx, batch in enumerate(batches):
            start = idx * pdf_chunk_pages + 1
            end = start + len(batch) - 1
            prompt = (f"这是一份报价单 PDF（第{start}-{end}页，共{len(imgs)}页），"
                      "请从图片中完整抽取报价明细。")
            units.append(WorkUnit(prompt, batch, idx, n_chunks))
        return units
    if rec.file_type in (".png", ".jpg", ".jpeg"):
        return [WorkUnit("这是一张报价/价格截图，请抽取其中全部价格信息。", [rec.path], 0, 1)]
    raise ValueError(f"unsupported {rec.file_type}")

def _rebind_moved_sources(conn, root, records, review_rows):
    """保留搬移后的文件 ID，避免同一相对路径被当作新来源入库。"""
    root = Path(root)
    if root.name.lower() != ANCHOR.rstrip("/"):
        return records
    current_paths = {record.path for record in records}
    previous = {}
    for (path,) in conn.execute("SELECT DISTINCT path FROM source_files"):
        if path in current_paths or Path(path).is_file():
            continue
        relative = to_relative(path)
        if relative.lower().startswith(ANCHOR):
            previous.setdefault(relative[len(ANCHOR):], []).append(path)
    ready = []
    with conn:
        for record in records:
            relative = Path(record.path).relative_to(root).as_posix()
            candidates = previous.get(relative, [])
            if len(candidates) > 1:
                review_rows.append([record.path, "ERROR", "存在多个旧来源路径，无法唯一迁移"])
                continue
            if candidates:
                old_path = candidates[0]
                conn.execute(
                    """UPDATE source_files SET path=? WHERE path=?
                       AND NOT EXISTS (SELECT 1 FROM source_files WHERE path=?)""",
                    (record.path, old_path, record.path))
            ready.append(record)
    return ready


def prune_missing_files(conn, root, review_rows, n_scanned=None):
    """清理库中属于 root 之下但磁盘已不存在的源文件（级联删条目/向量）。
    root 之外的路径（历史迁移残留等）不删除，仅计数报告。
    n_scanned 为本次扫描到的文件数：扫描为空而 root 内仍有库存路径时，
    疑似 root 未挂载/不可读，跳过清理以防批量误删（安全守护）。"""
    root_path = Path(root)
    if n_scanned == 0:
        n_inside = sum(
            1 for (p,) in conn.execute("SELECT DISTINCT path FROM source_files")
            if _is_under(p, root_path))
        if n_inside:
            log.warning("本次扫描 0 个文件但库内 root 下仍有 %d 个源文件，"
                        "疑似 root 未挂载或不可读，跳过 prune 以防批量误删", n_inside)
            return
    n_pruned = n_foreign = 0
    for (p,) in conn.execute("SELECT DISTINCT path FROM source_files").fetchall():
        if not _is_under(p, root_path):
            n_foreign += 1
            continue
        if not Path(p).exists():
            with conn:
                conn.execute("DELETE FROM source_files WHERE path=?", (p,))
            review_rows.append([p, "PRUNE", "源文件已不在磁盘，库内数据已删除"])
            n_pruned += 1
            log.info("prune 删除失存源文件：%s", p)
    log.info("prune 完成：删除 %d 个失存源文件；root 外保留 %d 个",
             n_pruned, n_foreign)

def _is_under(path, root_path):
    try:
        Path(path).relative_to(root_path)
        return True
    except ValueError:
        return False

def build_email_map(records, tmpdir):
    """附件按内容索引，同时记录重名的文件，避免错误地继承邮件条款。"""
    by_hash, names, meta_map = {}, set(), {}
    for i, rec in enumerate(records):
        if rec.file_type != ".msg":
            continue
        try:
            em = msg_parser.parse_msg(rec.path, Path(tmpdir) / "emails" / str(i))
        except msg_parser.ParseError as exc:
            log.warning("邮件解析失败：%s", exc)
            continue
        meta_map[rec.path] = em
        for attachment in em.attachments:
            names.add(attachment.name.casefold())
            digest = scanner.file_hash(Path(attachment.path))
            by_hash.setdefault(digest, {})[rec.path] = rec
    return by_hash, names, meta_map


def _linked_email(rec, by_hash, names, messages):
    matches = list(by_hash.get(rec.content_hash, {}).values())
    if not matches:
        if Path(rec.path).name.casefold() in names:
            return None, "同名邮件附件内容不同，未继承邮件条款"
        return None, None
    # 同一份附件可能被转发多次，优先匹配同项目、同目录的邮件。
    for related in (lambda m: m.project_code == rec.project_code,
                    lambda m: Path(m.path).parent == Path(rec.path).parent):
        local = [m for m in matches if related(m)]
        if local:
            matches = local
    if len(matches) == 1:
        return messages[matches[0].path], None
    return None, "多封邮件含相同附件，无法唯一确定条款来源"


def run_ingestion(root, conn, client, report_path, workers=1,
                  payload_max_chars=PAYLOAD_MAX_CHARS, xlsx_max_rows=400,
                  xlsx_chunk_rows=220, xlsx_chunk_chars=30_000, prune=False,
                  force_vision=False, pdf_chunk_pages=PDF_VISION_CHUNK_PAGES):
    t_start = time.perf_counter()
    log.info("建库开始：root=%s workers=%d payload上限=%d xlsx行判定=%d "
             "分片预算=%d行/%d字符", root, workers, payload_max_chars,
             xlsx_max_rows, xlsx_chunk_rows, xlsx_chunk_chars)
    root = Path(root).resolve()
    records, skipped = scanner.scan_directory(root)
    review_rows, failures, n_items = [], [], 0
    for p in skipped:  # 扫描期哈希失败的文件进报告，避免静默丢失
        review_rows.append([p, "SKIP", "无法读取文件（被占用？）"])
    records = _rebind_moved_sources(conn, root, records, review_rows)
    if prune:  # 处理前清理：删除 root 之下磁盘已不存在的源文件（级联删条目/向量）
        prune_missing_files(conn, root, review_rows, n_scanned=len(records))

    def _extract_one(rec, unit, work_idx):
        """工作线程：解析+抽取（无 DB 访问、无共享可变状态），返回结果 dict。
        unit=None 表示 pdf/图片（渲染页图耗时），在线程内构建单元；
        .msg 不走 build_work_units（需 meta_map 与 email 元数据），线程内自建单单元。"""
        name = Path(rec.path).name
        t0 = time.perf_counter()
        try:
            if unit is None and rec.file_type != ".msg":
                unit = build_work_units(
                    rec, Path(tmpdir) / f"file_{work_idx}", payload_max_chars,
                    xlsx_max_rows, xlsx_chunk_rows, xlsx_chunk_chars,
                    force_vision=force_vision)[0]
            label = name if unit is None or unit.n_chunks == 1 else \
                f"{name}（第{unit.chunk_index + 1}/{unit.n_chunks}片）"
            log.info("[%d] 开始处理 %s（%s）", work_idx, label, rec.file_type)
            if rec.file_type == ".msg":
                em = meta_map.get(rec.path) or msg_parser.parse_msg(
                    rec.path, Path(tmpdir) / "emails" / Path(rec.path).stem)
                payload = (f"邮件主题:{em.subject}\n发件人:{em.sender}\n"
                           f"日期:{em.date}\n正文:\n{em.body}")
                images = None
                email_meta = em
                unit = WorkUnit(payload, None, 0, 1)  # 邮件整体即单工作单元
            else:
                payload, images = unit.payload, unit.images
                email_meta = linked.get(rec.path)
            truncated = len(payload) > payload_max_chars
            if truncated:
                payload = payload[:payload_max_chars]
            out = extract_from_payload(client, label, payload,
                                       images=images,
                                       known_categories=known_categories,
                                       known_suppliers=known_suppliers)
            out["items"], issues = check_items(out["items"], unit.sheets)
            out["issues"].extend(issues)
            log.info("[%d] 完成 %s：抽取 %d 条，耗时 %.1fs",
                     work_idx, label, len(out["items"]), time.perf_counter() - t0)
            return {"rec": rec, "unit": unit, "label": label, "out": out,
                    "email_meta": email_meta, "truncated": truncated}
        except Exception as e:  # 断点续跑：单单元失败记录后继续，不中断整体
            log.error("[%d] 处理失败 %s（耗时 %.1fs）：%s",
                      work_idx, name, time.perf_counter() - t0, e)
            return {"rec": rec, "unit": unit, "label": name, "error": str(e)}

    with tempfile.TemporaryDirectory(prefix="quotes_") as tmpdir:
        attachments, names, meta_map = build_email_map(records, tmpdir)
        linked = {}
        review_links = set()
        for record in records:
            if record.file_type == ".msg":
                continue
            linked[record.path], issue = _linked_email(record, attachments, names, meta_map)
            if issue:
                review_links.add(record.path)
                review_rows.append([record.path, "LINK", issue])
        known_categories = [r[0] for r in conn.execute(
            "SELECT DISTINCT category FROM quote_items WHERE category IS NOT NULL")]
        known_categories = sorted(set(known_categories + SEED_CATEGORIES))
        known_suppliers = sorted({r["name"] for r in conn.execute("SELECT name FROM suppliers")})
        aliases = _load_alias_maps(conn)  # 入库即归一，防止变体随新数据复发

        todo = []  # (rec, unit, 序号)：unit=None 表示非 xlsx 线程内构建
        n_unchanged = 0
        replacing = set()
        sap_hashes = {r[0] for r in conn.execute("SELECT content_hash FROM sap_po_files")}
        stored = {}
        for path, digest in conn.execute("SELECT DISTINCT path, content_hash FROM source_files"):
            stored.setdefault(path, set()).add(digest)
        # 同项目下已有来源优先，避免排序靠前的新副本把同一文件再导一次。
        owners = {(r.project_code, r.content_hash): r.path for r in records
                  if stored.get(r.path) == {r.content_hash}}

        pdf_seq = 0

        def _units_or_report(rec):
            """主线程构建分片单元（xlsx/pdf 续跑判定需知片数）。
            解析失败（损坏文件 BadZipFile 等）按文件记 ERROR 并返回 None，不中止整轮。"""
            nonlocal pdf_seq
            try:
                sub = Path(tmpdir) / (f"pdf_{pdf_seq}" if rec.file_type == ".pdf" else "file_pre")
                if rec.file_type == ".pdf":
                    pdf_seq += 1
                return build_work_units(rec, sub, payload_max_chars, xlsx_max_rows,
                                        xlsx_chunk_rows, xlsx_chunk_chars,
                                        force_vision=force_vision,
                                        pdf_chunk_pages=pdf_chunk_pages)
            except SapWorkbook as e:
                review_rows.append([rec.path, "SKIP", str(e)])
                return None
            except Exception as e:  # 解析已从 worker 移至主线程，容错也须在此接住
                log.error("%s 解析失败，跳过该文件 %s：%s", rec.file_type, rec.path, e)
                review_rows.append([rec.path, "ERROR",
                                    f"{Path(rec.path).name}：{str(e)[:200]}"])
                return None

        def _enqueue(rec):
            """把一个待处理文件拆成工作单元入队。xlsx/pdf 在主线程构建（分片续跑需知片数）；
            图片/邮件单元在线程内构建。"""
            if rec.file_type in (".xlsx", ".pdf"):
                units = _units_or_report(rec)
                if units is None:
                    return
                for u in units:
                    todo.append((rec, u, len(todo) + 1))
            else:
                todo.append((rec, None, len(todo) + 1))

        for rec in records:
            if rec.file_type == ".xlsx" and rec.content_hash in sap_hashes:
                review_rows.append([rec.path, "SKIP", "此文件已由 SAP 导入器处理"])
                continue
            owner = owners.setdefault((rec.project_code, rec.content_hash), rec.path)
            if owner != rec.path:
                review_rows.append([rec.path, "DUPLICATE", f"同项目文件内容相同，保留 {owner}"])
                continue
            done = db.chunks_for_file(conn, rec.path, rec.content_hash)
            if stored.get(rec.path, set()) - {rec.content_hash}:
                done = []
            email = linked.get(rec.path)
            if done and (email or rec.path in review_links):
                expected = (email.subject, email.sender, email.date, email.body or None) if email else (None,) * 4
                columns = ("email_subject", "email_from", "email_date", "email_body")
                if any(tuple(chunk[k] for k in columns) != expected for chunk in done):
                    done = []
            if done:
                n_total = done[0]["chunk_total"]
                have = {r["chunk_index"] for r in done}
                if have == set(range(n_total)) and all(r["chunk_total"] == n_total for r in done):
                    n_unchanged += 1  # 幂等：该哈希下所有片已完成
                    log.debug("内容未变化，跳过 %s", rec.path)
                    continue
                if rec.file_type in (".xlsx", ".pdf"):  # 同版本部分片缺失 → 只补缺的片
                    units = _units_or_report(rec)
                    if units is None:
                        continue
                    if len(units) != n_total or any(r["chunk_total"] != n_total for r in done):
                        replacing.add(rec.path)
                        have.clear()
                    for u in units:
                        if u.chunk_index not in have:
                            todo.append((rec, u, len(todo) + 1))
                    continue
                # 非 xlsx 理论上片齐全，缺失则全量重跑
                _enqueue(rec)
                continue
            if rec.file_type in SKIP_TYPES:
                review_rows.append([rec.path, "SKIP", "v1 暂不支持该格式，请人工处理"])
                log.info("暂不支持格式，跳过 %s", rec.path)
                continue
            if rec.path in stored:
                replacing.add(rec.path)
            _enqueue(rec)
        log.info("待处理 %d 个工作单元（未变化跳过 %d 个文件，不支持格式 %d 个）",
                 len(todo), n_unchanged,
                 sum(1 for r in review_rows if r[1] == "SKIP" and r[2].startswith("v1")))

        def _run_all():
            if workers <= 1:
                for rec, unit, i in todo:
                    yield _extract_one(rec, unit, i)
            else:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    futures = [ex.submit(_extract_one, rec, unit, i)
                               for rec, unit, i in todo]
                    for f in futures:
                        yield f.result()

        def _write(res):
            rec = res["rec"]
            unit = res["unit"]
            out = res["out"]
            email_meta = res["email_meta"]
            items = out["items"]
            supplier_name = normalize_supplier(out["supplier_name"], known_suppliers) \
                if out["supplier_name"] else None
            supplier_name = _clean_supplier(supplier_name, aliases["supplier"])
            email_terms = out["email_terms"]
            if not email_terms and email_meta and not email_meta.body.lstrip().startswith("[WARNING]"):
                email_terms = email_meta.body[:200]
            for it in items:
                if supplier_name and not it.get("supplier"):
                    it["supplier"] = supplier_name
                if email_terms and not it.get("terms"):
                    it["terms"] = email_terms
                it.setdefault("confidence", 0.9)  # 置信度仅供参考，不做复核标记
                # 归一防复发：别名存档 + 规则（2026-11-15 全量审计后加）
                equipment = fds.device(it.get("product_name")) or fds.device(it.get("category"))
                if timer.device(it.get("product_name")):
                    it["category"] = "Timer"
                elif equipment:
                    it["category"] = equipment
                elif it.get("category"):
                    it["category"] = normalize_category(
                        aliases["category"].get(it["category"], it["category"]))
                if it.get("item_project"):
                    it["item_project"] = aliases["project"].get(
                        it["item_project"], it["item_project"])
                if it.get("supplier"):
                    sup = normalize_supplier(it["supplier"], known_suppliers)
                    it["supplier"] = _clean_supplier(sup, aliases["supplier"])
            sf_id = db.upsert_source_file(conn, {
                "path": rec.path, "content_hash": rec.content_hash,
                "chunk_index": unit.chunk_index, "chunk_total": unit.n_chunks,
                "file_type": rec.file_type, "project_code": rec.project_code,
                "email_subject": email_meta.subject if email_meta else None,
                "email_from": email_meta.sender if email_meta else None,
                "email_date": email_meta.date if email_meta else None,
                "email_body": (email_meta.body or None) if email_meta else None,
                "processed_at": db.now()})
            db.delete_items_for_file(conn, sf_id)
            db.insert_quote_items(conn, sf_id, rec.project_code, items)
            if supplier_name:
                conn.execute("INSERT OR IGNORE INTO suppliers(name) VALUES(?)", (supplier_name,))
            return len(items)

        # 结果按入队顺序返回。同一文件的新版全部成功才替换，等待模型时不持有写锁。
        # 首次建库仍保留成功片，可按原哈希补跑其余片。
        for path, results in groupby(_run_all(), key=lambda r: r["rec"].path):
            ready = []
            incomplete = False
            for res in results:
                if "error" in res:
                    failures.append((path, res["error"]))
                    review_rows.append([path, "ERROR", f"{res['label']}：{res['error'][:200]}"])
                    incomplete = True
                    continue
                if res["truncated"]:
                    review_rows.append([path, "TRUNCATED", f"内容超 {payload_max_chars} 字符，本片未入库"])
                    incomplete = True
                    continue
                for kind, loc, message in res["out"]["issues"]:
                    review_rows.append([path, kind, f"{loc}：{message}"])
                ready.append(res)
            if path in replacing and (incomplete or not any(r["out"]["items"] for r in ready)):
                review_rows.append([path, "ERROR", "新版抽取不完整或明细为空，已保留旧版"])
                continue
            if not ready:
                continue
            try:
                with conn:
                    written = sum(_write(r) for r in ready)
                    db.delete_extra_chunks(conn, path, ready[0]["unit"].n_chunks)
                n_items += written
                log.info("%s 写入 %d 片，共 %d 条", Path(path).name, len(ready), written)
            except sqlite3.Error as exc:
                failures.append((path, str(exc)))
                review_rows.append([path, "ERROR", f"写入失败，已回滚：{str(exc)[:200]}"])

    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with open(report_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["文件", "位置", "问题"])
        w.writerows(review_rows)
    log.info("建库完成：入库 %d 条；复核 %d 条；失败 %d 个文件；耗时 %.1fs；"
             "复核报告 %s", n_items, len(review_rows), len(failures),
             time.perf_counter() - t_start, report_path)
    for p, e in failures:
        log.error("失败文件 %s：%s", p, e)
    return report_path

def main():
    ap = argparse.ArgumentParser(description="报价数据建库管道")
    ap.add_argument("--root", default=None)
    ap.add_argument("--db", default=None)
    ap.add_argument("--report", default=None)
    ap.add_argument("--workers", type=int, default=None,
                    help="并行抽取线程数（默认取 config 的 workers，缺省 1）")
    ap.add_argument("--payload-max", type=int, default=None,
                    help="单文件 payload 字符上限（默认 60000，超大表格可调小）")
    ap.add_argument("--xlsx-max-rows", type=int, default=None,
                    help="xlsx 每 sheet 最大行数（默认 400）")
    ap.add_argument("--prune", action="store_true",
                    help="清理库中磁盘已不存在的源文件（含其条目与向量）")
    ap.add_argument("--xlsx-chunk-rows", type=int, default=None,
                    help="xlsx 分片行数预算（默认 220）")
    ap.add_argument("--xlsx-chunk-chars", type=int, default=None,
                    help="xlsx 分片字符预算（默认 30000）")
    ap.add_argument("--force-vision", action="store_true",
                    help="PDF 强制走视觉模型抽取（价格列不在文本层时用）")
    args = ap.parse_args()
    cfg = load_config()
    root = args.root or cfg["data_root_abs"]
    db_path = args.db or cfg["db_path_abs"]
    report = args.report or (Path(db_path).parent / "review.csv")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # 长时间批量运行：默认落一份日志文件便于回溯（可用 QUOTES_LOG_FILE 覆盖）
    logfile = (Path(db_path).parent / "logs"
               / f"ingestion_{datetime.now():%Y%m%d_%H%M%S}.log")
    setup_logging(logfile=logfile)
    log.info("运行参数：root=%s db=%s report=%s workers=%s",
             root, db_path, report, args.workers or cfg.get("workers", 1))
    conn = db.connect(db_path)
    client = LLMClient(cfg)
    run_ingestion(root, conn, client, report,
                  workers=args.workers or cfg.get("workers", 1),
                  payload_max_chars=args.payload_max or PAYLOAD_MAX_CHARS,
                  xlsx_max_rows=args.xlsx_max_rows or cfg.get("xlsx_max_rows", 400),
                  xlsx_chunk_rows=args.xlsx_chunk_rows or cfg.get("xlsx_chunk_rows", 220),
                  xlsx_chunk_chars=args.xlsx_chunk_chars or cfg.get("xlsx_chunk_chars", 30_000),
                  prune=args.prune, force_vision=args.force_vision)

if __name__ == "__main__":
    main()
