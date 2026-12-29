"""SQLite 访问层：建表、source_files/quote_items 读写、检索。"""
import logging
import re
import sqlite3
from contextlib import nullcontext
from datetime import datetime, timezone

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_files(
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL,
  chunk_index INTEGER NOT NULL DEFAULT 0,
  chunk_total INTEGER NOT NULL DEFAULT 1,
  content_hash TEXT NOT NULL,
  file_type TEXT NOT NULL,
  project_code TEXT NOT NULL,
  email_subject TEXT, email_from TEXT, email_date TEXT, email_body TEXT,
  processed_at TEXT NOT NULL,
  UNIQUE(path, chunk_index)
);
CREATE TABLE IF NOT EXISTS quote_items(
  id INTEGER PRIMARY KEY,
  source_file_id INTEGER NOT NULL REFERENCES source_files(id) ON DELETE CASCADE,
  project_code TEXT NOT NULL,
  item_project TEXT,
  supplier TEXT, category TEXT, product_name TEXT, spec TEXT,
  brand TEXT, model TEXT,
  qty REAL, unit TEXT, unit_price REAL, currency TEXT, tax_included INTEGER,
  price_status TEXT, quote_date TEXT, terms TEXT,
  source_location TEXT,
  confidence REAL NOT NULL DEFAULT 1.0,
  needs_review INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_category ON quote_items(category);
CREATE INDEX IF NOT EXISTS idx_items_supplier ON quote_items(supplier);
CREATE INDEX IF NOT EXISTS idx_items_source_file ON quote_items(source_file_id);
CREATE INDEX IF NOT EXISTS idx_items_quote_date ON quote_items(quote_date DESC, id ASC);
CREATE TABLE IF NOT EXISTS suppliers(
  name TEXT PRIMARY KEY, aliases TEXT NOT NULL DEFAULT '[]', brands TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS supplier_contacts(
  id INTEGER PRIMARY KEY, company_name TEXT, contact_name TEXT, phone TEXT,
  email_raw TEXT, emails_json TEXT NOT NULL, agency_raw TEXT, brand TEXT,
  product TEXT, remarks TEXT, raw_row_json TEXT NOT NULL, review_flags_json TEXT NOT NULL,
  source_key TEXT NOT NULL, source_file TEXT NOT NULL, content_hash TEXT NOT NULL,
  sheet_name TEXT NOT NULL, row_no INTEGER NOT NULL, imported_at TEXT NOT NULL,
  UNIQUE(source_key, sheet_name, row_no)
);
CREATE TABLE IF NOT EXISTS item_vectors(
  item_id INTEGER PRIMARY KEY REFERENCES quote_items(id) ON DELETE CASCADE,
  text TEXT NOT NULL,
  vector TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sap_po_files(
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  file_name TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  purchasing_group TEXT,
  row_count INTEGER,
  imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sap_po_items(
  id INTEGER PRIMARY KEY,
  sap_file_id INTEGER NOT NULL REFERENCES sap_po_files(id) ON DELETE CASCADE,
  row_no INTEGER,
  purchase_order TEXT, po_item TEXT,
  material TEXT, material_desc TEXT,
  manufacturer TEXT, manufacturer_part_no TEXT,
  wbs_element TEXT,
  po_qty REAL, order_unit TEXT,
  purchasing_group TEXT,
  vendor_code TEXT, vendor_name TEXT,
  po_date TEXT, pr_no TEXT, pr_item TEXT,
  sched_date TEXT, qty_delivered REAL,
  orig_confirm_date TEXT, confirm_date TEXT,
  company_code TEXT, plant TEXT, open_qty REAL,
  requisitioner TEXT, release_status TEXT,
  net_price REAL, order_value REAL, currency TEXT,
  delivery_date TEXT, gr_date TEXT, on_time INTEGER,
  category TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sap_items_file ON sap_po_items(sap_file_id);
CREATE INDEX IF NOT EXISTS idx_sap_items_vendor ON sap_po_items(vendor_name);
CREATE INDEX IF NOT EXISTS idx_sap_items_date ON sap_po_items(po_date);
CREATE INDEX IF NOT EXISTS idx_sap_items_po ON sap_po_items(purchase_order);
CREATE INDEX IF NOT EXISTS idx_sap_items_category ON sap_po_items(category);
CREATE INDEX IF NOT EXISTS idx_sap_items_split ON sap_po_items(sap_file_id, purchase_order, po_item, currency);
"""

# 统一检索数据源：报价条目 + SAP 采购订单行，字段语义对齐，供问答检索使用。
# 用子查询而非 VIEW：避免视图依赖阻塞历史库的列迁移（如 DROP COLUMN item_project）。
from . import fds

# 成交金额本身就是未税价。兼容旧库和只读包，仅统一税别，不折算单价。
QUOTE_TAX_SQL = "CASE WHEN price_status='成交价' THEN 0 ELSE tax_included END"
ALL_ITEMS_SQL = f"""
SELECT
  'quote' AS origin,
  'q:' || qi.id AS uid,
  qi.id AS id,
  qi.project_code AS project_code,
  qi.item_project AS item_project,
  qi.supplier AS supplier,
  {fds.category_sql("qi.product_name", "qi.category")} AS category,
  qi.product_name AS product_name,
  qi.spec AS spec,
  qi.brand AS brand,
  qi.model AS model,
  qi.qty AS qty,
  qi.unit AS unit,
  qi.unit_price AS unit_price,
  qi.currency AS currency,
  {QUOTE_TAX_SQL} AS tax_included,
  qi.price_status AS price_status,
  qi.quote_date AS quote_date,
  qi.terms AS terms,
  qi.source_location AS source_location,
  qi.confidence AS confidence,
  qi.needs_review AS needs_review,
  sf.path AS source_path
FROM quote_items qi
LEFT JOIN source_files sf ON sf.id = qi.source_file_id
UNION ALL
SELECT
  'sap' AS origin,
  's:' || s.id AS uid,
  s.id AS id,
  'SAP' AS project_code,
  CASE WHEN instr(s.wbs_element,'-') > 1
       THEN substr(s.wbs_element,1,instr(s.wbs_element,'-')-1)
       ELSE NULLIF(s.wbs_element,'') END AS item_project,
  s.vendor_name AS supplier,
  {fds.category_sql("s.material_desc", "s.category")} AS category,
  s.material_desc AS product_name,
  COALESCE(NULLIF(s.manufacturer_part_no, ''), s.material) AS spec,
  s.manufacturer AS brand,
  s.material AS model,
  s.po_qty AS qty,
  s.order_unit AS unit,
  CASE
    -- 订单净价可能按件、数量却按包。明显对不上时仅保留原表值，
    -- 同一订单行分摊到多条 WBS 时先用合并金额核对。
    WHEN s.po_qty > 0 AND s.price > 0 AND s.order_value IS NOT NULL
         AND ABS(s.price * s.po_qty - s.order_value) > MAX(0.01, s.order_value * 0.01)
      THEN CASE WHEN ABS(s.price * s.po_qty - (
        SELECT SUM(part.order_value) FROM sap_po_items part
         WHERE part.sap_file_id=s.sap_file_id AND part.purchase_order=s.purchase_order
           AND part.po_item=s.po_item AND part.currency=s.currency
      )) <= 0.01 THEN s.price END
    ELSE s.price
  END AS unit_price,
  s.currency AS currency,
  0 AS tax_included,          -- PO Net Price 为未税净价
  '成交价' AS price_status,     -- 已下 PO，按成交价参与比价
  s.po_date AS quote_date,
  NULL AS terms,
  'PO ' || s.purchase_order || '/' || s.po_item || ' 行' || s.row_no AS source_location,
  1.0 AS confidence,
  0 AS needs_review,
  f.path AS source_path
FROM (
  -- 旧库的文本净价须能按标准千分位原样还原，先转数值再核对行金额。
  SELECT *, CASE
    WHEN typeof(net_price) IN ('integer', 'real') THEN net_price
    WHEN typeof(net_price)='text' AND trim(net_price) NOT GLOB '*[^0-9.,-]*'
         AND json_valid(replace(trim(net_price), ',', ''))
         AND substr(trim(net_price), 1, instr(trim(net_price)||'.', '.')-1)
             = printf('%,d', CAST(replace(net_price, ',', '') AS INTEGER))
         AND instr(substr(trim(net_price), instr(trim(net_price)||'.', '.')), ',')=0
      THEN CAST(replace(net_price, ',', '') AS REAL)
  END AS price FROM sap_po_items
) s
JOIN sap_po_files f ON f.id = s.sap_file_id
-- 保留 SAP 原始行供核算。退货和零数量分摊行不代表新的采购。
WHERE (s.po_qty IS NULL OR s.po_qty > 0)
  AND (s.order_value IS NULL OR s.order_value >= 0)
  AND (s.price IS NULL OR s.price >= 0)
"""

def _migrate_source_files(conn):
    """旧库（UNIQUE(path)，无 chunk_index/chunk_total）→ 新结构，数据全映射为单文件行。
    须临时关外键：DROP source_files 会触发对 quote_items 的隐式级联清空。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(source_files)")]
    if not cols or ("chunk_index" in cols and "chunk_total" in cols):
        return
    log.info("迁移 source_files：新增 chunk_index/chunk_total（UNIQUE(path, chunk_index)）")
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.executescript("""
        BEGIN TRANSACTION;
        CREATE TABLE source_files_new(
          id INTEGER PRIMARY KEY,
          path TEXT NOT NULL,
          chunk_index INTEGER NOT NULL DEFAULT 0,
          chunk_total INTEGER NOT NULL DEFAULT 1,
          content_hash TEXT NOT NULL,
          file_type TEXT NOT NULL,
          project_code TEXT NOT NULL,
          email_subject TEXT, email_from TEXT, email_date TEXT, email_body TEXT,
          processed_at TEXT NOT NULL,
          UNIQUE(path, chunk_index)
        );
        INSERT INTO source_files_new(id,path,chunk_index,chunk_total,content_hash,
          file_type,project_code,email_subject,email_from,email_date,email_body,processed_at)
          SELECT id,path,0,1,content_hash,file_type,project_code,
          email_subject,email_from,email_date,email_body,processed_at FROM source_files;
        DROP TABLE source_files;
        ALTER TABLE source_files_new RENAME TO source_files;
        COMMIT;
        """)
    except Exception:
        conn.rollback()  # 事务开着时 PRAGMA foreign_keys=ON 无效，须先回滚再恢复
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")

def _migrate_quote_items(conn):
    """旧库无 item_project 列时补列：条目级真实项目（如 BA汇总源表 Project 列），
    空值回退到 folder 级 project_code。"""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(quote_items)")]
    if cols and "item_project" not in cols:
        conn.execute("ALTER TABLE quote_items ADD COLUMN item_project TEXT")
        log.info("迁移 quote_items：新增 item_project 列")

def connect(db_path) -> sqlite3.Connection:
    # check_same_thread=False：Web 服务（线程池）与测试 TestClient 需跨线程用同一连接；
    # 本地单用户、低并发场景下安全
    log.debug("连接数据库 %s", db_path)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    _migrate_source_files(conn)
    _migrate_quote_items(conn)
    return conn

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def upsert_source_file(conn, rec: dict) -> int:
    rec = {**rec, "chunk_index": rec.get("chunk_index", 0),
           "chunk_total": rec.get("chunk_total", 1)}
    cur = conn.execute(
        """INSERT INTO source_files(path,chunk_index,chunk_total,content_hash,
             file_type,project_code,email_subject,email_from,email_date,email_body,
             processed_at)
           VALUES(:path,:chunk_index,:chunk_total,:content_hash,:file_type,
             :project_code,:email_subject,:email_from,:email_date,:email_body,
             :processed_at)
           ON CONFLICT(path, chunk_index) DO UPDATE SET
             chunk_total=excluded.chunk_total, content_hash=excluded.content_hash,
             file_type=excluded.file_type, project_code=excluded.project_code, email_subject=excluded.email_subject,
             email_from=excluded.email_from, email_date=excluded.email_date,
             email_body=excluded.email_body, processed_at=excluded.processed_at
           RETURNING id""", rec)
    row = cur.fetchone()  # RETURNING 需先取回结果；commit 由调用方（事务边界）负责
    return row[0]

def chunks_for_file(conn, path: str, content_hash: str) -> list:
    """该路径在指定内容哈希下已入库的分片行（续跑依据：片齐全即文件完成）。"""
    return conn.execute(
        "SELECT id, chunk_index, chunk_total, email_subject, email_from, email_date, email_body FROM source_files "
        "WHERE path=? AND content_hash=?", (path, content_hash)).fetchall()

ITEM_COLUMNS = ["item_project", "supplier", "category", "product_name", "spec",
                "brand", "model",
                "qty", "unit", "unit_price", "currency", "tax_included",
                "price_status", "quote_date", "terms", "source_location",
                "confidence", "needs_review"]

QUOTE_ITEMS_SQL = "SELECT id,source_file_id,project_code," + ",".join(
    f"{QUOTE_TAX_SQL} AS tax_included" if col == "tax_included" else col
    for col in ITEM_COLUMNS
) + ",created_at FROM quote_items"


def insert_quote_items(conn, source_file_id: int, project_code: str, items: list) -> list:
    ids = []
    placeholders = ",".join("?" * (len(ITEM_COLUMNS) + 3))
    # sqlite3 的嵌套 with conn 会提前提交调用方事务，导致后续分片写失败无法回滚。
    with (nullcontext() if conn.in_transaction else conn):
        for it in items:
            row = [it.get(c) for c in ITEM_COLUMNS]
            tax = False if it.get("price_status") == "成交价" else it.get("tax_included")
            row[ITEM_COLUMNS.index("tax_included")] = None if tax is None else int(bool(tax))
            row[ITEM_COLUMNS.index("confidence")] = it.get("confidence", 1.0)
            row[ITEM_COLUMNS.index("needs_review")] = int(bool(it.get("needs_review")))
            cur = conn.execute(
                f"""INSERT INTO quote_items(source_file_id, project_code, {','.join(ITEM_COLUMNS)}, created_at)
                    VALUES({placeholders})""",
                (source_file_id, project_code, *row, now()))
            ids.append(cur.lastrowid)
    return ids

def delete_items_for_file(conn, source_file_id: int):
    # 不在函数内 commit：与 upsert/insert 由调用方包在同一事务中，保证原子性
    conn.execute("DELETE FROM quote_items WHERE source_file_id=?", (source_file_id,))

def backfill_item_project(conn, project_code: str) -> tuple:
    """从源 xlsx 按条目 source_location（Sheet 名!R行号）精确回填 item_project。

    适用源表含 Project 列的场景（如 BA汇总分片：列头 Brand|Project|Configuration|...）。
    返回 (回填条数, 未能回填条数)。
    """
    import openpyxl
    from pathlib import Path
    filled = missed = 0
    files = conn.execute(
        "SELECT id, path FROM source_files WHERE project_code=?", (project_code,)).fetchall()
    for f in files:
        path = Path(f["path"])
        if not path.is_file():
            log.warning("回填跳过（源文件缺失）：%s", path)
            continue
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheet_proj = {}
        for ws in wb.worksheets:
            rows = list(ws.iter_rows(values_only=True))
            header = rows[0] if rows else ()
            pcol = next((j for j, c in enumerate(header)
                         if c and str(c).strip().lower() == "project"), None)
            if pcol is None:
                continue
            proj = {}
            for rn, r in enumerate(rows[1:], start=2):
                v = r[pcol] if pcol < len(r) else None
                if v is not None and str(v).strip():
                    proj[rn] = str(v).strip()
            if proj:
                sheet_proj[ws.title] = proj
        wb.close()
        with conn:
            for it in conn.execute(
                    """SELECT id, source_location FROM quote_items
                       WHERE source_file_id=? AND (item_project IS NULL OR item_project='')""",
                    (f["id"],)):
                loc = str(it["source_location"] or "").strip()
                # 兼容四种写法：Sheet X!R2 / X!R2 / Sheet X!Row 2 / Sheet X!第2行
                m = re.match(r"(?:Sheet\s+)?(.+)!(?:R(?:ow)?\s*(\d+)|第(\d+)行)$", loc)
                rn = int((m.group(2) or m.group(3))) if m else None
                proj = sheet_proj.get(m.group(1), {}).get(rn) if m and rn else None
                if proj:
                    conn.execute("UPDATE quote_items SET item_project=? WHERE id=?",
                                 (proj, it["id"]))
                    filled += 1
                else:
                    missed += 1
    log.info("item_project 回填完成（%s）：成功 %d，未命中 %d", project_code, filled, missed)
    return filled, missed

def delete_extra_chunks(conn, path: str, keep_total: int) -> int:
    """删除同路径下 chunk_index >= keep_total 的分片行（分片数变少/切回单文件后清理旧行），
    条目与向量随外键级联删除。不在函数内 commit：调用方包在同一事务中。"""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM source_files WHERE path=? AND chunk_index>=?",
        (path, keep_total))]
    conn.executemany("DELETE FROM source_files WHERE id=?", [(i,) for i in ids])
    return len(ids)

def count_items(conn, source_file_id=None) -> int:
    if source_file_id is None:
        return conn.execute("SELECT COUNT(*) FROM quote_items").fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM quote_items WHERE source_file_id=?",
                        (source_file_id,)).fetchone()[0]

def search_items(conn, categories=None, suppliers=None, projects=None,
                 price_status=None, keyword=None, limit=500):
    q = QUOTE_ITEMS_SQL + " WHERE 1=1"
    args = []
    category_expr = fds.category_sql("product_name", "category")
    for col, vals in ((f"LOWER({category_expr})", categories), ("LOWER(supplier)", suppliers)):
        if vals:
            q += f" AND {col} IN ({','.join('?' * len(vals))})"
            args += [str(v).lower() for v in vals]
    if projects:
        # 条目级真实项目优先，folder 级 project_code 兜底：两者任一命中即可
        vals = [str(v).lower() for v in projects]
        q += (f" AND (LOWER(COALESCE(item_project,'')) IN ({','.join('?' * len(vals))})"
              f" OR LOWER(project_code) IN ({','.join('?' * len(vals))}))")
        args += vals + vals
    if price_status:
        q += " AND price_status=?"
        args.append(price_status)
    if keyword:
        q += " AND (product_name LIKE ? OR spec LIKE ? OR brand LIKE ?)"
        args += [f"%{keyword}%"] * 3
    q += " ORDER BY quote_date DESC, id ASC LIMIT ?"
    args.append(limit)
    return conn.execute(q, args).fetchall()
