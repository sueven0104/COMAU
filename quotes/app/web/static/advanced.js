import {workbookCalculator} from './cost-formulas.js';

const valueFormat = new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const money = n => Number.isFinite(n) ? valueFormat.format(Math.abs(n)<.005?0:n) : '—';
const esc = x => String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const labels={resources:'Make or Buy · 工价',plan:'人力计划',material:'设备与物料',delivery:'物流与税费',engineering:'工程测算',fca:'FCA 商务'};
const raw = (v,kind) => kind==='wan'?v/10000:['rate','share','factor'].includes(kind)?Math.round(v*100)/10000:v;
const display = (v,kind) => Math.round((kind==='wan'?v*10000:['rate','share','factor'].includes(kind)?v*100:v)*(kind==='fx'?10000:100))/(kind==='fx'?10000:100);

export function createAdvanced(root,base,update,exportNow,resetAll) {
  const {graph,fields,tables,switches,labels:jobs}=base.advanced;
  const model=workbookCalculator(graph);
  const changes=new Map();
  let area='resources', tab=0, busy=false, last, error='', page=0;
  const find=s=>root.querySelector(s), all=s=>Array.from(root.querySelectorAll(s));
  const controls=(key,label)=>{
    const k=fields[key];
    const attrs='data-cell="'+esc(key)+'" aria-label="'+esc(label)+'" title="'+esc(key)+'"';
    if(!k)return '<output data-ref="'+esc(key)+'"></output>';
    if(k==='flag')return '<input type="checkbox" '+attrs+'>';
    const max=({share:100,rate:99.99,factor:1000,coefficient:100,fx:10000,count:1000000})[k]||1e8;
    const min=k==='positive'?.01:k==='fx'?.0001:0;
    return '<input '+attrs+' type="number" inputmode="decimal" min="'+min+'" max="'+max+'" step="'+(k==='fx'?.0001:.01)+'">';
  };
  root.innerHTML=`
    <summary>高级成本参数 <span>Make or Buy · 地区工价 · 辅助测算 · FCA</span><b data-num></b></summary>
    <div class="adv-inner">
      <div class="adv-top">
        <div class="adv-summary">
          <span>未税主报价 <strong data-quote></strong></span>
          <span>FCA 预估价 <b data-best></b></span><span>FCA 投标价 <b data-bid></b></span>
          <button type="button" class="btn btn-ghost sm" data-default>恢复初始值</button>
          <button type="button" class="btn btn-primary sm" data-adv-export>导出 Excel</button>
        </div>
        <nav>${Object.entries(labels).map(([id,name])=>'<button type="button" data-area="'+id+'">'+name+'</button>').join('')}</nav>
        <p role="alert" hidden data-error></p>
      </div>
      <div class="adv-controls"><select aria-label="参数分组"></select><select aria-label="月度工种" hidden></select>
        <span data-info></span><button type="button" class="btn btn-ghost sm" data-undo>还原本组</button></div>
      <div class="adv-guide"></div><div class="adv-body"></div>
      <div class="adv-foot">黄色标记为手工改动。带 ↗ 的工价或数量默认使用公式，修改后按指定值计算。还原本组可恢复关联。</div>
    </div>`;
  const select=find('select'), monthly=all('select')[1];
  const active=()=>tables[tab];
  const keys=()=>active().rows.flatMap(row=>row.slice(1).flat()).concat(active().sw).filter(Boolean);
  const draw=()=>{
    const panel=active(), resource=area==='resources', multi=panel.rows.length>80;
    monthly.hidden=!multi;
    if(multi)monthly.innerHTML=base.jobs.map((j,i)=>'<option value="'+i+'" '+(page===i?'selected':'')+'>'+esc(jobs[j.row])+'</option>').join('');
    const data=multi?panel.rows.slice(page*4,page*4+4):panel.rows;
    const sw=switches.find(s=>s.key===panel.sw);
    const input=(key,label)=>{
      if(!key)return '';
      if(Array.isArray(key))return '<div class="adv-pair">'+input(key[0],label+'占比')+input(key[1],label+'工价')+'</div>';
      const link=graph.formulas[key]&&fields[key]?'↗':'';
      const affix=['rate','share','factor'].includes(fields[key])?'%':link;
      return '<span class="adv-val">'+controls(key,label)+(affix?'<small>'+affix+'</small>':'')+'</span>';
    };
    const groupTitle=resource?'工种 / 工时分配':'项目';
    find('.adv-guide').innerHTML=(sw?'<label class="adv-switch">'+controls(sw.key,'计入报价 '+sw.title)+' 计入报价 · '+esc(sw.target)+'</label>':'')+'<p>'+esc(panel.help)+'</p>'+
      (panel.result?'<div class="adv-result">'+panel.result.map(key=>'<span>'+esc(resultNames[key]||key)+' '+input(key,key)+'</span>').join('')+'</div>':'')+
      (resource?'<div class="adv-presets">本组统一分配 <button type="button" data-mix="50">上海 50% · 国内外购 50%</button><button type="button" data-mix="100">全部上海</button><button type="button" data-mix="0">全部国内外购</button></div>':'');
    const rows=data.map(([label,...cells])=>{
      const cols=panel.columns.map((c,i)=>'<td>'+input(cells[i],label+' '+c)+'</td>').join('');
      return '<tr><th scope="row">'+esc(label)+(resource?'<small>占比 %<br>元 / 小时</small>':'')+'</th>'+cols+'</tr>';
    }).join('');
    find('.adv-body').innerHTML='<table class="'+(resource?'adv-resources':'')+'"><thead><tr><th>'+groupTitle+'</th>'+panel.columns.map(x=>'<th>'+esc(x)+'</th>').join('')+'</tr></thead><tbody>'+rows+'</tbody></table>';
    if(resource) {
      for(const btn of all('[data-mix]'))btn.onclick=()=>{
        const share=Number(btn.dataset.mix);
        for(const row of panel.rows) row.slice(1,6).forEach(([key],i)=>store(key,i===0?share:i===3?100-share:0));
        update();
      };
    }
    if(last)paint();
  };
  function choose(id){
    area=id;
    for(const btn of all('[data-area]'))btn.setAttribute('aria-pressed',String(btn.dataset.area===area));
    select.innerHTML=tables.map((p,i)=>p.area===area?'<option value="'+i+'">'+esc(p.title)+'</option>':'').join('');
    tab=Number(select.value);page=0;draw();
  }
  function store(key,value){
    if(!graph.formulas[key] && value===display(graph.values[key],fields[key]))changes.delete(key);
    else changes.set(key,value);
  }
  function edit(event){
    const el=event.target;
    if(!el.dataset.cell||busy)return;
    const v=el.type==='checkbox'?+el.checked:el.value!==''&&el.validity.valid?el.valueAsNumber:NaN;
    store(el.dataset.cell,v);
    update();
  }
  root.addEventListener('input',edit);
  select.onchange=()=>{tab=Number(select.value);page=0;draw();};
  monthly.onchange=()=>{page=Number(monthly.value);draw();};
  for(const btn of all('[data-area]'))btn.onclick=()=>choose(btn.dataset.area);
  find('[data-adv-export]').onclick=exportNow;
  find('[data-default]').onclick=resetAll;
  find('[data-undo]').onclick=()=>{for(const key of keys())changes.delete(key);update();};
  const resultNames={'Engineering!K33':'仿真 h','Engineering!F45':'调试 h','Engineering!E61':'检测费','Robots!H39':'厂内 h','Robots!I39':'现场 h','Tooling!I46':'工装成本','Tooling!J46':'设计 h','Packing!C13':'车 / 柜','Packing!C15':'包装费','Packing!C16':'总费用'};
  function calculate(hours,points) {
    const inputs={};
    base.jobs.forEach(({row},i)=>inputs['Plan!D'+row]=hours[i]);
    points.forEach((v,i)=>inputs['Basis!D'+(41+i)]=v/10000);
    error='';
    for(const [key,val] of changes){
      if(!Number.isFinite(val)){
        const p=tables.find(t=>t.rows.some(row=>row.flat().includes(key)));
        error=(p?.title||'高级成本参数')+' 中有未填或超出范围的值，请核对 '+key+'。';
      } else inputs[key]=raw(val,fields[key]);
    }
    last=model(inputs);
    for(const job of base.jobs){
      const sum=last('Resources!N'+job.row);
      if(!error&&Math.abs(sum-1)>1e-7) error=jobs[job.row]+' 的工时占比为 '+money(sum*100)+'%，请调至 100%。';
    }
    const d={};
    for(let n=4;n<=31;n++)d[n]=last('Total Cost!D'+n);
    const best=last('FCA!G32'),bid=last('FCA!J32');
    if(!error && (![d[24],d[31],best,bid].every(x=>Number.isFinite(x)&&Number.isSafeInteger(Math.round(x*100))) || d[24]<=0 || d[31]<=0))
      error='请检查数量、工价和费率组合，当前参数无法生成有效报价。';
    if(error)return null;
    return {d,cost:d[24],price:d[31],labour:d[26],reserve:d[27],qualityCost:d[28],electrical:d[25],
      hours:last('Manpower!D56'),profit:d[30],equipment:last('Basis!F6'),best,bid,
      other:last('Total Cost!D34')-d[4]-d[10]-d[26]};
  }
  let state;
  function paint(next) {
    if(next)state=next;
    if(!state)return;
    const {current,message}=state;
    const title=find('[data-error]');
    title.textContent=message;title.hidden=!message;
    find('[data-num]').textContent=changes.size?'已改 '+changes.size+' 项':'';
    find('[data-info]').textContent='已启用 '+switches.filter(s=>last(s.key)===1).length+' 项独立测算';
    find('[data-quote]').textContent=money(current?.price);
    find('[data-best]').textContent=money(current?.best);
    find('[data-bid]').textContent=money(current?.bid);
    for(const el of all('[data-cell]')){
      const key=el.dataset.cell,dirty=changes.has(key);
      const val=dirty?changes.get(key):display(last(key),fields[key]);
      if(el.type==='checkbox')el.checked=!!val;
      else if(el!==document.activeElement)el.value=Number.isFinite(val)?val:'';
      el.setAttribute('aria-invalid',String(!Number.isFinite(val)));
      el.classList.toggle('adv-dirty',dirty);
    }
    for(const el of all('[data-ref]')){
      const key=el.dataset.ref, total=key.startsWith('Resources!N');
      const value=last(key);
      el.textContent=total?money(value*100)+'%':money(value);
      el.classList.toggle('adv-bad',total&&Math.abs(value-1)>1e-7);
    }
    for(const el of all('input,select,button'))el.disabled=busy;
    find('[data-adv-export]').disabled=busy||!current;
    find('[data-adv-export]').textContent=busy?'正在导出…':'导出 Excel';
    find('[data-undo]').disabled=busy||!keys().some(k=>changes.has(k));
  }
  choose(area);
  return {calculate,paint,clear:()=>changes.clear(),size:()=>changes.size,error:()=>error,
    restore:values=>{for(const [key,v] of Object.entries(values))changes.set(key,v);},
    lock:on=>busy=on,read:key=>last(key),settings:()=>Object.fromEntries(changes)};
}
