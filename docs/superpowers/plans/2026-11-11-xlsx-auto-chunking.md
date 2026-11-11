# 大 Excel 自动分片入库 · 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建库管道对大 xlsx（几万行）在内存中自动分片、逐片调 LLM 入库，支持分片级断点续跑与 `--prune` 存量清理，小文件行为不变。

**Architecture:** 每个分片 = `source_files` 表一行（`path` + `chunk_index`，另有 `chunk_total` 记总片数）。分片行复用全部现有入库/删除/溯源机制；`quote_items.source_file_id` 挂到具体片。旧库在 `connect()` 时自动重建表迁移。

**Tech Stack:** Python 3.12 / SQLite / openpyxl / pytest。设计依据：`docs/superpowers/specs/2026-11-11-xlsx-auto-chunking-design.md`。

**约定：** 所有 pytest 命令在 `c:\workspace\COMAU\quotes` 目录下运行；git 命令在 `c:\workspace\COMAU` 下运行。

---

### Task 1: 分片器 `chunker.py`

**Files:**
- Create: `quotes/app/ingestion/chunker.py`
- Test: `quotes/tests/test_chunker.py`

- [ ] **Step 1: 写失败测试**

创建 `quotes/tests/test_chunker.py`：

```python
from app.ingestion.chunker import chunk_xlsx_sheets
from app.ingestion.xlsx_parser import SheetData

def _sheet(name, n_data):
    rows = [["c1", "c2"]] + [[f"v{i}a", f"v{i}b"] for i in range(n_data)]
    return SheetData(name=name, rows=rows)

def test_row_budget_and_header_repeat():
    chunks = chunk_xlsx_sheets([_sheet("S", 500)], max_rows=220, max_chars=30_000)
    assert len(chunks) == 3                       # 220 + 220 + 60
    for c in chunks:
        lines = c.splitlines()
        assert lines[1] == "c1 | c2"              # 每片重复表头（第0行是标题）
        assert len(lines) - 2 <= 220
    assert sum(len(c.splitlines()) - 2 for c in chunks) == 500   # 行数守恒

def test_char_budget():
    long_row = ["x" * 200, "y" * 200]             # 每行序列化约 403 字符
    rows = [["H1", "H2"]] + [long_row[:] for _ in range(200)]
    chunks = chunk_xlsx_sheets([SheetData("S", rows)], max_rows=10_000, max_chars=30_000)
    assert len(chunks) >= 2
    for c in chunks[:-1]:                         # 除末片外都应满预算（单行超长除外）
        assert len(c) <= 30_000
    assert sum(len(c.splitlines()) - 2 for c in chunks) == 200

def test_oversized_single_row_no_infinite_loop():
    chunks = chunk_xlsx_sheets(
        [SheetData("S", [["H"], ["z" * 50_000]])], max_rows=220, max_chars=30_000)
    assert len(chunks) == 1
    assert len(chunks[0]) > 30_000                # 单行超长强制收 1 行

def test_multi_sheet_not_mixed_and_numbering():
    chunks = chunk_xlsx_sheets([_sheet("A", 5), _sheet("B", 3)], max_rows=3, max_chars=30_000)
    assert len(chunks) == 3                       # A: 3+2，B: 3
    assert "Sheet A" in chunks[0] and "第1/3片" in chunks[0]
    assert "对应源文件第2-4行" in chunks[0]        # 数据行源行号（表头=第1行）
    assert "对应源文件第5-6行" in chunks[1]
    assert "Sheet B" in chunks[2] and "第3/3片" in chunks[2]

def test_header_only_sheet():
    chunks = chunk_xlsx_sheets([SheetData("S", [["H1", "H2"]])], max_rows=220, max_chars=30_000)
    assert len(chunks) == 1
    assert "H1 | H2" in chunks[0] and "第1/1片" in chunks[0]

def test_empty_sheet_skipped():
    assert chunk_xlsx_sheets([SheetData("空", [])], max_rows=220, max_chars=30_000) == []
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_chunker.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.ingestion.chunker'`

- [ ] **Step 3: 最小实现**

创建 `quotes/app/ingestion/chunker.py`：

```python
"""大 xlsx 分片：按行数+字符数双预算把全量表格切成多个 LLM payload 片。

经验值（见 specs/2026-11-11-xlsx-auto-chunking-design.md）：
- 单片 payload ≤ 30,000 字符可稳定在 LLM 360s 超时内完成
- 行数是更紧的约束（LLM 输出 JSON 随行数增长），故双预算缺一不可
"""
from .xlsx_parser import SheetData

_TITLE = "## Sheet {name}（第{k}/{n}片，对应源文件第{a}-{b}行）\n"

def chunk_xlsx_sheets(sheets: list[SheetData], max_rows: int, max_chars: int) -> list[str]:
    """按 sheet 顺序切分，不同 sheet 不混片（sheet 边界即片边界）。

    每片 ≤max_rows 数据行 且 ≤max_chars 字符（标题与表头计入预算）；
    单行自身超长时强制收 1 行，防死循环。每片重复该 sheet 首行（表头），
    标题标注数据行的源文件行号（1-based，表头占第 1 行）。
    """
    plans = []  # (name, header_line, body_lines, groups)：groups 为 body 下标分组
    for s in sheets:
        if not s.rows:  # 空 sheet 不产片（与 parse_xlsx 丢弃空 sheet 一致）
            continue
        lines = [" | ".join(r) for r in s.rows]
        header_line = lines[0] if lines else ""
        body = lines[1:] if lines else []
        # 标题长度按最大片号估算，保证预算判断不被标题长度击穿
        overhead = len(_TITLE.format(name=s.name, k=9999, n=9999, a=99999, b=99999)) \
            + len(header_line) + 2
        groups: list[list[int]] = []
        cur: list[int] = []
        cur_chars = 0
        for i, line in enumerate(body):
            w = len(line) + 1  # 含换行
            if cur and (len(cur) >= max_rows or cur_chars + w > max_chars - overhead):
                groups.append(cur)
                cur, cur_chars = [], 0
            cur.append(i)
            cur_chars += w
        groups.append(cur)  # 收尾组；body 为空 → 单表头片
        plans.append((s.name, header_line, body, groups))
    total = sum(len(p[3]) for p in plans)
    chunks: list[str] = []
    k = 0
    for name, header_line, body, groups in plans:
        for g in groups:
            k += 1
            a, b = (g[0] + 2, g[-1] + 2) if g else (1, 1)  # 源行号：表头占第 1 行
            title = _TITLE.format(name=name, k=k, n=total, a=a, b=b)
            rows_text = "".join(body[i] + "\n" for i in g)
            chunks.append(title + header_line + "\n" + rows_text)
    return chunks
```

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_chunker.py -q`
Expected: 6 passed

- [ ] **Step 5: 提交**

```bash
git add quotes/app/ingestion/chunker.py quotes/tests/test_chunker.py
git commit -m "feat: 新增xlsx分片器，按行数+字符数双预算切分payload片"
```

---

### Task 2: `xlsx_parser` 全量读取模式

**Files:**
- Modify: `quotes/app/ingestion/xlsx_parser.py:25-27`（签名与 docstring）
- Test: `quotes/tests/test_xlsx_parser.py`

- [ ] **Step 1: 写失败测试**

在 `quotes/tests/test_xlsx_parser.py` 末尾追加：

```python
def test_parse_reads_all_rows_by_default(tmp_path):
    wb = openpyxl.Workbook(); ws = wb.active
    for i in range(600):
        ws.append([f"a{i}"])
    f = tmp_path / "big.xlsx"; wb.save(f)
    sheets = parse_xlsx(f)                        # 默认不限行（分片模式全量读取）
    assert len(sheets[0].rows) == 600
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_xlsx_parser.py -q`
Expected: 新测试 FAIL（实际只读到 400 行），其余 3 个测试 PASS

- [ ] **Step 3: 实现**

修改 `quotes/app/ingestion/xlsx_parser.py` 的 `parse_xlsx`（第 25~27 行）：

```python
def parse_xlsx(path: Path, max_rows: int | None = None, max_cols: int = 40) -> list[SheetData]:
    """逐 sheet 读取为字符串二维表。max_rows=None 不限行（分片模式全量读取）；
    传入整数则超限行静默截断。max_cols 超限列静默截断；全空 sheet 丢弃。
    无法加载的损坏文件（BadZipFile 等）向上传播，由管道按文件捕获。"""
```

（函数体不变——`ws.iter_rows(max_row=max_rows, ...)` 传入 None 时 openpyxl 即为不限制。）

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_xlsx_parser.py tests/test_pipeline.py -q`
Expected: 全部 PASS（既有测试显式传 max_rows，不受默认值变化影响）

- [ ] **Step 5: 提交**

```bash
git add quotes/app/ingestion/xlsx_parser.py quotes/tests/test_xlsx_parser.py
git commit -m "feat: xlsx解析默认全量读取行，不再默认400行截断"
```

---

### Task 3: 数据库层 chunk 字段与迁移

**Files:**
- Modify: `quotes/app/db.py`（SCHEMA、connect、upsert_source_file、existing_file、新增 chunks_for_file/delete_extra_chunks）
- Test: `quotes/tests/test_db.py`

- [ ] **Step 1: 写失败测试**

在 `quotes/tests/test_db.py` 顶部补 `import sqlite3`，末尾追加：

```python
LEGACY_SCHEMA = """CREATE TABLE source_files(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, content_hash TEXT NOT NULL,
  file_type TEXT NOT NULL, project_code TEXT NOT NULL,
  email_subject TEXT, email_from TEXT, email_date TEXT, email_body TEXT,
  processed_at TEXT NOT NULL);"""

def test_migration_preserves_legacy_rows(tmp_path):
    p = tmp_path / "legacy.db"
    raw = sqlite3.connect(p)
    raw.executescript(LEGACY_SCHEMA)
    raw.execute("INSERT INTO source_files(path,content_hash,file_type,project_code,"
                "processed_at) VALUES('D:/x/a.xlsx','h1','.xlsx','BAIC','t')")
    raw.commit(); raw.close()
    conn = db.connect(str(p))                     # 旧库自动迁移
    cols = [r[1] for r in conn.execute("PRAGMA table_info(source_files)")]
    assert "chunk_index" in cols and "chunk_total" in cols
    row = conn.execute("SELECT path, chunk_index, chunk_total, content_hash "
                       "FROM source_files").fetchone()
    assert (row["path"], row["chunk_index"], row["chunk_total"]) == ("D:/x/a.xlsx", 0, 1)
    assert row["content_hash"] == "h1"

def test_upsert_chunk_rows_and_conflict():
    conn = _conn()
    def rec(idx, total):
        return {"path": "D:/x/big.xlsx", "chunk_index": idx, "chunk_total": total,
                "content_hash": "h1", "file_type": ".xlsx", "project_code": "CM",
                "email_subject": None, "email_from": None, "email_date": None,
                "email_body": None, "processed_at": db.now()}
    id0 = db.upsert_source_file(conn, rec(0, 3))
    id1 = db.upsert_source_file(conn, rec(1, 3))
    assert id0 != id1                             # 同路径不同片 → 不同行
    assert db.upsert_source_file(conn, rec(0, 3)) == id0   # 同片冲突 → 覆盖同行
    rows = db.chunks_for_file(conn, "D:/x/big.xlsx", "h1")
    assert {r["chunk_index"] for r in rows} == {0, 1}
    assert all(r["chunk_total"] == 3 for r in rows)

def test_chunks_for_file_filters_by_hash():
    conn = _conn()
    base = {"path": "D:/x/f.xlsx", "file_type": ".xlsx", "project_code": "P",
            "email_subject": None, "email_from": None, "email_date": None,
            "email_body": None, "processed_at": db.now()}
    db.upsert_source_file(conn, {**base, "chunk_index": 0, "chunk_total": 1,
                                 "content_hash": "old"})
    db.upsert_source_file(conn, {**base, "chunk_index": 0, "chunk_total": 2,
                                 "content_hash": "new"})
    rows = db.chunks_for_file(conn, "D:/x/f.xlsx", "new")
    assert len(rows) == 1 and rows[0]["chunk_total"] == 2

def test_delete_extra_chunks_cascades_items():
    conn = _conn()
    base = {"path": "D:/x/g.xlsx", "content_hash": "h", "file_type": ".xlsx",
            "project_code": "P", "email_subject": None, "email_from": None,
            "email_date": None, "email_body": None, "processed_at": db.now()}
    ids = [db.upsert_source_file(conn, {**base, "chunk_index": i, "chunk_total": 4})
           for i in range(4)]
    db.insert_quote_items(conn, ids[2], "P", [ITEM])
    with conn:
        n = db.delete_extra_chunks(conn, "D:/x/g.xlsx", keep_total=2)
    assert n == 2                                 # 删掉 chunk 2、3
    left = {r["chunk_index"] for r in conn.execute(
        "SELECT chunk_index FROM source_files WHERE path='D:/x/g.xlsx'")}
    assert left == {0, 1}
    assert db.count_items(conn) == 0              # 条目随分片行级联删除
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_db.py -q`
Expected: 新增 4 个测试 FAIL（无 chunk_index 列 / 无 chunks_for_file / 无 delete_extra_chunks）

- [ ] **Step 3: 实现**

`quotes/app/db.py` 改动（完整代码）：

① SCHEMA 中 `source_files` 定义替换为：

```sql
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
```

② `connect()` 在 `conn.executescript(SCHEMA)` 之后追加一行：

```python
    _migrate_source_files(conn)
```

③ 模块级新增迁移函数（放在 `connect` 之前）：

```python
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
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
```

④ `upsert_source_file` 整体替换为（兼容未传 chunk 字段的旧调用方）：

```python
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
             file_type=excluded.file_type, email_subject=excluded.email_subject,
             email_from=excluded.email_from, email_date=excluded.email_date,
             email_body=excluded.email_body, processed_at=excluded.processed_at
           RETURNING id""", rec)
    row = cur.fetchone()  # RETURNING 需先取回结果；commit 由调用方（事务边界）负责
    return row[0]
```

⑤ `existing_file` 替换为：

```python
def chunks_for_file(conn, path: str, content_hash: str) -> list:
    """该路径在指定内容哈希下已入库的分片行（续跑依据：片齐全即文件完成）。"""
    return conn.execute(
        "SELECT id, chunk_index, chunk_total FROM source_files "
        "WHERE path=? AND content_hash=?", (path, content_hash)).fetchall()
```

⑥ `delete_items_for_file` 之后新增：

```python
def delete_extra_chunks(conn, path: str, keep_total: int) -> int:
    """删除同路径下 chunk_index >= keep_total 的分片行（分片数变少/切回单文件后清理旧行），
    条目与向量随外键级联删除。不在函数内 commit：调用方包在同一事务中。"""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM source_files WHERE path=? AND chunk_index>=?",
        (path, keep_total))]
    conn.executemany("DELETE FROM source_files WHERE id=?", [(i,) for i in ids])
    return len(ids)
```

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_db.py tests/test_server.py -q`
Expected: 全部 PASS（server 的 `_seed` 直接 SQL 插入，未用 chunk 字段，默认值 0/1 兜底）

- [ ] **Step 5: 提交**

```bash
git add quotes/app/db.py quotes/tests/test_db.py
git commit -m "feat: source_files增加chunk_index/chunk_total，旧库自动迁移，支持分片级续跑"
```

---

### Task 4: 管道工作单元模型与配置/CLI

**Files:**
- Modify: `quotes/app/ingestion/pipeline.py`（新增 WorkUnit/build_work_units；main 增 CLI；run_ingestion 增参数。循环重构在 Task 5）
- Modify: `quotes/app/config.py:11-18`（DEFAULTS）
- Modify: `quotes/config.json`
- Test: `quotes/tests/test_pipeline.py`

- [ ] **Step 1: 写失败测试**

在 `quotes/tests/test_pipeline.py` 顶部 import 区追加：

```python
from app.ingestion.pipeline import build_work_units
```

文件末尾追加：

```python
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
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_pipeline.py -q`
Expected: 新增 3 个测试 FAIL（ImportError: cannot import name 'build_work_units'）

- [ ] **Step 3: 实现 pipeline 的单元模型**

`quotes/app/ingestion/pipeline.py`：

① import 区追加：

```python
from dataclasses import dataclass

from . import chunker
```

② `build_payload` 函数之前新增：

```python
@dataclass
class WorkUnit:
    """一个 LLM 抽取工作单元：小文件=整个文件（chunk_index=0），
    大 xlsx=一个分片。n_chunks 为该文件总单元数。"""
    payload: str
    images: list | None
    chunk_index: int
    n_chunks: int

def build_work_units(rec, tmpdir, payload_max_chars, xlsx_max_rows,
                     chunk_rows, chunk_chars) -> list[WorkUnit]:
    """按类型构造工作单元列表。xlsx 全量读取：不超限走单单元（与旧行为一致），
    超限（payload>payload_max_chars 或任一 sheet 行数>xlsx_max_rows）走内存分片。"""
    if rec.file_type == ".xlsx":
        sheets = xlsx_parser.parse_xlsx(rec.path)          # 全量读取，不再静默截断
        text = "\n\n".join(
            f"## Sheet {s.name}\n" + "\n".join(" | ".join(r) for r in s.rows)
            for s in sheets)
        if len(text) <= payload_max_chars and all(
                len(s.rows) <= xlsx_max_rows for s in sheets):
            return [WorkUnit(text, None, 0, 1)]
        payloads = chunker.chunk_xlsx_sheets(sheets, chunk_rows, chunk_chars)
        return [WorkUnit(p, None, i, len(payloads)) for i, p in enumerate(payloads)]
    if rec.file_type == ".pdf":
        pdf = pdf_parser.parse_pdf(rec.path)
        if not pdf.needs_vision:
            payload = "\n\n".join(f"## 第{i+1}页\n{t}" for i, t in enumerate(pdf.pages))
            return [WorkUnit(payload, None, 0, 1)]
        imgs = pdf_parser.render_pages_to_png(rec.path, Path(tmpdir) / "pdf_pages")
        return [WorkUnit("这是一份报价单 PDF，请从图片中完整抽取报价明细。", imgs, 0, 1)]
    if rec.file_type in (".png", ".jpg", ".jpeg"):
        return [WorkUnit("这是一张报价/价格截图，请抽取其中全部价格信息。", [rec.path], 0, 1)]
    raise ValueError(f"unsupported {rec.file_type}")
```

③ `run_ingestion` 签名替换为（新增 4 个参数；函数体暂不动，Task 5 重构）：

```python
def run_ingestion(root, conn, client, report_path, threshold=0.7, workers=1,
                  payload_max_chars=PAYLOAD_MAX_CHARS, xlsx_max_rows=400,
                  xlsx_chunk_rows=220, xlsx_chunk_chars=30_000, prune=False):
```

④ `main()` 在 `ap.add_argument("--xlsx-max-rows", ...)` 之后追加：

```python
    ap.add_argument("--prune", action="store_true",
                    help="清理库中磁盘已不存在的源文件（含其条目与向量）")
    ap.add_argument("--xlsx-chunk-rows", type=int, default=None,
                    help="xlsx 分片行数预算（默认 220）")
    ap.add_argument("--xlsx-chunk-chars", type=int, default=None,
                    help="xlsx 分片字符预算（默认 30000）")
```

并把 `main()` 末尾的 `run_ingestion(...)` 调用替换为：

```python
    run_ingestion(root, conn, client, report,
                  threshold=cfg["confidence_threshold"],
                  workers=args.workers or cfg.get("workers", 1),
                  payload_max_chars=args.payload_max or PAYLOAD_MAX_CHARS,
                  xlsx_max_rows=args.xlsx_max_rows or 400,
                  xlsx_chunk_rows=args.xlsx_chunk_rows or cfg.get("xlsx_chunk_rows", 220),
                  xlsx_chunk_chars=args.xlsx_chunk_chars or cfg.get("xlsx_chunk_chars", 30_000),
                  prune=args.prune)
```

- [ ] **Step 4: 实现 config 默认值**

`quotes/app/config.py` 的 `DEFAULTS` 追加两行：

```python
    "xlsx_chunk_rows": 220,
    "xlsx_chunk_chars": 30_000,
```

`quotes/config.json` 追加（注意 JSON 逗号）：

```json
  "xlsx_chunk_rows": 220,
  "xlsx_chunk_chars": 30000
```

- [ ] **Step 5: 运行确认通过**

Run: `python -m pytest tests/test_pipeline.py tests/test_config.py -q`
Expected: 全部 PASS（旧 build_payload 仍在但已无人调用，Task 5 删除）

- [ ] **Step 6: 提交**

```bash
git add quotes/app/ingestion/pipeline.py quotes/app/config.py quotes/config.json quotes/tests/test_pipeline.py
git commit -m "feat: 管道新增WorkUnit工作单元模型与分片配置/CLI参数"
```

---

### Task 5: 管道循环重构——分片 todo、续跑、失败隔离

**Files:**
- Modify: `quotes/app/ingestion/pipeline.py`（`_extract_one`、todo 装配、结果写库循环；删除旧 `build_payload`）
- Test: `quotes/tests/test_pipeline.py`

- [ ] **Step 1: 写失败测试**

`quotes/tests/test_pipeline.py` 顶部 import 区追加：

```python
from app.ingestion.llm_client import LLMError
```

文件末尾追加：

```python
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
    fake2.chat_json = lambda *a, k: calls.append(1) or orig(*a, **k)
    pipeline.run_ingestion(tmp_path, conn, fake2, tmp_path / "review2.csv")
    assert not calls and db.count_items(conn) == 3
    assert report.exists()

def test_pipeline_chunk_failure_isolation_and_resume(tmp_path):
    d = _make_big_data(tmp_path, n_rows=500)
    conn = db.connect(":memory:")
    fake = FakeLLMClient(chat_responses=[_reply(1), LLMError("boom"), _reply(3)])
    pipeline.run_ingestion(tmp_path, conn, fake, tmp_path / "review.csv")
    assert db.count_items(conn) == 2              # 失败片不拖垮其余片
    text = (tmp_path / "review.csv").read_text(encoding="utf-8-sig")
    assert "ERROR" in text and "第2/3片" in text
    # 续跑：只补失败的第 2 片
    fake2 = FakeLLMClient(chat_responses=[_reply(2)])
    calls = []
    orig = fake2.chat_json
    fake2.chat_json = lambda *a, k: calls.append(1) or orig(*a, **k)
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
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_pipeline.py -q`
Expected: 新增 3 个测试 FAIL（大文件仍走单单元 + 400 行截断 / 无分片行）；既有测试 PASS

- [ ] **Step 3: 重构 `run_ingestion` 循环**

`quotes/app/ingestion/pipeline.py` 全部改动如下：

① 删除整个旧 `build_payload` 函数（Task 4 已被 `build_work_units` 取代）。

② `run_ingestion` 开头日志行替换为：

```python
    log.info("建库开始：root=%s workers=%d 阈值=%.2f payload上限=%d xlsx行判定=%d "
             "分片预算=%d行/%d字符", root, workers, threshold, payload_max_chars,
             xlsx_max_rows, xlsx_chunk_rows, xlsx_chunk_chars)
```

③ `_extract_one` 整体替换为（签名新增 `unit` 参数；`_run_all` 中的 yield/submit 调用相应改为 `_extract_one(rec, unit, i)`）：

```python
    def _extract_one(rec, unit, work_idx):
        """工作线程：解析+抽取（无 DB 访问、无共享可变状态），返回结果 dict。
        unit=None 表示非 xlsx（pdf 需渲染页图），在线程内构建单元。"""
        name = Path(rec.path).name
        t0 = time.perf_counter()
        try:
            if unit is None:
                unit = build_work_units(
                    rec, Path(tmpdir) / f"file_{work_idx}", payload_max_chars,
                    xlsx_max_rows, xlsx_chunk_rows, xlsx_chunk_chars)[0]
            label = name if unit.n_chunks == 1 else \
                f"{name}（第{unit.chunk_index + 1}/{unit.n_chunks}片）"
            log.info("[%d] 开始处理 %s（%s）", work_idx, label, rec.file_type)
            if rec.file_type == ".msg":
                em = meta_map.get(rec.path) or msg_parser.parse_msg(
                    rec.path, Path(tmpdir) / "emails" / Path(rec.path).stem)
                payload = (f"邮件主题:{em.subject}\n发件人:{em.sender}\n"
                           f"日期:{em.date}\n正文:\n{em.body}")
                images = None
                email_meta = em
            else:
                payload, images = unit.payload, unit.images
                email_meta = att_map.get(Path(rec.path).name.lower())
            truncated = len(payload) > payload_max_chars
            if truncated:
                payload = payload[:payload_max_chars]
            out = extract_from_payload(client, label, payload,
                                       images=images,
                                       known_categories=known_categories,
                                       known_suppliers=known_suppliers)
            log.info("[%d] 完成 %s：抽取 %d 条，耗时 %.1fs%s",
                     work_idx, label, len(out["items"]), time.perf_counter() - t0,
                     "，关联邮件" if email_meta else "，未关联邮件")
            return {"rec": rec, "unit": unit, "label": label, "out": out,
                    "email_meta": email_meta, "truncated": truncated}
        except Exception as e:  # 断点续跑：单单元失败记录后继续，不中断整体
            log.error("[%d] 处理失败 %s（耗时 %.1fs）：%s",
                      work_idx, name, time.perf_counter() - t0, e)
            return {"rec": rec, "unit": unit, "label": name, "error": str(e)}
```

④ todo 装配段（`todo = []` 起至 `log.info("待处理 ...")`）整体替换为：

```python
        todo = []  # (rec, unit, 序号)：unit=None 表示非 xlsx 线程内构建
        n_unchanged = 0

        def _enqueue(rec):
            """把一个待处理文件拆成工作单元入队。xlsx 在主线程构建（分片续跑需知片数）；
            pdf/图片单元在线程内构建（渲染页图耗时，保持并行）。"""
            if rec.file_type == ".xlsx":
                units = build_work_units(rec, Path(tmpdir) / "file_pre",
                                         payload_max_chars, xlsx_max_rows,
                                         xlsx_chunk_rows, xlsx_chunk_chars)
                for u in units:
                    todo.append((rec, u, len(todo) + 1))
            else:
                todo.append((rec, None, len(todo) + 1))

        for rec in records:
            done = db.chunks_for_file(conn, rec.path, rec.content_hash)
            if done:
                n_total = done[0]["chunk_total"]
                have = {r["chunk_index"] for r in done}
                if have >= set(range(n_total)):
                    n_unchanged += 1  # 幂等：该哈希下所有片已完成
                    log.debug("内容未变化，跳过 %s", rec.path)
                    continue
                if rec.file_type == ".xlsx":  # 同版本部分片缺失 → 只补缺的片
                    units = build_work_units(rec, Path(tmpdir) / "file_pre",
                                             payload_max_chars, xlsx_max_rows,
                                             xlsx_chunk_rows, xlsx_chunk_chars)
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
            _enqueue(rec)
        log.info("待处理 %d 个工作单元（未变化跳过 %d 个文件，不支持格式 %d 个）",
                 len(todo), n_unchanged,
                 sum(1 for r in review_rows if r[1] == "SKIP" and r[2].startswith("v1")))
```

⑤ 结果写库循环替换为：

```python
        done_by_path: dict[str, int] = {}
        for res in _run_all():
            rec = res["rec"]
            unit = res["unit"]
            label = res["label"]
            if "error" in res:
                failures.append((rec.path, res["error"]))
                review_rows.append([rec.path, "ERROR", f"{label}：{res['error'][:200]}"])
                continue
            if res["truncated"]:
                review_rows.append([rec.path, "TRUNCATED",
                                    f"内容超 {payload_max_chars} 字符已截断，可能遗漏后半部分条目"])
                log.warning("内容超限已截断，可能遗漏条目：%s", rec.path)
            out = res["out"]
            email_meta = res["email_meta"]
            items = out["items"]
            supplier_name = normalize_supplier(out["supplier_name"], known_suppliers) \
                if out["supplier_name"] else None
            email_terms = out["email_terms"] or (
                email_meta.body[:200] if email_meta else None)
            for it in items:
                if supplier_name and not it.get("supplier"):
                    it["supplier"] = supplier_name
                if email_terms and not it.get("terms"):
                    it["terms"] = email_terms
                it["confidence"] = 0.9 if not it.get("needs_review") else 0.5
                if it.get("confidence", 1) < threshold:
                    it["needs_review"] = True
            # upsert→delete→insert→清理超额分片 单事务：中途失败整体回滚
            with conn:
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
                db.delete_extra_chunks(conn, rec.path, unit.n_chunks)
                if supplier_name:
                    conn.execute("INSERT OR IGNORE INTO suppliers(name) VALUES(?)",
                                 (supplier_name,))
            log.debug("入库 %s：文件 id=%d，条目 %d 条，供应商=%s",
                      label, sf_id, len(items), supplier_name)
            if unit.n_chunks > 1:
                done_by_path[rec.path] = done_by_path.get(rec.path, 0) + 1
                log.info("%s 进度 %d/%d 片",
                         Path(rec.path).name, done_by_path[rec.path], unit.n_chunks)
            if email_meta is None:  # 非 .msg 未关联到邮件，降级需可见
                review_rows.append([rec.path, "LINK", "未关联到任何邮件，条款缺失请人工核对"])
                log.info("未关联到任何邮件，条款缺失需人工核对：%s", rec.path)
            n_review_file = 0
            for it in items:
                if it.get("needs_review"):
                    reason = ("置信度低于阈值"
                              if it.get("confidence", 1) < threshold else "需复核")
                    review_rows.append([rec.path, it.get("source_location", ""),
                                        f"{it.get('product_name','')} "
                                        f"{it.get('unit_price','')} {reason}"])
                    n_review_file += 1
            if n_review_file:
                log.debug("%s 有 %d 条需复核", label, n_review_file)
            n_items += len(items)
```

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_pipeline.py -q`
Expected: 全部 PASS（含既有 `test_pipeline_ingests_and_is_idempotent`——小文件走单单元，续跑判定兼容）

- [ ] **Step 5: 提交**

```bash
git add quotes/app/ingestion/pipeline.py quotes/tests/test_pipeline.py
git commit -m "feat: 管道按工作单元分片处理大xlsx，支持片级断点续跑与失败隔离"
```

---

### Task 6: `--prune` 存量清理

**Files:**
- Modify: `quotes/app/ingestion/pipeline.py`（新增 prune_missing_files；run_ingestion 调用）
- Test: `quotes/tests/test_pipeline.py`

- [ ] **Step 1: 写失败测试**

`quotes/tests/test_pipeline.py` 末尾追加：

```python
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
        db.upsert_source_file(conn, {**base, "path": sf["path"] + ".gone",
                                     "content_hash": "h", "chunk_index": 0,
                                     "chunk_total": 1})
    review_rows = []
    pipeline.prune_missing_files(conn, tmp_path, review_rows)
    paths = {r["path"] for r in conn.execute("SELECT path FROM source_files")}
    assert db.count_items(conn) == 1              # 存活文件条目保留
    assert not any(p.endswith(".gone") for p in paths)      # 失存路径已删
    assert "D:/elsewhere/x.xlsx" in paths         # root 外路径不动
    assert any(r[1] == "PRUNE" for r in review_rows)
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_pipeline.py::test_prune_removes_missing_keeps_live_and_foreign -q`
Expected: FAIL（`module 'app.ingestion.pipeline' has no attribute 'prune_missing_files'`）

- [ ] **Step 3: 实现**

`quotes/app/ingestion/pipeline.py`：

① `build_email_map` 之前新增：

```python
def prune_missing_files(conn, root, review_rows):
    """清理库中属于 root 之下但磁盘已不存在的源文件（级联删条目/向量）。
    root 之外的路径（历史迁移残留等）不删除，仅计数报告。"""
    root_path = Path(root)
    n_pruned = n_foreign = 0
    for (p,) in conn.execute("SELECT DISTINCT path FROM source_files").fetchall():
        try:
            Path(p).relative_to(root_path)
        except ValueError:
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
```

② `run_ingestion` 中 `records, skipped = scanner.scan_directory(root)` 之后追加：

```python
    if prune:
        prune_missing_files(conn, root, review_rows)
```

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_pipeline.py -q`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add quotes/app/ingestion/pipeline.py quotes/tests/test_pipeline.py
git commit -m "feat: 管道新增--prune清理磁盘已删除源文件的库内残留"
```

---

### Task 7: `/api/files` 按路径聚合

**Files:**
- Modify: `quotes/app/web/server.py:136-140`（api_files 的 SQL）
- Test: `quotes/tests/test_server.py`

- [ ] **Step 1: 写失败测试**

`quotes/tests/test_server.py` 的 `test_files_and_review_endpoints` 替换为：

```python
def test_files_and_review_endpoints(monkeypatch, tmp_path):
    tc, conn = _client(monkeypatch, tmp_path)
    fid = _seed(conn)
    # 同一路径再造两个分片行 + 各 1 条目 → /api/files 应聚合成一行、条目数 3
    now = server.db.now()
    extra = []
    for idx in (1, 2):
        extra.append(conn.execute(
            """INSERT INTO source_files(path,chunk_index,chunk_total,content_hash,
               file_type,project_code,processed_at)
               VALUES('D:/a.xlsx',?,3,'h','.xlsx','BAIC',?) RETURNING id""",
            (idx, now)).fetchone()[0])
    for sf_id in (fid, *extra):
        conn.execute("""INSERT INTO quote_items(source_file_id,project_code,supplier,
            category,product_name,spec,brand,model,qty,unit,unit_price,currency,
            tax_included,price_status,quote_date,terms,source_location,confidence,
            needs_review,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sf_id, "BAIC", "盛允", "7-Axis", "机器人七轴", "11.5m", "盛允", None, 1,
             "套", 100.0, "CNY", 1, "成交价", "2026-09-01", None, "R2", 0.9, 0, now))
    conn.commit()
    r = tc.get("/api/files")
    assert r.status_code == 200
    files = r.json()["files"]
    assert len(files) == 1                        # 3 个分片行聚合为一行
    assert files[0]["item_count"] == 3
    assert tc.get("/api/review").status_code == 200
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/test_server.py::test_files_and_review_endpoints -q`
Expected: FAIL（当前 `GROUP BY sf.id` 返回 3 行）

- [ ] **Step 3: 实现**

`quotes/app/web/server.py` 的 `api_files` SQL 替换为：

```python
    rows = get_conn().execute(
        """SELECT sf.path, sf.project_code, sf.file_type,
                  MIN(sf.email_subject) AS email_subject,
                  MIN(sf.email_date) AS email_date,
                  COUNT(qi.id) AS item_count
           FROM source_files sf LEFT JOIN quote_items qi ON qi.source_file_id=sf.id
           GROUP BY sf.path ORDER BY sf.project_code, sf.path""").fetchall()
```

（其余函数体不变；`MIN` 任取一片的邮件元数据——同文件各片相同。）

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_server.py -q`
Expected: 全部 PASS

- [ ] **Step 5: 提交**

```bash
git add quotes/app/web/server.py quotes/tests/test_server.py
git commit -m "fix: /api/files按路径聚合分片行，界面仍一文件一行"
```

---

### Task 8: 文档更新与全量回归

**Files:**
- Modify: `quotes/README.md`、`系统逻辑说明.md`（若干处行号见下）
- Test: 全量回归

- [ ] **Step 1: 更新 README.md**

「常见问题」中 `ERROR` 行（约 123 行）之后追加一行：

```
- `PRUNE`：源文件已从磁盘删除，库内对应数据已一并清理（仅 `--prune` 运行时产生）
```

「配置速查」`config.json` 表格追加两行：

```
| `xlsx_chunk_rows` | 大 xlsx 分片行数预算（默认 220） |
| `xlsx_chunk_chars` | 大 xlsx 分片字符预算（默认 30000） |
```

「想加新项目的报价？」答案末尾追加一句：

```
大 Excel（几万行）无需拆分，直接放入即可，管道会自动分片入库；若删除过源文件，可用 `--prune` 同步清理库内残留。
```

- [ ] **Step 2: 更新 系统逻辑说明.md**

按行号修改（改前先 Read 核对上下文再 Edit）：

| 位置 | 改法 |
|---|---|
| ~47 行 `[7] 复核报告` | `SKIP / ERROR / TRUNCATED / LINK / 低置信度` → `SKIP / ERROR / TRUNCATED / LINK / PRUNE / 低置信度` |
| ~91 行 `.xlsx` payload 描述 | 改为：`全量读取后按 400 行/60k 字符判定：未超限单次调用；超限自动内存分片（默认每片 ≤220 行且 ≤30k 字符，表头重复、标注源行号），空 Sheet 丢弃` |
| ~180 行「内容被截断」 | 补充说明：`仅非 xlsx 类型会 TRUNCATED；xlsx 超限走自动分片，不再截断` |
| ~245 行 `TRUNCATED` 定义 | 同上补充 `（xlsx 不适用，已改自动分片）` |
| ~595 行 `PAYLOAD_MAX_CHARS` | 说明改为 `单文件喂模型字符上限；xlsx 超限自动分片，其余类型截断并报告` |
| ~596 行 `xlsx max_rows / max_cols` | 说明改为 `行上限现作为"单文件 vs 分片"判定线（不再截断）；分片行/字符预算 xlsx_chunk_rows=220 / xlsx_chunk_chars=30000（config.json 可调）` |

并在文档合适章节（如数据流步骤 [3] 附近）补一小节「大文件自动分片」：

```markdown
## 大文件自动分片（2026-11）

- 判定：仅 `.xlsx`；payload > 60,000 字符或任一 sheet > 400 行 → 分片，否则单次调用
- 分片在内存中进行，不产生落盘文件；每片 = source_files 一行（path + chunk_index，chunk_total 记总片数）
- 续跑：按 (path, content_hash, chunk_index) 逐片比对，已完成片跳过；单片失败只补该片
- `--prune`：删除库中 data_root 之下、磁盘已不存在的源文件及其条目；root 外路径不动
- 旧库首次连接自动迁移（数据映射为单文件行 chunk_index=0）
```

- [ ] **Step 3: 全量回归**

Run（cwd `quotes`）: `python -m pytest tests -q`
Expected: 全部 PASS，无失败无错误

- [ ] **Step 4: 真库迁移冒烟（不跑 LLM）**

Run（cwd `quotes`）:

```powershell
python -c "from app import db; c = db.connect('data/quotes.db'); print([r[1] for r in c.execute('PRAGMA table_info(source_files)')]); print(c.execute('SELECT COUNT(*) FROM source_files').fetchone()[0], 'rows'); print(c.execute('SELECT COUNT(*) FROM quote_items').fetchone()[0], 'items')"
```

Expected: 列含 `chunk_index, chunk_total`；source_files 与 quote_items 行数与迁移前一致（迁移前数值可先跑一次只含前两行 print 的命令留底）。

- [ ] **Step 5: 提交**

```bash
git add quotes/README.md 系统逻辑说明.md
git commit -m "docs: 大xlsx自动分片与--prune使用说明同步"
```

---

## 交付后的人工迁移（不在本计划内自动执行）

见 spec 第 11 节：删旧分片文件 → 放原始大文件 → `python -m app.ingestion.pipeline --prune`。
