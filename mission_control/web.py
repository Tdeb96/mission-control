"""The page, its JSON endpoint, and two pass-through actions for focus-guard (lock / unlock).

Everything else is read-only. The focus actions only forward to focus-guard, which decides: it needs a
reason, refuses during quiet hours or without tokens, exactly as its own web page does."""
from __future__ import annotations

import contextlib
import json
import os
import urllib.error
import urllib.request
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from .collector import DIGEST_HOUR, Collector
from .providers import FOCUS_URL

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
        if request.method != "GET":
            # Actions only from this page: same-origin, and JSON (which other sites can't send without CORS).
            origin = request.headers.get("origin", "")
            if not origin or origin.split("://", 1)[-1].rsplit(":", 1)[0] != host \
                    or "application/json" not in request.headers.get("content-type", ""):
                return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        return await call_next(request)

    def focus_call(path: str, payload: dict) -> JSONResponse:
        req = urllib.request.Request(f"{FOCUS_URL}{path}", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                result, code = json.loads(resp.read() or b"{}"), 200
        except urllib.error.HTTPError as e:
            try:
                result = json.loads(e.read() or b"{}")
            except ValueError:
                result = {"detail": f"focus-guard answered HTTP {e.code}"}
            code = e.code
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"detail": f"focus-guard unreachable ({type(e).__name__})"}, status_code=502)
        collector.run_now("focus:provider")   # so the page shows the new state straight away
        return JSONResponse(result, status_code=code)

    @app.post("/api/focus/unlock")
    def focus_unlock(reason: str = Body(..., embed=True), devices: list[str] | None = Body(None, embed=True),
                     sites: list[str] = Body([], embed=True)):
        return focus_call("/api/unlock", {"reason": reason[:300], "devices": devices, "sites": sites[:40]})

    @app.post("/api/focus/lock")
    def focus_lock():
        return focus_call("/api/lock", {})

    @app.post("/api/ack")
    def ack(check_id: str = Body(..., embed=True), undo: bool = Body(False, embed=True)):
        """Acknowledge a warning: hidden until it changes, gets worse, clears or 7 days pass."""
        if undo:
            collector.unacknowledge(check_id); return {"ok": True}
        try:
            return {"ok": True, "ack": collector.acknowledge(check_id)}
        except ValueError as e:
            return JSONResponse({"detail": str(e)}, status_code=400)

    @app.get("/api/overview")
    def overview():
        store, now = collector.store, time.time()
        results, metrics = store.results(), store.metrics()
        uptime = store.uptime(now - 7 * 86400)
        problems = store.problems(now - 7 * 86400)
        projects = []
        for p in collector.config["projects"]:
            acks = collector.acks()
            checks = [{**r, "uptime_7d": uptime.get(r["check_id"]), "acked": r["check_id"] in acks and r["status"] != "ok",
                       "acked_until": (acks.get(r["check_id"]) or {}).get("until")}
                      for r in results if r["project"] == p["id"]]
            checks.sort(key=lambda r: (r["acked"], {"fail": 0, "warn": 1}.get(r["status"], 2), r["label"]))
            statuses = {c["status"] for c in checks if not c["acked"]}
            projects.append({
                "id": p["id"], "name": p["name"], "where": p.get("where"), "repo": p.get("repo"),
                "group": p.get("group"),
                "links": p.get("links", []),
                "status": "fail" if "fail" in statuses else "warn" if "warn" in statuses else "ok" if checks else "unknown",
                "checks": checks, "metrics": metrics.get(p["id"]), "panel": store.get(f"panel:{p['id']}"),
                "open_problems": sum(1 for x in problems if x["project"] == p["id"] and x["resolved"] is None),
            })
        boot = now - float(open("/proc/uptime").read().split()[0])
        lt = time.localtime(now)
        digest = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, DIGEST_HOUR, 0, 0, 0, 0, -1))
        if digest <= now:
            digest += 86400
        return {"now": now, "boot": boot, "groups": collector.config.get("groups", []), "next_digest": digest, "projects": projects, "problems": problems}

    ASSETS = {"apple-touch-icon.png": "image/png", "icon-192.png": "image/png", "icon-512.png": "image/png",
              "manifest.webmanifest": "application/manifest+json", "backdrop.js": "text/javascript", "workout-tiles.js": "text/javascript"}

    @app.get("/{name}")
    def asset(name: str):
        if name == "design":   # the design system, rendered live (spec: DESIGN.md)
            return FileResponse(STATIC / "design.html", headers={"Cache-Control": "no-cache"})
        if name not in ASSETS:
            return JSONResponse({"detail": "not found"}, status_code=404)
        return FileResponse(STATIC / name, media_type=ASSETS[name], headers={"Cache-Control": "no-cache" if name.endswith(".js") else "max-age=86400"})

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    return app
