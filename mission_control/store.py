"""SQLite state: the latest result per check, a short history, open/closed problems and small key/value state."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    check_id TEXT PRIMARY KEY, project TEXT, label TEXT, status TEXT, message TEXT,
    detail TEXT, ts REAL, streak INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS history (ts REAL, check_id TEXT, status TEXT);
CREATE INDEX IF NOT EXISTS history_check ON history(check_id, ts);
CREATE TABLE IF NOT EXISTS problems (
    id INTEGER PRIMARY KEY, check_id TEXT, project TEXT, severity TEXT, title TEXT, message TEXT,
    opened REAL, last_seen REAL, resolved REAL, notified INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS problems_open ON problems(check_id, resolved);
CREATE TABLE IF NOT EXISTS metrics (project TEXT PRIMARY KEY, payload TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""

HISTORY_DAYS = 14


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()   # one connection, many threads: reads lock too

    # ---- check results -------------------------------------------------------------------------
    def save_result(self, check_id: str, project: str, label: str, status: str, message: str,
                    detail: dict, ts: float) -> int:
        """Store the latest result and return how many runs in a row the check has had this status."""
        with self.lock:
            prev = self.conn.execute("SELECT status, streak FROM results WHERE check_id=?", (check_id,)).fetchone()
            streak = prev["streak"] + 1 if prev and prev["status"] == status else 1
            self.conn.execute(
                "INSERT OR REPLACE INTO results VALUES (?,?,?,?,?,?,?,?)",
                (check_id, project, label, status, message, json.dumps(detail), ts, streak))
            self.conn.execute("INSERT INTO history VALUES (?,?,?)", (ts, check_id, status))
            return streak

    def results(self) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM results").fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]

    def drop_results_except(self, check_ids: set[str]) -> None:
        """Forget checks that were removed from projects.yaml (and close their problems)."""
        with self.lock:
            for (cid,) in self.conn.execute("SELECT check_id FROM results").fetchall():
                if cid not in check_ids:
                    self.conn.execute("DELETE FROM results WHERE check_id=?", (cid,))
                    self.conn.execute("UPDATE problems SET resolved=? WHERE check_id=? AND resolved IS NULL",
                                      (time.time(), cid))

    def drop_project_results_except(self, project: str, keep: set[str]) -> None:
        """A provider's checks can change between versions: forget the ones it no longer reports."""
        with self.lock:
            for (cid,) in self.conn.execute("SELECT check_id FROM results WHERE project=?", (project,)).fetchall():
                if cid not in keep:
                    self.conn.execute("DELETE FROM results WHERE check_id=?", (cid,))
                    self.conn.execute("UPDATE problems SET resolved=? WHERE check_id=? AND resolved IS NULL",
                                      (time.time(), cid))

    def uptime(self, since: float) -> dict[str, float]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT check_id, AVG(status='ok') FROM history WHERE ts>=? GROUP BY check_id", (since,)).fetchall()
        return {r[0]: r[1] for r in rows}

    def prune(self) -> None:
        with self.lock:
            cutoff = time.time() - HISTORY_DAYS * 86400
            self.conn.execute("DELETE FROM history WHERE ts<?", (cutoff,))
            self.conn.execute("DELETE FROM problems WHERE resolved IS NOT NULL AND resolved<?", (cutoff,))

    # ---- problems ------------------------------------------------------------------------------
    def open_problem(self, check_id: str) -> Optional[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM problems WHERE check_id=? AND resolved IS NULL", (check_id,)).fetchone()

    def create_problem(self, check_id: str, project: str, severity: str, title: str, message: str,
                       ts: float) -> int:
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO problems (check_id, project, severity, title, message, opened, last_seen) "
                "VALUES (?,?,?,?,?,?,?)", (check_id, project, severity, title, message, ts, ts))
            return cur.lastrowid

    def update_problem(self, pid: int, **fields: Any) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE problems SET {cols} WHERE id=?", (*fields.values(), pid))

    def problems(self, since: float) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM problems WHERE resolved IS NULL OR resolved>=? ORDER BY resolved IS NOT NULL, opened DESC",
                (since,)).fetchall()
        return [dict(r) for r in rows]

    # ---- metrics and kv ------------------------------------------------------------------------
    def save_metrics(self, project: str, metrics: list[dict], ts: float) -> None:
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO metrics VALUES (?,?,?)", (project, json.dumps(metrics), ts))

    def metrics(self) -> dict[str, dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM metrics").fetchall()
        return {r["project"]: {"items": json.loads(r["payload"]), "ts": r["ts"]} for r in rows}

    def get(self, key: str, default: Any = None) -> Any:
        with self.lock:
            row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key: str, value: Any) -> None:
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value)))
