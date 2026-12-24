"""Helpers shared by every way of starting the app."""
from __future__ import annotations

import logging

from config import Settings
from core.store import Store

log = logging.getLogger(__name__)

NO_MANAGER_HINT = ("\nNo manager account exists yet, so nobody can sign in to the web dashboard. Create one with:\n"
                   '  python manage.py create-manager --slack-id U0123ABCDEF --name "Your Name" --username yourname\n'
                   "(or try the fictional demo:  python run_web.py --demo)\n")


def has_manager_login(store: Store) -> bool:
    return any(e.is_manager and e.username for e in store.list_employees())


def start_scheduler(settings: Settings, store: Store, client):
    """Start the daily reminder / summary jobs in a background thread. Returns the scheduler (or None if disabled)."""
    if not settings.scheduler_enabled:
        log.info("Scheduler disabled (SCHEDULER_ENABLED=false)")
        return None
    from .deps import Deps
    from .jobs import build_jobs
    from .scheduler import JobScheduler
    scheduler = JobScheduler(build_jobs(client, Deps(store, settings)), settings.workdays, settings.timezone)
    scheduler.start()
    log.info("Scheduler on: reminder %s, follow-up %s, manager summary %s (%s)", settings.reminder_time,
             settings.followup_time, settings.summary_time, settings.timezone)
    return scheduler
