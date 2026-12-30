// A persistent, per-tab CPython interpreter owns SQL filters, aliases, pagination
// and the raw-candidate cache. No query runs on the UI thread.
'use strict';
const runtime = '/runtime/0.28.3/';
const endpoint = '/api/ai/query';
const headers = {'Content-Type':'application/json','X-QuoteIntel':'roadshow'};
let runtimePy, bookHandler, ask, pendingAnswer, model, sessionExpired = false;
const post = (kind,data) => postMessage({kind,data});
self.progress = (kind,json) => {
  const data = JSON.parse(json);
  if (kind !== 'delta' || data.text) post(kind,data);
};
self.modelCall = (op,system,user) => {
  const payload = {op,user};
  if (op === 'intent') payload.vocab = system.slice(system.lastIndexOf('\n品类：')+1);
  // The final model call is the last step in chat.answer_question. Send its
  // exact prompt asynchronously so the application can paint every chunk.
  if (op === 'answer') {
    pendingAnswer = payload;
    return '';
  }
  const phases = {intent:'AI 解析采购条件',expand:'扩展检索关键词',category:'复核品类',review:'AI 复核候选'};
  post('meta',{phase:phases[op]});
  // The local client is synchronous. Blocking XHR is confined to this worker.
  const request = new XMLHttpRequest();
  request.open('POST',endpoint,false);
  for (const [name,value] of Object.entries(headers)) request.setRequestHeader(name,value);
  request.send(JSON.stringify(payload));
  if (request.status === 401) sessionExpired = true;
  if (request.status !== 200) throw Error('模型请求失败');
  const result = JSON.parse(request.responseText);
  model = result.model;
  if (op==='rfq' && Number.isSafeInteger(result.tokens)) {
    try { return JSON.stringify({...JSON.parse(result.text),tokens:result.tokens}); }
    catch { /* parse_json_loose handles fenced JSON too */ }
  }
  return result.text;
};
async function answerStream(payload) {
  const response = await fetch(endpoint,{method:'POST',headers,body:JSON.stringify(payload)});
  if (response.status === 401) sessionExpired = true;
  if (!response.ok) throw Error('回答请求失败');
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let text = '', buffer = '', complete = false;
  try {
    while (true) {
      const {value,done} = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data:')) continue;
        const value = line.slice(5).trim();
        if (value === '[DONE]') { complete = true; break; }
        const chunk = JSON.parse(value);
        if (chunk.error) throw Error('回答中断');
        const piece = chunk.choices?.[0]?.delta?.content;
        if (piece) { text += piece; post('delta',{text:piece}); }
      }
    }
  } finally {
    reader.releaseLock();
  }
  if (!complete || !text) throw Error('回答中断');
  return text;
}
async function resource(path,type) {
  const response = await fetch(path,{cache:'no-store'});
  if (response.status === 401) sessionExpired = true;
  if (!response.ok) throw Error('查询文件不可用');
  return response[type]();
}
async function initialize() {
  importScripts(runtime+'pyodide.js');
  const [py,modules,db] = await Promise.all([
    loadPyodide({indexURL:new URL(runtime,self.location.href).href,packages:['sqlite3']}),
    resource('/engine/modules.json','json'),resource('/engine/demo.db','arrayBuffer')
  ]);
  for (const [file,code] of Object.entries(modules)) {
    const path = '/engine/'+file;
    py.FS.mkdirTree(path.slice(0,path.lastIndexOf('/')));
    py.FS.writeFile(path,code);
  }
  py.FS.writeFile('/engine/demo.db',new Uint8Array(db));
  runtimePy = py;
  ask = py.runPython(`
import sys
sys.path.insert(0, '/engine')
from bridge import ask
from app.routes import get_conn
get_conn()
ask
`);
}
async function handle(body) {
  pendingAnswer = null;
  model = null;
  try {
    if (body.workbook) {
      const data=await runWorkbook(body);
      if (sessionExpired) throw Error();
      postMessage({kind:'done',data},data.bytes ? [data.bytes.buffer] : []);
      return;
    }
    const result = JSON.parse(ask(JSON.stringify(body)));
    if (sessionExpired) throw Error();
    if (pendingAnswer) result.answer = await answerStream(pendingAnswer);
    if (model) result.model = model;
    post('done',result);
  } catch (error) {
    if (body.workbook) {
      const detail=String(error).match(/(?:ValueError|BadZipFile): ([^\r\n]+)/)?.[1];
      post('error',{expired:sessionExpired,message:detail||'无法处理工作簿，请检查 Excel 格式并重试。'});
      return;
    }
    const stale = String(error).includes('检索范围已过期');
    post('error',{expired:sessionExpired,message:stale?'检索范围已过期或脱敏设置已变化，请重新提问。':'查询暂时失败，请重试。'});
  }
}
let queue = initialize().then(()=>post('ready',{})).catch(()=>{
  post('failed',{expired:sessionExpired,message:'查询组件加载失败，请刷新页面后重试。'});
});
self.onmessage = e => { queue = queue.then(()=>handle(e.data)); };

async function runWorkbook({workbook,payload,bytes}) {
  const py=runtimePy;
  if (!bookHandler) {
    const library=await resource('/engine/spreadsheets.zip','arrayBuffer');
    py.FS.writeFile('/engine/spreadsheets.zip',new Uint8Array(library));
    bookHandler=py.runPython(`
sys.path.insert(0, '/engine/spreadsheets.zip')
from workbooks import handle
handle
`);
  }
  const input='/tmp/upload.xlsx', output='/tmp/output.xlsx';
  try {
    if (bytes) py.FS.writeFile(input,new Uint8Array(bytes));
    const data=JSON.parse(bookHandler(workbook,JSON.stringify(payload)));
    if (data.headers) data.bytes=py.FS.readFile(output);
    return data;
  } finally {
    for (const path of [input,output]) if (py.FS.analyzePath(path).exists) py.FS.unlink(path);
  }
}
