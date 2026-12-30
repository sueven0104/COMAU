// Drive the packaged app in an isolated Chrome profile. No keys, external traffic,
// real customer workbooks, persistent browser state or scratch downloads are needed.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHmac,randomBytes} from 'node:crypto';
import {existsSync,readFileSync} from 'node:fs';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {dirname,join,resolve} from 'node:path';
import {Readable} from 'node:stream';
import {fileURLToPath} from 'node:url';
import worker from '../dist/server/index.js';

const {chromium}=createRequire(import.meta.url)('playwright');
const tests=dirname(fileURLToPath(import.meta.url));
let root=resolve(process.env.COMAU_ROOT || tests);
while (!existsSync(join(root,'quotes/app/web/server.py'))) {
  if (dirname(root)===root) throw Error('Set COMAU_ROOT to your COMAU checkout');
  root=dirname(root);
}
const python=join(root,'quotes/.venv/bin/python');
const fixtures=JSON.parse(execFileSync(python,['-B','workbook_reference.py',root],
  {cwd:tests,maxBuffer:8*1024*1024}));
const fixture=name=>fixtures.find(row=>row.label===name);
const xlsx='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const workbook=(name,buffer)=>({name,mimeType:xlsx,buffer});
const inspect=(input,script,...args)=>execFileSync(python,['-B','-c',
  'import sys,openpyxl\nfrom io import BytesIO\nfrom workbook_checks import edit,check_clean\ndata=sys.stdin.buffer.read()\n'+script,
  ...args.map(String)],{cwd:tests,input});
const verifyTotal=(data,expected,masked)=>inspect(data,`
book=openpyxl.load_workbook(BytesIO(data),data_only=True)
for key,price in zip(('Total Cost!D24','Total Cost!D31','FCA!G32','FCA!J32'),sys.argv[1:5],strict=True):
    tab,coord=key.split('!')
    value=book[tab][coord].value
    assert round(value*100)==int(price),(key,value,price)
if sys.argv[5]=='true':
    assert book['Cost Breakdown']['K8'].value=='Masked'
    assert not any(isinstance(v,str) and '（模拟）' in v for row in book['Cost Breakdown'].values for v in row)
else:
    assert any(isinstance(v,str) and v.startswith('Q-') for row in book.active.values for v in row)
`,...expected,masked);

const password=randomBytes(18).toString('base64url'),key=randomBytes(32).toString('hex');
const env={
  QUOTEINTEL_SESSION_SECRET:key,
  QUOTEINTEL_LOGIN_VERIFY:createHmac('sha256',key).update('login:demo:'+password).digest('hex'),
  QUOTES_BASE_URL:'https://mock.openai.azure.com/openai/v1',QUOTES_API_KEY:'test',QUOTES_TEXT_MODEL:'fixture',
};
const requests=[],errors=[];
let replay;
globalThis.fetch=async (url,init)=>{
  assert.equal(url,'https://mock.openai.azure.com/openai/v1/chat/completions');
  const {messages}=JSON.parse(init.body);
  requests.push(messages);
  if (!replay) throw Error('unexpected model request');
  return Response.json({choices:[{message:{content:replay.text}}],usage:{total_tokens:123}});
};
const server=createServer(async(req,res)=>{
  try {
    const init={method:req.method,headers:new Headers(req.headers)};
    if(req.method==='POST'){
      if(!['/api/login','/api/ai/query'].includes(req.url))errors.push('Unexpected POST '+req.url);
      Object.assign(init,{body:Readable.toWeb(req),duplex:'half'});
    }
    const r=await worker.fetch(new Request(origin+req.url,init),env);
    if(!r.ok)errors.push(req.url+' HTTP '+r.status);
    res.writeHead(r.status,Object.fromEntries(r.headers));
    if(r.body)Readable.fromWeb(r.body).pipe(res);else res.end();
  } catch(error) {
    errors.push(error.message);
    res.writeHead(500);res.end();
  }
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const origin='http://127.0.0.1:'+server.address().port;
let browser,page;
try {
  browser=await chromium.launch({channel:'chrome',headless:true});
  const context=await browser.newContext({acceptDownloads:true,reducedMotion:'reduce',serviceWorkers:'block'});
  await context.route('**/*',route=>{
    if(new URL(route.request().url()).origin===origin)return route.continue();
    errors.push('Unexpected external request');return route.abort();
  });
  page=await context.newPage();
  page.setDefaultTimeout(20000);
  page.on('pageerror',error=>errors.push(error.message));
  const el=s=>page.locator(s);
  const click=s=>el(s).click();
  const download=async trigger=>{
    const [d]=await Promise.all([page.waitForEvent('download'),trigger()]);
    assert.match(d.suggestedFilename(),/\.xlsx$/i);
    const data=readFileSync(await d.path());
    assert.equal(data.subarray(0,2).toString(),'PK');
    await d.delete();
    return data;
  };
  const run=async()=>{
    await click('#uploadBtn');
    await el('#resultStage').waitFor();
  };
  const upload=async label=>{
    const row=fixture(label);
    await el('#fileInput').setInputFiles(workbook(row.payload.filename,Buffer.from(row.data,'base64')));
    await run();
    assert.equal(await el('#resultBody .res-row').count(),row.upload.count);
  };
  const en01=async()=>{
    await el('#formChoices button').filter({hasText:'EN01'}).click();
    await run();
  };
  const totals=async()=>{
    await el('#costSummary [data-export]:enabled').waitFor();
    const out=[];
    for(const name of ['cost','price','best','bid']){
      const text=await el('#costSummary [data-sum="'+name+'"]').innerText();
      const amount=Math.round(Number(text.replaceAll(',',''))*100);
      assert(Number.isSafeInteger(amount)&&amount>0);
      out.push(amount);
    }
    return out;
  };
  await page.goto(origin);
  await el('#username').fill('demo');
  await el('#password').fill(password);
  await click('#submit');
  await click('.nav [data-view="inquiry"]');
  await el('#liveRFQ:enabled').uncheck();
  assert(!await el('#allowCategory').isChecked());

  await upload('ordinary');
  const multi=await el('#resultBody .res-row').first().innerText();
  for(const ccy of ['CNY','EUR','USD'])assert(multi.includes(ccy));
  assert.equal(await el('#resultBody .res-row.none').count(),1);
  assert(await el('#downloadFilled').isHidden());
  await download(()=>click('#downloadDraft'));
  await click('#resetInquiry');
  await upload('equipment');
  const draft=await download(()=>click('#downloadDraft'));
  const direct=await download(()=>click('#downloadFilled'));
  inspect(direct,"assert openpyxl.load_workbook(BytesIO(data))['设备表']['F3'].value==47800");
  const edited=workbook('设备表_核价草稿.xlsx',inspect(draft,'sys.stdout.buffer.write(edit(data))'));
  const filled=await download(()=>el('#draftUploadInput').setInputFiles(edited));
  inspect(filled,'check_clean(data)');
  await click('#resetInquiry');
  const independent=await download(()=>el('#standaloneDraftInput').setInputFiles(edited));
  inspect(independent,'check_clean(data)');
  assert.equal(requests.length,0);
  console.log('PASS browser: multiple currencies, equipment, original, edits, batch and standalone clean fill');

  await en01();
  const original=await totals();
  const save=async name=>{
    await el('.plan-save input').fill(name);
    await click('.plan-save button');
    await el('#planLibrary tbody tr').filter({hasText:name}).waitFor();
  };
  await save('Baseline');
  const margin=el('#costSummary [data-rate="5"]');
  await margin.fill(String(Number(await margin.inputValue())+1));
  const changed=await totals();
  assert.notEqual(changed[1],original[1]);
  await save('Revised');
  verifyTotal(await download(()=>click('#downloadFilled')),changed,false);
  const planButton=name=>el('#planLibrary button').filter({hasText:name});
  await planButton('参数差异').click();
  await el('#planLibrary .plan-diff table').waitFor();
  assert.match(await el('#planLibrary .plan-diff').innerText(),/毛利/);
  await page.reload();
  await click('.nav [data-view="inquiry"]');
  await click('#planLibrary summary');
  await el('#planLibrary tbody tr').filter({hasText:'Baseline'}).getByText('载入').click();
  assert.deepEqual(await totals(),original);
  await download(()=>click('#downloadDraft'));
  verifyTotal(await download(()=>click('#downloadFilled')),original,false);
  await click('#planLibrary summary');
  for (const name of ['Revised','Baseline']) {
    const row=el('#planLibrary tbody tr').filter({hasText:name});
    page.once('dialog',d=>d.accept());
    await row.getByText('删除').click();
    await row.waitFor({state:'detached'});
  }
  assert.equal(await planButton('删除').count(),0);
  assert.equal(requests.length,0);
  console.log('PASS browser: preset RFQ, cost and FCA totals, save, compare, reload, restore, re-export, delete');

  await click('#resetInquiry');
  replay=fixture('partial').calls[0];
  await el('#liveRFQ:enabled').check();
  await en01();
  await el('#costSummary').filter({hasText:'暂不计算总价'}).waitFor();
  assert.equal(await el('#resultBody .res-row.none').count(),1);
  assert.equal(requests.length,1);
  assert.deepEqual(requests[0],[{role:'system',content:replay.system},{role:'user',content:[{type:'text',text:replay.user}]}]);
  await download(()=>click('#downloadFilled'));
  replay=null;
  await click('.nav [data-view="data"]');
  await click('#maskToggleWrap');
  await el('#maskToggleWrap.on').waitFor();
  await click('.nav [data-view="inquiry"]');
  await el('#liveRFQ:enabled').uncheck();
  assert(await el('#allowCategory').isDisabled());
  assert(await el('#planLibrary').isHidden());
  await en01();
  const masked=await totals();
  assert.notEqual(masked[1],original[1]);
  assert(await el('.plan-save').isHidden());
  assert.doesNotMatch(await el('#resultBody').innerText(),/Q-\d{4}/);
  verifyTotal(await download(()=>click('#downloadFilled')),masked,true);
  assert.equal(requests.length,1);
  await click('.nav [data-view="data"]');
  await click('#maskToggleWrap');
  await el('#maskToggleWrap.on').waitFor({state:'hidden'});
  await click('.nav [data-view="inquiry"]');
  await el('#allowCategory:enabled').check();
  replay=fixture('classify').calls[0];
  await upload('classify');
  assert.equal(requests.length,2);
  assert.deepEqual(requests[1],[{role:'system',content:replay.system},{role:'user',content:[{type:'text',text:replay.user}]}]);
  assert.equal(await el('#resultBody .res-row.none').count(),0);
  console.log('PASS browser: opt-in classification');
  replay=null;
  await click('#resetInquiry');
  await el('#allowCategory:enabled').uncheck();
  for (const form of ['CN01','CN02','EN02']) {
    await el('#formChoices button').filter({hasText:form}).click();
    await run();
    const prices=await totals();
    verifyTotal(await download(()=>click('#downloadFilled')),prices,false);
    console.log('PASS browser: workbook totals and references',form);
    await click('#resetInquiry');
  }
  assert.equal(requests.length,2);
  assert.deepEqual(errors,[]);
  console.log('PASS browser: partial model replay, masked RFQ, prices and source isolation');
} catch (error) {
  if (page&&!page.isClosed())console.error('Page feedback',await page.locator('#toasts, #costSummary .cost-message').allTextContents(),errors);
  throw error;
} finally {
  await browser?.close();
  server.closeAllConnections();server.close();
}
