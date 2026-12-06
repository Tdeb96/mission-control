# Mission Control

The landing page of the home server: every project's links, its key numbers and its health on one
page, with problems pushed to Telegram.

**Open it:** https://homeserverthijs.tailee828e.ts.net (tailnet only)

| | |
|---|---|
| Page + API | `mission_control/web.py`, `static/index.html` — read-only, except Focus lock/unlock (below) |
| What exists | `projects.yaml` — one entry per project: links, where it runs, checks |
| Checks | `checks.py` — systemd service, timer, http, TLS cert, tailnet peer |
| Key numbers | `providers.py` — finance, focus guard, Kraken DCA, Memebox trading, Vercel, host |
| Problems + alerts | `collector.py` — see below |

## Problems and alerts

- Each check runs on its own interval (default 60 s). It has to be unhealthy twice in a row before it
  becomes a problem, so one network blip doesn't page you.
- **Red (fail)** problems go to Telegram immediately, and again when they're fixed.
- **Yellow (warn)** problems show on the page and in the **08:00 digest**, but don't ping.

## Where the data comes from

| Project | How |
|---|---|
| Personal finance | its local API on `127.0.0.1:8000`, plus its systemd service and timers |
| Kraken DCA | Kraken API with a **read-only** key: exactly one buy a day, cash left for buys |
| Focus guard | its `/api/status` and `/api/report`, plus the block list from its `config.toml`. The Focus panel's **Lock now** and **Unlock** buttons pass through to focus-guard's own `/api/lock` and `/api/unlock`: focus-guard still requires a reason and refuses during quiet hours or without tokens. Only same-origin JSON POSTs are accepted. |
| Memebox trading | Tailscale SSH to the VPS (`root@100.81.221.11`), running a fixed set of `curl`s against the trading dashboard on the VPS's localhost. Pull only: the VPS can't reach the home server (Tailscale ACL, `tag:vps`). Everything it returns is treated as untrusted text. |
| Bloc, Recipes | HTTP check of the site, plus the Vercel API (`VERCEL_TOKEN`): production deploy state, last deploy, failed preview builds |
| TV dashboard | Home Assistant answers on :8123, DuckDNS certificate expiry |
| VPS | Same Tailscale SSH pull: disk, memory, load, uptime, its services (tunnel, tailscale, orders, watchdog, Claude) and failed units |

## Run

```bash
uv run python -m mission_control check    # run every check once, print, send nothing
uv run python -m mission_control digest    # print the morning digest
uv run pytest -q
```

Service: `deploy/mission-control.service` (user unit, `127.0.0.1:8100`), served on the tailnet with
`tailscale serve --bg --https=443 http://127.0.0.1:8100`. Personal finance moved to
`https://homeserverthijs.tailee828e.ts.net:8000` (`tailscale serve --bg --https=8000 http://127.0.0.1:8000`).

Secrets live in `~/.config/mission-control/env` (chmod 600, not in the repo):
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `KRAKEN_READ_KEY`, `KRAKEN_READ_SECRET`, `VERCEL_TOKEN`, `MC_ALLOWED_HOSTS`.
