import {createAdvanced} from './advanced.js';

const groups = [
  ['电气设计',9,11], ['机械设计',4,8], ['厂内安装调试',12,17],
  ['客户现场',18,23], ['项目管理',24,42], ['培训与陪产',43,46]
];
const amount = new Intl.NumberFormat('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});
const format = value => amount.format(Math.abs(value) < 0.005 ? 0 : value);
const digits = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:2});
const clean = s => String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const percent = (name, bp, i) => `<label class="cost-rate">${clean(name)}
  <span class="cost-value"><input type="number" inputmode="decimal" aria-label="${clean(name)}（%）" min="0" max="99.99" step="0.01" required data-rate="${i}" value="${bp/100}"><span>%</span></span></label>`;
const currency = (key,label) => `<div><span>${label}</span><strong data-sum="${key}"></strong></div>`;

export function mountCost(root, base, form, exportButton, download, saved) {
  const find = sel => root.querySelector(sel);
  const all = sel => Array.from(root.querySelectorAll(sel));
  const bp = base.rates.map(r => r.bp);
  const original = base.jobs.map(j => j.hours);
  const hours = original.slice(), rates = bp.slice();
  const rows = base.jobs.map((job,i) => {
    const g = groups.findIndex(([,first,last]) => job.row >= first && job.row <= last);
    return `<div class="cost-job" data-group="${g}" ${g?'hidden':''}>
      <label for="work-${job.row}">${clean(job.name)}</label>
      <span>${format(job.rate)}</span>
      <input id="work-${job.row}" type="number" min="0" max="1000000" step="0.01" inputmode="decimal" required data-work="${i}" value="${job.hours}">
      <span data-amount="${i}"></span></div>`;
  });
  const buckets = [
    ['机械及成套设备','#8fa2ff'],['电气材料','#54c7e8'],['人工费','#53cbaf'],
    ['其他直接费用','#c99bea'],['质保与质量','#e8b473'],['通胀、风险及间接费','#ed8999'],['海外税费','#97a8bc']
  ];
  root.innerHTML = `
   <div class="cost-head">
    <div><div class="cost-title"><h2>Cost Summary</h2><span class="cost-chip">${clean(base.project)} · ${base.project.startsWith('EN')?'海外':'国内'}交付</span>
      <span class="cost-kind">模拟估算 · 人民币未税${base.masked?' · 已脱敏':''}</span></div>
      <div class="cost-caption">${clean(form.name.split('_').slice(1,3).join(' · '))}　/　规格核对 ${form.rules} 行 · AI 识别 ${form.ai} 行${form.tokens==null?'':' · '+digits.format(form.tokens)+' tokens'}${saved?' · 本次载入未调用 AI':''}</div>
    </div>
    <div class="cost-actions"><button type="button" class="btn btn-ghost sm" data-advanced>高级成本参数</button>
      <button type="button" class="btn btn-ghost sm" data-revert>恢复初始值</button>
      <button type="button" class="btn btn-primary" data-export>导出 Excel <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg></button></div>
   </div>
   <div class="plan-save" ${form.masked?'hidden':''}><span></span>
     <input maxlength="60" aria-label="报价方案名称"><button type="button" class="btn btn-ghost sm">保存为新方案</button>
     <a href="#planLibrary">查看方案对比</a></div>
   <div class="cost-strip" aria-live="polite">
    <div class="cost-main"><span>项目未税报价（元）</span><strong data-sum="price"></strong><small data-delta></small></div>
    ${currency('equipment','原清单设备合计')}${currency('cost','项目总成本')}${currency('profit','预计毛利')}
   </div>
   <div class="cost-comparison"><span>FCA 预估价 <b data-sum="best"></b></span><span>FCA 投标价 <b data-sum="bid"></b></span><span>独立折扣方案 · 人民币未税</span></div>
   <div class="cost-message" role="alert" hidden></div>
   <div class="cost-split">
    <div class="cost-chart">
      <div class="cost-subhead"><h3>成本构成</h3><span>占项目总成本</span></div>
      <div class="cost-stack" aria-hidden="true">${buckets.map(([,color],i)=>`<i style="background:${color};--part-step:${i}"></i>`).join('')}</div>
      ${buckets.map(([name,color],i)=>`<div class="cost-part" style="--part-color:${color};--part-step:${i}"><span><i></i>${name}</span><b></b><span></span></div>`).join('')}
      <div class="cost-memo">电气成本 <b data-sum="electrical"></b> 元，含材料、设计及安装调试。<br>质保准备金 <b data-sum="reserve"></b> 元，质量费用 <b data-sum="qualityCost"></b> 元。</div>
      <details><summary>查看 V13 分项成本</summary>
        ${base.lines.map(({name,row})=>`<div class="cost-detail"><span>${clean(name)}</span><span data-line="${row}"></span></div>`).join('')}
      </details>
    </div>
    <fieldset class="cost-edit"><legend class="cost-hidden">调整估算参数</legend>
      <div class="cost-subhead"><h3>在线试算</h3><span data-changes></span></div>
      <div class="cost-margin">${percent('目标毛利率',bp[5],5)}
       <input type="range" min="0" max="30" step="0.01" value="${bp[5]/100}" aria-label="调整目标毛利率">
      </div>
      <div class="cost-crew"><select aria-label="选择工种分组">${groups.map(([label],i)=>`<option value="${i}">${label}</option>`).join('')}</select>
        <span>总工时 <b data-hours></b> h</span></div>
      <div class="cost-job cost-columns"><span>工种</span><span>元 / 小时</span><span>模拟工时</span><span>人工费（元）</span></div>
      <div class="cost-jobs">${rows.join('')}</div>
      <div class="cost-quick"><button type="button" data-add>硬件设计 +40 h</button><span>按综合工价实时计算</span></div>
      <details class="cost-fees"><summary>质保、质量及其他费率</summary>
        <div>${base.rates.slice(0,5).map((r,i)=>percent(r.name,r.bp,i)).join('')}</div>
        <small>质保与质量按项目总成本反算。海外税费换算参数独立于销售毛利率。</small>
      </details>
    </fieldset>
   </div>
   <details class="adv-panel"></details>`;
  const slider = find('[type="range"]'), select = find('select'), edit = find('fieldset');
  const feeInputs = bp.map((_,i)=>find('[data-rate="'+i+'"]'));
  const jobInputs = all('[data-work]'), priceButton = find('[data-export]');
  const revert = find('[data-revert]');
  let valid = false, busy = false, current;
  const stack = find('.cost-stack'), bars = all('.cost-stack i'), partRows = all('.cost-part');
  const totals = all('[data-sum]'), delta = find('[data-delta]');
  partRows.forEach((row,i)=>{
    const bar = bars[i];
    const highlight = on => {
      row.classList.toggle('is-linked',on);
      bar.classList.toggle('is-linked',on);
    };
    for(const node of [row,bar]){
      node.onpointerenter = event => { if(valid && event.pointerType!=='touch') highlight(true); };
      node.onpointerleave = () => highlight(false);
    }
  });
  // 金额直接显示计算结果。连续拖动只延长高亮，校验失败时保留上次有效值作比较。
  const lastValues = new WeakMap();
  function paintResult(el,text) {
    if(el.textContent===text)return;
    el.textContent=text;
    const last=lastValues.get(el);
    if(last)clearTimeout(last.timer);
    const changed=valid && !!last && last.text!==text;
    el.classList.toggle('is-updated',changed);
    if(valid){
      const timer=changed ? setTimeout(()=>el.classList.remove('is-updated'),420) : 0;
      lastValues.set(el,{text,timer});
    }
  }
  const panel=find('.adv-panel');
  const advanced=createAdvanced(panel,base,update,download,()=>revert.click());
  find('[data-advanced]').onclick=()=>{
    panel.open=true;
    panel.querySelector('summary').focus({preventScroll:true});
    panel.scrollIntoView({block:'start'});
  };
  function showGroup() {
    for(const row of all('[data-group]')) row.hidden = row.dataset.group !== select.value;
  }
  function inputValue(node) {
    const x = node.valueAsNumber;
    const ok = node.validity.valid && Number.isFinite(x);
    node.setAttribute('aria-invalid', String(!ok));
    return ok ? x : NaN;
  }
  function update() {
    jobInputs.forEach((node,i) => {if(!node.readOnly)hours[i] = inputValue(node);});
    feeInputs.forEach((node,i) => rates[i] = Math.round(inputValue(node)*100));
    const badHours = hours.findIndex(n=>!Number.isFinite(n)), badRate = rates.findIndex(n=>!Number.isFinite(n));
    if(badRate!==5) {
      slider.max = Math.max(30,rates[5]/100);
      slider.value = rates[5]/100;
    }
    current = advanced.calculate(hours.map(v=>Number.isFinite(v)?v:0),rates.map(v=>Number.isFinite(v)?v:0));
    if(badHours>=0||badRate>=0)current=null;
    valid = !!current;
    const alert = find('.cost-message');
    alert.hidden = valid;
    if(!valid) alert.textContent = badHours>=0 ? base.jobs[badHours].name+'工时需为 0 至 1,000,000 的数字，最多两位小数。'
      : badRate>=0 ? base.rates[badRate].name+'需在 0% 至 99.99% 之间，最多两位小数。'
      : advanced.error();
    advanced.paint({current,message:valid?'':alert.textContent});
    const changed = advanced.size() + hours.filter((x,i)=>x!==original[i]).length + rates.filter((x,i)=>x!==bp[i]).length;
    find('[data-changes]').textContent = changed ? '已调整 '+changed+' 项' : '初始参数';
    priceButton.disabled = exportButton.disabled = busy || !valid;
    revert.disabled = busy || !changed;
    for(const el of totals) paintResult(el,valid ? format(current[el.dataset.sum]) : '—');
    for(const el of all('[data-line]')) el.textContent = valid ? format(current.d[el.dataset.line]) : '—';
    find('[data-hours]').textContent = valid ? digits.format(current.hours) : '—';
    const diff = valid ? Math.round(current.price*100)-Math.round(base.price*100) : 0;
    paintResult(delta,valid ? '较初始报价 '+(diff>0?'+':'')+format(diff/100)+' 元' : '等待有效参数');
    delta.classList.toggle('is-different',!!diff);
    const d = current?.d;
    const parts = valid ? [d[4],d[10],current.labour,current.other,
      current.reserve+current.qualityCost,d[20]+d[22]+d[23],d[21]] : [];
    stack.classList.toggle('is-empty',!valid);
    partRows.forEach((el,i)=>{
      const pct = valid ? parts[i]/current.cost*100 : 0;
      paintResult(el.children[1],valid ? format(parts[i]) : '—');
      el.children[2].textContent = valid ? pct.toFixed(2)+'%' : '—';
      bars[i].style.width = pct+'%';
    });
    all('[data-amount]').forEach((el,i)=>{
      const row=base.jobs[i].row, price=advanced.read('Manpower!E'+row);
      const job=jobInputs[i], applied=advanced.read('Manpower!D'+row);
      const auto=advanced.read('Plan!E'+row)===1 || advanced.read('Plan!I'+row)!==applied;
      if(auto || job.readOnly)job.value=auto?Number(applied.toFixed(5)):hours[i];
      job.readOnly=auto;
      job.title=auto?'由人力计划或专项测算提供，关闭对应开关后可手动调整':'手动工时';
      job.previousElementSibling.textContent=Number.isFinite(price)?format(price):'—';
      el.textContent = valid ? format(advanced.read('Manpower!F'+row)) : '—';
      if(row===9)find('[data-add]').disabled=busy||auto;
      jobInputs[i].classList.toggle('is-edited', hours[i]!==original[i]);
    });
    feeInputs.forEach((el,i)=>el.classList.toggle('is-edited',rates[i]!==bp[i]));
  }
  select.onchange = showGroup;
  slider.oninput = () => {feeInputs[5].value = slider.value; update();};
  for(const input of [...feeInputs,...jobInputs]) input.oninput = update;
  revert.onclick = () => {
    advanced.clear();
    jobInputs.forEach((node,i)=>{node.readOnly=false;node.value=original[i];});
    feeInputs.forEach((node,i)=>node.value=bp[i]/100);
    update();
  };
  find('[data-add]').onclick = () => {
    select.value = '0';
    showGroup();
    const input = find('#work-9');
    if(input.validity.valid) input.value = Math.round((input.valueAsNumber+40)*100)/100;
    update();
    input.focus({preventScroll:true});
  };
  priceButton.onclick = download;
  if(saved){
    advanced.restore(saved.advanced);
    jobInputs.forEach((node,i)=>node.value=saved.hours[i]);
    feeInputs.forEach((node,i)=>node.value=saved.basis_points[i]/100);
  }
  update();
  if(saved && (!valid || [current.cost,current.price,current.best,current.bid].some((v,i)=>
      Math.round(v*100)!==[saved.cost_cents,saved.price_cents,...saved.fca_cents][i]))){
    exportButton.disabled=true;
    throw Error('方案与当前计算版本不一致，请检查保存的方案。');
  }
  return {
    project:base.project,
    settings() {
      if(!valid || busy) return null;
      return {revision:form.revision, hours:hours.slice(), basis_points:rates.slice(),
        advanced:advanced.settings(), fca_cents:[current.best,current.bid].map(v=>Math.round(v*100)),
        cost_cents:Math.round(current.cost*100), price_cents:Math.round(current.price*100)};
    },
    exporting(on) {
      busy = edit.disabled = on;
      advanced.lock(on);
      priceButton.firstChild.textContent = on ? '正在导出…' : '导出 Excel ';
      update();
    }
  };
}
