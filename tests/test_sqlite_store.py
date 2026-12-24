"""SQLite-specific behaviour: persistence, database-level constraints, migrations, concurrency, maintenance."""
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import sqlite_store                                          # noqa: E402
from core.sqlite_store import SqliteStore                              # noqa: E402
from core.validation import ValidationError                            # noqa: E402

D = date(2026, 12, 10)


class SqliteTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.addCleanup(self._t.cleanup)
        self.dir = Path(self._t.name)
        self.path = self.dir / "sub" / "u.db"                          # parent folder is created automatically
        self.s = SqliteStore(self.path)
        self.s.upsert_employee("UANN0001", "Ann Lee")
        self.s.upsert_employee("UBOSS001", "Boss", is_manager=True)

    def raw(self):
        con = sqlite3.connect(self.path)
        con.execute("PRAGMA foreign_keys = ON")
        return closing(con)

    def test_data_survives_restart(self):
        a = self.s.create_assignment("UANN0001", "Persistent task", None, "", D, "high", "UBOSS001")
        self.s.save_update("UANN0001", D, "yesterday ok", "today ok", [a.id], "stuck on X", "high")
        self.s.set_manager_credentials("UBOSS001", "boss", "correct horse battery")
        again = SqliteStore(self.path)
        self.assertEqual(again.get_assignment(a.id).title, "Persistent task")
        self.assertEqual(again.get_update("UANN0001", D).assignment_ids, [a.id])
        self.assertEqual(again.list_blockers()[0].text, "stuck on X")
        self.assertIsNotNone(again.authenticate("boss", "correct horse battery"))

    def test_passwords_are_hashed_never_stored_plain(self):
        self.s.set_manager_credentials("UBOSS001", "boss", "correct horse battery")
        with self.raw() as con:
            h = con.execute("SELECT password_hash FROM employees WHERE id='UBOSS001'").fetchone()[0]
        self.assertNotIn("correct horse battery", h)
        self.assertRegex(h, r"^(scrypt|pbkdf2):")

    def test_database_enforces_rules_even_if_code_is_bypassed(self):
        with self.raw() as con:
            bad = [("INSERT INTO assignments (employee_id,title,priority,status,progress,created_at,updated_at) "
                    "VALUES ('UANN0001','t','extreme','todo',0,'x','x')"),
                   ("INSERT INTO assignments (employee_id,title,priority,status,progress,created_at,updated_at) "
                    "VALUES ('UANN0001','t','low','todo',150,'x','x')"),
                   ("INSERT INTO assignments (employee_id,title,created_at,updated_at) VALUES ('NOBODY','t','x','x')"),
                   ("INSERT INTO daily_updates (employee_id,day,yesterday,today,created_at,saved_at) "
                    "VALUES ('UANN0001','2026-12-10','a','b','x','x'),('UANN0001','2026-12-10','c','d','x','x')"),
                   "INSERT INTO projects (name, created_at) VALUES ('A','x'),('a','x')"]
            for sql in bad:
                with self.assertRaises(sqlite3.IntegrityError, msg=sql):
                    con.execute(sql)

    def test_sql_injection_attempts_are_inert(self):
        evil = "x'); DROP TABLE employees;--"
        self.s.upsert_employee("UEVIL001", evil)
        self.s.create_project(evil)
        self.assertIsNone(self.s.get_employee("' OR '1'='1"))
        self.assertEqual(self.s.list_assignments(employee_id="' OR 1=1 --"), [])
        self.assertIsNone(self.s.authenticate("' OR 1=1 --", "' OR 1=1 --"))
        self.assertEqual(len(self.s.list_employees()), 3)
        self.assertEqual(self.s.get_employee("UEVIL001").name, evil)

    def test_migrations_are_applied_once_and_upgrades_work(self):
        latest = len(list(Path(sqlite_store.MIGRATIONS_DIR).glob("[0-9][0-9][0-9]_*.sql")))
        self.assertEqual(self.s.schema_version(), latest)
        SqliteStore(self.path); SqliteStore(self.path)                  # re-opening changes nothing
        self.assertEqual(self.s.schema_version(), latest)
        mig = self.dir / "migrations"; mig.mkdir()
        for f in Path(sqlite_store.MIGRATIONS_DIR).glob("*.sql"):
            (mig / f.name).write_text(f.read_text())
        (mig / f"{latest + 1:03d}_add_owner.sql").write_text("-- add a column\nALTER TABLE projects ADD COLUMN owner TEXT NOT NULL DEFAULT '';")
        with mock.patch.object(sqlite_store, "MIGRATIONS_DIR", mig):
            upgraded = SqliteStore(self.path)
        self.assertEqual(upgraded.schema_version(), latest + 1)
        with self.raw() as con:
            self.assertIn("owner", [r[1] for r in con.execute("PRAGMA table_info(projects)")])
        self.assertEqual(upgraded.get_employee("UANN0001").name, "Ann Lee")        # existing data untouched

    def test_failed_migration_rolls_back_completely(self):
        mig = self.dir / "m"; mig.mkdir()
        (mig / "001_a.sql").write_text(Path(sqlite_store.MIGRATIONS_DIR, "001_initial.sql").read_text())
        (mig / "002_bad.sql").write_text("CREATE TABLE ok_table (x INTEGER);\nCREATE TABLE ok_table (y INTEGER);")
        fresh = self.dir / "fresh.db"
        with mock.patch.object(sqlite_store, "MIGRATIONS_DIR", mig):
            with self.assertRaises(sqlite3.OperationalError):
                SqliteStore(fresh)
        with closing(sqlite3.connect(fresh)) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("ok_table", tables)                                      # half-applied change was undone
            self.assertEqual(con.execute("SELECT MAX(version) FROM schema_version").fetchone()[0], 1)

    def test_wal_mode_and_memory_path_rejected(self):
        with self.raw() as con:
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        with self.assertRaises(ValueError):
            SqliteStore(":memory:")

    def test_concurrent_writers_do_not_lose_or_corrupt_data(self):
        for i in range(8):
            self.s.upsert_employee(f"UTHREAD{i}", f"Thread {i}")
        errors = []

        def work(i):
            try:
                store = SqliteStore(self.path)
                for n in range(15):
                    store.save_update(f"UTHREAD{i}", D - timedelta(days=n), f"yesterday {n}", f"today {n}", blockers="b" if n % 5 == 0 else "")
                    store.create_assignment(f"UTHREAD{i}", f"task {i}-{n}", None, "", None, "low", "UBOSS001")
            except Exception as exc:                                                  # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(errors, [])
        stats = self.s.stats()
        self.assertEqual((stats["daily_updates"], stats["assignments"]), (8 * 15, 8 * 15))
        self.assertEqual(len(self.s.list_blockers()), 8 * 3)

    def test_failed_transaction_leaves_nothing_behind(self):
        with self.assertRaises(ValidationError):
            self.s.save_update("NOBODY", D, "yesterday ok", "today ok")
        a = self.s.create_assignment("UANN0001", "Task one", None, "", None, "low", "UBOSS001")
        with self.assertRaises(ValidationError):
            self.s.update_assignment(a.id, progress=50, employee_id="NOBODY")
        self.assertEqual(self.s.get_assignment(a.id).progress, 0)
        self.assertEqual(self.s.assignment_history(a.id), [])

    def test_backup_is_a_complete_usable_database(self):
        self.s.save_update("UANN0001", D, "yesterday ok", "today ok")
        target = self.s.backup(self.dir / "backups")
        self.assertTrue(target.exists())
        copy = SqliteStore(target)
        self.assertEqual(copy.get_update("UANN0001", D).today, "today ok")

    def test_purge_removes_only_old_data(self):
        a = self.s.create_assignment("UANN0001", "Keep me", None, "", None, "low", "UBOSS001")
        for n in (0, 40, 400):
            self.s.save_update("UANN0001", D - timedelta(days=n), "yesterday ok", "today ok", [a.id], "old problem" if n else "")
        for b in self.s.list_blockers():
            if b.day == D - timedelta(days=400):
                self.s.resolve_blocker(b.id, "UBOSS001")
        out = self.s.purge_before(D - timedelta(days=100))
        self.assertEqual((out["updates"], out["resolved_blockers"]), (1, 1))
        self.assertEqual(len(self.s.list_updates()), 2)
        self.assertEqual(self.s.get_assignment(a.id).title, "Keep me")
        self.assertEqual(len(self.s.list_blockers()), 1)                            # the unresolved 40-day-old one stays

    def test_deleting_an_update_cascades_to_its_links(self):
        a = self.s.create_assignment("UANN0001", "Linked", None, "", None, "low", "UBOSS001")
        self.s.save_update("UANN0001", D - timedelta(days=500), "yesterday ok", "today ok", [a.id])
        self.s.purge_before(D)
        with self.raw() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM update_assignments").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
