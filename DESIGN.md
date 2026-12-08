# Home-server design system

One look for every home-server app: Mission Control, Training, Reader, Personal finance and the TV
dashboard. Live reference: **Mission Control → /design**. Source of the shared files: this repo
(`mission_control/static/backdrop.js`, `workout-tiles.js`); the other apps hold copies.

## Principles
1. **Concise.** Every word carries a number, a decision or an instruction. No filler, no restating.
2. **Dark glass over a living background.** Content sits on frosted cards; the Game of Life runs behind.
3. **Readable first.** Text never sits directly on bright cells: cards blur, page panels tint.
4. **Fast on a phone.** Animation runs in a worker; blur only on small elements.
5. **Never** a coloured accent bar on the side of a card, callout or menu item. Use a tint, a full border,
   a filled pill or an icon.

## Tokens
| Token | Value | Use |
|---|---|---|
| `--bg` | `#04060d` | page behind everything |
| card fill | `rgba(9, 13, 24, .62)` | dark glass: calm over the backdrop |
| `--glass-2` | `rgba(255,255,255,.1)` | hover, chips |
| `--stroke` | `rgba(255,255,255,.12)` | every 1px border |
| `--text` | `#f3f6fb` | primary text |
| `--muted` | `rgba(232,238,250,.64)` | secondary text |
| `--faint` | `rgba(232,238,250,.42)` | labels, axis text |
| `--ok` / `--warn` / `--fail` | `#4ade80` / `#facc15` / `#fb7185` | status, deltas |
| `--blue` | `#38bdf8` | links, focus, charts' first series |
| Chart series | `#38bdf8 #fb923c #34d399 #facc15 #f472b6 #4ade80 #a78bfa #fb7185` | fixed per entity, never per rank |
| Intensity | recovery `#60A5FA` · endurance `#4ADE80` · tempo `#FACC15` · threshold `#FB923C` · max `#F87171` | workouts |
| Life colonies | hues 188 · 312 · 96 · 38 (cyan, magenta, lime, amber), drifting | backdrop |

Type: **Manrope** 400–800, tabular figures (`font-feature-settings: "tnum"`). Page title 24–30px/800,
card title 15.5px/700, labels 11–12px/800 uppercase +0.1em tracking, body 13–14.5px.
Radii: cards 18px, page panel 28px, pills/chips 999px, small tiles 14px.

## Surfaces
- **Card** — `background: rgba(9, 13, 24, .62); border: 1px solid var(--stroke); border-radius: 18px;
  backdrop-filter: blur(16px) saturate(170%)` (phones: `blur(8px) saturate(150%)` via `body.neon-lite`).
- **Page panel / window** — `rgba(4, 6, 13, .66)` tint, border, **no blur** (iOS Safari darkens tall blurs).
- **Sheet** (dialog) — `rgba(14,20,34,.78)` + blur 18px, centred; bottom sheet on phones.
- **Solid surface** — `rgba(15,21,36,.94)`: tooltips, menus, sticky table headers.

## Components
- **Pill button** — glass pill; primary = `rgba(255,255,255,.92)` with dark text.
- **Status chip** — dot + name + detail (`Home server · disk 56%`); opens a sheet.
- **Badge** — ok/warn/fail fill, 11.5px/800.
- **Metric** — label (muted) · value (big, tabular) · sub (one line).
- **Today link** — tinted yellow bar: `TODAY · Tempo 2x15 · 1h →`; green when done, grey on rest days.
- **Workout tile** (`workout-tiles.js`) — day · sport icon · name · duration in intensity colour · label ·
  5-dot meter. Same rules as the TV card.
- **Phase chip** — `Build 3 of 3` (blue) / `Recovery · deload` (green) + one short line.
- **Menu** — glass rail (desktop) / glass pill row (phone); the active item is a filled white pill.

## Background (`backdrop.js`)
Colourful Game of Life (B3/S23, four colonies, QuadLife colouring): newborns flash, trails fade, soft
bloom, palette drifts; visitors arrive when it goes quiet; still lifes fade and crumble after ~20 s.
Drag to paint, tap to seed (only on the background, never through cards).
- Page: `<canvas id="backdrop"></canvas><script src="backdrop.js" defer></script>`
  plus `#backdrop { position: fixed; inset: 0; z-index: -3; pointer-events: none }`.
- Elsewhere: `NeonBackdrop.mount(canvas, { tv: true })`; `NeonBackdrop.pause(true)` hides and stops it
  (Reader does this while a book is open).
- Runs in a Web Worker (OffscreenCanvas, blob URL — works cross-origin, e.g. the cast receiver).
  Phones/TV 30 fps, desktop 48; a governor drops bloom, then frame rate. Reduced motion: one still frame.

## Gotchas
- Vite's CSS minifier drops unprefixed `backdrop-filter` → put glass rules in `index.html` `<style>`
  (Reader, Personal finance).
- Bump `?v=` on `/local/backdrop.js` and the Lovelace resource for the TV card, or the TV keeps its cache.
