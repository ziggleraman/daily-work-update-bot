# Connecting the bot to Slack (step by step)

You need to be allowed to add apps in your Slack workspace (or ask your Slack admin to do steps 1-3).
Time needed: about 10 minutes. Nothing here costs money.

## 1. Create the Slack app from the manifest
1. Open <https://api.slack.com/apps> and click **Create New App**.
2. Choose **From an app manifest**, pick your workspace, click **Next**.
3. Open the file `slack_app_manifest.yaml` from this project in VS Code, copy everything, paste it into the box
   (choose the **YAML** tab), click **Next**, then **Create**.

The manifest sets up the six slash commands, the Home tab, the permissions (scopes) and Socket Mode for you.

## 2. Install the app and copy the tokens
1. In the left menu click **Install App** → **Install to Workspace** → **Allow**.
2. Copy the **Bot User OAuth Token** (starts with `xoxb-`). This is `SLACK_BOT_TOKEN`.
3. Left menu **Basic Information** → scroll to **App-Level Tokens** → **Generate Token and Scopes**. Name it `socket`,
   add the scope **connections:write**, click **Generate**, copy the token (starts with `xapp-`). This is `SLACK_APP_TOKEN`.
4. (Only needed for HTTP mode / production) On the same page copy the **Signing Secret**. This is `SLACK_SIGNING_SECRET`.

## 3. Fill in your `.env` file
In VS Code, copy `.env.example` to a new file named `.env` (same folder) and fill in:

```
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...
FLASK_SECRET_KEY=<a long random text, e.g. from:  python -c "import secrets; print(secrets.token_urlsafe(32))">
MANAGER_SLACK_IDS=U0123ABCDEF        <- your own member ID (below)
TIMEZONE=Europe/Berlin               <- your organisation's time zone
```
**Find a Slack member ID:** in Slack click the person's name → **⋮** (More) → **Copy member ID**.
**Never share or commit `.env`**: it contains secrets (it is already in `.gitignore`).

## 4. Prepare the database and your manager login
```bash
python manage.py init-db
python manage.py create-manager --slack-id U0123ABCDEF --name "Your Name" --username yourname
python manage.py sync-users          # optional: pulls everyone from Slack (employees are also added when they first use the bot)
```
`create-manager` asks for a password (at least 10 characters). You use it to sign in to the web dashboard.

## 5. Start everything
```bash
python run_dev.py
```
You will see the dashboard address (http://127.0.0.1:5000) and "Slack bot connected". Leave this window open.

## 6. Try it
1. In Slack, open **Apps** in the left sidebar → **Daily Update Bot** → the **Home** tab.
2. Type `/update` anywhere, fill in the form, click **Submit**. You get a confirmation message from the bot.
3. As a manager try `/team`, `/assign` and `/report`, then sign in to the dashboard and look at **Overview** and **Reports**.

## Troubleshooting
| Problem | Fix |
|---|---|
| Slash command says `dispatch_failed` / "app did not respond" | `run_dev.py` is not running, or the app token (`xapp-`) is wrong. |
| `/update` is not found in Slack | Reinstall the app (**Install App → Reinstall**) after changing the manifest; check the command list in **Slash Commands**. |
| `missing_scope` in the log | The manifest scopes were not applied. Add the scope in **OAuth & Permissions**, then reinstall. |
| Bot cannot message someone | The person must be an active member; run `python manage.py sync-users`. |
| Names show as IDs (`U0123...`) | The `users:read` scope is missing; reinstall the app. |
| Managers do not see manager buttons | Their Slack ID must be in `MANAGER_SLACK_IDS` (restart afterwards) or set with `python manage.py set-manager U0123ABCDEF`. |
| Reminders arrive at the wrong time | Set `TIMEZONE` in `.env` (for example `Asia/Kolkata`) and restart. |
