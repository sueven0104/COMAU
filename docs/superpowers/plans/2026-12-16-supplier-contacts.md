# Supplier contacts Implementation Plan

**目标** 在现有聊天内查询并复制本地通讯录中的邮箱。
**架构** SQLite 按来源行保存快照，FastAPI 在模型调用前分流，原生 JS 渲染卡片。
**技术栈** openpyxl、SQLite、FastAPI、SSE、Clipboard API。

- [x] 在 quotes/tests/test_contacts.py 构造重复行、多地址、离职与禁用模型场景。运行 python -m pytest tests/test_contacts.py 验证缺失功能。
- [x] quotes/app/db.py 建表，quotes/app/contacts.py 按字段读取 DB，预览差异，事务替换。重复导入保持行数。
- [x] quotes/app/web/server.py 两个接口共享本地分流。验证脱敏输出没有邮箱，流式和普通结果相同。
- [x] quotes/app/web/static/chat.js 和 chat.css 增加公司卡片和单个、公司复制。node --check app/web/static/chat.js 校验语法。
- [x] 运行 python -m pytest，预览后导入主表。复核 1253 行与滚床 4 家 6 行。在 README.md 记录更新方法。
