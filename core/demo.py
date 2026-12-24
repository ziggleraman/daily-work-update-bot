"""Fictional demo data, written through the public Store API so it works on any backend.

Two weeks of history are *simulated day by day* (using the controllable clock) so charts and reports have
realistic content: submissions with a few gaps, steady progress, tasks completed on different days, blockers
that were resolved and one that is still open."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from . import clock
from .store import Store

DEMO_USERNAME, DEMO_PASSWORD = "manager", "manager-demo-123"

_PEOPLE = [("U0000001", "Anika Sharma", "Platform"), ("U0000002", "Lukas Meyer", "Platform"),
           ("U0000003", "Priya Nair", "Automation"), ("U0000004", "Jonas Weber", "Automation"),
           ("U0000005", "Meera Iyer", "Cloud"), ("U0000006", "Tom Becker", "Cloud")]
_TEXTS = {"U0000001": ("Reviewed MQTT library options", "Implement reconnect logic and unit tests"),
          "U0000002": ("Built CSV export endpoint", "Add export button and finish review"),
          "U0000003": ("Debugged installer on Windows 11", "Prepare fix and ask QA for a re-test"),
          "U0000004": ("Finished API docs", "Investigate chart rendering bug"),
          "U0000005": ("Created staging checklist", "Request staging credentials"),
          "U0000006": ("Analysed settings schema", "Draft migration script")}
# (employee, project, title, due offset, priority, final progress, day index when finished or None)
_PLAN = [("U0000001", "Edge Gateway", "Implement MQTT reconnect logic", 3, "high", 60, None),
         ("U0000001", "Edge Gateway", "Write gateway integration tests", 8, "medium", 10, None),
         ("U0000002", "Insights Portal", "Dashboard export to CSV", 2, "medium", 85, None),
         ("U0000003", "Automation Toolkit", "Plug-in installer fixes", -2, "urgent", 40, None),
         ("U0000004", "Automation Toolkit", "Update plug-in API docs", 5, "low", 100, 6),
         ("U0000004", "Insights Portal", "Fix chart rendering bug", 1, "high", 30, None),
         ("U0000005", "Edge Gateway", "Deploy staging environment", 4, "medium", 0, None),
         ("U0000006", "Insights Portal", "Migrate user settings table", 10, "medium", 20, None),
         ("U0000002", "Insights Portal", "Fix pagination on reports", -5, "medium", 100, 3),
         ("U0000003", "Automation Toolkit", "Write installer smoke tests", -6, "low", 100, 5),
         ("U0000006", "Edge Gateway", "Update firmware changelog", -3, "low", 100, 8)]
_MISSING = {"U0000005": {1, 2, 5, 7, 9}, "U0000006": {0, 3, 6, 9}, "U0000002": {4}, "U0000001": {8}}  # day indexes


def seed_demo(store: Store, today: date) -> Store:
    """Add a manager, six employees, three projects, 11 assignments and ~two weeks of simulated activity."""
    workdays = [today - timedelta(days=i) for i in range(14, -1, -1) if (today - timedelta(days=i)).weekday() < 5]
    stamp = lambda d, h=9: datetime.combine(d, time(h, 0))                    # naive UTC; midday-safe for most time zones
    try:
        clock.set_now(stamp(workdays[0] - timedelta(days=1), 12))
        store.upsert_employee("UMGR0001", "Maria Keller", "maria.keller@example.com", "Engineering", True)
        store.set_manager_credentials("UMGR0001", DEMO_USERNAME, DEMO_PASSWORD)
        for pid, name, team in _PEOPLE:
            store.upsert_employee(pid, name, f"{name.split()[0].lower()}@example.com", team, False)
        proj = {n: store.create_project(n, d) for n, d in [("Edge Gateway", "Firmware and cloud connector"),
                                                            ("Insights Portal", "Customer analytics web app"),
                                                            ("Automation Toolkit", "Engineering plug-ins")]}
        made = [store.create_assignment(emp, title, proj[pr].id, "", today + timedelta(days=due), prio, "UMGR0001")
                for emp, pr, title, due, prio, _, _ in _PLAN]
        by_title = {a.title: a for a in made}
        n = len(workdays)

        for i, day in enumerate(workdays):
            clock.set_now(stamp(day, 12))
            for (emp, _, title, _, _, final, finish_idx), a in zip(_PLAN, made):
                if final == 0:
                    continue
                last = finish_idx if finish_idx is not None else n - 1
                if i <= last and i % 2 == 0 or i == finish_idx:
                    pct = 100 if i == finish_idx else min(final if finish_idx is None else 95, round(final * (i + 1) / (last + 1)))
                    store.update_assignment(a.id, progress=pct, note="Daily progress", by=emp)
            for emp, (y, t) in _TEXTS.items():
                if i in _MISSING.get(emp, ()) or (day == today and emp in ("U0000005", "U0000006")):
                    continue
                mine = [a.id for a in made if a.employee_id == emp and a.is_open][:2] or [made[0].id]
                blocker, sev = "", ""
                if emp == "U0000003" and i == n - 6:
                    blocker, sev = "Waiting for a Windows test machine from IT.", "medium"
                if emp == "U0000005" and i == n - 5:
                    blocker, sev = "Need credentials for the staging cluster.", "medium"
                if emp == "U0000004" and day == today:
                    blocker, sev = "Chart library throws errors on Safari; need a design decision.", "high"
                store.save_update(emp, day, y, t, mine, blocker, sev)
            if i == n - 4:                                                     # Priya's blocker gets resolved
                for b in store.list_blockers(open_only=True):
                    if b.employee_id == "U0000003":
                        store.resolve_blocker(b.id, "UMGR0001")
        clock.set_now(stamp(today, 12))
        store.update_assignment(by_title["Fix chart rendering bug"].id, status="blocked", by="U0000004")
    finally:
        clock.set_now(None)
    return store
