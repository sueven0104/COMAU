function assetStream(encoded){
  const raw=atob(encoded);
  const buffer=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)buffer[i]=raw.charCodeAt(i);
  return new Response(buffer).body.pipeThrough(new DecompressionStream('gzip'));
}
async function loadAsset(file){
  return new Response(assetStream(ASSETS[file][1])).json();
}
function asset(request,path){
  if(request.method!=='GET'&&request.method!=='HEAD')return new Response(null,{status:405});
  if(path==='/')path='/index.html';
  if(!Object.hasOwn(ASSETS,path))return new Response('Not found',{status:404});
  const [type,encoded]=ASSETS[path];
  const headers={'Content-Type':type,'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'};
  // Cache only versioned, generic runtime packages. The database and application
  // code always go through session checks and are never stored in the HTTP cache.
  if(path.startsWith('/runtime/'))headers['Cache-Control']='private, max-age=31536000, immutable';
  if(path==='/static/python-worker.js')headers['Content-Security-Policy']="default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'";
  if(path==='/index.html')headers['Content-Security-Policy']="default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; form-action 'none'";
  return new Response(request.method==='HEAD'?null:assetStream(encoded),{headers});
}
