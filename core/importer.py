"""Bulk-import assignments from a CSV file (e.g. exported from Excel / Jira) with cleaning and a row-by-row report.

Expected columns (names are matched flexibly, any order):
  employee  (Slack ID, e-mail or full name) | title | project | description | due | priority
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import validation as V
from .models import Assignment
from .store import Store

COLUMN_ALIASES = {
    "employee": {"employee", "assignee", "assigned_to", "developer", "person", "user", "owner", "slack_id", "email", "name"},
    "title": {"title", "task", "assignment", "summary", "work_item"},
    "project": {"project", "project_name", "product"},
    "description": {"description", "details", "notes"},
    "due": {"due", "due_date", "deadline", "due_on"},
    "priority": {"priority", "prio", "importance"},
}
PRIORITY_WORDS = {"p0": "urgent", "p1": "urgent", "critical": "urgent", "blocker": "urgent", "asap": "urgent",
                  "p2": "high", "major": "high", "hi": "high", "important": "high",
                  "p3": "medium", "normal": "medium", "med": "medium", "moderate": "medium", "": "medium",
                  "p4": "low", "minor": "low", "lo": "low", "trivial": "low"}
DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d")


@dataclass
class ImportReport:
    created: list[Assignment] = field(default_factory=list)
    errors: list[tuple[int, str]] = field(default_factory=list)          # (csv row number, message)
    duplicates: int = 0
    projects_created: list[str] = field(default_factory=list)
    rows: int = 0
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors


def _norm(h: str) -> str:
    return re.sub(r"[^0-9a-z]+", "_", str(h).strip().lower()).strip("_")


def parse_due(text: str) -> date | None:
    """Accepts ISO, 31.12.2026, 31/12/2026 (day first), 31 Dec 2026, Dec 31, 2026. Blank -> None."""
    t = (text or "").strip()
    if not t:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    raise V.ValidationError("due", f"Cannot read the date “{t}”. Use YYYY-MM-DD.")


def _read_rows(source) -> list[dict]:
    if isinstance(source, (str, Path)):
        raw = Path(source).read_bytes()
        for enc in ("utf-8-sig", "cp1252"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    elif hasattr(source, "read"):
        text = source.read()
        text = text.decode("utf-8-sig") if isinstance(text, bytes) else text
    else:
        raise TypeError("source must be a path or a file-like object")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    header = None
    out = []
    for n, row in enumerate(reader, start=1):
        if header is None:
            header = {i: next((canon for canon, names in COLUMN_ALIASES.items() if _norm(h) in names), None)
                      for i, h in enumerate(row)}
            if "title" not in header.values() or "employee" not in header.values():
                raise V.ValidationError("file", "The first row must contain at least an employee column and a title column.")
            continue
        if not any(c.strip() for c in row):
            continue
        rec = {"_row": n}
        for i, cell in enumerate(row):
            canon = header.get(i)
            if canon and canon not in rec:
                rec[canon] = cell
        out.append(rec)
    return out


def _find_employee(store: Store, ref: str):
    ref = V.clean_text(ref, 254, multiline=False)
    if not ref:
        raise V.ValidationError("employee", "Employee is empty.")
    people = store.list_employees(active_only=False)
    low = ref.casefold()
    hits = [e for e in people if e.id.casefold() == low] or [e for e in people if e.email and e.email.casefold() == low] \
        or [e for e in people if e.name.casefold() == low]
    if not hits:
        raise V.ValidationError("employee", f"Unknown employee “{ref}”.")
    if len(hits) > 1:
        raise V.ValidationError("employee", f"“{ref}” matches several people; use the Slack ID or e-mail.")
    return hits[0]


def import_assignments(store: Store, source, created_by: str = "", create_projects: bool = False,
                       dry_run: bool = False) -> ImportReport:
    """Import valid rows, report the rest. Re-running the same file is safe (open duplicates are skipped)."""
    report = ImportReport(dry_run=dry_run)
    rows = _read_rows(source)
    report.rows = len(rows)
    projects = {p.name.casefold(): p for p in store.list_projects()}
    pending_projects: set[str] = set()
    seen: set[tuple[str, str]] = set()
    for rec in rows:
        n = rec["_row"]
        try:
            emp = _find_employee(store, rec.get("employee", ""))
            title = V.require_text(rec.get("title"), "title", "task", V.LIMITS["title"], multiline=False)
            due = V.check_due_date(parse_due(rec.get("due", "")))
            prio_raw = V.clean_text(rec.get("priority"), 20, multiline=False).lower()
            priority = prio_raw if prio_raw in ("low", "medium", "high", "urgent") else PRIORITY_WORDS.get(prio_raw)
            if priority is None:
                raise V.ValidationError("priority", f"Unknown priority “{prio_raw}”.")
            pname = V.clean_text(rec.get("project"), V.LIMITS["project_name"], multiline=False)
            project_id = None
            if pname:
                proj = projects.get(pname.casefold())
                if proj:
                    project_id = proj.id
                elif create_projects:
                    if dry_run:
                        pending_projects.add(pname)
                    else:
                        proj = store.create_project(pname)
                        projects[pname.casefold()] = proj
                        project_id = proj.id
                    if pname not in report.projects_created:
                        report.projects_created.append(pname)
                else:
                    raise V.ValidationError("project", f"Unknown project “{pname}” (use --create-projects to add it).")
            key = (emp.id, title.casefold())
            exists = any(a.title.casefold() == title.casefold() for a in store.list_assignments(emp.id, open_only=True))
            if exists or key in seen:
                report.duplicates += 1
                continue
            seen.add(key)
            if dry_run:
                report.created.append(Assignment(0, emp.id, emp.name, title, project_id, pname, "", due, priority))
            else:
                report.created.append(store.create_assignment(emp.id, title, project_id, rec.get("description", ""),
                                                              due, priority, created_by))
        except V.ValidationError as exc:
            report.errors.append((n, exc.message))
    return report
