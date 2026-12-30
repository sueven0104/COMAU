// A single worker per tab keeps local raw_id, directory pages and masking state
// together. Return the same JSON and event stream used by the FastAPI client.
window.quoteEngine = (()=>{
  let worker, ready = false;
  const jobs = [];
  const encoder = new TextEncoder();
  const aborted = () => new DOMException('查询已取消','AbortError');
  function reset(reason=aborted()) {
    worker?.terminate();
    worker = null;
    ready = false;
    for (const job of jobs.splice(0)) {
      job.cleanup();
      job.fail(reason);
    }
  }
  function start() {
    if (worker) return;
    worker = new Worker('/static/python-worker.js');
    worker.onerror = () => reset(Error('无法加载查询组件，请刷新页面。'));
    worker.onmessage = ({data:{kind,data}}) => {
      if (data.expired) { reset(); location.replace('/'); return; }
      if (kind === 'ready') { ready = true; return; }
      if (kind === 'failed') { reset(Error(data.message)); return; }
      const current = jobs[0];
      if (!current) return;
      if (kind === 'done' || kind === 'error') {
        jobs.shift();
        current.cleanup();
      }
      current.emit(kind,data);
    };
  }
  function request(body,stream,signal) {
    signal?.throwIfAborted();
    start();
    let controller,resolve,reject;
    const result = stream
      ? new Response(new ReadableStream({
          start(value){ controller = value; },
          cancel(){ if (jobs.includes(job)) reset(); }
        }),{headers:{'Content-Type':'text/event-stream; charset=utf-8'}})
      : new Promise((ok,fail)=>{ resolve=ok;reject=fail; });
    const abort=()=>reset();
    const job = {
      cleanup(){signal?.removeEventListener('abort',abort);},
      fail(error){if(stream)controller.error(error);else reject(error);},
      emit(kind,data){
        if (stream) {
          controller.enqueue(encoder.encode('event: '+kind+'\ndata: '+JSON.stringify(data)+'\n\n'));
          if (kind==='done'||kind==='error') controller.close();
        } else if (kind==='done') resolve(body.workbook ? data : Response.json(data));
        else if (kind==='error') reject(Error(data.message));
      }
    };
    jobs.push(job);
    signal?.addEventListener('abort',abort,{once:true});
    if (!ready) job.emit('meta',{phase:'正在加载路演查询库',masked:body.masked});
    worker.postMessage(body,body.bytes ? [body.bytes] : []);
    return result;
  }
  // Start in the background; do not hold up the page or the workbook tools.
  quoteAI.ready.then(allowed=>{ if (allowed && !worker) start(); });
  const workbook=(action,payload,bytes,signal)=>request({workbook:action,payload,bytes},false,signal);
  return {request,reset,workbook};
})();
