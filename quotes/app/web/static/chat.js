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
    history = [],
    caller;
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

    const g = c.createLinearGradient(0, 0, w, 0);
    for (const [stop, color] of [
      [0, '#627aff00'],
      [0.19, '#748eff'],
      [0.36, '#b1b8ff'],
      [0.54, '#ded2ff'],
      [0.73, '#b99bff'],
      [1, '#6e71fe00'],
    ])
      g.addColorStop(stop, color);
    c.strokeStyle = g;
    c.lineWidth = 0.85;
    c.globalCompositeOperation = 'lighter';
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
      c.globalAlpha = 0.095 + 0.18 * Math.pow(Math.abs(a * 2 - 1), 3);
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
  const label = (c) => (Object.hasOwn(names, c) ? names[c] : c?.match(/^.+?\s+([一-龥].*)$/)?.[1] || c);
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
  let examples = [];
  function choices(changedKey) {
    if (changedKey !== 'category') {
      const all = projects(),
        top = all.slice(0, 12);
      if (scope.project && !top.includes(scope.project)) top.splice(11, 1, scope.project);
      get('.qiref-projs').innerHTML = top.map((p) => pick('project', p, esc(p))).join('') || '暂无项目';
      get('[data-act="more"]').hidden = all.length <= 12;
    }
    const available = scope.project ? meta.project_categories?.[scope.project] || [] : null;
    const counts = meta.project_category_counts?.[scope.project];
    const cats = available
      ? available.map((name) => ({ name, count: counts?.[name] }))
      : meta.category_stats || [];
    const catalog = available || meta.categories || cats.map((c) => c.name);
    if (available && scope.category && !available.includes(scope.category)) delete scope.category;
    const terms = Object.keys(names)
      .map((k) => catalog.find((c) => c && english(c) === k))
      .filter(Boolean);
    if (changedKey === 'category') {
      get('.qi-overview').querySelectorAll('[data-key="category"]').forEach((el) => {
        el.setAttribute('aria-pressed', String(el.dataset.value === scope.category));
      });
    } else {
      get('.qi-cats .qi-between span').textContent = scope.project ? '当前项目记录数' : '全库记录数';
      get('.qiref-categories').innerHTML =
        cats
          .slice(0, 5)
          .map(({ name, count }) =>
            pick(
              'category',
              name,
              '<span>' +
                esc(label(name)) +
                (label(name) !== name ? '<small>' + esc(english(name)) + '</small>' : '') +
                '</span><span class="qi-track"><span style="width:' +
                (cats[0].count ? (100 * count) / cats[0].count : 0) +
                '%"></span></span><strong>' +
                money(count) +
                '</strong>',
            ),
          )
          .join('') || (scope.project ? '该项目暂无可展示的品类' : '暂无品类统计');
      get('.qi-terms').hidden = !terms.length;
      get('.qiref-terms').innerHTML = terms
        .slice(0, 3)
        .map((c) =>
          pick('category', c, esc(label(c)) + icon('arrow-right') + '<small>' + esc(english(c)) + '</small>'),
        )
        .join('');
    }
    get('[data-act="recent"]').hidden = !history.length;
    get('.qiref-conditions').innerHTML =
      Object.entries(scope)
        .map(([k, v]) => pick(k, v, esc(k === 'category' ? label(v) : v) + icon('x')))
        .join('') || '<span>Enter 发送 · Shift + Enter 换行</span>';
    examples = actions.map((a, i) => {
      const category =
        scope.category ||
        (available
          ? available[i] || available[0]
          : [terms[0], terms.find((t) => english(t) === 'Robot'), cats[0]?.name][i] ||
            cats[i]?.name ||
            cats[0]?.name);
      const filters = { ...scope };
      if (category) filters.category = category;
      if (i !== 1) delete filters.status;
      const prefix = place(filters) || '历史采购';
      return { filters, q: prefix + ' ' + a, prefix, action: a };
    });
    const box = get('.qiref-examples');
    if (!box.childElementCount) {
      box.innerHTML = examples
        .map(({ prefix, action }, i) =>
          button(
            'data-example="' + i + '"',
            '<span>' +
              icon(['columns-3', 'badge-check', 'chart-no-axes-combined'][i]) +
              '</span><span class="qi-q"><span class="qi-scope">' +
              esc(prefix) +
              '</span><span class="qi-act">' +
              esc(action) +
              '</span></span><small>' +
              ['多供应商横向比较', '最低成交价查询', '查看价格区间'][i] +
              '</small>' +
              icon('arrow-up-right'),
          ),
        )
        .join('');
    }
    // 复用骨架按钮，只换文字：行高恒定，输入框不会被顶动
    [...box.children].forEach((el, i) => {
      el.querySelector('.qi-scope').textContent = examples[i].prefix;
      el.querySelector('.qi-act').textContent = examples[i].action;
      el.title = examples[i].q;
    });
    animateExamples();
    input.placeholder = current
      ? '输入新问题，或用上方选项继续追问'
      : place(scope)
        ? '想了解 ' + place(scope) + ' 的哪些价格信息？'
        : '例如，' + examples[0].q;
  }
  function draft(text) {
    input.value = text;
    input.style.height = 'auto';
    if (text) input.style.height = Math.min(120, input.scrollHeight) + 'px';
  }
  function close() {
    dialog.hidden = true;
    get('[data-act="more"]').setAttribute('aria-expanded', 'false');
    caller?.focus({ preventScroll: true });
  }
  function modal(title, html) {
    if (root.getBoundingClientRect().top < 0) root.scrollIntoView();
    caller = document.activeElement;
    get('.qiref-caption').textContent = title;
    get('.qiref-extra').innerHTML = html;
    get('.qiref-extra').scrollTop = 0;
    dialog.hidden = false;
    get('[data-act="close"]').focus({ preventScroll: true });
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
  function linkPrices(el, cites) {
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
    const note = '建议价为参考，需人工确认。';
    const next = document.createElement('div');
    next.innerHTML = renderAnswer(raw.trimEnd().replace(/建议价为参考，需人工确认。$/, ''), cites);
    linkPrices(next, cites);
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
    opts.innerHTML =
      refs +
      (t.error || empty
        ? button('data-act="edit"', icon('rotate-ccw') + '修改问题')
        : actions
            .map((a, i) =>
              t.question.endsWith(a)
                ? ''
                : button(
                    'data-follow="' + i + '"',
                    ['对比各家报价', '只看成交价', '看价格区间'][i] + icon('arrow-up-right'),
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
  async function ask(text, filters = scope, display, subject) {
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
        { question, ...filters },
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
  function follow(i) {
    const t = current,
      filters = { ...scope };
    if (i === 1) filters.status = '成交价';
    else delete filters.status;
    const topic = t.subject.replace(/(各家报价对比|最低成交价是多少|价格区间是多少)[？?]?$/, '').trim();
    const q =
      topic === place(filters)
        ? topic + ' ' + actions[i]
        : '原问题「' + t.subject + '」，保留查询对象和规格，改问：' + actions[i];
    ask(q, filters, ['那各家报价呢？', '那只看成交价呢？', '那价格区间呢？'][i], t.subject);
  }
  function submit() {
    if (busy) {
      controller.abort();
      return;
    }
    const q = input.value.trim();
    if (current && /^(那|只看|再看|换成|改成|还有|这款|它|最低呢|成交价呢|价格区间呢)/.test(q)) {
      draft('原问题「' + current.subject + '」，继续问：' + q);
      input.focus();
      return;
    }
    ask(q, current ? {} : scope);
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
    dialog
      .querySelectorAll('[data-key]')
      .forEach((b) => (b.hidden = !b.dataset.value.toLowerCase().includes(q)));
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
      if (!dialog.hidden) close();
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
    if (d.example != null) {
      const ex = examples[d.example];
      if (d.example === '1') ex.filters.status = '成交价';
      return ask(ex.q, ex.filters);
    }
    if (d.follow != null) return follow(+d.follow);
    if (d.turn != null) {
      close();
      draft('');
      show(history[d.turn]);
      return;
    }
    switch (d.act) {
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
    if (!dialog.hidden && e.key === 'Tab') {
      const items = [...dialog.querySelectorAll('input,button:not([hidden])')];
      const first = items[0],
        last = items.at(-1);
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
    if (e.key !== 'Escape') return;
    if (!dialog.hidden) close();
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
