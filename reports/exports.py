"""CSV exports. Cells that start with = + - @ are neutralised so Excel never runs text typed by an employee as a formula."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime

from core.store import Store

from .analytics import Report

_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    """Prefix risky text with an apostrophe (CSV/formula injection). Numbers and dates pass through."""
    if isinstance(value, str) and value.startswith(_DANGEROUS):
        return "'" + value
    if isinstance(value, (date, datetime)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    return "" if value is None else value


def to_csv(headers: list[str], rows) -> bytes:
    """UTF-8 with BOM, so Excel opens accents and non-Latin text correctly."""
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(headers)
    for row in rows:
        w.writerow([safe_cell(c) for c in row])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def updates_csv(store: Store, start: date, end: date) -> bytes:
    rows = [u for u in store.list_updates(since=start, limit=1_000_000) if u.day <= end]
    titles = {a.id: a.title for a in store.list_assignments()}
    return to_csv(["date", "employee", "yesterday", "today", "assigned_tasks", "blocker", "blocker_severity"],
                  [(u.day, u.employee_name, u.yesterday, u.today, "; ".join(titles.get(i, str(i)) for i in u.assignment_ids),
                    u.blockers, u.blocker_severity) for u in sorted(rows, key=lambda u: (u.day, u.employee_name))])


def assignments_csv(store: Store) -> bytes:
    return to_csv(["id", "employee", "project", "title", "priority", "status", "progress_percent", "due_date", "description"],
                  [(a.id, a.employee_name, a.project_name, a.title, a.priority, a.status, a.progress, a.due_date, a.description)
                   for a in store.list_assignments()])


def blockers_csv(store: Store) -> bytes:
    return to_csv(["employee", "reported_on", "severity", "text", "resolved", "resolved_by", "resolved_at"],
                  [(b.employee_name, b.day, b.severity, b.text, "yes" if b.resolved else "no", b.resolved_by, b.resolved_at)
                   for b in store.list_blockers(open_only=False)])


def activity_csv(report: Report) -> bytes:
    return to_csv(["employee", "team", "updates", "expected", "submission_rate_percent", "streak_workdays", "tasks_completed",
                   "progress_points_gained", "open_tasks", "overdue", "blocked", "open_blockers"],
                  [(a.employee.name, a.employee.team, a.updates, a.expected, a.rate, a.streak, a.completed, a.progress_gained,
                    a.open_tasks, a.overdue, a.blocked, a.open_blockers) for a in report.activity])
