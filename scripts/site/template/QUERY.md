# QuoteIntel 路演站点

本站由 COMAU 主仓库的 `scripts/build_site.py` 根据 `quotes/app/`、`scripts/site/` 和 `demo/CURRENT` 生成。共享逻辑在主仓库修改，站点专用代码放在 `scripts/site/template/`。直接修改生成文件会在下次同步时丢失。

## 构建和发布

在主仓库根目录运行 `./构建站点.command --browser`。需要项目 Python 环境、Node.js、npm、Codex 表格运行环境、Chrome 和 Playwright。脚本运行查询、首页、工作簿和浏览器对照测试，模型回复使用固定样例。

在此站点仓库安装锁定依赖后，`npm run build` 和 `npm run validate` 可检查 Worker 打包与入口。单独运行对照测试时，设置 `COMAU_ROOT` 指向主仓库。

通过验证后，在主仓库运行 `quotes/.venv/bin/python -B scripts/site/stage.py`，将源码同步到干净的站点仓库并比对重建结果。用 Sites 保存版本后另行发布。上线后检查登录保护，查询「弧焊明细」，用「整线询价」走完清单匹配、草稿下载、测算和 V13 导出。出现异常时可重新部署上一个已验证版本。完整步骤见主仓库 `docs/站点维护说明.md`。

## 运行边界

- 登录校验、会话和模型配置由服务端管理。站点不预填本地演示账号，正式库、本机文件链接和私有设备复核服务均不随站点部署。
- 浏览器在独立线程中运行 Python 和只读模拟 SQLite，按需加载 Excel 依赖。清单原文件由浏览器处理。普通清单勾选品类识别后，未确定品类的描述可发送给模型。请仅使用模拟资料。
- 主机厂样表的成本底表在构建时生成，方案保存在 localStorage。独立成本测算复用本地估算及工时模型，方案保存在 IndexedDB。两类方案均限当前浏览器和模拟包，脱敏期间停用。
- 站点 V13 导出 `.xlsx`，保留七张业务表和联动公式，移除宏、外部链接和旧项目内容。与本地 `.xlsm` 核对时，优先比较 `Total Cost` 的 D24、D31、E31 及 `China&IC FCA` 的 K32、R32。格式、辅助参数及公式缓存可能不同。
