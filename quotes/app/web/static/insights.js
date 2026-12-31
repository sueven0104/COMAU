'use strict';

// Charts read the existing category aggregates and the scoped coverage endpoint.
// Names are always assigned as text. Only numeric geometry is interpolated in SVG.
const QuoteCharts = (() => {
  const fmt = new Intl.NumberFormat('zh-CN');
  const count = n => n == null ? '—' : fmt.format(n);
  const node = (tag, cls, text) => {
    const el = document.createElement(tag);
    el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  };
  const button = (cls, text, title) => {
    const el = node('button', cls, text);
    el.type = 'button';
    el.title = title;
    el.setAttribute('aria-label', title);
    return el;
  };

  // The skyline is a second pointer target for the ranked category buttons.
  // The same controls handle the keyboard, current scope and toggling off.
  function skyline(host, list) {
    const tall = host.id === 'categoryPlot' ? matchMedia('(min-width:1021px) and (min-height:1010px)') : null;
    const id = host.id;
    let rows = [], chosen, buttons = [];
    const sky = host.querySelector('.qi-skyline');
    function highlight(i) {
      sky.querySelectorAll('[data-column]').forEach((col, j) => {
        col.classList.toggle('inspecting', i === j);
        col.classList.toggle('chosen', rows[j].name === chosen);
        buttons[j]?.classList.toggle('inspecting', i === j);
      });
    }
    function draw() {
      const visible = rows.slice(0, tall?.matches ? 8 : 5);
      const peak = Math.max(0, ...visible.map(row => row.count || 0));
      const empty = visible.length < 2 || !peak || visible.some(row => !Number.isFinite(row.count));
      host.classList.toggle('has-skyline', !empty);
      if (empty) return sky.replaceChildren();
      const dense = visible.length > 5;
      const positions = dense
        ? [[126,123],[85,143],[167,143],[44,163],[126,163],[208,163],[85,183],[167,183]]
        : [[73,135],[179,135],[126,160],[73,185],[179,185]];
      const w = dense ? 35 : 45, d = w * .45;
      const tile = 'M-' + w + ' 0 0 -' + d + ' ' + w + ' 0 0 ' + d + 'Z';
      const grid = Array.from({length:13}, (_, i) => {
        const y = 19 + i * 23;
        return `M-4 ${y - 58}l260 116 M-4 ${y + 58}l260 -116`;
      }).join(' ');
      const blocks = visible.map(({count:n}, i) => {
        const [x,y] = positions[i], h = n * 103 / peak;
        const digits = count(n);
        return `<g transform="translate(${x} ${y})" data-column="${i}" style="--lag:${i*52}ms">
          <path class="block-floor" d="${tile}" transform="scale(1.13)"/>
          <g class="block-lift">
            <path class="block-left" d="M-${w} 0 0 ${d}v-${h}l-${w} -${d}Z"/>
            <path class="block-right" d="M${w} 0 0 ${d}v-${h}l${w} -${d}Z"/>
            <path fill="url(#${id}-shade)" d="M-${w} 0 0 ${d} ${w} 0v-${h}L0 ${d-h} -${w} -${h}Z"/>
            <path fill="url(#${id}-glass)" d="M-${w} 0 0 ${d} ${w} 0v-${h}L0 ${d-h} -${w} -${h}Z"/>
            <g transform="translate(0 ${-h})">
              <path class="block-ray" fill="url(#${id}-ray)" d="M-${w} 0V-40H${w}V0L0 ${d}Z"/>
              <path class="block-top" d="${tile}"/>
              <path d="${tile}" transform="scale(.86)" fill="none" stroke="white" opacity=".46"/>
              <text y="1" dy=".32em" text-anchor="middle" font-size="${dense?15:17}"
                ${digits.length>4?'textLength="'+(w*1.5)+'" lengthAdjust="spacingAndGlyphs"':''}>${digits}</text>
            </g>
          </g>
        </g>`;
      }).join('');
      sky.innerHTML = `<svg viewBox="0 0 252 222" focusable="false">
        <defs>
          <pattern id="${id}-glass" width="8" height="7" patternUnits="userSpaceOnUse">
            <rect x="1" y="1" width="5.5" height="3.6" rx=".7" fill="white" opacity=".22"/>
          </pattern>
          <linearGradient id="${id}-shade" x2="0" y2="1">
            <stop stop-color="white" stop-opacity=".28"/><stop offset="1" stop-color="#111456" stop-opacity=".55"/>
          </linearGradient>
          <linearGradient id="${id}-ray" x2="0" y2="1">
            <stop stop-color="var(--viz-aqua)" stop-opacity="0"/><stop offset="1" stop-color="var(--viz-aqua)" stop-opacity=".65"/>
          </linearGradient>
        </defs>
        <path class="block-grid" d="${grid}"/>
        ${blocks}
      </svg>`;
      sky.querySelectorAll('[data-column]').forEach((col,i) => {
        const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
        title.textContent = rows[i].name + ' · ' + count(rows[i].count) + ' 条';
        col.prepend(title);
      });
      highlight(-1);
    }
    const inspect = e => {
      const col = e.target.closest('[data-column]');
      highlight(col ? Number(col.dataset.column) : buttons.indexOf(e.target.closest('button')));
    };
    host.addEventListener('pointerover', inspect);
    host.addEventListener('focusin', inspect);
    host.addEventListener('pointerleave', () => highlight(-1));
    host.addEventListener('focusout', () => highlight(-1));
    sky.addEventListener('click', e => {
      const col = e.target.closest('[data-column]');
      if (col) buttons[Number(col.dataset.column)]?.click();
    });
    if (tall) tall.addEventListener('change', draw);
    return (items, selection) => {
      chosen = selection;
      if (items) {
        rows = items;
        buttons = [...list.querySelectorAll('button')];
        draw();
      } else highlight(-1);
    };
  }

  // The stack uses the raw counts. A missing year breaks the total line.
  function years(host, data, initial) {
    const rows = data.years;
    if (!rows.length) {
      host.replaceChildren(node('p', 'plot-empty', data.quote + data.sap ? '暂无已知年份的记录' : '暂无记录'));
      return;
    }
    const peak = Math.max(1, ...rows.map(r => r.quote + r.sap));
    const unit = 10 ** Math.floor(Math.log10(peak / 4));
    const step = Math.max(1, Math.ceil(peak / 4 / unit) * unit);
    const max = step * 4;
    const legend = node('div','year-key');
    const labels = ['年', '报价', 'SAP', '合计'];
    const values = labels.map((label,i) => {
      const item = node('span','series-' + i);
      const b = node('b','');
      if (i) item.append(label, b);
      else item.append(b, label);
      legend.append(item);
      return b;
    });
    const scroll = node('div','year-scroll');
    const plot = node('div','year-bars');
    plot.style.minWidth = (rows.length * 41) + 'px';
    for (let i = 0; i <= 4; ++i) {
      const tick = node('span','year-tick',count(i * step));
      tick.style.bottom = i * 25 + '%';
      plot.append(tick);
    }
    // X coordinates are centered over the corresponding HTML controls.
    let path = '';
    const buttons = rows.map(({year,quote,sap}, i) => {
      const total = quote + sap;
      const x = 100 * (i + .5) / rows.length, y = 100 * (1 - total / max);
      path += (rows[i - 1]?.year === year - 1 ? 'L' : 'M') + x + ' ' + y;
      const b = button('year-bin', '', year + ' 年 · 报价 ' + count(quote) + ' 条，SAP ' + count(sap) + ' 行，合计 ' + count(total));
      b.dataset.year = year;
      b.style.setProperty('--rise', Math.min(300, i * 45) + 'ms');
      b.style.setProperty('--high', (100 - y) + '%');
      const stack = node('span','year-stack');
      const base = node('i','');
      base.style.height = 100 * quote / (total || 1) + '%';
      stack.append(base);
      b.append(stack, node('span', 'year-label', year));
      plot.append(b);
      return b;
    });
    plot.insertAdjacentHTML('beforeend', `<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      <path d="${path}" vector-effect="non-scaling-stroke"/>
    </svg>`);
    scroll.append(plot);
    host.replaceChildren(legend, scroll);
    const table = host.parentElement?.querySelector('.qi-years');
    const activate = i => {
      const row = rows[i];
      [row.year, count(row.quote), count(row.sap), count(row.quote+row.sap)].forEach((v,j) => values[j].textContent = v);
      buttons.forEach((b,j) => {
        b.setAttribute('aria-pressed', String(i === j));
        b.tabIndex = i === j ? 0 : -1;
      });
      table?.querySelectorAll('tbody tr').forEach(tr => tr.classList.toggle('qi-focus-year', tr.cells[0].textContent === String(row.year)));
    };
    buttons.forEach((b,i) => {
      b.onclick = b.onfocus = b.onpointerenter = () => activate(i);
      b.onkeydown = e => {
        const to = {ArrowLeft:i-1, ArrowRight:i+1, Home:0, End:rows.length-1}[e.key];
        if (to == null) return;
        e.preventDefault();
        buttons[to]?.focus();
      };
    });
    const target = rows.findIndex(r => String(r.year) === initial);
    const index = target < 0 ? rows.length-1 : target;
    activate(index);
    const active = buttons[index];
    scroll.scrollLeft = active.offsetLeft + plot.offsetLeft - (scroll.clientWidth - active.offsetWidth)/2;
  }

  function library(host, api) {
    const body = host.querySelector('.heat-body');
    const pages = host.querySelector('.plot-paging');
    const title = host.querySelector('.history-scope');
    const plot = host.querySelector('.year-plot');
    const reset = host.querySelector('.plot-reset');
    const height = 6;
    let width = 7;
    let meta, project, category, pending, x = 0, y = 0;
    const label = c => meta.category_labels?.[c] || c;
    // Project counts include SAP lines assigned to a WBS. File dates and
    // the separate file search do not determine the year of a quote.
    async function inspect(p, c) {
      project = p;
      category = c;
      reset.hidden = !p;
      const scope = p ? p + ' · ' + label(c) : '全部项目与品类';
      title.textContent = scope;
      for (const b of body.querySelectorAll('.heat-cell')) {
        b.setAttribute('aria-pressed', String(meta.projects[b.dataset.row] === p &&
          meta.category_stats[b.dataset.col].name === c));
      }
      pending?.abort();
      const request = pending = new AbortController();
      const params = new URLSearchParams(p ? {project:p,category:c} : {});
      plot.setAttribute('aria-busy','true');
      plot.replaceChildren(node('p','plot-empty','正在统计年度记录…'));
      try {
        const result = await api('/api/coverage?' + params, {signal:request.signal});
        if (request.signal.aborted) return;
        const missing = result.quote + result.sap - result.years.reduce((sum,r) => sum + r.quote + r.sap,0);
        title.textContent = scope + ' · ' + count(result.quote + result.sap) + ' 条' +
          (missing > 0 ? '（日期不详 ' + count(missing) + ' 条）' : '');
        years(plot,result);
      } catch {
        if (request.signal.aborted) return;
        const retry = button('plot-reset','重新加载','重新加载年度记录');
        retry.onclick = () => inspect(p,c);
        plot.replaceChildren(node('p','plot-empty','年度统计暂不可用'),retry);
      } finally {
        if (!request.signal.aborted) plot.removeAttribute('aria-busy');
      }
    }
    reset.onclick = () => inspect();
    function pager(text, start, size, total, set) {
      if (total <= size) return;
      const group = node('div','heat-pages');
      for (const dir of [-1,1]) {
        const b = button('heat-step',dir < 0 ? '‹' : '›', (dir < 0 ? '上一组' : '下一组') + text);
        b.disabled = dir < 0 ? start === 0 : start + size >= total;
        b.onclick = () => {
          set(start + dir * size);
          draw();
          const buttons = pages.querySelectorAll('button');
          const same = [...buttons].find(other => other.title === b.title);
          (same.disabled ? same.parentElement.querySelector(':enabled') : same).focus({preventScroll:true});
        };
        if (dir > 0) group.append(node('span','',text + ' ' + (start/size+1) + '/' + Math.ceil(total/size)));
        group.append(b);
      }
      pages.append(group);
    }
    function draw() {
      pages.replaceChildren();
      const cats = meta.category_stats.slice(x,x+width);
      const projects = meta.projects.slice(y,y+height);
      pager('项目',y,height,meta.projects.length,n => y=n);
      pager('品类',x,width,meta.category_stats.length,n => x=n);
      const grid = node('div','heat-grid');
      grid.style.setProperty('--cols',cats.length);
      grid.setAttribute('role','group');
      grid.setAttribute('aria-label','按方向键切换项目和品类，按回车查看年度分布');
      const corner = node('span','heat-axis','记录数');
      grid.append(corner);
      for (const {name} of cats) {
        const text = node('span','heat-label',label(name));
        text.title = name;
        grid.append(text);
      }
      const cells = projects.map(p => cats.map(({name}) => {
        const counts = meta.project_category_counts[p];
        return !counts ? null : (Object.hasOwn(counts,name) ? counts[name] : 0);
      }));
      const peak = Math.max(1, ...cells.flat().filter(Number.isFinite));
      projects.forEach((p,i) => {
        const heading = node('span','heat-label project',p);
        heading.title = p;
        grid.append(heading);
        cells[i].forEach((n,j) => {
          const c = cats[j].name;
          const detail = p + ' · ' + label(c) + ' · ' + count(n) + ' 条';
          const cell = button('heat-cell', count(n), detail + '，查看年度分布');
          cell.dataset.detail = detail;
          cell.dataset.row = y + i;
          cell.dataset.col = x + j;
          cell.setAttribute('aria-pressed',String(project === p && category === c));
          cell.style.setProperty('--heat', Math.round(100 * n / peak) + '%');
          cell.style.setProperty('--rise', (i + j) * 24 + 'ms');
          cell.classList.toggle('strong',n / peak >= .75);
          cell.onclick = () => project === p && category === c ? inspect() : inspect(p,c);
          grid.append(cell);
        });
      });
      const marks = [...grid.querySelectorAll('.heat-cell')];
      function tabStop(cell) {
        for (const b of marks) b.tabIndex = b === cell ? 0 : -1;
      }
      tabStop(grid.querySelector('[aria-pressed=true]') || marks[0]);
      grid.onkeydown = e => {
        const i = marks.indexOf(e.target);
        if (i < 0) return;
        const size = cats.length;
        const to = {ArrowLeft:i-1,ArrowRight:i+1,ArrowUp:i-size,ArrowDown:i+size,Home:0,End:marks.length-1}[e.key];
        if (to == null) return;
        e.preventDefault();
        marks[to]?.focus();
      };
      const scroll = node('div','heat-scroll');
      scroll.append(grid);
      const foot = node('div','heat-foot');
      const hint = node('span','heat-hint','选格查看年度分布');
      const columns = [...grid.querySelectorAll('.heat-label:not(.project)')];
      const names = [...grid.querySelectorAll('.project')];
      function crosshair(cell) {
        const index = marks.indexOf(cell);
        columns.forEach((el,i) => el.classList.toggle('traced', i === index % cats.length));
        names.forEach((el,i) => el.classList.toggle('traced', i === Math.floor(index / cats.length)));
        hint.textContent = index < 0 ? '选格查看年度分布' : cell.dataset.detail;
      }
      grid.onpointerover = e => crosshair(e.target);
      grid.onpointerleave = () => crosshair(grid.querySelector(':focus-visible'));
      grid.onfocusin = e => { tabStop(e.target); crosshair(e.target); };
      grid.onfocusout = () => crosshair(null);
      const key = node('span','heat-key');
      key.append('0',node('i',''),count(peak) + ' 条');
      foot.append(hint,key);
      body.replaceChildren(scroll,foot);
    }
    // Page by visible columns so the next-page button never skips offscreen cells.
    function fitColumns() {
      if (!body.clientWidth) return;
      const size = Math.max(1, Math.min(7, Math.floor((body.clientWidth - 90) / 59)));
      if (size !== width) {
        width = size;
        x = Math.floor(x / width) * width;
        draw();
      }
    }
    if (window.ResizeObserver) new ResizeObserver(fitColumns).observe(body);
    return next => {
      if (meta === next) return;
      meta = next;
      host.hidden = !meta.projects?.length || !meta.category_stats?.length || !meta.project_category_counts;
      if (host.hidden) { pending?.abort(); return; }
      if (x >= meta.category_stats.length) x = 0;
      if (y >= meta.projects.length) y = 0;
      if (!meta.projects.includes(project) || !meta.category_stats.some(c => c.name === category)) project = category = undefined;
      draw();
      inspect(project,category);
    };
  }

  return {skyline, years, library};
})();
