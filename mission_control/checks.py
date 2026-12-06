"""Generic checks, configured per project in projects.yaml. Each returns a Result."""
from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Result:
    status: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)


def run(cmd: list[str], timeout: float = 20) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False).stdout


def systemctl_show(unit: str, user: bool, props: list[str]) -> dict[str, str]:
    cmd = ["systemctl", *(["--user"] if user else []), "show", unit, "-p", ",".join(props)]
    out = run(cmd)
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def _unix(value: str) -> float | None:
    """systemd prints local time like 'Sun 2026-12-06 12:30:03 CET', or '' / 'n/a' when unset.
    (systemd 249 has no --timestamp=unix.)"""
    m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", value or "")
    return time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")) if m else None


def ago(seconds: float) -> str:
    seconds = max(0, seconds)
    if seconds < 90:
        return f"{int(seconds)}s ago"
    if seconds < 5400:
        return f"{int(seconds // 60)} min ago"
    if seconds < 172800:
        return f"{seconds / 3600:.0f}h ago"
    return f"{seconds / 86400:.0f} days ago"


# ---- check types -------------------------------------------------------------------------------

def check_systemd(cfg: dict, ctx) -> Result:
    unit, user = cfg["unit"], cfg.get("user", False)
    p = systemctl_show(unit, user, ["ActiveState", "SubState", "NRestarts", "ActiveEnterTimestamp", "LoadState"])
    if p.get("LoadState") == "not-found":
        return Result(FAIL, f"{unit} is not installed")
    state = p.get("ActiveState", "?")
    since = _unix(p.get("ActiveEnterTimestamp", ""))
    detail = {"state": f"{state}/{p.get('SubState', '?')}", "since": since}
    if state != "active":
        return Result(FAIL, f"{unit} is {state}", detail)

    # Restarts: systemd only counts since boot, so keep a 24h trail of the counter to see recent ones.
    restarts = int(p.get("NRestarts") or 0)
    key = f"restarts:{unit}"
    trail = [x for x in ctx.store.get(key, []) if x[0] > time.time() - 86400]
    if trail and restarts < trail[-1][1]:   # counter reset (reboot)
        trail = []
    trail.append([time.time(), restarts])
    ctx.store.put(key, trail)
    recent = restarts - trail[0][1]
    detail["restarts_24h"] = recent
    if recent > 5:
        return Result(FAIL, f"restarted {recent}× in 24h", detail)
    if recent > 0:
        return Result(WARN, f"restarted {recent}× in 24h", detail)
    return Result(OK, f"running since {ago(time.time() - since)}" if since else "running", detail)


def check_timer(cfg: dict, ctx) -> Result:
    unit, user = cfg["unit"], cfg.get("user", False)
    t = systemctl_show(f"{unit}.timer", user, ["ActiveState", "LastTriggerUSec", "NextElapseUSecRealtime"])
    s = systemctl_show(f"{unit}.service", user, ["Result", "ExecMainStatus", "ExecMainExitTimestamp"])
    last, nxt = _unix(t.get("LastTriggerUSec", "")), _unix(t.get("NextElapseUSecRealtime", ""))
    detail = {"last_run": last, "next_run": nxt, "result": s.get("Result")}
    if t.get("ActiveState") != "active":
        return Result(FAIL, f"timer {unit} is {t.get('ActiveState', '?')}", detail)
    if s.get("Result") not in ("success", None):
        return Result(FAIL, f"last run failed ({s.get('Result')}, exit {s.get('ExecMainStatus')})", detail)
    if last is None:
        return Result(WARN, "has not run yet", detail)
    age_h = (time.time() - last) / 3600
    if age_h > cfg.get("max_age_h", 25):
        return Result(FAIL, f"last ran {ago(time.time() - last)}", detail)
    return Result(OK, f"ran {ago(time.time() - last)}", detail)


def check_http(cfg: dict, ctx) -> Result:
    url = cfg["url"]
    req = urllib.request.Request(url, headers={"User-Agent": "mission-control", **cfg.get("headers", {})})
    context = ssl._create_unverified_context() if cfg.get("insecure") else None
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=cfg.get("timeout", 15), context=context) as resp:
            code = resp.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # noqa: BLE001 — any network failure is "down"
        return Result(FAIL, f"unreachable ({type(e).__name__})", {"url": url})
    ms = int((time.monotonic() - start) * 1000)
    detail = {"code": code, "ms": ms}
    if code > cfg.get("max_status", 399):
        return Result(FAIL, f"HTTP {code}", detail)
    if ms > cfg.get("slow_ms", 5000):
        return Result(WARN, f"slow: {ms} ms", detail)
    return Result(OK, f"HTTP {code} in {ms} ms", detail)


def check_cert(cfg: dict, ctx) -> Result:
    path = Path(os.path.expanduser(cfg["path"]))
    if not path.exists():
        return Result(FAIL, "certificate file missing")
    out = run(["openssl", "x509", "-enddate", "-noout", "-in", str(path)]).strip()
    try:
        end = datetime.strptime(out.split("=", 1)[1], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
    except (IndexError, ValueError):
        return Result(WARN, "could not read the certificate")
    days = (end - datetime.now(timezone.utc)).days
    detail = {"expires": end.timestamp(), "days_left": days}
    if days < 5:
        return Result(FAIL, f"expires in {days} days", detail)
    if days < cfg.get("warn_days", 14):
        return Result(WARN, f"expires in {days} days — renewal may be failing", detail)
    return Result(OK, f"valid for {days} more days", detail)


def check_peer(cfg: dict, ctx) -> Result:
    data = json.loads(run(["tailscale", "status", "--json"]) or "{}")
    for peer in (data.get("Peer") or {}).values():
        if cfg["ip"] in peer.get("TailscaleIPs", []):
            if peer.get("Online"):
                return Result(OK, f"{peer.get('HostName')} online")
            return Result(FAIL, f"{peer.get('HostName')} offline")
    return Result(FAIL, "not on the tailnet")


CHECKS: dict[str, Callable[[dict, Any], Result]] = {
    "systemd": check_systemd,
    "timer": check_timer,
    "http": check_http,
    "cert": check_cert,
    "peer": check_peer,
}


def check_label(cfg: dict) -> str:
    return cfg.get("label") or cfg.get("unit") or cfg.get("url") or cfg["type"]
