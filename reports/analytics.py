"""Turns raw store data into the numbers managers care about. One ``Report`` feeds web, PDF, CSV and Slack.

Definitions
-----------
* Submission rate  = updates received / updates expected, where expected = active non-manager employees x workdays
                     (today counts only if it is a workday; future days never count).
* Completed        = assignments that moved to "done" during the period (from the assignment history).
* Progress gained  = sum of positive progress changes recorded in the period.
* Blocker age      = days between the day it was reported and today (open) or its resolution (resolved).
* The employee list is today's: people who left or joined mid-period are not reconstructed historically.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from statistics import mean

from core.clock import zone
from core.models import Assignment, Blocker, Employee
from core.store import Store

DEFAULT_WORKDAYS = (0, 1, 2, 3, 4)
STATUS_ORDER = ("todo", "in_progress", "blocked", "done")
MAX_SPAN_DAYS = 366


def local_date(dt: datetime, tz: str) -> date:
    """Stores keep naive UTC timestamps; reports bucket them by the organisation's calendar day."""
    return dt.replace(tzinfo=timezone.utc).astimezone(zone(tz)).date()


def workdays_between(start: date, end: date, workdays=DEFAULT_WORKDAYS) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() in workdays:
            out.append(d)
        d += timedelta(days=1)
    return out


@dataclass
class DayPoint:
    day: date
    submitted: int
    expected: int

    @property
    def rate(self) -> float | None:
        return round(100 * self.submitted / self.expected, 1) if self.expected else None


@dataclass
class EmployeeActivity:
    employee: Employee
    updates: int = 0
    expected: int = 0
    streak: int = 0
    last_update: date | None = None
    completed: int = 0
    progress_gained: int = 0
    open_tasks: int = 0
    overdue: int = 0
    blocked: int = 0
    open_blockers: int = 0
    avg_progress: int | None = None

    @property
    def rate(self) -> float | None:
        return round(100 * self.updates / self.expected, 1) if self.expected else None


@dataclass
class ProjectRow:
    name: str
    total: int = 0
    done: int = 0
    blocked: int = 0
    overdue: int = 0
    avg_progress: int = 0

    @property
    def open(self) -> int:
        return self.total - self.done


@dataclass
class Report:
    start: date
    end: date
    today: date
    people: list[Employee]
    workdays: list[date]
    kpis: dict
    series: list[DayPoint]
    completions: list[tuple[date, int]]
    activity: list[EmployeeActivity]
    status_counts: dict[str, int]
    projects: list[ProjectRow]
    open_blockers: list[Blocker]
    period_blockers: list[Blocker]
    overdue: list[Assignment]
    insights: list[str] = field(default_factory=list)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


def _streak(updated_days: set[date], workdays: list[date], today: date) -> int:
    """Consecutive workdays with an update, counting back from the latest workday (today gets a grace period)."""
    run = 0
    for d in reversed(workdays):
        if d in updated_days:
            run += 1
        elif d == today:
            continue                          # today isn't over yet: don't break the streak
        else:
            break
    return run


def build_report(store: Store, start: date, end: date, today: date, tz: str = "UTC",
                 workdays_cfg=DEFAULT_WORKDAYS) -> Report:
    end = min(end, today)
    if start > end:
        raise ValueError("start must not be after end")
    if (end - start).days + 1 > MAX_SPAN_DAYS:
        raise ValueError(f"Reports cover at most {MAX_SPAN_DAYS} days")

    people = [e for e in store.list_employees() if not e.is_manager]
    ids = {e.id for e in people}
    days = workdays_between(start, end, workdays_cfg)

    # ---- submissions
    # streaks look back past the period start, so read at least 60 days of history
    history = [u for u in store.list_updates(since=min(start, today - timedelta(days=60)), limit=1_000_000)
               if u.day <= max(end, today) and u.employee_id in ids]
    by_day: dict[date, set[str]] = defaultdict(set)
    by_person: dict[str, set[date]] = defaultdict(set)
    for u in history:
        by_person[u.employee_id].add(u.day)
        if start <= u.day <= end:
            by_day[u.day].add(u.employee_id)
    series = [DayPoint(d, len(by_day[d]), len(people)) for d in days]
    expected_total = len(people) * len(days)
    submitted_total = sum(len(by_day[d] & ids) for d in days)            # weekend updates don't count towards the rate

    # ---- assignments and what changed in the period
    assignments = store.list_assignments()
    owner = {a.id: a.employee_id for a in assignments}
    open_items = [a for a in assignments if a.is_open]
    overdue = [a for a in open_items if a.is_overdue(today)]
    completions_by_day: dict[date, int] = defaultdict(int)
    completed_by, gained_by = defaultdict(int), defaultdict(int)
    for ev in store.list_events(since=start - timedelta(days=1)):
        d = local_date(ev.at, tz)
        if not start <= d <= end or ev.assignment_id not in owner:
            continue
        who = owner[ev.assignment_id]
        if ev.new_status == "done" and ev.old_status != "done":
            completions_by_day[d] += 1
            completed_by[who] += 1
        gained_by[who] += max(0, ev.new_progress - ev.old_progress)
    completions = [(d, completions_by_day[d]) for d in (start + timedelta(days=i) for i in range((end - start).days + 1))]

    # ---- blockers
    all_blockers = store.list_blockers(open_only=False)
    open_blockers = [b for b in all_blockers if not b.resolved]
    period_blockers = [b for b in all_blockers if start <= b.day <= end]
    resolve_days = [(local_date(b.resolved_at, tz) - b.day).days for b in all_blockers if b.resolved and b.resolved_at]
    stale = [b for b in open_blockers if (today - b.day).days >= 3]

    # ---- per employee
    activity = []
    for e in people:
        mine = [a for a in open_items if a.employee_id == e.id]
        activity.append(EmployeeActivity(
            e, len(by_person[e.id] & set(days)), len(days), _streak(by_person[e.id], workdays_between(
                today - timedelta(days=60), today, workdays_cfg), today),
            max(by_person[e.id]) if by_person[e.id] else None, completed_by[e.id], gained_by[e.id], len(mine),
            sum(a.is_overdue(today) for a in mine), sum(a.status == "blocked" for a in mine),
            sum(b.employee_id == e.id for b in open_blockers),
            round(mean(a.progress for a in mine)) if mine else None))
    activity.sort(key=lambda r: (-r.completed, -r.progress_gained, r.employee.name.lower()))

    # ---- projects
    projects = []
    for name in sorted({a.project_name for a in assignments if a.project_name}, key=str.lower):
        items = [a for a in assignments if a.project_name == name]
        projects.append(ProjectRow(name, len(items), sum(a.status == "done" for a in items),
                                   sum(a.status == "blocked" for a in items), sum(a.is_overdue(today) for a in items),
                                   round(mean(a.progress for a in items))))

    today_set = by_day.get(today, set()) & ids
    kpis = {
        "people": len(people),
        "submission_rate": round(100 * submitted_total / expected_total, 1) if expected_total else None,
        "submitted_today": len(today_set) if today.weekday() in workdays_cfg else None,
        "missing_today": len(ids - today_set) if today.weekday() in workdays_cfg else None,
        "open_blockers": len(open_blockers),
        "stale_blockers": len(stale),
        "avg_blocker_days": round(mean(resolve_days), 1) if resolve_days else None,
        "open_tasks": len(open_items),
        "overdue": len(overdue),
        "completed": sum(completions_by_day.values()),
        "avg_progress": round(mean(a.progress for a in open_items)) if open_items else None,
    }
    report = Report(start, end, today, people, days, kpis, series, completions, activity,
                    {s: sum(a.status == s for a in assignments) for s in STATUS_ORDER}, projects, open_blockers,
                    period_blockers, overdue)
    report.insights = make_insights(report)
    return report


def make_insights(r: Report) -> list[str]:
    k, out = r.kpis, []
    if not r.people:
        return ["No employees yet. People appear after they first use the Slack bot."]
    if k["submission_rate"] is not None:
        verdict = "excellent" if k["submission_rate"] >= 90 else "good" if k["submission_rate"] >= 75 else "low"
        out.append(f"Update submission rate was {k['submission_rate']:.0f}% over {len(r.workdays)} workdays ({verdict}).")
    if k["missing_today"]:
        names = [a.employee.name for a in r.activity if not _submitted_today(r, a.employee.id)]
        out.append(f"{k['missing_today']} still missing today: {', '.join(names[:5])}{'…' if len(names) > 5 else ''}.")
    quiet = [a for a in r.activity if a.rate is not None and a.rate < 60 and a.expected >= 3]
    if quiet:
        out.append("Low submission rate (under 60%): " + ", ".join(f"{a.employee.name} ({a.rate:.0f}%)" for a in quiet[:4]) + ".")
    best = max(r.activity, key=lambda a: a.streak, default=None)
    if best and best.streak >= 5:
        out.append(f"{best.employee.name} has the longest reporting streak: {best.streak} workdays in a row.")
    if k["completed"]:
        top = max(r.activity, key=lambda a: a.completed)
        out.append(f"{k['completed']} tasks were completed in this period; most by {top.employee.name} ({top.completed}).")
    else:
        out.append("No tasks were marked done in this period.")
    if k["overdue"]:
        out.append(f"{k['overdue']} open task(s) are overdue: " + ", ".join(
            f"{a.title} ({a.employee_name})" for a in r.overdue[:3]) + ("…" if len(r.overdue) > 3 else "") + ".")
    if k["open_blockers"]:
        txt = f"{k['open_blockers']} open blocker(s)"
        if k["stale_blockers"]:
            txt += f", {k['stale_blockers']} older than 3 days"
        out.append(txt + ".")
    if k["avg_blocker_days"] is not None:
        out.append(f"Blockers were resolved in {k['avg_blocker_days']:.1f} days on average.")
    stalled = [p for p in r.projects if p.blocked and p.blocked >= max(1, p.open // 2)]
    if stalled:
        out.append("Projects with many blocked tasks: " + ", ".join(p.name for p in stalled) + ".")
    return out


def _submitted_today(r: Report, emp_id: str) -> bool:
    return any(a.employee.id == emp_id and a.last_update == r.today for a in r.activity)
