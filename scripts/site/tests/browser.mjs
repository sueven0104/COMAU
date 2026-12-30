// Test the actual packaged Worker over loopback, including the login barrier,
// browser CPython, streaming and source drill-down. No cloud keys or real calls.
import {createRequire} from 'node:module';
import {createServer} from 'node:http';
import {Readable} from 'node:stream';
import {createHmac,randomBytes} from 'node:crypto';
import assert from 'node:assert/strict';
import worker from '../dist/server/index.js';
const {chromium}=createRequire(import.meta.url)('playwright');
const key=randomBytes(32).toString('hex'),password=randomBytes(18).toString('base64url');
const env={QUOTEINTEL_SESSION_SECRET:key,QUOTEINTEL_LOGIN_VERIFY:createHmac('sha256',key).update('login:demo:'+password).digest('hex'),
  QUOTES_BASE_URL:'https://mock.openai.azure.com/openai/v1',QUOTES_API_KEY:'mock',QUOTES_TEXT_MODEL:'test-model'};
const requests=[];
globalThis.fetch=async (url,options)=>{
  assert.equal(url,'https://mock.openai.azure.com/openai/v1/chat/completions');
  const p=JSON.parse(options.body);
  const input=p.messages[1].content;
  requests.push(p);
  if(p.stream){
    const chunks=['**弧焊**','模拟流式回答。'];
    const sse=chunks.map(content=>'data: '+JSON.stringify({choices:[{delta:{content}}]})+'\r\n\r\n').join('')+'data: [DONE]\r\n\r\n';
    return new Response(sse,{headers:{'content-type':'text/event-stream'}});
  }
  const result=input[0].text.startsWith('今天是')?{categories:['Arc Welding'],purchase_type:'不限',metrics:['table']}:
    {matched:Array.from({length:24},(_,i)=>i+1)};
  return Response.json({choices:[{message:{content:JSON.stringify(result)}}]});
};
const server=createServer(async(req,res)=>{
  try {
    const init={method:req.method,headers:new Headers(req.headers)};
    if(req.method==='POST')Object.assign(init,{body:Readable.toWeb(req),duplex:'half'});
    const r=await worker.fetch(new Request(origin+req.url,init),env);
    if(r.status>=400) console.log(req.url,r.status);
    res.writeHead(r.status,Object.fromEntries(r.headers));
    if(r.body)Readable.fromWeb(r.body).pipe(res);else res.end();
  }catch(e){console.error(e.message);res.writeHead(500);res.end();}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const origin='http://127.0.0.1:'+server.address().port;
let browser;
try{
  browser=await chromium.launch({channel:'chrome',headless:true});
  const page=await browser.newPage({reducedMotion:'reduce'});
  page.setDefaultTimeout(18000);
  page.on('pageerror',err=>console.log('Page error',err.message.slice(0,350)));
  page.on('console',m=>console.log('Browser',m.text().slice(0,250)));
  page.on('requestfailed',req=>console.log('failed',req.url(),req.failure()?.errorText));
  const get=selector=>page.locator(selector).first();
  for (const path of ['/engine/demo.db','/engine/modules.json','/api/ai/query','/data/items.json'])
    assert.equal((await page.request.get(origin+path)).status(),401);
  await page.goto(origin);
  await get('#username').fill('demo');
  await get('#password').fill(password);
  await get('#submit').click();
  await get('textarea').waitFor();
  async function ask(question) {
    await get('textarea').fill(question);
    await get('textarea').press('Enter');
    await get('.qi-step').filter({hasText:'回答完成'}).waitFor();
    return get('.qi-copy').innerText();
  }
  assert.match(await ask('弧焊明细'),/共 28 条/);
  assert.equal(await page.locator('.qi-copy tbody tr').count(),24);
  await get('.col-src [data-src="0"]').click();
  await get('.excerpt mark').waitFor();
  await get('[data-act="fresh"]').click();
  assert.match(await ask('弧焊'),/模拟流式回答/);
  assert.equal(requests.length,3);
  assert.equal(requests[0].messages[1].content[0].text.split('\n').at(-1),'弧焊');
  assert.match(requests[1].messages[1].content[0].text,/品类.*Arc Welding/);
  assert.match(requests[2].messages[1].content,/命中 28 条/);
  await get('[data-act="raw"]').click();
  await get('.qi-copy').filter({hasText:'共 28 条'}).waitFor();
  const query=payload=>page.evaluate(async payload=>{
    const response=await window.roadshow.request('/api/chat',{method:'POST',body:JSON.stringify(payload)});
    return response.json();
  },payload);
  assert.equal((await query({question:'弧焊明细',page:1})).citations.length,4);
  assert.equal((await query({question:'弧焊供应商'})).kind,'supplier_contacts');
  assert.equal((await query({question:'FDS'})).matched_count,0);
  await page.evaluate(()=>window.roadshow.request('/api/masking',{method:'POST',body:'{"enabled":true}'}).then(r=>r.json()));
  const masked=await query({question:'弧焊'});
  assert(masked.masked&&masked.matched_count===28&&masked.citations.every(c=>!c.source_path));
  assert(!requests.slice(3).some(p=>JSON.stringify(p).includes('岚序焊装')));
  console.log('PASS login, engine, exact, preview, AI, raw, pagination, directory, ambiguity, masking');
}finally{await browser?.close();server.closeAllConnections();server.close();}
