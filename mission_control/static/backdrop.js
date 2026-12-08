/* Neon backdrop — the shared background of the home-server apps (Mission Control, Training, Reader).
 *
 * A vector-arcade look: a glowing spring grid that warps around your finger, ripples on scroll and taps;
 * Conway's Game of Life growing on that grid; neon creatures with simple behaviours (hunters chase, darts
 * flock, splitters split, orbiters circle your finger, a rare gravity well) that explode on contact and
 * seed new life. Colours cycle slowly. Sits behind the glass cards.
 *
 * Performance (it has to be smooth on a phone):
 *  - runs in a Web Worker on an OffscreenCanvas, so the page's thread stays free (falls back to the page);
 *  - phones: 1x pixels, 30 fps, no wide glow passes; desktop 48 fps with glow;
 *  - colour fields painted at 1/8 size a few times a second; glows as strokes, never shadowBlur;
 *  - grid in typed arrays, ripples only touch nearby points, Life steps ~6x a second in a flat array;
 *  - an adaptive governor drops glow, then frame rate, then population if frames run long;
 *  - pauses when the tab is hidden; one still frame with prefers-reduced-motion.
 *
 * Usage: <canvas id="backdrop"></canvas><script src="backdrop.js" defer></script>  (mounts itself)
 *    or: load the script, then NeonBackdrop.mount(canvas, { tv: true })    (e.g. the Home Assistant TV card)
 */
(function neonBackdrop() {
// ================================================================================================
// The engine: runs in a Web Worker on an OffscreenCanvas when the browser can (the page's own thread
// stays free for scrolling and taps), or on the page as a fallback. It never touches the DOM.
// ================================================================================================
function engine(cv, env) {
  const ctx = cv.getContext('2d', { alpha: false });
  const { still, phone, tv } = env;   // tv: a cast receiver — weak GPU, nobody touching it
  const DPR = env.dpr;
  let fps = tv ? 24 : phone ? 30 : 48, frame = 1000 / fps;
  let bloom = !phone && !tv;     // the wide glow passes cost GPU fill: desktop only
  const gap = tv ? 76 : phone ? 48 : 54;
  const raf = self.requestAnimationFrame ? (f => self.requestAnimationFrame(f)) : (f => setTimeout(() => f(performance.now()), frame));
  const caf = self.cancelAnimationFrame ? (id => self.cancelAnimationFrame(id)) : (id => clearTimeout(id));
  let scrollY = env.scrollY;

  let W = 0, H = 0, cols = 0, rows = 0, offX = 0, offY = 0;
  let X, Y, OX, OY, VX, VY;    // grid point state (Float32Array)
  const shapes = [], sparks = [], waves = [];
  const pointer = { x: 0, y: 0, on: false };
  let hue = 195, last = 0, lastScroll = scrollY, rafId = 0, tick = 0;

  // colour fields: painted small, scaled up (a blurry gradient loses nothing at 1/8 size)
  const fieldCv = typeof OffscreenCanvas !== 'undefined' ? new OffscreenCanvas(8, 8) : document.createElement('canvas'), fctx = fieldCv.getContext('2d');
  function paintFields() {
    const w = fieldCv.width, h = fieldCv.height, t = performance.now() / 1000, M = Math.max(w, h);
    fctx.fillStyle = '#04060d'; fctx.fillRect(0, 0, w, h);
    for (const [fx, fy, r, dh, al, sp] of [[0.18, 0.12, 0.75, 0, .5, .05], [0.88, 0.8, 0.7, 95, .42, .04], [0.55, 0.45, 0.55, 210, .22, .07]]) {
      const x = w * (fx + 0.08 * Math.sin(t * sp * 6.283)), y = h * (fy + 0.06 * Math.cos(t * sp * 5.1));
      const g = fctx.createRadialGradient(x, y, 0, x, y, M * r);
      g.addColorStop(0, `hsla(${(hue + dh) % 360}, 85%, 38%, ${al})`); g.addColorStop(1, 'hsla(0,0%,0%,0)');
      fctx.fillStyle = g; fctx.fillRect(0, 0, w, h);
    }
  }

  // ---- grid ------------------------------------------------------------------------------------
  function build() {
    W = env.w; H = env.h;
    cv.width = Math.round(W * DPR); cv.height = Math.round(H * DPR);
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    fieldCv.width = Math.max(8, Math.round(W / 8)); fieldCv.height = Math.max(8, Math.round(H / 8));
    cols = Math.ceil(W / gap) + 3; rows = Math.ceil(H / gap) + 3;
    offX = (W - (cols - 1) * gap) / 2; offY = (H - (rows - 1) * gap) / 2;
    const n = cols * rows;
    X = new Float32Array(n); Y = new Float32Array(n); OX = new Float32Array(n); OY = new Float32Array(n);
    VX = new Float32Array(n); VY = new Float32Array(n);
    for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
      const k = j * cols + i; X[k] = OX[k] = offX + i * gap; Y[k] = OY[k] = offY + j * gap;
    }
    paintFields();
    buildLife();
  }

  function impulse(x, y, strength, radius) {   // push nearby points away from (x, y)
    const i0 = Math.max(1, Math.floor((x - radius - offX) / gap)), i1 = Math.min(cols - 2, Math.ceil((x + radius - offX) / gap));
    const j0 = Math.max(1, Math.floor((y - radius - offY) / gap)), j1 = Math.min(rows - 2, Math.ceil((y + radius - offY) / gap));
    const r2 = radius * radius;
    for (let j = j0; j <= j1; j++) for (let i = i0; i <= i1; i++) {
      const k = j * cols + i, dx = X[k] - x, dy = Y[k] - y, d2 = dx * dx + dy * dy;
      if (d2 < r2 && d2 > 1) { const d = Math.sqrt(d2), f = strength * (1 - d / radius) / d; VX[k] += dx * f; VY[k] += dy * f; }
    }
  }

  // ---- Game of Life on the grid: two life cells per grid cell each way, positions follow the warp ----
  // Conway's rules (B3/S23) on a torus, ~6 generations a second. Cells glow in when born and fade like
  // embers when they die. Explosions and taps seed life; a quiet board gets gliders or seeds from the edge.
  let LC = 0, LR = 0, life, next, glow, lifeTimer = 0, quiet = 0;
  const LIFE_MS = 160;
  function buildLife() {
    LC = (cols - 1) * 2; LR = (rows - 1) * 2;
    life = new Uint8Array(LC * LR); next = new Uint8Array(LC * LR); glow = new Float32Array(LC * LR);
    for (let n = 0; n < (phone ? 3 : 6); n++) seedSoup(Math.floor(Math.random() * LC), Math.floor(Math.random() * LR), 5, 0.45);
  }
  const L = (a, b) => ((b + LR) % LR) * LC + ((a + LC) % LC);
  function lifeAt(x, y) { return [Math.round((x - offX) / gap * 2 - 0.5), Math.round((y - offY) / gap * 2 - 0.5)]; }
  function seedSoup(a, b, r, p) { for (let j = -r; j <= r; j++) for (let i = -r; i <= r; i++) if (i * i + j * j <= r * r && Math.random() < p) life[L(a + i, b + j)] = 1; }
  const PATTERNS = {
    glider: [[1, 0], [2, 1], [0, 2], [1, 2], [2, 2]],
    rpent: [[1, 0], [2, 0], [0, 1], [1, 1], [1, 2]],              // R-pentomino: 5 cells, ~1100 generations of chaos
    acorn: [[1, 0], [3, 1], [0, 2], [1, 2], [4, 2], [5, 2], [6, 2]],
    lwss: [[1, 0], [4, 0], [0, 1], [0, 2], [4, 2], [0, 3], [1, 3], [2, 3], [3, 3]],   // a small spaceship
  };
  function place(name, a, b, flipX = false, flipY = false) {
    for (const [i, j] of PATTERNS[name]) life[L(a + (flipX ? -i : i), b + (flipY ? -j : j))] = 1;
  }
  function stepLife() {
    let pop = 0, born = 0;
    for (let b = 0; b < LR; b++) {
      const up = ((b - 1 + LR) % LR) * LC, mid = b * LC, dn = ((b + 1) % LR) * LC;
      for (let a = 0; a < LC; a++) {
        const l = (a - 1 + LC) % LC, r = (a + 1) % LC;
        const n = life[up + l] + life[up + a] + life[up + r] + life[mid + l] + life[mid + r] + life[dn + l] + life[dn + a] + life[dn + r];
        const alive = life[mid + a], nv = (n === 3 || (alive && n === 2)) ? 1 : 0;
        next[mid + a] = nv; pop += nv; if (nv && !alive) born++;
      }
    }
    [life, next] = [next, life];
    // keep it alive and changing: a quiet or frozen board gets visitors
    quiet = (pop < LC * LR * 0.012 || born === 0) ? quiet + 1 : 0;
    if (quiet > 12 || Math.random() < 0.004) {
      quiet = 0;
      const k = Math.random();
      if (k < 0.45) place('glider', Math.floor(Math.random() * LC), 1, Math.random() < .5, false);
      else if (k < 0.7) place('lwss', 1, Math.floor(Math.random() * LR));
      else if (k < 0.85) place('rpent', Math.floor(Math.random() * LC), Math.floor(Math.random() * LR));
      else seedSoup(Math.floor(Math.random() * LC), Math.floor(Math.random() * LR), 4, 0.5);
    }
  }
  function cellPos(a, b) {   // centre of life cell (a, b), following the warped grid
    const i = a >> 1, j = b >> 1, u = ((a & 1) + 0.5) / 2, v = ((b & 1) + 0.5) / 2;
    const k = j * cols + i;
    const x = (X[k] * (1 - u) + X[k + 1] * u) * (1 - v) + (X[k + cols] * (1 - u) + X[k + cols + 1] * u) * v;
    const y = (Y[k] * (1 - u) + Y[k + 1] * u) * (1 - v) + (Y[k + cols] * (1 - u) + Y[k + cols + 1] * u) * v;
    return [x, y];
  }
  function drawLife() {
    const h = gap * 0.19, buckets = [[], [], []];
    for (let b = 0; b < LR; b++) for (let a = 0; a < LC; a++) {
      const k = b * LC + a, g = glow[k] + ((life[k] ? 1 : 0) - glow[k]) * (life[k] ? 0.35 : 0.08);   // fast in, slow ember out
      glow[k] = g;
      if (g > 0.06) buckets[g > 0.66 ? 2 : g > 0.33 ? 1 : 0].push(a, b);
    }
    const alpha = tv ? [0.04, 0.08, 0.14] : [0.07, 0.15, 0.26];   // dimmer on the TV: text must read across a room
    for (let q = 0; q < 3; q++) {
      const cells = buckets[q]; if (!cells.length) continue;
      ctx.beginPath();
      for (let n = 0; n < cells.length; n += 2) { const [x, y] = cellPos(cells[n], cells[n + 1]); ctx.rect(x - h, y - h, h * 2, h * 2); }
      ctx.fillStyle = `hsla(${(hue + 40) % 360}, 100%, 62%, ${alpha[q]})`; ctx.fill();
      if (q === 2) { ctx.strokeStyle = `hsla(${(hue + 40) % 360}, 100%, 72%, .32)`; ctx.lineWidth = 1; ctx.stroke(); }
    }
  }

  function stepGrid() {
    const K = 0.028, NEIGH = 0.06, DAMP = 0.9, px = pointer.x, py = pointer.y, pon = pointer.on;
    for (let j = 1; j < rows - 1; j++) {
      const row = j * cols;
      for (let i = 1; i < cols - 1; i++) {
        const k = row + i;
        const ax = (X[k - 1] + X[k + 1] + X[k - cols] + X[k + cols]) * 0.25;
        const ay = (Y[k - 1] + Y[k + 1] + Y[k - cols] + Y[k + cols]) * 0.25;
        let vx = VX[k] + (OX[k] - X[k]) * K + (ax - X[k]) * NEIGH;
        let vy = VY[k] + (OY[k] - Y[k]) * K + (ay - Y[k]) * NEIGH;
        if (pon) {   // a soft gravity well under the finger/cursor
          const dx = px - X[k], dy = py - Y[k], d2 = dx * dx + dy * dy;
          if (d2 < 32000) { const f = 0.045 / (d2 / 900 + 6); vx += dx * f; vy += dy * f; }
        }
        vx *= DAMP; vy *= DAMP; VX[k] = vx; VY[k] = vy; X[k] += vx; Y[k] += vy;
      }
    }
  }

  function gridPath(major) {
    ctx.beginPath();
    for (let j = 0; j < rows; j++) {
      if ((j % 4 === 0) !== major) continue;
      const row = j * cols; ctx.moveTo(X[row], Y[row]);
      for (let i = 1; i < cols; i++) ctx.lineTo(X[row + i], Y[row + i]);
    }
    for (let i = 0; i < cols; i++) {
      if ((i % 4 === 0) !== major) continue;
      ctx.moveTo(X[i], Y[i]);
      for (let j = 1; j < rows; j++) ctx.lineTo(X[j * cols + i], Y[j * cols + i]);
    }
  }
  function drawGrid() {
    gridPath(false);
    ctx.strokeStyle = `hsla(${hue}, 95%, 64%, 0.11)`; ctx.lineWidth = 0.8; ctx.stroke();
    gridPath(true);
    if (bloom) { ctx.strokeStyle = `hsla(${hue}, 100%, 60%, 0.07)`; ctx.lineWidth = 6; ctx.stroke(); }
    ctx.strokeStyle = `hsla(${hue}, 95%, 64%, 0.3)`; ctx.lineWidth = 1.4; ctx.stroke();
  }

  // ---- creatures: shapes with simple behaviours ----------------------------------------------------
  // hunter: chases the nearest prey · dart: flocks (boids) and flees hunters · spinner: wanders ·
  // splitter: splits in two when hit · orbiter: circles your finger (or a drifting point) ·
  // well (rare): pulls shapes and the grid in, swallows what touches it, then collapses.
  // Different kinds that collide explode; tapping a creature blows it up.
  const KIND = {
    hunter:   { hue: 305, size: 15, speed: 1.55 },
    dart:     { hue: 188, size: 10, speed: 1.9 },
    spinner:  { hue: 268, size: 15, speed: 0.75 },
    splitter: { hue: 145, size: 17, speed: 0.55 },
    orbiter:  { hue: 42,  size: 13, speed: 1.3 },
    well:     { hue: 18,  size: 22, speed: 0.15 },
  };
  const MIX = tv ? { hunter: 1, dart: 6, spinner: 1, splitter: 1, orbiter: 1 } : phone ? { hunter: 1, dart: 5, spinner: 1, splitter: 1, orbiter: 1 } : { hunter: 2, dart: 8, spinner: 2, splitter: 2, orbiter: 1 };
  const dtk = () => 40 / fps;   // motion per frame, so speed doesn't depend on the frame rate

  function spawn(kind, at) {
    const K = KIND[kind];
    let x, y;
    if (at) ({ x, y } = at);
    else { const side = Math.floor(Math.random() * 4); x = side === 0 ? -30 : side === 1 ? W + 30 : Math.random() * W; y = side === 2 ? -30 : side === 3 ? H + 30 : Math.random() * H; }
    const a = Math.atan2(H / 2 - y + (Math.random() - .5) * H * .6, W / 2 - x + (Math.random() - .5) * W * .6);
    const c = { kind, x, y, vx: Math.cos(a) * K.speed * .7, vy: Math.sin(a) * K.speed * .7, s: K.size * (0.85 + Math.random() * 0.3), hue: K.hue,
                r: Math.random() * 6.28, age: 0, life: kind === 'well' ? 520 + Math.random() * 300 : 2400 + Math.random() * 2400, inside: !!at, gen: 0, phase: Math.random() * 6.28 };
    shapes.push(c); return c;
  }
  function populate() {
    const count = {}; for (const c of shapes) count[c.kind] = (count[c.kind] || 0) + 1;
    for (const k in MIX) if ((count[k] || 0) < MIX[k] && Math.random() < 0.02) { if (k === 'dart') { const lead = spawn('dart'); for (let i = 1; i < 3 && (count.dart || 0) + i < MIX.dart; i++) spawn('dart', { x: lead.x + (Math.random() - .5) * 40, y: lead.y + (Math.random() - .5) * 40 }); } else spawn(k); }
    if (!count.well && Math.random() < (phone ? 0.0006 : 0.001)) spawn('well', { x: W * (0.2 + Math.random() * 0.6), y: H * (0.2 + Math.random() * 0.6) });
  }

  function burst(c, big = 1) {
    const n = Math.round((phone ? 18 : 32) * big);
    for (let i = 0; i < n; i++) {
      const a = Math.random() * 6.283, v = (1 + Math.random() * 4.5) * Math.sqrt(big);
      sparks.push({ x: c.x, y: c.y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 1, hue: c.hue + (Math.random() - .5) * 40 });
    }
    waves.push({ x: c.x, y: c.y, r: 0, a: Math.min(1, .7 * big), hue: c.hue });
    impulse(c.x, c.y, 6 * big, 200 * Math.sqrt(big));
    const [la, lb] = lifeAt(c.x, c.y); seedSoup(la, lb, Math.round(2 + big * 2), 0.5);   // an explosion leaves life behind
  }
  function kill(c, big = 1) {
    const i = shapes.indexOf(c); if (i < 0) return;
    shapes.splice(i, 1); burst(c, big);
    if (c.kind === 'splitter' && c.gen === 0) for (const d of [-1, 1]) {   // splits into two smaller ones
      const k = spawn('splitter', { x: c.x + d * 8, y: c.y }); k.gen = 1; k.s = c.s * 0.6; k.vx = d * 1.4 + c.vx; k.vy = c.vy + (Math.random() - .5);
    }
  }

  function steer(c, ax, ay) { c.vx += ax * dtk(); c.vy += ay * dtk(); }
  function limit(c, max) { const v = Math.hypot(c.vx, c.vy); if (v > max) { c.vx *= max / v; c.vy *= max / v; } }

  function think(c) {
    const K = KIND[c.kind];
    if (c.kind === 'hunter') {
      let best = null, bd = 420 * 420;
      for (const o of shapes) if (o !== c && o.kind !== 'hunter' && o.kind !== 'well') { const d = (o.x - c.x) ** 2 + (o.y - c.y) ** 2; if (d < bd) { bd = d; best = o; } }
      if (best) { const d = Math.sqrt(bd) || 1; steer(c, (best.x - c.x) / d * 0.05, (best.y - c.y) / d * 0.05); }
      else { c.phase += (Math.random() - .5) * .3; steer(c, Math.cos(c.phase) * .02, Math.sin(c.phase) * .02); }
      c.r = Math.atan2(c.vy, c.vx);
    } else if (c.kind === 'dart') {   // boids: separation, alignment, cohesion; flee hunters
      let sx = 0, sy = 0, ax = 0, ay = 0, cx = 0, cy = 0, n = 0;
      for (const o of shapes) {
        if (o === c) continue;
        const dx = o.x - c.x, dy = o.y - c.y, d2 = dx * dx + dy * dy;
        if (o.kind === 'dart' && d2 < 110 * 110) { n++; ax += o.vx; ay += o.vy; cx += o.x; cy += o.y; if (d2 < 28 * 28) { sx -= dx / (d2 + 1) * 30; sy -= dy / (d2 + 1) * 30; } }
        else if (o.kind === 'hunter' && d2 < 160 * 160) { const d = Math.sqrt(d2) || 1; sx -= dx / d * 2.2; sy -= dy / d * 2.2; }
      }
      if (n) { steer(c, (ax / n - c.vx) * .05 + (cx / n - c.x) * .0015, (ay / n - c.vy) * .05 + (cy / n - c.y) * .0015); }
      steer(c, sx * .04, sy * .04);
      c.r = Math.atan2(c.vy, c.vx);
    } else if (c.kind === 'spinner') {
      c.phase += (Math.random() - .5) * .25; steer(c, Math.cos(c.phase) * .03, Math.sin(c.phase) * .03); c.r += .09 * dtk();
    } else if (c.kind === 'splitter') {
      c.r += .012 * dtk();
    } else if (c.kind === 'orbiter') {
      const tx = pointer.on ? pointer.x : W / 2 + Math.cos(c.age / 300) * W * .25, ty = pointer.on ? pointer.y : H / 2 + Math.sin(c.age / 260) * H * .25;
      const dx = tx - c.x, dy = ty - c.y, d = Math.hypot(dx, dy) || 1, want = 80;
      steer(c, dx / d * (d - want) * .0009 - dy / d * .06, dy / d * (d - want) * .0009 + dx / d * .06);   // pull to a ring, swing around it
      c.r += .05 * dtk();
    } else if (c.kind === 'well') {
      c.vx *= .96; c.vy *= .96; c.r += .02 * dtk();
      if (tick % 3 === 0) impulse(c.x, c.y, -0.9, 230);   // the grid sinks towards it
      for (const o of shapes) if (o !== c && o.kind !== 'well') {
        const dx = c.x - o.x, dy = c.y - o.y, d2 = dx * dx + dy * dy;
        if (d2 < 280 * 280) { const d = Math.sqrt(d2) || 1; steer(o, dx / d * 900 / (d2 + 900) * 1.6, dy / d * 900 / (d2 + 900) * 1.6); }
      }
    }
    // stay on screen once inside: steer softly back from the edges
    if (c.inside) { const m = 50; if (c.x < m) steer(c, .05, 0); if (c.x > W - m) steer(c, -.05, 0); if (c.y < m) steer(c, 0, .05); if (c.y > H - m) steer(c, 0, -.05); }
    else if (c.x > 20 && c.x < W - 20 && c.y > 20 && c.y < H - 20) c.inside = true;
    limit(c, K.speed * (c.kind === 'splitter' && c.gen ? 1.8 : 1));
  }

  function collide() {
    for (let i = 0; i < shapes.length; i++) for (let j = i + 1; j < shapes.length; j++) {
      const a = shapes[i], b = shapes[j];
      if (a.kind === b.kind || a.age < 40 || b.age < 40) continue;
      const rr = (a.s + b.s) * 0.62, dx = a.x - b.x, dy = a.y - b.y;
      if (dx * dx + dy * dy > rr * rr) continue;
      if (a.kind === 'well' || b.kind === 'well') {   // the well swallows it and grows
        const w = a.kind === 'well' ? a : b, o = w === a ? b : a;
        w.s = Math.min(40, w.s + 2.5); kill(o, .6); return;
      }
      kill(a); kill(b); return;   // one collision per frame is plenty
    }
  }

  function outline(c) {
    const s = c.s;
    ctx.beginPath();
    if (c.kind === 'hunter') {   // diamond with a core
      ctx.moveTo(s, 0); ctx.lineTo(0, s * .62); ctx.lineTo(-s, 0); ctx.lineTo(0, -s * .62); ctx.closePath();
      ctx.moveTo(s * .38, 0); ctx.lineTo(0, s * .24); ctx.lineTo(-s * .38, 0); ctx.lineTo(0, -s * .24); ctx.closePath();
    } else if (c.kind === 'dart') {   // chevron, pointing where it flies
      ctx.moveTo(s, 0); ctx.lineTo(-s * .7, s * .62); ctx.lineTo(-s * .25, 0); ctx.lineTo(-s * .7, -s * .62); ctx.closePath();
    } else if (c.kind === 'spinner') {   // four-blade pinwheel
      for (let i = 0; i < 4; i++) { const a = i * Math.PI / 2, b = a + 0.95; ctx.moveTo(0, 0); ctx.lineTo(Math.cos(a) * s, Math.sin(a) * s); ctx.lineTo(Math.cos(b) * s * .55, Math.sin(b) * s * .55); ctx.closePath(); }
    } else if (c.kind === 'splitter') {   // box in a box
      const o = s * .75, n = s * .38; ctx.rect(-o, -o, o * 2, o * 2);
      ctx.moveTo(0, -n * 1.3); ctx.lineTo(n * 1.3, 0); ctx.lineTo(0, n * 1.3); ctx.lineTo(-n * 1.3, 0); ctx.closePath();
    } else if (c.kind === 'orbiter') {   // ring with three moons
      ctx.arc(0, 0, s * .55, 0, 6.283);
      for (let i = 0; i < 3; i++) { const a = i * 2.094; ctx.moveTo(Math.cos(a) * s + s * .2, Math.sin(a) * s); ctx.arc(Math.cos(a) * s, Math.sin(a) * s, s * .2, 0, 6.283); }
    } else {   // well: pulsing double ring with rotating ticks
      const p = 1 + 0.12 * Math.sin(c.age * .15);
      ctx.arc(0, 0, s * p, 0, 6.283); ctx.moveTo(s * .55 * p, 0); ctx.arc(0, 0, s * .55 * p, 0, 6.283);
      for (let i = 0; i < 8; i++) { const a = i * .785; ctx.moveTo(Math.cos(a) * s * 1.25, Math.sin(a) * s * 1.25); ctx.lineTo(Math.cos(a) * s * 1.5, Math.sin(a) * s * 1.5); }
    }
  }

  function step() {
    hue = (hue + 0.04) % 360;
    stepGrid();
    lifeTimer += 1000 / fps;
    if (lifeTimer >= LIFE_MS) { lifeTimer = 0; stepLife(); }
    populate();
    for (let i = shapes.length - 1; i >= 0; i--) {
      const c = shapes[i];
      think(c);
      c.x += c.vx * dtk(); c.y += c.vy * dtk(); c.age++;
      if (c.age > c.life) { kill(c, c.kind === 'well' ? 2.6 : 1); continue; }   // the well collapses with a big blast
      if (!c.inside && c.age > 600) { shapes.splice(i, 1); continue; }           // never came on screen
      if (tick % 2 === 0 && c.kind !== 'well') impulse(c.x, c.y, 0.1, 60);     // dents in the grid as they pass
    }
    collide();
    for (let i = sparks.length - 1; i >= 0; i--) {
      const s = sparks[i]; s.x += s.vx; s.y += s.vy; s.vx *= 0.955; s.vy *= 0.955; s.life -= 0.018;
      if (s.life <= 0) sparks.splice(i, 1);
    }
    for (let i = waves.length - 1; i >= 0; i--) { const w = waves[i]; w.r += 6; w.a -= 0.022; if (w.a <= 0) waves.splice(i, 1); }
    const dy = scrollY - lastScroll; lastScroll = scrollY;   // a scroll flick ripples the grid
    if (Math.abs(dy) > 2) {
      const push = Math.max(-3, Math.min(3, dy * 0.04));
      for (let k = 0; k < VY.length; k++) VY[k] -= push * (0.5 + 0.5 * Math.sin(OX[k] / 140 + hue));
    }
  }

  function draw() {
    if (tick % 6 === 0) paintFields();
    ctx.globalCompositeOperation = 'source-over';
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(fieldCv, 0, 0, W, H);
    ctx.globalCompositeOperation = 'lighter';
    drawGrid();
    drawLife();
    ctx.lineWidth = 2;
    for (const w of waves) {
      ctx.beginPath(); ctx.arc(w.x, w.y, w.r, 0, 6.283);
      ctx.strokeStyle = `hsla(${w.hue}, 100%, 65%, ${w.a * 0.35})`; ctx.stroke();
    }
    for (const c of shapes) {
      const fade = Math.min(1, c.age / 40), co = Math.cos(c.r) * DPR, si = Math.sin(c.r) * DPR;
      ctx.setTransform(co, si, -si, co, c.x * DPR, c.y * DPR);
      outline(c);
      if (bloom) { ctx.strokeStyle = `hsla(${c.hue}, 100%, 60%, ${(c.kind === 'well' ? .3 : .16) * fade})`; ctx.lineWidth = c.kind === 'well' ? 10 : 7; ctx.stroke(); }
      ctx.strokeStyle = `hsla(${c.hue}, 100%, 70%, ${0.88 * fade})`; ctx.lineWidth = c.kind === 'dart' ? 1.8 : 2.2; ctx.stroke();
    }
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    if (sparks.length) {
      ctx.lineWidth = 1.6;
      for (const s of sparks) {
        ctx.beginPath(); ctx.moveTo(s.x, s.y); ctx.lineTo(s.x - s.vx * 3, s.y - s.vy * 3);
        ctx.strokeStyle = `hsla(${s.hue}, 100%, 70%, ${s.life * 0.8})`; ctx.stroke();
      }
    }
    ctx.globalCompositeOperation = 'source-over';
  }

  // ---- adaptive governor: if frames take too long, slow down and drop extras ----------------------
  let cost = 0, samples = 0, slowSecs = 0;
  function govern(ms) {
    cost += ms; samples++;
    if (samples < fps) return;            // once a second
    const avg = cost / samples; cost = 0; samples = 0;
    slowSecs = avg > frame * 0.45 ? slowSecs + 1 : 0;
    if (slowSecs >= 2) {
      slowSecs = 0;
      if (bloom) bloom = false;
      else if (fps > 24) { fps = 24; frame = 1000 / fps; }
      else for (const k in MIX) MIX[k] = Math.max(1, Math.floor(MIX[k] * .6));
    }
  }

  function loop(t) {
    rafId = raf(loop);
    if (t - last < frame - 2) return;
    last = t; tick++;
    const t0 = performance.now(); step(); draw(); govern(performance.now() - t0);
  }

  build();
  for (const k of ['hunter', 'spinner', 'splitter', 'orbiter', 'dart', 'dart', 'dart']) { const c = spawn(k, { x: W * (.1 + Math.random() * .8), y: H * (.1 + Math.random() * .8) }); c.age = 60; }
  for (let i = 0; i < 12; i++) stepLife();      // start with patterns already under way
  if (still) draw(); else rafId = raf(loop);

  // the inputs, fed by the page (directly, or as messages to the worker)
  return {
    resize(w, h) { env.w = w; env.h = h; build(); if (still) draw(); },
    move(x, y) { pointer.x = x; pointer.y = y; pointer.on = true; },
    leave() { pointer.on = false; },
    down(x, y) {
      const hit = shapes.find(c => (c.x - x) ** 2 + (c.y - y) ** 2 < (c.s + 18) ** 2);
      if (hit) kill(hit, hit.kind === 'well' ? 2.6 : 1.3);
      else { impulse(x, y, 5, 180); waves.push({ x, y, r: 0, a: .8, hue }); const [la, lb] = lifeAt(x, y); place('rpent', la, lb); }
    },
    scroll(y) { scrollY = y; },
    visible(on) { caf(rafId); if (on && !still) rafId = raf(loop); },
  };
}

// ---- in the worker: wait for the canvas, then relay the page's messages to the engine ------------
if (typeof document === 'undefined') {
  let api = null;
  self.onmessage = e => {
    const m = e.data;
    if (m.type === 'init') api = engine(m.canvas, m.env);
    else if (api && api[m.type]) api[m.type](...(m.args || []));
  };
  return;
}

// ---- on the page: NeonBackdrop.mount(canvas, { tv }) — or automatically for <canvas id="backdrop"> ------
function mount(cv, opts = {}) {
  if (!cv || !cv.getContext || cv.dataset.neon) return null;
  cv.dataset.neon = '1';
  const tv = !!opts.tv;
  const phone = !tv && (matchMedia('(max-width: 760px)').matches || navigator.maxTouchPoints > 1);
  const env = { w: innerWidth, h: innerHeight, phone, tv, still: matchMedia('(prefers-reduced-motion: reduce)').matches,
                dpr: phone || tv ? 1 : Math.min(devicePixelRatio || 1, 1.5), scrollY: scrollY };
  let send;
  // The worker is built from this very function's source (a blob URL has the page's origin), so it also
  // works when the script was loaded from another site — e.g. the Home Assistant cast receiver.
  // Create the worker before transferring the canvas: after a transfer there is no way back.
  if (cv.transferControlToOffscreen && typeof Worker !== 'undefined' && typeof OffscreenCanvas !== 'undefined') {
    let w = null;
    try { w = new Worker(URL.createObjectURL(new Blob(['(' + neonBackdrop.toString() + ')()'], { type: 'text/javascript' }))); } catch (e) { w = null; }
    if (w) {
      const off = cv.transferControlToOffscreen();
      w.postMessage({ type: 'init', canvas: off, env }, [off]);
      send = (type, ...args) => w.postMessage({ type, args });
    }
  }
  if (!send) { const api = engine(cv, env); send = (type, ...args) => api[type](...args); }
  let resizeT = 0;
  addEventListener('resize', () => { clearTimeout(resizeT); resizeT = setTimeout(() => send('resize', innerWidth, innerHeight), 150); });
  document.addEventListener('visibilitychange', () => send('visible', !document.hidden));
  if (tv) return send;            // nobody touches a TV
  let lastMove = 0, scrollQueued = false;
  addEventListener('pointermove', e => { const t = performance.now(); if (t - lastMove > 30) { lastMove = t; send('move', e.clientX, e.clientY); } }, { passive: true });
  addEventListener('pointerleave', () => send('leave'), { passive: true });
  addEventListener('pointercancel', () => send('leave'), { passive: true });
  addEventListener('pointerup', () => { if (phone) send('leave'); }, { passive: true });
  addEventListener('pointerdown', e => send('down', e.clientX, e.clientY), { passive: true });
  addEventListener('scroll', () => { if (!scrollQueued) { scrollQueued = true; requestAnimationFrame(() => { scrollQueued = false; send('scroll', scrollY); }); } }, { passive: true });
  return send;
}
self.NeonBackdrop = { mount };
const own = document.getElementById('backdrop');
if (own && mount(own)) {
  document.body.classList.add('neon');
  if (matchMedia('(max-width: 760px)').matches || navigator.maxTouchPoints > 1) document.body.classList.add('neon-lite');
}
})();
