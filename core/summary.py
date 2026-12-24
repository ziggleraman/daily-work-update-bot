"""One overview of 'where does the team stand today', used by both the Slack home tab and the web dashboard."""
from __future__ import annotations

from datetime import date, timedelta

from .store import Store


def team_overview(store: Store, day: date) -> dict:
    employees = [e for e in store.list_employees() if not e.is_manager]
    updates = {u.employee_id: u for u in store.list_updates(day=day)}
    submitted = [(e, updates[e.id]) for e in employees if e.id in updates]
    missing = [e for e in employees if e.id not in updates]
    open_assignments = store.list_assignments(open_only=True)
    due_soon = [a for a in open_assignments if a.due_date and day <= a.due_date <= day + timedelta(days=3)]
    return {
        "day": day,
        "total": len(employees),
        "submitted": submitted,
        "missing": missing,
        "submit_rate": round(100 * len(submitted) / len(employees)) if employees else 0,
        "open_blockers": store.list_blockers(open_only=True),
        "overdue": [a for a in open_assignments if a.is_overdue(day)],
        "due_soon": due_soon,
        "open_assignments": open_assignments,
        "avg_progress": round(sum(a.progress for a in open_assignments) / len(open_assignments)) if open_assignments else 0,
    }
