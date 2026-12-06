"""Per-project providers: key numbers for the tile, plus checks that need project knowledge.

Each provider takes the context and its project's entry from projects.yaml, and returns (metrics, checks):
  metrics: [{"label", "value", "sub"?, "tone"?}]  — tone is good / bad / None
  checks:  [(label, Result)]
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import shutil
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

from .checks import FAIL, OK, WARN, Result, ago, run

Metrics = list[dict[str, Any]]
Checks = list[tuple[str, Result]]


def get_json(url: str, headers: dict | None = None, timeout: float = 15) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "mission-control", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def money(value: float, unit: str = "kr", decimals: int = 0) -> str:
    s = f"{abs(value):,.{decimals}f}".replace(",", " ")
    sign = "−" if value < 0 else ""
    return f"{sign}${s}" if unit == "$" else f"{sign}€{s}" if unit == "€" else f"{sign}{s} {unit}"


def compact(value: float, unit: str = "kr") -> str:
    """1 837 015 -> '1.84M kr', so big numbers fit a tile."""
    a = abs(value)
    body = f"{a / 1e6:.2f}M" if a >= 1e6 else f"{a / 1e3:.0f}k" if a >= 1e4 else f"{a:,.0f}".replace(",", "\u202f")
    return ("−" if value < 0 else "") + f"{body} {unit}"


def signed(value: float, unit: str = "kr", decimals: int = 0) -> str:
    return ("+" if value >= 0 else "") + money(value, unit, decimals)


def clip(text: Any, n: int = 160) -> str:
    """Data from other machines is shown as plain text, and kept short."""
    text = str(text or "")
    return text if len(text) <= n else text[: n - 1] + "…"


# ---- personal finance --------------------------------------------------------------------------

def finance(ctx, project: dict) -> tuple[Metrics, Checks]:
    base = "http://127.0.0.1:8000"
    ov = get_json(f"{base}/api/overview")["kpi"]
    kpis = {k["id"]: k for k in get_json(f"{base}/api/insights/kpis")["items"]}
    log = get_json(f"{base}/api/import/log")
    metrics: Metrics = [
        {"label": "Net worth", "value": compact(ov["net_worth"]),
         "sub": f"{'+' if ov['change_1m'] >= 0 else ''}{compact(ov['change_1m'])} last month"},
    ]
    if "savings_rate" in kpis:
        k = kpis["savings_rate"]
        metrics.append({"label": "Savings rate", "value": f"{k['value']:.0%}", "sub": "last 12 months",
                        "tone": "good" if k.get("status") == "good" else None})
    if "emergency" in kpis:
        k = kpis["emergency"]
        metrics.append({"label": "Emergency fund", "value": f"{k['value']:.1f} mo",
                        "tone": "good" if k.get("status") == "good" else "bad" if k.get("status") == "bad" else None})
    checks: Checks = []
    if log:
        last = time.mktime(time.strptime(log[0]["ts"], "%Y-%m-%d %H:%M:%S"))
        days = (time.time() - last) / 86400
        status = FAIL if days > 14 else WARN if days > 7 else OK
        checks.append(("Latest import", Result(status, f"{log[0]['source']} import {ago(time.time() - last)}")))
    return metrics, checks


# ---- focus guard -------------------------------------------------------------------------------

FOCUS_URL = "http://100.107.143.11:8787"
FOCUS_CONFIG = os.path.expanduser("~/projects/focus-guard/config.toml")


def focus_guard(ctx, project: dict) -> tuple[Metrics, Checks]:
    import tomllib

    st = get_json(f"{FOCUS_URL}/api/status")
    report = get_json(f"{FOCUS_URL}/api/report?days=1")
    today = report.get(time.strftime("%Y-%m-%d"), {})
    per_device = today.get("dns_minutes") or {}
    minutes = {dev: sum(sites.values()) for dev, sites in per_device.items()}
    top = sorted(((m, site) for sites in per_device.values() for site, m in sites.items()), reverse=True)[:3]
    unlocked = st.get("unlocked_until") or {}
    blocked = st.get("blocked") or {}
    with open(FOCUS_CONFIG, "rb") as f:
        cfg = tomllib.load(f)

    # Everything the Focus panel at the top of the page shows (kept beside the generic metrics).
    ctx.store.put(f"panel:{project['id']}", {
        "balance": st.get("balance"),
        "unlocked_until": unlocked,
        "blocked": blocked,
        "quiet_now": bool(st.get("quiet_hours")),
        "quiet": [cfg.get("quiet_hours", {}).get("start"), cfg.get("quiet_hours", {}).get("end")],
        "token_minutes": cfg.get("tokens", {}).get("minutes", 30),
        "daily_tokens": cfg.get("tokens", {}).get("daily"),
        "bank_cap": cfg.get("tokens", {}).get("bank_cap"),
        "web_unlock": bool(cfg.get("server", {}).get("web_unlock")),
        "devices": list((cfg.get("devices") or {}).keys()),
        "services": list(cfg.get("block", {}).get("services") or []),
        "domains": list(cfg.get("block", {}).get("domains") or []),
        "attempts": dict(sorted((today.get("blocked_attempts") or {}).items(), key=lambda kv: -kv[1])[:8]),
        "minutes": minutes,
        "top": [{"site": clip(site, 30), "minutes": m} for m, site in top],
        "unlocked_minutes": today.get("unlocked_minutes", 0),
    })
    metrics: Metrics = [
        {"label": "Tokens", "value": str(st["balance"]["total"]),
         "sub": f"{st['balance']['free']} free · {st['balance']['earned']} earned"},
        {"label": "Screen time today", "value": f"{sum(minutes.values())} min",
         "sub": " · ".join(f"{clip(s, 20)} {m}m" for m, s in top) or "nothing yet"},
        {"label": "Now", "value": "unlocked" if unlocked else "locked",
         "sub": ", ".join(f"{d} until {time.strftime('%H:%M', time.localtime(t))}" for d, t in unlocked.items())
                or ", ".join(d for d, b in blocked.items() if b) + " blocked",
         "tone": "bad" if unlocked else "good"},
    ]
    return metrics, []


# ---- Kraken DCA --------------------------------------------------------------------------------

def _kraken(endpoint: str, data: dict | None = None) -> Any:
    key, secret = os.environ.get("KRAKEN_READ_KEY"), os.environ.get("KRAKEN_READ_SECRET")
    if not key or not secret:
        raise RuntimeError("KRAKEN_READ_KEY / KRAKEN_READ_SECRET not set")
    path = f"/0/private/{endpoint}"
    payload = {"nonce": str(int(time.time() * 1000)), **(data or {})}
    body = urllib.parse.urlencode(payload)
    digest = hashlib.sha256((payload["nonce"] + body).encode()).digest()
    sig = base64.b64encode(hmac.new(base64.b64decode(secret), path.encode() + digest, hashlib.sha512).digest())
    req = urllib.request.Request("https://api.kraken.com" + path, data=body.encode(),
                                 headers={"API-Key": key, "API-Sign": sig.decode(), "User-Agent": "mission-control"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        out = json.loads(resp.read())
    if out.get("error"):
        raise RuntimeError(f"Kraken: {out['error']}")
    return out["result"]


BUY_HOUR, BUY_GRACE_MIN = 4, 30   # the bot buys daily at 04:00


def kraken(ctx, project: dict) -> tuple[Metrics, Checks]:
    since = time.time() - 31 * 86400
    orders = [o for o in _kraken("ClosedOrders", {"start": int(since)})["closed"].values()
              if o["status"] == "closed" and o["descr"]["type"] == "buy"]
    orders.sort(key=lambda o: o["closetm"])
    day = lambda ts: time.strftime("%Y-%m-%d", time.localtime(ts))  # noqa: E731
    today, yesterday = day(time.time()), day(time.time() - 86400)
    n_today = sum(day(o["closetm"]) == today for o in orders)
    n_yesterday = sum(day(o["closetm"]) == yesterday for o in orders)
    spent_30 = sum(float(o["cost"]) for o in orders if o["closetm"] >= time.time() - 30 * 86400)

    balance = _kraken("Balance")
    btc = float(balance.get("XXBT", 0)) + float(balance.get("XBT.F", 0))
    price = float(get_json("https://api.kraken.com/0/public/Ticker?pair=XXBTZEUR")["result"]["XXBTZEUR"]["c"][0])

    metrics: Metrics = [
        {"label": "Bitcoin held", "value": money(btc * price, "€"), "sub": f"{btc:.5f} BTC at {money(price, '€')}"},
    ]
    eur = float(balance.get("ZEUR", 0))
    per_day = float(orders[-1]["cost"]) if orders else 5.0
    days_left = int(eur // per_day) if per_day else 0
    metrics.append({"label": "Cash for buys", "value": money(eur, "€"), "sub": f"{days_left} days of buys",
                    "tone": "bad" if days_left < 10 else None})
    if orders:
        last = orders[-1]
        metrics.append({"label": "Last buy", "value": money(float(last["cost"]), "€", 2),
                        "sub": f"{ago(time.time() - last['closetm'])} · {money(spent_30, '€')} in 30 days"})

    lt = time.localtime()
    past_buy_time = (lt.tm_hour, lt.tm_min) >= (BUY_HOUR, BUY_GRACE_MIN)
    if n_today > 1:
        res = Result(FAIL, f"bought {n_today}× today — a restart probably triggered an extra buy")
    elif n_yesterday > 1 and not past_buy_time:
        res = Result(FAIL, f"bought {n_yesterday}× yesterday")
    elif past_buy_time and n_today == 0:
        res = Result(FAIL, f"no buy today (due {BUY_HOUR:02d}:00)")
    elif not past_buy_time and n_yesterday == 0:
        res = Result(FAIL, "no buy yesterday")
    else:
        res = Result(OK, "one buy today" if n_today else "one buy yesterday")
    nxt = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, BUY_HOUR, 0, 0, 0, 0, -1))
    res.detail["next_run"] = nxt if nxt > time.time() else nxt + 86400
    cash = Result(FAIL if days_left < 3 else WARN if days_left < 10 else OK,
                  f"{money(eur, '€')} on Kraken covers {days_left} more days")
    return metrics, [("Exactly one buy a day", res), ("Cash for buys", cash)]


# ---- Memebox trading (VPS, read through Tailscale SSH) -----------------------------------------

VPS = "root@100.81.221.11"
VPS_SCRIPT = r"""
for p in health money livemoney alerts; do
  echo "@@$p"; curl -s -m 15 "http://127.0.0.1:8765/api/$p"; echo
done
"""


def _vps_sections() -> dict[str, str]:
    out = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", VPS, VPS_SCRIPT], timeout=60)
    if "@@health" not in out:
        raise RuntimeError("no answer from the VPS over Tailscale SSH")
    sections, current = {}, None
    for line in out.splitlines():
        if line.startswith("@@"):
            current = line[2:].strip()
            sections[current] = ""
        elif current:
            sections[current] += line + "\n"
    return sections


def _loads(text: str) -> dict:
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def whale(ctx, project: dict) -> tuple[Metrics, Checks]:
    s = _vps_sections()
    health, mon, live, alerts = (_loads(s.get(k, "")) for k in ("health", "money", "livemoney", "alerts"))
    checks: Checks = []
    metrics: Metrics = []

    today = live.get("today") or {}
    if isinstance(today, dict) and "net_usd" in today:
        t_net = float(today.get("net_usd") or 0)
        metrics.append({"label": "Live today", "value": signed(t_net, "$", 2),
                        "sub": f"{int(today.get('n') or 0)} bets today",
                        "tone": "good" if t_net > 0 else "bad" if t_net < 0 else None})
    m = live.get("money") or {}
    if m:
        net = float(m.get("net_usd", 0))
        metrics.append({"label": "Live, all time", "value": signed(net, "$"),
                        "sub": f"{int(m.get('n', 0)):,} bets · gas {money(float(m.get('gas_usd', 0)), '$')}",
                        "tone": "good" if net >= 0 else "bad"})
    st = mon.get("status") or {}
    if st:
        px = float(st.get("eth_usd") or live.get("px_now") or 0)
        bal = float(st.get("balance_eth", 0))
        metrics.append({"label": "Wallet", "value": money(bal * px, "$"), "sub": f"{bal:.4f} ETH"})
        left = float((st.get("budget_cover") or {}).get("left_to_lose_eth", 0))
        metrics.append({"label": "Loss budget left", "value": money(left * px, "$"),
                        "sub": " · ".join(clip(x, 24) for x in (st.get("strategies") or [])[:3]) or "no strategy"})
        hb = st.get("heartbeat")
        if hb:
            age = time.time() - float(hb)
            checks.append(("Trading engine heartbeat",
                           Result(FAIL if age > 600 else WARN if age > 120 else OK, f"last beat {ago(age)}")))

    if health:
        errs = (health.get("sampler") or {}).get("errors", 0)
        checks.append(("Dashboard health", Result(OK if health.get("ok") and not errs else WARN,
                                                  "ok" if health.get("ok") and not errs else f"{errs} sampler errors")))
    else:
        checks.append(("Dashboard health", Result(FAIL, "dashboard did not answer")))

    active = alerts.get("active") or []
    if isinstance(active, list):
        crit = [a for a in active if isinstance(a, dict) and a.get("severity") == "critical"]
        warn = [a for a in active if isinstance(a, dict) and a.get("severity") == "warning"]
        first = crit[0] if crit else warn[0] if warn else None
        # The trading system's own alerts are research/parity findings: shown here, not paged.
        checks.append(("Trading system alerts", Result(
            WARN if active else OK,
            f"{len(crit)} critical, {len(warn)} warnings" + (f" — {clip(first.get('title'), 120)}" if first else "")
            if active else "none")))

    return metrics, checks


# ---- the VPS itself (same one-way Tailscale SSH pull) -------------------------------------------

VPS_UNITS = ["tailscaled", "cloudflared-money", "whale-orders", "whale-watchdog.timer", "claude-rc"]
VPS_HOST_SCRIPT = r"""
echo "@@df"; df -P / | tail -1
echo "@@mem"; grep -E '^(MemTotal|MemAvailable):' /proc/meminfo
echo "@@load"; cat /proc/loadavg; nproc
echo "@@uptime"; cat /proc/uptime
echo "@@units"; systemctl is-active """ + " ".join(VPS_UNITS) + r"""
echo "@@failed"; systemctl --failed --no-legend --plain | awk '{print $1}' | head -5
"""


def vps_host(ctx, project: dict) -> tuple[Metrics, Checks]:
    out = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", VPS, VPS_HOST_SCRIPT], timeout=60)
    if "@@df" not in out:
        raise RuntimeError("no answer from the VPS over Tailscale SSH")
    sec, cur = {}, None
    for line in out.splitlines():
        if line.startswith("@@"):
            cur = line[2:].strip(); sec[cur] = []
        elif cur and line.strip():
            sec[cur].append(line.strip())
    df = sec["df"][0].split()
    used_pct = int(df[4].rstrip("%")) / 100
    free_gb = int(df[3]) * 1024 / 1e9
    mem = {l.split(":")[0]: int(l.split()[1]) for l in sec["mem"]}
    avail_gb = mem["MemAvailable"] / 1024 / 1024
    total_gb = mem["MemTotal"] / 1024 / 1024
    load1, cores = float(sec["load"][0].split()[0]), int(sec["load"][1])
    up = float(sec["uptime"][0].split()[0])
    states = dict(zip(VPS_UNITS, sec.get("units", [])))
    down = [u for u in VPS_UNITS if states.get(u) != "active"]
    failed = [clip(u, 40) for u in sec.get("failed", [])]

    metrics: Metrics = [
        {"label": "Disk", "value": f"{used_pct:.0%}", "sub": f"{free_gb:.0f} GB free", "tone": "bad" if used_pct > .85 else None},
        {"label": "Memory free", "value": f"{avail_gb:.0f} GB", "sub": f"of {total_gb:.0f} GB · load {load1:.2f}/{cores}"},
        {"label": "Up", "value": f"{up / 86400:.0f} days", "sub": "since " + time.strftime("%d %b", time.localtime(time.time() - up))},
    ]
    checks: Checks = [
        ("Disk space", Result(FAIL if used_pct > .95 else WARN if used_pct > .85 else OK, f"{used_pct:.0%} used, {free_gb:.0f} GB free")),
        ("Memory", Result(WARN if avail_gb < 1 else OK, f"{avail_gb:.1f} GB available")),
        ("Load", Result(WARN if load1 > cores * 1.5 else OK, f"{load1:.2f} on {cores} cores")),
        ("Services", Result(FAIL if "cloudflared-money" in down or "tailscaled" in down else WARN if down else OK,
                            f"not running: {', '.join(down)}" if down else "tunnel, tailscale, orders, watchdog, Claude: all running")),
        ("Failed units", Result(WARN if failed else OK, ", ".join(failed) if failed else "none")),
    ]
    return metrics, checks


# ---- Vercel apps -------------------------------------------------------------------------------

VERCEL_STATES = {"READY": OK, "BUILDING": OK, "QUEUED": OK, "INITIALIZING": OK, "ERROR": FAIL, "CANCELED": WARN}


def vercel(ctx, project: dict) -> tuple[Metrics, Checks]:
    """Deploy status from the Vercel API. projects.yaml: `vercel: prj_…` (project id)."""
    token = os.environ.get("VERCEL_TOKEN")
    if not token:
        raise RuntimeError("VERCEL_TOKEN not set")
    deps = get_json(f"https://api.vercel.com/v6/deployments?projectId={project['vercel']}&limit=30",
                    headers={"Authorization": f"Bearer {token}"})["deployments"]
    deps.sort(key=lambda d: d["createdAt"], reverse=True)
    prod = [d for d in deps if d.get("target") == "production"]
    previews = [d for d in deps if d.get("target") != "production"]
    msg = lambda d: clip(((d.get("meta") or {}).get("githubCommitMessage") or "").split("\n")[0], 70) or "manual deploy"  # noqa: E731
    state = lambda d: d.get("state") or d.get("readyState") or "?"  # noqa: E731
    age = lambda d: ago(time.time() - d["createdAt"] / 1000)  # noqa: E731

    metrics: Metrics = []
    checks: Checks = []
    if prod:
        last = prod[0]
        st = state(last)
        days = int((time.time() - last["createdAt"] / 1000) // 86400)
        metrics.append({"label": "Production", "value": "live" if st == "READY" else st.lower(),
                        "sub": msg(last), "tone": "good" if st == "READY" else "bad" if st == "ERROR" else None})
        metrics.append({"label": "Last deploy", "value": "today" if days == 0 else f"{days}d ago",
                        "sub": (last.get("meta") or {}).get("githubCommitRef") or "manual"})
        month = [d for d in prod if d["createdAt"] / 1000 > time.time() - 30 * 86400]
        metrics.append({"label": "Deploys, 30d", "value": str(len(month)),
                        "sub": f"{len(previews)} preview{'s' * (len(previews) != 1)} in history"})
        status = VERCEL_STATES.get(st, WARN)
        text = {"READY": "live", "BUILDING": "building now", "QUEUED": "queued", "ERROR": "build failed",
                "CANCELED": "canceled"}.get(st, st.lower())
        checks.append(("Production deploy", Result(status, f"{text}: {msg(last)} ({age(last)})")))
    else:
        checks.append(("Production deploy", Result(WARN, "no production deployments found")))

    # A failed preview isn't an outage, but it is the branch you (or Claude) are working on.
    if previews and state(previews[0]) == "ERROR":
        d = previews[0]
        checks.append(("Latest preview", Result(WARN, f"build failed on {(d.get('meta') or {}).get('githubCommitRef') or 'a branch'}: {msg(d)}")))
    elif previews:
        checks.append(("Latest preview", Result(OK, f"{state(previews[0]).lower()} ({age(previews[0])})")))
    return metrics, checks


# ---- the home server itself --------------------------------------------------------------------

def host(ctx, project: dict) -> tuple[Metrics, Checks]:
    du = shutil.disk_usage("/")
    pct = du.used / du.total
    mem = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in open("/proc/meminfo"))}
    avail_gb = mem["MemAvailable"] / 1024 / 1024
    load1 = float(open("/proc/loadavg").read().split()[0])
    up = float(open("/proc/uptime").read().split()[0])
    metrics: Metrics = [
        {"label": "Disk", "value": f"{pct:.0%}", "sub": f"{du.free / 1e9:.0f} GB free",
         "tone": "bad" if pct > 0.85 else None},
        {"label": "Memory free", "value": f"{avail_gb:.1f} GB", "sub": f"load {load1:.2f}"},
        {"label": "Up", "value": f"{up / 86400:.0f} days", "sub": "since " + time.strftime("%d %b", time.localtime(time.time() - up))},
    ]
    checks: Checks = [
        ("Disk space", Result(FAIL if pct > 0.95 else WARN if pct > 0.85 else OK, f"{pct:.0%} used")),
        ("Memory", Result(WARN if avail_gb < 0.3 else OK, f"{avail_gb:.1f} GB available")),
    ]
    return metrics, checks


PROVIDERS: dict[str, tuple[Callable, int]] = {   # name -> (function, interval in seconds)
    "finance": (finance, 300),
    "focus_guard": (focus_guard, 60),
    "kraken": (kraken, 900),
    "whale": (whale, 120),
    "host": (host, 60),
    "vercel": (vercel, 300),
    "vps_host": (vps_host, 120),
}
