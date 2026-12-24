"""Plain data objects shared by the Slack bot, the web dashboard and the stores."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

STATUSES = ("todo", "in_progress", "blocked", "done")
PRIORITIES = ("low", "medium", "high", "urgent")
SEVERITIES = ("low", "medium", "high")

STATUS_LABELS = {"todo": "To do", "in_progress": "In progress", "blocked": "Blocked", "done": "Done"}


@dataclass
class Employee:
    id: str                       # Slack member ID, e.g. "U012ABC"
    name: str
    email: str = ""
    team: str = ""
    username: str = ""            # web-dashboard login (managers only)
    is_manager: bool = False
    active: bool = True


@dataclass
class Project:
    id: int
    name: str
    description: str = ""
    status: str = "active"


@dataclass
class Assignment:
    id: int
    employee_id: str
    employee_name: str
    title: str
    project_id: int | None = None
    project_name: str = ""
    description: str = ""
    due_date: date | None = None
    priority: str = "medium"
    status: str = "todo"
    progress: int = 0
    created_by: str = ""
    created_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.status != "done"

    def is_overdue(self, today: date) -> bool:
        return bool(self.due_date and self.is_open and self.due_date < today)


@dataclass
class DailyUpdate:
    id: int
    employee_id: str
    employee_name: str
    day: date
    yesterday: str
    today: str
    blockers: str = ""
    blocker_severity: str = ""
    assignment_ids: list[int] = field(default_factory=list)
    created_at: datetime | None = None


@dataclass
class Blocker:
    id: int
    employee_id: str
    employee_name: str
    day: date
    text: str
    severity: str = "medium"
    update_id: int | None = None
    resolved: bool = False
    resolved_by: str = ""
    resolved_at: datetime | None = None


@dataclass
class AssignmentEvent:
    """One entry in an assignment's history (progress / status change or a note)."""
    id: int
    assignment_id: int
    at: datetime
    by: str
    by_name: str = ""
    old_status: str = ""
    new_status: str = ""
    old_progress: int = 0
    new_progress: int = 0
    note: str = ""
