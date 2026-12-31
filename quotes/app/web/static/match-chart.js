'use strict';

function matchShare(value,total) {
  if (!total) return '—';
  const pct = 100 * value / total;
  if (pct > 0 && pct < .1) return '<0.1%';
  if (pct > 99.9 && pct < 100) return '>99.9%';
  return Number(pct.toFixed(1)) + '%';
}

// Each coloured cell represents one original line, including multi-currency lines.
// The ring always uses the whole batch. Only the detail table is filtered.
window.renderMatchChart = function (container, results, tiers, onSelect) {
  const total = results.length;
  const pageSize = 40;
  const legend = container.parentElement.querySelectorAll('#resultStats [data-tier]');
  const groups = new Map(tiers.map(t => [t.name, { ...t, count: 0 }]));
  results.forEach(row => {
    const group = groups.get(row.tier);
    if (group) group.count++;
  });
  container.innerHTML = `
    <div class="match-dial">
      <svg viewBox="-70 -70 140 140" fill="none" aria-hidden="true">
        <circle r="61" pathLength="100" stroke-dasharray=".23 .77" stroke-width="4"/>
        <circle r="61" pathLength="100" stroke-dasharray=".38 9.62" stroke-width="7"/>
        <circle r="49" stroke-width="12"/>
        <circle r="40"/>
        <g class="match-sectors"></g>
        <defs>
          <linearGradient id="match-shine" x1="0" y1="0" x2=".84" y2="1">
            <stop stop-color="white" stop-opacity=".34"/>
            <stop offset=".54" stop-color="white" stop-opacity="0"/>
            <stop offset="1" stop-color="var(--violet)" stop-opacity=".23"/>
          </linearGradient>
        </defs>
        <circle r="49" stroke-width="12" stroke="url(#match-shine)" pointer-events="none"/>
      </svg>
      <div class="match-reading"><strong></strong><span></span></div>
    </div>
    <div class="match-sequence" role="group" aria-label="按清单原顺序定位匹配行">
      <div class="match-key">
        <b>清单行序</b><span></span>
        <div class="match-paging">
          <button type="button" aria-label="上一组清单行">‹</button>
          <output></output>
          <button type="button" aria-label="下一组清单行">›</button>
        </div>
      </div>
      <div class="match-cells"></div>
    </div>`;
  const get = selector => container.querySelector(selector);
  const cells = get('.match-cells');
  const hint = get('.match-key span');
  const pager = get('.match-paging');
  const [prev, next] = pager.querySelectorAll('button');
  const sectors = get('.match-sectors');
  let page = 0, selected;

  function preview(tier, line) {
    const group = groups.get(tier) || groups.get(tiers[0].name);
    get('.match-reading span').textContent = group.name;
    get('.match-reading strong').textContent = matchShare(group.count,total);
    hint.textContent = line || (total ? '点选色格定位明细' : '暂无清单行');
    for (const arc of sectors.children) {
      arc.classList.toggle('is-muted', groups.has(tier) && arc !== group.arc);
      arc.classList.toggle('is-lit', groups.has(tier) && arc === group.arc);
    }
    for (const button of legend) button.classList.toggle('is-preview', button.dataset.tier === tier);
    for (const cell of cells.children) {
      cell.classList.toggle('is-muted', groups.has(tier) && results[cell.dataset.index].tier !== tier);
    }
  }
  function link(element, name, label) {
    element.onpointerenter = element.onfocus = () => preview(name, label);
    element.onpointerleave = element.onblur = () => preview(selected);
  }
  for (const button of legend) link(button, button.dataset.tier);

  // Hundredth marks stay fixed. The actual arc lengths are never rounded.
  let angle = -90;
  for (const group of groups.values()) {
    if (!group.count) continue;
    const span = 360 * group.count / total;
    const arc = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    arc.setAttribute('r', '49');
    arc.setAttribute('pathLength', '360');
    arc.setAttribute('stroke-dasharray', span + ' 360');
    arc.setAttribute('transform', 'rotate(' + angle + ')');
    arc.setAttribute('class', group.key);
    arc.onclick = () => onSelect(selected === group.name ? '全部' : group.name);
    link(arc, group.name);
    sectors.append(arc);
    group.arc = arc;
    angle += span;
  }

  function drawPage(n) {
    page = n;
    const start = n * pageSize;
    const end = Math.min(total, start + pageSize);
    pager.hidden = total <= pageSize;
    prev.disabled = start === 0;
    next.disabled = end === total;
    get('output').textContent = total ? (start + 1) + '–' + end + ' / ' + total : '';
    cells.replaceChildren();
    // Balance the last row without disturbing original line order at any size.
    const length = Math.max(1, end - start);
    for (const limit of [40, 20, 10]) {
      cells.style.setProperty('--cols-' + limit, Math.ceil(length / Math.ceil(length / limit)));
    }
    for (let i = start; i < end; i++) {
      const row = results[i];
      const address = row.target || '第 ' + (row.row_index ?? i + 1) + ' 行';
      const label = [row.sheet, address, row.tier, row.product].filter(Boolean).join(' · ');
      const cell = document.createElement('button');
      cell.type = 'button';
      cell.className = groups.get(row.tier)?.key || '';
      cell.dataset.index = i;
      cell.tabIndex = i === start ? 0 : -1;
      cell.style.setProperty('--delay', (i - start) * 8 + 'ms');
      cell.setAttribute('aria-label', '定位 ' + label);
      link(cell, row.tier, label);
      cell.onclick = () => {
        selected = row.tier;  // Preserve this page when the filter echoes back.
        onSelect(selected, i);
      };
      cells.append(cell);
    }
    preview(selected);
  }
  // A single tab stop per strip. Arrow keys follow the actual responsive grid.
  cells.onkeydown = event => {
    const i = Number(event.target.dataset.index);
    const columns = getComputedStyle(cells).gridTemplateColumns.split(' ').length;
    const target = { ArrowLeft:i-1, ArrowRight:i+1, ArrowUp:i-columns, ArrowDown:i+columns,
      Home:0, End:total-1 }[event.key];
    if (typeof target !== 'number') return;
    event.preventDefault();
    if (target < 0 || target >= total) return;
    event.target.tabIndex = -1;
    const destination = Math.floor(target / pageSize);
    if (destination !== page) {
      drawPage(destination);
      cells.firstChild.tabIndex = -1;
    }
    const cell = cells.children[target % pageSize];
    cell.tabIndex = 0;
    cell.focus();
  };
  prev.onclick = () => drawPage(page - 1);
  next.onclick = () => drawPage(page + 1);
  drawPage(0);
  return tier => {
    const first = results.findIndex(row => row.tier === tier);
    const current = Math.floor(Math.max(0, first) / pageSize);
    if (selected !== tier && current !== page) drawPage(current);
    selected = tier;
    preview(selected);
  };
};
