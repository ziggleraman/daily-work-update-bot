"""Scheduled Slack messages. Every job is safe to run twice: a database claim guarantees one message per person per day."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from core.summary import team_overview
from reports.analytics import build_report

from . import blocks as B
from .deps import Deps

log = logging.getLogger(__name__)


def is_workday(deps: Deps, day: date) -> bool:
    return day.weekday() in getattr(deps.settings, "workdays", (0, 1, 2, 3, 4))


def send_reminders(client, deps: Deps, followup: bool = False, today: date | None = None) -> dict:
    """DM everyone who has not reported yet. ``followup=True`` is the second, gentler nudge."""
    today = today or deps.settings.today()
    result = {"sent": 0, "skipped": 0, "failed": 0}
    if not is_workday(deps, today):
        return result
    kind = "followup" if followup else "reminder"
    for emp in deps.store.missing_updates(today):
        if not deps.store.claim_reminder(emp.id, today, kind):
            result["skipped"] += 1
            continue
        try:
            client.chat_postMessage(channel=emp.id, text="Please send your daily update",
                                    blocks=B.reminder_blocks(emp.name, followup))
            result["sent"] += 1
        except Exception:
            deps.store.release_reminder(emp.id, today, kind)           # allow a retry; never block the others
            result["failed"] += 1
            log.warning("Could not send %s to %s", kind, emp.id, exc_info=True)
    log.info("%s: %s", kind, result)
    return result


def send_manager_summary(client, deps: Deps, today: date | None = None) -> dict:
    """DM every manager the daily overview (once per manager per day)."""
    today = today or deps.settings.today()
    result = {"sent": 0, "skipped": 0, "failed": 0}
    if not is_workday(deps, today):
        return result
    managers = [e for e in deps.store.list_employees() if e.is_manager]
    if not managers:
        return result
    overview = team_overview(deps.store, today)
    report = build_report(deps.store, today - timedelta(days=6), today, today, getattr(deps.settings, "timezone", "UTC"),
                          getattr(deps.settings, "workdays", (0, 1, 2, 3, 4)))
    blocks = B.summary_blocks(overview, report, deps.settings.web_base_url)
    for m in managers:
        if not deps.store.claim_reminder(m.id, today, "summary"):
            result["skipped"] += 1
            continue
        try:
            client.chat_postMessage(channel=m.id, text=f"Daily summary {today:%d %b}", blocks=blocks)
            result["sent"] += 1
        except Exception:
            deps.store.release_reminder(m.id, today, "summary")
            result["failed"] += 1
            log.warning("Could not send the summary to %s", m.id, exc_info=True)
    log.info("summary: %s", result)
    return result


def build_jobs(client, deps: Deps):
    """The three daily jobs as (name, 'HH:MM', callable)."""
    s = deps.settings
    return [("reminder", s.reminder_time, lambda: send_reminders(client, deps)),
            ("followup", s.followup_time, lambda: send_reminders(client, deps, followup=True)),
            ("summary", s.summary_time, lambda: send_manager_summary(client, deps))]
