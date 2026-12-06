# Home server backup

Nightly at 03:30 (`homeserver-backup.timer`, `mission_control/backup.py`): Mission Control, Reader library,
Training goals and Focus guard databases (consistent SQLite snapshots), all recipes exported from Neon,
Home Assistant `.storage` (the files readable without root) + `secrets.yaml`, and the secrets/env files.
One tar, encrypted with the finance backup's public key (`~/.config/finance-backup`) — only the private key in
the password manager can open it. Kept in `~/backups/homeserver` (14 days) and on Google Drive in
`homeserver-backups/daily` (90 days) and `monthly` (1st of the month, kept). Failure → Telegram.
Mission Control checks the timer ("Backup (apps)").

## Restore
```bash
rclone copy gdrive:homeserver-backups/daily/homeserver-YYYY-MM-DD.tar.gz.gpg .   # or ~/backups/homeserver/
gpg --import private-key.asc
gpg --decrypt homeserver-YYYY-MM-DD.tar.gz.gpg | tar -xz
```
Then stop the app's service, copy its `.db` back (e.g. `reader.db` → `~/projects/reader/data/`), start it.
Recipes: `recipes.json` holds every row (re-insert with a small script). Env files go back to their paths.
Root-owned Home Assistant files are listed in `SKIPPED.txt` — use Home Assistant's own backups for those.
