#!/usr/bin/env python3
"""Administration tool for the Daily Update Bot database.

  python manage.py init-db
  python manage.py create-manager --slack-id U0123ABCDEF --name "Maria Keller" --username maria
  python manage.py sync-users                       # pull everyone from Slack
  python manage.py import-assignments tasks.csv --dry-run
  python manage.py backup
  python manage.py stats
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from datetime import timedelta
from pathlib import Path

from config import Settings
from core.importer import import_assignments
from core.store import Store, get_store
from core.validation import ValidationError


def _require_sqlite(settings: Settings) -> None:
    if settings.store_backend != "sqlite":
        raise SystemExit("manage.py works on the real database. Set STORE_BACKEND=sqlite in .env.")


def cmd_init_db(store, settings, a, **_):
    print(f"Database ready: {settings.database_path} (schema version {store.schema_version()})")


def cmd_create_manager(store, settings, a, getpass_fn=getpass.getpass, **_):
    if a.password_env:
        password = os.environ.get(a.password_env, "")
    else:
        password = getpass_fn("Password (min 10 characters): ")
        if password != getpass_fn("Repeat password: "):
            print("The two passwords do not match.")
            return 1
    store.upsert_employee(a.slack_id, a.name or a.slack_id, a.email or "", "", True)
    m = store.set_manager_credentials(a.slack_id, a.username, password)
    print(f"Manager “{m.name}” can now sign in to the web dashboard as “{m.username}”.")


def cmd_set_password(store, settings, a, getpass_fn=getpass.getpass, **_):
    e = next((x for x in store.list_employees(active_only=False) if x.username == a.username.lower()), None)
    if not e:
        print(f"No manager with username “{a.username}”.")
        return 1
    password = getpass_fn("New password (min 10 characters): ")
    if password != getpass_fn("Repeat password: "):
        print("The two passwords do not match.")
        return 1
    store.set_manager_credentials(e.id, e.username, password)
    print("Password changed.")


def cmd_list(store, settings, a, **_):
    print(f"{'Slack ID':<14}{'Name':<26}{'Team':<14}{'Role':<10}Active")
    for e in store.list_employees(active_only=False):
        print(f"{e.id:<14}{e.name[:25]:<26}{e.team[:13]:<14}{'manager' if e.is_manager else 'employee':<10}{'yes' if e.active else 'no'}")


def cmd_set_manager(store, settings, a, **_):
    e = store.get_employee(a.slack_id)
    if not e:
        print("Unknown Slack ID.")
        return 1
    store.upsert_employee(e.id, e.name, is_manager=not a.off)
    print(f"{e.name} is now {'an employee' if a.off else 'a manager'} (Slack permissions). "
          + ("" if a.off else "Use create-manager to give them a web login."))


def cmd_active(store, settings, a, active=True, **_):
    e = store.set_active(a.slack_id, active)
    print(f"{e.name} is now {'active' if active else 'inactive'}." if e else "Unknown Slack ID.")
    return 0 if e else 1


def cmd_sync_users(store, settings, a, client=None, **_):
    from core.slack_sync import sync_users
    if client is None:
        if not settings.slack_bot_token:
            print("SLACK_BOT_TOKEN is missing in .env.")
            return 1
        from slack_sdk import WebClient
        client = WebClient(token=settings.slack_bot_token)
    r = sync_users(client, store, settings.manager_ids)
    print(f"Slack sync done: {r.created} new, {r.updated} updated, {r.deactivated} deactivated, {r.skipped} skipped.")


def cmd_import(store, settings, a, **_):
    r = import_assignments(store, Path(a.file), a.created_by, a.create_projects, a.dry_run)
    verb = "Would create" if r.dry_run else "Created"
    print(f"{r.rows} rows read. {verb} {len(r.created)} assignments, {r.duplicates} duplicates skipped, {len(r.errors)} errors.")
    if r.projects_created:
        print(f"{'Would create' if r.dry_run else 'Created'} projects: {', '.join(r.projects_created)}")
    for row, msg in r.errors:
        print(f"  row {row}: {msg}")
    return 1 if r.errors else 0


def cmd_seed_demo(store, settings, a, **_):
    from core.demo import DEMO_PASSWORD, DEMO_USERNAME, seed_demo
    if store.list_employees(active_only=False) and not a.force:
        print("The database already has people. Demo data is only for an empty database (or use --force).")
        return 1
    seed_demo(store, settings.today())
    print(f"Demo data added. Web login: {DEMO_USERNAME} / {DEMO_PASSWORD}")


def cmd_backup(store, settings, a, **_):
    print(f"Backup written: {store.backup(a.dir)}")


def cmd_purge(store, settings, a, **_):
    cutoff = settings.today() - timedelta(days=a.older_than_days)
    if not a.yes:
        print(f"This permanently deletes updates, resolved blockers and history older than {cutoff}. Re-run with --yes to confirm.")
        return 1
    print("Deleted:", store.purge_before(cutoff))


def cmd_stats(store, settings, a, **_):
    for table, n in store.stats().items():
        print(f"{table:<20}{n:>8}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db").set_defaults(fn=cmd_init_db)
    s = sub.add_parser("create-manager", help="create or update a manager with a web login")
    s.add_argument("--slack-id", required=True); s.add_argument("--name"); s.add_argument("--email")
    s.add_argument("--username", required=True); s.add_argument("--password-env", help="read the password from this environment variable")
    s.set_defaults(fn=cmd_create_manager)
    s = sub.add_parser("set-password"); s.add_argument("--username", required=True); s.set_defaults(fn=cmd_set_password)
    sub.add_parser("list-employees").set_defaults(fn=cmd_list)
    s = sub.add_parser("set-manager"); s.add_argument("slack_id"); s.add_argument("--off", action="store_true"); s.set_defaults(fn=cmd_set_manager)
    s = sub.add_parser("deactivate"); s.add_argument("slack_id"); s.set_defaults(fn=lambda *x, **k: cmd_active(*x, active=False, **k))
    s = sub.add_parser("activate"); s.add_argument("slack_id"); s.set_defaults(fn=lambda *x, **k: cmd_active(*x, active=True, **k))
    sub.add_parser("sync-users", help="import people from Slack").set_defaults(fn=cmd_sync_users)
    s = sub.add_parser("import-assignments", help="bulk-create assignments from a CSV file")
    s.add_argument("file"); s.add_argument("--dry-run", action="store_true"); s.add_argument("--create-projects", action="store_true")
    s.add_argument("--created-by", default="", help="Slack ID of the manager recorded as the assigner"); s.set_defaults(fn=cmd_import)
    s = sub.add_parser("seed-demo"); s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_seed_demo)
    s = sub.add_parser("backup"); s.add_argument("--dir", default="data/backups"); s.set_defaults(fn=cmd_backup)
    s = sub.add_parser("purge", help="delete old data (retention)"); s.add_argument("--older-than-days", type=int, required=True)
    s.add_argument("--yes", action="store_true"); s.set_defaults(fn=cmd_purge)
    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    return p


def main(argv=None, store: Store | None = None, settings: Settings | None = None, **injected) -> int:
    args = build_parser().parse_args(argv)
    settings = settings or Settings.from_env()
    if store is None:
        _require_sqlite(settings)
        store = get_store(settings)
    try:
        return args.fn(store, settings, args, **injected) or 0
    except ValidationError as exc:
        print(f"Error: {exc.message}")
        return 1
    except (FileNotFoundError, PermissionError) as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
