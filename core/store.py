"""The data-access contract.

The Slack bot and the web dashboard only ever talk to a ``Store``. Part 1 ships an in-memory demo
store; Part 2 adds the SQLite store behind this exact interface, so no interface code changes.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime

from .models import Assignment, AssignmentEvent, Blocker, DailyUpdate, Employee, Project


class _Unset:
    """Marker meaning 'leave this field unchanged' (so that None can mean 'clear it')."""
    def __repr__(self):
        return "UNSET"


UNSET = _Unset()


class Store(ABC):
    # ---- people & login
    @abstractmethod
    def upsert_employee(self, emp_id: str, name: str, email: str = "", team: str = "",
                        is_manager: bool | None = None) -> Employee: ...
    @abstractmethod
    def get_employee(self, emp_id: str) -> Employee | None: ...
    @abstractmethod
    def list_employees(self, active_only: bool = True) -> list[Employee]: ...
    @abstractmethod
    def authenticate(self, username: str, password: str) -> Employee | None:
        """Manager login for the web dashboard. Returns the manager or None."""
    @abstractmethod
    def set_manager_credentials(self, emp_id: str, username: str, password: str) -> Employee:
        """Make someone a manager with a web login (password is stored hashed). Raises ValidationError."""
    @abstractmethod
    def set_active(self, emp_id: str, active: bool) -> Employee | None:
        """Deactivate (or reactivate) someone: no more reminders, history is kept."""

    # ---- projects & assignments
    @abstractmethod
    def list_projects(self) -> list[Project]: ...
    @abstractmethod
    def create_project(self, name: str, description: str = "") -> Project: ...
    @abstractmethod
    def list_assignments(self, employee_id: str | None = None, open_only: bool = False,
                         project_id: int | None = None) -> list[Assignment]: ...
    @abstractmethod
    def get_assignment(self, assignment_id: int) -> Assignment | None: ...
    @abstractmethod
    def create_assignment(self, employee_id: str, title: str, project_id: int | None = None,
                          description: str = "", due_date: date | None = None, priority: str = "medium",
                          created_by: str = "") -> Assignment: ...
    @abstractmethod
    def update_assignment(self, assignment_id: int, *, status: str | None = None, progress: int | None = None,
                          employee_id: str | None = None,
                          due_date: date | None | _Unset = UNSET, priority: str | None = None,
                          title: str | None = None, note: str = "", by: str = "") -> Assignment | None:
        """Change an assignment. Omitted fields stay as they are; due_date=None removes the due date."""

    @abstractmethod
    def assignment_history(self, assignment_id: int) -> list[AssignmentEvent]:
        """Newest first."""

    # ---- daily updates & blockers
    @abstractmethod
    def save_update(self, employee_id: str, day: date, yesterday: str, today: str,
                    assignment_ids: list[int] | None = None, blockers: str = "",
                    severity: str = "") -> DailyUpdate:
        """Create or replace the employee's update for that day (one per person per day)."""
    @abstractmethod
    def get_update(self, employee_id: str, day: date) -> DailyUpdate | None: ...
    @abstractmethod
    def list_updates(self, day: date | None = None, employee_id: str | None = None,
                     since: date | None = None, limit: int = 200) -> list[DailyUpdate]: ...
    @abstractmethod
    def list_blockers(self, open_only: bool = True) -> list[Blocker]: ...
    @abstractmethod
    def resolve_blocker(self, blocker_id: int, by: str = "") -> Blocker | None: ...

    @abstractmethod
    def list_events(self, since: date | None = None) -> list[AssignmentEvent]:
        """Every assignment history entry with a timestamp on/after ``since`` (UTC midnight), oldest first."""

    # ---- reminders (so scheduled messages are sent at most once per person per day)
    @abstractmethod
    def claim_reminder(self, employee_id: str, day: date, kind: str) -> bool:
        """Atomically record 'we are sending this'. True = you may send it; False = already claimed."""
    @abstractmethod
    def release_reminder(self, employee_id: str, day: date, kind: str) -> None:
        """Undo a claim when sending failed, so a retry is possible."""

    # ---- convenience built on the primitives above
    def missing_updates(self, day: date) -> list[Employee]:
        done = {u.employee_id for u in self.list_updates(day=day)}
        return [e for e in self.list_employees() if not e.is_manager and e.id not in done]


def get_store(settings) -> Store:
    """Build the store chosen by STORE_BACKEND."""
    if settings.store_backend == "memory":
        from .memory_store import MemoryStore
        return MemoryStore.with_demo_data(settings.today())
    if settings.store_backend == "sqlite":
        from .sqlite_store import SqliteStore
        return SqliteStore(settings.database_path)
    raise ValueError(f"Unknown STORE_BACKEND {settings.store_backend!r}. Use 'sqlite' or 'memory'.")
