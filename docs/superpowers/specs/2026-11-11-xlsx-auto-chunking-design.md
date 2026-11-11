# 大 Excel 自动分片入库 · 设计文档

日期：2026-11-11
状态：已评审通过（方案 A）

## 1. 背景与问题

建库管道（`quotes/app/ingestion`）当前按"一个文件 = 一次 LLM 调用"处理，对大文件有两处硬限制：

- `xlsx_parser.py`：每 sheet 只读前 400 行 × 40 列，超限**静默丢弃**（数据丢失，无任何提示）
- `pipeline.py`：单文件 payload 上限 60,000 字符，超限截断并标 TRUNCATED

因此几万行的 Excel（如 Control Material 物料台账 29,420 行 × 106 列）只能靠人工在外部拆成几百个分片文件再放入 `raw_data/`：
Control Material 已手工拆 211 片（仅 4 片入库），BA汇总 手工拆 12 片。

已验证的经验值（必须沿用）：

- LLM 单次调用超时 360s（`llm_client.py` REQUEST_TIMEOUT），约 30k 字符 payload 实测需 150~195s
- 单分片 payload ≤ 30,000 字符（约 140~156 行）可稳定在 360s 内完成
- **行数是更紧的约束**：BA 数据每行配置描述长、LLM 输出 JSON 大，>260 行/片就会撞 360s 超时

## 2. 目标

- 大 xlsx 由管道**内存中自动分片**、逐片调 LLM 入库，不再需要人工拆片
- 小文件（邮件/图片/PDF/小表格）行为完全不变
- 分片级断点续跑（211 片跑到第 200 片失败，重跑只处理剩余片）
- 提供 `--prune` 清理磁盘上已删除的源文件在库内的残留数据
- 顺带修复"超 400 行静默丢失"缺陷：xlsx 从此没有任何静默截断

非目标：PDF/图片等视觉路径不做分片；不做分片文件落盘；不迁移 PDF 大文件。

## 3. 总体方案（已选定方案 A）

每个分片 = `source_files` 表里一行（`path` + `chunk_index`）。分片行复用全部现有入库/删除/溯源机制：

- 小文件仍只有 1 行（chunk_index=0），现有行为零变化
- 每片独立事务入库（upsert 分片行 → 删旧条目 → 插新条目），单片失败不拖垮其他片
- `quote_items.source_file_id` 天然挂到具体片上，溯源 JOIN、`delete_items_for_file` 零改动

被否决的备选：B（文件一行 + chunk_progress 进度表 + quote_items.chunk_no，写库路径分散两表）；
C（文件级成败、零 schema 改动，但 211 片 × 360s 失败即全部重来，与幂等续传矛盾）。

## 4. 分片判定与算法（新增 `app/ingestion/chunker.py`）

判定（仅 `.xlsx`；其余类型恒为 1 个工作单元）：

1. 全量读取所有 sheet（行数不限，列仍限 40 列，空 sheet 丢弃——现状）
2. 总字符数 ≤ 60,000 **且** 每 sheet 行数 ≤ 400 → 现有单次调用路径（chunk_index=0）
3. 否则 → 分片

分片规则：

- 按 sheet 顺序逐 sheet 切，不同 sheet 不混片（sheet 边界即片边界）
- 双预算：每片 **≤ `xlsx_chunk_rows`(默认220) 行 且 ≤ `xlsx_chunk_chars`(默认30,000) 字符**
- 加入下一行会超出任一预算即封片；某单行自身超长时强制至少收 1 行（防死循环）
- 每片开头重复该 sheet 的首个非空行（表头），并标注源行号范围
- 片 payload 格式：

  ```
  ## Sheet 台账（第3/211片，对应源文件第441-660行）
  Brand | Product | Price | ...
  <第441行数据>
  ...
  ```

- LLM 的 `source_location` 写真实行号（抽取提示词已要求 `Sheet名!R行号`），溯源不受影响

接口：`chunk_xlsx_sheets(sheets: list[SheetData], max_rows: int, max_chars: int) -> list[str]`，
返回片 payload 文本列表；输入 sheets 来自 `xlsx_parser.parse_xlsx`（分片模式下不限行数）。

## 5. 数据库（`app/db.py`）

- `source_files` 新定义：增加 `chunk_index INTEGER NOT NULL DEFAULT 0` 与
  `chunk_total INTEGER NOT NULL DEFAULT 1`（每行冗余记该文件总片数，续跑免重解析），
  唯一约束由 `UNIQUE(path)` 改为 `UNIQUE(path, chunk_index)`
- 迁移：`connect()` 时检测旧 schema（无 chunk_index 列）→ 建新表 → 拷贝旧数据（chunk_index=0、
  chunk_total=1）→ drop → rename，单事务、幂等（迁移期间临时关闭外键，
  防 DROP 触发对 quote_items 的隐式级联清空）
- `upsert_source_file`：INSERT/ON CONFLICT 增加 chunk_index/chunk_total，冲突键 `(path, chunk_index)`；
  旧调用方未传 chunk 字段时以 0/1 兜底
- `existing_file(path)` → `chunks_for_file(path, content_hash)`：返回该哈希下已入库的分片行集合，
  片号集合 ⊇ {0..chunk_total-1} 即文件完成（续跑判定）
- 新增 `delete_extra_chunks(path, keep_total)`：分片数变少（或切回单文件）后清理超额分片行
  （外键级联删条目/向量）
- 查询层（retriever/embeddings/溯源/导出 JOIN）零改动

## 6. 管道编排（`app/ingestion/pipeline.py`）

- `build_payload` → `build_work_units(rec, ...) -> list[WorkUnit]`：
  WorkUnit = (payload_text, images, chunk_index, n_chunks)。
  xlsx 大文件返回 N 个单元；msg/pdf/图片/小 xlsx 恒为 1 个单元（chunk_index=0）
- 待处理列表从"文件"变为"（文件，片）"；日志与 review.csv 中片标识为 `文件名（第k/n片）`
- todo 装配（主线程）：xlsx 全量解析并构建分片单元（分片续跑需知片数，解析轻量）；
  pdf/图片单元在线程内构建（渲染页图耗时，保持并行）
- 续跑判定：`chunks_for_file` 已有片齐全 → 整文件跳过；部分缺失（上次中途失败）→ 只补缺的片
- 每单元独立流程：LLM 抽取（现有 3 次重试不变）→ 单元独立事务入库
  （upsert 分片行 → 删旧条目 → 插新条目 → delete_extra_chunks 清理超额分片）
- 邮件关联（附件名 → 邮件元数据）对每片同样生效；supplier_name 归一与回填按片进行（现状逻辑不变）
- xlsx 不再产生 TRUNCATED；非 xlsx 超 payload_max 仍截断并标 TRUNCATED（现状保留）
- workers 并行不变（片即工作单元，线程内无共享状态，DB 写在主线程结果循环）
- 进度日志：分片文件输出 `已完成 k/n 片`（主线程按完成数累计）
- `/api/files`（`web/server.py`）改为 `GROUP BY sf.path` 聚合：条目数 SUM，
  email 元数据任取（MIN），界面上一个文件仍是一行

## 7. `--prune` 存量清理

`python -m app.ingestion.pipeline --prune`（处理前执行）：

- 删除 DB 中属于**当前 data_root 之下**、但本次扫描不存在的源文件路径
  （级联删除条目与向量，靠外键 ON DELETE CASCADE）
- 逐条记日志，输出汇总计数，并写入 review.csv（类型 PRUNE）留痕
- data_root 之外的路径（如历史 D:\ 迁移残留）不删除，只统计报告数量

## 8. 配置与 CLI

- `config.json` 新增（有默认值，可省略）：`"xlsx_chunk_rows": 220`、`"xlsx_chunk_chars": 30000`
- CLI 新增：`--xlsx-chunk-rows`、`--xlsx-chunk-chars`（覆盖 config）
- 语义变化：`--xlsx-max-rows`（默认 400）从"截断上限"变为"单文件模式的行数判定上限"，不再截断

## 9. 错误处理

- 损坏 xlsx（BadZipFile 等）：现状不变，向上传播按文件失败记 review.csv
- 单片 LLM 重试 3 次仍失败：该片记 review.csv ERROR（含片号），其余片继续；下次重跑自动续传
- 单行超长：强制单片至少 1 行
- 空 sheet：丢弃（现状）

## 10. 测试

- `tests/test_chunker.py`（新）：预算恰好整除、单行超长、空 sheet、多 sheet 不混片、
  表头重复、片内源行号正确、总片数与行数守恒
- `tests/test_db.py`：旧 schema 自动迁移（数据保留、chunk_index=0/chunk_total=1）、
  分片行 upsert 冲突、chunks_for_file 按哈希过滤、delete_extra_chunks 级联删条目
- `tests/test_pipeline.py`：假 LLM 客户端跑分片文件 → 条目归属正确片、
  单片失败不拖垮整文件且可续传、重跑跳过已完成片、--prune 删失路径/保留存活路径/不动 root 外路径
- `tests/test_server.py`：/api/files 聚合后条目数与文件数正确

## 11. 上线操作流程（改完后）

1. 删除 `raw_data/Control Material` 下 211 个分片文件，放入原始 `Copy of Book1.xlsx`
2. 删除 `raw_data/BA汇总` 下 12 个分片文件，放入原始 `BA汇总_20261009.xlsx`
3. 跑 `python -m app.ingestion.pipeline --prune`：
   清掉旧分片库内残留 → 原始大文件自动分片入库（幂等，中断重跑续传）
4. 页面「数据管理」刷新核对文件与条目数

## 12. 风险与备注

- 500 行以内的小文件若超出 400 行判定线会从 1 次调用变 2~3 次调用（安全换来的少量额外调用，可接受；
  预算可经 config 调大）
- 分片数极大时（211 片）全量入库耗时长（每片最长 360s），靠 workers 并行与断点续跑缓解
- BA 类数据行数预算是硬约束：调大 `xlsx_chunk_rows` 前须实测 LLM 输出时长
