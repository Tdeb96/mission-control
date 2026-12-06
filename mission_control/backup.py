"""Nightly backup of everything on the home server that isn't already in git or backed up elsewhere.

What: the app databases (Mission Control, Reader library, Training goals, Focus guard), the recipes
database (exported from Neon), Home Assistant's .storage and secrets, and the secrets files.
How: consistent SQLite snapshots (sqlite3 backup API, WAL included) → one tar → encrypted with the same
public key the finance backup uses (the server can encrypt, never decrypt) → ~/backups/homeserver
(14 days) and Google Drive gdrive:homeserver-backups (daily 90 days, monthly kept). Telegram on failure.

    uv run python -m mission_control.backup
Restore: see deploy/backup.md.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

HOME = Path.home()
SQLITE = {
    "mission-control.db": HOME / "projects/mission-control/data/mission-control.db",
    "reader.db": HOME / "projects/reader/data/reader.db",
    "training.db": HOME / "projects/training/data/training.db",
    "focus.db": HOME / "projects/focus-guard/data/focus.db",
}
FILES = {   # secrets and settings: only ever stored encrypted
    "env/mission-control.env": HOME / ".config/mission-control/env",
    "env/training.env": HOME / ".config/training/env",
    "env/recipes.env": HOME / ".config/recipes/env",
    "env/focus-guard.env": HOME / "projects/focus-guard/.env",
    "env/kraken-dca.env": HOME / "projects/kraken_dca/.env",
    "env/kraken-dca-credentials.json": HOME / "projects/kraken_dca/credentials.json",
    "homeassistant/secrets.yaml": HOME / "homeassistant/config/secrets.yaml",
}
DIRS = {"homeassistant/storage": HOME / "homeassistant/config/.storage"}
GPG_CONFIG = HOME / ".config/finance-backup"          # shared with the finance backup: public key + recipient
LOCAL = HOME / "backups/homeserver"
REMOTE = "gdrive:homeserver-backups"
RCLONE = str(HOME / ".local/bin/rclone")
KEEP_LOCAL_DAYS, KEEP_REMOTE_DAYS = 14, 90


def export_recipes(dest: Path) -> None:
    """The recipes app lives on Neon; export every recipe as JSON with the app's own driver."""
    env = dict(os.environ)
    for line in (HOME / ".config/recipes/env").read_text().splitlines():
        if line.startswith("DATABASE_URL="):
            import shlex
            env["DATABASE_URL"] = shlex.split(line.split("=", 1)[1])[0]
    script = ('const { neon } = require("@neondatabase/serverless"); const sql = neon(process.env.DATABASE_URL);'
              'sql`select * from recipes order by created_at`.then(r => { require("fs").writeFileSync(process.argv[1], JSON.stringify({ exportedAt: new Date().toISOString(), recipes: r })); console.log(r.length) })'
              '.catch(e => { console.error(e.message.replace(/postgres\\S+/g, "<url>")); process.exit(1) })')
    node = str(HOME / ".local/node/bin/node")
    r = subprocess.run([node, "-e", script, str(dest)], cwd=HOME / "projects/recipes_app", env=env, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"recipes export failed: {r.stderr.strip()[-200:]}")


def snapshot(src: Path, dest: Path) -> None:
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as s, sqlite3.connect(dest) as d:
        s.backup(d)
    with sqlite3.connect(dest) as d:
        if d.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"{src.name}: integrity check failed")


def run() -> Path:
    stamp = time.strftime("%Y-%m-%d")
    LOCAL.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / f"homeserver-{stamp}"
        root.mkdir()
        for name, src in SQLITE.items():
            if src.exists():
                snapshot(src, root / name)
        export_recipes(root / "recipes.json")
        for name, src in FILES.items():
            if src.exists():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, root / name)
        skipped = []
        for name, src in DIRS.items():
            for f in (src.rglob("*") if src.exists() else []):
                if f.is_file():
                    dest = root / name / f.relative_to(src)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        shutil.copy2(f, dest)
                    except PermissionError:   # Home Assistant writes some files as root (Docker)
                        skipped.append(str(f.relative_to(src)))
        if skipped:
            (root / "SKIPPED.txt").write_text("Not readable without root (use Home Assistant's own backup):\n" + "\n".join(skipped) + "\n")
        bundle = Path(tmp) / f"homeserver-{stamp}.tar.gz"
        with tarfile.open(bundle, "w:gz") as t:
            t.add(root, arcname=root.name)
        out = LOCAL / f"homeserver-{stamp}.tar.gz.gpg"
        recipient = (GPG_CONFIG / "recipient").read_text().strip()
        subprocess.run(["gpg", "--homedir", str(GPG_CONFIG / "gnupg"), "--batch", "--yes", "--trust-model", "always",
                        "--recipient", recipient, "--output", str(out), "--encrypt", str(bundle)], check=True, capture_output=True)
    out.chmod(0o600)

    def rclone(*args: str) -> str:
        r = subprocess.run([RCLONE, *args], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"rclone {args[0]} failed: {r.stderr.strip()[-200:]}")
        return r.stdout
    rclone("copyto", str(out), f"{REMOTE}/daily/{out.name}")
    if int(rclone("size", "--json", f"{REMOTE}/daily/{out.name}").split('"bytes":')[1].split(",")[0]) != out.stat().st_size:
        raise RuntimeError("uploaded size doesn't match")
    if stamp.endswith("-01"):
        rclone("copyto", str(out), f"{REMOTE}/monthly/{out.name}")
    rclone("delete", f"{REMOTE}/daily", "--min-age", f"{KEEP_REMOTE_DAYS}d")
    for old in LOCAL.glob("homeserver-*.tar.gz.gpg"):
        if old.stat().st_mtime < time.time() - KEEP_LOCAL_DAYS * 86400:
            old.unlink()
    return out


if __name__ == "__main__":
    import logging
    from . import telegram
    from .__main__ import load_env
    load_env(HOME / ".config/mission-control/env")
    try:
        path = run()
        print(f"backup ok: {path} ({path.stat().st_size // 1024} KB)")
    except Exception as e:  # noqa: BLE001
        logging.exception("backup failed")
        telegram.send(f"🔴 Home server backup failed: {str(e)[:200]}")
        raise SystemExit(1)
