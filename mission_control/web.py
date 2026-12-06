"""The page and its one JSON endpoint. Read-only: nothing here changes state on any machine."""
from __future__ import annotations

import contextlib
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from .collector import DIGEST_HOUR, Collector

STATIC = Path(__file__).parent / "static"
# Host header must be one we serve under (blocks DNS rebinding from other sites).
ALLOWED = {"localhost", "127.0.0.1", *filter(None, os.environ.get("MC_ALLOWED_HOSTS", "").split(","))}


def create_app(collector: Collector, run_loop: bool = True) -> FastAPI:
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            collector.tick()
            stop.wait(15)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        if run_loop:
            threading.Thread(target=loop, daemon=True, name="collector").start()
        yield
        stop.set()

    app = FastAPI(title="Mission Control", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def host_guard(request: Request, call_next):
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        if host not in ALLOWED:
            return JSONResponse({"detail": "host not allowed"}, status_code=403)
        return await call_next(request)

    @app.get("/api/overview")
    def overview():
        store, now = collector.store, time.time()
        results, metrics = store.results(), store.metrics()
        uptime = store.uptime(now - 7 * 86400)
        problems = store.problems(now - 7 * 86400)
        projects = []
        for p in collector.config["projects"]:
            checks = [{**r, "uptime_7d": uptime.get(r["check_id"])}
                      for r in results if r["project"] == p["id"]]
            checks.sort(key=lambda r: ({"fail": 0, "warn": 1}.get(r["status"], 2), r["label"]))
            statuses = {c["status"] for c in checks}
            projects.append({
                "id": p["id"], "name": p["name"], "where": p.get("where"), "repo": p.get("repo"),
                "group": p.get("group"),
                "links": p.get("links", []),
                "status": "fail" if "fail" in statuses else "warn" if "warn" in statuses else "ok" if checks else "unknown",
                "checks": checks, "metrics": metrics.get(p["id"]),
                "open_problems": sum(1 for x in problems if x["project"] == p["id"] and x["resolved"] is None),
            })
        boot = now - float(open("/proc/uptime").read().split()[0])
        lt = time.localtime(now)
        digest = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, DIGEST_HOUR, 0, 0, 0, 0, -1))
        if digest <= now:
            digest += 86400
        return {"now": now, "boot": boot, "groups": collector.config.get("groups", []), "next_digest": digest, "projects": projects, "problems": problems}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    return app
