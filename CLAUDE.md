# Mission Control — notes for Claude

Read README.md first. Rules that aren't obvious from the code:

- **The page is read-only.** No endpoint may change state on any machine. Actions (unlock, restart,
  deploy) belong to a later, authenticated channel, not to a GET page on the tailnet.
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
