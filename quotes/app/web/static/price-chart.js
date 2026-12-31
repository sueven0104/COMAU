'use strict';

// Only use citations already presented to the user, including masked amounts and aliases.
function renderPriceChart(copy, data, esc, mark) {
  const { citations, overview } = data;
  const price = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 6 });
  const types = ['本次报价', '历史报价', '成交价', '预估价', '未标注'];
  const colors = ['blue', 'violet', 'aqua', 'amber', 'rose'];
  const records = citations.map((c, i) => ({
    c, i, status: c.price_status || '未标注', supplier: c.supplier || '供应商未标注',
    year: /^(\d{4})-/.exec(c.quote_date)?.[1] || '日期不详',
  }));
  const color = status => 'var(--viz-' + (colors[types.indexOf(status)] || 'rose') + ')';
  const scope = overview ? '本页' : '本次引用';
  const total = overview ? ' · 共 ' + data.matched_count + ' 条' : '';

  // home.render returns contiguous, sorted groups. A group's endpoints can fall
  // on another page. Never reconstruct a group from similar-looking product names.
  const groups = [];
  for (const group of data.groups || []) {
    if (!overview || !Number.isInteger(group.number) || !Number.isInteger(group.count) || group.count < 2 ||
        !group.min_key || !group.max_key) continue;
    const start = citations.findIndex(c => c.key === group.min_key);
    if (start < 0) continue;
    const batch = records.slice(start, start + group.count);
    const first = batch[0].c;
    if (batch.length !== group.count || batch.at(-1).c.key !== group.max_key ||
        first.unit_price !== group.min || batch.at(-1).c.unit_price !== group.max ||
        !['本次报价','历史报价','成交价'].includes(group.status) ||
        ![0, 1, false, true].includes(first.tax_included) ||
        !batch.every(({c}) => c.price_status === group.status && c.currency === group.currency &&
          c.unit_price >= group.min && c.unit_price <= group.max &&
          c.tax_included === first.tax_included && Number.isFinite(c.unit_price) && c.unit_price > 0 &&
          ['product_name','spec','unit','currency'].every(k => first[k] && first[k] === c[k]))) continue;
    groups.push({ group, batch, first });
  }

  const counts = new Map();
  for (const {status} of records) counts.set(status, (counts.get(status) || 0) + 1);
  const statuses = [...counts.keys()].sort((a, b) => types.indexOf(a) - types.indexOf(b));
  let offset = 0;
  const arcs = statuses.map(status => {
    const share = 100 * counts.get(status) / records.length;
    const arc = '<circle cx="60" cy="60" r="44" pathLength="100" stroke="' + color(status) +
      '" stroke-dasharray="' + share + ' 100" stroke-dashoffset="' + -offset + '"/>';
    offset += share;
    return arc;
  });
  const legend = statuses.map(status =>
    '<span><i style="background:' + color(status) + '"></i>' + esc(status) +
    '<b>' + counts.get(status) + ' 条</b></span>').join('');
  const chart = document.createElement('figure');
  chart.className = 'qi-price-chart';
  chart.setAttribute('aria-label', scope + '记录的价格类型与来源分布');
  const choices = groups.map(({group,first}) =>
    '<option>第 ' + group.number + ' 组 · ' + esc(first.product_name) + ' · ' + group.count + ' 条</option>');
  const byYear = new Set(records.map(r => r.year)).size > 1;
  if (byYear) choices.push('<option>按年份看记录</option>');
  choices.push('<option>按供应商看记录</option>');
  chart.innerHTML = '<div class="pc-frame"><div class="pc-summary">' +
    '<div class="pc-dial"><svg viewBox="0 0 120 120" fill="none" aria-hidden="true">' +
    '<circle cx="60" cy="60" r="55" stroke="currentColor" pathLength="120" stroke-dasharray=".4 1.6" stroke-width="4"/>' +
    '<g stroke-width="10" transform="rotate(-90 60 60)">' + arcs.join('') + '</g></svg>' +
    '<b>' + records.length + '</b><span>' + scope + '记录</span></div>' +
    '<div class="pc-key">' + legend + '</div></div>' +
    '<div class="pc-board"><div class="pc-head"><strong></strong>' +
    '<select aria-label="图表分组">' + choices.join('') + '</select></div>' +
    '<div class="pc-plot" role="group" aria-label="用方向键逐笔查看，按回车核对凭证"></div>' +
    '<div class="pc-tip"></div></div></div>';

  const select = chart.querySelector('select');
  const plot = chart.querySelector('.pc-plot');
  const tip = chart.querySelector('.pc-tip');
  select.hidden = choices.length < 2;
  const title = ({c,supplier,status}) => [
    supplier, c.quote_date?.slice(0,10), c.product_name, status,
    Number.isFinite(c.unit_price) ? price.format(c.unit_price) + ' ' + (c.currency || '币种未知') + (c.unit ? '/' + c.unit : '') : '',
  ].filter(Boolean).join(' · ');
  const source = (row, content) => '<button type="button" data-src="' + row.i + '" style="--tone:' +
    color(row.status) + '" aria-label="' + esc(title(row)) + ' · 核对来源 ' + (row.i + 1) + '">' + content + '</button>';

  function render() {
    const selected = groups[select.selectedIndex];
    const year = byYear && select.selectedIndex === groups.length;
    chart.querySelector('.pc-head strong').textContent = selected ? '同组单价对比' : year ? '年度记录分布' : '供应商记录分布';
    plot.classList.toggle('pc-prices', !!selected);
    if (selected) {
      const { group, batch, first } = selected;
      const detail = [first.spec, group.status, first.currency + '/' + first.unit, first.tax_included ? '含税' : '未税'];
      plot.innerHTML = '<div class="pc-caption">' + esc(detail.join(' · ')) + '</div>' +
        batch.map(row => {
          const delta = (row.c.unit_price / group.min - 1) * 100;
          const relative = delta === 0 ? '组内最低' : delta < .05 ? '差&lt;0.1%' : '+' + delta.toFixed(1) + '%';
          return source(row,
            '<span>' + esc(row.supplier) + '</span><time>' + esc(row.c.quote_date?.slice(0,10) || '日期不详') + '</time>' +
            '<i><b style="width:' + (100 * row.c.unit_price / group.max) + '%"></b></i>' +
            '<strong>' + price.format(row.c.unit_price) + '</strong><small>' + relative + '</small>');
        }).join('');
    } else {
      const buckets = new Map();
      for (const row of records) {
        const key = year ? row.year : row.supplier;
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(row);
      }
      const rows = [...buckets].sort(([a,x], [b,y]) => year ? a.localeCompare(b, 'en') : y.length - x.length);
      const peak = Math.max(...rows.map(([,items]) => items.length));
      plot.innerHTML = rows.map(([label,items]) =>
        '<div class="pc-row"><span title="' + esc(label) + '">' + esc(label) + '</span>' +
        '<div style="--peak:' + peak + '">' +
        items.sort((a,b) => statuses.indexOf(a.status) - statuses.indexOf(b.status))
          .map(row => source(row, '<i></i>')).join('') +
        '</div><b>' + items.length + ' 条</b></div>').join('');
    }
    plot.scrollTop = 0;
    mark(plot);
    plot.querySelectorAll('button').forEach((button, i) => { button.tabIndex = i ? -1 : 0; });
    hint();
  }
  function hint(button) {
    const row = records[button?.dataset.src];
    tip.textContent = row ? title(row) + ' · 点击核对凭证' :
      scope + ' ' + records.length + ' 条' + total + (select.selectedIndex < groups.length
        ? ' · 仅展示本页完整组，百分比相对组内最低价。点击查凭证。' : ' · 每格一条，点击查凭证');
    const series = statuses.indexOf(row?.status);
    chart.querySelectorAll('.pc-dial g circle').forEach((arc, i) => arc.classList.toggle('active', i === series));
  }
  select.addEventListener('change', render);
  plot.addEventListener('pointerover', e => hint(e.target.closest('button')));
  plot.addEventListener('pointerleave', () => hint(plot.querySelector(':focus-visible')));
  // Treat the plot as a single tab stop even when there are 24 citations.
  plot.addEventListener('focusin', e => {
    if (e.target === plot) return;
    plot.querySelector('button[tabindex="0"]').tabIndex = -1;
    e.target.tabIndex = 0;
    hint(e.target);
  });
  plot.addEventListener('keydown', e => {
    if (e.altKey || e.metaKey || e.ctrlKey || e.shiftKey) return;
    const marks = [...plot.querySelectorAll('button')];
    const i = marks.indexOf(e.target);
    const next = { ArrowLeft:i - 1, ArrowUp:i - 1, ArrowRight:i + 1, ArrowDown:i + 1, Home:0, End:marks.length - 1 };
    if (!Object.hasOwn(next, e.key)) return;
    e.preventDefault();
    marks[next[e.key]]?.focus();
  });
  plot.addEventListener('focusout', () => hint());
  render();
  // Keep the original conclusion first, including on a narrow screen.
  const table = copy.querySelector('.md-table-wrap');
  if (table) table.before(chart);
  else copy.append(chart);
}
