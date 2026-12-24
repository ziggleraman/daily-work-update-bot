"""Cleaning and validation of everything people type, applied by every store (Slack, web and CLI paths alike).

Philosophy: clean silently when the intent is obvious (extra spaces, "none" as a blocker, invisible characters),
raise ``ValidationError`` when the input cannot be trusted (too short, unknown priority, impossible date).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from .models import PRIORITIES, SEVERITIES, STATUSES

LIMITS = {"yesterday": 1500, "today": 1500, "blockers": 1000, "title": 150, "description": 1000, "note": 500,
          "name": 120, "team": 60, "project_name": 80, "project_description": 300, "email": 254}
MIN_TEXT = 3
MIN_PASSWORD = 10

# invisible / direction-override characters that can hide or reorder text (ZWJ/ZWNJ are kept for emoji and scripts)
_STRIP = dict.fromkeys([0x200B, 0x200E, 0x200F, 0x2060, 0xFEFF] + list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A)))
_NO_BLOCKER = {"no", "none", "nothing", "n/a", "na", "nil", "nope", "-", "--", "no blockers", "no blocker", "no issues",
               "no problem", "no problems", "not really", "all good", "all fine", "nothing to report",
               "nothing blocking", "nothing blocking me"}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ID = re.compile(r"^[A-Za-z0-9_.-]{2,40}$")
_USERNAME = re.compile(r"^[a-z0-9._-]{3,40}$")


class ValidationError(ValueError):
    """Raised for input that cannot be accepted. ``field`` names the form field / Slack block."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field, self.message = field, message


# ---------------------------------------------------------------- text
def clean_text(value, max_len: int, multiline: bool = True) -> str:
    """Normalise unicode, drop control/invisible characters, tidy whitespace, cap the length."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFC", str(value)).replace("\r\n", "\n").replace("\r", "\n").translate(_STRIP)
    s = "".join(ch for ch in s if ch in "\n\t" or unicodedata.category(ch) != "Cc").replace("\t", " ")
    lines = [re.sub(r" {2,}", " ", ln).strip() for ln in s.split("\n")]
    s = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not multiline:
        s = re.sub(r"\s*\n\s*", " ", s)
    return s if len(s) <= max_len else s[: max_len - 1].rstrip() + "…"


def require_text(value, field: str, label: str, max_len: int, multiline: bool = True) -> str:
    s = clean_text(value, max_len, multiline)
    if len(s) < MIN_TEXT:
        raise ValidationError(field, f"Please write at least a few words for “{label}”.")
    return s


def clean_blockers(value) -> str:
    """'none', 'n/a', '-'... mean 'no blocker' and must not raise a false alarm for managers."""
    s = clean_text(value, LIMITS["blockers"])
    return "" if s.lower().strip(" .!") in _NO_BLOCKER else s


def clean_severity(value, has_blocker: bool) -> str:
    if not has_blocker:
        return ""
    v = (value or "").strip().lower()
    return v if v in SEVERITIES else "medium"


# ---------------------------------------------------------------- updates
def check_update_text(yesterday, today) -> dict[str, str]:
    """Non-raising variant for Slack modals: returns {block_id: message}."""
    errors = {}
    for field, label, value in (("yesterday", "What did you do yesterday?", yesterday),
                                ("today", "What will you work on today?", today)):
        if len(clean_text(value, LIMITS[field])) < MIN_TEXT:
            errors[field] = "Please write at least a few words."
    return errors


def prepare_update(yesterday, today, blockers, severity) -> dict:
    out = {"yesterday": require_text(yesterday, "yesterday", "yesterday", LIMITS["yesterday"]),
           "today": require_text(today, "today", "today", LIMITS["today"]),
           "blockers": clean_blockers(blockers)}
    out["severity"] = clean_severity(severity, bool(out["blockers"]))
    return out


def clean_assignment_ids(ids) -> list[int]:
    seen, out = set(), []
    for i in ids or []:
        try:
            n = int(i)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in seen:
            seen.add(n)
            out.append(n)
    return out


# ---------------------------------------------------------------- assignments & projects
def check_due_date(value, field: str = "due") -> date | None:
    if value is None:
        return None
    if not isinstance(value, date) or not (2000 <= value.year <= 2100):
        raise ValidationError(field, "The due date is not valid.")
    return value


def prepare_assignment(title, description, priority, due_date) -> dict:
    if priority not in PRIORITIES:
        raise ValidationError("priority", "Please choose a valid priority.")
    return {"title": require_text(title, "title", "task", LIMITS["title"], multiline=False),
            "description": clean_text(description, LIMITS["description"]),
            "priority": priority, "due_date": check_due_date(due_date)}


def check_progress(status, progress) -> tuple[str | None, int | None]:
    if status is not None and status not in STATUSES:
        raise ValidationError("status", "Please choose a valid status.")
    if progress is not None:
        try:
            progress = int(progress)
        except (TypeError, ValueError):
            raise ValidationError("progress", "Progress must be a number between 0 and 100.") from None
        if not 0 <= progress <= 100:
            raise ValidationError("progress", "Progress must be a number between 0 and 100.")
    return status, progress


def prepare_project(name, description) -> tuple[str, str]:
    n = clean_text(name, LIMITS["project_name"], multiline=False)
    if len(n) < 2:
        raise ValidationError("name", "Please enter a project name.")
    return n, clean_text(description, LIMITS["project_description"])


# ---------------------------------------------------------------- people & accounts
def check_employee_id(emp_id) -> str:
    emp_id = str(emp_id or "").strip()
    if not _ID.match(emp_id):
        raise ValidationError("id", "Employee ID must be 2-40 letters, digits, '.', '_' or '-'.")
    return emp_id


def prepare_employee(emp_id, name, email, team) -> dict:
    email = clean_text(email, LIMITS["email"], multiline=False).lower()
    return {"id": check_employee_id(emp_id),
            "name": clean_text(name, LIMITS["name"], multiline=False),
            "email": email if _EMAIL.match(email) else "",
            "team": clean_text(team, LIMITS["team"], multiline=False)}


def check_username(username) -> str:
    u = (username or "").strip().lower()
    if not _USERNAME.match(u):
        raise ValidationError("username", "Username must be 3-40 characters: letters, digits, '.', '_' or '-'.")
    return u


def check_password(password, username: str = "") -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ValidationError("password", f"Password must be at least {MIN_PASSWORD} characters.")
    if password.lower() == username.lower():
        raise ValidationError("password", "Password must not be the same as the username.")
    return password
