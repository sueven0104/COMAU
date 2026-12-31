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
  { key: 'D14', label: 'D14 设备总包' },
];

const DRAFT_BUCKET_OPTIONS = [
  { key: 'D4',   label: 'D4 · 国内采购 (Comau China)' },
  { key: 'D10',  label: 'D10 · 电气物料 (Control Material)' },
  { key: 'D6',   label: 'D6 · 机械制造 (Manufacturing)' },
  { key: 'D17',  label: 'D17 · 备件 (Spare parts)' },
  { key: 'D5',   label: 'D5 · 当地采购 (Local Comau)' },
  { key: 'D14', label: 'D14 · 设备总包' },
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

const ENGINEERING = [
  ['robot_qty', '机器人', '台'], ['station_qty', '工位', '个'],
  ['fixture_qty', '夹具', '套'], ['plc_qty', 'PLC', '台'],
  ['duration_months', '项目工期', '月', 0, 120, 'any'],
  ['shift_count', '每日班次', '班', 0, 3],
  ['complexity', '产线复杂度', ''], ['productivity_factor', '工时校准', '倍', .25, 4, 'any'],
];
const SOURCE_NAMES = { preset: '预设', imported: '清单', manual: '手填', saved: '方案' };
const signed = value => (value > 0 ? '+' : '') + money(value);
const difference = (delta, percent) => delta == null ? '待核对' :
  `${signed(delta)}${percent == null ? '（基数为零）' : `（${signed(percent)}%）`}`;
const planValue = (value, unit) => unit === '元' ? '¥ ' + money(value) : fmtDec.format(value) + esc(unit);

export function createCostHub(root, { api, toast }) {
  let config = null;
  let calcSeq = 0;
  let calcTimer = null;
  let sourceSeq = 0;
  let ready = false;
  let draftPage = 0;
  const pageSize = 100;
  const blankBu = () => ({ jobs: [], direct_inputs: {}, travel_rate: 0, touched_rows: [], edited_inputs: [] });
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
    anchor_status: {},
    use_anchor_breakdown: false,
    parsed_list: null,
    meta: { client: 'COMAU Customer', project: '焊装项目 · 海外交付', commodity: 'BIW' },
    engineering: {},
    engineering_origin: {},
    rates: { inflation: 0.01, duty_rate: 0.1375, contingency: 0.01, overhead: 0.0149, margin: 0.13, vat_rate: 0.13, warranty_rate: 0.0025, quality_rate: 0.0020 },
    fx: { eur_cny: 7.694, usd_cny: 7.20 },
    topdown: { weights: {}, locked_amounts: {}, edited_share: null },
    bottomup: blankBu(),
    fusion: { default_mode: 'topdown', sources: {}, manual_amounts: {} },
    fca: { best_discounts: {}, bid_discounts: {}, best_margin: 0.13, bid_margin: 0.13, target_price: 0, target_margin: 0.13 },
    opp_risk: [],
    result: null,
  };

  function presetOf(b = st.business, r = st.region) {
    return config.presets[`${b}_${r}`];
  }

  function setEngineering(values = {}, origins = {}) {
    st.engineering = { ...presetOf().engineering };
    st.engineering_origin = {};
    for (const [key] of ENGINEERING) {
      const imported = st.parsed_list?.['detected_' + key];
      if (values[key] != null && origins[key] !== 'preset') {
        st.engineering[key] = values[key];
        st.engineering_origin[key] = origins[key] || 'saved';
      } else if (imported != null) {
        st.engineering[key] = imported;
        st.engineering_origin[key] = 'imported';
      } else {
        st.engineering_origin[key] = 'preset';
      }
    }
  }

  function applyPreset(b, r, { keepAnchor = true, keepMeta = false, preserveInputs = false } = {}) {
    st.business = b;
    st.region = r;
    const p = presetOf(b, r);
    st.topdown.weights = { ...p.direct_weights };
    delete st.topdown.reference_amount;
    st.topdown.locked_amounts = {};
    st.topdown.edited_share = null;
    st.rates = { ...p.rates };
    if (!st.parsed_list) st.fx = { ...p.fx };
    st.fca.best_margin = p.rates.margin;
    st.fca.bid_margin = p.rates.margin;
    st.fca.target_margin = p.rates.margin;
    if (!keepAnchor) {
      st.anchor_amount = p.default_anchor_amount;
      st.anchor_rows = [...p.default_anchor_rows];
      st.use_anchor_breakdown = false;
    } else if (!st.use_anchor_breakdown) {
      st.anchor_rows = [...p.default_anchor_rows];
    }
    if (!keepMeta) {
      st.meta.project = st.parsed_list ? st.parsed_list.source_name.replace(/\.xls[xm]$/i, '') : p.title;
      st.meta.commodity = b === 'biw' ? 'BIW' : 'Powertrain';
    }
    if (preserveInputs) {
      setEngineering(st.engineering, st.engineering_origin);
      st.bottomup.travel_rate = r === 'overseas' ? config.travel_rate : 0;
    } else {
      setEngineering();
      st.bottomup = blankBu();
    }
    if (st.use_anchor_breakdown) {
      for (const k of st.anchor_rows) {
        if (!p.direct_weights[k]) st.anchor_status[k] = 'partial';
      }
    }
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
      anchor_status: st.anchor_status,
      use_anchor_breakdown: st.use_anchor_breakdown,
      meta: st.meta,
      engineering: st.engineering,
      engineering_origin: st.engineering_origin,
      rates: st.rates,
      fx: st.fx,
      topdown: st.topdown,
      bottomup: st.bottomup.jobs.length ? st.bottomup : null,
      fusion: st.fusion,
      fca: st.fca,
      opp_risk: st.opp_risk,
    };
  }

  function setReady(value) {
    ready = value;
    root.querySelector('#chExportV13').disabled = !value;
    const save = root.querySelector('#chSavePlan');
    if (save) save.disabled = !value;
  }

  function checkedPayload() {
    if (!ready) throw new Error('请先完成测算再保存或导出');
    const { fused, fca } = st.result;
    return { ...buildPayload(), expected_totals: [
      fused.total_cost, fused.price_ex_vat, fused.price_inc_vat, fca.b_price, fca.c_price,
    ] };
  }

  function scheduleCalc(immediate = false) {
    clearTimeout(calcTimer);
    ++calcSeq;
    setReady(false);
    if (immediate) return runCalculate();
    calcTimer = setTimeout(runCalculate, 120);
  }

  async function runCalculate() {
    if (!config) return;
    clearTimeout(calcTimer);
    const seq = ++calcSeq;
    setReady(false);
    const notice = root.querySelector('#chCoverageNotice');
    const pending = st.engineView !== 'bottomup' && st.use_anchor_breakdown &&
      !Object.keys(st.anchor_breakdown).some(k => st.anchor_status[k] === 'complete' && st.anchor_breakdown[k] > 0);
    for (const id of ['chKpiStrip', 'chSubBar', 'chWorkspace', 'chCommercial', 'chMultBadge', 'chReview']) {
      root.querySelector('#' + id).hidden = pending;
    }
    if (pending) root.querySelector('#chWaterfall').hidden = true;
    root.querySelector('#chWarnBanner').hidden = true;
    notice.hidden = !pending;
    if (pending) {
      st.result = null;
      notice.textContent = '反推总价需要至少一个有历史权重的科目已报齐。也可以切换到 Bottom-Up，单独测算工时和已知成本。';
      root.querySelector('#chHourSummary').textContent = '可切换至 Bottom-Up 独立预测';
      return;
    }
    try {
      const res = await api('/api/cost/calculate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildPayload()),
      });
      if (seq !== calcSeq) return;
      st.result = res;
      // 历史比例编辑只在该模型内配平，不回写两种算法共享的采购金额。
      if (res.topdown && st.topdown.edited_share) {
        st.topdown.weights = { ...res.topdown.weights };
        st.topdown.locked_amounts = { ...res.topdown.locked_amounts };
        if (!st.use_anchor_breakdown && st.anchor_rows.some(k => Object.hasOwn(st.topdown.locked_amounts, k))) {
          st.topdown.reference_amount = res.topdown.anchor_amount;
        }
        st.topdown.edited_share = null;
      }
      st.bottomup.jobs = res.bottomup.jobs.map(({ row, hours, rates, shares, source, custom_mix }) =>
        ({ row, hours, rates, shares, source, custom_mix }));
      st.bottomup.direct_inputs = { ...res.bottomup.direct_inputs };
      st.bottomup.travel_rate = res.bottomup.travel_rate;
      st.bottomup.edited_inputs = res.bottomup.edited_inputs;
      root.querySelector('#chHourSummary').textContent =
        `预测 ${fmtDec.format(res.bottomup.predicted_hours)} h · 采纳 ${fmtDec.format(res.bottomup.total_hours)} h`;
      renderBody();
      setReady(true);
    } catch (err) {
      if (seq !== calcSeq) return;
      notice.hidden = false;
      notice.textContent = '未更新报价，请修正输入。' + (err.message || err);
      root.querySelector('#chKpiStrip').hidden = true;
      root.querySelector('#chWaterfall').hidden = true;
      root.querySelector('#chSubBar').hidden = true;
      root.querySelector('#chReview').hidden = true;
      root.querySelector('#chHourSummary').textContent = '待修正';
      st.topdown.edited_share = null;
      toast(notice.textContent, 'error');
    }
  }

  function renderShell() {
    root.innerHTML = `
      <div class="ch-stack">
        <!-- 业务、交付区域和计算引擎 -->
        <div class="panel ch-command">
          <div class="ch-seg-group">
            <div class="ch-seg" role="group" aria-label="业务类型">
              <button type="button" data-biz="biw" aria-pressed="true">焊装项目<span> · BIW</span></button>
              <button type="button" data-biz="powertrain" aria-pressed="false">动力项目<span> · Powertrain</span></button>
            </div>
            <div class="ch-seg ch-region" role="group" aria-label="交付区域">
              <button type="button" data-reg="domestic" aria-pressed="false">国内项目</button>
              <button type="button" data-reg="overseas" aria-pressed="true">海外项目</button>
            </div>
            <div class="ch-seg ch-engine" role="group" aria-label="计算引擎">
              <button type="button" data-engine="topdown" aria-pressed="true">快速估算<span> Top-Down</span></button>
              <button type="button" data-engine="bottomup" aria-pressed="false">精细核算<span> Bottom-Up</span></button>
              <button type="button" data-engine="hybrid" aria-pressed="false"><span>双引擎</span>对比与融合</button>
            </div>
          </div>
          <div class="ch-actions">
            <select class="ch-jump" aria-label="快速定位">
              <option value="">快速定位</option>
              <option value="chOverview">采购范围</option>
              <option value="chInputs">项目与工程</option>
              <option value="chCrosscheck">交叉核对</option>
              <option value="chWorkspace">成本明细</option>
              <option value="chCommercial">商务报价</option>
              <option value="chLibrary">方案库</option>
            </select>
            <button type="button" class="btn btn-ghost sm" id="chResetPreset">恢复基准</button>
            <button type="button" class="btn btn-primary" id="chExportV13">
              导出 V13<span>（.xlsm）</span>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>
            </button>
          </div>
        </div>

        <!-- 核心结果与采购范围一起显示，清单明细单独占满一行。 -->
        <section class="panel ch-overview" id="chOverview" aria-label="项目报价与采购范围">
          <div class="ch-kpi-strip" id="chKpiStrip"></div>
          <div class="ch-estimate">
            <div class="ch-anchor-card">
              <div class="ch-anchor-top">
                <label id="chAnchorLabel" for="chAnchorAmt">已报齐的采购总额（人民币未税）</label>
                <span class="ch-mult-badge" id="chMultBadge">反推倍数 —</span>
              </div>
              <div class="ch-anchor-tools">
                <div class="ch-money-input">
                  <span>¥</span>
                  <input id="chAnchorAmt" type="number" min="0" step="1000" value="${st.anchor_amount}">
                </div>
                <input type="file" id="chUploadList" accept=".xlsx,.xlsm" hidden>
                <button type="button" class="btn btn-ghost sm" id="chUploadListBtn">上传清单 / 草稿</button>
                <button type="button" class="btn btn-ghost sm" id="chImportBatchBtn" hidden>从「清单匹配」带入采购总价</button>
              </div>
              <div class="ch-anchor-buckets" id="chAnchorBuckets"></div>
            </div>
            <section class="ch-waterfall" id="chWaterfall" aria-label="报价构成瀑布图" hidden>
              <div class="ch-card-head">
                <h3>从成本到报价 <small></small></h3>
                <div class="ch-fall-readout" aria-hidden="true"></div>
              </div>
              <div class="ch-fall-plot"></div>
            </section>
          </div>
          <div class="ch-warn-banner" id="chCoverageNotice" role="status" hidden></div>
          <div class="ch-warn-banner" id="chWarnBanner" hidden></div>
          <div class="ch-source-banner" id="chSourceBanner" hidden></div>
          <div id="chDraftDetailWrap" hidden></div>
        </section>

        <section class="panel ch-inputs" id="chInputs" aria-label="项目信息和工程参数">
          <div class="ch-meta">
            <div class="ch-card-head"><h3>项目与汇率</h3></div>
            <div class="ch-meta-grid" id="chMetaBar">
              <label class="ch-meta-item">客户<input data-meta="client" type="text"></label>
              <label class="ch-meta-item">项目<input data-meta="project" type="text"></label>
              <label class="ch-meta-item">产线<input data-meta="commodity" type="text"></label>
              <label class="ch-meta-item">EUR / CNY<input data-fx="eur_cny" type="number" min="0.1" step="0.001"></label>
              <label class="ch-meta-item">USD / CNY<input data-fx="usd_cny" type="number" min="0.1" step="0.01"></label>
            </div>
          </div>
          <div class="ch-engineering">
            <div class="ch-card-head">
              <h3>工程量与工时预测</h3>
              <strong id="chHourSummary" aria-live="polite"></strong>
            </div>
            <div class="ch-eng-grid">
              ${ENGINEERING.map(([key, title, unit, min = 0, max = 100000, step = 1]) => `
                <label class="ch-eng-field">
                  <span>${title} <small data-eng-origin="${key}"></small></span>
                  ${key === 'complexity' ? `<select data-eng="${key}" aria-label="${title}">
                    <option value="simple">简单 ×0.8</option>
                    <option value="standard">标准 ×1.0</option>
                    <option value="complex">复杂 ×1.2</option>
                  </select>` : `<span class="ch-eng-input"><input type="number" aria-label="${title}" data-eng="${key}"
                     min="${min}" max="${max}" step="${step}" required><span>${unit}</span></span>`}
                </label>`).join('')}
            </div>
          </div>
          <div class="ch-eng-foot">42 个工种按代表性工艺和 V13 定额估算，未经项目实绩校准。请核对预设值。复杂度仅调整技术工时，校准倍数适用于全部预测工时，手工与历史工时单独保留。</div>
        </section>

        <section class="panel ch-crosscheck" id="chCrosscheck" aria-label="工程与历史交叉核对">
          <div class="ch-sub-bar" id="chSubBar"></div>
          <div class="ch-review" id="chReview"></div>
        </section>

        <!-- 主计算区（Top-Down / Bottom-Up / 双引擎融合） -->
        <div id="chWorkspace"></div>

        <!-- 商务报价模拟（毛利率 / FCA 三栏折扣 / Opp&Risk / 方案库） -->
        <div class="panel ch-commercial" id="chCommercial"></div>
      <details class="ch-details" id="chLibrary">
        <summary>报价测算方案库 · 保存与双方案对比 <span id="chPlanSummary">${plansCache.length ? `已保存 ${plansCache.length} 个方案` : '支持正式版与路演版'}</span></summary>
        <div class="ch-details-body">
          <div class="ch-plan-bar">
            <input type="text" id="chPlanName" maxlength="60" placeholder="输入方案名称，例如：UB SUB 焊装海外初版报价">
            <button type="button" class="btn btn-primary sm" id="chSavePlan">保存当前方案</button>
          </div>
          <div id="chPlanTableWrap"></div>
          <div id="chPlanDiffWrap" style="margin-top:12px"></div>
        </div>
      </details>
      </div>
    `;

    bindShellEvents();
    root.querySelector('#chSavePlan').onclick = savePlan;
  }

  function bindShellEvents() {
    root.querySelector('.ch-jump').onchange = ({ target }) => {
      if (!target.value) return;
      const section = root.querySelector('#' + target.value);
      target.value = '';
      if (!section.getClientRects().length) {
        toast('请先确认采购范围并完成测算');
        return;
      }
      if (section instanceof HTMLDetailsElement) section.open = true;
      const first = section.querySelector('summary, input:not([type=hidden],:disabled), button:not(:disabled)');
      first?.focus({ preventScroll: true });
      section.scrollIntoView({ block: 'start' });
    };
    root.querySelectorAll('[data-biz]').forEach((btn) => {
      btn.onclick = () => {
        const b = btn.dataset.biz;
        if (b === st.business) return;
        applyPreset(b, st.region, { keepAnchor: st.use_anchor_breakdown, preserveInputs: true });
        syncControls();
        scheduleCalc(true);
      };
    });
    root.querySelectorAll('[data-reg]').forEach((btn) => {
      btn.onclick = () => {
        const r = btn.dataset.reg;
        if (r === st.region) return;
        applyPreset(st.business, r, { keepAnchor: true, keepMeta: !!st.parsed_list, preserveInputs: true });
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
      applyPreset(st.business, st.region, { keepAnchor: st.use_anchor_breakdown });
      syncControls();
      scheduleCalc(true);
      toast('已恢复当前场景默认比例与费率基准');
    };
    root.querySelector('#chExportV13').onclick = exportV13;

    const amtIn = root.querySelector('#chAnchorAmt');
    amtIn.oninput = () => {
      if (amtIn.readOnly) return;
      const v = amtIn.valueAsNumber;
      if (Number.isFinite(v) && v >= 0) {
        // 用户重新指定采购总额时释放采购行的旧锁定，避免新总额立刻被旧金额覆盖。
        for (const k of st.anchor_rows) delete st.topdown.locked_amounts[k];
        delete st.topdown.reference_amount;
        st.anchor_amount = v;
        st.use_anchor_breakdown = false;
        scheduleCalc();
      }
    };
    amtIn.onchange = () => { amtIn.value = st.anchor_amount.toFixed(2); };

    const fileIn = root.querySelector('#chUploadList');
    root.querySelector('#chUploadListBtn').onclick = () => fileIn.click();
    fileIn.onchange = async () => {
      const f = fileIn.files?.[0];
      fileIn.value = '';
      if (!f) return;
      await parseUploadedFile(f);
    };

    root.querySelectorAll('[data-eng]').forEach(el => {
      el.oninput = () => {
        if (!el.validity.valid) {
          ++calcSeq;
          clearTimeout(calcTimer);
          setReady(false);
          return;
        }
        const k = el.dataset.eng;
        st.engineering[k] = el.type === 'number' ? el.valueAsNumber : el.value;
        st.engineering_origin[k] = 'manual';
        syncEngineering();
        scheduleCalc();
      };
      el.onchange = () => {
        if (!el.validity.valid) {
          el.value = st.engineering[el.dataset.eng];
          toast('工程量超出范围或格式错误，已恢复上次有效值', 'error');
          scheduleCalc(true);
        }
      };
    });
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

  function syncEngineering() {
    for (const [k] of ENGINEERING) {
      const el = root.querySelector(`[data-eng="${k}"]`);
      if (el !== document.activeElement) el.value = st.engineering[k];
      const origin = root.querySelector(`[data-eng-origin="${k}"]`);
      origin.textContent = SOURCE_NAMES[st.engineering_origin[k]] || '方案';
      origin.dataset.origin = st.engineering_origin[k];
    }
  }

  function syncControls() {
    syncEngineering();
    root.querySelectorAll('[data-biz]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.biz === st.business)));
    root.querySelectorAll('[data-reg]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.reg === st.region)));
    root.querySelectorAll('[data-engine]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.engine === st.engineView)));
    const amtIn = root.querySelector('#chAnchorAmt');
    amtIn.readOnly = st.use_anchor_breakdown;
    root.querySelector('#chAnchorLabel').textContent = st.use_anchor_breakdown
      ? '清单已知金额（人民币未税，含部分已报）' : '已报齐的采购总额（人民币未税）';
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
    const weights = presetOf().direct_weights;
    if (st.use_anchor_breakdown) {
      box.innerHTML = '<span class="ch-lbl">仅已报齐的科目参与反推。部分已报按已知金额与估算值取较大值。</span>' +
        ANCHOR_OPTIONS.map(({key, label}) => {
          const value = st.anchor_breakdown[key] || 0;
          const complete = st.anchor_status[key] === 'complete';
          const canAnchor = value > 0 && weights[key] > 0;
          return `<label class="ch-bucket-pill ${complete ? 'is-on' : ''}">${label}
            ${value > 0 ? '<b>¥' + money(value) + '</b>' : ''}
            <select class="ch-bucket-sel" data-coverage="${key}" ${canAnchor ? '' : 'disabled'}>
              ${!value ? '<option value="unknown">未知</option>' :
                `<option value="partial">部分已报${canAnchor ? '' : ' · 无历史权重'}</option>
                ${canAnchor ? `<option value="complete" ${complete ? 'selected' : ''}>已报齐</option>` : ''}`}
            </select></label>`;
        }).join('');
      box.querySelectorAll('[data-coverage]').forEach(el => {
        el.onchange = () => {
          const k = el.dataset.coverage;
          st.anchor_status[k] = el.value;
          if (el.value === 'complete') {
            delete st.topdown.locked_amounts[k];
            delete st.fusion.manual_amounts[k];
            delete st.fusion.sources[k];
            st.bottomup.edited_inputs = st.bottomup.edited_inputs.filter(x => x !== k);
            st.bottomup.direct_inputs[k] = st.anchor_breakdown[k];
          }
          renderAnchorBuckets();
          scheduleCalc(true);
        };
      });
      return;
    }
    box.innerHTML = '<span class="ch-lbl">采购总额包含的科目</span>' + ANCHOR_OPTIONS.map(({key,label}) =>
      `<label class="ch-bucket-pill ${st.anchor_rows.includes(key) ? 'is-on' : ''}">
        <input type="checkbox" data-anchor-row="${key}" ${st.anchor_rows.includes(key) ? 'checked' : ''} ${weights[key] ? '' : 'disabled'}>
        ${label}${weights[key] ? '' : '<small>无历史权重</small>'}</label>`).join('');
    box.querySelectorAll('[data-anchor-row]').forEach(cb => {
      cb.onchange = () => {
        const set = new Set(st.anchor_rows);
        if (cb.checked) set.add(cb.dataset.anchorRow);
        else if (set.size > 1) set.delete(cb.dataset.anchorRow);
        else { cb.checked = true; toast('至少保留一个采购科目', 'error'); return; }
        st.anchor_rows = [...set];
        delete st.topdown.reference_amount;
        renderAnchorBuckets();
        scheduleCalc(true);
      };
    });
  }

  function setBuckets(buckets) {
    const previous = st.anchor_breakdown;
    st.anchor_breakdown = { ...buckets };
    st.anchor_rows = Object.keys(buckets).filter(k => buckets[k] > 0);
    st.anchor_amount = Math.round(st.anchor_rows.reduce((sum,k) => sum + buckets[k], 0) * 100) / 100;
    st.use_anchor_breakdown = true;
    for (const k of Object.keys(buckets)) {
      if (buckets[k] <= 0) st.anchor_status[k] = 'unknown';
      else if (previous[k] !== buckets[k] || !st.anchor_status[k]) st.anchor_status[k] = 'partial';
    }
  }

  function recomputeDraftBuckets() {
    const data = st.parsed_list;
    if (!data) return;
    const cents = Object.fromEntries(ANCHOR_OPTIONS.map(o => [o.key, 0]));
    for (const it of data.items) {
      if (Object.hasOwn(cents, it.bucket) && Number.isFinite(it.subtotal_cny)) {
        cents[it.bucket] += Math.round(it.subtotal_cny * 100);
      }
    }
    data.buckets = Object.fromEntries(Object.entries(cents).map(([k,v]) => [k, v / 100]));
    setBuckets(data.buckets);
    data.anchor_total = data.total_cny = st.anchor_amount;
    data.recommended_anchor_rows = [...st.anchor_rows];
    renderDraftBannerAndDetail();
    syncControls();
    scheduleCalc(true);
  }

  function resetList() {
    ++sourceSeq;
    draftPage = 0;
    st.parsed_list = null;
    st.anchor_status = {};
    st.anchor_breakdown = {};
    st.use_anchor_breakdown = false;
    st.opp_risk = [];
    st.fca = { best_discounts: {}, bid_discounts: {}, target_price: 0 };
    st.meta.client = '';
    root.querySelector('#chPlanName').value = '';
    root.querySelector('#chPlanDiffWrap').replaceChildren();
    applyPreset(st.business, st.region, { keepAnchor: false });
  }

  function renderDraftBannerAndDetail() {
    const data = st.parsed_list;
    const banner = root.querySelector('#chSourceBanner');
    const detailWrap = root.querySelector('#chDraftDetailWrap');
    if (!data) {
      banner.replaceChildren();
      banner.hidden = !st.use_anchor_breakdown;
      if (st.use_anchor_breakdown) {
        banner.innerHTML = '此方案仅保存了汇总，未保留原清单明细。<button type="button" class="btn btn-ghost sm">清除汇总</button>';
        banner.querySelector('button').onclick = clearList;
      }
      detailWrap.hidden = true;
      detailWrap.innerHTML = '';
      return;
    }
    const b = data.buckets || {};
    const splitParts = ANCHOR_OPTIONS.map(o => o.key)
      .filter((k) => (b[k] || 0) > 0)
      .map((k) => {
        const lbl = ANCHOR_OPTIONS.find((x) => x.key === k)?.label || k;
        return `<span>${lbl} <b>¥${money(b[k])}</b></span>`;
      });
    banner.hidden = false;
    banner.innerHTML = `
      <span>已载入草稿/清单：<b>${esc(data.source_name)}</b> · 有效定价 <b>${data.priced_count} / ${data.item_count}</b> 行 · 草稿计入总数 <b>¥${money(data.total_cny)}</b>${data.conversion_notes?.length ? ' · ' + esc(data.conversion_notes.join('、')) : ''}</span>
      <span class="ch-draft-splits">${splitParts.length ? splitParts.join(' + ') : '未分配科目'}</span>
      ${data.warnings?.length ? `<details class="ch-import-warnings"><summary>有 ${data.warnings.length} 行未计入，展开核对</summary>
        ${data.warnings.map(w => `<div>${esc(w)}</div>`).join('')}</details>` : ''}
      ${data.conversion_notes?.length && data.import_rates ? `<small>该清单按导入时汇率和税率折算（EUR ${data.import_rates.eur_cny}，USD ${data.import_rates.usd_cny}，默认税率 ${pct(data.import_rates.vat_rate)}）。要更新采购金额请重新导入。</small>` : ''}
      <button type="button" class="btn btn-ghost sm" id="chClearList">清除清单</button>
    `;
    banner.querySelector('#chClearList').onclick = clearList;
    function clearList() {
      resetList();
      renderDraftBannerAndDetail();
      syncControls();
      scheduleCalc(true);
    }

    const items = data.items || [];
    const start = draftPage * pageSize;
    const wasOpen = detailWrap.querySelector('details')?.open;
    detailWrap.hidden = !items.length;
    if (!items.length) return;
    detailWrap.innerHTML = `
      <details class="ch-details" style="margin-top:10px" ${wasOpen ? 'open' : ''}>
        <summary>逐行调整采购科目（共 ${items.length} 行）<span>变更科目后，请重新确认受影响的金额是否已报齐。</span></summary>
        <div class="ch-details-body">
          ${items.length > pageSize ? `<div class="ch-actions">
            <button class="btn btn-ghost sm" data-page="-1" ${!start ? 'disabled' : ''}>上一页</button>
            <span>第 ${draftPage+1} / ${Math.ceil(items.length/pageSize)} 页</span>
            <button class="btn btn-ghost sm" data-page="1" ${start + pageSize >= items.length ? 'disabled' : ''}>下一页</button>
          </div>` : ''}
          <div class="ch-table-wrap" style="max-height:300px;overflow:auto">
            <table class="ch-table">
              <thead><tr><th>行</th><th>设备 / 规格</th><th>数量</th><th>未税单价 (CNY)</th><th>未税小计 (CNY)</th><th style="text-align:left">归入 V13 科目</th></tr></thead>
              <tbody>
                ${items.slice(start, start + pageSize).map((it, idx) => `<tr>
                  <td class="ch-row-code">${start + idx + 1}</td>
                  <td><span class="ch-row-name">${esc(it.product || '—')}</span>${it.spec ? `<span class="ch-row-sub">${esc(it.spec)}</span>` : ''}</td>
                  <td>${it.qty == null ? '—' : fmtDec.format(it.qty)}</td>
                  <td>¥ ${money(it.unit_price_cny)}</td>
                  <td><b>¥ ${money(it.subtotal_cny)}</b></td>
                  <td style="text-align:left">
                    ${it.warning ? `<span class="ch-import-warnings">${esc(it.warning)}</span>` : ''}
                    <select class="ch-bucket-sel" data-draft-idx="${start + idx}" ${it.warning ? 'disabled' : ''}>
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
    detailWrap.querySelectorAll('[data-page]').forEach(btn => {
      btn.onclick = () => {
        draftPage += Number(btn.dataset.page);
        renderDraftBannerAndDetail();
      };
    });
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
    const fx = st.fx;
    const vat = st.rates.vat_rate;
    resetList();
    st.fx = fx;
    st.rates.vat_rate = vat;
    st.parsed_list = data;
    data.import_rates = { ...fx, vat_rate: vat };
    setBuckets(data.buckets);
    st.meta.project = (data.source_name || '客户项目').replace(/\.xls[xm]$/i, '');
    setEngineering();
    renderDraftBannerAndDetail();
    syncControls();
    scheduleCalc(true);
  }

  async function parseUploadedFile(file) {
    const seq = ++sourceSeq;
    const fd = new FormData();
    fd.append('file', file);
    const btn = root.querySelector('#chUploadListBtn');
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '解析中…';
    try {
      const qs = new URLSearchParams({ eur_cny: st.fx.eur_cny, usd_cny: st.fx.usd_cny, vat_rate: st.rates.vat_rate });
      const data = await api('/api/cost/parse-list?' + qs.toString(), { method: 'POST', body: fd });
      if (seq !== sourceSeq) return;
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
    const seq = ++sourceSeq;
    try {
      const qs = new URLSearchParams({ eur_cny: st.fx.eur_cny, usd_cny: st.fx.usd_cny, vat_rate: st.rates.vat_rate });
      const data = await api(`/api/cost/from-batch/${encodeURIComponent(batchId)}?${qs.toString()}`);
      if (seq !== sourceSeq) return;
      if (autoHint) {
        if (/EN0/i.test(data.source_name)) Object.assign(st, {business:'biw', region:'overseas'});
        else if (/CN0/i.test(data.source_name)) Object.assign(st, {business:'biw', region:'domestic'});
      }
      applyParsedList(data);
      toast(`已从清单匹配带入 ${data.priced_count} 行采购件（¥${money(data.total_cny)}）`);
    } catch (err) {
      toast('带入失败：' + (err.message || err), 'error');
    }
  }

  // 全程使用已采纳的 V13 金额。小计柱自零起算，其余柱连接前后两次累计值。
  function renderWaterfall(f) {
    const box = root.querySelector('#chWaterfall');
    const plot = box.querySelector('.ch-fall-plot');
    const { purch_cost: purchase, direct_sum: direct, total_cost: cost, price_ex_vat: net, price_inc_vat: gross } = f;
    const work = BUCKET_META.find(b => b.key === 'labour').rows;
    const labour = work.reduce((sum, k) => sum + f.amounts[k], 0);
    const steps = [
      ['采购及材料', 'D4–D6、D10、D14、D17', 0, purchase, 'blue'],
      ['人工与管理', work.join('、'), purchase, purchase + labour, 'blue'],
      ['其他直接费', 'D13、D16、D18、D19', purchase + labour, direct, 'blue'],
      ['附加及税费', 'D20–D23 · 通胀、海外税费、风险及间接费', direct, cost, 'blue'],
      ['总成本', 'D24 · 合计 D4–D23', 0, cost, 'violet'],
      ['预计毛利', '未税报价 − 总成本', cost, net, 'aqua'],
      ['未税报价', 'D31 · 总成本 + 预计毛利', 0, net, 'violet'],
      ['增值税', '含税报价 − 未税报价', net, gross, 'amber'],
      ['含税报价', 'E31 · 未税报价 + 增值税', 0, gross, 'violet'],
    ];
    const peak = Math.max(...steps.map(s => s[3]));
    box.hidden = steps.some(s => !Number.isFinite(s[3])) || peak <= 0;
    if (box.hidden) return;
    const [unit, unitName] = peak >= 1e10 ? [1e8, '亿元'] : peak >= 1e4 ? [1e4, '万元'] : [1, '元'];
    box.querySelector('small').textContent = unitName;

    // 复用九个按键，重算只移动图形，保留焦点和已选的科目。
    if (!plot.children.length) {
      plot.innerHTML = steps.map(([label], i) => `
        <button type="button" style="--delay:${i * 40}ms" aria-pressed="${i === 6}">
          <span>${label}</span><i aria-hidden="true"><em></em></i><b></b>
        </button>`).join('');
    }
    const buttons = [...plot.children];
    const readout = box.querySelector('.ch-fall-readout');
    const inspect = button => {
      buttons.forEach(el => el.classList.toggle('inspected', el === button));
      readout.style.setProperty('--tone', button.style.getPropertyValue('--tone'));
      readout.textContent = button.getAttribute('aria-label');
    };
    const selected = () => plot.querySelector('[aria-pressed=true]');
    plot.onpointerleave = () => inspect(plot.querySelector(':focus-visible') || selected());
    buttons.forEach((button, i) => {
      const [label, description, from, to, tone] = steps[i];
      const amount = to - from;
      const value = Math.abs(amount) / unit;
      const sign = amount <= -.005 ? '−' : tone !== 'violet' && amount >= .005 ? '+' : '';
      const css = button.style;
      css.setProperty('--tone', `var(--viz-${amount <= -.005 ? 'rose' : tone})`);
      css.setProperty('--start', Math.min(from, to) / peak * 100 + '%');
      css.setProperty('--size', Math.abs(amount) / peak * 100 + '%');
      css.setProperty('--end', to / peak * 100 + '%');
      button.querySelector('b').textContent = sign +
        (value < .005 && Math.abs(amount) >= .005 ? '<0.01' : money(value));
      button.setAttribute('aria-label', `${label}　¥ ${money(amount)}　·　${description}`);
      button.onpointerenter = button.onfocus = () => inspect(button);
      button.onblur = () => inspect(selected());
      button.onkeydown = event => {
        const move = { ArrowLeft:-1, ArrowUp:-1, ArrowRight:1, ArrowDown:1 }[event.key];
        if (!move) return;
        event.preventDefault();
        buttons[i + move]?.focus();
      };
      button.onclick = () => {
        selected().setAttribute('aria-pressed', 'false');
        button.setAttribute('aria-pressed', 'true');
        inspect(button);
      };
    });
    inspect(selected());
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
    multEl.hidden = !td;
    multEl.textContent = td ? `反推放大倍数 ${td.multiplier.toFixed(2)}×` : '';
    multEl.classList.toggle('is-warn', !!td?.multiplier_warning);
    if (td?.multiplier_warning && st.engineView !== 'bottomup') {
      const anchorShare = td.multiplier > 0 ? (100 / td.multiplier).toFixed(1) : '0';
      warnEl.hidden = false;
      warnEl.textContent = `采购范围仅占历史估算总成本的 ${anchorShare}%，漏项会放大报价偏差。请核对已报齐的科目，或切换至「对比与融合」用工程工时校核。`;
    } else {
      warnEl.hidden = true;
    }

    if (f.reserve_shortfall > 0) {
      warnEl.hidden = false;
      warnEl.textContent = `D16 金额不足，质保和质量费按比例缩减，共缺 ¥${money(f.reserve_shortfall)}。请提高 D16 或采用工时核算。`;
    }
    // Hero KPI Strip
    root.querySelector('#chKpiStrip').innerHTML = `
      <div class="ch-kpi-cell main">
        <span>项目未税报价 · D31（人民币）</span>
        <strong>¥ ${money(f.price_ex_vat)}</strong>
        <small>≈ € ${money(res.kpi.price_eur)} · $ ${money(res.kpi.price_usd)}</small>
      </div>
      <div class="ch-kpi-cell">
        <span>项目含税报价 · E31</span>
        <strong>¥ ${money(f.price_inc_vat)}</strong>
        <small>增值税（${(f.vat_rate * 100).toFixed(0)}%）¥ ${money(f.price_inc_vat - f.price_ex_vat)}</small>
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

    renderWaterfall(f);
    const cmp = res.comparison;
    root.querySelector('#chSubBar').innerHTML = `
      <div><span>FCA 预估未税价</span><b>¥ ${money(fca.b_price)}</b></div>
      <div><span>FCA 投标未税价</span><b>¥ ${money(fca.c_price)}</b></div>
      <div><span>历史比例总成本</span><b>${td ? '¥ ' + money(td.total_cost) : '采购未报齐'}</b></div>
      <div><span>工程核算总成本</span><b>¥ ${money(bu.total_cost)}</b></div>
      <div><span>工程与历史总差额</span><b class="${cmp.alert_count ? 'ch-diff-warn' : ''}">${difference(cmp.total_diff,cmp.total_diff_pct)}</b></div>
    `;
    const largest = cmp.rows.filter(r => cmp.work_keys.includes(r.key) && r.alert)
        .sort((a,b) => Math.abs(b.diff) - Math.abs(a.diff)).slice(0,3);
    const split = bu.unallocated_keys;
    const missing = BU_DIRECT_FIELDS.filter(field => bu.missing_inputs.includes(field.key));
    root.querySelector('#chReview').innerHTML = `
      <div class="ch-review-summary">
        <b>工程与历史交叉核对</b>
        <span>工程预测 ${cmp.predicted_jobs} 项 · 人工及实绩 ${cmp.verified_jobs}/${cmp.job_count} 项</span>
        ${td ? `<span>设计、安装和项目管理差额 <b>${difference(cmp.work_diff,cmp.work_diff_pct)}</b></span>
          <span>${cmp.alert_count} 项待核对</span>` : '<span>尚无已报齐的采购科目，仅显示工程测算。</span>'}
      </div>
      ${largest.length ? `<div class="ch-review-alert">优先核对　${largest.map(r =>
        `${r.key} ${esc(r.cn)} ${difference(r.diff,r.diff_pct)}`).join('　·　')}</div>` : ''}
      <div>两套测算共用采购事实和费率。工时独立预测，缺项会影响成本差额。
        ${td && !st.use_anchor_breakdown && Math.abs(td.anchor_amount - st.anchor_amount) > .005
          ? `历史模型按锁定项调整为 ¥${money(td.anchor_amount)}，工程核算沿用原采购额。` : ''}
        ${split.length ? `${split.join('、')} 尚未拆分，工程核算暂列在 ${split[0]}。填写其他分项后自动扣减。` : ''}
      </div>
      ${missing.length ? `<details><summary>工程核算有 ${missing.length} 项未单独录入，暂按 0 元计算，请在报价前核对</summary>
        ${missing.map(f => esc(f.label.replace(' (元)', ''))).join('、')}</details>` : ''}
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
          <td><span style="font-size:11.5px;color:var(--dim);margin-right:4px">${rateLabel}</span><input class="ch-num-in" style="width:72px" type="number" min="0" max="${k === 'D21' ? 100 : 50}" step="0.01" data-rate-key="${rateField}" value="${rVal}" ${disabled ? 'disabled' : ''}> %</td>
          <td><b>¥ ${money(amt)}</b></td>
          <td style="font-weight:600;color:var(--violet-3)">${pct(sh)}</td>
        </tr>`;
      }
      const isAnchor = res.topdown.anchor_rows.includes(k);
      const fixed = isAnchor && st.use_anchor_breakdown;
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
        <td><button type="button" class="ch-lock-btn ${isLocked ? 'on' : ''}" data-td-lock="${k}" ${fixed ? 'disabled' : ''} title="${isLocked ? '解除金额锁定，恢复按比例配平' : '锁定该行为固定金额'}">${isLocked ? '🔒 固定额' : '⚖ 自动配平'}</button></td>
        <td><input class="ch-num-in amt ${isLocked ? 'is-locked' : ''}" type="number" min="0" step="100" data-td-amt="${k}" ${fixed ? 'readonly' : ''} value="${Math.round(amt * 100) / 100}"></td>
        <td><input class="ch-num-in" type="number" min="0" max="95" step="0.01" data-td-share="${k}" value="${shPct}" ${isLocked ? 'disabled' : ''}> %</td>
      </tr>`;
    }).join('');

    ws.innerHTML = `
      <div class="ch-grid-2">
        ${renderVizSidebar(res)}
        <div class="panel ch-work-card">
          <div class="ch-card-head">
            <div>
              <h3>V13 成本明细 · 快速估算</h3>
              <small>调整占比后，其余科目按比例配平至 100%。直接修改金额可锁定该项。</small>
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
          if (st.anchor_rows.includes(k)) delete st.topdown.reference_amount;
        } else {
          st.topdown.locked_amounts[k] = Math.round(res.fused.amounts[k] * 100) / 100;
        }
        scheduleCalc(true);
      };
    });
    ws.querySelectorAll('[data-rate-key]').forEach((el) => {
      el.onchange = () => {
        const v = el.valueAsNumber;
        if (!Number.isFinite(v) || v < 0 || v > Number(el.max)) {
          el.value = (st.rates[el.dataset.rateKey] * 100).toFixed(2);
          toast(`费率应在 0% 到 ${el.max}% 之间，已恢复原值`, 'error');
          return;
        }
        st.topdown.edited_share = null;
        st.rates[el.dataset.rateKey] = v / 100;
        scheduleCalc(true);
      };
    });
  }

  function renderBottomUp(res) {
    const bu = res.bottomup;
    const ws = root.querySelector('#chWorkspace');
    const markTouched = key => {
      if (key && !st.bottomup.touched_rows.includes(key)) st.bottomup.touched_rows.push(key);
    };
    const costRow = row => config.bottomup_jobs.find(x => x.row === row)?.cost_row;
    const expenseRow = key => /^D\d+$/.test(key) ? key : ['measurement','lifting'].includes(key) ? 'D8' : 'D16';
    const jobs = bu.jobs.filter((j) => buStage === '全部' || j.stage === buStage);

    ws.innerHTML = `
      <div class="ch-grid-2">
        ${renderVizSidebar(res)}
        <div class="panel ch-work-card">
          <div class="ch-card-head">
            <div>
              <h3>工程工时与自制外购核算</h3>
              <small>展开工种可查看预测依据。工程确认与历史实绩优先于预测，切回「工程预测」可恢复自动更新。</small>
            </div>
            <div class="ch-actions">
              <button type="button" class="btn btn-ghost sm" id="chSeedBu">全部恢复工程预测</button>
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
                  <th>行</th><th>工种 / 归属科目</th><th>自制占比%</th><th>综合工价</th><th>预测 (h)</th><th>工时来源</th><th>采纳 (h)</th><th>人工费（元）</th>
                </tr>
              </thead>
              <tbody>
                ${jobs.map((j) => {
                  const inhousePct = Math.round(((j.shares[0] || 0) + (j.shares[1] || 0) + (j.shares[2] || 0)) * 100);
                  return `<tr>
                    <td class="ch-row-code">M${j.row}</td>
                    <td><details class="ch-basis"><summary><span class="ch-row-name">${esc(j.cn)}</span> <span class="ch-tag formula">${j.cost_row}</span></summary>
                      <div>${esc(j.basis)} = ${fmtDec.format(j.predicted_hours)} h</div>
                      <span class="ch-row-sub">${esc(j.stage)} · ${esc(j.en)}${j.travel_add > 0 ? ` · 自制差旅 +${j.travel_add}/h` : ''}</span></details></td>
                    <td><input class="ch-num-in" style="width:66px" type="number" min="0" max="100" step="5" data-bu-make="${j.row}" value="${inhousePct}"> %</td>
                    <td>¥ ${money(j.blended_rate)}</td>
                    <td data-predicted="${j.row}">${fmtDec.format(j.predicted_hours)}</td>
                    <td><select class="ch-bucket-sel" data-bu-source="${j.row}">
                      ${Object.entries({predicted:'工程预测',manual:'工程确认',historical:'历史实绩',unverified:'旧方案待核验'})
                        .filter(([key]) => key !== 'unverified' || j.source === key)
                        .map(([key,label]) => `<option value="${key}" ${key === j.source ? 'selected' : ''}>${label}</option>`).join('')}
                    </select></td>
                    <td><input class="ch-num-in" type="number" min="0" step="0.01" data-bu-hrs="${j.row}" value="${j.hours}"></td>
                    <td><b>¥ ${money(j.cost)}</b></td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>

          <div class="ch-bu-direct-grid">
            ${BU_DIRECT_FIELDS.map((f) => `
              <div class="ch-bu-direct-item">
                <label>${f.label} ${bu.missing_inputs.includes(f.key) ? '<small>未录入</small>' : ''}</label>
                <input type="number" min="0" step="100" data-bu-di="${f.key}" ${st.anchor_status[f.key] === 'complete' ? 'readonly' : ''} value="${Math.round((bu.direct_inputs[f.key] || 0) * 100) / 100}">
              </div>
            `).join('')}
          </div>
        </div>
      </div>
    `;

    ws.querySelectorAll('[data-stage]').forEach((b) => {
      b.onclick = () => { buStage = b.dataset.stage; renderBottomUp(st.result); };
    });

    ws.querySelector('#chSeedBu').onclick = () => {
      if (st.bottomup.jobs.some(j => j.source !== 'predicted') &&
          !window.confirm('恢复全部工种的工程预测将替换手填和历史工时，保留工价、配比和直接费用。继续吗？')) return;
      for (const j of st.bottomup.jobs) j.source = 'predicted';
      st.bottomup.touched_rows = [...new Set([
        ...st.bottomup.edited_inputs.map(expenseRow),
        ...st.bottomup.jobs.filter(j => j.custom_mix).map(j => costRow(j.row)),
      ])];
      scheduleCalc(true);
    };

    ws.querySelectorAll('[data-bu-mix]').forEach((btn) => {
      btn.onclick = () => {
        const sh = Number(btn.dataset.buMix) / 100;
        const visibleRows = new Set(jobs.map((j) => j.row));
        st.bottomup.jobs.forEach((j) => {
          if (visibleRows.has(j.row)) {
            j.shares = [sh, 0, 0, 1 - sh, 0];
            j.custom_mix = true;
            markTouched(costRow(j.row));
          }
        });
        scheduleCalc(true);
      };
    });

    ws.querySelectorAll('[data-bu-source]').forEach(el => {
      el.onchange = () => {
        const item = st.bottomup.jobs.find(j => j.row === Number(el.dataset.buSource));
        item.source = el.value;
        if (el.value === 'predicted') {
          const key = costRow(item.row);
          if (!st.bottomup.jobs.some(j => costRow(j.row) === key && (j.source !== 'predicted' || j.custom_mix))
              && !st.bottomup.edited_inputs.some(k => expenseRow(k) === key)) {
            st.bottomup.touched_rows = st.bottomup.touched_rows.filter(k => k !== key);
          }
        } else markTouched(costRow(item.row));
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
          if (item.source !== 'historical') item.source = 'manual';
          markTouched(costRow(row));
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
          item.custom_mix = true;
          markTouched(costRow(row));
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
          if (!st.bottomup.edited_inputs.includes(k)) st.bottomup.edited_inputs.push(k);
          markTouched(expenseRow(k));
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
      const srcCtrl = r.unallocated
        ? '<span class="ch-tag anchor">采购合计 · 同组切换</span>'
        : st.anchor_status[k] === 'complete'
        ? '<span class="ch-tag anchor">清单已报齐</span>'
        : isFormula
        ? '<span class="ch-tag formula">V13 自动重算</span>'
        : `<div class="ch-src-pills">
            <button type="button" class="${r.source === 'topdown' ? 'active' : ''}" data-fuse-row="${k}" data-src="topdown">模型</button>
            <button type="button" class="${r.source === 'bottomup' ? 'active' : ''}" data-fuse-row="${k}" data-src="bottomup">工时</button>
            <button type="button" class="${r.source === 'manual' ? 'active' : ''}" data-fuse-row="${k}" data-src="manual">手动</button>
          </div>`;
      const fusedCell = r.source === 'manual' && st.anchor_status[k] !== 'complete'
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
          <div class="ch-div-txt ${r.alert ? 'alert' : ''}">${r.unallocated ? '采购未拆分' : difference(r.diff,r.diff_pct)}</div>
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
            <h3>双引擎对比与逐项采纳</h3>
            <small>直接成本超过 1,000 元且偏差超过 20% 时提示。历史基数为零时仅比较金额。采用工程值的 D16 按融合总成本计提质保与质量费。</small>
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
                <td>${difference(cmp.total_diff,cmp.total_diff_pct)}</td>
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
          <h3>商务报价模拟</h3>
          <small>联动 V13 工作簿的总成本、FCA 报价、项目摘要和机会与风险四张工作表。</small>
        </div>
      </div>

      <div class="ch-margin-bar">
        <label for="chMarginNum">目标毛利率</label>
        <input type="range" aria-label="目标毛利率滑块" id="chMarginRange" min="0" max="35" step="0.1" value="${(f.margin * 100).toFixed(2)}">
        <input type="number" id="chMarginNum" class="ch-num-in" min="0" max="80" step="0.1" value="${(f.margin * 100).toFixed(2)}"> %
        <label for="chVatNum">增值税率</label>
        <input type="number" id="chVatNum" class="ch-num-in" style="width:66px" min="0" max="30" step="1" value="${(f.vat_rate * 100).toFixed(0)}"> %
        <label for="chTargetPrice">客户目标价（元）</label>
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
    root.querySelector('#chPlanSummary').textContent = plansCache.length ? `已保存 ${plansCache.length} 个方案` : '可保存已完成的测算';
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
          const seq = ++sourceSeq;
          const data = await api('/api/cost/plans/' + encodeURIComponent(b.dataset.planOpen));
          if (seq !== sourceSeq) return;
          const p = data.payload;
          st.business = p.business || 'biw';
          st.region = p.region || 'overseas';
          resetList();
          st.parsed_list = p.parsed_list || null;
          st.anchor_status = { ...(p.anchor_status || {}) };
          st.anchor_amount = p.anchor_amount || 0;
          st.anchor_rows = p.anchor_rows || ['D4', 'D10'];
          st.anchor_breakdown = p.anchor_breakdown || {};
          st.use_anchor_breakdown = !!p.use_anchor_breakdown;
          st.meta = { ...st.meta, ...(p.meta || {}) };
          setEngineering(p.engineering || p.meta, p.engineering_origin);
          st.rates = { ...st.rates, ...(p.rates || {}) };
          st.fx = { ...st.fx, ...(p.fx || {}) };
          st.topdown = { ...p.topdown, weights: { ...(p.topdown?.weights || {}) }, locked_amounts: { ...(p.topdown?.locked_amounts || {}) } };
          st.bottomup = p.bottomup ? { ...blankBu(), ...p.bottomup } : blankBu();
          const legacy = st.bottomup.jobs.some(j => j.source === 'estimated');
          if (legacy) toast('旧方案的反算工时已替换为工程预测，原档案未改动。请复核工程量和费用。');
          st.fusion = p.fusion || { default_mode: 'topdown', sources: {}, manual_amounts: {} };
          st.engineView = p.engine_view || (Object.keys(st.fusion.sources).length ? 'hybrid' : st.fusion.default_mode);
          st.fca = { ...st.fca, ...(p.fca || {}) };
          renderDraftBannerAndDetail();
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
              <td>${planValue(d.baseline, d.unit)}</td>
              <td>${planValue(d.current, d.unit)}</td>
              <td style="color:${d.delta > 0 ? 'var(--ch-warn)' : 'var(--ch-pos)'};font-weight:600">${d.delta >= 0 ? '+' : ''}${planValue(d.delta, d.unit)}</td>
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
        body: JSON.stringify({ name, payload: { ...checkedPayload(), parsed_list: st.parsed_list, engine_view: st.engineView } }),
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
        body: JSON.stringify(checkedPayload()),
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
      btn.disabled = !ready;
      btn.innerHTML = old;
    }
  }

  let initialization;
  function ensureInit() {
    // 页签切换与清单带入可能同时请求初始化，二者必须等待同一份预设。
    return initialization ??= (async () => {
      config = await api('/api/cost/presets');
      renderShell();
      applyPreset('biw', 'overseas', { keepAnchor: false });
      syncControls();
      await runCalculate();
      await refreshPlans();
    })().catch(err => { initialization = null; throw err; });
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
