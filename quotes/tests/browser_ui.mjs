// 在 quotes 目录用 node tests/browser_ui.mjs 运行。需要 Playwright、Chrome 和本地 Python 环境。
// 默认检查 PC，追加 --mobile 可选测一个手机尺寸。
// 只启动回环地址上的只读路演库，禁用外部模型，不使用用户的服务或凭据。
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)('playwright');
const root = fileURLToPath(new URL('../', import.meta.url));
const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^QUOTES?_|^QUOTEINTEL_|^PYTHONPATH/.test(k)));
const server = spawn(process.env.PYTHON || root + '.venv/bin/python', ['-B', '-u', '-c', `
import socket, uvicorn
from app import config
config.load_dotenv = lambda: None
from app.web import server
from app.ingestion.llm_client import FakeLLMClient
assert server.DEMO
server.get_llm = server.get_query_llm = FakeLLMClient
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    sock.listen()
    print(sock.getsockname()[1])
    try:
        uvicorn.Server(uvicorn.Config(server.app, log_level='warning')).run(sockets=[sock])
    except KeyboardInterrupt:
        pass
`], { cwd:root, env:{...env, QUOTEINTEL_WEB_MODE:'demo'}, stdio:['ignore','pipe','inherit'] });

let browser;
try {
  const lines = createInterface({ input:server.stdout });
  const [port] = await Promise.race([once(lines, 'line'), once(server, 'exit').then(() => {
    throw Error('模拟服务未能启动');
  })]);
  const base = 'http://127.0.0.1:' + Number(port);
  browser = await chromium.launch({ channel:'chrome', headless:true });
  const page = await browser.newPage({ viewport:{width:1440, height:900}, reducedMotion:'no-preference' });
  page.setDefaultTimeout(9000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('response', r => { if (r.status() >= 400) errors.push([r.url(), r.status()]); });
  const first = selector => page.locator(selector).first();
  const click = selector => first(selector).click();
  const visible = selector => first(selector).waitFor();
  const tab = view => click('.nav-btn[data-view="' + view + '"]');

  // 在元数据未返回时就能输入。刷新后保留主题，动效跟随系统偏好。
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  await page.route('**/api/meta', async route => { await pending; await route.continue(); }, { times:1 });
  await page.goto(base);
  // 固定模型后依次切换，再从焊接工位切回首款，避免依赖自动轮播时长。
  await page.emulateMedia({ reducedMotion:'reduce' });
  const models = ['前车门', '前翼子板', '发动机舱盖', '焊接工位'];
  const modelButtons = page.locator('.gallery button[data-index]');
  assert.deepEqual(await modelButtons.evaluateAll(buttons => buttons.map(b => b.getAttribute('aria-label'))), models);
  const checkModel = async index => {
    await visible('.gallery [data-index="' + index + '"][aria-pressed="true"]');
    assert.equal(await first('#name').innerText(), models[index]);
    assert.deepEqual(await modelButtons.evaluateAll(buttons => buttons.map(b => b.getAttribute('aria-pressed'))),
      models.map((_, i) => String(i === index)));
    await visible(index === 3 ? '.gallery .stage' : '.gallery #wire');
  };
  await checkModel(0);
  for (const index of [1, 2, 3, 0]) {
    await click('.gallery [data-index="' + index + '"]');
    await checkModel(index);
  }
  await page.emulateMedia({ reducedMotion:'no-preference' });
  assert.equal(await first('#username').inputValue(), 'demo');
  assert.ok(await first('#password').evaluate(input => input.type === 'password' && input.value.length > 0));
  await click('#eye');
  assert.equal(await first('#password').getAttribute('type'), 'text');
  await click('#eye');
  await click('#submit');
  await visible('canvas.quote-entry');
  await page.keyboard.press('Escape');
  await visible('.qi-boot-wait');
  await first('textarea').fill('弧焊明细');
  release();
  await visible('.qiref-projs button');
  assert.equal(await first('textarea').inputValue(), '弧焊明细');
  await click('#themeToggle');
  await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');
  await page.reload();
  await visible('html[data-theme=light][data-ambient=on] .qiref-projs button');
  await tab('data');
  await visible('.module-portal');
  await page.keyboard.press('2');
  await visible('#view-inquiry.active');
  assert.equal(await first('.module-portal span').textContent(), '清单匹配');
  await click('#helpBtn');
  await click('[data-guide="data"]');
  assert.equal(await first('.guide [data-view="data"]').evaluate(button => {
    const box = button.getBoundingClientRect();
    return button === document.activeElement && box.top > 0 && box.bottom < innerHeight;
  }), true);
  await page.keyboard.press('4');
  assert.equal(await first('.view.active').getAttribute('id'), 'view-inquiry');
  assert.equal(await first('main').evaluate(el => el.inert), true);
  await page.keyboard.press('Escape');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'helpBtn');
  await page.emulateMedia({ reducedMotion:'reduce' });
  await page.waitForFunction(() => document.documentElement.dataset.ambient === 'off');

  const mobile = process.argv.includes('--mobile');
  const viewports = [[1024,768],[1280,720],[1366,768],[1440,900],[1920,1080]];
  if (mobile) viewports.push([390,844]);
  for (const [width,height] of viewports) {
    await page.setViewportSize({width,height});
    for (const theme of ['light','dark']) {
      if (await page.evaluate(() => document.documentElement.dataset.theme || 'dark') !== theme) await click('#themeToggle');
      for (const view of ['chat','inquiry','cost','data']) {
        await tab(view);
        if (view === 'cost') await visible('#chKpiStrip strong');
        const result = await page.evaluate(() => {
          const nav = document.querySelector('.nav');
          const current = nav.querySelector('[aria-current=page]');
          const indicator = getComputedStyle(nav, '::before');
          const left = nav.getBoundingClientRect().left + new DOMMatrix(indicator.transform).m41;
          return [current.dataset.view, document.querySelector('.view.active').id,
            Math.abs(left - current.getBoundingClientRect().left) < 1,
            document.documentElement.scrollWidth <= innerWidth, !document.querySelector('.module-portal')];
        });
        assert.deepEqual(result, [view, 'view-' + view, true, true, true], [width,theme,view].join(' '));
        if (view === 'inquiry') {
          const upload = await first('#uploadBtn').boundingBox();
          assert.ok(upload.y + upload.height <= height, '开始匹配应在首屏可见 ' + width);
        }
        if (view === 'data') {
          await visible('#dataTableWrap .file-name');
          assert.ok(await first('#dataTableWrap .table-wrap').evaluate(el => el.scrollWidth <= el.clientWidth));
          if (width >= 1280) {
            const file = await first('#dataTableWrap .file-name').boundingBox();
            assert.ok(file.y + file.height <= height, '首屏展示完整的第一个来源文件名 ' + width);
            const dashboard = await page.locator('.library-summary .stat-strip, .library-plots .panel')
              .evaluateAll(panels => panels.map(el => el.getBoundingClientRect().top));
            assert.equal(new Set(dashboard).size, 1);
          }
        }
        if (view === 'cost' && width >= 1280) {
          for (const selector of ['#chKpiStrip', '#chAnchorAmt', '#chWaterfall']) {
            const box = await first(selector).boundingBox();
            assert.ok(box.y + box.height <= height, selector + ' 首屏可见 ' + width);
          }
        }
      }
    }
  }
  await click('#findFile');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'dataSearch');
  const fileRows = page.locator('#dataTableWrap tbody tr');
  const total = parseInt(await first('#fileCount').innerText(), 10);
  assert.equal(await fileRows.count(), 10);
  const source = first('#dataTableWrap .file-name');
  const href = await source.getAttribute('href');
  assert.equal(new URL(href, base).pathname, '/api/source');
  await click('#fileNext');
  assert.notEqual(await source.getAttribute('href'), href);
  assert.ok(await source.evaluate(el => el === document.activeElement));
  await click('#filePrev');
  assert.equal(await source.getAttribute('href'), href);
  await first('#filePageSize').selectOption('0');
  assert.equal(await fileRows.count(), total);
  const last = await fileRows.last().locator('.file-name').getAttribute('href');
  await first('#filePageSize').selectOption('10');
  await first('#dataSearch').fill(new URL(last, base).searchParams.get('path'));
  assert.equal(await source.getAttribute('href'), last);
  await first('#dataSearch').fill('___no_match___');
  await visible('#dataTableWrap .table-empty');
  assert.match(await first('#fileCount').innerText(), /^0 \/ /);
  await first('#dataSearch').fill('');
  await visible('#dataTableWrap tbody tr');
  // The matrix uses item scopes, separate from source-file filtering.
  const cell = first('.heat-cell');
  const scoped = page.waitForResponse(r => r.url().includes('/api/coverage?project='));
  await cell.click();
  const totals = await (await scoped).json();
  await visible('.history-panel .year-bin');
  assert.equal(Number(await cell.innerText()), totals.quote + totals.sap);
  assert.equal(await page.locator('.history-panel .year-bin').count(), totals.years.length);
  await click('.plot-reset');
  await visible('.history-panel .year-bin');
  const columns = await page.locator('.heat-cell[data-row="0"]').count();
  await click('[aria-label="下一组品类"]');
  assert.equal(await first('.heat-cell').getAttribute('data-col'), String(columns));
  await tab('chat');
  await click('[data-act=categories]');
  await click(mobile ? '#categoryPickerPlot [data-column="0"] .block-top' : '.qi-category-list button');
  await visible('.qiref-conditions [data-key=category]');
  await click('.qiref-conditions [data-key=category]');
  await page.setViewportSize({width:1280,height:720});
  await click('#categoryPlot [data-column="0"] .block-top');
  assert.equal(await first('.qiref-categories button').getAttribute('aria-pressed'), 'true');
  await click('.qiref-conditions [data-key=category]');
  await click('.qiref-projs button');
  await visible('.qiref-conditions [data-key=project]');
  await click('.qiref-conditions [data-key=project]');
  await click('.qi-coverage');
  await visible('.qi-dialog[open] .qi-years');
  const year = first('.qi-dialog .year-bin');
  await year.click();
  assert.equal(await first('.qi-focus-year th').innerText(), await year.getAttribute('data-year'));
  await page.keyboard.press('Escape');
  await first('textarea').fill('弧焊明细');
  await first('textarea').press('Enter');
  await visible('.pc-row button');
  assert.equal(await page.locator('.pc-row button').count(), await page.locator('.qi-copy tbody tr').count());
  await click('.pc-row button');
  await visible('.excerpt mark');
  await page.keyboard.press('Escape');
  if (mobile) {
    await page.setViewportSize({width:390,height:844});
    await click('.pc-row button');
    await visible('dialog.qi-proof[open] .excerpt mark');
    await page.keyboard.press('Escape');
    assert.ok(await first('.pc-row button').evaluate(el => el === document.activeElement));
    await page.setViewportSize({width:1280,height:720});
  }
  await click('.qi-copy .col-src [data-src]');
  await visible('.excerpt mark');
  await click('[data-act=fresh]');
  await click('[data-example="0"]');
  await visible('.pc-prices button');
  await click('.pc-prices button');
  await visible('.excerpt mark');
  for (const width of [1024, 1440, 1280]) {
    await page.setViewportSize({width, height:width === 1440 ? 900 : 720});
    const table = first('.qi-layout.paired .md-table-wrap');
    assert.ok(await table.evaluate(el => el.scrollWidth <= el.clientWidth), '并排核对时来源列应完整可见 ' + width);
  }
  await tab('cost');
  const steps = page.locator('#chWaterfall .ch-fall-plot button');
  assert.equal(await steps.count(), 9);
  await steps.nth(4).click();
  assert.match(await first('.ch-fall-readout').innerText(), /总成本.*D24/);
  await tab('inquiry');
  await click('#demoChoices button');
  await visible('#clearFile');
  await first('#clearFile').press('Enter');
  assert.ok(await first('#uploadBtn').isDisabled());
  await click('#demoChoices button');
  await click('#uploadBtn');
  await click('#resultTable .row-toggle');
  await visible('#resultTable .detail-row:not([hidden])');
  await click('#tierFilters [data-tier="相似匹配"]');
  assert.equal(await first('#tierFilters [data-tier="相似匹配"]').getAttribute('aria-pressed'), 'true');
  const unpriced = first('.match-cells .none');
  const row = await unpriced.getAttribute('data-index');
  await unpriced.click();
  assert.equal(await first('#resultBody .res-row.open').getAttribute('data-row'), row);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 1280);
  page.once('dialog', dialog => dialog.accept());
  await click('#signOut');
  await visible('#submit');
  assert.equal(await first('#username').inputValue(), 'demo');
  assert.equal((await page.request.get(base+'/api/files')).status(), 401);
  assert.deepEqual(errors, []);
  console.log('PASS', viewports.length, 'sizes × 2 themes × 4 views, motion, keyboard, charts, files, citations, matching and filters');
} finally {
  await browser?.close();
  server.kill('SIGINT');
}
