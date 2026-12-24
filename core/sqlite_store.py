"""SQLite implementation of the Store contract (the real, persistent database).

* One short-lived connection per operation: safe for Flask threads and Slack Bolt's worker threads.
* WAL journal + 15 s busy timeout: readers never block the writer; concurrent writers wait instead of failing.
* Foreign keys and CHECK constraints are enforced by the database itself (defence in depth behind validation.py).
* All SQL uses bound parameters. Schema changes are versioned migrations in core/migrations/.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from . import validation as V
from .clock import now_utc
from .models import Assignment, AssignmentEvent, Blocker, DailyUpdate, Employee, Project
from .rules import resolve_state
from .store import UNSET, Store

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(sep=" ", timespec="seconds") if dt else None


def _dt(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


class SqliteStore(Store):
    def __init__(self, path: str | Path):
        if str(path) == ":memory:":
            raise ValueError("Use a real file path: each connection to ':memory:' would be a separate empty database.")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    # ------------------------------------------------------------------ plumbing
    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=15, isolation_level=None)       # autocommit; we BEGIN explicitly
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    @contextmanager
    def _read(self):
        con = self._connect()
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def _tx(self):
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def _migrate(self) -> None:
        con = self._connect()
        try:
            con.execute("PRAGMA journal_mode = WAL")
            con.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            current = con.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]
            for file in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")):
                version = int(file.name[:3])
                if version > current:
                    con.execute("BEGIN IMMEDIATE")
                    try:
                        for statement in _split_sql(file.read_text(encoding="utf-8")):
                            con.execute(statement)
                        con.execute("INSERT INTO schema_version VALUES (?, ?)", (version, _iso(now_utc())))
                        con.execute("COMMIT")
                    except BaseException:
                        con.execute("ROLLBACK")
                        raise
        finally:
            con.close()

    def schema_version(self) -> int:
        with self._read() as con:
            return con.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]

    # ------------------------------------------------------------------ row mappers
    @staticmethod
    def _employee(r) -> Employee:
        return Employee(r["id"], r["name"], r["email"], r["team"], r["username"] or "", bool(r["is_manager"]), bool(r["active"]))

    @staticmethod
    def _assignment(r) -> Assignment:
        return Assignment(r["id"], r["employee_id"], r["employee_name"], r["title"], r["project_id"],
                          r["project_name"] or "", r["description"], _day(r["due_date"]), r["priority"], r["status"],
                          r["progress"], r["created_by"], _dt(r["created_at"]))

    _ASSIGNMENT_SQL = ("SELECT a.*, e.name AS employee_name, p.name AS project_name FROM assignments a "
                       "JOIN employees e ON e.id = a.employee_id LEFT JOIN projects p ON p.id = a.project_id")

    @staticmethod
    def _blocker(r) -> Blocker:
        return Blocker(r["id"], r["employee_id"], r["employee_name"], _day(r["day"]), r["text"], r["severity"],
                       r["update_id"], bool(r["resolved"]), r["resolved_by"], _dt(r["resolved_at"]))

    _BLOCKER_SQL = "SELECT b.*, e.name AS employee_name FROM blockers b JOIN employees e ON e.id = b.employee_id"

    # ------------------------------------------------------------------ people
    def upsert_employee(self, emp_id, name, email="", team="", is_manager=None):
        f = V.prepare_employee(emp_id, name, email, team)
        with self._tx() as con:
            row = con.execute("SELECT * FROM employees WHERE id = ?", (f["id"],)).fetchone()
            if row is None:
                con.execute("INSERT INTO employees (id, name, email, team, is_manager, created_at) VALUES (?,?,?,?,?,?)",
                            (f["id"], f["name"] or f["id"], f["email"], f["team"], int(bool(is_manager)), _iso(now_utc())))
            else:
                con.execute("UPDATE employees SET name = ?, email = ?, team = ?, is_manager = ? WHERE id = ?",
                            (f["name"] or row["name"], f["email"] or row["email"], f["team"] or row["team"],
                             row["is_manager"] if is_manager is None else int(bool(is_manager)), f["id"]))
            return self._employee(con.execute("SELECT * FROM employees WHERE id = ?", (f["id"],)).fetchone())

    def get_employee(self, emp_id):
        with self._read() as con:
            r = con.execute("SELECT * FROM employees WHERE id = ?", (emp_id,)).fetchone()
            return self._employee(r) if r else None

    def list_employees(self, active_only=True):
        with self._read() as con:
            sql = "SELECT * FROM employees" + (" WHERE active = 1" if active_only else "") + " ORDER BY name COLLATE NOCASE"
            return [self._employee(r) for r in con.execute(sql)]

    def set_manager_credentials(self, emp_id, username, password):
        u = V.check_username(username)
        V.check_password(password, u)
        with self._tx() as con:
            if not con.execute("SELECT 1 FROM employees WHERE id = ?", (emp_id,)).fetchone():
                raise V.ValidationError("id", "Unknown employee.")
            if con.execute("SELECT 1 FROM employees WHERE username = ? AND id != ?", (u, emp_id)).fetchone():
                raise V.ValidationError("username", "That username is already taken.")
            con.execute("UPDATE employees SET username = ?, password_hash = ?, is_manager = 1 WHERE id = ?",
                        (u, generate_password_hash(password), emp_id))
            return self._employee(con.execute("SELECT * FROM employees WHERE id = ?", (emp_id,)).fetchone())

    def authenticate(self, username, password):
        u = (username or "").strip().lower()
        with self._read() as con:
            r = con.execute("SELECT * FROM employees WHERE username = ? AND is_manager = 1 AND active = 1", (u,)).fetchone()
        ok = check_password_hash(r["password_hash"] if r and r["password_hash"] else _DUMMY_HASH, password or "")
        return self._employee(r) if (r and ok) else None

    def set_active(self, emp_id, active):
        with self._tx() as con:
            con.execute("UPDATE employees SET active = ? WHERE id = ?", (int(bool(active)), emp_id))
            r = con.execute("SELECT * FROM employees WHERE id = ?", (emp_id,)).fetchone()
            return self._employee(r) if r else None

    # ------------------------------------------------------------------ projects
    def list_projects(self):
        with self._read() as con:
            return [Project(r["id"], r["name"], r["description"], r["status"])
                    for r in con.execute("SELECT * FROM projects ORDER BY name COLLATE NOCASE")]

    def create_project(self, name, description=""):
        n, d = V.prepare_project(name, description)
        try:
            with self._tx() as con:
                cur = con.execute("INSERT INTO projects (name, description, created_at) VALUES (?,?,?)",
                                  (n, d, _iso(now_utc())))
                return Project(cur.lastrowid, n, d)
        except sqlite3.IntegrityError:
            raise V.ValidationError("name", "A project with that name already exists.") from None

    # ------------------------------------------------------------------ assignments
    def list_assignments(self, employee_id=None, open_only=False, project_id=None):
        where, params = [], []
        if employee_id is not None:
            where.append("a.employee_id = ?"); params.append(employee_id)
        if open_only:
            where.append("a.status != 'done'")
        if project_id is not None:
            where.append("a.project_id = ?"); params.append(project_id)
        sql = self._ASSIGNMENT_SQL + (" WHERE " + " AND ".join(where) if where else "") + \
            " ORDER BY a.due_date IS NULL, a.due_date, a.id"
        with self._read() as con:
            return [self._assignment(r) for r in con.execute(sql, params)]

    def get_assignment(self, assignment_id):
        with self._read() as con:
            r = con.execute(self._ASSIGNMENT_SQL + " WHERE a.id = ?", (assignment_id,)).fetchone()
            return self._assignment(r) if r else None

    def create_assignment(self, employee_id, title, project_id=None, description="", due_date=None,
                          priority="medium", created_by=""):
        f = V.prepare_assignment(title, description, priority, due_date)
        now = _iso(now_utc())
        with self._tx() as con:
            if not con.execute("SELECT 1 FROM employees WHERE id = ?", (employee_id,)).fetchone():
                raise V.ValidationError("employee", "Please choose who the task is for.")
            if project_id is not None and not con.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone():
                raise V.ValidationError("project", "That project does not exist.")
            cur = con.execute(
                "INSERT INTO assignments (project_id, employee_id, title, description, due_date, priority, created_by,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (project_id, employee_id, f["title"], f["description"], f["due_date"].isoformat() if f["due_date"] else None,
                 f["priority"], created_by, now, now))
            return self._assignment(con.execute(self._ASSIGNMENT_SQL + " WHERE a.id = ?", (cur.lastrowid,)).fetchone())

    def update_assignment(self, assignment_id, *, status=None, progress=None, employee_id=None, due_date=UNSET,
                          priority=None, title=None, note="", by=""):
        status, progress = V.check_progress(status, progress)
        if priority is not None and priority not in ("low", "medium", "high", "urgent"):
            raise V.ValidationError("priority", "Please choose a valid priority.")
        if due_date is not UNSET:
            due_date = V.check_due_date(due_date)
        new_title = V.require_text(title, "title", "task", V.LIMITS["title"], multiline=False) if title else None
        note = V.clean_text(note, V.LIMITS["note"])
        with self._tx() as con:
            row = con.execute("SELECT * FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
            if row is None:
                return None
            if employee_id and not con.execute("SELECT 1 FROM employees WHERE id = ?", (employee_id,)).fetchone():
                raise V.ValidationError("employee", "Please choose an assignee.")
            new_status, new_progress = resolve_state(row["status"], row["progress"], status, progress)
            due = row["due_date"] if due_date is UNSET else (due_date.isoformat() if due_date else None)
            con.execute("UPDATE assignments SET status=?, progress=?, employee_id=?, due_date=?, priority=?, title=?,"
                        " updated_at=? WHERE id=?",
                        (new_status, new_progress, employee_id or row["employee_id"], due, priority or row["priority"],
                         new_title or row["title"], _iso(now_utc()), assignment_id))
            if (new_status, new_progress) != (row["status"], row["progress"]) or note:
                con.execute("INSERT INTO assignment_events (assignment_id, at, by, old_status, new_status, old_progress,"
                            " new_progress, note) VALUES (?,?,?,?,?,?,?,?)",
                            (assignment_id, _iso(now_utc()), by, row["status"], new_status, row["progress"],
                             new_progress, note))
            return self._assignment(con.execute(self._ASSIGNMENT_SQL + " WHERE a.id = ?", (assignment_id,)).fetchone())

    def assignment_history(self, assignment_id):
        with self._read() as con:
            rows = con.execute("SELECT ev.*, COALESCE(e.name, ev.by) AS by_name FROM assignment_events ev "
                               "LEFT JOIN employees e ON e.id = ev.by WHERE ev.assignment_id = ? ORDER BY ev.id DESC",
                               (assignment_id,)).fetchall()
            return [AssignmentEvent(r["id"], r["assignment_id"], _dt(r["at"]), r["by"], r["by_name"], r["old_status"],
                                    r["new_status"], r["old_progress"], r["new_progress"], r["note"]) for r in rows]

    def list_events(self, since=None):
        sql = ("SELECT ev.*, COALESCE(e.name, ev.by) AS by_name FROM assignment_events ev "
               "LEFT JOIN employees e ON e.id = ev.by" + (" WHERE ev.at >= ?" if since else "") + " ORDER BY ev.id")
        with self._read() as con:
            rows = con.execute(sql, [since.isoformat()] if since else []).fetchall()
        return [AssignmentEvent(r["id"], r["assignment_id"], _dt(r["at"]), r["by"], r["by_name"], r["old_status"],
                                r["new_status"], r["old_progress"], r["new_progress"], r["note"]) for r in rows]

    # ------------------------------------------------------------------ reminders
    def claim_reminder(self, employee_id, day, kind):
        with self._tx() as con:
            cur = con.execute("INSERT OR IGNORE INTO reminder_log VALUES (?,?,?,?)",
                              (employee_id, day.isoformat(), kind, _iso(now_utc())))
            return cur.rowcount == 1

    def release_reminder(self, employee_id, day, kind):
        with self._tx() as con:
            con.execute("DELETE FROM reminder_log WHERE employee_id = ? AND day = ? AND kind = ?",
                        (employee_id, day.isoformat(), kind))

    # ------------------------------------------------------------------ updates & blockers
    def _update_from(self, con, r) -> DailyUpdate:
        ids = [x[0] for x in con.execute("SELECT assignment_id FROM update_assignments WHERE update_id = ? "
                                         "ORDER BY assignment_id", (r["id"],))]
        return DailyUpdate(r["id"], r["employee_id"], r["employee_name"], _day(r["day"]), r["yesterday"], r["today"],
                           r["blockers"], r["blocker_severity"], ids, _dt(r["created_at"]))

    _UPDATE_SQL = ("SELECT u.*, e.name AS employee_name FROM daily_updates u JOIN employees e ON e.id = u.employee_id")

    def save_update(self, employee_id, day, yesterday, today, assignment_ids=None, blockers="", severity=""):
        f = V.prepare_update(yesterday, today, blockers, severity)
        now = _iso(now_utc())
        with self._tx() as con:
            if not con.execute("SELECT 1 FROM employees WHERE id = ?", (employee_id,)).fetchone():
                raise V.ValidationError("employee", "Unknown employee.")
            con.execute(
                "INSERT INTO daily_updates (employee_id, day, yesterday, today, blockers, blocker_severity, created_at,"
                " saved_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(employee_id, day) DO UPDATE SET "
                "yesterday=excluded.yesterday, today=excluded.today, blockers=excluded.blockers, "
                "blocker_severity=excluded.blocker_severity, saved_at=excluded.saved_at",
                (employee_id, day.isoformat(), f["yesterday"], f["today"], f["blockers"], f["severity"], now, now))
            upd_id = con.execute("SELECT id FROM daily_updates WHERE employee_id = ? AND day = ?",
                                 (employee_id, day.isoformat())).fetchone()[0]
            wanted = V.clean_assignment_ids(assignment_ids)
            con.execute("DELETE FROM update_assignments WHERE update_id = ?", (upd_id,))
            if wanted:                                              # only the person's own, existing assignments
                marks = ",".join("?" * len(wanted))
                for (aid,) in con.execute(f"SELECT id FROM assignments WHERE employee_id = ? AND id IN ({marks})",
                                          [employee_id, *wanted]).fetchall():
                    con.execute("INSERT INTO update_assignments VALUES (?, ?)", (upd_id, aid))
            cur = con.execute("SELECT id, text FROM blockers WHERE update_id = ?", (upd_id,)).fetchone()
            if f["blockers"]:
                if cur and cur["text"] == f["blockers"]:
                    con.execute("UPDATE blockers SET severity = ? WHERE id = ?", (f["severity"], cur["id"]))
                else:
                    if cur:
                        con.execute("DELETE FROM blockers WHERE id = ?", (cur["id"],))
                    con.execute("INSERT INTO blockers (update_id, employee_id, day, text, severity, created_at) "
                                "VALUES (?,?,?,?,?,?)", (upd_id, employee_id, day.isoformat(), f["blockers"], f["severity"], now))
            elif cur:
                con.execute("DELETE FROM blockers WHERE id = ?", (cur["id"],))
            return self._update_from(con, con.execute(self._UPDATE_SQL + " WHERE u.id = ?", (upd_id,)).fetchone())

    def get_update(self, employee_id, day):
        with self._read() as con:
            r = con.execute(self._UPDATE_SQL + " WHERE u.employee_id = ? AND u.day = ?",
                            (employee_id, day.isoformat())).fetchone()
            return self._update_from(con, r) if r else None

    def list_updates(self, day=None, employee_id=None, since=None, limit=200):
        where, params = [], []
        if day:
            where.append("u.day = ?"); params.append(day.isoformat())
        if employee_id:
            where.append("u.employee_id = ?"); params.append(employee_id)
        if since:
            where.append("u.day >= ?"); params.append(since.isoformat())
        sql = (self._UPDATE_SQL + (" WHERE " + " AND ".join(where) if where else "")
               + " ORDER BY u.day DESC, u.created_at DESC, u.id DESC LIMIT ?")
        with self._read() as con:
            return [self._update_from(con, r) for r in con.execute(sql, [*params, int(limit)]).fetchall()]

    def list_blockers(self, open_only=True):
        sql = self._BLOCKER_SQL + (" WHERE b.resolved = 0" if open_only else "") + " ORDER BY b.resolved, b.day DESC, b.id DESC"
        with self._read() as con:
            return [self._blocker(r) for r in con.execute(sql)]

    def resolve_blocker(self, blocker_id, by=""):
        with self._tx() as con:
            con.execute("UPDATE blockers SET resolved = 1, resolved_by = ?, resolved_at = ? WHERE id = ? AND resolved = 0",
                        (by, _iso(now_utc()), blocker_id))
            r = con.execute(self._BLOCKER_SQL + " WHERE b.id = ?", (blocker_id,)).fetchone()
            return self._blocker(r) if r else None

    # ------------------------------------------------------------------ maintenance (SQLite only)
    def stats(self) -> dict[str, int]:
        tables = ("employees", "projects", "assignments", "assignment_events", "daily_updates", "blockers")
        with self._read() as con:
            return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}

    def backup(self, dest_dir: str | Path) -> Path:
        """Consistent online copy (safe while the bot is running)."""
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / f"updates-{now_utc():%Y%m%d-%H%M%S}.db"
        src, dst = self._connect(), sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close(); src.close()
        return target

    def purge_before(self, cutoff: date) -> dict[str, int]:
        """Data-retention helper: delete updates, resolved blockers and history older than ``cutoff``."""
        iso = cutoff.isoformat()
        with self._tx() as con:
            blockers = con.execute("DELETE FROM blockers WHERE resolved = 1 AND day < ?", (iso,)).rowcount
            updates = con.execute("DELETE FROM daily_updates WHERE day < ?", (iso,)).rowcount
            events = con.execute("DELETE FROM assignment_events WHERE at < ?", (iso,)).rowcount
            con.execute("DELETE FROM reminder_log WHERE day < ?", (iso,))
        return {"updates": updates, "resolved_blockers": blockers, "assignment_events": events}


def _split_sql(script: str) -> list[str]:
    """Split a migration file into statements (no ';' inside strings in our migrations)."""
    cleaned = re.sub(r"--[^\n]*", "", script)
    return [s.strip() for s in cleaned.split(";") if s.strip()]
