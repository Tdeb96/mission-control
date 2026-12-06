# Mission Control MCP

Read-only tools for Claude: `overview`, `project`, `health` (readiness), `training_week`,
`training_calendar`, `training_goals`, `finance`, `focus`. Service `mission-control-mcp` on 127.0.0.1:8101.

**Claude Code on this server** (one time):
```bash
claude mcp add --scope user --transport http mission-control http://127.0.0.1:8101/mcp
```

**Claude app / claude.ai** (custom connector) needs the endpoint on the internet on port 443 (claude.ai
doesn't connect to other ports). Funnel on the main node's 443 would make Mission Control, Reader and
Training public, so a second, separate Tailscale node in userspace mode serves only the MCP
(`deploy/mcp-funnel.service`, hostname `mission-control-mcp`):
```bash
cp deploy/mcp-funnel.service ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now mcp-funnel
T="tailscale --socket=$HOME/.local/state/mcp-funnel/tailscaled.sock"
$T up --hostname=mission-control-mcp --accept-dns=false     # open the login link once
$T funnel --bg --https=443 http://127.0.0.1:8101
```
Connector URL: `https://mission-control-mcp.tailee828e.ts.net/s/<MCP_SECRET>/mcp` (no OAuth).
From the internet only that path answers; everything else is 404. The tools only read.

New secret: replace `MCP_SECRET` in `~/.config/mission-control/env`, `systemctl --user restart mission-control-mcp`,
update the connector URL. Off: `$T funnel --https=443 off` or `systemctl --user disable --now mcp-funnel`.
Debug: `MC_MCP_LOG=info` (a drop-in in `mission-control-mcp.service.d/`) logs every request.
