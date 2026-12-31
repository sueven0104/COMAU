// Self-host the pinned CPython runtime. Only the verified demo and query
// modules are packaged. No directory walk outside engine/app or external CDN.
import {readFileSync, readdirSync, existsSync, copyFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {gzipSync} from 'node:zlib';
const dir='node_modules/pyodide/';
const {version}=JSON.parse(readFileSync(dir+'package.json'));
const sqlite=JSON.parse(readFileSync(dir+'pyodide-lock.json')).packages.sqlite3;
export function prepareSQLite(){
  const wheel='vendor/'+sqlite.file_name;
  const valid=file=>createHash('sha256').update(readFileSync(file)).digest('hex')===sqlite.sha256;
  if(!valid(wheel))throw Error('SQLite wheel does not match the locked Pyodide build');
  if(!existsSync(dir+sqlite.file_name)||!valid(dir+sqlite.file_name)) copyFileSync(wheel,dir+sqlite.file_name);
}
export function bundlePython(assets){
  prepareSQLite();
  const add=(path,type,data)=>{assets[path]=[type,gzipSync(data,{level:9}).toString('base64')]};
  for(const name of ['pyodide.js','pyodide.asm.js','pyodide.asm.wasm','python_stdlib.zip','pyodide-lock.json',sqlite.file_name]){
    const type=name.endsWith('.js')?'text/javascript':name.endsWith('.wasm')?'application/wasm':name.endsWith('.json')?'application/json':'application/octet-stream';
    add('/runtime/'+version+'/'+name,type,readFileSync(dir+name));
  }
  const modules={'bridge.py':readFileSync('engine/bridge.py','utf8'),
    'workbooks.py':readFileSync('engine/workbooks.py','utf8')};
  add('/engine/spreadsheets.zip','application/zip',readFileSync('engine/spreadsheets.zip'));
  for(const file of readdirSync('engine/app',{recursive:true}).sort()){
    if(!/^(?:query\/|ingestion\/|matching\/|export\/|demo\/|cost\/)?[a-z_][a-z0-9_]*\.py$/.test(file))continue;
    modules['app/'+file]=readFileSync('engine/app/'+file,'utf8');
  }
  if(!modules['app/query/chat.py']||!readFileSync('public/static/python-worker.js','utf8').includes('/runtime/'+version+'/'))throw Error('Query engine and runtime mismatch');
  add('/engine/modules.json','application/json',Buffer.from(JSON.stringify(modules)));
  add('/engine/demo.db','application/octet-stream',readFileSync('engine/demo.db'));
}
