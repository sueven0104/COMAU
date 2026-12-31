import {mkdirSync,readFileSync,writeFileSync,readdirSync,copyFileSync} from 'node:fs';
import {login} from './login.mjs';
import {gzipSync} from 'node:zlib';
import {extname} from 'node:path';
import {bundlePython} from './python.mjs';
const assets={};
const types={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8','.json':'application/json; charset=utf-8','.png':'image/png','.svg':'image/svg+xml','.txt':'text/plain; charset=utf-8','.pdf':'application/pdf','.msg':'application/vnd.ms-outlook','.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'};
types['.webp']='image/webp';
function walk(dir=''){
  for(const f of readdirSync('public'+dir,{withFileTypes:true})){
    const path=dir+'/'+f.name;
    if(f.isDirectory())walk(path);
    else{
      if(!f.isFile()||!types[extname(path)]||!/^\/(?:index.html$|data\/|static\/)/.test(path))throw Error('Unrecognized asset '+path);
      const data=readFileSync('public'+path);
      assets[path]=[types[extname(path)],gzipSync(data,{level:9}).toString('base64')];
    }
  }
}
walk();
// Let the signed-in page resume the light trails without exposing a new
// public route. The initial, self-contained login page inlines this script.
assets['/login-assets/tunnel.js']=[types['.js'],gzipSync(readFileSync('login/tunnel.js'),{level:9}).toString('base64')];
bundlePython(assets);
const constants=['prompts','vocabulary','book_prompts'].map(name=>'const '+name.toUpperCase()+'='+readFileSync('engine/'+name+'.json','utf8')+';');
const modules=['assets','session','model','query','index'].map(k=>readFileSync('worker/'+k+'.js','utf8'));
const worker=[...constants,'const LOGIN='+JSON.stringify(await login())+';','const ASSETS='+JSON.stringify(assets)+';','const RFQ='+readFileSync('worker/rfq.json','utf8')+';',...modules].join('\n');
mkdirSync('dist/server',{recursive:true});mkdirSync('dist/.openai',{recursive:true});
writeFileSync('dist/server/index.js',worker);
copyFileSync('.openai/hosting.json','dist/.openai/hosting.json');
console.log(Object.keys(assets).length+' assets, '+gzipSync(worker).length+' bytes compressed');
