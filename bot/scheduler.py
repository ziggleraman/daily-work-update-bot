"""Tiny in-process scheduler (standard library only): runs named jobs at HH:MM on workdays, in the organisation's time zone."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Callable

from core.clock import zone

log = logging.getLogger(__name__)


def next_run(now: datetime, hhmm: str, workdays=(0, 1, 2, 3, 4)) -> datetime:
    """First HH:MM strictly after ``now`` that falls on a workday."""
    h, m = (int(x) for x in hhmm.split(":"))
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    for _ in range(8):
        if t.weekday() in workdays:
            return t
        t += timedelta(days=1)
    raise ValueError("no workdays configured")


class JobScheduler:
    def __init__(self, jobs: list[tuple[str, str, Callable[[], object]]], workdays=(0, 1, 2, 3, 4), tz: str = "UTC",
                 now_fn: Callable[[], datetime] | None = None, wait_fn: Callable[[float], object] | None = None,
                 catch_up_minutes: int = 120):
        self.jobs, self.workdays, self.catch_up = jobs, tuple(workdays), timedelta(minutes=catch_up_minutes)
        self.stop_event = threading.Event()
        self._now = now_fn or (lambda: datetime.now(zone(tz)).replace(tzinfo=None))
        self._wait = wait_fn or self.stop_event.wait

    def _run(self, name: str, fn) -> None:
        try:
            fn()
        except Exception:                              # one failing job must never stop the scheduler
            log.exception("Scheduled job %r failed", name)

    def catch_up_now(self) -> list[str]:
        """After a restart, run jobs whose time passed shortly ago today. Safe: jobs are idempotent."""
        now, ran = self._now(), []
        if now.weekday() not in self.workdays:
            return ran
        for name, hhmm, fn in self.jobs:
            h, m = (int(x) for x in hhmm.split(":"))
            due = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if due <= now <= due + self.catch_up:
                log.info("Catching up job %r (was due at %s)", name, hhmm)
                self._run(name, fn)
                ran.append(name)
        return ran

    def upcoming(self) -> tuple[datetime, str, Callable]:
        now = self._now()
        return min(((next_run(now, hhmm, self.workdays), name, fn) for name, hhmm, fn in self.jobs), key=lambda x: x[0])

    def run_forever(self) -> None:
        self.catch_up_now()
        while not self.stop_event.is_set():
            when, name, fn = self.upcoming()
            log.info("Next job: %s at %s", name, when.strftime("%a %d %b %H:%M"))
            while not self.stop_event.is_set() and (when - self._now()).total_seconds() > 0:
                self._wait(min((when - self._now()).total_seconds(), 30))
            if self.stop_event.is_set():
                break
            self._run(name, fn)
            self._wait(1)                              # step past the minute so the same job isn't picked twice

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, name="job-scheduler", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self.stop_event.set()
