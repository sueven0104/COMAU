// Transport, session storage and browser download URLs only. The Python worker
// owns matching, pricing, drafts, references, raw records and plan comparisons.
window.roadshow=(()=>{
  const cache=new Map(), files=new Map();
  const load=path=>{
    if(!cache.has(path))cache.set(path,fetch('/data/'+path).then(r=>{
      if(!r.ok)throw Error('未能读取模拟数据，请刷新页面后重试。');
      return r.json();
    }).catch(e=>{cache.delete(path);throw e;}));
    return cache.get(path);
  };
  let masked=false, active=null, epoch=0, bundle='';
  const prefix=()=> 'samples/'+(masked?'masked/':'');
  const source=name=>files.get(name)||'';
  const sample=name=>{
    if(!/^forms-[1-4]$/.test(name))throw Error('请选择主机厂模拟空表');
    return load(prefix()+name+'.json');
  };
  function release(keepBatch){
    if(keepBatch && keepBatch===active?.batch_id)return;
    epoch++;
    if(active){
      URL.revokeObjectURL(active.draft);
      if(active.filled)URL.revokeObjectURL(active.filled);
    }
    active=null;
  }
  function current(id){
    if(!id||id!==active?.batch_id)throw Error('当前清单已变更，请重新匹配。');
    return active;
  }
  const draftName=batch=>current(batch).name;
  const path=url=>{
    const orig=url.match(/^\/api\/demo\/(forms|inquiry)\/(\d+)$/);
    if(orig)return '/data/samples/'+orig[1]+'-'+orig[2]+'.xlsx';
    const book=url.match(/^\/api\/inquiry\/([^/]+)\/(draft|filled)\.xlsx$/);
    if(book && current(book[1])[book[2]])return active[book[2]];
    throw Error('未找到当前文件，请重新匹配。');
  };
  async function workbook(action,params={},file){
    if(file?.size>20*1024*1024)throw Error('清单或草稿超过 20 MB，请拆分后重试。');
    return quoteEngine.workbook(action,{...params,filename:file?.name,masked},file?await file.arrayBuffer():null);
  }
  const urlOf=out=>URL.createObjectURL(new Blob([out.bytes],{type:out.headers['Content-Type']}));
  async function upload(file,restore=false){
    release();
    const ticket=epoch;
    const live=!restore&&await quoteAI.ready&&document.querySelector('#liveRFQ').checked;
    const allowCategory=!restore&&!masked&&document.querySelector('#allowCategory').checked;
    const result=await workbook('upload',{live,allowCategory},file);
    const {batch_id,form}=result;
    const draft=await workbook('draft',{batch_id});
    const filled=form?.equipment?await workbook('filled',{batch_id}):null;
    if(ticket!==epoch)throw Error('已切换清单，请重新匹配。');
    const name=decodeURIComponent(draft.headers['Content-Disposition'].split("''").at(-1));
    active={batch_id,result,name,draft:urlOf(draft),filled:filled?urlOf(filled):null};
    if(form&&!form.equipment&&!form.live){
      for(const row of result.results){
        if(row.method==='AI 语义匹配')row.method='预设匹配';
        row.explanation=row.explanation?.replace('AI 语义匹配','预设匹配');
      }
    }
    return result;
  }
  async function costFor(id){
    const result=current(id).result, item=await sample(result.sample);
    const same=result.results.length===item.prices.length && result.results.every((row,i)=>
      row.suggested_price===item.prices[i]&&(masked||row.ref===item.refs[i]));
    if(!same)throw Error('当前匹配与成本模板不一致，请核对设备后重新匹配。');
    current(id);
    return item.cost;
  }
  const planKey=()=> 'quoteintel.site.plans.'+bundle+'.v1';
  function plans(){
    if(masked)throw Error('展示脱敏期间暂停使用方案库。');
    try{return JSON.parse(localStorage.getItem(planKey())||'[]');}
    catch{throw Error('请在浏览器中允许当前站点保存数据。');}
  }
  function storePlans(data){
    try{localStorage.setItem(planKey(),JSON.stringify(data));}
    catch{throw Error('无法保存，请检查当前浏览器的站点存储空间和权限。');}
  }
  async function planApi(route,body,method){
    const all=plans();
    if(route==='/api/demo/plans')return all.map(p=>p.summary);
    const parts=route.split('/');
    if(parts[2]==='inquiry'){
      const id=parts[3], result=current(id).result, base=await costFor(id);
      const {name,settings}=body;
      if(!name?.trim()||name.length>60||!settings?.fca_cents)throw Error('请核对方案名称和试算参数。');
      const {estimate}=await import('./excel.js');
      estimate(base,settings);
      current(id);
      const summary={id:crypto.randomUUID(),name:name.trim(),project:base.project,
        created:new Date().toLocaleString('sv-SE'),cost:settings.cost_cents,price:settings.price_cents,
        margin:settings.basis_points[5],fca:settings.fca_cents};
      storePlans([{summary,batch:result.sample,settings,form:result.form},...all]);
      return summary;
    }
    const find=id=>all.find(p=>p.summary.id===id),p=find(parts[4]);
    if(!p)throw Error('未找到当前方案，请刷新后重试。');
    if(method==='DELETE'){storePlans(all.filter(x=>x!==p));return {ok:true};}
    const item=await sample(p.batch);
    if(parts[5]==='open'){
      const src=await fetch('/data/samples/'+p.batch+'.xlsx');
      if(!src.ok)throw Error('未找到方案对应的路演空表。');
      const result=await upload(new File([await src.blob()],p.batch+'.xlsx'),true);
      if(p.form?.live){
        Object.assign(result.form,{live:true,tokens:null});
        for(const row of result.results)if(row.method==='预设匹配'){
          row.method='AI 语义匹配';row.explanation=row.explanation.replace('预设匹配',row.method);
        }
      }
      return {...result,settings:p.settings,plan:p.summary,base:await costFor(result.batch_id)};
    }
    if(parts[5]==='compare'){
      const baseline=find(parts[6]);
      if(!baseline||baseline.batch!==p.batch)throw Error('请选择同一项目的两个方案。');
      return workbook('compare',{base:item.cost,first:baseline.settings,second:p.settings});
    }
    throw Error('无法读取方案。');
  }
  async function request(url,options={}){
    try{
      const {pathname:route,searchParams:params}=new URL(url,location.href);
      const json=x=>Response.json(x);
      const body=typeof options.body==='string'?JSON.parse(options.body):options.body;
      if(route==='/api/masking'){
        if(body){
          release();masked=!!body.enabled;quoteEngine.reset();
          const box=document.querySelector('#allowCategory');
          box.checked=false;box.disabled=masked||!quoteAI.enabled();
        }
        return json({enabled:masked});
      }
      const index=await load('index.json');
      bundle=index.bundle;
      if(!files.size)for(const f of index.files.files)files.set(f.path,'/data/sources/'+f.path.split('/').map(encodeURIComponent).join('/'));
      if(['/api/meta','/api/files','/api/environment'].includes(route))return json(index[route.slice(5)]);
      if(route.startsWith('/api/cost/')){
        const {costApi}=await import('./cost-hub-api.js');
        return await costApi({route,params,body,method:options.method,workbook,current,masked,bundle});
      }
      if(route.startsWith('/api/demo/plans')||route.endsWith('/plans'))return json(await planApi(route,body,options.method));
      if(route==='/api/inquiry/upload')return json(await upload(body.get('file')));
      if(route.startsWith('/api/demo/'))return fetch(path(route));
      const id=route.split('/')[3];
      if(route.endsWith('/cost'))return json(await costFor(id));
      if(route.endsWith('/fill-from-draft')){
        const batch_id=route==='/api/inquiry/fill-from-draft'?null:current(id).batch_id;
        const {bytes,headers}=await workbook('refill',{batch_id},body.get('file'));
        return new Response(bytes,{headers});
      }
      if(route.endsWith('/filled.xlsx')){
        const result=current(id).result;
        if(result.form?.equipment||result.results.some(row=>row.suggested_price==null)){
          const {bytes,headers}=await workbook('filled',{batch_id:id});
          return new Response(bytes,{headers});
        }
        const base=await costFor(id);
        const file=await fetch('/data/'+prefix()+result.sample+'-filled.xlsx');
        if(!file.ok)throw Error('无法载入回填样表。');
        if(!body)return file;
        const {exportEstimate}=await import('./excel.js');
        const out=await exportEstimate(new Uint8Array(await file.arrayBuffer()),base,body);
        current(id);
        return new Response(out,{headers:{'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}});
      }
      if(route.startsWith('/api/preview/'))return json(masked?{}:(await load('preview.json'))[decodeURIComponent(route.split('/').at(-1))]||{});
      if(route==='/api/coverage'){
        const data=await load('coverage.json');
        options.signal?.throwIfAborted();
        return json(data[params.get('project')||'']?.[params.get('category')||'']||{quote:0,sap:0,suppliers:0,years:[]});
      }
      if(route==='/api/chat'||route==='/api/chat/stream'){
        return await quoteEngine.request({...body,masked},route.endsWith('/stream'),options.signal);
      }
      throw Error('当前站点仅支持模拟路演。');
    }catch(e){
      if(e.name==='AbortError')throw e;
      return Response.json({detail:e.message||'请求失败，请重试。'},{status:400});
    }
  }
  return {request,path,source,release,draftName};
})();
