// Exercise the packaged Worker and its browser-side Python runtime over loopback.
// The only server-side write should be login with a disposable test password.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHmac, randomBytes} from 'node:crypto';
import {existsSync, readFileSync} from 'node:fs';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {dirname, join, resolve} from 'node:path';
import {Readable} from 'node:stream';
import {fileURLToPath} from 'node:url';
import worker from '../dist/server/index.js';

const {chromium} = createRequire(import.meta.url)('playwright');
const tests = dirname(fileURLToPath(import.meta.url));
let root = resolve(process.env.COMAU_ROOT || tests);
while (!existsSync(join(root, 'quotes/app/web/server.py'))) {
  if (dirname(root) === root) throw Error('Set COMAU_ROOT to the COMAU checkout');
  root = dirname(root);
}
const key = randomBytes(32).toString('hex'), password = randomBytes(18).toString('base64url');
const env = {
  QUOTEINTEL_SESSION_SECRET:key,
  QUOTEINTEL_LOGIN_VERIFY:createHmac('sha256',key).update('login:demo:' + password).digest('hex'),
};
const errors = [];
globalThis.fetch = async () => { errors.push('External Worker request'); throw Error('Offline test'); };
const server = createServer(async (req, res) => {
  try {
    const init = {method:req.method, headers:new Headers(req.headers)};
    if (req.method !== 'GET') {
      assert.equal(req.method, 'POST');
      assert.equal(req.url, '/api/login');
      Object.assign(init, {body:Readable.toWeb(req), duplex:'half'});
    }
    const reply = await worker.fetch(new Request(origin + req.url, init), env);
    if (!reply.ok) errors.push(req.url + ' HTTP ' + reply.status);
    res.writeHead(reply.status, Object.fromEntries(reply.headers));
    if (reply.body) Readable.fromWeb(reply.body).pipe(res);
    else res.end();
  } catch (e) {
    errors.push(e.message);
    res.writeHead(500).end();
  }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = 'http://127.0.0.1:' + server.address().port;
let browser, page;
try {
  browser = await chromium.launch({channel:'chrome', headless:true});
  const context = await browser.newContext({
    acceptDownloads:true, reducedMotion:'reduce', serviceWorkers:'block', viewport:{width:1440, height:900},
  });
  await context.route('**/*', route => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    errors.push('External browser request');
    return route.abort();
  });
  page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on('pageerror', e => errors.push(e.message));
  const el = s => page.locator(s);
  const click = s => el(s).click();
  const ready = () => el('#chExportV13:enabled').waitFor();
  const row = name => el('#chPlanTableWrap tbody tr').filter({hasText:name});
  const library = async () => {
    if (!await el('#chLibrary').evaluate(node => node.open)) await click('#chLibrary summary');
  };
  const save = async name => {
    await library();
    await el('#chPlanName').fill(name);
    await click('#chSavePlan');
    await row(name).waitFor();
  };
  const cents = text => {
    const match = text.match(/¥\s*([\d,]+\.\d{2})/);
    assert(match, text);
    return Number(match[1].replaceAll(/[,.]/g, ''));
  };
  const totals = async () => {
    await ready();
    const [net, gross, cost] = (await el('#chKpiStrip strong').allInnerTexts()).map(cents);
    const [best, bid] = (await el('#chSubBar > div > b').allInnerTexts()).slice(0,2).map(cents);
    assert(gross > net && net > cost && cost > 0 && best > 0 && bid > 0);
    return {net, gross, cost, best, bid};
  };

  await page.goto(origin);
  await el('#username').fill('demo');
  await el('#password').fill(password);
  await click('#submit');
  await click('.nav [data-view="inquiry"]');
  await el('#liveRFQ:enabled').uncheck();
  assert(!await el('#allowCategory').isChecked());
  await el('#demoChoices button').filter({hasText:'整线询价'}).click();
  await click('#uploadBtn:enabled');
  await click('#resultStage #openCostHubBtn');
  await el('#chSourceBanner').filter({hasText:'23 / 31'}).waitFor();
  // Local demo 01 has eight rows requiring review. Do not treat these as priced.
  assert.equal(Number(await el('#chAnchorAmt').inputValue()), 2535840.42);
  await el('#chCoverageNotice').waitFor();
  assert(await el('#chExportV13').isDisabled());
  await el('[data-coverage="D4"]').selectOption('complete');
  const original = await totals();
  const bars = el('#chWaterfall .ch-fall-plot button');
  assert.equal(await bars.count(), 9);
  for (const [index, expected] of [[4, original.cost], [6, original.net], [8, original.gross]]) {
    await bars.nth(index).click();
    assert.equal(await bars.nth(index).getAttribute('aria-pressed'), 'true');
    assert.equal(cents(await el('#chWaterfall .ch-fall-readout').innerText()), expected);
  }
  assert.equal(await el('#chWorkspace .ch-legend-row').count(), 7);
  await save('原始毛利');
  const margin = el('#chMarginNum');
  await margin.fill(String(Number(await margin.inputValue()) + 1));
  await margin.press('Tab');
  const revised = await totals();
  assert.equal(revised.cost, original.cost);
  assert(revised.net > original.net);
  assert.equal(cents(await bars.nth(6).getAttribute('aria-label')), revised.net);
  await save('提高毛利');
  await row('原始毛利').locator('input[type=radio]').check();
  await row('提高毛利').locator('[data-plan-cmp]').click();
  const prices = el('#chPlanDiffWrap tr').filter({hasText:'D31'});
  await prices.waitFor();
  const cells = await prices.locator('td').allInnerTexts();
  assert.deepEqual(cells.slice(1,3).map(cents), [original.net, revised.net]);
  console.log('PASS Site cost: matched items, purchase coverage, waterfall, repricing and plan comparison');

  await page.reload();
  await ready();
  await library();
  await row('提高毛利').locator('[data-plan-open]').click();
  await el('#chSourceBanner').filter({hasText:'23 / 31'}).waitFor();
  assert.deepEqual(await totals(), revised);
  assert.equal(await el('[data-coverage="D4"]').inputValue(), 'complete');
  const [file] = await Promise.all([page.waitForEvent('download'), click('#chExportV13')]);
  try {
    assert.match(file.suggestedFilename(), /V13.*\.xlsx$/i);
    execFileSync(join(root, 'quotes/.venv/bin/python'),
      ['-B', join(tests, 'check-hub-export.py'), JSON.stringify(revised)],
      {input:readFileSync(await file.path())});
  } finally {
    await file.delete();
  }
  for (const name of ['提高毛利', '原始毛利']) {
    await row(name).locator('[data-plan-del]').click();
    await row(name).waitFor({state:'detached'});
  }
  assert.deepEqual(errors, []);
  console.log('PASS Site cost: reload, restore, V13 XLSX amounts, delete and offline isolation');
} catch (e) {
  if (page && !page.isClosed()) console.error(await page.locator('#toasts, #chCoverageNotice').allTextContents(), errors);
  throw e;
} finally {
  await browser?.close();
  server.closeAllConnections();
  server.close();
}
