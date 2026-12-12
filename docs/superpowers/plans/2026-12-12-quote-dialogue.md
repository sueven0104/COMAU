# QuoteIntel 品牌首页与流式对话 Implementation Plan

**目标**　落实[品牌标语版设计](../specs/2026-12-12-quote-intel-experience-design.md)。

**架构**　沿用 FastAPI、SQLite、原生前端与模型 SSE。动态读取知识库，保留清单匹配和数据管理。脱敏时仅展示安全记录摘要。

- [ ] 在 tests/test_server.py 覆盖汇总、筛选、分组、引用和预览，先验证失败。
- [ ] 在 query/chat.py、web/server.py 增加查询范围、分组依据和溯源数据。运行接口用例。
- [ ] 在 web/static 接入已确认布局、真实流式文字、完整表格行、追问和凭证侧栏。
- [ ] 用隔离浏览器测试交互，运行全量 pytest 并同步使用说明。
