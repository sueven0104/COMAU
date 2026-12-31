// 在 quotes 目录运行 node tests/browser_cost_hub.mjs。依赖本机 Chrome、Playwright 及项目 Python 环境。
// 测试进程在临时副本中只读取应用代码和合成的清单，不访问正式配置和数据库。
import {createRequire} from 'node:module';
import {spawn, execFileSync} from 'node:child_process';
import {createInterface} from 'node:readline';
import {once} from 'node:events';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import path from 'node:path';

const {chromium} = createRequire(import.meta.url)('playwright');
const root = fileURLToPath(new URL('../', import.meta.url));
const python = process.env.PYTHON || path.resolve(root, '.venv/bin/python');
const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^QUOTES?_|^QUOTEINTEL_|^PYTHONPATH/.test(k)));
const proc = spawn(python, ['-B', '-u', '-c', `
import json, os, sys, socket, shutil, tempfile
import openpyxl, uvicorn
from pathlib import Path
with tempfile.TemporaryDirectory() as tmp:
    d=Path(tmp)/'quotes'
    shutil.copytree('app',d/'app',ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile('config.json',d/'config.json')
    os.chdir(d)
    sys.path.insert(0, str(d))
    from app.web.server import app, CFG
    CFG.update(db_path_abs=d/'empty.db',data_root_abs=d,sap_root_abs=d)
    wb=openpyxl.Workbook()
    ws=wb.active
    ws.append(['设备名称','数量','单价'])
    for i in range(500):
        ws.append([f'设备{i}',1,10])
    ws.append(['机器人',1,1000000])
    wb.save('large.xlsx')
    wb=openpyxl.Workbook()
    ws=wb.active
    ws.append(['设备名称','数量','工位'])
    ws.append(['机器人',7,'ST01'])
    ws.append(['焊装夹具',3,'ST01'])
    ws.append(['PLC',2,'ST02'])
    wb.save('quantities.xlsx')
    sock=socket.socket()
    sock.bind(('127.0.0.1',0))
    print(json.dumps([sock.getsockname()[1], str(d)]))
    try:
        uvicorn.Server(uvicorn.Config(app,log_level="warning")).run(sockets=[sock])
    except KeyboardInterrupt:
        pass
`], {env, cwd:root,stdio:['ignore','pipe','inherit']});
let browser, page;
try {
  const lines = createInterface({input:proc.stdout});
  const [port, tmp] = JSON.parse((await once(lines,'line'))[0]);
  browser=await chromium.launch({headless:true,channel:'chrome'});
  page=await browser.newPage({viewport:{width:1440,height:980},reducedMotion:'reduce'});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('response',r=>{ if (r.status()>=400) errors.push([r.url(),r.status()]); });
  page.setDefaultTimeout(9000);
  const loc=s=>page.locator(s).first();
  const click=s=>loc(s).click();
  const ready=()=>loc('#chExportV13:enabled').waitFor();
  const quote=async()=>Number((await loc('#chKpiStrip strong').innerText()).replace(/[^\d.]/g,''));
  const change=async(s,v)=>{
    await loc(s).fill(String(v));
    await loc(s).press('Tab');
    await ready();
  };
  const save=async name=>{
    if(!await loc('#chLibrary').evaluate(el=>el.open)) await click('#chLibrary summary');
    await loc('#chPlanName').fill(name);
    await click('#chSavePlan');
    await page.locator('#chPlanTableWrap tr').filter({hasText:name}).waitFor();
  };
  const load=async name=>{
    const row=page.locator('#chPlanTableWrap tr').filter({hasText:name});
    const fetched=page.waitForResponse(r=>r.url().includes('/api/cost/plans/') && r.status()===200);
    await row.locator('[data-plan-open]').click();
    await fetched;
    await ready();
  };
  const download=async()=>{
    const before=await quote();
    const dl=page.waitForEvent('download');
    await click('#chExportV13');
    const output=path.join(tmp,'check.xlsm');
    await (await dl).saveAs(output);
    const excel=Number(execFileSync(python,['-B','-c',`import openpyxl,sys
print(round(openpyxl.load_workbook(sys.argv[1],read_only=True,data_only=True)['Total Cost']['D31'].value,2))`,output],{env}));
    assert.equal(excel,before);
    console.log('D31',excel);
  };
  await page.goto('http://127.0.0.1:'+port+'/#cost');
  await click('#submit');
  await ready();
  assert.match(await loc('#chReview').innerText(),/工程预测 42/);
  const summary=()=>loc('#chHourSummary').innerText();
  const baseHours=await summary(), baseQuote=await quote();
  await download();
  await change('[data-eng="robot_qty"]',41);
  assert.notEqual(await summary(),baseHours);
  assert.equal(await quote(),baseQuote);
  await change('[data-eng="robot_qty"]',40);
  assert.equal(await summary(),baseHours);
  const engineeringCost=()=>loc('#chSubBar div:nth-child(4) b').innerText();
  const originalCost=await engineeringCost();
  await change('[data-td-amt="D4"]',10000000);
  assert.equal(await engineeringCost(),originalCost);
  assert.equal(Number(await loc('#chAnchorAmt').inputValue()),15700000);
  await change('[data-td-share="D7"]',10);
  assert.equal(await engineeringCost(),originalCost);
  await download();
  await click('#chResetPreset');
  await ready();
  assert.equal(await quote(),baseQuote);
  await change('[data-rate-key="contingency"]',60);
  assert.equal(Number(await loc('[data-rate-key="contingency"]').inputValue()),1);
  await change('#chAnchorAmt',9000000);
  assert.equal(await summary(),baseHours);
  assert.notEqual(await quote(),baseQuote);
  await save('B-手工');
  await loc('#chUploadList').setInputFiles(path.join(tmp,'quantities.xlsx'));
  await loc('#chCoverageNotice').waitFor();
  for(const [key,value] of Object.entries({station_qty:2,robot_qty:7,plc_qty:2,fixture_qty:3})){
    assert.equal(await loc(`[data-eng="${key}"]`).inputValue(),String(value));
    assert.equal(await loc(`[data-eng-origin="${key}"]`).innerText(),'清单');
  }
  await click('[data-engine="bottomup"]');
  await ready();
  assert.match(await loc('#chSubBar').innerText(),/采购未报齐/);
  await click('.ch-basis summary');
  assert.match(await loc('.ch-basis div').innerText(),/夹具/);
  await download();
  await click('[data-engine="topdown"]');
  await loc('#chClearList').click();
  await ready();
  await loc('#chUploadList').setInputFiles(path.join(tmp,'large.xlsx'));
  await loc('#chCoverageNotice').waitFor();
  assert.equal(await loc('#chExportV13').isDisabled(),true);
  await click('#chDraftDetailWrap summary');
  await loc('[data-draft-idx="0"]').selectOption('D5');
  assert.equal(Number(await loc('#chAnchorAmt').inputValue()),1005000);
  for(let i=0;i<5;i++) await click('[data-page="1"]');
  await loc('[data-draft-idx="500"]').waitFor();
  await loc('[data-coverage="D4"]').selectOption('complete');
  await ready();
  await save('A-清单');
  await load('B-手工');
  await page.waitForFunction(()=>document.querySelector('#chAnchorAmt').valueAsNumber===9000000);
  assert.equal(await page.locator('[data-draft-idx]').count(),0);
  await load('A-清单');
  await page.waitForFunction(()=>document.querySelector('#chAnchorAmt').valueAsNumber===1005000);
  await ready();
  assert.equal(await loc('[data-draft-idx="0"]').inputValue(),'D5');
  assert.equal(await loc('[data-coverage="D4"]').inputValue(),'complete');
  await change('[data-td-share="D7"]',10);
  await download();
  await click('[data-engine="bottomup"]');
  await ready();
  await change('[data-bu-hrs="4"]',100);
  await loc('[data-bu-source="4"]').selectOption('historical');
  await ready();
  assert.match(await loc('#chReview').innerText(),/1\/42/);
  const predictedBefore=await loc('[data-predicted="4"]').innerText();
  await change('[data-eng="fixture_qty"]',60);
  await loc('[data-eng="complexity"]').selectOption('complex');
  await ready();
  assert.notEqual(await loc('[data-predicted="4"]').innerText(),predictedBefore);
  assert.equal(await loc('[data-bu-hrs="4"]').inputValue(),'100');
  await change('[data-bu-di="pack_freight"]',88000);
  await click('[data-engine="hybrid"]');
  await ready();
  await click('#chSmartMix');
  await ready();
  for(const k of ['D7','D16']) await loc(`[data-fuse-row="${k}"][data-src="bottomup"].active`).waitFor();
  await download();
  await save('C-融合');
  await load('B-手工');
  await loc('[data-td-amt="D4"]:visible').waitFor();
  await load('C-融合');
  await loc('#chSmartMix').waitFor();
  await click('[data-engine="bottomup"]');
  await ready();
  assert.equal(await loc('[data-bu-source="4"]').inputValue(),'historical');
  assert.equal(await loc('[data-bu-hrs="4"]').inputValue(),'100');
  assert.equal(await loc('[data-eng="fixture_qty"]').inputValue(),'60');
  assert.equal(await loc('[data-eng="complexity"]').inputValue(),'complex');
  await loc('[data-bu-source="4"]').selectOption('predicted');
  await ready();
  assert.notEqual(await loc('[data-bu-hrs="4"]').inputValue(),'100');
  await change('[data-eng="robot_qty"]',0);
  await change('[data-eng="plc_qty"]',0);
  assert.equal(await loc('[data-bu-hrs="14"]').inputValue(),'0');
  await download();
  assert.deepEqual(errors,[]);
  console.log('PASS: 导出、范围确认、501 行清单、跨项目方案、工时溯源、融合与恢复');
} catch(e) {
  if(page) console.error(await page.locator('body').innerText().then(t=>t.slice(0,600)).catch(()=>''));
  throw e;
} finally {
  await browser?.close();
  if(proc.exitCode===null){
    const stopped=once(proc,'exit');
    proc.kill('SIGINT');
    await stopped;
  }
}
