# VPS watchdog (dead-man's switch for the home server)

Mission Control's VPS check (`vps_host` provider, every ~2 min, over Tailscale SSH) touches
`/var/lib/homeserver-watch/heartbeat` on the VPS. On the VPS, `/etc/cron.d/homeserver-watch` runs
`/usr/local/sbin/homeserver-watch` (copy: `deploy/homeserver-watch`) every 5 minutes: heartbeat older than
15 min → one Telegram alert; back → one recovery message. Bot settings in `/etc/homeserver-watch.env` (root, 600).

The VPS never connects to the home server — the heartbeat is pushed *to* it, so the tailnet isolation stays intact.
Catches: home server down, Mission Control stopped, Tailscale broken.
