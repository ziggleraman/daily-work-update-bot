"""Collect the employee list from the Slack workspace (needs the bot scopes users:read and users:read.email)."""
from __future__ import annotations

from dataclasses import dataclass

from .store import Store


@dataclass
class SyncReport:
    created: int = 0
    updated: int = 0
    deactivated: int = 0
    skipped: int = 0


def iter_members(client, page_size: int = 200):
    cursor = None
    while True:
        resp = client.users_list(limit=page_size, cursor=cursor) if cursor else client.users_list(limit=page_size)
        yield from resp["members"]
        cursor = (resp.get("response_metadata") or {}).get("next_cursor") or None
        if not cursor:
            return


def sync_users(client, store: Store, manager_ids: tuple[str, ...] = ()) -> SyncReport:
    """Create/update people from Slack. Bots and Slackbot are skipped; people deleted in Slack are deactivated
    (never re-activated automatically, so a manager's deliberate deactivation is respected)."""
    report = SyncReport()
    known = {e.id: e for e in store.list_employees(active_only=False)}
    for m in iter_members(client):
        uid = m.get("id", "")
        if m.get("is_bot") or uid == "USLACKBOT" or not uid:
            report.skipped += 1
            continue
        if m.get("deleted"):
            if uid in known and known[uid].active:
                store.set_active(uid, False)
                report.deactivated += 1
            else:
                report.skipped += 1
            continue
        profile = m.get("profile") or {}
        name = profile.get("real_name") or m.get("real_name") or m.get("name") or uid
        store.upsert_employee(uid, name, profile.get("email", ""), "", True if uid in manager_ids else None)
        report.updated += uid in known
        report.created += uid not in known
    return report
