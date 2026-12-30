// The Python engine chooses each step. Keep the model endpoint, credentials
// and system messages on the server. Never accept arbitrary system messages.
const stepPatterns = {
  intent: /^今天是\d{4}-\d{2}-\d{2}。\n[\s\S]+$/,
  expand: /^关键词：.+\n问题：/s,
  category: /^品类列表：.+\n问题：/s,
  review: /^问题：.+\n采购对象：[^\n]+\n\[\{"row": 1,/s,
  answer: /^问题：.+\n采购对象：[^\n]+\n统计：.+\n表格最多 8 行。\n检索结果（/s,
};
function intentSystem(vocab) {
  if (typeof vocab !== 'string') return null;
  const parts = /^品类：([^\n]+)\n供应商：([^\n]*)\n项目：([^\n]*)$/.exec(vocab);
  if (!parts || parts[1] !== VOCABULARY.categories.join('、')) return null;
  for (const [text,values,alias] of [
    [parts[2],VOCABULARY.suppliers,/^供应商【[0-9a-f]{12}】$/],
    [parts[3],VOCABULARY.projects,/^项目【[0-9a-f]{12}】$/]
  ]) {
    if (text !== values.join('、') && text && !text.split('、').every(s => alias.test(s))) return null;
  }
  return PROMPTS.intent.replace('{vocab}', () => vocab);
}
async function queryStep(context, body) {
  const {op,user,vocab} = body;
  if (typeof op !== 'string' || typeof user !== 'string') return errorResponse('请核对查询步骤。');
  const workbook = Object.hasOwn(BOOK_PROMPTS,op);
  if (workbook ? !validWorkbookRequest(op,user) : !requestMatches(op,user)) return errorResponse('请核对查询步骤。');
  const system = workbook ? BOOK_PROMPTS[op] : op === 'intent' ? intentSystem(vocab) : PROMPTS[op];
  if (!system) return errorResponse('路演词表已变更，请刷新页面。');
  const {env,signal} = context;
  const stream = op === 'answer';
  const content = stream ? user : [{type:'text',text:user}];
  const payload = {model:env.QUOTES_TEXT_MODEL,reasoning_effort:'none',temperature:0,
    messages:[{role:'system',content:system},{role:'user',content}]};
  if (stream) payload.stream = true;
  const response = await fetch(modelEndpoint(env), {
    method:'POST',redirect:'error',signal,
    headers:{'Content-Type':'application/json',Authorization:'Bearer '+env.QUOTES_API_KEY},
    body:JSON.stringify(payload)
  });
  if (!response.ok) {
    await response.body?.cancel();
    throw new ModelFailure('provider-'+response.status);
  }
  if (stream) {
    return new Response(response.body,{headers:{
      'Content-Type':'text/event-stream; charset=utf-8','Cache-Control':'no-store, no-transform'
    }});
  }
  const result = await response.json();
  const text = result.choices?.[0]?.message?.content;
  if (typeof text !== 'string') throw new ModelFailure('format');
  return Response.json({text,model:env.QUOTES_TEXT_MODEL,tokens:result.usage?.total_tokens},{headers:sessionHeaders});
}
function requestMatches(op,user) {
  if (!Object.hasOwn(stepPatterns,op) || typeof user !== 'string' ||
      user.length > (op === 'review' || op === 'answer' ? 24000 : 6000)) return false;
  return stepPatterns[op].test(user);
}

function validWorkbookRequest(op,user) {
  try {
    if (op==='rfq') {
      const request = JSON.stringify(JSON.parse(user));
      return Object.values(RFQ).some(({catalog,requests})=>request===JSON.stringify({catalog,requests}));
    }
    // The opt-in classifier only handles unknown product descriptions.
    if (op!=='classify') return false;
    const [first,rest]=user.split('\n设备列表：');
    if (!first.startsWith('品类列表：') || !rest) return false;
    const categories=first.slice(5).split(',');
    if (!categories.length || !categories.every(c=>VOCABULARY.categories.includes(c))) return false;
    const rows=JSON.parse(rest);
    return Array.isArray(rows)&&rows.length>0&&rows.length<=20&&rows.every((row,i)=>
      row.id===i+1 && Object.keys(row).length===2 && typeof row.text==='string' &&
      row.text.length<=500 && !/@|1[3-9]\d{9}/.test(row.text));
  } catch { return false; }
}
