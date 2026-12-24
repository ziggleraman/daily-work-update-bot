"""Shared helpers for all Slack handlers."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from config import Settings
from core.models import Employee
from core.store import Store

log = logging.getLogger(__name__)


@dataclass
class Deps:
    store: Store
    settings: Settings


def identify(client, deps: Deps, user_id: str) -> Employee:
    """Return the employee for a Slack user, creating the record on first contact."""
    emp = deps.store.get_employee(user_id)
    force_manager = user_id in deps.settings.manager_ids
    if emp is None:
        name, email = user_id, ""
        try:
            profile = client.users_info(user=user_id)["user"]
            name = profile.get("real_name") or profile.get("name") or user_id
            email = profile.get("profile", {}).get("email", "")
        except Exception:                                   # missing scope / network: fall back to the ID
            log.warning("users_info failed for %s", user_id, exc_info=True)
        emp = deps.store.upsert_employee(user_id, name, email, is_manager=force_manager or None)
    elif force_manager and not emp.is_manager:
        emp = deps.store.upsert_employee(user_id, emp.name, is_manager=True)
    return emp


def dm(client, user_id: str, text: str, blocks: list | None = None) -> None:
    """Send a direct message; a failure to reach one person must never break the flow."""
    try:
        client.chat_postMessage(channel=user_id, text=text, blocks=blocks)
    except Exception:
        log.warning("Could not DM %s", user_id, exc_info=True)


def managers(deps: Deps) -> list[Employee]:
    return [e for e in deps.store.list_employees() if e.is_manager]
