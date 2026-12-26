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
  function reveal(node, x = 0, y = 6, duration = 220) {
    if (node && motion())
      node.animate(
        [
          { opacity: 0.28, transform: 'translate(' + x + 'px,' + y + 'px)' },
          { opacity: 1, transform: 'translate(0,0)' },
        ],
        { duration, easing: 'cubic-bezier(.22,.68,.32,1)' },
      );
  }
  function animateExamples() {
    if (!motion()) return;
    [...get('.qiref-examples').children].forEach((el, i) => {
      el.getAnimations().forEach((a) => a.cancel());
      el.animate(
        [
          { opacity: 0, transform: 'translateY(6px)' },
          { opacity: 1, transform: 'translateY(0)' },
        ],
        { duration: 260, delay: i * 45, easing: 'cubic-bezier(.22,.61,.36,1)', fill: 'backwards' },
      );
    });
  }
  const canvas = get('.qi-art canvas');
  const c = canvas.getContext('2d');
  let ribbon = 0, elapsed = 0, lastFrame = 0, pulseStart = -Infinity;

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
    for (let j = 0; j < 42; j++) {
      const a = j / 41;
      c.beginPath();
      for (let x = 0; x < w + 2; x += 2) {
        const t = x / w,
          u = t - 0.5;
        const sweep = phase
          ? Math.exp(-Math.pow((t - phase * 1.5 + 0.25) * 4.8, 2)) * Math.sin(phase * Math.PI)
          : 0;
        const y =
          0.5 +
          (0.23 + 0.045 * sweep) * Math.sin(u * 11 + 0.68 + a * 3.3 - drift + sweep * 1.4) * Math.cos(u * 3.1) +
          0.135 * Math.cos(u * 18 - 1.4 + a * 1.94 - swell + sweep * 2.3) +
          0.09 * Math.sin(u * 6 + 5.9 * a + swell);
        c.lineTo(x, h * y);
      }
      c.globalAlpha = (isLight ? 0.065 : 0.095) + (isLight ? 0.15 : 0.18) * Math.pow(Math.abs(a * 2 - 1), 3);
      c.stroke();
    }
  }
  // The interaction pulse rides on the idle wave without resetting its phase.
  function draw(now) {
    const age = now - pulseStart;
    const pulse = age >= 0 && age < 940;
    if (!lastFrame || now - lastFrame >= (pulse ? 15 : 32)) {
      if (lastFrame) elapsed += Math.min(now - lastFrame, 80);
      lastFrame = now;
      waves(pulse ? age / 940 : 0);
    }
    ribbon = requestAnimationFrame(draw);
  }

  function syncRibbon() {
    cancelAnimationFrame(ribbon);
    lastFrame = 0;
    if (document.hidden || !canvas.clientWidth || !canvas.clientHeight) return;
    if (motion()) ribbon = requestAnimationFrame(draw);
    else waves();
  }
  new ResizeObserver(syncRibbon).observe(canvas);
  document.addEventListener('visibilitychange', syncRibbon);
  reducedMotion.addEventListener('change', syncRibbon);
  window.addEventListener('qi-theme-change', () => waves());

  function flow() {
    if (!motion() || busy || current) return;
    pulseStart = performance.now();
    get('.qi-gem').animate(
      [
        { transform: 'scale(1)' },
        { transform: 'scale(1.1)', offset: 0.5 },
        { transform: 'scale(1)' },
      ],
      { duration: 780, easing: 'ease-out' },
    );
  }
  input.addEventListener('focus', flow);

  const bot = get('.qi-bot');
  const bubble = get('.qi-bubble');
  const greetings = ['嗨，很高兴见到你！', '你好呀，今天也加油！', '嘿，我在这儿呢～', '辛苦啦，喝口水吧！'];
  const tips = [
    '今天想查什么设备呀？',
    '给我物料号，帮你查价～',
    '要比比各家的报价吗？',
    '试试问「七轴最近成交价」',
    '选个项目，查得更准哦！',
    '点点我，看看怎么提问。',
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
  function syncTips() {
    clearTimeout(tipTimer);
    const greeting = botVisible && !document.hidden && bot.matches(':hover');
    bubble.classList.toggle('qi-greeting', greeting);
    if (greeting) return say(greetings);
    bubble.hidden = true;
    if (botVisible && !document.hidden && !current && !input.value &&
        !input.matches(':focus') && !app.classList.contains('qi-boot')) {
      tipTimer = setTimeout(showTip, 900);
    }
  }
  new IntersectionObserver(([entry]) => {
    botVisible = entry.isIntersecting;
    syncTips();
  }).observe(bot);
  bot.addEventListener('mouseenter', syncTips);
  bot.addEventListener('mouseleave', syncTips);
  document.addEventListener('visibilitychange', syncTips);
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
  let coverage, coverageRequest;
  function drawCoverage(data) {
    coverageButton.querySelectorAll('[data-count]').forEach((el) => {
      el.textContent = money(data?.[el.dataset.count]);
    });
    const chart = get('.qi-mini');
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
      const bar = document.createElement('span');
      if (row) bar.style.height = (100 * (row.quote + row.sap)) / peak + '%';
      chart.append(bar);
    }
  }
  async function updateCoverage() {
    coverageRequest?.abort();
    const request = new AbortController();
    coverageRequest = request;
    const params = new URLSearchParams();
    if (scope.project) params.set('project', scope.project);
    if (scope.category) params.set('category', scope.category);
    coverage = null;
    coverageButton.setAttribute('aria-busy', 'true');
    coverageButton.disabled = true;
    const heading = get('.qi-yearly span');
    heading.textContent = '年度分布';
    const overview = params.size ? null : { ...meta.counts, suppliers: meta.suppliers?.length };
    drawCoverage(overview);
    try {
      const data = await api('/api/coverage?' + params, { signal: request.signal });
      if (request.signal.aborted) return;
      drawCoverage(data);
      coverage = data;
      coverageButton.title = (place(scope) || '全库') + ' · 查看年度记录分布';
      if (!data.years.length) heading.textContent = '查看详情';
    } catch {
      if (request.signal.aborted) return;
      coverage = null;
      heading.textContent = '重新加载';
      coverageButton.title = '统计暂不可用，点击重试';
    }
    coverageButton.disabled = false;
    coverageButton.removeAttribute('aria-busy');
  }
  function showCoverage() {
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
    const breakdown = rows.map((row) =>
      '<tr><th scope="row">' + esc(row.year) + '</th><td>' + money(row.quote) + '</td><td>' + money(row.sap) +
      '</td><td><span class="qi-split"><i style="width:' + (100 * row.quote / peak) +
      '%"></i><i style="width:' + (100 * row.sap / peak) + '%"></i></span></td></tr>',
    ).join('');
    modal('年度记录分布',
      '<p>' + esc(place(scope) || '全部项目与品类') + ' · 供应商 ' + money(suppliers) + ' 家</p>' +
      (rows.length ?
        '<table class="qi-years"><thead><tr><th>年份</th><th>报价明细</th><th>SAP 订单行</th><th>记录量</th></tr></thead>' +
        '<tbody>' + breakdown + '</tbody><tfoot><tr><th>合计</th><td>' + money(quote) + '</td><td>' + money(sap) +
        '</td><td></td></tr></tfoot></table>' : '<p>此范围内暂无记录。</p>') +
      '<p class="qi-note">按报价日期和采购订单日期统计原始行数，含未参与比价的记录。供应商按非空名称去重。</p>');
  }
  function choices(changedKey) {
    if (current) {
      input.placeholder = '输入新问题，或用上方选项继续追问';
      return;
    }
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
      get('.qiref-categories').innerHTML =
        cats
          .slice(0, 8)
          .map(({ name, count }) =>
            pick(
              'category',
              name,
              '<span>' +
                categoryText(name) +
                '</span><span class="qi-track"><span style="width:' +
                (cats[0].count ? (100 * count) / Math.max(...cats.map(c => c.count)) : 0) +
                '%"></span></span><strong>' +
                money(count) +
                '</strong>',
            ),
          )
          .join('') || (scope.project ? '该项目暂无可展示的品类' : '暂无品类统计');
      get('.qi-terms').hidden = !terms.length;
      get('.qiref-terms').innerHTML = terms
        .map((c) =>
          pick('category', c, esc(label(c)) + icon('arrow-right') + '<small>' + esc(english(c)) + '</small>'),
        )
        .join('');
    }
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
      el.querySelector('.qi-scope').textContent = examples[i].prefix;
      el.querySelector('.qi-act').textContent = examples[i].action;
      el.title = examples[i].q;
      el.setAttribute('aria-label', examples[i].q);
    });
    animateExamples();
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
    reveal(dialog.firstElementChild);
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
    reveal(get('.qi-overview'), -18, 0, 340);
    flow();
  }
  function controls() {
    input.disabled = busy;
    const send = get('.qi-send');
    send.innerHTML = icon(busy ? 'square' : 'arrow-up');
    send.setAttribute('aria-label', busy ? '停止生成' : '发送问题');
    app.classList.toggle('qi-generating', busy);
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
      '</div></div><div class="qi-agent"><span class="qi-agent-logo"><span class="mark" aria-hidden="true"></span></span><b>QuoteIntel</b><div class="qi-step" role="status"></div></div></div>' +
      '<div class="qi-layout"><section class="qi-result"><details class="qi-selection" hidden></details><div class="qi-copy"></div><div class="qi-note"></div><div class="qi-options"></div></section></div>';
    controls();
    choices();
    paint(t);
    reveal(response, 20, 0, 330);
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
        if (child.nodeName === 'TR' || child.nodeName === 'BUTTON') reveal(child, 0, 4, 280);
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
  function linkPrices(el, cites, scanBody = true) {
    el.querySelectorAll('.cite-inline').forEach((span) => {
      const i = citeIndexOf(esc(span.textContent), cites);
      if (i >= 0) span.outerHTML = sourceButton(i, '[' + (i + 1) + ']', 'cite-ref');
    });
    el.querySelectorAll('tbody tr').forEach((row) => {
      const ref = row.querySelector('.col-src [data-src]'),
        cell = row.querySelector('.col-price');
      if (!ref || !cell) return;
      const i = +ref.dataset.src,
        c = cites[i],
        v = cell.textContent.trim();
      ref.textContent =
        [c.source_path?.match(/\.(\w+)$/)?.[1].toUpperCase(), c.source_location?.replace(/^PO .* 行/, '行')]
          .filter(Boolean)
          .join(' · ') || '来源 ' + (i + 1);
      const match = v.match(/^[\d,]+(?:\.\d+)?/);
      if (
        match &&
        c.unit_price != null &&
        Number(match[0].replaceAll(',', '')) === Number(Number(c.unit_price).toFixed(2)) &&
        (!c.currency || v.toUpperCase().includes(c.currency.toUpperCase()))
      )
        cell.innerHTML = sourceButton(i, match[0], 'price') + esc(v.slice(match[0].length));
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
            Number(Number(c.unit_price).toFixed(2)) === amount &&
            (!c.currency ||
              c.currency.toUpperCase() === currency ||
              (['元', 'RMB', 'CNY'].includes(currency) && ['CNY', 'RMB'].includes(c.currency))),
        );
        if (j % 2 && matches.length === 1) {
          const b = document.createElement('button');
          b.dataset.src = cites.indexOf(matches[0]);
          b.className = 'price';
          b.textContent = part;
          fragment.append(b);
        } else fragment.append(part);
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
  }
  let anchor;
  function unselect() {
    selected = -1;
    get('.qi-proof')?.remove();
    get('.qi-layout')?.classList.remove('paired');
    mark(response);
    anchor?.focus({ preventScroll: root.clientWidth > 690 });
  }
  async function proof(i, target) {
    const t = current,
      c = t.meta.citations[i];
    if (!c) return;
    selected = i;
    anchor = target;
    mark(response);
    const layout = get('.qi-layout');
    layout.classList.add('paired');
    get('.qi-proof')?.remove();
    const aside = document.createElement('aside');
    aside.className = 'qi-proof';
    const safe = !!(t.meta.masked || masked);
    const details = [
      ['供应商', c.supplier],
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
      '<div class="qi-name">' +
      esc(safe ? '脱敏记录 ' + (i + 1) : c.source_path || '记录 ' + (i + 1)) +
      '</div><p>' +
      esc(c.source_location) +
      '</p>' +
      '<div class="excerpt"></div><div class="receipt">' +
      esc(money(c.unit_price) + ' ' + (c.currency || '') + (c.unit ? ' / ' + c.unit : '')) +
      '</div>' +
      details
        .filter(([, v]) => v)
        .map(
          ([k, v]) => '<div class="qi-between"><span>' + k + '</span><strong>' + esc(v) + '</strong></div>',
        )
        .join('') +
      (safe
        ? '<div class="qi-note">金额已缩放，供应商代号仅限本轮。原件已隐藏。</div>'
        : c.source_path
          ? button('data-act="file"', icon('file-text') + '打开原文件')
          : '');
    layout.append(aside);
    const excerpt = aside.querySelector('.excerpt');
    excerpt.textContent = safe ? '脱敏摘要' : '记录摘要';
    reveal(aside, 22, 0, 280);
    if (root.clientWidth <= 690)
      aside.scrollIntoView({ block: 'center', behavior: motion() ? 'smooth' : 'instant' });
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
      reveal(excerpt);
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
        showCoverage();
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
          '<div class="qi-category-list">' +
          cats.map(({ name, count }) => pick('category', name,
            '<span>' + categoryText(name) + '</span><strong>' + money(count) + ' 条</strong>')).join('') +
          '</div><p class="qi-note">按' + (scope.project ? '当前项目' : '全库') +
          '记录数排序，其他和商务费用列在最后。</p>',
        );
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
    if (!root.offsetWidth) return;
    if (e.key !== 'Escape') return;
    if (dialog.open) close();
    else if (selected >= 0) unselect();
  });
  return {
    ask: (q) => ask(q, {}),
    update(data) {
      meta = data || {};
      choices();
      flow();
      if (app.classList.contains('qi-boot')) {
        app.classList.remove('qi-boot');
        syncTips();
        if (motion())
          get('.qi-content').animate(
            [
              { opacity: 0, transform: 'translateY(10px)' },
              { opacity: 1, transform: 'translateY(0)' },
            ],
            { duration: 320, easing: 'cubic-bezier(.22,.61,.36,1)' },
          );
      }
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
  box.textContent = t.text || '正在查询…';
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
  if (data.choose) {
    action(opts, '看联系方式', () => page(0));
    action(opts, '查历史报价', () => edit('历史报价'));
  }
  if (data.suppliers.length) add(box, 'h3', '通讯录').className = 'qi-directory-title';
  data.suppliers.forEach((supplier, i) => {
    const card = add(box, 'details');
    card.className = 'qi-contact';
    card.open = !i && (data.company_count === 1 || /供应商|供应厂家|供货商|代理商|总代|经销商|分销商|渠道商|贸易商|厂家|厂商|生产厂家|制造商|原厂|联系|联络|找谁买|选哪|哪几家|谁做|谁卖/.test(t.draft));
    const summary = add(card, 'summary', (supplier.company || '公司待核对') + '　' + supplier.contacts.length + ' 条');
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
      add(person, 'b', [c.name || '未登记姓名', c.phone].filter(Boolean).join('　'));
      if (mixed) matchLabel(person, c.match_kind);
      add(person, 'div', [c.brand, c.product, c.agent ? '代理' : ''].filter(Boolean).join(' · '));
      c.emails.forEach(e => {
        const line = add(person, 'div');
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
      if (c.flags.length) add(person, 'div', c.flags.join(' · '));
      if (c.remarks) {
        const remarks = add(person, 'details');
        add(remarks, 'summary', '查看备注');
        add(remarks, 'div', c.remarks);
      }
      add(person, 'small', 'DB 第 ' + c.rows.join('、') + ' 行');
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
