# QuoteIntel 路演站点

此源码由 COMAU 的 `scripts/build_site.py` 从 `quotes/app`、`demo/CURRENT` 和 `scripts/site` 生成。共享功能在 COMAU 修改，站点适配在 `scripts/site` 中维护。手工修改这里的生成文件会在下一次构建时丢失。

浏览器在专用 Worker 里运行 Python 和只读模拟 SQLite。问答、通讯录、清单解析、匹配、核价草稿和原格式回填复用本机代码。Excel 库在首次上传时按需加载。主机厂成本工作簿和公式由本地路演程序预生成。浏览器负责下载、公式重算和本地保存方案。

独立成本测算复用本地估算和工程工时模型，方案保存在当前浏览器的 IndexedDB。站点的 V13 路演工作簿为 .xlsx，保留七张业务报表和联动公式，移除了宏、外部链接和旧项目数据。

站点只发布经过校验的路演数据。登录和模型密钥由服务端环境配置，模型调用限于指定步骤。普通清单未开启品类识别时不调用外部模型。正式库、私有设备复核服务和本机文件链接不随站点部署。

安装锁定的 Node 依赖后可运行 `npm run build` 和 `npm run validate`。完整对照测试还需要设置 `COMAU_ROOT` 指向本机主仓库，并提供 Chrome 和 Playwright。请在主仓库运行 `构建站点.command`。
