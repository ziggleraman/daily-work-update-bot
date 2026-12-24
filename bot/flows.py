"""Reusable flows used by commands, buttons and events."""
from __future__ import annotations

import logging

from core.models import Employee
from core.summary import team_overview

from . import blocks as B
from .deps import Deps

log = logging.getLogger(__name__)


def publish_home(client, deps: Deps, emp: Employee) -> None:
    today = deps.settings.today()
    overview = team_overview(deps.store, today) if emp.is_manager else None
    view = B.home_view(emp, deps.store.get_update(emp.id, today), deps.store.list_assignments(emp.id), today,
                       overview, deps.settings.web_base_url)
    try:
        client.views_publish(user_id=emp.id, view=view)
    except Exception:
        log.warning("views_publish failed for %s", emp.id, exc_info=True)


def open_update_modal(client, deps: Deps, trigger_id: str, emp: Employee) -> None:
    today = deps.settings.today()
    client.views_open(trigger_id=trigger_id, view=B.update_modal(
        deps.store.list_assignments(emp.id, open_only=True), today, deps.store.get_update(emp.id, today)))


def open_progress_modal(client, deps: Deps, trigger_id: str, emp: Employee, assignment_id: int) -> None:
    a = deps.store.get_assignment(assignment_id)
    if a is None:
        client.views_open(trigger_id=trigger_id, view=B.notice_modal("Not found", "That assignment no longer exists."))
    elif a.employee_id != emp.id and not emp.is_manager:
        client.views_open(trigger_id=trigger_id, view=B.notice_modal("Not allowed", "You can only update your own assignments."))
    else:
        client.views_open(trigger_id=trigger_id, view=B.progress_modal(a))


def open_assign_modal(client, deps: Deps, trigger_id: str, emp: Employee) -> None:
    if not emp.is_manager:
        client.views_open(trigger_id=trigger_id, view=B.notice_modal("Managers only", "Only managers can assign work."))
    else:
        client.views_open(trigger_id=trigger_id, view=B.assign_modal(deps.store.list_projects()))
