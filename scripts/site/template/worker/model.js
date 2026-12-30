// All operations have fixed prompts and use the same Azure deployment as the desktop demo.
const errorResponse=(detail,status=400)=>Response.json({detail},{status,headers:{'Cache-Control':'no-store'}});
class ModelFailure extends Error {
  constructor(kind){super(kind);this.kind=kind}
}
function modelEndpoint(env){
  if(!env.QUOTES_API_KEY||!env.QUOTES_TEXT_MODEL||!env.QUOTES_BASE_URL)throw new ModelFailure('config');
  const url=new URL(env.QUOTES_BASE_URL.replace(/\/+$/,'')+'/chat/completions');
  if(url.protocol!=='https:'||!url.hostname.endsWith('.openai.azure.com')||url.pathname!=='/openai/v1/chat/completions'||url.search||url.username||url.password)throw new ModelFailure('config');
  return url.href;
}
