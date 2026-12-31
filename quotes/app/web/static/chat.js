'use strict';
function createQuoteChat({
  streamChat,
  renderAnswer,
  esc,
  api,
  openHelp,
  openSource,
  friendlyError,
  citeIndexOf,
}) {
  const root = document.querySelector('.qi-surface'),
    get = (s) => root.querySelector(s);
  const app = get('.qi-app'),
    input = get('textarea'),
    dialog = get('.qi-dialog'),
    response = get('.qiref-response');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const motion = () => !reducedMotion.matches;
  const ambient = () => motion() && !document.hidden && document.documentElement.dataset.ambient !== 'off';
  // Only data-dependent controls wait for metadata. The composer stays usable.
  const signal = '<span class="qi-signal" aria-hidden="true">' + '<i></i>'.repeat(5) + '</span>';
  const pending = root.querySelectorAll('.qi-overview, .qi-coverage, .qiref-examples');
  pending.forEach(el => el.inert = true);
  // choices() replaces the placeholders in place once the first request settles.
  get('.qiref-projs').innerHTML = '<i></i>'.repeat(12);
  get('.qiref-categories').innerHTML = '<i><span></span></i>'.repeat(5);
  get('.qiref-terms').innerHTML = '<i></i>'.repeat(6);
  get('.qiref-conditions').innerHTML =
    '<span class="qi-boot-wait" role="status">' + signal + '正在读取报价知识库</span>';
  const icon = (name) =>
    '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><use href="/static/assets/chat-icons.svg#' +
    name +
    '"/></svg>';
  root.querySelectorAll('i[data-lucide]').forEach((i) => (i.outerHTML = icon(i.dataset.lucide)));
  let busy = false,
    current = null,
    controller = null,
    masked = null,
    selected = -1;
  let meta = {},
    scope = {},
    history = [];
  const ease = 'cubic-bezier(.16,1,.3,1)';
  // Cancel only our entrance effect, leaving the element's hover and focus transitions intact.
  const effects = new WeakMap();
  function play(node, frames, duration, delay = 0) {
    if (!node?.animate || !motion() || document.hidden) return;
    effects.get(node)?.cancel();
    const animation = node.animate(frames, { duration, delay, easing: ease, fill: 'backwards' });
    effects.set(node, animation);
    return animation;
  }
  function reveal(node, x = 0, y = 6, duration = 220, delay = 0) {
    const hinge = x ? `rotateY(${-13 * Math.sign(x)}deg)` : `rotateX(${-22 * Math.sign(y)}deg)`;
    return play(node, [
      { opacity: .3, transform: `perspective(960px) translate3d(${x}px,${y}px,-23px) ${hinge}` },
      { opacity: 1, transform: 'none' },
    ], duration, delay);
  }
  reducedMotion.addEventListener('change', () => {
    if (!motion() && root.getAnimations) root.getAnimations({ subtree: true }).forEach(a => {
      if (effects.get(a.effect?.target) === a) a.cancel();
    });
  });
  const canvas = get('.qi-art canvas');
  const c = canvas.getContext('2d');
  let ribbon = 0, elapsed = 0, lastFrame = 0, pulseStart = -Infinity, inView = false;

  function waves(phase = 0) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    const ratio = Math.min(2, devicePixelRatio || 1);
    const width = Math.round(w * ratio), height = Math.round(h * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    c.setTransform(ratio, 0, 0, ratio, 0, 0);
    c.clearRect(0, 0, w, h);
    const drift = elapsed * Math.PI * 2 / 18000;
    const swell = elapsed * Math.PI * 2 / 24000;

    const isLight = document.documentElement.dataset.theme === 'light';
    const g = c.createLinearGradient(0, 0, w, 0);
    const stops = isLight
      ? [
          [0, '#4f6bff00'],
          [0.19, '#3b6cff'],
          [0.37, '#6366f1'],
          [0.54, '#0ea5e9'],
          [0.73, '#7c5cff'],
          [1, '#4f46e500'],
        ]
      : [
          [0, '#627aff00'],
          [0.19, '#748eff'],
          [0.36, '#b1b8ff'],
          [0.54, '#ded2ff'],
          [0.73, '#b99bff'],
          [1, '#6e71fe00'],
        ];
    for (const [stop, color] of stops) g.addColorStop(stop, color);
    c.strokeStyle = g;
    c.lineWidth = isLight ? 1.0 : 0.85;
    c.globalCompositeOperation = isLight ? 'source-over' : 'lighter';
    // The two leading edges converge on the mark. Compute their envelope once per sample
    // rather than evaluating a Gaussian for each point on every strand.
    const front = phase * .68 - .07;
    const strength = Math.sin(Math.PI * phase);
    const samples = [];
    for (let x = 0; x <= w + 2; x += 3) {
      const u = x / w - .5;
      const sweep = phase ? Math.exp(-((Math.abs(u) - .5 + front) ** 2) * 95) * strength : 0;
      samples.push({ x, u, sweep, envelope: Math.cos(u * 3.1) });
    }
    for (let j = 0; j < 42; j++) {
      const a = j / 41;
      c.beginPath();
      for (const { x, u, sweep, envelope } of samples) {
        const y =
          .5 + (.23 + .035 * sweep) * Math.sin(u * 11 + .68 + a * 3.3 - drift + sweep * .85) * envelope +
          .135 * Math.cos(u * 18 - 1.4 + a * 1.94 - swell + sweep * 1.1) +
          0.09 * Math.sin(u * 6 + 5.9 * a + swell);
        c.lineTo(x, h * y);
      }
      c.globalAlpha = (isLight ? 0.065 : 0.095) + (isLight ? 0.15 : 0.18) * Math.pow(Math.abs(a * 2 - 1), 3);
      c.stroke();
      if (phase && (j === 4 || j === 34)) {
        for (const x of [front * w, (1 - front) * w]) {
          const glint = c.createLinearGradient(x - .13 * w, 0, x + .13 * w, 0);
          glint.addColorStop(0, 'transparent');
          glint.addColorStop(.5, isLight ? '#324ada' : '#c6faff');
          glint.addColorStop(1, 'transparent');
          c.save();
          c.strokeStyle = glint;
          c.lineWidth = 1.6;
          c.globalAlpha = strength * .9;
          c.stroke();
          c.restore();
        }
      }
    }
  }
  // The interaction pulse rides on the idle wave without resetting its phase.
  function draw(now) {
    const age = now - pulseStart;
    const pulse = age >= 0 && age < 740;
    if (!lastFrame || now - lastFrame >= (pulse ? 15 : 32)) {
      if (lastFrame) elapsed += Math.min(now - lastFrame, 80);
      lastFrame = now;
      waves(pulse ? age / 740 : 0);
    }
    ribbon = requestAnimationFrame(draw);
  }

  function syncRibbon() {
    cancelAnimationFrame(ribbon);
    lastFrame = 0;
    if (!ambient()) pulseStart = -Infinity;
    if (!c || !inView || document.hidden || !canvas.clientWidth || !canvas.clientHeight) return;
    if (ambient()) ribbon = requestAnimationFrame(draw);
    else waves();
  }
  if (window.ResizeObserver) new ResizeObserver(syncRibbon).observe(canvas);
  else window.addEventListener('resize', syncRibbon);
  window.addEventListener('qi-theme-change', syncRibbon);

  function flow() {
    if (!motion() || busy || current) return;
    if (ambient()) pulseStart = performance.now();
    play(get('.qi-gem'), [
      { transform: 'none' },
      { transform: 'perspective(360px) translateZ(-14px) rotateY(-30deg) rotateX(12deg)', offset: .26 },
      { transform: 'perspective(360px) translateZ(20px) rotateY(12deg) rotateX(-6deg)', offset: .62 },
      { transform: 'none' },
    ], 730, 110);
  }
  input.addEventListener('focus', flow);

  // Reflect light across the input without tilting its caret. Only the
  // example cards follow the pointer in depth.
  const finePointer = matchMedia('(hover: hover) and (pointer: fine)');
  let lightFrame = 0;
  get('.qi-panel').addEventListener('pointermove', e => {
    if (!finePointer.matches || !motion() || e.pointerType === 'touch' || lightFrame) return;
    assistant?.lookAt(e.clientX, e.clientY);
    const face = e.target.closest('.qiref-examples button, .qi-input');
    if (!face) return;
    lightFrame = requestAnimationFrame(() => {
      lightFrame = 0;
      const box = face.getBoundingClientRect();
      if (!box.width || !box.height) return;
      face.style.setProperty('--shine-x', Math.round(e.clientX - box.left) + 'px');
      face.style.setProperty('--shine-y', Math.round(e.clientY - box.top) + 'px');
      if (face.tagName === 'BUTTON') {
        face.style.setProperty('--pitch', (0.5 - (e.clientY - box.top) / box.height) * 10 + 'deg');
        face.style.setProperty('--yaw', ((e.clientX - box.left) / box.width - 0.5) * 12 + 'deg');
      }
    });
  }, { passive: true });

  const bot = get('.qi-bot');
  const bubble = get('.qi-bubble');
  const assistant = window.createQuoteAssistant?.(bot);
  const tips = [
    '输入物料号，查询报价',
    '可按供应商对比报价',
    '试试问「七轴最近成交价」',
    '选择项目，缩小查询范围',
    '点击查看提问指南',
  ];
  let tipTimer, botVisible = false;
  function say(lines) {
    const choices = lines.filter((tip) => tip !== bubble.textContent);
    bubble.textContent = choices[Math.floor(Math.random() * choices.length)];
    bubble.hidden = false;
  }
  function showTip() {
    say(tips);
    tipTimer = setTimeout(() => {
      bubble.hidden = true;
      tipTimer = setTimeout(showTip, 8000 + Math.random() * 8000);
    }, 6000);
  }
  function syncAssistant() {
    assistant?.update({
      running: !bot.hasAttribute('data-still'),
      greeting: bubble.classList.contains('qi-greeting'),
      typing: input.matches(':focus'),
      busy,
    });
  }
  function syncTips() {
    clearTimeout(tipTimer);
    bot.toggleAttribute('data-still', !botVisible || !ambient());
    const greeting = botVisible && !document.hidden && bot.matches(':hover, :focus-visible');
    bubble.classList.toggle('qi-greeting', greeting);
    syncAssistant();
    if (greeting) {
      bubble.textContent = '点击查看提问指南';
      bubble.hidden = false;
      return;
    }
    bubble.hidden = true;
    if (botVisible && ambient() && !current && !input.value &&
        !input.matches(':focus') && !app.classList.contains('qi-boot')) {
      tipTimer = setTimeout(showTip, 900);
    }
  }
  // Keep the still in place while the transparent welding loop loads. Only
  // request the larger asset once the overview is visible and motion is on.
  const arm = get('.qi-arm');
  const [armStill, armLoop] = arm.children;
  let armVisible = false;
  function syncArm() {
    const active = armVisible && ambient();
    if (active && !armLoop.src) armLoop.src = armLoop.dataset.src;
    armLoop.hidden = !active || !armLoop.complete || !armLoop.naturalWidth;
    armStill.hidden = !armLoop.hidden;
  }
  armLoop.addEventListener('load', syncArm);
  function syncAmbient() {
    syncArm();
    syncRibbon();
    syncTips();
  }
  if (window.IntersectionObserver) {
    const visibility = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (entry.target === bot) {
          botVisible = entry.isIntersecting;
          syncTips();
        } else if (entry.target === arm) {
          armVisible = entry.isIntersecting;
          syncArm();
        } else {
          inView = entry.isIntersecting;
          canvas.parentElement.toggleAttribute('data-offscreen', !inView);
          syncRibbon();
        }
      }
    });
    visibility.observe(canvas);
    visibility.observe(bot);
    visibility.observe(arm);
  } else {
    inView = botVisible = armVisible = true;
    syncAmbient();
  }
  new MutationObserver(syncAmbient).observe(document.documentElement, {
    attributeFilter: ['data-ambient'],
  });
  reducedMotion.addEventListener('change', syncAmbient);
  document.addEventListener('visibilitychange', syncAmbient);
  bot.addEventListener('mouseenter', syncTips);
  bot.addEventListener('mouseleave', syncTips);
  bot.addEventListener('focus', syncTips);
  bot.addEventListener('blur', syncTips);
  input.addEventListener('focus', syncTips);
  input.addEventListener('blur', syncTips);

  const names = {
    '7-Axis': '七轴',
    Sealing: '涂胶',
    'Roller bed': '滚床',
    Robot: '机器人',
    Tooling: '工具刀具',
    Cable: '线缆',
    Laser: '激光',
    Hoist: '吊具',
    'Welding Gun': '焊枪',
    'Tool Changer': '换枪盘',
  };
  const label = (c) => meta.category_labels?.[c] ?? (Object.hasOwn(names, c) ? names[c] : c?.match(/^.+?\s+([一-龥].*)$/)?.[1] || c);
  const english = (c) => (c.endsWith(' ' + label(c)) ? c.slice(0, -label(c).length).trim() : c);
  const place = (s) => [s.project, label(s.category)].filter(Boolean).join(' ');
  const priceFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 6 });
  const displayPrice = (value) => value == null ? '—' : priceFormat.format(value);
  const money = (n) => (n == null ? '—' : Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 6 }));
  const button = (attr, txt) => '<button ' + attr + '>' + txt + '</button>';
  const projects = () => [...new Set((meta.projects || []).filter((p) => p && p !== '_root'))];
  const pick = (key, value, text) =>
    button(
      'data-key="' +
        key +
        '" data-value="' +
        esc(value) +
        '" aria-pressed="' +
        (scope[key] === value) +
        '"',
      text,
    );
  const actions = ['各家报价对比？', '最低成交价是多少？', '价格区间是多少？'];
  let examples = [], examplePool = [], offset = 0;
  const categoryList = () => {
    if (!scope.project) return meta.category_stats || [];
    const counts = meta.project_category_counts?.[scope.project];
    return (meta.project_categories?.[scope.project] || []).map((name) => ({ name, count: counts?.[name] }));
  };
  const categoryText = (name) => esc(label(name)) +
    (label(name) !== name ? '<small>' + esc(english(name)) + '</small>' : '');

  // Coverage counts are raw rows in the chosen scope, before a question is evaluated.
  const coverageButton = get('.qi-coverage');
  const updateSkyline = QuoteCharts.skyline(get('.qi-category-plot'), get('.qiref-categories'));
  let coverage, coverageRequest;
  // Present only the new, verified value. Animate changed places from the units
  // column outward, keeping the accessible text and clipboard free of old digits.
  function presentCount(el, before, value) {
    const text = money(value);
    el.textContent = text;
    if (!motion() || document.hidden || value == null || value === before) return;
    const old = money(before);
    let lastDigit, lastAnimation;
    const digits = Array.from(text, (ch, index) => {
      const place = text.length - index;
      if (ch === ',' || ch === old.at(-place)) return ch;
      const digit = document.createElement('span');
      digit.className = 'qi-digit';
      digit.textContent = ch;
      const angle = before > value ? 52 : -52;
      const animation = play(digit, [
        { opacity: .18, transform: `perspective(140px) translateZ(-9px) rotateX(${angle}deg)` },
        { opacity: 1, transform: 'none' },
      ], 310, Math.min(110, (place - 1) * 22));
      if (!lastDigit) {
        lastDigit = digit;
        lastAnimation = animation;
      }
      return digit;
    });
    if (!lastAnimation) return;
    el.replaceChildren(...digits);
    // Restore a single text run for selection and screen readers. A later
    // response might already have replaced this set of digits.
    lastAnimation.onfinish = lastAnimation.oncancel = () => {
      if (lastDigit.parentNode === el) el.textContent = text;
    };
  }
  // Grow from the previous share. Shrink using the actual dimension so a
  // one-pixel minimum or a rounded corner is never magnified beyond the track.
  function growBar(bar, previous, vertical, index) {
    const axis = vertical ? 'height' : 'width';
    const next = parseFloat(bar.style[axis]);
    const from = parseFloat(previous) || 0;
    if (from === next) return;
    const frames = from > next
      ? [{ [axis]: previous }, { [axis]: bar.style[axis] }]
      : [{ transform: `scale${vertical ? 'Y' : 'X'}(${from / next})` }, { transform: 'none' }];
    play(bar, frames, 420, index * 22);
  }
  function drawCoverage(data) {
    coverageButton.querySelectorAll('[data-count]').forEach((el) => {
      const key = el.dataset.count;
      presentCount(el, coverage?.[key], data?.[key]);
    });
    const chart = get('.qi-mini');
    const heights = new Map([...chart.children].map(column => [column.dataset.year, column.firstElementChild?.style.height]));
    const years = data?.years || [];
    chart.replaceChildren();
    chart.removeAttribute('title');
    if (!years.length) return;
    const last = years.at(-1).year;
    const recent = years.filter((row) => row.year > last - 9);
    if (years.length === 1) {
      get('.qi-yearly span').textContent = '已知年份';
      chart.textContent = last;
      return;
    }
    const peak = Math.max(1, ...recent.map((row) => row.quote + row.sap));
    chart.title = (recent.length > 1 ? recent[0].year + '–' : '') + last + ' 年记录数';
    for (let year = recent[0].year; year <= last; year++) {
      const row = recent.find((r) => r.year === year);
      // Keep a full-height hover target even for a year with just one record.
      const column = document.createElement('span');
      chart.append(column);
      if (row) {
        const total = row.quote + row.sap;
        column.dataset.year = year;
        column.title = '';
        column.dataset.summary = year + ' 年　报价 ' + money(row.quote) + ' · SAP ' + money(row.sap);
        const bar = document.createElement('i');
        column.append(bar);
        bar.style.setProperty('--share', 100 * row.quote / (total || 1) + '%');
        bar.style.height = 100 * total / peak + '%';
        growBar(bar, heights.get(String(year)), true, year - recent[0].year);
      }
    }
  }
  async function updateCoverage() {
    coverageRequest?.abort();
    const request = new AbortController();
    coverageRequest = request;
    const params = new URLSearchParams();
    if (scope.project) params.set('project', scope.project);
    if (scope.category) params.set('category', scope.category);
    coverageButton.setAttribute('aria-busy', 'true');
    coverageButton.disabled = true;
    coverageButton.removeAttribute('title');
    const heading = get('.qi-yearly span');
    heading.textContent = '正在统计';
    const overview = params.size ? null : { ...meta.counts, suppliers: meta.suppliers?.length };
    // Preserve the previous bars as the transition origin while the control is
    // disabled. Suppress stale values and never apply an out-of-order response.
    try {
      const data = await api('/api/coverage?' + params, { signal: request.signal });
      if (request.signal.aborted) return;
      heading.textContent = '年度分布';
      drawCoverage(data);
      coverage = data;
      coverageButton.title = (place(scope) || '全库') + ' · 查看年度记录分布';
      if (!data.years.length) heading.textContent = '查看详情';
    } catch {
      if (request.signal.aborted) return;
      drawCoverage(overview);
      coverage = null;
      heading.textContent = '重新加载';
      coverageButton.title = '统计暂不可用，点击重试';
    }
    coverageButton.disabled = false;
    coverageButton.removeAttribute('aria-busy');
  }
  function showCoverage(year) {
    if (!coverage) return updateCoverage();
    const { quote, sap, suppliers, years } = coverage;
    const missing = {
      year: '日期不详',
      quote: quote - years.reduce((sum, row) => sum + row.quote, 0),
      sap: sap - years.reduce((sum, row) => sum + row.sap, 0),
    };
    const rows = [...years].reverse();
    if (missing.quote || missing.sap) rows.push(missing);
    const peak = Math.max(1, ...rows.map((row) => row.quote + row.sap));
    const breakdown = rows.map((row, i) =>
      '<tr' + (String(row.year) === year ? ' class="qi-focus-year"' : '') + '><th scope="row">' +
      esc(row.year) + '</th><td>' + money(row.quote) + '</td><td>' + money(row.sap) +
      '</td><td><span class="qi-split" style="--delay:' + Math.min(i * 30, 180) + 'ms"><i style="width:' + (100 * row.quote / peak) +
      '%"></i><i style="width:' + (100 * row.sap / peak) + '%"></i></span></td></tr>',
    ).join('');
    modal('年度记录分布',
      '<p>' + esc(place(scope) || '全部项目与品类') + ' · 供应商 ' + money(suppliers) + ' 家</p>' +
      (years.length ? '<div class="year-plot"></div>' : '') +
      (rows.length ?
        '<table class="qi-years"><thead><tr><th>年份</th><th>报价明细</th><th>SAP 订单行</th><th>记录量</th></tr></thead>' +
        '<tbody>' + breakdown + '</tbody><tfoot><tr><th>合计</th><td>' + money(quote) + '</td><td>' + money(sap) +
        '</td><td></td></tr></tfoot></table>' : '<p>此范围内暂无记录。</p>') +
      '<p class="qi-note">按报价日期和采购订单日期统计原始行数，含未参与比价的记录。供应商按非空名称去重。</p>');
    if (years.length) QuoteCharts.years(get('.qi-dialog .year-plot'), coverage, year);
  }
  function choices(changedKey) {
    if (current) {
      input.placeholder = '输入新问题，或用上方选项继续追问';
      return;
    }
    if (app.classList.contains('qi-boot')) return;
    if (changedKey !== 'category') {
      const all = projects();
      if (scope.project && !all.includes(scope.project)) delete scope.project;
      const top = all.slice(0, 12);
      if (scope.project && !top.includes(scope.project)) top.splice(11, 1, scope.project);
      get('.qiref-projs').innerHTML = top.map((p) => pick('project', p, esc(p))).join('') || '暂无项目';
      const more = get('[data-act="more"]');
      more.disabled = !all.length;
      more.querySelector('.qi-narrow').textContent = scope.project || (all.length ? '选择项目' : '暂无项目');
    }
    const cats = categoryList();
    const catalog = cats.map((c) => c.name);
    if (scope.category && !catalog.includes(scope.category)) delete scope.category;
    const terms = Object.keys(names)
      .map((k) => catalog.find((c) => c && english(c) === k))
      .filter(Boolean);
    if (changedKey === 'category') {
      get('.qi-overview').querySelectorAll('[data-key="category"]').forEach((el) => {
        el.setAttribute('aria-pressed', String(el.dataset.value === scope.category));
      });
    } else {
      get('[data-act="categories"]').disabled = !cats.length;
      get('.qi-cats .qi-between > span').textContent = scope.project ? '当前项目记录数' : '全库记录数';
      const list = get('.qiref-categories');
      const prior = new Map([...list.querySelectorAll('button')].map((el, index) => [
        el.dataset.value, { index, width: el.querySelector('.qi-track span').style.width,
          count: Number(el.querySelector('strong').textContent.replaceAll(',', '')) },
      ]));
      // Match the scale to the ranked entries shown. The catch-all category
      // can be much larger and is deliberately sorted to the end by the API.
      const ranked = cats.slice(0, 8);
      const peak = Math.max(1, ...ranked.map(c => c.count || 0));
      list.innerHTML =
        ranked
          .map(({ name, count }) =>
            pick(
              'category',
              name,
              '<span>' +
                categoryText(name) +
                '</span><span class="qi-track"><span style="width:' +
                (100 * (count || 0)) / peak +
                '%"></span></span><strong>' +
                money(count) +
                '</strong>',
            ),
          )
          .join('') || (scope.project ? '该项目暂无可展示的品类' : '暂无品类统计');
      [...list.children].forEach((el, index) => {
        const old = prior.get(el.dataset.value);
        const fill = el.querySelector('.qi-track span');
        growBar(fill, old?.width, false, index);
        if (old?.index !== index) reveal(el.firstElementChild, old ? 0 : -5,
          old ? 6 * Math.sign(old.index - index) : 0, 240, index * 12);
        presentCount(el.querySelector('strong'), old?.count, cats[index].count);
      });
      get('.qi-terms').hidden = !terms.length;
      get('.qiref-terms').innerHTML = terms
        .map((c) =>
          pick('category', c, esc(label(c)) + icon('arrow-right') + '<small>' + esc(english(c)) + '</small>'),
        )
        .join('');
    }
    updateSkyline(changedKey === 'category' ? null : cats.slice(0, 8), scope.category);
    get('.qi-cats .qi-narrow').textContent = label(scope.category) || (cats.length ? '选择品类' : '暂无品类');
    get('[data-act="recent"]').hidden = !history.length;
    get('.qiref-conditions').innerHTML =
      Object.entries(scope)
        .map(([k, v]) => pick(k, v, esc(k === 'category' ? label(v) : v) + icon('x')))
        .join('') || '<span>Enter 发送 · Shift + Enter 换行</span>';
    updateCoverage();
    const defaults = scope.project ? [] : [terms[0], terms.find((t) => english(t) === 'Robot')];
    const regular = catalog.filter(c => !['其他', 'Commercial 商务费用'].includes(c));
    examplePool = [...new Set([...defaults, ...(regular.length ? regular : catalog)].filter(Boolean))];
    offset = 0;
    get('[data-act="rotate"]').hidden = !!scope.category || examplePool.length <= 3;
    showExamples();
  }
  function showExamples() {
    examples = actions.map((a, i) => {
      const category = scope.category || (examplePool.length ? examplePool[(offset + i) % examplePool.length] : null);
      const filters = { ...scope };
      if (category) filters.category = category;
      if (i === 1) filters.status = '成交价';
      const prefix = place(filters) || '历史采购';
      return { filters, q: prefix + ' ' + a, prefix: label(category) || prefix, action: a };
    });
    const box = get('.qiref-examples');
    // 复用骨架按钮，只换文字：行高恒定，输入框不会被顶动
    [...box.children].forEach((el, i) => {
      if (el.title && el.title !== examples[i].q) reveal(el.querySelector('.qi-q'), 0, 5, 310, i * 36);
      el.querySelector('.qi-scope').textContent = examples[i].prefix;
      el.querySelector('.qi-act').textContent = examples[i].action;
      el.title = examples[i].q;
      el.setAttribute('aria-label', examples[i].q);
    });
    input.placeholder = place(scope)
      ? '想了解 ' + place(scope) + ' 的哪些价格信息？'
      : '例如，' + examples[0].q;
  }
  function draft(text) {
    input.value = text;
    input.style.height = 'auto';
    if (text) input.style.height = Math.min(120, input.scrollHeight) + 'px';
  }
  function close() {
    dialog.close();
    get('.qi-overview [aria-expanded="true"]')?.setAttribute('aria-expanded', 'false');
  }
  function modal(title, html) {
    get('.qiref-caption').textContent = title;
    get('.qiref-extra').innerHTML = html;
    get('.qiref-extra').scrollTop = 0;
    dialog.showModal();
    (get('.qiref-extra input') || get('[data-act="close"]')).focus({ preventScroll: true });
  }
  function home(clear = false) {
    current = null;
    selected = -1;
    if (clear) {
      scope = {};
      draft('');
    } else delete scope.status;
    response.replaceChildren();
    app.classList.remove('qi-ready');
    syncTips();
    choices();
    flow();
  }
  function controls() {
    input.disabled = busy;
    const send = get('.qi-send');
    send.innerHTML = icon(busy ? 'square' : 'arrow-up');
    send.setAttribute('aria-label', busy ? '停止生成' : '发送问题');
    app.classList.toggle('qi-generating', busy);
    syncAssistant();
    root.querySelectorAll('.qi-rail button,.qi-last').forEach((b) => (b.disabled = busy));
  }
  function show(t) {
    current = t;
    selected = -1;
    scope = { ...t.filters };
    app.classList.add('qi-ready');
    syncTips();
    const prior = history[history.indexOf(t) - 1];
    response.innerHTML =
      '<div class="qi-flow"><div class="qi-rush"><span></span></div><div class="qi-title">' +
      (prior
        ? button(
            'class="qi-last" data-turn="' + history.indexOf(prior) + '"',
            icon('undo-2') + '<span>上一轮 · ' + esc(prior.display) + '</span>',
          )
        : '') +
      '<div class="qi-question-text">' +
      esc(t.display) +
      '</div></div><div class="qi-agent"><span class="qi-agent-logo">' + signal +
      '<span class="mark" aria-hidden="true"></span></span><b>QuoteIntel</b><div class="qi-step" role="status"></div></div></div>' +
      '<div class="qi-layout"><section class="qi-result"><details class="qi-selection" hidden></details><div class="qi-copy"></div><div class="qi-note"></div><div class="qi-options"></div></section></div>';
    controls();
    choices();
    paint(t);
    if (root.getBoundingClientRect().top < 0) root.scrollIntoView({ block: 'start' });
  }
  // Keep the existing table, focus and scroll position as tokens arrive.
  function reconcile(node, next) {
    if (node.isEqualNode(next)) return;
    while (node.childNodes.length > next.childNodes.length) node.lastChild.remove();
    Array.from(next.childNodes).forEach((child, i) => {
      const old = node.childNodes[i];
      if (!old || child.nodeName !== old.nodeName) {
        if (old) old.replaceWith(child);
        else node.append(child);
        // A response can arrive as a complete table or as successive rows.
        // Only animate newly inserted rows. Do not replay during token updates.
        if (child.nodeName === 'TR' || child.nodeName === 'BUTTON') reveal(child, 0, 4, 230);
        else if (child.nodeType === 1)
          [...child.querySelectorAll('tbody tr')].slice(0, 8).forEach((tr, j) => reveal(tr, 0, 5, 240, 24 * j));
      } else if (child.nodeType === 3) old.data = child.data;
      else if (!old.isEqualNode(child)) {
        for (const attr of [...old.attributes])
          if (!child.hasAttribute(attr.name)) old.removeAttribute(attr.name);
        for (const attr of child.attributes)
          if (old.getAttribute(attr.name) !== attr.value) old.setAttribute(attr.name, attr.value);
        reconcile(old, child);
      }
    });
  }
  function sourceButton(i, text, cls = '') {
    return button('class="' + cls + '" data-src="' + i + '" title="核对来源 ' + (i + 1) + '"', esc(text));
  }
  function mark(el) {
    el.querySelectorAll('[data-src]').forEach((b) => {
      const active = Number(b.dataset.src) === selected;
      b.setAttribute('aria-pressed', active);
      if (b.closest('.col-src')) b.closest('tr')?.classList.toggle('picked', active);
    });
  }
  // Trace a citation across prose, price and source without opening the document.
  // Different records can contain the same amount, so only use the citation index.
  function traceSource(target) {
    const id = target?.closest?.('[data-src]')?.dataset.src;
    response.querySelectorAll('[data-linked]').forEach(el => el.removeAttribute('data-linked'));
    if (id == null) return;
    response.querySelectorAll('[data-src]').forEach(el => {
      if (el.dataset.src === id) el.setAttribute('data-linked', '');
    });
  }
  response.addEventListener('pointerover', e => {
    if (e.pointerType !== 'touch' && e.target.closest('[data-src]')) traceSource(e.target);
  });
  response.addEventListener('pointerout', e => {
    if (e.target.closest('[data-src]')) traceSource(response.querySelector(':focus-visible'));
  });
  response.addEventListener('focusin', e => traceSource(e.target));
  response.addEventListener('focusout', () => traceSource(null));
  function linkPrices(el, cites, scanBody = true) {
    el.querySelectorAll('.cite-inline').forEach((span) => {
      const i = citeIndexOf(esc(span.textContent), cites);
      if (i >= 0) span.outerHTML = sourceButton(i, '[' + (i + 1) + ']', 'cite-ref');
    });
    el.querySelectorAll('tbody tr').forEach((row) => {
      const ref = row.querySelector('.col-src [data-src]'),
        cell = row.querySelector('.col-price');
      if (!cell) return;
      // Match the original amount before formatting so nearby prices keep distinct sources.
      const v = cell.textContent.trim();
      const match = v.match(/^-?[\d,]+(?:\.\d+)?/);
      const amount = match && Number(match[0].replaceAll(',', ''));
      if (match && Number.isFinite(amount) && match[0].includes('.') && !v.includes('万元'))
        cell.textContent = displayPrice(amount) + v.slice(match[0].length);
      if (!ref) return;
      const i = +ref.dataset.src,
        c = cites[i];
      ref.textContent =
        [c.source_path?.match(/\.(\w+)$/)?.[1].toUpperCase(), c.source_location?.replace(/^PO .* 行/, '行')]
          .filter(Boolean)
          .join(' · ') || '来源 ' + (i + 1);
      if (
        match &&
        c.unit_price != null &&
        !v.includes('万元') &&
        (amount === Number(c.unit_price) || amount === Number(Number(c.unit_price).toFixed(2))) &&
        (!c.currency || v.toUpperCase().includes(c.currency.toUpperCase()))
      )
        cell.innerHTML = sourceButton(i, displayPrice(c.unit_price), 'price') +
          '<span class="qi-rate-unit">' + esc(v.slice(match[0].length)) + '</span>';
    });
    if (!scanBody) {
      mark(el);
      return;
    }
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode())
      if (!walker.currentNode.parentElement.closest('button,table,code,.cite-inline,.qi-meta'))
        nodes.push(walker.currentNode);
    for (const n of nodes) {
      const parts = n.data.split(/((?:\d[\d,]*)(?:\.\d+)?(?=\s*(?:元|CNY|USD|EUR|RMB|JPY)\b|\s*元))/i);
      if (parts.length < 2) continue;
      const fragment = document.createDocumentFragment();
      parts.forEach((part, j) => {
        const amount = Number(part.replaceAll(',', ''));
        const currency = parts[j + 1]
          ?.trim()
          .match(/^(元|CNY|USD|EUR|RMB|JPY)/i)?.[1]
          .toUpperCase();
        const matches = cites.filter(
          (c) =>
            c.unit_price != null &&
            (Number(c.unit_price) === amount || Number(Number(c.unit_price).toFixed(2)) === amount) &&
            (!c.currency ||
              c.currency.toUpperCase() === currency ||
              (['元', 'RMB', 'CNY'].includes(currency) && ['CNY', 'RMB'].includes(c.currency))),
        );
        if (j % 2 && matches.length === 1) {
          const b = document.createElement('button');
          b.dataset.src = cites.indexOf(matches[0]);
          b.className = 'price';
          b.textContent = displayPrice(matches[0].unit_price);
          fragment.append(b);
        } else fragment.append(j % 2 && matches.length ? displayPrice(amount) : part);
      });
      n.replaceWith(fragment);
    }
    mark(el);
  }
  function showSelection(data) {
    const el = get('.qi-selection'), s = data?.selection;
    if (!s || !el.hidden) return;
    const pieces = ['筛选与排序', s.target === '不限' ? '不限采购类型' : s.target];
    if (s.excluded) pieces.push('排除 ' + money(s.excluded) + ' 条');
    if (s.bundled) pieces.push('整包 ' + money(s.bundled) + ' 条');
    if (s.uncertain) pieces.push('待确认 ' + money(s.uncertain) + ' 条');
    if (s.review === '复核失败') pieces.push(s.review);
    const row = (key, value) => '<div><b>' + esc(key) + '</b><span>' + esc(value) + '</span></div>';
    if (data.overview) {
      el.innerHTML = '<summary>检索范围与比价规则</summary>' +
        row('范围', s.criteria) + row('排序', s.order) +
        row('明细', '保留全部 ' + money(data.matched_count) + ' 条来源记录，每页最多 ' + data.overview.page_size + ' 条。') +
        row('统计', data.overview.action === '检索原始记录' ? '仅列候选记录，不参与价格推荐。' :
          ['价格明细', '最新记录'].includes(data.overview.action) ? '保留查询范围内的全部原始记录，分别统计各价格类型。' :
          '先对全部明细分组再分页。不同价格类型分别统计，单条成交仅代表该笔记录。');
      el.hidden = false;
      return;
    }
    const reasons = Object.entries(s.reasons).map(([k, n]) => k + ' ' + money(n) + ' 条');
    const extra = (key, title) => s[key] ? row(title, '不参与本次比价 · ' +
      s.examples[key].join('、') + (s[key] > s.examples[key].length ? ' 等' : '')) : '';
    el.innerHTML = '<summary>' + esc(pieces.join(' · ')) + '</summary>' +
      row('检索条件', s.criteria) +
      row(s.route, '原始命中 ' + money(data.matched_count) + ' 条 → 规则筛后 ' + money(s.eligible) +
        ' 条 → 去重后 ' + money(s.candidates + s.omitted) + ' 条 → 候选 ' + s.candidates + ' 条（最多 ' + s.candidate_limit + ' 条）') +
      row('排序顺序', s.order) +
      row('对象复核', s.review + ' · 保留 ' + s.kept + ' 条 → 回答引用 ' + s.shown + ' 条（最多 ' + s.answer_limit + ' 条）') +
      (reasons.length ? row('排除原因', reasons.join('、')) : '') +
      extra('bundled', '整包示例') + extra('uncertain', '待确认示例') +
      row('价格统计', (data.sample_only ? '仅保留的候选样本' : '规则筛后的全部记录') +
        '，按币种区分，剔除汇总、无效单价和预估价。报价与成交价仅在展示样本内按相同规格、单位和税别比较。');
    el.hidden = false;
  }
  // Narrow layouts reuse the same cells, links and values with field labels.
  function formatRecords(content, overview) {
    const lead = content.querySelector('p:first-child');
    if (overview && lead?.firstElementChild?.matches('strong')) lead.className = 'qi-answer-summary';
    for (const table of content.querySelectorAll('.md-table')) {
      if (!overview && !table.querySelector('th.col-src')) continue;
      const headings = [...table.tHead.rows[0].cells].map(cell => cell.textContent);
      table.classList.add('qi-record-table');
      for (const row of table.tBodies[0].rows) {
        for (const cell of row.cells) {
          cell.dataset.field = headings[cell.cellIndex];
          const body = document.createElement('div');
          body.append(...cell.childNodes);
          cell.append(body);
        }
      }
    }
  }
  function paint(t) {
    if (current !== t) return;
    const data = t.meta,
      cites = data?.citations || [];
    if (data?.kind === 'supplier_contacts' && !t.error) {
      if (busy) return;
      return renderDirectory(t, get, ask, value => {
        draft(value);
        input.focus();
        if (value === '历史报价') input.setSelectionRange(0, 0);
      });
    }
    showSelection(data);
    const state =
      t.error || (busy ? (t.text ? '正在回答' : data ? '正在整理答案' : '正在检索') : '回答完成');
    const status = [
      place(t.filters),
      state,
      data ? '检索命中 ' + money(data.matched_count) + ' 条' : '',
      data?.sample_only ? '仅统计已核对样本' : '',
      data?.masked ? '本轮已脱敏' : '',
    ]
      .filter(Boolean)
      .join(' · ');
    if (get('.qi-step').textContent !== status) get('.qi-step').textContent = status;
    let raw = t.text;
    if (busy) {
      const start = raw.lastIndexOf('\n') + 1;
      if (raw.slice(start).includes('|')) raw = raw.slice(0, start);
      raw = raw.replace(/\n?\|[^\n]+\|\s*$/, (line) => (/\|\s*:?-{2,}/.test(raw) ? line : ''));
    }
    const note = data?.overview ? '点击单价或来源可核对记录。' : '建议价为参考，需人工确认。';
    const next = document.createElement('div');
    next.innerHTML = renderAnswer(raw.trimEnd().replace(/建议价为参考，需人工确认。$/, ''), cites);
    linkPrices(next, cites, !busy);
    if (data && !busy) formatRecords(next, data.overview);
    const copy = get('.qi-copy');
    reconcile(copy, next);
    copy.classList.toggle('qi-writing', busy && !!raw);
    if (!busy && data) {
      const n = copy.querySelectorAll('tbody tr').length;
      if (n) get('.qi-step').textContent += ' · 表中 ' + n + ' 条';
    }
    if (busy) return;
    const empty = data && !cites.length;
    const tip = get('.qi-note');
    tip.textContent = t.error
      ? '已保留问题，可编辑后重新发送。'
      : empty
        ? data.matched_count
          ? '找到记录，暂无可展示的相关明细。'
          : '可移除项目或品类条件后重试。'
        : note;
    if (!t.error && !empty && !copy.querySelector('table') && data?.matched_count === 1)
      tip.textContent = '';
    const opts = get('.qi-options');
    const refs = cites
      .map((c, i) =>
        copy.querySelector('[data-src="' + i + '"]') ? '' : sourceButton(i, '来源 ' + (i + 1)),
      )
      .join('');
    const overview = data?.overview;
    let pager = '';
    if (overview?.pages > 1) {
      const {page, pages} = overview;
      const nav = (i, title) => button('data-page="' + i + '"', title);
      pager = (page > 0 ? nav(page - 1, '上一页') : '') +
        '<select aria-label="跳转到明细页" class="qi-page">' +
        Array.from({length: pages}, (_, i) =>
          '<option value="' + i + '"' + (page === i ? ' selected' : '') + '>第 ' + (i + 1) + ' 页 / ' + pages + '</option>'
        ).join('') + '</select>' +
        (page + 1 < pages ? nav(page + 1, '下一页') : '');
    }
    opts.innerHTML =
      pager + refs +
      (data?.selection?.raw_id ? button('data-act="raw"', '查看全部 ' + money(data.matched_count) + ' 条候选') : '') +
      (t.error || empty || t.rawId
        ? button('data-act="edit"', icon('rotate-ccw') + '修改问题')
        : actions
            .map((a, i) =>
              (overview ? a === overview.action + '？' : t.question.endsWith(a))
                ? ''
                : button(
                    'data-follow="' + i + '"',
                    ['对比各家报价', '看最低成交价', '看价格区间'][i] + icon('arrow-up-right'),
                  ),
            )
            .join(''));
    mark(opts);
    reveal(opts);
    if (!t.error && cites.length > 1) window.renderPriceChart?.(copy, data, esc, mark);
  }
  let anchor;
  // Opening the desktop receipt reflows the rows above the selected price.
  function keepRecordVisible() {
    if (anchor?.closest('.md-table-wrap'))
      anchor.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'});
  }
  function unselect() {
    selected = -1;
    const proof = get('.qi-proof');
    proof?.close?.();
    proof?.remove();
    get('.qi-layout')?.classList.remove('paired');
    mark(response);
    anchor?.focus({ preventScroll: true });
    if (proof?.matches('aside')) keepRecordVisible();
  }
  async function proof(i, target) {
    const t = current,
      c = t.meta.citations[i];
    if (!c) return;
    const switching = selected !== -1;
    selected = i;
    anchor = target;
    mark(response);
    const layout = get('.qi-layout');
    const compact = root.clientWidth <= 800;
    layout.classList.toggle('paired', !compact);
    get('.qi-proof')?.remove();
    const aside = document.createElement(compact ? 'dialog' : 'aside');
    aside.className = 'qi-proof';
    aside.setAttribute('aria-label', '来源凭证');
    const safe = !!(t.meta.masked || masked);
    const details = [
      ['供应商', c.supplier],
      ['品牌', c.brand || '—'],
      ['产品', c.product_name],
      ['规格', c.spec],
      ['价格类型', c.price_status],
      ['日期', c.quote_date],
      ['税别', c.tax_included == null ? '未知' : c.tax_included ? '含税' : '未税'],
    ];
    aside.innerHTML =
      '<div class="qi-between"><h3>' +
      icon('scan-line') +
      '来源凭证</h3>' +
      button('data-act="unselect" aria-label="关闭凭证"', icon('x')) +
      '</div>' +
      '<div class="receipt">' +
      esc(displayPrice(c.unit_price) + ' ' + (c.currency || '') + (c.unit ? ' / ' + c.unit : '')) +
      '</div>' +
      details
        .filter(([, v]) => v)
        .map(
          ([k, v]) => '<div class="qi-between"><span>' + k + '</span><strong>' + esc(v) + '</strong></div>',
        )
        .join('') +
      '<div class="qi-name">' +
      esc(safe ? '脱敏记录 ' + (i + 1) : c.source_path || '记录 ' + (i + 1)) +
      '</div><p>' +
      esc(c.source_location) +
      '</p>' +
      (safe
        ? '<div class="qi-note">金额已缩放，供应商代号仅限本轮。原件已隐藏。</div>'
        : c.source_path
          ? button('data-act="file"', icon('file-text') + '打开原文件')
          : '') +
      '<div class="excerpt"></div>';
    layout.append(aside);
    if (compact) {
      aside.addEventListener('cancel', unselect);
      aside.addEventListener('keydown', e => e.stopPropagation());
      aside.addEventListener('click', e => {
        if (e.target !== aside) return;
        const rect = aside.getBoundingClientRect();
        if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom)
          unselect();
      });
      aside.showModal();
    } else keepRecordVisible();
    const excerpt = aside.querySelector('.excerpt');
    excerpt.textContent = safe ? '脱敏摘要' : '记录摘要';
    if (switching) reveal(aside.querySelector('.qi-name'), 0, 4, 210);
    else play(aside, [
      { opacity: .25, transform: 'perspective(1100px) translateZ(-58px) rotateY(-26deg)' },
      { opacity: 1, transform: 'none' },
    ], 390);
    reveal(aside.querySelector('.receipt'), 0, 5, 235, switching ? 0 : 85);
    if (safe || !c.key) return;
    try {
      const doc = await api('/api/preview/' + encodeURIComponent(c.key));
      if (
        !aside.isConnected ||
        !doc.cell ||
        !doc.cells.some(
          (cell) => cell.column + doc.row === doc.cell && Number(cell.value) === Number(c.unit_price),
        )
      )
        return;
      excerpt.innerHTML =
        esc(doc.sheet + ' · ' + doc.cell) +
        doc.cells
          .map((cell) => {
            const tag = cell.column + doc.row === doc.cell ? 'mark' : 'span';
            return '<' + tag + '>' + esc(cell.column + doc.row + '　' + cell.value) + '</' + tag + '>';
          })
          .join('');
      reveal(excerpt, 0, 4, 210);
    } catch {
      excerpt.textContent = '原表暂不可用 · 记录摘要';
    }
  }
  async function ask(text, filters = scope, display, subject, extra = {}) {
    if (busy) return;
    const q = text.trim();
    if (!q) {
      input.focus();
      return;
    }
    const missing = [filters.project, label(filters.category)].filter((v) => v && !q.includes(v));
    const question = [...missing, q].join(' ');
    const t = {
      question,
      rawId: extra.raw_id,
      filters: { ...filters },
      display: display || question,
      subject: subject || question,
      text: '',
      draft: q,
    };
    history.push(t);
    busy = true;
    const abort = new AbortController();
    controller = abort;
    draft('');
    show(t);
    let frame;
    try {
      await streamChat(
        { question, original: q, ...filters, ...extra },
        {
          onMeta(data) {
            t.meta = data;
            paint(t);
          },
          onDelta(delta) {
            t.text += delta;
            if (!frame)
              frame = requestAnimationFrame(() => {
                frame = null;
                paint(t);
              });
          },
          onDone(data) {
            t.meta = { ...t.meta, ...data };
            t.text = data.answer || t.text;
          },
        },
        abort.signal,
      );
      if (!t.text.trim()) t.error = '没有收到回答';
    } catch (err) {
      t.error = abort.signal.aborted ? '已停止生成' : friendlyError(err.message || err);
    } finally {
      cancelAnimationFrame(frame);
      if (current === t) {
        busy = false;
        controller = null;
        controls();
        paint(t);
        if (t.error) draft(q);
      }
    }
  }
  async function changePage(page) {
    const t = current;
    if (busy || !t?.meta?.overview || t.paging) return;
    t.paging = true;
    const opts = get('.qi-options');
    opts.querySelectorAll('button,select').forEach(el => el.disabled = true);
    try {
      const data = await api('/api/chat', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({question: t.question, original: t.draft, ...t.filters, page, raw_id: t.rawId}),
      });
      if (current !== t) return;
      if (!data.overview || data.masked !== t.meta.masked) throw Error('查询范围已变化，请重新提问。');
      t.meta = data;
      t.text = data.answer;
      show(t);
      get('.qi-copy').scrollIntoView({block: 'start'});
    } catch (error) {
      if (current === t) {
        opts.querySelectorAll('button,select').forEach(el => el.disabled = false);
        opts.querySelector('select').value = t.meta.overview.page;
        get('.qi-note').textContent = friendlyError(error.message);
      }
    } finally {
      t.paging = false;
    }
  }
  root.addEventListener('change', e => {
    if (e.target.matches('.qi-page')) changePage(Number(e.target.value));
  });
  function follow(i) {
    const t = current,
      filters = { ...scope };
    if (i === 1) filters.status = '成交价';
    else delete filters.status;
    const topic = t.subject.replace(/(各家报价对比|最低成交价是多少|价格区间是多少)[？?]?$/, '').trim();
    const q =
      t.meta?.selection?.route === '首页范围精确匹配' || topic === place(filters)
        ? topic + ' ' + actions[i]
        : '原问题「' + t.subject + '」，保留查询对象和规格，改问：' + actions[i];
    ask(q, filters, ['那各家报价呢？', '那最低成交价呢？', '那价格区间呢？'][i], t.subject);
  }
  function submit() {
    if (busy) {
      controller.abort();
      return;
    }
    const q = input.value.trim();
    const contactFollow = /^(那)?(他们|这家|那家|它|对方)?的?(邮箱|电子邮箱|邮件|电话|电话号码|手机|手机号|手机号码|座机|固话|微信|微信号|联系人|联系人员|联系方式|联系方法|联络人|联络人员|联络方式|对接人|负责人|业务员|销售)(呢|是多少|是谁|叫什么|在哪)?[?？]?$/;
    const contactHint = /邮箱|邮件|联系|联络|电话|手机|座机|固话|微信|通讯录|对接人|负责人|业务员|销售|厂家|厂商|供应商|供货商|代理商|找谁买|能选哪/;
    if (current?.meta?.kind === 'supplier_contacts' && contactFollow.test(q))
      return ask(q, scope, null, null, { mode: 'directory', directory_company: current.company || '',
        directory_version: current.meta.version || '' });
    if (current && current.meta?.kind !== 'supplier_contacts' && !contactHint.test(q) && /^(那|只看|再看|换成|改成|还有|这款|它|最低呢|成交价呢|价格区间呢)/.test(q)) {
      draft('原问题「' + current.subject + '」，继续问：' + q);
      input.focus();
      return;
    }
    ask(q, current ? {} : scope);
  }
  function quickSupplier(text) {
    ask(text, { ...scope }, null, null, { mode: 'directory' });
  }
  input.addEventListener('input', () => {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 120) + 'px';
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submit();
    }
  });
  dialog.addEventListener('input', (e) => {
    const q = e.target.value.trim().toLowerCase();
    dialog.querySelectorAll('[data-key]').forEach((b) => {
      const name = b.dataset.value;
      const search = b.dataset.key === 'category' ? name + ' ' + label(name) : name;
      b.hidden = !search.toLowerCase().includes(q);
    });
    get('.qiref-extra').scrollTop = 0;
  });
  dialog.addEventListener('keydown', (e) => {
    if (e.target.type !== 'search' || e.key !== 'Enter' || e.isComposing) return;
    // Focus returns to a button on close. Do not activate it with the same Enter.
    e.preventDefault();
    dialog.querySelector('[data-key]:not([hidden])')?.click();
  });
  root.addEventListener('click', (e) => {
    if (e.target === dialog) {
      close();
      return;
    }
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset;
    if (d.key) {
      if (dialog.open) close();
      if (scope[d.key] === d.value) delete scope[d.key];
      else scope[d.key] = d.value;
      choices(d.key);
      flow();
      const highlight = Array.from(get('.qi-overview').querySelectorAll('[data-key]')).find(
        (el) => el.dataset.key === d.key && el.dataset.value === d.value,
      );
      highlight?.focus({ preventScroll: true });
      reveal(get('.qiref-conditions'), -14, 0);
      return;
    }
    if (d.src != null) return proof(+d.src, b);
    if (d.page != null) return changePage(Number(d.page));
    if (d.example != null) {
      const ex = examples[d.example];
      return ask(ex.q, ex.filters);
    }
    if (d.quickSupplier != null) return quickSupplier(d.quickSupplier);
    if (d.follow != null) return follow(+d.follow);
    if (d.turn != null) {
      close();
      draft('');
      show(history[d.turn]);
      return;
    }
    switch (d.act) {
      case 'raw':
        return ask(current.question, current.filters, '查看原始候选 · ' + current.question,
          current.subject, {raw_id: current.meta.selection.raw_id});
      case 'send':
        submit();
        break;
      case 'tips':
        openHelp();
        break;
      case 'home':
        home();
        break;
      case 'fresh':
        home(true);
        break;
      case 'recent':
        show(history.at(-1));
        break;
      case 'edit': {
        const q = current.draft;
        home();
        draft(q);
        input.focus();
        break;
      }
      case 'close':
        close();
        break;
      case 'coverage':
        showCoverage(e.target.closest('[data-year]')?.dataset.year);
        break;
      case 'rotate':
        offset = (offset + 3) % examplePool.length;
        showExamples();
        break;
      case 'categories': {
        const cats = categoryList();
        b.setAttribute('aria-expanded', 'true');
        modal(
          '选择品类 · ' + cats.length,
          '<input type="search" placeholder="搜索中文或英文品类名" aria-label="搜索品类">' +
          '<div id="categoryPickerPlot"><div class="qi-skyline" aria-hidden="true"></div></div>' +
          '<div class="qi-category-list">' +
          cats.map(({ name, count }) => pick('category', name,
            '<span>' + categoryText(name) + '</span><strong>' + money(count) + ' 条</strong>')).join('') +
          '</div><p class="qi-note">按' + (scope.project ? '当前项目' : '全库') +
          '记录数排序，其他和商务费用列在最后。</p>',
        );
        const plot = get('#categoryPickerPlot');
        QuoteCharts.skyline(plot, get('.qi-category-list'))(cats.slice(0, 5), scope.category);
        break;
      }
      case 'more':
        b.setAttribute('aria-expanded', 'true');
        modal(
          '选择项目或 WBS 前缀',
          '<input type="search" placeholder="搜索项目或 WBS 前缀" aria-label="搜索项目"><div class="choices">' +
            projects()
              .map((p) => pick('project', p, esc(p)))
              .join('') +
            '</div>',
        );
        break;
      case 'past':
        modal(
          '本次查询记录',
          history
            .map((t, i) => button('data-turn="' + i + '"', esc(t.question)))
            .reverse()
            .join('') + button('data-act="clear"', '清空记录'),
        );
        break;
      case 'clear':
        close();
        history = [];
        home(true);
        break;
      case 'library':
        modal(
          '知识库概览',
          '<p>历史报价　' +
            money(meta.counts?.quote) +
            ' 条明细</p><p>SAP 采购订单　' +
            money(meta.counts?.sap) +
            ' 行</p><p>' +
            money(meta.categories?.length) +
            ' 个品类 · ' +
            money(meta.suppliers?.length) +
            ' 家供应商</p><p>项目范围包括报价项目和 SAP 的 WBS 前缀。选中项目后，品类按该项目的记录数排序；取消选择后恢复全库统计。</p>',
        );
        break;
      case 'unselect':
        unselect();
        break;
      case 'file':
        if (!masked && !current.meta.masked) openSource(current.meta.citations[selected].source_path);
        break;
    }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !root.offsetWidth || root.closest('[inert]')) return;
    if (dialog.open) close();
    else if (selected >= 0) unselect();
  });
  return {
    ask: (q) => ask(q, {}),
    update(data) {
      meta = data || {};
      if (app.classList.contains('qi-boot')) {
        app.classList.remove('qi-boot');
        pending.forEach(el => el.inert = false);
        get('.qi-boot-wait')?.remove();
        syncTips();
      }
      choices();
      flow();
    },
    mask(on) {
      document.querySelector('#maskLabel').hidden = !on;
      if (masked !== null && on !== masked) {
        controller?.abort();
        busy = false;
        history = [];
        close();
        home(true);
        controls();
      }
      masked = on;
    },
  };
}

// Contact fields are workbook text, never Markdown or HTML.
function renderDirectory(t, get, ask, edit) {
  const data = t.meta;
  get('.qi-step').textContent = '供应商搜索 · 全部项目' + (data.masked ? ' · 已脱敏' : '');
  get('.qi-question-text').textContent = t.draft;
  const box = get('.qi-copy'), opts = get('.qi-result > .qi-options');
  box.replaceChildren();
  opts.replaceChildren();
  const add = (parent, tag, text = '') => {
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
    return el;
  };
  function action(parent, label, run) {
    const b = add(parent, 'button', label);
    b.type = 'button';
    b.onclick = run;
    return b;
  }
  function matchLabel(parent, kind) {
    if (!kind) return;
    const tag = add(parent, 'span', kind === 'related' ? '相关推荐' : '直接匹配');
    tag.className = 'qi-match';
    tag.classList.toggle('related', kind === 'related');
  }
  function copy(parent, label, value) {
    const b = action(parent, label, async () => {
      try {
        await navigator.clipboard.writeText(value);
        b.textContent = '已复制';
        setTimeout(() => b.textContent = label, 1500);
      } catch {
        const field = b.nextElementSibling?.matches('input') ? b.nextElementSibling : add(parent, 'input');
        b.after(field);
        field.readOnly = true;
        field.value = value;
        field.focus();
        field.select();
        b.textContent = '请手动复制';
      }
    });
    b.setAttribute('aria-live', 'polite');
  }
  const page = n => ask(t.draft, t.filters, null, null,
    { mode: 'directory', directory_page: n, directory_version: data.version || '' });
  add(box, 'p', t.text || '正在查询…').className = 'qi-directory-intro';
  if (data.choose) {
    action(opts, '看联系方式', () => page(0));
    action(opts, '查历史报价', () => edit('历史报价'));
  }
  if (data.suppliers.length) add(box, 'h3', '通讯录').className = 'qi-directory-title';
  data.suppliers.forEach((supplier, i) => {
    const card = add(box, 'details');
    card.className = 'qi-contact';
    if (i < 6) card.style.setProperty('--contact-delay', i * 32 + 'ms');
    card.open = !i && (data.company_count === 1 || /供应商|供应厂家|供货商|代理商|总代|经销商|分销商|渠道商|贸易商|厂家|厂商|生产厂家|制造商|原厂|联系|联络|找谁买|选哪|哪几家|谁做|谁卖/.test(t.draft));
    const summary = add(card, 'summary');
    add(summary, 'b', supplier.company || '公司待核对');
    add(summary, 'small', supplier.contacts.length + ' 条');
    matchLabel(summary, supplier.match_kind);
    const first = supplier.contacts[0];
    const preview = [first.brand, first.product].filter(Boolean).join(' · ');
    if (preview) add(summary, 'span', preview).className = 'qi-contact-preview';
    const companyId = supplier.ref || supplier.company || '';
    if (data.company_count === 1 && data.suppliers.length === 1) t.company = companyId;
    summary.onclick = () => {
      t.company = card.open ? '' : companyId;
    };
    const unique = new Map();
    const mixed = supplier.contacts.some(c => c.match_kind !== supplier.match_kind);
    supplier.contacts.forEach(c => {
      const person = add(card, 'section');
      const identity = add(person, 'div');
      add(identity, 'b', c.name || '未登记姓名');
      if (mixed) matchLabel(identity, c.match_kind);
      if (c.phone) add(identity, 'div', c.phone);
      add(identity, 'small', 'DB 第 ' + c.rows.join('、') + ' 行');
      const scope = add(person, 'div');
      add(scope, 'div', [c.brand, c.product, c.agent ? '代理' : ''].filter(Boolean).join(' · '));
      const mail = add(person, 'div');
      c.emails.forEach(e => {
        const line = add(mail, 'div');
        line.className = 'qi-email';
        add(line, 'span', e.address);
        if (!data.masked) {
          if (e.copyable) {
            unique.set(e.address.toLowerCase(), e.address);
            copy(line, '复制', e.address);
          } else add(line, 'small', '需核对');
        }
        if (e.shared) add(line, 'small', '其他公司也登记了此邮箱');
      });
      if (c.flags.length) add(scope, 'div', c.flags.join(' · '));
      if (c.remarks) {
        const remarks = add(scope, 'details');
        add(remarks, 'summary', '查看备注');
        add(remarks, 'div', c.remarks);
      }
    });
    if (!data.masked && unique.size > 1 && supplier.company)
      copy(card, '复制本公司 ' + unique.size + ' 个邮箱', [...unique.values()].join('; '));
  });
  if (data.page || data.more) {
    const pager = add(box, 'div');
    pager.className = 'qi-options';
    if (data.page) action(pager, '上一页', () => page(data.page - 1));
    if (data.more) action(pager, '下一页', () => page(data.page + 1));
  }
  const quotes = data.history?.suppliers;
  if (quotes?.length) {
    add(box, 'h3', '历史报价').className = 'qi-directory-title';
    add(box, 'div', '以下供应商曾有匹配的报价记录，当前供货范围需核实。').className = 'qi-note';
    const list = add(box, 'div');
    list.className = 'qi-quote-suppliers';
    let target = list;
    quotes.forEach((supplier, i) => {
      if (i === 5) {
        target = add(list, 'details');
        add(target, 'summary', '其余 ' + (quotes.length - i) + ' 家供应商');
      }
      const row = add(target, 'div');
      row.className = 'qi-quote-supplier';
      const name = add(row, 'b', supplier.company || '公司待核对');
      const direct = supplier.direct_count;
      const mixed = direct > 0 && direct < supplier.item_count;
      if (!mixed) matchLabel(name, supplier.match_kind);
      add(row, 'span', supplier.products.join('、'));
      add(row, 'small', mixed
        ? '直接匹配 ' + direct + ' 条 · 相关 ' + (supplier.item_count - direct) + ' 条'
        : supplier.item_count + ' 条');
    });
  }
  action(opts, '修改问题', () => edit(t.draft));
}
