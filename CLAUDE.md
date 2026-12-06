# Mission Control — notes for Claude

Read README.md first. Rules that aren't obvious from the code:

- **The page is read-only, with one exception:** `POST /api/focus/lock` and `/api/focus/unlock` pass
  through to focus-guard (the user asked for quick actions). focus-guard keeps every rule (reason,
  tokens, quiet hours, `web_unlock`); Mission Control adds none and bypasses none. POSTs must be
  same-origin JSON (checked in `host_guard`). Don't add other actions without the user asking.
- **The VPS is isolated on purpose.** It is `tag:vps` in the Tailscale ACL and can start no connection to
  any other device; the policy's `tests` enforce that. Mission Control *pulls* from it over Tailscale SSH.
  Never add anything that makes the VPS push to the home server, and never expose the VPS dashboard
  (127.0.0.1:8765, protected by Cloudflare Access publicly) on the tailnet.
- **Data from other machines is untrusted.** Providers clip strings; the page only ever uses `textContent`.
- **Secrets stay in `~/.config/mission-control/env`.** Never log exception text from a Telegram call:
  it holds the bot token in the URL.
- systemd here is 249: no `systemctl show --timestamp=unix`; timestamps are parsed from local time.
- Adding a project = an entry in `projects.yaml` (+ a provider in `providers.py` for key numbers).
- After a change: `uv run pytest -q`, `uv run python -m mission_control check`, then
  `systemctl --user restart mission-control`, commit and push.
