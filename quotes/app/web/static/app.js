(function(){
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const fmtInt = new Intl.NumberFormat('zh-CN');
  const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const demo = document.body.dataset.demo === 'true';
  let library;
  const libraryReady=demo && import('./plans.js').then(({plans})=>{
    library=plans($('#planLibrary'),api,toast,data=>{
      resetInquiry();
      state.batch=data.batch_id;
      state.form=data.form;
      state.results=data.results;
      $('#uploadStage').hidden=true;
      $('#resultStage').hidden=false;
      $('#resetInquiry').hidden=false;
      markSteps(2,3);
      renderResults();
      loadCost(data);
      $('#resultStage').scrollIntoView({block:'start'});
    });
    library.mask($('#maskToggle').checked);
  });
  if (!REDUCED) {
    let spotRaf = 0;
    window.addEventListener('pointermove', (e) => {
      if (spotRaf) return;
      spotRaf = requestAnimationFrame(() => {
        document.documentElement.style.setProperty('--mx', e.clientX + 'px');
        document.documentElement.style.setProperty('--my', e.clientY + 'px');
        spotRaf = 0;
      });
    }, {passive: true});
  }
  const TIERS = [
    {name:'精确匹配', key:'exact', note:'直接引用'},
    {name:'相似匹配', key:'similar', note:'参考中位价'},
    {name:'弱匹配', key:'weak', note:'区间跨度大'},
    {name:'无匹配', key:'none', note:'需新询价'}
  ];

  const state = {
    view:'chat', file:null, uploading:false,
    batch:null, results:[], tierFilter:'全部', resultQuery:'',
    files:[], meta:null, itemTotal:0,
    dataQuery:''
  };
  let procTimer = null;

  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (m) => (
    {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]
  ));
  const basename = (p) => {
    const s = String(p || '').replace(/\\/g, '/');
    return s.split('/').filter(Boolean).pop() || '—';
  };
  const num = (v) => (v == null || v === '' || Number.isNaN(Number(v))) ? '—' : fmtInt.format(Math.round(Number(v)));
  const tierKey = (t) => {
    const hit = TIERS.find((x) => x.name === t);
    return hit ? hit.key : 'none';
  };

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) {
      let msg = '';
      try { const j = await res.json(); msg = j.detail || JSON.stringify(j); }
      catch (e) { msg = await res.text().catch(() => ''); }
      throw new Error(msg || ('HTTP ' + res.status));
    }
    return res.json();
  }

  function toast(message, type) {
    const box = $('#toasts');
    if (!box) return;
    const el = document.createElement('div');
    el.className = 'toast' + (type ? ' ' + type : '');
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => {
      el.style.transition = '.25s';
      el.style.opacity = '0';
      el.style.transform = 'translateY(6px)';
      setTimeout(() => el.remove(), 280);
    }, 3600);
  }

  function setText(id, value) {
    const el = $('#' + id);
    if (el) el.textContent = value;
  }

  function countUp(id, target) {
    const el = $('#' + id);
    if (!el) return;
    if (REDUCED) { el.textContent = fmtInt.format(target); return; }
    const start = Number(String(el.textContent).replace(/[^\d]/g, '')) || 0;
    const t0 = performance.now();
    const tick = (t) => {
      const p = Math.min(1, (t - t0) / 620);
      const v = Math.round(start + (target - start) * (1 - Math.pow(1 - p, 3)));
      el.textContent = fmtInt.format(v);
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  /* ---------- 视图 ---------- */
  function switchView(view) {
    if (!['chat','inquiry','data'].includes(view)) view = 'chat';
    state.view = view;
    $$('.nav-btn').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
    $$('.view').forEach((v) => v.classList.toggle('active', v.id === 'view-' + view));
    if (location.hash !== '#' + view) history.replaceState(null, '', '#' + view);
    if (view === 'data') renderData();
    if (!REDUCED) window.scrollTo({top:0, behavior:'smooth'});
  }

  /* ---------- Markdown 轻量渲染 ---------- */
  function inlineFmt(s) {
    return s
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\[来源[:：]\s*([^\]]+)\]/g, '<span class="cite-inline">$1</span>')
      .replace(/(\d[\d,]*(?:\.\d+)?\s*(?:万元|元|%))/g, '<span class="num">$1</span>');
  }

  /* 表格「来源」单元格 → 溯源角标：与下方 citations 顺序一一对应 */
  function citeIndexOf(rawCell, cites) {
    const normalize = s => String(s || '').trim().replace(/^\[?来源[:：]\s*/, '').replace(/\]$/, '').replace(/\s+/g, ' ').trim();
    const matches = cites.map(c => normalize(esc(c.model_citation)));
    const label = normalize(rawCell);
    return label && matches.indexOf(label) === matches.lastIndexOf(label) ? matches.indexOf(label) : -1;
  }

  function renderAnswer(raw, cites) {
    const text = esc(raw || '');
    const lines = text.split(/\r?\n/);
    const out = [];
    let i = 0;
    const isSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(l || '');
    const splitRow = (l) => l.trim()
      .replace(/^\|/, '').replace(/\|$/, '')
      .replace(/\\\|/g, '\u0000')
      .split('|')
      .map((c) => c.trim().replace(/\u0000/g, '|'));
    const colClass = (h) => {
      if (/单价|价格|金额/.test(h)) return 'col-price';
      if (/状态|日期/.test(h)) return 'col-status';
      if (/项目/.test(h)) return 'col-proj';
      if (/供应商/.test(h)) return 'col-sup';
      if (/来源/.test(h)) return 'col-src';
      return '';
    };
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      if (line.includes('|') && i + 1 < lines.length && isSep(lines[i + 1])) {
        const head = splitRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
          rows.push(splitRow(lines[i]));
          i++;
        }
        const cols = Math.max(head.length, ...rows.map((r) => r.length));
        while (head.length < cols) head.push('');
        rows.forEach((r) => { while (r.length < cols) r.push(''); });
        const cls = head.map(colClass);
        const cellHTML = (c, n) => {
          const v = c == null ? '' : c;
          if (cls[n] === 'col-src') {
            const idx = citeIndexOf(v, cites);
            if (idx >= 0) {
              return '<td class="col-src"><button class="cite-ref" data-src="' + idx +
                '" aria-label="核对来源 ' + (idx + 1) + '">[' + (idx + 1) + ']</button></td>';
            }
          }
          let inner = inlineFmt(v);
          if (cls[n] === 'col-status') {
            const t = String(v || '');
            const st = /成交价/.test(t) ? 'ok' : /预估价/.test(t) ? 'wait' : /未标注/.test(t) ? ''
              : /无|缺|未|失|否|^0$/.test(t) ? 'bad'
              : (/待|询|pending/i.test(t) ? 'wait'
              : (/有|在|匹|可|是|ok|✓/i.test(t) ? 'ok' : ''));
            if (st) inner = '<span class="st st-' + st + '">' + inner + '</span>';
          }
          return '<td' + (cls[n] ? ' class="' + cls[n] + '"' : '') + '>' + inner + '</td>';
        };
        out.push('<div class="md-table-wrap"><table class="md-table"><thead><tr>' +
          head.map((h, n) => '<th' + (cls[n] ? ' class="' + cls[n] + '"' : '') + '>' + inlineFmt(h) + '</th>').join('') +
          '</tr></thead><tbody>' +
          rows.map((r) => '<tr>' + r.map(cellHTML).join('') + '</tr>').join('') +
          '</tbody></table></div>');
        continue;
      }
      const h = line.match(/^\s*(#{1,4})\s+(.*)$/);
      if (h) {
        const lvl = Math.min(h[1].length + 2, 6);
        out.push('<h' + lvl + ' class="md-h">' + inlineFmt(h[2]) + '</h' + lvl + '>');
        i++;
        continue;
      }
      if (/^\s*[-*•]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
          items.push(inlineFmt(lines[i].replace(/^\s*[-*•]\s+/, '')));
          i++;
        }
        out.push('<ul class="md-list">' + items.map((x) => '<li>' + x + '</li>').join('') + '</ul>');
        continue;
      }
      if (/^\s*\d+[.、)]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+[.、)]\s+/.test(lines[i])) {
          items.push(inlineFmt(lines[i].replace(/^\s*\d+[.、)]\s+/, '')));
          i++;
        }
        out.push('<ol class="md-list">' + items.map((x) => '<li>' + x + '</li>').join('') + '</ol>');
        continue;
      }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^\s*(#{1,4})\s+/.test(lines[i]) &&
             !/^\s*[-*•]\s+/.test(lines[i]) && !/^\s*\d+[.、)]\s+/.test(lines[i]) &&
             !lines[i].includes('|')) {
        if (para.length && /^统计[:：]/.test(lines[i])) break;
        para.push(lines[i]);
        i++;
      }
      if (para.length) out.push((/^统计[:：]/.test(para[0]) ? '<p class="qi-meta">' : '<p>') + inlineFmt(para.join('<br>')) + '</p>');
      else { out.push('<p>' + inlineFmt(line) + '</p>'); i++; }
    }
    return out.join('');
  }

  function friendlyError(message) {
    const msg = String(message || '').trim();
    if (/QUOTES_API_KEY/.test(msg)) {
      return '尚未配置模型 API Key：请在启动服务前设置环境变量 QUOTES_API_KEY。';
    }
    if (/HTTP 50[234]/.test(msg) || /timed out|timeout/i.test(msg)) {
      return '模型服务暂时不可用，请稍后重试。';
    }
    return msg || '请求失败';
  }

  async function streamChat(payload, handlers, signal) {
    const res = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
      signal
    });
    if (!res.ok) {
      let msg = '';
      try { const j = await res.json(); msg = j.detail || JSON.stringify(j); }
      catch (e) { msg = await res.text().catch(() => ''); }
      throw new Error(msg || ('HTTP ' + res.status));
    }
    if (!res.body) throw new Error('浏览器不支持流式响应');
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    let finished = false;
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buf += decoder.decode(chunk.value, {stream: true});
      let idx;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let event = 'message';
        let data = '';
        block.split('\n').forEach((line) => {
          if (line.startsWith('event:')) event = line.slice(6).trim();
          else if (line.startsWith('data:')) data += line.slice(5).trim();
        });
        if (!data) continue;
        let obj;
        try { obj = JSON.parse(data); } catch (e) { continue; }
        if (event === 'delta') handlers.onDelta(obj.text || '');
        else if (event === 'meta') handlers.onMeta(obj);
        else if (event === 'done') { finished = true; handlers.onDone(obj); }
        else if (event === 'error') throw new Error(obj.message || '生成失败');
      }
    }
    if (!finished) throw new Error('连接中断，回答未完成');
  }

  const chatUI = createQuoteChat({streamChat, renderAnswer, esc, api, openHelp, openSource, friendlyError, citeIndexOf});

  /* ---------- 清单匹配 ---------- */
  function markSteps(doneCount, activeNo) {
    $$('#stepper .step').forEach((s) => {
      const n = Number(s.dataset.step);
      s.classList.toggle('done', n <= doneCount);
      s.classList.toggle('active', n === activeNo);
    });
  }

  function resetInquiry() {
    library?.reset();
    state.request = null;
    state.uploading = false;
    stopProcessing(false);
    state.cost = state.form = null;
    $('#costSummary').replaceChildren();
    $('#costSummary').hidden = true;
    $('#downloadFilled').disabled = false;
    $('#downloadFilled').textContent = '下载回填原表';
    state.file = null;
    state.batch = null;
    state.results = [];
    state.tierFilter = '全部';
    state.resultQuery = '';
    const input = $('#fileInput');
    if (input) input.value = '';
    const chip = $('#fileChip');
    if (chip) { chip.hidden = true; chip.innerHTML = ''; }
    $('#uploadBtn').disabled = true;
    $('#dropzone').classList.remove('drag');
    $('#uploadStage').hidden = false;
    $('#processingStage').hidden = true;
    $('#resultStage').hidden = true;
    $('#resetInquiry').hidden = true;
    const search = $('#resultSearch');
    if (search) search.value = '';
    markSteps(0, 1);
  }

  function selectFile(file) {
    if (!file) return;
    if (!/\.xls[xm]$/i.test(file.name)) { toast('仅支持 .xlsx 或 .xlsm 询价清单', 'error'); return; }
    if (file.size > 20 * 1024 * 1024) { toast('文件超过 20 MB，请拆分后再上传', 'error'); return; }
    state.file = file;
    const chip = $('#fileChip');
    chip.hidden = false;
    chip.innerHTML = '<span class="mark" aria-hidden="true"></span>' +
      '<span class="fc-name">' + esc(file.name) + '</span>' +
      '<span class="fc-size">' + (file.size / 1024).toFixed(0) + ' KB</span>' +
      '<button type="button" class="chip-x" id="clearFile" aria-label="移除文件">×</button>';
    $('#uploadBtn').disabled = false;
    if (demo) $('#uploadBtn').scrollIntoView({block:'nearest', behavior:REDUCED ? 'auto' : 'smooth'});
  }

  async function loadDemoSamples() {
    const panel = $('.demo-samples');
    $('#view-inquiry .view-head p').textContent = '主机厂空表匹配完成后可在线调整工时、质保和毛利率，实时试算项目报价并导出 Excel。基础清单支持多币种报价草稿。';
    $('#stepper [data-step="3"] b').textContent = '试算与导出';
    $('#stepper [data-step="3"] small').textContent = '调整参数，导出 Excel 或草稿';
    $('#view-inquiry aside .panel-desc').textContent = '下表列出基础清单的常用表头。主机厂空表还支持设备描述、技术要求、Equipment 和 WBS 成本明细。';
    $('#dropzone p').textContent = '仅接受上方未修改的模拟原表';
    $('.upload-actions .hint').textContent = '系统从模拟库取价，必要时调用模型识别设备';
    try {
      const {samples, forms = []} = await api('/api/environment');
      function choice(name, idx, form) {
        const path = (form ? '/api/demo/forms/' : '/api/demo/inquiry/') + (idx + 1);
        const group = document.createElement('span');
        const pick = document.createElement('button');
        pick.type = 'button';
        pick.textContent = form ? name.split('_')[0] + '  ' + name.split('_')[2] : name.replace(/^\d+-|\.xlsx$/g, '');
        pick.title = name;
        pick.onclick = async () => {
          pick.disabled = true;
          try {
            const r = await fetch(path, {cache:'no-store'});
            if (!r.ok) throw new Error();
            const file = new File([await r.blob()], name);
            if (!state.uploading) selectFile(file);
          } catch {
            toast('模拟清单读取失败，请检查原表', 'error');
          } finally {
            pick.disabled = false;
          }
        };
        const down = document.createElement('a');
        down.href = path;
        down.download = name;
        down.title = '下载 ' + name;
        down.setAttribute('aria-label', down.title);
        down.textContent = '↓';
        group.append(pick, down);
        $(form ? '#formChoices' : '#demoChoices').append(group);
      }
      forms.forEach((name, i) => choice(name, i, true));
      samples.forEach((name, i) => choice(name, i, false));
      panel.hidden = false;
    } catch { toast('无法加载路演清单', 'error'); }
  }

  function clearFile() {
    state.file = null;
    const input = $('#fileInput');
    if (input) input.value = '';
    const chip = $('#fileChip');
    chip.hidden = true;
    chip.innerHTML = '';
    $('#uploadBtn').disabled = true;
  }

  function startProcessing() {
    const steps = $$('#procSteps .ps');
    const t0 = performance.now();
    let last = -1;
    steps.forEach((s, i) => {
      s.classList.toggle('active', i === 0);
      s.classList.remove('done');
    });
    $('#procElapsed').textContent = '0.0s';
    procTimer = setInterval(() => {
      const s = (performance.now() - t0) / 1000;
      const idx = Math.min(steps.length - 1, Math.floor(s / 2.4));
      if (idx !== last) {
        last = idx;
        steps.forEach((el, n) => {
          el.classList.toggle('active', n === idx);
          el.classList.toggle('done', n < idx);
        });
      }
      $('#procElapsed').textContent = s.toFixed(1) + 's';
    }, 100);
  }

  function stopProcessing(done) {
    if (procTimer) { clearInterval(procTimer); procTimer = null; }
    if (done) {
      $$('#procSteps .ps').forEach((s) => {
        s.classList.remove('active');
        s.classList.add('done');
      });
      $('#procElapsed').textContent = '处理完成';
    }
  }

  async function doUpload() {
    if (!state.file || state.uploading) return;
    const request = state.request = {};
    state.uploading = true;
    const fd = new FormData();
    fd.append('file', state.file);
    $('#uploadStage').hidden = true;
    $('#processingStage').hidden = false;
    $('#resultStage').hidden = true;
    $('#resetInquiry').hidden = false;
    markSteps(1, 2);
    startProcessing();
    try {
      const data = await api('/api/inquiry/upload', {method:'POST', body: fd});
      if (state.request !== request) return;
      state.batch = data.batch_id;
      state.form = data.form;
      state.results = Array.isArray(data.results) ? data.results : [];
      state.tierFilter = '全部';
      state.resultQuery = '';
      stopProcessing(true);
      markSteps(2, 3);
      $('#processingStage').hidden = true;
      $('#resultStage').hidden = false;
      renderResults();
      if (state.form && !state.form.equipment) loadCost();
      toast('匹配完成，共 ' + fmtInt.format(data.count || state.results.length) + ' 行');
      setTimeout(() => {
        const el = $('#resultStage');
        if (el && state.request === request) el.scrollIntoView({behavior: REDUCED ? 'auto' : 'smooth', block:'start'});
      }, 60);
    } catch (err) {
      if (state.request !== request) return;
      stopProcessing(false);
      $('#processingStage').hidden = true;
      $('#uploadStage').hidden = false;
      markSteps(0, 1);
      toast('匹配失败：' + friendlyError(err.message || err), 'error');
    } finally {
      if (state.request === request) state.uploading = false;
    }
  }

  async function loadCost(saved=null) {
    const batch = state.batch, form = state.form;
    const root = $('#costSummary'), button = $('#downloadFilled');
    root.hidden = false;
    const missing = state.results.filter(r => r.suggested_price == null).length;
    if (missing) {
      root.textContent = 'Cost Summary · 还有 ' + missing + ' 行设备待确认，暂不计算总价。可下载部分回填表核对。';
      button.textContent = '下载部分回填表';
      return;
    }
    button.disabled = true;
    root.innerHTML = '<div class="cost-loading" role="status">正在按 V13 计算项目成本和未税报价…</div>';
    try {
      const [model, base] = await Promise.all([import('./cost.js'),
        saved?.base || api('/api/inquiry/' + batch + '/cost?revision=' + encodeURIComponent(form.revision), {cache:'no-store'})]);
      if (batch !== state.batch) return;
      if (!base.ready) throw new Error('配套报价或成本参数不完整，暂不计算总价。');
      state.cost = model.mountCost(root, base, form, button, downloadFilled,saved?.settings);
      if(saved)root.querySelector('.cost-caption').prepend('历史匹配 · ');
      if(!form.masked){
        await libraryReady;
        if(batch===state.batch)library.bind(root,batch,state.cost,saved?.plan,()=>batch===state.batch);
      }
    } catch (err) {
      if (batch !== state.batch) return;
      root.textContent = 'Cost Summary · ' + err.message + ' ';
      const retry = document.createElement('button');
      retry.className = 'btn btn-ghost sm';
      retry.textContent = '重新计算';
      retry.onclick = ()=>loadCost(saved);
      root.append(retry);
    }
  }

  async function downloadFilled() {
    const button = $('#downloadFilled'), batch = state.batch, form = state.form, cost = state.cost;
    if (!batch || !form || button.disabled) return;
    const settings = cost?.settings();
    if (cost && !settings) return;
    const label = button.textContent;
    button.disabled = true;
    button.textContent = '正在导出…';
    cost?.exporting(true);
    try {
      const res = await fetch('/api/inquiry/' + batch + '/filled.xlsx', settings ?
        {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(settings)} : {});
      if (!res.ok) {
        const detail = (await res.json()).detail;
        throw new Error(typeof detail==='string' ? detail : '请检查工时和费率后再导出');
      }
      const file = await res.blob();
      if (batch !== state.batch) return;
      const link = document.createElement('a');
      link.download = form.name.replace('空表', '已回填').replace('Blank', 'Filled');
      link.href = URL.createObjectURL(file);
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      markSteps(3, 3);
      toast(cost ? '已导出当前试算，Excel 金额核对一致' : '已导出部分回填表');
    } catch (e) {
      if (batch === state.batch) toast(e.message || '回填失败，请重新下载', 'error');
    } finally {
      if (batch === state.batch) {
        button.disabled = false;
        button.textContent = label;
        cost?.exporting(false);
      }
    }
  }

  function renderResults() {
    const rs = state.results;
    const total = rs.length;
    const counts = {};
    TIERS.forEach((t) => { counts[t.name] = 0; });
    rs.forEach((r) => { counts[r.tier] = (counts[r.tier] || 0) + 1; });

    $('#resultStats').innerHTML =
      '<div class="stat-cell"><span>清单行数</span><b>' + fmtInt.format(total) + '</b><small>已完成全部匹配</small></div>' +
      TIERS.map((t) => {
        const c = counts[t.name] || 0;
        const pct = total ? Math.round(c / total * 100) : 0;
        const cls = t.key === 'none' ? ' alert' : (t.key === 'exact' ? ' accent' : '');
        const note = state.form && !state.form.equipment && t.key === 'similar' ? '语义匹配' : t.note;
        return '<div class="stat-cell' + cls + '"><span>' + t.name + '</span><b>' + fmtInt.format(c) + '</b><small>' + pct + '% · ' + note + '</small></div>';
      }).join('');

    $('#distBar').innerHTML = TIERS.filter((t) => counts[t.name]).map((t) =>
      '<span class="dist-seg ' + t.key + '" style="width:' + (counts[t.name] / Math.max(total, 1) * 100).toFixed(2) + '%" title="' + t.name + ' ' + counts[t.name] + ' 行"></span>'
    ).join('');

    const filters = [{name:'全部', count:total}].concat(TIERS.map((t) => ({name:t.name, count:counts[t.name] || 0})));
    $('#tierFilters').innerHTML = filters.map((f) =>
      '<button type="button" class="fchip' + (state.tierFilter === f.name ? ' active' : '') + '" data-tier="' + f.name + '">' + f.name + '<b>' + f.count + '</b></button>'
    ).join('');

    setText('resultMeta', '共 ' + total + ' 行 · 批次 ' + String(state.batch || '').slice(0, 8).toUpperCase() + ' · 建议价需人工确认');
    $('#downloadDraft').href = '/api/inquiry/' + state.batch + '/draft.xlsx';
    const f = state.form;
    $('#resultTable th').textContent = f ? '回填格' : '行号';
    $('#resultSearch').placeholder = f ? '搜索设备 / 规格 / 报价索引' : '搜索产品 / 依据 / 说明';
    $('#formStats').hidden = $('#downloadFilled').hidden = !f;
    $('#downloadDraft').classList.toggle('btn-primary', !f);
    $('#downloadDraft').classList.toggle('btn-ghost', !!f);
    if (f?.equipment) {
      $('#downloadFilled').disabled = false;
      setText('formStats', f.name + ' · 回填 ' + f.filled + ' / ' + total +
        ' 行。按同币种历史中位价估算，未匹配留空。万元列自动换算，未注明币种和税别默认人民币未税，请核对规格。');
    } else if (f) {
      const usage = f.tokens == null ? '接口未返回用量' : fmtInt.format(f.tokens) + ' tokens';
      const pending = total - f.rules - f.ai;
      setText('formStats', f.name.split('_')[0] + '　规格核对 ' + f.rules + ' 行　AI 语义匹配 ' +
        f.ai + ' / ' + f.requested + ' 行　' + usage + '　人民币未税，成交优先，同档取最近一笔。' +
        (f.failed ? '模型调用失败，请重试。' : '') + (pending ? pending + ' 行待确认，单价留空。' : '') +
        (rs[0]?.scale === 10000 ? '原表自动换算为万元。' : '') +
        '回填 Excel 包含当前试算，草稿仅含设备匹配依据。');
    }
    const search = $('#resultSearch');
    if (search && search.value !== state.resultQuery) search.value = state.resultQuery;
    paintResultRows();
  }

  function paintResultRows() {
    const q = state.resultQuery.trim().toLowerCase();
    const list = state.results.map((r, i) => ({r, i})).filter(({r}) => {
      if (state.tierFilter !== '全部' && r.tier !== state.tierFilter) return false;
      if (!q) return true;
      return [r.product, r.tier, r.basis, r.explanation, r.sheet, r.ref].some((v) => String(v || '').toLowerCase().includes(q));
    });
    const body = $('#resultBody');
    if (!list.length) {
      body.innerHTML = '<tr><td colspan="7"><div class="table-empty"><span class="mark"></span><b>当前筛选条件下没有匹配行</b>试试切换档位或清空搜索关键词</div></td></tr>';
      setText('resultShown', '0');
      return;
    }
    body.innerHTML = list.map(({r, i}) => {
      const groups = r.currency_prices?.length ? r.currency_prices : [r];
      const money = state.form ? v => v.toLocaleString('zh-CN', {minimumFractionDigits:2,maximumFractionDigits:2}) : num;
      const price = groups.map(g => g.suggested_price == null ? '—' :
        money(g.suggested_price) + ' ' + esc(g.currency || '币种未标注')).join('<br>');
      const range = groups.map(g => g.price_range ?
        money(g.price_range[0]) + ' ~ ' + money(g.price_range[1]) + ' ' + esc(g.currency || '币种未标注') : '—').join('<br>');
      const k = tierKey(r.tier);
      const warn = k === 'none' ? ' none' : (k === 'weak' ? ' weak' : '');
      const confirmText = r.tier === '精确匹配'
        ? '可直接引用，建议复核报价日期与商务条款'
        : (r.tier === '无匹配' ? '无历史依据，需发起新询价并人工确认' : '该行为参考估算，报价前必须人工确认');
      return '<tr class="res-row' + warn + '" data-row="' + i + '">' +
          '<td class="mono dim">' + esc(r.target || r.row_index) + '</td>' +
          '<td><div class="prod">' + esc(r.product || '—') + '</div>' +
          (r.sheet ? '<div class="form-match">' + esc([r.sheet, r.method, r.matched_name, r.ref].filter(Boolean).join(' / ')) + '</div>' : '') + '</td>' +
          '<td><span class="tier-badge ' + k + '">' + esc(r.tier) + '</span></td>' +
          '<td class="mono price">' + price + '</td>' +
          '<td class="mono range">' + range + '</td>' +
          '<td class="basis">' + esc(r.basis || '—') + '</td>' +
          '<td><span class="row-toggle">详情 ＋</span></td>' +
        '</tr>' +
        '<tr class="detail-row" data-detail="' + i + '" hidden><td colspan="7"><div class="detail-panel">' +
          '<div class="detail-item"><span>匹配说明</span><b>' + esc(r.explanation || '—') + '</b></div>' +
          '<div class="detail-item"><span>参考依据</span><b>' + esc(r.basis || '—') + '</b></div>' +
          '<div class="detail-item"><span>价格区间（原币种）</span><b>' + range + '</b></div>' +
          '<div class="detail-item wide"><span>人工确认</span><b>' + confirmText + '</b></div>' +
        '</div></td></tr>';
    }).join('');
    setText('resultShown', list.length + ' / ' + state.results.length);
  }

  /* ---------- 数据管理 ---------- */
  function renderData() {
    const wrap = $('#dataTableWrap');
    if (!wrap) return;
    const q = state.dataQuery.trim().toLowerCase();
    const rows = state.files.filter((f) => !q ||
      [f.project_code, f.path, f.file_type, f.email_subject].some((v) => String(v || '').toLowerCase().includes(q)));
    if (!rows.length) {
      wrap.innerHTML = '<div class="table-empty"><span class="mark"></span><b>' +
        (state.files.length ? '没有匹配的文件' : '知识库暂无文件') + '</b>' +
        (state.files.length ? '试试更换关键词' : '请先运行导入管道，将历史报价写入知识库') + '</div>';
      return;
    }
      wrap.innerHTML = '<div class="table-wrap"><table class="data-table"><thead><tr>' +
        '<th>项目</th><th>来源文件</th><th>类型</th><th>明细</th><th>邮件主题</th><th>日期</th>' +
        '</tr></thead><tbody>' + rows.map((f) =>
          '<tr>' +
            '<td><span class="proj">' + esc(f.project_code || '—') + '</span></td>' +
            '<td><div class="file-name">' + esc(basename(f.path)) + '</div><div class="file-path"><a href="/api/source?path=' +
              encodeURIComponent(f.path) + '" target="_blank" rel="noopener" title="点击打开源文件">' + esc(f.path) + '</a></div></td>' +
            '<td><span class="type">' + esc(String(f.file_type || '').replace('.', '').toUpperCase() || '—') + '</span></td>' +
            '<td class="mono">' + num(f.item_count) + '</td>' +
            '<td class="muted-cell">' + esc(f.email_subject || '—') + '</td>' +
            '<td class="mono dim">' + esc(String(f.email_date || '').slice(0, 10) || '—') + '</td>' +
          '</tr>'
        ).join('') + '</tbody></table></div>';
  }

  async function loadOverview() {
    const results = await Promise.allSettled([
      api('/api/files'), api('/api/meta')
    ]);
    const ok = results[0].status === 'fulfilled' && results[1].status === 'fulfilled';
    if (results[0].status === 'fulfilled') state.files = results[0].value.files || [];
    if (results[1].status === 'fulfilled') state.meta = results[1].value;

    state.itemTotal = state.files.reduce((sum, f) => sum + (Number(f.item_count) || 0), 0);
    const projectNames = Array.from(new Set(
      ((state.meta && state.meta.projects) || state.files.map((f) => f.project_code))
        .filter((p) => p && p !== '_root')
    )).sort();
    const projectCount = projectNames.length;



    countUp('dProjects', projectCount);
    countUp('dFiles', state.files.length);
    countUp('dItems', state.itemTotal);
    chatUI.update(state.meta);

    const pill = $('#sysPill');
    pill.classList.toggle('off', !ok);
    setText('sysText', demo ? (ok ? '路演 · 模拟数据' : '模拟库异常') : (ok ? '知识库在线' : '知识库异常'));
    if (!ok) toast('知识库连接失败，请确认数据库与服务状态', 'error');
    renderData();
  }

  /* ---------- 数据脱敏 ---------- */
  function applyMaskState(st) {
    const on = !!(st && st.enabled);
    library?.mask(on);
    chatUI.mask(on);
    const box = $('#maskToggle');
    if (box) box.checked = on;
    const wrap = $('#maskToggleWrap');
    if (wrap) wrap.classList.toggle('on', on);
  }

  async function loadMaskState() {
    try {
      applyMaskState(await api('/api/masking'));
    } catch (e) {
      // 接口不可用时保持默认关闭，不打断页面加载
    }
  }

  /* ---------- 溯源 ---------- */
  function openSource(path) {
    if (!path) { toast('该来源没有可打开的文件', 'error'); return; }
    window.open('/api/source?path=' + encodeURIComponent(path), '_blank', 'noopener');
  }

  let helpTrigger;
  function openHelp() {
    helpTrigger = document.activeElement;
    $('#helpDrawer').inert = false;
    $('#helpDrawer').classList.add('open');
    $('#helpOverlay').classList.add('open');
    $('#helpDrawer').setAttribute('aria-hidden', 'false');
    $('#helpDrawer .drawer-body').scrollTop = 0;
    $('#helpClose').focus({preventScroll:true});
    syncLock();
  }

  function closeHelp() {
    if ($('#helpDrawer').inert) return;
    helpTrigger?.focus({preventScroll:true});
    $('#helpDrawer').inert = true;
    $('#helpDrawer').classList.remove('open');
    $('#helpOverlay').classList.remove('open');
    $('#helpDrawer').setAttribute('aria-hidden', 'true');
    syncLock();
  }

  function syncLock() {
    const locked = $('#helpDrawer').classList.contains('open');
    document.body.classList.toggle('lock', locked);
  }

  /* ---------- 事件 ---------- */
  function installEvents() {
    // 导航与示例指令
    document.addEventListener('click', (e) => {
      const qel = e.target.closest('[data-q]');
      if (qel) {
        const q = qel.getAttribute('data-q');
        if (!q) return;
        closeHelp();
        switchView('chat');
        setTimeout(() => chatUI.ask(q), 60);
        return;
      }
      const vel = e.target.closest('[data-view]');
      if (vel) {
        e.preventDefault();
        closeHelp();
        switchView(vel.getAttribute('data-view'));
      }
    });
    window.addEventListener('hashchange', () => {
      switchView(location.hash.replace('#', ''));
    });

    // 清单匹配
    const dropzone = $('#dropzone');
    const fileInput = $('#fileInput');
    dropzone.addEventListener('click', (e) => {
      if (e.target.closest('#pickFile')) return;
      fileInput.click();
    });
    $('#pickFile').addEventListener('click', (e) => { e.stopPropagation(); fileInput.click(); });
    dropzone.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); }
    });
    fileInput.addEventListener('change', () => {
      if (fileInput.files && fileInput.files[0]) selectFile(fileInput.files[0]);
    });
    ['dragenter', 'dragover'].forEach((ev) => dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      dropzone.classList.add('drag');
    }));
    ['dragleave', 'drop'].forEach((ev) => dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      dropzone.classList.remove('drag');
    }));
    dropzone.addEventListener('drop', (e) => {
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) selectFile(f);
    });
    $('#fileChip').addEventListener('click', (e) => {
      if (e.target.closest('#clearFile')) { e.stopPropagation(); clearFile(); }
    });
    $('#uploadBtn').addEventListener('click', doUpload);
    $('#resetInquiry').addEventListener('click', resetInquiry);
    $('#resultBody').addEventListener('click', (e) => {
      const row = e.target.closest('.res-row');
      if (!row) return;
      const i = row.getAttribute('data-row');
      const detail = $('#resultTable tr[data-detail="' + i + '"]');
      if (!detail) return;
      const willOpen = detail.hidden;
      detail.hidden = !willOpen;
      row.classList.toggle('open', willOpen);
      const toggle = $('.row-toggle', row);
      if (toggle) toggle.textContent = willOpen ? '收起 －' : '详情 ＋';
    });
    $('#tierFilters').addEventListener('click', (e) => {
      const chip = e.target.closest('[data-tier]');
      if (!chip) return;
      state.tierFilter = chip.getAttribute('data-tier');
      renderResults();
    });
    $('#resultSearch').addEventListener('input', (e) => {
      state.resultQuery = e.target.value;
      paintResultRows();
    });
    $('#downloadFilled').addEventListener('click', downloadFilled);
    $('#downloadDraft').addEventListener('click', () => {
      toast('正在生成报价建议草稿…');
      setTimeout(() => markSteps(3, 3), 700);
    });

    // 数据管理
    $('#dataSearch').addEventListener('input', (e) => {
      state.dataQuery = e.target.value;
      renderData();
    });
    $('#refreshData').addEventListener('click', () => {
      loadOverview().then(() => toast('数据已刷新'));
    });
    $('#maskToggle').addEventListener('change', async (e) => {
      const on = e.target.checked;
      try {
        const st = await api('/api/masking', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({enabled: on})
        });
        applyMaskState(st);
        if (demo && (state.form || state.uploading)) resetInquiry();
        toast(on
          ? '数据脱敏已开启，价格按随机系数缩放，对话请求使用替代标识'
          : '数据脱敏已关闭');
      } catch (err) {
        e.target.checked = !on;
        toast('切换失败：' + friendlyError(err.message || err), 'error');
      }
    });

    // 帮助抽屉与主题切换
    const themeBtn = $('#themeToggle');
    if (themeBtn) {
      themeBtn.addEventListener('click', () => {
        const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
        applyTheme(next, true);
      });
    }
    $('#helpBtn').addEventListener('click', openHelp);
    $('#helpClose').addEventListener('click', closeHelp);
    $('#helpOverlay').addEventListener('click', closeHelp);

    // 快捷键
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { closeHelp(); return; }
      if ($('.qi-dialog').open) return;
      const tag = (e.target.tagName || '').toLowerCase();
      if (['input','textarea','select'].includes(tag) || e.target.isContentEditable) return;
      if (e.key === '1') switchView('chat');
      else if (e.key === '2') switchView('inquiry');
      else if (e.key === '3') switchView('data');
    });
  }

  function applyTheme(theme, persist = false) {
    const isLight = theme === 'light';
    if (isLight) document.documentElement.dataset.theme = 'light';
    else delete document.documentElement.dataset.theme;
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.content = isLight ? 'light' : 'dark';
    const btn = $('#themeToggle');
    if (btn) {
      const label = isLight ? '切换深色主题' : '切换浅色主题';
      btn.setAttribute('aria-label', label);
      btn.title = label;
      btn.setAttribute('aria-pressed', String(isLight));
    }
    if (persist) {
      try { localStorage.setItem('qi-theme', isLight ? 'light' : 'dark'); } catch (e) {}
    }
    window.dispatchEvent(new CustomEvent('qi-theme-change', { detail: isLight ? 'light' : 'dark' }));
  }

  function init() {
    if (demo) {
      $('.brand-text small').textContent = '模拟数据演示';
      setText('sysText', '路演 · 模拟数据');
      loadDemoSamples();
    }
    applyTheme(document.documentElement.dataset.theme === 'light' ? 'light' : 'dark', false);
    installEvents();
    markSteps(0, 1);
    const initial = location.hash.replace('#', '');
    switchView(['chat','inquiry','data'].includes(initial) ? initial : 'chat');
    loadOverview();
    loadMaskState();
  }

  init();
})();
