/* Neon backdrop — the shared background of the home-server apps (Mission Control, Training, Reader).
 *
 * A vector-arcade look: a glowing spring grid that warps around your finger/cursor, ripples when you
 * scroll and when shapes burst; a few neon outline shapes drifting and spinning; spark particles; colours
 * slowly cycling. Additive blending gives the bloom. Sits behind the glass cards, deliberately dim.
 *
 * Usage: <canvas id="backdrop"></canvas><script src="backdrop.js" defer></script>
 * Respects prefers-reduced-motion (one still frame), pauses when the tab is hidden, lighter on phones.
 */
(() => {
  const cv = document.getElementById('backdrop');
  if (!cv || !cv.getContext) return;
  document.body.classList.add('neon');
  const ctx = cv.getContext('2d');
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const phone = matchMedia('(max-width: 760px)').matches || navigator.maxTouchPoints > 1;
  const DPR = Math.min(window.devicePixelRatio || 1, phone ? 1.5 : 1.75);
  const FRAME = 1000 / (phone ? 30 : 50);
  let W = 0, H = 0, cols = 0, rows = 0, gap = phone ? 46 : 52;
  let pts = [];               // grid points: {x, y, ox, oy, vx, vy}
  const shapes = [], sparks = [], waves = [];
  const pointer = { x: -1e4, y: -1e4, on: false };
  let hue = 195, last = 0, lastScroll = window.scrollY, raf = 0;

  // ---- grid ------------------------------------------------------------------------------------
  function build() {
    W = innerWidth; H = innerHeight;
    cv.width = W * DPR; cv.height = H * DPR; cv.style.width = W + 'px'; cv.style.height = H + 'px';
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    cols = Math.ceil(W / gap) + 3; rows = Math.ceil(H / gap) + 3;
    const offX = (W - (cols - 1) * gap) / 2, offY = (H - (rows - 1) * gap) / 2;
    pts = [];
    for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
      const x = offX + i * gap, y = offY + j * gap;
      pts.push({ x, y, ox: x, oy: y, vx: 0, vy: 0 });
    }
  }
  const P = (i, j) => pts[j * cols + i];

  function impulse(x, y, strength, radius) {   // push points away from (x, y)
    for (const p of pts) {
      const dx = p.x - x, dy = p.y - y, d2 = dx * dx + dy * dy;
      if (d2 < radius * radius && d2 > 1) {
        const d = Math.sqrt(d2), f = strength * (1 - d / radius) / d;
        p.vx += dx * f; p.vy += dy * f;
      }
    }
  }

  function stepGrid() {
    const K = 0.028, NEIGH = 0.06, DAMP = 0.9;
    for (let j = 1; j < rows - 1; j++) for (let i = 1; i < cols - 1; i++) {
      const p = P(i, j);
      // spring home + pull towards the average of the 4 neighbours (makes waves travel)
      const ax = (P(i - 1, j).x + P(i + 1, j).x + P(i, j - 1).x + P(i, j + 1).x) / 4;
      const ay = (P(i - 1, j).y + P(i + 1, j).y + P(i, j - 1).y + P(i, j + 1).y) / 4;
      p.vx += (p.ox - p.x) * K + (ax - p.x) * NEIGH;
      p.vy += (p.oy - p.y) * K + (ay - p.y) * NEIGH;
      if (pointer.on) {   // a soft gravity well under the finger/cursor
        const dx = pointer.x - p.x, dy = pointer.y - p.y, d2 = dx * dx + dy * dy;
        if (d2 < 32000) { const f = 0.9 / (d2 / 900 + 6); p.vx += dx * f * 0.05; p.vy += dy * f * 0.05; }
      }
      p.vx *= DAMP; p.vy *= DAMP; p.x += p.vx; p.y += p.vy;
    }
  }

  function drawGrid() {
    ctx.lineCap = 'round';
    for (const major of [false, true]) {
      ctx.beginPath();
      for (let j = 0; j < rows; j++) {
        if ((j % 4 === 0) !== major) continue;
        for (let i = 0; i < cols; i++) { const p = P(i, j); i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y); }
      }
      for (let i = 0; i < cols; i++) {
        if ((i % 4 === 0) !== major) continue;
        for (let j = 0; j < rows; j++) { const p = P(i, j); j ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y); }
      }
      if (major) {   // cheap bloom: a wide faint pass under the thin bright one
        ctx.strokeStyle = `hsla(${hue}, 100%, 60%, 0.07)`; ctx.lineWidth = 6; ctx.stroke();
      }
      ctx.strokeStyle = `hsla(${hue}, 95%, 64%, ${major ? 0.3 : 0.11})`;
      ctx.lineWidth = major ? 1.4 : 0.8;
      ctx.stroke();
    }
  }

  // ---- shapes and sparks -------------------------------------------------------------------------
  const KINDS = ['diamond', 'triangle', 'square', 'hex', 'ring'];
  function spawn(edge = true) {
    const s = 14 + Math.random() * 18;
    const k = KINDS[Math.floor(Math.random() * KINDS.length)];
    const x = edge ? (Math.random() < .5 ? -40 : W + 40) : Math.random() * W, y = Math.random() * H;
    const a = Math.atan2(H / 2 - y, W / 2 - x) + (Math.random() - .5) * 1.4, v = 0.25 + Math.random() * 0.45;
    shapes.push({ k, x, y, s, vx: Math.cos(a) * v, vy: Math.sin(a) * v, r: Math.random() * 6.28, vr: (Math.random() - .5) * 0.03,
                  hue: [190, 285, 320, 160, 45][KINDS.indexOf(k)], life: 900 + Math.random() * 1400, age: 0 });
  }
  function outline(sh) {
    const s = sh.s;
    ctx.beginPath();
    if (sh.k === 'ring') { ctx.arc(0, 0, s * 0.7, 0, 6.283); ctx.moveTo(s * 0.35, 0); ctx.arc(0, 0, s * 0.35, 0, 6.283); return; }
    const n = { diamond: 4, triangle: 3, square: 4, hex: 6 }[sh.k], rot = sh.k === 'square' ? Math.PI / 4 : 0;
    for (let i = 0; i <= n; i++) {
      const a = rot + i * 2 * Math.PI / n, rr = sh.k === 'diamond' ? (i % 2 ? s * 0.55 : s * 0.9) : s * 0.75;
      i ? ctx.lineTo(Math.cos(a) * rr, Math.sin(a) * rr) : ctx.moveTo(Math.cos(a) * rr, Math.sin(a) * rr);
    }
    if (sh.k === 'square') { ctx.moveTo(-s * 0.3, 0); ctx.lineTo(s * 0.3, 0); ctx.moveTo(0, -s * 0.3); ctx.lineTo(0, s * 0.3); }
  }
  function burst(sh) {
    const n = phone ? 26 : 44;
    for (let i = 0; i < n; i++) {
      const a = Math.random() * 6.283, v = 1 + Math.random() * 4.5;
      sparks.push({ x: sh.x, y: sh.y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 1, hue: sh.hue + (Math.random() - .5) * 40 });
    }
    waves.push({ x: sh.x, y: sh.y, r: 0, a: 1, hue: sh.hue });
    impulse(sh.x, sh.y, 7, 220);
  }

  function step() {
    hue = (hue + 0.04) % 360;
    stepGrid();
    for (let i = shapes.length - 1; i >= 0; i--) {
      const sh = shapes[i];
      sh.x += sh.vx; sh.y += sh.vy; sh.r += sh.vr; sh.age++;
      if (sh.age > sh.life && sh.x > 0 && sh.x < W && sh.y > 0 && sh.y < H) { burst(sh); shapes.splice(i, 1); continue; }
      if (sh.x < -80 || sh.x > W + 80 || sh.y < -80 || sh.y > H + 80) { shapes.splice(i, 1); continue; }
      impulse(sh.x, sh.y, 0.06, 70);          // shapes dent the grid as they pass
    }
    while (shapes.length < (phone ? 5 : 9)) spawn();
    for (let i = sparks.length - 1; i >= 0; i--) {
      const s = sparks[i]; s.x += s.vx; s.y += s.vy; s.vx *= 0.955; s.vy *= 0.955; s.life -= 0.018;
      if (s.life <= 0) sparks.splice(i, 1);
    }
    for (let i = waves.length - 1; i >= 0; i--) { const w = waves[i]; w.r += 6; w.a -= 0.022; if (w.a <= 0) waves.splice(i, 1); }
    // a scroll flick sends a ripple through the grid
    const dy = window.scrollY - lastScroll; lastScroll = window.scrollY;
    if (Math.abs(dy) > 2) for (const p of pts) p.vy -= Math.max(-3, Math.min(3, dy * 0.04)) * (0.5 + 0.5 * Math.sin(p.ox / 140 + hue));
  }

  function draw() {
    ctx.globalCompositeOperation = 'source-over';
    ctx.fillStyle = '#04060d'; ctx.fillRect(0, 0, W, H);
    // three slow-moving colour fields under everything (the aurora's warmth, now with the grid on top)
    const t = performance.now() / 1000, M = Math.max(W, H);
    for (const [fx, fy, r, dh, al, sp] of [[0.18, 0.12, 0.75, 0, .5, .05], [0.88, 0.8, 0.7, 95, .42, .04], [0.55, 0.45, 0.55, 210, .22, .07]]) {
      const x = W * (fx + 0.08 * Math.sin(t * sp * 6.283)), y = H * (fy + 0.06 * Math.cos(t * sp * 5.1));
      const g = ctx.createRadialGradient(x, y, 0, x, y, M * r);
      g.addColorStop(0, `hsla(${(hue + dh) % 360}, 85%, 38%, ${al})`); g.addColorStop(1, 'transparent');
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    }

    ctx.globalCompositeOperation = 'lighter';
    drawGrid();
    for (const w of waves) {
      ctx.beginPath(); ctx.arc(w.x, w.y, w.r, 0, 6.283);
      ctx.strokeStyle = `hsla(${w.hue}, 100%, 65%, ${w.a * 0.35})`; ctx.lineWidth = 2; ctx.stroke();
    }
    for (const sh of shapes) {
      const fade = Math.min(1, sh.age / 60), pulse = 1 + 0.08 * Math.sin(sh.age * 0.08);
      ctx.save(); ctx.translate(sh.x, sh.y); ctx.rotate(sh.r); ctx.scale(pulse, pulse);
      outline(sh);
      ctx.shadowColor = `hsl(${sh.hue}, 100%, 60%)`; ctx.shadowBlur = 18;
      ctx.strokeStyle = `hsla(${sh.hue}, 100%, 68%, ${0.8 * fade})`; ctx.lineWidth = 2.2; ctx.stroke();
      ctx.restore();
    }
    ctx.shadowBlur = 0;
    for (const s of sparks) {
      ctx.beginPath(); ctx.moveTo(s.x, s.y); ctx.lineTo(s.x - s.vx * 3, s.y - s.vy * 3);
      ctx.strokeStyle = `hsla(${s.hue}, 100%, 70%, ${s.life * 0.8})`; ctx.lineWidth = 1.6; ctx.stroke();
    }
    ctx.globalCompositeOperation = 'source-over';
  }

  function loop(t) {
    raf = requestAnimationFrame(loop);
    if (t - last < FRAME) return;
    last = t; step(); draw();
  }

  // ---- input ---------------------------------------------------------------------------------------
  addEventListener('pointermove', e => { pointer.x = e.clientX; pointer.y = e.clientY; pointer.on = true; }, { passive: true });
  addEventListener('pointerleave', () => { pointer.on = false; }, { passive: true });
  addEventListener('pointerdown', e => { impulse(e.clientX, e.clientY, 5, 180); waves.push({ x: e.clientX, y: e.clientY, r: 0, a: .8, hue }); }, { passive: true });
  addEventListener('pointerup', () => { if (phone) pointer.on = false; }, { passive: true });
  let resizeT = 0;
  addEventListener('resize', () => { clearTimeout(resizeT); resizeT = setTimeout(() => { build(); if (still) draw(); }, 150); });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) cancelAnimationFrame(raf); else if (!still) raf = requestAnimationFrame(loop);
  });

  build();
  for (let i = 0; i < (phone ? 4 : 7); i++) { spawn(false); shapes[i].age = 80; }
  if (still) { draw(); return; }
  raf = requestAnimationFrame(loop);
})();
