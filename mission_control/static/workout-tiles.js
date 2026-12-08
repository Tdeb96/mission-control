/* Workout tiles — the TV dashboard's training look, shared by Mission Control and the Training app.
 *
 * One tile per day: sport icon, name, duration in the intensity colour, an intensity label and a 5-dot
 * meter. Intensity: gym → RPE in the description; rides → keywords in the name (tempo, sweet spot, …),
 * else training load per hour. Same rules as the TV card (homeassistant config/www/calendar-tv-card.js).
 *
 *   WorkoutTiles.strip(days, { today, href })  → element; days = [{ date, items: [{ name, sport, secs, load, rpe, done, missed }] }]
 *   WorkoutTiles.day(day, { today, href, onClick, selected, badge, label }) → one tile
 * One source for Mission Control (week strip) and the Training app (month calendar, gym log): the Training app
 * loads this file from Mission Control (/workout-tiles.js). Narrow tiles (a phone's month grid) go compact
 * automatically: icon, duration and the dots.
 */
(() => {
  const LEVELS = [null,
    { name: 'Recovery', color: '#60A5FA' }, { name: 'Endurance', color: '#4ADE80' }, { name: 'Tempo', color: '#FACC15' },
    { name: 'Threshold', color: '#FB923C' }, { name: 'Max', color: '#F87171' }];
  const ICON = {
    ride: ['M5.5 17.5m-3.5 0a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0 -7 0', 'M18.5 17.5m-3.5 0a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0 -7 0', 'M15 5m-1 0a1 1 0 1 0 2 0a1 1 0 1 0 -2 0', 'M12 17.5V14l-3-3 4-3 2 3h2'],
    strength: ['M6.5 6.5v11', 'M17.5 6.5v11', 'M3.5 9v6', 'M20.5 9v6', 'M6.5 12h11'],
    run: ['M13 4.5m-1.5 0a1.5 1.5 0 1 0 3 0a1.5 1.5 0 1 0 -3 0', 'M7 21l3-6 3 2v4', 'M10 15l1-5 4 3 3 1', 'M8 10l3-1'],
    other: ['M22 12h-4l-3 9L9 3l-3 9H2'],
  };
  const isGym = x => x.sport === 'strength' || /gym|strength|weight/i.test(x.name || '');
  const minutes = x => Math.round((x.secs || 0) / 60);
  const dur = s => { const t = Math.round((s || 0) / 60), h = Math.floor(t / 60), m = t % 60; return !t ? '' : h ? (m ? `${h}h ${m}m` : `${h}h`) : `${m}m`; };

  function intensity(x) {
    const t = String(x.name || '').toLowerCase();
    if (isGym(x)) {
      const r = x.rpe != null ? Number(x.rpe) : null;
      if (r) return { level: r >= 9 ? 5 : r >= 8 ? 4 : r >= 6 ? 3 : 2, label: `RPE ${r}` };
      return { level: 3, label: 'Strength' };
    }
    const kw = [[/ramp|ftp test|\btest\b/, 5, 'Max test'], [/vo2|anaerob|sprint|\bmax\b/, 5, 'VO2 max'],
      [/threshold|over.?under|\bz4\b/, 4, 'Threshold'], [/sweet ?spot/, 4, 'Sweet spot'], [/tempo|\bz3\b/, 3, 'Tempo'],
      [/endurance|\bz2\b|easy|long/, 2, 'Endurance'], [/recovery|\bz1\b|spin/, 1, 'Recovery']].find(([re]) => re.test(t));
    if (kw) return { level: kw[1], label: kw[2] };
    if (x.load && minutes(x)) {
      const IF = Math.sqrt(x.load / ((minutes(x) / 60) * 100));
      const level = IF < 0.6 ? 1 : IF < 0.75 ? 2 : IF < 0.83 ? 3 : IF < 0.92 ? 4 : 5;
      return { level, label: LEVELS[level].name };
    }
    return { level: 2, label: 'Workout' };
  }

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  function icon(sport) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('class', 'wt-icon'); svg.setAttribute('aria-hidden', 'true');
    for (const d of ICON[sport] || ICON.other) { const p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', d); svg.append(p); }
    return svg;
  }

  function day(d, o = {}) {
    const today = o.today || new Date().toLocaleDateString('sv');   // YYYY-MM-DD, local
    const items = d.items || [];
    const box = el('div', 'wt-day' + (d.date === today ? ' today' : '') + (items.length ? '' : ' off') + (o.selected ? ' sel' : '') + (d.date < today ? ' past' : ''));
    if (o.onClick) { box.classList.add('click'); box.addEventListener('click', () => o.onClick(d)); }
    const diff = Math.round((new Date(d.date + 'T12:00') - new Date(today + 'T12:00')) / 864e5);
    box.append(el('div', 'wt-dn', o.label || (diff === 0 ? 'Today' : new Date(d.date + 'T12:00').toLocaleDateString('en-GB', diff > 6 || diff < 0 ? { weekday: 'short', day: 'numeric' } : { weekday: 'short' }))));
    let top = 0;
    for (const x of items) {
      const it = intensity(x), c = LEVELS[it.level].color; top = Math.max(top, it.level);
      const href = o.href && o.href(x, d);
      const w = el(href ? 'a' : 'div', 'wt-wo' + (x.done ? ' done' : '') + (x.missed ? ' missed' : ''));
      if (href) { w.href = href; if (o.target) { w.target = o.target; w.rel = 'noopener'; } }
      w.style.setProperty('--ic', c);
      w.append(icon(isGym(x) ? 'strength' : x.sport === 'run' ? 'run' : x.sport === 'ride' ? 'ride' : 'other'), el('div', 'wt-name', x.name));
      const meta = el('div', 'wt-meta'); const dd = dur(x.secs); if (dd) meta.append(el('b', null, dd)); meta.append(el('span', null, x.done ? 'done ✓' : x.missed ? 'missed' : (o.badge && o.badge(x)) || it.label));
      const lv = el('div', 'wt-level'); for (let i = 1; i <= 5; i++) lv.append(el('i', i <= it.level ? 'on' : ''));
      w.append(meta, lv); box.append(w);
    }
    if (!items.length) box.append(el('div', 'wt-rest', 'Rest'));
    if (top) box.style.setProperty('--ic', LEVELS[top].color);
    return box;
  }

  function strip(days, o = {}) {
    const s = el('div', 'wt-strip');
    for (const d of days) s.append(day(d, o));
    return s;
  }

  const css = `
  .wt-strip { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 7px; }
  .wt-day { --ic: #4ADE80; border-radius: 14px; padding: 9px 6px 10px; min-width: 0; display: flex; flex-direction: column; align-items: center; gap: 5px;
    background: color-mix(in srgb, var(--ic) 9%, rgba(255,255,255,.02)); border: 1px solid color-mix(in srgb, var(--ic) 24%, transparent); text-align: center; }
  .wt-day.off { background: rgba(255,255,255,.02); border-color: rgba(255,255,255,.08); }
  .wt-day.today { border-color: rgba(127,178,255,.7); box-shadow: inset 0 0 0 1px rgba(127,178,255,.28); }
  .wt-day.sel { box-shadow: inset 0 0 0 2px rgba(255,255,255,.85); }
  .wt-dn { font-size: 11px; font-weight: 700; color: var(--muted, #8C95A6); text-transform: uppercase; letter-spacing: .08em; white-space: nowrap; }
  .wt-day.today .wt-dn { color: #7FB2FF; }
  .wt-wo { display: flex; flex-direction: column; align-items: center; gap: 3px; width: 100%; min-width: 0; color: inherit; text-decoration: none; border-radius: 10px; padding: 2px 0; }
  a.wt-wo:hover { background: rgba(255,255,255,.05); }
  .wt-wo + .wt-wo { margin-top: 4px; padding-top: 6px; border-top: 1px solid rgba(255,255,255,.07); }
  .wt-wo.done { opacity: .62; }
  .wt-wo.missed { opacity: .5; } .wt-wo.missed .wt-meta span { color: #fb7185; }
  .wt-day.click { cursor: pointer; } .wt-day.click:hover { filter: brightness(1.15); }
  .wt-day.past { opacity: .85; }

  .wt-icon { width: 24px; height: 24px; fill: none; stroke: var(--ic); stroke-width: 1.9; stroke-linecap: round; stroke-linejoin: round; }
  .wt-name { font-size: 12.5px; font-weight: 600; line-height: 1.2; width: 100%; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  .wt-meta { display: flex; flex-wrap: wrap; justify-content: center; gap: 0 5px; font-size: 11px; color: var(--muted, #8C95A6); }
  .wt-meta b { color: var(--ic); font-weight: 700; }
  .wt-level { display: inline-flex; gap: 3px; margin-top: 1px; }
  .wt-level i { width: 6px; height: 6px; border-radius: 2px; background: rgba(255,255,255,.13); }
  .wt-level i.on { background: var(--ic); }
  .wt-rest { margin: auto 0; font-size: 12px; color: var(--faint, #5A6273); }
  /* compact: when a tile is narrow (a phone's month grid) only the icon, duration and dots remain */
  .wt-day { container-type: inline-size; }
  @container (max-width: 74px) {
    .wt-name, .wt-meta span { display: none; }
    .wt-icon { width: 18px; height: 18px; }
    .wt-meta { font-size: 10px; } .wt-level { gap: 1.5px; } .wt-level i { width: 4px; height: 4px; border-radius: 1px; }
    .wt-dn { font-size: 10px; letter-spacing: .02em; }
  }  @media (max-width: 760px) {
    .wt-strip { display: flex; overflow-x: auto; scroll-snap-type: x proximity; scrollbar-width: none; margin: 0 -4px; padding: 2px 4px; }
    .wt-strip::-webkit-scrollbar { display: none; }
    .wt-day { flex: 0 0 92px; scroll-snap-align: start; }
  }`;
  const st = document.createElement('style'); st.textContent = css; document.head.append(st);
  window.WorkoutTiles = { strip, day, intensity };
})();
