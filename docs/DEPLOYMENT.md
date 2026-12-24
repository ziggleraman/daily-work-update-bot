# Running it for real (production / HTTP mode)

Local development uses **Socket Mode** (`run_dev.py`): Slack and your computer talk over an outgoing connection, no public address needed.
For a company server use **HTTP mode**: Slack calls your server at `https://<your-host>/slack/events`.

## 1. Requirements
* A server or VM that is always on, with a public **HTTPS** address (Slack only accepts HTTPS).
* Python 3.11+, this project, a `.env` file.

## 2. Slack app for HTTP mode
Create the app with `slack_app_manifest_http.yaml` instead (replace `YOUR-PUBLIC-HOST` with your real address first), or in an existing app:
turn **Socket Mode off**, and set the **Request URL** of *Slash Commands*, *Interactivity & Shortcuts* and *Event Subscriptions* to
`https://<your-host>/slack/events`. Copy the **Signing Secret** into `.env` (`SLACK_SIGNING_SECRET`).

## 3. Production `.env`
```
APP_ENV=production                 # refuses to start with a weak secret key
FLASK_SECRET_KEY=<64 random characters>
SLACK_BOT_TOKEN=xoxb-...
SLACK_SIGNING_SECRET=...
WEB_BASE_URL=https://bot.example.com      # https => session cookies are marked Secure
TRUST_PROXY=true                          # when nginx/a load balancer sits in front
HOST=127.0.0.1                            # nginx on the same machine; use 0.0.0.0 only if you must
PORT=8000
TIMEZONE=Europe/Berlin
```

## 4. Start it
```bash
pip install -r requirements.txt waitress
python run_server.py           # dashboard + /slack/events + scheduler in ONE process
# or:  waitress-serve --port=8000 wsgi:app
```
Run **one** process. (The scheduler lives inside it; a second one would be harmless thanks to the one-message-per-day guard, but pointless.)
Health check for monitoring: `GET /healthz` → `{"status":"ok","database":"ok"}`.

## 5. Reverse proxy with HTTPS (nginx example)
```nginx
server {
    listen 443 ssl;
    server_name bot.example.com;
    ssl_certificate     /etc/letsencrypt/live/bot.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/bot.example.com/privkey.pem;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```
**Testing without a server:** a tunnel such as ngrok (`ngrok http 5000`) gives a temporary HTTPS address you can paste into the manifest.

## 6. Keep it running (Linux, systemd)
`/etc/systemd/system/daily-update-bot.service`
```ini
[Unit]
Description=Daily Update Bot
After=network.target

[Service]
WorkingDirectory=/opt/daily_update_bot
ExecStart=/opt/daily_update_bot/.venv/bin/python run_server.py
Restart=always
User=botuser

[Install]
WantedBy=multi-user.target
```
`sudo systemctl enable --now daily-update-bot` · logs: `journalctl -u daily-update-bot -f` and `logs/app.log`.

## 7. Operations
| Task | Command |
|---|---|
| Daily backup (cron: `0 2 * * *`) | `python manage.py backup --dir /var/backups/dub` |
| Delete data older than one year | `python manage.py purge --older-than-days 365 --yes` |
| Add or fix people | `python manage.py sync-users`, `set-manager`, `deactivate` |
| Change a manager password | `python manage.py set-password --username yourname` |
| Update the software | `git pull`, `pip install -r requirements.txt`, restart (database upgrades run automatically) |

## 8. Checklist before going live
- [ ] `APP_ENV=production`, strong `FLASK_SECRET_KEY`, `.env` readable only by the service user
- [ ] HTTPS in front, `WEB_BASE_URL` starts with `https://`
- [ ] Backups scheduled and a restore tried once (copy a backup over `data/updates.db` while stopped)
- [ ] Managers created with `manage.py create-manager`; demo mode (`--demo`) never used with real data
- [ ] Tell employees what is stored (updates, blockers, assignments) and for how long (`purge`)
