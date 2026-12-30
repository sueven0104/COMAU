async function readBody(req){
  const stream=req.body?.getReader();
  if(!stream)throw Error();
  const decoder=new TextDecoder();let size=0,buf='';
  while(true){
    const {done,value}=await stream.read();
    if(done)break;
    size+=value.length;
    if(size>65536){await stream.cancel();throw Error()}
    buf+=decoder.decode(value,{stream:true});
  }
  return JSON.parse(buf+decoder.decode());
}
export default {
  async fetch(req,env){
    const url=new URL(req.url);
    let path;
    try{path=decodeURIComponent(url.pathname)}catch{return errorResponse('路径无效')}
    if(!env.QUOTEINTEL_SESSION_SECRET||!env.QUOTEINTEL_LOGIN_VERIFY)return errorResponse('登录配置未就绪，请稍后刷新。',503);
    if(path==='/api/login')return login(req,env);
    if(path==='/api/logout')return checkOrigin(req)?applySession('',0):errorResponse('请从本站退出。',403);
    if(!(await signedIn(req,env))){
      if((path==='/'||path==='/index.html')&&req.method==='GET')return welcome();
      return errorResponse('请登录路演系统。',401);
    }
    if(!path.startsWith('/api/'))return asset(req,path);
    if(path==='/api/ai/status'&&req.method==='GET')return Response.json({allowed:true,signedIn:true},{headers:sessionHeaders});
    if(path!=='/api/ai/query')return errorResponse('未找到此接口',404);
    if(!checkOrigin(req))return errorResponse('请从路演页面发起请求。',403);
    let body;try{body=await readBody(req)}catch{return errorResponse('请求格式有误。')}
    if(!body||typeof body!=='object')return errorResponse('请核对查询内容。');
    const stop=new AbortController(),cancel=()=>stop.abort();
    req.signal?.addEventListener('abort',cancel,{once:true});
    const ctx={env,signal:stop.signal,cancel,tokens:null};
    try{
      return await queryStep(ctx,body);
    }catch(e){return Response.json({detail:'模型暂时无法确认，请稍后重试。',code:e instanceof ModelFailure?e.kind:'internal'},{status:503,headers:{'Cache-Control':'no-store'}})}
  }
};
