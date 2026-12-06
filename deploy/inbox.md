# Telegram inbox → Claude Code

Message the Mission Control bot; Claude Code runs on the home server in `~/projects` and answers in the
chat. Only your own chat (`TELEGRAM_CHAT_ID`) is read. One conversation continues until `/new`;
one job at a time, later messages queue. `/stop` ends the running job, `/status` shows it.
Code changes go on a `tg/<topic>` branch with screenshots sent as photos; reply **ship** to merge and deploy.
Claude runs in auto permission mode: its safety classifier blocks risky actions and the reply says so.

```bash
cp deploy/mission-control-inbox.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now mission-control-inbox
```
Anyone who controls your Telegram account can run Claude Code on the server: keep Telegram's 2-step
verification on. Stop it any time: `systemctl --user disable --now mission-control-inbox`.
