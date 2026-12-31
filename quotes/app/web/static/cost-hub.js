/**
 * QuoteIntel 智能成本测算中枢（独立「成本测算」页签）
 * 一个入口、两套计算引擎（Top-Down 历史模型 + Bottom-Up 工程工时）、对比融合、商务模拟与原版 V13 (.xlsm) 无损导出
 */
const fmtMoney = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const fmtInt = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 });
const fmtDec = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 });
const money = (v) => Number.isFinite(v) ? fmtMoney.format(Math.abs(v) < 0.005 ? 0 : v) : '—';
const pct = (v) => Number.isFinite(v) ? (v * 100).toFixed(2) + '%' : '—';
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));

const BUCKET_META = [
  { key: 'material',      label: '采购及成套设备',   color: '#8fa2ff', rows: ['D4', 'D5', 'D14', 'D17'] },
  { key: 'manufacturing', label: '机械制造与加工',   color: '#6bb8ff', rows: ['D6'] },
  { key: 'controls_mat',  label: '电气物料与硬件',   color: '#54c7e8', rows: ['D10'] },
  { key: 'labour',        label: '人工与项目管理',   color: '#53cbaf', rows: ['D7', 'D8', 'D9', 'D11', 'D12', 'D15'] },
  { key: 'other',         label: '其他费用/财务/投标', color: '#c99bea', rows: ['D13', 'D16', 'D18', 'D19'] },
  { key: 'allowances',    label: '通胀/风险/间接费', color: '#ed8999', rows: ['D20', 'D22', 'D23'] },
  { key: 'duties',        label: '海外税费',        color: '#f0b44c', rows: ['D21'] },
];

const ANCHOR_OPTIONS = [
  { key: 'D4',  label: 'D4 国内采购' },
  { key: 'D10', label: 'D10 电气物料' },
  { key: 'D6',  label: 'D6 机械制造' },
  { key: 'D17', label: 'D17 备件' },
  { key: 'D5',  label: 'D5 当地采购' },
];

const DRAFT_BUCKET_OPTIONS = [
  { key: 'D4',   label: 'D4 · 国内采购 (Comau China)' },
  { key: 'D10',  label: 'D10 · 电气物料 (Control Material)' },
  { key: 'D6',   label: 'D6 · 机械制造 (Manufacturing)' },
  { key: 'D17',  label: 'D17 · 备件 (Spare parts)' },
  { key: 'D5',   label: 'D5 · 当地采购 (Local Comau)' },
  { key: 'SKIP', label: '不计入采购锚点' },
];

const BU_STAGES = ['全部', '机械设计', '电气设计', '厂内安装调试', '客户现场', '项目管理', '培训与陪产'];

const BU_DIRECT_FIELDS = [
  { key: 'D4',            label: 'D4 国内采购 (元)' },
  { key: 'D5',            label: 'D5 当地采购 (元)' },
  { key: 'D6',            label: 'D6 机械制造 (元)' },
  { key: 'D10',           label: 'D10 电气物料 (元)' },
  { key: 'D13',           label: 'D13 机电安装总包 (元)' },
  { key: 'D14',           label: 'D14 设备总包 (元)' },
  { key: 'D17',           label: 'D17 备件 (元)' },
  { key: 'D18',           label: 'D18 财务费用 (元)' },
  { key: 'D19',           label: 'D19 投标费用 (元)' },
  { key: 'pack_freight',  label: '包装与运输 (元)' },
  { key: 'measurement',   label: '现场测量 (元)' },
  { key: 'lifting',       label: '叉车及吊装 (元)' },
  { key: 'consumables',   label: '安装辅材 (元)' },
  { key: 'certification', label: '认证费用 (元)' },
  { key: 'workshop_rent', label: '额外场租 (元)' },
];

export function createCostHub(root, { api, toast }) {
  let config = null;
  let calcSeq = 0;
  let calcTimer = null;
  let buStage = '全部';
  let plansCache = [];
  let baselinePlanId = null;

  const st = {
    business: 'biw',        // 'biw' | 'powertrain'
    region: 'overseas',     // 'domestic' | 'overseas'
    engineView: 'topdown',  // 'topdown' | 'bottomup' | 'hybrid'
    anchor_amount: 15700000,
    anchor_rows: ['D4', 'D10'],
    anchor_breakdown: {},
    use_anchor_breakdown: false,
    parsed_list: null,
    meta: { client: 'COMAU Customer', project: '焊装项目 · 海外交付', commodity: 'BIW', robot_qty: 40, plc_qty: 4 },
    rates: { inflation: 0.01, duty_rate: 0.1375, contingency: 0.01, overhead: 0.0149, margin: 0.13, vat_rate: 0.13, warranty_rate: 0.0025, quality_rate: 0.0020 },
    fx: { eur_cny: 7.694, usd_cny: 7.20 },
    topdown: { weights: {}, locked_amounts: {}, edited_share: null },
    bottomup: { jobs: [], direct_inputs: {}, travel_rate: 158.3333, touched_rows: [] },
    fusion: { default_mode: 'topdown', sources: {}, manual_amounts: {} },
    fca: { best_discounts: {}, bid_discounts: {}, best_margin: 0.13, bid_margin: 0.13, target_price: 0, target_margin: 0.13 },
    opp_risk: [],
    result: null,
  };

  function presetOf(b = st.business, r = st.region) {
    return config.presets[`${b}_${r}`];
  }

  function applyPreset(b, r, { keepAnchor = true, keepMeta = false } = {}) {
    st.business = b;
    st.region = r;
    const p = presetOf(b, r);
    st.topdown.weights = { ...p.direct_weights };
    st.topdown.locked_amounts = {};
    st.topdown.edited_share = null;
    st.rates = { ...p.rates };
    st.fx = { ...p.fx };
    st.fca.best_margin = p.rates.margin;
    st.fca.bid_margin = p.rates.margin;
    st.fca.target_margin = p.rates.margin;
    if (!keepAnchor) {
      st.anchor_amount = p.default_anchor_amount;
      st.anchor_rows = [...p.default_anchor_rows];
      st.use_anchor_breakdown = false;
    } else if (!st.parsed_list) {
      st.anchor_rows = [...p.default_anchor_rows];
    }
    if (!keepMeta) {
      st.meta.project = st.parsed_list ? st.parsed_list.source_name.replace(/\.xls[xm]$/i, '') : p.title;
      st.meta.commodity = b === 'biw' ? 'BIW' : 'Powertrain';
      st.meta.robot_qty = st.parsed_list?.detected_robot_qty || p.robot_qty;
      st.meta.plc_qty = st.parsed_list?.detected_plc_qty || p.plc_qty;
    }
    // 重置 Bottom-Up 让后端按新场景自动反算合理初始工时
    st.bottomup = { jobs: [], direct_inputs: {}, travel_rate: r === 'overseas' ? config.travel_rate : 0, touched_rows: [] };
    st.fusion.sources = {};
    st.fusion.manual_amounts = {};
  }

  function buildPayload() {
    return {
      business: st.business,
      region: st.region,
      active_engine: st.engineView === 'bottomup' ? 'bottomup' : 'topdown',
      anchor_amount: st.anchor_amount,
      anchor_rows: st.anchor_rows,
      anchor_breakdown: st.anchor_breakdown,
      use_anchor_breakdown: st.use_anchor_breakdown,
      meta: st.meta,
      rates: st.rates,
      fx: st.fx,
      topdown: st.topdown,
      bottomup: st.bottomup.jobs.length ? {
        jobs: st.bottomup.jobs,
        direct_inputs: st.bottomup.direct_inputs,
        travel_rate: st.bottomup.travel_rate,
      } : null,
      fusion: st.fusion,
      fca: st.fca,
      opp_risk: st.opp_risk,
    };
  }

  function scheduleCalc(immediate = false) {
    clearTimeout(calcTimer);
    if (immediate) return runCalculate();
    calcTimer = setTimeout(runCalculate, 120);
  }

  async function runCalculate() {
    if (!config) return;
    const seq = ++calcSeq;
    try {
      const res = await api('/api/cost/calculate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildPayload()),
      });
      if (seq !== calcSeq) return;
      st.result = res;
      // 同步回后端精确配平到 100.00% 后的真实占比与有效锚点总额，并清除单次 edited_share
      if (res.topdown?.weights) st.topdown.weights = { ...res.topdown.weights };
      if (Number.isFinite(res.topdown?.anchor_amount)) {
        st.anchor_amount = res.topdown.anchor_amount;
        const amtIn = root.querySelector('#chAnchorAmt');
        if (amtIn && document.activeElement !== amtIn) amtIn.value = Math.round(st.anchor_amount * 100) / 100;
      }
      st.topdown.edited_share = null;
      // 如果 Bottom-Up 尚未初始化，自动接收服务端反算出的 42 工种基准
      if (!st.bottomup.jobs.length && res.bottomup?.jobs?.length) {
        st.bottomup.jobs = res.bottomup.jobs.map((j) => ({
          row: j.row, hours: j.hours, rates: j.rates, shares: j.shares,
        }));
        st.bottomup.direct_inputs = { ...res.bottomup.direct_inputs };
        st.bottomup.travel_rate = res.bottomup.travel_rate;
      }
      renderBody();
    } catch (err) {
      if (seq === calcSeq) toast('测算失败：' + (err.message || err), 'error');
    }
  }

  function renderShell() {
    root.innerHTML = `
      <div class="ch-stack">
        <!-- 1. 顶部业务、区域、双引擎指挥条 -->
        <div class="panel ch-command">
          <div class="ch-seg-group">
            <div class="ch-seg" role="group" aria-label="业务类型">
              <button type="button" data-biz="biw" aria-pressed="true">焊装项目 · BIW</button>
              <button type="button" data-biz="powertrain" aria-pressed="false">动力项目 · Powertrain</button>
            </div>
            <div class="ch-seg ch-region" role="group" aria-label="交付区域">
              <button type="button" data-reg="domestic" aria-pressed="false">国内项目</button>
              <button type="button" data-reg="overseas" aria-pressed="true">海外项目</button>
            </div>
            <div class="ch-seg ch-engine" role="group" aria-label="计算引擎">
              <button type="button" data-engine="topdown" aria-pressed="true">快速估算 Top-Down</button>
              <button type="button" data-engine="bottomup" aria-pressed="false">精细核算 Bottom-Up</button>
              <button type="button" data-engine="hybrid" aria-pressed="false">双引擎对比与融合</button>
            </div>
          </div>
          <div class="ch-actions">
            <button type="button" class="btn btn-ghost sm" id="chResetPreset">恢复场景基准</button>
            <button type="button" class="btn btn-primary" id="chExportV13">
              导出原版 V13 (.xlsm)
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>
            </button>
          </div>
        </div>

        <!-- 2. 采购总价确认（锚点区） -->
        <div class="panel ch-anchor-card">
          <div class="ch-anchor-top">
            <div class="ch-anchor-input-wrap">
              <div class="ch-anchor-field">
                <label for="chAnchorAmt">确定版采购件总价（人民币未税 · 反推锚点）</label>
                <div class="ch-money-input">
                  <span>¥</span>
                  <input id="chAnchorAmt" type="number" min="0" step="1000" value="${st.anchor_amount}">
                </div>
              </div>
              <div class="ch-anchor-tools">
                <input type="file" id="chUploadList" accept=".xlsx,.xlsm" hidden>
                <button type="button" class="btn btn-ghost sm" id="chUploadListBtn">上传确定版清单 / 草稿</button>
                <button type="button" class="btn btn-ghost sm" id="chImportBatchBtn" hidden>从「清单匹配」带入采购总价</button>
              </div>
            </div>
            <span class="ch-mult-badge" id="chMultBadge">反推倍数 —</span>
          </div>
          <div class="ch-anchor-buckets" id="chAnchorBuckets"></div>
          <div class="ch-source-banner" id="chSourceBanner" hidden></div>
          <div id="chDraftDetailWrap" hidden></div>
          <div class="ch-warn-banner" id="chWarnBanner" hidden></div>
        </div>

        <!-- 3. 项目抬头与汇率 -->
        <div class="panel ch-meta-grid" id="chMetaBar">
          <div class="ch-meta-item"><label>客户 Client</label><input data-meta="client" type="text"></div>
          <div class="ch-meta-item"><label>项目 Project</label><input data-meta="project" type="text"></div>
          <div class="ch-meta-item"><label>产线 Commodity</label><input data-meta="commodity" type="text"></div>
          <div class="ch-meta-item"><label>机器人台数</label><input data-meta="robot_qty" type="number" min="1" step="1"></div>
          <div class="ch-meta-item"><label>PLC 数量</label><input data-meta="plc_qty" type="number" min="1" step="1"></div>
          <div class="ch-meta-item"><label>EUR / CNY</label><input data-fx="eur_cny" type="number" min="0.1" step="0.001"></div>
          <div class="ch-meta-item"><label>USD / CNY</label><input data-fx="usd_cny" type="number" min="0.1" step="0.01"></div>
        </div>

        <!-- 4. Hero KPI 指挥舱 -->
        <div class="ch-kpi-strip" id="chKpiStrip"></div>
        <div class="ch-sub-bar" id="chSubBar"></div>

        <!-- 5. 主计算区（Top-Down / Bottom-Up / 双引擎融合） -->
        <div id="chWorkspace"></div>

        <!-- 6. 商务报价模拟（毛利率 / FCA 三栏折扣 / Opp&Risk / 方案库） -->
        <div class="panel ch-commercial" id="chCommercial"></div>
      </div>
    `;

    bindShellEvents();
  }

  function bindShellEvents() {
    root.querySelectorAll('[data-biz]').forEach((btn) => {
      btn.onclick = () => {
        const b = btn.dataset.biz;
        if (b === st.business) return;
        applyPreset(b, st.region, { keepAnchor: !!st.parsed_list });
        syncControls();
        scheduleCalc(true);
      };
    });
    root.querySelectorAll('[data-reg]').forEach((btn) => {
      btn.onclick = () => {
        const r = btn.dataset.reg;
        if (r === st.region) return;
        applyPreset(st.business, r, { keepAnchor: true, keepMeta: !!st.parsed_list });
        syncControls();
        scheduleCalc(true);
      };
    });
    root.querySelectorAll('[data-engine]').forEach((btn) => {
      btn.onclick = () => {
        st.engineView = btn.dataset.engine;
        if (st.engineView === 'topdown') {
          st.fusion.default_mode = 'topdown';
          st.fusion.sources = {};
        } else if (st.engineView === 'bottomup') {
          st.fusion.default_mode = 'bottomup';
          st.fusion.sources = {};
        }
        syncControls();
        scheduleCalc(true);
      };
    });
    root.querySelector('#chResetPreset').onclick = () => {
      applyPreset(st.business, st.region, { keepAnchor: !!st.parsed_list });
      syncControls();
      scheduleCalc(true);
      toast('已恢复当前场景默认比例与费率基准');
    };
    root.querySelector('#chExportV13').onclick = exportV13;

    const amtIn = root.querySelector('#chAnchorAmt');
    amtIn.oninput = () => {
      const v = amtIn.valueAsNumber;
      if (Number.isFinite(v) && v >= 0) {
        st.anchor_amount = v;
        st.use_anchor_breakdown = false;
        scheduleCalc();
      }
    };

    const fileIn = root.querySelector('#chUploadList');
    root.querySelector('#chUploadListBtn').onclick = () => fileIn.click();
    fileIn.onchange = async () => {
      const f = fileIn.files?.[0];
      fileIn.value = '';
      if (!f) return;
      await parseUploadedFile(f);
    };

    root.querySelectorAll('[data-meta]').forEach((el) => {
      el.oninput = () => {
        const k = el.dataset.meta;
        st.meta[k] = el.type === 'number' ? Math.max(1, Math.round(el.valueAsNumber || 1)) : el.value;
        scheduleCalc();
      };
    });
    root.querySelectorAll('[data-fx]').forEach((el) => {
      el.oninput = () => {
        const v = el.valueAsNumber;
        if (Number.isFinite(v) && v > 0) {
          st.fx[el.dataset.fx] = v;
          scheduleCalc();
        }
      };
    });
  }

  function syncControls() {
    root.querySelectorAll('[data-biz]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.biz === st.business)));
    root.querySelectorAll('[data-reg]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.reg === st.region)));
    root.querySelectorAll('[data-engine]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.engine === st.engineView)));
    const amtIn = root.querySelector('#chAnchorAmt');
    if (document.activeElement !== amtIn) amtIn.value = Math.round(st.anchor_amount * 100) / 100;
    for (const [k, v] of Object.entries(st.meta)) {
      const el = root.querySelector(`[data-meta="${k}"]`);
      if (el && document.activeElement !== el) el.value = v;
    }
    for (const [k, v] of Object.entries(st.fx)) {
      const el = root.querySelector(`[data-fx="${k}"]`);
      if (el && document.activeElement !== el) el.value = v;
    }
    renderAnchorBuckets();
  }

  function renderAnchorBuckets() {
    const box = root.querySelector('#chAnchorBuckets');
    if (!box) return;
    const bkts = st.parsed_list?.buckets || {};
    box.innerHTML = `<span class="ch-lbl">采购锚点包含科目：</span>` + ANCHOR_OPTIONS.map((opt) => {
      const on = st.anchor_rows.includes(opt.key);
      const val = bkts[opt.key];
      return `<label class="ch-bucket-pill ${on ? 'is-on' : ''}">
        <input type="checkbox" data-anchor-row="${opt.key}" ${on ? 'checked' : ''}>
        <span>${opt.label}</span>
        ${val > 0 ? `<small>¥${fmtInt.format(val)}</small>` : ''}
      </label>`;
    }).join('');
    box.querySelectorAll('[data-anchor-row]').forEach((cb) => {
      cb.onchange = () => {
        const key = cb.dataset.anchorRow;
        const set = new Set(st.anchor_rows);
        if (cb.checked) set.add(key);
        else if (set.size > 1) set.delete(key);
        else { cb.checked = true; toast('至少保留一个采购锚点科目', 'error'); return; }
        st.anchor_rows = Array.from(set);
        if (st.parsed_list) {
          const sum = st.anchor_rows.reduce((acc, k) => acc + (st.parsed_list.buckets[k] || 0), 0);
          if (sum > 0) {
            st.anchor_amount = Math.round(sum * 100) / 100;
            st.use_anchor_breakdown = true;
          }
        }
        syncControls();
        scheduleCalc(true);
      };
    });
  }

  function recomputeDraftBuckets() {
    if (!st.parsed_list) return;
    const bkts = { D4: 0, D5: 0, D6: 0, D10: 0, D14: 0, D17: 0 };
    let totalIncluded = 0;
    for (const it of (st.parsed_list.items || [])) {
      const b = it.bucket || 'D4';
      if (b !== 'SKIP' && Object.hasOwn(bkts, b)) {
        bkts[b] += Number(it.subtotal_cny || 0);
        totalIncluded += Number(it.subtotal_cny || 0);
      }
    }
    for (const k of Object.keys(bkts)) bkts[k] = Math.round(bkts[k] * 100) / 100;
    st.parsed_list.buckets = bkts;
    st.parsed_list.total_cny = Math.round(totalIncluded * 100) / 100;
    st.anchor_breakdown = { ...bkts };
    const nonZero = ['D4', 'D10', 'D6', 'D17', 'D5'].filter((k) => bkts[k] > 0);
    if (nonZero.length) st.anchor_rows = nonZero;
    const sum = st.anchor_rows.reduce((acc, k) => acc + (bkts[k] || 0), 0);
    st.anchor_amount = Math.round(sum * 100) / 100;
    st.use_anchor_breakdown = sum > 0;
    renderDraftBannerAndDetail();
    syncControls();
    scheduleCalc(true);
  }

  function renderDraftBannerAndDetail() {
    const data = st.parsed_list;
    const banner = root.querySelector('#chSourceBanner');
    const detailWrap = root.querySelector('#chDraftDetailWrap');
    if (!data) {
      banner.hidden = true;
      detailWrap.hidden = true;
      detailWrap.innerHTML = '';
      return;
    }
    const b = data.buckets || {};
    const splitParts = ['D4', 'D10', 'D6', 'D17', 'D5']
      .filter((k) => (b[k] || 0) > 0)
      .map((k) => {
        const lbl = ANCHOR_OPTIONS.find((x) => x.key === k)?.label || k;
        return `<span>${lbl} <b>¥${money(b[k])}</b></span>`;
      });
    banner.hidden = false;
    banner.innerHTML = `
      <span>已载入草稿/清单：<b>${esc(data.source_name)}</b> · 有效定价 <b>${data.priced_count} / ${data.item_count}</b> 行 · 草稿计入总数 <b>¥${money(data.total_cny)}</b>${data.conversion_notes?.length ? ' · ' + esc(data.conversion_notes.join('、')) : ''}</span>
      <span class="ch-draft-splits">${splitParts.length ? splitParts.join(' + ') : '未分配科目'}</span>
      <button type="button" class="btn btn-ghost sm" id="chClearList">清除清单</button>
    `;
    banner.querySelector('#chClearList').onclick = () => {
      st.parsed_list = null;
      st.anchor_breakdown = {};
      st.use_anchor_breakdown = false;
      renderDraftBannerAndDetail();
      renderAnchorBuckets();
      scheduleCalc(true);
    };

    const items = data.items || [];
    const wasOpen = detailWrap.querySelector('details')?.open;
    detailWrap.hidden = !items.length;
    if (!items.length) return;
    detailWrap.innerHTML = `
      <details class="ch-details" style="margin-top:10px" ${wasOpen ? 'open' : ''}>
        <summary>查看 / 手动调整草稿分项归类明细（共 ${items.length} 行） <span>可逐行指定归入 D4 国内采购 / D10 电气物料 / D6 机械制造 / D17 备件 / D5 当地采购</span></summary>
        <div class="ch-details-body">
          <div class="ch-table-wrap" style="max-height:300px;overflow:auto">
            <table class="ch-table">
              <thead><tr><th>行</th><th>设备 / 规格</th><th>数量</th><th>未税单价 (CNY)</th><th>未税小计 (CNY)</th><th style="text-align:left">归入 V13 科目</th></tr></thead>
              <tbody>
                ${items.map((it, idx) => `<tr>
                  <td class="ch-row-code">${idx + 1}</td>
                  <td><span class="ch-row-name">${esc(it.product || '—')}</span>${it.spec ? `<span class="ch-row-sub">${esc(it.spec)}</span>` : ''}</td>
                  <td>${fmtDec.format(it.qty || 1)}</td>
                  <td>¥ ${money(it.unit_price_cny)}</td>
                  <td><b>¥ ${money(it.subtotal_cny)}</b></td>
                  <td style="text-align:left">
                    <select class="ch-bucket-sel" data-draft-idx="${idx}">
                      ${DRAFT_BUCKET_OPTIONS.map((opt) => `<option value="${opt.key}" ${it.bucket === opt.key ? 'selected' : ''}>${opt.label}</option>`).join('')}
                    </select>
                  </td>
                </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </div>
      </details>
    `;
    detailWrap.querySelectorAll('[data-draft-idx]').forEach((sel) => {
      sel.onchange = () => {
        const idx = Number(sel.dataset.draftIdx);
        if (st.parsed_list?.items?.[idx]) {
          st.parsed_list.items[idx].bucket = sel.value;
          recomputeDraftBuckets();
        }
      };
    });
  }

  function applyParsedList(data) {
    st.parsed_list = data;
    st.anchor_breakdown = { ...(data.buckets || {}) };
    st.anchor_rows = data.recommended_anchor_rows?.length ? [...data.recommended_anchor_rows] : ['D4', 'D10'];
    st.anchor_amount = data.anchor_total > 0 ? data.anchor_total : data.total_cny;
    st.use_anchor_breakdown = true;
    st.meta.project = (data.source_name || '客户项目').replace(/\.xls[xm]$/i, '');
    if (data.detected_robot_qty) st.meta.robot_qty = data.detected_robot_qty;
    if (data.detected_plc_qty) st.meta.plc_qty = data.detected_plc_qty;
    // 清空 Bottom-Up 以按新清单重新反算初始工时
    st.bottomup.jobs = [];
    renderDraftBannerAndDetail();
    syncControls();
    scheduleCalc(true);
  }

  async function parseUploadedFile(file) {
    const fd = new FormData();
    fd.append('file', file);
    const btn = root.querySelector('#chUploadListBtn');
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '解析中…';
    try {
      const qs = new URLSearchParams({ eur_cny: st.fx.eur_cny, usd_cny: st.fx.usd_cny, vat_rate: st.rates.vat_rate });
      const data = await api('/api/cost/parse-list?' + qs.toString(), { method: 'POST', body: fd });
      applyParsedList(data);
      toast(`已解析 ${data.source_name}，采购总价 ¥${money(data.total_cny)}`);
    } catch (err) {
      toast(err.message || '清单解析失败', 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  async function importFromBatch(batchId, { autoHint } = {}) {
    if (!batchId) return;
    try {
      const qs = new URLSearchParams({ eur_cny: st.fx.eur_cny, usd_cny: st.fx.usd_cny, vat_rate: st.rates.vat_rate });
      const data = await api(`/api/cost/from-batch/${encodeURIComponent(batchId)}?${qs.toString()}`);
      if (autoHint) {
        if (/EN0/i.test(data.source_name)) applyPreset('biw', 'overseas', { keepAnchor: true });
        else if (/CN0/i.test(data.source_name)) applyPreset('biw', 'domestic', { keepAnchor: true });
      }
      applyParsedList(data);
      toast(`已从清单匹配带入 ${data.priced_count} 行采购件（¥${money(data.total_cny)}）`);
    } catch (err) {
      toast('带入失败：' + (err.message || err), 'error');
    }
  }

  function renderBody() {
    const res = st.result;
    if (!res) return;
    const f = res.fused;
    const td = res.topdown;
    const bu = res.bottomup;
    const fca = res.fca;

    // 放大倍数与预警
    const multEl = root.querySelector('#chMultBadge');
    const warnEl = root.querySelector('#chWarnBanner');
    multEl.textContent = `反推放大倍数 ${td.multiplier.toFixed(2)}×`;
    multEl.classList.toggle('is-warn', td.multiplier_warning);
    if (td.multiplier_warning && st.engineView !== 'bottomup') {
      const anchorShare = td.multiplier > 0 ? (100 / td.multiplier).toFixed(1) : '0';
      warnEl.hidden = false;
      warnEl.textContent = `⚠ 风险提示：当前采购锚点仅占整线总成本的 ${anchorShare}%（反推放大 ${td.multiplier.toFixed(1)} 倍）。海外焊装清单若漏项会导致总价剧烈放大，建议核对锚点科目或切到「双引擎对比与融合」用工程工时校核。`;
    } else {
      warnEl.hidden = true;
    }

    // Hero KPI Strip
    root.querySelector('#chKpiStrip').innerHTML = `
      <div class="ch-kpi-cell main">
        <span>项目未税报价 · D31（人民币）</span>
        <strong>¥ ${money(f.price_ex_vat)}</strong>
        <small>≈ € ${money(res.kpi.price_eur)} · $ ${money(res.kpi.price_usd)}</small>
      </div>
      <div class="ch-kpi-cell">
        <span>项目含税报价 · E31（${(f.vat_rate * 100).toFixed(0)}% VAT）</span>
        <strong>¥ ${money(f.price_inc_vat)}</strong>
        <small>增值税 ¥ ${money(f.price_inc_vat - f.price_ex_vat)}</small>
      </div>
      <div class="ch-kpi-cell">
        <span>项目总成本 · D24</span>
        <strong>¥ ${money(f.total_cost)}</strong>
        <small>采购占比 <b>${pct(f.purch_share)}</b> · 电气 <b>${pct(f.controls_share)}</b></small>
      </div>
      <div class="ch-kpi-cell">
        <span>预计毛利（毛利率 ${(f.margin * 100).toFixed(2)}%）</span>
        <strong>¥ ${money(f.gross_profit)}</strong>
        <small>FCA 核对差额 <b>${fca.reconcile_diff === 0 ? '0.00 ✓' : money(fca.reconcile_diff)}</b></small>
      </div>
    `;

    const cmp = res.comparison;
    root.querySelector('#chSubBar').innerHTML = `
      <div><span>FCA 预估未税价</span><b>¥ ${money(fca.b_price)}</b></div>
      <div><span>FCA 投标未税价</span><b>¥ ${money(fca.c_price)}</b></div>
      <div><span>Top-Down 历史模型总成本</span><b>¥ ${money(td.total_cost)}</b></div>
      <div><span>Bottom-Up 工时核算总成本</span><b>¥ ${money(bu.total_cost)}</b></div>
      <div><span>双引擎差额</span><b class="${cmp.alert_count ? 'ch-diff-warn' : 'ch-diff-ok'}">${cmp.total_diff >= 0 ? '+' : ''}${money(cmp.total_diff)} (${cmp.total_diff_pct >= 0 ? '+' : ''}${cmp.total_diff_pct}%)${cmp.alert_count ? ` · ${cmp.alert_count} 项超 20% 预警` : ''}</b></div>
    `;

    // 按当前模式渲染主工作区
    if (st.engineView === 'topdown') renderTopDown(res);
    else if (st.engineView === 'bottomup') renderBottomUp(res);
    else renderHybrid(res);

    renderCommercial(res);
  }

  function renderVizSidebar(res) {
    const f = res.fused;
    const total = f.total_cost || 1;
    const parts = BUCKET_META.map((b) => {
      const val = b.rows.reduce((s, k) => s + (f.amounts[k] || 0), 0);
      return { ...b, val, share: val / total };
    });
    return `
      <aside class="panel ch-viz-card">
        <div class="ch-card-head">
          <h3>成本构成洞察</h3>
          <small>${esc(res.preset_title)}</small>
        </div>
        <div class="ch-stack-bar">${parts.map((p) => `<i style="width:${(p.share * 100).toFixed(2)}%;background:${p.color}" title="${p.label} ${pct(p.share)}"></i>`).join('')}</div>
        <div class="ch-legend">
          ${parts.map((p) => `<div class="ch-legend-row">
            <span><i style="background:${p.color}"></i>${p.label}</span>
            <b>¥ ${money(p.val)}</b>
            <span>${pct(p.share)}</span>
          </div>`).join('')}
        </div>
        <div class="ch-ratio-meters">
          <div class="ch-meter">
            <div class="ch-meter-top"><span>V13 采购及材料占比 (D26)</span><b>${pct(f.purch_share)}</b></div>
            <div class="ch-meter-track"><div class="ch-meter-fill" style="width:${(f.purch_share * 100).toFixed(1)}%;background:#8fa2ff"></div></div>
          </div>
          <div class="ch-meter">
            <div class="ch-meter-top"><span>V13 电气总占比 (D25)</span><b>${pct(f.controls_share)}</b></div>
            <div class="ch-meter-track"><div class="ch-meter-fill" style="width:${(f.controls_share * 100).toFixed(1)}%;background:#54c7e8"></div></div>
          </div>
          <div class="ch-meter">
            <div class="ch-meter-top"><span>V13 广义人工占比 (D27)</span><b>${pct(f.manpower_share)}</b></div>
            <div class="ch-meter-track"><div class="ch-meter-fill" style="width:${(f.manpower_share * 100).toFixed(1)}%;background:#53cbaf"></div></div>
          </div>
        </div>
        <div class="ch-unit-kpis">
          <div class="ch-unit-kpi"><span>单台机器人编程 (H9)</span><b>¥ ${money(res.kpi.cost_per_robot)}</b></div>
          <div class="ch-unit-kpi"><span>单 PLC 电气总成本 (H11)</span><b>¥ ${money(res.kpi.cost_per_plc)}</b></div>
          <div class="ch-unit-kpi"><span>单 PLC 人工成本 (H12)</span><b>¥ ${money(res.kpi.manpower_per_plc)}</b></div>
          <div class="ch-unit-kpi"><span>Bottom-Up 总工时</span><b>${fmtDec.format(res.bottomup.total_hours)} h</b></div>
        </div>
      </aside>
    `;
  }

  function renderTopDown(res) {
    const locked = st.topdown.locked_amounts;
    const ws = root.querySelector('#chWorkspace');
    const totalSharePct = Object.values(res.fused.shares).reduce((a, b) => a + b, 0) * 100;
    const rowsHtml = config.rows.map((r) => {
      const k = r.key;
      const amt = res.fused.amounts[k];
      const sh = res.fused.shares[k];
      if (r.kind === 'formula') {
        const rateField = k === 'D20' ? 'inflation' : (k === 'D21' ? 'duty_rate' : (k === 'D22' ? 'contingency' : 'overhead'));
        const rateLabel = k === 'D20' ? '通胀率' : (k === 'D21' ? '海外税率' : (k === 'D22' ? '风险率' : '间接费率'));
        const disabled = k === 'D21' && st.region === 'domestic';
        const rVal = (st.rates[rateField] * 100).toFixed(2);
        return `<tr class="is-formula">
          <td class="ch-row-code">${k}</td>
          <td><span class="ch-row-name">${esc(r.cn)}</span><span class="ch-tag formula">V13 公式</span><span class="ch-row-sub">${esc(r.en)}</span></td>
          <td><span style="font-size:11.5px;color:var(--dim);margin-right:4px">${rateLabel}</span><input class="ch-num-in" style="width:72px" type="number" min="0" max="99" step="0.01" data-rate-key="${rateField}" value="${rVal}" ${disabled ? 'disabled' : ''}> %</td>
          <td><b>¥ ${money(amt)}</b></td>
          <td style="font-weight:600;color:var(--violet-3)">${pct(sh)}</td>
        </tr>`;
      }
      const isAnchor = st.anchor_rows.includes(k);
      const isLocked = Object.hasOwn(locked, k);
      const shPct = (sh * 100).toFixed(2);
      return `<tr>
        <td class="ch-row-code">${k}</td>
        <td>
          <span class="ch-row-name">${esc(r.cn)}</span>
          ${isAnchor ? '<span class="ch-tag anchor">草稿锚点</span>' : ''}
          ${isLocked ? '<span class="ch-tag locked">锁额</span>' : ''}
          <span class="ch-row-sub">${esc(r.en)}</span>
        </td>
        <td><button type="button" class="ch-lock-btn ${isLocked ? 'on' : ''}" data-td-lock="${k}" title="${isLocked ? '解除金额锁定，恢复按比例配平' : '锁定该行为固定金额'}">${isLocked ? '🔒 固定额' : '⚖ 自动配平'}</button></td>
        <td><input class="ch-num-in amt ${isLocked ? 'is-locked' : ''}" type="number" min="0" step="100" data-td-amt="${k}" value="${Math.round(amt * 100) / 100}"></td>
        <td><input class="ch-num-in" type="number" min="0" max="95" step="0.01" data-td-share="${k}" value="${shPct}" ${isLocked ? 'disabled' : ''}> %</td>
      </tr>`;
    }).join('');

    ws.innerHTML = `
      <div class="ch-grid-2">
        ${renderVizSidebar(res)}
        <div class="panel ch-work-card">
          <div class="ch-card-head">
            <div>
              <h3>V13 总价明细表 · 快速估算（Top-Down · 自动配平 100%）</h3>
              <small>修改任意一行的「占总成本 %」，其余行自动按比例配平（保证全部 20 行总和恒等于 100.00%），并实时重算总成本与全部关联金额；直接改「金额」可将该行锁定为固定值。</small>
            </div>
          </div>
          <div class="ch-table-wrap">
            <table class="ch-table">
              <thead><tr><th>行</th><th>V13 成本科目</th><th>模式 / V13 费率</th><th>金额（元）</th><th>占总成本 %（可调）</th></tr></thead>
              <tbody>
                ${rowsHtml}
                <tr class="is-total">
                  <td class="ch-row-code">D24</td>
                  <td>项目总成本 · Total Cost</td>
                  <td>—</td>
                  <td>¥ ${money(res.fused.total_cost)}</td>
                  <td style="color:var(--ch-pos)">${totalSharePct.toFixed(2)}% ✓</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    ws.querySelectorAll('[data-td-share]').forEach((el) => {
      el.onchange = () => {
        const v = el.valueAsNumber;
        if (Number.isFinite(v) && v >= 0 && v < 96) {
          st.topdown.edited_share = { key: el.dataset.tdShare, pct: v };
          scheduleCalc(true);
        }
      };
    });
    ws.querySelectorAll('[data-td-amt]').forEach((el) => {
      el.onchange = () => {
        const v = el.valueAsNumber;
        if (Number.isFinite(v) && v >= 0) {
          st.topdown.edited_share = null;
          st.topdown.locked_amounts[el.dataset.tdAmt] = v;
          scheduleCalc(true);
        }
      };
    });
    ws.querySelectorAll('[data-td-lock]').forEach((btn) => {
      btn.onclick = () => {
        const k = btn.dataset.tdLock;
        st.topdown.edited_share = null;
        if (Object.hasOwn(st.topdown.locked_amounts, k)) {
          delete st.topdown.locked_amounts[k];
        } else {
          st.topdown.locked_amounts[k] = Math.round(res.fused.amounts[k] * 100) / 100;
        }
        scheduleCalc(true);
      };
    });
    ws.querySelectorAll('[data-rate-key]').forEach((el) => {
      el.onchange = () => {
        const v = el.valueAsNumber;
        if (Number.isFinite(v) && v >= 0 && v < 100) {
          st.topdown.edited_share = null;
          st.rates[el.dataset.rateKey] = v / 100;
          scheduleCalc(true);
        }
      };
    });
  }

  function renderBottomUp(res) {
    const bu = res.bottomup;
    const ws = root.querySelector('#chWorkspace');
    const jobs = bu.jobs.filter((j) => buStage === '全部' || j.stage === buStage);

    ws.innerHTML = `
      <div class="ch-grid-2">
        ${renderVizSidebar(res)}
        <div class="panel ch-work-card">
          <div class="ch-card-head">
            <div>
              <h3>工程工时与 Make-or-Buy 精细核算（Bottom-Up）</h3>
              <small>42 个 V13 标准工种 × 五地综合工价（上海/大连/昆山/国内外购/海外外购）+ 直接物料与现场费用，质保与质量采用无循环代数反解。</small>
            </div>
            <div class="ch-actions">
              <button type="button" class="btn btn-ghost sm" id="chSeedBu">按当前 Top-Down 反算初始工时</button>
              <button type="button" class="btn btn-ghost sm" data-bu-mix="100">本组全上海</button>
              <button type="button" class="btn btn-ghost sm" data-bu-mix="50">上海50%·外购50%</button>
            </div>
          </div>

          <div class="ch-stage-bar">
            ${BU_STAGES.map((s) => `<button type="button" data-stage="${s}" aria-pressed="${s === buStage}">${s}</button>`).join('')}
          </div>

          ${bu.share_warnings?.length ? `<div class="ch-warn-banner" style="margin:0 0 10px">⚠ ${esc(bu.share_warnings.slice(0, 3).join('；'))}</div>` : ''}

          <div class="ch-table-wrap" style="max-height:420px;overflow:auto">
            <table class="ch-table">
              <thead>
                <tr>
                  <th>行</th><th>工种 / 归属科目</th><th>自制占比%</th><th>综合工价</th><th>工时 (h)</th><th>人工费（元）</th>
                </tr>
              </thead>
              <tbody>
                ${jobs.map((j) => {
                  const inhousePct = Math.round(((j.shares[0] || 0) + (j.shares[1] || 0) + (j.shares[2] || 0)) * 100);
                  return `<tr>
                    <td class="ch-row-code">M${j.row}</td>
                    <td><span class="ch-row-name">${esc(j.cn)}</span><span class="ch-tag formula">${j.cost_row}</span><span class="ch-row-sub">${esc(j.stage)} · ${esc(j.en)}${j.travel_add > 0 ? ` · 含海外差旅 +${j.travel_add}/h` : ''}</span></td>
                    <td><input class="ch-num-in" style="width:66px" type="number" min="0" max="100" step="5" data-bu-make="${j.row}" value="${inhousePct}"> %</td>
                    <td>¥ ${money(j.blended_rate)}</td>
                    <td><input class="ch-num-in" type="number" min="0" step="8" data-bu-hrs="${j.row}" value="${j.hours}"></td>
                    <td><b>¥ ${money(j.cost)}</b></td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>

          <div class="ch-bu-direct-grid">
            ${BU_DIRECT_FIELDS.map((f) => `
              <div class="ch-bu-direct-item">
                <label>${f.label}</label>
                <input type="number" min="0" step="100" data-bu-di="${f.key}" value="${Math.round((bu.direct_inputs[f.key] || 0) * 100) / 100}">
              </div>
            `).join('')}
          </div>
        </div>
      </div>
    `;

    ws.querySelectorAll('[data-stage]').forEach((b) => {
      b.onclick = () => { buStage = b.dataset.stage; renderBottomUp(st.result); };
    });

    ws.querySelector('#chSeedBu').onclick = async () => {
      try {
        const seeded = await api('/api/cost/seed-bottomup', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(buildPayload()),
        });
        st.bottomup.jobs = seeded.jobs;
        st.bottomup.direct_inputs = seeded.direct_inputs;
        st.bottomup.travel_rate = seeded.travel_rate;
        st.bottomup.touched_rows = [];
        scheduleCalc(true);
        toast('已按当前 Top-Down 模型反算 42 工种初始工时');
      } catch (err) {
        toast('反算失败：' + (err.message || err), 'error');
      }
    };

    ws.querySelectorAll('[data-bu-mix]').forEach((btn) => {
      btn.onclick = () => {
        const sh = Number(btn.dataset.buMix) / 100;
        const visibleRows = new Set(jobs.map((j) => j.row));
        st.bottomup.jobs.forEach((j) => {
          if (visibleRows.has(j.row)) j.shares = [sh, 0, 0, 1 - sh, 0];
        });
        scheduleCalc(true);
      };
    });

    ws.querySelectorAll('[data-bu-hrs]').forEach((el) => {
      el.onchange = () => {
        const row = Number(el.dataset.buHrs);
        const v = el.valueAsNumber;
        if (!Number.isFinite(v) || v < 0) return;
        const item = st.bottomup.jobs.find((j) => j.row === row);
        if (item) {
          item.hours = v;
          const costRow = config.bottomup_jobs.find((x) => x.row === row)?.cost_row;
          if (costRow && !st.bottomup.touched_rows.includes(costRow)) st.bottomup.touched_rows.push(costRow);
          scheduleCalc(true);
        }
      };
    });

    ws.querySelectorAll('[data-bu-make]').forEach((el) => {
      el.onchange = () => {
        const row = Number(el.dataset.buMake);
        const v = Math.max(0, Math.min(100, el.valueAsNumber || 0)) / 100;
        const item = st.bottomup.jobs.find((j) => j.row === row);
        if (item) {
          item.shares = [v, 0, 0, 1 - v, 0];
          scheduleCalc(true);
        }
      };
    });

    ws.querySelectorAll('[data-bu-di]').forEach((el) => {
      el.onchange = () => {
        const k = el.dataset.buDi;
        const v = el.valueAsNumber;
        if (Number.isFinite(v) && v >= 0) {
          st.bottomup.direct_inputs[k] = v;
          if (/^D\d+$/.test(k) && !st.bottomup.touched_rows.includes(k)) st.bottomup.touched_rows.push(k);
          scheduleCalc(true);
        }
      };
    });
  }

  function renderHybrid(res) {
    const ws = root.querySelector('#chWorkspace');
    const cmp = res.comparison;

    const rowsHtml = cmp.rows.map((r) => {
      const k = r.key;
      const isFormula = r.source === 'formula';
      const clamped = Math.min(50, Math.abs(r.diff_pct) / 2); // ±100% -> 50% width
      const dir = r.diff >= 0 ? 'pos' : 'neg';
      const sh = res.fused.shares[k];
      const srcCtrl = isFormula
        ? '<span class="ch-tag formula">V13 自动重算</span>'
        : `<div class="ch-src-pills">
            <button type="button" class="${r.source === 'topdown' ? 'active' : ''}" data-fuse-row="${k}" data-src="topdown">模型</button>
            <button type="button" class="${r.source === 'bottomup' ? 'active' : ''}" data-fuse-row="${k}" data-src="bottomup">工时</button>
            <button type="button" class="${r.source === 'manual' ? 'active' : ''}" data-fuse-row="${k}" data-src="manual">手动</button>
          </div>`;
      const fusedCell = r.source === 'manual'
        ? `<input class="ch-num-in amt is-locked" type="number" min="0" step="100" data-fuse-man="${k}" value="${r.fused}">`
        : `<b>¥ ${money(r.fused)}</b>`;

      return `<tr class="${isFormula ? 'is-formula' : ''} ${r.alert ? 'is-alert' : ''}">
        <td class="ch-row-code">${k}</td>
        <td>
          <span class="ch-row-name">${esc(r.cn)}</span>
          ${r.alert ? '<span class="ch-tag alert">⚠ 偏差预警</span>' : ''}
        </td>
        <td>¥ ${money(r.topdown)}</td>
        <td>¥ ${money(r.bottomup)}</td>
        <td class="ch-div-cell">
          <div class="ch-div-bar"><span class="ch-div-mid"></span><span class="ch-div-fill ${dir} ${r.alert ? 'alert' : ''}" style="width:${clamped.toFixed(1)}%"></span></div>
          <div class="ch-div-txt ${r.alert ? 'alert' : ''}">${r.diff >= 0 ? '+' : ''}${money(r.diff)} (${r.diff_pct >= 0 ? '+' : ''}${r.diff_pct}%)</div>
        </td>
        <td style="text-align:center">${srcCtrl}</td>
        <td>${fusedCell}</td>
        <td>${pct(sh)}</td>
      </tr>`;
    }).join('');

    ws.innerHTML = `
      <div class="panel ch-work-card">
        <div class="ch-card-head">
          <div>
            <h3>双引擎成本对比与逐行融合（Top-Down vs. Bottom-Up）</h3>
            <small>自动比对「历史模型」与「工程工时核算」的 20 项差异；偏差超过 ±20% 自动预警，每一行可自由切换采纳来源（模型 / 工时 / 手动）。</small>
          </div>
          <div class="ch-actions">
            <button type="button" class="btn btn-ghost sm" id="chAllTd">全部采纳历史模型</button>
            <button type="button" class="btn btn-ghost sm" id="chAllBu">全部采纳工程精算</button>
            <button type="button" class="btn btn-ghost sm" id="chSmartMix">智能混合（已调工时用精算）</button>
          </div>
        </div>
        <div class="ch-table-wrap">
          <table class="ch-table">
            <thead>
              <tr>
                <th>行</th><th>V13 科目</th><th>Top-Down 历史模型</th><th>Bottom-Up 工程核算</th>
                <th>偏差对比（工时 − 模型）</th><th style="text-align:center">融合来源</th><th>融合采纳金额</th><th>最终占比</th>
              </tr>
            </thead>
            <tbody>
              ${rowsHtml}
              <tr class="is-total">
                <td class="ch-row-code">D24</td>
                <td>项目总成本 · Total Cost</td>
                <td>¥ ${money(res.topdown.total_cost)}</td>
                <td>¥ ${money(res.bottomup.total_cost)}</td>
                <td>${cmp.total_diff >= 0 ? '+' : ''}${money(cmp.total_diff)} (${cmp.total_diff_pct >= 0 ? '+' : ''}${cmp.total_diff_pct}%)</td>
                <td style="text-align:center">融合结果</td>
                <td>¥ ${money(res.fused.total_cost)}</td>
                <td>100.00%</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    `;

    ws.querySelector('#chAllTd').onclick = () => {
      st.fusion.default_mode = 'topdown';
      st.fusion.sources = {};
      scheduleCalc(true);
    };
    ws.querySelector('#chAllBu').onclick = () => {
      st.fusion.default_mode = 'bottomup';
      st.fusion.sources = {};
      scheduleCalc(true);
    };
    ws.querySelector('#chSmartMix').onclick = () => {
      st.fusion.default_mode = 'topdown';
      st.fusion.sources = {};
      st.bottomup.touched_rows.forEach((k) => { st.fusion.sources[k] = 'bottomup'; });
      scheduleCalc(true);
      toast(st.bottomup.touched_rows.length ? `已对 ${st.bottomup.touched_rows.join('、')} 切为工程精算，其余沿用历史模型` : '尚未在 Bottom-Up 手动调整工时，当前沿用历史模型');
    };
    ws.querySelectorAll('[data-fuse-row]').forEach((btn) => {
      btn.onclick = () => {
        const k = btn.dataset.fuseRow;
        const src = btn.dataset.src;
        st.fusion.sources[k] = src;
        if (src === 'manual' && !Object.hasOwn(st.fusion.manual_amounts, k)) {
          st.fusion.manual_amounts[k] = Math.round(res.fused.amounts[k] * 100) / 100;
        }
        scheduleCalc(true);
      };
    });
    ws.querySelectorAll('[data-fuse-man]').forEach((el) => {
      el.onchange = () => {
        const v = el.valueAsNumber;
        if (Number.isFinite(v) && v >= 0) {
          st.fusion.manual_amounts[el.dataset.fuseMan] = v;
          scheduleCalc(true);
        }
      };
    });
  }

  function renderCommercial(res) {
    const f = res.fused;
    const fca = res.fca;
    const box = root.querySelector('#chCommercial');
    const openStates = Array.from(box.querySelectorAll('details')).map((d) => d.open);

    box.innerHTML = `
      <div class="ch-card-head">
        <div>
          <h3>商务报价模拟 · Commercial Simulation</h3>
          <small>统一联动原版 V13 第 4 页 Total Cost、第 1 页 China&IC FCA（A/B/C 三栏）、第 2 页 Executive Summary 与第 3 页 Cost Opp&Risk。</small>
        </div>
      </div>

      <div class="ch-margin-bar">
        <label style="font-size:13px;font-weight:600">目标毛利率 (Margin)</label>
        <input type="range" id="chMarginRange" min="0" max="35" step="0.1" value="${(f.margin * 100).toFixed(2)}">
        <input type="number" id="chMarginNum" class="ch-num-in" min="0" max="80" step="0.1" value="${(f.margin * 100).toFixed(2)}"> %
        <span style="color:var(--dim);font-size:12.5px">增值税率</span>
        <input type="number" id="chVatNum" class="ch-num-in" style="width:66px" min="0" max="30" step="1" value="${(f.vat_rate * 100).toFixed(0)}"> %
        <span style="color:var(--dim);font-size:12.5px">客户目标价</span>
        <input type="number" id="chTargetPrice" class="ch-num-in amt" min="0" step="10000" value="${fca.target_price || ''}" placeholder="选填">
        ${fca.target_price > 0 ? `<span style="font-size:12.5px;color:var(--ch-pos)">目标成本上限：<b>¥ ${money(fca.target_cost_cap)}</b></span>` : ''}
      </div>

      <details class="ch-details" ${openStates[0] ? 'open' : ''}>
        <summary>第 1 页 · China&IC FCA 三栏折扣模拟 <span>A 基准 ¥${money(fca.a_price)} · B 预估 ¥${money(fca.b_price)} · C 投标 ¥${money(fca.c_price)}</span></summary>
        <div class="ch-details-body">
          <div style="display:flex;flex-wrap:wrap;gap:14px;align-items:center;margin-bottom:10px;font-size:12.5px;color:var(--dim)">
            <label>B 预估毛利率 <input type="number" class="ch-num-in" style="width:72px" min="0" max="80" step="0.1" data-fca-m="best_margin" value="${(fca.b_margin * 100).toFixed(2)}"> %</label>
            <label>C 投标毛利率 <input type="number" class="ch-num-in" style="width:72px" min="0" max="80" step="0.1" data-fca-m="bid_margin" value="${(fca.c_margin * 100).toFixed(2)}"> %</label>
            <span>（系数 90% = 保留 90% 成本）</span>
          </div>
          <div class="ch-table-wrap">
            <table class="ch-table">
              <thead><tr><th>#</th><th>FCA 成本分项</th><th>A 基准成本</th><th>B 预估系数%</th><th>B 预估成本</th><th>C 投标系数%</th><th>C 投标成本</th></tr></thead>
              <tbody>
                ${fca.rows.map((r) => `<tr>
                  <td class="ch-row-code">${r.id}</td>
                  <td><span class="ch-row-name">${esc(r.cn)}</span><span class="ch-row-sub">${esc(r.en)}</span></td>
                  <td>¥ ${money(r.base_cny)}</td>
                  <td><input class="ch-num-in" style="width:68px" type="number" min="0" max="200" step="1" data-fca-b="${r.id}" value="${Math.round(r.best_dis * 100)}"> %</td>
                  <td>¥ ${money(r.best_cny)}</td>
                  <td><input class="ch-num-in" style="width:68px" type="number" min="0" max="200" step="1" data-fca-c="${r.id}" value="${Math.round(r.bid_dis * 100)}"> %</td>
                  <td>¥ ${money(r.bid_cny)}</td>
                </tr>`).join('')}
                <tr class="is-total">
                  <td>—</td><td>未税总成本 / 未税报价</td>
                  <td>¥ ${money(fca.a_total)}<br><small style="color:var(--violet-3)">报 ¥${money(fca.a_price)}</small></td>
                  <td>—</td>
                  <td>¥ ${money(fca.b_total)}<br><small style="color:var(--violet-3)">报 ¥${money(fca.b_price)}</small></td>
                  <td>—</td>
                  <td>¥ ${money(fca.c_total)}<br><small style="color:var(--violet-3)">报 ¥${money(fca.c_price)}</small></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </details>

      <details class="ch-details" ${openStates[1] ? 'open' : ''}>
        <summary>第 3 页 · 机会与风险偏差 (Cost Opp&Risk) <span>当前净偏差：${res.deviation_total >= 0 ? '+' : ''}¥ ${money(res.deviation_total)}（自动联动 FCA）</span></summary>
        <div class="ch-details-body">
          <div style="margin-bottom:10px"><button type="button" class="btn btn-ghost sm" id="chAddOpp">＋ 新增机会 / 风险项</button></div>
          <div class="ch-table-wrap">
            <table class="ch-table">
              <thead><tr><th>#</th><th>项目名称</th><th>当前成本</th><th>目标成本</th><th>措施 Action</th><th style="text-align:center">计入偏差</th><th>偏差额</th><th>操作</th></tr></thead>
              <tbody>
                ${st.opp_risk.length ? st.opp_risk.map((it, idx) => {
                  const delta = it.include ? (Number(it.cost_to_be || 0) - Number(it.cost_now || 0)) : 0;
                  return `<tr>
                    <td class="ch-row-code">${idx + 1}</td>
                    <td><input class="ch-num-in" style="width:140px;text-align:left" type="text" data-opp-f="item" data-idx="${idx}" value="${esc(it.item)}"></td>
                    <td><input class="ch-num-in amt" type="number" step="1000" data-opp-f="cost_now" data-idx="${idx}" value="${it.cost_now}"></td>
                    <td><input class="ch-num-in amt" type="number" step="1000" data-opp-f="cost_to_be" data-idx="${idx}" value="${it.cost_to_be}"></td>
                    <td><input class="ch-num-in" style="width:140px;text-align:left" type="text" data-opp-f="action" data-idx="${idx}" value="${esc(it.action)}"></td>
                    <td style="text-align:center"><input type="checkbox" data-opp-f="include" data-idx="${idx}" ${it.include ? 'checked' : ''}></td>
                    <td>${delta >= 0 ? '+' : ''}¥ ${money(delta)}</td>
                    <td><button type="button" class="btn btn-ghost sm" data-opp-del="${idx}">删</button></td>
                  </tr>`;
                }).join('') : '<tr><td colspan="8" style="text-align:center;color:var(--dim);padding:14px">暂无机会/风险偏差项（导出时将自动清空原模板残留的 HIP/RIP 旧样例）</td></tr>'}
              </tbody>
            </table>
          </div>
        </div>
      </details>

      <details class="ch-details" ${openStates[2] ? 'open' : ''}>
        <summary>报价测算方案库 · 保存与双方案对比 <span>${plansCache.length ? `已保存 ${plansCache.length} 个方案` : '支持正式版与路演版'}</span></summary>
        <div class="ch-details-body">
          <div class="ch-plan-bar">
            <input type="text" id="chPlanName" maxlength="60" placeholder="输入方案名称，例如：UB SUB 焊装海外初版报价">
            <button type="button" class="btn btn-primary sm" id="chSavePlan">保存当前方案</button>
          </div>
          <div id="chPlanTableWrap"></div>
          <div id="chPlanDiffWrap" style="margin-top:12px"></div>
        </div>
      </details>
    `;

    // 绑定商务事件
    const mRange = box.querySelector('#chMarginRange');
    const mNum = box.querySelector('#chMarginNum');
    const setMargin = (v, commit = true) => {
      if (!Number.isFinite(v) || v < 0 || v >= 95) return;
      st.rates.margin = v / 100;
      st.fca.best_margin = v / 100;
      st.fca.bid_margin = v / 100;
      st.fca.target_margin = v / 100;
      mRange.value = v;
      mNum.value = v.toFixed(1);
      if (commit) scheduleCalc(true);
    };
    mRange.oninput = () => setMargin(mRange.valueAsNumber, false);
    mRange.onchange = () => setMargin(mRange.valueAsNumber, true);
    mNum.onchange = () => setMargin(mNum.valueAsNumber, true);
    box.querySelector('#chVatNum').onchange = (e) => {
      const v = e.target.valueAsNumber;
      if (Number.isFinite(v) && v >= 0 && v <= 50) { st.rates.vat_rate = v / 100; scheduleCalc(true); }
    };
    box.querySelector('#chTargetPrice').onchange = (e) => {
      st.fca.target_price = Math.max(0, e.target.valueAsNumber || 0);
      scheduleCalc(true);
    };

    box.querySelectorAll('[data-fca-m]').forEach((el) => {
      el.onchange = () => {
        const v = el.valueAsNumber;
        if (Number.isFinite(v) && v >= 0 && v < 95) { st.fca[el.dataset.fcaM] = v / 100; scheduleCalc(true); }
      };
    });
    box.querySelectorAll('[data-fca-b]').forEach((el) => {
      el.onchange = () => { st.fca.best_discounts[el.dataset.fcaB] = Math.max(0, (el.valueAsNumber || 0) / 100); scheduleCalc(true); };
    });
    box.querySelectorAll('[data-fca-c]').forEach((el) => {
      el.onchange = () => { st.fca.bid_discounts[el.dataset.fcaC] = Math.max(0, (el.valueAsNumber || 0) / 100); scheduleCalc(true); };
    });

    box.querySelector('#chAddOpp').onclick = () => {
      if (st.opp_risk.length >= 11) { toast('V13 模板最多支持 11 条机会/风险记录', 'error'); return; }
      st.opp_risk.push({ item: '降本项 ' + (st.opp_risk.length + 1), cost_now: 0, cost_to_be: 0, action: '', agree: true, include: true });
      scheduleCalc(true);
    };
    box.querySelectorAll('[data-opp-f]').forEach((el) => {
      el.onchange = () => {
        const idx = Number(el.dataset.idx), f = el.dataset.oppF;
        if (!st.opp_risk[idx]) return;
        st.opp_risk[idx][f] = el.type === 'checkbox' ? el.checked : (el.type === 'number' ? (el.valueAsNumber || 0) : el.value);
        scheduleCalc(true);
      };
    });
    box.querySelectorAll('[data-opp-del]').forEach((btn) => {
      btn.onclick = () => { st.opp_risk.splice(Number(btn.dataset.oppDel), 1); scheduleCalc(true); };
    });

    box.querySelector('#chSavePlan').onclick = savePlan;
    renderPlansTable();
  }

  async function refreshPlans() {
    try {
      plansCache = await api('/api/cost/plans');
      if (!baselinePlanId && plansCache.length) baselinePlanId = plansCache[0].id;
      renderPlansTable();
    } catch { /* ignore */ }
  }

  function renderPlansTable() {
    const wrap = root.querySelector('#chPlanTableWrap');
    if (!wrap) return;
    if (!plansCache.length) {
      wrap.innerHTML = '<div style="font-size:12.5px;color:var(--dim)">暂未保存报价测算方案。</div>';
      return;
    }
    wrap.innerHTML = `<div class="ch-table-wrap"><table class="ch-table">
      <thead><tr><th style="text-align:center">基准</th><th>方案 / 时间</th><th>场景</th><th>总成本</th><th>毛利</th><th>未税主报价</th><th>FCA 投标价</th><th>操作</th></tr></thead>
      <tbody>${plansCache.map((p) => `<tr>
        <td style="text-align:center"><input type="radio" name="chBasePlan" value="${p.id}" ${p.id === baselinePlanId ? 'checked' : ''}></td>
        <td><b>${esc(p.name)}</b><span class="ch-row-sub">${esc(p.created)} · ${esc(p.project)}</span></td>
        <td>${esc(p.preset_title)}</td>
        <td>¥ ${money(p.total_cost)}</td>
        <td>${p.margin}%</td>
        <td style="color:var(--ch-pos);font-weight:600">¥ ${money(p.price_ex_vat)}</td>
        <td>¥ ${money(p.fca_bid)}</td>
        <td>
          <button type="button" class="btn btn-ghost sm" data-plan-open="${p.id}">载入</button>
          <button type="button" class="btn btn-ghost sm" data-plan-cmp="${p.id}">对比</button>
          <button type="button" class="btn btn-ghost sm" data-plan-del="${p.id}">删</button>
        </td>
      </tr>`).join('')}</tbody></table></div>`;

    wrap.querySelectorAll('input[name="chBasePlan"]').forEach((r) => {
      r.onchange = () => { baselinePlanId = r.value; };
    });
    wrap.querySelectorAll('[data-plan-open]').forEach((b) => {
      b.onclick = async () => {
        try {
          const data = await api('/api/cost/plans/' + encodeURIComponent(b.dataset.planOpen));
          const p = data.payload;
          st.business = p.business || 'biw';
          st.region = p.region || 'overseas';
          st.anchor_amount = p.anchor_amount || 0;
          st.anchor_rows = p.anchor_rows || ['D4', 'D10'];
          st.anchor_breakdown = p.anchor_breakdown || {};
          st.use_anchor_breakdown = !!p.use_anchor_breakdown;
          st.meta = { ...st.meta, ...(p.meta || {}) };
          st.rates = { ...st.rates, ...(p.rates || {}) };
          st.fx = { ...st.fx, ...(p.fx || {}) };
          st.topdown = { weights: { ...(p.topdown?.weights || {}) }, locked_amounts: { ...(p.topdown?.locked_amounts || {}) } };
          st.bottomup = p.bottomup ? { ...p.bottomup, touched_rows: [] } : { jobs: [], direct_inputs: {}, travel_rate: 0, touched_rows: [] };
          st.fusion = p.fusion || { default_mode: 'topdown', sources: {}, manual_amounts: {} };
          st.fca = { ...st.fca, ...(p.fca || {}) };
          st.opp_risk = (p.opp_risk || []).map((x) => ({ ...x, include: x.include !== false && x.deviation !== 'N' }));
          syncControls();
          await runCalculate();
          toast('已载入方案：' + data.summary.name);
        } catch (err) { toast('载入失败：' + (err.message || err), 'error'); }
      };
    });
    wrap.querySelectorAll('[data-plan-cmp]').forEach((b) => {
      b.onclick = async () => {
        const pid = b.dataset.planCmp;
        if (!baselinePlanId || baselinePlanId === pid) { toast('请先勾选另一条方案作为对比基准', 'error'); return; }
        try {
          const diff = await api(`/api/cost/plans/${encodeURIComponent(pid)}/compare/${encodeURIComponent(baselinePlanId)}`);
          const dwrap = root.querySelector('#chPlanDiffWrap');
          dwrap.innerHTML = `<div class="ch-table-wrap"><table class="ch-table">
            <thead><tr><th>差异项</th><th>基准 · ${esc(diff.baseline.name)}</th><th>对比 · ${esc(diff.current.name)}</th><th>差额</th></tr></thead>
            <tbody>${diff.diffs.length ? diff.diffs.map((d) => `<tr>
              <td>${esc(d.label)}</td>
              <td>${d.unit === '%' ? d.baseline.toFixed(2) + '%' : '¥ ' + money(d.baseline)}</td>
              <td>${d.unit === '%' ? d.current.toFixed(2) + '%' : '¥ ' + money(d.current)}</td>
              <td style="color:${d.delta > 0 ? 'var(--ch-warn)' : 'var(--ch-pos)'};font-weight:600">${d.delta >= 0 ? '+' : ''}${d.unit === '%' ? d.delta.toFixed(2) + '%' : '¥ ' + money(d.delta)}</td>
            </tr>`).join('') : '<tr><td colspan="4" style="text-align:center;color:var(--dim)">两套方案完全一致</td></tr>'}</tbody></table></div>`;
        } catch (err) { toast('对比失败：' + (err.message || err), 'error'); }
      };
    });
    wrap.querySelectorAll('[data-plan-del]').forEach((b) => {
      b.onclick = async () => {
        try {
          await api('/api/cost/plans/' + encodeURIComponent(b.dataset.planDel), { method: 'DELETE' });
          toast('方案已删除');
          await refreshPlans();
        } catch (err) { toast('删除失败：' + (err.message || err), 'error'); }
      };
    });
  }

  async function savePlan() {
    const input = root.querySelector('#chPlanName');
    const name = (input?.value || '').trim();
    if (!name) { toast('请先输入方案名称', 'error'); input?.focus(); return; }
    try {
      await api('/api/cost/plans', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, payload: buildPayload() }),
      });
      input.value = '';
      toast('已保存方案：' + name);
      await refreshPlans();
    } catch (err) { toast('保存失败：' + (err.message || err), 'error'); }
  }

  async function exportV13() {
    const btn = root.querySelector('#chExportV13');
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.textContent = '正在无损生成 V13 (.xlsm)…';
    try {
      const res = await fetch('/api/cost/export-v13', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildPayload()),
      });
      if (!res.ok) {
        let detail = '导出失败';
        try { detail = (await res.json()).detail || detail; } catch {}
        throw new Error(detail);
      }
      const blob = await res.blob();
      const cd = res.headers.get('Content-Disposition') || '';
      const m = cd.match(/filename\*=UTF-8''([^;]+)/i);
      const filename = m ? decodeURIComponent(m[1]) : `${st.meta.project || 'Project'}_Cost_Summary_V13.xlsm`;
      const a = document.createElement('a');
      a.download = filename;
      a.href = URL.createObjectURL(blob);
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      toast('已导出原版 V13 工作簿（保留原格式与宏，已填齐 1/2/3/4 页）');
    } catch (err) {
      toast(err.message || '导出失败', 'error');
    } finally {
      btn.disabled = false;
      btn.innerHTML = old;
    }
  }

  let initialized = false;
  async function ensureInit() {
    if (initialized) return;
    initialized = true;
    config = await api('/api/cost/presets');
    renderShell();
    applyPreset('biw', 'overseas', { keepAnchor: false });
    syncControls();
    await runCalculate();
    await refreshPlans();
  }

  return {
    ensureInit,
    async openFromBatch(batchId, opts = {}) {
      await ensureInit();
      await importFromBatch(batchId, opts);
    },
    async openFromFile(file) {
      await ensureInit();
      await parseUploadedFile(file);
    },
    setAvailableBatch(batchId) {
      const btn = root.querySelector('#chImportBatchBtn');
      if (!btn) return;
      btn.hidden = !batchId;
      btn.onclick = () => importFromBatch(batchId, { autoHint: true });
    },
  };
}
