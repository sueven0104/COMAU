'use strict';

// All views, including dynamically inserted results. Keep the native click,
// focus and keyboard actions synchronous. Compose with the local hover pose.
(() => {
  const root = document.documentElement;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const plain = matchMedia('(forced-colors: active), (prefers-contrast: more), (prefers-reduced-transparency: reduce), print');
  const fine = matchMedia('(hover: hover) and (pointer: fine)');

  function syncAmbient() {
    const disabled = reduced.matches || plain.matches || document.hidden;
    root.dataset.ambient = disabled ? 'off' : 'on';
    if (disabled) dismissPortal();
  }
  document.addEventListener('visibilitychange', syncAmbient);
  reduced.addEventListener('change', syncAmbient);
  plain.addEventListener('change', syncAmbient);

  // 仅跨模块时映射目标图标。装饰层不接收焦点或点击，切页与数据请求同步执行。
  let portal;
  function dismissPortal() {
    portal?.remove();
    portal = null;
  }
  syncAmbient();
  window.addEventListener('qi-view-change', () => {
    dismissPortal();
    if (root.dataset.ambient === 'off') return;
    const tab = document.querySelector('.nav-btn.active');
    portal = document.createElement('div');
    portal.className = 'module-portal';
    portal.setAttribute('aria-hidden', 'true');
    const face = document.createElement('span');
    face.append(tab.querySelector('svg').cloneNode(true), tab.textContent);
    portal.append(document.getElementById('portalArt').content.cloneNode(true), face);
    portal.style.top = document.querySelector('.topbar').getBoundingClientRect().bottom + 'px';
    portal.addEventListener('animationend', event => {
      if (event.target === portal && !event.pseudoElement) dismissPortal();
    });
    document.body.append(portal);
  });
  for (const type of ['pointerdown', 'keydown', 'wheel', 'resize']) {
    window.addEventListener(type, dismissPortal, { capture:true, passive:true });
  }

  // 背景光和控件反光共用一次指针采样，触屏不触发。
  const grid = document.querySelector('.veil-grid');
  let frame;
  document.addEventListener('pointermove', e => {
    if (!fine.matches || root.dataset.ambient === 'off' || e.pointerType === 'touch') return;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      if (root.dataset.ambient === 'off') return;
      grid.style.setProperty('--mx', e.clientX + 'px');
      grid.style.setProperty('--my', e.clientY + 'px');
      const key = e.target.closest('.btn, .sample-list span, .qiref-projs button, .fchip, .dropzone');
      if (!key) return;
      const box = key.getBoundingClientRect();
      key.style.setProperty('--light-x', (e.clientX - box.left) + 'px');
      key.style.setProperty('--light-y', (e.clientY - box.top) + 'px');
    });
  }, { passive:true });

  if (!Element.prototype.animate) return;
  const presses = new Map();
  reduced.addEventListener('change', () => {
    if (reduced.matches) presses.forEach(animation => animation.cancel());
  });

  document.addEventListener('click', event => {
    if (reduced.matches || document.hidden || !(event.target instanceof Element)) return;
    const control = event.target.closest('button, summary, a.btn, [role="button"], #maskToggle');
    if (!control || control.matches(':disabled, [aria-disabled="true"], .dist-seg, .brand, .nav-btn')) return;
    const face = control.id === 'maskToggle' ? control.nextElementSibling : control;
    const rect = face.getBoundingClientRect();
    if (!rect.width || !rect.height) return;

    // Tilt the pressed edge away from the viewer. Limit travel on wide rows.
    const x = event.detail && face === control ? (event.clientX - rect.left) / rect.width - .5 : 0;
    const y = event.detail && face === control ? (event.clientY - rect.top) / rect.height - .5 : 0;
    const pitch = (4 - 13 * y) * Math.min(1, 70 / rect.height);
    const yaw = 17 * x * Math.min(1, 140 / rect.width);
    const travel = Math.min(1, 200 / rect.width);
    const pose = amount => `perspective(580px) translateZ(${-16 * amount * travel}px) rotateX(${pitch * amount}deg) rotateY(${yaw * amount}deg)`;
    presses.get(face)?.cancel();
    const animation = face.animate([
      { transform: pose(0), easing: 'ease-out' },
      { transform: pose(1), offset: .24, easing: 'cubic-bezier(.2,.75,.3,1)' },
      { transform: pose(-.22), offset: .72, easing: 'ease-in-out' },
      { transform: pose(0) },
    ], { duration: 290, composite: 'add' });
    presses.set(face, animation);
    animation.onfinish = animation.oncancel = () => {
      if (presses.get(face) === animation) presses.delete(face);
    };
  }, { capture: true, passive: true });
})();
