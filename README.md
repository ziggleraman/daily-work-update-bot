# Daily Work Update Bot

A Slack assistant that collects every employee's daily work update, and a web dashboard where managers see who is
doing what, how far along it is, where people are stuck, and assign new work.

* **Employees** answer in Slack: what they did yesterday, what they will do today, which assigned tasks they are working on, and whether anything is blocking them.
* **Managers** get alerts for blockers, a daily summary, a web dashboard with charts and reports (CSV / PDF), and can assign work from Slack or the web.
* **Automatic**: reminders in the morning, a follow-up only for people still missing, a daily summary for managers.

Built with **Python**, **Slack Bolt for Python**, **Flask**, **SQLite** and **Git/GitHub**.

```
 Employees & managers in Slack                    Managers in a browser
        │  /update  /mytasks  /assign …                  │  sign-in, charts, reports
        ▼                                                ▼
 ┌──────────────┐   same data   ┌──────────────────────────────┐
 │  Slack Bolt  │◄─────────────►│  Flask dashboard             │
 │  bot/        │               │  web/   (+ /slack/events)    │
 └──────┬───────┘               └──────────────┬───────────────┘
        │  daily reminders / summaries         │
        ▼                                      ▼
 ┌──────────────────────────────────────────────────────────┐
 │ core/   validation & cleaning → Store → SQLite (+ backups) │
 │ reports/   analytics → charts → CSV / PDF                  │
 └──────────────────────────────────────────────────────────┘
```

---

## 1. Try it in 5 minutes (no Slack needed)

Requires **Python 3.11 or newer** ([python.org](https://www.python.org/downloads/): tick *"Add python.exe to PATH"* on Windows).

Open the project folder in **VS Code**, open the terminal (**Ctrl + `**) and run:

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows        (macOS/Linux:  source .venv/bin/activate)
pip install -r requirements.txt
python run_web.py --demo
```
Open <http://127.0.0.1:5000> and sign in with **manager / manager-demo-123**.
You will see two weeks of fictional activity: overview, employees, daily updates, assignments, projects, blockers and the **Reports** page
(charts, CSV and PDF downloads, light/dark switch). The demo data lives in memory and disappears when you stop the program.

> If the terminal says `running scripts is disabled` (Windows PowerShell), run
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or use **Command Prompt** instead.

## 2. Connect it to your Slack workspace

Full instructions with screenshots-in-words and troubleshooting: **[docs/SLACK_SETUP.md](docs/SLACK_SETUP.md)**. In short:

1. Create the Slack app from `slack_app_manifest.yaml` (one paste; sets commands, permissions, Home tab).
2. Install it, copy the **bot token** (`xoxb-…`) and create an **app-level token** (`xapp-…`).
3. `copy .env.example .env` and fill in the tokens, your Slack member ID (`MANAGER_SLACK_IDS`), a secret key and `TIMEZONE`.
4. Create the database and your manager login:
   ```bash
   python manage.py init-db
   python manage.py create-manager --slack-id U0123ABCDEF --name "Your Name" --username yourname
   ```
5. Start everything: `python run_dev.py` → dashboard at <http://127.0.0.1:5000>, bot online in Slack.

## 3. Ways to run it

| Command | What starts | Use it for |
|---|---|---|
| `python run_web.py --demo` | Dashboard with fictional data | Looking around, demos |
| `python run_web.py` | Dashboard only (real database) | Managers without Slack |
| `python run_dev.py` | Dashboard + Slack bot (Socket Mode) + scheduler | **Daily development and small teams** |
| `python run_bot.py` | Slack bot + scheduler only | Bot on one machine, dashboard on another |
| `python run_server.py` | Dashboard + Slack HTTP endpoint + scheduler | **Production**, see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |

## 4. How people use it

**Employees** (in Slack)

| Do this | Result |
|---|---|
| `/update` (or the button in the app's **Home** tab) | Form: yesterday, today, which assigned tasks, blockers. Editing again the same day replaces the earlier update. |
| `/mytasks` | Your open assignments, each with an **Update progress** button (0-100 %, status, note). |
| Home tab | Today's status, your assignments with progress bars. |
| `/updatehelp` or a direct message to the bot | Short help and a button to fill in the update. |

**Managers** (Slack IDs in `MANAGER_SLACK_IDS`, plus a web login created with `manage.py`)

| Do this | Result |
|---|---|
| `/team` | Who has reported today, who has not, with their plans and blockers. |
| `/assign` | Form to assign a task (person, project, due date, priority). The person is notified. |
| `/report` | Last 7 days at a glance: submission rate, tasks completed, overdue, blockers. |
| Blocker alerts | Instant message when someone reports a blocker, with a **Mark resolved** button. |
| 12:00 summary | Daily overview message (times are configurable). |
| Web dashboard | **Overview** · **Employees** (history per person) · **Daily updates** (by day) · **Assignments** (edit, reassign, change progress) · **Projects** · **Blockers** · **Reports** (period picker, charts, people/projects tables, PDF + 4 CSV exports). |

Employees never see other people's updates in the web dashboard (managers only); in Slack they only see their own data.

## 5. Configuration (`.env`)

Copy `.env.example` to `.env`. Every setting has a comment there; the important ones:

| Variable | Meaning | Default |
|---|---|---|
| `SLACK_BOT_TOKEN` / `SLACK_APP_TOKEN` | Slack tokens (`xoxb-` / `xapp-`) | none (dashboard-only mode) |
| `SLACK_SIGNING_SECRET` | Needed in HTTP/production mode only | none |
| `MANAGER_SLACK_IDS` | Comma-separated Slack member IDs that are managers | none |
| `FLASK_SECRET_KEY` | Signs login sessions; use a long random value | insecure dev key |
| `TIMEZONE` | Organisation time zone (`Europe/Berlin`, `Asia/Kolkata` …) | `UTC` |
| `REMINDER_TIME` / `FOLLOWUP_TIME` / `SUMMARY_TIME` | Daily job times (`HH:MM`) | 09:30 / 11:30 / 12:00 |
| `WORKDAYS` | `0`=Mon … `6`=Sun | `0,1,2,3,4` |
| `SCHEDULER_ENABLED` | Turn automatic messages on/off | `true` |
| `STORE_BACKEND` | `sqlite` (real) or `memory` (throw-away demo) | `sqlite` |
| `DATABASE_PATH` | Database file | `data/updates.db` |
| `APP_ENV`, `HOST`, `PORT`, `TRUST_PROXY`, `WEB_BASE_URL` | Server settings, see deployment guide | development, 127.0.0.1, 5000 |

## 6. Administration (`python manage.py …`)

| Command | Purpose |
|---|---|
| `init-db` | Create / upgrade the database (also happens automatically on start) |
| `create-manager --slack-id … --username …` | Create a manager with a web login (asks for the password) |
| `set-password --username …` | Change a password |
| `sync-users` | Import everyone from Slack (bots and deleted users are skipped/deactivated) |
| `list-employees`, `set-manager`, `deactivate`, `activate` | Manage people (history is kept) |
| `import-assignments tasks.csv [--dry-run] [--create-projects]` | Bulk-create assignments from a spreadsheet export; reports every bad row; safe to repeat |
| `backup [--dir …]` | Consistent copy of the database (works while the bot runs) |
| `purge --older-than-days 365 --yes` | Delete old updates (data retention) |
| `stats`, `seed-demo` | Row counts; fill an *empty* database with demo data |

CSV import columns (names are matched flexibly, any order): `employee` (Slack ID, e-mail or full name), `title`, `project`, `description`, `due`
(`2026-12-31`, `31.12.2026`, `31/12/2026` day-first, `31 Dec 2026`), `priority` (low / medium / high / urgent, also p1-p4, critical…).

## 7. What happens to the data

* **Cleaning on the way in:** invisible/control characters and text-direction tricks are removed, spaces tidied, over-long text shortened (limits shown in the Slack forms),
  "none / n/a / -" is not treated as a blocker, unknown priorities and impossible dates are rejected with a clear message.
* **One update per person per day.** Re-submitting replaces it; an unchanged blocker keeps its "resolved" state.
* **Stored in SQLite** (`data/updates.db`) with constraints enforced by the database itself, versioned migrations (`core/migrations/`) and WAL mode for safe concurrent use.
* **Reports use these definitions:** submission rate = updates received ÷ expected (active employees × workdays); *completed* = tasks that moved to "done" in the period;
  blocker age counts from the day it was reported. The employee list is today's list (people who left are not reconstructed historically).
* **Privacy:** only managers can see everyone's updates. Passwords are stored hashed. Use `purge` to apply a retention period, and tell your employees what is stored.

## 8. Project layout

```
config.py                 settings from .env                      manage.py        administration tool
run_dev.py run_web.py     start dashboard (+ bot)                 server.py wsgi.py run_server.py   production entry points
run_bot.py                start bot (+ scheduler)                 slack_app_manifest*.yaml          Slack app definitions
bot/                      Slack side: blocks.py (all messages/forms), handlers.py (commands, forms, buttons, events),
                          jobs.py + scheduler.py (reminders, summaries), flows.py, deps.py, runtime.py, app.py
web/                      Flask dashboard: routes.py, auth.py (sign-in, CSRF, lockout), templates/, static/ (theme + CSS)
core/                     store.py (the data contract), sqlite_store.py (real), memory_store.py (demo/tests), validation.py,
                          importer.py, slack_sync.py, rules.py, models.py, demo.py, migrations/
reports/                  analytics.py (all numbers), svg_charts.py (web charts), mpl_charts.py + pdf.py, exports.py (CSV)
docs/                     SLACK_SETUP.md · DEPLOYMENT.md · GITHUB.md
tests/                    12 test files, 200+ tests
```

## 9. Tests

```bash
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```
The suite covers: every Slack form/button/command with simulated Slack events (and a validator for Slack's size limits), both data stores with one shared
contract suite, cleaning rules, SQL safety, database migrations (including a failed upgrade rolling back), concurrent writers, report numbers checked against a
hand-calculated week, charts, CSV/PDF exports (including spreadsheet-formula injection), reminder de-duplication, the scheduler, web security (CSRF, lockout,
open redirects, XSS escaping), the Slack manifests against the real handlers, and a full simulated working day through all parts at once.
The same tests run automatically on GitHub (Actions) after every push.

## 10. Troubleshooting

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError` | The virtual environment is not active or packages are missing: `.venv\Scripts\activate`, then `pip install -r requirements.txt`. |
| Cannot sign in to the dashboard | Create a manager: `python manage.py create-manager …` (the Slack manager flag alone is not a web login). 5 wrong passwords lock the account for 5 minutes. |
| Slack commands do nothing | `run_dev.py` must be running; check the tokens in `.env`; see the table in [docs/SLACK_SETUP.md](docs/SLACK_SETUP.md). |
| Reminders at the wrong time, or a "Time zone not found" warning | Set `TIMEZONE` in `.env` to a name like `Europe/Berlin`; on Windows also run `pip install tzdata` (already in requirements.txt). Restart. |
| PDF button says an extra package is needed | `pip install -r requirements.txt` (reportlab, matplotlib). Everything else works without them. |
| Something odd | Look at `logs/app.log` (rotating log file). |

## 11. Known limits (honest list)

* **Verification:** the Slack side was tested with simulated Slack events and the web side in a real browser (light and dark mode), but the build environment had no Slack
  workspace. On your first run, walk through the checklist in [docs/SLACK_SETUP.md](docs/SLACK_SETUP.md) step 6 and report anything that behaves differently.
* One organisation, one time zone, one workweek pattern; no public-holiday calendar (reminders are skipped on non-workdays only).
* Updates are free text; there is no sentiment analysis or automatic task detection.
* Single-process design (SQLite): ideal for teams of up to a few hundred people. For thousands of users, move the `Store` to PostgreSQL (the interface in `core/store.py` is the only thing to implement).
