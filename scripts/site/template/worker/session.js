// The only public page is the self-contained login screen. Sessions use a host-only cookie.
const ttl=12*60*60;
const cookieName='__Host-qi_session';
const enc=new TextEncoder();
const toHex=buf=>Array.from(new Uint8Array(buf),x=>x.toString(16).padStart(2,'0')).join('');
const fromHex=hex=>Uint8Array.from(hex.match(/../g),x=>Number.parseInt(x,16));
const sessionHeaders={'Cache-Control':'private, no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'};
function keyFor(env){
  return crypto.subtle.importKey('raw',enc.encode(env.QUOTEINTEL_SESSION_SECRET),{name:'HMAC',hash:'SHA-256'},false,['sign','verify']);
}
function checkOrigin(req){
  const origin=req.headers.get('Origin');
  return req.method==='POST'&&req.headers.get('X-QuoteIntel')==='roadshow'&&req.headers.get('Content-Type')?.toLowerCase().startsWith('application/json')&&
    req.headers.get('Sec-Fetch-Site')!=='cross-site'&&(!origin||origin===new URL(req.url).origin);
}
function welcome(){
  return new Response(LOGIN,{headers:{...sessionHeaders,'Content-Type':'text/html; charset=utf-8',
    'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'self'"}});
}
function applySession(value,age){
  return Response.json({ok:true},{headers:{...sessionHeaders,'Set-Cookie':cookieName+'='+value+'; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age='+age}});
}
async function login(req,env){
  if(!checkOrigin(req))return errorResponse('请从本站登录。',403);
  let input;
  try{input=await readBody(req)}catch{return errorResponse('请填写账号和密码。')}
  if(typeof input?.username!=='string'||typeof input.password!=='string'||input.username.length>64||input.password.length>200)return errorResponse('账号或密码不正确。',401);
  const key=await keyFor(env);
  const valid=await crypto.subtle.verify('HMAC',key,fromHex(env.QUOTEINTEL_LOGIN_VERIFY),enc.encode('login:'+input.username.trim()+':'+input.password));
  if(!valid||input.username.trim()!=='demo')return errorResponse('账号或密码不正确。',401);
  const data=(Math.floor(Date.now()/1000)+ttl)+'.'+toHex(crypto.getRandomValues(new Uint8Array(16)));
  const sig=await crypto.subtle.sign('HMAC',key,enc.encode('session:'+data));
  return applySession(data+'.'+toHex(sig),ttl);
}
async function signedIn(req,env){
  const cookie=(req.headers.get('Cookie')||'').split(';').map(c=>c.trim()).find(c=>c.startsWith(cookieName+'='));
  if(!cookie)return false;
  const value=cookie.slice(cookieName.length+1);
  if(!/^\d{10}\.[a-f0-9]{32}\.[a-f0-9]{64}$/.test(value))return false;
  const [expiry,nonce,signature]=value.split('.');
  if(Number(expiry)<=Date.now()/1000)return false;
  return crypto.subtle.verify('HMAC',await keyFor(env),fromHex(signature),enc.encode('session:'+expiry+'.'+nonce));
}
