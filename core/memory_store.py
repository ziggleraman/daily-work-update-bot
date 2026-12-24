"""In-memory store: used for demo mode and as the reference implementation in tests.

It follows exactly the same cleaning/validation rules as ``SqliteStore``; both run the same contract tests."""
from __future__ import annotations

import threading
from datetime import date

from werkzeug.security import check_password_hash, generate_password_hash

from . import validation as V
from .clock import now_utc
from .models import Assignment, AssignmentEvent, Blocker, DailyUpdate, Employee, Project
from .rules import resolve_state
from .store import UNSET, Store

_DUMMY_HASH = generate_password_hash("not-a-real-password")


class MemoryStore(Store):
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._employees: dict[str, Employee] = {}
        self._hashes: dict[str, str] = {}
        self._projects: dict[int, Project] = {}
        self._assignments: dict[int, Assignment] = {}
        self._events: list[AssignmentEvent] = []
        self._updates: dict[tuple[str, date], DailyUpdate] = {}
        self._blockers: dict[int, Blocker] = {}
        self._reminders: set[tuple[str, date, str]] = set()
        self._ids = {"project": 0, "assignment": 0, "update": 0, "blocker": 0, "event": 0}

    def _next(self, kind: str) -> int:
        self._ids[kind] += 1
        return self._ids[kind]

    # ---------------------------------------------------------------- people
    def upsert_employee(self, emp_id, name, email="", team="", is_manager=None):
        f = V.prepare_employee(emp_id, name, email, team)
        with self._lock:
            e = self._employees.get(f["id"])
            if e is None:
                e = self._employees[f["id"]] = Employee(f["id"], f["name"] or f["id"], f["email"], f["team"])
            else:
                e.name, e.email, e.team = f["name"] or e.name, f["email"] or e.email, f["team"] or e.team
            if is_manager is not None:
                e.is_manager = bool(is_manager)
            return e

    def get_employee(self, emp_id):
        return self._employees.get(emp_id)

    def list_employees(self, active_only=True):
        return sorted((e for e in self._employees.values() if e.active or not active_only),
                      key=lambda e: e.name.lower())

    def set_manager_credentials(self, emp_id, username, password):
        u = V.check_username(username)
        V.check_password(password, u)
        with self._lock:
            e = self._employees.get(emp_id)
            if e is None:
                raise V.ValidationError("id", "Unknown employee.")
            if any(x.username == u and x.id != emp_id for x in self._employees.values()):
                raise V.ValidationError("username", "That username is already taken.")
            self._hashes.pop(e.username, None)
            e.username, e.is_manager = u, True
            self._hashes[u] = generate_password_hash(password)
            return e

    def add_manager_login(self, emp_id, username, password):          # kept for older callers
        return self.set_manager_credentials(emp_id, username, password)

    def authenticate(self, username, password):
        u = (username or "").strip().lower()
        e = next((x for x in self._employees.values() if x.username and x.username == u), None)
        ok = check_password_hash(self._hashes.get(u, "") if e else _DUMMY_HASH, password or "")   # constant-ish time
        return e if (e and ok and e.is_manager and e.active) else None

    def set_active(self, emp_id, active):
        with self._lock:
            e = self._employees.get(emp_id)
            if e:
                e.active = bool(active)
            return e

    # ---------------------------------------------------------------- projects & assignments
    def list_projects(self):
        return sorted(self._projects.values(), key=lambda p: p.name.lower())

    def create_project(self, name, description=""):
        n, d = V.prepare_project(name, description)
        with self._lock:
            if any(p.name.lower() == n.lower() for p in self._projects.values()):
                raise V.ValidationError("name", "A project with that name already exists.")
            p = Project(self._next("project"), n, d)
            self._projects[p.id] = p
            return p

    def _hydrate(self, a: Assignment) -> Assignment:
        e = self._employees.get(a.employee_id)
        p = self._projects.get(a.project_id) if a.project_id else None
        a.employee_name = e.name if e else a.employee_id
        a.project_name = p.name if p else ""
        return a

    def list_assignments(self, employee_id=None, open_only=False, project_id=None):
        rows = [self._hydrate(a) for a in self._assignments.values()
                if (employee_id is None or a.employee_id == employee_id)
                and (not open_only or a.is_open) and (project_id is None or a.project_id == project_id)]
        return sorted(rows, key=lambda a: (a.due_date is None, a.due_date or date.max, a.id))

    def get_assignment(self, assignment_id):
        a = self._assignments.get(assignment_id)
        return self._hydrate(a) if a else None

    def create_assignment(self, employee_id, title, project_id=None, description="", due_date=None,
                          priority="medium", created_by=""):
        f = V.prepare_assignment(title, description, priority, due_date)
        with self._lock:
            if employee_id not in self._employees:
                raise V.ValidationError("employee", "Please choose who the task is for.")
            if project_id is not None and project_id not in self._projects:
                raise V.ValidationError("project", "That project does not exist.")
            a = Assignment(self._next("assignment"), employee_id, "", f["title"], project_id, "", f["description"],
                           f["due_date"], f["priority"], "todo", 0, created_by, now_utc())
            self._assignments[a.id] = a
            return self._hydrate(a)

    def update_assignment(self, assignment_id, *, status=None, progress=None, employee_id=None, due_date=UNSET,
                          priority=None, title=None, note="", by=""):
        status, progress = V.check_progress(status, progress)
        if priority is not None and priority not in ("low", "medium", "high", "urgent"):
            raise V.ValidationError("priority", "Please choose a valid priority.")
        if due_date is not UNSET:
            due_date = V.check_due_date(due_date)
        new_title = V.require_text(title, "title", "task", V.LIMITS["title"], multiline=False) if title else None
        note = V.clean_text(note, V.LIMITS["note"])
        with self._lock:
            a = self._assignments.get(assignment_id)
            if a is None:
                return None
            if employee_id and employee_id not in self._employees:
                raise V.ValidationError("employee", "Please choose an assignee.")
            old_status, old_progress = a.status, a.progress
            a.status, a.progress = resolve_state(a.status, a.progress, status, progress)
            if employee_id:
                a.employee_id = employee_id
            if due_date is not UNSET:
                a.due_date = due_date
            if priority:
                a.priority = priority
            if new_title:
                a.title = new_title
            if (a.status, a.progress) != (old_status, old_progress) or note:
                who = self._employees.get(by)
                self._events.append(AssignmentEvent(self._next("event"), a.id, now_utc(), by, who.name if who else by,
                                                    old_status, a.status, old_progress, a.progress, note))
            return self._hydrate(a)

    def assignment_history(self, assignment_id):
        return sorted((e for e in self._events if e.assignment_id == assignment_id), key=lambda e: -e.id)

    def list_events(self, since=None):
        return sorted((e for e in self._events if since is None or e.at.date() >= since), key=lambda e: e.id)

    def claim_reminder(self, employee_id, day, kind):
        with self._lock:
            key = (employee_id, day, kind)
            if key in self._reminders:
                return False
            self._reminders.add(key)
            return True

    def release_reminder(self, employee_id, day, kind):
        with self._lock:
            self._reminders.discard((employee_id, day, kind))

    # ---------------------------------------------------------------- updates & blockers
    def save_update(self, employee_id, day, yesterday, today, assignment_ids=None, blockers="", severity=""):
        f = V.prepare_update(yesterday, today, blockers, severity)
        with self._lock:
            emp = self._employees.get(employee_id)
            if emp is None:
                raise V.ValidationError("employee", "Unknown employee.")
            own = {a.id for a in self._assignments.values() if a.employee_id == employee_id}
            ids = [i for i in V.clean_assignment_ids(assignment_ids) if i in own]
            old = self._updates.get((employee_id, day))
            upd = DailyUpdate(old.id if old else self._next("update"), employee_id, emp.name, day, f["yesterday"],
                              f["today"], f["blockers"], f["severity"], ids, old.created_at if old else now_utc())
            self._updates[(employee_id, day)] = upd
            current = next((b for b in self._blockers.values() if b.update_id == upd.id), None)
            if f["blockers"]:
                if current and current.text == f["blockers"]:
                    current.severity = f["severity"]                    # same blocker: keep its resolved state
                else:
                    if current:
                        del self._blockers[current.id]
                    b = Blocker(self._next("blocker"), employee_id, emp.name, day, f["blockers"], f["severity"], upd.id)
                    self._blockers[b.id] = b
            elif current:
                del self._blockers[current.id]
            return upd

    def get_update(self, employee_id, day):
        return self._updates.get((employee_id, day))

    def list_updates(self, day=None, employee_id=None, since=None, limit=200):
        rows = [u for u in self._updates.values()
                if (day is None or u.day == day) and (employee_id is None or u.employee_id == employee_id)
                and (since is None or u.day >= since)]
        rows.sort(key=lambda u: (u.day, u.created_at, u.id), reverse=True)
        for u in rows:
            e = self._employees.get(u.employee_id)
            u.employee_name = e.name if e else u.employee_name
        return rows[:limit]

    def list_blockers(self, open_only=True):
        rows = [b for b in self._blockers.values() if not (open_only and b.resolved)]
        for b in rows:
            e = self._employees.get(b.employee_id)
            b.employee_name = e.name if e else b.employee_name
        return sorted(rows, key=lambda b: (b.resolved, -b.day.toordinal(), -b.id))

    def resolve_blocker(self, blocker_id, by=""):
        with self._lock:
            b = self._blockers.get(blocker_id)
            if b and not b.resolved:
                b.resolved, b.resolved_by, b.resolved_at = True, by, now_utc()
            return b

    # ---------------------------------------------------------------- demo
    @classmethod
    def with_demo_data(cls, today: date) -> "MemoryStore":
        from .demo import seed_demo
        return seed_demo(cls(), today)
