# Whale Desk theme

The Whale Desk (VPS, `/opt/whale/dash/static`, served on 127.0.0.1:8765 and money.sreuvers.nl) wears the
home-server design system through two added files and three lines in `index.html`:

- `homeserver.css` (this folder) → `/opt/whale/dash/static/homeserver.css`, loaded after `style.css`
- `backdrop.js` (from `mission_control/static/`) → `/opt/whale/dash/static/backdrop.js`
- `index.html`: Manrope font link, `<link rel="stylesheet" href="/homeserver.css">`, and
  `<canvas id="backdrop">` + `<script src="/backdrop.js" defer>` right after `<body>`.

The desk serves static files from disk, so changes are live without a restart. Its CSP allows only
same-origin scripts; backdrop.js starts its worker from its own URL for that reason.
Revert: `cp index.html.bak-20261208-theme index.html` on the VPS.
