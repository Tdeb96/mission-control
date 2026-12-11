"""Runs every check and provider on its own interval, turns failures into problems, and alerts on Telegram.

Problem rules
  - a check has to be unhealthy `confirm` runs in a row (default 2) before it becomes a problem, so one
    network blip doesn't page you
  - a FAIL problem is sent to Telegram right away, and again when it is resolved
  - a WARN problem shows on the page and in the 08:00 digest, but doesn't ping
  - an acknowledged problem is closed quietly and stays away while the check says the same thing
    (numbers aside), for up to ACK_DAYS; it comes back when it gets worse (WARN → FAIL), when the message
    changes (e.g. a different alarm), or when it clears and later fails again
"""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from . import telegram
from .checks import CHECKS, FAIL, OK, WARN, Result, check_label
from .providers import PROVIDERS
from .store import Store

log = logging.getLogger(__name__)

DEFAULT_INTERVAL = 60
DIGEST_HOUR = 8
ACK_DAYS = 7


def ack_signature(message: str) -> str:
    """What has to stay the same for an acknowledgement to hold: the message without its numbers."""
    return re.sub(r"[\d.,:]+", "#", message or "").strip()


@dataclass
class Job:
    key: str
    project: dict
    interval: int
    fn: Callable[[], None]


class Collector:
    def __init__(self, config: dict, store: Store, notify: Callable[[str], bool] = telegram.send):
        self.config, self.store, self.notify = config, store, notify
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="check")
        self.running: set[str] = set()
        self.last_run: dict[str, float] = {}
        self.lock = threading.Lock()
        self.jobs = self._build_jobs()
        store.drop_results_except({cid for j in self.jobs for cid in self._check_ids(j)})

    # ---- job list --------------------------------------------------------------------------------
    def _build_jobs(self) -> list[Job]:
        jobs = []
        for p in self.config["projects"]:
            for i, c in enumerate(p.get("checks", [])):
                cid = f"{p['id']}:{check_label(c)}"
                jobs.append(Job(cid, p, c.get("interval", DEFAULT_INTERVAL),
                                lambda p=p, c=c, cid=cid: self._run_check(p, c, cid)))
            if p.get("provider"):
                fn, interval = PROVIDERS[p["provider"]]
                jobs.append(Job(f"{p['id']}:provider", p, interval,
                                lambda p=p, fn=fn: self._run_provider(p, fn)))
        return jobs

    def _check_ids(self, job: Job) -> list[str]:
        if job.key.endswith(":provider"):   # provider check ids are only known after a run
            return [r["check_id"] for r in self.store.results() if r["check_id"].startswith(job.project["id"] + ":")]
        return [job.key]

    # ---- running ---------------------------------------------------------------------------------
    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        for job in self.jobs:
            with self.lock:
                if job.key in self.running or now - self.last_run.get(job.key, 0) < job.interval:
                    continue
                self.running.add(job.key)
                self.last_run[job.key] = now
            self.pool.submit(self._guard, job)
        self._maybe_digest()
        if int(now) % 3600 < 15:
            self.store.prune()

    def run_all_now(self) -> None:
        """Run every job once and wait (used at startup and by the CLI)."""
        futures = [self.pool.submit(self._guard, j) for j in self.jobs]
        for f in futures:
            f.result()

    def run_now(self, key: str) -> None:
        """Run one job right away and wait (e.g. refresh Focus after an unlock)."""
        for job in self.jobs:
            if job.key == key:
                self.pool.submit(self._guard, job).result(timeout=60)

    def _guard(self, job: Job) -> None:
        try:
            job.fn()
        except Exception:  # noqa: BLE001
            log.exception("job %s crashed", job.key)
        finally:
            with self.lock:
                self.running.discard(job.key)
                self.last_run[job.key] = time.time()

    def _run_check(self, project: dict, cfg: dict, cid: str) -> None:
        try:
            res = CHECKS[cfg["type"]](cfg, self)
        except Exception as e:  # noqa: BLE001
            res = Result(FAIL, f"check crashed: {type(e).__name__}: {str(e)[:120]}")
        self.record(project, cid, check_label(cfg), res, cfg.get("confirm", 2))

    def _run_provider(self, project: dict, fn: Callable) -> None:
        pid = project["id"]
        try:
            metrics, checks = fn(self, project)
        except Exception as e:  # noqa: BLE001
            log.warning("provider %s failed: %s", pid, e)
            self.record(project, f"{pid}:data", "Key numbers", Result(FAIL, f"could not fetch: {str(e)[:140]}"), 3)
            return
        self.record(project, f"{pid}:data", "Key numbers", Result(OK, "fetched"), 3)
        self.store.save_metrics(pid, metrics, time.time())
        for label, res in checks:
            self.record(project, f"{pid}:{label}", label, res, 2)
        keep = {f"{pid}:data"} | {f"{pid}:{label}" for label, _ in checks} \
            | {f"{pid}:{check_label(c)}" for c in project.get("checks", [])}
        self.store.drop_project_results_except(pid, keep)

    # ---- problems --------------------------------------------------------------------------------
    # ---- acknowledgements ------------------------------------------------------------------------
    def acks(self) -> dict:
        return self.store.get("acks") or {}

    def acknowledge(self, cid: str, days: float = ACK_DAYS) -> dict:
        r = next((x for x in self.store.results() if x["check_id"] == cid), None)
        if not r or r["status"] == OK:
            raise ValueError("nothing to acknowledge")
        acks = self.acks()
        acks[cid] = {"sig": ack_signature(r["message"]), "status": r["status"], "at": time.time(), "until": time.time() + days * 86400}
        self.store.put("acks", acks)
        op = self.store.open_problem(cid)
        if op:
            self.store.update_problem(op["id"], resolved=time.time())
        return acks[cid]

    def unacknowledge(self, cid: str) -> None:
        acks = self.acks(); acks.pop(cid, None); self.store.put("acks", acks)

    def is_acked(self, cid: str, res: Result, now: float) -> bool:
        acks = self.acks(); a = acks.get(cid)
        if not a:
            return False
        still = (res.status != OK and now < a["until"] and ack_signature(res.message) == a["sig"]
                 and not (res.status == FAIL and a["status"] == WARN))
        if not still:                       # cleared, changed, worse or expired: the acknowledgement ends
            acks.pop(cid, None); self.store.put("acks", acks)
        return still

    def record(self, project: dict, cid: str, label: str, res: Result, confirm: int) -> None:
        now = time.time()
        streak = self.store.save_result(cid, project["id"], label, res.status, res.message, res.detail, now)
        open_ = self.store.open_problem(cid)
        name = project["name"]

        if self.is_acked(cid, res, now):    # acknowledged: no problem, no alert
            if open_:
                self.store.update_problem(open_["id"], resolved=now)
            return

        if res.status == OK:
            if open_:
                self.store.update_problem(open_["id"], resolved=now)
                if open_["notified"]:
                    self.notify(f"✅ {name}: {label} is fine again ({res.message})")
            return

        if open_:
            fields = {"last_seen": now, "message": res.message}
            if res.status == FAIL and open_["severity"] == WARN:
                fields["severity"] = FAIL
            if res.status == FAIL and not open_["notified"]:
                fields["notified"] = int(self.notify(f"🔴 {name}: {label} — {res.message}"))
            self.store.update_problem(open_["id"], **fields)
            return

        if streak >= confirm:
            pid_ = self.store.create_problem(cid, project["id"], res.status, f"{name}: {label}", res.message, now)
            if res.status == FAIL:
                self.store.update_problem(pid_, notified=int(self.notify(f"🔴 {name}: {label} — {res.message}")))

    # ---- daily digest ----------------------------------------------------------------------------
    def _maybe_digest(self) -> None:
        lt = time.localtime()
        today = time.strftime("%Y-%m-%d", lt)
        if lt.tm_hour < DIGEST_HOUR or self.store.get("digest_date") == today:
            return
        self.store.put("digest_date", today)
        self.notify(self.digest())

    def digest(self) -> str:
        open_ = [p for p in self.store.problems(time.time()) if p["resolved"] is None]
        lines = ["☀️ Mission Control — " + time.strftime("%a %d %b")]
        if open_:
            lines.append(f"\n{len(open_)} open problem{'s' * (len(open_) != 1)}:")
            for p in open_:
                icon = "🔴" if p["severity"] == FAIL else "🟡"
                lines.append(f"{icon} {p['title']} — {p['message']}")
        else:
            lines.append("\nAll green.")
        metrics = self.store.metrics()
        for p in self.config["projects"]:
            items = (metrics.get(p["id"]) or {}).get("items") or []
            if items and p["id"] != "server":
                lines.append(f"\n{p['name']}: " + " · ".join(f"{m['label']} {m['value']}" for m in items[:2]))
        return "\n".join(lines)


__all__ = ["Collector", "OK", "WARN", "FAIL"]
