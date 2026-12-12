"""Per-project providers: key numbers for the tile, plus checks that need project knowledge.

Each provider takes the context and its project's entry from projects.yaml, and returns (metrics, checks):
  metrics: [{"label", "value", "sub"?, "tone"?}]  — tone is good / bad / None
  checks:  [(label, Result)]
"""
from __future__ import annotations

import base64
import logging
import hashlib
import hmac
import json
import re
from pathlib import Path
import os
import shutil
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

from .checks import FAIL, OK, WARN, Result, ago, run

log = logging.getLogger(__name__)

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
    budget = get_json(f"{base}/api/insights/budget")
    cash = get_json(f"{base}/api/insights/cashflow")
    fire = get_json(f"{base}/api/fire")
    nw = get_json(f"{base}/api/networth")

    prev12 = ov["net_worth"] - ov["change_12m"]
    metrics: Metrics = [
        {"label": "Net worth", "value": compact(ov["net_worth"]),
         "sub": f"{'+' if ov['change_1m'] >= 0 else ''}{compact(ov['change_1m'])} last month"},
        {"label": "Last 12 months", "value": ("+" if ov["change_12m"] >= 0 else "") + compact(ov["change_12m"]),
         "sub": f"{ov['change_12m'] / prev12:+.0%} net worth" if prev12 > 0 else "", "tone": "good" if ov["change_12m"] >= 0 else "bad"},
    ]
    if "savings_rate" in kpis:
        metrics.append({"label": "Savings rate", "value": f"{kpis['savings_rate']['value']:.0%}",
                        "sub": f"{compact(cash.get('saved') or 0)} saved in 12 months",
                        "tone": "good" if kpis["savings_rate"].get("status") == "good" else None})
    spent, usual = budget.get("total") or 0, budget.get("avg_total") or 0
    over = sorted((l for l in budget.get("lines") or [] if (l.get("diff") or 0) > 0), key=lambda l: -l["diff"])
    metrics.append({"label": f"Spent in {time.strftime('%b', time.strptime(budget['month'], '%Y-%m'))}" if budget.get("month") else "Spent last month",
                    "value": compact(spent),
                    "sub": (f"{(spent - usual) / usual:+.0%} vs usual" if usual else "") + (f" · {clip(over[0]['category'], 18)} +{compact(over[0]['diff'])}" if over else ""),
                    "tone": "bad" if usual and spent > usual * 1.15 else "good" if usual and spent < usual * 0.9 else None})
    inv = fire.get("investments_now")
    if inv:
        ret = kpis.get("return", {}).get("value")
        metrics.append({"label": "Investments", "value": compact(inv), "sub": f"{ret:+.1%} return, 12 months" if ret is not None else ""})
    scen = next((x for x in fire.get("scenarios") or [] if x.get("rate") == 0.04 and x.get("with_mortgage")), None) or (fire.get("scenarios") or [None])[0]
    if scen and scen.get("fire_month"):
        metrics.append({"label": "Financial freedom", "value": scen["fire_month"][:4],
                        "sub": f"{scen.get('progress_now', 0):.0%} of the way, at today's pace"})

    # net worth over the last 24 months for the tile's chart
    months = nw.get("months") or []
    totals = [sum((nw["buckets"][b][i] or 0) for b in nw["buckets"]) for i in range(len(months))]
    ctx.store.put(f"panel:{project['id']}", {"nw": [{"m": m, "v": round(v)} for m, v in zip(months[-24:], totals[-24:])]})

    # No "latest import" age check: bank files are imported when it suits (the daily import timer is watched).
    return metrics, []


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

    # The Focus panel at the top: state, tokens and what the unlock form needs. The rest lives in focus-guard.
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
        "sites": st.get("sites") or [],                 # what an unlock can open (it opens only the chosen ones)
        "open_sites": {d: v for d, v in (st.get("open_sites") or {}).items() if v},
    })
    metrics: Metrics = [
        {"label": "Tokens", "value": str(st["balance"]["total"]),
         "sub": f"{st['balance']['free']} free · {st['balance']['earned']} earned"},
        {"label": "Screen time today", "value": f"{sum(minutes.values())} min",
         "sub": " · ".join(f"{clip(s, 20)} {m}m" for m, s in top) or "nothing yet"},
        {"label": "Now", "value": "unlocked" if unlocked else "locked",
         "sub": ", ".join(f"{d}: {', '.join((st.get('open_sites') or {}).get(d) or ['all'])} until {time.strftime('%H:%M', time.localtime(t))}"
                          for d, t in unlocked.items())
                or ", ".join(d for d, b in blocked.items() if b) + " blocked",
         "tone": "bad" if unlocked else "good"},
    ]
    # Browsers with the Focus Guard add-on (the work laptop): did they check in recently?
    checks: Checks = []
    seen = st.get("addon_seen") or {}
    for dev in [d for d, c in (cfg.get("devices") or {}).items() if c.get("addon")]:
        if dev not in seen:
            checks.append((f"Add-on: {dev}", Result(OK, "not connected yet — install the add-on and paste the link")))
            continue
        ago = time.time() - seen[dev]
        # it checks in every minute while Firefox runs; a day without means it's off or removed
        checks.append((f"Add-on: {dev}", Result(WARN if ago > 26 * 3600 else OK,
                                               f"last check-in {int(ago // 60)} min ago" if ago < 3600 else f"last check-in {ago / 3600:.0f} h ago")))
    return metrics, checks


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
mkdir -p /var/lib/homeserver-watch && touch /var/lib/homeserver-watch/heartbeat   # dead-man's switch: see deploy/vps-watchdog.md
echo "@@df"; df -P / | tail -1
echo "@@mem"; grep -E '^(MemTotal|MemAvailable):' /proc/meminfo
echo "@@load"; cat /proc/loadavg; nproc
echo "@@uptime"; cat /proc/uptime
echo "@@units"; systemctl is-active """ + " ".join(VPS_UNITS) + r"""
echo "@@failed"; systemctl --failed --no-legend --plain | awk '{print $1}' | head -5
echo "@@security"; sshd -T 2>/dev/null | grep -E '^(passwordauthentication|permitrootlogin) '; echo "f2b $(systemctl is-active fail2ban)"; echo "uu $(systemctl is-active unattended-upgrades)"; [ -f /var/run/reboot-required ] && echo "reboot $(stat -c %Y /var/run/reboot-required)"; fail2ban-client status sshd 2>/dev/null | awk -F'\t' '/Currently banned/ {print "banned " $2}'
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
    # Hardening (Dec 2026): it holds hot wallets and its SSH faces the internet — keys only, fail2ban, patched.
    sv = dict(l.split(" ", 1) for l in sec.get("security", []) if " " in l)
    weak = [x for x, bad in (("password logins on", sv.get("passwordauthentication") != "no"),
                             ("root password login on", sv.get("permitrootlogin") not in ("without-password", "prohibit-password", "no")),
                             ("fail2ban off", sv.get("f2b") != "active"), ("auto-updates off", sv.get("uu") != "active")) if bad]
    checks.append(("SSH hardening", Result(FAIL if weak else OK, ", ".join(weak) if weak else
                                           f"keys only, fail2ban on ({sv.get('banned', '0').strip()} banned), auto security updates")))
    if "reboot" in sv:
        days = (time.time() - float(sv["reboot"])) / 86400
        checks.append(("Reboot for updates", Result(WARN if days > 3 else OK, f"pending for {days:.0f} days" if days >= 1 else "pending (new kernel)")))
    else:
        checks.append(("Reboot for updates", Result(OK, "none pending")))
    return metrics, checks


# ---- training: intervals.icu is the hub (the coach writes plans there, devices write what was done) ---

def _intervals(path: str) -> Any:
    aid, key = os.environ["INTERVALS_ATHLETE_ID"], os.environ["INTERVALS_API_KEY"]
    auth = "Basic " + base64.b64encode(f"API_KEY:{key}".encode()).decode()
    return get_json(f"https://intervals.icu/api/v1/athlete/{aid}{path}", headers={"Authorization": auth}, timeout=20)


def _hours(seconds: float) -> str:
    h, m = divmod(int(seconds or 0) // 60, 60)
    return f"{h}h{m:02d}" if h else f"{m} min"


TRAINING_APP = "http://127.0.0.1:8400"   # the Training app (Tdeb96/training) on this server
PLAN_DUE_HOUR = 6   # the coach runs Sunday 21:00; the week's workouts must be in intervals.icu by Monday 06:00


def _rpe(text) -> float | None:
    """The target RPE a gym session's description names ("RPE 7"), for the intensity meter."""
    m = re.search(r"RPE\s*(\d+(?:\.\d)?)", text or "", re.I)
    return float(m.group(1)) if m else None


def training(ctx, project: dict) -> tuple[Metrics, Checks]:
    import datetime as dt
    if not (os.environ.get("INTERVALS_ATHLETE_ID") and os.environ.get("INTERVALS_API_KEY")):
        return [], [("intervals.icu key", Result(WARN, "add INTERVALS_ATHLETE_ID and INTERVALS_API_KEY to the env file"))]

    today = dt.date.today()
    monday = today - dt.timedelta(days=today.weekday())
    next_monday = monday + dt.timedelta(days=7)
    events = _intervals(f"/events?oldest={monday}&newest={next_monday + dt.timedelta(days=6)}")
    acts = _intervals(f"/activities?oldest={monday}&newest={today}")
    wellness = _intervals(f"/wellness?oldest={today - dt.timedelta(days=42)}&newest={today}")

    day = lambda x: str(x.get("start_date_local") or "")[:10]  # noqa: E731
    workouts = [e for e in events if e.get("category") == "WORKOUT"]
    this_week = [e for e in workouts if day(e) < str(next_monday)]
    next_week = [e for e in workouts if day(e) >= str(next_monday)]
    todays = [e for e in workouts if day(e) == str(today)]
    notes = [e for e in events if e.get("category") == "NOTE" and str(monday) <= day(e) < str(next_monday)]

    planned_s = sum(e.get("moving_time") or 0 for e in this_week)
    done_s = sum(a.get("moving_time") or 0 for a in acts)
    planned_load = sum(e.get("icu_training_load") or 0 for e in this_week)
    done_load = sum(a.get("icu_training_load") or 0 for a in acts)

    # wellness: newest day that has each value (overnight numbers can arrive late)
    def latest(field):
        for w in sorted(wellness, key=lambda w: w.get("id", ""), reverse=True):
            if w.get(field) not in (None, 0):
                return w.get(field)
        return None
    ctl, atl = latest("ctl"), latest("atl")
    form = (ctl - atl) if ctl is not None and atl is not None else None
    hrv, rhr, sleep = latest("hrv"), latest("restingHR"), latest("sleepSecs")

    if todays:
        w = todays[0]
        today_metric = {"label": "Today", "value": clip(w.get("name") or "Workout", 24),
                        "sub": " · ".join(x for x in [_hours(w.get("moving_time")) if w.get("moving_time") else "",
                                                     f"load {w['icu_training_load']}" if w.get("icu_training_load") else ""] if x) or "planned"}
    else:
        today_metric = {"label": "Today", "value": "rest", "sub": "nothing planned"}
    metrics: Metrics = [
        today_metric,
        {"label": "This week", "value": _hours(done_s),
         "sub": f"of {_hours(planned_s)} planned · load {done_load:.0f}/{planned_load:.0f}" if planned_s else f"{len(acts)} activities"},
        {"label": "Form", "value": f"{form:+.0f}" if form is not None else "—",
         "sub": f"fitness {ctl:.0f} · fatigue {atl:.0f}" if ctl is not None else "no wellness data",
         "tone": None if form is None else "bad" if form < -30 else "good" if form > -10 else None},
        {"label": "Last night", "value": f"HRV {hrv:.0f}" if hrv else "—",
         "sub": " · ".join(x for x in [f"rest HR {rhr:.0f}" if rhr else "", f"sleep {_hours(sleep)}" if sleep else ""] if x) or "no data"},
    ]

    # The panel: the week day by day, and the coach's note
    week = []
    for i in range(7):
        d = monday + dt.timedelta(days=i)
        week.append({
            "date": str(d),
            "planned": [{"name": clip(e.get("name") or "Workout", 40), "type": e.get("type"), "secs": e.get("moving_time"),
                         "load": e.get("icu_training_load")} for e in this_week if day(e) == str(d)],
            "done": [{"name": clip(a.get("name") or a.get("type") or "Activity", 40), "type": a.get("type"),
                      "secs": a.get("moving_time"), "load": a.get("icu_training_load")} for a in acts if day(a) == str(d)],
        })
    # Two-week calendar (this week and next), from the Training app so done/planned/missed match it exactly
    calendar = None
    try:
        cal = get_json(f"{TRAINING_APP}/api/calendar?start={monday}&end={monday + dt.timedelta(days=13)}", timeout=10)
        calendar = {
            "days": [{"date": d["date"],
                      "done": [{"name": clip(a["name"], 40), "sport": a["sport"], "secs": a["secs"], "load": a.get("load")} for a in d["done"]],
                      "planned": [{"id": p.get("id"), "name": clip(p["name"], 40), "sport": p["sport"], "secs": p["secs"], "done": p["done"],
                                   "load": p.get("load"), "rpe": _rpe(p.get("description"))} for p in d["planned"]],
                      "notes": [clip(n["name"], 60) for n in d["notes"]]} for d in cal["days"]],
            "weeks": cal["weeks"],
        }
    except Exception as e:  # noqa: BLE001 — the tile still works without it
        log.warning("training app calendar unavailable: %s", e)
    # The coach's weekly note: this week's, or — before it exists — the coming week's (posted Sunday 21:00)
    coach = None
    pool = [(e, day(e)) for e in events if e.get("category") == "NOTE"]
    for start, when in ((monday, ""), (next_monday, "Coming week")):
        end = start + dt.timedelta(days=7)
        hit = [e for e, d in pool if str(start) <= d < str(end)]
        if hit:
            coach = {"monday": str(start), "when": when, "title": clip(hit[0].get("name") or "", 80),
                     "text": clip(hit[0].get("description") or hit[0].get("name") or "", 900)}
            break
    # Where we are in the coach's season plan (~/projects/coach/plan/season.json)
    phase = None
    try:
        season = json.loads((Path.home() / "projects/coach/plan/season.json").read_text())
        wk = {w["week_of"]: w for w in season.get("weeks", [])}
        cur, nxt = wk.get(str(monday)), wk.get(str(next_monday))
        if cur:
            in_block = [w for w in season["weeks"] if w.get("block") == cur.get("block") and w.get("phase") == "build"]
            phase = {"label": cur["label"], "kind": cur["phase"], "of": len(in_block), "focus": clip(cur.get("focus", ""), 160),
                     "next": (nxt or {}).get("label"), "next_kind": (nxt or {}).get("phase"),
                     "test": next((t for t in season.get("tests", []) if not t.get("done") and t["date"] >= str(today)), None)}
    except (OSError, ValueError, KeyError):
        pass
    ctx.store.put(f"panel:{project['id']}", {
        "phase": phase,
        "calendar": calendar,
        "health": readiness(wellness, today),
        "week": week,
        "coach": coach,
        "note": clip((notes[0].get("description") or notes[0].get("name") or "") if notes else "", 600),
        "next_week_planned": len(next_week),
    })

    checks: Checks = []
    # Is the coach doing its job? A week must have its workouts by Monday 06:00.
    lt = time.localtime()
    started = not (lt.tm_wday == 0 and lt.tm_hour < PLAN_DUE_HOUR)
    if this_week:
        checks.append(("Coach: this week planned", Result(OK, f"{len(this_week)} workouts this week")))
    elif started:
        checks.append(("Coach: this week planned", Result(FAIL, "no workouts in intervals.icu this week — did the weekly coach run?")))
    else:
        checks.append(("Coach: this week planned", Result(OK, f"due Monday {PLAN_DUE_HOUR:02d}:00")))
    # The coach runs Sunday 21:00; next week is informational until Monday 06:00 (the red check above).
    checks.append(("Coach: next week", Result(OK, f"{len(next_week)} workouts planned" if next_week else "not planned yet (coach runs Sunday 21:00)")))
    newest = max((w.get("id", "") for w in wellness if w.get("ctl") is not None), default="")
    stale = (today - dt.date.fromisoformat(newest)).days if newest else 99
    checks.append(("Wellness synced", Result(OK if stale <= 1 else WARN, f"latest {newest or 'never'}")))
    return metrics, checks


# ---- readiness: a transparent score against your own 28-day baseline ----------------------------------

READINESS_PARTS = [  # (wellness field, label, weight, higher is better)
    ("hrv", "HRV", 0.40, True),
    ("restingHR", "Resting HR", 0.25, False),
    ("sleepScore", "Sleep score", 0.20, True),
]
FORM_WEIGHT = 0.15


def _score_day(rows: dict, day, baseline_days: int = 28) -> dict | None:
    """Readiness for one day, from that day's numbers vs the 28 days before it. ~50 is a normal day."""
    import datetime as dt
    import statistics
    today = rows.get(str(day))
    if not today:
        return None
    past = [rows[str(day - dt.timedelta(days=i))] for i in range(1, baseline_days + 1) if str(day - dt.timedelta(days=i)) in rows]
    parts, total, weights = [], 0.0, 0.0
    for field, label, weight, higher in READINESS_PARTS:
        value = today.get(field)
        hist = [r[field] for r in past if r.get(field) not in (None, 0)]
        if value in (None, 0) or len(hist) < 7:
            continue
        mean, sd = statistics.fmean(hist), statistics.pstdev(hist) or 1.0
        z = (value - mean) / sd * (1 if higher else -1)
        z = max(-2.5, min(2.5, z))
        total += weight * z; weights += weight
        parts.append({"label": label, "value": value, "baseline": round(mean, 1), "z": round(z, 2),
                      "good": z >= 0.3, "bad": z <= -0.7})
    ctl, atl = today.get("ctl"), today.get("atl")
    if ctl is not None and atl is not None:
        form = ctl - atl
        z = max(-2.0, min(1.0, (form + 10) / 10))   # form -10 is neutral; -30 pulls hard; above 0 helps a little
        total += FORM_WEIGHT * z; weights += FORM_WEIGHT
        parts.append({"label": "Form", "value": round(form), "baseline": None, "z": round(z, 2), "good": z >= 0.3, "bad": z <= -0.7})
    if weights < 0.4:   # not enough data to say anything
        return None
    score = round(max(0, min(100, 50 + 18 * total / weights)))
    return {"score": score, "parts": parts}


def readiness(wellness: list, today) -> dict:
    import datetime as dt
    rows = {w.get("id"): w for w in wellness if w.get("id")}
    day = today
    result = _score_day(rows, day)
    if result is None:   # last night's numbers not in yet: use yesterday
        day = today - dt.timedelta(days=1)
        result = _score_day(rows, day)
    history = []
    for i in range(13, -1, -1):
        d = today - dt.timedelta(days=i)
        r = rows.get(str(d)) or {}
        sc = _score_day(rows, d)
        history.append({"date": str(d), "score": sc["score"] if sc else None, "hrv": r.get("hrv"), "rhr": r.get("restingHR"),
                        "sleep_h": round(r["sleepSecs"] / 3600, 2) if r.get("sleepSecs") else None,
                        "sleep_score": r.get("sleepScore"), "steps": r.get("steps")})
    if result is None:
        return {"score": None, "history": history}
    s = result["score"]
    label = "Ready to train hard" if s >= 67 else "Normal day" if s >= 45 else "Go easy" if s >= 30 else "Rest day"
    last = rows.get(str(day)) or {}
    return {"score": s, "label": label, "date": str(day), "parts": result["parts"], "history": history,
            "sleep_h": round(last["sleepSecs"] / 3600, 2) if last.get("sleepSecs") else None,
            "sleep_score": last.get("sleepScore"), "hrv": last.get("hrv"), "rhr": last.get("restingHR"),
            "steps": (rows.get(str(today)) or {}).get("steps")}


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
    # The tailnet (VPN) as this server sees it: which devices are online right now
    ts = json.loads(run(["tailscale", "status", "--json"]) or "{}")
    me = ts.get("Self") or {}
    def dev(p, me=False):
        return {"name": clip((p.get("DNSName") or "").split(".")[0] or p.get("HostName"), 30), "online": True if me else bool(p.get("Online")), "tags": p.get("Tags") or [],
                "os": p.get("OS"), "ip": (p.get("TailscaleIPs") or [""])[0], "last_seen": p.get("LastSeen"), "self": me,
                "exit": bool(p.get("ExitNode")), "funnel": bool(p.get("Capabilities") and "funnel" in p.get("Capabilities"))}
    peers = [dev(p) for p in (ts.get("Peer") or {}).values()]
    ctx.store.put(f"panel:{project['id']}", {
        "tailnet": {"state": ts.get("BackendState"), "self_online": bool(me.get("Online", ts.get("BackendState") == "Running")),
                    "self": dev(me, True) if me else None,
                    "peers": peers, "online": sum(p["online"] for p in peers) + 1, "total": len(peers) + 1},
    })
    checks.append(("Tailnet", Result(OK if ts.get("BackendState") == "Running" else FAIL,
                                     f"{sum(p['online'] for p in peers) + 1} of {len(peers) + 1} devices online"
                                     if ts.get("BackendState") == "Running" else f"Tailscale is {ts.get('BackendState') or 'not answering'}")))
    # Security updates that only take effect after a reboot (kernel, libc)
    rr = Path("/var/run/reboot-required")
    if rr.exists():
        days = (time.time() - rr.stat().st_mtime) / 86400
        pkgs = Path("/var/run/reboot-required.pkgs")
        n = len(set(pkgs.read_text().split())) if pkgs.exists() else 0
        checks.append(("Reboot for updates", Result(WARN if days > 3 else OK, f"pending {days:.0f} days ({n} packages)")))
    else:
        checks.append(("Reboot for updates", Result(OK, "none pending")))
    # SSH: only reachable from the home network, but that includes the TV and smart devices — keys only
    pw = None
    for f in [Path("/etc/ssh/sshd_config.d") / x for x in sorted(os.listdir("/etc/ssh/sshd_config.d"))] + [Path("/etc/ssh/sshd_config")]:
        try:
            for line in f.read_text().splitlines():
                parts = line.split()
                if pw is None and len(parts) >= 2 and parts[0].lower() == "passwordauthentication":
                    pw = parts[1].lower()
        except OSError:
            pass
    checks.append(("SSH passwords", Result(OK if pw == "no" else WARN, "keys only" if pw == "no" else "password logins allowed (home network)")))
    return metrics, checks


# ---- coach: the training coach (~/projects/coach) — weekly review on Sunday 21:00, /coach on Telegram ----

COACH_STATE = Path.home() / ".local/state/coach"


def coach(ctx, project: dict) -> tuple[Metrics, Checks]:
    def read(name):
        try:
            return json.loads((COACH_STATE / name).read_text())
        except (OSError, ValueError):
            return None
    run_, st = read("last-run.json"), read("status.json")
    now = time.time()
    ago = lambda ts: (f"{int((now - ts) // 3600)} h ago" if now - ts < 86400 else f"{int((now - ts) // 86400)} d ago")  # noqa: E731
    metrics: Metrics = []
    if st:
        wk = time.strftime("%d %b", time.strptime(st["week_of"], "%Y-%m-%d"))
        metrics += [{"label": "This plan", "value": st.get("phase") or "—", "sub": f"week of {wk} · {st.get('verdict') or ''}".strip(" ·")},
                    {"label": "Next test", "value": (st.get("next_test") or "—").split(";")[0][:28], "sub": st.get("focus", "")[:90]}]
    if run_:
        metrics.append({"label": "Last review", "value": ago(run_["ts"]), "sub": (f"{run_.get('secs', 0) // 60} min · usage ≈ ${run_['cost']:.2f}" if run_.get("cost") else "")
                        if run_.get("ok") else "failed", "tone": None if run_.get("ok") else "bad"})
    if not run_:
        check = Result(OK, "no run yet — first review Sunday 21:00")
    elif not run_.get("ok"):
        check = Result(FAIL, f"last review failed: {run_.get('error', '')[:120]}")
    elif now - run_["ts"] > 8 * 86400:
        check = Result(WARN, f"no review for {int((now - run_['ts']) // 86400)} days")
    else:
        check = Result(OK, f"reviewed {ago(run_['ts'])}, planned the week of {run_.get('week_of')}")
    if st:
        ctx.store.put(f"panel:{project['id']}", {"status": st})
    return metrics, [("Weekly review", check)]


PROVIDERS: dict[str, tuple[Callable, int]] = {   # name -> (function, interval in seconds)
    "finance": (finance, 300),
    "focus_guard": (focus_guard, 60),
    "kraken": (kraken, 900),
    "whale": (whale, 120),
    "host": (host, 60),
    "vercel": (vercel, 300),
    "vps_host": (vps_host, 120),
    "training": (training, 600),
    "coach": (coach, 300),
}
