"""Build the Sites UI from quotes/app/web/static without importing the server.

The target also contains the site-only runtime, login integration and assets.
Never mirror/delete the target directory. Check all edits before writing files.
"""
from hashlib import sha256
from pathlib import Path

ADAPTER = Path(__file__).resolve().with_name("frontend")
SITE_SCRIPTS = ("ai.js", "engine.js", "roadshow.js")
SITE_ONLY = {*SITE_SCRIPTS, "python-worker.js", "customer.js", "excel.js", "match.js", "partial.js", "cost-hub-api.js"}


def snippet(name):
    return (ADAPTER / name).read_text(encoding="utf-8")


class Source:
    """Require a unique anchor so a local UI change cannot silently break Sites."""
    def __init__(self, path):
        self.path = path
        self.text = path.read_text(encoding="utf-8")

    def replace(self, anchor, replacement):
        count = self.text.count(anchor)
        if count != 1:
            raise ValueError(f"{self.path.name}: expected one {anchor[:60]!r}, found {count}")
        self.text = self.text.replace(anchor, replacement)

    def before(self, anchor, text):
        self.replace(anchor, text + anchor)

    def block(self, start, end, replacement):
        if self.text.count(start) != 1 or self.text.count(end) != 1:
            raise ValueError(f"{self.path.name}: cannot locate {start!r} to {end!r}")
        lo = self.text.index(start)
        hi = self.text.index(end, lo) + len(end)
        self.replace(self.text[lo:hi], replacement)


def page(html):
    html.replace("<title>", "<title>模拟路演 | ")
    html.replace("<body>", '<body data-demo="true">')
    html.replace("AI 智能解析", '<b id="modelLabel">路演查询</b>')
    html.replace("RAG · 溯源可查 · 本地知识库", "精确检索 · 模拟凭证可查")
    html.before('          <strong>基础匹配示例</strong>', snippet("samples.html"))
    html.before('        <div class="upload-actions">',
                '        <label class="ai-mode" hidden><input type="checkbox" id="allowCategory" disabled>'
                '允许将普通清单中无法分类的模拟品名和规格发送给 Azure AI</label>\n')
    html.replace("普通清单无法确定品类时，会请求配置的查询模型", "文件在本浏览器处理，取价来自模拟库")
    html.replace("新增项目目录后运行导入管道即可扩展知识库。", "仅包含本次路演的模拟报价与 SAP 订单。")
    html.replace("本地知识库 · 报价可追溯", "模拟数据 · AI 辅助核价")
    html.before('        <button type="button" data-q="涂胶（Sealing）',
                '        <button type="button" data-q="2026 年 AURORA 项目的七轴报价和 SAP 成交价相差多少？">'
                'AI 比价 · AURORA 七轴</button>\n')
    html.before('      <p><strong>区分采购对象</strong>',
                '      <p><strong>站点路演版</strong>　登录后首次加载查询组件需要一点时间。精确检索和通讯录使用浏览器中的只读模拟库。'
                '需要 AI 解析时，问题、相关模拟记录和报价汇总会发送至 Azure OpenAI。请勿输入真实商务或个人信息。</p>\n')
    html.before("展开「检索范围与比价规则」",
                '输入「弧焊明细」可按 Arc Welding 品类查看全部记录。也可指定品名和规格，例如 '
                '<code>品名「接近开关」 规格「BES M12MI-PSC40B-S04G」明细</code>。')
    html.replace("脱敏时金额按比例缩放", "每次开启脱敏后，对话里的金额按本轮随机比例缩放")
    html.block("      <ol>\n        <li>正式版可上传", "供试算演示。</p>", snippet("inquiry-help.html").rstrip())
    html.replace("先完成导入，再点「刷新数据」。", "")
    html.replace("正式版和路演版启动时均默认关闭脱敏。开关影响同一服务的所有页面。", "默认关闭。开关仅影响当前标签页的展示。")
    html.replace("数据管理仍能打开原件，分享前请检查文件路径、邮件主题和导出内容。", "数据管理仍可查看模拟原件。")
    html.before('<script src="/static/app.js">',
                "".join(f'<script src="/static/{name}"></script>\n' for name in SITE_SCRIPTS))


def application(app):
    # Only shadow fetch inside app.js. Real network calls remain in the site adapter.
    app.replace("  'use strict';", "  'use strict';\n  const fetch = window.roadshow.request;")
    app.block("    if (/QUOTES_API_KEY/.test(msg))", "QUOTES_API_KEY。';\n    }\n", "")
    app.replace("      resetInquiry();\n      state.batch=data.batch_id;",
                "      resetInquiry(data.batch_id);\n      state.batch=data.batch_id;")
    app.replace("function resetInquiry() {\n    library?.reset();",
                "function resetInquiry(keepBatch) {\n    library?.reset();\n    roadshow.release(keepBatch);")
    app.replace("addEventListener('click', resetInquiry);", "addEventListener('click', () => resetInquiry());")
    app.replace("state.form || state.uploading", "state.batch || state.uploading")
    # Drop the entire old panel so a late promise cannot repaint unmasked data.
    app.before("        applyMaskState(st);", """        if (costHubPromise) {
          const panel = $('#costHubRoot');
          panel.replaceWith(panel.cloneNode(false));
          costHubPromise = costHubInstance = null;
          if (state.view === 'cost') switchView('cost');
        }
""")
    app.replace("上传客户原表或选用内置样例，从模拟库匹配建议价。",
                "选择设备表，核对模拟建议价，在 Excel 草稿中改价后回填原表。主机厂空表支持 AI 辅助识别、项目成本试算与方案对比。")
    app.replace("在 Excel 草稿中确认价格后，可按原格式回填。", "核价草稿包含内部报价依据，请勿外发。")
    app.before("    $('#processingStage').hidden = false;",
               "    $('.proc-title').textContent = $('#liveRFQ').checked ? '正在匹配清单，必要时由 AI 核对设备' : '正在分析询价清单';\n")
    app.replace("down.href = path;", "down.href = roadshow.path(path);")
    app.replace("$('#downloadDraft').href = '/api/inquiry/' + state.batch + '/draft.xlsx';",
                "$('#downloadDraft').href = roadshow.path('/api/inquiry/' + state.batch + '/draft.xlsx');\n"
                "    $('#downloadDraft').download = roadshow.draftName(state.batch);")
    app.before("      const res = await fetch('/api/inquiry/' + batch + '/filled.xlsx',", snippet("reference.js"))
    app.replace("已导出当前试算，Excel 金额核对一致", "已导出当前试算，请核对模拟工作簿")
    app.replace("'接口未返回用量'", "(f.live ? '接口未返回用量' : '浏览器本地试算')")
    app.replace(" 行　AI 语义匹配 ' +", " 行　' + (f.live ? 'AI 语义匹配 ' : '预设匹配 ') +")
    app.replace("f.failed ? '模型调用失败，请重试。'", "f.failed ? (f.failure || '模型调用失败，请重试。')")
    app.replace("'回填 Excel 包含当前试算，草稿仅含设备匹配依据。');",
                "(pending ? '待确认行保留空白，暂不计算总价。' : '回填 Excel 包含当前试算，草稿仅含设备匹配依据。'));")
    app.replace('''href="/api/source?path=' +
              encodeURIComponent(f.path)''', '''href="' + esc(roadshow.source(f.path))''')
    app.replace("window.open('/api/source?path=' + encodeURIComponent(path),", "window.open(roadshow.source(path),")


def sync(root: Path, public: Path):
    src = root / "quotes/app/web/static"
    html = Source(src / "index.html")
    page(html)
    app = Source(src / "app.js")
    application(app)
    chat = Source(src / "chat.js")
    chat.replace("t.error || (busy ?", "t.error || (busy && data?.phase) || (busy ?")
    chat.replace("data ? '检索命中 '",
                 "data?.model ? 'AI 复核 · ' + data.model + (data.tokens ? ' · ' + money(data.tokens) + ' tokens' : '') : '',\n"
                 "      data?.matched_count != null ? '检索命中 '")
    cost = Source(src / "cost.js")
    cost.replace("AI 识别 ${form.ai}", "${form.live ? 'AI 语义匹配' : '预设匹配'} ${form.ai}")
    cost.replace("本次载入未调用 AI", "从本浏览器载入")
    hub = Source(src / "cost-hub.js")
    hub.replace("await fetch('/api/cost/export-v13'", "await window.roadshow.request('/api/cost/export-v13'")
    hub.replace("原版 V13 (.xlsm) 无损导出", "V13 路演工作簿导出")
    hub.replace("导出 V13<span>（.xlsm）", "导出 V13<span>（.xlsx）")
    hub.replace("正在无损生成 V13 (.xlsm)…", "正在生成 V13 (.xlsx)…")
    hub.replace("_Cost_Summary_V13.xlsm", "_Cost_Summary_V13.xlsx")
    hub.replace("已导出原版 V13 工作簿（保留原格式与宏，已填齐 1/2/3/4 页）",
                "已导出 V13 路演工作簿，含联动公式，不含宏和外部链接。")
    hub.replace("支持正式版与路演版", "仅在此浏览器保存")
    hub.replace("UB SUB 焊装海外初版报价", "AURORA 焊装海外初版报价")
    hub.replace("if (save) save.disabled = !value;",
                "if (save) save.disabled = !value || document.querySelector('#maskToggle').checked;")
    hub.replace("'可保存已完成的测算'", "document.querySelector('#maskToggle').checked ? '脱敏期间暂停使用' : '仅在此浏览器保存'")
    hub.replace("暂未保存报价测算方案。", "暂无方案。方案仅保存在当前浏览器，脱敏期间暂停使用。")
    plans = Source(src / "plans.js")
    plans.replace("保存当前匹配结果、参数和报价", "仅保存至本浏览器")
    css = Source(src / "app.css")
    css.text += "\n" + snippet("site.css")

    files = {s.path.name: s.text.encode() for s in (app, chat, cost, hub, plans, css)}
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part.startswith(".") for part in rel.parts) or path.is_dir():
            continue
        if path.is_symlink() or rel.as_posix() in SITE_ONLY:
            raise ValueError(f"Unsafe or reserved Sites asset: {rel}")
        if rel.parts[0] == "assets" or path.suffix in {".js", ".css"}:
            files.setdefault(rel.as_posix(), path.read_bytes())

    # Stable across build machines and commits that do not touch this UI.
    digest = sha256(html.text.encode())
    for name, content in sorted(files.items()):
        digest.update(name.encode() + b"\x00" + content)
    html.replace("<span>v0.1</span>", f"<span>UI {digest.hexdigest()[:8]}</span>")
    for name, content in files.items():
        out = public / "static" / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(content)
    (public / "index.html").write_bytes(html.text.encode())


if __name__ == "__main__":
    import argparse
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("public", type=Path, help="Sites public/ directory")
    sync(Path(__file__).resolve().parents[2], args.parse_args().public)
