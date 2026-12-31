'use strict';

// The ray-traced head has 40 poses in an 8 x 5 grid. Poses 0–8 tilt up
// from the editor, 8–39 pan from -38° to +24°. The chassis stays fixed.
// All coordinates below are in model units, with two texels per unit.
function createQuoteAssistant(button) {
  const canvas = button.querySelector('canvas');
  const still = button.querySelector('img');
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const sheet = new Image();
  let running = false, ready = false, frame, last = 0, time = 0;
  let pose = 16, speed = 0, lift = 0, attention = 0;
  let point, trackUntil = 0, trackedPose = 16;
  let greeting = false, typing = false, busy = false, focusTime = -Infinity;

  function target() {
    if (greeting) return 30;
    if (busy) return 17 + 12 * Math.sin(time * 3.4);
    if (typing) return 1;
    if (point) {
      const box = button.getBoundingClientRect();
      const dx = (point.x - box.left) / box.width - .5;
      const dy = (point.y - box.top) / box.height - .5;
      trackedPose = Math.max(0, Math.min(39, 30 + 15 * Math.atan(dx) - 9 * Math.max(0, Math.min(1, dy))));
      point = null;
    }
    if (time < trackUntil) return trackedPose;
    // Hold each bearing briefly before the motor reverses.
    const phase = time % 9;
    if (phase < .64) return 30;
    if (phase < 3.7) return 14;
    if (phase < 4.8) return 24;
    if (phase < 6) return 32;
    return 17;
  }

  function scan(intensity) {
    // Project a short fan of light onto the rail, never across the text.
    const origin = ctx.getTransform();
    const x = origin.e / 2, y = origin.f / 2;
    const spot = 49 + 21 * Math.cos(time * 3.4);
    ctx.save();
    ctx.setTransform(2, 0, 0, 2, 0, 0);
    ctx.globalAlpha = intensity;
    const beam = ctx.createLinearGradient(x, y, spot, 85);
    beam.addColorStop(0, '#a3faffbf');
    beam.addColorStop(.5, '#2dbcff22');
    beam.addColorStop(1, '#37cbff5c');
    ctx.fillStyle = beam;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(spot - 17, 86);
    ctx.lineTo(spot + 17, 86);
    ctx.fill();
    const line = ctx.createLinearGradient(spot - 24, 0, spot + 24, 0);
    line.addColorStop(0, '#1eb9ff00');
    line.addColorStop(.5, '#adffff');
    line.addColorStop(1, '#1eb9ff00');
    ctx.fillStyle = line;
    ctx.fillRect(spot - 24, 84, 48, 2);
    ctx.restore();
  }

  function draw(dt) {
    const goal = target();
    // Damped servo with a travel limit and a short, controlled overshoot.
    speed += ((goal - pose) * 155 - speed * 21) * dt;
    pose = Math.min(39, Math.max(0, pose + speed * dt));
    attention += ((greeting ? 1 : 0) - attention) * dt * 9;
    lift += ((typing ? -2 : 3 * attention) - lift) * dt * 10;
    const index = Math.round(pose);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    ctx.setTransform(2, 0, 0, 2, 156, 0);
    ctx.drawImage(sheet, 0, 800, 192, 92, 4, 47, 96, 46);
    ctx.translate(52, 40 - lift);
    ctx.rotate(-speed * .0005);
    ctx.drawImage(sheet, index % 8 * 176, Math.floor(index / 8) * 160, 176, 160, -44, -40, 88, 80);

    // Project the offset lens through the same two axes as the model.
    const yaw = Math.max(-38, 2 * index - 54) * Math.PI / 180;
    const tilt = (4 + Math.max(0, 8 - index) * 2) * Math.PI / 180;
    const lensX = 33.5 * Math.sin(yaw) - 5.7 * Math.cos(yaw);
    const depth = 33.5 * Math.cos(yaw) + 5.7 * Math.sin(yaw);
    ctx.translate(lensX, depth * Math.sin(tilt) - .3 * Math.cos(tilt));
    const pulse = .5 + .5 * Math.cos(time * (busy ? 10 : 3));
    const light = ctx.createRadialGradient(0, 0, 0, 0, 0, 16);
    light.addColorStop(0, '#d5ffff');
    light.addColorStop(.22, '#33ceff98');
    light.addColorStop(1, '#008cff00');
    const age = time - focusTime;
    if (!greeting && (busy || (typing && age < 1.6))) {
      scan(busy ? .9 : Math.sin(age * Math.PI / 1.6));
    }
    ctx.globalCompositeOperation = 'lighter';
    ctx.globalAlpha = .22 + pulse * .28 + .46 * attention + (busy ? .2 : 0);
    ctx.fillStyle = light;
    ctx.fillRect(-16, -16, 32, 32);
    ctx.scale(1.35 + attention, .065);
    ctx.fillRect(-16, -16, 32, 32);
    ctx.restore();
  }

  function tick(now) {
    if (!last || now - last >= 30) {
      const dt = last ? Math.min(.05, (now - last) / 1000) : 0;
      last = now;
      time += dt;
      draw(dt);
    }
    frame = requestAnimationFrame(tick);
  }

  function sync() {
    cancelAnimationFrame(frame);
    last = 0;
    canvas.hidden = !ready || !running;
    still.hidden = !canvas.hidden;
    if (!canvas.hidden) tick(performance.now());
  }
  sheet.onload = () => {
    ready = true;
    sync();
  };
  return {
    update(state) {
      if (state.typing && !typing) focusTime = time;
      ({ greeting, typing, busy } = state);
      if (state.running === running) return;
      running = state.running;
      if (running && !sheet.src) sheet.src = '/static/assets/assistant.webp';
      point = null;
      trackUntil = 0;
      sync();
    },
    lookAt(x, y) {
      if (!running) return;
      point = { x, y };
      trackUntil = time + 1.8;
    },
  };
}
