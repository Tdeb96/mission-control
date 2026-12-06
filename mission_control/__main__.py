"""python -m mission_control serve | check | digest | mcp | inbox"""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> None:
    """Secrets live outside the repo (~/.config/mission-control/env, chmod 600)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def main() -> None:
    ap = argparse.ArgumentParser(prog="mission_control")
    ap.add_argument("cmd", choices=["serve", "check", "digest", "mcp", "inbox"])
    ap.add_argument("--host", default=os.environ.get("MC_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MC_PORT", 8100)))
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    load_env(Path(os.environ.get("MC_ENV_FILE", Path.home() / ".config/mission-control/env")))

    from .collector import Collector
    from .store import Store

    config = yaml.safe_load((ROOT / "projects.yaml").read_text())
    store = Store(Path(os.environ.get("MC_DB", ROOT / "data/mission-control.db")))

    if args.cmd == "mcp":   # read-only MCP tools on their own port (see mcp_server.py)
        import uvicorn

        from .mcp_server import create_app as create_mcp
        uvicorn.run(create_mcp(store, config), host=args.host, port=args.port if args.port != 8100 else 8101,
                    log_level=os.environ.get("MC_MCP_LOG", "warning"), proxy_headers=True, forwarded_allow_ips="127.0.0.1")
        return
    if args.cmd == "inbox":  # Telegram -> Claude Code (see inbox.py)
        from .inbox import run
        run()
        return

    if args.cmd == "check":   # run everything once and print, without sending anything
        c = Collector(config, store, notify=lambda text: print("[telegram]", text) or False)
        c.run_all_now()
        for r in sorted(store.results(), key=lambda r: r["check_id"]):
            print(f"{r['status']:5} {r['check_id']:45} {r['message']}")
        for pid, m in store.metrics().items():
            print(pid, " | ".join(f"{i['label']}: {i['value']}" for i in m["items"]))
        return

    collector = Collector(config, store)
    if args.cmd == "digest":
        print(collector.digest())
        return

    import uvicorn

    from .web import create_app
    uvicorn.run(create_app(collector), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
