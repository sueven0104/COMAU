(function(){
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const fmtInt = new Intl.NumberFormat('zh-CN');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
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
  const TIERS = [
    {name:'精确匹配', key:'exact', note:'核对后引用'},
    {name:'相似匹配', key:'similar', note:'同口径参考价'},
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

  const countFrames = new WeakMap();
  function countUp(id, target) {
    const el = $('#' + id);
    if (!el) return;
    if (countFrames.has(el)) {
      cancelAnimationFrame(countFrames.get(el));
      countFrames.delete(el);
    }
    const start = Number(String(el.textContent).replace(/[^\d]/g, '')) || 0;
    // 每次新数据落定只翻入一次。计数过程复用同一层，搜索时不触发。
    const digits = document.createElement('span');
    digits.textContent = fmtInt.format(start);
    el.replaceChildren(digits);
    if (reducedMotion.matches || state.view !== 'data' || start === target) {
      digits.textContent = fmtInt.format(target);
      return;
    }
    const t0 = performance.now();
    const tick = (t) => {
      const p = reducedMotion.matches || state.view !== 'data' ? 1 : Math.min(1, Math.max(0, t - t0) / 360);
      const v = Math.round(start + (target - start) * (1 - Math.pow(1 - p, 3)));
      digits.textContent = fmtInt.format(v);
      if (p < 1) countFrames.set(el, requestAnimationFrame(tick));
      else countFrames.delete(el);
    };
    countFrames.set(el, requestAnimationFrame(tick));
  }

  let costHubPromise = null;
  let costHubInstance = null;
  function ensureCostHub() {
    if (!costHubPromise) {
      costHubPromise = import('./cost-hub.js').then(({ createCostHub }) => {
        costHubInstance = createCostHub($('#costHubRoot'), { api, toast });
        return costHubInstance;
      });
    }
    return costHubPromise;
  }

  /* ---------- 视图 ---------- */
  function switchView(view) {
    if (!['chat','inquiry','cost','data'].includes(view)) view = 'chat';
    const changed = state.view !== view;
    state.view = view;
    const tabs = $$('.nav-btn');
    const nav = $('.nav');
    nav.style.setProperty('--tab-count', tabs.length);
    tabs.forEach((b, i) => {
      const active = b.dataset.view === view;
      b.classList.toggle('active', active);
      if (active) {
        b.setAttribute('aria-current', 'page');
        nav.style.setProperty('--active-tab', i);
      } else b.removeAttribute('aria-current');
    });
    $$('.view').forEach((v) => v.classList.toggle('active', v.id === 'view-' + view));
    if (location.hash !== '#' + view) history.replaceState(null, '', '#' + view);
    if (view === 'data') renderData();
    if (view === 'cost') {
      ensureCostHub().then(async (hub) => {
        await hub.ensureInit();
        hub.setAvailableBatch(state.batch);
      }).catch((e) => toast('成本测算加载失败：' + (e.message || e), 'error'));
    }
    window.scrollTo({top:0, behavior:changed || reducedMotion.matches ? 'instant' : 'smooth'});
    if (changed) window.dispatchEvent(new Event('qi-view-change'));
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
      if (/品牌|^brand$/i.test(h)) return 'col-brand';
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
        // Prefer the cited database row even if the generated table omits the brand.
        const supplier = cls.indexOf('col-sup');
        if (supplier >= 0 && cls.includes('col-price') && cls.includes('col-src')) {
          let brand = cls.indexOf('col-brand');
          if (brand < 0) {
            brand = supplier + 1;
            head.splice(brand, 0, '品牌');
            cls.splice(brand, 0, 'col-brand');
            rows.forEach(row => row.splice(brand, 0, '—'));
          }
          const source = cls.indexOf('col-src');
          for (const row of rows) {
            const record = cites[citeIndexOf(row[source], cites)];
            if (record && Object.hasOwn(record, 'brand')) row[brand] = esc(record.brand || '—');
          }
        }
        const cellHTML = (c, n) => {
          const v = c == null ? '' : c;
          if (cls[n] === 'col-brand') return '<td class="col-brand">' + v + '</td>';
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
            const st = /成交价/.test(t) ? 'ok' : /预估价/.test(t) ? 'wait'
              : /本次报价|历史报价/.test(t) ? 'quote' : /未标注/.test(t) ? 'neutral'
              : /无|缺|未|失|否|^0$/.test(t) ? 'bad'
              : (/待|询|pending/i.test(t) ? 'wait'
              : (/有|在|匹|可|是|ok|✓/i.test(t) ? 'ok' : 'neutral'));
            inner = '<span class="st st-' + st + '">' + (inner || '—') + '</span>';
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
      if (n === activeNo) s.setAttribute('aria-current', 'step');
      else s.removeAttribute('aria-current');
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
    const fillBtn = $('#fillFromDraftBtn');
    if (fillBtn) { fillBtn.hidden = true; fillBtn.disabled = false; fillBtn.textContent = '上传草稿回填原表'; }
    state.file = null;
    state.confirmedDraftFile = null;
    state.batch = null;
    costHubInstance?.setAvailableBatch(null);
    state.results = [];
    updateMatchChart = null;
    $('#matchChart').replaceChildren();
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
    if (demo) $('#uploadBtn').scrollIntoView({block:'nearest', behavior:reducedMotion.matches ? 'instant' : 'smooth'});
  }

  async function loadDemoSamples() {
    const panel = $('.demo-samples');
    $('#view-inquiry .view-head p').textContent = '上传客户原表或选用内置样例，从模拟库匹配建议价。';
    $('#stepper [data-step="3"] b').textContent = '草稿与回填';
    $('#stepper [data-step="3"] small').textContent = '审阅草稿或回填干净原表';
    $('#dropzone p').textContent = '可上传设备表或普通清单，单个文件不超过 20 MB';
    $('.upload-actions .hint').textContent = '在 Excel 草稿中确认价格后，可按原格式回填。';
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
    // 上传接口一次性返回结果，处理期间只计时，不按秒数推测当前步骤。
    $$('#procSteps .ps').forEach(el => el.classList.remove('active', 'done'));
    const t0 = performance.now();
    $('#procElapsed').textContent = '0.0s';
    procTimer = setInterval(() => {
      const s = (performance.now() - t0) / 1000;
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
      if (costHubInstance) costHubInstance.setAvailableBatch(state.batch);
      if (state.form && !state.form.equipment) loadCost();
      toast('匹配完成，共 ' + fmtInt.format(data.count || state.results.length) + ' 行');
      setTimeout(() => {
        const el = $('#resultStage');
        if (el && state.view === 'inquiry' && state.request === request) el.scrollIntoView({behavior: reducedMotion.matches ? 'auto' : 'smooth', block:'start'});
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

  async function uploadDraftAndFill(file, url, button) {
    if (!file || !button || button.disabled) return;
    if (!/\.xls[xm]$/i.test(file.name)) { toast('仅支持 .xlsx 或 .xlsm 草稿文件', 'error'); return; }
    const batch = state.batch;
    const label = button.textContent;
    button.disabled = true;
    button.textContent = '正在回填…';
    try {
      const fd = new FormData();
      fd.append('file', file);
      const res = await fetch(url, {method:'POST', body: fd});
      if (!res.ok) {
        let detail = '回填失败，请检查草稿文件';
        try {
          const body = await res.json();
          if (typeof body.detail === 'string') detail = body.detail;
        } catch {}
        throw new Error(detail);
      }
      const blob = await res.blob();
      const cd = res.headers.get('Content-Disposition') || '';
      const utf8Match = cd.match(/filename\*=UTF-8''([^;]+)/i);
      const name = utf8Match ? decodeURIComponent(utf8Match[1]) : file.name.replace(/_核价草稿(?=\.xls[xm]$)/i, '') .replace(/(\.xls[xm])$/i, '_已回填$1');
      const link = document.createElement('a');
      link.download = name;
      link.href = URL.createObjectURL(blob);
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      const filled = Number(res.headers.get('X-Fill-Filled') || 0);
      const total = Number(res.headers.get('X-Fill-Total') || 0);
      const modified = Number(res.headers.get('X-Fill-Modified') || 0);
      const added = Number(res.headers.get('X-Fill-Added') || 0);
      const cleared = Number(res.headers.get('X-Fill-Cleared') || 0);
      const parts = [];
      if (modified) parts.push('改价 ' + modified);
      if (added) parts.push('补填 ' + added);
      if (cleared) parts.push('清空 ' + cleared);
      markSteps(3, 3);
      if (batch && state.batch === batch && url === '/api/inquiry/' + batch + '/fill-from-draft') {
        state.confirmedDraftFile = file;
      }
      toast('已按草稿回填干净原表：共填 ' + filled + ' / ' + total + ' 行' + (parts.length ? '（' + parts.join('、') + '）' : '') + '，可前往「成本测算」带入该确认价');
    } catch (e) {
      toast(e.message || '草稿回填失败，请重试', 'error');
    } finally {
      button.disabled = false;
      button.textContent = label;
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

  let updateMatchChart;
  function renderResults() {
    const rs = state.results;
    const total = rs.length;
    const counts = {};
    TIERS.forEach((t) => { counts[t.name] = 0; });
    rs.forEach((r) => { counts[r.tier] = (counts[r.tier] || 0) + 1; });

    const filters = [{name:'全部', key:'all', count:total}, ...TIERS.map(t => ({...t, count:counts[t.name]}))];
    $('#resultStats').innerHTML = filters.map(t => {
      const pct = matchShare(t.count, total);
      const note = state.form && !state.form.equipment && t.key === 'similar' ? '语义匹配' : t.note;
      return '<button type="button" class="stat-cell ' + t.key + '" data-tier="' + t.name +
        '"><span>' + (t.key === 'all' ? '清单行数' : t.name) + '</span><b>' + fmtInt.format(t.count) +
        '</b><small>' + (note ? esc(pct) + ' · ' + note : '按清单行数统计') + '</small></button>';
    }).join('');

    const bar = $('#distBar');
    bar.removeAttribute('aria-hidden');
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', '按匹配档位筛选清单');
    // 每档仅一个控件，短清单按行数画刻度，长清单只保留真实占比。
    bar.innerHTML = TIERS.filter(t => counts[t.name]).map(t => {
      const n = counts[t.name], label = t.name + ' ' + n + ' 行';
      return '<button type="button" class="dist-seg ' + t.key + '" data-tier="' + t.name +
        '" style="flex:' + n + ';--marks:' + (total <= 64 ? n : 1) + '" title="' + label + '" aria-label="' + label + '"></button>';
    }).join('');

    $('#tierFilters').innerHTML = filters.map((f) =>
      '<button type="button" class="fchip" data-tier="' + f.name + '">' + f.name + '<b>' + f.count + '</b></button>'
    ).join('');

    setText('resultMeta', '共 ' + total + ' 行 · 批次 ' + String(state.batch || '').slice(0, 8).toUpperCase() + ' · 建议价需人工确认');
    $('#downloadDraft').href = '/api/inquiry/' + state.batch + '/draft.xlsx';
    const f = state.form;
    $('#resultTable th').textContent = f ? '回填格' : '行号';
    $('#resultSearch').placeholder = f ? '搜索设备 / 规格 / 报价索引' : '搜索产品 / 依据 / 说明';
    $('#formStats').hidden = $('#downloadFilled').hidden = !f;
    const isProdEquipment = !!(f && f.equipment);
    $('#fillFromDraftBtn').hidden = !isProdEquipment;
    $('#downloadFilled').textContent = isProdEquipment ? '直接回填原表' : '下载回填原表';
    $('#downloadFilled').classList.toggle('btn-primary', !isProdEquipment);
    $('#downloadFilled').classList.toggle('btn-ghost', isProdEquipment);
    $('#downloadDraft').classList.toggle('btn-primary', !f || isProdEquipment);
    $('#downloadDraft').classList.toggle('btn-ghost', !!(f && !isProdEquipment));
    if (isProdEquipment) {
      $('#downloadFilled').disabled = false;
      setText('formStats', f.name + ' · 匹配 ' + f.filled + ' / ' + total +
        ' 行。建议先下载草稿审阅并修改「修改单价」列（改动自动标黄），完成后点「上传草稿回填原表」生成无色干净正式表。');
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
    updateMatchChart = renderMatchChart($('#matchChart'), rs, TIERS, (tier, index) => {
      state.tierFilter = tier;
      // A row on the complete batch map can be outside the current text search.
      if (index != null) state.resultQuery = search.value = '';
      syncTierFilter();
      if (index == null) return;
      const row = $('#resultBody [data-row="' + index + '"]');
      if (!row) return;
      toggleMatchDetail(row);
      $('.row-toggle', row).focus({preventScroll:true});
      row.scrollIntoView({block:'center'});
    });
    syncTierFilter();
  }

  function syncTierFilter() {
    updateMatchChart?.(state.tierFilter);
    for (const id of ['#resultStats', '#distBar', '#tierFilters']) {
      for (const button of $(id).children) {
        const selected = button.dataset.tier === state.tierFilter;
        button.classList.toggle('active', selected);
        button.setAttribute('aria-pressed', String(selected));
      }
    }
    $('#distBar').classList.toggle('filtered', state.tierFilter !== '全部');
    paintResultRows();
    revealTableRows($('#resultBody'), 2);
  }

  // 清单每条记录后还有一行详情。最多处理前四条记录，输入搜索词不播入场。
  function revealTableRows(body, stride = 1) {
    if (reducedMotion.matches || document.hidden) return;
    for (let i = 0; i < 4; i++) {
      const row = body.rows[i * stride];
      if (!row) break;
      row.style.setProperty('--row-delay', i * 28 + 'ms');
      row.classList.add('row-arrive');
    }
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
    // 普通清单的凭证以分号分隔。设备表和自由文本依据保留原文。
    const formatBasis = source => {
      const parts = String(source || '—').split('；');
      const records = parts.map(part => part.match(/^([^/]+)\/(.+)\/(\d{4}-\d{2}-\d{2}|\?)\/([^/]+)$/));
      if (!records.every(Boolean)) return {summary:esc(source || '—'), full:esc(source || '—')};
      const lines = records.map(([, project, supplier, date, status]) =>
        '<span class="basis-record">' + esc(project + ' · ' + supplier) +
        '<small>' + esc(date + ' · ' + status) + '</small></span>');
      const extra = lines.length > 1 ? '<small class="basis-extra">另 ' + (lines.length - 1) + ' 条依据</small>' : '';
      return {summary:lines[0] + extra, full:lines.join('')};
    };
    body.innerHTML = list.map(({r, i}) => {
      const groups = r.currency_prices?.length ? r.currency_prices : [r];
      const basis = formatBasis(r.basis);
      const target = esc(r.target || r.row_index);
      // Bind each suggestion to the range and terms of the same price group.
      // Independent stacks of prices and ranges drift apart as labels wrap.
      const prices = groups.map(g => {
        const amount = g.suggested_price == null ? '待核价' : num(g.suggested_price);
        const tax = g.tax_included === 1 ? '含税' : g.tax_included === 0 ? '未税' : '税别待核';
        const label = g.confidence_label || r.confidence_label;
        const scope = esc([g.currency || '币种未标注', g.unit].filter(Boolean).join(' / '));
        const range = g.price_range ? num(g.price_range[0]) + ' ~ ' + num(g.price_range[1]) : '—';
        const note = esc([tax, label !== amount && label].filter(Boolean).join(' · '));
        return {
          main:'<div class="match-offer"><span class="price"><small>' + scope + '</small><strong>' + amount +
            '</strong></span><span class="range">' + range + '</span><small class="match-terms">' + note + '</small></div>',
          detail:'<div class="match-range">' + scope + ' · ' + tax + '<br>' + range + '</div>'
        };
      });
      const k = tierKey(r.tier);
      const warn = k === 'none' ? ' none' : (k === 'weak' ? ' weak' : '');
      const confirmText = groups.length > 1
        ? '存在多组计价口径，须按币种、单位和税别核定一组价格'
        : r.tier === '精确匹配' && r.suggested_price != null
        ? '请复核计价口径、报价日期与商务条款'
        : (r.tier === '无匹配' ? '无历史依据，需发起新询价并人工确认' : '该行为参考估算，报价前必须人工确认');
      return '<tr class="res-row' + warn + '" data-row="' + i + '">' +
          '<td class="match-target"><span class="match-mobile">' + (r.target ? '回填格 ' : '行号 ') + '</span>' + target + '</td>' +
          '<td class="match-product"><div class="prod" id="match-product-' + i + '">' + esc(r.product || '—') + '</div>' +
          (r.sheet ? '<div class="form-match">' + esc([r.sheet, r.method, r.matched_name].filter(Boolean).join(' / ')) +
            (r.ref ? ' / <span class="match-ref">' + esc(r.ref) + '</span>' : '') + '</div>' : '') + '</td>' +
          '<td class="match-tier"><span class="tier-badge ' + k + '">' + esc(r.tier) + '</span></td>' +
          '<td class="match-prices" colspan="2"><div class="match-mobile"><span>建议价</span><span>价格区间</span></div>' +
            prices.map(p => p.main).join('') + '</td>' +
          '<td class="basis"><span class="match-mobile">参考依据</span><div class="basis-preview">' + basis.summary + '</div></td>' +
          '<td class="match-action"><button type="button" class="row-toggle" aria-expanded="false" aria-describedby="match-product-' + i +
            '" aria-controls="match-detail-' + i + '">详情 ＋</button></td>' +
        '</tr>' +
        '<tr class="detail-row" id="match-detail-' + i + '" data-detail="' + i + '" hidden><td colspan="7"><div class="detail-fold"><div class="detail-panel">' +
          '<div class="detail-item"><span>匹配说明</span><b>' + esc(r.explanation || '—') + '</b></div>' +
          '<div class="detail-item"><span>参考依据</span><b>' + basis.full + '</b></div>' +
          '<div class="detail-item"><span>价格区间（原币种）</span>' + prices.map(p => p.detail).join('') + '</div>' +
          '<div class="detail-item wide"><span>人工确认</span><b>' + confirmText + '</b></div>' +
        '</div></div></td></tr>';
    }).join('');
    setText('resultShown', list.length + ' / ' + state.results.length);
  }

  function toggleMatchDetail(row) {
    const detail = row.nextElementSibling;
    const fold = $('.detail-fold', detail);
    const toggle = $('.row-toggle', row);
    const open = row.classList.toggle('open');
    toggle.setAttribute('aria-expanded', String(open));
    toggle.textContent = open ? '收起 －' : '详情 ＋';
    const running = fold.getAnimations?.()[0];
    if (reducedMotion.matches || !fold.animate) {
      running?.cancel();
      detail.hidden = !open;
      return;
    }
    // 连点只改变播放方向，沿用当前高度，避免重复测量整表。
    if (running) {
      running.reverse();
      return;
    }
    detail.hidden = false;
    const motion = fold.animate([
      {height:'0px', opacity:0, transform:'perspective(1050px) translateZ(-38px) rotateX(-34deg)'},
      {height:fold.scrollHeight + 'px', opacity:1, transform:'perspective(1050px) translateZ(0) rotateX(0)'}
    ], {duration:270, easing:'cubic-bezier(.3,0,.2,1)', direction:open ? 'normal' : 'reverse'});
    motion.onfinish = () => { detail.hidden = !row.classList.contains('open'); };
  }

  reducedMotion.addEventListener('change', () => {
    if (reducedMotion.matches) {
      $$('.detail-row:not([hidden]) .detail-fold').forEach(fold => {
        fold.getAnimations?.().forEach(motion => motion.finish());
      });
    }
  });

  /* ---------- 数据管理 ---------- */
  const updateLibraryPlots = QuoteCharts.library($('.library-plots'), api);
  let displayedFiles, displayedQuery, overviewVersion = 0, filePage = 0;
  function renderData(page) {
    const wrap = $('#dataTableWrap');
    if (!wrap || state.view !== 'data') return;
    if (!displayedFiles && (!overviewVersion || $('#view-data').getAttribute('aria-busy') === 'true')) return;
    if (state.meta) updateLibraryPlots(state.meta);
    const q = state.dataQuery.trim().toLowerCase();
    const filesChanged = displayedFiles !== state.files;
    if (page == null && !filesChanged && displayedQuery === q) return;
    if (filesChanged || displayedQuery !== q) page = 0;
    displayedFiles = state.files;
    displayedQuery = q;
    const rows = state.files.filter((f) => !q ||
      [f.project_code, f.path, f.file_type, f.email_subject].some((v) => String(v || '').toLowerCase().includes(q)));
    const picker = $('#filePageSize');
    picker.hidden = state.files.length <= 10;
    const size = Number(picker.value) || rows.length || 1;
    const pages = Math.ceil(rows.length / size);
    filePage = Math.max(0, Math.min(page, pages - 1));
    $('.file-pages').hidden = pages <= 1;
    $('#filePrev').disabled = filePage === 0;
    $('#fileNext').disabled = filePage + 1 >= pages;
    setText('filePage', pages ? '第 ' + (filePage + 1) + ' / ' + pages + ' 页' : '');
    setText('fileCount', q ? rows.length + ' / ' + state.files.length : rows.length + ' 份');
    if (!rows.length) {
      wrap.innerHTML = '<div class="table-empty"><span class="mark"></span><b>' +
        (state.files.length ? '没有匹配的文件' : '知识库暂无文件') + '</b>' +
        (state.files.length ? '试试更换关键词' : '请先运行导入管道，将历史报价写入知识库') + '</div>';
      return;
    }
    // Keep columns stable while filtering. Only mail imports supply subjects or dates.
    const visibleFiles = rows.slice(filePage * size, (filePage + 1) * size);
    const hasSubject = state.files.some(f => f.email_subject);
    const hasDate = state.files.some(f => f.email_date);
    wrap.innerHTML = '<div class="table-wrap"><table class="data-table" aria-label="已入库来源文件"><thead><tr>' +
      '<th>项目</th><th>来源文件</th><th>类型</th><th>明细行数</th>' +
      (hasSubject ? '<th>邮件主题</th>' : '') + (hasDate ? '<th>邮件日期</th>' : '') +
      '</tr></thead><tbody>' + visibleFiles.map(f => {
        const path = String(f.path || '');
        const split = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\')) + 1;
        return '<tr>' +
          '<td><span class="proj">' + esc(f.project_code || '—') + '</span></td>' +
          '<td class="file-path"><a class="file-name" href="/api/source?path=' +
              encodeURIComponent(f.path) + '" target="_blank" rel="noopener" title="打开原件 · ' + esc(path) + '">' +
              esc(path.slice(split) || path || '—') + '<span aria-hidden="true"> ↗</span></a>' +
            (split ? '<small>' + esc(path.slice(0, split)) + '</small>' : '') + '</td>' +
          '<td><span class="type">' + esc(String(f.file_type || '').replace('.', '').toUpperCase() || '—') + '</span></td>' +
          '<td class="file-count">' + num(f.item_count) + '</td>' +
          (hasSubject ? '<td class="file-subject">' + (esc(f.email_subject) || '<span>—</span>') + '</td>' : '') +
          (hasDate ? '<td class="file-date">' + (esc(String(f.email_date || '').slice(0, 10)) || '<span>—</span>') + '</td>' : '') +
        '</tr>';
      }).join('') + '</tbody></table></div>';
    if (filesChanged) revealTableRows($('tbody', wrap));
  }

  async function loadOverview() {
    const version = ++overviewVersion;
    $('#view-data').setAttribute('aria-busy', 'true');
    const results = await Promise.allSettled([
      api('/api/files'), api('/api/meta')
    ]);
    if (version !== overviewVersion) return false;
    $('#view-data').removeAttribute('aria-busy');
    const ok = results[0].status === 'fulfilled' && results[1].status === 'fulfilled';
    if (results[0].status === 'fulfilled') state.files = results[0].value.files || [];
    if (results[1].status === 'fulfilled') state.meta = results[1].value;

    state.itemTotal = state.files.reduce((sum, f) => sum + (Number(f.item_count) || 0), 0);
    const projectNames = Array.from(new Set(
      ((state.meta && state.meta.projects) || state.files.map((f) => f.project_code))
        .filter((p) => p && p !== '_root')
    )).sort();
    countUp('dProjects', projectNames.length);
    countUp('dFiles', state.files.length);
    countUp('dItems', state.itemTotal);
    chatUI.update(state.meta);

    const pill = $('#sysPill');
    pill.classList.toggle('off', !ok);
    setText('sysText', demo ? (ok ? '路演 · 模拟数据' : '模拟库异常') : (ok ? '知识库在线' : '知识库异常'));
    if (!ok) toast('知识库连接失败，请确认数据库与服务状态', 'error');
    renderData();
    return ok;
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
  function showGuide(view) {
    const body = $('#helpDrawer .drawer-body');
    const section = $('.guide [data-view="' + view + '"]', body)?.closest('.guide');
    if (!section) return;
    $$('.guide', body).forEach(el => el.classList.toggle('is-topic', el === section));
    $$('.guide-index button').forEach(button => {
      if (button.dataset.guide === view) button.setAttribute('aria-current', 'location');
      else button.removeAttribute('aria-current');
    });
    body.scrollTop = section.offsetTop - body.firstElementChild.offsetTop;
  }

  function openHelp() {
    helpTrigger = document.activeElement;
    $('#helpDrawer').inert = false;
    $('#helpDrawer').classList.add('open');
    $('#helpOverlay').classList.add('open');
    $('#helpDrawer').setAttribute('aria-hidden', 'false');
    showGuide(state.view);
    $('#helpClose').focus({preventScroll:true});
    syncLock();
  }

  function closeHelp() {
    if ($('#helpDrawer').inert) return;
    $('#helpDrawer').inert = true;
    $('#helpDrawer').classList.remove('open');
    $('#helpOverlay').classList.remove('open');
    $('#helpDrawer').setAttribute('aria-hidden', 'true');
    syncLock();
    helpTrigger?.focus({preventScroll:true});
  }

  function syncLock() {
    const locked = $('#helpDrawer').classList.contains('open');
    document.body.classList.toggle('lock', locked);
    $$('.topbar, main, .foot').forEach(el => { el.inert = locked; });
  }

  /* ---------- 事件 ---------- */
  function installEvents() {
    $$('.guide-index button').forEach(button => button.addEventListener('click', () => {
      showGuide(button.dataset.guide);
      $('.guide [data-view="' + button.dataset.guide + '"]').focus({preventScroll:true});
    }));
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
      if (e.target === dropzone && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); fileInput.click(); }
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
      if (e.target.closest('#clearFile')) { e.stopPropagation(); clearFile(); $('#pickFile').focus({preventScroll:true}); }
    });
    $('#uploadBtn').addEventListener('click', doUpload);
    $('#resetInquiry').addEventListener('click', resetInquiry);
    $('#resultBody').addEventListener('click', (e) => {
      const row = e.target.closest('.res-row');
      if (row) toggleMatchDetail(row);
    });
    $('#resultStage').addEventListener('click', (e) => {
      const chip = e.target.closest('[data-tier]');
      if (!chip || state.tierFilter === chip.dataset.tier) return;
      state.tierFilter = chip.dataset.tier;
      syncTierFilter();
    });
    $('#resultSearch').addEventListener('input', (e) => {
      state.resultQuery = e.target.value;
      paintResultRows();
    });
    $('#downloadFilled').addEventListener('click', downloadFilled);
    const openCostHubBtn = $('#openCostHubBtn');
    if (openCostHubBtn) {
      openCostHubBtn.addEventListener('click', async () => {
        switchView('cost');
        try {
          const hub = await ensureCostHub();
          if (state.confirmedDraftFile) {
            await hub.openFromFile(state.confirmedDraftFile);
          } else if (state.batch) {
            await hub.openFromBatch(state.batch, { autoHint: true });
          } else {
            await hub.ensureInit();
          }
        } catch (err) {
          toast('进入成本测算失败：' + (err.message || err), 'error');
        }
      });
    }
    const fillFromDraftBtn = $('#fillFromDraftBtn');
    const draftUploadInput = $('#draftUploadInput');
    if (fillFromDraftBtn && draftUploadInput) {
      fillFromDraftBtn.addEventListener('click', () => draftUploadInput.click());
      draftUploadInput.addEventListener('change', () => {
        const file = draftUploadInput.files && draftUploadInput.files[0];
        draftUploadInput.value = '';
        if (file && state.batch) {
          uploadDraftAndFill(file, '/api/inquiry/' + state.batch + '/fill-from-draft', fillFromDraftBtn);
        }
      });
    }
    const standaloneFillBtn = $('#standaloneFillBtn');
    const standaloneDraftInput = $('#standaloneDraftInput');
    if (standaloneFillBtn && standaloneDraftInput) {
      standaloneFillBtn.addEventListener('click', () => standaloneDraftInput.click());
      standaloneDraftInput.addEventListener('change', () => {
        const file = standaloneDraftInput.files && standaloneDraftInput.files[0];
        standaloneDraftInput.value = '';
        if (file) {
          uploadDraftAndFill(file, '/api/inquiry/fill-from-draft', standaloneFillBtn);
        }
      });
    }
    $('#downloadDraft').addEventListener('click', () => {
      toast('正在生成报价建议草稿…');
      setTimeout(() => markSteps(3, 3), 700);
    });

    // 数据管理
    function turnFilePage(offset) {
      renderData(filePage + offset);
      $('#dataTableWrap .file-name')?.focus({preventScroll:true});
      $('.file-head').scrollIntoView({block:'start', behavior:'instant'});
    }
    $('#filePageSize').addEventListener('change', () => renderData(0));
    $('#filePrev').addEventListener('click', () => turnFilePage(-1));
    $('#fileNext').addEventListener('click', () => turnFilePage(1));
    $('#findFile').addEventListener('click', () => {
      $('#dataSearch').focus({preventScroll:true});
      $('.file-head').scrollIntoView({block:'start', behavior:reducedMotion.matches ? 'instant' : 'smooth'});
    });
    $('#dataSearch').addEventListener('input', (e) => {
      state.dataQuery = e.target.value;
      renderData();
    });
    $('#refreshData').addEventListener('click', () => {
      loadOverview().then(ok => { if (ok) toast('数据已刷新'); });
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

    // The Site handles its own sign-out and tab notifications in ai.js.
    if (!window.roadshow) {
      const channel = window.BroadcastChannel ? new BroadcastChannel('qi-access') : null;
      const leave = () => {
        document.body.replaceChildren();
        location.replace('/');
      };
      if (channel) channel.onmessage = e => { if (e.data === 'logout') leave(); };
      $('#signOut').onclick = async () => {
        if (!confirm('确认退出登录？未保存的试算将被清空。')) return;
        try {
          await api('/api/logout', {method:'POST', headers:{'Content-Type':'application/json', 'X-QuoteIntel':'roadshow'}, body:'{}'});
          channel?.postMessage('logout');
          leave();
        } catch { toast('退出失败，请稍后重试', 'error'); }
      };
      window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
      document.addEventListener('visibilitychange', async () => {
        if (document.hidden) return;
        try {
          const info = await api('/api/environment', {cache:'no-store'});
          if (!info.samples) leave();
        } catch { /* A network interruption does not end the session. */ }
      });
    }

    // 帮助抽屉与主题切换
    const themeBtn = $('#themeToggle');
    if (themeBtn) {
      themeBtn.addEventListener('click', () => {
        const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
        const update = () => applyTheme(next, true);
        if (reducedMotion.matches || !document.startViewTransition) return update();
        const box = themeBtn.getBoundingClientRect();
        document.documentElement.style.setProperty('--theme-origin',
          (box.left + box.width / 2) + 'px ' + (box.top + box.height / 2) + 'px');
        // Resizing or switching again can skip a snapshot. The DOM update still runs.
        document.startViewTransition(update).ready.catch(() => {});
      });
    }
    $('#helpBtn').addEventListener('click', openHelp);
    $('#helpClose').addEventListener('click', closeHelp);
    $('#helpOverlay').addEventListener('click', closeHelp);

    // 快捷键
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { closeHelp(); return; }
      if ($('.qi-dialog').open || !$('#helpDrawer').inert) return;
      const tag = (e.target.tagName || '').toLowerCase();
      if (['input','textarea','select'].includes(tag) || e.target.isContentEditable) return;
      if (e.key === '1') switchView('chat');
      else if (e.key === '2') switchView('inquiry');
      else if (e.key === '3') switchView('cost');
      else if (e.key === '4') switchView('data');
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
    switchView(['chat','inquiry','cost','data'].includes(initial) ? initial : 'chat');
    loadOverview();
    loadMaskState();
  }

  init();
})();
