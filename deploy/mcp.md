# Mission Control MCP

Read-only tools for Claude: `overview`, `project`, `health` (readiness), `training_week`,
`training_calendar`, `training_goals`, `finance`, `focus`. Service `mission-control-mcp` on 127.0.0.1:8101.

**Claude Code on this server** (one time):
```bash
claude mcp add --scope user --transport http mission-control http://127.0.0.1:8101/mcp
```

**Claude app / claude.ai** (custom connector) needs the endpoint on the internet, via Tailscale Funnel on
port 10000 (not 443: that would make Mission Control itself public):
```bash
tailscale funnel --bg --https=10000 http://127.0.0.1:8101
grep MCP_SECRET ~/.config/mission-control/env      # the secret path
```
Connector URL: `https://homeserverthijs.tailee828e.ts.net:10000/s/<MCP_SECRET>/mcp`
(claude.ai → Settings → Connectors → Add custom connector; no OAuth). From the internet only that path
answers; everything else is 404. The tools only read. Turn it off: `tailscale funnel --https=10000 off`.
Funnel must be allowed for the node in the tailnet policy (`nodeAttrs` with `"attr": ["funnel"]`).
