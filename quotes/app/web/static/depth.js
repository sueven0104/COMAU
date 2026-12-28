'use strict';

// All views, including dynamically inserted results. Keep the native click,
// focus and keyboard actions synchronous. Compose with the local hover pose.
(() => {
  if (!Element.prototype.animate) return;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const presses = new Map();
  reduced.addEventListener('change', () => {
    if (reduced.matches) presses.forEach(animation => animation.cancel());
  });

  document.addEventListener('click', event => {
    if (reduced.matches || document.hidden || !(event.target instanceof Element)) return;
    const control = event.target.closest('button, summary, a.btn, [role="button"], #maskToggle');
    if (!control || control.matches(':disabled, [aria-disabled="true"], .dist-seg')) return;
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
